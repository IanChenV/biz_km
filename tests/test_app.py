"""应用装配：统一错误信封、request-id 贯穿、异常不外泄内部信息。"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kb.core.errors import AppError, NotFoundError, PermissionDeniedError
from kb.main import create_app


def _probe_app() -> FastAPI:
    # 挂在真实应用上，而不是另造一个空 FastAPI：
    # 否则测的是「自己拼的 handler」，生产装配里的错误映射根本没被覆盖
    app = create_app()

    @app.get("/boom/404")
    async def _nf() -> None:
        raise NotFoundError("文档不存在")

    @app.get("/boom/403")
    async def _pd() -> None:
        raise PermissionDeniedError("无权访问该知识库")

    @app.get("/boom/base")
    async def _base() -> None:
        raise AppError("通用业务失败")

    @app.get("/boom/unexpected")
    async def _un() -> None:
        msg = "traceback hint: /opt/secrets/app.pem"
        raise ZeroDivisionError(msg)

    return app


def test_unknown_route_uses_envelope(client: TestClient) -> None:
    response = client.get("/nope")

    assert response.status_code == 404
    body = response.json()
    assert body["success"] is False
    assert body["error"]["code"] == "http_error"


def test_request_id_is_returned(client: TestClient) -> None:
    response = client.get("/healthz")

    assert response.headers.get("x-request-id")


def test_client_request_id_is_propagated(client: TestClient) -> None:
    response = client.get("/healthz", headers={"x-request-id": "trace-abc"})

    assert response.headers["x-request-id"] == "trace-abc"


def test_app_error_maps_to_its_own_code_and_status() -> None:
    with TestClient(_probe_app(), raise_server_exceptions=False) as probe:
        missing = probe.get("/boom/404")
        denied = probe.get("/boom/403")
        generic = probe.get("/boom/base")

    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "not_found")
    assert missing.json()["error"]["message"] == "文档不存在"
    assert (denied.status_code, denied.json()["error"]["code"]) == (403, "permission_denied")
    assert (generic.status_code, generic.json()["error"]["code"]) == (400, "app_error")


def test_unexpected_error_does_not_leak_internals() -> None:
    with TestClient(_probe_app(), raise_server_exceptions=False) as probe:
        response = probe.get("/boom/unexpected")

    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "internal_error"
    assert "/opt/secrets" not in response.text
