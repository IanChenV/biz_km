"""分块引擎：章节栈、节点分派、短块合并、ordinal 装配。

这个文件里最值得守的是三类断言，它们各自的失败都是**静默**的：

- **面包屑归属**（兄弟标题、跨节合并）：写错时正文全对、只有 `section_path` / `heading` 错，
  从检索结果里看不出来，只有引用页会露馅。所以每条合并规则都用双兄弟 / 孤儿尾巴的样本钉。
- **不丢字**：合并、切分、分组三条路径都可能悄悄吃掉内容，断言都用「拼回来等于原文」而不是
  「块数看起来对」。跨层的逐字符等式在 `test_chunking_serialize_parity.py`。
- **确定性**：金标准 sha256 字面量。进程内重放只能证明「同一份内存里的两次调用相同」，
  证明不了集合迭代序、`PYTHONHASHSEED` 变化下的稳定性——只有写死的哈希能，改算法时它会炸。
"""

from __future__ import annotations

import re

from kb.db.models.enums import ChunkKind
from kb.services.chunking import (
    ChunkConfig,
    SectionStack,
    chunk_document,
)
from kb.services.chunking.draft import HEADING_MAX_CHARS
from kb.services.chunking.engine import _STRUCTURAL_KINDS
from kb.services.chunking.split import _HEADING_GAP
from kb.services.parsing import content_sha256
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


def _doc(*nodes: object, page_count: int | None = None) -> ParsedDocument:
    return ParsedDocument(
        source_format=SourceFormat.PDF,
        parser="pdfminer",
        parser_version="20250000",
        nodes=tuple(nodes),  # type: ignore[arg-type]
        page_count=page_count,
    )


def _para(text: str, page: int | None = None) -> Paragraph:
    return Paragraph(text=text, page=page)


def _long_prose(repeats: int) -> str:
    """每轮 33 token，便于把预算写成整数。"""
    return "这一段的正文足够长，重复若干次就能越过合并阈值。" * repeats


# --------------------------------------------------------------------------
# SectionStack


def test_a_sibling_heading_replaces_its_predecessor() -> None:
    stack = SectionStack().push(Heading("第一章", 1)).push(Heading("第二章", 1))

    assert stack.path == ("第二章",)


def test_a_deeper_heading_keeps_its_ancestors() -> None:
    stack = SectionStack().push(Heading("差旅", 1)).push(Heading("报销", 2))

    assert stack.path == ("差旅", "报销")
    assert stack.leaf == "报销"


def test_a_shallower_heading_pops_every_deeper_level() -> None:
    stack = (
        SectionStack()
        .push(Heading("差旅", 1))
        .push(Heading("报销", 2))
        .push(Heading("附录", 3))
        .push(Heading("结算", 1))
    )

    assert stack.path == ("结算",)


def test_an_empty_stack_has_no_leaf_and_no_path() -> None:
    stack = SectionStack()

    assert stack.path == ()
    assert stack.leaf is None


def test_push_returns_a_new_stack() -> None:
    """不可变性不是装饰：装配过程中就地改栈，已经产出的草案会跟着漂。"""
    base = SectionStack().push(Heading("甲", 1))
    advanced = base.push(Heading("乙", 2))

    assert base.path == ("甲",)
    assert advanced.path == ("甲", "乙")


def test_push_rejects_anything_that_is_not_a_heading() -> None:
    try:
        SectionStack().push("标题")  # type: ignore[arg-type]
    except TypeError as error:
        assert "Heading" in str(error)
    else:  # pragma: no cover
        raise AssertionError("push 必须拒掉非 Heading")


def test_levels_must_be_strictly_increasing() -> None:
    """这条构造期校验就是「弹出方向写反」的探测器：方向错了栈里会出现同级或倒序层级。"""
    for levels in (((2, "甲"), (2, "乙")), ((3, "甲"), (1, "乙")), ((0, "甲"),)):
        try:
            SectionStack(levels=levels)  # type: ignore[arg-type]
        except ValueError as error:
            assert "递增" in str(error) or ">= 1" in str(error)
        else:  # pragma: no cover
            raise AssertionError(f"非法层级竟然通过了：{levels}")


def test_a_blank_title_is_rejected() -> None:
    try:
        SectionStack(levels=((1, "   "),))
    except ValueError as error:
        assert "空白" in str(error)
    else:  # pragma: no cover
        raise AssertionError("空白标题必须被拒")


# --------------------------------------------------------------------------
# 节点分派


def test_headings_never_become_chunks() -> None:
    plan = chunk_document(_doc(Heading("只有标题", 1), Heading("另一章", 1)))

    assert plan.drafts == ()


def test_ordinals_are_dense_from_zero() -> None:
    plan = chunk_document(
        _doc(Heading("甲", 1), _para(_long_prose(20)), _para(_long_prose(20)), page_count=3)
    )

    assert [draft.ordinal for draft in plan.drafts] == list(range(len(plan.drafts)))
    assert len(plan.drafts) > 1


def test_a_paragraph_over_budget_splits_without_losing_a_character() -> None:
    text = _long_prose(20)
    plan = chunk_document(_doc(_para(text)), ChunkConfig(max_tokens=40, min_tokens=10))

    # 文档没有标题，所以没有前缀：拼回去必须逐字符等于原文
    assert len(plan.drafts) > 1
    assert "".join(draft.text for draft in plan.drafts) == text


def test_only_the_leaf_title_is_prefixed_to_the_body() -> None:
    plan = chunk_document(_doc(Heading("差旅", 1), Heading("报销标准", 2), _para("提前三天。")))
    draft = plan.drafts[0]

    assert draft.text == "报销标准\n\n提前三天。"
    assert draft.section_path == "差旅 > 报销标准"
    assert draft.heading == "报销标准"


def test_an_ancestor_change_moves_only_the_path_column() -> None:
    """已拍板的口径：前缀只带叶子标题。上级章节改名不该让整片正文的向量作废。"""
    first = chunk_document(_doc(Heading("2024 版", 1), Heading("报销", 2), _para("同样正文。")))
    second = chunk_document(_doc(Heading("2026 版", 1), Heading("报销", 2), _para("同样正文。")))

    assert first.drafts[0].text_sha256 == second.drafts[0].text_sha256
    assert first.drafts[0].section_path != second.drafts[0].section_path


def test_the_separator_only_moves_the_path_column() -> None:
    document = _doc(Heading("差旅", 1), Heading("报销", 2), _para("提前三天。"))
    spaced = chunk_document(document, ChunkConfig(path_separator=" / "))
    dashed = chunk_document(document, ChunkConfig(path_separator=" > "))

    assert spaced.drafts[0].section_path == "差旅 / 报销"
    assert spaced.drafts[0].text_sha256 == dashed.drafts[0].text_sha256


def test_turning_the_prefix_off_leaves_the_body_alone() -> None:
    document = _doc(Heading("章", 1), _para("正文一句。"))

    plain = chunk_document(document, ChunkConfig(embed_heading_prefix=False))

    assert plain.drafts[0].text == "正文一句。"
    assert plain.drafts[0].heading == "章"  # 列还在，只是不进 text
    assert plain.drafts[0].text_sha256 != chunk_document(document).drafts[0].text_sha256


def test_prose_before_the_first_heading_has_no_breadcrumb() -> None:
    plan = chunk_document(_doc(_para("开篇交代。"), Heading("正文", 1), _para("进入正题。")))

    first = plan.drafts[0]
    assert first.section_path is None
    assert first.heading is None
    assert first.text == "开篇交代。"


def _mixed() -> ParsedDocument:
    return _doc(
        Heading("A", 1),
        _para("甲甲甲。"),
        ListBlock(items=("一", "二")),
        Table(rows=(("x", "y"),)),
        Code(text="z = 1", language="python"),
        ImagePlaceholder(page=2, reason=NoTextReason.NO_TEXT_LAYER, caption="图一"),
        Heading("B", 2),
        _para("乙乙乙。"),
        page_count=2,
    )


def test_node_indices_name_only_chunk_forming_nodes() -> None:
    plan = chunk_document(_mixed(), ChunkConfig(min_tokens=1))
    indices = [index for draft in plan.drafts for index in draft.node_indices]

    # 标题（0、6）与它自身不成块；其余每个节点恰好被认领一次
    assert sorted(indices) == [1, 2, 3, 4, 5, 7]
    assert len(indices) == len(set(indices))


def test_each_kind_comes_from_the_ir_mapping_rather_than_a_local_guess() -> None:
    plan = chunk_document(_mixed(), ChunkConfig(min_tokens=1))
    node = _mixed().nodes

    mapping = {draft.kind for draft in plan.drafts}
    assert mapping == {ChunkKind.TEXT, ChunkKind.LIST, ChunkKind.TABLE, ChunkKind.CODE} | {
        ChunkKind.IMAGE_CAPTION
    }
    for draft in plan.drafts:
        for index in draft.node_indices:
            assert node[index].chunk_kind is draft.kind


def test_pages_are_the_union_of_the_merged_nodes() -> None:
    """并块的页区间取并集：只留第一页会让引用指向另一句所在的页码。"""
    plan = chunk_document(
        _doc(
            Heading("章", 1),
            _para("第一页正文。", page=1),
            _para("第三页正文。", page=3),
            page_count=3,
        ),
        ChunkConfig(min_tokens=80, max_tokens=512),
    )
    merged = [draft for draft in plan.drafts if len(draft.node_indices) > 1]

    assert merged, "构造上应当发生一次向后合并，否则这条断言是空的"
    for draft in merged:
        assert (draft.page_start, draft.page_end) == (1, 3)


def test_a_node_without_a_page_leaves_both_columns_none() -> None:
    """md / docx / xlsx 没有页概念，`None` 是契约而不是缺省值。"""
    plan = chunk_document(_doc(_para("无页码的正文。")))

    assert (plan.drafts[0].page_start, plan.drafts[0].page_end) == (None, None)


def test_an_image_placeholder_without_a_caption_produces_no_chunk() -> None:
    """alt 是装饰文本，`node_lines` 也不收它；硬凑一块会让它在检索里以空正文出现。"""
    document = _doc(
        ImagePlaceholder(page=1, reason=NoTextReason.NO_TEXT_LAYER, alt="logo"), page_count=1
    )

    plan = chunk_document(document)

    assert plan.drafts == ()
    assert [note.code.value for note in plan.notes] == ["no_retrievable_chunks"]


# --------------------------------------------------------------------------
# 表格与代码


def test_every_table_group_starts_with_the_header_and_only_the_first_carries_the_caption() -> None:
    table = Table(
        rows=tuple((f"姓名{i}", f"部门{i}") for i in range(7)),
        header=("姓名", "部门"),
        caption="名单",
    )

    plan = chunk_document(_doc(table), ChunkConfig(min_tokens=1, table_max_rows=3))

    bodies = [draft.text for draft in plan.drafts]
    assert len(bodies) == 3
    assert all(body.startswith("姓名 部门") for body in bodies)
    assert [body.count("名单") for body in bodies] == [1, 0, 0]


def test_table_groups_are_never_glued_back_together() -> None:
    """表格/代码的边界由结构决定，不是「不够长」的碎片；并回去会造出第二个表头行。"""
    assert frozenset({ChunkKind.TABLE, ChunkKind.CODE}) == _STRUCTURAL_KINDS
    rows = tuple((f"甲{i}", f"乙{i}") for i in range(7))
    header = ("列一", "列二")
    big = Table(rows=rows, header=header)
    other = Table(rows=(("只有一行", "另一列"),), header=header)

    # min_tokens 高于整表长度也不许把行组、表与表重新粘起来
    split = chunk_document(_doc(big), ChunkConfig(min_tokens=500, table_max_rows=3))
    doubled = chunk_document(_doc(other, big), ChunkConfig(min_tokens=500, table_max_rows=3))

    assert len(split.drafts) == 3
    assert [draft.kind for draft in split.drafts] == [ChunkKind.TABLE] * 3
    assert [draft.kind for draft in doubled.drafts] == [ChunkKind.TABLE] * 4
    assert all(draft.text.count("列一 列二") == 1 for draft in doubled.drafts)


def test_a_code_block_never_absorbs_a_neighbour() -> None:
    plan = chunk_document(
        _doc(Code(text="a = 1"), Code(text="b = 2")), ChunkConfig(min_tokens=500, max_tokens=512)
    )

    assert [draft.text for draft in plan.drafts] == ["a = 1", "b = 2"]


def test_a_cross_page_table_keeps_its_page_range_on_every_group() -> None:
    """IR 没有逐行页码，按行数猜页是引用页码的静默错误源。"""
    table = Table(
        rows=tuple((f"甲{i}", f"乙{i}") for i in range(7)),
        header=("列一", "列二"),
        page_start=3,
        page_end=6,
    )

    plan = chunk_document(_doc(table, page_count=6), ChunkConfig(min_tokens=1, table_max_rows=3))

    assert {(d.page_start, d.page_end) for d in plan.drafts} == {(3, 6)}


def test_a_code_block_stays_whole_even_past_the_token_budget() -> None:
    """按行切开会把一段能跑的代码变成两截跑不了的文本。"""
    code = "\n".join(f"step_{index} = call({index})" for index in range(40))

    plan = chunk_document(_doc(Code(text=code)), ChunkConfig(max_tokens=30, min_tokens=5))

    assert len(plan.drafts) == 1
    assert plan.drafts[0].text == code
    assert plan.drafts[0].token_count > 30


def test_an_oversized_list_item_keeps_its_marker_on_the_first_line_only() -> None:
    """续行带记号等于凭空多出 IR 里不存在的一项，跨层拼回 node_lines 会多出一项。

    这里同时钉「首行只放第一片」：写成 `记号 + 整项` 会让那一项出现两遍（首行全文、后面每片
    又一遍），看起来只是块长了一点，实际是把同一句话嵌进了 BM25 语料。
    """
    item = "很长的一项内容，需要按句切开才放得下。" * 4
    plan = chunk_document(
        _doc(Heading("清单", 1), ListBlock(items=(item, "短项"), ordered=True)),
        ChunkConfig(max_tokens=30, min_tokens=5),
    )
    # 每块前两行是「清单 / 空行」的标题前缀
    body_lines = [line for draft in plan.drafts for line in draft.text.splitlines()[2:]]
    markers = [line for line in body_lines if line.startswith(("1. ", "2. "))]

    assert len(plan.drafts) > 1
    assert markers == ["1. 很长的一项内容，需要按句切开才放得下。", "2. 短项"]
    stripped = [re.sub(r"^\s*\d+\. ", "", line) for line in body_lines]
    assert "".join(stripped) == item + "短项"


# --------------------------------------------------------------------------
# 短块合并


def test_two_short_blocks_in_the_same_section_merge_backwards() -> None:
    plan = chunk_document(
        _doc(Heading("章", 1), _para("第一短句。"), _para("第二短句。")),
        ChunkConfig(min_tokens=80, max_tokens=512),
    )

    assert len(plan.drafts) == 1
    assert plan.drafts[0].node_indices == (1, 2)
    assert plan.drafts[0].text == "章\n\n第一短句。\n\n第二短句。"


def test_merging_never_crosses_kinds() -> None:
    plan = chunk_document(
        _doc(Heading("章", 1), _para("一句正文。"), ListBlock(items=("一项",))),
        ChunkConfig(min_tokens=80, max_tokens=512),
    )

    assert [draft.kind for draft in plan.drafts] == [ChunkKind.TEXT, ChunkKind.LIST]


def test_merging_never_exceeds_the_token_budget() -> None:
    plan = chunk_document(
        _doc(Heading("章", 1), *(_para(_long_prose(2)) for _ in range(8))),
        ChunkConfig(min_tokens=60, max_tokens=100),
    )

    assert all(draft.token_count <= 100 for draft in plan.drafts)


def test_merged_node_indices_keep_the_sources_once() -> None:
    """同一节点被切成两片再并回来时，来源只能记一次（(1, 1) 会在装配期抛错）。"""
    document = _doc(Heading("章", 1), _para(_long_prose(6)))
    plan = chunk_document(document, ChunkConfig(max_tokens=40, min_tokens=5))

    for draft in plan.drafts:
        assert list(draft.node_indices) == sorted(set(draft.node_indices))


def test_an_orphan_tail_joins_the_next_sections_block() -> None:
    """尾巴挂在自己节尾，引用就指向一节只剩一句话；并入下一节是刻意选的那一侧。"""
    plan = chunk_document(
        _doc(
            Heading("甲章", 1),
            _para("上一节只剩这一句。"),
            Heading("乙章", 1),
            _para(_long_prose(4)),
        ),
        ChunkConfig(min_tokens=80, max_tokens=512),
    )

    assert len(plan.drafts) == 1
    draft = plan.drafts[0]
    assert draft.node_indices == (1, 3)
    assert draft.heading == "乙章"
    assert draft.text.startswith("乙章\n\n上一节只剩这一句。\n\n")


def test_a_tail_bigger_than_its_successor_stays_put() -> None:
    """并过去会让少数顶掉多数的面包屑——宁可留两个各自正确的块。"""
    plan = chunk_document(
        _doc(Heading("甲章", 1), _para(_long_prose(2)), Heading("乙章", 1), _para("就一句。")),
        ChunkConfig(min_tokens=80, max_tokens=512),
    )

    assert [(d.heading, d.node_indices) for d in plan.drafts] == [("甲章", (1,)), ("乙章", (3,))]


def test_two_short_blocks_from_different_sections_do_not_merge() -> None:
    """跨节合并要改归属，代价必须换到东西：并完仍短于 min_tokens 就是白错引一次。"""
    plan = chunk_document(
        _doc(
            Heading("甲章", 1), _para("甲章的一句话。"), Heading("乙章", 1), _para("乙章的一句话。")
        ),
        ChunkConfig(min_tokens=80, max_tokens=512),
    )

    assert [(d.heading, d.text) for d in plan.drafts] == [
        ("甲章", "甲章\n\n甲章的一句话。"),
        ("乙章", "乙章\n\n乙章的一句话。"),
    ]


def test_sibling_sections_get_their_own_breadcrumbs() -> None:
    """弹出方向写成 `<=` 时正文全对、只有面包屑多出一条同层标题，这条是唯一的探测器。"""
    plan = chunk_document(
        _doc(
            Heading("一级", 1),
            Heading("子甲", 2),
            _para("子甲的内容。"),
            Heading("子乙", 2),
            _para("子乙的内容。"),
        ),
        ChunkConfig(min_tokens=1),
    )

    assert [draft.section_path for draft in plan.drafts] == ["一级 > 子甲", "一级 > 子乙"]


# --------------------------------------------------------------------------
# 本轮修掉的两个静默口径：caption 的预算归属、超长标题的三处用法


def test_the_first_table_group_pays_for_its_caption() -> None:
    """caption 随首组进块文本，就必须进首组的预算。

    修前的形态（2026-12-08 实测）：`is_first` 写成 `not groups and not current`，与「current
    非空才判预算」那个分支互斥，`caption_cost` 一次都没参与过判断。于是预算 40 的首组装出
    62 token——块文本允许超预算（超了挂 note 而不是裁），所以这里错的不是「超了」，
    而是**该断组的地方没断**，一行数据被 caption 挤了出去却没人知道。
    """
    table = Table(
        rows=(("甲乙丙丁戊", "一二三四五"),) * 4,
        header=("列一", "列二"),
        caption="限额说明" * 4,
    )

    plan = chunk_document(_doc(table), ChunkConfig(max_tokens=40, min_tokens=1, table_max_rows=10))

    assert len(plan.drafts) > 1, "样本没让表格断组，这条就没在测预算"
    assert any("限额说明" in draft.text for draft in plan.drafts), "caption 没进任何一块"
    assert all(draft.token_count <= 40 for draft in plan.drafts), [
        (draft.ordinal, draft.token_count) for draft in plan.drafts
    ]


def test_an_overlong_heading_is_clipped_once_and_everywhere() -> None:
    """标题有三处用法：`heading` 列、正文前缀、前缀占的预算。三处各算一次就会分叉。

    修前（2026-12-08 实测）：列截到 512、前缀**不截**、预算按截断值算——一篇 600 字的标题
    会让正文前缀比整块预算还大，块文本超发而 `heading` 列只有 512，两边对不上，且
    `test_chunking_serialize_parity` 的「前缀 == heading 列」那条只在带前缀的块上成立。
    现在 `SectionStack.push` 规范化一次，三处都读同一个值；前缀吃掉大半预算时退化为不加。
    """
    body = _para("正文一句话。" * 5)

    huge = chunk_document(_doc(Heading("标" * 600, 1), body), ChunkConfig(max_tokens=512)).drafts[0]
    assert huge.heading == "标" * HEADING_MAX_CHARS
    assert huge.token_count <= 512
    # 前缀成本 * 2 > 整块预算 ⇒ 不加前缀（标题仍在 heading / section_path 两列里）
    assert not huge.text.startswith(huge.heading)

    affordable = chunk_document(
        _doc(Heading("题" * 100, 1), body), ChunkConfig(max_tokens=512)
    ).drafts[0]
    assert affordable.text.startswith(f"{affordable.heading}{_HEADING_GAP}")


def test_a_heading_with_leading_whitespace_does_not_become_an_empty_column() -> None:
    """IR 只保证标题**非空白**（`_require_non_blank`），不保证没有前导空白。

    先截断后 strip 的话，`" " * 600 + "尾部"` 截成 512 个空格，`ChunkDraft` 的列校验拒收
    「全空白标题」——那是一次装配期 500，而用户的文档只是标题里多打了几个空格。
    """
    draft = chunk_document(_doc(Heading(" " * 600 + "尾部", 1), _para("正文。"))).drafts[0]

    assert draft.heading == "尾部"
    assert draft.text.startswith(f"尾部{_HEADING_GAP}")
    assert draft.section_path == "尾部"


# --------------------------------------------------------------------------
# note 与边界


def test_an_over_byte_chunk_is_emitted_with_a_note_rather_than_dropped() -> None:
    """拒不拒入库是编排层的决定，分块层只留痕。"""
    huge = Table(rows=(("很长的单元格内容" * 400, "乙"),), header=("列一", "列二"))

    plan = chunk_document(_doc(huge), ChunkConfig(max_text_bytes=1024))

    assert len(plan.drafts) == 1
    assert plan.drafts[0].text_bytes > 1024
    assert [(note.code.value, note.ordinal) for note in plan.notes] == [("over_milvus_text_cap", 0)]
    assert "1024" in plan.notes[0].detail


def test_a_block_too_big_for_the_column_says_so_in_the_note() -> None:
    """超舒适区与超列宽是两档，日志必须能分开读。

    只写「超过 Milvus text 列安全上限 12288」的 note，读日志的人会以为「稍超一点，放行没事」，
    而 120000 字节的块照原样 INSERT 进 `chunk.text` 就是 MySQL 1406 → 未映射异常 → 500。
    这一档必须点名 65535，因为它是列宽这个已知量，而 Milvus 那侧的单位歧义本机没测。
    """
    huge = Code(text="x = 1\n" * 20_000)

    plan = chunk_document(_doc(huge), ChunkConfig())

    assert len(plan.drafts) == 1
    assert plan.drafts[0].is_storable is False
    assert plan.summary()["not_storable"] == 1
    detail = plan.notes[0].detail
    assert "120000" in detail and "65535" in detail


def test_a_block_over_the_comfort_zone_but_storable_is_not_marked_uninsertable() -> None:
    """舒适区与红线之间（例如 20000 字节）只发 note，不谎报「MySQL 插不进去」。

    谎报的代价是编排层去拆一个本可以直接落库的块，或者把整版判失败。Milvus 那侧能不能收
    这一档仍未实测，所以这条只否掉「不可入库」的说法，不否掉「需不需要拆」的问题。
    """
    body = "很长的单元格内容" * 700  # 每字 3 字节 → 远超 12288，仍小于 65535
    table = Table(rows=((body, "乙"),), header=("列一", "列二"))

    plan = chunk_document(_doc(table), ChunkConfig())

    draft = plan.drafts[0]
    assert 12_288 < draft.text_bytes <= 65_535
    assert draft.is_storable is True
    assert plan.summary()["not_storable"] == 0
    assert "65535" not in plan.notes[0].detail


def test_lowering_the_byte_gate_changes_only_the_notes() -> None:
    document = _doc(_para(_long_prose(3)))
    strict = chunk_document(document, ChunkConfig(max_text_bytes=64))
    loose = chunk_document(document, ChunkConfig(max_text_bytes=4096))

    assert [d.text_sha256 for d in strict.drafts] == [d.text_sha256 for d in loose.drafts]
    assert strict.notes and not loose.notes


def test_a_fully_blank_table_yields_no_drafts_and_one_note() -> None:
    """与 `has_retrievable_text` 同口径：全空表格是一张合法的表，但零可检索内容。"""
    plan = chunk_document(_doc(Table(rows=(("  ", "  "),))))

    assert plan.drafts == ()
    assert [note.code.value for note in plan.notes] == ["no_retrievable_chunks"]
    assert content_sha256(_doc(Table(rows=(("  ", "  "),)))) == content_sha256(
        _doc(Table(rows=(("", ""),)))
    )


def test_it_rejects_a_document_that_is_not_an_ir() -> None:
    for bad in (None, "正文", [Paragraph(text="甲")]):
        try:
            chunk_document(bad)  # type: ignore[arg-type]
        except TypeError as error:
            assert "ParsedDocument" in str(error)
        else:  # pragma: no cover
            raise AssertionError(f"{bad!r} 竟然通过了")


def test_it_rejects_a_config_of_the_wrong_type() -> None:
    try:
        chunk_document(_doc(_para("正文。")), config={"max_tokens": 10})  # type: ignore[arg-type]
    except TypeError as error:
        assert "ChunkConfig" in str(error)
    else:  # pragma: no cover
        raise AssertionError("裸 dict 配置必须被拒")


# --------------------------------------------------------------------------
# 确定性


def test_the_same_ir_produces_the_same_plan_twice_in_process() -> None:
    document = _mixed()

    first = chunk_document(document, ChunkConfig(min_tokens=80, max_tokens=512))
    second = chunk_document(document, ChunkConfig(min_tokens=80, max_tokens=512))

    assert first.fingerprint() == second.fingerprint()
    assert [d.text_sha256 for d in first.drafts] == [d.text_sha256 for d in second.drafts]


def _golden_document() -> ParsedDocument:
    """覆盖每条会改变输出的规则：章节栈、句子切分、表头重复、单项超长、代码原子、跨页表。

    金标准的价值在于「一次跑过全部规则」，所以这里的样本刻意重叠：同一篇里既有兄弟标题又有
    孤儿尾巴，既有空白单元格又有无 caption 的占位节点。
    """
    return _doc(
        Heading("差旅报销制度", 1),
        _para("本制度适用于全体员工，国内出差需提前在系统内提交申请。" * 6, page=1),
        Heading("申请流程", 2),
        _para("第一步：填写出差申请单。", page=2),
        ListBlock(
            items=(
                "出差申请需要提前三天提交，并经直属上级与部门负责人两级审批后方可预订差旅。" * 3,
                "变更行程需重新提交申请",
                "撤回申请无需审批",
            ),
            ordered=True,
            depth=1,
            page=2,
        ),
        Heading("报销标准", 2),
        _para("交通与住宿限额见下表。", page=3),
        _para("限额不含市内交通费。", page=4),
        Table(
            rows=tuple(
                (f"职级{index}", f"{400 + index * 50} 元/晚", "实报" if index % 2 else "限额")
                for index in range(9)
            ),
            header=("职级", "住宿限额", "口径"),
            caption="2026 年住宿限额表",
            page_start=3,
            page_end=5,
        ),
        # 长 caption + 贵行：这张表**由 token 预算切断**（`table_max_rows=4` 正好等于它的行数，
        # 所以行上限不参与），于是 caption 计不计入首组预算会让金标准指纹变。2026-12-08 实测：
        # 计入 → 组形状 (1,3)，两组都 ≤60；不计入 → (3,1)，首组 79 token。
        Table(
            rows=tuple((f"高级项目经理第{index}档", "按实报销不设上限") for index in range(4)),
            header=("岗位名称", "结算口径"),
            caption="表二说明口径如下所述" * 2,
            page_start=4,
            page_end=4,
        ),
        Table(rows=(("  ", "  "),), header=("空表头", "第二列")),
        Heading("附则", 1),
        _para("本附则只有一句话。", page=6),
        Code(text="def limit(level: int) -> int:\n    return 400 + level * 50", language="python"),
        ImagePlaceholder(page=6, reason=NoTextReason.NO_TEXT_LAYER, caption="图 1 审批链路"),
        ImagePlaceholder(page=7, reason=NoTextReason.UNSUPPORTED_OBJECT, alt="无 caption 的图"),
        Heading("申请流程", 2),
        _para("同名标题出现在另一章之下，用来钉住面包屑不串。", page=7),
        page_count=7,
    )


#: 金标准的配置刻意比默认值紧：`max_tokens=60` / `table_max_rows=4` 让段落真的按句裂开、
#: 表格真的分组，`max_text_bytes=150` 让 note 那一支也进指纹。默认值下一整篇只出十几块，
#: 指纹就成了「几乎没跑过任何分支」的常量，起不到回归探测的作用。
_GOLDEN_CONFIG = ChunkConfig(max_tokens=60, min_tokens=40, table_max_rows=4, max_text_bytes=150)

#: 金标准：`_golden_document()` 在 `_GOLDEN_CONFIG` 下的计划指纹。跨进程的哈希序漂移只有
#: 写死的字面量能抓——改任何切分/渲染/合并规则都要抬 `CHUNK_RULES_REVISION`，届时这条断言
#: 必须炸一次并由人重新取值。
#: r2 重新取值（2026-12-08）：caption 预算与前缀口径两处修复都改变输出，取值前做过两次核对——
#: 样本形状仍由 `test_the_golden_plan_actually_exercises_every_branch` 钉住，且把两条修复逐一
#: 还原后本指纹确实变化（caption 那一支还原后从 93b41cd1 变 48fe88bd；前缀两支由
#: `test_an_overlong_heading_*` 与 `test_a_heading_with_leading_whitespace_*` 抓住）。
_GOLDEN_FINGERPRINT = "93b41cd1af18ce1dd896729851bf6346ae5c27d107c41d45aad558d8f699db2a"


def test_the_golden_plan_actually_exercises_every_branch() -> None:
    """先钉形状，再钉哈希：样本退化成一个单块时，哈希照样稳定，但那条断言已经没在测东西了。"""
    plan = chunk_document(_golden_document(), _GOLDEN_CONFIG)

    assert {draft.kind for draft in plan.drafts} == set(ChunkKind)
    assert len(plan.drafts) > 10
    assert any(len(draft.node_indices) > 1 for draft in plan.drafts), "短块合并没被跑到"
    assert any(
        len(draft.text.splitlines()) > 2 for draft in plan.drafts if draft.kind is ChunkKind.LIST
    ), "单项超长的列表没被跑到"
    assert any(draft.text_bytes > 150 for draft in plan.drafts), "note 那一支没被跑到"
    assert plan.notes, "超字节闸的 note 应当出现"

    # caption 预算这一支必须真的在跑：表二的行上限是 4 而它恰好有 4 行，只有「caption 计入
    # 首组预算」才会把它切成 (1, 3)。不计入时首组是三行 + caption（79 token，越预算）
    captioned = [draft for draft in plan.drafts if "表二说明" in draft.text]
    assert len(captioned) == 1, "caption 只该落在首组"
    assert len(captioned[0].text.splitlines()) == 3, (
        f"表二首组不是「表头 + 1 行 + caption」，caption 的预算归属又漂了：{captioned[0].text!r}"
    )
    assert all(draft.token_count <= 60 for draft in plan.drafts if draft.kind is ChunkKind.TABLE)


def test_the_fingerprint_matches_the_golden_literal() -> None:
    plan = chunk_document(_golden_document(), _GOLDEN_CONFIG)

    # 先断言样本没退化成空计划，再比哈希：只看哈希的话，一份「零草案」的计划同样是稳定值，
    # 这条断言会在样本被改坏之后继续绿着，而它承诺的是「跑过全部规则的那份输出没漂」
    assert len(plan.drafts) > 10, "金标准样本退化，哈希不再有意义"
    assert plan.fingerprint() == _GOLDEN_FINGERPRINT
