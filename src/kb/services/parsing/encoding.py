"""文本解码：编码判定与「疑似二进制」拒收。

顺序是刻意的，两个方向都会出错，而两种错的表现完全不同：

1. 先看 BOM。UTF-16/UTF-32 的正文里天然充满 NUL 字节，若先做「含 NUL 即二进制」的判断，
   正常的宽字节文件会被当成可执行文件拒掉。而 BOM 之间还有前缀包含关系：UTF-32-LE 的
   `FF FE 00 00` 头两字节就是 UTF-16-LE 的签名，判定表必须长签名优先（见 `_BOM_CHAIN`）。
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
_UTF32_LE_BOM = b"\xff\xfe\x00\x00"
_UTF32_BE_BOM = b"\x00\x00\xfe\xff"
_NUL = 0x00
#: 带签名（BOM）的编码判定表。**UTF-32 必须排在 UTF-16 之前**：UTF-32-LE 的签名是
#: `FF FE 00 00`，头两个字节正是 UTF-16-LE 的签名，先试 UTF-16 就会把整篇正文解成
#: 「每个字符前夹一个 NUL」的乱码，且不报错、文档看起来有内容。UTF-32-BE 的签名以
#: `00 00` 开头，若不在这里认出来就会落到 NUL 检测里被当成二进制拒收——两种表现
#: 都比「按 UTF-32 解」糟。无签名的 UTF-32 仍然按二进制拒收，与无签名 UTF-16 同一口径。
_BOM_CHAIN: tuple[tuple[bytes, str], ...] = (
    (_UTF32_LE_BOM, "utf-32-le"),
    (_UTF32_BE_BOM, "utf-32-be"),
    (_UTF16_LE_BOM, "utf-16-le"),
    (_UTF16_BE_BOM, "utf-16-be"),
)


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


def _decode_bommed(raw: bytes, *, bom: bytes, encoding: str) -> str:
    """剥掉签名后按该编码**严格**解码。

    签名已经把「这是不是宽字节编码」的不确定性消掉了，所以剩下的失败只有截断，
    以及「签名与正文不符」的畸形件。两者都报错，不退化成按另一种宽字节猜——
    猜错的正文不报错，只会带着一篇看起来有内容、其实整篇乱码的 IR 落库。
    """
    try:
        return raw[len(bom) :].decode(encoding)
    except UnicodeDecodeError as exc:
        raise DecodeFailedError(
            f"{encoding} 解码失败，文件可能被截断",
            detail={"encoding": encoding, "reason": str(exc)[:200]},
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

    for bom, encoding in _BOM_CHAIN:
        if raw.startswith(bom):
            text = _decode_bommed(raw, bom=bom, encoding=encoding)
            return DecodedText(text=text, encoding=encoding, fell_back=True)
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
