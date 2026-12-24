"""模板生成器：新增字段自动出现在模板中，且不带出任何凭据。"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, NewType, Optional

import pytest
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from kb.core.config import Settings
from kb.tools.env_example import is_secret, render


#: 形状探针用的枚举：仓库的枚举全是 `StrEnum`（`db/models/enums.py: StrValueEnum`），
#: 底层虽是 str，取值却是有限集合，不是凭据
class AppEnvLike(StrEnum):
    A = "a"


#: NewType 包 str：底层仍是字符串，漏判就会把真凭据写进模板
AccessToken = NewType("AccessToken", str)

#: 真凭据：模板里必须留空等人填
#:
#: 曾经这里是十个名字，含四枚 `wecom_*`（`corp_secret / contact_secret / callback_token /
#: callback_aes_key`）。三家 IM 整族作废后 `Settings` 不再声明它们，这四枚**留在清单里不会静默
#: 通过**——`test_real_credentials_stay_blank` 取 `Settings.model_fields[name]` 当场 `KeyError`
#: （2026-12-15 实跑量到，红话是四发 parametrized 失败而不是绿）。这条性质是刻意的：
#: 一份手工维护的凭据清单如果允许「名字已不存在也绿」，它就会慢慢攒出不存在的条目，
#: 而读的人以为那些键还在被保护。
_CREDENTIALS = (
    "mysql_password",
    "mysql_root_password",
    "s3_access_key",
    "s3_secret_key",
    "milvus_token",
    "dashscope_api_key",
)


def _values(template: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for line in template.splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            pairs[key.strip().lower()] = value
    return pairs


def test_render_covers_every_setting_field() -> None:
    template = render(Settings)

    for name in Settings.model_fields:
        assert f"{name.upper()}=" in template


def test_render_never_includes_credentials() -> None:
    """凡被判定为凭据的字段都必须留空，即便本机 `.env` 里已填值。

    这里不再硬编码三个前缀（那样只是 `_CREDENTIALS` 参数化用例的真子集，且新加凭据字段时
    两边都要人记得改），而是**遍历 `Settings` 的全部字段**：判据用生成器自己的 `is_secret`，
    所以「新增了一条凭据却忘了同时加进 `_CREDENTIALS`」也会被这条兜住。
    """
    rendered = _values(render(Settings))

    for name, field in Settings.model_fields.items():
        if is_secret(name, field.annotation):
            assert rendered[name] == "", f"{name} 被判成凭据，模板里却带了值"


def test_the_template_actually_boots_the_app() -> None:
    """模板的唯一用途是 `cp .env.example .env`，所以它必须**可加载**。

    这条是整组里唯一真能拦住事故的门禁：数值型字段一旦被误判成凭据而写成空值，
    `Settings()` 会在启动期直接 `int_parsing` 炸掉（`CHUNK_MAX_TOKENS=` → `Input should be
    a valid integer`），而「凭据位是空的」那类断言全绿。这里把模板逐行喂回 `Settings`，
    等价于一次冷启动。
    """
    settings = Settings(_env_file=None, **_values(render(Settings)))  # 不抛即通过

    assert settings.chunk_max_tokens == 512
    assert settings.llm_max_attempts >= 1


def test_the_template_loads_through_a_real_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """用户实际走的那条路是 `cp .env.example .env`，而它的解析与 initargs **不等价**。

    `Settings(_env_file=None, **values)` 把每个值当普通 initarg 交给 pydantic；真实 env 文件
    这条路对复杂类型走 `json.loads`、对空串走「Optional 收成 None」。两条路今天对纯标量字段
    恰好同解（`Settings` 现在全是标量），所以这条不是补一个空跑的断言，而是把「将来第一个
    集合型配置项进来时，检查究竟发生在哪条路径上」这件事提前钉死。
    """
    # pydantic-settings 的 os.environ 优先级高于 env 文件：不摘掉这两个键，断言测的就是
    # 开发机当前导出的值而不是模板
    monkeypatch.delenv("CHUNK_MAX_TOKENS", raising=False)
    monkeypatch.delenv("MYSQL_PASSWORD", raising=False)
    template = tmp_path / "generated.env"
    template.write_text(render(Settings), encoding="utf-8")

    settings = Settings(_env_file=template)  # 不抛即通过

    assert settings.chunk_max_tokens == 512
    assert settings.mysql_password == ""  # 凭据留空在真文件路径下也是空串，而不是 None


@pytest.mark.parametrize(
    "name",
    ["chunk_max_tokens", "chunk_min_tokens", "llm_first_token_timeout_seconds"],
)
def test_token_named_budgets_are_not_credentials(name: str) -> None:
    """名字里带 token 的**数值**字段是预算，不是密钥。

    `chunk_*_tokens` 是本轮（P3-1）新加进 `Settings` 的，正是被 `SECRET_MARKERS` 里的
    `"token"` 子串误伤的形状：它把 `CHUNK_MAX_TOKENS` 渲染成空值，用户照模板填 `.env`
    之后应用起不来。判据必须是类型而不只是名字——凭据是字符串，预算是数值。
    """
    assert not is_secret(name, Settings.model_fields[name].annotation)
    assert _values(render(Settings))[name] != ""


@pytest.mark.parametrize("name", _CREDENTIALS)
def test_real_credentials_stay_blank(name: str) -> None:
    annotation = Settings.model_fields[name].annotation
    assert is_secret(name, annotation), f"{name} 是凭据，不能被当成普通默认值写进模板"
    assert _values(render(Settings))[name] == ""


class _Shapes(BaseSettings):
    """生成器的形状探针。

    真实 `Settings` 现在恰好没有这些形态（凭据全是裸 `str`、没有 `default_factory`、没有集合型
    字段），所以模板对不对全靠巧合。这里放的每一种都是**将来一定会出现**且错了不报错的形状：
    必填、`SecretStr | None`、名字带 token 的数值/布尔、`Field(default_factory=...)`、
    名字不含 marker 的 `SecretStr`、集合型默认值。
    """

    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    required_plain: str
    optional_secret: SecretStr | None = None
    token_budget: int = 7
    token_flag: bool = True
    factory_backoff: float = Field(default_factory=lambda: 1.5)
    factory_origins: list[str] = Field(default_factory=list)
    upstream_credential: SecretStr = SecretStr("AKIA-real")
    agent_list: list[str] = ["a", "b"]
    #: 两参工厂（按已校验的兄弟字段算默认值）：`Callable[[dict], Any]` 与
    #: `Callable[[], Any]` 是 pydantic 允许的**两种**签名，自己 `factory()` 对前者是 TypeError。
    #: 真实 `Settings` 现在没有这种字段，所以只有探针能钉住「生成器不会在这里崩」。
    seed_host: str = "h-seed"
    data_aware_host: str = Field(
        default_factory=lambda data: str(data.get("seed_host", "h-fallback"))
    )


def test_required_fields_render_blank_instead_of_the_pydantic_sentinel() -> None:
    """pydantic v2 里必填与 `default_factory` 的 `field.default` 都是 `PydanticUndefined`。

    漏判的后果是模板里出现 `REQUIRED_PLAIN=PydanticUndefined`——一个合法的字符串值，于是
    「必填」被静默翻成「已经填了个假值」，比空值更难发现（空值至少会让 `int` 字段炸）。
    判据必须是哨件本身而不是 `field.is_required()`：`default_factory` 字段 `is_required()`
    是 False、`default` 同样是那个哨件，只挡必填就会漏掉它——实测渲染出
    `CORS_ORIGINS=PydanticUndefined`。而 `default_factory` 也不能一留空了之：留空只对
    标量安全，集合型在 DotEnv 源里会 `SettingsError: error parsing value`（实测），所以生成器
    提前调一次工厂、渲染它算出来的真值。
    """
    rendered = _values(render(_Shapes))

    assert "PydanticUndefined" not in render(_Shapes)
    assert rendered["required_plain"] == ""  # 真必填：留空等人填
    assert rendered["factory_backoff"] == "1.5"
    assert rendered["factory_origins"] == "[]"


def test_collection_defaults_render_as_json_not_python_repr(tmp_path: Path) -> None:
    """集合型默认值走 `json.dumps`，不走 `f"{...}"`。

    `f"{['a','b']}"` 得到 `['a', 'b']`，单引号不是 JSON；pydantic-settings 对复杂类型调
    `json.loads`，于是这一行让照模板填出的 `.env` 解析失败——与本轮在哨件和数值预算上修掉的
    是同一件事。
    """
    rendered = _values(render(_Shapes))

    assert rendered["agent_list"] == '["a", "b"]'
    # 回喂只能走真 env 文件那条路：集合型在 initargs 下是 `list_type` 报错（initarg 是 str，
    # pydantic 不做 JSON 解析），只有 DotEnv 源才会 json.loads。用 initargs 测这条会假失败。
    (tmp_path / "shapes.env").write_text(render(_Shapes), encoding="utf-8")

    settings = _Shapes(_env_file=tmp_path / "shapes.env")

    assert settings.agent_list == ["a", "b"]
    assert settings.factory_backoff == 1.5  # 哨件那一档留空后，float 收的是「未提供」而非垃圾值
    assert settings.factory_origins == []


def test_two_argument_default_factory_does_not_crash_the_generator(tmp_path: Path) -> None:
    """`default_factory` 有两种签名，另一那种收「已校验的兄弟字段」，生成器必须按签名调。

    自己写 `field.default_factory()` 在 `Callable[[dict], Any]` 上是 TypeError——`make env-example`
    整条失败，而不是产出一份略偏的模板。走 pydantic 的 `get_default(validated_data={})` 才两边都对，
    而 `{}` 表达的正是模板所描述的那次启动：env 里还没填任何东西。

    代价要说清，下面的断言钉的就是它：渲染出来的是冷启动算出的那个值，于是模板把这一行写死成
    `DATA_AWARE_HOST=h-fallback`，而加载时 env 文件的优先级高于工厂——派生逻辑被模板覆盖，
    改 `SEED_HOST` 不会带着它变。这是「每个字段都要出现在模板里」与「让工厂自己算」之间绕不开的
    取舍，且只对一参工厂成立（零参工厂渲染的就是唯一答案）。今天 `Settings` 里没有这种字段；
    真要加一个，得由人决定是把它从模板里豁免，还是接受派生失效，不能现场才发现。
    """
    rendered = _values(render(_Shapes))

    assert rendered["seed_host"] == "h-seed"
    assert rendered["data_aware_host"] == "h-fallback"

    # env 文件胜过工厂：这一条断的是「派生被覆盖」，不是「工厂跟着兄弟字段重算」
    (tmp_path / "factory.env").write_text(render(_Shapes), encoding="utf-8")
    loaded = _Shapes(_env_file=tmp_path / "factory.env")

    assert loaded.seed_host == "h-seed"
    assert loaded.data_aware_host == "h-fallback"


def test_secretstr_is_blank_even_without_a_marker_in_the_name() -> None:
    """`SecretStr` 本身就是「这是凭据」的类型级声明，不再要求名字命中 marker。

    漏判不会泄密（pydantic 把 `str()` 掩成 `**********`），但会把 `**********` 当成合法默认值
    写进入库的模板——照它启动后应用拿字面量去打上游，失败形状是上游 401，而不是「配置缺失」，
    比留空更难归因。
    """
    rendered = _values(render(_Shapes))

    assert rendered["upstream_credential"] == ""


def test_unknown_annotation_falls_closed_toward_blank() -> None:
    """名字已命中 marker 而注解不可解析时，宁可留空也不能把真值交出去。

    兜底方向只有一种是安全的：假阴性（判成普通配置）泄漏凭据，假阳性（判成凭据）只是让人
    在 `.env` 里多填一行。
    """
    assert is_secret("mysql_password", None) is True
    assert is_secret("s3_bucket", None) is False  # 名字没命中 marker，仍然正常渲染


def test_optional_secret_annotation_is_still_a_credential() -> None:
    """`str | None` / `SecretStr` 装得下密钥；只判 `annotation is str` 会在这里静默失效。"""
    assert is_secret("optional_secret", _Shapes.model_fields["optional_secret"].annotation)
    assert _values(render(_Shapes))["optional_secret"] == ""


@pytest.mark.parametrize("name", ["token_budget", "token_flag"])
def test_token_named_scalars_keep_their_defaults(name: str) -> None:
    assert not is_secret(name, _Shapes.model_fields[name].annotation)
    assert _values(render(_Shapes))[name] != ""


@pytest.mark.parametrize(
    ("name", "annotation", "expected"),
    [
        ("mysql_password", "str", True),
        ("mysql_password", "SecretStr", True),
        ("mysql_password", "int", False),
        ("chunk_max_tokens", "int", False),
    ],
)
def test_stringized_annotations_are_matched_by_name(
    name: str, annotation: str, expected: bool
) -> None:
    """注解被字符串化时（前向引用）也得判对，不能整条退化成「按名字乱猜」。

    `from __future__ import annotations` 之下，任何不经 pydantic 解析就直接拿到注解的调用点
    都会看见 `"str"` 这样的源文本。不认这条分支的后果不是崩，而是**判反**：真凭据被当成普通
    字符串带上默认值，数值预算被当成凭据清空——两个方向都静默。
    """
    assert is_secret(name, annotation) is expected


def test_main_writes_the_template_byte_for_byte(capsys: pytest.CaptureFixture[str]) -> None:
    """`make env-example` 契约的就是这条入口：`python -m kb.tools.env_example > 文件`。

    重定向拿到的就是 stdout 的原始字节，所以这里必须是 `sys.stdout.write` 而不是
    `print`——换成 `print` 会多出一个尾随空行，模板与 `render()` 的逐字节比对（下一条用例）
    当场分叉；而 Makefile 只在退出码为 0 时才 `mv`，所以退出码也要钉住。
    """
    from kb.tools.env_example import main

    assert main() == 0

    assert capsys.readouterr().out == render(Settings)


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [
        (str, True),
        (SecretStr, True),
        # 两种 Optional 写法都必须测：`get_origin(str | None)` 是 `types.UnionType`，
        # 而 `get_origin(Optional[str])` 是 `typing.Union`——只认一个就有一半形状漏判。
        # 因此这里刻意保留 `Optional[...]` 写法（UP045 想要它变 `X | None`，正是想删掉这一半）。
        (str | None, True),
        (Optional[str], True),  # noqa: UP045
        (Optional[int], False),  # noqa: UP045
        (Annotated[SecretStr, "别名"], True),
        (Annotated[int, "预算"], False),
        # 集合装的是配置项而不是密钥：算成凭据就是把「模板留空 → 应用起不来」换个类型再犯
        (list[str], False),
        (dict[str, str], False),
        (set[str], False),
        (tuple[str, ...], False),
        # Literal 的 get_args 是**取值**而非类型，递归进去会让 Literal["str","int"] 判成凭据
        (Literal["str", "int"], False),
        (AppEnvLike, False),
        (AppEnvLike.A, False),
        # NewType 包 str 仍是字符串，漏判的方向是凭据静默进模板
        (AccessToken, True),
    ],
)
def test_credential_container_is_precise_per_annotation(annotation: object, expected: bool) -> None:
    """判定要精确到「只有装得下密钥的标度类型才算凭据」，两个方向都不能错。

    假阳性（`list[str]`）的代价是模板留空、pydantic 解析复杂类型时炸；假阴性（`NewType`）的
    代价是把 `.env` 里的真凭据写进入库的模板。前者本轮已经踩过（`CHUNK_MAX_TOKENS`），
    后者更难发现——它不报错，只是把密钥交出去。
    """
    assert is_secret("some_secret_token", annotation) is expected


def test_is_secret_requires_the_annotation() -> None:
    """漏传注解必须是 TypeError，而不是静默返回 False。

    默认值 `annotation=None` 看起来无害（`None` 不是字符串型 → 不是凭据），实际是让
    `is_secret("mysql_password")` 变成恒 False 的调用形式：全仓凭据都会带着 `.env` 里的
    真值进模板，且 `make env-example` 不报任何异常。
    """
    with pytest.raises(TypeError):
        is_secret("mysql_password")  # type: ignore[call-arg]


def test_the_committed_template_matches_the_generator() -> None:
    """模板文件本身必须与 `render(Settings)` 逐字节相同——这一条才会拦住过期模板。

    其余用例都在验证生成器，所以「`Settings` 加了字段但没人重跑 `make env-example`」
    这种最常见的漂移是全绿的：本轮 `chunk_*` 四个字段进 `Settings` 之后，模板里的
    `CHUNK_MAX_TOKENS` 被渲染成空值，而所有既有断言都没红，因为没有人比对文件。
    `.env.example` 由 `make env-example` 生成、禁止手工维护，那么「它与代码一致」就是
    能被机器钉住的性质；不一致时唯一正确的动作是重跑那条命令。

    比较是机器无关的：`render` 取的是 `model_fields` 上声明的默认值，不经过 `.env`，
    所以本机填没填凭据都不会让这条断言假漂移。

    文件缺失是**失败**而不是 skip：模板已随仓库入库，「它不见了」正是这条用例要抓的事故，
    skip 掉就给门禁装了一个静默开关（同 `test_storage_rustfs.py` 那条「skip 得没有声音」的
    教训）。历史上它确实是 skip——那时 `chunk_*` 字段刚进 `Settings` 而模板还没进 git。
    """
    path = Path(__file__).resolve().parents[1] / ".env.example"

    assert path.exists(), ".env.example 未入库或缺失，执行 make env-example 后提交"
    assert path.read_text(encoding="utf-8") == render(Settings), (
        ".env.example 与 Settings 已漂移，请执行 make env-example 重新生成"
    )
