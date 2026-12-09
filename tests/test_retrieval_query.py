"""检索值对象：入参校验、可见性口径的唯一出口、结果的不可变性。

`RetrievalQuery` 是**用户输入进检索层的边界**，所以校验放在构造期：
一路带到 Milvus 才炸，报错就没有「这是请求不合法」这个形状。文本规整发生在
`create()`，`__post_init__` 只校验不写回——沿用 `domain/model_profile.py` 的同一分工，
两处都写会让「传进来的原文」与「实际查的词」在断言里长得一样。
"""

from __future__ import annotations

import dataclasses

import pytest

from kb.core.errors import PermissionDeniedError, ValidationError
from kb.db.models.enums import PrincipalType
from kb.services.retrieval.query import RankSource, RetrievalQuery, RetrievedChunk


def _query(**kwargs: object) -> RetrievalQuery:
    payload: dict[str, object] = {
        "text": "差旅报销",
        "vector": (0.1, 0.2, 0.3),
        "tenant_id": 7,
        "principal_refs": ("department:3", "user:7"),
    }
    payload.update(kwargs)
    return RetrievalQuery(**payload)  # type: ignore[arg-type]


def test_a_minimal_query_is_constructible() -> None:
    query = _query()

    assert query.text == "差旅报销"
    assert query.kb_ids == ()
    assert query.exclude_document_ids == ()
    assert query.is_sparse_only is False


def test_create_strips_the_text_and_rejects_blank() -> None:
    """`create()` 负责规整：前后空白的查询词进 BM25 与进 rerank 是两条不同结果。"""
    assert RetrievalQuery.create(text="  差旅报销  ", **_kwargs()).text == "差旅报销"

    with pytest.raises(ValidationError, match="查询"):
        RetrievalQuery.create(text="   ", **_kwargs())


def _kwargs() -> dict[str, object]:
    return {
        "vector": (0.1, 0.2, 0.3),
        "tenant_id": 7,
        "principal_refs": ("department:3",),
    }


def test_an_unstripped_text_is_rejected_at_construction() -> None:
    """直接构造带空白的查询也必须拒：否则 `create()` 成了唯一合法入口而没人写明。"""
    with pytest.raises(ValidationError, match="查询"):
        _query(text="  差旅报销")


def test_an_empty_principal_set_is_refused_not_turned_into_a_match_all() -> None:
    """空主体集在 `visibility_expression` 里会抛 ValueError；检索层必须**更早**、
    以 403 的形状拒掉：让主体集为空变成「不加主体条件」就是全库越权。
    """
    with pytest.raises(PermissionDeniedError) as caught:
        _query(principal_refs=())

    assert caught.value.http_status == 403
    assert "主体" in caught.value.message


def test_a_blank_principal_ref_is_refused_because_it_can_never_intersect() -> None:
    """`department: ` 这类脏串不会报错，只会让那条授权静默失效。"""
    with pytest.raises(PermissionDeniedError, match="主体"):
        _query(principal_refs=("department:3", "  "))


def test_a_principal_ref_that_cannot_be_parsed_is_refused_as_403() -> None:
    """`visibility_expression` 对脏串抛裸 ValueError → 500 internal_error，
    报错形状就成了「服务出错」而不是「这个身份不合法」。所以值对象先拒。

    两道闸：`acl.parse_principal_ref` 管类型前缀是不是已知枚举（`dept:3`），
    `filters.is_safe_principal_ref` 管标识部分的字符集。**后者与拼表达式那道是同一个函数**——
    此前这里写的是 `identity.isdigit()`，比白名单松，实测「`department:` 后跟全角一」过 403
    闸门、走到表达式处炸成裸 `ValueError` → 500，把排查指向 Milvus。
    「同一口径」只能由共用一个函数兑现，写两遍迟早分叉；下面那几个 Unicode 数字就是分叉的靶子。
    """
    for dirty in (
        "department:3 or 1=1",
        "dept:3",
        "everyone",
        "department:",
        "label:1;drop",
        "department:\uff11",  # 全角数字 1：isdigit() 为真，白名单不收
        "department:\u0663",  # 阿拉伯-印度数字 3，同上
        "department:\u00b2",  # 上标 2，isdigit() 也为真
        "department:\u2460",  # 带圈数字 1：isdigit() 实测同样为真，漏的不只是「数字形」那几类
    ):
        with pytest.raises(PermissionDeniedError, match="主体"):
            _query(principal_refs=(dirty,))


def test_everything_the_value_object_accepts_survives_the_expression_builder() -> None:
    """两个方向的探测器：上面那条拒脏串，这条防「拒太狠」。

    值对象若比 `filters._REF_PATTERN` 更严，合法的 `everyone:*` 之类会在构造期就被挡掉，
    表现是「有人永远查不到」——与漏过滤一样难查，所以成对写。
    """
    from kb.services.acl.principals import principal_ref
    from kb.vectorstore.filters import visibility_expression

    refs = tuple(
        principal_ref(kind, ref)
        for kind, ref in (
            (PrincipalType.EVERYONE, None),
            (PrincipalType.USER, 7),
            (PrincipalType.DEPARTMENT, 12),
            (PrincipalType.LABEL, 3),
        )
    )

    assert " and " in visibility_expression(_query(principal_refs=refs).to_visibility())


def test_tenant_id_must_be_positive() -> None:
    with pytest.raises(ValidationError, match="tenant"):
        _query(tenant_id=0)


@pytest.mark.parametrize("kb_ids", [(2, 1), (1, 1), (1, 2, 2)])
def test_kb_ids_must_be_strictly_ascending(kb_ids: tuple[int, ...]) -> None:
    """升序不是洁癖：它是「同一请求的两次构造产出同一表达式」的唯一保障。"""
    with pytest.raises(ValidationError, match="kb_ids"):
        _query(kb_ids=kb_ids)


def test_exclude_document_ids_follow_the_same_rule() -> None:
    with pytest.raises(ValidationError, match="exclude_document_ids"):
        _query(exclude_document_ids=(5, 4))
    assert _query(exclude_document_ids=(4, 5)).exclude_document_ids == (4, 5)


def test_a_non_finite_vector_component_is_rejected() -> None:
    """NaN 进 COSINE 不报错，只会让这一路的排序变成噪声。"""
    with pytest.raises(ValidationError, match="向量"):
        _query(vector=(float("nan"), 0.2))
    with pytest.raises(ValidationError, match="向量"):
        _query(vector=(float("inf"), 0.2))


def test_an_empty_vector_marks_the_query_sparse_only() -> None:
    """空向量是**合法**入参（稠密路不可用时的降级），但要留下可读的判定入口。"""
    assert _query(vector=()).is_sparse_only is True


def test_the_visibility_is_built_through_the_single_sanctioned_builder() -> None:
    """检索层不得自己拼 filter；这里断言拿到的就是 `ChunkVisibility`，
    且主体集经 `normalize_principals` 排序去重。
    """
    from kb.vectorstore.filters import ChunkVisibility, visibility_expression

    visibility = _query(principal_refs=("user:7", "department:3", "user:7")).to_visibility(
        embedding_model="emb-1"
    )

    assert isinstance(visibility, ChunkVisibility)
    assert visibility.tenant_id == 7
    assert visibility.principal_refs == ("department:3", "user:7")
    assert visibility.embedding_model == "emb-1"
    expr = visibility_expression(visibility)
    assert "tenant_id == 7" in expr
    assert "array_contains_any" in expr
    assert "is_active == true" in expr


def test_the_embedding_model_is_optional_and_means_do_not_filter_by_space() -> None:
    from kb.vectorstore.filters import visibility_expression

    visibility = _query().to_visibility()

    assert visibility.embedding_model is None
    assert "embedding_model" not in visibility_expression(visibility)


def test_a_hit_row_is_a_frozen_value_object_with_defaults() -> None:
    chunk = RetrievedChunk(chunk_id=41, text="差旅报销需提供发票原件")

    assert chunk.dense_rank is None
    assert chunk.sparse_rank is None
    assert chunk.source is RankSource.FUSED
    assert chunk.principals == ()
    with pytest.raises(dataclasses.FrozenInstanceError):
        chunk.text = "改过的"  # type: ignore[misc]


def test_a_chunk_hit_by_both_lists_keeps_both_ranks() -> None:
    """两路各自的 rank 必须分开留痕，否则「为什么它排第一」在事后无从判断。"""
    both = RetrievedChunk(chunk_id=1, text="甲", dense_rank=2, sparse_rank=1)

    assert (both.dense_rank, both.sparse_rank) == (2, 1)
