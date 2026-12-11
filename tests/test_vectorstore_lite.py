"""真连 Milvus Lite 跑一遍集合行为。

这里断言的是「本机可证」的部分：建表、中文 BM25 召回、ARRAY 权限谓词、租户隔离、
按 filter 删除、只更新 principals 的 partial_update，以及按 document_id 读回**全部版本**的
权限版本（含 partial_update 写进去的那一列）。分析器用的就是 schema.py 里那份
`{"tokenizer": {"type": "jieba"}}`，不做替换——替成 standard 只会测出一条永远召不回
中文的假绿。jieba 已进 dev 依赖，缺包的机器整组跳过而不是给出假结论。

建集合走 `client.ensure_collection`，不再在 fixture 里重演一遍 pymilvus 调用：
之前测试只证明「声明本身自洽」，创建路径从来没被跑过。现在这条路径同时验证
`drift_issues` 与 `index_drift_issues` 对**真实 describe 输出**成立——替身测试给不了这个。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

import pytest

from kb.core.config import Settings
from kb.core.errors import ConflictError, ValidationError
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.vectorstore.filters import ChunkVisibility, enforce_visibility, visibility_expression

if TYPE_CHECKING:
    from pymilvus import MilvusClient

pytest.importorskip("milvus_lite")
# 没有 jieba 时 Lite 建集合会直接报错，跳过比让十条测试一起红更有信息量
pytest.importorskip("jieba", reason="Milvus Lite 的中文分词器需要 jieba")

COLLECTION = "kb_chunks"
DIM = 8


@pytest.fixture(scope="module")
def collection(tmp_path_factory: pytest.TempPathFactory) -> Iterator[MilvusClient]:
    """一个模块共用一份 Lite 库：建集合是秒级操作，逐例重建会把十个测试拖成半分钟。

    清空动作由 empty_collection 负责。路径故意选在「还不存在的子目录」下，
    顺带验证 open_client 会补建父目录（Lite 缺目录直接抛 ConnectionConfigException）。
    """
    root = tmp_path_factory.mktemp("milvus_lite")
    # 不传 embedding_dim：Settings 只接受真实模型的维度白名单，而这里要建的是 8 维测试集合
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        milvus_uri="",
        milvus_lite_path=str(root / "data" / "lite.db"),
    )
    client = vc.open_client(settings)
    assert vc.ensure_collection(client, collection=COLLECTION, dim=DIM) is True
    try:
        yield client
    finally:
        client.close()


def test_rerunning_ensure_collection_is_idempotent(collection: MilvusClient) -> None:
    """第二次启动必须走「已存在 + 无漂移」分支，否则每次进程重启都要重建索引。

    这也是漂移判定第一次对上真实 describe_collection 输出（而不是替身造的字典）。
    """
    assert vc.ensure_collection(collection, collection=COLLECTION, dim=DIM) is False
    assert vc.schema_drift_issues(collection, COLLECTION, dim=DIM) == ()
    assert vc.index_drift_issues(collection, COLLECTION) == ()


@pytest.fixture(autouse=True)
def empty_collection(collection: MilvusClient) -> None:
    collection.delete(collection_name=COLLECTION, filter="chunk_id >= 0")


def _row(
    chunk_id: int,
    *,
    tenant_id: int = 7,
    document_id: int = 11,
    version_id: int = 21,
    principals: tuple[str, ...] = ("department:3",),
    text: str = "差旅报销需提供发票原件",
) -> dict[str, object]:
    return {
        "chunk_id": chunk_id,
        "tenant_id": tenant_id,
        "kb_id": 1,
        "document_id": document_id,
        "version_id": version_id,
        "ordinal": chunk_id,
        "text": text,
        "dense": [0.1 * chunk_id] * DIM,
        "principals": list(principals),
        "is_active": True,
        "embedding_model": "m1",
        "text_sha256": "0" * 64,
        "acl_version": 1,
    }


def test_collection_description_matches_declared_fields(collection: MilvusClient) -> None:
    described = collection.describe_collection(COLLECTION)
    declared = set(vs.declared_field_names())

    assert {field["name"] for field in described["fields"]} == declared
    assert vs.drift_issues(described, dim=DIM) == ()


def test_upsert_is_idempotent_on_chunk_id(collection: MilvusClient) -> None:
    """同一 chunk_id 重写不产生第二行——insert 不去重，这里必须用 upsert。"""
    collection.upsert(COLLECTION, [_row(1)])
    collection.upsert(COLLECTION, [_row(1, text="改过的正文")])

    rows = collection.query(COLLECTION, filter="chunk_id == 1", output_fields=["text"])
    assert len(rows) == 1
    assert rows[0]["text"] == "改过的正文"


def test_acl_expression_hides_documents_the_user_cannot_see(collection: MilvusClient) -> None:
    rows = [
        _row(1, principals=("department:3",)),
        _row(2, document_id=12, principals=("department:99",)),
    ]
    collection.upsert(COLLECTION, rows)
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))
    )

    visible = collection.query(COLLECTION, filter=expr, output_fields=["chunk_id"])

    assert [row["chunk_id"] for row in visible] == [1]


def test_public_document_stays_inside_its_own_tenant(collection: MilvusClient) -> None:
    """两个租户都有 everyone:* 的行；少了租户子句，A 会命中 B 的公开文档。"""
    collection.upsert(
        COLLECTION,
        [
            _row(1, tenant_id=7, principals=("everyone:*",)),
            _row(2, tenant_id=8, principals=("everyone:*",)),
        ],
    )
    expr = visibility_expression(ChunkVisibility.build(tenant_id=7, principal_refs=("everyone:*",)))

    assert [row["chunk_id"] for row in collection.query(COLLECTION, filter=expr)] == [1]


def test_inactive_chunks_are_filtered_out(collection: MilvusClient) -> None:
    row = _row(1)
    row["is_active"] = False
    collection.upsert(COLLECTION, [row])
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))
    )

    assert collection.query(COLLECTION, filter=expr) == []


def test_stale_embedding_model_is_not_matched(collection: MilvusClient) -> None:
    collection.upsert(COLLECTION, [_row(1)])
    expr = visibility_expression(
        ChunkVisibility.build(
            tenant_id=7, principal_refs=("department:3",), embedding_model="other"
        )
    )

    assert collection.query(COLLECTION, filter=expr) == []


def test_delete_by_document_expression_removes_only_that_document(collection: MilvusClient) -> None:
    """删文档 / 收权都要按 document_id 批删，不能靠逐条主键。"""
    collection.upsert(COLLECTION, [_row(1), _row(2, document_id=12)])

    collection.delete(COLLECTION, filter="document_id == 11")

    assert [row["chunk_id"] for row in collection.query(COLLECTION, filter="chunk_id > 0")] == [2]


def test_partial_update_rewrites_principals_only(collection: MilvusClient) -> None:
    """权限重算只改 principals，不该把正文与向量一起重写一遍。

    auto_id=True 时 partial_update 会被拒，这条同时是「主键必须自带」的证据。
    """
    collection.upsert(COLLECTION, [_row(1, principals=("department:3",))])

    collection.upsert(COLLECTION, [{"chunk_id": 1, "principals": ["label:5"]}], partial_update=True)

    rows = collection.query(
        COLLECTION, filter="chunk_id == 1", output_fields=["principals", "text"]
    )
    assert rows[0]["principals"] == ["label:5"]
    assert rows[0]["text"] == "差旅报销需提供发票原件"


def test_hits_carry_principals_for_the_secondary_filter(collection: MilvusClient) -> None:
    """检索必须把 principals 带回来，否则结果侧二次判定没有依据。"""
    rows = [
        _row(1, principals=("department:3",)),
        _row(2, document_id=12, principals=("department:99",)),
    ]
    collection.upsert(COLLECTION, rows)
    visibility = ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))

    hits = collection.search(
        COLLECTION,
        data=[[0.1] * DIM],
        anns_field=vs.DENSE_FIELD,
        limit=5,
        filter=visibility_expression(visibility),
        output_fields=[vs.PRINCIPALS_FIELD],
    )
    rows = [dict(hit["entity"], chunk_id=hit["chunk_id"]) for hit in hits[0]]

    assert [row["chunk_id"] for row in enforce_visibility(rows, visibility)] == [1]


def test_hybrid_search_with_acl_expression_runs(collection: MilvusClient) -> None:
    """dense + BM25 双路 + RRF 是本项目的检索形状，建表口径必须支撑它。"""
    from pymilvus import AnnSearchRequest, RRFRanker

    collection.upsert(COLLECTION, [_row(1), _row(2, document_id=12, principals=("department:99",))])
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))
    )
    requests = [
        AnnSearchRequest(
            data=[[0.1] * DIM], anns_field=vs.DENSE_FIELD, param={}, limit=5, expr=expr
        ),
        AnnSearchRequest(
            data=["差旅报销"], anns_field=vs.SPARSE_FIELD, param={}, limit=5, expr=expr
        ),
    ]

    results = collection.hybrid_search(
        COLLECTION,
        reqs=requests,
        ranker=RRFRanker(60),
        limit=5,
        output_fields=[vs.PRINCIPALS_FIELD],
    )

    assert [hit["chunk_id"] for hit in results[0]] == [1]


def _sparse_hits(
    client: MilvusClient, query: str, *, expr: str | None = None
) -> list[dict[str, object]]:
    """走 BM25 一路。查询值是原始文本，分词由集合侧的分析器负责。"""
    hits = client.search(
        COLLECTION,
        data=[query],
        anns_field=vs.SPARSE_FIELD,
        search_params={"metric_type": "BM25"},
        limit=5,
        filter=expr or "",
        output_fields=[vs.TEXT_FIELD, vs.PRINCIPALS_FIELD],
    )
    return list(hits[0])


def test_chinese_bm25_recalls_the_matching_chunk(collection: MilvusClient) -> None:
    """jieba 生效的直接证据。

    换成 standard 分词时中文按字切，同样的查询返回空列表——即「索引建好了但永远
    召不回」，这条测试就是为了让那种静默失效变红。
    """
    collection.upsert(
        COLLECTION,
        [
            _row(1, text="差旅报销需要提供发票原件与行程单"),
            _row(2, document_id=12, text="服务器采购流程需要总经理审批"),
        ],
    )

    assert [hit["chunk_id"] for hit in _sparse_hits(collection, "差旅报销")] == [1]
    assert [hit["chunk_id"] for hit in _sparse_hits(collection, "总经理审批")] == [2]


def test_bm25_scores_arrive_best_first_and_negative(collection: MilvusClient) -> None:
    """Lite 把 BM25 分值取负返回，最好的一条排在最前。

    检索层如果按 distance 降序再排一次（COSINE 的直觉），稀疏结果会被整个倒过来。
    只认返回顺序，或者按 metric 归一化，不能笼统 sort(reverse=True)。
    """
    collection.upsert(
        COLLECTION,
        [
            _row(1, text="差旅报销需要提供发票原件与行程单"),
            _row(2, document_id=12, text="服务器采购流程需要总经理审批"),
            _row(3, document_id=13, text="发票遗失需由部门负责人书面确认后方可补报销"),
        ],
    )

    hits = _sparse_hits(collection, "发票")
    scores = [hit["distance"] for hit in hits]

    assert [hit["chunk_id"] for hit in hits] == [1, 3]
    assert all(score <= 0 for score in scores), f"预期 BM25 分值取负，收到 {scores}"
    assert scores == sorted(scores)


def test_acl_expression_applies_to_the_sparse_path(collection: MilvusClient) -> None:
    """越权面不只在稠密路：BM25 能命中的行同样必须过 ACL。

    3 号分块正文里也有「发票」，但主体是 department:9，对 department:3 的查询不可见。
    """
    collection.upsert(
        COLLECTION,
        [
            _row(1, principals=("department:3",), text="差旅报销需要提供发票原件与行程单"),
            _row(
                3,
                document_id=13,
                principals=("department:9",),
                text="发票遗失需由部门负责人书面确认",
            ),
        ],
    )
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))
    )

    assert [hit["chunk_id"] for hit in _sparse_hits(collection, "发票", expr=expr)] == [1]


def test_production_writer_round_trips_through_bm25(collection: MilvusClient) -> None:
    """走 ensure/upsert 这条生产路径写入的分块，中文召回与 ACL 过滤都成立。

    生产入口会重建 payload（principals 转列表、去掉 sparse），这里确认没有把
    BM25 函数的输入弄丢——只测声明层是测不出这一点的。
    """
    written = vc.upsert_chunks(
        collection,
        collection=COLLECTION,
        rows=[_row(1, text="差旅报销需要提供发票原件"), _row(2, text="服务器采购需总经理审批")],
        dim=DIM,
    )
    assert written == 2

    assert [hit["chunk_id"] for hit in _sparse_hits(collection, "差旅报销")] == [1]
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))
    )
    assert [row["chunk_id"] for row in collection.query(COLLECTION, filter=expr)] == [1, 2]


def test_writer_blocks_an_overlong_principal_lite_would_store(
    collection: MilvusClient,
) -> None:
    """Lite 实测把 210 字符的主体标识原样存回（不校验 ARRAY 元素 max_length）。

    服务端会截断或拒绝，两侧就此分叉。所以写入侧的宽度校验不是冗余，是唯一防线；
    这条测试同时钉住「Lite 确实不拦」与「我们确实拦」。
    """
    overlong = "department:" + "9" * 200

    collection.upsert(COLLECTION, [_row(1, principals=(overlong,))])
    stored = collection.query(
        COLLECTION, filter="chunk_id == 1", output_fields=[vs.PRINCIPALS_FIELD]
    )
    assert stored[0][vs.PRINCIPALS_FIELD] == [overlong]

    with pytest.raises(ValidationError, match="主体集合不合法"):
        vc.upsert_chunks(
            collection, collection=COLLECTION, rows=[_row(2, principals=(overlong,))], dim=DIM
        )


def test_writer_blocks_text_that_fits_lite_but_not_the_server(collection: MilvusClient) -> None:
    """Lite 按字符比对 max_length，服务端按字节：6000 个中文字符合法、18000 字节非法。"""
    text = "差" * 6_000
    assert len(text) < vs.TEXT_MAX_LENGTH

    with pytest.raises(ValidationError, match="字节"):
        vc.upsert_chunks(collection, collection=COLLECTION, rows=[_row(1, text=text)], dim=DIM)

    assert collection.query(COLLECTION, filter="chunk_id == 1") == []


def test_acl_rewrite_narrows_visibility_without_touching_text(collection: MilvusClient) -> None:
    """收权走生产入口：只改 principals，正文与向量保持原样，且立刻反映在过滤结果上。"""
    vc.upsert_chunks(
        collection, collection=COLLECTION, rows=[_row(1, principals=("department:3",))], dim=DIM
    )

    assert (
        vc.rewrite_chunk_principals(collection, collection=COLLECTION, updates={1: ["label:5"]})
        == 1
    )

    rows = collection.query(
        COLLECTION, filter="chunk_id == 1", output_fields=[vs.PRINCIPALS_FIELD, vs.TEXT_FIELD]
    )
    assert rows[0][vs.PRINCIPALS_FIELD] == ["label:5"]
    assert rows[0][vs.TEXT_FIELD] == "差旅报销需提供发票原件"
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))
    )
    assert collection.query(COLLECTION, filter=expr) == []


def test_delete_by_document_is_scoped_to_the_tenant(collection: MilvusClient) -> None:
    """租户条件写进删除表达式：错租户的删除必须删不掉东西，而不是「碰巧删对了」。"""
    vc.upsert_chunks(
        collection,
        collection=COLLECTION,
        rows=[_row(1), _row(2, tenant_id=8), _row(3, document_id=12)],
        dim=DIM,
    )

    assert (
        vc.delete_by_document(collection, collection=COLLECTION, tenant_id=8, document_id=11) == 1
    )
    assert [row["chunk_id"] for row in collection.query(COLLECTION, filter="chunk_id > 0")] == [
        1,
        3,
    ]

    # 跨租户的同一 document_id 删不动；1 与 3 都属租户 7，剩下的正是这两行
    assert (
        vc.delete_by_document(collection, collection=COLLECTION, tenant_id=9, document_id=12) == 0
    )
    assert vc.count_chunks(collection, collection=COLLECTION, tenant_id=7) == 2
    assert vc.count_chunks(collection, collection=COLLECTION, tenant_id=8) == 0


# --- 分批入索引 + partial update 翻列（P3-2 第二轮的写入形状） ------------------


#: 与 `services/acl/index_state.acl_version_of` 同量级的取值（60 位以内、远大于 0）
GOLDEN_ACL_VERSION = 588957721830972125


def _row_inactive(chunk_id: int, **overrides: object) -> dict[str, object]:
    row = _row(chunk_id, **overrides)  # type: ignore[arg-type]
    row["is_active"] = False
    return row


def test_read_indexed_rows_sees_the_version_it_was_asked_about(collection: MilvusClient) -> None:
    """租户 + 版本两个条件都要进谓词：同租户的另一个版本是回滚依据，不能混进来。"""
    vc.upsert_chunks(
        collection,
        collection=COLLECTION,
        rows=[_row_inactive(1), _row_inactive(2), _row_inactive(3, version_id=22)],
        dim=DIM,
    )

    rows = vc.read_indexed_rows(collection, collection=COLLECTION, tenant_id=7, version_id=21)

    assert sorted(row.chunk_id for row in rows) == [1, 2]
    assert {row.text_sha256 for row in rows} == {"0" * 64}
    assert {row.embedding_model for row in rows} == {"m1"}
    assert {row.is_active for row in rows} == {False}
    # acl_version 回得来是「权限变了要重写主体集」这条判定的唯一前提：
    # 这一列写进去却读不回来，等值比较就只能靠猜，而猜非零默认正好漏掉真变更
    assert {row.acl_version for row in rows} == {1}


def test_read_indexed_rows_sees_a_revoked_acl_version(collection: MilvusClient) -> None:
    """正文与向量都不动，只把主体集换掉：读回必须能看出这是另一批权限。

    这是「越权残留」那一档的形状：`text_sha256` 与 `embedding_model` 两个判据在这里
    完全相同，只有 `acl_version` 会动。少读这一列，编排就会判定整版可复用，
    而索引里的 principals 停在撤销之前。
    """
    revoked = _row_inactive(1)
    revoked["acl_version"] = GOLDEN_ACL_VERSION
    vc.upsert_chunks(collection, collection=COLLECTION, rows=[revoked], dim=DIM)

    rows = vc.read_indexed_rows(collection, collection=COLLECTION, tenant_id=7, version_id=21)

    assert rows[0].text_sha256 == "0" * 64
    assert rows[0].embedding_model == "m1"
    assert rows[0].acl_version == GOLDEN_ACL_VERSION


def test_read_indexed_rows_does_not_cross_tenants(collection: MilvusClient) -> None:
    vc.upsert_chunks(
        collection,
        collection=COLLECTION,
        rows=[_row_inactive(1), _row_inactive(2, tenant_id=8)],
        dim=DIM,
    )

    rows = vc.read_indexed_rows(collection, collection=COLLECTION, tenant_id=7, version_id=21)

    assert [row.chunk_id for row in rows] == [1]


def test_read_indexed_rows_reports_a_page_that_hit_the_ceiling(collection: MilvusClient) -> None:
    """limit 撞上回包条数就抛错，不猜「大概齐了」。

    这一条在 Lite 上能证是因为 Lite 认 limit；服务端的窗口口径仍未实测，
    所以它是「哨件按我们的计数生效」的证据，不是「服务端也会这样」的证据。
    """
    vc.upsert_chunks(
        collection, collection=COLLECTION, rows=[_row_inactive(1), _row_inactive(2)], dim=DIM
    )

    with pytest.raises(ConflictError, match="分页"):
        vc.read_indexed_rows(
            collection, collection=COLLECTION, tenant_id=7, version_id=21, page_limit=2
        )


# --- 按文档读权限版本（ACL 物化轮的读形状）------------------------------------


def test_read_indexed_acl_states_spans_every_version_of_the_document(
    collection: MilvusClient,
) -> None:
    """document 级谓词真的把**另一个版本**的行也读回来，替身证不了这件事。

    `IndexStub` 认这条 filter 是我们自己写的正则；Lite 在这里是唯一能说出「服务端确实按
    document_id 过滤，而不是把它当不认识的字段静默返回空」的一方。回包空在这条链上是
    最坏的失败形状——编排会汇报一次干净的 `NOTHING_INDEXED`，历史版本就此停在旧主体集。
    """
    history = _row_inactive(2, version_id=22)
    # `_row` 的构造器不收 acl_version（写死的 1 就是「未重写过」），换值只能建好后改这一列
    history["acl_version"] = GOLDEN_ACL_VERSION
    vc.upsert_chunks(
        collection,
        collection=COLLECTION,
        rows=[
            _row_inactive(1),
            history,
            _row_inactive(3, document_id=12),
            _row_inactive(4, tenant_id=8),
        ],
        dim=DIM,
    )

    states = vc.read_indexed_acl_states(
        collection, collection=COLLECTION, tenant_id=7, document_id=11
    )

    assert sorted(state.chunk_id for state in states) == [1, 2]
    # 两行的版本不同却各自读回自己的值：说明是逐行取值，不是整批共用一个数
    assert {state.chunk_id: state.acl_version for state in states} == {
        1: 1,
        2: GOLDEN_ACL_VERSION,
    }


def test_read_indexed_acl_states_reads_back_a_version_written_by_partial_update(
    collection: MilvusClient,
) -> None:
    """`partial_update` 只带 `{chunk_id, principals, acl_version}`，版本列必须真落住。

    这是权限同步成立与否的**唯一**可观测点：主体集是新的而版本没记上，下一轮读成
    「版本没动」，撤销就永久滞留，且没有任何一行看起来不对劲。替身里那一列是我们自己
    update 进去的，只有真引擎能证明服务端接受了这次 partial update。
    """
    vc.upsert_chunks(collection, collection=COLLECTION, rows=[_row_inactive(1)], dim=DIM)

    vc.rewrite_chunk_principals(
        collection,
        collection=COLLECTION,
        updates={1: ("department:3", "user:9")},
        acl_version=GOLDEN_ACL_VERSION,
    )

    states = vc.read_indexed_acl_states(
        collection, collection=COLLECTION, tenant_id=7, document_id=11
    )
    assert [state.acl_version for state in states] == [GOLDEN_ACL_VERSION]


def test_read_indexed_acl_states_reports_a_page_that_hit_the_ceiling(
    collection: MilvusClient,
) -> None:
    """截断哨件在真 Lite 上按我们传的 limit 生效（服务端窗口口径仍未实测）。

    这里漏刷的形状比 `read_indexed_rows` 更坏：漏读的行不进 updates，而它的
    `acl_version` 停在旧值，从此再没有人知道它被漏掉了。
    """
    vc.upsert_chunks(
        collection, collection=COLLECTION, rows=[_row_inactive(1), _row_inactive(2)], dim=DIM
    )

    with pytest.raises(ConflictError, match="分页"):
        vc.read_indexed_acl_states(
            collection, collection=COLLECTION, tenant_id=7, document_id=11, page_limit=2
        )


def test_read_indexed_acl_states_is_empty_before_the_document_was_indexed(
    collection: MilvusClient,
) -> None:
    """没 embed 过的文档就是零行——编排据此报 `NOTHING_INDEXED`，这里不能抛。"""
    vc.upsert_chunks(
        collection, collection=COLLECTION, rows=[_row_inactive(3, document_id=12)], dim=DIM
    )

    assert (
        vc.read_indexed_acl_states(collection, collection=COLLECTION, tenant_id=7, document_id=11)
        == ()
    )


# --- 对账用的窄读（多 principals 与 is_active 两列）----------------------------


def test_the_reconcile_read_matches_the_skip_read_row_for_row(
    collection: MilvusClient,
) -> None:
    """同谓词、同行数、同一批 `acl_version`——新窄读只允许多出字段，不允许多读或少读一行。

    这两条读路共用一份文档级谓词，但那份谓词是各自拼的字符串（`client.py` 明写「不抽公共
    函数」）。不并排跑一遍，谁也无法排除「对账那条把 document_id 拼错成了 version_id」——
    那个形状回包为空，而空在两侧的 diff 里是「索引没有行」，是一次**看起来成立**的误诊。
    """
    history = _row_inactive(2, version_id=22)
    history["acl_version"] = GOLDEN_ACL_VERSION
    vc.upsert_chunks(
        collection,
        collection=COLLECTION,
        rows=[
            _row_inactive(1),
            history,
            _row_inactive(3, document_id=12),
            _row_inactive(4, tenant_id=8),
        ],
        dim=DIM,
    )

    skip = vc.read_indexed_acl_states(
        collection, collection=COLLECTION, tenant_id=7, document_id=11
    )
    reconcile = vc.read_indexed_acl_principal_states(
        collection, collection=COLLECTION, tenant_id=7, document_id=11
    )

    assert sorted(state.chunk_id for state in skip) == [1, 2]
    assert sorted(state.chunk_id for state in reconcile) == [1, 2]
    assert {state.chunk_id: state.acl_version for state in skip} == {
        state.chunk_id: state.acl_version for state in reconcile
    }
    # 负对照：多出来的两列**真有人写进去了**，不是恒为默认值的装饰（回包缺列时读路径直接抛）
    assert {state.chunk_id: state.is_active for state in reconcile} == {1: False, 2: False}
    assert {state.principals for state in reconcile} == {("department:3",)}


def test_the_reconcile_read_sees_a_visibility_the_skip_read_cannot(
    collection: MilvusClient,
) -> None:
    """`partial_update` 翻的 `is_active` 必须读得回来。

    这条是 `mainline_lite` 第 3 条用例立过的鬼在索引层的落点：真相源说这行该停用而索引仍
    可见，是**越权残留**。旧窄读压根不取这一列，所以「对账看得见它」是这次新增读的全部理由
    ——这里若读不回 True/False 的区别，`stale_visibility` 就永远判不出来且不报错。
    """
    vc.upsert_chunks(
        collection, collection=COLLECTION, rows=[_row_inactive(1), _row_inactive(2)], dim=DIM
    )
    vc.activate_chunks(collection, collection=COLLECTION, tenant_id=7, version_id=21, chunk_ids=[2])

    states = vc.read_indexed_acl_principal_states(
        collection, collection=COLLECTION, tenant_id=7, document_id=11
    )

    assert {state.chunk_id: state.is_active for state in states} == {1: False, 2: True}


def test_the_reconcile_read_does_not_normalize_what_the_writer_stored(
    collection: MilvusClient,
) -> None:
    """绕过 `prepared_row` 直接写一批未规范化的数组：读侧必须原样交回。

    写侧去重排序（`_principals_payload`），读侧若再来一遍就对账而言是自证——「库里真有一批
    未规范化的行」正是要找的东西（那些行对按规范化串过滤的查询召不回，且不报错）。这里用
    重复项而不是空白项：`reconcile.py` 规则 5 的判据是 `len != len(set())`，被抹平的那一侧
    恰好是它唯一的证据。
    """
    row = dict(_row_inactive(1))
    row["principals"] = ["user:9", "user:9"]
    collection.upsert(collection_name=COLLECTION, data=[row])

    states = vc.read_indexed_acl_principal_states(
        collection, collection=COLLECTION, tenant_id=7, document_id=11
    )

    assert [state.principals for state in states] == [("user:9", "user:9")]
    # 负对照：走生产写路径的同一批主体回来是规范化的，差别只在读侧不做，不在读侧看不出
    vc.rewrite_chunk_principals(
        collection, collection=COLLECTION, updates={1: ("user:9", "user:9")}
    )
    assert [
        state.principals
        for state in vc.read_indexed_acl_principal_states(
            collection, collection=COLLECTION, tenant_id=7, document_id=11
        )
    ] == [("user:9",)]


def test_the_reconcile_read_reports_a_page_that_hit_the_ceiling(
    collection: MilvusClient,
) -> None:
    """截断哨件在这条读路上比在别处更硬：对账会把「没读到的行」直接 diff 成结论。

    同一个 limit 缺口的形状在 `read_indexed_acl_states` 只是「少刷几行」，在对账这里既可能被
    报成 `missing_row`（真相源有、索引「没有」）也可能被报成两侧一致——两侧都可能，且都不报错。
    """
    vc.upsert_chunks(
        collection, collection=COLLECTION, rows=[_row_inactive(1), _row_inactive(2)], dim=DIM
    )

    with pytest.raises(ConflictError, match="分页"):
        vc.read_indexed_acl_principal_states(
            collection, collection=COLLECTION, tenant_id=7, document_id=11, page_limit=2
        )


def test_the_reconcile_read_is_empty_before_the_document_was_indexed(
    collection: MilvusClient,
) -> None:
    """零行要回空元组，不能抛——「没 embed 过」由对账判成存疑，不是读路径的入参错误。"""
    vc.upsert_chunks(
        collection, collection=COLLECTION, rows=[_row_inactive(3, document_id=12)], dim=DIM
    )

    assert (
        vc.read_indexed_acl_principal_states(
            collection, collection=COLLECTION, tenant_id=7, document_id=11
        )
        == ()
    )


def test_activate_chunks_flips_only_the_flag(collection: MilvusClient) -> None:
    """整版放行只改可见性：正文、向量、主体集都得留在原样。

    这是「reused 行的向量不必重新算」的前提——翻列若把 dense 顶成空，
    索引里就留下一块能召回但算错距离的行。
    """
    vc.upsert_chunks(
        collection,
        collection=COLLECTION,
        rows=[_row_inactive(1, principals=("department:3",))],
        dim=DIM,
    )

    assert (
        vc.activate_chunks(
            collection, collection=COLLECTION, tenant_id=7, version_id=21, chunk_ids=[1]
        )
        == 1
    )

    stored = collection.query(
        COLLECTION,
        filter="chunk_id == 1",
        output_fields=[vs.TEXT_FIELD, vs.DENSE_FIELD, vs.PRINCIPALS_FIELD, "is_active"],
    )
    assert stored[0]["is_active"] is True
    assert stored[0][vs.TEXT_FIELD] == "差旅报销需提供发票原件"
    assert stored[0][vs.DENSE_FIELD] == pytest.approx([0.1] * DIM)
    assert stored[0][vs.PRINCIPALS_FIELD] == ["department:3"]


def test_activated_chunk_becomes_retrievable(collection: MilvusClient) -> None:
    """翻列必须立刻影响过滤结果，否则「分批入索引 + 最后放行」这条路没有意义。"""
    vc.upsert_chunks(
        collection,
        collection=COLLECTION,
        rows=[_row_inactive(1, text="差旅报销需要提供发票原件")],
        dim=DIM,
    )
    expr = visibility_expression(
        ChunkVisibility.build(tenant_id=7, principal_refs=("department:3",))
    )
    assert collection.query(COLLECTION, filter=expr) == []

    vc.activate_chunks(collection, collection=COLLECTION, tenant_id=7, version_id=21, chunk_ids=[1])

    assert [row["chunk_id"] for row in collection.query(COLLECTION, filter=expr)] == [1]
    assert [hit["chunk_id"] for hit in _sparse_hits(collection, "差旅报销", expr=expr)] == [1]


def test_activate_chunks_refuses_a_foreign_id_without_writing_anything(
    collection: MilvusClient,
) -> None:
    """partial_update 是按键写的，谓词拦不住它——回读归属是唯一防线。

    放行别人的行是越权；而给一个索引里不存在的 id 发 partial_update，
    最坏情形是造出一行没有向量的残缺记录，之后每次检索都带着它。
    """
    vc.upsert_chunks(
        collection,
        collection=COLLECTION,
        rows=[_row_inactive(1), _row_inactive(2, tenant_id=8)],
        dim=DIM,
    )

    with pytest.raises(ConflictError, match="chunk_id=9"):
        vc.activate_chunks(
            collection, collection=COLLECTION, tenant_id=7, version_id=21, chunk_ids=[1, 9]
        )

    assert collection.query(COLLECTION, filter="chunk_id == 9") == []
    assert [
        row["chunk_id"] for row in collection.query(COLLECTION, filter="is_active == true")
    ] == []


def test_activate_chunks_cannot_flip_another_tenants_row(collection: MilvusClient) -> None:
    """id 是全局主键，所以「碰巧存在」不构成放行理由；租户 8 的行必须留在不可见。"""
    vc.upsert_chunks(
        collection, collection=COLLECTION, rows=[_row_inactive(2, tenant_id=8)], dim=DIM
    )

    with pytest.raises(ConflictError, match="chunk_id=2"):
        vc.activate_chunks(
            collection, collection=COLLECTION, tenant_id=7, version_id=21, chunk_ids=[2]
        )

    stored = collection.query(COLLECTION, filter="chunk_id == 2", output_fields=["is_active"])
    assert stored[0]["is_active"] is False


def test_delete_chunk_ids_removes_only_the_named_rows(collection: MilvusClient) -> None:
    vc.upsert_chunks(
        collection,
        collection=COLLECTION,
        rows=[_row_inactive(1), _row_inactive(2), _row_inactive(3)],
        dim=DIM,
    )

    assert (
        vc.delete_chunk_ids(
            collection, collection=COLLECTION, tenant_id=7, version_id=21, chunk_ids=[1, 3]
        )
        == 2
    )

    assert [row["chunk_id"] for row in collection.query(COLLECTION, filter="chunk_id > 0")] == [2]


def test_delete_chunk_ids_leaves_another_versions_rows(collection: MilvusClient) -> None:
    """旧版本的 active 行是回滚依据：按 id 删不能顺手把它们带走。"""
    vc.upsert_chunks(
        collection,
        collection=COLLECTION,
        rows=[_row(1, version_id=21), _row(2, version_id=22)],
        dim=DIM,
    )

    assert (
        vc.delete_chunk_ids(
            collection, collection=COLLECTION, tenant_id=7, version_id=21, chunk_ids=[1, 2]
        )
        == 1
    )

    assert [row["chunk_id"] for row in collection.query(COLLECTION, filter="chunk_id > 0")] == [2]


def test_search_needs_the_collection_loaded(collection: MilvusClient) -> None:
    """released 状态下的检索报错发生在查询链路上，服务端重启后就会停在这个状态。"""
    vc.upsert_chunks(collection, collection=COLLECTION, rows=[_row(1)], dim=DIM)
    collection.release_collection(COLLECTION)

    with pytest.raises(Exception, match="call load"):
        collection.search(
            COLLECTION, data=[[0.1] * DIM], anns_field=vs.DENSE_FIELD, limit=3, output_fields=[]
        )

    vc.ensure_loaded(collection, collection=COLLECTION)

    hits = collection.search(
        COLLECTION, data=[[0.1] * DIM], anns_field=vs.DENSE_FIELD, limit=3, output_fields=[]
    )
    assert [hit["chunk_id"] for hit in hits[0]] == [1]
