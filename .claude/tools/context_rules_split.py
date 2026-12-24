"""按 paths 粒度切分 .claude/rules/*.md：内容逐字搬移，一字不删不改。

为什么做这件事：单份 path-scoped 规则可达 4.1 万–14.5 万字节，而命中即**整份**注入——
改 `src/kb/api/ops.py` 会把 14.5 万字节全进上下文，哪怕那一次只用到其中一个小节。
切分不动一句规矩，只动「哪一片在什么路径命中时才进上下文」。

五条规矩：
  1. 母文件只留 frontmatter（**原 paths 一字不动**）+ 原前言 + 一份合并索引：
     每片一行，带字节、命中路径、以及该片内全部小节名。小节名留在母文件是硬要求——
     `pointer_check.py` 与 `heading_check.py` 的解析点是母文件，名字一旦被整片带走，
     别处按小节名指过来的指针就指空，而那在 `make test` 里一个字都不红。
  2. 每个正文块原样搬进某一片；同一片不超过 MAX_BYTES 字节；``` 围栏内绝不断块。
  3. 片的 paths 由片内反引号点名的代码路径自动折算；折不出就继承母 paths（散文纪律片）。
  4. 写完自证：原文件每个块必须在输出里逐字出现，且出现次数不超过原文。
  5. 索引里的命中路径只显前 INDEX_GLOBS 枚（余者记数）：母桩自己也会被注入，
     把每片的全部 glob 抄进桩里等于用上下文买一份地图——21 片的桩曾因此占 14.3k 字符。
  6. **片不许是死片**：折出来的 glob 逐枚问「仓库里有文件命中吗」，全死就退回母 paths。
     2026-12-22 实测到一枚：`MAX_BYTES=5000` 时 `agent-08` 只折出 `src/kb/tools/period.py`
     与 `src/kb/tools/kb_search.py`，而那两条真名住在 `src/kb/services/agent/tools/` 下——
     散文里的短写被 `normalize()` 补错了前缀，于是那一片永不注入。死 glob 的闸同时在
     `context_rules_check.py`（按现树复扫），写盘前也断言一次。

用法：`python3 .claude/tools/context_rules_split.py`（在仓库根跑，幂等——重跑会覆盖同名片）。
配套校验件：`.claude/tools/context_rules_check.py`。
"""

import fnmatch
import pathlib
import re

SRC = pathlib.Path(".claude/rules")
MAX_BYTES = 6000
#: 低于这个字节数的册子整册注入比拆开便宜（拆开的桩 + 前几片就接近原体积）。
#: 30,000 时 generation / environment / indexing 三册整册在场，最坏格 `src/kb/api/chat.py`
#: 里 `generation.md` 一枚就占 14.7k 字符；降到 18,000 把这三册纳进切分。
MIN_SPLIT = 18000
#: 母桩的分片索引里每片最多显几枚命中路径（多余的记成「另 N 枚」）。
INDEX_GLOBS = 3
SPLIT_DATE = "2026-12-22"

CODE_ROOTS = ("src", "tests", "frontend", "migrations", "tools")
KB_AREAS = (
    "services",
    "api",
    "core",
    "db",
    "llm",
    "vectorstore",
    "evaluation",
    "workers",
    "processes",
    "tools",
    "domain",
)
ROOT_FILES = ("Makefile", "docker-compose.yml", "pyproject.toml", ".env.example", "uv.lock")

#: 块内点名了整棵 `src/kb/services/` 时不照抄——那一枚 glob 命中 112 个代码文件，
#: 一张图说「这一片讲的是 MCP 与 agent 两层」不该让全仓 services 改动都为此付 8.5k 字符。
#: 换成块内真正讲的那两个包。**这是人工裁决不是算法**：`context_rules_check.py` 的
#: 死 glob 闸与本文件末尾的守恒断言都仍按片内文字判，改这行要连同那段块一起重读。
GLOB_OVERRIDE = {
    "src/kb/services/**": ("src/kb/services/mcp/**", "src/kb/services/agent/**"),
}


def apply_override(globs):
    out = []
    for g in globs:
        out.extend(GLOB_OVERRIDE.get(g, (g,)))
    return out


def repo_files():
    """仓库里的相对路径清单（与 `context_rules_check.py` 同一套排除口径）。"""
    root = pathlib.Path.cwd()
    skip = {".git", ".venv", "node_modules", "__pycache__"}
    out = []
    for p in root.rglob("*"):
        if not p.is_file() or (set(p.relative_to(root).parts) & skip):
            continue
        s = str(p.relative_to(root))
        if ".claude/worktrees" in s or ".claude/_backup_" in s:
            continue
        out.append(s)
    return out


_FILES = repo_files()


def glob_hits(glob):
    """一枚 glob 是否真命中仓库里的文件——命不中的片**永远不会被注入**，等于静默丢规则。"""
    g = glob.replace("\\", "/")
    if g.endswith("/**"):
        return any(f.startswith(g[:-3] + "/") for f in _FILES)
    if "**" in g:
        pre = g.split("**")[0].rstrip("/")
        tail = g.split("**")[-1].lstrip("/")
        cand = [f for f in _FILES if f.startswith(pre + "/")] if pre else _FILES
        return any(fnmatch.fnmatch(f[len(pre) + 1:] if pre else f, tail) for f in cand)
    return any(fnmatch.fnmatch(f, g) for f in _FILES)


def keep_live(globs, parent):
    """按片内文字折出来的路径可能指向不存在的文件（散文写 `tools/period.py`，
    实住在 `services/agent/tools/period.py`）——那种 glob 折出来是一枚**死闸**：
    该片永不注入。死枚一律丢掉，全死就退回母 paths（宁可多注入也不能静默丢规矩）。"""
    live = [g for g in globs if glob_hits(g)]
    return live or list(parent)

_AREAS = "|".join(KB_AREAS)
PATH_RE = re.compile(
    "(?:src/kb/|src/|tests/|frontend/|migrations/|docs/)?"
    "(?:[\\w{}.*-]+/)+[\\w{}.*-]+\\.(?:py|md|ts|tsx|vue|toml|yml|json|html)"
    + "|(?:src/kb/)?(?:%s)/\\*\\*(?:/[\\w{}.*-]+)*" % _AREAS
    + "|\b(?:%s)\b" % "|".join(ROOT_FILES)
)


def expand_braces(text):
    m = re.search(r"\{([^{}]*)\}", text)
    if not m:
        return [text]
    head, tail = text[: m.start()], text[m.end() :]
    out = []
    for part in m.group(1).split(","):
        out.extend(expand_braces(head + part.strip() + tail))
    return out


def normalize(raw):
    if raw.startswith("docs/"):
        return None
    for area in KB_AREAS:
        if raw.startswith(area + "/") or raw == "src/kb/" + area:
            raw = "src/kb/" + raw
            break
    if raw.startswith("src/") and not raw.startswith("src/kb/") and "/kb/" not in raw:
        raw = raw.replace("src/", "src/kb/", 1)
    return raw


def globs_of(block_text, parent_paths):
    found = set()
    for span in re.findall(r"`([^`\n]+)`", block_text):
        for cand in expand_braces(span.strip()):
            cand = cand.split(":")[0].strip("`")
            if not PATH_RE.fullmatch(cand):
                continue
            n = normalize(cand)
            if n is None:
                continue
            if n.startswith(CODE_ROOTS) or n in ROOT_FILES:
                found.add(n)
    keep = sorted(found, key=len)[:14]
    return keep or list(parent_paths)


def parse(text):
    fm = ""
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if m:
        fm = m.group(1)
        text = text[m.end() :]
    lines = text.splitlines()
    preface, blocks, head_chain = [], [], []
    buf = []
    i = 0

    def flush():
        nonlocal buf
        if buf:
            body = "\n".join(buf).strip("\n")
            if body.strip():
                blocks.append(body)
        buf = []

    fence = False
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith("```"):
            fence = not fence
            buf.append(line)
            i += 1
            continue
        if fence:
            buf.append(line)
            i += 1
            continue
        if not line.strip():
            i += 1
            if buf:
                buf.append(line)
            continue
        if re.match(r"^#{1,4} ", line):
            flush()
            while head_chain and (head_chain[-1][1] >= len(line) - len(line.lstrip("#"))):
                head_chain.pop()
            level = len(line) - len(line.lstrip("#"))
            head_chain.append((line.strip("# ").strip(), level))
            buf.append(line)
            i += 1
            continue
        if re.match(r"^> ", line) and not blocks and not buf:
            preface.append(line)
            i += 1
            continue
        if re.match(r"^[-*] ", line) and blocks:
            flush()
        buf.append(line)
        i += 1
    flush()
    return fm, preface, blocks, text


#: 明示指针的形状沿用 `docs/progress/tools/rules-slim/pointer_check.py`（只认「`X.md`…「Y」…节」）。
POINTER_RE = re.compile(r"`([\w./\-~]+\.md)`[^「」。；]{0,8}「([^」…\n]+)」[^「」。；]{0,10}节")
#: 扫入站指针的来源：注入路径 + 台账 + 外迁读数（那里也按小节名往回指）。
POINTER_SRC = (
    ("CLAUDE.md",),
    (".claude/rules", "*.md"),
    (".claude/skills", "*/SKILL.md"),
    ("docs/progress", "*.md"),
    ("docs/progress/rules-readings", "*.md"),
    ("docs/handoff", "*.md"),
)


def inbound_sections():
    """每份 rules 被外部按名点到的**小节名**清单。

    为什么分片必须读这张表：`section_of` 只取块内**首行**，而本仓大量「小节」其实是块内的
    加粗引导句——正文搬进片后，母桩里就再没有那个名字，`pointer_check.py` 会把这条指针判成指空
    （2026-12-22 实测两枚：`ingest.md`「受理侧的去重窗口」、`evaluation.md`「本轮已实测的服务端读数」）。
    故这些名字**逐字回抄进母桩**，让桩自己成为可解析的落点，而不是靠给旧闸打补丁蒙过去。
    """
    root = pathlib.Path.cwd()
    out = {}
    for entry in POINTER_SRC:
        base = root / entry[0]
        files = [base] if len(entry) == 1 else sorted(base.glob(entry[1]))
        for f in files:
            for m in POINTER_RE.finditer(f.read_text(encoding="utf-8")):
                out.setdefault(pathlib.Path(m.group(1)).name, set()).add(m.group(2).strip())
    return out


INBOUND = inbound_sections()


def section_of(block):
    """索引里那行小节名：只取块内已有的字面，不概括、不改写。"""
    first = block.splitlines()[0].strip()
    m = re.match(r"^#{1,4} (.+)$", first)
    if m:
        return m.group(1).strip()
    m2 = re.search(r"\*\*([^*]{4,60})\*\*", block)
    if m2:
        return m2.group(1).strip()
    return re.sub(r"^[-*]\s+", "", first)[:60].strip()


def chunkify(blocks):
    chunks, cur, size = [], [], 0
    for b in blocks:
        n = len(b.encode()) + 1
        if cur and size + n > MAX_BYTES:
            chunks.append(cur)
            cur, size = [], 0
        cur.append(b)
        size += n
    if cur:
        chunks.append(cur)
    return chunks


def yaml_paths(paths):
    out = ["paths:"]
    for p in paths:
        out.append('  - "%s"' % p)
    return "\n".join(out)


def main():
    report = []
    for src in sorted(SRC.glob("*.md")):
        size = src.stat().st_size
        if size < MIN_SPLIT:
            report.append((src.name, size, 0, 0))
            continue
        raw = src.read_text(encoding="utf-8")
        fm, preface, blocks, _ = parse(raw)
        m = re.search(r'paths:\n((?:\s+-\s+"[^"]+"\n?)+)', fm)
        parent = re.findall(r'"([^"]+)"', m.group(1)) if m else []
        chunks = chunkify(blocks)
        stem = src.stem
        made = []
        for idx, ch in enumerate(chunks, 1):
            gp = keep_live(
                apply_override(sorted({g for b in ch for g in globs_of(b, [])}, key=len)[:12]),
                parent,
            ) or parent
            name = "%s-%02d.md" % (stem, idx)
            body = [
                "---",
                yaml_paths(gp),
                "---",
                "# %s · 第 %02d 片（自动分片，内容逐字搬自 `%s`）" % (stem, idx, src.name),
                "",
                "> 母文件 `%s` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。" % src.name,
                "",
            ]
            body += ["", *preface] if idx == 1 and preface else []
            body += ["", *ch]
            # 先攒在内存里：断言没过就不落盘，避免半棵分片树（比「没分片」更难复核）
            text = "\n".join(body).rstrip() + "\n"
            made.append(
                (
                    name,
                    # 索引那枚字节数取**文件实体**，不再取「正文 + 40」的估计数。理由（2026-12-24
                    # 格 37 现量）：估计数在 136 行索引上合计少报 52817 字节（801052 → 748235），
                    # 且它与实体的偏差不是常数（前缀 `paths:` 长短不一），于是母桩里那列数既不能
                    # 相加也不能比较。`tests/test_rules_index_sizes.py` 按实体判——闸抓不住生成器，
                    # 所以让生成器跟闸同口径，否则重跑一次分片就把自己的闸改红。
                    len(text.encode("utf-8")),
                    gp,
                    ch,
                    text,
                )
            )
        # 母文件改为索引桩
        title_m = re.search(r"^# (.+)$", raw, re.M)
        stub = [
            "---",
            yaml_paths(parent),
            "---",
            "# %s" % (title_m.group(1) if title_m else stem),
            "",
            *(preface or []),
            "",
            "> **本文件已于 %s 做分片**：正文逐字搬进同目录 `%s-NN.md`，" % (SPLIT_DATE, stem),
            "> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，",
            "> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。",
            "> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。",
            "",
            "## 分片索引",
            "",
            "> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，",
            "> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。",
            "> 路径只列前 %d 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。" % INDEX_GLOBS,
            "",
        ]
        for name, nbytes, gp, ch, _ in made:
            shown = ", ".join("`%s`" % g for g in gp[:INDEX_GLOBS])
            more = "，另 %d 枚见片内" % (len(gp) - INDEX_GLOBS) if len(gp) > INDEX_GLOBS else ""
            stub.append("- `%s`（%d 字节，命中 %s%s）" % (name, nbytes, shown, more))
            stub.append("  → %s" % " / ".join(section_of(b) for b in ch))
        # 外部按名点过来、而片首行里没有的名字，逐字回抄进母桩（理由见 `inbound_sections`）。
        def flat(s):
            return s.replace("\n", "").replace(" ", "").replace("`", "").replace("*", "").replace("#", "")

        pool_stub = flat("\n".join(stub))
        orphans = []
        for sect in sorted(INBOUND.get(src.name, ())):
            if flat(sect) in pool_stub:
                continue
            where = next((n for n, _b, _g, _c, t in made if flat(sect) in flat(t)), "")
            orphans.append("「%s」%s" % (sect, "→ `%s`" % where if where else "（族内未寻得）"))
        if orphans:
            stub += ["", "- 别处按名指过来、而不在任何片首行的块内引导句：%s。" % "、".join(orphans)]
        stub_text = "\n".join(stub).rstrip() + "\n"

        # 自证（**写盘之前**）：每个原块逐字在场，且出现次数不超过原文。
        # 只对分片正文比次数——桩的分片索引本来就按设计复述小节名，把它算进 corpus 会假报重复。
        corpus = "\n".join(t for *_, t in made)
        bad = [b for b in blocks if b not in corpus]
        dup = [b for b in blocks if corpus.count(b) > raw.count(b)]
        assert not bad, "%s 丢了 %d 块" % (src.name, len(bad))
        assert not dup, "%s 有块出现次数超过原文" % src.name
        dead = [n for n, _b, gp, _c, _t in made if gp and not any(glob_hits(g) for g in gp)]
        assert not dead, "%s 有死片（永不注入）：%s" % (src.name, ", ".join(dead))
        for name, _nbytes, _gp, _ch, text in made:
            (SRC / name).write_text(text, encoding="utf-8")
        src.write_text(stub_text, encoding="utf-8")
        report.append((src.name, size, len(made), sum(x[1] for x in made)))
    print("%-22s %9s %5s %9s" % ("文件", "原字节", "片数", "分片字节"))
    for r in report:
        print("%-22s %9d %5d %9d" % r)


main()