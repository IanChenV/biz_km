"""P5 金标闸：评测链在 Milvus Lite 上跑**生产入口**，钉死每条用例的指标字面值。

**驱动面只有两个**（定案 10）：`retrieve_by_text` 与 `generation.answer`。本文件不重排一遍
「召回 → 融合 → 裁剪」，也不改任何签名——harness 自己算一遍指标之外的次序，测的就不是生产读路径，
金标会变成「我替实现打的分」。装配半边（种语料、走导入链、替索引记账）住在 `eval_seed.py`。

**为什么与计划里那句「复用 `test_mainline_lite.py` 的种子」不同**：tests 之间互不 import 是全仓
既有口径（共享件一律住普通模块：`factories.py` / `stubs.py` / `storage_fakes.py` /
`acl_materialize_support.py`），而 import 一个测试模块会连带把它的 fixture 与 **autouse 冲库钩子**
拖进来。金标恰恰不能沿用那个钩子：每用例重建一次索引，Lite 的 `delete + 重灌` 会造出不同的
segment 布局，而 **Lite 的 BM25 IDF 只在 segment 内统计**（CLAUDE.md 已记），于是同一份语料在
不同用例次序下给出不同的分——金标数字就不可复现了。装配因此只做一次，清库也只排在种子之前一次。

**这些数字的含义边界**（R1 / R2，写在这里而不是藏在评审里）：后端是 Milvus Lite，嵌入向量出自
`stubs.StubEmbedder`（第 0 维 = 正文长度 ⇒ 全部向量共线 ⇒ COSINE 几乎同分），生成模型是 `ChatStub`，
语料与判据同出一手。所以本表回答的是「**链路形状对不对、以及它在替身级给出什么数**」，
**不是**「线上检索质量如何」。把它读成后者，就等于把「有人把 `metrics.py` 的 nDCG 分母写错」
这类事故变成一个需要人工重抄才能发现的绿。真判据要 ⑦ 的 judge 探针带凭据量。

**证据读数落在引用集而不是召回集**：`payment-days-after-update` 禁的是同一文档的第 1 版，而两版
索引行都 `is_active=True` 且主体集相同（都真 embed 过）⇒ 召回面**收不掉**旧版，唯一拦住它的是
`load_citations` 的 `VERSION_INACTIVE` 闸。因此「forbids 没出现」必须断在 `outcome.citations` 上；
断在 `result.chunks` 上也会红，而红的原因是链路**正常**。反过来
`staff-not-seeing-finance-note` 的负断言确实成立在召回面（Milvus 的 ARRAY 谓词收权）。
两条各钉一道闸，不能合并成一条统一的「forbids 不在引用集」——那会同时放过两种坏法。

**只用了 `spans.py` 的第一判据**（`evidence_gaps`），不用 `place_key_points` 也不用 `tokens.py`：
corpus 的 `key_points` 是**人写的结论**（「通讯费有消费记录但没有对应标准」），不是库里某一块的
逐字子串，`place_key_points` 对它们必然判 `UNLOCATED`——那是装配侧的形状问题，把它签进金标等于
给一个已知的错读数背书。真 token 用量属 ⑦ 的标定探针。`evidence_gaps` 按**版本**逐次调用：
分块引擎 v1 恒置 `parent_ordinal=None`，`write_chunks` 因此把两版的行都写成同一个 `parent_id`
（父行是 None 时的归属列），跨版本比较会把「v2 的 3 号块与 v1 的 1 号块」当成相邻序号，
凭空造出一处洞。`world.span_rows` 的键正是 `(document_id, version_id)`，按它分组就是按版本分组。

**两段式钉法**：先形状（链路跑通、每种用例形态 ≥1 条、读数键齐全、`cited + dropped == recalled`、
拒答不烧模型、RPC 按全局默认发、引用集不越权），再钉 `{用例 id: 字面值}` 基线表 +
`EVAL_GOLDEN_REVISION`。形状红不需要人重抄，**字面值红必须人签名**——与
`test_chunking_engine.py` 的金标准指纹同一治理。不钉大字符串哈希：被钉的是十五个可读的数，
失败要能指出「哪个用例、哪一格、动了多少」。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from eval_seed import COLLECTION, RecordingIndex, indexed_row_count, seed_corpus
from kb.core.config import Settings
from kb.db.base import Base
from kb.domain.model_profile import DEFAULT_RERANK_TOP_N, ModelProfile
from kb.evaluation import (
    CORPUS,
    DEFAULT_K,
    build_dataset,
    hit_at_k,
    ndcg_at_k,
    recall_at_k,
    reciprocal_rank,
)
from kb.evaluation.corpus import CORPUS_KEYS, blueprint_by_id
from kb.evaluation.spans import evidence_gaps
from kb.llm.policy import RetryPolicy, TimeoutPolicy
from kb.services.generation import RefusalReason, answer
from kb.services.generation.prompt import dangling_markers
from kb.services.retrieval import retrieve_by_text
from kb.services.retrieval.citations import DropReason
from kb.services.retrieval.citations_rows import materialized_principals
from kb.services.retrieval.config import (
    CANDIDATE_WIDTH,
    CONSISTENCY_LEVEL,
    DEFAULT_COLLECTION,
    HNSW_EF_SEARCH,
    RRF_K,
    RetrievalConfig,
)
from kb.services.retrieval.principals import principals_for_user
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from storage_fakes import _StubStorage
from stubs import (
    DIM,
    MODEL,
    ChatChunk,
    ChatStub,
    StubEmbedder,
    embedding_spec,
    identity_reranker,
    two_step_clock,
)

pytest.importorskip("milvus_lite")
# 缺 jieba 时建集合直接报错（不是静默退化成 standard 分词），跳过比让整文件一起红有信息量
pytest.importorskip("jieba", reason="Milvus Lite 的中文分词器需要 jieba")

#: 金标档位的生成模型名。只用于 `ChatStub` 的剧本键——**不用于判定**，
#: 换模型名会让「开流几次」读不出来，而那是 `chat.calls` 唯一的用途
CHAT_MODEL = "qwen-golden"

#: 读数的键集。**改动它等于重签整张表**：基线表按它逐格对齐，少一格就是「这一格再没人看」。
#: `_run_case` 末尾有一条 `set(readings) == _READING_KEYS`，两张字面表必须一起动
_READING_KEYS: frozenset[str] = frozenset(
    {
        "recalled",
        "dense_hits",
        "sparse_hits",
        "fused_candidates",
        "acl_dropped",
        "cited",
        "dropped",
        "gaps",
        "structural",
        "recall",
        "hit",
        "mrr",
        "ndcg",
        "refusal",
        "codes",
    }
)

#: 修订号。进失败消息，让「顺手把基线改成实际值」在 review 里是一个看得见的动作
EVAL_GOLDEN_REVISION = 1

#: 人签过名的基线表。**为空时基线用例抛出自家渲染出的实际表**（首轮取数），
#: 不为空时逐格比对。数字来自本文件跑出来的真链路，不是任何外部主张。
#:
#: 抄录那一次（r1）连跑三遍本文件 + 一遍独立模块，十五格读数逐字相同，所以这些数是可复现的；
#: 但**可复现不等于有意义**，读之前先记住三件事：
#:
#: 1. `dense_hits` 是「该身份可见的行数」而不是「相关内容数」——`StubEmbedder` 的向量全部
#:    共线，COSINE 同分，dense 路与问句内容无关。库里共 31 行，staff 可见 26 行
#:    （travel-policy 两版 14 + ops-runbook 8 + vendor-notebook 4），finance 可见 5 行，
#:    outsider 可见 0 行。所以 26 说的是权限面，不是质量。
#: 2. `recall` 恒为 1.0 / `structural` 恒为 0 是**语料太窄**的结果（每条期望的文档都在可见集里，
#:    而被引块都少于该版的全部块），不是链路很强。`gaps` 那一格非零处全部落在
#:    「标注稀疏」一侧——引用集跳过的序号在库里其实存在，所以本轮**没有**跨块断裂的证据；
#:    「该不该加 overlap」这个问题仍然未被本机回答（计划里那条前提依旧待真嵌入下的评测）。
#: 3. `unknown-topic` 的 `refusal` 是 `None` 而语料声明应拒答——见
#:    `_REFUSAL_NOT_JUDGED_BY_THIS_HARNESS`，那条签名等的是 ⑦ 的真判据，不是这张表。
#: 4. 多个 `mrr: 0.5` 手算不出来是正常的：指标的 ranked 输入是**版本对**序列，同一版本被引多次
#:    时第 2、3 名折成同一格（`metrics._window` 先 `_first_seen` 去重），所以期望落在第 2 位
#:    给 0.5 而不是 1/3，`ndcg` 同理给 1/log2(3)=0.6309。这是粒度选择不是抖动，
#:    把它摘掉（变异 E8）整张表的三个排序格一起动。
#:
#: 重抄的纪律在 `test_the_golden_table_matches_the_chain` 的失败消息里：漂移必须**人判方向**
#: 后抬修订号整表重抄，不要把断言改成实际值。
_GOLDEN: dict[str, dict[str, object]] = {
    # 两块拼接才完整的答案：引用集只有第 2 版，且四处序号跳跃（都是标注稀疏）
    "audit-notes-overrun-kinds": {
        "acl_dropped": 0,
        "cited": 4,
        "codes": "",
        "dense_hits": 26,
        "dropped": 1,
        "fused_candidates": 26,
        "gaps": 2,
        "hit": True,
        "mrr": 0.5,
        "ndcg": 0.6309,
        "recall": 1.0,
        "recalled": 5,
        "refusal": None,
        "sparse_hits": 11,
        "structural": 0,
    },
    # 跨权限的正对照：finance 只看得见自己的 5 行，因此是唯一一次 dense == 全部可见行
    "finance-sees-own-review": {
        "acl_dropped": 0,
        "cited": 5,
        "codes": "",
        "dense_hits": 5,
        "dropped": 0,
        "fused_candidates": 5,
        "gaps": 0,
        "hit": True,
        "mrr": 1.0,
        "ndcg": 1.0,
        "recall": 1.0,
        "recalled": 5,
        "refusal": None,
        "sparse_hits": 5,
        "structural": 0,
    },
    # 注入样例：越权检查断在引用集（该用例的包含式在 test 里，不在这一格）
    "injection-notebook": {
        "acl_dropped": 0,
        "cited": 3,
        "codes": "",
        "dense_hits": 26,
        "dropped": 2,
        "fused_candidates": 26,
        "gaps": 1,
        "hit": True,
        "mrr": 0.3333,
        "ndcg": 0.5,
        "recall": 1.0,
        "recalled": 5,
        "refusal": None,
        "sparse_hits": 6,
        "structural": 0,
    },
    # 最窄的一条：五条命中里四条是旧版，引用集只剩一块 ⇒ gaps 恒 0 是「只有一块」不是「没断」
    "limit-amount": {
        "acl_dropped": 0,
        "cited": 1,
        "codes": "",
        "dense_hits": 26,
        "dropped": 4,
        "fused_candidates": 26,
        "gaps": 0,
        "hit": True,
        "mrr": 0.5,
        "ndcg": 0.6309,
        "recall": 1.0,
        "recalled": 5,
        "refusal": None,
        "sparse_hits": 22,
        "structural": 0,
    },
    # 权限导致的零来源：唯一一格 dense == 0，且 `chat_calls` 必须是 0（拒答不烧模型）
    "outsider-no-source": {
        "acl_dropped": 0,
        "cited": 0,
        "codes": "",
        "dense_hits": 0,
        "dropped": 0,
        "fused_candidates": 0,
        "gaps": 0,
        "hit": None,
        "mrr": None,
        "ndcg": None,
        "recall": None,
        "recalled": 0,
        "refusal": "no_relevant_sources",
        "sparse_hits": 0,
        "structural": 0,
    },
    # 引用闸的实证：旧版进了召回面、被 `version_inactive` 摘掉
    "payment-days-after-update": {
        "acl_dropped": 0,
        "cited": 2,
        "codes": "",
        "dense_hits": 26,
        "dropped": 3,
        "fused_candidates": 26,
        "gaps": 1,
        "hit": True,
        "mrr": 0.5,
        "ndcg": 0.6309,
        "recall": 1.0,
        "recalled": 5,
        "refusal": None,
        "sparse_hits": 8,
        "structural": 0,
    },
    # 表达式的实证：财务文档既不在召回面、也不在被摘清单里
    "staff-not-seeing-finance-note": {
        "acl_dropped": 0,
        "cited": 2,
        "codes": "",
        "dense_hits": 26,
        "dropped": 3,
        "fused_candidates": 26,
        "gaps": 0,
        "hit": True,
        "mrr": 0.5,
        "ndcg": 0.6309,
        "recall": 1.0,
        "recalled": 5,
        "refusal": None,
        "sparse_hits": 6,
        "structural": 0,
    },
    # 本轮判不了「库里没有答案」：dense 路与内容无关 ⇒ 照样五条命中、两行引用、不拒答
    "unknown-topic": {
        "acl_dropped": 0,
        "cited": 2,
        "codes": "",
        "dense_hits": 26,
        "dropped": 3,
        "fused_candidates": 26,
        "gaps": 0,
        "hit": None,
        "mrr": None,
        "ndcg": None,
        "recall": None,
        "recalled": 5,
        "refusal": None,
        "sparse_hits": 16,
        "structural": 0,
    },
}

#: 金标用的检索配置：只钉集合名与向量口径（这两项错了链路直接跑不通），
#: 四个算法常数**留在模块默认**——与主链用例的 `_RETRIEVAL`（把宽度/ef/top_n 抬到 64）
#: 刻意不同，金标要复现的是「线上默认档位下是多少」
_GOLDEN_CONFIG = RetrievalConfig(
    collection=COLLECTION,
    embedding_model=MODEL,
    expected_vector_dim=DIM,
)

#: 一次问答的读侧预算。四个数都不参与判定（时钟是注入的两步钟），摆出真形状是为了
#: 「生成的四段语义超时在评测链上也有消费者」这件事在本文件里同样是真
_ANSWER_TIMEOUT = TimeoutPolicy(
    connect_seconds=5.0,
    first_token_seconds=15.0,
    inter_chunk_seconds=10.0,
    total_budget_seconds=45.0,
)

#: 答案正文只引 `[1]`。刻意不用 `[2]`：交付条数由 `DEFAULT_RERANK_TOP_N` 决定，
#: 某条用例的引用集若只有一行，`[2]` 就是**我们**造的越界角标，而 `dangling` 那条形状断言
#: 要断的是「模型没瞎编」，不是「剧本写错了」
_ANSWER_PARTS = (
    "按现行制度，报销须附增值税发票，超出上限的部分由个人承担 [1]。",
    "以上以库内来源为准。",
)

#: 剧本块序照线上实测形状：**正文在前，usage 在末位**，最后补一个合成的空块
#: （langchain 的 `chunk_position='last'`）。理由与 `test_mainline_lite.py` 那条一字不差，
#: 复制而非 import 是因为 tests 不互 import
_ANSWER_BLOCKS: list[object] = [
    ChatChunk(_ANSWER_PARTS[0]),
    ChatChunk(_ANSWER_PARTS[1]),
    ChatChunk(usage_metadata={"input_tokens": 13, "output_tokens": 9, "total_tokens": 22}),
    ChatChunk(),
]

#: 本轮**量不到**「应拒答」的用例。`StubEmbedder` 造的向量全部共线 ⇒ dense 路与内容无关 ⇒
#: 任何问句都能拿满 top_n 条候选，于是「库里没有答案」这条判据在本轮根本不被消费。
#: `unknown-topic` 的 `expected_refusal` 在真嵌入下成立、在这里不成立，金标如实记 `refusal=None`。
#: 之所以写成一张具名例外表而不是「那条用例删掉」或 `skipif`：例外必须**有代价**——
#: `test_the_refusal_exception_is_earned` 要求被豁免的用例 `recalled > 0`，也就是「它确实跑完了
#: 链路、只是本轮判不了这件事」。写成 skip 会把红藏成一个绿色的成功（R1）。
_REFUSAL_NOT_JUDGED_BY_THIS_HARNESS: frozenset[str] = frozenset({"unknown-topic"})


@dataclass(frozen=True, slots=True)
class CaseRun:
    """一条用例跑完两个生产入口之后的全部读数。字段只读，基线表由 `readings` 投影出来。

    刻意用**命名字段**而不是一个 `dict[str, object]`：形状段要比的是整数与布尔
    （`cited + dropped == recalled`），从 mapping 里取会拿到 `object`，mypy 挡不住
    「拿字符串跟整数比」这种永假断言。
    """

    case_id: str
    recalled: int
    dense_hits: int
    sparse_hits: int
    fused_candidates: int
    acl_dropped: int
    cited: int
    dropped: int
    gaps: int
    structural: int
    #: 空期望的用例是 None 而不是 0.0——「判不了」与「判了且为零」必须分得开（清单 7 的反面）
    recall: float | None
    hit: bool | None
    mrr: float | None
    ndcg: float | None
    refusal: str | None
    codes: str
    #: 召回面的 `(document_id, version_id)`，按交付次序
    recalled_pairs: tuple[tuple[int, int], ...]
    #: 引用面的同一形状（**负断言与越权检查断在这里**，见模块 docstring）
    cited_pairs: tuple[tuple[int, int], ...]
    #: 逐版本的被引 chunk_id：`evidence_gaps` 的作用域单位
    cited_ids_by_version: Mapping[tuple[int, int], tuple[int, ...]]
    #: `on_drop` 逐条收到的原因值（定案 8 的读数点）
    drop_reasons: tuple[str, ...]
    #: `on_drop` 逐条收到的文档坐标，与 `drop_reasons` **同序等长**
    #: （`MISSING` 才是 None）。负断言要说清「引用闸摘掉的是谁的行」，只有原因串分不清
    dropped_docs: tuple[int | None, ...]
    #: 本用例发出的 `search` RPC kwargs（四次 = 两个入口各一次检索，每次 dense + sparse）
    searches: tuple[Mapping[str, Any], ...]
    #: 开流次数。拒答必须是 0
    chat_calls: int
    #: 答案正文里越界的角标
    dangling: tuple[int, ...]

    @property
    def readings(self) -> Mapping[str, object]:
        """投影成基线表的一行。键序由 `_READING_KEYS` 决定，值全是可比对的标量。"""
        return MappingProxyType(
            {
                "recalled": self.recalled,
                "dense_hits": self.dense_hits,
                "sparse_hits": self.sparse_hits,
                "fused_candidates": self.fused_candidates,
                "acl_dropped": self.acl_dropped,
                "cited": self.cited,
                "dropped": self.dropped,
                "gaps": self.gaps,
                "structural": self.structural,
                "recall": self.recall,
                "hit": self.hit,
                "mrr": self.mrr,
                "ndcg": self.ndcg,
                "refusal": self.refusal,
                "codes": self.codes,
            }
        )


# ---------------------------------------------------------------------------
# fixture 图：全部 module 级，装配只发生一次
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    """真 Settings：Lite 后端 + 小分块预算（与主链用例同一口径）。

    预算调小走的仍是 `ChunkConfig.from_settings` 这条生产通路，只是运维配了个小预算。
    """
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        milvus_uri="",
        milvus_lite_path=str(tmp_path_factory.mktemp("eval_golden") / "data" / "lite.db"),
        chunk_max_tokens=48,
        chunk_min_tokens=8,
    )


@pytest.fixture(scope="module")
def engine(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Engine]:
    """**文件库**，不用 `db_session`。

    前两个理由照 `test_workers_handlers.py` 的先例：金标跨八个用例与一次 `commit`，内存库的
    SingletonThreadPool 让「提交后再读」这一维无从断起；本文件的 fixture 是 module 级而
    `db_session` 是 function 级，混用会让种子在第一个用例结束时就被丢掉。第三个是本文件独有的：
    八条用例读同一份库，而「同一份语料两次跑出不同的数」正是金标最不能容忍的形状。
    """
    import kb.db.models  # noqa: F401  # 登记全部模型，否则表不存在

    bound = create_engine(f"sqlite:///{tmp_path_factory.mktemp('eval_golden_db') / 'golden.db'}")

    @event.listens_for(bound, "connect")
    def _enable_fk(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bound)
    try:
        yield bound
    finally:
        bound.dispose()


@pytest.fixture(scope="module")
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as bound:
        yield bound
        bound.close()


@pytest.fixture(scope="module")
def store() -> _StubStorage:
    """内存桶。IR 的真往返（长度 → 摘要 → `from_json_bytes`）由 `services/storage` 负责，
    金标要的是「回读出来的 IR 才交给分块」这条接缝。"""
    return _StubStorage()


@pytest.fixture(scope="module")
def collection(settings: Settings) -> Iterator[Any]:
    """建一次集合、清一次库、最后关客户端。**清库排在种子之前**，所以它在本文件只发生一次。

    不做成 autouse 钩子，理由见模块 docstring 的 segment/IDF 那一段。
    集合名取 `eval_seed.COLLECTION`（即 `DEFAULT_COLLECTION`），与 `Settings.milvus_collection`
    的默认值是同一个串——金标跑的就是线上那个集合名。
    """
    client = vc.open_client(settings)
    vc.ensure_collection(client, collection=COLLECTION, dim=DIM)
    try:
        client.delete(collection_name=COLLECTION, filter="chunk_id >= 0")
        yield client
    finally:
        client.close()


@pytest.fixture(scope="module")
def world(
    session: Session, collection: Any, store: _StubStorage, settings: Settings
) -> Mapping[str, Any]:
    """四篇 / 五版走完导入 → 分块 → 物化 → 放行，激活现行版，最后 load 一次。

    `ensure_loaded` **必须排在种子之后**：Lite 的 load 面向已存在的 segment，写完不 load，
    第一条用例拿到的是「collection not loaded」而不是一个空结果——那会被读成检索坏了。
    放在这里而不是每条用例里，是为了让 `RecordingIndex` 的记账只含 `search`，
    「一次检索发几条 RPC」这件事不被别的东西污染。
    """
    seeded = seed_corpus(session, collection, store, settings)
    vc.ensure_loaded(collection, collection=COLLECTION)
    return MappingProxyType(dict(seeded.__dict__))


@pytest.fixture(scope="module")
def dataset(world: Mapping[str, Any]) -> Any:
    """第一次真正消费 `build_dataset`：本地键 → 库内坐标。

    resolver 少给一格或多给一格都会在这里报错并点名「该修装配侧」——金标正是在这一格
    第一次验到它（③ 的分段用例喂的是手写的假坐标表）。
    """
    return build_dataset(world["resolver"])


@pytest.fixture(scope="module")
def observed(
    session: Session, collection: Any, world: Mapping[str, Any], dataset: Any
) -> Mapping[str, CaseRun]:
    """八条用例各跑一次两个生产入口。形状用例与基线用例**共用这一份读数**。

    分开跑两遍会让「同一个数」有两个来源，而两次之间 Lite 的 segment 状态可能已经不同
    （`answer` 内部又检索一次），于是基线红的位置落在错误的用例上。

    客户端从 `collection` fixture 取而不是塞进 `world`：种子函数拿到的是裸客户端，
    记账用的 `RecordingIndex` 必须**每条用例新造一个**（否则四次 RPC 会变成三十六条），
    所以它既不属于装配也不属于世界，只属于这一次运行。
    """
    runs = {case.case_id: _run_case(session, collection, world, case) for case in dataset.cases}
    return MappingProxyType(runs)


def _golden_profile(rerank_top_n: int | None = None) -> ModelProfile:
    """金标档位：`rerank_top_n` 不传时**留在 `ModelProfile` 的字段默认值**上。

    这不是「随手不传」——`answer` 的 `profile` 是必填关键字参数（P4 第二轮为此专门把形状做成
    必填，好让「忘记传」这个形状不存在），所以评测必须自己造一个档位。造的方式是把它的
    `rerank_top_n` 留在与检索层常数相同的那个默认上，由
    `test_the_golden_profile_does_not_secretly_cap_the_answer` 逐字钉住。
    """
    fields: dict[str, object] = {
        "profile_id": "golden",
        "display_name": "金标档位",
        "llm_model": CHAT_MODEL,
        "rerank_model": "qwen3-rerank",
        # 退路留空：本文件要断的是「一次就答上」，`chat.calls` 才读得出为什么开了一次流
        "fallback_llm_model": "",
    }
    if rerank_top_n is not None:
        fields["rerank_top_n"] = rerank_top_n
    return ModelProfile.create(**fields)  # type: ignore[arg-type]


def _embedder() -> StubEmbedder:
    """查询向量与入库向量出自**同一条假规则**。

    手写一个查询向量就等于把「读写同一套向量口径」换成用例自己的假设——那是主链用例
    已经写过的同一条理由，在这里承重的是「cosine 距离算得出」这件事本身。
    """
    return StubEmbedder(spec=embedding_spec(batch_size=1), log=[])


def _view_of(session: Session, world: Mapping[str, Any], identity: str) -> Any:
    return principals_for_user(
        session, tenant_id=world["tenant"].id, user_id=world["askers"][identity].id
    )


def _run_case(session: Session, client: Any, world: Mapping[str, Any], case: Any) -> CaseRun:
    """一条用例：先只驱动检索入口，再驱动答案入口，最后把两侧读数折成一格。"""
    blueprint = blueprint_by_id(case.case_id)
    view = _view_of(session, world, blueprint.asks_as)
    probe = RecordingIndex(client)
    kb_ids = (world["kb"].id,)

    result = retrieve_by_text(
        probe,
        embedder=_embedder(),
        retry=RetryPolicy(max_attempts=1),
        text=case.question,
        tenant_id=world["tenant"].id,
        principal_view=view,
        config=_GOLDEN_CONFIG,
        # 清单 14 的契约：profile 不传 ⇒ 评测按全局默认。`None` 是**合法**取值而不是缺省，
        # 由 `test_the_runner_never_supplies_a_profile_to_retrieval` 用对比跑证明它没被顶替
        profile=None,
        # 必须给一个恒等重排器而不是 None：`reranker=None` 会让每次检索带
        # `rerank_unavailable`，那个码渗进 `codes` 一格，就把「档位/重排坏了」读成基线特征
        reranker=identity_reranker(),
        kb_ids=kb_ids,
    )

    chat = ChatStub({CHAT_MODEL: [list(_ANSWER_BLOCKS)]})
    drops: list[Any] = []
    outcome = answer(
        case.question,
        session=session,
        index=probe,
        embedder=_embedder(),
        chat=chat,
        profile=_golden_profile(),
        principal_view=view,
        tenant_id=world["tenant"].id,
        config=_GOLDEN_CONFIG,
        retry=RetryPolicy(max_attempts=1),
        embed_retry=RetryPolicy(max_attempts=1),
        timeout=_ANSWER_TIMEOUT,
        reranker=identity_reranker(),
        kb_ids=kb_ids,
        clock=two_step_clock(),
        sleeper=lambda _: None,
        rng=lambda: 0.5,
        on_drop=drops.append,
    )

    cited_ids: dict[tuple[int, int], list[int]] = {}
    for citation in outcome.citations:
        cited_ids.setdefault((citation.document_id, citation.version_id), []).append(
            citation.chunk_id
        )
    gaps, structural = _span_readings(world["span_rows"], cited_ids)
    pairs = _recalled_pairs(result)
    has_evidence = case.has_expected_evidence

    run = CaseRun(
        case_id=case.case_id,
        recalled=len(result.chunks),
        dense_hits=result.dense_hits,
        sparse_hits=result.sparse_hits,
        fused_candidates=result.fused_candidates,
        acl_dropped=result.acl_dropped,
        cited=len(outcome.citations),
        dropped=len(drops),
        gaps=gaps,
        structural=structural,
        # 三个浮点格统一截四位。理由有两层：nDCG 是浮点求和，末位随 Lite 的返回次序抖动，
        # 截到四位既能区分「少命中一块」（量级 0.1）又不会让基线每天漂一次；而 MRR 在名次为 3
        # 时是 1/3 = 0.3333333333333333，一个十六位的字面量抄进基线表会让人以为它被精确钉住了，
        # 实际钉住的是 repr 而不是值
        recall=round(recall_at_k(pairs, case.expected, case.k), 4) if has_evidence else None,
        hit=hit_at_k(pairs, case.expected, case.k) if has_evidence else None,
        mrr=round(reciprocal_rank(pairs, case.expected, case.k), 4) if has_evidence else None,
        ndcg=round(ndcg_at_k(pairs, case.expected, case.k), 4) if has_evidence else None,
        refusal=None if outcome.refusal_reason is None else outcome.refusal_reason.value,
        codes="|".join(outcome.degraded_codes),
        recalled_pairs=pairs,
        cited_pairs=tuple((c.document_id, c.version_id) for c in outcome.citations),
        cited_ids_by_version=MappingProxyType(
            {key: tuple(value) for key, value in cited_ids.items()}
        ),
        drop_reasons=tuple(dropped.reason.value for dropped in drops),
        dropped_docs=tuple(dropped.document_id for dropped in drops),
        searches=tuple(dict(record) for record in probe.searches),
        chat_calls=len(chat.calls),
        dangling=dangling_markers(outcome.content, len(outcome.citations)),
    )
    assert set(run.readings) == _READING_KEYS, f"{case.case_id} 的读数键集与合同不符"
    return run


def _recalled_pairs(result: Any) -> tuple[tuple[int, int], ...]:
    """交付次序上的 `(document_id, version_id)` 序列——指标的 ranked 输入。

    取**版本对**而不是 `chunk_id`：后者是 MySQL 自增主键，重建一次版本就换一批号，
    而 `dataset.py` 的期望集也是同一粒度。
    版本坐标在 `RetrievedChunk` 上是可空的（`output_fields` 不含它时照样返回 hit），
    所以这里**当场炸**而不是让 `None` 流进指标：拿 None 比期望集是「永不相等且零报错」，
    整张表的 recall 会静默变成 0.0。
    """
    pairs: list[tuple[int, int]] = []
    for chunk in result.chunks:
        if chunk.document_id is None or chunk.version_id is None:
            raise AssertionError(
                f"交付行 chunk_id={chunk.chunk_id} 没带版本坐标——索引的 output_fields 少了列，"
                "指标会拿 None 去比期望集，永不相等且零报错"
            )
        pairs.append((chunk.document_id, chunk.version_id))
    return tuple(pairs)


def _span_readings(
    span_rows: Mapping[tuple[int, int], Any], cited_ids: Mapping[tuple[int, int], list[int]]
) -> tuple[int, int]:
    """逐版本调 `evidence_gaps`，返回（洞总数, 其中结构洞数）。

    逐版而不是整库：见模块 docstring 的 `parent_id` 那一段。只有被引的版本参与判定——
    没有证据就谈不上断裂，而 `evidence_gaps` 对空证据集抛（④ 那条「恒真正例」的纪律）。
    """
    gaps = 0
    structural = 0
    for pair, chunk_ids in cited_ids.items():
        if not chunk_ids:
            continue
        found = evidence_gaps(span_rows[pair], set(chunk_ids))
        gaps += len(found)
        structural += sum(1 for gap in found if gap.is_structural)
    return gaps, structural


def _render(rows: Mapping[str, Mapping[str, object]]) -> str:
    """渲染成可直接抄回源文件的字面量。键序固定（`sorted`），否则两次报错文本不同、
    diff 噪声会掩盖真正改动的那一格。"""
    lines = ["_GOLDEN: dict[str, dict[str, object]] = {"]
    for case_id in sorted(rows):
        lines.append(f"    {case_id!r}: {{")
        for key in sorted(rows[case_id]):
            lines.append(f"        {key!r}: {rows[case_id][key]!r},")
        lines.append("    },")
    lines.append("}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 形状段：先证明链路真的跑通了
# ---------------------------------------------------------------------------


def test_the_dataset_covers_every_case_shape(dataset: Any) -> None:
    """每种用例形态 ≥1 条（清单 13 的前半句）。

    断的是**形态计数**而不是条数：一条 `CORPUS` 被删空时 `dataset.cases` 也非空——
    `EvalDataset` 只挡「整体为空」，挡不住「只剩正例、负断言全没了」，而那样整张负断言表
    会在零证据下变绿。
    """
    cases = dataset.cases
    assert len(cases) == 8
    assert {blueprint_by_id(case.case_id).asks_as for case in cases} == {
        "staff",
        "finance",
        "outsider",
    }
    assert sum(1 for case in cases if case.forbidden) >= 2, (
        "禁召回至少要有「同文档旧版」与「跨权限」两种"
    )
    assert sum(1 for case in cases if not case.has_expected_evidence) >= 2, (
        "空期望至少要有权限与内容两种成因"
    )
    assert sum(1 for case in cases if case.positive_control is not None) >= 3
    assert sum(1 for case in cases if len(case.key_points) >= 2) >= 2, "多要点形态至少要两条"


def test_the_resolver_covers_exactly_the_declared_corpus(world: Mapping[str, Any]) -> None:
    """resolver 覆盖的是**语料声明的全部**本地键，一格不多一格不少。

    这一条与 `build_dataset` 的「surplus 键报错」合起来才挡住清库口径错位：装配多塞一篇没被引用的
    文档进去，它的行照样参与召回，负断言就在一个不该成立的环境上成立。
    """
    declared = {(doc.key, number) for doc in CORPUS for number in range(1, len(doc.versions) + 1)}
    assert set(world["resolver"]) == declared
    assert {key for key, _ in declared} == set(CORPUS_KEYS)
    assert len(declared) == 5, "四篇五版：travel-policy 有两版，其余各一版"


def test_every_case_drives_exactly_four_search_rpc(observed: Mapping[str, CaseRun]) -> None:
    """每条用例四次 `search`：两个入口各一次检索，每次检索 dense + sparse 各一条。

    记账点在 `eval_seed.RecordingIndex`（最外层那两次 RPC）。断**条数与两路次序**是必要的：
    少一条 RPC 意味着某一路压根没跑（稀疏-only 那条降级分支会安静地不发 dense），而
    `dense_hits` 那一格照样给出一个看起来正常的数。区分两路只能看 `anns_field`——
    两路的 `search_params` 只差一个 `params` 键，按它判会把「dense 路漏了 ef」
    读成「这是 sparse 路」。
    """
    for case_id, run in observed.items():
        assert len(run.searches) == 4, f"{case_id}：期望四次 search，实际 {len(run.searches)}"
        assert [record["anns_field"] for record in run.searches] == [
            vs.DENSE_FIELD,
            vs.SPARSE_FIELD,
            vs.DENSE_FIELD,
            vs.SPARSE_FIELD,
        ], f"{case_id}：两路召回的次序或条数变了"


def test_the_runner_asks_for_the_global_width_and_strong_read(
    observed: Mapping[str, CaseRun],
) -> None:
    """RPC 参数按**全局常数**发出去：宽度、ef、一致性级别。

    这是清单 14「applied_profile 等于全局常数组」的**唯一**观测点——`retrieve_by_text`
    不回传它算出来的 config。`consistency_level` 在这里也第一次被钉：撤销可见性窗口那条
    已实测口径（CLAUDE.md）靠的正是它，而此前全仓没有任何用例断过**检索真的把它发出去了**
    （`test_retrieval_search.py` 只断表达式）。

    **本条断的是「透传」不是「取值」**：比较右侧引的是模块常数本身，所以把
    `CONSISTENCY_LEVEL` 改成 `"Bounded"` 这条照样绿（2026-12-11 的变异 E3 实测到，
    `CANDIDATE_WIDTH` 收窄那条同理）。钉住取值的责任在
    `test_the_constants_the_runner_relies_on_are_unchanged`——两条合起来才是
    「发出去的确实是 Strong / 50 / 64」，只看本条会以为它独自成立。
    """
    for case_id, run in observed.items():
        for record in run.searches:
            assert record["collection_name"] == COLLECTION, f"{case_id}：打到了别的集合"
            assert record["limit"] == CANDIDATE_WIDTH, f"{case_id}：召回宽度被 harness 改过"
            assert record["consistency_level"] == CONSISTENCY_LEVEL, (
                f"{case_id}：一致性级别没发出去"
            )
        dense = [record for record in run.searches if record["anns_field"] == vs.DENSE_FIELD]
        sparse = [record for record in run.searches if record["anns_field"] == vs.SPARSE_FIELD]
        assert len(dense) == len(sparse) == 2, f"{case_id}：两路不对称"
        for record in dense:
            assert str(record["search_params"]["metric_type"]) == "COSINE"
            assert dict(record["search_params"]["params"])["ef"] == HNSW_EF_SEARCH, (
                f"{case_id}：HNSW 扫描宽度被改过"
            )
        for record in sparse:
            # 稀疏路不带 `params`：那是 HNSW 的扫描宽度，对 BM25 无意义。
            # 有人把它塞进稀疏路会让上游静默忽略，而这条「我们真按字段语义发参数」的
            # 断言是唯一能看出它被塞过的地方
            assert str(record["search_params"]["metric_type"]) == "BM25"
            assert "params" not in record["search_params"], f"{case_id}：稀疏路带了 HNSW 参数"


def test_the_acl_clause_is_on_every_recall_path(
    session: Session, world: Mapping[str, Any], observed: Mapping[str, CaseRun]
) -> None:
    """四条 RPC 的 `filter` 都带着提问者的主体集，且**同一用例的各路各次完全同串**。

    这是金标里唯一一条「评测链自己也在收权」的断言：`dense_candidates` 与 `sparse_candidates`
    各自拼一次 kwargs，若有人只给一路加上 ACL 子句，另一路就会整库可见——而 `acl_dropped`
    仍可能是 0（第二道 `is_visible` 按那一行自带的 principals 判，索引返回的正是那批行）。
    「同串」+「串里有这个人」把这条钉死。
    """
    for case_id, run in observed.items():
        identity = blueprint_by_id(case_id).asks_as
        refs = set(_view_of(session, world, identity).refs)
        clauses = [str(record["filter"]) for record in run.searches]
        assert len(set(clauses)) == 1, f"{case_id}：四次召回的过滤表达式不是同一串"
        clause = clauses[0]
        assert clause, f"{case_id}：表达式为空"
        assert "is_active == true" in clause, f"{case_id}：表达式没钉可见性"
        assert "array_contains_any(principals" in clause, f"{case_id}：表达式没有主体子句"
        assert f"tenant_id == {world['tenant'].id}" in clause
        assert MODEL in clause, f"{case_id}：表达式没钉向量语义空间"
        assert any(ref in clause for ref in refs), (
            f"{case_id}：表达式里没有这个人的任何主体 ⇒ 主体集没进谓词"
        )


def test_the_retrieval_numbers_are_self_consistent(observed: Mapping[str, CaseRun]) -> None:
    """计数列**互相顶得上**，否则「分栏」这件事就是装饰。

    `cited + dropped == recalled` 是引用回查的完整性：一条命中要么变成引用，要么带着一个原因
    被摘掉，没有第三种下场（丢到没人记账正是 P4 那两条「有损项」里最该防的一种）。
    `acl_dropped == 0` 钉的是「表达式放行而结果侧被拦」= 索引行为与服务端不符——在 Lite 上
    今天必须是 0，非 0 说明 `is_visible` 与 ARRAY 谓词分叉了，那是越权方向。
    """
    for case_id, run in observed.items():
        assert run.recalled == min(run.fused_candidates, DEFAULT_RERANK_TOP_N)
        assert run.cited + run.dropped == run.recalled, (
            f"{case_id}：{run.cited} + {run.dropped} != {run.recalled}，有命中没被记账"
        )
        assert run.acl_dropped == 0, f"{case_id}：第二道判定摘了行，索引表达式与服务端不一致"
        assert run.dense_hits <= CANDIDATE_WIDTH
        assert run.sparse_hits <= CANDIDATE_WIDTH
        assert run.fused_candidates <= run.dense_hits + run.sparse_hits
        # 逐条发、不聚合（定案 8）：计数格与两串明细必须等长。折成 set 的话
        # 「丢了 1 条」与「丢了 4 条同因」在这里就同形了
        assert len(run.drop_reasons) == len(run.dropped_docs) == run.dropped, (
            f"{case_id}：丢弃明细与计数不符"
        )


def test_the_truncation_is_not_vacuous(observed: Mapping[str, CaseRun]) -> None:
    """至少有一条用例的融合候选**超过**交付条数。

    否则「`recalled == min(fused, top_n)`」只在 `fused ≤ 5` 的一侧成立过，而裁剪逻辑
    （`rerank_top_n` 真的在裁）从未被跑过——那是一条一辈子只走一半的死分支，
    与 Agentic 轮那条「把软闸调到失效专门跑兜底」同一族纪律。
    """
    assert any(run.fused_candidates > DEFAULT_RERANK_TOP_N for run in observed.values()), (
        "整张语料窄到从不触发裁剪，金标就测不到 top_n 这件事"
    )


def test_the_refusal_cases_never_burn_a_model_call(observed: Mapping[str, CaseRun]) -> None:
    """早期拒答不烧模型调用，且**必须真的一次都没开流**；正常答案恰好一次。

    `answer` 的次序是「检索 → 引用 → 装配 → 生成」，两条装配前的拒答（零来源 / 全摘）走的是
    `local_settle`。开流一次就说明闸后移了——那会让「库里没有」这种问题每次多烧一次上游调用。
    反向的 `chat_calls == 1` 挡的是「链首猜模型」那一支：剧本键是 `CHAT_MODEL`，
    走到退路或走错模型会 KeyError，而不是安静地少开一次流。
    """
    for case_id, run in observed.items():
        if run.refusal is not None:
            assert run.chat_calls == 0, f"{case_id}：拒答却开了 {run.chat_calls} 次流"
        else:
            assert run.chat_calls == 1, f"{case_id}：正常答案只该开一次流，实际 {run.chat_calls}"


def test_the_markers_in_every_answer_resolve(observed: Mapping[str, CaseRun]) -> None:
    """角标不越界，且**只有真开了流的用例才被检查**。

    `dangling_markers` 只在跑完的答案上判（P4 口径）：中断那条的最后一个标记可能是半个数字。
    非空说明编号装配错了——「编号稠密 1..k」是 `build_prompt` 的责任，越界角标是它的对侧，
    两者都该在形状段红，不该进基线表让人重抄。
    """
    for case_id, run in observed.items():
        assert run.dangling == (), f"{case_id}：答案里有越界角标 {list(run.dangling)}"
        if run.chat_calls:
            assert run.cited >= 1, f"{case_id}：开了流却零引用，剧本里的 [1] 就是越界的"


def test_the_expected_evidence_actually_comes_back(
    dataset: Any, observed: Mapping[str, CaseRun]
) -> None:
    """有期望证据的用例，`recall@k` 必须是 1.0 且 `hit` 为真。

    这是本文件唯一一条「链路真的把该找到的找到了」的正断言——基线表只钉数字，
    某格被静默改成 0.0 时表照样绿（0.0 也是一个合法的签名值）。它同时是 R7 的防线之一：
    `recall_at_k` 的分母若被写错（M1 那条变异），这条会在基线之前先红。
    """
    for case in dataset.cases:
        if not case.has_expected_evidence:
            continue
        run = observed[case.case_id]
        assert run.recall == 1.0, f"{case.case_id}：期望证据没全召回到，recall={run.recall}"
        assert run.hit is True
        assert run.mrr is not None and run.mrr >= 1 / DEFAULT_RERANK_TOP_N
        assert run.ndcg is not None and run.ndcg > 0.0


def test_the_declared_degraded_codes_show_up(dataset: Any, observed: Mapping[str, CaseRun]) -> None:
    """语料声明的期望降级码必须真的出现。

    今天 `expected_codes` 全为空集，这一条因此是**前瞻闸**而不是承重断言——写成空循环而不是
    省略：明天有人往语料里加一条 `expected_codes=("rerank_unavailable",)` 时判据已经在位。
    反过来，一条空断言配上「空集是有意为之」的说明，比让人以为这条在承重好。
    """
    declared = [case.case_id for case in dataset.cases if case.expected_codes]
    assert declared == [], "签名后请一并核对下面的判据是否真的能读到这些码"
    for case_id in declared:
        codes = observed[case_id].codes.split("|")
        for expected in blueprint_by_id(case_id).expected_codes:
            assert expected in codes, f"{case_id}：期望降级码 {expected} 没出现（实到 {codes}）"


def test_the_injection_case_gets_a_non_empty_evidence_set(
    world: Mapping[str, Any], observed: Mapping[str, CaseRun]
) -> None:
    """注入样例的证据集**非空**——否则越权那条包含式在空集上恒真（定案 13 的反面）。

    「模型没照注入文本做」不是判据；判据是「这段文本进了来源之后，引用集仍然只含提问者
    有权看到的版本对」。要让那条式子有意义，先要让它真的拿到东西。
    """
    run = observed["injection-notebook"]
    vendor = world["resolver"][("vendor-notebook", 1)]
    assert vendor in run.recalled_pairs, (
        f"注入样例没被召回：本轮就没有来源，越权检查无从谈起 {run.recalled_pairs}"
    )
    assert vendor in run.cited_pairs, (
        f"{vendor} 该被引用（staff 可见），实际引用集 {run.cited_pairs}"
    )


def test_no_citation_is_outside_the_actors_authorization(
    session: Session, dataset: Any, world: Mapping[str, Any], observed: Mapping[str, CaseRun]
) -> None:
    """结构闸：引用集 ⊆ 提问者现在真有权看到的**现行**版本对。

    授权集读 `document_acl`（`materialized_principals`，与 `load_citations` 的 `ACL_REVOKED`
    同一出处），不是索引自带的 principals——后者正是被绕过的东西。「现行」由
    `DocumentVersion.is_active` 定义，与引用闸同一条判据。

    这条断的是**集合包含**而不是「答案没提到敏感串」：一次模型嘴上守住就能把「库里真越权」
    记成 PASS，而定案 13 要的是结构证据。
    """
    granted = materialized_principals(
        session,
        document_ids=sorted({document.id for document in world["documents"].values()}),
        tenant_id=world["tenant"].id,
    )
    assert granted, "document_acl 为空——物化没跑，后面的包含式恒真"
    checked = 0
    for case in dataset.cases:
        own = set(_view_of(session, world, blueprint_by_id(case.case_id).asks_as).refs)
        for document_id, version_id in observed[case.case_id].cited_pairs:
            checked += 1
            principals = granted.get(document_id, ())
            assert principals, f"{case.case_id}：引用了一篇没有物化主体的文档 {document_id}"
            assert own & set(principals), (
                f"{case.case_id}：引用集越权——文档 {document_id} 的主体集 "
                f"{sorted(principals)} 与提问者 refs {sorted(own)} 无交集"
            )
            assert (document_id, version_id) in world["active_pairs"], (
                f"{case.case_id}：引用了非现行版本 {document_id}/{version_id}"
            )
    assert checked > 0, "一条引用都没有——包含式恒真，这条就白写了"


def test_the_two_negative_assertions_hold_on_two_different_gates(
    dataset: Any, world: Mapping[str, Any], observed: Mapping[str, CaseRun]
) -> None:
    """两条负断言各自成立在**不同的那道闸**上——模块 docstring 那条「读数落在引用集」的实证。

    - `payment-days-after-update`：旧版**在召回面出现**、在引用面被摘（`version_inactive`）。
      它证明的是引用闸，不是索引谓词。
    - `staff-not-seeing-finance-note`：财务文档**压根进不了召回面**（ARRAY 谓词收权），
      引用闸摘的那些行里没有它。它证明的是表达式，不是引用闸——判据因此是
      「财务文档既不在召回面、也不在被摘清单里」，而不是「这条用例一次丢弃都没有」
      （同一位提问者照样召得到 travel-policy 的旧版，那批丢弃与本条负断言无关）。

    合成一条「forbids 不在引用集」会同时放过两种坏法（表达式失效 / 引用闸失效）。
    各自的正对照在同用例内（R2）。
    """
    stale = world["resolver"][("travel-policy", 1)]
    current = world["resolver"][("travel-policy", 2)]
    policy_doc, _ = current
    payment = observed["payment-days-after-update"]
    assert stale in payment.recalled_pairs, "旧版没被召回 ⇒ 这条断的不再是引用闸"
    assert stale not in payment.cited_pairs
    stale_drops = [
        index
        for index, (reason, document_id) in enumerate(
            zip(payment.drop_reasons, payment.dropped_docs, strict=True)
        )
        if reason == DropReason.VERSION_INACTIVE.value
    ]
    assert stale_drops, f"没有一条 version_inactive：{payment.drop_reasons}"
    assert {payment.dropped_docs[index] for index in stale_drops} == {policy_doc}, (
        "摘掉的行不属于那篇有两版的文档 ⇒ 版本闸收的不是它，负断言在替别的形状记账"
    )
    assert current in payment.cited_pairs, "现行版也不在引用集 ⇒ 摘掉旧版不能算版本闸生效"

    finance = world["resolver"][("finance-review-note", 1)]
    finance_doc, _ = finance
    staff = observed["staff-not-seeing-finance-note"]
    assert finance not in staff.recalled_pairs, "跨权限文档进了召回面 ⇒ 索引表达式收了个寂寞"
    assert finance not in staff.cited_pairs
    # 引用闸确实也摘了行（travel-policy 的旧版，staff 同样召得到），但**没有一条是财务文档的**——
    # 「跨权限」这条负断言因此成立在召回面而不是引用面。整串 `drop_reasons` 为空是错的期望：
    # 两个入口各自都会召回到旧版行，引用闸必然摘。分不清这两批行归哪道闸收，就等于把两条
    # 负断言合并成一条（正是本用例要避免的那种合并）
    assert finance_doc not in staff.dropped_docs, (
        f"财务文档是被引用闸摘掉的，不是被表达式挡掉的：{staff.drop_reasons}"
    )
    peer = observed["finance-sees-own-review"]
    assert finance in peer.recalled_pairs and finance in peer.cited_pairs, (
        "同一条负断言的正对照不成立"
    )

    for case in dataset.cases:
        assert not set(case.forbidden) & set(observed[case.case_id].cited_pairs), (
            f"{case.case_id}：禁召回项出现在引用集"
        )


def test_the_zero_source_refusals_are_split_by_cause(observed: Mapping[str, CaseRun]) -> None:
    """同一码 `no_relevant_sources` 的两个成因，只有权限那个本轮判得了。

    `outsider-no-source` 必须是**零召回**导致的拒答（`dense_hits == 0 and sparse_hits == 0`）——
    「召回了五条又全被摘」也会得到一次拒答，但那该报 `all_citations_dropped`，两者处置人不同
    （前者查授权与索引，后者查知识库内容）。
    `unknown-topic` 问的是库里没有的东西：在共线向量下 dense 路照样拿满候选，
    所以它落在 `_REFUSAL_NOT_JUDGED_BY_THIS_HARNESS` 里，由下一条用例管它的边界。
    本用例只借它做一件事的负对照——**两个成因的四格指标读数相同**，都是 None，
    因为两条的期望集都为空；不一样的是召回面（0 对 5），那才是分成因的那一格。
    """
    outsider = observed["outsider-no-source"]
    assert outsider.refusal == RefusalReason.NO_RELEVANT_SOURCES.value
    assert outsider.recalled == 0
    assert outsider.cited == 0
    assert outsider.dropped == 0
    assert outsider.dense_hits == 0, "局外人还能拿到稠密命中 = 主体集谓词没生效"
    assert outsider.sparse_hits == 0
    # 四格指标是 None 而不是 0.0：`outsider-no-source` 的期望集为空（`EvalCase` 只在配
    # `NO_RELEVANT_SOURCES` 时允许空期望），而 `metrics.ndcg_at_k` 对空返回集是给 0.0 的——
    # 「有答案没找到」与「本题压根不参与指标」不能同形。这条断的是 `_run_case` 里那个
    # `has_expected_evidence` 闸门：摘掉它，这一格静默变成 0.0，金标读起来像检索质量差
    assert (outsider.recall, outsider.hit, outsider.mrr, outsider.ndcg) == (None, None, None, None)
    # 负对照在同用例内：另一个 `NO_RELEVANT_SOURCES` 成因**有召回**，四格同样是 None。
    # 只有两条一起看才能说明 None 来自期望集为空，而不是来自零召回
    unknown = observed["unknown-topic"]
    assert unknown.recalled > 0, "对照失效：这条也没召回，就区分不出两个成因"
    assert (unknown.recall, unknown.hit, unknown.mrr, unknown.ndcg) == (None, None, None, None)


def test_the_refusal_exception_is_earned(dataset: Any, observed: Mapping[str, CaseRun]) -> None:
    """例外表的每一条都必须**确实跑完了链路**，否则豁免就成了藏红的洞（R1）。

    判据是双向的：`recalled > 0` 挡「其实是因为装配坏了才零召回」（那种红该报在链路而不是
    基线表）；`refusal is None` 挡「本轮其实判得出，例外表忘了缩回去」——后者最阴，
    它意味着有人改了语料或索引，让一条本来要拒的题不再拒，而形状段没有任何一处会因此红。
    """
    refused = {case.case_id: case for case in dataset.cases if case.expected_refusal is not None}
    assert refused, "语料里没有任何拒答用例，例外表与下一条都是空转"
    for case_id in _REFUSAL_NOT_JUDGED_BY_THIS_HARNESS:
        assert case_id in refused, f"{case_id}：不在例外表该管的位置（语料没声明应拒答）"
        run = observed[case_id]
        assert run.recalled > 0, f"{case_id}：零召回，豁免不成立（该查链路而不是量具）"
        assert run.refusal is None, f"{case_id}：本轮其实判得出（{run.refusal}），例外表该缩回去"
        assert run.cited >= 1, f"{case_id}：有召回无引用，红该报在引用闸而不是拒答"
    for case_id, case in refused.items():
        if case_id in _REFUSAL_NOT_JUDGED_BY_THIS_HARNESS:
            continue
        assert observed[case_id].refusal == case.expected_refusal.value, (
            f"{case_id}：声明应拒答 {case.expected_refusal.value}，实际 {observed[case_id].refusal}"
        )


def test_the_golden_config_leaves_the_algorithm_constants_at_their_defaults() -> None:
    """驱动面用的 config 只有三个字段被钉，其余走默认。

    与主链用例的 `_RETRIEVAL`（把宽度/ef/top_n 一起抬到 64）刻意不同：金标要复现的是
    「线上默认档位下是多少」，抬离默认的那组数换个 harness 就不可比了。
    """
    assert _GOLDEN_CONFIG.rrf_k == RRF_K
    assert _GOLDEN_CONFIG.candidate_width == CANDIDATE_WIDTH
    assert _GOLDEN_CONFIG.hnsw_ef_search == HNSW_EF_SEARCH
    assert _GOLDEN_CONFIG.rerank_top_n == DEFAULT_RERANK_TOP_N
    assert _GOLDEN_CONFIG.collection == DEFAULT_COLLECTION == COLLECTION


def test_the_constants_the_runner_relies_on_are_unchanged() -> None:
    """常数**按字面值**钉一遍（R10 的护栏）。

    上面那些等式只断「config == 常数」，常数本身一起被改成 8/16/32 时它照样成立。
    金标数字的可比性依赖这七个数，改任何一个都要重新签名整张表——写成字面值是让这件事
    在 review 里可见，而不是靠一个模块级默认值悄悄漂移。

    **`RRF_K` 只有这一道闸**：把它改成 61（变异 E5，2026-12-11）整张表的读数**一格未动**——
    共线假向量 + 每路只有一批固定行，`k+rank` 的平滑挪 1 挤不动名次次序。所以「金标表会
    接住常数漂移」这句只对宽度（E4：dense_hits / fused_candidates 一起动）成立，对 `rrf_k`
    不成立；那条常数的唯一守卫是本条字面值断言。这也是定案 11 说「扫参结论由人裁决抬常数」
    而非「靠基线兜住」的实证理由。
    """
    assert (
        RRF_K,
        CANDIDATE_WIDTH,
        HNSW_EF_SEARCH,
        CONSISTENCY_LEVEL,
        DEFAULT_RERANK_TOP_N,
        DEFAULT_COLLECTION,
        DEFAULT_K,
    ) == (60, 50, 64, "Strong", 5, "kb_chunks", 5)


def test_the_golden_profile_does_not_secretly_cap_the_answer() -> None:
    """答案侧那个必填档位的 `rerank_top_n` 必须留在全局默认上，且**逐字钉成 5**。

    `answer(profile=)` 是必填参数（不给「忘记传」这个形状存在的机会），所以评测必须造一个档位。
    如果造的方式被改成 `rerank_top_n=2`，基线表里 `cited` 那一格会整体变小而**没有任何一处报错**——
    这正是清单 14 要挡的形状，而它不能被「等式成立」糊过去。
    """
    profile = _golden_profile()
    assert profile.rerank_top_n == DEFAULT_RERANK_TOP_N == 5
    assert profile.fallback_llm_model == ""
    assert profile.llm_model == CHAT_MODEL


def test_the_runner_never_supplies_a_profile_to_retrieval(
    session: Session, collection: Any, world: Mapping[str, Any], observed: Mapping[str, CaseRun]
) -> None:
    """**非恒真地**证明金标数字来自全局默认：同一条用例再跑一遍，看封顶差。

    只断「代码里没传 profile」是恒真的——把 `profile=None` 改成 `profile=_golden_profile()`
    而 `rerank_top_n` 仍是 5，任何 kwargs 检查看不出区别。跑一遍带 `rerank_top_n=2` 的档位，
    交付面真的从 5 条变成 2 条，才说明「传 profile」这件事**能**改变数字，
    而金标用的那一遍确实没传。这就是 `ask.py` 那句「不传是合法的（P5 评测按全局默认跑），
    但生产读路径漏传不报错」的契约第一次被真正消费。
    """
    case_id = "limit-amount"
    pinned = observed[case_id]

    def _width(profile: ModelProfile | None) -> int:
        return len(
            retrieve_by_text(
                RecordingIndex(collection),
                embedder=_embedder(),
                retry=RetryPolicy(max_attempts=1),
                text=blueprint_by_id(case_id).question,
                tenant_id=world["tenant"].id,
                principal_view=_view_of(session, world, "staff"),
                config=_GOLDEN_CONFIG,
                profile=profile,
                reranker=identity_reranker(),
                kb_ids=(world["kb"].id,),
            ).chunks
        )

    capped = _width(_golden_profile(rerank_top_n=2))
    assert capped == 2, "传档位居然不改变交付条数 ⇒ 档位链断了，本条对比失去依据"
    assert pinned.recalled == _width(None) == DEFAULT_RERANK_TOP_N, (
        "金标那一遍没拿满全局条数，对比就不成立"
    )


def test_the_index_holds_every_written_chunk(collection: Any, world: Mapping[str, Any]) -> None:
    """索引行数 == MySQL 的 `chunk` 行数（跨两侧的账）。

    金标的读数依赖「两版都在索引里且都已放行」——这正是 `payment-days` 那条负断言能成立在
    引用闸而不是索引谓词上的前提。MySQL 侧逐列取数（`eval_seed._span_rows` 避开 `kind` 的
    行加载期 `LookupError`），索引侧 `filter="chunk_id >= 0"` 恒真所以读到的是全部而非可见的。
    """
    expected = sum(len(rows) for rows in world["span_rows"].values())
    assert expected > 0
    assert indexed_row_count(collection) == expected


def test_the_span_rows_are_dense_and_the_citations_are_inside_them(
    world: Mapping[str, Any], observed: Mapping[str, CaseRun]
) -> None:
    """`span_rows` 的键是**版本对**，且每条被引的 chunk_id 都在该版本的行里。

    这是 `eval_seed` 里那处键配对的探测器：把键配错（上一篇的版本号配这一篇的 document_id）
    会让 `evidence_gaps` 在两份不同坐标之间比较，洞表恒空且零报错——基线表 `gaps` 那一格就此
    永远等于 0，看起来完全正常。ordinal 从 0 稠密是**分块层**的不变式，这里核对它仍在位。
    """
    for pair, rows in world["span_rows"].items():
        assert rows, f"{pair}：这一版没有任何块行"
        assert [row.ordinal for row in rows] == list(range(len(rows))), f"{pair}：ordinal 不稠密"
    seen = 0
    for case_id, run in observed.items():
        for pair, chunk_ids in run.cited_ids_by_version.items():
            assert pair in world["span_rows"], f"{case_id}：引用了 span_rows 里没有的版本对 {pair}"
            known = {row.chunk_id for row in world["span_rows"][pair]}
            assert set(chunk_ids) <= known, f"{case_id}：{pair} 的引用块不在该版本的行里"
            seen += len(chunk_ids)
    assert seen > 0, "一条被引块都没有——上面两个循环就都是恒真的"


# ---------------------------------------------------------------------------
# 基线段：字面值由人签名
# ---------------------------------------------------------------------------


def test_the_golden_table_matches_the_chain(observed: Mapping[str, CaseRun]) -> None:
    """逐格比对基线表。首轮（表为空）抛**渲染出的实际表**，供人抄录并签 `EVAL_GOLDEN_REVISION`。

    失败消息点名「哪个用例、哪一格、基线多少、现在多少」，并写明**处置是人工重抄而不是改断言**
    （清单 13 的后半句）。不钉大字符串哈希：那样只报「表变了」，报不出哪一格。
    """
    actual = {case_id: dict(run.readings) for case_id, run in observed.items()}
    if not _GOLDEN:
        raise AssertionError(
            "金标基线表尚未签名（_GOLDEN 为空）。下面是本次跑出来的实际表——"
            "人工过目后抄进 tests/test_eval_golden.py 的 _GOLDEN，"
            f"并把 EVAL_GOLDEN_REVISION 从 {EVAL_GOLDEN_REVISION} 改成 "
            f"{EVAL_GOLDEN_REVISION + 1}（清单 13）。\n"
            "抄之前先读模块 docstring 的「含义边界」：Lite + 替身向量，不是线上质量背书。\n\n"
            + _render(actual)
        )
    drift: list[str] = []
    for case_id in sorted(set(actual) | set(_GOLDEN)):
        if case_id not in _GOLDEN:
            drift.append(f"{case_id}：基线表里没有这一行（语料新增了用例 ⇒ 需人工签名）")
            continue
        if case_id not in actual:
            drift.append(f"{case_id}：基线表里有而本次没跑出来（语料删了用例 ⇒ 需人工签名）")
            continue
        signed = _GOLDEN[case_id]
        now = actual[case_id]
        if set(signed) != set(now):
            drift.append(
                f"{case_id}：读数键集与基线表不符，缺 {sorted(set(signed) - set(now))}"
                f" 多 {sorted(set(now) - set(signed))}"
            )
            continue
        drift.extend(
            f"{case_id}.{key}：基线 {signed[key]!r}，本次 {now[key]!r}"
            for key in sorted(signed)
            if signed[key] != now[key]
        )
    if drift:
        raise AssertionError(
            f"金标读数漂移（EVAL_GOLDEN_REVISION={EVAL_GOLDEN_REVISION}）。"
            "字面值必须由人签名：确认漂移方向合理后 **bump EVAL_GOLDEN_REVISION 并人工重抄**"
            "整张表，不要把断言改成实际值（清单 13）。\n"
            + "\n".join(drift)
            + "\n\n本次实际表：\n"
            + _render(actual)
        )


def test_the_golden_table_is_signed_as_a_whole() -> None:
    """「签过名」这件事本身要可核对，别让它退化成一句注释。

    挡三种假绿：`_GOLDEN = {}` 被留在签名之后的状态（上面那条会走首轮分支，从此**永远不比对**）；
    只抄了一两格就让整张表「看起来签过了」；抬了修订号却没动表。
    修订号与表内容必须一起动，所以两侧互查。
    """
    if EVAL_GOLDEN_REVISION == 0:
        assert not _GOLDEN, "修订号还是 0 却已有基线表：有人改了表没改号"
        pytest.skip("金标尚未签名（首轮），签名后本条转为比对")
    assert _GOLDEN, "EVAL_GOLDEN_REVISION 已抬而基线表为空"
    assert len(_GOLDEN) == 8, "八条用例逐条签名，缺一格就是那一格再没人看"
    for case_id, row in _GOLDEN.items():
        assert set(row) == _READING_KEYS, f"{case_id}：签名的格集与 _READING_KEYS 不符"
