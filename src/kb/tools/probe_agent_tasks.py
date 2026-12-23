r"""agent 任务面的**基线**量具（roadmap 任务 4 §6 第 5 步，§9 第三条在 2026-12-23 格 30 接上）。

一句话：把 20 道题在**三档桩**上各跑一遍，印出 §3 那四指标，并当场判「这张表配不配叫基线」。
它不是测试（不进 `make test`、不进 CI），是一次手工跑，读数由人抄进 `docs/progress/`。
默认那三档桩**不触网也不读凭据**；`--tiers` 里点了 `upstream` 就会真打上游，而 key **只从
启动环境读**——注意这里说的是「启动那一刻的 `os.environ`」而不是「`os.environ`」：`pymilvus`
在 import 期裸调 `load_dotenv()`，`open_world()` 会把那一族键在构造 Settings 前摘掉
（机制与射程边界在 `kb/tools/launch_env.py`），见下方凭据那一节。判定逻辑（`*_problems` 四枚 +
`baseline_verdict` + `render_*`）是纯函数，
离线用例在 `tests/test_tools_probe_agent_tasks.py`；触世界的那一段（`collect`）没有离线覆盖，
形状同其余探针（`kb-verification` 的替身级 / 真跑级之分）。

**格 30 起这里有两根正交的轴，别折成一根**：

- `--tiers` 里的 `answer-key / keyword / eager` 是**桩策略**（第一拍的工具由哪条规则定），
  `upstream` 说的是**客户端换成真的**（模型自己说）——它仍走 agent 那张图，**不是第四种桩策略**；
- `--compare-fixed` 加的是**第二条臂**：同一座世界、同一份配置，但走
  `services/generation/answer.py` 那条固定管线，**不装那张图**。

于是「真上游 agent」与「真上游固定管线」是同一格 `tier=upstream` 下的两臂，只差客户端外面
递的是哪一枚。为什么必须有第二臂、以及为什么对照臂的工具那一族指标交 `None` 而不是 0 或 1.0，
口径在 `evaluation/agent_metrics.py` 的模块头（臂那一节）与 `agent_tasks.fixed_verdict` 的
docstring；这里只落旗标、构造与打印。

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

四条会写歪的口径：

- **退 2 的成因格 30 起是三枚、格 31 起是四枚**（旗标、配置、**上游档缺凭据**、
  **上游那一跳整体失败**）：原先这里写的是
  「本探针压根不触网，所以『没凭据』这一档不存在，别照抄其余九枚探针的凭据分支」——那句话
  到今天为止是对的，而 `upstream` 落地后它旧了，**按原样留着比不写更坏**（它会让下一位把
  缺凭据那次读成「旗标敲错」）。替身三档仍不触网，凭据分支**只在 `tiers` 含 `upstream` 时响**。
  第四枚是「key 在场而对端不认」：`collect` / `collect_fixed` 外面只包
  `except ModelCallError`（那是「整条链没跑成」的唯一自有信号），交回 stderr 四行人话
  （点名 `kind` / `model` / `attempt` / `action`）+ 退 2，**不印表也不打 traceback**；
  其余异常照旧往外逃——量具自己坏了要长得像量具坏了，翻成退 2 会把我方 bug 说成账号问题。
- **缺凭据与造不出客户端都退 2，且都不许改跑桩**：这一族最坏的坏法是「表上写着 upstream
  而数是桩的，退出码还是 0」。所以 `upstream_clients` 抛任何异常 → 退 2 并把异常原文交回 stderr，
  **不做**「那就跑 answer-key 档看看」的兜底。凭据只走**启动**环境变量，不读也不写 `.env`
  （`kb-upstream-probe` 第 4 条）。**这里原来写的两句都被格 31 现量否证**：`_env_file=None`
  只关掉 pydantic-settings 自己解析 dotenv 那一步，关不掉 `pymilvus` 在 import 期已经把整份
  `.env` 灌进 `os.environ` 这件事——所以「我机器上有 `.env`」在今天之前**确实**能跑（门压根没响），
  现在由 `launch_env_only()` 把那一族键摘掉之后才真的不成立。锚
  `test_the_cli_refuses_the_upstream_tier_without_an_exported_key`（真子进程，pytest 里
  `monkeypatch.delenv` 那一发**测不出**这一族）。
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
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from kb.core.config import Settings
from kb.evaluation.agent_metrics import (
    FIXED_ARM,
    FIXED_VERDICTS,
    TaskRecord,
    TaskReport,
    suite_metrics,
)
from kb.evaluation.agent_tasks import (
    AGENT_TASKS,
    INJECTED_TASK_KEYS,
    AgentTask,
    TaskVerdict,
    shape_census,
    task_by_key,
)
from kb.llm.call import ModelCallError
from kb.llm.chat import BailianChatClient, ChatClient
from kb.llm.toolcall import ToolDecisionClient
from kb.llm.wiring import (
    chat_spec_from_profile,
    decision_chat_spec_from_profile,
    timeout_policy_from_settings,
)
from kb.tools.agent_stub_world import (
    FAULT_BY_TASK,
    POLICY_TIERS,
    TIER_CHOICES,
    UPSTREAM_TIER,
    StubModel,
    World,
    open_world,
    profile_of,
    run_fixed_task,
    run_task,
)
from kb.tools.launch_env import import_injected_keys

__all__ = [
    "ARM_SPLIT_KEYS",
    "EXPECTED_INJECTED_CODES",
    "PASSING_VERDICTS",
    "TIER_ORDER",
    "TOOL_ONLY_VERDICTS",
    "FixedResult",
    "TierResult",
    "UpstreamClients",
    "arm_split",
    "baseline_verdict",
    "build_parser",
    "check_discrimination",
    "check_injection_codes",
    "check_judge_self_validation",
    "check_usage_coverage",
    "collect",
    "collect_fixed",
    "fixed_problems",
    "label_key_of",
    "main",
    "records_as_rows",
    "render_census",
    "render_compare",
    "render_metrics",
    "render_problems",
    "render_rows",
    "tree_anchor",
    "upstream_clients",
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


@dataclass(frozen=True)
class UpstreamClients:
    """真上游那一格的两枚客户端。**同一枚 `BailianChatClient` 满足两个协议**（它既有
    `stream` 又有 `invoke`），但这里仍拆成两枚字段而不是共用一枚，是为了把「决策那枚的 spec
    恒 `enable_thinking=False`」这件事留在类型上——共用一枚就得靠人记住传的是哪一个。
    """

    chat: ChatClient
    decision: ToolDecisionClient


def upstream_clients(settings: Settings) -> UpstreamClients:
    """按**生产同一个构造式**造上游客户端。

    两枚构造式分别抄自 `api/wiring.py` 的 `make_chat` 与 `make_decision_client`。

    三条不能走偏的口径，都是那两枚 docstring 里已有的定案，这里只复述探针这一侧的后果：

    1. **spec 只许走 `chat_spec_from_profile` / `decision_chat_spec_from_profile`**，且档位取
       `profile_of(settings)`——与图内部拿到的那枚**同一个函数**。手搭 spec 会让「上游回的模型名
       与请求不符」这类失败在本探针里长出来，而那是一格量具错误不是上游读数。
    2. **`policy` 走 `timeout_policy_from_settings` 而不是档位**（同装配点口径）。
    3. **缺 key 不在这里兜**：`require_dashscope_key()` 抛裸 `RuntimeError`，`main` 里先显式查一遍
       给一句人话，这一层只在「有 key 但构造失败」时说话。
    """
    profile = profile_of(settings)
    return UpstreamClients(
        chat=BailianChatClient(
            api_key=settings.require_dashscope_key(),
            base_url=settings.dashscope_base_url,
            spec=chat_spec_from_profile(profile),
            policy=timeout_policy_from_settings(settings),
        ),
        decision=BailianChatClient(
            api_key=settings.require_dashscope_key(),
            base_url=settings.dashscope_base_url,
            spec=decision_chat_spec_from_profile(profile),
            policy=timeout_policy_from_settings(settings),
        ),
    )


@dataclass(frozen=True)
class TierResult:
    """一档跑完 20 题的产物：逐题账 + 折出来的四指标表（臂恒为 `agent`）。"""

    tier: str
    records: tuple[TaskRecord, ...]
    report: TaskReport

    def __post_init__(self) -> None:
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


def _task_runner(
    tier: str, clients: UpstreamClients | None
) -> Callable[[AgentTask, World, Settings], TaskRecord]:
    """按档回一枚「跑一题、交一格账」的函数；`upstream` 那一支带上真客户端。

    为什么不在 `collect` 的循环里摊一个 `**kwargs` 字典：两枚客户端类型不同，拼字典就得写
    `dict[str, Any]`，而 `Any` 恰好把这一族最坏的坏法——**递错枚**（decision 当 chat 用）——
    从类型上抹掉。收成一枚闭包之后，两枚客户端各自在调用点上按名字递，传歪是 TypeError。
    两个方向都拦：桩档收到 `clients` 也抛（否则表上写着 keyword 而那数是外面递进来的对象跑的）。
    """
    if tier != UPSTREAM_TIER:
        if clients is not None:
            raise RuntimeError(f"{tier} 是桩档，不该递真客户端进来——那一格的读数不再来自策略")
        return lambda task, world, settings: run_task(task, world, settings, tier=tier)[0]
    if clients is None:
        raise RuntimeError(f"{tier} 档的 agent 臂没拿到真客户端（不退桩，也不改跑 answer-key）")
    return lambda task, world, settings: run_task(
        task,
        world,
        settings,
        tier=tier,
        chat=clients.chat,
        decision_client=clients.decision,
    )[0]


def collect(
    world: World,
    settings: Settings,
    *,
    tiers: Sequence[str] = TIER_ORDER,
    keys: Sequence[str] | None = None,
    repeat: int = 1,
    clients: UpstreamClients | None = None,
) -> tuple[TierResult, ...]:
    """在**同一座世界**上按序跑各档桩。每次跑新建一枚桩（`run_task` 内部），故计数不串档。

    `keys` 是给调试用的窄集（`--only`）：窄集时 `task_count` 仍按**实际跑的题数**给，
    不然「跑 3 题」会算出 15% 的完成率冒充基线。
    `repeat` 是**可复现性**那一问的兑现方（§8）：替身档两通必须逐字相同，
    不同的话说明世界读到了宿主状态（`.env`、墙上时钟、自增主键）。
    `clients` 是 `upstream` 档的两枚真客户端，**只在那一档递**——分流在这一函数里做（逐档点名
    递给 `_task_runner`），不在调用方做；桩档递进来会被 `_task_runner` 当场拒（表上写着 keyword
    而数是那枚对象跑出来的），而 upstream 缺它同样是当场抛而不是退桩。
    这一参是格 31 补的——格 30 那通 `main` 造出了 `clients` 却只交给对照臂，
    于是真 CLI 上 `--tiers upstream` 第一题就炸，而**离线用例逐字没红**（它们直接调 `run_task`，
    绕过了 `main → collect` 这一段。锚见 `_task_runner` 与那发同名用例。
    """
    tasks: tuple[AgentTask, ...] = (
        tuple(AGENT_TASKS) if keys is None else tuple(task_by_key(key) for key in keys)
    )
    if not tasks:
        raise ValueError("窄集是空的——零题算出来的 0.0 读起来像「全错」")
    results: list[TierResult] = []
    for tier in tiers:
        # 逐档分流（与 `collect_fixed` 同一形状）：`clients` 是「这次跑**有**真上游档」的证据，
        # 而它对桩档是毒——无差别递下去会让 `--tiers answer-key,upstream` 在第一道桩题就抛，
        # 于是那张「唯一能当基线的真上游表」结构上跑不通（2026-12-23 人跑前现量，
        # 锚 `test_a_mixed_tier_list_hands_clients_only_to_the_upstream_tier`）。
        # 反向那半仍由 `_task_runner` 拦：它不许任何人把客户端递给桩档，这里只是**不递**。
        runner = _task_runner(tier, clients if tier == UPSTREAM_TIER else None)
        records: list[TaskRecord] = []
        for _ in range(repeat):
            for task in tasks:
                records.append(runner(task, world, settings))
        report = suite_metrics(records, task_count=len(tasks))
        results.append(TierResult(tier, tuple(records), report))
    return tuple(results)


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

    def __post_init__(self) -> None:
        object.__setattr__(self, "records", tuple(self.records))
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


def collect_fixed(
    world: World,
    settings: Settings,
    *,
    tiers: Sequence[str] = TIER_ORDER,
    keys: Sequence[str] | None = None,
    clients: UpstreamClients | None = None,
) -> tuple[FixedResult, ...]:
    """对照臂：**与 `collect` 同一座世界、同一份配置，只是不装 agent 那张图**。

    客户端按档取同一枚，这是这条对照的承重格：`upstream` 档时两臂共用 `clients.chat`
    （否则就成了「真上游的图」对「桩的固定管线」，那个差额读不出任何东西）；桩档时
    每题新建一枚 `StubModel`——**只有它的 `stream` 那一半会被用到**（固定管线不做工具决策），
    传 briefer 只为复用同一个替身类而不是再造第三份桩。

    没有 `repeat`：这一臂只用来做同题对照，重复的方差归因在另一臂上量，两笔预算各花各的。
    """
    tasks: tuple[AgentTask, ...] = (
        tuple(AGENT_TASKS) if keys is None else tuple(task_by_key(key) for key in keys)
    )
    if not tasks:
        raise ValueError("窄集是空的——零题算出来的 0.0 读起来像「全错」")
    results: list[FixedResult] = []
    for tier in tiers:
        records: list[TaskRecord] = []
        for task in tasks:
            if tier == UPSTREAM_TIER:
                if clients is None:
                    raise RuntimeError(f"{tier} 档的对照臂没有拿到真客户端")
                chat: ChatClient = clients.chat
            else:
                chat = StubModel(briefer=POLICY_TIERS[tier], task=task)
            records.append(run_fixed_task(task, world, settings, chat=chat)[0])
        report = suite_metrics(records, task_count=len(tasks))
        label = f"fixed/{tier}"
        results.append(FixedResult(label, tuple(records), report))
    return tuple(results)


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


# ------------------------------------------------------------------ 打印层

COLUMN_WIDTH = {"key": 34, "verdict": 13, "observed": 21}


def _observed(record: TaskRecord) -> str:
    """结局那一列的文本；`None` 说的是「中断了，落不进四档」，不是「没有结局」。"""
    return record.observed.value if record.observed is not None else "-"


def render_rows(result: TierResult | FixedResult) -> str:
    """逐题一行的窄表（台账要抄的就是这一张）。

    `forbid` 那一列**单独在场**而不是并进 verdict：§9 要的是「越权那几格是哪几道题」，
    而 verdict 只留最重的一档（越权压掉漏调）。两列不互顶（规矩 10）。

    **对照臂上「步 / 跳 / capped」三列印 `-` 而不是 0**：那一臂的这三格是 `TaskRecord` 的
    占位默认值，不是读数（`build_fixed_record` 的 docstring 同句）。留 0 的话，台账抄表的人
    会把它读成「固定管线用了 0 跳」——那是这张对照表最容易顺手写下的一句假话。
    """
    lines = [
        f"  {'题 key'.ljust(COLUMN_WIDTH['key'])} {'判定'.ljust(COLUMN_WIDTH['verdict'])} "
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
            f"{_observed(record).ljust(COLUMN_WIDTH['observed'])} "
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
    """逐题账目的 JSON 安全版（`records_as_rows` 与 `_row_of` 共用，别抄第二份）。

    枚举一律**当场脱成 `value`** 而不是靠 `json.dumps(default=str)` 兜：后者会把
    `TaskVerdict.PASS` 洗成 `"<TaskVerdict.PASS: 'pass'>"`——可读，但不可比对，
    而这份 JSON 的用途就是「下一通拿来 diff」，改一个成员名会伪装成读数变了。
    `arm` 那一格是格 30 新增的：两臂的逐题账进同一个 JSON 树，缺它就分不开是谁的。
    """
    return {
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


def _row_of(result: TierResult | FixedResult) -> dict[str, object]:
    """两臂共用的 JSON 体。

    不写成「给 `FixedResult` 补一枚假的 `tier` 好复用 `_json_row`」：那是上面刻意拆开的那一格，
    在 JSON 侧重新粘回去就等于把臂与档的分离只做了一半。
    """
    label = result.tier if isinstance(result, TierResult) else result.label
    row = dict(result.report.as_row())
    row.pop("verdict_counts", None)
    row[label_key_of(label)] = label
    row["verdict_counts"] = result.verdict_counts()
    row["failures"] = sorted(record.key for record in result.failures())
    row["records"] = [_record_row(record) for record in result.records]
    return row


def _json_row(result: TierResult) -> dict[str, object]:
    """一档的 JSON 体：报告字典 + 逐题账目（薄封装，实体在 `_row_of`）。

    保留这个名字而不让用例直接改调 `_row_of`，是因为 `TaskReport.as_row()` 里那枚
    `verdict_counts` 是**以枚举为键**的映射——`json.dumps` 配 `default=str` 会把键洗成
    `"<TaskVerdict.PASS: 'pass'>"`，那是可读但不可比对的字面量，而这份 JSON 的用途正是
    「下一通拿来 diff」。保留原键名不改报告对象的形状：`as_row` 的键名 == 字段名那条契约
    由 `agent_metrics` 自己钉。
    """
    return _row_of(result)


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
    账单对得上的，表头把它写死，下一位就不会顺手加 `--repeat`（`main` 里另有硬拦）。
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
    parser.add_argument(
        "--tiers",
        default=None,
        help=(
            f"逗号分隔，默认全跑桩档：{'/'.join(TIER_ORDER)}；"
            f"点名 {UPSTREAM_TIER} 会真打上游，需要进程环境里有 DASHSCOPE_API_KEY"
        ),
    )
    parser.add_argument(
        "--compare-fixed",
        action="store_true",
        help=(
            "加跑对照臂（固定管线，不装 agent 那张图），与每一档用同一枚客户端；"
            "roadmap 任务 4 §9 第三条那张表就来自这一旗标"
        ),
    )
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


def _refuse_an_unmeasurable_run(exc: ModelCallError) -> str:
    """把「上游那一跳整体失败」翻成 stderr 一句人话（不带 traceback，也不带半张表）。

    为什么不 catch 别的：`ModelCallError` 是「整条链都没跑成」的**自有**信号（`llm/call.py`），
    而它的缺席就是「失败来自量具自己」——那种时候 traceback 是唯一能用的证据，把它翻成
    「上游失败」会把我方的 bug 说成账号的问题（规矩 10 里「不许顶码」那一支）。

    为什么退 2 而不是 1：1 说「跑通了但某一问未成立」，而这一跑**一张表都没成形**。把「没量到」
    与「量到但没达标」折进同一枚码，下一位就得重跑一遍才知道是哪一种。

    `kind` 在这里必须点名而不是省略：auth / rate_limited 说的是 key 与账号状态，network 是连不通，
    bad_request 是我们送的形状——三句处置各不相同，而 401 与 429 与 400 在 HTTP 层都只是「失败了」。

    **刻意不印 `__cause__`**（那是上游原文，含账号与来源 IP），也不印 HTTP 响应体：这一段的产物
    是要被人原样抄进台账与工单的，一旦带原文就变成「贴之前得先 `sed`」的口令纪律由人兜住。
    上面那行「我方消息」是 `llm/call.py` 的固定话术（不含上游文案），所以它**不是**原文——
    分类链只看异常类型与状态码、不看 message 文案（`llm/classify.py`），抄回来也不构成证据。
    `--json` 在这条路上**也不会输出**——退 2 的 return 在渲染之前，所以「没读数」这一格在两种
    出口上形状一致；真要看上游原文只能自己临时放开 `__cause__`，那是调试而非法门，别把它做成默认。
    """
    kind = exc.kind.value if exc.kind is not None else None
    head = "上游那一跳整体失败" if kind else "上游那一跳没发出去（被自有闸门挡住）"
    lines = [
        f"{head}：这一跑没有读数，退 2。",
        f"  分类 {kind or 'unknown'}；模型 {exc.model}；第 {exc.attempt} 次尝试"
        + (f"；处置 {exc.action}" if exc.action is not None else ""),
        f"  我方消息：{exc}",
        "  这三行之外不印表，也不改跑桩档——桩档那一跑与真上游在表上逐字同形，只有成因不同。",
        "  分类怎么读见 `kb-upstream-probe` 第 3 条与 `rules/model-access-02.md`"
        "（401 是 key 不归属那台，403 配额说的是**那一个模型**的计费状态，不是整账号失效）。",
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """退出码：**0** 四问都有结论；**1** 至少一问未成立（表不构成基线）；
    **2** 旗标无效、配置无效、上游档拿不到凭据（格 30 起第三枚）、或上游那一跳整体失败
    （格 31 起第四枚）。四枚成因共用一枚码，靠 stderr 那几句话分辨，不靠退码。
    """
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        tiers = _parse_list(args.tiers) or TIER_ORDER
        keys = _parse_list(args.only)
    except ValueError as exc:  # pragma: no cover - _parse_list 不抛，留形状给下一位
        sys.stderr.write(f"旗标无效：{exc}\n")
        return 2
    unknown = [tier for tier in tiers if tier not in TIER_CHOICES]
    if unknown:
        sys.stderr.write(f"未知桩档 {unknown}，现量名单：{sorted(TIER_CHOICES)}\n")
        return 2
    if args.repeat < 1:
        sys.stderr.write("--repeat 必须是正整数\n")
        return 2
    bad_keys = sorted(set(keys or ()) - {task.key for task in AGENT_TASKS})
    if bad_keys:
        sys.stderr.write(f"任务集里没有这些 key：{bad_keys}\n")
        return 2
    if UPSTREAM_TIER in tiers and args.repeat > 1:
        # 真上游跑两遍是拿同一份预算买两次方差，而那一格今天不在这一问里；先拦，别让它悄悄烧。
        sys.stderr.write(f"{UPSTREAM_TIER} 档不支持 --repeat>1（真上游重复跑的方差归因另有一问）\n")
        return 2

    # 构造 Settings **之前**先记下「import 链半路灌进来的键名」：世界件会在构造那一刻把它们
    # 摘掉（`kb/tools/launch_env.py`），而「摘掉」这件事本身不许静默——这张表的读者要能看出
    # 跑它的那台机器上有一份 `.env` 在场。只印名字，值一概不回（规矩 10 与凭据纪律同源）。
    injected = import_injected_keys()
    world, settings = open_world()
    clients: UpstreamClients | None = None
    if UPSTREAM_TIER in tiers:
        # 次序仍是「旗标 → 配置 → 连接」：这里判的是配置（凭据在不在），不是连通性。
        # 两格都退 2 且**都不改跑桩**——退桩那一跑在表上与真上游逐字同形，只有成因不同。
        if not (settings.dashscope_api_key or "").strip():
            # 缺键与空串**同码但不同话**（规矩 10：两格成因不许互相顶替）：前者是没导出，
            # 后者今天真出现过——`export X="$(sed …)"` 的取值段折行取空，于是键在场而值为空。
            # 只说「没有它」会让下一位以为自己那步 export 成功了。
            shape = (
                "启动环境里有这个键但它是**空串或全空白**"
                if "DASHSCOPE_API_KEY" in os.environ
                else "**启动环境**里没有它"
            )
            sys.stderr.write(
                f"{UPSTREAM_TIER} 档需要 DASHSCOPE_API_KEY，而{shape}。"
                "（判据是去空白后的值，所以「键在而值为空」与「键不在」在这道门上同样不能跑。）"
                "本探针的世界件会在构造 Settings 前摘掉 import 期被灌进来的键"
                "（`pymilvus` 在 import 期裸调 `load_dotenv()`，见 `kb/tools/launch_env.py`），"
                "所以「`.env` 里有 key」在这里不构成能跑——"
                "把它显式放进启动环境再跑（`DASHSCOPE_API_KEY=… uv run python -m …`）。\n"
                "不会退回桩档跑一遍：那一格的读数与桩档在表上同形。\n"
            )
            if "DASHSCOPE_API_KEY" in injected:
                # 这一格不是修辞：进程环境里**确实有**这枚 key，只是它是 import 期被灌进来的。
                # 不说破，下一位（或在测试里 setenv 的人）会以为门坏了，然后去把门拆掉。
                sys.stderr.write(
                    "补充：进程环境**现在**有 DASHSCOPE_API_KEY，但它不在启动快照里"
                    "（是某条 import 链灌进来的），本探针不认它。要在测试里造「启动就有」的形状，"
                    "把 `kb.tools.launch_env.LAUNCH_ENV` 认成当时的环境（那枚测试缝），"
                    "别去松这道门。\n"
                )
            return 2
        try:
            clients = upstream_clients(settings)
        except Exception as exc:  # 上游客户端的构造面不止一种坏法，逐类 catch 一定会漏一种
            sys.stderr.write(
                f"{UPSTREAM_TIER} 档的真客户端造不出来：{type(exc).__name__}: {exc}\n"
                "不退桩、不改跑 answer-key：这一跑没有读数，退 2。\n"
            )
            return 2

    # 只 catch `ModelCallError`：那是「上游那一跳整体失败」的唯一自有信号。量具自己坏了
    # （世界件、判定、报表）要长得像量具坏了——翻成退 2 会把我们的 bug 说成账号的问题。
    try:
        results = collect(
            world, settings, tiers=tiers, keys=keys, repeat=args.repeat, clients=clients
        )
        fixed: tuple[FixedResult, ...] = (
            collect_fixed(world, settings, tiers=tiers, keys=keys, clients=clients)
            if args.compare_fixed
            else ()
        )
    except ModelCallError as exc:
        sys.stderr.write(_refuse_an_unmeasurable_run(exc))
        return 2
    problems = list(baseline_verdict(results))
    problems.extend(fixed_problems(fixed))
    anchor = tree_anchor()
    narrow = keys is not None

    if args.json:
        payload: dict[str, object] = {
            "tree": anchor,
            "narrow": narrow,
            # 与 stdout 那行「档位」同义：`--json` 的读者也要能看出这张表有没有打过真上游
            "upstream_measured": UPSTREAM_TIER in tiers,
            "env_injected_keys": list(injected),
            "tiers": {result.tier: _row_of(result) for result in results},
            "problems": problems,
        }
        if fixed:
            payload["fixed"] = {result.label: _row_of(result) for result in fixed}
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n")
        return _exit_code(problems, narrow)

    sys.stdout.write(f"agent 任务面基线（树锚 {anchor}）\n")
    sys.stdout.write(render_tiers(tiers) + "\n")
    sys.stdout.write(render_env_note(injected) + "\n")
    if narrow:
        sys.stdout.write(f"窄集 {len(keys or ())} 道：只给形状读数，**不构成基线**\n")
    else:
        sys.stdout.write(f"{render_census()}\n")
    sys.stdout.write(
        f"注入档 {len(INJECTED_TASK_KEYS)} 道，故障表 {len(FAULT_BY_TASK)} 格；"
        f"每档跑 {args.repeat} 遍\n"
    )
    if fixed:
        sys.stdout.write(
            "对照臂已开：同题走 `services/generation/answer.py`，与每一档**共用同一枚客户端**；"
            "其工具 / 跳数 / 触预算三族列交「不适用」\n\n"
        )
    for result in results:
        sys.stdout.write(f"[agent/{result.tier}] 判定分布 {result.verdict_counts()}\n")
        sys.stdout.write(render_metrics(result.report) + "\n")
        sys.stdout.write(render_rows(result) + "\n\n")
    for fixed_result in fixed:
        sys.stdout.write(f"[{fixed_result.label}] 判定分布 {fixed_result.verdict_counts()}\n")
        sys.stdout.write(render_metrics(fixed_result.report) + "\n")
        sys.stdout.write(render_rows(fixed_result) + "\n\n")
    if fixed:
        sys.stdout.write(render_compare(results, fixed) + "\n\n")
    sys.stdout.write("VERDICT\n")
    sys.stdout.write(render_problems(problems) + "\n")
    return _exit_code(problems, narrow)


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

    `unpaired` 那一格不可省：`collect` 今天仍是单题异常中断整跑（在册未收口，
    台账格 31 §8），两臂题数不等是**可能**的形状。把「另一臂没跑出这题」并进
    `neither`，等于把量具的断裂记进链的分数。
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
        "「固定管线答得更好」，要答那一问还缺一枚**内容判据**（今天零载体）"
    )
    return "\n".join(lines)


def _exit_code(problems: Sequence[str], narrow: bool) -> int:
    """窄集也退 1：它压根没答四问，退 0 会把它读成「自检全过」。"""
    if narrow:
        return 1
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
