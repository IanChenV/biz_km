"""从 Settings 反向生成 .env.example。

唯一真相源是 kb.core.config.Settings，因此模板不手工维护：新增配置字段后
执行 `make env-example` 即可同步，避免文档与代码漂移。

凭据类字段一律输出空值，不写入任何真实密钥。
"""

from __future__ import annotations

import sys
from typing import Any

from pydantic_settings import BaseSettings

# 语义上必须是空的占位；本机 .env 里可能已有值，但模板里不能带出去
SECRET_MARKERS = ("password", "secret", "token", "api_key", "aes_key")

SECTION_TITLES: dict[str, str] = {
    "app_env": "运行环境：local / staging / production",
    "mysql_host": "MySQL（唯一真相源）",
    "redis_url": "Redis（队列与缓存）",
    "milvus_uri": "Milvus（派生索引，留空则使用嵌入式 Lite）",
    "s3_endpoint": "对象存储（原始文件）",
    "dashscope_api_key": "阿里云百炼（LLM / Embedding / Rerank / OCR）",
    "wecom_corp_id": "企业微信（登录、通讯录、回调）",
}


def is_secret(field_name: str) -> bool:
    return any(marker in field_name for marker in SECRET_MARKERS)


def render(settings_cls: type[BaseSettings]) -> str:
    lines: list[str] = [
        "# 由 kb.tools.env_example 自动生成，请勿手工编辑。",
        "# 修改配置：编辑 src/kb/core/config.py 后执行 make env-example。",
        "# 本文件不含真实凭据；复制为 .env 后填入。",
        "",
    ]
    last_section: str | None = None

    for name, field in settings_cls.model_fields.items():
        section = SECTION_TITLES.get(name)
        if section and section != last_section:
            lines.append(f"# --- {section} ---")
            last_section = section

        key = name.upper()
        default: Any = field.default
        if is_secret(name) or default is None or default is ...:
            lines.append(f"{key}=")
        else:
            lines.append(f"{key}={default}")

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    from kb.core.config import Settings

    sys.stdout.write(render(Settings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
