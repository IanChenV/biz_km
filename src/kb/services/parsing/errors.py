"""解析层的错误类型。

区分两类错误是本层的边界所在：

- **数据边界错误**用这里的 `AppError` 子类——「这个文件不行」是用户/上游能收到的事实，
  需要确定的 HTTP 状态码与 code，P6 的 API 直接映射，不需要在端点里重新推断；
- **形状错误**（IR 构造期）用 `ValueError`，与 `services/acl` 一致：那是我们代码的 bug，
  不是输入的问题，不该伪装成 4xx。

所有子类都保留 `raise ... from exc` 的因果链：解析库抛出的原始异常类型是排查乱码/坏文件
的第一线索，`AppError.detail` 里必须能带出来。
"""

from __future__ import annotations

from typing import Any

from ...core.errors import AppError

__all__ = [
    "DecodeFailedError",
    "EmptyParseError",
    "IrUnreadableError",
    "ParseFailedError",
    "ParseTooLargeError",
    "UnsupportedFormatError",
]


class UnsupportedFormatError(AppError):
    """扩展名、magic bytes、声明的 mime 三者对不上，或格式根本不在 P2 范围内。

    探测口径写成一致才认，是为了让伪装扩展名（`.pdf` 实为 exe）在解析前就被拒，
    而不是交给解析库去炸。
    """

    http_status = 415
    code = "unsupported_format"


class ParseTooLargeError(AppError):
    """超过配置上限。本层不截断：截断等于让一部分内容静默不可检索。"""

    http_status = 413
    code = "payload_too_large"


class EmptyParseError(AppError):
    """解析成功但没有任何可检索文本。

    扫描件是唯一合法的「近乎空」：它会产出 `ImagePlaceholder` 节点与告警，因此不走到这里。
    真正触发时说明文件确实没正文（空文件、只有页眉页脚、或解析器不认识的新格式变体）。
    """

    http_status = 422
    code = "empty_parse_result"


class DecodeFailedError(AppError):
    """文本解码失败：不是合法 Unicode，也不是已知的 GB 系/UTF-16 编码，或是含 NUL 的二进制。

    这里绝不使用 `errors="ignore"`——那会把汉字静默吃掉，产出一篇看着能解析、其实缺字的 IR。
    """

    http_status = 422
    code = "decode_failed"


class ParseFailedError(AppError):
    """解析库自身报错的包装。适配器不许裸抛第三方异常。"""

    http_status = 422
    code = "parse_failed"


class IrUnreadableError(AppError):
    """回读落库 IR 时发现 JSON 不合法、schema 版本不认识或形状缺字段。

    含义是「这个版本的索引不可信，需要重新解析」，不是「你的请求写错了」。
    """

    http_status = 422
    code = "ir_unreadable"


def describe_exception(exc: BaseException) -> Any:
    """把异常压成可进日志与 detail 的结构，不带入文件内容。

    解析失败的排查需要类型与消息，但消息里可能回显文档片段，因此只保留类型名与截断消息。
    """
    return {"type": type(exc).__name__, "message": str(exc)[:512]}
