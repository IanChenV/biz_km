"""`docs/api.md` 与实际注册的路由、依赖图、错误码、响应字段必须同源。

文档的门禁价值不在「有没有写文档」，而在「改了代码不改文档会不会被发现」。十四条断言各挡一种
静默形状：漏写端点或写了不存在的端点（调用方打不到 / 照着打拿 404）、身份标注写反（把要 401 的
端点说成公开）、新增错误码不进表（调用方按不存在的码分支）、码在两张表里各留一份（「今天不可达」
那句变成假话）、表里的 HTTP 抄上一行（413 写成 422 在通用 4xx 分支里看不出文档说过别的）、
文档写的成功码与真响应不同（按 200 判成功的客户端把每次上传读成失败）、响应字段改名而文档留旧名
（照着解析拿 `None`）、把主体集合写进 `whoami`（交付一个枚举接口）。

写端点进来以后，「真打一发请求」从「无脑 GET」变成了一件要**记形状**的事：`POST /v1/documents`
要带 multipart、要有一个真存在的 `kb_id`、要让对象存储有替身。那份形状记在 `_CALLS` 里而不是
散在各用例里，因为两条断言（字段表、成功码）都要用同一发请求；`_CALLS` 的键集与运行时路由树
对拍，所以**新增端点而不补 `_CALLS` 会红**——不是静默跳过，是红在「请求形状表少了这一端点」。

问答（`POST /v1/chat/stream`，2026-12-13 步 P）把这件事又推了一格：它的「实际返回键集」不在
响应体顶层，而在流里 `event: done` 那一帧。本文件因此按帧边界拆真响应再取键——仍然只读真响应，
测试里没有第二份字段清单可抄。代价是一条**比不到的东西**要写清楚：SSE 的失败不改状态码，
所以成功码那条断言对问答只核对「没被改成 201」，「这一发成没成」由「流里恰好一帧 done」承担。

判据有两类，各自避开一种具体的假绿：**路由与字段**取自运行时对象（`app.routes` 的递归叶子、
`route.dependant` 的依赖树、端点真返回的键集），不是从源码文本里 grep——后者会把 docstring
里的说明也算成路由；**错误码**反过来必须走 AST 而不是 `AppError.__subclasses__()`，因为未被
import 的错误类根本不在 `__subclasses__` 里，那个集合的大小随测试选择变化（见
`_declared_errors`）。两处共同的红线是 `test_workers_claim.py` 那条老教训：**按结构数，
不按子串数**。
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from starlette.routing import Route
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则建不出表
from kb.api.identity import ID_MAX_CHARS, get_actor
from kb.core.config import Settings
from kb.core.credentials import hash_password
from kb.core.db_sync import build_session_factory
from kb.core.errors import error_envelope
from kb.db.base import Base
from kb.db.models.enums import JobKind, MessageRole, UserRole
from kb.llm.policy import model_chain
from kb.llm.wiring import default_profile_from_settings, embedding_spec_from_settings
from kb.main import create_app
from kb.services.agent.context import REQUEST_ID_MAX_CHARS, ActorContext
from kb.services.agent.ledger import record_tool_traces
from kb.services.agent.outcome import ToolTrace, summarize_arguments
from kb.services.auth import CSRF_HEADER_NAME, SESSION_COOKIE_NAME, issue_session
from kb.services.auth.audit import LOGIN_ACTION, record_auth_event
from kb.services.generation.outcome import AnswerCitation, AnswerOutcome
from kb.services.qanswer.records import record_answer, record_question
from kb.services.qanswer.traces import record_retrieval_trace
from kb.services.retrieval.principals import PrincipalView
from kb.services.retrieval.trace import RetrievalTrace, TraceStage
from kb.workers import enqueue
from storage_fakes import _StubStorage
from stubs import ChatChunk, ChatStub, SearchStub, StubEmbedder, identity_reranker

#: 文档落点。路径写在测试里而不是 CLI 参数：换位置是一次显式动作。
DOC_PATH = Path(__file__).resolve().parents[1] / "docs" / "api.md"

#: 错误码的唯一声明地。与 `test_app.py` 的 `_SRC_ROOT` 同一个根，所以「新增模块」自动在范围内。
_SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "kb"

#: `### GET /v1/whoami` —— 方法大写 + 绝对路径，整行独占。
#: 只捕获**整行**（方法 + 空格 + 路径）：键与文档标题逐字相等，所以文档里改一个字就红。
#: 曾经多套了一层路径分组，键变成「GET /v1/whoami /v1/whoami」，端点侧几条断言全在
#: KeyError 上红——键与标题不逐字相等，这条门禁就从核对变成噪声。
_HEADING = re.compile(r"\A### ([A-Z]+ /[^\s`]*)\s*\Z")

#: 无对应异常类、由 `register_error_handlers` 的兜底分支产出的两个码（`errors.py:102-110`）。
_HANDLER_ONLY_CODES = frozenset({"http_error", "internal_error"})


def _doc() -> str:
    assert DOC_PATH.is_file(), f"API 文档不见了：{DOC_PATH}"
    return DOC_PATH.read_text(encoding="utf-8")


def _split_sections(text: str) -> dict[str, str]:
    """按 `###` 切正文。上一节在遇到**任意**更高级标题时结束，所以不会把下一章吃进来。

    **它不看围栏，所以端点小节里不许出现以 `#` 顶格的 bash 注释**——那一行会把小节截断，
    而三种后果全是「变绿」而不是变红：字段表与成功码找不到锚点之外的内容，`_prose` 同样在
    第一个顶格 `#` 处收口。2026-12-19 写 `mode` 那发 curl 时撞上，红话是「该节没有
    `` `done` 帧字段：`` 清单」——那是本节唯一一次它真的响了，因为被截掉的位置恰好在锚点之前。
    要隔开两条命令就在围栏外写一句散文，另起一个围栏。
    """
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        if line.startswith("### "):
            match = _HEADING.match(line)
            assert match, f"端点小节标题不合门禁格式（应为 `### 方法 /路径`）：{line!r}"
            current = sections.setdefault(match.group(1), [])
        elif line.startswith("#"):
            current = None
        elif current is not None:
            current.append(line)
    return {name: "\n".join(body) for name, body in sections.items()}


def _prose(text: str, heading: str) -> str:
    """取某个 `##` 章节的正文（到下一个 `#` 为止）。"""
    lines = text.splitlines()
    try:
        start = lines.index(heading)
    except ValueError:
        pytest.fail(f"文档缺少章节 {heading!r}")
    for stop in range(start + 1, len(lines)):
        if lines[stop].startswith("#"):
            return "\n".join(lines[start + 1 : stop])
    return "\n".join(lines[start + 1 :])


#: 夹具的租户名与用户名。**登录那一发要按字面打上这两个名字**，所以它们从「夹具里的一个参数」
#: 升成模块常量——两侧必须同源，写两遍的那一份会在改夹具时悄悄落后（与 `path_args` 同一取向）。
_TENANT_SLUG = "acme"
_USERNAME = "alice"
#: 夹具口令。它不是凭据，是一次 `hash_password` 的输入：只在进程内存里存在过，库里落的是散列，
#: 而三条拒登路径的报错逐字同句、不回显任何入参（`services/auth/login.py`）。
#: 本步的门禁只需要「登录能成功」这一条通路，口令策略属建号侧（步 C' / 步 D'）。
_FIXTURE_PASSWORD = "kb-apidocs-gate"
#: seed 那张票的存活秒数。取一小时而不是 `Settings` 的默认 8 小时：这一格要的是「现役」这个状态，
#: 与 TTL 的取值无关；写小一点是为了让「将来有人把 `resolve_session` 的时钟判据写反」更快现形。
_SEEDED_TTL_SECONDS = 3600


@dataclass(frozen=True, slots=True)
class _Live:
    """一个真跑起来的应用：文件库 SQLite（不是 `sqlite://` 内存库）+ 一个可写的知识库。

    必须是文件库——`def` 端点由 starlette 丢进线程池执行，而内存 SQLite 每条连接是一个独立空库，
    跨线程读不到刚 seed 的行，`whoami` 会 403「用户不存在」，测的就不是文档了。同一个理由现在
    还多一条用处：`POST /v1/documents` 要一个**真存在**的 `kb_id`，否则每一发都停在 404 上。

    `document_id`（步 Q 起）同理是给三枚授权端点的一个真存在的坐标：路径参数不是一个可以被
    「客户端随便填」绕过的字段，404 与 200 的差别全在这行 seed 上。
    `job_id`（第四轮步 W 起）是同一件事的第二例——作业进度读端读的是 `POST /v1/documents`
    回执里那个坐标，seed 不出来这一发就是恒 404，字段表那条会红在夹具上。

    `victim_document_id`（第五轮步 AC 起）是**删除那一发专用的第二篇文档**，不复用 `document_id`：
    `DELETE` 会把目标打上墓碑，而同一份 `live` 夹具被字段表与成功码两条断言**逐端点共用**——
    借用 `document_id` 会让排在它后面的每一发（详情、列表、三枚授权）读到一个已软删的靶子，
    红话是「某端点的响应字段表与实际不符」，真相是夹具自相残杀。多 seed 一篇的代价只有一行。

    `department_id` / `roster_user_id`（步 C' 起）是名册写端那五发的两个真坐标，形状与
    `document_id` / `job_id` 完全同族：路径与体里的 id **必须真存在**，否则字段表那条会停在
    404/422 上，红话说的是「响应字段表与实际不符」而真相是夹具没 seed 到。两格各有额外条件：

    - `department_id` 额外要一行 `department_closure` 的**自反行**。`_live_levels` 分两支
      （部门行不在 ⇒ 422，在但缺 `(d,d,0)` ⇒ 409 `closure_self_row_missing`），所以只建部门
      不补闭包，`primary_dept_id` 那一格会稳定撞 409。测试替服务层写闭包不是偷懒——服务层的
      补齐通路属 `create_department`，而本夹具**不走那枚端点拿坐标**（`_CALLS` 的前提是每发
      独立可打，靠前一发的回执喂后一发正是上面 `raw_token` 那段在躲的次序依赖）。
    - `roster_user_id` 是**被改的那个人**，不复用操作者自己：与 `victim_document_id` 同一条
      先例——同一份夹具被两条断言逐端点共用，改自己的档位行会把后面对 `user.role` 说话的
      每一发（三枚授权端点的角色闸）都换成另一个前态。多 seed 一行的代价同样是一行，
      而 `_refuse_self_change`（409）那一支因此根本不需要在门禁里绕。
      操作者给的是 `kb_admin`：名册写端读的 `require_roster_admin` 放行 `kb_admin` /
      `super_admin` 两档，所以过得了这道闸，又不会顺手满足「设别人角色」那枚只认
      `super_admin` 的闸——后者由 `_CALLS` 里的 `role` 取值绕开（回显目标当前角色即不算改
      角色），判据写在 `users.py:update_user`，行为用例属 `test_api_roster.py`，不在门禁里测。

    `qa_session_id`（2026-12-18 问答历史读端起）是给 `GET /v1/qa-sessions/{session_id}/messages`
    的第三个真坐标，与 `document_id` / `job_id` 完全同族：路径里的会话坐标必须**真存在且属于
    `user_id` 本人**，否则那一发停在 404 `会话不存在` 上，红话是「没跑成功：404」
    而真相是夹具没 seed。
    它**不取 `POST /v1/chat/stream` 的回执**——那枚端点确实会产一个属于同一人的会话，但那会让
    `_CALLS` 里的一条依赖另一条的执行结果，正是上面 `raw_token` 那段在躲的次序依赖（两条断言按同一序
    各跑一遍，中间还夹着别的端点，红话就分不清是形状不对还是次序不对）。
    另 seed 一行 `ordinal=0` 的用户消息：字段表那条只比 `data` 顶层键集（`{messages}`），空页也过，
    所以这一格**不是门禁的必需品**，它让本节 curl 示例与文档里那张十四列元素表不是凭空写的——
    元素内部的列本来就没有机器闸（与知识库列表同一处结构性盲区）。

    `qa_trace_message_id`（2026-12-23 任务 3 的⑤起）是同一会话里**答案行**的坐标，给
    `GET /v1/qa/messages/{message_id}/trace`。它与 `qa_session_id` 同族（路径坐标必须真存在且属于
    主身份，否则那一发停在 404 `消息不存在` 上，红话说「没跑成功：404」而真相是没 seed），
    但它多一条要求：**榜必须真有行**。`data` 顶层键集是 `{message_id, request_id, stages}`，
    与「有没有榜」无关，所以空榜也能过字段表；seed 真榜是为了让文档里那两张元素表（档三键、
    entry 三键）不是凭空写的，同一处盲区同上。
    前态走**生产那三枚真写者**（`record_question` + `record_answer` + `record_retrieval_trace`）
    而不是直插 `QaRetrievalTrace(...)`——与 `audit_user_id` 那一段逐字同一条理由：本文件比的是
    「文档写的形状 == 真响应」，而榜的列由写者按 `RetrievalTrace` 展开决定，自搭实体等于拿夹具
    编的前态去对拍生产交出的列。次序也照 `api/chat.py`：两行消息 + 一次榜落库，零新提交点
    （夹具在最后 `session.commit()`，那是夹具的 unit of work 不是生产接线）。
    它**不取 `POST /v1/chat/stream` 的回执**——那枚端点确实会产一行带榜的答案，但那会让 `_CALLS`
    里的一条依赖另一条的执行结果，正是上面 `raw_token` 那段在躲的次序依赖。

    `audit_user_id`（2026-12-20 审计读端起）是**第二枚身份**而不是 `user_id` 的升档。两枚审计端点
    够格的角色是 `auditor` / `super_admin`，而夹具主身份是 `kb_admin` —— 它打这两枚必然 403，
    字段表那条会停在 403 上。为什么不顺手把 `alice` 升成 `super_admin`：那会让**上面**那段
    `roster_user_id` 的取舍当场变假（它整段依赖「`kb_admin` 过得了 `require_roster_admin`
    却过不了只认 `super_admin` 的那枚」），也会把三枚授权端点的角色闸前态换掉。
    **两族放行集不重叠这件事是判定不是漏接**（能改授权的人读不到审计、读得到审计的人改不动授权），
    行为用例在 `tests/test_api_audit.py`；门禁只需要一个够格的人把 200 那一支跑出来。
    前态走**两族真写者**（`record_auth_event` + `record_tool_traces`）而不是直插 `AuditLog(...)`：
    本文件比的是「文档写的形状 == 真响应」，而真响应的十列由写者决定——自己构造实体就等于
    拿夹具编的前态去对拍生产交出的列，那正是本文件一路在挡的「门禁看着在跑、比的是猜出来的形状」。

    `mcp_admin_id`（2026-12-22 格 22 的 D 起）是**第三枚身份**，与 `audit_user_id` 同一条理由而不同
    一档角色：MCP 那两枚端点的放行集**只有 `super_admin`**（`guards._MCP_ADMIN_ROLES`），主身份
    `kb_admin` 打它必然 403，字段表与成功码两条断言都会停在 403 上。同样**不顺手把 `alice` 升档**
    ——那会让上面 `roster_user_id` 那一段（整段依赖「`kb_admin` 过得了 `require_roster_admin`
    却过不了只认 `super_admin` 的那枚」）与三枚授权端点的角色闸前态一起变假。
    也**不顶用 `audit_user_id` 那个人**：`auditor` 过不了 MCP 闸（`_MCP_ADMIN_ROLES` 只放行
    `super_admin`，它是 `_AUDIT_READER_ROLES` 的真子集），拿不够格的人凑数会得到 403 而不是可比对的
    字段表。**只为人 seed，不为行为断言**——403、账没被读、
    子进程没起那三件在 `tests/test_api_mcp.py`，本文件只管「够格的人打出去的形状与文档同源」。

    `raw_token` / `csrf_token`（步 B' 起）是**夹具自己签的一张现役会话票**，不是登录端点的回执。
    为什么不「先打一发 login、拿它的 Set-Cookie 去打 logout」：那会让 `_CALLS` 里的一个条目依赖
    另一个条目的**执行结果**，而这张表的前提是「每发各自独立可打」——两条断言按同一序各跑一遍，
    中间还夹着别的端点，一旦引入顺序依赖，红话就说不清是形状不对还是次序不对。seed 的代价是一行
    `issue_session`，换回来的是 logout 的形状与 login 的形状**互不牵连**。
    库里只存 `sha256(raw)`，所以这里的明文只在测试进程的内存里存在过。
    """

    app: FastAPI
    client: TestClient
    tenant_id: int
    user_id: int
    kb_id: int
    document_id: int
    job_id: int
    victim_document_id: int
    department_id: int
    roster_user_id: int
    qa_session_id: int
    qa_trace_message_id: int
    audit_user_id: int
    mcp_admin_id: int
    raw_token: str
    csrf_token: str


@pytest.fixture
def live(tmp_path: Path, index_probe: Callable[..., str]) -> Iterator[_Live]:
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'apidocs.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as session:
        tenant = f.make_tenant(session, _TENANT_SLUG)
        # `role` 在此之前**全仓零消费者**（`db/models/identity.py` 那一列只有迁移有形），所以
        # 升成 kb_admin 对授权那一族以外的端点一个字节都不变；它只为那三枚的角色闸存在。
        # 不复用同一个夹具跑「非管理员拿 403」那一族——那是 `test_api_acl.py` 的判据，本文件只
        # 关心「文档写的形状与真响应是否同源」，拿 200 那条路径才有字段表可比。
        #
        # `password_hash` 是步 B' 加上的，理由与上面那句同族：`user.password_hash` **可空**
        # （库里已有 user 行而 D' 之前没有建号通路），而不填就是「有账号无凭据」那一支恒 401——
        # 登录那一发的字段表会红在夹具上而不是红在文档上。
        user = f.make_user(
            session,
            tenant,
            _USERNAME,
            role=UserRole.KB_ADMIN,
            password_hash=hash_password(_FIXTURE_PASSWORD),
        )
        kb = f.make_kb(session, tenant, "hr")
        document = f.make_document(session, tenant, kb)
        # 删除那一发的靶子（见 `_Live.victim_document_id`）：必须是**另一篇**，不能拿上面那篇凑数。
        victim = f.make_document(session, tenant, kb)
        # 作业进度读端要的是**库里真有一行**：`enqueue` 只 flush，坐标在同一事务里取得到。
        # kind 取 ACL_RECOMPUTE 而不是 PARSE——PARSE 的键形状要一个真版本行，而本夹具不建版本；
        # 这一格只为字段表供形状，不测排队语义（那是 `test_api_jobs.py` 的活）。
        job = enqueue(
            session,
            tenant_id=int(tenant.id),
            kind=JobKind.ACL_RECOMPUTE,
            dedupe_key="acl_recompute:apidocs",
            document_id=int(document.id),
        )
        # 名册那一族的两个真坐标。部门必须**连闭包自反行一起 seed**：`_live_levels` 把
        # 「部门行不在」翻成 422、把「在但缺 `(d,d,0)`」翻成 409 `closure_self_row_missing`，
        # 只建部门不补闭包，`primary_dept_id` 那一格会稳定撞后者。目标人给 `member` 档——
        # 门禁那发 PUT 回显同一个 `role`，于是走不上只认 `super_admin` 的角色闸。
        dept = f.make_department(session, tenant, "研发")
        f.build_closure(session, dept, [])
        target = f.make_user(session, tenant, "roster-target", role=UserRole.MEMBER)
        # 登出那一发要一张**现役**票才有撤销可言。`issue_session` 只 flush（规矩 5：服务层不提交），
        # 所以坐标在同一事务里取得到，与上面那枚 `job.id` 同一写法。
        issued = issue_session(
            session,
            tenant_id=int(tenant.id),
            user_id=int(user.id),
            ttl_seconds=_SEEDED_TTL_SECONDS,
        )
        # 问答历史两枚读端的靶子：会话必须属于 `user` 本人（`owner_id` 填她的 id），否则
        # `GET /v1/qa-sessions/{session_id}/messages` 停在 404 上。消息那一行是为文档供形状而非
        # 为门禁供形状（字段表只比 `data` 顶层键集，空页也过），理由见 `_Live` 的 docstring。
        qa = f.make_qa_session(session, tenant, int(user.id), title="差旅报销咨询")
        f.make_qa_message(session, tenant, qa, ordinal=0, role=MessageRole.USER.value)
        # 归因读端的靶子：走生产那三枚写者，榜的四档由 `RetrievalTrace.build` 现算（它自带
        # 「比榜宽还长却没标截断」的构造期闸，绕过去等于把那一格留在射程外）。
        trace_board = RetrievalTrace.build(
            {
                TraceStage.DENSE: (_QA_TRACE_DENSE, False),
                TraceStage.SPARSE: (_QA_TRACE_SPARSE, False),
                TraceStage.FUSED: (_QA_TRACE_FUSED, False),
                TraceStage.RERANKED: (_QA_TRACE_RERANKED, False),
            }
        )
        trace_outcome = AnswerOutcome(
            content="国内出差需提前一周申请，并提供发票原件。",
            citations=tuple(
                AnswerCitation(
                    number=number,
                    chunk_id=chunk_id,
                    document_id=int(document.id),
                    version_id=int(document.id),
                    ordinal=number,
                    title="差旅制度",
                    kind="paragraph",
                )
                for number, chunk_id in enumerate(_QA_TRACE_KEPT, start=1)
            ),
            requested_model="qwen-plus",
            model="qwen-plus",
            trace=trace_board,
        )
        record_question(
            session,
            tenant_id=int(tenant.id),
            session_id=int(qa.id),
            ordinal=1,
            content="差旅报销",
            request_id=_QA_TRACE_REQUEST_ID,
        )
        trace_answer_id = record_answer(
            session,
            tenant_id=int(tenant.id),
            session_id=int(qa.id),
            ordinal=2,
            outcome=trace_outcome,
            request_id=_QA_TRACE_REQUEST_ID,
        )
        record_retrieval_trace(
            session,
            tenant_id=int(tenant.id),
            message_id=trace_answer_id,
            outcome=trace_outcome,
        )
        # 审计两枚读端的操作者。**只为人 seed，不为角色升档**（理由见 `_Live.audit_user_id`）。
        auditor = f.make_user(session, tenant, "watcher", role=UserRole.AUDITOR)
        # MCP 两枚端点的操作者，同样是**只为人 seed**（理由见 `_Live.mcp_admin_id`）。它不改任何人
        # 的档位，所以上面那两段依赖「`kb_admin` 过不了只认 `super_admin` 的那枚」的取舍一字未动。
        mcp_admin = f.make_user(session, tenant, "keeper", role=UserRole.SUPER_ADMIN)
        # 两族账共用一枚 `request_id`，于是轨迹那一发的元素里同时出现登录行与工具行——
        # 这正是本格要对外说的那句话（一次请求的两面），也是文档那张十列表最的一份真样本。
        # 坐标是常量而非夹具派生（`_AUDIT_REQUEST_ID`）：与 `_ABSENT_GRANT_ID` 同一先例，
        # 路径里的串不需要从别的端点回执取，取夹具 id 反而会把两枚端点钉进同一枚人的身份。
        record_auth_event(
            session,
            tenant_id=int(tenant.id),
            actor_id=int(auditor.id),
            action=LOGIN_ACTION,
            request_id=_AUDIT_REQUEST_ID,
            ip="203.0.113.9",
            user_agent="pytest",
            detail={"outcome": "ok"},
            target_id="1",
        )
        record_tool_traces(
            ActorContext(
                tenant_id=int(tenant.id),
                actor_user_id=int(auditor.id),
                principal_view=PrincipalView(
                    user_id=int(auditor.id),
                    refs=(f"user:{int(auditor.id)}",),
                    dept_ids=(),
                    label_ids=(),
                ),
                request_id=_AUDIT_REQUEST_ID,
                session=session,
            ),
            [
                ToolTrace(
                    step=1,
                    call_id="call-1",
                    tool="kb_search",
                    ok=True,
                    elapsed_ms=12,
                    arguments=summarize_arguments({"query": "差旅报销标准", "top_k": 3}),
                    codes=(),
                )
            ],
        )
        session.commit()
        # id 在 Session 外还要可读，所以在关闭之前取出来（不是靠 expire_on_commit=False）
        tenant_id = int(tenant.id)
        user_id = int(user.id)
        kb_id = int(kb.id)
        document_id = int(document.id)
        job_id = int(job.id)
        victim_document_id = int(victim.id)
        department_id = int(dept.id)
        roster_user_id = int(target.id)
        qa_session_id = int(qa.id)
        qa_trace_message_id = trace_answer_id
        audit_user_id = int(auditor.id)
        mcp_admin_id = int(mcp_admin.id)

    # 开身份：文档门禁要真跑到 200，`disabled` 下只有 /healthz 与 /readyz 两枚探针可达
    #
    # 那两行 MCP 配置是格 22 的 D 加的：`app.state.mcp_servers` 与 `app.state.mcp_ledger` 恒装配
    # （`main.py` 里两侧读同一份解析结果，所以键集自洽，读端那句「声明表与账不一致」的
    # `RuntimeError` 不会因为这里加声明而被走到）。它只影响两枚 MCP 端点：问答那一发默认走
    # `fixed` 档，`api/chat.py` 只在 `mode=agent` 分支里 `with mcp_turn(...)`，所以给夹具加声明
    # 不会让问答那一枚多起子进程，也不会改它的终帧键集。
    settings = Settings(
        _env_file=None,
        identity_source="trusted_headers",
        agent_mcp_servers=_MCP_SERVERS_JSON,
        agent_mcp_allowed_tools=_MCP_ALLOWED_ROWS,
    )
    # 问答那一发必须真走到终帧：字段表比的是 `done` 帧的键集，而终帧在 `answer()` 返回之后才投。
    # 剧本按**档位模型链**逐名给（不是只给链首）：整链的名字只有 `model_chain(profile)` 知道，
    # 只写链首的话，一旦降级分支被走到就是 `ChatStub.stream` 里的 KeyError——红话指向夹具而不是文档。
    # 这里的档位与实际请求同源：夹具建的库不绑 `profile_id`，`resolve_profile` 因此回落到
    # `default_profile_from_settings`（同一份 settings）。给库绑上档位时这一行要跟着改。
    chat_script = {
        name: [[ChatChunk("国内出差需提前一周申请。")]]
        for name in model_chain(default_profile_from_settings(settings))
    }
    app = create_app(
        settings,
        session_factory=factory,
        index_probe=index_probe,
        # 对象存储必须注入替身：真客户端在 `Settings(_env_file=None)` 下会在构造期就抛
        # `ValueError`（凭据为空），文档门禁就成了「先配好 RustFS 才能跑」的用例
        object_storage=_StubStorage(),
        # 检索一跳的三个上游同一条理由。`SearchStub` 默认两路都空 → 零命中 → 200 且
        # `chunks: []`，而字段表比的是键集不是条数。embedder 的 spec **必须从同一份 Settings
        # 造**：`retrieve_by_text` 第一步就对账「声明维度 == 实际向量长度」，随手写一个 DIM=8
        # 的替身规格会让这一发停在 500 上，红话指向夹具而不是文档。
        index_client=SearchStub(),
        embedder=StubEmbedder(spec=embedding_spec_from_settings(settings), log=[]),
        reranker=identity_reranker(),
        # 这一格不是为了「让模型说话」——检索替身零命中，这一发走的是 `no_relevant_sources`
        # 拒答，一次生成都不烧。它存在是因为**不注入就必须在装配生成客户端时拿到凭据**
        # （`make_chat` → `require_dashscope_key()` 裸 `RuntimeError` → 500），
        # 文档门禁于是变成「先配好百炼才能跑」，与上面那三格是同一条理由。
        chat=ChatStub(chat_script),
    )
    try:
        yield _Live(
            app=app,
            client=TestClient(app),
            tenant_id=tenant_id,
            user_id=user_id,
            kb_id=kb_id,
            document_id=document_id,
            job_id=job_id,
            victim_document_id=victim_document_id,
            department_id=department_id,
            roster_user_id=roster_user_id,
            qa_session_id=qa_session_id,
            qa_trace_message_id=qa_trace_message_id,
            audit_user_id=audit_user_id,
            mcp_admin_id=mcp_admin_id,
            raw_token=issued.raw_token,
            csrf_token=issued.csrf_token,
        )
    finally:
        engine.dispose()


def _leaf_api_routes(app: FastAPI) -> list[APIRoute]:
    """递归收全部 `APIRoute`。

    本版 FastAPI（0.165）的 `include_router` **不扁平化**：`app.routes` 末尾是一个
    `_IncludedRouter`，真路由挂在它的 `original_router.routes` 里（可能再嵌套一层）。
    只扫顶层会一个业务端点都收不到，端点侧那几条断言就全变成「文档与空集合比对」的假绿。
    """

    def walk(routes: Iterable[object]) -> list[APIRoute]:
        found: list[APIRoute] = []
        for route in routes:
            inner = getattr(getattr(route, "original_router", None), "routes", None)
            if isinstance(route, APIRoute):
                found.append(route)
            if inner:
                found.extend(walk(inner))
        return found

    return walk(app.routes)


def _route_key(route: APIRoute) -> str:
    """`方法 路径`——文档小节的键。

    先挡 `methods` 可能为 None（starlette 的类型如此），再断**恰好一个**：一个 `APIRoute`
    挂多个方法时这里红，而不是 `sorted()[0]` 静默取到字母序第一个、文档只写了其中一个。
    """
    methods = sorted(route.methods or ())
    assert len(methods) == 1, f"{route.path} 的方法集不是恰好一个：{methods}"
    return f"{methods[0]} {route.path}"


def _needs_identity(route: APIRoute) -> bool:
    """依赖树里有没有 `kb.api.identity.get_actor`。**按函数对象判，不按名字判**：
    接缝的唯一入口就是那个 callable，日后改名或包一层都会让这里红（而不是悄悄把
    一个要身份的端点标成公开）。
    """

    def walk(dependant: object) -> bool:
        # 不写 `# type: ignore`：`getattr` 回来的是 `Any`，加了反而是冗余告警
        for sub in getattr(dependant, "dependencies", ()):
            if sub.call is get_actor or walk(sub):
                return True
        return False

    return walk(route.dependant)


def _documented_endpoints(text: str) -> dict[str, str]:
    return _split_sections(text)


def _documented_identity(section: str) -> bool:
    lines = [line for line in section.splitlines() if line.startswith("- 身份：")]
    assert len(lines) == 1, f"该节要恰好一行 `- 身份：需要/不需要`，实得 {lines}"
    if lines[0].startswith("- 身份：需要"):
        return True
    assert lines[0].startswith("- 身份：不需要"), f"身份标注写成了别的：{lines[0]!r}"
    return False


def _documented_success(section: str) -> int:
    """取 `- 成功状态码：`200`` 里那个数。锚点与 `- 身份：` 同一族，缺行就红。

    后缀允许带解释（`/readyz` 那节写的是「`200`（全部关键依赖可用）」），所以行尾用 `.*`；
    但**必须**以反引号包住的三位数字开头——「`200` 或 `201`」这种含糊写法会红在这里，
    而它正是一份契约文档里最不该出现的形式（调用方无法据此分支）。
    """
    lines = [line for line in section.splitlines() if line.startswith("- 成功状态码：")]
    assert len(lines) == 1, f"该节要恰好一行 `- 成功状态码：`NNN``，实得 {lines}"
    match = re.fullmatch(r"- 成功状态码：`(\d{3})`.*", lines[0])
    assert match, f"成功状态码不合门禁格式：{lines[0]!r}"
    return int(match.group(1))


def _documented_table_keys(section: str, anchor: str, header: str) -> set[str]:
    """取「<anchor>」之后紧挨着的那张表的第一列（去掉反引号）。

    只认锚点，所以同一节里的其它表（`checks` 取值表、「可能的失败」状态码表）不会被混进来。
    认不出的形状一律红：锚点不见了、表是空的、第一列没包反引号——三种都是「门禁看着在、
    实际比的是空集合」的入口。
    """
    lines = section.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == anchor)
    except StopIteration:
        pytest.fail(f"该节没有 {anchor} 清单，门禁无法核对响应形状")

    fields: set[str] = set()
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if not stripped:
            # 锚点与表格之间允许一个空行（Markdown 表格前留白是本文的既有排版）
            continue
        if not stripped.startswith("|"):
            break
        first = stripped.strip("|").split("|")[0].strip()
        if first == header or set(first) <= {"-", ":"}:
            continue
        assert first.startswith("`") and first.endswith("`"), (
            f"字段名没有按门禁用反引号包起来：{first!r}"
        )
        fields.add(first.strip("`"))
    assert fields, f"该节 {anchor} 之后的表是空的（或锚点后没有紧跟一张表）"
    return fields


def _documented_data_fields(section: str, anchor: str = "`data` 字段：") -> set[str]:
    """取锚点行之后紧挨着的那张表的第一列。

    锚点默认是普通响应的 `` `data` 字段：``；流式那一发传 `` `done` 帧字段：``。
    **默认值不是省事，是让「新增一个普通端点」不必重复写锚点**——写锚点这件事只属于
    形状不按信封走的那一个端点。
    """
    return _documented_table_keys(section, anchor, "字段")


# ------------------------------------------------------------- 路由集与文档集


def test_every_registered_endpoint_is_documented_and_no_doc_is_orphaned(live: _Live) -> None:
    """双向对拍：漏写与多余都红。

    只查「每个端点都有文档」会留下更坏的一侧——删掉端点而小节还在，调用方照着打然后拿到
    404，而文档看起来是完整的。
    """
    actual = {_route_key(route) for route in _leaf_api_routes(live.app)}
    assert actual, "一个端点都没收到，门禁在跟空集合比"

    documented = set(_documented_endpoints(_doc()))

    assert documented == actual, (
        f"文档多出（已不存在的端点）：{sorted(documented - actual)}；"
        f"文档缺少（新登记的端点）：{sorted(actual - documented)}"
    )


def test_the_documented_endpoints_are_ordered_by_path(live: _Live) -> None:
    """小节顺序 = 路径字典序。纯排版约束，但它让「漏写」在 diff 里只出现一处。"""
    documented = list(_documented_endpoints(_doc()))

    assert documented == sorted(documented, key=lambda entry: entry.split(" ", 1)[1])


def test_fastapi_own_doc_routes_are_still_the_autogenerated_ones(live: _Live) -> None:
    """顶层非 `APIRoute` 的路由必须逐字等于 FastAPI 自带那四条。

    上一条按类型过滤，因此「用一个裸 starlette `Route` 登记业务端点」会**逃出**文档门禁。
    这里按 `(路径, endpoint 限定名, 方法集)` 与一个裸 `FastAPI()` 对拍：多一条即红，
    把 `/docs` 换成自己的处理函数也红（限定名不同）。「本轮不做 OpenAPI 收敛」这句话
    因此是核对过的事实，不是假设。
    """

    def signature(app: FastAPI) -> set[tuple[str, str, tuple[str, ...]]]:
        return {
            (route.path, route.endpoint.__qualname__, tuple(sorted(route.methods or ())))
            for route in app.routes
            if isinstance(route, Route) and not isinstance(route, APIRoute)
        }

    assert signature(live.app) == signature(FastAPI())


# ------------------------------------------------- 身份标注 vs 真依赖图


def test_the_identity_marking_matches_the_real_dependency_graph(live: _Live) -> None:
    """`- 身份：需要/不需要` 必须与端点是否依赖 `get_actor` 一致。

    这是本文最要紧的一栏：标错等于把一个默认 401 的端点说成公开接口。判据取依赖树而不是
    「文档里提到 x-user-id」——后者对新增端点永远是盲的。
    """
    sections = _documented_endpoints(_doc())

    seen: dict[str, bool] = {}
    for route in _leaf_api_routes(live.app):
        key = _route_key(route)
        seen[key] = _documented_identity(sections[key]) == _needs_identity(route)

    wrong = sorted(key for key, ok in seen.items() if not ok)
    assert seen and not wrong, f"身份标注与实际依赖不符的端点：{wrong}"


def test_the_documented_failure_shapes_are_what_the_app_actually_does(live: _Live) -> None:
    """文档给 `/v1/whoami` 记的三种失败，逐条真打一遍，且 403 的说法不可枚举。

    为什么这条住在文档门禁而不是 `test_api_identity.py`：那边钉的是「接缝的行为」，
    这里钉的是「文档的行为描述」——包括那句最容易被改错的「403 的四种下场逐字相同」。
    有人给「跨租户」补一句更具体的提示，接缝的行为用例可能照旧绿（它断的是状态码分布），
    而 `user_id` 的可枚举性已经被拆掉了，本文也还在撒谎。
    """
    headers = {"x-tenant-id": str(live.tenant_id)}

    # 缺 `x-user-id` → 401，且信封里 `data` 是 null
    missing = live.client.get("/v1/whoami", headers=headers)
    assert (missing.status_code, missing.json()["error"]["code"]) == (401, "unauthorized")
    assert missing.json()["data"] is None

    # 形状错 → 422，且**不回显提交值**（文档承诺「不回显」）
    shaped = live.client.get("/v1/whoami", headers={**headers, "x-user-id": "alice123"})
    assert (shaped.status_code, shaped.json()["error"]["code"]) == (422, "validation_failed")
    assert "alice123" not in shaped.text

    # 「此人不存在」与「此人属于另一租户」必须**逐字同句**
    absent = live.client.get("/v1/whoami", headers={**headers, "x-user-id": "999999"})
    cross = live.client.get("/v1/whoami", headers={"x-tenant-id": "999999", "x-user-id": "1"})
    assert (absent.status_code, cross.status_code) == (403, 403)
    assert absent.json()["error"] == cross.json()["error"], "403 的说法分叉了，user id 变成可枚举"


# ------------------------------------------------------- 错误码表覆盖全部类


@dataclass(frozen=True, slots=True)
class _DeclaredError:
    """一个 `code` 字面量的出处：类名、生效的 HTTP 状态、所在模块。"""

    cls: str
    status: int
    module: str


def _declared_errors() -> dict[str, _DeclaredError]:
    """AST 扫 `src/kb`，收每个类体里字面声明的 `code`，并沿基类链补齐 `http_status`。

    **为什么不用 `AppError.__subclasses__()`**（这是本轮炸出来的结论，不是风格偏好）：
    按类对象枚举只对已 import 的类可见，而**盲区大小随测试选择变化**——2026-12-13 在同一份文件上
    量到两个答案：AST 侧 37 个码，只跑本文件时可见 29 个（盲区 8 个：`chunk_*` 四条、`tool_*` 两条、
    `vector_write_state`、`generation_unavailable`），带上 `test_core_error_permanence.py`
    （它按 `pkgutil.walk_packages` 全量导入）后可见 37 个、盲区 0。该被抓住的那类正好在盲区侧——
    步 H 的 `chunk_nothing_to_index` 在本文件的 import 图里根本不存在，连「跑出来几个」都不稳定。
    与 `test_app.py` 数 `JSONResponse(...)` 同一口径：按 AST 数，不按 import 图数。

    状态沿链补齐是因为半数子类不写 `http_status`（`ModelCallError` 继承 `UpstreamError`
    的 502、`LeaseLostError` 继承 `JobStateError` 的 409）——响应里的数是生效值，
    文档抄的也必须是生效值，否则表里的 409 与真下发的 502 分叉而没人会去数继承。
    """
    # 键是 (模块, 类名)——仓内有重名的非错误类（`Verdict` / `_State` / `Outcome`），
    # 只按类名解析基类会把继承链接到别人的类上
    declared: dict[tuple[str, str], tuple[int | None, str]] = {}
    bases: dict[tuple[str, str], str] = {}
    rows: dict[str, tuple[str, int | None, str]] = {}

    for path in sorted(_SRC_ROOT.rglob("*.py")):
        module = ".".join(path.relative_to(_SRC_ROOT.parent).with_suffix("").parts)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ClassDef):
                continue
            status: int | None = None
            code: object = None
            for stmt in node.body:
                # `http_status: int = 400` 这种带注解的写法在 `AppError` 上是**唯一**形状，
                # 只认 ast.Assign 会漏掉基类自己，于是继承链到头仍判不出默认状态
                name: str | None = None
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    name, value = stmt.target.id, stmt.value
                elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                    target = stmt.targets[0]
                    name = target.id if isinstance(target, ast.Name) else None
                    value = stmt.value
                else:
                    continue
                if name not in {"http_status", "code"} or not isinstance(value, ast.Constant):
                    continue
                if name == "http_status" and isinstance(value.value, int):
                    status = value.value
                elif name == "code":
                    code = value.value
            key = (module, node.name)
            declared[key] = (status if isinstance(status, int) else None, module)
            if node.bases:
                bases[key] = ast.unparse(node.bases[0])
            if isinstance(code, str):
                rows[code] = (node.name, status if isinstance(status, int) else None, module)

    def resolve_base(name: str, here: str) -> tuple[str, str] | None:
        same_module = (here, name)
        if same_module in declared:
            return same_module
        candidates = [key for key in declared if key[1] == name]
        assert len(candidates) <= 1, f"基类名 {name!r} 在多个模块重名，无法判定继承哪个"
        return candidates[0] if candidates else None

    def effective_status(key: tuple[str, str], chain: tuple[str, ...] = ()) -> int:
        own = declared[key][0]
        if own is not None:
            return own
        base = bases.get(key)
        assert base is not None, f"继承链 {chain} 到头仍没有 http_status"
        nxt = resolve_base(base, key[0])
        assert nxt is not None, f"基类 {base} 不在 src/kb 内，生效状态无法判定（链 {chain}）"
        return effective_status(nxt, (*chain, base))

    return {
        code: _DeclaredError(cls=name, module=module, status=effective_status((module, name)))
        for code, (name, _own, module) in rows.items()
    }


#: 两张错误码表的章节标题。分开列在这里，是因为「拼起来查覆盖」与「分开查重复」是两件事。
_REACHABLE_HEADING = "## 错误码"
_PENDING_HEADING = "## 已定义但尚未对外的错误码"


def _table_codes(heading: str) -> set[str]:
    return set(re.findall(r"^\| `([a-z_]+)` \|", _prose(_doc(), heading), flags=re.MULTILINE))


def _error_tables() -> str:
    """两张码表拼在一起核对：本文把「今天可达」与「已定义但尚未对外」分节写。"""
    return _prose(_doc(), _REACHABLE_HEADING) + "\n" + _prose(_doc(), _PENDING_HEADING)


def test_the_error_tables_covers_every_declared_code() -> None:
    """每个声明出来的 `code` 都要在两张表之一里有一行，且表里不得列代码产不出的码。

    新增一个错误类而表里没它，调用方拿到一个文档里没有的码，只能按「未知错误」处理——
    与压根没有这个码时的行为逐字相同，所以漏写永远不会被投诉发现。
    """
    tables = _error_tables()
    reachable = set(_declared_errors()) | _HANDLER_ONLY_CODES

    missing = sorted(code for code in reachable if f"`{code}`" not in tables)
    assert not missing, f"错误码表缺少：{missing}"

    listed = set(re.findall(r"^\| `([a-z_]+)` \|", tables, flags=re.MULTILINE))
    assert listed <= reachable, f"表里列了代码产不出的码：{sorted(listed - reachable)}"


def test_the_two_error_tables_do_not_share_a_code() -> None:
    """同一个 `code` 不得在两张表里各留一行。

    「可达 / 今天不可达」是第二张表存在的唯一理由。把码搬上第一张表时最省事的错法是
    **加一行、忘了删另一行**——而上面那条按拼接后的全文查覆盖，看不见重复，于是第二张表开头
    那句「它们今天没有可达路径」当场变成假话，且假得方向有害：有人据此认为客户端不必处理它。
    """
    shared = _table_codes(_REACHABLE_HEADING) & _table_codes(_PENDING_HEADING)
    assert not shared, f"这些码同时出现在两张错误码表里：{sorted(shared)}"


def test_the_documented_status_and_class_match_the_declaration() -> None:
    """表里的 HTTP 数与类名必须与代码声明一致。

    只核对「码在不在表里」会留下一个更容易犯的错：抄一行现成的改改名字，HTTP 列留着上一行的数。
    `413` 写成 `422` 在调用方那边是「按 4xx 通用分支处理」，看不出文档说过别的。
    """
    declared = _declared_errors()
    rows = re.findall(
        r"^\| `([a-z_]+)` \| (\d{3}) \| `([A-Za-z]+(?:Error|Exception)?)` \|",
        _error_tables(),
        flags=re.MULTILINE,
    )
    checked = {code for code, _, _ in rows}

    for code, status, cls in rows:
        if code in _HANDLER_ONLY_CODES:
            continue
        assert code in declared, f"表里的 {code} 在代码里没有声明"
        spec = declared[code]
        assert int(status) == spec.status, f"{code} 文档写 {status}，代码生效的是 {spec.status}"
        assert cls == spec.cls, f"{code} 文档写 {cls}，声明它的是 {spec.cls}"

    unverified = sorted(set(declared) - checked)
    assert not unverified, f"这些码在表里但没有可核对的 HTTP/类名列：{unverified}"


# --------------------------------------------- 响应字段 vs 端点真返回的键集


#: 一发成功请求的文件部件。字节内容只要能被探测成一种格式即可（这里是 markdown），
#: 真正的格式判据住在 `test_api_documents.py`，本文件只关心「形状对不对得上文档」。
_DOC_NAME = "差旅制度.md"
_DOC_BODY = "# 差旅制度\n\n国内出差需提前一周申请。\n".encode()

#: `DELETE …/acl/{grant_id}` 那一发的坐标：一个**注定不存在**的 grant id。
#:
#: 不是偷懒。撤不存在的行回的是 200 + `result="absent"`，而它的键集与「真撤掉了一条」
#: **逐字相同**（`result` / `grant_id` / `job_id`，见 `api/acl.py:_change_reads`），所以字段表与
#: 成功码两条断言在两种结果下拍的是同一份契约——没必要为此先 POST 一发再 DELETE。反过来，
#: 用这个 id 也**证不到**「撤销真删了行」，那条判据在 `tests/test_api_acl.py`。
_ABSENT_GRANT_ID = 4_000_000_001

#: `POST /v1/users` 那一发的用户名与口令。**它们不是凭据，是请求形状的两个入参**：
#: 库里落的是 scrypt 散列（`core/credentials.py`），而本文件的断言只读回执的键集与状态码。
#: 长度要过 `password_length_issue`（下界 12 是服务层判据，不是 pydantic 的），过短会停在
#: 422 而字段表那条就红在夹具上。名字避开夹具 seed 的 `alice` 与 `roster-target`。
_ROSTER_NEW_USERNAME = "roster-newcomer"
_ROSTER_PASSWORD = "kb-apidocs-roster-pw"

#: 审计两枚读端共用的一枚关联 id 常量。**它不是夹具派生值**：两族写者都收它作入参，
#: 所以「轨迹那一发的路径」与「库里那两行的 `request_id`」同源于一处声明（与 `_ABSENT_GRANT_ID`
#: 同一先例）。长度在 `REQUEST_ID_MAX_CHARS` 内，越界会停在 422 而字段表那条会红在夹具上。
_AUDIT_REQUEST_ID = "req-apidocs-audit"

#: 夹具声明的那一台 MCP 服务名。**它同时是 `agent_mcp_servers` 里的名字与探针那一发的路径参数**，
#: 所以从一处声明而不是写两遍（`_AUDIT_REQUEST_ID` / `_ABSENT_GRANT_ID` 同一先例）：写两遍的那一份
#: 会在改声明时悄悄落后，而落后的一侧表现为「404 而不是 200」——红话指向夹具，指向不了文档。
#: 形状过 `services/agent/gate.py:check_identifier`（小写字母开头，只含小写字母、数字与下划线）。
_MCP_SERVER = "apidocs"
#: 探针那一枚**真的会起一条子进程**（`docs/api.md` 那条口径一说的就是这件事），所以这一格必须是
#: 一个**找不到的可执行文件**：`_hop` 把它折成 `unreachable` + `stage="initialize"`，端点仍回 200
#: （口径二：连不上不是 502）。换成真靶子（`tests/mcp_demo_child.py`）换不到任何闸的牙齿——字段表
#: 比的是 `data` 顶层键集，而 `connected` 与 `unreachable` 的顶层键集逐字相同；代价倒是多两笔：
#: 门禁会依赖适配包与一次真握手（那一族属 `test_mcp_stdio.py`，2026-12-20 现量它已让 `make test`
#: 多约 22s），且这两发各跑两遍（字段表 + 成功码）。
_MCP_COMMAND = "kb-apidocs-no-such-binary"
_MCP_SERVERS_JSON = json.dumps(
    [{"server": _MCP_SERVER, "command": _MCP_COMMAND, "args": ["--gate"]}]
)
#: allowlist 那两行是**有意一分为二**的：一行归属上面那台（`allowed_rows` 因此非空），一行不属于
#: 任何一台（`unassigned_rows` 因此非空）。两格都空会让「文档那两列从来没被真响应喂过」藏在绿里。
_MCP_ALLOWED_ROWS = f"{_MCP_SERVER}_ping,crm_lookup"

#: 归因读端那一发的关联 id，与 `_AUDIT_REQUEST_ID` 同一先例：**声明在一处、两个写者都收它**
#: （`record_question` 与 `record_answer`），于是「路径里那条消息的 `request_id`」与
#: 「文档承诺回显的那一格」同源。它不必过 `ActorContext` 的宽度闸（本夹具不经装配点落库），
#: 但仍按那个形状写：写一枚超界的串，0009 那一列在真库上是 1406 而不是 422。
_QA_TRACE_REQUEST_ID = "req-apidocs-trace"

#: 榜上四档的名次成员。**档间要有交集也要有只属于一档的东西**：`7102` 只在 dense 出场（那正是
#: 「召回了但没进融合」这一格，文档里 `kept=false` 的真样本），`7101` 在 dense/fused/reranked
#: 都在而不在 sparse。数值本身无意义，避开 `test_qa_trace_persistence.py` 那三个常量是为了
#: 让两份读数各自可独立改（那是行为用例，这里是形状靶子）。
_QA_TRACE_DENSE = (7101, 7102, 7103)
_QA_TRACE_SPARSE = (7103, 7104)
_QA_TRACE_FUSED = (7104, 7103, 7101)
_QA_TRACE_RERANKED = (7103, 7101)
#: 答案真引用的两枚（= 榜上 `kept=true` 的那两枚）。必须是 reranked 的子集——结构闸
#: 「`kept=True` 必属 reranked 前 `TRACE_WIDTH`」在这里第一次被文档夹具走到。
_QA_TRACE_KEPT = (7103, 7101)


@dataclass(frozen=True, slots=True)
class _Call:
    """一个端点「怎么打才成功一发」。

    `files` / `data` / `body` 是**接 `_Live` 的函数**而不是字面值：`kb_id` 得从夹具拿，而夹具的 id
    每个用例都不同（新建库、新建租户）。写成字面量就会钉死成 `1`，某天夹具的自增起点变了，
    请求会停在 404 上，而 404 在字段表那条断言里表现为「拿不到 data 键集」——一条夹具问题
    伪装成文档问题。

    `data` 的入参叫 `live`（它真读 `kb_id`），`files` 的叫 `_live`（文件名与字节都是常量，
    读不到夹具）。下划线只说「这一个没用」，不说「这个参数可以删」——签名是统一的，删掉那个
    形参会把 `files` 从 `Callable[[_Live], ...]` 变成 `dict`，而 `_send` 对两侧走同一行代码。
    """

    method: str
    path: str
    identity: bool = False
    files: Callable[[_Live], Mapping[str, tuple[str, bytes, str]]] | None = None
    data: Callable[[_Live], Mapping[str, str]] | None = None
    #: JSON 请求体。与 `data`（表单）分开而不是合成一个「体」字段：`httpx` 对两者走不同的
    #: 编码与 `Content-Type`，混用会让「这个端点收的是 multipart 还是 JSON」在门禁里看不出。
    #: 不叫 `json` 是为了不与文件顶部那个 `import json` 争读者。
    #:
    #: 返回值允许是**裸数组**（2026-12-16 步 C' 起）：`PUT /v1/users/{user_id}/departments`
    #: 的契约就是「整批替换」，请求体是一个部门 id 的数组而不是一个对象，包一层
    #: `{"department_ids": [...]}` 会把门禁打成 422 而文档写的是 200——那正是第 5 条断言
    #: 存在的形状。类型写成联合而不是 `object`：读者要能看出「只有两种体」，
    #: 第三种（标量）在本仓不存在，出现就该由 pydantic 拒。
    body: Callable[[_Live], Mapping[str, object] | list[object]] | None = None
    #: 流式端点：这一发的契约字段住在帧里，不能按「响应体顶层 `data` 的键」取。
    #:
    #: 它存在的理由不是「SSE 很特别」，而是**键集的来源不同**——普通端点的键集是响应体顶层
    #: `data` 那一个对象的键，流式端点的键集是若干帧里 `event: done` 那一帧的 `data` 键。
    #: 不分开就得在 `_live_data_fields` 里猜「这发是不是流」，而猜错的表现是把 `event: meta`
    #: 的键当成契约字段表——文档立刻红，且红话看着像「文档写错了」。
    #:
    #: **反过来说就是一笔射程缺口，2026-12-21 现量**：本文件从不比对 `meta` 帧的键集，所以首帧
    #: 加一枚键（当天加的 `chain`）在文档与代码**两侧都不红**，只能靠人同步。别把「本文件全绿」
    #: 读成「SSE 帧契约都对得上」——它只对得上 `done` 那一帧。
    #:
    #: **它不改变传输方式**：请求仍走缓冲读（`response.text` 一次拿全）。两个理由。一是
    #: 缓冲读不影响被测对象——`StreamingResponse` 的生成器照样逐帧产出，只是没人边到边处理。
    #: 二是本机实测（2026-12-13, starlette TestClient）**`request()` 没有 `stream` 关键字**：
    #: 传了直接 `TypeError`，要流式只能换 `client.stream(...)` 上下文管理器。为了门禁多引一套
    #: 取响应的通路不值当——真流式的形状归 `test_api_chat.py` 与 `test_api_chat_server.py`。
    stream: bool = False
    #: 该端点「字段表」在文档里的锚点行。默认是普通响应的 `` `data` 字段：``；
    #: 问答那一发指向 `` `done` 帧字段：``。判据仍是「锚点之后紧挨着的那张表的第一列」，
    #: 不新增第二种解析——一个端点一份清单这件事对两种响应形状都成立。
    anchor: str = "`data` 字段："
    #: 路径参数（2026-12-13 步 Q 起）。`path` 里的 `{name}` 段按这份映射 `str.format` 替换。
    #:
    #: **刻意只做替换，不解析路由**：门禁已经握着运行时路由树（`_leaf_api_routes`），
    #: 另一条「从 `route.path_format` 反推要填哪几格」的通路会让本文件出现第二套路由语义，
    #: 而它的漂移形状是「键名对上但值类型不对」——那种错该由端点的形状闸报，不该由夹具代答。
    #: 键名与 FastAPI 的占位符逐字相等已由前提核实（同一份 `path` 字符串既是文档标题又是模板），
    #: 拼错键名会在 `KeyError` 上红，不会退化成「带着 `{document_id}` 字面量去打然后 404」。
    path_args: Callable[[_Live], Mapping[str, object]] | None = None
    #: 随请求发出的 cookie（2026-12-16 步 B' 起）。与 `body` / `path_args` 同一取向：
    #: **接 `_Live` 的函数而不是字面值**——raw token 是夹具现签的随机串，
    #: 写死等于把一次运行钉进门禁表。
    #:
    #: 与 `extra_headers` 分成两格是因为 `_send` 里它们是两个不同的关键字
    #: （`cookies=` / `headers=`）：
    #: 合成一格就得在 `_send` 里判「这一格算哪族」，那是把请求形状塞进解析器，也正是本文件一路在
    #: 躲的那种「门禁看着在跑、实际比的是猜出来的形状」。
    cookies: Callable[[_Live], Mapping[str, str]] | None = None
    #: 身份头**之外**的附加头。现在只有一个使用者：登出那一发的 `x-csrf-token`。
    #: 不复用 `identity` 那两格是有名字的——`identity=True` 会把 `x-tenant-id` / `x-user-id` 塞进去，
    #: 而两枚 auth 端点恰恰是「不挂 `ActorDep`」的读数（`_needs_identity` 按函数对象对拍），
    #: 借道那里会让身份标注与实际依赖树分叉。
    extra_headers: Callable[[_Live], Mapping[str, str]] | None = None


#: 每个端点一发真请求的形状。**两条**断言共用这张表（响应字段表、成功状态码），所以它是一处
#: 声明而不是两处各写一遍——写两遍的那一份会在某一次改端点后悄悄落后，而「文档与代码分叉」
#: 正是本文件唯一存在的理由。键集与运行时路由树对拍（见字段表那条），所以
#: **新增端点而不在这里补一发会当场红**，不会退化成「跳过这一个端点继续全绿」。
_CALLS: dict[str, _Call] = {
    "GET /healthz": _Call(method="GET", path="/healthz"),
    "GET /readyz": _Call(method="GET", path="/readyz"),
    "GET /v1/whoami": _Call(method="GET", path="/v1/whoami", identity=True),
    # 列表端点没有路径参数，也没有 body——它的三个查询参数全带默认值，缺一发不带参数的请求
    # 恰好是字段表要拍的那个形状（空页与满页的顶层键集相同）。夹具租户下有 seed 的那篇文档，
    # 所以这一发走的是非空页；游标推进的语义不在门禁射程内（test_api_documents_list.py 钉）。
    "GET /v1/documents": _Call(method="GET", path="/v1/documents", identity=True),
    "POST /v1/documents": _Call(
        method="POST",
        path="/v1/documents",
        identity=True,
        files=lambda _live: {
            "file": (_DOC_NAME, _DOC_BODY, "text/markdown"),
        },
        data=lambda live: {"kb_id": str(live.kb_id)},
    ),
    "POST /v1/search": _Call(
        method="POST",
        path="/v1/search",
        identity=True,
        body=lambda live: {"query": "差旅报销", "kb_ids": [live.kb_id], "top_k": 3},
    ),
    "POST /v1/chat/stream": _Call(
        method="POST",
        path="/v1/chat/stream",
        identity=True,
        body=lambda live: {"question": "差旅报销", "kb_ids": [live.kb_id]},
        stream=True,
        anchor="`done` 帧字段：",
    ),
    "GET /v1/documents/{document_id}": _Call(
        method="GET",
        path="/v1/documents/{document_id}",
        identity=True,
        # 与作业那一发同理：坐标必须真存在，404 时字段表会红在夹具上而不是红在文档上。
        # 这发用的是 seed 的那篇（无版本行、指针 NULL），所以 `status` / `version_no` /
        # `current_version_id` 三列取回 null——字段表比的是**键集**，null 值不减键。
        path_args=lambda live: {"document_id": live.document_id},
    ),
    "GET /v1/documents/{document_id}/acl": _Call(
        method="GET",
        path="/v1/documents/{document_id}/acl",
        identity=True,
        path_args=lambda live: {"document_id": live.document_id},
    ),
    "POST /v1/documents/{document_id}/acl": _Call(
        method="POST",
        path="/v1/documents/{document_id}/acl",
        identity=True,
        path_args=lambda live: {"document_id": live.document_id},
        # 主体用夹具里那个真存在的用户：`_writable_subject` 会查主体行，缺行是 422 而不是 200，
        # 字段表那条就会红在夹具上而不是红在文档上。
        body=lambda live: {
            "principal_type": "user",
            "principal_id": live.user_id,
            "reason": "文档门禁的一发真请求",
        },
    ),
    "DELETE /v1/documents/{document_id}/acl/{grant_id}": _Call(
        method="DELETE",
        path="/v1/documents/{document_id}/acl/{grant_id}",
        identity=True,
        path_args=lambda live: {
            "document_id": live.document_id,
            "grant_id": _ABSENT_GRANT_ID,
        },
    ),
    "GET /v1/jobs/{job_id}": _Call(
        method="GET",
        path="/v1/jobs/{job_id}",
        identity=True,
        # 与上面那枚 `grant_id` 相反，这一格用的是**真存在**的 id：读端点没有「幂等缺席」那一档，
        # 编一个不存在的坐标只会拿到 404，字段表那条就红在夹具上而不是红在文档上。
        path_args=lambda live: {"job_id": live.job_id},
    ),
    # 名册那七发放在这里（不在表末）是为了让下面那条「DELETE 排最后」的判据继续成立：
    # 它们全是新增或改一行名册档位，不 destroy 任何已有坐标的可见性。`PUT` 那两发改的是
    # `roster_user_id` 那一行，与操作者 `user_id` 无关，所以不会把排在后面的三枚授权端点
    # 的角色前态换掉（夹具注释里那条同族理由）。
    "GET /v1/departments": _Call(method="GET", path="/v1/departments", identity=True),
    "POST /v1/departments": _Call(
        method="POST",
        path="/v1/departments",
        identity=True,
        # 不传 `parent_id` = 建顶级部门（那一格的缺省**有语义**，见端点小节），于是这一发
        # 不需要第二个真坐标，也不会因上面 seed 的部门被并发改名而抖。
        body=lambda _live: {"name": "门禁建的部门"},
    ),
    "GET /v1/users": _Call(method="GET", path="/v1/users", identity=True),
    "POST /v1/users": _Call(
        method="POST",
        path="/v1/users",
        identity=True,
        # 不填 `role`：默认值是 `member`，而**填了不等于默认值**就会走 `require_role_admin`
        # （只认 super_admin）⇒ 403，字段表又会红在夹具上。`primary_dept_id` 同理留空。
        body=lambda _live: {
            "username": _ROSTER_NEW_USERNAME,
            "password": _ROSTER_PASSWORD,
            "display_name": "门禁建的人",
        },
    ),
    "PUT /v1/users/{user_id}": _Call(
        method="PUT",
        path="/v1/users/{user_id}",
        identity=True,
        path_args=lambda live: {"user_id": live.roster_user_id},
        # 四格全必填（PUT 不是 PATCH，省略即 422）。`role` 回显目标当前角色 ⇒ 不算改角色；
        # `status` 给 `active` ⇒ 走不上停权撤销那一支，`sessions_still_active` 因此是 null，
        # 而字段表比的是**键集**、null 不减键。
        body=lambda live: {
            "display_name": "门禁改过的人",
            "role": "member",
            "status": "active",
            "primary_dept_id": live.department_id,
        },
    ),
    "GET /v1/users/{user_id}/departments": _Call(
        method="GET",
        path="/v1/users/{user_id}/departments",
        identity=True,
        path_args=lambda live: {"user_id": live.roster_user_id},
    ),
    "PUT /v1/users/{user_id}/departments": _Call(
        method="PUT",
        path="/v1/users/{user_id}/departments",
        identity=True,
        path_args=lambda live: {"user_id": live.roster_user_id},
        # 请求体是**裸数组**（整批替换没有别的形状可表达，见端点小节的入参段）。
        # 元素必须是 JSON 整数：`RequestId` 带 `strict=True`，`"3"` 与 `true` 都在 pydantic
        # 期就 422（那正是它存在的理由，见 `api/fields.py` 末段）。写成
        # `{"department_ids": [...]}` 会被那一枚端点当场 422，而这一发要的仍是 200。
        body=lambda live: [live.department_id],
    ),
    # 知识库那四发与名册那七发同族：全是「新增一行」或「改已有行的三格」，不 destroy 任何坐标，
    # 因此仍排在 `DELETE` 之前。两条取值条件是硬的：
    # ① `PUT` 交的是 `status="active"`——夹具 seed 的那枚库是 `POST /v1/documents` 的靶子，
    #    把它归档会让「已归档 ⇒ 409 `state_conflict`」那一支在这张表里被踩到，而本文件测的是
    #    形状不是闸门（归档语义属 `test_api_knowledge_bases.py`）。
    # ② `POST` 用的是**新的中文库名**而不是 `hr`：`hr` 是夹具自己 seed 的那枚，撞上去会得到
    #    `result="already"`——键集相同所以字段表那条不会红，但这一发要打的通路是「真建了一行」。
    #    中文名必然走 `derive_kb_slug` 的摘要支（`kb-<12 位十六进制>`），所以也不会与 `hr` 撞键。
    "POST /v1/knowledge-bases": _Call(
        method="POST",
        path="/v1/knowledge-bases",
        identity=True,
        # `slug` 与 `description` 都不填：前者由 `name` 派生（这一格的缺省**有语义**），
        # 后者留空让回执里那一格回 `null`——文档字段表写的是 `string|null`，不填才对着。
        body=lambda _live: {"name": "门禁建的知识库"},
    ),
    "GET /v1/knowledge-bases": _Call(method="GET", path="/v1/knowledge-bases", identity=True),
    "GET /v1/knowledge-bases/{kb_id}": _Call(
        method="GET",
        path="/v1/knowledge-bases/{kb_id}",
        identity=True,
        path_args=lambda live: {"kb_id": live.kb_id},
    ),
    "PUT /v1/knowledge-bases/{kb_id}": _Call(
        method="PUT",
        path="/v1/knowledge-bases/{kb_id}",
        identity=True,
        path_args=lambda live: {"kb_id": live.kb_id},
        # 三格全必填（PUT 不是 PATCH，省略 `description` 就是 422 而不是「保持原值」）。
        # `description` 交 null 是**显式清空**，与省略是两件事——见 `api/knowledge_bases.py` 口径四。
        body=lambda _live: {"name": "门禁改过的知识库", "description": None, "status": "active"},
    ),
    # MCP 那两发排在知识库之后、运维快照之前：按路径字典序，与上面那条「表内序 = 文档小节序」
    # 同源。身份取夹具里那个 `super_admin` 而**不是**升 `alice` 的档——理由与审计/运维那三发逐字
    # 同族（见 `_Live.mcp_admin_id`）：主身份 `kb_admin` 过不了第八枚闸，两发都会停在 403 上。
    # 探针那一发的路径参数用常量 `_MCP_SERVER` 而不是夹具派生值：它是配置事实不是库里的坐标，
    # 从夹具取会把一枚声明钉进一个人的身份。这一发**真起一条子进程**，是本表里唯一有外部副作用的
    # 一发；为什么靶子是「一个找不到的可执行文件」而不是真 server，代价对比写在 `_MCP_COMMAND` 上。
    "GET /v1/mcp/servers": _Call(
        method="GET",
        path="/v1/mcp/servers",
        identity=True,
        extra_headers=lambda live: {"x-user-id": str(live.mcp_admin_id)},
    ),
    "POST /v1/mcp/servers/{server}/probe": _Call(
        method="POST",
        path="/v1/mcp/servers/{server}/probe",
        identity=True,
        path_args=lambda _live: {"server": _MCP_SERVER},
        extra_headers=lambda live: {"x-user-id": str(live.mcp_admin_id)},
    ),
    # 运维快照那一发排在 MCP 那两发之后、问答历史之前：按路径字典序（文档小节序与表内序在这一格
    # 恰好同源）。身份取夹具里那个 `auditor` 而**不是**升 `alice` 的档——与上面两枚审计读端
    # 同一条理由、同一个seed（`_OPS_READER_ROLES` 的成员今天与 `_AUDIT_READER_ROLES` 逐字相同，
    # 但它们是两枚独立常量，两族放行集会不会继续重合属判定而不是巧合，见 `rules/acl.md`）。
    # 只换人不换租户：这一发读的是**租户级**账面，`x-tenant-id` 仍来自夹具主身份。
    "GET /v1/ops/metrics": _Call(
        method="GET",
        path="/v1/ops/metrics",
        identity=True,
        extra_headers=lambda live: {"x-user-id": str(live.audit_user_id)},
    ),
    # 问答历史两枚读端排在知识库之后、`DELETE` 之前：它们只读、不 destroy，也不给后续发供坐标
    # （`qa_session_id` 由夹具 seed，与 `raw_token` 同一先例——不靠前一发的回执喂后一发）。
    "GET /v1/qa-sessions": _Call(method="GET", path="/v1/qa-sessions", identity=True),
    "GET /v1/qa-sessions/{session_id}/messages": _Call(
        method="GET",
        path="/v1/qa-sessions/{session_id}/messages",
        identity=True,
        path_args=lambda live: {"session_id": live.qa_session_id},
    ),
    # 归因读端排在问答历史两枚之后、`DELETE` 之前：按路径字典序（`qa-` 的 `-` 排在 `/` 前，
    # 所以 `qa-sessions` 两枚在前、`qa/messages` 这一枚在后），与文档小节序同源。
    # 身份用**主身份**而不是第二枚人：这一枚端点没有角色闸，只到 owner 边界，而榜就挂在
    # `user`（`alice`）自己那条答案行上——`extra_headers` 在这里没有对应物。
    "GET /v1/qa/messages/{message_id}/trace": _Call(
        method="GET",
        path="/v1/qa/messages/{message_id}/trace",
        identity=True,
        path_args=lambda live: {"message_id": live.qa_trace_message_id},
    ),
    # 删除那一发刻意排在**最后**：这张表里其余各发要么只读、要么只新增，只有它会 destroy 一个坐标
    # 的可见性。放最后 + 用专用靶子（`victim_document_id`）是同一件事的两道保险——万一将来有人
    # 图省事把靶子换成 `live.document_id`，前面那些端点的字段表也已经比过了，红话不会串成
    # 「N 个端点同时不符」。
    "DELETE /v1/documents/{document_id}": _Call(
        method="DELETE",
        path="/v1/documents/{document_id}",
        identity=True,
        path_args=lambda live: {"document_id": live.victim_document_id},
    ),
    # 两枚 auth 端点排在**最末**，且 login 在 logout 之前。三条理由合在这一处，写全免得下一次
    # 「顺手按字母序挪一下」：
    # ① logout 会 destroy 夹具 seed 的那张票（与上面 `DELETE` 同一条先例）；
    # ② login 成功会下发 `Set-Cookie`，而 `TestClient` 是一个带 cookie jar 的 httpx 客户端——
    #    排在末尾就不会有任何既有请求意外带上这张票。它不会改变判定（那几发读的是身份头，
    #    `session` 分支今天也没开），但会改变「这一发红在谁的判据上」；
    # ③ 两条断言按同一序各跑一遍，于是 login 落两行会话 + 两行审计，logout 第一次真撤、
    #    第二次拿 `revoked=false`。**键集与状态码在两趟之间逐字相同**——这正是登出做成幂等 200
    #    而不是 401 换来的：门禁可以反复打同一发而不用重置夹具。
    # 两枚审计读端。**`extra_headers` 在这里是第一次真的顶掉一枚身份头**（`_send` 那条
    # 「附加头后写」的优先级）：主身份是 `kb_admin`，过不了 `require_audit_reader`，所以这两发
    # 用夹具里那个 `auditor` 的 `x-user-id`。`identity=True` 仍然要给——这两枚真挂 `ActorDep`
    # （身份标注那条断言按依赖图对拍），`x-tenant-id` 也来自它；只换人、不换租户。
    "GET /v1/audit": _Call(
        method="GET",
        path="/v1/audit",
        identity=True,
        extra_headers=lambda live: {"x-user-id": str(live.audit_user_id)},
    ),
    "GET /v1/audit/requests/{request_id}": _Call(
        method="GET",
        path="/v1/audit/requests/{request_id}",
        identity=True,
        path_args=lambda _live: {"request_id": _AUDIT_REQUEST_ID},
        extra_headers=lambda live: {"x-user-id": str(live.audit_user_id)},
    ),
    "POST /v1/auth/login": _Call(
        method="POST",
        path="/v1/auth/login",
        body=lambda _live: {
            "tenant": _TENANT_SLUG,
            "username": _USERNAME,
            "password": _FIXTURE_PASSWORD,
        },
    ),
    "POST /v1/auth/logout": _Call(
        method="POST",
        path="/v1/auth/logout",
        cookies=lambda live: {SESSION_COOKIE_NAME: live.raw_token},
        extra_headers=lambda live: {CSRF_HEADER_NAME: live.csrf_token},
    ),
}


def _resolved_path(live: _Live, call: _Call) -> str:
    """把 `path` 模板里的 `{name}` 段换成夹具坐标。

    键名拼错会在 `str.format` 抛 `KeyError` 而不是安静留下一个花括号——留下的话这一发打的是
    字面量路径，FastAPI 匹配不上 → 404 `http_error`，红话是「没跑成功：404」，指向错的对方。
    """
    if call.path_args is None:
        return call.path
    return call.path.format(**call.path_args(live))


def _send(live: _Live, call: _Call) -> httpx.Response:
    headers: dict[str, str] = (
        {"x-tenant-id": str(live.tenant_id), "x-user-id": str(live.user_id)}
        if call.identity
        else {}
    )
    if call.extra_headers is not None:
        # 附加头**后写**：它与身份头同名时以请求形状表为准，而不是让夹具的种子顶掉声明。
        headers.update(call.extra_headers(live))
    return live.client.request(
        call.method,
        _resolved_path(live, call),
        headers=headers,
        cookies=call.cookies(live) if call.cookies is not None else None,
        files=call.files(live) if call.files is not None else None,
        data=call.data(live) if call.data is not None else None,
        json=call.body(live) if call.body is not None else None,
    )


def _sse_frames(text: str) -> list[tuple[str, dict[str, object]]]:
    """按 SSE 的帧边界（空行）拆**真响应正文**，逐帧取 (事件名, data 对象)。

    与 `api/stream.py:encode_sse` 的字节形状对拍，不引第三方 SSE 解析器：那一层解析规则
    （多行 `data:` 拼接、注释行、`id:` / `retry:`）生产一个都不发，客户端按它写会写出
    我们从不产生的分支。认不出的帧**直接红**——「一帧都没拆出来」如果退化成空集合，
    字段表那条就变成「文档与空集比对」的假绿（本文反复在挡的正是这一族）。
    """
    frames: list[tuple[str, dict[str, object]]] = []
    for block in text.split("\n\n"):
        stripped = block.strip()
        if not stripped:
            continue
        name = ""
        payload = ""
        for line in stripped.splitlines():
            if line.startswith("event: "):
                name = line[len("event: ") :]
            elif line.startswith("data: "):
                payload = line[len("data: ") :]
        if not name or not payload:
            raise AssertionError(f"SSE 帧缺事件名或缺 data：{block!r}")
        parsed = json.loads(payload)
        if not isinstance(parsed, dict):
            raise AssertionError(f"SSE 帧的 data 不是对象：{payload!r}")
        frames.append((name, parsed))
    assert frames, "真响应里一帧 SSE 都没有"
    return frames


def _live_data_fields(live: _Live, call: _Call) -> set[str]:
    response = _send(live, call)
    if response.status_code != 200:
        raise AssertionError(f"{call.method} {call.path} 没跑成功：{response.status_code}")
    if call.stream:
        # 流式端点的契约字段住在终帧，不在响应体顶层。`done` 恰好一帧是端点自己的断言
        # （`_frames` 在投完终帧就 return），这里重断一次是为了让「两帧 done」红在门禁里
        # 而不是让后一帧静默覆盖前一帧。
        done = [data for name, data in _sse_frames(response.text) if name == "done"]
        assert len(done) == 1, f"真响应里的 done 帧应有恰好一帧，实得 {len(done)}"
        return set(done[0])
    body = response.json()
    assert body["success"] is True
    return set(body["data"])


def test_the_documented_response_fields_are_the_real_ones(live: _Live) -> None:
    """每个端点各发一发真请求，文档的字段清单必须逐字等于返回的键集。

    字段改名或加字段而文档不动，调用方按旧名解析拿到 `None`——那是最省的一种错法，
    因为「少了一个字段」与「这个端点从来没这个字段」在响应上完全同形。

    「返回的键集」按端点的响应形状取两处：普通端点取信封 `data` 的键，流式端点取真流里
    `event: done` 帧的 `data` 键（锚点由 `_Call.anchor` 指名）。两边都是**读真响应**，
    测试里没有第二份字段清单——抄一份的话，改代码不改清单就会一直绿。

    顺带把请求形状表本身钉住：它必须与实际路由**同集**。少了这一句，「加了端点、文档也写了、
    但没进 `_CALLS`」会让字段表与成功码两条断言一起安静地跳过那个端点——门禁看着在跑，
    实际比的是缺一个端点的集合。
    """
    sections = _documented_endpoints(_doc())
    actual = {_route_key(route) for route in _leaf_api_routes(live.app)}
    assert set(_CALLS) == actual, (
        f"请求形状表与实际端点不同集：缺 {sorted(actual - set(_CALLS))}，"
        f"多 {sorted(set(_CALLS) - actual)}"
    )

    for key, call in _CALLS.items():
        documented = _documented_data_fields(sections[key], call.anchor)
        actual_fields = _live_data_fields(live, call)
        assert documented == actual_fields, f"{key} 的响应字段表与实际不符"


def test_the_documented_success_status_is_the_real_one(live: _Live) -> None:
    """文档写的 `- 成功状态码：NNN` 必须就是那一发真请求拿到的码。

    字段表那条比的是「有哪些键」，比不到码。漏这一条最容易被写歪的形状恰好是写端点最常见的那个：
    给 `POST /v1/documents` 加 `status_code=201`（FastAPI 教程里的默认写法），文档仍写 200，
    而按 200 判成功的客户端会把每一次上传都读成失败。反向同样静默——把某个已有端点从 200 改成
    204，键集断言会红，成功码断言在加了这条之后也会红。

    判据取的是**文档里那一行**而不是常量：把码写死在测试里（哪怕是今天恰好全对的 `200`），
    这条就退化成「真响应是不是 200」的行为用例（那一层归 `test_api_documents.py`），
    而不是「文档有没有说谎」。

    问答那一发让「200」的含义变窄，得单独说清这条**比不到什么**：流式响应在首帧之后就再也没有
    改状态码的机会，一次 `model_call_failed` 照样是 `200` + 一串帧。所以这里对问答只核对
    「成功路径没被改成 201」；「这一发到底成没成」住在 `_live_data_fields`——那里要求流里
    恰好一帧 `done`，只投出 `error` 帧的流会在那一条红，而不是在这里绿。
    """
    sections = _documented_endpoints(_doc())

    for key, call in _CALLS.items():
        documented = _documented_success(sections[key])
        response = _send(live, call)
        assert response.status_code == documented, (
            f"{key} 文档写成功码 {documented}，真响应是 {response.status_code}："
            f"{response.text[:200]}"
        )


def test_the_documented_readiness_checks_are_the_real_ones(live: _Live) -> None:
    """`checks` 那张取值表必须逐键等于端点真回的那一组。

    本文末尾承诺过这条绑定，而它此前**并不存在**：`_documented_data_fields` 只取 `data` 的
    顶层字段（`{status, checks}`），于是给 readiness 加一项依赖、文档不加一行，两道门禁都不红。
    P6 第一轮 ⑤ 加的 `milvus` 正是那个形状，所以趁它还在眼前把承诺做实。
    """
    section = _documented_endpoints(_doc())["GET /readyz"]
    documented = _documented_table_keys(section, "`checks` 的取值：", "键")

    response = live.client.get("/readyz")
    assert response.status_code == 200, response.text
    actual = set(response.json()["data"]["checks"])

    assert documented == actual, (
        f"/readyz 的 `checks` 取值表与实际不符：文档 {documented} / 实际 {actual}"
    )


#: 长得像「主体集合本身」而非「主体规模」的字段名。`ref_count` 与之差一个后缀，判据要分得开。
_LEAKY_FIELDS = frozenset({"refs", "principals", "dept_ids", "label_ids", "dept_names"})
_LEAKY_SUFFIXES = ("_ids", "_refs", "_names")


def _looks_like_a_principal_set(fields: set[str]) -> list[str]:
    return sorted(
        name for name in fields if name in _LEAKY_FIELDS or name.endswith(_LEAKY_SUFFIXES)
    )


def test_whoami_records_only_the_counts(live: _Live) -> None:
    """**没有主体集合形状的字段**——两侧（文档表 + 真响应）一起过同一个判据。

    2026-12-17 步 A-4 起，函数名那句「only the counts」不再是对端点的描述而是对**这条闸**的
    描述：whoami 今天另有两格自述字段（`role` / `display_name`），它们不像集合、过得了这里。
    没有改名是判定不是漏改——`docs/progress/p7-round2.md` 步 A'-2 那一格按这个名字引用了
    一条带日期的读数（「预判会红而实际不红」），改名会把那条证据本体变成悬空指针，
    而那正是规矩 25 例外条款要挡的方向。**读这个名字时按上面那句读。**

    为什么不再 grep 正文：上一版是「把解释句排除掉再找 `refs`」，而本文在解释「为什么不吐主体
    串」时必须提到 `refs`——**正确的文档被判红**；反过来真在字段表里加一列 `refs`，挡不挡得住
    取决于写的人记不记得把排除串写对。靠排除串维持的断言两侧都是错的，所以改成对**字段集合**
    做结构判定：解释句随便写，表里多一列必红。
    """
    documented = _documented_data_fields(_documented_endpoints(_doc())["GET /v1/whoami"])
    actual = _live_data_fields(live, _CALLS["GET /v1/whoami"])

    for fields, origin in ((documented, "文档的字段表"), (actual, "端点的响应")):
        leaky = _looks_like_a_principal_set(fields)
        assert not leaky, f"{origin}里出现了主体集合而非计数：{leaky}"

    # 正对照：负断言只有在「计数确实在场」时才断的是收口，而不是字段表整个空了
    assert {"ref_count", "dept_count", "label_count"} <= documented


# ------------------------------------------------------------ 信封形状


def test_the_envelope_examples_are_shapes_the_code_produces() -> None:
    """文档里每个 ```json 块的顶层键集，必须是代码真会产出的那三种之一。

    成功形状取自端点实际返回（`{success, data}`），失败两种取自 `error_envelope` 本身
    （带 / 不带 `meta`）——不在测试里抄第二份键清单，否则文档与门禁会一起漂。
    """
    allowed = {
        frozenset({"success", "data"}),
        frozenset(json.loads(bytes(error_envelope("c", "m", 400).body))),
        frozenset(json.loads(bytes(error_envelope("c", "m", 400, meta={}).body))),
    }
    section = _prose(_doc(), "## 统一响应信封")
    blocks = re.findall(r"```json\n(.*?)```", section, flags=re.DOTALL)
    assert blocks, "统一响应信封一节没有示例"

    shapes = {frozenset(json.loads(block)) for block in blocks}
    assert shapes <= allowed, f"文档展示了代码产不出的信封：{[sorted(s) for s in shapes - allowed]}"
    assert shapes == allowed, "三种信封形状没在文档里全展示出来"


# ------------------------------------------------------- 数值上限取自源码


def test_the_documented_length_limits_come_from_their_real_constants() -> None:
    """两处 64 是**两个不同的常量**，各按各的源核对。

    `x-request-id` 的上限是 `services/agent/context.py` 的 `REQUEST_ID_MAX_CHARS`（= 列宽），
    身份头的上限是 `api/identity.py` 的 `ID_MAX_CHARS`（= 形状闸）。今天数值相同，
    改一个不动另一个是完全可能的——只 grep「64」会让文档在其中一个改走后仍然绿。
    """
    text = _doc()

    assert f"长度 ≤ {REQUEST_ID_MAX_CHARS}" in _prose(text, "## 关联 id：`x-request-id`")
    assert f"长度 ≤ {ID_MAX_CHARS}" in _prose(text, "## 身份来源：`IDENTITY_SOURCE`")
