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
# 2026-12-22 起本件的解析点已不成立：`.claude/rules/` 做了**按 paths 粒度的分片**（正文搬进
# 同目录 `X-NN.md`，母文件只留索引桩），而本件按「一份 rules = 一个文件」读单文件，直接跑会报
# **满屏假丢失**。分片后的对拍请用 `.claude/tools/context_rules_gate.py`（母 ∪ 片并集，基线 HEAD）。
# 本件保留不改，是因为它钉的是格 8 那次的基线 858a9a1，属那一轮的证据本体；引用它要带上这条限定。
"""
import pathlib
import subprocess
import sys

BASE_COMMIT = "858a9a1"  # Rules 精简格 7 收尾，即格 8 的移前树
ROOT = pathlib.Path(__file__).resolve().parents[4]
RULES = ROOT / ".claude/rules"
READINGS = ROOT / "docs" / "progress" / "rules-readings"
SKILLS = ROOT / ".claude" / "skills"

# 格 9 起判据多了一个来源：操作型内容逐字搬到 skill（按需加载、不在注入路径里）。
# 这里**按文件点名**而不是把整棵 skills 树并进并集——否则任何一份 skill 里恰好出现过的
# 句子都算「没丢」，那道「删掉要看得见」的效力就随文件数一起稀释掉了。
SKILL_SOURCES: dict[str, list[str]] = {
    "environment.md": ["kb-local-stack"],
    "migrations.md": ["kb-migration-change"],
    "workers.md": ["kb-verification"],
}


def git_lines(name: str) -> set[str]:
    """基线树里那份 rules 的非空行集合；基线里没有该文件时返空集（新切出的册无历史可对）。"""
    proc = subprocess.run(
        ["git", "show", f"{BASE_COMMIT}:.claude/rules/{name}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        print(f"（基线 {BASE_COMMIT[:7]} 里没有 .claude/rules/{name}：{name} 无行集可对）")
        return set()
    return {ln.strip() for ln in proc.stdout.splitlines() if ln.strip()}


def file_lines(path: pathlib.Path) -> set[str]:
    if not path.exists():
        return set()
    text = path.read_text(encoding="utf-8")
    return {ln.strip() for ln in text.splitlines() if ln.strip()}


def skill_lines(name: str) -> set[str]:
    out: set[str] = set()
    for skill in SKILL_SOURCES.get(name, []):
        out |= file_lines(SKILLS / skill / "SKILL.md")
    return out


def check(name: str) -> bool:
    old = git_lines(name)
    in_rules = file_lines(RULES / name)
    in_readings = file_lines(READINGS / name)
    in_skills = skill_lines(name)
    keep = in_rules | in_readings | in_skills
    missing = sorted(old - keep)
    by_skill = len((old - in_rules - in_readings) & in_skills)
    print(
        f"{name}: 原 {len(old)} 行 / 现 {len(in_rules)} 行 / "
        f"移出段 {len(in_readings)} 行 / skill 承接 {by_skill} 行 / 丢失 {len(missing)} 行"
    )
    for m in missing[:12]:
        print("   丢失:", m[:110])
    if len(missing) > 12:
        print("   （只列前 12 行）")
    return not missing


def main() -> int:
    names = sys.argv[1:] or sorted(
        {p.name for p in RULES.glob("*.md")} | {p.name for p in READINGS.glob("*.md")}
    )
    bad = [n for n in names if not check(n)]
    if bad:
        print("非零丢失:", ", ".join(bad))
        return 1
    print(f"{len(names)} 份全部 丢失 0 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
