"""双路召回的调用面与返回形状。

这里钉的是四条实测口径，都不在桩件里凭空成立：

1. **一致性**：每次检索都必须显式带 `consistency_level="Strong"`。撤销 `is_active` 后
   用默认一致性紧接着检索，服务端会读回整行旧快照（实测 Bounded 下连读 21 次、窗口约
   0.2s），而第二层 `is_visible()` 读的是那一行自带的 principals，挡不住。
2. **主键位置**：hit 的主键挂在字段名 `chunk_id` 下、在**顶层**，没有 `id` 别名；
   `output_fields` 不含主键时它照样返回（实测 entity 里只有请求的列）。
3. **顺序语义**：rank 取到达序号，不按 distance 重排（BM25 在 Lite 侧取负返回）。
4. **ACL 无法绕过**：可见性表达式由函数内部构造，签名里不存在「传表达式」的入口。
"""

from __future__ import annotations

import inspect

import pytest

from kb.services.retrieval import search as sr
from kb.services.retrieval.config import CONSISTENCY_LEVEL, RetrievalConfig
from kb.services.retrieval.errors import IndexShapeError, RetrievalUnavailableError
from kb.vectorstore import schema as vs
from kb.vectorstore.filters import ChunkVisibility, visibility_expression

TEXT = "差旅报销需提供发票原件"


def _visibility(**kwargs: object) -> ChunkVisibility:
    payload: dict[str, object] = {"tenant_id": 7, "principal_refs": ("department:3",)}
    payload.update(kwargs)
    return ChunkVisibility.build(**payload)  # type: ignore[arg-type]


def _hit(chunk_id: int, *, distance: float = 0.9, **entity: object) -> dict[str, object]:
    """按实测形状造 hit：主键在顶层，entity 里只有请求过的列。"""
    row: dict[str, object] = {
        "chunk_id": chunk_id,
        "distance": distance,
        "entity": {
            vs.TEXT_FIELD: f"正文{chunk_id}",
            vs.PRINCIPALS_FIELD: ["department:3"],
            "text_sha256": (format(chunk_id, "x") * 64)[:64],
            "document_id": 11,
            "version_id": 21,
            "ordinal": chunk_id,
            **entity,
        },
    }
    return row


class _StubClient:
    """只记录 kwargs 的替身。返回值按 calls 顺序发放，便于断言「先稠密后稀疏」。

    `MilvusClient.search` 返回的是**每条查询一组**的嵌套列表（实测 `hits[0]` 才是 hit
    列表），替身必须同形；返回扁平列表会让实现「在桩件上绿、在真库上报错」。
    """

    def __init__(self, responses: list[list[dict[str, object]]]) -> None:
        self.responses = responses
        self.calls: list[dict[str, object]] = []

    def search(self, **kwargs: object) -> list[list[dict[str, object]]]:
        self.calls.append(kwargs)
        return [self.responses[len(self.calls) - 1]]


def test_the_consistency_level_is_strong_and_is_the_one_the_server_honours() -> None:
    """拼错的取值不会静默降级：pymilvus 在客户端层就 `InvalidConsistencyLevel`
    （`client/types.py: get_consistency_level`），Strong 会把 guarantee_timestamp 置 0
    （`client/ts_utils.py: construct_guarantee_ts`）让服务端取最新 ts。
    """
    assert CONSISTENCY_LEVEL == "Strong"


def test_both_paths_send_the_strong_consistency_level() -> None:
    client = _StubClient([[_hit(1)], [_hit(2)]])

    sr.dense_candidates(
        client, collection="c", vector=(0.1, 0.2), visibility=_visibility(), limit=8, ef_search=16
    )  # type: ignore[arg-type]
    sr.sparse_candidates(client, collection="c", text="差旅", visibility=_visibility(), limit=8)  # type: ignore[arg-type]

    assert [call["consistency_level"] for call in client.calls] == [
        CONSISTENCY_LEVEL,
        CONSISTENCY_LEVEL,
    ]


def test_the_acl_expression_is_built_inside_and_cannot_be_replaced() -> None:
    """签名里没有 expression/filter 参数：调用点不可能传一个「漏了主体条件」的表达式。"""
    params = set(inspect.signature(sr.dense_candidates).parameters) | set(
        inspect.signature(sr.sparse_candidates).parameters
    )

    assert not {"filter", "expr", "expression", "filters"} & params
    assert "visibility" in params


def test_the_visibility_expression_is_what_actually_goes_over_the_wire() -> None:
    visibility = _visibility(kb_ids=(3,), embedding_model="emb-1")
    expected = visibility_expression(visibility)
    client = _StubClient([[], []])

    sr.dense_candidates(
        client, collection="c", vector=(0.1,), visibility=visibility, limit=8, ef_search=16
    )  # type: ignore[arg-type]
    sr.sparse_candidates(client, collection="c", text="差旅", visibility=visibility, limit=8)  # type: ignore[arg-type]

    assert [call["filter"] for call in client.calls] == [expected, expected]
    assert "kb_id in [3]" in expected


def test_the_two_paths_target_their_own_fields_and_metrics() -> None:
    client = _StubClient([[], []])

    sr.dense_candidates(
        client, collection="c", vector=(0.1, 0.2), visibility=_visibility(), limit=8, ef_search=64
    )  # type: ignore[arg-type]
    sr.sparse_candidates(client, collection="c", text="差旅", visibility=_visibility(), limit=8)  # type: ignore[arg-type]

    dense, sparse = client.calls
    assert dense["anns_field"] == vs.DENSE_FIELD
    assert dense["search_params"] == {"metric_type": "COSINE", "params": {"ef": 64}}
    assert dense["data"] == [[0.1, 0.2]]
    assert sparse["anns_field"] == vs.SPARSE_FIELD
    # 查询值是原始文本，分词交给集合侧的 jieba 分析器——检索层不自己切词
    assert sparse["data"] == ["差旅"]
    assert sparse["search_params"] == {"metric_type": "BM25"}


def test_the_limit_is_the_candidate_width_on_both_paths() -> None:
    client = _StubClient([[], []])

    sr.dense_candidates(
        client, collection="c", vector=(0.1,), visibility=_visibility(), limit=50, ef_search=64
    )  # type: ignore[arg-type]
    sr.sparse_candidates(client, collection="c", text="差旅", visibility=_visibility(), limit=50)  # type: ignore[arg-type]

    assert [call["limit"] for call in client.calls] == [50, 50]


def test_the_requested_output_fields_are_all_declared_in_the_schema() -> None:
    """漂移探测器：请求了 schema 里没有的列，服务端会在查询期报错而不是在建集合时。"""
    declared = set(vs.declared_field_names())

    requested = set(sr.retrieval_output_fields())

    assert requested <= declared, f"检索请求了未声明的列：{requested - declared}"
    assert {vs.TEXT_FIELD, vs.PRINCIPALS_FIELD, "text_sha256"} <= requested
    # 向量列不该被要回来：一条 1024 维的 float 是引用用不上的最大一坨负载
    assert vs.DENSE_FIELD not in requested
    assert vs.SPARSE_FIELD not in requested


def test_ranks_follow_arrival_order_even_when_distances_say_otherwise() -> None:
    """稀疏路的 distance 是**升序的负数**（实测 -0.4921 优于 -0.4312）；
    按 distance 降序重排会把整条 BM25 路倒过来。所以序号只来自位置。
    """
    client = _StubClient(
        [
            [
                _hit(1, distance=-0.4921),
                _hit(3, distance=-0.4312),
                _hit(9, distance=-0.1000),
            ]
        ]
    )

    outcome = sr.sparse_candidates(
        client, collection="c", text="发票", visibility=_visibility(), limit=8
    )  # type: ignore[arg-type]

    assert [(chunk.chunk_id, chunk.sparse_rank) for chunk in outcome.candidates] == [
        (1, 1),
        (3, 2),
        (9, 3),
    ]


def test_the_primary_key_is_read_from_the_hit_itself_not_from_the_entity() -> None:
    """实测：`output_fields` 不含主键时 entity 里也没有它，但顶层的 `chunk_id` 照样在。
    按 `hit["id"]` 取会 KeyError，按 `entity["chunk_id"]` 取会拿不到——两种写法都错过。
    """
    client = _StubClient([[_hit(7)]])

    outcome = sr.dense_candidates(
        client, collection="c", vector=(0.1,), visibility=_visibility(), limit=8, ef_search=16
    )  # type: ignore[arg-type]

    assert outcome.candidates[0].chunk_id == 7


def test_an_id_alias_is_ignored_because_the_index_does_not_produce_one() -> None:
    client = _StubClient([[{"id": 999, "chunk_id": 7, "distance": 1.0, "entity": {}}]])
    hit = client.responses[0][0]
    hit["entity"] = {
        vs.TEXT_FIELD: TEXT,
        vs.PRINCIPALS_FIELD: ["department:3"],
        "text_sha256": "0" * 64,
    }

    outcome = sr.dense_candidates(
        client, collection="c", vector=(0.1,), visibility=_visibility(), limit=8, ef_search=16
    )  # type: ignore[arg-type]

    assert outcome.candidates[0].chunk_id == 7, "主键必须取 chunk_id，不能信 id"


def test_a_hit_without_a_primary_key_is_a_shape_error_not_a_silent_skip() -> None:
    """缺主键的行无法溯源，静默跳过会让「少了一条」变成永远查不到的谜。"""
    broken = {"distance": 1.0, "entity": {vs.TEXT_FIELD: TEXT, vs.PRINCIPALS_FIELD: []}}
    client = _StubClient([[broken]])

    with pytest.raises(IndexShapeError, match="chunk_id"):
        sr.dense_candidates(
            client, collection="c", vector=(0.1,), visibility=_visibility(), limit=8, ef_search=16
        )  # type: ignore[arg-type]


def test_a_flat_response_is_a_shape_error_not_an_empty_result() -> None:
    """只发了一条查询却收到两组结果，或返回根本不是「每条查询一组」的嵌套结构，
    都说明客户端与本层的理解错开了。静默取第一组会让一半命中凭空消失。
    """

    class _Flat:
        def search(self, **_kwargs: object) -> object:
            return [{"chunk_id": 1, "distance": 1.0, "entity": {}}]

    with pytest.raises(IndexShapeError, match="每组"):
        sr.dense_candidates(
            _Flat(), collection="c", vector=(0.1,), visibility=_visibility(), limit=8, ef_search=16
        )  # type: ignore[arg-type]


def test_a_hit_without_text_or_digest_is_rejected_as_a_shape_error() -> None:
    client = _StubClient([[{"chunk_id": 1, "distance": 1.0, "entity": {}}]])

    with pytest.raises(IndexShapeError):
        sr.dense_candidates(
            client, collection="c", vector=(0.1,), visibility=_visibility(), limit=8, ef_search=16
        )  # type: ignore[arg-type]


def test_the_secondary_acl_pass_drops_rows_the_expression_missed_and_counts_them() -> None:
    """服务端 filter 之外的第二道：行里带了 principals，就在结果侧再判一次（fail-closed）。"""
    visible = _hit(1)
    hidden = {
        "chunk_id": 2,
        "distance": 0.8,
        "entity": {
            vs.TEXT_FIELD: "越权正文",
            vs.PRINCIPALS_FIELD: ["department:99"],
            "text_sha256": "2" * 64,
        },
    }
    client = _StubClient([[visible, hidden]])

    outcome = sr.sparse_candidates(
        client, collection="c", text="差旅", visibility=_visibility(), limit=8
    )  # type: ignore[arg-type]

    assert [chunk.chunk_id for chunk in outcome.candidates] == [1]
    assert outcome.dropped == 1


def test_a_row_without_principals_is_dropped_rather_than_treated_as_public() -> None:
    """缺 principals 即「无法判定」，判定不了的行一律不发。"""
    no_principals = {
        "chunk_id": 5,
        "distance": 0.5,
        "entity": {vs.TEXT_FIELD: TEXT, "text_sha256": "5" * 64},
    }
    client = _StubClient([[no_principals]])

    outcome = sr.sparse_candidates(
        client, collection="c", text="差旅", visibility=_visibility(), limit=8
    )  # type: ignore[arg-type]

    assert outcome.candidates == ()
    assert outcome.dropped == 1


def test_ranks_survive_the_acl_pass_without_renumbering() -> None:
    """被滤掉的行留下的空位要保留：rank 是「索引认为它多好」的证据，重编号就是篡改。"""
    client = _StubClient(
        [
            [
                _hit(1),
                {
                    "chunk_id": 2,
                    "distance": 0.5,
                    "entity": {
                        vs.TEXT_FIELD: "越权",
                        vs.PRINCIPALS_FIELD: ["department:99"],
                        "text_sha256": "2" * 64,
                    },
                },
                _hit(3),
            ]
        ]
    )

    outcome = sr.sparse_candidates(
        client, collection="c", text="差旅", visibility=_visibility(), limit=8
    )  # type: ignore[arg-type]

    assert [(chunk.chunk_id, chunk.sparse_rank) for chunk in outcome.candidates] == [(1, 1), (3, 3)]


def test_an_index_failure_becomes_an_app_error_instead_of_a_500() -> None:
    """released 状态下的检索在服务端/ Lite 都会报错（实测 match="call load"）；
    裸异常会变成 internal_error，看不出「是索引没就绪」。
    """
    from pymilvus.exceptions import MilvusException

    class _Boom:
        def search(self, **_kwargs: object) -> list[dict[str, object]]:
            raise MilvusException(code=101, message="collection not loaded, please call load first")

    with pytest.raises(RetrievalUnavailableError) as caught:
        sr.dense_candidates(
            _Boom(), collection="c", vector=(0.1,), visibility=_visibility(), limit=8, ef_search=16
        )  # type: ignore[arg-type]

    assert caught.value.http_status == 502
    assert "load" in str(caught.value.detail)


def test_a_programming_error_is_not_masked_as_an_upstream_failure() -> None:
    """只把索引侧异常翻译成 AppError。自己写错的 TypeError 必须照常冒出来，
    否则本层的 bug 会被披上「Milvus 挂了」的外衣。
    """

    class _Broken:
        def search(self, **_kwargs: object) -> list[dict[str, object]]:
            raise TypeError("no attribute 'spase'")

    with pytest.raises(TypeError):
        sr.dense_candidates(
            _Broken(),
            collection="c",
            vector=(0.1,),
            visibility=_visibility(),
            limit=8,
            ef_search=16,
        )  # type: ignore[arg-type]


def test_an_empty_vector_never_reaches_the_index() -> None:
    """空向量走的是「只发稀疏路」的降级分支，不该在这里发出一条无意义的 RPC。"""
    client = _StubClient([[]])

    with pytest.raises(IndexShapeError, match="向量"):
        sr.dense_candidates(
            client, collection="c", vector=(), visibility=_visibility(), limit=8, ef_search=16
        )  # type: ignore[arg-type]

    assert client.calls == []


def test_the_collection_name_is_passed_through() -> None:
    cfg = RetrievalConfig.from_settings(_SettingsLike())  # type: ignore[arg-type]
    client = _StubClient([[]])

    sr.sparse_candidates(
        client, collection=cfg.collection, text="差旅", visibility=_visibility(), limit=8
    )  # type: ignore[arg-type]

    assert client.calls[0]["collection_name"] == cfg.collection


class _SettingsLike:
    milvus_collection = "kb_chunks_live"
    embedding_model = "emb-1"
    embedding_dim = 512
