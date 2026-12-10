"""`period` 只有两种写法，而「本月」必须由注入的时钟翻译成具体年月。

定案 12 的落点，也是 R13 的唯一处置。决策提示里没有日期上下文（本轮不往提示里塞「今天是几号」，
那会让每一次问答的 prompt 都随日历变化，`ChatStub` 的逐字符断言立刻失去意义），所以模型要么自己
算 `YYYY-MM`——按训练截止日算错，或者按墙上时钟算对但不可测——要么写「本月」然后被下游当脏参数拒掉。
哨件 `current` 是第三条路：**语义留在模型侧，换算留在我们侧**。

三条不可让步的口径：

1. **`clock` 是必填关键字参数，没有默认值。** 写一个 `clock: Callable = utc_now` 也能跑，但它兑现的
   是「忘注入也能跑」，于是每条 `current` 用例都会在某个 1 号凌晨漂成另一个月份，红的那条看起来在测
   解析器。先例是 `workers/loop.py` 的「一轮只读一次时钟」与 `llm/streaming.py:judge_deadline`。
2. **一次调用只读一次钟。** 读两次就可能在月末 23:59 与次月 00:01 之间各取一半，产出一个既不是上月
   也不是本月的区间——而假系统照样返回数据，零报错。
3. **不做同义词归一。** 只认 `current` 一个写法。多认「本月 / this month / 当月」就是开第二条真值
   来源，审计里出现两种拼法的时刻恰恰是有人开始「按写法而不是按值」筛轨迹的时刻。报错要教的是
   **格式**——`ToolArgumentError` 的处置是回灌让模型改，那它必须把怎么改说明白。

**校验位置要说准**（定案 12 最后一句）：`ToolSpec.select` 白名单里只有 `type` 与 `enum`、**没有
`pattern`**（`tool.py:_normalized_property`），所以 `YYYY-MM` 的形状闸住在这里，不在 schema 里。
`enum` 也不能代用——它是有限取值集合，而月份有 12 万种合法值。读 `expense.py` 的人若以为 select
已经挡过格式，就会把这里的正则当重复代码删掉。

时区口径：时钟给什么就取什么，本模块不做换算。生产装配点应注入 UTC 时钟（与 `TimestampMixin`、
`docker-compose.yml` 的 `--default-time-zone=+00:00` 同一取向）；若日后报销口径改为「业务时区的自然
月」，那是**新增一个 clock 装配点**而不是在本函数里加偏移量——后者会让同一个 `current` 在两个租户
解析成两个月份而审计串完全相同。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from ..tool import ToolArgumentError

__all__ = ["CURRENT_SENTINEL", "Period", "parse_period"]

#: 具体月份的形状。未补零的 `2026-1` 不认：它与 `2026-01` 是同一个月的两种写法，
#: 而 mock 的键与审计的串都按这一个形状建，两种写法会让「查了哪个月」分成两栏统计。
_PERIOD_PATTERN = re.compile(r"\d{4}-\d{2}")

#: 哨件。唯一被允许的「相对时间」写法（定案 12）。
CURRENT_SENTINEL = "current"

#: 报错文本同时也是给模型看的第二次机会，因此两个合法写法逐字出现。
_FORMAT_HINT = "period 须是 `YYYY-MM`（如 `2026-12`）或哨件 `current` 表示本月"

_YEAR_MIN = 1000
_YEAR_MAX = 9999


@dataclass(frozen=True, slots=True)
class Period:
    """一个自然月。`slots` + `frozen`：它会被塞进 `ToolInvocation.arguments` 再进审计，
    可变对象同时活在「执行时的参数」与「轨迹里的参数」两处，改一次就让两份读数分叉。
    """

    year: int
    month: int

    def __post_init__(self) -> None:
        """构造期挡越界，否则解析器就是唯一防线。

        绕过 `parse_period` 直接 `Period(2026, 13)`（⑤ 的装配点，或日后真网关把上游返回值
        直接塞进来）会造出一个渲染成 `2026-13` 的键：它在 mock 里未命中，在真库里可能命中
        一个不存在的分区，两边都不报错，用户读到「这个月没有报销记录」。

        `bool` 单独挡：`isinstance(True, int)` 为真，不挡就会得到 `Period(True, True)` 即
        `0001-01`——一个合法而完全错误的月份（`tool.py` 口径 2 同一处坑）。
        """
        for name, value, low, high in (
            ("年", self.year, _YEAR_MIN, _YEAR_MAX),
            ("月", self.month, 1, 12),
        ):
            if isinstance(value, bool) or not isinstance(value, int):
                msg = f"{name}份不是整数，收到 {type(value).__name__}"
                raise ValueError(msg)
            if not low <= value <= high:
                msg = f"{name}份越界：{value}——{name}须在 {low}..{high} 之间"
                raise ValueError(msg)

    def as_string(self) -> str:
        """渲染回解析时认的那个字面形状。

        补零写在**这里**而不是各调用点手写 f-string：两侧各写一遍格式化（`f"{y}-{m}"` 与本方法）的
        后果是「写进去 2026-1、查回来按 2026-01 找不到」，而那在假系统里表现为「这个月没数据」，
        不是「键对不上」。
        """
        return f"{self.year:04d}-{self.month:02d}"


def parse_period(value: object, *, clock: Callable[[], datetime]) -> Period:
    """把 `period` 参数解析成一个具体月份。

    收 `object` 而不是 `str`：它的输入来自模型回的工具调用参数（`toolcall.py` 已保证是映射，
    但值可以是任何 JSON 形状）。不挡的话 `value.strip()` 先抛裸 `AttributeError`——那既不是
    `ToolArgumentError` 这一族（⑤ 的节点接不住，最后穿成 500），也会把「模型回了个整数」记成
    一次我们的编程错误而不是一次可回灌的参数错误。
    """
    if not isinstance(value, str):
        raise ToolArgumentError(f"{_FORMAT_HINT}，收到 {type(value).__name__}")
    text = value.strip()
    if text == CURRENT_SENTINEL:
        moment = clock()  # 恰好一次：读两次就可能在月末与次月之间各取一半
        year, month = moment.year, moment.month
    elif _PERIOD_PATTERN.fullmatch(text):
        # 具体月份与「现在几点」无关，一次都不该读钟：读了也不是错答案，但它让一个本该纯函数的
        # 解析器依赖墙上时钟，于是同一条用例在不同月份给出不同的调用序列。
        year, month = int(text[:4]), int(text[5:7])
    else:
        raise ToolArgumentError(_FORMAT_HINT)
    try:
        return Period(year, month)
    except ValueError as exc:
        # 形状对但取值越界（`2026-13`）：仍然报 `ToolArgumentError` 并带格式提示。
        # 放它穿出去就是一次裸 ValueError，节点接不住，用户侧是 500。
        raise ToolArgumentError(f"{_FORMAT_HINT}（{exc}）") from exc
