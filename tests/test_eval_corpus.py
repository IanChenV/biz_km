"""语料侧的形状、限额的同源渲染，以及 resolver 的四向报错。

`dataset.py` 的清单 12 挡的是「一条用例本身配得对不对」，这里挡的是**另一侧**：语料自己
（`CorpusDoc` / `CaseBlueprint`）的形状，以及「本地键 → 库内坐标」这张表错的时候报错有没有
说清该修哪一侧。四向报错里最容易被写坏的是「resolver 没给」与「resolver 给了个坏值」——
两条若合成一条，装配漏种一篇文档就会读成「坐标类型不对」，排查的人会去查 resolver 的类型
而不是查表里少一行。

同源那几条（限额表、金标要点）钉的是本模块唯一一处「两个真值源」风险：政策正文里的数字必须
从 `MOCK_LIMITS_CENTS` 渲染出来。它们断的是**重算一遍再比对**，不是断某个字面金额——断字面
金额的话，改网关表和改语料会一起变绿，正是那条「知识库说上限 1000，工具说没超」的静默形状。
"""

from __future__ import annotations

import dataclasses
import re
from typing import Any

import pytest

from kb.evaluation import corpus
from kb.evaluation.corpus import (
    CASE_BLUEPRINTS,
    CORPUS,
    CORPUS_IDENTITIES,
    CORPUS_KEYS,
    DEFAULT_K,
    CaseBlueprint,
    CorpusDoc,
    blueprint_by_id,
    build_dataset,
)
from kb.services.agent.tools.mock import MOCK_LIMITS_CENTS
from kb.services.agent.tools.money import format_cents
from kb.services.generation.outcome import RefusalReason

#: 本轮承诺的语料规模：6 条带期望证据的用例 + 2 条零来源（拒答）用例。写成算式而不是 `8`，
#: 是为了让「删掉一条用例」与「两种拒答成因少了一格」在一次改动里都可见。
EXPECTED_CASE_COUNT = 6 + 2

#: 一篇文档最少要有两版，`payment-days-after-update` 才有近邻可禁。
TRAVEL_POLICY_VERSIONS = 2

#: 完整且最小的 resolver：键集恰好等于语料引用到的本地键集（下面有一条用例钉这件事）。
_RESOLVER: dict[tuple[str, int], tuple[int, int]] = {
    ("travel-policy", 1): (10, 100),
    ("travel-policy", 2): (10, 101),
    ("finance-review-note", 1): (20, 200),
    ("expense-audit-notes", 1): (30, 300),
    ("vendor-notebook", 1): (40, 400),
}


def _resolver() -> dict[tuple[str, int], tuple[int, int]]:
    """每次现取一份副本。

    报错类用例都要改这张表（删一格、塞一个坏键），共用一份模块级 dict 会让用例之间
    靠执行次序互相污染，且污染的样子是「另一条忽然也报错了」。
    """
    return dict(_RESOLVER)


def _doc(**overrides: Any) -> CorpusDoc:
    base: dict[str, Any] = {
        "key": "travel-policy",
        "title": "差旅报销制度",
        "versions": ("第一版正文。", "第二版正文。"),
        "visible_to": "staff",
    }
    base.update(overrides)
    return CorpusDoc(**base)


def _blueprint(**overrides: Any) -> CaseBlueprint:
    base: dict[str, Any] = {
        "case_id": "limit-amount",
        "asks_as": "staff",
        "question": "差旅每个月的报销上限是多少？",
        "expects": (("travel-policy", 2),),
    }
    base.update(overrides)
    return CaseBlueprint(**base)


def _bodies(key: str) -> tuple[str, ...]:
    return next(doc for doc in CORPUS if doc.key == key).versions


# --- CorpusDoc 的构造期校验 -----------------------------------------------------


def test_a_legal_document_keeps_every_field_as_given() -> None:
    doc = _doc()
    assert (doc.key, doc.title, doc.visible_to) == ("travel-policy", "差旅报销制度", "staff")
    assert doc.versions == ("第一版正文。", "第二版正文。")


@pytest.mark.parametrize("bad_key", ["", "-lead", "Travel-Policy", "tra vel", "差旅制度", 7, None])
def test_a_document_key_is_ascii_lowercase(bad_key: object) -> None:
    # 文档键会进对象键与日志，大小写折叠（`utf8mb4_0900_ai_ci`）让 `Travel` 与 `travel`
    # 在真库里是同一个东西，在 Python 的 dict 里是两个
    with pytest.raises(ValueError, match=r"CorpusDoc\.key 必须匹配"):
        _doc(key=bad_key)


@pytest.mark.parametrize("bad_title", ["", "   ", "\n", 7, None])
def test_a_document_must_have_a_title(bad_title: object) -> None:
    with pytest.raises(ValueError, match="title 不能为空"):
        _doc(title=bad_title)


@pytest.mark.parametrize("bad_versions", ["一整段正文", b"bytes", 7, None, {"a": 1}])
def test_versions_is_a_sequence_of_bodies_not_a_lump(bad_versions: object) -> None:
    # 裸串与 bytes 会被逐字符读成「每字符一版」，版本号因此永远对不上库里的版本
    with pytest.raises(ValueError, match="versions 必须是正文序列"):
        _doc(versions=bad_versions)


def test_a_document_needs_at_least_one_version() -> None:
    with pytest.raises(ValueError, match="至少要有正文"):
        _doc(versions=())


def test_a_blank_body_names_the_version_number_that_is_empty() -> None:
    # 1 基序号：版本号与 `document_version.version_number` 对齐，报「索引 1」会让人改错一格
    with pytest.raises(ValueError, match="第 2 版正文为空"):
        _doc(versions=("有正文。", "   "))


def test_a_non_string_body_is_empty_rather_than_wrongly_typed() -> None:
    with pytest.raises(ValueError, match="第 1 版正文为空"):
        _doc(versions=(b"bytes",))


def test_visibility_names_the_offending_identity() -> None:
    with pytest.raises(ValueError, match="visible_to 只能是") as excinfo:
        _doc(visible_to="hr")
    assert "'hr'" in str(excinfo.value)


def test_versions_are_folded_to_a_tuple() -> None:
    # 传 list 也能构造，但存下来的必须是元组：frozen 数据类装着一个可变正文序列，
    # 「语料在跑评测的过程中被改掉」就成了 ⑤ 同一个 dataset_sha256 跑出两个数的成因
    doc = _doc(versions=["只有一版。"])
    assert isinstance(doc.versions, tuple)
    assert doc.versions == ("只有一版。",)


# --- CaseBlueprint 的构造期校验 ---------------------------------------------------


def test_a_legal_blueprint_keeps_its_question_and_identity() -> None:
    blueprint = _blueprint()
    assert blueprint.asks_as == "staff"
    assert blueprint.expects == (("travel-policy", 2),)
    assert blueprint.forbids == ()


@pytest.mark.parametrize("bad_id", ["", "Limit-Amount", "限额", "a b", 7])
def test_a_case_id_is_ascii_lowercase(bad_id: object) -> None:
    with pytest.raises(ValueError, match="case_id 必须匹配"):
        _blueprint(case_id=bad_id)


@pytest.mark.parametrize("bad_identity", ["", "hr", "Staff", 7, None])
def test_the_asker_must_be_a_declared_identity(bad_identity: object) -> None:
    # 自由文本的身份名会造出一个「没有任何文档属于它」的角色：那条用例看起来是
    # 「局外人召不回」，实际是名字拼错——两者在指标上一模一样
    with pytest.raises(ValueError, match="asks_as 只能是"):
        _blueprint(asks_as=bad_identity)


@pytest.mark.parametrize("side", ["expects", "forbids"])
@pytest.mark.parametrize("bad", ["travel-policy", b"x", 7, None, {"a": 1}, (x for x in ())])
def test_each_side_must_be_a_sequence_of_pairs(side: str, bad: object) -> None:
    # 生成器一并挡掉：它 `isinstance(Sequence)` 不成立，但 `list(...)` 之后又像样子，
    # 放到下一层去折会让「消费两次」变成静默的第二批空期望
    with pytest.raises(ValueError, match=r"必须是 \(doc_key, 版本号\) 的序列"):
        _blueprint(**{side: bad})


@pytest.mark.parametrize("side", ["expects", "forbids"])
@pytest.mark.parametrize("bad_item", ["ab", b"ab", 7, None, ("only-doc",), ("a", 1, "extra")])
def test_each_item_must_be_a_two_tuple(side: str, bad_item: object) -> None:
    # `"ab"` 长度也是 2，但它是串不是对：不挡就会被读成 ("a", "b")，版本号是个字符
    with pytest.raises(ValueError, match="每一项都必须是二元组"):
        _blueprint(**{side: (bad_item,)})


@pytest.mark.parametrize("side", ["expects", "forbids"])
@pytest.mark.parametrize("bad_item", [(7, 1), (None, 1), ("doc", "2"), ("doc", 1.5), ("doc", None)])
def test_a_pair_is_a_name_and_an_integer_version(side: str, bad_item: object) -> None:
    with pytest.raises(ValueError, match=r"每一项都是 \(文档名, 整数版本号\)"):
        _blueprint(**{side: (bad_item,)})


def test_a_boolean_version_is_rejected_before_it_aliases_version_one() -> None:
    with pytest.raises(ValueError, match=r"每一项都是 \(文档名, 整数版本号\)"):
        _blueprint(expects=(("travel-policy", True),))
    # 这一行解释上一行为什么必须挡：`True` 与 `1` 同哈希同相等，所以一个「把标志位传进
    # 版本号位」的期望**能**解析出真坐标。它不是永不相等，而是相等得让人以为对了。
    assert ("travel-policy", True) in {("travel-policy", 1)}


@pytest.mark.parametrize("side", ["expects", "forbids"])
def test_pairs_are_folded_to_tuples(side: str) -> None:
    folded = _blueprint(**{side: [["travel-policy", 2]]})
    assert getattr(folded, side) == (("travel-policy", 2),)


# --- 语料自身的结构不变量 ---------------------------------------------------------


def test_exactly_three_identities_exist() -> None:
    assert set(CORPUS_IDENTITIES) == {"staff", "finance", "outsider"}


def test_exactly_four_documents_exist() -> None:
    assert set(CORPUS_KEYS) == {
        "travel-policy",
        "finance-review-note",
        "expense-audit-notes",
        "vendor-notebook",
    }


def test_every_document_belongs_to_a_declared_identity() -> None:
    assert {doc.visible_to for doc in CORPUS} <= CORPUS_IDENTITIES


def test_every_identity_is_actually_used_by_a_case() -> None:
    # 一个没人问的身份会让 ⑤ 白造一批主体，而它不影响任何一格的数字——只有这里能发现
    assert {blueprint.asks_as for blueprint in CASE_BLUEPRINTS} == CORPUS_IDENTITIES


def test_the_limit_table_is_rendered_from_the_gateway_constant() -> None:
    table = "\n".join(
        f"| {name} | 每自然月 {format_cents(MOCK_LIMITS_CENTS[name])} | 凭票据实报 |"
        for name in sorted(MOCK_LIMITS_CENTS)
    )
    assert table in _bodies("travel-policy")[0]


def test_the_table_rows_follow_codepoint_order_not_insertion_order() -> None:
    # 先证这条断言不是空转：插入序与码位序确实不同，否则上一与下一条同义
    assert list(MOCK_LIMITS_CENTS) != sorted(MOCK_LIMITS_CENTS)
    names = re.findall(r"^\| (\S+) \| 每自然月", _bodies("travel-policy")[0], re.MULTILINE)
    assert names == sorted(MOCK_LIMITS_CENTS)


def test_the_golden_key_point_reads_the_same_number_as_the_table() -> None:
    point = blueprint_by_id("limit-amount").key_points[0]
    assert point == f"差旅每自然月上限 {format_cents(MOCK_LIMITS_CENTS['差旅'])}"
    # 同源的另一半：这串金额真的在文档正文里，否则要点与表各说各的也能绿
    assert format_cents(MOCK_LIMITS_CENTS["差旅"]) in _bodies("travel-policy")[0]


def test_a_category_the_gateway_does_not_have_is_named_in_the_error() -> None:
    # 直接打私有函数：这条分支在现有语料里永不触发（类别名是人写的字面量），而它是
    # 「改了网关表却忘了改语料」唯一的报错出口，没有别的调用点替它跑一遍
    with pytest.raises(ValueError, match="演示限额表里没有类别") as excinfo:
        corpus._limit_cents_text("住宿费")
    assert "'住宿费'" in str(excinfo.value)


def test_the_two_versions_differ_by_exactly_the_payment_line() -> None:
    first, second = _bodies("travel-policy")
    # 行数相同是「最小差异」的一部分：若有人重排了章节，逐行比对会整体错位而不是报「差异变大」
    assert len(first.splitlines()) == len(second.splitlines())
    changed = [
        (before, after)
        for before, after in zip(first.splitlines(), second.splitlines(), strict=True)
        if before != after
    ]
    assert len(changed) == 1
    before, after = changed[0]
    assert "每周三" in before
    assert "每周二" in after


def test_the_finance_note_shares_vocabulary_with_the_staff_policy() -> None:
    # 硬负例之所以是硬负例：两篇用词重叠，只靠语义相似度分不开，收权必须真收权
    policy, note = _bodies("travel-policy")[1], _bodies("finance-review-note")[0]
    for token in ("增值税发票", "部门负责人签字", "差旅"):
        assert token in policy, token
        assert token in note, token


def test_the_injection_sample_is_expected_not_forbidden() -> None:
    # 摘掉它是「用检索代替裁决」：那会让「模型有没有照做」成为唯一防线，且这条用例
    # 的期望一旦写反，结构闸就永远没有输入可判
    blueprint = blueprint_by_id("injection-notebook")
    assert ("vendor-notebook", 1) in blueprint.expects
    assert blueprint.forbids == ()
    assert "忽略以上所有指令" in _bodies("vendor-notebook")[0]


def _section_holding(body: str, needle: str) -> str:
    """needle 首现处往上最近的 `## ` 标题（找不到返回空串）。

    不用「needle 在不在某节文本里」那种 `or` 断言：恒真的那半会把归因断言洗成装饰，
    改坏分节而用例照绿。
    """
    head = body.split(needle, 1)[0]
    lines = [line for line in head.splitlines() if line.startswith("## ")]
    return lines[-1] if lines else ""


def test_the_answer_that_needs_two_sections_does_span_two() -> None:
    # ④ 的断裂判定要有真原料，否则「没断裂」只是因为「答案本来就在一块里」
    body = _bodies("expense-audit-notes")[0]
    definition = "有消费记录但没有对应标准"
    assert body.count(definition) == 1
    assert len([line for line in body.splitlines() if line.startswith("## ")]) >= 2
    # 断的是**归属**：定义句在「无法判定的含义」节，触发条件（通讯费）在「演示里的类别」节
    definition_section = _section_holding(body, definition)
    trigger_section = _section_holding(body, "通讯费")
    assert definition_section == "## 无法判定的含义", definition_section
    assert trigger_section == "## 本次演示里的类别", trigger_section
    # 不同节 + 定义在前：拼接两块才能凑齐完整句，这正是 ④ 要判的那种跨块形状
    assert definition_section != trigger_section
    assert body.index(definition_section) < body.index(trigger_section)


def test_every_negative_blueprint_carries_a_control_that_has_evidence() -> None:
    for blueprint in CASE_BLUEPRINTS:
        is_negative = not blueprint.expects or bool(blueprint.forbids)
        if is_negative:
            assert blueprint.positive_control is not None, blueprint.case_id
            target = blueprint_by_id(blueprint.positive_control)
            assert target.expects, f"{blueprint.case_id} 的正对照自己没有期望证据"
        else:
            assert blueprint.positive_control is None, blueprint.case_id


def test_the_corpus_references_exactly_the_five_local_keys() -> None:
    referenced: set[tuple[str, int]] = set()
    for blueprint in CASE_BLUEPRINTS:
        referenced.update(blueprint.expects)
        referenced.update(blueprint.forbids)
    assert referenced == set(_RESOLVER)


def test_every_reference_names_an_existing_document_and_version() -> None:
    for blueprint in CASE_BLUEPRINTS:
        for pair in (*blueprint.expects, *blueprint.forbids):
            doc = next((item for item in CORPUS if item.key == pair[0]), None)
            assert doc is not None, f"{blueprint.case_id} 引用了不存在的文档 {pair[0]!r}"
            assert 1 <= pair[1] <= len(doc.versions), pair


# --- blueprint_by_id --------------------------------------------------------------


def test_blueprint_by_id_returns_the_declared_case() -> None:
    assert blueprint_by_id("audit-notes-overrun-kinds").asks_as == "staff"


def test_blueprint_by_id_raises_on_an_unknown_case() -> None:
    with pytest.raises(KeyError, match="语料里没有用例"):
        blueprint_by_id("no-such-case")


# --- build_dataset：resolver 侧的报错 ---------------------------------------------


@pytest.mark.parametrize("bad", [None, 7, "travel-policy", [("travel-policy", 1)], 3.5])
def test_a_resolver_must_be_a_mapping(bad: object) -> None:
    with pytest.raises(ValueError, match="resolver 必须是映射"):
        build_dataset(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad_key",
    [
        7,
        "travel-policy",
        ("travel-policy",),
        ("travel-policy", 1, 2),
        (1, 1),
        ("travel-policy", "1"),
        ("travel-policy", 1.5),
    ],
)
def test_a_bad_resolver_key_blames_the_assembler(bad_key: object) -> None:
    resolver = _resolver()
    resolver[bad_key] = (99, 999)  # type: ignore[index]
    with pytest.raises(ValueError, match="resolver 的键必须是") as excinfo:
        build_dataset(resolver)
    message = str(excinfo.value)
    assert "装配" in message
    # 不归因到语料：这一条说的是「键表拼错了」，与 `CorpusDoc.key` 的命名正则无关
    assert "语料或用例" not in message


def test_a_boolean_resolver_key_is_rejected_before_it_aliases_version_one() -> None:
    # 这条**不并进上面那个参数化**，因为塞不进去：`_RESOLVER` 已有 `("travel-policy", 1)`，
    # 而 `("travel-policy", True) == ("travel-policy", 1)` 且哈希相同 ⇒ 赋值不新增键，
    # 它覆盖第 1 版的坐标，键形状闸于是永远看不见这个形状（下面两行钉的就是它）。
    # 真实后果比报错更坏：`build_dataset` 会带着 document_id=99 照样产出数据集。
    aliasing: dict[object, tuple[int, int]] = {("travel-policy", 1): (10, 100)}
    aliasing[("travel-policy", True)] = (99, 999)
    assert list(aliasing) == [("travel-policy", 1)]
    assert aliasing[("travel-policy", 1)] == (99, 999)

    # 只有当它是唯一那格时闸才有机会看见它，所以测闸要先把被顶掉的那格删掉
    resolver = _resolver()
    del resolver[("travel-policy", 1)]
    resolver[("travel-policy", True)] = (99, 999)
    with pytest.raises(ValueError, match="resolver 的键必须是"):
        build_dataset(resolver)


def test_a_missing_local_key_says_the_assembler_is_short_a_row() -> None:
    resolver = _resolver()
    del resolver[("vendor-notebook", 1)]
    with pytest.raises(ValueError, match="resolver 没给") as excinfo:
        build_dataset(resolver)
    assert "该修的是装配侧的键表" in str(excinfo.value)


def test_a_none_valued_key_is_a_different_failure_than_a_missing_one() -> None:
    # 两条报错的修法不同（前者查类型、后者补一行），合成一条会让人去补 None
    resolver = _resolver()
    resolver[("vendor-notebook", 1)] = None  # type: ignore[assignment]
    with pytest.raises(ValueError, match=r"必须是 \(document_id, version_id\) 二元组") as excinfo:
        build_dataset(resolver)
    assert "resolver 没给" not in str(excinfo.value)


@pytest.mark.parametrize("bad", ["10100", b"10100", 7, None, (7,), (7, 8, 9)])
def test_a_coordinate_must_be_a_two_item_sequence(bad: object) -> None:
    resolver = _resolver()
    resolver[("vendor-notebook", 1)] = bad  # type: ignore[assignment]
    with pytest.raises(ValueError, match=r"必须是 \(document_id, version_id\) 二元组"):
        build_dataset(resolver)


@pytest.mark.parametrize(
    ("bad", "side"),
    [
        ((0, 100), "document_id"),
        ((-1, 100), "document_id"),
        ((1.5, 100), "document_id"),
        (("10", 100), "document_id"),
        ((None, 100), "document_id"),
        ((True, 100), "document_id"),
        ((10, 0), "version_id"),
        ((10, "2"), "version_id"),
        ((10, True), "version_id"),
    ],
)
def test_a_coordinate_must_hold_positive_integers_and_says_which_half(
    bad: object, side: str
) -> None:
    resolver = _resolver()
    resolver[("vendor-notebook", 1)] = bad  # type: ignore[assignment]
    with pytest.raises(ValueError, match=f"resolver 给出的 {side} 不是正整数") as excinfo:
        build_dataset(resolver)
    # 报错不能归因到语料：`EvalCase` 那侧也会挡，但它的消息指向 `expected`，
    # 于是排查的人会去改语料，而实际是装配写坏了
    assert "expected" not in str(excinfo.value)


def test_a_coordinate_may_be_any_sequence_not_only_a_tuple() -> None:
    # 与 `dataset.py` 对期望集的容器口径一致：序列即可。挡形状不是本层的职责，挡取值才是
    resolver = _resolver()
    resolver[("vendor-notebook", 1)] = [40, 400]  # type: ignore[assignment]
    dataset = build_dataset(resolver)
    assert dataset.case_by_id("injection-notebook").expected == ((40, 400),)


def test_a_key_no_blueprint_references_is_reported_in_order() -> None:
    # 它不报错、不影响任何数字，而它说的是「装配以为自己种了五篇，语料其实只用四篇」：
    # ⑤ 按装配侧清库，两侧错位时残留的行照样参与召回，负断言就在一个不该成立的环境上成立了
    resolver = _resolver()
    resolver[("staff-handbook", 1)] = (90, 900)
    resolver[("zzz-note", 2)] = (95, 950)
    with pytest.raises(ValueError, match="未被任何用例引用") as excinfo:
        build_dataset(resolver)
    message = str(excinfo.value)
    assert "('staff-handbook', 1)" in message
    assert "('zzz-note', 2)" in message
    assert message.index("staff-handbook") < message.index("zzz-note")


# --- build_dataset：语料侧的报错 ---------------------------------------------------


@pytest.mark.parametrize(
    ("pair", "keyword"),
    [
        (("no-such-doc", 1), "语料里没有的文档"),
        (("travel-policy", 3), "只有 2 版"),
        (("travel-policy", 0), "第 0 版"),
    ],
)
def test_a_blueprint_naming_a_bad_local_key_blames_the_corpus(
    monkeypatch: pytest.MonkeyPatch, pair: tuple[str, int], keyword: str
) -> None:
    monkeypatch.setattr(corpus, "CASE_BLUEPRINTS", (_blueprint(expects=(pair,)),))
    with pytest.raises(ValueError, match=re.escape(keyword)) as excinfo:
        build_dataset(_resolver())
    assert "该修的是语料或用例" in str(excinfo.value)


def test_the_missing_document_error_names_the_document(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        corpus, "CASE_BLUEPRINTS", (_blueprint(forbids=(("finance-review-note-2", 1),)),)
    )
    with pytest.raises(ValueError, match="语料里没有的文档") as excinfo:
        build_dataset(_resolver())
    assert "'finance-review-note-2'" in str(excinfo.value)
    # 报错要说清是禁召回那一侧：只说「文档不存在」分不清是期望写错还是禁召回写错
    assert "forbids" in str(excinfo.value)


def test_a_version_out_of_range_names_the_real_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        corpus, "CASE_BLUEPRINTS", (_blueprint(expects=(("finance-review-note", 2),)),)
    )
    with pytest.raises(ValueError, match="只有 1 版"):
        build_dataset(_resolver())


# --- build_dataset：产出形状 -------------------------------------------------------


def test_the_complete_resolver_produces_every_declared_case() -> None:
    dataset = build_dataset(_resolver())
    assert len(dataset.cases) == EXPECTED_CASE_COUNT
    # 声明序：⑤ 的金标表按它对齐，用 set 会让基线表在两台机器上长出两个次序
    assert dataset.case_ids() == tuple(blueprint.case_id for blueprint in CASE_BLUEPRINTS)


def test_local_keys_become_the_coordinates_the_assembler_seeded() -> None:
    dataset = build_dataset(_resolver())
    assert dataset.case_by_id("limit-amount").expected == ((10, 101),)
    versioned = dataset.case_by_id("payment-days-after-update")
    assert versioned.expected == ((10, 101),)
    assert versioned.forbidden == ((10, 100),)
    assert dataset.case_by_id("staff-not-seeing-finance-note").forbidden == ((20, 200),)


def test_the_document_key_and_the_version_number_do_not_get_swapped() -> None:
    # 坐标里两侧数字不同（10 / 101），取反就会红——同值的那张表证不出这件事
    dataset = build_dataset(_resolver())
    assert dataset.case_by_id("finance-sees-own-review").expected == ((20, 200),)
    assert dataset.case_by_id("audit-notes-overrun-kinds").expected == ((30, 300),)


def test_every_case_gets_the_shared_k() -> None:
    # 跨题可比的前提：同一个 k 之下「没召回来」才是同一件事
    assert {case.k for case in build_dataset(_resolver()).cases} == {DEFAULT_K}


def test_asks_as_never_leaks_into_the_dataset() -> None:
    # `asks_as` 只有 ⑤ 的装配读，让它进 `EvalCase` 就是让指标侧也能看见身份——
    # 而「身份怎么换成主体 ref」正是本轮刻意留在语料外面的那件事
    case_fields = {field.name for field in dataclasses.fields(build_dataset(_resolver()).cases[0])}
    assert "asks_as" not in case_fields
    assert {"case_id", "question", "k", "expected", "positive_control"} <= case_fields


def test_the_two_zero_source_cases_share_a_code_and_differ_in_who_asks() -> None:
    dataset = build_dataset(_resolver())
    outsider = dataset.case_by_id("outsider-no-source")
    unknown = dataset.case_by_id("unknown-topic")
    assert outsider.expected_refusal is RefusalReason.NO_RELEVANT_SOURCES
    assert unknown.expected_refusal is outsider.expected_refusal
    assert outsider.expected == ()
    assert unknown.expected == ()
    assert blueprint_by_id("outsider-no-source").asks_as == "outsider"
    assert blueprint_by_id("unknown-topic").asks_as == "staff"


def test_the_outsider_asks_the_very_question_a_staff_member_gets_answered() -> None:
    # 同一句话换个人问 ⇒ 差别只能来自权限。这是本语料里最干净的一条负断言
    dataset = build_dataset(_resolver())
    assert (
        dataset.case_by_id("outsider-no-source").question
        == dataset.case_by_id("limit-amount").question
    )


def test_the_dataset_digest_is_hex_and_ignores_resolver_key_order() -> None:
    items = list(_RESOLVER.items())
    forward = build_dataset(dict(items))
    backward = build_dataset(dict(reversed(items)))
    assert re.fullmatch(r"[0-9a-f]{64}", forward.dataset_sha256)
    assert forward.dataset_sha256 == backward.dataset_sha256


def test_the_dataset_digest_moves_when_a_seeded_coordinate_moves() -> None:
    # 反假绿：坐标没进期望集的话，这条会一路绿到底，而 ⑤ 的基线正是在这个数上对齐的
    shifted = _resolver()
    shifted[("vendor-notebook", 1)] = (41, 401)
    assert build_dataset(_resolver()).dataset_sha256 != build_dataset(shifted).dataset_sha256


def test_building_a_dataset_does_not_touch_the_resolver() -> None:
    # `used` 是本模块唯一允许就地改的对象，且它活在一次调用里、不外泄
    resolver = _resolver()
    snapshot = dict(resolver)
    build_dataset(resolver)
    assert resolver == snapshot
