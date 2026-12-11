"""留痕与账目：`summarize_arguments` 的三档、`ToolTrace` 的构造闸、`AgentOutcome` 的稠密步序。

`ledger.py` 与 `AgentOutcome.trace` 都只消费这里产出的形状，所以**脱敏发生在构造点**这件事
是本文件的核心：不是「写审计行之前记得遮一下」，而是「能拿到 `ToolTrace` 的人拿不到未遮的」。
若类型定义住在状态层或审计层，两侧就要各自决定一次「这个值能不能记」，而「一处忘了」在类型上
完全合法（`outcome.py` 模块 docstring 的那条不变式）。

`column_values()` 那条是「组合而非扩字段」的验收点：agent 路径与 `answer()` 路径交出的列字典
必须逐键相同——`trace` / `tool_calls_used` / `steps` 今天没有对应的列，摊平进来会让
`PRODUCED_COLUMNS` 那份对齐用例失去意义。
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

import pytest

from kb.services.agent.outcome import (
    SUMMARIZE_MAX_CHARS,
    AgentOutcome,
    ToolTrace,
    summarize_arguments,
)
from kb.services.generation.outcome import PRODUCED_COLUMNS, AnswerOutcome


def _trace(step: int = 1, **overrides: Any) -> ToolTrace:
    values: dict[str, Any] = {"step": step, "call_id": f"call-{step}", "tool": "kb_search"}
    values.update(overrides)
    return ToolTrace(**values)


# ---------------------------------------------------------------- 1. 三档取值


def test_a_coordinate_value_survives_verbatim() -> None:
    """定案 12：`period` 解析后的 `2026-12` 必须逐字进审计。

    两个月后没人能从一条记着 `current` 的行反推出查的是哪个月。`order_id` 同判——它是被查对象的
    标识而不是内容。字符类里的短横正是为这两个形状留的。
    """
    summarized = summarize_arguments({"period": "2026-12", "order_id": "ORD-1"})

    assert summarized == {"period": "2026-12", "order_id": "ORD-1"}


def test_a_question_never_survives_the_character_class() -> None:
    """`kb_search` 的 `query` 是用户问题的变体，整族被遮掉——「含空白」是它的可执行读法。

    按参数名建豁免名单（`if key != "query"`）更短也更坏：新工具的 `keyword` / `text` /
    `question` 一律漏网，而 `summarize_arguments` 与 `ledger.py` 分处两层，改一处漏一处。
    汉字与标点同样落在类外，所以「一句纯中文、无空白的短问题」也遮得住——这一点是字符类的
    性质，不是命名约定。
    """
    summarized = summarize_arguments({"query": "差旅报销标准"})

    assert summarized == {"query": "<masked:6 chars>"}
    assert "差旅报销标准" not in str(summarized)


def test_the_length_bound_is_inclusive() -> None:
    """边界成对：恰好 `SUMMARIZE_MAX_CHARS` 个字符留下，多一个就遮。

    只测一侧测不出 `<` 与 `<=` 写反（`test_config.py::_CONSTRAINED_PAIRS` 同一 doctrine）。
    上界存在的意义是「一个 500 字的串塞进 detail」——`audit_log.detail` 是 JSON 列，
    它没有列宽护栏，只有这个正则。
    """
    at_cap = "a" * SUMMARIZE_MAX_CHARS
    over_cap = "a" * (SUMMARIZE_MAX_CHARS + 1)

    assert summarize_arguments({"v": at_cap}) == {"v": at_cap}
    assert summarize_arguments({"v": over_cap}) == {
        "v": f"<masked:{SUMMARIZE_MAX_CHARS + 1} chars>"
    }


@pytest.mark.parametrize(
    "value",
    ["a b", "a.b", "a\nb", "报销", "a/b", "", "差旅", "ORD 1"],
)
def test_anything_outside_the_class_is_masked_not_trimmed(value: str) -> None:
    """八个取值各挡一种「看着无害」的放宽：空白、点、换行、汉字、斜杠、空、纯中文、含空白的 id。

    断的是**遮**而不是**截**：`value[:32]` 那种写法能挡住长度却把前 32 个字符原样送进审计，
    而一句中文问题被截出来的头几个字仍然是那句问题。
    """
    summarized = summarize_arguments({"v": value})

    assert summarized["v"].startswith("<masked:")
    if value:
        assert value not in str(summarized)


def test_integers_are_kept_as_objects_and_bools_as_bools() -> None:
    """存**对象本身**而不是 `int(value)`：`True` 进 JSON 列要是 `true`，不能被读成一个数量。

    `bool` 是 `int` 子类，所以它与整数走同一支——这一档今天没有生产调用者（三个工具的已解析
    入参里没有布尔），它是为「加一个计数或旗标类参数」留的，写在用例里而不是只写在 docstring
    里的理由是：下一位加参数的人会先抄最近的分支。
    """
    summarized = summarize_arguments({"top_k": 5, "include_draft": True})

    assert summarized == {"top_k": 5, "include_draft": True}
    assert summarized["include_draft"] is True


@pytest.mark.parametrize("value", [None, 1.5, ["a"], {"a": 1}, ()])
def test_opaque_values_all_render_the_same_way(value: object) -> None:
    """容器、`None`、`float` 一律 `<masked:opaque>`，为的是**渲染稳定**而不是怕泄漏。

    把 `None` 记成 `None` 会让「没传这个键」与「传了空值」在 detail 里同形——那正是
    `order.py` 只回写实际用到的那个键要挡的形状。一个 `float` 出现在这里说明有人绕过了
    `money.require_cents`（定案 9 把金额钉成整数分），遮掉它是让它进不了账目而不是进得了带噪声。
    """
    assert summarize_arguments({"v": value}) == {"v": "<masked:opaque>"}


def test_the_summary_is_a_plain_writable_dict() -> None:
    """返回值是普通 `dict`：它要进 SQLAlchemy 的 JSON 列，而 proxy 的编码行为不归本层担保。

    正对照挡「顺手改成 frozen」（那样 `as_detail()` 里那个 `dict(...)` 就白写了）。
    """
    summarized = summarize_arguments({"period": "2026-12"})

    assert type(summarized) is dict
    assert isinstance(summarized, dict)


def test_key_names_are_stringified_not_assumed_str() -> None:
    """键过 `str(key)`：`select` 交付的键是字符串，但 JSON 反序列化出来的映射可能带非字符串键。

    不折的话 `json.dumps` 会自己把 int 键转成串（两侧写法不同），而 `audit_log.detail` 的键集
    是 P6 看板要按字面取的。空输入给空字典也要钉——它是「一个零参数的工具」的形状。
    """
    assert summarize_arguments({1: "a"}) == {"1": "a"}
    assert summarize_arguments({}) == {}


# ---------------------------------------------------------------- 2. ToolTrace 的构造闸


def test_the_step_is_one_based_and_integral() -> None:
    """`step` 是**轨迹内**的 1 基序号，不是节点执行次数（那是 `AgentState.steps`）。

    三个拒值挡三种放宽：0（把「第一条」写成下标 0，与 `AgentOutcome` 的稠密前缀直接冲突）、
    负数、`True`（bool 是 int 子类，不单独挡就会有一条「第 True 步」进 JSON 列）。
    """
    for bad in (0, -1, True, False, 1.0, "1"):
        with pytest.raises(ValueError, match="1 起的整数"):
            _trace(step=bad)

    assert _trace(step=1).step == 1


@pytest.mark.parametrize("call_id", ["", "   ", None, 7])
def test_a_trace_without_a_call_id_cannot_be_paired_back(call_id: object) -> None:
    """没有 `call_id` 就无法把一次调用对回模型的那轮声明——R6 的那条对应关系在审计侧的投影。

    四个取值里有 `None` 与 `7`：轨迹会进 JSON 列，而 `null` / `7` 在那里都是合法值，
    所以挡它的位置只能是构造期。空白那条单独要紧——`call_id="  "` 是 `ToolCall` 也放得过
    的形状吗？不：那一层同样 strip 判空，两侧判据一致才不会「一层挡一层不挡」。
    """
    with pytest.raises(ValueError, match="call id"):
        _trace(call_id=call_id)  # type: ignore[arg-type]


@pytest.mark.parametrize("tool", ["", None])
def test_a_trace_without_a_tool_name_is_unattributable(tool: object) -> None:
    """`audit_log.target_id` 就是这个名字，空的轨迹行等于「发生过一次不知道是谁的调用」。

    与上一条同族但**判据不同**：这里只挡空，不挡空白——`reflow.trace_name` 已经把外来的名字
    折成 `<unknown>`，形状闸只有一处（`gate.NAME_PATTERN`），这里再写一遍就是两套判据。
    """
    with pytest.raises(ValueError, match="工具名"):
        _trace(tool=tool)  # type: ignore[arg-type]


def test_ok_must_be_a_bool() -> None:
    """它决定 `facts.py` 与看板怎么读那一行，`1` 与 `"true"` 都会被读成成功。

    与 `CallOutcome.dispatched` 同一条口径（见 `test_agent_reflow.py`）：两个都是「账目上的
    布尔」，都必须在构造期把非 bool 挡掉，否则 `if not trace.ok:` 这种写法对四种输入给两种答案。
    """
    for bad in (1, 0, None, "true"):
        with pytest.raises(ValueError, match="ok 须是 bool"):
            _trace(ok=bad)  # type: ignore[arg-type]


def test_the_arguments_mapping_is_frozen_but_still_readable_as_a_dict() -> None:
    """构造点把 `summarize_arguments` 交出的可写 dict 冻成 proxy：同一份会同时进返回值与审计行。

    不冻的话，写审计行的那段代码顺手 `trace.arguments["query"] = "..."` 就会让**返回值**跟着变，
    而这是脱敏不变式的破口（改出来的值不再经过 `_SAFE_VALUE`）。`as_detail()` 反过来交一份
    可写的浅拷贝——那一列要进 JSON 编码器，且它是一次输出的载荷，不是一个共享真值源。
    """
    given = {"period": "2026-12"}
    trace = _trace(arguments=given)

    assert isinstance(trace.arguments, MappingProxyType)
    assert dict(trace.arguments) == {"period": "2026-12"}
    with pytest.raises(TypeError):
        trace.arguments["period"] = "2027-01"  # type: ignore[index]

    detail = trace.as_detail()
    assert type(detail["arguments"]) is dict
    given["period"] = "2020-01"
    assert detail["arguments"] == {"period": "2026-12"}


def test_codes_fold_into_a_tuple() -> None:
    """传 list 也存成 tuple：frozen dataclass 挡不住「列表字段被外面改」。

    `nodes.py` 把同一批码既并进状态又交给审计，可变副本会让两处读到不同长度——那正是
    `degraded_codes` 少一项而 `is_degraded` 仍为真的形状。
    """
    given = ["tool_unavailable"]
    trace = _trace(codes=given)  # type: ignore[arg-type]
    given.append("facts_truncated")

    assert trace.codes == ("tool_unavailable",)


def test_detail_keys_are_the_pinned_external_shape() -> None:
    """`audit_log.detail` 的键集是对外形状：P6 看板与合规查询按它取，所以按字面量钉。

    计数断言（`len(...) == 6`）挡不住「换掉一个键」，而这里换掉任何一个键都是破坏性的：
    `step` 是唯一的定序依据，`arguments` 是唯一的入参读数，`codes` 是唯一的降级来源。
    """
    detail = _trace(
        step=3,
        call_id="call-9",
        ok=False,
        codes=("tool_unavailable",),
        elapsed_ms=250,
        arguments={"period": "2026-12"},
    ).as_detail()

    assert set(detail) == {"step", "call_id", "ok", "elapsed_ms", "arguments", "codes"}
    assert detail == {
        "step": 3,
        "call_id": "call-9",
        "ok": False,
        "elapsed_ms": 250,
        "arguments": {"period": "2026-12"},
        "codes": ["tool_unavailable"],
    }


def test_detail_carries_no_amount_and_no_question_text() -> None:
    """留痕的**内容**口径（不只是键名）：金额明细与用户问题都不在其中。

    `model_text` 压根不在 `ToolTrace` 上（模块 docstring 的「刻意不带的三样」），所以这一条
    断的是「即使调用方把脏东西塞进 arguments，落进 detail 的也是遮过的形状」。用一个既含
    金额又含中文问题的取值——它是 `query` 与 `amount` 两类参数的合形象。
    """
    trace = _trace(
        arguments=summarize_arguments({"query": "机票 1288.55 元超标了吗", "amount_cents": 128855})
    )

    detail = trace.as_detail()
    rendered = str(detail)
    assert "1288.55" not in rendered
    assert "超标" not in rendered
    # 整数走的不是「遮」那一档，但它记的是**参数值**而不是明细：128855 分本身不是金额陈述句。
    assert detail["arguments"]["amount_cents"] == 128855


# ---------------------------------------------------------------- 3. AgentOutcome 的账目


def _answer(**overrides: Any) -> AnswerOutcome:
    values: dict[str, Any] = {"content": "市内交通费限额 1000 元。"}
    values.update(overrides)
    return AnswerOutcome(**values)


def _outcome(**overrides: Any) -> AgentOutcome:
    values: dict[str, Any] = {"answer": _answer()}
    values.update(overrides)
    return AgentOutcome(**values)


def test_the_trace_step_prefix_must_be_dense() -> None:
    """`AgentOutcome` 唯一的定序依据就是那个整数，断档或重号都会让它失去答案。

    三种坏形状分别对应三种装配错法：`[1, 1]`（追了两次同一个 step，`nodes.py` 里
    `len(trace) + 1` 写成 `len(state.trace)` 就会得到它）、`[1, 3]`（跳过一号——
    拒执那条不占号时会得到它）、`[2]`（不从 1 起，等于把「第一条」读成「第二条」）。
    断档在装配期是**写得出也跑得通**的：轨迹追加与 `steps` 自增是两条独立语句，
    只有这个构造期闸门看得见。空轨迹是合法前缀（正对照），否则「一次没调工具」就构造不出返回值。
    """
    duplicated = (_trace(step=1), _trace(step=1))
    skipped_a_number = (_trace(step=1), _trace(step=3))
    starts_at_two = (_trace(step=2),)
    for bad in (duplicated, skipped_a_number, starts_at_two):
        with pytest.raises(ValueError, match="从 1 稠密"):
            _outcome(trace=bad)

    assert _outcome(trace=()).trace == ()
    dense = (_trace(step=1), _trace(step=2), _trace(step=3))
    assert tuple(entry.step for entry in _outcome(trace=list(dense)).trace) == (1, 2, 3)


@pytest.mark.parametrize("field_name", ["tool_calls_used", "steps"])
@pytest.mark.parametrize("bad", [-1, 1.0, "3", None, True])
def test_the_two_counters_are_non_negative_integers(field_name: str, bad: object) -> None:
    """两个计数分开且都必须显式在场：`steps` 是节点执行次数，`tool_calls_used` 是**条数**。

    合并成一个数等于宣布「一次工具往返 = 一步」，而那条并行返回 2 个 tool_calls 的用例会让
    同一个数说出两件相反的事（`agent_max_tool_calls` 与 `recursion_limit` 各自的换算对象）。
    `bool` 单独挡是这一族的固定动作（它是 `int` 子类，`True` 会安静地等于 1 次调用）。
    """
    with pytest.raises(ValueError, match="非负整数"):
        _outcome(**{field_name: bad})  # type: ignore[arg-type]

    assert getattr(_outcome(**{field_name: 0}), field_name) == 0


def test_column_values_forward_the_answer_columns_verbatim() -> None:
    """「组合而非扩字段」的验收点：agent 路径交出的列字典与 `answer()` 逐键相同。

    既不多也不少——多一个键意味着有人把 `trace` 摊平进了 `qa_message`（那些键没有对应的列），
    少一个键意味着转发写漏。键集的字面量住在 `PRODUCED_COLUMNS`，这里比对它而不是重抄一遍
    清单：重抄的那份会随那边漂移而照绿（`0004` 加 `degraded_codes` 时就漂过一次）。
    """
    outcome = _outcome(trace=(_trace(),), tool_calls_used=1, steps=2)

    assert set(outcome.column_values()) == set(PRODUCED_COLUMNS)
    assert outcome.column_values() == outcome.answer.column_values()


def test_the_answer_is_carried_not_copied() -> None:
    """`answer` 是**嵌进去的**那一个，不是重造的副本：`is` 断的是引用同一性。

    重造一份的下场是引用与降级码分叉——`citations` 在 `AnswerOutcome` 的构造期被规范化过，
    复制一遍构造逻辑等于写第二个真值源。同时钉住 `trace` 传 list 也存成 tuple。
    """
    given = [_trace(step=1)]
    answer = _answer()
    outcome = _outcome(answer=answer, trace=given)  # type: ignore[arg-type]
    given.append(_trace(step=2))

    assert outcome.answer is answer
    assert len(outcome.trace) == 1
