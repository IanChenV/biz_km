"""Rules 精简的按次注入成本量具：改一个代码文件，平均会被动注入多少字符的规则。

为什么不用「文件数 / 总字符」当结论：paths 是命中面，一份 65k 字符的册命中 3 个文件，
与一份 9k 字符的册命中 3 个文件，省的完全不是一个量级。所以本工具量的是**逐文件加权**：
对每个代码文件，把它的 paths 命中的那些 rules 册的字符数加起来，再取平均 / 中位 / 最坏。

字符一律 python `len()`（CJK 在 `wc -c` 里是三个字节一个码位，两数不可互换）。
glob 语义是近似：`**` 按「零或多段」手工展开，`*` 用 fnmatch——与真实加载器的实现
未必逐字相同，因此本工具交的是**趋势量**而不是契约读数（格 8 在册项另记「注入行为
只能由下一个新会话自证」）。

用法：python3 docs/progress/tools/rules-slim/injection_cost.py [--with-frontend] [规则目录]
"""

import fnmatch
import pathlib
import statistics
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[4]
CODE_EXT = {".py", ".ts", ".vue", ".js", ".tsx"}
TOP_DIRS = {"src", "tests", "migrations"}
LOOSE = {"Makefile", "pyproject.toml", ".env.example", "uv.lock", ".python-version"}


def matches(pattern: str, rel: str) -> bool:
    if pattern.endswith("/**"):
        pre = pattern[:-3]
        return rel.startswith(pre + "/") if pre else True
    if "**" in pattern:
        segs = pattern.split("**")
        rest = rel
        for i, s in enumerate(segs):
            if s == "":
                continue
            if i == 0:
                idx = rest.find("/")
                first = rest if idx < 0 else rest[: idx + 1]
                if not fnmatch.fnmatch(first, s if s.endswith("/") else s + "/") and (
                    not fnmatch.fnmatch(rest, s)
                ):
                    return False
                rest = rest[len(first) :] if idx >= 0 else ""
            else:
                tail = s.lstrip("/")
                parts = rest.split("/")
                if not any(fnmatch.fnmatch("/".join(parts[k:]), tail) for k in range(len(parts))):
                    return False
                rest = ""
        return True
    return fnmatch.fnmatch(rel, pattern)


def paths_of(text: str) -> list[str] | None:
    """frontmatter 的 paths 列表；首字节不是 `---\\n` 时返 None（那等于无条件注入）。"""
    if not text.startswith("---\n"):
        return None
    body = text.split("---\n", 2)
    if len(body) < 3:
        return None
    return [
        ln.strip()[2:].strip().strip('"').strip("'")
        for ln in body[1].splitlines()
        if ln.strip().startswith("- ")
    ]


def is_code_file(rel: str, with_frontend: bool) -> bool:
    """口径：src/tests/migrations 的代码文件、顶层构建件、docker*；前端按旗标选加。"""
    suffix = pathlib.PurePosixPath(rel).suffix
    top = rel.split("/")[0]
    if with_frontend and top == "frontend" and suffix in CODE_EXT:
        return True
    if top in TOP_DIRS and (suffix in CODE_EXT or rel.endswith(".py")):
        return True
    return rel in LOOSE or top.startswith("docker")


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    with_frontend = "--with-frontend" in sys.argv[1:]
    rules_dir = pathlib.Path(args[0]) if args else ROOT / ".claude/rules"

    tracked = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True
    ).stdout.splitlines()
    code = [rel for rel in tracked if is_code_file(rel, with_frontend)]

    rules = sorted(rules_dir.glob("*.md"))
    unscoped: list[str] = []
    cost = dict.fromkeys(code, 0)
    total_chars = total_lines = total_paths = 0
    for f in rules:
        text = f.read_text(encoding="utf-8")
        ps = paths_of(text)
        total_chars += len(text)
        total_lines += text.count("\n") + 1
        if ps is None:
            unscoped.append(f.name)
            ps = []
        total_paths += len(ps)
        for c in code:
            if any(matches(p, c) for p in ps):
                cost[c] += len(text)

    values = [cost[c] for c in code]
    print(f"规则目录: {rules_dir}")
    print(f"rules 份数: {len(rules)} / 总字符: {total_chars} / 总行数: {total_lines}")
    print(f"paths 条目合计: {total_paths} / 无 frontmatter（无条件注入）: {unscoped or '无'}")
    print(f"代码文件数: {len(code)}（含前端: {with_frontend}）")
    print(f"平均注入字符: {round(sum(values) / len(values))}")
    print(f"中位: {statistics.median(values)} / 最坏: {max(values)} / 最好: {min(values)}")
    hit = [v for v in values if v]
    print(f"命中至少一格的: {len(hit)}/{len(code)}，其平均 {round(sum(hit) / len(hit))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
