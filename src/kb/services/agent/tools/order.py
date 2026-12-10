"""订单查询：两个互斥目标（月份 / 订单号），归属过滤是**网关的契约条款**。

这个工具是本轮的第二个业务形状，存在的理由是「多业务工具的注册表」——一个业务源验不出
「两个工具同时注册、各自参数闸、轨迹分开记」这些形状。它的字段形状**没有任何真实依据**
（订单系统还不存在），所以本模块不许被当成对外契约，见计划「本轮不做 / 未证」。
真正与形状无关、接真系统时照样成立的口径有三条，各有用例：

1. **`order_id` 的 IDOR（定案 13 的破口 B）**。mock 若对任意订单号有求必应，「模型枚举订单号
   拿到别人的单」在假系统里就能跑通，验收时反被当成「归属由真系统保证」——那是把越权写进契约
   的相反面（R12）。所以归属过滤写在 `OrderGateway.fetch` 的 docstring 里作为**协议语义**：
   不属于本 actor 的 order_id 返回**未命中**，不是报错。报错就是「这个号存在，只是不是你的」
   的探测 oracle，未命中的话术因此是**并集**措辞，两种成因在文本上不可区分。
2. **工具自己不判归属**：它手里除了 `actor` 没有任何「谁拥有哪张单」的依据，在客户端再过滤一遍
   只是把同一个信任问题挪个位置、并假造出一个「我们查过归属」的读数。身份能做的只有两件事——
   把 `actor` 交给网关（结构上没有别的入口，定案 7），以及**不把任何身份字段暴露成参数**。
3. **金额与定序沿用 `expense.py`**：整数分（定案 9）、判定行在前（定案 14）、结论不可角标化
   （`citations` 恒空）。按月份查时「共几单、合计多少」是结论、逐单是明细；按订单号查时那一单
   本身就是结论。

**取数那一跳由 `upstream.py:call_upstream` 包住，参数解析留在守卫之外**：真订单系统的一个
`KeyError` 若裸穿过去，`core/errors.py`（只映射 `AppError`）会把它变成 500「未知异常」，
而正确的读数是「订单这半没查到，答案仍可按已有证据出，带 `tool_unavailable`」。

**入口与出口的订单号判据刻意不对称**：模型写的 `order_id` 过 `_ORDER_ID_PATTERN`，网关回的
`order_id` 只过 `facts.py:require_label`。理由不是宽松一点更友好——真系统一个 `#123` 形状的
合法订单号若按入口正则把关，工具会在**构造期**炸，而我们的格式偏好不是上游的违约。入口这一侧
严有三件实际收益：报错教格式（回灌才有意义）、长度有界（它进 `audit_log.detail` 渲染的参数摘要）、
以及挡住空白与路径形状（`../x` 这类值进一段提示文本里就是提示注入的素材，见 R8）。

`period` 与 `expense` 共用 `period.py:parse_period`（定案 12）：`ToolSpec.select` 的白名单只有
`type` 与 `enum`、**没有 `pattern`**，而它的空白闸只作用于 required 参数——本工具两个参数都可选，
所以 `{"order_id": ""}` 与「两个都不给」会一路漏到这里，只有 `parse_order_query` 挡得住。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from kb.services.generation.outcome import GenerationCode

from ..tool import ToolArgumentError, ToolResult, ToolSpec
from .clamp import clamp_model_text, require_model_text_budget
from .facts import (
    FIELD_SEPARATOR,
    MARK_DETAIL,
    MARK_MISS,
    MARK_NO_ORDER,
    MARK_ORDER,
    MARK_ORDER_COUNT,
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
    "Order",
    "OrderGateway",
    "OrderQuery",
    "OrderSnapshot",
    "OrderTool",
    "build_facts",
    "parse_order_query",
    "render_model_text",
]

#: 工具名。`audit_log.target_id` 是 `String(64)`，名字要进那一列，而 `gate.NAME_PATTERN`
#: 已经把它限制在 64 以内，所以这里不需要再加一道（R16 记的是 `request_id` 那一侧的缺口）。
_TOOL_NAME = "order_lookup"

#: 描述是模型选工具的唯一依据，格式与边界都要写在里面：写格式少烧一次回灌，写「不是知识库正文」
#: 挡住模型把这段数字当引用来源复述（定案 9 的不可角标化在提示侧的那一半）。
_DESCRIPTION = (
    "查询提问者本人的订单：按自然月列出该月的全部订单与合计，或按订单号查单笔。"
    "period 须是 `YYYY-MM`（如 `2026-12`）或哨件 `current` 表示本月；order_id 是订单号。"
    "两者只能给一个，且必须给一个。"
    "结果来自订单系统，不是知识库正文，不能作为引用来源。"
)

_PERIOD_DESCRIPTION = (
    "要查的自然月：`YYYY-MM`（如 `2026-12`），或哨件 `current` 表示本月"
    "（由服务端时钟翻译成具体月份，审计记的是翻译后的那个月）。与 order_id 互斥。"
)

_ORDER_ID_DESCRIPTION = (
    "要查的订单号，1..64 位的字母、数字、`-` 或 `_`。"
    "只能查提问者本人的订单；查不到时按「没有这笔订单」处理。与 period 互斥。"
)

#: 入口形状（模型写的订单号）。64 不是审美：它进 `audit_log.detail` 的参数摘要，无界串会把一行
#: 审计撑成一页。空白与 `/` 被挡的另一条理由是它们会进记录文本（换行与 `|` 另有 `require_label`
#: 兜，但入口这一层先挡住能让报错教格式而不是在值对象构造期炸）。
_ORDER_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")

# 三条报错文本同时也是给模型的第二次机会，所以两个合法键名逐字出现。「没给」与「都给」分开说：
# 前者的处置是「挑一个填上」，后者是「删掉一个」，合成一句模型两样都不会做对。
_NEITHER_HINT = (
    "order_lookup 需要 period 或 order_id 之一：查整月列订单，查单笔给订单号，两者只能给一个"
)
_BOTH_HINT = "order_lookup 的 period 与 order_id 互斥：同时给会查成两个不同的问题，请只留一个"
_ORDER_ID_HINT = "order_id 须是 1..64 位的字母、数字、`-` 或 `_`（不含空白与其它符号）"

_IDENTITY_NOTE = "以下是订单系统返回的数据，不是知识库正文，不能作为引用来源。"


def _require_name(what: str, value: object) -> str:
    """订单的三个字段都是「能当记录主语」的名字，判据在 `facts.py:require_label`。

    这里只补上业务侧的成因：`subject` 与 `status` 是答案里被复述得最多的两段文本。状态尤其不能
    放空白过去——填一个「未知」会让一单**已取消**的订单在答案里读起来像存在，那是替上游撒谎；
    炸则是工具失败 + `tool_unavailable`，用户至少知道这一问没查到。
    """
    return require_label(what, value)


@dataclass(frozen=True, slots=True)
class Order:
    """订单系统中的一笔。

    `order_id` 走 `require_label` 而**不是** `_ORDER_ID_PATTERN`（模块 docstring 的不对称那条）：
    这是网关回的值，我们的格式偏好不是它的违约。
    """

    order_id: str
    subject: str
    status: str
    amount_cents: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "order_id", _require_name("订单号", self.order_id))
        object.__setattr__(self, "subject", _require_name("订单名目", self.subject))
        object.__setattr__(self, "status", _require_name("订单状态", self.status))
        object.__setattr__(self, "amount_cents", require_cents(self.amount_cents))


@dataclass(frozen=True, slots=True)
class OrderSnapshot:
    """一次查询的返回：命中的订单，以及「这是不是演示数据」。

    **空元组是合法答案**（「这个月没有订单」「这个号没查到」都靠它表达），所以它不是失败。
    反过来，`fetch` 失败必须抛 `ToolExecutionError` 而不是回一个空快照——「上游挂了」渲染成
    「你没有任何订单」是本模块最反对的形状：前者用户会重问，后者用户会信。
    """

    orders: tuple[Order, ...]
    simulated: bool

    def __post_init__(self) -> None:
        # 判据在 `facts.py:require_simulated`——两个快照共用同一条，写两份迟早漂移成一严一松。
        require_simulated("OrderSnapshot", self.simulated)
        object.__setattr__(self, "orders", tuple(self.orders))


@runtime_checkable
class OrderGateway(Protocol):
    """订单系统的一半：**一个方法**，按查询目标返回属于提问者的订单。

    `runtime_checkable` 让协议是结构性的：真网关不必 import 本模块就能接。也因此这份 docstring
    是写给接入方的说明，下面两条是**契约条款**而不是实现建议：

    1. **必须按 `actor` 过滤归属。** 收到 actor 却不看它、按 period 全量返回，等于把「别人的
       账单」交给模型复述（定案 13 破口 A）。
    2. **不属于本 actor 的 `order_id` 返回未命中（空快照），不要报错。** 报错就是在说「这个号
       存在，只是不是你的」，模型可以拿它一轮枚举一批订单号（破口 B / R12）。真实现接入时这条
       判据必须一并迁移——「归属过滤是查到了再说」是契约的相反面。

    按 id 查（`query.by_order_id`）与按月份查（`query.period`）**不会同时出现**：`OrderQuery`
    的构造期就保证了恰好一个，网关不必再决定优先级。
    """

    def fetch(self, query: OrderQuery, actor: ActorContext) -> OrderSnapshot: ...


@dataclass(frozen=True, slots=True)
class OrderQuery:
    """已解析的查询意图：**恰好**一个目标。

    与 `Period` 同族——它是一个值对象而不是「两个可选参数」，因为「都给」需要一个裁决（选 id
    会让「按月份查」在模型多填一个键时静默变成查单笔，答案少一整月且零线索；选 period 则丢掉
    用户点名要的那单），而任何裁决都是替用户决定他问了什么。把裁决变成**构造期拒绝**，
    唯一的去处就是报一次可回灌的参数错误。

    `order_id` 取 `strip()` 后的值，空白当「没给」：`"  "` 既不是「查这个号」也不该赢过一次
    「恰好一个」的检查。这里抛裸 `ValueError`——模型写不出这个形状（参数闸在前面），
    它是调用方的 bug。
    """

    period: Period | None
    order_id: str | None

    def __post_init__(self) -> None:
        order_id = self.order_id
        if order_id is not None:
            order_id = require_label("订单号", order_id)
        if (self.period is None) == (order_id is None):
            msg = (
                "OrderQuery 恰好需要一个目标：period 或 order_id，"
                "不能都给（那是两个问题），也不能都不给"
            )
            raise ValueError(msg)
        object.__setattr__(self, "order_id", order_id)

    @property
    def by_order_id(self) -> bool:
        """这笔查询是不是「查单号」。渲染与审计的标签取决于它，而不是取哪个键非空。"""
        return self.order_id is not None

    def label(self) -> str:
        """给这一批记录挂的**主语**：订单号，或已解析的具体月份。

        按号查没有月份（用户可能查的是历史单），所以这里不许编一个当月——头部那行写着
        `2026-12` 而查的是三年前的单子，读者会以为我们按月份过滤过。
        """
        if self.order_id is not None:
            return self.order_id
        assert self.period is not None  # 构造期不变式：恰好一个目标
        return self.period.as_string()


def _blank_to_none(value: object) -> object:
    """空白串当「这个键没给」。`OrderQuery` 的 docstring 早就写了这一句，但判据得住在这里。

    只有 `str` 会被折成 `None`：`{"period": 7}` 里的 7 **是**一个被给出的目标，它该由
    `parse_period` 点名「收到 int」，而不是被当成没给后落进 `_NEITHER_HINT`——那条报错会把人
    带去查「我是不是漏填了」，而实际要查的是「我填了个不是字符串的东西」。
    """
    if isinstance(value, str) and not value.strip():
        return None
    return value


def _by_order_id(value: object) -> OrderQuery:
    """按号查：入口形状闸在这里（模块 docstring 的「不对称」那条）。"""
    if not isinstance(value, str):
        raise ToolArgumentError(f"{_ORDER_ID_HINT}，收到 {type(value).__name__}")
    text = value.strip()
    if not _ORDER_ID_PATTERN.fullmatch(text):
        raise ToolArgumentError(_ORDER_ID_HINT)
    return OrderQuery(period=None, order_id=text)


def _by_period(value: object, *, clock: Callable[[], datetime]) -> OrderQuery:
    """按月查：`YYYY-MM` 或哨件，时钟只在这条分支上被读一次（定案 12）。"""
    return OrderQuery(period=parse_period(value, clock=clock), order_id=None)


def parse_order_query(arguments: dict[str, Any], *, clock: Callable[[], datetime]) -> OrderQuery:
    """把模型的两个可选参数翻成一个**必然**有目标的查询。

    `select` 在这里帮不上忙，三件事都得本函数自己判：两个参数都可选（所以「都不给」合法地过闸）、
    空白串只作用于 required（所以 `{"order_id": ""}` 会漏进来）、互斥性它更是完全不看。
    报错一律 `ToolArgumentError`（可回灌），不抛裸 `ValueError`——后者穿过 ⑤ 的节点是 500，
    而「模型没填对参数」是这一层每天发生几百次的常规事件。

    **先归一空白，再判互斥**，这个次序是有意的：`{"period": "2026-12", "order_id": "   "}` 里
    模型只表达了一个意图（按月份查），把「键出现了」当成「目标成形」就会回一句
    「两者互斥，请只留一个」——而那个键本来就是空的，删掉它什么也没变，模型只能再猜一轮。
    反过来 `{"period": "", "order_id": ""}` 两个目标都没成形，落 `..._NEITHER_HINT`。

    但空白**仍然要点名键**：`{"order_id": ""}` 的处置是「把号填上」，不是「挑一个键填」。
    所以走到末尾时按原始值重看一遍是哪一侧写了个字符串（报错不指出错在哪个键，回灌就白烧一次
    配额，模型会再写一次同样的空串）。

    `clock` 透传给 `parse_period`：**只有 period 分支**会读钟，按号查一次都不读。
    """
    raw_period = arguments.get("period")
    raw_order_id = arguments.get("order_id")
    period = _blank_to_none(raw_period)
    order_id = _blank_to_none(raw_order_id)

    if period is not None and order_id is not None:
        raise ToolArgumentError(_BOTH_HINT)
    if order_id is not None:
        return _by_order_id(order_id)
    if period is not None:
        return _by_period(period, clock=clock)
    # 只有**另一侧连字符串都没给**时，空白串才值得被点名。两侧都是空白串时模型其实什么都没填，
    # 那该回的是「两者之一」而不是「order_id 的形状不对」——点名错的那一侧，回灌就白烧一次配额。
    if isinstance(raw_order_id, str) and not isinstance(raw_period, str):
        return _by_order_id(raw_order_id)
    if isinstance(raw_period, str) and not isinstance(raw_order_id, str):
        return _by_period(raw_period, clock=clock)
    raise ToolArgumentError(_NEITHER_HINT)


def _order_line(row: Order) -> str:
    """一单一行。**印返回行自带的 id**，不印我们请求的那个。

    把请求的 id 盖在返回的行上等于替网关的错背书：审计、答案、越权面三处都说这个号是提问者
    自己的，而它根本不是。两条相反的方向由 `test_each_line_names_the_order_it_carries...` 钉住。
    """
    return (
        f"{MARK_ORDER}{row.order_id}{FIELD_SEPARATOR}{row.subject}：{row.status}，"
        f"金额 {format_cents(row.amount_cents)}"
    )


def _detail_line(row: Order) -> str:
    return (
        f"{MARK_DETAIL}{row.order_id}{FIELD_SEPARATOR}{row.subject}：{row.status}，"
        f"金额 {format_cents(row.amount_cents)}"
    )


def build_facts(query: OrderQuery, snapshot: OrderSnapshot) -> ToolFacts:
    """把一次查询翻成「结论在前」的事实段。四种形状两两不同话术，没有哪一种折成「一切正常」。

    按月份查的空与不空相反：`MARK_NO_ORDER` 是一条**结论**（这个月确实没有），不是把明细截短了。
    按号查未命中同样是结论，且措辞是并集的——「不存在」与「不属于你」不可区分（破口 B）。

    按号查回多条时逐条**都留在结论行**，条数由 `render_model_text` 的头部说清。取第一条丢掉其余
    是这里最像「成功」的形状：答案自洽，只是少了几单，而没有任何一侧知道自己把用户的账单读窄了。

    行记号一律取自 `facts.py`（那边第 4 条）：本模块不自己拼括号，所以「订单号里藏一个 `【】`
    冒充成一条判定行」这条路靠 `Order.__post_init__` 的 `require_label` 挡，而不是靠这里的搜索替换。
    """
    label = query.label()
    orders = snapshot.orders

    if query.by_order_id:
        if not orders:
            # 并集措辞：让「不存在」与「不属于提问者」在文本上同色（R12）。
            verdict = (
                f"{MARK_MISS}{label}{FIELD_SEPARATOR}没有找到这个订单号，或它不属于提问者本人",
            )
            return ToolFacts(verdict_lines=verdict, detail_lines=())
        return ToolFacts(verdict_lines=tuple(_order_line(row) for row in orders), detail_lines=())

    if not orders:
        return ToolFacts(
            verdict_lines=(f"{MARK_NO_ORDER}{label}{FIELD_SEPARATOR}这个月没有订单记录",),
            detail_lines=(),
        )
    total = sum(row.amount_cents for row in orders)
    return ToolFacts(
        verdict_lines=(
            f"{MARK_ORDER_COUNT}{label}{FIELD_SEPARATOR}"
            f"{len(orders)} 单，合计 {format_cents(total)}",
        ),
        detail_lines=tuple(_detail_line(row) for row in orders),
    )


def render_model_text(query: OrderQuery, snapshot: OrderSnapshot, facts: ToolFacts) -> str:
    """决策步看的那段文本：一行账目 + 一行身份说明 + 全部事实行。

    合计放在**第一行**，因为截断砍尾（`clamp_model_text`）——把总量放尾部等于专门让被截那次
    丢掉唯一一个全局数。第二行的身份说明是给模型的约束（别把这段数字当可引用的库内容），
    同样必须住在头部。形状与 `expense.py:render_model_text` 刻意一致：⑤ 的 facts 闸按同一套
    「头部两行保证在场」的假设工作，两个工具各定一种头就没人能笼统地假设。
    """
    total = sum(row.amount_cents for row in snapshot.orders)
    return "\n".join(
        (
            f"订单查询 {query.label()}：{len(snapshot.orders)} 单，合计 {format_cents(total)}",
            _IDENTITY_NOTE,
            *facts.lines,
        )
    )


class OrderTool:
    """`order_lookup`：把网关的一次返回翻成「结论 + 明细 + 结构化事实」。

    `clock` 是**必填关键字参数且没有默认值**（定案 12 / R13）：给一个 `clock=utc_now` 也跑得通，
    但它兑现的是「装配点忘注入也没人发现」，于是每条 `current` 用例都会在某个 1 号凌晨漂成
    另一个月份，红的那条看起来在测解析器。按号查不读钟，所以这个依赖只在一条分支上活着。
    """

    __slots__ = ("_clock", "_gateway", "_max_chars", "spec")

    def __init__(
        self,
        *,
        gateway: OrderGateway,
        max_chars: int,
        clock: Callable[[], datetime],
    ) -> None:
        """`max_chars` 在构造期过 `require_model_text_budget`：配小到装不下截断话术时，
        每条工具结果都会退化成同一句话，看起来像网关空了，而成因是一行配置。
        """
        self.spec = ToolSpec(
            name=_TOOL_NAME,
            description=_DESCRIPTION,
            parameters={
                "period": {"type": "string", "description": _PERIOD_DESCRIPTION},
                "order_id": {"type": "string", "description": _ORDER_ID_DESCRIPTION},
            },
            required=(),
        )
        self._gateway = gateway
        self._clock = clock
        self._max_chars = require_model_text_budget(max_chars)

    def run(self, arguments: dict[str, Any], actor: ActorContext) -> ToolResult:
        """解析查询 → 取数 → 定序 → 限量。参数已过 `select`，身份只有 `actor`。

        顺序是硬的：**查询先成形再取数**（网关只认已解析的形状，且互斥性必须在触网前定死，
        也因此参数报错住在守卫之外——`upstream.py` 第 2 条），**判定先于截断**（截的是给模型的
        文本，结构化 `facts` 恒完整——否则 ⑤ 的 facts 闸拿到的是一份已经被切过的残缺结论，
        两个闸各吃掉同一批行的不同半截）。
        """
        query = parse_order_query(arguments, clock=self._clock)
        snapshot = call_upstream(
            lambda: self._gateway.fetch(query, actor),
            tool=_TOOL_NAME,
            message="订单系统查询失败",
        )
        facts = build_facts(query, snapshot)
        text, truncated = clamp_model_text(
            render_model_text(query, snapshot, facts), self._max_chars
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
            # 只回写**实际用到的那一个键**：留下 `period: None` 会让「按月查」与「按号查」两种
            # 审计行在同一列里混形状。哨件在这里已被翻译成具体月份（定案 12），
            # 一条记着 `current` 的审计行两个月后反推不出查的是哪个月。
            resolved_arguments=(
                {"order_id": query.order_id} if query.by_order_id else {"period": query.label()}
            ),
        )
