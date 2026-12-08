"""分块预算的值对象，以及「改了就得全库重切」的判定口径。

`ChunkConfig` 与 `ParseLimits` 同族：预算只有一处定义，分块层不 import `Settings`。
这里最贵的一条断言是 `test_the_recut_digest_ignores_the_display_fields`——它钉住
「只改一列显示口径」不许被当成「全库重切」的依据。反过来漏钉的代价是一笔看得见
但没人负责的重嵌账单。

字段与 digest 的关系由 `_RECUT_FIELDS` / `_DISPLAY_FIELDS` 两个登记元组决定，
而 `ChunkConfig.__post_init__` 要求每个字段都被登记且只登记一次——注释里的约定挡不住
「加了字段忘了分类」，构造期报错才挡得住。

另有一条跨字段的不变式：索引舒适区 `max_text_bytes` 不得高于 `Chunk.text` 的列容量红线
`CHUNK_TEXT_MAX_STORE_BYTES`。它撑的是「不可入库的块必然带 note」这条留痕承诺——两个数各自
合法、合起来却让 note 静默，是本文件里唯一不是「一个字段一个断言」的那类用例。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import fields, replace
from typing import Any

import pytest

from kb.core.config import Settings
from kb.services.chunking import config as config_module
from kb.services.chunking.config import (
    CHUNK_RULES_REVISION,
    CHUNK_TEXT_MAX_STORE_BYTES,
    MILVUS_TEXT_SAFE_BYTES,
    ChunkConfig,
)
from kb.services.chunking.tokens import ESTIMATOR_VERSION


def _config(**overrides: Any) -> ChunkConfig:
    """本模块**故意**喂错类型的字段（字符串当预算、空白当分隔符）。

    走 `**overrides: Any` 而不是直接 `ChunkConfig(**{field: value})`：后者让 mypy 拿
    `dict[str, object]` 去逐字段比对具名参数，报的是「测试在传非法类型」——那正是测试的内容，
    不是缺陷。与 `test_storage_config.py` 的 `_config` 同一写法。
    """
    return ChunkConfig(**overrides)


def _replaced(**overrides: Any) -> ChunkConfig:
    return replace(ChunkConfig(), **overrides)


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def test_defaults_are_the_documented_budgets() -> None:
    """默认数写死在这里，改动它等于改动全库的分块形状，必须是有意的。"""
    config = ChunkConfig()

    assert config.max_tokens == 512
    assert config.min_tokens == 80
    assert config.table_max_rows == 60
    assert config.max_text_bytes == 12_288
    assert config.embed_heading_prefix is True
    assert config.path_separator == " > "


@pytest.mark.parametrize("field", ["max_tokens", "min_tokens", "table_max_rows", "max_text_bytes"])
@pytest.mark.parametrize("value", [0, -1])
def test_non_positive_budgets_are_rejected(field: str, value: int) -> None:
    """0 预算会让贪心装箱要么死循环要么发射空块，两种都比报错糟。"""
    with pytest.raises(ValueError, match=field):
        _config(**{field: value})


def test_min_tokens_above_max_tokens_is_rejected() -> None:
    """min > max 时尾巴永远合不掉（或永远合并到超预算），而产出不看着奇怪。"""
    with pytest.raises(ValueError, match="min_tokens"):
        ChunkConfig(max_tokens=100, min_tokens=101)


def test_equal_min_and_max_tokens_is_allowed() -> None:
    """min == max 是「每块都装满到上限」的合法退化配置。"""
    assert ChunkConfig(max_tokens=100, min_tokens=100).min_tokens == 100


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_tokens", "512"),
        ("max_tokens", True),
        ("min_tokens", None),
        ("embed_heading_prefix", "yes"),
        ("path_separator", ""),
        ("path_separator", "   "),
    ],
)
def test_wrongly_typed_fields_are_rejected(field: str, value: object) -> None:
    """`path_separator` 为空白会让面包屑把两节粘成一行；布尔位收字符串会静默成真值。

    `True` 是 `int` 的子类实例，不收掉就等于允许 `max_tokens=True` 落成 1 token 的预算。
    """
    with pytest.raises(ValueError, match=field):
        _config(**{field: value})


def test_from_settings_reads_the_chunk_fields() -> None:
    """字段名对不上时必须立刻炸，不能静默回落到默认值。"""
    config = ChunkConfig.from_settings(
        _settings(chunk_max_tokens=300, chunk_min_tokens=40, chunk_table_max_rows=12)
    )

    assert config.max_tokens == 300
    assert config.min_tokens == 40
    assert config.table_max_rows == 12
    # 不进 env 的字段仍取值对象默认，两侧口径必须一致
    assert config.max_text_bytes == ChunkConfig().max_text_bytes


def test_settings_defaults_match_the_value_object_defaults() -> None:
    """两处默认值一旦分叉，「不带配置跑」和「带配置跑」就会给出不同的块。"""
    assert ChunkConfig.from_settings(_settings()) == ChunkConfig()


def test_the_settings_expose_only_the_four_behaviour_fields() -> None:
    """字节闸与分隔符不进 env：`.env` 不该变成第二套算法说明书。"""
    fields = set(Settings.model_fields)

    assert {"chunk_max_tokens", "chunk_min_tokens", "chunk_table_max_rows"} <= fields
    assert "chunk_max_text_bytes" not in fields
    assert "chunk_path_separator" not in fields


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_tokens", 511),
        ("min_tokens", 79),
        ("table_max_rows", 59),
        ("embed_heading_prefix", False),
    ],
)
def test_the_recut_digest_changes_when_a_recut_field_changes(field: str, value: object) -> None:
    """这四个字段改了块的内容就变，历史块必须被筛成需重切。"""
    baseline = ChunkConfig().digest()
    changed = _replaced(**{field: value}).digest()

    assert changed != baseline


@pytest.mark.parametrize(
    ("field", "value"),
    [("path_separator", " / "), ("max_text_bytes", 8_192), ("max_text_bytes", 65_535)],
)
def test_the_recut_digest_ignores_the_display_fields(field: str, value: object) -> None:
    """`path_separator` 只改一列、`max_text_bytes` 只决定要不要挂 note，都不该触发重切。

    漏了这条，调整一次面包屑样式就会被算成「全库重切 + 按 text_sha256 差异重嵌」，
    而实际进 embedding 的文本一个字没变。

    `max_text_bytes` 取 65_535 而不是任意大数：它同时是列容量红线的**合法上界**（见
    `test_the_comfort_zone_cannot_be_raised_past_the_column_capacity`），所以这条也顺带钉住
    「调满到红线仍然不触发重切」。越过红线的那个值在这里构造不出来，不是漏测。
    """
    assert _replaced(**{field: value}).digest() == ChunkConfig().digest()


@pytest.mark.parametrize("value", [65_536, 200_000])
def test_the_comfort_zone_cannot_be_raised_past_the_column_capacity(value: int) -> None:
    """`max_text_bytes` 是索引侧舒适区，不得配到 `Chunk.text` 的列容量红线之上。

    这不是「配置更严一点」的品味问题，而是留痕通道会不会失效：`engine._over_cap_notes` 只在
    `text_bytes > max_text_bytes` 时发 note，而「插不进去」是按 65535 判的。把舒适区抬到
    200_000，一块 70_000 字节的代码就**既不挂 note 又插不进 MySQL**——note 是唯一会被运维
    读的那一档，剩下一个 `summary()["not_storable"]` 计数没人看。

    反方向由 `test_raising_the_comfort_zone_to_the_column_capacity_is_allowed` 钉。
    """
    with pytest.raises(ValueError, match="max_text_bytes"):
        _config(max_text_bytes=value)


def test_raising_the_comfort_zone_to_the_column_capacity_is_allowed() -> None:
    """恰好等于红线必须放行：那只是把告警线与列宽齐平，仍满足「不可入库 ⇒ 有 note」。

    只测超限测不出比较符写反——写成 `>=` 会让满格配置直接构造不出来，而它是个合法配置。
    与 `tests/test_config.py::_CONSTRAINED_PAIRS` 成对写反方向用例是同一族口径。
    """
    assert _config(max_text_bytes=CHUNK_TEXT_MAX_STORE_BYTES).max_text_bytes == (
        CHUNK_TEXT_MAX_STORE_BYTES
    )


def test_the_default_comfort_zone_is_inside_the_column_capacity() -> None:
    """默认值自己也得满足那条不变式——否则「不带配置跑」当场就炸。"""
    assert MILVUS_TEXT_SAFE_BYTES < CHUNK_TEXT_MAX_STORE_BYTES
    assert ChunkConfig().max_text_bytes == MILVUS_TEXT_SAFE_BYTES


def test_the_digest_is_a_stable_sha256() -> None:
    digest = ChunkConfig().digest()

    assert digest == ChunkConfig().digest()
    assert len(digest) == 64
    assert re.fullmatch(r"[0-9a-f]{64}", digest)


def test_the_digest_bytes_are_unchanged_by_the_registry_refactor() -> None:
    """口径登记表引入前后，默认配置的 digest 必须逐字节相同。

    digest 一旦变，历史 `ingest_job.payload` 里记的值就与新的对不上，会被算成「全库需重切」。
    这一条把「重构不改口径」钉住：期望串是按 `k=v` 行的声明序手写的，不是调实现算出来的。
    """
    expected_lines = "\n".join(
        (
            f"rules={CHUNK_RULES_REVISION}",
            f"estimator={ESTIMATOR_VERSION}",
            "max_tokens=512",
            "min_tokens=80",
            "table_max_rows=60",
            "embed_heading_prefix=1",
        )
    )

    assert ChunkConfig().digest() == hashlib.sha256(expected_lines.encode("utf-8")).hexdigest()


def test_every_field_is_classified_once() -> None:
    """两个登记元组必须**不重不漏**地覆盖全部字段。

    漏登记 = 改它不改变 digest（静默漂移）；重复登记 = digest 里同一字段出现两行（假变更）。
    """
    declared = {member.name for member in fields(ChunkConfig)}
    registered = {*config_module._RECUT_FIELDS, *config_module._DISPLAY_FIELDS}

    assert registered == declared
    assert len(config_module._RECUT_FIELDS) + len(config_module._DISPLAY_FIELDS) == len(registered)


def test_a_double_registration_breaks_construction(monkeypatch: pytest.MonkeyPatch) -> None:
    """重复登记也拒。这一支排在「未登记」之前，是三个登记校验里唯一靠顺序取胜的。

    两个元组的**并集**仍然完整覆盖全部字段（把 `path_separator` 同时列进重切与显示），所以
    unclassified 是空的——命中的只能是重复分支。漏掉它，`digest()` 就会为同一字段拼出两行
    `k=v`：不改任何行为，但改一次该字段会让 digest 动两处，「谁改了它」从指纹反推不回来。
    """
    monkeypatch.setattr(
        config_module,
        "_RECUT_FIELDS",
        ("max_tokens", "min_tokens", "table_max_rows", "embed_heading_prefix", "path_separator"),
    )
    monkeypatch.setattr(config_module, "_DISPLAY_FIELDS", ("path_separator", "max_text_bytes"))

    with pytest.raises(ValueError, match="同一个字段出现了两次"):
        ChunkConfig()


def test_an_unregistered_field_breaks_construction(monkeypatch: pytest.MonkeyPatch) -> None:
    """登记表少一个字段时，构造就失败，而不是安静地把那个字段排除在重切闸外。"""
    monkeypatch.setattr(config_module, "_DISPLAY_FIELDS", ("max_text_bytes",))

    with pytest.raises(ValueError, match="未登记口径"):
        ChunkConfig()


def test_a_stale_registration_breaks_construction(monkeypatch: pytest.MonkeyPatch) -> None:
    """删了字段却忘了删登记：报错而不是留一个永远取不到的 `getattr`。

    仍把 `max_text_bytes` 留在登记表里：本条要命中的是 stale 分支，而检查顺序是先 unclassified
    后 stale——少留一个字段就先撞上「未登记」那条消息，测的就不是这一条了。
    """
    monkeypatch.setattr(
        config_module, "_DISPLAY_FIELDS", ("path_separator", "max_text_bytes", "ghost_option")
    )

    with pytest.raises(ValueError, match="已不存在"):
        ChunkConfig()


def test_the_digest_follows_the_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    """digest 的覆盖面由登记表决定，不是由手写的行列表决定。

    把 `path_separator` 临时登记成重切字段，它就该立刻影响 digest——否则说明 digest 里另有一份
    与登记表无关的字段清单，那才是真正会漂移的地方。
    """
    recut = (*config_module._RECUT_FIELDS, "path_separator")
    monkeypatch.setattr(config_module, "_RECUT_FIELDS", recut)
    monkeypatch.setattr(config_module, "_DISPLAY_FIELDS", ("max_text_bytes",))

    baseline = ChunkConfig().digest()

    assert _replaced(path_separator=" / ").digest() != baseline


def test_bumping_the_rules_revision_changes_every_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """规则修订号是重切闸的最后一道：改了算法又忘了抬号，digest 会骗人说不用重切。"""
    baseline = ChunkConfig().digest()

    monkeypatch.setattr(config_module, "CHUNK_RULES_REVISION", CHUNK_RULES_REVISION + 1)

    assert ChunkConfig().digest() != baseline


def test_config_is_immutable() -> None:
    from dataclasses import FrozenInstanceError

    config = ChunkConfig()

    with pytest.raises(FrozenInstanceError):
        config.max_tokens = 1  # type: ignore[misc]
