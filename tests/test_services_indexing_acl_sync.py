"""`sync_document_principals`：物化结果 → 索引主体集的编排断言。

替身级而不是真库级，理由与 `test_indexing_vectorize.py` 同一套：这里要证的是**顺序与范围**
（哪几行该发、哪几行不该发、哪一列不许碰），而这三件事在带状态的替身上一眼可读，在真 Lite 上
要靠回包反推。服务端语义（`partial_update` 翻列、撤销可见性窗口）仍归 `..._lite.py`，桩件证的
只是编排没把顺序写反——**桩件全绿不等于服务端已验证**。

签名里没有 `Session`，所以多数用例一行库都不碰：本函数消费的 MySQL 事实全在
`Materialization` 里。只有最后那条走真物化，钉的是「物化算出的版本 == 索引最终落的版本」
这道接缝（分段用例两边同出一个常数，命中是必然，接缝上分叉才抓得住）。

八条重点，各自对应一个会静默出错的形状：

1. **集合不在 / 已建好但零行 / 全部已是目标版本 / 走摘除分支**——四种「零重写」必须分得开，
   压成一个 `rewritten == ()` 就得让人去反推，而其中两种是正常结果、两种值得看一眼。
2. **全版本**（裁决 3）：历史版本与 `is_active=False` 的行一起刷。只刷当前版的形状是「一次
   `VERSION_ACTIVATED` 把旧主体集的行推成可见」，不报错。
3. **principals 与 acl_version 同批**：分两次写会让索引在窗口期自相矛盾，下一轮读成「版本没动」
   于是永不重写——撤销就此常驻。这条只能看 `partial_upserts()` 里每一行的键集合。
4. **空集走 `delete_by_document`**：`rewrite_chunk_principals` 按设计拒空集，而这里空集是正常裁决。
5. **不碰可见性**：`is_active` / `text` / `embedding_model` 一字不动，且**一次整行 upsert 都不发**。
6. **账目闭合**：`index_rows_read == skipped_current + len(rewritten)`，批的成员升序且可复现。
7. **截断读必须炸在重写之前**：漏读的行停在旧主体集，而 `acl_version` 让下一轮读成「已同步」——
   一条自我掩盖的漏刷。守卫在 `client.py`，这里证的是编排没绕开它。
8. **重放是干净空转**：口径 6 说「半版已应用靠重放补齐」，那条承诺的全部依据就是这一条。
9. **切批只有一个实现**：`rewrite_principals_in_batches` 同时服务本层的全文档重写与
   `vectorize._refresh_acl` 的整版校正。两边各写一份迟早漂移，而漂移的形状是「同一篇文档
   有时两批有时一批」，不会有人把那当 bug。
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.orm import Session

from acl_materialize_support import CLOCK, grant_row, seed_document
from kb.core.errors import ConflictError
from kb.db.models.enums import AclLevel
from kb.services.acl.index_state import acl_version_of, read_acl_index_state
from kb.services.acl.materialize import Materialization, materialize_document_acl
from kb.services.indexing.acl_sync import (
    _ACL_REWRITE_MAX_ROWS,
    ACL_REWRITE_BATCH_BYTES,
    AclSyncOutcome,
    _rows_per_batch,
    rewrite_principals_in_batches,
    sync_document_principals,
)
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from stubs import DIM, MODEL, IndexStub

COLLECTION = "kb_chunks_acl"
TENANT = 1
DOCUMENT = 41
VERSION_CURRENT = 71
#: 同一文档的上一版。它在索引里的行必须一起刷——那正是裁决 3 要证的形状
VERSION_HISTORY = 70
STRANGER_DOCUMENT = 42
STRANGER_TENANT = 2

GRANTEES = ("department:100", "user:7")
#: 索引里那一行「上一轮同步到的集合」，与目标集不同，指纹自然不同
PRIOR = ("user:9",)
TARGET_VERSION = acl_version_of(GRANTEES)
PRIOR_VERSION = acl_version_of(PRIOR)


def _materialization(
    refs: tuple[str, ...] = GRANTEES,
    *,
    tenant_id: int = TENANT,
    document_id: int = DOCUMENT,
    rows_written: int = 2,
    rows_deleted: int = 0,
) -> Materialization:
    """按真物化的口径拼一份账目：`emptied` / 空集 / `acl_version is None` 三者同源。

    不直接抄 `materialize_document_acl` 的返回值，是要让「不一致的实例」在本文件里可构造——
    那三者的耦合由 `Materialization.__post_init__` 挡，`test_an_inconsistent_materialization_
    is_unconstructable` 数的正是它该挡住的那三种错法。
    """
    return Materialization(
        tenant_id=tenant_id,
        document_id=document_id,
        principals=refs,
        acl_version=None if not refs else acl_version_of(refs),
        emptied=not refs,
        rows_written=rows_written,
        rows_deleted=rows_deleted,
    )


def _row(
    chunk_id: int,
    *,
    tenant_id: int = TENANT,
    document_id: int = DOCUMENT,
    version_id: int = VERSION_CURRENT,
    acl_version: int = PRIOR_VERSION,
    principals: tuple[str, ...] = PRIOR,
    is_active: bool = True,
    ordinal: int = 0,
) -> dict[str, Any]:
    """一行**完整**的索引行。

    带满字段不是装饰：这一层「不该碰」的列（`is_active` / `text` / `embedding_model` /
    `version_id`）只有先在场，才断得出它没被改。窄到只剩权限两列的用例，会把「顺手整行覆盖」
    这种错洗成看不见——那正是把不可回滚的写做成 partial 的意义所在。
    """
    return {
        "chunk_id": chunk_id,
        "tenant_id": tenant_id,
        "kb_id": 5,
        "document_id": document_id,
        "version_id": version_id,
        "ordinal": ordinal,
        "text": f"正文 {chunk_id}",
        "dense": [0.0] * DIM,
        "principals": list(principals),
        "is_active": is_active,
        "embedding_model": MODEL,
        "text_sha256": f"{chunk_id:064x}",
        "acl_version": acl_version,
    }


def _stub_with(*rows: dict[str, Any]) -> IndexStub:
    """建好集合的替身：本层的现场是「EMBED 早把集合建了，本轮只改权限」。

    必须走 `mark_collection_exists`——直接塞 `rows` 改不到 `_exists`，于是每条用例都以
    INDEX_ABSENT 收场，而那种红看起来像「编排没读到行」，不像「替身少了一步」。
    """
    stub = IndexStub()
    stub.mark_collection_exists()
    for row in rows:
        stub.rows[int(str(row[vs.CHUNK_PK_FIELD]))] = dict(row)
    return stub


#: 多数用例要的就是「一份普通的非空物化账目」。提成模块级单例而不是默认参数求值：
#: 默认值在 import 期算一次，`_materialization` 的口径变了会报成一个与改动无关的错。
#: `Materialization` 是 frozen 的，共享一份没有可变状态风险。
STOCK = _materialization()


def _sync(
    stub: IndexStub,
    materialized: Materialization = STOCK,
    **overrides: Any,
) -> Any:
    return sync_document_principals(
        stub,  # type: ignore[arg-type]
        collection=COLLECTION,
        materialized=materialized,
        **overrides,
    )


def _batches(stub: IndexStub) -> list[list[int]]:
    """每次 partial upsert 覆盖了哪几个主键。批的**划分**本身是被断对象。"""
    return [
        [int(str(row[vs.CHUNK_PK_FIELD])) for row in kwargs["data"]]
        for label, kwargs in stub.calls
        if label == "upsert_partial"
    ]


def _submitted(stub: IndexStub) -> list[dict[str, Any]]:
    return stub.partial_upserts()


# --- 四种「零重写」分别是谁 ----------------------------------------------------


def test_a_missing_collection_reports_absent_without_a_single_rpc() -> None:
    """集合没建 ⇒ 无事可做，且**一条 RPC 都不发**。

    本层不代建集合：它没有维度信息，凭空建一个集合等于把索引 schema 的口径复制到第二个地方。
    「集合不在」因此是一种**独立的**无事可做，不能被「该文档零行」顶掉——后者说明 EMBED 跑过或
    该跑，前者说明整套索引还没起来。
    """
    stub = IndexStub()

    result = _sync(stub)

    assert result.outcome is AclSyncOutcome.INDEX_ABSENT
    assert stub.calls == []
    assert result.rewritten_chunk_ids == ()
    assert result.index_rows_read == 0 and result.batch_count == 0


def test_the_absence_check_precedes_the_emptied_branch() -> None:
    """集合不在时空集也**不发删除**：一个不存在的集合里没有要摘的行。

    顺序反了不会报错，只会让「索引不存在」这件事被一次 no-op 删除掩盖掉——而它是运维唯一
    能看出「这批文档压根还没建索引」的信号。
    """
    stub = IndexStub()

    result = _sync(stub, _materialization(()))

    assert result.outcome is AclSyncOutcome.INDEX_ABSENT
    assert stub.calls == []


def test_an_unindexed_document_is_named_separately_from_an_already_current_one() -> None:
    """集合在、但该文档零行（还没 embed 过 / 重灌未回填）：NOTHING_INDEXED。

    与 ALREADY_CURRENT 分开的价值全在运维那一句「为什么没刷」：前者要去看导入作业，
    后者是真正的空转。压成一个数就都答不出来。
    """
    stub = _stub_with(_row(900, document_id=STRANGER_DOCUMENT))

    result = _sync(stub)

    assert result.outcome is AclSyncOutcome.NOTHING_INDEXED
    assert result.index_rows_read == 0 and result.skipped_current == 0
    assert [name for name, _ in stub.calls] == ["query"]
    assert _submitted(stub) == []


def test_rows_already_at_the_target_version_send_no_rewrite() -> None:
    """skip 的依据是 `acl_version` 是**内容指纹**——换成单调计数这条就变成「撤销永久滞留」。

    断的是「不发 RPC」而不是「发了但没改」：一次多余的 partial update 在真服务端是一次真实的
    segment 写入，靠它兜「值本来就对」等于把重放变成全库重写。
    """
    stub = _stub_with(
        _row(11, acl_version=TARGET_VERSION),
        _row(12, acl_version=TARGET_VERSION, is_active=False),
    )

    result = _sync(stub)

    assert result.outcome is AclSyncOutcome.ALREADY_CURRENT
    assert _submitted(stub) == []
    assert result.index_rows_read == 2 and result.skipped_current == 2
    assert result.rewritten_chunk_ids == ()


# --- 空主体集：摘除，不是重写 --------------------------------------------------


def test_an_empty_principal_set_deletes_the_document_and_never_rewrites() -> None:
    """空集在这里是**裁决**（部门撤销且无作者），不是错误。

    `rewrite_chunk_principals` 按设计拒空集——空数组与「授权还没同步过来」在检索结果上不可
    区分。所以这一支只能走 `delete_by_document`，本仓唯一能表达「无人可见」的形状。
    """
    stub = _stub_with(_row(21), _row(22, version_id=VERSION_HISTORY, is_active=False))

    result = _sync(stub, _materialization(()))

    assert result.outcome is AclSyncOutcome.EMPTIED
    assert _submitted(stub) == []
    assert stub.rows == {}
    # 替身的 delete 回包是列表，所以这个数在本用例里真能算出来；Lite 给字典，恒为 0
    # （`client.py:384`）。断言不靠它——「摘掉了」由 outcome 说
    assert result.deleted_index_rows == 2
    assert result.rewritten_chunk_ids == () and result.batch_count == 0


def test_the_document_predicate_carries_the_tenant() -> None:
    """删除与读的谓词都带 tenant_id，且字面形状钉死。

    `document_id` 是 MySQL 全局主键，不带租户也删得掉——所以这条不是防串数据，是守那条纪律：
    **索引上不许有不带租户范围的批量操作**。写成断言是因为它下一次很容易被「顺手简化」掉。
    """
    expected = f"tenant_id == {TENANT} and document_id == {DOCUMENT}"
    stub = _stub_with(_row(31))

    _sync(stub, _materialization(()))

    assert [kwargs["filter"] for name, kwargs in stub.calls if name == "delete"] == [expected]

    stub = _stub_with(_row(31))
    _sync(stub)
    assert [kwargs["filter"] for name, kwargs in stub.calls if name == "query"] == [expected]


def test_a_stranger_tenants_rows_survive_the_same_shape() -> None:
    """同 document_id 形状、别的租户：一条都不动。

    今天 `document_id` 全局唯一，这个现场造不出来；但谓词丢掉 tenant 的那一刻它就是真的，
    而那时唯一的线索是这一条红。与 `0003` 那条跨层规矩同源。
    """
    mine = _row(41)
    theirs = _row(42, tenant_id=STRANGER_TENANT)
    stub = _stub_with(mine, theirs)

    result = _sync(stub, _materialization(()))

    assert result.outcome is AclSyncOutcome.EMPTIED
    assert list(stub.rows) == [42]
    assert stub.rows[42]["principals"] == list(PRIOR)


# --- 重写：范围、同批、不碰可见性 ----------------------------------------------


def test_every_stale_row_is_rewritten_with_principals_and_version_together() -> None:
    """口径 3 的唯一实证：看**每一行**的键集合，不看调用次数。

    分两次写（一批只带 principals、一批只带 acl_version）在调用次数上完全一样，只有逐行看键
    才分得出来。而那种索引恰好是「主体集是新的、版本记的是旧的」——下一轮读成「没变」。
    """
    stub = _stub_with(_row(51), _row(52), _row(53, acl_version=TARGET_VERSION))

    result = _sync(stub)

    rows = _submitted(stub)
    assert len(rows) == 2
    assert sorted(int(str(row[vs.CHUNK_PK_FIELD])) for row in rows) == [51, 52]
    for row in rows:
        assert sorted(row) == sorted([vs.CHUNK_PK_FIELD, vs.PRINCIPALS_FIELD, "acl_version"])
        assert row["acl_version"] == TARGET_VERSION
        assert list(row[vs.PRINCIPALS_FIELD]) == list(GRANTEES)
    # 已是目标版本的那行没被顺手带上：52 行里出现 51/52/53 就是「skip 没生效」
    assert result.rewritten_chunk_ids == (51, 52)
    assert result.skipped_current == 1 and result.index_rows_read == 3


def test_the_principal_strings_reach_the_index_verbatim() -> None:
    """本层不裁剪、不重新拼串：物化侧算出什么串就写什么串。

    两侧各拼一次是这个接缝最坏的错法——`everyone` 在查询侧展开成 `everyone:*`，索引侧写成
    `everyone` 就永远命中不了，而且不报错，表现是「所有人都查不到」。
    """
    # 升序：排一次是 `normalize_principals` 的事（两侧同一个函数，物化侧也升序），本条要断的是
    # **串本身**没被改。把 `everyone:*` 放在中间会让这条变成在测排序，而不是测拼法
    refs = ("department:100", "everyone:*", "label:7", "user:7")
    stub = _stub_with(_row(61))

    _sync(stub, _materialization(refs))

    assert tuple(_submitted(stub)[0][vs.PRINCIPALS_FIELD]) == refs


def test_history_versions_and_inactive_rows_are_rewritten_too() -> None:
    """裁决 3：按 document_id 读，覆盖全部版本且不看 `is_active`。

    只刷当前版留的形状是——一次 `VERSION_ACTIVATED` 把某个 `is_active=False` 的历史行放行，
    而它的 principals 停在撤销前的集合上。从此可见，且不报错。
    """
    current = _row(71, version_id=VERSION_CURRENT)
    history = _row(72, version_id=VERSION_HISTORY, is_active=False)
    other_document = _row(73, document_id=STRANGER_DOCUMENT)
    stub = _stub_with(current, history, other_document)

    result = _sync(stub)

    assert result.rewritten_chunk_ids == (71, 72)
    assert stub.rows[72]["principals"] == list(GRANTEES)
    assert stub.rows[72]["acl_version"] == TARGET_VERSION
    # 别人的文档一条不碰：这一行同时钉住读谓词与写集合，只断前者会放行「读了但多写了」
    assert stub.rows[73]["principals"] == list(PRIOR)
    assert stub.rows[73]["acl_version"] == PRIOR_VERSION


def test_a_rewrite_touches_no_column_outside_the_acl_three() -> None:
    """口径 5：不碰 `is_active` / 正文 / 模型，且一次整行 upsert 都不发。

    「给一个未发布版本收权」若顺手放行了它，就比漏刷更坏。而整行覆盖会把替身里那行的
    `text_sha256` 与 `dense` 一起改掉——那是权限作业绝不该有的副作用。
    """
    planted = _row(81, is_active=False, ordinal=3)
    snapshot = dict(planted)
    stub = _stub_with(planted)

    _sync(stub)

    assert [name for name, _ in stub.calls if name == "upsert_full"] == []
    assert stub.rows[81] == {
        **snapshot,
        "principals": list(GRANTEES),
        "acl_version": TARGET_VERSION,
    }


# --- 批：体积推导、上限永不触发 ------------------------------------------------


def test_a_small_budget_splits_the_rewrite_and_keeps_the_partition_reproducible() -> None:
    """批的成员必须可复现：服务端回包顺序不是契约，而「上次崩在第几批」要从日志读出来。

    三条一起断才成立：批数 > 1（真切开了）、并集 == 全集（没漏）、两两不相交（没重）。
    只断批数会放行「同一批发了两遍」。
    """
    stub = _stub_with(*[_row(1000 + index) for index in range(7)])

    result = _sync(stub, batch_bytes=90)  # 每行 71 字节 ⇒ 一批 1 行

    batches = _batches(stub)
    assert len(batches) == 7 and result.batch_count == 7
    flat = [chunk_id for batch in batches for chunk_id in batch]
    assert sorted(flat) == list(result.rewritten_chunk_ids) == list(range(1000, 1007))
    assert len(set(flat)) == len(flat)
    assert all(len(batch) == 1 for batch in batches)


def test_a_hundred_chunks_stay_in_one_batch_at_the_default_budget() -> None:
    """默认预算下小主体集的文档一批刷完：按体积推的意义就在这儿。

    写死 256 行的实现也能过这条，但下一条过不了——两合一起才把「常数」挤掉。
    """
    stub = _stub_with(*[_row(2000 + index) for index in range(100)])

    result = _sync(stub)

    assert result.batch_count == 1 and len(_batches(stub)) == 1
    assert len(result.rewritten_chunk_ids) == 100


def test_the_row_cap_stays_strictly_under_the_client_hard_limit() -> None:
    """本层的批上限必须**严格小于** `rewrite_chunk_principals` 的入参上限。

    等号或超过时，「运维把 batch_bytes 调大」会让第一批发出即被拒——一个只在配置动过时才炸的
    形状，比直接不切批更坏。另一半要证的是上限在本层永不触发：恰好 `_ACL_REWRITE_MAX_ROWS` 行
    时仍然只有一批、且没有被客户端拒。
    """
    assert _ACL_REWRITE_MAX_ROWS < vc.DEFAULT_QUERY_PAGE_LIMIT

    stub = _stub_with(*[_row(10_000 + index) for index in range(_ACL_REWRITE_MAX_ROWS)])

    result = _sync(stub)

    assert result.batch_count == 1
    assert len(_batches(stub)[0]) == _ACL_REWRITE_MAX_ROWS


def test_the_row_clamp_decides_the_split_before_the_byte_budget_does() -> None:
    """把预算抬到天上，批数仍然由行数上限决定：**clamp 不是装饰**。

    只有这一条能让「去掉 `min(..., _ACL_REWRITE_MAX_ROWS)`」变红——上面那条在 clamp 被去掉后
    照样绿（1024 行本来就装得进一批）。少了这条，那个上限就是一段没人消费的常数，下一次
    「统一口径」就会把它删掉，而它挡的是「一次 RPC 崩了要重来多少行」。
    """
    stub = _stub_with(*[_row(20_000 + index) for index in range(_ACL_REWRITE_MAX_ROWS + 1)])

    result = _sync(stub, batch_bytes=ACL_REWRITE_BATCH_BYTES * 1_000)

    batches = _batches(stub)
    assert result.batch_count == 2 and len(batches) == 2
    assert [len(batch) for batch in batches] == [_ACL_REWRITE_MAX_ROWS, 1]
    assert batches[1] == [20_000 + _ACL_REWRITE_MAX_ROWS]


def test_a_maximal_principal_set_still_batches_in_more_than_one_row() -> None:
    """`ACL_REWRITE_BATCH_BYTES` 取 1MiB 的全部理由：最坏主体集下单批也装得下不止一行。

    按 `PRINCIPAL_MAX_CAPACITY` x `PRINCIPAL_REF_MAX_LENGTH` 算，一行 ≤ ~131KB，于是
    「一批一行」的退化永远出不来。预算调小到单行以下时**允许**退化成一——那已经是这一层能做到
    的最小粒度，再往下只能拒参数，而对一个只想把包切小的调整没有好处。
    """
    widest = tuple(
        f"user:{index}".ljust(vs.PRINCIPAL_REF_MAX_LENGTH, "7")
        for index in range(vs.PRINCIPAL_MAX_CAPACITY)
    )
    assert max(len(ref) for ref in widest) == vs.PRINCIPAL_REF_MAX_LENGTH

    at_default = _rows_per_batch(widest, batch_bytes=ACL_REWRITE_BATCH_BYTES)
    assert 8 <= at_default <= _ACL_REWRITE_MAX_ROWS
    assert _rows_per_batch(widest, batch_bytes=1) == 1


def test_a_nonpositive_budget_is_refused_before_the_first_data_rpc() -> None:
    """`batch_bytes < 1` 炸在**读之前**：先读完整篇文档的权限版本再报错，是白花一趟 RPC。

    现场刻意选成「全部已是目标版本」——不前置的话，这一趟本来会干净地返回 ALREADY_CURRENT，
    坏参数就只会在下一次真的有行要刷时才暴露，而那时已经分不清是不是配置改动引起的。
    """
    stub = _stub_with(_row(301, acl_version=TARGET_VERSION))

    with pytest.raises(ValueError, match="批体积预算"):
        _sync(stub, batch_bytes=0)

    assert stub.calls == []


# --- 守卫与账目 ----------------------------------------------------------------


def test_a_truncated_read_aborts_before_any_rewrite() -> None:
    """截断读必须炸掉，不能只刷读到的那几行。

    漏读的行停在旧主体集，而 `acl_version` 让下一轮判定读成「已经同步过了」——一条自我掩盖的
    漏刷。守卫在 `read_indexed_acl_states` 里，这条证的是编排**没绕开**它（换了 filter 或自己
    拼 query 都会让这里变绿而守卫变成死代码）。
    """
    stub = _stub_with(_row(401))

    with pytest.raises(ConflictError, match="可能还有未读到的行"):
        _sync(stub, page_limit=1)

    assert _submitted(stub) == []


def test_the_account_closes_over_a_mixed_document() -> None:
    """`index_rows_read == skipped_current + len(rewritten)`，且批数与粒度自洽。

    只报「跳过了 5 行」分不清是 5/5 还是 5/500——剩下那 495 行到底刷没刷，是这个数在说。
    """
    rows = [
        _row(500 + index, acl_version=TARGET_VERSION if index % 3 == 0 else PRIOR_VERSION)
        for index in range(9)
    ]
    stub = _stub_with(*rows)

    result = _sync(stub)

    assert result.index_rows_read == 9
    assert result.index_rows_read == result.skipped_current + len(result.rewritten_chunk_ids)
    assert result.skipped_current == 3 and len(result.rewritten_chunk_ids) == 6
    assert result.batch_count == 1
    assert result.deleted_index_rows == 0
    assert result.document_id == DOCUMENT


def test_rewritten_ids_are_ascending_and_the_partition_is_a_function_of_content() -> None:
    """主键升序，且**同样的现场两次跑产出同样的调用序列**。

    插入序刻意是降序：如果实现照抄回包顺序，两次跑的划分可能不同（dict 序由插入决定），
    「上次崩在第几批」就从日志里读不出来了。
    """
    stub = _stub_with(*[_row(600 - index) for index in range(5)])

    first = _sync(stub)
    first_calls = [
        (name, kwargs["data"]) for name, kwargs in stub.calls if name == "upsert_partial"
    ]

    again = _stub_with(*[_row(600 - index) for index in range(5)])
    second = _sync(again)
    second_calls = [
        (name, kwargs["data"]) for name, kwargs in again.calls if name == "upsert_partial"
    ]

    assert first.rewritten_chunk_ids == (596, 597, 598, 599, 600)
    assert first.outcome is AclSyncOutcome.REWRITTEN
    assert second.rewritten_chunk_ids == first.rewritten_chunk_ids
    assert second_calls == first_calls


def test_replaying_the_sync_is_a_clean_noop() -> None:
    """重放补齐「半版已应用」：第二轮读回全是目标版本，一条 RPC 都不发。

    口径 6 说索引没有事务、半版是常态，能兜住它的**只有**这一条。要记住它的边界：作业永久失败
    （409 一族照烧 `max_attempts`）时那份残留不会自愈，而本仓没有「索引主体集 ≠ MySQL」的对账
    探针——别把这条记成「重试兜住了」。
    """
    stub = _stub_with(_row(701), _row(702, version_id=VERSION_HISTORY, is_active=False))

    first = _sync(stub)
    second = _sync(stub)

    assert first.outcome is AclSyncOutcome.REWRITTEN
    assert second.outcome is AclSyncOutcome.ALREADY_CURRENT
    assert second.rewritten_chunk_ids == ()
    assert len(_submitted(stub)) == 2  # 第二轮没有新增任何 partial 行


def test_an_inconsistent_materialization_is_unconstructable() -> None:
    """`emptied` / 空 `principals` / `acl_version is None` 三者必须同时成立。

    三种错法各自的后果不同，但都不该走到本函数：`emptied=False` + 空集会落进重写分支，被索引层
    以「主体集合为空」拒掉，报错指向索引而不是刚构造出的对象；带主体却 `emptied=True` 会**摘掉整篇
    文档**——比漏刷更坏的方向；`acl_version=None` + 非空集则写出「主体集改了、版本没记」的行，
    正是口径 3 说的那类自相矛盾的索引。
    """
    shapes = [
        # 三种错法各只坏一个字段——一起坏的话，红的那条说不清是哪道守卫在说话
        {"principals": (), "acl_version": None, "emptied": False},
        {"principals": GRANTEES, "acl_version": TARGET_VERSION, "emptied": True},
        {"principals": GRANTEES, "acl_version": None, "emptied": False},
    ]

    for shape in shapes:
        with pytest.raises(ValueError, match="三者不一致"):
            Materialization(
                tenant_id=TENANT,
                document_id=DOCUMENT,
                rows_written=0,
                rows_deleted=0,
                **shape,  # type: ignore[arg-type]
            )
    # 不留 stub：构造期就拦住的错**没有**「同步跑了但没写」这一步可断，那条断言是空的。
    # 「守卫先于第一条数据面 RPC」由 `test_a_nonpositive_budget_...` 在真调用上钉


def test_the_coordinates_come_from_the_materialization() -> None:
    """`tenant_id` 取自物化，不是第二个入参：传错的租户读回一份空集，然后报一次干净的「无需重写」。

    这里让两个坐标都落在替身里**没有**的那一格，于是唯一可能的解释就是谓词用的是 materialized
    那一对——反过来说，如果实现另收一个 tenant 参数，这条会放行错误行为，所以它也是签名哨件。
    """
    stub = _stub_with(_row(901))

    result = _sync(stub, _materialization(tenant_id=STRANGER_TENANT, document_id=STRANGER_DOCUMENT))

    assert result.outcome is AclSyncOutcome.NOTHING_INDEXED
    assert result.document_id == STRANGER_DOCUMENT
    assert stub.rows[901]["acl_version"] == PRIOR_VERSION


# --- 接缝：真物化喂进来的那一路 --------------------------------------------------


def test_a_real_materialisation_lands_the_versions_the_reader_reports(
    db_session: Session,
) -> None:
    """全链唯一一条：`materialize_document_acl` 的产出直接驱动索引同步。

    替身级用例两边同出一个常数，命中是必然；只有这一条能证「写进索引的版本号 ==
    `read_acl_index_state` 读回的那一个」——那是 EMBED 与 ACL_RECOMPUTE 共用的判定依据，
    分叉了就是两边各自的测试都绿、撤销照样不生效。
    """
    tenant, _kb, document, author, dept = seed_document(db_session, level=AclLevel.DEPARTMENT)
    grant_row(db_session, tenant.id, document.id, "label", "7")
    materialized = materialize_document_acl(
        db_session, tenant_id=tenant.id, document_id=document.id, now=CLOCK
    )
    state = read_acl_index_state(db_session, tenant_id=tenant.id, document_id=document.id)
    stub = _stub_with(
        _row(
            1001,
            tenant_id=tenant.id,
            document_id=document.id,
            version_id=VERSION_CURRENT,
        ),
        _row(
            1002,
            tenant_id=tenant.id,
            document_id=document.id,
            version_id=VERSION_HISTORY,
            is_active=False,
        ),
    )

    result = _sync(stub, materialized)

    # 主体串的**形状**由真 `principal_ref` 产出，不是用例自己拼的：查询侧从整数列展开出
    # `department:{id}`，物化侧写成别的形状就写得进索引而永远召不回（裁决 2 的实证）
    assert set(materialized.principals) == {
        f"department:{dept.id}",
        "label:7",
        f"user:{author.id}",
    }
    assert materialized.acl_version == state.acl_version
    assert materialized.principals == state.principals
    assert result.outcome is AclSyncOutcome.REWRITTEN
    assert result.rewritten_chunk_ids == (1001, 1002)
    for chunk_id in (1001, 1002):
        assert stub.rows[chunk_id]["principals"] == list(state.principals)
        assert stub.rows[chunk_id]["acl_version"] == state.acl_version
        # 种子里的 kb / 版本坐标没被本层消费：改的只有权限那三列
        assert stub.rows[chunk_id]["kb_id"] == 5
        assert stub.rows[chunk_id]["is_active"] is (chunk_id == 1001)


# --- 共享切批 helper：两个调用点必须同源 -----------------------------------------


def _rewrite(stub: IndexStub, chunk_ids: tuple[int, ...], **overrides: Any) -> int:
    values: dict[str, Any] = {
        "collection": COLLECTION,
        "chunk_ids": chunk_ids,
        "principals": GRANTEES,
        "acl_version": TARGET_VERSION,
    }
    values.update(overrides)
    return rewrite_principals_in_batches(stub, **values)  # type: ignore[arg-type]


def test_the_shared_batcher_refuses_an_empty_principal_set_before_any_rpc() -> None:
    """空**主体集**在这里是炸，不是「发一批空数组」：后者让整版块对所有人静默失踪。

    与 `sync_document_principals` 的 emptied 分支处置相反（那边走 `delete_by_document`）。
    区别在于调用方有没有明说「这是裁决」——helper 只收到一串主键，分不出「无人可见」与
    「上层算错了」，只能拒。客户端那层也拒，但那时本层已经读过一轮索引，账目就分不清谁拒的。
    """
    stub = _stub_with(_row(1201))

    with pytest.raises(ValueError, match="主体集为空"):
        _rewrite(stub, (1201,), principals=())

    assert stub.calls == []


def test_the_shared_batcher_sends_nothing_for_no_rows_but_still_checks_the_budget() -> None:
    """零行是正常分支（零批），坏预算不是。

    两条一起断，是因为「`if not chunk_ids: return 0` 提前返回」看起来只是省一趟循环，实际把
    「参数守卫排在任何 RPC 之前」这条口径从 helper 里挖走了：于是 `batch_bytes=0` 在这一版恰好
    没行要刷时安静过去，等到下一版真有行才炸，而那时已经分不清是不是配置改动引起的。
    """
    stub = _stub_with(_row(1202))

    assert _rewrite(stub, ()) == 0
    assert [name for name, _ in stub.calls if name == "upsert_partial"] == []
    with pytest.raises(ValueError, match="批体积预算"):
        _rewrite(stub, (), batch_bytes=0)


def test_the_document_sync_and_the_batcher_split_the_same_way() -> None:
    """EMBED 那一支（`vectorize._refresh_acl`）手上没有 `Materialization`，只能用这个 helper。

    两边各写各的切分时谁都不会红——表现是「同一篇文档有时两批有时一批」，而没人把那当 bug。
    钉的是**划分相同**，不是批数相等：后者在两边都退化成一批时也成立。
    """
    ids = tuple(1300 + index for index in range(7))
    via_sync = _stub_with(*[_row(chunk_id) for chunk_id in ids])
    via_helper = _stub_with(*[_row(chunk_id) for chunk_id in ids])

    result = _sync(via_sync, batch_bytes=90)
    batches = _rewrite(via_helper, ids, batch_bytes=90)

    assert result.batch_count == batches == 7
    assert _batches(via_sync) == _batches(via_helper)
