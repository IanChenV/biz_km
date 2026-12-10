"""业务事实段的共用部件：**记录词汇表**、**一条记录的主语**、**「结论在前」的那个容器**。

两个业务工具（`expense.py` / `order.py`）产出的事实形状是同一个：若干判定行 + 若干明细行。
既然⑤的 facts 闸要按「从尾部按行丢」工作，它依赖的前提就必须有**一个**表达处，而不是两个工具
各写一份同构的类、各写一段同义的 docstring——那样一来「按行的前提」在改一处时另一处不会跟着红。

四条口径：

1. **`verdict_lines` 恒在 `detail_lines` 之前**（定案 14）。顺序写反的静默形状是：一次预算收紧
   专门吃掉超标结论、留下一堆「已用 12.00 元，限额 1000.00 元」——用户读到一条**完整但没有结论**
   的事实段，而它看起来自洽，没人会去查截断。截断本身发 `facts_truncated`，执行点在
   `agent/nodes.py`，不在本模块。
2. **一条事实恰好是一行，且主语不含字段分隔符**（`require_label` 挡换行与 `|` 的理由）。facts 的
   截断、`audit_log.detail` 的渲染、⑥ 主链路的逐字符断言都按行切。一个含换行的类别名或订单名目会
   把一条记录劈成两条，而两条各自看起来都是完整的一行——「按行丢」就变成了「丢半条」，且没有任何
   一处知道自己丢了半条。`|` 是同一行的**另一头**：它切的是字段，主语带着它就是一条记录读成两个
   不同的主语，切出来的段数不对且不报错。
3. **主语取 `strip()` 后的值**。首尾空白是传输噪声（与 `period.py:parse_period` 同一个取舍），而这里
   它不只是噪声：`evaluate_overruns` 按类别**键**求和，`" 差旅"` 与 `"差旅"` 会并成两条判定行，
   读者看到的是「两个类别各自没超」，真相是「一个类别超了」。归一化是求和正确的前提，
   所以它必须住在**校验**里而不是各渲染点手写 `strip()`。
4. **行记号只由本模块发出**（那批 `MARK_*` 常量）。三个工具给模型的文本都按「一行一条记录、
   行首一个记号」排版，而 `【来源】` 出现的次数**就是**模型与 ⑤ 数到的证据条数——于是「谁能发出
   一个记号」必须只有一处定义。两处会凭它出错：库里一段自带 `【来源】` 的正文原样进文本，就凭空
   长出一条证据行（`kb_search.py:_flatten` 去毒挡的是这一侧）；网关回的类别名带着它，一条记录读成
   两条（`require_label` 拒的是那一侧）。
   记号的**名字不进公开 API**：工具 import 的是已渲染好的常量，本模块不导出「拿一段文本拼成记号」
   的入口（拼括号是私有的 `_mark`），所以多出一种行首样式的唯一途径是回到这里加一个常量。
   而**去毒按括号对、不按名字表**：折掉成对括号不需要知道来的是哪个记号，因此不存在「新记号忘了
   登记于是没人去毒」这一支。`RECORD_MARKS` 是给用例读的那张表——它要求「我们发得出的每个记号
   都被 `strip_record_marks` 处理掉」逐条成立，而不是靠一句「按括号折所以大概没问题」。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "FIELD_SEPARATOR",
    "MARK_CLOSE",
    "MARK_DETAIL",
    "MARK_IN_LIMIT",
    "MARK_MISS",
    "MARK_NOT_OVER",
    "MARK_NO_LEDGER",
    "MARK_NO_ORDER",
    "MARK_OPEN",
    "MARK_ORDER",
    "MARK_ORDER_COUNT",
    "MARK_OVERRUN",
    "MARK_SOURCE",
    "MARK_UNRATED",
    "RECORD_MARKS",
    "ToolFacts",
    "require_label",
    "require_simulated",
    "strip_record_marks",
]

#: 一行记录**内部**的字段分隔符。刻意用 ASCII `|`，**不用**全角竖线：正文的中文标点是给人读的，
#: 而这个符号是记录格式——⑤ 的 facts 闸、⑥ 的主链路断言、将来的对账脚本都按它切。全角与 ASCII
#: 混在一列里没人会看出来，两种分隔符会让「同一批行」在下一次编辑后分成两半（与 `principal_ref`
#: 只许一种拼法同族）。仓库的 `allowed-confusables` 因此不收全角竖线。
#:
#: 渲染点必须引用这个常量而不是在自己身上打一个 `|`：`require_label` 挡的是「主语里不许有它」，
#: 判据跟着这个值走，而字面量不跟。哪天改了分隔符却漏改渲染，记录就静默没有分隔符。
FIELD_SEPARATOR = "|"

#: 一条记录的行记号所用的**成对括号**。与 `FIELD_SEPARATOR` 同一条理由：渲染点与去毒必须共用同一对
#: 字面值，两处各打一遍的话，改了括号而漏改去毒就会产出「我们发得出、但没人当记号处理」的行首样式。
MARK_OPEN = "【"
MARK_CLOSE = "】"

#: 去毒后的替身。**替换而不是删除**：`【重要】通知` 是库里正常的中文排版，删括号会改写正文，
#: 而这一层需要的只是「这段文本里不再有任何可能被数成一条记录的记号」。半角方括号不在记号词汇表里，
#: ⑤ 与用例都不按它数行。
_MARK_NEUTRAL_OPEN = "["
_MARK_NEUTRAL_CLOSE = "]"


def _as_lines(what: str, value: object) -> tuple[str, ...]:
    """事实行收敛成 tuple，并拒字符串。

    与 `tool.py:_as_tuple` 同一处坑：`ToolFacts(verdict_lines="甲乙")` 过得了类型检查
    （`str` 就是 `Sequence`），`tuple()` 却把它切成两个单字符「行」。一个单字符行在按行截断、
    按行断言、进 `audit_log.detail` 时都不报错，只是没人看得出那原来是一整句话。
    """
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        msg = f"事实段的 {what} 须是行序列，收到 {type(value).__name__}"
        raise ValueError(msg)
    for item in value:
        if not isinstance(item, str):
            msg = f"事实段的 {what} 里有一项不是字符串：一条事实就是一行文本"
            raise ValueError(msg)
    return tuple(value)


def require_label(what: str, value: object) -> str:
    """校验「这是一个能当记录主语的名字」，并返回规范化后的值。

    收 `object`：它的输入来自网关（第三方实现），`None` 与非字符串在渲染层炸出来的是一句
    `None|2026-12`，而这里炸出来的是「哪一侧该修」。报错**不回显取值**——那可能是从业务系统
    抄来的一整段文本，而这条报错会进日志。

    换行的判据是 `splitlines()` 而不是「含 U+000A」：Python 认十种单码位行分隔符
    （U+000A、U+000D、U+000B、U+000C、U+001C-001E、U+0085、U+2028、U+2029），而我们的渲染只发
    U+000A。
    解析层就在这条上吃过亏——markdown 的切行口径与 `splitlines()` 差六种，行号整体错位，
    该报的丢字告警一条都不发。
    校验比下游严，最多是拒掉一个没人真会写的类别名；校验比下游松，得到的是「一条记录被劈成
    两行，而两行各自看起来完整」——前者是噪声，后者是错账。

    换行管「行与行」，`FIELD_SEPARATOR` 管「一行之内」：主语带着分隔符，一条记录就读成两个不同的
    主语，切出来的段数不对且不报错。普通标点不禁（`A-B` 是合法类别名），拒到那一档等于把网关的
    返回值全判成违约。

    **空白先判**：空串在 `splitlines()` 眼里是「零行」而不是「含换行」，反过来排会把
    「网关没回类别」报成「类别名里有换行」，指向该修的那一侧就错了。
    """
    if not isinstance(value, str):
        msg = f"{what}不是字符串，收到 {type(value).__name__}"
        raise ValueError(msg)
    text = value.strip()
    if not text:
        msg = f"{what}是空白：记录的主语缺失，两条行会撞成一条"
        raise ValueError(msg)
    if text.splitlines() != [text]:
        msg = f"{what}含换行：一条事实必须是一行，否则按行截断会丢半条记录"
        raise ValueError(msg)
    if FIELD_SEPARATOR in text:
        msg = f"{what}含记录分隔符：一条记录按 `{FIELD_SEPARATOR}` 切字段，主语带着它就切出两段"
        raise ValueError(msg)
    if MARK_OPEN in text or MARK_CLOSE in text:
        # 与分隔符同一条理由，但方向不同：分隔符切的是字段，记号切的是**记录**。网关回的类别名
        # 自带 `【` 与 `】`，一条记录就在文本里长成两条，而 `【超标】` 的行数正是模型与 ⑤ 数到的
        # 结论条数。只查一侧不够——`甲】` 与 `【乙` 拼在相邻字段里也能凑出一个记号。
        msg = f"{what}含行记号括号：记录记号只由本模块发出，主语带着它就凭空多出一条记录"
        raise ValueError(msg)
    return text


def _mark(name: str) -> str:
    """渲染一个行记号。**只有本模块调用**——`MARK_*` 常量是它唯一的公开产物。

    过一遍 `require_label`：记号名本身也是记录的一部分，一个带换行的记号名会把格式拆掉。
    """
    return f"{MARK_OPEN}{require_label('记录记号', name)}{MARK_CLOSE}"


#: 三个工具发得出的全部行记号。名字不进公开 API（模块 docstring 第 4 条）：工具 import 的是
#: 这里已渲染好的常量，所以「多出一种行首样式」的唯一途径是回到本文件加一个常量。
MARK_SOURCE = _mark("来源")
MARK_OVERRUN = _mark("超标")
MARK_UNRATED = _mark("无标准")
MARK_IN_LIMIT = _mark("未超")
MARK_NOT_OVER = _mark("未超标")
MARK_NO_LEDGER = _mark("无台账")
MARK_ORDER = _mark("订单")
MARK_DETAIL = _mark("明细")
MARK_MISS = _mark("未命中")
MARK_NO_ORDER = _mark("无订单")
MARK_ORDER_COUNT = _mark("订单数")

#: 上面那批常量的清单，**只给用例读**：断「我们发得出的每个记号都被去毒处理掉」逐条成立。
#: 生产代码不按它过滤任何东西——去毒按括号对，见 `strip_record_marks`。
RECORD_MARKS = (
    MARK_SOURCE,
    MARK_OVERRUN,
    MARK_UNRATED,
    MARK_IN_LIMIT,
    MARK_NOT_OVER,
    MARK_NO_LEDGER,
    MARK_ORDER,
    MARK_DETAIL,
    MARK_MISS,
    MARK_NO_ORDER,
    MARK_ORDER_COUNT,
)


def strip_record_marks(value: str) -> str:
    """把文本里可能读成行记号的部分折掉（`kb_search.py` 的正文去毒走它）。

    **按括号对、不按名字表**：折掉成对括号不需要知道来的是哪个记号，因此不存在「新记号忘了登记
    于是没人去毒」这一支。名字表只能做反方向的事（只折登记过的），而那张表一旦落后于渲染点，
    漏掉的那个记号就是「凭空多出一条证据」——正是这一函数要挡的形状。

    替换而不是删除（见 `_MARK_NEUTRAL_*`）。两遍的先后顺序不影响结果，但**顺序本身要保证幂等**：
    替换完成后文本里一个全角括号都没有，于是一次调用不可能**造出**新记号（不需要第二遍）。
    """
    return value.replace(MARK_OPEN, _MARK_NEUTRAL_OPEN).replace(MARK_CLOSE, _MARK_NEUTRAL_CLOSE)


def require_simulated(what: str, value: object) -> bool:
    """定案 11 的共用判据：快照的自报身份**必须是真布尔**。

    两个工具原来各写一份同样的四行，两份同义校验迟早漂移成一严一松（`facts.py` 收拢三个
    渲染部件的同一处理由）。判类型而不是判真假：`simulated=1` 在 `if snapshot.simulated:` 下
    为真，那看起来就是「数据源自报了假」，而它其实是网关没按协议填字段——把一次协议违约
    洗成一次降级码，方向是错的。报错不回显取值。
    """
    if not isinstance(value, bool):
        msg = (
            f"{what}.simulated 必须是布尔值，收到 {type(value).__name__}"
            "——假数据要能自报身份（定案 11）"
        )
        raise ValueError(msg)
    return value


@dataclass(frozen=True, slots=True)
class ToolFacts:
    """按「读者该先看哪一行」分好序的事实段。

    `lines` 是交给 `ToolResult.facts` 与最终装配的那一份，次序恒为判定在前——⑤ 的截断闸靠这个
    前提才能「从尾部截而不吃结论」。

    两个字段各自折成 `tuple`：`build_prompt` 与⑤的 facts 闸持有同一个实例，可变集合交出去等于
    「轨迹里的 facts」与「实际喂给模型的 facts」可以在事后分叉（同 `ToolResult` 的口径）。
    """

    verdict_lines: tuple[str, ...]
    detail_lines: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "verdict_lines", _as_lines("verdict_lines", self.verdict_lines))
        object.__setattr__(self, "detail_lines", _as_lines("detail_lines", self.detail_lines))

    @property
    def lines(self) -> tuple[str, ...]:
        return (*self.verdict_lines, *self.detail_lines)
