"""文档解析层：字节 → 结构化 IR。

本包先只导出 IR 的形状、canonical JSON 与两条摘要；格式适配器（markdown/docx/pdf/xlsx）
与统一入口 `parse_document` 在后续提交里补。分块层依赖这里导出的类型，不依赖任何解析库。

两条口径要记牢，它们分别落在 `DocumentVersion` 的两列上：

- `ir_sha256`（`serialize.digest_document().sha256`）含解析器标识与 schema 版本，
  解析器升级即变化，用来筛「需要重解析」的版本；
- `content_sha256` 只含规范化正文，用来判断「正文没变，向量可以复用」。

页码统一**从 1 开始**，`None` 表示该格式没有页概念，详见 `ir.py`。
"""

from __future__ import annotations

from .errors import (
    DecodeFailedError,
    EmptyParseError,
    IrUnreadableError,
    ParseFailedError,
    ParseTooLargeError,
    UnsupportedFormatError,
)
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
from .limits import ParseLimits
from .serialize import (
    IR_SCHEMA_VERSION,
    IrDigest,
    content_sha256,
    digest_document,
    from_json_bytes,
    normalized_text,
    to_json_bytes,
)

__all__ = [
    "IR_SCHEMA_VERSION",
    "Code",
    "DecodeFailedError",
    "EmptyParseError",
    "Heading",
    "IRNode",
    "ImagePlaceholder",
    "IrDigest",
    "IrUnreadableError",
    "ListBlock",
    "NoTextReason",
    "NodeKind",
    "Paragraph",
    "ParseFailedError",
    "ParseLimits",
    "ParseTooLargeError",
    "ParseWarning",
    "ParseWarningCode",
    "ParsedDocument",
    "SourceFormat",
    "Table",
    "UnsupportedFormatError",
    "content_sha256",
    "digest_document",
    "from_json_bytes",
    "normalized_text",
    "to_json_bytes",
]
