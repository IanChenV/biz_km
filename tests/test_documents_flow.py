"""串链（P6 第五轮 步 AD，**Lite 档**）：一篇真上传的文档，从回执走到引用，再被软删一次性冻结。

这条链此前从没在一次用例里跑完过。分段用例每一段都从「上一段把该给的都给好了」出发，
而三枚新读端（详情 / 列表 / 删除）与既有链路的关系恰好落在那个缝隙里：`GET /v1/documents`
读的 `document` 行由 `intake` 写、`GET /v1/documents/{id}` 读的档位列由四跳推、
`DELETE` 冻的作业由 `intake` 与三个 hop 分别排——**没有任何一枚端点被单独测过的那些事，
拼起来才是「导入一篇文档之后对外看得见」这句话**。步 AD 要的就是这个整体，所以链条
**一发用例走完，不拆成多条**（拆开等于把接缝重新塞回分段用例的那个缝隙）。

三发用例各钉一段，射程不重叠：

1. `test_the_chain_from_receipt_to_citation_freezes_all_four_faces_on_removal`——
   上传 → 四跳 → 列表 → 详情 → 召（正/负对照）→ 授权 → 引 → 软删。
2. `test_a_removal_mid_chain_freezes_the_pending_backlog_and_leaves_finished_rows_alone`——
   **冻结时点 (a)**：删除落在链路中段，仍 pending 的两行由 `discard_pending` 落 `rejected`，
   已 `succeeded` 那行逐字不改写，复跑领不到它而对照篇照样跑到激活。
3. `test_a_tombstone_landed_inside_a_hop_is_caught_before_the_next_hop_is_queued`——
   **冻结时点 (b)**：删除在那一跳**已 running 之后**落地，由下一跳入口那道软删判接住，
   下游不再出现新作业。两族留痕的分工在这里第一次同时可见：HTTP 侧写
   `document_deleted:`，worker 侧写 `JobDocumentDeletedError:`（规矩 10，顶替了就查不出
   该动排点还是动持有者）。

**三条纪律继承自 `test_mainline_lite.py`**，因为它们是「串链用例自己不心虚」的前提：

- 全程不手写 `Document` / `DocumentVersion` / `Chunk` / 索引行，只走公开入口。手写一行
  就等于把「这一行是谁写的」这个问题从被测面上摘掉，而它正是本轮要答的那一句。
- 每个负断言都有**同一次用例内**的正对照：召不回配「同事召得回」，领不到配「对照篇跑到激活」，
  引不出配「删前那发 `[1]` 回溯得到」。没有正对照的负断言恒真——它挡不住 worker 停了、
  集合空了、handler 装配坏了这三种完全不同的故障。
- 召回按 `(document_id, version_id)` **集合**断，不按次序：Lite 上 COSINE 与向量长度无关
  （`StubEmbedder` 的假向量都沿同一根轴 ⇒ 所有行同分），次序在替身级不是事实。

**本档只到替身级，且刻意不主张四件事**（真栈档 `test_documents_flow_server.py` 分开发言）：

- **撤销可见性等价**（规矩 13）：Lite 上没有那个约 0.2s 的窗口，「删完立刻召不回」在
  真服务端还有另一条一致性理由，这里量不到也证不了。
- **`FOR UPDATE` 的实际串行性**：SQLite 上它是 no-op。本档第 3 发证的是「删除事务与 handler
  真的能交错」（领取先提交、pysqlite 不为读语句开事务），**不是**「两个写者同时盯同一批
  pending 行时谁赢」——那只在真 InnoDB 上有意义。
- **答案质量**：只断 `[1]` 回溯得到那一篇、正文与 delta 拼接一致、全摘时不烧模型调用。
- **四跳的并发边界**：并发族已在第四轮单独量过（`docs/progress/p6-round4.md`），本轮零改动。

`COLLECTION` / 桶名 / 档位都不写字面量，一律从 `settings` 与 `BUCKET` 现取——串链跨八个入口，
任何一处硬编码漂了，红会落在「召回为空」这种完全指不到配置的地方。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
from documents_api_support import EXPECTED_FIELDS, auth
from documents_flow_support import (
    ANSWER_TEXT,
    DETAIL_KEYS,
    DROP_DOCUMENT_DELETED,
    FLOW_MD,
    FLOW_NAME,
    GRANT_CREATED,
    GRANT_KEYS,
    GRANT_REASON,
    HTTP_FREEZE_PREFIX,
    LIST_ELEMENT_KEYS,
    LIST_KEYS,
    META_KEYS,
    PEER_MD,
    PEER_NAME,
    PRINCIPAL_USER,
    QUERY,
    QUESTION,
    REFUSAL_ALL_DROPPED,
    REMOVAL_KEYS,
    WORKER_TOMBSTONE_PREFIX,
    chunk_count_of,
    document_pointer_of,
    drain,
    frame_of,
    frames_of,
    jobs_of,
    joined_deltas,
    statuses,
    succeeded_only,
    version_flags_of,
)
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.db.models.enums import JobKind, JobStatus, UserRole, VersionStatus
from kb.llm.policy import model_chain
from kb.llm.wiring import default_profile_from_settings, embedding_spec_from_settings
from kb.main import create_app
from kb.processes import worker
from kb.services.generation.outcome import PRODUCED_COLUMNS
from kb.services.storage import ensure_bucket
from kb.services.storage.s3 import build_ir_object_key
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.workers import JobHandler
from storage_fakes import BUCKET, _StubStorage
from stubs import ChatChunk, ChatStub, StubEmbedder, identity_reranker

pytest.importorskip("milvus_lite")
#: 缺 jieba 时建集合直接报错（不是静默退化成 standard 分词），跳过比让整文件一起红有信息量
pytest.importorskip("jieba", reason="Milvus Lite 的中文分词器需要 jieba")

# 三枚「对外契约的字面量」（授权请求体的 `user`、两族冻结留痕的前缀）住在
# `documents_flow_support`：真栈档要断同一批串，而它读到的是真 MySQL 的 `last_error` 列。


class _IrHookStorage(_StubStorage):
    """内存桶 + 一个「某个对象落桶时回调一次」的钩子。

    **挂在 `put_object` 而不是 `get_object`**，这是第 3 发用例的全部机关：`hop_parse` 的体内次序是
    「软删判定 → 读原件 → 解析 → 落 IR → 写版本七列 → 排 CHUNK」。挂在 `get_object` 上等于挂在
    **判定之前**，那一格已由 `tests/test_workers_tombstone.py` 钉住；挂在 IR 落桶上，才落在
    「判定已经跑过、下游还没排」那一段——而墓碑恰恰只有落在那一段才分得出是谁接住的它。

    一次性触发（先摘钩再回调）：`world.remove()` 自己会走一次对象存储吗？今天不会
    （`removal.py` 口径四不碰对象与索引），但一次性的写法让「以后加了回收站清理」也不会递归。
    """

    def __init__(self) -> None:
        super().__init__()
        self._armed_key = ""
        self._action: Callable[[], None] | None = None

    def arm(self, *, object_key: str, action: Callable[[], None]) -> None:
        """键名由调用方用 `build_ir_object_key` 现拼，不在这里硬写前缀。"""
        self._armed_key = object_key
        self._action = action

    def put_object(
        self,
        bucket_name: str,
        object_name: str,
        data: Any,
        length: int,
        content_type: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        result = super().put_object(
            bucket_name,
            object_name,
            data,
            length,
            content_type=content_type,
            metadata=metadata,
        )
        action = self._action if object_name == self._armed_key else None
        self._action = None
        if action is not None:
            action()
        return result


@dataclass(frozen=True, slots=True)
class FlowWorld:
    """一次用例的世界：文件库 + 内存桶 + Lite 索引 + 生产注册表 + 七个注入缝齐全的应用。

    `handlers` 与 `client` 共用同一条 DB 通路与同一个 `StubEmbedder`——后者是「召得回」的
    前提：写进去的向量与查询向量必须出自同一个假函数，否则两条通路各自的向量根本不落在
    同一个语义空间里，召回断言就退化成「Lite 碰巧给了行」。
    """

    client: TestClient
    factory: sessionmaker[Session]
    storage: _IrHookStorage
    handlers: Mapping[JobKind, JobHandler]
    chat: ChatStub
    index: Any
    tenant_id: int
    admin_id: int
    mate_id: int
    outsider_id: int
    kb_id: int
    collection_name: str

    # ------------------------------------------------------------- 对外八个入口
    # 每个方法只拼参数、不判结果：判定全留在用例里，夹具不替读者下结论。

    def as_user(self, user_id: int) -> dict[str, str]:
        return auth(self.tenant_id, user_id)

    def upload(self, body: str, name: str, *, as_id: int | None = None) -> Any:
        return self.client.post(
            "/v1/documents",
            headers=self.as_user(self.admin_id if as_id is None else as_id),
            files={"file": (name, body.encode("utf-8"), "text/markdown")},
            data={"kb_id": str(self.kb_id)},
        )

    def list_docs(self, *, as_id: int, kb_id: int | None = None) -> Any:
        params: dict[str, Any] = {} if kb_id is None else {"kb_id": kb_id}
        return self.client.get("/v1/documents", headers=self.as_user(as_id), params=params)

    def detail(self, document_id: int, *, as_id: int) -> Any:
        return self.client.get(f"/v1/documents/{document_id}", headers=self.as_user(as_id))

    def grant(self, document_id: int, *, user_id: int) -> Any:
        return self.client.post(
            f"/v1/documents/{document_id}/acl",
            headers=self.as_user(self.admin_id),
            json={
                "principal_type": PRINCIPAL_USER,
                "principal_id": user_id,
                "reason": GRANT_REASON,
            },
        )

    def search(self, *, as_id: int) -> Any:
        return self.client.post(
            "/v1/search",
            headers=self.as_user(as_id),
            json={"query": QUERY, "kb_ids": [self.kb_id]},
        )

    def ask(self, *, as_id: int) -> Any:
        return self.client.post(
            "/v1/chat/stream",
            headers=self.as_user(as_id),
            json={"question": QUESTION, "kb_ids": [self.kb_id]},
        )

    def remove(self, document_id: int) -> Any:
        return self.client.delete(
            f"/v1/documents/{document_id}", headers=self.as_user(self.admin_id)
        )

    # ------------------------------------------------------------------- 驱动器

    def drain(self, *, stop_after: int | None = None) -> list[tuple[str, str, int]]:
        return drain(self.factory, self.handlers, stop_after=stop_after)

    # ------------------------------------------------------------------- 库面读
    # 这一族全部转手给 `documents_flow_support`：窄读的形状（只取列 + 枚举走 CAST，规矩 11）
    # 在两档之间只许有一份。各抄一份迟早漂成「一份 CAST、一份整实体读」，而整实体读在两种引擎上
    # 是**两种坏法**（SQLite 抛裸 `LookupError`、真 MySQL 静默折成空串）——一份共用读件是不给
    # 那种漂移留缝口的唯一办法，判据本身仍然各写各的。

    def version_flags(self, version_id: int) -> tuple[bool, str]:
        return version_flags_of(self.factory, version_id)

    def document_pointer(self, document_id: int) -> tuple[int | None, Any]:
        return document_pointer_of(self.factory, document_id)

    def chunk_rows(self, document_id: int) -> int:
        return chunk_count_of(self.factory, document_id)

    def jobs(self, *, document_id: int | None = None) -> Any:
        return jobs_of(self.factory, document_id=document_id)

    def index_rows(self, *, document_id: int) -> list[dict[str, Any]]:
        """按文档级谓词直读索引，**不带**可见性与主体条件：要断的是「行还在不在」。

        `removal.py` 口径四说它不碰索引，而对外可见性的消失发生在引用层（`live_titles` 的
        `deleted_at IS NULL`）。这两件事只有同时读数才分得开——只看 `/v1/search` 空了，
        读起来跟「删了索引行」一模一样。
        """
        return self.index.query(
            self.collection_name,
            filter=f"document_id == {document_id}",
            output_fields=["chunk_id", "version_id", vs.PRINCIPALS_FIELD, "is_active"],
        )


@pytest.fixture(scope="module")
def settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    """一套真 Settings：Lite 后端 + 小分块预算 + 一个假上游凭据占位。

    三处偏离出厂默认各有各的理由：`chunk_max_tokens=48` 让 FLOW_MD 切得出**多块**（一块的文档
    会让「按文档有多行」「授权影响多行」这些断言全变恒真）；`milvus_uri=""` 是 Lite；
    `dashscope_api_key` 那串不是凭据而是占位——`worker.build_handlers` 里
    `settings.require_dashscope_key()` 是被顶掉的那个类的**实参**，照样求值，空值直接
    `RuntimeError`。真凭据不可能进 `make test`。
    """
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        identity_source="trusted_headers",
        milvus_uri="",
        milvus_lite_path=str(tmp_path_factory.mktemp("documents_flow") / "lite.db"),
        chunk_max_tokens=48,
        chunk_min_tokens=8,
        dashscope_api_key="not-a-real-key",
    )


@pytest.fixture(scope="module")
def index(settings: Settings) -> Iterator[Any]:
    """模块级的 Lite 客户端。建一次真 Lite 很贵，而集合内容靠 autouse 夹具每发冲掉。"""
    client = vc.open_client(settings)
    vc.ensure_collection(client, collection=settings.milvus_collection, dim=settings.embedding_dim)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture(autouse=True)
def empty_index(settings: Settings, index: Any) -> None:
    """每个用例从空索引起步。集合是模块级的而库是用例级的，不冲就会出现「上一用例的行被召回」。"""
    index.delete(collection_name=settings.milvus_collection, filter="chunk_id >= 0")


@pytest.fixture
def world(
    settings: Settings,
    index: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[FlowWorld]:
    """装配一整个可跑的世界。**桶要在上传之前建**：`api/documents.py` 明写端点不建桶。"""
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'flow.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as session:
        tenant = f.make_tenant(session, "acme")
        #: 两个部门是那条负对照的地基：`Document.acl_level` 默认 `DEPARTMENT`，
        #: 同部门的 mate 天然看得见、别部门的 outsider 天然看不见——不需要为这一格另写开关。
        finance = f.make_department(session, tenant, 7, "财务部")
        legal = f.make_department(session, tenant, 9, "法务部")
        admin = f.make_user(
            session, tenant, "archivist", role=UserRole.KB_ADMIN, primary_dept_id=finance.id
        )
        mate = f.make_user(session, tenant, "mate", primary_dept_id=finance.id)
        outsider = f.make_user(session, tenant, "outsider", primary_dept_id=legal.id)
        kb = f.make_kb(session, tenant, "finance-desk")
        seeded = (
            int(tenant.id),
            int(admin.id),
            int(mate.id),
            int(outsider.id),
            int(kb.id),
        )
        session.commit()

    spec = embedding_spec_from_settings(settings)
    embedder = StubEmbedder(spec=spec, log=[])
    profile = default_profile_from_settings(settings)
    #: 剧本按**档位模型链**逐名给：只写链首的话，一旦走到降级就是 `ChatStub.stream` 里的
    #: KeyError，红话指向夹具而不是链路（同 `test_api_chat.py` 的那条口径）。
    chat = ChatStub({name: [[ChatChunk(ANSWER_TEXT)]] for name in model_chain(profile)})
    store = _IrHookStorage()
    ensure_bucket(store, bucket=BUCKET)

    #: 唯一被顶掉的上游：`BailianEmbedder` → 同一个 `StubEmbedder`。
    #: 不顶 `embedding_spec_from_settings`：本档用默认 1024 维建集合，spec 与 Settings 同源，
    #: 于是「注册表绕过 spec 去重读 `settings.embedding_*`」那种漂移在这里**不会**被掩盖，
    #: 也不会被误伤（`test_mainline_lite.py` 那边刻意留不一致，因为它按 DIM=4 建集合）。
    monkeypatch.setattr(worker, "BailianEmbedder", lambda **_kwargs: embedder)
    handlers = worker.build_handlers(
        settings,
        client=index,  # type: ignore[arg-type]
        store=store,  # type: ignore[arg-type]
        bucket=BUCKET,
        #: 账本收件处不接：`embed_batch` / `acl_sync` 的条数断言住在 `test_mainline_lite.py`，
        #: 同一个口径写两份就有两个真值源（本串链断的是端点面，不是事件面）。
        sinks=worker.build_sinks(),
    )
    assert set(handlers) == {
        JobKind.PARSE,
        JobKind.CHUNK,
        JobKind.EMBED,
        JobKind.INDEX,
        JobKind.ACL_RECOMPUTE,
    }, "注册表不是五格：串链会在某一跳安静停住，而红话看起来像端点坏了"

    app = create_app(
        settings,
        session_factory=factory,
        object_storage=store,  # type: ignore[arg-type]
        index_client=index,
        embedder=embedder,  # type: ignore[arg-type]
        reranker=identity_reranker(),
        chat=chat,  # type: ignore[arg-type]
    )
    try:
        yield FlowWorld(
            client=TestClient(app),
            factory=factory,
            storage=store,
            handlers=handlers,
            chat=chat,
            index=index,
            tenant_id=seeded[0],
            admin_id=seeded[1],
            mate_id=seeded[2],
            outsider_id=seeded[3],
            kb_id=seeded[4],
            collection_name=settings.milvus_collection,
        )
    finally:
        engine.dispose()


# ------------------------------------------------------------------ 主链（一发走完）


def test_the_chain_from_receipt_to_citation_freezes_all_four_faces_on_removal(
    world: FlowWorld,
) -> None:
    """上传 → 四跳 → 列表 → 详情 → 召 → 授权 → 引 → 软删，八个入口一条用例。

    刻意按**使用者碰到它们的次序**排而不是按模块排：这一串的价值就在次序上——
    「列表与详情读同一份主档」「授权那一轮真的重算了索引」「删了之后召不回的**同时**索引行还在」，
    每一句都是相邻两段之间的边，拆开发言就没了。
    """

    # --- 1. 上传：回执九键，200 只代表受理 ---
    accepted = world.upload(FLOW_MD, FLOW_NAME)
    assert accepted.status_code == 200, accepted.text
    receipt = accepted.json()["data"]
    assert set(receipt) == EXPECTED_FIELDS, "回执九键漂移（`EXPECTED_FIELDS` 是既有真值）"
    assert receipt["deduped"] is False
    assert receipt["job_id"] is not None, "新建一支必须交出可轮询的作业坐标"
    document_id = int(receipt["document_id"])
    version_id = int(receipt["version_id"])
    assert world.version_flags(version_id)[1] == VersionStatus.PARSING.value
    #: 此刻对外还什么都看不见：未激活 ⇒ 引用闸不放行，`/v1/documents` 也不该把它当成可引内容。
    assert world.version_flags(version_id)[0] is False

    # --- 2. worker 把四跳跑完（生产那张五格注册表，一轮一条）---
    # 序列本身就是断言：`intake` 同事务排 PARSE + ACL_RECOMPUTE，PARSE 排 CHUNK，
    # 领取序按 (run_after, id) ⇒ ACL 抢在 CHUNK 前面，因为它得先把 `document_acl` 物化出来。
    assert succeeded_only(world.drain()) == [
        JobKind.PARSE.value,
        JobKind.ACL_RECOMPUTE.value,
        JobKind.CHUNK.value,
        JobKind.EMBED.value,
        JobKind.INDEX.value,
        JobKind.ACL_RECOMPUTE.value,
    ]
    assert world.version_flags(version_id) == (True, VersionStatus.READY.value)
    assert world.document_pointer(document_id) == (version_id, None)

    # --- 3. 列表：第一枚带 `meta` 的成功体，元素只有五列 ---
    listed = world.list_docs(as_id=world.mate_id, kb_id=world.kb_id)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert set(body) == {"success", "data", "meta"}, "游标折进 data 就同时违反两条门禁口径"
    assert set(body["data"]) == LIST_KEYS
    assert set(body["meta"]) == META_KEYS
    rows = body["data"]["documents"]
    assert [row["document_id"] for row in rows] == [document_id]
    assert all(set(row) == LIST_ELEMENT_KEYS for row in rows)
    #: 末页也给游标：「停不停」由 `has_more` 判，不由游标是否消失判（`reads.py` 的 DocumentPage
    #: 契约）。把两种信号并成一种，「恰好整页的末页」与「还有下一页」就在响应上同形了。
    assert body["meta"] == {"has_more": False, "next_before_id": document_id}

    # --- 4. 详情：十四键，且与回执**逐键对齐** ---
    detail = world.detail(document_id, as_id=world.mate_id).json()["data"]
    assert set(detail) == DETAIL_KEYS
    for key in ("document_id", "file_sha256", "size_bytes", "mime_type", "version_no"):
        assert detail[key] == receipt[key], f"详情与回执在 `{key}` 上分叉"
    # `status` 刻意不在上面那串里：它是回执里唯一被链路合法改写的列（parsing → ready）。
    # 把它一并等值比对，用例就会在第 2 步之后恒红；把它省掉不提，读者又看不出这格是被想过。
    assert detail["status"] == VersionStatus.READY.value
    assert detail["current_version_id"] == version_id
    assert detail["title"] == "差旅报销制度"
    assert detail["acl_level"] == "department"
    #: 列表与详情读同一份主档：同名同值，逐列比。这是「两枚端点各拼各的 SQL」唯一的实证。
    for key in LIST_ELEMENT_KEYS:
        assert rows[0][key] == detail[key], f"列表与详情的 `{key}` 不是同一份读数"

    # --- 5. 召：同一条查询，唯一变量是身份（正/负对照同用例）---
    mine = world.search(as_id=world.mate_id).json()["data"]
    assert mine["chunks"], "同事召不回——本篇就没进索引，后面的负断言全都恒真"
    assert document_id in {hit["document_id"] for hit in mine["chunks"]}
    assert {hit["version_id"] for hit in mine["chunks"]} == {version_id}
    #: 标题按**集合**比而不是取第 0 条：Lite 上所有假向量同分（`StubEmbedder` 沿同一根轴），
    #: 命中序在替身级不是事实——取 `[0]` 就是把一条次序断言写进本该断集合的那一格。
    assert {hit["title"] for hit in mine["chunks"]} == {"差旅报销制度"}
    outsider = world.search(as_id=world.outsider_id).json()["data"]
    assert outsider["chunks"] == [], "别部门的人召得回：收权没生效"

    # --- 6. 授权：写端 + 同一事务派出的那一轮重算 ---
    granted = world.grant(document_id, user_id=world.outsider_id)
    assert granted.status_code == 200, granted.text
    grant_body = granted.json()["data"]
    assert set(grant_body) == GRANT_KEYS
    assert grant_body["result"] == GRANT_CREATED
    assert grant_body["job_id"] is not None, "同一事务没派出 ACL_RECOMPUTE：授权永不上效"
    assert succeeded_only(world.drain()) == [JobKind.ACL_RECOMPUTE.value]

    # --- 7. 引：局外人召得回，且答案的 `[1]` 回溯到这一篇 ---
    after = world.search(as_id=world.outsider_id).json()["data"]
    assert document_id in {hit["document_id"] for hit in after["chunks"]}, "授权没上效"
    frames = frames_of(world.ask(as_id=world.outsider_id))
    assert frames[0][0] == "meta" and frames[-1][0] == "done"
    assert all(name in {"meta", "delta", "done"} for name, _data in frames)
    done = frame_of(frames, "done")
    assert set(done) == set(PRODUCED_COLUMNS) | {"role", "ordinal"}
    assert done["refusal_reason"] is None
    #: 「拼接串 == 落库正文」这条边靠 `content` 才不是自证：只比 delta 与剧本，
    #: 就看不见「done 帧交的是另一份文本」。
    assert joined_deltas(frames) == ANSWER_TEXT
    assert done["content"] == ANSWER_TEXT
    #: 引用是**送进模型的那批来源**，不是角标去重后的清单：本篇切成多块、逐块编号 1..n。
    #: 所以「`[1]` 回溯得到」断的是编号 1 那一项指到本篇，而不是「只有一条引用」——后者会把
    #: 「多块」这个前提（`chunk_max_tokens=48` 存在的理由）当成被测结论。
    citations = done["citations"]
    assert len(citations) > 1, f"只引出一条说明分块只切出一块，本串的集合断言因此恒真：{citations}"
    assert [c["number"] for c in citations] == list(range(1, len(citations) + 1))
    assert {c["document_id"] for c in citations} == {document_id}
    assert {c["version_id"] for c in citations} == {version_id}
    first = next(c for c in citations if c["number"] == 1)
    assert first["title"] == "差旅报销制度"
    #: 「删除后计数不涨」那条断言的正对照：计数从 0 起也是不涨。写 `== 1` 会把重试形状
    #: （降级链多开一次流）也算成违规，而那不是本步的判据。
    calls_before_removal = len(world.chat.calls)
    assert calls_before_removal >= 1

    # --- 8. 软删：一次动作同时冻结「排、召、引、读」四个面 ---
    #: 删除前先抄一份作业台账的逐行状态。回执那一步 `jobs_rejected == 0` 只是端点自报，
    #: 「已 succeeded 的行不许被改写」这句话要成立，得有回读逐字对齐才算（规矩 12）。
    ledger = {
        row.job_id: (row.status, row.last_error, row.attempts)
        for row in world.jobs(document_id=document_id)
    }
    assert {status for status, _error, _attempts in ledger.values()} == {JobStatus.SUCCEEDED.value}

    removal = world.remove(document_id).json()["data"]
    assert set(removal) == REMOVAL_KEYS
    assert removal["document_id"] == document_id
    assert removal["already_applied"] is False
    assert removal["deleted_at"] is not None
    #: 链已跑完 ⇒ 没有 pending 行可冻。这一格为 0 是「四跳真的到了终态」的第二个读数，
    #: 与上面那份 ledger 互相印证（`discard_pending` 的谓词真在场才回得出 0）。
    assert removal["jobs_rejected"] == 0
    assert {
        row.job_id: (row.status, row.last_error, row.attempts)
        for row in world.jobs(document_id=document_id)
    } == ledger, "已 succeeded 的作业被删除改写了一个字节"

    # 面一（排）：队列里没有本篇任何东西了 —— 对照是「删除前那六轮全都领得到」。
    assert world.drain() == []
    # 面二（召）：摘它的是引用层，不是索引删除——`dense_hits > 0` 与 `chunks == []` 必须同时在场。
    recalled = world.search(as_id=world.mate_id).json()["data"]
    assert recalled["chunks"] == []
    assert recalled["dense_hits"] > 0
    assert set(recalled["dropped"]) == {DROP_DOCUMENT_DELETED}
    assert sum(recalled["dropped"].values()) > 0
    assert world.index_rows(document_id=document_id), "索引行没了：那证的就不是引用层谓词"
    # 面三（引）：全摘 ⇒ 拒答码，且**不烧模型调用**（拒答不该花钱，与「没来源就不编造」同条定案）。
    refused = frame_of(frames_of(world.ask(as_id=world.mate_id)), "done")
    assert refused["refusal_reason"] == REFUSAL_ALL_DROPPED
    assert refused["citations"] == []
    assert len(world.chat.calls) == calls_before_removal
    # 面四（读）：详情 404 与「查无此文」同句，列表不再包含它。
    gone = world.detail(document_id, as_id=world.mate_id)
    assert gone.status_code == 404
    assert gone.json()["error"]["code"] == "not_found"
    assert world.list_docs(as_id=world.mate_id, kb_id=world.kb_id).json()["data"]["documents"] == []

    # --- 墓碑只写 `deleted_at`，其余一个字节都不洗（`removal.py` 口径四）---
    # 索引侧不碰 ⇒ `is_active` 仍是真；将来重建回收站/硬删时要靠这两列把这篇还原回去，
    # 顺手在这里清掉就等于把「可撤销」变成「只能重灌」。
    assert world.version_flags(version_id) == (True, VersionStatus.READY.value)
    #: 指针仍指着这一版，墓碑是响应里那一枚：比 `isoformat()` 是因为响应交的是串而库里是
    #: `datetime`（`error_envelope` 走 FastAPI 的默认序列化）。逐字比会让用例去断序列化器，
    #: 而这一格要断的是「写进去的就是报出来的那一个时刻」，不是它长什么样。
    pointer_version, tombstone = world.document_pointer(document_id)
    assert (pointer_version, tombstone.isoformat()) == (version_id, removal["deleted_at"])


# ------------------------------------------------- 冻结时点 (a)：删除落在链路中段


def test_a_removal_mid_chain_freezes_the_pending_backlog_and_leaves_finished_rows_alone(
    world: FlowWorld,
) -> None:
    """删除发生在「PARSE 已跑完、CHUNK 与 ACL_RECOMPUTE 还 pending」那一刻。

    这一发要分开两件事说，而把它们混成一句「在跑的作业落 rejected」就什么都没说：

    - **HTTP 侧的定点终态化**（`discard_pending`）：只碰 pending 行，落 `rejected`，
      留痕前缀是 `document_deleted:`。
    - **已终态的行逐字不改写**：谓词带 `status == PENDING`，这条断言就是它的反证。
      「不改写」在这里不是礼貌问题：`rejected` 与 `succeeded` 顶替一次，运维就再也查不出
      这一跳到底跑没跑过（规矩 10）。

    对照篇 B 同批上传、同队列、同 worker：A 领不到而 B 照样跑到激活，才说明是**冻结**生效，
    而不是 worker 停了、注册表坏了、或者队列本来就空。
    """
    a = world.upload(FLOW_MD, FLOW_NAME).json()["data"]
    b = world.upload(PEER_MD, PEER_NAME).json()["data"]
    a_id, b_id = int(a["document_id"]), int(b["document_id"])
    a_version = int(a["version_id"])
    b_version = int(b["version_id"])
    assert a["file_sha256"] != b["file_sha256"], "两篇正文撞了，对照篇就不成其为对照"

    #: 只跑一轮：`claim_next_jobs` 按 (run_after, id) ⇒ 领到的是 PARSE(A)（两篇里 id 最小的作业）。
    assert succeeded_only(world.drain(stop_after=1)) == [JobKind.PARSE.value]
    before = world.jobs(document_id=a_id)
    assert statuses(before) == {
        JobKind.PARSE.value: JobStatus.SUCCEEDED.value,
        JobKind.ACL_RECOMPUTE.value: JobStatus.PENDING.value,
        JobKind.CHUNK.value: JobStatus.PENDING.value,
    }, "中段形状不对：后面那句「冻住两行」就没有参照"
    finished = {
        row.job_id: (row.status, row.last_error, row.attempts)
        for row in before
        if row.kind == JobKind.PARSE.value
    }

    removal = world.remove(a_id).json()["data"]
    assert removal["jobs_rejected"] == 2, "只该冻住那两行 pending"
    after = {row.kind: row for row in world.jobs(document_id=a_id)}
    for kind in (JobKind.ACL_RECOMPUTE, JobKind.CHUNK):
        row = after[kind.value]
        assert row.status == JobStatus.REJECTED.value
        assert row.last_error is not None
        assert row.last_error.startswith(HTTP_FREEZE_PREFIX), (
            f"{kind.value} 的留痕不是 HTTP 侧那一族：{row.last_error!r}"
        )
    #: 回读逐字对齐：这一断言与上面 `jobs_rejected == 2` 各挡一种坏法——计数对得上但改写了
    #: 别的列（比如把 attempts 清了），只有逐行比才看得见。
    assert {
        row.job_id: (row.status, row.last_error, row.attempts)
        for row in world.jobs(document_id=a_id)
        if row.kind == JobKind.PARSE.value
    } == finished

    # 复跑：领不到 A 篇任何东西，而 B 篇一路跑到激活（对照，见 docstring）。
    rest = world.drain()
    assert rest, "对照篇也没被领走：那说明 worker 停了，A 那半什么都没证"
    #: 归属表**必须跑完之后**取：B 的 EMBED / INDEX 行是链路里才排出来的，提前读就少两行，
    #: 于是「每一轮都属于 B」这句话只比了前四轮——一条会静默放宽判据的取值时点。
    owner = {row.job_id: row.document_id for row in world.jobs()}
    assert [owner[job_id] for _kind, _status, job_id in rest] == [b_id] * len(rest)
    assert succeeded_only(rest) == [
        JobKind.PARSE.value,
        JobKind.ACL_RECOMPUTE.value,
        JobKind.CHUNK.value,
        JobKind.EMBED.value,
        JobKind.INDEX.value,
        JobKind.ACL_RECOMPUTE.value,
    ]
    assert world.version_flags(b_version)[0] is True
    #: 冻结停在 `parsing`：PARSE 只写七列、一个状态字节都不写（`VersionStatus` 没有 `PARSED` 档），
    #: 所以「A 没被激活」这件事的唯一证据就是 `is_active` 仍是假且档位停在受理时那一档。
    assert world.version_flags(a_version) == (False, VersionStatus.PARSING.value)
    #: CHUNK 冻在**写块之前**，所以 chunk 表零行。这一断言把「作业不再被领走」与
    #: 「作业领走了但不产出」分开了——前者是本轮的判据，后者不是。
    assert world.chunk_rows(a_id) == 0


# ------------------------------------------ 冻结时点 (b)：墓碑落在某一跳的体内


def test_a_tombstone_landed_inside_a_hop_is_caught_before_the_next_hop_is_queued(
    world: FlowWorld,
) -> None:
    """删除发生在 PARSE **已经起跑之后**：那一跳照跑完，下一跳入口把它接住。

    这是 `discard_pending` 结构上管不到的那一半——它只认 pending，而 PARSE 此刻是 running
    （`workers/settle.py:discard_pending` 明写「只判 pending，不动 running」）。缺
    `handlers.require_document_alive` 的话，已删文档会被 CHUNK 写出块、被 EMBED 烧整版
    embedding、被 INDEX 翻成现役，而删除端点早已回了 200。

    机关全在钩子的落点上（见 `_IrHookStorage`）：墓碑钉在 IR 落桶那一刻，于是四件事各自可查——

    1. **PARSE 仍 `succeeded`**：它入口那道判定早于钩子，这一跳不该被半途掐死。半途掐死会把
       一次合法删除写成一次作业失败，而它确实跑完了。
    2. **回执 `jobs_rejected == 1`**：那一刻 pending 的只有 intake 的 ACL 行，CHUNK **还没被排
       出来**——所以冻结必然漏掉它。这一格为 1 而不是 2，正是「需要第二道判定」的读数本身。
    3. **CHUNK 落 `rejected` 且留痕是 worker 那一族**（`JobDocumentDeletedError:`）：与第 2 发
       用例的 `document_deleted:` 并列在场，就是规矩 10 那句话的用例本体——两族顶替了就查不出
       该动排点还是动持有者。
    4. **EMBED / INDEX 一行都不存在**：判定排在「排下游之前」，链子断在这里而不是继续往下烧。

    **本格只到替身级，且射程要说窄**：SQLite 上 `FOR UPDATE` 在编译期被整段丢掉（先例
    `tests/test_workers_claim.py`），所以这里证的是「删除能与 handler 体内交错、且交错之后判定
    接得住」，**不是**「两个写者同时盯同一批 pending 行时谁赢」。后者只在真 InnoDB 上有意义，
    归真栈档（`test_documents_flow_server.py`）。交错之所以在 Lite 上真能发生，是因为
    `run_once` 领取后先提交释放锁、而 handler 到 IR 落桶为止只做过 SELECT
    （pysqlite 的 legacy 模式不为读语句开事务）——这句话是这份用例能存在的前提，写在上面而不是
    藏在运气里：换一个为读语句开事务的驱动，钩子会撞上 SQLITE_BUSY，红话会指向夹具。
    """
    receipt = world.upload(FLOW_MD, FLOW_NAME).json()["data"]
    document_id = int(receipt["document_id"])
    version_id = int(receipt["version_id"])
    ir_key = build_ir_object_key(
        tenant_id=world.tenant_id, document_id=document_id, version_id=version_id
    )

    stamps: list[tuple[int, Any]] = []

    def _delete_inside_the_hop() -> None:
        response = world.remove(document_id)
        stamps.append((response.status_code, response.json()))

    world.storage.arm(object_key=ir_key, action=_delete_inside_the_hop)

    parse_round = world.drain(stop_after=1)
    assert succeeded_only(parse_round) == [JobKind.PARSE.value]

    # 钩子真的响了：墓碑不是「恰好在我 drain 完之后自己落进去的」。没有这一断言，
    # 整发用例可以靠夹具次序假绿——而红的时候它看起来像业务判错，不像机关失灵。
    assert len(stamps) == 1, "钩子没响：墓碑落点不在判定之后，这一发什么都没测"
    status_code, removal_body = stamps[0]
    assert status_code == 200, removal_body
    removal = removal_body["data"]
    assert removal["already_applied"] is False
    assert removal["jobs_rejected"] == 1, "那一刻只该冻住 intake 那条 ACL"

    assert statuses(world.jobs(document_id=document_id)) == {
        JobKind.PARSE.value: JobStatus.SUCCEEDED.value,
        JobKind.ACL_RECOMPUTE.value: JobStatus.REJECTED.value,
        JobKind.CHUNK.value: JobStatus.PENDING.value,
    }, "墓碑落点不对：CHUNK 该是「被排出来了、且没被冻住」的那一行"

    # 下一跳入口接住它：落 `rejected` 而不是 `failed`，且第一轮就判死。
    chunk_round = world.drain(stop_after=1)
    assert [(kind, status) for kind, status, _job in chunk_round] == [
        (JobKind.CHUNK.value, JobStatus.REJECTED.value)
    ]
    chunk = {row.kind: row for row in world.jobs(document_id=document_id)}[JobKind.CHUNK.value]
    assert chunk.last_error is not None
    assert chunk.last_error.startswith(WORKER_TOMBSTONE_PREFIX), (
        f"留痕不是 handler 入口那一族：{chunk.last_error!r}"
    )
    #: `attempts == 1` 与 `rejected` 并列才说得出「这是一次决定，不是一次故障」：
    #: 退避通道要烧到 `max_attempts` 才落 `failed`，永久通道第一轮就 `abandon`。
    assert chunk.attempts == 1

    # 链子断在这里：EMBED / INDEX 从未存在，块一个都没写，版本从未激活。
    assert set(statuses(world.jobs(document_id=document_id))) == {
        JobKind.PARSE.value,
        JobKind.ACL_RECOMPUTE.value,
        JobKind.CHUNK.value,
    }
    assert world.chunk_rows(document_id) == 0
    assert world.version_flags(version_id) == (False, VersionStatus.PARSING.value)
    assert world.document_pointer(document_id)[0] is None
    #: 同一次用例内的正对照：不是「队列本来就空」，而是「本篇确实没有可领的东西了」。
    assert world.drain() == []
