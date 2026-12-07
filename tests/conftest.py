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
def patch_db(monkeypatch: pytest.MonkeyPatch):
    """把 kb.api.health 里的引擎换成桩件。传 Exception 即模拟依赖故障。"""

    def _apply(error: Exception | None = None) -> None:
        import kb.api.health as health_module

        monkeypatch.setattr(health_module, "get_engine", lambda: _FakeEngine(error))

    return _apply
