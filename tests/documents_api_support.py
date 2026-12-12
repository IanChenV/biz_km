"""`POST /v1/documents` 用例的共同夹具：一个文件库 + 一个存储替身 + 两个租户。

拆出来是因为这个端点的用例天然分两族（受理与账目 / 拒收面），而**种子的形状本身就是口径**：
两个租户、两个库、一个带主部门的活动用户、`identity_source=trusted_headers`、一个被调小的
`upload_max_bytes`。这些各写一遍，下一次改动必然只改一处，而两族用例就会对同一个世界给出
不同答案——最难归因的那种「测试自己漂移」。

名字不带下划线前缀（`build_world` / `upload` / `auth`）：跨模块引用的东西写不成私有名，`_` 前缀
在这里只剩误导。口径与 `acl_materialize_support.py` 一致。

**证明范围**：SQLite 文件库 + 内存对象存储替身。文件库不是洁癖——`def` 端点跑在线程池里，
而 `sqlite://` 内存库每条连接是一个独立空库，跨线程读不到刚 seed 的行。真 RustFS 上的 SigV4
与「桶不存在」的真实形状在 `test_storage_rustfs.py`（默认 skip）。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
from factories import make_department, make_kb, make_tenant, make_user
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.db.models.content import Document, DocumentVersion
from kb.db.models.identity import Tenant
from kb.db.models.job import IngestJob
from kb.main import create_app
from storage_fakes import _s3_error, _StubStorage

#: 比默认值（20MiB）小两个量级，好让 413 用例不必真造 20MiB 体。它**不是**对外承诺的上限
#: （默认值由 `test_config.py` 钉），只是让两道闸都可观测的一个配置。
UPLOAD_CAP = 1 << 16

#: 落在 `cap` 与 `cap + MULTIPART_FRAMING_ALLOWANCE_BYTES` 之间：预检放过、有界读断在半路。
BETWEEN_THE_GATES = 200 << 10
#: 超过 `cap + 1MiB` 余量：预检必然先拦下它。
OVER_THE_PRECHECK = 2 << 20

MD_BODY = "# 差旅报销制度\n\n国内出差需提前一周申请。\n".encode()
MD_NAME = "差旅制度.md"
MD_MIME = "text/markdown"

#: 同格式、**不同字节**的第二篇。用它的用例钉的是「内容不同就是两篇」，所以刻意不换扩展名
#: 也不换声明 mime——换了会把「不同字节」与「不同格式」两件事混进同一条断言，而后者另有归属
#: （`test_the_response_echoes_the_probed_mime_not_the_claimed_one`）。
OTHER_BODY = "# 月度考勤规则\n\n迟到三次记一次旷工。\n".encode()

#: 端点声明的 `data` 字段，九条逐字。这里写字面集合是刻意的：`IntakeResult` 加一个字段而
#: 文档与本用例都不动，是最省事的一种漂移（`docs/api.md` 与 `test_api_docs.py` 各钉一次）。
EXPECTED_FIELDS = frozenset(
    {
        "document_id",
        "version_id",
        "version_no",
        "status",
        "file_sha256",
        "size_bytes",
        "mime_type",
        "deduped",
        "job_id",
    }
)


class PutBrokenStorage(_StubStorage):
    """写不进去的对象存储（「桶没预置」那一族的替身）。

    子类而不是 monkeypatch：与 `test_ingest_intake.py` 的 `_DeleteBrokenStorage` 同一形状，
    覆盖点写在类上才看得见「只坏 put，其余照常」。
    """

    def put_object(self, *args: Any, **kwargs: Any) -> dict[str, Any]:  # noqa: ARG002
        raise _s3_error("NoSuchBucket")


@dataclass(frozen=True, slots=True)
class World:
    """一次用例的世界：文件库 + 存储替身 + 两个租户（跨租户那条要用第二个）。

    id 在 seed 的 Session 关闭前取成标量（同 `test_ingest_intake.py` 的理由：脏值用例会 expire
    行，之后碰 ORM 主键会为了读 id 而重载整行，撞上枚举列的行加载期炸点）。
    """

    client: TestClient
    storage: _StubStorage
    factory: sessionmaker[Session]
    tenant_id: int
    user_id: int
    kb_id: int
    other_kb_id: int

    def counts(self) -> tuple[int, int, int]:
        """(document, document_version, ingest_job) 行数，**另开一个 Session** 读。"""
        with self.factory() as session:
            return (
                count(session, Document),
                count(session, DocumentVersion),
                count(session, IngestJob),
            )


def count(session: Session, model: type) -> int:
    return int(session.scalar(select(func.count()).select_from(model)) or 0)


def auth(tenant_id: int, user_id: int) -> dict[str, str]:
    return {"x-tenant-id": str(tenant_id), "x-user-id": str(user_id)}


@contextmanager
def build_world(
    tmp_path: Path,
    *,
    settings_kwargs: Mapping[str, Any] | None = None,
    storage: _StubStorage | None = None,
    kb_status: str = "active",
) -> Iterator[World]:
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'documents.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as session:
        tenant = make_tenant(session, "acme")
        dept = make_department(session, tenant, 7, "财务部")
        user = make_user(session, tenant, "alice", display_name="张三", primary_dept_id=dept.id)
        kb = make_kb(session, tenant, "hr", status=kb_status)
        other = make_tenant(session, "other")
        other_kb = make_kb(session, other, "ops")
        seeded = (int(tenant.id), int(user.id), int(kb.id), int(other_kb.id))
        session.commit()

    stub = storage if storage is not None else _StubStorage()
    # 先组默认再让 override 覆盖，而不是 `**默认, **override`：后者会让用例传
    # `identity_source` 时撞上「multiple values for keyword argument」。这类冲突的坏处不是报错
    # （报错反而清楚），是它会诱导用例改去传别名参数，把配置项的名字本身改歪。
    defaults: dict[str, Any] = {
        "identity_source": "trusted_headers",
        "upload_max_bytes": UPLOAD_CAP,
    }
    defaults.update(settings_kwargs or {})
    settings = Settings(_env_file=None, **defaults)
    app = create_app(settings, session_factory=factory, object_storage=stub)
    try:
        yield World(
            client=TestClient(app),
            storage=stub,
            factory=factory,
            tenant_id=seeded[0],
            user_id=seeded[1],
            kb_id=seeded[2],
            other_kb_id=seeded[3],
        )
    finally:
        engine.dispose()


def upload(
    world: World,
    *,
    body: bytes = MD_BODY,
    name: str = MD_NAME,
    mime: str | None = MD_MIME,
    kb_id: Any = None,
    headers: dict[str, str] | None = None,
) -> Any:
    """一次标准 multipart 上传；`kb_id=None` 表示「用本租那个库」。"""
    data = {"kb_id": str(world.kb_id if kb_id is None else kb_id)}
    files: Any = {"file": (name, body, mime)} if mime is not None else {"file": (name, body)}
    return world.client.post(
        "/v1/documents",
        headers=headers if headers is not None else auth(world.tenant_id, world.user_id),
        files=files,
        data=data,
    )


def add_kb(world: World, slug: str) -> int:
    """在本租下再加一个知识库，返回它的 id（用新 Session，避免与请求线程共享 identity map）。"""
    with world.factory() as session:
        kb = make_kb(session, session.get(Tenant, world.tenant_id), slug)
        session.commit()
        return int(kb.id)
