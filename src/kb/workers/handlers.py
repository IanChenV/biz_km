"""导入链上五个 handler 的**共同面**：六条口径 + 坐标守卫与存活判定 + `expected_chunks` 键名。

五个 handler 各自住在一跳一份的文件里——`hop_parse.py`（PARSE）、`hop_chunk.py`（CHUNK）、
`hop_embed.py`（EMBED）、`hop_acl.py`（ACL_RECOMPUTE）、`hop_index.py`（INDEX，步 I 新落），
本模块只放**两跳以上共用**的东西。六个 `JobKind` 里只剩 `REINDEX_ALL` 没有 handler（全库回填要带
并发预算，独立一轮）。**2026-12-13 步 K 起五份全部注册进了 `processes/worker.py:build_handlers`**
（此前只有 EMBED / ACL_RECOMPUTE 两格），链路因此从「测试代码替它走」变成「真进程走得通」——
读数仍只到替身级（SQLite 文件库 + 内存桶 + Lite 集合，
口径见 `docs/progress/p6-round2-readings.md` 的「步 K 的读数」）。
拆开的理由写在 `docs/progress/p6-round2-readings.md` 的「步 G 的读数」末段
与 `.claude/rules/workers.md`：
`handlers.py` 在步 G 末已涨到 695 行（house 上限 800），CHUNK 再进来就非拆不可；
按跳切比按「入口 / 私有件」切更好读——一跳的窄读、写入、留痕在同一个文件里读得完。

本模块是「job 行」与「服务层」之间那道接缝的样板形状，六条口径都落成代码而不只是注释：

1. **业务事实取自库，不取自 payload。** 领取快照是**排队那一刻**的意图，而 parse → chunk →
   embed 之间分块可能被重切、授权可能被改、正文可能被编辑。拿快照当事实的 handler 会把一个
   已经不存在的计划跑完。五个 handler 都只从 `job` 取坐标（PARSE / CHUNK / EMBED / INDEX 用 tenant /
   document / version，ACL_RECOMPUTE 只用 tenant / document），其余一律现读库与索引
   （`document_id` 缺记时才由 `resolve_document_id` 现读，见那里的 docstring；
   `document.deleted_at` 则每跳都现读一次，见 `require_document_alive`）。
2. **不 commit、不 rollback。** 一条 job 的原子单位在 `runner.run_once` 里（领取一处、结算
   一处），handler 的业务写入要与它的结算一起落住。自己提交会把同批别的 job 尚未结算的写入
   一起落掉；配额由 `tests/test_workers_claim.py::_TRANSACTION_QUOTA` 的默认 `(0, 0)` 钉着
   ——新文件不在这张表里，加一处提交就红（按 `workers/*.py` glob 扫，所以一跳一份照旧被扫到）。
3. **不 import Settings。** 把配置翻成标量是注册点（P6 的入口脚本）的事，`workers/` 全域禁
   这一条（按 AST 扫 import）。因此 `build_embed_handler` 收的是 `collection` /
   `embedding_model` / `embedding_dim` / `retry`，`build_chunk_handler` 收的是 `ChunkConfig`
   与 `embedding_model`，不是 `settings`。收领域对象而不是标量（`ParseLimits` / `ChunkConfig`）
   不算违例：它们是**值**，改默认不会静默改变这一跳的判定，而 Settings 里一个项动一下就会。
   副作用是好的：handler 在没有配置文件的环境里就能被测试驱动。
4. **payload 只用于对账留痕，不参与判定。** `expected_chunks` 与库里现数不符**不改变结果**——
   那正是一次合法重切该有的样子，拿它当闸门会让每次重切都白烧 `max_attempts`。`trigger`
   同理：ACL_RECOMPUTE 该做什么与它因哪个触发点排起来**无关**（那是一次自愈合投影），
   缺键或坏值只发一条痕。留痕走注入的 `on_drift`，五个 hop 文件都不 import `logging`（与
   `loop.py` 同一取舍：日志去向属于进程，不属于可测内核），没接观察者就等于不记，也就不会
   有人在 handler 里 `print`。
5. **两个 `on_report` 的实参由 `core/observability.py:sink_for` 造，不在这里现写闭包。**
   EMBED 那侧收 `BatchReport` → `embed_batch` 事件，ACL_RECOMPUTE 那侧收 `AclSyncResult` →
   `acl_sync` 事件。名字绑在工厂那一刻（不是发射点重抄）的理由、以及「为什么这两个位置
   不接受随手写的回调」都写在 `sink_for` 与 `complete.py:recorded` 里。这两个缝的生产调用方
   只有 `processes/worker.py:build_sinks`（P6 第一轮起，`sink_for(EMBED_BATCH)` 与
   `sink_for(ACL_SYNC)` 各一次，随 `build_handlers` 传给那两跳）；本条口径在 2026-12-13 之前写的
   是「零生产调用方」，那是入口脚本还没落时的话。PARSE / CHUNK 与 INDEX
   只有 `on_drift` 而没有 `on_report`：它们不跨批、没有
   需要逐次记账的上游调用（一次对象存储读 + 若干 MySQL 写），结果的度量属后台统计（P6 的
   报表侧），不属作业链的事件账。
6. **状态推进由「这一跳的出口」决定，不由「这一跳跑完了」决定。** `TRANSITIONS` 里 PARSE 的
   出口集只有 PARSING（自环），于是 `build_parse_handler` 一个状态字节都不写——「解析完了」写成
   `ir_object_key IS NOT NULL`。不让它顺手加一档 `PARSED` 的理由是形状而非省事：状态列与内容列
   各拿一半真值时，两边的不合上没有任何判据能看出来，而那次不合上恰好长得像「解析还在跑」。
   代价（后台读 PARSING 分不清没解析与等着分块）与另两处时间戳的口径一起记进
   `docs/progress/p6-round2.md` 里那处已认的有损项。CHUNK 那一跳的出口集只有 INDEXING，
   于是它**只推这一档**，
   不多写一个字节：分块数归 `write_chunks` 回填，`indexed_at` 与 `READY` 都归 EMBED 的 MySQL 侧结算
   （`services/indexing/vectorize.py:_settle`）——**不是归 INDEX 那一跳**（这句话在 2026-12-13 之前
   写的是「归 INDEX」，那是还没读 vectorize 就下的判断）。INDEX 那一跳
   （`services/ingest/activation.py`）只写两列：版本级 `is_active`、
   `document.current_version_id`，外加回滚支顺带重述的 `status`；
   它一个索引 RPC 都不发。
   三处推档/写列的选择合起来是同一句话：**状态列只有一个写者时，它才是可解释的**——而 INDEX 是这句话
   的第一次例外（`status` 现有 EMBED 与 INDEX 两个写者，靠迁移表按写者点名兜住，两条边互不相交）。

   与口径 6 同族的另一处不省事的选择：**写完回读判定，不信 rowcount**（规矩 12），且两支分开
   reason——并发把档位推走与这一行被别处占据是两个动作，合成一条痕就不知道该等一等还是去查
   谁写了表。同一跳的顺序还有一笔账要认：IR 是先 `store_ir` 落桶、再由那条 UPDATE 占位，所以
   回读否决（或 UPDATE 之后任何失败）回滚的是 MySQL，**桶里那个对象不回滚**。key 是确定的
   （`ir/{tenant}/{document}/{version}/ir.json`），重放覆盖同一个对象，因此正常路径不留孤儿；
   被 `rejected` 判死之后再没有重放，那个对象就永久留着而没人引用——受理侧的补偿
   （`intake._compensate`）只覆盖原件，不覆盖这一跳。

两条要知道的边界，别当成接线遗漏（第一条的缺口已换位置，第二条是刻意不接）：

- **内容链已闭合到替身级，缺的只剩「谁改名册」。** 物化（`services/acl/materialize.py`）、
  索引半边（`services/indexing/acl_sync.py`）、handler（`hop_acl.py`）与派发
  （`workers/dispatch.py`）都在，`dispatch_acl_change` 有**四处调用点、住在三个文件**：
  `hop_index.py`（`VERSION_ACTIVATED`，步 I）、`services/ingest/intake.py`
  （`DOCUMENT_LEVEL_CHANGED`，2026-12-13 步 K——首版主体集必须有人第一次排出来，否则 EMBED 在
  烧第一颗 embedding 之前读 `document_acl` 必然 409，退避到烧满 `max_attempts` 落 `failed`，
  而 INDEX 永远排不出来），以及 `services/acl/grants.py` 的 `add_grant` / `revoke_grant`
  （同日步 Q，「改授权」那一侧第一次接上派发）。五个 kind 全部注册之后，从 `POST /v1/documents` 到
  「可引用」在真进程形状里跑通（`tests/test_mainline_lite.py::test_the_registered_chain_carries_uploaded_bytes_to_a_citable_version`）。
  **仍没接派发的只剩一个入口：名册变更**（本轮步 C' 的 `services/roster/` 写端——部门/人员变了没人
  重算。2026-12-15 之前这里点名的是「P7 通讯录回调」，那一族随三家 IM 整族作废；同批被这句否证的
  还有它自己那句「`acl_grant` 连写端都没有」，步 Q 已落三枚授权端点）。
  等写端落地时**必须一并接派发**，
  否则表现是「调过组织之后可见范围照旧」且不报错——`document_acl` 是投影，只有下一轮
  materialize 才收得掉旧集合，而改名册这个动作本身不会排出那一轮。
- **永久失败的判死通道已经在了；走它的是 PARSE、CHUNK、INDEX 三跳的内容判定，加上 2026-12-14
  步 AC 起四跳共用的入口墓碑判定。** `settle.abandon` +
  `runner._is_permanent` 让带 `AppError.is_permanent` 的失败第一轮就落 `rejected`（见
  `core/errors.py:PermanentFailureError` 为什么不能按状态码划）。后一族的产地是本模块的
  `require_document_alive`——它不是某一跳的内容错误，而是「这一跳该不该起跑」的前置判定，
  挂在 `services/documents/removal.py` 落的那块墓碑上。`tests/test_workers_parse.py`
  是这条通道第一次由真实内容错误驱动（`parsing` 的 `UnsupportedFormatError` 等六条带标记），
  CHUNK 接上的是「切不出任何块」这一条（`ChunkNothingToIndexError`），INDEX 接上的是
  「同文档另有版本占着现役位」这一条（`ActiveVersionConflictError`，409 **且**永久——它不在
  `core/errors.py` 基类那句「409 一族都该判死」的多数里，理由写在 `services/ingest/errors.py`）。
  EMBED 与 ACL_RECOMPUTE 抛的 409 **仍然该重试**：「文档 N 没有物化主体」等的是
  `dispatch_acl_change` 补上那一行，是派发时序，不是内容非法——把它挂上永久标记会把一个自愈合投影
  变成一个工单。这句话**不含**上面那一族入口判定：同一跳在两处判同一件事，落点不同
  （入口的墓碑 → `rejected`，服务层的现状不符 → 重试），别把它读成「EMBED 永远不会落 rejected」。
  `RawIntegrityError` 也刻意**不带**标记：摘要不符多半是对象被覆盖或桶被清，
  重传能修好。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Document, DocumentVersion
from .claim import ClaimedJob
from .errors import JobDocumentDeletedError, JobStateError

__all__ = [
    "EXPECTED_CHUNKS_KEY",
    "require_document_alive",
    "require_filled",
    "require_job_id",
    "resolve_document_id",
]

#: `ingest_job.payload` 里那个对账键：**生产者**是 CHUNK 那一跳（`hop_chunk.py` 排 EMBED 时写），
#: **消费者**是 EMBED（`hop_embed.py:_report_drift`）。键名写在两跳共用的本模块而不是任一侧，
#: 是为了让「谁负责写它」有一个可以指的地方，而不是散落在注释里。
#:
#: 今天三个 hop 排点里**只有这一处带它**：`hop_parse._queue_chunk` 与 `hop_embed._queue_index` 的
#: payload 都是空的，这不是漏——块数要到 CHUNK 自己切完才知道，而 INDEX 那一跳的账由
#: `services/ingest/activation.py` 现读库（它不看块数）。在没有消费者的排点上顺手带一个数，
#: 按口径 4 只会多出一条没有来源的支路。
EXPECTED_CHUNKS_KEY = "expected_chunks"


def require_job_id(name: str, value: object, *, job: ClaimedJob) -> int:
    """领取快照的坐标必须是正整数 id，缺了就是这条 job 本身不合格。

    报 409（`JobStateError`）而不是 `ValueError`：`ingest_job.version_id` 是可空列，
    「EMBED 任务没带 version_id」是**数据形状问题**（有人直接写了表），不是调用方传错参数。
    分错的代价是 worker 侧看不到「这是脏行」这个形状，只会记一条内部异常。
    空白与 bool 一起挡。`bool` 那一半不是为了拦「安静指向版本 1」——`VectorWriteTarget` 的
    `_require_positive_id` 也会拒 `True`（变异验过：摘掉本层守卫后炸的是 `target.py` 那条裸
    `ValueError`，不是 409）。差别在**谁来分类**：`core/errors.py` 只映射 `AppError`，裸
    `ValueError` 到 worker 侧就是一条没有形状的内部异常，`settle.fail` 记下的
    `ValueError: ...` 也指不回是哪一列。
    """
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise JobStateError(
            f"任务 {job.job_id} 是一类 {job.kind.value}，但 {name} 不是正整数",
            detail={"job_id": job.job_id, "field": name, "kind_received": type(value).__name__},
        )
    return value


def require_filled[T](
    name: str,
    value: T | None,
    *,
    job: ClaimedJob,
    owner: str,
    document_id: int,
    outcome: str,
) -> T:
    """窄读回来的可空列，逐列判「有没有」，不做整实体加载。

    空白串算缺：`object_key` 被写成 `"  "` 与写成 NULL 的后果是同一个（取不到原件），而后者
    还能被 `store_raw` 的唯一约束拦住，前者不能。逐列调用而非循环过名单——循环里的守卫收窄不了
    `row[i]` 的类型（mypy 报 `int` 收到 `int | None`），名单散着写会变成「改了读没改判」。
    报 409 的理由同 `require_job_id`：修复动作是补写那一列（重传原件 / 重跑上一跳），不是让
    调用方改参数。

    `owner` 与 `outcome` 由调用方给而不是本层猜：PARSE 缺的是 document 行上的原件坐标，CHUNK
    缺的是 version 行上的 IR 坐标——同一句「无从定位」指的不是同一个对象，写死一句迟早有一半
    指错。detail 只回显 `job_id` 与 `document_id`：版本坐标在 job 行上本来就写着，重复回显
    不是信息，而 `field` 才是这一条要人去看的那一个。
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        raise JobStateError(
            f"{owner} 缺 {name}，无从定位{outcome}",
            detail={"job_id": job.job_id, "document_id": document_id, "field": name},
        )
    return value


def resolve_document_id(session: Session, *, job: ClaimedJob, version_id: int) -> int:
    """有 `document_id` 就用它，没记才现读——顺序是有意的。

    总是现读也能写对（`vectorize_version` 拿 document_id 只为主体集与对账），但它会让
    `_read_version_state` 里那句「版本归属与 target 不符」退化成永真式。留着它挡的是
    **静默**：一条 `document_id` 与版本真实归属不符的 job 行，只可能是有人绕过 `enqueue`
    的 `_require_target` 直接改表，现读会把它悄悄修好而没人知道库里有过这么一行。

    现读那一条只取 `document_id` 一个 int 列，不加载实体——`document_version.status` 是
    `enum_column`，整实体读的下场分方言：SQLite 在行加载期抛裸 `LookupError`，MySQL 静默
    折成空串（CLAUDE.md 规矩 11）。
    版本行缺失在这里就报 409：比让它走到 `vectorize_version` 再报早一步，而这一步不发任何
    RPC，索引不会留下半版现场。
    """
    if job.document_id is not None:
        return require_job_id("document_id", job.document_id, job=job)
    stored = session.execute(
        select(DocumentVersion.document_id).where(
            DocumentVersion.id == version_id,
            DocumentVersion.tenant_id == job.tenant_id,
        )
    ).scalar_one_or_none()
    if stored is None:
        raise JobStateError(
            f"任务 {job.job_id} 指向的版本 {version_id} 在租户 {job.tenant_id} 下不存在",
            detail={"job_id": job.job_id, "version_id": version_id, "tenant_id": job.tenant_id},
        )
    return int(stored)


def require_document_alive(session: Session, *, job: ClaimedJob, document_id: int) -> None:
    """起跑前问一句「这篇还在不在」。四跳共用，且必须排在**任何字节读与 RPC 之前**。

    为什么要有这一道：`grep -rn deleted_at src/kb/workers/` 在 2026-12-14 步 AC 之前零命中——
    worker 从来不看墓碑。于是 `DELETE /v1/documents/{id}` 只能冻住**删除那一刻还没起跑**的
    pending 行（`services/documents/removal.py` 调 `settle.discard_pending`），正在 running 的那一条
    跑完照样排下一跳，一路把已删文档激活、烧完整条 embedding。两个半截合起来才是「冻结」这句
    话，缺这道判定就是假话。**这一处的职责是把成本挡在前面**，可见性的真值不在这儿
    （读侧靠 `deleted_at IS NULL` 谓词，写侧靠 `vectorize` / `activation` / `materialize` 那几处
    既有判定——它们一道都没被本函数替掉，见 `errors.JobDocumentDeletedError` 的分工那一段）。

    两种读不到的下场**刻意不是同一个码**：

    - 墓碑在场 ⇒ `JobDocumentDeletedError`（永久，第一轮落 `rejected`）。软删是**合法的租户内
      动作**，"这一条不必再跑"是一个决定，不是一个故障，终态要说得出这两者的区别。
    - 行根本不在（含跨租户）⇒ **复用既有的 `JobStateError`**，不新造码。全仓今天没有文档物删
      通路（`Document.kb_id` 的 FK 是 RESTRICT），所以这一支只可能是有人绕过 ORM 直接改了表——
      那是机制损伤，该烧完重试落 `failed` 让运维去查写侧，而不该伪装成「按决定判死」。
      与 `resolve_document_id` 的缺行支同判据，两处不各写一套。

    **不取 `FOR UPDATE`，这是决定不是遗漏**（同 `rules/workers.md` 里 PARSE 第 5 条那一族）：
    本函数所在的那个事务会一路开到结算，锁会按住整跳（PARSE 的几十 MiB 下载、EMBED 的整版
    embedding），把一个亚秒级判定变成同文档所有写者的串行点，而**正确性一分不多**——墓碑在
    判定之后落，本来就由后面那几处既有守卫接住（fail-closed，只是多烧一次）。这一档要的是
    「少做注定没用的功」，不是「与删除请求互斥」。

    窄读只取 `(id, deleted_at)` 两列 + `.first()`，不 `scalar_one_or_none()` 取单列：后者会把
    「行不存在」与「活文档的墓碑是 NULL」并成同一个 `None`——而这两支在上面恰恰要**分开报**。
    多取一列 `Document.id` 让它们分得开，且不需要第二次回读（`removal.py` 的锁读同一形状，
    两处判据不同但读法同源）。不加载实体：`document.source / acl_level / status` 三列是
    `enum_column`，整实体读的下场分方言（CLAUDE.md 规矩 11），而本判定一列都不需要它们。
    谓词带 `tenant_id`（规矩 14）：`document_id` 取自 job 行，而那一列是可空且能被绕过 `enqueue`
    直接写表改坏的，不带租户就是让 B 租户的作业去读 A 租户的墓碑。
    """
    row = session.execute(
        select(Document.id, Document.deleted_at).where(
            Document.id == document_id,
            Document.tenant_id == job.tenant_id,
        )
    ).first()
    if row is None:
        raise JobStateError(
            f"任务 {job.job_id} 指向的文档 {document_id} 在租户 {job.tenant_id} 下不存在",
            detail={"job_id": job.job_id, "document_id": document_id, "tenant_id": job.tenant_id},
        )
    if row.deleted_at is not None:
        raise JobDocumentDeletedError(
            f"任务 {job.job_id} 指向的文档已删除，这一跳不必再跑",
            detail={"job_id": job.job_id, "document_id": document_id},
        )
