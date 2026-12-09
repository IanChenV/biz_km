"""`ingest_job.payload` 的两份拷贝：进列的要能改，进快照的要不能改（`workers/payload.py`）。

为什么要两份而不是一份 `dict(payload)`：

- **进列（`enqueue`）**：调用方手里那个 dict 之后还会被改。浅拷贝只把顶层隔开，
  `payload["ids"]` 仍然是**同一个 list 对象**——调用方 `append` 一下就改到了已入队那一行的
  内存副本，而 `queue.py` 的注释写的正是「之后再改它那个 dict 改不到这一行」。那句话此前
  只在深度 1 成立。
- **进快照（`claim`）**：给 handler 的东西必须**既能隔开又改不动**。只深拷贝不冻结的话，
  `job.payload["stage"] = "done"` 会「成功」然后被丢掉——JSON 列默认不带变更跟踪，那次写入
  既不会 UPDATE 到库里，也不会出现在下一次领取里。悄悄丢 handler 的中间结果比 TypeError 难查
  得多，所以逐层冻结：dict → `MappingProxyType`，list → `tuple`。

list 变 tuple 是有意的取舍：快照是**只读**的，元组才是它的自然形状；代价是 handler 拿到的
类型与写进 `enqueue` 时不完全一样，这一点在 `tests/test_workers_claim_mysql.py` 的往返用例里
写成字面断言，别让后来人以为是 JSON 规范化。
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

import pytest

from kb.workers.payload import copy_payload, freeze_payload


def test_a_nested_containers_are_not_shared_with_the_caller() -> None:
    """深拷贝的判据是「改调用方的内层容器，副本不动」，不是 `is not`。

    只比顶层 id 的话，浅拷贝也算通过——而浅拷贝恰恰是本轮修掉的那个形状。
    """
    source: dict[str, Any] = {"ids": [1, 2], "opts": {"sep": "/"}}
    copied = copy_payload(source)

    source["ids"].append(3)
    source["opts"]["sep"] = "::"
    assert copied == {"ids": [1, 2], "opts": {"sep": "/"}}


def test_the_column_copy_stays_plain_and_writable() -> None:
    """给 JSON 列的那一份必须是普通 dict/list：可写，且 `json.dumps` 直接认。

    冻结副本喂给列的话，handler 侧任何「读出来再写回去」的形状都会撞 `TypeError:
    mappingproxy objects are read-only`，而报错的位置离这里很远。
    """
    copied = copy_payload({"ids": (1, 2), "nested": {"a": 1}})

    assert type(copied) is dict
    assert type(copied["nested"]) is dict
    assert type(copied["ids"]) is list
    copied["extra"] = True
    assert copied["extra"] is True


def test_none_and_empty_payloads_both_become_an_empty_mapping() -> None:
    """`payload` 列 NOT NULL：None 与 `{}` 都要落成空映射，不能落成 None。"""
    assert copy_payload(None) == {}
    assert copy_payload({}) == {}
    assert dict(freeze_payload(None)) == {}
    assert dict(freeze_payload({})) == {}


def test_the_frozen_snapshot_freezes_every_depth() -> None:
    """逐层冻结：顶层、嵌套 dict、内层 list 都改不动。

    只挡顶层等于没挡——handler 想塞中间结果时写的就是 `job.payload["stage"] = ...`
    或 `job.payload["ids"].append(...)` 这种内层形状。
    """
    source: dict[str, Any] = {"opts": {"sep": "/"}, "ids": [1, 2]}
    frozen = freeze_payload(source)

    assert isinstance(frozen, MappingProxyType)
    with pytest.raises(TypeError):
        frozen["added"] = 1  # type: ignore[index]
    with pytest.raises(TypeError):
        frozen["opts"]["nested"] = 1  # type: ignore[index]
    with pytest.raises(AttributeError):
        frozen["ids"].append(3)  # type: ignore[attr-defined]
    assert frozen["ids"] == (1, 2)


def test_freezing_does_not_reach_back_into_the_source() -> None:
    """冻结视图**底下也是一份拷贝**：源被改动时快照不变。

    少了这一步，`MappingProxyType(source)` 只是「别人还能改、你看不见改动」的一层假窗户。
    """
    source: dict[str, Any] = {"ids": [1, 2]}
    frozen = freeze_payload(source)

    source["ids"].append(3)
    source["late"] = True
    assert tuple(frozen) == ("ids",)
    assert frozen["ids"] == (1, 2)


def test_scalars_survive_untouched() -> None:
    """数字、布尔、None、字符串原样保留，不做任何「顺手规范化」。

    `isinstance(True, int)` 为真，所以布尔尤其要盯：把它洗成 1 就丢了 handler 读到的类型。
    """
    source = {"s": "按节切", "i": 600, "f": 0.25, "b": True, "n": None}
    frozen = freeze_payload(source)
    copied = copy_payload(source)

    assert dict(frozen) == source
    assert copied == source
    assert isinstance(frozen["b"], bool)
    assert isinstance(copied["b"], bool)


def test_a_non_mapping_argument_is_refused_before_the_sqlalchemy_default() -> None:
    """给了非 Mapping 的东西要当场报错，而不是让 `json.dumps` 在 flush 时才炸。

    `payload` 的列形状是 JSON 对象；传 list 或字符串会让错误落到「MySQL 1525 / 类型不对」
    那一族，与本层「形状错误在触库前用 ValueError 说清」的口径不符。
    """
    with pytest.raises(ValueError, match="payload"):
        copy_payload(["not", "a", "mapping"])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="payload"):
        freeze_payload("not a mapping")  # type: ignore[arg-type]
