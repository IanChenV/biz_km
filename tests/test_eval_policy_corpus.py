"""真语料那一族的加载、标注表形状，以及派生负档的四条不变量。

这一族与 `test_eval_corpus.py` 的分工是**两侧不对称**：P5 那四篇的正文在 .py 里，所以那里的
风险是「渲染出两个真值源」；这里的正文在 `policies/*.md`，所以风险变成**文件与表会不会分叉**。
分叉的三种形状各自要有用例：目录少一份、目录多一份、单份被截断。其中「多一份」最坏——它不炸，
只是那篇进了索引、参与召回，于是负档用例跑在一个没人复核过的语料上（这也是清单两个方向都挡、
而不只挡缺的那一侧的理由）。

`load_policy_docs` 在这里读的是**仓内真目录**（不 mock 文件系统）：mock 掉之后所有断言都在证
「解析器对我造的字符串成立」，而本格的整件事是「这十个文件真有那四枚字段」。真目录读取代价
是个位数毫秒，值得。tmp_path 那几发只在需要造一个坏目录时用。
"""

from __future__ import annotations

import dataclasses
import re
import shutil
from pathlib import Path

import pytest

from kb.evaluation import policy_corpus
from kb.evaluation.corpus import DEFAULT_K, CaseBlueprint, dataset_from_blueprints
from kb.evaluation.policy_corpus import (
    BLIND_SUFFIX,
    MAX_DOC_BYTES,
    MIN_DOC_BYTES,
    POLICY_BLIND_BLUEPRINTS,
    POLICY_BLUEPRINTS,
    POLICY_CASES,
    POLICY_DIR_NAME,
    POLICY_DOC_KEYS,
    POLICY_DOC_VERSIONS,
    POLICY_MANIFEST,
    POLICY_STAFF_BLUEPRINTS,
    PolicyCase,
    build_policy_dataset,
    corpus_fingerprint,
    default_policy_root,
    load_policy_docs,
    policy_case_by_id,
    unasked_doc_keys,
)
from kb.services.generation.outcome import RefusalReason

#: 2026-12-19 现量。抬它的唯一正当理由是「有人改了这十份正文或这张标注表，且人复核过方向」
#: ——同 `EVAL_GOLDEN_REVISION` 那段两档钉法，不要把红字改成实际值。
PINNED_FINGERPRINT = "94927eb667c6fbcb88ed86646133b99f10a6c2380eb55ffdd17864ae5091d0cf"

#: 标注表的规模：十二条正档 + 十二条派生负档。写成算式，删一条与漏派生一条是两种坏法。
EXPECTED_DOC_COUNT = 10
EXPECTED_STAFF_CASES = 12
EXPECTED_TOTAL_CASES = EXPECTED_STAFF_CASES * 2

REPO_ROOT = Path(__file__).resolve().parents[1]


def _resolver() -> dict[tuple[str, int], tuple[int, int]]:
    """十篇各一版的最小 resolver：坐标是假整数，只有键形状要紧。

    按**键的码位序**编号而不是按 ordinal：resolver 里那对整数后来会被写进 `EvalCase.expected`，
    进 `dataset_sha256`。用插入序的话，重排 `POLICY_MANIFEST` 会让指纹漂移，而那读起来像语料变了。
    """
    return {
        (key, 1): (position * 10 + 1, position * 10 + 2)
        for position, key in enumerate(sorted(POLICY_MANIFEST))
    }


def _keys_by_ordinal() -> list[str]:
    """清单按文件名前缀（ordinal）排序后的键序——`load_policy_docs` 的返回序承诺。"""
    return sorted(POLICY_MANIFEST, key=lambda key: POLICY_MANIFEST[key])


def _copy_corpus_into(tmp_path: Path) -> Path:
    root = tmp_path / POLICY_DIR_NAME
    shutil.copytree(default_policy_root(), root)
    return root


def test_the_manifest_and_the_directory_agree_in_both_directions() -> None:
    docs = load_policy_docs()
    assert len(docs) == EXPECTED_DOC_COUNT == len(POLICY_MANIFEST)
    assert [doc.filename for doc in docs] == [POLICY_MANIFEST[key] for key in _keys_by_ordinal()]
    assert {doc.key for doc in docs} == POLICY_DOC_KEYS
    assert [doc.ordinal for doc in docs] == list(range(1, len(POLICY_MANIFEST) + 1))


def test_a_missing_directory_raises_instead_of_returning_empty(tmp_path: Path) -> None:
    """返回空元组是本格最想要的假绿：⑤ 会把「没语料」读成「语料没命中」。"""
    with pytest.raises(FileNotFoundError, match="目录不存在"):
        load_policy_docs(tmp_path / "没有这个目录")


def test_an_unlisted_extra_file_is_named_as_surplus(tmp_path: Path) -> None:
    root = _copy_corpus_into(tmp_path)
    # 拿一份真文件的正文改名，而不是手搓一段：手搓的那份只在测「我造的字符串能被解析」。
    donor = (root / POLICY_MANIFEST["attendance"]).read_text("utf-8")
    (root / "11_没进清单的制度.md").write_text(donor, encoding="utf-8")
    with pytest.raises(ValueError, match="清单里没有") as caught:
        load_policy_docs(root)
    assert "11_没进清单的制度.md" in str(caught.value)


def test_a_missing_file_is_named_as_missing(tmp_path: Path) -> None:
    root = _copy_corpus_into(tmp_path)
    (root / POLICY_MANIFEST["expenses"]).unlink()
    with pytest.raises(ValueError, match="磁盘没有") as caught:
        load_policy_docs(root)
    assert POLICY_MANIFEST["expenses"] in str(caught.value)


def test_a_truncated_copy_is_rejected(tmp_path: Path) -> None:
    """截断是本族独有风险（正文不在 .py 里，拷贝过程可以只进来半份）。"""
    root = _copy_corpus_into(tmp_path)
    target = root / POLICY_MANIFEST["travel"]
    text = target.read_text("utf-8")
    target.write_text(text[: len(text) // 10], encoding="utf-8")
    with pytest.raises(ValueError, match="低于下限"):
        load_policy_docs(root)


def test_an_ascii_pipe_separator_is_not_mistaken_for_the_meta_separator(tmp_path: Path) -> None:
    """分隔符那一条的**反证**：改成 ASCII 管道时必须炸，不能静默解出四个怪字段。

    这是本模块唯一一处「写错方向也构造得成功」的形状（表格行会被当成元数据行），
    所以它值得单独一发，而不是靠 `test_metadata_parses_for_every_document` 顺带覆盖。
    """
    root = _copy_corpus_into(tmp_path)
    target = root / POLICY_MANIFEST["procurement"]
    text = target.read_text("utf-8")
    lines = text.splitlines()
    lines[1] = lines[1].replace("\uff5c", "|")
    assert "|" in lines[1] and "\uff5c" not in lines[1]
    target.write_text("\n".join(lines), encoding="utf-8")
    with pytest.raises(ValueError, match="段") as caught:
        load_policy_docs(root)
    assert "U+FF5C" in str(caught.value)


def test_metadata_parses_for_every_document() -> None:
    docs = load_policy_docs()
    assert len(docs) == EXPECTED_DOC_COUNT
    for doc in docs:
        assert doc.title.startswith("星河科技"), doc
        assert re.fullmatch(r"[A-Z]+-[A-Z]+-\d{3}", doc.policy_number), doc
        assert re.fullmatch(r"\d+\.\d+", doc.policy_version), doc
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", doc.effective_date), doc
        assert doc.owner_departments, doc
        assert MIN_DOC_BYTES <= doc.byte_length <= MAX_DOC_BYTES, doc
        assert doc.text_sha256, doc
    # 序号与文件名前缀一致（排序锚来自磁盘，不是来自字典插入序）。
    for doc in docs:
        assert doc.filename.startswith(f"{doc.ordinal:02d}_"), doc


def test_the_two_owner_departments_case_survives_parsing() -> None:
    """09 的归口部门有两枚。当单值读会静默丢第二枚，而部门是权限侧的输入。"""
    by_key = {doc.key: doc for doc in load_policy_docs()}
    assert by_key["customer-data"].owner_departments == ("信息安全部", "法务部")
    singles = [doc.key for doc in by_key.values() if len(doc.owner_departments) == 1]
    assert len(singles) == len(POLICY_MANIFEST) - 1


def test_titles_come_from_the_body_not_the_filename() -> None:
    """钉住那条「文件名 ≠ 标题」的现量，免得有人拿 slug 去断标题。"""
    by_key = {doc.key: doc for doc in load_policy_docs()}
    it_sla = by_key["it-sla"]
    assert it_sla.title == "星河科技 IT 服务台与故障处理 SLA"
    assert it_sla.filename == "06_IT服务台与故障处理SLA.md"
    for doc in by_key.values():
        stem = re.sub(r"\A\d{2}_|\.md\Z", "", doc.filename)
        assert stem != doc.title, doc.key


def test_policy_versions_are_document_numbers_not_index_versions() -> None:
    """文档版号（`2.1`）与库里的 `version_number`（1 基整数）不是一回事。"""
    docs = load_policy_docs()
    assert all(doc.policy_version not in {"1", "2"} for doc in docs)
    assert set(POLICY_DOC_VERSIONS.values()) == {1}
    for case in POLICY_CASES:
        for _key, version in case.blueprint.expects:
            assert version == 1, f"{case.blueprint.case_id} 把文档版号当成了库内版本号"


def test_the_one_version_per_document_assumption_holds() -> None:
    """`POLICY_DOC_VERSIONS` 里那个 1 是断言：一份 .md = 一个版本 = 库里第 1 版。"""
    docs = load_policy_docs()
    assert set(POLICY_DOC_VERSIONS) == {doc.key for doc in docs}
    assert all(value == 1 for value in POLICY_DOC_VERSIONS.values())


def test_every_golden_document_key_exists_in_the_manifest() -> None:
    """期望/禁召回里出现的每一个文档键都真在这份语料里。

    解析器也会挡（`doc_versions` 不含该键 ⇒ 抛），但那要等到 ⑤ 装配。**这里挡在表上**，
    于是「标注写错一个键名」的红话出现在 `make test` 而不是出现在建库脚本里。
    """
    for case in POLICY_CASES:
        for side in ("expects", "forbids"):
            pairs = getattr(case.blueprint, side)
            for key, version in pairs:
                assert key in POLICY_DOC_KEYS, f"{case.blueprint.case_id}.{side}: {key}"
                assert version == POLICY_DOC_VERSIONS[key]


def test_the_cross_document_cases_are_exactly_the_annotated_two() -> None:
    multi = [case.blueprint.case_id for case in POLICY_CASES if len(case.blueprint.expects) > 1]
    assert multi == ["qa-04", "qa-07"]
    total = sum(len(case.blueprint.expects) for case in POLICY_CASES)
    assert total == EXPECTED_STAFF_CASES + 2, "两份预期文档各多出一格"


def test_the_annotation_table_is_complete_and_deduplicated() -> None:
    ids = [case.blueprint.case_id for case in POLICY_CASES]
    assert ids == [f"qa-{index:02d}" for index in range(1, EXPECTED_STAFF_CASES + 1)]
    assert len(set(ids)) == len(ids)
    questions = [case.blueprint.question for case in POLICY_CASES]
    assert len(set(questions)) == len(questions), "问句重复 ⇒ 两条用例在测同一件事，分母虚高"
    for case in POLICY_CASES:
        assert case.kind.strip() and case.focus.strip()
        assert case.blueprint.key_points, case.blueprint.case_id


def test_qa_11_is_a_key_point_case_flagged_as_a_refusal_probe() -> None:
    """第 11 条的建模：`RefusalReason` 没有「相关但没写这件事」那一档，所以不硬套。

    断的是**它没被伪装成拒答用例**——若有人顺手填 `expected_refusal`，`EvalCase` 会要求
    `key_points` 为空，那格「该说到哪几点」就消失了，而它正是这道题唯一的信息量。
    """
    probes = [case.blueprint.case_id for case in POLICY_CASES if case.refusal_probe]
    assert probes == ["qa-11"]
    case = policy_case_by_id("qa-11")
    assert case.blueprint.expected_refusal is None
    assert case.blueprint.expects == (("attendance", 1),)
    assert any("未规定" in point for point in case.blueprint.key_points)
    with pytest.raises(KeyError, match="qa-11-blind"):
        policy_case_by_id(f"qa-11{BLIND_SUFFIX}")


def test_blind_cases_are_derived_from_every_staff_case() -> None:
    assert len(POLICY_BLIND_BLUEPRINTS) == EXPECTED_STAFF_CASES
    staff_by_id = {case.case_id: case for case in POLICY_STAFF_BLUEPRINTS}
    for blind in POLICY_BLIND_BLUEPRINTS:
        source_id = blind.case_id.removesuffix(BLIND_SUFFIX)
        source = staff_by_id[source_id]
        assert blind.case_id == f"{source_id}{BLIND_SUFFIX}"
        assert blind.asks_as == "outsider", "负档的意义是换身份，不是换问句"
        assert blind.question == source.question
        assert blind.expects == (), "期望与禁召回同时成立 ⇒ 这格永不可能满足"
        assert blind.forbids == source.expects
        assert blind.key_points == ()
        assert blind.expected_refusal is RefusalReason.NO_RELEVANT_SOURCES
        assert blind.positive_control == source_id, "负断言缺正对照就是「一句都没答」也算通过"


def test_the_dataset_builds_and_keeps_declaration_order() -> None:
    dataset = build_policy_dataset(_resolver())
    assert len(dataset.cases) == EXPECTED_TOTAL_CASES
    assert {case.k for case in dataset.cases} == {DEFAULT_K}
    assert dataset.case_ids() == tuple(blueprint.case_id for blueprint in POLICY_BLUEPRINTS)
    assert dataset.case_ids()[:EXPECTED_STAFF_CASES] == tuple(
        case.blueprint.case_id for case in POLICY_CASES
    )


def test_the_unasked_document_is_exactly_the_onboarding_key() -> None:
    """07 有正文、会进索引，但没有任何一条标注考它。钉字面值而不是只信派生函数。"""
    assert unasked_doc_keys() == frozenset({"onboarding"})


def test_the_unasked_set_shrinks_when_a_case_references_it() -> None:
    """派生侧的另一半：补了题，那句「这篇没考」要跟着变，否则函数就只是注释的别名。"""
    extra = PolicyCase(
        blueprint=dataclasses.replace(
            POLICY_CASES[0].blueprint,
            case_id="qa-13",
            expects=(("onboarding", 1),),
        ),
        kind="补测",
        focus="入职与试用期",
    )
    assert unasked_doc_keys([*POLICY_CASES, extra]) == frozenset()


def test_an_undeclared_surplus_key_still_bites() -> None:
    """`declared_unreferenced` 是**口子不是关掉第四条**：多给一格没声明的键仍然抛。"""
    resolver = _resolver()
    resolver[("travel", 2)] = (900, 901)
    with pytest.raises(ValueError, match="未被任何用例引用"):
        build_policy_dataset(resolver)


def test_a_resolver_missing_a_declared_key_is_rejected() -> None:
    """装配少种一篇（连「没人考」那篇也没种）⇒ 抛，而不是让指纹对不上才发现。"""
    resolver = _resolver()
    del resolver[("onboarding", 1)]
    with pytest.raises(ValueError, match="resolver 里根本没有"):
        build_policy_dataset(resolver)


def test_declaring_a_referenced_key_is_rejected() -> None:
    """反向：把一个真被引用的键塞进声明表 ⇒ 抛（否则「没人考」那句话开始说谎）。"""
    with pytest.raises(ValueError, match="实际有用例引用") as caught:
        dataset_from_blueprints(
            POLICY_STAFF_BLUEPRINTS,
            _resolver(),
            doc_versions=POLICY_DOC_VERSIONS,
            declared_unreferenced=(("travel", 1),),
        )
    assert "'travel'" in str(caught.value)


def test_the_fingerprint_ignores_order_and_tracks_content() -> None:
    docs = load_policy_docs()
    assert corpus_fingerprint(docs) == corpus_fingerprint(tuple(reversed(docs)))
    changed = tuple(
        dataclasses.replace(doc, text_sha256="0" * 64) if doc.key == "travel" else doc
        for doc in docs
    )
    assert corpus_fingerprint(changed) != corpus_fingerprint(docs)
    with pytest.raises(ValueError, match="docs 为空"):
        corpus_fingerprint(())


def test_the_fingerprint_literal_is_pinned() -> None:
    assert corpus_fingerprint(load_policy_docs()) == PINNED_FINGERPRINT


def test_loading_twice_yields_the_same_projection() -> None:
    """确定性：同一份磁盘状态两次加载逐字段相等。不等就是有人在加载里塞了时序或集合迭代序。"""
    first, second = load_policy_docs(), load_policy_docs()
    assert first == second
    assert corpus_fingerprint(first) == corpus_fingerprint(second)


def test_the_corpus_directory_is_not_gitignored() -> None:
    """这十份文件的价值是跨机器可比，而 `.gitignore` 里恰好有一条 `data/`（匹配任意层级）。

    判据只覆盖**目录名形式**的规则（`foo/` 与裸 `foo`），那正是最容易撞上的那一族——把语料
    目录改名成 `data` 就是它。完整实现 gitignore 语义不是一发用例该付的代价，所以真判据另有
    一条：`git check-ignore -v src/kb/evaluation/policies/` 应退 1（无匹配）。
    """
    lines = (REPO_ROOT / ".gitignore").read_text("utf-8").splitlines()
    blocked = {
        line.strip().rstrip("/").removeprefix("/")
        for line in lines
        if line.strip()
        and not line.strip().startswith("#")
        and not line.strip().startswith("!")
        and "/" not in line.strip().rstrip("/")
    }
    assert POLICY_DIR_NAME not in blocked
    assert "policies" in str(default_policy_root())
    assert default_policy_root().is_dir()


def test_the_module_keeps_the_pure_layer_contract() -> None:
    """`evaluation/` 全树不得出现 `Session` 与 ORM 模型（`test_eval_layering.py` 按 AST 执行）。

    这里补一发只针对本模块的：它读文件系统，所以最容易被人顺手接上「从库里读正文」那条路。
    """
    source = Path(policy_corpus.__file__).read_text("utf-8")
    for token in ("Session", "from kb.db", "import kb.db", "sqlalchemy"):
        assert token not in source, token


def test_caseblueprint_is_reused_not_duplicated() -> None:
    """本族走的是 `corpus.CaseBlueprint`，没有第二套标注词汇。

    这条断的是**类型同一**而不是「形状差不多」：两套并行词汇会让 resolver 的四向报错只在一侧
    成立，而分叉的代价是「清库漏掉的残留行照样参与召回」，红点落在别的用例上。
    """
    assert all(isinstance(case.blueprint, CaseBlueprint) for case in POLICY_CASES)
    assert all(isinstance(blueprint, CaseBlueprint) for blueprint in POLICY_BLUEPRINTS)
