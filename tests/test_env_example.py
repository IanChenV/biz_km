"""模板生成器：新增字段自动出现在模板中，且不带出任何凭据。"""

from __future__ import annotations

from kb.core.config import Settings
from kb.tools.env_example import render


def test_render_covers_every_setting_field() -> None:
    template = render(Settings)

    for name in Settings.model_fields:
        assert f"{name.upper()}=" in template


def test_render_never_includes_credentials() -> None:
    # 即便本机 .env 中已填值，模板中的凭据位也必须是空值
    template = render(Settings)

    for line in template.splitlines():
        if line.startswith(("MYSQL_PASSWORD=", "DASHSCOPE_API_KEY=", "WECOM_CORP_SECRET=")):
            assert line.endswith("="), line
