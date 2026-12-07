"""测试公共夹具。单元测试不依赖 MySQL / Milvus / 模型服务。"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient


class _FakeConnection:
    async def execute(self, _stmt: object) -> None:
        return None


class _FakeConnectContext:
    def __init__(self, error: Exception | None) -> None:
        self._error = error

    async def __aenter__(self) -> _FakeConnection:
        if self._error is not None:
            raise self._error
        return _FakeConnection()

    async def __aexit__(self, *_exc: object) -> bool:
        return False


class _FakeEngine:
    """替换真实引擎，使就绪探针可在无数据库环境下断言。"""

    def __init__(self, error: Exception | None = None) -> None:
        self._error = error

    def connect(self) -> _FakeConnectContext:
        return _FakeConnectContext(self._error)


@pytest.fixture
def client() -> Iterator[TestClient]:
    from kb.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture
def db_session():  # type: ignore[no-untyped-def]
    """SQLite 内存库上建全量表：本机没有可达镜像源时也能验证 schema、约束与关系。

    MySQL 专属行为（排序规则、DATETIME 精度、生成列）改由 DDL 文本断言覆盖。
    """
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session

    import kb.db.models  # noqa: F401  # 登记全部模型，否则外键表不存在
    from kb.db.base import Base

    engine = create_engine("sqlite://")

    # SQLite 默认不校验外键，必须显式打开，否则「引用不存在的行」这类测试
    # 会在内存库里静默通过，到 MySQL（InnoDB 强制校验）上才炸。
    # recursive_triggers 同理：SQLite 的级联删除靠触发器实现，不开就不向下嵌套，
    # document -> version -> chunk 的三级级联只会删掉一层，测试却照样是绿的。
    @event.listens_for(engine, "connect")
    def _enable_sqlite_fk(dbapi_connection, _record):  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA recursive_triggers=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def patch_db(monkeypatch: pytest.MonkeyPatch):
    """把 kb.api.health 里的引擎换成桩件。传 Exception 即模拟依赖故障。"""

    def _apply(error: Exception | None = None) -> None:
        import kb.api.health as health_module

        monkeypatch.setattr(health_module, "get_engine", lambda: _FakeEngine(error))

    return _apply
