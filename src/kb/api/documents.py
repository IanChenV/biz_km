"""文档域的 HTTP 面。今天四枚路由：`POST /v1/documents`（导入链路对外的第一个入口）、
`GET /v1/documents`（列表，分页判据新立）、`GET /v1/documents/{document_id}`（详情，兑现
`docs/api.md` 挂着的那笔在册欠账——回执交出坐标，而此前全仓没有任何端点读得回它）与
`DELETE /v1/documents/{document_id}`（软删 + 冻结本篇仍 pending 的作业）。
删除**长在本文件而不是新开一份**是既有裁决（**同域端点同文件**；
`jobs.py` 单独成文件是因为那是另一个域：作业账目不是文档主档）。

上传的业务本身（探测 → 落库 → 写对象 → 排队）住在 `services/ingest/intake.py`，详情的业务
（窄读、指针判据、脏枚举、软删隐身）住在 `services/documents/reads.py`，删除的业务
（角色闸 → 锁读 → 落墓碑 → 冻作业）住在 `services/documents/removal.py`。四个端点合起来，
本文件只做五件事：**读形状、量字节、把配置翻成标量、把值对象渲染成信封、把入参挡在 pydantic
里**。业务判断一件都不放这里——`accept_upload`、`read_document_detail` 与
`soft_delete_document` 收的全是标量，正是为了让端点是唯一需要做这个翻译的地方
（`services/ingest/__init__.py` 头注释那条）。

四件翻译里有一处**必须**在本轮做对：`upload_max_bytes` 同一个值要递给两道闸与受理层。
递成两个不同来源（端点自己读一次 `Settings`、intake 再读一次）就会漂移成「上传上限」与
「解析上限」两种说法，而它们是两个配置项。所以上限只在 `_upload_cap()` 取一次，往下传。

multipart 的形状闸（`form_limits`）与大小闸（`api/deps.py` 两道）互不重叠：大小闸管单个文件
多大，管不到「一千个小文件各建一个临时文件」；形状闸反之。三层都要，缺任何一层留下的都是
一个静默的放大面。

**成功码恒 200**，新建与去重命中同形：调用方要分支的是「有没有新作业要等」，那个事实住在
`data.deduped` 与 `data.job_id` 里。把布尔事实编码进 200/201，是让每个客户端都写一遍状态码
分支还看不出为什么。响应体九个字段的顺序就是 `IntakeResult` 的字段顺序（`dataclasses.asdict`），
所以「加了个字段」在 `docs/api.md` 与两个门禁用例里同时可见。

`asdict()` 直出意味着**本端点没有第二道渲染层**，这是 2026-12-13 步 R 之后要担住的一句话：命中支
把 `document_id` / `version_id` / `version_no` / `status` 全置 `None`（不给只被验过「库可写」的
调用方可跟进的 id，见 `intake.py` 的 `IntakeResult`），而这件事只由服务层的构造期不变式守着，
这里不加判断也不该加——在端点里补一道「命中就抹掉」的清洗，就有两个真值来源，而漏掉的那一个
长得和正确的那个一样。九个**键**不许在命中时省略：客户端按键名分支，`test_api_docs.py` 比的也是
键集，删字段与「这个端点从来没这个字段」在响应上完全同形。

**两种渲染并存是刻意的**：上传 `asdict` 直出，详情走 `_document_reads` 逐键显式渲染。差别不在
风格，在服务层有没有构造期那道闸——`IntakeResult.__post_init__` 挡得住形状，`DocumentDetail`
没有那道闸，`asdict` 就会把「服务层多取一列」静默变成「对外多承诺一列」，而这一步不红
（规矩 20：进字段表就要同步文档并红门禁）。`api/jobs.py:_progress_reads` 是显式那一支的先例。

不在这里做的事，以及为什么（写下来是为了别让下一个人顺手补）：

- **不建桶**（`s3.ensure_bucket` 仍零生产调用方）。桶由部署侧预置。在这里静默建桶会让
  「桶名写错」变成「成功写进了一个新桶」——一次没人会发现的错。缺桶的下场是 502
  `upstream_error`，看得见，且 `docs/api.md` 写着。
- **不做流式落盘**。`read_capped_body` 把整份体读进内存（峰值约 2 倍上限），因为摘要、
  探测与 `put_bytes` 都要全量字节。改成流式要动 `raw_store` 与探测层，是一轮独立改动。
- **不挡「把体写到磁盘」**。这一层挡不住：starlette 在**任何依赖运行之前**就把 multipart 解完
  并落进 `SpooledTemporaryFile`。为什么不用它自带的 `max_body_size`（那个确实能在字节上盘前断）、
  以及实测的两种 413 形状，都写在 `api/deps.py` 的表下面，本文件不抄第二份。本轮交付的是
  「我方不把它读进内存、不为它写库」，不是「它没到过磁盘」。
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Query, Request, UploadFile

from ..core.config import Settings
from ..core.db_sync import SessionDep
from ..db.models.common import BIGINT_SIGNED_MAX, utc_now
from ..services.documents import (
    DocumentDetail,
    DocumentListItem,
    DocumentRemoval,
    list_documents,
    read_document_detail,
    soft_delete_document,
)
from ..services.ingest import accept_upload
from .deps import read_capped_body, reject_oversized_request
from .fields import DocumentIdPath
from .identity import ActorDep
from .storage import ObjectStorageDep

router = APIRouter(tags=["documents"])

#: 一次上传只吃**一个**文件部件。留 1 而不是默认 1000 的理由不是省内存，是静默：
#: 两个 `file` 部件时 starlette 会给出两条同名项，FastAPI 取最后一条、**不报错**——
#: 于是「客户端以为传了两份」而库里只有一篇，且回执是 200。
MAX_FILE_PARTS = 1

#: 非文件部件的个数。这里给 2 而不是本端点声明的 1，是为了让「一个本该是文件的部件没有
#: `filename=`」落到 pydantic 手里（422，`meta.problems` 会点名 `file` 字段），而不是被
#: starlette 的字段上限挡成一句裸 400。判定权留给能解释它的那一层。
MAX_FORM_FIELDS = 2

#: 非文件部件的字节上限。`kb_id` 是十进制 id，4KiB 已经宽到离谱；给到 1MiB（starlette 默认）
#: 就等于允许「往 `kb_id` 里塞一篇论文」，而那在 pydantic 那里也只是 422——白收一份体。
#: 文件部件不受此值约束（`formparsers.py` 只在 `part.file is None` 时比它）。
MAX_FORM_FIELD_BYTES = 4 * 1024

#: 列表默认页大小。取 20 不是基准而是「后台一屏 + 一次往返」的量级判断；真正进契约的是
#: **两枚数都对外写在 `docs/api.md`**，客户端据此决定并发拉几页。不写进函数签名当字面量
#: （照 `api/search.py` 里 `CANDIDATE_WIDTH` / `SNIPPET_MAX_CHARS` 的既有习惯）。
DOCUMENTS_PAGE_SIZE_DEFAULT = 20

#: 列表页大小上界。越界**报 422 而不是夹取**——判据与 `api/search.py` 的 `top_k` 上界同一条
#: （放行 500 等于让客户端以为自己要多一点就多一些），而游标分页上夹取多一层坏处：
#: `has_more` 与 `next_before_id` 跟着实际条数走，客户端按 500 记账、按 100 收到，
#: 游标推进的步长就成了两套数。
DOCUMENTS_PAGE_SIZE_MAX = 100


def _upload_cap(settings: Settings) -> int:
    """上传上限。端点里 `app.state.settings` 只读一次，这个数是它的一个派生值。

    刻意不自己从 `Depends(get_settings)` 取：那条路返回的是进程级缓存那份，
    `create_app(settings=...)` 注入的配置会被静默顶掉——测试里改了上限却读到 20MiB，
    生产里同一个毛病会把闸配松（与 `api/health.py:readiness` 同一处读法）。
    """
    return settings.upload_max_bytes


@router.post(
    "/v1/documents",
    form_limits={
        "max_files": MAX_FILE_PARTS,
        "max_fields": MAX_FORM_FIELDS,
        "max_part_size": MAX_FORM_FIELD_BYTES,
    },
)
def upload_document(
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    storage: ObjectStorageDep,
    file: Annotated[UploadFile, File()],
    kb_id: Annotated[int, Form(gt=0, le=BIGINT_SIGNED_MAX)],
) -> dict[str, Any]:
    """收一份文件，落 `document` + `document_version` + `ingest_job`，返回受理账目。

    同步 `def`：`accept_upload` 与对象存储 driver 都是同步的，写成协程会在事件循环里阻塞
    （与 `/readyz` 同一条理由，`api/health.py` 的注释）。

    `kb_id` **不给默认值**：实测带默认值的 Form 字段遇到空串会读成「未提供」而静默用默认值
    （`kb_id=""` → 200 且落进默认那个库），那是把一个客户端笔误变成一次错误写入。

    上下界都挡在 pydantic 层，各自挡掉一种 500。下界：`kb_id=0` 若放行，会走到
    `workers/checks.require_positive_id` 抛裸 `ValueError`（规矩 21）。上界更反直觉——
    越界的 id「库里没有」本该是 404，但它到不了那句 SELECT：2026-12-12 本机实测，SQLite 绑定
    `2**70` 在 `cursor.execute` 就抛 `OverflowError: Python int too large to convert to
    SQLite INTEGER`，不在 `AppError` 映射表里 ⇒ 500。数值 import 自 `db/models/common.py`
    （与 `BigIntPK` 同一列、同一句话），不在这儿再抄一遍字面值。

    端点体内的次序是「最便宜的在前」：先比一个头里的数（`reject_oversized_request`），再逐块读
    并比实读的字节（`read_capped_body`），两者都在 `accept_upload` 之前——后者还要查库、算 sha、
    写对象。**别说成「413 不烧一次库」**：FastAPI 先解依赖再进函数体，而 `ActorDep` 那一步已经
    为身份展开查过若干次 SELECT（2026-12-12 核过执行序）。413 省的是**受理层自己的**那次查库与
    写对象，不是整条请求的库往返。顺序本身是对的——身份闸必须在大小闸之前，否则匿名者可以拿
    413/413 之外的差异试探上传上限。
    """
    # 配置在这个端点里只读这一次，`cap` 与 `s3_bucket` 都是它的派生值（读两遍会漂移成
    # 「上限来自一份、桶来自另一份」）
    settings: Settings = request.app.state.settings
    cap = _upload_cap(settings)
    reject_oversized_request(request.headers, max_bytes=cap)
    raw = read_capped_body(file.file, max_bytes=cap)

    # `file.filename` 的类型是 `str | None`，`accept_upload` 收 `str`。归到空串做两件事：让
    # 类型过得了 mypy（去掉 `or ""` 是 `make type` 红，不是 `make test` 红——2026-12-12 变异复验
    # 记的就是这一条），以及万一真递进来 `None`，落到 `_require_display_name` 是 422
    # `empty_file_name` 而不是裸 `ValueError`（→ 500）。**空串那一支不由这里负责**：
    # `"" or ""` 还是 `""`，让 `filename=""` 落成 422 的是受理层那道判空，不是这个回退。
    # 而 `None` 今天从 HTTP 进不来——没有 filename 的部件根本不被当成文件部分
    # （`test_a_part_without_a_filename_is_422_not_a_none_handed_downstream`）。
    result = accept_upload(
        session,
        storage,
        raw=raw,
        file_name=file.filename or "",
        kb_id=kb_id,
        tenant_id=actor.tenant_id,
        uploader_id=actor.actor_user_id,
        bucket=settings.s3_bucket,
        max_bytes=cap,
        # 声明值只作探测的第三条证据，不入库（`intake.py` 的 `declared_mime` 注释）
        declared_mime=file.content_type or None,
        # 这一次请求的 id 往下传给两条作业（PARSE 与 ACL_RECOMPUTE 带同一枚）；
        # `ActorContext.__post_init__` 已保证它非空且装得下列宽，故这里不再判形
        request_id=actor.request_id,
    )
    return {"success": True, "data": asdict(result)}


@router.get("/v1/documents")
def read_documents(
    actor: ActorDep,
    session: SessionDep,
    page_size: Annotated[int, Query(ge=1, le=DOCUMENTS_PAGE_SIZE_MAX)] = (
        DOCUMENTS_PAGE_SIZE_DEFAULT
    ),
    before_id: Annotated[int | None, Query(gt=0, le=BIGINT_SIGNED_MAX)] = None,
    kb_id: Annotated[int | None, Query(gt=0, le=BIGINT_SIGNED_MAX)] = None,
) -> dict[str, Any]:
    """读本租户的一页文档主档。游标分页，判据全部住在 `services/documents/reads.py` 口径五。

    **`before_id` / `kb_id` 取 `Annotated[int | None, Query(...)]` 写法**，与 `search.py` 的
    `Body` 好形状两族统一。原稿给的理由是「另一种写法会让约束整条失效」（`api/search.py`
    的 `_TopK` 在 `Body` 上的已量读数）并把外推到 `Query` 当成本端点的承重——2026-12-14 首跑**否证了
    外推**：`Annotated[int, Query(...)] | None` 在 `Query` 上约束照旧生效（`?before_id=0` 仍是
    422），`Body` 那侧更像字段被找错了地方而非约束被放宽。写法不改，理由改为「一处真值 +
    两族同形」；「越界被读成没传」在游标上的下场名（**回到第一页**）仍由 `?before_id=0` 的
    422 用例与内联哨兵格各自钉住（`tests/test_api_documents_list.py`）。

    `page_size` 的默认值**只能**写 Python 默认值：初稿把它放进 `Query(...)`，FastAPI 0.165 在
    **装饰期**直接 `AssertionError`（`` `Query` default value cannot be set in `Annotated` ``，
    2026-12-14 首跑炸出——`Query` 与 `Form`/`Body` 不同族，后两族允许，这一族只许 `...` 或省略）。
    「形状与缺省分居两处早晚漂移」的担心因此不是可选项，是版本钉死的语法。上下界都要——
    下界 `ge=1` 挡的不是审美，是「游标停住且零报错」。2026-12-14 变异复验把它的承重
    量成了实际读数：**只摘 `ge=1` 替身级 29 格全绿**（服务层 `page_size < 1` 那道闸接住，
    local 档 `ValueError`→422 的糖；而生产走 `Exception` 分支是 **500**——`ge=1` 在生产
    的真实作用是把这一下场钉成 pydantic 的 422）；**双闸齐摘才量出停摆形状**：
    `?page_size=0` → 200 + `documents: []` + `has_more=true` + `next_before_id=null`，
    翻页客户端永远停在第一页且零报错（`limit(0+1)` 多取一行预判的逐字下场）。两闸互备、
    都不可少，单摘任一都不构成「这格被用例守着」的证据。
    上界越界**报 422 不夹取**（`DOCUMENTS_PAGE_SIZE_MAX` 那条注释）。不带 `strict=True`：
    查询串与路径一样恒为字符串，`?page_size=20` 的串形态应当 200——步 Q 那条只量过路径参数，
    这里是 `Query` 侧的第一发实测（用例同名钉住）。

    **可见性只到租户边界**，与详情、作业进度逐字一致（用户裁决；不对称在「写端设角色闸」——
    `require_document_admin` 属步 AC，别「顺手统一」）。空页仍 200 + `documents: []`：
    「这一页没有」与「这篇读不到」是两件事，后者才归 404 那族同句。不交 `total`、
    不 join `knowledge_base`（软删库的文档仍列出——与 `/v1/search` 同一现状，判定非遗漏，
    逐条在 `docs/api.md` 本节与 `reads.py` 口径五）。

    本端点也是全仓**第一枚成功体带 `meta` 的端点**：`{success, data, meta}` 的信封里 `meta`
    本来就可选（`core/errors.py` 只钉失败体），分页判据是它第一个消费者——游标的两枚信号
    不许折进 `data`（与字段表对拍抢层级），也不许用「`documents` 空」顶替 `has_more`。
    """
    page = list_documents(
        session,
        tenant_id=actor.tenant_id,
        page_size=page_size,
        kb_id=kb_id,
        before_id=before_id,
    )
    return {
        "success": True,
        "data": {"documents": [_document_list_row(item) for item in page.items]},
        "meta": {"has_more": page.has_more, "next_before_id": page.next_before_id},
    }


@router.get("/v1/documents/{document_id}")
def read_document(
    actor: ActorDep,
    session: SessionDep,
    document_id: DocumentIdPath,
) -> dict[str, Any]:
    """读回一篇文档的主档与现役版进展。上传回执里那个 `document_id` 从这里读回去。

    **可见性只到租户边界**：不加角色闸、不判 owner——与 `GET /v1/jobs/{job_id}` 逐字一致
    （判据出处 `rules/http-entry.md` 的作业进度读端一节）。同路径的 `DELETE` 设
    `require_document_admin`，「读端不设、写端设」那条不对称是判定，别顺手统一
    （为什么这一侧不设：用户裁的是读端可见性 = 租户边界，判据在 `guards.py` 那枚闸的 docstring）。

    读不到的三种事实（不存在 / 属别的租户 / 已软删）⇒ 404 同一句「文档不存在」，与
    `services/acl/grants.py` 三枚端点同一句话术——分开报就把这枚端点做成文档 id 枚举机。
    **坐标越界经 HTTP 到不了服务层**：`DocumentIdPath` 的双界先跑（422，`api/fields.py`），
    服务层那道同形自查只为绕开 pydantic 的直调方活着，两侧各挡一次、不互相顶替。

    `status` / `version_no` / `current_version_id` 三列同生同灭：**激活前恒 null**——指针
    `current_version_id` 的唯一写者是 `services/ingest/activation.py`，这不是缺数据而是
    「还没有任何一版对外生效」的形状。`status` 的词汇表与上传回执**同一套**
    （`VersionStatus`，不是 `DocumentStatus`）；`Document.status` 零写者，不外发
    （`services/documents/reads.py` 口径二）。判版本取指针不取 `MAX(version_no)`，
    也不嵌作业进展（`rules/ingest.md` 把 `read_job_progress` 定为唯一通路）。

    同步 `def`：服务层是同步 Session，与上传端点、`/readyz` 同一条理由。
    """
    detail = read_document_detail(
        session,
        tenant_id=actor.tenant_id,
        document_id=document_id,
    )
    return {"success": True, "data": _document_reads(detail)}


@router.delete("/v1/documents/{document_id}")
def remove_document(
    actor: ActorDep,
    session: SessionDep,
    document_id: DocumentIdPath,
) -> dict[str, Any]:
    """软删一篇文档：落 `document.deleted_at`，并把本篇仍 pending 的作业定点判死。

    **坐标是详情那个同一个对象**：`DocumentIdPath` 从 `api/fields.py` import，不在本文件
    再写一枚 `Annotated[int, Path(...)]`。「同一对边界、同一个理由」在这里必须是字面意义上的
    同一个对象——写两枚就会有一枚先漂，而路径坐标的上下界是挡 SQLite 绑定期
    `OverflowError` → 500 的那道闸（`fields.py` 的注释与本文件 `kb_id` 那一段同源）。

    **设角色闸，且闸在任何文档读之前**（判据与服务层位置全在 `services/acl/guards.py` 的
    `require_document_admin`）：非管理员拿一个不存在的坐标得到 **403 而不是 404**。这条与
    「读端不设闸」（详情/列表只到租户边界）的不对称是判定，别顺手统一。

    **成功码 200，重放幂等**：命中已软删 ⇒ 200 + `already_applied=True`，`deleted_at` 回库里
    那一行的真值而不是本次时刻（`removal.py` 口径三）。一次网络重试不该逼出客户端的错误分支，
    与三枚授权端点的 `absent` 同一族判据。响应体平铺四格、不嵌一层，理由与 `_document_reads`
    同一条（字段表闸只比 `set(body["data"])` 顶层）。

    `now = utc_now()` 在**端点里读一次**再注入：服务层不自己取时钟（`workers/**` 全部时间入口
    同一条口径——时钟由调用方给，否则替身级没法断言「墓碑与作业 `finished_at` 是同一时刻」）。
    只读一次也是承重的：两处各取一次会得到两个时刻，而「删除那一刻」在账目上必须是一个时刻。

    本端点**零提交**——提交点在 `core/db_sync.get_session`（`tests/test_app.py::_COMMIT_QUOTA`
    按数量钉，`api/documents.py` 的配额是 0）。也不碰索引、不碰 `document_acl`：删除后这篇
    在**引用层**立刻引不出（`live_titles` 的 `deleted_at IS NULL`，而 `/v1/search` 的命中一律过
    `load_citations`），Milvus 里的行仍在——**「删了就检索不到」的射程只有引用层那么宽**，
    索引侧清理属后续轮（`removal.py` 口径四）。
    """
    removal = soft_delete_document(
        session,
        tenant_id=actor.tenant_id,
        operator_id=actor.actor_user_id,
        document_id=document_id,
        now=utc_now(),
    )
    return {"success": True, "data": _removal_reads(removal)}


def _removal_reads(removal: DocumentRemoval) -> dict[str, Any]:
    """`DocumentRemoval` → 对外四格。显式逐键，与 `_document_reads` 同一判据（无构造期闸）。

    `deleted_at` 是 naive UTC 的 ISO 串，**不带 `Z` 也不带 `+00:00`**（库里存的就是裸值，
    `db/models/common.py` 的 `UTCDateTime`；补时区等于凭空造一个库没有的事实）。
    `jobs_rejected` 是**计数**而不是 id 清单——它是规矩 10 那一格：「冻结了 0 条」与
    「压根没去看」必须在响应上分得开，而清单本身对外没有可跟进的动作（终态行不可回退）。
    """
    return {
        "document_id": removal.document_id,
        "deleted_at": removal.deleted_at.isoformat(),
        "already_applied": removal.already_applied,
        "jobs_rejected": removal.jobs_rejected,
    }


def _document_reads(detail: DocumentDetail) -> dict[str, Any]:
    """`DocumentDetail` → 对外十四格。

    键集与 `docs/api.md` 的字段表由 `tests/test_api_docs.py` 拿真响应对拍，它取的是
    `set(body["data"])`——**只比顶层**，所以这里平铺、不嵌 `current_version: {...}` 一层：
    嵌了子格每一列都脱离字段表，改名加列删列全不红，而这道闸存在的全部理由就是
    「文档字段 == 真响应键集」。

    不 `dataclasses.asdict`：枚举要显式 `.value`（`asdict` 出成 repr 还是对象取决于序列化路径，
    而字段表拍的是 JSON 里那个串，`api/jobs.py:_progress_reads` 同例）。`created_at` /
    `updated_at` 是 naive UTC 的 ISO 串，**不带 `Z` 也不带 `+00:00`**——库里存的就是裸值
    （`db/models/common.py` 的 `UTCDateTime`），这里补时区等于凭空造一个库没有的事实
    （与 `api/jobs.py` 那条逐字同判据）。`file_sha256` 与 `size_bytes` 已由上传回执对外，
    带上不新增暴露面；`object_key` 是对象存储坐标，`a9523b5` 那笔裁决把它挡在响应体外。
    """
    return {
        "document_id": detail.document_id,
        "kb_id": detail.kb_id,
        "title": detail.title,
        "file_name": detail.file_name,
        "mime_type": detail.mime_type,
        "size_bytes": detail.size_bytes,
        "file_sha256": detail.file_sha256,
        "source": detail.source.value,
        "acl_level": detail.acl_level.value,
        "status": None if detail.status is None else detail.status.value,
        "version_no": detail.version_no,
        "current_version_id": detail.current_version_id,
        "created_at": detail.created_at.isoformat(),
        "updated_at": detail.updated_at.isoformat(),
    }


def _document_list_row(item: DocumentListItem) -> dict[str, Any]:
    """`DocumentListItem` → 对外五格。

    显式逐键而非 `asdict`：`DocumentDetail` 那一支的理由在这里同样成立（值对象没有构造期
    闸时，`asdict` 会把「服务层多取一列」静默变成「对外多承诺一列」）。列表还多一层裸奔：
    `test_api_docs.py` 的字段表闸只比 `data` 顶层（这里只有 `documents` 一格），**元素内部的
    列没有任何机器闸**——清单靠这份函数与 `docs/api.md` 的人审对齐，用例
    `test_an_element_carries_exactly_five_columns` 是同集断言的唯一代班（它在，但它在的是
    本文件而不是门禁，这句话同步写在小节与台账里，别让下一个人以为这里有对拍）。

    时间列与详情同一判据：naive UTC 的 ISO 串，不带 `Z` 也不带 `+00:00`
    （库里存的就是裸值，`db/models/common.py` 的 `UTCDateTime`）。
    """
    return {
        "document_id": item.document_id,
        "kb_id": item.kb_id,
        "title": item.title,
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
    }
