"""把 ~/.claude/rules/common/ 十份从「每会话无条件注入」改成「命中工程面才注入」（可复跑、可回退）。

用户 2026-12-20 裁定的第二半（第一半是「真建钩子」，见格 12）。

为什么必须有脚本而不是手改：frontmatter **必须从第 0 字节开始**——本册格 2 修的就是「首字节是换行
导致 paths 从不生效」，而那种坏法完全静默（文件读起来一切正常，注入清单里就是没有它）。手改十份
yaml 缩进正是最容易造出这种「看着对、实际无条件」的形状的地方。

glob 设计的承重判断（写在这里，不要只留在脑子里）：这十份是**语言无关内核**，没有天然路径。
所以不硬造「按主题分目录」的假 glob，而是给每份它**实际被用到的那些面**：写代码时注入 coding-style
与 patterns，跑测试面时注入 testing，碰鉴权/迁移/DDL 时注入 security。git-workflow 与 agents 挂在
源码面上——它们的触发时机（提交、派发智能体）就发生在刚编辑完代码之后，而这正是「读到一个 .py」
之后。`hooks.md` 唯一挂到设置文件面上。

**代价必须说清**：在一个满是源码的仓里（本仓 460 个 `.py`），编码会话照样会注入其中大部分，
省下的是「纯文档/规划会话」那一档。真实读数见台账格 14 的注入集前后对照，不在这里自夸。

安全前提（本册现量）：转走之后**每个主题仍留有无条件副本**——八题各留 2 份（顶层 + `ecc/zh/`），
`code-review` 与 `development-workflow` 各留 1 份（`ecc/zh/`）。没有任何主题因本格归零。

用法：
  python3 scope_common_rules.py            # 写盘
  python3 scope_common_rules.py --check     # 只报差异
  python3 scope_common_rules.py --revert    # 剥掉本脚本加的 frontmatter（回退）
退出码：0 成功/无变化；1 有文件不满足前置（如首字节异常）。
"""

import pathlib
import sys

COMMON = pathlib.Path.home() / ".claude" / "rules" / "common"

# 语言无关的源码面：改到任何一门语言的代码就该想起编码内核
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
]

GLOBS = {
    "coding-style.md": SRC,
    "patterns.md": SRC,
    "code-review.md": [*SRC, "**/CLAUDE.md", "docs/**"],
    "development-workflow.md": [*SRC, "docs/**", "**/Makefile"],
    "git-workflow.md": [*SRC, ".gitignore", "**/CHANGELOG.md"],
    "agents.md": [*SRC, "**/.claude/**", ".claude/**"],
    "performance.md": [*SRC, "**/package.json", "**/vite.config.*", "**/Cargo.toml"],
    "testing.md": TESTS,
    "security.md": [
        "**/*.py",
        "**/*.ts",
        "**/*.tsx",
        "**/*.js",
        "**/*.go",
        "**/*.rs",
        "**/api/**",
        "**/auth/**",
        "**/acl/**",
        "**/migrations/**",
        "**/*.sql",
        ".env.example",
        "docker-compose*.yml",
    ],
    "hooks.md": ["**/settings.json", "**/settings.local.json", "**/.claude/**", ".claude/**"],
}

MARK = "# scoped-by-rules-slim-2026-12-20"


def frontmatter(globs: list[str]) -> str:
    lines = "".join(f'  - "{g}"\n' for g in globs)
    return f"---\npaths:\n{lines}{MARK}\n---\n"


def strip_existing(text: str) -> str:
    """剥掉本脚本自己加的那段（靠 MARK 认，不靠通用 yaml 解析——避免误伤手写的 frontmatter）。"""
    if not text.startswith("---\n"):
        return text
    end = text.find("\n---\n")
    if end == -1 or MARK not in text[:end]:
        return text
    return text[end + 5 :]


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "--apply"
    if not COMMON.is_dir():
        print(f"缺目录 {COMMON}")
        return 1
    missing = sorted(set(GLOBS) - {p.name for p in COMMON.glob("*.md")})
    if missing:
        print(f"前置不过：common/ 下缺文件 {missing}")
        return 1
    changed = 0
    for name, globs in sorted(GLOBS.items()):
        path = COMMON / name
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
