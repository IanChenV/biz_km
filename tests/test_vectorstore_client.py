"""写入入口与连接配置的离线断言。

这里的替身客户端只记录「本模块组装出的调用形状」，不模拟 Milvus 的任何行为——
所以这些测试证明的是校验与请求组装，不能拿来代替 Milvus 侧的事实（那部分在
test_vectorstore_lite.py）。用 SQLite 或假客户端「跑通向量检索」是本末倒置。

重点是六类静默失效：
1. 行级错误必须能指到 chunk_id，否则导入作业不知道是哪块失败；
2. 本机比 Milvus 宽松的两处（ARRAY 元素宽度、文本字节数）必须在这里拦住，
   否则「本机全绿、上线重建索引才报错」；
3. 发现漂移只抛不删——自动 drop 会把可重建索引变成会丢数据的服务；
4. **读回索引现状时不许猜**：query 的 limit 截断不显形，缺列/类型不对也不能补默认值——
   补出来的 `text_sha256` 会让一行判成「向量可复用」而它其实对不上正文，
   补出来的行会让「按 id 翻可见性」放行一个索引里根本不存在的 id（造出残缺行）；
5. **三个读器的谓词各有所指，既不许「顺手对齐」也不许「顺手分开」**：
   `read_indexed_rows` 按 `(tenant, version)`——旧版本行是回滚依据，混进版本级 reconcile
   会被判成 stale 删掉；`read_indexed_acl_states` 按 `(tenant, document)` 且**不带
   `is_active`**——权限要覆盖全部版本，含未放行的行（一次切版就把旧主体集的历史行推成可见）；
   `read_indexed_acl_principal_states` 是 P5 对账的那条窄读，**与 skip 读刻意同谓词**、只是
   字段更宽（多 `principals` 与 `is_active`）——两侧谓词不对称会被 diff 成漂移，所以它要的
   断言方向相反：谓词字面必须与那条**完全相等**。三处都按字面相等断言，于是「漏了哪一类行」
   是一条会红的断言，而不是要在代码评审里靠记忆比对的三个字符串。
6. **每一次 `query` 都得自己说清一致性档位**：真服务端上默认档读不到本客户端刚写进去的
   行，而本模块的读几乎全都喂给紧接着的写。档位事实只能在真服务端上量
   （`tests/test_consistency_window_server.py`），但「有没有传」是一条结构断言——
   Lite 三档一致，行为面在 `make test` 上永远绿，所以锚必须不依赖时序。
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from kb.core.config import Settings
from kb.core.errors import ConflictError, ValidationError
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs

DIM = 4


class _StubClient:
    """记录调用参数，返回值取自 Lite 实测形状。"""

    def __init__(
        self,
        *,
        upsert_count: int | None = None,
        query_rows: list[dict[str, Any]] | None = None,
    ) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._upsert_count = upsert_count
        # count_chunks 的默认回包；读路径的用例各自注入行形状
        self._query_rows: list[dict[str, Any]] = (
            [{"count(*)": 3}] if query_rows is None else query_rows
        )

    def _record(self, name: str, **kwargs: Any) -> None:
        self.calls.append((name, kwargs))

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def kwargs_for(self, name: str) -> dict[str, Any]:
        return next(kwargs for label, kwargs in self.calls if label == name)

    def upsert(self, **kwargs: Any) -> dict[str, Any]:
        self._record("upsert", **kwargs)
        rows = kwargs["data"]
        count = len(rows) if self._upsert_count is None else self._upsert_count
        return {"upsert_count": count, "ids": [row[vs.CHUNK_PK_FIELD] for row in rows]}

    def delete(self, **kwargs: Any) -> list[int]:
        self._record("delete", **kwargs)
        return [7, 8]

    def query(self, **kwargs: Any) -> list[dict[str, Any]]:
        self._record("query", **kwargs)
        return self._query_rows


class _EnvelopeQueryStub(_StubClient):
    """query 回包是外层信封而不是行列表。

    用子类而不是替换成 lambda：替换会绕过 `_record`，于是「没继续往下写」这件事
    只能靠异常间接证明，读不出客户端到底被调了几次。
    """

    def query(self, **kwargs: Any) -> Any:
        self._record("query", **kwargs)
        return {"data": self._query_rows}


class _EnvelopeDeleteStub(_StubClient):
    """delete 回包不是被删主键列表：客户端换形态时 `delete_chunk_ids` 该报 0。"""

    def delete(self, **kwargs: Any) -> Any:
        self._record("delete", **kwargs)
        return {"delete_count": 2}


def _row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "chunk_id": 1,
        "tenant_id": 7,
        "kb_id": 3,
        "document_id": 11,
        "version_id": 21,
        "ordinal": 0,
        "text": "差旅报销需提供发票原件",
        "dense": [0.1, 0.2, 0.3, 0.4],
        "principals": ["department:3"],
        "is_active": True,
        "embedding_model": "text-embedding-v3",
        "text_sha256": "a" * 64,
        "acl_version": 0,
    }
    row.update(overrides)
    return row


def test_prepared_row_returns_a_new_object_and_leaves_input_untouched() -> None:
    source = _row(principals=("label:2", "department:3"))

    prepared = vc.prepared_row(source, dim=DIM)

    assert prepared is not source
    assert prepared[vs.PRINCIPALS_FIELD] == ["department:3", "label:2"]
    assert source[vs.PRINCIPALS_FIELD] == ("label:2", "department:3")


def test_prepared_row_accepts_the_declared_field_set() -> None:
    assert set(vc.prepared_row(_row(), dim=DIM)) == set(vs.declared_field_names()) - {
        vs.SPARSE_FIELD
    }


@pytest.mark.parametrize("field", list(vs.required_write_fields()))
def test_prepared_row_rejects_a_missing_required_field(field: str) -> None:
    row = {key: value for key, value in _row().items() if key != field}
    # 主键自身缺失时没有 chunk_id 可报，退回「该行」；其余情况必须能定位到分块
    expected_label = "该行" if field == vs.CHUNK_PK_FIELD else "chunk_id=1"

    with pytest.raises(ValidationError, match=field) as caught:
        vc.prepared_row(row, dim=DIM)

    assert expected_label in str(caught.value)


def test_prepared_row_rejects_undeclared_field_with_chunk_id() -> None:
    with pytest.raises(ValidationError, match="chunk_id=1") as caught:
        vc.prepared_row(_row(principal=["department:3"]), dim=DIM)

    # 提示里不重述整个字段清单：拼错字段名的行不该让日志淹在 14 个列名里
    assert "principal" in str(caught.value)


def test_prepared_row_rejects_caller_supplied_sparse_vector() -> None:
    with pytest.raises(ValidationError, match="BM25 函数的输出列"):
        vc.prepared_row(_row(sparse={1: 0.5}), dim=DIM)


@pytest.mark.parametrize(
    ("dense", "reason"),
    [
        ([0.1, 0.2, 0.3], "维度为 3"),
        ([0.1] * DIM + [0.5], "维度为 5"),
        ("0.1,0.2", "应为数字序列"),
        ([0.1, 0.2, None, 0.4], "含非数字元素"),
        ([0.1, 0.2, True, 0.4], "含非数字元素"),
    ],
)
def test_prepared_row_rejects_bad_dense_vector(dense: object, reason: str) -> None:
    with pytest.raises(ValidationError, match=reason):
        vc.prepared_row(_row(dense=dense), dim=DIM)


@pytest.mark.parametrize("field", ["chunk_id", "tenant_id", "kb_id", "document_id", "version_id"])
def test_id_columns_must_be_positive(field: str) -> None:
    for value in (0, -1, True, "7", None):
        with pytest.raises(ValidationError, match=field):
            vc.prepared_row(_row(**{field: value}), dim=DIM)


def test_ordinal_and_acl_version_allow_zero() -> None:
    """chunk.ordinal 从 0 开始；按正整数校验会让每个版本的第一块写不进去。"""
    assert vc.prepared_row(_row(ordinal=0, acl_version=0), dim=DIM)["ordinal"] == 0

    with pytest.raises(ValidationError, match="ordinal"):
        vc.prepared_row(_row(ordinal=-1), dim=DIM)
    with pytest.raises(ValidationError, match="acl_version"):
        vc.prepared_row(_row(acl_version=-2), dim=DIM)


@pytest.mark.parametrize("is_active", [1, "true", None, 0])
def test_is_active_must_be_a_real_boolean(is_active: object) -> None:
    """1 与 true 在 Milvus 侧可能被吞，但 `is_active == true` 的谓词形状就不可靠了。"""
    with pytest.raises(ValidationError, match="is_active"):
        vc.prepared_row(_row(is_active=is_active), dim=DIM)


def test_overlong_principal_is_rejected_even_though_lite_would_store_it() -> None:
    """Lite 3.2.2 实测不校验 ARRAY 元素 max_length（210 字符原样存回）。

    服务端一旦截断，MySQL 说「department:xxx 能看」而索引里是另一串，检索结果就成了
    「该有的没有、不该有的还在」。这条差异只能由写入侧抹平。
    """
    with pytest.raises(ValidationError, match="主体集合不合法"):
        vc.prepared_row(_row(principals=["department:" + "9" * 200]), dim=DIM)


def test_text_is_capped_by_bytes_not_characters() -> None:
    """Lite 按字符比对（实测 20000 字符合法值 16384 被拒、16000 字符中文被放行）。

    服务端按字节算，48000 字节远超 max_length，重灌时才失败等于把故障推到上线当天。
    """
    chinese = "差" * (vs.TEXT_MAX_LENGTH // 3 + 1)

    assert len(chinese) < vs.TEXT_MAX_LENGTH  # 字符数没超，字节数超了
    with pytest.raises(ValidationError, match="字节"):
        vc.prepared_row(_row(text=chinese), dim=DIM)


@pytest.mark.parametrize("value", ["department:3", None, 7])
def test_principals_must_be_a_sequence_of_refs(value: object) -> None:
    """字符串会被逐字符校验成「主体标识形状不合法：'d'」，完全看不出传错了类型。"""
    with pytest.raises(ValidationError, match="应为字符串序列"):
        vc.prepared_row(_row(principals=value), dim=DIM)


def test_empty_principal_set_is_rejected_per_row() -> None:
    with pytest.raises(ValidationError, match="chunk_id=1"):
        vc.prepared_row(_row(principals=[]), dim=DIM)


def test_upsert_chunks_short_circuits_on_empty_batch() -> None:
    stub = _StubClient()

    assert vc.upsert_chunks(stub, collection="kb_chunks", rows=[], dim=DIM) == 0  # type: ignore[arg-type]
    assert stub.calls == []


def test_upsert_chunks_sends_prepared_rows() -> None:
    stub = _StubClient()

    assert vc.upsert_chunks(stub, collection="kb_chunks", rows=[_row()], dim=DIM) == 1  # type: ignore[arg-type]

    name, kwargs = stub.calls[0]
    assert name == "upsert"
    assert kwargs["collection_name"] == "kb_chunks"
    assert kwargs["data"][0][vs.PRINCIPALS_FIELD] == ["department:3"]


def test_upsert_chunks_raises_when_the_store_wrote_fewer_rows() -> None:
    """少写几行不会报错，只会让检索莫名缺块，因此计数对不上必须抛。"""
    stub = _StubClient(upsert_count=1)

    with pytest.raises(ConflictError, match="实际 1 行"):
        vc.upsert_chunks(  # type: ignore[arg-type]
            stub, collection="kb_chunks", rows=[_row(), _row(chunk_id=2)], dim=DIM
        )


def test_upsert_chunks_fails_before_the_call_when_any_row_is_bad() -> None:
    stub = _StubClient()

    with pytest.raises(ValidationError, match="chunk_id=2"):
        vc.upsert_chunks(  # type: ignore[arg-type]
            stub, collection="kb_chunks", rows=[_row(), _row(chunk_id=2, tenant_id=0)], dim=DIM
        )
    assert stub.calls == []


def test_rewrite_principals_uses_partial_update() -> None:
    stub = _StubClient()

    count = vc.rewrite_chunk_principals(
        stub,  # type: ignore[arg-type]
        collection="kb_chunks",
        updates={5: ["department:3", "label:1"], 6: ("everyone:*",)},
    )

    assert count == 2
    _, kwargs = stub.calls[0]
    assert kwargs["partial_update"] is True
    assert kwargs["data"] == [
        {"chunk_id": 5, "principals": ["department:3", "label:1"]},
        {"chunk_id": 6, "principals": ["everyone:*"]},
    ]


def test_rewrite_principals_carries_chunk_id_into_the_error() -> None:
    stub = _StubClient()

    with pytest.raises(ValidationError, match="chunk_id=6"):
        vc.rewrite_chunk_principals(  # type: ignore[arg-type]
            stub, collection="kb_chunks", updates={6: ["department-3"]}
        )
    assert stub.calls == []


def test_rewrite_principals_noop_on_empty_mapping() -> None:
    stub = _StubClient()

    assert vc.rewrite_chunk_principals(stub, collection="kb_chunks", updates={}) == 0  # type: ignore[arg-type]
    assert stub.calls == []


def test_rewrite_principals_accepts_exactly_the_batch_ceiling() -> None:
    """上限是「不超过」不是「严格小于」：恰好 `DEFAULT_QUERY_PAGE_LIMIT` 个主键还能发出去。

    与下一条成对。只测越界挡不住比较符写反——`>` 改成 `>=` 时越界那条照样红，于是两条
    用例都绿而一次「正好一批」的正常重写被拒（`tests/test_config.py::_CONSTRAINED_PAIRS`
    同一族教训）。
    """
    stub = _StubClient()
    updates = {index + 1: ("department:3",) for index in range(vc.DEFAULT_QUERY_PAGE_LIMIT)}

    submitted = vc.rewrite_chunk_principals(  # type: ignore[arg-type]
        stub, collection="kb_chunks", updates=updates
    )

    assert submitted == vc.DEFAULT_QUERY_PAGE_LIMIT


def test_rewrite_principals_carries_the_acl_version_in_the_same_row() -> None:
    """主体集与版本落在**同一行**的 partial_update 里。

    分两次写不是「慢一点」而是**自我掩盖**：中间那段窗口里索引记的是新主体集 + 旧版本号，
    下一轮按版本等值比较读成「已经同步过」，于是那批行永远停在撤销前的集合上。
    """
    stub = _StubClient()

    vc.rewrite_chunk_principals(  # type: ignore[arg-type]
        stub, collection="kb_chunks", updates={5: ("department:3",)}, acl_version=7
    )

    assert stub.kwargs_for("upsert")["data"] == [
        {"chunk_id": 5, "principals": ["department:3"], "acl_version": 7}
    ]


def test_rewrite_principals_omits_the_version_column_when_not_given() -> None:
    """不传版本时那一列**不出现在**回包里。

    `partial_update` 只写它收到的列，因此多发一个 `acl_version: 0` 就把「我没动版本」与
    「这记的就是 0 版」压成同一件事——而 0 既是从未记录过的默认值（`prepared_row` 的列默认），
    也是 `acl_version_of` 可以合法算出来的值。
    """
    stub = _StubClient()

    vc.rewrite_chunk_principals(stub, collection="kb_chunks", updates={5: ("department:3",)})  # type: ignore[arg-type]

    assert "acl_version" not in stub.kwargs_for("upsert")["data"][0]


@pytest.mark.parametrize(
    ("acl_version", "reason"),
    [(-1, "不能为负"), ("7", "应为整数"), (True, "应为整数"), (7.0, "应为整数")],
)
def test_rewrite_principals_refuses_an_unusable_acl_version_before_the_rpc(
    acl_version: object, reason: str
) -> None:
    """版本形状排在 RPC 之前：写进去一个错的比不写更难修——它带着一个自洽的假指纹。

    `None` 不在其列：那是「不写这一列」的显式写法，与 `-1` 是两种不同的输入。
    """
    stub = _StubClient()

    with pytest.raises(ValidationError, match=reason):
        vc.rewrite_chunk_principals(  # type: ignore[arg-type]
            stub,
            collection="kb_chunks",
            updates={5: ("department:3",)},
            acl_version=acl_version,
        )
    assert stub.calls == []


def test_rewrite_principals_refuses_more_updates_than_one_call_can_cover() -> None:
    """单次入参规模上限（`DEFAULT_QUERY_PAGE_LIMIT`）。

    与调用侧的分批是两道独立的闸：`services/indexing/acl_sync.py` 按体积切批，这里挡的是
    **别的调用方**把整库主键塞进一次 RPC。服务端的请求体上限本机未测，所以这条是防御性的，
    但它必须存在——否则越界的那次调用拿到的是一个说不清的 Milvus 错误，而不是「请分批」。
    """
    stub = _StubClient()
    updates = {index + 1: ("department:3",) for index in range(vc.DEFAULT_QUERY_PAGE_LIMIT + 1)}

    with pytest.raises(ValidationError, match="需要分批") as caught:
        vc.rewrite_chunk_principals(stub, collection="kb_chunks", updates=updates)  # type: ignore[arg-type]
    assert stub.calls == []
    assert str(vc.DEFAULT_QUERY_PAGE_LIMIT + 1) in caught.value.message


def test_delete_by_document_always_scopes_by_tenant() -> None:
    stub = _StubClient()

    assert vc.delete_by_document(stub, collection="kb_chunks", tenant_id=7, document_id=11) == 2  # type: ignore[arg-type]

    _, kwargs = stub.calls[0]
    assert kwargs["filter"] == "tenant_id == 7 and document_id == 11"


@pytest.mark.parametrize(("tenant_id", "document_id"), [(0, 11), (7, 0), (-1, 11), (7, -3)])
def test_delete_by_document_rejects_non_positive_ids(tenant_id: int, document_id: int) -> None:
    stub = _StubClient()

    with pytest.raises(ValidationError):
        vc.delete_by_document(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=tenant_id, document_id=document_id
        )
    assert stub.calls == []


def test_count_chunks_reads_the_aggregate_column() -> None:
    stub = _StubClient()

    assert vc.count_chunks(stub, collection="kb_chunks", tenant_id=7) == 3  # type: ignore[arg-type]
    assert stub.calls[0][1]["output_fields"] == ["count(*)"]


def _indexed(chunk_id: int, **overrides: object) -> dict[str, Any]:
    row: dict[str, Any] = {
        vs.CHUNK_PK_FIELD: chunk_id,
        "text_sha256": "a" * 64,
        "embedding_model": "text-embedding-v3",
        "is_active": False,
        "acl_version": 7,
    }
    row.update(overrides)
    return row


# --- 读索引现状 ---------------------------------------------------------------


def test_read_indexed_rows_scopes_the_predicate_by_tenant_and_version() -> None:
    stub = _StubClient(query_rows=[_indexed(5)])

    vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)  # type: ignore[arg-type]

    kwargs = stub.kwargs_for("query")
    assert kwargs["filter"] == "tenant_id == 7 and version_id == 21"


def test_read_indexed_rows_sends_the_page_limit_as_the_query_limit() -> None:
    """哨件与 limit 必须是同一个数。

    只把 `page_limit` 用在「读回条数撞天花板」的判定上、却仍按默认 limit 发查询，那条截断
    守卫就永远不响——它响的前提是「服务端最多给我们这么多行」。
    """
    stub = _StubClient(query_rows=[_indexed(5)])

    vc.read_indexed_rows(  # type: ignore[arg-type]
        stub, collection="kb_chunks", tenant_id=7, version_id=21, page_limit=64
    )

    assert stub.kwargs_for("query")["limit"] == 64


def test_read_indexed_rows_asks_for_exactly_the_reuse_decision_columns() -> None:
    """字段集合是编排层的输入面：多要一列（dense）就是把整版向量读进内存。"""
    stub = _StubClient(query_rows=[_indexed(5)])

    rows = vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)  # type: ignore[arg-type]

    assert sorted(stub.kwargs_for("query")["output_fields"]) == [
        "acl_version",
        "chunk_id",
        "embedding_model",
        "is_active",
        "text_sha256",
    ]
    assert rows == (
        vc.IndexedRow(
            chunk_id=5,
            text_sha256="a" * 64,
            embedding_model="text-embedding-v3",
            is_active=False,
            acl_version=7,
        ),
    )


def test_read_indexed_rows_maps_values_per_row_not_per_position() -> None:
    """回包顺序不是契约：按位置取会静默把 A 行的摘要算到 B 行头上。"""
    stub = _StubClient(
        query_rows=[
            _indexed(9, text_sha256="b" * 64, is_active=True),
            _indexed(5, embedding_model="other"),
        ]
    )

    rows = vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)  # type: ignore[arg-type]

    assert [
        (row.chunk_id, row.text_sha256, row.embedding_model, row.is_active) for row in rows
    ] == [
        (9, "b" * 64, "text-embedding-v3", True),
        (5, "a" * 64, "other", False),
    ]


def test_read_indexed_rows_keeps_an_unrecorded_acl_version_as_zero() -> None:
    """0 是「没记过版本」那一行的真值，不是脏数据。

    把它判成非法会逼调用方给一个非零默认，而**非零默认正是那条越权残留**：一次真实的
    权限变更会被比对成「版本没变」，主体集永远不重写。
    """
    stub = _StubClient(query_rows=[_indexed(5, acl_version=0)])

    rows = vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)  # type: ignore[arg-type]

    assert rows[0].acl_version == 0


def test_read_indexed_rows_keeps_a_sixty_bit_acl_version_exactly() -> None:
    """`acl_version_of` 取的是 60 位（`2**60 - 1` 量级），中间过一遍浮点就会掉精度。

    掉精度后两行不同的主体集可能读回同一个数，等值比较于是安静地判定「权限没变」。
    """
    value = 2**60 - 1
    stub = _StubClient(query_rows=[_indexed(5, acl_version=value)])

    rows = vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)  # type: ignore[arg-type]

    assert rows[0].acl_version == value
    assert isinstance(rows[0].acl_version, int)


def test_read_indexed_rows_raises_when_the_acl_version_column_is_absent() -> None:
    """缺这一列不能当 0 处理：那等于替整版宣布「权限从未记录过」，重写判定从此失真。"""
    stub = _StubClient(
        query_rows=[
            {
                vs.CHUNK_PK_FIELD: 5,
                "text_sha256": "a" * 64,
                "embedding_model": "text-embedding-v3",
                "is_active": False,
            }
        ]
    )

    with pytest.raises(ConflictError, match="缺少读回字段 acl_version"):
        vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)  # type: ignore[arg-type]


def test_read_indexed_rows_refuses_a_negative_acl_version() -> None:
    """负数不是「未记录」那个哨件（那是 0），它是读错了或别处写坏了。

    放过去会让等值比较永远不等，于是每轮作业都重写一遍主体集——与「永远相等」那一档
    同样是错，只是错得更吵。
    """
    stub = _StubClient(query_rows=[_indexed(5, acl_version=-1)])

    with pytest.raises(ConflictError, match="不能为负") as caught:
        vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)  # type: ignore[arg-type]
    assert caught.value.detail == {"field": "acl_version", "value": -1}


def test_read_indexed_rows_raises_when_the_page_looks_truncated() -> None:
    """读回的行数撞上 limit，说明后面还有行没拿到。

    静默截断的下游后果是数据丢失：编排把「没读到的行」当成「索引里没有的行」，
    于是一边重嵌已有向量，一边把还活着的行判成 stale 删掉。
    """
    stub = _StubClient(query_rows=[_indexed(1), _indexed(2)])

    with pytest.raises(ConflictError, match="分页") as caught:
        vc.read_indexed_rows(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, version_id=21, page_limit=2
        )
    assert caught.value.detail["page_limit"] == 2


def test_read_indexed_rows_treats_a_full_but_short_page_as_complete() -> None:
    """哨件只在「撞上天花板」时响，否则每个空版本都会被误判成截断。"""
    stub = _StubClient(query_rows=[_indexed(1)])

    assert len(vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)) == 1  # type: ignore[arg-type]


def test_read_indexed_rows_returns_nothing_for_an_unindexed_version() -> None:
    stub = _StubClient(query_rows=[])

    assert vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21) == ()  # type: ignore[arg-type]


@pytest.mark.parametrize(("tenant_id", "version_id"), [(0, 21), (7, 0), (-1, 21), (7, -2)])
def test_read_indexed_rows_rejects_a_non_positive_scope(tenant_id: int, version_id: int) -> None:
    stub = _StubClient()

    with pytest.raises(ValidationError, match=r"tenant_id|version_id"):
        vc.read_indexed_rows(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=tenant_id, version_id=version_id
        )
    assert stub.calls == []


def test_read_indexed_rows_rejects_a_page_limit_that_would_truncate_itself() -> None:
    stub = _StubClient()

    with pytest.raises(ValidationError, match="page_limit"):
        vc.read_indexed_rows(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, version_id=21, page_limit=0
        )
    assert stub.calls == []


def test_read_indexed_rows_refuses_a_response_that_is_not_a_row_list() -> None:
    """回包形状变了就说「形状不对」。当成空版本返回会让编排判出「全是新块，无一可复用」。"""
    stub = _EnvelopeQueryStub()

    with pytest.raises(ConflictError, match="不是行列表"):
        vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)  # type: ignore[arg-type]
    assert stub.names() == ["query"]


def test_read_indexed_rows_refuses_a_row_that_is_not_a_dict() -> None:
    stub = _StubClient(query_rows=["chunk_id == 5"])  # type: ignore[list-item]

    with pytest.raises(ConflictError, match="不是字典"):
        vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)  # type: ignore[arg-type]


def test_read_indexed_rows_names_the_row_when_a_column_is_missing() -> None:
    """缺列不能补默认值：猜来的 text_sha256 会让该行判成「可复用」，猜来的 is_active 影响放行。"""
    stub = _StubClient(query_rows=[{"chunk_id": 5, "text_sha256": "a" * 64}])

    with pytest.raises(ConflictError, match="chunk_id=5") as caught:
        vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)  # type: ignore[arg-type]
    assert "embedding_model" in str(caught.value.detail["missing"])


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("is_active", "true"),  # 字符串的真不算真
        ("is_active", 1),
        ("text_sha256", None),
        ("embedding_model", 7),
        ("chunk_id", "5"),  # 主键是串：建出的映射键与 MySQL 的 int 永不相等
        ("chunk_id", True),  # bool 是 int 的子类，放行后是 chunk_id == 1
        ("acl_version", "7"),  # 串版本与 int 版本永不相等，每次读都判成「权限变了」
        ("acl_version", 7.0),  # JSON 回包把它读成浮点，等值比较照样全错
        ("acl_version", True),  # bool 是 int 的子类，放行后是 acl_version == 1
    ],
)
def test_read_indexed_rows_names_the_row_when_a_column_has_the_wrong_shape(
    field: str, value: object
) -> None:
    """每一列都按类型读，不补默认值：猜出来的 `text_sha256` 会把行判成「可复用」。"""
    stub = _StubClient(query_rows=[{**_indexed(9), field: value}])

    with pytest.raises(ConflictError) as exc_info:
        vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)  # type: ignore[arg-type]
    assert exc_info.value.detail == {"field": field, "received": type(value).__name__}
    assert field in str(exc_info.value.message)


def test_read_indexed_rows_names_the_row_when_the_primary_key_is_not_positive() -> None:
    """主键为 0/负数不是「一行都没有」：它会进映射，并在 stale 判定里被当成真有一行。"""
    stub = _StubClient(query_rows=[_indexed(0)])

    with pytest.raises(ConflictError, match="必须为正整数") as exc_info:
        vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)  # type: ignore[arg-type]
    assert exc_info.value.detail == {"field": "chunk_id", "value": 0}


@pytest.mark.parametrize("container", [{5, 6}, "56", 5])
def test_activate_chunks_refuses_a_container_that_is_not_an_id_sequence(container: object) -> None:
    """集合与字符串都静默可迭代：前者顺序不定，后者会被逐字符展开成一堆类型错误。"""
    stub = _StubClient()

    with pytest.raises(ValidationError, match="应为整数序列"):
        vc.activate_chunks(  # type: ignore[arg-type]
            stub,
            collection="kb_chunks",
            tenant_id=7,
            version_id=21,
            chunk_ids=container,  # type: ignore[arg-type]
        )
    assert stub.calls == []


def test_read_indexed_rows_rejects_a_duplicate_primary_key_in_one_page() -> None:
    """主键重复意味着回包不可信，而成对的 IndexedRow 会让「按 id 建映射」静默丢掉一行。"""
    stub = _StubClient(query_rows=[_indexed(5), _indexed(5)])

    with pytest.raises(ConflictError, match="出现多次"):
        vc.read_indexed_rows(stub, collection="kb_chunks", tenant_id=7, version_id=21)  # type: ignore[arg-type]


# --- 读某文档全部版本的权限版本（权限同步的输入面）-----------------------------


def _acl_state(chunk_id: int, **overrides: object) -> dict[str, Any]:
    row: dict[str, Any] = {vs.CHUNK_PK_FIELD: chunk_id, "acl_version": 9}
    row.update(overrides)
    return row


def test_read_indexed_acl_states_scopes_by_document_not_version() -> None:
    """谓词是 `(tenant, document)`，**且不带 `is_active`**。

    字面相等一条就同时钉住两件事：写成 `version_id ==` 会漏掉历史版本的行（一次切版就把旧主体集
    的行推成可见），加上 `is_active == True` 会漏掉全部未放行的行。两种都是不报错的漏刷。
    """
    stub = _StubClient(query_rows=[_acl_state(5)])

    vc.read_indexed_acl_states(stub, collection="kb_chunks", tenant_id=7, document_id=11)  # type: ignore[arg-type]

    assert stub.kwargs_for("query")["filter"] == "tenant_id == 7 and document_id == 11"


def test_read_indexed_acl_states_asks_for_exactly_two_columns() -> None:
    """只回主键与版本。多要一列（`principals` / dense）就是把整版向量读进内存，
    而权限同步的判定只看版本号——它连主体集现值都不消费（要写的就是它）。
    """
    stub = _StubClient(query_rows=[_acl_state(5)])

    states = vc.read_indexed_acl_states(stub, collection="kb_chunks", tenant_id=7, document_id=11)  # type: ignore[arg-type]

    assert stub.kwargs_for("query")["output_fields"] == ["chunk_id", "acl_version"]
    assert states == (vc.IndexedAclState(chunk_id=5, acl_version=9),)


def test_read_indexed_acl_states_sends_the_page_limit_as_the_query_limit() -> None:
    """哨件与 limit 必须是同一个数：只调哨件不调 limit（或反之）都让「撞天花板」这件事失真。"""
    stub = _StubClient(query_rows=[_acl_state(5)])

    vc.read_indexed_acl_states(  # type: ignore[arg-type]
        stub, collection="kb_chunks", tenant_id=7, document_id=11, page_limit=64
    )

    assert stub.kwargs_for("query")["limit"] == 64


def test_read_indexed_acl_states_keeps_an_unrecorded_version_as_zero() -> None:
    """0 是合法值（`prepared_row` 的列默认），不是「缺失」。补一个非零默认会让一次真权限
    变更被比对成「版本没动」——那正是这一列要抓的东西。
    """
    stub = _StubClient(query_rows=[_acl_state(5, acl_version=0)])

    assert vc.read_indexed_acl_states(stub, collection="kb_chunks", tenant_id=7, document_id=11)[
        0
    ] == (  # type: ignore[arg-type]
        vc.IndexedAclState(5, 0)
    )


def test_read_indexed_acl_states_keeps_a_sixty_bit_version_exactly() -> None:
    """`acl_version_of` 取 sha256 前 15 个十六进制位，过一遍浮点就掉精度，而等值比较全错。"""
    value = 588957721830972125
    stub = _StubClient(query_rows=[_acl_state(5, acl_version=value)])

    got = vc.read_indexed_acl_states(stub, collection="kb_chunks", tenant_id=7, document_id=11)[0]  # type: ignore[arg-type]

    assert got.acl_version == value
    assert isinstance(got.acl_version, int)


def test_read_indexed_acl_states_returns_nothing_for_an_unindexed_document() -> None:
    """空回包是正常结果（还没 embed 过），编排据此报 `NOTHING_INDEXED` 而不是报错。"""
    stub = _StubClient(query_rows=[])

    assert (
        vc.read_indexed_acl_states(stub, collection="kb_chunks", tenant_id=7, document_id=11) == ()
    )  # type: ignore[arg-type]


@pytest.mark.parametrize(("tenant_id", "document_id"), [(0, 11), (7, 0), (-1, 11), (7, -3)])
def test_read_indexed_acl_states_rejects_a_non_positive_scope(
    tenant_id: int, document_id: int
) -> None:
    stub = _StubClient()

    with pytest.raises(ValidationError, match=r"tenant_id|document_id"):
        vc.read_indexed_acl_states(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=tenant_id, document_id=document_id
        )
    assert stub.calls == []


def test_read_indexed_acl_states_rejects_a_page_limit_that_would_truncate_itself() -> None:
    stub = _StubClient()

    with pytest.raises(ValidationError, match="page_limit"):
        vc.read_indexed_acl_states(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, document_id=11, page_limit=0
        )
    assert stub.calls == []


def test_read_indexed_acl_states_raises_when_the_page_looks_truncated() -> None:
    """这里被截断比 `read_indexed_rows` 那边更糟：**漏读的行不进 updates，而它的
    `acl_version` 停在旧值，下一轮读成「还没同步」的可能性也没有——因为没人记得它存在过。
    一条自我掩盖的漏刷，静默且不可发现。
    """
    stub = _StubClient(query_rows=[_acl_state(1), _acl_state(2)])

    with pytest.raises(ConflictError, match="分页") as caught:
        vc.read_indexed_acl_states(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, document_id=11, page_limit=2
        )
    assert caught.value.detail["page_limit"] == 2
    assert caught.value.detail["document_id"] == 11


def test_read_indexed_acl_states_treats_a_full_but_short_page_as_complete() -> None:
    stub = _StubClient(query_rows=[_acl_state(1)])

    assert (
        len(vc.read_indexed_acl_states(stub, collection="kb_chunks", tenant_id=7, document_id=11))
        == 1
    )  # type: ignore[arg-type]


def test_read_indexed_acl_states_refuses_a_response_that_is_not_a_row_list() -> None:
    """回包形状变了就说「形状不对」。当成「索引里没有行」返回，编排会汇报一次干净的无事可做。"""
    stub = _EnvelopeQueryStub(query_rows=[_acl_state(5)])

    with pytest.raises(ConflictError, match="不是行列表") as caught:
        vc.read_indexed_acl_states(stub, collection="kb_chunks", tenant_id=7, document_id=11)  # type: ignore[arg-type]
    assert stub.names() == ["query"]
    assert caught.value.detail == {"received": "dict"}


def test_read_indexed_acl_states_refuses_a_row_that_is_not_a_dict() -> None:
    stub = _StubClient(query_rows=["chunk_id == 5"])  # type: ignore[list-item]

    with pytest.raises(ConflictError, match="一行不是字典"):
        vc.read_indexed_acl_states(stub, collection="kb_chunks", tenant_id=7, document_id=11)  # type: ignore[arg-type]


def test_read_indexed_acl_states_names_the_row_when_a_column_is_missing() -> None:
    """缺列不补默认值：猜来的版本让那一行永久跳过重写，而「猜的」与「真没记过」在回包里同形。"""
    stub = _StubClient(query_rows=[{vs.CHUNK_PK_FIELD: 5}])

    with pytest.raises(ConflictError, match="chunk_id=5 缺少读回字段 acl_version") as caught:
        vc.read_indexed_acl_states(stub, collection="kb_chunks", tenant_id=7, document_id=11)  # type: ignore[arg-type]
    assert caught.value.detail["missing"] == ["acl_version"]


def test_read_indexed_acl_states_names_the_row_when_the_version_is_absent_entirely() -> None:
    """连主键都没有时 label 退化成「该行」：报错里不许出现 `chunk_id=None` 这种假坐标，
    否则运维会去查一个 id 为 None 的分块，而真实故障是「整行没带主键」。
    """
    stub = _StubClient(query_rows=[{"acl_version": 3}])

    with pytest.raises(ConflictError, match="该行 缺少读回字段") as caught:
        vc.read_indexed_acl_states(stub, collection="kb_chunks", tenant_id=7, document_id=11)  # type: ignore[arg-type]
    assert caught.value.detail["missing"] == ["chunk_id"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("acl_version", "7"),  # 串与 int 永不相等，每轮都判成「权限变了」→ 整版反复重写
        ("acl_version", 7.0),  # JSON 回包读成浮点，等值比较照样全错
        ("acl_version", True),  # bool 是 int 的子类，放行后是 acl_version == 1
        ("acl_version", None),  # 「未记录」在模型侧是 None，索引侧必须是补好的 0
        ("acl_version", -1),  # 负数不是任何指纹，放行后永不被比较为「已同步」
        ("chunk_id", "5"),  # 建出的 updates 键与 MySQL 的 int 永不相等
        ("chunk_id", True),
        ("chunk_id", 0),  # 主键 0 会进映射，在 stale 判定里被当成真有一行
    ],
)
def test_read_indexed_acl_states_names_the_row_when_a_column_has_the_wrong_shape(
    field: str, value: object
) -> None:
    stub = _StubClient(query_rows=[{**_acl_state(9), field: value}])

    with pytest.raises(ConflictError) as exc_info:
        vc.read_indexed_acl_states(stub, collection="kb_chunks", tenant_id=7, document_id=11)  # type: ignore[arg-type]
    assert field in str(exc_info.value.message)
    assert exc_info.value.detail["field"] == field


def test_read_indexed_acl_states_rejects_a_duplicate_primary_key_in_one_page() -> None:
    """重复主键说明回包不可信：编排按主键建集合，两行同键会让「读回 N 行」与「实际 N 行」对不上，
    而账目不变式（`index_rows_read == skipped + rewritten`）会静默失真。
    """
    stub = _StubClient(query_rows=[_acl_state(5), _acl_state(5)])

    with pytest.raises(ConflictError, match="出现多次") as caught:
        vc.read_indexed_acl_states(stub, collection="kb_chunks", tenant_id=7, document_id=11)  # type: ignore[arg-type]
    assert caught.value.detail == {"collection": "kb_chunks", "document_id": 11}


# --- 对账的窄读（P5 第六轮）---------------------------------------------------


def _wide_state(chunk_id: int, **overrides: object) -> dict[str, Any]:
    """窄读请求的那四列回包，**不含** dense / text。

    形状取自 Lite 实测：主键挂在字段名下而不是 `id`，`principals` 是数组而不是逗号串。
    """
    row: dict[str, Any] = {
        vs.CHUNK_PK_FIELD: chunk_id,
        "acl_version": 9,
        vs.PRINCIPALS_FIELD: ["department:3"],
        "is_active": False,
    }
    row.update(overrides)
    return row


def _read_wide(stub: _StubClient, **kwargs: Any) -> tuple[vc.IndexedAclPrincipalState, ...]:
    return vc.read_indexed_acl_principal_states(  # type: ignore[arg-type]
        stub, collection="kb_chunks", tenant_id=7, document_id=11, **kwargs
    )


def test_the_reconcile_read_widens_the_skip_read_without_moving_the_predicate() -> None:
    """**谓词字面必须与 skip 读完全相等**，只有列变宽。

    方向与上面三条读器的用例相反：那里断的是「各按各的坐标过滤」，这里断的是「两条读路覆盖
    同一批行」——两侧不对称，`evaluation/reconcile.py` 就把「本来不该比的行」diff 成漂移。
    与 `tests/test_vectorstore_lite.py` 的跨读路对齐用例分工不同：那条在真索引上证「读到的
    是同一批行」，这一条在调用形状上证「拼的是同一个 filter 串」，后者不需要容器就能红。
    """
    wide = _StubClient(query_rows=[_wide_state(5)])
    narrow = _StubClient(query_rows=[_acl_state(5)])

    _read_wide(wide)
    vc.read_indexed_acl_states(narrow, collection="kb_chunks", tenant_id=7, document_id=11)  # type: ignore[arg-type]

    wide_kwargs = wide.kwargs_for("query")
    assert wide_kwargs["filter"] == narrow.kwargs_for("query")["filter"]
    assert wide_kwargs["output_fields"] == ["chunk_id", "acl_version", "principals", "is_active"]
    # 哨件与 limit 同源：默认值改了而这里没跟着改，就是「撞天花板」这件事失真
    assert wide_kwargs["limit"] == vc.DEFAULT_QUERY_PAGE_LIMIT


def test_the_reconcile_read_hands_the_reconciler_a_per_row_triple() -> None:
    """比较口径是 `(acl_version, principals, is_active)` 三元组 + 主键，一条不多一条不少。

    少给 `is_active` 就对账永远判不出 `stale_visibility`（那是已知存在过的残留），少给
    `principals` 就只能信版本列——而版本列是集合的指纹，「数组没写对而指纹写对了」在它面前隐身。
    """
    assert _read_wide(_StubClient(query_rows=[_wide_state(5)])) == (
        vc.IndexedAclPrincipalState(
            chunk_id=5, acl_version=9, principals=("department:3",), is_active=False
        ),
    )


@pytest.mark.parametrize(("tenant_id", "document_id"), [(0, 11), (7, 0), (-1, 11), (7, -3)])
def test_the_reconcile_read_rejects_a_non_positive_scope(tenant_id: int, document_id: int) -> None:
    stub = _StubClient()

    with pytest.raises(ValidationError, match=r"tenant_id|document_id"):
        vc.read_indexed_acl_principal_states(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=tenant_id, document_id=document_id
        )
    assert stub.calls == []


def test_the_reconcile_read_rejects_a_self_truncating_page_limit() -> None:
    stub = _StubClient()

    with pytest.raises(ValidationError, match="page_limit"):
        _read_wide(stub, page_limit=0)
    assert stub.calls == []


def test_the_reconcile_read_refuses_a_response_that_is_not_a_row_list() -> None:
    """信封回包不能读成「零行」：那在对账里是「索引里没有这一篇」，一种 `missing_row`。"""
    stub = _EnvelopeQueryStub(query_rows=[_wide_state(5)])

    with pytest.raises(ConflictError, match="不是行列表") as caught:
        _read_wide(stub)
    assert stub.names() == ["query"]
    assert caught.value.detail == {"received": "dict"}


def test_the_reconcile_read_rejects_a_duplicate_primary_key_in_one_page() -> None:
    """重复主键让「读回 N 行」与「实际 N 行」对不上，而 `IndexSide.rows` 是按行比的。

    后一行会悄悄覆盖前一行的主体集——两行同键而 principals 不同时，报告说的是「一致」。
    """
    stub = _StubClient(query_rows=[_wide_state(5), _wide_state(5, is_active=True)])

    with pytest.raises(ConflictError, match="出现多次") as caught:
        _read_wide(stub)
    assert caught.value.detail == {"collection": "kb_chunks", "document_id": 11}


def test_the_reconcile_read_refuses_a_row_that_is_not_a_dict() -> None:
    stub = _StubClient(query_rows=["chunk_id == 5"])  # type: ignore[list-item]

    with pytest.raises(ConflictError, match="权限对账回包的一行不是字典"):
        _read_wide(stub)


@pytest.mark.parametrize(
    ("drop", "label"),
    [
        ("is_active", "chunk_id=5"),  # 少了这一列就只能猜「这行大概可见」，而那是越权残留的形状
        ("principals", "chunk_id=5"),
        (vs.CHUNK_PK_FIELD, "该行"),  # 连主键都没有：报错里不许造一个 chunk_id=None 的假坐标
    ],
)
def test_the_reconcile_read_names_the_row_when_a_column_is_missing(drop: str, label: str) -> None:
    row = {key: value for key, value in _wide_state(5).items() if key != drop}
    stub = _StubClient(query_rows=[row])

    with pytest.raises(ConflictError, match=f"{label} 缺少读回字段 {drop}") as caught:
        _read_wide(stub)
    assert caught.value.detail["missing"] == [drop]


@pytest.mark.parametrize(
    "value",
    [
        "user:1",  # 服务端把数组回成串时，逐元素校验会把它读成 ('u','s','e',...)
        b"user:1",
        7,
        1.5,
        None,
        {"0": "user:1"},  # 映射型：`in` 判定能过、元素却是键名
    ],
)
def test_the_reconcile_read_refuses_a_principal_container_it_cannot_read(
    value: object,
) -> None:
    """容器形状不认就报，不 `tuple(value)` 硬转、也不当空集放行。

    空主体集与「读不懂的主体集」在对账里是两种结论（前者是一次要报出来的漂移，后者说明这一行
    根本没被核对过），把后者折进前者就永远看不出是上游换了回包形状。
    """
    stub = _StubClient(query_rows=[_wide_state(5, principals=value)])

    with pytest.raises(ConflictError, match="应为字符串序列") as caught:
        _read_wide(stub)
    assert caught.value.detail == {"field": "principals", "received": type(value).__name__}


@pytest.mark.parametrize("element", [7, None, 1.5, b"user:1", ("user:1",)])
def test_the_reconcile_read_refuses_a_non_string_principal_element(element: object) -> None:
    """ARRAY 的元素类型由 schema 定为 VARCHAR：回来不是串说明这列被别的东西写过。

    正对照在最后一行：空数组**照原样返回**——「对所有人失踪」是要被对账报出来的漂移，
    不是读路径的入参错误（在这里抛，报告就说不出是哪一行）。
    """
    stub = _StubClient(query_rows=[_wide_state(5, principals=[element])])

    with pytest.raises(ConflictError, match="含非字符串元素") as caught:
        _read_wide(stub)
    assert caught.value.detail == {"field": "principals", "received": type(element).__name__}

    empty = _read_wide(_StubClient(query_rows=[_wide_state(5, principals=[])]))
    assert empty[0].principals == ()
    assert empty[0].is_active is False  # 空主体集那一行的其余两列照样读得回来


def test_the_reconcile_read_refuses_a_visibility_that_is_not_a_boolean() -> None:
    """`is_active` 落不到 bool 时报 409，不 `bool(...)` 收拢。

    `bool(0)` 是 False、`bool("False")` 是 True：收拢会把「这列被写成了别的类型」说成一次
    确定的可见性，而 `stale_visibility` 恰恰是最像真话的那种假话。与 `services/indexing/
    inventory.py` 真相源那一侧同一个 strictness——两侧宽严不一致时，报告会系统性偏向「一致」。
    """
    stub = _StubClient(query_rows=[_wide_state(5, is_active=1)])

    with pytest.raises(ConflictError, match="应为布尔值") as caught:
        _read_wide(stub)
    assert caught.value.detail == {"field": "is_active", "received": "int"}


# --- 分批入索引后的翻列 -------------------------------------------------------


def test_activate_chunks_sends_only_the_primary_key_and_the_flag() -> None:
    """不回传 dense 是整个「分批入索引」决策成立的前提：reused 行的向量只在索引里。"""
    stub = _StubClient(query_rows=[_indexed(5), _indexed(6)])

    assert (
        vc.activate_chunks(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, version_id=21, chunk_ids=[5, 6]
        )
        == 2
    )

    kwargs = stub.kwargs_for("upsert")
    assert kwargs["partial_update"] is True
    assert kwargs["data"] == [
        {vs.CHUNK_PK_FIELD: 5, "is_active": True},
        {vs.CHUNK_PK_FIELD: 6, "is_active": True},
    ]


def test_activate_chunks_scopes_the_ownership_readback_by_tenant_and_version() -> None:
    stub = _StubClient(query_rows=[_indexed(5)])

    vc.activate_chunks(stub, collection="kb_chunks", tenant_id=7, version_id=21, chunk_ids=[5])  # type: ignore[arg-type]

    assert (
        stub.kwargs_for("query")["filter"]
        == "tenant_id == 7 and version_id == 21 and chunk_id in [5]"
    )


def test_activate_chunks_refuses_an_id_that_is_not_in_the_declared_scope() -> None:
    """跨租户 / 跨版本的 id 混进来必须炸在翻列之前。

    partial_update 是按键写：谓词管不住它，所以只能先回读确认归属。放行别人的行
    等于把「谁能看见这块」交给一次拼错的入参。
    """
    stub = _StubClient(query_rows=[_indexed(5)])

    with pytest.raises(ConflictError, match="chunk_id=6"):
        vc.activate_chunks(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, version_id=21, chunk_ids=[5, 6]
        )
    assert stub.names() == ["query"]


def test_activate_chunks_refuses_a_readback_that_is_not_a_row_list() -> None:
    """形状问题不能退化成「归属对不上」：后者会把一次客户端变更说成数据丢失。"""
    stub = _EnvelopeQueryStub(query_rows=[_indexed(5)])

    with pytest.raises(ConflictError, match="不是行列表"):
        vc.activate_chunks(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, version_id=21, chunk_ids=[5]
        )
    assert stub.names() == ["query"]


def test_activate_chunks_refuses_a_readback_row_without_a_primary_key() -> None:
    stub = _StubClient(query_rows=[{"is_active": True}])

    with pytest.raises(ConflictError, match="拿不到主键"):
        vc.activate_chunks(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, version_id=21, chunk_ids=[5]
        )
    assert stub.names() == ["query"]


def test_activate_chunks_noop_on_empty_ids() -> None:
    stub = _StubClient()

    assert (
        vc.activate_chunks(stub, collection="kb_chunks", tenant_id=7, version_id=21, chunk_ids=[])
        == 0  # type: ignore[arg-type]
    )
    assert stub.calls == []


def test_activate_chunks_refuses_more_ids_than_one_readback_can_cover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回读装不下时要在发 RPC 之前说「该分批」。

    不挡的话 `limit=len(ids)` 会自截，剩下的 id 在归属检查里被报成「不在索引的这一版里」
    ——把一次「调用方该分批」误诊成一次数据丢失，而 409 会把 job 的 max_attempts 烧光。
    """
    monkeypatch.setattr(vc, "DEFAULT_QUERY_PAGE_LIMIT", 2)
    stub = _StubClient(query_rows=[{"chunk_id": 5}])

    with pytest.raises(ValidationError, match="分批"):
        vc.activate_chunks(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, version_id=21, chunk_ids=[5, 6, 7]
        )
    assert stub.calls == []


def test_activate_chunks_deduplicates_ids_before_the_write() -> None:
    """返回的行数必须是「真翻了几行」，重复入参会让它虚高并多塞一行 payload。"""
    stub = _StubClient(query_rows=[_indexed(5)])

    assert (
        vc.activate_chunks(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, version_id=21, chunk_ids=[5, 5]
        )
        == 1
    )
    assert stub.kwargs_for("upsert")["data"] == [{vs.CHUNK_PK_FIELD: 5, "is_active": True}]


@pytest.mark.parametrize("bad_id", [0, -3, True, "5", None])
def test_activate_chunks_rejects_an_id_that_is_not_a_positive_integer(bad_id: object) -> None:
    stub = _StubClient()

    with pytest.raises(ValidationError, match="chunk_id"):
        vc.activate_chunks(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, version_id=21, chunk_ids=[5, bad_id]
        )
    assert stub.calls == []


# --- 按 id 集合删 -------------------------------------------------------------


def test_delete_chunk_ids_scopes_the_filter_by_tenant_and_version() -> None:
    """删除不需要先回读：谓词本身就挡住了越范围的行，这与翻列相反。"""
    stub = _StubClient()

    assert (
        vc.delete_chunk_ids(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, version_id=21, chunk_ids=[5, 6]
        )
        == 2
    )

    kwargs = stub.kwargs_for("delete")
    assert kwargs["filter"] == "tenant_id == 7 and version_id == 21 and chunk_id in [5, 6]"


def test_delete_chunk_ids_noop_on_empty_ids() -> None:
    """空集合发出去就是 `chunk_id in []`，服务端把它当常量假还是全表匹配都不该赌。"""
    stub = _StubClient()

    assert (
        vc.delete_chunk_ids(stub, collection="kb_chunks", tenant_id=7, version_id=21, chunk_ids=[])
        == 0  # type: ignore[arg-type]
    )
    assert stub.calls == []


def test_delete_chunk_ids_refuses_more_ids_than_one_batch_can_carry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """两个批量入口共用同一个天花板：只挡一个等于另一个可以随便拼超长表达式。"""
    monkeypatch.setattr(vc, "DEFAULT_QUERY_PAGE_LIMIT", 2)
    stub = _StubClient()

    with pytest.raises(ValidationError, match="分批"):
        vc.delete_chunk_ids(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, version_id=21, chunk_ids=[5, 6, 7]
        )
    assert stub.calls == []


@pytest.mark.parametrize(("tenant_id", "version_id"), [(0, 21), (7, 0)])
def test_delete_chunk_ids_rejects_a_non_positive_scope(tenant_id: int, version_id: int) -> None:
    stub = _StubClient()

    with pytest.raises(ValidationError):
        vc.delete_chunk_ids(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=tenant_id, version_id=version_id, chunk_ids=[5]
        )
    assert stub.calls == []


def test_delete_chunk_ids_reports_zero_when_the_store_gives_no_row_list() -> None:
    """拿不到条数就报 0，不拿「提交了几行」冒充「删了几行」。

    删除成功的证据是不抛错；调用方要记账得按提交的 id 集合自己数。
    """
    stub = _EnvelopeDeleteStub()

    assert (
        vc.delete_chunk_ids(  # type: ignore[arg-type]
            stub, collection="kb_chunks", tenant_id=7, version_id=21, chunk_ids=[5]
        )
        == 0
    )
    assert stub.names() == ["delete"]


def test_every_query_this_module_issues_names_a_consistency_level() -> None:
    """`client.py` 里**每一处** `.query(...)` 都显式带 `consistency_level=CONSISTENCY_LEVEL`。

    真服务端上默认档（Bounded）读不到同一把客户端刚写进去的行。窗口只有几毫秒，但
    `services/indexing/vectorize.py` 的顺序是「upsert 完立刻 activate」，那一发归属回读
    正好落在窗口里——2026-12-11 在 `kb-p5-standalone-1` 上把整条对账链跑成假 409
    「待放行的分块有 4 个不在索引的这一版里」，一次本可成功的 EMBED 白烧 `max_attempts`。
    Lite 三档一致 ⇒ 这条在 `make test` 上永远绿，所以修复必须有一条**不依赖时序**的锚，
    否则它就退化成 `CONSISTENCY_LEVEL` 旁边那段注释。

    按 AST 数调用而不是逐个读器断言 kwargs：读器会增加，而「忘传档位」的形状恰恰长在
    新增的那一个上——按名字列举的断言对新读器是盲的（与 `test_workers_claim.py` 的事务
    配额、`test_server_gate.py` 的 skip 判定同一口径：数节点，不搜子串）。
    """
    tree = ast.parse(Path(vc.__file__).read_text(encoding="utf-8"))
    queries = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "query"
    ]
    assert queries, "探测器本身失效：client.py 里一条 query 都没扫到"
    unlevelled = [
        node.lineno
        for node in queries
        if not any(keyword.arg == "consistency_level" for keyword in node.keywords)
    ]
    assert unlevelled == [], f"这些 query 没定一致性档位（行号）：{unlevelled}"
    # 常量本身也要钉死：只断「传了某个值」会让「把默认值改成 Bounded」顺利通过
    assert vc.CONSISTENCY_LEVEL == "Strong"


def test_drift_error_keeps_field_details_out_of_the_message() -> None:
    error = vc.CollectionDriftError("kb_chunks", ["principals 类型不符：期望 ARRAY，实际 INT64"])

    assert error.code == "vectorstore_schema_drift"
    assert error.http_status == 409
    assert "principals" not in error.message
    assert error.detail["issues"][0].startswith("principals")


def test_open_client_creates_the_lite_parent_directory(tmp_path: Any) -> None:
    """Lite 在目录缺失时抛 ConnectionConfigException，而默认值 ./data 一般还不存在。"""
    target = tmp_path / "data" / "nested" / "kb.db"
    settings = Settings(_env_file=None, milvus_uri="", milvus_lite_path=str(target))  # type: ignore[call-arg]

    try:
        client = vc.open_client(settings)
    except ImportError:  # pragma: no cover - 依赖缺失时不认为目录逻辑通过
        pytest.skip("milvus_lite 未安装")
        return

    assert target.parent.is_dir()
    client.close()


def test_open_client_refuses_a_token_in_lite_mode(tmp_path: Any) -> None:
    """Lite 没有认证，token 会被静默忽略；这组配置说明运维以为开了认证。"""
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        milvus_uri="",
        milvus_lite_path=str(tmp_path / "kb.db"),
        milvus_token="root:secret",
    )

    with pytest.raises(ValidationError, match="milvus_token"):
        vc.open_client(settings)


class _IndexParamsStub:
    """代替 prepare_index_params() 的返回值，只收集 add_index 的入参。"""

    def __init__(self) -> None:
        self.added: list[dict[str, Any]] = []

    def add_index(self, **kwargs: Any) -> None:
        self.added.append(kwargs)


class _LifecycleStub(_StubClient):
    """够用来走完 ensure_collection 的替身：结构描述与索引清单都可注入偏差。"""

    def __init__(
        self,
        *,
        exists: bool = True,
        drop_field: str | None = None,
        indexes: dict[str, dict[str, Any]] | None = None,
        missing_indexes: tuple[str, ...] = (),
        load_state: str = "Loaded",
    ) -> None:
        super().__init__()
        self._exists = exists
        self._drop_field = drop_field
        self._indexes = indexes
        self._missing_indexes = missing_indexes
        self._load_state = load_state
        self.index_params = _IndexParamsStub()

    def prepare_index_params(self) -> _IndexParamsStub:
        self.index_params = _IndexParamsStub()
        return self.index_params

    def has_collection(self, **_: Any) -> bool:
        return self._exists

    def describe_collection(self, **_: Any) -> dict[str, Any]:
        fields = [
            {
                "name": item.name,
                "type": item.dtype,
                "params": dict(getattr(item, "params", {}) or {}),
            }
            for item in vs.build_fields(dim=DIM)
            if item.name != self._drop_field
        ]
        return {"fields": fields}

    def list_indexes(self, **_: Any) -> list[str]:
        return [
            plan.field_name
            for plan in vs.INDEX_PLANS
            if plan.field_name not in self._missing_indexes
        ]

    def describe_index(self, **kwargs: Any) -> dict[str, Any]:
        name = str(kwargs["index_name"])
        if self._indexes is not None and name in self._indexes:
            return self._indexes[name]
        plan = vs.index_plan_map()[name]
        payload: dict[str, Any] = {"field_name": name, "index_type": plan.index_type}
        if plan.metric_type:
            payload["metric_type"] = plan.metric_type
        return payload

    def get_load_state(self, **_: Any) -> dict[str, str]:
        return {"state": self._load_state}

    def load_collection(self, **kwargs: Any) -> None:
        self._record("load_collection", **kwargs)

    def create_collection(self, **kwargs: Any) -> None:
        self._record("create_collection", **kwargs)
        self._exists = True

    def drop_collection(self, **kwargs: Any) -> None:
        self._record("drop_collection", **kwargs)


def test_ensure_collection_creates_declared_schema_and_indexes() -> None:
    stub = _LifecycleStub(exists=False)

    assert vc.ensure_collection(stub, collection="kb_chunks", dim=DIM) is True  # type: ignore[arg-type]

    assert stub.names() == ["create_collection"]
    created = stub.calls[0][1]
    assert created["collection_name"] == "kb_chunks"
    assert {field.name for field in created["schema"].fields} == set(vs.declared_field_names())
    added = stub.index_params.added
    assert [item["field_name"] for item in added] == [plan.field_name for plan in vs.INDEX_PLANS]
    sparse = next(item for item in added if item["field_name"] == vs.SPARSE_FIELD)
    assert sparse["metric_type"] == "BM25"
    dense = next(item for item in added if item["field_name"] == vs.DENSE_FIELD)
    assert dense["metric_type"] == "COSINE"
    assert dense["M"] == vs.HNSW_M


def test_ensure_collection_loads_a_released_collection_it_just_verified() -> None:
    stub = _LifecycleStub(exists=False, load_state="NotLoad")

    assert vc.ensure_collection(stub, collection="kb_chunks", dim=DIM) is True  # type: ignore[arg-type]
    assert stub.names() == ["create_collection", "load_collection"]


def test_ensure_collection_on_a_matching_loaded_collection_does_nothing() -> None:
    """已存在且已加载时不该发出任何写操作：启动路径要能被反复调用。"""
    stub = _LifecycleStub()

    assert vc.ensure_collection(stub, collection="kb_chunks", dim=DIM) is False  # type: ignore[arg-type]
    assert stub.calls == []


def test_ensure_collection_raises_instead_of_dropping_a_drifted_collection() -> None:
    """自动 drop 会把「可重建的派生索引」变成会丢数据的服务，删除只能由重灌作业显式发起。"""
    stub = _LifecycleStub(drop_field="principals")

    with pytest.raises(vc.CollectionDriftError, match="重建索引") as caught:
        vc.ensure_collection(stub, collection="kb_chunks", dim=DIM)  # type: ignore[arg-type]

    assert "principals" in str(caught.value.detail["issues"])
    assert "drop_collection" not in stub.names()


def test_index_drift_reports_missing_index_and_wrong_metric() -> None:
    """langchain-milvus 的默认集合就是「稀疏索引配 IP」，检索期才炸，所以启动期要比对。"""
    stub = _LifecycleStub(
        indexes={
            "sparse": {
                "field_name": "sparse",
                "index_type": "SPARSE_INVERTED_INDEX",
                "metric_type": "IP",
            }
        }
    )
    stub_missing = _LifecycleStub(missing_indexes=(vs.DENSE_FIELD, vs.SPARSE_FIELD))

    issues = vc.index_drift_issues(stub, "kb_chunks")  # type: ignore[arg-type]
    missing = vc.index_drift_issues(stub_missing, "kb_chunks")  # type: ignore[arg-type]

    assert any("度量不符" in issue and "BM25" in issue for issue in issues)
    assert any("dense 缺少索引" in issue for issue in missing)
    assert any("sparse 缺少索引" in issue for issue in missing)
    assert len(missing) == 2


def test_ensure_collection_raises_on_a_wrong_sparse_metric() -> None:
    """索引检查必须接进 ensure_collection，否则它只是一个没人调用的函数。"""
    stub = _LifecycleStub(
        indexes={"sparse": {"field_name": vs.SPARSE_FIELD, "index_type": "SPARSE_INVERTED_INDEX"}}
    )

    with pytest.raises(vc.CollectionDriftError):
        vc.ensure_collection(stub, collection="kb_chunks", dim=DIM)  # type: ignore[arg-type]
    assert stub.calls == []


def test_ensure_loaded_loads_a_released_collection() -> None:
    """released 状态下检索直接报 code=101，服务端重启后就会停在这儿。"""
    stub = _LifecycleStub(load_state="NotLoad")

    vc.ensure_loaded(stub, collection="kb_chunks")  # type: ignore[arg-type]

    assert stub.names() == ["load_collection"]


def test_ensure_loaded_skips_an_already_loaded_collection() -> None:
    stub = _LifecycleStub()

    vc.ensure_loaded(stub, collection="kb_chunks")  # type: ignore[arg-type]

    assert stub.calls == []


def test_open_client_passes_token_only_to_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class _Recorder:
        def __init__(self, **kwargs: Any) -> None:
            seen.update(kwargs)

    monkeypatch.setattr("pymilvus.MilvusClient", _Recorder)

    vc.open_client(Settings(_env_file=None, milvus_uri="http://milvus:19530", milvus_token="u:p"))  # type: ignore[call-arg]
    assert seen == {"uri": "http://milvus:19530", "token": "u:p"}

    seen.clear()
    vc.open_client(Settings(_env_file=None, milvus_uri="http://milvus:19530", milvus_token=""))  # type: ignore[call-arg]
    assert seen == {"uri": "http://milvus:19530"}
