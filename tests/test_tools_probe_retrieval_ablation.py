"""分辨力表这一族的用例：候选窗旗标、消融四列、重排档位（P8 第三轮 格 2）。

与 `test_tools_probe_retrieval_baseline.py` 分文件的理由是**行数**：那份已 1.2k 行，再塞
四百行会把它推过本仓的单文件上限。夹具因此有两份（`_facts` / `_staff` / `_blind`），
这是刻意付的代价而不是没看见——第三份出现时就该抽 `tests/retrieval_baseline_support.py`
（登记在 `docs/progress/p8-round3.md` 格 2 的欠账里）。

覆盖面分两层，与探针的拆分同向：
读数层（`retrieval_baseline_read`）钉「四列的算术与渲染」，入口层钉「旗标怎么变成那四列」。
判定表住在读数层，所以它每一支都在默认门禁里跑，不靠一次触网才走到。
"""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import kb.tools.probe_retrieval_baseline as probe
from kb.evaluation import EvalCase, EvalDataset
from kb.evaluation.metrics import rank_movement
from kb.evaluation.policy_corpus import (
    POLICY_BLIND_BLUEPRINTS,
    POLICY_STAFF_BLUEPRINTS,
)
from kb.llm.wiring import embedding_spec_from_settings
from kb.services.generation.outcome import RefusalReason
from kb.services.retrieval import RetrievalResult
from kb.services.retrieval.config import CANDIDATE_WIDTH, HNSW_EF_SEARCH, RetrievalConfig
from kb.services.retrieval.pipeline import STAGES
from kb.services.retrieval.query import RetrievedChunk
from kb.tools import retrieval_baseline_read as read
from kb.tools.probe_retrieval_baseline import ProbePrerequisiteError
from kb.tools.retrieval_baseline_read import (
    ABLATION_STAGES,
    METRIC_KEYS,
    RERANKER_IDENTITY,
    STAGE_DENSE,
    STAGE_FUSED,
    STAGE_RERANKED,
    STAGE_SPARSE,
    TIER_BLIND,
    TIER_PARTIAL,
    TIER_STAFF,
    AblationReading,
    CaseReading,
    Outcome,
    WorldFacts,
    ablation_reading,
    judge,
    report_lines,
    summarise_tier,
)
from kb.vectorstore.filters import ChunkVisibility

#: 哨兵串：任何一列的 `error` 里出现它，就说明入口层把 `str(exc)` 抄进了读数（同另一份文件）。
_SENTINEL = "sk-SHOULD-NEVER-APPEAR-0123456789"

_STAFF_CASE = POLICY_STAFF_BLUEPRINTS[0].case_id
_BLIND_CASE = POLICY_BLIND_BLUEPRINTS[0].case_id
#: 第三档的行 id：同题换人，所以它带后缀而不是新键（`judge` 的正对照按 case_id 建索引）。
_PARTIAL_CASE = f"{_STAFF_CASE}{probe.PARTIAL_SUFFIX}"


# ---------------------------------------------------------------------------
# 共用夹具（与另一份文件同形，见模块 docstring 那条代价）
# ---------------------------------------------------------------------------


def _facts(**overrides: Any) -> WorldFacts:
    base: dict[str, Any] = {
        "stamp": "2026-12-21 00:00:00 UTC",
        "backend": probe.BACKEND_LITE,
        "collection": "kb_baseline",
        "embedding_model": "qwen3.7-text-embedding",
        "embedding_dim": 8,
        "reranker": RERANKER_IDENTITY,
        "docs": 2,
        "chunks": 40,
        "indexed_rows": 40,
        "candidate_width": 4,
        # 三档各一行：`judge` 自 2026-12-21 起缺任一档就判无结论。
        # 这个数必须与 `_clean_rows` 同批动——只对一侧会让「缺档」与「表残缺」两支互顶。
        "declared_cases": 3,
        "indexable_pairs": frozenset({(1, 1), (2, 1)}),
        "corpus_sha": "a" * 12,
        "dataset_sha": "b" * 12,
    }
    base.update(overrides)
    return WorldFacts(**base)


def _staff(**overrides: Any) -> CaseReading:
    base: dict[str, Any] = {
        "case_id": _STAFF_CASE,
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
        "case_id": _BLIND_CASE,
        "tier": TIER_BLIND,
        "k": 5,
        "forbidden": ((1, 1),),
        "control": _STAFF_CASE,
    }
    base.update(overrides)
    return CaseReading(**base)


def _partial(**overrides: Any) -> CaseReading:
    """第三档那一格：同一道 staff 题，`(1,1)` 可见、`(2,1)` 对它隐身。

    它必须**同时**出现在这里与 `_facts` 的 `declared_cases` 里——`judge` 从 2026-12-21 起
    把「缺第三档」判成无结论，一份两行的干净表就不再是干净表。
    """
    base: dict[str, Any] = {
        "case_id": f"{_STAFF_CASE}{probe.PARTIAL_SUFFIX}",
        "tier": TIER_PARTIAL,
        "k": 5,
        "expected": ((1, 1),),
        "hidden": ((2, 1),),
        "recalled": ((1, 1),),
        "dense_hits": 2,
        "sparse_hits": 1,
        "fused_candidates": 3,
        "control": _STAFF_CASE,
    }
    base.update(overrides)
    return CaseReading(**base)


def _clean_rows() -> list[CaseReading]:
    return [_staff(), _partial(), _blind()]


def _perfect_column(stage: str, **overrides: Any) -> AblationReading:
    """一列满分。四个指标的字面值写全，缺一个就会被构造期那一支拦住（那是想要的行为）。"""
    base: dict[str, Any] = {
        "stage": stage,
        "cases": 2,
        "scored": 2,
        "errored": 0,
        "means": dict.fromkeys(METRIC_KEYS, 1.0),
    }
    base.update(overrides)
    return AblationReading(**base)


def _result(**overrides: Any) -> RetrievalResult:
    base: dict[str, Any] = {
        "visibility": ChunkVisibility(tenant_id=1, principal_refs=()),
        "chunks": (RetrievedChunk(chunk_id=7, text="t", document_id=1, version_id=1),),
        "dense_hits": 4,
        "sparse_hits": 3,
        "fused_candidates": 5,
    }
    base.update(overrides)
    return RetrievalResult(**base)


# ---------------------------------------------------------------------------
# 名单：四列与链路枚举必须同源
# ---------------------------------------------------------------------------


def test_the_column_names_are_the_chain_order() -> None:
    """`ABLATION_STAGES` 是字符串，`STAGES` 是链路枚举——两处名单靠这一发对拍。

    读数层刻意不吃 `services/retrieval`（它要能离线钉），所以漂移在结构上是可能的；
    探针 import 期那道守卫是**运行时**的，这一发是**用例级**的，两者都要在：前者让一次
    敲错的探针当场炸，后者让「有人只改了一侧」在 `make test` 里就红。
    """
    assert ABLATION_STAGES == (STAGE_DENSE, STAGE_SPARSE, STAGE_FUSED, STAGE_RERANKED)
    assert tuple(stage.value for stage in STAGES) == ABLATION_STAGES


# ---------------------------------------------------------------------------
# 读数层：AblationReading 的构造期形状
# ---------------------------------------------------------------------------


def test_an_unregistered_column_is_refused_at_construction() -> None:
    """加一列要先决定它对应哪一段链路，不是在表里多一行——构造期就挡，不留到渲染。"""
    with pytest.raises(ValueError, match="未知消融列"):
        _perfect_column("hybrid")


def test_a_column_missing_a_metric_is_refused_rather_than_rendered_as_zero() -> None:
    """缺指标会渲染成 `-` 还是 `0` 取决于走哪一支；构造期拒掉就没这个问题（规矩 10）。"""
    with pytest.raises(ValueError, match="缺指标"):
        AblationReading(
            stage=STAGE_DENSE,
            cases=1,
            scored=1,
            errored=0,
            means={"recall": 1.0, "hit": 1.0, "mrr": 1.0},
        )


def test_the_counts_of_a_column_cannot_exceed_its_cases() -> None:
    with pytest.raises(ValueError, match="多于用例总数"):
        _perfect_column(STAGE_DENSE, cases=1, scored=2)
    with pytest.raises(ValueError, match="多于用例总数"):
        _perfect_column(STAGE_DENSE, cases=1, errored=2)


def test_an_empty_column_is_not_perfect() -> None:
    """**没有计分行时 `is_perfect` 为假**：否则「这一格一条都没跑成」会被读成「饱和」。

    饱和那一支的动作是「去改语料」，空表的动作是「去修装配」——把后者折进前者就把人支到
    错的那一侧，而这正是本表最不该发生的一种误读。
    """
    empty = AblationReading(
        stage=STAGE_DENSE,
        cases=0,
        scored=0,
        errored=0,
        means=dict.fromkeys(METRIC_KEYS, None),
    )
    assert empty.is_perfect is False
    assert empty.as_row().endswith("-")


def test_a_perfect_column_needs_every_metric_at_the_ceiling() -> None:
    assert _perfect_column(STAGE_FUSED).is_perfect is True
    one_short = {**dict.fromkeys(METRIC_KEYS, 1.0), "ndcg": 0.98}
    assert _perfect_column(STAGE_FUSED, means=one_short).is_perfect is False


# ---------------------------------------------------------------------------
# 读数层：ablation_reading 复用分档算术
# ---------------------------------------------------------------------------


def test_a_column_is_folded_from_the_same_arithmetic_as_the_tier_table() -> None:
    """列的均值**由 `summarise_tier` 折出来**，不另算一遍：算两遍就有对不上的一天。"""
    rows = [_staff(), _staff(case_id="qa-02", recalled=((2, 1),))]
    column = ablation_reading(STAGE_DENSE, rows)
    summary = summarise_tier(rows, TIER_STAFF)
    assert (column.cases, column.scored, column.errored) == (
        summary.cases,
        summary.with_expected,
        summary.errored,
    )
    assert {name: column.metric(name) for name in METRIC_KEYS} == {
        name: summary.means[name] for name in METRIC_KEYS
    }


def test_the_blind_tier_is_not_part_of_a_column() -> None:
    """blind 档期望集为空、召回合法为 0。并进来会让「dense 比 reranked 差」这种差
    由**权限**而非排序产生，那张表就废了。"""
    column = ablation_reading(STAGE_DENSE, _clean_rows())
    assert column.cases == 1
    assert column.metric("recall") == 1.0


def test_the_partial_tier_is_not_part_of_a_column() -> None:
    """读数层那一半：`ablation_reading` 只折有权档，第三档不进分母。

    与上面那发配对是因为**两侧都可能在偷加行**：入口层漏挡会让第三档进 `columns`，
    读数层放宽会让它进 `cases`。这里刻意把第三档那一格的 recall 造成 **0.0**——
    用 `_clean_rows()` 那个 1.0 的夹具，两档并进一列与不并进是同一个数，等于没断言。
    """
    rows = [_staff(), _partial(recalled=(), dense_hits=1, sparse_hits=1, fused_candidates=2)]
    column = ablation_reading(STAGE_DENSE, rows)
    assert (column.cases, column.scored, column.errored) == (1, 1, 0)
    assert column.metric("recall") == 1.0  # 并进来就是 (1.0 + 0.0) / 2 = 0.5


def test_unlabelled_hard_negatives_read_as_absent_not_as_zero() -> None:
    """没标注交 `None`（渲染成 `-`）而不是 0：0 说的是「标了且都没挤进来」，是一句结论。"""
    column = ablation_reading(STAGE_DENSE, [_staff()])
    assert column.hard_negative_hits is None
    assert column.as_row().rstrip().endswith("-")


def test_labelled_distractors_are_counted_across_the_column() -> None:
    rows = [
        _staff(distractors=((9, 1),), recalled=((1, 1), (9, 1))),
        _staff(case_id="qa-02", distractors=((8, 1),), recalled=((2, 1),)),
    ]
    assert ablation_reading(STAGE_DENSE, rows).hard_negative_hits == 1


def test_a_pair_that_is_both_expected_and_distractor_is_refused() -> None:
    """同一格既算「该召回」又算「不许挤进来」时，硬负例计数会随遍历次序翻——构造期就拒。"""
    with pytest.raises(ValueError, match="硬负例"):
        _staff(expected=((1, 1),), distractors=((1, 1),))


# ---------------------------------------------------------------------------
# 读数层：judge 的消融两支（缺列 / 饱和），各带正对照
# ---------------------------------------------------------------------------


def test_four_perfect_columns_are_not_discriminating_evidence() -> None:
    """四列全满分 ⇒ INCONCLUSIVE。这一支说的是**用例集饱和**，动作是改语料而不是改检索参数。"""
    columns = [_perfect_column(stage) for stage in ABLATION_STAGES]
    verdict = judge(_clean_rows(), _facts(), ablation=columns)
    assert verdict.outcome is Outcome.INCONCLUSIVE
    assert any("饱和" in reason for reason in verdict.reasons)


def test_one_imperfect_column_keeps_the_run_green() -> None:
    """正对照：只把 dense 那一列的 ndcg 落下来，饱和那一支就**不该**咬。

    没有这一发，「四列全满分才翻」与「随便什么消融表都翻」在断言上分不开——后者会让
    `--ablate` 永远交不出 OK，于是没人会去用它。
    """
    columns = [
        _perfect_column(STAGE_DENSE, means={**dict.fromkeys(METRIC_KEYS, 1.0), "ndcg": 0.71}),
        _perfect_column(STAGE_SPARSE),
        _perfect_column(STAGE_FUSED),
        _perfect_column(STAGE_RERANKED),
    ]
    verdict = judge(_clean_rows(), _facts(), ablation=columns)
    assert verdict.outcome is Outcome.OK, verdict.reasons


def test_an_incomplete_ablation_table_is_a_split_not_a_short_table() -> None:
    """少一列会说「表与名单不符」而不是悄悄少渲染一行：缺的那列恰好是「加那一段值不值」。"""
    columns = [_perfect_column(stage) for stage in (STAGE_DENSE, STAGE_SPARSE, STAGE_FUSED)]
    verdict = judge(_clean_rows(), _facts(), ablation=columns)
    assert verdict.outcome is Outcome.INCONCLUSIVE
    named = [r for r in verdict.reasons if "与四列名单不符" in r]
    assert len(named) == 1, verdict.reasons
    assert STAGE_RERANKED in named[0], "理由要点名缺的是哪一列"


def test_the_saturation_gate_waits_for_a_complete_table() -> None:
    """缺列与饱和**各说一件事，不合并**：三支都成立时先报缺列，因为那是装配问题。

    这一发守的是 `judge` 里 `elif` 的那个次序：把 `elif` 写成 `if`，一份三列满分的残缺表
    会同时拿到两条理由，读的人会先去加语料而漏掉真正坏掉的那一格。
    """
    columns = [_perfect_column(stage) for stage in (STAGE_DENSE, STAGE_SPARSE, STAGE_FUSED)]
    reasons = judge(_clean_rows(), _facts(), ablation=columns).reasons
    assert not any("饱和" in reason for reason in reasons)


def test_no_ablation_at_all_leaves_the_rung_alone() -> None:
    """不跑消融时那条闸整个不参与：没跑 ≠ 跑了全满分。默认档必须仍然能交 OK。"""
    assert judge(_clean_rows(), _facts()).outcome is Outcome.OK


# ---------------------------------------------------------------------------
# 读数层：报告的消融节与重排器那一行
# ---------------------------------------------------------------------------


def _render(ablation: tuple[AblationReading, ...] = (), **facts_overrides: Any) -> str:
    facts = _facts(**facts_overrides)
    columns = ablation or ()
    verdict = judge(_clean_rows(), facts, ablation=columns)
    return "\n".join(report_lines(_clean_rows(), facts, verdict, ablation=columns))


def test_the_header_names_the_reranker_that_actually_ran() -> None:
    """报告头那一行是消融表的**限定语**，摆在表之前而不是附注里。"""
    assert "- 重排器：`identity`" in _render()
    assert "- 重排器：`qwen3-rerank`" in _render(reranker="qwen3-rerank")


def test_the_ablation_section_is_absent_when_not_ablated() -> None:
    """没跑消融就不渲染空表：否则「没跑」与「跑了是 0」在纸面上同形。"""
    body = _render()
    assert "## 消融四列" not in body


def _ablation_rows(body: str) -> list[list[str]]:
    """从渲染出的报告里取回四列那四行。

    按**首 token 是否在名单里**筛，而不是按行号或按制表位对齐筛：后者会让渲染层改一下
    列宽就把断言炸红，而本格要钉的是「四列都在、次序是链路序」这件事。
    """
    section = body.split("## 消融四列", 1)[1]
    rows: list[list[str]] = []
    for line in section.splitlines():
        words = line.split()
        if len(words) > 1 and words[0] in set(ABLATION_STAGES):
            rows.append(words)
    return rows


def test_the_ablation_section_renders_four_rows_in_chain_order() -> None:
    columns = tuple(
        _perfect_column(stage, means=dict.fromkeys(METRIC_KEYS, 0.5 + 0.1 * index))
        for index, stage in enumerate(ABLATION_STAGES)
    )
    section = _render(ablation=columns)
    assert [row[0] for row in _ablation_rows(section)] == list(ABLATION_STAGES)
    assert "同一条查询向量、同一个候选宽" in section


def test_the_identity_reranker_disclaims_the_rerank_gain() -> None:
    """恒等档：末列与融合列同数是**算术必然**，报告必须自己说出这句话。

    这是路线图第 4 项那句「不能把恒等列写成 rerank 的贡献」在渲染层的落点。
    """
    columns = tuple(_perfect_column(stage) for stage in ABLATION_STAGES)
    body = _render(ablation=columns, reranker=RERANKER_IDENTITY)
    assert "同数是算术必然" in body
    assert "本表**不含**重排收益" in body
    assert "--reranker bailian" in body


def test_a_real_reranker_turns_that_difference_into_a_reading() -> None:
    """换成真档位后，同一处措辞必须反过来——否则报告会一边说跑了真重排一边说不含收益。"""
    columns = tuple(_perfect_column(stage) for stage in ABLATION_STAGES)
    body = _render(ablation=columns, reranker="qwen3-rerank")
    assert "**才是**重排的读数" in body
    assert "同数是算术必然" not in body
    assert "重排器是 `qwen3-rerank`（真上游）" in body


def test_an_unlabelled_column_says_so_instead_of_being_read_as_a_clean_sweep() -> None:
    columns = tuple(
        _perfect_column(stage, means=dict.fromkeys(METRIC_KEYS, 0.4)) for stage in ABLATION_STAGES
    )
    body = _render(ablation=columns)
    assert "没有标注" in body


def test_a_saturated_table_points_at_the_verdict_instead_of_celebrating() -> None:
    columns = tuple(_perfect_column(stage) for stage in ABLATION_STAGES)
    body = _render(ablation=columns)
    assert "别把它读成链路已到位" in body


# ---------------------------------------------------------------------------
# 入口层：build_reranker 的三态
# ---------------------------------------------------------------------------


def test_the_default_reranker_keeps_the_candidate_order() -> None:
    """默认档必须是恒等替身：真重排要显式点名，否则一次误敲就烧掉 rerank 调用。

    它不改次序、也不看 `top_n`（截断归检索层的 `rerank_visible`），而**分值必须严格递减**——
    全 1.0 会让上层的同分次序变成「取决于实现」，那是消融表不该有的第二种不确定。
    """
    reranker, label = probe.build_reranker(probe.build_context(), RERANKER_IDENTITY)
    assert label == RERANKER_IDENTITY
    hits = reranker.rerank(query="q", documents=("a", "b", "c"), top_n=2)
    assert [hit.index for hit in hits] == [0, 1, 2], "恒等档不截断，条数由检索层决定"
    scores = [hit.score for hit in hits]
    assert scores == sorted(scores, reverse=True)
    assert len(set(scores)) == len(scores)


def test_an_unknown_reranker_tier_is_a_prerequisite_naming_the_choices() -> None:
    """敲错档位退 2 而不是退回默认：静默退替身会让报告说「不含收益」而人以为跑了真重排。"""
    with pytest.raises(ProbePrerequisiteError, match="cohere") as caught:
        probe.build_reranker(probe.build_context(), "cohere")
    assert RERANKER_IDENTITY in str(caught.value)
    assert probe.RERANKER_BAILIAN in str(caught.value)


def test_the_bailian_tier_uses_the_production_parameter_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真档位的构造参数逐条对拍装配点：**base_url 拿错不报错**，只把 404 折成一次降级。

    这一发是本格最承重的一条。它不检「装出来了」，检的是**用了哪个 base_url 与哪份 spec**——
    拿 `dashscope_base_url`（compatible-mode）当重排地址的下场是每次重排都失败退回融合序，
    而四列表上末列与融合列仍同数，读起来像「重排没有收益」。
    """
    seen: dict[str, Any] = {}

    class _Spec:
        model = "qwen3-rerank"

    class _Fake:
        def __init__(self, **kwargs: Any) -> None:
            seen.update(kwargs)
            self.spec = _Spec()

    settings = probe.build_context(dashscope_api_key="test-key-not-a-secret")
    monkeypatch.setattr(probe, "BailianReranker", _Fake)
    reranker, label = probe.build_reranker(settings, probe.RERANKER_BAILIAN)

    # 报告那一行印的是**档位里的模型名**，不是厂商名也不是档位词：`report_lines` 靠它判
    # 「恒等 / 真重排」两支，写 `bailian` 会让一句没跑过的话出现在表头
    assert label == seen["spec"].model
    assert label not in probe.RERANKER_CHOICES
    assert label == settings.rerank_model
    assert reranker is not None
    assert seen["base_url"] == probe.rerank_base_url_from_settings(settings)
    # 反向一格：拿 compatible-mode 那个地址当重排地址**不报错**，只把 404 折成一次降级，
    # 于是末列与融合列仍然同数——看着像「重排没有收益」，实际是 base_url 写错
    assert seen["base_url"] != settings.dashscope_base_url
    assert seen["api_key"] == settings.require_dashscope_key()
    assert seen["retry"] == probe.read_retry_policy_from_settings(settings)
    assert seen["spec"].model == settings.rerank_model


def test_a_reranker_that_cannot_be_built_is_a_prerequisite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """构造失败要说「装不出来」并退 2：让它活到用例层，每条用例各挂一次，红话指向检索链。"""

    def _boom(**_kwargs: Any) -> Any:
        raise RuntimeError(f"bad config {_SENTINEL}")

    settings = probe.build_context(dashscope_api_key="test-key-not-a-secret")
    monkeypatch.setattr(probe, "BailianReranker", _boom)
    with pytest.raises(ProbePrerequisiteError, match="装不出来") as caught:
        probe.build_reranker(settings, probe.RERANKER_BAILIAN)
    assert _SENTINEL not in str(caught.value)


# ---------------------------------------------------------------------------
# 入口层：候选窗
# ---------------------------------------------------------------------------


def test_narrowing_keeps_the_collection_and_the_semantic_space() -> None:
    """裸构造 `RetrievalConfig(candidate_width=6)` 悄悄换掉集合名、语义空间钉选与维度校验。

    这条不是防「写不出来」，是防「写出来仍然全红且红话指向错的地方」——24 发用例一起挂
    而没人会去查配置，就是格 1 §3 那一句被现量否证的过程。
    """
    settings = probe.build_context(milvus_collection="kb_window_probe")
    cfg = probe.probe_config(settings, 6)
    assert cfg.collection == "kb_window_probe"
    assert cfg.embedding_model == settings.embedding_model
    assert cfg.expected_vector_dim == settings.embedding_dim
    assert cfg.candidate_width == 6
    # ef 不跟窗口一起缩：那是索引自己的扫描深度，与「交给融合几行」是两件事
    assert cfg.hnsw_ef_search == HNSW_EF_SEARCH


def test_an_absent_width_is_the_production_window() -> None:
    settings = probe.build_context()
    assert probe.probe_config(settings, None) == RetrievalConfig.from_settings(settings)
    assert probe.probe_config(settings, None).candidate_width == CANDIDATE_WIDTH


def test_a_window_below_the_truncation_is_refused_before_the_first_rpc() -> None:
    """窗比截断窄是**旗标敲错**，退 2；把它跑成一次基线为 0 的读数才是真的把人害了。

    `dataclasses.replace` 重跑 `__post_init__`，所以这道冲突不需要探针自己写判据——
    探针要做的是把那个异常翻成「前置不齐」而不是让它裸逃（逃出去的 `ValueError` 不是 API 面）。
    """
    settings = probe.build_context()
    top_n = RetrievalConfig.from_settings(settings).rerank_top_n
    with pytest.raises(ProbePrerequisiteError, match="冲突"):
        probe.probe_config(settings, top_n - 1)


def test_config_and_candidate_width_cannot_both_be_given(tmp_path: Path) -> None:
    """两个入口同时给就不知道报告头上那个覆盖率是谁说的——当场抛，不猜优先序。"""
    with pytest.raises(ProbePrerequisiteError, match="只能给一个"):
        probe.run_probe(
            probe.build_context(),
            scratch_root=tmp_path,
            client=object(),
            config=RetrievalConfig(),
            candidate_width=6,
        )


# ---------------------------------------------------------------------------
# 入口层：四列共用一次 embedding
# ---------------------------------------------------------------------------


def _world() -> probe.SeededWorld:
    return probe.SeededWorld(
        tenant_id=1,
        kb_id=2,
        # 三档各一个提问者；`clerk` 是运行期第三档的 asker 键（不是语料侧 `asks_as`）。
        # 本文件的 `_read_all` 用例都打桩掉了取数，所以这里只需要名字齐，不需要真部门。
        asker_ids={"staff": 3, "clerk": 5, "outsider": 4},
        resolver={},
        pair_labels={},
        db_chunks=2,
        indexed_rows=2,
    )


def _case(**overrides: Any) -> EvalCase:
    """一枚 staff 档用例，**不带 `forbidden`**。

    带它就变成负断言，而 `EvalCase` 构造期要求负断言必须带 `positive_control` 且指向
    **同一数据集里在册**的用例——单用例夹具带上它就装不出来。那是真闸（它挡的是
    「断的是检索坏了而不是权限收住了」），所以绕开它的是夹具的取值，不是那道闸。
    """
    base: dict[str, Any] = {
        "case_id": _STAFF_CASE,
        "question": "住宿上限",
        "k": 5,
        "expected": ((1, 1),),
        "key_points": ("每晚限额",),
    }
    base.update(overrides)
    return EvalCase(**base)


def _blind_case(**overrides: Any) -> EvalCase:
    """一枚 blind 档用例，形状与 `policy_corpus._blind` 派生出来的那一格一致。

    空期望要同时清空 `key_points` 并配 `NO_RELEVANT_SOURCES`，否则 `EvalCase` 构造期就拒
    （拒答用例不得带答案要点——两个真值来源）；正对照指向在册的那一枚 staff 用例，
    这是负断言的配对要求。
    """
    base: dict[str, Any] = {
        "case_id": _BLIND_CASE,
        "expected": (),
        "forbidden": ((1, 1),),
        "key_points": (),
        "expected_refusal": RefusalReason.NO_RELEVANT_SOURCES,
        "positive_control": _STAFF_CASE,
    }
    base.update(overrides)
    return dataclasses.replace(_case(), **base)


def _dataset() -> EvalDataset:
    return EvalDataset(cases=(_case(),))


def _pair_dataset() -> EvalDataset:
    return EvalDataset(cases=(_case(), _blind_case()))


def test_the_four_columns_share_one_query_vector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """一次 `build_text_query` + 四次 `retrieve_staged`，**不是**四次完整入口。

    跑四次完整入口会发四次查询 embedding：真上游的向量不逐位可复现，量到的列间差里就混着
    向量差，而「融合这一段值不值」与「这条路稳不稳」是两个问题。
    """
    built: list[dict[str, Any]] = []
    out_cfg = RetrievalConfig(candidate_width=6, rerank_top_n=5, hnsw_ef_search=8)

    def _build(**kwargs: Any) -> tuple[Any, RetrievalConfig]:
        built.append(kwargs)
        return SimpleNamespace(text="住宿上限", vector=(0.1, 0.2)), out_cfg

    staged: list[tuple[Any, RetrievalConfig]] = []

    def _staged(_client: Any, query: Any, *, stage: Any, config: RetrievalConfig, **_kw: Any):
        staged.append((stage, config))
        return _result()

    monkeypatch.setattr(probe, "principals_for_user", lambda *_a, **_k: object())
    monkeypatch.setattr(probe, "build_text_query", _build)
    monkeypatch.setattr(probe, "retrieve_staged", _staged)

    readings = probe.read_case_stages(
        probe.build_context(),
        None,
        None,
        None,
        _world(),
        _case(),
        identity="staff",
        reranker=probe._IdentityReranker(),
        config=RetrievalConfig(candidate_width=9, rerank_top_n=5),
    )

    assert len(built) == 1, "四条链共一份向量，一次都不许多发"
    assert [stage.value for stage, _cfg in staged] == list(ABLATION_STAGES)
    assert built[0]["config"].candidate_width == 9
    # 四列吃的是 build_text_query **套完档位后**那份配置，不是手里那份入参
    assert {id(cfg) for _stage, cfg in staged} == {id(out_cfg)}
    assert tuple(readings) == ABLATION_STAGES
    assert all(readings[stage].error == "" for stage in ABLATION_STAGES)


def test_the_distractor_set_comes_from_the_case_not_the_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """硬负例集的唯一来源是 `EvalCase.distractors`，**不是**调用方另塞一份。

    原先这一格从入参走（那时语料还没标过硬负例，入参是唯一通路）。标注落地之后，
    「用例上标了一套、读数按另一套算」就成了规矩 10 禁的那一格：`recall` 与
    `hard_negative_hits` 会各自吃一个集合，而两个数都动不了、表上看不出串了。
    所以这一发断的是**来源**，改法是把它挂到用例上再读回来。
    """
    monkeypatch.setattr(probe, "principals_for_user", lambda *_a, **_k: object())
    monkeypatch.setattr(
        probe,
        "build_text_query",
        lambda **_kw: (SimpleNamespace(text="q", vector=()), RetrievalConfig(candidate_width=6)),
    )
    monkeypatch.setattr(probe, "retrieve_staged", lambda *_a, **_k: _result())
    readings = probe.read_case_stages(
        probe.build_context(),
        None,
        None,
        None,
        _world(),
        _case(distractors=((9, 1),)),
        identity="staff",
        reranker=probe._IdentityReranker(),
    )
    assert all(row.distractors == ((9, 1),) for row in readings.values())
    assert all(row.expected == ((1, 1),) and row.tier == TIER_STAFF for row in readings.values())


def test_the_read_layer_takes_no_distractor_override_anymore() -> None:
    """入参那一支已经**删掉**，不是留着不用：留着就有两个来源，而第二个悄悄赢。

    这一发钉的是形状而不是行为——它挡的是「有人为了省事把 kwarg 加回来」，那一步不报错，
    只会让上面那一发变成唯一还指着真值的断言。
    """
    with pytest.raises(TypeError):
        probe.read_case(
            probe.build_context(),
            None,
            None,
            None,
            _world(),
            _case(),
            identity="staff",
            reranker=probe._IdentityReranker(),
            distractors=((9, 1),),
        )


def test_an_assembly_failure_lands_on_all_four_columns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """装配挂了就**四列同挂**：交三列会被判成「表与名单不符」，把人指向语料而不是指向配置。"""

    def _build(**_kw: Any) -> Any:
        raise _ShapedCallError(_SENTINEL, kind="auth", status=401)

    monkeypatch.setattr(probe, "principals_for_user", lambda *_a, **_k: object())
    monkeypatch.setattr(probe, "build_text_query", _build)
    monkeypatch.setattr(probe, "retrieve_staged", lambda *_a, **_k: pytest.fail("挂了就不该发检索"))
    readings = probe.read_case_stages(
        probe.build_context(),
        None,
        None,
        None,
        _world(),
        _case(),
        identity="staff",
        reranker=probe._IdentityReranker(),
    )
    assert tuple(readings) == ABLATION_STAGES
    assert all(row.error.startswith("_ShapedCallError") for row in readings.values())
    assert all(row.recalled == () for row in readings.values())
    assert _SENTINEL not in " ".join(row.error for row in readings.values())


def test_one_column_being_unmeasurable_does_not_void_the_other_three(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """单列量不了是那一格的读数：其余三列仍是数据。整格作废会把一次索引抖动放大成整轮重跑。"""

    def _staged(_client: Any, query: Any, *, stage: Any, **_kw: Any):
        if stage.value == STAGE_SPARSE:
            raise _ShapedCallError(_SENTINEL, kind="bad_request", status=400)
        return _result()

    monkeypatch.setattr(probe, "principals_for_user", lambda *_a, **_k: object())

    def _build_trivial(**_kw: Any) -> tuple[Any, RetrievalConfig]:
        return SimpleNamespace(text="q", vector=(0.1,)), RetrievalConfig(candidate_width=6)

    monkeypatch.setattr(probe, "build_text_query", _build_trivial)
    monkeypatch.setattr(probe, "retrieve_staged", _staged)
    readings = probe.read_case_stages(
        probe.build_context(),
        None,
        None,
        None,
        _world(),
        _case(),
        identity="staff",
        reranker=probe._IdentityReranker(),
    )
    assert readings[STAGE_SPARSE].error.startswith("_ShapedCallError")
    assert readings[STAGE_DENSE].error == ""
    assert readings[STAGE_RERANKED].recalled == ((1, 1),)


class _ShapedCallError(RuntimeError):
    """带 `kind` 与 `status_code` 的失败形状（`llm/call.py` 的外壳）。"""

    def __init__(self, message: str, *, kind: str, status: int) -> None:
        super().__init__(message)
        self.kind = kind
        self.status_code = status


# ---------------------------------------------------------------------------
# 入口层：消融的射程与末列复用
# ---------------------------------------------------------------------------


def _fake_columns(tag: str) -> dict[str, CaseReading]:
    return {stage: _staff(case_id=f"{tag}-{stage}", tier=TIER_STAFF) for stage in ABLATION_STAGES}


def _plain_reader(**by_identity: CaseReading) -> Any:
    """按 asker 键分派的完整入口替身；**没登记的那一枚当场 fail**。

    不写成 `lambda *_a, **_kw: _blind()`：第三档落地后一道有权档的题会走两次完整入口，
    一律返回同一行就让「少跑一档」与「两档同形」在断言上分不开（而那正是本格唯一要防的错）。
    """

    def _read(*_a: Any, **kwargs: Any) -> CaseReading:
        identity = str(kwargs["identity"])
        if identity not in by_identity:
            pytest.fail(f"完整入口被一个没登记的身份调到：{identity!r}")
        return by_identity[identity]

    return _read


def test_the_reranked_column_is_the_main_row_not_a_second_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """末列**直接充当**逐用例表那一行。重跑一遍完整链路就会在同一张表里留两个数。"""
    stages = _fake_columns("qa")
    monkeypatch.setattr(probe, "read_case_stages", lambda *_a, **_k: stages)
    # 只登记第三档那一枚：有权档要是也走完整入口，`_plain_reader` 当场 fail（那正是旧写法
    # 那句 `pytest.fail("staff 档开了消融就不该走完整入口")` 现在管的那件事）。
    monkeypatch.setattr(probe, "read_case", _plain_reader(clerk=_partial()))
    rows, columns = probe._read_all(
        probe.build_context(),
        None,
        None,
        None,
        _world(),
        _dataset(),
        config=RetrievalConfig(candidate_width=6),
        ablate=True,
        reranker=probe._IdentityReranker(),
    )
    assert rows == [stages[STAGE_RERANKED], _partial()]
    assert columns[STAGE_FUSED] == [stages[STAGE_FUSED]]


def test_the_non_staff_tiers_stay_out_of_every_column(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同一轮里只有 staff 档进四列；blind 与 partial **各按自己的理由**只进逐用例表。

    两支的理由不许并成一句（规矩 10）：**blind** 的召回合法为 0，并进来会让四列出现
    「dense 比 reranked 差」这种由权限而非排序产生的差；**partial** 的召回不为 0，但它的
    **分母换了**（隐身那几格不计入期望），并进来等于把两道不同的题算成同一列。

    断言取「列里只有 staff 那一格」而不是「列是空的」——空列同时兼容「三档都没进」这一种错法；
    而主表那一行序同时钉住「一道有权档的题交回两行」，少跑一档在这张表上就藏不住。
    """
    monkeypatch.setattr(probe, "read_case_stages", lambda *_a, **_k: _fake_columns("qa"))
    monkeypatch.setattr(probe, "read_case", _plain_reader(clerk=_partial(), outsider=_blind()))
    rows, columns = probe._read_all(
        probe.build_context(),
        None,
        None,
        None,
        _world(),
        _pair_dataset(),
        config=RetrievalConfig(candidate_width=6),
        ablate=True,
        reranker=probe._IdentityReranker(),
    )
    assert [row.case_id for row in rows] == [f"qa-{STAGE_RERANKED}", _PARTIAL_CASE, _BLIND_CASE]
    for stage in ABLATION_STAGES:
        assert [row.case_id for row in columns[stage]] == [f"qa-{stage}"]
        assert all(row.tier == TIER_STAFF for row in columns[stage])


def test_without_ablation_every_case_goes_through_the_plain_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """默认档一个 RPC 都不多：`--ablate` 缺席时四列压根不存在，逐用例表走原路。"""
    monkeypatch.setattr(
        probe, "read_case_stages", lambda *_a, **_k: pytest.fail("没开消融不该拆列")
    )
    monkeypatch.setattr(probe, "read_case", _plain_reader(staff=_staff(), clerk=_partial()))
    rows, columns = probe._read_all(
        probe.build_context(),
        None,
        None,
        None,
        _world(),
        _dataset(),
        config=RetrievalConfig(candidate_width=6),
        ablate=False,
        reranker=probe._IdentityReranker(),
    )
    # 2 而不是 1：有权档那一道题现在由两个人问，而**默认档不多发一次 embedding** 说的是
    # 「不拆四列」，不是「只跑一个人」——第三档那一格本来就是一次完整链路。
    assert [row.case_id for row in rows] == [_STAFF_CASE, _PARTIAL_CASE]
    assert all(columns[stage] == [] for stage in ABLATION_STAGES)


# ---------------------------------------------------------------------------
# 入口层：CLI 旗标（退 2 的两支都排在碰文件系统之前）
# ---------------------------------------------------------------------------


def test_a_misspelt_reranker_is_refused_before_reading_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("档位名不对就不该再往下走一步")

    monkeypatch.setattr(probe, "build_context", _boom)
    args = probe._parse_args([probe.CONFIRM_FLAG, "--reranker", "cohere"])
    assert args.reranker == "cohere"
    with pytest.raises(ProbePrerequisiteError, match="不在名单里"):
        probe.prepare(args)


def test_a_non_positive_window_is_refused_before_making_a_scratch_dir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--candidate-width 0` 不是「不限制」。省掉旗标才是不收窄。"""
    monkeypatch.setattr(probe.Path, "mkdir", lambda *_a, **_k: None)
    made: list[str] = []

    def _mkdtemp(*_a: Any, **_k: Any) -> Path:
        made.append("dir")
        return Path("/tmp/scratch-must-not-be-made")

    monkeypatch.setattr(probe.tempfile, "mkdtemp", _mkdtemp)
    args = probe._parse_args([probe.CONFIRM_FLAG, "--candidate-width", "0"])
    assert args.candidate_width == 0
    with pytest.raises(ProbePrerequisiteError, match="正整数"):
        probe.prepare(args)
    assert made == []


def test_the_new_flags_default_to_the_previous_rung() -> None:
    """不加旗标 = 上一轮那把尺子：不收窄、不消融、挂恒等替身。

    这一发守的是既有 105 发用例与新旗标共存的前提——默认值一旦变成「消融开、窗收窄」，
    旧报告就不可复现了。
    """
    args = probe._parse_args([probe.CONFIRM_FLAG])
    assert (args.candidate_width, args.ablate, args.reranker) == (None, False, RERANKER_IDENTITY)


def test_an_absent_width_stays_absent_rather_than_becoming_zero() -> None:
    args = probe._parse_args([probe.CONFIRM_FLAG, "--candidate-width", "7"])
    assert args.candidate_width == 7
    assert probe._parse_args([probe.CONFIRM_FLAG]).candidate_width is None


def test_main_passes_the_three_knobs_into_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """接线一格只有这一发能证：漏传一个旗标不报错，表现是「加了 --ablate 而表里没那节」。"""
    seen: dict[str, Any] = {}

    def _run(_settings: Any, **kwargs: Any) -> tuple[tuple[str, ...], Any]:
        seen.update(kwargs)
        return (), judge(_clean_rows(), _facts())

    monkeypatch.setattr(
        probe, "prepare", lambda _a: (probe.build_context(), Path("/tmp/x"), object())
    )
    monkeypatch.setattr(probe, "_drop_scratch", lambda _p: None)
    monkeypatch.setattr(probe, "_close", lambda _c: None)
    monkeypatch.setattr(probe, "run_probe", _run)

    assert (
        probe.main(
            [probe.CONFIRM_FLAG, "--ablate", "--candidate-width", "6", "--reranker", "bailian"]
        )
        == 0
    )
    assert (seen["ablate"], seen["candidate_width"], seen["reranker_kind"]) == (
        True,
        6,
        "bailian",
    )


# ---------------------------------------------------------------------------
# 读数层：名次位移折进消融表（P8 第三轮 格 26，任务 2 的「折叠补齐」那一半）
# ---------------------------------------------------------------------------
#
# 这一族**一律走 `read.<符号>` 的模块属性写法**，不像文件顶部那样 named import。理由是 RED 档
# 的可读性（规矩 24 同族）：`from kb.tools.retrieval_baseline_read import MovementReading`
# 会让整份文件在收集期就 ImportError，于是「红在缺字段」与「红在别处」在摘要里逐字同形，
# 而本格要量的恰恰是前者。属性写法把每一次缺字段压到它自己的第一行断言上。
# 收口后**不改回** named import：留着的成本是几行前缀，收益是下一格再加字段时这条 RED 形状还在。


def test_the_movement_legs_are_the_three_pairs_the_columns_can_form() -> None:
    """三条腿各有归属，而 **dense→sparse 刻意不在列**：两列是并列的两条召回路，
    不是同一条路的先后两段——拿它们做位移会把「sparse 独有条目」全算成「从第 0 名升上来」。
    """
    assert read.MOVEMENT_PAIRS == (
        (STAGE_DENSE, STAGE_FUSED),
        (STAGE_SPARSE, STAGE_FUSED),
        (STAGE_FUSED, STAGE_RERANKED),
    )
    for pair in read.MOVEMENT_PAIRS:
        assert set(pair) <= set(ABLATION_STAGES)
    assert (STAGE_DENSE, STAGE_SPARSE) not in read.MOVEMENT_PAIRS


def _movement(**overrides: Any) -> Any:
    """一行的字面全量。少写一格就被构造期拦住——与 `_perfect_column` 同一取舍。

    默认值是手算出来的那一格：before `((1,1),(2,1),(3,1))` 对 after `((2,1),(1,1),(4,1))`，
    金标 `((1,1),)`。逐格推导写在
    `test_the_hand_computed_leg_is_pinned_field_by_field` 的注释里。
    """
    base: dict[str, Any] = {
        "from_stage": STAGE_DENSE,
        "to_stage": STAGE_FUSED,
        "cases": 1,
        "skipped": 0,
        "common": 2,
        "promoted": 1,
        "demoted": 1,
        "unmoved": 0,
        "dropped": 1,
        "entered": 1,
        "total_abs_delta": 2,
        "gold_common": 1,
        "gold_promoted": 0,
        "gold_demoted": 1,
        "gold_unmoved": 0,
        "gold_net_delta": -1,
    }
    base.update(overrides)
    return read.MovementReading(**base)


def _mvrow(
    case_id: str,
    recalled: tuple[tuple[int, int], ...],
    **overrides: Any,
) -> CaseReading:
    base: dict[str, Any] = {
        "case_id": case_id,
        "tier": TIER_STAFF,
        "k": 5,
        "expected": ((1, 1),),
        "recalled": recalled,
    }
    base.update(overrides)
    return CaseReading(**base)


def test_the_hand_computed_leg_is_pinned_field_by_field() -> None:
    """手算锚。before 1,2,3 → after 2,1,4：`(1,1)` 从 1 掉到 2，`(2,1)` 从 2 升到 1，
    `(3,1)` 掉出，`(4,1)` 新入；金标只有 `(1,1)` 且它**被挪下去了**——那正是格 4 那句
    「合并序把金标顶出前五」该变成的数（`gold_mean_delta = -1.0`，正数是上移）。
    """
    leg = _movement()
    assert leg.label == "dense→fused"
    assert leg.mean_abs_delta == 1.0
    assert leg.gold_mean_delta == -1.0


def test_an_unlisted_leg_is_refused_at_construction() -> None:
    """加一条腿要先决定它对应哪一段比较，不是在表里多一行（同未知消融列那条）。"""
    with pytest.raises(ValueError, match="未知位移对"):
        _movement(from_stage=STAGE_DENSE, to_stage=STAGE_RERANKED)


def test_the_three_buckets_have_to_close() -> None:
    """`上移+下移+原位 == 共有`，金标同一条。**不闭合就意味着有格子被算了两次或没算**。

    这一支是构造期闸而不是渲染期注释：折表的用处就是拿列间差说话，而一个不闭合的三元组
    会让「融合挪了 11 格」与「融合挪了 14 格」在纸上同样自洽。
    """
    with pytest.raises(ValueError, match="不闭合"):
        _movement(demoted=2)
    with pytest.raises(ValueError, match="不闭合"):
        _movement(gold_promoted=1)


def test_a_zero_common_leg_cannot_carry_an_absolute_delta() -> None:
    """共有为 0 却记着位移总量是自相矛盾的格子：metrics 那边 `mean_abs_delta` 会交 0.0，
    而 0.0 在这张表里读起来像「完全没挪」（规矩 10）。总量随共有一起归零，均值那一格交 `None`。
    """
    zeroed: dict[str, Any] = {
        "common": 0,
        "promoted": 0,
        "demoted": 0,
        "unmoved": 0,
        "gold_common": 0,
        "gold_promoted": 0,
        "gold_demoted": 0,
        "gold_unmoved": 0,
        "gold_net_delta": 0,
    }
    with pytest.raises(ValueError, match="无从平均"):
        _movement(**zeroed)


def test_the_gold_subset_cannot_exceed_the_common_set() -> None:
    with pytest.raises(ValueError, match="金标"):
        _movement(gold_common=3)


def test_the_fold_reproduces_the_hand_computed_leg_across_two_cases() -> None:
    before = [
        _mvrow("q1", ((1, 1), (2, 1), (3, 1))),
        _mvrow("q2", ((5, 1),), expected=((5, 1),)),
    ]
    after = [
        _mvrow("q1", ((2, 1), (1, 1), (4, 1))),
        _mvrow("q2", ((5, 1), (6, 1))),
    ]
    leg = read.movement_reading(STAGE_DENSE, STAGE_FUSED, before, after)
    assert (leg.cases, leg.skipped) == (2, 0)
    assert (leg.common, leg.promoted, leg.demoted, leg.unmoved) == (3, 1, 1, 1)
    assert (leg.dropped, leg.entered, leg.total_abs_delta) == (1, 2, 2)
    # 2/3 截到 ROUND_DIGITS：与四个指标同一截位，别在一列里换尺子
    assert leg.mean_abs_delta == 0.6667
    assert (leg.gold_common, leg.gold_promoted, leg.gold_demoted, leg.gold_unmoved) == (2, 0, 1, 1)
    assert leg.gold_net_delta == -1
    assert leg.gold_mean_delta == -0.5


def test_the_fold_dedupes_a_pair_occupying_several_slots() -> None:
    """交付列里同一版本对可以占好几槽，而 `rank_movement` 要求两侧无重复——**它当场抛**。

    读数层因此必须先按**首次出现**折一遍：这一格答的是「融合把它挪到哪去了」，
    第二次命中不构成第二个名次。第一发断言是这条闸的存在证明，不是可省的对照。
    """
    with pytest.raises(ValueError, match="重复元素"):
        rank_movement(((1, 1), (1, 1), (2, 1)), ((2, 1), (1, 1)))
    leg = read.movement_reading(
        STAGE_DENSE,
        STAGE_FUSED,
        [_mvrow("q", ((1, 1), (1, 1), (2, 1)))],
        [_mvrow("q", ((2, 1), (1, 1)))],
    )
    assert (leg.common, leg.promoted, leg.demoted, leg.dropped, leg.entered) == (2, 1, 1, 0, 0)


def test_a_leg_without_common_pairs_reports_none_not_zero() -> None:
    """两侧毫无交集：`平均|Δ|` 与 `金标净Δ` 交 `None`，而 `掉出=1 / 新入=1` 是有数的。

    「完全没挪」与「无从比较」必须是两个形状——并成一格就会让一份两侧零交集的排序
    被读成「融合没有改变次序」。
    """
    leg = read.movement_reading(
        STAGE_DENSE,
        STAGE_FUSED,
        [_mvrow("q", ((1, 1),))],
        [_mvrow("q", ((2, 1),))],
    )
    assert (leg.common, leg.dropped, leg.entered, leg.total_abs_delta) == (0, 1, 1, 0)
    assert leg.mean_abs_delta is None
    assert leg.gold_mean_delta is None


def test_only_staff_rows_are_folded_and_a_crashed_case_is_skipped_not_counted_as_still() -> None:
    """跑挂的那一格进 `skipped` 而**不进共有**：把它当「名次没动」会静默摊薄均值，
    而那格的真相是「没有读数」。blind 档压根不进分母（它的召回合法为 0）。
    """
    before = [
        _mvrow("q1", ((1, 1),)),
        _mvrow("q2", ((1, 1),), error="上游 500"),
        _mvrow("q3", ((1, 1),), tier=TIER_BLIND, expected=()),
    ]
    after = [
        _mvrow("q1", ((1, 1),)),
        _mvrow("q2", ((1, 1),)),
    ]
    leg = read.movement_reading(STAGE_DENSE, STAGE_FUSED, before, after)
    assert (leg.cases, leg.skipped) == (1, 1)


def test_movement_readings_cover_every_leg_the_columns_can_form() -> None:
    columns = {stage: [_mvrow("q", ((1, 1), (2, 1)))] for stage in ABLATION_STAGES}
    legs = read.movement_readings(columns)
    assert [(leg.from_stage, leg.to_stage) for leg in legs] == list(read.MOVEMENT_PAIRS)


def test_a_missing_column_drops_only_the_legs_that_needed_it() -> None:
    """少一列时只少掉**它参与的**那两条腿：`dense→fused` 仍然量得到。

    缺列这件事由消融表那条闸说（它点名缺的是哪一列），这里不重复报（规矩 10）。
    """
    columns = {
        stage: [_mvrow("q", ((1, 1), (2, 1)))] for stage in (STAGE_DENSE, STAGE_SPARSE, STAGE_FUSED)
    }
    legs = read.movement_readings(columns)
    assert [leg.label for leg in legs] == ["dense→fused", "sparse→fused"]


def _imperfect_columns() -> list[AblationReading]:
    """饱和闸不吃这一套：dense 那一列的 ndcg 落下来，余下三列满分。"""
    return [
        _perfect_column(STAGE_DENSE, means={**dict.fromkeys(METRIC_KEYS, 1.0), "ndcg": 0.71}),
        _perfect_column(STAGE_SPARSE),
        _perfect_column(STAGE_FUSED),
        _perfect_column(STAGE_RERANKED),
    ]


def _three_legs(**over: Any) -> tuple[Any, ...]:
    return (
        _movement(),
        _movement(from_stage=STAGE_SPARSE, to_stage=STAGE_FUSED),
        _movement(from_stage=STAGE_FUSED, to_stage=STAGE_RERANKED, **over),
    )


def test_judge_catches_a_rerank_leg_that_moved_under_the_identity_reranker() -> None:
    """恒等替身下 `fused→reranked` 全零是**算术必然**（那条 docstring 早就写着）。

    量到位移就说明那两列不同源——多半是末列又跑了一次完整入口而换了查询向量，
    或报告头写着 identity 而实际挂着重排器。把「同数是算术必然」那句话从附注升成闸，
    是这一支的全部用处。
    """
    verdict = judge(_clean_rows(), _facts(), ablation=_imperfect_columns(), movement=_three_legs())
    assert verdict.outcome is Outcome.INCONCLUSIVE
    named = [r for r in verdict.reasons if "恒等" in r]
    assert len(named) == 1, verdict.reasons
    assert "fused→reranked" in named[0]


def test_the_identity_gate_is_quiet_when_the_leg_is_zero_by_necessity() -> None:
    """正对照：末列那一行全零（恒等档本该如此）时这一支不该咬。

    少了这一发，「恒等档 + 位移表」就等于永远 INCONCLUSIVE，而恒等档是默认档。
    """
    legs = _three_legs(
        common=2,
        promoted=0,
        demoted=0,
        unmoved=2,
        dropped=0,
        entered=0,
        total_abs_delta=0,
        gold_common=1,
        gold_demoted=0,
        gold_unmoved=1,
        gold_net_delta=0,
    )
    verdict = judge(_clean_rows(), _facts(), ablation=_imperfect_columns(), movement=legs)
    assert verdict.outcome is Outcome.OK, verdict.reasons


def test_a_real_reranker_is_allowed_to_move_things() -> None:
    """方向对照：同一份位移表挂真重排器就**不该**判无结论——那一行正是重排收益本身。"""
    facts = _facts(reranker="qwen3-rerank")
    verdict = judge(_clean_rows(), facts, ablation=_imperfect_columns(), movement=_three_legs())
    assert verdict.outcome is Outcome.OK, verdict.reasons


def test_judge_flags_a_movement_table_that_does_not_match_the_columns() -> None:
    """位移表与消融列不成套要说出口：三列齐而只折了两条腿，读的人会以为第四列不需要比较。"""
    legs = (_movement(), _movement(from_stage=STAGE_SPARSE, to_stage=STAGE_FUSED))
    verdict = judge(_clean_rows(), _facts(), ablation=_imperfect_columns(), movement=legs)
    named = [r for r in verdict.reasons if "不成套" in r]
    assert len(named) == 1, verdict.reasons
    assert "fused→reranked" in named[0]


def test_the_movement_section_is_absent_when_not_folded() -> None:
    """不跑消融就没有位移表；跑消融而没折位移也只有消融表——**两种「没数」都不该渲染空表**。"""
    facts = _facts()
    columns = _imperfect_columns()
    body = "\n".join(
        report_lines(_clean_rows(), facts, judge(_clean_rows(), facts), ablation=columns)
    )
    assert "名次位移" not in body


def test_the_report_renders_one_line_per_leg_and_its_own_denominators() -> None:
    facts = _facts(reranker="qwen3-rerank")
    columns = _imperfect_columns()
    legs = _three_legs()
    verdict = judge(_clean_rows(), facts, ablation=columns, movement=legs)
    body = "\n".join(report_lines(_clean_rows(), facts, verdict, ablation=columns, movement=legs))
    section = body.split("## 名次位移", 1)[1]
    header = section.splitlines()[1]
    for column in ("用例", "跳过", "共有", "上移", "下移", "掉出", "新入", "金标平均Δ"):
        assert column in header
    # 分母单独成列：只有均值就没有「这个均值是几格上的」那句话（§8 的 cases 强制）
    for label in ("dense→fused", "sparse→fused", "fused→reranked"):
        assert any(line.startswith(f"{label} ") for line in section.splitlines()), label
    assert "恒等" not in section


def test_the_identity_reranker_disclaims_the_movement_leg_too() -> None:
    """位移表末列那一行在恒等档下要自带限定语，否则「全零」会被读成「重排没改变次序」。"""
    facts = _facts()
    columns = _imperfect_columns()
    legs = _three_legs(
        common=2,
        promoted=0,
        demoted=0,
        unmoved=2,
        dropped=0,
        entered=0,
        total_abs_delta=0,
        gold_common=1,
        gold_demoted=0,
        gold_unmoved=1,
        gold_net_delta=0,
    )
    verdict = judge(_clean_rows(), facts, ablation=columns, movement=legs)
    body = "\n".join(report_lines(_clean_rows(), facts, verdict, ablation=columns, movement=legs))
    section = body.split("## 名次位移", 1)[1]
    assert "算术必然" in section
    assert "fused→reranked" in section


# ---------------------------------------------------------------------------
# 入口层：--embedding-model（任务 2 的「单一注入缝」那一半）
# ---------------------------------------------------------------------------


def test_the_model_flag_parses_and_defaults_to_absent() -> None:
    """**缺省是「没给」而不是「给了生产那个名」**：后者会让报告头分不清「读了 Settings 默认」
    与「有人显式钉了一枚」，而这两件事在 A/B 里是两个不同的实验。
    """
    assert probe._parse_args([probe.CONFIRM_FLAG]).embedding_model is None
    args = probe._parse_args([probe.CONFIRM_FLAG, "--embedding-model", "text-embedding-v4"])
    assert args.embedding_model == "text-embedding-v4"


def test_a_blank_model_name_is_refused_before_making_a_scratch_dir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--embedding-model ""` 不是「用默认」——它与省掉旗标是两个意思（同 `--candidate-width 0`）。

    静默退回生产模型就是「一次动两个变量」：旗标说了 v4 而世界写的是 qwen3.7，
    而那张 A/B 表读起来仍是两枚模型的差。
    """
    made: list[str] = []

    def _mkdtemp(*_a: Any, **_k: Any) -> Path:
        made.append("dir")
        return Path("/tmp/scratch-must-not-be-made")

    monkeypatch.setattr(probe.tempfile, "mkdtemp", _mkdtemp)
    args = probe._parse_args([probe.CONFIRM_FLAG, "--embedding-model", "  "])
    assert args.embedding_model == "  "
    with pytest.raises(ProbePrerequisiteError, match="不能为空"):
        probe.prepare(args)
    assert made == []


def test_a_model_name_with_inner_whitespace_is_refused_before_making_a_scratch_dir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """名字中间的空格在 `EmbeddingSpec` 那一边是抛，但那发生在**烧完一次 embedding 之后**；
    前置层先拦是退 2 而不是退 1（`kb-upstream-probe` 第 2 条：旗标敲错不该走到上游）。
    """
    monkeypatch.setattr(probe.tempfile, "mkdtemp", lambda *_a, **_k: "/tmp/must-not-be-made")
    args = probe._parse_args([probe.CONFIRM_FLAG, "--embedding-model", "text-embedding v4"])
    with pytest.raises(ProbePrerequisiteError, match="含空白"):
        probe.prepare(args)


class _EmptyCollection:
    """空集合的替身：`collection_is_occupied` 只看 `has_collection`。"""

    def __init__(self) -> None:
        self.closed = False

    def has_collection(self, *, collection_name: str) -> bool:
        assert collection_name
        return False

    def close(self) -> None:
        self.closed = True


def test_the_model_flag_reaches_settings_once_and_survives_the_lite_rebuild(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """**缝只有一处**：值进 `Settings` 的那一份 overrides，其余三个消费点自己跟着动。

    两件事各挡一种错法：
    - 写 `settings.embedding_model = ...`（就地改配置真值源）→ 报告头、写侧 spec、读侧语义空间
      钉**只会跟着其中的**读设置的那几个，剩下那个继续用默认模型，症状是「每条用例 recall 恒 0」
      而红话指向检索链（格 1 §3 那句同族）。本断言用 AST 拦住这种写法。
    - Lite 那一路会**再构造一次** Settings（把 `milvus_lite_path` 指进临时目录）。漏带 overrides
      的第二次构造会静默换回生产模型，而那一份才是真正拿去写向量的。所以断言是
      「每一次 build 都带着它」而不是「第一次带着」。

    替身世界不读宿主凭据（`evaluation-08` 那条）：显式注入假 key 并摘掉 `MILVUS_URI`，
    否则这一发在根目录带 `.env` 的机器上与在隔离工作树上会是两个方向。
    """
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-test-injected")
    monkeypatch.delenv("MILVUS_URI", raising=False)
    seen: list[dict[str, Any]] = []
    real = probe.build_context

    def _spy(**overrides: Any) -> Any:
        seen.append(dict(overrides))
        return real(**overrides)

    scratch = tmp_path / "scratch"
    scratch.mkdir()
    client = _EmptyCollection()
    monkeypatch.setattr(probe, "build_context", _spy)
    monkeypatch.setattr(probe.tempfile, "mkdtemp", lambda *_a, **_k: str(scratch))
    monkeypatch.setattr(probe.vc, "open_client", lambda _settings: client)

    settings, _root, _client = probe.prepare(
        probe._Args(
            run=True, collection=None, keep_scratch=False, embedding_model="text-embedding-v4"
        )
    )
    probe._close(_client)
    assert len(seen) == 2, "Lite 那一路应当重建一次上下文"
    assert [call.get("embedding_model") for call in seen] == [
        "text-embedding-v4",
        "text-embedding-v4",
    ]
    assert settings.embedding_model == "text-embedding-v4"


def test_the_injected_model_reaches_the_write_spec_and_the_read_pin_together() -> None:
    """**对照锚（现在就绿）**：三枚消费点都从同一份 Settings 派生，所以旗标不需要新管道。

    这一发不是 RED 而是那条设计的存在证明——「一个旗标三处生效」这句话只有把三处一起读回来
    才分得出它成不成立：写侧 `EmbeddingSpec.model` 决定灌进集合的是哪个向量空间，
    读侧 `RetrievalConfig.embedding_model` 是那一句「语义空间钉选」（不匹配就整轮退 2）。
    缝要是只做了一半，症状是每条用例 recall 恒 0，而不是任何一处报错。
    """
    settings = probe.build_context(embedding_model="text-embedding-v4")
    assert settings.embedding_model == "text-embedding-v4"
    assert embedding_spec_from_settings(settings).model == "text-embedding-v4"
    assert probe.probe_config(settings, None).embedding_model == "text-embedding-v4"


def test_the_model_flag_is_never_assigned_into_an_existing_settings() -> None:
    """结构闸：探针里**不许出现** `settings.<字段> = ...`。

    `Settings` 是配置真值源，就地改它的字段就等于开第二套口径（规矩 23 同族：跨字段矛盾要在
    构造期拦，别让它活到跑完一半才失败）。旗标只能进 `build_context` 的那一份 overrides。
    按 AST 数而不按文本搜：docstring 里就在讲这件事，文本搜会把解释数成违规。
    """
    tree = ast.parse(Path(probe.__file__).read_text(encoding="utf-8"))
    offenders = [
        f"{node.lineno}"
        for node in ast.walk(tree)
        if isinstance(node, (ast.Assign, ast.AugAssign))
        for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        if isinstance(target, ast.Attribute)
        and isinstance(target.value, ast.Name)
        and target.value.id == "settings"
    ]
    assert offenders == [], f"探针在就地改 Settings：{offenders}"


def test_main_passes_the_embedding_model_into_prepare(monkeypatch: pytest.MonkeyPatch) -> None:
    """接线一格只有这一发能证：漏传旗标不报错，表现是「加了 --embedding-model
    而表里仍是生产模型」。"""
    seen: list[Any] = []

    def _prepare(args: Any) -> tuple[Any, Path, Any]:
        seen.append(args)
        return probe.build_context(), Path("/tmp/x"), _EmptyCollection()

    monkeypatch.setattr(probe, "prepare", _prepare)
    monkeypatch.setattr(probe, "_drop_scratch", lambda _p: None)
    monkeypatch.setattr(probe, "_close", lambda _c: None)
    monkeypatch.setattr(probe, "run_probe", lambda _s, **_k: ((), judge(_clean_rows(), _facts())))
    assert probe.main([probe.CONFIRM_FLAG, "--embedding-model", "text-embedding-v4"]) == 0
    assert len(seen) == 1
    assert seen[0].embedding_model == "text-embedding-v4"


def test_the_movements_are_folded_from_the_same_columns_as_the_ablation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """接线：位移表与消融四列**必须同源同一批读数**，算两遍就有对不上的一天（模块第 1 条）。

    判据取「`run_probe` 交回的报告里那几条腿」而不是数函数调用：前者对
    `movement_readings(columns)` 的实现方式中立，后者会把换写法当成回归。
    取数与种世界全打桩——这一发要量的是**装配次序**，不是那 849 块语料。
    """

    class _Engine:
        def dispose(self) -> None:
            pass

    class _Session:
        def __init__(self, _engine: Any) -> None:
            pass

        def close(self) -> None:
            pass

    columns = {stage: [_mvrow("q1", ((1, 1), (2, 1)))] for stage in ABLATION_STAGES}
    rows = [_mvrow("q1", ((1, 1), (2, 1))), _partial(), _blind()]
    monkeypatch.setattr(probe, "open_scratch_engine", lambda _url: _Engine())
    monkeypatch.setattr(probe, "Session", _Session)
    monkeypatch.setattr(
        probe, "seed_world", lambda *_a, **_k: SimpleNamespace(world=_world(), notes=())
    )
    monkeypatch.setattr(probe, "build_embedder", lambda *_a, **_k: object())
    monkeypatch.setattr(probe, "build_policy_dataset", lambda _resolver: _dataset())
    monkeypatch.setattr(probe, "_read_all", lambda *_a, **_k: (rows, columns))

    report, _verdict = probe.run_probe(
        probe.build_context(),
        scratch_root=Path("/tmp/unused"),
        client=_EmptyCollection(),
        config=RetrievalConfig(candidate_width=6),
        ablate=True,
    )
    body = "\n".join(report)
    assert "## 名次位移" in body
    section = body.split("## 名次位移", 1)[1]
    labels = [
        line.split()[0]
        for line in section.splitlines()
        if "→" in line and not line.startswith(("（", "-", "`"))
    ]
    assert labels == ["dense→fused", "sparse→fused", "fused→reranked"]
