"""校验 .claude/rules 的分片：死 glob 与典型改动的注入量。

两件事：
  1. **每条 `paths:` glob 是否真命中仓库里的文件**——一条都不命中的片永远不会被注入，
     等于**静默丢规则**（这是分片唯一真正危险的失败模式，故它是本脚本的第一节）。
     无 `paths:` 的文件也点名：那会变成无条件常驻注入。
  2. 五种典型改动各注入多少字节、命中哪几份——这是「优化前后」对比的可复算判据。

用法：`python3 .claude/tools/context_rules_check.py [rules目录]`（默认 `.claude/rules`；
传拆分前的备份目录即可量出对照）。
"""

import fnmatch
import pathlib
import re
import sys

ROOT = pathlib.Path.cwd()
RULES = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(".claude/rules")
SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__"}

all_files = []
for p in ROOT.rglob("*"):
    parts = set(p.relative_to(ROOT).parts)
    if not p.is_file() or parts & SKIP_DIRS:
        continue
    if ".claude/worktrees" in str(p):
        continue
    all_files.append(str(p.relative_to(ROOT)))


def match_rel(f, glob):
    g = glob.replace("\\", "/")
    if g.endswith("/**"):
        return f.startswith(g[:-3] + "/")
    if "**" in g:
        pre = g.split("**")[0].rstrip("/")
        tail = g.split("**")[-1].lstrip("/")
        if pre and not f.startswith(pre + "/"):
            return False
        return fnmatch.fnmatch(f[len(pre) + 1 :] if pre else f, tail) or fnmatch.fnmatch(f, g)
    return fnmatch.fnmatch(f, g)


def match_any(glob):
    return any(match_rel(f, glob) for f in all_files)


spec = {}
dead = []
for f in sorted(RULES.glob("*.md")):
    t = f.read_text(encoding="utf-8", errors="replace")
    m = re.match(r"^---\n(.*?)\n---", t, re.S)
    paths = re.findall(r'"([^"]+)"', m.group(1)) if m else []
    spec[f.name] = paths
    if not paths:
        dead.append((f.name, "<无 paths：会变成常驻注入>"))
    elif not any(match_any(p) for p in paths):
        dead.append((f.name, "; ".join(paths)))

print("== 一条 glob 都不命中（该片永远不会被注入 = 静默丢规则）==")
for n, g in dead:
    print("  %-26s %s" % (n, g[:110]))
print("  零命中件数：%d / 总件数 %d" % (len(dead), len(spec)))

SCEN = [
    ("改 src/kb/api/ops.py（运维快照端点）", "src/kb/api/ops.py"),
    ("改 src/kb/services/acl/guards.py（角色闸）", "src/kb/services/acl/guards.py"),
    ("改 src/kb/services/mcp/wiring.py（MCP 接线）", "src/kb/services/mcp/wiring.py"),
    ("改 src/kb/evaluation/dataset.py（IDE 打开）", "src/kb/evaluation/dataset.py"),
    ("改 frontend/src/views/ChatPage.vue", "frontend/src/views/ChatPage.vue"),
]
print("\n== 典型改动的注入字节（母桩 + 命中片，不含 CLAUDE.md 与用户级规则）==")
for label, hit in SCEN:
    tot, names = 0, []
    for name, paths in spec.items():
        if paths and any(match_rel(hit, p) for p in paths):
            tot += (RULES / name).stat().st_size
            names.append(name)
    print("  %-44s %8d 字节  %d 份  %s" % (label, tot, len(names), ",".join(n.replace(".md", "") for n in names)))