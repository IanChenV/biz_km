"""写入入口与连接配置的离线断言。

这里的替身客户端只记录「本模块组装出的调用形状」，不模拟 Milvus 的任何行为——
所以这些测试证明的是校验与请求组装，不能拿来代替 Milvus 侧的事实（那部分在
test_vectorstore_lite.py）。用 SQLite 或假客户端「跑通向量检索」是本末倒置。

重点是三类静默失效：
1. 行级错误必须能指到 chunk_id，否则导入作业不知道是哪块失败；
2. 本机比 Milvus 宽松的两处（ARRAY 元素宽度、文本字节数）必须在这里拦住，
   否则「本机全绿、上线重建索引才报错」；
3. 发现漂移只抛不删——自动 drop 会把可重建索引变成会丢数据的服务。
"""

from __future__ import annotations

from typing import Any

import pytest

from kb.core.config import Settings
from kb.core.errors import ConflictError, ValidationError
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs

DIM = 4


class _StubClient:
    """记录调用参数，返回值取自 Lite 实测形状。"""

    def __init__(self, *, upsert_count: int | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._upsert_count = upsert_count

    def _record(self, name: str, **kwargs: Any) -> None:
        self.calls.append((name, kwargs))

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def upsert(self, **kwargs: Any) -> dict[str, Any]:
        self._record("upsert", **kwargs)
        rows = kwargs["data"]
        count = len(rows) if self._upsert_count is None else self._upsert_count
        return {"upsert_count": count, "ids": [row[vs.CHUNK_PK_FIELD] for row in rows]}

    def delete(self, **kwargs: Any) -> list[int]:
        self._record("delete", **kwargs)
        return [7, 8]

    def query(self, **kwargs: Any) -> list[dict[str, int]]:
        self._record("query", **kwargs)
        return [{"count(*)": 3}]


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
