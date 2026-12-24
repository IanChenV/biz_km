"""内容轴落到**世界层与提示层**那两格（2026-12-24 格 47）。

为什么另开一份而不是续写既有的三份：

- `tests/test_agent_task_suite.py` 是判据层 + 报表层的形状闸，**不建世界**（文件头明写「只断形状，
  不断读数」），而本文件每一发都要 `open_world()`；把世界混进去会让那份的秒数与隔离性一起变。
- `tests/test_agent_compare_arms.py` 钉的是「臂与档」，`tests/test_tools_probe_agent_tasks.py`
  钉的是打印与 JSON——内容轴与那三件事正交，正是本格立的口径，硬塞进任何一份都会让那份的
  主题变成「什么都钉一点」。
- 现量两份都已在 800 行红线附近（913 / 809），再加就是拿「反正已经越了」养第二处。

本文件钉的三件事，一件都不与上面重复（规矩 10）：

1. **世界接线**：替身档跑完，`TaskRecord.content` 真的从答案正文算出来而不是停在默认 `na`。
2. **三档同数**：内容轴**不吃 `tier`**——三通桩在这一列上逐字同数，而它们在工具面上不同数。
   这一格是「§9 第三条必须升真上游」的正面证据，不是实现巧合。
3. **锚点的可达性**：`CONTENT_ANCHORS` 挑锚的第二条硬约束（必须在系统看得见的知识段里在场）
   在替身世界里**有一枚已申报的例外**；这里把那个例外钉成双向——多一处够不着会红，
   那一枚变得可及也会红。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

from kb.evaluation.agent_metrics import ContentAxis
from kb.evaluation.agent_tasks import (
    AGENT_TASKS,
    ANCHORS_UNREACHABLE_IN_STUB,
    CONTENT_ANCHORS,
    content_axis,
)
from kb.tools.agent_stub_world import StubModel, open_world
from kb.tools.probe_agent_tasks import collect, collect_fixed

#: 替身档的三档读数在内容轴上应当逐字相同，故只写一次而不是每发重抄。
#: `upstream` 不在这里——那一档要凭据，不进 `make test`（`rules/agent-10.md`「探针档的老规矩」）。
STUB_TIERS: tuple[str, ...] = ("answer-key", "keyword", "eager")

#: 现量：有锚题 9 道、无锚题 11 道（判据 `len(CONTENT_ANCHORS)`）。这里钉住而不是重算，
#: 是为了让「新题没配锚」与「新题配了锚」在本文件里都是**要改这一格**的动作。
EXPECTED_AXIS_COUNTS: dict[str, int] = {"hit": 0, "miss": 9, "na": 11}


@pytest.fixture(scope="module")
def scene() -> Any:
    """一座种好的替身世界 + 一份不读 `.env` 的配置（本文件只读不写，故模块级复用）。"""
    return open_world()


def _counts(report: Any) -> dict[str, int]:
    """把 `content_counts` 摊成 `{档名: 数}`，好与 `EXPECTED_AXIS_COUNTS` 对拍。"""
    return {axis.value: count for axis, count in report.content_counts.items()}


def test_the_stub_world_records_the_axis_instead_of_leaving_it_na(scene: Any) -> None:
    """世界层接线的正向：替身档的答案正文里**没有**任何锚点，所以 9 道全落 `miss`。

    预期红位置（接线前）：`content_counts == {"hit": 0, "miss": 0, "na": 20}`——
    红在 `miss` 那一格而不是 `na`，因为 `na` 仍是 20 与 11 两个数都不符。

    这一格值得单独钉：`TaskRecord.content` 有默认值 `na`，所以「忘了在世界层传」
    不会 `TypeError`，只会交回一张**全 na 的表**——而全 na 在表上读起来像
    「这些题没有内容载体」，与「量具没接线」逐字同形（规矩 24 的静默那一族）。
    """
    world, settings = scene
    (result,) = collect(world, settings, tiers=("answer-key",))
    assert _counts(result.report) == EXPECTED_AXIS_COUNTS
    assert sum(result.report.content_counts.values()) == len(result.records) == len(AGENT_TASKS)


def test_the_fixed_arm_lands_on_the_same_three_numbers(scene: Any) -> None:
    """对照臂同样交回内容轴——但**同数不构成两臂打平**的证据。

    两臂在替身档共用同一枚 `StubModel.stream`，正文恒为 `ANSWER_LINE`，所以 0/9/11 相同
    是**桩的形状**，不是两条链的形状。把它抄成「固定管线在内容面与 agent 打平」就是把
    一根没刻度的尺子读成刻度（`rules/agent-10.md`「替身档的同题对照只证表形状，不证差额」）。
    这里仍要钉：固定臂的 `content_counts` 不是 `None`、也不全是 `na`——若实现照抄工具面
    那两列的「缺维度交 NA」，这一列在对照臂就永远答不出东西。
    """
    world, settings = scene
    (result,) = collect_fixed(world, settings, tiers=("answer-key",))
    assert _counts(result.report) == EXPECTED_AXIS_COUNTS
    assert result.report.tool_selection_accuracy is None


@pytest.mark.parametrize("tier", STUB_TIERS)
def test_the_content_axis_does_not_read_the_tier(scene: Any, tier: str) -> None:
    """三通桩在内容轴上**逐字同数**：这一列不吃 `tier`。

    `tier` 说的是「第一拍工具谁定」，而内容轴只看答案正文——三通桩交回的正文是同一枚常数。
    反向也钉：同一批记录的**判定分布**在三通之间是不同的（工具面正是 `tier` 的量身之处），
    所以「同数」不是「整张表都同」的偷懒读法。少了后一半，把 `tier` 传丢（三通跑成同一通）
    也会让这一发绿。
    """
    world, settings = scene
    (result,) = collect(world, settings, tiers=(tier,))
    assert _counts(result.report) == EXPECTED_AXIS_COUNTS
    assert result.verdict_counts() != {"pass": len(AGENT_TASKS)}


def test_the_declared_stub_gap_is_exactly_the_unreachable_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """锚点可达性的双向闸：把每道题**进生成层时看见的那段提示**抓下来，按公开判据复算。

    为什么用 `content_axis(key, prompt)` 而不是自己写一遍匹配：可达性与命中性必须
    **同一个函数**，否则「锚在提示里其实够不着」与「够不着但匹配写法不同」分不开。

    捕获靠 monkeypatch `StubModel.stream`——世界件把正文交给生成层，而生成层把来源块
    拼进 SystemMessage 再开流，所以那一参就是「系统看得见的知识段」。

    双向都挡：
    - 有锚题在提示层 MISS 的集合必须 == 申报名单（多一处够不着 ⇒ 红，那是一枚新债要立案）；
    - 申报名单里的必须真够不着（变可及 ⇒ 红，那格申报过期了，按规矩 24 的「未收口句要现量」
      就地改口而不是留着）。
    """
    seen: dict[str, list[str]] = {}
    original = StubModel.stream

    def spy(self: StubModel, model: str, messages: Sequence[Any]) -> Any:
        seen.setdefault(self.task.key, []).extend(str(message.content) for message in messages)
        return original(self, model, messages)

    monkeypatch.setattr(StubModel, "stream", spy)
    world, settings = open_world()
    collect(world, settings, tiers=("answer-key",))

    anchored = [task.key for task in AGENT_TASKS if task.key in CONTENT_ANCHORS]
    # 反向对照的先决条件：探针真的抓到了东西。抓不到时下面两式会同时成立得像「全够不着」，
    # 而申报只有一枚，故拿条数挡在断言之前（漏了这格，改流的签名会让整发静默变绿向的红）。
    assert len(seen) == len(AGENT_TASKS) - 1, "三通之外只该有一道不开流，捕获面本身在漂"

    def axis_of(key: str) -> ContentAxis:
        return content_axis(key, "\n".join(seen[key]))

    unreachable = {key for key in anchored if axis_of(key) is ContentAxis.MISS}
    assert unreachable == set(ANCHORS_UNREACHABLE_IN_STUB), ANCHORS_UNREACHABLE_IN_STUB
    for key in anchored:
        if key not in unreachable:
            assert axis_of(key) is ContentAxis.HIT, key


def test_the_declared_gap_names_anchors_that_exist() -> None:
    """申报件的每一枚锚点必须**真在锚点表里**（拼错一个字的申报会让上一发偏宽而不偏红）。

    上一发比的是「题 key 集合」，所以把锚名写错不会让它红——它会留下一张「这道题够不着」
    的假名单，而修的人按假名单去找那份文档，找不到就以为已经修好了。
    """
    for key, anchors in ANCHORS_UNREACHABLE_IN_STUB.items():
        groups = CONTENT_ANCHORS[key]
        declared = {anchor for group in groups for anchor in group}
        assert set(anchors) <= declared, f"{key} 申报了一枚不在表里的锚：{anchors}"


def test_the_gap_declaration_does_not_make_the_anchor_disappear() -> None:
    """那枚够不着的锚**不许从 `CONTENT_ANCHORS` 里删掉**——删了就等于把该题降回半判。

    `travel-conflict-both-bases` 要挡的正是「只说国际那条、不提国内依据」。若有人为了让替身档
    那一格变得可测而把组 1 摘掉，答案只引国际细则也会算 hit，而 hit 读起来像「两半都在场」。
    所以这里钉的是**表的结构**（组数与组内成员），不是替身档的读数。
    """
    groups = CONTENT_ANCHORS["travel-conflict-both-bases"]
    assert len(groups) == 2, "制度冲突题必须两组「与」——摘掉任一组长半就失去意义"
    assert groups[0] == ("差旅预订与出行管理办法",)
    assert "差旅预订与出行管理办法" in ANCHORS_UNREACHABLE_IN_STUB["travel-conflict-both-bases"]
