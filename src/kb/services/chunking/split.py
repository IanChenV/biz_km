"""切分原语：只做「按边界切」，不看章节、不赋序号、不碰存储。

这里的每个函数都能被单独喂一段文本验证，这是把切分拆出来的唯一理由：`engine.py` 负责
「哪些内容属于同一块」，本模块只负责「一段内容从哪里断开」。两者混在一起时，任何一处预算
改动都要重跑整套章节场景，而切分本身的丢字错误恰恰在那些场景里最难看出来。

四条口径：

- **不丢字**是硬约束：`"".join(split_prose(text))` 必须等于原文（纯空白正文除外，那本来
  就没有可检索内容，判空归 `serialize.has_retrievable_text`）。宁可出一块超预算的原子单元，
  也不裁单元格、不裁代码行——截断让一部分内容永久检索不到，且报告里不会有任何异常。
- **预算只按估算 token 算**（`tokens.ESTIMATOR_V1`），字节闸在 `engine` 装配完成后统一判。
- **累加计数只会高估不会低估**：拼接两片时，只有「前片以字母数字结尾且后片以字母数字开头」
  才会让真实 token 数小于两片之和（合并成一个 ASCII 段），其余情况严格相等。所以贪心装箱
  用累加值判预算，块只会偏小，不会越界。
- **表格的行序由 `serialize.node_lines` 决定**（表头、逐行、caption 在最后）。本模块只切它
  返回的行，行数对不上就抛错——那是行渲染规则漂移的构造期哨兵，比让某几行静默不进检索好。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from ...db.models.enums import ChunkKind
from ...services.parsing import node_lines
from ...services.parsing.ir import ListBlock, Table
from .draft import SECTION_PATH_MAX_CHARS
from .tokens import ASCII_RUN_CHARS, estimate_token_count

__all__ = [
    "KINDS_WITH_HEADING_PREFIX",
    "TableGroup",
    "clip_to_width",
    "compose_chunk_text",
    "group_table",
    "list_item_prefix",
    "project_section",
    "render_list_items",
    "split_prose",
]

#: 块首拼叶子标题的形态。表格与代码不在其列：表头 / caption / 代码本身已经说明了内容，
#: 再加一行标题只是把同一个字符串重复进 BM25 语料，稀释词频。
KINDS_WITH_HEADING_PREFIX = frozenset({ChunkKind.TEXT, ChunkKind.LIST, ChunkKind.IMAGE_CAPTION})

#: 标题与正文之间的空行。做成常量是因为 `Chunk.text` 的形状是契约：改它等于改全库摘要
_HEADING_GAP = "\n\n"
#: 一级列表的缩进单位；`ListBlock.depth` 从 1 起，所以缩进是 `(depth - 1)` 份
_LIST_INDENT = "  "
#: 句子边界。刻意不含 ASCII 句点：`3.5` 与 `v1.2` 里的点不是句子边界，英文长句退化到
#: 按空白切即可，代价只是切点不如中文精确，不会丢字。
_SENTENCE_BOUNDARY = re.compile(r"(?<=[。！？；!?;\n])")
#: 切分原子的四类：下划线连接的标识符（不可分）、单个 `_`（分隔符，成本 1）、
#: 单个空白（0）、单个其他码位（1）。
#:
#: `_` 归进标识符而不是「其他码位」是刻意的：`long_identifier_here` 被劈成
#: `long_` + `identifier_here` 与劈进单词中间一样毁检索——下划线名是一个整体，而按 `_`
#: 断开对估算器是成本中性的（`cost("a_")+cost("b") == cost("a_b")`）。标识符必须**以字母
#: 数字开头**：`_private` 里前导的 `_` 在上文里通常是分隔符而不是名字的一部分，让它并进
#: 前一个原子会让那个原子凭空变贵、把整段挤出预算，实测就是把 `long_identifier_here`
#: 拆到了两块里。连续的 `_` 与首 `_` 各自成原子，`finditer` 因此覆盖每一个码位，不丢字。
_ATOM = re.compile(r"[0-9A-Za-z]+(?:_[0-9A-Za-z]+)*|_|\s|[^\s0-9A-Za-z_]")
#: 把一个超预算的标识符拆成「字母数字段」与「下划线」两类可分件
_WORD_PIECE = re.compile(r"[0-9A-Za-z]+|_+")


def _require_positive(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} 必须是正整数（收到 {value!r}）")
    return value


def clip_to_width(text: object, limit: int) -> str:
    """按**字符**截断到列宽。

    MySQL 的 `VARCHAR(n)` 是 n 个字符而不是 n 字节，按字节截会把一整列中文标题误杀。
    截断只用于标题与面包屑这类展示列：正文列（`Chunk.text`）是 TEXT，永不截断。
    """
    _require_positive("limit", limit)
    if not isinstance(text, str):
        raise ValueError(f"text 必须是字符串（收到 {type(text).__name__}）")
    return text if len(text) <= limit else text[:limit]


def _pack_units(units: Sequence[tuple[str, int]], max_tokens: int) -> tuple[str, ...]:
    """贪心装箱：累计到超预算就断一片。`units` 是 (文本, 估算 token) 的序列。"""
    pieces: list[str] = []
    buffer: list[str] = []
    buffered_tokens = 0
    for text, cost in units:
        if buffer and buffered_tokens + cost > max_tokens:
            pieces.append("".join(buffer))
            buffer = []
            buffered_tokens = 0
        buffer.append(text)
        buffered_tokens += cost
    if buffer:
        pieces.append("".join(buffer))
    return tuple(pieces)


def _cut_alnum_run(piece: str, max_tokens: int) -> tuple[tuple[str, int], ...]:
    """把超预算的纯字母数字段（base64、URL 残段、长数字）按字符切窗。

    这是唯一允许劈开一个连续段的场合：一个字都不切的话，块会无限长。
    每窗 `ASCII_RUN_CHARS * max_tokens` 字符的估算成本恰好是 `max_tokens`，不会越预算——
    这也是本函数只收**纯字母数字**的原因：混进 `_` 之后每窗成本就不再等于窗宽换算值了。
    """
    width = ASCII_RUN_CHARS * max_tokens
    windows = (piece[start : start + width] for start in range(0, len(piece), width))
    return tuple((window, estimate_token_count(window)) for window in windows)


def _split_identifier(atom: str, max_tokens: int) -> tuple[tuple[str, int], ...]:
    """把装不下的标识符按 `_` 拆开：断点优先落在 `_`，落不下才按字符硬切。

    下划线逐颗给出而不是整段给出：一颗的成本恒为 1，任何正预算都装得下，于是「拆完仍然
    越预算」这件事在结构上不可能发生（另一半理由在 `_cut_alnum_run`：纯字母数字段的窗宽
    换算也是精确的）。整段给就得赌「这段比原子短所以一定装得下」，而那是一个看不出来的赌。
    """
    units: list[tuple[str, int]] = []
    for piece in _WORD_PIECE.findall(atom):
        if piece.startswith("_"):
            units.extend(("_", 1) for _ in piece)
        else:
            units.extend(_cut_alnum_run(piece, max_tokens))
    return tuple(units)


def _atom_units(text: str, max_tokens: int) -> tuple[tuple[str, int], ...]:
    """没有句子边界可用的片段：退到按原子装箱，切点优先落在空白或 `_` 上。"""
    units: list[tuple[str, int]] = []
    for match in _ATOM.finditer(text):
        atom = match.group()
        cost = estimate_token_count(atom)
        if cost > max_tokens:
            units.extend(_split_identifier(atom, max_tokens))
        else:
            units.append((atom, cost))
    return tuple(units)


def split_prose(text: str, *, max_tokens: int) -> tuple[str, ...]:
    """把一段正文切成不超过 `max_tokens` 的片，优先落在句子边界。

    返回片段的拼接**恒等于**原文（除非原文本身没有可检索内容），所以 `ordinal` 顺序拼回
    来就是 `serialize.normalized_text` 的口径，跨层等式由 `test_chunking_serialize_parity` 钉。
    """
    if not isinstance(text, str):
        raise TypeError(f"split_prose 需要字符串（收到 {type(text).__name__}）")
    budget = _require_positive("max_tokens", max_tokens)
    if not text.strip():
        return ()
    if estimate_token_count(text) <= budget:
        return (text,)

    sentences = [part for part in _SENTENCE_BOUNDARY.split(text) if part]
    units: list[tuple[str, int]] = []
    for sentence in sentences:
        cost = estimate_token_count(sentence)
        if cost > budget:
            units.extend(_atom_units(sentence, budget))
        else:
            units.append((sentence, cost))
    return _pack_units(units, budget)


@dataclass(frozen=True, slots=True)
class TableGroup:
    """表格的一组数据行，连同它必须重复的表头与（仅首组）caption。"""

    #: 渲染后的表头行；表没有 header 时为 None
    header_line: str | None
    #: 本组的数据行，顺序即 IR 行序，全空行也保留（按行号回指原表时删行会让索引错位）
    row_lines: tuple[str, ...]
    caption: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.row_lines, tuple) or not self.row_lines:
            raise ValueError(
                f"row_lines 必须是非空元组（收到 {self.row_lines!r}）：没有数据行的组不进检索"
            )
        if self.header_line is not None and not isinstance(self.header_line, str):
            raise ValueError("header_line 只能是字符串或 None")
        if self.caption is not None and not isinstance(self.caption, str):
            raise ValueError("caption 只能是字符串或 None")

    @property
    def token_count(self) -> int:
        return estimate_token_count(self.render())

    def render(self) -> str:
        """表头在前、数据行居中、caption 最后——与 `serialize.node_lines` 的行序逐项一致。"""
        lines: list[str] = []
        if self.header_line:
            lines.append(self.header_line)
        lines.extend(self.row_lines)
        if self.caption:
            lines.append(self.caption)
        return "\n".join(lines)


def group_table(table: Table, *, max_tokens: int, max_rows: int) -> tuple[TableGroup, ...]:
    """按行给表格分组：每组重复表头，caption 只在首组，单行超预算独占一组且不裁单元格。

    行预算与 token 预算哪个先到听哪个。表头与 caption 计入首组的 token 预算——
    它们真的进了块文本，不算就会被 BM25 的重复词顶掉一整行数据。
    """
    if not isinstance(table, Table):
        raise TypeError(f"group_table 需要 Table 节点（收到 {type(table).__name__}）")
    token_budget = _require_positive("max_tokens", max_tokens)
    row_budget = _require_positive("max_rows", max_rows)

    lines = node_lines(table)
    # 判「有没有表头行」必须与 `node_lines` 的 `if node.header` **逐字一致**：那里判的是元组
    # 真值，这里若改判 `is not None`，一张零列表（`rows=((),), header=()`，IR 允许）就会把
    # 唯一的数据行当成表头吃掉，行序哨兵以「node_lines 漂移」的名义报出一个错原因；
    # 反过来 `header=("  ",)` 渲染出的表头行是空串，**不能**按渲染结果的真值回推，否则又少算一行
    has_header = bool(table.header)
    header_line = lines[0] if has_header else None
    leading = 1 if has_header else 0
    trailing = 1 if table.caption else 0
    data_lines = tuple(lines[leading : len(lines) - trailing])
    if len(data_lines) != len(table.rows):
        raise ValueError(
            "node_lines 渲染出的数据行数与 IR 不一致："
            f"渲染 {len(data_lines)} 行，IR {len(table.rows)} 行——"
            "表格的行序是跨层契约，改 `serialize.node_lines` 必须同步这里"
        )
    if not data_lines:
        return ()

    header_cost = estimate_token_count(header_line) if header_line else 0
    caption_cost = estimate_token_count(table.caption) if table.caption else 0
    groups: list[TableGroup] = []
    current: list[str] = []
    current_cost = 0
    for line in data_lines:
        cost = estimate_token_count(line)
        # 首组 = 「还没有任何组被关掉」。这里**不能**再看 `current`：caption 是随首组
        # `_close_group` 落进块文本的，而 `fixed_cost` 只在 `current` 非空的分支被用到，
        # 带上 `and not current` 两个条件就互斥了——caption 于是永远不进预算，首组静默
        # 超预算一个 caption（2026-12-08 实测：budget 75 的首组装出 120 token）。
        is_first = not groups
        fixed_cost = header_cost + (caption_cost if is_first else 0)
        # `current` 为空时绝不 flush：一行都装不下的表格也要发射，裁行等于丢内容
        if current and (
            len(current) >= row_budget or fixed_cost + current_cost + cost > token_budget
        ):
            groups.append(_close_group(header_line, current, table.caption, len(groups) == 0))
            current = []
            current_cost = 0
        current.append(line)
        current_cost += cost
    if current:
        groups.append(_close_group(header_line, current, table.caption, not groups))
    return tuple(groups)


def _close_group(
    header_line: str | None, rows: Sequence[str], caption: str | None, is_first: bool
) -> TableGroup:
    return TableGroup(
        header_line=header_line,
        row_lines=tuple(rows),
        caption=caption if is_first else None,
    )


def list_item_prefix(block: ListBlock, position: int) -> str:
    """列表项的前缀：缩进 + 记号。`position` 是项在源 `ListBlock` 内的 1 基下标。

    单拆出来是因为引擎要把**超预算的单项**按句切开后仍保住记号：记号只在第一行，续行不带
    记号（带记号就会被读成一项新内容，而 IR 里并没有那一项）。
    """
    if not isinstance(block, ListBlock):
        raise TypeError(f"list_item_prefix 需要 ListBlock（收到 {type(block).__name__}）")
    _require_positive("position", position)
    marker = f"{position}. " if block.ordered else "- "
    return f"{_LIST_INDENT * (block.depth - 1)}{marker}"


def render_list_items(block: ListBlock) -> tuple[str, ...]:
    """列表项的渲染：无序 `- `、有序 `1. `，缩进按 `depth`。

    序号是项在**源 ListBlock 内**的 1 基下标。跨块接续编号需要 IR 记住起始值，而它没记
    （Markdown 源里 `start="7"` 这类信息在解析阶段就丢了），所以宁可每块都从块内实际序号
    起——这是还原，不是编造。项本身是原子单元，只有单项超预算时才由 `engine` 退化调
    `split_prose`，且不会把一项的中段塞进另一项之后。
    """
    if not isinstance(block, ListBlock):
        raise TypeError(f"render_list_items 需要 ListBlock（收到 {type(block).__name__}）")
    return tuple(
        f"{list_item_prefix(block, index)}{item}" for index, item in enumerate(block.items, start=1)
    )


def compose_chunk_text(
    *, kind: ChunkKind, heading: str | None, body: str, embed_heading: bool
) -> str:
    """装配最终进 `Chunk.text` 的正文：按 kind 决定是否拼叶子标题。

    前缀只带叶子标题一行（已拍板）：上级标题的变更只重写 `section_path` 列，不改 `text`，
    因此不会让整章的块在 `text_sha256` 上漂成「内容变了」。
    """
    if not isinstance(kind, ChunkKind):
        raise ValueError(f"kind 必须是 ChunkKind 成员（收到 {kind!r}）")
    if not isinstance(body, str):
        raise TypeError(f"body 必须是字符串（收到 {type(body).__name__}）")
    if not embed_heading or heading is None or kind not in KINDS_WITH_HEADING_PREFIX:
        return body
    return f"{heading}{_HEADING_GAP}{body}"


def project_section(headings: Sequence[str], *, separator: str) -> str | None:
    """章节栈 → 面包屑。栈空返回 None（标题之前的正文段就没有面包屑）。

    超列宽时**先丢祖先、保叶子**：越深的标题越能说明这块在讲什么，祖先只是导航；
    只剩叶子一级仍然超，才按字符硬切。这里丢的字不影响 `Chunk.text` 与 `text_sha256`
    （面包屑是独立一列），所以不需要进重切闸。
    """
    if not isinstance(separator, str) or not separator.strip():
        raise ValueError(f"separator 必须是非空白字符串（收到 {separator!r}）")
    if not headings:
        return None
    for name in headings:
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"headings 里出现了空白标题（收到 {name!r}）")

    for start in range(len(headings)):
        candidate = separator.join(headings[start:])
        if len(candidate) <= SECTION_PATH_MAX_CHARS:
            return candidate
    return clip_to_width(headings[-1], SECTION_PATH_MAX_CHARS)
