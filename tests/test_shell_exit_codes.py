"""人跑外壳 `scripts/probe_agent_real.sh` 的**退码分派**闸（2026-12-24 收在册未裁项①）。

为什么这族今天才有闸：全仓此前**零用例**断过外壳退码，唯一摸到这个文件的
`tests/test_shell_quote_shapes.py` 只做静态文本扫（两形状）——**它读的是字面，不读行为**，
把那一支的退码改错，那一片用例逐字不红。本格把「外壳的失败提示必须单独跑一遍失败档」
（`docs/progress/p8-round3.md` 格 38 §6 第 3 条立的判据）从口径换成有载体的闸。

三族坏法各一枚锚：

1. **合法出口被念成量具坏了**：`--help` / `--json` 两枚出口都**印不出** `VERDICT`
   （argparse 在 `main` 首句就 `SystemExit(0)`；`--json` 的 `return` 排在 `render_tiers` 之前），
   于是它们落进「表没印出来」那一支。`--help` 还额外撞在凭据门上——读一眼怎么用不该要凭据。
   → 两枚出口各自摘出射程，`--json` 换成 JSON 里在册的键复核。
2. **量具坏了交出成功码**：那一支原本**不改退码**，于是「探针退 0 而压根没印表」以 0 交回；
   真 traceback 时 python 交 1，原样透出，于是「量具崩了」读起来像「跑成了但某问未成立」。
   → 裁成 **2**（2 = 这一通没量到东西，与三态语义对齐；1 = 跑成了但有问未成立）。
3. **翻码漏到别的支**：「表印全了而档位段掉了」仍须是 1 而不是 2（那是**跑成了**而表不配叫基线）。
   → 各支的码分别钉，含正向对照（表印全且声明了真上游档 → 原码不动）。

2026-12-24 审查又补两格（同一文件的第 4、5 族，都是「归因串支」）：

4. **`tee` 写不进去被念成「量具坏了」**：`PIPESTATUS[0]` 之外还得取 `[1]`，且**两句必须写在同一句
   赋值里**——分开写第二枚就是 unbound variable（本批现量自抓，见脚本里那段注释）。
5. **合法出口留下了落盘件**：help 那一支注释承诺「不写 OUT」，就得有一发断那个文件**不存在**。

2026-12-24 runner 上又补第 6 族（同一文件两发，见 `FAKE_TEE`）：

6. **判据与分派认了某一家 `tee` 的措辞**：本机 BSD tee 与 GNU tee 都报 `tee: <路径>: <errno 措辞>`，
   而 runner 那一枚报 `<路径>: … (os error 2)`——**没有程序名前缀**。写在这儿的第一版断言认了前缀，
   于是「本机 16 发全绿、runner 独红」。修法分两层：判据换成不认程序名的形状（数行数 + 次序 +
   点名路径），**并**补一发用假 tee 把 runner 那一种钉成常载体闸——否则这一族在下一次换机器时
   还会以同样形状重长。那一发的 teeth 只落在它自己身上（真 tee 带前缀，其余各发逐字绿）。

**所有用例零网络、零凭据**：真探针不被 spawn——外壳的调用式本来就留着 `UV=${UV:-uv}` 这枚缝，
这里递一枚假 uv（把预置正文打到 stdout、按预置码退出）。假件交回的那些「表」是从**真探针的产物**
上取的形状（下面 `test_help_never_reaches_the_verdict_line` 与
`test_the_json_exit_carries_the_registered_keys_and_no_verdict_line` 两发前提锚钉的就是这件事），
否则替身就成了小说。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from kb.evaluation.agent_tasks import AGENT_TASKS
from kb.tools import probe_agent_tasks as probe

REPO = Path(__file__).resolve().parents[1]
SHELL = REPO / "scripts" / "probe_agent_real.sh"

#: 假 uv。外壳写的是 `"$UV" run python -m kb.tools.probe_agent_tasks …`，本件只关心**外壳**
#: 怎么分派退码，不关心探针里发生什么，所以整段调用一律折解成「把预置正文打到 stdout、
#: 按预置码退出」，并把 argv 落盘供断言（help 那两发要证的正是「调用式仍到了探针」）。
FAKE_UV = """#!/usr/bin/env bash
printf '%s\\n' "$@" > "$FAKE_ARGV"
cat "$FAKE_BODY"
exit "$FAKE_CODE"
"""

# --- 三种正文，全部取自真探针的产物形状（见模块 docstring 末段） ---

#: 表格出口跑成且**声明了**真上游档：外壳不该插手。
TABLE_WITH_UPSTREAM = (
    "agent 任务面基线（树锚 abc1234）\n"
    "档位：answer-key / upstream（其中 upstream 走**真模型上游、按题计费**）\n"
    "VERDICT\n四条自检全过：这张表配叫基线。\n"
)
#: 表格出口跑成但档位段掉了：那是「跑成了而表不配叫基线」，翻 1 而**不是** 2。
TABLE_WITHOUT_UPSTREAM = (
    "agent 任务面基线（树锚 abc1234）\n"
    "档位：answer-key / keyword（全是桩档，**零真调用**）\n"
    "VERDICT\n四条自检全过：这张表配叫基线。\n"
)
#: 量具自己崩了（真 CLI 上现量过的形状：混合档那通 RuntimeError）。
NO_TABLE = (
    "Traceback (most recent call last):\n"
    '  File "<frozen runpy>", line 198, in _get_module_details\n'
    "RuntimeError: upstream 档的 agent 臂没拿到真客户端\n"
)


def _run_shell(
    tmp_path: Path,
    argv: Sequence[str],
    *,
    body: str,
    probe_code: int,
    key: str | None = None,
    out: str | None = None,
    path_prefix: str | None = None,
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """跑一遍外壳，交回 `(结果, 假 uv 记下 argv 的那个文件)`。

    `out` 是留给「落盘失败」那一发的缝：递一个指到不存在目录的路径，`tee` 就会自己退非零。

    `path_prefix` 是**同一条缝的第二档**：把一枚目录顶到 PATH 最前面，好让外壳那一句 `tee`
    解析到用例现造的那枚假件（见 `FAKE_TEE`）。外壳调的是裸名 `tee`，所以这是唯一不碰脚本
    就能换实现的缝——**它的用途不是省事而是可移植**：真 `tee` 的报错措辞按机器而变，
    把「runner 那一种」钉成用例就只能自己造一枚。

    `PROBE_USE_DOTENV` 与宿主环境里那枚真 key **一律摘掉**：本件测的是分派逻辑，
    而「宿主机上有没有一份 `.env`」恰好是它要屏蔽掉的那一格（`launch_env` 那节口径的同族）。
    """
    fake = tmp_path / "fake-uv.sh"
    fake.write_text(FAKE_UV, encoding="utf-8")
    fake.chmod(0o755)
    body_file = tmp_path / "probe-body.txt"
    body_file.write_text(body, encoding="utf-8")
    argv_file = tmp_path / "fake-uv-argv.txt"
    env: dict[str, str] = {
        name: value
        for name, value in os.environ.items()
        if name not in ("PROBE_USE_DOTENV", "DASHSCOPE_API_KEY")
    }
    env.update(
        {
            "UV": str(fake),
            "OUT": out if out is not None else str(tmp_path / "shell-out.txt"),
            "FAKE_ARGV": str(argv_file),
            "FAKE_BODY": str(body_file),
            "FAKE_CODE": str(probe_code),
        }
    )
    if path_prefix is not None:
        env["PATH"] = f"{path_prefix}{os.pathsep}{env['PATH']}"
    if key is not None:
        env["DASHSCOPE_API_KEY"] = key
    proc = subprocess.run(
        ["bash", str(SHELL), *argv],
        capture_output=True,
        text=True,
        env=env,
        cwd=REPO,
        timeout=60,
        check=False,
    )
    return proc, argv_file


def _argv_of(argv_file: Path) -> list[str]:
    assert argv_file.exists(), "假 uv 没被调用——外壳压根没走到探针那一步"
    return argv_file.read_text(encoding="utf-8").splitlines()


# ------------------------------------------------ 前提锚：两枚合法出口确实印不出表


def test_help_never_reaches_the_verdict_line(capsys: pytest.CaptureFixture[str]) -> None:
    """`--help` 结构上走不到印 VERDICT 那一句——这是「必须摘出射程」的**前提**而不是修辞。

    没有这一发，下一位会把外壳那一支改成「help 也要有表」，或干脆把摘出射程的那段当冗余删掉。
    argparse 在 `main` 的第一句（`build_parser().parse_args()`）里打帮助并 `SystemExit(0)`，
    连世界都不建：**退 0 而 stdout 里没有 VERDICT** 是必然，不是某一次的读数。
    """
    with pytest.raises(SystemExit) as info:
        probe.main(["--help"])
    captured = capsys.readouterr()
    assert info.value.code == 0
    assert "usage" in captured.out.lower()
    assert "VERDICT" not in captured.out
    # 帮助里也没有那枚中文锚串：外壳按它判「档位段有没有掉」，help 同样过不了那道判据
    assert "按题计费" not in captured.out


def test_the_json_exit_carries_the_registered_keys_and_no_verdict_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`--json` 出口的在册键名**现量**在此（外壳那一支的判据引的就是这几枚字面量）。

    刻意不把键名抄进外壳的注释了事：这发一红就说明探针的 JSON 体改了形而外壳还在按旧键复核——
    那正是「表印出来了而复核说没印」的假警报形状（与「按题计费」那枚锚串同族，
    见 `src/kb/tools/agent_run_report.py` 的 `render_tiers`）。
    """
    code = probe.main(["--tiers", "answer-key", "--only", AGENT_TASKS[0].key, "--json"])
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert "VERDICT" not in captured.out, "JSON 出口里若出现了 VERDICT，那两枚键判据就白写了"
    assert code == 1  # 窄集按既有裁决退 1（它没答四问）；本发要的是键集不是码
    # 这六枚**无条件**在场（`fixed` 只在开对照臂时多出来，故不进在册名单）
    assert set(payload) == {
        "tree",
        "narrow",
        "upstream_measured",
        "env_injected_keys",
        "tiers",
        "problems",
    }, sorted(payload)
    # 两枚判据各断一头：键在 = 表成形；值 = 这一跑有没有点真上游档
    assert '"upstream_measured":' in captured.out
    assert '"upstream_measured": true' not in captured.out


# ------------------------------------ 未裁项① 第一刀：help 在凭据门与 spawn 之前摘出射程


def test_help_is_passed_through_and_needs_no_credentials(tmp_path: Path) -> None:
    """`--help` 必须在**凭据门之前**透传，且不得收到一句「量具或环境的问题」。

    改前现量的形状：无 key 的机器上它退 2 并念一长段凭据话术；即便有 key，也是退 0 外加一句
    假警报（「表没印出来 = 量具或环境的问题」）。读一眼怎么用既不该要凭据，也不该被当故障报。
    """
    proc, argv_file = _run_shell(
        tmp_path,
        ["--help"],
        body="usage: probe_agent_tasks [-h] [--tiers TIERS] ...\n",
        probe_code=0,
    )
    assert proc.returncode == 0, f"实得 {proc.returncode}；stderr：{proc.stderr}"
    assert "usage: probe_agent_tasks" in proc.stdout
    assert "--help" in _argv_of(argv_file)
    combined = proc.stdout + proc.stderr
    assert "表没印出来" not in combined, combined
    # 只看**外壳自己的声音**：真探针的帮助文本本来就要提 `--tiers upstream` 需要那枚键
    # （现量 2026-12-24：`env -u DASHSCOPE_API_KEY bash scripts/probe_agent_real.sh --help`
    # 在 stdout 里出现该字样一次，正是那句），拿 stdout 一起断会把合法说明读成撞门。
    assert "DASHSCOPE_API_KEY" not in proc.stderr, "help 不该把凭据门撞上去"
    # 注释承诺了「既不 source .env、不判 key、**也不写 OUT**」——承诺了的形状就得有一发钉住它。
    # 格 31 §15 现量过一份 347 字节的 `.txt`：它长得像一次读数，装的其实是脚本的报错。
    assert not (tmp_path / "shell-out.txt").exists(), "help 出口不该留下长得像读数的落盘件"


def test_help_passthrough_keeps_whatever_code_the_probe_returned(tmp_path: Path) -> None:
    """透传就是透传：**不许**把 help 那一支折成任何固定码。

    取 3 而不是 0/1/2，正是为了区分「透传」与「写死成功」——后者会把 argparse 自己那枚
    「无效旗标退 2」在这里洗成 0，而外壳的承诺是原样交回。
    """
    proc, _ = _run_shell(tmp_path, ["-h"], body="usage: …\n", probe_code=3)
    assert proc.returncode == 3, f"实得 {proc.returncode}；stderr：{proc.stderr}"


# ------------------------------------ 未裁项① 第二刀：量具坏了翻 2


def test_a_zero_exit_without_a_table_is_recoded_to_two(tmp_path: Path) -> None:
    """「退 0 而压根没印表」以 0 交回是原在册那格债——这里裁成 2。

    裁决写死成一条不变量：**非 help / 非 json 出口时，退 0 必带 VERDICT**，否则这一通没量到东西。
    两档输入同一结论（探针退 0 却没印表 / 退 1 却是 traceback），因为「崩在哪」不是分派依据，
    「有没有读数」才是。
    """
    for probe_code in (0, 1):
        proc, _ = _run_shell(
            tmp_path, [], body=NO_TABLE, probe_code=probe_code, key="offline-fake-key"
        )
        assert proc.returncode == 2, f"探针原码 {probe_code} 时外壳交回 {proc.returncode}"
        assert "量具" in proc.stderr, proc.stderr


def test_a_broken_gauge_names_the_probes_own_code_on_stderr(tmp_path: Path) -> None:
    """翻码不许把原码洗掉（规矩 10：两格成因不许互相顶替）。

    原码 1 与翻出来的 2 是两句不同的话，而读者要能从 stderr 上同时看到它们——只剩「退 2」
    就会把「量具崩了」与「key 没取到」折成一格，而那两格的修法完全不同。
    """
    proc, _ = _run_shell(tmp_path, [], body=NO_TABLE, probe_code=1, key="offline-fake-key")
    tail = proc.stderr.split("表没印出来")[1]
    assert "1" in tail, proc.stderr
    assert "traceback" in tail.lower()


# ------------------------------------ 未裁项① 第一刀的 json 半边：判据换成在册键


def test_json_mode_is_judged_on_the_registered_json_key(tmp_path: Path) -> None:
    """`--json` 出口里没有 VERDICT 是**合法**的：复核要看 `"upstream_measured"` 这枚在册键。

    真烧了钱、自检全过的一张表经外壳同样不该被念成「量具或环境的问题」——那是本枚未裁项
    最贵的一格（误报的代价是人重跑一遍，多烧一次配额，与「按题计费」那格同族）。
    """
    body = json.dumps({"tree": "abc1234", "narrow": False, "upstream_measured": True}, indent=2)
    proc, argv_file = _run_shell(
        tmp_path, ["--json"], body=body, probe_code=0, key="offline-fake-key"
    )
    assert proc.returncode == 0, f"实得 {proc.returncode}；stderr：{proc.stderr}"
    assert "表没印出来" not in proc.stderr, proc.stderr
    assert json.loads(proc.stdout)["upstream_measured"] is True, "正文必须原样透出去给人抄"
    assert "--json" in _argv_of(argv_file)


def test_json_mode_still_catches_a_missing_upstream_claim(tmp_path: Path) -> None:
    """摘出射程不等于关掉复核：JSON 说 `upstream_measured: false` 时仍要翻 1。

    这一发挡的是最省事的错修法——「看到 `--json` 就整支跳过」。两问分开才分得开
    「表没成形」（2）与「表成形而档位段掉了」（1）。
    """
    body = json.dumps({"tree": "abc1234", "narrow": False, "upstream_measured": False}, indent=2)
    proc, _ = _run_shell(tmp_path, ["--json"], body=body, probe_code=0, key="offline-fake-key")
    assert proc.returncode == 1, f"实得 {proc.returncode}；stderr：{proc.stderr}"
    # 同文件其余各发都带话术断言，唯独这发曾是裸码：只钉码就不分「从哪一支翻出来的 1」，
    # 而「表没成形」也会交 1（改判前它是 0 那格债）——归属必须写在话术里（规矩 10）。
    assert "upstream_measured" in proc.stderr, proc.stderr
    assert "档位段" in proc.stderr, proc.stderr


def test_json_mode_still_catches_a_broken_gauge(tmp_path: Path) -> None:
    """`--json` 那一支也不能把 traceback 放过去：在册键不在 = 量具坏了，仍退 2。"""
    proc, _ = _run_shell(tmp_path, ["--json"], body=NO_TABLE, probe_code=1, key="offline-fake-key")
    assert proc.returncode == 2, f"实得 {proc.returncode}；stderr：{proc.stderr}"
    assert "量具" in proc.stderr, proc.stderr


# ------------------------------------ 正向对照：翻码不许漏到另外两支


def test_a_table_that_declared_the_real_tier_keeps_its_own_code(tmp_path: Path) -> None:
    """表印全且声明了真上游档 → 外壳一字不改探针的码（0 与 1 各一档）。

    没有这一发，「退 0 必带 VERDICT」会被实现成「只要带 VERDICT 就强制 0」，
    把自检未过那一次（退 1）悄悄洗成成功——那比原来的债更坏。
    """
    for probe_code in (0, 1):
        proc, _ = _run_shell(
            tmp_path,
            [],
            body=TABLE_WITH_UPSTREAM,
            probe_code=probe_code,
            key="offline-fake-key",
        )
        assert proc.returncode == probe_code, f"实得 {proc.returncode}；stderr：{proc.stderr}"


def test_a_table_without_the_upstream_claim_is_recoded_to_one(tmp_path: Path) -> None:
    """档位段掉了 → 翻 1（**不是** 2）：表跑成了，只是不配叫基线。

    这一支是既有行为，此前零载体。它与上一支的分别就是规矩 10 说的那件事：
    「没跑成」与「跑成了而这张表不算」不许共用一枚码。
    """
    proc, _ = _run_shell(
        tmp_path, [], body=TABLE_WITHOUT_UPSTREAM, probe_code=0, key="offline-fake-key"
    )
    assert proc.returncode == 1, f"实得 {proc.returncode}；stderr：{proc.stderr}"
    assert "按题计费" in proc.stderr, proc.stderr


def test_an_exit_two_from_the_probe_stays_attributed_to_the_probe(tmp_path: Path) -> None:
    """探针自己退 2 时，外壳只印归因给探针的话，**不**改判成「表没印出来」。

    次序是有意义的：`CODE -eq 2` 排在最前，否则一次「缺 key / 上游整体失败」会被下一支
    念成量具坏了（两格成因互顶，正是格 38 §6 记下的那发顶码）。
    """
    proc, _ = _run_shell(
        tmp_path,
        [],
        body="upstream 档需要 DASHSCOPE_API_KEY…\n",
        probe_code=2,
        key="offline-fake-key",
    )
    assert proc.returncode == 2
    assert "表没印出来" not in proc.stderr, proc.stderr


# ------------------------------------ 2026-12-24 审查补的两格：归因不许串支


def test_a_failed_write_is_attributed_to_the_output_path_not_the_gauge(tmp_path: Path) -> None:
    """`tee` 写不进去时**不得**被下一支念成「量具坏了」，而要点名 OUT。

    改前的形状：`CODE=${PIPESTATUS[0]}` 只看探针，落盘失败不判；随后 grep 读空/读不到文件 →
    「表没印出来 = 量具或环境的问题」。那一句里「环境」虽然在场，却与「上面是 traceback」
    **共用一支**，而处置人不同（一个查目录权限、一个查量具）——按规矩 10 这是两格成因共一句。
    探针交 0 而 tee 交非零是**刻意选的**：这样这一发的红只可能来自落盘那一支，而不是撞在
    `CODE -eq 2` 的优先次序上（次序本身是裁决：探针自己的话最可信，故它排在最前）。
    """
    dead_dir = tmp_path / "no-such-dir"
    proc, _ = _run_shell(
        tmp_path,
        [],
        body=TABLE_WITH_UPSTREAM,
        probe_code=0,
        key="offline-fake-key",
        out=str(dead_dir / "x.txt"),
    )
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 2, f"实得 {proc.returncode}；stderr：{proc.stderr}"
    assert "落盘" in combined, combined
    assert str(dead_dir) in combined, "话术要点名是哪条路径写不进去，否则下一位去查量具"
    assert "表没印出来" not in combined, combined
    assert "档位段" not in combined, combined


#: 那句 OS 报错的公共部分。刻意只取 `strerror` 那截而**不含任何程序名前缀**：
#: 前缀在两家实现上不一样（本机 BSD tee / GNU tee 是 `tee: …`，而 runner 那一枚不带前缀、
#: 末尾还多 `(os error 2)`）；errno 的措辞是 libc 那一层给的，两边逐字相同。
OS_COMPLAINT = "No such file or directory"


def test_the_judgement_itself_stays_quiet_when_the_file_is_not_there(tmp_path: Path) -> None:
    """四枚 grep 带 `-s`：**判据**不许在落盘失败之外再补一句同形报错。

    这一发第一版写的是「stderr 里不许出现 `No such file or directory`」，跑回来发现**它自己错了**：
    那句 OS 报错是 `tee` 说的，而它恰好点名了写不进去的路径——它是要留的，不是噪声
    （**红在断言写歪而不是坏行为上**，全局规矩 24 那条 RED 不检验自洽性的同族，
    我这次是在 GREEN 档上现量的）。

    **第二版把判据钉在 `tee: ` 这个前缀上，在 runner 上红了**（run `51568395371`，
    同一棵树本机那 16 发全绿）：BSD tee 与 GNU tee 都报 `tee: <路径>: <errno 措辞>`，
    而 runner 那一通报的是 `<路径>: No such file or directory (os error 2)`——**没有前缀**。
    于是「tee 确实说了」被判成「tee 没说」，红在断言认了某一家实现的措辞上，不是红在坏行为上。
    判据换成两枚不认程序名的形状：① 含那句 OS 报错的行**恰好一行**——多一份就是判据自己也在报，
    而它报的与它要挡的是同一格成因（一句写不进 + 一句读不到，两句话会被读成两个成因）；
    ② 那一行**排在我方归因之前**——顺序反过来就说明判据先跑了。
    原来那枚 `grep:` 前缀的负断言留在场，但它是**弱的那半**：换一枚不报前缀的 grep 它就恒真，
    真正有牙齿的是 ①。逐格读数在 `docs/progress/p8-round3.md` 格 47 §8。
    """
    out = str(tmp_path / "gone" / "deep" / "nested.txt")
    proc, _ = _run_shell(
        tmp_path,
        ["--json"],
        body=TABLE_WITH_UPSTREAM,
        probe_code=0,
        key="offline-fake-key",
        out=out,
    )
    lines = proc.stderr.splitlines()
    grep_lines = [ln for ln in lines if ln.startswith("grep:")]
    assert not grep_lines, proc.stderr
    complaints = [no for no, ln in enumerate(lines) if OS_COMPLAINT in ln]
    assert len(complaints) == 1, proc.stderr
    # 那一行必须点名写不进的是哪条路径——它是路径的唯一证据，摘掉它下一位只能重跑一遍
    assert out in lines[complaints[0]], lines[complaints[0]]
    attributed = [no for no, ln in enumerate(lines) if ln.startswith("落盘失败")]
    assert len(attributed) == 1, proc.stderr
    assert complaints[0] < attributed[0], proc.stderr


#: runner 形状的假 `tee`：**只改报错措辞，不改语义**。写得出就照常双写（stdout 与目标文件都得有
#: 正文，否则下一支 grep 读空会被念成「量具坏了」，那一格另有正对照）；写不出才报错，且报的是
#: runner 日志里那一枚形状——**无程序名前缀**、末尾多 `(os error N)`（Rust `io::Error` 的 Display）。
#: shebang 走 `sys.executable` 而不是 `#!/usr/bin/env python3`：后者会把「PATH 上有一枚 python3」
#: 变成用例的前提，而一枚只为换措辞而存在的假件不该再引入第二个环境依赖。
FAKE_TEE = """
import sys

target = sys.argv[1] if len(sys.argv) > 1 else "-"
body = sys.stdin.read()
sys.stdout.write(body)
sys.stdout.flush()
if target != "-":
    try:
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(body)
    except OSError as exc:
        sys.stderr.write(f"{target}: {exc.strerror} (os error {exc.errno})\\n")
        raise SystemExit(1)
"""


def _fake_tee_dir(tmp_path: Path) -> Path:
    """造一枚放在 PATH 最前面的假 `tee`，交回它所在的目录。"""
    bindir = tmp_path / "fakete"
    bindir.mkdir()
    fake = bindir / "tee"
    fake.write_text(f"#!{sys.executable}{FAKE_TEE}", encoding="utf-8")
    fake.chmod(0o755)
    return bindir


def test_the_fake_tee_is_a_tee_while_the_path_is_writable(tmp_path: Path) -> None:
    """前提锚：假件在写得出的路径上**逐字像一枚 tee**（双写、退 0），否则下一发测的是坏掉的假件。

    这一发是「假件自己得先是对的量具」——它红过就说明 PATH 那一枚没被解析到（外壳走了真 tee），
    于是下一发的绿也会是假的。刻意与下一发分开：合在一起就看不出「假件坏了」与「外壳坏了」。
    """
    target = tmp_path / "written.txt"
    proc, _ = _run_shell(
        tmp_path,
        [],
        body=TABLE_WITH_UPSTREAM,
        probe_code=0,
        key="offline-fake-key",
        out=str(target),
        path_prefix=str(_fake_tee_dir(tmp_path)),
    )
    assert proc.returncode == 0, f"实得 {proc.returncode}；stderr：{proc.stderr}"
    assert TABLE_WITH_UPSTREAM in proc.stdout, "假件没把正文透传——它不是一枚 tee"
    assert target.read_text(encoding="utf-8") == TABLE_WITH_UPSTREAM, proc.stderr


def test_the_dispatch_survives_a_tee_that_names_no_program(tmp_path: Path) -> None:
    """把 runner 那一枚措辞钉成常载体闸：落盘那一支只能认**退码**，不许认 `tee` 说了什么。

    为什么单独立一枚而不是改上面那发：上面那发在 macOS 上走真 BSD `tee`（带 `tee: ` 前缀），
    它绿**不证明**外壳的分派与措辞无关。2026-12-24 PR #21 首通的红就是这样漏的——
    本机 16 发全绿，而 runner 上那句报错没有前缀。所以这一发是本文件里唯一一枚
    **不依赖机器上那枚 `tee` 是谁**的用例。

    **预期红位置**（变异 M5b，读数在 `docs/progress/p8-round3.md` 格 47 §8 补记）：把脚本里
    `elif [ "$TEE_CODE" -ne 0 ]` 那一支改成「退码非零**且**它真的说过 `tee: …`」，写法是
    `| tee "$OUT" 2> >(tee /tmp/….log >&2)` 再 `&& grep -q "^tee: " …`——**只有这一发会红**，
    且红在「归因恰好一行」那枚 assert 上（本机真 tee 带前缀，其余各发逐字绿）。
    那种改法在 mac 上看不出问题，在 runner 上把落盘失败漏回「量具坏了」那一支。

    同批先跑过一版更直的 M5（`2>/tmp/….log`，**不透出** stderr）：那一版**两发**红，第二发红在
    上面那发的「含那句 OS 报错的行恰好一行」——因为它把路径证据整个吞掉了。
    所以两枚各挡什么要说清：**M5 那种吞证据的改法旧用例也挡得住，只有 M5b 这种
    「保留可见性又按前缀分派」的改法是这一发独占领地。**
    """
    out = str(tmp_path / "gone" / "deep" / "nested.txt")
    proc, _ = _run_shell(
        tmp_path,
        [],
        body=TABLE_WITH_UPSTREAM,
        probe_code=0,
        key="offline-fake-key",
        out=out,
        path_prefix=str(_fake_tee_dir(tmp_path)),
    )
    lines = proc.stderr.splitlines()
    assert not [ln for ln in lines if ln.startswith("tee:")], "假件漏了：外壳走了 PATH 上的真 tee"
    complaints = [no for no, ln in enumerate(lines) if OS_COMPLAINT in ln]
    assert len(complaints) == 1, proc.stderr
    assert out in lines[complaints[0]], lines[complaints[0]]
    attributed = [no for no, ln in enumerate(lines) if ln.startswith("落盘失败")]
    assert len(attributed) == 1, proc.stderr
    assert complaints[0] < attributed[0], proc.stderr
    assert proc.returncode == 2, f"实得 {proc.returncode}；stderr：{proc.stderr}"


# 缩写旗标那一格**刻意不在本文件补发**：它的载体在 python 侧，件名是
# `tests/test_tools_probe_upstream_repeat.py`（点名 parser 拒绝缩写旗标的那一发）。
# 在这里再写一发「假 uv 交回 2 → 外壳归因给探针」是既有那一发
# （`test_an_exit_two_from_the_probe_stays_attributed_to_the_probe`）的重复，
# 而重复的两发用例会在下一次改措辞时互相顶（本仓「两族用例互顶」那一族）。


# ------------------------------------ 既有门与既有调用式不许被顺手改掉


def test_the_key_gate_still_refuses_before_any_spawn(tmp_path: Path) -> None:
    """无 key 仍在 spawn 前退 2，且**一分钱不花**：假 uv 一次都没被调用。

    摘出射程只摘 help / json 两枚合法出口，**门本身不许动**（与 `PROBE_USE_DOTENV`
    那次改口同一条纪律：开显式通路不等于松门）。
    """
    proc, argv_file = _run_shell(tmp_path, [], body=TABLE_WITH_UPSTREAM, probe_code=0)
    assert proc.returncode == 2, f"实得 {proc.returncode}"
    assert "DASHSCOPE_API_KEY" in proc.stderr, proc.stderr
    assert not argv_file.exists(), "无 key 那一通不该走到 spawn"


def test_the_probe_is_still_spawned_with_the_forced_tier_pair(tmp_path: Path) -> None:
    """调用式里那三样（强制档位对 + 用户参数透传）是本外壳的存在理由，改前改后都在。"""
    proc, argv_file = _run_shell(
        tmp_path,
        ["--only", AGENT_TASKS[0].key],
        body=TABLE_WITH_UPSTREAM,
        probe_code=0,
        key="offline-fake-key",
    )
    assert proc.returncode == 0, proc.stderr
    argv = _argv_of(argv_file)
    assert argv[:3] == ["run", "python", "-m"], argv
    assert "kb.tools.probe_agent_tasks" in argv
    assert "--tiers" in argv and "answer-key,upstream" in argv
    assert "--compare-fixed" in argv
    assert AGENT_TASKS[0].key in argv, "用户参数没透传下去"
