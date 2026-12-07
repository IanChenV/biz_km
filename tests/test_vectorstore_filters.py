"""表达式格式化与结果侧二次过滤。

表达式是字符串拼接，没有参数化保护；一旦有值能逃出白名单，改的就是过滤条件本身。
因此这里既测「正常拼出来的表达式」，也测「可疑输入一律抛错」。
"""

from __future__ import annotations

import pytest

from kb.vectorstore.filters import (
    ChunkVisibility,
    dropped_count,
    enforce_visibility,
    is_visible,
    visibility_expression,
)


def _vis(**kwargs: object) -> ChunkVisibility:
    payload: dict[str, object] = {
        "tenant_id": 7,
        "principal_refs": ("department:3", "user:9"),
    }
    payload.update(kwargs)
    return ChunkVisibility(**payload)  # type: ignore[arg-type]


def test_expression_always_carries_tenant_clause() -> None:
    """`everyone:*` 跨租户是同一个字符串，漏掉租户条件等于把公开文档给全网。"""
    expr = visibility_expression(_vis())

    assert "tenant_id == 7" in expr
    assert expr.count(" and ") >= 2


def test_expression_pins_active_and_principal_overlap() -> None:
    expr = visibility_expression(_vis())

    assert "is_active == true" in expr
    assert 'array_contains_any(principals, ["department:3", "user:9"])' in expr


def test_embedding_model_clause_prevents_cross_space_matching() -> None:
    """旧模型的向量不会报错，只会返回语义无关的「相似」结果。"""
    with_model = visibility_expression(_vis(embedding_model="text-embedding-v3"))
    without = visibility_expression(_vis())

    assert 'embedding_model == "text-embedding-v3"' in with_model
    assert "embedding_model" not in without


def test_kb_scope_and_document_exclusion() -> None:
    expr = visibility_expression(_vis(kb_ids=(1, 2), exclude_document_ids=(55,)))

    assert "kb_id in [1, 2]" in expr
    assert "document_id not in [55]" in expr


def test_empty_principal_set_refuses_to_build_an_expression() -> None:
    """空集合既不能变恒真（越权）也不能变恒假（查不到），只能报错。"""
    with pytest.raises(ValueError, match="为空"):
        visibility_expression(ChunkVisibility(tenant_id=7, principal_refs=()))


def test_build_normalizes_before_freezing() -> None:
    visibility = ChunkVisibility.build(tenant_id=7, principal_refs=["user:9", " department:3 "])

    assert visibility.principal_refs == ("department:3", "user:9")


def test_rejects_invalid_tenant_id() -> None:
    for bad in (0, -3):
        with pytest.raises(ValueError, match="tenant_id"):
            ChunkVisibility(tenant_id=bad, principal_refs=("user:9",))


@pytest.mark.parametrize(
    "ref",
    [
        'department:3" or tenant_id == 8',
        "department:3') or ('1'=='1",
        'department:3\\"',
        "principals == ['x']",
        "department:3 or 1==1",
        "",
        "notaref",
    ],
)
def test_suspicious_principal_refs_never_reach_the_expression(ref: str) -> None:
    visibility = ChunkVisibility(tenant_id=7, principal_refs=(ref,))

    with pytest.raises(ValueError, match="主体标识"):
        visibility_expression(visibility)


def test_model_names_with_unsafe_characters_are_rejected() -> None:
    visibility = _vis(embedding_model='m1" or 1==1')

    with pytest.raises(ValueError, match="模型名"):
        visibility_expression(visibility)


def test_secondary_filter_drops_rows_the_engine_should_have_hidden() -> None:
    """Milvus 侧行为不可全量本机验证，结果层必须自己再判一次。"""
    visibility = _vis()
    rows = [
        {"chunk_id": 1, "principals": ["department:3"]},
        {"chunk_id": 2, "principals": ["department:999"]},
        {"chunk_id": 3, "principals": []},
        {"chunk_id": 4},
        {"chunk_id": 5, "principals": None},
    ]

    kept = enforce_visibility(rows, visibility)

    assert [row["chunk_id"] for row in kept] == [1]
    assert dropped_count(rows, visibility) == 4


def test_is_visible_fails_closed_on_empty_allowed_set() -> None:
    assert is_visible(["department:3"], ChunkVisibility(tenant_id=7, principal_refs=())) is False


def test_secondary_filter_is_set_intersection_not_prefix_match() -> None:
    """`department:3` 不能让 `department:33` 命中。"""
    visibility = _vis(principal_refs=("department:3",))

    assert is_visible(["department:33"], visibility) is False
    assert is_visible(["department:3"], visibility) is True


def test_enforce_visibility_returns_new_tuple_without_touching_input() -> None:
    visibility = _vis()
    rows = [{"chunk_id": 1, "principals": ["department:3"]}]

    kept = enforce_visibility(rows, visibility)

    assert kept is not rows
    assert len(rows) == 1
