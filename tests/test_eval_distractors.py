"""硬负例标注（`distractors`）的闸：一层一条，且每条都断报错里的关键词。

**为什么这一族值得单独一个文件**：`distractors` 是路线图任务 1 步骤 ③ 的那一格，它存在的唯一
理由是**分开两个本来同形的读数**——「recall 掉了」与「干扰项更多了」。一个字段若只被报告读、
不被构造期挡，它就会在三种错配下静默给出**仍然合理**的数字：

- 干扰项同时被写成期望证据（同一对坐标既算命中又算噪声，`hard_negative_hits` 与 `recall` 互抢）；
- 干扰项同时被写成禁召回（「不该召回」与「会召回但不算证据」直接矛盾）；
- 空期望的拒答档带着干扰项（那一格的正确读数本来就是「什么都没召回」，命中干扰项既不是错
  也不是对）。

三种都能构造成功且都不报错，而它们的产物是一张看起来正常的分辨力表——正是规矩 10 禁的那一格。
所以这里的断言全部落在**闸**上，而不是落在指标上（指标侧的读法在
`tests/test_tools_probe_retrieval_ablation.py`）。

蓝图层（`corpus.py`）与坐标层（`dataset.py`）各有一组，因为**错配在两层都能犯**：语料侧写的是
本地键，装配侧才是库内坐标，只在一层挡等于放另一层的错过去。
"""

from __future__ import annotations

from typing import Any

import pytest

from kb.evaluation.corpus import CaseBlueprint, dataset_from_blueprints
from kb.evaluation.dataset import EvalCase, EvalDataset
from kb.evaluation.policy_corpus import (
    BLIND_SUFFIX,
    POLICY_BLIND_BLUEPRINTS,
    POLICY_STAFF_BLUEPRINTS,
    PolicyCase,
    referenced_doc_keys,
    unasked_doc_keys,
)
from kb.services.generation.outcome import RefusalReason


def _case(**overrides: Any) -> EvalCase:
    """一份合格基线（问对了就召得回），按覆盖字段改**一处**。"""
    base: dict[str, Any] = {
        "case_id": "travel-limit",
        "question": "普通员工境外出差住宿每晚上限是多少？",
        "k": 5,
        "expected": ((10, 100),),
        "key_points": ("一线城市 220 美元",),
    }
    base.update(overrides)
    return EvalCase(**base)


def _blueprint(**overrides: Any) -> CaseBlueprint:
    base: dict[str, Any] = {
        "case_id": "qa-01",
        "asks_as": "staff",
        "question": "普通员工境外出差住宿每晚上限是多少？",
        "expects": (("intl-travel", 1),),
        "key_points": ("一线城市 220 美元",),
    }
    base.update(overrides)
    return CaseBlueprint(**base)


# --- 坐标层：默认值与形状 -------------------------------------------------------


def test_distractors_default_to_empty_and_are_normalized_to_a_tuple() -> None:
    plain = _case()
    assert plain.distractors == ()
    listed = _case(distractors=[[11, 1], (12, 1)])
    assert listed.distractors == ((11, 1), (12, 1))
    assert isinstance(listed.distractors, tuple)


def test_a_distractor_set_is_not_a_negative_assertion() -> None:
    """只有干扰项、没有 `forbids` 也不是拒答 ⇒ 它**不**触发「负断言必须带正对照」那条闸。

    这条钉的是分类而不是便利：干扰项说的是「召回了也别当证据」，与「召不回」是两种断言。
    把它算进负断言会让每条正档用例都被要求写 `positive_control`，而那条闸的语义
    （R2：负断言要有同用例内的正对照）就失去了指向。
    """
    case = _case(distractors=((11, 1),))
    assert case.positive_control is None
    assert case.has_expected_evidence is True


# --- 坐标层：三种静默错配各一条闸 ----------------------------------------------


def test_a_pair_that_is_both_expected_and_a_distractor_is_refused() -> None:
    with pytest.raises(ValueError, match="既在 expected 又在 distractors"):
        _case(expected=((10, 100), (11, 1)), distractors=((11, 1),))


def test_a_pair_that_is_both_forbidden_and_a_distractor_is_refused() -> None:
    with pytest.raises(ValueError, match="既在 forbidden 又在 distractors"):
        _case(forbidden=((11, 1),), distractors=((11, 1),), positive_control="control")


def test_a_distractor_on_a_case_that_expects_nothing_is_refused() -> None:
    """拒答档没有「该召回到但别当证据」这回事——它期望零召回。"""
    with pytest.raises(ValueError, match="空期望"):
        _case(
            expected=(),
            key_points=(),
            forbidden=((20, 200),),
            positive_control="control",
            expected_refusal=RefusalReason.NO_RELEVANT_SOURCES,
            distractors=((21, 210),),
        )


def test_distractor_pairs_take_the_same_shape_checks_as_expected() -> None:
    """`bool` 进版本号位要挡：它与 `1` **相等**，所以那条干扰项会静默命中第 1 版。"""
    with pytest.raises(ValueError, match="distractors"):
        _case(distractors=((11, True),))
    with pytest.raises(ValueError, match="distractors"):
        _case(distractors=(("11", 1),))
    with pytest.raises(ValueError, match="distractors"):
        _case(distractors=((11,),))
    with pytest.raises(ValueError, match="重复"):
        _case(distractors=((11, 1), (11, 1)))


# --- 坐标层：哨件 ---------------------------------------------------------------


def test_the_sentinel_moves_when_only_the_distractor_set_changes() -> None:
    """加一格干扰项标注**必须**抬 `dataset_sha256`。

    这条是有意的账，不是疏漏：分辨力表的「硬负例命中」列从此有了真值来源，基线表要一起重抄。
    不抬哨件的那一种写法（把 distractors 留在 `EvalCase` 之外）会让同一份哨件配两张不同的表。
    """
    plain = EvalDataset(cases=(_case(),))
    marked = EvalDataset(cases=(_case(distractors=((11, 1),)),))
    assert plain.dataset_sha256 != marked.dataset_sha256


def test_reordering_the_distractor_set_does_not_move_the_sentinel() -> None:
    """重排一列标注是零语义改动，不该抬哨件（与期望集同一条编码口径）。"""
    left = EvalDataset(cases=(_case(distractors=((11, 1), (12, 1))),))
    right = EvalDataset(cases=(_case(distractors=((12, 1), (11, 1))),))
    assert left.dataset_sha256 == right.dataset_sha256


# --- 蓝图层：形状与闸 -----------------------------------------------------------


def test_blueprint_distractors_are_local_keys_not_coordinates() -> None:
    blueprint = _blueprint(distractors=(("travel", 1), ("expense-supplement", 1)))
    assert blueprint.distractors == (("travel", 1), ("expense-supplement", 1))
    assert blueprint.expects == (("intl-travel", 1),)


def test_a_blueprint_pair_that_is_both_expected_and_distractor_is_refused() -> None:
    with pytest.raises(ValueError, match="distractors"):
        _blueprint(distractors=(("intl-travel", 1),))


def test_a_blueprint_pair_that_is_both_forbidden_and_distractor_is_refused() -> None:
    with pytest.raises(ValueError, match="distractors"):
        _blueprint(forbids=(("travel", 1),), distractors=(("travel", 1),))


@pytest.mark.parametrize("bad_pair", [("travel", True), (7, 1), ("travel",)])
def test_blueprint_distractor_pairs_reject_shapes_that_resolve_wrong(bad_pair: Any) -> None:
    with pytest.raises(ValueError, match="distractors"):
        _blueprint(distractors=(bad_pair,))


# --- 蓝图 → 坐标：走同一条解析与同一张 used 账 ---------------------------------


_RESOLVER = {
    ("intl-travel", 1): (10, 100),
    ("travel", 1): (11, 101),
    ("expense-supplement", 1): (12, 102),
}
_VERSIONS = {"intl-travel": 1, "travel": 1, "expense-supplement": 1}


def _dataset_from(
    *blueprints: CaseBlueprint, extra_keys: tuple[tuple[str, int], ...] = ()
) -> EvalDataset:
    """按蓝图自己点名的键造 resolver，`extra_keys` 是**故意多塞的**那些（没人引用）。

    不缩 resolver 的话，每一发都会先撞上「resolver 有多余键」那条与干扰项无关的闸——
    报错先响，断言就测不到想测的那一格。故默认按引用取；要测多余键那一格就显式 `extra_keys`。
    """
    referenced = {
        pair
        for blueprint in blueprints
        for column in (blueprint.expects, blueprint.forbids, blueprint.distractors)
        for pair in column
    }
    resolver = {key: _RESOLVER[key] for key in (*referenced, *extra_keys) if key in _RESOLVER}
    return dataset_from_blueprints(
        blueprints, resolver, doc_versions=_VERSIONS, declared_unreferenced=()
    )


def test_blueprint_distractors_resolve_through_the_same_resolver() -> None:
    dataset = _dataset_from(_blueprint(distractors=(("travel", 1),)))
    assert dataset.cases[0].distractors == ((11, 101),)


def test_an_unknown_distractor_key_names_the_corpus_side() -> None:
    with pytest.raises(ValueError, match="语料里没有的文档"):
        _dataset_from(_blueprint(distractors=(("nope", 1),)))


def test_a_document_referenced_only_as_a_distractor_is_not_a_surplus_key() -> None:
    """「只在干扰项里出现」也算被引用。

    这条钉的是判据的**方向**：多余键那条闸防的是「装配多一种了行而没人考」，而干扰项的价值
    恰恰是「它在库里、会被召回、但不该当证据」。把只作干扰项的文档判成多余键，会让人把
    resolver 缩窄——那正好把硬负例从环境里摘掉，分辨力表当场变成假世界上的读数。
    """
    dataset = _dataset_from(_blueprint(distractors=(("expense-supplement", 1),)))
    assert len(dataset.cases) == 1


def test_declaring_a_distracted_document_unasked_is_refused() -> None:
    with pytest.raises(ValueError, match="实际有用例引用它"):
        dataset_from_blueprints(
            (_blueprint(distractors=(("travel", 1),)),),
            _RESOLVER,
            doc_versions=_VERSIONS,
            declared_unreferenced=(("travel", 1),),
        )


# --- 派生负档：干扰项清空 -------------------------------------------------------


def test_the_blind_derivation_clears_distractors() -> None:
    """负档继承期望集之外的每一格，但**不继承干扰项**——它期望零召回。

    断的是仓里那张真表而不是 `_blind()` 的返回值：清空写在派生里，一旦有人改成「继承」，
    blind 档那些格的 `hard_negative_hits` 会开始有数，而那一列在拒答档上没有定义。
    """
    assert POLICY_STAFF_BLUEPRINTS
    assert all(case.distractors == () for case in POLICY_BLIND_BLUEPRINTS)
    assert all(case.case_id.endswith(BLIND_SUFFIX) for case in POLICY_BLIND_BLUEPRINTS)


def test_a_document_that_is_only_a_distractor_is_referenced_but_still_unasked() -> None:
    """两张表回答两个问题，**不许合成一张**。

    - `unasked_doc_keys`：有没有用例**拿它当答案**（报告里那句「这篇没考」的唯一依据）。
    - `referenced_doc_keys`：有没有用例在任何一格里点它的名（装配那条「多余键」闸的依据）。

    一篇只作干扰项的文档必须同时是「没考」且「被引用」：判它没被引用会让装配把 resolver
    缩窄，而那正好把硬负例从环境里摘掉。合成一张的后果更隐蔽——补了干扰项标注之后
    「这篇没考」那句话开始说谎，而它是台账里逐格读数的来源。
    """
    cases = (
        PolicyCase(
            blueprint=_blueprint(distractors=(("onboarding", 1),)),
            kind="精准检索",
            focus="同主题不同阈值",
        ),
    )
    assert "onboarding" in unasked_doc_keys(cases)
    assert "onboarding" in referenced_doc_keys(cases)
    assert "onboarding" not in referenced_doc_keys()  # 真表现在还没标，别把它读成已标
