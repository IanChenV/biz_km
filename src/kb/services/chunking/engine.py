"""分块引擎：章节栈、节点分派、短块合并、ordinal 装配。

`split.py` 只管「从哪断开」，这里管「哪些内容算一块」。三条边界：

- **只吃 `ParsedDocument`，只吐 `ChunkPlan`**：不 import Milvus、不 import `Session`，
  `Settings` 只在 `ChunkConfig.from_settings` 那一侧出现。因此 `from_json_bytes` 读回的 IR
  可以在没有数据库的环境里重放（「只重切块不重解析」的路径就靠这一点成立）。
- **节点到 kind 只读 `node.chunk_kind`**，`Heading` 的 `chunk_kind is None` 就是它不成块的
  唯一依据——这里不再推一遍映射（IR 契约 2）。
- **只留痕，不裁决**：超字节闸的块照常发射并挂 `ChunkNote`，拒不拒入库由编排层决定。

合并的一条反直觉规则：短块优先并到**前一块**（同节同 kind 且合起来不超预算），前一块不存在
或放不下时才向前并。向前一定跨节，跨节就要改面包屑与标题前缀（`_merge` 取右块的），所以它比
向后多两道闸门，理由写在 `_cross_section_mergeable` 里：并完得真的够长，且右块不比左块小。

`SectionStack` 是公开符号，不是顺手：它是「兄弟标题互相污染面包屑」这类静默错的唯一可单测
把手。弹出方向写成 `<` 以外时，只有面包屑错、正文全对，从检索结果里看不出来。
"""

from __future__ import annotations

from dataclasses import dataclass

from ...db.models.enums import ChunkKind
from ...services.parsing.ir import (
    Code,
    Heading,
    ImagePlaceholder,
    IRNode,
    ListBlock,
    Paragraph,
    ParsedDocument,
    Table,
)
from .config import CHUNK_TEXT_MAX_STORE_BYTES, ChunkConfig
from .draft import (
    HEADING_MAX_CHARS,
    ChunkDraft,
    ChunkNote,
    ChunkNoteCode,
    ChunkPlan,
)
from .split import (
    KINDS_WITH_HEADING_PREFIX,
    clip_to_width,
    compose_chunk_text,
    group_table,
    list_item_prefix,
    project_section,
    split_prose,
)
from .tokens import estimate_token_count

__all__ = ["SectionStack", "chunk_document"]

#: 合并两块正文的分隔。与 `split._HEADING_GAP` 同形是刻意的：块内「标题 / 空行 / 正文」与
#: 块间「正文 / 空行 / 正文」读起来必须是同一种节奏
_BODY_JOINER = "\n\n"
#: 列表组内一行一项；换行不计 token，所以一组的成本就是各项之和
_LINE_JOINER = "\n"
#: 标题前缀最多允许吃掉预算的 1/N。超过就退回不加前缀（见 `_prefix_cost`）：
#: 让长标题把正文挤成 1 token 一块，产出的是几百个「同一句标题 + 一个字」的块
_PREFIX_MAX_SHARE_OF_BUDGET = 2
#: 边界由结构而非 token 决定的块：表格按 `table_max_rows` 与 token 预算分组，代码块整段为
#: 一个原子单元。让短块合并把它们重新粘回去，等于一边按行拆开、一边因「不够长」再拼回来——
#: 拼出来的块里会出现第二个表头行（caption 夹在中间），正是 `split.KINDS_WITH_HEADING_PREFIX`
#: 排除表格想避免的那种重复。合并是给句子碎片兜底的，行组和代码段不是碎片。
_STRUCTURAL_KINDS = frozenset({ChunkKind.TABLE, ChunkKind.CODE})


@dataclass(frozen=True, slots=True)
class SectionStack:
    """当前章节路径，形如 `((1, "差旅"), (3, "报销标准"))`。

    不可变：`push` 返回新栈。装配过程中任何一处就地改栈，已经产出的草案就会跟着漂。
    """

    #: `(层级, 标题)` 的元组，层级严格递增
    levels: tuple[tuple[int, str], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.levels, tuple):
            raise ValueError(f"levels 必须是元组（收到 {type(self.levels).__name__}）")
        previous_level = 0
        for level, title in self.levels:
            if isinstance(level, bool) or not isinstance(level, int) or level < 1:
                raise ValueError(f"章节层级必须是 >= 1 的整数（收到 {level!r}）")
            if level <= previous_level:
                raise ValueError(
                    f"章节层级必须严格递增（{level} 排在 {previous_level} 之后）："
                    "同级重复或跳级说明弹出方向写反了"
                )
            if not isinstance(title, str) or not title.strip():
                raise ValueError(f"章节标题不能为空白（收到 {title!r}）")
            previous_level = level

    def push(self, heading: Heading) -> SectionStack:
        """压入一个标题：先弹出所有**同级或更深**的旧项，再挂上它。

        兄弟标题（两个同级 H2）靠这里互相顶替。方向写反会让上一个 H2 留在栈里，下一个 H3 的
        面包屑出现两条同层标题，而正文完全正确——只有引用页能看出来。
        """
        if not isinstance(heading, Heading):
            raise TypeError(f"push 需要 Heading（收到 {type(heading).__name__}）")
        kept = tuple(item for item in self.levels if item[0] < heading.level)
        # 标题在**进栈时**就规范化一次（strip + 按列宽截断）：`heading` 列、`text` 的前缀、
        # 前缀的预算三处都从这里取同一个字符串。分开截会出现「列里 512 字符、正文前缀 600
        # 字符」——而行身份 `text_sha256` 算的是正文那份，引用展示的是列那份（2026-12-08 实测：
        # 600 字标题 + max_tokens=200 产出 160 个 601 token 的块，预算闸门形同虚设）。
        # 先 strip 再截：IR 只保证标题非空白、不保证无前导空白，直接截一段
        # `' '*600 + '甲'` 会得到 512 个空格，而 `ChunkDraft` 拒空串标题列 —— 用户文件里
        # 一个怪标题就变成装配期的 500。
        title = clip_to_width(heading.text.strip(), HEADING_MAX_CHARS)
        return SectionStack(levels=(*kept, (heading.level, title)))

    @property
    def path(self) -> tuple[str, ...]:
        return tuple(title for _level, title in self.levels)

    @property
    def leaf(self) -> str | None:
        return self.levels[-1][1] if self.levels else None


@dataclass(frozen=True, slots=True)
class _Stub:
    """装配前的候选块：正文还没拼标题前缀，ordinal 也还没赋。

    合并只在 `_Stub` 上做——`ChunkDraft` 的构造期校验很严（非空白、列宽、页码成对），让它
    参与反复合并就会在中间态炸，而中间态本来不算错误。
    """

    kind: ChunkKind
    body: str
    node_indices: tuple[int, ...]
    #: 已展开的页码（Table 的 start/end 也摊进来），装配时取 min/max
    pages: tuple[int, ...]
    section: tuple[str, ...]
    leaf: str | None


def _prefix_of(kind: ChunkKind, leaf: str | None, config: ChunkConfig) -> str | None:
    """真正进 `text` 的标题前缀；不加时为 None。预算判定与装配只经这一个函数取前缀。

    在这里截一次宽度是刻意的：`heading` 列取的是同一个表达式（`_assemble`），所以「正文首行的
    标题」与「引用里显示的标题」不可能分叉——即使某个 `_Stub` 的 leaf 是绕过 `SectionStack.push`
    手工构造的。截断值与原文对正常标题本来就相同（IR 的标题一般已去空白）。

    前缀吃掉大半预算时**不加前缀**：一个 512 字的长标题在 `max_tokens=512` 下会把正文预算压到
    1，于是每块都在重复同一段标题、正文碎成一两个字，块数爆炸而检索信息量反而下降。标题本身仍
    完整落在 `heading` 与 `section_path` 两列里，丢的只是正文里的那一份重复。
    """
    if leaf is None or not config.embed_heading_prefix or kind not in KINDS_WITH_HEADING_PREFIX:
        return None
    prefix = clip_to_width(leaf, HEADING_MAX_CHARS)
    if estimate_token_count(prefix) * _PREFIX_MAX_SHARE_OF_BUDGET > config.max_tokens:
        return None
    return prefix


def _prefix_cost(kind: ChunkKind, leaf: str | None, config: ChunkConfig) -> int:
    """前缀要占的预算。前缀进 `text`，不算就等于给正文多出一笔免费额度。"""
    prefix = _prefix_of(kind, leaf, config)
    return 0 if prefix is None else estimate_token_count(prefix)


def _body_budget(kind: ChunkKind, leaf: str | None, config: ChunkConfig) -> int:
    """正文可用的估算 token。至少留 1，否则 `split_prose` 的预算不合法。"""
    return max(1, config.max_tokens - _prefix_cost(kind, leaf, config))


def _text_of(stub: _Stub, config: ChunkConfig) -> str:
    """草案正文（含标题前缀）。装配与预算判定共用，避免两处口径分叉。"""
    return compose_chunk_text(
        kind=stub.kind,
        heading=_prefix_of(stub.kind, stub.leaf, config),
        body=stub.body,
        embed_heading=config.embed_heading_prefix,
    )


def _fits(stub: _Stub, config: ChunkConfig) -> bool:
    """按**装配后**的文本判预算：前缀、合并、切分三处算的是同一个数。"""
    return estimate_token_count(_text_of(stub, config)) <= config.max_tokens


def _make_stub(
    index: int, kind: ChunkKind, stack: SectionStack, body: str, pages: tuple[int, ...]
) -> _Stub:
    return _Stub(
        kind=kind,
        body=body,
        node_indices=(index,),
        pages=pages,
        section=stack.path,
        leaf=stack.leaf,
    )


def _node_pages(node: IRNode) -> tuple[int, ...]:
    """节点携带的页码。Table 是 `(page_start, page_end)`，其余是单个 `page`。"""
    if isinstance(node, Table):
        return tuple(page for page in (node.page_start, node.page_end) if page is not None)
    page = getattr(node, "page", None)
    return () if page is None else (page,)


def _paragraph_stubs(
    index: int, kind: ChunkKind, node: Paragraph, stack: SectionStack, config: ChunkConfig
) -> tuple[_Stub, ...]:
    pages = _node_pages(node)
    budget = _body_budget(kind, stack.leaf, config)
    return tuple(
        _make_stub(index, kind, stack, piece, pages)
        for piece in split_prose(node.text, max_tokens=budget)
        if piece.strip()
    )


def _list_lines(block: ListBlock, budget: int) -> tuple[tuple[str, int], ...]:
    """渲染列表项，超预算的单项按句切成「首行带记号 + 无记号续行」。

    续行必须**不带**记号：带记号就是凭空多出 IR 里不存在的一项，跨层拼回 `node_lines` 时
    会多出一项；不带记号则是同一条内容的换行。

    首行放的是**第一片**而不是整项——写成 `prefix + item` 会让那一项在块里出现两遍（第一行
    全文、后面每片又一遍），既不等于原文也顶爆了预算，而结果看起来只是「这块稍微长了点」。
    """
    lines: list[tuple[str, int]] = []
    for position, item in enumerate(block.items, start=1):
        prefix = list_item_prefix(block, position)
        whole = f"{prefix}{item}"
        if estimate_token_count(whole) <= budget:
            lines.append((whole, estimate_token_count(whole)))
            continue
        piece_budget = max(1, budget - estimate_token_count(prefix))
        for offset, piece in enumerate(split_prose(item, max_tokens=piece_budget)):
            line = f"{prefix}{piece}" if offset == 0 else piece
            lines.append((line, estimate_token_count(line)))
    return tuple(lines)


def _list_stubs(
    index: int, kind: ChunkKind, block: ListBlock, stack: SectionStack, config: ChunkConfig
) -> tuple[_Stub, ...]:
    """列表：项与项之间分组，一项不落。"""
    budget = _body_budget(kind, stack.leaf, config)
    pages = _node_pages(block)
    groups: list[list[str]] = [[]]
    packed = 0
    for line, cost in _list_lines(block, budget):
        if groups[-1] and packed + cost > budget:
            groups.append([])
            packed = 0
        groups[-1].append(line)
        packed += cost
    return tuple(
        _make_stub(index, kind, stack, body, pages)
        for body in (_LINE_JOINER.join(group) for group in groups)
        if body.strip()
    )


def _table_stubs(
    index: int, kind: ChunkKind, table: Table, stack: SectionStack, config: ChunkConfig
) -> tuple[_Stub, ...]:
    """表格：按行分组，每组一块。跨页表的所有组继承节点的页区间（IR 没有逐行页码）。"""
    pages = _node_pages(table)
    return tuple(
        _make_stub(index, kind, stack, body, pages)
        for body in (
            group.render()
            for group in group_table(
                table, max_tokens=config.max_tokens, max_rows=config.table_max_rows
            )
        )
        if body.strip()
    )


def _stubs_for(
    index: int, node: IRNode, stack: SectionStack, config: ChunkConfig
) -> tuple[_Stub, ...]:
    kind = node.chunk_kind
    if kind is None:  # `Heading`：只动章节栈，不成块
        return ()
    if isinstance(node, Paragraph):
        return _paragraph_stubs(index, kind, node, stack, config)
    if isinstance(node, ListBlock):
        return _list_stubs(index, kind, node, stack, config)
    if isinstance(node, Table):
        return _table_stubs(index, kind, node, stack, config)
    if isinstance(node, ImagePlaceholder):
        # 只有 caption 才成块：alt 是装饰文本，`node_lines` 也不收它
        if node.caption is None:
            return ()
        return (_make_stub(index, kind, stack, node.caption, _node_pages(node)),)
    if isinstance(node, Code):
        # 代码块是原子单元：按行切开会把一段能跑的代码变成两截跑不了的文本
        return (_make_stub(index, kind, stack, node.text, _node_pages(node)),)
    raise TypeError(f"未知的 IR 节点类型：{type(node).__name__}")


def _merge(left: _Stub, right: _Stub) -> _Stub:
    """并成一块，面包屑与标题**取右块**的。

    向后并时两侧同节，取谁都一样；向前并（孤儿尾巴）时这条规则就是「少数跟着多数」。
    """
    return _Stub(
        kind=right.kind,
        body=f"{left.body}{_BODY_JOINER}{right.body}",
        # 同一个节点被切成两组（表格按行分组、段落按句切片）再并回来时，来源只能记一次：
        # `ChunkDraft` 要求严格递增，直接拼接会造出 (1, 1)，在装配期抛错——而且是只在长表格
        # 上出现的那种偶发崩溃。与页码一样走「集合并再排序」，跨节点的乱序邻居也不会静默丢号。
        node_indices=tuple(sorted({*left.node_indices, *right.node_indices})),
        pages=tuple(sorted({*left.pages, *right.pages})),
        section=right.section,
        leaf=right.leaf,
    )


def _mergeable(left: _Stub, right: _Stub, config: ChunkConfig) -> bool:
    """永不跨 kind，也永不并结构性块（`_STRUCTURAL_KINDS`）。

    把一小串列表接在段落尾巴上，会让整块在后台按段落展示。
    """
    if left.kind in _STRUCTURAL_KINDS or right.kind in _STRUCTURAL_KINDS:
        return False
    return left.kind is right.kind and _fits(_merge(left, right), config)


def _cross_section_mergeable(left: _Stub, right: _Stub, config: ChunkConfig) -> bool:
    """孤儿尾巴向前并的两道额外闸门，向后并不需要它们。

    向后并不改归属（同节同 kind），并完仍短也照并——少一块是一块的收益，没有副作用。向前并
    **必然跨节**（同节的邻居已被向后那一支接走），代价是把上一节的尾巴挂到下一节标题下：
    引用指向下一节，而块里第一句是上一节的。两个条件让这个代价换到东西：

    1. 并完跨过 `min_tokens`——否则只是把两个「都还是短块」拼成一个更长的短块，白错引一次；
    2. 右块不比左块小——`_merge` 的归属规则是「少数跟着多数」，70 token 的正文被 25 token
       的邻居顶掉面包屑，是把多数判给了少数。

    任一不满足就保留短块：宁可小块不可丢字，也宁可小块不可错引。
    """
    combined = _merge(left, right)
    return (
        _mergeable(left, right, config)
        and _long_enough(combined, config)
        and estimate_token_count(_text_of(right, config))
        >= estimate_token_count(_text_of(left, config))
    )


def _merge_short(stubs: tuple[_Stub, ...], config: ChunkConfig) -> tuple[_Stub, ...]:
    """短块合并：先向后（同节同 kind），向后不成再向前。两处都放不下就保留短块。

    「宁可小块不可丢字」——合并是优化，不是必须，所以任何一处犹豫都选择不并。
    """
    merged: list[_Stub] = []
    position = 0
    while position < len(stubs):
        stub = stubs[position]
        position += 1
        if _long_enough(stub, config):
            merged.append(stub)
            continue
        if merged and merged[-1].section == stub.section and _mergeable(merged[-1], stub, config):
            merged[-1] = _merge(merged[-1], stub)
            continue
        if position < len(stubs) and _cross_section_mergeable(stub, stubs[position], config):
            merged.append(_merge(stub, stubs[position]))
            position += 1
            continue
        merged.append(stub)
    return tuple(merged)


def _long_enough(stub: _Stub, config: ChunkConfig) -> bool:
    """够长就不参与合并。判的是装配后的文本，与 `_fits` 同一个口径。"""
    return estimate_token_count(_text_of(stub, config)) >= config.min_tokens


def _pages_of(pages: tuple[int, ...]) -> tuple[int | None, int | None]:
    if not pages:
        return (None, None)
    return (min(pages), max(pages))


def _assemble(stubs: tuple[_Stub, ...], config: ChunkConfig) -> tuple[ChunkDraft, ...]:
    """把 `_Stub` 翻成 `ChunkDraft`：ordinal 在这里赋，列宽在这里拦。"""
    drafts: list[ChunkDraft] = []
    for ordinal, stub in enumerate(stubs):
        page_start, page_end = _pages_of(stub.pages)
        heading = None if stub.leaf is None else clip_to_width(stub.leaf, HEADING_MAX_CHARS)
        section_path = project_section(stub.section, separator=config.path_separator)
        drafts.append(
            ChunkDraft(
                ordinal=ordinal,
                kind=stub.kind,
                text=_text_of(stub, config),
                node_indices=stub.node_indices,
                section_path=section_path,
                heading=heading,
                page_start=page_start,
                page_end=page_end,
            )
        )
    return tuple(drafts)


def _over_cap_notes(drafts: tuple[ChunkDraft, ...], config: ChunkConfig) -> tuple[ChunkNote, ...]:
    notes: list[ChunkNote] = []
    for draft in drafts:
        if draft.text_bytes > config.max_text_bytes:
            # 块序号只在 `ChunkNote.ordinal` 里放一份：写进 detail 文本要么用 0 基（人读以为
            # 差了一块）要么用 1 基（与兄弟字段对不上），两种都是静默口径分叉。数字归字段，
            # 文本只说清「什么超了多少」
            detail = (
                f"正文 {draft.text_bytes} 字节，超过 Milvus text 列安全上限 "
                f"{config.max_text_bytes}（估算 token {draft.token_count}）"
            )
            if not draft.is_storable:
                # 只在「照原样插必然报 1406」时追加这一档：舒适区与列宽是两个不同的决定，
                # 让读日志的人自己去做 12288 与 65535 的减法，就等于没写。
                detail += (
                    f"，且超过 Chunk.text 的列容量 {CHUNK_TEXT_MAX_STORE_BYTES} 字节，"
                    "原样入库必然失败"
                )
            note = ChunkNote(
                code=ChunkNoteCode.OVER_MILVUS_TEXT_CAP, detail=detail, ordinal=draft.ordinal
            )
            notes.append(note)
    return tuple(notes)


def _no_chunk_note(document: ParsedDocument, candidates: int) -> ChunkNote:
    detail = (
        f"全篇 {len(document.nodes)} 个 IR 节点、{candidates} 个候选块，"
        "装配后没有任何非空白块（无 caption 的图片占位，或单元格全空的表格）"
    )
    return ChunkNote(code=ChunkNoteCode.NO_RETRIEVABLE_CHUNKS, detail=detail)


def chunk_document(document: ParsedDocument, config: ChunkConfig | None = None) -> ChunkPlan:
    """IR → 分块计划。同一份 IR + 同一份 config 必须逐字节产出同一个计划。

    `config=None` 用 `ChunkConfig()` 的默认值，而不是去读 `Settings`：分块要能在没有配置的
    进程里重放历史 IR，隐式读环境会让「重切」的结果取决于跑它的那台机器。
    """
    if not isinstance(document, ParsedDocument):
        raise TypeError(f"chunk_document 需要 ParsedDocument（收到 {type(document).__name__}）")
    settings = ChunkConfig() if config is None else config
    if not isinstance(settings, ChunkConfig):
        raise TypeError(f"config 必须是 ChunkConfig（收到 {type(settings).__name__}）")

    stack = SectionStack()
    stubs: list[_Stub] = []
    for index, node in enumerate(document.nodes):
        if isinstance(node, Heading):
            stack = stack.push(node)
            continue
        stubs.extend(_stubs_for(index, node, stack, settings))

    final = _merge_short(tuple(stubs), settings) if stubs else ()
    drafts = _assemble(final, settings)
    if not drafts:
        return ChunkPlan(drafts=(), notes=(_no_chunk_note(document, len(stubs)),))
    return ChunkPlan(drafts=drafts, notes=_over_cap_notes(drafts, settings))
