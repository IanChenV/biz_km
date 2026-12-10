"""金额只有一个单位：整数分。渲染成「元」也必须走整数运算。

定案 9 的落点。用整数分而不是 float，理由不是精度洁癖——`0.1 + 0.2 != 0.3` 会直接改变
「有没有超标」的结论，而本仓的确定性口径一直是「纯整数运算」（`chunking` 的估算器同取向）。

但选对内部表示只挡住了一半：**`cents / 100` 会把浮点从呈现层再请回来**。它是 float 除法，
`128855 / 100` 得 `1288.5500000000001`，格式化成两位小数又变回 `1288.55`——于是「恰好等于
限额」这一档在渲染前被比过一次、在渲染后被用户比过一次，两边不完全等价。所以这里只有
`//` 与 `%`，并且 `format_cents` 是**全仓唯一**把分写成人能读的串的地方：各处自己
`f"{cents / 100:.2f}"` 迟早出现一处「四舍五入到一角」的漂移。

三条判据各挡一种坏形状：

1. **非整数分拒**（`128855.5`）：那已经不是「分」了，接受它等于承认还有一个更细的单位。
2. **负数拒**：`-150 // 100` 是 `-2`（向下取整），`-150 % 100` 是 `50`，拼出 `-2.50 元`——
   一个**看起来合理但错了**的串。台账与超限都非负，走到这里的负值只能是上游撒谎或我们
   算错，宁可炸。
3. **`bool` 先挡**：`isinstance(True, int)` 为真，不挡就会渲染出 `0.01 元`
   （`tool.py` 口径 2、`acl/principals.py` 同一处坑）。

`require_cents` 是判据本身，`format_cents` 是它的**渲染**面——方向是刻意反过来的：
校验先落地、渲染调用它，「存下来的值」与「写出来的值」就不可能各判各的。反方向（校验调用渲染
再解析回来）既能跑又难读，而「两处各写一遍 `isinstance` 链」才是真会发生的漂移：迟早出现
「渲染层接受整值 float、判定层不接受」，形状是同一条记录算得出超标、写出来炸。

校验也不能退化成调用点各自的 `int(value)`：那只问「能不能转成 int」，不问「这像不像一笔钱」——
`int(True)` 安静地给出 `1`，一笔 0.01 元的报销就是这么凭空出现的。
"""

from __future__ import annotations

__all__ = ["format_cents", "require_cents"]


def require_cents(value: object) -> int:
    """校验「这是一笔分」，并折成真正的 `int`。

    收 `object`：它的输入来自网关（第三方实现），而「接住任何形状再自己判」比在签名上写
    `int` 然后被一个 `Decimal` 顶出裸 `TypeError` 更负责——这里的报错点名收到的类型，
    直接说出该改哪一侧。允许 `x.0` 这种整值 float 是给真网关留的余地（有些 SDK 把
    `amount_cents` 回成 float），它与整数分支**换算后逐字符相同**。

    折成 `int` 是**必需**的一步，不是顺手：留下那个 float，同类别一求和就回到浮点，
    而定案 9 选整数分白的正是这件事。
    """
    if isinstance(value, bool):
        msg = "金额不是可分单位的数值，收到的是布尔值 bool"
        raise ValueError(msg)
    number: int
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and value.is_integer():
        number = int(value)
    else:
        shown = "float" if isinstance(value, float) else type(value).__name__
        msg = f"金额不是可分单位的整数值，收到的是 {shown}"
        raise ValueError(msg)
    if number < 0:
        # 不回显那个数（与 `facts.py:require_label` 同一句理由）：它来自业务系统，是一段真实的
        # 金额，而这条报错会进日志。「为负」这个形状已经足够指出该修的那一侧。
        msg = "金额为负：台账与超限都不该出现负数，这里拒绝向下取整的错误渲染"
        raise ValueError(msg)
    return number


def format_cents(value: object) -> str:
    """整数分 → `1288.55 元`。**只有 `//` 与 `%`**。

    判据整条交给 `require_cents`：本函数不做任何形状判断，所以它与校验面之间不存在
    「两套判据」这个漂移面。留在这里的只有排版——`{cents % 100:02d}` 的补零少了就是一个
    被切掉一位的分（`0.5 元` 读起来像五角钱）。
    """
    number = require_cents(value)
    return f"{number // 100}.{number % 100:02d} 元"
