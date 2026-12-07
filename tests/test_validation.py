"""请求体校验失败的响应形状：给出字段与原因，但不回显提交内容。"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from kb.core.errors import register_error_handlers


class UploadRequest(BaseModel):
    title: str
    size: int


def _app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)

    @app.post("/documents")
    async def _create(payload: UploadRequest) -> dict[str, str]:
        return {"title": payload.title}

    return app


def test_validation_failure_returns_field_problems() -> None:
    with TestClient(_app()) as probe:
        response = probe.post("/documents", json={"title": 123, "size": "abc"})

    assert response.status_code == 422
    body = response.json()
    assert body["success"] is False
    assert body["error"]["code"] == "validation_failed"
    fields = {item["field"] for item in body["meta"]["problems"]}
    assert {"body.title", "body.size"} <= fields


def test_validation_failure_does_not_echo_submitted_values() -> None:
    secret_marker = "ph-13800000000-inner-token"
    with TestClient(_app()) as probe:
        response = probe.post("/documents", json={"title": secret_marker, "size": "not-int"})

    assert secret_marker not in response.text
