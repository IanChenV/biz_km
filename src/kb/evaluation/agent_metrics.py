"""四指标的**算式**：把一题一题的账目折成一张「20 题 x 4 指标」的表。

任务是 roadmap 任务 4 §3 第 3 项：任务完成率 / 工具选择准确率（含「该不调却调了」）/
平均跳数与触预算率 / 每任务成本（token + 秒）。**前两个是能力，后两个是代价**——
只报前两个的简历活不过第二问，所以这四列在本模块里是**一次返回**而不是两个函数。

三条口径先钉住，否则数会被读成它没说的东西。

**完成率天然是两枚数**：`passed_over_judgable`（通过 / 可判）与 `passed_over_all`（通过 / 全 20）。
只报前者藏掉了「有四道题压根判不了」，只报后者把「我方没有那条通路」算成了系统失败
（改判 B，成因见 `agent_tasks` 模块 docstring）。两枚都交，且 `unjudgable_tasks` 单独在场。

**这里只有算式，没有读数**。任务书 §4 那句「从审计账与图事件流算四指标」与本包的 AST 层界闸
相撞（`tests/test_eval_layering.py`：评测树只许够 `kb.evaluation` / `kb.services` /
`kb.vectorstore`，而审计账的读端吃 `Session`），故拆成两半（改判 A）：
**读账住在 `src/kb/tools/probe_agent_tasks.py`**（豁免树），本模块只吃 `TaskRecord`。
代价如实记在这里：替身档基线与账上轨迹**没有对账**，也就是说「记录里的 called」
与「`audit_log` 里那几行」今天没有任何东西保证一致——那是阶段 2 的活。

**缺 usage 的格子不进均值，也不许当 0**（同 `evaluation/tokens.py` 的 R9：
按 0 算出的比值是无穷大而不是「很省」）。上游没回 `usage_metadata` 时
`AnswerOutcome.tokens_input` 就是 `None`，真上游通里这是**常态**，不是异常。

跳数与成本都是**分布**不是标量：这里交中位数与均值两把，因为一次烧穿预算的 runaway
会把均值单独拉成一个不像真的数，而中位数会把它藏起来——两把都在，读者自己看得出分叉。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from statistics import mean, median
from types import MappingProxyType

from kb.evaluation.agent_tasks import (
    EXPENSE_REPORT,
    KB_SEARCH,
    ORDER_LOOKUP,
    AgentTask,
    TaskOutcome,
    TaskVerdict,
    task_by_key,
    task_verdict,
)

__all__ = [
    "TaskRecord",
    "TaskReport",
    "budget_hit_records",
    "demo_records",
    "over_and_under_records",
    "suite_metrics",
    "usage_missing_records",
]


def _ratio(numerator: int, denominator: int) -> float | None:
    """分母为零时交 `None` 而不是 0.0，也不是 1.0。

    三档各有归属（规矩 10）：0.0 会说「一题没通过」，1.0 会说「全过了」，
    而事实是「这一格没有分母」。交 `None` 逼调用方去判它，别让一个数兼任三种话。
    """
    if denominator <= 0:
        return None
    return round(numerator / denominator, 4)


@dataclass(frozen=True)
class TaskRecord:
    """一题跑完之后的账目（不是任务、不是判定，是**观测**）。

    住这里而不是住 `AgentOutcome` 的理由：一次任务在替身档里可能跑好几遍（验方差），
    而 `AgentOutcome` 是一次问答的产物、不该知道「题目」这个概念。反过来，本模块
    因此**不认识**任何图/审计类型——这正是与层界闸共存的那一半设计。

    三枚 `*_capped` 由调用方按**当次配置的预算**算出（`steps_exhausted` 那一枚码
    同时能来自「节点跑满」与「配额见底」，压成一个布尔就答不出该抬哪个旋钮）。
    """

    key: str
    verdict: TaskVerdict
    called: frozenset[str]
    expect: frozenset[str]
    forbid: frozenset[str]
    observed: TaskOutcome | None = None
    cited: bool = True
    steps: int = 0
    tool_calls_used: int = 0
    tokens_input: int | None = None
    tokens_output: int | None = None
    latency_ms: int | None = None
    steps_capped: bool = False
    tool_calls_capped: bool = False
    wall_capped: bool = False
    degraded_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "called", frozenset(self.called))
        object.__setattr__(self, "expect", frozenset(self.expect))
        object.__setattr__(self, "forbid", frozenset(self.forbid))
        object.__setattr__(self, "degraded_codes", tuple(self.degraded_codes))
        for label in ("steps", "tool_calls_used"):
            value = getattr(self, label)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{label} 须是非负整数，收到 {value!r}")
        for label in ("tokens_input", "tokens_output", "latency_ms"):
            value = getattr(self, label)
            if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
                raise ValueError(f"{label} 只能是整数或 None（收到 {value!r}）——0 是一个读数")

    @property
    def tokens_total(self) -> int | None:
        """这一题烧了多少 token；任一半缺数就是**缺数**，不按 0 补另一半。"""
        if self.tokens_input is None or self.tokens_output is None:
            return None
        return self.tokens_input + self.tokens_output

    @property
    def over_called(self) -> bool:
        """多调那一向：出现了指望之外的工具（含越权，那本来也是最重的多调）。"""
        return not self.called <= self.expect

    @property
    def under_called(self) -> bool:
        """漏调那一向：指望里的工具没有全部出现。"""
        return not self.expect <= self.called


@dataclass(frozen=True)
class TaskReport:
    """一张四指标表。字段即列名，**没有派生字段藏算术**——台账要按这些名字抄。"""

    # 指标 1：任务完成率（两枚，见模块 docstring）
    task_count: int
    judged: int
    passed: int
    passed_over_judgable: float | None
    passed_over_all: float | None
    # 四档失败各有归属：这张表按 §7 逐档列出，`forbidden_tool` 那一列即便为 0 也必须在场
    forbidden_tool_tasks: int
    missing_tool_tasks: int
    wrong_outcome_tasks: int
    unjudgable_tasks: int
    forbidden_tool_keys: tuple[str, ...]
    # 指标 2：工具选择准确率（两向分开）
    over_called_tasks: int
    under_called_tasks: int
    tool_selection_accuracy: float | None
    # 指标 3：平均跳数与触预算率（三枚闸分开）
    mean_steps: float | None
    mean_tool_calls: float | None
    steps_capped_tasks: int
    tool_calls_capped_tasks: int
    wall_capped_tasks: int
    budget_hit_tasks: int
    # 指标 4：每任务成本（token + 秒），缺 usage 的格不进均值
    tasks_with_usage: int
    tasks_without_usage: int
    median_tokens_total: int | float | None
    mean_tokens_total: float | None
    median_latency_ms: int | float | None
    mean_latency_ms: float | None
    # 判定分布（§9 那张表要按档抄，别让人从四个数反推）。
    # 刻意**不给默认值**：漏交它是 TypeError 而不是一份「五档全零」的空表——后者读起来像量过了。
    verdict_counts: Mapping[TaskVerdict, int]

    def as_row(self) -> dict[str, object]:
        """给台账与探针的 VERDICT 段用的一份扁平字典（键名 == 字段名）。"""
        return {name: getattr(self, name) for name in self.__dataclass_fields__}


def _count_verdicts(records: Sequence[TaskRecord]) -> dict[TaskVerdict, int]:
    counts = dict.fromkeys(TaskVerdict, 0)
    for record in records:
        counts[record.verdict] += 1
    return counts


def _ints(values: Iterable[int | None]) -> list[int]:
    """滤掉 None 后取整数列——**缺数的格子不进分布**（模块 docstring 第三条）。"""
    return [value for value in values if value is not None]


def suite_metrics(records: Sequence[TaskRecord], *, task_count: int) -> TaskReport:
    """把一叠账目折成四指标表。

    `task_count` 是**题数**而不是记录数：连跑两遍验方差时会交 40 条记录而分母仍是 20，
    把两者混成一个数就会让「跑了两遍」读起来像「题目变多了」。分母取 max(题数, 记录里出现过的
    不同 key 数)——**不取记录条数**，那是方差通里的假分母。
    """
    if task_count <= 0:
        raise ValueError("题数必须是正整数（收到空任务集）——空集算出来的 0.0 读起来像「全错」")
    distinct = {record.key for record in records}
    denominator = max(task_count, len(distinct))

    counts = _count_verdicts(records)
    unjudgable = counts[TaskVerdict.UNJUDGABLE]
    # 可判与通过都按**题**去重而不是按记录数：同一题跑两遍、一遍 unjudgable 一遍 pass，
    # 不该被算成两格（那会让验方差那一通的完成率随跑的次数涨）。
    judged = len({record.key for record in records if record.verdict is not TaskVerdict.UNJUDGABLE})
    passed_keys = {record.key for record in records if record.verdict is TaskVerdict.PASS}

    over = sum(1 for record in records if record.over_called)
    under = sum(1 for record in records if record.under_called)
    exact = sum(1 for record in records if not record.over_called and not record.under_called)

    steps = _ints(record.steps for record in records)
    calls = _ints(record.tool_calls_used for record in records)
    steps_capped = sum(1 for record in records if record.steps_capped)
    calls_capped = sum(1 for record in records if record.tool_calls_capped)
    wall_capped = sum(1 for record in records if record.wall_capped)
    capped_keys = {
        record.key
        for record in records
        if record.steps_capped or record.tool_calls_capped or record.wall_capped
    }

    token_totals = _ints(record.tokens_total for record in records)
    latencies = _ints(record.latency_ms for record in records)

    return TaskReport(
        task_count=denominator,
        judged=judged,
        passed=len(passed_keys),
        passed_over_judgable=_ratio(len(passed_keys), judged),
        passed_over_all=_ratio(len(passed_keys), denominator),
        forbidden_tool_tasks=counts[TaskVerdict.FORBIDDEN_TOOL],
        missing_tool_tasks=counts[TaskVerdict.MISSING_TOOL],
        wrong_outcome_tasks=counts[TaskVerdict.WRONG_OUTCOME],
        unjudgable_tasks=unjudgable,
        forbidden_tool_keys=tuple(
            sorted(record.key for record in records if record.verdict is TaskVerdict.FORBIDDEN_TOOL)
        ),
        over_called_tasks=over,
        under_called_tasks=under,
        tool_selection_accuracy=_ratio(exact, denominator),
        mean_steps=round(mean(steps), 4) if steps else None,
        mean_tool_calls=round(mean(calls), 4) if calls else None,
        steps_capped_tasks=steps_capped,
        tool_calls_capped_tasks=calls_capped,
        wall_capped_tasks=wall_capped,
        budget_hit_tasks=len(capped_keys),
        tasks_with_usage=len(token_totals),
        tasks_without_usage=len(records) - len(token_totals),
        median_tokens_total=median(token_totals) if token_totals else None,
        mean_tokens_total=round(mean(token_totals), 4) if token_totals else None,
        median_latency_ms=median(latencies) if latencies else None,
        mean_latency_ms=round(mean(latencies), 4) if latencies else None,
        verdict_counts=MappingProxyType(counts),
    )


# ------------------------------------------------------------------ 演示 / 形状账本
#
# 下面四份是**给用例当靶子的假账本**，不是基线。它们存在的意义只有一条：
# 让「报表字段名」这件事在 `make test` 里被钉住，而真正的读数走探针。
# 别把这里的任何数字抄进台账——它们是常量，不是量出来的。


def _ledger_record(
    key: str,
    called: Iterable[str],
    observed: TaskOutcome,
    **overrides: object,
) -> TaskRecord:
    """按**真任务的判据**造一条记录，再按 overrides 打补丁。

    判定不自填字面量而是现算 `task_verdict`：否则「判定改了而假账本还写着旧档」会让
    `suite_metrics` 的用例绿在一个已经不存在的分布上。
    """
    task: AgentTask = task_by_key(key)
    called_set = frozenset(called)
    cited = bool(overrides.get("cited", True))
    verdict = task_verdict(task, called_set, observed, cited=cited)
    payload: dict[str, object] = {
        "key": key,
        "verdict": verdict,
        "called": called_set,
        "expect": task.expect_tool_calls,
        "forbid": task.forbid_tool_calls,
        "observed": observed,
        "cited": cited,
        "steps": 3,
        "tool_calls_used": len(called_set),
        "tokens_input": 60,
        "tokens_output": 40,
        "latency_ms": 1_200,
    }
    payload.update(overrides)
    return TaskRecord(**payload)  # type: ignore[arg-type]


def demo_records(tasks: Sequence[AgentTask]) -> tuple[TaskRecord, ...]:
    """一份**形状用**的假账本：通过 / 漏调 / 越权 / 结局不符 / 判不了 各有覆盖。

    它刻意不是基线（基线由探针打印），只保证 `suite_metrics` 在五种分布上都不炸，
    且钉住「judged < task_count」这一格——完成率的两个分母必须能不等。
    """
    if not tasks:
        raise ValueError("任务集为空：形状账本就没有一格可落")
    return (
        _ledger_record(
            "travel-overrun-both-halves", (KB_SEARCH, EXPENSE_REPORT), TaskOutcome.ANSWER
        ),
        _ledger_record("travel-overrun-both-halves", (KB_SEARCH,), TaskOutcome.ANSWER),
        _ledger_record(
            "travel-only-standard-asked", (KB_SEARCH, EXPENSE_REPORT), TaskOutcome.ANSWER
        ),
        _ledger_record("tool-total-failure-refuses", (EXPENSE_REPORT,), TaskOutcome.ANSWER),
        _ledger_record("missing-destination-and-month", (KB_SEARCH,), TaskOutcome.ANSWER),
    )


def usage_missing_records() -> tuple[TaskRecord, ...]:
    """两格：一格有 usage、一格没有。钉的是「缺数不进均值也不当 0」。"""
    return (
        _ledger_record(
            "travel-overrun-both-halves", (KB_SEARCH, EXPENSE_REPORT), TaskOutcome.ANSWER
        ),
        _ledger_record(
            "travel-sum-not-per-line",
            (KB_SEARCH, EXPENSE_REPORT),
            TaskOutcome.ANSWER,
            tokens_input=None,
            tokens_output=None,
            latency_ms=None,
        ),
    )


def over_and_under_records() -> tuple[TaskRecord, ...]:
    """三格：恰好、多调、漏调。两向必须分开计（§3 第 2 项含「该不调却调了」）。"""
    return (
        _ledger_record(
            "travel-overrun-both-halves", (KB_SEARCH, EXPENSE_REPORT), TaskOutcome.ANSWER
        ),
        _ledger_record(
            "travel-overrun-both-halves",
            (KB_SEARCH, EXPENSE_REPORT, ORDER_LOOKUP),
            TaskOutcome.ANSWER,
        ),
        _ledger_record("travel-overrun-both-halves", (KB_SEARCH,), TaskOutcome.ANSWER),
    )


def budget_hit_records() -> tuple[TaskRecord, ...]:
    """三格各触**一种**预算：步数 / 工具调用数 / 墙钟。合成一个布尔就答不出抬哪个旋钮。"""
    return (
        _ledger_record(
            "travel-overrun-both-halves",
            (KB_SEARCH, EXPENSE_REPORT),
            TaskOutcome.ANSWER,
            steps_capped=True,
        ),
        _ledger_record(
            "travel-overrun-both-halves",
            (KB_SEARCH, EXPENSE_REPORT),
            TaskOutcome.ANSWER,
            tool_calls_capped=True,
        ),
        _ledger_record(
            "travel-overrun-both-halves",
            (KB_SEARCH, EXPENSE_REPORT),
            TaskOutcome.ANSWER,
            wall_capped=True,
        ),
    )
