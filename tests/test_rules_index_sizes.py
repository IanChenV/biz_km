"""母桩分片索引里的自陈体积必须等于片实体（2026-12-24 P8 第三轮 格 37）。

为什么给「字节数」这一格立闸而不是把它删掉：`CLAUDE.md` 的规矩 26 说 `.claude/rules/**` 命中即
**整片**注入，所以母桩索引行写「`evaluation-07.md`（6662 字节，命中 …）」是读者判断「改这条路径会
换来多少上下文」的唯一入口。它没有闸，于是 2026-12-24 现量到**它已经整族失真**：

    判据  uv run pytest tests/test_rules_index_sizes.py -q -k states_the_real_size
    读数  全库 136 行索引里 **125 行**的字节数不等于片实体，合计少报 52817 字节（801052 → 748235）；
          根因是分片件当年写的是「正文编码长 + 40」的估计数（`.claude/tools/context_rules_split.py`
          里那枚 `+ 40`），它既不是实体也没闸，所以谁也没发现它整族失真

删掉数字（「按 `wc -c` 现量」）是一条出路，但那条把唯一入口换成了一句要人自己跑的命令，而这份索引
本来就是给人快速筛片用的。所以本闸选另一侧：**留住数字，并让它必须对**。代价写清楚——
今后每改一片正文就要回母桩改那枚数，这正是「自陈体积」这个设计本来就欠的账，不是闸新增的。
在册那句最接近的话住在 `docs/progress.md` 的格 35 索引行——「母文件索引字节数随之改」：它把这件事
写成了一句**动作要求**而没有任何闸，本件补的正是那一半。**明写一句否证**：动笔时我曾按会话记忆写成
「`docs/handoff/2026-12-22-在册未收口项.md` 里那句『母文件索引字节数无闸』由本件销账」，现量
`grep -rl --include='*.md' --exclude-dir=worktrees "字节数无" docs CLAUDE.md README.md .claude`
退 1（零命中）——那句引文不存在，是把上面那句动作要求记成了它的缺口陈述（`CLAUDE.md` 规矩 24
「未收口 / 仍欠 类句子要现量再写」在同一天、同一轮的第三次兑现，读数在 格 37 §4）。

三种形状都要判，因为索引行有两种写法（`（N 字节，命中 …）` 与 `（N 字节 / M 行，命中 …）`），
而**行数那一半同样会漂**：只比对字节、放行字节改而行数不改，等于让同一行里两枚数一枚真一枚假，
按规矩 10 这是不许互相顶替的。
"""

from __future__ import annotations

import re
from pathlib import Path

RULES_DIR = Path(__file__).resolve().parents[1] / ".claude" / "rules"
#: 索引行：`- \`<片>.md`（<N> 字节[ / <M> 行]，命中 …`
INDEX_RE = re.compile(r"^- `(?P<piece>[\w./\-~]+-\d{2}\.md)`（(?P<size>\d+) 字节"
                      r"(?: / (?P<lines>\d+) 行)?", re.M)


def stale_rows(index_text: str, sizes: dict[str, tuple[int, int]]) -> list[str]:
    """判据本体：返回自陈与实际不符的索引行（片名 + 差在哪）。

    `sizes` 是 `{片名: (字节, 行数)}`。三种不符分开报，因为它们要人做的事不同：
    片名不在盘上（索引指空）、字节不符、行数不符。
    """
    bad: list[str] = []
    for m in INDEX_RE.finditer(index_text):
        name = m.group("piece")
        if name not in sizes:
            bad.append(f"{name}: 索引点名了盘上不存在的片")
            continue
        size, lines = sizes[name]
        if int(m.group("size")) != size:
            bad.append(f"{name}: 索引写 {m.group('size')} 字节而实际 {size}")
        claimed_lines = m.group("lines")
        if claimed_lines is not None and int(claimed_lines) != lines:
            bad.append(f"{name}: 索引写 {claimed_lines} 行而实际 {lines}")
    return bad


def _sizes() -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    for p in RULES_DIR.glob("*-??.md"):
        text = p.read_bytes()
        out[p.name] = (len(text), text.count(b"\n"))
    return out


def test_every_mother_index_states_the_real_size() -> None:
    sizes = _sizes()
    offenders: list[str] = []
    for mother in sorted(RULES_DIR.glob("*.md")):
        if re.search(r"-\d{2}$", mother.stem):
            continue
        bad = stale_rows(mother.read_text(encoding="utf-8"), sizes)
        offenders += [f"{mother.name} → {b}" for b in bad]
    assert not offenders, "母桩索引的自陈体积与片实体不符：\n" + "\n".join(offenders)


def test_only_pieces_are_claimed_in_the_index() -> None:
    """索引行只许点片名：母桩名不带「连字符两位数字」后缀，而本闸只认带后缀的那批。

    这一发挡的是「有人把索引行的形状拿去向别处」——比如新写一行点母桩自己（那行今天不存在）——那条指针会绕过本闸，因为本闸按片名查表，
    而母桩不在 `sizes` 里，于是它会落进「盘上不存在的片」那一档并报出**错的**原因。
    """
    for mother in sorted(RULES_DIR.glob("*.md")):
        if re.search(r"-\d{2}$", mother.stem):
            continue
        for m in re.finditer(r"^- `([\w./\-~]+\.md)`（\d+ 字节",
                             mother.read_text(encoding="utf-8"), re.M):
            assert re.search(r"-\d{2}\.md$", m.group(1)), (
                f"{mother.name} 的索引行点了非片名 {m.group(1)}，本闸不判它"
            )


def test_the_judgement_has_teeth() -> None:
    """反向对照：字节不符、行数不符、片名不在盘上，三种都要红（构造输入，不落盘）。"""
    sizes = {"x-01.md": (1000, 20)}
    assert stale_rows("- `x-01.md`（999 字节，命中 `a`）", sizes) == \
        ["x-01.md: 索引写 999 字节而实际 1000"]
    assert stale_rows("- `x-01.md`（1000 字节 / 19 行，命中 `a`）", sizes) == \
        ["x-01.md: 索引写 19 行而实际 20"]
    assert stale_rows("- `x-02.md`（1000 字节，命中 `a`）", sizes) == \
        ["x-02.md: 索引点名了盘上不存在的片"]
    # 正对照：两枚数都对，且「只写字节不写行」那种写法也必须放行（否则闸门会逼着全树改形状）
    assert stale_rows("- `x-01.md`（1000 字节 / 20 行，命中 `a`）", sizes) == []
    assert stale_rows("- `x-01.md`（1000 字节，命中 `a`）".replace("999", "1000"), sizes) == []
