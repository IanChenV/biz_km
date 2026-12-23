"""生产装配点：把已翻译好的标量与客户端拼成一张可跑的 `AgentNodes`。

这一格存在的意义只有一句：**在 `services/agent/` 里，除了这里，别处都不该知道一张图有几枚
工具、时钟是谁、闸值从哪来**。此前全仓没有这样一个位置——`AgentNodes` 只在测试里构造过，
于是「生产上那张图长什么样」在代码里没有任何一处可读。

六条会在这一层写错的口径：

1. **收标量，不收 `Settings`**（定案 8）。`services/agent/**` 全树禁 import
   `kb.core.config`（`tests/test_agent_layering.py` 的 `_BANNED_PREFIXES`，含 TYPE_CHECKING
   与相对 import），本模块不例外。翻译「配置 → 标量闸值」住在调用点
   （`api/chat.py`，`rules/http-entry.md` 那句「端点只做翻译」），取向与
   `processes/worker.py:build_handlers` / `build_embed_handler` 一字不差。
   本模块因此**不给这些闸值默认值**（枚数不在这里写死，现量看下面的签名）：给了就是在这里抄第二份
   出厂默认，Settings 改默认后静默不跟。

   **那句只约束「闸值」，不约束「可选的外部输入」**（2026-12-22 口径 6 起要分开说，否则会被读成
   「本模块一律无默认」这句假话）：`breaker` 与 `mcp_tools` / `mcp_codes` 都带默认，而它们的默认
   说的是**这件事没发生**（没接熔断器 / 本轮没有 MCP），不是「某个配置项的出厂值」。2026-12-23
   格 28 起同族的第三枚是 `fault`（默认 `None` = 不注入故障，只服务探针，见函数 docstring 末段）。
   区别可判：
   给 `max_tool_calls` 一个 `3` 会让「调用点忘了传」成为合法状态，而给 `mcp_tools` 一个 `()`
   只是承认「今天没有外部工具」——后者与 `Settings.agent_mcp_servers=""` 的默认同义，抄它不产生漂移。

2. **两枚时钟，不是一枚**。`AgentNodes.clock` 是 `Callable[[], float]`（图算流逝秒数，
   `evaluate` 与 `reflow` 拿它做减法）；两枚业务工具的 clock 是 `Callable[[], datetime]`
   （`tools/period.py` 把 `current` 哨件翻译成具体月份，定案 12）。并成一枚在类型上就过不去，
   但**用 `lambda: utc_now()` 包一层塞进节点那一格**过得去，且炸点在运行期第一次 `judge`。

3. **`breaker` 默认 `None` 且本模块不构造它**。熔断器的意义是「跨请求累计」，而这张图
   **每次问答新建一次**——每请求一枚熔断器永远跳不了闸，比没有更糟（它读起来像有保护）。
   所以只能由调用点把**进程级那一枚**传进来：`api/chat.py` 交 `request.app.state.breaker`
   （构造点在 `main.create_app`，2026-12-21 P8 第三轮 格 10），`processes/worker.py` 交它自己那张。
   **默认 `None` 这一格保留是有意的**：本模块收的是「外面给的那一枚」，给不出就是没有保护——
   它不在这里替调用点做决定，也不能自己造（口径 1 那条 import 禁线）。
   同一枚 `breaker` 会经 `AgentNodes` 转给工具信封（`AttemptBudget.breaker`），于是「工具级熔断」
   在 **agent 档的 HTTP 通路**上从今天起是**已生效**的（读数是
   `tests/test_api_agent_breaker.py` 那三发，判据是网关计数而不是响应帧）。两句限定要一起说，
   少一句就把替身级读成服务端已验：**固定管线**（`mode="fixed"`）至今不接它（那条通路没有工具
   那一跳，模型那一跳要不要接是另一次裁决）；而**真上游从未把它打跳过一次闸**。

4. **观测五格由调用点传入，本模块只转发**（规矩 10：留痕不许静默）。其中 `on_drop` /
   `on_embed` **不进 `AgentNodes`**，它们进 `kb_search` 工具的构造参数——agent 路径的检索
   发生在工具内部，固定管线那两份账在本通路上不存在，漏接的症状是「一次问答零条丢弃账」。

   **同名单里只有 `on_delta` 不是观测格**（2026-12-21 起它也在尾组里，容易被当成第六格观测缝）：
   那五格写的是事件账，丢掉只影响可观测性；`on_delta` 写的是**用户的响应体**，接错方向是会对外
   说假话的（把决策轮的自述文本外吐，客户端看到的正文与落库正文就分叉）。所以它进
   `AgentNodes.on_delta` 而**只被 `complete()` 消费**，理由与只接哪一跳写在
   `nodes.py` 那枚字段的注释里。`history` 同理不是观测件——它是生成输入。
   **带默认值的入参因此不止三格**（`history` / `on_delta`，2026-12-22 起再加口径 6 那两枚 MCP 件，
   2026-12-23 起再加 `fault`），而这一族的共同后果是**「收了参数却不转发」在 lint 与类型上全绿**。
   机器落点**按格点名而不是「唯一一处」**（写「唯一」的那一刻就会漏掉新格）：
   `tests/test_agent_assembly.py::test_the_two_input_slots_are_forwarded_and_are_not_observability_seams`、
   `tests/test_api_agent.py` 那两发行级锚，以及 `fault` 那一格的
   `tests/test_agent_assembly.py::test_the_fault_seam_reaches_the_registry_and_none_keeps_it_plain`
   （本模块首跑就漏转发过一枚，读数在那两份的 docstring）。
   给 MCP 那两枚新件写锚的人请注意：**默认值把「忘了转发」伪装成「本轮没有 MCP」**，所以正向锚必须
   传非空才有效——`tests/test_api_agent.py` 里那族按调用式的 AST 锚因此是承重的，行为锚只有
   `tests/test_api_agent_mcp.py` 那一族在默认空集上恒绿。

5. **假网关只能经绝对模块路径接进来**（定案 10/11）。`agent/tools/__init__.py` 刻意零
   re-export，所以这一行的 import 语句本身就是「谁接了演示数据」的唯一答案，可 grep、可数。
   业务真网关（报销系统、订单系统）今天**没有通路**——`MockExpenseGateway` 是有意为之的
   `simulated=True` 演示件，不是「等接完再换」的占位；换成真网关是一次**替换**，
   要连 `tools/mock.py` 里那句 `simulated` 的口径一起判。

6. **MCP 的两枚入参是「别人已经做完决定的产物」，本模块不再做一次决定**。
   `mcp_tools` 只能是 `services/mcp/wiring.py:mcp_turn` 交回的那一批（桥已拼前缀、已过 allowlist、
   已在注册期闸上筛过），`mcp_codes` 只能是同一轮账里折出的降级码。这里**不许** import
   `services/mcp/`（那是包级方向 `services.mcp → services.agent` 的逆向，会造环），也不许自己
   `bridge_mcp_tools(...)`——那会把「一轮问答开几条会话」从调用点的一处变成两处。**重名不在桥里判
   也不在本模块里判**：唯一入口仍是 `ToolRegistry`（`services/agent/mcp.py` 模块头第 3 条），
   本模块只负责把本地三枚排在前面，让「远端一枚叫 `kb_search`」撞在闸上而不是把内部检索顶掉。
   于是本文件头那句「别处都不该知道一张图有几枚工具」第一次有了例外，且是**正确的**例外：
   工具**总数**由部署配置决定，而装配点仍然是「本地那三枚是谁」的唯一答案。
   `mcp_codes` 走 `AgentNodes.assembly_codes` 而不是并进 `nodes.py` 的 `_TOOL_CODES`——
   那一句的完整理由（以及为什么它必须在 `new_state` 种进而不在 `finish_outcome` 补）写在
   `nodes.py` 的 `_TOOL_CODES` 注释与类 docstring「装配侧」那一段。

`ActorContext` 在本模块内部构造（不开放为参数）：只要签名里有一个 `actor` 位置，调用点就能把
请求那枚已 commit + close 的 Session 递进答案线程（`rules/http-entry.md` 三条线程口径第一条），
而它在类型上完全合法。收 Session 本身，那次误用就退化成一显式重新构造——看得见的一次决定。
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from kb.db.models.common import utc_now
from kb.llm.call import CallChain
from kb.llm.policy import model_chain
from kb.services.agent.context import ActorContext
from kb.services.agent.graph import soft_max_steps
from kb.services.agent.nodes import AgentNodes
from kb.services.agent.tool import Tool, ToolRegistry
from kb.services.agent.tools.expense import ExpenseTool
from kb.services.agent.tools.kb_search import KbSearchTool
from kb.services.agent.tools.mock import (
    FaultTool,
    ToolFault,
    ToolFaultKind,
    build_gateways,
)
from kb.services.agent.tools.order import OrderTool

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from kb.domain.model_profile import ModelProfile
    from kb.llm.breaker import CircuitBreaker
    from kb.llm.chat import ChatClient
    from kb.llm.embeddings import BatchReport, Embedder
    from kb.llm.policy import RetryPolicy, TimeoutPolicy
    from kb.llm.toolcall import ToolDecisionClient
    from kb.services.agent.mcp import McpTool
    from kb.services.agent.nodes import CallReport
    from kb.services.agent.outcome import ToolTrace
    from kb.services.generation.outcome import AnswerOutcome
    from kb.services.qanswer.records import PriorTurn
    from kb.services.retrieval.citations import Dropped
    from kb.services.retrieval.config import RetrievalConfig
    from kb.services.retrieval.principals import PrincipalView
    from kb.services.retrieval.rerank import Reranker

__all__ = ["build_agent_nodes"]


def _wrap_tool_fault(tools: list[Tool], fault: ToolFault | None) -> list[Tool]:
    """工具缝：把点名那一枚换成 `FaultTool`；`unavailable` 档与无故障时原样交回。

    只有「命中零枚」才抛，因为那一格是**注了等于没注**唯一的静默形状——`FaultTool` 自己已经
    挡住「包在另一枚工具上」，而名字对整个不上时它会一次都不触发，探针于是读到满桌正常数。
    不放宽成「对不上就跳过」：那种写法在替身档照样绿。

    名单只看本地三枚而不看 `ToolRegistry` 的全量：桥进来的远端工具坏了该由 `services/mcp/`
    自己发 `tool_unavailable`（那条通路已有翻译），在这里再包一层会把「远端服务挂了」说成
    「本地工具坏了」，也就是规矩 10 禁的顶码。返回新列表而不原地改：`tools` 是调用方刚拼好的。
    """
    if fault is None or fault.kind is ToolFaultKind.UNAVAILABLE:
        return tools
    if not any(tool.spec.name == fault.tool for tool in tools):
        names = ", ".join(sorted(tool.spec.name for tool in tools))
        raise ValueError(
            f"故障档点名 {fault.tool!r}，而本地三枚里没有这一枚（在册：{names}）"
            "——注入压根不会发生"
        )
    return [FaultTool(tool, fault) if tool.spec.name == fault.tool else tool for tool in tools]


def build_agent_nodes(
    *,
    session: Session,
    tenant_id: int,
    actor_user_id: int,
    principal_view: PrincipalView,
    request_id: str,
    index: object,
    embedder: Embedder,
    reranker: Reranker | None,
    config: RetrievalConfig,
    profile: ModelProfile,
    chat: ChatClient,
    history: Sequence[PriorTurn] = (),
    decision_client: ToolDecisionClient,
    retry: RetryPolicy,
    tool_retry: RetryPolicy,
    timeout: TimeoutPolicy,
    max_tool_calls: int,
    tool_result_max_chars: int,
    facts_max_chars: int,
    budget_seconds: float,
    tool_timeout_seconds: float,
    mcp_tools: Sequence[McpTool] = (),
    mcp_codes: Sequence[str] = (),
    breaker: CircuitBreaker | None = None,
    fault: ToolFault | None = None,
    on_call: Callable[[CallReport], None] | None = None,
    on_answer: Callable[[AnswerOutcome], None] | None = None,
    on_trace: Callable[[ToolTrace], None] | None = None,
    on_drop: Callable[[Dropped], None] | None = None,
    on_embed: Callable[[BatchReport], None] | None = None,
    on_delta: Callable[[str], None] | None = None,
) -> AgentNodes:
    """装配一次问答要用的那张图。全程无 IO、无提交、无副作用。

    **调用方的义务**（本函数挡不住，因为挡它就要读配置或开第二份真值）：

    - 标量闸值取自 `settings.agent_*`，不在这里也不在端点里重抄字面量。
    - `session` 是**本线程自持自提**的那一枚（`api/chat.py` 的答案线程），不是请求 Session。
    - `principal_view` 由 `services/acl` 展开，`ActorContext` 会当场判它与 `actor_user_id` 相等；
      不等就抛 `ValueError`（规矩 21：越过 pydantic 的身份不自洽是我方 bug，生产侧 500）。
    - 观测件由 `core/observability.sink_for` 产出，且**只接受它的产物**——sink 真抛时会被
      `complete()` 下面那个 `except Exception` 收成 `aborted`，表现是假流中断而不是「日志坏了」。
    - `mcp_tools` 与 `mcp_codes` **必须取自同一个 `mcp_turn` 结果**，且那个 `with` 要罩到图跑完
      （口径 6）：只罩到装配那一行的话，工具对象还活着而它背后的子进程已经拆了，症状是
      「模型挑得到那枚工具、每次调用都失败」，而失败码是 `tool_unavailable`——把一次作用域错误
      说成一次远端故障。锚在 `tests/test_api_agent.py` 那族按调用式的 AST 扫描里。

    `retry` 一条给两链（`nodes.py` 字段表明写「两条链共用」），并**同样**给检索工具：
    一次问答里工具内的 RPC 与图内的 RPC 面对的是同一个上游，分两张表会漂。

    `tool_retry` 是格 2 新加的第二枚，与上面那句**不冲突**，因为它管的不是同一跳：`retry` 管的是
    图**自己**发出去的那些模型调用、以及 `kb_search` 内部那次检索 RPC；`tool_retry` 管的是
    「一次工具调用失败后，要不要把整个工具再跑一遍」那一层外环（`llm/tool_attempt.py`）。
    两枚在调用点是**不同的调用式**（读侧 `read_retry_policy_from_settings` 对写侧
    `retry_policy_from_settings`），理由逐字写在那两份里；把它们合成一枚会让工具那一跳一次都不重试。
    嵌套由此变成「外环 3 次 x 内环 1 次」而不是 3x3——内层是读侧，本就 1 次。

    `fault` 是 roadmap 任务 4 §6 第 3 步要的**唯一注入缝**，默认 `None`。生产通路
    （`api/chat.py`、`processes/worker.py`）**零调用点传它**，判据
    `grep -rnE "(^|[^a-zA-Z_])fault=" src/kb/api src/kb/processes` → 0 命中（写这格时现量）。
    **别把那条 pattern 缩成裸的一串**：少了词界它把 `default=` 一起抓进来，
    本仓当场量到 5 条假命中。

    为什么缝开在这里而不是让探针装配完再换 registry：`ToolRegistry` 交出的是 `ResolvedTool`
    （把 `Tool` 拆成 `spec` 与绑好的 `run`），**装配之后再也拿不回工具对象**，于是「装配完再换」
    只剩两条路——要么重建三枚工具（那份构造参数就成了第二处真值，改一次签名探针就静默量到
    另一个对象），要么绕开本函数（那 20 题的基线就不再是生产那张图）。两条都比「多一枚默认参数」贵。
    代价如实记在这里：**生产签名从此带了一枚只服务量具的参数**，它是可选输入而不是闸值
    （口径 1 末段），且 `None` 那一支与改动前逐字同形。
    """
    # 网关缝只接 `unavailable`，另两档由 `_wrap_tool_fault` 接走（分流判据住在 mock 那侧的构造期闸，
    # 这里只负责「不给它递错档」，否则 `build_gateways` 会当场抛）。`fault is None` 时
    # `build_gateways(None)` 交回的就是 `MockExpenseGateway()` / `MockOrderGateway()` 两枚实例，
    # 与改动前逐字同形——生产通路上没有任何一行读到过 `fault`。
    gateway_fault = fault if fault is not None and fault.kind is ToolFaultKind.UNAVAILABLE else None
    expense_gateway, order_gateway = build_gateways(gateway_fault)

    local_tools: list[Tool] = [
        KbSearchTool(
            index=index,
            embedder=embedder,
            retry=retry,
            config=config,
            profile=profile,
            max_chars=tool_result_max_chars,
            reranker=reranker,
            breaker=breaker,
            on_drop=on_drop,
            on_embed=on_embed,
        ),
        ExpenseTool(
            gateway=expense_gateway,
            max_chars=tool_result_max_chars,
            clock=utc_now,
        ),
        OrderTool(
            gateway=order_gateway,
            max_chars=tool_result_max_chars,
            clock=utc_now,
        ),
    ]
    local_tools = _wrap_tool_fault(local_tools, fault)

    registry = ToolRegistry(
        [
            *local_tools,
            # 外部 server 桥进来的工具排在本地三枚之后：本地名先占位，于是「远端有一枚叫
            # `kb_search` 的工具」会在 `ToolRegistry` 的重名闸上撞，而不是把内部检索静默顶掉。
            # 桥自己已带 `{server}_` 前缀，这里是第二道而不是唯一一道。
            *mcp_tools,
        ]
    )

    # 两条链逐字相同是刻意的：档位只有一枚 `llm_model` + 一枚退路，决策与收尾吃同一条降级链
    # （固定管线在 `services/generation/answer.py` 里也是同一份 `model_chain(profile)`）。
    # 在这里分成两条会造出一个没有出处的事实——「决策可以不降级而答案降级」。
    chain = CallChain(model_chain(profile))

    return AgentNodes(
        registry=registry,
        actor=ActorContext(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            principal_view=principal_view,
            request_id=request_id,
            session=session,
        ),
        decision_client=decision_client,
        decision_chain=chain,
        generation_chain=chain,
        chat=chat,
        history=history,
        retry=retry,
        tool_retry=tool_retry,
        tool_timeout_seconds=tool_timeout_seconds,
        timeout=timeout,
        token_budget=profile.chat_token_budget,
        max_tool_calls=max_tool_calls,
        max_steps=soft_max_steps(max_tool_calls),
        facts_max_chars=facts_max_chars,
        budget_seconds=budget_seconds,
        clock=time.monotonic,
        sleeper=time.sleep,
        rng=random.random,
        breaker=breaker,
        # 装配期就成立的降级证据（今天唯一的来源是「某台 MCP 没连上」）；它不进 `AgentState`
        # 的通道而是进 `AgentNodes`，由 `new_state` 种进状态——理由写在 `nodes.py` 那枚字段。
        assembly_codes=tuple(mcp_codes),
        on_call=on_call,
        on_answer=on_answer,
        on_trace=on_trace,
        # 上面三枚是观测缝，这一枚不是（口径 4 末段）：它接的是对外正文通道，
        # 只有 `complete()` 消费它，决策那一跳不外吐。
        on_delta=on_delta,
    )
