"""探针行为：就绪状态必须真实反映依赖，不能无条件返回 200。"""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_liveness_is_green_without_dependencies(client: TestClient) -> None:
    response = client.get("/healthz")

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["data"]["status"] == "ok"


def test_readiness_reports_ready_when_db_reachable(client: TestClient, patch_db) -> None:
    patch_db()

    response = client.get("/readyz")

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["data"]["status"] == "ready"
    assert body["data"]["checks"]["mysql"] == "ok"


def test_readiness_degrades_when_db_unreachable(client: TestClient, patch_db) -> None:
    patch_db(RuntimeError("connection refused"))

    response = client.get("/readyz")
    body = response.json()

    # 编排器只认状态码：200 + degraded 的 body 会让故障实例继续被分配流量
    assert response.status_code == 503
    assert body["success"] is False
    assert body["data"]["status"] == "degraded"
    assert body["data"]["checks"]["mysql"].startswith("error:")
