"""量具完整性那一族（roadmap 任务 4，2026-12-23 格 34）。

一句话：四问判的是「这张表配不配叫基线」，本文件判的是**这一跑本身成不成立**。
两族刻意分开（`test_the_two_families_stay_apart` 钉它）：把「有一题没跑成」并进
「判据未成立」，读表的人会去调任务集而不是调网络，那是规矩 10 的又一枚载体。

三格坏法各有牙：

1. **单题失败中断整跑**（在册未收口：台账格 31 §8 ③）——一题抛就把 20 题的表整张丢掉，
   而 2026-12-23 那通报废的 n=1 落盘件正是这一形的代价。修法的前置是**分派表**（那格自己要求的）：
   `ModelCallError` 是「上游那一跳没跑成」的唯一自有信号 → 记为未跑成；其余异常是量具自己坏了
   → 照旧往外逃。少了这一分，「图坏了」与「上游坏了」就混进同一档。
2. **未跑成不许顶替失败**：那一题不进判定分布、不进分母，单独申报。分母若仍按 20 算，
   完成率会把「没量到」算成「没通过」——与本仓「交 `None` 而不是 0」那一族同源。
3. **`unpaired ≠ 0` 今天不进自检**（在册未收口：台账格 32 §14 ②）与
   **`--repeat` 自称是可复现性的兑现方而零载体**（本格现量：四问里没有一问读它）。

桩落在 `run_task` / `run_fixed_task` 那一跳（最外面那一层），不落 `_task_runner`：后者是分流器，
把它整枚替掉就连「按档分流」一起绕过了，而那一段有自己的用例（`test_agent_compare_arms.py`）。
替身构造沿用 `test_agent_compare_arms.py` 的 `_rec` / `_pair` 形状而不是 import 它：
跨测试文件 import 私有件会让两处红互相指对方，代价不如这十几行重复。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest

import kb.tools.agent_run_integrity as integrity
import kb.tools.agent_run_shapes as shapes
import kb.tools.probe_agent_tasks as probe
from kb.evaluation.agent_metrics import TaskRecord, suite_metrics
from kb.evaluation.agent_tasks import TaskVerdict
from kb.llm.call import ModelCallError
from kb.llm.policy import Action, FailureKind
from kb.tools.agent_stub_world import open_world

GRAPH_ARM = "agent"
FIXED_ARM = "fixed"

#: 一道有判定、既非注入档也非 `ask_missing_param` 的题：拿它造「没跑成」，才不会让四问的红
#: 与完整性的红混在同一发里（注入档三道名在册，见 `EXPECTED_INJECTED_CODES`）。
HOLE_KEY = "travel-overrun-both-halves"
NEIGHBOR_KEYS: tuple[str, ...] = ("travel-only-standard-asked", "travel-transport-mode-rule")


@pytest.fixture(scope="module")
def scene() -> Any:
    """一座种好的替身世界（本文件只借它的 `world` / `settings` 对象身份，不借判定）。

    `open_world()` 交回元组而 `test_agent_compare_arms.py` 逐处解包；这里折成属性是因为
    本文件六发都要同一对对象，重复六次解包会把「哪一格是洞」那句挤到行尾去。
    """
    world, settings = open_world()
    return SimpleNamespace(world=world, settings=settings)


def _rec(key: str, verdict: TaskVerdict, arm: str) -> TaskRecord:
    return TaskRecord(
        key=key,
        verdict=verdict,
        called=frozenset(),
        expect=frozenset(),
        forbid=frozenset(),
        arm=arm,
    )


def _denial(kind: FailureKind = FailureKind.RATE_LIMITED) -> ModelCallError:
    return ModelCallError(
        "fixture: 上游那一跳没跑成",
        model="qwen-plus",
        attempt=2,
        kind=kind,
        action=Action.REFUSE_WITH_SOURCES,
    )


def _tier(
    key_verdicts: Sequence[tuple[str, TaskVerdict]],
    *,
    tier: str = "keyword",
    unmeasured: tuple[shapes.UnmeasuredTask, ...] = (),
) -> shapes.TierResult:
    records = tuple(_rec(key, verdict, GRAPH_ARM) for key, verdict in key_verdicts)
    return shapes.TierResult(
        tier, records, suite_metrics(records, task_count=len(records)), unmeasured
    )


def _fixed(
    key_verdicts: Sequence[tuple[str, TaskVerdict]],
    *,
    label: str = "fixed/keyword",
    unmeasured: tuple[shapes.UnmeasuredTask, ...] = (),
) -> shapes.FixedResult:
    records = tuple(_rec(key, verdict, FIXED_ARM) for key, verdict in key_verdicts)
    return shapes.FixedResult(
        label, records, suite_metrics(records, task_count=len(records)), unmeasured
    )


def _hole(key: str, kind: FailureKind = FailureKind.RATE_LIMITED) -> shapes.UnmeasuredTask:
    return shapes.UnmeasuredTask.of(key, _denial(kind))


def _hole_one_run_task(monkeypatch: pytest.MonkeyPatch) -> None:
    """让 `HOLE_KEY` 那一道在**任何档**都落一次上游失败，其余题走真 runner。"""
    real = probe.run_task

    def _fake(task: Any, world: Any, settings: Any, **kwargs: Any) -> Any:
        if task.key == HOLE_KEY:
            raise _denial()
        return real(task, world, settings, **kwargs)

    monkeypatch.setattr(probe, "run_task", _fake)


def _hole_one_fixed_task(monkeypatch: pytest.MonkeyPatch) -> None:
    real = probe.run_fixed_task

    def _fake(task: Any, world: Any, settings: Any, **kwargs: Any) -> Any:
        if task.key == HOLE_KEY:
            raise _denial()
        return real(task, world, settings, **kwargs)

    monkeypatch.setattr(probe, "run_fixed_task", _fake)


# ---------------------------------------------------------------- 单题隔离与分派表


def test_a_single_upstream_failure_holes_only_that_question(
    scene: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """一题炸掉只该在那一格留洞：其余题照跑，且**那一题不进判定分布**。

    在册原文给的候选是「该题落 `unjudgable` 并继续」——本格否掉它：`unjudgable` 的含义是
    「我方没有那条载体」（四条追问题就落在那里），把「上游没答」折进去会让「缺出口」与
    「缺读数」共用一格（规矩 10）。所以另开一枚 `unmeasured`，它既不在 `PASSING_VERDICTS`
    也不在失败集合里，而是走报表之外的申报。
    """
    _hole_one_run_task(monkeypatch)
    (result,) = probe.collect(
        scene.world,
        scene.settings,
        tiers=("keyword",),
        keys=(HOLE_KEY, *NEIGHBOR_KEYS),
    )
    assert [record.key for record in result.records] == list(NEIGHBOR_KEYS)
    assert [hole.key for hole in result.unmeasured] == [HOLE_KEY]
    assert result.verdict_counts().get(TaskVerdict.UNJUDGABLE.value, 0) == 0
    assert HOLE_KEY not in {record.key for record in result.failures()}


def test_the_hole_carries_the_kind_instead_of_free_text(
    scene: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """洞上要带 `kind`：`auth` 与 `rate_limited` 的处置不同，并成一枚「失败了」就没法分派。

    `attempt` 与 `model` 一并带上（`_refuse_an_unmeasurable_run` 那四行的同一组字段）——
    「重试耗尽」与「第一次就没通」说的是两件事。
    """
    _hole_one_run_task(monkeypatch)
    (result,) = probe.collect(
        scene.world, scene.settings, tiers=("keyword",), keys=(HOLE_KEY, *NEIGHBOR_KEYS)
    )
    hole = result.unmeasured[0]
    assert hole.kind == FailureKind.RATE_LIMITED.value
    assert hole.attempt == 2
    assert hole.model == "qwen-plus"


def test_a_gauge_bug_is_not_swallowed_as_a_hole(
    scene: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """分派表的另一支：非 `ModelCallError` 一律照旧往外逃。

    这是「量具自己坏了要长得像量具坏了」的连带——把 TypeError 记成一格未跑成，
    交回的是一张「上游有点不稳」的表，而我方 bug 从此不可见。
    """
    real = probe.run_task

    def _boom(task: Any, world: Any, settings: Any, **kwargs: Any) -> Any:
        if task.key == HOLE_KEY:
            raise TypeError("fixture: 量具自己坏了")
        return real(task, world, settings, **kwargs)

    monkeypatch.setattr(probe, "run_task", _boom)
    with pytest.raises(TypeError):
        probe.collect(scene.world, scene.settings, tiers=("keyword",), keys=(HOLE_KEY,))


def test_a_tier_where_nothing_ran_still_refuses_the_whole_run(
    scene: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """全灭时 `collect` 重抛：那一跑压根没有读数，形状必须仍是退 2 而不是「一张全是洞的表」。

    这一发保住的是既有那条 `test_an_upstream_failure_exits_two_instead_of_printing_half_a_table`
    ——单题隔离不许把「key 在场而对端不认」降级成「表印出来了而每行都是 `-`」。
    """
    real = probe.run_task

    def _dead(task: Any, world: Any, settings: Any, **kwargs: Any) -> Any:
        del kwargs
        if task.key in {HOLE_KEY, *NEIGHBOR_KEYS}:
            raise _denial(FailureKind.AUTH)
        return real(task, world, settings)

    monkeypatch.setattr(probe, "run_task", _dead)
    with pytest.raises(ModelCallError):
        probe.collect(scene.world, scene.settings, tiers=("keyword",), keys=(HOLE_KEY,))


def test_the_fixed_arm_isolates_the_same_way(scene: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """两臂必须**对称**地隔离：只修一臂会把中断放大成整列 `unpaired`。

    这是本格挑形状时的一条：单侧修好之后，agent 臂少跑三题而固定臂全跑，表上「不可比」那一格
    会涨到三，而它读起来像「这三题两臂不可比」——其实是一臂断了。故洞与 `unpaired` 分别申报。
    """
    _hole_one_fixed_task(monkeypatch)
    (result,) = probe.collect_fixed(
        scene.world, scene.settings, tiers=("keyword",), keys=(HOLE_KEY, *NEIGHBOR_KEYS)
    )
    assert [record.key for record in result.records] == list(NEIGHBOR_KEYS)
    assert [hole.key for hole in result.unmeasured] == [HOLE_KEY]


def test_the_denominator_follows_the_questions_that_ran(
    scene: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """分母是**跑成的题数**：仍按全题算会把「没量到」记进「没通过」。"""
    _hole_one_run_task(monkeypatch)
    (result,) = probe.collect(
        scene.world, scene.settings, tiers=("keyword",), keys=(HOLE_KEY, *NEIGHBOR_KEYS)
    )
    assert result.report.task_count == len(NEIGHBOR_KEYS)
    assert len(result.unmeasured) == 1


# ------------------------------------------------------------------------ 申报那一行


def test_render_holes_names_the_key_and_kind_and_refuses_to_call_it_a_failure() -> None:
    """表上那一行必须点题名，并说破「它既不是失败也不是通过」。

    「先看另一臂是不是中断了」那句是给抄表人的处置而不是修辞：没有它，一个洞会被读成
    「这道题链答错了」。
    """
    line = integrity.render_holes(_tier([("t-a", TaskVerdict.PASS)], unmeasured=(_hole(HOLE_KEY),)))
    assert HOLE_KEY in line
    assert FailureKind.RATE_LIMITED.value in line
    assert "未跑成" in line
    assert "不是失败" in line
    assert TaskVerdict.UNJUDGABLE.value not in line


def test_render_holes_is_silent_when_everything_ran() -> None:
    """没洞时交回空串——按空串决定是否印行，别写「0 题未跑成」那种噪声行。"""
    assert integrity.render_holes(_tier([("t-a", TaskVerdict.PASS)])) == ""


# ------------------------------------------------------------ 完整性那一族各自会红


def test_integrity_problems_catch_an_unpaired_question() -> None:
    """`unpaired ≠ 0` 必须进问题清单（在册未收口：格 32 §14 ②）。

    此前它只以表上一行红话出现，四问不因为它而红，退码也不——于是「一臂断了」与
    「两臂可比且差额成立」在退码上逐字同形。
    """
    agent = _tier([("t-both", TaskVerdict.PASS), ("t-agent-only", TaskVerdict.PASS)])
    fixed = _fixed([("t-both", TaskVerdict.PASS)])
    problems = integrity.integrity_problems((agent,), (fixed,))
    assert any("不可比" in problem for problem in problems), problems
    assert any("t-agent-only" in problem for problem in problems), problems
    assert not any("两臂都没过" in problem for problem in problems), "不可比不许并进 neither"


def test_integrity_problems_catch_a_hole_on_either_arm() -> None:
    agent = _tier([("t-a", TaskVerdict.PASS)], unmeasured=(_hole("t-hole"),))
    fixed = _fixed([("t-a", TaskVerdict.PASS)])
    problems = integrity.integrity_problems((agent,), (fixed,))
    assert any("t-hole" in problem and "未跑成" in problem for problem in problems), problems

    agent2 = _tier([("t-a", TaskVerdict.PASS)])
    fixed2 = _fixed([("t-a", TaskVerdict.PASS)], unmeasured=(_hole("t-hole-fixed"),))
    problems2 = integrity.integrity_problems((agent2,), (fixed2,))
    assert any("t-hole-fixed" in problem for problem in problems2), problems2


def test_integrity_problems_catch_a_repeat_that_disagrees() -> None:
    """`--repeat` 自称是「可复现性那一问的兑现方」，而四问里没有一问读它（本格现量）。

    `suite_metrics` 的通过集合按 key 去重、**任一通通过即算通过**，于是两通不一致时被静默折成
    「过」——方向恰好偏向好看的那一侧。这发钉的是：不一致要点名到题号与两档判定。
    """
    records = (
        _rec("t-a", TaskVerdict.PASS, GRAPH_ARM),
        _rec("t-a", TaskVerdict.MISSING_TOOL, GRAPH_ARM),
    )
    result = shapes.TierResult("keyword", records, suite_metrics(records, task_count=1))
    problems = integrity.integrity_problems((result,), ())
    assert any("t-a" in problem and "不可复现" in problem for problem in problems), problems
    assert result.report.passed_over_judgable == 1.0, "被折成「过」正是这条要挡的形状"


def test_integrity_problems_are_silent_on_a_reproducible_paired_run() -> None:
    """全跑成、两臂同题、repeat 相同 ⇒ 完整性一条都不响（别把它做成恒红的装饰）。"""
    pairs = [
        ("t-a", TaskVerdict.PASS, TaskVerdict.PASS),
        ("t-b", TaskVerdict.PASS, TaskVerdict.WRONG_OUTCOME),
    ]
    agent = _tier([(key, a) for key, a, _f in pairs])
    fixed = _fixed([(key, f) for key, _a, f in pairs])
    assert integrity.integrity_problems((agent,), (fixed,)) == ()


def test_the_two_families_stay_apart() -> None:
    """两族不许并成一族：`baseline_verdict` 的输出里没有「未跑成」那句话。

    并进去的后果是「这一跑没读出来」与「这套判据不成立」共用一条红话，而修法完全不同
    （一个调网络 / 重跑，一个调任务集与标注）。
    """
    agent = _tier([("t-a", TaskVerdict.PASS)], unmeasured=(_hole("t-hole"),))
    mate = _fixed([(r.key, r.verdict) for r in agent.records])
    assert integrity.integrity_problems((agent,), (mate,))
    assert all("未跑成" not in problem for problem in integrity.baseline_verdict((agent,)))


# --------------------------------------------------------------------------- CLI 接线


def test_the_cli_prints_the_holes_and_still_exits_with_a_table(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """部分失败的形状：**印表 + 申报洞 + 退 1**，与全灭那一发（退 2 不印表）分得开。"""
    _hole_one_run_task(monkeypatch)
    code = probe.main(["--tiers", "keyword"])
    captured = capsys.readouterr()
    assert "agent 任务面基线" in captured.out, "有读数就要印表（与退 2 那一发相反）"
    assert "未跑成" in captured.out
    body, _, verdict = captured.out.partition("VERDICT")
    assert HOLE_KEY in body, "表里要点名是哪一题"
    assert "未跑成" in verdict, f"洞必须进 VERDICT 那一段，而不只是表里一行：{verdict[:400]}"
    assert code == 1, f"退码 {code}"


def test_the_json_payload_carries_the_holes(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """落盘件要带洞：2026-12-23 那通报废的 n=1 件正是「读了 JSON 以为跑完了 20 题」。"""
    _hole_one_run_task(monkeypatch)
    probe.main(["--tiers", "keyword", "--only", ",".join((HOLE_KEY, *NEIGHBOR_KEYS)), "--json"])
    doc = json.loads(capsys.readouterr().out.strip())
    tier = doc["tiers"]["keyword"]
    assert [hole["key"] for hole in tier["unmeasured"]] == [HOLE_KEY]
    assert tier["task_count"] == len(NEIGHBOR_KEYS)
    assert tier["unmeasured"][0]["kind"] == FailureKind.RATE_LIMITED.value


# ------------------------------------------------------------- 搬移之后旧名不再在场


def test_arm_split_and_compare_survive_the_move() -> None:
    """逐题分格与对照段从 `probe` 搬进本件（越线的那件不再添新账）。

    这发只钉「搬完还在」与「键集齐」；语义锚在 `test_agent_compare_arms.py` 那两发里。
    """
    agent = _tier([("t-both", TaskVerdict.PASS)])
    fixed = _fixed([("t-both", TaskVerdict.PASS)])
    split = integrity.arm_split(agent, fixed)
    assert tuple(split) == integrity.ARM_SPLIT_KEYS
    assert "同题对照" in integrity.render_compare((agent,), (fixed,))
    assert not hasattr(probe, "arm_split"), "旧名字留着就是两处真值"
