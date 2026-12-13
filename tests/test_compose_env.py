"""编排文件所需的环境变量必须由 Settings 与模板覆盖。

这类缺口不会在任何单元测试里表现出来：docker compose 在插值阶段就失败，
而 `make env-example` 生成的模板缺字段时，用户要等到 `make up` 才发现——
报错点离原因隔了两个文件。所以在此把「compose 要的变量」与「Settings 有的
字段」做一次静态对齐。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from kb.core.config import Settings
from kb.tools.env_example import render

PROJECT_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILES = (PROJECT_ROOT / "docker-compose.yml", PROJECT_ROOT / "docker/milvus.yml")

# ${VAR:?...} 为必填；${VAR:-default} 有兜底，不强制要求出现在模板里
REQUIRED_PATTERN = re.compile(r"\$\{([A-Z][A-Z0-9_]+):\?")
OPTIONAL_PATTERN = re.compile(r"\$\{([A-Z][A-Z0-9_]+):-")
# 镜像 tag 由运维在 .env 里 pin，不是应用配置项
IMAGE_OVERRIDES = frozenset({"MILVUS_IMAGE", "RUSTFS_IMAGE"})
# 同一类的还有「编排自身的旋钮」：容器名前缀与宿主端口只给 docker compose 看，
# 应用代码从不读它们。放进 Settings 会让 .env.example 长出四个没人用的字段，
# 而把它们留在 unknown 里又会被本文件误当成「compose 要了个没定义的变量」。
# 只豁免 KB_ 前缀这一族，别往这里塞业务配置——那正是上面那条测试想抓的形状。
LOCAL_STACK_KNOBS = frozenset(
    {
        "KB_STACK_PREFIX",
        "KB_MYSQL_PORT",
        "KB_REDIS_PORT",
        "KB_RUSTFS_PORT",
        "KB_RUSTFS_CONSOLE_PORT",
        "KB_MILVUS_PORT",
        "KB_MILVUS_METRICS_PORT",
        "KB_MILVUS_RUSTFS_CONSOLE_PORT",
        "KB_MILVUS_NETWORK",
    }
)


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
    known = _settings_keys() | IMAGE_OVERRIDES | LOCAL_STACK_KNOBS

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
    known = _settings_keys() | IMAGE_OVERRIDES | LOCAL_STACK_KNOBS

    for path in COMPOSE_FILES:
        _, optional = _placeholders(path)
        unknown = optional - known
        assert not unknown, f"{path.name} 存在未知可选变量: {sorted(unknown)}"


#: 只看这几个后缀的 env 键：它们的值是「服务名[:端口]」，写错就是容器内解析失败
_ENDPOINT_KEY = re.compile(r"(?:ADDRESS|ENDPOINTS?|URL|HOST)$")
#: 服务名形态。`${S3_ACCESS_KEY}` 这类插值不会匹配，因此不必先展开变量
_SERVICE_REF = re.compile(r"\A([A-Za-z][A-Za-z0-9_-]*)(?::\d+)?\Z")


def _depends_on(spec: dict[str, Any]) -> list[str]:
    raw = spec.get("depends_on")
    if isinstance(raw, dict):
        return list(raw)
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw]
    return []


def _dangling_refs(services: dict[str, Any]) -> list[str]:
    """列出「指向本文件里不存在的服务」的引用。

    换对象存储这类改名最容易漏的就是它：compose 语法照样通过，`up` 之后才以 DNS 或
    依赖不满足的形式暴露，报错点离写错的那一行隔着两台容器。
    """
    defined = set(services)
    dangling: list[str] = []

    for name, spec in services.items():
        if not isinstance(spec, dict):
            continue
        for target in _depends_on(spec):
            if target not in defined:
                dangling.append(f"{name}.depends_on -> {target}")
        environment = spec.get("environment")
        if isinstance(environment, dict):
            for key, value in environment.items():
                if not _ENDPOINT_KEY.search(str(key)) or not isinstance(value, str):
                    continue
                match = _SERVICE_REF.match(value)
                if match and match.group(1) not in defined:
                    dangling.append(f"{name}.environment.{key} -> {match.group(1)}")

    return sorted(dangling)


def test_compose_service_references_resolve_within_the_file() -> None:
    for path in COMPOSE_FILES:
        services = yaml.safe_load(path.read_text(encoding="utf-8"))["services"]
        dangling = _dangling_refs(services)
        assert not dangling, f"{path.name} 引用了未定义的服务: {dangling}"


def test_dangling_reference_detector_fires_on_a_renamed_service() -> None:
    """探测器自身的哨兵：把服务名改坏它必须报出来，否则上一条测试就是个空断言。

    这里刻意用 `minio` 当被删掉的服务名——正是本轮 RustFS 替换掉的形态。
    """
    broken: dict[str, Any] = {
        "standalone": {
            "depends_on": ["minio"],
            "environment": {"MINIO_ADDRESS": "minio:9000", "ETCD_ENDPOINTS": "etcd:2379"},
        },
        "etcd": {},
    }

    assert _dangling_refs(broken) == [
        "standalone.depends_on -> minio",
        "standalone.environment.MINIO_ADDRESS -> minio",
    ]


#: 先看穿 `${VAR:-default}`：端口旋钮不设时就绑默认值，所以「默认端口撞没撞」才是
#: 这条测试要问的问题。不穿的话 `- "${KB_MYSQL_PORT:-3306}:3306"` 一行都匹配不上，
#: 下面的 `assert ports` 会红——那是本文件刻意留的反假绿哨兵（正则失配 → 空集 →
#: 「空集与空集相等」的假绿），它这次真的炸了，说明哨件在位。
_DEFAULT_INTERPOLATION = re.compile(r"\$\{[A-Z][A-Z0-9_]+:-([^}]*)\}")
_HOST_PORT = re.compile(r'-\s*"?(?:127\.0\.0\.1:)?(\d+):\d+"?')


def _published_host_ports(path: Path) -> set[str]:
    text = _DEFAULT_INTERPOLATION.sub(lambda m: m.group(1), path.read_text(encoding="utf-8"))
    return {m for m in _HOST_PORT.findall(text) if m.isdigit()}


def test_compose_files_do_not_share_host_ports() -> None:
    # 两份编排同时 up 是受支持的场景（业务依赖 + Milvus），端口撞了只会在运行时失败
    published: dict[str, set[str]] = {}

    for path in COMPOSE_FILES:
        ports = _published_host_ports(path)
        assert ports, f"{path.name} 未解析到任何端口映射"
        published[path.name] = ports

    shared = published["docker-compose.yml"] & published["milvus.yml"]
    assert not shared, f"两份编排文件复用了宿主机端口: {sorted(shared)}"


def test_local_stack_knobs_default_to_the_original_names_and_ports() -> None:
    """端口与容器名改成可覆盖时，**默认值必须仍是原来那一套**。

    这条钉的是「不设变量 → 对外形态一字未改」这个承诺。它现在过不了任何运行时检查：
    把默认值从 3306 改成 13306，compose 照样渲染、测试照样绿，而部署侧的连线全断
    （应用读的是 `mysql_host:3306` 那套默认，运维文档与既有 .env 也都按 3306 写）。
    所以这里按字面值钉死，改默认值必须是一次显式的、带说明的动作。
    """
    text = (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")

    for knob, default in (
        ("KB_STACK_PREFIX", "kb"),
        ("KB_MYSQL_PORT", "3306"),
        ("KB_REDIS_PORT", "6379"),
        ("KB_RUSTFS_PORT", "9000"),
        ("KB_RUSTFS_CONSOLE_PORT", "9001"),
    ):
        assert f"${{{knob}:-{default}}}" in text, f"{knob} 的默认值不再是 {default}"

    # 名字旋钮必须挂在 container_name 上，且三个服务各一次：漏掉一个就等于
    # 「换前缀并跑两套」在那一个服务上仍然 Conflict——这正是本轮实测到的故障。
    assert text.count("container_name: ${KB_STACK_PREFIX:-kb}-") == 3


def test_milvus_stack_knobs_default_to_the_original_ports_and_network() -> None:
    """`docker/milvus.yml` 的三个宿主端口与网络名同上：不设变量时对外形态一字未改。

    这条不是重复劳动。主栈那三个端口有旋钮是 2026-12-08 撞过 Conflict 才补的，而
    Milvus 那一套当时没人并跑过，端口与网络名写死；2026-12-13 起一次性隔离栈要同时
    用两份编排，写死的三处立刻变成「并跑必撞」。两种撞法的**报案力度不一样**，这才是重点
    （都在 2026-12-13 本机量过，见 `.claude/rules/environment.md`）：端口撞了当场
    `port is already allocated` 退 125，报错是好事；网络名撞了只打一条 warning、退码 0、
    容器照建并真的挂进别人的网络——不报错那一种才是隔离栈的隐患。
    默认值按字面钉死，理由与上面那条同一条：改默认值没有任何运行时检查会发现。
    """
    text = (PROJECT_ROOT / "docker" / "milvus.yml").read_text(encoding="utf-8")

    for knob, default in (
        ("KB_MILVUS_PORT", "19530"),
        ("KB_MILVUS_METRICS_PORT", "9091"),
        ("KB_MILVUS_RUSTFS_CONSOLE_PORT", "9002"),
    ):
        assert f"${{{knob}:-{default}}}" in text, f"{knob} 的默认值不再是 {default}"

    # 网络名同理：写死时第二个 compose project 复用同名网络会报标签不符
    assert "name: ${KB_MILVUS_NETWORK:-kb}" in text
