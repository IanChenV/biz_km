"""从 Settings 反向生成 .env.example。

唯一真相源是 kb.core.config.Settings，因此模板不手工维护：新增配置字段后
执行 `make env-example` 即可同步，避免文档与代码漂移。

凭据类字段一律输出空值，不写入任何真实密钥。
"""

from __future__ import annotations

import json
import sys
import types
from typing import Annotated, Any, Union, get_args, get_origin

from pydantic_core import PydanticUndefined
from pydantic_settings import BaseSettings

# 凭据字段的名字特征，本机 .env 里可能已有值但模板里不能带出去。命中这里通常还不够，
# 还要类型装得下密钥才算——三条规则的分工见 `is_secret`。
# `access_key` 单列一条：`S3_ACCESS_KEY` 是凭据，只靠 `api_key` 这条子串匹配不到它，
# 它此前留空纯粹是因为 `Settings` 里的默认值恰好是空串——换个默认值就会把凭据写进模板。
SECRET_MARKERS = ("password", "secret", "token", "api_key", "access_key", "aes_key")

SECTION_TITLES: dict[str, str] = {
    "app_env": "运行环境：local / staging / production",
    "mysql_host": "MySQL（唯一真相源）",
    "redis_url": "Redis（队列与缓存）",
    "milvus_uri": "Milvus（派生索引，留空则使用嵌入式 Lite）",
    "s3_endpoint": "对象存储（原始文件）",
    "dashscope_api_key": "阿里云百炼（LLM / Embedding / Rerank）",
    # 「企业微信（登录、通讯录、回调）」那一节随 `Settings` 六项 `wecom_*` 一起摘掉（2026-12-15）。
    # 这个字典按**字段名** keyed，字段没了那一行就是死键：不会报错，只会留在模板注释里
    # 指向一个不存在的分节——所以删键而不是留个空标题。
    # 上面那行的「/ OCR」随 `ocr_model` 一起摘（2026-12-24 任务 1 步 6）：分节标题是模板里唯一
    # 提到 OCR 的地方，而仓里没有 OCR 客户端、解析层明写「只检测不 OCR」。留着它不是笔误，
    # 是拿一把 key 的作用域替一个不存在的通路背书。key 本身仍可覆盖 OCR，那要等通路在场再写回来。
}


#: 装得下密钥的标度类型名。数值与布尔字段没有「密钥」这一说
_CREDENTIAL_TYPE_NAMES = frozenset({"str", "SecretStr"})
#: `SecretStr` 单列：它的存在本身就是「这是凭据」的类型级声明，不该再要求名字命中 marker
_SECRET_STR_NAME = "SecretStr"


def _scalar_type_names(annotation: object) -> frozenset[str] | None:
    """注解里出现过的**标度**类型名；返回 `None` 表示注解不可解析。

    只写 `annotation is str` 会在有人把凭据改成 `str | None` 时静默失效：那时字段被当成
    普通配置项，带着默认值写进模板，而 `make env-example` 看不出任何异常。所以要递归，
    但递归只沿**联合分支、`Annotated` 的首参、`NewType` 的底层类型**三条路走：

    - 不沿容器元素走。`list[str]` / `dict[str, str]` 装的是配置集合而不是密钥，把它们算成
      凭据就是把本轮修掉的错换个类型再犯一次（模板留空 → pydantic 按 JSON 解析复杂类型 → 应用
      起不来）。所以 `origin is not None` 的其它泛型一律返回空集。
    - 不展开 `Literal`。它的 `get_args` 是**取值**而不是类型，展开会让 `Literal["str", "int"]`
      被误判成凭据。
    """
    if annotation is None:
        return None  # 注解缺失（只可能来自手工构造的 FieldInfo），交调用方按「不确定」处理
    if isinstance(annotation, str):
        return frozenset({annotation})  # 前向引用：注解还是源文本
    origin = get_origin(annotation)
    if origin is Annotated:  # 只有第一个参数是类型，其余是元数据
        return _scalar_type_names(get_args(annotation)[0])
    if origin is Union or origin is types.UnionType:  # 两种 Optional 写法都要认
        return frozenset().union(
            *[names for names in map(_scalar_type_names, get_args(annotation)) if names]
        )
    supertype = getattr(annotation, "__supertype__", None)  # NewType：按底层类型判定
    if supertype is not None:
        return _scalar_type_names(supertype)
    if origin is not None:  # list / dict / set / tuple / Callable……非集合以外的标度
        return frozenset()
    return frozenset({getattr(annotation, "__name__", "")})


def is_secret(field_name: str, annotation: object) -> bool:
    """这个字段是不是凭据（模板必须留空）。`annotation` 没有默认值，漏传就 TypeError。

    三条规则的方向各不相同，写反任一条都不报错：

    1. 注解含 `SecretStr` → **恒是凭据，与名字无关**。`SecretStr` 就是「这是密钥」的类型级
       声明，再要求名字命中 marker 只剩漏判：实测 `bailian_credential: SecretStr = SecretStr(...)`
       渲染成 `BAILIAN_CREDENTIAL=**********`——不泄密（pydantic 把 `str()` 掩了），但那是个
       **看起来合法**的默认值，照它启动后应用拿字面量 `**********` 去打上游，失败形状是上游 401
       而不是「配置缺失」，比空值更难归因。
    2. 其余名字命中 markers 的字段，还要**类型装得下密钥**才算。只看名字会误伤数值预算——
       `SECRET_MARKERS` 里的 `"token"` 命中 `CHUNK_MAX_TOKENS`，渲染成空值后 `int` 收空串报
       `int_parsing`，`cp .env.example .env` 之后应用直接起不来（本轮实测，四条 `chunk_*`
       里两条中招）。反过来只看类型会漏掉凭据本身：全仓凭据都是裸 `str`，与 `redis_url`、
       `s3_bucket` 同类型，类型分不出谁是凭据。
    3. 名字命中而注解不可解析 → 当作凭据。**假阴性是把密钥交出去，假阳性只是让人手填一行**，
       兜底只能取后者。
    """
    names = _scalar_type_names(annotation)
    if names is not None and _SECRET_STR_NAME in names:
        return True
    if not any(marker in field_name for marker in SECRET_MARKERS):
        return False
    return names is None or bool(names & _CREDENTIAL_TYPE_NAMES)


#: f-string 出来就能被 pydantic-settings 读回来的标量
_SCALAR_TYPES = (str, int, float, bool)


def _render_default(default: Any) -> str:
    """非标量默认值按 JSON 渲染，而不是按 Python repr。

    `f"{['a', 'b']}"` 得到 `['a', 'b']`——单引号不是 JSON，而 pydantic-settings 对复杂类型走
    `json.loads`，于是模板里这一行让 `.env` 解析失败。这与本轮在哨件（`PydanticUndefined`）和
    数值预算（`CHUNK_MAX_TOKENS=`）上修掉的是同一件事：模板的唯一用途是照它填完能起得来。
    `sort_keys=True` 是给 `dict` 默认值兜底——不排序的话模板内容会随进程哈希序漂移。
    """
    if isinstance(default, str):  # 含 StrEnum：它的 __str__ 就是 value
        return default
    if isinstance(default, _SCALAR_TYPES):
        return str(default)
    return json.dumps(default, ensure_ascii=False, sort_keys=True, default=str)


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
        # 取值走 pydantic 自己的 `get_default`，不直接读 `field.default` 再手工调工厂：
        # `Field(default_factory=...)` 的 `default` 是哨件而 `is_required()` 是 False，漏掉工厂
        # 就会渲染出 `KEY=PydanticUndefined`（一个合法字符串值，「有默认值」被静默当成「已填」）。
        # 而工厂本身有**两种**签名——`Callable[[], Any]` 与 `Callable[[dict], Any]`（后者按已校验
        # 的兄弟字段算默认值），自己调 `field.default_factory()` 对后者是 TypeError，且 mypy 直接
        # 报 call-arg。`validated_data={}` 是「冷启动、env 里什么都没填」那个语境下的正确答案，
        # 正是模板描述的那次启动。副作用要知情：渲染出的字面值进 env 文件后**优先级高于工厂**，
        # 于是「一参工厂」的派生逻辑被模板写死（留空更糟：`str` 收成 ""、`int` 直接拒）。
        default: Any = field.get_default(call_default_factory=True, validated_data={})
        # 判据是「有没有可用默认值」，不是「是不是必填」：pydantic v2 里必填字段的
        # `field.default` 是 `PydanticUndefined` 而不是 `...`，按 `...` 判会让
        # `KEY=PydanticUndefined` 进模板，而它作为一个合法 str 值通过校验——「必填」被静默
        # 翻成「已填了个假值」。
        if is_secret(name, field.annotation) or default is PydanticUndefined or default is None:
            lines.append(f"{key}=")
        else:
            lines.append(f"{key}={_render_default(default)}")

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    from kb.core.config import Settings

    sys.stdout.write(render(Settings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
