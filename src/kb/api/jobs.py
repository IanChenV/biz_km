r"""作业进度的 HTTP 面：今天只有 `GET /v1/jobs/{job_id}` 一枚只读端点。

业务判断全在 `services/ingest/progress.py`（窄读、软删隐身、脏枚举、`request_id` 为什么外发），
这里只做两件事：把路径参数翻成坐标、把 `JobProgress` 渲染成信封字段。四条只在端点成立的口径。

**一、授权只到租户边界，不加角色闸。** 这与 `api/acl.py` 的三枚端点**刻意不同**，差别在数据里躺着
什么：那份列表正面回答「谁能看这篇」，是裁决结果，所以必须管理员视图；这一份回答「我排的那条作业
走到哪儿了」，而**排队的人正是普通上传者**（`POST /v1/documents` 对上传者不放管理员角色）。给它加
`require_grant_admin` 等于让最需要的读者拿不到最需要的那句话，端点用途当场作废。租户隔离 + 软删隐身
是这里的边界，per-owner（只有上传者读得到）属文档读端那一轮——见 `rules/ingest.md` 的未收口。

**二、成功响应有十个键，`last_error` 不在里面。** 失败原因今天归运维（日志与
`ingest_job` 表），不归 API 面。判据与代价写在 `services/ingest/progress.py` 的模块口径二：那一列
折进了对象存储坐标，且不含可分支的 `AppError.code`。所以「作业为什么判死」这个问题在本端点上只能
问到 `status="rejected"` 为止，**这是范围不是遗漏**。

第十格 `request_id` 是**关联键而不是进度**（0010 起的列，口径五在 `progress.py`）：它不参与
任何判定，`None` 要照回 `null` 而不是空串——「这一条没有请求上下文」与「有一枚很短的 id」是
两件事，并成一格就再也分不清历史行与 0010 之后漏接的那一发（规矩 10）。

**三、读不到一律 404 同一句话。** 不存在 / 属别的租户 / 所属文档已软删 / 坐标越界，四种事实共用
「作业不存在」。分开报就把这个端点做成了一台 id 枚举机——它外发 `document_id`，而全仓此前没有任何
通路能把一个整数翻成本租户的文档坐标（文档读端还没交付）。身份层那句（「用户不存在或不属于当前
租户」）与这句**不合并**：那是身份，这是坐标，运维据此分得清算法还是查数据。

**四、路径参数不带 `strict=True`**，与 `api/fields.py` 的 `DocumentIdPath` 同一个理由（那条理由的
canonical 自 2026-12-14 步 AA 起住在 `fields.py`）：路径值永远是字符串，2026-12-13 本机实测
（fastapi 0.165.2）带 strict 的整数路径注解直接 422，端点恒不可用。
上界 `le=BIGINT_SIGNED_MAX` 与服务层那道自查是两侧各挡一次（HTTP 挡这次请求，服务层挡绕开 pydantic
的直调方），不互相顶替。
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path

from ..core.db_sync import SessionDep
from ..db.models.common import BIGINT_SIGNED_MAX
from ..services.ingest.progress import JobProgress, read_job_progress
from .identity import ActorDep

router = APIRouter(tags=["jobs"])

#: 作业的坐标。**不带 `strict=True`**，理由见模块 docstring 第四条。
JobIdPath = Annotated[int, Path(gt=0, le=BIGINT_SIGNED_MAX)]


@router.get("/v1/jobs/{job_id}")
def read_job(
    actor: ActorDep,
    session: SessionDep,
    job_id: JobIdPath,
) -> dict[str, Any]:
    """查一条入库作业的进度。回执坐标 `data.job_id` 从这里读回去。

    `kind` / `status` 渲染的是枚举的**落库值**（`parse` / `indexing` 这类小写串），显式取 `.value`
    而不是 `dataclasses.asdict`——后者出成 repr 还是对象取决于序列化路径，而字段表拍的是 JSON 里
    那个串（`api/acl.py:_change_reads` 同例）。

    `run_after` / `finished_at` 是 naive UTC 的 ISO 串，**不带 `Z` 也不带 `+00:00`**：库里的时间列存
    的就是裸值（`db/models/common.py` 的 `UTCDateTime`），我方在这里补时区等于凭空造一个库没有的
    事实。调用方要知道时刻，按 UTC 解释这两列即可；`pending` 行的 `run_after` 可以是 `null`
    （那是「立刻可跑」的形状，与 `claim` 谓词里的 `OR run_after IS NULL` 同一件事），
    未终态的行 `finished_at` 恒为 `null`。

    这里**不给 `ingest_job` 那一行加 `FOR UPDATE`**：`get_session` 在响应之后才提交，读端点持住行锁
    会让 worker 的结算（它对同一行走阻塞的 `FOR UPDATE`）等在这次轮询后面。判据与逐条理由在
    `services/ingest/progress.py` 的模块口径一。
    """
    progress = read_job_progress(session, tenant_id=actor.tenant_id, job_id=job_id)
    return {"success": True, "data": _progress_reads(progress)}


def _progress_reads(progress: JobProgress) -> dict[str, Any]:
    """`JobProgress` → 对外十格。

    键集与 `docs/api.md` 那张字段表由 `tests/test_api_docs.py` 对拍真响应，改名不动文档当场红。
    `payload` / `dedupe_key` / `locked_by` / `locked_at` / `started_at` / `last_error` 一律不渲染
    （口径二）——**加一格之前先回去读那一条**，别在这里顺手。`request_id` 是 0010 之后唯一
    新加的一格，它的准入理由与「为什么不算进口径二」在 `progress.py` 口径五。
    """
    return {
        "job_id": progress.job_id,
        "kind": progress.kind.value,
        "status": progress.status.value,
        "attempts": progress.attempts,
        "max_attempts": progress.max_attempts,
        "run_after": None if progress.run_after is None else progress.run_after.isoformat(),
        "finished_at": None if progress.finished_at is None else progress.finished_at.isoformat(),
        "document_id": progress.document_id,
        "version_id": progress.version_id,
        "request_id": progress.request_id,
    }
