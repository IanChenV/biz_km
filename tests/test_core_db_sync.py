"""同步 Session 装配：提交点归 HTTP 层，且它是全仓唯一一条数据库通路。

写这些用例不是因为「新模块要凑覆盖率」，而是本轮第一次由 HTTP 层管事务。在此之前服务层
一律「只 flush 不 commit」，而唯一的提交者 `core/db.py:session_scope` 全仓**零消费者**——
那条边界从来没被真跑过。第一次有了归属，就要钉住它的三种坏形状：**异常路径没回滚**
（半套落库，下一个请求就读到它）、**没 close**（连接不还池，表现为排队而不是报错）、
**注入的 engine 被应用顺手 dispose**（谁开的谁关，否则别的持有者拿到一条死池）。

最后两条断的是「异步通路已退场」这件事本身：留着 `mysql_async_dsn` 这个 property 是配置
现状（`test_config.py` 钉着），但**不能留下第二条 Session 装配通路**——两条并存的形状是
「A 端点走有回滚的那条、B 端点走没有的那条」，查不完。
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Annotated, Any

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from kb.core.db_sync import build_session_factory, build_sync_engine, get_session
from kb.main import create_app

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "kb"

_PROBE_DDL = "CREATE TABLE probe_row (id INTEGER PRIMARY KEY, tag VARCHAR(16))"


def _tracking_session_class(created: list[Session]) -> type[Session]:
    """给 Session 加一只「有没有被 close」的表。

    不能靠 SQLAlchemy 事件：`Session` 没有 close 类事件（实测 `SessionEvents` 的成员里
    只有 `before_commit` / `after_*`，没有 `do_close`），也不能靠析构——2.1.10 的 `Session`
    **没有 `__del__`**，漏掉 close 的连接不会「自己还回去」，于是任何被动观测都会假绿。
    """

    class _Tracking(Session):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.closed = False
            created.append(self)  # type: ignore[attr-defined]

        def close(self) -> None:
            self.closed = True  # type: ignore[attr-defined]
            super().close()

    return _Tracking


class _Wiring:
    """一次装配的四个把手：engine / 工厂 / 应用 / 被造出来的 Session 清单。"""

    def __init__(self, tmp_path: Path) -> None:
        self.engine = create_engine(f"sqlite:///{tmp_path / 'probe.db'}")
        with self.engine.begin() as conn:
            conn.execute(text(_PROBE_DDL))
        self.sessions: list[Session] = []
        self.factory: sessionmaker[Session] = sessionmaker(
            self.engine,
            expire_on_commit=False,
            class_=_tracking_session_class(self.sessions),
        )
        self.app = create_app(session_factory=self.factory)
        self._register_probe_routes()

    def _register_probe_routes(self) -> None:
        @self.app.get("/probe/write")
        def _write(session: Annotated[Session, Depends(get_session)]) -> dict[str, Any]:
            # 只 flush：提交点归 HTTP 层，服务层那条边界不动
            session.execute(text("INSERT INTO probe_row (tag) VALUES ('a')"))
            session.flush()
            return {"ok": True}

        @self.app.get("/probe/count")
        def _count(session: Annotated[Session, Depends(get_session)]) -> dict[str, Any]:
            return {"rows": session.execute(text("SELECT count(*) FROM probe_row")).scalar_one()}

        @self.app.get("/probe/boom")
        def _boom(session: Annotated[Session, Depends(get_session)]) -> dict[str, Any]:
            session.execute(text("INSERT INTO probe_row (tag) VALUES ('b')"))
            session.flush()
            raise RuntimeError("boom after flush")

    def client(self) -> TestClient:
        return TestClient(self.app, raise_server_exceptions=False)

    def dispose(self) -> None:
        self.engine.dispose()


def test_each_request_gets_its_own_session(tmp_path: Path) -> None:
    # 用文件库而不是 `sqlite://`：内存库是 SingletonThreadPool，同线程共用一条连接，
    # 「两个请求两个 Session」在那种池上结构上就测不出来（与 heartbeat 记的那条同形）。
    wiring = _Wiring(tmp_path)
    try:
        with wiring.client() as client:
            assert client.get("/probe/write").status_code == 200
            assert client.get("/probe/count").json()["rows"] == 1

        assert len(wiring.sessions) == 2
        assert wiring.sessions[0] is not wiring.sessions[1]
    finally:
        wiring.dispose()


def test_a_committed_write_is_visible_to_the_next_request(tmp_path: Path) -> None:
    # 提交点真的在 HTTP 层：端点只 flush，若生成器不 commit，第二个请求（另一条连接）读不到
    wiring = _Wiring(tmp_path)
    try:
        with wiring.client() as client:
            client.get("/probe/write")
            second = client.get("/probe/count")
        assert second.json()["rows"] == 1
    finally:
        wiring.dispose()


def test_a_failing_request_rolls_the_flushed_write_back(tmp_path: Path) -> None:
    wiring = _Wiring(tmp_path)
    try:
        with wiring.client() as client:
            boom = client.get("/probe/boom")
            assert boom.status_code == 500
            rows = client.get("/probe/count").json()["rows"]

        # 半套落库比报错难查得多。**这条守的是「except 分支不许 commit」**：
        # 把 `rollback` 整句删掉它照样绿（`close()` 隐式回滚，实测 2026-12-11），
        # 所以别把它读成「回滚有人守着」——那句是防御性的，锚点在别的方向上。
        assert rows == 0
    finally:
        wiring.dispose()


def test_the_session_is_closed_on_both_paths(tmp_path: Path) -> None:
    wiring = _Wiring(tmp_path)
    try:
        with wiring.client() as client:
            client.get("/probe/write")
            client.get("/probe/boom")

        assert len(wiring.sessions) == 2
        # 异常路径同样要 close：漏一次就是漏一条连接，池耗尽时表现为排队而不是报错
        assert [s.closed for s in wiring.sessions] == [True, True]
    finally:
        wiring.dispose()


def test_an_injected_factory_is_not_paired_with_an_engine_we_do_not_own(
    tmp_path: Path,
) -> None:
    wiring = _Wiring(tmp_path)
    disposed: list[bool] = []
    real_dispose = wiring.engine.dispose

    def _spy() -> None:
        disposed.append(True)
        real_dispose()

    wiring.engine.dispose = _spy  # type: ignore[method-assign]
    try:
        assert wiring.app.state.db_engine is None
        with wiring.client():
            pass
        # 谁开的谁关：注入方还持有这条 engine，应用替它 dispose 等于拆别人的池
        assert disposed == []
    finally:
        wiring.engine.dispose = real_dispose  # type: ignore[method-assign]
        real_dispose()


def test_a_self_built_engine_is_disposed_on_shutdown() -> None:
    # 反向对照：上一条挡「多关」，这条挡「不漏关」。只留任一条都能通过，
    # 合起来才是「谁开的谁关」这句话的可执行形式。
    app = create_app()
    engine = app.state.db_engine
    assert isinstance(engine, Engine)
    disposed: list[bool] = []
    real_dispose = engine.dispose

    def _spy() -> None:
        disposed.append(True)
        real_dispose()

    engine.dispose = _spy  # type: ignore[method-assign]
    try:
        with TestClient(app):
            pass
        assert disposed == [True]
    finally:
        engine.dispose = real_dispose  # type: ignore[method-assign]


def test_the_sync_engine_is_built_from_the_sync_dsn_without_connecting() -> None:
    from kb.core.config import get_settings

    engine = build_sync_engine(get_settings())
    connected: list[bool] = []
    event.listen(engine, "first_connect", lambda *_: connected.append(True))
    try:
        assert str(engine.url).startswith("mysql+pymysql://")
        assert "aiomysql" not in str(engine.url)
        # 装配一个应用不该产生一次真连接（惰性），否则每次 TestClient 都在捶库
        assert connected == []
    finally:
        engine.dispose()


def test_build_session_factory_makes_independent_sessions(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'factory.db'}")
    try:
        factory = build_session_factory(engine)
        first, second = factory(), factory()
        try:
            assert first is not second
            assert first.get_bind() is engine
        finally:
            first.close()
            second.close()
    finally:
        engine.dispose()


def test_the_async_engine_module_is_gone() -> None:
    with pytest.raises(ImportError):
        __import__("kb.core.db")


def test_nothing_in_src_reads_the_async_dsn() -> None:
    """异步 DSN 的属性**消费者**必须为零。

    按 AST 取属性访问而不是 grep 子串：`core/config.py` 里那句 `def mysql_async_dsn` 是定义
    不是消费，按子串数会把它算进去，于是这条断言要么恒红、要么被放宽成「排除 config.py」
    这种没有意义的形式。
    """
    consumers: list[str] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "mysql_async_dsn":
                consumers.append(f"{path.relative_to(SRC_ROOT.parent)}:{node.lineno}")
            elif isinstance(node, ast.ImportFrom) and node.module in {
                "kb.core.db",
                "core.db",
                ".core.db",
            }:
                consumers.append(f"{path.relative_to(SRC_ROOT.parent)}:{node.lineno} import")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "kb.core.db":
                        where = f"{path.relative_to(SRC_ROOT.parent)}:{node.lineno}"
                        consumers.append(f"{where} import")

    assert consumers == []
