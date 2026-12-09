"""`RetrievalConfig` 的构造期校验与具名常量。

这一层不新增 Settings 字段，所以检索宽度这类参数住在这里；相应地，
「配错要在构造期炸」这条从 `core/config.py` 继承过来——一路走到检索调用才失败，
报错就没有「这是运维配错」这个形状（与 `chunk_max_tokens` / `chunk_min_tokens` 同族教训）。
矛盾对一律正反两个方向各测一次：只测超限测不出比较符写反。
"""

from __future__ import annotations

import dataclasses
import pathlib
import subprocess
import sys

import pytest

from kb.domain.model_profile import ModelProfile
from kb.services.retrieval import config as rc
from kb.services.retrieval.errors import RetrievalConfigError


class _OnlyExistingFields:
    """鸭子类型的配置来源：只给 `from_settings` 会读的那几个**已有**字段。

    不构造真 Settings，是为了钉住「检索配置层不依赖配置实现」——与 `chunking.from_settings`
    同一口径：本轮的检索层要能在没有 .env 的环境里建出来。
    """

    milvus_collection = "other_collection"
    embedding_model = "emb-x"
    embedding_dim = 512


def test_the_defaults_are_named_constants_not_inline_numbers() -> None:
    """默认值必须能从模块常量读到，否则「这个 50 是哪来的」只能靠猜。"""
    cfg = rc.RetrievalConfig()

    assert cfg.rrf_k == rc.RRF_K
    assert cfg.candidate_width == rc.CANDIDATE_WIDTH
    assert cfg.rerank_top_n == rc.DEFAULT_RERANK_TOP_N
    assert cfg.hnsw_ef_search == rc.HNSW_EF_SEARCH
    assert rc.CONSISTENCY_LEVEL == "Strong"


def test_rrf_k_is_the_value_pymilvus_and_the_existing_lite_test_use() -> None:
    """k=60 不是随手取的：pymilvus 的 `RRFRanker` 默认就是 60，
    `tests/test_vectorstore_lite.py` 的混合检索用例也显式传 60。换值等于换排序口径。
    """
    from pymilvus import RRFRanker

    assert RRFRanker().dict()["params"]["k"] == rc.RRF_K == 60


def test_rerank_top_n_shares_one_number_with_the_model_profile() -> None:
    """最终条数与档位的 `rerank_top_n` 同源：两处各写一个 5，改档位不会跟着走。"""
    from kb.domain.model_profile import DEFAULT_RERANK_TOP_N

    assert rc.DEFAULT_RERANK_TOP_N == DEFAULT_RERANK_TOP_N


def _profile(rerank_top_n: int) -> ModelProfile:
    return ModelProfile.create(
        profile_id="p-narrow",
        display_name="窄答案",
        llm_model="qwen3.7-plus",
        rerank_model="rerank-x",
        rerank_top_n=rerank_top_n,
    )


def test_applied_profile_narrows_the_final_count() -> None:
    """档位里的 `rerank_top_n` 只有经这条路才进得了检索。

    漏接不报错：某个库把最终条数调成 3、线上仍交 5 条，而引用数就是答案的厚度。
    """
    cfg = rc.RetrievalConfig(candidate_width=50, rerank_top_n=5)

    applied = cfg.applied_profile(_profile(rerank_top_n=3))

    assert applied.rerank_top_n == 3
    # 不可变性：原对象不动，档位之间不共享同一个配置实例
    assert cfg.rerank_top_n == 5


def test_applied_profile_still_rejects_a_width_below_the_final_count() -> None:
    """走 `replace` 而非手工构造的意义：`__post_init__` 重跑一遍。

    绕过构造期校验的话，「档位把最终条数顶到候选宽度之上」会一路走到 RPC 之后，
    表现是 top_n 永远拿不满而没人说明原因。正反两个方向都要测（只测超限挡不住比较符写反）。
    """
    cfg = rc.RetrievalConfig(candidate_width=4, rerank_top_n=3, hnsw_ef_search=8)

    with pytest.raises(RetrievalConfigError, match="candidate_width"):
        cfg.applied_profile(_profile(rerank_top_n=9))

    # 正向对照：同一个宽度装得下 4 条，那条必须过
    assert cfg.applied_profile(_profile(rerank_top_n=4)).rerank_top_n == 4


def test_applied_profile_leaves_the_algorithm_constants_alone() -> None:
    """融合数学不进档位。

    `rrf_k` / `candidate_width` / `hnsw_ef_search` 若随知识库变，P5 的离线评测（按一套常数跑）
    与线上结果就对不上了，而那种对不上看起来像模型退化。
    """
    cfg = rc.RetrievalConfig()

    applied = cfg.applied_profile(_profile(rerank_top_n=2))

    assert (applied.rrf_k, applied.candidate_width, applied.hnsw_ef_search) == (
        cfg.rrf_k,
        cfg.candidate_width,
        cfg.hnsw_ef_search,
    )
    assert applied.collection == cfg.collection
    assert applied.embedding_model == cfg.embedding_model


def test_the_config_is_frozen() -> None:
    cfg = rc.RetrievalConfig()

    with pytest.raises(dataclasses.FrozenInstanceError):
        cfg.candidate_width = 999  # type: ignore[misc]


def test_candidate_width_below_the_final_count_is_rejected() -> None:
    """候选比最终条数还窄：top_n 永远拿不满，而没有任何一处会说明原因。"""
    with pytest.raises(RetrievalConfigError, match="candidate_width") as caught:
        rc.RetrievalConfig(candidate_width=3, rerank_top_n=5)
    assert set(caught.value.detail) == {"candidate_width", "rerank_top_n"}


def test_candidate_width_equal_to_the_final_count_is_accepted() -> None:
    """反向用例：边界本身合法（只测超限测不出 `<` 与 `<=` 写反）。"""
    assert rc.RetrievalConfig(candidate_width=5, rerank_top_n=5).candidate_width == 5


def test_hnsw_ef_below_the_candidate_width_is_rejected() -> None:
    """ef 是 HNSW 的候选扫描宽度，小于 limit 时索引会提前收手，召回静默变少。"""
    with pytest.raises(RetrievalConfigError, match="hnsw_ef_search") as caught:
        rc.RetrievalConfig(candidate_width=50, hnsw_ef_search=8)
    assert {"candidate_width", "hnsw_ef_search"} <= set(caught.value.detail)


def test_hnsw_ef_above_the_candidate_width_is_accepted() -> None:
    assert rc.RetrievalConfig(candidate_width=50, hnsw_ef_search=64).hnsw_ef_search == 64


def test_rrf_k_rejects_zero_and_negative_because_the_formula_changes_meaning() -> None:
    """k=0 时 rank 1 的分值是 1.0——那不是「更激进」，是另一个算法，必须拒。"""
    with pytest.raises(RetrievalConfigError, match="rrf_k"):
        rc.RetrievalConfig(rrf_k=0)
    with pytest.raises(RetrievalConfigError, match="rrf_k"):
        rc.RetrievalConfig(rrf_k=-60)


def test_zero_widths_are_rejected_before_any_rpc() -> None:
    with pytest.raises(RetrievalConfigError, match="candidate_width"):
        rc.RetrievalConfig(candidate_width=0)
    with pytest.raises(RetrievalConfigError, match="rerank_top_n"):
        rc.RetrievalConfig(rerank_top_n=0)


def test_blank_collection_is_rejected_because_it_would_query_nothing() -> None:
    with pytest.raises(RetrievalConfigError, match="collection"):
        rc.RetrievalConfig(collection="   ")


def test_from_settings_maps_the_existing_fields_only() -> None:
    cfg = rc.RetrievalConfig.from_settings(_OnlyExistingFields())  # type: ignore[arg-type]

    assert cfg.collection == "other_collection"
    assert cfg.embedding_model == "emb-x"
    assert cfg.expected_vector_dim == 512
    # 召回宽度与 k 不来自 env：它们是算法口径，进 .env 等于让部署环境换排序
    assert cfg.candidate_width == rc.CANDIDATE_WIDTH
    assert cfg.rrf_k == rc.RRF_K


def test_the_package_does_not_pull_the_config_implementation_into_runtime() -> None:
    """子进程干净导入：`Settings` 只允许出现在 `TYPE_CHECKING` 分支。

    写成「删 sys.modules 再断言」会污染同会话的其它用例（真 Settings 被重新导入成
    第二个类对象），所以这里宁可付一次进程启动的成本。
    """
    code = "import sys; import kb.services.retrieval; print('kb.core.config' in sys.modules)"
    src_root = pathlib.Path(rc.__file__).parents[3]

    outcome = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
        env={"PYTHONPATH": str(src_root), "PATH": "/usr/bin:/bin"},
    )

    assert outcome.returncode == 0, outcome.stderr
    assert outcome.stdout.strip() == "False"
