"""表达式格式化与结果侧二次过滤。

表达式是字符串拼接，没有参数化保护；一旦有值能逃出白名单，改的就是过滤条件本身。
因此这里既测「正常拼出来的表达式」，也测「可疑输入一律抛错」。

白名单判据本身是公开的 `is_safe_principal_ref`：检索层拿它判 403，`_quote_principal` 拿它决定
抛不抛裸 `ValueError`（→ 500）。两侧共用一个函数之后，「前一道闸比后一道松」就只剩一种复发方式
——有人把判据抄回调用点，所以 `test_the_shared_predicate_and_the_builder_never_disagree` 按等式钉。

文件末尾另有一条**跨层**用例（`test_every_ref_the_acl_layer_can_build_is_searchable_here`）：
它同时 import 这一层的白名单与 `services/acl/principals` 的拼串闸门，钉住「物化能写出的主体串
⊆ 检索能查到的主体串」。放在这里而不是 ACL 那份测试里，是因为这一条要证明的失效形态是
**索引写得进、表达式查不出**，故障点在存储层这一侧。
"""

from __future__ import annotations

import pytest

from kb.db.models.enums import PrincipalType
from kb.services.acl.principals import principal_ref
from kb.vectorstore.filters import (
    ChunkVisibility,
    dropped_count,
    enforce_visibility,
    is_safe_principal_ref,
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


#: 判据的靶子集合：`is_safe_principal_ref` 与 `_quote_principal` 必须逐条给出同一个答案。
_SHAPES = (
    "department:3",
    "everyone:*",
    " label:12 ",
    "department:",
    "notaref",
    'department:3" or tenant_id == 8',
    "department:\uff11",  # 全角数字 1
    "department:\u0663",  # 阿拉伯-印度数字 3
    "department:\u00b2",  # 上标 2
    "department:\u2460",  # 带圈数字 1
    "department:-1",
    "department:3.5",
)


@pytest.mark.parametrize("ref", _SHAPES)
def test_the_shared_predicate_and_the_builder_never_disagree(ref: str) -> None:
    """「前一道闸不比后一道松」是一条**等式**，不是一个注释。

    `retrieval/query.py` 拿 `is_safe_principal_ref` 判 403，`_quote_principal` 拿同一个函数
    决定是否抛裸 `ValueError`（→ 500）。两者一旦判得不一样，表现就是「一个不合法的身份串
    被报成服务内部错误」——而 403 与 500 的分界正是「该不该去查 Milvus」。
    本轮之前的分叉来自 `str.isdigit()`：它对全角与上标数字返回 True，白名单不收。

    这条同时是**探测器自身**的用例：`is_safe_principal_ref` 若被改成恒真（`return True`），
    上面那条拒脏串用例只覆盖 `_quote_principal` 一侧，而检索层的 403 会全部退化成 500。
    """
    quoted_cleanly = True
    try:
        visibility_expression(_vis(principal_refs=(ref,)))
    except ValueError:
        quoted_cleanly = False

    assert is_safe_principal_ref(ref) is quoted_cleanly


@pytest.mark.parametrize("ref", ["department:1", "user:2", "everyone:*", " label:7 "])
def test_the_shared_predicate_accepts_exactly_the_whitelist_shapes(ref: str) -> None:
    """反方向：判据不能比白名单严。收不下合法串的表现是「有人永远查不到」且不报错。"""
    assert is_safe_principal_ref(ref) is True


@pytest.mark.parametrize("identity", [1, 42, 10**18], ids=["first-id", "typical", "bigint-order"])
@pytest.mark.parametrize("kind", list(PrincipalType))
def test_every_ref_the_acl_layer_can_build_is_searchable_here(
    kind: PrincipalType, identity: int
) -> None:
    """两侧各有白名单，这条把它们焊在一起：`principal_ref` 产出的串必须进得了表达式。

    这不是顺手加的对称性测试，而是本轮收紧 `principal_ref` 的**唯一实证**。两个闸门分属两层
    （`services/acl/principals.py` 与这里的 `_REF_PATTERN`），各自改动都能让自己那侧的测试全绿；
    而**交集变小不会有任何一处报错**——物化写出 `label:finance`，查询侧永远只从整数列展开出
    `label:<数字>`，那批文档就此对所有人静默失踪。收紧之后「能产出的 ⊆ 能检索的」成立，
    但它依赖 `filters.py:29` 的 `[0-9*]` 恰好认下十进制，只能由一个同时 import 两侧的测试钉住。

    `10**18` 是 bigint id 的量级：`principal_ref` 不设位数上限（列宽才是上限），白名单只看字符集，
    两侧将来若有一侧「顺手加个位数校验」，这条会红而不是悄悄漏。
    """
    ref = principal_ref(kind) if kind is PrincipalType.EVERYONE else principal_ref(kind, identity)
    visibility = ChunkVisibility.build(tenant_id=7, principal_refs=(ref,))

    expr = visibility_expression(visibility)

    assert f'"{ref}"' in expr
    # 结果侧二次判定同样要认：表达式写对了而这里判丢，是同一篇文档查不到的另一条路径
    assert is_visible((ref,), visibility) is True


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
