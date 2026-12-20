"""逐枚喂原生 schema 的 stdin，量八枚钩子的真行为（阻断 / 落盘 / 输出 / 退出码）。

为什么单独立一支：`settings.json` 里写上命令串只证明**配了**，不证明**跑起来是什么形状**。
本册整条立项理由就是「声称有机器闸而实盘无」，所以收口必须给每枚一条可复跑的行为读数。

payload 用原生 Claude Code 的字段名（`hook_event_name` / `tool_name` / `tool_input` /
`tool_response`），**不是** ECC dispatcher 自喂的 `tool_output`——那枚字段差正是
`post-bash-pr-created.js` 直连 settings 时会静默变 no-op 的原因（本地已打补丁，本脚本是它的回归）。

用法：python3 docs/progress/tools/rules-slim/probe_user_hooks.py
退出码：0 全部行为符合预期；1 有不符。
"""

import json
import pathlib
import shutil
import subprocess
import tempfile
import time

HOME_CLAUDE = pathlib.Path.home() / ".claude"
HOOK_DIR = HOME_CLAUDE / "scripts" / "hooks"
# 宿主自己会写的路径：当前会话的 transcript、shell 快照、时间戳备份。
# 不排掉它们，「本次运行零落盘」永远读不出来（会话正把这句话写进 transcript）。
HARNESS_OWNED = ("projects", "shell-snapshots", "backups", "statsig", "todos")
ROOT = pathlib.Path(__file__).resolve().parents[4]
BASE = {
    "session_id": "probe",
    "transcript_path": "/tmp/probe-transcript.jsonl",
    "cwd": "/tmp",
}
WORK = pathlib.Path(tempfile.mkdtemp(prefix="hookprobe-"))


def payload(event: str, **extra) -> str:
    return json.dumps({**BASE, "hook_event_name": event, **extra})


def run(script: str, stdin: str, cwd: str = "/tmp") -> tuple[int, str, str]:
    proc = subprocess.run(
        ["node", str(HOOK_DIR / script)],
        input=stdin,
        capture_output=True,
        text=True,
        cwd=cwd,
        timeout=90,
    )
    return proc.returncode, proc.stdout, proc.stderr


def main() -> int:
    started_at = time.time()
    bad: list[str] = []

    def expect(name: str, cond: bool, detail: str) -> None:
        print(f"[{'OK ' if cond else 'BAD'}] {name}  {detail}")
        if not cond:
            bad.append(name)

    # 1 tmux 提醒：命中 make，TMUX 未设 ⇒ stderr 有提醒，退出 0，不阻断
    code, out, err = run(
        "pre-bash-tmux-reminder.js",
        payload("PreToolUse", tool_name="Bash", tool_input={"command": "make test"}),
    )
    tmux_hit = code == 0 and "tmux" in err.lower()
    expect("tmux-reminder", tmux_hit, f"退 {code} / stderr {err.strip()[:60]!r}")

    # 2 git push 提醒：不打开任何编辑器（本机 zed 缺失），只提醒
    code, out, err = run(
        "pre-bash-git-push-reminder.js",
        payload("PreToolUse", tool_name="Bash", tool_input={"command": "git push -u origin main"}),
    )
    push_hit = code == 0 and "review" in err.lower()
    expect("git-push-reminder", push_hit, f"退 {code} / stderr {err.strip()[:70]!r}")

    # 3 doc 警告：临时命名 + 工程外目录 ⇒ 警告；docs/ 结构化目录与台账 ⇒ 静默
    code, out, err = run(
        "doc-file-warning.js",
        payload("PreToolUse", tool_name="Write", tool_input={"file_path": str(WORK / "NOTES.md")}),
    )
    warned = code == 0 and "WARNING" in err
    code2, _out2, err2 = run(
        "doc-file-warning.js",
        payload(
            "PreToolUse",
            tool_name="Write",
            tool_input={"file_path": str(ROOT / "docs/progress/rules-slim-2026-12-20.md")},
        ),
    )
    silent = code2 == 0 and "WARNING" not in err2
    expect("doc-file-warning", warned and silent, f"NOTES.md 警告={warned} / 台账静默={silent}")

    # 4 PR 创建：必须吃原生 tool_response.stdout（本地补丁的回归位）
    url = "https://github.com/acme/repo/pull/7"
    code, out, err = run(
        "post-bash-pr-created.js",
        payload(
            "PostToolUse",
            tool_name="Bash",
            tool_input={"command": "gh pr create --title x"},
            tool_response={"stdout": f"Created pull request for acme/repo ({url})"},
        ),
    )
    patched = code == 0 and url in err
    code_o, _out_o, err_o = run(
        "post-bash-pr-created.js",
        payload(
            "PostToolUse",
            tool_name="Bash",
            tool_input={"command": "gh pr create --title x", "output": url},
            tool_output={"output": url},
        ),
    )
    expect(
        "pr-created",
        patched and code_o == 0 and url in err_o,
        f"原生 tool_response 命中={patched} / ECC tool_output 仍兼容={url in err_o}",
    )

    # 5 格式化：无 prettier/biome 配置的目录 ⇒ 透传且不写文件（本仓就是这个形状）
    ts = WORK / "a.ts"
    ts.write_text("const x=1\n")
    before = ts.read_bytes()
    fmt_payload = payload("PostToolUse", tool_name="Edit", tool_input={"file_path": str(ts)})
    code, out, err = run("post-edit-format.js", fmt_payload)
    untouched = ts.read_bytes() == before
    passthrough = out == fmt_payload
    expect(
        "post-edit-format",
        code == 0 and untouched and passthrough,
        f"退 {code} / 源文件未被改写={untouched} / 原样透传 stdin={passthrough}",
    )

    # 6 类型检查：文件不存在 ⇒ 静默透传（不抛非零）
    tc_payload = payload(
        "PostToolUse", tool_name="Edit", tool_input={"file_path": str(WORK / "nope.tsx")}
    )
    code, _out_tc, err = run("post-edit-typecheck.js", tc_payload)
    silent_tc = code == 0 and err == ""
    expect("post-edit-typecheck", silent_tc, f"退 {code} / stderr 空={err == ''}")

    # 7 console.log 警告（PostToolUse）：命中行号 + 内容
    cs = WORK / "c.ts"
    cs.write_text("export const f = 1;\nconsole.log('secret-token-xyz');\n")
    code, out, err = run(
        "post-edit-console-warn.js",
        payload("PostToolUse", tool_name="Edit", tool_input={"file_path": str(cs)}),
    )
    leaks = "secret-token-xyz" in err
    expect(
        "post-edit-console-warn",
        code == 0 and "console.log" in err,
        f"退 {code} / 警告在场={'console.log' in err} / **把源码行打到 stderr**={leaks}",
    )

    # 8 console.log 审计（Stop）：在一个真 git 仓里跑，非仓目录必须静默
    repo = WORK / "gitrepo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "d.ts").write_text("console.log(1);\n")
    subprocess.run(["git", "add", "d.ts"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.email=p@p", "-c", "user.name=p", "commit", "-qm", "i"],
        cwd=repo,
        check=True,
    )
    (repo / "d.ts").write_text("console.log(1);\nconsole.log(2);\n")
    stop_payload = json.dumps({**BASE, "cwd": str(repo), "hook_event_name": "Stop"})
    stop_run = subprocess.run(
        ["node", str(HOOK_DIR / "check-console-log.js")],
        input=stop_payload,
        capture_output=True,
        text=True,
        cwd=str(repo),
        timeout=60,
    )
    code, err = stop_run.returncode, stop_run.stderr
    in_repo = code == 0 and "d.ts" in err
    non_repo = json.dumps({**BASE, "hook_event_name": "Stop"})
    code2, _out2, err2 = run("check-console-log.js", non_repo, cwd=str(WORK))
    expect(
        "check-console-log",
        in_repo and code2 == 0 and "WARNING" not in err2,
        f"仓内报文件={in_repo} / 非仓静默={code2 == 0 and 'WARNING' not in err2}",
    )

    # 落盘副作用总查：**按本次运行窗口归因**，不看目录是否存在。
    # 首版打的是「telemetry/logs 目录现状」，结果把 Claude Code 自己 11 月留下的 failed-event
    # 落盘读成了钩子的副作用——存在性不等于因果，这一格必须是时间窗。
    touched = sorted(
        str(p.relative_to(HOME_CLAUDE))
        for p in HOME_CLAUDE.rglob("*")
        if p.is_file()
        and p.stat().st_mtime >= started_at
        and not any(part in HARNESS_OWNED for part in p.parts)
    )
    print(f"（落盘观察）本次运行期间 HOME/.claude 下被新建或改写：{touched or '无（零落盘）'}")
    shutil.rmtree(WORK, ignore_errors=True)
    print(f"\n合计 8 枚，不符预期 {len(bad)} 枚{': ' + ', '.join(bad) if bad else ''}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
