"""解析上限：值对象的校验与「超限即失败」的唯一入口。

上限判断只允许写在 `ParseLimits` 里（与「ACL 判定只有一处」同一条理由）：
适配器各自比大小的话，总有一处会写成截断，那部分内容就永久检索不到且无人报告。
"""

from __future__ import annotations

import pytest

from kb.core.config import Settings
from kb.services.parsing.errors import ParseTooLargeError
from kb.services.parsing.limits import ParseLimits


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def test_defaults_are_the_documented_ceilings() -> None:
    limits = ParseLimits()

    assert limits.max_bytes == 52_428_800
    assert limits.pdf_max_pages == 800
    assert limits.xlsx_max_rows == 20_000
    assert limits.xlsx_max_cols == 200


@pytest.mark.parametrize("field", ["max_bytes", "pdf_max_pages", "xlsx_max_rows", "xlsx_max_cols"])
@pytest.mark.parametrize("value", [0, -1])
def test_non_positive_limits_are_rejected(field: str, value: int) -> None:
    with pytest.raises(ValueError, match=field):
        ParseLimits(**{field: value})


def test_from_settings_reads_the_parse_fields() -> None:
    """字段名对不上时必须立刻炸，不能静默回落到默认值。

    这里**显式带上** `upload_max_bytes` 而不是让它取默认值：D3 在 Settings 构造期挡
    「上传闸不得松于解析闸」，把 `parse_max_bytes` 压到 1024 而让 upload 留 20MiB，
    报的是那个跨字段校验、压根到不了 `from_settings`。两个值取一样也**不影响**本用例要证的
    事（`limits.max_bytes` 是否真从 `parse_max_bytes` 来），而 `test_config.py` 已经单独
    覆盖了「上传闸松于解析闸必须构造期拒」，不必在这里重复一遍那条判据。
    """
    limits = ParseLimits.from_settings(
        _settings(upload_max_bytes=1024, parse_max_bytes=1024, parse_pdf_max_pages=3)
    )

    assert limits.max_bytes == 1024
    assert limits.pdf_max_pages == 3
    # 未在 Settings 里覆盖的仍取 Settings 默认值，两侧口径必须一致
    assert limits.xlsx_max_rows == ParseLimits().xlsx_max_rows


def test_settings_defaults_match_the_value_object_defaults() -> None:
    """两处默认值一旦分叉，「不带配置跑」和「带配置跑」就会给出不同结论。"""
    limits = ParseLimits.from_settings(_settings())

    assert limits == ParseLimits()


def test_require_bytes_raises_without_truncating() -> None:
    limits = ParseLimits(max_bytes=10)

    limits.require_bytes(10)
    limits.require_bytes(0)

    with pytest.raises(ParseTooLargeError) as excinfo:
        limits.require_bytes(11)
    assert excinfo.value.http_status == 413
    assert excinfo.value.code == "payload_too_large"
    assert excinfo.value.detail == {"size_bytes": 11, "limit_bytes": 10}


def test_pdf_page_ceiling_names_the_limit() -> None:
    limits = ParseLimits(pdf_max_pages=2)

    limits.require_pdf_pages(2)
    with pytest.raises(ParseTooLargeError, match="页数超过上限 2"):
        limits.require_pdf_pages(3)


def test_xlsx_row_and_col_ceilings_name_the_sheet() -> None:
    """sheet 名要进消息：多 sheet 工作簿只报「超限」等于让人从头猜。"""
    limits = ParseLimits(xlsx_max_rows=5, xlsx_max_cols=4)

    limits.require_xlsx_rows(5, sheet_name="报销")
    limits.require_xlsx_cols(4, sheet_name="报销")

    with pytest.raises(ParseTooLargeError, match="报销"):
        limits.require_xlsx_rows(6, sheet_name="报销")
    with pytest.raises(ParseTooLargeError, match="报销"):
        limits.require_xlsx_cols(5, sheet_name="报销")


def test_limits_are_immutable() -> None:
    from dataclasses import FrozenInstanceError

    limits = ParseLimits()

    with pytest.raises(FrozenInstanceError):
        limits.max_bytes = 1  # type: ignore[misc]
