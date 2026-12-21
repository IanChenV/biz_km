"""生产装配点：把已翻译好的标量与客户端拼成一张可跑的 `AgentNodes`。

这一格存在的意义只有一句：**在 `services/agent/` 里，除了这里，别处都不该知道一张图有几枚
工具、时钟是谁、闸值从哪来**。此前全仓没有这样一个位置——`AgentNodes` 只在测试里构造过，
于是「生产上那张图长什么样」在代码里没有任何一处可读。

五条会在这一层写错的口径：

1. **收标量，不收 `Settings`**（定案 8）。`services/agent/**` 全树禁 import
   `kb.core.config`（`tests/test_agent_layering.py` 的 `_BANNED_PREFIXES`，含 TYPE_CHECKING
   与相对 import），本模块不例外。翻译「配置 → 标量闸值」住在调用点
   （`api/chat.py`，`rules/http-entry.md` 那句「端点只做翻译」），取向与
   `processes/worker.py:build_handlers` / `build_embed_handler` 一字不差。
   本模块因此**不给这些闸值默认值**（枚数不在这里写死，现量看下面的签名）：给了就是在这里抄第二份
   出厂默认，Settings 改默认后静默不跟。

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
   **两格都有默认值，因此「收了参数却不转发」在 lint 与类型上全绿**（唯一的机器落点是
   `tests/test_agent_assembly.py::test_the_two_input_slots_are_forwarded_and_are_not_observability_seams`
   与 `tests/test_api_agent.py` 那两发行级锚；本模块首跑就漏转发过一枚，读数在那两份的 docstring）。

5. **假网关只能经绝对模块路径接进来**（定案 10/11）。`agent/tools/__init__.py` 刻意零
   re-export，所以这一行的 import 语句本身就是「谁接了演示数据」的唯一答案，可 grep、可数。
   业务真网关（报销系统、订单系统）今天**没有通路**——`MockExpenseGateway` 是有意为之的
   `simulated=True` 演示件，不是「等接完再换」的占位；换成真网关是一次**替换**，
   要连 `tools/mock.py` 里那句 `simulated` 的口径一起判。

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
from kb.services.agent.tool import ToolRegistry
from kb.services.agent.tools.expense import ExpenseTool
from kb.services.agent.tools.kb_search import KbSearchTool
from kb.services.agent.tools.mock import MockExpenseGateway, MockOrderGateway
from kb.services.agent.tools.order import OrderTool

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from kb.domain.model_profile import ModelProfile
    from kb.llm.breaker import CircuitBreaker
    from kb.llm.chat import ChatClient
    from kb.llm.embeddings import BatchReport, Embedder
    from kb.llm.policy import RetryPolicy, TimeoutPolicy
    from kb.llm.toolcall import ToolDecisionClient
    from kb.services.agent.nodes import CallReport
    from kb.services.agent.outcome import ToolTrace
    from kb.services.generation.outcome import AnswerOutcome
    from kb.services.qanswer.records import PriorTurn
    from kb.services.retrieval.citations import Dropped
    from kb.services.retrieval.config import RetrievalConfig
    from kb.services.retrieval.principals import PrincipalView
    from kb.services.retrieval.rerank import Reranker

__all__ = ["build_agent_nodes"]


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
    breaker: CircuitBreaker | None = None,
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

    `retry` 一条给两链（`nodes.py` 字段表明写「两条链共用」），并**同样**给检索工具：
    一次问答里工具内的 RPC 与图内的 RPC 面对的是同一个上游，分两张表会漂。

    `tool_retry` 是格 2 新加的第二枚，与上面那句**不冲突**，因为它管的不是同一跳：`retry` 管的是
    图**自己**发出去的那些模型调用、以及 `kb_search` 内部那次检索 RPC；`tool_retry` 管的是
    「一次工具调用失败后，要不要把整个工具再跑一遍」那一层外环（`llm/tool_attempt.py`）。
    两枚在调用点是**不同的调用式**（读侧 `read_retry_policy_from_settings` 对写侧
    `retry_policy_from_settings`），理由逐字写在那两份里；把它们合成一枚会让工具那一跳一次都不重试。
    嵌套由此变成「外环 3 次 x 内环 1 次」而不是 3x3——内层是读侧，本就 1 次。
    """
    registry = ToolRegistry(
        [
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
                gateway=MockExpenseGateway(),
                max_chars=tool_result_max_chars,
                clock=utc_now,
            ),
            OrderTool(
                gateway=MockOrderGateway(),
                max_chars=tool_result_max_chars,
                clock=utc_now,
            ),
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
        on_call=on_call,
        on_answer=on_answer,
        on_trace=on_trace,
        # 上面三枚是观测缝，这一枚不是（口径 4 末段）：它接的是对外正文通道，
        # 只有 `complete()` 消费它，决策那一跳不外吐。
        on_delta=on_delta,
    )
