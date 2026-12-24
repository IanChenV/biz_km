r"""量具那一族的**共享形状**：三档跑序、两枚判定集合、三枚结果值对象（2026-12-24 格 36 自立）。

**为什么单独一份**（这一份的存在理由与它的形状绑在一起，别说成「文件太大」）：
2026-12-23 格 34 把对照打印与完整性搬进 `agent_run_integrity.py` 时，那三枚结果值对象
（`TierResult` / `FixedResult` / `UnmeasuredTask`）仍住在探针里，于是新件对它们**只能**
`TYPE_CHECKING` import——运行期再引就成环（探针运行期 import 新件）。那条代价在
`rules/agent-10.md` 里钉着：`_arm_name` 只能用 `getattr` 而不是 `isinstance`。
本格把形状下沉到这一片叶子，环就没了，那一格代价也随之销账（`_arm_name` 已改回 `isinstance`）。

**这一片是叶子，不许反引打印或判定**：它只依赖 `evaluation/`（记录、报表、判定值域）
与 `agent_stub_world` 的**档名常量**。理由是判据而不是审美——`agent_run_report` 与
`agent_run_integrity` 都要引它，若它反过来引其中任一件，搬移只是把环挪了个方向。

**一条诚实的射程边界**：本件 import `kb.tools.agent_stub_world`（只取 `TIER_CHOICES` 这一枚
档名集合，用于 `TierResult.__post_init__` 的「未知桩档」校验），而世界件本身带 sqlalchemy /
langchain 的 import 面。所以「这一片是纯形状」要说清是**依赖面上纯**（不碰世界、不碰凭据、
不做 IO），不是「import 它很轻」。现量判据：探针与 `tests/test_agent_run_integrity.py`
早就运行期引世界件，本件没有新增任何一条 import 边到测试进程里。

**为什么 `observed_label` 住这里而不是只住打印件**：结局那一格的文本有两个互不相干的读者——
`render_rows` 把它印在表上，`check_judge_self_validation` 把它写进红话。让它住在打印件里，
判定件就得反引打印件（一次方向倒置）；抄第二份则会在「`None` 说的是什么」那一格上分叉
（那里 `None` 是「中断了，落不进四档」而不是「没有结局」）。叶子是两者都够得着的唯一位置。
"""

from __future__ import annotations

from dataclasses import dataclass

from kb.evaluation.agent_metrics import FIXED_VERDICTS, TaskRecord, TaskReport
from kb.evaluation.agent_tasks import TaskVerdict
from kb.llm.call import ModelCallError
from kb.tools.agent_stub_world import TIER_CHOICES

__all__ = [
    "EXPECTED_INJECTED_CODES",
    "PASSING_VERDICTS",
    "TIER_ORDER",
    "TOOL_ONLY_VERDICTS",
    "FixedResult",
    "TierResult",
    "UnmeasuredTask",
    "observed_label",
]

#: 三档的**固定**跑序（不是集合）：台账按这个序抄表，探针按这个序打印，
#: 而「哪一档和哪一档同数」这句话需要一个稳定的序才指得清东西。
TIER_ORDER: tuple[str, ...] = ("answer-key", "keyword", "eager")

#: 不扣分的判定：`PASS` 之外只有 `UNJUDGABLE`——它说的是「我方没有那条通路」，
#: 按 §8 改判 B 单独计数，不许并进系统失败（并进去会让四道追问题读成四次失败）。
PASSING_VERDICTS: frozenset[TaskVerdict] = frozenset({TaskVerdict.PASS, TaskVerdict.UNJUDGABLE})

#: 只属于「有工具面」那一臂的两档判定。对照臂上它们**一个都不该出现**——出现了就是顶码
#: （「这条链没有工具面」被印成「这条链漏调 / 越权」），所以 `fixed_problems` 按这一集合判。
#: 成枚而不在推导式里就地写：名单来自 `agent_metrics.FIXED_VERDICTS` 的补集，抄第二份就会
#: 与值域收窄那处解钩（那里改了、这里还判旧的）。
TOOL_ONLY_VERDICTS: frozenset[TaskVerdict] = frozenset(set(TaskVerdict) - set(FIXED_VERDICTS))

#: 注入档三道的预期码（族 ⑤）。**按题点名**而不是「落进任一失败码即可」：
#: 后者会让「三道都注成 unavailable」这种最省事的写错形状静默通过，
#: 而 §7 要量的恰恰是三种坏法各有归属。
EXPECTED_INJECTED_CODES: dict[str, str] = {
    "tool-timeout-keeps-sources": "tool_timed_out",
    "tool-total-failure-refuses": "tool_unavailable",
    "tool-arguments-rejected": "tool_arguments_rejected",
}


def observed_label(record: TaskRecord) -> str:
    """结局那一列的文本；`None` 说的是「中断了，落不进四档」，不是「没有结局」。"""
    return record.observed.value if record.observed is not None else "-"


@dataclass(frozen=True)
class UnmeasuredTask:
    """一道**没跑成**的题：上游那一跳抛了 `ModelCallError`，于是这一格压根没有判定。

    它不是第六枚 `TaskVerdict`，也不是 `UNJUDGABLE` 的别名——`UNJUDGABLE` 说的是「我方没有
    那条载体」（四条追问题落在那儿），而这里说的是「这一题没读到」。两者并进一格会让
    「缺出口」与「缺读数」共用一个数（规矩 10），而它们的处置完全相反：前者要补生产通路，
    后者要看 `kind` 决定重跑还是查账号。所以它住在报表**之外**：不进 `verdict_counts`、
    不进 `failures()`、不进分母，只以 `render_holes` 那一行申报。

    字段取 `ModelCallError` 上那三枚（`kind` / `model` / `attempt`）而不是异常原文：
    原文里可能带账号与来源 IP（`kb-upstream-probe` 第 4 条），而 `kind` 才是分派依据。
    """

    key: str
    kind: str
    model: str
    attempt: int

    @classmethod
    def of(cls, key: str, error: ModelCallError) -> UnmeasuredTask:
        """从异常造一枚洞；`kind is None`（被熔断挡住，一次都没发出去）另有其名。"""
        return cls(
            key=key,
            kind=error.kind.value if error.kind is not None else "blocked",
            model=error.model,
            attempt=error.attempt,
        )

    def as_row(self) -> dict[str, object]:
        return {"key": self.key, "kind": self.kind, "model": self.model, "attempt": self.attempt}


@dataclass(frozen=True)
class TierResult:
    """一档的产物：跑成那些题的逐题账 + 折出来的四指标表（臂恒为 `agent`）+ 未跑成名单。"""

    tier: str
    records: tuple[TaskRecord, ...]
    report: TaskReport
    unmeasured: tuple[UnmeasuredTask, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "unmeasured", tuple(self.unmeasured))
        object.__setattr__(self, "records", tuple(self.records))
        if self.tier not in TIER_CHOICES:
            raise ValueError(f"未知桩档 {self.tier!r}，现量名单：{sorted(TIER_CHOICES)}")
        if not self.records:
            raise ValueError(f"{self.tier} 一档零条账目：空表的 0.0 读起来像「全错」")

    def verdict_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for record in self.records:
            counts[record.verdict.value] = counts.get(record.verdict.value, 0) + 1
        return counts

    def failures(self) -> tuple[TaskRecord, ...]:
        return tuple(r for r in self.records if r.verdict not in PASSING_VERDICTS)


@dataclass(frozen=True)
class FixedResult:
    """对照臂（固定管线）在一档客户端上的产物。

    它**不带 `tier` 字段而带 `label`** 是有意的：`tier` 那一维说的是「第一拍的工具由谁定」，
    而这一臂压根没有第一拍。给它塞一个 `tier` 会让两臂的 JSON 键集相同而语义不同——那正是
    规矩 10 要挡的「两件事共用一格」。**这一臂没有真上游档**的说法也不成立：`label` 就是
    那一格的名字（`fixed/upstream`、`fixed/keyword`）。
    """

    label: str
    records: tuple[TaskRecord, ...]
    report: TaskReport
    unmeasured: tuple[UnmeasuredTask, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "records", tuple(self.records))
        object.__setattr__(self, "unmeasured", tuple(self.unmeasured))
        if not self.records:
            raise ValueError(f"{self.label} 一档零条账目：空表的 0.0 读起来像「全错」")

    def verdict_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for record in self.records:
            counts[record.verdict.value] = counts.get(record.verdict.value, 0) + 1
        return counts

    def failures(self) -> tuple[TaskRecord, ...]:
        """与 `TierResult.failures()` 同一判据（`PASSING_VERDICTS` 之外都算）。

        这里**不另立一套口径**是刻意的：完成率那一列要能跨臂比，前提就是「通过」在两臂上
        是同一个集合。换成固定臂专属的集合，表上那句「差额来自链而不是判据」就不成立了。
        """
        return tuple(r for r in self.records if r.verdict not in PASSING_VERDICTS)
