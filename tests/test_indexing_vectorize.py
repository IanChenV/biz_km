"""`vectorize_version` 的编排断言：顺序、中断路径、以及「哪些事实不许自己拼」。

替身索引**带状态**（不像 `test_vectorstore_client.py` 的 `_StubClient` 只记录形状）：
本轮要证的是「翻列前看不见、翻列后看得见」这类**顺序**事实，而顺序只有在「写了能读回」
的替身上才看得见。它仍然不是 Milvus——服务端语义在 `test_indexing_vectorize_lite.py`，
桩件证的只是编排没有把顺序写反。

九条重点，每条对应一个会静默出错的形状：

1. **守卫先于任何 RPC**：参数与现状不合格时索引一条没被碰过。半版写进索引、MySQL 一条
   没动的现场，比直接失败难收拾得多（下一次跑会把那半版当成完整的一版）。
2. **`embedder.spec` 与 target 必须对账**：写进索引的 `embedding_model` 与算出 `dense`
   的模型不是同一个，不报错，只会让召回静默变差。
3. **复用判定只读索引**（`IndexedRow`），不读 `chunk.embedding_model`——`write_chunks`
   对复用行也重写那一列，它说的是「该用哪个模型」不是「向量是谁算的」。
4. **正文按字节预检**，且在 embed 之前：一块 17KB 的正文烧完整版 embedding 才被
   `prepared_row` 拒掉，是最贵的一种失败。
5. **算一批写一批**（`is_active=False`），整版齐了才 `activate_chunks`。
6. **先删 stale 再翻可见性**：反过来的话一次失败的删除留下一批可见的孤儿行。
7. **中断路径**：第 2 批炸掉时索引里没有任何可见的本版行，MySQL 的 `is_active` /
   `status` / `indexed_at` 一条没变。
8. **只 flush 不 commit**，结算与上层的 job 进度在同一个 unit of work 里。
9. **不写索引里没有的列**：`section_path` / `heading` / `page_start` / `page_end` 是
   MySQL 的引用列，索引 schema 没这几列，`prepared_row` 会当未声明字段直接拒。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import String, Update, cast, delete, select

import factories as f
from kb.db.models import Chunk, DocumentAcl, DocumentVersion
from kb.db.models.acl import AclSource
from kb.db.models.enums import PrincipalType
from kb.llm.call import ModelCallError
from kb.llm.embeddings import EmbeddingSpec
from kb.llm.policy import RetryPolicy
from kb.services.acl.index_state import read_acl_index_state
from kb.services.indexing.errors import ChunkNotIndexableError, VectorWriteStateError
from kb.services.indexing.target import EMBEDDING_MODEL_MAX_LENGTH, VectorWriteTarget
from kb.services.indexing.vectorize import ChunkSource, plan_vector_sync, vectorize_version
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs

DIM = 4
BATCH = 2
MODEL = "text-embedding-v3"
COLLECTION = "kb_chunks_probe"
#: 结算时刻注入固定值：断 `indexed_at` 要能逐字比，而「重放」那几条靠的就是同一个时钟源
_NOW = datetime(2026, 12, 9, 3, 4, 5)


class _IndexParamsStub:
    def __init__(self) -> None:
        self.added: list[dict[str, Any]] = []

    def add_index(self, **kwargs: Any) -> None:
        self.added.append(kwargs)


_QUERY_FILTER = re.compile(r"^tenant_id == (\d+) and version_id == (\d+)$")
_SCOPED_FILTER = re.compile(
    r"^tenant_id == (\d+) and version_id == (\d+) and chunk_id in \[([\d, ]*)\]$"
)


class _IndexStub:
    """按主键存行的假索引：认得的 filter 照语义办，认不出的直接炸。

    三处不宽容是刻意的——`partial_update` 打在缺失的主键上、整行 upsert 缺必填列、
    filter 形状不认识。三种在真 Milvus 上各有下场，但在本用例里都只会是编排写错了，
    静默兜住等于把「翻了个不存在的行」报成通过。

    `log` 与假 embedder 共用同一个列表，于是「算一批写一批」这种交错顺序是一个
    序列断言，而不是靠调用次数间接推出来。
    """

    def __init__(self, *, dim: int = DIM, log: list[str] | None = None) -> None:
        self.rows: dict[int, dict[str, Any]] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._log = log if log is not None else []
        self._dim = dim
        self._exists = False
        self.index_params = _IndexParamsStub()

    # -- 生命周期 ---------------------------------------------------------

    def prepare_index_params(self) -> _IndexParamsStub:
        self.index_params = _IndexParamsStub()
        return self.index_params

    def has_collection(self, **_: Any) -> bool:
        return self._exists

    def create_collection(self, **kwargs: Any) -> None:
        self._record("create_collection", **kwargs)
        # dim 从 schema 里取回：断「建集合用的 dim」必须是 target 声明的那个
        self._dim = _dim_of_schema(kwargs["schema"])
        self._exists = True

    def describe_collection(self, **_: Any) -> dict[str, Any]:
        return {
            "fields": [
                {
                    "name": item.name,
                    "type": item.dtype,
                    "params": dict(getattr(item, "params", {}) or {}),
                }
                for item in vs.build_fields(dim=self._dim)
            ]
        }

    def list_indexes(self, **_: Any) -> list[str]:
        return [plan.field_name for plan in vs.INDEX_PLANS]

    def describe_index(self, **kwargs: Any) -> dict[str, Any]:
        plan = vs.index_plan_map()[str(kwargs["index_name"])]
        payload: dict[str, Any] = {"field_name": plan.field_name, "index_type": plan.index_type}
        if plan.metric_type:
            payload["metric_type"] = plan.metric_type
        return payload

    def get_load_state(self, **_: Any) -> dict[str, str]:
        return {"state": "Loaded"}

    def load_collection(self, **kwargs: Any) -> None:
        self._record("load_collection", **kwargs)

    # -- 数据面 -----------------------------------------------------------

    def upsert(self, **kwargs: Any) -> dict[str, Any]:
        partial = bool(kwargs.get("partial_update"))
        rows = kwargs["data"]
        self._record("upsert_partial" if partial else "upsert_full", **kwargs)
        for row in rows:
            chunk_id = int(str(row[vs.CHUNK_PK_FIELD]))
            if partial:
                if chunk_id not in self.rows:
                    raise AssertionError(f"partial_update 打在索引里不存在的行 {chunk_id}")
                self.rows[chunk_id].update(row)
                continue
            missing = [name for name in vs.required_write_fields() if name not in row]
            if missing:
                raise AssertionError(f"整行 upsert 缺必填列 {missing}")
            if vs.SPARSE_FIELD in row:
                raise AssertionError("写入方自带 sparse")
            self.rows[chunk_id] = dict(row)
        return {"upsert_count": len(rows), "ids": [row[vs.CHUNK_PK_FIELD] for row in rows]}

    def query(self, **kwargs: Any) -> list[dict[str, Any]]:
        self._record("query", **kwargs)
        fields = list(kwargs.get("output_fields") or ())
        return [
            {key: row[key] for key in fields if key in row}
            for row in _match_filter(str(kwargs["filter"]), self.rows)
        ]

    def delete(self, **kwargs: Any) -> list[int]:
        self._record("delete", **kwargs)
        removed = [
            int(str(row[vs.CHUNK_PK_FIELD]))
            for row in _match_filter(str(kwargs["filter"]), self.rows)
        ]
        for chunk_id in removed:
            self.rows.pop(chunk_id, None)
        return removed

    # -- 断言辅助 ---------------------------------------------------------

    def _record(self, name: str, **kwargs: Any) -> None:
        self.calls.append((name, kwargs))
        self._log.append(name)

    def partial_upserts(self) -> list[dict[str, Any]]:
        return [
            row
            for label, kwargs in self.calls
            if label == "upsert_partial"
            for row in kwargs["data"]
        ]

    def full_rows(self) -> list[dict[str, Any]]:
        return [
            row for label, kwargs in self.calls if label == "upsert_full" for row in kwargs["data"]
        ]

    def visible_ids(self) -> list[int]:
        return sorted(cid for cid, row in self.rows.items() if row.get("is_active"))


def _dim_of_schema(schema: Any) -> int:
    for item in getattr(schema, "fields", ()):
        if getattr(item, "name", None) == vs.DENSE_FIELD:
            return int(str((getattr(item, "params", None) or {})["dim"]))
    raise AssertionError("建集合的 schema 里没有 dense 列")


def _match_filter(expression: str, rows: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """只认编排会发出的两种 filter。第三种形状 = 编排拼错了，不许猜它的意思。"""
    scoped = _SCOPED_FILTER.match(expression)
    if scoped is not None:
        tenant, version = int(scoped.group(1)), int(scoped.group(2))
        ids = {int(part) for part in scoped.group(3).replace(" ", "").split(",") if part}
        return [
            row
            for row in rows.values()
            if _scoped(row, tenant, version) and row[vs.CHUNK_PK_FIELD] in ids
        ]
    plain = _QUERY_FILTER.match(expression)
    if plain is not None:
        tenant, version = int(plain.group(1)), int(plain.group(2))
        return [row for row in rows.values() if _scoped(row, tenant, version)]
    raise AssertionError(f"未识别的 filter 形状：{expression!r}")


def _scoped(row: dict[str, Any], tenant_id: int, version_id: int) -> bool:
    return bool(row["tenant_id"] == tenant_id and row["version_id"] == version_id)


class _StubEmbedder:
    """按正文长度出向量的假 embedder：长度互不相同，因此错位一定看得见。

    向量第 0 维 = 正文长度，于是「A 块的向量进了 B 行」在
    `test_each_vector_belongs_to_the_row_it_was_computed_from` 里必然红；一个恒定向量
    会让那条断言变成没有前提的装饰。
    """

    def __init__(
        self,
        *,
        spec: EmbeddingSpec,
        log: list[str],
        fail_on_call: int | None = None,
    ) -> None:
        self._spec = spec
        self._log = log
        self._fail_on_call = fail_on_call
        self.calls: list[tuple[str, ...]] = []

    @property
    def spec(self) -> EmbeddingSpec:
        return self._spec

    def embed(self, texts: Any) -> tuple[tuple[float, ...], ...]:
        position = len(self.calls)
        self.calls.append(tuple(texts))
        self._log.append(f"embed:{len(texts)}")
        if self._fail_on_call is not None and position == self._fail_on_call:
            raise RuntimeError("上游 503")
        return tuple(tuple([float(len(text))] + [0.0] * (self._spec.dim - 1)) for text in texts)


def _spec(batch_size: int = BATCH) -> EmbeddingSpec:
    return EmbeddingSpec(model=MODEL, dim=DIM, batch_size=batch_size, timeout_seconds=30.0)


def _plant(
    session: Any,
    *,
    texts: tuple[str, ...] = ("aa", "bbbb"),
    chunk_count: int | None = None,
    grants: tuple[tuple[PrincipalType, str], ...] = ((PrincipalType.USER, "7"),),
) -> SimpleNamespace:
    """种一个「可以被向量化」的现状：租户 / 库 / 文档 / 版本 / 若干块 / 一条授权。

    块默认 `is_active=False`（`write_chunks` 落库时的姿态），断「结算把它翻成真」才有前提。
    """
    tenant = f.make_tenant(session)
    kb = f.make_kb(session, tenant)
    document = f.make_document(session, tenant, kb)
    version = f.make_version(
        session,
        tenant,
        document,
        chunk_count=len(texts) if chunk_count is None else chunk_count,
    )
    chunks = [
        f.make_chunk(session, tenant, version, ordinal=index, text=text, is_active=False)
        for index, text in enumerate(texts)
    ]
    for kind, ref in grants:
        session.add(
            DocumentAcl(
                tenant_id=tenant.id,
                document_id=document.id,
                principal_type=kind.value,
                principal_ref=ref,
                source=AclSource.LEVEL.value,
            )
        )
    session.flush()
    return SimpleNamespace(tenant=tenant, kb=kb, document=document, version=version, chunks=chunks)


def _target_for(world: SimpleNamespace, **overrides: Any) -> VectorWriteTarget:
    values: dict[str, Any] = {
        "tenant_id": world.tenant.id,
        "document_id": world.document.id,
        "version_id": world.version.id,
        "collection": COLLECTION,
        "embedding_model": MODEL,
        "embedding_dim": DIM,
    }
    values.update(overrides)
    return VectorWriteTarget(**values)  # type: ignore[arg-type]


def _target(**overrides: Any) -> VectorWriteTarget:
    """与 `_target_for` 同一批坐标，但脱离库：构造期校验不该需要数据库。"""
    values: dict[str, Any] = {
        "tenant_id": 1,
        "document_id": 1,
        "version_id": 1,
        "collection": COLLECTION,
        "embedding_model": MODEL,
        "embedding_dim": DIM,
    }
    values.update(overrides)
    return VectorWriteTarget(**values)  # type: ignore[arg-type]


def _call(
    session: Any,
    index: _IndexStub,
    embedder: _StubEmbedder,
    target: VectorWriteTarget,
    *,
    now: datetime = _NOW,
) -> Any:
    return vectorize_version(
        session,
        index,  # type: ignore[arg-type]
        target=target,
        embedder=embedder,
        now=now,
        retry=RetryPolicy(max_attempts=1),
        sleeper=lambda _: None,
    )


def _run(
    session: Any,
    *,
    world: SimpleNamespace | None = None,
    index: _IndexStub | None = None,
    embedder: _StubEmbedder | None = None,
    log: list[str] | None = None,
    target: VectorWriteTarget | None = None,
    now: datetime = _NOW,
) -> SimpleNamespace:
    """跑一遍完整编排，把四个当事人一起交回给断言。"""
    resolved_world = world if world is not None else _plant(session)
    resolved_log: list[str] = log if log is not None else []
    resolved_index = index if index is not None else _IndexStub(log=resolved_log)
    resolved_embedder = (
        embedder if embedder is not None else _StubEmbedder(spec=_spec(), log=resolved_log)
    )
    result = _call(
        session,
        resolved_index,
        resolved_embedder,
        target if target is not None else _target_for(resolved_world),
        now=now,
    )
    return SimpleNamespace(
        world=resolved_world,
        index=resolved_index,
        embedder=resolved_embedder,
        log=resolved_log,
        result=result,
    )


def _expect_state_error(
    session: Any,
    world: SimpleNamespace,
) -> VectorWriteStateError:
    """现状不合格：报 409，且索引与 embedding 一条都没碰。"""
    log: list[str] = []
    index = _IndexStub(log=log)
    embedder = _StubEmbedder(spec=_spec(), log=log)

    with pytest.raises(VectorWriteStateError) as caught:
        _call(session, index, embedder, _target_for(world))

    assert index.calls == []
    assert embedder.calls == []
    return caught.value


def _status_and_indexed_at(session: Any, version_id: int) -> tuple[str | None, datetime | None]:
    """逐列读回结算结果：`status` 是 Enum 列，整实体加载会在行加载期抛裸 LookupError。"""
    row = session.execute(
        select(cast(DocumentVersion.status, String()), DocumentVersion.indexed_at).where(
            DocumentVersion.id == version_id
        )
    ).first()
    return None if row is None else (row[0], row[1])


def _active_flags(session: Any, version_id: int) -> list[tuple[int, bool]]:
    return list(
        session.execute(
            select(Chunk.ordinal, Chunk.is_active)
            .where(Chunk.version_id == version_id)
            .order_by(Chunk.ordinal.asc())
        )
    )


def _acl_version(session: Any, world: SimpleNamespace) -> int:
    """现算当前物化集的版本：编排与用例读同一份 `document_acl`，不写第二个口径。"""
    return read_acl_index_state(
        session, tenant_id=world.tenant.id, document_id=world.document.id
    ).acl_version


def _index_row_of(
    world: SimpleNamespace,
    chunk: Any,
    *,
    acl_version: int,
    principals: list[str] | None = None,
    model: str = MODEL,
    is_active: bool = True,
) -> dict[str, Any]:
    """替身在编排读它之前该长成的样子（与 `full_rows()` 写出的形状一致）。"""
    return {
        "chunk_id": chunk.id,
        "tenant_id": chunk.tenant_id,
        "kb_id": world.kb.id,
        "document_id": chunk.document_id,
        "version_id": chunk.version_id,
        "ordinal": chunk.ordinal,
        "text": chunk.text,
        "dense": [0.0] * DIM,
        "principals": ["user:7"] if principals is None else principals,
        "is_active": is_active,
        "embedding_model": model,
        "text_sha256": chunk.text_sha256,
        "acl_version": acl_version,
    }


def _foreign_row(
    world: SimpleNamespace, chunk_id: int, *, version_id: int | None = None
) -> dict[str, Any]:
    """索引里多出来的一行：`delete_chunk_ids` 眼里的 stale。"""
    return {
        "chunk_id": chunk_id,
        "tenant_id": world.tenant.id,
        "kb_id": world.kb.id,
        "document_id": world.document.id,
        "version_id": world.version.id if version_id is None else version_id,
        "ordinal": 99,
        "text": "上一轮留下的行",
        "dense": [0.0] * DIM,
        "principals": ["user:7"],
        "is_active": True,
        "embedding_model": MODEL,
        "text_sha256": "c" * 64,
        "acl_version": 0,
    }


# ---------------------------------------------------------------------------
# 一、target 自己的形状
# ---------------------------------------------------------------------------


def test_the_target_rejects_a_non_positive_coordinate() -> None:
    with pytest.raises(ValueError, match="document_id"):
        _target(document_id=0)


def test_the_target_refuses_a_blank_collection_name() -> None:
    with pytest.raises(ValueError, match="collection"):
        _target(collection="   ")


def test_the_target_refuses_a_collection_name_that_is_not_a_string() -> None:
    """`None` 走不到「strip 后为空」那一条：它会先在 `.strip()` 上变成 AttributeError。

    那是一句指向测试代码的堆栈，不是「哪个字段配错了」——而调用点大概率是把 Settings
    里某个空字段直接塞了进来，报错必须点名 collection。
    """
    with pytest.raises(ValueError, match="collection"):
        _target(collection=None)


def test_the_target_refuses_a_dimension_that_cannot_build_a_collection() -> None:
    with pytest.raises(ValueError, match="embedding_dim"):
        _target(embedding_dim=0)


def test_the_target_refuses_a_bool_disguised_as_a_dimension() -> None:
    """`bool` 是 `int` 的子类，`embedding_dim=True` 过不了 `<= 0` 这一关。

    不单独挡就会建出一个 1 维集合：建得成、写得进、检索不报错，只是毫无区分度——
    这类「形状合法但语义为空」的输入只能在这里拒。
    """
    with pytest.raises(ValueError, match="embedding_dim"):
        _target(embedding_dim=True)


def test_the_target_refuses_an_embedding_model_longer_than_the_column() -> None:
    """超列宽不报错，只是此后等值比较永远对不上——换模型的痕迹就这么没了。"""
    with pytest.raises(ValueError, match=f"列宽 {EMBEDDING_MODEL_MAX_LENGTH}"):
        _target(embedding_model="m" * (EMBEDDING_MODEL_MAX_LENGTH + 1))


def test_the_two_declared_model_name_widths_are_the_same_number() -> None:
    """`target.py` 与 `vectorstore/schema.py` 各声明一次宽度，这里钉住它们不许分叉。

    分叉的形态不是报错而是**晚爆**：这里按宽的那个放行，`prepared_row` 在第 3 批按窄的
    那个拒——半版已经烧完了 embedding，而 MySQL 一条没动。两侧数字今天都是 128，
    这句话的证据只有这一条用例。
    """
    assert EMBEDDING_MODEL_MAX_LENGTH == vs.MODEL_NAME_MAX_LENGTH


def test_the_target_strips_the_model_name_like_the_chunk_target_does() -> None:
    """`" text-embedding-v3 "` 与 `"text-embedding-v3"` 是两个语义空间的名字。"""
    assert _target(embedding_model=f" {MODEL} ").embedding_model == MODEL


# ---------------------------------------------------------------------------
# 二、与 embedder 对账，先于任何 IO
# ---------------------------------------------------------------------------


def test_an_embedder_that_disagrees_on_the_model_never_touches_the_index(
    db_session: Any,
) -> None:
    world = _plant(db_session)
    log: list[str] = []
    index = _IndexStub(log=log)
    embedder = _StubEmbedder(spec=_spec(), log=log)

    with pytest.raises(Exception, match="模型") as caught:
        _call(db_session, index, embedder, _target_for(world, embedding_model="another-v1"))

    assert type(caught.value).__name__ == "ValidationError"
    assert index.calls == []
    assert embedder.calls == []


def test_an_embedder_that_disagrees_on_the_dimension_never_touches_the_index(
    db_session: Any,
) -> None:
    """维度不符不是「少一维」：索引会拒写，而拒写发生在第 3 批而不是开工前。"""
    world = _plant(db_session)
    log: list[str] = []
    index = _IndexStub(log=log)
    embedder = _StubEmbedder(spec=_spec(), log=log)

    with pytest.raises(Exception, match="维度"):
        _call(db_session, index, embedder, _target_for(world, embedding_dim=DIM + 1))

    assert index.calls == []
    assert embedder.calls == []


def test_an_aware_clock_is_refused_before_touching_anything(db_session: Any) -> None:
    world = _plant(db_session)
    log: list[str] = []
    index = _IndexStub(log=log)
    embedder = _StubEmbedder(spec=_spec(), log=log)

    with pytest.raises(ValueError, match="naive UTC"):
        _call(db_session, index, embedder, _target_for(world), now=_NOW.replace(tzinfo=UTC))

    assert index.calls == []


# ---------------------------------------------------------------------------
# 三、MySQL 现状不合格：报 409 且不碰索引
# ---------------------------------------------------------------------------


def test_a_version_the_tenant_does_not_have_is_refused_without_touching_the_index(
    db_session: Any,
) -> None:
    world = _plant(db_session)
    world.version.tenant_id = f.make_tenant(db_session, slug="other").id
    db_session.flush()

    assert "版本" in _expect_state_error(db_session, world).message


def test_a_version_under_another_document_is_refused(db_session: Any) -> None:
    """坐标是调用方声明的，声明错了不许照声明写：那会把块挂进别人的文档。"""
    world = _plant(db_session)
    sibling = f.make_document(db_session, world.tenant, world.kb, title="另一篇")
    world.version.document_id = sibling.id
    db_session.flush()

    assert "文档" in _expect_state_error(db_session, world).message


def test_a_soft_deleted_document_is_not_indexed(db_session: Any) -> None:
    world = _plant(db_session)
    world.document.deleted_at = _NOW - timedelta(minutes=1)
    db_session.flush()

    assert "删除" in _expect_state_error(db_session, world).message


def test_a_version_with_no_chunk_rows_is_refused(db_session: Any) -> None:
    world = _plant(db_session)
    db_session.execute(delete(Chunk).where(Chunk.version_id == world.version.id))
    world.version.chunk_count = 0
    db_session.flush()

    assert "分块" in _expect_state_error(db_session, world).message


def test_a_chunk_count_disagreeing_with_the_rows_is_refused(db_session: Any) -> None:
    """放行半版比不放行糟得多：`version.chunk_count` 是引用与就绪判定的共同依据。"""
    world = _plant(db_session)
    world.version.chunk_count = len(world.chunks) + 1
    db_session.flush()

    error = _expect_state_error(db_session, world)

    assert "chunk_count" in error.message
    assert error.detail["chunk_count"] == 3
    assert error.detail["rows"] == 2


def test_non_dense_ordinals_are_refused(db_session: Any) -> None:
    world = _plant(db_session)
    world.chunks[1].ordinal = 7
    db_session.flush()

    assert "ordinal" in _expect_state_error(db_session, world).message


def test_an_unmaterialized_acl_is_refused_without_touching_the_index(db_session: Any) -> None:
    """缺口要报得出来：全仓今天没有生产者写 `document_acl`，这是 EMBED 最先撞上的 409。"""
    world = _plant(db_session)
    db_session.execute(delete(DocumentAcl).where(DocumentAcl.document_id == world.document.id))
    db_session.flush()
    log: list[str] = []
    index = _IndexStub(log=log)
    embedder = _StubEmbedder(spec=_spec(), log=log)

    with pytest.raises(Exception, match="物化"):
        _call(db_session, index, embedder, _target_for(world))

    assert index.calls == []
    assert embedder.calls == []


# ---------------------------------------------------------------------------
# 四、正文超索引列宽：在烧 embedding 之前整版拒收
# ---------------------------------------------------------------------------


def test_a_block_over_the_index_text_cap_is_refused_before_any_embedding(
    db_session: Any,
) -> None:
    world = _plant(db_session, texts=("短句。", "x" * (vs.TEXT_MAX_LENGTH + 1)))
    log: list[str] = []
    index = _IndexStub(log=log)
    embedder = _StubEmbedder(spec=_spec(), log=log)

    with pytest.raises(ChunkNotIndexableError) as caught:
        _call(db_session, index, embedder, _target_for(world))

    assert embedder.calls == []
    assert index.calls == []
    assert caught.value.detail["ordinal"] == 1
    assert str(vs.TEXT_MAX_LENGTH) in caught.value.message


def test_the_text_cap_is_measured_in_bytes_not_characters(db_session: Any) -> None:
    """字符数远小于上限也可能是超宽：一个汉字 3 字节，判错了要等写索引才炸。"""
    world = _plant(db_session, texts=("字" * 5462,))
    log: list[str] = []
    index = _IndexStub(log=log)
    embedder = _StubEmbedder(spec=_spec(), log=log)

    with pytest.raises(ChunkNotIndexableError):
        _call(db_session, index, embedder, _target_for(world))

    assert len(world.chunks[0].text) < vs.TEXT_MAX_LENGTH
    assert embedder.calls == []


def test_a_block_exactly_at_the_cap_still_goes_through(db_session: Any) -> None:
    """边界取「等于」放行：判成 `>=` 会让一份刚好顶格的文档永远入不了索引。"""
    world = _plant(db_session, texts=("y" * vs.TEXT_MAX_LENGTH,))
    index = _IndexStub(log=[])

    _call(db_session, index, _StubEmbedder(spec=_spec(), log=[]), _target_for(world))

    assert index.rows[world.chunks[0].id]["is_active"] is True


# ---------------------------------------------------------------------------
# 五、plan_vector_sync 是纯函数
# ---------------------------------------------------------------------------


def _source(ordinal: int, *, digest: str) -> ChunkSource:
    return ChunkSource(
        chunk_id=ordinal + 100,
        ordinal=ordinal,
        text=f"正文{ordinal}",
        text_sha256=digest,
    )


def _indexed(
    chunk_id: int,
    *,
    digest: str = "a" * 64,
    model: str = MODEL,
    acl_version: int = 5,
    is_active: bool = True,
) -> vc.IndexedRow:
    return vc.IndexedRow(
        chunk_id=chunk_id,
        text_sha256=digest,
        embedding_model=model,
        is_active=is_active,
        acl_version=acl_version,
    )


def test_the_plan_is_a_pure_function_of_what_it_is_given() -> None:
    sources = (_source(0, digest="a" * 64), _source(1, digest="b" * 64))
    indexed = (_indexed(100, digest="a" * 64),)

    first = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)
    second = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert first == second
    assert first.reused_ordinals == (0,)
    assert first.to_embed_ordinals == (1,)


def test_the_plan_re_embeds_a_row_indexed_by_another_model() -> None:
    """重点 3：换模型时只有索引那一侧的 `embedding_model` 说真话。"""
    sources = (_source(0, digest="a" * 64),)
    indexed = (_indexed(100, digest="a" * 64, model="older-v2"),)

    plan = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert plan.to_embed_ordinals == (0,)
    assert plan.reused_ordinals == ()


def test_the_plan_re_embeds_a_row_whose_text_changed() -> None:
    sources = (_source(0, digest="b" * 64),)
    indexed = (_indexed(100, digest="a" * 64),)

    plan = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert plan.to_embed_ordinals == (0,)


def test_the_plan_does_not_re_embed_a_row_that_was_never_activated() -> None:
    """上一轮放行到一半崩了：摘要与模型都对，只有 `is_active` 停在 False。

    可见性是翻列结算的事，重嵌救不了它——判反了就等于每次中断都重烧整版向量。
    """
    sources = (_source(0, digest="a" * 64),)
    indexed = (_indexed(100, digest="a" * 64, is_active=False),)

    plan = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert plan.to_embed_ordinals == ()
    assert plan.reused_ordinals == (0,)


def test_the_plan_lists_index_rows_mysql_no_longer_has_as_stale() -> None:
    """101 是「正文变了」而不是「MySQL 不再持有」——两种处置不同，不许混成一个集合。"""
    sources = (_source(0, digest="a" * 64), _source(1, digest="b" * 64))
    indexed = (_indexed(100, digest="a" * 64), _indexed(101, digest="a" * 64), _indexed(99))

    plan = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert plan.stale_chunk_ids == (99,)
    assert plan.to_embed_ordinals == (1,)
    assert plan.reused_ordinals == (0,)


def test_the_plan_marks_only_reused_rows_with_a_stale_acl_version() -> None:
    """to_embed 那几行整行重写，主体集本来就带上了；只有复用行需要单独翻。"""
    sources = (_source(0, digest="a" * 64), _source(1, digest="b" * 64))
    indexed = (
        _indexed(100, digest="a" * 64, acl_version=4),
        _indexed(101, digest="a" * 64, acl_version=4),
    )

    plan = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert plan.acl_refresh_ordinals == (0,)


def test_the_plan_leaves_acl_untouched_when_the_version_matches() -> None:
    sources = (_source(0, digest="a" * 64),)
    indexed = (_indexed(100, digest="a" * 64),)

    plan = plan_vector_sync(sources, indexed, embedding_model=MODEL, acl_version=5)

    assert plan.acl_refresh_ordinals == ()


# ---------------------------------------------------------------------------
# 六、写索引的顺序
# ---------------------------------------------------------------------------


def test_the_collection_is_ensured_at_the_target_dimension(db_session: Any) -> None:
    run = _run(db_session)

    created = [kwargs for label, kwargs in run.index.calls if label == "create_collection"]

    assert len(created) == 1
    assert _dim_of_schema(created[0]["schema"]) == DIM


def test_every_written_row_carries_exactly_the_declared_columns(db_session: Any) -> None:
    """重点 9：`section_path` / `heading` / 页码 / `kind` / `sparse` 都不是索引列。

    照 MySQL 的列清单写字面量会被 `prepared_row` 判成未声明字段，钉的是索引 schema。
    后半条断言让「MySQL 有而索引没有」这几列真的在清单里——否则前一条会因两侧同时
    缺失而假绿。
    """
    run = _run(db_session)
    declared = set(vs.required_write_fields())

    assert run.index.full_rows()
    for row in run.index.full_rows():
        assert set(row) == declared
    columns = {column.name for column in Chunk.__table__.columns}
    assert {"section_path", "heading", "page_start", "page_end"} <= columns - declared


def test_the_written_row_takes_its_identity_from_mysql_not_from_the_declaration(
    db_session: Any,
) -> None:
    """`kb_id` 是库内事实：chunk 表没有这一列，只能从 document 行读。"""
    run = _run(db_session)
    row = {item["chunk_id"]: item for item in run.index.full_rows()}[run.world.chunks[0].id]

    assert row["kb_id"] == run.world.kb.id
    assert row["tenant_id"] == run.world.tenant.id
    assert row["version_id"] == run.world.version.id
    assert row["document_id"] == run.world.document.id
    assert row["ordinal"] == 0
    assert row["embedding_model"] == MODEL
    assert row["text_sha256"] == run.world.chunks[0].text_sha256
    assert row["is_active"] is False
    assert row["principals"] == ["user:7"]


def test_each_batch_is_indexed_before_the_next_one_is_embedded(db_session: Any) -> None:
    """重点 5：交错，不是「先算完整版再写」。

    只数调用次数证不了这件事——同样两个 embed 两个 upsert，「先算完再写」也照样通过。
    """
    world = _plant(db_session, texts=("aa", "bbbb", "cccccc", "dddddddd"))
    run = _run(db_session, world=world)

    steps = [token for token in run.log if token.startswith(("embed:", "upsert_full"))]

    assert steps == ["embed:2", "upsert_full", "embed:2", "upsert_full"]


def test_each_vector_belongs_to_the_row_it_was_computed_from(db_session: Any) -> None:
    """错位比失败更坏：A 块的向量进了 B 块，检索照样出结果且看着合理。"""
    world = _plant(db_session, texts=("aa", "bbbb", "cccccc"))
    run = _run(db_session, world=world)

    assert run.index.full_rows()
    for row in run.index.full_rows():
        assert row["dense"][0] == len(row["text"])


def test_the_reused_rows_are_not_embedded_again(db_session: Any) -> None:
    world = _plant(db_session, texts=("aa", "bbbb"))
    log: list[str] = []
    index = _IndexStub(log=log)
    index.rows[world.chunks[0].id] = _index_row_of(
        world, world.chunks[0], acl_version=_acl_version(db_session, world)
    )

    run = _run(db_session, world=world, index=index, log=log)

    assert [text for call in run.embedder.calls for text in call] == ["bbbb"]
    assert run.result.reused_ordinals == (0,)
    assert run.result.embedded_ordinals == (1,)


def test_stale_index_rows_are_deleted_before_the_version_is_activated(db_session: Any) -> None:
    """重点 6：翻列是**最后**一次索引写。反序会让一次失败的删除留下可见的孤儿行。"""
    world = _plant(db_session)
    log: list[str] = []
    index = _IndexStub(log=log)
    index.rows[999_999] = _foreign_row(world, 999_999)

    run = _run(db_session, world=world, index=index, log=log)

    assert run.log[-3:] == ["delete", "query", "upsert_partial"]
    assert 999_999 not in index.rows
    assert run.result.deleted_chunk_ids == (999_999,)


def test_index_rows_of_another_version_are_left_alone(db_session: Any) -> None:
    """旧版本行是回滚依据。混进 stale 就是丢数据，不是清理。"""
    world = _plant(db_session)
    log: list[str] = []
    index = _IndexStub(log=log)
    index.rows[777_777] = _foreign_row(world, 777_777, version_id=world.version.id + 1)

    run = _run(db_session, world=world, index=index, log=log)

    assert index.rows[777_777]["is_active"] is True
    assert run.result.deleted_chunk_ids == ()


def test_a_reused_row_behind_on_acl_version_gets_both_columns_rewritten(db_session: Any) -> None:
    """只翻 principals 不翻 acl_version，下一轮又读成「权限还是旧的」，白重写一整轮。"""
    world = _plant(db_session, texts=("aa",))
    chunk = world.chunks[0]
    log: list[str] = []
    index = _IndexStub(log=log)
    index.rows[chunk.id] = _index_row_of(world, chunk, acl_version=0, principals=["department:9"])

    run = _run(db_session, world=world, index=index, log=log)

    rewritten = [row for row in run.index.partial_upserts() if vs.PRINCIPALS_FIELD in row]
    assert len(rewritten) == 1
    assert set(rewritten[0]) == {vs.CHUNK_PK_FIELD, vs.PRINCIPALS_FIELD, "acl_version"}
    assert rewritten[0]["acl_version"] == run.result.acl_version
    assert index.rows[chunk.id]["acl_version"] == run.result.acl_version
    assert index.rows[chunk.id]["principals"] == ["user:7"]
    assert index.rows[chunk.id]["dense"] == [0.0] * DIM
    assert run.result.acl_refreshed_ordinals == (0,)


def test_a_reused_row_with_current_acl_version_is_not_rewritten(db_session: Any) -> None:
    """内容指纹在这里兑现它的用途：主体集没变就一次重写都不发。"""
    world = _plant(db_session, texts=("aa",))
    chunk = world.chunks[0]
    log: list[str] = []
    index = _IndexStub(log=log)
    index.rows[chunk.id] = _index_row_of(world, chunk, acl_version=_acl_version(db_session, world))

    run = _run(db_session, world=world, index=index, log=log)

    assert [row for row in run.index.partial_upserts() if vs.PRINCIPALS_FIELD in row] == []
    assert run.result.acl_refreshed_ordinals == ()
    assert run.embedder.calls == []


def test_the_visibility_flip_is_the_last_index_write_and_covers_the_whole_version(
    db_session: Any,
) -> None:
    world = _plant(db_session, texts=("aa", "bbbb", "cccccc"))
    run = _run(db_session, world=world)

    label, kwargs = run.index.calls[-1]

    assert label == "upsert_partial"
    assert kwargs["partial_update"] is True
    assert {row["chunk_id"] for row in kwargs["data"]} == {chunk.id for chunk in world.chunks}
    assert all(vs.DENSE_FIELD not in row for row in kwargs["data"])
    assert run.index.visible_ids() == sorted(chunk.id for chunk in world.chunks)


# ---------------------------------------------------------------------------
# 七、中断路径
# ---------------------------------------------------------------------------


def test_a_failure_in_the_second_batch_leaves_nothing_visible(db_session: Any) -> None:
    """重点 7：第 2 批炸掉时，索引里没有可见的本版行，MySQL 三条结算列一条没变。

    不 rollback 就能断——本层只 flush，未提交的内容在同一 Session 里可见而不会进库；
    真去 rollback 会连测试自己种的数据一起抹掉，那三条断言会退化成「什么都没发生」。
    """
    world = _plant(db_session, texts=("aa", "bbbb", "cccccc", "dddddddd"))
    log: list[str] = []
    index = _IndexStub(log=log)
    embedder = _StubEmbedder(spec=_spec(), log=log, fail_on_call=1)

    with pytest.raises(ModelCallError):
        _call(db_session, index, embedder, _target_for(world))

    assert index.visible_ids() == []
    assert "upsert_partial" not in log
    assert _active_flags(db_session, world.version.id) == [
        (0, False),
        (1, False),
        (2, False),
        (3, False),
    ]
    assert _status_and_indexed_at(db_session, world.version.id) == ("pending", None)


def test_the_first_batch_of_a_failed_run_is_already_in_the_index_but_invisible(
    db_session: Any,
) -> None:
    """半版留痕是有意的：重跑时那两行判成 reused，不必再烧一次钱。"""
    world = _plant(db_session, texts=("aa", "bbbb", "cccccc", "dddddddd"))
    index = _IndexStub(log=[])

    with pytest.raises(ModelCallError):
        _call(
            db_session,
            index,
            _StubEmbedder(spec=_spec(), log=[], fail_on_call=1),
            _target_for(world),
        )

    assert sorted(index.rows) == [chunk.id for chunk in world.chunks[:2]]
    assert all(row["is_active"] is False for row in index.rows.values())


def test_the_rerun_of_a_failed_batch_reuses_what_the_index_already_has(
    db_session: Any,
) -> None:
    world = _plant(db_session, texts=("aa", "bbbb", "cccccc", "dddddddd"))
    index = _IndexStub(log=[])
    with pytest.raises(ModelCallError):
        _call(
            db_session,
            index,
            _StubEmbedder(spec=_spec(), log=[], fail_on_call=1),
            _target_for(world),
        )

    rerun = _run(db_session, world=world, index=index, embedder=_StubEmbedder(spec=_spec(), log=[]))

    assert rerun.result.embedded_ordinals == (2, 3)
    assert rerun.result.reused_ordinals == (0, 1)
    assert rerun.index.visible_ids() == sorted(chunk.id for chunk in world.chunks)


# ---------------------------------------------------------------------------
# 八、MySQL 侧结算
# ---------------------------------------------------------------------------


def test_the_version_is_marked_ready_with_the_injected_clock(db_session: Any) -> None:
    run = _run(db_session)

    assert _status_and_indexed_at(db_session, run.world.version.id) == ("ready", _NOW)


def test_the_chunk_rows_are_flipped_active(db_session: Any) -> None:
    run = _run(db_session)

    assert _active_flags(db_session, run.world.version.id) == [(0, True), (1, True)]


def test_the_settlement_leaves_version_activation_alone(db_session: Any) -> None:
    """「向量算完了」不是「这一版对外生效」——版本切换是发布语义。"""
    world = _plant(db_session)
    world.version.is_active = False
    db_session.flush()

    _run(db_session, world=world)

    assert db_session.get(DocumentVersion, world.version.id).is_active is False


def test_the_settlement_does_not_rewrite_the_model_column_of_chunks(db_session: Any) -> None:
    """`chunk.embedding_model` 说的是「该用哪个模型」，顺手改写它等于抹掉换模型的痕迹。

    先把它种成一个别的值再跑：若留着工厂默认值（与 target 同名），这条断言没有前提。
    """
    world = _plant(db_session)
    world.chunks[0].embedding_model = "older-v1"
    db_session.flush()

    _run(db_session, world=world)

    assert db_session.get(Chunk, world.chunks[0].id).embedding_model == "older-v1"


def test_a_settlement_that_changed_no_rows_still_counts_as_ready(
    db_session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pymysql 的 rowcount 是**改变行数**，SQLite 的是**匹配行数**。

    照 rowcount 裁决的实现在本机全绿、上线第一次重放就报「结算没落上」。这里把两条
    bulk UPDATE 的 rowcount 一律压成 0，模拟「值本来就都对」的重放：判定只能来自回读。
    """
    world = _plant(db_session)
    real_execute = db_session.execute
    forced: list[str] = []

    def _zero_rowcount(statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = real_execute(statement, *args, **kwargs)
        table = statement.table.name if isinstance(statement, Update) else None
        if table in {"chunk", "document_version"} and getattr(result, "rowcount", 0):
            forced.append(str(table))
            result.rowcount = 0
        return result

    monkeypatch.setattr(db_session, "execute", _zero_rowcount)

    run = _run(db_session, world=world)

    assert run.result.activated == 2
    assert _status_and_indexed_at(db_session, world.version.id) == ("ready", _NOW)
    assert set(forced) == {"chunk", "document_version"}


def test_a_settlement_that_landed_on_nothing_at_all_is_refused(
    db_session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """回读不是装饰：version 行读不回来时不许把「READY」当成已成立。"""
    world = _plant(db_session)
    real_execute = db_session.execute

    def _swallow_version_statements(statement: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(statement, Update) and statement.table.name == "document_version":
            return real_execute(select(DocumentVersion.id).where(DocumentVersion.id == -1))
        return real_execute(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", _swallow_version_statements)

    with pytest.raises(VectorWriteStateError, match="就绪"):
        _call(
            db_session,
            _IndexStub(log=[]),
            _StubEmbedder(spec=_spec(), log=[]),
            _target_for(world),
        )


def test_a_settlement_that_flipped_no_chunk_rows_is_refused(
    db_session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """chunk.is_active 一条没翻：MySQL 说没就绪，即便 version 行本身能读回。

    与上面「就绪」那条分开：那证的是 version 读不回，本条证的是翻列谓词落空。
    两条走的是结算里两个独立分支，合成一条就有一侧永远红不了。
    """
    world = _plant(db_session)
    real_execute = db_session.execute

    def _swallow_chunk_updates(statement: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(statement, Update) and statement.table.name == "chunk":
            return real_execute(select(Chunk.id).where(Chunk.id == -1))
        return real_execute(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", _swallow_chunk_updates)

    with pytest.raises(VectorWriteStateError, match="可见性"):
        _call(
            db_session,
            _IndexStub(log=[]),
            _StubEmbedder(spec=_spec(), log=[]),
            _target_for(world),
        )


def test_a_replay_of_a_finished_run_embeds_nothing(db_session: Any) -> None:
    """整版重放：全部 reused，仍然把可见性与 READY 结算一遍（幂等）。

    `now` 必须自己往前给——重放的依据是「索引里的现状」，与上一轮的时刻无关，而结算写的
    是本轮注入的时钟。别去读 `version.indexed_at` 推算：`synchronize_session=False` 的
    bulk UPDATE 不回填 ORM 对象，那个属性在测试里永远是 None。
    """
    world = _plant(db_session)
    first = _run(db_session, world=world)
    assert first.result.embedded_ordinals == (0, 1)

    later = _NOW + timedelta(minutes=1)
    second = _run(
        db_session,
        world=world,
        index=first.index,
        embedder=_StubEmbedder(spec=_spec(), log=[]),
        now=later,
    )

    assert second.embedder.calls == []
    assert second.result.embedded_ordinals == ()
    assert second.result.reused_ordinals == (0, 1)
    assert second.index.visible_ids() == sorted(chunk.id for chunk in world.chunks)
    assert _status_and_indexed_at(db_session, world.version.id) == ("ready", later)


def test_the_orchestrator_flushes_but_never_commits(
    db_session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _no_commit() -> None:
        raise AssertionError("本层不许提交，事务边界属于调用方")

    monkeypatch.setattr(db_session, "commit", _no_commit)

    _run(db_session)


# ---------------------------------------------------------------------------
# 九、返回值就是账目
# ---------------------------------------------------------------------------


def test_the_result_counts_match_the_index_after_the_run(db_session: Any) -> None:
    world = _plant(db_session, texts=("aa", "bbbb", "cccccc"))
    log: list[str] = []
    index = _IndexStub(log=log)
    index.rows[555] = _foreign_row(world, 555)

    result = _run(db_session, world=world, index=index, log=log).result

    assert result.version_id == world.version.id
    assert result.embedded_ordinals == (0, 1, 2)
    assert result.reused_ordinals == ()
    assert result.acl_refreshed_ordinals == ()
    assert result.deleted_chunk_ids == (555,)
    assert result.upserted == 3
    assert result.activated == 3
    assert _active_flags(db_session, world.version.id) == [(0, True), (1, True), (2, True)]
