"""worker 进程入口：装配形状、退出码、停止通道，以及那道新层界门禁。

这一层的风险与 `workers/` 相反。那里怕的是「把业务判断写进领取循环」，这里怕的是
**接错线**——参数顺序对了、类型对了、进程也起得来，但传下去的东西不是循环层期望的那个，
于是它安静地不做那件事。所以每条用例断的都是**谁被调、收到什么**，而不是返回值好不好看：

- 传进 `build_embed_handler` 的必须是标量，且 `embedding_model` / `embedding_dim` **来自
  `EmbeddingSpec`**（清单 12）。这条不能靠比对值来钉：`spec.model` 平时就是
  `settings.embedding_model`，两者相等，比多少轮都红不了。做法是把
  `embedding_spec_from_settings` 换成一个**与配置不同**的 spec，于是「重抄了一遍 settings」
  立刻显形。
- 未领 kind 要点名（清单 13 与变异 M7）。断的是**数量与逐条**：删掉那行输出、或把它
  从两次减成一次，用例红；而「输出里含 PARSE」这种写法在四员只剩两员时照样绿。
  另有一条把启动块与退出块的**来源**分开钉——两块都读 `summary` 的话，装配完那一刻
  （还没有 summary）就没人知道自己少了什么。
- 退出码只读 `stop_reason`（清单 13 与变异 M5）。这里额外钉一条：把 `failed` 数调大
  不改退出码——按「有没有失败过」判会把一次正常的重放报成进程故障。
- 停止通道是真通道（清单 14）。做法是在假 `run_worker` 里**真发一次 SIGTERM**
  （`os.kill(getpid(), SIGTERM)`），然后断同一个 `should_stop` 变真、同一个 `sleeper`
  立刻返回。这才叫「信号 → Event → 循环」接上了；只断 `sleeper is channel.sleep`
  是断接线员的口头承诺。
- 心跳默认关，且开的是**工厂**（清单 15）。`workers/heartbeat.py` 那一轮的用例
  `test_renewing_on_the_handlers_own_session_stays_invisible` 钉过「传 Session 是无效形状」，
  所以这里断的第二个分支是「不是 Session」。

替身一律走 `worker.` 模块级名字：入口之所以把 `run_worker` / `open_client` /
`build_embed_handler` 都 import 成模块名，正是为了让这一层能在**不碰真 MySQL / 真 Milvus /
真上游**的前提下被整条跑一遍。`worker.logger` 也在替换清单里——`main` 会打两条生命周期日志，
而 structlog 那条链真的会往 stdout 写 JSON，混进未领 kind 那两块输出里就会让「按数量断」变成
按噪声断。

**门禁那条（清单 17）要挡的形状**：`processes/` 与 `workers/` 是两个方向相反的边界——
后者禁止 import `Settings`，前者正是干这件事的。如果没人写下「旧门禁的根目录只有 `workers/`」，
下一个人会以为新入口已经被扫过了（于是「再往 `workers/` 里塞一个入口」看起来是安全的）。
`test_the_worker_gates_do_not_reach_the_entry_layer` 因此用**同一套判据**分别跑两个目录：
在 `workers/` 上是空的，在 `processes/` 上必定点名本入口——这就把「没扫到」从巧合变成裁决。
`_TRANSACTION_QUOTA` 的键集另抽出来核对：它是旧门禁**唯一**的目录清单，字面量取出来才算断言。
"""

from __future__ import annotations

import ast
import os
import signal
import time
from pathlib import Path
from typing import Any

import pytest

import kb
from kb.core.errors import UpstreamError
from kb.core.observability import emit
from kb.db.models.enums import JobKind
from kb.llm.embeddings import EmbeddingSpec
from kb.llm.policy import RetryPolicy
from kb.processes import worker
from kb.services.storage import ObjectStoreConfig, close_client
from kb.workers.loop import LoopStop, LoopSummary

_WORKERS_ROOT = Path(kb.__file__).resolve().parent / "workers"
_PROCESSES_ROOT = Path(kb.__file__).resolve().parent / "processes"
_CLAIM_GATE_SOURCE = (Path(__file__).resolve().parent / "test_workers_claim.py").read_text(
    encoding="utf-8"
)

#: 今天没有 handler 的四员。写成字面量而不是从 `JobKind` 推导：推导出来的断言
#: 在有人补上第三个 handler 时会跟着变短，而**那时正是该红的时候**。
EXPECTED_UNCLAIMED: tuple[JobKind, ...] = (
    JobKind.PARSE,
    JobKind.CHUNK,
    JobKind.INDEX,
    JobKind.REINDEX_ALL,
)

#: 装配要过得去的对象存储形状。**值全是假的**，只为过 `ObjectStoreConfig.from_settings`
#: 那道构造期闸门——它拦的三类（endpoint 带 scheme、凭据短于 RustFS 的启动下限、桶名不合
#: S3 规则）在真配置里都是「启动看起来成功、第一次请求才炸」的形态，所以入口必须过它，
#: 而替身不给一对合法长度的假凭据就会让 `main` 的每条用例整批退 2。
#: 键数与 `ObjectStoreConfig.from_settings` 读的字段数同源（五个），由下面那条用例钉住。
_STORE_SETTINGS: dict[str, Any] = {
    "s3_endpoint": "127.0.0.1:19000",
    "s3_bucket": "kb-test",
    "s3_access_key": "fake-access",
    "s3_secret_key": "fake-secret-long",
    "s3_secure": False,
}


def _store_config(**overrides: Any) -> Any:
    base: dict[str, Any] = {
        "endpoint": "127.0.0.1:19000",
        "bucket": "kb-test",
        "access_key": "fake-access",
        "secret_key": "fake-secret-long",
    }
    return ObjectStoreConfig(**{**base, **overrides})


class _Recorder:
    """假 logger：只记「谁被调、带了什么」。`emit` 走 `.info`，drift 走 `.warning`。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def info(self, event: str, **fields: Any) -> None:
        self.calls.append(("info", event, fields))

    def warning(self, event: str, **fields: Any) -> None:
        self.calls.append(("warning", event, fields))

    def error(self, event: str, **fields: Any) -> None:
        self.calls.append(("error", event, fields))

    def names(self) -> list[str]:
        return [event for _, event, _ in self.calls]


class _FakeEngine:
    """`trace` 只为「按次序断释放」那一组用例存在，平时传 None。

    计数与串并列是刻意的：计数断「释放了几次」（重复 dispose 是 SQLAlchemy 允许的，
    但栈里挂两次就是入口的错），串断「在第几个」。只看计数查不出「引擎先关、Session 后还」，
    而那个形状正是 `ExitStack` LIFO 要挡的。
    """

    def __init__(self, trace: list[str] | None = None) -> None:
        self.disposed = 0
        self._trace = trace

    def dispose(self) -> None:
        self.disposed += 1
        if self._trace is not None:
            self._trace.append("engine")


class _FakeClient:
    def __init__(self, trace: list[str] | None = None) -> None:
        self.closed = 0
        self._trace = trace

    def close(self) -> None:
        self.closed += 1
        if self._trace is not None:
            self._trace.append("index")


class _FakeSession:
    """只回答入口会问的那一件事：`close`。Session 不该被入口碰第二下（提交归循环层）。"""

    def __init__(self) -> None:
        self.closed = 0

    def close(self) -> None:
        self.closed += 1

    def commit(self) -> None:  # pragma: no cover - 出现即说明入口越界开了事务
        raise AssertionError("入口层不得自己开事务")

    def rollback(self) -> None:  # pragma: no cover - 同上
        raise AssertionError("入口层不得自己开事务")


class _FakePool:
    def __init__(self, trace: list[str] | None = None) -> None:
        self.cleared = 0
        self._trace = trace

    def clear(self) -> None:
        self.cleared += 1
        if self._trace is not None:
            self._trace.append("store")


class _FakeStoreClient:
    """对象存储客户端的替身。

    带 `_http.clear()` 是为了**不替换 `close_client`**：真身靠 `getattr(client, "_http", None)`
    认连接池（`s3.py` 那句「认得就清，认不出就什么都不做」），只有跑真函数，「对象存储被释放」
    这条账才不是替身自己记的。
    """

    def __init__(self, trace: list[str] | None = None) -> None:
        self._http = _FakePool(trace)


class _FakeObjectStorage:
    """顶掉 `worker.object_storage` 那**一个名字**，而不是往真模块上打补丁。

    两个 `open_client` 同名不同物是本层的既有事实（索引那个在 `vectorstore/client.py`、
    存储那个在 `services/storage/`）。顶整个模块让「入口取的是哪一个」在替身层面就是可断的：
    `worker.open_client` 被 `fake_open_client` 顶、`worker.object_storage.open_client` 被这里顶，
    只换名字而不换模块的话，两个开关会长成同一个。
    """

    def __init__(
        self,
        *,
        open_error: BaseException | None = None,
        trace: list[str] | None = None,
    ) -> None:
        self.open_error = open_error
        self.trace = trace
        self.clients: list[_FakeStoreClient] = []
        self.configs: list[Any] = []

    def open_client(self, config: Any) -> _FakeStoreClient:
        if self.open_error is not None:
            raise self.open_error
        self.configs.append(config)
        client = _FakeStoreClient(self.trace)
        self.clients.append(client)
        return client

    #: 真身，不写假。见 `_FakeStoreClient` 的 docstring
    close_client = staticmethod(close_client)


def _settings(**overrides: Any) -> Any:
    return worker.Settings(
        _env_file=None,
        dashscope_api_key="fake-key",
        **{**_STORE_SETTINGS, **overrides},
    )


def _patch_assembly(
    monkeypatch: pytest.MonkeyPatch,
    *,
    summary: LoopSummary | None = None,
    on_run: Any = None,
    open_client_error: BaseException | None = None,
    store_open_error: BaseException | None = None,
    settings_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把 `main` 会碰的外部面换成替身，返回它们的记录。

    缺省的 `summary` 带着那四员未领 kind：真实循环报的就是注册表里缺的那些。替身若留空，
    「退出块」与「启动块」会在多数用例里同形，看不出两块各有来源（那条由
    `test_the_two_announcements_have_different_sources` 专门钉）。

    `get_settings` 也在清单里，而且**必须**在：入口现在会把配置翻成 `ObjectStoreConfig`，
    而环境里那份 `.env` 的两条 S3 凭据是空的（`.env*` 对代理禁读，所以这不是假设而是现状）。
    不顶掉它，`main` 的每条用例都会退在配置阶段、拿不到循环。用例要自己换 `get_settings` 时
    **先 `_patch_assembly` 再 setattr**，否则这个默认值会悄悄盖掉它（`explode` 那条就是这么撞的）。

    `settings_overrides` 走的是**构造一个真 `Settings`** 的路子而不是替身：要炸的那一步
    （`ObjectStoreConfig.from_settings`）吃的就是字段值，塞个假对象等于把被测的那道闸门绕过去。
    """
    engines: list[_FakeEngine] = []
    clients: list[_FakeClient] = []

    def fake_build_sync_engine(settings: Any) -> _FakeEngine:
        engine = _FakeEngine()
        engines.append(engine)
        return engine

    def fake_open_client(settings: Any) -> _FakeClient:
        if open_client_error is not None:
            raise open_client_error
        client = _FakeClient()
        clients.append(client)
        return client

    session = _FakeSession()

    embed_specs: list[dict[str, Any]] = []
    acl_specs: list[dict[str, Any]] = []
    run_calls: list[dict[str, Any]] = []

    def fake_embed(**kwargs: Any) -> str:
        embed_specs.append(kwargs)
        return "embed"

    def fake_acl(**kwargs: Any) -> str:
        acl_specs.append(kwargs)
        return "acl"

    def fake_run_worker(session_arg: Any, **kwargs: Any) -> LoopSummary:
        # 探针收到的是**同一条记录**（含 session），于是「循环被调那一刻资源还在不在」
        # 这类时序断言不必再靠外部变量猜会话是谁
        call = {"session": session_arg, **kwargs}
        run_calls.append(call)
        if on_run is not None:
            on_run(call)
        if summary is not None:
            return summary
        return LoopSummary(stop_reason=LoopStop.STOPPED, unhandled=EXPECTED_UNCLAIMED)

    log = _Recorder()
    logging_calls: list[str] = []
    store = _FakeObjectStorage(open_error=store_open_error)
    monkeypatch.setattr(worker, "logger", log)
    monkeypatch.setattr(worker, "get_settings", lambda: _settings(**(settings_overrides or {})))
    monkeypatch.setattr(worker, "build_sync_engine", fake_build_sync_engine)
    monkeypatch.setattr(worker, "open_client", fake_open_client)
    monkeypatch.setattr(worker, "object_storage", store)
    monkeypatch.setattr(worker, "build_session_factory", lambda _engine: lambda: session)
    monkeypatch.setattr(worker, "build_embed_handler", fake_embed)
    monkeypatch.setattr(worker, "build_acl_recompute_handler", fake_acl)
    monkeypatch.setattr(worker, "run_worker", fake_run_worker)
    # 真 `setup_logging` 会重配全进程的 structlog，替身只留「被调了、带的什么级别」
    monkeypatch.setattr(worker, "setup_logging", lambda level: logging_calls.append(level))

    return {
        "engines": engines,
        "clients": clients,
        "store": store,
        "session": session,
        "embed": embed_specs,
        "acl": acl_specs,
        "run": run_calls,
        "logging": logging_calls,
        "log": log,
    }


def _blocks(stdout: str) -> list[str]:
    """把两段未领 kind 输出按标题切开，保持出现次序。"""
    parts = stdout.split(worker.UNCLAIMED_HEADER)
    assert parts[0] == "", "标题之前不该有别的输出（有就说明真 structlog 漏进来了）"
    return parts[1:]


# ---------------------------------------------------------------------------
# 默认标识与旗标
# ---------------------------------------------------------------------------


def test_the_generated_worker_id_fits_the_column_and_keeps_the_pid() -> None:
    worker_id = worker.default_worker_id()

    assert len(worker_id) <= worker.WORKER_ID_MAX_LENGTH
    assert worker_id.endswith(f"-{os.getpid()}")


def test_an_overlong_hostname_loses_characters_but_the_pid_never_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """截断只发生在主机名段，且**留一条 warning**。

    pid 被截才会让两个进程同名，而 `renew` / `settle` / `reclaim_stale` 全靠 `locked_by`
    认持有者——同名意味着 A 能把 B 正在跑的 job 判成自己的终态。那才是这里真正要防的形状，
    所以断的次序是「长度受限 → pid 完整 → 有痕」。
    """
    log = _Recorder()
    monkeypatch.setattr(worker, "logger", log)
    monkeypatch.setattr(worker.socket, "gethostname", lambda: "h" * 300)

    worker_id = worker.default_worker_id()

    assert len(worker_id) == worker.WORKER_ID_MAX_LENGTH
    assert worker_id.endswith(f"-{os.getpid()}")
    assert log.names() == ["worker_id_truncated"]


def test_a_blank_hostname_still_produces_a_usable_holder_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """容器里 `gethostname()` 返回空白是真会发生的，而空白 worker_id 会被 `require_worker_id` 拒。

    「退 2 的进程」与「主机名恰好是空格」这两件事在日志里连不起来看，所以兜一个占位名，
    而不是让它撞校验。
    """
    monkeypatch.setattr(worker.socket, "gethostname", lambda: "   ")

    worker_id = worker.default_worker_id()

    assert worker.require_worker_id(worker_id) == f"worker-{os.getpid()}"


def test_an_explicit_worker_id_is_never_silently_truncated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """显式传的是「这名字唯一」的声明。替它截断会造出两个同名持有者，所以走报错退 2。"""
    monkeypatch.setattr(worker, "default_worker_id", lambda: "unused")

    with pytest.raises(ValueError, match="列宽"):
        worker.parse_args(["--worker-id", "x" * (worker.WORKER_ID_MAX_LENGTH + 1)])


def test_the_flags_default_to_forever_rounds_and_no_heartbeat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker, "default_worker_id", lambda: "w-1")

    args = worker.parse_args([])

    assert args == worker.WorkerArgs(worker_id="w-1", max_rounds=None, heartbeat=False)


def test_every_flag_lands_on_the_args_object(monkeypatch: pytest.MonkeyPatch) -> None:
    """三个旗标各自生效。`--worker-id` 带空白时 strip 后再比对，那正是它存在的意义。"""
    monkeypatch.setattr(worker, "default_worker_id", lambda: "unused")

    args = worker.parse_args(["--worker-id", "  w-2  ", "--max-rounds", "3", "--heartbeat"])

    assert args == worker.WorkerArgs(worker_id="w-2", max_rounds=3, heartbeat=True)


def test_a_malformed_flag_exits_through_argparse_and_not_our_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--max-rounds abc` 由 argparse 自己 SystemExit(2)。

    这条不是礼节：入口把 argparse 的退出码与自己的 2 对齐，编排器看到的都是「没跑起来」。
    而 `main` 里的 `except Exception` 吞不掉 `SystemExit`（它不是 `Exception` 的子孙），
    所以不需要为它另开分支——写成 `except BaseException` 才会把这条通路弄丢。
    """
    monkeypatch.setattr(worker, "default_worker_id", lambda: "unused")

    with pytest.raises(SystemExit) as caught:
        worker.parse_args(["--max-rounds", "abc"])

    assert caught.value.code == 2


# ---------------------------------------------------------------------------
# 清单 12：装配只传标量，且向量坐标来自 spec
# ---------------------------------------------------------------------------


def test_the_embed_handler_gets_scalars_and_no_settings_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def capture(**kwargs: Any) -> str:
        captured.update(kwargs)
        return "embed"

    monkeypatch.setattr(worker, "build_embed_handler", capture)
    monkeypatch.setattr(worker, "build_acl_recompute_handler", lambda **_kwargs: "acl")
    settings = _settings()
    client = _FakeClient()

    handlers = worker.build_handlers(
        settings, client=client, sinks=worker.build_sinks(event_logger=_Recorder())
    )

    assert set(handlers) == {JobKind.EMBED, JobKind.ACL_RECOMPUTE}
    assert captured, "EMBED 的 builder 压根没被调"
    offenders = [name for name, value in captured.items() if isinstance(value, worker.Settings)]
    assert offenders == []
    assert captured["collection"] == settings.milvus_collection
    assert captured["client"] is client


def test_the_vector_coordinates_come_from_the_spec_not_a_second_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`embedding_model` / `embedding_dim` 必须是 `spec` 的两个字段。

    比对值测不出来（平时两者就相等），所以这里注入一个**故意与配置不同**的 spec：
    「顺手重抄一遍 `settings.embedding_model`」立刻显形。为什么要较这个真——
    `EmbeddingSpec.__post_init__` 是「声明维度与实际回来的向量长度」这条判据的唯一探测器，
    绕过它取值就有两处会漂移，漂移的表现是入库那一批行的 dense 与集合 schema 对不上。
    """
    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        worker,
        "embedding_spec_from_settings",
        lambda _cfg: EmbeddingSpec(
            model="declared-model", dim=7, batch_size=3, timeout_seconds=4.0
        ),
    )
    monkeypatch.setattr(
        worker,
        "build_embed_handler",
        lambda **kw: captured.update(kw) or "embed",
    )
    monkeypatch.setattr(worker, "build_acl_recompute_handler", lambda **_kwargs: "acl")
    settings = _settings()

    worker.build_handlers(
        settings, client=_FakeClient(), sinks=worker.build_sinks(event_logger=_Recorder())
    )

    assert settings.embedding_model != "declared-model"
    assert settings.embedding_dim != 7
    assert captured["embedding_model"] == "declared-model"
    assert captured["embedding_dim"] == 7


def test_the_embedder_is_built_from_the_same_spec_and_the_configured_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    class FakeEmbedder:
        def __init__(self, **kwargs: Any) -> None:
            seen.update(kwargs)

    monkeypatch.setattr(worker, "BailianEmbedder", FakeEmbedder)
    monkeypatch.setattr(worker, "build_embed_handler", lambda **_kwargs: "embed")
    monkeypatch.setattr(worker, "build_acl_recompute_handler", lambda **_kwargs: "acl")
    settings = _settings()

    worker.build_handlers(
        settings, client=_FakeClient(), sinks=worker.build_sinks(event_logger=_Recorder())
    )

    assert seen["api_key"] == "fake-key"
    assert seen["base_url"] == settings.dashscope_base_url
    assert seen["spec"].model == settings.embedding_model
    assert seen["spec"].dim == settings.embedding_dim


def test_only_the_vector_handler_carries_a_breaker_and_a_retry_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ACL_RECOMPUTE 不走上游模型，签名里就没有这两个参数；硬塞是 TypeError。

    熔断的构造点在入口是**唯一可能**：它是进程内状态，而 `workers/` 不得 import
    `Settings`，策略全在配置里。
    """
    embed_kwargs: dict[str, Any] = {}
    acl_kwargs: dict[str, Any] = {}
    monkeypatch.setattr(
        worker, "build_embed_handler", lambda **kw: embed_kwargs.update(kw) or "embed"
    )
    monkeypatch.setattr(
        worker, "build_acl_recompute_handler", lambda **kw: acl_kwargs.update(kw) or "acl"
    )

    worker.build_handlers(
        _settings(),
        client=_FakeClient(),
        sinks=worker.build_sinks(event_logger=_Recorder()),
    )

    assert isinstance(embed_kwargs["breaker"], worker.CircuitBreaker)
    assert isinstance(embed_kwargs["retry"], RetryPolicy)
    assert "breaker" not in acl_kwargs
    assert "retry" not in acl_kwargs
    assert acl_kwargs["collection"] == embed_kwargs["collection"]


# ---------------------------------------------------------------------------
# 账目出口：两个 sink 走事件名，drift 走日志
# ---------------------------------------------------------------------------


def test_the_two_ledgers_are_bound_to_their_event_names_at_build_time() -> None:
    log = _Recorder()
    sinks = worker.build_sinks(event_logger=log)

    sinks.embed({"chunks": 3})
    sinks.acl({"rewritten": 1})

    assert [(kind, name) for kind, name, _ in log.calls] == [
        ("info", "embed_batch"),
        ("info", "acl_sync"),
    ]


def test_the_drift_ledger_is_a_log_line_and_deliberately_not_a_seventh_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """「作业快照与现数不符」不配进六类事件名。

    三条都要断，缺一条就只是「今天没接上」而不是「刻意不接」：**(a)** drift 回调真的走
    `logger.warning`；**(b)** 事件名枚举里确实没有它；**(c)** 用不存在的名字发事件会**抛**
    而不是被静默收下。合起来才说明第七员是被裁决掉的，不是漏登记的。
    """
    log = _Recorder()
    monkeypatch.setattr(worker, "logger", log)
    sinks = worker.build_sinks(event_logger=_Recorder())

    sinks.drift({"kind": "embed", "expected_type": "int", "version_id": 9})

    assert log.calls == [
        ("warning", "job_drift", {"kind": "embed", "expected_type": "int", "version_id": 9})
    ]
    assert "job_drift" not in {member.value for member in worker.EventName}
    with pytest.raises(ValueError, match="未知事件名"):
        emit("job_drift", {})  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 连接的生命周期：谁开的谁关，开一半也要关
# ---------------------------------------------------------------------------


def _patch_open(
    monkeypatch: pytest.MonkeyPatch,
    *,
    index_error: BaseException | None = None,
    store_error: BaseException | None = None,
) -> dict[str, Any]:
    """按**次序**记录三样资源的释放，只服务 `open_connections` 这一组用例。

    与 `_patch_assembly` 分开是因为要断的东西不同：那边断「谁被调、收到什么」，这边断
    「退出时的先后」。次序得由被释放的那一方自己报，所以这里的替身带 trace，那边的不带。
    对象存储那一路的 trace 是**真 `close_client`** 打出来的（`_FakeObjectStorage.close_client`
    就是原函数），替身只负责提供一个有 `_http.clear()` 的客户端。
    """
    releases: list[str] = []
    engine = _FakeEngine(releases)
    clients: list[_FakeClient] = []

    def fake_open_client(settings: Any) -> _FakeClient:
        if index_error is not None:
            raise index_error
        client = _FakeClient(releases)
        clients.append(client)
        return client

    store = _FakeObjectStorage(open_error=store_error, trace=releases)
    monkeypatch.setattr(worker, "build_sync_engine", lambda _settings: engine)
    monkeypatch.setattr(worker, "open_client", fake_open_client)
    monkeypatch.setattr(worker, "object_storage", store)
    return {"releases": releases, "engine": engine, "clients": clients, "store": store}


def test_the_connections_are_closed_on_the_way_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """四个字段各归各处，且在 `with` 体内**一个都没释放**。

    `store_bucket` 断的是「传下去的是桶名而不是整个 config」——那是 `Connections` 的 docstring
    许下的凭据边界，只在装配根说一遍不算数。
    """
    probe = _patch_open(monkeypatch)
    config = _store_config()

    with worker.open_connections(_settings(), config) as conns:
        assert conns.index_client is probe["clients"][0]
        assert conns.store_client is probe["store"].clients[0]
        assert conns.store_bucket == "kb-test"
        assert callable(conns.session_factory)
        assert probe["releases"] == []

    assert probe["releases"] == ["store", "index", "engine"]


def test_the_store_config_is_passed_through_untouched(monkeypatch: pytest.MonkeyPatch) -> None:
    """入口不重抄、不改写、不重新校验配置——它已经把 `ObjectStoreConfig` 翻过一次了。

    翻两次就意味着两份判词，而两份判词迟早漂移（与 `chunking` 那条「渲染只走一处」同一 doctrine）。
    """
    probe = _patch_open(monkeypatch)
    config = _store_config()

    with worker.open_connections(_settings(), config):
        pass

    assert probe["store"].configs == [config]
    assert probe["store"].configs[0] is config


def test_the_release_order_is_the_reverse_of_acquisition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LIFO 不是美学：引擎先 dispose 的话，还回连接的那一步就落在一个已释放的池上。

    断的是**字面串列**而不是「store 在 index 之前」这类两两比较——后者挡不住把三个都写对、
    只在中间插了第四个（`ExitStack` 换 callback 顺序时最容易这么坏）。
    """
    probe = _patch_open(monkeypatch)

    with worker.open_connections(_settings(), _store_config()):
        pass

    assert probe["releases"] == ["store", "index", "engine"]


def test_a_failed_store_open_still_releases_the_engine_and_the_index(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """加第三个资源时，「开一半也要退」那条手写版本要为它补一对 `except BaseException`。

    `ExitStack` 的第三条性质就是这一条：前两样已在栈上，第三样抛错时它们**照关**。
    漏掉的话，一次对象存储配错会让常驻进程每重启一次挂一个连接池，而重启曲线把它藏得很好。
    """
    probe = _patch_open(monkeypatch, store_error=RuntimeError("bucket missing"))

    with (
        pytest.raises(RuntimeError, match="bucket missing"),
        worker.open_connections(_settings(), _store_config()),
    ):
        pytest.fail("对象存储没开成就该直接失败，不该带着半个连接进主体")

    assert probe["releases"] == ["index", "engine"]
    assert probe["store"].clients == []


def test_a_failed_client_open_does_not_leak_the_engine_it_already_built(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`open_client` 抛错时引擎已经建好了。漏 dispose 的形状不是报错而是**池一直挂着**：
    进程被重启之前，一次「地址配错」占着一个连接池，而重启次数曲线把它藏得很好。

    这一组里对象存储**一次都不该被打开**：它的开点在索引之后，前面的失败不该继续往下走。
    """
    probe = _patch_open(monkeypatch, index_error=RuntimeError("bad uri"))

    with (
        pytest.raises(RuntimeError, match="bad uri"),
        worker.open_connections(_settings(), _store_config()),
    ):
        pytest.fail("连接没建成就不该进入主体")

    assert probe["engine"].disposed == 1
    assert probe["store"].clients == []


def test_an_exception_from_the_body_still_closes_everything(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe = _patch_open(monkeypatch)

    with (
        pytest.raises(KeyError),
        worker.open_connections(_settings(), _store_config()),
    ):
        raise KeyError("job blew up")

    assert probe["releases"] == ["store", "index", "engine"]
    assert (probe["clients"][0].closed, probe["engine"].disposed) == (1, 1)
    assert probe["store"].clients[0]._http.cleared == 1


# ---------------------------------------------------------------------------
# 清单 14：停止通道
# ---------------------------------------------------------------------------


def test_the_stop_channel_answers_both_questions_with_one_event() -> None:
    channel = worker.StopChannel()

    assert channel.should_stop() is False
    channel.request_stop(signal.SIGTERM, None)

    assert channel.should_stop() is True
    started = time.perf_counter()
    channel.sleep(600.0)
    assert time.perf_counter() - started < 1.0, "sleeper 还在真睡——那它就不是 Event 的包装"


def test_the_installed_signal_actually_stops_the_loop_it_was_handed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真发一次 SIGTERM，断「同一个 should_stop 变真、同一个 sleeper 立刻返回」。

    只断 `sleeper is channel.sleep` 是不够的：接线可以字面正确而 Event 装错（例如有人把
    `StopChannel()` 提到 `main` 外面复用，或 `handled_signals` 装的是另一个 channel）。
    发一次真信号把「信号 → handler → Event → 循环读到的那两个闭包」整条串起来，
    任一环接错都红。
    """
    observed: dict[str, Any] = {}

    def probe(kwargs: dict[str, Any]) -> None:
        should_stop = kwargs["should_stop"]
        sleeper = kwargs["sleeper"]
        observed["before"] = should_stop()
        os.kill(os.getpid(), signal.SIGTERM)
        observed["after"] = should_stop()
        started = time.perf_counter()
        sleeper(600.0)
        observed["woke_after"] = time.perf_counter() - started

    harness = _patch_assembly(monkeypatch, on_run=probe)

    assert worker.main([]) == worker.EXIT_GREEN
    assert harness["run"], "run_worker 压根没被调到"
    assert observed["before"] is False, "装配期就该是没被停过的"
    assert observed["after"] is True, "SIGTERM 没有落到循环读的那个 should_stop 上"
    assert observed["woke_after"] < 1.0, "sleeper 不是那个 Event 的包装"


def test_the_signal_handlers_are_installed_and_restored() -> None:
    channel = worker.StopChannel()
    before = {number: signal.getsignal(number) for number in worker._STOP_SIGNALS}

    with worker.handled_signals(channel):
        inside = {number: signal.getsignal(number) for number in worker._STOP_SIGNALS}

    after = {number: signal.getsignal(number) for number in worker._STOP_SIGNALS}
    assert all(inside[number] == channel.request_stop for number in worker._STOP_SIGNALS)
    assert after == before, "signal.signal 是进程全局的，不还就把 Ctrl-C 交给了报废的 Event"


def test_the_signal_handlers_are_restored_even_when_the_body_raises() -> None:
    channel = worker.StopChannel()
    before = {number: signal.getsignal(number) for number in worker._STOP_SIGNALS}

    with pytest.raises(RuntimeError), worker.handled_signals(channel):
        raise RuntimeError("loop died")

    assert {number: signal.getsignal(number) for number in worker._STOP_SIGNALS} == before


def test_the_session_is_closed_whatever_the_loop_did(monkeypatch: pytest.MonkeyPatch) -> None:
    """循环抛异常也要 close——常驻进程里漏一次就是泄漏一条连接到进程结束。

    异常本身**继续上抛**：入口不在这里替 `loop.py` 的失败预算做裁决，把它咽下去会让
    「worker 反复崩」在编排器看来是一次正常退出。
    """
    harness = _patch_assembly(
        monkeypatch,
        on_run=lambda _kwargs: (_ for _ in ()).throw(RuntimeError("loop died")),
    )

    with pytest.raises(RuntimeError, match="loop died"):
        worker.main([])

    assert harness["session"].closed == 1


def test_the_three_connections_are_still_open_while_the_loop_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`main` 的 docstring 许下的那条形状，这条是它唯一的锚。

    `Connections` 必须活过整个循环，否则 handler 拿到的是一批已关的客户端。写坏它的形状**不是
    崩溃而是推迟**：把 `with ExitStack()` 收窄到只包住构造，入口照样退 0、账照样打，直到第一条
    PARSE 作业去 `load_raw` 才撞上一个已清空的连接池——而那次报错指向 handler，不指向装配根。
    所以断的是**循环被调那一刻**的读数（退出之后的账归上一组用例管），且三样都断：只断索引
    会让「对象存储提前关」这一条正好漏过，而那一正是本轮新增的资源。
    """
    seen: dict[str, Any] = {}

    def probe(kwargs: dict[str, Any]) -> None:
        seen["run_session"] = kwargs["session"]
        seen["built"] = [len(harness["engines"]), len(harness["clients"])]
        seen["engine_disposed"] = sum(engine.disposed for engine in harness["engines"])
        seen["index_closed"] = sum(client.closed for client in harness["clients"])
        seen["store_cleared"] = sum(
            store_client._http.cleared for store_client in harness["store"].clients
        )
        seen["handler_session_closed"] = harness["session"].closed

    harness = _patch_assembly(monkeypatch, on_run=probe)

    assert worker.main([]) == worker.EXIT_GREEN
    assert seen["built"] == [1, 1], "三样之外还多开了引擎/索引，说明开点被搬进了循环"
    assert (seen["engine_disposed"], seen["index_closed"], seen["store_cleared"]) == (0, 0, 0)
    assert seen["handler_session_closed"] == 0
    assert seen["run_session"] is harness["session"]


# ---------------------------------------------------------------------------
# 清单 13：未领 kind 与退出码
# ---------------------------------------------------------------------------


def test_the_unclaimed_kinds_are_named_one_by_one_and_not_summarised() -> None:
    text = worker.render_unclaimed(EXPECTED_UNCLAIMED)

    assert f"{worker.UNCLAIMED_HEADER} (4)" in text
    for kind in EXPECTED_UNCLAIMED:
        assert f"  - {kind.value}\n" in text, f"{kind.value} 没被单独点名"


def test_a_fully_covered_registry_says_so_instead_of_printing_nothing() -> None:
    """「一段都不发」与「一切正常」是两种形状，运维要看得见后者的那一句。"""
    text = worker.render_unclaimed(())

    assert "(0)" in text
    assert "全部 kind 都有 handler" in text
    assert len(EXPECTED_UNCLAIMED) == 4


def test_the_unclaimed_registry_is_announced_on_the_way_in_and_on_the_way_out(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """启动一次、退出一次，且**按数量**断四员（变异 M7 的锚点）。

    两次不是冗余：启动那次说的是「这个进程装配完少了什么」，退出那次说的是
    「跑完之后仍然少这些」。删掉输出时，标题计数、四行 kind、以及「不会被领走」那句话
    一起消失，本用例三处断言全红——而「输出里含 PARSE」那种写法一处都不会红。
    """
    harness = _patch_assembly(monkeypatch)

    assert worker.main([]) == worker.EXIT_GREEN
    blocks = _blocks(capsys.readouterr().out)

    assert len(blocks) == 2
    for block in blocks:
        assert block.startswith(" (4)")
        for kind in EXPECTED_UNCLAIMED:
            assert f"  - {kind.value}\n" in block
    assert harness["logging"], "结构化日志的入口就是这里，缺它则账目被静默丢弃"


def test_the_two_announcements_have_different_sources(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """启动块来自**装配结果**，退出块来自**循环最后一次的账**。

    把两块合成一块（或让启动块也读 `summary`）在「一切正常」时看不出差别，只在两种时候坏：
    装配完那一刻（还没有 summary，读不到），以及有人在跑的过程中改了注册表。前者正是
    「进程起来了但少两个 handler」最需要被看见的一刻——那时唯一的证据就是第一段输出。
    """
    _patch_assembly(
        monkeypatch,
        summary=LoopSummary(stop_reason=LoopStop.STOPPED, unhandled=(JobKind.REINDEX_ALL,)),
    )

    assert worker.main([]) == worker.EXIT_GREEN
    startup, exit_block = _blocks(capsys.readouterr().out)

    assert startup.startswith(" (4)")
    for kind in EXPECTED_UNCLAIMED:
        assert f"  - {kind.value}\n" in startup
    assert exit_block.startswith(" (1)")
    assert "  - reindex_all\n" in exit_block
    assert "  - parse\n" not in exit_block


@pytest.mark.parametrize(
    ("stop_reason", "expected"),
    [
        (LoopStop.STOPPED, worker.EXIT_GREEN),
        (LoopStop.ROUNDS_EXHAUSTED, worker.EXIT_GREEN),
        (LoopStop.FAILURES_EXHAUSTED, worker.EXIT_UNHEALTHY),
    ],
)
def test_the_exit_code_reads_only_the_stop_reason(stop_reason: LoopStop, expected: int) -> None:
    assert worker.exit_code_for(LoopSummary(stop_reason=stop_reason)) == expected


def test_failed_jobs_alone_do_not_make_the_process_unhealthy() -> None:
    """按「有没有 failed」判退出码，会把一次正常的重放报成故障。

    `failed` 是常规结算结果（handler 抛异常 → 结算成 failed，队列继续推进），
    烧预算的是**轮级基础设施异常**。让编排器重启一个健康的 worker，同时把真故障的
    重启次数曲线抹平——两个方向都是错的。
    """
    summary = LoopSummary(stop_reason=LoopStop.STOPPED, failed=9, aborted=4, claimed=9)

    assert worker.exit_code_for(summary) == worker.EXIT_GREEN


def test_the_start_and_stop_lines_are_logged(monkeypatch: pytest.MonkeyPatch) -> None:
    """P5 记的那条债（「发射器至今没有入口」）在这里销：`setup_logging` 的调用点在入口。

    structlog 未 configure 时默认阈值是 WARNING，`emit` 的账会被**静默丢弃**。所以断的
    不只是「有 worker_stopping」，而是「先配日志、再发 worker_starting」这一对次序。
    """
    harness = _patch_assembly(monkeypatch)

    assert worker.main([]) == worker.EXIT_GREEN

    assert harness["logging"] == ["INFO"]
    assert harness["log"].names()[:1] == ["worker_starting"]
    assert "worker_stopped" in harness["log"].names()


# ---------------------------------------------------------------------------
# main 的三段失败出口：次序就是「把人支到哪一侧」
# ---------------------------------------------------------------------------


def test_a_bad_flag_exits_two_before_any_connection_is_attempted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    harness = _patch_assembly(monkeypatch)

    code = worker.main(["--worker-id", "x" * 200])
    err = capsys.readouterr().err

    assert code == worker.EXIT_UNAVAILABLE
    assert "旗标无效" in err
    assert harness["engines"] == [] and harness["run"] == []


def test_a_bad_config_exits_two_and_names_the_validation_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def explode() -> Any:
        raise ValueError("mysql_port must be a valid integer")

    harness = _patch_assembly(monkeypatch)
    # 顺序是承重的：`_patch_assembly` 自己会装一份能过对象存储那道闸的默认配置，
    # 先 setattr 就会被它盖掉，`explode` 一辈子不被调用而这条用例照绿
    monkeypatch.setattr(worker, "get_settings", explode)

    code = worker.main([])
    err = capsys.readouterr().err

    assert code == worker.EXIT_UNAVAILABLE
    assert "配置无效：ValueError" in err
    assert "对象存储" not in err, "两段配置失败要分得开，否则运维不知道该查哪一个键"
    assert harness["engines"] == []


def test_a_bad_store_config_exits_two_and_says_which_segment_of_the_config(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """这一行**带原文**，与上面那条 `get_settings` 的只带类型名是刻意的不对称。

    判据是「回显的是什么」：`ObjectStoreConfig` 的错误文本点名 endpoint / bucket / 凭据的**字节
    长度**，不含密钥本体，所以原文可行动；pydantic 的 `ValidationError` 会把提交值一起回显，
    那一路只取类型名。想「统一」这两行，得先回答「运维看到哪一句能改对 `.env`」。
    """
    harness = _patch_assembly(
        monkeypatch,
        settings_overrides={"s3_endpoint": "http://127.0.0.1:19000"},
    )

    code = worker.main([])
    err = capsys.readouterr().err

    assert code == worker.EXIT_UNAVAILABLE
    assert "配置无效：对象存储：ValueError" in err
    assert "endpoint" in err and "scheme" in err
    # 连接一段都没开：翻译配置排在开连接之前，否则坏配置要先撞一次网络
    assert harness["engines"] == [] and harness["clients"] == []
    assert harness["store"].clients == []
    assert harness["run"] == []
    # 配置类失败要落在日志装好之前，否则一次坏配置只剩一行 JSON 让人去翻等级
    assert harness["logging"] == []


def test_the_store_message_reports_credential_lengths_and_never_the_secret(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """与上一条是**一对**：只测「原文可行动」挡不住有人把 `exc` 换成 `repr(exc)`
    或把字段值塞进消息，而那正是密钥被贴进工单的路径。

    样本刻意短于服务端下限（8 字节），否则 `_validate_credentials` 根本不会被触发；
    「看着像真凭据」是有意选的——它该出现在长度那一栏，不该出现在别处。
    """
    harness = _patch_assembly(
        monkeypatch,
        settings_overrides={"s3_secret_key": "s3cr3tX"},
    )

    code = worker.main([])
    err = capsys.readouterr().err

    assert code == worker.EXIT_UNAVAILABLE
    assert "配置无效：对象存储" in err
    assert "s3cr3tX" not in err, "密钥进了这行就等于进了工单"
    assert "secret=7" in err, "可行动的那一半是长度，不是值"
    assert harness["run"] == []


def test_a_failed_connection_exits_two_without_repeating_the_upstream_text(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """pymysql 的原文里躺着 `'kbadmin'@'10.0.0.3' (using password: YES)`，而这一行会被贴进工单。

    与 `reconcile_index._describe` 同一判据：非 `AppError` 只取类型名。
    """
    boom = RuntimeError("Access denied for user 'kbadmin'@'10.0.0.3' (using password: YES)")
    harness = _patch_assembly(monkeypatch, open_client_error=boom)

    code = worker.main([])
    err = capsys.readouterr().err

    assert code == worker.EXIT_UNAVAILABLE
    assert "连接不可用：RuntimeError" in err
    assert "using password" not in err
    assert harness["engines"][0].disposed == 1, "开一半就漏，等于留一个没人认领的池"


def test_an_app_error_keeps_its_own_message_and_still_exits_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`AppError` 的 `message` 是我们自己写的、不含上游原文，所以可以透传。

    与上一条是**一对**：只测「只取类型名」会让有人把两个分支删成一个也照样绿；只测透传
    则挡不住下一条被贴进工单的凭据。
    """
    harness = _patch_assembly(
        monkeypatch,
        open_client_error=UpstreamError("索引服务不可达", detail="dial tcp: refused"),
    )

    code = worker.main([])
    err = capsys.readouterr().err

    assert code == worker.EXIT_UNAVAILABLE
    assert "连接不可用：UpstreamError：索引服务不可达" in err
    assert "dial tcp" not in err, "detail 按设计只进日志，不进这行会被贴进工单的话"
    assert harness["run"] == []


def test_the_failure_budget_is_the_only_thing_that_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    harness = _patch_assembly(
        monkeypatch,
        summary=LoopSummary(
            stop_reason=LoopStop.FAILURES_EXHAUSTED,
            rounds=7,
            failures=5,
            last_failure="pymysql OperationalError",
            error=RuntimeError("connection lost"),
        ),
    )

    code = worker.main([])
    capsys.readouterr()

    assert code == worker.EXIT_UNHEALTHY
    assert harness["run"], "没跑过循环就不该有退出码 1"
    assert harness["log"].names()[-1] == "worker_failure_budget"


# ---------------------------------------------------------------------------
# 清单 15：心跳
# ---------------------------------------------------------------------------


def test_the_heartbeat_is_off_and_the_factory_is_only_passed_when_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """默认关（作业没有总预算时，开它就是把「卡死 900 秒被捞回」换成「永远活着」）；
    开时传的是**工厂**——`test_renewing_on_the_handlers_own_session_stays_invisible`
    证明传 Session 是无效形状：改动停在未提交的事务里，别的连接与回收器都看不见。
    """
    plain = _patch_assembly(monkeypatch)
    assert worker.main([]) == worker.EXIT_GREEN
    assert plain["run"][0]["heartbeat_session_factory"] is None

    eager = _patch_assembly(monkeypatch)
    assert worker.main(["--heartbeat"]) == worker.EXIT_GREEN
    handed = eager["run"][0]["heartbeat_session_factory"]
    assert callable(handed)
    assert not isinstance(handed, _FakeSession)
    assert handed() is eager["session"]


def test_the_loop_gets_the_worker_id_and_round_cap_it_was_handed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--max-rounds 2` 与 `--worker-id` 要真的落到 `run_worker` 的入参上。

    传丢一个的形状是「一次性维护跑成了常驻进程」——不传 max_rounds 时是有意常驻，
    传了却不生效就永远不会自己退，比报错难发现得多。
    """
    harness = _patch_assembly(monkeypatch)

    assert worker.main(["--worker-id", "w-9", "--max-rounds", "2"]) == worker.EXIT_GREEN

    call = harness["run"][0]
    assert call["worker_id"] == "w-9"
    assert call["max_rounds"] == 2
    assert call["session"] is harness["session"]
    assert set(call["handlers"]) == {JobKind.EMBED, JobKind.ACL_RECOMPUTE}
    # 停止的两个读口必须挂在**同一个对象**上：一次 SIGTERM 既要让循环判出「该停了」，
    # 也要把正睡在轮询间隔里的那一发叫醒。配成两个 channel 的话，信号只治得了
    # 「恰好没在睡」的那一次，而那个形状在测试里看起来一切正常、在凌晨的 SIGTERM 上
    # 表现为「进程收到两次终止信号才退」。
    assert call["sleeper"].__self__ is call["should_stop"].__self__
    assert call["should_stop"]() is False
    assert harness["session"].closed == 1


# ---------------------------------------------------------------------------
# 清单 17：层界门禁
# ---------------------------------------------------------------------------


def _settings_import_offenders(root: Path) -> list[str]:
    """与 `test_workers_claim` 那道门禁**逐字同一套判据**，只是换个目录跑。

    复用判据而不是另写一套：两处判据一旦分叉，「新目录被旧门禁挡住」这件事就只剩一份
    说明、没有两份事实。相对 import 不需要折算——`from ..core.config import …` 的
    `node.module` 已经是 `core.config`。按 AST 不按子串：本仓的 docstring 成段写着
    被禁的名字（`workers/__init__.py:30` 就有一条），按文本扫会红在说明文字上。
    """
    offenders: list[str] = []
    for path in sorted(root.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if "core.config" in node.module or node.module.endswith("config"):
                    offenders.append(f"{path.name}:{node.lineno} from {node.module}")
                if any(alias.name == "Settings" for alias in node.names):
                    offenders.append(f"{path.name}:{node.lineno} Settings")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if "kb.core.config" in alias.name:
                        offenders.append(f"{path.name}:{node.lineno} import {alias.name}")
    return offenders


def _transaction_quota_from_source(source: str) -> dict[str, tuple[int, int]]:
    """从旧门禁的源码里把 `_TRANSACTION_QUOTA` 的**字面量**取出来。

    用 AST + `literal_eval` 而不是正则/子串：那个文件里有个函数叫
    `test_run_once_processes_up_to_the_limit`，按文本找 "processes" 会把自己骗了——
    而这正是本用例要防的那类误判。两种赋值形状都认：那一行**带类型注解**，在 AST 里是
    `AnnAssign` 而不是 `Assign`，只扫后者会当场报「不见了」（本轮实测）。
    取不到就抛，不返回空字典——空的键集会让下面两条断言双双通过，门禁变成装饰。
    """
    for node in ast.walk(ast.parse(source)):
        targets: tuple[Any, ...]
        if isinstance(node, ast.Assign):
            targets = tuple(node.targets)
        elif isinstance(node, ast.AnnAssign):
            targets = (node.target,)
        else:
            continue
        if not any(
            isinstance(target, ast.Name) and target.id == "_TRANSACTION_QUOTA" for target in targets
        ):
            continue
        assert node.value is not None, "_TRANSACTION_QUOTA 没有值"
        value = ast.literal_eval(node.value)
        assert isinstance(value, dict)
        return value
    raise AssertionError("_TRANSACTION_QUOTA 不见了")


def _transaction_calls(source: str) -> tuple[int, int]:
    """按 AST 数属性调用，与旧门禁同一口径（docstring 里讲事务的句子不该被数成违规）。"""
    commits = rollbacks = 0
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr == "commit":
            commits += 1
        elif node.func.attr == "rollback":
            rollbacks += 1
    return commits, rollbacks


def test_the_worker_gates_do_not_reach_the_entry_layer() -> None:
    """`processes/` 不在旧门禁的目录清单里，是**分家**而不是漏扫。

    三个事实一起断，缺一个这个断言都会退化成装饰：
    **(a)** `workers/` 按那套判据干净（旧门禁今天真的在挡东西）；
    **(b)** `processes/` 按同一套判据**不干净**，本入口正是那个 offender——也就是
          「假如入口住在 workers/，旧门禁当场就会红」。这才是分家的代价；
    **(c)** 旧门禁唯一的那份目录清单（`_TRANSACTION_QUOTA` 的键）全在 `workers/` 里，
          没有一个指向 `processes/`。
    """
    assert _settings_import_offenders(_WORKERS_ROOT) == []
    entry_offenders = _settings_import_offenders(_PROCESSES_ROOT)
    assert entry_offenders, "入口若不再 import Settings，本节就白写了"
    assert any(name.startswith("worker.py:") for name in entry_offenders)

    quota = _transaction_quota_from_source(_CLAIM_GATE_SOURCE)
    workers_files = {path.name for path in _WORKERS_ROOT.glob("*.py")}
    assert set(quota) <= workers_files, f"配额表指向了非 worker 文件：{set(quota) - workers_files}"
    processes_files = {path.name for path in _PROCESSES_ROOT.glob("*.py")}
    assert set(quota) & processes_files == set()
    assert "worker.py" in processes_files


def test_the_entry_layer_opens_no_transaction() -> None:
    """入口只 `close`，不 commit 也不 rollback——提交点仍归 `runner.py` 那两处。

    旧配额表扫不到这个目录（上一条刚证），所以这条得自己站。它挡的形状很具体：
    「main 里顺手 commit 一下，好让启动日志之前的写入落库」看起来无害，实际是把
    一条 job 的原子单位劈成两半，而 `run_once` 的结算自己也在等那个边界。
    """
    for path in sorted(_PROCESSES_ROOT.glob("*.py")):
        calls = _transaction_calls(path.read_text(encoding="utf-8"))
        assert calls == (0, 0), f"{path.name} 出现了 {calls[0]} 处 commit / {calls[1]} 处 rollback"
