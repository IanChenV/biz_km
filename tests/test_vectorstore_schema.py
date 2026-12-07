"""chunk collection 的 schema 断言。

不连 Milvus 也能测的部分都在这里：字段集合、主键口径、ARRAY 的容量与元素宽度、
索引计划、主体集合的存储约束。真正连 Lite 的行为在 test_vectorstore_lite.py。
"""

from __future__ import annotations

import json

import pytest
from pymilvus import DataType

from kb.vectorstore import schema as vs


def test_primary_key_is_chunk_id_without_auto_id() -> None:
    """auto_id=True 会让「重灌同一分块」变成插入新行，索引只增不减。

    它还会连带关掉 partial_update，权限重算就只能整行重写。
    """
    pk = next(f for f in vs.build_fields(dim=8) if f.name == vs.CHUNK_PK_FIELD)

    assert pk.is_primary is True
    assert pk.auto_id is False
    assert pk.dtype == DataType.INT64


def test_dynamic_field_is_disabled() -> None:
    """开动态字段后写错字段名不报错，权限列就会静默缺席。"""
    schema = vs.build_schema(dim=8)

    assert schema.enable_dynamic_field is False
    assert schema.auto_id is False


def test_bm25_function_maps_text_to_sparse() -> None:
    from pymilvus import FunctionType

    schema = vs.build_schema(dim=8)
    functions = list(schema.functions)

    assert len(functions) == 1
    function = functions[0]
    # pymilvus 3.0.4 的公开访问器是 .type，没有 function_type（写错会 AttributeError）
    assert function.type == FunctionType.BM25
    assert list(function.input_field_names) == [vs.TEXT_FIELD]
    assert list(function.output_field_names) == [vs.SPARSE_FIELD]


def test_dense_dimension_comes_from_argument() -> None:
    dense = next(f for f in vs.build_fields(dim=512) if f.name == vs.DENSE_FIELD)

    assert dense.dtype == DataType.FLOAT_VECTOR
    assert dense.params.get("dim") == 512


def test_rejects_non_positive_dimension() -> None:
    """维度为 0 会建出一个「永远召不回」的集合，且建表阶段不报错。"""
    for bad in (0, -1):
        with pytest.raises(ValueError, match="维度"):
            vs.build_fields(dim=bad)


def test_principals_array_declares_both_capacity_and_element_width() -> None:
    """max_capacity 必填；max_length 不写会取默认 100，长主体标识会被截断。"""
    from kb.db.models.acl import PRINCIPAL_REF_MAX_LENGTH

    array = next(f for f in vs.build_fields(dim=8) if f.name == vs.PRINCIPALS_FIELD)

    assert array.dtype == DataType.ARRAY
    assert array.element_type == DataType.VARCHAR
    assert array.max_capacity == vs.PRINCIPAL_MAX_CAPACITY
    assert array.max_length == PRINCIPAL_REF_MAX_LENGTH
    assert array.max_capacity <= 4096, "max_capacity 的硬上限"


def test_array_field_has_no_scalar_index() -> None:
    """ARRAY 不能建标量索引（Lite 实测直接拒绝），写了会在建集合时失败。"""
    planned = set(vs.index_plan_map())

    assert vs.PRINCIPALS_FIELD not in planned
    assert vs.CHUNK_PK_FIELD not in planned, "主键自带索引，重复声明会被拒"


def test_sparse_index_metric_is_bm25() -> None:
    """BT_MAX 与 IP 在当前 Lite 上都会被拒，稀疏索引只有 BM25 这一条路。"""
    plan = vs.index_plan_map()[vs.SPARSE_FIELD]

    assert plan.index_type == "SPARSE_INVERTED_INDEX"
    assert plan.metric_type == "BM25"


def test_dense_index_is_hnsw_cosine() -> None:
    plan = vs.index_plan_map()[vs.DENSE_FIELD]

    assert (plan.index_type, plan.metric_type) == ("HNSW", "COSINE")
    assert plan.params["M"] == vs.HNSW_M
    # 构建期参数放 schema，检索期参数（ef）留检索层，避免两处各写一套
    assert plan.params["efConstruction"] == vs.HNSW_EF_CONSTRUCTION


def test_every_indexed_field_actually_exists() -> None:
    """给不存在的字段建索引在服务端是报错，在部分路径上却可能被忽略。"""
    declared = set(vs.declared_field_names())

    missing = sorted(set(vs.index_plan_map()) - declared)
    assert missing == []


def test_tenant_id_is_a_plain_scalar_field() -> None:
    """刻意不做 partition key：Lite 接受但 describe 不回显，本机无法证实布局。"""
    tenant = next(f for f in vs.build_fields(dim=8) if f.name == "tenant_id")

    assert tenant.dtype == DataType.INT64
    assert not getattr(tenant, "is_partition_key", False)
    assert "tenant_id" in vs.index_plan_map()


def test_analyzer_uses_the_form_accepted_by_both_generations() -> None:
    """`{"type": "chinese"}` 在 Lite 与 Milvus 3.0 上都已被拒，只有细粒度写法通用。"""
    params = vs.analyzer_params()
    tokenizer = params["tokenizer"]

    assert isinstance(tokenizer, dict)
    assert tokenizer["type"] == "jieba"
    # 函数级 analyzer_params 服务端能读，Lite 读的是字段级，因此必须挂在 text 上
    text = next(f for f in vs.build_fields(dim=8) if f.name == vs.TEXT_FIELD)
    assert text.enable_analyzer is True
    # FieldSchema 会把 analyzer_params 序列化成 JSON 字符串，断言要还原成结构再比
    assert json.loads(text.analyzer_params) == params


def test_text_field_is_long_enough_for_chunks_but_bounded() -> None:
    """Milvus VARCHAR 的 max_length 以字节计，中文一个字 3 字节，超限的行会被拒。

    分块层的上限必须留在这个折算值以内，否则「超长块写入失败」会表现为稀疏召回缺失。
    """
    text = next(f for f in vs.build_fields(dim=8) if f.name == vs.TEXT_FIELD)

    assert text.max_length == vs.TEXT_MAX_LENGTH
    assert vs.TEXT_MAX_LENGTH * 3 <= 65_535


def test_normalize_principals_dedupes_and_sorts() -> None:
    refs = vs.normalize_principals(["user:9", "department:3", "user:9", " label:5 "])

    assert refs == ("department:3", "label:5", "user:9")


def test_normalize_principals_rejects_shapes_that_would_silently_change_acl() -> None:
    for bad, reason in [
        ([], "为空"),
        ([""], "空串"),
        (["department"], "形状"),
        (["x" * 200], "超长"),
        ([f"department:{i}" for i in range(vs.PRINCIPAL_MAX_CAPACITY + 1)], "超过"),
    ]:
        with pytest.raises(ValueError, match=reason):
            vs.normalize_principals(bad)


def test_drift_issues_detects_missing_and_extra_fields() -> None:
    expected = [
        *_faithful_description(8),
        {"name": "legacy_column", "type": DataType.INT64, "params": {}},
    ]
    stripped = [item for item in expected if item["name"] != vs.PRINCIPALS_FIELD]

    issues = vs.drift_issues({"fields": stripped}, dim=8)
    assert any("缺少字段" in issue and vs.PRINCIPALS_FIELD in issue for issue in issues)

    issues = vs.drift_issues({"fields": expected}, dim=8)
    assert any("多余字段" in issue and "legacy_column" in issue for issue in issues)


def test_drift_issues_reports_dense_dimension_mismatch() -> None:
    """换 embedding 模型必然换维度，维度不符还继续用就是拿旧空间算新查询。"""
    fields = [item for item in _faithful_description(8) if item["name"] != vs.DENSE_FIELD]
    fields.append({"name": vs.DENSE_FIELD, "type": DataType.FLOAT_VECTOR, "params": {"dim": 512}})

    issues = vs.drift_issues({"fields": fields}, dim=1024)

    assert any("维度不符" in issue for issue in issues)


def _faithful_description(dim: int) -> list[dict[str, object]]:
    return [
        {"name": f.name, "type": f.dtype, "params": dict(f.params or {})}
        for f in vs.build_fields(dim=dim)
    ]


def test_drift_issues_detects_field_type_change() -> None:
    """字段类型换了等于索引结构变了，只能重建，不能继续写。"""
    fields = _faithful_description(8)
    for item in fields:
        if item["name"] == "tenant_id":
            item["type"] = DataType.VARCHAR

    issues = vs.drift_issues({"fields": fields}, dim=8)

    assert any("tenant_id 类型不符" in issue for issue in issues)


def test_drift_issues_rejects_an_unparseable_description() -> None:
    """结构不对时抛错，静默返回「无漂移」等于放弃这道检查。"""
    with pytest.raises(TypeError, match="fields"):
        vs.drift_issues({"fields": None}, dim=8)


def test_drift_issues_accepts_a_matching_description() -> None:
    assert vs.drift_issues({"fields": _faithful_description(8)}, dim=8) == ()


def test_required_write_fields_exclude_sparse() -> None:
    """sparse 是函数输出列，写入时自带值会被拒；缺 text 则稀疏召回静默为 0。"""
    required = set(vs.required_write_fields())

    assert vs.SPARSE_FIELD not in required
    assert vs.TEXT_FIELD in required
    assert {vs.PRINCIPALS_FIELD, "tenant_id", vs.DENSE_FIELD} <= required
    assert required <= set(vs.declared_field_names())
