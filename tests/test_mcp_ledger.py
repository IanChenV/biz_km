"""MCP 进程内账：每台每个来源只留最近一次，探针一次只允许一台在跑。

这枚账本**不落库**，理由与 `app.state.breaker` 同族：它是「本进程最近连过什么」，
不是业务事实。跨副本不可聚合这句是口径而不是缺陷（`rules/http-entry.md` 第⑤区同族）。

四条只有写成断言才挡得住的形状：

- **只存最新一份**：留历史会让「这台现在通不通」在界面上变成「最近一次是哪一次」的问题，
  而读端要答的是前者。替换必须写新对象而不就地改（不可变值对象）。
- **问答来源与探针来源分两栏**：这一轮的立件理由就是「一次**真问答**里连了几次 MCP」，
  而管理员手点一发探针会把那一格顶掉——两件事指向不同动作（规矩 10 不许互顶）。
- **探针锁按台而不是全局**：一台挂住的 server 不该让运维连另一台都测不了；但同一台并发测两次
  必须退 409——子进程是按声明表 spawn 的，两个探针同时打同一台会互相把对方打成「连不上」。
- **`denied` 只留计数、`unused` 留名字**：前者是远端自己写的工具名（不该出响应体），
  后者是我们自己 allowlist 里的那几行（正是管理端要交出的答案）。两件事不许顶替（规矩 10）。
"""

from __future__ import annotations

import threading
from dataclasses import FrozenInstanceError
from datetime import datetime
from typing import Any, get_args

import pytest

from kb.core.errors import ConflictError, NotFoundError
from kb.services.mcp.ledger import (
    SOURCE_PROBE,
    SOURCE_TURN,
    VERDICT_CONNECTED,
    VERDICT_GATE_REJECTED,
    VERDICT_NEVER_PROBED,
    VERDICT_UNREACHABLE,
    McpAttempt,
    McpLedger,
    McpVerdict,
)

WHEN = datetime(2026, 12, 22, 3, 0, 0)


def _attempt(server: str = "crm", **overrides: Any) -> McpAttempt:
    fields: dict[str, Any] = {
        "server": server,
        "verdict": VERDICT_CONNECTED,
        "at": WHEN,
        "elapsed_ms": 12,
        "discovered": 4,
        "bridged": 2,
        "denied_count": 2,
        "unused": ("crm_search",),
        "stage": "",
    }
    fields.update(overrides)
    return McpAttempt(**fields)


def test_verdict_members_are_the_four_the_surface_labels() -> None:
    """四档是对外译名表（`POOL_TRUTH["MCP_VERDICT_LABELS"]`）的真值面，少一档界面就画不出那一行。"""
    assert {
        VERDICT_CONNECTED,
        VERDICT_UNREACHABLE,
        VERDICT_GATE_REJECTED,
        VERDICT_NEVER_PROBED,
    } == {"connected", "unreachable", "gate_rejected", "never_probed"}


def test_the_verdict_constants_are_the_literal() -> None:
    """四枚常量与 `McpVerdict` 不许漂移成两份名单。

    译名表拍的是 `Literal`（`get_args`），而写入点写的是常量——两处各改一半的症状是
    「界面少一档而账里照样写得出」，那是一格画不出来的状态而不是一个报错。
    """
    assert set(get_args(McpVerdict)) == {
        VERDICT_CONNECTED,
        VERDICT_UNREACHABLE,
        VERDICT_GATE_REJECTED,
        VERDICT_NEVER_PROBED,
    }


def test_the_source_members_are_the_two_the_read_end_renders() -> None:
    assert (SOURCE_TURN, SOURCE_PROBE) == ("turn", "probe")


def test_the_ledger_adopts_the_declaration_at_assembly() -> None:
    """「配了哪台」由声明表回答而不是由账回答，所以键集在构造那一刻就固定了。"""
    ledger = McpLedger(("crm", "erp"))

    assert ledger.declared == ("crm", "erp")


def test_a_fresh_ledger_holds_nothing() -> None:
    ledger = McpLedger(("crm", "erp"))

    assert ledger.snapshot(source=SOURCE_TURN) == ()
    assert ledger.attempt("crm", source=SOURCE_TURN) is None


def test_the_recorded_attempt_is_readable_back() -> None:
    ledger = McpLedger(("crm",))
    attempt = _attempt()

    ledger.record(attempt, source=SOURCE_TURN)

    assert ledger.attempt("crm", source=SOURCE_TURN) is attempt


def test_a_probe_reading_does_not_replace_the_turn_reading() -> None:
    """本册立件的那一问「一次真问答里连了几次」不许被一发手点探针顶掉。

    预期红位置：两栏并成一栏 → 红在 `probe_of is None` 之前那一行（读到探针那份），
    而 `last_probe` 那格看起来一切正常——并栏在界面上不会报错，只会答非所问。
    """
    ledger = McpLedger(("crm",))
    turn = _attempt(discovered=4)
    probe = _attempt(discovered=9, verdict=VERDICT_UNREACHABLE)

    ledger.record(turn, source=SOURCE_TURN)
    ledger.record(probe, source=SOURCE_PROBE)

    assert ledger.attempt("crm", source=SOURCE_TURN) is turn
    assert ledger.attempt("crm", source=SOURCE_PROBE) is probe
    # 两栏各自只留一份：来源不是第三个维度。
    assert len(ledger.snapshot(source=SOURCE_PROBE)) == 1


def test_a_second_attempt_replaces_the_first_one() -> None:
    ledger = McpLedger(("crm",))
    ledger.record(_attempt(discovered=4), source=SOURCE_TURN)
    ledger.record(_attempt(discovered=7, verdict=VERDICT_UNREACHABLE), source=SOURCE_TURN)

    stored = ledger.attempt("crm", source=SOURCE_TURN)
    assert stored is not None
    assert stored.discovered == 7
    assert stored.verdict == VERDICT_UNREACHABLE
    assert len(ledger.snapshot(source=SOURCE_TURN)) == 1


def test_the_snapshot_is_ordered_and_is_a_copy() -> None:
    ledger = McpLedger(("beta", "alpha"))
    ledger.record(_attempt(server="beta"), source=SOURCE_TURN)
    ledger.record(_attempt(server="alpha"), source=SOURCE_TURN)

    names = tuple(item.server for item in ledger.snapshot(source=SOURCE_TURN))
    assert names == ("alpha", "beta")

    # 交回的是新 tuple：拿它改内部状态是这一族最安静的坏法
    assert ledger.snapshot(source=SOURCE_TURN) is not ledger.snapshot(source=SOURCE_TURN)


def test_an_attempt_for_an_undeclared_server_is_not_recorded() -> None:
    """台账的键集来自声明表；给一枚没声明的名字写账会读出一台界面上不存在的服务器。"""
    ledger = McpLedger(("crm",))

    ledger.record(_attempt(server="ghost"), source=SOURCE_TURN)

    assert ledger.snapshot(source=SOURCE_TURN) == ()


def test_the_attempt_value_object_is_frozen() -> None:
    """断的是 `FrozenInstanceError` 而不是「任意异常」：后者会让「改成一个 property」也算通过。"""
    attempt = _attempt()

    with pytest.raises(FrozenInstanceError):
        attempt.verdict = VERDICT_UNREACHABLE  # type: ignore[misc]


def test_probe_slot_is_exclusive_per_server() -> None:
    ledger = McpLedger(("crm", "erp"))

    with ledger.probe_slot("crm"):
        with pytest.raises(ConflictError) as caught, ledger.probe_slot("crm"):
            pass
        # 复用既有 409 一族：零新错误码，也就动不到 `docs/api.md` 的两张错误码表
        assert caught.value.http_status == 409
        assert caught.value.code == "conflict"
        # 另一台不受影响——「一台挂住把整张表锁死」不是探针该有的形状
        with ledger.probe_slot("erp"):
            pass

    with ledger.probe_slot("crm"):
        pass


def test_probe_slot_releases_when_the_body_raises() -> None:
    ledger = McpLedger(("crm",))

    with pytest.raises(RuntimeError), ledger.probe_slot("crm"):
        raise RuntimeError("子进程起不来")

    with ledger.probe_slot("crm"):
        pass


def test_probe_slot_for_an_undeclared_server_is_a_404() -> None:
    """端点先查声明表再取锁；这一发兜的是「顺序被反过来写」——那时 ghost 会是 409。"""
    ledger = McpLedger(("crm",))

    with pytest.raises(NotFoundError), ledger.probe_slot("ghost"):
        pass


def test_the_missing_server_name_is_not_echoed_back() -> None:
    """404 的文案不带那串服务名：它是客户端写进 URL 的任意串，而 message 原样出到响应体。"""
    ledger = McpLedger(("crm",))
    injected = "<img src=x onerror=alert(1)>"

    with pytest.raises(NotFoundError) as caught, ledger.probe_slot(injected):
        pass

    assert injected not in caught.value.message


def test_only_one_of_two_threads_gets_the_slot() -> None:
    """两枚事件分开：一枚说「第一个进了」，一枚说「可以退了」。

    第一稿把两件事并成一枚 `gate`——于是主线程等的那枚旗标只能由它自己置位，
    `assert gate.wait(0.5)` 恒假。坏的不是被测代码而是这发判据自己（规矩 24 那条
    「RED 档不检验判据自身的自洽性」），它红的位置与被测行为无关。
    """
    ledger = McpLedger(("crm",))
    entered = threading.Event()
    release = threading.Event()
    results: list[str] = []

    def probe(tag: str) -> None:
        try:
            with ledger.probe_slot("crm"):
                results.append(tag)
                entered.set()
                release.wait(2.0)
        except ConflictError:
            results.append(f"{tag}:busy")

    first = threading.Thread(target=probe, args=("a",))
    first.start()
    assert entered.wait(0.5), "第一枚探针没能进临界区——这发量不到第二枚"
    second = threading.Thread(target=probe, args=("b",))
    second.start()
    second.join(2.0)
    release.set()
    first.join(2.0)

    assert sorted(results) == ["a", "b:busy"]


def test_recording_and_reading_from_another_thread_stay_consistent() -> None:
    """写时替换整枚值对象而不是改字段：读到「半新的那一台」比读到旧的更难查。"""
    ledger = McpLedger(("crm",))
    errors: list[BaseException] = []

    def writer() -> None:
        try:
            for index in range(200):
                ledger.record(_attempt(discovered=index, elapsed_ms=index), source=SOURCE_TURN)
        except BaseException as exc:
            errors.append(exc)

    def reader() -> None:
        try:
            for _ in range(200):
                stored = ledger.attempt("crm", source=SOURCE_TURN)
                if stored is None:
                    continue
                assert stored.discovered == stored.elapsed_ms, "读到了半新半旧的一台"
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=writer), threading.Thread(target=reader)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5.0)

    assert errors == []
