"""数据集构造期校验（清单 12）。

这一层的价值全在「挡错配」上，因此**每条闸都要有它自己的一条**，而且要断报错文本里的
关键词——只 `raises(ValueError)` 测不出「哪一道闸拦的」。一条闸被别的闸抢先挡下，
将来删掉它就悄悄少一道防线。

反向例都刻意只改**一个**字段（`_case()` 给一份合格基线），这样红了就知道是哪个字段的事。
"""

from __future__ import annotations

import dataclasses
import re
from typing import Any

import pytest

from kb.evaluation.dataset import EVAL_CODE_VALUES, EvalCase, EvalDataset
from kb.services.generation.outcome import GenerationCode, RefusalReason
from kb.services.retrieval.citations import DropReason
from kb.services.retrieval.query import DegradedReason


def _case(**overrides: Any) -> EvalCase:
    """一份合格基线，按覆盖字段改一处。

    用例级断言里 `positive_control` 可以指向一个还不存在的 id——「指向谁」是用例级闸，
    「指向的那格存在吗、有没有期望证据」是数据集级闸，两层刻意分开（清单 12 要能分辨
    是哪一层拦下来的）。
    """
    base: dict[str, Any] = {
        "case_id": "travel-limit",
        "question": "差旅住宿每晚上限是多少？",
        "k": 5,
        "expected": ((10, 100),),
        "key_points": ("每晚上限",),
    }
    base.update(overrides)
    return EvalCase(**base)


def _dataset(*cases: EvalCase) -> EvalDataset:
    return EvalDataset(cases=cases)


def _dataset_with_control(case: EvalCase) -> EvalDataset:
    """把用例和一个固定的正对照装成一个数据集，供哨件类断言比较。

    control 那条在所有被测数据集里逐字相同，因此它不可能是差异的来源；带上它是为了让
    「加了 forbidden 的变体」仍然构造得出来——负断言必须带正对照这条闸（R2）在数据集层
    也要过一遍，不能靠绕过它来测哨件。
    """
    control = _case(case_id="control", forbidden=((99, 99),), positive_control=case.case_id)
    return _dataset(case, control)


# --- case_id 的形状 -------------------------------------------------------------


def test_a_well_formed_case_carries_the_declared_defaults() -> None:
    case = _case()
    assert case.case_id == "travel-limit"
    assert case.forbidden == ()
    assert case.expected_codes == ()
    assert case.expected_refusal is None
    assert case.positive_control is None
    assert case.has_expected_evidence is True


@pytest.mark.parametrize("bad_id", ["Travel-Limit", "TRAVEL", "travelLimit"])
def test_case_id_must_be_lowercase_ascii(bad_id: str) -> None:
    # 大写不是风格问题：`utf8mb4_0900_ai_ci` 折叠大小写（CLAUDE.md 实测 `'a'='A'` 为真），
    # 允许它等于让两条用例在真库里同键，而在 Python 的 dict 里是两个
    with pytest.raises(ValueError, match="case_id 必须是匹配"):
        _case(case_id=bad_id)


@pytest.mark.parametrize("bad_id", ["", "-lead", ".hidden", "带中文", 7, None])
def test_case_id_rejects_shapes_that_cannot_be_a_key(bad_id: object) -> None:
    with pytest.raises(ValueError, match="case_id 必须是匹配"):
        _case(case_id=bad_id)  # type: ignore[arg-type]


def test_case_id_allows_dots_underscores_and_dashes() -> None:
    assert _case(case_id="a.b_c-d9").case_id == "a.b_c-d9"


# --- k 与 question --------------------------------------------------------------


@pytest.mark.parametrize("bad_k", [0, -3])
def test_k_must_be_positive(bad_k: int) -> None:
    with pytest.raises(ValueError, match="必须是正整数"):
        _case(k=bad_k)


@pytest.mark.parametrize("bad_k", [True, 1.5, "5"])
def test_k_must_be_an_integer_and_not_a_flag(bad_k: object) -> None:
    # `k=True` 是「忘了传」的形状，`k=1.5` 会被 `[:k]` 直接 TypeError——后者炸在指标里，
    # 报错指向 metrics.py 而不是写错的那一行
    with pytest.raises(ValueError, match="必须是正整数"):
        _case(k=bad_k)  # type: ignore[arg-type]


def test_question_is_stripped_rather_than_rejected_with_whitespace() -> None:
    # 去首尾空白是「人手写的语料」的必要宽容；但只在两端，中间一个空格都不动
    assert _case(question="  今晚住哪儿  ").question == "今晚住哪儿"


@pytest.mark.parametrize("bad_q", ["", "   ", "\n\t", 7, None])
def test_question_must_have_something_in_it(bad_q: object) -> None:
    with pytest.raises(ValueError, match="question 必须是非空字符串"):
        _case(question=bad_q)  # type: ignore[arg-type]


# --- 期望与禁召回的坐标 ---------------------------------------------------------


def test_pairs_accept_lists_and_lists_of_lists() -> None:
    # 语料作者会写 `[[1, 2]]`；只认元组会逼着人在 Python 里逐个改括号
    case = _case(expected=[[1, 2], (3, 4)], forbidden=[[9, 9]], positive_control="ctrl")
    assert case.expected == ((1, 2), (3, 4))
    assert case.forbidden == ((9, 9),)


@pytest.mark.parametrize("bad", ["12", b"12", 5, None])
def test_pairs_reject_anything_that_is_not_a_sequence_of_pairs(bad: object) -> None:
    with pytest.raises(ValueError, match="的序列"):
        _case(expected=bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [("12",), (b"12",), (7,), (1, 2, 3)])
def test_each_pair_must_have_exactly_two_members(bad: object) -> None:
    # `("12",)` 特别要挡：一个**字符串**本身就是 len==2 的 Sequence，
    # 不先判 str 就会被读成「document_id=1, version_id=2」
    with pytest.raises(ValueError, match="二元组"):
        _case(expected=bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [(0, 1), (-1, 1), (1.5, 1), ("1", 1), (None, 1), (True, 1)])
def test_document_id_must_be_a_positive_int_not_a_flag(bad: object) -> None:
    # `(True, 1)` 算出来是一个**合法但永不存在**的坐标，那条用例因此永远召不回期望项——
    # 比报错难查得多，它在金标里长得跟「检索变差了」一模一样
    with pytest.raises(ValueError, match="document_id 必须是正整数"):
        _case(expected=(bad,))  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [(1, 0), (1, True), (1, "2")])
def test_version_id_is_checked_with_the_same_bar(bad: object) -> None:
    with pytest.raises(ValueError, match="version_id 必须是正整数"):
        _case(expected=(bad,))  # type: ignore[arg-type]


def test_a_repeated_pair_raises_instead_of_being_folded_away() -> None:
    # 静默折掉会让「作者写了两次同一条」与「作者确实只期望一条」同形，
    # 而前者往往是漏写另一条的表征
    with pytest.raises(ValueError, match="重复的"):
        _case(expected=((1, 2), (1, 2)))


def test_the_same_pair_cannot_be_both_wanted_and_banned() -> None:
    with pytest.raises(ValueError, match="永远互相矛盾"):
        _case(expected=((1, 2), (3, 4)), forbidden=((3, 4),))


def test_the_two_sets_may_differ_by_a_single_member() -> None:
    # 同 doc 不同 version 是这份语料最常见的形状：`(1,2)` 该召回而 `(1,3)` 不该
    case = _case(expected=((1, 2),), forbidden=((1, 3),), positive_control="ctrl")
    assert case.expected == ((1, 2),)
    assert case.forbidden == ((1, 3),)


# --- 答案要点 -------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["甲", b"\xe7\x94\xb2", 5, None])
def test_key_points_reject_a_bare_string(bad: object) -> None:
    # 传一个串会被逐**字符**收成要点：("甲",) 变成 ("甲",)，看着对，
    # 而 "差旅限额" 会变成四条永不被覆盖的要点，直接把要点覆盖率钉死在低位
    with pytest.raises(ValueError, match="字符串序列"):
        _case(key_points=bad)  # type: ignore[arg-type]


def test_key_points_reject_blank_entries() -> None:
    # ("",) 与 () 在「要点覆盖」的比值上完全不同（前者多一条永不覆盖的要点），
    # 而在编辑器里长得一样
    with pytest.raises(ValueError, match="空串或纯空白"):
        _case(key_points=("甲", "   "))


def test_key_points_reject_non_string_members() -> None:
    with pytest.raises(ValueError, match="每一项都必须是字符串"):
        _case(key_points=(1,))  # type: ignore[arg-type]


def test_key_points_are_stripped_individually() -> None:
    assert _case(key_points=(" 每晚上限 ", "\n发票要求\t")).key_points == ("每晚上限", "发票要求")


# --- 降级码与拒答码 -------------------------------------------------------------


def test_expected_codes_accept_members_of_both_source_sets() -> None:
    # 一个来自 GenerationCode、一个来自 DegradedReason：合成一个集合是本模块的口径，
    # 只认其中一套会让语料写不出「检索降级 + 生成降级」同时出现的用例
    case = _case(expected_codes=("acl_dropped", "model_fallback"))
    assert case.expected_codes == ("acl_dropped", "model_fallback")


def test_expected_codes_reject_an_unknown_value() -> None:
    with pytest.raises(ValueError, match="未知降级码"):
        _case(expected_codes=("no_such_code",))


def test_expected_codes_reject_a_drop_reason_value() -> None:
    # `DropReason` **不在**码值集里：那是逐条引用被摘的原因，由 `citation_drop` 事件账记，
    # 不是一条用例「指望出现」的证据。放它进来会把两个口径粘成一层
    with pytest.raises(ValueError, match="未知降级码"):
        _case(expected_codes=("acl_revoked",))


def test_the_error_names_every_offending_code_in_sorted_order() -> None:
    # 排序而不是集合迭代序：同一份写错的语料在两台机器上要报同一条消息，
    # 否则「排查一次配错」会多一个随机因素。已知那条不该出现在报错里——
    # 把整串原样吐回去会让人先去找一个没写错的码
    with pytest.raises(ValueError, match="aaa_bad、zzz_bad") as caught:
        _case(expected_codes=("zzz_bad", "aaa_bad", "rerank_failed"))
    assert "rerank_failed" not in str(caught.value)


def test_the_code_value_set_is_exactly_the_two_enum_families() -> None:
    from_two_families = {member.value for member in GenerationCode} | {
        member.value for member in DegradedReason
    }
    assert set(EVAL_CODE_VALUES) == from_two_families
    assert len(EVAL_CODE_VALUES) == len(GenerationCode) + len(DegradedReason)
    assert not EVAL_CODE_VALUES & {member.value for member in DropReason}


def test_refusal_accepts_a_bare_string_and_folds_it_into_the_enum() -> None:
    # 语料里写裸串是自然写法；不收编的话「裸串 vs 枚举」两种真值来源会同时活着
    case = _case(
        expected=(),
        key_points=(),
        expected_refusal="no_relevant_sources",
        positive_control="ctrl",
    )
    assert case.expected_refusal is RefusalReason.NO_RELEVANT_SOURCES


def test_refusal_accepts_the_enum_member_directly() -> None:
    case = _case(
        case_id="outsider",
        expected=(),
        key_points=(),
        expected_refusal=RefusalReason.NO_RELEVANT_SOURCES,
        positive_control="travel-limit",
    )
    assert case.expected_refusal is RefusalReason.NO_RELEVANT_SOURCES
    assert case.has_expected_evidence is False


@pytest.mark.parametrize("bad", ["nope", "", 3, object()])
def test_refusal_rejects_anything_outside_the_enum(bad: object) -> None:
    with pytest.raises(ValueError, match="RefusalReason"):
        _case(expected=(), key_points=(), expected_refusal=bad)  # type: ignore[arg-type]


# --- 跨字段闸 -------------------------------------------------------------------


def test_a_non_refusal_case_must_state_the_expected_answer_points() -> None:
    with pytest.raises(ValueError, match="金标准答案要点"):
        _case(key_points=())


def test_a_non_refusal_case_must_expect_some_evidence() -> None:
    # 这是变异 M2 的靶：删掉这条抛错后，空期望的用例只会跑到 `recall_at_k` 才抛，
    # 报错指向指标而不是语料，看起来像「评测内核坏了」
    with pytest.raises(ValueError, match="必须有期望证据"):
        _case(expected=())


def test_a_refusal_case_must_not_also_carry_answer_points() -> None:
    # 两个真值来源：⑦ 的 judge 会把「本题该拒」读成「答案没覆盖要点」，
    # 于是把一条正确的拒答判成不合格
    with pytest.raises(ValueError, match="不得带答案要点"):
        _case(
            expected=(),
            expected_refusal=RefusalReason.NO_RELEVANT_SOURCES,
            key_points=("每晚上限",),
            positive_control="travel-limit",
        )


def test_an_empty_expected_set_is_only_legal_with_no_relevant_sources() -> None:
    # `ALL_CITATIONS_DROPPED` 的期望**必须非空**：「召回了但引用全被摘」与「库里就没有」的
    # 唯一可观测区别正是这一格，写成空期望就让权限链坏掉那一格与正常拒答同数
    with pytest.raises(ValueError, match="空期望只允许配"):
        _case(
            expected=(),
            key_points=(),
            expected_refusal=RefusalReason.ALL_CITATIONS_DROPPED,
            positive_control="travel-limit",
        )


def test_a_forbidden_claim_without_a_positive_control_raises() -> None:
    # 「局外人召不回」在没有正对照时与「检索整体坏了」完全同形（R2）
    with pytest.raises(ValueError, match="必须带 positive_control"):
        _case(forbidden=((99, 99),))


def test_an_empty_expected_set_also_needs_a_positive_control() -> None:
    with pytest.raises(ValueError, match="必须带 positive_control"):
        _case(expected=(), key_points=(), expected_refusal=RefusalReason.NO_RELEVANT_SOURCES)


def test_a_positive_control_may_not_point_at_the_case_itself() -> None:
    with pytest.raises(ValueError, match="不得自指"):
        _case(forbidden=((99, 99),), positive_control="travel-limit")


def test_a_control_on_a_purely_positive_case_raises() -> None:
    # 留着它，「这条用例是谁的对照」就同时有两个答案（引用关系与被引用的字段），
    # 而数据集级校验只查得到其中一种
    with pytest.raises(ValueError, match="必须为 None"):
        _case(positive_control="other-case")


def test_a_negative_case_may_name_another_case_as_its_control() -> None:
    case = _case(forbidden=((99, 99),), positive_control="finance-note")
    assert case.positive_control == "finance-note"
    assert case.has_expected_evidence is True


# --- 数据集级 -------------------------------------------------------------------


def test_an_empty_dataset_raises_instead_of_running_green_on_nothing() -> None:
    # 本轮最想要的假绿形状：全绿且什么都没测
    with pytest.raises(ValueError, match="cases 不能为空"):
        EvalDataset(cases=())


@pytest.mark.parametrize("bad", ["abc", 5, None])
def test_cases_must_be_a_sequence_of_cases(bad: object) -> None:
    # "abc" 本身可迭代，不先判 str 就会被当成三个用例，然后在 EvalCase 那层报三条无关的错
    with pytest.raises(ValueError, match="cases 必须是用例序列"):
        EvalDataset(cases=bad)  # type: ignore[arg-type]


def test_duplicate_case_ids_are_all_named_in_sorted_order() -> None:
    # 一条消息报**全部**重复而不是只报第一个撞上的：分批修意味着分批重跑。
    # 排序保证同一份写错的语料在两台机器上报同一条消息（与 `expected_codes` 同一口径）
    with pytest.raises(ValueError, match="case_id 必须唯一，重复：alpha、zeta"):
        _dataset(
            _case(case_id="zeta"),
            _case(case_id="alpha"),
            _case(case_id="zeta"),
            _case(case_id="alpha"),
        )


def test_a_control_must_reference_an_existing_case() -> None:
    with pytest.raises(ValueError, match="指向不存在的用例"):
        _dataset(_case(case_id="outsider", forbidden=((99, 99),), positive_control="nope"))


def test_a_control_must_reference_a_case_that_has_evidence_of_its_own() -> None:
    # 正对照的含意是「问对了就召得回」。指向一条空期望的拒答用例时，那一格自己永不可能
    # 「召得回」，于是 outsider 那条负断言重新变成无对照——而且它在形状上完全合法：
    # 空期望 + no_relevant_sources 是数据集放行的一种，只有跨用例才看得出它不能当对照。
    alpha = _case(case_id="alpha")
    ghost = _case(
        case_id="ghost",
        expected=(),
        key_points=(),
        expected_refusal=RefusalReason.NO_RELEVANT_SOURCES,
        positive_control="alpha",
    )
    outsider = _case(
        case_id="outsider",
        expected=(),
        key_points=(),
        expected_refusal=RefusalReason.NO_RELEVANT_SOURCES,
        positive_control="ghost",
    )
    with pytest.raises(ValueError, match="自己没有期望证据"):
        _dataset(alpha, ghost, outsider)


def test_a_generator_input_is_materialized_once() -> None:
    # 不折成元组的话，`cases` 会在每条校验里被消费一遍，第二条起就是空的
    # ——表现是「数据集永远只有一条用例」，且全绿
    dataset = EvalDataset(cases=iter([_case()]))
    assert dataset.case_ids() == ("travel-limit",)


def test_case_ids_follow_declaration_order_not_alphabetical() -> None:
    # ⑤ 的金标表按声明序对齐；折成 `set` 会把迭代序写进字面值
    dataset = _dataset(_case(case_id="m-a"), _case(case_id="a-b"), _case(case_id="z-c"))
    assert dataset.case_ids() == ("m-a", "a-b", "z-c")


def test_case_by_id_returns_that_case() -> None:
    dataset = _dataset(_case(case_id="one"), _case(case_id="two"))
    assert dataset.case_by_id("two").case_id == "two"


def test_case_by_id_reports_the_missing_id() -> None:
    with pytest.raises(KeyError, match="没有用例"):
        _dataset(_case()).case_by_id("absent")


# --- dataset_sha256 的口径 ------------------------------------------------------


def test_the_digest_is_a_lowercase_hex_sha256() -> None:
    assert re.fullmatch(r"[0-9a-f]{64}", _dataset(_case()).dataset_sha256)


def test_the_digest_is_stable_for_the_same_dataset() -> None:
    dataset = _dataset(_case(), _case(case_id="other"))
    assert dataset.dataset_sha256 == dataset.dataset_sha256


def test_reordering_pairs_within_a_set_does_not_move_the_digest() -> None:
    # 集合类字段编码前先排序：重排一份期望集是零语义改动，
    # 不该让 ⑤ 的基线表看起来「语料变了，全部重抄」
    left = _dataset_with_control(
        _case(
            case_id="alpha",
            expected=((1, 2), (3, 4)),
            forbidden=[(5, 6), (7, 8)],
            positive_control="control",
        )
    )
    right = _dataset_with_control(
        _case(
            case_id="alpha",
            expected=((3, 4), (1, 2)),
            forbidden=[(7, 8), (5, 6)],
            positive_control="control",
        )
    )
    assert left.dataset_sha256 == right.dataset_sha256


def test_reordering_the_case_list_does_not_move_the_digest() -> None:
    a, b = _case(case_id="alpha"), _case(case_id="beta")
    assert _dataset(a, b).dataset_sha256 == _dataset(b, a).dataset_sha256


def test_reordering_answer_points_does_not_move_the_digest() -> None:
    left = _dataset(_case(key_points=("每晚上限", "发票要求")))
    right = _dataset(_case(key_points=("发票要求", "每晚上限")))
    assert left.dataset_sha256 == right.dataset_sha256


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("question", "换一个问法"),
        ("k", 3),
        ("expected", ((10, 101),)),
        ("key_points", ("另一个要点",)),
        ("expected_codes", ("rerank_failed",)),
    ],
)
def test_every_semantic_field_changes_the_digest(field: str, value: object) -> None:
    # 「改了语料而哨件不动」等于哨件失效；反过来，任何一格不落进编码才是这里最该挡的——
    # 漏掉一格不会报错，只会让 ⑤ 的基线在语料变更后照旧全绿
    untouched = _dataset_with_control(_case(case_id="alpha")).dataset_sha256
    mutated = _dataset_with_control(_case(case_id="alpha", **{field: value})).dataset_sha256
    assert mutated != untouched


def test_a_forbidden_set_changes_the_digest() -> None:
    # 单独写：加禁召回集要连带补 positive_control，混进上面的参数表就不是「只改一个字段」了
    plain = _dataset_with_control(_case(case_id="alpha")).dataset_sha256
    banned = _dataset_with_control(
        _case(case_id="alpha", forbidden=((77, 77),), positive_control="control")
    ).dataset_sha256
    assert banned != plain


def test_a_declared_refusal_changes_the_digest() -> None:
    # 「该拒答」也是一格语义：漏掉它，一条被改成拒答的用例会带着原基线继续跑
    plain = _dataset_with_control(_case(case_id="alpha")).dataset_sha256
    refused = _dataset_with_control(
        _case(case_id="alpha", key_points=(), expected_refusal=RefusalReason.CONTEXT_OVERFLOW)
    ).dataset_sha256
    assert refused != plain


def test_the_digest_uses_length_prefixes_so_field_bounds_survive() -> None:
    # 不带长度前缀时 ("甲,乙",) 与 ("甲","乙") 会拼出同一个串——
    # 一份要点被改成两条（或反之）而哨件不动，正是本仓为 `acl_version` 定下前缀的同一条理由
    one = _dataset(_case(key_points=("甲,乙",)))
    two = _dataset(_case(key_points=("甲", "乙")))
    assert one.dataset_sha256 != two.dataset_sha256


def test_the_digest_encodes_each_pair_as_a_pair() -> None:
    # 坐标是 `doc/version` 拼段而不是拼接十进制：不加分隔的话 (1, 23) 与 (12, 3) 同串，
    # 一次「期望写错一位」能悄悄保持哨件不变
    assert (
        _dataset(_case(expected=((1, 23),))).dataset_sha256
        != _dataset(_case(expected=((12, 3),))).dataset_sha256
    )


def test_the_digest_moves_when_only_the_case_id_changes() -> None:
    # 哨件只做「语料被改过」的提醒；改 id 也是改动——⑤ 的金标表按 id 取格，
    # 改名等于那一格凭空丢失，必须炸
    assert (
        _dataset(_case(case_id="alpha")).dataset_sha256
        != _dataset(_case(case_id="beta")).dataset_sha256
    )


# --- 不可变性 -------------------------------------------------------------------


def test_cases_and_datasets_are_frozen_and_slotted() -> None:
    case = _case()
    with pytest.raises(dataclasses.FrozenInstanceError):
        case.question = "改写"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        EvalDataset(cases=(case,)).cases = ()  # type: ignore[misc]
    # slots 挡住「顺手塞一个属性」：那会让 `dataset_sha256` 少算一个字段而零报错
    assert not hasattr(case, "__dict__")
    assert not hasattr(_dataset(case), "__dict__")
