"""探针行为：就绪状态必须真实反映依赖，不能无条件返回 200。

MySQL 那几条是**真失败形状**而不是桩件引擎：`/readyz` 要验的正是「真 driver 抛的东西
我们接得住，且只取类型名」。假的 `RuntimeError("connection refused")` 挡不住真正的漏点——
它既不会带 DSN，也不会让 `session.commit()` 在坏连接上二次抛错。

索引那几条反过来走**替身**：本文件不主张任何 Milvus 服务端结论（真 standalone 上的
`has_collection` 行为归 `tests/*_server.py`），它钉的是接线——三值怎么映射成状态码、
两个探针是否都跑完、默认实现什么时候才真去开客户端。「连不上」与「集合还没建」在响应体
里必须是两个不同的串，这正是本轮加第二项的全部理由。
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from kb.api import health


def test_liveness_is_green_without_dependencies(client: TestClient) -> None:
    response = client.get("/healthz")

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["data"]["status"] == "ok"


def test_readiness_reports_ready_when_db_reachable(make_db_client) -> None:
    engine = create_engine("sqlite://")
    try:
        response = make_db_client(engine).get("/readyz")

        assert response.status_code == 200
        body = response.json()
        assert body["success"] is True
        assert body["data"]["status"] == "ready"
        assert body["data"]["checks"]["mysql"] == "ok"
    finally:
        engine.dispose()


def test_readiness_degrades_when_db_unreachable(make_db_client) -> None:
    # 指向一个不存在的目录：`create_engine` 照样惰性成功，第一发 SQL 才报 OperationalError。
    # 这正是本探针要的形状——装配不炸、探测才炸（`test_core_db_sync.py` 钉的是前半句）。
    engine = create_engine("sqlite:////nonexistent-dir-xyz/kb_ready.db")
    try:
        response = make_db_client(engine).get("/readyz")
        body: dict[str, Any] = response.json()

        # 编排器只认状态码：200 + degraded 的 body 会让故障实例继续被分配流量
        assert response.status_code == 503
        assert body["success"] is False
        assert body["data"]["status"] == "degraded"
        assert body["data"]["checks"]["mysql"].startswith("error:")
        # 503 而不是 500：坏连接之后探针不能再 commit 一次，否则 checks 整块被通用信封顶掉
        assert body["data"]["checks"]["mysql"] == "error: OperationalError"
    finally:
        engine.dispose()


def test_the_failed_probe_does_not_echo_the_connection_target(make_db_client) -> None:
    """响应体里不能出现连接串的任何部分——pymysql 的原文带账号、host 与 `using password`。

    刻意打的是 **MySQL URL** 而不是上一条那个 SQLite 路径：`sqlite` 的失败原文是
    `unable to open database file`，压根不含目标，拿它做泄漏断言会**恒真**（假绿）。
    端口 1 上的 refused 消息带 host，所以这条真的在挡东西。

    与上一条分开写，是因为「只取类型名」在两处各有理由：响应体是给编排器与看板读的，
    日志里的 `repr(exc)` 只进运维终端。合成一条的话，改坏任一侧都可能被另一侧掩盖。
    """
    engine = create_engine("mysql+pymysql://kbacct:kbpass@127.0.0.1:1/kbdb?charset=utf8mb4")
    try:
        response = make_db_client(engine).get("/readyz")

        assert response.status_code == 503
        assert "127.0.0.1" not in response.text
        assert "kbacct" not in response.text
        assert "kbpass" not in response.text
        assert "using password" not in response.text
    finally:
        engine.dispose()



class _IndexUnavailableError(RuntimeError):
    """替身探针抛的「索引连不上」。消息里刻意塞一段不该外泄的原文。"""


_PROBE_COLLECTION = "probe-collection"


def _probe_settings() -> Any:
    """一份与 `.env` 无关的 Settings：集合名要能字面断言，不能读运维那份。"""
    from kb.core.config import Settings

    return Settings(_env_file=None, milvus_collection=_PROBE_COLLECTION)


def _ready_engine() -> Any:
    """一条能过 `SELECT 1` 的引擎：让 mysql 那一项恒绿，把断言面收在索引上。"""
    return create_engine("sqlite://")


def _raising_probe(_settings: Any) -> str:
    raise _IndexUnavailableError("auth failed for 'kbadmin'@'10.0.0.3' (using password: YES)")


def test_the_index_probe_is_asked_with_the_app_settings(make_db_client) -> None:
    seen: list[Any] = []

    def probe(settings: Any) -> str:
        seen.append(settings)
        return health.INDEX_OK

    engine = _ready_engine()
    try:
        client = make_db_client(engine, index_probe=probe, settings=_probe_settings())
        body = client.get("/readyz").json()["data"]

        assert seen == [client.app.state.settings]
        assert set(body["checks"]) == {"mysql", health.INDEX_CHECK}
        assert body["status"] == "ready"
    finally:
        engine.dispose()


def test_an_unreachable_index_degrades_and_keeps_the_upstream_text_out(make_db_client) -> None:
    engine = _ready_engine()
    try:
        response = make_db_client(engine, index_probe=_raising_probe).get("/readyz")
        body = response.json()

        assert response.status_code == 503
        assert body["success"] is False
        assert body["data"]["status"] == "degraded"
        # 只有类型名，与 mysql 那一项同一个形状：看板可以按同一条规则解析两个值
        assert body["data"]["checks"][health.INDEX_CHECK] == "error: _IndexUnavailableError"
        # MySQL 仍是 ok——「哪几项不行」要一次看全，而不是只报第一个坏掉的
        assert body["data"]["checks"]["mysql"] == "ok"
        assert "kbadmin" not in response.text
        assert "10.0.0.3" not in response.text
        assert "using password" not in response.text
    finally:
        engine.dispose()


def test_an_absent_collection_is_available_not_degraded(make_db_client) -> None:
    """全新部署在第一次导入之前没有集合。判成 degraded ⇒ 编排器永远不放行一个正常实例。

    同时 `absent` **原样出现在响应体里**（不折进 `ok`）：否则「集合名配错」的那套部署会
    永远 ready 而永远不索引，看板上看不出来（风险表 R5）。
    """
    engine = _ready_engine()
    try:
        response = make_db_client(
            engine, index_probe=lambda _settings: health.INDEX_ABSENT
        ).get("/readyz")
        body = response.json()

        assert response.status_code == 200
        assert body["success"] is True
        assert body["data"]["status"] == "ready"
        assert body["data"]["checks"][health.INDEX_CHECK] == "absent"
    finally:
        engine.dispose()


def test_readiness_runs_both_probes_even_when_mysql_already_failed(make_db_client) -> None:
    calls: list[str] = []

    def probe(_settings: Any) -> str:
        calls.append("index")
        return health.INDEX_OK

    # 不存在的目录：`create_engine` 惰性成功、第一发 SQL 才炸，正是「装配不炸、探测才炸」
    engine = create_engine("sqlite:////nonexistent-dir-xyz/kb_ready.db")
    try:
        body = make_db_client(engine, index_probe=probe).get("/readyz").json()["data"]

        assert calls == ["index"]
        assert body["checks"]["mysql"].startswith("error:")
        assert body["checks"][health.INDEX_CHECK] == "ok"
    finally:
        engine.dispose()


def _fake_open_client(records: list[str], *, present: bool, explode: bool = False):
    """假的 `open_client`：记录开与关，并让 `has_collection` 收到实参（关键字调用的形状在此验）。"""

    class _Client:
        def has_collection(self, *, collection_name: str) -> bool:
            records.append(f"has:{collection_name}")
            if explode:
                raise _IndexUnavailableError("boom")
            return present

        def close(self) -> None:
            records.append("close")

    return lambda _settings: _Client()


def test_creating_the_app_does_not_open_an_index_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """清单 16 拆出来的第一条：`None` 是「用默认实现」，不是「装配期就去探」。

    真默认实现会开 Lite 的 `.db` 句柄（mkdir + 打开文件）。若在 `create_app` 里求值，
    每个 `create_app()` 的用例都会沾上索引层，而 Lite 的单写者约束让用例互相咬。
    第二条断言同样承重：请求期**确实**开了——只断「装配期没开」的话，
    一个「永远不调探针」的实现也全绿，而那正是 readiness 最坏的假绿形状。
    """
    from kb.core.db_sync import build_session_factory
    from kb.main import create_app

    opened: list[str] = []

    def exploding_open(_settings: Any) -> Any:
        opened.append("open")
        raise AssertionError("装配期不该开索引客户端")

    monkeypatch.setattr(health, "open_client", exploding_open)
    engine = _ready_engine()
    try:
        app = create_app(
            _probe_settings(),
            session_factory=build_session_factory(engine),
            index_probe=None,
        )

        assert opened == []
        # 请求期才求值：此时那个炸的替身被真调用，落进来的是 error 值而不是 500
        body = TestClient(app).get("/readyz").json()["data"]
        assert opened == ["open"]
        assert body["checks"][health.INDEX_CHECK] == "error: AssertionError"
    finally:
        engine.dispose()


@pytest.mark.parametrize("present", [True, False])
def test_the_default_probe_asks_once_and_always_closes(
    monkeypatch: pytest.MonkeyPatch, make_db_client, present: bool
) -> None:
    records: list[str] = []
    monkeypatch.setattr(health, "open_client", _fake_open_client(records, present=present))

    engine = _ready_engine()
    try:
        body = (
            make_db_client(engine, index_probe=None, settings=_probe_settings())
            .get("/readyz")
            .json()["data"]
        )
    finally:
        engine.dispose()

    assert records == [f"has:{_PROBE_COLLECTION}", "close"]
    assert body["status"] == "ready"
    assert body["checks"][health.INDEX_CHECK] == (health.INDEX_OK if present else "absent")
    # 集合名不进响应体：它是内部标识，而这份报告是要贴进工单的
    assert _PROBE_COLLECTION not in str(body)


def test_the_default_probe_closes_even_when_the_question_fails(
    monkeypatch: pytest.MonkeyPatch, make_db_client
) -> None:
    records: list[str] = []
    monkeypatch.setattr(
        health, "open_client", _fake_open_client(records, present=True, explode=True)
    )

    engine = _ready_engine()
    try:
        response = make_db_client(engine, index_probe=None, settings=_probe_settings()).get(
            "/readyz"
        )
        body = response.json()["data"]
    finally:
        engine.dispose()

    assert records == [f"has:{_PROBE_COLLECTION}", "close"]
    assert response.status_code == 503
    assert body["checks"][health.INDEX_CHECK] == "error: _IndexUnavailableError"


def test_the_index_check_key_matches_the_documented_one() -> None:
    """`checks` 的键是对外形状（看板按它建查询维度），与 docs/api.md 必须同一个串。

    单独一条而不并进上面的用例：改键名是一次显式的对外变更，红的时候要一眼看出是这条契约在挡，
    而不是「响应结构测得不严」。
    """
    assert health.INDEX_CHECK == "milvus"
