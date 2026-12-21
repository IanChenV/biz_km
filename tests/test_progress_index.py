"""进度索引 `docs/progress.md` 与台账册文件必须同源——这族断言是 2026-12-21 现量出来的产物。

**为什么现在才有这枚闸**：`docs/progress.md` 开头写着「台账每完成一步就更新，和该步代码同提交」，
而 P8 第三轮的格 1~4 各有一次代码提交、各写了台账正文，**索引里连那一册的行都没有**（判据
`git log --oneline -5 -- docs/progress.md` 与那四发的提交时间对不上）。后果不是格式问题：只读索引
的人（含被压缩后回来接续的会话）在那四格里会认为当前轮还是 P8 第二轮，于是去找一册根本没有的
未勾项。同族还量到一条更硬的：**没有任何测试读 `docs/progress.md` 或 `README.md`**——判据两条

    grep -rn "progress\\.md|README\\.md" tests/*.py | grep "Path|read_text|open("
    grep -rln "docs/progress.md|README\\.md" tests/*.py | xargs grep -ln "read_text|open("

两通都在本文件落地前跑过，均**空**。对照 `docs/api.md`：那一本有 `tests/test_api_docs.py` 按运行时
路由树 + AST 错误码双向对拍。所以「代码会红，文档不会」在本仓不是修辞，而是这一格要拆掉的东西。

**射程为什么只到轮次台账**（在册的下一格）：glob 取 `p?-round*.md` 与 `p0-p5.md` 两族而不是整个
`docs/progress/*.md`。放宽到整棵本来更有价值——它当场会抓到一枚真实存在的意外文件（见台账
`docs/progress/p8-round3.md` 格 7「一枚意外入库的文件」那条），但那枚文件该被**处置**而不是被
**登记**：把一个装着凭据形状的文件名写进测试的白名单，等于用闸把它洗成合理存在。所以本文件先钉
「轮次台账必须在索引里」，等那格处置完再把 glob 换成整棵目录 + 点名例外。

**断言只比「文件名是否被提到」，不比内容**：内容对拍会退化成抄一遍台账（第二份真值源，规矩 10
禁的那一格）。这里成立的是结构事实：开了册却没在索引落一行 → 红。
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
INDEX_PATH = REPO_ROOT / "docs" / "progress.md"
LEDGER_DIR = REPO_ROOT / "docs" / "progress"

#: 轮次台账的两种名字形状：`p8-round3.md` / `p6-round2-readings.md` / `p0-p5.md`。
#: 刻意不含 `rules-slim-*.md` 那类配置面笔记——它们不是轮次，是否该进索引由各自那册的收口格裁定。
_ROUND_LEDGER = re.compile(r"^p\d+(?:-round[-\w]*|-p\d+)\.md$")

#: 索引里标「当前轮」的那一枚状态词。写成常量是因为断言要数它的**枚数**，
#: 而索引里同族还有「上一轮（册内仍有未勾项）」「再上一轮」等——只有这一枚必须唯一。
_CURRENT_MARK = "当前轮（进行中）"


def _round_ledgers() -> tuple[str, ...]:
    """目录里现存的轮次台账册名（不含后缀）。"""
    return tuple(
        sorted(path.stem for path in LEDGER_DIR.glob("*.md") if _ROUND_LEDGER.match(path.name))
    )


def _round_number(stem: str) -> int:
    """从册名取轮次编号。**抓不到就抛而不是返回 0**：返回 0 会让「最大轮次」那格在
    glob 与正则走偏时静默放行（0 永远不比真值大，于是断言变成恒真）。"""
    match = re.match(r"^p(\d+)", stem)
    if match is None:
        raise AssertionError(f"册名不符合轮次台账的形状：{stem}")
    return int(match.group(1))


def test_the_index_lists_every_round_ledger() -> None:
    """每一册轮次台账都必须在索引里有一行——开册那一格就该落，不等闭环格。"""
    ledgers = _round_ledgers()
    assert ledgers, "glob 一枚都没抓到，先确认路径而不是改断言"
    text = INDEX_PATH.read_text(encoding="utf-8")
    listed = set(re.findall(r"`progress/([A-Za-z0-9._-]+)\.md`", text))
    missing = sorted(name for name in ledgers if name not in listed)
    assert not missing, (
        f"这些台账册在 `docs/progress.md` 里没有行：{missing}。"
        "补它不是收尾动作——只读索引的人会把当前轮认成上一册。"
    )


def test_the_index_names_no_missing_ledger() -> None:
    """反向：索引提到的 `progress/*.md` 必须真存在（改了册名而索引留旧名 = 死链）。"""
    text = INDEX_PATH.read_text(encoding="utf-8")
    referenced = set(re.findall(r"`progress/([A-Za-z0-9._-]+)\.md`", text))
    present = {path.stem for path in LEDGER_DIR.glob("*.md")}
    dead = sorted(referenced - present)
    assert not dead, f"索引指向不存在的台账册：{dead}"


def test_exactly_one_ledger_is_marked_current() -> None:
    """「只允许一格是进行中」那句写在索引的状态词表里，今天由本发守着而不是由人记得改。"""
    text = INDEX_PATH.read_text(encoding="utf-8")
    marked = [line for line in text.splitlines() if line.startswith("|") and _CURRENT_MARK in line]
    assert len(marked) == 1, (
        f"标了「{_CURRENT_MARK}」的行有 {len(marked)} 枚（应为 1）："
        f"{[line[:60] for line in marked]}"
    )


def test_the_current_round_row_points_at_an_existing_ledger() -> None:
    """当前轮那一行点名的册必须存在，且它就是轮次台账里编号最大的那册。"""
    text = INDEX_PATH.read_text(encoding="utf-8")
    row = next(line for line in text.splitlines() if line.startswith("|") and _CURRENT_MARK in line)
    match = re.search(r"`progress/([A-Za-z0-9._-]+)\.md`", row)
    assert match is not None, f"当前轮那一行没有点名任何册：{row[:80]}"
    name = match.group(1)
    assert _ROUND_LEDGER.match(f"{name}.md"), f"当前轮指向的不是轮次台账：{name}"
    numbers = [_round_number(stem) for stem in _round_ledgers()]
    current = _round_number(name)
    assert current == max(numbers), (
        f"索引说当前轮是 {name}，而目录里轮次编号最大的是 P{max(numbers)} 那族——开新册忘了换指针。"
    )
