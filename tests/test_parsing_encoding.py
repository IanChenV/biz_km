"""字节 → 文本的判定表。

这一层的价值全在「什么情况下不猜」：GB18030 的编码空间足够密，多数 UTF-8 中文字节串
在它眼里都是合法的，只是意思全错——所以顺序错了不会报错，只会产出看着像正文的乱码，
一路进分块、进 embedding，直到有人问「报销上限到底写没写」才暴露。

因此这里的断言分两类：命中的编码名要**如实**（`encoding` 字段是告警里唯一的事实），
以及非法输入必须**抛错**而不是返回半截文本。
"""

from __future__ import annotations

import pytest

from kb.services.parsing.encoding import (
    DECODING_CHAIN,
    PREFERRED_ENCODINGS,
    DecodedText,
    decode_text,
)
from kb.services.parsing.errors import DecodeFailedError

_TEXT = "差旅报销需发票，国内出差需提前申请。"


def test_utf8_is_the_default_and_not_a_fallback() -> None:
    decoded = decode_text(_TEXT.encode("utf-8"))

    assert decoded.text == _TEXT
    assert decoded.encoding == "utf-8"
    assert decoded.fell_back is False


def test_gb18030_fallback_is_reported_not_silently_accepted() -> None:
    """回退成功也要留下痕迹：乱码投诉的第一现场永远是编码。"""
    decoded = decode_text(_TEXT.encode("gb18030"))

    assert decoded.text == _TEXT
    assert decoded.encoding == "gb18030"
    assert decoded.fell_back is True
    assert decoded.encoding not in PREFERRED_ENCODINGS


def test_utf8_wins_when_both_decode() -> None:
    """同一串字节两种编码都「合法」时，必须取 UTF-8。

    反过来的话，一份正常 UTF-8 中文文件会被 GB18030 解成乱码且不报错。
    """
    raw = _TEXT.encode("utf-8")

    assert decode_text(raw).text == _TEXT
    assert raw.decode("gb18030", errors="replace") != _TEXT


@pytest.mark.parametrize(
    ("byteorder", "bom"),
    [("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")],
)
def test_utf16_bom_is_trusted_even_though_the_body_is_full_of_nul(
    byteorder: str, bom: bytes
) -> None:
    """UTF-16 的正文天然充满 NUL：先做「含 NUL 即二进制」会拒掉正常文件。"""
    decoded = decode_text(bom + _TEXT.encode(byteorder))

    assert decoded.text == _TEXT
    assert decoded.encoding == byteorder
    assert decoded.fell_back is True


@pytest.mark.parametrize(
    ("byteorder", "bom"),
    [("utf-32-le", b"\xff\xfe\x00\x00"), ("utf-32-be", b"\x00\x00\xfe\xff")],
)
def test_utf32_bom_is_read_as_utf32_instead_of_being_mangled(byteorder: str, bom: bytes) -> None:
    """UTF-32-LE 的签名是 `FF FE 00 00`，**前两个字节与 UTF-16-LE 的签名相同**。

    先试 UTF-16 会把它解成「每个真字符前夹一个 NUL」的正文，且完全不报错：本机实测
    `"甲方报销".encode("utf-32")` 解出 NUL 打头的字符串，进 IR 后中文全变成占位符，
    而文档照样是「解析成功、有正文」。UTF-32 必须排在 UTF-16 之前判。
    无签名的 UTF-32 走不到这一步——NUL 检测先按二进制拒收（已实测）。
    """
    decoded = decode_text(bom + _TEXT.encode(byteorder))

    assert decoded.text == _TEXT
    assert decoded.encoding == byteorder
    assert decoded.fell_back is True


def test_utf16_bom_followed_by_a_real_char_is_not_claimed_by_utf32() -> None:
    """反过来也不能过判：`FF FE` 之后紧跟的不是 NUL，那就是 UTF-16-LE。"""
    decoded = decode_text(b"\xff\xfe" + "甲".encode("utf-16-le"))

    assert decoded.text == "甲"
    assert decoded.encoding == "utf-16-le"


def test_utf8_bom_is_stripped_and_not_counted_as_a_guess() -> None:
    decoded = decode_text(b"\xef\xbb\xbf" + _TEXT.encode("utf-8"))

    assert decoded.text == _TEXT
    assert "﻿" not in decoded.text
    assert decoded.encoding == "utf-8-sig"
    # BOM 是确定性剥离，不是统计学猜测，不该刷告警
    assert decoded.fell_back is False


def test_utf8_bom_over_gb_body_reports_the_encoding_that_actually_hit() -> None:
    """矛盾件（UTF-8 签名 + GB 正文）：报告真实命中的编码，不假装 utf-8-sig。"""
    decoded = decode_text(b"\xef\xbb\xbf" + _TEXT.encode("gb18030"))

    assert decoded.text == _TEXT
    assert decoded.encoding == "gb18030"
    assert decoded.fell_back is True


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (b"abc\x00def", "nul"),
        # NUL 出现在靠后位置也要抓到：取样窗口会静默放过它
        (b"ok" + b"\x00" + b"x" * 4096, "nul"),
        (b"\xc3\x28\xa0\xa1", "utf-8"),
    ],
    ids=["nul-head", "nul-deep", "invalid-utf8"],
)
def test_suspect_bytes_raise_instead_of_returning_partial_text(raw: bytes, reason: str) -> None:
    with pytest.raises(DecodeFailedError) as excinfo:
        decode_text(raw)

    assert excinfo.value.http_status == 422
    assert excinfo.value.code == "decode_failed"
    assert reason in str(excinfo.value.detail)


def test_truncated_utf16_fails_loudly_rather_than_dropping_the_last_char() -> None:
    """奇数字节的 UTF-16 是被截断的文件，不是「最后一个字符丢了」。"""
    with pytest.raises(DecodeFailedError, match="截断"):
        decode_text(b"\xff\xfe\x00")


def test_empty_input_is_valid_text_not_an_error() -> None:
    """空字节是「内容为空」，由上层的 EmptyParseError 负责，不在解码层定性。"""
    decoded = decode_text(b"")

    assert decoded.text == ""
    assert decoded.encoding == "utf-8"
    assert decoded.fell_back is False


def test_latin1_bytes_garble_rather_than_fail_is_why_we_do_not_guess() -> None:
    """gb18030 把乱码 Latin-1 字节解成汉字而不报错，是这条链的已知代价。

    记录下来，避免将来有人「加个 chardet 就好」而把不确定性挪到更隐蔽的位置。
    """
    decoded = decode_text("éé".encode("cp1252"))

    assert decoded.text != "éé"
    assert decoded.fell_back is True
    assert decoded.encoding in DECODING_CHAIN


def test_decoded_text_refuses_a_fallback_without_a_flag() -> None:
    """fell_back 与 encoding 不一致 = 猜了编码但没告警，正是最难查的那种错。"""
    with pytest.raises(ValueError, match="回退标记"):
        DecodedText(text=_TEXT, encoding="gb18030", fell_back=False)
    with pytest.raises(ValueError, match="回退标记"):
        DecodedText(text=_TEXT, encoding="utf-8", fell_back=True)
    with pytest.raises(ValueError, match="不能为空"):
        DecodedText(text=_TEXT, encoding="", fell_back=True)


def test_decoded_text_is_immutable() -> None:
    decoded = decode_text(_TEXT.encode("utf-8"))

    with pytest.raises(AttributeError):
        decoded.text = "改过的正文"  # type: ignore[misc]
