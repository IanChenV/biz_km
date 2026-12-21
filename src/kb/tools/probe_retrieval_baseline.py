"""真嵌入 + 真语料的检索基线探针：**手工跑**，一次烧几十次 embedding 调用。

路线图上「阶段 1 任务 1」要的那组数字今天不存在，原因不是缺算子（`evaluation/metrics.py`
四个指标已实现、`tests/test_eval_golden.py` 已在钉它们），而是**唯一的评测通路用的是
`StubEmbedder`**——它的向量全部共线，dense 路与问句内容无关，于是那张表里的 recall 恒 1.0、
`dense_hits` 只反映「该身份可见的行数」。换掉 embedder 是把这套尺子接到真语义空间上的动作，
而它必须与金标闸**并存**：金标的价值正是确定性、可离线、炸了就是回归；本探针的价值是
「线上那套语义空间实际召得回什么」。两条链共用同一批算子与同一份期望集粒度。

五条会写错的口径：

1. **一次只换掉一个变量**。本探针与金标闸的差只有两处：embedder 换成 `BailianEmbedder`、
   语料换成 `evaluation/policies/` 那十篇真文档。数据库仍是 SQLite、索引仍是 Milvus Lite、
   重排器仍是恒等的、四个算法常数仍留模块默认、`profile` 仍传 `None`。多换一样，
   「基线低」就有第二种解释，而那正是这一格最不该产出的东西。真 MySQL / 真 RustFS /
   真 Milvus standalone 那一档**不在这里**（整链的前置是另一族，见 `rules/evaluation.md`）。
   **唯一被允许动的常数是候选窗**（`run_probe(config=…)`）：动它就是换了第二个变量，
   所以它必须由 `dataclasses.replace(from_settings(settings), …)` 派生而不是裸构造
   （裸的会把集合名与语义空间钉选一起换成默认值，症状是「每条用例都跑挂」而不是「你换了集合」），
   且报告头要印出那一轮实际用掉的宽度——判定吃的那个数与那几十次 RPC 发的必须是同一个。
2. **世界是一次性的，不碰任何既有库与既有集合**。SQLite 与 Lite 文件都落在临时目录里，
   探针因此永远碰不到 `./data/milvus_kb.db`；只有 `MILVUS_URI` 非空（真服务端）时才复用后端，
   且那时**必须**显式给一个集合名，并且那个集合**必须是空的**，否则拒绝启动（退 2）。
   理由是静默的：往别人用过的集合里灌同一批 `chunk_id`，检索会召回到上一轮残留的行，
   读数看着完全正常，而没人会再去看集合名。`--collection` 同时注入 Settings，所以
   `RetrievalConfig.from_settings` 与真正建出来的集合不会是两个字。
3. **凭据只从进程环境读，且不读 `.env`**（`Settings(_env_file=None)`，与 `probe_embeddings.py`
   同一口径）。报告里只有坐标、计数、指标、指纹——没有正文、没有上游原文、没有 key。
   逐用例的失败只记 `type(exc).__name__` 与 `FailureKind`：`str(exc)` 在 SDK 客户端 repr 里
   可能带 key，而这份报告是要贴进台账的。代价是偶尔得再跑一发才看清原文，这是刻意的那一侧。
4. **两档身份，不是三档**。`policy_corpus` 那十篇的适用范围全是「全体员工」，造不出
   「staff 看得到而 staff-b 看不到」的格，所以这里只有 `staff`（有权）与 `blind`（无权）两档。
   `_identity_tiers()` 在语料一侧冒出第三个 `asks_as` 时**当场抛**而不是把它塞进某一档——
   第三档需要的是**另一批语料**，理由记在 `docs/progress/p8-round1.md` 的格 4。
5. **降级码逐格记账，不并进 `error`**。`retrieve_by_text` 交回的 `DegradedReason` 说的是
   「这一格换了一把尺子」，与「这一格压根没跑」是两个动作；两者在报告里也各成一截尾巴。

`print` 在 `tools/` 是允许的（CLI 脚本，不是可测内核）。脚本**只写自己那笔临时文件**，
默认退出即删（`--keep-scratch` 留着查），不改配置、不写文档。
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType, TracebackType
from typing import Any, BinaryIO

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from ..core.config import Settings
from ..db.base import Base
from ..db.models import (
    Chunk,
    Department,
    Document,
    DocumentVersion,
    KnowledgeBase,
    Tenant,
    User,
)
from ..db.models.enums import AclLevel
from ..evaluation import EvalCase, EvalDataset
from ..evaluation.policy_corpus import (
    POLICY_BLIND_BLUEPRINTS,
    POLICY_BLUEPRINTS,
    POLICY_DOC_VERSIONS,
    POLICY_STAFF_BLUEPRINTS,
    PolicyDoc,
    build_policy_dataset,
    corpus_fingerprint,
    load_policy_docs,
)
from ..llm.embeddings import BailianEmbedder
from ..llm.rerank import RerankHit
from ..llm.wiring import (
    embedding_retry_policy_from_settings,
    embedding_spec_from_settings,
    read_retry_policy_from_settings,
)
from ..services.acl import materialize_document_acl
from ..services.chunking import ChunkConfig, chunk_document
from ..services.indexing import (
    ChunkWriteTarget,
    VectorWriteTarget,
    vectorize_version,
    write_chunks,
)
from ..services.parsing import ParseLimits, digest_document, parse_document
from ..services.retrieval import retrieve_by_text
from ..services.retrieval.config import RetrievalConfig
from ..services.retrieval.principals import principals_for_user
from ..services.storage import ObjectNotFoundError, ensure_bucket, load_ir, store_ir
from ..vectorstore import client as vc
from .retrieval_baseline_read import (
    TIER_BLIND,
    TIER_STAFF,
    CaseReading,
    Verdict,
    WorldFacts,
    exit_code_for,
    judge,
    report_lines,
)

__all__ = ["main", "run_probe"]

#: 必须显式加这个旗标。缺它就直接退 2，一个上游调用都不发。
CONFIRM_FLAG = "--run"

#: 后端标签进报告头。两档的数**不许互抄**：Lite 的 BM25 IDF 只在 segment 内统计，
#: 服务端不是（`CLAUDE.md` 已记），所以同一份语料在两侧可以给出不同的分。
BACKEND_LITE = "milvus-lite"
BACKEND_SERVER = "milvus-server"

#: 一次性目录的前缀；`--keep-scratch` 时人要去这个前缀下找。目录里的两个文件名也是常量，
#: 因为 `run_probe` 与 `_prepare` 分别在两处拼它们——写歪一处就是「报告说种了，其实库是空的」。
SCRATCH_PREFIX = "kb-retrieval-baseline-"
SQLITE_FILE = "baseline.db"
LITE_FILE = "milvus.db"

#: 报告时间戳的格式。**带时区**：这批数要贴进台账并与别的轮次比，无时区的「今天 10:30」
#: 在跨机对照时是废的。时钟取 UTC 而不是本地，理由同一条。
STAMP_FORMAT = "%Y-%m-%d %H:%M:%S UTC"

#: 世界内的固定坐标。一次性库里 `slug` 叫什么都不影响判定，但写成常量而不是拼墙上时间，
#: 是为了让「同一份语料两次种出形状相同的世界」这件事可读、可比。
TENANT_SLUG = "baseline"
TENANT_NAME = "基线"
KB_SLUG = "policy"
KB_NAME = "政策语料"
OWNER_USERNAME = "owner-baseline"
#: 每个身份一个提问者；用户名由身份名拼出来（`staff` → `asker-staff`）。
ASKER_PREFIX = "asker-"
#: 平铺部门的名字。写成常量而不是拼身份名：`department.name` 会进主体串的显示，
#: 拼出来的那个会在换身份名时跟着变，而这不是任何人想要的不稳定性。
DEPT_STAFF = "policy-eligible"
DEPT_BLIND = "policy-outside"

#: 只有这两类失败说明「上游对这个请求形状说了不行」（承 `probe_embeddings.py` 第 2 条）。
#: 其余异常同样记账，但前缀不同——把 401 写成「被拒」会让人去改请求形状而不是改凭据。
_REJECTING_KINDS: frozenset[str] = frozenset({"bad_request", "context_too_long"})

#: 沿 `__cause__` / `__context__` 找状态码的层数上限。与 `llm/classify` 同一取舍：
#: 防异常环，且不假装无限。
_MAX_CAUSE_DEPTH = 5


class ProbePrerequisiteError(RuntimeError):
    """前置不齐（旗标、配置、凭据、语料、后端、集合非空）。一律退 **2**。"""


@dataclass(frozen=True, slots=True)
class SeededWorld:
    """种完之后的世界坐标。

    `resolver` 与 `pair_labels` 是「标注里的 `(文档键, 版本号)`」与「库内
    `(document_id, version_id)`」之间唯一的桥；`resolver` 解不出来的那一格，
    `build_policy_dataset` 会自己点名报错——本探针不重复那道检查。
    """

    tenant_id: int
    kb_id: int
    asker_ids: Mapping[str, int]
    resolver: Mapping[tuple[str, int], tuple[int, int]]
    pair_labels: Mapping[tuple[int, int], str]
    db_chunks: int
    indexed_rows: int


@dataclass(slots=True)
class SeedOutcome:
    """一次种世界的结果。

    `notes` 非空即「上游或链路在种索引阶段说过不行」，整轮交不出基线。刻意**不**在这里区分
    「拒了」与「坏了」再交两个字段：两样都进 `WorldFacts.rejections`，前缀已写明是哪一步、
    哪一类，判定表只看「有没有」。分两格会逼 `judge` 为两种上游坏法写两条分支，
    而动作是同一个——重跑并读那一行前缀。
    """

    world: SeededWorld | None = None
    notes: list[str] = field(default_factory=list)


def build_context(**overrides: object) -> Settings:
    """探针的配置口径：进程环境变量优先，且**不读 `.env`**（第 3 条）。

    写成模块里随处可见的 `get_settings()` 会静默读 `.env`——于是「这批数对应哪把 key、
    打在哪个集合」重新变成猜的，而那正是台账要钉住的两件事。
    """
    values: dict[str, Any] = {"_env_file": None, **overrides}
    return Settings(**values)


def _identity_tiers() -> Mapping[str, str]:
    """语料侧身份 → 报告档位。**两张表各自只允许一个 `asks_as`**，否则当场抛。

    放宽成「多枚都算 staff」会让第三档静默并进第一档的均值里，而报告照旧只交四个数——
    那是本探针最贵的一种错（它交的是基线，不是 pass/fail）。
    """
    staff = {item.asks_as for item in POLICY_STAFF_BLUEPRINTS}
    blind = {item.asks_as for item in POLICY_BLIND_BLUEPRINTS}
    if len(staff) != 1 or len(blind) != 1:
        raise ProbePrerequisiteError(
            f"两档模型的前提被语料改动打破：staff 侧 {sorted(staff)}、blind 侧 {sorted(blind)}。"
            "补一档要先决定它的世界形状怎么造（见模块 docstring 第 4 条），不是在报告里多一行"
        )
    clash = staff & blind
    if clash:
        raise ProbePrerequisiteError(f"同一身份同时出现在有权与无权两张表里：{sorted(clash)}")
    table: dict[str, str] = {next(iter(staff)): TIER_STAFF, next(iter(blind)): TIER_BLIND}
    return MappingProxyType(table)


_IDENTITY_TIERS: Mapping[str, str] = _identity_tiers()

#: `case_id → asks_as`。从蓝图表派生，**不写死**：写死的那一份会在补题之后继续说「这一条没跑」。
#: 两张表的 case_id 互不相同（负档带 `-blind` 后缀），重了就下面这个字典静默丢一条，
#: 所以条数在这里对一次拍。
_IDENTITY_BY_CASE: Mapping[str, str] = MappingProxyType(
    {item.case_id: item.asks_as for item in POLICY_BLUEPRINTS}
)
if len(_IDENTITY_BY_CASE) != len(POLICY_BLUEPRINTS):
    msg = f"蓝图表里有重名 case_id：{len(POLICY_BLUEPRINTS)} 条折成 {len(_IDENTITY_BY_CASE)} 条"
    raise ProbePrerequisiteError(msg)


def tier_for(asks_as: str) -> str:
    """语料侧身份 → 报告档位。**未登记的身份当场抛**，不回落任何一档。

    回落会把「新加的那一档没进报告」读成「这一档没数据」，而实际是它压根没跑。
    """
    tier = _IDENTITY_TIERS.get(asks_as)
    if tier is None:
        known = "、".join(f"{key}→{value}" for key, value in sorted(_IDENTITY_TIERS.items()))
        raise ProbePrerequisiteError(f"身份 {asks_as!r} 不在探针登记的两档里（现量：{known}）")
    return tier


def identity_for_case(case_id: str) -> str:
    """用例 id → 语料侧身份。不在蓝图表里的 id **抛**，不默认 `staff`。"""
    asks_as = _IDENTITY_BY_CASE.get(case_id)
    if asks_as is None:
        raise ProbePrerequisiteError(f"用例 {case_id!r} 不在两张蓝图表里——数据集与标注分叉了")
    return asks_as


class _IdentityReranker:
    """恒等重排：只为让链路走通且**不产生降级码**。

    `reranker=None` 会让每次检索带 `rerank_unavailable`，那个码渗进读数，就把「重排坏了」
    读成基线特征。截断归检索层的 `rerank_visible`，所以这里不看 `query` 也不看 `top_n`。
    分数按名次递减：全 1.0 会让上层的同分次序变成「取决于实现」，而那是另一种不可复现。
    真重排那一档**不在本探针射程内**（换了它就是两个变量同时动，第 1 条）。
    """

    def rerank(
        self, *, query: str, documents: tuple[str, ...], top_n: int
    ) -> tuple[RerankHit, ...]:
        del query, top_n
        return tuple(
            RerankHit(index=index, score=1.0 - index / 100.0) for index in range(len(documents))
        )


class _MemoryResponse:
    """`ObjectResponse` 协议的最小内存实现（`read` / `close` / `release_conn` / `with`）。"""

    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def close(self) -> None:
        return None

    def release_conn(self) -> None:
        return None

    def __enter__(self) -> _MemoryResponse:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        exc_tb: TracebackType | None,
        /,
    ) -> bool | None:
        self.close()
        return None


class _MemoryStorage:
    """IR 桶的内存替身。

    **为什么不是真 RustFS**：这一格量的是「真向量在真语料上召得回什么」，对象存储只是
    IR 往返的容器，与指标无关；接真桶多一枚前置而不多一条证据。走的是**生产的网关函数**
    （`ensure_bucket` / `store_ir` / `load_ir`）而不是自拼读写，所以「分块吃回读出来的 IR」
    这条接缝仍然是真的——`parsing.node_lines` 那句「正文渲染只允许走 node_lines」在内存对象上
    永远成立，绕一圈摘要才验得到。方法名与参数名与 `ObjectStorage` 协议逐一对齐，
    否则 mypy 不认它是实现。
    """

    def __init__(self) -> None:
        self._objects: dict[tuple[str, str], bytes] = {}
        self._buckets: set[str] = set()

    def bucket_exists(self, bucket_name: str) -> bool:
        return bucket_name in self._buckets

    def make_bucket(self, bucket_name: str) -> None:
        self._buckets.add(bucket_name)

    def put_object(
        self,
        bucket_name: str,
        object_name: str,
        data: BinaryIO,
        length: int,
        content_type: str = "application/octet-stream",
    ) -> Any:
        del content_type
        payload = data.read()
        # 长度不符在写侧就拦：网关把 `length` 交给 SDK 做流控，替身少了这一查就等于允许
        # 「实际写了 100 字节却记 50」这种只在真 S3 上才暴露的形状错误
        if len(payload) != length:
            raise ValueError(f"put_object 长度不符：声明 {length} 字节，收到 {len(payload)} 字节")
        self._objects[(bucket_name, object_name)] = payload

    def get_object(self, bucket_name: str, object_name: str) -> _MemoryResponse:
        payload = self._objects.get((bucket_name, object_name))
        if payload is None:
            raise ObjectNotFoundError("对象不存在")
        return _MemoryResponse(payload)

    def remove_object(self, bucket_name: str, object_name: str) -> None:
        self._objects.pop((bucket_name, object_name), None)


def open_scratch_engine(url: str) -> Engine:
    """文件 SQLite + 开外键 + 建表。

    开 `foreign_keys` 是金标那侧的同一选择（差别是那边没开，见 `rules/evaluation.md`
    「两档的 FK 语义不是同一套」——这里开是因为本探针要**真删**吗？不是：本探针不删行。
    开它是因为 `write_chunks` 与 `materialize_document_acl` 的身份列必须真被数据库拦住，
    否则「坐标写歪」这一族会静默进表并在检索里变成查不到）。

    **必须文件库**而不是 `sqlite://`：内存库随连接关闭即销毁，种子那一段提交完就没了。
    顶层那批 `from ..db.models import ...` 已经把全部映射登记进 `Base.metadata`
    （现量 21 张表），所以这里不需要第二处 import 动作。
    """
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    return engine


def build_embedder(settings: Settings, *, transport: Any | None = None) -> BailianEmbedder:
    """真向量通路：与 worker 完全同一构造口径，注入缝只有传输层（`client=`）。

    `spec` 取 `embedding_spec_from_settings`——模型、维度、批大小、单次超时同源，
    于是「探针用的批口径」与「线上写的批口径」不会分叉。
    """
    return BailianEmbedder(
        api_key=settings.require_dashscope_key(),
        base_url=settings.dashscope_base_url,
        spec=embedding_spec_from_settings(settings),
        client=transport,
    )


def failure_note(exc: BaseException) -> str:
    """异常 → 一行短串。**只有类型名、`FailureKind` 与状态码**（第 3 条）。

    不拼 `str(exc)`：SDK 的客户端 repr 与部分上游 4xx 回显里带凭据或请求正文，
    而这条串会进报告。公开（不出 `__all__`，但不出私有名）是因为 `main` 的两条兜底也要用它，
    而那里同样不许打印原文。
    """
    kind = getattr(exc, "kind", None)
    note = type(exc).__name__
    if kind is not None:
        note = f"{note} kind={kind}"
    status = status_of(exc)
    return note if status is None else f"{note} status={status}"


def status_of(exc: BaseException) -> int | None:
    """沿 `__cause__` / `__context__` 找 HTTP 状态码。401 与 429 要能分开：前者查 key，后者等额度。

    两个来源都要认：openai 系挂在 `.status_code`，`httpx.HTTPStatusError` 只挂在
    `.response.status_code`（`llm/classify.py` 两类都认，这里同它）。只读前者会让第二种状态码
    在报告里变成 `status=None`，判别链在那一发上整个没读数。
    """
    current: BaseException | None = exc
    for _ in range(_MAX_CAUSE_DEPTH):
        if current is None:
            return None
        for holder in (current, getattr(current, "response", None)):
            status = getattr(holder, "status_code", None)
            if isinstance(status, int) and not isinstance(status, bool):
                return status
        current = current.__cause__ or current.__context__
    return None


def _seed_note(step: str, exc: BaseException) -> str:
    kind = getattr(exc, "kind", None)
    verb = "上游拒了" if str(kind) in _REJECTING_KINDS else "链路坏了"
    return f"{step}：{verb} {failure_note(exc)}"


def import_version(
    session: Session,
    storage: _MemoryStorage,
    settings: Settings,
    *,
    tenant: Tenant,
    document: Document,
    version_no: int,
    doc: PolicyDoc,
) -> DocumentVersion:
    """一篇文档的一版走完「解析 → IR 落桶 → **回读** → 分块 → 写 chunk 行」。

    与金标种子同一条次序，且同样**不手写任何一行 `Chunk`**：这一格要的是生产链跑出来的块，
    手写块会让基线退化成自己造给自己测的装置。
    """
    version = DocumentVersion(tenant_id=tenant.id, document_id=document.id, version_no=version_no)
    session.add(version)
    session.flush()

    parsed = parse_document(
        doc.text.encode("utf-8"),
        file_name=doc.filename,
        mime_type="text/markdown",
        limits=ParseLimits.from_settings(settings),
    )
    digest = digest_document(parsed)
    bucket = settings.s3_bucket
    ensure_bucket(storage, bucket=bucket)
    location = store_ir(
        storage,
        digest=digest,
        bucket=bucket,
        tenant_id=tenant.id,
        document_id=document.id,
        version_id=version.id,
    )
    version.ir_bucket = location.bucket
    version.ir_object_key = location.object_key
    version.ir_sha256 = location.sha256
    version.ir_size_bytes = location.size_bytes
    version.content_sha256 = digest.content_sha256
    version.parser = parsed.parser
    version.parser_version = parsed.parser_version
    session.flush()

    config = ChunkConfig.from_settings(settings)
    plan = chunk_document(load_ir(storage, location), config)
    write_chunks(
        session,
        plan,
        ChunkWriteTarget(
            tenant_id=tenant.id,
            document_id=document.id,
            version_id=version.id,
            embedding_model=settings.embedding_model,
            is_active=False,
        ),
        config.digest(),
    )
    return version


def seed_world(
    settings: Settings,
    session: Session,
    client: Any,
    embedder: BailianEmbedder,
    docs: Sequence[PolicyDoc],
    *,
    clock: datetime,
) -> SeedOutcome:
    """把语料逐版种进一次性世界：物化 ACL 后真 embed 进索引，再激活现行版。

    两档身份各一个**平铺**部门：有权那一档的部门就是文档归口部门（owner 也在这里），
    无权档的部门里只有一个提问者。平铺就够——`principals._department_ids` 无条件并入 seeds，
    所以不写 `department_closure` 行也展开得开（金标同一取舍）。

    任一版本失败就**停下来交空世界 + notes**：继续跑会把「少种了三篇」的世界读成「基线低」。
    `session.rollback()` 是必须的——半截的 chunk 行配上空的 `document_acl` 是一个自洽性
    比空世界更坏的状态（检索会召回到没有主体集的行，而那是本探针最想挡的假读数）。
    """
    storage = _MemoryStorage()
    tenant = Tenant(name=TENANT_NAME, slug=TENANT_SLUG)
    session.add(tenant)
    session.flush()
    kb = KnowledgeBase(tenant_id=tenant.id, name=KB_NAME, slug=KB_SLUG)
    session.add(kb)
    session.flush()

    # 每个 `asks_as` 一个部门，部门名由**档位**决定而不是由身份名拼（第 4 条口径的连带）
    depts: dict[str, Department] = {}
    for identity in sorted(_IDENTITY_TIERS):
        name = DEPT_STAFF if _IDENTITY_TIERS[identity] == TIER_STAFF else DEPT_BLIND
        depts[identity] = _make_department(session, tenant, name)
    staff_identity = next(key for key, value in _IDENTITY_TIERS.items() if value == TIER_STAFF)
    owner_dept = depts[staff_identity]
    owner = _make_user(session, tenant, OWNER_USERNAME, primary_dept_id=owner_dept.id)
    askers = {
        # 每档两个用户里的「问的人」那一位：只有 owner 的话，「看得见」可能来自
        # `user:<owner>` 那一支，档位基线那条支路就没被任何一条用例走过（金标同一条理由）
        identity: _make_user(
            session, tenant, f"{ASKER_PREFIX}{identity}", primary_dept_id=depts[identity].id
        ).id
        for identity in sorted(_IDENTITY_TIERS)
    }

    resolver: dict[tuple[str, int], tuple[int, int]] = {}
    pair_labels: dict[tuple[int, int], str] = {}
    embed_retry = embedding_retry_policy_from_settings(settings)

    for doc in docs:
        document = Document(
            tenant_id=tenant.id,
            kb_id=kb.id,
            title=doc.title,
            acl_level=AclLevel.DEPARTMENT.value,
            created_by=owner.id,
            owner_dept_id=owner_dept.id,
        )
        session.add(document)
        session.flush()
        try:
            for version_no in range(1, POLICY_DOC_VERSIONS[doc.key] + 1):
                version = import_version(
                    session,
                    storage,
                    settings,
                    tenant=tenant,
                    document=document,
                    version_no=version_no,
                    doc=doc,
                )
                materialize_document_acl(
                    session, tenant_id=tenant.id, document_id=document.id, now=clock
                )
                vectorize_version(
                    session,
                    client,
                    target=VectorWriteTarget(
                        tenant_id=tenant.id,
                        document_id=document.id,
                        version_id=version.id,
                        collection=settings.milvus_collection,
                        embedding_model=settings.embedding_model,
                        embedding_dim=settings.embedding_dim,
                    ),
                    embedder=embedder,
                    now=clock,
                    retry=embed_retry,
                )
                # 「向量算完了」与「这一版对外生效」是两件事，`vectorize_version` 不碰它。
                # 不激活 ⇒ 每次检索的候选全被引用侧的 VERSION_INACTIVE 拦掉，基线会假成 0。
                version.is_active = True
                resolver[(doc.key, version_no)] = (document.id, version.id)
                pair_labels[(document.id, version.id)] = doc.key
        except Exception as exc:  # 种到第几篇失败必须交出来，不能半截当真世界
            session.rollback()
            return SeedOutcome(notes=[_seed_note(f"种索引 {doc.key}", exc)])

    session.commit()
    db_chunks = int(
        session.execute(
            select(func.count()).select_from(Chunk).where(Chunk.tenant_id == tenant.id)
        ).scalar_one()
    )
    # 规矩 12：落库块数与索引回读行数**是两个数**，合成一格就放弃了本探针唯一顺带验到的交叉计数
    indexed_rows = vc.count_chunks(
        client, collection=settings.milvus_collection, tenant_id=tenant.id
    )
    return SeedOutcome(
        world=SeededWorld(
            tenant_id=tenant.id,
            kb_id=kb.id,
            asker_ids=MappingProxyType(dict(askers)),
            resolver=MappingProxyType(dict(resolver)),
            pair_labels=MappingProxyType(dict(pair_labels)),
            db_chunks=db_chunks,
            indexed_rows=indexed_rows,
        )
    )


def _make_department(session: Session, tenant: Tenant, name: str) -> Department:
    department = Department(tenant_id=tenant.id, name=name, parent_id=None, level=1)
    session.add(department)
    session.flush()
    return department


def _make_user(session: Session, tenant: Tenant, username: str, *, primary_dept_id: int) -> User:
    user = User(tenant_id=tenant.id, username=username, primary_dept_id=primary_dept_id)
    session.add(user)
    session.flush()
    return user


def read_case(
    settings: Settings,
    session: Session,
    client: Any,
    embedder: BailianEmbedder,
    world: SeededWorld,
    case: EvalCase,
    *,
    identity: str,
    config: RetrievalConfig | None = None,
) -> CaseReading:
    """一条用例一次检索，折成 `CaseReading`。异常进 `error` 而不外抛。

    外抛会让一条问句决定整轮的存亡；而「这一格跑挂了」与「这一格召不回」是两种读数，
    前者作废结论、后者是数据（判定表分开看它们）。

    `config` 是**候选窗的显式覆盖**：留空走 `RetrievalConfig.from_settings`，即生产的默认排序口径。
    评测收窄窗口时它必须一路传到这一次 RPC，而不是只改报告头上那个数——那两者相差一整档，
    只有前者才是读数（`retrieval_baseline_read` 口径 6）。
    """
    common: dict[str, Any] = {
        "case_id": case.case_id,
        "tier": tier_for(identity),
        "k": case.k,
        "expected": case.expected,
        "forbidden": case.forbidden,
        "control": case.positive_control,
    }
    cfg = config if config is not None else RetrievalConfig.from_settings(settings)
    try:
        result = retrieve_by_text(
            client,
            embedder=embedder,
            retry=read_retry_policy_from_settings(settings),
            text=case.question,
            tenant_id=world.tenant_id,
            principal_view=principals_for_user(
                session, tenant_id=world.tenant_id, user_id=world.asker_ids[identity]
            ),
            config=cfg,
            # 档位不传 ⇒ 按全局默认发 RPC，与金标同一契约：评测口径不该由探针替每个库决定
            profile=None,
            reranker=_IdentityReranker(),
            kb_ids=(world.kb_id,),
        )
    except Exception as exc:  # 单条问句的失败是读数，不是整轮崩溃
        return CaseReading(**common, error=failure_note(exc))
    return CaseReading(
        **common,
        recalled=_recalled_pairs(result),
        dense_hits=result.dense_hits,
        sparse_hits=result.sparse_hits,
        fused_candidates=result.fused_candidates,
        acl_dropped=result.acl_dropped,
        degraded=tuple(str(getattr(code, "value", code)) for code in result.degraded),
    )


def _recalled_pairs(result: Any) -> tuple[tuple[int, int], ...]:
    """交付次序上的版本对。**缺坐标当场抛**，不让 `None` 流进指标。

    拿 `None` 比期望集是「永不相等且零报错」，整张表的 recall 会静默变 0.0——金标那边
    同一条理由。抛出去会落进 `read_case` 的 `except`，于是这一格记成「跑挂」而不是「零召回」，
    那正是想要的分派。
    """
    pairs: list[tuple[int, int]] = []
    for chunk in result.chunks:
        if chunk.document_id is None or chunk.version_id is None:
            raise AssertionError(
                f"交付行 chunk_id={chunk.chunk_id} 没带版本坐标——索引的 output_fields 少了列"
            )
        pairs.append((chunk.document_id, chunk.version_id))
    return tuple(pairs)


def collection_is_occupied(client: Any, *, collection: str) -> bool:
    """集合里**已有任何租户的行**吗。探针写进去之前要求答案为否（第 2 条）。

    用 `chunk_id >= 0` 这个恒真谓词而不是租户谓词：要挡的正是「别的租户/别的轮次留下的行」，
    按租户数就会把它们当成空集。`limit=1` 让它在别人真有几百万行的集合上也只花一次 RPC。
    显式 `Strong`：这里读的是「别人刚写进去的东西」，弱档会把一个非空集合读成空的，
    于是探针在同一个集合上再灌一遍——那正是它要挡的那件事。
    """
    if not client.has_collection(collection_name=collection):
        return False
    rows = client.query(
        collection_name=collection,
        filter="chunk_id >= 0",
        output_fields=["chunk_id"],
        limit=1,
        consistency_level=vc.CONSISTENCY_LEVEL,
    )
    return bool(list(rows)[:1])


def run_probe(
    settings: Settings,
    *,
    scratch_root: Path,
    client: Any,
    transport: Any | None = None,
    docs: Sequence[PolicyDoc] | None = None,
    config: RetrievalConfig | None = None,
) -> tuple[tuple[str, ...], Verdict]:
    """跑一整轮，交（报告行, 判定）。退出码由调用方从判定折出来。

    `transport` 是上游传输层的注入缝（与 `probe_embeddings.py` 同一形状）；`client` 由调用方
    开并传进来，**不在这里开第二个 Lite 客户端**——同一个进程里对同一个 Lite 文件建两个
    `MilvusClient` 的行为没有验过，而这一轮的结论要建在它上面。
    `docs` 让离线用例能喂一份自造语料跑判定表，不是给运维的后门。
    `config` 是**候选窗那一档**：留空走全局口径，传值即评测档收窄。它同时喂给每一次检索与
    `WorldFacts`，所以报告头上那个覆盖率与那几十次 RPC 用的是同一个数。
    """
    corpus = tuple(load_policy_docs() if docs is None else docs)
    if not corpus:
        raise ProbePrerequisiteError("语料为空——没有文档的世界测不了检索")
    cfg = config if config is not None else RetrievalConfig.from_settings(settings)
    fingerprint = corpus_fingerprint(corpus)
    clock = datetime.now(UTC).replace(tzinfo=None)

    engine = open_scratch_engine(f"sqlite:///{scratch_root / SQLITE_FILE}")
    session = Session(engine)
    rows: list[CaseReading] = []
    dataset: EvalDataset | None = None
    try:
        outcome = seed_world(
            settings,
            session,
            client,
            build_embedder(settings, transport=transport),
            corpus,
            clock=clock,
        )
        notes = list(outcome.notes)
        world = outcome.world
        if world is not None:
            dataset = build_policy_dataset(dict(world.resolver))
            embedder = build_embedder(settings, transport=transport)
            for case in dataset.cases:
                rows.append(
                    read_case(
                        settings,
                        session,
                        client,
                        embedder,
                        world,
                        case,
                        identity=identity_for_case(case.case_id),
                        config=cfg,
                    )
                )
        facts = _facts(
            settings,
            clock=clock,
            corpus=corpus,
            dataset=dataset,
            world=world,
            notes=notes,
            fingerprint=fingerprint,
            candidate_width=cfg.candidate_width,
        )
        verdict = judge(rows, facts)
        labels = dict(world.pair_labels) if world is not None else {}
        return report_lines(rows, facts, verdict, pair_labels=labels), verdict
    finally:
        session.close()
        engine.dispose()


def _facts(
    settings: Settings,
    *,
    clock: datetime,
    corpus: Sequence[PolicyDoc],
    dataset: EvalDataset | None,
    world: SeededWorld | None,
    notes: Sequence[str],
    fingerprint: str,
    candidate_width: int,
) -> WorldFacts:
    """把世界的账目折成 `WorldFacts`。

    `docs` 取**加载到的语料篇数**而不是种成功的版本数：世界没种成时 `WorldFacts` 仍然要能
    构造（它的 `docs >= 1` 说的是「这份报告在量哪套东西」），而 notes 已经会把这一轮判成
    `rejected`。把两件事混成一格会让「没种成」变成构造期异常，交不出一份能贴进台账的报告。

    `candidate_width` 由调用方从**这一轮真的传下去的那份 config** 里取，不在这里重算
    `RetrievalConfig.from_settings`：评测档收窄窗口时，报告头上那个数必须是检索实际吃掉的宽度，
    重新从 settings 推一遍会让「覆盖 6%」这行字与那次 RPC 无关——而它是唯一的分辨力前置判据。
    """
    backend = BACKEND_LITE if settings.use_milvus_lite else BACKEND_SERVER
    return WorldFacts(
        stamp=clock.strftime(STAMP_FORMAT),
        backend=backend,
        collection=settings.milvus_collection,
        embedding_model=settings.embedding_model,
        embedding_dim=settings.embedding_dim,
        docs=len(corpus),
        chunks=0 if world is None else world.db_chunks,
        indexed_rows=0 if world is None else world.indexed_rows,
        candidate_width=candidate_width,
        declared_cases=len(dataset.cases) if dataset is not None else len(POLICY_BLUEPRINTS),
        indexable_pairs=frozenset() if world is None else frozenset(world.resolver.values()),
        corpus_sha=fingerprint,
        dataset_sha="" if dataset is None else dataset.dataset_sha256,
        rejections=tuple(notes),
    )


@dataclass(frozen=True, slots=True)
class _Args:
    run: bool
    collection: str | None
    keep_scratch: bool


def _parse_args(argv: Sequence[str] | None) -> _Args:
    parser = argparse.ArgumentParser(
        prog="kb.tools.probe_retrieval_baseline",
        description="真嵌入 + 真语料的检索基线（一次烧几十次 embedding 调用，须显式加旗标）",
    )
    parser.add_argument(
        CONFIRM_FLAG,
        action="store_true",
        help="确认要打上游。不加它一个调用都不发（退 2）",
    )
    parser.add_argument(
        "--collection",
        default=None,
        help="集合名。留空=一次性 Lite 文件里的默认名；MILVUS_URI 非空时**必填且须为空集合**",
    )
    parser.add_argument(
        "--keep-scratch",
        action="store_true",
        help="保留临时目录（SQLite 库与 Lite 文件），供跑完再查",
    )
    parsed = parser.parse_args(argv)
    return _Args(
        run=bool(parsed.run),
        collection=str(parsed.collection) if parsed.collection else None,
        keep_scratch=bool(parsed.keep_scratch),
    )


def prepare(
    args: _Args,
) -> tuple[Settings, Path, Any]:
    """四道前置：配置 → 凭据 → 语料 → 后端与集合。交（Settings, 临时目录, 索引客户端）。

    次序承 `probe_first_token` 那条读数：裸 traceback 既不给人退 2 也不说该动哪个变量。
    临时目录**总是**建（SQLite 永远是一次性文件库），Lite 模式下再把 `milvus_lite_path`
    指进同一目录，于是「一次性」这件事只有一处需要清理。
    """
    overrides: dict[str, Any] = {}
    if args.collection:
        # init 参在 pydantic-settings 里优先级最高，所以 `--collection` 顶得过 `MILVUS_COLLECTION`
        overrides["milvus_collection"] = args.collection
    try:
        settings = build_context(**overrides)
    except Exception as exc:  # 配置无效要说人话，不要裸 traceback（规矩 23 同族）
        raise ProbePrerequisiteError(f"配置无效：{failure_note(exc)}") from exc
    try:
        settings.require_dashscope_key()
    except Exception as exc:
        raise ProbePrerequisiteError(
            f"缺凭据：{failure_note(exc)}（探针不读 .env，请把 DASHSCOPE_API_KEY 放进进程环境）"
        ) from exc

    try:
        corpus = load_policy_docs()
    except Exception as exc:
        raise ProbePrerequisiteError(f"语料不可用：{failure_note(exc)}") from exc
    if not corpus:
        raise ProbePrerequisiteError("语料目录里没有文档——这不是「没命中」，是没东西可测")

    root = Path(tempfile.mkdtemp(prefix=SCRATCH_PREFIX))
    if settings.use_milvus_lite:
        # Lite 的文件也换进临时目录：默认值 `./data/milvus_kb.db` 是**主索引**，
        # 在它上面跑探针等于把真向量灌进线上集合，而那正是第 2 条要挡的事
        settings = build_context(milvus_uri="", milvus_lite_path=str(root / LITE_FILE), **overrides)
    elif not args.collection:
        _drop_scratch(root)
        raise ProbePrerequisiteError(
            "MILVUS_URI 非空（真服务端）时必须显式给 --collection，且那个集合得是空的——"
            "把基线灌进线上集合是不可逆的"
        )

    client = vc.open_client(settings)
    try:
        if collection_is_occupied(client, collection=settings.milvus_collection):
            raise ProbePrerequisiteError(
                f"集合 {settings.milvus_collection} 里已有行——换一个空集合名（第 2 条）"
            )
    except ProbePrerequisiteError:
        _close(client)
        _drop_scratch(root)
        raise
    return settings, root, client


def _close(client: Any) -> None:
    """客户端关闭是尽力而为：Lite 与服务端的 `close` 语义没在同一处钉过，报错不该盖掉结论。"""
    closer = getattr(client, "close", None)
    if callable(closer):
        closer()


def _drop_scratch(root: Path) -> None:
    """清一次性目录，**清不干净要说出来**——那是 `ignore_errors=True` 的另一半。

    旗标本身必须留着：Lite 在 `close()` 之后仍可能有一次后台落盘，删到一半撞
    `Directory not empty` 时，让「清理」去掀掉已经算出来的结论是更坏的形状（探针的正文
    只住在 stdout）。但静默收下残留等于「每跑一次泄漏一份临时目录」这件事没人知道——
    三通真跑里有两通留下了 `<目录>/milvus.db/collections/<集合>` 的空壳（**成因未定**，
    一个只建集合再立刻删的最小复现本机清得干干净净，读数与判据在台账格 5）。
    """
    shutil.rmtree(root, ignore_errors=True)
    if root.exists():
        print(f"临时目录没清干净，残留在 {root}（不影响上面的结论；占盘请手工清）", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    """退 **0** 交出了一组可用的数；**1** 跑了但结论不成立；**2** 前置不齐。"""
    args = _parse_args(argv)
    if not args.run:
        print(
            f"未加 {CONFIRM_FLAG}：本探针会为每篇真文档逐版真调 embedding，"
            "并给每条用例发一次查询 embedding。一个调用都没发，退 2。",
            file=sys.stderr,
        )
        return 2

    try:
        settings, root, client = prepare(args)
    except ProbePrerequisiteError as exc:
        print(f"前置不齐：{exc}", file=sys.stderr)
        return 2

    try:
        lines, verdict = run_probe(settings, scratch_root=root, client=client)
    except ProbePrerequisiteError as exc:
        # 语料为空那一支会从 `run_probe` 里抛；它与「前置不齐」是同一个动作，不另开一档
        print(f"前置不齐：{exc}", file=sys.stderr)
        return 2
    finally:
        _close(client)
        if not args.keep_scratch:
            _drop_scratch(root)

    for line in lines:
        print(line)
    code = exit_code_for(verdict)
    print()
    print(f"退出码 {code}（结论：{verdict.outcome.value}）")
    if root is not None and args.keep_scratch:
        print(f"一次性目录留在 {root}（--keep-scratch）")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
