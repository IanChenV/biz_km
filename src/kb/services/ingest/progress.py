r"""作业进度的窄读：只服务 `GET /v1/jobs/{job_id}`，别处不许借它。

`data.job_id` 从 P6 第二轮起就是 `POST /v1/documents` 的回执坐标，2026-12-13 步 Q 起两枚授权端点
也回它，而**全仓没有任何端点读它**——拿着坐标没地方查，是 `docs/api.md` 挂着的那笔在册欠账。
在那之前「这一版走到哪儿了」只能靠裸 SQL，那会把「库现状」与「对外契约」混成一件事：改列名等于
改 API，而没人知道。本模块是那条通路的第一版，也是唯一一处「从 HTTP 读 `ingest_job`」的地方。

五条只在读侧成立的口径。

**一、不取 `FOR UPDATE`。** 与 `services/acl/grants.py:list_grants` 同一条理由，在这一跳还更硬：
`get_session` 在响应**之后**才提交，所以读端点若持住 `ingest_job` 那一行，锁的持有期等于整个响应期；
而结算侧 `settle._lock_job` 对同一行加的是**阻塞**的 `FOR UPDATE`（`workers/settle.py`，与领取侧的
`SKIP LOCKED` 刻意不同）。于是一次慢客户端的轮询就能挡住 worker 给这条 job 落终态——进度读端把自己
读成了队列的瓶颈。它要的答案是「刚才那一阵它走到哪儿」，不是「与结算逐字节一致」；2026-12-14 步 T
在真 MySQL 上量到「一条 job 的总不可用时长≈一个租期再加退避」（`rules/workers.md`），轮询者本来
只能在近似值上打转，加锁换不来任何精度，只换来阻塞。

**二、三类列一律不外发：`payload` / `dedupe_key` / `last_error`。** 前两个是我方内部记账——
`payload` 里躺着 `batch`、`expected_chunks` 这类键名，`dedupe_key` 是幂等键（`parse-36` 这种形状），
把两者吐出去等于把「键怎么拼」升级成对外契约，而规矩 14 的键作用域是明确要留改动余地的。
`last_error` 更具体：它的逐字形状是「异常类名: 消息 detail={…}」（`workers/runner._failure_text`，
2026-12-13 从真库读回过两行），里面**折进了对象存储坐标**（桶名与对象键经 `s3.object_coords` 进
detail）——那正是 2026-12-14 那个提交（`a9523b5`）从错误响应里摘掉的东西，没有理由从另一扇门放回来。
而且这一列里**没有 `AppError.code`**，所以外发它给不出可分支的信息，只给得出内部结构。
**失败原因是范围不是遗漏**：这一列的读者是运维（看日志与 `ingest_job` 表）。处置原来是
「拿 `job_id` 去库里找那一行，再 grep 日志」；0010 起作业行自带 `request_id` 且本端点回它
（见口径五），于是**库内**这一段不再需要 grep——拿着响应里那枚串去审计轨迹端点即可。
**但 worker 运行期的留痕不落 `audit_log`**（`AuditLog(...)` 的构造点只有 `services/auth/audit.py`
与 `services/agent/ledger.py` 两族），所以「这一跳为什么失败」今天仍只在日志与 `last_error` 里，
grep 那一半没有被消掉，只是从「找回关联」变成了「找回原因」。要让调用方按原因分支，得先给
`_failure_text` 补一个码——那是留痕口径变更（CLAUDE.md 规矩 10 那一族），不属本轮。

**三、`kind` / `status` 走 `cast(..., String())` 再自己判，脏值 409 而不是原样外发。** 两列都是
`enum_column`，而整实体读在两种方言上是**两种坏法**（2026-12-14 真库读数，
`tests/test_api_jobs_mysql.py`）：SQLite 在行加载期抛裸 `LookupError`（规矩 11），MySQL 把
`Enum` 适配成 `mysql.ENUM`，后者对成员外的值**静默返回空串**（上游
`dialects/mysql/enumerated.py:96-104` 明写放过）。所以生产上的坏形状不是 500 而是「这一行读得出来、
却不等于任何一档」——窄列 + 不套 Enum 结果处理器 + 自己 `JobStatus(...)`，两侧才收敛成同一条
可归因的 409。为什么不「原样回显库里那个串」：调用方是按 `status` 分支的
（`succeeded` 就该去检索、`rejected` 就不必再等），一条没约定过的值让它分支不进任何一支，而端点
仍回 200——那比 409 更坏，因为它假装契约没变。同族判据见 `list_grants` 与 `workers/hop_parse.py`
（后者落 `reason="unrecognized_status"` 进作业账目，此处落 HTTP）。

**四、软删隐身，且与「不存在」「跨租户」同一句话。** 作业所属文档被软删后，这一行还在库里
（外键是 `SET NULL`，删文档不删作业），但「一篇已经不存在的文档的导入进度」没有对外含义，
回 200 等于让调用方继续等一个永不落地的终态。三种事实同句的代价是 id 不可枚举——`document_id`
与 `version_id` 会经这个端点外发，那是本仓第一处「同租户内把作业坐标翻成文档坐标」的通路，
所以它的授权边界必须是租户 + 可见性，而不是「调用方自己填一个 id」。per-owner（只有上传者读得到
自己那篇）属文档读端那一轮，见 `rules/ingest.md` 的未收口。

**五、`request_id` 外发，而它是这张表上唯一外发的关联键。** 与口径二那三列的区别是**类别**上的：
`payload` / `dedupe_key` 记的是「我方怎么拼的键」，吐出去就是把键拼法升级成对外契约；`last_error`
记的是「我方内部长什么样」。而 `request_id` 是「哪一发请求」的坐标，且**本来就在响应头上回给过
调用方**（`x-request-id`，见 `rules/http-entry.md` 的「先验形再当关联键」），0010 起才落到作业行。

外发它新增的不是信息，是一条**反向往**的通路：拿着作业行里那枚串去查审计轨迹。那一条不受影响——
`GET /v1/audit/requests/{request_id}` 的角色闸（`require_audit_reader`）调在服务层第一句，把 id 交给
没有审计读权的人，得到的仍是一句 403 而不是别人的轨迹。同租户内「别人那发请求的 id」因此**可知而
不可用**：它不可推导（随机生成或客户端自带）、不可枚举（不是自增坐标）——这正是它适合当关联键而
`dedupe_key` 不适合的原因。**NULL 要照回 NULL**：0010 之前的历史行与没有请求上下文的通路都是空的，
把它渲染成空串就会与「有值但很短」那两格混成一件事（规矩 10）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import String, cast, select

from ...core.errors import ConflictError, NotFoundError
from ...db.models import Document, IngestJob
from ...db.models.common import BIGINT_SIGNED_MAX
from ...db.models.enums import JobKind, JobStatus
from ...workers.checks import require_positive_id

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

__all__ = ["JobProgress", "read_job_progress"]

#: 查不到时的同一句话。三种事实（不存在 / 属别的租户 / 所属文档已软删）共用它，理由见模块口径四。
_NOT_FOUND_MESSAGE = "作业不存在"

#: `detail` 里脏值的截断长度，与 `grants._unreadable_grant_row` 一致。这一列是 `String(32)`，
#: 截断只防「有人拿脏值拼了个超长串塞进日志」，不指望它当安全边界。
_RAW_VALUE_KEEP_LENGTH = 64


@dataclass(frozen=True, slots=True)
class JobProgress:
    """一条 `ingest_job` 的进度快照。**只装标量与枚举，不挂 ORM 实体**。

    挂实体的返回值一旦被调用方在会话关闭后读属性就是 `DetachedInstanceError`（与
    `intake.IntakeResult`、`activation.ActivationResult` 同一条理由）。枚举在这里已经**判过**
    是合法成员（口径三），所以字段类型是枚举而不是原始串——渲染成 JSON 里那个串是端点的事，
    由它显式取 `.value`（`api/acl.py:_change_reads` 同例，不 `dataclasses.asdict`）。

    `job_id` 是回显：轮询者手里本来就有它，但「响应里带坐标」让一次日志行可以脱离请求上下文被
    归因，也让端点的 `data` 与请求路径核对得上。
    """

    job_id: int
    kind: JobKind
    status: JobStatus
    attempts: int
    max_attempts: int
    run_after: datetime | None
    finished_at: datetime | None
    document_id: int | None
    version_id: int | None
    #: 排出这一条作业的请求 id（0010 起的列）。`None` 是合法值不是缺省：历史行与无请求通路都是空的
    request_id: str | None


def read_job_progress(session: Session, *, tenant_id: int, job_id: int) -> JobProgress:
    """按 (租户, 作业 id) 读一次进度。读不到就是 `NotFoundError`（404），三种下场同一句话。

    两个 id 坏法的分界是刻意的，别顺手统一：

    - `tenant_id` 来自 `ActorContext`，已经过身份接缝那道闸。它坏成非正整数是**我方装配错了**，
      所以走 `workers/checks.require_positive_id` 那条裸 `ValueError`（规矩 21：越过 pydantic 的
      `ValueError` 是我方 bug → 500 + 日志）。真让它带着越界值触库，谓词只是恒不成立，
      于是把「装配错了」读成「查无此作业」——那是把 bug 藏进一条正常响应。
    - `job_id` 是**这次请求填的坐标**。越界或非整数的正确说法是「本租户下没有这样一个作业」，
      那句话对垃圾输入同样成立，所以就地 404，不触库。不触库这一步是必需的：越界整数在 SQLite
      **绑定参数期**抛 `OverflowError` → 用户侧 500（2026-12-13 实测形状，
      `rules/http-entry.md` 的 `BIGINT_SIGNED_MAX` 一节）。HTTP 那层 `le=` 挡的是这次请求，
      挡不住绕开 pydantic 的直调方（本轮步 C' 的名册写端、运维脚本），与
      `services/acl/guards.py:positive_id`
      为何自己再判一遍上界是同一条判断。`bool` 必须单挡——它是 `int` 的子类，
      `job_id=True` 会让谓词变成 `id == 1`，把「输入是垃圾」读成「租户的第一条作业」。
    """
    tenant = require_positive_id("tenant_id", tenant_id)
    if not _is_plausible_id(job_id):
        raise _not_found(tenant, job_id)

    row = session.execute(
        select(
            IngestJob.id,
            cast(IngestJob.kind, String()),
            cast(IngestJob.status, String()),
            IngestJob.attempts,
            IngestJob.max_attempts,
            IngestJob.run_after,
            IngestJob.finished_at,
            IngestJob.document_id,
            IngestJob.version_id,
            IngestJob.request_id,
        )
        .where(IngestJob.tenant_id == tenant, IngestJob.id == job_id)
        .limit(1)
    ).first()
    if row is None:
        raise _not_found(tenant, job_id)

    document_id = None if row.document_id is None else int(row.document_id)
    if document_id is not None and not _document_is_visible(session, tenant, document_id):
        # 所属文档读不到 ⇒ 与「这条作业不存在」同一句话（口径四）
        raise _not_found(tenant, job_id)

    return JobProgress(
        job_id=int(row.id),
        kind=_checked_kind(row.kind, job_id=job_id),
        status=_checked_status(row.status, job_id=job_id),
        attempts=int(row.attempts),
        max_attempts=int(row.max_attempts),
        run_after=row.run_after,
        finished_at=row.finished_at,
        document_id=document_id,
        version_id=None if row.version_id is None else int(row.version_id),
        request_id=row.request_id,
    )


def _is_plausible_id(value: object) -> bool:
    """`job_id` 是否可能是某一行的主键。越界与非整数一律「不可能」，由调用方翻成 404。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    return 1 <= value <= BIGINT_SIGNED_MAX


def _document_is_visible(session: Session, tenant_id: int, document_id: int) -> bool:
    """所属文档在本租户下存在且未软删。

    谓词带 tenant 而不是取回来再比（规矩 14 的那一族：不带就是把跨租户存在性做成可探测的）。
    取 `Document.id` 一列 + `is_(None)` 判软删，不加载实体——`document.status` 也是枚举列，
    整实体读会把这一列的脏值变成第二个 500 来源，而本函数只关心「这一行能不能被看见」。
    """
    hit = session.execute(
        select(Document.id)
        .where(
            Document.id == document_id,
            Document.tenant_id == tenant_id,
            Document.deleted_at.is_(None),
        )
        .limit(1)
    ).first()
    return hit is not None


def _checked_kind(raw: object, *, job_id: int) -> JobKind:
    try:
        return JobKind(str(raw))
    except ValueError:
        raise _unreadable_row(job_id=job_id, column="kind", raw=raw) from None


def _checked_status(raw: object, *, job_id: int) -> JobStatus:
    try:
        return JobStatus(str(raw))
    except ValueError:
        raise _unreadable_row(job_id=job_id, column="status", raw=raw) from None


def _unreadable_row(*, job_id: int, column: str, raw: object) -> ConflictError:
    """作业行的枚举列躺着成员外的值。

    `job_id` 进 `message` 不违反「内部标识只进 `detail`」：它就是本端点正常响应里那一格
    （`services/acl/grants.py:_unreadable_grant_row` 同一条分界）。**列名进 `message`** 是必要的
    指向——读者要知道该修哪一列；但**表名不进**，那是把 schema 发给客户端。脏值本身只截断进
    `detail`，走 `register_error_handlers` 那句 `logger.warning`，出到客户端的只有状态与进度。
    """
    return ConflictError(
        f"编号 {job_id} 的作业记录在 {column} 列上读不懂，这一条作业先按内部排障处理",
        detail={
            "job_id": job_id,
            "column": column,
            "value": str(raw)[:_RAW_VALUE_KEEP_LENGTH],
        },
    )


def _not_found(tenant_id: int, job_id: object) -> NotFoundError:
    return NotFoundError(
        _NOT_FOUND_MESSAGE,
        detail={"tenant_id": tenant_id, "job_id": str(job_id)},
    )
