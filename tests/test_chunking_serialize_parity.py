"""跨层口径探测：分块产出的正文必须能拼回 `serialize.node_lines`。

这条等式是 chunking 与 parsing 之间唯一的契约，所以它单独成文件：`test_chunking_engine.py`
断的是「按我们的理解该产出什么」，这里断的是「与上游是不是同一批字」。后者的价值恰恰在于
它不重复前者的假设——`node_lines` 的行渲染规则一改（表头折法、占位节点取 caption 还是 alt、
列表给不给记号），engine 的期望值会跟着一起被改，而这里会炸。

丢了字在这里是**双向**可见的：草案正文拼接后折叠空白必须逐字等于源节点折叠后的
`node_lines`，多一个字（重复渲染、记号顶替内容）与少一个字（截断、整块被吞）同样失败。

白名单——两处刻意不同源的口径，逐条列出而不是「差不多就行」：

- **叶子标题前缀**：`Chunk.text` 首行是标题，它在 IR 里是**另一个节点**（`Heading`），
  所以比较前剥掉前缀；剥的动作本身就是契约（`_body` 里带断言）。剥不剥由引擎自己的
  `_prefix_of` 决定，不按「heading 列非空」推断——退化档（长标题吃掉大半预算）下两者是分叉的。
- **祖先标题**：只进 `section_path` 列，不进任何 `text`。于是 `normalized_text` 里那几行
  标题在草案中拼不回来——这是拍板的口径（改面包屑不能让全库 `text_sha256` 漂），
  由 `test_headings_live_only_in_the_path_column` 钉住，而不是默默忽略。
- **列表记号**：`node_lines(ListBlock)` 给的是**裸项文本**，分块侧要加 `- ` / `1. `。
  记号只在每项首行（超长项被句切后的续行不带记号），所以按行剥且只剥一颗。
  若某个续行本身就以 `- ` 开头，这里会多剥一颗——那是分块文本固有的歧义（引擎刻意
  不给续行加记号），不是拼接丢了字。
- **表头重复**：分组后每组都重放表头行，caption 只在首组。所以表格走**逐组行序对齐**
  （比折叠字符串更强：空行、重复行、行序都判），不进折叠拼接。
"""

from __future__ import annotations

import re

import pytest

from kb.db.models.enums import ChunkKind
from kb.services.chunking.config import ChunkConfig
from kb.services.chunking.draft import ChunkPlan
from kb.services.chunking.engine import _prefix_of, chunk_document
from kb.services.chunking.split import _HEADING_GAP
from kb.services.parsing import has_retrievable_text, node_lines, normalized_text
from kb.services.parsing.encoding import DecodedText
from kb.services.parsing.ir import (
    Code,
    Heading,
    ImagePlaceholder,
    ListBlock,
    NoTextReason,
    Paragraph,
    ParsedDocument,
    SourceFormat,
    Table,
)
from kb.services.parsing.markdown import parse_markdown

#: 引擎加在每项首行的记号：缩进 + `- ` 或 `N. `（见 `split.list_item_prefix`）
_MARKER = re.compile(r"\s*(?:- |\d+\. )")
#: 折叠一切空白。行边界、缩进、`\n\n` 合并符都不该影响「是不是同一批字」
_BLANK = re.compile(r"\s+")
#: 被切成多块的那个段落节点在下标几
_LONG_PARAGRAPH_INDEX = 1

#: 预算从宽到紧：紧预算逼出句子切分、单项拆分与表格分组，宽松预算逼出短块合并
_CONFIGS = (
    ChunkConfig(),
    ChunkConfig(max_tokens=40, min_tokens=30, table_max_rows=2),
    ChunkConfig(max_tokens=120, min_tokens=60, table_max_rows=4),
    ChunkConfig(max_tokens=40, min_tokens=30, embed_heading_prefix=False),
)


def _collapsed(text: str) -> str:
    return _BLANK.sub("", text)


def _strip_markers(body: str) -> str:
    """逐行剥一颗引擎加的记号。只在 LIST 上调用：别的 kind 引擎不加记号，剥了就是造假。"""
    return "\n".join(_MARKER.sub("", line, count=1) for line in body.splitlines())


def _body(draft, config: ChunkConfig) -> str:
    """草案正文去掉标题前缀、去掉列表记号后的样子——与 IR 可比的那一半。

    判据是「正文里真的有这段前缀」，取的是引擎自己的 `_prefix_of`，而不是「heading 列非空」。
    两者可以分叉：`heading` 列无条件写，前缀还要过退化档（标题吃掉大半预算时不进正文，
    否则一个 512 字的长标题会把每块正文压成一两个字）。按 heading 推断的后果不是测不到，
    而是**报反**——一条本来正确的等式失败，并把故障指向引擎。反向也仍被覆盖：若引擎在
    `_prefix_of` 说不加的时候加了前缀，这里不剥，折叠拼接就会多出标题那几个字而失败。
    """
    text = draft.text
    prefix = _prefix_of(draft.kind, draft.heading, config)
    if prefix is not None:
        head, gap, rest = text.partition(_HEADING_GAP)
        assert gap and head == prefix, (
            f"第 {draft.ordinal} 块的前缀判据说该带标题，而正文里没有：{text[:40]!r}"
        )
        text = rest
    return _strip_markers(text) if draft.kind is ChunkKind.LIST else text


def _node_has_body(node) -> bool:
    """「这个节点该不该被某个草案认领」。

    走公开的 `has_retrievable_text`，与 `content_sha256` 同源。唯一的例外是无 caption 的
    图片占位：它算「有可检索内容」（扫描件不是解析失败），但没有正文可进块。
    """
    if isinstance(node, ImagePlaceholder) and not node.caption:
        return False
    return has_retrievable_text([node])


def _claimed(plan: ChunkPlan) -> set[int]:
    return {index for draft in plan.drafts for index in draft.node_indices}


def _bodies(document: ParsedDocument, config: ChunkConfig, *, skip_tables: bool = True) -> str:
    """拼接草案正文（可排除表格），用于折叠等式。走 `chunk_document` 保证与产线同一套切法。"""
    plan = chunk_document(document, config)
    return "".join(
        _body(draft, config)
        for draft in plan.drafts
        if not (skip_tables and draft.kind is ChunkKind.TABLE)
    )


def _rendered(document: ParsedDocument, *, skip_tables: bool = True) -> str:
    """源节点侧的对照文本。`Heading` 与 `Table` 都不进折叠等式：前者是前缀/面包屑的来源
    而非块正文（`_body` 已把前缀剥掉），后者的表头按组重放，两者各由自己的测试逐行判。"""
    return "".join(
        "".join(node_lines(node))
        for node in document.nodes
        if _node_has_body(node)
        and not isinstance(node, Heading)
        and not (skip_tables and isinstance(node, Table))
    )


def _markdown(source: str) -> ParsedDocument:
    decoded = DecodedText(text=source, encoding="utf-8", fell_back=False)
    return parse_markdown(source, decoded=decoded)


def _handbuilt_document() -> ParsedDocument:
    """把每条渲染分支都踩一遍的 IR：兄弟标题、超长项、嵌套列表、跨页表、无 caption 图。"""
    long_paragraph = Paragraph(
        text="".join(f"第{i}条报销规则说明得足够长才能逼出句子级切分。" for i in range(30)),
        page=1,
    )
    nodes = (
        Heading(text="差旅报销制度", level=1, page=1),
        long_paragraph,
        Heading(text="申请流程", level=2, page=2),
        ListBlock(
            items=(
                "先在系统里提交出差申请单并等待主管审批。",
                "审批通过后预订机票与酒店，超标部分自理，这里的内容特意写得足够长以便"
                "触发单项被句切成多行续写下去。",
                "返程后七天内提交报销单。",
            ),
            ordered=True,
            page=2,
        ),
        ListBlock(items=("子项一", "子项二"), depth=3, page=2),
        Heading(text="报销标准", level=2, page=3),
        Paragraph(text="市内交通按实报。", page=3),
        Table(
            rows=tuple(
                (f"职级{index}", f"{index * 300}元", f"{index * 2}晚") for index in range(9)
            ),
            header=("职级", "上限", "住宿"),
            caption="住宿与交通限额表",
            page_start=3,
            page_end=5,
        ),
        Code(text="print('已提交报销单')", language="python", page=5),
        Heading(text="附则", level=1, page=6),
        Paragraph(text="本制度自发布之日起执行。", page=6),
        # 兄弟标题：面包屑不能串到上一章的同名小节
        Heading(text="申请流程", level=2, page=6),
        Paragraph(text="上一节只剩这一句。", page=6),
        ImagePlaceholder(
            page=6,
            reason=NoTextReason.NO_TEXT_LAYER,
            alt="流程图",
            caption="图 1 审批路径",
        ),
        ImagePlaceholder(page=7, reason=NoTextReason.NO_TEXT_LAYER, alt="佐证截图"),
    )
    return ParsedDocument(
        source_format=SourceFormat.PDF,
        parser="pdfminer",
        parser_version="20250000",
        nodes=nodes,
        page_count=7,
    )


_MARKDOWN_SOURCE = """# 差旅报销制度

国内出差需提前在系统里申请，**未经审批**的行程一律不予报销。

详细说明如下，这一段写得比较长，以便在紧预算下逼出句子级切分与跨块合并的行为差异。

## 申请流程

1. 提交出差申请单。
2. 主管审批通过后预订机票，超标部分自理，这一项的内容特意写得足够长以便触发单项被句切
   成多行续写下去。
3. 返程后提交报销单。

   - 嵌套子项一
   - 嵌套子项二

> 引用块里的表格也要能被拼回：
>
> | 职级 | 上限 | 住宿 |
> | --- | --- | --- |
> | 一般 | 300元 | 2晚 |
> | 经理 | 600元 | 3晚 |

```python
print("已提交报销单")
```

![流程图](/tmp/x.png)

见 ![佐证截图](/tmp/y.png) 与下方附表。
"""


@pytest.mark.parametrize(
    "config",
    _CONFIGS,
    ids=lambda c: f"max{c.max_tokens}_min{c.min_tokens}_prefix{c.embed_heading_prefix}",
)
def test_bodies_concatenate_back_to_the_rendered_nodes(config: ChunkConfig) -> None:
    """文档级拼接：去掉前缀与记号后，草案正文按 ordinal 序拼起来就是源节点的正文。"""
    document = _handbuilt_document()

    bodies = _bodies(document, config)
    rendered = _rendered(document)

    assert _collapsed(bodies) == _collapsed(rendered)
    assert rendered, "夹具没有正文，这条就成了空断言"


@pytest.mark.parametrize("config", _CONFIGS, ids=lambda c: f"max{c.max_tokens}")
def test_a_real_markdown_ir_also_concatenates_back(config: ChunkConfig) -> None:
    """真适配器的输出跑同一条等式。手搓 IR 只会想到自己记得的形状，这里补上没想到的。"""
    document = _markdown(_MARKDOWN_SOURCE)

    bodies = _bodies(document, config)
    rendered = _rendered(document)

    assert _collapsed(bodies) == _collapsed(rendered)
    assert len(document.nodes) > 5  # 夹具退化成一段话时这条就成了空断言


def test_a_node_split_across_drafts_loses_nothing_between_pieces() -> None:
    """同一节点被切成多块时，拼接等式要盖住「多个草案共享一个 node_index」这种情形。"""
    document = _handbuilt_document()
    config = ChunkConfig(max_tokens=25, min_tokens=20)

    plan = chunk_document(document, config)
    pieces = [draft for draft in plan.drafts if _LONG_PARAGRAPH_INDEX in draft.node_indices]

    assert len(pieces) > 1, "夹具没被切开，这条就成了空断言"
    source = "".join(node_lines(document.nodes[_LONG_PARAGRAPH_INDEX]))
    assert _collapsed("".join(_body(draft, config) for draft in pieces)) == _collapsed(source)


def test_the_degenerate_prefix_still_concatenates_back() -> None:
    """长标题吃掉大半预算时引擎不加前缀，但 `heading` 列照写——`_body` 必须跟上这个分叉。

    这条是 `_body` 判据的回归探测器：按「heading 非空」推断就会去剥一个不存在的前缀，于是一
    条本来成立的等式失败，并把故障指向引擎（实际错的是测试自己的假设）。反向也钉住：正文里
    确实没有标题那几个字，所以拼接等式只在「不剥」时才闭合。
    """
    long_heading = "关于跨部门差旅报销中需要额外说明的审批权限与例外情形的补充规定"
    document = ParsedDocument(
        source_format=SourceFormat.MARKDOWN,
        parser="markdown-it-py",
        parser_version="3.0.0",
        nodes=(
            Heading(text=long_heading, level=2, page=1),
            Paragraph(text="市内交通按实报，超标部分需提供说明。", page=1),
        ),
        page_count=1,
    )
    # 前缀估算 token * 2 > max_tokens 即退化：这条标题 30 字对 40 的预算正好越界
    config = ChunkConfig(max_tokens=40, min_tokens=20)

    plan = chunk_document(document, config)

    assert [draft.heading for draft in plan.drafts] == [long_heading], "夹具没走进退化档"
    assert _prefix_of(ChunkKind.TEXT, long_heading, config) is None
    assert not plan.drafts[0].text.startswith(long_heading)
    assert _collapsed(_bodies(document, config)) == _collapsed(_rendered(document))


def test_claimed_nodes_are_exactly_the_nodes_with_body_text() -> None:
    """覆盖性等式：有正文的非标题节点必被认领，没正文的必不被认领。

    两个方向都要判。只判「漏认领」会放过「凭空认领一个空节点」，那种块进检索是纯噪声。
    """
    for document in (_handbuilt_document(), _markdown(_MARKDOWN_SOURCE)):
        plan = chunk_document(document, ChunkConfig(max_tokens=60, min_tokens=40, table_max_rows=3))

        expected = {
            index
            for index, node in enumerate(document.nodes)
            if _node_has_body(node) and not isinstance(node, Heading)
        }
        assert _claimed(plan) == expected


def test_headings_live_only_in_the_path_column() -> None:
    """祖先标题只活在一列里：`normalized_text` 有它，任何 `text` 的正文部分都没有它。

    这条不是「测不到就算了」，而是把拍板的口径写成断言——将来有人想让前缀带上整条
    面包屑，这里会提醒他那等于让全库 `text_sha256` 在改标题层级时漂一遍。
    """
    document = _handbuilt_document()

    titles = [
        _collapsed("".join(node_lines(node)))
        for node in document.nodes
        if isinstance(node, Heading)
    ]
    bodies = _collapsed(_bodies(document, ChunkConfig(), skip_tables=True))
    summary = _collapsed(normalized_text(document))

    assert len(titles) >= 3 and all(titles)  # 夹具退化成没标题时，这条就成了空断言
    assert all(title not in bodies for title in titles)
    assert all(title in summary for title in titles)


def test_a_table_replays_its_header_and_renders_every_row_once() -> None:
    """表格逐组对齐：表头每组一次、caption 只在首组、数据行按 IR 行序一次不落。

    用行序而不是折叠字符串比对，是因为折叠看不见「两行调了顺序」与「表头被重放了三次」——
    前者让按行号回指原表错位，后者让 BM25 的词频被同一串列名顶掉。
    """
    for document in (_handbuilt_document(), _markdown(_MARKDOWN_SOURCE)):
        tables = [
            (index, node) for index, node in enumerate(document.nodes) if isinstance(node, Table)
        ]
        assert tables, "夹具里没有表格，这条就成了空断言"
        plan = chunk_document(document, ChunkConfig(max_tokens=45, min_tokens=30, table_max_rows=2))
        for index, node in tables:
            groups = [draft for draft in plan.drafts if index in draft.node_indices]
            lines = node_lines(node)
            has_header = bool(node.header)
            header_line = lines[0] if has_header and lines[0] else None
            data = lines[1 if has_header else 0 : len(lines) - (1 if node.caption else 0)]

            rebuilt: list[str] = []
            for position, draft in enumerate(groups):
                rows = draft.text.splitlines()
                if header_line is not None:
                    assert rows[0] == header_line, "分组后的表头行没被重放"
                    rows = rows[1:]
                if node.caption and position == 0:
                    assert rows[-1] == node.caption, "caption 应随首组发射一次"
                    rows = rows[:-1]
                assert rows
                rebuilt.extend(rows)
            assert rebuilt == data


def test_a_table_never_shares_a_draft_with_another_node() -> None:
    """表格块不与任何邻居合并（`_STRUCTURAL_KINDS`）：拼回来就是第二个表头行夹着 caption。"""
    document = _handbuilt_document()

    plan = chunk_document(document, ChunkConfig(max_tokens=30, min_tokens=25, table_max_rows=1))

    assert all(
        len(draft.node_indices) == 1 for draft in plan.drafts if draft.kind is ChunkKind.TABLE
    )


def test_a_zero_column_table_agrees_with_the_line_renderer() -> None:
    """`header=()` 的零列表：IR 合法，`node_lines` 不认它有表头，分组侧也不能认。

    两侧判据分叉时，行序哨兵会以「node_lines 漂移」的名义报出一个错原因，而真原因是一张
    没列的表——用户内容让流水线 500，且日志指向错误的模块。
    """
    document = ParsedDocument(
        source_format=SourceFormat.XLSX,
        parser="openpyxl",
        parser_version="3.1",
        nodes=(Table(rows=((),), header=()), Paragraph(text="还有一句正文。")),
        page_count=1,
    )

    plan = chunk_document(document, ChunkConfig())

    assert [draft.kind for draft in plan.drafts] == [ChunkKind.TEXT]
    assert _claimed(plan) == {1}


def test_a_caption_less_image_is_retrievable_but_unclaimed() -> None:
    """`has_retrievable_text` 与「能切出块」之间唯一的那道缝，写明白而不是绕开。

    扫描件有页、有图、没有文字层：判空必须为真（否则整本图集被拒收成「文件无法解析」），
    但它确实一个块都产不出。两者的差就是那条 note 存在的原因。
    """
    document = ParsedDocument(
        source_format=SourceFormat.PDF,
        parser="pdfminer",
        parser_version="20250000",
        nodes=(
            ImagePlaceholder(
                page=1,
                reason=NoTextReason.NO_TEXT_LAYER,
                alt="只有 alt",
            ),
        ),
        page_count=1,
    )

    plan = chunk_document(document, ChunkConfig())

    assert has_retrievable_text(document.nodes) is True
    assert plan.drafts == ()
    assert [note.code.value for note in plan.notes] == ["no_retrievable_chunks"]
