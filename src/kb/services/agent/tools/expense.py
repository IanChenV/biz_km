"""超标结论由这段代码算出，输入只有报销系统给的两样东西：台账与限额。

定案 9 与其补充的落点。**知识库不参与判定**：本模块没有任何读检索结果、读模型输出、或从
政策正文里抠数字的路径，也没有一个参数能让调用方把限额塞进来。理由不是洁癖——「差旅标准
1000 元」这句话在库里是一段自然语言，要拿它判超标就得先抽数字，而抽取代码一旦抽错，
用户读到的是一条**语气确定**的错误结论，且没有任何一侧会报错。所以 KB 只回答「标准为什么
是这样、原文怎么说」，判定用的是网关同一批返回的 `limits`（同源，用例 10 在 ⑥ 把它写成断言）。

四条会被写歪的口径，各有用例：

1. **先按类别求和再比较。** 真实单据的常态是同类多行，逐条比较会把两条 60000 分对 100000 分
   限额的差旅判成合规——那是「查过了，没超标」的假绿（用例 7）。
2. **比较符是 `>` 而不是 `>=`。** `used == limit` 合规。这一条与反方向成对写（用例 5），
   单测超限那一侧挡不住比较符写反（`test_config.py::_CONSTRAINED_PAIRS` 的 doctrine）。
   整数分让「恰好等于」是精确可判的；换 float，`0.1 + 0.2` 那类形状会随机落到某一侧。
3. **「有台账、无标准」必须成为一条判定行，不能从输出里消失。** 消失读起来就是「查过了，
   没超标」，而实际是没查成——这是本函数最坏的静默形状（用例 6）。反方向刻意不对称：
   「有标准、没花钱」不产出行，因为零消费不需要解释，而缺标准是一次失败。给后者占一行会把
   真正的超标结论挤到截断线以下。
4. **台账为空 ≠ 合规。**「没有报销记录」与「报销了但都在限额内」是两个相反的答案，共同的
   失误是「遍历空集合然后宣布都没问题」。

**判定行恒先、明细行垫后**（定案 14 的排序前提）：`facts.py:ToolFacts` 把两类行分键交出，
⑤ 的 facts 聚合处按这个次序从尾部截。顺序反过来的话，一次预算收紧会专门吃掉超标结论、
留下一堆「已用 12.00 元，限额 1000.00 元」——用户读到一条完整但**没有结论**的事实段，
而它看起来是自洽的。截断本身发 `facts_truncated`，执行点不在本模块（那是 `nodes.py` 的闸）。

**`period` 的形状闸住在哪里**（定案 12）：`ToolSpec.select` 的白名单只有 `type` 与 `enum`、
**没有 `pattern`**，所以 `YYYY-MM` 由 `period.py:parse_period` 判。读这个文件的人若以为
`select` 已经挡过格式，就会把那边的正则当重复代码删掉。

`simulated` 由数据源自声明（定案 11）：`True` 的快照恒带 `business_data_simulated` 降级码，
那是「生产还在用演示数据」的唯一运行时读数。真网关接上后该码自然消失，不需要谁去记得改注释。

**取数那一跳由 `upstream.py:call_upstream` 包住**：真报销系统抛出的异常不属于我们的异常族，
裸穿过 ⑤ 的节点后由 `core/errors.py`（只映射 `AppError`）变成 500「未知异常」，而正确的读数是
「这一问的台账没查到，答案照出并带 `tool_unavailable`」。解析参数在守卫**之外**——那是一条
可回灌的 `ToolArgumentError`，翻成 502 就替模型撒了谎。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from kb.services.generation.outcome import GenerationCode

from ..tool import ToolResult, ToolSpec
from .clamp import clamp_model_text, require_model_text_budget
from .facts import (
    FIELD_SEPARATOR,
    MARK_IN_LIMIT,
    MARK_NO_LEDGER,
    MARK_NOT_OVER,
    MARK_OVERRUN,
    MARK_UNRATED,
    ToolFacts,
    require_label,
    require_simulated,
)
from .money import format_cents, require_cents
from .period import Period, parse_period
from .upstream import call_upstream

if TYPE_CHECKING:
    from ..context import ActorContext

__all__ = [
    "ExpenseGateway",
    "ExpenseLimits",
    "ExpenseLine",
    "ExpenseSnapshot",
    "ExpenseTool",
    "InLimitLine",
    "OverrunLine",
    "OverrunVerdict",
    "UnratedLine",
    "build_facts",
    "evaluate_overruns",
]

#: 工具名。`audit_log.target_id` 是 `String(64)`，而名字要进那一列，所以它同时也是列宽闸的
#: 受检者——`gate.NAME_PATTERN` 已经把它限制在 64 以内，这里不需要再加一道。
_TOOL_NAME = "expense_report"

#: 描述是模型选工具的唯一依据，因此**格式**与**边界**都要写在里面：写格式是为了少烧一次
#: `tool_arguments_rejected` 回灌；写「结论不来自知识库」是为了让模型不把这段数字当引用来源
#: 复述（定案 9 的「不可角标化」在提示侧的那一半）。
_DESCRIPTION = (
    "查询提问者本人某个自然月的报销台账，并给出是否超出报销标准的判定。"
    "period 须是 `YYYY-MM`（如 `2026-12`）或哨件 `current` 表示本月。"
    "结论由报销系统的数据算出，不是知识库正文，因此不能作为引用来源；"
    "标准为什么是这样、原文怎么说，请另外用 kb_search 查。"
)

_PERIOD_DESCRIPTION = (
    "要查的自然月：`YYYY-MM`（如 `2026-12`），或哨件 `current` 表示本月"
    "（由服务端时钟翻译成具体月份，审计记的是翻译后的那个月）。"
)


def _require_category(value: object) -> str:
    """类别是「能当记录主语」的名字（判据在 `facts.py:require_label`）。

    这里只补上业务侧的成因：类别是判定的**主语**，`evaluate_overruns` 按它求和。空白或首尾带空格
    都不会让渲染报错，而会让两条行撞在一起——`" 差旅"` 与 `"差旅"` 是两条判定行，读者看到的是
    「两个类别各自没超」，真相是「一个类别超了」。换行则会把一条记录劈成两行（模块 docstring
    第 2 条），⑤ 的按行截断从此在切半条记录。
    """
    return require_label("台账的类别", value)


@dataclass(frozen=True, slots=True)
class ExpenseLine:
    """台账里的一笔。"""

    category: str
    amount_cents: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "category", _require_category(self.category))
        object.__setattr__(self, "amount_cents", require_cents(self.amount_cents))


@dataclass(frozen=True, slots=True)
class ExpenseLimits:
    """类别 → 月度限额（分）。与台账**同批**由网关返回，不是第二个方法。

    拆成 `fetch_limits()` 会造出「台账拿到、限额没拿到」的部分失败形状，而那个失败该发什么码
    今天没人定义；合并成一个返回就没有这一支。空映射合法——它意味着「这个月一条标准都没配」，
    于是每个类别都落进 `unrated`，那是**一次能自圆其说的降级**而不是崩。
    """

    limits_cents: Mapping[str, int]

    def __post_init__(self) -> None:
        normalized = {
            _require_category(key): require_cents(amount)
            for key, amount in dict(self.limits_cents).items()
        }
        object.__setattr__(self, "limits_cents", MappingProxyType(normalized))


@dataclass(frozen=True, slots=True)
class ExpenseSnapshot:
    """一次查询的返回：台账、限额、以及「这是不是演示数据」。"""

    lines: tuple[ExpenseLine, ...]
    limits: ExpenseLimits
    simulated: bool

    def __post_init__(self) -> None:
        # 判据住在 `facts.py:require_simulated`（定案 11），与 `OrderSnapshot` 共用同一份：
        # 放过 `"no"`（truthy 串）会让真网关接上后每条答案继续带 `business_data_simulated`，
        # 降级看板从此永久脏；放过 `None` 反过来——mock 忘了填就当不是假数据，正是 R11 要挡的
        # 那一侧。两个方向都不是「有值就算真」能分辨的，所以判类型而不是判真假。
        require_simulated("ExpenseSnapshot", self.simulated)
        object.__setattr__(self, "lines", tuple(self.lines))


@runtime_checkable
class ExpenseGateway(Protocol):
    """报销系统的一半：**一个方法**，返回台账与限额的同一批。

    `runtime_checkable` 让协议是结构性的：真网关不必 import 本模块就能接。这也让它成为一份
    写给接入方的说明——只要有一个 `fetch(period, actor)`，不多不少。**别加第二个方法**：
    加了就等于把「台账与限额同批」这条定案拆回两个调用，那个部分失败形状会跟着回来。

    `period` 收到的是**已解析**的具体月份（哨件在工具里就被时钟翻译过，定案 12），网关不该
    再看墙上时钟——否则「哪个月被查」有两个答案，而审计只有一个。
    """

    def fetch(self, period: Period, actor: ActorContext) -> ExpenseSnapshot: ...


@dataclass(frozen=True, slots=True)
class OverrunLine:
    """一个超标类别：判定的**结论行**。"""

    category: str
    limit_cents: int
    used_cents: int
    exceeded_by_cents: int


@dataclass(frozen=True, slots=True)
class InLimitLine:
    """一个合规类别：明细行，排在结论行之后。"""

    category: str
    limit_cents: int
    used_cents: int


@dataclass(frozen=True, slots=True)
class UnratedLine:
    """一个**没有标准**的类别：结论行（它是一次没判成，不是合规）。"""

    category: str
    used_cents: int


@dataclass(frozen=True, slots=True)
class OverrunVerdict:
    """三类行互斥，并起来覆盖台账里出现的**每个**类别。

    分成三个字段而不是一个带 `status` 枚举的列表，是为了让「渲染顺序」在类型上就看得出来：
    ⑤ 的截断闸只能按 `overruns → unrated → in_limit` 取，把三类揉回一个列表就等于把那个
    次序交给调用点各自约定。
    """

    overruns: tuple[OverrunLine, ...]
    in_limit: tuple[InLimitLine, ...]
    unrated: tuple[UnratedLine, ...]
    #: 台账里出现过的类别，**首见序**。它不是排序结果，所以两次同一份台账次序稳定
    #: （`dict` 保插入序），也不是字典序——中文类别名的码点序与业务上的类别序无关。
    categories: tuple[str, ...]

    @property
    def is_empty_ledger(self) -> bool:
        """一条台账都没有。渲染时必须与「都在限额内」说两句不同的话。"""
        return not self.categories


def evaluate_overruns(lines: Sequence[ExpenseLine], limits: ExpenseLimits) -> OverrunVerdict:
    """按类别求和，再与限额比。**纯函数**：不读时钟、不碰网络、不看 KB。

    求和用 `dict` 累加而不是 `Counter`：前者天然保 insertion 序，而 `categories` 的首见序
    是它顺手就给的东西；`Counter` 的迭代序在语义上是「计数序」，用它会让一个无关的容器选择
    决定审计与展示的次序。
    """
    totals: dict[str, int] = {}
    for row in lines:
        totals[row.category] = totals.get(row.category, 0) + row.amount_cents

    overruns: list[OverrunLine] = []
    in_limit: list[InLimitLine] = []
    unrated: list[UnratedLine] = []
    for category, used in totals.items():
        declared = limits.limits_cents.get(category)
        if declared is None:
            # 缺标准 ≠ 合规，也 ≠ 超标：它是一次没判成，必须自己说清楚（用例 6）。
            unrated.append(UnratedLine(category=category, used_cents=used))
        elif used > declared:
            overruns.append(
                OverrunLine(
                    category=category,
                    limit_cents=declared,
                    used_cents=used,
                    exceeded_by_cents=used - declared,
                )
            )
        else:
            in_limit.append(InLimitLine(category=category, limit_cents=declared, used_cents=used))

    return OverrunVerdict(
        overruns=tuple(overruns),
        in_limit=tuple(in_limit),
        unrated=tuple(unrated),
        categories=tuple(totals),
    )


# 判定行的字段分隔符与行记号都取自 `facts.py`，不是这里打的 `|` 或 `【超标】`：`require_label` 判的
# 「主语里不许有它们」跟着那两个常量走，渲染的字面量不跟。改一处漏一处，记录就静默没有分隔符，
# 或者更坏——渲染出一个 `require_label` 不认识的全角括号，而 ⑤ 按记号数出的结论条数跟着错。
def _overrun_line(label: str, row: OverrunLine) -> str:
    return (
        f"{MARK_OVERRUN}{row.category}{FIELD_SEPARATOR}{label}："
        f"已用 {format_cents(row.used_cents)}，限额 {format_cents(row.limit_cents)}，"
        f"超出 {format_cents(row.exceeded_by_cents)}"
    )


def _unrated_line(label: str, row: UnratedLine) -> str:
    return (
        f"{MARK_UNRATED}{row.category}{FIELD_SEPARATOR}{label}："
        f"已用 {format_cents(row.used_cents)}，该类别没有报销标准，无法判定是否超标"
    )


def _in_limit_line(label: str, row: InLimitLine) -> str:
    return (
        f"{MARK_IN_LIMIT}{row.category}{FIELD_SEPARATOR}{label}："
        f"已用 {format_cents(row.used_cents)}，限额 {format_cents(row.limit_cents)}"
    )


def build_facts(period: Period, verdict: OverrunVerdict) -> ToolFacts:
    """把判定翻成事实行。话术里不许出现「无标准 = 未超标」这种替用户下的结论。"""
    label = period.as_string()
    if verdict.is_empty_ledger:
        return ToolFacts(
            verdict_lines=(f"{MARK_NO_LEDGER}{label}：没有报销记录，无法判断是否超标",),
            detail_lines=(),
        )

    verdict_lines = tuple(_overrun_line(label, row) for row in verdict.overruns)
    verdict_lines = (*verdict_lines, *(_unrated_line(label, row) for row in verdict.unrated))
    detail_lines = tuple(_in_limit_line(label, row) for row in verdict.in_limit)
    if not verdict_lines:
        # 计数取明细行数而不是 `len(verdict.categories)`：这一支里两者相等，但按明细数是
        # 「把实际在场的行说一遍」，按类别数是「相信分区没漏」——前者错了会显示出来，后者不会。
        verdict_lines = (f"{MARK_NOT_OVER}{label}：{len(detail_lines)} 个类别均在限额内",)
    return ToolFacts(verdict_lines=verdict_lines, detail_lines=detail_lines)


def render_model_text(period: Period, snapshot: ExpenseSnapshot, facts: ToolFacts) -> str:
    """决策步看的那段文本：一行账目 + 一行身份说明 + 全部事实行。

    合计放在**第一行**，因为截断砍尾（`clamp_model_text`）——把总量放尾部等于专门让被截那次
    丢掉唯一一个全局数。第二行的身份说明是给模型的约束（别把这段数字当可引用的库内容），
    同样必须住在头部。
    """
    label = period.as_string()
    total = sum(row.amount_cents for row in snapshot.lines)
    return "\n".join(
        (
            f"报销台账 {label}：{len(snapshot.lines)} 笔，合计已用 {format_cents(total)}",
            "以下数字由报销系统算出，不是知识库正文，不能作为引用来源。",
            *facts.lines,
        )
    )


class ExpenseTool:
    """`expense_report`：把网关的一次返回翻成「结论 + 明细 + 结构化事实」。

    `clock` 是**必填关键字参数且没有默认值**（定案 12 / R13）：给一个 `clock=utc_now` 也跑得通，
    但它兑现的是「装配点忘注入也没人发现」，于是每条 `current` 用例都会在某个 1 号凌晨漂成
    另一个月份，红的那条看起来在测解析器。
    """

    __slots__ = ("_clock", "_gateway", "_max_chars", "spec")

    def __init__(
        self,
        *,
        gateway: ExpenseGateway,
        max_chars: int,
        clock: Callable[[], datetime],
    ) -> None:
        """`max_chars` 在构造期过 `require_model_text_budget`：配小到装不下截断话术时，
        每条工具结果都会退化成同一句话，看起来像网关空了，而成因是一行配置。
        """
        self.spec = ToolSpec(
            name=_TOOL_NAME,
            description=_DESCRIPTION,
            parameters={"period": {"type": "string", "description": _PERIOD_DESCRIPTION}},
            required=("period",),
        )
        self._gateway = gateway
        self._clock = clock
        self._max_chars = require_model_text_budget(max_chars)

    def run(self, arguments: dict[str, Any], actor: ActorContext) -> ToolResult:
        """解析 → 取数 → 判定 → 渲染 → 限量。参数已过 `select`，身份只有 `actor`。

        顺序是硬的：**哨件先解析再取数**（网关只认具体月份，也因此参数报错住在 `call_upstream`
        的守卫之外——`upstream.py` 第 2 条），**判定先于截断**（截的是给模型的文本，结构化 `facts`
        恒完整——否则 ⑤ 的 facts 闸拿到的是一份已经被切过的残缺结论，两个闸就会各自吃掉同一批行里的
        不同半截）。
        """
        period = parse_period(arguments["period"], clock=self._clock)
        snapshot = call_upstream(
            lambda: self._gateway.fetch(period, actor),
            tool=_TOOL_NAME,
            message="报销系统查询失败",
        )
        facts = build_facts(period, evaluate_overruns(snapshot.lines, snapshot.limits))
        text, truncated = clamp_model_text(
            render_model_text(period, snapshot, facts), self._max_chars
        )

        codes: list[str] = []
        if snapshot.simulated:
            codes.append(GenerationCode.BUSINESS_DATA_SIMULATED.value)
        if truncated:
            codes.append(GenerationCode.TOOL_OUTPUT_TRUNCATED.value)

        return ToolResult(
            model_text=text,
            facts=facts.lines,
            codes=tuple(codes),
            # 具体月份进轨迹，`current` 不进（定案 12）：两个月后没人能从一条记着 `current`
            # 的审计行反推出当时查的是哪个月。键名 `period` 是声明过的，过得了 `_recorded`。
            resolved_arguments={"period": period.as_string()},
        )
