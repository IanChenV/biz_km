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
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING

from .expense import ExpenseLimits, ExpenseLine, ExpenseSnapshot
from .order import Order, OrderQuery, OrderSnapshot
from .period import Period

if TYPE_CHECKING:
    from ..context import ActorContext

__all__ = [
    "MOCK_LIMITS_CENTS",
    "MOCK_SEEDED_ACTOR_ID",
    "MOCK_SEEDED_MONTH",
    "MOCK_SEEDED_TENANT_ID",
    "MockExpenseGateway",
    "MockOrderGateway",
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
