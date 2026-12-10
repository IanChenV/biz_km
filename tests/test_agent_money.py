"""金额渲染逐字符断言——挡 `/100` 的浮点从呈现层溜进结论。

用例 8。定案 9 选了整数分，但选对内部表示只挡住一半：`cents / 100` 是 float 除法，
`128855 / 100` 得 `1288.5500000000001`。格式化到两位小数又把它抹平，于是这个变异**不会**改变
用户看到的字符串——它会改变的是「谁去比这两个数」。今天超标判定在整数域里做（`evaluate_overruns`），
渲染只负责呈现；但如果哪天有人在渲染之后又拿那个串反解出 float 来比较，被污染的恰是
「超标 1 分」这一档。所以这里的断言写成**字面量**而不是 `f"{cents / 100:.2f} 元"`：
后者把被测函数和它的错误实现写成了同一个表达式，是一个自证的断言。

四条判据各挡一种坏形状：非整数分（承认还存在更细的单位）、负数（`-150 // 100` 是 `-2`，
拼出 `-2.50 元`，一个看起来合理但错了的串）、`bool`（`isinstance(True, int)` 为真，
不挡就渲染出 `0.01 元`）、以及非数值类型（报错要点名收到的类型，否则「网关回了字符串」
与「网关回了 None」在日志里长一个样）。
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from kb.services.agent.tools.money import format_cents, require_cents


@pytest.mark.parametrize(
    ("cents", "rendered"),
    [
        (128855, "1288.55 元"),  # 128855 / 100 = 1288.5500000000001——float 那条路写不出这个串
        (10000, "100.00 元"),  # 「恰好等于限额」那一档的呈现
        (10001, "100.01 元"),  # 超标 1 分：分位必须是 01 而不是 .1 或 .0
        (100, "1.00 元"),
        (5, "0.05 元"),  # 分位补零：`{cents % 100}` 不补零会渲染成 `0.5 元`
        (50, "0.50 元"),
        (0, "0.00 元"),
        (999999999, "9999999.99 元"),
    ],
)
def test_cents_render_as_two_decimal_yuan_without_touching_floats(
    cents: int, rendered: str
) -> None:
    assert format_cents(cents) == rendered


def test_an_integral_float_renders_identically_to_the_integer() -> None:
    """允许 `x.0`，但**逐字符**等于整数分支。

    有些 SDK 把 `amount_cents` 回成 float；拒掉它会把一次可用的数据变成一次工具失败。放行它的
    代价是必须证明两条分支同一个串——否则「float 那条多走一次格式化」就是漂移的藏身处。
    """
    assert format_cents(128855.0) == format_cents(128855) == "1288.55 元"


@pytest.mark.parametrize("value", [128855.5, 0.5, 1.005])
def test_a_fraction_of_a_cent_is_refused(value: float) -> None:
    """非整数分不是「四舍五入一下」，是承认还存在一个更细的单位。

    取整的方向决定结论：`128855.5` 向下是 `1288.55`、向上是 `1288.56`，而「超标 1 分」这一档
    两种取法给出相反的答案。既然定案 9 说单位是分，落在分之外就是上游违约。
    """
    with pytest.raises(ValueError, match="float"):
        format_cents(value)


@pytest.mark.parametrize("value", [-1, -150, -128855])
def test_a_negative_amount_is_refused_rather_than_rounded_wrong(value: int) -> None:
    """负数在这里是**炸**而不是渲染。

    `-150 // 100` 是 `-2`（向下取整），`-150 % 100` 是 `50`，两个分支拼出 `-2.50 元`——
    而真值是 `-1.50 元`。台账与超限额度都非负，走到这里的负值只能是上游撒谎或我们算错，
    渲染出一个「看起来合理但错了」的串比拒绝更坏（负数本身该不该进台账属真网关接入时的问题，
    本轮不预先设计一个没人消费的冲抵形状）。
    """
    with pytest.raises(ValueError, match="负"):
        format_cents(value)


def test_a_bool_is_not_an_amount() -> None:
    """`isinstance(True, int)` 为真——不挡就会渲染出 `0.01 元`。

    与 `tool.py` 口径 2、`acl/principals.py` 同一处坑。报错文本点名 bool 而不是「整数」，
    因为 `True` 确实是个 int，只说「不是整数值」会把排查方向指到类型系统之外。
    """
    with pytest.raises(ValueError, match="布尔"):
        format_cents(True)
    with pytest.raises(ValueError, match="布尔"):
        format_cents(False)


@pytest.mark.parametrize("value", [None, "128855", [128855], 128855 + 0j, object()])
def test_a_non_numeric_shape_names_the_type_it_received(value: object) -> None:
    """报错要说清收到的是什么。

    「网关回了字符串」与「网关回了 None」是两种完全不同的修复（前者是字段名错，后者是没命中），
    一个笼统的「金额无效」会把两者都推回去重跑，而两种都不是一次重跑能好的。
    """
    with pytest.raises(ValueError, match="金额"):
        format_cents(value)


def test_a_decimal_string_is_not_parsed_as_a_number() -> None:
    """`Decimal("1288.55")` 也不认：那是「元」不是「分」，静默接受等于把单位判给类型推断。

    收 `object` 是为了**报错更准**，不是为了更宽。放行 `Decimal` 的下场是有人拿元为单位的
    `Decimal` 传进来，得到 `12.89 元`——一个差 100 倍的答案。
    """
    from decimal import Decimal

    with pytest.raises(ValueError, match="Decimal"):
        format_cents(Decimal("128855"))


# ---------------------------------------------------------------- 取值面（require_cents）


def _accepted_by(func: Callable[[object], object], value: object) -> bool:
    """这个函数收这个值吗（只关心放不放行，不关心返回什么）。"""
    try:
        func(value)
    except ValueError:
        return False
    return True


def test_require_cents_folds_an_integral_float_into_a_real_int() -> None:
    """折成 `int` 是**必需**的第二步，不是顺手。

    `format_cents` 判形状、允许 `128855.0`（真网关这么回，拒掉会把可用数据变成工具失败）。
    留着那个 float 存进值对象，同类别一求和就回到浮点——而定案 9 选整数分白的正是这件事。
    所以这里断的是**类型**而不只是相等：`128855.0 == 128855` 为真，只比值的用例对 float 全绿。
    """
    folded = require_cents(128855.0)

    assert folded == 128855
    assert type(folded) is int


def test_require_cents_passes_an_integer_through_unchanged() -> None:
    """整数分支是恒等：校验不该把它变成 float（`int + 0.0` 那种污染就是从这来的）。"""
    folded = require_cents(10_001)

    assert folded == 10_001
    assert type(folded) is int


@pytest.mark.parametrize("value", [True, False])
def test_require_cents_does_not_read_a_bool_as_one_cent(value: object) -> None:
    """`int(True)` 安静地给出 `1`——调用点自己 `int(value)` 就是这么凭空造出一笔 0.01 元。

    这正是「校验与渲染共用同一套判据」的实际收益：`format_cents` 已经为同一形状写了「布尔」
    那句报错，取值面不必再决定一次「bool 算不算数值」。
    """
    with pytest.raises(ValueError, match="布尔"):
        require_cents(value)


@pytest.mark.parametrize(
    "value",
    [
        128855,
        0,
        128855.0,
        128855.5,
        -150,
        True,
        None,
        "128855",
        [128855],
        128855 + 0j,
        object(),
    ],
)
def test_the_two_faces_share_exactly_one_criterion(value: object) -> None:
    """**反漂移用例**：校验面与渲染面对每个取值必须同判。

    今天这件事**由构造保证**——`format_cents` 的第一行就是 `require_cents(value)`，没有第二条
    判据可分叉。这条用例钉的是「别把它改回两条独立的 `isinstance` 链」：那样迟早出现
    「渲染层接受整值 float、判定层不接受」，形状是同一条记录算得出超标、写出来炸，
    而报错发生在最不像成因的那一侧。
    这里不断具体文案，只断「要么都过、要么都拒」，所以判据本身改了（比如日后放行 `Decimal`）
    它照样绿；它挡的是**两条独立判据漂移**，不是某个取值。
    """
    assert _accepted_by(format_cents, value) is _accepted_by(require_cents, value)
