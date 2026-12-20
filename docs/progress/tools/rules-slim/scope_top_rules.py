"""把 ~/.claude/rules/ 顶层八份「并行变体」也转成按路径加载（用户 2026-12-20 裁定 A）。

裁定 A 的原话是「留中文族做无条件活体」：`ecc/zh/` 十份**继续无条件注入**，顶层这八份退到
按路径命中。所以本脚本与 `scope_common_rules.py` 是同一件事的两个方向——那十份是 ECC 英文内核，
这八份是用户自己手改的变体（与 common 逐份差 47-128 行，是并行变体不是副本，故只能转窄不能删）。

**安全前提（写死在前置检查里，不靠人记）**：转完之后十个主题都必须仍有无条件副本。现量成立，因为
`ecc/zh/` 恰好覆盖十题（顶层只有八题——它没有 `code-review.md` 与 `development-workflow.md`）。
若哪天 ecc/zh 被挪走，本脚本的前置会**拒绝执行**而不是静默把某个主题清零。

一条本格特有的代价，必须落在脚本里而不只在台账里：顶层 `hooks.md` 是**唯一**含八枚钩子实测表的
文件（`ecc/zh/hooks.md` 是发行件 boilerplate，讲的是钩子类型与自动接受权限）。所以它挂的不是源码面
而是**设置文件面**——真去改钩子时它必须回来，否则这次实测就白记了。

用法与 `scope_common_rules.py` 完全一致：
  python3 scope_top_rules.py            # 写盘
  python3 scope_top_rules.py --check     # 只报差异
  python3 scope_top_rules.py --revert    # 剥掉本脚本加的 frontmatter（回退）
退出码：0 成功/无变化；1 前置不过（缺文件、或某主题转完后无任何无条件副本）。
"""

import pathlib
import sys

ROOT = pathlib.Path.home() / ".claude" / "rules"
ZH = ROOT / "ecc" / "zh"

# 语言无关的源码面（与 scope_common_rules.py 同一套，故意各自写死而不是共享常量：
# 两族要能独立回退，共享常量会让「只回退一族」变成两件耦合的操作）
SRC = [
    "**/*.py",
    "**/*.ts",
    "**/*.tsx",
    "**/*.js",
    "**/*.jsx",
    "**/*.vue",
    "**/*.go",
    "**/*.rs",
    "**/*.java",
    "**/*.kt",
    "**/*.swift",
    "**/*.c",
    "**/*.cpp",
    "**/*.h",
    "**/*.php",
    "**/*.rb",
]
TESTS = [
    "**/tests/**",
    "**/test_*.py",
    "**/*_test.py",
    "**/__tests__/**",
    "**/*.test.ts",
    "**/*.test.tsx",
    "**/*.spec.ts",
    "**/conftest.py",
    "pytest.ini",
    "pyproject.toml",
    "playwright.config.*",
]
SETTINGS = [
    "**/settings.json",
    "**/settings.local.json",
    "**/.claude/**",
    ".claude/**",
]

GLOBS = {
    # 顶层这八份是英文变体，示例以 JS/TS 为主：挂在写代码的那一面
    "coding-style.md": SRC,
    "patterns.md": [*SRC, "**/package.json"],
    "agents.md": [*SRC, *SETTINGS],
    "performance.md": [*SRC, *SETTINGS, "**/package.json", "**/Cargo.toml"],
    "testing.md": TESTS,
    "security.md": [
        "**/*.py",
        "**/*.ts",
        "**/*.tsx",
        "**/*.js",
        "**/api/**",
        "**/auth/**",
        "**/acl/**",
        "**/migrations/**",
        "**/*.sql",
        ".env.example",
        "docker-compose*.yml",
    ],
    "git-workflow.md": [*SRC, ".gitignore", "**/CHANGELOG.md", "**/*.patch"],
    # 本格唯一含八枚钩子实测表的一份，见 docstring
    "hooks.md": SETTINGS,
}

MARK = "# scoped-by-rules-slim-2026-12-20"


def frontmatter(globs: list[str]) -> str:
    lines = "".join(f'  - "{g}"\n' for g in globs)
    return f"---\npaths:\n{lines}{MARK}\n---\n"


def is_unconditional(path: pathlib.Path) -> bool:
    return not path.read_text(encoding="utf-8").startswith("---\npaths:")


def strip_existing(text: str) -> str:
    if not text.startswith("---\n"):
        return text
    end = text.find("\n---\n")
    if end == -1 or MARK not in text[:end]:
        return text
    return text[end + 5 :]


def topics_with_unconditional_copy() -> set[str]:
    """盘上现在还有哪些主题存在无条件副本（按文件名，不看正文）。"""
    keep = {p.stem for p in ZH.glob("*.md") if is_unconditional(p)}
    return keep | {p.stem for p in ROOT.glob("*.md") if is_unconditional(p) and p.name not in GLOBS}


def check_precondition() -> list[str]:
    covered = topics_with_unconditional_copy()
    return sorted({pathlib.Path(name).stem for name in GLOBS} - covered)


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "--apply"
    if not ROOT.is_dir() or not ZH.is_dir():
        print(f"缺目录 {ROOT} 或 {ZH}")
        return 1
    missing = sorted(set(GLOBS) - {p.name for p in ROOT.glob("*.md")})
    if missing:
        print(f"前置不过：顶层缺文件 {missing}")
        return 1
    if mode != "--revert":
        uncovered = check_precondition()
        if uncovered:
            print(f"前置不过：转完后这些主题将无任何无条件副本 {uncovered}")
            return 1
        print("前置通过：十题在 ecc/zh/ 各有无条件副本，转完不会清零")
    changed = 0
    for name, globs in sorted(GLOBS.items()):
        path = ROOT / name
        text = path.read_text(encoding="utf-8")
        body = strip_existing(text)
        wanted = frontmatter(globs) + body if mode != "--revert" else body
        if wanted == text:
            print(f"  无变化 {name}（{len(text)} 字符）")
            continue
        changed += 1
        if mode == "--check":
            print(f"  差异 {name}：现 {len(text)} → 目标 {len(wanted)} 字符")
            continue
        path.write_text(wanted, encoding="utf-8")
        head = "已剥 frontmatter" if mode == "--revert" else f"已挂 {len(globs)} 条 paths"
        print(f"  已改 {name}：{len(text)} → {len(wanted)} 字符（{head}）")
    print(f"合计改动 {changed} 份 / 射程 {len(GLOBS)} 份 / 模式 {mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
