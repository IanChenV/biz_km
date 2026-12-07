"""解析错误的 HTTP 口径。

P6 的 REST 层不做推断式映射（看异常类型名猜状态码），它依赖这里钉住的 code/http_status：
「不支持的格式」是 415、「太大」是 413、「解析出来是空的」是 422。一旦有子类漏了
`http_status`，它会静默继承基类的 400，用户就分不清「你上传的东西我打不开」和「参数写错了」。
"""

from __future__ import annotations

import pytest

from kb.core.errors import AppError
from kb.services.parsing.errors import (
    DecodeFailedError,
    EmptyParseError,
    IrUnreadableError,
    ParseFailedError,
    ParseTooLargeError,
    UnsupportedFormatError,
    describe_exception,
)


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (UnsupportedFormatError, 415, "unsupported_format"),
        (ParseTooLargeError, 413, "payload_too_large"),
        (EmptyParseError, 422, "empty_parse_result"),
        (DecodeFailedError, 422, "decode_failed"),
        (ParseFailedError, 422, "parse_failed"),
        (IrUnreadableError, 422, "ir_unreadable"),
    ],
)
def test_each_error_carries_its_own_status_and_code(
    error: type[AppError], status: int, code: str
) -> None:
    assert issubclass(error, AppError)
    assert error.http_status == status
    assert error.code == code


def test_detail_is_carried_for_logs_but_message_is_user_facing() -> None:
    exc = ParseTooLargeError("文件超过解析上限", detail={"size_bytes": 42, "limit_bytes": 10})

    assert exc.message == "文件超过解析上限"
    assert exc.detail == {"size_bytes": 42, "limit_bytes": 10}


def test_parse_failure_keeps_the_cause_chain() -> None:
    """适配器包装第三方异常时必须保留 from exc，否则乱码文件无从排查。"""
    original = ValueError("unexpected end of stream")

    with pytest.raises(ParseFailedError) as excinfo:
        try:
            raise original
        except ValueError as exc:
            raise ParseFailedError("解析失败", detail=describe_exception(exc)) from exc

    assert excinfo.value.__cause__ is original


def test_describe_exception_truncates_and_names_the_type() -> None:
    """消息要截断：解析库常把出错的文本片段带进异常消息，那是文档内容，不进日志。"""
    described = describe_exception(RuntimeError("x" * 5000))

    assert described["type"] == "RuntimeError"
    assert len(described["message"]) == 512
    assert describe_exception(ValueError("短消息"))["message"] == "短消息"
