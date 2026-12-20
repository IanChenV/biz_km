"""审计两枚只读端点的 HTTP 面：放行集、两枚反向游标、越界分治、脏值回显、原样交出的 detail。

**证明范围**：SQLite 文件库 + `TestClient`，`IDENTITY_SOURCE=trusted_headers`。真 MySQL 那一档
（`utf8mb4_0900_ai_ci` 对 `action` / `target_type` 的大小写折叠、JSON 列在两方言上的表达式差、
`audit_log` 上那三处索引到底走不走）本轮**未跑**——前置与判据在 `docs/progress/p8-round2.md`
的格 5 一节。替身级全绿对那一档一个字都不证（规矩 13 / 24）。

与 `tests/test_api_qa_sessions.py` 同族而**归属判据相反**：那一族是 `tenant_id + owner_id`
（只读自己），本族是 `tenant_id` 全开 + 一枚角色闸（读本租户所有人的行踪）。所以两族承重的
用例不是同一发：这里的承重发是**不够格的人 403 且审计表一次都没被读**——把角色闸从服务层第一句
摘掉，形状测试全绿（越权恰恰是形状测试看不见的那一半）。

`services/audit/__init__.py` 与 `reads.py` 点名了本文件三次：零提交点的按文件复钉、
`AuditLog(...)` 构造点仍只两族、三份「坐标可信度」判据的份数与名单。那三发在下方原样兑现——
**这份测试文件名先于文件存在**，不是事后补的射程。

十族断言各自的存在理由：

1. **放行集恰两档**（`auditor` / `super_admin`），且**五档角色逐个取样**。`kb_admin` 403 是这一族
   唯一一枚「能改东西却看不见行踪」的读数，也是 `auditor` 第一次改变判定结果的读数；只放
   `_ADMIN_ROLES` 那一枚常量（把它「顺手统一」成第五枚的集合）在这里当场红。
2. **拒了就不读表**。按 `before_cursor_execute` 收 SQL，断其中不含 `audit_log`，并配一枚
   auditor 的正对照——否则「量具一条语句都没收到」也是绿（本仓的空转判据教训）。
3. **脏 `role` 是 403 而不是 500**：`_require_role` 走 `cast(User.role, String())` 自判，
   而身份层那条 `_load_user` **不读 role**，所以这一族第一次让「库里 role 是脏值的人」真的打到
   审计端点上。规矩 11 的两种坏法在这里只出现 SQLite 那一支（fail-closed 换 403），
   MySQL 那支（静默折空串）在 `tests/test_acl_role_gates.py` 的口径里同判但本库未量。
4. **排序键 = 游标键 = `id`**，且用**反序时刻**证明它不是「恰好与时间同序」：把三行的
   `created_at` 涂成与 id 相反，响应仍按 id 倒排。这是 `reads.py` 口径二那个漏行反例在 HTTP 侧的
   同一条承诺，也是界面文案不许说「按时间排」的机器依据。
5. **游标链不重不漏**：逐页走到 `has_more=false`，收集到的 id 集合与库里全等且顺序严格。
   同秒并列在 `created_at` 上必然发生（`server_default=now()` 无 fsp），而这一族看不见它。
6. **三种输入三种下场**：缺失 ⇒ 不过滤、空串 ⇒ 422、非空未知值 ⇒ 200 空页。合并任意两种就是
   规矩 10 在查询串上的违规（「筛不到」被显示成「没做过任何事」）。
7. **整数坐标越界在 HTTP 侧是 422 且不触库，而合法的大坐标照常触库**——界线两侧各一发
   （`2**62` 与 `2**63`），挡住「把客户端笔误说成查询结果」也挡住「把越界说成查无此行」。
   `2**70` 那一族若不挡会在 SQLite 绑定期抛 `OverflowError` ⇒ 用户侧 500。
8. **`request_id` 路径坐标：不 strip、不判存在性、不返 404**。带前导空白的坐标 200 空页
   （原值进谓词），未知坐标 200 空页（三种成因在响应上同形），纯空白 422（没给坐标）——
   后两档若并成一档，端点就成了「这个 id 存不存在」的探针。
9. **`detail` 原样交出**：六键逐字在场，含中文问题的入参在响应里仍是 `<masked:6 chars>`
   （脱敏做在构造那一刻，读端不重做也不得重做），而认不出的 JSON 值交 `null` 不是 `{}`。
10. **零新提交点由 AST 钉**，目标含 `services/audit/__init__.py`——那份文件的 docstring 里成段
    写着被数的那几个词，按子串计数会把解释本身数成违规（同 `tests/test_app.py` 那条既有取舍）。

`page_size` 两枚常量、十键键集、长度上界与那句拒人话术在本文件里**按字面值重写一遍**，
不引用被测模块的常量——引用它就等于让「常量写错」与「用例跟着一起错」互相印证；
代价由 `test_the_frozen_literals_still_match_the_source` 偿还。
"""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import roster_support as rs
from kb.api import audit as audit_module
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.db.models import AuditLog, Tenant
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.main import create_app
from kb.services.agent.context import ActorContext
from kb.services.agent.ledger import AUDIT_ACTION as TOOL_ACTION
from kb.services.agent.ledger import record_tool_traces
from kb.services.agent.outcome import ToolTrace, summarize_arguments
from kb.services.auth.audit import LOGIN_ACTION, LOGOUT_ACTION, record_auth_event
from kb.services.retrieval.principals import PrincipalView

#: 与端点里的字面值抄录一遍，理由见模块 docstring 末段。
_PAGE_SIZE_DEFAULT = 100
_PAGE_SIZE_MAX = 500
#: 两枚长度上界：`action` / `target_type` 的列宽，与 `request_id` 的列宽（同源不同名）。
_ACTION_MAX_CHARS = 64
_REQUEST_ID_MAX_CHARS = 64

_LIST_PATH = "/v1/audit"
_TRAIL_PATH = "/v1/audit/requests/{request_id}"

_ENDPOINT_NAMES = {"read_audit_log", "read_audit_trail"}

_AUDIT_KEYS = {
    "audit_id",
    "actor_id",
    "request_id",
    "action",
    "target_type",
    "target_id",
    "detail",
    "ip",
    "user_agent",
    "created_at",
}
_LIST_META_KEYS = {"has_more", "next_before_id"}
_TRAIL_META_KEYS = {"has_more", "next_after_id"}
#: 工具轨迹那一族 `detail` 的六键（`outcome.py:ToolTrace.as_detail`）。
_TOOL_DETAIL_KEYS = {"step", "call_id", "ok", "elapsed_ms", "arguments", "codes"}

#: 与 `acl/guards.py:_NOT_AUDIT_READER_MESSAGE` 逐字同串。**话术是对外契约**，
#: 改它等于改客户端看到的分支，因此这里必须是字面值而不是 import。
_NOT_AUDIT_READER_MESSAGE = "该用户无权查看审计记录"

_REQ = "req-audit-1"


class _Api:
    """文件库 SQLite + 名册世界 + 关掉的异常上抛 + 一条 SQL 监听。

    前两件事的理由与 `tests/test_api_qa_sessions.py::_Api` 逐字同（内存库在线程池下是每条连接
    一个独立空库；`raise_server_exceptions=False` 才量得到 500 的生产形状）。第三件是本文件独有的：
    「不够格的人根本没读审计表」这一发没有别的数据来源——`detail.gate` 只进日志不进响应体，
    而按日志断言会撞上一条既有事实（`core/logging.py` 是 `structlog.PrintLoggerFactory`，
    caplog 在本仓恒空）。
    """

    def __init__(self, tmp_path: Path) -> None:
        self.engine: Engine = create_engine(f"sqlite:///{tmp_path / 'audit.db'}")
        Base.metadata.create_all(self.engine)
        self.statements: list[str] = []
        event.listen(self.engine, "before_cursor_execute", self._note_statement)
        self.factory: sessionmaker[Session] = build_session_factory(self.engine)
        self.world = rs.seed_world(self.factory)
        self.app = create_app(
            Settings(_env_file=None, identity_source="trusted_headers"),
            session_factory=self.factory,
        )
        self.client = TestClient(self.app, raise_server_exceptions=False)

    def _note_statement(self, *_listener_args: object) -> None:
        """只取第三枚位置参数（`statement`）。

        `before_cursor_execute` 的回调签名由 SQLAlchemy 钉死为
        `(conn, cursor, statement, parameters, context, executemany)`——这里不逐个命名是因为
        那五枚参数本发一个都不读，逐个写出来会把「量具只关心语句文本」这件事读成「六枚都有用途」。
        """
        self.statements.append(str(_listener_args[2]))

    def close(self) -> None:
        event.remove(self.engine, "before_cursor_execute", self._note_statement)
        self.engine.dispose()

    # ------------------------------------------------------------------ 发请求

    def headers(self, user_id: int, tenant_id: int | None = None) -> dict[str, str]:
        return {
            "x-tenant-id": str(tenant_id or self.world.tenant_id),
            "x-user-id": str(user_id),
        }

    def as_auditor(self) -> dict[str, str]:
        return self.headers(self.world.auditor_id)

    def watch(self) -> None:
        """从这一刻起计 SQL。夹具建世界时那批语句与本格无关。"""
        self.statements.clear()

    def read_audit_table(self) -> bool:
        return any("audit_log" in statement for statement in self.statements)

    # ------------------------------------------------------------------ 造前态

    def seed_login(
        self,
        *,
        actor_id: int | None,
        request_id: str = _REQ,
        action: str = LOGIN_ACTION,
        target_id: str | None = "sess-77",
        detail: dict[str, object] | None = None,
        tenant_id: int | None = None,
    ) -> int:
        """走**真写者** `record_auth_event` 落一行，返回它的 id。

        不直插 `AuditLog(...)`：本文件若自己构造实体，第 5 发那条「构造点仍只两族」的闸
        就会被测试自己的写法否证（测试目录不在它的射程内，但**前态的可信度**在）。
        `request_id=""` 是有效输入——写者那一行 `request_id or None` 会落成 NULL，
        这恰好是「不经中间件的直调通路」在库里的真实形状。
        """
        with self.factory() as session:
            record_auth_event(
                session,
                tenant_id=tenant_id or self.world.tenant_id,
                actor_id=actor_id,
                action=action,
                request_id=request_id,
                ip="203.0.113.7",
                user_agent="pytest-agent",
                detail=detail if detail is not None else {"outcome": "ok"},
                target_id=target_id,
            )
            session.commit()
            # 回读而不是信构造期拿到的对象：这张表是全局自增，`flush` 后 `id` 才落定，
            # 而「刚写的那一行到底是谁」只能问库（规矩 12 的同一条取舍，只是这里不必 `FOR UPDATE`——
            # 本夹具没有并发写者）。
            newest = session.scalar(select(func.max(AuditLog.id)))
            assert newest is not None
            return int(newest)

    def seed_tool_traces(
        self,
        *,
        actor_id: int,
        request_id: str = _REQ,
        steps: int = 2,
    ) -> list[int]:
        """走真写者 `record_tool_traces` 落一段轨迹，按插入序返回 id。

        入参刻意带一句中文问题：`summarize_arguments` 会把它折成 `<masked:6 chars>`，
        于是「响应里没有那句原文」这一发断的是**整条链**（构造 → 落库 → 窄读 → 信封），
        而不是端点自己又遮了一遍。
        """
        with self.factory() as session:
            actor = ActorContext(
                tenant_id=self.world.tenant_id,
                actor_user_id=actor_id,
                principal_view=PrincipalView(
                    user_id=actor_id, refs=(f"user:{actor_id}",), dept_ids=(), label_ids=()
                ),
                request_id=request_id,
                session=session,
            )
            record_tool_traces(
                actor,
                [
                    ToolTrace(
                        step=index,
                        call_id=f"call-{index}",
                        tool="kb_search",
                        ok=index != 2,
                        elapsed_ms=12 * index,
                        arguments=summarize_arguments({"query": "差旅报销标准", "top_k": 3}),
                        codes=("business_data_simulated",) if index == 2 else (),
                    )
                    for index in range(1, steps + 1)
                ],
            )
            session.commit()
            # 只回本批轨迹的 id：同一 request_id 上可能已经躺着登录那一族的行，
            # 按 request_id 取会把它们算进来，而下面几发的断言比的是「工具行」。
            return list(
                session.scalars(
                    select(AuditLog.id)
                    .where(
                        AuditLog.request_id == request_id,
                        AuditLog.action == TOOL_ACTION,
                    )
                    .order_by(AuditLog.id)
                )
            )

    def seed_auditor_in_other_tenant(self) -> int:
        """另一租户的一位 `auditor`：跨租户那一发要的是「同角色、不同租户、读到空」。"""
        with self.factory() as session:
            tenant = session.get(Tenant, self.world.other_tenant_id)
            assert tenant is not None
            other = f.make_user(session, tenant, "watcher-abroad", role="auditor")
            session.commit()
            return int(other.id)

    def set_column(self, audit_id: int, column: str, value: object) -> None:
        """裸 SQL 改一列：造「库里此刻躺着这个形状」的唯一通路。

        表名与列名是本文件里的字面常量，不来自用例输入。本表 `id` 是全局自增，
        不存在 qa 那一族「涂层跨表撞号」的形状（那里要绑死表名是因为两张表各有自增 id）。
        """
        with self.factory() as session:
            session.execute(
                text(f"UPDATE audit_log SET {column} = :value WHERE id = :id"),
                {"value": value, "id": audit_id},
            )
            session.commit()


@pytest.fixture
def api(tmp_path: Path) -> Iterator[_Api]:
    harness = _Api(tmp_path)
    try:
        yield harness
    finally:
        harness.close()


def _send(
    api: _Api,
    path: str,
    *,
    headers: dict[str, str] | None = None,
) -> Any:
    return api.client.get(path, headers=headers if headers is not None else api.as_auditor())


def _audit_url(path: str, request_id: str = _REQ) -> str:
    return path.format(request_id=request_id)


def _as(api: _Api, path: str, user_id: int, *, request_id: str = _REQ) -> Any:
    return _send(api, _audit_url(path, request_id), headers=api.headers(user_id))


def _message(response: Any) -> str:
    return str(response.json()["error"]["message"])


def _code(response: Any) -> str:
    return str(response.json()["error"]["code"])


def _meta(response: Any) -> dict[str, Any]:
    return dict(response.json()["meta"])


def _entries(response: Any) -> list[dict[str, Any]]:
    return [dict(item) for item in response.json()["data"]["entries"]]


def _ids(rows: list[dict[str, Any]]) -> list[int]:
    return [int(row["audit_id"]) for row in rows]


def _problem_fields(response: Any) -> list[str]:
    """pydantic 422 与服务层 422 共用 `validation_failed`，`meta.problems` 是唯一的分辨器。"""
    meta = response.json().get("meta") or {}
    return [str(item["field"]) for item in meta.get("problems") or []]


def _field_names(response: Any) -> set[str]:
    """把 `query.action` / `path.request_id` 这种点分路径收成末端名。"""
    return {name.rsplit(".", 1)[-1] for name in _problem_fields(response)}


def _source_tree() -> ast.Module:
    return ast.parse(Path(audit_module.__file__).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 一、路由与事务边界


def _audit_routes(app: FastAPI) -> set[tuple[str, str]]:
    """装配后的运行时路由树里，审计那一族的 `(方法, 路径)`。

    **必须递归**：FastAPI 0.165 的 `include_router` 不扁平化，真路由挂在顶层 `_IncludedRouter` 的
    `original_router.routes` 里；只扫顶层会一枚都收不到，这一发就退成「空集合与空集合比」的假绿
    （canonical walker 在 `tests/test_api_docs.py::_leaf_api_routes`，这是第四份抄本）。
    """
    found: set[tuple[str, str]] = set()

    def walk(routes: object) -> None:
        for route in routes if isinstance(routes, list) else []:
            if isinstance(route, APIRoute):
                for method in route.methods or ():
                    if method != "HEAD":
                        found.add((method, route.path))
            inner = getattr(getattr(route, "original_router", None), "routes", None)
            if inner:
                walk(inner)

    walk(app.routes)
    audit_only = {key for key in found if key[1].startswith("/v1/audit")}
    assert audit_only, "一枚审计路由都没收到，量具在跟空集合比"
    return audit_only


def test_the_router_declares_the_two_read_endpoints_and_nothing_else(api: _Api) -> None:
    """路由集合与常量同集：多挂一枚、少挂一枚、路径写歪一枚，都在这里红。

    两条量具故意不同形：一条读装配后的运行时路由树（`api/router.py` 的挂载位写错就抓不到），
    一条数 `audit_module.router.routes`（往 router 里塞一枚不挂上装配的也会被抓到）。
    """
    assert _audit_routes(api.app) == {("GET", _LIST_PATH), ("GET", _TRAIL_PATH)}
    assert len(audit_module.router.routes) == 2


def test_every_read_endpoint_takes_the_actor_and_the_session(api: _Api) -> None:
    """两枚端点都收 `actor` 与 `session`：租户只来自身份层，会话只来自依赖。

    按 AST 数装饰过的函数而不是数模块里的函数——渲染助手 `_audit_row` 也在同一份文件里，
    不带装饰，把它算进来会让「漏接 `ActorDep`」这一格失去判定点。
    """
    decorated: set[str] = set()
    for node in ast.walk(_source_tree()):
        if not isinstance(node, ast.FunctionDef):
            continue
        if any(_route_decorator(item) for item in node.decorator_list):
            decorated.add(node.name)
            args = [item.arg for item in node.args.args]
            assert "actor" in args, node.name
            assert "session" in args, node.name

    assert decorated == _ENDPOINT_NAMES


def _route_decorator(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"get", "post", "put", "delete"}
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "router"
    )


def test_no_endpoint_declares_a_response_status_code(api: _Api) -> None:
    """成功码恒 200，空页也是 200：装饰器里没有 `status_code`，整份文件也没有 201 字面量。

    本面还多一档不许出现的东西：**404**。`reads.py` 口径三那三种成因在响应上必须同形，
    而一个 `status_code=404` 或 `NotFound` 就是把「这一页没有账」说成了「这个坐标不存在」。
    """
    for node in ast.walk(_source_tree()):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            assert "status_code" not in {kw.arg for kw in node.keywords if kw.arg}, node.lineno
        if isinstance(node, ast.Constant) and node.value in {201, 404}:
            raise AssertionError(f"第 {node.lineno} 行出现了 {node.value} 字面量")


def test_the_read_path_opens_no_commit_anywhere_it_touches(api: _Api) -> None:
    """端点与**整个 `services/audit/` 包**零 `commit` / `begin` / `rollback` 调用。

    这是 `services/audit/__init__.py` 第二条承诺的那一发（「补射程而不是补漏」）：全局那道
    `tests/test_app.py::_COMMIT_QUOTA` 按目录扫、红话只说「哪个文件超了」，本发钉的是
    「这两处里三种调用一个都不许有」。按 **AST** 数节点：本包 `__init__.py` 的 docstring 里
    成段写着被数的那几个词，按子串计数会把解释本身数成违规。
    """
    root = Path(audit_module.__file__).parent.parent / "services" / "audit"
    targets = [Path(audit_module.__file__), *sorted(root.glob("*.py"))]
    assert any(item.name == "__init__.py" for item in targets), "量具漏掉了那份带解释的 docstring"

    offenders: list[str] = []
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"commit", "begin", "rollback"}
            ):
                offenders.append(f"{path.name}:{node.lineno} {node.func.attr}")

    assert offenders == []


def test_the_audit_log_construction_sites_are_still_the_two_writers(api: _Api) -> None:
    """`AuditLog(...)` 的构造点全仓仍只两族写者，读端一个都不许有。

    这张表没有 `updated_at`、没有软删列（`db/models/audit.py` 模块头），所以「读端顺手补一列」
    在这张表上是漏洞形状而不是便利——那份承诺今天只有这一发钉得住。按 AST 数 `Call` 节点，
    不按子串：`services/audit/__init__.py` 与端点注释里都成段写着 `AuditLog(` 这个词。
    """
    root = Path(audit_module.__file__).parent.parent
    sites: list[str] = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "AuditLog"
            ):
                sites.append(path.relative_to(root).as_posix())

    assert sites == ["services/agent/ledger.py", "services/auth/audit.py"]


def test_the_id_plausibility_verdicts_are_three_functions_in_three_files(api: _Api) -> None:
    """「这个整数可能是某一行的主键」这条判据在 `src/` 里恰有三份，各归各包。

    `reads.py` 口径五写的是「三份判据在场……份数与名单由本文件按 AST 数节点钉住」。
    判据是**函数定义点的名字形状**，不是子串命中：`api/audit.py` 的注释里就写着 `_plausible_id`
    （模块头第四条），`services/documents/{removal,__init__}.py` 里写着对公开那枚的调用——
    按 grep 数会得到五个文件，而那句话说的是三个。合并成一份公共判据会钉住三种不同的下场
    （文档侧 404、作业侧空页、本侧空页），所以「三份」是裁定而不是重复，改任何一处都要同时改这里。
    """
    root = Path(audit_module.__file__).parent.parent
    found: list[str] = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name.endswith("plausible_id"):
                found.append(f"{path.relative_to(root).as_posix()}:{node.name}")

    assert found == [
        "services/audit/reads.py:_plausible_id",
        "services/documents/reads.py:is_plausible_id",
        "services/ingest/progress.py:_is_plausible_id",
    ]


def test_the_frozen_literals_still_match_the_source(api: _Api) -> None:
    """把本文件抄了一遍的字面值与被测模块对拍；三种区分各挡一种坏法。

    1. `BIGINT_SIGNED_MAX` 是 import 来的**同一个对象** → `is` 是真判据（挡「在本模块另抄一份
       上界」，同 `rules/http-entry.md` 那句「单一真值」）。
    2. 两枚 `page_size` 常量住在端点里、本文件是抄录，因此**只能 `==`**（两处各写一个字面 `500`
       时 CPython 给的是两个对象，`is` 会在数值相同时红——那是量具坏掉而不是契约破了）。
    3. 两枚长度上界是端点从模型 import 的同一对象，故 `is`：抄成 `64` 的那一发不在射程里，
       由下面那条「端点里没有裸 64 字面量」补上。
    """
    assert audit_module.BIGINT_SIGNED_MAX is BIGINT_SIGNED_MAX
    assert audit_module.ACTION_MAX_LENGTH is _source_literal(
        "kb.db.models.audit", "ACTION_MAX_LENGTH"
    )
    assert audit_module.REQUEST_ID_MAX_CHARS is _source_literal(
        "kb.services.agent.context", "REQUEST_ID_MAX_CHARS"
    )
    assert audit_module._PAGE_SIZE_DEFAULT == _PAGE_SIZE_DEFAULT
    assert audit_module._PAGE_SIZE_MAX == _PAGE_SIZE_MAX


def _source_literal(module: str, name: str) -> object:
    import importlib

    return getattr(importlib.import_module(module), name)


def test_the_endpoint_rewrites_no_column_width_as_a_literal(api: _Api) -> None:
    """端点里不许出现 `64` 这个字面量，也不许出现 `BIGINT_SIGNED_MAX` 那个数本身。

    列宽与整数上界各有唯一住处（`db/models/audit.py`、`db/models/common.py`、
    `services/agent/context.py`）。在端点抄一份的下场不是难看，是**改列宽那天端点静默放宽**：
    迁移与模型同步改了，`max_length` 还停在旧值，超长的值在真库撞 1406 而不是被 422 挡在门外。
    """
    banned = {64, BIGINT_SIGNED_MAX, _ACTION_MAX_CHARS - 1, _ACTION_MAX_CHARS + 1}
    hits = [
        node.lineno
        for node in ast.walk(_source_tree())
        if isinstance(node, ast.Constant) and isinstance(node.value, int) and node.value in banned
    ]
    assert hits == []


# ---------------------------------------------------------------- 二、角色闸（本面承重）


@pytest.mark.parametrize("path", [_LIST_PATH, _TRAIL_PATH])
@pytest.mark.parametrize(
    ("attr", "expected"),
    [
        ("auditor_id", 200),
        ("super_id", 200),
        ("admin_id", 403),
        ("member_id", 403),
        ("dept_admin_id", 403),
    ],
)
def test_exactly_two_roles_clear_the_audit_gate(
    api: _Api, path: str, attr: str, expected: int
) -> None:
    """放行集恰 `{auditor, super_admin}`：五档角色逐个取样，两档 200 三档 403。

    `kb_admin` 那一档是本格存在的理由——它是前五枚闸的放行成员，却看不见任何人的行踪。
    「能改东西」与「能看所有人的 ip / 登录时刻 / 工具轨迹」是两件事（`reads.py` 口径一）。
    把 `_AUDIT_READER_ROLES` 「顺手统一」成 `_ADMIN_ROLES`，红的就是 `auditor` 与 `kb_admin` 两格。
    """
    api.seed_login(actor_id=api.world.member_id)

    response = _as(api, path, getattr(api.world, attr))

    assert response.status_code == expected, attr
    if expected == 403:
        assert _code(response) == "permission_denied", attr
        assert _message(response) == _NOT_AUDIT_READER_MESSAGE, attr


@pytest.mark.parametrize("path", [_LIST_PATH, _TRAIL_PATH])
def test_an_insufficient_role_never_reads_the_audit_table(api: _Api, path: str) -> None:
    """**本文件承重的一发**：不够格的人 403，且审计表一次都没被读。

    钉的是「闸排在任何审计读之前」（`reads.py` 口径一）。把 `require_audit_reader` 挪到函数末尾
    或干脆摘掉，这一发立刻红——而上一发（状态码与话术）不会。第二枚 URL 带一个**不可能命中的**
    `actor_id`：列表那枚上服务层会因它直接交空页且不发查询，所以「先判空页、后过闸」那种写反的
    次序在这一格会露出第二次 `audit_log` 读（轨迹那枚不认这枚参数，它照旧走闸，两种情形都要覆盖）。
    """
    row = api.seed_login(actor_id=api.world.member_id)
    for user_id in (api.world.admin_id, api.world.member_id, api.world.dept_admin_id):
        api.watch()
        for url in (
            _audit_url(path),
            f"{_audit_url(path)}?actor_id=999999",
        ):
            response = _send(api, url, headers=api.headers(user_id))
            assert response.status_code == 403, (user_id, url)
        assert not api.read_audit_table(), (user_id, path)
    # 正对照：同一条量具在 auditor 身上必须收到一次 audit_log 读，否则上面那句是空转。
    api.watch()
    assert _send(api, _audit_url(path)).status_code == 200
    assert api.read_audit_table(), (path, row)


@pytest.mark.parametrize("path", [_LIST_PATH, _TRAIL_PATH])
def test_a_dirty_role_fails_closed_instead_of_crashing(api: _Api, path: str) -> None:
    """库里 `role` 是脏值的人打审计端点：403，不是 500，也不读审计表。

    这一发是规矩 11 在本面上的落点。身份层那条 `_load_user` 不读 `role`（只读 `status`），
    所以脏 role 的人**能过身份**，第一次真正撞上审计闸；`_require_role` 走
    `cast(User.role, String())` 再自己 `UserRole(...)`，认不出来就 fail-closed 成 403。
    换成整实体加载，SQLite 会在行加载期抛裸 `LookupError` ⇒ 用户侧 500。
    """
    api.seed_login(actor_id=api.world.member_id)
    api.watch()

    response = _as(api, path, api.world.poisoned_user_id)

    assert response.status_code == 403
    assert _code(response) == "permission_denied"
    assert _message(response) == _NOT_AUDIT_READER_MESSAGE
    assert not api.read_audit_table()


@pytest.mark.parametrize("path", [_LIST_PATH, _TRAIL_PATH])
def test_an_anonymous_request_is_refused_before_the_gate(api: _Api, path: str) -> None:
    """缺身份是 401 `unauthorized`，不是 403——「没登录」与「登录了但不够格」是两件事。

    两档合并会让运维查错方向（前者查装配，后者查名册）。
    """
    api.seed_login(actor_id=api.world.member_id)
    api.watch()

    response = _send(api, _audit_url(path), headers={})

    assert response.status_code == 401
    assert _code(response) == "unauthorized"
    assert not api.read_audit_table()


def test_an_auditor_reads_the_whole_tenant_not_just_their_own_rows(api: _Api) -> None:
    """放行后看到的是**全租户**的账，包括别人干的与 `actor_id` 为空的。

    这一发把「读侧闸」与 qa 那一族的「只读自己」区分开：审计面的越权风险不是「读到别人的」
    （那正是它的用途），而是「不够格的人读到别人的」。所以判据是**行集按租户收口而完全不按人**。
    """
    mine = api.seed_login(actor_id=api.world.auditor_id, request_id="req-self")
    others = api.seed_login(actor_id=api.world.member_id, request_id="req-other")
    anonymous = api.seed_login(actor_id=None, request_id="req-anon")

    rows = _entries(_send(api, _LIST_PATH))

    assert set(_ids(rows)) == {mine, others, anonymous}
    assert _ids(rows) == [anonymous, others, mine]


def test_an_auditor_of_another_tenant_sees_nothing_here(api: _Api) -> None:
    """同角色、另一租户：200 空页，且不泄漏本租户任何一行。

    租户谓词住在服务层（`tenant_id=actor.tenant_id`），行里**不回显 `tenant_id`**——
    跨租户那一支从端点打不到（`x-tenant-id` 与 `x-user-id` 不匹配时身份层就 403，
    `test_a_mismatched_tenant_header_is_refused`），这一发走的是「他真是另一租户的 auditor」。
    """
    here = api.seed_login(actor_id=api.world.member_id)
    abroad = api.seed_auditor_in_other_tenant()
    there = api.seed_login(actor_id=abroad, tenant_id=api.world.other_tenant_id)

    as_abroad = _send(api, _LIST_PATH, headers=api.headers(abroad, api.world.other_tenant_id))

    assert as_abroad.status_code == 200
    assert _ids(_entries(as_abroad)) == [there]
    assert here not in _ids(_entries(as_abroad))
    # 本租户的 auditor 仍然只看得到本租户那一行（两侧都不是「全库」）。
    assert _ids(_entries(_send(api, _LIST_PATH))) == [here]


def test_a_mismatched_tenant_header_is_refused(api: _Api) -> None:
    """拿本租户的 auditor 身份报另一租户：身份层 403，且审计表不读。

    与 `tests/test_api_identity.py` 那族同判（跨租户 user_id 与查无此人文案逐字相同），
    这里只补一句审计面独有的后果：**不能**让这一发走到服务层的租户谓词上去「顺便空一页」——
    那会让跨租户探测看起来像一次成功的空查询。
    """
    api.seed_login(actor_id=api.world.member_id)
    api.watch()

    response = _send(
        api,
        _LIST_PATH,
        headers=api.headers(api.world.auditor_id, api.world.other_tenant_id),
    )

    assert response.status_code == 403
    assert not api.read_audit_table()


# ---------------------------------------------------------------- 三、列表读侧


def test_the_row_carries_exactly_the_ten_advertised_keys(api: _Api) -> None:
    """每行十键，不多不少；**没有 `tenant_id`**，也没有 `display_name`。

    多一列 = 对外多承诺一列（值对象没有构造期闸，`_audit_row` 显式逐键就是为此）。
    少一列 = `docs/api.md` 的字段表对拍也红，但那是在另一发闸上。
    「没有 `display_name`」是**在册缺口的形状**：人名联查属名册那一族（`reads.py` 文末），
    今天交出的是裸整数 `actor_id`。
    """
    api.seed_login(actor_id=api.world.member_id)

    row = _entries(_send(api, _LIST_PATH))[0]

    assert set(row) == _AUDIT_KEYS
    assert "tenant_id" not in row
    assert "display_name" not in row
    assert row["action"] == LOGIN_ACTION
    assert row["target_type"] == "session"
    assert row["detail"] == {"outcome": "ok"}


def test_created_at_is_a_naive_utc_iso_string(api: _Api) -> None:
    """时间是 naive UTC 的 ISO 串：不带 `Z`、不带偏移。

    界面侧只许走 `frontend/src/api/time.ts` 那一根管子——按本地时区解析这一串会差整小时数。
    这一发钉的是**序列化形状**而不是时钟值（`server_default=now()` 只有秒精度，
    所以任何「精确到毫秒」的承诺在这里都落不成，口径二）。
    """
    api.seed_login(actor_id=api.world.member_id)

    raw = _entries(_send(api, _LIST_PATH))[0]["created_at"]

    assert isinstance(raw, str)
    assert not raw.endswith("Z")
    assert "+" not in raw
    assert datetime.fromisoformat(raw).tzinfo is None


def test_the_page_is_in_id_order_even_when_time_says_otherwise(api: _Api) -> None:
    """三行的 `created_at` 被涂成与 id 相反，响应仍按 id 倒排。

    这是 `reads.py` 口径二那个漏行反例在 HTTP 侧的兑现：**排序键与游标键同一列**才不重不漏。
    断言分两侧——一是序等于 id 倒排，二是**时刻序与出示序不同**（否则这一发在「两种读法恰好同序」
    的世界里恒绿，正是本仓反复登记过的那类空转量具）。
    """
    first = api.seed_login(actor_id=api.world.member_id, request_id="req-1")
    second = api.seed_login(actor_id=api.world.member_id, request_id="req-2")
    third = api.seed_login(actor_id=api.world.member_id, request_id="req-3")
    api.set_column(first, "created_at", "2026-01-03 09:00:00")
    api.set_column(second, "created_at", "2026-01-02 09:00:00")
    api.set_column(third, "created_at", "2026-01-01 09:00:00")

    rows = _entries(_send(api, _LIST_PATH))

    assert _ids(rows) == [third, second, first]
    assert [row["created_at"] for row in rows] == [
        "2026-01-01T09:00:00",
        "2026-01-02T09:00:00",
        "2026-01-03T09:00:00",
    ]


def test_the_cursor_chain_reaches_every_row_exactly_once(api: _Api) -> None:
    """逐页翻到底：不重、不漏、严格降序，且末页仍给游标。

    种子行数刻意大于 `page_size`（一发 `page_size=2` 走五枚 id）——「只有一页」的世界裡方向写反
    与游标停住都看不出来。`has_more=false` 的那一页 `next_before_id` **照样给数**（契约在
    `AuditPage` 的 docstring：停不停只判 `has_more`），折成 `None` 会让客户端多发一发空请求，
    而那一发返回空数组，看起来像「数据被删了」。
    """
    seeded = [
        api.seed_login(actor_id=api.world.member_id, request_id=f"req-{index}")
        for index in range(5)
    ]
    seen: list[int] = []
    cursor: int | None = None
    for _ in range(10):
        query = f"?page_size=2{'' if cursor is None else f'&before_id={cursor}'}"
        response = _send(api, f"{_LIST_PATH}{query}")
        page = _entries(response)
        seen.extend(_ids(page))
        if not _meta(response)["has_more"]:
            assert _meta(response)["next_before_id"] == _ids(page)[-1]
            break
        cursor = _meta(response)["next_before_id"]
    else:  # pragma: no cover - 走到这里说明游标根本没在推进
        raise AssertionError("游标链没有在第 10 页前收敛")

    assert seen == sorted(seeded, reverse=True)
    assert len(seen) == len(set(seen)) == len(seeded)


def test_an_empty_page_still_carries_no_cursor(api: _Api) -> None:
    """一条都没匹配上：空数组 + `has_more=false` + 游标为 `null`。

    与非空末页的区别正在这里——「这一页一条都没有」与「这是恰好整页的最后一页」是两种事实，
    靠游标是否为 `null` 分开。
    """
    api.seed_login(actor_id=api.world.member_id)

    response = _send(api, f"{_LIST_PATH}?before_id=1")

    assert response.status_code == 200
    assert _entries(response) == []
    assert _meta(response) == {"has_more": False, "next_before_id": None}


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (f"?action={LOGIN_ACTION}", "login"),
        (f"?action={LOGOUT_ACTION}", "logout"),
        (f"?action={TOOL_ACTION}", "tool"),
        ("?target_type=session", "logins"),
        ("?target_type=tool", "tool"),
    ],
)
def test_each_filter_narrows_the_page_without_replacing_the_others(
    api: _Api, query: str, expected: str
) -> None:
    """两枚串过滤器各自窄化，且**不互相顶替**：四种行集逐枚点名列出。

    种子是「同一次请求上的三行两族账 + 另一族的一行」——`action` 与 `target_type` 在这里
    两两正交（登录/登出同 `target_type` 不同 `action`，工具行两枚都不同）。**写成一张表而不是
    「命中数变少就算」**：后者挡不住「把 `target_type` 实现成按 `action` 前缀匹配」这种半对的说法，
    而那恰好是本面唯一能混过去的一格（`session` 与 `auth_*` 是同一次登录留下的两半）。
    """
    login = api.seed_login(actor_id=api.world.member_id, request_id="req-a")
    logout = api.seed_login(actor_id=api.world.admin_id, request_id="req-b", action=LOGOUT_ACTION)
    tool = api.seed_tool_traces(actor_id=api.world.member_id, request_id="req-a", steps=1)[0]
    row_sets = {
        "login": {login},
        "logout": {logout},
        "tool": {tool},
        "logins": {login, logout},
    }

    rows = _entries(_send(api, f"{_LIST_PATH}{query}"))

    assert set(_ids(rows)) == row_sets[expected], query


def test_the_actor_filter_selects_a_person_across_actions(api: _Api) -> None:
    """`actor_id` 筛的是「这个人干过的事」，跨两族写者。

    与上面那发合起来证的是谓词是 AND 而不是 OR：只带 `actor_id` 时会同时看到登录行与工具行，
    而只带 `action` 时会同时看到两个人的行。
    """
    mine = api.seed_login(actor_id=api.world.member_id, request_id="req-a")
    theirs = api.seed_login(actor_id=api.world.admin_id, request_id="req-b")
    mine_tools = api.seed_tool_traces(actor_id=api.world.member_id, request_id="req-a", steps=2)

    rows = _entries(_send(api, f"{_LIST_PATH}?actor_id={api.world.member_id}"))

    assert set(_ids(rows)) == {mine, *mine_tools}
    assert theirs not in _ids(rows)


def test_a_combined_filter_narrows_and_the_cursor_follows_it(api: _Api) -> None:
    """两枚过滤器同时给 ⇒ 页与游标都按筛后的结果算，不是「先取一页再筛」。

    「先取一页再筛」是这类实现最常见的写法，症状是**游标指向一条被筛掉的行**，
    于是第二页从错误的位置续翻：要么漏行要么原地打转。种子让第一条正好不匹配筛选项。
    """
    tool = api.seed_tool_traces(actor_id=api.world.member_id, request_id="req-a", steps=1)[0]
    login = api.seed_login(actor_id=api.world.member_id, request_id="req-a")
    assert tool < login  # 自增序：工具行先落

    first = _send(api, f"{_LIST_PATH}?page_size=1&action={LOGIN_ACTION}")

    assert _ids(_entries(first)) == [login]
    assert _meta(first)["has_more"] is False
    assert _meta(first)["next_before_id"] == login


def test_an_unknown_filter_value_is_an_empty_page_not_a_422(api: _Api) -> None:
    """非空但不认识的 `action` / `target_type`：200 空页。

    库里没有 `action` 的注册表（两族写者各写各的串），把它翻成 422 要在 `src/` 造第二份动作清单,
    而那份清单第一次过时的症状是「筛得出旧名字筛不出新名字」（模块头第二条末段）。
    """
    api.seed_login(actor_id=api.world.member_id)

    response = _send(api, f"{_LIST_PATH}?action=never_written")

    assert response.status_code == 200
    assert _entries(response) == []


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ("?action=", "action"),
        ("?target_type=", "target_type"),
        ("?actor_id=", "actor_id"),
        ("?before_id=", "before_id"),
    ],
)
def test_an_empty_filter_value_is_422_not_a_silent_no_filter(
    api: _Api, query: str, field: str
) -> None:
    """空串 ≠ 没填：一律 422，且 `meta.problems` 里点名是哪一枚。

    让 `?action=` 静默折成不过滤，界面上一条漏填的下拉框就会把「筛不到」显示成
    「这个人没做过任何动作」（规矩 10 在查询串上的同族）。正对照在同一发里：
    **不带**该参数的请求返回非空页——否则「恒 422」的实现也能通过这一发。
    """
    api.seed_login(actor_id=api.world.member_id)

    refused = _send(api, f"{_LIST_PATH}{query}")
    plain = _send(api, _LIST_PATH)

    assert refused.status_code == 422, query
    assert _code(refused) == "validation_failed", query
    assert field in _field_names(refused), query
    assert _problem_fields(refused), query
    assert plain.status_code == 200
    assert _entries(plain)


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ("?page_size=0", "page_size"),
        ("?page_size=-1", "page_size"),
        ("?page_size=501", "page_size"),
        ("?page_size=abc", "page_size"),
        ("?before_id=0", "before_id"),
        ("?before_id=-3", "before_id"),
        (f"?actor_id={BIGINT_SIGNED_MAX + 1}", "actor_id"),
    ],
)
def test_out_of_range_coordinates_are_422_and_never_500(api: _Api, query: str, field: str) -> None:
    """整数坐标越界一律 422 且不触库：**不许退化成 500**。

    上界那一格是实测事实而不是防御性写法——`2**70` 在 SQLite 绑定参数期就抛
    `OverflowError: Python int too large to convert to SQLite INTEGER`，而 `core/errors.py`
    只映射 `AppError` ⇒ 用户侧 500（规矩 21 的反面：这不是客户端能造成的形状，是我方让一次
    笔误走到了驱动层）。真 MySQL 上它只是匹配空集——**同一件事两个方言两种坏法**，
    两侧都不许把它说成「翻到了头」。夹取在这里也不是答案：游标上夹取会让 `has_more`
    与实际条数跟着两套数走。
    """
    api.seed_login(actor_id=api.world.member_id)
    api.watch()

    response = _send(api, f"{_LIST_PATH}{query}")

    assert response.status_code == 422, query
    assert _code(response) == "validation_failed", query
    assert field in _field_names(response), query
    assert not api.read_audit_table(), query


def test_the_page_size_bounds_are_open_on_the_inside(api: _Api) -> None:
    """边界**内侧**两档放行：`page_size=1` 与 `=500` 都是 200。

    与上一发配对才构成「挡的是区间外」而不是「挡了这个参数」。500 那一档库里只有几行，
    断的是没有把它当成「超过某值就报错」的第二套逻辑。
    """
    api.seed_login(actor_id=api.world.member_id)

    for size in (1, _PAGE_SIZE_DEFAULT, _PAGE_SIZE_MAX):
        response = _send(api, f"{_LIST_PATH}?page_size={size}")
        assert response.status_code == 200, size
        assert len(_entries(response)) <= size


@pytest.mark.parametrize(
    ("query", "touches_table", "expect_rows"),
    [
        (f"?before_id={2**62}", True, True),
        (f"?actor_id={2**62}", True, False),
        (f"?before_id={2**63}", False, None),
        (f"?actor_id={2**63}", False, None),
    ],
)
def test_a_legal_large_coordinate_reaches_the_table_but_an_illegal_one_does_not(
    api: _Api, query: str, touches_table: bool, expect_rows: bool | None
) -> None:
    """`2**62` 是**合法坐标**（照发查询，结果由库决定），`2**63` 越界（422 且不发查询）。

    模块头第四条那格「界线两侧不能混」在 HTTP 侧的读数：把两侧并成一档（都夹取、都早退、
    都报错）之后，这一族的四种 `(状态码, 是否触库)` 组合就退化成两种，而界面没法回答
    「是不是我把谓词写错了」。`le=BIGINT_SIGNED_MAX` 在端点上挡，`_plausible_id` 在服务层挡
    （绕开 pydantic 的直调方才轮到它）——两侧各挡一次，不互相顶替。

    触库那一侧的两行**故意给相反的行集**：`before_id=2**62` 比库里每一行都大，于是原样交出
    （合法的大游标 ≠ 空结果，这是「夹取」与「早退」两种坏法最容易藏身的地方）；
    `actor_id=2**62` 是合法坐标里没人能被匹配，于是空页。两行合起来才说出「越界与否」与
    「有没有命中」是两条独立的轴。
    """
    api.seed_login(actor_id=api.world.member_id)
    api.watch()

    response = _send(api, f"{_LIST_PATH}{query}")

    if expect_rows is None:
        assert response.status_code == 422, query
    else:
        assert response.status_code == 200, query
        assert bool(_entries(response)) is expect_rows, query
    assert api.read_audit_table() is touches_table, query


def test_no_undocumented_query_parameter_changes_the_page(api: _Api) -> None:
    """三枚过滤器就是全部：`target_id` / `since` / `sort` / `limit` 一个都不认。

    这一发钉的是**射程**而不是行为——「不接受裸 `target_id`」（`session` 族装会话 id、
    `tool` 族装工具名，同名不同物）、「没有按时间范围查」（`reads.py` 文末那格，它要先回答
    naive UTC 串在两方言上怎么比）、没有排序旋钮。写成断言而不是注释的理由：这四枚里任何一枚
    将来被「顺手加上」，本发就红，逼作者去改文档与界面文案而不是悄悄多一个入口。
    """
    api.seed_login(actor_id=api.world.member_id, request_id="req-a")
    api.seed_login(actor_id=api.world.admin_id, request_id="req-b")
    baseline = _send(api, _LIST_PATH).json()

    for query in (
        "?target_id=sess-77",
        "?since=2026-01-01",
        "?sort=asc",
        "?limit=1",
    ):
        assert _send(api, f"{_LIST_PATH}{query}").json() == baseline, query


# ---------------------------------------------------------------- 四、轨迹读侧


def test_the_trail_is_oldest_first_and_paginates_forward(api: _Api) -> None:
    """一次请求的账按插入序**升序**交出，游标是 `next_after_id`。

    方向与列表那枚刻意相反（看一次请求干了什么要按发生的次序读）。种子取三枚工具轨迹：
    `page_size=2` 时第一页给前两条、`has_more=true`、游标指向第二条；第二页给第三条、
    `has_more=false`。把方向写反在这一发上立刻可见（列表方向的两页链在上面那发已经走过）。
    """
    ids = api.seed_tool_traces(actor_id=api.world.member_id, request_id=_REQ, steps=3)
    trail = _TRAIL_PATH.format(request_id=_REQ)

    first = _send(api, f"{trail}?page_size=2")

    assert _ids(_entries(first)) == ids[:2]
    assert _meta(first) == {"has_more": True, "next_after_id": ids[1]}

    second = _send(api, f"{trail}?page_size=2&after_id={ids[1]}")

    assert _ids(_entries(second)) == [ids[2]]
    assert _meta(second) == {"has_more": False, "next_after_id": ids[2]}


def test_one_request_shows_both_writer_families(api: _Api) -> None:
    """同一次请求的两族账在同一页里出现，且顺序仍是插入序。

    这是路线图那句「工具轨迹可见性」今天能兑现到的形状：登录行由 `services/auth/audit.py` 写、
    工具行由 `services/agent/ledger.py` 写，两者共用 `audit_log.request_id` 这一列。
    它们在响应里并列是**同一次请求的两面**而不是脏数据（`AuditTrailPage` 的 docstring）。
    """
    login = api.seed_login(actor_id=api.world.member_id, request_id=_REQ)
    tools = api.seed_tool_traces(actor_id=api.world.member_id, request_id=_REQ, steps=2)
    other = api.seed_login(actor_id=api.world.member_id, request_id="req-somewhere-else")

    rows = _entries(_send(api, _TRAIL_PATH.format(request_id=_REQ)))

    assert _ids(rows) == [login, *tools]
    assert [row["action"] for row in rows] == [LOGIN_ACTION, "agent_tool_call", "agent_tool_call"]
    assert other not in _ids(rows)
    assert all(row["request_id"] == _REQ for row in rows)


def test_the_tool_detail_is_handed_over_unmodified(api: _Api) -> None:
    """`detail` 六键逐字在场，脱敏串仍是写侧折出来的那一枚。

    读端**不重做**脱敏判定（`reads.py` 口径四：遮罩做在构造那一刻，再写一遍就是第二个真值来源）。
    这一发同时是一条泄露断言：那句中文问题「差旅报销标准」在响应体的任何位置都不许出现——
    它穿过的是整条链（`summarize_arguments` → JSON 列 → 窄读 → `_audit_row` → 信封）。
    正对照是 `<masked:6 chars>` 在场：否则「整格空着」也能骗过负断言。
    """
    api.seed_tool_traces(actor_id=api.world.member_id, request_id=_REQ, steps=2)

    response = _send(api, _TRAIL_PATH.format(request_id=_REQ))
    rows = _entries(response)
    detail = rows[0]["detail"]

    assert set(detail) == _TOOL_DETAIL_KEYS
    assert detail["step"] == 1
    assert detail["call_id"] == "call-1"
    assert detail["ok"] is True
    assert detail["elapsed_ms"] == 12
    assert detail["arguments"] == {"query": "<masked:6 chars>", "top_k": 3}
    assert detail["codes"] == []
    assert "差旅报销标准" not in json.dumps(response.json(), ensure_ascii=False)


def test_the_second_step_carries_its_own_codes(api: _Api) -> None:
    """第二枚轨迹的 `codes` 与 `ok` 原样交出：留痕不许在出口被抹平。

    `codes` 是「这一步为什么带降级/模拟标记」的唯一住处（规矩 10：码之间不许互相顶替）。
    这一枚取的是 `steps=2` 种子里那个 `ok=False` + `business_data_simulated`，
    它同时是「一次请求里的 N 枚轨迹彼此不覆盖」的读数。
    """
    api.seed_tool_traces(actor_id=api.world.member_id, request_id=_REQ, steps=2)

    rows = _entries(_send(api, _TRAIL_PATH.format(request_id=_REQ)))

    # 「行级没有 ok」是这一发的第一句：`ok` 住在 `detail` 里而不是行的十键上，
    # 把它当成行字段去断会写成 `row["ok"]` ⇒ KeyError，而那看起来像端点漏了列。
    assert "ok" not in rows[1]
    assert rows[0]["detail"]["codes"] == []
    assert rows[1]["detail"]["codes"] == ["business_data_simulated"]
    assert rows[1]["detail"]["ok"] is False


@pytest.mark.parametrize(
    ("raw", "expected_status", "field"),
    [
        ("no-such-request", 200, None),
        ("%20", 422, "request_id"),
        ("%20%20", 422, "request_id"),
        ("a" * (_REQUEST_ID_MAX_CHARS + 1), 422, "request_id"),
    ],
)
def test_the_trail_never_404s_but_does_refuse_a_missing_coordinate(
    api: _Api, raw: str, expected_status: int, field: str | None
) -> None:
    """未知坐标 200 空页，空白坐标 422，超长坐标 422——**这一族没有 404**。

    三种「空」在响应上同形（`reads.py` 口径三）：这次请求走固定管线没产生账、这个 id 是客户端编的、
    这次请求产生的账 `request_id` 落成了 NULL。前两种报 404 等于让界面说一句假话。
    空白与超长**不**属于那三种：那是「没给坐标 / 给的不是合法列宽」，属客户端可纠正的输入。
    空白那一支尤其承重——`reads.py` 对它抛裸 `ValueError`，而按规矩 21 那在我方生产侧是 500。
    """
    api.seed_tool_traces(actor_id=api.world.member_id, request_id=_REQ, steps=2)
    url = f"{_LIST_PATH}/requests/{raw}"

    response = _send(api, url)

    assert response.status_code == expected_status, raw
    if expected_status == 200:
        assert _entries(response) == []
        assert _meta(response) == {"has_more": False, "next_after_id": None}
    else:
        assert _code(response) == "validation_failed", raw
        assert field in _field_names(response), raw


def test_a_coordinate_with_leading_space_is_matched_verbatim(api: _Api) -> None:
    """`" req-audit-1"`（前导空白但非全空白）：过形状闸，进谓词，回空页。

    钉的是「判空白用 strip、**进谓词用原值**」这条纪律（模块头第三条）。端点若先 `strip()`，
    这一发会变成 200 且返回那两行——而库里那一行写的就是不带空白的串，两种读法在合规查询上是
    两个答案。长度上界取满 64 也照样放行（列宽就是这个数，不多不少）。
    """
    api.seed_tool_traces(actor_id=api.world.member_id, request_id=_REQ, steps=2)
    exact = _send(api, _TRAIL_PATH.format(request_id=_REQ))
    padded = _send(api, f"{_LIST_PATH}/requests/%20{_REQ}")
    widest = _send(api, f"{_LIST_PATH}/requests/{'w' * _REQUEST_ID_MAX_CHARS}")

    assert _ids(_entries(exact))
    assert padded.status_code == 200
    assert _entries(padded) == []
    assert widest.status_code == 200
    assert _entries(widest) == []


def test_a_nulled_coordinate_survives_as_null_rather_than_zero(api: _Api) -> None:
    """`actor_id` 被级联抹平、`request_id` 落成 NULL：两格交 `null`，行照样列出。

    「谁干的」查无此人是一种事实而不是缺数据（`_audit_row` 的 docstring）；`request_id` 为 `null`
    的那一行**没有对应的轨迹页**（SQL 里 `request_id = X` 永远匹配不到 NULL），界面因此不许给
    这一行渲染跳转。用真写者的 `request_id=""` 通路造后者（`record_auth_event` 里那句
    `request_id or None`），用裸 SQL 造前者（`user` 行被删时的 `SET NULL` 今天没有别的产法）。
    """
    orphan = api.seed_login(actor_id=api.world.member_id, request_id="")
    anonymous = api.seed_login(actor_id=api.world.member_id, request_id="req-keep")
    api.set_column(orphan, "actor_id", None)

    rows = _entries(_send(api, _LIST_PATH))
    by_id = {row["audit_id"]: row for row in rows}

    assert by_id[orphan]["request_id"] is None
    assert by_id[orphan]["actor_id"] is None
    assert by_id[anonymous]["request_id"] == "req-keep"
    assert _ids(_entries(_send(api, _TRAIL_PATH.format(request_id="req-keep")))) == [anonymous]


@pytest.mark.parametrize("raw_json", ["5", '"a string"', "[1,2]"])
def test_an_unreadable_detail_is_null_not_an_empty_object(api: _Api, raw_json: str) -> None:
    """JSON 列里躺着非对象值：交 `detail: null`，不抛、不收敛成 `{}`。

    `{}` 说的是「确实一项都没有」，`null` 说的是「这一格读不出」（规矩 10）。这一支今天
    从两族写者都到不了（列 `nullable=False`，两处都显式传 dict），只在库里被手改过时走到——
    所以前态**必须**裸 SQL 造，且用例要点名它不是产品通路。**不修数据也不报警**：
    本仓没有「读端顺手写回」的通路。整页也不因一行脏值 409
    （那是 qa 面「列表不读枚举列」的同族取舍）。
    """
    poisoned = api.seed_login(actor_id=api.world.member_id, request_id="req-poisoned")
    clean = api.seed_login(actor_id=api.world.member_id, request_id="req-clean")
    api.set_column(poisoned, "detail", raw_json)

    rows = {row["audit_id"]: row for row in _entries(_send(api, _LIST_PATH))}

    assert rows[poisoned]["detail"] is None
    assert rows[clean]["detail"] == {"outcome": "ok"}
    assert "detail" in rows[poisoned]


def test_an_empty_detail_object_is_still_an_empty_object(api: _Api) -> None:
    """`{}` 与 `null` 不互顶：显式传空 dict 的行原样交出 `{}`。

    与上一发配对才成立：只断 `null` 那一支，实现把「非 dict」折成 `{}` 也照样绿。
    这里走的是**真写者**（`detail={}` 是合法输入），所以它是生产可达的形状，
    而上一发不是——两档的差别要能被读出来。
    """
    empty = api.seed_login(actor_id=api.world.member_id, request_id="req-empty", detail={})

    row = next(item for item in _entries(_send(api, _LIST_PATH)) if item["audit_id"] == empty)

    assert row["detail"] == {}


# ---------------------------------------------------------------- 五、信封与在册缺口


@pytest.mark.parametrize("path", [_LIST_PATH, _TRAIL_PATH])
def test_the_success_envelope_offers_only_two_meta_keys(api: _Api, path: str) -> None:
    """`meta` 恰两键（游标 + `has_more`），**没有 `total`，也不回显 `page_size`**。

    全仓 `meta` 键全集是五枚，本面复用其中两枚游标而不新增第六枚——这一发的连带是
    `frontend/src/api/envelope.ts` 一字不改（对拍闸在
    `tests/test_frontend_stub_contract.py::test_the_meta_interface_matches_the_backend_meta_universe`）。
    界面因此不许显示「共 N 条」，也不许回显「每页 N 条」。
    """
    api.seed_login(actor_id=api.world.member_id)

    response = _send(api, f"{_audit_url(path)}?page_size=2")
    body = response.json()

    assert set(body) == {"success", "data", "meta"}
    assert body["success"] is True
    assert set(body["meta"]) == (_LIST_META_KEYS if path == _LIST_PATH else _TRAIL_META_KEYS)
    assert "total" not in json.dumps(body)
    assert "page_size" not in json.dumps(body)


@pytest.mark.parametrize("path", [_LIST_PATH, _TRAIL_PATH])
def test_the_two_directions_do_not_leak_into_each_other(api: _Api, path: str) -> None:
    """另一枚方向的游标参数在本枚上**完全不生效**，也不改变 `meta` 的键名。

    `next_before_id` / `next_after_id` 两枚游标不合并成通用封装（`rules/http-entry.md`
    那句「三枚游标键不许合并成一个通用封装，方向与序标键名都不同」）。这一发挡的具体改法是
    「端点接受任一枚游标然后内部判断」——那会让列表页带着 `after_id` 也能翻页，
    而两族游标的语义相反，混用直接得到死循环。
    """
    api.seed_tool_traces(actor_id=api.world.member_id, request_id=_REQ, steps=3)
    own = _LIST_META_KEYS if path == _LIST_PATH else _TRAIL_META_KEYS
    wrong = _TRAIL_META_KEYS if path == _LIST_PATH else _LIST_META_KEYS
    other = wrong - {"has_more"}

    baseline = _send(api, _audit_url(path)).json()
    polluted = _send(api, f"{_audit_url(path)}?{next(iter(other))}=999999")

    assert set(baseline["meta"]) == own
    assert polluted.json() == baseline
