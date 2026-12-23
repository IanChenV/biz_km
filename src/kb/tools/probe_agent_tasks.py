r"""agent 任务面的**替身档基线**量具（roadmap 任务 4 §6 第 5 步）。

一句话：把 20 道题在**三档桩**上各跑一遍，印出 §3 那四指标，并当场判「这张表配不配叫基线」。
它不是测试（不进 `make test`、不进 CI、无凭据、无网络），是一次手工跑，读数由人抄进
`docs/progress/`。判定逻辑（`*_problems` 四枚 + `baseline_verdict` + `render_*`）是纯函数，
离线用例在 `tests/test_tools_probe_agent_tasks.py`；触世界的那一段（`collect`）没有离线覆盖，
形状同其余探针（`kb-verification` 的替身级 / 真跑级之分）。

四问与它们各自的「没量出来」长法（§8「判据的判据」在这一格读作：**每一问都要有一条会红的自检**）：

1. **判据自校验**：`answer-key` 档交回的就是期望集，20 题应当全过。今天唯一的合法非 pass 是
   四道 `ask_missing_param`（生产侧没有「回人追问」这个出口 → `unjudgable`）。它不过就是
   **判据或世界写歪**，此时那张基线表整张作废——不是「系统差」。
2. **基线**：`keyword` 档的四指标表。这一档只看题面正则，**不看期望集**，所以它的差额读作
   「一条正则离判据有多远」，不读作「系统能力」。台账抄它时必须连这句一起抄。
3. **分辨力（饱和防护）**：`eager` 档是**明确的失败档**，它必须显著差于 `answer-key`，
   且三档不同数。任务书 §3 那句「这次若 20 题 100% 通过，同样不构成证据」判的就是这一格——
   一档不烂，说明本表的判据压根没在判任何东西。
4. **注入档各有归属**：`INJECTED_TASK_KEYS` 三道各落一种失败码（§7「四档失败不许折成一个
   `fail`」）。少一道、或两道折成同一枚码，都是量具坏了而不是系统坏了。

三条会写歪的口径：

- **退 2 在本探针只有两种成因**（旗标、配置）：替身档压根不触网，所以「没凭据」这一档不存在。
  这是它与其余九枚探针唯一的形状差，别照抄它们的凭据分支过来凑数。
- **读数不进 `make test`，形状进**：本包钉的是「三档同数即不构成证据」这类**判据的判据**，
  不是任何一次分数。把 20 题的通过率接进门禁，第一次语料扩充就会红在基线上。
- **表头要印两个分母**：题数（20）与**形状数**（`shape_census`）。任务书面包是 20 道题，
  而判据只看四元组，同组里的题量的是同一件事在不同问法下的稳不稳——只印 20 会让读者把
  「20」读成「20 种能力」（`agent_tasks.shape_census` 的立意）。

导入风格跟同批的 `agent_stub_world`（绝对）而不是本包九枚探针（相对）：本文件一半的 import 面
就是那个世界件，两枚新文件内部一致比向旧件看齐更值。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from kb.core.config import Settings
from kb.evaluation.agent_metrics import TaskRecord, TaskReport, suite_metrics
from kb.evaluation.agent_tasks import (
    AGENT_TASKS,
    INJECTED_TASK_KEYS,
    AgentTask,
    TaskVerdict,
    shape_census,
    task_by_key,
)
from kb.tools.agent_stub_world import (
    FAULT_BY_TASK,
    POLICY_TIERS,
    World,
    open_world,
    run_task,
)

__all__ = [
    "EXPECTED_INJECTED_CODES",
    "PASSING_VERDICTS",
    "TIER_ORDER",
    "TierResult",
    "baseline_verdict",
    "build_parser",
    "check_discrimination",
    "check_injection_codes",
    "check_judge_self_validation",
    "check_usage_coverage",
    "collect",
    "main",
    "records_as_rows",
    "render_census",
    "render_metrics",
    "render_problems",
    "render_rows",
    "tree_anchor",
]

#: 三档的**固定**跑序（不是集合）：台账按这个序抄表，探针按这个序打印，
#: 而「哪一档和哪一档同数」这句话需要一个稳定的序才指得清东西。
TIER_ORDER: tuple[str, ...] = ("answer-key", "keyword", "eager")

#: 不扣分的判定：`PASS` 之外只有 `UNJUDGABLE`——它说的是「我方没有那条通路」，
#: 按 §8 改判 B 单独计数，不许并进系统失败（并进去会让四道追问题读成四次失败）。
PASSING_VERDICTS: frozenset[TaskVerdict] = frozenset(
    {TaskVerdict.PASS, TaskVerdict.UNJUDGABLE}
)

#: 注入档三道的预期码（族 ⑤）。**按题点名**而不是「落进任一失败码即可」：
#: 后者会让「三道都注成 unavailable」这种最省事的写错形状静默通过，
#: 而 §7 要量的恰恰是三种坏法各有归属。
EXPECTED_INJECTED_CODES: dict[str, str] = {
    "tool-timeout-keeps-sources": "tool_timed_out",
    "tool-total-failure-refuses": "tool_unavailable",
    "tool-arguments-rejected": "tool_arguments_rejected",
}


@dataclass(frozen=True)
class TierResult:
    """一档桩跑完 20 题的产物：逐题账 + 折出来的四指标表。"""

    tier: str
    records: tuple[TaskRecord, ...]
    report: TaskReport

    def __post_init__(self) -> None:
        object.__setattr__(self, "records", tuple(self.records))
        if self.tier not in POLICY_TIERS:
            raise ValueError(f"未知桩档 {self.tier!r}，现量名单：{sorted(POLICY_TIERS)}")
        if not self.records:
            raise ValueError(f"{self.tier} 一档零条账目：空表的 0.0 读起来像「全错」")

    def verdict_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for record in self.records:
            counts[record.verdict.value] = counts.get(record.verdict.value, 0) + 1
        return counts

    def failures(self) -> tuple[TaskRecord, ...]:
        return tuple(r for r in self.records if r.verdict not in PASSING_VERDICTS)


def collect(
    world: World,
    settings: Settings,
    *,
    tiers: Sequence[str] = TIER_ORDER,
    keys: Sequence[str] | None = None,
    repeat: int = 1,
) -> tuple[TierResult, ...]:
    """在**同一座世界**上按序跑各档桩。每次跑新建一枚桩（`run_task` 内部），故计数不串档。

    `keys` 是给调试用的窄集（`--only`）：窄集时 `task_count` 仍按**实际跑的题数**给，
    不然「跑 3 题」会算出 15% 的完成率冒充基线。
    `repeat` 是**可复现性**那一问的兑现方（§8）：替身档两通必须逐字相同，
    不同的话说明世界读到了宿主状态（`.env`、墙上时钟、自增主键）。
    """
    tasks: tuple[AgentTask, ...] = (
        tuple(AGENT_TASKS) if keys is None else tuple(task_by_key(key) for key in keys)
    )
    if not tasks:
        raise ValueError("窄集是空的——零题算出来的 0.0 读起来像「全错」")
    results: list[TierResult] = []
    for tier in tiers:
        records: list[TaskRecord] = []
        for _ in range(repeat):
            for task in tasks:
                records.append(run_task(task, world, settings, tier=tier)[0])
        report = suite_metrics(records, task_count=len(tasks))
        results.append(TierResult(tier, tuple(records), report))
    return tuple(results)


# ------------------------------------------------------------------ 四条自检


def check_judge_self_validation(answer_key: TierResult) -> tuple[str, ...]:
    """问 1：判据自校验档不许有真失败。

    它把 `unjudgable` 排除在外（那是我方缺出口，不是判据写歪），其余每一格都点名到题 key——
    「answer-key 没过」这句话不指向具体题号时，读者无法判断该改判据还是该改世界。
    """
    problems: list[str] = []
    for record in answer_key.failures():
        problems.append(
            f"判据自校验档 {record.key} 落 {record.verdict.value}"
            f"（期望 {sorted(record.expect)}，实调 {sorted(record.called)}，"
            f"结局 {_observed(record)}）——这是判据或替身世界写歪，不是被测系统的分"
        )
    return tuple(problems)


def check_discrimination(results: Sequence[TierResult]) -> tuple[str, ...]:
    """问 3：三档必须分得开，且失败档必须明显更差（§3 的饱和防护）。

    判据取**通过题数**而不是完成率：完成率会把 `unjudgable` 的分母差异混进来，
    而那一格在 keyword / eager 两档里会因为「多调了禁用的工具」直接落进 forbidden_tool，
    于是同一个数在两侧说的是两件事。
    """
    problems: list[str] = []
    passes = {result.tier: result.report.passed for result in results}
    if len(set(passes.values())) < len(passes):
        joined = "、".join(f"{tier}={count}" for tier, count in passes.items())
        problems.append(f"三档通过数同数（{joined}）——本表没有分辨力，不构成证据")
    if "answer-key" in passes and "eager" in passes and passes["eager"] >= passes["answer-key"]:
        problems.append(
            f"失败档 eager 通过 {passes['eager']} 而 answer-key 通过 {passes['answer-key']}："
            "三枚全调那一档不烂，说明「该不该调」这一列压根没在判东西"
        )
    eager = next((r for r in results if r.tier == "eager"), None)
    if eager is not None and eager.report.forbidden_tool_tasks == 0:
        problems.append(
            "eager 档的 forbidden_tool 为 0——那一档就是把三枚工具全调一遍，"
            "它不越权只有两种可能：判据没读 forbid，或任务集里一枚 forbid 都没有"
        )
    return tuple(problems)


def check_injection_codes(results: Sequence[TierResult]) -> tuple[str, ...]:
    """问 4：注入档三道各落自己的那一枚码。

    只看 answer-key 那一档：另两档可能压根没调到被注入的工具（keyword 档按题面正则选工具），
    那时「没落码」是桩的选择而不是系统行为，拿它当红话会指错人。
    """
    key_tier = next((r for r in results if r.tier == "answer-key"), None)
    if key_tier is None:
        return ("没跑 answer-key 档，注入档的码归属无从对拍",)
    problems: list[str] = []
    missing = sorted(set(EXPECTED_INJECTED_CODES) - {r.key for r in key_tier.records})
    if missing:
        problems.append(f"注入档三道里有 {len(missing)} 道没跑：{missing}")
    for record in key_tier.records:
        wanted = EXPECTED_INJECTED_CODES.get(record.key)
        if wanted is None:
            continue
        if wanted not in record.degraded_codes:
            problems.append(
                f"注入题 {record.key} 的账上没有 {wanted}，实为 {record.degraded_codes}"
                "——注入没生效而读数自洽，是本量具最坏的一种坏法"
            )
    unused = sorted(set(FAULT_BY_TASK) - set(EXPECTED_INJECTED_CODES))
    if unused:
        problems.append(f"故障表配了没有对应题的键：{unused}")
    return tuple(problems)


def check_usage_coverage(results: Sequence[TierResult]) -> tuple[str, ...]:
    """问 2 的前置：成本那一列有没有数。

    替身档必须每题都带回 usage（桩恒发 usage 末块）。真上游那一通里 `tasks_without_usage`
    可以是常态，替身档里它是**桩没接上**——那一格与 0 token 在表上同形，
    而 0 会被读成「很省」。
    """
    problems: list[str] = []
    for result in results:
        report = result.report
        if report.tasks_without_usage:
            problems.append(
                f"{result.tier} 档有 {report.tasks_without_usage} 题缺 usage——"
                "成本两列的分母不是 20，别把它读成「这些题没花钱」"
            )
    return tuple(problems)


def baseline_verdict(results: Sequence[TierResult]) -> tuple[str, ...]:
    """四问合成一份问题清单；空清单 = 这张表配叫基线。

    序是硬的：**判据自校验**排在最前——它不成立时后面三问的红话全是噪声，
    把它们并排印会让人去调任务集而不是调世界。
    """
    by_tier = {result.tier: result for result in results}
    problems: list[str] = []
    if "answer-key" in by_tier:
        problems.extend(check_judge_self_validation(by_tier["answer-key"]))
    problems.extend(check_discrimination(results))
    problems.extend(check_injection_codes(results))
    problems.extend(check_usage_coverage(results))
    return tuple(problems)


# ------------------------------------------------------------------ 打印层

COLUMN_WIDTH = {"key": 34, "verdict": 13, "observed": 21}


def _observed(record: TaskRecord) -> str:
    """结局那一列的文本；`None` 说的是「中断了，落不进四档」，不是「没有结局」。"""
    return record.observed.value if record.observed is not None else "-"


def render_rows(result: TierResult) -> str:
    """逐题一行的窄表（台账要抄的就是这一张）。

    `forbid` 那一列**单独在场**而不是并进 verdict：§9 要的是「越权那几格是哪几道题」，
    而 verdict 只留最重的一档（越权压掉漏调）。两列不互顶（规矩 10）。
    """
    lines = [
        f"  {'题 key'.ljust(COLUMN_WIDTH['key'])} {'判定'.ljust(COLUMN_WIDTH['verdict'])} "
        f"{'结局'.ljust(COLUMN_WIDTH['observed'])} 步 跳 token  ms capped 码"
    ]
    for record in result.records:
        tokens = record.tokens_total
        capped = "".join(
            mark
            for mark, hit in (
                ("S", record.steps_capped),
                ("Q", record.tool_calls_capped),
                ("W", record.wall_capped),
            )
            if hit
        )
        lines.append(
            f"  {record.key.ljust(COLUMN_WIDTH['key'])} "
            f"{record.verdict.value.ljust(COLUMN_WIDTH['verdict'])} "
            f"{_observed(record).ljust(COLUMN_WIDTH['observed'])} "
            f"{record.steps:>2} {record.tool_calls_used:>2} "
            f"{'' if tokens is None else tokens:>6} "
            f"{record.latency_ms if record.latency_ms is not None else '-':>5} "
            f"{(capped or '-'):>6} {','.join(record.degraded_codes) or '-'}"
        )
    return "\n".join(lines)


def records_as_rows(result: TierResult) -> tuple[dict[str, object], ...]:
    """逐题账目的 JSON 安全版（`--json` 用）。

    与 `render_rows` 分开而不是复用，是因为那张窄表刻意把 `expect` / `forbid` **藏掉**——
    人读的时候越权那一列由 verdict 顶着就够，而机器复核要的是「判据当时是哪两个集合」。
    枚举一律脱成 `value`：`TaskReport.as_row()` 里的 `verdict_counts` 是以枚举为键的字典，
    直接进 `json.dumps` 会被 `default=str` 洗成 `"<TaskVerdict.PASS: 'pass'>"` 那种可读但
    不可比对的字面量，而这份 JSON 的用途恰恰是「下一通拿来 diff」。
    """
    return tuple(
        {
            "key": record.key,
            "verdict": record.verdict.value,
            "observed": _observed(record),
            "called": sorted(record.called),
            "expect": sorted(record.expect),
            "forbid": sorted(record.forbid),
            "cited": record.cited,
            "steps": record.steps,
            "tool_calls_used": record.tool_calls_used,
            "tokens_input": record.tokens_input,
            "tokens_output": record.tokens_output,
            "tokens_total": record.tokens_total,
            "latency_ms": record.latency_ms,
            "steps_capped": record.steps_capped,
            "tool_calls_capped": record.tool_calls_capped,
            "wall_capped": record.wall_capped,
            "degraded_codes": list(record.degraded_codes),
        }
        for record in result.records
    )


def _json_row(result: TierResult) -> dict[str, object]:
    """一档的 JSON 体：报告字典 + 逐题账目。

    `TaskReport.as_row()` 里那枚 `verdict_counts` 是**以枚举为键**的映射——`json.dumps` 配
    `default=str` 会把键洗成 `"<TaskVerdict.PASS: 'pass'>"`，那是可读但不可比对的字面量，
    而这份 JSON 的用途正是「下一通拿来 diff」，所以这里重抄成 `verdict.value` 为键。
    保留原键名不改报告对象的形状：`as_row` 的键名 == 字段名那条契约由 `agent_metrics` 自己钉。
    """
    row = dict(result.report.as_row())
    row.pop("verdict_counts", None)
    row["tier"] = result.tier
    row["verdict_counts"] = result.verdict_counts()
    row["failures"] = sorted(record.key for record in result.failures())
    row["records"] = list(records_as_rows(result))
    return row


def render_metrics(report: TaskReport) -> str:
    """四指标各一行，**按 §3 的原话点名**而不是按字段名。

    完成率印两枚（/可判 与 /全题）——只印其一就是模块 docstring 说的那两种藏法之一。
    `forbidden_tool` 即便为 0 也在场：那一格为 0 是一条读数，不是「没量」。
    """
    return "\n".join(
        (
            f"  指标 1 完成率：通过 {report.passed} / 可判 {report.judged}"
            f" = {report.passed_over_judgable}；/ 全 {report.task_count} = {report.passed_over_all}"
            f"（判不了 {report.unjudgable_tasks}）",
            f"         四档失败各有归属：forbidden_tool={report.forbidden_tool_tasks}"
            f" missing_tool={report.missing_tool_tasks} wrong_outcome={report.wrong_outcome_tasks}"
            f" unjudgable={report.unjudgable_tasks}",
            f"         forbidden_tool 题号：{', '.join(report.forbidden_tool_keys) or '（零）'}",
            f"  指标 2 工具选择：恰好 {report.tool_selection_accuracy}"
            f"（多调 {report.over_called_tasks} / 漏调 {report.under_called_tasks}，两向分开）",
            f"  指标 3 跳数：均步 {report.mean_steps} 均跳 {report.mean_tool_calls}；"
            f"触预算 步={report.steps_capped_tasks} 配额={report.tool_calls_capped_tasks}"
            f" 墙钟={report.wall_capped_tasks}（任一={report.budget_hit_tasks}）",
            f"  指标 4 成本：token 中位 {report.median_tokens_total}"
            f" 均值 {report.mean_tokens_total}（缺 usage {report.tasks_without_usage}）；"
            f"秒 中位 {report.median_latency_ms} 均值 {report.mean_latency_ms}",
        )
    )


def render_census() -> str:
    """题数与形状数一起印（模块 docstring 第三条）。"""
    census = shape_census()
    biggest = max(len(keys) for keys in census.values())
    return (
        f"分母两个：题数 {len(AGENT_TASKS)} / 判定形状 {len(census)}"
        f"（最大一组 {biggest} 道同形——同组量的是同一件事在不同问法下的稳不稳）"
    )


def render_problems(problems: Sequence[str]) -> str:
    if not problems:
        return "四条自检全过：这张表配叫基线。"
    head = f"{len(problems)} 条自检未过——下面的表不构成基线："
    return "\n".join((head, *(f"  - {line}" for line in problems)))


def tree_anchor(run: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run) -> str:
    """读数跑在哪棵树上（全局规矩 24 的同族那条：不带树锚的读数会同时失去真伪与可复现性）。

    `+dirty` 后缀是**必需**的而不是提示：本探针读的三枚文件里有两枚此刻还没提交，
    只印 SHA 会让下一位复跑时对不上号，而那正是这条规矩立项时的那件事故。
    git 不可用（没装 / 不在仓里）时交 `unknown` 而不是抛——读数比树锚重要。
    """
    try:
        short = run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, timeout=5.0)
        dirty = run(["git", "status", "--porcelain"], capture_output=True, timeout=5.0)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    if short.returncode != 0:
        return "unknown"
    sha = short.stdout.decode().strip() or "unknown"
    return f"{sha}+dirty" if dirty.returncode == 0 and dirty.stdout.strip() else sha


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="在替身世界上按三档桩跑 agent 任务集，印四指标基线并自检"
    )
    parser.add_argument("--tiers", default=None, help=f"逗号分隔，默认全跑：{'/'.join(TIER_ORDER)}")
    parser.add_argument("--only", default=None, help="逗号分隔的题 key（调试用，窄集不构成基线）")
    parser.add_argument(
        "--repeat", type=int, default=1, help="同一档跑几遍（验可复现性；替身档两遍必须同数）"
    )
    parser.add_argument(
        "--json", action="store_true", help="只印四指标表的字典（台账抄表时省一次手敲）"
    )
    return parser


def _parse_list(raw: str | None) -> tuple[str, ...] | None:
    if raw is None:
        return None
    items = tuple(item.strip() for item in raw.split(",") if item.strip())
    return items or None


def main(argv: Sequence[str] | None = None) -> int:
    """退出码：**0** 四问都有结论；**1** 至少一问未成立（表不构成基线）；**2** 旗标或配置无效。"""
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        tiers = _parse_list(args.tiers) or TIER_ORDER
        keys = _parse_list(args.only)
    except ValueError as exc:  # pragma: no cover - _parse_list 不抛，留形状给下一位
        sys.stderr.write(f"旗标无效：{exc}\n")
        return 2
    unknown = [tier for tier in tiers if tier not in POLICY_TIERS]
    if unknown:
        sys.stderr.write(f"未知桩档 {unknown}，现量名单：{sorted(POLICY_TIERS)}\n")
        return 2
    if args.repeat < 1:
        sys.stderr.write("--repeat 必须是正整数\n")
        return 2
    bad_keys = sorted(set(keys or ()) - {task.key for task in AGENT_TASKS})
    if bad_keys:
        sys.stderr.write(f"任务集里没有这些 key：{bad_keys}\n")
        return 2

    world, settings = open_world()
    results = collect(world, settings, tiers=tiers, keys=keys, repeat=args.repeat)
    problems = baseline_verdict(results)
    anchor = tree_anchor()
    narrow = keys is not None

    if args.json:
        payload = {
            "tree": anchor,
            "narrow": narrow,
            "tiers": {result.tier: _json_row(result) for result in results},
            "problems": list(problems),
        }
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n")
        return _exit_code(problems, narrow)

    sys.stdout.write(f"agent 任务面替身档基线（树锚 {anchor}）\n")
    if narrow:
        sys.stdout.write(f"窄集 {len(keys or ())} 道：只给形状读数，**不构成基线**\n")
    else:
        sys.stdout.write(f"{render_census()}\n")
    sys.stdout.write(
        f"注入档 {len(INJECTED_TASK_KEYS)} 道，故障表 {len(FAULT_BY_TASK)} 格；"
        f"每档跑 {args.repeat} 遍\n\n"
    )
    for result in results:
        sys.stdout.write(f"[{result.tier}] 判定分布 {result.verdict_counts()}\n")
        sys.stdout.write(render_metrics(result.report) + "\n")
        sys.stdout.write(render_rows(result) + "\n\n")
    sys.stdout.write("VERDICT\n")
    sys.stdout.write(render_problems(problems) + "\n")
    return _exit_code(problems, narrow)


def _exit_code(problems: Sequence[str], narrow: bool) -> int:
    """窄集也退 1：它压根没答四问，退 0 会把它读成「自检全过」。"""
    if narrow:
        return 1
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
