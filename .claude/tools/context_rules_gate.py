"""分片后的四道对拍闸：母桩改了没有、正文丢了一句没有、小节标题还在不在、指针指空了没有。

为什么要另立一件而不是复用 `docs/progress/tools/rules-slim/` 那三件：那三件的解析点是
**「一份 rules = 一个文件」**（`heading_check.heads_of_disk(name)` 读 `RULES/name` 一个文件，
`noloss_check.in_rules` 同理），而分片把正文搬进了 `X-NN.md`。直接跑它们会报出**满屏假丢失**
——那比不跑更坏，因为它会把人推向「把正文抄回母文件」从而撤销这次优化。本件把同一套判据
换成 **「母 + 同前缀全部片」的并集**，基线取**分片前那一棵**（写就时是 HEAD=`3858b68`；分片入库后要显式传该 SHA）。

四道闸，各自能抓什么、抓不到什么都写明：
  A 母 paths 不变：母桩的 `paths:` 必须与 HEAD 逐字相同。**抓得住**「顺手收窄母命中面」——
    收窄会让某些改动再也拿不到这张地图；**抓不住**片自己的 paths（那是分片算法的产物）。
  B 行守恒：HEAD 那份的非空行必须逐字出现在「母 ∪ 片」并集里。抓得住改写与漏搬；
    抓不住语序变化（并集不判次序），那是刻意的宽松侧。
  C 标题在场：HEAD 里每枚 `##`/`###` 标题文本必须在并集里作为**行首标题**在场。
    抓得住「把标题整节带走」——那会让按小节名的指针指空（见 D）。
  D 指针落点：按 `X.md`「Y」…节 形状的明示指针，Y 必须能在**目标族**（母 ∪ 片）里作为子串找到。
    沿用 pointer_check 的宽松子串口径，故只抓指空不抓「指到但不准」。

用法：`python3 .claude/tools/context_rules_gate.py`（仓库根）。退出码 0 全过，1 至少一处不过。
配套：分片 `.claude/tools/context_rules_split.py`、注入量与死 glob `.claude/tools/context_rules_check.py`。
"""

import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path.cwd()
RULES = ROOT / ".claude/rules"
#: 基线树 = **分片前**那一棵。本件写就时分片还在工作树，故取 HEAD；
# 分片一旦入库（`6917587`），HEAD 就是桩本身而不是原文，必须显式传分片前的 SHA。
# 判据：`git log --oneline -- .claude/rules/acl.md` 倒数第二枚即分片前。
BASE = sys.argv[1] if sys.argv[1:] and not sys.argv[1].startswith("-") else "HEAD"

POINTER = re.compile(r"`([\w./\-~]+\.md)`[^「」。；]{0,8}「([^」…\n]+)」[^「」。；]{0,10}节")
HEAD_RE = re.compile(r"^#{2,4} (.+)$", re.M)


def git_text(name: str) -> str:
    proc = subprocess.run(
        ["git", "show", f"{BASE}:.claude/rules/{name}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    return proc.stdout if proc.returncode == 0 else ""


def paths_of(text: str) -> list[str]:
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    return re.findall(r'"([^"]+)"', m.group(1)) if m else []


def family(stem: str) -> list[pathlib.Path]:
    return sorted(RULES.glob("%s-*.md" % stem))


def union_text(stem: str) -> str:
    parts = []
    mother = RULES / ("%s.md" % stem)
    if mother.exists():
        parts.append(mother.read_text(encoding="utf-8"))
    for p in family(stem):
        parts.append(p.read_text(encoding="utf-8"))
    return "\n".join(parts)


def pool(text: str) -> str:
    """子串池：整篇折行 + 去 `#`、`*`、反引号、空白（沿用 pointer_check 的口径）。"""
    return text.replace("\n", "").replace("#", "").replace("*", "").replace("`", "").replace(" ", "")


def main() -> int:
    stems = sorted({p.stem for p in RULES.glob("*.md") if not re.search(r"-\d\d$", p.stem)})
    bad = 0
    n_pieces = 0
    for stem in stems:
        old = git_text("%s.md" % stem)
        if not old:
            print("%-18s HEAD 里没有这份，无基线可对（新增册）" % stem)
            continue
        pieces = family(stem)
        n_pieces += len(pieces)
        new = union_text(stem)

        # A 母 paths
        mother = (RULES / ("%s.md" % stem)).read_text(encoding="utf-8")
        a_paths, b_paths = paths_of(old), paths_of(mother)
        if a_paths != b_paths:
            bad += 1
            print("%-18s [A] 母 paths 与 HEAD 不一致：%s → %s" % (stem, a_paths, b_paths))

        # B 行守恒
        old_lines = {ln.strip() for ln in old.splitlines() if ln.strip()}
        new_lines = {ln.strip() for ln in new.splitlines() if ln.strip()}
        missing = sorted(old_lines - new_lines)
        if missing:
            bad += 1
            print("%-18s [B] 丢失 %d 行" % (stem, len(missing)))
            for m in missing[:6]:
                print("     丢失:", m[:110])

        # C 标题在场（并集里须作为标题行首在场）
        heads = [h.strip() for h in HEAD_RE.findall(old)]
        new_heads = [h.strip() for h in HEAD_RE.findall(new)]
        gone = [h for h in heads if h not in new_heads]
        if gone:
            bad += 1
            print("%-18s [C] 标题不在场 %d 枚" % (stem, len(gone)))
            for h in gone[:6]:
                print("     消失:", h[:110])
        print(
            "%-18s 片 %2d / 原 %6d 行 / 并集 %6d 行 / 标题 %3d 枚"
            % (stem, len(pieces), len(old_lines), len(new_lines), len(heads))
        )

    # D 指针落点：注入路径 = CLAUDE.md + 全部 rules 族 + skills 主件
    scanned = 0
    srcs = (
        [ROOT / "CLAUDE.md"]
        + sorted(RULES.glob("*.md"))
        + sorted((ROOT / ".claude/skills").glob("*/SKILL.md"))
        + sorted((ROOT / "docs/handoff").glob("*.md"))
    )
    for f in srcs:
        for m in POINTER.finditer(f.read_text(encoding="utf-8")):
            target, sect = m.group(1), m.group(2)
            scanned += 1
            name = pathlib.Path(target).name
            stem = name[:-3]
            # 解析次序沿用 pointer_check：先按**指针写的完整路径**找（`docs/api.md` 那类
            # 只有带目录才指得到），再退到 rules / 外迁目录 / 仓根的同名文件。
            direct = ROOT / target
            cand = RULES / name
            if cand.exists():
                pool_text = pool(union_text(stem))
            elif direct.exists():
                pool_text = pool(direct.read_text(encoding="utf-8"))
            else:
                hit = next(
                    (p / name for p in (ROOT / "docs/progress/rules-readings", ROOT / "docs/progress", ROOT) if (p / name).exists()),
                    None,
                )
                if hit is None:
                    bad += 1
                    print("指针路径不存在 %s（小节「%s」，出自 %s）" % (target, sect, f.relative_to(ROOT)))
                    continue
                pool_text = pool(hit.read_text(encoding="utf-8"))
            key = pool(sect)
            tail = re.match(r"^(.*?)（[^（）]*）$", key)
            variants = {key} | ({tail.group(1)} if tail else set())
            if not any(v and v in pool_text for v in variants):
                bad += 1
                print("小节指空 「%s」→ %s（出自 %s）" % (sect[:60], target, f.relative_to(ROOT)))

    print(
        "\n合计：册 %d 份 / 片 %d 份 / 明示指针 %d 处 / 未过 %d 处"
        % (len(stems), n_pieces, scanned, bad)
    )
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())