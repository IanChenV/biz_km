"""应用装配：统一错误信封、request-id 贯穿、异常不外泄内部信息。"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from kb.core import errors as core_errors
from kb.core.config import Settings, get_settings
from kb.core.db_sync import build_session_factory
from kb.core.errors import (
    AppError,
    NotFoundError,
    PermissionDeniedError,
    UpstreamError,
    error_envelope,
)
from kb.main import create_app
from kb.services.agent.context import REQUEST_ID_MAX_CHARS

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "kb"
#: 泄漏探针：出现在 `ValueError` 里，生产侧必须看不见它。
_LEAK_MARKER = "inner-value-error-detail-DO-NOT-ECHO"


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


def test_healthz_reports_the_settings_this_app_was_built_with() -> None:
    """`/healthz` 里的 `env` 必须是**这个应用**的配置，不是进程级缓存那份。

    `get_settings()` 带缓存，`create_app(settings=...)` 注入的那份会被它静默顶掉——同一条读法
    在上传上限上钉过（`test_api_documents.py` 的变异 M9），在 `readiness` 里也已经按
    `request.app.state.settings` 走。两个探针各读一份的后果不是崩溃而是**看板说谎**：注入
    `app_env=production` 的实例回答 `local`，于是「`ValueError` 只在 local 有糖」这条定案
    看起来生效着，实际读的是别人的配置。

    用例刻意挑一个与缓存值**不同**的 env：同值时断言只是巧合通过，测不出读的是哪一份。
    """
    cached = get_settings().app_env
    injected = "production" if cached != "production" else "local"

    engine = create_engine("sqlite://")
    try:
        settings = Settings(_env_file=None, app_env=injected)
        app = create_app(settings, session_factory=build_session_factory(engine))
        response = TestClient(app).get("/healthz")
    finally:
        engine.dispose()

    assert injected != cached
    assert response.status_code == 200
    assert response.json()["data"]["env"] == injected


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


class _RecordingLogger:
    """只记 `warning(event, **kwargs)` 这一形，与 `errors.py` 的调用点一致。

    不借 `caplog`：`core/logging.py` 配的是 `structlog.PrintLoggerFactory`（实测，直接 print 到
    stdout，不落 stdlib handler），caplog 那条路在这里恒空——一个空断言比没有断言更糟。
    """

    def __init__(self) -> None:
        self.warnings: list[dict[str, object]] = []

    def warning(self, event: str, **kwargs: object) -> None:
        self.warnings.append({"event": event, **kwargs})


def test_the_detail_half_reaches_the_log_and_not_the_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """「message 面向用户，detail 仅进日志」是**两句**，缺一句就整体是假的。

    `services/storage` 那一族把桶名与对象键从 message 挪进 detail，依据正是这句分工；而 HTTP 侧
    detail 的唯一出口是 handler 里那一行 `logger.warning(..., detail=...)`。那一行删掉后：响应体
    更干净（对）、状态码不变（对）、`make test` 其余部分全绿——坐标就此从两条路上一起消失，比
    原来的泄漏更难查（泄漏至少说明「我们知道是哪个对象」）。所以两侧同断：响应里没有、日志里有。

    探针串与 `test_storage_error_text.py` 同族；worker 那一侧的对应断言在
    `test_workers_failure_text.py`（那条走的是 `last_error` 列，不是日志）。
    """
    recorder = _RecordingLogger()
    monkeypatch.setattr(core_errors, "logger", recorder)
    app = _probe_app()

    @app.get("/boom/coords")
    async def _coords() -> None:
        raise UpstreamError(
            "对象存储失败（写入对象失败）",
            detail={"bucket": "leakprobe-bucket", "object_key": "raw/7/42/source"},
        )

    with TestClient(app, raise_server_exceptions=False) as probe:
        response = probe.get("/boom/coords")

    assert response.status_code == 502
    assert "leakprobe-bucket" not in response.text
    assert "raw/7/42/source" not in response.text
    assert recorder.warnings == [
        {
            "event": "app_error",
            "code": "upstream_error",
            "detail": {"bucket": "leakprobe-bucket", "object_key": "raw/7/42/source"},
        }
    ]


def test_an_error_without_detail_logs_nothing_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    """`detail=None` 不发 `detail=None` 的日志行：`errors.py` 那句 `is not None` 判的是
    「没有额外坐标就别占一行」，把它改成无条件打日志会让每个 404 都带一条空留痕，把真有坐标的
    那几条淹掉。"""
    recorder = _RecordingLogger()
    monkeypatch.setattr(core_errors, "logger", recorder)

    with TestClient(_probe_app(), raise_server_exceptions=False) as probe:
        assert probe.get("/boom/404").status_code == 404

    assert recorder.warnings == []


# ------------------------------------------------- x-request-id 撑不坏请求（清单 9）


def _request_id_round_trip(value: str | bytes | None) -> tuple[str, str, int]:
    """发一发请求（`value=None` 表示压根不带那个头），回三个读数。

    `value` 收 `bytes` 是因为客户端那一层拦不住它：**本机实测 httpx2 把头值按 ascii 编码**，
    非 ASCII 的头在发出**之前**就抛 `UnicodeEncodeError`，压根到不了应用（与
    `tests/test_api_identity.py` 记的是同一条）。真实客户端发得出那些字节，而 ASGI 把头按
    latin-1 解码（本机塞原始字节验过：utf-8 的两个汉字变成六个单字节字符），所以按字节塞
    才测得到接缝。

    不回借 `/v1/whoami` 测：那条路先过身份接缝，一旦 `identity_source` 的默认值动了，
    本节全部断言会一起变成 401，而要看的是「中间件把 id 定成了什么形」。也不为此在 src 里
    加一个业务端点——端点长在测试装出来的 app 上，与 `_probe_app()` 同一做法。

    三个读数分别对应三处「同一个串」：响应头、`request.state`（端点与 `resolve_actor` 取的），
    与状态码。只断响应头会放过「响应头回一个、账上记另一个」——`audit_log.request_id` 是索引列，
    正是用来把日志与审计行串起来的那一个。
    """
    engine = create_engine("sqlite://")
    app = create_app(Settings(_env_file=None), session_factory=build_session_factory(engine))

    @app.get("/id")
    def _read(request: Request) -> dict[str, object]:
        return {"success": True, "data": {"state_id": str(request.state.request_id)}}

    try:
        headers = {} if value is None else {"x-request-id": value}
        response = TestClient(app, raise_server_exceptions=False).get("/id", headers=headers)
        echoed = response.headers.get("x-request-id", "")
        seen = str(response.json()["data"]["state_id"])
        return echoed, seen, response.status_code
    finally:
        engine.dispose()


def test_a_legal_client_request_id_is_carried_through() -> None:
    """正对照 + 边界：恰好 `REQUEST_ID_MAX_CHARS` 个合法字符**必须**透传。

    没有这条，判据写成 `< REQUEST_ID_MAX_CHARS`（少一个字符）照样全绿，而真实网关带的 id
    常常正好是那个宽度。透传失败还是静默的：我们只是换成自己的 id，日志里看不出关联已经断了。
    """
    exact = "a" * REQUEST_ID_MAX_CHARS

    echoed, seen, status = _request_id_round_trip(exact)

    assert status == 200
    assert echoed == exact
    assert seen == echoed


def test_a_request_without_the_header_gets_one_and_all_three_reads_agree() -> None:
    """不带那个头时的形状。今天走的是 `or uuid4().hex`，收口后必须还是。"""
    echoed, seen, status = _request_id_round_trip(None)

    assert status == 200
    assert len(echoed) == 32
    assert echoed == seen


@pytest.mark.parametrize(
    "raw",
    [
        "a" * (REQUEST_ID_MAX_CHARS + 1),
        "a" * 500,
        "bad id",
        "  padded  ",
        "trace\n42",
        "trace\r\nx-injected: 1",
        "",
        "斜杠与中文".encode(),
    ],
)
def test_a_client_request_id_we_cannot_echo_is_dropped_not_rejected(
    raw: str | bytes,
) -> None:
    """不合格的 id **丢弃并自生成**，不拒请求，也不原样回显。

    三种下场都是真会发生的形状，且都不指向「客户端改一下就好」：

    - 超长进 `ActorContext` 会撞构造期 `ValueError`（`context.py:125`），`audit_log.request_id`
      列宽也是 64——一个观测字段决定了一次请求的成败（事实 5，与 R16 同族）。
    - 含 CR / LF 或前后空白：**本机实测 h11 0.16 在写响应时直接拒**（同一份头值递给
      `h11.Response(headers=[...])` 得 `LocalProtocolError: Illegal header value`），而那个响应头
      是我们自己 `response.headers["x-request-id"] = ...` 写上去的——客户端递一个换行，
      坏的是**我方**的响应序列化。TestClient 走 ASGI 传输、不经 h11，所以这里断的是
      「回显的串只剩十六进制」，序列化那一层是同一判断的另一半。
    - 最后那条是原始 utf-8 字节，模拟的是「经真实 uvicorn 上来的非 ASCII 头」：它到应用手里
      是 latin-1 解出来的六个字符，同样不在白名单里。判据是白名单而不是黑名单，因此不必
      枚举这种字节会从哪来、经过几层转码。
    """
    echoed, seen, status = _request_id_round_trip(raw)
    # 与「应用真正看到的」比，而不是与提交的 str 比：按字节那条在 latin-1 之后是另一个串
    as_seen = raw.decode("latin-1") if isinstance(raw, bytes) else raw

    assert status == 200, "观测字段不该决定请求成败"
    assert echoed, "丢弃之后必须自生成，不能留空"
    assert echoed != as_seen
    assert len(echoed) <= REQUEST_ID_MAX_CHARS
    assert set(echoed) <= set("0123456789abcdef"), "自生成走 uuid4().hex，不含客户端字节"
    assert seen == echoed


def test_two_requests_with_the_same_over_long_id_do_not_merge_into_one_row() -> None:
    """两个请求不会并成一行审计——这条挡的是「超长就截断」那种改法（变异复验 M8）。

    截断在**响应**上看不出问题：长度对了、字符也合法。坏在关联键上——两个客户端带同一个超长
    id 前缀的请求会被 `audit_log.request_id`（索引列）当成同一串，一次排查里两批审计行并成
    一批，而没有任何地方说「这是截断出来的」。
    """
    long_id = "Z" * 200

    first, _, _ = _request_id_round_trip(long_id)
    second, _, _ = _request_id_round_trip(long_id)

    assert first != second, "同一个输入两次仍相同，说明它被截断而不是丢弃"
    assert not long_id.startswith(first)


# --------------------------------- 错误出口只有一个信封，且 ValueError 不是 API 面（清单 11）


def _value_error_client(app_env: str) -> tuple[TestClient, Engine]:
    engine = create_engine("sqlite://")
    app = create_app(
        Settings(_env_file=None, app_env=app_env), session_factory=build_session_factory(engine)
    )

    @app.get("/boom/value")
    def _raise() -> None:
        raise ValueError(_LEAK_MARKER)

    return TestClient(app, raise_server_exceptions=False), engine


def test_a_value_error_is_translated_only_locally_and_never_leaks() -> None:
    """**`ValueError` 不是 API 面**（P6 第一轮的定案）。

    越过 pydantic 入口进来的 `ValueError` 是我方 bug（`require_naive_utc` / `ActorContext`
    的等值与宽度 / `principal_ref` 拒 slug），该修的是我们。把它伪装成 422 会把运维指向
    「让客户端改参数」。因此只有 `local` 有那条糖，且 `staging` 与 `production` 必须同形——
    「顺手也给 staging 开着」是这类临时 handler 的标准腐化路径。
    """
    bodies: dict[str, tuple[int, str]] = {}
    for app_env in ("local", "staging", "production"):
        client, engine = _value_error_client(app_env)
        try:
            response = client.get("/boom/value")
            body = response.json()
            bodies[app_env] = (response.status_code, body["error"]["code"])
            if app_env != "local":
                assert _LEAK_MARKER not in response.text, f"{app_env} 回显了异常原文"
        finally:
            engine.dispose()

    assert bodies == {
        "local": (422, "validation_failed"),
        "staging": (500, "internal_error"),
        "production": (500, "internal_error"),
    }


def test_the_local_value_error_envelope_comes_from_the_shared_constructor() -> None:
    """local 那个 422 的**信封本身**必须与其余四类同形（清单 11 的后半句）。

    断的是逐字段相等，不是「键集差不多」：此前那段是手拼 dict，恰好长得对——「恰好对」正是
    漂移的开始，`error_envelope` 日后加一个字段（比如统一的 `request_id`）时手拼那份不会跟上。
    """
    client, engine = _value_error_client("local")
    try:
        response = client.get("/boom/value")
    finally:
        engine.dispose()

    expected = json.loads(error_envelope("validation_failed", _LEAK_MARKER, 422).body)

    assert response.json() == expected


def test_the_envelope_has_exactly_one_construction_site() -> None:
    """`error_envelope` 是响应信封的唯一构造点——按 AST 数 `JSONResponse(...)` 调用。

    数节点而不是数子串：`main.py` 与 `errors.py` 的 docstring 里成段在讲「手工拼信封」这件事，
    按文本匹配会把说明本身数成违规（与 `test_workers_claim.py` 的配额计数同一教训）。
    """
    sites = set[str]()
    for path in _SRC_ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "JSONResponse"
            ):
                sites.add(str(path.relative_to(_SRC_ROOT.parent)))

    assert sites == {"kb/core/errors.py"}, f"又一处手拼信封：{sorted(sites)}"


#: 允许出现 `.commit()` **调用**的文件与处数（规矩 5 的提交点全集）。写成字面量而不是从
#: 代码推导：改这张表就是重新裁决事务边界，要人的判断，不该由一次顺手改动代劳。
#:
#: 键集**不再只住 HTTP 侧**：2026-12-17 步 D' 落了第三格，它在入口层而不在 `api/` 之下，
#: 所以这张表的名字按目录起的话会当场变成一句假话（函数因此改名）。
#: 2026-12-19 格 5 落第四格，它在 `tools/` 而不在任何一条服务通路上——同理，「这张表装的是
#: 应用侧提交点」那个隐含读法到那一步为止。四格各有各的边界：
_COMMIT_QUOTA: dict[str, int] = {
    # HTTP 侧普通请求那一路：正常提交、异常回滚（`core/db_sync.py` 决定 4）
    "core/db_sync.py": 1,
    # 问答流式端点那一路：带 yield 的依赖在响应体开始消费**之前**就退出（Starlette 0.106+
    # 的语义，实测前提 1），流里那份 Session 只能由答案线程自己提交
    "api/chat.py": 1,
    # 一次性 CLI 那一路（`processes/bootstrap.py`，步 D'）：会话不跨命令，引导的四行必须
    # 是**一个**原子单位——半途而废的引导比拒绝启动更难排查，所以它不能用 `get_session`
    # （那条通路属于 FastAPI 依赖树，CLI 里没有请求）。配额给 1 不给 2：往同一发里再加
    # 一次提交就是把四行拆成两笔账，那是重新裁决而不是补一行代码。
    # 此文件不在 `src/kb/workers/**` 下，所以 `_WORKER_COMMIT_TOTAL` 不含它。
    "processes/bootstrap.py": 1,
    # 一次性评测世界那一路（`tools/probe_retrieval_baseline.py`，2026-12-19 格 5）：探针自己造的
    # 世界必须**落库**，否则 `--keep-scratch` 留下的 SQLite 是空的而同一目录里的 Lite 文件有 56 行
    # ——两半互相指对方漏了，比两半都空更难查。它与 `bootstrap.py` 同一形状：没有请求、走不到
    # `get_session`，而「种成」这件事的边界就是这一次提交（半途而废的世界被 `seed_world` 整段
    # rollback，不交出一半）。配额给 1 不给 2：把种世界拆成两笔事务就是重新裁决。
    # **别把它读成「tools/ 从此可以写库」**：`probe_first_token` 那一族的「量具不造被测之物」
    # 仍由它自己的 AST 闸钉着
    # （`tests/test_tools_probe_first_token.py::test_neither_probe_file_writes_a_single_commit`）。
    "tools/probe_retrieval_baseline.py": 1,
}

#: `workers/` 那一族的提交总数。逐文件配额住在 `tests/test_workers_claim.py::_TRANSACTION_QUOTA`，
#: 这里再断一次总数**不是冗余**：上面那张表按目录排除了 `workers/`，一旦那份配额表被删或放宽，
#: 这个排除就变成一个静默的洞——「worker 侧多了一处提交」在 HTTP 侧的门禁里完全看不见。
_WORKER_COMMIT_TOTAL = 4


def _commit_calls(source: str) -> int:
    """按 AST 数 `.commit()` 调用，**不数文本**。

    与 `test_workers_claim.py::_transaction_calls` 同一教训：本仓的 docstring 里成段在讲提交点
    （`services/qanswer/__init__.py` 与 `tools/reconcile_index.py` 各有一句原文带
    `session.commit()`），按子串计数会把解释本身数成违规。
    """
    return sum(
        1
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "commit"
    )


def test_the_commit_sites_are_exactly_the_four_adjudicated_ones() -> None:
    """全仓的提交点恰好四处，且**只有**四处：HTTP 两处 + 入口 CLI 一处 + 评测探针一处。

    函数名里的 `http` 是 2026-12-17 步 D' 摘掉的：第三格住在 `processes/bootstrap.py`，
    留着那个限定词，这张表就成了一句关于 HTTP 的假话——而它明明在管全仓的提交边界。
    名字里的数目同理：2026-12-19 格 5 把第四格登记进来（`tools/probe_retrieval_baseline.py`，
    它在 `tools/` 不在任何服务通路上），「three」那一枚当场变成假话，所以跟着改。

    第二处不是「放宽」而是被语义逼出来的：问答的响应体在依赖 teardown 之后才产生，
    沿用 `get_session` 那份 Session 会让线程读写一个已经 close 的 unit of work
    （SQLAlchemy 的 Session 既非线程安全也非可重入）。要么端点自己持有一个并由答案线程提交，
    要么把账推迟到下一次请求去补——后者就是「有答案没账」。

    第四格不是放宽应用侧的边界，而是「量具也得走生产写路径」这件事被登记下来：
    `tools/probe_retrieval_baseline.py` 造的是一次性世界，它的「种成」必须以一次提交为界——
    不提交，`--keep-scratch` 留下的 SQLite 是空的而同一目录里的 Lite 文件有行，
    两半互相指对方漏了。它在 `tools/` 不在 `services/**`，因此**不是任何端点的提交点**；
    而它不继承「探针一族都可以写库」——`probe_first_token` 那一族的零提交仍由自己的 AST 闸钉着。

    配额给**数量**而不只给位置：今天往 `api/chat.py` 再加一处 commit（例如「落完问题先提交一次」）
    就会红，那正是要重新裁决的时刻——把 `qa_message` 两行拆成两个事务，兑现的是完全不同的承诺。
    服务层同理：`services/**` 出现 commit 就是下一处提交点，红在这里而不是红在看板上——
    步 D' 把业务写进 `services/roster/seed.py` 而把那一发 commit 留在入口，正是被这条逼出来的形状。
    """
    workers_root = _SRC_ROOT / "workers"
    worker_commits = 0
    for path in sorted(_SRC_ROOT.rglob("*.py")):
        commits = _commit_calls(path.read_text(encoding="utf-8"))
        if path.is_relative_to(workers_root):
            worker_commits += commits
            continue
        relative = str(path.relative_to(_SRC_ROOT))
        quota = _COMMIT_QUOTA.get(relative, 0)
        assert commits == quota, f"{relative} 提交了 {commits} 次，配额是 {quota}"

    # 配额表里的文件被改名或删掉时，那条配额会静默失效（`get` 的默认值 0 顶上去），
    # 于是「问答流有一处提交」这条裁决不再被任何断言守着。显式核对表本身还在覆盖真实文件。
    stale = {name for name in _COMMIT_QUOTA if not (_SRC_ROOT / name).is_file()}
    assert not stale, f"提交点配额表里有不存在的文件：{sorted(stale)}"
    assert worker_commits == _WORKER_COMMIT_TOTAL, (
        f"workers/ 的提交总数是 {worker_commits}，本表排除它的前提（共 {_WORKER_COMMIT_TOTAL} 处）"
        "已不成立：要么那边改了边界，要么 `tests/test_workers_claim.py` 的逐文件配额表不在了"
    )
