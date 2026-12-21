r"""HTTP 进程那张**进程级熔断器**：同一工具连续失败后，第二个请求直接走降级而不发 RPC。

**证明范围**：SQLite 文件库 + `SearchStub` + `StubEmbedder` + `AgenticChatStub` + 真
`CircuitBreaker`（它不是替身——本文件要验的正是它接进 HTTP 进程之后的跨请求状态）。
所以这一族证的是**接上了、且按桶生效**，不证「真上游会把它打跳闸」——后者属
`*_server.py` 那一档（它的前置不止配置四样，第五样见 `docs/progress/p8-round3.md`
格 9 §3 第 2 条），见文末「未验」。

**为什么另起一个文件**：`test_api_agent.py` 钉的是「档位怎么分派、零件怎么接到图上」，
那是**单请求**的形状；本文件的用例必须跨请求共享同一个应用（熔断状态活在 `app.state`，
不在请求里），断言的也是「第二发的 RPC 计数不涨」这种时间上的性质。混在一个文件里，
改档位接线会红在一堆计数用例上，反之亦然。

三发各自挡一种坏法：

1. **发 1（验收句本体）**：`app.state` 上没挂 breaker、或 `build_agent_nodes` 漏传它 ⇒
   第二发照样捶网关 ⇒ 计数涨。这一发是路线图那句验收的兑现方。
2. **发 2（桶键的射程）**：把熔断做成「进程级但一刀切」（键里不含工具名、或整轮共用一枚桶）
   ⇒ 第二发的**报销**网关也不发 RPC ⇒ 计数不涨。只有「坏的那枚不涨、好的那枚涨」分得开。
3. **锚（阈值来自配置）**：构造点写成 `CircuitBreaker()` ⇒ 阈值回到出厂 5/10，
   本文件那组 `1/1` 配置不生效，发 1 与发 2 一起红——所以单独钉一次，让红话指向构造点。

另有两条**只登记不修**的观察，写在这里而不是藏在断言里（规矩 10）：
被拦那一发在 `audit_log` 上与「派发后失败」**同码同形**（`ToolTrace.as_detail()` 的六键里没有
`dispatched`），所以界面上分不出「网关回了错」与「我方压根没发」——本文件用网关计数把这两件事
在测试里分开，而生产里分开它属独立一格。以及固定管线（`mode="fixed"`）至今不接 breaker：
它没有工具那一跳，而模型那一跳要不要接是另一次裁决。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from kb.api.chat import CHAT_MODE_AGENT
from kb.db.models.audit import AuditLog
from kb.llm.breaker import FAILURE_GROUP_TRANSPORT, BreakerState
from kb.llm.tool_attempt import tool_target
from kb.llm.wiring import breaker_policy_from_settings
from kb.services.agent.tools.mock import MockExpenseGateway, MockOrderGateway
from kb.services.generation.outcome import GenerationCode
from stubs import assistant_with_calls
from test_api_agent import _AGENT_MONTH, _AGENT_SEARCH_QUERY, agent_world
from test_api_chat import ANSWER, World, frame_of, frames_of, names

_ORDER_TOOL = "order_lookup"
_EXPENSE_TOOL = "expense_report"

#: 让「一次失败就跳闸」在测试里成立的那组配置。三枚都必须经 `Settings` 来，而不是在测试里
#: 直接造一枚 `CircuitBreaker` 塞进去：本文件要验的是**生产通路**上那张 breaker 会跨请求累计，
#: 自己造就退化成「测了熔断器自己」（那一档住在 `tests/test_llm_breaker.py`）。
#:
#: `llm_max_attempts` 与熔断无关而**必须同批**：默认 3 会让第一发捶网关三次，于是「跳闸前
#: 累计了几次失败」变成读实现的步数而不是读配置的阈值，第二发的期望计数也随之漂移。
#: 钉成 1 之后，第一发恰好一次 RPC、一次失败、一次跳闸，逐格可数。
_BREAKER_TRIP: dict[str, object] = {
    "breaker_failure_threshold": 1,
    "breaker_min_calls": 1,
    "llm_max_attempts": 1,
}


def _fail_the_order_gateway(monkeypatch: pytest.MonkeyPatch, hits: list[int]) -> None:
    """让订单网关每次取数都抛一次传输故障，并记下它**真被打过**几次。

    打在**类**上而不是实例上：`services/agent/assembly.py` 每请求现造一枚 `MockOrderGateway()`
    （口径 5），patch 实例会 patch 到一枚没人用的对象——那是本格最省事也最无效的写法。

    抛 `httpx.ConnectTimeout` 而不是自造异常，是因为只有它能穿过
    `tools/upstream.py:call_upstream` 的翻译、再被 `classify` 沿 `__cause__` 认回
    `CONNECT_TIMEOUT`（⇒ transport 族 ⇒ 进熔断桶）。随手抛一枚 `RuntimeError` 会折成 UNKNOWN，
    **既不进桶也不算连续失败**，于是这发用例绿在一个压根没建立熔断状态的前提上。
    """

    def boom(self: object, *_args: object, **_kwargs: object) -> None:
        hits.append(1)
        raise httpx.ConnectTimeout("替身：订单网关连不上")

    monkeypatch.setattr(MockOrderGateway, "fetch", boom)


def _count_expense_calls(monkeypatch: pytest.MonkeyPatch, hits: list[int]) -> None:
    """给报销网关套一层计数器，**照原样放行**（它是好使的那一枚，计数只是观测面）。

    原方法必须在 `setattr` **之前**取出来存成局部量： setattr 之后再去类上读
    `__dict__["fetch"]` 读到的就是 `wrapped` 自己，于是每调一次自我递归一次。
    """
    original: Any = MockExpenseGateway.fetch

    def wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
        hits.append(1)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(MockExpenseGateway, "fetch", wrapped)


def _open_buckets(world: World) -> list[tuple[str, str]]:
    """此刻开着的桶，`(model 列, 失败族)` 二元组。

    只筛 `OPEN` 而不是断全表：`llm/call.py` 的 `_note_success` 对**三个失败族各记一笔**，
    所以一次正常问答就会给模型名造出三枚 CLOSED 桶。断「快照里有几枚桶」会把那条无关事实
    钉进本用例，而它说的既不是接没接、也不是按哪个桶拦。
    """
    return [
        (bucket.model, bucket.group)
        for bucket in world.app.state.breaker.snapshot()
        if bucket.state is BreakerState.OPEN
    ]


def _assert_ran_to_completion(frames: list[tuple[str, dict[str, Any]]]) -> None:
    """只判「首帧是 `meta`、末帧是 `done`、全程没有 `error`」，**不判 delta 枚数**。

    本格承重的是网关计数，帧形只是前置守卫（一次失败的问答会让计数看起来像「拦住了」）。
    原先这里写的是 `names(frames) == ["meta", "done"]`——那是把「agent 档不发 delta」
    当成事实抄了第二遍，而那条口径 2026-12-21 起已由 `tests/test_api_agent.py` 翻向。
    枚数的真值源只能有一处：抄在这里，它只会随上游剧本的分块漂。
    """
    order = names(frames)
    assert order[0] == "meta", order
    assert order[-1] == "done", order
    assert "error" not in order, order


def _tool_codes_of(world: World, request_id: str, tool: str) -> tuple[list[str], int]:
    """那一发里该工具的审计行：`detail["codes"]` 与 `detail["elapsed_ms"]`。"""
    with world.factory() as session:
        statement = (
            select(AuditLog)
            .where(AuditLog.request_id == request_id, AuditLog.target_id == tool)
            .order_by(AuditLog.id)
        )
        rows = list(session.scalars(statement))
    assert len(rows) == 1, f"{tool} 在 request_id={request_id} 上落了几行：{len(rows)}"
    detail = rows[0].detail
    return list(detail["codes"]), int(detail["elapsed_ms"])


# --------------------------------------------------------------------------------------
# 验收句：第二发直接降级而不发 RPC
# --------------------------------------------------------------------------------------


def test_a_tool_that_failed_in_an_earlier_request_is_refused_without_a_second_rpc(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同一工具连续失败跳闸后，**下一个请求**不再捶它，而答案照样出、账上带码。

    路线图 任务 4 的验收句在这一发上兑现。判据是**网关计数**，不是 `elapsed_ms == 0` 也不是
    审计里的某个旗标：前者在生产钟下与「一次很快的失败」同形，后者根本不存在（模块头第二条）。

    第二发里 `kb_search` 照发（索引调用涨了）而订单照拦（计数不涨）——这一对比是本发
    「不发 RPC」不成立的唯一反证方向：若整条请求被短路、或决策根本没再要工具，
    两个计数会一起不动，而那句话读起来仍像验收通过。
    """
    hits: list[int] = []
    _fail_the_order_gateway(monkeypatch, hits)
    # 脚本**只有**一拍要工具，靠 `DecisionStub` 越界取末项让每一拍都要它。第二项那种
    # 「收尾拍」在这里是错的：第一发把它消费掉之后，第二发的决策就会直接拿到「不要再要工具」，
    # 于是第二发压根没走到工具节点——那会绿在「模型没要」上而不是绿在「我方拦了」上，
    # 而这两种形状在响应帧上完全同形（2026-12-21 首跑就是这么过的）。
    decisions = (
        assistant_with_calls(
            [
                ("kb_search", {"query": _AGENT_SEARCH_QUERY}, "call-kb"),
                (_ORDER_TOOL, {"period": _AGENT_MONTH}, "call-order"),
            ]
        ),
    )
    with agent_world(tmp_path, decisions, settings_kwargs=_BREAKER_TRIP) as world:
        world.arm(0, 1)

        first = world.post(mode=CHAT_MODE_AGENT)
        _assert_ran_to_completion(frames_of(first))
        assert len(hits) == 1, "第一发没真打那次网关——跳闸的前提压根没建立"
        assert _open_buckets(world) == [(tool_target(_ORDER_TOOL), FAILURE_GROUP_TRANSPORT)]

        index_calls = len(world.index.calls)
        hops = world.chat.decisions.hop_count

        second = world.post(mode=CHAT_MODE_AGENT)
        _assert_ran_to_completion(frames_of(second))
        assert len(hits) == 1, "第二发又捶了一次订单网关——breaker 没接上，或桶没跳闸"
        assert world.chat.decisions.hop_count > hops, "第二发没再走决策——那不是熔断而是提前收尾"
        assert len(world.index.calls) > index_calls, "同一发里 kb_search 也没发——那是短路不是熔断"

        done = frame_of(frames_of(second), "done")
        assert done["content"] == ANSWER, "被拦的那枚工具把整轮问答带崩了"
        assert GenerationCode.TOOL_UNAVAILABLE.value in done["degraded_codes"]
        assert done["is_degraded"] is True
        assert world.counts() == (2, 4)

        codes, elapsed = _tool_codes_of(
            world, str(second.headers["x-request-id"]), _ORDER_TOOL
        )
        assert GenerationCode.TOOL_UNAVAILABLE.value in codes
        assert elapsed == 0


# --------------------------------------------------------------------------------------
# 桶键的射程：只拦坏的那一枚
# --------------------------------------------------------------------------------------


def test_the_open_breaker_blocks_only_the_tool_that_failed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """两枚工具同批要，只有挂掉那枚被拦；另一枚照发。

    挡的是「进程级但一刀切」这一族写法：把桶键里的工具名去掉、或让所有工具共用一枚定长键，
    本发仍然是「第二发答案照常出、账上带 `tool_unavailable`」——发 1 全绿，而线上会变成
    「一个网关抖一下，另两个业务系统一起停摆」。只有**两个计数分头涨**分得开这两件事。
    """
    broken: list[int] = []
    healthy: list[int] = []
    _fail_the_order_gateway(monkeypatch, broken)
    _count_expense_calls(monkeypatch, healthy)
    # 脚本只有一拍，理由与发 1 同（收尾拍会让第二发压根不再要工具，于是绿在「模型没问」上）。
    decisions = (
        assistant_with_calls(
            [
                (_ORDER_TOOL, {"period": _AGENT_MONTH}, "call-order"),
                (_EXPENSE_TOOL, {"period": _AGENT_MONTH}, "call-expense"),
            ]
        ),
    )
    with agent_world(tmp_path, decisions, settings_kwargs=_BREAKER_TRIP) as world:
        world.post(mode=CHAT_MODE_AGENT)
        assert (len(broken), len(healthy)) == (1, 1)
        assert _open_buckets(world) == [(tool_target(_ORDER_TOOL), FAILURE_GROUP_TRANSPORT)]

        world.post(mode=CHAT_MODE_AGENT)
        assert len(broken) == 1, "订单桶跳闸后第二发仍捶了订单网关"
        assert len(healthy) == 2, "报销被订单连坐了——桶键没含工具名，或熔断被做成了整轮一刀切"


# --------------------------------------------------------------------------------------
# 构造点：那一枚 breaker 由本进程的配置决定
# --------------------------------------------------------------------------------------


def test_the_http_breaker_policy_comes_from_the_same_settings_as_its_process(
    tmp_path: Path,
) -> None:
    """`app.state.breaker` 的策略 == 本进程 `Settings` 翻译出来的那份。

    **写死 `CircuitBreaker()`** ⇒ 运维改 `BREAKER_*` 而 HTTP 进程不跟：前两发会一起红，
    但红话指向「熔断没生效」而不是指向构造点，所以这里单独钉一次。
    **端点里每请求现造一枚** ⇒ 永远跳不了闸（`assembly.py` 口径 3 自己论证过的那件事），
    那条由发 1 挡，这里不重复。

    断 `policy` 相等而不是断对象身份：`BreakerPolicy` 是 frozen dataclass，按值比即可；
    按身份比要再造一份第二真值来源。空快照那一格证的是「装配期就在那儿」——它在第一发
    之前就存在，且没被任何一次构造烧掉账。
    """
    with agent_world(tmp_path, settings_kwargs=_BREAKER_TRIP) as world:
        breaker = world.app.state.breaker
        assert breaker.policy == breaker_policy_from_settings(world.settings)
        assert breaker.policy.failure_threshold == 1
        assert breaker.policy.min_calls == 1
        assert breaker.snapshot() == ()
