"""IR 的 canonical JSON 与两条摘要。

落库的是这里产出的 JSON 字节（`DocumentVersion.ir_bucket/ir_object_key` 记坐标，
`ir_sha256/ir_size_bytes` 记指纹，见 `db/models/content.py:220-223`）。同一份 IR 必须永远
得到同一串字节，否则「这个版本的索引还是不是当前 IR」就无从判断——因此这里不用
`dataclasses.asdict`（它会把字段序交给声明序），而是逐字段显式构造 + `sort_keys=True`。

**两条摘要口径不同是刻意的**，这是本文件最容易被写错、也最不该被合并成一处的地方：

- `ir_sha256`：对 canonical JSON 取摘要，JSON 里**包含** `schema_version` 与
  `parser/parser_version`。所以解析器升级必然改变它，正好对应 `content.py:217`
  注释要的「IR 结构变更后能筛出需重解析的版本」。
- `content_sha256`：只对**规范化正文**取摘要，不含解析器标识与结构元数据。它对应
  `content.py:225` 的「内容没变就跳过重新 embedding」——若把解析器标识混进来，
  换一次解析器就会让全库重算向量，那是一笔看得见的钱。

代价要写清楚：`content_sha256` 对结构与空白不敏感，`("甲 乙",)` 与 `("甲", "乙")` 会同摘要。
这是可接受的，因为它门控的是**向量能否复用**，而两种切法的嵌入文本本就等价；
行身份的判定走 `Chunk.text_sha256`，不依赖这里。

「什么叫有正文」也只在这里定义一次（`has_retrievable_text`）：适配器判空必须与
`content_sha256` 同源，否则会出现「解析成功、正文为空」的 version——它的摘要等于空串摘要，
而检索里一条 chunk 都没有。

`node_lines` 是同一套口径的**行级**入口，导出给 `services/chunking` 用：分块文本按它拼接，
因此「块拼回正文」恒等于 `normalized_text`。这条跨层等式由 chunking 侧的拼接测试钉住。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .errors import IrUnreadableError
from .ir import (
    Code,
    Heading,
    ImagePlaceholder,
    IRNode,
    ListBlock,
    NodeKind,
    NoTextReason,
    Paragraph,
    ParsedDocument,
    ParseWarning,
    ParseWarningCode,
    SourceFormat,
    Table,
)

__all__ = [
    "IR_SCHEMA_VERSION",
    "IrDigest",
    "content_sha256",
    "digest_document",
    "document_to_payload",
    "from_json_bytes",
    "has_retrievable_text",
    "node_lines",
    "node_to_payload",
    "normalized_text",
    "to_json_bytes",
]

#: IR 结构版本。改节点字段语义时必须 +1，并在迁移里说明历史 IR 怎么重灌
IR_SCHEMA_VERSION = 1

#: 表格一行的单元格分隔：进入规范化正文前先占位，规范化时统一折叠为单空格
_CELL_JOINER = " "
#: 规范化正文的行分隔，避免不同行被拼成一个词
_LINE_JOINER = "\n"
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class IrDigest:
    """一次序列化 + 两条摘要。`payload` 就是要上传进对象存储的字节。"""

    payload: bytes
    sha256: str
    size_bytes: int
    content_sha256: str

    def __post_init__(self) -> None:
        # 落库列是 String(64)（SHA256_HEX_MAX_LENGTH），hexdigest 恒为 64；
        # 长度一变说明换摘要算法了，那必须同时改模型列宽
        if len(self.sha256) != 64 or len(self.content_sha256) != 64:
            raise ValueError("摘要必须是 sha256 十六进制串")
        if self.size_bytes != len(self.payload):
            raise ValueError("ir_size_bytes 必须等于 payload 字节数")


def _node_to_fields(node: IRNode) -> dict[str, Any]:
    """节点字段表。字段一律写出（可为 None），使 JSON 的键集合稳定。"""
    if isinstance(node, Heading):
        return {
            "type": NodeKind.HEADING.value,
            "text": node.text,
            "level": node.level,
            "page": node.page,
        }
    if isinstance(node, Paragraph):
        return {"type": NodeKind.PARAGRAPH.value, "text": node.text, "page": node.page}
    if isinstance(node, ListBlock):
        return {
            "type": NodeKind.LIST.value,
            "items": list(node.items),
            "ordered": node.ordered,
            "depth": node.depth,
            "page": node.page,
        }
    if isinstance(node, Table):
        return {
            "type": NodeKind.TABLE.value,
            "header": list(node.header) if node.header else None,
            "rows": [list(row) for row in node.rows],
            "caption": node.caption,
            "page_start": node.page_start,
            "page_end": node.page_end,
            "merged_ranges": list(node.merged_ranges),
        }
    if isinstance(node, Code):
        return {
            "type": NodeKind.CODE.value,
            "text": node.text,
            "language": node.language,
            "page": node.page,
        }
    if isinstance(node, ImagePlaceholder):
        return {
            "type": NodeKind.IMAGE.value,
            "page": node.page,
            "reason": node.reason.value,
            "alt": node.alt,
            "caption": node.caption,
        }
    # 联合类型漏分支在 mypy 下已经报错，这里是运行时兜底：静默产出半个 IR 比炸掉危险得多
    raise TypeError(f"未知的 IR 节点类型：{type(node).__name__}")


def node_to_payload(node: IRNode) -> dict[str, Any]:
    """公开入口：单个节点的字段表（调试与断言用，序列化本身走 `to_json_bytes`）。"""
    return _node_to_fields(node)


def document_to_payload(document: ParsedDocument) -> dict[str, Any]:
    return {
        "schema_version": IR_SCHEMA_VERSION,
        "source_format": document.source_format.value,
        "parser": document.parser,
        "parser_version": document.parser_version,
        "title": document.title,
        "page_count": document.page_count,
        "nodes": [_node_to_fields(node) for node in document.nodes],
        "warnings": [
            {"code": warning.code.value, "detail": warning.detail, "page": warning.page}
            for warning in document.warnings
        ],
    }


def to_json_bytes(document: ParsedDocument) -> bytes:
    """canonical JSON：键有序、无缩进、中文不转义。

    `ensure_ascii=False` 让同一篇中文文档在 utf-8 与 latin-1 环境下字节一致（转义序会随
    平台 locale 改变宽度），也让 `ir_size_bytes` 接近真实文本体积。
    """
    rendered = json.dumps(
        document_to_payload(document),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return rendered.encode("utf-8")


def _require(mapping: Any, key: str, what: str) -> Any:
    if not isinstance(mapping, dict):
        raise IrUnreadableError(f"{what}不是对象", detail={"type": type(mapping).__name__})
    if key not in mapping:
        raise IrUnreadableError(f"{what}缺少字段 {key}")
    return mapping[key]


def _as_str_tuple(value: Any, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise IrUnreadableError(f"{what}必须是字符串数组")
    return tuple(value)


def _page_of(payload: dict[str, Any], key: str = "page") -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise IrUnreadableError(f"IR 页码字段 {key} 必须是整数或 null（收到 {value!r}）")
    return value


def _table_from(payload: dict[str, Any]) -> Table:
    raw_rows = _require(payload, "rows", "表格节点")
    if not isinstance(raw_rows, list):
        raise IrUnreadableError("表格 rows 必须是数组")
    rows: list[tuple[str, ...]] = []
    for index, raw_row in enumerate(raw_rows):
        rows.append(_as_str_tuple(raw_row, f"表格第 {index} 行"))
    header_value = payload.get("header")
    header = None if header_value is None else _as_str_tuple(header_value, "表头")
    return Table(
        rows=tuple(rows),
        header=header,
        caption=payload.get("caption"),
        page_start=_page_of(payload, "page_start"),
        page_end=_page_of(payload, "page_end"),
        merged_ranges=_as_str_tuple(payload.get("merged_ranges", []), "合并区域"),
    )


def _node_from(payload: Any) -> IRNode:
    if not isinstance(payload, dict):
        raise IrUnreadableError("IR 节点不是对象", detail={"type": type(payload).__name__})
    kind = _require(payload, "type", "IR 节点")
    page = _page_of(payload)
    if kind == NodeKind.HEADING.value:
        return Heading(
            text=str(_require(payload, "text", "标题节点")),
            level=int(_require(payload, "level", "标题节点")),
            page=page,
        )
    if kind == NodeKind.PARAGRAPH.value:
        return Paragraph(text=str(_require(payload, "text", "段落节点")), page=page)
    if kind == NodeKind.LIST.value:
        return ListBlock(
            items=_as_str_tuple(_require(payload, "items", "列表节点"), "列表项"),
            ordered=bool(_require(payload, "ordered", "列表节点")),
            depth=int(_require(payload, "depth", "列表节点")),
            page=page,
        )
    if kind == NodeKind.TABLE.value:
        return _table_from(payload)
    if kind == NodeKind.CODE.value:
        return Code(
            text=str(_require(payload, "text", "代码节点")),
            language=payload.get("language"),
            page=page,
        )
    if kind == NodeKind.IMAGE.value:
        reason = _require(payload, "reason", "图片占位节点")
        try:
            reason_enum = NoTextReason(reason)
        except ValueError as exc:
            raise IrUnreadableError(f"图片占位原因不认识：{reason!r}") from exc
        return ImagePlaceholder(
            page=page,
            reason=reason_enum,
            alt=payload.get("alt"),
            caption=payload.get("caption"),
        )
    raise IrUnreadableError(f"未知的 IR 节点类型：{kind!r}")


def _warning_from(payload: Any) -> ParseWarning:
    if not isinstance(payload, dict):
        raise IrUnreadableError("IR 告警不是对象")
    code = _require(payload, "code", "IR 告警")
    try:
        parsed_code = ParseWarningCode(code)
    except ValueError as exc:
        raise IrUnreadableError(f"未知的告警码：{code!r}") from exc
    return ParseWarning(
        code=parsed_code,
        detail=str(payload.get("detail", "")),
        page=_page_of(payload),
    )


def from_json_bytes(raw: bytes) -> ParsedDocument:
    """回读落库 IR，供 P3 重灌与「只重切块不重解析」的路径使用。

    校验从严：`schema_version` 不认识就拒绝，而不是尽力解析——用一半懂的结构重排索引，
    坏掉的向量比缺失的向量更难发现。
    """
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IrUnreadableError("IR 不是合法的 UTF-8 JSON") from exc

    if not isinstance(payload, dict):
        raise IrUnreadableError("IR 根节点必须是对象")
    version = _require(payload, "schema_version", "IR")
    if version != IR_SCHEMA_VERSION:
        raise IrUnreadableError(
            f"IR schema 版本 {version!r} 与当前 {IR_SCHEMA_VERSION} 不匹配，需要重新解析"
        )

    try:
        source_format = SourceFormat(_require(payload, "source_format", "IR"))
    except ValueError as exc:
        raise IrUnreadableError("IR 的来源格式不在已知集合内") from exc

    raw_nodes = _require(payload, "nodes", "IR")
    if not isinstance(raw_nodes, list):
        raise IrUnreadableError("IR nodes 必须是数组")
    raw_warnings = payload.get("warnings", [])

    try:
        page_count = _page_of(payload, "page_count")
        return ParsedDocument(
            source_format=source_format,
            parser=str(_require(payload, "parser", "IR")),
            parser_version=str(_require(payload, "parser_version", "IR")),
            nodes=tuple(_node_from(node) for node in raw_nodes),
            title=payload.get("title"),
            page_count=page_count,
            warnings=tuple(_warning_from(item) for item in raw_warnings),
        )
    except ValueError as exc:
        # IR 构造期的校验失败说明落库内容已经不可信，按数据损坏处理而不是内部错误
        raise IrUnreadableError(f"IR 形状非法：{exc}") from exc


def _normalized_line(text: str) -> str:
    """折叠空白。中文没有词边界，按字符折叠即可，不做任何大小写变换。"""
    return _WHITESPACE.sub(" ", text).strip()


def node_lines(node: IRNode) -> list[str]:
    """节点贡献的正文行。顺序即文档序，标题计入正文（它是内容，不是元数据）。

    公开给 `services/chunking` 复用，**不是**顺手为之：分块后的文本要能拼回
    `normalized_text`，两份「节点 → 行」的实现迟早分叉，而分叉会让 `text_sha256` 圈定的正文与
    `content_sha256` 圈定的正文不再是同一批字（行身份与向量复用由此脱钩）。

    表格的**行序也是契约**：表头（若有）在第一行，然后每个数据行一行，caption（若有）在最后。
    分块侧靠这个顺序切出数据行并断言行数等于 `len(table.rows)`，规则改了会在构造期就报错，
    而不是让某些行静默地进不了检索。返回的是新列表，调用方就地改它不影响 IR。
    """
    if isinstance(node, Table):
        lines: list[str] = []
        if node.header:
            lines.append(_CELL_JOINER.join(cell.strip() for cell in node.header))
        lines.extend(_CELL_JOINER.join(cell.strip() for cell in row) for row in node.rows)
        if node.caption:
            lines.append(node.caption)
        return lines
    if isinstance(node, ListBlock):
        return list(node.items)
    if isinstance(node, ImagePlaceholder):
        # alt 是装饰性文本，进摘要会让「换一张同 alt 的图」看起来像内容变更
        return [node.caption] if node.caption else []
    if isinstance(node, (Heading, Paragraph, Code)):
        return [node.text]
    raise TypeError(f"未知的 IR 节点类型：{type(node).__name__}")


def normalized_text(document: ParsedDocument) -> str:
    """规范化正文：按文档序拼接可检索文本，逐行折叠空白，丢弃空行。

    不含解析器标识、页码与结构信息——这是 `content_sha256` 的输入，也是它与 `ir_sha256`
    唯一的差别来源。
    """
    lines: list[str] = []
    for node in document.nodes:
        lines.extend(_normalized_line(line) for line in node_lines(node))
    return _LINE_JOINER.join(line for line in lines if line)


def content_sha256(document: ParsedDocument) -> str:
    """正文摘要：换解析器不变，正文改了才变。"""
    return hashlib.sha256(normalized_text(document).encode("utf-8")).hexdigest()


def _node_has_text(node: IRNode) -> bool:
    return any(_normalized_line(line) for line in node_lines(node))


def has_retrievable_text(nodes: Sequence[IRNode]) -> bool:
    """适配器判「空文档」的唯一口径。空节点序列自然是 False，不必另外判。

    与 `content_sha256` 同源（同一套 `node_lines` + `_normalized_line`），所以「判为有内容」
    与「正文摘要不是空串摘要」不会各漂各的。两个看起来等价的写法其实各有漏法（本机实测）：
    按**节点数**判会放过 `|   |   |` 这种全空白表格——它是一张合法的表，节点数 1、正文 0；
    按 **`char_count`** 判会放过 `(" ", "\t")` 这类单元格——空白也有字符数，但没有可检索性。

    只有占位节点的序列算**有**内容：扫描件不是解析失败，`ImagePlaceholder` 存在的意义就是让
    「这篇有 7 页没进检索」可回答。把它判成空会让整本扫描图集被拒收成「文件无法解析」。
    """
    return any(isinstance(node, ImagePlaceholder) or _node_has_text(node) for node in nodes)


def digest_document(document: ParsedDocument) -> IrDigest:
    """一次调用得到 P3 写 `DocumentVersion` 需要的全部值。"""
    payload = to_json_bytes(document)
    return IrDigest(
        payload=payload,
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        content_sha256=content_sha256(document),
    )
