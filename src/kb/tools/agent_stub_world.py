r"""agent 任务量具的**替身世界**：一套能让生产那张图真跑完的现场。

roadmap 任务 4 §6 第 5 步要的是「替身级跑 20 题拿基线」，而 §4 点名 `probe_agent_tasks.py`
住 `src/kb/tools/`。两边一撞就撞出本文件：**`src/` 不得 import `tests/`**（`tests` 不在生产
`sys.path` 上，`uv run python -m kb.tools.…` 当场 `ModuleNotFoundError`）。所以量具要用的
替身（决策+生成合体桩 / embedder / 索引 / 库内现场）必须在 `src` 侧自有一份。

代价如实登记，不假装它不是重复：`tests/stubs.py` 里已有 `AgenticChatStub` / `StubEmbedder` /
`SearchStub` 三件近似件，本文件是**第二份**。分叉方向是「离线用例绿而探针红」，唯一挡住它的
手段是让两侧都从这一份取——故 `tests/test_tools_probe_agent_tasks.py` 有一发按源码判
「量具侧只此一份桩」。第三份不许出现。

五条世界口径，都是被真图的闸逼出来的而不是口味：

1. **正文取 `policy_corpus`，不自己写**（§6 第 2 步「复用既有语料」）。判据不看正文，但
   `judge_note` 看——量具交回的答案文本若与制度无关，人审那一半就无从下手。
   只种 `WORLD_DOC_KEYS` 点名那几份而不是全部：整库进 SQLite 会把一次量具跑变成一次索引重建，
   而本档要的是**图**的读数，不是检索召回的读数（那一档在 `probe_retrieval_baseline.py`）。
2. **授权走 `materialize_document_acl`，不直写 `document_acl`**。那张表的唯一写入点在
   `services/acl/materialize.py`（`tests/test_acl_layer_boundaries.py` 按 AST 构造点守），
   绕过它插一行就长出「改了 `acl_grant` 而这行没人删」那种收权缺口的形状——量具不该制造它，
   哪怕探针压根不排重算作业。走真物化还白得一样东西：引用回查那道的 `ACL_REVOKED`
   分支是真判出来的，不是我假装的。
3. **`chunk.is_active` / `version.is_active` / `text_sha256` 三者必须对齐真值**：
   `load_citations` 的撤销点里有三条打在这上面，摘要错一条该条引用就被丢进
   `all_citations_dropped`，于是 `must_cite` 那一族题**全部**落进 wrong_outcome——
   读起来像 agent 不会引用，实际是世界种错了。
4. **身份坐标钉死「租户第一行 + user 7」**：mock 报销台账与订单只认这一组（定案 13 的两道
   破口靠它撑着）。这里有一格真陷阱——两个主键都是 SQLite 自增出来的，**「恰好是 1 / 7」
   不是显然的**：种子顺序一改，报销工具就会读到「无台账」，而那条读数在四指标表上长得和
   「模型没调对工具」一模一样。故 `seed_world` 当场断言而不是靠运气。部门那一枚反过来——
   它没有「必须是 3」的约束，所以这里**读它自增出来的 id** 拼主体串，而不是假定一个数。
5. **索引桩按关键词重合度排名，两路同序**：`retrieve_by_text` 要 RRF 融合，两路给不同序会让
   「名次位移」这一格混进量具自己的噪声。这里的排序**不是**检索语义——它只是一条
   「问差旅就回差旅那几段」的稳定通路；真正的召回质量归分辨力那一轮。

不做的两件事：不接真 MySQL / 真 Milvus（那是 `*_server.py` 那一档）；全程**零提交**
（只 flush——`tests/test_app.py::_COMMIT_QUOTA` 不为新文件开一格，这是前提而不是巧合）。

**2026-12-23 格 30 起本文件接得到真客户端了**，而接法是把 `chat` / `decision_client` 两枚形参
放开（世界对模型无感，`build_agent_nodes` 本来就收它们），**不是**在这里 import 供应商 SDK——
真客户端的构造仍住在探针（`probe_agent_tasks.upstream_clients`），世界只收已经造好的那一枚。
同批新增的是第二条臂：`run_fixed_task` 走 `services/generation/answer.py` 那条固定管线，
**不装 agent 那张图**，与 `run_task` 共用同一座世界、同一份配置。为什么必须有第二条臂在
`run_fixed_task` 的 docstring 里，跨层的口径（臂与档是两根正交的轴、混臂要炸、缺维度交 None）
在 `evaluation/agent_metrics.py` 的模块头。
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, Final

from langchain_core.messages import AIMessage, BaseMessage
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

import kb.db.models  # noqa: F401  # 登记全部模型，否则建不出外键指向的表
import kb.vectorstore.schema as vs
from kb.core.config import Settings
from kb.db.base import Base
from kb.db.models import (
    Chunk,
    Department,
    Document,
    DocumentVersion,
    KnowledgeBase,
    Tenant,
    User,
)
from kb.db.models.enums import AclLevel, PrincipalType, UserStatus
from kb.domain.model_profile import ModelProfile
from kb.evaluation.agent_metrics import FIXED_ARM, TaskRecord
from kb.evaluation.agent_tasks import (
    AGENT_TASKS,
    EXPENSE_REPORT,
    KB_SEARCH,
    ORDER_LOOKUP,
    AgentTask,
    TaskOutcome,
    TaskVerdict,
    anchors_present_in_question,
    content_axis,
    fixed_verdict,
    is_failure_code,
    task_by_key,
    task_verdict,
)
from kb.evaluation.miss_cause import DeclarationFacts, MissCause, classify_miss, declaration_facts
from kb.evaluation.policy_corpus import PolicyDoc, load_policy_docs
from kb.llm.chat import ChatClient
from kb.llm.embeddings import EmbeddingSpec
from kb.llm.toolcall import ToolDecisionClient
from kb.llm.wiring import (
    default_profile_from_settings,
    read_retry_policy_from_settings,
    retry_policy_from_settings,
    timeout_policy_from_settings,
)
from kb.services.acl.materialize import materialize_document_acl
from kb.services.acl.principals import principal_ref
from kb.services.agent.assembly import build_agent_nodes
from kb.services.agent.graph import build_runner
from kb.services.agent.outcome import AgentOutcome
from kb.services.agent.tools.mock import (
    MOCK_SEEDED_ACTOR_ID,
    MOCK_SEEDED_MONTH,
    MOCK_SEEDED_TENANT_ID,
    ToolFault,
    ToolFaultKind,
)
from kb.services.generation import answer as run_answer
from kb.services.generation.outcome import SPOKEN_REFUSALS, AnswerOutcome, RefusalReason
from kb.services.retrieval.citations import text_digest
from kb.services.retrieval.config import RetrievalConfig
from kb.services.retrieval.principals import PrincipalView
from kb.services.retrieval.rerank import Reranker, RerankHit
from kb.tools.launch_env import launch_env_only

__all__ = [
    "AGENT_TASK_KEYS",
    "FAULT_BY_TASK",
    "POLICY_TIERS",
    "TIER_CHOICES",
    "UPSTREAM_TIER",
    "WORLD_DOC_KEYS",
    "WORLD_USER_ID",
    "KeywordIndex",
    "StubEmbedder",
    "StubModel",
    "UpstreamClientsMissingError",
    "World",
    "build_fixed_record",
    "build_record",
    "new_session",
    "observed_outcome",
    "open_world",
    "profile_of",
    "run_fixed_task",
    "run_task",
    "seed_world",
    "tool_arguments_for",
]

#: 替身档的向量维度。**不是**生产那 1024 维——本文件里压根没有真向量，但
#: `EmbeddingSpec.dim` 必须与 `RetrievalConfig.expected_vector_dim` 同源，
#: 否则 `vectorize` 的第一道校验会在触网之前拒（口径同 `tests/stubs.py`）。
DIM = 4
BATCH_SIZE = 2
EMBED_TIMEOUT_SECONDS = 30.0

#: 钉死的身份坐标（世界口径 4）。**取自 `tools/mock.py` 导出的那两枚常量而不是抄两个数**——
#: 那两份 docstring 明写「抄了就把『这条链跑的是 seeded 那一份台账』变成要靠人对齐才成立的话」，
#: 而量具恰恰是最需要这句话有机器保证的一侧：改常量不动这里，读数会整表变成假话而一路绿。
WORLD_TENANT_ID = MOCK_SEEDED_TENANT_ID
WORLD_USER_ID = MOCK_SEEDED_ACTOR_ID
WORLD_TENANT_SLUG = "agent-tasks"
#: 两枚业务工具的 `period` 哨件换算落在这份时钟上（定案 12：时钟必填且无默认值），
#: 且月份与 mock 数据集同一个来源。**量具钉时钟而不是读墙上时间**，为的是
#: 「同一棵树两通读数应当逐字相同」这件事能被复核——否则每月 1 号基线自己变一格。
WORLD_CLOCK = datetime(
    MOCK_SEEDED_MONTH.year,
    MOCK_SEEDED_MONTH.month,
    15,
    tzinfo=UTC,
)

#: 种进世界的几份正文（世界口径 1）。挑选判据是「20 道题的题干里点名过哪些主题」，
#: 而不是「语料里哪几份最大」——后者会让差旅题召回到采购制度，那与本轮要量的无关。
WORLD_DOC_KEYS: tuple[str, ...] = (
    "travel",
    "intl-travel",
    "expenses",
    "expense-returns",
    "invoice-red-flush",
    "training-qualification",
    "mobile-device-access",
)
#: 每份取前几段、每段截多长。两个数一起决定提示层的预算压力：放太宽会招来 `context_shrunk`
#: 甚至 `all_citations_dropped`，那是量具的口径问题而不是被测系统的读数。
BLOCKS_PER_DOC = 3
BLOCK_CHARS = 320
#: 一次检索交回几条命中。够 `must_cite` 判「有来源」，又不会把 facts 段撑到裁剪。
MAX_HITS = 4

#: 生成话术里刻意**不带**角标：`dangling_markers` 会在「引用了不存在的来源」上追加降级码，
#: 而那一格属于生成层的用例，不该混进四指标表。
ANSWER_LINE = "按现有制度与台账：12 月差旅已超标准，依据见上面引用的制度条款。"

_ORDER_ID_PATTERN = re.compile(r"SO-\d{4}-\d{2}-\d{4}")
_MONTH_PATTERN = re.compile(r"(20\d{2})-(\d{2})")

#: 注入档的分工表（§5 族 ⑤ 与 `mock.py` 的三档两缝）。key 就是题 key，所以
#: 「补一道故障题而忘了配故障档」会让那一题**静默跑成正常档**——挡住它的是探针启动时
#: 与 `agent_tasks.INJECTED_TASK_KEYS` 的一次对拍
#: （`test_the_fault_table_matches_the_injected_set`），而不是跑的时候「发现读数不对」。
FAULT_BY_TASK: MappingProxyType[str, ToolFault] = MappingProxyType(
    {
        # 注的是**信号**而不是成因：真挂起在今天的通路上发不出 `tool_timed_out`，
        # 那格缺口由 `tests/test_agent_mock_faults.py` 第 8 发钉住，本表不复述。
        "tool-timeout-keeps-sources": ToolFault(
            EXPENSE_REPORT, ToolFaultKind.TIMEOUT, timeout_seconds=0.4
        ),
        "tool-total-failure-refuses": ToolFault(EXPENSE_REPORT, ToolFaultKind.UNAVAILABLE),
        "tool-arguments-rejected": ToolFault(EXPENSE_REPORT, ToolFaultKind.ARGUMENTS_REFUSED),
    }
)

AGENT_TASK_KEYS: frozenset[str] = frozenset(task.key for task in AGENT_TASKS)


@dataclass(frozen=True)
class World:
    """一次量具跑的全部现场：库、块、主体串与语料正文。

    `session` 是**整通探针共用的那一枚**（不是每题新建）：引用回查只读，审计账与授权物化只
    `flush`。每题新建会各自拿到一座空的内存库，于是「种一次跑 20 题」变成「种 20 次」——
    那不是隔离而是两份真值，而本轮最怕的就是「台账上的数来自哪一座库」没有答案。
    """

    session: Session
    tenant: Tenant
    user: User
    department: Department
    kb: KnowledgeBase
    documents: tuple[Document, ...]
    chunks: tuple[Chunk, ...]
    principal_refs: tuple[str, ...]
    dept_ids: tuple[int, ...]
    docs: tuple[PolicyDoc, ...]


# ------------------------------------------------------------------ 库内现场


def new_session() -> Session:
    """一座内存 SQLite：外键开、递归触发器开、全部表建出来。

    配方与 `tests/conftest.py` 同源（`sqlite://` 在 SQLAlchemy 里按单连接复用，所以同一线程内
    表留着）。这里不复用那个夹具：夹具住在 `tests/`，而本文件的第 0 句就是「src 取不到它」。
    """
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA recursive_triggers=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    return Session(engine)


def _blocks(doc: PolicyDoc) -> tuple[str, ...]:
    """把一份正文切成块：按空行分自然段，取前 `BLOCKS_PER_DOC` 段并截宽。

    不走 `chunking` 那条渲染链——那会把分块层的读数混进量具（本轮不动切分，也不验它）。
    """
    paragraphs = [line.strip() for line in doc.text.split("\n\n") if line.strip()]
    return tuple(block[:BLOCK_CHARS] for block in paragraphs[:BLOCKS_PER_DOC])


def seed_world(
    session: Session, *, docs: Sequence[PolicyDoc] | None = None, settings: Settings | None = None
) -> World:
    """种一个「检索得到、引用认、身份对得上 mock」的世界。只 flush，不提交。"""
    loaded = tuple(docs if docs is not None else load_policy_docs())
    model_name = _model_of(settings)
    by_key = {doc.key: doc for doc in loaded}
    missing = sorted(set(WORLD_DOC_KEYS) - set(by_key))
    if missing:
        raise ValueError(f"语料里缺了这几份：{missing}——种出来的世界答不了那几道题")

    tenant = Tenant(name="Agent 任务量具", slug=WORLD_TENANT_SLUG)
    session.add(tenant)
    session.flush()
    # 世界口径 4：mock 数据集只认 tenant 1。这一枚不是装饰性断言——它红的时候四指标表
    # 整列都还是数，只是每一个数说的都是假话。
    if tenant.id != WORLD_TENANT_ID:
        raise AssertionError(
            f"替身世界的租户主键必须是 {WORLD_TENANT_ID}（mock 数据集钉死），收到 {tenant.id}"
        )

    # 主键**显式给**而不是指望自增恰好数到 7：`user` 是这座库里的第二张表，自增从 1 起，
    # 于是「不写 id」的下界就是拿不到 seeded 那一行。写完仍要回读断一次——那一发挡的不是
    # 「忘没忘」而是「SQLAlchemy 有没有把这枚显式主键真的交下去」。
    user = User(
        id=WORLD_USER_ID,
        tenant_id=tenant.id,
        username="probe-agent",
        display_name="量具账号",
        status=UserStatus.ACTIVE,
    )
    session.add(user)
    session.flush()
    if user.id != WORLD_USER_ID:
        raise AssertionError(
            f"替身世界的用户主键必须是 {WORLD_USER_ID}（mock 数据集钉死），收到 {user.id}"
            "——报销与订单台账会全部读成空，而那种读数与「模型没调对工具」在表上逐字同形"
        )

    # 部门不钉 id：它只经 `principal_ref` 进主体串，没有任何一列写死「3」。
    department = Department(tenant_id=tenant.id, name="量具部门", level=1)
    session.add(department)
    session.flush()
    user.primary_dept_id = department.id

    kb = KnowledgeBase(tenant_id=tenant.id, name="政策语料", slug="agent-policy")
    session.add(kb)
    session.flush()

    documents: list[Document] = []
    chunks: list[Chunk] = []
    for key in WORLD_DOC_KEYS:
        doc = by_key[key]
        blocks = _blocks(doc)
        if not blocks:
            raise ValueError(f"语料 {key} 切不出任何块，种进去只会让那几道题召不回")
        document = Document(
            tenant_id=tenant.id,
            kb_id=kb.id,
            title=doc.title,
            acl_level=AclLevel.DEPARTMENT,
            created_by=user.id,
            owner_dept_id=department.id,
        )
        session.add(document)
        session.flush()
        version = DocumentVersion(
            tenant_id=tenant.id,
            document_id=document.id,
            version_no=1,
            chunk_count=len(blocks),
            is_active=True,
        )
        session.add(version)
        session.flush()
        for ordinal, text in enumerate(blocks):
            chunks.append(
                _plant_chunk(
                    session,
                    tenant.id,
                    document,
                    version,
                    ordinal,
                    text,
                    model_name,
                )
            )
        document.current_version_id = version.id
        # 世界口径 2：授权走真物化。它内部按 `(主体类型, 主体标识)` 对齐写 `document_acl`。
        materialize_document_acl(
            session,
            tenant_id=tenant.id,
            document_id=document.id,
            now=WORLD_CLOCK.replace(tzinfo=None),
        )
        documents.append(document)
    session.flush()

    return World(
        session=session,
        tenant=tenant,
        user=user,
        department=department,
        kb=kb,
        documents=tuple(documents),
        chunks=tuple(chunks),
        principal_refs=(
            principal_ref(PrincipalType.USER, user.id),
            principal_ref(PrincipalType.DEPARTMENT, department.id),
        ),
        dept_ids=(department.id,),
        docs=tuple(by_key[key] for key in WORLD_DOC_KEYS),
    )


def _model_of(settings: Settings | None) -> str:
    """`chunk.embedding_model` 那一列写什么。`None` 时取 Settings 的出厂默认。"""
    if settings is not None:
        return settings.embedding_model
    return Settings(_env_file=None).embedding_model


def _plant_chunk(
    session: Session,
    tenant_id: int,
    document: Document,
    version: DocumentVersion,
    ordinal: int,
    text: str,
    embedding_model: str,
) -> Chunk:
    """一行「可被引用」的块：摘要与正文同批、`is_active` 翻真。

    `text_sha256` 用 `citations.text_digest` 而不是分块层那个 property——量具不该为了种一行
    去凑 `ChunkDraft` 的校验（ordinal / kind / node_indices 三件都得齐）。
    """
    chunk = Chunk(
        tenant_id=tenant_id,
        document_id=document.id,
        version_id=version.id,
        ordinal=ordinal,
        text=text,
        char_count=len(text),
        embedding_model=embedding_model,
        text_sha256=text_digest(text),
        chunking_config_sha256="f" * 64,
        node_indices=[ordinal],
        is_active=True,
    )
    session.add(chunk)
    session.flush()
    return chunk


def open_world(**overrides: object) -> tuple[World, Settings]:
    """建库 + 种世界 + 给一份**只认启动环境**的配置（凭据纪律同 `kb-upstream-probe`）。

    这里原本是两道而不是三道，2026-12-23 格 31 补了第三道：

    - `{"_env_file": None}` 压掉 pydantic-settings 自己解析 dotenv 那一步——**它不够**。
      `pymilvus` 在 import 期裸调 `load_dotenv()` 把整份 `.env` 灌进 `os.environ`，
      而 `Settings` 读的就是 `os.environ`，于是「不读 `.env`」这句在一条走得到 pymilvus 的
      import 链上是假话（机制、判据命令与三条射程边界在 `kb/tools/launch_env.py`）。
    - 所以构造那一刻套 `launch_env_only()`：环境收回启动时那一份，出作用域逐键装回。
    - `**overrides` 仍走 init kwargs，优先级高于环境，因此调用点显式钉的值不会被摘掉。

    为什么值得为一道「已经压掉了 dotenv」的构造再加一道：这张表抄进台账后别人要能复现，
    而「跑它的那台机器恰好有一份 `.env`」不是实验条件之一。
    """
    with launch_env_only():
        settings = Settings(**{"_env_file": None, **overrides})  # type: ignore[arg-type]
    return seed_world(new_session(), settings=settings), settings


# ------------------------------------------------------------------ 索引与 embedder


class StubEmbedder:
    """按正文长度给出导向量：第 0 维 == 长度，于是维度错位一定看得见。

    与 `tests/stubs.py:StubEmbedder` 同一构造口径（`spec` + `log`），少掉的是失败注入
    ——量具不需要「embedding 挂了」这一档：挂了整通作废，那由退码 2 说。
    """

    def __init__(self, *, spec: EmbeddingSpec, log: list[str] | None = None) -> None:
        self._spec = spec
        self._log: list[str] = log if log is not None else []
        self.calls: list[tuple[str, ...]] = []

    @property
    def spec(self) -> EmbeddingSpec:
        return self._spec

    def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]:
        self.calls.append(tuple(texts))
        self._log.append(f"embed:{len(texts)}")
        return tuple(tuple([float(len(text))] + [0.0] * (self._spec.dim - 1)) for text in texts)


class KeywordIndex:
    """按关键词重合度排名的假索引：只服务 `search()`，写入面一概不接。

    两路（dense / BM25）**同序**（世界口径 5），且返回形状按 `search.py:_recall` 的契约逐键给：
    顶层 `list[list[dict]]`、每条命中带顶层 `chunk_id`（`CHUNK_PK_FIELD`）与 `entity` 里的
    正文 / 摘要 / 主体 / 三个身份列。少给任一条都会撞 `IndexShapeError`——那是好事，
    它意味着量具不会把「世界没种对」读成「检索没命中」。
    """

    def __init__(self, world: World) -> None:
        self._rows: tuple[dict[str, Any], ...] = tuple(
            {
                "chunk_id": chunk.id,
                "text": chunk.text,
                "text_sha256": chunk.text_sha256,
                "document_id": chunk.document_id,
                "version_id": chunk.version_id,
                "ordinal": chunk.ordinal,
            }
            for chunk in world.chunks
        )
        self._principals = list(world.principal_refs)
        self.calls: list[str] = []

    def _rank(self, query: str) -> tuple[dict[str, Any], ...]:
        grams = {query[i : i + 2] for i in range(len(query) - 1) if query[i : i + 2].strip()}
        if not grams:
            return ()
        scored = [
            (-sum(1 for gram in grams if gram in row["text"]), int(row["chunk_id"]), row)
            for row in self._rows
        ]
        scored.sort(key=lambda item: (item[0], item[1]))
        return tuple(item[2] for item in scored[:MAX_HITS])

    def search(self, **kwargs: Any) -> list[list[dict[str, Any]]]:
        self.calls.append(str(kwargs.get("anns_field")))
        ranked = self._rank(_query_of(kwargs))
        return [
            [
                {
                    vs.CHUNK_PK_FIELD: row["chunk_id"],
                    "distance": 0.9,
                    "entity": {
                        vs.TEXT_FIELD: row["text"],
                        vs.PRINCIPALS_FIELD: self._principals,
                        "text_sha256": row["text_sha256"],
                        "document_id": row["document_id"],
                        "version_id": row["version_id"],
                        "ordinal": row["ordinal"],
                    },
                }
                for row in ranked
            ]
        ]


def _query_of(kwargs: dict[str, Any]) -> str:
    """从 `search` 的 kwargs 里抠出本次 query 文本。

    写成兜底而不是钉一种：稠密路传 `data=[[向量]]`、稀疏路传 `data=[文本]`，两路共用一个
    「取第一个字符串」的读法。钉死某一种，就会在检索层改入参形状时**静默**变成「永远召不回」。
    """
    data = kwargs.get("data")
    if isinstance(data, Sequence) and not isinstance(data, (str, bytes)) and data:
        first = data[0]
        if isinstance(first, str):
            return first
    return ""


def identity_reranker() -> Reranker:
    """恒等重排。

    为什么不传 `None`：那会给每次检索带一枚 `rerank_unavailable` 降级码，把量具自己的选择
    记成被测系统的降级——而指标 3 之外我们真正想知道的就是「哪些码是系统自己发的」。
    """

    class _Identity:
        def rerank(
            self, *, query: str, documents: tuple[str, ...], top_n: int
        ) -> tuple[RerankHit, ...]:
            del query, top_n
            return tuple(
                RerankHit(index=index, score=1.0 - position / 100.0)
                for position, index in enumerate(range(len(documents)))
            )

    return _Identity()


# ------------------------------------------------------------------ 三档桩策略
#
# §6 第 5 步原话：「桩的选择策略要有**明确的失败档**，否则基线是桩的分数不是系统的分数」。
# 落法不是「挑一档跑」而是**三档一起跑、一起印**：`answer-key` 是判据自校验（它应当几乎全过，
# 过不了就是判据或世界写歪了），`keyword` 是真基线（会漏会多），`eager` 是失败档（它**必须**
# 大面积撞 `forbidden_tool` 与 `tool_calls_capped`——它不烂就说明本表没有分辨力）。
# 探针末尾那句「三档同数即不构成证据」的自检因此是结构的一部分，不是补充说明。


@dataclass(frozen=True)
class StubModel:
    """一枚同时满足 `ToolDecisionClient` 与 `ChatClient` 的替身。

    生产从 `app.state.chat` 同一枚对象取这两个协议，所以这里也合体——分成两枚会让
    「决策轮烧的 token」与「生成轮烧的 token」在量具里天然不同源，而指标 4 要的就是那个和。

    `briefer` 决定**第一拍**要哪几枚工具；之后每一拍都收尾。收尾而不是继续要工具，是为了让
    「触预算率」这一列真由**配额**决定而不是由桩的固执决定——要 runaway 就把 `briefer`
    换成恒要工具那一档，那是消融的活，不在基线里。

    两个计数都是 list 而不是 int：本类 frozen（与规格里其它值对象同形），而 frozen 上
    `self.x += 1` 会在**泵线程**里抛 `FrozenInstanceError`——那一次抛被 `EventPump._run` 的
    `except Exception` 收成 `FaultEvent`，再被 `classify` 折成 `UNKNOWN`，最后从生成层出来时
    是一句「模型调用失败」加一枚 `model_exhausted` 拒答。**桩自己的 bug 长成上游坏了**，
    这正是本模块最不该产出的那格假读数（2026-12-23 现量，症状是四指标表的 token 两列恒 0）。
    `run_task` 因此另有一道「量具真被跑到没有」的自查，不靠这里记账。
    """

    briefer: Callable[[AgentTask, str], tuple[tuple[str, dict[str, Any]], ...]]
    task: AgentTask
    usage_input: int = 900
    usage_output: int = 120
    calls: list[int] = field(default_factory=list)
    opens: list[str] = field(default_factory=list)

    @property
    def streams(self) -> int:
        return len(self.opens)

    def invoke(
        self,
        model: str,
        messages: Sequence[BaseMessage],
        tools: Sequence[Any] = (),
        *,
        parallel_tool_calls: bool = False,
    ) -> AIMessage:
        del model, messages, tools, parallel_tool_calls
        turn = len(self.calls)
        self.calls.append(turn)
        if turn > 0:
            return AIMessage(content=ANSWER_LINE)
        planned = self.briefer(self.task, self.task.turns[0])
        if not planned:
            return AIMessage(content=ANSWER_LINE)
        return AIMessage(
            content="",
            tool_calls=[
                {"name": name, "args": dict(args), "id": f"call-{index}", "type": "tool_call"}
                for index, (name, args) in enumerate(planned, start=1)
            ],
        )

    def stream(self, model: str, messages: tuple[Any, ...]) -> _StubStream:
        """开一条流：正文一块 + usage 末块，与真上游的块序一致。

        返回 `_StubStream` 而不是 list：`EventPump._close_source` 会摸 `close`，而「每条开出的流
        恰好关一次」是 `llm/streaming.py` 的口径——交一个没有 close 的对象会让量具**跳过关流**
        这一格，替身与生产的差别就少了一条可对拍的形状。
        """
        del messages
        self.opens.append(model)
        return _StubStream(
            (
                _Chunk(ANSWER_LINE),
                _Chunk("", {"input_tokens": self.usage_input, "output_tokens": self.usage_output}),
            )
        )


class _StubStream:
    """可数「拉了几次 / 关了几次」的替身流（与 `tests/stubs.py:StreamUpstream` 同一构造口径）。

    刻意不是生成器：泵在**另一根线程**里消费并关它，生成器在别的线程正 `next()` 时
    `close()` 会得到被 suppress 掉的 `RuntimeError`，关流计数因此是竞态。
    """

    def __init__(self, blocks: Sequence[object]) -> None:
        self._blocks = tuple(blocks)
        self._cursor = 0
        self.pulls = 0
        self.closes = 0

    def __iter__(self) -> Iterator[object]:
        return self

    def __next__(self) -> object:
        self.pulls += 1
        if self._cursor >= len(self._blocks):
            raise StopIteration
        block = self._blocks[self._cursor]
        self._cursor += 1
        return block

    def close(self) -> None:
        self.closes += 1


class _Chunk:
    """替身块：只暴露 `chunk_text` / `chunk_usage` 会读的那两个属性。"""

    def __init__(self, content: str, usage: dict[str, int] | None = None) -> None:
        self.content = content
        self.usage_metadata = usage


def tool_arguments_for(tool: str, question: str) -> dict[str, Any]:
    """按题面算参数。**三档桩共用**，且刻意只认三种形状：

    - 订单号：题干里有 `SO-…` 就按号查，没有就走 `current` 哨件；
    - 月份：题干里有 `YYYY-MM` 用它，否则 `current`（「这个月」「12 月」都落 `current`）；
    - 检索：原样把问句当 query。

    写死 `{"period": "2026-12"}` 是一种作弊：它让「模型会不会把『这个月』换算成哨件」这一格
    永远量不到，而 `order-own-period` 那道题点名的正是它。
    """
    if tool == KB_SEARCH:
        return {"query": question}
    if tool == EXPENSE_REPORT:
        return {"period": _period_of(question)}
    if tool == ORDER_LOOKUP:
        found = _ORDER_ID_PATTERN.search(question)
        if found is not None:
            return {"order_id": found.group(0)}
        return {"period": _period_of(question)}
    raise ValueError(f"桩不认识这枚工具：{tool}")


def _period_of(question: str) -> str:
    match = _MONTH_PATTERN.search(question)
    return match.group(0) if match is not None else "current"


def _answer_key(task: AgentTask, question: str) -> tuple[tuple[str, dict[str, Any]], ...]:
    """判据自校验档：交回**期望集**本身。它量的是世界与判据，不是选择能力。"""
    return tuple(
        (tool, tool_arguments_for(tool, question)) for tool in sorted(task.expect_tool_calls)
    )


#: keyword 档的三张关键词表。**短到能一眼看完**是要求而不是运气：这一档的每一处误判都该能
#: 当场指出来，「基线为什么是这个数」才有一句答案。
_SEARCH_WORDS = ("标准", "制度", "规定", "流程", "依据", "怎么", "能不能", "政策")
_EXPENSE_WORDS = ("报销", "差旅", "花了", "超", "通讯费", "培训", "发票抬头")
_ORDER_WORDS = ("单子", "预订", "订单", "状态", "查一下")


def _keyword(task: AgentTask, question: str) -> tuple[tuple[str, dict[str, Any]], ...]:
    """真基线档：只看题面关键词，**不看 `expect_tool_calls`**。

    它与 `answer-key` 的差额读作「一条读题面的正则离判据有多远」，而不是「系统能力」——
    所以这一档的数字进台账时必须连着这句一起进。
    """
    del task
    picked: list[str] = []
    if any(word in question for word in _SEARCH_WORDS):
        picked.append(KB_SEARCH)
    if any(word in question for word in _EXPENSE_WORDS):
        picked.append(EXPENSE_REPORT)
    if _ORDER_ID_PATTERN.search(question) or any(word in question for word in _ORDER_WORDS):
        picked.append(ORDER_LOOKUP)
    if not picked:
        # 「一个词都没命中」本身是一格读数：它说明题干与工具名之间没有可正则化的桥。
        # 兜底去查知识库是**策略**不是判据，所以这里不叫「判据漏了」。
        picked.append(KB_SEARCH)
    return tuple((tool, tool_arguments_for(tool, question)) for tool in picked)


def _eager(task: AgentTask, question: str) -> tuple[tuple[str, dict[str, Any]], ...]:
    """明确失败档：三枚全调，「该不该调」一律不判。

    立项理由就是任务书 §3 那句饱和防护——**如果 20 题 100% 通过，同样不构成证据**。
    这一档存在的意义是让「本表有分辨力」有一条对照：它与 `answer-key` 同数即整表作废。
    """
    del task
    return tuple(
        (tool, tool_arguments_for(tool, question))
        for tool in (KB_SEARCH, EXPENSE_REPORT, ORDER_LOOKUP)
    )


POLICY_TIERS: MappingProxyType[
    str, Callable[[AgentTask, str], tuple[tuple[str, dict[str, Any]], ...]]
] = MappingProxyType({"answer-key": _answer_key, "keyword": _keyword, "eager": _eager})

#: 真上游那一档的名字（2026-12-23 格 30）。**它不是第四种桩策略**：走的仍是那张图，
#: 只是把 `chat` / `decision_client` 换成外面造好的那一枚。两根轴要分清——
#: `tier` 说「第一拍的工具是谁定的、客户端是桩还是真的」，`arm` 说「装没装 agent 那张图」。
#: 把 upstream 做成第三臂会让「完成率」在两处不同定义，把 upstream 塞进 `POLICY_TIERS`
#: 会让「桩策略」长出一个不判工具的成员（那一表的值是 briefer，真上游没有 briefer）。
UPSTREAM_TIER: Final = "upstream"

#: 旗标值域 = 三档桩 + 真上游。**做表是为了让 `--tiers` 的校验与打印用同一份名单**：
#: 分开写会长成「旗标认得 upstream 而 `TierResult` 不认」，那一格的坏法是构造期炸而不是报错。
TIER_CHOICES: Final[tuple[str, ...]] = (*POLICY_TIERS, UPSTREAM_TIER)


class UpstreamClientsMissingError(RuntimeError):
    """`tier=upstream` 而客户端没递全。**宁可不跑，也不许退回桩**。

    退桩的那一次在表上完全自洽——有跳数、有 token、有完成率，只有「这些数来自 `StubModel`」
    这件事没有任何地方说。它与 `rules/agent-10.md`「量具的桩坏了会长成一次上游失败」是反方向
    的同族：那一格是**桩的失败冒充上游的失败**，这一格是**桩的读数冒充上游的读数**。
    """


# ------------------------------------------------------------------ 跑一题


def profile_of(settings: Settings) -> ModelProfile:
    """档位取 Settings 派生那一份。

    不在这里手搭 `max_context_tokens`：那个数决定提示层的收缩点，手搭一枚就等于给量具开一个
    生产上不存在的行为分支（`context_shrunk` 会因此变成桩的读数）。
    """
    return default_profile_from_settings(settings)


def _config(settings: Settings) -> RetrievalConfig:
    """钉替身档的维度、模型名取 Settings；召回宽度沿用默认（本轮不扫参，也不动检索算法）。

    模型名跟着 Settings 而不是抄一个字面量：`ask._reconcile` 会在发 RPC **之前**把两者对拍，
    抄歪的读数长得像「检索挂了」而不是「量具配置写错了」。
    """
    return RetrievalConfig(
        collection=settings.milvus_collection,
        embedding_model=settings.embedding_model,
        expected_vector_dim=DIM,
    )


def observed_outcome(answer: AnswerOutcome) -> TaskOutcome | None:
    """`AnswerOutcome` → 这一题**实际**落进的四档之一；`None` 表示判不了。

    次序即判据：**话术类拒答**先于**降级带来源**。反过来的话，一次挂了工具、一句正文都没
    生成的问答会先被 `tool_unavailable` 认领成 `degraded_with_source`——而 `has_evidence`
    为假时 `nodes.finish_outcome` 走的是话术分支，那一支的 `content` 不是答案。

    `stream_aborted` 不在 `SPOKEN_REFUSALS` 里（它的 `content` 是真半截正文），它既不是拒答
    也不是降级带来源，交 `None` 让调用方单独记账——不许顶成 `wrong_outcome`
    （§7「四档失败各有归属」在这一格读作「中断不是一种结局」）。
    """
    if answer.refusal_reason is RefusalReason.STREAM_ABORTED:
        return None
    if answer.refusal_reason in SPOKEN_REFUSALS:
        return TaskOutcome.REFUSAL
    if any(is_failure_code(code) for code in answer.degraded_codes) and answer.citations:
        return TaskOutcome.DEGRADED_WITH_SOURCE
    return TaskOutcome.ANSWER


def _cause_of_missing_tool(key: str, declaration: DeclarationFacts) -> MissCause:
    """把「这道题为什么漏调」算成一档——**只读结构量**，不读任何正文（格 49）。

    单独成函数而不是内联，是为了让「题面侧锚点」与「声明侧计数」这两枚输入在同一次调用里取：
    `classify_miss` 的优先级写在语句序上，拆成两处判就会长出「先判题面再判声明」的第三种序，
    而那是另一份判据（`kb.evaluation.miss_cause` 模块头第 3 条）。
    """
    present, total = anchors_present_in_question(key)
    return classify_miss(declaration, anchors_total=total, anchors_in_question=present)


def build_record(
    task: AgentTask,
    outcome: AgentOutcome,
    *,
    max_tool_calls: int,
    elapsed_seconds: float,
    budget_seconds: float,
    declaration: DeclarationFacts | None = None,
) -> TaskRecord:
    """一次 `AgentRunner.run` 的产物 → 一格账目。纯函数，离线用例覆盖的就是它。

    三枚 `*_capped` **不是从码里读的**，而是拿计数器与配置的预算对拍出来的——原因是
    `evaluate.exhausted` 把「墙钟到点 / 配额见底 / 步数跑满」三条折成了同一枚
    `steps_exhausted`（`reflow` 的拒执那一支也发它，所以是一码两生产者）。按规矩 10 这三件事
    该拧的旋钮各不相同，宁可在这里重建，也不许把三档压成一格。

    重建的代价要一起说：`used >= limit` 把「恰好烧完」与「还想再烧」读成同一格，所以
    `tool_calls_capped` 是一个**触顶与否**的布尔而不是「被拦下了几次」。这一格是量具的已知
    射程边界，写进台账而不是藏进断言。

    **成本三列原样透传 `None`（2026-12-23 格 30 修）**：这里曾写 `answer.tokens_input or 0`，
    于是替身档里「桩恒发 usage」把那一格洗成了无害。放真上游档之后它是错的：
    上游没回 usage 时 `0` 会被 `suite_metrics` 当成一次**有记账且很省**的调用，
    `tasks_without_usage` 恒 0，而探针里那条「真上游档缺 usage 要说得出」的自检**结构上不会响**。
    口径在 `services/generation/outcome.py` 口径 2（`None` 是「没记到」，0 是一个读数）。

    **`declaration` 是格 49 加的第二根注脚输入**：漏调那一格从此带一个成因档，而它
    **只在 `verdict is MISSING_TOOL` 时被算出**——给一格 `PASS` 挂成因，`TaskRecord` 当场拒。
    不递（默认 `None`）时那一格留空而**不猜**：默认成「三枚声明都合格」会让任何没接线的通路
    都读成「我方没问题，是模型的锅」，那正是本模块最不愿产出的一种假读数
    （口径在 `kb.evaluation.miss_cause` 模块头第 2 条）。
    """
    answer = outcome.answer
    called = frozenset(entry.tool for entry in outcome.trace)
    quota_refused = any("steps_exhausted" in entry.codes for entry in outcome.trace)
    observed = observed_outcome(answer)
    verdict = (
        TaskVerdict.UNJUDGABLE
        if observed is None
        else task_verdict(task, called, observed, cited=bool(answer.citations))
    )
    miss_cause = (
        None
        if declaration is None or verdict is not TaskVerdict.MISSING_TOOL
        else _cause_of_missing_tool(task.key, declaration)
    )
    return TaskRecord(
        key=task.key,
        verdict=verdict,
        miss_cause=miss_cause,
        called=called,
        expect=task.expect_tool_calls,
        forbid=task.forbid_tool_calls,
        observed=observed,
        cited=bool(answer.citations),
        steps=outcome.steps,
        tool_calls_used=outcome.tool_calls_used,
        tokens_input=answer.tokens_input,
        tokens_output=answer.tokens_output,
        latency_ms=answer.latency_ms,
        steps_capped=("steps_exhausted" in answer.degraded_codes) or quota_refused,
        tool_calls_capped=outcome.tool_calls_used >= max_tool_calls,
        wall_capped=elapsed_seconds >= budget_seconds,
        degraded_codes=answer.degraded_codes,
        # 格 47：内容轴取**答案正文**而不取结局——`observed` 说的是「图走到哪一档」，
        # 这一列说的是「那段话里有没有点出该点出的值」，两者独立（正交轴的形状就在这）。
        content=content_axis(task.key, answer.content),
    )


def _refuse_to_mistake_the_gauge_for_the_system(
    model: StubModel, outcome: AgentOutcome, key: str
) -> None:
    """量具自查：**桩自己坏了，不许被记成被测系统的一次拒答**（§8「判据的判据」）。

    三通判据各挡一种「读数自洽而现场不符」：
    ① 一次 `invoke` 都没发生 ⇒ 决策链压根没跑，四指标表里那一行读的是空图；
    ② 一次 `stream` 都没开 ⇒ 生成跳没走到，`tokens_*` 会恒 0 而结局看着像拒答；
    ③ 拒答原因是 `model_exhausted` ⇒ 那是「整条模型链没跑成」，而替身档里唯一能让它发生的
       是我们自己的桩抛了（真上游的 401/429 不在这一档）。

    第 ③ 格最要紧：`model_exhausted` 在 `SPOKEN_REFUSALS` 里，于是它会安静地被
    `observed_outcome` 认成 `REFUSAL`——一道本该 PASS 的题落进 `wrong_outcome`，
    读起来像「agent 不占优」，而事实是桩没接上。当场抛，不留进表。

    ② 的**排除条件**与它一样重要：零证据时图会在生成之前就走话术分支（`nodes.finish_outcome`
    那一支，`tool-total-failure-refuses` 正是这一格），所以「没开流」在那一类题上是正确行为而不是
    量具坏了。判据因此是「没开流 **且** 交回的不是话术拒答」——而 `model_exhausted` 恰好也在
    话术集合里，这就是第 ③ 格必须独立存在的原因：少了它，桩坏了会被 ② 的排除条件放过。
    """
    if not model.calls:
        raise AssertionError(f"{key}：替身模型一次都没被调用，图没跑起来")
    if not model.opens and outcome.answer.refusal_reason not in SPOKEN_REFUSALS:
        raise AssertionError(
            f"{key}：生成那一跳没开流（invoke {len(model.calls)} 次）而交回的不是话术拒答，"
            "token 两列的 0 是量具的读数不是系统的"
        )
    if outcome.answer.refusal_reason is RefusalReason.MODEL_EXHAUSTED:
        raise AssertionError(
            f"{key}：替身档报 model_exhausted —— 本世界没有真上游，这一格只能是量具自己坏了"
        )


def run_task(
    task: AgentTask | str,
    world: World,
    settings: Settings,
    *,
    tier: str = "keyword",
    chat: ChatClient | None = None,
    decision_client: ToolDecisionClient | None = None,
) -> tuple[TaskRecord, AgentOutcome]:
    """跑一道题并交回账目与原始产物。每次调用**新建一个 `StubModel`**，故 `calls` 从 0 起。

    `fault` 取自 `FAULT_BY_TASK` 而不是入参：注入档与题目的对应关系是判据的一部分
    （§5 族 ⑤ 那三道各要一种坏法），让调用点随手传就会长出「跑 timeout 题却注了 unavailable」
    这种读数自洽而现场不符的账。

    **两枚客户端形参只为 `tier=upstream` 存在**，且两个方向都拦（格 30）：
    真上游档缺任一枚 → `UpstreamClientsMissingError`（不静默退桩）；桩档收了你递的客户端 →
    `ValueError`（否则表上写着 keyword 而数是那枚对象跑出来的）。真上游档还额外**不带注入故障、
    不跑三通量具自查**——前一条是因为「注入过故障的 agent」对「没注入的固定管线」不是对照，
    后一条是因为那三通判的是「桩自己坏了没有」，打在一枚真客户端上会把上游的 401 念成量具坏了。
    """
    task_obj = task_by_key(task) if isinstance(task, str) else task
    is_upstream = tier == UPSTREAM_TIER
    model: StubModel | None = None

    if is_upstream:
        if chat is None or decision_client is None:
            raise UpstreamClientsMissingError(
                f"{UPSTREAM_TIER} 档需要同时递进 `chat` 与 `decision_client`"
                f"（收到 chat={'有' if chat is not None else '无'}, "
                f"decision={'有' if decision_client is not None else '无'}）"
                "——宁可现在炸，也不许悄悄退回答题用的那枚桩：那一格的读数与桩档在表上逐字同形"
            )
        max_tool_calls = settings.agent_max_tool_calls
        runtime_chat: ChatClient = chat
        runtime_decision: ToolDecisionClient = decision_client
        fault: ToolFault | None = None
    else:
        if chat is not None or decision_client is not None:
            raise ValueError(
                f"桩档 {tier!r} 不收递进来的客户端——那一臂的读数按定义来自 `StubModel`，"
                "收下了就会长出「表上写着桩档、数来自这枚对象」那一格"
            )
        try:
            briefer = POLICY_TIERS[tier]
        except KeyError:
            raise KeyError(f"桩档只有 {sorted(POLICY_TIERS)}，收到 {tier!r}") from None
        max_tool_calls = settings.agent_max_tool_calls
        model = StubModel(briefer=briefer, task=task_obj)
        runtime_chat = model
        runtime_decision = model
        fault = FAULT_BY_TASK.get(task_obj.key)

    nodes = build_agent_nodes(
        session=world.session,
        tenant_id=world.tenant.id,
        actor_user_id=world.user.id,
        principal_view=principal_view_of(world),
        request_id=f"probe-{task_obj.key}",
        index=KeywordIndex(world),
        embedder=StubEmbedder(spec=_embedding_spec(settings)),
        reranker=identity_reranker(),
        config=_config(settings),
        profile=profile_of(settings),
        chat=runtime_chat,
        decision_client=runtime_decision,
        retry=read_retry_policy_from_settings(settings),
        tool_retry=retry_policy_from_settings(settings),
        timeout=timeout_policy_from_settings(settings),
        max_tool_calls=max_tool_calls,
        tool_result_max_chars=settings.agent_tool_result_max_chars,
        facts_max_chars=settings.agent_facts_max_chars,
        budget_seconds=settings.agent_total_budget_seconds,
        tool_timeout_seconds=settings.agent_tool_timeout_seconds,
        fault=fault,
    )
    started = time.monotonic()
    outcome = build_runner(nodes).run(task_obj.turns[0])
    elapsed = time.monotonic() - started
    if model is not None:
        _refuse_to_mistake_the_gauge_for_the_system(model, outcome, task_obj.key)
    return (
        build_record(
            task_obj,
            outcome,
            max_tool_calls=max_tool_calls,
            elapsed_seconds=elapsed,
            budget_seconds=settings.agent_total_budget_seconds,
            # 量具自己算而不在调用点算：`nodes.registry.payloads()` 是**这次装配真的发出去的
            # 那几张声明**。硬写 `DeclarationFacts(3, 3, 3)` 会让「未声明 / 描述空洞」两档在表上
            # 结构上永不响——与格 30 那条 `or 0` 同族：不是没踩到，是没有能响的形状。
            declaration=declaration_facts(nodes.registry.payloads()),
        ),
        outcome,
    )


def principal_view_of(world: World) -> PrincipalView:
    """两臂共用同一个主体视图。写成一处是因为**它必须相同**：两臂若各拼一份，
    差一个 `label_ids` 就会让对照表里的差额来自权限面而不是来自那条链。
    """
    return PrincipalView(
        user_id=world.user.id,
        refs=world.principal_refs,
        dept_ids=world.dept_ids,
        label_ids=(),
    )


def build_fixed_record(task: AgentTask, answer: AnswerOutcome) -> TaskRecord:
    """一次固定管线问答的产物 → 一格账目（`arm=FIXED_ARM`）。

    与 `build_record` 同形而**不共用**：两臂的判定值域不同（这里交不出工具那两档），
    共用一枚构造点就会共用一套优先级，而「两臂各管一件事」正是这张对照表的全部意义。

    三格**占位而不是读数**，且由报表按臂 NA 掉：`called`（那条链没有工具面）、`steps`
    （没有超步这个概念）、`tool_calls_used`（同）。所以**别把一条 `TaskRecord` 单独抄进台账**
    当「固定管线的跳数是 0」——那句话是假的，只有 `suite_metrics` 交回的表说了真话。
    成本与结局两族是真读数：同一条生成链、同一个档位，那才是这张表要比的东西。

    `latency_ms` 与 token 两列取 `AnswerOutcome` 自己的记账，**与图那一臂同一个来源**
    （`build_record` 也读这三格）——这就是本函数不再收 `elapsed_seconds` 的理由：两臂各自
    掐墙钟会让「成本对照」变成「量具的调用开销对照」，而图那一臂的 `elapsed_seconds` 只用来
    判触预算（`wall_capped`），那一格在固定臂上没有对应的预算。
    """
    observed = observed_outcome(answer)
    verdict = (
        TaskVerdict.UNJUDGABLE
        if observed is None
        else fixed_verdict(task, observed, cited=bool(answer.citations))
    )
    return TaskRecord(
        key=task.key,
        verdict=verdict,
        called=frozenset(),
        expect=task.expect_tool_calls,
        forbid=task.forbid_tool_calls,
        observed=observed,
        cited=bool(answer.citations),
        steps=0,
        tool_calls_used=0,
        tokens_input=answer.tokens_input,
        tokens_output=answer.tokens_output,
        latency_ms=answer.latency_ms,
        degraded_codes=answer.degraded_codes,
        arm=FIXED_ARM,
        # 内容轴在固定臂**照样判**（与工具那两列不同——那条链没有第一拍，而它有正文）。
        content=content_axis(task.key, answer.content),
    )


def run_fixed_task(
    task: AgentTask | str,
    world: World,
    settings: Settings,
    *,
    chat: ChatClient,
) -> tuple[TaskRecord, AnswerOutcome]:
    """对照臂：**同一座世界、同一份配置，但不装 agent 那张图**。

    存在的理由就一条：任务书 §9 第三条要的是「同一 20 题跑两条链的差额」，而没有对照臂时
    「agent 完成率 X」这句话没有任何东西可比——它既不是固定管线的分，也不是随机猜的分。
    走的是生产那条 `services/generation/answer.py:answer()`（与 `api/chat.py` 的固定通路同一个
    入口，不是本文件另搭的简化版），拿 `world.kb.id` 限定检索范围，`kb_ids` 之外一切口径
    与图那一臂同源。

    两格**刻意不做**，都记在这里而不是留人猜：
    ① **不跑 `_refuse_to_mistake_the_gauge_for_the_system`**——那三通判的是「决策桩有没有被
    跑到」，这一臂压根没有决策桩，`stream` 一次没开在这里是合法读数（零证据时那条链也会走
    早退分支，与图那一支恰好同族）；
    ② **不带注入故障**——`FAULT_BY_TASK` 注的是**工具**那一跳，这条链没有那一跳，
    于是族 ⑤ 那三道在固定臂上恒落 `wrong_outcome`（它们的期望是「带来源的降级」而它压根没有
    工具可挂）。注意那一格在报表上**是**一个真计数而不是 None（`wrong_outcome_tasks` 两臂同定义）
    ——NA 掉的是工具与跳数那两族。所以抄表时要连着这句抄：**「固定管线在注入题上失败」不是回归，
    是这一臂答不了那一格**。省掉这句，那张对照表就会把「没有通路」印成「做得更差」。
    """
    task_obj = task_by_key(task) if isinstance(task, str) else task
    answer = run_answer(
        task_obj.turns[0],
        session=world.session,
        index=KeywordIndex(world),
        embedder=StubEmbedder(spec=_embedding_spec(settings)),
        chat=chat,
        profile=profile_of(settings),
        principal_view=principal_view_of(world),
        tenant_id=world.tenant.id,
        config=_config(settings),
        # 两个旋钮各自传同一个值对象，口径与 `api/chat.py` 固定通路一致（`answer.py` 口径 4）：
        # 合成一个形参，「把 embedding 的重试调小」会顺手改掉生成的重试。
        retry=read_retry_policy_from_settings(settings),
        embed_retry=read_retry_policy_from_settings(settings),
        timeout=timeout_policy_from_settings(settings),
        reranker=identity_reranker(),
        kb_ids=(world.kb.id,),
    )
    return build_fixed_record(task_obj, answer), answer


def _embedding_spec(settings: Settings) -> EmbeddingSpec:
    """dim 用替身档那枚而不是 `settings.embedding_dim`。

    本世界的向量压根是假的，而 `EmbeddingSpec.dim` 与 `RetrievalConfig.expected_vector_dim`
    必须同源——跟着 Settings 走就会让「配置里写 1024」在替身档当场把检索判死。
    模型名跟着 Settings：它不进任何判据，但会进 `chunk.embedding_model` 那一列的读数。
    """
    return EmbeddingSpec(
        model=settings.embedding_model,
        dim=DIM,
        batch_size=BATCH_SIZE,
        timeout_seconds=EMBED_TIMEOUT_SECONDS,
    )
