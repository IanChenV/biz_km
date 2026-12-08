"""canonical JSON 与两条摘要的分工。

这里最重要的一组断言是 `test_two_digests_diverge_on_purpose`：
它把「换解析器要重解析、但不要重算 embedding」这条策略钉在测试里。少了这条，
两个摘要迟早会被合并成一个，而合并的后果是全库重算向量——一笔看得见但没人负责的钱。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from kb.services import parsing as parsing_pkg
from kb.services.parsing.errors import IrUnreadableError
from kb.services.parsing.ir import (
    Code,
    Heading,
    ImagePlaceholder,
    IRNode,
    ListBlock,
    NoTextReason,
    Paragraph,
    ParsedDocument,
    ParseWarning,
    ParseWarningCode,
    SourceFormat,
    Table,
)
from kb.services.parsing.serialize import (
    IR_SCHEMA_VERSION,
    IrDigest,
    content_sha256,
    digest_document,
    from_json_bytes,
    has_retrievable_text,
    node_lines,
    node_to_payload,
    normalized_text,
    to_json_bytes,
)


def _doc(
    *nodes: IRNode,
    parser: str = "markdown",
    parser_version: str = "1",
    warnings: tuple[ParseWarning, ...] = (),
) -> ParsedDocument:
    return ParsedDocument(
        source_format=SourceFormat.MARKDOWN,
        parser=parser,
        parser_version=parser_version,
        nodes=nodes,
        warnings=warnings,
    )


def _sample() -> ParsedDocument:
    return _doc(Heading(text="差旅", level=1), Paragraph(text="需提前申请"))


def _repage(doc: ParsedDocument) -> ParsedDocument:
    """只改页码：IR 的字节变了，正文一个字没动。"""
    head, *rest = doc.nodes
    return replace(doc, nodes=(replace(head, page=9), *rest))


def test_json_is_deterministic_and_utf8_readable() -> None:
    doc = _doc(Heading(text="差旅报销制度", level=1), Paragraph(text="国内出差需提前申请"))

    payload = to_json_bytes(doc)

    assert payload == to_json_bytes(doc)
    # 中文不转义：既让体积接近真实文本，也让不同 locale 下的字节一致
    assert "差旅报销制度".encode() in payload
    assert b"\\u" not in payload
    assert b", " not in payload  # separators 去掉多余空格
    assert json.loads(payload.decode("utf-8"))["schema_version"] == IR_SCHEMA_VERSION


def test_round_trip_preserves_every_field() -> None:
    doc = _doc(
        Heading(text="一级", level=1, page=2),
        Paragraph(text="正文 段落", page=2),
        ListBlock(items=("第一条", "第二条"), ordered=True, depth=2),
        Table(
            header=("姓名", "部门"),
            rows=(("甲", "研发"), ("乙", "")),
            caption="人员名单",
            page_start=3,
            page_end=4,
            merged_ranges=("A1:B1",),
        ),
        Code(text="print('已发')", language="python"),
        ImagePlaceholder(
            page=5,
            reason=NoTextReason.NO_TEXT_LAYER,
            alt="示意图",
            caption="图 1 报销流程",
        ),
        warnings=(
            ParseWarning(code=ParseWarningCode.SCANNED_PAGE, detail="第 5 页无文本", page=5),
        ),
    )

    restored = from_json_bytes(to_json_bytes(doc))

    assert restored == doc
    assert to_json_bytes(restored) == to_json_bytes(doc)


def test_round_trip_keeps_enums_as_members() -> None:
    restored = from_json_bytes(to_json_bytes(_doc(Paragraph(text="正文"))))

    assert restored.source_format is SourceFormat.MARKDOWN
    assert restored.nodes[0].node_kind.value == "paragraph"


@pytest.mark.parametrize(
    ("mutate", "ir_changes", "content_changes"),
    [
        # 换解析器标识：IR 变了（要重解析），正文没变（向量可复用）
        (lambda doc: replace(doc, parser="pdfplumber"), True, False),
        (lambda doc: replace(doc, parser_version="2"), True, False),
        # 只改页码：IR 变，正文不变——修引用页码是重排，不是重算 embedding
        (_repage, True, False),
        # 加告警：IR 变，正文不变
        (
            lambda doc: replace(doc, warnings=(ParseWarning(code=ParseWarningCode.SCANNED_PAGE),)),
            True,
            False,
        ),
        # 改正文：两条都变
        (lambda doc: replace(doc, nodes=(Paragraph(text="改过的正文"),)), True, True),
    ],
)
def test_two_digests_diverge_on_purpose(
    mutate: Callable[[ParsedDocument], ParsedDocument],
    ir_changes: bool,
    content_changes: bool,
) -> None:
    doc = _sample()
    before = digest_document(doc)
    after = digest_document(mutate(doc))

    assert (before.sha256 != after.sha256) is ir_changes
    assert (before.content_sha256 != after.content_sha256) is content_changes


def test_from_json_rejects_unknown_schema_version() -> None:
    payload = json.loads(to_json_bytes(_doc(Paragraph(text="正文"))).decode("utf-8"))
    payload["schema_version"] = IR_SCHEMA_VERSION + 1

    with pytest.raises(IrUnreadableError, match="schema 版本"):
        from_json_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


@pytest.mark.parametrize(
    "tamper",
    [
        b"",
        b"\xff\xfe not utf8",
        b"{not json}",
        b"[]",
        b'{"schema_version": 1}',
    ],
)
def test_from_json_rejects_malformed_input(tamper: bytes) -> None:
    """坏 IR 必须在回读时就炸，不能带着半个结构去重排索引。"""
    with pytest.raises(IrUnreadableError):
        from_json_bytes(tamper)


def test_from_json_rejects_unknown_node_type() -> None:
    payload = json.loads(to_json_bytes(_doc(Paragraph(text="正文"))).decode("utf-8"))
    payload["nodes"][0]["type"] = "screenshot"

    with pytest.raises(IrUnreadableError, match="未知的 IR 节点类型"):
        from_json_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def test_from_json_rejects_missing_node_fields() -> None:
    payload = json.loads(to_json_bytes(_doc(Heading(text="标题", level=2))).decode("utf-8"))
    del payload["nodes"][0]["level"]

    with pytest.raises(IrUnreadableError, match="缺少字段"):
        from_json_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _tampered(document: ParsedDocument, mutate: Callable[[dict[str, Any]], None]) -> bytes:
    """把合法 IR 的 JSON 改坏一处，用来枚举回读侧的每一条拒绝分支。"""
    payload = json.loads(to_json_bytes(document).decode("utf-8"))
    mutate(payload)
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


@pytest.mark.parametrize(
    ("node", "mutate", "message"),
    [
        (
            Paragraph(text="正文"),
            lambda p: p.update(source_format="epub"),
            "来源格式",
        ),
        (
            Paragraph(text="正文"),
            lambda p: p.update(nodes="not-a-list"),
            "nodes 必须是数组",
        ),
        (
            Paragraph(text="正文"),
            lambda p: p["nodes"].__setitem__(0, "正文"),
            "IR 节点不是对象",
        ),
        (
            Paragraph(text="正文", page=2),
            lambda p: p["nodes"][0].__setitem__("page", "2"),
            "页码",
        ),
        (
            ImagePlaceholder(page=1, reason=NoTextReason.NO_TEXT_LAYER),
            lambda p: p["nodes"][0].__setitem__("reason", "too_dark"),
            "图片占位原因不认识",
        ),
        (
            Table(rows=(("甲", "乙"),)),
            lambda p: p["nodes"][0].__setitem__("rows", "甲乙"),
            "rows 必须是数组",
        ),
        (
            Table(rows=(("甲", "乙"),)),
            lambda p: p["nodes"][0]["rows"].__setitem__(0, ("甲", 2)),
            "必须是字符串数组",
        ),
        (
            Paragraph(text="正文"),
            lambda p: p.update(warnings=["坏了"]),
            "IR 告警不是对象",
        ),
        (
            Paragraph(text="正文"),
            lambda p: p.update(warnings=[{"code": "unknown_code"}]),
            "未知的告警码",
        ),
    ],
)
def test_from_json_names_what_is_corrupt(
    node: IRNode, mutate: Callable[[dict[str, Any]], None], message: str
) -> None:
    """报错要说清坏在哪：只回「IR 无效」的话，重灌时无法判断是该重解析还是该修数据。"""
    with pytest.raises(IrUnreadableError, match=message):
        from_json_bytes(_tampered(_doc(node), mutate))


def test_normalized_text_includes_table_caption_and_each_list_item() -> None:
    table = _doc(Table(rows=(("甲", "乙"),), caption="差旅标准表"))
    listing = _doc(ListBlock(items=("第一条", "第二条")))

    assert normalized_text(table) == "甲 乙\n差旅标准表"
    assert normalized_text(listing) == "第一条\n第二条"


def test_from_json_rejects_illegal_page_number() -> None:
    """页码是 0 或字符串说明落库前就写坏了，按损坏处理而不是尽力修复。"""
    payload = json.loads(to_json_bytes(_doc(Paragraph(text="正文", page=2))).decode("utf-8"))
    payload["nodes"][0]["page"] = 0

    with pytest.raises(IrUnreadableError, match="页码"):
        from_json_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def test_node_to_payload_rejects_unknown_node() -> None:
    with pytest.raises(TypeError, match="未知的 IR 节点类型"):
        node_to_payload(object())  # type: ignore[arg-type]


def test_normalized_text_collapses_whitespace() -> None:
    doc = _doc(Paragraph(text="差旅  报销\n\n需发票"))

    assert normalized_text(doc) == "差旅 报销 需发票"
    # 空白不同、正文等价 → 同一 content_sha256
    assert content_sha256(doc) == content_sha256(_doc(Paragraph(text="差旅 报销 需发票")))


def test_normalized_text_keeps_document_order_significant() -> None:
    first = _doc(Paragraph(text="甲方责任"), Paragraph(text="乙方责任"))
    second = _doc(Paragraph(text="乙方责任"), Paragraph(text="甲方责任"))

    assert normalized_text(first) != normalized_text(second)
    assert content_sha256(first) != content_sha256(second)


def test_table_cells_become_lines_without_empty_lines() -> None:
    doc = _doc(Table(header=("姓名", "部门"), rows=(("甲", ""),)))

    assert normalized_text(doc) == "姓名 部门\n甲"
    # 空单元格不留空行：`\n\n` 会让按行拼接的摘要与另一种切法混淆
    assert "\n\n" not in normalized_text(doc)


def test_image_caption_counts_as_text_but_alt_does_not() -> None:
    with_caption = _doc(
        ImagePlaceholder(
            page=1, reason=NoTextReason.NO_TEXT_LAYER, alt="流程图", caption="报销流程见下图"
        )
    )
    alt_only = _doc(ImagePlaceholder(page=1, reason=NoTextReason.NO_TEXT_LAYER, alt="流程图"))

    assert "报销流程见下图" in normalized_text(with_caption)
    assert "流程图" not in normalized_text(with_caption)
    # 只有 alt 的占位节点没有可检索文本：alt 是装饰性的，换一张同 alt 的图不算内容变更
    assert normalized_text(alt_only) == ""


#: 空正文的摘要：一件 `content_sha256` 等于它的 version，说明它什么都没进检索
_EMPTY_BODY_SHA = hashlib.sha256(b"").hexdigest()


def test_a_table_of_blank_cells_is_not_retrievable_text() -> None:
    """「有节点」不等于「有正文」，判据必须是正文本身。

    两个错法各有自身的放过方式：按节点数判会放过全空白表格（节点数 1），
    按 `char_count` 判会放过 `(" ", "\\t")`（字符数是 2，可检索性是 0）。
    """
    assert not has_retrievable_text(
        (
            Table(
                rows=(("", ""),),
            ),
        )
    )
    assert (
        content_sha256(
            _doc(
                Table(
                    rows=(("", ""),),
                )
            )
        )
        == _EMPTY_BODY_SHA
    )
    assert has_retrievable_text(
        (
            Table(
                rows=(("甲", " "),),
            ),
        )
    )


def test_no_nodes_at_all_is_not_retrievable_text() -> None:
    assert not has_retrievable_text(())


def test_a_placeholder_only_document_still_counts_as_content() -> None:
    """扫描件只有占位节点，不能判成空——「有 7 页没 OCR」是事实，不是解析失败。

    漏了这半条，整本扫描图集会被拒收成「文件无法解析」，用户看不到缺了哪几页。
    """
    placeholder = ImagePlaceholder(page=1, reason=NoTextReason.NO_TEXT_LAYER, alt="流程图")

    assert normalized_text(_doc(placeholder)) == ""  # alt 不进正文（见上一条用例）
    assert has_retrievable_text((placeholder,))


def test_the_predicate_agrees_with_the_content_digest() -> None:
    """判空与 `content_sha256` 必须同源，否则「有正文」与「正文摘要非空」各漂各的。

    覆盖的是除占位节点外的每种节点类型：占位节点的 alt 是刻意不计正文的，
    所以它是唯一允许「摘要为空但仍算有内容」的形态。
    """
    shapes: tuple[tuple[IRNode, ...], ...] = (
        (Paragraph(text="正文"),),
        (Heading(text="第一章"),),
        (ListBlock(items=("一项",)),),
        (Code(text="int x = 1;"),),
        (Table(header=("甲", "乙"), rows=(("", ""),)),),
        (
            Table(
                rows=(("",), (" ",)),
            ),
        ),
    )
    for nodes in shapes:
        assert has_retrievable_text(nodes) is bool(normalized_text(_doc(*nodes)))


def test_digest_matches_manual_hash_of_payload() -> None:
    doc = _doc(Paragraph(text="正文"))
    payload = to_json_bytes(doc)
    digest = digest_document(doc)

    assert digest.payload == payload
    assert digest.sha256 == hashlib.sha256(payload).hexdigest()
    assert digest.size_bytes == len(payload)
    assert digest.content_sha256 == content_sha256(doc)


def test_digest_rejects_inconsistent_size() -> None:
    with pytest.raises(ValueError, match="ir_size_bytes"):
        IrDigest(payload=b"{}", sha256="0" * 64, size_bytes=9, content_sha256="1" * 64)


def test_digest_rejects_non_sha256_length() -> None:
    payload = to_json_bytes(_doc(Paragraph(text="正文")))

    with pytest.raises(ValueError, match="sha256"):
        IrDigest(payload=payload, sha256="abc", size_bytes=len(payload), content_sha256="1" * 64)


#: 金标准摘要，取自 `_node_lines` 改名导出之前的实现
_GOLDEN_IR_SHA = "e1e4f4321e435e2bae481179b2864d4a19da928c39044fd0618a72f7947d0f3b"
_GOLDEN_CONTENT_SHA = "c2c2e5884a678b6b6b97062f0adffda546b7a7ae2c64683b5084cc07882eb77a"


def _all_shapes() -> ParsedDocument:
    """每种节点类型出现一次，并带上会被行渲染规则碰到的空白。"""
    return _doc(
        Heading(text="差旅报销制度", level=1, page=1),
        Paragraph(text="国内出差 需提前申请。", page=1),
        ListBlock(items=("提前三天提交", "附行程单"), ordered=True, depth=1),
        Table(header=("姓名", "部门"), rows=(("甲", " 研发 "),), caption="人员名单"),
        Code(text="print('已发')", language="python"),
        ImagePlaceholder(
            page=2, reason=NoTextReason.NO_TEXT_LAYER, alt="流程图", caption="图 1 流程"
        ),
    )


def _collapse(line: str) -> str:
    """测试侧自己实现「折叠空白」，因为它本身就是被钉的对象。"""
    return re.sub(r"\s+", " ", line).strip()


def test_node_lines_is_the_shared_line_renderer_for_every_shape() -> None:
    """「节点 → 正文行」是公开函数：分块层必须复用同一套渲染，不能再写一份。

    表格逐格 strip 后单空格连接、占位节点只取 caption 不取 alt、标题计入正文——这三条规则
    一旦有两份实现就会分叉，而分叉的后果是 `text_sha256` 圈定的正文与 `content_sha256`
    圈定的正文不再是同一批字，「正文没变就复用向量」的判断随之失效。
    """
    assert node_lines(Table(header=("姓名", "部门"), rows=(("甲", " 研发 "),), caption="名单")) == [
        "姓名 部门",
        "甲 研发",
        "名单",
    ]
    assert node_lines(Heading(text="标题", level=1)) == ["标题"]
    assert node_lines(Paragraph(text="正文")) == ["正文"]
    assert node_lines(ListBlock(items=("一项", "两项"))) == ["一项", "两项"]
    assert node_lines(Code(text="int x;")) == ["int x;"]
    # 只有 alt 的占位节点不贡献行：alt 是装饰性的（见上一条关于 alt 的用例）
    assert (
        node_lines(ImagePlaceholder(page=1, reason=NoTextReason.NO_TEXT_LAYER, alt="流程图")) == []
    )


def test_the_package_surface_reexports_the_line_renderer() -> None:
    """分块层从包面取 `node_lines`，不该伸进 `serialize` 的深路径。

    这条钉的是导出表而不是行为：包面漏掉它，分块层要么写第二份行渲染，要么依赖内部路径——
    两种都会让「改 serialize 不必改 chunking」这个假设失效。
    """
    assert parsing_pkg.node_lines is node_lines
    assert "node_lines" in parsing_pkg.__all__


def test_normalized_text_is_exactly_the_joined_node_lines() -> None:
    """正文 == 各节点行逐条折叠空白后按文档序拼接、丢掉空行——两个函数不许各漂各的。"""
    doc = _all_shapes()
    rendered = "\n".join(
        _collapse(line) for node in doc.nodes for line in node_lines(node) if _collapse(line)
    )

    assert normalized_text(doc) == rendered


def test_exposing_the_line_renderer_does_not_move_the_digests() -> None:
    """改名导出 `_node_lines` 不许动任何一字节摘要。

    金标准值变了说明顺手改了渲染规则，那是策略变更（要走适配器的 `_RULES_REVISION`，
    后果是全库重解析），不是这次改名该有的产物。
    """
    doc = _all_shapes()
    digest = digest_document(doc)

    assert digest.sha256 == _GOLDEN_IR_SHA
    assert digest.content_sha256 == _GOLDEN_CONTENT_SHA
    assert content_sha256(doc) == _GOLDEN_CONTENT_SHA
