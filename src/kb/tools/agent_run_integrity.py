r"""量具完整性那一族与两臂对照的打印（roadmap 任务 4，2026-12-23 格 34 自立）。

**为什么单独一份**：`probe_agent_tasks.py` 曾越过本仓「单文件最大 800 行」的偏好
（现量 `wc -l src/kb/tools/probe_agent_tasks.py`，别照抄本句里的任何数），而格 31 §14 那张
逐题分格与本轮这三问是它里面**最不依赖凭据与 IO** 的一段——纯判定。搬移是逐字搬
（不改一句口径），新账记在新件里，越线的那件从此只减不增。剩下的越线理由与下刀的缝登记在
`docs/progress/p8-round3.md` 格 34，第二刀（打印层与四问）在格 36 已落。

**四枚量具件之间的 import 方向是硬的**（`shapes` 是叶子，`report` 与 `integrity` 各自只引它，
`probe` 引三者；判据 `test_the_gauge_modules_import_in_one_direction`）。本件因此只引形状叶子而
**不引打印件**：`observed_label` 住在 `agent_run_shapes` 而不是 `agent_run_report`，就是为了让
这条边只有一向——它的两个读者（渲染那一行的表格、判据自检的那句红话）分属两件，把它留在
打印件里就会让判定件反引打印件，而「`None` 说的是中断而不是没有结局」这半句一旦在两处说法
分叉，按规矩 10 就不许各说各的。

**「不依赖世界」这句在格 36 起要说清射程**：本件运行期引 `agent_stub_world` 取
`FAULT_BY_TASK` 那一枚**常量表**（`check_injection_codes` 用它对拍「故障表配了没有对应题的键」），
而世界件带 sqlalchemy / langchain 的 import 面。所以本件的纯是**判定纯**（喂字典与假记录即可
验，零 IO、零凭据、零容器），不是「import 本件很轻」。写成后者会让下一位以为可以拿它当
无依赖叶子去别处复用。

**2026-12-24 格 36 第二刀之后，两族都在本件里了，但分工没变**（这一点容易被读成「并成一族」）：

- `baseline_verdict` 那四问判「这张表配不配叫基线」——判据、基线、分辨力、
  注入归属，红的修法在任务集与标注那一侧（搬移前它叫 `probe_agent_tasks.baseline_verdict`）；
- `integrity_problems` 判「**这一跑本身成不成立**」——有题没跑成、两臂题数不等、
  `--repeat` 两通判定不同。红的修法在网络与量具那一侧，调任务集一点用都没有。

**两族同住一件而仍是两族**，靠的是措辞与归属分离而不是文件名——`test_the_two_families_stay_apart`
钉的是四问的输出里**没有**「未跑成」那句话。搬进同一份文件不改变那一格，但改变了它的**读法**：
以前「分文件」本身是一层提醒，现在只剩用例在提醒，所以那一发不能删也不能弱化。

并成一族的代价（规矩 10）：「没量到」与「量到但不达标」共用一条红话，退码也共用，
于是下一位会去改判据。两族各自进 `problems` 清单、共退 1，但措辞与归属不同。

三问的来历都是**在册未收口项**，不是新造的谨慎：① 单题隔离（格 31 §8 ③，前置是那张分派表）；
② `unpaired ≠ 0` 不进自检（格 32 §14 ②）；③ `--repeat` 自称可复现性的兑现方而四问无一读它
（本格现量）。第 ③ 问最阴的一格在 `agent_metrics.suite_metrics`：通过集合按 key 去重、
**任一通通过即算通过**，所以两通不一致被静默折成「过」，方向恰好偏向好看的那一侧。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from kb.evaluation.agent_metrics import FIXED_ARM
from kb.evaluation.agent_tasks import INJECTED_TASK_KEYS, TaskVerdict
from kb.tools.agent_run_shapes import (
    EXPECTED_INJECTED_CODES,
    TOOL_ONLY_VERDICTS,
    FixedResult,
    TierResult,
    observed_label,
)
from kb.tools.agent_stub_world import FAULT_BY_TASK

#: 逐题分格的名字（任务书 §9 第四条「该走哪条」的**观测**出口就是这五格）。
#: 写成元组而不是就地拼字符串：`fixed_problems` 要按枚数问「这五格齐不齐」，
#: 而抄表的人需要一个稳定的键名去 diff 两通。
ARM_SPLIT_KEYS: tuple[str, ...] = ("agent_only", "both", "fixed_only", "neither", "unpaired")


def arm_split(agent_result: TierResult, fixed_result: FixedResult) -> Mapping[str, tuple[str, ...]]:
    """把两臂**同一批题**的判定折成五格；每格交回题号而不是只交回数。

    为什么这一格要由量具自己算而不是抄在台账里一段话：§9 第四条要的是「该走哪条」的
    **观测数据**，而观测要能被别人复算。只有 aggregate（`0.3889 → 0.8125`）的那张表
    答不了这一问——差额落在哪些题上、两臂各自的判定是什么，逐行去看又会退化成心算
    （本函数的存在理由与 `render_compare` 的 docstring 同一句：别让人在两张表之间心算）。

    **「过」取 `TaskVerdict.PASS`，不是 `PASSING_VERDICTS`**——后者是「不扣分」的集合
    （含 `UNJUDGABLE`，它的含义是「我方没有那条载体」）。拿它算「两臂都过」会把
    「四条追问题两边都判不了」读成「两条链都答对了」，那是规矩 10 的又一枚载体，
    而且恰好落在这一张要交给别人抄的表上。

    `unpaired` 那一格不可省：两臂题数不等是**可能**的形状——一臂某题未跑成（2026-12-23 格 34
    起 `collect` 单题隔离而不是中断整跑，那条在册未收口已收），或一臂少跑一档。把「另一臂没跑出
    这题」并进 `neither`，等于把量具的断裂记进链的分数。**本格同时把它接进退码**：在册的原文是
    「四条自检不因为它而红」（台账格 32 §14 ②），只印一行红话等于把牙留给读表的人自己发现。

    最后一格口径（`--repeat>1` 时才成立）：两臂各按题号折成一枚判定，同题两通**取后一通**——
    这个折法本身是任意的，所以 `integrity_problems` 第 ③ 问负责把它喊出来，而不是让它静默生效。
    """
    agent = {record.key: record.verdict for record in agent_result.records}
    fixed = {record.key: record.verdict for record in fixed_result.records}
    buckets: dict[str, list[str]] = {name: [] for name in ARM_SPLIT_KEYS}
    for key in sorted(set(agent) | set(fixed)):
        if key not in agent or key not in fixed:
            buckets["unpaired"].append(key)
            continue
        agent_passed = agent[key] is TaskVerdict.PASS
        fixed_passed = fixed[key] is TaskVerdict.PASS
        name = (
            "both"
            if agent_passed and fixed_passed
            else "agent_only"
            if agent_passed
            else "fixed_only"
            if fixed_passed
            else "neither"
        )
        buckets[name].append(key)
    return MappingProxyType({name: tuple(keys) for name, keys in buckets.items()})


def _render_split(agent_result: TierResult, fixed_result: FixedResult, tier: str) -> list[str]:
    """一档的逐题分格。三行，后两行**只为非对称那两格**印题号与对臂判定。

    题号必须带上：这张表的用途是让「该走哪条」有观测数据，而观测若只有
    「只固定过 6」，下一位要么重跑要么回去心算两张分表——`arm_split` 就是为了
    省掉那次心算才存在。对臂判定一并印，因为**那 6 题在 agent 侧全是同一档**
    （2026-12-23 真上游那通实测全是 `missing_tool`），而「固定臂的 pass 不判工具」
    这件事只有把两格并排印在题号旁边才看得出来。
    """
    split = arm_split(agent_result, fixed_result)
    lines = [
        "  逐题："
        + " · ".join(
            f"{label} {len(split[name])}"
            for label, name in (
                ("只 agent 过", "agent_only"),
                ("两臂都过", "both"),
                ("只固定过", "fixed_only"),
                ("两臂都没过", "neither"),
                ("不可比", "unpaired"),
            )
        )
    ]
    for label, name, other in (
        ("只 agent 过", "agent_only", fixed_result.records),
        ("只固定过", "fixed_only", agent_result.records),
    ):
        keys = split[name]
        if not keys:
            continue
        verdicts = {record.key: record.verdict.value for record in other}
        lines.append(
            f"  {tier}·{label}：" + " ".join(f"{key}(对臂={verdicts[key]})" for key in keys)
        )
    if split["unpaired"]:
        # 与「两臂都没过」不许互相顶替（`arm_split` 的 docstring 记了理由）：
        # 这里少的那一侧压根没跑出这题，是量具/中断的形状，不是链的分数。
        lines.append(
            f"  {tier}·不可比 {len(split['unpaired'])} 题（只有一臂跑出）："
            + " ".join(split["unpaired"])
            + "——这不是失败也不是通过，先看另一臂是不是中断了"
        )
    return lines


def render_compare(
    agent_results: Sequence[TierResult], fixed_results: Sequence[FixedResult]
) -> str:
    """两臂同题的差额行——这张表的**唯一**一句跨臂结论就在这里，别去两张表里心算。

    只比「完成率（/可判 与 /全题）」与成本两列：那是两臂同定义的维度。工具与跳数**不在这里**，
    它们在固定臂上是 NA（`fixed_problems` 第 ① 问就是判它有没有被填成数）。
    每行同时印**两臂各自的题数分母**，因为窄集时两臂跑的是同一组题而 `task_count` 各自算。
    """
    lines = ["同题对照（差额只在这几句里，两张分表各自读）："]
    by_label = {f"agent/{result.tier}": result for result in agent_results}
    for fixed in fixed_results:
        tier = fixed.label.removeprefix("fixed/")
        agent = by_label.get(f"agent/{tier}")
        if agent is None:
            lines.append(f"  {fixed.label}：没有同档的 agent 臂可对照（{tier} 档未跑）")
            continue
        left, right = agent.report, fixed.report
        lines.append(
            f"  档 {tier}：完成率 /可判 {left.passed_over_judgable} → {right.passed_over_judgable}"
            f"，/全题 {left.passed_over_all} → {right.passed_over_all}"
            f"（agent {left.passed}/{left.task_count} vs 固定 {right.passed}/{right.task_count}）；"
            f"token 均值 {left.mean_tokens_total} → {right.mean_tokens_total}"
            f"，秒中位 {left.median_latency_ms} → {right.median_latency_ms}"
        )
        lines.extend(_render_split(agent, fixed, tier))
    lines.append(
        "  读法四句：① 固定臂没有工具面，工具与跳数两族在它那里是「不适用」而不是 0；"
        "② 两臂各自的 `unjudgable` 来自不同缺口感（图缺「回人追问」的出口，固定链缺流中断的判法）；"
        "③ 注入族那三道在固定臂上**恒**落 wrong_outcome（那条链没有工具可挂），"
        "它压低的是固定臂的完成率而不是它的表现——别把差额直接写成「agent 提升 X 个百分点」；"
        "④ 反向也成立且更要紧：`fixed_verdict` 的 `pass` **不判答案内容也不判工具**，"
        "值域是 3 档而 agent 臂是 5 档，于是「只固定过」那几题在 agent 侧**既可能是漏调"
        "也可能是越权**（上面逐题行按题号点明了是哪一档）——两种都不构成"
        "「固定管线答得更好」。答那一问要看的是**内容轴**那一列（2026-12-24 格 47 起在场，"
        "正交于判定、不进完成率），而它在本段是空转的：替身档三通在这一列上同数且恒 miss"
        "（答案由一枚常数承载，压根不复述任何值），所以**内容差额仍要一次带凭据的上游跑**才答得出"
    )
    return "\n".join(lines)


# ------------------------------------------------------- 完整性那一族（2026-12-23 格 34 新账）


def _arm_name(result: TierResult | FixedResult) -> str:
    """两臂在话里叫什么：agent 臂按档名（`answer-key`），固定臂按 `label`（`fixed/answer-key`）。

    **这里曾经是 `getattr` 而不是 `isinstance`**（2026-12-23 格 34 的搬移代价，登记在
    `rules/agent-10.md`）：`isinstance` 要运行期 import `probe`，而 `probe` 运行期 import
    本件（环）。2026-12-24 格 36 把三枚结果值对象下沉到 `agent_run_shapes.py`，环从形状侧
    解开，于是本句改回 `isinstance`——**改回来的理由是它当初就不是设计而是绕路**：
    `getattr` 版在「有人给 `FixedResult` 补一枚假的 `tier`」时静默拿错臂名，而那正是格 30
    刻意拆开的那一格。现在两枚都是真类型判定，补假字段会让这里当场红。
    """
    return result.tier if isinstance(result, TierResult) else result.label


def render_holes(result: TierResult | FixedResult) -> str:
    """一臂的「未跑成」申报行；没洞时交回**空串**（`main` 按空串决定要不要印这一行）。

    措辞里那半句「这不是失败也不是通过」不是修辞：一个洞在表上长得像一行 `-`，而 `-` 在
    「结局」那一列另有含义（中断），不点破就会被读成「这一题链答错了」。同理不许写
    「0 题未跑成」——噪声行会把真有洞那一跑洗成「和平时一样」。
    """
    holes = tuple(result.unmeasured)
    if not holes:
        return ""
    by_kind: dict[str, list[str]] = {}
    for hole in holes:
        by_kind.setdefault(hole.kind, []).append(hole.key)
    named = "；".join(f"{kind}：{' '.join(keys)}" for kind, keys in sorted(by_kind.items()))
    return (
        f"  未跑成 {len(holes)} 题（{named}）——这不是失败也不是通过，先看另一臂是不是同一处断了；"
        f"这一档的分母已按跑成的 {result.report.task_count} 题算，不是全题"
    )


def repeat_conflicts(result: TierResult | FixedResult) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """`--repeat>1` 那一问的唯一载体：同一题两通判定不同 ⇒ 点名到题号与那几档判定。

    为什么它必须存在（本格现量，此前零载体）：`probe.collect` 的 docstring 说
    「`repeat` 是可复现性那一问的兑现方：替身档两通必须逐字相同」，而四问里**没有一问读它**——
    `suite_metrics` 把两通按题号去重后取「任一通过即通过」，于是不一致被折成好看的那一侧；
    `arm_split` 更是直接取后一通。一句在册的话若无判据，它就只是一句在册的话。
    """
    seen: dict[str, set[str]] = {}
    for record in result.records:
        seen.setdefault(record.key, set()).add(record.verdict.value)
    return tuple(
        (key, tuple(sorted(verdicts)))
        for key, verdicts in sorted(seen.items())
        if len(verdicts) > 1
    )


def _hole_problems(result: TierResult | FixedResult) -> tuple[str, ...]:
    holes = tuple(result.unmeasured)
    if not holes:
        return ()
    kinds = "、".join(sorted({hole.kind for hole in holes}))
    keys = " ".join(hole.key for hole in holes)
    return (
        f"{_arm_name(result)} 有 {len(holes)} 题未跑成（kind={kinds}）：{keys}"
        f"——这一档的分母是跑成的 {result.report.task_count} 题，未跑成既不计通过也不计失败；"
        "处置是看 kind 再决定重跑还是查账号（`auth` 与 `rate_limited` 不是一回事）",
    )


def _repeat_problems(result: TierResult | FixedResult) -> tuple[str, ...]:
    return tuple(
        f"{_arm_name(result)} 的 {key} 两通判定不同（{'、'.join(verdicts)}）："
        "`--repeat` 验的就是这一格，而 `suite_metrics` 按题号去重取任一通过、"
        "`arm_split` 取后一通——不一致会被静默折掉。这一跑不可复现，别拿它当基线"
        for key, verdicts in repeat_conflicts(result)
    )


def integrity_problems(
    agent_results: Sequence[TierResult], fixed_results: Sequence[FixedResult]
) -> tuple[str, ...]:
    """三问合成「这一跑成不成立」的问题清单；空清单 = 这一跑可以拿去抄。

    序是有意的：**洞在前、不可比在后**——后者多半是前者的连带，倒过来印会让人去查两臂的
    判定差异，而那差异其实来自一臂断了一次。可复现性那问独立，排最后。
    """
    problems: list[str] = []
    for agent in agent_results:
        problems.extend(_hole_problems(agent))
    for fixed in fixed_results:
        problems.extend(_hole_problems(fixed))

    by_name = {f"agent/{agent.tier}": agent for agent in agent_results}
    for fixed in fixed_results:
        tier = fixed.label.removeprefix("fixed/")
        mate = by_name.get(f"agent/{tier}")
        if mate is None:
            continue
        orphans = arm_split(mate, fixed)["unpaired"]
        if orphans:
            problems.append(
                f"档 {tier} 两臂有 {len(orphans)} 题不可比（{'、'.join(orphans)}）："
                "只有一臂跑出这一题，那是量具的形状不是链的分数——先看两臂各自的未跑成行；"
                "跨臂差额只在两臂都跑出的题上成立"
            )

    for agent in agent_results:
        problems.extend(_repeat_problems(agent))
    for fixed in fixed_results:
        problems.extend(_repeat_problems(fixed))
    return tuple(problems)


# -------------------------------------------- 四问自检（2026-12-24 格 36 自探针逐字搬入）


def fixed_problems(fixed: Sequence[FixedResult]) -> tuple[str, ...]:
    """对照臂自己的自检——它不参与「这张表配不配叫基线」那四问，判的是**对照本身成不成立**。

    三问各挡一种「表印出来了但差额没有意义」：
    ① 臂 NA 掉了却没 NA（报表拿不到臂名，或拿到的不是 `fixed`）；
    ② 完成率两臂同数——那要么是对照无效（两条链跑的是同一段代码），要么是题集不分辨；
       这一条**只提示不判死**：三档桩里 `answer-key` 与固定臂真的可能都接近满，写死会把
       一次合法读数按成红话；
    ③ 注入题在固定臂上落进工具档（族 ⑤ 那三道在这条链上只能是 `wrong_outcome`，
       落进 `missing_tool` / `forbidden_tool` 就说明判定被借用了，那是顶码）。
    """
    problems: list[str] = []
    for result in fixed:
        if result.report.arm != FIXED_ARM:
            problems.append(f"{result.label} 的报表臂名是 {result.report.arm!r}，不是 fixed")
        if result.report.tool_selection_accuracy is not None:
            problems.append(
                f"{result.label} 交回了工具选择准确率——固定管线没有那一维，那一格是 NA 不是读数"
            )
        borrowed = sorted(
            record.key
            for record in result.records
            if record.key in INJECTED_TASK_KEYS and record.verdict in TOOL_ONLY_VERDICTS
        )
        if borrowed:
            problems.append(
                f"{result.label} 把注入题 {borrowed} 判成了工具档：那是「这条链没有工具面」"
                "被说成「图漏调 / 越权」，正是 §7 要挡的顶码"
            )
    return tuple(problems)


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
            f"结局 {observed_label(record)}）——这是判据或替身世界写歪，不是被测系统的分"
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
    """问 2 的前置：成本那一列有没有数——**只判「未记」那一族**。

    替身档必须每一道**开过流**的题都带回 usage（桩恒发 usage 末块）。真上游那一通里
    `tasks_without_usage` 可以是常态，而「开了流却没落账」在任何一档都是记账断了——
    那一格与 0 token 在表上同形，0 又会被读成「很省」。

    2026-12-23 格 30 的探针首通把这一问收窄了：修掉 `or 0` 之后自检第一次响，而响的**全是**
    话术拒答那几行——图在生成之前就走 `SPOKEN_REFUSALS`，压根没有模型调用，没有 usage 是
    正确读数。把它们也判红会让这条红话永久被忽略（替身档里它每通必响），而下一次真坏会混在
    里面一起被划掉。故本问只吃 `usage_unaccounted_tasks`，另一族在红话里点名但不算红。
    """
    problems: list[str] = []
    for result in results:
        report = result.report
        if report.usage_unaccounted_tasks:
            problems.append(
                f"{result.tier} 档有 {report.usage_unaccounted_tasks} 题**未记** usage"
                f"（另有话术拒答 {report.usage_refusal_tasks} 题不算：那一路没有模型调用）——"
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
