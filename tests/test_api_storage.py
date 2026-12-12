r"""`api/storage.py` 那条依赖本身：客户端从哪来、什么时候关掉。

`test_api_documents.py` 测的是**上传的行为**，它全程走注入缝（`create_app(object_storage=stub)`），
所以本文件守的那三条在它里面根本不可见——而 `get_object_storage` 的真通路（`storage.py:47-52`）
在替身级覆盖率上就是空的那 5 行：`make test` 里没有任何一次真跑过它。三条各挡一种静默：

1. **注入缝短路真客户端**。不短路的话，测试夹具（`Settings(_env_file=None)`，凭据为空）会在
   `ObjectStoreConfig.from_settings` 的构造期抛裸 `ValueError` ⇒ 500。这条同时钉住「装配期不碰」：
   真造一次客户端才炸的写法，在这里表现为本用例红。
2. **未注入时每请求开一次、关一次**。`close_client` 不调就是连接泄漏，而泄漏在响应上看不见——
   响应照样 200。
3. **失败请求也关**。这是该依赖存在理由的一半（`storage.py` 的 docstring），而「异常路径也走到
   `finally`」这件事恰好是最容易在重构时丢的那一半。

**证明范围**：`open_client` / `close_client` 都是替身，本文件证的是**接线与次数**，不是
「真 RustFS 上关掉一个 Minio 客户端会发生什么」。后者的实现在 `services/storage/s3.py`，
真跑属 `test_storage_rustfs.py`（默认 skip，要 `RUN_INTEGRATION=1`）。别把本文件的绿读成
「SigV4 与连接回收已验证」。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import kb.api.storage as storage_mod
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
from factories import make_kb, make_tenant, make_user
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.main import create_app
from storage_fakes import _StubStorage

MD_NAME = "差旅制度.md"
MD_BODY = "# 差旅报销制度\n\n国内出差需提前一周申请。\n".encode()

#: 形状合法、值全是假的凭据。`ObjectStoreConfig.__post_init__` 只查长度（access ≥3、
#: secret ≥8），不查真伪，而本文件里 `open_client` 是替身——所以这三串既不会真去握手，
#: 也不构成任何可泄露的东西。真凭据只走进程环境变量（`kb-upstream-probe` 那条处方）。
FAKE_ENDPOINT = "rustfs.invalid:9000"
FAKE_ACCESS = "fake-access-key"
FAKE_SECRET = "fake-secret-key-at-least-8-bytes"


@dataclass(frozen=True, slots=True)
class _World:
    client: TestClient
    factory: sessionmaker[Session]
    tenant_id: int
    user_id: int
    kb_id: int


@contextmanager
def _world(
    tmp_path: Path,
    *,
    object_storage: Any | None,
    credentials: bool = True,
) -> Iterator[_World]:
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'storage.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as session:
        tenant = make_tenant(session, "acme")
        user = make_user(session, tenant, "alice")
        kb = make_kb(session, tenant, "hr")
        session.commit()
        seeded = (int(tenant.id), int(user.id), int(kb.id))

    defaults: dict[str, Any] = {"identity_source": "trusted_headers"}
    if credentials:
        defaults.update(
            s3_endpoint=FAKE_ENDPOINT,
            s3_access_key=FAKE_ACCESS,
            s3_secret_key=FAKE_SECRET,
        )
    app = create_app(
        Settings(_env_file=None, **defaults),
        session_factory=factory,
        object_storage=object_storage,
    )
    try:
        yield _World(
            client=TestClient(app),
            factory=factory,
            tenant_id=seeded[0],
            user_id=seeded[1],
            kb_id=seeded[2],
        )
    finally:
        engine.dispose()


def _upload(world: _World, *, kb_id: int | None = None) -> Any:
    return world.client.post(
        "/v1/documents",
        headers={"x-tenant-id": str(world.tenant_id), "x-user-id": str(world.user_id)},
        files={"file": (MD_NAME, MD_BODY, "text/markdown")},
        data={"kb_id": str(world.kb_id if kb_id is None else kb_id)},
    )


def test_the_injected_client_short_circuits_the_real_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """注入了替身就不该碰真通路——一次都不调 `open_client`，也不构造 `ObjectStoreConfig`。

    这里**故意不给凭据**（`credentials=False`）：`ObjectStoreConfig.from_settings` 在凭据为空时
    构造期就抛 `ValueError`，所以「注入缝漏了一个短路」的下场不是悄悄多用一个客户端，而是当场
    500。把这一点变成一个会红的断言，比写一句「装配期不碰客户端」的承诺耐用。
    """
    calls: list[str] = []

    def spy_open(config: Any) -> Any:
        calls.append("open")
        return _StubStorage()

    monkeypatch.setattr(storage_mod, "open_client", spy_open)
    stub = _StubStorage()

    with _world(tmp_path, object_storage=stub, credentials=False) as world:
        assert _upload(world).status_code == 200
        assert calls == []
        assert len(stub.objects) == 1, "写路径用的是注入的那个客户端"


def test_the_uninjected_path_opens_once_and_closes_after_the_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没注入 ⇒ 现开现关：一发请求恰好一次 open、一次 close，且对象真落在这个客户端上。

    `close` 一次而不是「调过就行」：`close` 两次意味着有两个客户端被同一请求持有，那是把
    连接池的账算错了；零次是泄漏。两个数都断，是因为变异「删掉 `finally`」与「把 `yield`
    写成两个」都只想让它红，不想让它红得含糊。
    """
    opened: list[_StubStorage] = []
    closed: list[str] = []

    def spy_open(config: Any) -> _StubStorage:
        client = _StubStorage()
        opened.append(client)
        return client

    def spy_close(client: Any) -> None:
        closed.append("close")

    monkeypatch.setattr(storage_mod, "open_client", spy_open)
    monkeypatch.setattr(storage_mod, "close_client", spy_close)

    with _world(tmp_path, object_storage=None) as world:
        assert _upload(world).status_code == 200

        assert len(opened) == 1
        assert closed == ["close"]
        assert len(opened[0].objects) == 1

        # 第二发：客户端不跨请求复用（`storage.py` 的「不要 2：不挂 app.state 常驻」）
        assert _upload(world).status_code == 200
        assert len(opened) == 2
        assert closed == ["close", "close"]
        assert opened[0] is not opened[1]


def test_a_rejected_request_still_closes_the_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """404（库不存在）那一发也必须关。「异常路径也关」是本依赖存在理由的一半。

    选 404 而不是 502 是有讲究的：404 是 `AppError` 走 `register_error_handlers` 的**正常返回**
    路径，FastAPI 照样会做依赖的 generator teardown；真要挑一条 teardown 都可能被绕过的路径，
    是客户端在响应开始前断开（anyio 取消），那一条 `TestClient` 造不出来，属未验清单。
    """
    closed: list[str] = []
    monkeypatch.setattr(storage_mod, "open_client", lambda _config: _StubStorage())
    monkeypatch.setattr(storage_mod, "close_client", lambda _client: closed.append("close"))

    with _world(tmp_path, object_storage=None) as world:
        missing_kb = world.kb_id + 1000
        response = _upload(world, kb_id=missing_kb)

        assert response.status_code == 404, response.text
        assert closed == ["close"], "失败的请求不该留下一条没关的连接"
