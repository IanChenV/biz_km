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

**报表有两根正交的轴，别折成一根**：`arm` 说「这一格走的是哪条链」（`agent` = 装了那张图，
`fixed` = 同题走 `services/generation/answer.py` 的固定管线），而「客户端是桩还是真的」那一维
叫 `tier`，**住探针**、不进这里。把真上游做成第三臂会让「完成率」在同一列上有两种定义
（它是同一条图换客户端，不是另一条链）。固定臂**没有工具面**，于是工具、跳数、触预算那十二列
在它那里是 `None` 而不是 0 也不是 1.0 —— `_ratio` 早就定了「0.0 说一题没通过、1.0 说全过了、
None 说没有分母」三档，本格把同一口径从**一格**扩到**整维**；`verdict_counts` 的键集也按臂收窄
（留 0 会与 `missing_tool_tasks = None` 自相矛盾）。两臂的账**混进一叠当场抛**，不折中。

**「轴」这个词在本模块有两族用法，别互相顶替**：上面那句说的是**臂与档**（两条链 / 两种客户端），
而 2026-12-24 格 47 加的 `content` 叫**内容轴**——它是「一格的判定」与「一格的正文」之间的
第三根维度，两臂都有载体（不像工具面）。它与报表的关系只有一条：另立三列计数
（`content_counts`），**不进任何一格已有指标的分子或分母**。这条是「正交」在代码上唯一的形状，
故由 `test_the_content_axis_never_moves_the_completion_rate` 钉而不是写在注释里。

跳数与成本都是**分布**不是标量：这里交中位数与均值两把，因为一次烧穿预算的 runaway
会把均值单独拉成一个不像真的数，而中位数会把它藏起来——两把都在，读者自己看得出分叉。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from statistics import mean, median
from types import MappingProxyType
from typing import Final

from kb.evaluation.agent_tasks import (
    EXPENSE_REPORT,
    KB_SEARCH,
    ORDER_LOOKUP,
    AgentTask,
    ContentAxis,
    TaskOutcome,
    TaskVerdict,
    task_by_key,
    task_verdict,
)
from kb.evaluation.miss_cause import MissCause

__all__ = [
    "AGENT_ARM",
    "ARMS",
    "FIXED_ARM",
    "FIXED_VERDICTS",
    "TaskRecord",
    "TaskReport",
    "budget_hit_records",
    "demo_records",
    "over_and_under_records",
    "suite_metrics",
    "usage_missing_records",
]


#: 两臂名。**没有第三臂**：真上游不是臂而是臂内的一档（同一条图、不同的客户端），
#: 把它做成第三臂会让「完成率」这一列在两处不同定义——那一维叫 `tier`，住探针。
AGENT_ARM: Final = "agent"
FIXED_ARM: Final = "fixed"
ARMS: Final[frozenset[str]] = frozenset({AGENT_ARM, FIXED_ARM})

#: 固定臂判定值域收窄后的三档（见 `agent_tasks.fixed_verdict`）。报表按这一族渲染
#: `verdict_counts`——把「这一臂压根没有那一档」渲染成 0，与「量过了、零格」同形（规矩 10）。
FIXED_VERDICTS: Final[tuple[TaskVerdict, ...]] = (
    TaskVerdict.PASS,
    TaskVerdict.WRONG_OUTCOME,
    TaskVerdict.UNJUDGABLE,
)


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

    `arm` 是**这一格走的是哪条链**（`AGENT_ARM` / `FIXED_ARM`），与「客户端是桩还是真的」无关
    （那一维叫 `tier`，住探针）。它排在字段末尾而不动前六列：前六列是任务书 §5 的对外契约。
    **固定臂上的 `steps` / `tool_calls_used` / `called` 是占位不是读数**——那条链没有这些维度，
    单条记录看不出区别，所以只有 `suite_metrics` 按臂 NA 掉才是对的口径；
    别把一条 `TaskRecord` 单独抄进台账当「固定管线的跳数」。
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
    arm: str = AGENT_ARM
    #: 答案正文那一维（2026-12-24 格 47）。**默认 `NA` 而不是 `MISS`**：`miss` 是一句断言
    #: （「查过了，正文里没有那个值」），而一份没写过这一列的账没有资格说它。
    #: 排在 `arm` 之后、不进前六列：前六列是任务书 §5 的对外契约，位置被人按序构造。
    #: 它**不参与 `verdict` 的任何一格**——`suite_metrics` 只另立三列计数（见 `content_counts`）。
    content: ContentAxis = ContentAxis.NA
    #: 漏调的**成因档**（2026-12-24 格 49）。只在 `verdict is MISSING_TOOL` 那一格非空，
    #: 且**不进任何分母**——它是那一行的注脚而不是第六枚判定（与 `content` 同一律）。
    #: 三值各有归属，不许互相顶替：`None` = 「没量成因」（调用方没递结构量），
    #: `ANCHORLESS_UNSEPARABLE` = 「量了，但我方没有判『题集』那一档的载体」，
    #: 其余三档 = 一条**结论**。把前者并进后者就是拿一格空格冒充一条读数（规矩 10）。
    miss_cause: MissCause | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "called", frozenset(self.called))
        object.__setattr__(self, "expect", frozenset(self.expect))
        object.__setattr__(self, "forbid", frozenset(self.forbid))
        object.__setattr__(self, "degraded_codes", tuple(self.degraded_codes))
        try:
            object.__setattr__(self, "content", ContentAxis(self.content))
        except ValueError:
            raise ValueError(
                f"内容轴只有 {[m.value for m in ContentAxis]} 三档，收到 {self.content!r}——"
                "值域外的写法在这里就拦住，别让报表去够一个不存在的 .value"
                "（`StrEnum` 上 'hit' 与 HIT 等值成立，越晚发现越像报表的 bug）"
            ) from None
        if self.miss_cause is not None:
            try:
                object.__setattr__(self, "miss_cause", MissCause(self.miss_cause))
            except ValueError:
                raise ValueError(
                    f"漏调成因只有 {[m.value for m in MissCause]} 五档，收到 {self.miss_cause!r}"
                    "——新加一档要连 `classify_miss` 的语句序一起想，别在这里先收一个陌生名"
                ) from None
            if self.verdict is not TaskVerdict.MISSING_TOOL:
                raise ValueError(
                    f"只有 missing_tool 那一格有成因，收到 verdict={self.verdict.value} + "
                    f"miss_cause={self.miss_cause.value}——一条通过的题挂着漏调成因，"
                    "报表就会把注脚读成分数（格 28 那次顶码的同族）"
                )
        if self.arm not in ARMS:
            raise ValueError(
                f"臂只有 {sorted(ARMS)} 两枚，收到 {self.arm!r}——"
                "写错一臂会让这条记录被折进另一臂的表里，而两臂的分母来自两条链"
            )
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
    # 四档失败各有归属：这张表按 §7 逐档列出，`forbidden_tool` 那一列即便为 0 也必须在场。
    # 「为 0」与「这一臂没有那一档」是两件事：固定臂上它们是 **None**（见末尾 `arm` 那段）。
    forbidden_tool_tasks: int | None
    missing_tool_tasks: int | None
    wrong_outcome_tasks: int
    unjudgable_tasks: int
    forbidden_tool_keys: tuple[str, ...] | None
    # 指标 2：工具选择准确率（两向分开）
    over_called_tasks: int | None
    under_called_tasks: int | None
    tool_selection_accuracy: float | None
    # 指标 3：平均跳数与触预算率（三枚闸分开）
    mean_steps: float | None
    mean_tool_calls: float | None
    steps_capped_tasks: int | None
    tool_calls_capped_tasks: int | None
    wall_capped_tasks: int | None
    budget_hit_tasks: int | None
    # 指标 4：每任务成本（token + 秒），缺 usage 的格不进均值
    tasks_with_usage: int
    tasks_without_usage: int
    # 缺 usage 分两族（2026-12-23 格 30 由探针首通现量逼出）：**话术拒答**那一路在生成之前就走，
    # 压根没有模型调用，所以没有 usage 是正确读数；**未记**才是「开了流却没落账」= 量具坏。
    # 两族之和 == `tasks_without_usage`。折成一格是双向的坏：替身档里每道拒答题都会把量具自己
    # 判红（红过三次就没人看这条红话），而真上游那一格会被洗进「和拒答题同族」而不再报。
    usage_refusal_tasks: int
    usage_unaccounted_tasks: int
    median_tokens_total: int | float | None
    mean_tokens_total: float | None
    median_latency_ms: int | float | None
    mean_latency_ms: float | None
    # 判定分布（§9 那张表要按档抄，别让人从四个数反推）。
    # 刻意**不给默认值**：漏交它是 TypeError 而不是一份「五档全零」的空表——后者读起来像量过了。
    # 固定臂只交三档（`FIXED_VERDICTS`）：工具那两档不在键里，因为那一臂的判定值域里没有它们。
    verdict_counts: Mapping[TaskVerdict, int]
    # 内容轴三档各一枚（2026-12-24 格 47）。与 `verdict_counts` 同律：**刻意无默认值**——
    # 漏交它是 TypeError，而不是一份「三档全零」的空表（三档全零在算式上不可能：和数必须
    # == 条数，所以那份空表说的是一件不存在的事）。也**不按臂收窄**：工具面在固定臂没有载体，
    # 而内容面两臂都有——那条链同样交回一段正文。这一列不进上面任何一格的分子或分母。
    content_counts: Mapping[ContentAxis, int]
    # 这一张表来自哪条链。两臂的数**不许折进同一张表**（`suite_metrics` 当场拒），
    # 所以它是表级的一列而不是行级的注脚。默认 `AGENT_ARM`：既有那些列的读法一字不变
    # （**刻意不报列数**——它没有闸读，加一列就静默变旧）。
    arm: str = AGENT_ARM

    def as_row(self) -> dict[str, object]:
        """给台账与探针的 VERDICT 段用的一份扁平字典（键名 == 字段名）。"""
        return {name: getattr(self, name) for name in self.__dataclass_fields__}


def _count_verdicts(records: Sequence[TaskRecord], arm: str) -> dict[TaskVerdict, int]:
    """按档计数。**值域按臂收窄**：固定臂只数它判定得出的那三档。

    为什么不是「五档都数、工具那两档恒 0」：那两格在表上与「量过了、一道没有」逐字同形，
    而对照表最需要的正是「这一格这条链答不了」。少了值域收窄，`missing_tool_tasks` 交 None
    而 `verdict_counts[MISSING_TOOL]` 交 0 会自相矛盾——同一件事在同一行里说两次两个答案。
    """
    reachable = TaskVerdict if arm == AGENT_ARM else FIXED_VERDICTS
    counts = dict.fromkeys(reachable, 0)
    for record in records:
        if record.verdict not in counts:
            raise ValueError(
                f"{record.key}：{arm} 臂的判定值域里没有 {record.verdict.value} 这一档 —— "
                "出现它说明臂名与判定来自两条不同的链（多半是拿 `task_verdict` 造了固定臂的账）"
            )
        counts[record.verdict] += 1
    return counts


def _count_axes(records: Sequence[TaskRecord]) -> dict[ContentAxis, int]:
    """内容轴三档各数一遍，**零也在场**。

    与判定那一族的两处差别都要说是刻意的：
    ① **不按臂收窄**——固定臂没有工具面，但两臂都交回正文，所以「这一格这条链答不了」
       那句话在这里不成立，收窄就等于把 §9 第三条要的那一格自己抹掉；
    ② **不并进任何分母**——完成率、工具准确率、跳数、成本四族一列都不动。
       这一族唯一的坏法就是「顺手让内容也扣一点分」，那会把两根轴折成一根。
    """
    counts = dict.fromkeys(ContentAxis, 0)
    for record in records:
        counts[record.content] += 1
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

    arms = {record.arm for record in records}
    if len(arms) > 1:
        raise ValueError(
            f"一叠账目里混了 {len(arms)} 条链：{sorted(arms)} —— 两臂的分母来自两条链，"
            "折成一张表会让每一列都读起来像同一次问答的两半"
        )
    arm = arms.pop() if arms else AGENT_ARM
    has_tool_dimension = arm == AGENT_ARM

    counts = _count_verdicts(records, arm)
    axes = _count_axes(records)
    unjudgable = counts[TaskVerdict.UNJUDGABLE]
    # 可判与通过都按**题**去重而不是按记录数：同一题跑两遍、一遍 unjudgable 一遍 pass，
    # 不该被算成两格（那会让验方差那一通的完成率随跑的次数涨）。
    judged = len({record.key for record in records if record.verdict is not TaskVerdict.UNJUDGABLE})
    passed_keys = {record.key for record in records if record.verdict is TaskVerdict.PASS}

    # 指标 2 与指标 3 整族在固定臂上**没有载体**：不是「算出 0」而是「这条链不产这种数」。
    over = sum(1 for record in records if record.over_called) if has_tool_dimension else None
    under = sum(1 for record in records if record.under_called) if has_tool_dimension else None
    exact = (
        sum(1 for record in records if not record.over_called and not record.under_called)
        if has_tool_dimension
        else None
    )

    steps = _ints(record.steps for record in records) if has_tool_dimension else []
    calls = _ints(record.tool_calls_used for record in records) if has_tool_dimension else []
    steps_capped = (
        sum(1 for record in records if record.steps_capped) if has_tool_dimension else None
    )
    calls_capped = (
        sum(1 for record in records if record.tool_calls_capped) if has_tool_dimension else None
    )
    wall_capped = sum(1 for record in records if record.wall_capped) if has_tool_dimension else None
    capped_keys = (
        {
            record.key
            for record in records
            if record.steps_capped or record.tool_calls_capped or record.wall_capped
        }
        if has_tool_dimension
        else None
    )

    token_totals = _ints(record.tokens_total for record in records)
    latencies = _ints(record.latency_ms for record in records)
    # 缺 usage 的两族按**结局**分而不按「有没有 token」分：后者正是待判的那一格。
    usage_refusal = sum(
        1
        for record in records
        if record.tokens_total is None and record.observed is TaskOutcome.REFUSAL
    )

    return TaskReport(
        task_count=denominator,
        judged=judged,
        passed=len(passed_keys),
        passed_over_judgable=_ratio(len(passed_keys), judged),
        passed_over_all=_ratio(len(passed_keys), denominator),
        forbidden_tool_tasks=(counts[TaskVerdict.FORBIDDEN_TOOL] if has_tool_dimension else None),
        missing_tool_tasks=counts[TaskVerdict.MISSING_TOOL] if has_tool_dimension else None,
        wrong_outcome_tasks=counts[TaskVerdict.WRONG_OUTCOME],
        unjudgable_tasks=unjudgable,
        forbidden_tool_keys=(
            tuple(
                sorted(
                    record.key for record in records if record.verdict is TaskVerdict.FORBIDDEN_TOOL
                )
            )
            if has_tool_dimension
            else None
        ),
        over_called_tasks=over,
        under_called_tasks=under,
        tool_selection_accuracy=_ratio(exact, denominator) if exact is not None else None,
        mean_steps=round(mean(steps), 4) if steps else None,
        mean_tool_calls=round(mean(calls), 4) if calls else None,
        steps_capped_tasks=steps_capped,
        tool_calls_capped_tasks=calls_capped,
        wall_capped_tasks=wall_capped,
        budget_hit_tasks=len(capped_keys) if capped_keys is not None else None,
        tasks_with_usage=len(token_totals),
        tasks_without_usage=len(records) - len(token_totals),
        usage_refusal_tasks=usage_refusal,
        usage_unaccounted_tasks=len(records) - len(token_totals) - usage_refusal,
        median_tokens_total=median(token_totals) if token_totals else None,
        mean_tokens_total=round(mean(token_totals), 4) if token_totals else None,
        median_latency_ms=median(latencies) if latencies else None,
        mean_latency_ms=round(mean(latencies), 4) if latencies else None,
        verdict_counts=MappingProxyType(counts),
        content_counts=MappingProxyType(axes),
        arm=arm,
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
