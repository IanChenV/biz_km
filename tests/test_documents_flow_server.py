r"""串链（P6 第五轮 步 AD，**真栈档**）：真依赖上把「导入一篇文档之后对外看得见」走一遍。

跑法（前置：`make up-local-stack` 起的一次性隔离栈六件 healthy；新卷要先 `alembic upgrade head`——
库是该栈自带的 `kb`，不是 `kb_p6r5`，故本档读数**不随那两枚 scratch 库留存**，复跑得再起栈。
凭据只进进程环境，本文件从不读 `.env`；`DASHSCOPE_API_KEY` 经 `Settings()` 的 env 文件通路流入）::

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=133xx \
        S3_ENDPOINT=127.0.0.1:190xx MILVUS_URI=http://127.0.0.1:19530 \
        uv run pytest tests/test_documents_flow_server.py -q --no-cov -rs -s

它与 `tests/test_documents_flow.py`（Lite 档）**同判据、不同读数**：判据共用
`documents_flow_support`（字面集合、留痕前缀、库面窄读只有一份），读数各自成文——Lite 那张表
在这里一律不照抄（真库的自增次序、真 RPC 的交错、真 InnoDB 的锁都是它结构上给不出的，把那边的
序列搬过来等于用另一件事的结论替本件事作证，规矩 24）。注释因此比 Lite 档薄：
**每格判据为什么成立写在 `test_documents_flow.py`**（那里是判据的建档处），这里只写「换成真依赖
之后多出来的那件事实」——抄第二遍会生出两个真值源，而两份抄本必然漂。

三发用例与 Lite 一一对位，本档多出来的是只有真依赖给得出的那几件：

1. **主链那一发**——`/v1/search` 走真 reranker（`source == "reranked"` 且 `degraded == []`，替身档
   注入的是 `identity_reranker`，给不出这个数）；授权前后的主体串读的是真 standalone（规矩 13 的
   显式 `Strong` 在 Lite 上恒真，这里才是一次选择）；软删后仍能 `fetch_bytes` 拿回原件，是
   `removal.py` 口径四「不碰对象」的第一次真读数。
2. **冻结时点 (a)**——`discard_pending` 的 `FOR UPDATE` 第一次落在真 InnoDB 上，并多钉三列：
   `attempts == 0`（这两行从没被领过）、`finished_at` 非空、`run_after is None`。
3. **冻结时点 (b)**——墓碑落在 PARSE 已 `running` 之后，由 handler 入口那道软删接住；落点与 Lite
   **不同**，那是本档要报告的读数而不是妥协（下面第 3 节）。

## 3. 落点为什么挪到「委托之前」，以及挪动的代价

Lite 把墓碑钉在 IR 落桶那一刻（`_IrHookStorage` 挂在 `put_object` 上）。真栈档做不到同一件事，
理由是**锁**而不是机关：`hop_parse` 落 IR 之后还要 UPDATE `document_version` 七列并 INSERT 一条
CHUNK 作业，那条 INSERT 经外键取 `document` 的父锁（2026-12-14 步 V 量到 PARSE 自己就是那个反序
写者）；HTTP 侧 `DELETE` 第一句是 `SELECT ... FOR UPDATE`（规矩 15），于是它会等在那把锁后面——
等锁时长、1205、死锁 1213 正是本轮**裁决不量**的那一族（第四轮的处置是只写判据、不量交错，
用户 2026-12-14 定）。改挂在 runner 交给 handler **之前**（`run_once` 领取后先 `commit()` 释放锁，
那一刻作业已是 `running` 而 handler 一条 SQL 都没发），交错因此是确定性的：无锁、无等待、
没有第三方的调度次序参与。

代价（别读成「两档结论不同」）：

- **冻住的行不是同一行**：Lite 那发 PARSE 跑完并 `succeeded`、由 CHUNK 入口接住墓碑；本档 PARSE
  自己被入口判定接住，落 `rejected`，CHUNK 一行都不存在。两句判据因此各有一档作证——「running 行
  `discard_pending` 管不到，必须有第二道判定」与「那道判定早于任何写动作」。
- **回执 `jobs_rejected` 因此是 1 而不是 2**：那一刻 pending 的只有 intake 排的 ACL 行，而 CHUNK
  确实还没被排出来（不是「排出来了但没冻住」）。
- **换来一条 Lite 给不出的实证**：running 行不被 HTTP 侧改写（`attempts` 仍是领取时 +1 的值，留痕
  是 worker 那一族）——Lite 上 `FOR UPDATE` 是 no-op，那一格分不出「谓词挡住了」与「压根没判」。

## 本档**不主张**的（逐条是范围，不是遗漏）

- **交错与死锁**：上面那节说清了为什么。别把第 3 发用例读成「死锁已排除」。
- **撤销可见性的窗口上界**（规矩 13）：索引侧读全部显式 `Strong`，故「删完立刻召不回」只证
  「引用层摘掉了」，不证「第几毫秒摘掉」。
- **答案质量与命中序**：真模型不照剧本答（替身档那句 `ANSWER_TEXT` 是 `ChatStub` 喂的），真
  reranker 的打分次序也不是我方契约（`test_api_search_server.py` 同一取舍）。故只断三件：delta
  拼接是 `done.content` 的前缀、`[1]` 回溯得到这一篇、拒答那一发没走模型；集合级断言不用 `[0]`。
- **`absent` / `canceled` 两档、`feedback` 表、并发族整族**（第四轮同一取舍）。
- **`document_acl` 投影的行数**：索引侧只断主体串集合与 `acl_version`（同批写入，规矩 16），
  不数库侧那半几行——那是 `test_api_acl_server.py` 的射程。

`innodb_lock_wait_timeout` **刻意不设**（与 `test_mainline_stack_server.py:session` 相反）：读数全走
共用件自带的短 Session，夹具手里没有常驻连接可设，逐个去设等于给每次窄读多塞一条无关语句。跨界写者
只有 HTTP 侧与 worker 自己的事务，而第 3 发用例的落点已把它们排成串行。
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

import documents_flow_support as fs
import factories as f
import mainline_stack_support as sp
from documents_api_support import EXPECTED_FIELDS
from kb.api.identity import TENANT_HEADER, USER_HEADER
from kb.db.models.enums import JobKind, JobStatus, PrincipalType, UserRole, VersionStatus
from kb.main import create_app
from kb.processes import worker
from kb.services.acl.principals import principal_ref
from kb.services.generation.outcome import PRODUCED_COLUMNS
from kb.services.storage import ObjectStoreConfig, ensure_bucket, fetch_bytes
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.workers import ClaimedJob, JobHandler
from server_gate import module_gate

module_gate(
    flag=os.environ.get("RUN_INTEGRATION"),
    milvus_uri=sp.SETTINGS.milvus_uri,
    mysql_password=sp.SETTINGS.mysql_password,
    s3_access_key=sp.SETTINGS.s3_access_key,
    dashscope_api_key=sp.SETTINGS.dashscope_api_key,
    skip_reason=(
        "步 AD 串链真跑需 RUN_INTEGRATION=1 + 真 MySQL / RustFS / Milvus standalone + 真百炼 key"
        "（`make up-local-stack` 的一次性隔离栈），四样前置由 tests/server_gate.py 逐项点名"
    ),
)

#: 本档**自己的集合**。与 `sp.COLLECTION` 共用会撞步 L 的 teardown（那边 drop），
#: 而这边也 drop——两档同跑时后跑的那条会打在已不存在的集合上。口径同 `sp.SLUGS` 那段。
FLOW_COLLECTION = "l1stack_flow"

#: 三个租户各服务一发用例。`sp.wipe` 按 slug 反查 id，崩溃后重跑仍清得掉。
#: 不复用 `sp.SLUGS`：那两枚属于步 L，它的 teardown 会连子表一起删。
FLOW_SLUGS = ("l1-flow-chain", "l1-flow-freeze", "l1-flow-tombstone")

# 这里**曾经**有一张 `_DEPT_RANGES = ((9501, 9502), (9601, 9602), (9701, 9702))`：三发用例各占一个
# 部门 external_id 号段，与别的 `*_server.py`（70xx~90xx）错开，理由是「复用同名就是在赌迁移里那条
# 索引带 tenant」。`department.external_dept_id` 与 `uq_department_tenant_external` 已随
# `0006_im_layer_removed` 撤掉，部门只剩自增主键唯一 ⇒ 号段无对象，整表删除而不是留一张
# 「与 FLOW_SLUGS 按下标对齐」的平行表（留着它会读成部门仍按号段隔离）。

#: 问答档位名。**不继承 `sp.CHAIN.llm_model`**（那是生产默认值，在当前凭据上恒回 403——
#: 步 N 的六格读数在 `.claude/rules/model-access.md`）。写死可用档位名，红话才分得清
#: 「链路坏了」与「账号没配额」。步 P / 步 O 各自建档位是同处置先例。
_MODEL = "qwen3.8-flash"

FLOW = sp.CHAIN.model_copy(update={"milvus_collection": FLOW_COLLECTION, "llm_model": _MODEL})

#: 生产注册表应当有的五格（`processes/worker.py:build_handlers`）。写成常量而不是集合字面量铺在
#: 断言里：`ruff format` 会把字面量拆回六行，把判定和它的红话拉开。
_FLOW_KINDS = (JobKind.PARSE, JobKind.CHUNK, JobKind.EMBED, JobKind.INDEX, JobKind.ACL_RECOMPUTE)

#: 导入链跑完的领取序。**这是本档自己量出来的读数**（Lite 那份同名表是它自己的读数，两份独立成文）。
#: `intake` 同事务排 PARSE + ACL_RECOMPUTE，PARSE 排 CHUNK，而领取按 (run_after, id) ⇒ ACL 抢在
#: CHUNK 前，因为它得先把 `document_acl` 物化出来；INDEX 结算后再排一轮 ACL 是激活那一批。
_CHAIN_ORDER = [
    JobKind.PARSE.value,
    JobKind.ACL_RECOMPUTE.value,
    JobKind.CHUNK.value,
    JobKind.EMBED.value,
    JobKind.INDEX.value,
    JobKind.ACL_RECOMPUTE.value,
]

#: 拒答那发的可读键。`model is None` 是本档「拒答不花钱」的量具——替身档那里数的是
#: `ChatStub.calls`，真上游没有这样的计数器可读，而「没调用过模型」在响应里有直接证据。
_REFUSAL_MODEL_KEY = "model"


def _headers(tenant_id: int, user_id: int) -> dict[str, str]:
    return {TENANT_HEADER: str(tenant_id), USER_HEADER: str(user_id)}


def _principal_union(rows: list[dict[str, Any]]) -> frozenset[str]:
    """把索引侧若干行的 principals 并成一个集合。

    按集合而不是按行比：「授权上效」的证据是**每一行**都带上那个主体串，而哪一行在第几位
    取决于真 reranker 的打分次序——本档不主张那个次序。
    """
    refs: list[str] = []
    for row in rows:
        refs.extend(str(item) for item in (row.get(vs.PRINCIPALS_FIELD) or ()))
    return frozenset(refs)


def _acl_versions(rows: list[dict[str, Any]]) -> frozenset[int]:
    """同一批行的 `acl_version` 折成集合。**应当恰好一个值**（规矩 16：同批写入）。

    分出两个值就是「一半行刷了、一半没刷」：比「没刷」更难查，它召得回而权限是旧的。
    """
    return frozenset(int(row["acl_version"]) for row in rows)


@dataclass(frozen=True, slots=True)
class LedgerRow:
    """一行 `ingest_job` 的逐列快照。字段序即 `sp.job_view` 的返回序（改动要一起改）。

    比共用件的 `JobRow` 多三列且**不下沉**：`run_after` 那条判据在替身级退化成「谓词在不在」，
    下沉会让 Lite 也断一件它测不准的事。真库上这三列才是「只写三列」那句话的可观测面。
    """

    status: str
    finished_at: Any
    run_after: Any
    last_error: str | None
    attempts: int
    max_attempts: int


@dataclass(frozen=True, slots=True)
class StackWorld:
    """一发用例的世界：真 MySQL + 真 RustFS + 真 standalone + 生产注册表 + 零注入的应用。

    与 Lite 那份 `FlowWorld` 的**唯一结构差**是 `store` 与 `handlers` 出自真装配根，且 `http`
    一个上游缝都不注入——`api/storage.py` 因此真开真关 S3 客户端。坑同
    `test_mainline_stack_server.py:http`：别把 `conns.store_client` 传进去，`finally` 那句 close
    会把共享客户端关掉，后续作业全打在已关闭的客户端上。
    """

    factory: sessionmaker[Session]
    client: TestClient
    handlers: Mapping[JobKind, JobHandler]
    index_client: Any
    store: tuple[Any, str]
    tenant_id: int
    admin_id: int
    mate_id: int
    outsider_id: int
    kb_id: int

    # ------------------------------------------------------------- 对外八个入口
    # 与 Lite 同一串方法名与同一套参数：只拼参数、不判结果，判定全留在用例里。

    def upload(self, body: str, name: str) -> Any:
        return sp.upload(
            self.client,
            tenant_id=self.tenant_id,
            user_id=self.admin_id,
            kb_id=self.kb_id,
            file_name=name,
            payload=body.encode("utf-8"),
            mime="text/markdown",
        )

    def list_docs(self, *, as_id: int) -> Any:
        return self.client.get(
            "/v1/documents",
            headers=_headers(self.tenant_id, as_id),
            params={"kb_id": self.kb_id},
        )

    def detail(self, document_id: int, *, as_id: int) -> Any:
        return self.client.get(
            f"/v1/documents/{document_id}", headers=_headers(self.tenant_id, as_id)
        )

    def grant(self, document_id: int, *, user_id: int) -> Any:
        return self.client.post(
            f"/v1/documents/{document_id}/acl",
            headers=_headers(self.tenant_id, self.admin_id),
            json={
                "principal_type": fs.PRINCIPAL_USER,
                "principal_id": user_id,
                "reason": fs.GRANT_REASON,
            },
        )

    def search(self, *, as_id: int) -> Any:
        return self.client.post(
            "/v1/search",
            headers=_headers(self.tenant_id, as_id),
            json={"query": fs.QUERY, "kb_ids": [self.kb_id]},
        )

    def ask(self, *, as_id: int) -> Any:
        return self.client.post(
            "/v1/chat/stream",
            headers=_headers(self.tenant_id, as_id),
            json={"question": fs.QUESTION, "kb_ids": [self.kb_id]},
        )

    def remove(self, document_id: int) -> Any:
        return self.client.delete(
            f"/v1/documents/{document_id}", headers=_headers(self.tenant_id, self.admin_id)
        )

    # ------------------------------------------------------------------- 驱动器

    def drain(
        self,
        *,
        stop_after: int | None = None,
        handlers: Mapping[JobKind, JobHandler] | None = None,
    ) -> list[tuple[str, str, int]]:
        return fs.drain(
            self.factory,
            self.handlers if handlers is None else handlers,
            worker_id="flow-stack-worker",
            stop_after=stop_after,
        )

    # ------------------------------------------------------------------- 库面读
    # 窄读形状（只取列 + 枚举 CAST，规矩 11）两档只许有一份，所以全部转手共用件。

    def version_flags(self, version_id: int) -> tuple[bool, str]:
        return fs.version_flags_of(self.factory, version_id)

    def document_pointer(self, document_id: int) -> tuple[int | None, Any]:
        return fs.document_pointer_of(self.factory, document_id)

    def chunk_rows(self, document_id: int) -> int:
        return fs.chunk_count_of(self.factory, document_id)

    def ir_coords(self, version_id: int) -> tuple[Any, Any, Any, Any]:
        return fs.ir_coords_of(self.factory, version_id)

    def raw_coords(self, document_id: int) -> tuple[str, str, int]:
        return fs.raw_coords_of(self.factory, document_id)

    def jobs(self, *, document_id: int | None = None) -> tuple[fs.JobRow, ...]:
        return fs.jobs_of(self.factory, document_id=document_id)

    def ledger(self, document_id: int) -> dict[int, LedgerRow]:
        """逐行逐列快照，键是 `job_id`。

        主链那一发有**两条** ACL_RECOMPUTE 行（intake 一条、激活后再排一条），按 kind 建表会让
        「台账逐字不变」那条断言只看得到后写入的那一行——键 collide 的账目比少一列更坏，
        因为它绿得像是比过了。
        """
        job_ids = [row.job_id for row in fs.jobs_of(self.factory, document_id=document_id)]
        with self.factory() as session:
            return {job_id: LedgerRow(*sp.job_view(session, job_id)) for job_id in job_ids}

    def kind_to_job(self, document_id: int) -> dict[str, int]:
        """kind → job_id。只在「此刻每档恰好一行」的用例里用（中段冻结那两发）。"""
        return {row.kind: row.job_id for row in fs.jobs_of(self.factory, document_id=document_id)}

    def index_state(self, document_id: int) -> list[dict[str, Any]]:
        """显式 `Strong` 的文档级索引侧窄读，**不带可见性与主体条件**。

        复用 `sp.index_rows` 而不是自己拼一次 `client.query`：那条一致性级别是规矩 13
        在全仓唯一的量具，两处各拼就会漂成「一个读到 Strong、另一个没读到」。
        """
        return sp.index_rows(
            self.index_client,
            tenant_id=self.tenant_id,
            document_id=document_id,
            collection=FLOW_COLLECTION,
        )


# ---------------------------------------------------------------- 夹具与装配


@pytest.fixture(scope="module")
def conns() -> Iterator[worker.Connections]:
    """三样真客户端出自生产装配根，喂的是本档自己的 `FLOW`（集合名与档位都在里面）。"""
    with worker.open_connections(FLOW, ObjectStoreConfig.from_settings(FLOW)) as opened:
        yield opened


@pytest.fixture(scope="module")
def factory(conns: worker.Connections) -> sessionmaker[Session]:
    """`create_app` 与 `drain` 共用同一个工厂，因而共用同一个连接池。

    `Connections.session_factory` 声明成 `Callable[[], Session]` 而这里要 `sessionmaker`。
    断的是装配根真交出什么，不是用 cast 遮掩（口径同 `test_mainline_stack_server.py:http`）。
    """
    made = conns.session_factory
    assert isinstance(made, sessionmaker)
    return made


@pytest.fixture(scope="module")
def index(conns: worker.Connections) -> Iterator[Any]:
    """按真 spec 的维度建本档那枚集合，退出时 drop（只 drop 自己那个）。"""
    vc.ensure_collection(conns.index_client, collection=FLOW_COLLECTION, dim=sp.SPEC.dim)
    try:
        yield conns.index_client
    finally:
        vc.drop_collection(conns.index_client, collection=FLOW_COLLECTION)


@pytest.fixture(scope="module")
def store(conns: worker.Connections) -> tuple[Any, str]:
    """桶由部署侧预置（`api/documents.py` 明写端点不建桶），所以现场自己造齐这个前提。"""
    ensure_bucket(conns.store_client, bucket=conns.store_bucket)
    return conns.store_client, conns.store_bucket


@pytest.fixture(scope="module")
def handlers(
    conns: worker.Connections, index: Any, store: tuple[Any, str]
) -> Mapping[JobKind, JobHandler]:
    """生产那张五格注册表，接的是真客户端。少一格不会报错，只会让某一跳安静 pending。"""
    built = worker.build_handlers(
        FLOW, client=index, store=store[0], bucket=store[1], sinks=worker.build_sinks()
    )
    assert set(built) == set(_FLOW_KINDS), (
        "注册表不是五格：串链会在某一跳安静停住，而红话看起来像端点坏了"
    )
    return built


@pytest.fixture(scope="module")
def http(factory: sessionmaker[Session]) -> Iterator[TestClient]:
    """真应用。**除 `session_factory` 外一个缝都不注入**：注入即替身，本档要的是真上游。

    档位名来自 `FLOW`（`llm_model=_MODEL`），生成与重排都在请求期现造客户端。
    """
    with TestClient(create_app(FLOW, session_factory=factory)) as client:
        yield client


@pytest.fixture(autouse=True)
def clean(conns: worker.Connections) -> Iterator[None]:
    """每例前后各清一次本档那三个租户（跑前跑后各一次，同步 L 的隔离纪律）。

    按 slug 反查 id 而不是写死 id 段：崩溃后重跑仍清得掉。索引行靠集合级隔离 + 租户谓词，
    不在这里 drop 集合——建集合的代价比一发用例大，而三发用例的断言全按自己的 document_id 读。
    """
    sp.wipe(conns, FLOW_SLUGS)
    yield
    sp.wipe(conns, FLOW_SLUGS)


#: 与 `FLOW_SLUGS` **按下标对齐**。平行表而不是字典：字典把「谁用哪个 slug」藏进值里，
#: 而三发用例读到的都是同一个 tag 串——红在 `KeyError` 上看不出是谁漏了，
#: 下标取用当场 IndexError 才指得回那份表。（它曾也对齐一张 `_DEPT_RANGES`，见上面那段沿革。）
_FLOW_TAGS = ("chain", "freeze", "tombstone")


@pytest.fixture
def flow_world(
    factory: sessionmaker[Session],
    http: TestClient,
    handlers: Mapping[JobKind, JobHandler],
    store: tuple[Any, str],
    index: Any,
) -> Callable[[str], StackWorld]:
    """按 tag 现开一个世界（管理员 / 同部门同事 / 别部门局外人 + 一个库）。

    交回来的是**构造函数**而不是现成的世界：「用哪套隔离边界」是使用例的主张，写进夹具名就等于
    让夹具替读者选参照系。三发用例各自一个租户，同一枚集合里三批行互不可见（谓词带 tenant_id）。
    """

    def _open(tag: str) -> StackWorld:
        slot = _FLOW_TAGS.index(tag)
        slug = FLOW_SLUGS[slot]
        with factory() as scope:
            tenant = f.make_tenant(scope, slug)
            kb = f.make_kb(scope, tenant, slug=f"flow-{tag}")
            finance = f.make_department(scope, tenant, "财务部")
            legal = f.make_department(scope, tenant, "法务部")
            admin = f.make_user(
                scope,
                tenant,
                f"{tag}-admin",
                role=UserRole.KB_ADMIN,
                primary_dept_id=finance.id,
            )
            mate = f.make_user(scope, tenant, f"{tag}-mate", primary_dept_id=finance.id)
            outsider = f.make_user(scope, tenant, f"{tag}-outsider", primary_dept_id=legal.id)
            seeded = (
                int(tenant.id),
                int(admin.id),
                int(mate.id),
                int(outsider.id),
                int(kb.id),
            )
            scope.commit()
        return StackWorld(
            factory=factory,
            client=http,
            handlers=handlers,
            index_client=index,
            store=store,
            tenant_id=seeded[0],
            admin_id=seeded[1],
            mate_id=seeded[2],
            outsider_id=seeded[3],
            kb_id=seeded[4],
        )

    return _open


# ------------------------------------------------------------------ 主链（一发走完）


def test_a_real_upload_walks_receipt_to_citation_and_freezes_all_four_faces(
    flow_world: Callable[[str], StackWorld],
) -> None:
    """真 multipart 字节 → 四跳 → 六个读面 → 软删 → 原件仍在桶里。步骤序与 Lite 同，判定同。"""
    world = flow_world("chain")

    # --- 1. 上传：回执九键，200 只代表受理 ---
    accepted = world.upload(fs.FLOW_MD, fs.FLOW_NAME)
    assert accepted.status_code == 200, accepted.text
    receipt = accepted.json()["data"]
    assert set(receipt) == EXPECTED_FIELDS
    assert receipt["deduped"] is False
    assert receipt["job_id"] is not None
    document_id = int(receipt["document_id"])
    version_id = int(receipt["version_id"])
    assert world.version_flags(version_id) == (False, VersionStatus.PARSING.value)

    # --- 2. 真 worker 把四跳跑完 ---
    rounds = fs.succeeded_only(world.drain())
    #: 先把实测序打出来再断：与本文件那张表不符时，**改的是这张表并写进 rules**（先例处置口径），
    #: 而不是让用例去迁就 Lite。红话里没跑的那几轮看不见，`-s` 下这行就是读数本体。
    sp.report(f"真库领取序：{rounds}")
    assert rounds == _CHAIN_ORDER

    assert world.version_flags(version_id) == (True, VersionStatus.READY.value)
    assert world.document_pointer(document_id) == (version_id, None)

    # --- 3. 列表：第一枚带 `meta` 的成功体 ---
    listed = world.list_docs(as_id=world.mate_id)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert set(body) == {"success", "data", "meta"}
    assert set(body["data"]) == fs.LIST_KEYS
    assert set(body["meta"]) == fs.META_KEYS
    rows = body["data"]["documents"]
    assert [row["document_id"] for row in rows] == [document_id]
    assert all(set(row) == fs.LIST_ELEMENT_KEYS for row in rows)
    assert body["meta"] == {"has_more": False, "next_before_id": document_id}

    # --- 4. 详情：十四键，且与回执逐键对齐（`status` 刻意不在等值串里）---
    detail = world.detail(document_id, as_id=world.mate_id).json()["data"]
    assert set(detail) == fs.DETAIL_KEYS
    for key in ("document_id", "file_sha256", "size_bytes", "mime_type", "version_no"):
        assert detail[key] == receipt[key], f"详情与回执在 `{key}` 上分叉"
    assert detail["status"] == VersionStatus.READY.value
    assert detail["current_version_id"] == version_id
    assert detail["title"] == "差旅报销制度"
    assert detail["acl_level"] == "department"
    for key in fs.LIST_ELEMENT_KEYS:
        assert rows[0][key] == detail[key], f"列表与详情的 `{key}` 不是同一份读数"

    # --- 5. 召：真 reranker 的第一次串链读数 ---
    mine = world.search(as_id=world.mate_id).json()["data"]
    assert mine["chunks"], "同事召不回——本篇就没进索引，后面的负断言全都恒真"
    assert document_id in {hit["document_id"] for hit in mine["chunks"]}
    assert {hit["version_id"] for hit in mine["chunks"]} == {version_id}
    assert {hit["title"] for hit in mine["chunks"]} == {"差旅报销制度"}
    #: 这两枚同时在场才是「`BailianReranker` 在串链里真的出了图」：替身档注入 `identity_reranker`，
    #: 那条缝给不出 `source == "reranked"`，也永远不带 `rerank_failed`。
    assert mine["degraded"] == [], f"真重排没成：{mine['degraded']}"
    assert {hit["source"] for hit in mine["chunks"]} == {"reranked"}

    outsider = world.search(as_id=world.outsider_id).json()["data"]
    assert outsider["chunks"] == [], "别部门的人召得回：收权没生效"
    #: `acl_dropped` 的定义是「表达式放行、结果侧被拦下」。0 说的是**服务端自己**的过滤表达式挡住了
    #: （`dense_hits == 0` 与它并列才完整），我方第二道兜底闸没参与——Lite 上分不出这两件事。
    assert outsider["acl_dropped"] == 0, outsider
    assert outsider["dense_hits"] == 0

    # --- 6. 索引侧主体集：授权**前**的基线（没有它，下面那句「不在前集合」是恒真）---
    granted_ref = principal_ref(PrincipalType.USER, world.outsider_id)
    before_rows = world.index_state(document_id)
    assert before_rows, "索引侧零行：主体串与 acl_version 的对比全是恒真"
    before_refs = _principal_union(before_rows)
    before_versions = _acl_versions(before_rows)
    assert granted_ref not in before_refs
    assert len(before_versions) == 1, f"同批行 acl_version 分叉：{sorted(before_versions)}"
    sp.report(f"授权前主体 {sorted(before_refs)}，acl_version {sorted(before_versions)}")

    granted = world.grant(document_id, user_id=world.outsider_id)
    assert granted.status_code == 200, granted.text
    grant_body = granted.json()["data"]
    assert set(grant_body) == fs.GRANT_KEYS
    assert grant_body["result"] == fs.GRANT_CREATED
    assert grant_body["job_id"] is not None, "同一事务没派出 ACL_RECOMPUTE：授权永不上效"
    assert fs.succeeded_only(world.drain()) == [JobKind.ACL_RECOMPUTE.value]

    #: 这一步在 Lite 上是断不出来的：那边 `query` 读的是自己刚写的进程内状态。真 standalone 上
    #: 「授权加了却永不上效」是步 Q 那个 bug 的原样症状，只有显式 `Strong` + 真集合能读到。
    after_rows = world.index_state(document_id)
    after_refs = _principal_union(after_rows)
    assert granted_ref in after_refs, "授权没上效到索引（步 Q 那笔写侧 bug 的形状）"
    assert before_refs < after_refs, f"主体集没长全：{sorted(before_refs)} -> {sorted(after_refs)}"
    after_versions = _acl_versions(after_rows)
    assert len(after_versions) == 1, f"重算只刷了一半行：{sorted(after_versions)}"
    assert after_versions != before_versions, "principals 变了而 acl_version 没变（规矩 16 被破）"
    sp.report(f"授权后主体 +{granted_ref}")
    sp.report(f"acl_version {sorted(before_versions)} -> {sorted(after_versions)}")

    # --- 7. 引：局外人召得回，且角标回溯得到这一篇 ---
    again = world.search(as_id=world.outsider_id).json()["data"]
    assert document_id in {hit["document_id"] for hit in again["chunks"]}, "授权没上效"
    frames = fs.frames_of(world.ask(as_id=world.outsider_id))
    assert frames[0][0] == "meta" and frames[-1][0] == "done"
    done = fs.frame_of(frames, "done")
    assert set(done) == set(PRODUCED_COLUMNS) | {"role", "ordinal"}
    assert done["refusal_reason"] is None
    #: 档位落地的读数（替身档那里 `model` 是剧本给的，永远等于链首）：请求的、实际出图的、
    #: 档位配置里的三个数在这一发里必须是同一个串。
    assert done["requested_model"] == _MODEL
    assert done["model"] == _MODEL, f"实际出图的不是请求的档位：{done['model']}"
    assert done["is_degraded"] is False, f"真链路上降级了：{done}"
    #: 真模型不照剧本答，所以这里断的是**边**而不是内容：delta 拼接是落库正文的前缀
    #: （不是相等——那是替身档 `ANSWER_TEXT` 那条，本档不主张答案质量）。
    deltas = fs.joined_deltas(frames)
    content = str(done["content"])
    assert deltas, "一帧带正文的 delta 都没有"
    assert content.startswith(deltas), "done 帧交的正文与流里吐出的不是同一份"

    citations = done["citations"]
    assert len(citations) > 1, f"分块只切出一块，本串的集合断言因此恒真：{citations}"
    assert [c["number"] for c in citations] == list(range(1, len(citations) + 1))
    assert {c["document_id"] for c in citations} == {document_id}
    assert {c["version_id"] for c in citations} == {version_id}

    # --- 8. 软删：一次动作同时冻结「排、召、引、读」四个面 ---
    ledger = world.ledger(document_id)
    assert {row.status for row in ledger.values()} == {JobStatus.SUCCEEDED.value}

    removal = world.remove(document_id).json()["data"]
    assert set(removal) == fs.REMOVAL_KEYS
    assert removal["document_id"] == document_id
    assert removal["already_applied"] is False
    assert removal["deleted_at"] is not None
    assert removal["jobs_rejected"] == 0, "链已跑完 ⇒ 没有 pending 行可冻"
    #: 真库上的「逐字不改写」比替身级多三列（`finished_at` / `run_after` / `max_attempts`）：
    #: `discard_pending` 声称只写三列，这一格是那句声称在 InnoDB 上的反证位（规矩 12 的回读）。
    assert world.ledger(document_id) == ledger, "已 succeeded 的作业被删除改写了一个字节"

    # 面一（排）
    assert world.drain() == []
    # 面二（召）：摘它的是引用层，不是索引删除，也不是 ACL
    recalled = world.search(as_id=world.mate_id).json()["data"]
    assert recalled["chunks"] == []
    assert recalled["dense_hits"] > 0
    assert set(recalled["dropped"]) == {fs.DROP_DOCUMENT_DELETED}
    assert sum(recalled["dropped"].values()) > 0
    assert recalled["acl_dropped"] == 0, "不是 ACL 层摘的：两族顶替了就查不出该动哪道闸"
    assert world.index_state(document_id), "索引行没了：那证的就不是引用层谓词"
    # 面三（引）：全摘 ⇒ 拒答，且**没烧模型**（`model is None` 是直接证据，替身档只能数 calls）
    refused = fs.frame_of(fs.frames_of(world.ask(as_id=world.mate_id)), "done")
    assert refused["refusal_reason"] == fs.REFUSAL_ALL_DROPPED
    assert refused["citations"] == []
    assert refused[_REFUSAL_MODEL_KEY] is None, "拒答烧了生成：「没来源就不编造」那条定案没有量具"
    assert refused["is_degraded"] is True
    # 面四（读）
    gone = world.detail(document_id, as_id=world.mate_id)
    assert gone.status_code == 404, gone.text
    assert gone.json()["error"]["code"] == "not_found"
    assert world.list_docs(as_id=world.mate_id).json()["data"]["documents"] == []

    # --- 墓碑只写 `deleted_at`，其余一个字节都不洗 ---
    assert world.version_flags(version_id) == (True, VersionStatus.READY.value)
    pointer_version, tombstone = world.document_pointer(document_id)
    assert (pointer_version, tombstone.isoformat()) == (version_id, removal["deleted_at"])

    # --- 幂等重放：真 InnoDB 上的第二发（替身级同一条判据跑在内存列上）---
    replay = world.remove(document_id).json()["data"]
    assert replay["already_applied"] is True
    assert replay["jobs_rejected"] == 0, "第二次删除不得再冻任何作业"
    assert replay["deleted_at"] == removal["deleted_at"], "重放回了自己的时钟：改写了已发生的事实"
    assert world.ledger(document_id) == ledger, "重放把终态行又刷了一遍"

    # --- 原件仍在桶里（`removal.py` 口径四「不碰对象」的第一次真读数）---
    #: 替身档的桶是 `FakeStorage`，那条断言读的是「没人调用 remove_object」；这里读的是**真对象
    #: 仍在，且字节与摘要与库里那三列逐字对齐**——「可撤销」而不是「只能重灌」靠的是这一格。
    object_key, digest, size_bytes = world.raw_coords(document_id)
    blob = fetch_bytes(world.store[0], bucket=world.store[1], key=object_key)
    assert len(blob) == size_bytes, f"字节数与库里那列分叉：{len(blob)} vs {size_bytes}"
    assert hashlib.sha256(blob).hexdigest() == digest, "`file_sha256` 记的不是桶里那份字节"
    assert blob == fs.FLOW_MD.encode("utf-8")
    sp.report(f"软删后原件仍可读：{len(blob)} 字节，摘要与 `file_sha256` 逐字相同")


# ------------------------------------------------- 冻结时点 (a)：删除落在链路中段


def test_a_removal_mid_chain_freezes_the_pending_backlog_on_real_innodb(
    flow_world: Callable[[str], StackWorld],
) -> None:
    """**冻结时点 (a)**：PARSE 已 `succeeded`、CHUNK 与 ACL 仍 pending 时删掉 A。

    判据与逐格理由在 `test_documents_flow.py` 同位用例（含「对照篇为何必须有」与
    「归属表为何要跑完之后取」）。本档多出来的是三列真库读数：`attempts == 0`、
    `finished_at` 非空、`run_after is None`——`discard_pending`「只写 status/last_error/
    finished_at 三列」这句话，此前在两种引擎上都没有逐列证据。
    """
    world = flow_world("freeze")
    a = world.upload(fs.FLOW_MD, fs.FLOW_NAME).json()["data"]
    b = world.upload(fs.PEER_MD, fs.PEER_NAME).json()["data"]
    a_id, b_id = int(a["document_id"]), int(b["document_id"])
    a_version, b_version = int(a["version_id"]), int(b["version_id"])
    assert a["file_sha256"] != b["file_sha256"], "两篇正文撞了，对照篇就不成其为对照"

    assert fs.succeeded_only(world.drain(stop_after=1)) == [JobKind.PARSE.value]
    kinds = world.kind_to_job(a_id)
    assert fs.statuses(world.jobs(document_id=a_id)) == {
        JobKind.PARSE.value: JobStatus.SUCCEEDED.value,
        JobKind.ACL_RECOMPUTE.value: JobStatus.PENDING.value,
        JobKind.CHUNK.value: JobStatus.PENDING.value,
    }, "中段形状不对：后面那句「冻住两行」就没有参照"
    before = world.ledger(a_id)

    removal = world.remove(a_id).json()["data"]
    assert removal["jobs_rejected"] == 2, "只该冻住那两行 pending"
    after = world.ledger(a_id)
    for kind in (JobKind.ACL_RECOMPUTE, JobKind.CHUNK):
        row = after[kinds[kind.value]]
        assert row.status == JobStatus.REJECTED.value
        assert row.last_error is not None
        assert row.last_error.startswith(fs.HTTP_FREEZE_PREFIX), (
            f"{kind.value} 的留痕不是 HTTP 侧那一族：{row.last_error!r}"
        )
        #: 判死不烧尝试次数，而这两行**从没被领过**——非 0 意味着这行被 claim 过，
        #: 那「pending 定点终态化」与「跑过一轮回 rejected」就在这个形状里混成一件事（规矩 10）。
        assert row.attempts == 0, f"{kind.value} 的 attempts={row.attempts}：它被领过，参照系换了"
        assert row.finished_at is not None, "终态行没写终态时刻：`GET /v1/jobs/{id}` 会报「还在跑」"
        #: 这格**不是**判别位（这两行 `run_after` 本为 NULL，「不清」与「清成 NULL」读不出差）。
        #: 判别位是下面那条 ledger 逐字相等。留它是为了让「终态行不带下次可跑时间」有个落点。
        assert row.run_after is None
    assert after[kinds[JobKind.PARSE.value]] == before[kinds[JobKind.PARSE.value]], (
        "已 succeeded 的行被改写了一个字节"
    )

    rest = world.drain()
    assert rest, "对照篇也没被领走：worker 停了，A 那半什么都没证"
    owner = {row.job_id: row.document_id for row in world.jobs()}
    assert [owner[job_id] for _kind, _status, job_id in rest] == [b_id] * len(rest)
    assert fs.succeeded_only(rest) == _CHAIN_ORDER
    sp.report(f"对照篇 B 在 A 被冻结后跑完六轮：{rest}")
    assert world.version_flags(b_version) == (True, VersionStatus.READY.value)
    assert world.version_flags(a_version) == (False, VersionStatus.PARSING.value)
    assert world.chunk_rows(a_id) == 0


# ------------------------------------ 冻结时点 (b)：墓碑落在某一跳被委托之前


def test_a_tombstone_landed_while_a_hop_was_running_is_caught_at_its_entry(
    flow_world: Callable[[str], StackWorld],
) -> None:
    """**冻结时点 (b)**：作业已 `running`、handler 一条 SQL 未发时落墓碑，由入口判定接住。

    机关是**包一层 PARSE handler**（不是 Lite 那个存储钩子）：`run_once` 领取后先提交释放锁，
    那一刻库里这行已是 `running`，而 `hop_parse` 还没开始。为什么必须挪落点、挪动的代价是什么，
    写在模块 docstring 第 3 节——**别把这一发读成「死锁已排除」**，它刻意不构成对交错的任何主张。

    四件可查的事：PARSE 落 `rejected` 且留痕是 worker 那一族（`JobDocumentDeletedError:`）而
    **不以** HTTP 那一族开头——两族在同一发里并列在场，规矩 10 才有用例本体；同一发那条 ACL 行
    反过来以 `document_deleted:` 打头，不带类名前缀；CHUNK 一行都不存在（不是「排出来了但没冻住」，
    与 Lite 差在这一格）；两个 `attempts` 分开：PARSE 是 1（真被领过一次），ACL 是 0（HTTP 侧
    判死不烧计数）。
    """
    world = flow_world("tombstone")
    receipt = world.upload(fs.FLOW_MD, fs.FLOW_NAME).json()["data"]
    document_id = int(receipt["document_id"])
    version_id = int(receipt["version_id"])

    stamps: list[tuple[int, dict[str, Any]]] = []

    def _delete_before_the_hop_touches_anything() -> None:
        response = world.remove(document_id)
        stamps.append((response.status_code, response.json()))

    inner = world.handlers[JobKind.PARSE]

    def guarded(session: Session, job: ClaimedJob) -> None:
        _delete_before_the_hop_touches_anything()
        inner(session, job)

    wrapped: dict[JobKind, JobHandler] = dict(world.handlers)
    wrapped[JobKind.PARSE] = guarded

    first = world.drain(stop_after=1, handlers=wrapped)
    assert [(kind, status) for kind, status, _job in first] == [
        (JobKind.PARSE.value, JobStatus.REJECTED.value)
    ]
    #: 机关真的响了：没有这两行，整发用例可以靠夹具次序假绿，而红的时候看起来像业务判错。
    assert len(stamps) == 1, "钩子没响：墓碑落点不在委托之前，这一发什么都没测"
    status_code, removal_body = stamps[0]
    assert status_code == 200, removal_body
    removal = removal_body["data"]
    assert removal["already_applied"] is False
    assert removal["jobs_rejected"] == 1, "那一刻 pending 的只有 intake 那条 ACL"

    kinds = world.kind_to_job(document_id)
    assert set(kinds) == {JobKind.PARSE.value, JobKind.ACL_RECOMPUTE.value}, (
        "CHUNK 竟然存在：PARSE 没在入口被接住，而是排出了下游"
    )
    ledger = world.ledger(document_id)

    parse = ledger[kinds[JobKind.PARSE.value]]
    assert parse.status == JobStatus.REJECTED.value
    assert parse.last_error is not None
    assert parse.last_error.startswith(fs.WORKER_TOMBSTONE_PREFIX), (
        f"留痕不是 handler 入口那一族：{parse.last_error!r}"
    )
    assert not parse.last_error.startswith(fs.HTTP_FREEZE_PREFIX)
    #: `attempts == 1` 与 `rejected` 并列才说得出「这是一次决定，不是一次故障」：
    #: 退避通道要烧到 `max_attempts` 才落 `failed`，永久通道第一轮就 `abandon`。
    assert parse.attempts == 1
    assert parse.finished_at is not None

    acl = ledger[kinds[JobKind.ACL_RECOMPUTE.value]]
    assert acl.status == JobStatus.REJECTED.value
    assert acl.last_error is not None
    assert acl.last_error.startswith(fs.HTTP_FREEZE_PREFIX)
    assert not acl.last_error.startswith(fs.WORKER_TOMBSTONE_PREFIX)
    assert acl.attempts == 0
    sp.report(f"两族并列 worker={parse.last_error[:34]!r} http={acl.last_error[:34]!r}")

    # 链子断在入口判定处：一个块都没写，一个 IR 坐标都没落，版本从未激活。
    assert world.chunk_rows(document_id) == 0
    assert world.ir_coords(version_id) == (None, None, None, None), (
        "PARSE 在墓碑之后还写了 IR 坐标——半途掐死留下了半个事实"
    )
    assert world.version_flags(version_id) == (False, VersionStatus.PARSING.value)
    pointer_version, tombstone = world.document_pointer(document_id)
    assert pointer_version is None
    assert tombstone is not None, "作业被判死了而文档没有墓碑：删除端点回过 200 吗"

    # 正对照：同一个驱动器一轮前刚领到东西，此刻领不到——不是「队列本来就空」。
    assert world.drain() == []
