r"""探针的**打印层**：把已经折好的账目印成人抄得走的东西（2026-12-24 格 36 自立）。

**为什么单独一份**：`probe_agent_tasks.py` 自 2026-12-23 格 34 起仍在「单文件最大 800 行」之上
（现量 `wc -l src/kb/tools/probe_agent_tasks.py`，别照抄本句里的任何数），而这一族
（逐题窄表 / 四指标那一块 / 表头声明 / 自检红话）是它里面**最纯**的一段——只读值对象，
不碰世界、不碰凭据、不做 IO、不做任何判定。搬移逐字搬，口径不改一句。

**这一件与判定件的分工（三件各司一职，别混）**：

- 本件只**印**：给它一档结果，它还你一段文本或一个 JSON 安全的字典；它不判「这算不算基线」；
- `agent_run_integrity.py` 只**判**：四问自检 + 完整性三问 + 两臂分格；
- `probe_agent_tasks.py` 只剩**接线**：旗标、世界、凭据、跑序、退码。

判据侧因此可以随便改措辞而不影响打印，反之亦然——而它有一个**会咬人**的后果，格 31 已经
现量过一次：`scripts/probe_agent_real.sh` 按 stdout 里那枚中文锚串（`按题计费`）判「档位段
有没有掉」，那枚串是本件的产物。改它的措辞会让**真**上游跑被误报成掉档（假警报，人会重跑、
多烧一遍配额）。两侧合起来的锚见 `rules/agent-10.md`「shell 与 python 靠一枚中文锚串耦合」。
**2026-12-24 起同一条耦合有了第二枚载体**：外壳复核 `--json` 出口时看的是探针 `main` 的在册键
`upstream_measured`（不是本件的产物），咬法与锚串那一枚同向。两枚载体各自被一发用例钉住，
键集漂移就红：`test_the_json_exit_carries_the_registered_keys_and_no_verdict_line`。

**`_cell` 那一格不是排版洁癖**，所以它留在这里而不是被 `or "-"` 洗掉：`None` 在这一族里有两种
来路（「这一维没有分母」与「这一维没跑到数」），f-string 直插会把两种都印成裸 `None`，
读起来像探针坏了。0 与空串都不许顶替它（规矩 10）。

导入风格跟同批的量具件（绝对 import）。
"""

from __future__ import annotations

from collections.abc import Sequence

from kb.evaluation.agent_metrics import FIXED_ARM, TaskRecord, TaskReport
from kb.evaluation.agent_tasks import AGENT_TASKS, ContentAxis, TaskVerdict, shape_census
from kb.evaluation.miss_cause import MISS_CAUSE_READING, MissCause
from kb.tools.agent_run_shapes import (
    FixedResult,
    TierResult,
    observed_label,
)
from kb.tools.agent_stub_world import UPSTREAM_TIER

__all__ = [
    "COLUMN_WIDTH",
    "json_row",
    "label_key_of",
    "records_as_rows",
    "render_census",
    "render_env_note",
    "render_metrics",
    "render_miss_causes",
    "render_problems",
    "render_rows",
    "render_tiers",
    "result_row",
]

#: 窄表里**定宽**的那几列。宽度按现量最长值给（`forbidden_tool` 十四字符是判定列的最长者，
#: `ask_missing_param` 是结局列的），内容列最短（`miss`）；新增枚举成员时要回这里看一眼，
#: 列一错位整张窄表就没法竖着读了。
COLUMN_WIDTH = {"key": 34, "verdict": 13, "content": 6, "observed": 21}


def render_rows(result: TierResult | FixedResult) -> str:
    """逐题一行的窄表（台账要抄的就是这一张）。

    `forbid` 那一列**单独在场**而不是并进 verdict：§9 要的是「越权那几格是哪几道题」，
    而 verdict 只留最重的一档（越权压掉漏调）。两列不互顶（规矩 10）。

    **对照臂上「步 / 跳 / capped」三列印 `-` 而不是 0**：那一臂的这三格是 `TaskRecord` 的
    占位默认值，不是读数（`build_fixed_record` 的 docstring 同句）。留 0 的话，台账抄表的人
    会把它读成「固定管线用了 0 跳」——那是这张对照表最容易顺手写下的一句假话。

    **内容列另立一格而不并进判定**（2026-12-24 格 47）：最省的写法是把 `hit` 顶到判定那一格里，
    那张表从此看不出「判定通过而正文没说出那个数」——而那一格正是这一列存在的理由。
    两列在表上相邻、在算式上互不相干（规矩 10 的落点是**列名**而不是码）。
    """
    lines = [
        f"  {'题 key'.ljust(COLUMN_WIDTH['key'])} {'判定'.ljust(COLUMN_WIDTH['verdict'])} "
        f"{'内容'.ljust(COLUMN_WIDTH['content'])} "
        f"{'结局'.ljust(COLUMN_WIDTH['observed'])} 步 跳 token  ms capped 码"
    ]
    for record in result.records:
        tokens = record.tokens_total
        placeholders = record.arm == FIXED_ARM
        capped = (
            "-"
            if placeholders
            else "".join(
                mark
                for mark, hit in (
                    ("S", record.steps_capped),
                    ("Q", record.tool_calls_capped),
                    ("W", record.wall_capped),
                )
                if hit
            )
        )
        steps_cell = " -" if placeholders else f"{record.steps:>2}"
        calls_cell = " -" if placeholders else f"{record.tool_calls_used:>2}"
        lines.append(
            f"  {record.key.ljust(COLUMN_WIDTH['key'])} "
            f"{record.verdict.value.ljust(COLUMN_WIDTH['verdict'])} "
            f"{record.content.value.ljust(COLUMN_WIDTH['content'])} "
            f"{observed_label(record).ljust(COLUMN_WIDTH['observed'])} "
            f"{steps_cell} {calls_cell} "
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
    return tuple(_record_row(record) for record in result.records)


def _record_row(record: TaskRecord) -> dict[str, object]:
    """逐题账目的 JSON 安全版（`records_as_rows` 与 `result_row` 共用，别抄第二份）。

    枚举一律**当场脱成 `value`** 而不是靠 `json.dumps(default=str)` 兜：后者会把
    `TaskVerdict.PASS` 洗成 `"<TaskVerdict.PASS: 'pass'>"`——可读，但不可比对，
    而这份 JSON 的用途就是「下一通拿来 diff」，改一个成员名会伪装成读数变了。
    `arm` 那一格是格 30 新增的：两臂的逐题账进同一个 JSON 树，缺它就分不开是谁的。
    `content` 那一格是格 47 新增的，同一律脱成 value——它与 `verdict` 两枚**不许互相顶替**，
    所以 JSON 里也是两个键而不是把内容折进判定名。
    """
    return {
        "key": record.key,
        "verdict": record.verdict.value,
        "content": record.content.value,
        # 格 49：未量交 `None` 而不是 `"none"`——后者会让「没量成因」与「有一档叫 none」
        # 在下一通的 diff 里同形（同一律见上面那段「枚举一律当场脱成 value」）。
        "miss_cause": None if record.miss_cause is None else record.miss_cause.value,
        "observed": observed_label(record),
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
        "arm": record.arm,
        "steps_capped": record.steps_capped,
        "tool_calls_capped": record.tool_calls_capped,
        "wall_capped": record.wall_capped,
        "degraded_codes": list(record.degraded_codes),
    }


def label_key_of(label: str) -> str:
    """JSON 里那一枚标签的**键名**：agent 臂仍叫 `tier`，对照臂叫 `arm_label`。

    两臂共用一个键名会把「这一格说的是档还是臂」洗掉，而下一通 diff 正是要分得开它们——
    这也是 `FixedResult` 不叫 `tier` 的那一格事实，只是它在 JSON 侧的落点。
    """
    return "arm_label" if label.startswith("fixed/") else "tier"


def result_row(result: TierResult | FixedResult) -> dict[str, object]:
    """两臂共用的 JSON 体。

    不写成「给 `FixedResult` 补一枚假的 `tier` 好复用 `json_row`」：那是上面刻意拆开的那一格，
    在 JSON 侧重新粘回去就等于把臂与档的分离只做了一半。

    **这一枚从探针里的 `_row_of` 搬过来时改了名**（下划线前缀去掉）：它现在跨模块被
    `main` 调用，私有名在别的件里用等于让门禁依赖一件的内部形状（与 `observed_label`
    同一格理由）。
    """
    label = result.tier if isinstance(result, TierResult) else result.label
    row = dict(result.report.as_row())
    row.pop("verdict_counts", None)
    row.pop("content_counts", None)
    row[label_key_of(label)] = label
    row["verdict_counts"] = result.verdict_counts()
    # 内容那三列**从报表脱 value 而不是从记录重数**（与上一行刻意不同形）：判定那一枚要在
    # 形状叶子上重数，是因为报表的键集按臂收窄；而内容轴两臂都全三档在场，报表那份映射
    # 本身就是唯一权威读数——两处各数一遍迟早会分叉，而分叉时没人知道该信谁。
    row["content_counts"] = {
        axis.value: count for axis, count in result.report.content_counts.items()
    }
    row["failures"] = sorted(record.key for record in result.failures())
    row["records"] = [_record_row(record) for record in result.records]
    # 洞进 JSON 而不是只进 stdout：2026-12-23 那通报废的 n=1 落盘件正是「读了 JSON 以为
    # 跑完了 20 题」，而 `task_count` 在 `as_row()` 里已经是跑成的题数，两枚一起才闭合。
    row["unmeasured"] = [hole.as_row() for hole in result.unmeasured]
    return row


def json_row(result: TierResult) -> dict[str, object]:
    """一档的 JSON 体（薄封装，实体在 `result_row`）。

    保留这个名字而不让用例直接改调 `result_row`，是因为 `TaskReport.as_row()` 里那枚
    `verdict_counts` 是**以枚举为键**的映射——`json.dumps` 配 `default=str` 会把键洗成
    `"<TaskVerdict.PASS: 'pass'>"`，那是可读但不可比对的字面量，而这份 JSON 的用途正是
    「下一通拿来 diff」。保留原键名不改报告对象的形状：`as_row` 的键名 == 字段名那条契约
    由 `agent_metrics` 自己钉。
    """
    return result_row(result)


def _cell(value: object) -> str:
    """表上的一格：`None` 印「不适用」而不是 `None`。

    这不是排版洁癖。`None` 在这一族里有两种来路——「这一维没有分母」（臂 = 固定管线）与
    「这一维没跑到数」（成本两列缺 usage），而 f-string 直插会把两种都印成裸 `None`，
    读起来像探针坏了。**0 与空串都不许顶替它**（规矩 10）。真读数一律原样印。
    """
    return "不适用" if value is None else str(value)


def render_metrics(report: TaskReport) -> str:
    """四指标各一行，**按 §3 的原话点名**而不是按字段名。

    完成率印两枚（/可判 与 /全题）——只印其一就是模块 docstring 说的那两种藏法之一。
    `forbidden_tool` 即便为 0 也在场：那一格为 0 是一条读数，不是「没量」。
    对照臂上工具与跳数那两族走 `_cell`，于是「不适用」在表上占一格而不是消失——
    消失会让读者以为那一列没印，进而去别处找它。
    """
    forbidden_keys = (
        "不适用"
        if report.forbidden_tool_keys is None
        else ", ".join(report.forbidden_tool_keys) or "（零）"
    )
    return "\n".join(
        (
            f"  指标 1 完成率：通过 {report.passed} / 可判 {report.judged}"
            f" = {report.passed_over_judgable}；/ 全 {report.task_count} = {report.passed_over_all}"
            f"（判不了 {report.unjudgable_tasks}）",
            f"         四档失败各有归属：forbidden_tool={_cell(report.forbidden_tool_tasks)}"
            f" missing_tool={_cell(report.missing_tool_tasks)}"
            f" wrong_outcome={report.wrong_outcome_tasks}"
            f" unjudgable={report.unjudgable_tasks}",
            f"         forbidden_tool 题号：{forbidden_keys}",
            # 内容轴挂在指标 1 之下而**不叫「指标 5」**：任务书 §3 的对外契约是四指标，
            # 升成一枚就会被下一位拿去算进基线，而它的量纲是「有没有说出那个具名值」，
            # 与通过/失败不是一回事。「不进」那三个字是这一行的牙，删掉它就只剩排版。
            f"         内容轴（正交列，不进完成率也不进其余三枚）："
            f"hit={report.content_counts[ContentAxis.HIT]}"
            f" miss={report.content_counts[ContentAxis.MISS]}"
            f" na={report.content_counts[ContentAxis.NA]}"
            "；na = 这一题没有具名锚点，**不是答错**",
            f"  指标 2 工具选择：恰好 {_cell(report.tool_selection_accuracy)}"
            f"（多调 {_cell(report.over_called_tasks)} / 漏调 {_cell(report.under_called_tasks)}，"
            "两向分开）",
            f"  指标 3 跳数：均步 {_cell(report.mean_steps)} 均跳 {_cell(report.mean_tool_calls)}；"
            f"触预算 步={_cell(report.steps_capped_tasks)}"
            f" 配额={_cell(report.tool_calls_capped_tasks)}"
            f" 墙钟={_cell(report.wall_capped_tasks)}（任一={_cell(report.budget_hit_tasks)}）",
            f"  指标 4 成本：token 中位 {_cell(report.median_tokens_total)}"
            f" 均值 {_cell(report.mean_tokens_total)}"
            f"（缺 usage {report.tasks_without_usage}："
            f"话术拒答 {report.usage_refusal_tasks} / 未记 {report.usage_unaccounted_tasks}）；"
            f"秒 中位 {_cell(report.median_latency_ms)} 均值 {_cell(report.mean_latency_ms)}",
        )
    )


def render_miss_causes(result: TierResult | FixedResult) -> str:
    """把**漏调那一行**拆成因（2026-12-24 格 49）：档名 + 计数 + 该拧哪个旋钮。

    为什么单列一段而不并进 `render_metrics` 的指标 2：那一行说的是「漏了几题」（分母），
    这一段说的是「每一题该找谁改」（注脚）。并进去会让下一位拿它去算完成率，
    而成因**不进任何分母**——它与内容轴同一律（`rules/agent-10.md`「内容轴是第二根轴」）。

    三条形状是刻意的：
    ① **五档全列在场上**，包括计数为 0 的那几档。「为 0」是一条读数而「这一档没有载体」不是，
       省掉 0 那几枚就会让两件事同形（本文件头 `_cell` 那段与 `forbidden_tool` 同一格理由）。
    ② **「未量」自成一列**，不并进 `anchorless_unseparable`。前者是「调用方没递结构量」，
       后者是「递了，而这题压根没有锚点侧表」——把没接的量具写成载体缺口，
       读起来就像「我方已查过，是我判不了」，而那格其实谁都没看过（规矩 10）。
    ③ **对照臂不借这一列**：固定管线的判定值域里没有工具那两档（`fixed_verdict` 收窄成三档），
       所以它交回的「全零」不是读数。这里明写「没有工具面」而不是印一张空表。
    """
    if any(record.arm == FIXED_ARM for record in result.records):
        return (
            "  漏调成因：这一臂**没有工具面**（固定管线压根没有「该不该调」这一维），"
            "所以下面不是一张全零表，而是这一列对它不成立"
        )
    missed = [r for r in result.records if r.verdict is TaskVerdict.MISSING_TOOL]
    counts = dict.fromkeys(MissCause, 0)
    unmeasured = 0
    for record in missed:
        if record.miss_cause is None:
            unmeasured += 1
        else:
            counts[record.miss_cause] += 1
    cells = " ".join(f"{cause.value}={counts[cause]}" for cause in MissCause)
    lines = [f"  漏调成因（漏调 {len(missed)} 题，**不进任何分母**）：{cells} 未量={unmeasured}"]
    if not missed:
        lines.append("    · 零漏调 → 本段没有成因可归；这一行是读数，不是「没量」")
        return "\n".join(lines)
    for cause in MissCause:
        if counts[cause]:
            lines.append(f"    · {cause.value} — {MISS_CAUSE_READING[cause]}")
    if unmeasured:
        lines.append("    · 未量 — 调用点没递声明结构量，**不是**「判不出成因」")
    return "\n".join(lines)


def render_env_note(injected: tuple[str, ...]) -> str:
    """把「本次构造 Settings 前摘掉了什么」印成一句人话（**只给键名，值一概不回**）。

    为什么这句必须在表头而不在 docstring 里：这张表的读者要能看出跑它的那台机器上
    **有一份 `.env` 在场**——否则「我在自己机器上跑出 0.8」与「别人复现出来 0.8」之间
    没有任何线索说它们是同一次实验。摘掉的键名恰好是那份 `.env` 的形状，印它不印值。
    """
    if not injected:
        return (
            "环境隔离：本次没有摘掉任何键——启动环境里就没有 import 期注入的那一族"
            "（见 kb/tools/launch_env.py）。"
        )
    return (
        f"环境隔离：构造 Settings 前摘掉了 {len(injected)} 枚 import 期注入的键"
        f"（{', '.join(injected)}）——它们来自宿主 `.env`"
        "（`pymilvus` 在 import 期裸调 `load_dotenv()`），**不是本次读数的一部分**；"
        "只印名字不印值。要让其中哪一枚生效，请在启动环境里显式导出它。"
    )


def render_tiers(tiers: Sequence[str]) -> str:
    """表头点名「本跑了哪几档」，并在**没有真上游档**时把这句话说不成立。

    为什么这一行必须进表头而不是只留在段头：2026-12-23 用户把交回的真上游处方粘贴时折了行，
    `--tiers answer-key,upstream` 整段掉到下一行（zsh 报 `command not found: --tiers`），于是
    探针按**默认全桩档**跑成一张完整表并打出「四条自检全过：这张表配叫基线」。**一张绿的桩表
    与一张绿的真模型表此前只差段里那一枚档名**，而读表的人先看表头与 VERDICT——这正是规矩 10
    里「零真调用」与「没印这一行」互相顶替的形状。分档本身是对的（默认全桩档让离线复现零门槛），
    要修的是它**不声明自己没打网络**。

    「按题计费」那句话不是提示而是射程：真上游一跑 20 题 x 两臂，报出来的数是要拿去和账号
    账单对得上的，表头把它写死，下一位就不会顺手加 `--repeat`。

    **原句到这里还写着「（`main` 里另有硬拦）」，2026-12-24 起改口**：那一格已经从硬拦换成
    「未带 `--allow-upstream-repeat` 就申报预计成本并退 2」（见 `probe_agent_tasks.main` 与
    `_refuse_an_upstream_repeat_without_authorization`），带旗标就放行。改的是**拦人的那把手**
    而不是这句话的射程——放行之后那一跑的表头仍写着同一句，账单仍要对得上。载体用例各钉一头：
    `test_the_upstream_repeat_is_refused_without_the_flag_and_costs_nothing`（旗标那一侧）与
    `test_render_tiers_marks_whether_the_real_tier_was_measured`（这枚锚串那一侧）。
    """
    named = " / ".join(tiers)
    if UPSTREAM_TIER in tiers:
        return f"档位：{named}（其中 {UPSTREAM_TIER} 走**真模型上游、按题计费**）"
    return (
        f"档位：{named}（全是桩档，**零真调用**；本跑没有 {UPSTREAM_TIER} 档，"
        "所以这张表的数不是真模型读数）"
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
