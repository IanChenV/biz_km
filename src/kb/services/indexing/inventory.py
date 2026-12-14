"""真相源那一侧的分块清单：对账在 MySQL 这一边的唯一输入。

为什么落在 `services/indexing` 而不是 `evaluation/`：本仓只有这一层**允许**在签名里出现
`Session` 与模型类（分块层刻意不允许，见 `services/chunking` 的模块 docstring），而对账内核
要维持「纯函数 + 只吃值对象」才谈得上被离线用例逐格钉死。所以读库的一步留在这里，
`evaluation/reconcile.py` 收的是它产出的元组。这不是「顺手找个放得下的地方」——把
`Session` 塞进评测层会同时破掉 ③ 的三条层界门禁与「评测内核只向下依赖」那条定案。

与 `vectorize.py` 的分工要说清，别读成同一件事的两种写法：那边是**写入协议的一部分**，
它按 version 取数、要 `text` 与 `text_sha256`（判「向量可复用」），并且要求版本行存在；
这边是**只读的对账投影**，按 document 取数（覆盖全部版本），只要坐标与可见性。
把两者合成一个读者，等于让「重嵌一版」与「核对整篇」共用一份谓词——而它们对 `is_active`
与版本范围的要求恰好相反。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import select

from kb.core.errors import ConflictError
from kb.db.models import Chunk
from kb.services.acl.guards import positive_id

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


@dataclass(frozen=True, slots=True)
class ChunkTruth:
    """一行分块在真相源里的坐标与可见性。

    **刻意不含 `text_sha256` / `embedding_model` / `text`**：正文与向量的分叉归
    `plan_vector_sync` 管，对账只管权限与可见性。两组事实挤进同一个值对象，报告就分不清
    「向量过期」与「权限残留」，而那两件事该动的东西完全不同（重跑 EMBED 对重跑
    ACL_RECOMPUTE）。正文更不进：对账 CLI 的输出要能贴进工单，R3 那条纪律在这儿同样成立。

    `version_id` 与 `ordinal` 不进比较口径（比较的是 `(acl_version, principals, is_active)`
    三元组与主键集），它们只进**报告**——一条漂移要能被人在库里找到那一行。
    """

    chunk_id: int
    version_id: int
    ordinal: int
    is_active: bool


def read_document_chunk_truth(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
) -> tuple[ChunkTruth, ...]:
    """某文档**全部版本**在 `chunk` 表里的行，按 (version_id, ordinal) 升序。

    四条口径：

    1. **谓词带 tenant_id。** 文档 id 是全局自增的，只按 document_id 查等于把别的租户的
       分块读进本次对账——与 `read_acl_index_state` 第 1 条、`_require_target` 同一族规矩。
       走 `ix_chunk_tenant_document`，不需要额外索引。
    2. **不过滤 `is_active`，也不限定现行版本。** 谓词必须与索引侧
       （`vectorstore/client.py:read_indexed_acl_principal_states`）逐字对称，否则「一侧筛了
       另一侧没筛」会被 diff 成漂移。更重要的是：`is_active` 恰是 `stale_visibility` 那条要
       找的列，在这里当过滤条件用，那个形状就永远进不了视野——而它是
       `tests/test_mainline_lite.py` 第 3 条用例真立过的鬼。
    3. **逐列取数，不加载实体。** `chunk.kind` 是 `Enum` 列，枚举外的值在行加载期是两种坏法
       （规矩 11）：SQLite 抛裸 `LookupError`（`sqlalchemy/sql/sqltypes.py:1895`）而
       `core/errors.py` 只映射 `AppError`——对账会炸成「未知异常」，而它正是被派来找数据
       不一致的；MySQL 静默折成空串（规矩 11 的另一支）——连这声炸都没有。四列里没有
       `kind`，连 `cast(..., String())` 都不必（CLAUDE.md 规矩 11 三种出路里的第一种）。
    4. **空清单返回空元组，不报错。** 「有主体集但一块都没有」是合法中间态（新文档还没跑
       EMBED，或上一版刚被摘掉）。在这里抛 409 会让一篇卡住的文档带走整轮扫描的读数——
       对账是批量工具，它的每篇文档都要产出一个结论，哪怕那个结论是 `INCONCLUSIVE`。
       「读不全」的判定属于比较侧（`TruthSide.complete`），不属于读侧。
       这一条与 `read_acl_index_state` 的第 4 条（空主体集报 409）**刻意不对称**：那边的空集
       意味着「不能放行索引行」，是写入前置条件；这边的空集只是一个待比较的事实。

    `is_active` 落不到 `True`/`False` 时报 409 而不是 `bool(...)` 收拢：列声明 NOT NULL，
    读出 `None` 只能是绕过写路径的手工行，而 `bool(None)` 是 `False`——那会把「这行的可见性
    没人写过」说成「这行已停用」，恰好是 `stale_visibility` 最像真话的一种假话。与索引侧
    `_read_bool` 同一个 strictness，两侧宽严不一致时报告会偏向「一致」那一侧。
    """
    positive_id(tenant_id, name="tenant_id")
    positive_id(document_id, name="document_id")

    rows = session.execute(
        select(Chunk.id, Chunk.version_id, Chunk.ordinal, Chunk.is_active)
        .where(
            Chunk.tenant_id == tenant_id,
            Chunk.document_id == document_id,
        )
        .order_by(Chunk.version_id, Chunk.ordinal)
    )
    truth: list[ChunkTruth] = []
    for chunk_id, version_id, ordinal, is_active in rows:
        if not isinstance(is_active, bool):
            raise ConflictError(
                f"分块 {chunk_id} 的 is_active 不是布尔值，真相源读不出可见性",
                detail={
                    "chunk_id": chunk_id,
                    "document_id": document_id,
                    "received": type(is_active).__name__,
                },
            )
        truth.append(
            ChunkTruth(
                chunk_id=chunk_id,
                version_id=version_id,
                ordinal=ordinal,
                is_active=is_active,
            )
        )
    return tuple(truth)


__all__ = ["ChunkTruth", "read_document_chunk_truth"]
