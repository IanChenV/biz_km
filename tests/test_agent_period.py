"""`period` 的取值只有两种形状，而「本月」必须由**注入的时钟**翻译成具体年月。

这一层要挡的静默失败是 R13：决策提示里没有日期上下文，模型要么自己算 `YYYY-MM`（算错或
随日历漂移），要么写「本月」然后被下游当脏参数拒掉。定案 12 的解法是加一个哨件 `current`，
由工具执行时的时钟解析——但哨件一旦被解析，**审计里就必须记解析后的具体月份**，
否则轨迹说的是「他查了本月」，而本月在两个月后是另一个东西。

三条会被写歪的口径，各对应一组用例：

1. **时钟只读一次。** 两次读钟跨月切分（月末 23:59 起、次月 00:01 结）会产出一个
   既不是上月也不是本月的区间，而假系统里它照样返回数据。
2. **不做同义词归一。** 「本月 / this month / 当月」多认一个写法就是第二条真值来源，
   而报错要教的是**格式**，模型下一轮照着改就对了。
3. **`clock` 没有默认值。** 给一个 `clock=utc_now` 等于留下「忘注入也能跑」的形状，
   测试会在每月 1 号漂成空结果——那条用例看起来是在测工具，实际在测日历。
"""

from __future__ import annotations

import datetime as dt
from dataclasses import FrozenInstanceError

import pytest

from kb.services.agent.tool import ToolArgumentError
from kb.services.agent.tools.period import Period, parse_period


class _CountingClock:
    """可数的时钟：断「读了几次」而不是「读到的值对不对」。"""

    def __init__(self, moments: tuple[dt.datetime, ...]) -> None:
        self._moments = moments
        self.reads = 0

    def __call__(self) -> dt.datetime:
        moment = self._moments[min(self.reads, len(self._moments) - 1)]
        self.reads += 1
        return moment


def _explicit(month: str) -> Period:
    return parse_period(month, clock=lambda: dt.datetime(2026, 12, 10, 23, 59))


def test_a_literal_month_never_reads_the_clock() -> None:
    """钉死的具体月份与「现在几点」无关，读钟一次都不该发生。

    读了也不是错答案，但它是 R13 的另一半：一个本该纯函数的解析器突然依赖墙上时钟，
    于是同一条用例在不同月份给出不同的调用序列，替身里的 `reads` 就成了 flaky 的来源。
    """
    clock = _CountingClock((dt.datetime(2026, 12, 10),))

    assert parse_period("2026-11", clock=clock) == Period(2026, 11)
    assert clock.reads == 0


def test_the_sentinel_is_resolved_by_exactly_one_clock_read() -> None:
    """用例 9：`current` 解析成具体年月，且**只读一次钟**。

    断的是读取次数而不是返回值——「读两次但值相同」的用例在 11 月 30 日与 12 月 1 日之间
    跑会给出两个不同的月份，而本仓的月末正是报销数据最容易被切成两段的时刻。
    """
    clock = _CountingClock((dt.datetime(2026, 12, 10, 23, 59, 59), dt.datetime(2027, 1, 1)))

    period = parse_period("current", clock=clock)

    assert period == Period(2026, 12)
    assert clock.reads == 1
    assert period.as_string() == "2026-12"


def test_surrounding_blank_is_tolerated_but_the_spelling_is_not() -> None:
    """首尾空白是传输噪声，大小写与同义词是**另一种写法**。

    前者容忍不引入第二个真值来源（`strip()` 是唯一的规范化）；后者一旦容忍，
    `Current` 与 `current` 就成了同一哨件的两种拼法，而审计里出现两种拼法的时刻恰恰是
    有人开始「按写法而不是按值」筛轨迹的时刻。
    """
    clock = _CountingClock((dt.datetime(2026, 12, 10),))

    assert parse_period("  current  ", clock=clock) == Period(2026, 12)
    for variant in ("Current", "CURRENT", "current month", "cur", ""):
        with pytest.raises(ToolArgumentError):
            parse_period(variant, clock=clock)
    # 被拒的写法连钟都不该碰：认了错拼法又顺手读一次钟，报错就变成「有副作用的拒绝」。
    assert clock.reads == 1


@pytest.mark.parametrize(
    "value",
    [
        "本月",
        "当月",
        "this month",
        "last month",
        "2026-1",  # 未补零：与 2026-01 是同一个月的两种写法，正是「按写法筛轨迹」的源头
        "26-12",
        "2026-13",
        "2026-00",
        "2026-12-10",  # 精确到日会被读成「查这一天」，而本工具只有月口径
        "2026/12",
        "202612",
        "0000-01",
    ],
)
def test_any_other_shape_is_rejected_with_a_message_that_teaches_the_format(value: str) -> None:
    """报错要点名两个合法写法——回灌的话术就是模型的第二次机会。

    只说「格式不对」的下场是模型第二轮换一个同样不对的写法：`parse_period` 是
    `ToolArgumentError` 一族（不是 5xx），它的处置是「让模型改」，那它必须把怎么改说明白。
    """
    with pytest.raises(ToolArgumentError, match=r"YYYY-MM.*current|current.*YYYY-MM"):
        parse_period(value, clock=lambda: dt.datetime(2026, 12, 10))


@pytest.mark.parametrize("value", [None, 202612, 7, ["2026-12"], dt.date(2026, 12, 1)])
def test_a_non_string_is_rejected_before_any_parsing(value: object) -> None:
    """非字符串在 `str` 运算**之前**拒。

    不挡的话 `value.strip()` 先抛裸 `AttributeError`——那既不是 `ToolArgumentError` 这一族
    （节点接不住，最后穿成 500），也会把「模型回了个整数」记成一次我们的编程错误。
    """
    with pytest.raises(ToolArgumentError, match="YYYY-MM"):
        parse_period(value, clock=lambda: dt.datetime(2026, 12, 10))  # type: ignore[arg-type]


def test_the_clock_is_a_required_argument() -> None:
    """`clock` 没有默认值（定案 12 第 1 条）。

    写成 `clock: Callable = utc_now` 也能跑，但它兑现的是「忘注入也能跑」——本文件每一条
    `current` 用例都会在某个 1 号凌晨漂成另一个月份，而红的那条用例看起来在测解析器。
    """
    with pytest.raises(TypeError, match="clock"):
        parse_period("current")  # type: ignore[call-arg]


def test_a_period_renders_back_into_the_literal_shape_it_parsed() -> None:
    """解析与渲染必须互逆：审计与 mock 的键都用同一个串。

    两侧各写一遍格式化（`f"{y}-{m}"` 与 `f"{y:04d}-{m:02d}"`）的后果是「写进去 2026-1、
    查回来按 2026-01 找不到」，那在假系统里表现为「这个月没数据」而不是「键对不上」。
    """
    assert _explicit("2026-01").as_string() == "2026-01"
    assert _explicit("2026-12").as_string() == "2026-12"


def test_a_period_cannot_be_built_outside_the_supported_range() -> None:
    """构造期挡越界月，否则解析器是唯一防线。

    绕过 `parse_period` 直接 `Period(2026, 13)`（⑤ 的装配点、或日后一个真网关把上游返回值
    直接塞进来）会造出一个渲染成 `2026-13` 的键——它在 mock 里未命中，在真库里可能命中
    一个不存在的分区，两边都不报错。
    """
    with pytest.raises(ValueError, match="月"):
        Period(2026, 13)
    with pytest.raises(ValueError, match="年"):
        Period(999, 12)
    with pytest.raises(ValueError, match="月"):
        Period(2026, 0)

    assert Period(2026, 12).month == 12


def test_a_period_rejects_a_non_integer_bound_not_only_an_out_of_range_one() -> None:
    """越界与「根本不是整数」是两道闸，后一道今天只有这里在打。

    `bool` 必须单独挡：`isinstance(True, int)` 为真，放过就得到 `Period(True, True)`，
    渲染成 `0001-01`——一个**合法而完全错误**的月份。`parse_period` 永远产不出这些形状
    （正则已保证四位数字 + 两位数字），所以这条只能绕过解析器直接构造，与 `tool.py` 口径 2
    是同处坑的两个入口。报错串带类型名而不带取值：`bool` 与 `None` 都是运维要看的线索，
    真取值在月份上没有诊断价值。
    """
    for value in (True, False, "2026", 2026.0, None):
        with pytest.raises(ValueError, match="年份不是整数"):
            Period(value, 12)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="月份不是整数"):
            Period(2026, value)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="bool"):
        Period(True, True)  # type: ignore[arg-type]


def test_a_period_is_immutable() -> None:
    """frozen + slots：它会被塞进 `ToolInvocation.arguments` 再进审计。

    可变对象同时活在「执行时的参数」与「轨迹记录的参数」两处，改一次就让两份读数分叉
    （同 `tool.py:ToolInvocation` 的口径）。
    """
    period = Period(2026, 12)
    with pytest.raises(FrozenInstanceError):
        period.month = 1  # type: ignore[misc]
