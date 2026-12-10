"""事实段的共用件：**判定行在前**的容器、**能当记录主语**的名字、**行记号**那一套词汇。

`expense.py` 与 `order.py` 产出的事实形状相同（若干判定行 + 若干明细行），而 ⑤ 的
`agent_facts_max_chars` 是按「从尾部按行丢」工作的（定案 14）。那个闸依赖两条前提，
都必须住在**一个**表达处：

1. **判定行排在明细行之前**（用例 12 的正向半边）。顺序写反不是报错，是一条**完整但没有结论**
   的事实段——用户看不出被截过，运维看不出该调哪个旋钮。
2. **一条事实恰好是一行**。含换行的类别名会把一条记录劈成两条，而两条各自看起来都完整，
   「按行丢」就此变成「丢半条」。

第 2 条的判据刻意取 `splitlines()`：Python 认十种行分隔符（U+000A、U+000D、U+000B、
U+000C、U+001C-001E、U+0085、U+2028、U+2029），而我们的渲染只发 U+000A。解析层就在这条上
踩过坑（markdown 的切行口径与 `splitlines()` 差六种，结果是该报的丢字告警一条都不发），
所以十种逐个钉一遍——只测换行符那一档，挡不住有人把判据「简化」成「含 U+000A 才算」。

还有一条与 `tool.py:_as_tuple` 同族的形状：`str` 也是 `Sequence`，所以「行序列」必须**显式**
拒字符串，否则 `ToolFacts(verdict_lines="甲乙")` 过得了类型检查、`tuple()` 把它切成两个
单字符「行」，而单字符行在按行截断与按行断言下都不报错。每条负断言都配了同用例内的正对照，
因为「全拒」与「没在拒」在只看负断言时是同一个颜色。

后两组用例钉的是**记号词汇表本身**与**数据源自报的身份**（定案 11）。两个都住在 `facts.py`
是因为三个工具共用：`【来源】` 出现的次数正是模型与 ⑤ 数到的证据条数，所以「谁能发出一个记号」
与「登记表与公开记号是否同步」只能有一处定义；`simulated` 的判据若两个工具各写一份同义四行，
迟早漂移成一严一松，而放过 `"no"` 与放过 `None` 是两个相反方向的错（前者让看板永久脏，后者让
假数据被当成真数据）。去毒那条钉的是**反方向**的假绿：换了括号而去毒还折老括号，登记表看起来
仍然「条条在册」。
"""

from __future__ import annotations

import dataclasses

import pytest

from kb.services.agent.tools import facts as facts_module
from kb.services.agent.tools.facts import (
    MARK_CLOSE,
    MARK_OPEN,
    RECORD_MARKS,
    ToolFacts,
    require_label,
    require_simulated,
    strip_record_marks,
)

# ---------------------------------------------------------------- ToolFacts


def test_the_verdict_lines_come_before_the_detail_lines() -> None:
    """定案 14 的排序前提：`lines` 恒为判定在前。

    ⑤ 从尾部截，所以这个次序就是「超标结论最后被截」。反过来排，一次预算收紧会专门吃掉结论、
    留下一堆「已用 12.00 元，限额 1000.00 元」——那看起来是自洽的，没人会去查截断。
    """
    facts = ToolFacts(verdict_lines=("【超标】差旅|2026-12",), detail_lines=("【未超】招待",))

    assert facts.lines == ("【超标】差旅|2026-12", "【未超】招待")


def test_an_empty_verdict_still_leaves_the_detail_lines_in_place() -> None:
    """空判定段不是空事实段。

    「明细还在、结论没了」正是 `facts_dropped` 要抓的形状（③ 定的装配侧断言），而它只能在
    这里被如实交出——容器若把「判定为空」折叠成「整体为空」，那个码就永远发不出来。
    """
    facts = ToolFacts(verdict_lines=(), detail_lines=("【未超】招待",))

    assert facts.lines == ("【未超】招待",)


def test_a_facts_segment_is_frozen_and_folds_a_list_into_a_tuple() -> None:
    """`build_prompt` 与 ⑤ 的 facts 闸持有同一个实例。

    可变集合交出去等于「轨迹里的 facts」与「实际喂给模型的 facts」可以在事后分叉
    （同 `ToolResult` 的口径）。`slots` 一起钉：没有 `__dict__` 才挡得住「顺手塞个标记」。
    """
    facts = ToolFacts(verdict_lines=["甲"], detail_lines=["乙"])  # type: ignore[list-item]

    assert facts.lines == ("甲", "乙")
    assert type(facts.verdict_lines) is tuple
    with pytest.raises(dataclasses.FrozenInstanceError):
        facts.verdict_lines = ()  # type: ignore[misc]
    assert not hasattr(facts, "__dict__")


@pytest.mark.parametrize("value", ["甲乙", b"ab"])
def test_the_line_slots_refuse_a_bare_string(value: object) -> None:
    """`str` / `bytes` 也是序列——不显式拒就会被切成两个单字符「行」。

    与 `tool.py:_as_tuple` 同一处坑。切开的后果不报错：按行截断丢的是半句话，按行断言的
    期望串永远对不上，而 `audit_log.detail` 里躺着一段没人读得懂的噪声。
    正对照在下面那条：真正的行序列必须照常收下，否则「全拒」看起来也像通过。
    """
    with pytest.raises(ValueError, match="行序列"):
        ToolFacts(verdict_lines=value, detail_lines=())  # type: ignore[arg-type]


def test_a_real_line_sequence_is_kept_verbatim() -> None:
    """正对照：两条真行进去就是两条真行出来，不合并、不排序、不去空白。

    容器只做「分键定序」，做别的就会与渲染层各改一遍——`build_facts` 已经决定了每行的文本。
    """
    facts = ToolFacts(verdict_lines=(" 甲 ", "乙"), detail_lines=())

    assert facts.lines == (" 甲 ", "乙")


@pytest.mark.parametrize("value", [7, {"甲"}, None, (1, 2)])
def test_a_facts_segment_needs_a_sequence_of_lines(value: object) -> None:
    """非序列与「序列但不是行」都在构造期拒。

    放到渲染期炸出来的是 `TypeError: sequence item 0: expected str instance, int found`，
    发生在 join 那一行——一个数值形状会伪装成装配 bug，而工具已经跑完了。
    """
    with pytest.raises(ValueError, match="事实段"):
        ToolFacts(verdict_lines=value, detail_lines=())  # type: ignore[arg-type]


# ---------------------------------------------------------------- require_label


def test_surrounding_blank_is_stripped_because_the_label_is_a_sum_key() -> None:
    """返回 `strip()` 后的值不只是噪声处理：`evaluate_overruns` 按类别**键**求和。

    `" 差旅"` 与 `"差旅"` 会并成两条判定行，读者看到「两个类别各自没超」，真相是「一个类别超了」。
    归一化住在**校验**里而不是各渲染点手写 `strip()`，否则漏一处就回到两条真值来源。
    """
    assert require_label("类别", "  差旅  ") == "差旅"


def test_a_label_is_not_echoed_back_in_the_error() -> None:
    """报错只说「不是字符串」并点名类型，不回显取值。

    名字来自业务系统，那可能是抄来的一整段用户文本，而这条报错会进日志（仓库的脱敏口径）。
    """
    with pytest.raises(ValueError, match="list") as caught:
        require_label("类别", ["差旅"])

    assert "差旅" not in str(caught.value)


@pytest.mark.parametrize("value", ["", "   ", "\t\n  \x0b"])
def test_a_blank_label_is_refused(value: str) -> None:
    """空白主语必须炸在构造期。

    空类别不会让渲染报错，它会让两条行撞在一起：两条「已用 X 元」并成一行，读者无从知道那是
    几个不同名目的钱被合并计了。报错顺序也有讲究——空串在 `splitlines()` 眼里是「零行」，
    先判换行就会把「网关没回类别」说成「类别里有换行」，指向该修的那一侧。
    """
    with pytest.raises(ValueError, match="空白"):
        require_label("类别", value)


@pytest.mark.parametrize(
    "break_",
    [
        "\n",
        "\r",
        "\x0b",  # U+000B 垂直制表
        "\x0c",  # U+000C 换页
        "\x1c",
        "\x1d",
        "\x1e",
        "\x85",  # U+0085 NEL
        "\u2028",  # 行分隔符
        "\u2029",  # 段落分隔符
    ],
)
def test_every_line_the_runtime_recognises_breaks_a_record(break_: str) -> None:
    """十种行分隔符逐个钉。

    判据若被「简化」成「含 U+000A 才算」，十条里有九条当场红——那正是解析层记过的账：
    校验与下游切分口径不一致时，出错的一侧是**按行截断**，而不是写脏值的那一侧。
    """
    with pytest.raises(ValueError, match="换行"):
        require_label("类别", f"差旅{break_}招待")


def test_a_label_carrying_the_field_separator_would_split_the_record() -> None:
    """主语不许带 `|`——它是**一行记录内部**的字段分隔符（换行管的是行与行）。

    `【超标】差旅|招待：…` 读起来像「类别叫差旅、后面那个字段叫招待」，而实际是一个叫
    「差旅|招待」的类别。按 `|` 切字段的下游（⑥ 的逐字符断言、将来的对账脚本）会拿到三个字段
    而不是两个，且不报错。普通标点照常收下：`A-B`、`差旅：市内` 都是合法名字，
    拒到那一档就是把网关的返回值全判成违约。
    """
    assert require_label("类别", "A-B") == "A-B"
    with pytest.raises(ValueError, match="分隔符"):
        require_label("类别", "差旅|招待")


def test_a_trailing_break_is_noise_but_an_inner_one_is_a_split() -> None:
    """首尾的换行与首尾空格同判（`strip()` 先跑），**行中间**的才是把记录劈开的那一个。

    少这一条，上面的用例就分不清「拒换行」与「拒任何含空白字符的名字」——后者会把网关
    顺手带的尾随换行变成一次工具失败，而那是传输噪声、不是形状违约。
    """
    assert require_label("类别", "差旅\n") == "差旅"


def test_a_label_carrying_either_record_bracket_doubles_the_record() -> None:
    """主语不许带记号括号——`|` 切的是**字段**，`【】` 切的是**记录**（第 4 条判据）。

    网关回的类别名若自带 `【超标】`，`build_facts` 再前置一次，一条记录就在文本里长成两条，
    而 `【超标】` 的行数正是模型与 ⑤ 数到的结论条数。**两侧都要查**：只挡开括号，`甲】` 与相邻
    字段里的 `【乙` 拼在一起照样是一个记号，而那条记录看起来完整。
    正对照：半角 `[]` 不在记号词汇表里（去毒把全角折成半角，⑤ 与用例都不按它数行），照常收下。
    """
    assert require_label("类别", "差旅[重要]") == "差旅[重要]"

    for value in ("【超标】差旅", "差旅【招待", "差旅】招待", "甲】乙【丙"):
        with pytest.raises(ValueError, match="行记号括号") as caught:
            require_label("类别", value)
        assert value not in str(caught.value)  # 报错不回显主语（可能是抄来的一段用户文本）


# ---------------------------------------------------------- require_simulated


@pytest.mark.parametrize("value", ["no", "false", "0", 1, 0, None, [True]])
def test_the_self_reported_identity_has_to_be_a_real_bool(value: object) -> None:
    """定案 11 的判据是**类型**，不是真假——两个方向各有坏法，`if value:` 一个都挡不住。

    放过 `"no"`（真网关用字符串自报「我不是假的」）→ 它是 truthy，每条答案继续带
    `business_data_simulated`，降级看板从此永久脏；放过 `None`（mock 忘了填字段）→ 假数据被
    当成真数据，正是 R11 要挡的那一侧。报错点名类型而不回显取值。
    """
    with pytest.raises(ValueError, match="布尔") as caught:
        require_simulated("ExpenseSnapshot", value)

    # 报错点名的是**类型**：读数的人要知道网关填了个什么形状，而不是又拿到一份值。
    # `isinstance(value, bool)` 被写成 `if not value: raise` 时，`1` 这一格会先红在这里。
    assert type(value).__name__ in str(caught.value)
    if isinstance(value, str):
        assert value not in str(caught.value)  # 字符串自报的值不进报错（仓库的脱敏口径）


@pytest.mark.parametrize("value", [True, False])
def test_a_real_bool_is_handed_back_unchanged(value: bool) -> None:
    """正对照：`False` 也照样收下，且**原值返回**。

    只测拒的那几条，测不出「判据被写成 `if not value: raise`」——那会让 `False` 也炸，
    于是真网关接上后构造期就红，看起来像协议写错了。
    """
    assert require_simulated("OrderSnapshot", value) is value


# ---------------------------------------------------------------- 记号登记表


def test_the_registry_lists_exactly_the_marks_the_tools_can_emit() -> None:
    """`RECORD_MARKS` 必须与**公开出去的**记号一一同号：不漏登记、也不留旧记号。

    那张表只给用例读（生产代码不按它过滤任何东西），所以它唯一的用处就是「测试读到的清单 ==
    工具发得出的清单」。漏一个 → 那条去毒用例以为全验过了；多一个（记号被删而表没清）→ 用例
    在断一个没人发得出来的串，绿得没有意义。`MARK_OPEN` / `MARK_CLOSE` 是**括号本身**，
    不是记号，因此不算进来——这条把「括号」与「用括号包好的记号」的区别写成断言。
    """
    published = {
        name: getattr(facts_module, name)
        for name in facts_module.__all__
        if name.startswith("MARK_") and name not in {"MARK_OPEN", "MARK_CLOSE"}
    }

    assert set(published.values()) == set(RECORD_MARKS)
    assert len(RECORD_MARKS) == len(published)  # 登记表不重（同一串登记两次）
    assert MARK_OPEN not in published.values()


@pytest.mark.parametrize("mark", RECORD_MARKS)
def test_a_registered_mark_cannot_survive_the_sanitiser(mark: str) -> None:
    """每个发得出的记号过一遍去毒都不再是记号，且**一个字符都不丢**。

    去毒按括号对而不按名字表，所以「新记号忘了登记于是没人去毒」这一支本不存在；这条钉的是
    **反方向**：哪天换了括号（`【】` → `《》`）而去毒还只折老括号，登记表就会「条条在册、折得
    一个不剩」地假绿——那一格正是「凭空多出一条证据」。第二组断言挡的是另一种改法：把替换写成
    删除，那会改写用户正文（`【重要】通知` 是库里正常的中文排版）。
    """
    neutral = strip_record_marks(f"{mark}通知")

    assert MARK_OPEN not in neutral
    assert MARK_CLOSE not in neutral
    assert len(neutral) == len(f"{mark}通知")  # 替换不是删除
    assert neutral == f"[{mark[len(MARK_OPEN) : -len(MARK_CLOSE)]}]通知"
