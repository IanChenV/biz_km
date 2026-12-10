"""结构化日志。JSON 输出，便于后续接入 OpenTelemetry 与日志采集。"""

from __future__ import annotations

import logging
import sys

import structlog
from structlog.typing import FilteringBoundLogger

#: 全仓唯一的 JSON 渲染器实例。
#:
#: `observability.py` 的事件链**共用这一个对象**，不在自己那边重抄一遍
#: `JSONRenderer(ensure_ascii=False)`。理由不是省一行：中文正文在日志里是原样还是
#: `\uXXXX`，决定的是同一条 grep 在两条链上能不能命中。分两处写，改一处就分叉，
#: 而分叉的表现是「采集侧查不到」——没人会怀疑到渲染参数。
LOG_JSON_RENDERER = structlog.processors.JSONRenderer(ensure_ascii=False)


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=getattr(logging, level.upper(), logging.INFO),
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            LOG_JSON_RENDERER,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, level.upper(), logging.INFO)
        ),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> FilteringBoundLogger:
    """与 wrapper_class 保持一致：声明成 Any 会让 logger 调用完全失去类型检查。"""
    return structlog.get_logger(name)


def bind_request_context(request_id: str) -> None:
    structlog.contextvars.bind_contextvars(request_id=request_id)


def clear_request_context() -> None:
    structlog.contextvars.clear_contextvars()
