"""替身档基线探针的**离线判据**（roadmap 任务 4 §8：只把形状断言接进 `make test`）。

这张表怎么读：`probe_agent_tasks.py` 的 20 题四指标**读数**不进这里（那是探针 stdout，
一次跑一分半，且读数会变），这里钉的是**量具本身会不会说假话**。四问的自检函数都是纯函数，
喂假账本就能当场验它们抓不抓得住——而它们最坏的坏法不是报错，是**印出一张自洽的假表**：

- 判据自校验档不成立 → 整张基线是判据在给自己打分；
- 三档同数 → 「完成率 0.8」读起来像分辨力，其实三档压根没差别（§3 的饱和防护）；
- 注入题没落码 → 故障档静默跑成正常档，四档失败的归属那一格是编的；
- 缺 usage → 成本两列的分母不是 20，而 0 会被读成「很省」。

另有三族不指向判定逻辑而指向**量具自己**：树锚 `tree_anchor`（注入式 `run=`，
不碰真 git）、「量具侧只此一份桩」的源码判据（`src/kb/tools/` 里第二份 `class StubModel`
会让替身级的基线来自两处，而这两处可以互相看不见）、以及格 36 搬成四件之后的
**搬家结构闸**（搬出去的名字不许在探针里重新定义、每一枚确实住在点名的新家、
四件之间的 import 只许单向）。第三族的代价当场量到一次：第一版按「同目录全部」扫引用，
形状叶子被自己引的世界件判红——射程因此收窄到四枚量具件之间。

为什么这里 import 探针而不在 make test 里跑它：`_env_file=None` 那类世界构造是探针的事，
这里只喂字典和假记录，所以整份文件零 IO、零凭据、零容器。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest

import kb.tools.agent_run_integrity as integrity
import kb.tools.agent_run_report as report
import kb.tools.agent_run_shapes as shapes
import kb.tools.probe_agent_tasks as probe
from kb.evaluation.agent_metrics import TaskRecord, suite_metrics
from kb.evaluation.agent_tasks import INJECTED_TASK_KEYS, ContentAxis, TaskVerdict
from kb.tools.agent_stub_world import FAULT_BY_TASK

#: 假账本用的三枚工具名，与 `agent_tasks` 的常量同名而**刻意不 import 它**：
#: 这几发钉的是「自检函数怎么判一个集合」，把真常量拉进来会让误判来源分不清是我方名单还是判据。
_TOOL_A = "kb_search"
_TOOL_B = "expense_report"


def record(
    key: str,
    verdict: TaskVerdict,
    *,
    expect: tuple[str, ...] = (_TOOL_A,),
    called: tuple[str, ...] = (_TOOL_A,),
    codes: tuple[str, ...] = (),
    tokens: int | None = 1000,
    observed: Any = None,
    content: ContentAxis = ContentAxis.NA,
) -> TaskRecord:
    """一份最小假账：`verdict` 是**直接指定**的，不走 `task_verdict` 真判。

    这是有意的——判据函数的输入就是「已经判完的账」，这里要钉的是「拿到这份账它说什么」，
    判得对不对由 `tests/test_agent_task_suite.py` 那批用例管（两族不互顶，规矩 10）。
    """
    return TaskRecord(
        key=key,
        verdict=verdict,
        called=frozenset(called),
        expect=frozenset(expect),
        forbid=frozenset(),
        degraded_codes=codes,
        observed=observed,
        tokens_input=None if tokens is None else tokens,
        tokens_output=None if tokens is None else 20,
        latency_ms=None if tokens is None else 120,
        steps=4,
        tool_calls_used=len(called),
        content=content,
    )


def tier(name: str, records: tuple[TaskRecord, ...]) -> Any:
    """按 records 折出报告再包一档（用真的 `suite_metrics`，不手抄 `TaskReport` 的列名）。

    这里刻意**不报列数**：那是一枚会自己变旧的数（2026-12-23 格 30 加 `arm` 那一列时，
    原本写死的「二十六列」就静默变旧了），而这句话要钉的是「列由 `suite_metrics` 派生」
    这件事，不是它的枚数。
    """
    return shapes.TierResult(name, records, suite_metrics(records, task_count=len(records)))


# ------------------------------------------------- 故障表 / 预期码表与任务集对拍


def test_the_fault_table_matches_the_injected_set() -> None:
    """`FAULT_BY_TASK` 的键集必须**逐字等于**任务集里那三道注入题。

    这一发挡的是最静默的一种坏法：补一道故障题而忘了配故障档，那一题会**跑成正常档**而
    读数完全自洽（结局对得上，因为它压根就是正常现场跑出来的）。对拍方向是双向的——
    多配键同样要红，否则「故障表里那道不存在的题」会一直躺着而没人知道它为什么在。
    """
    assert set(FAULT_BY_TASK) == set(INJECTED_TASK_KEYS), (
        f"故障表 {sorted(FAULT_BY_TASK)} 与注入题集 {sorted(INJECTED_TASK_KEYS)} 不齐"
    )


def test_expected_codes_cover_exactly_the_injected_tasks() -> None:
    """预期码表的键集也必须与注入题集齐，且值**三枚互不相同**。

    值全相同就是 §7 那句话的反面（「四档失败各有归属」被折成一格）：三档都注成
    `unavailable` 是这一族最省事的写错形状，而它在「有没有落码」这种宽松判据下静默通过。
    """
    assert set(shapes.EXPECTED_INJECTED_CODES) == set(INJECTED_TASK_KEYS)
    values = list(shapes.EXPECTED_INJECTED_CODES.values())
    assert len(set(values)) == len(values), f"注入码有重复：{values}"


def test_tier_order_is_the_three_declared_tiers() -> None:
    """跑序必须恰好是三档，且失败档 `eager` 在场。

    少一档就是少一问：`check_discrimination` 在只有一档时**恒过**（同数判据需要 ≥2 档），
    于是「只跑 answer-key」会交出一张 100% 通过、四条自检全绿的表——正是 §3 要挡的饱和形状。
    """
    assert shapes.TIER_ORDER == ("answer-key", "keyword", "eager")
    assert set(shapes.TIER_ORDER) == set(probe.POLICY_TIERS)


# --------------------------------------------------------- 四条自检各自的抓得住性


def test_self_validation_flags_every_non_pass_in_answer_key() -> None:
    """判据自校验档里每一格真失败都要点名到题 key。

    「answer-key 没过」不指向题号时，读者无从判断该改判据还是改世界，那句话也就无法行动。
    """
    result = tier(
        "answer-key",
        (
            record("a", TaskVerdict.PASS),
            record("b", TaskVerdict.FORBIDDEN_TOOL, called=(_TOOL_A, _TOOL_B)),
            record("c", TaskVerdict.MISSING_TOOL, called=()),
        ),
    )
    problems = integrity.check_judge_self_validation(result)
    assert len(problems) == 2
    assert any('"b"' in p or "b " in p for p in problems)
    assert any("c" in p for p in problems)


def test_unjudgable_is_not_charged_as_a_failure() -> None:
    """`unjudgable` 不扣分（改判 B）：四道追问题是我方缺出口，不是系统答错。

    并进失败会让完成率读成 16/20 而其中 4 道是同一件事，且那一格的红话会指向任务集。
    """
    result = tier("answer-key", tuple(record(f"m{i}", TaskVerdict.UNJUDGABLE) for i in range(4)))
    assert integrity.check_judge_self_validation(result) == ()
    assert result.failures() == ()


def test_discrimination_bites_when_every_tier_scores_full() -> None:
    """三档全满分必须红——这就是 §3 那句「20 题 100% 通过同样不构成证据」的机器形式。

    预期红位置：三条**同时**红，且这句话只有在这种形状下才站得住——
    同数（三档都是 5）、eager 不烂（5 >= 5）、eager 越权为零（全 pass 就没有 forbidden_tool）。
    只钉第一条的话，后两条在别的形状下是否还咬人没人验过（规矩 10：三条各管一件事）。
    """
    same = tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(5))
    problems = integrity.check_discrimination(
        (tier("answer-key", same), tier("keyword", same), tier("eager", same))
    )
    joined = "\n".join(problems)
    assert len(problems) == 3, joined
    assert any("没有分辨力" in p for p in problems), joined
    assert any("不烂" in p for p in problems), joined
    assert any("forbidden_tool 为 0" in p for p in problems), joined


def test_the_three_discrimination_anchors_are_not_one_sentence_thrice() -> None:
    """三条红话各管一件事：能只红其中任意一条，也能三条全红。

    分档钉法（每条都用**别的两条不成立**的账本喂进去）：
    - 只红「eager 不烂」：三档通过数互不相同（4/2/6）、eager 反而最高，且它确有越权 → 一、三不成立；
    - 只红「越权为零」：三档分得开且 eager 通过最少（`..._when_eager_does_not_overreach`）；
    - 三条全红见上一发（三档全满分）。
    另记一条**结构事实**而不是口味：「三档同数」必然同时满足 `eager >= answer-key`，
    所以第一条不可能单独红——那种账本不存在，不在此处硬造。
    """
    answer = tuple(record(f"a{i}", TaskVerdict.PASS) for i in range(4))
    keyword = tuple(record(f"k{i}", TaskVerdict.PASS) for i in range(2)) + tuple(
        record(f"km{i}", TaskVerdict.MISSING_TOOL, called=()) for i in range(3)
    )
    eager = tuple(record(f"e{i}", TaskVerdict.PASS) for i in range(6)) + tuple(
        record(f"ef{i}", TaskVerdict.FORBIDDEN_TOOL, called=(_TOOL_A, _TOOL_B)) for i in range(2)
    )
    problems = integrity.check_discrimination(
        (tier("answer-key", answer), tier("keyword", keyword), tier("eager", eager))
    )
    assert len(problems) == 1, problems
    assert "不烂" in problems[0]


def test_discrimination_bites_when_eager_does_not_overreach() -> None:
    """eager 档越权为零必须红：那一档的定义就是把三枚全调一遍。

    它为 0 只有两种可能（判据没读 `forbid`，或任务集一枚 forbid 都没有），两种都是量具坏了。
    """
    good = tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(5))
    lazy = tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(3)) + tuple(
        record(f"r{i}", TaskVerdict.MISSING_TOOL, called=()) for i in range(2)
    )
    eager = tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(2)) + tuple(
        record(f"r{i}", TaskVerdict.MISSING_TOOL, called=()) for i in range(3)
    )
    problems = integrity.check_discrimination(
        (tier("answer-key", good), tier("keyword", lazy), tier("eager", eager))
    )
    assert len(problems) == 1, problems
    assert "forbidden_tool 为 0" in problems[0]


def test_discrimination_is_silent_on_a_reading_that_deserves_it() -> None:
    """正对照：三档分得开且 eager 大面积越权时，这一问**不**报红。

    少了这一发，前面两条红话分不清「判据抓得住」与「判据恒红」。
    """
    good = tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(6))
    mid = tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(3)) + tuple(
        record(f"m{i}", TaskVerdict.MISSING_TOOL, called=()) for i in range(3)
    )
    bad = tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(2)) + tuple(
        record(f"f{i}", TaskVerdict.FORBIDDEN_TOOL, called=(_TOOL_A, _TOOL_B)) for i in range(4)
    )
    assert (
        integrity.check_discrimination(
            (tier("answer-key", good), tier("keyword", mid), tier("eager", bad))
        )
        == ()
    )


def test_injection_codes_are_checked_only_on_the_answer_key_tier() -> None:
    """注入码只看 answer-key 档；另两档没调到工具不算红。

    keyword 档按题面正则选工具，它可能压根没碰被注入那一枚——那时「没落码」说的是桩的选择
    而不是系统行为，拿它当红话会把人指向错的那一格。
    """
    injected = tuple(
        record(key, TaskVerdict.PASS, codes=(shapes.EXPECTED_INJECTED_CODES[key],))
        for key in sorted(INJECTED_TASK_KEYS)
    )
    other = tuple(record(f"x{i}", TaskVerdict.MISSING_TOOL, called=()) for i in range(2))
    assert (
        integrity.check_injection_codes(
            (
                tier("answer-key", injected),
                tier("keyword", other),
                tier("eager", other),
            )
        )
        == ()
    )


def test_missing_injection_code_is_a_problem() -> None:
    """注入题落了账而没有那枚码，必须红——「注入没生效而读数自洽」是本量具最坏的坏法。"""
    records = tuple(
        record(key, TaskVerdict.PASS, codes=("business_data_simulated",))
        for key in sorted(INJECTED_TASK_KEYS)
    )
    problems = integrity.check_injection_codes((tier("answer-key", records),))
    assert len(problems) == len(INJECTED_TASK_KEYS), problems


def test_not_running_the_injection_tasks_is_a_problem() -> None:
    """窄集里没跑注入题要红，而不是静默交出「注入档全对」。"""
    records = (record("unrelated", TaskVerdict.PASS),)
    problems = integrity.check_injection_codes((tier("answer-key", records),))
    assert any("没跑" in p for p in problems), problems
    assert len(problems) == 1, problems


def test_absent_answer_key_tier_says_so_instead_of_passing() -> None:
    """没跑 answer-key 时那一问交出一句话而不是空清单。

    空清单会被读成「注入码归属对上了」，而那格压根没量（规矩 24：skip 是静默的）。
    """
    other = tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(3))
    problems = integrity.check_injection_codes((tier("keyword", other),))
    assert len(problems) == 1
    assert "answer-key" in problems[0]


def test_usage_coverage_flags_the_zero_token_lookalike() -> None:
    """替身档里「开了流却没落账」必须红。

    那一格与「这一题没花钱」在表上同形，而 0 会被读成省——所以它属于量具自查而不属于读数。
    结局留 `None`（不是话术拒答）就是未记那一族，与下面那发拒答用例是相反的两支。
    """
    mixed = (
        record("with", TaskVerdict.PASS),
        record("without", TaskVerdict.PASS, tokens=None),
    )
    problems = integrity.check_usage_coverage((tier("answer-key", mixed),))
    assert len(problems) == 1
    assert "未记" in problems[0]


def test_baseline_verdict_puts_self_validation_first() -> None:
    """四问的序是硬的：判据自校验排在分辨力之前。

    它不成立时后面三问的红话全是噪声——并排印会让人去调任务集，而该调的是替身世界。
    """
    bad_key = tier(
        "answer-key",
        tuple(record(f"q{i}", TaskVerdict.MISSING_TOOL, called=()) for i in range(4)),
    )
    eager = tier("eager", tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(4)))
    keyword = tier("keyword", tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(4)))
    problems = integrity.baseline_verdict((bad_key, keyword, eager))
    assert len(problems) > 4, problems
    assert "判据自校验" in problems[0], problems[0]


def test_baseline_verdict_is_empty_on_a_table_that_deserves_the_word_baseline() -> None:
    """正对照：四问全过的那份假账本必须交出空清单，否则「配叫基线」这句恒假。"""
    good = tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(6))
    mid = tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(3)) + tuple(
        record(f"m{i}", TaskVerdict.MISSING_TOOL, called=()) for i in range(3)
    )
    bad = tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(2)) + tuple(
        record(f"f{i}", TaskVerdict.FORBIDDEN_TOOL, called=(_TOOL_A, _TOOL_B)) for i in range(4)
    )
    injected = tuple(
        record(key, TaskVerdict.PASS, codes=(shapes.EXPECTED_INJECTED_CODES[key],))
        for key in sorted(INJECTED_TASK_KEYS)
    )
    answer = tier("answer-key", good + injected)
    problems = integrity.baseline_verdict((answer, tier("keyword", mid), tier("eager", bad)))
    assert problems == (), problems


# ---------------------------------------------------------------- TierResult 的形状


def test_empty_tier_is_rejected_not_rendered_as_zero() -> None:
    """空档当场抛：0.0 的完成率读起来像「全错」，而它其实是「没跑」。"""
    mate = tier("keyword", (record("q", TaskVerdict.PASS),))
    with pytest.raises(ValueError, match="零条账目"):
        shapes.TierResult("answer-key", (), mate.report)


def test_unknown_tier_name_is_rejected_at_construction() -> None:
    """档名拼错要在构造期死，而不是等到打印时才发现那一档没人跑。"""
    with pytest.raises(ValueError, match="未知桩档"):
        shapes.TierResult(
            "answerkey",
            (record("q", TaskVerdict.PASS),),
            suite_metrics((record("q", TaskVerdict.PASS),), task_count=1),
        )


# ------------------------------------------------------------------ 渲染层的两枚分母


def test_completion_rate_prints_both_denominators() -> None:
    """指标 1 必须同时印 `/可判` 与 `/全题`——只印其一就是两种藏法之一。

    四道追问题那一格，0.8 与 1.0 是同一个现场的两个数；表上只留一个，
    读者就无法判断「完成率低」是答得差还是判不了。
    """
    records = tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(4)) + tuple(
        record(f"u{i}", TaskVerdict.UNJUDGABLE) for i in range(4)
    )
    text = report.render_metrics(suite_metrics(records, task_count=8))
    assert "/ 可判 4 = 1.0" in text, text
    assert "/ 全 8 = 0.5" in text, text
    assert "判不了 4" in text, text


def test_forbidden_tool_column_is_present_even_when_zero() -> None:
    """`forbidden_tool=0` 是一条读数，不能因为「没有」就从行里省掉。

    省掉之后，「没量」与「量到零」在表上同形——§9 单列那一格要的就是分得开这两件事。
    """
    records = tuple(record(f"q{i}", TaskVerdict.PASS) for i in range(3))
    result = tier("answer-key", records)
    text = report.render_metrics(result.report)
    rows = report.render_rows(result)
    assert "forbidden_tool=0" in text, text
    assert "forbidden_tool 题号：（零）" in text, text
    assert "capped" in rows.splitlines()[0]


def test_record_rows_are_json_safe() -> None:
    """逐题字典必须能直接进 `json.dumps`（不靠 `default=str` 兜枚举）。

    这份 JSON 的用途是「下一通拿来 diff」，枚举被 `str()` 洗成
    `"<TaskVerdict.PASS: 'pass'>"` 之后，改一个成员名就会伪装成读数变了。
    """
    result = tier(
        "answer-key",
        (record("q1", TaskVerdict.PASS, codes=("business_data_simulated",)),),
    )
    rows = report.records_as_rows(result)
    payload = json.loads(json.dumps({"tiers": {"answer-key": report.json_row(result)}}))
    assert payload["tiers"]["answer-key"]["verdict_counts"] == {"pass": 1}
    assert payload["tiers"]["answer-key"]["records"][0]["verdict"] == "pass"
    assert set(rows[0]) >= {"expect", "forbid", "called"}


def test_the_content_axis_is_json_safe_on_both_layers() -> None:
    """内容那一维进 JSON 的两处都要**脱成 value**，且不靠 `default=str` 兜。

    两处 = 逐题一格（`records[i]["content"]`）+ 表上三列（`content_counts`）。
    后者是以枚举为键的映射，`json.dumps` 直接 **TypeError**（`mappingproxy is not JSON
    serializable`）——这一发的红不是措错键名，是整份 JSON 交不出去，所以它是本批里
    最便宜的一发：漏接线立刻炸，而不是静默交一张少一列的表。
    真把键脱成 value 之前，先确认它不会被 `default=str` 洗成 `"<ContentAxis.NA: 'na'>"`：
    那份 JSON 的用途是「下一通拿来 diff」，改一个成员名会伪装成读数变了。
    """
    result = tier("answer-key", (record("q1", TaskVerdict.PASS),))
    payload = json.loads(json.dumps({"tiers": {"answer-key": report.json_row(result)}}))
    cell = payload["tiers"]["answer-key"]
    assert cell["content_counts"] == {"hit": 0, "miss": 0, "na": 1}, cell["content_counts"]
    assert cell["records"][0]["content"] == "na"
    assert cell["verdict_counts"] == {"pass": 1}


def test_the_rows_print_a_content_column_that_is_not_the_verdict() -> None:
    """窄表**另立一列**印内容轴，且不许与判定列同格同数。

    并进去的最省写法是把 `hit` 直接印在 verdict 那一格里——那张表从此看不出
    「判定通过而正文没说出那个数」，而那一格正是 §9 第三条要人看见的分叉。
    所以这一发同时断：表头有「内容」这一列、逐题格印的是轴值而不是判定值。
    """
    from kb.evaluation.agent_tasks import ContentAxis

    hit = record("q1", TaskVerdict.MISSING_TOOL, content=ContentAxis.HIT)
    rows = report.render_rows(tier("answer-key", (hit,)))
    head, body = rows.splitlines()[0], rows.splitlines()[1]
    assert "内容" in head, head
    assert "hit" in body.split(), body
    assert "missing_tool" in body.split(), body  # 两列各自在场，没有互相顶替


def test_metrics_print_the_content_axis_as_an_orthogonal_line() -> None:
    """四指标那块要印内容轴，并**自己说破它不进完成率**。

    为什么不新立「指标 5」：任务书 §3 的对外契约就是四指标，把它升成一枚指标会被下一位
    拿去算进基线（而它的定义是「说出那些具名值了吗」，与通过/失败不是一个量纲）。
    印在指标 1 之下 + 那句「正交列」是最低调也最难被误用的位置。
    `na` 的含义也要印出来——否则 11 个 na 会被读成 11 次失败。
    """
    records = (
        record("q1", TaskVerdict.PASS),
        record("q2", TaskVerdict.PASS),
    )
    text = report.render_metrics(suite_metrics(records, task_count=2))
    assert "内容轴" in text, text
    assert "hit=0" in text and "miss=0" in text and "na=2" in text, text
    assert "不进" in text, text


# ------------------------------------------------------------------------ 树锚


class _Run:
    """假 `subprocess.run`：按命令返回预置的 (returncode, stdout)。"""

    def __init__(self, by_prefix: dict[str, tuple[int, bytes]]) -> None:
        self.by_prefix = by_prefix
        self.seen: list[list[str]] = []

    def __call__(self, cmd: list[str], **_kwargs: Any) -> Any:
        self.seen.append(cmd)
        code, out = self.by_prefix[" ".join(cmd[1:3])]
        return type("R", (), {"returncode": code, "stdout": out, "stderr": b""})()


def test_tree_anchor_marks_a_dirty_worktree() -> None:
    """未提交必须带 `+dirty`：本探针读的三枚文件里就有两枚在提交前跑过。

    只印 SHA 会让下一位复跑时对不上号，而那正是「带日期的读数要带树」这条规矩立项时的事故。
    """
    run = _Run(
        {
            "rev-parse --short": (0, b"abc1234\n"),
            "status --porcelain": (0, b" M src/kb/tools/agent_stub_world.py\n"),
        }
    )
    assert probe.tree_anchor(run=run) == "abc1234+dirty"


def test_tree_anchor_on_a_clean_tree_has_no_suffix() -> None:
    run = _Run({"rev-parse --short": (0, b"abc1234\n"), "status --porcelain": (0, b"")})
    assert probe.tree_anchor(run=run) == "abc1234"


def test_tree_anchor_degrades_instead_of_losing_the_reading() -> None:
    """git 不在（没装 / 不在仓里 / 超时）时交 `unknown` 而不是抛——读数比树锚重要。

    两发：命令失败（returncode≠0）与命令压根起不来（OSError）。只钉第一发会漏掉
    「没有 git 可执行文件」那一种，而那正是别的机器上复跑探针的第一种现场。
    """
    failing = _Run({"rev-parse --short": (128, b""), "status --porcelain": (128, b"")})
    assert probe.tree_anchor(run=failing) == "unknown"

    def boom(_cmd: list[str], **_kwargs: Any) -> Any:
        raise OSError("git: command not found")

    assert probe.tree_anchor(run=boom) == "unknown"


# ------------------------------------------------- 「量具侧只此一份桩」的源码判据

#: 替身世界的三枚桩件类名。`src/kb/tools/` 里出现第二份就是两份真值。
STUB_CLASS_NAMES = ("class StubModel", "class StubEmbedder", "class KeywordIndex")


def test_the_gauge_side_keeps_exactly_one_stub() -> None:
    """量具侧的桩只许住在 `agent_stub_world.py` 一份文件里。

    为什么用源码判据而不是行为判据：分叉的症状是「离线用例全绿而探针红」，那一刻
    两份桩已经各自演化了，比对行为只能告警而不能定位。按 AST 级文本点名**类定义**
    （不是 import、不是使用）才能真正挡住「又写了一份」。
    """
    tools_dir = Path(probe.__file__).parent
    offenders: dict[str, list[str]] = {}
    for path in sorted(tools_dir.glob("*.py")):
        if path.name == "agent_stub_world.py":
            continue
        text = path.read_text(encoding="utf-8")
        hits = [name for name in STUB_CLASS_NAMES if name in text]
        if hits:
            offenders[path.name] = hits
    assert offenders == {}, f"量具侧出现第二份桩：{offenders}"


def test_the_stub_world_is_imported_by_the_probe_not_duplicated() -> None:
    """反向对照：`agent_stub_world.py` 确实定义了那三枚（否则上一条恒绿）。

    少了这一发，「只此一份」的判据会在有人把类改名时**静默变绿**——那份判据就再也不看任何东西。
    """
    text = (Path(probe.__file__).parent / "agent_stub_world.py").read_text(encoding="utf-8")
    assert all(name in text for name in STUB_CLASS_NAMES)


def test_a_spoken_refusal_without_usage_is_a_reading_not_a_gauge_fault() -> None:
    """话术拒答那一族**不进自检红话**：图在生成之前就走了，压根没有模型调用。

    2026-12-23 格 30 的探针首通现量把它逼出来的：修掉 `or 0` 之后自检第一次响，
    而响的全是 `refusal` 结局那几行（替身档里 `tool-total-failure-refuses` 一类）。
    那一格是**正确读数**，把它判成量具坏了会让这条红话永久被忽略（红过三次就没人看），
    而下一次真的「开流却没记账」就混在里面一起被划掉。
    预期红位置：`check_usage_coverage` 仍按 `tasks_without_usage` 判时，红在第一句（它报了问题）。
    """
    from kb.evaluation.agent_tasks import TaskOutcome

    refused = (
        record("a", TaskVerdict.PASS),
        record("b", TaskVerdict.PASS, tokens=None, observed=TaskOutcome.REFUSAL),
    )
    assert integrity.check_usage_coverage((tier("answer-key", refused),)) == ()


def test_an_unaccounted_answer_without_usage_is_still_red() -> None:
    """分族不许把另一族也放掉：结局是「答上了」却没有 usage，就是记账断了。

    与上一发是相反的那一发（两发只留一发，实现怎么写都绿）。
    预期红位置：红话要点名「未记」那一族，而不是复述「缺 usage」这句总账。
    """
    from kb.evaluation.agent_tasks import TaskOutcome

    unaccounted = (
        record("a", TaskVerdict.PASS, tokens=None, observed=TaskOutcome.ANSWER),
        record("b", TaskVerdict.PASS, tokens=None, observed=TaskOutcome.REFUSAL),
    )
    problems = integrity.check_usage_coverage((tier("answer-key", unaccounted),))
    assert len(problems) == 1
    assert "未记" in problems[0]
    assert "话术拒答 1" in problems[0], "两族同时在场时要把另一族也说出来"


def test_the_metrics_line_prints_the_two_usage_families_apart() -> None:
    """表上那一行必须把两族分开印——总数相同而归属不同的两通不许同形（规矩 10）。

    「缺 usage 2」在 (拒答 2, 未记 0) 与 (拒答 0, 未记 2) 两通上必须长成两个样子，
    否则读者只能靠猜，而猜错的方向恰好是「该修量具」与「这本来就是话术拒答」两个相反处置。
    预期红位置：只印总数时，红在「未记」那一句。
    """
    from kb.evaluation.agent_tasks import TaskOutcome

    refused = (
        record("a", TaskVerdict.PASS),
        record("b", TaskVerdict.PASS, tokens=None, observed=TaskOutcome.REFUSAL),
    )
    text = report.render_metrics(suite_metrics(refused, task_count=2))
    assert "话术拒答 1" in text
    assert "未记 0" in text


# -------------------------------------- 格 36 搬走的三段：形状、打印、四问各归一家

#: 从探针搬出去的三族名字（键 = 新家，值 = 该住在里面的顶层名）。
#: 这份名单**刻意写死**而不是从各件的 `__all__` 推：`__all__` 是「对外露什么」，
#: 而这里要钉的是「定义在哪一件里」——把 `__all__` 改名就能绕过的判据没有牙。
MOVED_HOMES: dict[str, tuple[str, ...]] = {
    "agent_run_shapes": (
        "TIER_ORDER",
        "PASSING_VERDICTS",
        "TOOL_ONLY_VERDICTS",
        "EXPECTED_INJECTED_CODES",
        "observed_label",
        "UnmeasuredTask",
        "TierResult",
        "FixedResult",
    ),
    "agent_run_report": (
        "COLUMN_WIDTH",
        "render_rows",
        "records_as_rows",
        "result_row",
        "json_row",
        "render_metrics",
        "render_env_note",
        "render_tiers",
        "render_census",
        "render_problems",
    ),
    "agent_run_integrity": (
        "ARM_SPLIT_KEYS",
        "fixed_problems",
        "integrity_problems",
        "baseline_verdict",
        "check_judge_self_validation",
        "check_discrimination",
        "check_injection_codes",
        "check_usage_coverage",
        "render_compare",
        "render_holes",
        "arm_split",
        "repeat_conflicts",
    ),
}


def _gauge_source(module_file: str) -> str:
    return (Path(probe.__file__).parent / f"{module_file}.py").read_text(encoding="utf-8")


def _top_level_names(module_file: str) -> set[str]:
    """某件里**顶层定义**的名字（def / class / 模块级赋值），不含 import 进来的。

    为什么要区分：探针运行期 import 了 `baseline_verdict` 等名，所以 `hasattr(probe, ...)`
    恒真——那条只能挡「重新导出」，挡不住「又写了一份实现」。按 AST 认定义点才分得开两者。
    """
    tree = ast.parse(_gauge_source(module_file))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def test_the_moved_gauge_names_are_not_redefined_in_the_probe() -> None:
    """搬走之后，探针里不许再有任何一段**重新定义**那些名字。

    这是 2026-12-23 格 34 那条「旧名要么钉不在场要么明写是转发」的第二刀版：格 34 只能
    用 `assert not hasattr(probe, "arm_split")`，因为 `render_compare` 被探针自用 import 了。
    本格搬出三族之后探针仍 import 其中多数，所以判据下沉到**定义点**——两处在两处入口读起来
    像两处真值，而分叉方向是「离线绿而探针红」（与「量具侧只此一份桩」同族）。
    """
    defined = _top_level_names("probe_agent_tasks")
    leftover = {name for names in MOVED_HOMES.values() for name in names} & defined
    assert leftover == set(), f"探针里仍有一份实现：{sorted(leftover)}"


def test_each_moved_name_is_actually_defined_in_its_declared_home() -> None:
    """反向对照：名单里每一枚确实住在点名的那件里（否则上一条恒绿）。

    少了这一发，「不在探针里」这条判据会在有人把名字再搬走（或改名）时**静默变绿**——
    与 `test_the_stub_world_is_imported_by_the_probe_not_duplicated` 同一写法。
    """
    for module_file, names in MOVED_HOMES.items():
        defined = _top_level_names(module_file)
        missing = set(names) - defined
        assert missing == set(), f"{module_file} 里缺 {sorted(missing)}"


def test_the_gauge_modules_import_in_one_direction() -> None:
    """四枚量具件只许单向引：`shapes` 是叶子，`report` 与 `integrity` 各自只引它，`probe` 引三者。

    方向是硬的不是审美：格 34 的代价（`_arm_name` 只能用 `getattr` 而不是 `isinstance`）
    就来自「形状住在入口件里」——探针运行期 import 判定件，判定件若再运行期 import 探针就成环，
    只能 `TYPE_CHECKING`，而那样的形状判据在「有人给 `FixedResult` 补一枚假 `tier`」时静默拿错臂名。
    本格把环从形状侧解开（三枚值对象下沉成叶子），所以必须**同时**挡住引回去的那一条路。

    射程只有这四枚量具件之间：同目录的 `agent_stub_world.py` 与 `launch_env.py` 不在此列，
    各自的理由写在被引那件的 docstring 里。**这一发是当场量到自己才收窄的**——第一版按
    「同目录全部」扫，`agent_run_shapes` 立刻被它自己引的世界件（只为 `TIER_CHOICES`）判红。
    """
    edges = {
        "agent_run_shapes": set(),
        "agent_run_report": {"agent_run_shapes"},
        "agent_run_integrity": {"agent_run_shapes"},
        "probe_agent_tasks": {"agent_run_report", "agent_run_shapes", "agent_run_integrity"},
    }
    family = set(edges)
    for module_file, allowed in edges.items():
        tree = ast.parse(_gauge_source(module_file))
        imported = {
            node.module.rsplit(".", 1)[-1]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module and "kb.tools" in node.module
        }
        over = (imported & family) - allowed
        assert over == set(), f"{module_file} 反向引了 {sorted(over)}，允许的是 {sorted(allowed)}"
