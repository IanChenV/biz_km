"""Rules 精简阶段四/五的逐字重复复扫：同一棵树（或备份树）里跨文件重复的句子有几组。

口径与 §0 的审计初稿一致，否则前后不可比：
- 归一化 = 去掉空白、反引号、星号、中英文方括号；取长度 ≥18 码位的句子（按中英句末标点切）。
- 每组 = 归一化后 md5 相同、且**出现在至少两个不同文件**的一串文本。
- 分两栏报：全树组数、以及**落在无条件注入文件里**的组数。后者才是每会话真花钱的重复，
  前者含按需加载的册子（格 4 之后那一族占了大头）。

无条件注入的判定与加载器实测同形（格 10：自报集合与「首字节不是 `---\\n`」的机械集合
双向差为空），所以这里直接按首字节判。

用法：python3 docs/progress/tools/rules-slim/dup_check.py <规则目录> [...]
"""

import hashlib
import pathlib
import re
import sys
from collections import defaultdict

SENT = re.compile(r"[^。；;！!？?\n]{18,}")
STRIP = re.compile(r"[\s`*\[\]「」【】“”\"']+")


def sentences(path: pathlib.Path) -> set[str]:
    text = STRIP.sub("", path.read_text(encoding="utf-8", errors="replace"))
    return {s for s in (x.strip() for x in SENT.findall(text)) if len(s) >= 18}


def digest(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def check(root: pathlib.Path) -> int:
    files = sorted(root.rglob("*.md"))
    owner: dict[str, set[str]] = defaultdict(set)
    text_of: dict[str, str] = {}
    for f in files:
        for s in sentences(f):
            k = digest(s)
            owner[k].add(str(f.relative_to(root)))
            text_of.setdefault(k, s)
    groups = {k: v for k, v in owner.items() if len(v) > 1}
    uncond = {
        str(f.relative_to(root))
        for f in files
        if not f.read_text(encoding="utf-8", errors="replace").startswith("---\n")
    }
    in_uncond = {k: v for k, v in groups.items() if len(v & uncond) > 1}
    print(f"{root}: {len(files)} 份 / 无条件注入 {len(uncond)} 份")
    print(f"  跨文件逐字重复：全树 {len(groups)} 组 / 两份皆无条件注入 {len(in_uncond)} 组")
    pairs: dict[tuple[str, str], int] = defaultdict(int)
    for v in in_uncond.values():
        a, b = sorted(v)[:2]
        pairs[(a, b)] += 1
    for (a, b), n in sorted(pairs.items(), key=lambda kv: -kv[1])[:6]:
        print(f"    {n:>4} 组  {a}  ↔  {b}")
    return 0


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    roots = [pathlib.Path(a).expanduser() for a in args] or [pathlib.Path(".claude/rules")]
    for r in roots:
        if not r.exists():
            print(f"（跳过不存在的目录 {r}）")
            continue
        check(r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
