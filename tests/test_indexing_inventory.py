"""真相源那一侧的分块清单：读的范围 + 「读不懂就报，不收拢」。

前三条断的是**读的范围**（`inventory.py` 的口径 1 / 2 / 4）。它们必须被单独钉住，而不是靠
⑥ 的对账 CLI 用例顺带跑到：这三条里任何一条写窄了，对账就少一面证据而**报告照样可能是绿的**——
过滤了 `is_active` 就永远看不见 `stale_visibility`，漏了 `tenant_id` 就把别租户的行读进本篇的
差集，把空清单当错误报会让一篇坏文档带走整轮扫描。

后两条断的是**读的宽严**：`is_active` 落不到 bool 时报 409 不 `bool(...)` 收拢，坐标不合法在
触库前就拒。第四条用的是替身 `execute` 而非真会话，理由写在它自己的 docstring 里（本机两种
方言都把驱动交回的 0/1 先折成 bool，真 SQL 到不了那一支）。这与
`tests/test_vectorstore_client.py` 的替身客户端同一分工——替身只替换「外部交回什么」，
被试的是我们自己那一步的判定。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session as OrmSession

import factories as f
from kb.core.errors import ConflictError, ValidationError
from kb.db.models import Chunk
from kb.services.indexing.inventory import ChunkTruth, read_document_chunk_truth


class _Cursor:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def __iter__(self) -> Any:
        return iter(self._rows)


class _ExecuteStub:
    """只替 `session.execute` 这一步：语句按真模型编译，逐行解包与判定全走真代码。"""

    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows
        self.statements: list[Any] = []

    def execute(self, statement: Any) -> _Cursor:
        self.statements.append(statement)
        return _Cursor(self.rows)


def _seed_two_versions(session: OrmSession) -> SimpleNamespace:
    """一篇文档、两个版本、四块，其中第二版的头一块**已停用**。

    停用行是 `stale_visibility` 唯一的原料（`tests/test_mainline_lite.py` 第 3 条用例真立过
    那个鬼），所以播种时就直接把它写成停用，而不是让某条用例 `UPDATE` 出来——那样其余用例
    断言的「全部版本」就退化成「全部激活版本」，正是这条要挡的形状。
    """
    tenant = f.make_tenant(session, slug="acme")
    kb = f.make_kb(session, tenant, slug="hr")
    document = f.make_document(session, tenant, kb, "差旅报销制度")
    first = f.make_version(session, tenant, document, version_no=1)
    second = f.make_version(session, tenant, document, version_no=2)
    retired = f.make_chunk(session, tenant, second, ordinal=0, is_active=False)
    return SimpleNamespace(
        tenant=tenant,
        document=document,
        versions=(first, second),
        chunks=(
            f.make_chunk(session, tenant, first, ordinal=0),
            f.make_chunk(session, tenant, first, ordinal=1),
            retired,
            f.make_chunk(session, tenant, second, ordinal=1),
        ),
    )


def test_the_truth_read_covers_every_version_and_keeps_retired_chunks(
    db_session: OrmSession,
) -> None:
    """**不许**过滤 `is_active`，也**不许**只取现行版本（口径 2），且按坐标升序。

    谓词必须与索引侧窄读（`vectorstore/client.py:read_indexed_acl_principal_states`）逐字
    对称——一侧筛了另一侧没筛，差集就会把「本来就不该比的行」报成漂移。顺序断的是
    (version_id, ordinal)：报告要把一条漂移落回库里的具体一行，乱序让人逐条重找。
    """
    seed = _seed_two_versions(db_session)
    first, second = seed.versions

    truth = read_document_chunk_truth(
        db_session, tenant_id=seed.tenant.id, document_id=seed.document.id
    )

    assert truth == (
        ChunkTruth(seed.chunks[0].id, first.id, 0, True),
        ChunkTruth(seed.chunks[1].id, first.id, 1, True),
        # 停用行在场且带着它的 `is_active`——这一条就是这个用例的全部内容
        ChunkTruth(seed.chunks[2].id, second.id, 0, False),
        ChunkTruth(seed.chunks[3].id, second.id, 1, True),
    )
    # 负对照：False 是「真读到了停用」，不是「读丢了」——同一批里未停用的三行仍是 True
    assert len(truth) == 4
    assert {row.chunk_id for row in truth if not row.is_active} == {seed.chunks[2].id}


def test_the_truth_read_scopes_by_tenant_even_on_a_shared_document_id(
    db_session: OrmSession,
) -> None:
    """谓词带 `tenant_id`（口径 1）。

    「两个租户各读各的文档」**测不出**这条——两个 document_id 本来就不同。所以这里刻意造
    一行「document 属于租户 A，而 chunk.tenant_id 被写成 B」的漂移行（手工修复 / 绕过服务层
    写入的真形状）：只有谓词带租户，A 才读不到它、B 才只读到它。
    """
    seed = _seed_two_versions(db_session)
    other = f.make_tenant(db_session, slug="other")
    stray = seed.chunks[3]
    # 漂移写成库里的既有事实（`UPDATE` 语句），不去改内存里的 ORM 对象
    db_session.execute(
        update(Chunk).where(Chunk.id.in_([seed.chunks[2].id, stray.id])).values(tenant_id=other.id)
    )
    db_session.flush()

    mine = read_document_chunk_truth(
        db_session, tenant_id=seed.tenant.id, document_id=seed.document.id
    )
    theirs = read_document_chunk_truth(db_session, tenant_id=other.id, document_id=seed.document.id)

    assert [row.chunk_id for row in mine] == [seed.chunks[0].id, seed.chunks[1].id]
    assert [row.chunk_id for row in theirs] == [seed.chunks[2].id, stray.id]
    # 反向锚：`document_id` 单独成谓词时两次读数**完全相同**，上面两条同时变红
    assert {row.chunk_id for row in mine}.isdisjoint({row.chunk_id for row in theirs})


def test_a_document_without_chunks_is_a_fact_not_an_error(db_session: OrmSession) -> None:
    """空清单返回空元组（口径 4）：新文档还没跑 EMBED 是合法中间态。

    在这里抛 409 会让一篇卡住的文档带走整轮扫描——对账是批量工具，每篇都要产出一个结论，
    哪怕结论是 `INCONCLUSIVE`。「读不全」的判定属于比较侧（`TruthSide.complete`）。
    与 `read_acl_index_state` 的第 4 条（空主体集报 409）**刻意不对称**，那边是写入前置条件。
    """
    seed = _seed_two_versions(db_session)
    kb = f.make_kb(db_session, seed.tenant, slug="empty")
    blank = f.make_document(db_session, seed.tenant, kb, "还没入库的制度")

    assert (
        read_document_chunk_truth(db_session, tenant_id=seed.tenant.id, document_id=blank.id) == ()
    )
    # 正对照：同一会话、同一个租户读有分块的那篇照样出四行，所以空不是「会话废了」
    assert (
        len(
            read_document_chunk_truth(
                db_session, tenant_id=seed.tenant.id, document_id=seed.document.id
            )
        )
        == 4
    )


@pytest.mark.parametrize("received", [None, 1, "1"])
def test_a_visibility_the_driver_hands_back_as_not_a_boolean_is_rejected(
    received: object,
) -> None:
    """`is_active` 落不到 `True`/`False` 时报 409，不 `bool(...)` 收拢。

    为什么这里是替身而不是真会话（**实测**，不是省事）：`Boolean.result_processor` 只在
    `dialect.supports_native_boolean` 为假时挂 `int_to_boolean`，而 SQLite 与 MySQL 两个方言
    这一位**都是 False**（`sqlalchemy/dialects/mysql/base.py:2744`，SQLite 侧本机探针实测）——
    于是驱动交回的 0/1/`'yes'` 在到我们手里之前就已经是 bool，加上列声明 NOT NULL，真 SQL
    在本机送不出「非布尔」。剩下的可达形状是「库里那一列其实可空而写路径没盖过值」
    （schema 漂移 / 手工建表），交回的就是 `None`——那也正是三个入参里唯一在真库可能出现的一个。

    这一支要挡的静默错：`bool(None)` 是 `False`，那会把「这行的可见性没人写过」说成
    「这行已停用」，恰好是 `stale_visibility` 最像真话的一种假话。与索引侧同一个 strictness：
    两侧宽严不一致时，报告会系统性偏向「一致」那一侧。
    """
    chunk_id = 41
    session = _ExecuteStub([(chunk_id, 21, 0, received)])

    with pytest.raises(ConflictError, match="不是布尔值") as caught:
        read_document_chunk_truth(session, tenant_id=7, document_id=11)  # type: ignore[arg-type]

    assert str(chunk_id) in caught.value.message
    assert caught.value.detail == {
        "chunk_id": chunk_id,
        "document_id": 11,
        "received": type(received).__name__,
    }
    # 正对照：同一替身交回真布尔值就走完读路径，所以「抛」不是替身本身坏了
    ok = _ExecuteStub([(chunk_id, 21, 0, True)])
    assert read_document_chunk_truth(
        ok,
        tenant_id=7,
        document_id=11,  # type: ignore[arg-type]
    ) == (ChunkTruth(chunk_id, 21, 0, True),)


def test_the_reader_refuses_an_unusable_coordinate_before_touching_the_db() -> None:
    """坐标不合法在触库前就拒，且报错点名是哪个字段。

    `document_id=0` 过 SQL 是「查不到行」，那会被读成「这篇没有分块」——与它对账得出的结论
    是「索引里那些行都是幽灵」，方向恰好是反的。断 `statements == []` 而不是只看抛错：
    先查后验的写法在 SQLite 上照样绿，而真库里那是一次无谓的全表扫描。
    """
    session = _ExecuteStub([])

    for kwargs, field in (
        ({"tenant_id": 0, "document_id": 11}, "tenant_id"),
        ({"tenant_id": 7, "document_id": 0}, "document_id"),
        ({"tenant_id": True, "document_id": 11}, "tenant_id"),
    ):
        with pytest.raises(ValidationError, match=field):
            read_document_chunk_truth(session, **kwargs)  # type: ignore[arg-type]
    assert session.statements == []
