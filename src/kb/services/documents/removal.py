r"""文档主档的软删：服务 `DELETE /v1/documents/{document_id}`，别处不许借它。

`src/kb` 里 `document.deleted_at` 的**唯一写者**（2026-12-14 核对：全仓此前零处写这一列，
只有读——`reads.py` / `grants._read_document` / `materialize` / `citations_rows.live_titles`
的谓词都在挡它）。一个从来没有写者的列被四处读，是「软删」这件事在今天只存在于读侧的证据；
本模块把它补成一件写得出去的事，代价是下面五条必须逐条成立——它们全是「写错不红」的形状。

**一、角色闸排在最前，且共用 `reads.py` 的判据与话术。** `guards.require_document_admin`
先于任何 `document` 读：非管理员拿一个不存在的坐标要得到 403 而不是 404（不可枚举性靠的是
**次序**，不是靠把两种下场并成一句——那是详情那一格的做法，本格刻意相反，见口径三）。
越界自查与那一句 404 都**从 `reads.py` import**，不在本文件重写一遍：`src/kb` 里零处 import
别模块的 `_` 前件是既有纪律，所以那两件在步 AC 去掉了下划线。判据有两份的下场是详情与删除的
越界下场分叉——对外看不出来、只在真库上分得开的那一族（`rules/http-entry.md` 的
`BIGINT_SIGNED_MAX` 一节）。

**二、一次删除是两个主体的两次写，顺序是硬的：先落墓碑，再冻作业。**
`document.deleted_at` 是本事务存在的理由；`discard_pending` 把本篇仍 pending 的作业判死，
兑现的是「删除之后不许再有下一跳」。反过来排（先冻作业再落墓碑）在**提交后终态上看不出区别**，
只在抛出那一刻看得见：墓碑没落而作业已被判死，等于把一篇还活着的文档的链路掐了——而作业行
进了终态不可回退（`uq_ingest_job_tenant_dedupe_key` 是永久的，重传同一文件会命中那条死行）。
同一事务内的先后不需要并发就能观察，所以它由用例钉（步 AC 的 M 族），不靠 docstring 自律。

**光冻 pending 挡不住整条链**：`grep -rn deleted_at src/kb/workers/` 在本步之前零命中，
正在 running 的 PARSE 跑完照样排 CHUNK，一路把已删文档激活、烧完整条 embedding。
所以本模块只覆盖「删除那一刻还没起跑」的那一族，**running 那一族由 `workers/handlers.py`
的入口判定接住**（新码 `job_document_deleted`，走 runner 既有永久通道落 `rejected`）——
射程是 **PARSE / CHUNK / EMBED / INDEX 四跳**。
两半合起来才是「冻结」这句话，缺一半就是假话。

**第五格 ACL_RECOMPUTE 只有前半，这是已认的代价而不是漏接**：它 running 时撞上墓碑，
接住它的是 `materialize._read_document_facts` 那句 `deleted_at IS NULL`（缺行 → 409，
**不带**永久标记）⇒ 重放到 `max_attempts` 落 `failed` 而不是第一轮 `rejected`。
不在本跳入口加判定的理由有两条：一是那一支的 409 把「不存在 / 跨租户 / 已软删」并成一句是
**设计**（不可枚举性，`rules/acl.md` 定案那一族），在入口再判一次等于给同一件事第二个真值来源；
二是 `rules/acl.md` 挂着的那句「永久通道这一支刻意不走」是上一轮的裁决，本轮只兑现了它的前半
（pending 冻结），翻后半要单独裁。代价说白：**结果 fail-closed（已删文档不会被刷进索引），
只是多烧三轮、终态记成 `failed`**。逐处口径已随 2026-12-15 步 AF 回填 `rules/acl.md` 与
`rules/workers.md`（后者那节从「结算有三条通道」改口为四条）。

**三、命中已软删 ⇒ 幂等成功，且这一支刻意让「软删」与「不存在」分叉。** 返回
`already_applied=True` + **库里那一行的真 `deleted_at`**（不是本次时刻——回自己的时钟等于把
「什么时候删的」这件已经发生过的事实改写一次）。重放不许再冻任何作业，所以那一支的
`jobs_rejected` 恒为 0，且**根本不调 `discard_pending`**：第二次删除不得把别人刚排出去的
pending 行判掉（那是「幂等」与「每次都扫一遍」的分界，用例点名）。
跨租户 / 不存在 ⇒ 与详情**同一句** 404（`document_not_found`），身份层那句不并进来。

这是全仓**第一处**「同一租户内可分辨某个 id 曾经存在」的通路——详情刚把三种事实并成同一句。
它是**认下的代价**而不是漏掉的检查，三道限定缺一不可：判据只在 `kb_admin` / `super_admin`
后面（闸先跑，403 不进读）；回的是调用方自己填的 `document_id`，一个坐标都不新增；
「已软删文档的清单」本来就是回收站那一轮要给同一批角色的正式能力，这条缝比它窄。

**四、不碰索引、不碰 `document_acl`、不洗状态列。** `document_acl` 是投影不是真相（定案 4），
手删它的行等于把派生值当真相源改；索引侧删除要真 Milvus，本轮不开那一档。「删了就检索不到」
这句话的**射程只在引用层**：`retrieval/citations_rows.live_titles` 带 `deleted_at IS NULL`，
而 `/v1/search` 的命中一律过 `load_citations`（`api/search.py` 口径二那句「命中一律过」），
所以软删后那篇引不出、也答不出——这一格在替身级就可证（真 SQLite 谓词 + 假索引），
**但它证的是引用层谓词，不是索引删除**：Milvus 里的行仍在，`is_active` 也没翻。
`current_version_id` 与 `DocumentVersion.is_active` **保留原值**，那是日后恢复的前提；
下场是「对外不可见但状态字段没被洗掉」。物理删除属回收站那一轮
（`Document.kb_id` 的 FK 是 RESTRICT、`document_version` 是 CASCADE，
两者的列级后果完全不同，不是一回事的两个强度）。

**五、`deleted_at` 由 UPDATE + 回读定，不信 rowcount，也不用内存里那个时刻当返回值。**
规矩 12 在这一列的形状。此处原先写的是「MySQL 报**改变行数**、SQLite 报**匹配行数**」，
该归因已于 2026-12-16 步 C' 撤掉——经本仓通路（SQLAlchemy 的 MySQL dialect 连接期硬 OR 进
`CLIENT.FOUND_ROWS`）两侧报的都是**匹配数**，裸 `pymysql` 与命令行才报改变数。
**而这一发恰好是两种口径同数的那一种**，值得单独写下来：UPDATE 带 `deleted_at IS NULL`
守卫，守卫成立意味着原值是 NULL，写回一个时刻必然改变值；守卫不成立则两种口径都是 0。
所以本列不存在「匹配到了却没改变」那一批，**换一根管子也换不出判据**——上一版在这里写的那句
「并发对手已落过同一时刻 ⇒ 两根管子报 0 与 1」是本步自己新造的一句假话，它把守卫的作用读反了。
判据只能落在回读上，因为**计数分不开两种下场**：报 0 既可能是行不见了（要 409），
也可能是守卫没匹配上而墓碑已在（那是幂等，该回库里那个更早的时刻）——只有回读分得开；
报 1 更不带返回值。回读那句同时是返回值 `deleted_at` 的来源：**库里是什么就报什么**，
万一并发已经落过一个更早的时刻，报那个真值而不是我这把时钟。回读为空（行不见了）不静默按成功走，
抛 `ConflictError`——结构上不可达（FK RESTRICT + 本事务持锁），但「不可达仍要留」是
`reads.py` 指针那一格的同一条判据。

窄读 + `FOR UPDATE` 的取锁形状照 `grants._lock_document`：两个理由都在——**锁序**（全仓写
`document` 及其下游的通路都从主行开始：`activation.py`、`materialize._read_document_facts`）
与**可见性**（本事务第一次读是角色闸那句 `SELECT user`，普通读会落进它建立的一致性视图，
看不见并发提交的墓碑 → 把「已删」报成「本次新删」）。SQLite 上 `FOR UPDATE` 是 no-op。
`deleted_at` 不是枚举列，窄读因此不进口径三那两种坏法的射程——这一点值得写下来，
因为同一张表上 `source / acl_level / status` 三列**不能**照这个形状读。

**锁序上与谁相反，第一版的归因是错的，已按源码改掉**（2026-12-15 步 AC 复核）：此处原写
「worker 领取后是 ingest_job → document，`activation.py` 持 INDEX 作业行再锁 document 主行」。
两句都不成立——`activation.py` 全文不出现 `IngestJob`（三处 `with_for_update()` 分别是 document
指针、版本行、占位者扫描，模块口径 3 明写「全局锁序是 document → document_version」），它是
**正序者**；而 `runner.run_once` 在领取之后**先提交一次**（claim 的行锁当场释放），handler 与结算
共用下一个事务、`settle._lock_job` 排在这个事务的末尾，所以 worker 单事务内的次序也是
document → ingest_job，**与本通路同向**。真正的反序者是 hop 排下游的那条 INSERT
（`hop_parse._queue_chunk` / `hop_chunk._queue_embed` / `hop_embed._queue_index`）：它先持
`document_version` 的行锁，再经 `fk_ingest_job_document_id_document` 对父 `document` 取隐式锁——
先子后父。这一对步 V 已在真 MySQL 8.4 上量到 1213（读数与归因在 `rules/ingest.md`），
本通路落进的是同一族：**document → ingest_job 对 版本行 → document**，环形等待成立与否取决于
两支是否重叠，而不是取决于本模块排了什么。

**本轮只写判据、不量交错**（用户裁决）——那一对在本通路上是否真能撞、牺牲者是 HTTP 还是 worker，
属 `*_mysql.py` 档（`tests/test_api_documents_delete_mysql.py` 只证删除事务在两张表上**各自真的
持锁**，没做并发交错），别拿本文件的替身级绿读成「死锁已排除」。反过来把它统一成
job → document 也不可行：口径二那句「先落墓碑」和幂等支要读的正是 document 行。

**并发只能到替身级**：SQLite 的库级写锁让「另一条连接在本事务持锁期间提交」结构上跑不起来
（`rules/workers.md` 那一段的实测结论）。本模块的用例证的是**语句形状**（锁读出现
 `FOR UPDATE`、UPDATE 带 `deleted_at IS NULL` 守卫、谓词带 tenant）与**同一事务内的次序**，
真并发属真库那一档。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import select, update

from ...core.errors import ConflictError
from ...db.models import Document
from ...db.models.common import require_naive_utc
from ...db.models.enums import JobKind
from ...services.acl.guards import require_document_admin
from ...workers.settle import discard_pending
from .reads import document_not_found, is_plausible_id

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.orm import Session

__all__ = ["DocumentRemoval", "soft_delete_document"]

#: 软删时要冻住的 kind 白名单。**刻意不是 `JobKind` 全集**：`REINDEX_ALL` 今天零 handler
#: 零生产者（CLAUDE.md 现状段），而「以后新增的 kind 自动被软删扫掉」是一件没人审过的默认行为——
#: 冻错了 kind 与冻漏了同族，都只能靠这条显式清单在 review 里被看见。
#: 配一条守卫用例：全集减去这份白名单必须恰好是 `{REINDEX_ALL}`，新增 kind 不改这里就红。
_FROZEN_KINDS: tuple[JobKind, ...] = (
    JobKind.PARSE,
    JobKind.CHUNK,
    JobKind.EMBED,
    JobKind.INDEX,
    JobKind.ACL_RECOMPUTE,
)

#: `last_error` 的可 grep 前缀。worker 侧那一族的形状是「异常类名: 消息 detail={…}」
#: （`runner._failure_text`），本支没有异常，所以文本自带一个稳定 token 而不是拼人读的话——
#: 运维 grep「谁把这行判死的」时，HTTP 侧的删除与 handler 入口的 `JobDocumentDeletedError`
#: 必须分得开（规矩 10：同一族留痕合成一个词就看不出该查排点还是查持有者）。
_FREEZE_TOKEN = "document_deleted"


@dataclass(frozen=True, slots=True)
class DocumentRemoval:
    """一次软删的结果快照。**只装标量**，与 `JobProgress` / `GrantChange` 同一条理由。

    `deleted_at` 是**库里那一行的真值**——新删那支来自本次注入的 `now`，重放那支来自回读
    （口径三、五）。`jobs_rejected` 是计数而不是 id 清单（步 O「丢弃只报分布不报 id」同族），
    它兑现规矩 10：「冻结了 0 条」与「压根没去看」必须分得开。
    """

    document_id: int
    deleted_at: datetime
    already_applied: bool
    jobs_rejected: int


def soft_delete_document(
    session: Session,
    *,
    tenant_id: int,
    operator_id: int,
    document_id: int,
    now: datetime,
) -> DocumentRemoval:
    """给一篇文档落墓碑，并把它仍 pending 的作业定点判死。零提交（提交在 `get_session`）。

    守卫次序是硬的，与 `grants.add_grant` 同一族：**角色闸 → 坐标形状 → 才碰 document 行锁**。
    闸内部已把 `tenant_id` / `user_id` 过 `guards.positive_id`（422），所以本函数**不再补一遍**
    `require_positive_id`——补了也够不到：闸排在前面，非正整数在那一关就是 422，永远走不到这里。
    `reads.py` 那句 `require_positive_id("tenant_id", …)` 在本包只有详情/列表用得上（它们不设闸），
    别把它当本函数的漏网「顺手补上」，那会造出一个对外不可达的死分支。

    `document_id` 的越界自查走 `is_plausible_id`（口径一）：经 HTTP 到不了（pydantic
    `DocumentIdPath` 先 422），这一道为绕开 pydantic 的直调方活着，且挡的是 SQLite
    绑定参数期的裸 `OverflowError` → 用户侧 500。

    `now` 由调用方注入且必须 naive UTC（`require_naive_utc` 直接拒 aware，不洗成 naive）——
    与 `workers/**` 的全部时间入口同一条口径：这一列按裸 UTC 存储，两个时钟混用会凭空偏 8 小时。
    """
    require_document_admin(session, tenant_id=tenant_id, user_id=operator_id)
    moment = require_naive_utc(now, "now")
    if not is_plausible_id(document_id):
        raise document_not_found(tenant_id, document_id)

    stored = _lock_deleted_at(session, tenant_id=tenant_id, document_id=document_id)
    if stored is not None:
        # 重放：墓碑早就在。零写入、零冻结（口径三）——第二次删除不得把刚排出去的 pending 判掉。
        return DocumentRemoval(
            document_id=int(document_id),
            deleted_at=stored,
            already_applied=True,
            jobs_rejected=0,
        )

    stamped = _stamp_tombstone(session, tenant_id=tenant_id, document_id=document_id, moment=moment)
    rejected = discard_pending(
        session,
        tenant_id=tenant_id,
        document_id=int(document_id),
        kinds=_FROZEN_KINDS,
        now=moment,
        error=f"{_FREEZE_TOKEN}: 文档 {document_id} 已删除，这一条不必再跑",
    )
    return DocumentRemoval(
        document_id=int(document_id),
        deleted_at=stamped,
        already_applied=False,
        jobs_rejected=len(rejected),
    )


def _lock_deleted_at(session: Session, *, tenant_id: int, document_id: int) -> datetime | None:
    """`FOR UPDATE` 锁住文档主行并回 `deleted_at`。行不在（含跨租户）⇒ 与详情同一句 404。

    结果集是 `(id, deleted_at)` 两列而**不是只取 `deleted_at`**：三种事实里有两种都要靠
    「有没有一行」判（活文档的墓碑是 NULL，不存在的行也是「读不出值」），单列读会把它们并成
    同一个 `None`——那正是本函数最不能犯的一错，并错了就是把幂等重放报成 404。多取一列
    `Document.id` 让「行在」与「列值」第一次分得开，且不需要第二次回读。

    窄列只取 `deleted_at`：`Document` 上那三枚枚举列（`source / acl_level / status`）不进结果集，
    规矩 11 的两种坏法因此都不在射程内（`reads.py` 的详情走「窄读 + 自己判」，本函数走「根本不读」
    ——判死的动作不需要知道档位）。也不进 identity map，所以**不需要 `populate_existing`**：
    规矩 15 那句「别人已经改完」在这里由行锁本身挡（锁读不受本事务一致性视图约束）。

    谓词**不带** `deleted_at IS NULL`——那是本函数与 `grants._read_document` 唯一的形状差，
    而且是承重的：带了就把「已软删」读成「查无此档」，幂等重放会变成 404，
    一次网络重试逼出客户端一个本该不存在的错误分支。
    """
    stmt = select(Document.id, Document.deleted_at).where(
        Document.id == document_id,
        Document.tenant_id == tenant_id,
    )
    row = session.execute(stmt.with_for_update().limit(1)).first()
    if row is None:
        raise document_not_found(tenant_id, document_id)
    return row.deleted_at


def _stamp_tombstone(
    session: Session, *, tenant_id: int, document_id: int, moment: datetime
) -> datetime:
    """落墓碑并回读确认。返回**库里那一刻的真值**，不是传进来的 `moment`（口径五）。

    UPDATE 带三重谓词：`id` + `tenant_id`（规矩 14，不带 tenant 的写等于把跨租户的行也翻一次——
    今天靠 `id` 唯一性挡不住，因为 id 是全局自增的）+ `deleted_at IS NULL`（守卫：不覆盖已经落过
    的墓碑，那会把「什么时候删的」改写成本次时刻）。`TimestampMixin` 的 `onupdate` 会顺带带
    `updated_at`——那是既有列语义，不是「顺手多写一列」。

    回读为空 ⇒ `ConflictError`（409）而不是静默成功。它有两种成因，**这一支故意不拆**：
    行在持锁期间不见了（只可能是绕过 ORM 的物删）与守卫没匹配上却没读到值（我方谓词写错）——
    两者的处置都是「这一篇没删成，去查 MySQL」，拆两个码只会让运维多问一次「该查哪一份」。
    要「没删成」的证据，而不是让端点回 200 说「已删」。
    """
    session.execute(
        update(Document)
        .where(
            Document.id == document_id,
            Document.tenant_id == tenant_id,
            Document.deleted_at.is_(None),
        )
        .values(deleted_at=moment)
    )
    stored = session.execute(
        select(Document.deleted_at)
        .where(Document.id == document_id, Document.tenant_id == tenant_id)
        .limit(1)
    ).scalar_one_or_none()
    if stored is None:
        raise ConflictError(
            f"编号 {document_id} 的文档没能落下删除标记，这一篇先按内部排障处理",
            detail={"tenant_id": tenant_id, "document_id": int(document_id)},
        )
    return stored
