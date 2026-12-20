"""Rules 精简格 8 的「不丢约束」机械判据。

判据形状：把基线提交里每份 `.claude/rules/<name>` 的非空行 strip 成集合，断言其中每一行
仍然出现在「现版 rules 文件」与「`docs/progress/rules-readings/<name>`」的并集里。行集对拍而非
语义对拍是刻意的——逐字搬运才拦得住「顺手改写成更好看的句子」，那正是这类外迁最常见的丢法。

因此有一条连带后果，登记在 `docs/progress/rules-slim-2026-12-20.md` 格 8：
对保留句的任何合法编辑（哪怕只补一枚句号）都会让基线那一行读成丢失，
处置是把移前形态逐字存进 readings 文件，而不是改小写意。

基线取 git 而不是临时目录，为的是本判据在格 8 之后仍可复现。

用法：python3 docs/progress/tools/rules-slim/noloss_check.py [acl.md ...]
      不给参数时跑 docs/progress/rules-readings/ 下已有的全部份。
"""

import pathlib
import subprocess
import sys

BASE_COMMIT = "858a9a1"  # Rules 精简格 7 收尾，即格 8 的移前树
ROOT = pathlib.Path(__file__).resolve().parents[4]
RULES = ROOT / ".claude/rules"
READINGS = ROOT / "docs" / "progress" / "rules-readings"


def git_lines(name: str) -> set[str]:
    out = subprocess.run(
        ["git", "show", f"{BASE_COMMIT}:.claude/rules/{name}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return {ln.strip() for ln in out.splitlines() if ln.strip()}


def file_lines(path: pathlib.Path) -> set[str]:
    if not path.exists():
        return set()
    text = path.read_text(encoding="utf-8")
    return {ln.strip() for ln in text.splitlines() if ln.strip()}


def check(name: str) -> bool:
    old = git_lines(name)
    keep = file_lines(RULES / name) | file_lines(READINGS / name)
    missing = sorted(old - keep)
    print(
        f"{name}: 原 {len(old)} 行 / 现 {len(file_lines(RULES / name))} 行 / "
        f"移出段 {len(file_lines(READINGS / name))} 行 / 丢失 {len(missing)} 行"
    )
    for m in missing[:12]:
        print("   丢失:", m[:110])
    if len(missing) > 12:
        print("   （只列前 12 行）")
    return not missing


def main() -> int:
    names = sys.argv[1:] or sorted(p.name for p in READINGS.glob("*.md"))
    bad = [n for n in names if not check(n)]
    if bad:
        print("非零丢失:", ", ".join(bad))
        return 1
    print(f"{len(names)} 份全部 丢失 0 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
