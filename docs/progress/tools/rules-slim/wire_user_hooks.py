"""把用户级 rules/hooks.md 声称的八枚钩子真接进 ~/.claude/settings.json（可复跑、可回退）。

为什么要有这个脚本而不是手改 JSON：`settings.json` 里存着明文 token 与其它环境键，**手改的代价
是抄漏一个键**；本脚本只做一件事——加/替换顶层 `hooks` 键，其余键原样透传（构造新 dict 而不是
就地修改，且退出前逐键比对备份）。复跑幂等：第二次跑报「无变化」。

八枚的名称与判据逐字对齐 `~/.claude/rules/hooks.md` 那三节；**其中三枚的文档措辞与脚本实际行为
不一致**（Zed / 拦截 / 记录 Actions 状态），口径修正写在该份 rules 里，不在这里改语义。

脚本落点是 ECC 发行件自带的 `~/.claude/scripts/hooks/*.js`（43 份都在，只是从没被接进 settings）。
**不走 `bash-hook-dispatcher.js`**：dispatcher 按 `ECC_HOOK_PROFILE` 门控，默认 `standard` 档会把
tmux 与 git-push 两枚**静默跳过**，那正是本格要消灭的「声称在场而实盘无」的另一种形态。

用法：python3 docs/progress/tools/rules-slim/wire_user_hooks.py [--check]
  --check 只报现状差异，不写盘。
退出码：0 成功或无变化；1 备份缺失/校验不过/差异存在但要求 check。
"""

import json
import pathlib
import sys

HOME = pathlib.Path.home()
SETTINGS = HOME / ".claude" / "settings.json"
BACKUP = HOME / ".claude" / "backups" / "settings.json.2026-12-20.bak"
HOOK_DIR = HOME / ".claude" / "scripts" / "hooks"

# (事件, matcher, 脚本, 超时秒, rules 里那条声称)
WIRING = [
    ("PreToolUse", "Bash", "pre-bash-tmux-reminder.js", 10, "耗时命令提醒用 tmux"),
    ("PreToolUse", "Bash", "pre-bash-git-push-reminder.js", 10, "push 前做代码审查"),
    ("PreToolUse", "Write|Edit|MultiEdit", "doc-file-warning.js", 10, "拦临时命名的 .md/.txt"),
    ("PostToolUse", "Bash", "post-bash-pr-created.js", 20, "记录 PR 创建"),
    ("PostToolUse", "Edit|Write|MultiEdit", "post-edit-format.js", 40, "编辑后格式化 JS/TS"),
    ("PostToolUse", "Edit|Write|MultiEdit", "post-edit-typecheck.js", 60, "编辑 .ts/.tsx 后跑 tsc"),
    ("PostToolUse", "Edit|Write|MultiEdit", "post-edit-console-warn.js", 20, "console.log 警告"),
    ("Stop", "*", "check-console-log.js", 30, "会话结束前审计 console.log"),
]


def build_hooks() -> dict:
    """按事件聚合成 settings 的 hooks 形状；每枚独立一条，不经 dispatcher。"""
    out: dict[str, list] = {}
    for event, matcher, script, timeout, _claim in WIRING:
        entry = {
            "matcher": matcher,
            "hooks": [
                {
                    "type": "command",
                    "command": f"node {HOOK_DIR / script}",
                    "timeout": timeout,
                }
            ],
        }
        out[event] = [*out.get(event, []), entry]
    return out


def main() -> int:
    check_only = "--check" in sys.argv[1:]
    if not SETTINGS.exists():
        print(f"缺 {SETTINGS}")
        return 1
    if not BACKUP.exists():
        print(f"缺备份 {BACKUP}——先备份再改（本脚本拒绝在无备份时写盘）")
        return 1
    original = json.loads(SETTINGS.read_text(encoding="utf-8"))
    wanted = build_hooks()
    before = original.get("hooks")
    if before == wanted:
        print(f"无变化：hooks 段已与本脚本一致（{sum(len(v) for v in wanted.values())} 条）")
        return 0
    if check_only:
        print("--check：hooks 段存在差异，未写盘")
        print(f"  现 hooks 键: {list(before or {})}")
        print(f"  目标 hooks 键: {list(wanted)} / 条目 {sum(len(v) for v in wanted.values())}")
        return 1
    # 构造新对象而不是就地修改：原 dict 全程只读，异常时盘上仍是原文件。
    merged = {**original, "hooks": wanted}
    tmp = SETTINGS.with_suffix(".json.tmp-wire")
    tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    reread = json.loads(tmp.read_text(encoding="utf-8"))
    lost = set(original) - set(reread)
    changed = [k for k in original if k != "hooks" and original[k] != reread.get(k)]
    missing_scripts = [s for _, _, s, _, _ in WIRING if not (HOOK_DIR / s).exists()]
    if lost or changed or missing_scripts:
        tmp.unlink()
        print(
            f"校验不过，未落盘：丢键 {lost or '无'} / 被改的其它键 {changed or '无'}"
            f" / 缺脚本 {missing_scripts or '无'}"
        )
        return 1
    tmp.replace(SETTINGS)
    print(f"已写入 hooks：{sum(len(v) for v in wanted.values())} 条 / {len(wanted)} 个事件")
    print(f"其余键透传校验：原有 {len(original)} 键，现 {len(reread)} 键，丢 0，改动 0")
    for event, items in wanted.items():
        for it in items:
            cmd = it["hooks"][0]["command"].split("/")[-1]
            print(f"  {event:12} [{it['matcher']}] {cmd} timeout={it['hooks'][0]['timeout']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
