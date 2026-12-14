"""文档授权写端的真依赖读数：真 MySQL 8.4 + 真 RustFS + 真 Milvus standalone + 真百炼。

跑法（前置：`make up-local-stack` 起的一次性隔离栈六件 healthy；凭据只进进程环境，
`DASHSCOPE_API_KEY` 经 `Settings()` 的 `.env` 生产路径流入，本文件从不读它）::

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=13336 \\
        S3_ENDPOINT=127.0.0.1:19020 MILVUS_URI=http://127.0.0.1:19532 \\
        uv run pytest tests/test_api_acl_server.py -q --no-cov -rs -s

`tests/test_api_acl.py`（替身级，39 条）证的是**端点与服务层的形状**：角色闸的次序、四种 `result`
只有两种派发、逐列回执、越界坐标 422、脏 `principal_type` 的 409、主体存在性的 422。那些判据
不需要真依赖，本文件**一条都不重抄**（重抄就是第二个真值源）。`reason` 的上界在这里也不重抄：
替身级有一条直接调 `add_grant` 的用例证服务层那一道（HTTP 通路上 pydantic 先挡，服务层那道结构上
到不了，但 P7 回调与运维脚本不过 pydantic）。本文件只量只有真依赖给得出的事：

1. **`GRANT_ADDED` / `GRANT_REVOKED` 第一次落真库**。两档在 `recompute.PLAN_TABLE` 里画了好几个
   阶段而零生产者，键串 `acl_recompute:grant_added:{doc}:grant:{grant_id}` 此前只在 SQLite 上
   拼出来过。这里逐列读回真行（`kind / status / document_id / version_id IS NULL / payload /
   dedupe_key`），并证明它**真的被 worker 领走跑完**——不是「队里躺着一行没人认」。
2. **「加得上」与「撤得下」第一次不是 Lite 读数**（规矩 13）。Lite 三档一致性都是「写完立刻读到
   新值」，撤销可见性那个约 0.2s 的窗口在 Lite 上根本复现不出来，所以「撤销后召不回」在替身级
   证的是编排把行发了出去，而不是**服务端把那批行改成了新主体集**。这里的读数出自真 standalone，
   检索侧与窄读侧都显式 `Strong`。
3. **`acl_grant` → `document_acl` → 索引 principals 三层同步收敛**，两个方向各一次。定案 4 说
   `document_acl` 是投影不是真相，此前只在 Lite 上由 `test_mainline_lite.py` 从 `effective_*`
   那一侧证过；这里是从 HTTP 写端进去、由 worker 重算、再被 `/v1/search` 读回来的整圈。
4. **「同一事务」在真 InnoDB 上的含义**（下面第 3 条用例，从替身级移过来的那条）。替身级
   **测了会测反**：pysqlite 只为 INSERT/UPDATE/DELETE 发隐式 `BEGIN`，不给 `SAVEPOINT` 发，于是
   `add_grant` 那个 `begin_nested()` 在 `RELEASE SAVEPOINT` 之后让连接脱离了事务，外层 `rollback()`
   成了 no-op，grant 行留在库里（2026-12-13 用裸 `sqlite3` 隔离量过：`in_transaction` 由 `True`
   变 `False`）。InnoDB 上 `RELEASE SAVEPOINT` 不提交外层事务，那才是这件事的真值所在处。
5. **HTTP 提交与 worker 领取是两条连接**：用例的次序（`POST` 返回 → 才 `drain`）本身就是一次
   真读数——`TestClient` 返回意味着 `get_session` 已提交，另一条连接上的 `run_once` 才看得见那行。
   SQLite 上这件事不可观察（`FOR UPDATE` 是 no-op，且替身级全程一条连接）。

读库前一律 `_rewound(session)`，那是真库逼出来的一行：InnoDB 默认 REPEATABLE READ 下快照建立在
事务的**第一次一致性读**上，而 HTTP 那侧的提交发生在两次读之间——不结束上一段事务，回读会拿到
派发前的旧账（规矩 15 的另一半：锁挡得住别人同时改，挡不住别人已经改完）。替身级没有这一行也能绿。

它**不主张**的东西，逐条是范围而不是遗漏：并发（两个管理员同时加同一条 grant 撞
`uq_acl_grant_document_principal` 的那一支、`_lock_document` 在真库上的实际串行性、HTTP 事务与
ACL 作业抢同一把 document 锁——用户裁决整族排除，属下一轮）；`dept_admin` 的范围授权（本轮
只放 `kb_admin` + `super_admin`）；撤销后索引残留的**上界**（只断「下一次读读不到」，不主张
「第几毫秒读不到」）；标签主体那条通路（`label` 需要 `label_assignment` 持有者才有意义，属 P7）；
答案质量。
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session, sessionmaker

import factories as f
import mainline_stack_support as sp
from kb.api.identity import TENANT_HEADER, USER_HEADER
from kb.core.errors import UpstreamError
from kb.db.models import AclGrant, DocumentAcl, IngestJob
from kb.db.models.enums import JobKind, JobStatus, UserRole
from kb.main import create_app
from kb.processes import worker
from kb.services.acl import grants as grants_module
from kb.services.storage import ObjectStoreConfig, ensure_bucket
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.workers import JobRunResult
from server_gate import module_gate

module_gate(
    flag=os.environ.get("RUN_INTEGRATION"),
    milvus_uri=sp.SETTINGS.milvus_uri,
    mysql_password=sp.SETTINGS.mysql_password,
    s3_access_key=sp.SETTINGS.s3_access_key,
    dashscope_api_key=sp.SETTINGS.dashscope_api_key,
    skip_reason=(
        "授权写端真跑需 RUN_INTEGRATION=1 + 真 MySQL / RustFS / Milvus standalone + 真百炼 key"
        "（`make up-local-stack` 的一次性隔离栈），四样前置由 tests/server_gate.py 逐项点名"
    ),
)

#: 自己的租户。不与 `sp.SLUGS` 共用：主文件的 teardown 会把对方留下的行带走，而本文件的主张里
#: 有「这篇文档在索引里有 N 行」这一类计数。
_SLUGS = ("l1api-acl-grantor",)
#: 查询文本**引用** `sp.QUERY` 而不是在这里重抄一遍字面量：同一个串才能让「端点召回」与
#: 「`sp.recall` 召回」说的是同一件事，而抄一次就是立第二个真值源（2026-12-13 审查里改的口，
#: 第一版写的是「私有名不能跨模块取」——判反了，`mainline_stack_support` 不做门控、导入无副作用）。

#: 成功回执恰好这三格（`docs/api.md` 的字段表与此对拍的是替身级那份，见 `test_api_acl.py`）。
_CHANGE_KEYS = frozenset({"result", "grant_id", "job_id"})
#: 只许进日志、不许进响应体的探针值（同 `tests/test_app.py:_LEAK_MARKER` 的用途，不复用它的常量：
#: 那个是 `test_app.py` 为 handler 本身立的读数，这里是**本端点**的错误通路，两处各断各的）。
_DETAIL_MARKER = "acl-dispatch-detail-DO-NOT-ECHO"


@dataclass(frozen=True)
class World:
    """一条跑通的链路留下的坐标。整模块共用一份——真依赖的上传 + 四跳作业很贵。

    `admin` 是 `kb_admin`：它既是上传者（所以召得回，是每条负断言的正对照）又是授权人。
    `outsider` 在**另一个部门**，且不在 `acl_grant` 里 —— 它是「这条授权到底生没生效」的探针。
    """

    tenant_id: int
    kb_id: int
    admin_id: int
    outsider_id: int
    outsider_dept_id: int
    document_id: int
    version_id: int


# --- 夹具：三样真客户端出自生产装配根，HTTP 侧一处注入都不给 --------------------


@pytest.fixture(scope="module")
def conns() -> Iterator[worker.Connections]:
    with worker.open_connections(sp.CHAIN, ObjectStoreConfig.from_settings(sp.CHAIN)) as opened:
        yield opened


@pytest.fixture(scope="module")
def index(conns: worker.Connections) -> Iterator[Any]:
    """按真 spec 的维度建真集合，退出时 drop（与主文件同一形状、同一集合名）。"""
    vc.ensure_collection(conns.index_client, collection=sp.COLLECTION, dim=sp.SPEC.dim)
    try:
        yield conns.index_client
    finally:
        vc.drop_collection(conns.index_client, collection=sp.COLLECTION)


@pytest.fixture(scope="module")
def store(conns: worker.Connections) -> tuple[Any, str]:
    ensure_bucket(conns.store_client, bucket=conns.store_bucket)
    return conns.store_client, conns.store_bucket


@pytest.fixture(scope="module")
def handlers(conns: worker.Connections, index: Any, store: tuple[Any, str]) -> dict[JobKind, Any]:
    """真注册表，六格齐全。本文件不顶任何一格——要的就是 `hop_acl` 那一格自己跑通。"""
    return worker.build_handlers(
        sp.CHAIN, client=index, store=store[0], bucket=store[1], sinks=worker.build_sinks()
    )


@pytest.fixture(scope="module")
def http(conns: worker.Connections) -> Iterator[TestClient]:
    """真应用，**上游缝一处都不注入**（口径同 `test_api_search_server.py` 的 `http`）。

    只有一处不同，而且是刻意的：`raise_server_exceptions=False`。第 3 条用例要让派发层抛错并读
    回**生产形状的信封**，默认值 `True` 会把异常抛回用例里，读不到「响应已经发出去了、库里却没
    留行」这个组合——而那正是本用例唯一要量的东西（沿用 `tests/test_app.py:107` 的取舍）。
    """
    factory = conns.session_factory
    assert isinstance(factory, sessionmaker)
    with TestClient(
        create_app(sp.CHAIN, session_factory=factory), raise_server_exceptions=False
    ) as client:
        yield client


@pytest.fixture(scope="module")
def world(
    conns: worker.Connections, index: Any, store: tuple[Any, str], http: TestClient
) -> Iterator[World]:
    """真字节 → 真四跳 → READY，整模块复用。跑前跑后各清一次。

    **必须是生成器夹具**，且 `yield` 要排在建库那个 `with` 之外：夹具自己那条 Session 若横跨整个
    模块，它的事务快照会停在上传那一刻，后面的用例就在旧视图里回读 HTTP 侧刚提交的 grant 行
    （InnoDB 的 REPEATABLE READ，不是 bug 而是隔离级别）。`test_api_search_server.py` 没碰到这件事
    只因它所有作业都在夹具内部排完。
    """
    sp.wipe(conns, sp.SLUGS + _SLUGS)
    with conns.session_factory() as scope:
        tenant = f.make_tenant(scope, _SLUGS[0])
        kb = f.make_kb(scope, tenant, slug="handbook")
        owner_dept = f.make_department(scope, tenant, 7201, "财务部")
        odd_dept = f.make_department(scope, tenant, 7202, "无关部门")
        admin = f.make_user(
            scope, tenant, "l1api-admin", role=UserRole.KB_ADMIN, primary_dept_id=owner_dept.id
        )
        outsider = f.make_user(scope, tenant, "l1api-outsider", primary_dept_id=odd_dept.id)
        scope.commit()

        raw = sp.MAIN_MD.encode("utf-8")
        response = sp.upload(
            http,
            tenant_id=tenant.id,
            user_id=admin.id,
            kb_id=kb.id,
            file_name="差旅报销制度.md",
            payload=raw,
            mime="text/markdown",
        )
        assert response.status_code == 200, response.text
        body = response.json()["data"]
        version_id = int(body["version_id"])
        document_id = int(body["document_id"])

        def observe(result: JobRunResult, elapsed: float) -> None:
            assert result.succeeded, f"{result.kind.value} 没跑成：{result.error!r}"

        sp.drain(
            scope, _bootstrap_handlers(index, store), worker_id="l1api-acl-boot", observe=observe
        )
        assert sp.status_of(scope, version_id)[0] == "ready"
        rows = sp.index_rows(conns.index_client, tenant_id=tenant.id, document_id=document_id)
        assert rows, "索引侧零行：后面的授权重算没有对象可刷"
        sp.report(
            f"链路就位：版本 {version_id} 文档 {document_id}，索引侧 {len(rows)} 行，"
            f"acl_version {sorted({int(row['acl_version']) for row in rows})}，"
            f"主体集 {sorted({ref for row in rows for ref in row[vs.PRINCIPALS_FIELD]})}"
        )
        coordinates = World(
            tenant_id=int(tenant.id),
            kb_id=int(kb.id),
            admin_id=int(admin.id),
            outsider_id=int(outsider.id),
            outsider_dept_id=int(odd_dept.id),
            document_id=document_id,
            version_id=version_id,
        )
    yield coordinates
    sp.wipe(conns, _SLUGS)


def _bootstrap_handlers(index: Any, store: tuple[Any, str]) -> dict[JobKind, Any]:
    """夹具自己那份注册表。

    不直接用 `handlers` 夹具：`world` 依赖它会把 `index` / `store` 的构造顺序绕成一个环，而
    建集合与灌数据本来就是同一个前置。两处调的是同一个生产函数，参数逐字相同。
    """
    return worker.build_handlers(
        sp.CHAIN, client=index, store=store[0], bucket=store[1], sinks=worker.build_sinks()
    )


@pytest.fixture
def session(conns: worker.Connections) -> Iterator[Session]:
    with conns.session_factory() as opened:
        opened.execute(select(1))
        yield opened


# --- 窄读：一律只取列、枚举走 CAST，不加载实体（规矩 11） ----------------------


def _rewound(session: Session) -> None:
    """结束上一段事务，让下一次读拿到新快照。判据见模块 docstring 倒数第二段。"""
    session.rollback()


def _grant_rows(
    session: Session, *, tenant_id: int, document_id: int
) -> list[tuple[int, str, str]]:
    rows = session.execute(
        select(
            AclGrant.id,
            cast(AclGrant.principal_type, String()),
            AclGrant.principal_ref,
        )
        .where(AclGrant.tenant_id == tenant_id, AclGrant.document_id == document_id)
        .order_by(AclGrant.id)
    ).all()
    return [(int(one[0]), str(one[1]), str(one[2])) for one in rows]


def _projection_refs(session: Session, *, tenant_id: int, document_id: int) -> frozenset[str]:
    rows = session.execute(
        select(DocumentAcl.principal_ref).where(
            DocumentAcl.tenant_id == tenant_id, DocumentAcl.document_id == document_id
        )
    ).scalars()
    return frozenset(str(one) for one in rows.all())


def _job_view(
    session: Session, job_id: int
) -> tuple[str, str, int | None, int | None, str | None, object, object]:
    """(kind, status, document_id, version_id, dedupe_key, payload, finished_at)。"""
    row = session.execute(
        select(
            cast(IngestJob.kind, String()),
            cast(IngestJob.status, String()),
            IngestJob.document_id,
            IngestJob.version_id,
            IngestJob.dedupe_key,
            IngestJob.payload,
            IngestJob.finished_at,
        ).where(IngestJob.id == job_id)
    ).one()
    return (
        str(row[0]),
        str(row[1]),
        None if row[2] is None else int(row[2]),
        None if row[3] is None else int(row[3]),
        None if row[4] is None else str(row[4]),
        dict(row[5]) if isinstance(row[5], dict) else row[5],
        row[6],
    )


def _job_count(session: Session, *, tenant_id: int, document_id: int) -> int:
    """本文档名下的作业总数（含终态行）。终态行只改状态不删行，所以这个数是**单调**的。"""
    return int(
        session.execute(
            select(func.count())
            .select_from(IngestJob)
            .where(IngestJob.tenant_id == tenant_id, IngestJob.document_id == document_id)
        ).scalar_one()
    )


def _pending_acl_jobs(session: Session, *, tenant_id: int) -> list[int]:
    return [
        int(one)
        for one in session.execute(
            select(IngestJob.id)
            .where(
                IngestJob.tenant_id == tenant_id,
                # 带 `.value`：列上存的是枚举 value（`enum_column` 的绑定处理替你折过一层），
                # 与替身级那份同名谓词 `tests/test_api_acl.py:acl_jobs` 逐字一致——两个文件读的是
                # 同一件事，写法分叉会让人怀疑「是不是真库上得换一种比法」。
                IngestJob.kind == JobKind.ACL_RECOMPUTE.value,
                IngestJob.status == JobStatus.PENDING.value,
            )
            .order_by(IngestJob.id)
        )
        .scalars()
        .all()
    ]


def _indexed_state(
    conns: worker.Connections, world: World
) -> dict[int, tuple[frozenset[str], int]]:
    """chunk_id → (该行的主体串, acl_version)。显式 `Strong`，不带可见性条件。"""
    rows = sp.index_rows(
        conns.index_client, tenant_id=world.tenant_id, document_id=world.document_id
    )
    return {
        int(row["chunk_id"]): (
            frozenset(str(ref) for ref in row[vs.PRINCIPALS_FIELD]),
            int(row["acl_version"]),
        )
        for row in rows
    }


# --- 出口：真 HTTP -------------------------------------------------------------


def _headers(world: World, user_id: int) -> dict[str, str]:
    return {TENANT_HEADER: str(world.tenant_id), USER_HEADER: str(user_id)}


def _grant(http: TestClient, world: World, **body: Any) -> tuple[int, dict[str, Any]]:
    return _send(http, world, "post", json=body)


def _send(http: TestClient, world: World, verb: str, **kwargs: Any) -> tuple[int, dict[str, Any]]:
    response = getattr(http, verb)(
        f"/v1/documents/{world.document_id}/acl",
        headers=_headers(world, world.admin_id),
        **kwargs,
    )
    return response.status_code, response.json()


def _revoke(http: TestClient, world: World, grant_id: int) -> tuple[int, dict[str, Any]]:
    response = http.delete(
        f"/v1/documents/{world.document_id}/acl/{grant_id}",
        headers=_headers(world, world.admin_id),
    )
    return response.status_code, response.json()


def _search(http: TestClient, world: World, user_id: int) -> tuple[int, dict[str, Any]]:
    response = http.post(
        "/v1/search",
        headers=_headers(world, user_id),
        json={"query": sp.QUERY, "kb_ids": [world.kb_id]},
    )
    return response.status_code, response.json()


def _drain(session: Session, handlers: dict[JobKind, Any], worker_id: str) -> list[JobRunResult]:
    def observe(result: JobRunResult, elapsed: float) -> None:
        sp.report(f"领到 {result.kind.value}（{elapsed:.0f}ms），succeeded={result.succeeded}")
        assert result.succeeded, f"{result.kind.value} 没跑成：{result.error!r}"

    return sp.drain(session, handlers, worker_id=worker_id, observe=observe)


# --- 1. 加授权：作业真落库、真被领走、人真召得回 --------------------------------


def test_a_grant_lands_in_the_real_queue_and_the_subject_starts_recalling(
    http: TestClient,
    conns: worker.Connections,
    session: Session,
    handlers: dict[JobKind, Any],
    world: World,
) -> None:
    """`GRANT_ADDED` 第一次在真库上走完整圈：HTTP 写 → 另一条连接领 → 真 standalone 刷 → 召回。"""
    ref = f"user:{world.outsider_id}"
    _rewound(session)
    before = _indexed_state(conns, world)
    assert before, "索引侧没有行，后面的「刷到了」就成了空转"
    assert all(ref not in refs for refs, _ in before.values()), f"基线里已经有 `{ref}`"
    assert _search(http, world, world.outsider_id)[1]["data"]["chunks"] == [], (
        "局外人授权前就召得回：这条用例的负断言没有对象"
    )

    jobs_before = _job_count(session, tenant_id=world.tenant_id, document_id=world.document_id)
    status, payload = _grant(
        http, world, principal_type="user", principal_id=world.outsider_id, reason="专项协作"
    )
    assert status == 200, payload
    data = payload["data"]
    assert set(data) == _CHANGE_KEYS
    assert data["result"] == "created"
    grant_id = int(data["grant_id"])
    job_id = int(data["job_id"])

    _rewound(session)
    # 那一格是**裸 id**（`acl_grant` 与 `document_acl` 两列都存原始标识，`user:7` 只活在索引里，
    # 见 `services/acl/grants.py` 模块口径五）。首稿在这里写的是 `ref`——它把 bug 当成了期望值，
    # 于是这一条在修复前也照样绿（这一格错了，而断言跟着一起错）。
    assert _grant_rows(session, tenant_id=world.tenant_id, document_id=world.document_id) == [
        (grant_id, "user", str(world.outsider_id))
    ]
    kind, job_status, document_id, version_id, key, blob, finished = _job_view(session, job_id)
    assert (kind, job_status, document_id) == ("acl_recompute", "pending", world.document_id)
    assert version_id is None, "ACL 作用域是文档，带上版本就是「只刷这一版」那个滞留形状"
    assert key == f"acl_recompute:grant_added:{world.document_id}:grant:{grant_id}"
    assert blob == {"trigger": "grant_added"}
    assert finished is None
    assert _job_count(session, tenant_id=world.tenant_id, document_id=world.document_id) == (
        jobs_before + 1
    )

    # 重放：InnoDB 上 `FOR UPDATE` 不是 no-op，那条锁定读读到的是真行，
    # 所以既不写第二行也不排第二作业
    replay = _grant(
        http, world, principal_type="user", principal_id=world.outsider_id, reason="专项协作"
    )[1]["data"]
    assert replay["result"] == "already"
    assert replay["job_id"] is None and int(replay["grant_id"]) == grant_id
    _rewound(session)
    assert _job_count(session, tenant_id=world.tenant_id, document_id=world.document_id) == (
        jobs_before + 1
    )
    sp.report(f"`GRANT_ADDED` 落真库：grant {grant_id} / job {job_id} / 键 {key}")

    drained = _drain(session, handlers, "l1api-acl-add")
    assert [item.kind.value for item in drained] == ["acl_recompute"], (
        f"这一轮领到的不是刚排的那条：{[item.kind.value for item in drained]}"
    )
    _rewound(session)
    assert _job_view(session, job_id)[1] == "succeeded"
    assert _pending_acl_jobs(session, tenant_id=world.tenant_id) == []

    after = _indexed_state(conns, world)
    assert set(after) == set(before), "重算改动了索引里的行数——它只该改主体集"
    assert all(ref in refs for refs, _ in after.values()), (
        f"有行没带上 `{ref}`：{sorted(cid for cid, (refs, _) in after.items() if ref not in refs)}"
    )
    # 规矩 16：`principals` 与 `acl_version` 同批。只加串不改版本 = 下一轮读成「版本没动」而永不重写
    assert {version for _, version in after.values()} == {
        next(iter(version for _, version in after.values()))
    }, "同一文档的行拿到了不同的 acl_version"
    assert {version for _, version in after.values()} != {
        version for _, version in before.values()
    }, "主体集变了而 acl_version 没动"
    assert ref not in {one for refs, _ in before.values() for one in refs}

    hit_status, hit = _search(http, world, world.outsider_id)
    assert hit_status == 200, hit
    assert hit["data"]["chunks"], "重算跑完了，局外人仍召不回"
    assert {(one["document_id"], one["version_id"]) for one in hit["data"]["chunks"]} == {
        (world.document_id, world.version_id)
    }
    assert _search(http, world, world.admin_id)[1]["data"]["chunks"], "正对照：上传者仍召得回"
    sp.report(
        f"授权后：局外人召回 {len(hit['data']['chunks'])} 条，"
        f"acl_version {sorted({version for _, version in after.values()})}"
    )

    cleanup = _revoke(http, world, grant_id)
    assert cleanup[1]["data"]["result"] == "revoked"
    _drain(session, handlers, "l1api-acl-add-cleanup")


# --- 2. 撤授权：投影摘行、索引摘串、人真召不回 ----------------------------------


def test_revoking_the_grant_is_what_stops_the_subject_from_recalling(
    http: TestClient,
    conns: worker.Connections,
    session: Session,
    handlers: dict[JobKind, Any],
    world: World,
) -> None:
    """部门型主体整圈走一遍，收尾在**撤销**——「撤得下」才是权限层的真主张。

    用 `department` 而不是复用上一条那个用户主体，两件事：主体串是符号引用 `department:7202`
    （查询期靠闭包展开命中，不在物化时摊开成人），以及每条用例自己把队列与账面清干净。
    """
    ref = f"department:{world.outsider_dept_id}"
    # 同一个主体的**两种写法**：`ref` 是索引侧的复合串，`raw` 是 `document_acl.principal_ref` 里
    # 那一格（`_align` 走 `parse_principal_ref(ref)[1]` 存裸 id，与 `acl_grant` 同一口径）。
    # 首稿两处都用 `ref`，于是 532 那句「重算没把 grant 投进 document_acl」在替身与真库里都只会
    # 红在**错的那一侧**——修好写侧后它才第一次真的在比投影。
    raw = str(world.outsider_dept_id)
    _rewound(session)
    assert raw not in _projection_refs(
        session, tenant_id=world.tenant_id, document_id=world.document_id
    ), "基线里已经有那个部门"
    assert _search(http, world, world.outsider_id)[1]["data"]["chunks"] == []

    status, payload = _grant(
        http, world, principal_type="department", principal_id=world.outsider_dept_id, reason="审计"
    )
    assert status == 200, payload
    grant_id = int(payload["data"]["grant_id"])
    job_id = int(payload["data"]["job_id"])
    _rewound(session)
    assert _job_view(session, job_id)[4] == (
        f"acl_recompute:grant_added:{world.document_id}:grant:{grant_id}"
    )
    _drain(session, handlers, "l1api-acl-dept")

    _rewound(session)
    granted_projection = _projection_refs(
        session, tenant_id=world.tenant_id, document_id=world.document_id
    )
    assert raw in granted_projection, "重算没把 grant 投进 `document_acl`"
    granted_state = _indexed_state(conns, world)
    assert all(ref in refs for refs, _ in granted_state.values())
    assert _search(http, world, world.outsider_id)[1]["data"]["chunks"], "部门授权没生效"

    revoke_status, revoke = _revoke(http, world, grant_id)
    assert revoke_status == 200, revoke
    assert set(revoke["data"]) == _CHANGE_KEYS
    assert revoke["data"]["result"] == "revoked"
    revoke_job_id = int(revoke["data"]["job_id"])
    assert revoke_job_id != job_id, "加与撤顶多了一条作业（两个键必须不同）"

    _rewound(session)
    assert _job_view(session, revoke_job_id)[4] == (
        f"acl_recompute:grant_revoked:{world.document_id}:grant:{grant_id}"
    ), "`GRANT_REVOKED` 第一次落真库，键串要逐字对上"
    assert _job_view(session, revoke_job_id)[5] == {"trigger": "grant_revoked"}
    _drain(session, handlers, "l1api-acl-revoke")

    _rewound(session)
    assert _grant_rows(session, tenant_id=world.tenant_id, document_id=world.document_id) == []
    assert raw not in _projection_refs(
        session, tenant_id=world.tenant_id, document_id=world.document_id
    ), "删了 grant 而行还留在投影里——定案 4 的「撤销的唯一含义」没成立"
    revoked_state = _indexed_state(conns, world)
    assert set(revoked_state) == set(granted_state), "撤销把索引行删掉了（该只改主体集）"
    assert all(ref not in refs for refs, _ in revoked_state.values())
    assert {version for _, version in revoked_state.values()} != {
        version for _, version in granted_state.values()
    }

    final_status, final = _search(http, world, world.outsider_id)
    assert final_status == 200, final
    assert final["data"]["chunks"] == [], "撤了权还召得回"
    assert _search(http, world, world.admin_id)[1]["data"]["chunks"], (
        "上传者召不回 ⇒ 那批行被整篇摘掉了，上一条负断言就成了假绿"
    )
    _rewound(session)
    assert _pending_acl_jobs(session, tenant_id=world.tenant_id) == []
    sp.report(
        f"部门授权往返完成：加 {grant_id} / 撤 {grant_id}，"
        f"acl_version 加后 {sorted({v for _, v in granted_state.values()})} "
        f"撤后 {sorted({v for _, v in revoked_state.values()})}"
    )


# --- 3. 同一事务：派发失败时 grant 行与作业行一起回滚 ---------------------------


def test_a_dispatch_failure_after_the_job_row_lands_rolls_the_grant_back(
    http: TestClient,
    session: Session,
    handlers: dict[JobKind, Any],
    monkeypatch: pytest.MonkeyPatch,
    world: World,
) -> None:
    """替身级测反了的那条在这里才是真值：`RELEASE SAVEPOINT` 不提交 InnoDB 的外层事务。

    包装而不是替换：真的 `dispatch_acl_change` 跑完（作业行**真的 INSERT 进了这个事务**），
    然后才抛。替换成直接抛的话「作业表零行」是句空话——什么都没写过，回没回滚都读不出区别。
    抛 `UpstreamError`（502 信封）而不是裸异常：要的是「失败已经发完响应、库里却没留行」这个
    组合，与 `api/storage.py` 那条「上游失败整条回滚」同一条通路。

    失败同时带一条 `detail`，为的是把「回显」这件事断在**正确的边界**上（2026-12-14 真栈首跑到
    这一行才炸出来的口径错）。首稿断的是「我方文案不回显」，那与 `core/errors.py` 的分工相反：
    `AppError.message` 就是面向用户的话术、原样进体（`failure_reads` 只把**非** `AppError` 的原文
    折成固定话术），真不回显的是 `detail`。按首稿写，一个正确地什么都不漏的实现必然红。
    """
    real = grants_module.dispatch_acl_change
    principal = world.outsider_id

    def _boom(*args: Any, **kwargs: Any) -> Any:
        dispatched = real(*args, **kwargs)
        assert dispatched is not None, "派发本身没排出来，本用例就无从谈回滚"
        raise UpstreamError(
            "派发之后的失败（用例注入）",
            detail={"marker": _DETAIL_MARKER, "job_pk": dispatched.id},
        )

    _rewound(session)
    jobs_before = _job_count(session, tenant_id=world.tenant_id, document_id=world.document_id)
    grants_before = _grant_rows(session, tenant_id=world.tenant_id, document_id=world.document_id)

    with monkeypatch.context() as mid:
        mid.setattr(grants_module, "dispatch_acl_change", _boom)
        status, payload = _grant(
            http, world, principal_type="user", principal_id=principal, reason="回滚验证"
        )
    assert status == 502, payload
    assert payload["error"]["code"] == "upstream_error"
    # 边界是「话术外发、detail 不外发」，两侧各一条：只断负侧的话，一个把 message 也掐掉的实现
    # 同样能过（那才是真坏了——客户端只能看见一个没有话的 502）。
    assert payload["error"]["message"] == "派发之后的失败（用例注入）"
    assert set(payload["error"]) == {"code", "message"}
    assert _DETAIL_MARKER not in str(payload)

    _rewound(session)
    assert _grant_rows(session, tenant_id=world.tenant_id, document_id=world.document_id) == (
        grants_before
    ), "派发失败而 grant 行留下了——`add_grant` 的 savepoint 提交掉了外层事务"
    assert _job_count(session, tenant_id=world.tenant_id, document_id=world.document_id) == (
        jobs_before
    ), "grant 回滚了而作业行留着：队里会躺一条指向不存在的授权的整文档重算"
    assert _pending_acl_jobs(session, tenant_id=world.tenant_id) == []

    status, payload = _grant(
        http, world, principal_type="user", principal_id=principal, reason="回滚验证"
    )
    assert status == 200, payload
    assert payload["data"]["result"] == "created"
    _rewound(session)
    assert _job_count(session, tenant_id=world.tenant_id, document_id=world.document_id) == (
        jobs_before + 1
    ), "正对照：不注入失败时两行都落得住，上面的零行不是「写路径本身坏了」"
    sp.report(
        f"派发失败回滚：grant {len(grants_before)} → 0 行、作业 +0；撤净后重发 → "
        f"grant {payload['data']['grant_id']} 作业 {payload['data']['job_id']}"
    )
    _drain(session, handlers, "l1api-acl-rollback")
    _rewound(session)
    cleanup = _revoke(http, world, int(payload["data"]["grant_id"]))
    assert cleanup[1]["data"]["result"] == "revoked"
    _drain(session, handlers, "l1api-acl-rollback-cleanup")
