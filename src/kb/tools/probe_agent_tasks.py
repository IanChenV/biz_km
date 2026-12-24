r"""agent 任务面的**基线**量具（roadmap 任务 4 §6 第 5 步，§9 第三条在 2026-12-23 格 30 接上）。

一句话：把 20 道题在**三档桩**上各跑一遍，印出 §3 那四指标，并当场判「这张表配不配叫基线」。
它不是测试（不进 `make test`、不进 CI），是一次手工跑，读数由人抄进 `docs/progress/`。
默认那三档桩**不触网也不读凭据**；`--tiers` 里点了 `upstream` 就会真打上游，而 key **只从
启动环境读**——注意这里说的是「启动那一刻的 `os.environ`」而不是「`os.environ`」：`pymilvus`
在 import 期裸调 `load_dotenv()`，`open_world()` 会把那一族键在构造 Settings 前摘掉
（机制与射程边界在 `kb/tools/launch_env.py`），见下方凭据那一节。

**格 34 与格 36 两刀之后，本件只剩接线**（旗标、世界、凭据、跑序、退码）——判定与打印各在
一份叶子里，别在本文件里找它们：

- `agent_run_shapes.py`：三档跑序、两枚判定集合、三枚结果值对象（`TierResult` / `FixedResult`
  / `UnmeasuredTask`）；
- `agent_run_report.py`：`render_*` 那一族与 JSON 体（**只印不判**）；
- `agent_run_integrity.py`：四问自检（`baseline_verdict` + `check_*` 四枚 + `fixed_problems`）、
  完整性三问（`integrity_problems`）、两臂分格与对照打印（**只判不印读数表**）。

那些判定都是纯函数，离线用例在 `tests/test_tools_probe_agent_tasks.py` 与
`tests/test_agent_run_integrity.py`；触世界的那一段（`collect` / `collect_fixed`）没有离线覆盖，
形状同其余探针（`kb-verification` 的替身级 / 真跑级之分）。

**格 30 起这里有两根正交的轴，别折成一根**：

- `--tiers` 里的 `answer-key / keyword / eager` 是**桩策略**（第一拍的工具由哪条规则定），
  `upstream` 说的是**客户端换成真的**（模型自己说）——它仍走 agent 那张图，**不是第四种桩策略**；
- `--compare-fixed` 加的是**第二条臂**：同一座世界、同一份配置，但走
  `services/generation/answer.py` 那条固定管线，**不装那张图**。

于是「真上游 agent」与「真上游固定管线」是同一格 `tier=upstream` 下的两臂，只差客户端外面
递的是哪一枚。为什么必须有第二臂、以及为什么对照臂的工具那一族指标交 `None` 而不是 0 或 1.0，
口径在 `evaluation/agent_metrics.py` 的模块头（臂那一节）与 `agent_tasks.fixed_verdict` 的
docstring；这里只落旗标、构造与跑序。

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
就是那个世界件，本族四枚量具件（世界 / 形状 / 打印 / 判定）内部一致比向旧件看齐更值。

**四枚之间的 import 方向是硬的**：`shapes` 是叶子，`report` 与 `integrity` 各自只引它，
本件引三者（`integrity` 不引 `report`——它需要的 `observed_label` 住在叶子里）。
反过任何一条就成环——那不是一次理论事故，而是格 34 唯一那笔搬移代价的来源（当时形状还住在
本件里，`integrity` 只能 `TYPE_CHECKING` import 它们，于是 `_arm_name` 只能用 `getattr`
而不是 `isinstance`；格 36 已把那一格销账）。判据是
`tests/test_tools_probe_agent_tasks.py::test_the_gauge_modules_import_in_one_direction`。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from kb.core.config import Settings
from kb.evaluation.agent_metrics import TaskRecord, suite_metrics
from kb.evaluation.agent_tasks import (
    AGENT_TASKS,
    INJECTED_TASK_KEYS,
    AgentTask,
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

# 对照打印与完整性那一族搬进 `agent_run_integrity.py`（2026-12-23 格 34），四问自检与打印层
# 搬进本件与 `agent_run_report.py`（2026-12-24 格 36）；这里全是**自用 import，不再从本件
# 公开导出**——名字留在 `__all__` 里会让下一位以为分格算法与四问还住这件。
from kb.tools.agent_run_integrity import (
    baseline_verdict,
    fixed_problems,
    integrity_problems,
    render_compare,
    render_holes,
)
from kb.tools.agent_run_report import (
    render_census,
    render_env_note,
    render_metrics,
    render_miss_causes,
    render_problems,
    render_rows,
    render_tiers,
    result_row,
)
from kb.tools.agent_run_shapes import (
    TIER_ORDER,
    FixedResult,
    TierResult,
    UnmeasuredTask,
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
    "UPSTREAM_REPEAT_FLAG",
    "UpstreamClients",
    "build_parser",
    "collect",
    "collect_fixed",
    "main",
    "tree_anchor",
    "upstream_clients",
]

#: 放开 upstream 档 `--repeat>1` 的那枚显式旗标。**源码侧只有一处字面量**：`build_parser` 用它建
#: 选项、拦截话术用它教人怎么放开，两处都引这个名而不是各写一遍——分散成两份就是「改了旗标名而
#: 拦截还在教旧名字」那种静默。
#: **另有一枚刻意不在这里的**：载体用例持一份**独立的同名串**而不 import 本常数，那是正对照
#: （改名必红，否则「话术教的名字」与「实际接受的名字」分叉时用例仍绿）。故「只有一处」这句
#: 的射程是源码侧，不是全仓——2026-12-24 审查指出原措辞落笔即假，按本仓纪律就地改口。
UPSTREAM_REPEAT_FLAG = "--allow-upstream-repeat"

# 预计成本的四枚量级，来源是 2026-12-24 那通人跑读数（`docs/progress/p8-round3.md` 格 38 的
# 落盘件）。**它们是估算而不是账单**（CLAUDE.md 规矩 18：token 是估算，只当弱信号），
# 会随语料扩题、模型档位与账号改价变旧——换的是量级而不是断言：本仓用例刻意只断
# 「话术里出现了量级与『估算』」，不把这些数钉成字面量（钉数就是把一条口径换成一份会过期的读数）。
UPSTREAM_AGENT_PASS_EST_TOKENS = 9_460  # 20 题 x agent 臂 ≈ 473 token/题
UPSTREAM_FIXED_PASS_EST_TOKENS = 12_340  # 20 题 x fixed 臂 ≈ 617 token/题
UPSTREAM_RUN_EST_TOKENS = UPSTREAM_AGENT_PASS_EST_TOKENS + UPSTREAM_FIXED_PASS_EST_TOKENS
#: `--repeat` 每多一遍只加重 agent 臂（对照臂不重复，见 `collect_fixed` 的 docstring）。
UPSTREAM_EXTRA_REPEAT_EST_WALL_SECONDS = 60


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
        holes: list[UnmeasuredTask] = []
        first_error: ModelCallError | None = None
        for _ in range(repeat):
            for task in tasks:
                try:
                    records.append(runner(task, world, settings))
                except ModelCallError as exc:
                    # 分派表（格 31 §8 ③ 要求的前置，2026-12-23 格 34 落地）：只有
                    # `ModelCallError` = 「上游那一跳没跑成」→ 记一枚洞并继续；其余异常是
                    # 量具自己坏了，**不在这里 catch**，照旧逃到 traceback。
                    holes.append(UnmeasuredTask.of(task.key, exc))
                    if first_error is None:
                        first_error = exc
        if not records:
            # 一档全灭 ≠ 一档有洞：那一跑压根没有读数，重抛保住 `main` 那条「退 2 且不印表」的形状。
            # 既有锚：test_an_upstream_failure_exits_two_instead_of_printing_half_a_table
            if first_error is not None:
                raise first_error
            raise RuntimeError(f"{tier} 一档零条账目而一枚异常都没有：量具自己坏了")
        # 分母按**跑成的题数**给，不按 `len(tasks)`：后者会把「没量到」记进「没通过」，
        # 于是洞越深完成率越低，而那两件事按规矩 10 不许互相顶替。
        ran = len({record.key for record in records})
        report = suite_metrics(records, task_count=ran)
        results.append(TierResult(tier, tuple(records), report, tuple(holes)))
    return tuple(results)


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
        holes: list[UnmeasuredTask] = []
        first_error: ModelCallError | None = None
        label = f"fixed/{tier}"
        for task in tasks:
            if tier == UPSTREAM_TIER:
                # 这一抛**刻意在 try 之外**：它说的是「旗标/配置坏了」，不是「上游那一跳没跑成」，
                # 记成一枚洞会把「没递客户端」洗成「那一题运气不好」。
                if clients is None:
                    raise RuntimeError(f"{tier} 档的对照臂没有拿到真客户端")
                chat: ChatClient = clients.chat
            else:
                chat = StubModel(briefer=POLICY_TIERS[tier], task=task)
            try:
                records.append(run_fixed_task(task, world, settings, chat=chat)[0])
            except ModelCallError as exc:
                # 与 agent 臂**同一张分派表**：单侧隔离会把一次中断放大成整列 `unpaired`
                # （两臂题数不等被读成「这些题两臂不可比」而不是「一臂断了」）。
                holes.append(UnmeasuredTask.of(task.key, exc))
                if first_error is None:
                    first_error = exc
        if not records:
            if first_error is not None:
                raise first_error
            raise RuntimeError(f"{label} 一档零条账目而一枚异常都没有：量具自己坏了")
        ran = len({record.key for record in records})
        report = suite_metrics(records, task_count=ran)
        results.append(FixedResult(label, tuple(records), report, tuple(holes)))
    return tuple(results)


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
    # `allow_abbrev=False` 让**外壳的旗标语法等于本 parser 的旗标语法**（2026-12-24 审查抓到）：
    # argparse 默认收无歧义前缀缩写，而 `scripts/probe_agent_real.sh` 按字面量扫 `-h|--help` 与
    # `--json` 两枚合法出口。于是 `--jso` 在探针侧合法（真出 JSON、真退 0）而在外壳侧不被认出，
    # 外壳就按表格判据复核 → `VERDICT` 不在场 → 把一张**真烧了钱的表**念成「量具或环境的问题」。
    # 那是本仓一贯要防的**假警报**（代价是人重跑一遍、多烧一遍配额），
    # 而它由「两处各认一套旗标语法」长出。选「钉死语法」而不是「让 shell 追随缩写」：
    # 后者要把全部前缀枚举进 `case`，且每加一枚长选项就腐烂一次。
    parser = argparse.ArgumentParser(
        description="在替身世界上按三档桩跑 agent 任务集，印四指标基线并自检",
        allow_abbrev=False,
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
        "--repeat",
        type=int,
        default=1,
        help=(
            "同一档跑几遍（验可复现性；替身档两遍必须同数）；"
            f"点名 {UPSTREAM_TIER} 档时还需 {UPSTREAM_REPEAT_FLAG}"
        ),
    )
    parser.add_argument(
        UPSTREAM_REPEAT_FLAG,
        action="store_true",
        help=(
            f"显式授权 {UPSTREAM_TIER} 档的 --repeat>1：这会真打上游、按题**多烧一遍**"
            "（未带它时那一组合退 2 并申报预计成本，一分钱不花）"
        ),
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


def _refuse_an_upstream_repeat_without_authorization(repeat: int) -> str:
    """未授权的 `upstream + --repeat>1`：把这一通**要花的钱**先说出来，再退 2。

    为什么申报而不是拒绝（2026-12-24 裁决，收掉那格一路承接的未裁项）：这一格的下游判据早已在场
    （`agent_run_integrity.repeat_conflicts` 与四问共退 1、逐题点名、不作废这一跑），所以拦着的
    理由不是「数会算错」而是「预算翻倍而无人申报」。既然真正的分歧在成本，正确的形状就是把成本
    交给人看再让人放开，而不是让下一位为了跑这一格去改源码。

    为什么退码仍是 2 而不新开一枚：它归在 `main` docstring 说的「旗标」那一枚成因下
    （旗标组合未授权），与「无效档名」「无效题 key」同一格。**退 2 的成因数在册是四枚**，
    新开第五枚要连 `scripts/probe_agent_real.sh` 那句归因与 `rules/agent-10.md` 一起改。

    为什么这里只报量级不报账单：规矩 18——token 是估算不是计费口径。所以话术里必须自带「估算」二字，
    否则人会拿它去对账号账单并对不上，然后回头怀疑的是探针而不是这句估算。

    位置是承重的：这一判排在 `open_world()` 与凭据判定**之前**，于是不论 key 在不在场，
    未授权那一跑都**一分钱不花**（载体用例里那枚假 `open_world` 断的就是这件事）。
    """
    extra_passes = repeat - 1
    extra_tokens = extra_passes * UPSTREAM_AGENT_PASS_EST_TOKENS
    percent = round(extra_tokens * 100 / UPSTREAM_RUN_EST_TOKENS)
    extra_minutes = (
        extra_passes * UPSTREAM_EXTRA_REPEAT_EST_WALL_SECONDS // 60
        or "不到 1"  # 半分钟量级宁可写成「不到 1 分钟」也不要报 0——0 读起来像不要钱
    )
    lines = [
        f"{UPSTREAM_TIER} 档的 --repeat>1 需要显式授权：加上 {UPSTREAM_REPEAT_FLAG} 才放行。",
        (
            f"  预计成本（**估算**，不是计费口径）：一遍真上游两臂"
            f" ≈ {UPSTREAM_RUN_EST_TOKENS} token（{len(AGENT_TASKS)} 题 x agent ≈ "
            f"{UPSTREAM_AGENT_PASS_EST_TOKENS} + fixed ≈ {UPSTREAM_FIXED_PASS_EST_TOKENS}）"
        ),
        (
            f"  --repeat {repeat} 只加重 agent 臂（对照臂不重复，见 `collect_fixed`）："
            f"再花 ≈ +{extra_tokens} token（基线的 {percent}%）、墙钟约 +{extra_minutes} 分钟"
        ),
        (
            "  为什么拦：方差那一问已有载体（`agent_run_integrity.repeat_conflicts`——"
            "同题两通判定不同则与四问共退 1、逐题点名、不重跑也不作废），"
            "所以拦的不是会算错的数而是没人申报的双倍预算。"
        ),
        "  一分钱不花：本判排在 open_world() 与凭据判定之前，退 2 且不印表。",
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """退出码：**0** 四问都有结论；**1** 至少一问未成立（表不构成基线）；
    **2** 旗标无效、配置无效、上游档拿不到凭据（格 30 起第三枚）、或上游那一跳整体失败
    （格 31 起第四枚）。四枚成因共用一枚码，靠 stderr 那几句话分辨，不靠退码。

    「旗标无效」那一枚从今天起含**旗标组合未授权**（`upstream` 档配 `--repeat>1` 而未带
    `--allow-upstream-repeat`）：它不新开第五枚成因，因为它说的是「这一通被要的就是不该跑」，
    与敲错档名同属一类；分辨仍靠 stderr 那几句话
    （`_refuse_an_upstream_repeat_without_authorization`）。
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
    if UPSTREAM_TIER in tiers and args.repeat > 1 and not args.allow_upstream_repeat:
        # 2026-12-24 裁决（原在册未裁项）：从「硬拦」改成「未授权就申报成本并退 2」。
        # 拦的从来不是「会算错的数」——方差那一格早有载体（`agent_run_integrity.repeat_conflicts`，
        # 与四问共退 1、逐题点名、不作废这一跑）；拦的是「没人申报就花掉的双倍预算」。
        # 故放开的方式是**加一枚显式旗标**而不是拆这道门：门仍退 2，且仍排在建世界之前。
        sys.stderr.write(_refuse_an_upstream_repeat_without_authorization(args.repeat))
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
    # 第三族（2026-12-23 格 34）：这一跑本身成不成立。它与四问**共退 1 而各自点名**——
    # 并成一族会让「没量到」与「量到但不达标」共用一条红话，而修法一个在网络一个在任务集。
    problems.extend(integrity_problems(results, fixed))
    anchor = tree_anchor()
    narrow = keys is not None

    if args.json:
        payload: dict[str, object] = {
            "tree": anchor,
            "narrow": narrow,
            # 与 stdout 那行「档位」同义：`--json` 的读者也要能看出这张表有没有打过真上游
            "upstream_measured": UPSTREAM_TIER in tiers,
            "env_injected_keys": list(injected),
            "tiers": {result.tier: result_row(result) for result in results},
            "problems": problems,
        }
        if fixed:
            payload["fixed"] = {result.label: result_row(result) for result in fixed}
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
        sys.stdout.write(render_rows(result) + "\n")
        sys.stdout.write(render_miss_causes(result) + "\n")
        sys.stdout.write(render_holes(result) + "\n\n" if result.unmeasured else "\n")
    for fixed_result in fixed:
        sys.stdout.write(f"[{fixed_result.label}] 判定分布 {fixed_result.verdict_counts()}\n")
        sys.stdout.write(render_metrics(fixed_result.report) + "\n")
        sys.stdout.write(render_rows(fixed_result) + "\n")
        sys.stdout.write(render_miss_causes(fixed_result) + "\n")
        sys.stdout.write(render_holes(fixed_result) + "\n\n" if fixed_result.unmeasured else "\n")
    if fixed:
        sys.stdout.write(render_compare(results, fixed) + "\n\n")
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
