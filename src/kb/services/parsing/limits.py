"""解析上限的值对象。

上限集中在一个值对象里，是因为「超限怎么办」必须只有一处口径：抛 `ParseTooLargeError`，
不截断。若每个适配器各自 `if len(raw) > 常量`，总有一处会顺手写成 `raw[:limit]`，
那部分内容就永久检索不到，而且没有任何地方会报告。

解析层不 import `Settings`：`from_settings` 只做一次字段搬运（`Settings` 仅在类型检查期出现），
使 `parse_document` 在测试里可以被直接构造的上限驱动，也保持 services 层不碰配置的现状。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .errors import ParseTooLargeError

if TYPE_CHECKING:
    from ...core.config import Settings

__all__ = ["ParseLimits"]


@dataclass(frozen=True)
class ParseLimits:
    """单次解析的资源上限。默认值与 `Settings` 的 `parse_*` 字段保持一致。"""

    #: 单个文件的字节上限。50 MiB 的口径来自「文本型企业文档」，扫描件不在其列（P2 不做 OCR）
    max_bytes: int = 52_428_800
    #: PDF 页数上限。超过它更可能是拿到了错误输入（整本年报、误传的合并件）
    pdf_max_pages: int = 800
    #: XLSX 每个 sheet 的行上限，超出即拒绝，不做「取前 N 行」
    xlsx_max_rows: int = 20_000
    #: XLSX 每个 sheet 的列上限。列极宽通常是导出参数错了，不是真的表格
    xlsx_max_cols: int = 200

    def __post_init__(self) -> None:
        for name, value in (
            ("max_bytes", self.max_bytes),
            ("pdf_max_pages", self.pdf_max_pages),
            ("xlsx_max_rows", self.xlsx_max_rows),
            ("xlsx_max_cols", self.xlsx_max_cols),
        ):
            if value < 1:
                raise ValueError(f"ParseLimits.{name} 必须是正整数（收到 {value!r}）")

    @classmethod
    def from_settings(cls, settings: Settings) -> ParseLimits:
        """把配置搬进值对象。字段名对不上时这里会直接报错，不会静默用默认值。"""
        return cls(
            max_bytes=settings.parse_max_bytes,
            pdf_max_pages=settings.parse_pdf_max_pages,
            xlsx_max_rows=settings.parse_xlsx_max_rows,
            xlsx_max_cols=settings.parse_xlsx_max_cols,
        )

    def require_bytes(self, size_bytes: int) -> None:
        """字节上限的唯一判定入口，供 `registry` 在任何适配器运行之前调用。"""
        if size_bytes > self.max_bytes:
            raise ParseTooLargeError(
                f"文件超过解析上限 {self.max_bytes} 字节",
                detail={"size_bytes": size_bytes, "limit_bytes": self.max_bytes},
            )

    def require_pdf_pages(self, page_count: int) -> None:
        if page_count > self.pdf_max_pages:
            raise ParseTooLargeError(
                f"PDF 页数超过上限 {self.pdf_max_pages}",
                detail={"page_count": page_count, "limit_pages": self.pdf_max_pages},
            )

    def require_xlsx_rows(self, row_count: int, *, sheet_name: str) -> None:
        if row_count > self.xlsx_max_rows:
            raise ParseTooLargeError(
                f"工作表 {sheet_name} 的行数超过上限 {self.xlsx_max_rows}",
                detail={
                    "sheet": sheet_name,
                    "row_count": row_count,
                    "limit_rows": self.xlsx_max_rows,
                },
            )

    def require_xlsx_cols(self, col_count: int, *, sheet_name: str) -> None:
        if col_count > self.xlsx_max_cols:
            raise ParseTooLargeError(
                f"工作表 {sheet_name} 的列数超过上限 {self.xlsx_max_cols}",
                detail={
                    "sheet": sheet_name,
                    "col_count": col_count,
                    "limit_cols": self.xlsx_max_cols,
                },
            )
