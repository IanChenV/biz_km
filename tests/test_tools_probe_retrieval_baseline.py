"""检索基线探针的两份离线用例（读数层 + 入口层的非触网部分）。

`probe_retrieval_baseline` 不进 `make test` 的那一面是**真上游**：真 embedding 与真查询向量
只在手工带 key 跑时才发生。本文件覆盖它剩下的全部形状——判定表、装配、前置次序、凭据不泄漏。
分工与 `test_tools_probe_chat_model.py` 同一族：入口公开的名字从入口 import，而入口与读数层
两份模块都要有钉。

为什么不整份跳过：这一格交的是**基线**而不是 pass/fail，一份只有触网路径才走到的判定表
等于把结论建在没测过的水泥上。本文件唯一一次真 Lite 跑（`test_run_probe_end_to_end`）
用的是假 embedding 传输层——它验装配，不验语义质量。
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Sequence
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text

import kb.tools.probe_retrieval_baseline as probe
from kb.evaluation import EvalCase
from kb.evaluation.policy_corpus import (
    POLICY_BLIND_BLUEPRINTS,
    POLICY_BLUEPRINTS,
    POLICY_DOC_VERSIONS,
    POLICY_STAFF_BLUEPRINTS,
)
from kb.services.retrieval import RetrievalResult
from kb.services.retrieval.config import CANDIDATE_WIDTH, HNSW_EF_SEARCH, RetrievalConfig
from kb.services.retrieval.query import DegradedReason, RetrievedChunk
from kb.services.storage import ObjectNotFoundError
from kb.services.storage.s3 import ObjectStorage
from kb.tools.probe_retrieval_baseline import ProbePrerequisiteError, failure_note, status_of
from kb.tools.retrieval_baseline_read import (
    ABLATION_STAGES,
    INCONCLUSIVE_COVERAGE_MAX,
    MOVEMENT_PAIRS,
    RERANKER_IDENTITY,
    STAGE_FUSED,
    STAGE_RERANKED,
    TIER_BLIND,
    TIER_PARTIAL,
    TIER_STAFF,
    TIERS,
    CaseReading,
    Outcome,
    Verdict,
    WorldFacts,
    exit_code_for,
    judge,
    report_lines,
    summarise_tier,
)
from kb.vectorstore import client as vc
from kb.vectorstore.filters import ChunkVisibility
from stubs import EmbeddingsClientStub

#: 泄漏哨兵：任何报告行、任何 `error` 尾巴里出现它，就说明有人把 `str(exc)` 抄进了结论。
_SENTINEL = "sk-SHOULD-NEVER-APPEAR-0123456789"

#: 分辨力带内的一档窗口（现量 849 行 ⇒ 覆盖 0.7%）。只动宽度，**不动 `hnsw_ef_search`**：
#: 索引扫 64 拿 6 是「窗口收窄」的本意，把 ef 一起砍到 8 会连稠密召回的质量一起换掉，
#: 那就不再是分辨力表而是另一件事。裸构造只给只读宽度的用例用；真跑必须走
#: `_narrow_config`，否则集合名与 embedding 钉选会被默认值悄悄盖掉。
_NARROW_CONFIG = RetrievalConfig(candidate_width=6, rerank_top_n=5, hnsw_ef_search=8)

#: 饱和那一档的窗口宽度。**它抬的是「盖过库容的 25%」这一件事，不再抬「默认值刚好饱和」**：
#: 格 C 把语料从 56 块扩到 849 块之后，默认窗 50 的覆盖只剩 5.9%，翻档锚若继续建在默认窗上，
#: 它测的就是库容量而不是判据。`hnsw_ef_search` 必须跟着一起抬——`ef >= candidate_width`
#: 是 `RetrievalConfig` 的构造期约束，只改宽度会在配置那一步就抛，压根走不到判定表。
#: 400 对 849 行是 47.1%；库要是长到 1600 行以上这一发会**红**（不是静默放行），届时按现量抬它。
_SATURATING_WIDTH = 400


def _narrow_config(settings: Any) -> RetrievalConfig:
    """从 settings 派生再收窄。这一层不是样板：`from_settings` 交的是集合名 + 语义空间钉选。"""
    return dataclasses.replace(
        RetrievalConfig.from_settings(settings), candidate_width=6, rerank_top_n=5
    )


def _saturating_config(settings: Any) -> RetrievalConfig:
    """只把窗口放到饱和那一档，其余照 `_narrow_config` 的口径从 settings 派生。

    与 `_narrow_config` 一样**不能裸构造**：裸的 `RetrievalConfig(candidate_width=400)` 会丢集合名
    与 embedding 钉选，症状是「每条用例都跑挂」而不是「你换了集合」。ef 这一处**必须**跟着抬，
    与 `_NARROW_CONFIG` 那句「不动 ef」不矛盾：那里 ef 比宽度大，是「索引愿意找多远」不该被
    收窄牵连；这里宽度反超 ef，是构造期不允许的形状。
    """
    return dataclasses.replace(
        RetrievalConfig.from_settings(settings),
        candidate_width=_SATURATING_WIDTH,
        hnsw_ef_search=_SATURATING_WIDTH,
    )


def test_narrowing_the_window_keeps_the_rest_of_the_config() -> None:
    """收窄只动宽度：集合名、语义空间钉选、维度校验三样必须原样留下。

    这一发挡的是最省事的那种写法——`RetrievalConfig(candidate_width=6)`。它构造得出来，
    然后打到一个不存在的集合上，症状是「每条用例都跑挂」而不是「你换了集合」。
    """
    settings = probe.build_context(milvus_collection="kb_narrow_probe")
    cfg = _narrow_config(settings)
    assert cfg.collection == "kb_narrow_probe"
    assert cfg.embedding_model == settings.embedding_model
    assert cfg.expected_vector_dim == settings.embedding_dim
    assert (cfg.candidate_width, cfg.rerank_top_n) == (6, 5)
    # ef 不参与收窄：那是索引自己的扫描深度，与「交给融合几行」是两件事
    assert cfg.hnsw_ef_search == HNSW_EF_SEARCH


# ---------------------------------------------------------------------------
# 构造助手
# ---------------------------------------------------------------------------


def _facts(**overrides: Any) -> WorldFacts:
    """一份「世界自洽」的账目：40 块 = 40 行、两档各一条、坐标都在世界里。

    世界刻意有 40 行而窗口只有 4（覆盖 10%）：默认值必须落在**分辨力带内**，否则每一份
    「其它分支各自红一次」的用例都会先被覆盖率那一支淹掉。40 与 4 也刻意不在判据的边界上
    （25% 那一格另有锚），免得日后挪阈值时静默改写出几十条断言。
    """
    base: dict[str, Any] = {
        "stamp": "2026-12-19 00:00:00 UTC",
        "backend": probe.BACKEND_LITE,
        "collection": "kb_baseline",
        "embedding_model": "qwen3.7-text-embedding",
        "embedding_dim": 8,
        # 必填，且默认写的是**恒等替身**：夹具如果说的是真重排器，那三十几发判定表用例就会
        # 建在一句假话上（消融末列与融合列同数是替身才有的性质）
        "reranker": RERANKER_IDENTITY,
        "docs": 2,
        "chunks": 40,
        "indexed_rows": 40,
        "candidate_width": 4,
        "declared_cases": 3,
        "indexable_pairs": frozenset({(1, 1), (2, 1)}),
        "corpus_sha": "a" * 12,
        "dataset_sha": "b" * 12,
    }
    base.update(overrides)
    return WorldFacts(**base)


def _staff(**overrides: Any) -> CaseReading:
    base: dict[str, Any] = {
        "case_id": "qa-01",
        "tier": TIER_STAFF,
        "k": 5,
        "expected": ((1, 1),),
        "recalled": ((1, 1), (2, 1)),
        "dense_hits": 3,
        "sparse_hits": 2,
        "fused_candidates": 4,
    }
    base.update(overrides)
    return CaseReading(**base)


def _blind(**overrides: Any) -> CaseReading:
    base: dict[str, Any] = {
        "case_id": "qa-01-blind",
        "tier": TIER_BLIND,
        "k": 5,
        "forbidden": ((1, 1),),
        "control": "qa-01",
    }
    base.update(overrides)
    return CaseReading(**base)


def _partial(**overrides: Any) -> CaseReading:
    """第三档（部分有权）的干净格：期望里 (1,1) 可见、(2,1) 对它隐身且**没被召回**。

    `hidden` 与 `forbidden` 刻意分开：前者是「这一档不该看见，所以它没回来才是对的」，
    后者是「任何档都不该看见」。合成一格就没法区分「收权生效」与「压根没索引这一篇」。
    """
    base: dict[str, Any] = {
        "case_id": "qa-01-partial",
        "tier": TIER_PARTIAL,
        "k": 5,
        "expected": ((1, 1),),
        "hidden": ((2, 1),),
        "recalled": ((1, 1),),
        "dense_hits": 2,
        "sparse_hits": 1,
        "fused_candidates": 3,
        "control": "qa-01",
    }
    base.update(overrides)
    return CaseReading(**base)


def _planned_readings() -> int:
    """跑一遍全表会交出**几行**读数：有权档那 16 题现在由两个人问。

    探针与用例两侧都从 `runners_for_case` 取这个数（不在测试里写死 48），
    于是「补题」与「补档」都不会把这条锚改成假话；而它一旦与实收不符，
    `declared_cases` 那一支就会红。
    """
    return sum(len(probe.runners_for_case(item.case_id)) for item in POLICY_BLUEPRINTS)


def _clean_rows() -> list[CaseReading]:
    return [_staff(), _partial(), _blind()]


# ---------------------------------------------------------------------------
# 读数层：CaseReading 的构造期形状
# ---------------------------------------------------------------------------


def test_case_rejects_a_blank_case_id() -> None:
    with pytest.raises(ValueError, match="case_id"):
        CaseReading(case_id="  ", tier=TIER_STAFF, k=5)


def test_case_rejects_an_unregistered_tier() -> None:
    """第三档不在 `TIERS` 里：**加档要同时改读数层**，否则这里先红而不是静默折进 staff。"""
    with pytest.raises(ValueError, match="tier"):
        CaseReading(case_id="qa-01", tier="manager", k=5)


def test_case_rejects_k_below_one() -> None:
    with pytest.raises(ValueError, match=r"qa-01\.k"):
        CaseReading(case_id="qa-01", tier=TIER_STAFF, k=0)


@pytest.mark.parametrize(
    "expected",
    [
        pytest.param(("1", "2"), id="字符串坐标"),
        pytest.param(((1, 2, 3),), id="三元组"),
        pytest.param(((1.0, 2.0),), id="浮点坐标"),
        pytest.param(((0, 1),), id="非正坐标"),
        pytest.param("12", id="整个是字符串"),
    ],
)
def test_case_rejects_malformed_pairs(expected: object) -> None:
    """`"12"` 与 `(1, 2)` 在集合里都合法，但比不中同一批东西——症状同样是 recall 恒 0。"""
    with pytest.raises(ValueError):
        CaseReading(case_id="qa-01", tier=TIER_STAFF, k=5, expected=expected)  # type: ignore[arg-type]


def test_case_rejects_negative_counts() -> None:
    with pytest.raises(ValueError, match="dense_hits"):
        _staff(dense_hits=-1)


def test_case_rejects_bool_counts() -> None:
    """`True` 是 `int` 的子类——不挡就会有人把布尔旗标传进计数位。"""
    with pytest.raises(ValueError, match="sparse_hits"):
        _staff(sparse_hits=True)


def test_degraded_codes_are_stripped_deduped_and_sorted() -> None:
    row = _staff(degraded=(" dense_unavailable ", "dense_unavailable", "", "rerank_unavailable"))
    assert row.degraded == ("dense_unavailable", "rerank_unavailable")


def test_metrics_are_none_without_expected_evidence() -> None:
    """拒答档的 `recall` 是「不适用」不是 0.0：填 0 会凭空多出 12 个零进均值。"""
    row = _blind()
    assert row.metrics == {"recall": None, "hit": None, "mrr": None, "ndcg": None}
    assert not row.has_expected


def test_metric_rejects_an_unknown_name() -> None:
    with pytest.raises(KeyError, match="未知指标"):
        _staff().metric("precision")


def test_metrics_match_the_pinned_ordering() -> None:
    """钉粒度：期望只有一格、它在第 2 名，于是 mrr=0.5 而 recall=1。"""
    row = _staff(recalled=((2, 1), (1, 1)))
    assert row.metric("recall") == 1.0
    assert row.metric("mrr") == 0.5
    assert row.metric("hit") is True
    # 名次 2 的折损 1/log2(3)，理想侧只有一个槽位 ⇒ 分母 1.0
    assert row.metric("ndcg") == pytest.approx(0.6309, abs=1e-4)


def test_rank_of_first_hit_is_not_truncated_by_k() -> None:
    """名次看整条交付列：「该回来但排在第 9」说的是排序错了，不是召回漏了。"""
    far = (*tuple((9, 1) for _ in range(8)), (1, 1))
    row = _staff(recalled=far, dense_hits=9)
    assert row.rank_of_first_hit == 9
    assert row.metric("mrr") == 0.0
    assert row.missed == ()


def test_missed_and_violated_are_separate_reads() -> None:
    row = _staff(expected=((1, 1), (7, 1)), recalled=((2, 1),), forbidden=((2, 1),))
    assert row.missed == ((1, 1), (7, 1))
    assert row.violated == ((2, 1),)


def test_label_falls_back_to_coordinates_without_a_name() -> None:
    row = _staff()
    assert row.label_of((1, 1), {(1, 1): "travel"}) == "travel@1/1"
    assert row.label_of((4, 5)) == "doc4v5"


# ---------------------------------------------------------------------------
# 读数层：WorldFacts / Verdict 的构造期不变式
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["stamp", "backend", "collection", "embedding_model"])
def test_facts_need_to_say_which_world_the_numbers_came_from(field: str) -> None:
    with pytest.raises(ValueError, match=field):
        _facts(**{field: "   "})


def test_facts_reject_a_zero_dim_and_a_world_without_docs() -> None:
    with pytest.raises(ValueError, match="embedding_dim"):
        _facts(embedding_dim=0)
    with pytest.raises(ValueError, match="docs"):
        _facts(docs=0)


def test_facts_drop_blank_rejections() -> None:
    assert _facts(rejections=("  ", "种索引 travel：上游拒了 X")).rejections == (
        "种索引 travel：上游拒了 X",
    )


def test_facts_reject_a_non_positive_candidate_width() -> None:
    """宽度 0 会让覆盖率恒 0，把「这一轮压根没有窗口」读成「窗口收得最紧的一轮」。"""
    for bad in (0, -3):
        with pytest.raises(ValueError, match="candidate_width"):
            _facts(candidate_width=bad)


def test_coverage_ratio_is_the_window_over_the_rows_it_draws_from() -> None:
    narrow = _facts(chunks=80, indexed_rows=80, candidate_width=4)
    assert narrow.coverage_ratio == pytest.approx(0.05)


def test_coverage_ratio_never_reads_above_the_whole_library() -> None:
    """盖过全库就是 100%，不是 625%：这枚数的语义是「窗口能碰到多少库」。

    空库那一格同向上限——分母兜到 1 之后仍然 capped，而一个零行的世界本来就该走无结论
    （`indexed_rows != chunks` 那一支与它同向，两支各说一件事，不互相顶替）。
    """
    assert _facts(chunks=8, indexed_rows=8, candidate_width=50).coverage_ratio == 1.0
    assert _facts(chunks=0, indexed_rows=0, candidate_width=50).coverage_ratio == 1.0


def test_ok_verdict_must_not_carry_reasons() -> None:
    """每条 reason 都该在判定表里有一个分支——「绿但有一句提醒」是漏分支的形状。"""
    with pytest.raises(ValueError, match="不得带 reasons"):
        Verdict(Outcome.OK, ("顺手提一句",))


def test_non_ok_verdict_must_name_a_cause() -> None:
    with pytest.raises(ValueError, match="必须点名"):
        Verdict(Outcome.INCONCLUSIVE, ("   ",))


# ---------------------------------------------------------------------------
# 读数层：汇总
# ---------------------------------------------------------------------------


def test_summarise_tier_rejects_an_unknown_tier() -> None:
    with pytest.raises(KeyError, match="没有"):
        summarise_tier([], "manager")


def test_summary_means_skip_errored_and_evidenceless_rows() -> None:
    rows = [
        _staff(case_id="a", expected=((1, 1),), recalled=((1, 1),)),
        _staff(case_id="b", expected=((1, 1),), recalled=((2, 1),), dense_hits=1),
        _staff(case_id="c", expected=((1, 1),), recalled=(), error="boom"),
        _blind(),
    ]
    summary = summarise_tier(rows, TIER_STAFF)
    assert (summary.cases, summary.with_expected, summary.errored) == (3, 2, 1)
    assert summary.metric("hit") == 0.5
    assert summary.zero_hit == ("b",)
    assert summary.empty_recalled == 1


def test_blind_tier_means_are_all_none() -> None:
    summary = summarise_tier(_clean_rows(), TIER_BLIND)
    assert summary.cases == 1
    assert all(value is None for value in summary.means.values())


# ---------------------------------------------------------------------------
# 读数层：判定表（逐分支）
# ---------------------------------------------------------------------------


def test_judge_is_ok_on_a_self_consistent_world() -> None:
    assert judge(_clean_rows(), _facts()).outcome is Outcome.OK


def test_upstream_rejection_short_circuits_everything_else() -> None:
    """上游说了不行就没有数——**先判它**，否则后面的分支会拿零行去说「世界可疑」。"""
    verdict = judge(_clean_rows(), _facts(rejections=("种索引 travel：上游拒了 X",)))
    assert verdict.outcome is Outcome.REJECTED
    assert verdict.reasons == ("上游拒了请求：种索引 travel：上游拒了 X",)


def test_no_readings_at_all_is_inconclusive() -> None:
    verdict = judge([], _facts(declared_cases=0))
    assert verdict.outcome is Outcome.INCONCLUSIVE
    assert "一条用例的读数都没有" in verdict.reasons[0]


def test_missing_case_is_reported_as_an_incomplete_table() -> None:
    rows = _clean_rows()
    verdict = judge(rows, _facts(declared_cases=len(rows) + 1))
    assert f"实收 {len(rows)} 条" in verdict.reasons[0]


def test_errored_cases_are_listed_without_repeating_the_exception() -> None:
    rows = [_staff(error=_SENTINEL), _blind()]
    verdict = judge(rows, _facts())
    joined = " ".join(verdict.reasons)
    assert "跑挂的用例：qa-01" in joined
    assert _SENTINEL not in joined


def test_more_than_six_failures_gets_a_count_instead_of_a_wall_of_names() -> None:
    rows = [
        *[_staff(case_id=f"qa-{index:02d}", error="boom") for index in range(1, 8)],
        _blind(),
    ]
    verdict = judge(rows, _facts(declared_cases=9))
    assert " 等 7 条" in " ".join(verdict.reasons)


def test_degraded_codes_go_to_inconclusive_and_not_into_the_mean() -> None:
    """降级不是失败也不是 0：它说的是「这一格换了一把尺子」，因此**不许**与其余格并成均值。"""
    rows = [_staff(degraded=("dense_unavailable",)), _blind()]
    verdict = judge(rows, _facts())
    joined = " ".join(verdict.reasons)
    assert verdict.outcome is Outcome.INCONCLUSIVE
    assert "带降级码的用例：qa-01" in joined
    assert "dense_unavailable" in joined


def test_an_errored_row_does_not_also_count_as_degraded() -> None:
    """两支各一个动作：跑挂的那一格压根没有数，不该再被列进「换了尺子」。"""
    rows = [_staff(error="boom", degraded=("dense_unavailable",)), _blind()]
    joined = " ".join(judge(rows, _facts()).reasons)
    assert "带降级码的用例" not in joined


def test_annotation_outside_the_world_is_an_assembly_split() -> None:
    rows = [_staff(expected=((99, 99),), recalled=((1, 1),)), _blind()]
    assert "世界外的版本对" in " ".join(judge(rows, _facts()).reasons)


def test_index_row_count_must_equal_the_chunk_count() -> None:
    """39 对 40 而不是 3 对 40：窗口摊到 3 行上会顺带踩响覆盖率那一支，这里要孤立的只有计数。"""
    verdict = judge(_clean_rows(), _facts(indexed_rows=39))
    assert "索引回读 39 行，落库分块 40 行" in verdict.reasons[0]


# --- 分辨力前置：窗口盖住库时，这张表不再是证据 -------------------------------------


def test_a_window_covering_the_library_is_not_discriminating_evidence() -> None:
    """正对照：把宽窗喂进去必须翻档——这一发就是「四指标全 1.0」那组数的判据。

    50 / 56 是 2026-12-19 三通真跑用的形状。它翻红不是链子坏了，而是那组数**本来就不构成
    分辨力证据**：期望证据进不了候选集这件事在算术上不可能发生，于是 recall 恒 1.0。
    """
    wide = _facts(chunks=56, indexed_rows=56, candidate_width=50)
    assert wide.coverage_ratio == pytest.approx(50 / 56)
    verdict = judge(_clean_rows(), wide)
    assert verdict.outcome is Outcome.INCONCLUSIVE
    assert any("候选窗" in reason for reason in verdict.reasons)


def test_the_coverage_gate_does_not_swallow_the_other_branches() -> None:
    """饱和窗 + 另一处坏 ⇒ 两条理由都在。规矩 10：码之间不许互相顶替。"""
    verdict = judge(_clean_rows(), _facts(indexed_rows=3, candidate_width=50))
    joined = " ".join(verdict.reasons)
    assert "候选窗" in joined
    assert "索引回读 3 行" in joined


def test_the_coverage_reason_carries_both_numbers_so_the_knob_is_visible() -> None:
    """理由要能指着「该动哪个旋钮」：宽度、行数、算出来的百分比三样都在句子里。"""
    saturated = _facts(chunks=56, indexed_rows=56, candidate_width=50)
    reason = next(item for item in judge(_clean_rows(), saturated).reasons if "候选窗" in item)
    assert "50" in reason and "56" in reason and "89" in reason


def test_coverage_exactly_at_the_limit_is_still_evidence() -> None:
    """闸是「严格大于」：等于上限不翻档，免得阈值与判据互相含住对方、日后挪一格就双红。"""
    on_limit = int(40 * INCONCLUSIVE_COVERAGE_MAX)
    assert judge(_clean_rows(), _facts(candidate_width=on_limit)).outcome is Outcome.OK
    over = judge(_clean_rows(), _facts(candidate_width=on_limit + 1))
    assert over.outcome is Outcome.INCONCLUSIVE


def test_a_narrow_window_keeps_a_self_consistent_world_green() -> None:
    """反方向的锚：收窄到带内就把结论交回来——否则这一支只是把整张表恒判无结论。"""
    narrow = _facts(chunks=56, indexed_rows=56, candidate_width=4)
    assert judge(_clean_rows(), narrow).outcome is Outcome.OK


def test_a_missing_blind_tier_fails_the_acceptance_line() -> None:
    """验收明写「必须包含预期拒答那一档」——它缺席就是没满足，而不是少一行数据。"""
    verdict = judge([_staff()], _facts(declared_cases=1))
    assert "blind 档一条都没跑成" in " ".join(verdict.reasons)


def test_a_missing_staff_tier_invalidates_the_blind_zero() -> None:
    verdict = judge([_blind()], _facts(declared_cases=1))
    assert "没有正对照" in " ".join(verdict.reasons)


def test_a_blind_row_that_still_recalls_leaks() -> None:
    rows = [_staff(), _blind(recalled=((1, 1),), dense_hits=2)]
    assert "无权身份仍召得回" in " ".join(judge(rows, _facts()).reasons)


def test_a_forbidden_pair_in_the_delivery_column_is_a_negative_assertion_failure() -> None:
    rows = [_staff(forbidden=((2, 1),)), _blind()]
    joined = " ".join(judge(rows, _facts()).reasons)
    assert "禁止的版本对仍在交付列里" in joined
    assert "doc2v1" in joined


def test_a_blind_zero_without_a_live_control_is_ambiguous() -> None:
    rows = [_staff(), _blind(control="qa-404")]
    assert "缺可对照的 staff 正对照" in " ".join(judge(rows, _facts()).reasons)


def test_an_errored_control_is_not_a_live_control() -> None:
    """正对照跑挂了 ⇒ 它不能替 blind 的空背书，与「对照零召回」是两条不同分支。"""
    rows = [_staff(error="boom"), _blind()]
    joined = " ".join(judge(rows, _facts()).reasons)
    assert "缺可对照的 staff 正对照" in joined


def test_a_dead_positive_control_makes_the_blind_zero_worthless() -> None:
    """正对照自己也零召回 ⇒ blind 的空与「索引是空的」不可区分（模块口径第 3 条）。"""
    rows = [_staff(recalled=(), dense_hits=4), _blind()]
    assert "正对照自己也零召回" in " ".join(judge(rows, _facts()).reasons)


def test_all_zero_staff_with_no_dense_hits_reads_as_a_suspicious_world() -> None:
    rows = [_staff(recalled=(), dense_hits=0), _blind()]
    assert "staff 档召回行数与 dense 命中同时为 0" in " ".join(judge(rows, _facts()).reasons)


def test_a_low_but_alive_baseline_still_passes() -> None:
    """低位 ≠ 无结论（第 4 条）：dense 有行而一格没召回，就是要进台账的那种读数。

    三档都在场而**每一档的数都难看**——这一发的锚是「难看」与「无结论」仍然分得开。
    """
    rows = [
        _staff(recalled=((2, 1),), expected=((1, 1),), dense_hits=4),
        _partial(recalled=(), expected=((1, 1),)),
        _blind(),
    ]
    assert judge(rows, _facts()).outcome is Outcome.OK


def test_exit_code_only_distinguishes_ok_from_not_ok() -> None:
    """退 2 归入口的前置层，本表不产生——所以这里只能是 0 或 1。"""
    assert exit_code_for(Verdict(Outcome.OK)) == 0
    assert exit_code_for(Verdict(Outcome.REJECTED, ("x",))) == 1
    assert exit_code_for(Verdict(Outcome.INCONCLUSIVE, ("x",))) == 1


# ---------------------------------------------------------------------------
# 读数层：第三档（部分有权）的四条独立判定
#
# 这四支各说一件事，**不许互相顶替**（规矩 10）：缺一档说的是「没跑」，零隐身格说的是
# 「跑了但这一档看得见整库」，无混合格说的是「跑了、也确实隐了身，可隐的是整题所以与 blind
# 同形」，隐身格被召回说的是「收权没生效」。四种下场要动的旋钮完全不同。
# ---------------------------------------------------------------------------


def test_the_third_tier_is_registered_between_the_two_ends() -> None:
    """三档的**顺序**是权限序而不是字母序：报告里那三行要读成「有权 → 部分 → 无权」。"""
    assert TIERS == (TIER_STAFF, TIER_PARTIAL, TIER_BLIND)


def test_a_missing_third_tier_is_its_own_reason() -> None:
    """少跑一档 ≠ 少一行数据：`declared_cases` 那一支说的是「表残缺」，这一支说的是「档没建」。"""
    verdict = judge([_staff(), _blind()], _facts(declared_cases=2))
    assert verdict.outcome is Outcome.INCONCLUSIVE
    assert "partial 档一条都没跑成" in " ".join(verdict.reasons)


def test_a_partial_tier_that_hides_nothing_is_not_a_third_tier() -> None:
    """第三档每格都没有隐身证据 ⇒ 它看得见整库，那一档在纸面上多出一行而信息量为零。

    这是最坏的一种「补档」：报告读起来像验过权限收窄，实际验的是「换个人问同样的话」，
    与有权档逐格同形。判据因此落在**标注**上（`hidden` 有没有数），不落在召回数上。
    """
    rows = [_staff(), _blind(), _partial(hidden=())]
    assert "没有任何一格标出隐身证据" in " ".join(judge(rows, _facts()).reasons)


def test_a_partial_tier_whose_cases_are_all_whole_case_hidden_collapses_into_blind() -> None:
    """每一格都是「整题隐身」或「整题可见」时，第三档与 blind 档不可区分——白多一档。

    真要多出来的那一格是**同一题里既有可见期望又有隐身期望**：它把「权限收窄」与
    「权限没有」分成两个数。语料侧的 10/2/4 由 `tests/test_eval_policy_corpus.py` 钉，
    这一支钉的是**跑出来的那一通**是否真的覆盖到了混合形状。
    """
    rows = [_staff(), _blind(), _partial(expected=(), hidden=((1, 1), (2, 1)))]
    assert "没有一格同时含可见期望与隐身期望" in " ".join(judge(rows, _facts()).reasons)


def test_a_hidden_pair_in_the_delivery_column_is_a_leak_of_its_own() -> None:
    """隐身格回来了 = 收权没生效。它与 blind 泄漏、与 `forbidden` 越权是三条不同的话。"""
    rows = [_staff(), _blind(), _partial(recalled=((1, 1), (2, 1)))]
    joined = " ".join(judge(rows, _facts()).reasons)
    assert "第三档的隐身证据出现在交付列" in joined
    assert "无权身份仍召得回" not in joined


def test_a_hidden_pair_outside_the_world_is_an_assembly_split() -> None:
    """隐身坐标不在世界里 ⇒ 「看不见」是恒真的假话：那篇压根没索引，不是被权限收掉的。

    这一支与 `expected` 越界同一族（装配与标注分叉），所以复用同一条 unknown 判定；
    单独写用例是因为**只检 expected 的旧口径会让第三档永远绿**。
    """
    rows = [_staff(), _blind(), _partial(hidden=((99, 1),))]
    facts = _facts(indexable_pairs=frozenset({(1, 1), (2, 1)}))
    assert "标注指向世界外的版本对" in " ".join(judge(rows, facts).reasons)


def test_case_rejects_a_pair_that_is_both_visible_and_hidden() -> None:
    """同一版本对既是可见期望又隐身 = 标注矛盾，当场拒而不是让它进两个均值。"""
    with pytest.raises(ValueError, match="既可见又隐身"):
        _partial(hidden=((1, 1),))


def test_a_violated_pair_names_its_tier_so_two_tiers_cannot_impersonate_each_other() -> None:
    """越权那一行的标签带档名：只有 case_id 时，partial 的越权会被读成 staff 的越权。"""
    # 这里要的是「第三档越权而有权档没越权」：禁的那一对**不能同时是隐身对**
    # （那会被构造期挡掉），所以另取一枚世界外的坐标——`forbidden` 不参与世界对账，
    # 对账只检 expected / hidden，理由见 test_a_hidden_pair_outside_the_world_is_an_assembly_split。
    rows = [
        _staff(),
        _blind(),
        _partial(forbidden=((3, 1),), recalled=((1, 1), (3, 1))),
    ]
    joined = " ".join(judge(rows, _facts()).reasons)
    assert "partial/qa-01-partial" in joined


# ---------------------------------------------------------------------------
# 读数层：渲染
# ---------------------------------------------------------------------------


def test_report_header_names_the_world_the_numbers_came_from() -> None:
    rows, facts = _clean_rows(), _facts()
    head = "\n".join(report_lines(rows, facts, judge(rows, facts))[:10])
    assert "milvus-lite" in head
    assert "`kb_baseline`" in head
    assert "40 块 / 索引回读 40 行" in head
    assert "a" * 12 in head


def test_the_report_renders_three_tier_rows_and_a_partial_section() -> None:
    """分档汇总必须多出一行第三档，且它有自己的逐用例小节。

    只加汇总行不加小节是不够的：第三档最值钱的读数（哪几格被隐身、有没有漏回来）
    在汇总里会折成一个 recall，而那正是本档要避免的读法。
    """
    rows, facts = _clean_rows(), _facts()
    body = "\n".join(report_lines(rows, facts, judge(rows, facts)))
    assert "## 分档汇总" in body
    assert body.count("\nqa-01") + body.count("\n- qa-01") >= 2
    summary = body.split("## 分档汇总", 1)[1].split("\n\n", 1)[0].splitlines()
    # summary[0] 是标题后那个空行，[1] 是表头
    tiers = [line.split()[0] for line in summary[2:5]]
    assert tiers == [TIER_STAFF, TIER_PARTIAL, TIER_BLIND]
    assert "## 逐用例（partial 档，逐格隐身）" in body
    assert "qa-01-partial" in body
    # 「中几格」不得超过「可见期望」——2026-12-21 真上游那一通上这一格印的是**槽数**，
    # 于是「可见期望 1 中 3」这种自相矛盾的话进了报告（同一版本对被多个块命中会占掉好几槽）。
    cells = [
        match
        for line in body.split("## 逐用例（partial 档，逐格隐身）", 1)[1].splitlines()
        if (match := re.search(r"可见期望 (\d+) 中 (\d+)（占 (\d+) 槽）", line))
    ]
    assert cells, body
    for match in cells:
        shown, hit, slots = (int(group) for group in match.groups())
        assert hit <= shown, match.group(0)  # 中几格：按去重后的版本对算
        assert hit <= slots, match.group(0)  # 占几槽：可以更大，但不得反过来小于格数


def test_the_green_verdict_line_says_three_tiers() -> None:
    """「两档结构判据齐备」这句在补档之后就是假话——它说的是本表只有两档。"""
    rows, facts = _clean_rows(), _facts()
    body = "\n".join(report_lines(rows, facts, judge(rows, facts)))
    assert "三档结构判据齐备" in body
    assert "两档结构判据齐备" not in body


def test_report_header_prints_the_coverage_of_the_window() -> None:
    """覆盖率是**报告头字段**而不是脚注：贴进台账时它必须与那四个数同样显眼。"""
    rows, facts = _clean_rows(), _facts(chunks=56, indexed_rows=56, candidate_width=50)
    head = "\n".join(report_lines(rows, facts, judge(rows, facts))[:10])
    assert "候选窗 50" in head
    assert "覆盖 89.3%" in head


def test_report_renders_both_tiers_and_both_case_tables() -> None:
    rows, facts = _clean_rows(), _facts()
    body = "\n".join(report_lines(rows, facts, judge(rows, facts)))
    assert "## 逐用例（staff 档）" in body
    assert "## 逐用例（blind 档，只看结构）" in body
    assert "- qa-01-blind 召回 0 行" in body


def test_report_separates_the_crashed_tail_from_the_degraded_tail() -> None:
    rows = [_staff(error="ModelCallError", degraded=("dense_unavailable",)), _blind()]
    body = "\n".join(report_lines(rows, _facts(), judge(rows, _facts())))
    assert "跑挂：ModelCallError，降级：dense_unavailable" in body


def test_report_lists_unrecalled_evidence_and_the_out_of_window_control() -> None:
    rows = [
        _staff(expected=((1, 1), (2, 1)), recalled=((2, 1),), dense_hits=5),
        _staff(
            case_id="qa-09",
            expected=((1, 1),),
            # 期望落在第 9 名：k=5 之外 ⇒ 这一格是「排序够不着窗口」，不是「没召回」
            recalled=(*tuple((3, 1) for _ in range(8)), (1, 1)),
        ),
        _blind(),
    ]
    body = "\n".join(report_lines(rows, _facts(), judge(rows, _facts())))
    assert "## 没召回到哪些期望证据" in body
    assert "缺 1 格" in body
    assert "首命中落在窗口外" in body


def test_report_never_prints_the_exception_text() -> None:
    rows = [_staff(error=failure_note(RuntimeError(_SENTINEL))), _blind()]
    body = "\n".join(report_lines(rows, _facts(), judge(rows, _facts())))
    assert _SENTINEL not in body


# ---------------------------------------------------------------------------
# 入口层：两档模型是从语料派生的，不是写死的
# ---------------------------------------------------------------------------


def test_the_corpus_still_yields_exactly_two_identities() -> None:
    """路线图原文写「三个身份各一份」——这一发是那句被现量否证之后的记录点。

    真出现第三个 `asks_as` 时它**抛**，而不是把它塞进 staff 均值里。
    """
    assert set(probe._IDENTITY_TIERS.values()) == {TIER_STAFF, TIER_BLIND}
    assert len(probe._IDENTITY_TIERS) == 2


def test_every_blueprint_case_maps_to_a_registered_identity() -> None:
    """24 条蓝本逐条走 `identity_for_case` + `tier_for`。

    这是这一格承重的回归锚：写死的 `case_id → 档位` 表在补题之后会继续说「这一条没跑」，
    而派生表现在就红。
    """
    tiers: set[str] = set()
    for blueprint in POLICY_BLUEPRINTS:
        identity = probe.identity_for_case(blueprint.case_id)
        assert identity == blueprint.asks_as
        tiers.add(probe.tier_for(identity))
    assert tiers == {TIER_STAFF, TIER_BLIND}


def test_the_two_blueprint_tables_are_the_whole_case_set() -> None:
    assert len(POLICY_STAFF_BLUEPRINTS) + len(POLICY_BLIND_BLUEPRINTS) == len(POLICY_BLUEPRINTS)


def test_unknown_case_id_speaks_up() -> None:
    with pytest.raises(ProbePrerequisiteError, match="不在两张蓝图表里"):
        probe.identity_for_case("qa-99")


def test_the_staff_cases_are_asked_by_two_subjects_and_the_blind_by_one() -> None:
    """跑题计划：**有权档那 16 题两个人问，负档那 16 题只由局外人问**。

    钉形状而不是钉 48 这个数：`declared_cases` 与 e2e 的 embedding 计数都从这张计划表算，
    所以这里要保证的是计划本身没歪——尤其**负档不该多一个 clerk**（那会把「局外人问同一句」
    变成「两个人各问一遍」，正对照的账就串了）。
    """
    staff_plan = {probe.runners_for_case(item.case_id) for item in POLICY_STAFF_BLUEPRINTS}
    blind_plan = {probe.runners_for_case(item.case_id) for item in POLICY_BLIND_BLUEPRINTS}
    assert staff_plan == {(probe._STAFF_ASKER, probe.PARTIAL_IDENTITY)}
    assert blind_plan == {("outsider",)}


def test_the_partial_asker_is_registered_as_the_third_tier() -> None:
    """第三档在登记表里，而它**不是**语料侧的 `asks_as`。

    这句分开钉：`_IDENTITY_TIERS` 那张派生表仍然只认语料写下的两枚身份（它的守卫是
    「多一枚 asks_as 就抛」），而合成表 `_ASKER_TIERS` 多一枚运行期的。混成一张表会让
    「语料哪天自己多一档」这件事从守卫里溜走。
    """
    assert set(probe._IDENTITY_TIERS.values()) == {TIER_STAFF, TIER_BLIND}
    assert len(probe._IDENTITY_TIERS) == 2
    assert probe._ASKER_TIERS[probe.PARTIAL_IDENTITY] == TIER_PARTIAL
    assert len(probe._ASKER_TIERS) == 3
    assert probe.PARTIAL_IDENTITY not in probe._IDENTITY_TIERS


def test_the_seed_assigns_documents_to_group_departments() -> None:
    """**世界侧的分派形状**：每个主体组一枚部门，无权档独处在第四枚里。

    这一发断的是 `DEPT_BY_GROUP` 与 `DEPT_BLIND` 互不相同且共四枚。写成断言而不是注释，
    是因为四枚名字若撞成两枚（例如 `GROUP_FINANCE` 与 `GROUP_LEGAL` 给了同一个部门名），
    第三档与有权档就会重新同形，而那份读数看起来仍然完全正常。
    """
    names = set(probe.DEPT_BY_GROUP.values()) | {probe.DEPT_BLIND}
    assert len(names) == len(probe.DEPT_BY_GROUP) + 1 == 4
    assert len(probe.DEPT_BY_GROUP) == 3


def test_unknown_identity_speaks_up() -> None:
    with pytest.raises(ProbePrerequisiteError, match="不在探针登记的三档里"):
        probe.tier_for("auditor")


def test_a_second_staff_identity_breaks_the_two_tier_premise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # `finance` 是语料侧登记过的第三个身份，政策那十篇用不到它——正好拿来验「冒出来就抛」
    extra = dataclasses.replace(POLICY_STAFF_BLUEPRINTS[0], case_id="qa-90", asks_as="finance")
    monkeypatch.setattr(probe, "POLICY_STAFF_BLUEPRINTS", (*POLICY_STAFF_BLUEPRINTS, extra))
    with pytest.raises(ProbePrerequisiteError, match="两档模型的前提被语料改动打破"):
        probe._identity_tiers()


def test_an_identity_in_both_tables_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    twin = dataclasses.replace(POLICY_STAFF_BLUEPRINTS[0], asks_as="outsider")
    monkeypatch.setattr(probe, "POLICY_STAFF_BLUEPRINTS", (twin,))
    with pytest.raises(ProbePrerequisiteError, match="同时出现在有权与无权两张表里"):
        probe._identity_tiers()


# ---------------------------------------------------------------------------
# 入口层：失败短串（凭据不外泄）
# ---------------------------------------------------------------------------


class _ShapedCallError(RuntimeError):
    """带 `kind` 与 `status_code` 的失败形状（`llm/call.py` 的外壳）。"""

    def __init__(self, message: str, *, kind: str, status: int) -> None:
        super().__init__(message)
        self.kind = kind
        self.status_code = status


def test_failure_note_keeps_the_shape_and_drops_the_message() -> None:
    boom = _ShapedCallError(f"quota for {_SENTINEL}", kind="rate_limited", status=429)
    note = failure_note(boom)
    assert note == "_ShapedCallError kind=rate_limited status=429"
    assert _SENTINEL not in note


def test_failure_note_without_kind_or_status_is_just_the_type_name() -> None:
    assert failure_note(ValueError("bad")) == "ValueError"


class _StatusError(RuntimeError):
    def __init__(self, status: Any) -> None:
        super().__init__(f"http {status}")
        self.status_code = status


class _ResponseError(RuntimeError):
    def __init__(self, status: int) -> None:
        super().__init__(f"status {status}")
        self.response = SimpleNamespace(status_code=status)


def test_status_reads_both_upstream_shapes() -> None:
    """openai 系挂 `.status_code`，httpx 系只挂 `.response.status_code`。"""
    assert status_of(_StatusError(401)) == 401
    assert status_of(_ResponseError(403)) == 403
    assert status_of(RuntimeError("plain")) is None


def test_status_follows_the_cause_chain() -> None:
    outer = RuntimeError("outer")
    outer.__cause__ = _ResponseError(429)
    assert status_of(outer) == 429


def test_status_stops_at_the_depth_cap() -> None:
    node: BaseException = _ResponseError(500)
    for _ in range(probe._MAX_CAUSE_DEPTH + 3):
        parent = RuntimeError("hop")
        parent.__cause__ = node
        node = parent
    assert status_of(node) is None


def test_bool_is_not_a_status_code() -> None:
    """`True == 1` 会被当成状态码——那会让一个布尔旗标伪装成 HTTP 1。"""
    assert status_of(_StatusError(True)) is None


def test_seed_note_splits_rejected_from_broken() -> None:
    class _KindError(RuntimeError):
        def __init__(self, kind: str) -> None:
            super().__init__(f"kind {kind}")
            self.kind = kind

    rejected = probe._seed_note("种索引 travel", _KindError("bad_request"))
    broken = probe._seed_note("种索引 travel", _KindError("auth"))
    assert rejected.startswith("种索引 travel：上游拒了")
    assert broken.startswith("种索引 travel：链路坏了")
    assert "kind=auth" in broken


# ---------------------------------------------------------------------------
# 入口层：内存对象存储与恒等重排
# ---------------------------------------------------------------------------


def test_memory_storage_roundtrips_through_the_production_gateways() -> None:
    storage = probe._MemoryStorage()
    assert not storage.bucket_exists("kb-documents")
    storage.make_bucket("kb-documents")
    assert storage.bucket_exists("kb-documents")
    storage.put_object("kb-documents", "a/b.json", BytesIO(b"payload"), 7)
    with storage.get_object("kb-documents", "a/b.json") as response:
        assert response.read() == b"payload"
        response.release_conn()
        response.close()
    storage.remove_object("kb-documents", "a/b.json")
    with pytest.raises(ObjectNotFoundError):
        storage.get_object("kb-documents", "a/b.json")


def test_memory_storage_is_a_declared_object_storage() -> None:
    """静态哨兵之外再来一发运行时点名：`isinstance` 只比方法名，签名由 mypy 管。"""
    assert isinstance(probe._MemoryStorage(), ObjectStorage)


def test_memory_storage_refuses_a_length_mismatch() -> None:
    """网关把 `length` 交给 SDK 做流控；替身少了这一查就允许「写 7 字节记 6 字节」。"""
    storage = probe._MemoryStorage()
    storage.make_bucket("b")
    with pytest.raises(ValueError, match="长度不符"):
        storage.put_object("b", "k", BytesIO(b"payload"), 6)


def test_identity_reranker_keeps_order_and_gives_distinct_scores() -> None:
    """全 1.0 会让同分次序变成「取决于实现」，那是另一种不可复现。"""
    hits = probe._IdentityReranker().rerank(query="q", documents=("a", "b", "c"), top_n=2)
    assert [hit.index for hit in hits] == [0, 1, 2]
    assert hits[0].score > hits[1].score > hits[2].score


# ---------------------------------------------------------------------------
# 入口层：装配与前置次序
# ---------------------------------------------------------------------------


def test_scratch_engine_has_live_foreign_keys(tmp_path: Path) -> None:
    engine = probe.open_scratch_engine(f"sqlite:///{tmp_path / 'x.db'}")
    try:
        with engine.connect() as conn:
            assert int(conn.execute(text("PRAGMA foreign_keys")).scalar_one()) == 1
            names = {
                row[0]
                for row in conn.execute(text("select name from sqlite_master where type='table'"))
            }
        assert {"chunk", "document_version", "acl_grant"} <= names
    finally:
        engine.dispose()


def test_build_context_reads_process_env_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("MYSQL_HOST=env-file-sentinel.internal\n", encoding="utf-8")
    monkeypatch.setenv("MYSQL_PORT", "3399")
    settings = probe.build_context()
    assert settings.mysql_host != "env-file-sentinel.internal"
    assert settings.mysql_port == 3399


def test_build_context_overrides_win_over_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """`--collection` 顶得过 `MILVUS_COLLECTION`：init 参在 pydantic-settings 里优先级最高。"""
    monkeypatch.setenv("MILVUS_COLLECTION", "from-env")
    assert probe.build_context(milvus_collection="from-flag").milvus_collection == "from-flag"


def test_build_embedder_needs_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        probe.build_embedder(probe.build_context())


def test_collection_is_occupied_reads_three_shapes() -> None:
    class _Client:
        def __init__(self, *, exists: bool, rows: Sequence[Any]) -> None:
            self.exists = exists
            self.rows = rows
            self.kwargs: list[dict[str, Any]] = []

        def has_collection(self, *, collection_name: str) -> bool:
            assert collection_name == "c"
            return self.exists

        def query(self, **kwargs: Any) -> list[Any]:
            self.kwargs.append(kwargs)
            return list(self.rows)

    missing = _Client(exists=False, rows=[])
    empty = _Client(exists=True, rows=[])
    used = _Client(exists=True, rows=[{"chunk_id": 1}])
    assert probe.collection_is_occupied(missing, collection="c") is False
    assert probe.collection_is_occupied(empty, collection="c") is False
    assert probe.collection_is_occupied(used, collection="c") is True
    assert missing.kwargs == []  # 集合不在就没必要发第二次 RPC
    # 规矩 13：这里读的是「别人刚写进去的东西」，弱档会把非空集合读成空的
    assert empty.kwargs[0]["consistency_level"] == vc.CONSISTENCY_LEVEL
    assert empty.kwargs[0]["filter"] == "chunk_id >= 0"
    assert empty.kwargs[0]["limit"] == 1


def test_recalled_pairs_refuses_rows_without_coordinates() -> None:
    """缺坐标当场抛：拿 `None` 比期望集是「永不相等且零报错」，整表 recall 会静默变 0.0。"""
    good = SimpleNamespace(chunks=[SimpleNamespace(chunk_id=1, document_id=3, version_id=4)])
    assert probe._recalled_pairs(good) == ((3, 4),)
    bad = SimpleNamespace(chunks=[SimpleNamespace(chunk_id=2, document_id=None, version_id=4)])
    with pytest.raises(AssertionError, match="没带版本坐标"):
        probe._recalled_pairs(bad)


def _world() -> probe.SeededWorld:
    return probe.SeededWorld(
        tenant_id=1,
        kb_id=2,
        asker_ids={"staff": 3},
        resolver={},
        pair_labels={},
        db_chunks=1,
        indexed_rows=1,
    )


def _case() -> EvalCase:
    """一条**已装配**的用例：坐标是库内 `(document_id, version_id)`，不是文档键。

    `CaseReading` 的构造期只收正整数对，喂文档键会当场炸——这一发因此顺带钉住
    「数据集交出来的粒度」与「读数层吃的粒度」是同一件事。
    """
    return EvalCase(
        case_id="qa-01",
        question="住宿上限",
        k=5,
        expected=((3, 4),),
        forbidden=((9, 1),),
        key_points=("每晚限额",),
        positive_control="qa-01-blind",
    )


def _identity_reranker() -> Any:
    """恒等重排替身。`read_case` 现在**必填**这一参，所以每处调用都得有个来源。

    不复用一个模块级单例：替身无状态，但共享实例会让「四列共用同一个重排器」这件事
    在测试里看不出是刻意还是巧合。
    """
    return probe._IdentityReranker()


def _grouped_world(pairs: dict[tuple[int, int], str]) -> probe.SeededWorld:
    """带主体组归属的世界。第三档的切分只读这张表，所以它是这一族唯一的夹具入口。"""
    return probe.SeededWorld(
        tenant_id=1,
        kb_id=2,
        asker_ids={"staff": 3, "clerk": 4},
        resolver={},
        pair_labels={},
        db_chunks=1,
        indexed_rows=1,
        pair_groups=pairs,
    )


def test_the_partial_tier_splits_expected_by_group_ownership() -> None:
    """第三档把同一道题的期望集切成「看得见 / 隐身」两半，且按原序切。

    切分**不看问句**：`(3,4)` 与 `(5,6)` 是同一题的两格期望证据，唯一区别是归口组。
    """
    world = _grouped_world({(3, 4): "core", (5, 6): "finance"})
    case = EvalCase(
        case_id="qa-01",
        question="住宿上限",
        k=5,
        expected=((5, 6), (3, 4)),
        key_points=("每晚限额",),
    )
    common = probe._common(case, probe.PARTIAL_IDENTITY, world)
    assert common["tier"] == TIER_PARTIAL
    assert common["expected"] == ((3, 4),)  # 只有 core 那一格留下
    assert common["hidden"] == ((5, 6),)
    assert common["case_id"] == "qa-01-partial"


def test_the_two_original_tiers_hide_nothing_and_keep_their_ids() -> None:
    """前两档不切分：有权档看全，局外人那档的期望集本就是空表（隐身由 `forbidden` 说）。

    后缀只属于第三档。两档同名会让 `judge` 的正对照索引自指。
    """
    world = _grouped_world({(3, 4): "core", (5, 6): "finance"})
    case = EvalCase(
        case_id="qa-01",
        question="住宿上限",
        k=5,
        expected=((5, 6), (3, 4)),
        key_points=("每晚限额",),
    )
    for identity in ("staff", "outsider"):
        common = probe._common(case, identity, world)
        assert common["hidden"] == (), identity
        assert common["expected"] == ((5, 6), (3, 4)), identity
        assert common["case_id"] == "qa-01", identity


def test_a_partial_pair_without_ownership_is_a_split_world() -> None:
    """解不出归属时**当场抛**而不是当成可见。

    当成可见会让第三档静默退回两档，而那是这一格唯一的失败模式：报告照旧交出四个数，
    只是那一行测的已经不是「部分有权」了。
    """
    world = _grouped_world({(5, 6): "finance"})
    with pytest.raises(probe.ProbePrerequisiteError, match="没有主体组归属"):
        probe._common(_case(), probe.PARTIAL_IDENTITY, world)


def test_an_empty_group_table_leaves_the_split_off_at_unit_level() -> None:
    """空表 = 世界没登记归属，`_common` 不切分。

    这一发钉的是**分工**：切分不在这里失败，而由 `judge` 以「没有任何一格标出隐身证据」
    判无结论（见 `test_a_partial_tier_that_hides_nothing_is_not_a_third_tier`）。
    少了这一发，「空表悄悄交出一份看起来正常的第三档」这句注释就无法被否证。
    """
    common = probe._common(_case(), probe.PARTIAL_IDENTITY, _world())
    assert common["hidden"] == ()
    assert common["expected"] == ((3, 4),)
    assert common["case_id"] == "qa-01-partial"


def test_the_partial_row_becomes_its_own_positive_control_source() -> None:
    """没标 `positive_control` 时，第三档行的对照指向**同题的有权行**。

    有权行不给自己当对照（`staff` 那一格回落 `None`），否则 `judge` 建的那张对照索引里
    「这行是别人的对照」与「这行自己就是对照」会混成一格。
    """
    world = _grouped_world({(3, 4): "finance"})
    case = EvalCase(
        case_id="qa-01",
        question="住宿上限",
        k=5,
        expected=((3, 4),),
        key_points=("每晚限额",),
    )
    assert probe._common(case, "staff", world)["control"] is None
    assert probe._common(case, probe.PARTIAL_IDENTITY, world)["control"] == "qa-01"


def test_read_case_maps_degraded_enums_to_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """降级码进 `degraded` 而不是 `error`，且枚举在这里折成 value 串。"""
    result = RetrievalResult(
        visibility=ChunkVisibility(tenant_id=1, principal_refs=()),
        chunks=(RetrievedChunk(chunk_id=7, text="t", document_id=3, version_id=4),),
        dense_hits=5,
        sparse_hits=4,
        fused_candidates=6,
        acl_dropped=1,
        degraded=(DegradedReason.DENSE_UNAVAILABLE, DegradedReason.RERANK_TRIMMED),
    )
    monkeypatch.setattr(probe, "principals_for_user", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(probe, "retrieve_by_text", lambda *_args, **_kwargs: result)
    reading = probe.read_case(
        probe.build_context(),
        None,
        None,
        None,
        _world(),
        _case(),
        identity="staff",
        reranker=_identity_reranker(),
    )
    assert reading.degraded == ("dense_unavailable", "rerank_trimmed")
    assert reading.error == ""
    assert reading.recalled == ((3, 4),)
    assert reading.expected == ((3, 4),)
    assert reading.forbidden == ((9, 1),)
    assert reading.control == "qa-01-blind"
    assert (reading.dense_hits, reading.acl_dropped) == (5, 1)
    assert reading.tier == TIER_STAFF


def test_read_case_passes_the_requested_window_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """探针给的窗口必须真的落到那一次检索调用上，否则「收窄候选窗」只是报告头上的一行字。

    缺省那一档也钉住：不传 config 时吃的仍是 `RetrievalConfig.from_settings` 的全局口径——
    消融表里「恒等档」与「默认档」必须是可区分的两件事。
    """
    result = RetrievalResult(
        visibility=ChunkVisibility(tenant_id=1, principal_refs=()),
        chunks=(RetrievedChunk(chunk_id=7, text="t", document_id=3, version_id=4),),
    )
    seen: list[RetrievalConfig] = []
    monkeypatch.setattr(probe, "principals_for_user", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(
        probe,
        "retrieve_by_text",
        lambda *_args, **kwargs: seen.append(kwargs["config"]) or result,
    )

    probe.read_case(
        probe.build_context(),
        None,
        None,
        None,
        _world(),
        _case(),
        identity="staff",
        reranker=_identity_reranker(),
        config=_NARROW_CONFIG,
    )
    probe.read_case(
        probe.build_context(),
        None,
        None,
        None,
        _world(),
        _case(),
        identity="staff",
        reranker=_identity_reranker(),
    )

    assert [cfg.candidate_width for cfg in seen] == [6, CANDIDATE_WIDTH]


def test_read_case_records_a_failure_without_echoing_the_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Boom:
        def embed(self, *_args: Any, **_kwargs: Any) -> None:
            raise _ShapedCallError(_SENTINEL, kind="auth", status=401)

    monkeypatch.setattr(probe, "principals_for_user", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(probe, "retrieve_by_text", lambda *_args, **_kwargs: _Boom().embed())
    reading = probe.read_case(
        probe.build_context(),
        None,
        None,
        None,
        _world(),
        _case(),
        identity="staff",
        reranker=_identity_reranker(),
    )
    assert reading.error.startswith("_ShapedCallError")
    assert _SENTINEL not in reading.error


def test_read_case_refuses_an_unregistered_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """档位解析在检索**之前**：把一个没登记的身份塞进去，宁可炸也不能悄悄算进 staff 均值。"""
    monkeypatch.setattr(probe, "principals_for_user", lambda *_args, **_kwargs: object())
    with pytest.raises(ProbePrerequisiteError, match="不在探针登记的三档里"):
        probe.read_case(
            probe.build_context(),
            None,
            None,
            None,
            _world(),
            _case(),
            identity="auditor",
            reranker=_identity_reranker(),
        )


# ---------------------------------------------------------------------------
# 入口层：CLI 前置次序（退 2 的三种形状）
# ---------------------------------------------------------------------------


def test_missing_flag_sends_nothing_and_returns_two(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("未加旗标不该碰配置，更不该碰网络")

    monkeypatch.setattr(probe, "prepare", _boom)
    assert probe.main([]) == 2


def test_missing_credentials_exit_two_without_echoing_anything(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    assert probe.main([probe.CONFIRM_FLAG]) == 2
    err = capsys.readouterr().err
    assert "前置不齐" in err
    assert "不读 .env" in err


def test_invalid_config_exit_two(monkeypatch: pytest.MonkeyPatch) -> None:
    """跨字段矛盾要在构造期拦住（规矩 23）——worker 里的失败没有「这是运维配错」的形状。"""
    monkeypatch.setenv("DASHSCOPE_API_KEY", "x" * 8)
    monkeypatch.setenv("LLM_FIRST_TOKEN_TIMEOUT_SECONDS", "9999")
    with pytest.raises(ProbePrerequisiteError, match="配置无效"):
        probe.prepare(probe._Args(run=True, collection=None, keep_scratch=False))


def test_a_server_backed_run_must_name_a_collection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DASHSCOPE_API_KEY", "x" * 8)
    monkeypatch.setenv("MILVUS_URI", "http://milvus.internal:19530")
    with pytest.raises(ProbePrerequisiteError, match="必须显式给 --collection"):
        probe.prepare(probe._Args(run=True, collection=None, keep_scratch=False))


def test_an_occupied_collection_is_refused_and_the_scratch_dir_is_cleaned(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    made: list[Path] = []

    def _mkdtemp(*_args: Any, **_kwargs: Any) -> str:
        created = tmp_path / f"scratch-{len(made)}"
        created.mkdir()
        made.append(created)
        return str(created)

    class _Busy:
        def __init__(self) -> None:
            self.closed = False

        def has_collection(self, *, collection_name: str) -> bool:
            assert collection_name
            return True

        def query(self, **_kwargs: Any) -> list[dict[str, int]]:
            return [{"chunk_id": 1}]

        def close(self) -> None:
            self.closed = True

    busy = _Busy()
    monkeypatch.setenv("DASHSCOPE_API_KEY", "x" * 8)
    monkeypatch.setattr(probe.tempfile, "mkdtemp", _mkdtemp)
    monkeypatch.setattr(probe.vc, "open_client", lambda _settings: busy)
    with pytest.raises(ProbePrerequisiteError, match="已有行"):
        probe.prepare(probe._Args(run=True, collection=None, keep_scratch=False))
    assert made and not made[0].exists()
    assert busy.closed


def test_main_prints_the_report_and_the_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    verdict = Verdict(Outcome.INCONCLUSIVE, ("这一轮没跑成",))
    opened: list[str] = []

    class _Quiet:
        def close(self) -> None:
            opened.append("closed")

    monkeypatch.setattr(probe, "prepare", lambda _args: (probe.build_context(), tmp_path, _Quiet()))
    monkeypatch.setattr(
        probe, "run_probe", lambda *_args, **_kwargs: (("## 报告体", "第二行"), verdict)
    )
    assert probe.main([probe.CONFIRM_FLAG]) == 1
    out = capsys.readouterr().out
    assert "## 报告体" in out
    assert "退出码 1（结论：inconclusive）" in out
    assert opened == ["closed"]


def test_main_keeps_the_scratch_dir_when_asked(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    verdict = Verdict(Outcome.INCONCLUSIVE, ("这一轮没跑成",))
    (tmp_path / "keepme").write_text("x", encoding="utf-8")
    monkeypatch.setattr(probe, "prepare", lambda _args: (probe.build_context(), tmp_path, None))
    monkeypatch.setattr(probe, "run_probe", lambda *_args, **_kwargs: (("",), verdict))
    assert probe.main([probe.CONFIRM_FLAG, "--keep-scratch"]) == 1
    assert tmp_path.exists() and (tmp_path / "keepme").exists()
    assert str(tmp_path) in capsys.readouterr().out


def test_dropping_a_scratch_dir_that_refuses_to_go_is_said_out_loud(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """`ignore_errors=True` 的另一半：清不干净必须点名，否则「每跑一次泄漏一份临时目录」零证据。

    三通真跑里有两通留下了 `<目录>/milvus.db/collections/<集合>` 的空壳，而当时没有任何一行
    输出说这件事——本发用例钉的就是那缺失的一行。这里用假 `shutil` 造「删不掉」，
    不去造一个真删不掉的目录（那要碰权限与文件系统语义，比要钉的口径大得多）。
    """
    leftover = tmp_path / "scratch"
    leftover.mkdir()
    (leftover / "milvus.db").mkdir()
    monkeypatch.setattr(probe, "shutil", SimpleNamespace(rmtree=lambda *_a, **_k: None))
    probe._drop_scratch(leftover)
    err = capsys.readouterr().err
    assert "没清干净" in err and str(leftover) in err
    assert (leftover / "milvus.db").exists()


def test_dropping_a_scratch_dir_is_quiet_when_it_works(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """默认那一档（不带 `--keep-scratch`）清干净了就不许说话——噪声也是一种顶替。"""
    gone = tmp_path / "scratch"
    gone.mkdir()
    (gone / "baseline.db").write_text("x", encoding="utf-8")
    probe._drop_scratch(gone)
    assert not gone.exists()
    assert capsys.readouterr().err == ""


def test_main_turns_a_prerequisite_error_from_the_run_into_two(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """语料为空那一支在 `run_probe` 里抛，它同样是前置问题（退 2），不是「跑了但没结论」。"""
    monkeypatch.setattr(probe, "prepare", lambda _args: (probe.build_context(), tmp_path, None))
    monkeypatch.setattr(
        probe,
        "run_probe",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ProbePrerequisiteError("语料为空")),
    )
    assert probe.main([probe.CONFIRM_FLAG]) == 2


def test_run_probe_rejects_an_empty_corpus(tmp_path: Path) -> None:
    with pytest.raises(ProbePrerequisiteError, match="语料为空"):
        probe.run_probe(probe.build_context(), scratch_root=tmp_path, client=object(), docs=())


# ---------------------------------------------------------------------------
# 入口层：真 Lite 装配（假 embedding 传输层，零网络）
# ---------------------------------------------------------------------------


#: 替身档世界用的假凭据。**它不是后门**：这一段四发都注入 `EmbeddingsClientStub` 作传输层，
#: 一次外发都不会发生，而 `build_embedder` 只看 key 非空。故写死一枚假值，不读调用方环境。
OFFLINE_STUB_KEY = "offline-stub-key"


@pytest.fixture(scope="module")
def lite_client(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """一枚模块级的 Lite 文件 + **一个**客户端。

    同一个进程里对同一个 Lite 文件建两个 `MilvusClient` 的行为本仓没验过，所以这里不建第二个；
    两个用例靠不同集合名隔开，SQLite 库各用各的 `tmp_path`（pytest 负责回收，不留 `/tmp` 债）。

    **凭据那一格是显式注入的，不是继承调用方环境**（2026-12-21 现量，两棵树各一通）：
    `build_embedder` 无论传输层是替身还是真客户端都要 `settings.dashscope_api_key` 非空，而
    `build_context` 走 `Settings(_env_file=None, …)`——**它按口径刻意不读 `.env`**（探针模块
    docstring 第 3 条：「这批数对应哪把 key」不能靠猜）。但 `.env` 还是进得来：**`uv run` 把项目根
    目录的 `.env` 注进子进程环境**，于是 `Settings(_env_file=None)` 只关掉 dotenv 那一半、关不掉
    进程环境那一半。后果是这四发在「根目录有带 key 的 `.env`」的机器上绿、在克隆仓 / 他人机 /
    隔离工作树上红，报 `RuntimeError: DASHSCOPE_API_KEY is not configured`，且**用的还是宿主那把真
    key 的名字，一次外发都没有**（绿得没有任何信息量）。判据三通（同一份未修复代码）：
    主树单跑这四发 → `4 passed in 120.43s`；无 `.env` 的隔离工作树全库跑 → 这 4 发
    `RuntimeError: DASHSCOPE_API_KEY is not configured`；`env -u DASHSCOPE_API_KEY uv run python -c`
    仍读到 True（shell 里本来就没有它，`env -u` 是空转）——那才是「注入来自 `uv run` 而不是来自导出」
    的正证。这里给一枚假值而不是给环境后门，是因为这一段本来就是「假 embedding 传输层，零网络」——
    要真凭据是口径错位。
    """
    root = tmp_path_factory.mktemp("baseline-lite")
    settings = probe.build_context(
        milvus_uri="",
        milvus_lite_path=str(root / "milvus.db"),
        dashscope_api_key=OFFLINE_STUB_KEY,
    )
    client = vc.open_client(settings)
    yield settings, client
    probe._close(client)


def test_run_probe_end_to_end_against_a_stubbed_transport(lite_client: Any, tmp_path: Path) -> None:
    settings, client = lite_client
    stub = EmbeddingsClientStub(dim=settings.embedding_dim)

    lines, verdict = probe.run_probe(
        settings,
        scratch_root=tmp_path,
        client=client,
        transport=stub,
        config=_narrow_config(settings),
    )

    assert verdict.outcome is Outcome.OK, verdict.reasons
    body = "\n".join(lines)
    assert "## VERDICT：OK" in body

    counts = re.search(r"落库 (\d+) 块 / 索引回读 (\d+) 行", body)
    assert counts is not None
    chunks, rows = int(counts.group(1)), int(counts.group(2))
    assert chunks > 0 and chunks == rows

    # 每**行**读数一次查询 embedding ⇒ 「走了注入的传输层」这件事有数，而不是「没炸就算走了」。
    # 系数从 32 涨到 48 是格 5 的直接后果：有权档的 16 题多一个人问一遍。
    assert sum(len(batch) for batch in stub.inputs) == chunks + _planned_readings()

    staff_lines = [line for line in lines if re.match(r"- qa-\d{2} +\d", line)]
    blind_lines = [line for line in lines if line.startswith("- qa-") and "-blind " in line]
    partial_lines = [line for line in lines if "-partial 召回 " in line]
    assert len(staff_lines) == len(POLICY_STAFF_BLUEPRINTS)
    assert len(blind_lines) == len(POLICY_BLIND_BLUEPRINTS)
    assert len(partial_lines) == len(POLICY_STAFF_BLUEPRINTS)
    assert all("召回 0 行" in line for line in blind_lines)
    assert all("降级：" not in line for line in staff_lines + blind_lines + partial_lines)

    # ---- 第三档在**替身级真往返**上的三条（这一发跑的是真 ACL 展开 + 真 Lite 检索）
    hidden = [int(re.search(r"隐身 (\d+)", line).group(1)) for line in partial_lines]
    leaked = [int(re.search(r"漏回 (\d+)", line).group(1)) for line in partial_lines]
    # 1. 确有格子被隐身——否则这一档只是把 staff 那一行抄了两遍
    assert sum(1 for count in hidden if count > 0) >= 1, partial_lines
    # 2. 确有题目**既考了可见又考了隐身**——那才是「权限收窄」而不是「权限没有」
    cells = [m for line in partial_lines if (m := re.search(r"可见期望 (\d+) 中 (\d+)", line))]
    assert len(cells) == len(partial_lines), partial_lines
    shown = [int(m.group(1)) for m in cells]
    # 「中几格」不得超过「可见期望」：那一格曾印的是槽数，于是印出「期望 1 中 3」（格 5 §3）。
    hits = [int(m.group(2)) for m in cells]
    assert all(hit <= count for hit, count in zip(hits, shown, strict=True)), partial_lines
    mixed = list(zip(shown, hidden, strict=True))
    assert any(count > 0 and ghost > 0 for count, ghost in mixed), partial_lines
    # 3. 没有一格漏回来：隐身是真的被收住了，不是只是没召回到
    assert set(leaked) == {0}, partial_lines


def test_a_saturating_window_flips_that_same_world_to_inconclusive(
    lite_client: Any, tmp_path: Path
) -> None:
    """同一棵交付树、同一份语料、同一套替身，只把窗口放到饱和那一档 ⇒ 翻成 INCONCLUSIVE。

    这一发与上一发合起来才是牙齿：差别只在 `config`，所以翻档不是「世界种坏了」也不是
    「链子换了」，而是判据真的在读窗口占库容的比例。它是路线图第 1 步那句「预期当场从 OK 翻成
    INCONCLUSIVE」在离线侧的等价物——真上游那一通另写进台账。

    **翻档的方向从 2026-12-21 起不再是「换回默认窗」**：那一句原本同时钉着两件事——窗口够宽、
    以及「51 篇之前只有 56 块」。格 C 把语料扩到 849 块之后，默认窗 50 的覆盖掉到 5.9%，
    默认档自己就落回分辨力带内了，于是那一发当场从 INCONCLUSIVE 变 OK（这条现量写进台账）。
    饱和那一档改成**显式的宽窗**：它只承诺「盖过库容的 25%」，不承诺与任何全局常数有关，
    所以它不再随库容量涨跌而静默失去牙齿。
    """
    settings, client = lite_client
    wide = probe.build_context(
        milvus_uri="",
        milvus_lite_path=settings.milvus_lite_path,
        milvus_collection="kb_baseline_wide_window",
        dashscope_api_key=OFFLINE_STUB_KEY,
    )
    stub = EmbeddingsClientStub(dim=settings.embedding_dim)

    lines, verdict = probe.run_probe(
        wide,
        scratch_root=tmp_path,
        client=client,
        transport=stub,
        config=_saturating_config(wide),
    )

    assert verdict.outcome is Outcome.INCONCLUSIVE, verdict.reasons
    assert any("候选窗" in reason for reason in verdict.reasons)
    body = "\n".join(lines)
    assert "## VERDICT：INCONCLUSIVE" in body
    assert f"候选窗 {_SATURATING_WIDTH}" in body


def test_ablation_splits_that_world_into_four_discriminating_columns(
    lite_client: Any, tmp_path: Path
) -> None:
    """同一棵交付树、同一份语料、同一套替身，加 `ablate=True` ⇒ 四列**不全为满分**。

    这一发是路线图第 1 步那句反饱和锚在离线侧的落点：如果窄窗下四列仍然全 1.0，那说明
    语料造得不够难，不是链路强。现量两通（都是替身级，窗 6）：格 2 当天在十篇 / 56 行上是
    dense 0.375、sparse 1.0、fused 0.9583、reranked 0.9583；格 C 扩到 51 篇 / 849 行
    （覆盖 0.7%）之后是 **dense 0.0938、sparse 0.8854、fused 0.8542、reranked 0.8542**，
    逐用例硬负例命中 dense 3 / sparse 26 / fused 13。字面值不进断言（整链时序与替身向量都会
    动它），断的是性质；两通读数的方向一致而**数不可互抄**——库容量换了就是换了一把尺子。

    三条一起钉才说明这一格是分辨力表而不是四个数：四列共用一次 embedding（否则量到的
    列间差里混着向量差）；末列与融合列同数时报告**自己说出**那是恒等替身的算术必然；
    blind 档不进任何一列（它的合法零召回会冒充成排序收益）。
    """
    settings, client = lite_client
    ablated = probe.build_context(
        milvus_uri="",
        milvus_lite_path=settings.milvus_lite_path,
        milvus_collection="kb_baseline_ablated",
        dashscope_api_key=OFFLINE_STUB_KEY,
    )
    stub = EmbeddingsClientStub(dim=settings.embedding_dim)

    lines, verdict = probe.run_probe(
        ablated,
        scratch_root=tmp_path,
        client=client,
        transport=stub,
        config=_narrow_config(ablated),
        ablate=True,
    )

    body = "\n".join(lines)
    assert "## 消融四列" in body
    section = body.split("## 消融四列", 1)[1].split("\n\n", 1)[0]
    wanted = set(ABLATION_STAGES)
    rows = [
        line.split()
        for line in section.splitlines()
        if len(line.split()) > 1 and line.split()[0] in wanted
    ]
    assert [row[0] for row in rows] == list(ABLATION_STAGES), "列序就是链路序，不是字母序"
    # 每列都跑满了 staff 档（blind 一档都不该在里面）
    assert {row[1] for row in rows} == {str(len(POLICY_STAFF_BLUEPRINTS))}

    # 反饱和锚：列名 + 用例/计分/跑挂三个整数 + 四个指标，四列十六格至少一格不是满分
    means = {row[0]: [float(value) for value in row[4:8]] for row in rows}
    assert all(len(values) == 4 for values in means.values()), rows
    assert not all(value >= 1.0 for values in means.values() for value in values), (
        f"窄窗下四列仍全满分，说明语料不够难而非链路强：{means}"
    )

    # 一次 embedding 都没多：四列共用同一条查询向量
    counts = re.search(r"落库 (\d+) 块 / 索引回读 (\d+) 行", body)
    assert counts is not None
    # 消融只跑有权档的四列，第三档不进表（分母不同），所以多出来的 16 次查询来自逐用例表
    assert sum(len(batch) for batch in stub.inputs) == int(counts.group(1)) + _planned_readings()

    # 恒等替身那一格必须自己在报告里否认「重排收益」，而不是等人去猜末列为什么与融合列同数
    assert "同数是算术必然" in body

    # 位移表与消融四列**同源**：同一批列读数、同一个 staff 分母、同一次运行折出来。
    # 这一格是「接线」而不是「算法」——算法住在读数层的用例里，这里只钉报告真的有它。
    assert "## 名次位移（消融列之间）" in body
    legs = body.split("## 名次位移（消融列之间）", 1)[1]
    labels = [f"{a}→{b}" for a, b in MOVEMENT_PAIRS]
    mv_rows: dict[str, list[str]] = {}
    for line in legs.splitlines():
        cells = line.split()
        if cells and cells[0] in labels:
            mv_rows[cells[0]] = cells
    assert list(mv_rows) == labels, "腿序就是链路序，不是字母序"
    # 分母与消融表同一批：16 个 staff 用例，一条腿都不许多一格也不许少一格
    assert {row[1] for row in mv_rows.values()} == {str(len(POLICY_STAFF_BLUEPRINTS))}
    # 恒等替身下第三条腿全零是**算术必然**（`fused` 与 `reranked` 逐字同序）：
    # 上移 / 下移 / 掉出 / 新入 四格全 0，原位吃掉整个共有集。
    fused_leg = mv_rows[f"{STAGE_FUSED}→{STAGE_RERANKED}"]
    common, promoted, demoted, unmoved, dropped, entered = (
        int(fused_leg[i]) for i in (3, 4, 5, 6, 7, 8)
    )
    assert (promoted, demoted, dropped, entered) == (0, 0, 0, 0), fused_leg
    assert common > 0 and unmoved == common, fused_leg
    assert fused_leg[9] == "0" and fused_leg[11] == "0", fused_leg
    # 恒等档那句附注要在**位移节里**自己出现（消融节那句「同数是算术必然」顶替不了它，规矩 10）
    assert "`fused→reranked` 一行在恒等替身下全零是**算术必然**" in legs
    assert "本表**不含**重排的位移读数" in legs

    assert verdict.outcome is Outcome.OK, verdict.reasons


def test_a_seed_failure_yields_a_rejected_report_not_a_baseline(
    lite_client: Any, tmp_path: Path
) -> None:
    """种到第一篇就被上游拒了 ⇒ 交一份**能贴进台账**的报告 + 退 1，而不是半截世界。"""
    settings, client = lite_client
    broken = probe.build_context(
        milvus_uri="",
        milvus_lite_path=settings.milvus_lite_path,
        milvus_collection="kb_baseline_fail",
        dashscope_api_key=OFFLINE_STUB_KEY,
    )
    stub = EmbeddingsClientStub(
        dim=settings.embedding_dim,
        errors=[_ShapedCallError(_SENTINEL, kind="bad_request", status=400)],
    )

    lines, verdict = probe.run_probe(broken, scratch_root=tmp_path, client=client, transport=stub)

    assert verdict.outcome is Outcome.REJECTED
    assert "上游拒了请求：种索引" in " ".join(verdict.reasons)
    assert probe.exit_code_for(verdict) == 1
    body = "\n".join(lines)
    assert _SENTINEL not in body
    # 世界没种成，报告仍然构造得出来：篇数说的是**加载到的语料**，不是种成功的版本
    assert f"- 语料：{len(POLICY_DOC_VERSIONS)} 篇 / 落库 0 块 / 索引回读 0 行" in body
