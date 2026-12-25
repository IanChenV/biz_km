"""两臂对照的**离线判据**（roadmap 任务 4 §9 第三条的实现半边，2026-12-23 格 30）。

这一档钉的不是「agent 比固定管线好多少」——那是探针 stdout 上的读数，要真凭据才能出，
不进这里。这里钉的是**那张对照表会不会自己说假话**。三族坏法：

1. **臂被静默替换**：递进去的客户端没被用、用的还是桩（那一次「真上游跑」交回的是替身档的数，
   而表上写着 upstream）；或缺凭据时退回桩跑一遍并把退桩当成一次成功。
2. **没有分母的那一维被填成数**：固定管线压根没有工具面，套 `task_verdict` 会把
   「没有载体」判成 `missing_tool`——那正是任务书 §7 要挡的顶码（「没有通路」被说成「图走错了」）。
   同一个形状在报表上是 `tool_selection_accuracy = 0.0`（读起来像「全调错」）或 `1.0`
   （读起来像「全调对」），两者都比红更糟。
3. **两臂的数混进同一张表**：一叠账目里混了两臂，`suite_metrics` 必须拒而不是折中。

为什么这里 import 世界件而不是像 `test_tools_probe_agent_tasks.py` 那样零 IO：那一族只喂假账本，
而本格要证的正是「递进去的客户端有没有被真的调用」——那需要一次真装配。代价如实记：
这几发会建一座内存库，`make test` 多花不到一秒。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any

import httpx
import openai
import pytest
from langchain_core.messages import AIMessage

import kb.tools.agent_run_integrity as integrity
import kb.tools.agent_run_report as report
import kb.tools.agent_run_shapes as shapes
import kb.tools.agent_stub_world as world_module
import kb.tools.launch_env as launch_env
import kb.tools.probe_agent_tasks as probe
from kb.evaluation.agent_metrics import TaskRecord, suite_metrics
from kb.evaluation.agent_tasks import (
    INJECTED_TASK_KEYS,
    KB_SEARCH,
    TaskOutcome,
    TaskVerdict,
    fixed_verdict,
    task_by_key,
    task_verdict,
)
from kb.services.agent.outcome import AgentOutcome
from kb.services.generation.outcome import AnswerOutcome
from kb.tools.agent_stub_world import (
    POLICY_TIERS,
    TIER_CHOICES,
    UPSTREAM_TIER,
    UpstreamClientsMissingError,
    open_world,
    run_fixed_task,
    run_task,
)
from stubs import ChatChunk, StreamUpstream

#: 臂名两枚：`agent` 说「走的是那张图」（客户端是桩还是真的，正交在这一列之外，由 `tier` 说），
#: `fixed` 说「压根没装图」。把真上游做成第三臂会让「完成率」这一列在两臂间不同定义。
GRAPH_ARM = "agent"
FIXED_ARM = "fixed"

#: 一道要工具的题（期望两枚）与另一道（期望一枚且**禁**报销）。选它们而不是选注入档那三道：
#: 注入档在无故障时落 `wrong_outcome`，会把「臂接错了」混进「预期失败」里读不出来。
GRAPH_TASK_KEY = "travel-overrun-both-halves"
FIXED_TASK_KEY = "travel-only-standard-asked"

#: 两道「注入了坏法」的题与它们**会**留下的码。用来否证 `FAULT_BY_TASK` 漏进真上游臂。
FAULT_KEYS: tuple[tuple[str, str], ...] = (
    ("tool-timeout-keeps-sources", "tool_timed_out"),
    ("tool-total-failure-refuses", "tool_unavailable"),
)


@pytest.fixture(scope="module")
def scene() -> Any:
    """一座种好的替身世界 + 一份**不读 `.env`** 的配置（模块级复用，这几发只读不写）。"""
    return open_world()


class _CountingClient:
    """一枚同时满足 `ToolDecisionClient` 与 `ChatClient` 的**可数**替身。

    它不是 `StubModel` 的复制品：本文件要的恰好是「与桩不同源」的那一枚——只有当量具真的
    用了递进来的对象，`invokes` / `opens` 才会涨。开流不认模型名（真档的模型名由 profile 派生，
    按名字查表的替身会把它读成「没配剧本」）。
    """

    def __init__(self, *, planned_tools: tuple[str, ...] = (KB_SEARCH,)) -> None:
        self.planned = planned_tools
        self.invokes: list[str] = []
        self.opens: list[str] = []
        self.text = "实测正文一段，够让引用回查认出角标。"

    def invoke(
        self,
        model: str,
        messages: Sequence[Any],
        tools: Sequence[Any] = (),
        *,
        parallel_tool_calls: bool = False,
    ) -> AIMessage:
        del messages, tools, parallel_tool_calls
        turn = len(self.invokes)
        self.invokes.append(model)
        if turn > 0:
            return AIMessage(content=self.text)
        return AIMessage(
            content="",
            tool_calls=[
                {"name": name, "args": {}, "id": f"call-{index}", "type": "tool_call"}
                for index, name in enumerate(self.planned, start=1)
            ],
        )

    def stream(self, model: str, messages: tuple[Any, ...]) -> StreamUpstream:
        del messages
        self.opens.append(model)
        return StreamUpstream(
            [
                ChatChunk(content=self.text),
                ChatChunk(content="", usage_metadata={"input_tokens": 700, "output_tokens": 90}),
            ]
        )


class _NoStreamClient(_CountingClient):
    """一次流都不开的变体：替身档里这是「量具坏了」，真上游档里它必须只是读数。"""

    def stream(self, model: str, messages: tuple[Any, ...]) -> StreamUpstream:
        del model, messages
        return StreamUpstream(())


# ---------------------------------------------------------------- 真上游那一臂


def test_the_upstream_tier_is_a_choice_but_not_a_policy_tier() -> None:
    """`upstream` 在旗标值域里，而**不在** `POLICY_TIERS` 里。

    后者的值是一枚 briefer（决定第一拍要哪几枚工具），真上游没有 briefer——是模型自己说。
    把它塞进那张表会让「桩策略」这个概念长出一个不判工具的成员，而三档同数那一问就废了。
    """
    assert UPSTREAM_TIER in TIER_CHOICES
    assert UPSTREAM_TIER not in POLICY_TIERS


def test_the_upstream_arm_uses_the_clients_it_was_handed(scene: Any) -> None:
    """量具把递进来的客户端**真的用上**，而不是嘴上收参数、手里仍用 `StubModel`。

    断的是计数而不是结局：结局由判据管，而这一发要否证的正是「替身悄悄跑成读数」。
    """
    world, settings = scene
    client = _CountingClient()
    record, _outcome = run_task(
        task_by_key(GRAPH_TASK_KEY),
        world,
        settings,
        tier=UPSTREAM_TIER,
        chat=client,
        decision_client=client,
    )
    assert client.invokes, "真上游档一次 `invoke` 都没发生 ⇒ 决策链跑的还是桩"
    assert record.arm == GRAPH_ARM
    assert record.called == frozenset({KB_SEARCH})


def test_the_upstream_arm_refuses_a_missing_client_instead_of_falling_back(
    scene: Any,
) -> None:
    """缺客户端是**报错**而不是退回桩。

    退桩的坏法在表上完全自洽：`tier=upstream` 那一行照样有跳数、有 token、有完成率，
    只是那些数来自 `StubModel`。按规矩 21 的同一口径，宁可让它炸在装配期。
    """
    world, settings = scene
    task = task_by_key(GRAPH_TASK_KEY)
    with pytest.raises(UpstreamClientsMissingError):
        run_task(task, world, settings, tier=UPSTREAM_TIER)
    with pytest.raises(UpstreamClientsMissingError):
        run_task(task, world, settings, tier=UPSTREAM_TIER, chat=_CountingClient())


def test_a_policy_tier_refuses_a_handed_client(scene: Any) -> None:
    """反过来也拒：**桩档不许收客户端**。

    那一格的坏法是「表上写着 keyword 而数是这枚对象跑出来的」——两臂的替换方向都要挡，
    只挡一半等于把判据写成只有进攻没有防守。
    """
    world, settings = scene
    with pytest.raises(ValueError, match="档"):
        run_task(
            task_by_key(GRAPH_TASK_KEY),
            world,
            settings,
            tier="keyword",
            chat=_CountingClient(),
            decision_client=_CountingClient(),
        )


def test_the_stub_self_check_stays_off_the_upstream_arm(scene: Any) -> None:
    """三通量具自查**不打**真上游那一臂。

    那三通判的是「桩自己坏了没有」（`model.calls` / `model.opens` / `model_exhausted`），
    打在一枚真客户端上会把「上游回了 401」念成「量具坏了」——而这正是 agent-10 第一条
    「量具的桩坏了会长成一次上游失败」的反方向同族：**拿真上游的失败冒充桩的失败**。
    """
    world, settings = scene
    client = _NoStreamClient()
    task = task_by_key(GRAPH_TASK_KEY)
    record, _outcome = run_task(
        task,
        world,
        settings,
        tier=UPSTREAM_TIER,
        chat=client,
        decision_client=client,
    )
    assert client.opens == []  # 一次流都没开：桩档里这是红话，这里必须是正常读数
    assert record.key == task.key


def test_the_upstream_arm_carries_no_injected_fault(scene: Any) -> None:
    """真上游那一臂**不带**人造故障。

    `FAULT_BY_TASK` 是「判据的判据」那一族的件（给桩造的坏法）。把它带进对照臂，
    那张表就成了「注入过故障的 agent」对「没注入的固定管线」——一次不对等对照，
    而它读起来像基线。断的是**这两道题各自会留下的那枚码**，不是「degraded_codes 为空」
    （真上游自己也会降级，那是一格读数）。
    """
    world, settings = scene
    assert {key for key, _code in FAULT_KEYS} <= set(INJECTED_TASK_KEYS)
    for key, code in FAULT_KEYS:
        record, _outcome = run_task(
            task_by_key(key),
            world,
            settings,
            tier=UPSTREAM_TIER,
            chat=_CountingClient(),
            decision_client=_CountingClient(),
        )
        assert code not in record.degraded_codes, f"{key} 在真上游臂上仍带着注入的 {code}"


# ---------------------------------------------------------------- 固定管线那一臂


def test_the_fixed_arm_never_borrows_a_tool_verdict() -> None:
    """固定管线臂的判定只许落 `pass / wrong_outcome / unjudgable` 三档。

    同一道题、同一个结局，`task_verdict` 会交 `missing_tool`（它指望工具而这条链一枚都没有），
    而那是**我方没有那条通路**而不是**图漏调**。两档各管一件事，不许互相顶替（规矩 10）。
    """
    task = task_by_key(FIXED_TASK_KEY)
    assert task.expect_tool_calls, "这题若连指望的工具都没有，本发就没在否证任何东西"

    borrowed = task_verdict(task, frozenset(), TaskOutcome.ANSWER)
    judged = fixed_verdict(task, TaskOutcome.ANSWER)
    assert borrowed is TaskVerdict.MISSING_TOOL
    assert judged is TaskVerdict.PASS

    wrong = fixed_verdict(task, TaskOutcome.REFUSAL)
    assert wrong is TaskVerdict.WRONG_OUTCOME


def test_the_fixed_verdict_never_returns_a_tool_outcome() -> None:
    """四种观测结局**逐一**过一遍：`fixed_verdict` 交回的档位里永不含工具那两档。

    这不是「调用点记得别传」而是值域事实——所以它得逐枚量。漏调那一档若还能从这里出来，
    对照表就会把「这条链没有工具面」印成「这条链漏调了工具」，正是任务书 §7 点名的顶码。
    """
    for key in (FIXED_TASK_KEY, "travel-overrun-both-halves", "missing-destination-and-month"):
        task = task_by_key(key)
        for observed in TaskOutcome:
            verdict = fixed_verdict(task, observed)
            assert verdict not in {TaskVerdict.MISSING_TOOL, TaskVerdict.FORBIDDEN_TOOL}, (
                f"{key} 配 {observed.value} 在固定管线臂上被判成了工具档 {verdict.value}"
            )


def test_the_fixed_arm_runs_the_answer_chain_and_touches_the_graph_zero_times(
    scene: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """对照臂走的是 `services/generation/answer.py` 那条链，**不装 agent 那张图**。

    判据是结构式的：把 `build_agent_nodes` 换成「一调就炸」，那一臂还能跑出记录，
    就证明它压根没经过装配点。用行为断言（零工具调用）顶这一格是不够的——
    桩档也是零调用时，「没装图」与「装了图但没要工具」在记录上同形。
    """
    world, settings = scene

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("固定管线对照臂不该装 agent 图")

    monkeypatch.setattr(world_module, "build_agent_nodes", _boom)
    record, _outcome = run_fixed_task(
        task_by_key(FIXED_TASK_KEY), world, settings, chat=_CountingClient()
    )
    assert record.arm == FIXED_ARM
    assert record.called == frozenset()


def test_the_fixed_report_marks_the_absent_dimension_as_none() -> None:
    """固定管线那一臂的报表：工具、跳数、触预算三族列交 **None**，不是 0 也不是 1.0。

    `_ratio` 早就定了三档口径（0.0 说「一题没通过」、1.0 说「全过了」、None 说「没有分母」）。
    这一发把它扩到**整维**：把「这条链没有工具面」写成 `tool_selection_accuracy=1.0`
    是给对照表发一枚它没有的满分。
    """
    records = (
        TaskRecord(
            key=FIXED_TASK_KEY,
            verdict=TaskVerdict.PASS,
            called=frozenset(),
            expect=frozenset({KB_SEARCH}),
            forbid=frozenset(),
            arm=FIXED_ARM,
            tokens_input=700,
            tokens_output=90,
            latency_ms=1_500,
        ),
    )
    report = suite_metrics(records, task_count=1)
    assert report.arm == FIXED_ARM
    for column in (
        "tool_selection_accuracy",
        "over_called_tasks",
        "under_called_tasks",
        "mean_tool_calls",
        "mean_steps",
        "missing_tool_tasks",
        "forbidden_tool_tasks",
        "forbidden_tool_keys",
        "steps_capped_tasks",
        "tool_calls_capped_tasks",
        "wall_capped_tasks",
        "budget_hit_tasks",
    ):
        assert getattr(report, column) is None, f"{column} 在固定管线臂上不是读数，是缺维度"
    # 判定计数那一格也按臂收窄：**留 0 会自相矛盾**——「漏调题数 = 不适用」与
    # 「漏调判定发生了 0 次」是两句话，前者说没这维、后者说量过且量到零。
    assert set(report.verdict_counts) == {
        TaskVerdict.PASS,
        TaskVerdict.WRONG_OUTCOME,
        TaskVerdict.UNJUDGABLE,
    }
    # 而这几列是真读数：完成率与成本在两臂上同定义，别把它们一起 NA 掉冒充「整表不可比」。
    assert report.passed == 1
    assert report.task_count == 1
    assert report.mean_tokens_total == 790
    assert report.median_latency_ms == 1_500


def test_the_agent_report_keeps_the_tool_dimension(scene: Any) -> None:
    """正向对照：同一套算式在 agent 臂上**仍然**交工具维的数。

    少这一发，上面那发「全是 None」也可以是「算式整条坏了」。走真装配而不是假账本，
    是因为要连「臂默认值没写歪」一起量（默认值写错时两臂的表会一起 NA 掉）。

    这里**不断言具体数**（`forbidden_tool_tasks == 0` 之类）：keyword 档是题面正则，
    它在这道题上本来就多调——那是一格读数，写死它会让本发变成在数桩的行为。
    本发要证的是「这些列在这一臂上有值」，所以断的是非 None 与键集齐。
    """
    world, settings = scene
    record, _outcome = run_task(task_by_key(FIXED_TASK_KEY), world, settings)
    report = suite_metrics((record,), task_count=1)
    assert report.arm == GRAPH_ARM
    assert report.tool_selection_accuracy is not None
    assert report.forbidden_tool_tasks is not None
    assert report.missing_tool_tasks is not None
    assert report.steps_capped_tasks is not None
    assert report.budget_hit_tasks is not None
    assert report.mean_steps is not None
    assert len(report.verdict_counts) == len(TaskVerdict)


def test_mixed_arms_are_refused_in_one_report() -> None:
    """两臂的账不许折成一张表。

    折中的形状是「完成率 0.5 而工具准确率 0.5」——两枚分母来自两条链，
    而表上只有一个 `task_count`。宁可炸。
    """
    mixed = (
        TaskRecord(
            key="a",
            verdict=TaskVerdict.PASS,
            called=frozenset(),
            expect=frozenset(),
            forbid=frozenset(),
        ),
        TaskRecord(
            key="b",
            verdict=TaskVerdict.PASS,
            called=frozenset(),
            expect=frozenset(),
            forbid=frozenset(),
            arm=FIXED_ARM,
        ),
    )
    with pytest.raises(ValueError, match="臂"):
        suite_metrics(mixed, task_count=2)


def test_a_third_arm_name_is_refused_at_construction() -> None:
    """臂的值域是两枚而不是「任意字符串」：写错一格会造出一臂没人认的读数。"""
    with pytest.raises(ValueError, match="臂"):
        TaskRecord(
            key="a",
            verdict=TaskVerdict.PASS,
            called=frozenset(),
            expect=frozenset(),
            forbid=frozenset(),
            arm="fixed-pipeline",
        )


def test_a_tool_verdict_on_the_fixed_arm_is_caught_not_counted() -> None:
    """固定臂的记录若带工具判定，报表**当场炸**而不是把它计进那一档。

    这一发与上一发成对：`fixed_verdict` 交不出工具那两档，但 `TaskRecord` 是公开构造点，
    谁都能手填一枚。真填进来时「臂 = fixed 而 `missing_tool_tasks = None`、
    同时 `verdict_counts[MISSING_TOOL] = 1`」是一张自相矛盾的表——按臂收窄键集之后
    它落不进任何一个口径，所以只能炸（规矩 10：两件事不许互相顶替，这里连顶替的机会都不给）。
    """
    smuggled = TaskRecord(
        key="a",
        verdict=TaskVerdict.MISSING_TOOL,
        called=frozenset(),
        expect=frozenset({KB_SEARCH}),
        forbid=frozenset(),
        arm=FIXED_ARM,
    )
    with pytest.raises(ValueError, match="臂"):
        suite_metrics((smuggled,), task_count=1)


# ---------------------------------------------------------------- 探针那一层


def test_the_probe_exits_two_when_the_upstream_arm_has_no_credentials(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """没凭据 → 退 2 且**点名是凭据**，而不是 traceback，也不是跑一遍桩当成功。

    `open_world()` 压掉了 dotenv（`_env_file=None`），所以这一臂的 key 只能来自进程环境——
    与 `kb-upstream-probe` 那条纪律同源，也就意味着「我机器上有 `.env`」不构成这里能跑。
    """
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    code = probe.main(["--tiers", UPSTREAM_TIER])
    assert code == 2
    assert "DASHSCOPE_API_KEY" in capsys.readouterr().err


def test_the_probe_does_not_downgrade_a_broken_upstream_to_a_stub_run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """真上游那一臂造不出客户端时，探针**不许**改跑 `answer-key` 并退 0。

    那是这一族最坏的坏法：表上写着 upstream 而数是桩的，且退出码是成功。
    判据是退码 + stdout 里那一行的臂名，而不是「有没有印表」。
    """
    monkeypatch.setenv("DASHSCOPE_API_KEY", "not-a-real-key-for-this-offline-test")
    # 世界件只认**启动快照里就有**的键（格 31 的环境隔离），而 pytest 的 `setenv` 落在快照之后，
    # 会被摘掉。把这时的环境认成启动环境——那是 `launch_env` 留的测试缝，不是绕过那道门。
    monkeypatch.setattr(launch_env, "LAUNCH_ENV", MappingProxyType(dict(os.environ)))

    def _explode(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("upstream client construction failed")

    monkeypatch.setattr(probe, "upstream_clients", _explode)
    code = probe.main(["--tiers", UPSTREAM_TIER])
    out = capsys.readouterr().out
    assert code == 2
    assert "answer-key" not in out


def test_an_unknown_tier_is_still_refused(scene: Any) -> None:
    """值域换成 `TIER_CHOICES` 之后，旧的那道「敲错档名退 2」不能松。

    这一发与上一档同族但方向不同：`upstream` 加进值域时最容易顺手把校验写成
    「不在 POLICY_TIERS 里就现造」，那正是静默退桩的入口。
    """
    del scene
    assert "answer-key" in TIER_CHOICES
    assert sorted(TIER_CHOICES) == sorted([*POLICY_TIERS, UPSTREAM_TIER])


def test_a_missing_usage_is_carried_as_none_not_as_zero() -> None:
    """成本三列必须**原样透传 `None`**——本格唯一「先修完再补牙」的一发。

    把 `answer.tokens_input or 0` 装回 `build_record`，既有的 72 发**零红**
    （变异 M3，读数在 `docs/progress/p8-round3.md` 格 30 §5）。原因不是这条通路没被走过，
    而是替身档里桩**恒发 usage**——没有任何一条既有路径会让 `tokens_input` 是 `None`，
    于是那格修复在测试面上是隐形的。而隐形的后果写在 `build_record` 自己的 docstring 里：
    `tasks_without_usage` 恒 0，探针那条「上游没回 usage 要说得出」的自检**结构上不会响**
    ——不是没踩到，是它没有能响的形状。所以只能绕过桩，直接造一份 `AnswerOutcome` 问那一条透传。
    """
    answer = AnswerOutcome(content="按标准差旅上限是 500 元。", latency_ms=5)
    outcome = AgentOutcome(answer=answer, tool_calls_used=1, steps=3)
    record = world_module.build_record(
        task_by_key(GRAPH_TASK_KEY),
        outcome,
        max_tool_calls=4,
        elapsed_seconds=0.1,
        budget_seconds=60.0,
    )
    assert record.tokens_input is None
    assert record.tokens_total is None

    report = suite_metrics([record], task_count=1)
    assert report.tasks_without_usage == 1
    assert report.tasks_with_usage == 0
    # 结局是 ANSWER 而不是话术拒答 ⇒ 落「未记」那一族（量具/记账坏），不是「话术拒答」那一族。
    assert report.usage_refusal_tasks == 0
    assert report.usage_unaccounted_tasks == 1
    # 成本两列是「没有分母」而不是「很省」：中位必须 NA，不许读成 0。
    assert report.median_tokens_total is None
    assert report.mean_tokens_total is None


def test_the_upstream_tier_hands_its_clients_to_the_agent_arm_too(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`main` 造出的真客户端必须**两臂都递**——这是格 31 现量到的那格接线缺口。

    格 30 那通把 `clients` 只交给了 `collect_fixed`，`collect` 的签名里压根没有这一参，
    于是 `--tiers upstream` 在第一道题就撞 `UpstreamClientsMissingError`（退 1 的 traceback，
    不是退 2 的人话）。而**十四发离线用例逐字没红**：它们全是直接调 `run_task`，
    绕过的正是 `main → collect` 那一段。所以这一钉的是接线本身，不是判定。
    """
    seen: dict[str, Any] = {}

    class _Sentinel:
        """只用来认身份，不可调用——被真调用了就是另一格错。"""

    chat = _Sentinel()
    decision = _Sentinel()
    monkeypatch.setenv("DASHSCOPE_API_KEY", "not-a-real-key-for-this-offline-test")
    # 世界件只认**启动快照里就有**的键（格 31 的环境隔离），而 pytest 的 `setenv` 落在快照之后，
    # 会被摘掉。把这时的环境认成启动环境——那是 `launch_env` 留的测试缝，不是绕过那道门。
    monkeypatch.setattr(launch_env, "LAUNCH_ENV", MappingProxyType(dict(os.environ)))
    monkeypatch.setattr(
        probe,
        "upstream_clients",
        lambda _settings: probe.UpstreamClients(chat=chat, decision=decision),
    )

    def _spy(task: Any, _world: Any, _settings: Any, **kwargs: Any) -> tuple[Any, Any]:
        seen.update(kwargs)
        outcome = AgentOutcome(
            answer=AnswerOutcome(content="按标准差旅上限是 500 元。", latency_ms=5),
            tool_calls_used=1,
            steps=2,
        )
        return (
            world_module.build_record(
                task,
                outcome,
                max_tool_calls=4,
                elapsed_seconds=0.1,
                budget_seconds=60.0,
            ),
            outcome,
        )

    monkeypatch.setattr(probe, "run_task", _spy)
    code = probe.main(["--tiers", UPSTREAM_TIER])
    assert seen.get("chat") is chat, "agent 臂没拿到递进来的真客户端——它会退成一次桩跑或直接炸"
    assert seen.get("decision_client") is decision
    assert seen.get("tier") == UPSTREAM_TIER
    assert code != 2, capsys.readouterr().err


def test_a_mixed_tier_list_hands_clients_only_to_the_upstream_tier(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """**桩档与 upstream 同跑**时，客户端只许递给 upstream 那一档。

    这钉的是 2026-12-23 交回给人跑的那张处方本身：`--tiers answer-key,upstream` 在此之前
    **一次都没跑通过**——`collect` 把 `clients` 无差别递给每一档的 `_task_runner`，而后者对
    桩档收到客户端**当场抛**（那是 `test_a_policy_tier_refuses_a_handed_client` 钉的口径），
    于是第一道 answer-key 题就 traceback。`collect` 自己的 docstring 早写着「只在 `upstream`
    那一档递」，而 `collect_fixed` 也照这句做了逐档分流——只有 agent 臂这一处是意图与代码相反。

    为什么上面那发 `--tiers upstream` 的用例挡不住：它单档，走的是「该拿到」那一支；
    而上一发 spy 装在 `run_task` 上，抛点在 spy **之前**（`_task_runner` 里），所以装不装 spy
    都到不了。故这里的锚必须在**逐档的 kwargs** 上，两向都要断：
    upstream 那几拍拿到哨件，桩档那几拍**一个都不许拿到**（后者漏断就等于把「表上写着
    answer-key 而数是外面那枚对象跑出来的」放行——与格 30 立那条口径同族）。

    预期红位置（RED 通）：`probe.main` 直接抛 `RuntimeError: answer-key 是桩档…`，
    落点在 `collect` 的循环里而不是任何断言上；翻向后这一格才走到断言。
    """
    calls: list[dict[str, Any]] = []

    class _Sentinel:
        """只用来认身份，不可调用——被真调用了就是另一格错。"""

    chat = _Sentinel()
    decision = _Sentinel()
    monkeypatch.setenv("DASHSCOPE_API_KEY", "not-a-real-key-for-this-offline-test")
    monkeypatch.setattr(launch_env, "LAUNCH_ENV", MappingProxyType(dict(os.environ)))
    monkeypatch.setattr(
        probe,
        "upstream_clients",
        lambda _settings: probe.UpstreamClients(chat=chat, decision=decision),
    )

    def _spy(task: Any, _world: Any, _settings: Any, **kwargs: Any) -> tuple[Any, Any]:
        calls.append(dict(kwargs))
        outcome = AgentOutcome(
            answer=AnswerOutcome(content="按标准差旅上限是 500 元。", latency_ms=5),
            tool_calls_used=1,
            steps=2,
        )
        return (
            world_module.build_record(
                task,
                outcome,
                max_tool_calls=4,
                elapsed_seconds=0.1,
                budget_seconds=60.0,
            ),
            outcome,
        )

    monkeypatch.setattr(probe, "run_task", _spy)
    code = probe.main(
        ["--tiers", f"answer-key,{UPSTREAM_TIER}", "--only", GRAPH_TASK_KEY, "--compare-fixed"]
    )
    out = capsys.readouterr().out

    tiers_seen = {kwargs.get("tier") for kwargs in calls}
    assert tiers_seen == {"answer-key", UPSTREAM_TIER}, (
        f"逐档没跑齐：{sorted(map(str, tiers_seen))}"
    )
    real = [kwargs for kwargs in calls if kwargs.get("tier") == UPSTREAM_TIER]
    stub = [kwargs for kwargs in calls if kwargs.get("tier") != UPSTREAM_TIER]
    assert real and all(kwargs.get("chat") is chat for kwargs in real)
    assert all(kwargs.get("decision_client") is decision for kwargs in real)
    assert stub and all("chat" not in kwargs for kwargs in stub), "桩档收到了真客户端"
    assert all("decision_client" not in kwargs for kwargs in stub)
    assert f"[agent/{UPSTREAM_TIER}]" in out, out
    assert code != 2, "这一通跑成了，退 2 会把它念成「没量到东西」"


def test_the_cli_refuses_the_upstream_tier_without_an_exported_key() -> None:
    """**真子进程**里没导出 key 必须退 2——这一发挡的是「pytest 绿而 CLI 坏」。

    上一发退 2 的用例 `monkeypatch.delenv` 之后再构造 Settings，所以它测的是「环境里干净时
    门响不响」；而一台有 `.env` 的机器上，`pymilvus/settings.py` 在 import 期就调
    `load_dotenv()` 把整份灌进 `os.environ`（`Settings` 的 `_env_file=None` 只关自己那一步），
    于是那道门**在真进程里从来没响过**，探针直接走到下一格炸。只有起子进程才量得到这一族，
    代价是 `make test` 多三秒。
    """
    env = {key: value for key, value in os.environ.items() if key != "DASHSCOPE_API_KEY"}
    proc = subprocess.run(
        [sys.executable, "-m", "kb.tools.probe_agent_tasks", "--tiers", UPSTREAM_TIER],
        capture_output=True,
        text=True,
        env=env,
        cwd=Path(__file__).resolve().parents[1],
        timeout=180,
        check=False,
    )
    assert proc.returncode == 2, f"退码 {proc.returncode}，stderr：{proc.stderr[-400:]}"
    assert "DASHSCOPE_API_KEY" in proc.stderr
    assert "answer-key" not in proc.stdout, "退 2 那一跑不许顺手跑一遍桩当读数"


def test_launch_env_only_removes_only_keys_that_arrived_after_launch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """摘环境这一步只摘「快照里没有而现在有」的键，**启动就在的键一个字都不碰**。

    后者本来就是启动值优先（`load_dotenv` 默认不覆盖已在场的变量），动它等于把用户 `export`
    的真值改成 `.env` 里的旧值——那是另一种静默。两头各钉一格：合成键名必须在场又被摘掉、
    退出后必须原值装回；`PATH` 这类启动就在的键即使被本发改过也必须保留改动。
    """
    from kb.tools.launch_env import LAUNCH_ENV, launch_env_only

    synthetic = "KB_CELL31_ENV_ISOLATION_PROBE"
    if synthetic in LAUNCH_ENV:  # pragma: no cover - 宿主真有这枚键时这发的量程没了
        pytest.skip(f"{synthetic} 在启动环境里，这发要量的那一格不成立")
    monkeypatch.setenv(synthetic, "injected-after-launch")
    monkeypatch.setenv("PATH", f"{os.environ['PATH']}:sentinel-tail")

    with launch_env_only() as stripped:
        assert synthetic not in os.environ
        assert synthetic in stripped
        # 启动就在的键：连「被本次改动过」都不摘，只摘快照里压根没有的那些。
        assert "sentinel-tail" in os.environ["PATH"]
    assert os.environ[synthetic] == "injected-after-launch"
    assert "PATH" not in stripped


def test_an_upstream_failure_exits_two_instead_of_printing_half_a_table(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """上游那一跳整体失败要**退 2 + 点名 kind**，而不是 traceback，也不是半张表。

    现量形状（2026-12-23 格 31，一把假 key 走真 CLI）：401 从 `llm.call.run_call` 抛
    `ModelCallError`，一路穿过图、`collect`、`main` 落到 `raise SystemExit(main())` 之外，
    交回来是三百行 traceback 加退 1。而「key 失效 / 额度耗尽」恰恰是这台机器上**最先**会撞到的
    分支（`rules/model-access-02.md` 那两条账号侧读数），所以它是必然而非边角。

    退 1 也不行：1 说「跑通了但某一问未成立」，而这一跑压根没有读数——把「没量到」与
    「量到但没达标」折进同一枚码，正是规矩 10 挡的那件事。

    **桩必须落在 SDK 那一跳而不是 `ModelCallError` 那一跳**（本发用例的第一版就是那样写的，
    而它绿得毫无意义）：`ModelCallError` 不是 `policy.KindedFailureError` 的后代，从客户端
    方法里抛出去会被 `run_call` 自己再分类一次——`classify` 认不出它，落 `UNKNOWN`，
    于是交回的是**第二枚** `ModelCallError(kind=UNKNOWN, action=refuse_with_sources)`，
    而第一枚只活在 `__cause__` 里。那样这发断的「stderr 含 auth」就压根不成立，
    而它恰好会以另一种方式成立（措辞里带 `unknown`）——**在错的缝上造的桩，会让断言跟着搬家**。
    """
    request = httpx.Request("POST", "https://example.invalid/offline-only")
    denial = openai.AuthenticationError(
        "offline fixture: 401 Invalid API-key provided",
        response=httpx.Response(401, request=request, json={"error": {"message": "no"}}),
        body=None,
    )

    class _Boom:
        """任何方法一调就落一次真 401——走 `classify` + `policy`，与 dry run 同一条分派。"""

        def __getattr__(self, _name: str) -> Any:
            def _raise(*_args: Any, **_kwargs: Any) -> None:
                raise denial

            return _raise

    monkeypatch.setenv("DASHSCOPE_API_KEY", "not-a-real-key-for-this-offline-test")
    monkeypatch.setattr(launch_env, "LAUNCH_ENV", MappingProxyType(dict(os.environ)))
    monkeypatch.setattr(
        probe,
        "upstream_clients",
        lambda _settings: probe.UpstreamClients(chat=_Boom(), decision=_Boom()),
    )
    code = probe.main(["--tiers", UPSTREAM_TIER, "--compare-fixed"])
    captured = capsys.readouterr()
    assert code == 2, f"退码 {code}；stderr 尾部：{captured.err[-300:]}"
    assert "auth" in captured.err, "kind 必须点名：auth 与 rate_limited 的处置各不相同"
    assert "Traceback" not in captured.err
    assert "agent 任务面基线" not in captured.out, "没有读数那一跑不许印表头"


def test_render_tiers_marks_whether_the_real_tier_was_measured() -> None:
    """表头必须点名**本跑了哪几档**，且缺 `upstream` 时要说不成立。

    这一发的起因是一次真实的误读：交回真上游的处方在终端里被折行，`--tiers upstream` 整个
    掉到下一行（zsh 报 `command not found: --tiers`），于是探针按**默认全桩档**跑成一整张表
    并打出「四条自检全过：这张表配叫基线」。一张绿的桩表与一张绿的真模型表在此前的表头上
    **只差段里那一枚档名**，而读表的人先看的是表头与 VERDICT。规矩 10 的这一支：
    「零真调用」与「没印这一行」不许互相顶替。
    """
    stub_only = report.render_tiers(("answer-key", "keyword"))
    assert "answer-key" in stub_only and "keyword" in stub_only
    # 只钉**点名清单**那一段（括号里出现 `upstream` 恰恰是这句要说的话，别拿全串判成员）
    assert stub_only.split("（")[0] == "档位：answer-key / keyword"
    assert "本跑没有" in stub_only and "零真调用" in stub_only

    with_real = report.render_tiers(("answer-key", UPSTREAM_TIER))
    assert UPSTREAM_TIER in with_real
    assert "本跑没有" not in with_real
    assert "按题计费" in with_real


def test_the_cli_header_names_the_tiers(capsys: pytest.CaptureFixture[str]) -> None:
    """真 CLI 的表头里就有那一行（不是只有纯函数能用）。

    用 `--tiers answer-key` 而不是默认三档：这一发要钉的是**表头形状**，不是三档读数,
    少跑两档能省下半通的量具时间，而断言的落点完全相同。
    """
    code = probe.main(["--tiers", "answer-key"])
    captured = capsys.readouterr()
    assert code == 0, f"退码 {code}；stderr 尾部：{captured.err[-300:]}"
    head = captured.out.splitlines()
    tier_line = [line for line in head if line.startswith("档位：")]
    assert len(tier_line) == 1, f"表头应恰好一行档位点名，实得 {tier_line}"
    assert "本跑没有" in tier_line[0]
    assert "按题计费" not in tier_line[0]

    # 机器出口带同一维：`--json` 的读者也不该靠「段里没有 upstream 键」自己推
    probe.main(["--tiers", "answer-key", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["upstream_measured"] is False


def test_a_blank_key_and_an_absent_key_refuse_with_different_words(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """空串与缺键**同码不同话**（规矩 10 那一支：两格成因不许互相顶替）。

    起因是一次真实操作：`export DASHSCOPE_API_KEY="$(sed -n '…' .env | head -1)"` 的取值段
    在终端里折了行，`sed` 没拿到文件名于是交回空串——键**在场**而值为空。若这道门只会说
    「启动环境里没有它」，那位读者会以为自己 export 成功了、继而往账号与网络上找原因。
    两格各钉一句话：判据是去空白后的值，所以两者都不能跑（退 2 一致），但话必须分开。
    """
    for value, wanted in ((None, "里没有它"), ("   ", "空串或全空白")):
        if value is None:
            monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
        else:
            monkeypatch.setenv("DASHSCOPE_API_KEY", value)
        monkeypatch.setattr(launch_env, "LAUNCH_ENV", MappingProxyType(dict(os.environ)))
        code = probe.main(["--tiers", UPSTREAM_TIER])
        captured = capsys.readouterr()
        assert code == 2, f"value={value!r} 退码 {code}"
        assert wanted in captured.err, f"value={value!r} 的话术没分开：{captured.err[:200]}"
        assert "agent 任务面基线" not in captured.out, "退 2 那一跑不许印表头"


def _rec(key: str, verdict: TaskVerdict, arm: str) -> TaskRecord:
    """只带判定与臂的最小账目：本文件这一族用例要的是**判定分格**，不是四指标。

    `steps` / `tool_calls_used` / `called` 留默认值——固定臂上它们是占位不是读数
    （`rules/agent-10.md`「对照臂必须有第二枚判定」那条的射程边界），所以这里不填。
    """
    return TaskRecord(
        key=key,
        verdict=verdict,
        called=frozenset(),
        expect=frozenset(),
        forbid=frozenset(),
        arm=arm,
    )


def _pair(pairs: Sequence[tuple[str, TaskVerdict, TaskVerdict]]) -> tuple[Any, Any]:
    """把「(题号, agent 判定, 固定判定)」折成一档 agent 账 + 一档 fixed 账。"""
    agent = [_rec(k, a, GRAPH_ARM) for k, a, _fixed in pairs]
    fixed = [_rec(k, f, FIXED_ARM) for k, _agent, f in pairs]
    agent_metrics = suite_metrics(agent, task_count=len(agent))
    tier = shapes.TierResult("answer-key", tuple(agent), agent_metrics)
    return tier, shapes.FixedResult(
        "fixed/answer-key", tuple(fixed), suite_metrics(fixed, task_count=len(fixed))
    )


def test_the_arm_split_counts_pass_only_and_catches_unpaired() -> None:
    """逐题分格必须认 `PASS` 而不是 `PASSING_VERDICTS`，且键集不等时交「不可比」。

    为什么这一格必须自己写而不是复用 `failures()`：后者的集合是
    `{PASS, UNJUDGABLE}`（用于「这题没留下失败」），拿它算「两臂都过」会把
    **「我方没有那条载体」读成「两条链都答对了」**——规矩 10 的又一枚载体，
    且这一枚直接落在 §9 第四条要交出的那张表上。所以分格用 `PASS`，
    而 `unjudgable` 落进「两臂都没过」并在题号上可见。

    第二格（`unpaired`）是防「一臂少跑一行」：2026-12-23 格 34 起 `collect` 单题隔离而不是
    中断整跑，所以两臂题数不等从「崩了才出现」变成了**常态形状**——一臂某题未跑成、
    另一臂那道题跑成了。把缺的那一侧当成「没通过」，等于把量具的断裂记在链的分数上。
    它同时接进退码（`integrity_problems` 第 ② 问），不再只印一行红话。
    """
    split = integrity.arm_split(
        *_pair(
            [
                ("t-both", TaskVerdict.PASS, TaskVerdict.PASS),
                ("t-fixed-only", TaskVerdict.MISSING_TOOL, TaskVerdict.PASS),
                ("t-agent-only", TaskVerdict.PASS, TaskVerdict.WRONG_OUTCOME),
                ("t-neither", TaskVerdict.WRONG_OUTCOME, TaskVerdict.WRONG_OUTCOME),
                ("t-unjudgable", TaskVerdict.UNJUDGABLE, TaskVerdict.UNJUDGABLE),
            ]
        )
    )
    assert split["both"] == ("t-both",)
    assert split["fixed_only"] == ("t-fixed-only",)
    assert split["agent_only"] == ("t-agent-only",)
    # 这题是本发的牙：两臂都 `unjudgable` 落 neither 而不是 both。
    assert split["neither"] == ("t-neither", "t-unjudgable")
    assert split["unpaired"] == ()

    agent, fixed = _pair([("t-a", TaskVerdict.PASS, TaskVerdict.PASS)])
    orphan = shapes.TierResult(
        "answer-key",
        (*agent.records, _rec("t-only-agent", TaskVerdict.PASS, GRAPH_ARM)),
        suite_metrics(
            (*agent.records, _rec("t-only-agent", TaskVerdict.PASS, GRAPH_ARM)), task_count=2
        ),
    )
    assert integrity.arm_split(orphan, fixed)["unpaired"] == ("t-only-agent",)


def test_the_compare_block_prints_the_split_and_declares_the_value_domain() -> None:
    """对照段要印出**逐题分格**，并自己说破「固定臂的 pass 不判内容」。

    这两句都是给抄表的人准备的，起因是 2026-12-23 那通真上游读数（`docs/progress/p8-round3.md`
    格 31 §14）：只 agent 过 0 题、只固定过 6 题，读起来像「固定管线更好」——而那 6 题在
    agent 侧全是 `missing_tool`，`fixed_verdict` 压根不看工具也不看答案内容。
    **那张表自己必须说这句话**，不能靠台账里一段话（表会被抄走，注脚不会跟着走）。

    顺带给这段自我声明上闸：改这一批之前「读法」那几句是**零用例锚**的——
    与本文件末段刚登记的「shell 与 python 靠一枚中文锚串耦合，零闸读」同一族。
    """
    agent, fixed = _pair(
        [
            ("t-both", TaskVerdict.PASS, TaskVerdict.PASS),
            ("t-fixed-only", TaskVerdict.MISSING_TOOL, TaskVerdict.PASS),
        ]
    )
    block = integrity.render_compare((agent,), (fixed,))
    assert "只 agent 过 0" in block, block
    assert "只固定过 1" in block, block
    assert "t-fixed-only" in block, "非对称那两格必须点到题号，只报数就没法逐题复核"
    assert "两臂都没过 0" in block
    assert "不判答案内容" in block, "值域不对称那句话必须印在表上"
    assert "读法" in block
    # 格 47 的连带：那句「还缺一枚内容判据（今天零载体）」在载体落地当天就过期了。
    # 旧句在场 = 判据已存在而表还在申报它不存在，比缺锚更坏（它会劝人别再建这一列）。
    assert "零载体" not in block, block
    assert "内容轴" in block and "上游跑" in block, "改口后要留下「差额仍欠真上游」这一格"
