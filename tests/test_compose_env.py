"""编排文件所需的环境变量必须由 Settings 与模板覆盖。

这类缺口不会在任何单元测试里表现出来：docker compose 在插值阶段就失败，
而 `make env-example` 生成的模板缺字段时，用户要等到 `make up` 才发现——
报错点离原因隔了两个文件。所以在此把「compose 要的变量」与「Settings 有的
字段」做一次静态对齐。
"""

from __future__ import annotations

import re
from pathlib import Path

from kb.core.config import Settings
from kb.tools.env_example import render

PROJECT_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILES = (PROJECT_ROOT / "docker-compose.yml", PROJECT_ROOT / "docker/milvus.yml")

# ${VAR:?...} 为必填；${VAR:-default} 有兜底，不强制要求出现在模板里
REQUIRED_PATTERN = re.compile(r"\$\{([A-Z][A-Z0-9_]+):\?")
OPTIONAL_PATTERN = re.compile(r"\$\{([A-Z][A-Z0-9_]+):-")
# 镜像 tag 由运维在 .env 里 pin，不是应用配置项
IMAGE_OVERRIDES = frozenset({"MILVUS_IMAGE", "MINIO_IMAGE"})


def _placeholders(path: Path) -> tuple[set[str], set[str]]:
    text = path.read_text(encoding="utf-8")
    required = set(REQUIRED_PATTERN.findall(text))
    optional = set(OPTIONAL_PATTERN.findall(text))
    return required, optional


def _settings_keys() -> set[str]:
    return {name.upper() for name in Settings.model_fields}


def _template_keys(template: str) -> set[str]:
    lines = (line for line in template.splitlines() if line and not line.startswith("#"))
    return {line.split("=", 1)[0] for line in lines if "=" in line}


def test_compose_required_variables_are_settings_fields() -> None:
    known = _settings_keys() | IMAGE_OVERRIDES

    for path in COMPOSE_FILES:
        required, _ = _placeholders(path)
        assert required, f"{path.name} 未声明任何必填变量，正则可能已失效"
        unknown = required - known
        assert not unknown, f"{path.name} 引用了 Settings 未定义的必填变量: {sorted(unknown)}"


def test_compose_required_variables_are_present_in_template() -> None:
    template_keys = _template_keys(render(Settings))

    for path in COMPOSE_FILES:
        required, _ = _placeholders(path)
        missing = {v for v in required if v not in IMAGE_OVERRIDES} - template_keys
        assert not missing, f"{path.name} 的必填变量未出现在 .env.example: {sorted(missing)}"


def test_compose_optional_variables_have_defaults_in_settings() -> None:
    known = _settings_keys() | IMAGE_OVERRIDES

    for path in COMPOSE_FILES:
        _, optional = _placeholders(path)
        unknown = optional - known
        assert not unknown, f"{path.name} 存在未知可选变量: {sorted(unknown)}"


def test_compose_files_do_not_share_host_ports() -> None:
    # 两份编排同时 up 是受支持的场景（业务依赖 + Milvus），端口撞了只会在运行时失败
    pattern = re.compile(r'-\s*"?(?:127\.0\.0\.1:)?(\d+):\d+"?')
    published: dict[str, set[str]] = {}

    for path in COMPOSE_FILES:
        text = path.read_text(encoding="utf-8")
        ports = {m for m in pattern.findall(text) if m.isdigit()}
        assert ports, f"{path.name} 未解析到任何端口映射"
        published[path.name] = ports

    shared = published["docker-compose.yml"] & published["milvus.yml"]
    assert not shared, f"两份编排文件复用了宿主机端口: {sorted(shared)}"
