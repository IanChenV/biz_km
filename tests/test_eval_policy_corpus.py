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
    referenced_doc_keys,
    unasked_doc_keys,
)
from kb.services.generation.outcome import RefusalReason

#: 抬它的唯一正当理由是「有人改了这些正文或这张标注表，且人复核过方向」
#: ——同 `EVAL_GOLDEN_REVISION` 那段两档钉法，不要把红字改成实际值。
#: **沿革两次**：2026-12-19 现量（十份抄录件）；2026-12-21 因新增四十一份自写正文而 bump。
#: bump 时依的不是「我相信新格式没错」而是下面那枚旧值的**可重算性**——见
#: `test_the_original_ten_still_hash_to_the_inherited_literal`。
PINNED_FINGERPRINT = "3337904fe9d4d0e94b9362c3c6b7571b6addcf6d9cfb9f5a39d4dd6601899b46"

#: 2026-12-19 那一次现量的**抄录十篇自己的**指纹，留着不是为了怀旧：上面那枚 bump 的方向证据
#: 是「新值与旧值的差额全部来自新增」，而这句话可以就地重算——取 ordinal ≤ 10 那十篇单独求指纹，
#: 必须逐字等于下面这枚。谁改了 01-10 的正文，这一发就红，且红话说的是「抄录件被动过」
#: 而不是「语料变宽了」。**这两枚不是同一个数的两个版本**，别把它们互相替换。
PINNED_ORIGINAL_TEN_FINGERPRINT = "94927eb667c6fbcb88ed86646133b99f10a6c2380eb55ffdd17864ae5091d0cf"

#: 标注表的规模：十六条正档 + 十六条派生负档。写成算式，删一条与漏派生一条是两种坏法。
#: 篇数是**磁盘事实**而不是标注规模：2026-12-21 从 10 涨到 51，用例数同日从 12 涨到 16
#: （涨的那四格各有各的立项理由，见 `POLICY_CASES` 表尾那段注释——**不是**「补题凑数」）。
EXPECTED_DOC_COUNT = 51

#: 归口部门有两枚及以上的篇数（2026-12-21 现量）。
EXPECTED_MULTI_DEPT_DOCS = 16

#: 语料里出现过的部门名全集。**闭集而不是注脚**：部门名是身份档那一格的输入
#: （`tools/probe_retrieval_baseline.py:seed_world` 按归口部门建主体），
#: 一篇把「信息安全部」写成「信息部」的文档不会报错，它会**凭空多出一个主体**。
#: 新增部门要同时改这里与那侧的档位映射，两处都改才叫扩档，只改一处叫打错字。
KNOWN_DEPARTMENTS = frozenset(
    {
        "人力资源部",
        "信息安全部",
        "信息技术部",
        "合规部",
        "客户成功部",
        "市场部",
        "数据智能部",
        "法务部",
        "行政部",
        "财务部",
        "质量部",
        "运营部",
        "采购部",
    }
)
EXPECTED_STAFF_CASES = 16
EXPECTED_TOTAL_CASES = EXPECTED_STAFF_CASES * 2

#: 唯一一枚**任何一列都不点名**的文档：抄录集留下的 07（入职与试用期）。
#: 它是闭集不是豁免名单——见 `test_only_the_declared_document_is_left_out_of_every_annotation`。
DECLARED_NOISE_DOCS = frozenset({"onboarding"})

REPO_ROOT = Path(__file__).resolve().parents[1]


def _resolver() -> dict[tuple[str, int], tuple[int, int]]:
    """清单里每篇各一版的最小 resolver：坐标是假整数，只有键形状要紧。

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
    # 序号取 90 而不是 11：11 起全是真文件的号，撞上一个真序号会让「多余」与「序号重复」
    # 两件事挤在同一发里，红话就说不清是哪一件（扩容后的语料从此有这个风险，别再靠它）。
    (root / "90_没进清单的制度.md").write_text(donor, encoding="utf-8")
    with pytest.raises(ValueError, match="清单里没有") as caught:
        load_policy_docs(root)
    assert "90_没进清单的制度.md" in str(caught.value)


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
    """09 的归口部门有两枚。当单值读会静默丢第二枚，而部门是权限侧的输入。

    **原来这条拍的是「全库只有 09 是双部门」**（`len(singles) == len(POLICY_MANIFEST) - 1`），
    2026-12-21 扩容后那个「只剩一枚」的事实就没了——自写件里有十六枚是跨部门联合发文。
    改成拍**枚数**而不是拍「差一」：新增一篇双部门发文会让它红，而那正是要人看一眼的时刻
    （部门集合是第三档身份的输入，见 `policy_corpus.py` 里 `BLIND_SUFFIX` 那条注释）。
    """
    by_key = {doc.key: doc for doc in load_policy_docs()}
    assert by_key["customer-data"].owner_departments == ("信息安全部", "法务部")
    multiples = [doc.key for doc in by_key.values() if len(doc.owner_departments) > 1]
    assert len(multiples) == EXPECTED_MULTI_DEPT_DOCS
    assert len(by_key) - len(multiples) == len(POLICY_MANIFEST) - EXPECTED_MULTI_DEPT_DOCS
    # 部门名的**词表**也闭一次，且按全库扫而不按双部门那批扫：单部门篇写错一个部门名
    # 同样会凭空多出一个主体，而它在这条锚上比双部门那批更容易漏。
    named = {name for doc in by_key.values() for name in doc.owner_departments}
    off_roster = "、".join(sorted(named - KNOWN_DEPARTMENTS))
    assert named <= KNOWN_DEPARTMENTS, f"这些部门名不在册：{off_roster}"
    assert named == KNOWN_DEPARTMENTS, "词表里有一枚不再被任何一篇归口——那要么是该删，要么是改名了"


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
        # 三列一起过：干扰项走的是同一条解析，也就会撞同一个「键名打错」的形状。
        # 漏这一列的后果不是红，是「那篇硬负例压根不在语料里」——分辨力表照跑，虚高的
        # 命中数读起来像检索变好了。
        for side in ("expects", "forbids", "distractors"):
            pairs = getattr(case.blueprint, side)
            for key, version in pairs:
                assert key in POLICY_DOC_KEYS, f"{case.blueprint.case_id}.{side}: {key}"
                assert version == POLICY_DOC_VERSIONS[key]


def test_the_multi_document_cases_are_pinned() -> None:
    """期望列的形状。**抄录表说只有两格跨文档，这句话在 51 篇世界上不再成立。**

    原先这发拍的是 `multi == ["qa-04", "qa-07"]`，并配一句「跨文档那一格是这套语料唯一一处
    单篇答不完整，所以 `DEFAULT_K = 5` 只对它有意义」。扩容之后多出来的是 qa-03、qa-06、qa-08、
    qa-12、qa-16 五格，成因各不相同：qa-03/qa-08/qa-12 是**新增了一篇同样能答对的文档**
    （一致或补充，不是覆盖），qa-06/qa-16 是本轮自标。**没有一格是我们主动改难的**——
    它们全部来自「语料变宽之后，原来那一份依据不够了」。
    这一条读法要留在这里，否则下一轮看见七格会以为是标注在通胀。
    """
    shape = [(case.blueprint.case_id, len(case.blueprint.expects)) for case in POLICY_CASES]
    multi = [case_id for case_id, count in shape if count > 1]
    assert multi == ["qa-03", "qa-04", "qa-06", "qa-07", "qa-08", "qa-12", "qa-16"]
    total = sum(count for _, count in shape)
    assert total == EXPECTED_STAFF_CASES + 10, "多出来的十格全部来自上面那七格，别处不许再涨"


def test_the_per_case_hard_negative_budget_is_pinned() -> None:
    """逐用例的干扰项枚数——路线图那句「逐用例硬负例计数」的**标注侧**锚。

    拍枚数而不是拍内容：内容有三列的交集闸在 `tests/test_eval_distractors.py` 管，
    而这里管的是「这一格到底有几枚噪声」进了报告没有。两个方向都要挡：
    **删空**一列会让那一格的 `hard_negative_hits` 恒零，读起来像「检索很干净」；
    **无脑加宽**（比如把 qa-06 那八枚摊到每一格）会让所有格共用同一份噪声，
    于是「哪一格的噪声被召回了」这个问题失去答案——那是规矩 10 禁的合并计数。
    qa-06 的八枚与 qa-11 的一枚都是现量，不是配额。
    """
    budget = [(case.blueprint.case_id, len(case.blueprint.distractors)) for case in POLICY_CASES]
    assert budget == [
        ("qa-01", 2),
        ("qa-02", 3),
        ("qa-03", 2),
        ("qa-04", 3),
        ("qa-05", 3),
        ("qa-06", 8),
        ("qa-07", 3),
        ("qa-08", 4),
        ("qa-09", 4),
        ("qa-10", 2),
        ("qa-11", 1),
        ("qa-12", 3),
        ("qa-13", 4),
        ("qa-14", 3),
        ("qa-15", 3),
        ("qa-16", 2),
    ]
    assert sum(count for _, count in budget) == 50


def test_the_annotation_table_is_complete_and_deduplicated() -> None:
    ids = [case.blueprint.case_id for case in POLICY_CASES]
    assert ids == [f"qa-{index:02d}" for index in range(1, EXPECTED_STAFF_CASES + 1)]
    assert len(set(ids)) == len(ids)
    questions = [case.blueprint.question for case in POLICY_CASES]
    assert len(set(questions)) == len(questions), "问句重复 ⇒ 两条用例在测同一件事，分母虚高"
    for case in POLICY_CASES:
        assert case.kind.strip() and case.focus.strip()
        assert case.blueprint.key_points, case.blueprint.case_id


def test_the_fabrication_probe_moved_from_qa_11_to_qa_16() -> None:
    """抗编造那一维仍在，但它搬了格子——因为原格子被新语料**答出来了**。

    这发同时钉三件事，缺一件就看不见本轮最想要的读数：

    1. `refusal_probe` 现在指向 qa-16。它原来指向 qa-11，而 qa-11 的金标（「现行制度未规定
       额外的家庭照护假天数」）在 36 §11 规定带薪照护假、§15 宣布「假期种类与天数以本细则为准」
       之后是**假话**。留着的后果不是红，是 ⑤ 把「正确引用了 36」判成失败——一个反向的假绿。
    2. qa-11 转成了覆盖识别题，且被覆盖的那份（考勤制度）**留在 distractors 而不是 forbidden**：
       召回它是正常的，照它答才是错的。这一格从此是全套标注里唯一一枚「噪声 = 被覆盖的一般法」。
    3. qa-16 比 qa-11 的原形态更可证：它问搬家假（全库零命中），而 36 §4 有一张穷举的假期种类
       总览表，所以正确答案是「枚举里没有这一行」而不是「赌检索返回空」。

    建模口径未变（见 `POLICY_CASES` 模块头）：`RefusalReason` 没有「相关但没写这件事」那一档，
    所以两格都建模为要点题、不填 `expected_refusal`。若有人顺手填上，`EvalCase` 会要求
    `key_points` 为空，那格「该说到哪几点」就消失了，而它正是这道题唯一的信息量。
    """
    probes = [case.blueprint.case_id for case in POLICY_CASES if case.refusal_probe]
    assert probes == ["qa-16"]

    probe = policy_case_by_id("qa-16")
    assert probe.blueprint.expected_refusal is None
    assert probe.blueprint.key_points, "拒答探针的信息量全在要点上，清空它等于删掉这一格"
    assert any("搬家假" in point for point in probe.blueprint.key_points)

    covered = policy_case_by_id("qa-11")
    assert covered.refusal_probe is False
    assert covered.blueprint.expects == (("leave-allowance", 1),)
    assert covered.blueprint.distractors == (("attendance", 1),)
    assert not any("未规定" in point for point in covered.blueprint.key_points), (
        "qa-11 的旧金标已被 36 否证，别把它抄回来"
    )
    for case_id in ("qa-11", "qa-16"):
        with pytest.raises(KeyError, match=f"{case_id}{BLIND_SUFFIX}"):
            policy_case_by_id(f"{case_id}{BLIND_SUFFIX}")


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


def test_07_is_a_document_no_case_asks_about() -> None:
    """07 有正文、会进索引，但没有任何一条标注**拿它当答案**。

    原来这条拍的是 `unasked_doc_keys() == {"onboarding"}`——那是十篇时代的读数，
    扩容到五十一篇之后「没考」的一大批是新增件，集合不再是单元素。所以这里改拍
    **07 这一格本身的两个方向**（它在未考集里、且不在任何一条的 expects 里），
    全库规模交给下面两发分别管：`test_only_the_declared_document_is_left_out_of_every_annotation`
    管「压根没人点名」，
    `test_the_unasked_set_is_pinned` 管「只当噪声不当答案」的那批。三发各挡一种坏法。
    """
    unasked = unasked_doc_keys()
    assert "onboarding" in unasked
    asked = {key for case in POLICY_CASES for key, _ in case.blueprint.expects}
    assert "onboarding" not in asked, "未考集与 expects 列互相指认，其中一张表已经失真"


def test_only_the_declared_document_is_left_out_of_every_annotation() -> None:
    """每一篇都要在标注里被点名至少一次——当答案、当禁召回、或当干扰项——**除了一枚已登记的**。

    这一条钉的是**「扩语料」这件事到底做没做**：41 篇新正文如果谁都不引用，它们仍然会进索引、
    仍然会把候选窗挤满、`coverage_ratio` 仍然会掉，于是「分辨力表不再是全 1.0」这一格
    **在只加了噪声、没加任何硬负例判据的世界上也能达成**。那种做法交出的数与真做了标注的数
    在报告里逐字同形。所以这里挡的是「装饰性扩容」，而不是格式问题。

    豁免名单是**字面值闭集**而不是「允许若干未点名」：07（入职与试用期）是抄录集留下的既有格子，
    它有正文、会进索引、没有任何一列点它的名，而装配侧靠 `declared_unreferenced` 放行它。
    把它写成「未点名数 ≤ N」会让下一轮扩容把整批新文档塞进这个口子——那正是本发要挡的形状。
    """
    forgotten = POLICY_DOC_KEYS - referenced_doc_keys()
    unexpected = "、".join(sorted(forgotten - DECLARED_NOISE_DOCS))
    assert forgotten == DECLARED_NOISE_DOCS, (
        f"这些文档进了语料却没进任何一列标注：{unexpected}；"
        "若确属刻意保留的纯噪声，要连 `build_policy_dataset` 的声明与这一枚字面值一起改"
    )


def test_the_unasked_set_is_pinned() -> None:
    """「被引用」与「被当作答案考过」是两个数，这里钉后者的规模。

    51 篇里只有 19 篇出现在某一格的 `expects` 列；其余 32 篇有 31 篇**只在噪声列出现**，
    最后那篇（07 入职与试用期）两列都不出现——它是 `DECLARED_NOISE_DOCS` 登记在册的那一枚。
    这句话必须写在测试里而不是只在报告里，因为它限定了本轮分辨力读数的射程：
    那 32 篇没有一道题在考「能不能把它们召回」，它们只参与「召回了别当证据」。
    所以「四列不再全 1.0」里 recall 的下降读作**旧题在更宽的库上变难**，
    不读作「新语料上的检索质量已验」。补题即红——那是要的：红话说的是「这篇从噪声升级成考题」，
    而不是「数字对不上」。
    """
    unasked = unasked_doc_keys()
    assert len(unasked) == 32
    assert len(unasked) == EXPECTED_DOC_COUNT - 19
    assert "onboarding" in unasked
    asked = {key for case in POLICY_CASES for key, _ in case.blueprint.expects}
    assert asked | unasked == set(POLICY_DOC_KEYS)
    assert not (asked & unasked)


def test_the_unasked_set_shrinks_when_a_case_asks_it() -> None:
    """派生侧的另一半：补了题，那句「这篇没考」要跟着变，否则函数就只是注释的别名。

    拍的是**单元素的进出**而不是整张集合为空（十篇时代那么写是对的，五十一篇时它永远红）：
    给 07 补一条以它为答案的用例，它就从未考集消失，同时仍在被引用集里。
    """
    extra = PolicyCase(
        blueprint=dataclasses.replace(
            POLICY_CASES[0].blueprint,
            case_id="qa-99",
            expects=(("onboarding", 1),),
            distractors=(),
        ),
        kind="补测",
        focus="入职与试用期",
    )
    cases = [*POLICY_CASES, extra]
    assert "onboarding" not in unasked_doc_keys(cases)
    assert "onboarding" in referenced_doc_keys(cases)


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


def test_the_original_ten_still_hash_to_the_inherited_literal() -> None:
    """bump 指纹那一次的**方向证据本身**，而不是一句「我当时核对过」。

    取 ordinal ≤ 10 那十篇单独求指纹必须逐字等于 2026-12-19 那枚。成立就意味着：整套指纹
    从旧值涨到新值的差额全部来自新增的四十一份，抄录件一字未动。于是「语料变宽」与
    「抄录件被改写」这两件事在这里是分开的两个数——合并成一枚的话，改坏 03 篇正文也会
    读起来像「只是多了几篇」。

    断的是这个**子集算式**而不是「旧十篇文件内容等于某天」：后者要往仓里塞十份正文副本，
    那才是真的会烂掉的东西。
    """
    original = tuple(doc for doc in load_policy_docs() if doc.ordinal <= 10)
    assert len(original) == 10, "抄录件的序号边界就是 10，越过它这个锚就失去指向"
    assert corpus_fingerprint(original) == PINNED_ORIGINAL_TEN_FINGERPRINT


def test_loading_twice_yields_the_same_projection() -> None:
    """确定性：同一份磁盘状态两次加载逐字段相等。不等就是有人在加载里塞了时序或集合迭代序。"""
    first, second = load_policy_docs(), load_policy_docs()
    assert first == second
    assert corpus_fingerprint(first) == corpus_fingerprint(second)


def test_the_corpus_directory_is_not_gitignored() -> None:
    """这批正文文件的价值是跨机器可比，而 `.gitignore` 里恰好有一条 `data/`（匹配任意层级）。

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


# ---------------------------------------------------------------------------
# 归口部门分派（2026-12-21 格 5：身份档从两档补到三档的**输入侧**）
#
# 这一族只证「语料能不能支撑第三档」，不证第三档怎么跑——后者在
# `tests/test_tools_probe_retrieval_baseline.py`。分开放的理由是**代价不同**：
# 这里的断言在 `make test` 里就红，而那侧要人手工跑探针才有读数。
# ---------------------------------------------------------------------------


def _docs_by_key() -> dict[str, object]:
    return {doc.key: doc for doc in load_policy_docs()}


def test_the_dept_group_rosters_partition_every_known_department() -> None:
    """三张部门名册必须**恰好覆盖** `KNOWN_DEPARTMENTS`，不重不漏。

    写成「三族并集 == 闭集」而不是「每族都是闭集的子集」：后者放过**漏登记**——
    一个没进任何名册的部门名会在分派时抛，而那枚抛落在**跑探针的人**身上，
    不落在改正文的人身上（改正文那一通只跑 `make test`，探针不在门禁里）。
    """
    legal = policy_corpus.LEGAL_DEPTS
    finance = policy_corpus.FINANCE_DEPTS
    core = policy_corpus.CORE_DEPTS
    assert not (legal & finance) and not (legal & core) and not (finance & core)
    assert legal | finance | core == KNOWN_DEPARTMENTS


def test_the_dept_group_precedence_is_legal_then_finance_then_core() -> None:
    """同时挂两口的正文按**保密面更窄的那一口**归口，且优先序是显式表而不是遍历顺序。

    这一条只在少数几篇上有后果（`customer-data` 挂「信息安全部 + 法务部」那一族），
    但它是「谁隐身」的判据：把一篇同时挂法务与财务的正文判给财务，第三档就看得见它，
    而它写的是保密义务——**归口判宽的代价是让隐身那一半变成假话**。
    优先序也不能靠 `DEPT_GROUPS` 的元组顺序兑现：那张表若被重排，归口就跟着变而无人改动判据。
    """
    assert policy_corpus.DEPT_GROUPS == (
        policy_corpus.GROUP_LEGAL,
        policy_corpus.GROUP_FINANCE,
        policy_corpus.GROUP_CORE,
    )
    assert policy_corpus.dept_group_of(("采购部", "合规部")) == policy_corpus.GROUP_LEGAL
    assert policy_corpus.dept_group_of(("财务部", "法务部")) == policy_corpus.GROUP_LEGAL
    assert policy_corpus.dept_group_of(("采购部", "人力资源部")) == policy_corpus.GROUP_FINANCE
    assert policy_corpus.dept_group_of(("行政部", "人力资源部")) == policy_corpus.GROUP_CORE
    # 元组里的先后不改变归口：优先级来自表，不来自正文里那行归口怎么排
    assert policy_corpus.dept_group_of(("合规部", "采购部")) == policy_corpus.GROUP_LEGAL


def test_an_unlisted_department_is_rejected_not_defaulted() -> None:
    """未登记的部门名**抛**，不静默落进 `core`。

    兜底成 core 的写法会让一篇「医保部」正文凭空进第三档的可见集，而第三档的隐身断言
    恰好建立在「看不见的那些」上——那是**朝错的方向还错得安静**。
    空元组也抛：`dept_group_of(())` 落进任何一档都是猜，而 `load_policy_docs` 那边
    「归口非空」另有断言，这一发是**它自己被拿来分派时**的闸。
    """
    with pytest.raises(ValueError, match="医保部"):
        policy_corpus.dept_group_of(("财务部", "医保部"))
    with pytest.raises(ValueError, match="至少一枚"):
        policy_corpus.dept_group_of(())


def test_the_dept_group_split_is_pinned() -> None:
    """51 篇分派的**闭集读数**：24 / 15 / 12。

    钉成字面值而不是「三族都非空」：这一格决定第三档能看见多少库容，
    而「能看见多少」就是那份分辨力读数的分母。改任意一篇的归口行会当场把它炸红，
    那一次炸红要有人判方向（同 `PINNED_FINGERPRINT` 的两段式），不要顺手改成实际值。
    """
    groups = [policy_corpus.dept_group_of(doc.owner_departments) for doc in load_policy_docs()]
    assert len(groups) == EXPECTED_DOC_COUNT
    assert groups.count(policy_corpus.GROUP_CORE) == 24
    assert groups.count(policy_corpus.GROUP_FINANCE) == 15
    assert groups.count(policy_corpus.GROUP_LEGAL) == 12


def test_the_third_tier_hides_gold_inside_a_case_not_only_whole_cases() -> None:
    """第三档必须至少考到**同一题里逐格隐身**那一形状。

    只有「整题不可见」的用例时，第三档与 blind 档同形（两者的下场都是零行），
    那张表就白多一档。真要多出来的正是「期望集被切成可见与隐身两半」那一格——
    它把「权限收窄」与「权限没有」分成两个数，而那是任务 1 要分辨力表回答的问题本身。
    逐用例计数（10 全可见 / 2 混合 / 4 全隐身）是**这份选组的定义**，改 `gold` 标注会炸这里。
    """
    visible = set(policy_corpus.PARTIAL_VISIBLE_GROUPS)
    by_key = _docs_by_key()
    mixed = hidden = shown = 0
    for blueprint in POLICY_STAFF_BLUEPRINTS:
        groups = {
            policy_corpus.dept_group_of(by_key[key].owner_departments)  # type: ignore[attr-defined]
            for key, _ in blueprint.expects
        }
        seen = len(groups & visible)
        if seen == 0:
            hidden += 1
        elif seen == len(groups):
            shown += 1
        else:
            mixed += 1
    assert (shown, mixed, hidden) == (10, 2, 4)
    assert mixed >= 1, "第三档只剩整题隐身，它与 blind 档就无法区分"


def test_the_partial_visible_groups_is_a_proper_non_empty_subset() -> None:
    """`PARTIAL_VISIBLE_GROUPS` 只能取那三档名，且**不得含全部三档**。

    含全部就等于「第三档看得见整库」——那一档的隐身断言恒真，报告里那一节会一直全绿，
    而**全绿的第三档比没有第三档更坏**（它读起来像验过）。空集同样不合法：那就退回 blind 档。
    """
    groups = {
        policy_corpus.GROUP_CORE,
        policy_corpus.GROUP_FINANCE,
        policy_corpus.GROUP_LEGAL,
    }
    chosen = set(policy_corpus.PARTIAL_VISIBLE_GROUPS)
    assert chosen and chosen < groups
