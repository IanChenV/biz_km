"""upstream 档的 `--repeat>1`：从**硬拦**改成**显式授权 + 事前申报成本**（未裁项②）。

被收的那格债（`docs/progress/p8-round3.md` 格 34 §7 ④ 起一路承接）原话是「真上游重复跑的方差归因
另有一问」，而它其实**不缺判据**——`agent_run_integrity.repeat_conflicts` 把「同题两通判定不同」
钉进完整性那一族，与四问共退 1 而逐题点名、既不重跑也不作废。也就是说硬拦拦掉的不是「会算错的数」，
而是「一次要花人的钱」。真正的裁决点因此是**成本由谁申报**，而不是这一格该不该存在。

改后的形状沿用 `PROBE_USE_DOTENV=1` 立起来的那条纪律（**开一条显式通路，而门本身不许动**）：

- 未带 `--allow-upstream-repeat` → 在 stderr 印一段预计成本申报（五行）并退 2，且**一分钱不花**；
- 带了 → 放行，按正常跑序走（缺 key 仍退 2，只是成因换成凭据那一格）。

三档锚：拦截档要能证明它**没碰世界**（假 `open_world` 一被调用就抛，于是「没建库、没造客户端、
没触网」是可断的而不是推的）；放行档要能证明它**过了那枚拦截而失败发生在别处**；
另有一档正向对照——桩档的 `--repeat>1` 一直是合法的（那是可复现性那一问的唯一兑现方），
新门不许把它一起拦掉。

零网络、零凭据：本文件所有用例都停在「构造客户端之前」或「跑第一题之前」。
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from types import MappingProxyType

import pytest

from kb.core.config import Settings
from kb.evaluation.agent_tasks import AGENT_TASKS
from kb.tools import launch_env
from kb.tools import probe_agent_tasks as probe
from kb.tools.agent_stub_world import UPSTREAM_TIER, World

#: 授权旗标在话术里必须自陈的名字。**刻意不 import `probe.UPSTREAM_REPEAT_FLAG`**：这是一枚正对照
#: ——改了源码侧的名字而话术仍教旧名，本文件的 `FLAG in captured.err` 必须当场红；若引同一个名，
#: 两边一起改就恒绿。它同时收在本地一枚常数里，是为了「本文件内改一次就够」而不是散在各条断言。
FLAG = "--allow-upstream-repeat"


def _refuse_world(monkeypatch: pytest.MonkeyPatch, calls: list[int]) -> None:
    """把 `open_world` 换成「记一次数然后炸」——**这一发就是「没触网」的载体**。

    为什么断这一格而不是断「有没有 socket」：`open_world()` 是本件里唯一建库、唯一构造 Settings、
    唯一通往 `upstream_clients` 的入口。它一次都没被调用，后面三件事就都不可能发生；
    这条断言与宿主机器上有没有网络栈无关（比 mock socket 稳）。
    """

    def _explode(**_overrides: object) -> tuple[World, Settings]:
        calls.append(1)
        raise AssertionError("拦截档不该走到 open_world（建库、造客户端、烧钱都排在这之后）")

    monkeypatch.setattr(probe, "open_world", _explode)


def _spy_world(monkeypatch: pytest.MonkeyPatch, calls: list[int]) -> None:
    """放行档要的是「真的建了世界」，但仍不许造真客户端——那一格由缺 key 的门接住。"""
    real = probe.open_world

    def _spy(**overrides: object) -> tuple[World, Settings]:
        calls.append(1)
        return real(**overrides)

    monkeypatch.setattr(probe, "open_world", _spy)


def _without_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """把 `launch_env` 的启动快照认成**摘掉 key 之后**的环境（那是它自己留的测试缝）。

    `pymilvus` 在 import 期已经把宿主 `.env` 灌进 `os.environ`；只 `delenv` 而不改快照，
    这道门在 pytest 里响的方式就和真 CLI 上不一样（同族读数见 `kb/tools/launch_env.py` 第 2 条）。
    """
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.setattr(launch_env, "LAUNCH_ENV", MappingProxyType(dict(os.environ)))


def test_the_flag_is_declared_and_says_it_burns_upstream() -> None:
    """旗标名与话术要**自陈**「这会真打上游、多烧一次」——它不能读起来像个无害的开关。

    话术里缺了「烧」，下一位就会把它当默认值抄进处方——那正是这笔预算要挡的人为形状。
    """
    text = probe.build_parser().format_help()
    # 先摊平再断中文：argparse 按终端宽度折行，而中文没有可断的空格时会被**从词中间劈开**
    # （`--tiers` 那一行今天就是这么折的），直接断子串会让这发取决于 COLUMNS 而不是措辞。
    flat = "".join(text.split())
    assert FLAG in flat, text
    assert "多烧一遍" in flat, text
    assert "--repeat" in flat, "选项表里找不到 --repeat 那一行"


def test_the_upstream_repeat_is_refused_without_the_flag_and_costs_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """未授权 → 退 2、申报预计成本、且**一次世界都不建**。

    预计成本必须写成**估算**而不是账单（规矩 18：token 是估算不是计费口径）。这里断的是
    「话术里同时出现了量级与『估算』」，**不断具体数字**——数字会随语料与账号改价变旧，
    把它钉成字面量就是把一条口径换成一份会过期的读数。

    key 在场与不在场都必须拦：这一判排在凭据判定之前，所以它与账号状态无关——也正因如此
    它才是「不烧钱就拒」而不是「没 key 才拒」。
    """
    for key in (None, "not-a-real-key-for-this-offline-test"):
        calls: list[int] = []
        _refuse_world(monkeypatch, calls)
        if key is None:
            _without_key(monkeypatch)
        else:
            monkeypatch.setenv("DASHSCOPE_API_KEY", key)
            monkeypatch.setattr(launch_env, "LAUNCH_ENV", MappingProxyType(dict(os.environ)))
        code = probe.main(["--tiers", UPSTREAM_TIER, "--repeat", "2"])
        captured = capsys.readouterr()
        assert code == 2, f"key={key!r} 实得 {code}；err：{captured.err[:200]}"
        assert FLAG in captured.err, "拦截要给出怎么放开，否则下一位只会去把门拆了"
        assert "预计成本" in captured.err and "token" in captured.err, captured.err[:300]
        assert "估算" in captured.err, "申报必须自陈是估算而不是账单"
        assert not calls, "拦截档不该建世界"
        assert "agent 任务面基线" not in captured.out, "退 2 那一跑不许印表头"


def test_an_authorized_upstream_repeat_gets_past_the_gate_and_fails_on_the_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """放行档：过了那枚拦截，**失败发生在别处**（这里是缺 key 那一格，仍退 2 但换了话术）。

    这一发钉的是「门只挪开了它该挪开的那一格」。在拦截档上退 2 与在凭据门上退 2 是两句不同的话
    （规矩 10），所以断言看的是**话术换了**加**世界建了**，不是只看退码——只看退码的话，
    「压根没拦」与「拦在别处」在两枚 2 上逐字同形。
    """
    calls: list[int] = []
    _spy_world(monkeypatch, calls)
    _without_key(monkeypatch)
    code = probe.main(["--tiers", UPSTREAM_TIER, "--repeat", "2", FLAG])
    captured = capsys.readouterr()
    assert code == 2, f"实得 {code}；err：{captured.err[:200]}"
    assert calls == [1], "放行档必须已经建好世界，否则它并没有过那道拦截"
    assert "DASHSCOPE_API_KEY" in captured.err, captured.err[:300]
    assert "预计成本" not in captured.err, "放行之后不该再念申报那一行"


def test_the_parser_refuses_abbreviated_flags_so_the_shell_scan_covers_the_grammar(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """**外壳那两枚 `case` 扫描的语法必须等于 parser 的语法**（2026-12-24 审查抓到的一格）。

    外壳按字面量认 `-h|--help` 与 `--json`，而 argparse **默认接受无歧义前缀缩写**——于是
    `--jso` 是一枚合法旗标：探针真出 JSON（真上游、自检全过、退 0），外壳仍按**表格**判据复核，
    `VERDICT` 不在场 → 落「表没印出来 = 量具或环境的问题」并翻 2。那是本文件立档要防的
    **假警报**（代价 = 人重跑一遍、多烧一次配额），而它由「两处各认一套旗标语法」长出。

    修法选「钉死语法」而不是「追随语法」：把全部前缀列进 shell 的 `case` 会随每枚新长选项腐烂，
    而 `allow_abbrev=False` 让「字面量扫描 = 合法旗标集」成为可断的等式。
    这一发就是那枚等式的**前提锚**：缩写必须是无效旗标（argparse 无效旗标退 2）。
    """
    for abbrev in ("--jso", "--js", "--compa"):
        with pytest.raises(SystemExit) as info:
            probe.build_parser().parse_args([abbrev])
        assert info.value.code == 2, f"缩写 {abbrev} 被 parser 收下了（外壳的 case 认不出它）"
        assert "unrecognized" in capsys.readouterr().err.lower()
    # 正向对照：全名照旧合法，否则上面那发只是「parser 坏了」而不是「缩写被关掉了」
    parsed = probe.build_parser().parse_args(["--json", "--compare-fixed"])
    assert parsed.json is True and parsed.compare_fixed is True


def test_the_gate_stays_quiet_on_stub_tiers(capsys: pytest.CaptureFixture[str]) -> None:
    """桩档的 `--repeat>1` 一直是合法的——新门不许把它一起拦掉。

    它是可复现性那一问的唯一兑现方（替身档两遍必须逐字同数）。拦掉它等于把那条自检
    从「能跑」改成「跑不动」，比原来的硬拦更坏。
    窄集（`--only` 一道题）只为省时间：窄集按既有裁决退 1，本发断的是**没退 2、没念授权话术**。
    """
    code = probe.main(["--tiers", "answer-key", "--only", AGENT_TASKS[0].key, "--repeat", "2"])
    captured = capsys.readouterr()
    assert code != 2, f"桩档的 --repeat 被拦了：{captured.err[:200]}"
    assert FLAG not in captured.err, captured.err[:200]
    assert "每档跑 2 遍" in captured.out, "表头申报了遍数——这条既有锚串不许顺手改"


def test_the_estimate_is_carried_on_named_constants_not_inline_literals() -> None:
    """预计成本的量级必须是**具名常数**：它同时被话术与本文件的断言引到。

    钉这一格的坏法很具体：常数一旦内联进 f-string，下一位改成本口径就要改两处而只会改一处，
    于是申报的那一行与实际花费分叉——那是「留痕不许静默」在成本上的同族。
    """
    values: Mapping[str, int] = {
        name: value
        for name, value in vars(probe).items()
        if name.startswith("UPSTREAM_") and "_EST" in name
    }
    assert values, "预计成本的常数被改名或删掉了"
    assert all(isinstance(value, int) and value > 0 for value in values.values()), values
    # 两臂之和 = 一遍的总额，否则申报的那一行内部就不自洽（agent + fixed 应当能加回 RUN）
    assert (
        values["UPSTREAM_AGENT_PASS_EST_TOKENS"] + values["UPSTREAM_FIXED_PASS_EST_TOKENS"]
        == (values["UPSTREAM_RUN_EST_TOKENS"])
    )
    # **上面那些只证常数自洽，不证话术引用了它**（2026-12-24 审查补的一格）：把旧数内联回 f-string
    # 而留着常数定义，本文件其余断言只看「预计成本 / token / 估算」字样，全部照绿——恰好是这一发
    # 声称要挡的那格分叉。补的这两行引的是**符号**而不是字面量，故与「不钉具体数」的口径不冲突。
    message = probe._refuse_an_upstream_repeat_without_authorization(2)
    assert str(values["UPSTREAM_RUN_EST_TOKENS"]) in message, "申报的那一行不再走常数"
    assert str(values["UPSTREAM_AGENT_PASS_EST_TOKENS"]) in message, message
