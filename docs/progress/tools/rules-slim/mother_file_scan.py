"""扫分片册里「反引号命令 + 指向被分片母文件」的组合——那种组合在分片后会恒回 0。

分片把正文搬进 `<册名>-NN.md`，母文件只剩分片索引桩。于是任何写死
`.claude/rules/<册名>.md` 的判据命令，命中数会从「有」变成「恒 0」而**不报任何错**——
它与「真的干净」在输出上逐字同形。本件就是量这一族的。

两种模式，都要跑（只跑严的那种会读成「判据坏了」）：

    cd <仓根> && uv run python docs/progress/tools/rules-slim/mother_file_scan.py
    cd <仓根> && uv run python docs/progress/tools/rules-slim/mother_file_scan.py --loose

前者是**严**（命令头 + 母文件），后者是**宽**（反引号内提到母文件，不筛命令头）。

2026-12-22（P8 第三轮 格 22 §9）在 133 份分片册上量到：严 **0**、宽 **30**
（`*.md` 全量是另一枚数，按 `.claude/tools/context_rules_check.py` 的现量读，别与本件的射程混）。
严的 0 之所以可读，正是因为宽的 30 证明匹配器不是瞎的——散文互指留在母文件是对的，
只有**带命令**的那种才需要改指到分片册或改成 glob。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# 本件在 docs/progress/tools/rules-slim/ 下，故仓根是 parents[4]。
# **首跑写成了 parents[3]（= docs/），于是扫到 0 份并回「命中 0」——与「真的干净」逐字同形**，
# 是 `total` 那一列暴露的。别只看命中数。
REPO = Path(__file__).resolve().parents[4]
SHARD_GLOB = "*-[0-9]*.md"
# 命令头：反引号内容以这些工具名起头，才算「一条要跑的命令」而不是散文引用。
CMD_HEAD = r"^(grep|rg|awk|ls|find|git|python3|uv|wc|sed|cut|make)\b"
MOTHER = r"\.claude/rules/[a-z-]+\.md"


def main() -> int:
    loose = "--loose" in sys.argv
    hits: list[tuple[str, str]] = []
    total = 0
    for path in sorted((REPO / ".claude/rules").glob(SHARD_GLOB)):
        total += 1
        for match in re.finditer(r"`([^`\n]{6,400})`", path.read_text(encoding="utf-8")):
            text = match.group(1)
            if not re.search(MOTHER, text):
                continue
            if not loose and not re.search(CMD_HEAD, text.strip()):
                continue
            hits.append((path.name, text[:110]))
    label = "宽（反引号内提到母文件）" if loose else "严（命令头 + 母文件）"
    print(f"{label}：命中 {len(hits)} / 扫描 {total} 份分片册")
    for name, text in hits:
        print(f"  {name} | {text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
