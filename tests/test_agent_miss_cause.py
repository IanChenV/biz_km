"""格 49：漏调的**成因分档**——把「三档成因未分离」推进到「哪几档今天判得出、哪一档只剩残差」。

`resume/project-roadmap.md` 任务 4 第五次改口那条 ① 挂着一句「漏调 11~12 的三档成因未分离」，
三档是：**提示与工具描述**、**档位**（`qwen3.8-flash` 是快档不是强档）、**题集本身**
（题面里已有模拟数据，模型不调工具也可能直接答）。台账 格 38 §7 那句「归因要哪一发」
同时写了它的前置：「探针今天不印请求体，也不该印——正文里可能有账号信息」。

所以本册的交付形状是**分档 + 只读结构**，不是「跑一次上游看正文」：

1. 成因拆成五档（`MissCause`），其中两档是我方侧、三档是模型/量具侧，**优先级写在语句序上**；
2. 每一档的输入全是**结构量**（声明了几枚、其中几枚名字非空、几枚描述非空、几组锚点已在题面
   在场），没有任何一格需要读上游正文——按规矩 24 与 `kb-upstream-probe` 第 4 条同口径；
3. 判不了的那一档**不许顶成「是模型档位的问题」**：`ANCHORLESS_UNSEPARABLE` 单独在场，
   理由与 格 28 那句「把『没有生产者』说成『图走错了』」是同一种顶码（规矩 10）。

**为什么内容轴匹配要共用而不是另写一套**：见 `agent_tasks.anchors_present_in_question` 的
docstring——同一枚锚点在答案侧与题面侧必须走同一套归一化与数字边界，否则「题面已把值交出去」
这句会同时为真又为假。本文件第 ④ 族用例钉的就是这件事。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

import kb.tools.agent_run_report as report
import kb.tools.agent_run_shapes as shapes
import kb.tools.agent_stub_world as world_module
from kb.evaluation.agent_metrics import TaskRecord, TaskVerdict, suite_metrics
from kb.evaluation.agent_tasks import (
    AGENT_TASKS,
    CONTENT_ANCHORS,
    EXPENSE_REPORT,
    KB_SEARCH,
    ORDER_LOOKUP,
    ContentAxis,
    anchors_present_in_question,
    content_axis,
    task_by_key,
)
from kb.evaluation.miss_cause import (
    MISS_CAUSE_READING,
    DeclarationFacts,
    MissCause,
    classify_miss,
    declaration_facts,
)
from kb.services.agent.outcome import AgentOutcome, ToolTrace
from kb.services.agent.tool import ToolSpec
from kb.services.generation.outcome import AnswerOutcome
from kb.tools.agent_stub_world import open_world, run_task

SENTINEL = "账号-1234567890-绝不该出现在结构量里"

#: 「调用方压根没递成因」这个状态在测试里的哨兵——不能用 `None` 顶：`None` 本身就是
#: 一格合法读数（未量），拿它当哨兵会让「不传」与「传了 None」在这批用例里同形。
_MISSING_SENTINEL = object()

#: 一道指望两枚工具的题（与 `test_agent_compare_arms.GRAPH_TASK_KEY` 同枚，这里不复举常数：
#: 那枚住在测试件里，本文件引它会造出一条测试→测试的边）。
_GRAPH_TASK_KEY = "travel-overrun-both-halves"


def _payload(name: Any, description: Any) -> dict[str, Any]:
    """按生产 `ToolSpec.payload()` 的形状造一枚声明（键名逐字同形）。"""
    function: dict[str, Any] = {"name": name, "description": description, "parameters": {}}
    return {"type": "function", "function": function}


# ------------------------------------------------------------------------ ① 五档各自可达


@pytest.mark.parametrize(
    ("facts", "total", "in_question", "expected"),
    [
        # 一格一档：每档都要有**唯一**的输入形状能把它打出来，否则那档是装饰。
        (DeclarationFacts(declared=0, named=0, described=0), 2, 0, MissCause.TOOLS_NOT_DECLARED),
        (
            DeclarationFacts(declared=3, named=3, described=2),
            2,
            0,
            MissCause.TOOL_DESCRIPTION_HOLLOW,
        ),
        (DeclarationFacts(declared=3, named=3, described=3), 2, 1, MissCause.QUESTION_LEAKS_ANSWER),
        (
            DeclarationFacts(declared=3, named=3, described=3),
            0,
            0,
            MissCause.ANCHORLESS_UNSEPARABLE,
        ),
        (DeclarationFacts(declared=3, named=3, described=3), 2, 0, MissCause.MODEL_TIER_RESIDUAL),
    ],
)
def test_every_cause_tier_has_its_own_input_shape(
    facts: DeclarationFacts,
    total: int,
    in_question: int,
    expected: MissCause,
) -> None:
    assert classify_miss(facts, anchors_total=total, anchors_in_question=in_question) is expected


def test_the_five_tiers_are_all_reachable_and_none_is_dead() -> None:
    """五档全部在场而**没有一枚是写了却打不出来的**——上一发的参数表就是它的证据。

    为什么单独立一枚：参数表改了而档数没改，① 族那五发照样全绿（每发只判自己那一档），
    而某一档会从此没有生产者。这一发把「枚举成员数 == 参数表覆盖的档数」钉成一个集合对拍。
    """
    covered = {
        classify_miss(f, anchors_total=t, anchors_in_question=q)
        for f in (
            DeclarationFacts(0, 0, 0),
            DeclarationFacts(3, 3, 2),
            DeclarationFacts(3, 3, 3),
        )
        for (t, q) in ((2, 0), (2, 1), (0, 0))
    }
    assert covered == set(MissCause), f"打不出来的档：{set(MissCause) - covered}"


# ------------------------------------------------------------------------ ② 优先级即判据


def test_our_side_tiers_win_over_the_question_tier() -> None:
    """同时满足「描述空洞」与「题面已带答案」时归**空洞**——先修我方再谈模型。

    这一发钉的是语句序：把它换成「先判题面」不会有任何一档消失，只是同一格换了个码，
    而该拧的旋钮从「改工具描述」变成「改题集」——按规矩 10 那是两件事，不能任序。
    """
    hollow = DeclarationFacts(declared=3, named=2, described=2)
    assert classify_miss(hollow, anchors_total=2, anchors_in_question=2) is (
        MissCause.TOOL_DESCRIPTION_HOLLOW
    )


def test_nothing_declared_beats_every_later_tier() -> None:
    """一条声明都没发 → 后面几档全不判。那是装配那一跳的失效，不是模型的行为。"""
    empty = DeclarationFacts(declared=0, named=0, described=0)
    assert classify_miss(empty, anchors_total=2, anchors_in_question=2) is (
        MissCause.TOOLS_NOT_DECLARED
    )


def test_anchorless_is_not_reported_as_model_tier() -> None:
    """**本文件最硬的一发**：没有锚点侧表的题不许落在「只剩模型档位」那一档。

    20 题里 11 题压根没有锚点（格 47 的 `na` 档），于是「题集本身」那一档对它们**结构性
    不可判**。把它写成 `model_tier_residual` 就是把「我方没有载体」念成「是模型那一档」——
    与 格 28 那次 `ask_missing_param` 的顶码同族。
    """
    full = DeclarationFacts(declared=3, named=3, described=3)
    assert classify_miss(full, anchors_total=0, anchors_in_question=0) is (
        MissCause.ANCHORLESS_UNSEPARABLE
    )


# ------------------------------------------------------------------------ ③ 结构量的构造期闸


def test_declaration_facts_counts_from_payload_shape() -> None:
    payloads = [
        _payload(KB_SEARCH, "检索知识库"),
        _payload(EXPENSE_REPORT, "报销标准"),
        _payload(ORDER_LOOKUP, "订单"),
    ]
    assert declaration_facts(payloads) == DeclarationFacts(declared=3, named=3, described=3)


def test_declaration_facts_treats_blank_strings_as_absent() -> None:
    """键在而值是空白 = 模型读到的是「一个没有说明的工具」，与缺键同档。

    只判 `in payload` 会漏掉这一形：`ToolSpec` 不拦空描述，于是「描述写成一枚空格」在
    结构上完全合法而模型侧等于没声明。
    """
    payloads = [
        _payload(KB_SEARCH, "   "),
        _payload(EXPENSE_REPORT, ""),
        _payload(ORDER_LOOKUP, None),
    ]
    facts = declaration_facts(payloads)
    assert facts.declared == 3
    assert facts.named == 3
    assert facts.described == 0
    assert facts.is_hollow is True


def test_declaration_facts_counts_absent_keys_separately() -> None:
    """名字缺键与描述缺键**分开计**——两者拧的旋钮不同（`names` 注册序 vs 文案）。"""
    payloads = [{"type": "function", "function": {"description": "有描述没名字"}}]
    facts = declaration_facts(payloads)
    assert (facts.declared, facts.named, facts.described) == (1, 0, 1)


def test_declaration_facts_carries_no_text_from_the_payload() -> None:
    """结构量里**不许夹带正文**：把哨兵埋进描述，`DeclarationFacts` 的每个字段与 repr 都不许有它。

    这是「探针不印请求体」那条纪律在数据层的落点——闸不写在 print 现场（那里忘了就漏），
    而写在值对象上：只要成因是这枚对象算出来的，正文就没有通路流到表上。
    """
    facts = declaration_facts([_payload(KB_SEARCH, SENTINEL), _payload(EXPENSE_REPORT, SENTINEL)])
    values = [getattr(facts, field.name) for field in dataclasses.fields(facts)]
    assert all(isinstance(v, int) for v in values), values
    assert SENTINEL not in repr(facts), repr(facts)
    assert facts.described == 2  # 哨兵非空白，所以它算「有描述」——本发只判「不带出正文」


def test_hollow_flag_is_the_only_gate_the_report_reads() -> None:
    """`is_hollow` 只由三枚计数算出，不看任何正文，也不看第几枚工具坏了。"""
    assert DeclarationFacts(3, 3, 3).is_hollow is False
    assert DeclarationFacts(3, 2, 3).is_hollow is True
    assert DeclarationFacts(3, 3, 2).is_hollow is True
    assert DeclarationFacts(0, 0, 0).is_hollow is False  # 没声明不是「空洞」，那是另一档


@pytest.mark.parametrize(
    ("declared", "named", "described"),
    [
        (-1, 0, 0),
        (1, -1, 0),
        (1, 0, -1),
        (2, 3, 2),  # 名字比声明还多：结构上不可能
        (2, 2, 3),
        (True, 0, 0),  # bool 不是计数
    ],
)
def test_declaration_facts_rejects_impossible_counts(
    declared: int, named: int, described: int
) -> None:
    with pytest.raises(ValueError):
        DeclarationFacts(declared=declared, named=named, described=described)


@pytest.mark.parametrize(
    ("total", "in_question"),
    [(-1, 0), (2, -1), (2, 3), (True, 0)],  # 命中数大于总数 = 判据自己算错了
)
def test_classify_rejects_impossible_anchor_counts(total: int, in_question: int) -> None:
    with pytest.raises(ValueError):
        classify_miss(
            DeclarationFacts(declared=3, named=3, described=3),
            anchors_total=total,
            anchors_in_question=in_question,
        )


# ------------------------------------------------------------------------ ④ 题面侧与内容轴同源


def test_the_question_side_and_the_answer_side_agree_on_every_task() -> None:
    """**同口径对拍**：同一份文本递到两侧必须同判——题面侧「全组在场」⇔ 内容轴判 `HIT`。

    这是「两处共用一套匹配」唯一可复跑的形式：不是读一遍源码说「它调了同一个函数」，
    而是拿真题面把两条通路逐题对拍一遍。分叉的坏法（答案侧算命中而题面侧不算）正是这一发挡的，
    而它一旦分叉，「题集本身」那一档就会同时为真又为假。
    """
    for key in CONTENT_ANCHORS:
        text = "\n".join(task_by_key(key).turns)
        present, total = anchors_present_in_question(key)
        axis = content_axis(key, text)
        if present == total:
            assert axis is ContentAxis.HIT, f"{key}：题面侧全在场而答案侧判 {axis}"
        else:
            shortfall = total - present
            assert axis is ContentAxis.MISS, f"{key}：题面侧缺 {shortfall} 组而答案侧判 {axis}"


def test_anchored_tasks_do_not_hand_their_anchors_to_the_model() -> None:
    """**真读数**：九道有锚题的十三组锚点，逐组在题面里 0 命中。

    这一发不是恒绿装饰——它钉的是格 47 挑锚时那条硬约束（「取文档标题而不是『国内/国际』，
    后者在题干里就在场」）今天仍然成立。谁把某枚锚换成一个题面里就有的词，这一发就红，
    而那一格正好会让「题集本身」那一档假性膨胀。
    """
    readings = {key: anchors_present_in_question(key) for key in CONTENT_ANCHORS}
    assert all(total > 0 for _, total in readings.values()), readings
    leaked = {key: present for key, (present, total) in readings.items() if present}
    assert not leaked, f"这些题的锚点已在题面在场：{sorted(leaked)}"


def test_anchorless_tasks_are_the_majority_and_that_is_a_reading_not_a_bug() -> None:
    """20 题里 11 题没有锚点侧表 → 成因 C 对它们结构性不可判，这一枚钉住那个数与它的含义。

    写成断言而不是注释的理由：本格把「不可判」单列成一档，而那一档的**占比**取决于侧表
    覆盖率。侧表长到 20/20 的那天这一发会红，届时该改的是分档（残差档不再需要
    `ANCHORLESS_UNSEPARABLE`），而不是把这发删掉。
    """
    keys = [task.key for task in AGENT_TASKS]
    totals = {key: anchors_present_in_question(key)[1] for key in keys}
    anchorless = sorted(key for key, total in totals.items() if total == 0)
    assert len(anchorless) == 11, f"侧表覆盖变了（现量 {len(anchorless)} 题无锚）：{anchorless}"


# ------------------------------------------------------------------------ ⑤ 真装配点的声明读数


def _real_tool_payloads() -> Sequence[Mapping[str, Any]]:
    """用**生产** `ToolSpec.payload()` 造三枚声明，name/description 取自三个工具模块的在册常量。

    刻意在这里手递 `parameters`：本发只量 `declaration_facts` 读的那两枚键（name / description），
    参数表是生产自己的、由 `test_agent_tool_registry.py` 一族钉。把整张参数表抄进测试
    只会造出一枚会分叉的副本（规矩 25 同族：别在测试里维护第二份真相）。
    """
    from kb.services.agent.tools import expense, kb_search, order

    return [
        ToolSpec(
            name=module._TOOL_NAME,
            description=module._DESCRIPTION,
            parameters={"query": {"type": "string"}},
            required=("query",),
        ).payload()
        for module in (kb_search, expense, order)
    ]


def test_the_production_declaration_is_not_hollow() -> None:
    """真装配点读数：三枚在册工具都带非空名字与非空描述 → **A₁ 档（描述空洞）不成立**。

    这发把「提示与工具描述」那一档拆成两半里的第一半当场否证掉；第二半（描述与题面不匹配）
    不是结构量能判的，留在台账里当未收口——两者不许互相顶替。
    """
    payloads = _real_tool_payloads()
    facts = declaration_facts(payloads)
    assert (facts.declared, facts.named, facts.described) == (3, 3, 3)
    assert facts.is_hollow is False
    names = [payload["function"]["name"] for payload in payloads]
    assert set(names) == {KB_SEARCH, EXPENSE_REPORT, ORDER_LOOKUP}, names


# ---------------------------------------------------------------- ⑥ 成因进账本一格


def _agent_record(
    key: str,
    verdict: Any,
    *,
    cause: Any = _MISSING_SENTINEL,
    arm: str = "agent",
) -> Any:
    """一格最小真账：`verdict` 直接指定（与 `test_tools_probe_agent_tasks.record` 同律）。

    `called` / `expect` 按判定配平——漏调格刻意「该调而没调」，通过格刻意「调到了」，
    这样这一族假账在**臂与判定的自洽闸**（`suite_metrics` 那两发）上不会先炸，
    红就只会红在本格要钉的那一格上。
    """
    kwargs: dict[str, Any] = {} if cause is _MISSING_SENTINEL else {"miss_cause": cause}
    return TaskRecord(
        key=key,
        verdict=verdict,
        called=frozenset() if verdict is TaskVerdict.MISSING_TOOL else frozenset({KB_SEARCH}),
        expect=frozenset({KB_SEARCH}),
        forbid=frozenset(),
        arm=arm,
        tokens_input=100,
        tokens_output=20,
        latency_ms=50,
        steps=3,
        **kwargs,
    )


def test_a_missing_tool_record_carries_its_cause() -> None:
    """**预期红位置**：`TypeError: __init__() got an unexpected keyword argument 'miss_cause'`
    ——字段还不存在，所以这一发的红在构造式上而不是在任何断言上（规矩 24 那条「先写红位置」）。
    """
    record = _agent_record("q1", TaskVerdict.MISSING_TOOL, cause=MissCause.QUESTION_LEAKS_ANSWER)
    assert record.miss_cause is MissCause.QUESTION_LEAKS_ANSWER


def test_the_cause_defaults_to_none_and_none_is_not_a_tier() -> None:
    """**预期红位置**：`AttributeError: 'TaskRecord' object has no attribute 'miss_cause'`。

    `None` 说的是「这一格没有成因读数」，它与 `ANCHORLESS_UNSEPARABLE`（量过了，但我方
    没有判「题集」那一档的载体）是两件事。折成一格就是规矩 10：读者会从「未量」里读出
    「有载体而不成立」的结论，而那个结论从来没被下过。
    """
    record = _agent_record("q1", TaskVerdict.MISSING_TOOL)
    assert record.miss_cause is None


def test_a_cause_on_a_record_that_did_not_miss_is_refused() -> None:
    """**预期红位置**：今天是 `TypeError`（字段不存在）而**不是** `ValueError`；
    翻向后应当变成构造期 `ValueError`——那一格换法就是这一发的分档点。

    为什么这格要有牙：成因的主语是「这一次漏调为什么发生」。把它挂在一格 `PASS` 上，
    报表里就会出现「通过的题也带着一条漏调成因」，而那张表的每一列都在被拿去算分。
    """
    with pytest.raises(ValueError):
        _agent_record("q1", TaskVerdict.PASS, cause=MissCause.MODEL_TIER_RESIDUAL)


def test_the_cause_rejects_a_name_outside_the_five_tiers() -> None:
    """**预期红位置**：`TypeError`（未知旗标 `miss_cause`）——值域闸还没有载体可挂。

    与 `content` 那一列同律：`StrEnum` 上 `'hit'` 与 `HIT` 等值成立，所以越晚发现越像
    报表的 bug（`TaskRecord.__post_init__` 里那段就是这么写的）。字符串写法要收进枚举，
    越界写法要当场拒。
    """
    record = _agent_record("q1", TaskVerdict.MISSING_TOOL, cause="model_tier_residual")
    assert record.miss_cause is MissCause.MODEL_TIER_RESIDUAL
    with pytest.raises(ValueError):
        _agent_record("q1", TaskVerdict.MISSING_TOOL, cause="prompt_drift")


# ---------------------------------------------------------------- ⑦ 打印层：只印档名与数


def _tier(name: str, records: tuple[Any, ...]) -> Any:
    return shapes.TierResult(name, records, suite_metrics(records, task_count=len(records)))


def test_the_rendered_block_keeps_the_five_causes_apart() -> None:
    """**预期红位置**（**预告被实测否证**，同批第三次踩中本仓那条 RED 纪律）：预告的是打印层
    缺席 `AttributeError: ... has no attribute 'render_miss_causes'`，实测红在更早的
    `TypeError: TaskRecord.__init__() got an unexpected keyword argument 'miss_cause'`——
    `_agent_record` 先造记录，字段没上就轮不到打印。两处待实现物的缺席在同一通 RED 里
    **互相盖住**，红位只取决于构造式的先后，不取决于哪一格更该防。

    三格各一枚漏调、成因三档，表上必须出现三个档名各带自己的数——折成一句「漏调 3」
    就把「该改工具描述」「该换题集」「该换模型」三件不同的事写回成一格（规矩 10）。
    """
    records = (
        _agent_record("a", TaskVerdict.MISSING_TOOL, cause=MissCause.TOOL_DESCRIPTION_HOLLOW),
        _agent_record("b", TaskVerdict.MISSING_TOOL, cause=MissCause.QUESTION_LEAKS_ANSWER),
        _agent_record("c", TaskVerdict.MISSING_TOOL, cause=MissCause.MODEL_TIER_RESIDUAL),
    )
    text = report.render_miss_causes(_tier("keyword", records))
    for cause in (
        MissCause.TOOL_DESCRIPTION_HOLLOW,
        MissCause.QUESTION_LEAKS_ANSWER,
        MissCause.MODEL_TIER_RESIDUAL,
    ):
        assert cause.value in text, text
    assert "tools_not_declared=0" in text, text


def test_unmeasured_and_anchorless_do_not_share_a_cell_in_the_block() -> None:
    """**预期红位置**：`TypeError: ... unexpected keyword argument 'miss_cause'`（预告写的是打印件
    的 `AttributeError`，实测比它更早，理由逐字同上一发）。

    这一发是 ⑥ 里那条三值口径在**表上**的落点：一格成因未量、一格无锚载体，表上必须
    两个名字两枚数。这是本文件最容易被写歪的一格——「未量」最省事的写法就是并进
    `anchorless_unseparable=2`，而那句话读起来像「我方缺载体的题有两道」。
    """
    records = (
        _agent_record("a", TaskVerdict.MISSING_TOOL),
        _agent_record("b", TaskVerdict.MISSING_TOOL, cause=MissCause.ANCHORLESS_UNSEPARABLE),
    )
    text = report.render_miss_causes(_tier("keyword", records))
    assert "anchorless_unseparable=1" in text, text
    assert "未量=1" in text, text


def test_the_block_prints_the_knob_for_every_cause_that_is_present() -> None:
    """**预期红位置**：`TypeError: ... unexpected keyword argument 'miss_cause'`（同前两发）。
    在场的那档要连 `MISS_CAUSE_READING` 那句话一起印，
    否则这张表只说「落在哪档」而不说「该拧哪个旋钮」——而后者才是 §9 那条欠账要的东西。
    """
    records = (_agent_record("a", TaskVerdict.MISSING_TOOL, cause=MissCause.MODEL_TIER_RESIDUAL),)
    text = report.render_miss_causes(_tier("upstream", records))
    assert MISS_CAUSE_READING[MissCause.MODEL_TIER_RESIDUAL] in text, text


def test_a_tier_with_no_missing_tool_says_zero_instead_of_omitting_the_block() -> None:
    """**预期红位置**：`AttributeError`。零漏调要印出「漏调 0 题」而不是整段不印——
    「没印这一行」与「印了且为零」在上一格 `render_tiers` 那一族里已经现量过一次顶码。
    """
    records = (_agent_record("a", TaskVerdict.PASS),)
    text = report.render_miss_causes(_tier("answer-key", records))
    assert "漏调 0 题" in text, text


def test_the_fixed_arm_block_refuses_to_borrow_the_agents_cause_column() -> None:
    """**预期红位置**：`AttributeError`。

    固定臂的判定值域里压根没有工具那两档（`fixed_verdict` 收窄成三档），所以那一臂上
    「漏调成因」全零**不是**一条读数，而是「这一维没有载体」。印成全零就是把占位读成 0
    ——与本文件 ② 族那条「判不了不许顶成模型档位」同一格理由，只是方向反过来。
    """
    records = (_agent_record("a", TaskVerdict.PASS, arm="fixed"),)
    fixed = shapes.FixedResult("fixed/keyword", records, suite_metrics(records, task_count=1))
    text = report.render_miss_causes(fixed)
    assert "没有工具面" in text, text
    assert "漏调 0 题" not in text, text


def test_the_json_row_carries_the_cause_as_a_value_not_as_an_enum() -> None:
    """**预期红位置**：`TypeError: ... unexpected keyword argument 'miss_cause'`。预告写的是
    `KeyError: 'miss_cause'`，而那一档要等**字段在场而打印件没落键**才可能出现——
    字段本身没上时，红被值对象那一层截走。

    与 `content` 同律：枚举当场脱成 `value`，未量交 `None` 而不是 `"none"`——后者会让
    「未量」与「有一档叫 none」在下一通的 diff 里同形。
    """
    rows = report.records_as_rows(
        _tier(
            "keyword",
            (_agent_record("a", TaskVerdict.MISSING_TOOL, cause=MissCause.QUESTION_LEAKS_ANSWER),),
        )
    )
    assert rows[0]["miss_cause"] == MissCause.QUESTION_LEAKS_ANSWER.value, rows
    untouched = report.records_as_rows(_tier("keyword", (_agent_record("b", TaskVerdict.PASS),)))
    assert untouched[0]["miss_cause"] is None, untouched


# ---------------------------------------------------- ⑧ 接线：量具自己把那格算出来


def _outcome_without_tools() -> AgentOutcome:
    """一次「图答了而一个工具都没调」的产物——漏调那格的输入。"""
    return AgentOutcome(
        answer=AnswerOutcome(content="按标准差旅上限是 500 元。", latency_ms=5),
        tool_calls_used=0,
        steps=2,
    )


@pytest.fixture(scope="module")
def scene() -> Any:
    """一座种好的替身世界（`run_task` 那两发要真装配，假账本量不到注册表）。"""
    return open_world()


def test_build_record_labels_a_missing_tool_from_the_declaration_it_was_handed() -> None:
    """**预期红位置**：`TypeError: build_record() got an unexpected keyword argument
    'declaration'`。

    递一枚「一条都没声明」的结构量，一格漏调就该归 `tools_not_declared`——这一发钉的是
    「成因由 build_record 算」而不是「由调用点算完再塞进记录」，后者会让三处调用点各判一遍。
    """
    record = world_module.build_record(
        task_by_key(_GRAPH_TASK_KEY),
        _outcome_without_tools(),
        max_tool_calls=4,
        elapsed_seconds=0.1,
        budget_seconds=60.0,
        declaration=DeclarationFacts(declared=0, named=0, described=0),
    )
    assert record.verdict is TaskVerdict.MISSING_TOOL, record.verdict
    assert record.miss_cause is MissCause.TOOLS_NOT_DECLARED


def test_build_record_does_not_guess_a_cause_it_was_not_given() -> None:
    """**预期红位置**：`AttributeError`（`miss_cause` 字段不存在）。

    不递结构量时那一格留 `None` 而**不是**默认「声明合格」：默认成 `DeclarationFacts(3, 3, 3)`
    会让任何一条没接线的通路都读成「我方没问题，是模型的锅」——本文件 ② 族那条最硬的
    锚说的就是这一格。
    """
    record = world_module.build_record(
        task_by_key(_GRAPH_TASK_KEY),
        _outcome_without_tools(),
        max_tool_calls=4,
        elapsed_seconds=0.1,
        budget_seconds=60.0,
    )
    assert record.verdict is TaskVerdict.MISSING_TOOL
    assert record.miss_cause is None


def test_build_record_leaves_a_record_that_did_not_miss_unlabelled() -> None:
    """**预期红位置**（第一版实测为 `AssertionError: missing_tool`，见台账格 49 §2 自抓）：
    递了合格结构量而这一格不该有成因 → `miss_cause` 是 `None`。

    这一发与 ⑥ 里「PASS 带成因当场抛」是一对：前者挡调用点写歪，后者挡值对象自洽。
    `called` 必须由 **trace** 提供而不是 `tool_calls_used`——`build_record` 里那两枚是不同的来源
    （`called = frozenset(entry.tool for entry in outcome.trace)`），第一版我只改了后者，
    于是那格假账仍是漏调，红在判定而不是红在我想钉的那一格。
    （第二版又红在 `ToolTrace` 自己的闸上——「轨迹步序须是 1 起」，那是本文件第三处自抓。）
    """
    task = task_by_key(_GRAPH_TASK_KEY)
    record = world_module.build_record(
        task,
        AgentOutcome(
            answer=AnswerOutcome(content="按标准差旅上限是 500 元。", latency_ms=5),
            tool_calls_used=2,
            steps=3,
            trace=tuple(
                ToolTrace(step=i + 1, call_id=f"c{i}", tool=name)
                for i, name in enumerate(sorted(task.expect_tool_calls))
            ),
        ),
        max_tool_calls=4,
        elapsed_seconds=0.1,
        budget_seconds=60.0,
        declaration=DeclarationFacts(declared=3, named=3, described=3),
    )
    # 实测落 `wrong_outcome` 而不是 `PASS`（结局判定读的是答案内容，那格假账不够真）——
    # 而它是**更强**的载体：一格**失败**而失败不是漏调，正是「成因只挂漏调那一格」要挡的形状。
    assert record.verdict is TaskVerdict.WRONG_OUTCOME, record.verdict
    assert record.miss_cause is None


def test_run_task_measures_the_declaration_from_the_assembled_registry(
    scene: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**预期红位置**：`AttributeError: module 'kb.tools.agent_stub_world' has no attribute
    'declaration_facts'`——本文件取「世界件里那枚函数」那一句就先红。预告写的
    `AssertionError: 注册表没被量过` 是**函数已接进世界件而 `run_task` 没调它**才有的红法，
    两者要分：前者只证「导进来过」，后者才证「被调用」。

    为什么钉在「有没有调 + 拿什么调」而不是「数等于 3」：把 `DeclarationFacts(3, 3, 3)` 硬写进
    `run_task` 能让任何按数值筛的用例逐字绿，而那张表从此说的是「我假设声明是合格的」。
    这与 格 30 那条「`or 0` 让 usage 自检结构上永不响」是同一格坏法——**不是没踩到，
    是它没有能响的形状**。这一发的桩只记录，不改返回值，所以量的仍是真装配点的真形状。
    """
    world, settings = scene
    seen: list[Sequence[Mapping[str, Any]]] = []
    real = world_module.declaration_facts

    def _spy(payloads: Sequence[Mapping[str, Any]]) -> DeclarationFacts:
        seen.append(list(payloads))
        return real(payloads)

    handed: dict[str, Any] = {}
    real_build = world_module.build_record

    def _build_spy(task: Any, outcome: Any, **kwargs: Any) -> Any:
        handed.update(kwargs)
        return real_build(task, outcome, **kwargs)

    monkeypatch.setattr(world_module, "declaration_facts", _spy)
    monkeypatch.setattr(world_module, "build_record", _build_spy)
    run_task(task_by_key(_GRAPH_TASK_KEY), world, settings)

    assert seen, "注册表没被量过：run_task 压根没调 declaration_facts"
    assert len(seen) == 1, f"一次任务量了 {len(seen)} 遍注册表"
    names = {payload["function"]["name"] for payload in seen[0]}
    assert names == {KB_SEARCH, EXPENSE_REPORT, ORDER_LOOKUP}, names
    assert handed.get("declaration") == declaration_facts(seen[0]), handed
