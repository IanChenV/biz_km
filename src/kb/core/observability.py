"""账目到结构化日志事件的唯一发射器。

**为什么住 `core/` 而不是 `services/`**：消费方横跨 `llm/`、`services/`、`workers/` 三方。
放进任何 services 子树，都会迫使 `llm/` 向上倒灌 import——今天 `llm/` 只有
`kb.core.errors` 与 `kb.domain.*` 两条上行边（`test_llm_wiring.py` 钉着）。本模块因此
**只吃已摊平的标量**，`core/` 仍是叶子；有一条用例按 AST 断言本文件不 import
`kb.services` / `kb.llm` / `kb.db` / `kb.workers`，「叶子」这条就不只是 docstring。

**为什么不直接用 `core/logging.py:get_logger`**：structlog 在被 `configure()` 之前，
默认 wrapper 的阈值是 **WARNING**，`logger.info(...)` 会被**静默丢弃**（不报错、不留痕）。
而本仓至今**没有 worker 入口脚本**（P6 名下），也就是说 `setup_logging()` 在生产进程里
根本没人调用。一个只在「`main.py` 起过的进程里才有效」的发射器，等于把调用账与答案账
在 worker 侧整条抹掉——那是最阴的形状：日志看起来只是「这次没有」，而不是「这个进程
从来没有日志能力」。所以这里自建一条 `wrap_logger` 链，阈值固定 INFO。渲染器实例
**共用** `core/logging.py` 那个（`LOG_JSON_RENDERER`），以免两条链的
`ensure_ascii` 口径分叉：中文正文在采集侧是原样还是 `\\uXXXX`，决定的是同一条 grep
在两边能不能命中。

**为什么非标量整条拒发而不是 `str()`**：`repr()` 里可能带密钥与正文（定案 7）。
一个嵌套 dict 被 stringify 之后照样是一行合法 JSON，只是内容变成了「报销台账的完整
Python 表示」——拒发比放行更便宜，而且拒发是可观测的（见下）。

**为什么「计数」落成一行 warning 而不是进程内计数器**：定案 8 明写「进程内一个聚合器
都不建」。把同因折成计数器就重新引入了「丢了 1 条」与「丢了 400 条」在出口上同形的
问题，而且重启即清零。计数是采集端的事；本层只保证**每一次拒发都有一条可 grep 的行**。

**为什么未知事件名抛 `ValueError` 而字段问题只是拒发**：事件名是**调用点的 API 面**
（`emit(EventName.ANSWER, ...)`），写错它是一次编程错误，必须当场红，静默返回 False 会
让新增的第六类事件一辈子不出现在日志里；字段值来自**另一处的投影**（`as_event()`），
它的形状漂移不该毁掉一次调用账——账已经算出来了，发不出去是发射器的问题。

**为什么要挡保留键 `event` / `level` / `timestamp`**：`event` 那一格**不是覆盖而是崩**——
`log.info(name, event=...)` 是位置参数撞同名关键字参数，实测抛
`TypeError: meth() got multiple values for argument 'event'`。一次**记日志**的调用把整条
请求打挂，比少一条账严重得多，所以必须在发出去之前挡掉。`level` / `timestamp` 由处理器链
后写，覆盖掉的是调用方的语义，同一条理由。

**为什么拒 `NaN` / `inf`**：`json.dumps` 默认会把它们渲染成裸 `NaN` / `Infinity`，那**不是
合法 JSON**（`json.loads` 认，采集端的标准解析器不认）。故障会发生在日志管线上，指不回
是哪个字段写的。

**截断是结构兜底，不是脱敏声明**：`MAX_FIELD_CHARS` 挡的是「一个失控字段撑爆一行」，
不承担「这个值能不能记」。后者的责任在产账那一刻——`ToolTrace.as_detail()`、
`reflow.summarize_arguments()`、各账本类型的 `as_event()` 在构造时就把它做掉了（这是
P4/Agentic 两轮定下的口径：脱敏点即构造点）。
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Mapping
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

import structlog

from .logging import LOG_JSON_RENDERER

if TYPE_CHECKING:
    from structlog.typing import FilteringBoundLogger

__all__ = [
    "EVENT_NAMES",
    "MAX_FIELD_CHARS",
    "EventName",
    "RejectionCode",
    "SupportsEvent",
    "emit",
    "event_logger",
    "sink_for",
]

#: 单个字段值允许的最大字符数。超过就截断并挂标记。
#:
#: 取值口径：`audit_log.detail` 与采集端的单行上限都比这个大得多，所以这里挡的不是
#: 「装不进列」，而是「一次投影写错，把整份正文塞进一个字段」。
MAX_FIELD_CHARS = 2048

#: 截断标记。**计入**限量，所以截断后的总长仍不超过 `MAX_FIELD_CHARS`。
#: 与 `agent/tools/clamp.py` 的 `CLAMP_NOTE` 同一条规矩：标记本身不计，配置就会自相矛盾。
_TRUNCATED_SUFFIX = "...[truncated]"

#: 发射器与处理器链占用的键。
#:
#: `event` 不是「后写覆盖前写」而是**直接崩**：`log.info(name, event=...)` 走的是位置参数
#: 加同名关键字参数，实测抛 `TypeError: meth() got multiple values for argument 'event'`
#: （2026-12-10 本机探针）。一次**记日志**的调用把请求打挂，比丢一条账严重得多，所以这里
#: 必须在发出去之前挡掉。`level` / `timestamp` 由处理器链后写覆盖，覆盖掉的是调用方的语义，
#: 同一条理由。
_RESERVED_KEYS = frozenset({"event", "level", "timestamp"})


class EventName(StrEnum):
    """六类事件名。字面值是要进采集查询的对外形状，改名等于清空这个查询维度。

    只有这六个值能发（`EVENT_NAMES` 在运行时校验）。它们是**账本类型**而不是日志级别：
    `model_call` 与 `answer` 的字段集完全不同，混成一种事件会让采集侧每次查询都带一串
    「这一类事件根本没有的列」。

    `tool_call` 是 ② 接线时才补的第六类，理由值得记下来：`audit_log` 早就是工具轨迹的
    落库处（`ledger.py`），所以这一类**不是**「先有日志再补列」，而是「已有真相源的进程外
    出口」。它的字段名沿用 `ToolTrace.as_detail()` 的键（`step` / `call_id` / `ok` /
    `elapsed_ms` / `codes`），因为那一组串已经是对外形状（P6 的看板与合规查询按它取）——
    同一件事在日志里换一套名字，就是给采集侧两个查询维度。
    """

    MODEL_CALL = "model_call"
    EMBED_BATCH = "embed_batch"
    ACL_SYNC = "acl_sync"
    ANSWER = "answer"
    CITATION_DROP = "citation_drop"
    TOOL_CALL = "tool_call"


#: 合法事件名的运行时集合。由枚举导出，但**用例按六个字面量钉死**——
#: 只 `assert EVENT_NAMES == {e.value for e in EventName}` 挡不住「枚举里少了一个」。
EVENT_NAMES: frozenset[str] = frozenset(member.value for member in EventName)


class RejectionCode(StrEnum):
    """拒发原因。写成码而不是自由文本，是为了让「为什么这次没有账」可聚合。"""

    NON_SCALAR_FIELD = "non_scalar_field"
    NON_FINITE_NUMBER = "non_finite_number"
    BAD_FIELD_NAME = "bad_field_name"
    RESERVED_FIELD_NAME = "reserved_field_name"


class SupportsEvent(Protocol):
    """带 `as_event()` 的对象也可以直接发。

    这是一个**结构化协议**而不是基类：账本类型住在 `llm/` 与 `services/`，本模块不能
    import 它们（`core/` 是叶子，见模块 docstring）。`as_event()` 的实现留在各账本类型
    旁边——投影与数据同源，才不会分叉成「日志口径」与「库口径」两个真值。
    """

    def as_event(self) -> Mapping[str, object]: ...


_EVENT_LOGGER: FilteringBoundLogger | None = None


def event_logger() -> FilteringBoundLogger:
    """返回本模块用的事件 logger（首次调用时建，之后复用同一个）。

    **为什么必须复用**：`make_filtering_bound_logger(min_level)` 每次调用**返回一个新的类**
    （`structlog/_log_levels.py` 里是 `type("FilteringBoundLogger", ...)`）。每条事件现造
    一个类，会让「记一条账」比「算一条账」贵——而引用丢弃是逐条发的（定案 8），一次检索
    几十条。

    **复用不牺牲可测性**：`PrintLogger` 在**调用时**才解析 `self.file or sys.stdout`，
    实测模块级对象仍能被 `contextlib.redirect_stdout` 捕获（2026-12-10 本机探针）。

    `logger_factory` 必须**先自己调一次**再交给 `wrap_logger`：`wrap_logger` 的签名里没有
    这个形参，它收的是 `**initial_values`，传进去会被当成「要绑进每条事件的初始字段」——
    实测每条日志多出一个 `logger_factory` 键。`configure()` 收它而 `wrap_logger` 不收，
    两个入口的形参表看着像同一套，这一处不同只有真跑才看得见。

    处理器顺序是硬的：`merge_contextvars` 必须在最前，否则 `bind_request_context` 绑进去的
    `request_id` 不会出现在事件里——而跨账本对齐一次问答全靠它（② 的用例 4）。
    """
    global _EVENT_LOGGER
    if _EVENT_LOGGER is None:
        _EVENT_LOGGER = structlog.wrap_logger(
            structlog.PrintLoggerFactory()(),
            processors=[
                structlog.contextvars.merge_contextvars,
                structlog.processors.add_log_level,
                structlog.processors.TimeStamper(fmt="iso"),
                LOG_JSON_RENDERER,
            ],
            wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        )
    return _EVENT_LOGGER


def _is_scalar(value: object) -> bool:
    """只认 JSON 原生标量。

    `bool` 是 `int` 子类、`StrEnum` 是 `str` 子类，两者天然通过——这是有意的：
    `is_degraded` 与所有码值都以子类形态存在，要求调用方先 `str(...)` 会制造
    一处「忘了转就变成字符串字面量之外的东西」的缝隙。
    `Decimal` / `datetime` / dataclass 一律拒：它们进 `json.dumps` 要么抛错（那时账已经
    丢了），要么被 `default=` 静默 stringify，而后者正是「repr 带出正文」的入口。
    """
    return value is None or isinstance(value, (bool, int, float, str))


def _is_finite(value: object) -> bool:
    """有限数。`NaN` / `inf` 会产出非法 JSON（见模块 docstring）。"""
    return not isinstance(value, float) or math.isfinite(value)


def _render_fields(fields: Mapping[str, object]) -> dict[str, object]:
    """摊平 + 截断。调用方已保证全是可发的标量。"""
    rendered: dict[str, object] = {}
    for key, value in fields.items():
        if isinstance(value, str) and len(value) > MAX_FIELD_CHARS:
            limit = max(MAX_FIELD_CHARS - len(_TRUNCATED_SUFFIX), 1)
            rendered[key] = value[:limit] + _TRUNCATED_SUFFIX
        else:
            rendered[key] = value
    return rendered


def _reject(
    logger: FilteringBoundLogger,
    event: object,
    names: list[str],
    code: RejectionCode,
) -> bool:
    """发一条拒发留痕。

    **只输出字段名**，绝不输出值或其 `repr()`——被拒的那个字段可能正是「一份报销台账」
    或「一段答案正文」，把它印在拒绝理由里就等于绕过了整个拒收机制。
    """
    event_name = event if isinstance(event, str) else type(event).__name__
    logger.warning(
        "observability_rejected",
        rejected_event=event_name,
        rejected_fields=",".join(names),
        reject_code=code.value,
    )
    return False


def _collect_rejections(
    fields: Mapping[str, object],
) -> tuple[list[str], list[str], list[str], list[str]]:
    """一次遍历分出四类不可发的键名。

    分类返回而不是返回第一个：一份投影同时有 dict 与 `NaN` 时，只报第一个会让人
    「修一个、红一次」，而修完仍然不知道还有几个。
    """
    bad_keys: list[str] = []
    reserved: list[str] = []
    non_scalar: list[str] = []
    non_finite: list[str] = []
    for key, value in fields.items():
        if not isinstance(key, str) or not key:
            bad_keys.append(repr(key)[:64])
            continue
        if key in _RESERVED_KEYS:
            reserved.append(key)
        elif not _is_scalar(value):
            non_scalar.append(key)
        elif not _is_finite(value):
            non_finite.append(key)
    return bad_keys, reserved, non_scalar, non_finite


def emit(
    event: EventName | str,
    fields: Mapping[str, object] | SupportsEvent,
    *,
    logger: FilteringBoundLogger | None = None,
) -> bool:
    """发一条事件。返回 True 表示真的写出去了。

    `event` 必须是 `EVENT_NAMES` 里的值，否则抛 `ValueError`（理由见模块 docstring）。
    `fields` 可以是已摊平的标量 mapping，也可以是带 `as_event()` 的对象。
    字段不可发时**整条**拒发（不发半条）并留一行 warning，返回 False——
    半条账比没有账更坏：它满足「有没有这条事件」的存在性查询，同时给出一份缺列的行。

    渲染出来的键序是 `[调用方字段按插入序] + [event, level, timestamp]`（实测，structlog 把
    事件名与处理器补的键放在 kw 之后）。**稳定但不等于「事件名在前」**：采集侧若要按位置
    取列会取错，要按名字取。插入序由 mapping 自己决定，所以「键序稳定」等价于「投影的字段
    序稳定」——这也是 ② 的 `as_event()` 要用字面量序而不能用 `set` / 无序推导的理由。
    """
    name = event.value if isinstance(event, EventName) else event
    if name not in EVENT_NAMES:
        # 只有 `str` 才进消息。拿 `!r` 印一个任意对象，等于把「账本对象的完整表示」写进
        # 异常文本——而那条会被 traceback 打进日志，正是定案 7 要挡的形状。
        shown = f"字符串 {name!r}" if isinstance(name, str) else f"{type(name).__name__} 对象"
        raise ValueError(f"未知事件名：{shown}，只允许 {sorted(EVENT_NAMES)}")

    projection: Mapping[str, object] = fields if isinstance(fields, Mapping) else fields.as_event()

    log = logger if logger is not None else event_logger()
    bad_keys, reserved, non_scalar, non_finite = _collect_rejections(projection)
    if bad_keys:
        return _reject(log, name, bad_keys, RejectionCode.BAD_FIELD_NAME)
    if reserved:
        return _reject(log, name, reserved, RejectionCode.RESERVED_FIELD_NAME)
    if non_scalar:
        return _reject(log, name, non_scalar, RejectionCode.NON_SCALAR_FIELD)
    if non_finite:
        return _reject(log, name, non_finite, RejectionCode.NON_FINITE_NUMBER)

    log.info(name, **_render_fields(projection))
    return True


def sink_for(
    event: EventName,
    *,
    logger: FilteringBoundLogger | None = None,
) -> Callable[[SupportsEvent | Mapping[str, object]], None]:
    """造一个「把账本对象发成某类事件」的回调，供各层的 `on_*` 注入位消费。

    **为什么事件名绑在工厂而不是留给调用点**：调用点写 `emit(EventName.ANSWER, dropped)`
    ——把引用丢弃发成答案账——类型完全合法、编译通过，产出的是一行字段集对不上号的垃圾，
    而采集侧要等到有人按名字查列时才发现。名字在造 sink 那一刻定死，调用点只剩「把这个
    对象交给它」，那种错法在结构上不存在。这与本仓「缝只开一处、名字不在调用点重抄」的
    一贯取向同族（`shard_of` 只走 `principal_ref`、`LOG_JSON_RENDERER` 只有一个实例）。

    **为什么返回 `None` 而不是 `bool`**：`emit` 的返回值是「真写出去了没有」，对调用方
    （`reports.append` 那一类注入位）没有意义，而把它接成 `Callable[[X], bool]` 会让 mypy
    对「期望返回 None 的位置收到 bool」的可赋值性产生争议。拒发的可见性住在
    `observability_rejected` 那行 warning 里，不需要返回值传话。

    **`logger` 在此刻绑定**：注入位拿到的是闭包，测试里塞一个 `logger=` 到调用点是无处可塞的
    （签名已被上层写成 `Callable[[CallReport], None]`）。要观测事件就传 `logger` 进工厂。
    """

    def _sink(fields: SupportsEvent | Mapping[str, object]) -> None:
        emit(event, fields, logger=logger)

    return _sink
