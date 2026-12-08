"""切分原语：只做「按边界切」，不看章节栈、不赋 ordinal、不碰数据库。

这里的函数都是纯函数，输入输出都是元组。最值得钉的两类断言：

- **不丢字**：`"".join(split_prose(...)) == 原文`。切分丢字是整条链路上最难发现的错——
  报告里没有任何异常，只是那部分内容永远检索不到。
- **不越预算**：每片都 <= `max_tokens`，除非它本身就是一个原子单元（表格一行、代码一行）。
"""

from __future__ import annotations

import pytest

from kb.db.models.enums import ChunkKind
from kb.services.chunking import split as split_module
from kb.services.chunking.draft import HEADING_MAX_CHARS, SECTION_PATH_MAX_CHARS
from kb.services.chunking.split import (
    KINDS_WITH_HEADING_PREFIX,
    TableGroup,
    clip_to_width,
    compose_chunk_text,
    group_table,
    list_item_prefix,
    project_section,
    render_list_items,
    split_prose,
)
from kb.services.chunking.tokens import estimate_token_count
from kb.services.parsing import node_lines
from kb.services.parsing.ir import ListBlock, Table


def _sentences(count: int) -> str:
    """每句 12 个汉字 + 句号 = 13 token，便于把预算算成整数。"""
    return "".join(f"第{i}节内容填充到足够长度。" for i in range(count))


def test_short_prose_is_returned_untouched() -> None:
    text = "国内出差需提前申请。"

    assert split_prose(text, max_tokens=512) == (text,)


def test_splitting_never_loses_a_character() -> None:
    text = _sentences(40)

    pieces = split_prose(text, max_tokens=40)

    assert "".join(pieces) == text
    assert len(pieces) > 1


def test_pieces_stay_within_the_budget() -> None:
    pieces = split_prose(_sentences(60), max_tokens=30)

    assert all(estimate_token_count(piece) <= 30 for piece in pieces)


def test_the_cut_lands_on_a_sentence_boundary_when_it_can() -> None:
    """预算刚好容得下一句时，切点必须落在句号之后而不是句子中间。"""
    text = "第一句话内容够长。第二句话内容也够长。"

    pieces = split_prose(text, max_tokens=13)

    assert pieces == ("第一句话内容够长。", "第二句话内容也够长。")


def test_a_punctuation_free_run_splits_on_whitespace() -> None:
    text = "alpha beta gamma delta epsilon zeta eta theta"

    pieces = split_prose(text, max_tokens=4)

    assert "".join(pieces) == text
    assert all(estimate_token_count(piece) <= 4 for piece in pieces)


def test_a_single_long_token_is_windowed_without_dropping_characters() -> None:
    """标识符、URL、base64 这类没有空白的串必须能切开，否则块会无限长。"""
    text = "x" * 100

    pieces = split_prose(text, max_tokens=5)

    assert "".join(pieces) == text
    assert all(len(piece) <= 20 for piece in pieces)  # 5 token 的 ASCII 上界是 20 字符


def test_an_ascii_identifier_stays_whole_when_there_is_a_break_point() -> None:
    """断点优先落在非字母数字处：把标识符劈成 `long_i` + `dentifier` 是蠢切法。"""
    text = "甲甲甲甲_long_identifier_here_乙乙乙乙"

    pieces = split_prose(text, max_tokens=8)

    assert "".join(pieces) == text
    assert all(estimate_token_count(piece) <= 8 for piece in pieces)
    assert any("long_identifier_here" in piece for piece in pieces)


def test_underscores_do_not_drag_the_following_name_out_of_budget() -> None:
    """前导 `_` 是分隔符，不算进标识符：并进去会让原子凭空贵一笔，把整段挤成两块。

    断言的是「标识符没被拆到两块里」，不是「某一块正好只装它」——邻居字符搭在同一块里是
    装箱的正常结果，硬要求独占一块反而会把切点逼到奇怪的地方。
    """
    text = "甲甲甲甲_long_identifier_here_乙乙乙乙"

    pieces = split_prose(text, max_tokens=9)

    assert any("long_identifier_here" in piece for piece in pieces)
    assert all(estimate_token_count(piece) <= 9 for piece in pieces)


def test_an_oversized_identifier_breaks_on_the_underscore_before_the_characters() -> None:
    """预算小到连一段都装不下时才按字符硬切，且一个字符都不能丢。"""
    text = "alpha_segment_gamma"

    pieces = split_prose(text, max_tokens=3)

    assert "".join(pieces) == text
    assert all(estimate_token_count(piece) <= 3 for piece in pieces)
    assert any(piece.endswith("_") for piece in pieces[:-1])


@pytest.mark.parametrize("budget", [1, 2, 3, 7])
def test_a_tiny_budget_still_covers_every_character(budget: int) -> None:
    """`_` 与字母数字窗的换算在最小预算下也必须精确，否则越预算的块会静默出现。"""
    text = "配置__项 https://example.com/very/long/path?a=1&b=2"

    pieces = split_prose(text, max_tokens=budget)

    assert "".join(pieces) == text
    assert all(estimate_token_count(piece) <= budget for piece in pieces)


def test_blank_prose_produces_no_pieces() -> None:
    assert split_prose("   \n  ", max_tokens=10) == ()
    assert split_prose("", max_tokens=10) == ()


def test_a_non_positive_budget_is_rejected() -> None:
    with pytest.raises(ValueError, match="max_tokens"):
        split_prose("正文", max_tokens=0)


def test_splitting_is_deterministic() -> None:
    text = _sentences(25)

    assert split_prose(text, max_tokens=37) == split_prose(text, max_tokens=37)


def _table(rows: tuple[tuple[str, str], ...], **kwargs: object) -> Table:
    return Table(rows=rows, **kwargs)  # type: ignore[arg-type]


def test_a_small_table_stays_one_group_and_matches_the_line_renderer() -> None:
    table = _table((("甲", "研发"), ("乙", "市场")), header=("姓名", "部门"), caption="名单")

    groups = group_table(table, max_tokens=512, max_rows=60)

    assert len(groups) == 1
    # 整组文本必须逐行等于 node_lines 的输出——表格的行序是跨层契约
    assert groups[0].render() == "\n".join(node_lines(table))


def test_every_group_after_a_split_starts_with_the_header() -> None:
    """表头是列名。分组后不带表头，那组行就成了没有表头的一串数字。"""
    table = _table(
        tuple((f"姓名{i}", f"部门{i}") for i in range(5)),
        header=("姓名", "部门"),
        caption="人员名单",
    )

    groups = group_table(table, max_tokens=512, max_rows=2)

    assert len(groups) == 3
    assert [group.header_line for group in groups] == ["姓名 部门"] * 3
    assert [group.caption for group in groups] == ["人员名单", None, None]
    assert [len(group.row_lines) for group in groups] == [2, 2, 1]


def test_the_row_budget_and_the_token_budget_both_bind() -> None:
    table = _table(tuple((f"甲{i}" * 8, "乙") for i in range(10)), header=("列一", "列二"))

    tight_rows = group_table(table, max_tokens=512, max_rows=3)
    tight_tokens = group_table(table, max_tokens=30, max_rows=60)

    assert [len(group.row_lines) for group in tight_rows] == [3, 3, 3, 1]
    assert all(estimate_token_count(group.render()) <= 30 for group in tight_tokens)
    assert all(len(group.row_lines) < 10 for group in tight_tokens)


def test_an_oversized_single_row_gets_its_own_group_untouched() -> None:
    """一行都装不下时也不能裁单元格：截断等于让那一格的一部分永久检索不到。"""
    long_cell = "很长的单元格内容" * 40
    table = _table((("甲", "乙"), (long_cell, "丙")), header=("列一", "列二"))

    groups = group_table(table, max_tokens=20, max_rows=60)

    assert any(group.row_lines == (f"{long_cell} 丙",) for group in groups)
    # 整段只出现在一组里，且一格都没被裁掉
    assert sum(long_cell in group.render() for group in groups) == 1


def test_blank_rows_survive_grouping() -> None:
    """全空行保留在所属组里：按行号回指原表时，删行会让索引全体错位。"""
    table = _table((("甲", "乙"), ("", ""), ("丙", "丁")))

    groups = group_table(table, max_tokens=512, max_rows=1)

    assert [group.row_lines for group in groups] == [("甲 乙",), (" ",), ("丙 丁",)]


def test_a_table_without_a_header_renders_no_header_line() -> None:
    groups = group_table(_table((("甲", "乙"),)), max_tokens=512, max_rows=60)

    assert groups[0].header_line is None
    assert groups[0].render() == "甲 乙"


def test_grouping_detects_a_drifted_line_renderer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """行渲染规则一改，这里的行数断言就要炸——静默少一行等于少一整行内容进不了检索。"""
    monkeypatch.setattr(split_module, "node_lines", lambda _node: ["只有一行"])

    with pytest.raises(ValueError, match="node_lines"):
        group_table(_table((("甲", "乙"), ("丙", "丁"))), max_tokens=512, max_rows=60)


def test_grouping_rejects_non_positive_budgets() -> None:
    table = _table((("甲", "乙"),))

    with pytest.raises(ValueError, match="max_rows"):
        group_table(table, max_tokens=512, max_rows=0)
    with pytest.raises(ValueError, match="max_tokens"):
        group_table(table, max_tokens=0, max_rows=60)


def test_a_group_needs_at_least_one_row() -> None:
    with pytest.raises(ValueError, match="row_lines"):
        TableGroup(header_line=None, row_lines=(), caption=None)


def test_list_items_keep_their_marker_and_source_numbering() -> None:
    """序号是项在源 ListBlock 里的 1 基下标：跨块续编号是还原信息，块内重排才是错。"""
    unordered = ListBlock(items=("第一条", "第二条"))
    ordered = ListBlock(items=("先提交", "后报销"), ordered=True)
    nested = ListBlock(items=("子项",), depth=3)

    assert render_list_items(unordered) == ("- 第一条", "- 第二条")
    assert render_list_items(ordered) == ("1. 先提交", "2. 后报销")
    assert render_list_items(nested) == ("    - 子项",)


def test_a_second_ordered_block_starts_over_at_one() -> None:
    """两个 ListBlock 就是两组编号，跨块接续需要 IR 记起始值，而它没记。"""
    block = ListBlock(items=("甲", "乙"), ordered=True)

    assert render_list_items(block)[-1] == "2. 乙"


def test_the_item_prefix_is_exposed_for_oversized_items() -> None:
    """引擎切开一个超长项时，记号只留在第一行——续行带记号就等于凭空多出一项内容。"""
    assert list_item_prefix(ListBlock(items=("甲",)), 1) == "- "
    assert list_item_prefix(ListBlock(items=("甲",), ordered=True), 7) == "7. "
    assert list_item_prefix(ListBlock(items=("甲",), depth=3), 1) == "    - "
    # 渲染 = 前缀 + 项文本，两处共用一个口径，否则引擎与这里的记号会分叉
    block = ListBlock(items=("甲", "乙"), ordered=True, depth=2)
    assert render_list_items(block) == tuple(
        f"{list_item_prefix(block, index)}{item}" for index, item in enumerate(block.items, start=1)
    )


def test_the_item_prefix_rejects_a_non_positive_position() -> None:
    with pytest.raises(ValueError, match="position"):
        list_item_prefix(ListBlock(items=("甲",)), 0)


def test_only_text_list_and_caption_chunks_carry_the_heading() -> None:
    assert (
        frozenset({ChunkKind.TEXT, ChunkKind.LIST, ChunkKind.IMAGE_CAPTION})
        == KINDS_WITH_HEADING_PREFIX
    )


@pytest.mark.parametrize(
    ("kind", "body", "expected"),
    [
        (ChunkKind.TEXT, "国内出差需提前申请。", "差旅报销\n\n国内出差需提前申请。"),
        (ChunkKind.LIST, "- 提前三天", "差旅报销\n\n- 提前三天"),
        (ChunkKind.IMAGE_CAPTION, "图 1 流程", "差旅报销\n\n图 1 流程"),
        (ChunkKind.TABLE, "姓名 部门\n甲 研发", "姓名 部门\n甲 研发"),
        (ChunkKind.CODE, "print('已发')", "print('已发')"),
    ],
)
def test_the_prefix_dispatch_is_per_kind(kind: ChunkKind, body: str, expected: str) -> None:
    assert compose_chunk_text(kind=kind, heading="差旅报销", body=body, embed_heading=True) == (
        expected
    )


@pytest.mark.parametrize("kind", list(ChunkKind))
def test_turning_the_prefix_off_leaves_the_body_alone(kind: ChunkKind) -> None:
    assert compose_chunk_text(kind=kind, heading="标题", body="正文", embed_heading=False) == "正文"


@pytest.mark.parametrize("kind", list(ChunkKind))
def test_a_missing_heading_leaves_the_body_alone(kind: ChunkKind) -> None:
    """标题之前的正文块（文档第一段）没有叶子标题，前缀必须整段缺席而不是留个空行。"""
    assert compose_chunk_text(kind=kind, heading=None, body="正文", embed_heading=True) == "正文"


def test_the_section_path_joins_the_stack_root_first() -> None:
    assert project_section(("差旅", "报销", "标准"), separator=" > ") == "差旅 > 报销 > 标准"


def test_an_empty_stack_has_no_path() -> None:
    assert project_section((), separator=" > ") is None


def test_the_separator_only_affects_the_path_column() -> None:
    assert project_section(("甲", "乙"), separator=" / ") == "甲 / 乙"


def test_an_over_long_path_drops_the_leading_sections_first() -> None:
    """保尾巴：越深的标题越能说明这一块在讲什么，祖先只是导航。"""
    head = "很长的章节标题" * 200  # 1400 字符，单它一项就超了列宽
    middle = "中间章节" * 10

    path = project_section((head, middle, "叶子"), separator=" > ")

    assert path is not None
    assert len(path) <= SECTION_PATH_MAX_CHARS
    assert path.endswith("叶子")
    assert path.startswith(middle)


def test_a_path_that_cannot_be_saved_by_dropping_sections_is_cut() -> None:
    single = "超" * (SECTION_PATH_MAX_CHARS + 500)

    path = project_section((single,), separator=" > ")

    assert path is not None
    assert len(path) == SECTION_PATH_MAX_CHARS


def test_clipping_is_by_character_and_idempotent() -> None:
    """列宽按字符算（MySQL VARCHAR(n) 是 n 个字符），按字节会把中文标题误杀。"""
    assert clip_to_width("短标题", HEADING_MAX_CHARS) == "短标题"
    assert clip_to_width("长" * (HEADING_MAX_CHARS + 1), HEADING_MAX_CHARS) == "长" * 512
    assert clip_to_width("长" * 600, HEADING_MAX_CHARS) == "长" * 512


def test_clipping_rejects_a_non_positive_width() -> None:
    with pytest.raises(ValueError, match="limit"):
        clip_to_width("正文", 0)


def test_clipping_rejects_a_non_string() -> None:
    with pytest.raises(ValueError, match="text"):
        clip_to_width(None, 10)  # type: ignore[arg-type]
