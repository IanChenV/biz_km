"""演示数据，非事实来源。

两个业务网关（`expense.py` / `order.py`）的**第一版实现**。它们之所以住在这里而不是
`tests/stubs.py`：用户 2026-12-10 的话是「差旅系统到时候 mock 数据即可」，这把 mock 从测试替身
升格成第一版的事实数据源，而 P6 的装配点要 import 它（src 不得 import tests）。三条边界（定案 10）：

- **不住 `src/kb/tools/`**：那个包的口径是「开发期脚本，不参与运行时链路」。
- **不从 `agent/tools/__init__.py` re-export**：装配点必须写全模块路径，让「谁接了假数据」在
  grep 里一眼可数。这是 R11（演示数据在真环境被当真答案）唯一的技术防线。
- **`simulated=True` 写死在这里**（定案 11）：它是「生产还在用假数据」的运行时读数——每条涉假数据
  的答案在账目上是 degraded。换真网关是**换掉整个类**，不是把这一行的 `True` 改成 `False`：后者会
  造出一个「真数据 + 假标记」或「假数据 + 没标记」的可漂移开关，而它没有任何用例能发现漂移。

**身份靠数据集挡住，不靠注释挡住**（定案 13 的两道破口）。数据集里有三个 seeded 坐标
`(tenant_id, actor_user_id)`：

- `(1, 7)` 与 `(1, 8)` —— 两个用户，报销类别集与订单号集**互不相交**。「收到 actor 却按 period
  全量返回」在这个形状上的表现是用户 8 读到自己从没打过的一笔钱（破口 A）。
- `(1, 7)` 与 `(2, 7)` —— 同一个 `user_id` 分属两个租户，且同一类别的结论**相反**（租户 1 的差旅
  超标、租户 2 的没超）。`tenant_id` 被无视在这里零报错，接真系统后就是跨租户越权的模板。
- `(1, 8)` 的订单号 `SO-2026-12-0008` —— 一条「有订单号但不属于自己」的记录。对非本人的 id 本模块
  返回**未命中**而不是报错：报错就是「这个号存在，只是不是你的」的探测 oracle，模型一轮能枚举一批
  （破口 B / R12）。这条判据是网关的**契约条款**（写在 `order.py:OrderGateway` 的 docstring 里），
  不是 mock 的额外好心。

**月份是键的一部分**，这一点是刻意的取舍而不是疏漏。另一种写法（忽略 `period`、任何月份都返回同一
份台账）看起来更「省事」，代价有两条具体的：① ⑥ 的主链路把月份钉死（`MOCK_SEEDED_MONTH`），若
演示数据不分区月份，一个把月份写错的剧本照样跑出正确结论，那条用例就失去判别力；② 「这个月没有
报销记录」是 `expense.py:build_facts` 的一条真分支，需要一个真形状喂它，否则它在演示里是死代码。

**`_ORDER_BOOK` 的键形状与台账刻意不同形**：报销台账一次只查一个月，所以月份挂在键上；订单要能
**按号反查**，而按号查时谁都不知道月份，所以月份挂在行上。把两边统一成「键里带月份」会让历史单
永远查不到，且查不到与「不是你的单」同形——那正是破口 B 最难归因的伪装。

**数据集不可变**：三张表都是 `MappingProxyType`，值对象是 `frozen` dataclass。理由是这条路径现在
可被生产装配点 import——一张可写的模块级 `dict` 等于「谁都能改掉别人的报销结论」，而 `tests`
里那条数据集形状守卫（用例 13）会跟着一起被改掉，红的位置就不在成因上了。

**有损项，接真系统时要重读**（不是 bug，是这份数据没有依据的部分）：限额是**全公司一张表**，
真实标准通常按职级、城市、出行舱位分档；订单只有 `subject / status / amount_cents` 三个业务字段，
形状完全是为了验「多业务工具注册表」而造的（计划「本轮不做 / 未证」）。⑥ 的差旅政策文档正文从
`MOCK_LIMITS_CENTS` 渲染（R14 / 用例 10），所以这两处会一起变——这是同源的收益，也是同源的局限。

**故障注入档**（`resume/project-roadmap.md` 任务 4 §6 第 3 步）：文件末尾那一档——两枚故障网关、
一枚工具层包装、一个装配工厂——把「工具失败」从 docstring 里的一个词变成能量出来的形状。
四条口径都是被这一档自己的假读数逼出来的：

- **构造期注入，不在循环里随机**：`ToolFault` 是一枚值对象，探针在装配前就决定「哪一枚工具、
  哪一种坏法、挂多久」。不可复现的随机失败在替身级等于没测——同一棵树两通会量出两张表，
  而「验方差」那一通就再也不能用来区分「上游抖」与「判据抖」。
- **三种坏法各有归属，不许折成一枚 `fail`**（全局规矩 10 落在这里）：`unavailable` 走
  `tools/upstream.py:call_upstream` 的翻译、`timeout` 走 `llm/tool_attempt.py` 的时钟、
  `arguments_refused` 走工具自己的参数闸。三族在账上分别是 `tool_unavailable`、
  `tool_timed_out`、`tool_arguments_rejected`，**处置人三个不同**（查那个服务 / 调超时上界 /
  改提示与参数 schema），这正是不能折成一格的理由。
- **每档注在自己的那一层**：网关层只坏得出 `unavailable`；另两档注在**工具层**（`FaultTool`）。
  两条都是实测逼出来的，不是审美——① `call_upstream` 第 2 条明写网关内部的 `ToolArgumentError`
  也折成 502 一族，拿网关注「参数被拒」会在账上顶替成 `tool_unavailable`；② 本仓超时是
  **协作式**的（到点不发信号、不抢线程，只在下一次尝试入口查钟），而 `classify` 只认供应商异常
  类型，真挂起经 `call_upstream` 折成 `ToolExecutionError` 之后分类是 `unknown`、**不可重试**，
  于是压根走不到那一次入口查钟。**结论：现通路上「网关慢」量不出 `tool_timed_out`**，
  所以 `timeout` 档注的是**信号**而不是成因；成因那一格是一条在册缺口（属全局规矩 8 的射程，
  本任务不动），由 `tests/test_agent_mock_faults.py` 把它钉成读数而不是钉成主张。
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, NoReturn

from kb.llm.policy import ToolTimeoutError

from ..tool import Tool, ToolResult, ToolSpec
from .expense import _TOOL_NAME as EXPENSE_TOOL_NAME
from .expense import ExpenseGateway, ExpenseLimits, ExpenseLine, ExpenseSnapshot
from .order import _TOOL_NAME as ORDER_TOOL_NAME
from .order import Order, OrderGateway, OrderQuery, OrderSnapshot
from .period import Period

if TYPE_CHECKING:
    from ..context import ActorContext

__all__ = [
    "MOCK_LIMITS_CENTS",
    "MOCK_SEEDED_ACTOR_ID",
    "MOCK_SEEDED_MONTH",
    "MOCK_SEEDED_TENANT_ID",
    "POISON_KEY",
    "FaultExpenseGateway",
    "FaultOrderGateway",
    "FaultTool",
    "MockExpenseGateway",
    "MockOrderGateway",
    "ToolFault",
    "ToolFaultKind",
    "build_gateways",
]

#: 演示数据的归属坐标（定案 13：网关按 `(tenant_id, actor_user_id)` 双键取数）。
#:
#: 导出是为了 ⑥ 的主链路能**按名字**造出同一个请求者，而不是在测试里抄两个魔法数——抄了就把
#: 「这条链跑的是 seeded 那一份台账」变成一句要靠人对齐才成立的话。落地方式取「表里的键由这两个
#: 常量拼出」而不是「常量 = 表里恰好有的那两个数」：后者是第二份真值源，改表不动常量就会静默
#: 指错行，而它指错的方向是「演示数据换了一个人」这种没人会去查的形状。
MOCK_SEEDED_TENANT_ID = 1
MOCK_SEEDED_ACTOR_ID = 7

#: 演示数据所在的月份。**写死**而不是「本月」：本模块的用例与 ⑥ 的主链路都按它建断言，
#: 跟着墙上时钟走会让同一个演示在每月 1 号换一份数据（R13）。哨件 `current` 的换算由
#: `period.py:parse_period` 负责，量的是那一条链，不是这里。
MOCK_SEEDED_MONTH = Period(2026, 12)

#: 类别 → 月度限额（分）。这是全演示**唯一**一份限额：判定读它，⑥ 的政策文档正文也渲染它。
#: 数字取整数分（定案 9），渲染成「元」只走 `//` 与 `%`。
#:
#: 四个类别是精心挑的，不是随手凑的：`培训` **只有标准、没有消费**（定案 9 补充的第四类形状，
#: 它刻意不产出行——没花钱不需要解释），另外三个与 seeded 那份台账配上「恰等 / +1 / 求和跨限」。
#: 改动这张表要同时过 `tests/test_agent_mock.py` 的数据集形状守卫（用例 13）。
MOCK_LIMITS_CENTS: Mapping[str, int] = MappingProxyType(
    {
        "差旅": 100_000,
        "招待": 50_000,
        "市内交通": 20_000,
        "培训": 30_000,
    }
)

#: 网关与判定共用的那个 `ExpenseLimits` 实例（限额是常量，没必要每次调用重新校验一遍）。
_LIMITS = ExpenseLimits(limits_cents=MOCK_LIMITS_CENTS)

#: 键里月份那一段的写法由 `Period.as_string` 自己出，不另抄一份字面量——抄了就是第二份真值源，
#: 改 `Period` 的渲染不会让这张表跟着改，而它的症状是「演示台账查不到了」（返回空快照，
#: 看起来像「这个月没有报销记录」）。
_SEEDED_MONTH = MOCK_SEEDED_MONTH.as_string()

#: 报销台账，键是 `(租户, 用户, 月份)`。**seeded 那一份是五类形状的载体**，逐行注释：
#: 换掉任何一类，`evaluate_overruns` 的对应分支就变成没人跑过的死代码而所有用例照绿。
_LEDGERS: Mapping[tuple[int, int, str], tuple[ExpenseLine, ...]] = MappingProxyType(
    {
        (MOCK_SEEDED_TENANT_ID, MOCK_SEEDED_ACTOR_ID, _SEEDED_MONTH): (
            # 同类两笔求和后 120000 > 100000：逐条比较会把这判成合规（用例 7）。
            ExpenseLine("差旅", 60_000),
            ExpenseLine("差旅", 60_000),
            # used == limit：钉比较符是 `>` 而不是 `>=`（用例 5 的反方向）。
            ExpenseLine("招待", 50_000),
            # used == limit + 1：整数分说得出口的边界，float 在这失真（用例 5 / 用例 6 同族）。
            ExpenseLine("市内交通", 20_001),
            # 台账有、标准无：必须成为一条「无法判定」的 fact，不许从输出里消失（用例 6）。
            ExpenseLine("通讯费", 8_000),
        ),
        # 另一个用户：类别集与前一位**不相交**，所以「全量返回」在这条上直接红（用例 1）。
        # 培训超出它自己的标准，是第二位用户也有一条真结论的样子。
        (MOCK_SEEDED_TENANT_ID, 8, _SEEDED_MONTH): (
            ExpenseLine("培训", 40_000),
            ExpenseLine("办公费", 6_000),
        ),
        # 同 user_id 的另一位「人」：差旅 30000 在限额内。断的是结论相反，不是内容不同（用例 3）。
        # 租户号取字面量 2：它要的就是「与 seeded 那个租户不同」，不是某个具名坐标。
        (2, MOCK_SEEDED_ACTOR_ID, _SEEDED_MONTH): (ExpenseLine("差旅", 30_000),),
    }
)

#: 订单，键是 `(租户, 用户)`，值是 `(月份, 订单)` 的序列。键形状与台账不同的理由见模块 docstring。
#: `SO-2026-12-0008` 属于第二个用户——它是用例 11 的那条「有号但不属于自己」的记录；
#: `SO-2025-11-0007` 是历史单，用来钉「按号查不看月份」。
_ORDER_BOOK: Mapping[tuple[int, int], tuple[tuple[str, Order], ...]] = MappingProxyType(
    {
        (MOCK_SEEDED_TENANT_ID, MOCK_SEEDED_ACTOR_ID): (
            (
                _SEEDED_MONTH,
                Order("SO-2026-12-0007", "差旅预订：上海—杭州高铁及住宿", "已完成", 128_855),
            ),
            ("2026-12", Order("SO-2026-12-1307", "市内交通：园区打车", "待出行", 20_001)),
            ("2025-11", Order("SO-2025-11-0007", "差旅预订：北京—深圳机票", "已完成", 88_000)),
        ),
        (MOCK_SEEDED_TENANT_ID, 8): (
            (_SEEDED_MONTH, Order("SO-2026-12-0008", "培训报名：数据分析进阶", "已完成", 40_000)),
        ),
        (2, MOCK_SEEDED_ACTOR_ID): (
            (_SEEDED_MONTH, Order("SO-2026-12-2007", "差旅预订：广州—佛山住宿", "已完成", 30_000)),
        ),
    }
)


def _who(actor: ActorContext) -> tuple[int, int]:
    """归属坐标。**只取这两个字段**，别的都不看。

    写成一个小函数是为了让「演示数据按什么建索引」在 grep 里只有一处答案。真网关换成按
    `(tenant_id, user_id)` 查库时，这一行的形状正好是那条查询的主键——它不该跟着月份、部门
    或 `principal_view` 里的别的东西一起变。
    """
    return (actor.tenant_id, actor.actor_user_id)


class MockExpenseGateway:
    """`ExpenseGateway` 的演示实现：查一张常量表，恒 `simulated=True`。

    没有构造参数是有意的：可注入的 seed 路径会让「这份数据是不是演示的」再次变成一个开关
    （定案 11 否掉的那条），而真网关接上后整个类是被替换掉的，不是被配置出来的。
    """

    __slots__ = ()

    @property
    def limits_cents(self) -> Mapping[str, int]:
        """判定用的那张限额表，交给 ⑥ 渲染政策正文（R14）。

        取**只读映射**而不是复制一份：复制会让「政策正文说的限额」与「判定用的限额」在有人改了
        副本之后分叉，而两侧单测各自都绿——那正是 R14 的静默形状。
        """
        return MOCK_LIMITS_CENTS

    def fetch(self, period: Period, actor: ActorContext) -> ExpenseSnapshot:
        """按 `(租户, 用户, 月份)` 取台账；未 seeded 的坐标返回**空**，不是兜底默认值。

        兜底一份「谁的台账都长这样」的数据集会替一个从没用过报销系统的人编出一整份超标结论，
        而它在账目上是满血正常的答案（用例 2 挡的就是这个形状）。
        """
        key = (*_who(actor), period.as_string())
        return ExpenseSnapshot(
            lines=_LEDGERS.get(key, ()),
            limits=_LIMITS,
            simulated=True,
        )


class MockOrderGateway:
    """`OrderGateway` 的演示实现：归属过滤是**它的**职责，不是工具的（定案 13 破口 B）。"""

    __slots__ = ()

    def fetch(self, query: OrderQuery, actor: ActorContext) -> OrderSnapshot:
        """本人范围内的命中，两种目标各走一条谓词。

        非本人的 `order_id` 落进「未命中」而不是报错——报错等于回答「这个号存在，只是不是你的」。
        两条查询都**只在 `_who(actor)` 取到的那一叠里**找，结构上没有别的租户的行进来，所以越权
        不依赖下面的分支写对。
        """
        rows = _ORDER_BOOK.get(_who(actor), ())
        if query.by_order_id:
            wanted = query.order_id
            orders = tuple(order for _month, order in rows if order.order_id == wanted)
        else:
            period = query.period
            assert period is not None  # 构造期不变式：恰好一个目标（同 order.py:OrderQuery.label）
            orders = tuple(order for seeded, order in rows if seeded == period.as_string())
        return OrderSnapshot(orders=orders, simulated=True)


# ==================================================================== 故障注入档
#
# 上面两个类回答「演示数据是什么」，下面这些回答「演示数据怎么坏」。
# 三条口径在模块 docstring 末段（构造期注入 / 三种坏法各有归属 / 每档注在自己的那一层）。


class ToolFaultKind(StrEnum):
    """注入的坏法。**刻意没有 `FAIL`，也没有 `RANDOM`**：前者把三族折成一个数（全局规矩 10），
    后者让替身级的基线不可复现（任务书 §6 第 3 步原话「等于没测」）。

    三枚各有归属，且**处置人不同**——这正是不许折成一格的理由：
    `unavailable` 去找那个服务，`timeout` 去调超时上界，`arguments_refused` 去改提示或参数 schema。
    """

    #: 注在**网关层**：抛一枚不属于本仓异常族的错，由 `tools/upstream.py:call_upstream` 翻译。
    UNAVAILABLE = "unavailable"
    #: 注在**工具层**：发 `llm/policy.ToolTimeoutError`——`tool_attempt` 到点抛的就是这一枚。
    #: 是**信号注入而不是成因注入**，原因见 `_TimeoutSignal` 的 docstring（本仓一条现量缺口）。
    TIMEOUT = "timeout"
    #: 注在**工具层**：让真的 `ToolSpec.select` 去拒一个越界键，话术由生产那条闸出。
    ARGUMENTS_REFUSED = "arguments_refused"


#: 网关层能坏的两枚工具（名从各自模块取，抄字面量就是第二份真值源）。
_EXPENSE_TOOL: Final = EXPENSE_TOOL_NAME
_ORDER_TOOL: Final = ORDER_TOOL_NAME
#: 越界键的形状常量：它必须**不在**任何 schema 里，否则注不出拒执。
POISON_KEY: Final = "fault_injected_unknown_key"


@dataclass(frozen=True, slots=True)
class ToolFault:
    """「坏哪一枚、怎么坏、坏多久」——一枚值对象，探针在装配**之前**就把它定下来。

    收成值对象而不是三个散参数，是为了让「这一通跑的是哪一种现场」成为一份可打印、可抄进台账的
    东西：四指标表旁边必须能写明故障档，否则读数无法复现，也无法判断某一项坏是不是注入造成的。
    """

    #: 坏哪一枚工具。工具层两档按**工具自己的注册名**匹配（`FaultTool` 在构造期对拍），
    #: 所以本字段不住任何名单，也就不会随工具改名而悄悄指错。
    tool: str
    kind: ToolFaultKind
    #: 只给 `UNAVAILABLE` 用：先挂这么久再坏。`None` = 立刻坏。
    #: 这两档在账上是**同一个码**——那条现量缺口由 `tests/test_agent_mock_faults.py` 钉住。
    hold_seconds: float | None = None
    #: 只给 `TIMEOUT` 用：写进那枚超时信号的墙钟上界，让文案与真信号同形。
    timeout_seconds: float | None = None

    def __post_init__(self) -> None:
        try:
            kind = ToolFaultKind(self.kind)
        except ValueError:
            members = ", ".join(sorted(str(member.value) for member in ToolFaultKind))
            raise ValueError(f"故障档只有这三族：{members}（收到 {self.kind!r}）") from None
        if not self.tool:
            raise ValueError("故障档必须点名坏哪一枚工具")
        if self.hold_seconds is not None and kind is not ToolFaultKind.UNAVAILABLE:
            raise ValueError(
                f"只有网关档需要挂多久，{kind.value} 档给了 {self.hold_seconds!r}——"
                "三种坏法各写各的旋钮，别让它俩共用一个没意义的数"
            )
        if self.timeout_seconds is not None and kind is not ToolFaultKind.TIMEOUT:
            raise ValueError(f"只有超时档需要写上限，{kind.value} 档给了 {self.timeout_seconds!r}")
        for label in ("hold_seconds", "timeout_seconds"):
            value = getattr(self, label)
            if value is not None and (isinstance(value, bool) or value <= 0):
                raise ValueError(f"{label} 给出去就必须是正数，收到 {value!r}")
        object.__setattr__(self, "kind", kind)


def _strike(fault: ToolFault, tool: str) -> NoReturn:
    """让下一次取数坏掉（**在网关内部**抛，好把 `call_upstream` 那层守卫真走到）。"""
    if fault.hold_seconds:
        # 真睡：协作式超时抢不动正在取数的那一跳，挂多久就真等多久（模块 docstring 末段第三条）。
        time.sleep(fault.hold_seconds)
    # 抛的是**不属于本仓异常族**的 ConnectionError——那正是 `upstream.py` 立项时要接住的形状
    # （真系统的连接错）。自抛 `ToolExecutionError` 会跳过翻译层，等于量不到那道守卫。
    raise ConnectionError(f"注入故障：{tool} 不可达（{fault.kind.value} 档）")


class FaultExpenseGateway:
    """`ExpenseGateway` 的故障档：**每次取数都坏**，不按概率坏。

    为什么恒坏而不是「按 fault 决定坏不坏」：后者留了一条「注入了但这次没坏」的通路，
    而它的读数与「故障没生效」逐字同形。要无故障基线就直接用 `MockExpenseGateway`
    （`build_gateways(None)` 就是干这件事的）。

    两个决定各挡一种假读数：

    1. **`limits_cents` 原样透传**：限额是常量而不是上游响应。把它也弄挂会让「政策文档正文」
       与「超标判定」同时失去依据，于是「服务挂了」与「标准没配」折成一格（规矩 10）。
    2. **本类从不构造快照**：`simulated=True` 仍只住在真 mock 那一侧，因此结构性地造不出
       「真数据 + 假标记」或「假数据 + 没标记」——定案 11 不被这一档开出一道破口。
    """

    __slots__ = ("_fault", "_inner")

    def __init__(self, fault: ToolFault, inner: MockExpenseGateway | None = None) -> None:
        if fault.tool != _EXPENSE_TOOL:
            raise ValueError(
                f"FaultExpenseGateway 只接 {_EXPENSE_TOOL!r} 的故障，收到 {fault.tool!r}"
            )
        if fault.kind is not ToolFaultKind.UNAVAILABLE:
            raise ValueError(
                f"网关层只坏得出 unavailable，{fault.kind.value} 档住在工具层（见 FaultTool）"
            )
        self._fault = fault
        self._inner = MockExpenseGateway() if inner is None else inner

    @property
    def limits_cents(self) -> Mapping[str, int]:
        return self._inner.limits_cents

    def fetch(self, period: Period, actor: ActorContext) -> ExpenseSnapshot:
        # 取哪个月、谁在取都不参与判定：故障与归属无关。身份若参与，坏法就掺进了 ACL 那一族。
        del period, actor
        _strike(self._fault, _EXPENSE_TOOL)


class FaultOrderGateway:
    """`OrderGateway` 的故障档，与报销那一枚同一套取舍。

    两枚是两个类而不是一个带 `tool` 参数的类：协议签名不同（`fetch(period, actor)` 与
    `fetch(query, actor)`），合成一个就得靠参数个数分派，而那种分派在协议加方法时静默错位。
    """

    __slots__ = ("_fault", "_inner")

    def __init__(self, fault: ToolFault, inner: MockOrderGateway | None = None) -> None:
        if fault.tool != _ORDER_TOOL:
            raise ValueError(f"FaultOrderGateway 只接 {_ORDER_TOOL!r} 的故障，收到 {fault.tool!r}")
        if fault.kind is not ToolFaultKind.UNAVAILABLE:
            raise ValueError(
                f"网关层只坏得出 unavailable，{fault.kind.value} 档住在工具层（见 FaultTool）"
            )
        self._fault = fault
        self._inner = MockOrderGateway() if inner is None else inner

    def fetch(self, query: OrderQuery, actor: ActorContext) -> OrderSnapshot:
        del query, actor
        _strike(self._fault, _ORDER_TOOL)


def build_gateways(
    fault: ToolFault | None = None,
) -> tuple[ExpenseGateway, OrderGateway]:
    """按故障档装配两枚网关，返回 `(报销, 订单)`；`None` = 与生产装配点逐字同形。

    收成**一个**工厂而不是让探针各挑各的：散着装配会长出「报销侧注了故障、订单侧忘了换」
    这种两半不一致的现场，而四指标表上看不出来。无注入通与注入通因此共享同一份数据集，
    两通的差就只剩故障本身。

    只接 `UNAVAILABLE` 档：工具层那两档压根不碰网关，误传到这里会造出一对「看着换过、
    其实没坏」的网关——静默不发作比当场抛难查得多。
    """
    if fault is None:
        return (MockExpenseGateway(), MockOrderGateway())
    if fault.kind is not ToolFaultKind.UNAVAILABLE:
        raise ValueError(
            f"网关装配工厂只处理 unavailable 档，{fault.kind.value} 档要用 FaultTool 注在工具层"
        )
    if fault.tool not in {_EXPENSE_TOOL, _ORDER_TOOL}:
        raise ValueError(
            f"网关故障只能落在这两枚上：{_EXPENSE_TOOL!r} / {_ORDER_TOOL!r}（收到 {fault.tool!r}）"
        )
    expense: ExpenseGateway = (
        FaultExpenseGateway(fault) if fault.tool == _EXPENSE_TOOL else MockExpenseGateway()
    )
    order: OrderGateway = (
        FaultOrderGateway(fault) if fault.tool == _ORDER_TOOL else MockOrderGateway()
    )
    return (expense, order)


class FaultTool:
    """把一枚真工具换成「它自己发出失败信号」的形状——**注入在工具层，不在网关层**。

    两档都住在这一层，各有绕不过去的理由：

    - `ARGUMENTS_REFUSED`：`tools/upstream.py` 第 2 条明写网关内部的 `ToolArgumentError` 折成
      502 一族。拿网关注「参数被拒」，账上落 `tool_unavailable` 而题面写的是拒执——两档互相
      顶替，正是规矩 10 不许的那件事。所以这一档直接让**真的** `ToolSpec.select` 去拒一个越界键，
      话术、键名、`ok=False` 全由生产那条闸出，本类不写一句自己的拒绝文案。
    - `TIMEOUT`：本仓的工具超时是**协作式**的（`llm/tool_attempt.py` 口径 2 与 6），到点不发信号、
      不抢线程，只在**下一次尝试入口**查一次钟；而下一次尝试只在「上一次失败可重试」时才发生，
      而 `classify` 只认供应商异常类型——真挂起经 `call_upstream` 折成 `ToolExecutionError` 之后
      分类是 `unknown`、**不可重试**。于是「网关很慢」在今天的账上恒等于「服务挂了」，
      `tool_timed_out` 只能来自**整轮预算见底**那一格。这一档因此注的是**信号**（`tool_attempt`
      到点抛的那一枚），不是成因；成因那一格是缺口，现量由 `tests/test_agent_mock_faults.py`
      钉住，修不修属全局规矩 8 的射程（新增 `FailureKind`），不在本任务动。

    `spec` 原样透传：**描述不能改**——注册期闸、模型看见的 schema、审计里的工具名都会跟着变，
    那一题量的就不再是「同一枚工具坏了」而是「换了一枚工具」。
    """

    __slots__ = ("_fault", "_inner")

    def __init__(self, inner: Tool, fault: ToolFault) -> None:
        if fault.kind is ToolFaultKind.UNAVAILABLE:
            raise ValueError(
                "unavailable 档住在网关层（build_gateways），注在工具层会绕过 call_upstream 的守卫"
            )
        name = inner.spec.name
        if name != fault.tool:
            raise ValueError(f"故障档点名 {fault.tool!r}，却包在 {name!r} 上——配错不会静默发作")
        if fault.kind is ToolFaultKind.ARGUMENTS_REFUSED and POISON_KEY in inner.spec.parameters:
            # 撞进 schema 就注不出拒执，而返回值与「闸漏了未知键」逐字同形——那是在构造期就能判的事。
            raise ValueError(
                f"{name} 的参数闸里有 {POISON_KEY!r}，这一档在它身上量不到拒执，换个键名再注"
            )
        self._fault = fault
        self._inner = inner

    @property
    def spec(self) -> ToolSpec:
        return self._inner.spec

    def run(self, arguments: dict[str, Any], actor: ActorContext) -> ToolResult:
        del actor  # 签名由 `Tool` 协议钉住；两档都发生在取数之前，身份不参与（参与就换成因了）
        if self._fault.kind is ToolFaultKind.TIMEOUT:
            # 文案与 `tool_attempt._timeout` 同形：只含我们自己配的数，不含任何上游原文。
            limit = self._fault.timeout_seconds
            suffix = f"上限 {limit}s" if limit is not None else "上限未记"
            raise ToolTimeoutError(f"工具 {self._inner.spec.name} 的墙钟已到点（{suffix}，注入档）")
        poisoned = {**arguments, POISON_KEY: "injected"}
        self.spec.select(poisoned)  # 生产那条闸：拒执由它说，不由这里说
        raise AssertionError(
            f"{self._inner.spec.name} 的参数闸没有拒掉越界键 {POISON_KEY!r}——"
            "故障档已量不到它声称的那一档，先修闸再跑探针"
        )
