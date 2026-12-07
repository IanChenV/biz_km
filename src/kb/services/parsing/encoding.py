"""文本解码：编码判定与「疑似二进制」拒收。

顺序是刻意的，两个方向都会出错，而两种错的表现完全不同：

1. 先看 BOM。UTF-16 的正文里天然充满 NUL 字节，若先做「含 NUL 即二进制」的判断，
   正常的 UTF-16 文件会被当成可执行文件拒掉。
2. 再严格试 UTF-8，失败才退 GB18030。反过来（先猜 GB 系）会让任何 UTF-8 中文文件
   退化成乱码，而且**不会报错**——GB18030 的编码空间足够密，多数 UTF-8 字节串在它
   眼里都是「合法」的，只是意思全错。
3. 不用 `errors="ignore"`，也不做统计学编码猜测（chardet 一类）。静默丢字节会让
   「这份制度里没提到报销上限」这种结论无从查证；统计猜测的错法同样是乱码，但连告警都没有。

回退成功也要留下痕迹（`fell_back` + 最终编码名），因为乱码投诉的第一现场永远是编码。
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import DecodeFailedError

__all__ = ["DecodedText", "decode_text"]

#: 无 BOM 时的尝试顺序。UTF-16 不在其中：没有 BOM 就无法与乱码区分，见模块文档
DECODING_CHAIN: tuple[str, ...] = ("utf-8", "gb18030")
#: 不需要告警的编码：UTF-8 与「UTF-8 带 BOM」是同一种字符集，后者只是多三个签名字节
PREFERRED_ENCODINGS: tuple[str, ...] = ("utf-8", "utf-8-sig")

_UTF8_BOM = b"\xef\xbb\xbf"
_UTF16_LE_BOM = b"\xff\xfe"
_UTF16_BE_BOM = b"\xfe\xff"
_NUL = 0x00


@dataclass(frozen=True)
class DecodedText:
    """解码结果。`encoding` 是要写进告警的事实，不是猜测。"""

    text: str
    encoding: str
    fell_back: bool

    def __post_init__(self) -> None:
        if not self.encoding:
            raise ValueError("编码名不能为空")
        # fell_back 必须与 encoding 一致，否则「猜出来的编码但没告警」会静默通过
        if self.fell_back != (self.encoding not in PREFERRED_ENCODINGS):
            raise ValueError("回退标记与最终编码不一致")


def _looks_binary(raw: bytes) -> bool:
    """出现 NUL 即判二进制。

    扫全文而不是只看开头：`bytes.__contains__` 是 C 级实现，50 MiB 也就毫秒级，
    而「开头干净、中间塞一个 NUL」的窗口取样会静默放过——那个 NUL 之后就是乱码。
    UTF-16 已在前面凭 BOM 分流，不会走到这里。
    """
    return _NUL in raw


def _decode_utf16(raw: bytes, *, byteorder: str) -> str:
    try:
        return raw.decode(f"utf-16-{byteorder}")
    except UnicodeDecodeError as exc:
        raise DecodeFailedError(
            "UTF-16 解码失败，文件可能被截断",
            detail={"encoding": f"utf-16-{byteorder}", "reason": str(exc)[:200]},
        ) from exc


def _decode_chain(raw: bytes) -> tuple[str, str]:
    """按 `DECODING_CHAIN` 依次严格解码，返回 (文本, 命中的编码)。"""
    reason = ""
    for encoding in DECODING_CHAIN:
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError as exc:
            reason = str(exc)
    raise DecodeFailedError(
        f"无法用 {', '.join(DECODING_CHAIN)} 解码",
        detail={"tried": list(DECODING_CHAIN), "reason": reason[:200]},
    )


def decode_text(raw: bytes) -> DecodedText:
    """字节 → 文本。任何失败都抛 `DecodeFailedError`，不返回半截文本。"""
    if not raw:
        return DecodedText(text="", encoding="utf-8", fell_back=False)

    if raw.startswith(_UTF16_LE_BOM):
        text = _decode_utf16(raw[len(_UTF16_LE_BOM) :], byteorder="le")
        return DecodedText(text=text, encoding="utf-16-le", fell_back=True)
    if raw.startswith(_UTF16_BE_BOM):
        text = _decode_utf16(raw[len(_UTF16_BE_BOM) :], byteorder="be")
        return DecodedText(text=text, encoding="utf-16-be", fell_back=True)
    if raw.startswith(_UTF8_BOM):
        body, encoding = _decode_chain(raw[len(_UTF8_BOM) :])
        # BOM 只说明来源是记事本一类工具；签名之后的字节仍按正常链判定，
        # 万一它是「UTF-8 BOM + GB 正文」这种矛盾件，报告真实命中的编码而不是假装 utf-8-sig
        resolved = "utf-8-sig" if encoding == "utf-8" else encoding
        return DecodedText(
            text=body,
            encoding=resolved,
            fell_back=resolved not in PREFERRED_ENCODINGS,
        )

    if _looks_binary(raw):
        raise DecodeFailedError(
            "文本类文件含 NUL 字节，按二进制拒绝",
            detail={"reason": "nul_byte", "size_bytes": len(raw)},
        )

    text, encoding = _decode_chain(raw)
    return DecodedText(
        text=text,
        encoding=encoding,
        fell_back=encoding not in PREFERRED_ENCODINGS,
    )
