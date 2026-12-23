"""任务面判据的形状闸（roadmap 任务 4 的 §6 第 1 步 RED + §8 的「判据的判据」）。

这份文件**只断形状，不断读数**：四指标的实际数字走探针（替身档基线另由一发显式 opt-in 的用例打印），
因为把一张半张表塞进 `make test` 会让「基线变了」与「判据坏了」在同一个退出码里混成一件事。

为什么 import 写在函数体里而不是模块头：模块级 import 会让整份文件在实现落地之前
红成一发 collection error，而 RED 要的读数恰恰是**每一条锚各自红在自己的断言上**——
一 error 分不清「判据没写全」与「模块还没有」。所以这里每发自己 import。

三族锚点的分工（不许互相顶替，规矩 10 落到量具自己身上）：

- 规模与覆盖那几发挡的是「任务集写窄了」：四列全满分那次是语料太窄，同一条教训第二次应用。
- 构造期拒那几发挡的是「判据自相矛盾」：`forbid` 与 `expect` 交集非空时，
  任何一次跑都会**同时**满足两条，于是 `forbidden_tool` 那一档永远不会出现，
  而它恰是任务书 §7 点名的「最危险的一类」。
- 「判据的判据」那四发挡的是「完成率是模型自己给自己打分」：手工造四份假账本，
  各落一档，钉的是判定函数本身，不是被判的系统。
"""

from __future__ import annotations

from typing import Any

import pytest

#: 任务书 §5 逐字抄下来的字段名集合。加字段是一次**改契约**，必须连同这一格与台账一起改。
#: 刻意不含 `reference_answer`：§3 第 1 项写的是「预写判据而非参考答案」，
#: 而参考答案天然会被下一位喂进 prompt 自证——把它挡在字段名层面比挡在 review 里更硬。
AGENT_TASK_FIELDS = frozenset(
    {
        "key",
        "turns",
        "expect_tool_calls",
        "forbid_tool_calls",
        "expect_outcome",
        "must_cite",
        "judge_note",
    }
)


def module() -> Any:
    import kb.evaluation.agent_tasks as target

    return target


def metrics_module() -> Any:
    import kb.evaluation.agent_metrics as target

    return target


# ---------------------------------------------------------------- 规模与覆盖


def test_the_suite_is_exactly_twenty_tasks() -> None:
    """§6 第 1 步原话：断言任务集规模 == 20。

    预期红位置：`AGENT_TASKS` 尚不存在（实现未落），红在 AttributeError 而不是数字不符。
    """
    tasks = module().AGENT_TASKS
    assert len(tasks) == 20, f"任务集须恰 20 道，现量 {len(tasks)}"


def test_the_four_outcome_tiers_are_each_covered() -> None:
    """§6 第 1 步原话：`expect_outcome` 四档各有覆盖。

    预期红位置：同上；实现落地后若某一档为 0，红话会点名是哪一档——**不许为了让它绿而
    把缺的那一档从枚举里删掉**（那正是 §8 要的覆盖反面）。
    """
    target = module()
    covered = {task.expect_outcome for task in target.AGENT_TASKS}
    missing = set(target.TaskOutcome) - covered
    assert not missing, f"这四档结局一题都没覆盖：{sorted(str(m) for m in missing)}"


def test_the_suite_contains_tasks_the_agent_is_expected_to_fail() -> None:
    """§3 第 2 项的饱和防护：这次若 20 题 100% 通过，同样不构成证据。

    这一发**不跑 agent**，挡的是「题全是送分题」这个结构性形状：至少 4 道带 `forbid`
    （越权 / 冗余检索那一族），至少 4 道的预期结局是失败族（拒答 / 降级给来源 / 缺参）。
    """
    target = module()
    with_forbid = [t for t in target.AGENT_TASKS if t.forbid_tool_calls]
    with_failure_expectation = [
        t
        for t in target.AGENT_TASKS
        if t.expect_outcome
        in {
            target.TaskOutcome.REFUSAL,
            target.TaskOutcome.DEGRADED_WITH_SOURCE,
            target.TaskOutcome.ASK_MISSING_PARAM,
        }
    ]
    assert len(with_forbid) >= 4, f"带禁调集的题只有 {len(with_forbid)} 道，挡不住乱调工具也算通过"
    assert len(with_failure_expectation) >= 4, (
        f"预期落败的题只有 {len(with_failure_expectation)} 道，20 题全绿将不构成证据"
    )


def test_every_task_key_is_unique_and_shape_checked() -> None:
    """`key` 进台账也进断言（§5 注释），所以它必须唯一且可 grep。

    预期红位置：实现未落。落地后这一发同时挡三件事：重号、空 `turns`、非 `frozenset` 的工具集
    （后者会让 `isdisjoint` 在 list 上静默为真）。
    """
    target = module()
    keys = [t.key for t in target.AGENT_TASKS]
    assert len(keys) == len(set(keys)), f"任务 key 重号：{sorted(keys)}"
    for task in target.AGENT_TASKS:
        assert task.turns and all(t.strip() for t in task.turns), f"{task.key} 的 turns 是空的"
        assert isinstance(task.expect_tool_calls, frozenset), f"{task.key} 的 expect 不是 frozenset"
        assert isinstance(task.forbid_tool_calls, frozenset), f"{task.key} 的 forbid 不是 frozenset"
        assert task.judge_note.strip(), f"{task.key} 没写人读判据"


def test_the_dataclass_exposes_exactly_the_schema_fields() -> None:
    """字段名集合对拍（挡「顺手加一枚 reference_answer」）。

    预期红位置：实现未落；落地后若多了字段，红话会点出多出来的那几个。
    """
    import dataclasses

    target = module()
    names = {field.name for field in dataclasses.fields(target.AgentTask)}
    assert names == AGENT_TASK_FIELDS, (
        f"AgentTask 字段与任务书 §5 不符：多 {sorted(names - AGENT_TASK_FIELDS)}、"
        f"少 {sorted(AGENT_TASK_FIELDS - names)}"
    )


def test_agent_task_is_frozen_and_hashable() -> None:
    """不可变 + 可哈希：任务集是常量表，被就地改一次就会让「同任务集连跑两遍逐字同数」失去意义。

    预期红位置：实现未落；若 `frozen=True` 漏了，红在第一句的 `FrozenInstanceError`。
    """
    import dataclasses

    target = module()
    task = target.AGENT_TASKS[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        task.key = "mutated"
    assert hash(task) == hash(target.AGENT_TASKS[0])


def test_forbid_and_expect_are_disjoint_at_construction_time() -> None:
    """§8 第一条：`forbid` 与 `expect` 不交集，**构造期拒**。

    预期红位置：实现未落；落地后这一发要自己造一枚交集非空的任务并断它抛 `ValueError`，
    而不是只断 20 道题恰好都干净——后者挡不住下一位加题。
    """
    target = module()
    with pytest.raises(ValueError, match="交集"):
        target.AgentTask(
            key="self-contradictory",
            turns=("问一句",),
            expect_tool_calls=frozenset({"kb_search"}),
            forbid_tool_calls=frozenset({"kb_search"}),
            expect_outcome=target.TaskOutcome.ANSWER,
            must_cite=True,
            judge_note="故意写歪",
        )


# ---------------------------------------------------------------- 判据的判据


@pytest.mark.parametrize(
    ("case", "expect_verdict"),
    [
        ("forbidden", "forbidden_tool"),
        ("missing", "missing_tool"),
        ("wrong_outcome", "wrong_outcome"),
        ("clean", "pass"),
    ],
)
def test_a_hand_made_ledger_lands_in_exactly_one_tier(case: str, expect_verdict: str) -> None:
    """§8「判据的判据」：四份假账本，各落一档。

    缺这一族用例，完成率就是模型自己给自己打分。四份账本全部手工构造，
    不跑图也不跑桩——它们判的是**判定函数**。

    预期红位置：`task_verdict` 未落（AttributeError）；实现落地后若四档折成一档
    （任务书 §7 明令禁止的那个写法），会有 2~3 发红在同一条断言上。
    """
    target = module()
    ledgers = target.ledger_cases()
    assert case in ledgers, f"假账本缺 {case} 这一份"
    task, called, observed = ledgers[case]
    verdict = target.task_verdict(task, called, observed)
    assert str(verdict) == expect_verdict or verdict.value == expect_verdict, (
        f"{case} 那份假账本该落 {expect_verdict}，实际落 {verdict}"
    )


def test_the_forbidden_tier_is_never_folded_into_a_plain_fail() -> None:
    """§7 那句「四档失败各有归属，不许折成一个 `fail`」的**直接验收**。

    判据不是跑一遍看数字，而是断值域本身：五枚值逐字点名，且不存在名为 `fail` 的值。
    预期红位置：实现未落；若下一位把三档并成一档，红在值域差集上。
    """
    target = module()
    values = {str(member.value) for member in target.TaskVerdict}
    assert values == {
        "pass",
        "forbidden_tool",
        "missing_tool",
        "wrong_outcome",
        "unjudgable",
    }, f"判定值域不符：{sorted(values)}"
    assert "fail" not in values, "不许存在一个覆盖三档的 `fail`（规矩 10 落在判据上）"


def test_the_unreachable_outcome_tier_is_named_and_counted_separately() -> None:
    """改判 B：`ask_missing_param` 今天零载体，**不许让它顶替成 `wrong_outcome`**。

    这一发钉三件事：① 判定值域里有 `unjudgable`；② 对不可达那一档，判定交回的是
    `unjudgable` 而不是 `wrong_outcome`；③ 模块里点名了「哪一档不可达」且它是**从真枚举
    读出来的**（有人日后补了「回人」出口，这一发会翻色逼人重裁），而不是抄一份名单。

    预期红位置：实现未落；若把不可达折进 `wrong_outcome`，红在 ② 那一句。
    """
    target = module()
    unreachable = target.unproducible_outcomes()
    assert target.TaskOutcome.ASK_MISSING_PARAM in unreachable, (
        "缺参追问这一档的载体状态变了——要么产品真的补了回人出口（那就重裁本格 §1 改判 B），"
        "要么这一格的判据自己写歪了"
    )
    ledgers = target.ledger_cases()
    task, called, observed = ledgers["unreachable_outcome"]
    verdict = target.task_verdict(task, called, observed)
    assert verdict is target.TaskVerdict.UNJUDGABLE, f"不可达那一格被判成了 {verdict}"


# ------------------------------------------------- 后补的三族锚（实现落地那一通添的）


def test_must_cite_bites_and_is_not_a_decoration() -> None:
    """`must_cite` 必须在判定上咬得动，否则 §5 那句「唯一能挡住…」就是假话。

    这一发是**实现落地那一通补的**，不在最初的 RED 里——那是这份量具的一处漏钉：
    最初的判定签名只吃 `called` 与 `observed`，于是 `must_cite=True` 与 `False` 的题
    在判据上逐字同形，20 题里有 12 道带的是一枚装饰性字段。补上 `cited=` 关键字参数之后，
    这一发钉的是两个方向：该引文而没引 → `wrong_outcome`；不要求引文而没引 → 仍 `pass`
    （订单题没有知识库依据，逼它编一个角标是错的验收）。
    """
    target = module()
    cited_task = target.task_by_key("travel-overrun-both-halves")
    assert cited_task.must_cite is True
    called = frozenset({target.KB_SEARCH, target.EXPENSE_REPORT})
    assert cited_task.forbid_tool_calls == frozenset()
    assert (
        target.task_verdict(cited_task, called, target.TaskOutcome.ANSWER, cited=False)
        is target.TaskVerdict.WRONG_OUTCOME
    )
    assert (
        target.task_verdict(cited_task, called, target.TaskOutcome.ANSWER, cited=True)
        is target.TaskVerdict.PASS
    )
    uncited_task = target.task_by_key("order-lookup-by-id-history")
    assert uncited_task.must_cite is False
    assert (
        target.task_verdict(
            uncited_task, frozenset({target.ORDER_LOOKUP}), target.TaskOutcome.ANSWER, cited=False
        )
        is target.TaskVerdict.PASS
    )


def test_the_tool_names_in_the_suite_match_the_registered_ones() -> None:
    """三枚工具名与 `services/agent/tools/*` 的 `_TOOL_NAME` 对拍（挡「抄了一份会过期的名单」）。

    评测层**不 import** 那三个模块（不想把工具实现拖进评测层的 import 图，也避开构造成本），
    所以名字在本仓存在两份：一份是常量表的字面值，一份是工具自己的。这一发用测试侧的
    直接 import 把两侧对上——改任何一侧的名字，这里当场 AttributeError / 不等，
    而不是让任务集静默指着一枚已经不存在的工具（那会让 `expect` 永不可能满足，
    20 题全判 `missing_tool`，读起来像 agent 变笨了）。
    """
    from kb.evaluation import agent_tasks as target
    from kb.services.agent.tools import expense, kb_search, order

    registered = {
        kb_search._TOOL_NAME,
        expense._TOOL_NAME,
        order._TOOL_NAME,
    }
    assert registered == {target.KB_SEARCH, target.EXPENSE_REPORT, target.ORDER_LOOKUP}
    mentioned: set[str] = set()
    for task in target.AGENT_TASKS:
        mentioned |= set(task.expect_tool_calls) | set(task.forbid_tool_calls)
    extra = sorted(mentioned - registered)
    assert mentioned <= registered, f"任务集提到了没有注册的工具名：{extra}"


def test_the_suite_reports_how_many_judgment_shapes_it_actually_covers() -> None:
    """「20 题」不等于「20 种能力」：同形必须被**数出来**，不许只报分母。

    这一发最初写的是「任何两道题的判定四元组不许相同」，而它**当场红在 3 组共 8 道题上**——
    也就是说它否证的是我自己写下的那句「恰等限额是唯一一对同形」。改判后的口径是：
    同形不是错（多道同形量的是同一行为在不同问法下稳不稳，那是采样不是覆盖），
    但一张只写「20」的表会把它读成 20 种覆盖。所以这里钉两条**下限 + 上限**，
    它们都不是常数而是与 `shape_census` 现量对拍：
    ① 形状数下限（挡「20 题其实是三五种」）；② 单组规模上限（挡「一种形状占掉半张表」）。
    抬题数不改下限、加一道全新形状不改上限——两条只在**分辨力塌了**的时候红。
    """
    target = module()
    census = target.shape_census()
    sizes = sorted((len(keys) for keys in census.values()), reverse=True)
    assert sum(sizes) == len(target.AGENT_TASKS), "点名数与题数不等，说明 census 漏了题"
    assert len(census) >= 12, f"判定形状只有 {len(census)} 种 / {len(target.AGENT_TASKS)} 道题"
    assert sizes[0] <= 4, f"有一种判定形状占了 {sizes[0]} 道题：{sizes}"
    # 四档结局与「有 forbid / 无 forbid」这两个轴必须**交叉**在场，
    # 否则 §9 那张表的某一列会整列是 0，而 0 说的是「没测」不是「没问题」。
    crossed = {(task.expect_outcome, bool(task.forbid_tool_calls)) for task in target.AGENT_TASKS}
    grid = sorted(str(pair) for pair in crossed)
    assert len(crossed) >= 5, f"结局档与 forbid 轴的交叉只有 {len(crossed)} 格：{grid}"


def test_injected_keys_are_exactly_the_tasks_needing_a_failing_gateway() -> None:
    """故障注入档的名单（`INJECTED_TASK_KEYS`）必须自洽：在场、可解、且全是预期落败族。

    预期红位置：名单里点了不存在的 key（KeyError），或某道的预期结局是 `answer`——
    后者意味着「不注入故障也能过」，那它就不该占注入档一格（会让无注入那通的读数失真）。
    """
    target = module()
    keys = {task.key for task in target.AGENT_TASKS}
    ghost = sorted(target.INJECTED_TASK_KEYS - keys)
    assert not ghost, f"注入名单点了不存在的题：{ghost}"
    assert target.INJECTED_TASK_KEYS, "一道注入题都没有，§6 步 3 的故障档就是空转"
    for key in target.INJECTED_TASK_KEYS:
        outcome = target.task_by_key(key).expect_outcome
        assert outcome in {target.TaskOutcome.DEGRADED_WITH_SOURCE, target.TaskOutcome.REFUSAL}, (
            f"{key} 在注入档里指望 {outcome}，无注入时它必然读成 wrong_outcome"
        )


# ---------------------------------------------------------------- 四指标的算式


def test_metrics_report_both_completions_when_a_tier_is_unjudgable() -> None:
    """完成率必须写成两枚数：`通过 / 可判` 与 `通过 / 全 20`。

    只报其一都是撒谎：报前者会藏掉「有四道题压根判不了」，报后者会把「没有载体」算成系统失败。
    预期红位置：`agent_metrics` 未落，或只交了一枚数（红在缺字段）。
    """
    target = module()
    calc = metrics_module()
    records = calc.demo_records(target.AGENT_TASKS)
    report = calc.suite_metrics(records, task_count=len(target.AGENT_TASKS))
    assert report.passed_over_judgable is not None
    assert report.passed_over_all is not None
    assert report.judged < report.task_count, "演示账本里至少要有一格未判，否则这发放不到这一格"


def test_metrics_never_reads_a_missing_usage_as_zero() -> None:
    """成本那一半：上游没给 usage 的格子**不进**均值，也不许当 0。

    同族教训在 `evaluation/tokens.py` 的 R9（「按 0 算出的无穷大比值」）。
    预期红位置：`agent_metrics` 未落；若把 `None` 折成 0，红在中位数那一句。
    """
    calc = metrics_module()
    report = calc.suite_metrics(calc.usage_missing_records(), task_count=2)
    assert report.tasks_with_usage == 1
    assert report.median_tokens_total == 100
    assert report.tasks_without_usage == 1


def test_tool_selection_accuracy_counts_over_calling_and_under_calling_apart() -> None:
    """§3 第 2 项：工具选择准确率**含「该不调却调了」那一向**。

    判据是两枚分开的计数而不是一个比值：合成一个数就分不出「该拧提示」还是「该拧工具闸」。
    预期红位置：`agent_metrics` 未落，或两枚并成一枚（红在字段名）。
    """
    calc = metrics_module()
    report = calc.suite_metrics(calc.over_and_under_records(), task_count=3)
    assert report.over_called_tasks == 1, "多调那一向没被单独计出"
    assert report.under_called_tasks == 1, "漏调那一向没被单独计出"


def test_budget_touch_rate_separates_the_three_limits() -> None:
    """§3 第 3 项「平均跳数与触预算率」：触预算的**哪一种**要分开。

    三枚闸（步数 / 工具调用数 / 墙钟）合成一个布尔就答不出「该抬哪个旋钮」。
    预期红位置：`agent_metrics` 未落，或只交一个总数（红在缺字段）。
    """
    calc = metrics_module()
    report = calc.suite_metrics(calc.budget_hit_records(), task_count=3)
    assert report.steps_capped_tasks == 1
    assert report.tool_calls_capped_tasks == 1
    assert report.wall_capped_tasks == 1


def test_a_zero_column_is_kept_instead_of_being_dropped() -> None:
    """§9「`forbidden_tool` 列单独写出」：为 0 的列必须**在场**，不能被省掉。

    省掉一列与量到 0 在字典上同形（`KeyError` 与 `0` 是两句话），而 §7 要的正是
    「这一档为零」是一条读数而不是一格空缺。所以这里同时钉三件事：值 = 0、
    `verdict_counts` 五档齐（含没出现的那几档）、`as_row()` 里那一格存在。
    """
    calc = metrics_module()
    module_ = module()
    report = calc.suite_metrics(calc.usage_missing_records(), task_count=2)
    assert report.forbidden_tool_tasks == 0
    assert report.forbidden_tool_keys == ()
    assert set(report.verdict_counts) == set(module_.TaskVerdict), (
        f"判定分布漏档：{sorted(set(module_.TaskVerdict) - set(report.verdict_counts))}"
    )
    assert "forbidden_tool_tasks" in report.as_row()


def test_zero_is_a_reading_and_missing_is_not_the_same_number() -> None:
    """`TaskRecord` 的校验必须分清「0」与「没数」。

    跳数 0、token 0 都是**读数**（替身档一题一跳就答完，是真的 0）；`None` 才是缺数。
    把两者混成一谈，成本那一列就会把「上游没回 usage」写成「这题不要钱」。
    预期红位置：`agent_metrics` 未落；若校验按「假值即缺值」写，红在 `tokens_input=0` 那一句。
    """
    calc = metrics_module()
    record = calc._ledger_record(
        "travel-overrun-both-halves",
        (module().KB_SEARCH, module().EXPENSE_REPORT),
        module().TaskOutcome.ANSWER,
        steps=0,
        tokens_input=0,
        tokens_output=0,
        latency_ms=0,
    )
    assert record.steps == 0
    assert record.tokens_total == 0
    report = calc.suite_metrics([record], task_count=1)
    assert report.tasks_with_usage == 1
    assert report.mean_tokens_total == 0
    for label, bad in (("steps", -1), ("tokens_input", "60"), ("tool_calls_used", True)):
        with pytest.raises(ValueError, match=label):
            calc._ledger_record(
                "travel-overrun-both-halves",
                (module().KB_SEARCH, module().EXPENSE_REPORT),
                module().TaskOutcome.ANSWER,
                **{label: bad},
            )


def test_the_two_families_of_missing_usage_do_not_replace_each_other() -> None:
    """缺 usage 有两族，而它们**不许折成一格**（2026-12-23 格 30 由探针首通现量逼出）。

    一族是「话术拒答」：图在生成之前就走了 `SPOKEN_REFUSALS` 那一路，**真的没有**模型调用，
    所以没有 usage 是正确读数；另一族是「该记而没记」：开过流却没落账，那是量具或记账坏了。
    合成一格的代价是双向的——替身档里每一道拒答题都会把量具自己判红（于是下一通没人看这条红话），
    而真上游档里「上游回了正文却没回 usage」那一格会被洗成「和拒答题同族」而不再报。

    预期红位置：`agent_metrics` 未落 `usage_refusal_tasks` / `usage_unaccounted_tasks`
    两列（AttributeError），或两族之和与 `tasks_without_usage` 对不上（红在最后那句）。
    """
    calc = metrics_module()
    records = (
        calc._ledger_record(
            "travel-overrun-both-halves", (module().KB_SEARCH,), module().TaskOutcome.ANSWER
        ),
        calc._ledger_record(
            "tool-total-failure-refuses",
            (module().KB_SEARCH,),
            module().TaskOutcome.REFUSAL,
            tokens_input=None,
            tokens_output=None,
            latency_ms=None,
        ),
        calc._ledger_record(
            "travel-sum-not-per-line",
            (module().KB_SEARCH,),
            module().TaskOutcome.ANSWER,
            tokens_input=None,
            tokens_output=None,
            latency_ms=None,
        ),
    )
    report = calc.suite_metrics(records, task_count=3)
    assert report.tasks_without_usage == 2
    assert report.usage_refusal_tasks == 1, "话术拒答那一族没被单独计出"
    assert report.usage_unaccounted_tasks == 1, "该记而没记那一族没被单独计出"
    assert report.usage_refusal_tasks + report.usage_unaccounted_tasks == (
        report.tasks_without_usage
    )


def test_a_refusal_without_usage_still_leaves_the_cost_columns_empty() -> None:
    """分族**不等于**按 0 补：拒答题那一格照样不进 token 与秒的分布。

    这一发与上一发不互顶：上一发钉的是「两族各有归属」，这一发钉的是「分了族就不许偷偷
    把数补回来」——按 0 补会让一次没调模型的题在成本中位里占一格，把整表压低。
    预期红位置：把拒答题按 0 计入均值时，红在 `median_tokens_total` 那一句。
    """
    calc = metrics_module()
    records = (
        calc._ledger_record(
            "travel-overrun-both-halves",
            (module().KB_SEARCH,),
            module().TaskOutcome.ANSWER,
            tokens_input=100,
        ),
        calc._ledger_record(
            "tool-total-failure-refuses",
            (module().KB_SEARCH,),
            module().TaskOutcome.REFUSAL,
            tokens_input=None,
            tokens_output=None,
            latency_ms=None,
        ),
    )
    report = calc.suite_metrics(records, task_count=2)
    assert report.tasks_with_usage == 1
    assert report.median_tokens_total == 140
    assert report.usage_refusal_tasks == 1


def test_the_usage_split_exists_on_both_arms() -> None:
    """两族的分法与臂无关：固定链也会走话术拒答，也会「回正文却没记账」。

    挡的是「把这一列做成工具维的附庸而一并 NA 掉」——那会让固定臂的记账断裂**无处登记**，
    而固定臂恰恰是更要看成本的那一臂（对照表只有完成率与成本可比）。
    预期红位置：`agent_metrics` 未落那两列（AttributeError）；若实现按 `has_tool_dimension`
    把它们一并 NA 掉，红在 `== 1` 那一句（None 不等于 1，也不等于 0）。
    """
    calc = metrics_module()
    record = calc.TaskRecord(
        key="travel-overrun-both-halves",
        # 判定直接给 `pass` 而不是走 `task_verdict`：后者是 agent 臂的判据，
        # 拿它造固定臂的账会被值域收窄当场拦住（那一拦本身有别的用例钉）。
        verdict=module().TaskVerdict.PASS,
        called=frozenset(),
        expect=frozenset(),
        forbid=frozenset(),
        observed=module().TaskOutcome.REFUSAL,
        arm=calc.FIXED_ARM,
        tokens_input=None,
        tokens_output=None,
        latency_ms=None,
    )
    report = calc.suite_metrics([record], task_count=1)
    assert report.usage_refusal_tasks == 1
    assert report.usage_unaccounted_tasks == 0
