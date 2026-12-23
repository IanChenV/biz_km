r"""Agent 图的生产装配点：`services/agent/assembly.py:build_agent_nodes`。

**证明范围**：替身级。这一批断的是**装配形状**——产出的那张图里每一格是谁、从哪来——
不是图跑起来的行为（那在 `tests/test_agent_graph.py` 与 `tests/test_mainline_lite.py`），
也不是真上游（那在 `tests/test_agent_flow_server.py`，此刻尚未落成）。

立项理由只有一句：装配点是本仓**唯一一处**「假时钟可以合法溜进生产」的位置。
测试里 `clock=hand`（手拨）、`sleeper=lambda: None` 是对的，因为那一层不读墙上时钟是它的口径；
一旦生产通路复用了一个忘了替换的替身，症状分两支且**都不红**——手拨时钟让
`budget_seconds` 那道墙钟闸恒不推进（一次问答可以无限跑下去），恒 0.5 的 `rng` 让全抖动退避
变成固定退避（并发失败会同步重试，正是要避开的那一格）。所以第 2 格按**身份**判
（`is time.monotonic`），不按行为判：行为在替身级两种都绿。

下面每一条的立项理由都是「写歪了不报错」那一族。**编号数与用例数不相等是刻意的**：
第 3 格带两发（登记次序与假数据入口分两支），数理由会漏掉那一发。

1. **每一格都有主**，且派生格是从**唯一真值**算出来的而不是抄第二遍字面量：`max_steps` 由
   `soft_max_steps(max_tool_calls)`、`token_budget` 取档位、两条链取 `model_chain(profile)`。
   把 14 抄进装配点的形状是「配额改了、步数闸没改」，那是 R10 那条「软闸先说话」的前提被拆。
2. **三个注入件是真实现**（`time.monotonic` / `time.sleep` / `random.random`），且**业务工具的
   时钟是另一枚**（`utc_now`，naive UTC 的 `datetime`）——两枚时钟不是一件事：图算的是流逝秒数，
   工具算的是「`current` 这个月是哪个月」。把它们并成一枚是本轮最容易被「顺手统一」的错。
3. **注册表带满三枚工具且按声明序**；假数据只能经**绝对模块路径**接进来（定案 10/11），
   装配点自己不得构造 `ToolSpec`——那等于绕过 `clamp` 与 `period` 两处共用口径新造一个工具。
4. **四枚闸值没有默认值**。给它们出厂默认就等于在装配点抄第二份 `settings.agent_*`，
   而 Settings 改默认后这里静默不跟（同 `processes/worker.py:build_handlers` 那条取向）。
   连带钉这个模块不 import `kb.core.config`：`services/agent/**` 的角色闸禁它（定案 8），
   装配点收到的必须是**已翻译好的标量**。
5. **`ActorContext` 在装配点内部构造**，且 `session` 一路传到 `nodes.actor.session`。
   不给 `actor` 开参数是承重的：签名里没有 Session 的入口，「把请求那枚已 close 的 Session
   递给答案线程」就只能靠显式构造一个 ActorContext 才能写成，而那一行在 review 里看得见。
6. **模型链跟着档位走**，含退路那一格。写死 `(profile.llm_model,)` 会让「降级」在 agent 通路上
   静默失效——固定管线有降级、agent 没有，而这个差别在响应里看不出来。
7. **观测五格原样转发**：`on_call` / `on_answer` / `on_trace` 进节点，`on_drop` / `on_embed`
   进检索工具。后两枚是最容易漏的一族——agent 路径的检索发生在工具**内部**，固定管线那两份账
   在 agent 支上根本不存在，漏接就是「一次问答一条引用丢弃账都没有」。同一格还顺带钉了熔断器：
   它在两处都是**入参转发**，装配点一律不构造。
8. **尾组里那两格不是观测缝**（2026-12-21 任务 2 起在场）：`history` 是生成输入，`on_delta` 是
   对外正文通道。它们与第 7 格的坏法不同档——那五枚丢掉少一行账，这两枚丢掉少的是答案本身
   （记不住上一句 / 一个字都不外吐）。而且两处都**有默认值**，所以「收了参数却不转发」在
   `lint` 与 `mypy` 上全绿，只有引用同一性的断言看得见。
9. **`fault` 那一格只服务量具**（2026-12-23 任务 4 起在场，锚
   `test_the_fault_seam_reaches_the_registry_and_none_keeps_it_plain`）：它是**带默认的可选输入**
   而不是闸值，故不进第 4 格那份点名名单。它与首段那条「假时钟可以合法溜进生产」的风险同源而
   **不同档**——时钟替身漏换会静默改变图的语义（墙钟闸不推进、退避退化），而 `fault` 漏传只是
   「这一通压根没注故障」，交回的仍是生产那张图的读数。挡它的是**默认值 + 生产零调用点**
   （`api/chat.py` 与 `processes/worker.py` 都不传，判据在装配点 docstring），且它不开
   Settings 开关——定案 11 那句「把显式 import 稀释成一行 `.env` 值」在这里同样成立。

另有一条只由现量撑着的形状：`ToolRegistry.resolve` 回的是 `ResolvedTool`（只带 `spec` 与绑定
的 `run`），**不是工具实例**——所以本文件读工具内部的注入件必须走 `run.__self__`（见 `_tool_of`）。
按 `resolve(...)` 直接取属性会红成 `AttributeError`，那是量具的坑不是装配的坑。
"""

from __future__ import annotations

import ast
import inspect
import random
import time
from collections.abc import Callable
from dataclasses import MISSING, fields
from pathlib import Path
from typing import Any

import pytest

from kb.db.models.common import utc_now
from kb.domain.model_profile import ModelProfile
from kb.llm.policy import RetryPolicy, TimeoutPolicy, ToolTimeoutError
from kb.services.agent.assembly import build_agent_nodes
from kb.services.agent.graph import soft_max_steps
from kb.services.agent.nodes import AgentNodes
from kb.services.agent.tool import ToolArgumentError, ToolExecutionError
from kb.services.agent.tools.expense import ExpenseTool
from kb.services.agent.tools.kb_search import KbSearchTool
from kb.services.agent.tools.mock import (
    FaultExpenseGateway,
    FaultTool,
    MockOrderGateway,
    ToolFault,
)
from kb.services.agent.tools.order import OrderTool
from kb.services.qanswer.records import PriorTurn
from kb.services.retrieval.config import RetrievalConfig
from kb.services.retrieval.principals import PrincipalView
from stubs import StubEmbedder, embedding_spec, identity_reranker

_ASSEMBLY_PATH = Path("src/kb/services/agent/assembly.py")

#: 哨件对象：本文件不发任何请求、不跑图，只断「谁被放进了哪一格」。
_SESSION: Any = object()
_CHAT: Any = object()
_DECISION: Any = object()
_BREAKER: Any = object()


def _sink() -> Callable[[Any], None]:
    """一枚「只用来被原样转发」的回调。每次调用返回**不同**对象，因此 `is` 判得动。

    不用 lambda：五枚 `lambda: None` 若被写成同一个常量折叠（或有人日后改成共用一个）就失去了
    「转发的是不是那一枚」的区分力。
    """

    def record(_payload: Any) -> None:
        return None

    return record


#: 装配点该算出的上下文余量。档位上**没有这一枚字段**——`chat_token_budget` 是派生性质
#: （`max_context_tokens - max_output_tokens`），所以这里给的是两枚真字段，差恰好是它。
#: 写成 `"chat_token_budget": 4321` 会在构造期就 `TypeError`，那一次红顺带证了本格的承重：
#: 装配点取的是派生格，不是自己另存一份余量。
_TOKEN_BUDGET = 4321


def _profile(**overrides: object) -> ModelProfile:
    base: dict[str, object] = {
        "profile_id": "asm",
        "display_name": "装配用档位",
        "llm_model": "qwen3.8-flash",
        "rerank_model": "qwen3.7-text-rerank",
        "max_context_tokens": 5_000,
        "max_output_tokens": 5_000 - _TOKEN_BUDGET,
    }
    base.update(overrides)
    return ModelProfile(**base)  # type: ignore[arg-type]


def _view(user_id: int = 7) -> PrincipalView:
    return PrincipalView(user_id=user_id, refs=("user:7",), dept_ids=(), label_ids=())


def _tool_of(nodes: AgentNodes, name: str) -> Any:
    """取出注册表背后那枚**真工具对象**。

    `ToolRegistry` 不持有工具实例：`ResolvedTool.__slots__` 只有 `spec` 与 `run`，而那个 `run`
    是绑定方法（`ToolRegistry.__init__` 里写的是 `tool.run`）。所以实例唯一的通路是绑定方法的
    `__self__`。这条取法不是测试的将就——公开面上读不到工具身份正是注册表的形状（节点只该
    拿到「名字认过之后的执行入口」），本文件要断的却是「装进去的是哪一枚」，只能走这一侧。
    """
    resolved = nodes.registry.resolve(name)
    assert resolved is not None, f"{name} 没被注册"
    return resolved._run.__self__


def _timeout() -> TimeoutPolicy:
    return TimeoutPolicy(
        connect_seconds=2.0,
        first_token_seconds=8.0,
        inter_chunk_seconds=6.0,
        total_budget_seconds=60.0,
    )


def assemble(**overrides: object) -> AgentNodes:
    """按生产装配点的最小合法入参造一张图；`overrides` 用来造对照（换档位、换身份）。

    闸值给的是**与出厂默认无关的野值**（11 / 3333 / 4444 / 55.5 / 12.5）：这样「装配点自己抄了一份
    Settings 默认」与「装配点如实转发入参」在这份文件里必然给出不同读数，后者才是绿的。
    签名那格另判「有没有默认值」，两条判据不重叠。

    `retry` 与 `tool_retry` 在这里是**两个不同的野值**（1 对 3 次，退避曲线也不同）。它们相等的话
    本格就退化成「传了两次同一个对象」，而格 2 接线的整个主张是「两枚不同源的策略喂两个不同的环」：
    值相同则「装配点把 `retry` 顺手也当 `tool_retry` 传」这条坏写法全绿（`nodes.py` 的字段表
    与 `api/chat.py` 的 AST 锚都看不出——前者只看转发了没有，后者住在另一个文件里）。
    `tool_timeout_seconds`（12.5）必须小于 `budget_seconds`（55.5），否则 `AgentNodes.__post_init__`
    那道跨字段闸会先炸，本文件的红会落在装配而不是转发。
    """
    kwargs: dict[str, object] = {
        "session": _SESSION,
        "tenant_id": 3,
        "actor_user_id": 7,
        "principal_view": _view(),
        "request_id": "req-asm-1",
        "index": object(),
        "embedder": StubEmbedder(spec=embedding_spec(batch_size=1), log=[]),
        "reranker": identity_reranker(),
        "config": RetrievalConfig(),
        "profile": _profile(),
        "chat": _CHAT,
        "decision_client": _DECISION,
        "retry": RetryPolicy(max_attempts=1),
        "tool_retry": RetryPolicy(max_attempts=5, backoff_base_ms=7, backoff_cap_ms=9),
        "timeout": _timeout(),
        "max_tool_calls": 11,
        "tool_result_max_chars": 3333,
        "facts_max_chars": 4444,
        "budget_seconds": 55.5,
        "tool_timeout_seconds": 12.5,
    }
    kwargs.update(overrides)
    return build_agent_nodes(**kwargs)  # type: ignore[arg-type]


def test_every_field_of_the_graph_has_an_owner() -> None:
    """每一格非 `None`，且三枚派生格来自唯一真值而不是第二处字面量。

    `AgentNodes` 的必填格在 `__post_init__` 里就判过了，所以「非 None」那一半不是装饰：
    它挡的是**装配点给必填格塞了占位默认**那种写法（`timeout=None` 过不了 `__post_init__`，
    但 `max_tool_calls=0` 过得去——而 0 意味着「一次工具都不许调」，一张恒不检索的图）。
    派生那三枚才是本格的承重：抄 14 的坏法在图跑起来时完全正常，只在有人改配额那天变假。
    """
    nodes = assemble()

    # 按「有没有默认值」分档，不按名字点名：格 3 要给观测侧加 `on_delta`，
    # 点名的那张表不会为新格变红，于是「加了一格却没人管它」正是这条锚该挡的形状。
    defaulted = [f for f in fields(nodes) if f.default is not MISSING]
    required = [f.name for f in fields(nodes) if f.default is MISSING]
    for name in required:
        assert getattr(nodes, name) is not None, f"{name} 这一格是空的"
    # 默认态下带默认的那几格**必须还是它自己的默认值**（2026-12-21 任务 2 改口，原判据是「必须
    # 是 None」）：不是默认值意味着装配点自己造了熔断器、回调或一份历史，那是第二份真值
    # （观测由调用点绑，见 `services/qanswer/records.py:build_sink_callbacks`；
    # 历史由入口读，见 `api/chat.py:_run_agent`）。
    #
    # **换判据而不是放宽判据**：`history` 的默认是空元组而不是 None，所以「有默认」这一族从此
    # 混了两件事——「未绑的槽」与「空的输入」。原判据会把前者当合规、把后者当违规，而后者正是
    # 本格的目的（装配点不自造历史）。换成「等于自己的默认值」两族都还咬得住：自造一枚回调、
    # 一枚熔断器、或一份非空历史都当场红。按名字豁免 `history` 是更坏的写法——名字表不会为
    # 下一格变红，那正是上面那句注释立项要挡的东西。
    for entry in defaulted:
        value = getattr(nodes, entry.name)
        assert value is entry.default or value == entry.default, entry.name

    assert nodes.max_tool_calls == 11
    assert nodes.max_steps == soft_max_steps(11)
    assert nodes.facts_max_chars == 4444
    assert nodes.budget_seconds == 55.5
    assert nodes.tool_timeout_seconds == 12.5
    assert nodes.token_budget == 4321
    assert nodes.breaker is None
    # 两枚策略**不是同一个对象也不同值**：这条是「装配点没把 `retry` 顺手当 `tool_retry` 传」
    # 在本文件唯一的落点。只断 `tool_retry.max_attempts == 5` 已经够，`is not` 是顺带的——
    # 它挡的是「同一枚传两格」那种写法在野值相等时（比如有人把两处都改回默认）悄悄躲过数值断言。
    assert nodes.tool_retry is not nodes.retry
    assert nodes.tool_retry == RetryPolicy(max_attempts=5, backoff_base_ms=7, backoff_cap_ms=9)
    # `kb_search` 内部那次检索 RPC 拿的是**读侧**那一枚（`retry`），不是外环那枚：
    # 上面 `assemble()` 的 docstring 说清了分工，这一格是它唯一的机器兑现。
    search = _tool_of(nodes, "kb_search")
    assert search._retry is nodes.retry


def test_the_clocks_and_jitter_are_the_real_implementations() -> None:
    """按**身份**判：`is time.monotonic`，不是「调用一下看它变不变」。

    行为判据在这一族上会给出假绿——`lambda: 0.5` 的 `rng` 照样能让退避跑通，`clock` 手拨一次
    照样能让 `evaluate` 算出差值；只有身份能区分「真的读墙上时钟」与「一个恰好能跑的替身」。

    第二枚时钟（工具侧）也必须单独判：`ExpenseTool._clock` 收的是 `Callable[[], datetime]`，
    与 `AgentNodes.clock: Callable[[], float]` 是两个类型，并成任一枚都编译不过——但**先编译不过
    不等于这条不必钉**：有人会用 `lambda: utc_now()` 包住塞进节点那一格，那在 `float` 减法处才炸，
    而炸点是运行期的一次 `judge`。
    """
    nodes = assemble()

    assert nodes.clock is time.monotonic
    assert nodes.sleeper is time.sleep
    assert nodes.rng is random.random

    assert _tool_of(nodes, "expense_report")._clock is utc_now
    assert _tool_of(nodes, "order_lookup")._clock is utc_now


def test_the_registry_carries_all_three_tools_in_declaration_order() -> None:
    """三枚工具齐备且次序固定。

    漏掉 `order_lookup` 是本格第一版真踩到的：`tests/test_mainline_lite.py` 那张表里只有两枚
    （检索与报销），照着它抄就会交出一张**少一枚工具**的生产图，而它跑起来完全正常——
    问订单的人只是答不上来。次序则进 prompt 的 `tools` 数组与 `audit_log` 之外没有别的地方，
    但 `ToolRegistry.names` 是「按声明序」这一条的账面形状，钉住它比钉住一个看不见的稳定序便宜。
    """
    nodes = assemble()

    assert nodes.registry.names == ("kb_search", "expense_report", "order_lookup")
    assert isinstance(_tool_of(nodes, "kb_search"), KbSearchTool)
    assert isinstance(_tool_of(nodes, "expense_report"), ExpenseTool)
    assert isinstance(_tool_of(nodes, "order_lookup"), OrderTool)


def test_the_fault_seam_reaches_the_registry_and_none_keeps_it_plain() -> None:
    """`fault` 必须真的改变**注册表里那一枚**的行为，而 `None` 与不传逐字同形。

    判据取「经 `registry.resolve(...).call(...)` 跑一次生产派发」而不是「参数被转发了」：
    后者在「收下 `fault` 却丢掉」那种写法上是绿的——默认值会把漏转发伪装成「本轮没注入」
    （模块头口径 4 末段那一族，MCP 那两枚的教训原文在 `docs/progress/p8-round3.md`）。
    走 `call()` 而不是直接调工具还有第二层意思：那才是图真正经过的路径，
    `spec.select` 排在 `run` 前面那一格也顺带被跑到。

    三档各落一格，且**不许互相顶替**（§7）：unavailable 经 `call_upstream` 折成 502 一族、
    timeout 发 `ToolTimeoutError`、arguments_refused 由真 `ToolSpec.select` 拒。
    `registry.names` 在三档下都不变——故障档换的是行为不是拓扑（§4「不动拓扑」在装配点的投影）。
    """
    plain = assemble()
    assert type(_tool_of(plain, "expense_report")) is ExpenseTool, "默认档就把网关换掉了"
    assert type(_tool_of(plain, "order_lookup")) is OrderTool

    unreachable = assemble(fault=ToolFault("expense_report", "unavailable"))
    assert unreachable.registry.names == plain.registry.names
    # 网关缝换的是**网关**而不是工具：工具仍是生产那一枚，否则量的就不是那条通路了。
    expense = _tool_of(unreachable, "expense_report")
    assert isinstance(expense, ExpenseTool)
    assert isinstance(expense._gateway, FaultExpenseGateway)
    assert isinstance(_tool_of(unreachable, "order_lookup")._gateway, MockOrderGateway), (
        "注一枚就两枚网关都挂了：那一行四指标表会同时缺两个证据源"
    )
    with pytest.raises(ToolExecutionError):
        unreachable.registry.resolve("expense_report").call(
            {"period": "2026-12"}, unreachable.actor
        )

    timed_out = assemble(fault=ToolFault("expense_report", "timeout", timeout_seconds=0.5))
    assert isinstance(_tool_of(timed_out, "expense_report"), FaultTool)
    with pytest.raises(ToolTimeoutError):
        timed_out.registry.resolve("expense_report").call({"period": "2026-12"}, timed_out.actor)

    refused = assemble(fault=ToolFault("expense_report", "arguments_refused"))
    assert isinstance(_tool_of(refused, "expense_report"), FaultTool)
    with pytest.raises(ToolArgumentError):
        refused.registry.resolve("expense_report").call({"period": "2026-12"}, refused.actor)

    # 注错名字当场抛而不是静默跑完 20 题：那一格是「注了等于没注」唯一的入口形状。
    with pytest.raises(ValueError, match="压根不会发生"):
        assemble(fault=ToolFault("no_such_tool", "timeout"))


def test_the_fake_gateways_reach_the_assembly_by_absolute_module_path() -> None:
    """假数据入口必须**可 grep**：绝对模块路径，且装配点不自造 `ToolSpec`。

    定案 10/11 说 `agent/tools/__init__.py` 刻意零 re-export，为的就是「谁接了假数据」是
    一次 import 而不是一个名字。相对 import（`.tools.mock`）在语法上等价，但它是本条唯一
    能被悄悄满足的写法——`kb.services.agent.tools.mock` 这个串在 grep 里一眼可数，
    `from .tools.mock import` 得先知道本文件在哪个包里。两枚哨件都判。

    禁 `ToolSpec` 是另一支：在装配点手搓一张规格会跳过 `clamp.require_model_text_budget`
    与 `period` 的解析口径，产出一个「有名字、能注册、但截断与月份语义都不对」的第四枚工具，
    而注册表照样全绿。
    """
    tree = ast.parse(_ASSEMBLY_PATH.read_text(encoding="utf-8"))

    def _modules_of(node: ast.stmt) -> tuple[str, ...]:
        """一条 import 语句牵出的模块名：`import a.b` 给 `a.b`，`from x import y` 只给 `x`。"""
        if isinstance(node, ast.ImportFrom):
            return (node.module or "",)
        return tuple(alias.name for alias in node.names)

    imported = {
        module
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for module in _modules_of(node)
    }
    assert "kb.services.agent.tools.mock" in imported, imported
    # 定案 10/11：`agent/tools/__init__.py` 零 re-export，所以从包名取值就是那条刻意的 grep 面失效
    assert not any(m.endswith(".tools") for m in imported), "不得从 tools 包的 re-export 取名字"

    constructed = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "ToolSpec" not in constructed
    assert "ResolvedTool" not in constructed


def test_the_gate_knobs_have_no_defaults_and_the_module_reads_no_settings() -> None:
    """下表点名的每一枚闸值都**无默认值**，且本模块不 import `kb.core.config`。

    名单是**点名**而不是「签名里除这几枚之外的全部」——新增一格闸值时把它补进名单是一次显式动作，
    漏补的后果不是静默放行而是**那一格从来没被这条锚判过**（与 `rules/http-entry.md` 那条
    「按名字集合说话」的锚同族取舍：计数式闸在加格子时红得吵人，点名式在漏补时不响）。
    格 2 起名单里有 `tool_timeout_seconds`：它是唯一一枚「不带默认就没人能省」的超时上界，
    而给它一个 30.0 的默认等于让装配点替 `Settings` 做决定——正是下面那段要挡的形状。

    给 `max_tool_calls: int = 3` 这样的默认，装配点在语法上仍「从入参读」，在实际链路上却是
    「调用点忘了传就走 3」——而 3 是 `Settings` 的出厂值，不是这里的裁定。改 Settings 默认后
    这里静默不跟，且没有任何一处会红。所以判据落在**签名**上（`inspect.Parameter.empty`）
    而不是落在某个读数上：读数只能证此刻相等，签名列了默认就证了「漏传是合法的」。

    不 import `kb.core.config` 是另一半，且它不由本文件独创——`tests/test_agent_layering.py`
    的 `_BANNED_PREFIXES` 覆盖 `services/agent/**` 全树（含 TYPE_CHECKING 与相对 import）。
    这里重复一次是因为那一族的红话指向「分层」，而本格的内容是「闸值从哪来」：
    装配函数正是最容易被认为「它总该能读配置」的那一格。
    """
    params = inspect.signature(build_agent_nodes).parameters

    for name in (
        "max_tool_calls",
        "tool_result_max_chars",
        "facts_max_chars",
        "budget_seconds",
        "tool_timeout_seconds",
        "tool_retry",
    ):
        assert params[name].default is inspect.Parameter.empty, f"{name} 带了默认值"
        assert params[name].kind is inspect.Parameter.KEYWORD_ONLY

    assert not any(p.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD for p in params.values())

    tree = ast.parse(_ASSEMBLY_PATH.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("kb.core.config"), node.module
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("kb.core.config"), alias.name


def test_the_actor_is_built_inside_and_keeps_the_request_session_attached() -> None:
    """身份四要素 + Session 在装配点内部拼成 `ActorContext`，且**没有 `actor` 参数**。

    这枚决定挡的是 `rules/http-entry.md` 那条「`actor.session` 绝不递给线程」：只要签名里有
    一个 `actor: ActorContext` 的位置，调用点就能把请求 Session 已 close 的那张递进来，
    而它在类型上完全合法。改成收 Session 本身，「线程复用请求的 unit of work」就退化成
    一次显式重新构造——那一行在 review 里看得见。

    同时 `ActorContext` 的等值闸（`principal_view.user_id == actor_user_id`）只有真构造才跑，
    装配点自造身份等于把那条防线挪到调用方各自记得去做。
    """
    nodes = assemble()
    actor = nodes.actor

    assert "actor" not in inspect.signature(build_agent_nodes).parameters
    assert actor.session is _SESSION
    assert actor.tenant_id == 3
    assert actor.actor_user_id == 7
    assert actor.request_id == "req-asm-1"
    assert actor.principal_view is not None and actor.principal_view.user_id == 7


def test_the_model_chain_tracks_the_profile_including_the_fallback() -> None:
    """两条链跟着档位；有退路就是两枚，没退路就一枚。

    负对照（无退路档）**不可省**：只断「两枚」的实现是 `CallChain((profile.llm_model,
    profile.fallback_llm_model))`——它在退路为空时会被 `CallChain.__post_init__` 的「空模型名」
    挡成一条 `ValueError`，也就是一个没配降级档的部署直接起不了图，而那件事在配了退路的
    开发机上永远看不见。
    """
    plain = assemble()
    assert plain.decision_chain.models == ("qwen3.8-flash",)
    assert plain.generation_chain.models == plain.decision_chain.models

    backed = assemble(
        profile=_profile(fallback_llm_model="qwen3.7-plus"),
    )
    assert backed.decision_chain.models == ("qwen3.8-flash", "qwen3.7-plus")
    assert backed.generation_chain.models == backed.decision_chain.models


def test_the_observability_seams_are_forwarded_to_where_the_work_happens() -> None:
    """三格进节点、两格进检索工具——分两处接，因为工作发生在两处；熔断器两处共用同一枚。

    `on_drop` / `on_embed` 的归属是本轮最容易被读成「多余参数」的一格：`AgentNodes` 上
    **没有**这两格（`nodes.py` 的字段表明写「引用丢弃与查询向量不在这里接：agent 路径的检索
    发生在 `kb_search` 工具内部，那两个缝已住在工具构造参数上」）。所以装配点少传一次，
    红 nowhere——一次问答的 `citation_drop` 账就是零行，而 `rules/evaluation.md` 那条
    「工具自己那几次检索丢掉的引用在固定管线的账上不存在」正是为这一刻写的。

    读私有格是为了让这条有牙齿；公开的替代判据（真跑一次看有没有账）属真栈那一档。
    """
    on_call, on_answer, on_trace, on_drop, on_embed = (_sink() for _ in range(5))
    nodes = assemble(
        on_call=on_call,
        on_answer=on_answer,
        on_trace=on_trace,
        on_drop=on_drop,
        on_embed=on_embed,
        breaker=_BREAKER,
    )

    assert nodes.on_call is on_call
    assert nodes.on_answer is on_answer
    assert nodes.on_trace is on_trace
    assert nodes.breaker is _BREAKER

    tool = _tool_of(nodes, "kb_search")
    assert tool._on_drop is on_drop
    assert tool._on_embed is on_embed
    # 熔断器同样两处、同一枚：节点与检索工具各持一份引用。装配点若「顺手」自造一枚，
    # 这两格会指向两个不同的对象——每请求一枚熔断器永远跳不了闸（口径 3）。
    assert tool._breaker is _BREAKER


def test_the_two_input_slots_are_forwarded_and_are_not_observability_seams() -> None:
    """`history` 与 `on_delta` 各转发一次，且**不许**被当成第六、第七格观测缝。

    这一格是上一格的对照而不是补充：上面五枚丢掉只影响可观测性（少一行账），而这两枚丢掉
    影响的是**用户看到的东西**——少传 `history` 就是「界面永远记不住上一句」，少传 `on_delta`
    就是「agent 档一个字都不外吐」。两处漏传都是**完全合法的 Python**：`AgentNodes` 上这两格
    都有默认值，所以装配点收了参数却不转发，`make lint` 与 `make type` 在补上转发之前都不会
    红（本仓 2026-12-21 首跑就是这个形状：`history=` 转发了而 `on_delta=` 漏了，全库只有
    行为档那一发红，装配档直到本格才钉住）。判据因此落在**引用同一性**上：
    同一枚对象，不是「长得一样」。
    """
    history = (PriorTurn(question="上一问", answer="上一答"),)
    on_delta = _sink()
    nodes = assemble(history=history, on_delta=on_delta)

    assert nodes.history is history
    assert nodes.on_delta is on_delta
    # 转发不等于串门：这两枚只进节点，一律不许经 `kb_search` 的构造参数（工具不生成正文，
    # 也不读会话历史）。上一格里那两枚观测缝的归属恰好相反，并排写才有对照力。
    tool = _tool_of(nodes, "kb_search")
    assert not hasattr(tool, "_on_delta")
    assert not hasattr(tool, "_history")
