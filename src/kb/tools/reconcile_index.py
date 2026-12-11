"""索引 ≠ 真相源的对账 CLI。只读、零写、零文件产出。

`services/indexing/acl_sync.py` 口径 6 记着一条已经认下来的账：索引没有事务，
ACL_RECOMPUTE **永久失败**时那份残留不会自愈。在那之前那句「重试兜住了」只是推理——
这个命令把它变成可证伪的读数：逐篇文档比对 MySQL 与索引，报 `ok / drift / inconclusive`。

判定住在 `evaluation/reconcile.py`（纯函数，可离线逐格钉死），这里只做三件事：
枚举、读数、渲染。所以本文件的正确性问题是「读的形状对不对、异常有没有被说成一致」，
而不是「四类漂移的判据对不对」。

五条会写错的口径：

1. **只读**。两条读路都是 SELECT / `query`，没有任何写点，也没有 `session.commit()`
   （`tests/test_tools_reconcile_index.py` 用 `before_execute` 事件把「出现了非 SELECT
   语句」直接变成失败）。对账工具一旦会写，它就成了一次未授权的修复，而「该不该补排
   ACL_RECOMPUTE」是 P6 授权入口的决定。
2. **配置只从进程环境读，且不读 `.env`**（`Settings(_env_file=None)`）。与
   `probe_embeddings.py` 第 1 条同一个理由：文件里躺着的是运行时那套地址，探针与对账
   要回答的是「我现在连的这套是什么状态」，混用的坏形状是安静的——读数看起来完全正常。
3. **失败翻译成 `complete=False`，不是翻译成「没漂移」**。任一篇读炸了（409 / 连接断 /
   集合不存在）都要留下一份 `inconclusive` 的报告并继续扫下一篇：对账是批量工具，
   一篇坏文档带走整轮读数等于把「这次没查完」说成「这次查完了」。
4. **异常文本只透传我们自己写的话**。`AppError` 的 `message` 是本仓措辞（`detail` 不进
   报告），其余异常只取**类型名**——pymysql 的 `Access denied for user ...` 带账号名，
   Milvus 的报错带集合内部结构，而这份报告是要被贴进工单的。这是 R3 那条纪律的同一侧。
5. **交叉计数是辅助，不是判据**。`count_chunks` 给的是「本租户索引里一共多少行」，
   逐文档读到行数之和与它的差额能说明「本次枚举面漏了东西」（硬删过的文档留下的孤儿行
   就是这么露出来的），但差额本身定位不到是哪一篇，所以它不进 `Verdict`。

`print` / `sys.stdout` 在这里是允许的：这是 CLI，不是可测内核（`workers/loop.py` 那条
限制不适用于 `tools/`）。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from ..core.config import Settings
from ..core.errors import AppError
from ..db.models import Document
from ..evaluation.reconcile import (
    DriftKind,
    IndexSide,
    ReconcileReport,
    TruthSide,
    Verdict,
    reconcile_document,
)
from ..services.acl.index_state import read_acl_index_state
from ..services.indexing.inventory import read_document_chunk_truth
from ..vectorstore.client import (
    count_chunks,
    open_client,
    read_indexed_acl_principal_states,
)

if TYPE_CHECKING:
    from pymilvus import MilvusClient

#: 报告里逐篇最多列几条漂移。再多也只说明「这一篇该整版重刷」，逐条罗列对处置没有帮助，
#: 而一份能贴进工单的输出不该随文档体积无限增长。截断会被明写出来（不静默截尾）。
MAX_LISTED_DRIFTS = 8

#: 退出码。三态与 `probe_embeddings.py` 同构：绿 / 有非绿 / 这次什么都没量到。
EXIT_GREEN = 0
EXIT_NOT_GREEN = 1
EXIT_UNAVAILABLE = 2


@dataclass(frozen=True, slots=True)
class DocumentScan:
    """一篇文档的账。`notes` 是**读路径**的账（哪一侧没读成、报的是什么），
    `report.reasons` 是**判定**的账——两者分开，因为「我没读到」和「读到但证不出」
    运维要做的事不同（前者修连接或修数据，后者补排一次作业）。
    """

    document_id: int
    report: ReconcileReport
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ScanOutcome:
    """一轮扫描的账目。`index_total` 为 `None` 表示辅助计数没拿到可用值（口径 5）。"""

    tenant_id: int
    collection: str
    scans: tuple[DocumentScan, ...]
    index_total: int | None
    index_rows_read: int

    @property
    def counts(self) -> dict[Verdict, int]:
        tally = dict.fromkeys(Verdict, 0)
        for scan in self.scans:
            tally[scan.report.verdict] += 1
        return tally


def build_context(**overrides: object) -> Settings:
    """对账的配置口径：进程环境变量优先，且**不读 `.env`**（第 2 条）。"""
    values: dict[str, Any] = {"_env_file": None, **overrides}
    return Settings(**values)


@contextmanager
def open_connections(
    settings: Settings,
    *,
    session: Session | None = None,
    client: MilvusClient | None = None,
) -> Iterator[tuple[Session, MilvusClient]]:
    """真开一对连接；**注入的那些不关**（谁开的谁关，用例要能在调用后接着断言）。

    MySQL 走 `mysql_sync_dsn`（同步驱动），与 `services/indexing` 那条「同步 `Session`」
    的边界同源——对账是运维进程里跑的一次性扫描，不是 Web 请求路径。

    `finally` 只关**我们自己造出来的**那一对（判据是 `engine is not None`）。注入的会话若被
    顺手关掉，用例就得在「扫描刚跑完」那一刻重新开一条才能断言库里的形状，而那正是这套接缝
    要省掉的仪式。
    """
    engine = None
    owned = session
    if owned is None:
        engine = create_engine(settings.mysql_sync_dsn)
        owned = sessionmaker(bind=engine)()
    index = client if client is not None else open_client(settings)
    try:
        if owned is None:  # pragma: no cover - 上面两条分支必有一条已赋值
            raise RuntimeError("内部错误：会话没有装配起来")
        yield owned, index
    finally:
        if engine is not None and owned is not None:
            owned.close()
            engine.dispose()


def list_document_ids(session: Session, tenant_id: int) -> tuple[int, ...]:
    """本租户**全部**文档 id，含软删的。

    含软删是刻意的：软删只翻 `deleted_at`，索引那一侧没有任何一步被它牵动，所以「文档已删
    而索引行还在」正是一种要在这里被看见的残留。反过来，**硬删**掉的文档由
    `chunk.document_id` 的 `ON DELETE CASCADE` 带走 MySQL 行，剩下的孤儿索引行在两侧读数里
    都不存在——那一面只能靠 `count_chunks` 的差额露出来（`## VERDICT` 里明写）。

    只选 `Document.id` 一列：那表上有三个 `Enum` 列（`source` / `status` / `acl_level`），
    整实体加载会让一枚脏枚举把整个扫描炸成 500（CLAUDE.md「枚举列的读路径」）。
    """
    return tuple(
        session.execute(
            select(Document.id).where(Document.tenant_id == tenant_id).order_by(Document.id)
        ).scalars()
    )


def read_truth(
    session: Session, *, tenant_id: int, document_id: int
) -> tuple[TruthSide, tuple[str, ...]]:
    """MySQL 半边：主体集 + 分块清单，任一条读失败都折成 `complete=False`（第 3 条）。

    两条读路**分开 catch**：`read_acl_index_state` 空主体集报 409 是它的第 4 条（合法数据
    状态），而 `read_document_chunk_truth` 空清单返回空元组——合并成一个 try 会让「没物化过」
    连带把分块清单也说成没读到，报告因此少掉一整面本可以证的证据。
    """
    notes: list[str] = []
    acl = None
    try:
        acl = read_acl_index_state(session, tenant_id=tenant_id, document_id=document_id)
    except Exception as exc:
        notes.append(f"主体集读不到：{_describe(exc)}")

    try:
        chunks = read_document_chunk_truth(session, tenant_id=tenant_id, document_id=document_id)
    except Exception as exc:
        notes.append(f"分块清单读不到：{_describe(exc)}")
        return TruthSide(acl=acl, chunks=(), complete=False), tuple(notes)

    return TruthSide(acl=acl, chunks=chunks, complete=True), tuple(notes)


def read_index(
    client: MilvusClient, *, collection: str, tenant_id: int, document_id: int
) -> tuple[IndexSide, tuple[str, ...]]:
    """索引半边。`ConflictError`（撞上分页上限、缺列、形状不认）也走 `complete=False`。

    分页上限那条尤其不能省：读路径在回包条数撞上 `DEFAULT_QUERY_PAGE_LIMIT` 时**就是**抛
    409（`client.py:read_indexed_acl_principal_states`），这里若把它接成「拿到了一批并且
    一致」，就是定案 5 说的那个最坏的自我表扬——把部分返回 diff 成干净。
    """
    try:
        rows = read_indexed_acl_principal_states(
            client, collection=collection, tenant_id=tenant_id, document_id=document_id
        )
    except Exception as exc:
        return IndexSide(rows=(), complete=False), (f"索引侧读不到：{_describe(exc)}",)
    return IndexSide(rows=rows, complete=True), ()


def scan_document(
    session: Session,
    client: MilvusClient,
    *,
    collection: str,
    tenant_id: int,
    document_id: int,
) -> DocumentScan:
    """一篇文档：读两侧 → 交给内核。判定一字不在这里（`reconcile_document` 是唯一裁决处）。"""
    truth, truth_notes = read_truth(session, tenant_id=tenant_id, document_id=document_id)
    index, index_notes = read_index(
        client, collection=collection, tenant_id=tenant_id, document_id=document_id
    )
    return DocumentScan(
        document_id=document_id,
        report=reconcile_document(truth, index),
        notes=truth_notes + index_notes,
    )


def run_scan(
    session: Session,
    client: MilvusClient,
    *,
    settings: Settings,
    tenant_id: int,
    document_ids: Sequence[int] = (),
) -> ScanOutcome:
    """扫一个租户。`document_ids` 为空即全量。"""
    collection = settings.milvus_collection
    targets = tuple(document_ids) or list_document_ids(session, tenant_id)
    scans = tuple(
        scan_document(
            session,
            client,
            collection=collection,
            tenant_id=tenant_id,
            document_id=document_id,
        )
        for document_id in targets
    )
    total: int | None
    try:
        total = count_chunks(client, collection=collection, tenant_id=tenant_id)
    except Exception as exc:
        sys.stderr.write(f"辅助计数不可用：{_describe(exc)}\n")
        total = None
    return ScanOutcome(
        tenant_id=tenant_id,
        collection=collection,
        scans=scans,
        index_total=total,
        index_rows_read=sum(scan.report.index_rows for scan in scans),
    )


def render_report(outcome: ScanOutcome, settings: Settings) -> str:
    """人读的报告 + `## VERDICT`。逐篇只给坐标与计数（内核的 `summary` 已不含主体串）。"""
    counts = outcome.counts
    lines = [
        "# 索引与真相源对账",
        f"租户 {outcome.tenant_id}，集合 {outcome.collection}，"
        f"MySQL {settings.mysql_host}:{settings.mysql_port}/{settings.mysql_database}，"
        f"Milvus {'Lite' if settings.use_milvus_lite else settings.milvus_uri}",
        "",
        "## 明细",
    ]
    if not outcome.scans:
        lines.append("- 本租户没有文档行，因此没有可核对的对象（**这不等于索引是干净的**）")
    for scan in outcome.scans:
        report = scan.report
        head = (
            f"- document {scan.document_id} [{report.verdict}] "
            f"真相源 {report.truth_rows} 行 / 索引 {report.index_rows} 行"
        )
        lines.append(head)
        for note in scan.notes:
            lines.append(f"    - 读数：{note}")
        for reason in report.reasons:
            lines.append(f"    - 存疑：{reason}")
        listed = report.drifts[:MAX_LISTED_DRIFTS]
        for drift in listed:
            lines.append(f"    - {drift.kind} chunk {drift.chunk_id}：{drift.summary}")
        hidden = len(report.drifts) - len(listed)
        if hidden:
            lines.append(f"    - 另有 {hidden} 条同类漂移未列出（逐条请跑 --document-ids 单查）")
    lines += [
        "",
        "## VERDICT",
        _verdict_line(outcome, counts),
        _cross_count_line(outcome),
        _SCOPE_NOTE,
    ]
    return "\n".join(lines)


def _verdict_line(outcome: ScanOutcome, counts: dict[Verdict, int]) -> str:
    tally = " / ".join(f"{verdict.value} {counts[verdict]}" for verdict in Verdict)
    green = counts[Verdict.OK] == len(outcome.scans) and bool(outcome.scans)
    head = "本次全部为绿" if green else "本次存在非绿读数"
    not_green = [
        f"document {scan.document_id} {_kind_tally(scan.report)}"
        for scan in outcome.scans
        if scan.report.verdict is not Verdict.OK
    ]
    detail = f"：{'；'.join(not_green[:MAX_LISTED_DRIFTS])}" if not_green else ""
    tail = (
        f"（另有 {len(not_green) - MAX_LISTED_DRIFTS} 篇非绿未列出）"
        if len(not_green) > MAX_LISTED_DRIFTS
        else ""
    )
    return f"- {head}，共 {len(outcome.scans)} 篇：{tally}{detail}{tail}"


def _kind_tally(report: ReconcileReport) -> str:
    """按类计数。四类各自该修的东西不同（`DriftKind` 的 docstring），合成一个数就丢了这一点。"""
    parts = [f"{kind.value} {report.count_of(kind)}" for kind in DriftKind if report.count_of(kind)]
    if parts:
        return "（" + " / ".join(parts) + "）"
    return "（无漂移，判定为存疑）"


def _cross_count_line(outcome: ScanOutcome) -> str:
    if outcome.index_total is None:
        return (
            "- 交叉计数：**未实测**——`count(*)` 没返回可用值，本轮没有「枚举面外还剩多少行」的读数"
        )
    gap = outcome.index_total - outcome.index_rows_read
    if gap < 0:
        return (
            f"- 交叉计数：**未实测**——`count(*)` 回 {outcome.index_total} 而逐文档读到 "
            f"{outcome.index_rows_read}，总数小于明细说的是上游没按预期应答，不是数据丢了"
        )
    if gap == 0:
        return (
            f"- 交叉计数：索引总行数 {outcome.index_total} 与逐文档读到的 "
            f"{outcome.index_rows_read} 相等，没有落在枚举面之外的行"
        )
    return (
        f"- 交叉计数：索引总行数 {outcome.index_total} 比逐文档读到的 {outcome.index_rows_read} "
        f"多 {gap} 行——差额属于本次没枚举到的对象（最可能是已硬删文档留下的孤儿行），"
        "**不作判据**，但它是那一面唯一可见的信号"
    )


_SCOPE_NOTE = (
    "- 本命令只读：不写 MySQL、不写索引、不产出文件；判定与补排之间没有自动通路"
    "（补排一次 ACL_RECOMPUTE 是授权入口的事）。硬删文档留下的孤儿索引行只能由上一条"
    "的差额露出，逐篇明细看不见它们。"
)


def _describe(exc: BaseException) -> str:
    """只透传本仓自己写的消息（第 4 条）。`detail` 不进报告：它按设计只进日志。"""
    if isinstance(exc, AppError):
        return f"{type(exc).__name__}：{exc.message}"
    return type(exc).__name__


def main(argv: Sequence[str] | None = None) -> int:
    """退出码：**0** 全部 `ok`；**1** 至少一篇非绿；**2** 旗标、配置或连接不可用。"""
    parser = argparse.ArgumentParser(description="对账 Milvus 索引与 MySQL 真相源（只读）")
    parser.add_argument("--tenant-id", type=int, default=None, help="要核对的租户 id（必填）")
    parser.add_argument("--document-ids", default=None, help="逗号分隔的文档 id，缺省为全量")
    args = parser.parse_args(list(argv) if argv is not None else None)

    # 次序是旗标 → 配置 → 连接：手打错一个字母就去查数据库，是把人支到错的那一侧
    if args.tenant_id is None or args.tenant_id < 1:
        sys.stderr.write("--tenant-id 必填且必须是正整数\n")
        return EXIT_UNAVAILABLE
    try:
        document_ids = _parse_ids(args.document_ids, flag="--document-ids")
    except ValueError as exc:
        sys.stderr.write(f"旗标无效：{exc}\n")
        return EXIT_UNAVAILABLE

    try:
        settings = build_context()
    except Exception as exc:
        sys.stderr.write(f"配置无效：{type(exc).__name__}: {exc}\n")
        return EXIT_UNAVAILABLE

    try:
        with open_connections(settings) as (session, client):
            outcome = run_scan(
                session,
                client,
                settings=settings,
                tenant_id=args.tenant_id,
                document_ids=document_ids,
            )
    except Exception as exc:
        sys.stderr.write(f"连接不可用：{_describe(exc)}\n")
        return EXIT_UNAVAILABLE

    sys.stdout.write(render_report(outcome, settings) + "\n")
    # 「一篇都没有」不判绿：`all()` 在空序列上恒真，而空枚举恰恰证明不了索引干净（明细里已写明）
    if not outcome.scans:
        return EXIT_NOT_GREEN
    return (
        EXIT_GREEN
        if all(scan.report.verdict is Verdict.OK for scan in outcome.scans)
        else EXIT_NOT_GREEN
    )


def _parse_ids(raw: str | None, *, flag: str) -> tuple[int, ...]:
    """逗号分隔的 id 清单。打错的项点名**旗标与那一项**，不回显整串（同 `probe_embeddings`）。

    这里重写一份而不是 import `probe_embeddings._parse_ints`：那是另一个模块的私有函数，
    跨模块取私有名会让两个 CLI 的解析口径悄悄绑死，而其中一个改了错误文案另一个不会跟。
    """
    if not raw:
        return ()
    values: list[int] = []
    for item in raw.replace(" ", "").split(","):
        if not item:
            continue
        try:
            value = int(item)
        except ValueError as exc:
            raise ValueError(f"{flag} 里有不是整数的项：{item!r}") from exc
        if value < 1:
            raise ValueError(f"{flag} 里有非正整数：{item!r}")
        values.append(value)
    return tuple(values)


if __name__ == "__main__":
    raise SystemExit(main())
