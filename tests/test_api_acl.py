"""文档授权三枚端点的行为用例：角色闸、同事务派发、四种 result、脏行闭环。

**证明范围**：SQLite 文件库 + `TestClient`。这一批证的是**对外契约与写入次序**——哪一个人进得来、
一发成功请求在库里留下哪几行、四种 `result` 各自该不该排作业、一行脏 `principal_type` 在读写两侧
的两种下场。真依赖读数（真 MySQL 上 `ACL_RECOMPUTE` 被 worker 真领走并改掉生效集）在
`tests/test_api_acl_server.py`，两批不因对方改口径。**下面几条在替身级结构上跑不起来**，别读成已验：
`FOR UPDATE` 在 SQLite 上是 no-op、InnoDB 的 next-key 锁、以及真并发下的同键竞态——
`add_grant` 撞唯一约束后那两条回读分支**由 monkeypatch 强行到位**
（`test_a_race_on_the_unique_key_answers_already` 两条），那是「代码本身对不对」的读数，
**不是**「两个管理员同时点保存会怎样」的读数；后者属整族排除的并发族。
「同一事务」的完整原子性更是**测了会测反**：`add_grant` 走
`session.begin_nested()`，而 pysqlite 只为 INSERT/UPDATE/DELETE 发隐式 `BEGIN`，**不给 `SAVEPOINT`
发**（2026-12-13 用裸 `sqlite3` 隔离量过：`SAVEPOINT` + `INSERT` + `RELEASE` 之后
`connection.in_transaction` 是 `False`，随后的 `rollback()` 是 no-op，那一行留在库里；
不带 savepoint 的同形序列 `in_transaction` 为 `True` 且回滚生效）。于是替身级**恰好看见反的结论**，
写进去就是给「grant 该活过派发失败」背书。那条断言挪到 `tests/test_api_acl_server.py`——
InnoDB 上 `RELEASE SAVEPOINT` 不提交外层事务，那才是这件事的真值所在处。

三族断言各自的存在理由：

1. **角色闸排在任何文档读之前**（`services/acl/grants.py` 口径四）。这条不是测文案，是测**次序**：
   一个非管理员拿一个**不存在**的 `document_id` 打进来，必须拿到 403 而不是 404。反过来（先读文档
   再判角色）就把「这篇文档存在吗」做成了越权者可探测的问题，而两种 403 的文案在实现上长得一样，
   只看状态码查不出来。
2. **四种 result 只有两种派发**（口径三）。`already` / `absent` 各断一次「作业数没变」**且**
   `job_id is None`——只断后者的话，一个「恒排作业」的实现照样交得出 `job_id`，而白跑一轮整文档
   重算正是它该被挡住的成本。
3. **`result` 与 `job_id` 是两个事实**。`already` 那一发仍有一条**既存的** pending 作业在场
   （前一次 `created` 排的），响应却回 `job_id=null`。把「队里有作业」读成「这次新建了作业」的
   实现，与正确实现在这里给得出同样的 `result`，只有把这两个字段并列断才分得开（口径二）。
"""

from __future__ import annotations

import itertools
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import String, cast, create_engine, func, insert, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
from documents_api_support import auth
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.core.errors import ConflictError, ValidationError
from kb.db.base import Base
from kb.db.models import AclGrant, IngestJob
from kb.db.models.acl import GRANT_REASON_MAX_LENGTH
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.db.models.enums import JobKind, JobStatus, PrincipalType, UserRole
from kb.main import create_app
from kb.services.acl import grants as grants_module
from kb.services.acl.guards import _NOT_GRANT_ADMIN_MESSAGE
from kb.services.acl.materialize import materialize_document_acl
from kb.services.acl.principals import AclTrigger

DEFAULT_REASON = "项目协作，2026Q1"
#: 软删文档用的时刻。naive UTC，与 `acl_materialize_support.CLOCK` 同一形状。
CLOCK = datetime(2026, 12, 13, 9, 8, 7, 654321)

#: `POST` / `DELETE` 的三格与 `GET` 的元素四格。写在这里而不是只靠 `test_api_docs.py` 与
#: `docs/api.md` 对拍：那边证的是「文档与代码同步」，这一处证的是「这次真写进库的那一行，
#: 端点有没有把它的 id 交回来」——`grant_id` 换成回显请求参数也能过那边。
CHANGE_KEYS = frozenset({"result", "grant_id", "job_id"})
ENTRY_KEYS = frozenset({"grant_id", "principal_type", "principal_ref", "reason"})

#: `acl_jobs()` 那条窄读的下标。按列取而不是取实体：`kind` / `status` 都是 `enum_column`，
#: 整实体读会在行加载期撞上枚举外的脏值（规矩 11）。别改回 `select(IngestJob)`。
JOB_ID, JOB_KIND, JOB_STATUS, JOB_KEY, JOB_PAYLOAD, JOB_DOCUMENT, JOB_VERSION = range(7)


def _as_id(value: int | None) -> int:
    """窄读回来的 id 列（主键与 `created_by` 在 ORM 实例上都标成 `int | None`）。直接
    `int(None)` 抛的是一句看不出是谁的 `TypeError`——这里判死并指名是「那行没落住」。"""
    if value is None:
        raise AssertionError("id 列为 NULL：那行没落住")
    return value


@dataclass(frozen=True, slots=True)
class World:
    """一次用例的世界。所有 id 在 seed 的 Session 关闭前取成标量——脏值用例会把行 expire，
    之后再碰 ORM 属性会重载整行，撞上枚举列的行加载期炸点（与本文件要造的那个形状恰好同源）。"""

    client: TestClient
    factory: sessionmaker[Session]
    tenant_id: int
    other_tenant_id: int
    admin_id: int
    root_id: int
    member_id: int
    auditor_id: int
    dept_admin_id: int
    stranger_id: int
    document_id: int
    #: 同租户、同库的另一篇文档。隔离键 `document_id` 那一半用它；`other_document_id` 是**跨租户**
    #: 那一篇，两者不能互换——拿跨租户那篇测「同租户的另一篇文档」会让 404 冒充成隔离生效。
    peer_document_id: int
    other_document_id: int
    subject_id: int
    dept_id: int
    label_id: int

    # ------------------------------------------------------------------ 三枚端点

    def add(
        self,
        *,
        as_user: int | None = None,
        document_id: object = None,
        **body: Any,
    ) -> Any:
        payload: dict[str, Any] = {
            "principal_type": "user",
            "principal_id": self.subject_id,
            "reason": DEFAULT_REASON,
        }
        payload.update(body)
        return self.add_raw(payload, as_user=as_user, document_id=document_id)

    def add_raw(
        self,
        payload: Mapping[str, Any],
        *,
        as_user: int | None = None,
        document_id: object = None,
    ) -> Any:
        """裸发一份请求体。补默认值的那条通路挡住「少一个字段」这类形状，所以要绕开它。"""
        return self.client.post(
            self._path(document_id), headers=self._who(as_user), json=dict(payload)
        )

    def revoke(
        self,
        grant_id: object,
        *,
        as_user: int | None = None,
        document_id: object = None,
    ) -> Any:
        return self.client.request(
            "DELETE",
            f"{self._path(document_id)}/{grant_id}",
            headers=self._who(as_user),
        )

    def read(self, *, as_user: int | None = None, document_id: object = None) -> Any:
        return self.client.get(self._path(document_id), headers=self._who(as_user))

    def _path(self, document_id: object = None) -> str:
        """**判 `is None` 而不是判真值**：越界坐标那组用例要发 `document_id=0`，
        `document_id or self.document_id` 会把 0 悄悄换成合法 id，于是一条本该 422 的请求变 200——
        假绿且红话看着像路径守卫写错了。`""` 同理（要走 `object` 签名，不然 py 层就拒了）。
        """
        return f"/v1/documents/{self.document_id if document_id is None else document_id}/acl"

    def _who(self, as_user: int | None) -> dict[str, str]:
        return auth(self.tenant_id, self.admin_id if as_user is None else as_user)

    def created(self, **body: Any) -> dict[str, Any]:
        """成功加一条并返回 `data`。让每条写用例不必重复「断 200 + 断 created」这两行样板。"""
        response = self.add(**body)
        assert response.status_code == 200, response.text
        data = dict(response.json()["data"])
        assert data["result"] == "created", data
        return data

    # ---------------------------------------------------------------------- 库面

    def grant_rows(self) -> list[tuple[int, str, str, str | None, int]]:
        """本租户的 `(id, principal_type, principal_ref, reason, created_by)`，按 id 升序。"""
        with self.factory() as session:
            return [
                (
                    _as_id(raw_id),
                    str(kind),
                    str(ref),
                    None if note is None else str(note),
                    _as_id(by),
                )
                for raw_id, kind, ref, note, by in session.execute(
                    select(
                        AclGrant.id,
                        cast(AclGrant.principal_type, String()),
                        AclGrant.principal_ref,
                        AclGrant.reason,
                        AclGrant.created_by,
                    )
                    .where(AclGrant.tenant_id == self.tenant_id)
                    .order_by(AclGrant.id)
                ).all()
            ]

    def acl_jobs(self) -> list[tuple[Any, ...]]:
        with self.factory() as session:
            return [
                tuple(row)
                for row in session.execute(
                    select(
                        IngestJob.id,
                        cast(IngestJob.kind, String()),
                        cast(IngestJob.status, String()),
                        IngestJob.dedupe_key,
                        IngestJob.payload,
                        IngestJob.document_id,
                        IngestJob.version_id,
                    )
                    .where(
                        IngestJob.tenant_id == self.tenant_id,
                        IngestJob.kind == JobKind.ACL_RECOMPUTE.value,
                    )
                    .order_by(IngestJob.id)
                ).all()
            ]

    def set_role(self, user_id: int, raw_role: str) -> None:
        """往 `user.role` 塞一个枚举外的值，造「DBA 手工补数」那一档。

        见 `_raw` 为什么必须裸 SQL。
        """
        self._raw('UPDATE "user" SET role = :value WHERE id = :id', value=raw_role, id=user_id)

    def poison_grant(self, grant_id: int, raw_type: str) -> None:
        """把一行的 `principal_type` 改成枚举外的值。绕 ORM 的理由同 `_raw`。"""
        self._raw(
            "UPDATE acl_grant SET principal_type = :value WHERE id = :id",
            value=raw_type,
            id=grant_id,
        )

    def soft_delete_document(self, document_id: int) -> None:
        self._raw("UPDATE document SET deleted_at = :at WHERE id = :id", at=CLOCK, id=document_id)

    def mark_departed(self, user_id: int) -> None:
        """给一个人填上 `left_at`（离职）。写侧看的是 `deleted_at`，不看这一列——见那条 pin 用例。"""
        self._raw('UPDATE "user" SET left_at = :at WHERE id = :id', at=CLOCK, id=user_id)

    def poison_grant_ref(self, grant_id: int, raw_ref: str) -> None:
        """把一行的 `principal_ref` 改成拼串函数认不出的形状（脏值来源同 `poison_grant`）。"""
        self._raw(
            "UPDATE acl_grant SET principal_ref = :value WHERE id = :id",
            value=raw_ref,
            id=grant_id,
        )

    def materialize(self, document_id: int | None = None) -> tuple[tuple[str, ...], int, int]:
        """把刚写进去的 grant 走一遍**读侧**，返回 `(主体串, 写入行, 删除行)`。

        这条通路是 2026-12-14 补的：写侧第一版把索引侧的复合串 `user:7` 落进了
        `acl_grant.principal_ref`，而读侧按列注释把它当**原始 id** 再拼一次，于是每轮重算必
        409、`document_acl` 一字不动。当时全部替身级用例只断「端点回什么」与「库里那一格是什么」
        ——两边都照着写侧的输出抄，所以**一起错而全绿**，是这一步真栈跑出来才红的。本文件此前
        不调 `materialize_document_acl`（见那条脏 ref 用例的自陈「本轮未证 materialize 那一半」），
        缺的正是这条往返。
        """
        with self.factory() as session:
            done = materialize_document_acl(
                session,
                tenant_id=self.tenant_id,
                document_id=self.document_id if document_id is None else document_id,
                now=CLOCK,
            )
            session.commit()
            return done.principals, done.rows_written, done.rows_deleted

    def _raw(self, statement: str, **binds: Any) -> None:
        """**必须走裸 SQL**：`enum_column` 的绑定处理会先把枚举外的值拒掉（`LookupError`），
        而脏行本来就只从绕过 ORM 的那两条路进来
        （同 `tests/acl_materialize_support.plant_acl_row`）。
        SQLite 侧枚举列没有 CHECK（`create_constraint` 默认假），所以写得进去。
        """
        with self.factory() as session:
            session.execute(text(statement), binds)
            session.commit()


@contextmanager
def build_world(
    tmp_path: Path, *, settings_kwargs: Mapping[str, Any] | None = None
) -> Iterator[World]:
    """装配一个只开了数据库的应用：三枚授权端点不碰索引、不碰对象存储、不碰模型。

    这一点本身就是口径——**授权写端不该需要 embedding 凭据**。`create_app` 的七个上游缝全按
    「没注入 = 用真默认实现」读，而默认实现要到请求期才构造，所以这里不注入任何东西也不会
    在装配期碰凭据（`tests/test_api_search.py` 钉的是同一件事的检索侧）。

    `raise_server_exceptions=False`：本文件有一条用例走的就是「我方 bug ⇒ 生产侧 500 信封」
    （`test_a_dispatch_failure_surfaces_as_500_not_a_silent_200`），默认值 `True`
    会把异常抛回测试里，
    量不到生产形状（同 `tests/test_app.py:107` 的取舍）。顺带让其余用例的红话是状态码与信封，
    而不是线程池 traceback。
    """
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'acl.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as session:
        tenant = f.make_tenant(session, "acme")
        other = f.make_tenant(session, "globex")
        kb = f.make_kb(session, tenant, "hr")
        other_kb = f.make_kb(session, other, "ops")
        finance = f.make_department(session, tenant, 7, "财务部")
        admin = f.make_user(session, tenant, "admin", role=UserRole.KB_ADMIN)
        root = f.make_user(session, tenant, "root", role=UserRole.SUPER_ADMIN)
        member = f.make_user(session, tenant, "member", primary_dept_id=finance.id)
        auditor = f.make_user(session, tenant, "auditor", role=UserRole.AUDITOR)
        dept_admin = f.make_user(session, tenant, "deptadmin", role=UserRole.DEPT_ADMIN)
        subject = f.make_user(session, tenant, "carol", primary_dept_id=finance.id)
        stranger = f.make_user(session, other, "stranger", role=UserRole.KB_ADMIN)
        document = f.make_document(session, tenant, kb, title="差旅报销制度")
        peer_document = f.make_document(session, tenant, kb, title="考勤制度")
        other_document = f.make_document(session, other, other_kb, title="竞业协议")
        label = f.make_label(session, tenant, "finance")
        session.flush()
        seeded: dict[str, int] = {
            "tenant_id": int(tenant.id),
            "other_tenant_id": int(other.id),
            "admin_id": int(admin.id),
            "root_id": int(root.id),
            "member_id": int(member.id),
            "auditor_id": int(auditor.id),
            "dept_admin_id": int(dept_admin.id),
            "stranger_id": int(stranger.id),
            "document_id": int(document.id),
            "peer_document_id": int(peer_document.id),
            "other_document_id": int(other_document.id),
            "subject_id": int(subject.id),
            "dept_id": int(finance.id),
            "label_id": int(label.id),
        }
        session.commit()

    settings = Settings(
        _env_file=None, identity_source="trusted_headers", **(settings_kwargs or {})
    )
    client = TestClient(
        create_app(settings, session_factory=factory), raise_server_exceptions=False
    )
    try:
        yield World(client=client, factory=factory, **seeded)
    finally:
        engine.dispose()


def code_of(response: Any) -> str:
    return str(response.json()["error"]["code"])


def message_of(response: Any) -> str:
    return str(response.json()["error"]["message"])


def data_of(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    assert response.json()["success"] is True
    return dict(response.json()["data"])


# ------------------------------------------------------------------------ 角色闸


@pytest.mark.parametrize("role", ["member", "auditor", "dept_admin"], ids=lambda v: v)
def test_non_admins_cannot_touch_any_of_the_three(tmp_path: Path, role: str) -> None:
    """三种角色在**三枚端点上都是 403**，且同一句话。

    逐枚端点跑而不是只跑 `POST`：闸写在服务层三个入口的第一行，漏一处就是「GET 把授权账面发给
    普通成员」——那与 `whoami` 只给计数、`/v1/search` 不外发 `principals` 两处克制作废的是同一件事。
    `auditor` 的既有语义是「读审计」，从没承诺过读授权账面；`dept_admin` 见 `rules/acl.md` 的
    未收口项（放行它等于把它升成全局管理员，那是扩权）。

    末尾那发**管理员正对照**是承重的，不是样板：三条 403 若来自「身份层根本没接上」或「URL 拼错
    被路由成 404 再被别处折成 403」，前面的断言全绿。同一个夹具里管理员拿到 200 才说明这三枚端点
    是**通**的，403 是闸给的。排在零账断言之后是因为它自己会写一行。
    """
    with build_world(tmp_path) as world:
        caller = getattr(world, f"{role}_id")
        responses = [
            world.read(as_user=caller),
            world.add(as_user=caller),
            world.revoke(1, as_user=caller),
        ]

        assert [r.status_code for r in responses] == [403, 403, 403]
        assert {code_of(r) for r in responses} == {"permission_denied"}
        assert {message_of(r) for r in responses} == {_NOT_GRANT_ADMIN_MESSAGE}
        assert world.grant_rows() == []
        assert world.acl_jobs() == []

        assert world.read().status_code == 200
        assert world.created()["grant_id"] is not None
        assert len(world.grant_rows()) == 1


def test_the_gate_answers_before_the_document_exists(tmp_path: Path) -> None:
    """**次序**用例：非管理员 + 一个不存在的 `document_id` → 403，不是 404。

    这是「角色闸排在任何文档读之前」唯一可观测的形状。判反（先读文档再判角色）给出的也是 403
    与同一句文案，但 404 那一发已经存在了——先按 id 探测、再挑真管理员下手。正对照是
    **管理员拿同一个 id 打得到 404**，两种下场并列才说明分界在闸而不在文档。
    """
    with build_world(tmp_path) as world:
        missing = 4_000_000_009
        forbidden = world.add(as_user=world.member_id, document_id=missing)
        absent = world.add(document_id=missing)

        assert forbidden.status_code == 403
        assert absent.status_code == 404
        assert code_of(absent) == "not_found"


def test_both_admin_roles_pass_and_the_audit_subject_is_the_caller(tmp_path: Path) -> None:
    """`kb_admin` 与 `super_admin` 都放行，且 `created_by` 取的是**调用者本人**。

    后半句挡的是「顺手把归属写成文档 owner 或某个常量」——那张表存在的理由就是「半年后谁给的
    这条权」有答案，而请求体里没有操作人字段（归属字段可自报 = 审计主体可伪造）。
    """
    with build_world(tmp_path) as world:
        first = world.created()
        second = world.created(
            as_user=world.root_id, principal_type="department", principal_id=world.dept_id
        )

        rows = world.grant_rows()
        assert [row[1] for row in rows] == ["user", "department"]
        assert [row[4] for row in rows] == [world.admin_id, world.root_id]
        assert int(first["grant_id"]) != int(second["grant_id"])


def test_a_corrupt_role_column_is_403_not_500(tmp_path: Path) -> None:
    """`user.role` 里躺着枚举外的值 → 可归因的 403，不是用户侧 500。

    这是全仓第一次读 `user.role`，`guards.py` 那条「窄列 + `cast(..., String())`」的判据
    （规矩 11）在这里第一次有对外证据：整实体读会抛裸 `LookupError`，而 `core/errors.py` 只映射
    `AppError` ⇒ 一个 DBA 手工塞的值变成用户侧 500，且指向「服务内部错误」这条死路。
    正对照：同一个人改回合法角色后拿得到 200。脏值不进响应——它来自库，不是客户端能改的参数。
    """
    with build_world(tmp_path) as world:
        world.set_role(world.admin_id, "overlord")
        poisoned = world.add()
        world.set_role(world.admin_id, UserRole.KB_ADMIN.value)
        recovered = world.add()

        assert poisoned.status_code == 403
        assert message_of(poisoned) == _NOT_GRANT_ADMIN_MESSAGE
        assert "overlord" not in poisoned.text
        assert recovered.status_code == 200, recovered.text


def test_missing_identity_is_401_and_an_outsider_keeps_the_identity_sentence(
    tmp_path: Path,
) -> None:
    """缺头 401，跨租户的人 403 **且是身份层那句**。

    角色闸那句与身份层那句**刻意不同**（本轮据此把 `docs/api.md` 的说法改准了）：闸内部的三种
    reason 同句，为的是「租户内的角色分布」不可枚举；而「你是不是本租户的人」由身份层先答，那是
    另一层事实，合成一句就让运维分不清「该加人」还是「该改角色」。
    """
    with build_world(tmp_path) as world:
        anonymous = world.client.post(f"/v1/documents/{world.document_id}/acl", json={})
        cross_tenant = world.add(as_user=world.stranger_id)

        assert anonymous.status_code == 401
        assert code_of(anonymous) == "unauthorized"
        assert code_of(cross_tenant) == "permission_denied"
        assert message_of(cross_tenant) == "用户不存在或不属于当前租户"
        assert message_of(cross_tenant) != _NOT_GRANT_ADMIN_MESSAGE
        assert world.grant_rows() == []


# -------------------------------------------------------------- created / already


def test_adding_a_grant_writes_the_row_and_queues_a_recompute(tmp_path: Path) -> None:
    """成功那一发的**全部**库面账目：一行 grant + 一条 pending 作业，逐列对字。

    作业那边钉五件事：`kind` 是 `acl_recompute`、`status` 是 `pending`（写侧不许顺手把作业跑掉）、
    `version_id` 为 `None`（`dispatch.py` 口径：ACL 作用域是文档，带 version 会把 EMBED 的
    「一版一条」坐标语义混进来，而「只刷这一版」恰是滞留的形状）、`payload` 只有 `trigger` 一格
    （快照记的是排队那一刻的意图）、幂等键四段（`batch` 段是**可复算的** `grant:{id}` 而不是
    uuid——uuid 会让每次重放多排一条作业，而键只由整数 id / 枚举 value 拼才满足规矩 14）。
    """
    with build_world(tmp_path) as world:
        data = world.created()

        assert set(data) == CHANGE_KEYS
        grant_id = int(data["grant_id"])
        assert world.grant_rows() == [
            (grant_id, "user", str(world.subject_id), DEFAULT_REASON, world.admin_id)
        ]
        jobs = world.acl_jobs()
        assert len(jobs) == 1
        job = jobs[0]
        assert int(job[JOB_ID]) == int(data["job_id"])
        assert job[JOB_KIND] == JobKind.ACL_RECOMPUTE.value
        assert job[JOB_STATUS] == JobStatus.PENDING.value
        assert job[JOB_KEY] == (
            f"acl_recompute:{AclTrigger.GRANT_ADDED.value}:{world.document_id}:grant:{grant_id}"
        )
        assert job[JOB_PAYLOAD] == {"trigger": AclTrigger.GRANT_ADDED.value}
        assert int(job[JOB_DOCUMENT]) == world.document_id
        assert job[JOB_VERSION] is None


def test_replaying_the_same_grant_writes_nothing_and_queues_nothing(tmp_path: Path) -> None:
    """同键重放 → `already`。这一条同时钉三件事，缺任何一个都还有静默通路。

    **一、既不写行也不排新作业**（口径三：零写入还排作业 = 让 worker 白跑一轮整文档重算）。
    **二、回的是既有那行的 id** 而不是 `None`——否则调用方要撤它还得先 GET 一次再猜是哪条。
    **三、队里那条既存作业仍在**而 `job_id` 为 `null`：把「队里有作业」读成「这次排了一条」的
    实现，`result` 与响应码都给得一模一样，只有把这两个字段并列断才分得开（口径二）。
    """
    with build_world(tmp_path) as world:
        first = world.created()
        pending = world.acl_jobs()

        again = data_of(world.add())

        assert again == {"result": "already", "grant_id": first["grant_id"], "job_id": None}
        assert len(world.grant_rows()) == 1
        assert world.acl_jobs() == pending


def test_a_dispatch_failure_surfaces_as_500_not_a_silent_200(tmp_path: Path) -> None:
    """派发炸了 ⇒ 500 + 通用信封，而不是「200 且没人重算」。

    这条**只断响应**，刻意不断「grant 行跟着回滚」——那半句在 SQLite 上会测反，机制与读数写在
    文件开头。它挡的是另一个更要命的变异：有人在 `add_grant` 里把派发包进 `try/except` 吞掉。
    那样 `acl_grant` 落了、`ACL_RECOMPUTE` 没排，响应仍是 200 `created`——`acl_grant` 是真相、
    `document_acl` 是投影，那一格空着且零报错，正是 `rules/acl.md` 定案 4 点名的形状。从响应侧看，
    那个变异把 500 变成 200，这条立刻红；从表侧看它恒绿（因为表里确实该有那一行）。

    异常原样越过端点后由 `get_session` 回滚 + `register_error_handlers` 收尾（规矩 21：派发失败是
    我方 bug，不是客户端能改的形状——给它一个 4xx 会把运维支到「让调用方重试」的死路上）。
    异常原文 `派发层炸了` 不进响应体，这是 `rules/http-entry.md` 那条「未知异常统一 internal_error，
    不泄漏内部结构」在本组端点上的落地。
    """

    def boom(*args: Any, **kwargs: Any) -> None:
        del args, kwargs
        raise RuntimeError("派发层炸了")

    with build_world(tmp_path) as world:
        original = grants_module.dispatch_acl_change
        grants_module.dispatch_acl_change = boom
        try:
            response = world.add()
        finally:
            grants_module.dispatch_acl_change = original

        assert response.status_code == 500
        assert code_of(response) == "internal_error"
        assert "派发层炸了" not in response.text
        assert response.json()["data"] is None


# ------------------------------------------------------------- revoked / absent


def test_revoking_deletes_the_row_and_queues_the_revoked_recompute(tmp_path: Path) -> None:
    """撤成功：行真删了（**不是**留个墓碑）、作业排的是 `GRANT_REVOKED`。

    键的 trigger 段与加的那一发不同，所以同一条 grant 的「加」与「撤」是两个键、两条作业
    （`recompute.dedupe_key` 把 trigger 拼在 batch 之前，批次段仍是同一个 `grant:{id}`）。
    """
    with build_world(tmp_path) as world:
        created = world.created()
        grant_id = int(created["grant_id"])

        data = data_of(world.revoke(grant_id))

        assert set(data) == CHANGE_KEYS
        assert data["result"] == "revoked"
        assert data["grant_id"] == grant_id
        assert world.grant_rows() == []
        added, revoked = world.acl_jobs()
        assert int(revoked[JOB_ID]) == int(data["job_id"])
        assert revoked[JOB_KEY] == (
            f"acl_recompute:{AclTrigger.GRANT_REVOKED.value}:{world.document_id}:grant:{grant_id}"
        )
        assert revoked[JOB_PAYLOAD] == {"trigger": AclTrigger.GRANT_REVOKED.value}
        assert revoked[JOB_STATUS] == JobStatus.PENDING.value
        assert revoked[JOB_VERSION] is None
        assert added[JOB_KEY] != revoked[JOB_KEY]


def test_revoking_twice_is_absent_and_free(tmp_path: Path) -> None:
    """第二次撤 → `absent` + 两个 None，且不追加作业。

    「撤不存在的行是 200」是这里的主要用途（一次网络重试、跑第二遍的收权脚本、通讯录回调重放），
    回 404 会让调用方专门接一个错误分支，而它真正想知道的只是「现在他没权限了」。
    """
    with build_world(tmp_path) as world:
        grant_id = int(world.created()["grant_id"])
        first = data_of(world.revoke(grant_id))
        jobs = world.acl_jobs()

        again = data_of(world.revoke(grant_id))

        assert first["result"] == "revoked"
        assert again == {"result": "absent", "grant_id": None, "job_id": None}
        assert world.acl_jobs() == jobs


def test_a_grant_id_from_another_document_reads_as_absent(tmp_path: Path) -> None:
    """别的文档的 grant id → 同样 `absent`，且**那一行没被撤掉**。

    删除谓词带 `document_id`，所以那行确实存在却没被这次请求动过。回 404 就把「别人文档的
    grant id」做成了可探测的差值；回 403 更糟——那在告诉调用方「这个 id 是真的，只是不属于你」。

    那篇「另一文档」**必须同租户**（`peer_document_id`）：换成跨租户那篇，端点在 `_read_document`
    就以 404 掉了，`absent` 那句永远到不了，用例绿着却什么也没钉。
    """
    with build_world(tmp_path) as world:
        other = world.created(document_id=world.peer_document_id)
        grant_id = int(other["grant_id"])

        data = data_of(world.revoke(grant_id, document_id=world.document_id))

        assert data == {"result": "absent", "grant_id": None, "job_id": None}
        assert [row[0] for row in world.grant_rows()] == [grant_id]
        assert len(world.acl_jobs()) == 1  # 只有 created 那一发排的


def test_the_read_delete_loop_closes_on_http_ids(tmp_path: Path) -> None:
    """GET 给出的 `grant_id` 直接喂给 DELETE 就能撤掉——**闭环在 HTTP 面做得动**。

    这条看着像 `test_revoking_...` 的重复，其实不是：那里用的 id 来自 `POST` 的响应，而 GET 是
    唯一一个「管理员只看账面就能决定撤哪条」的入口。同时钉 `list_grants` 的 `order_by(id)`：
    同一份未变的库两次读必须给同一串，否则「编号 N 读不懂」那句 409 会随请求漂移。
    """
    with build_world(tmp_path) as world:
        user_grant = int(world.created()["grant_id"])
        dept_grant = int(
            world.created(principal_type="department", principal_id=world.dept_id)["grant_id"]
        )

        listed = data_of(world.read())["grants"]
        assert [entry["grant_id"] for entry in listed] == [user_grant, dept_grant]
        assert {frozenset(entry) for entry in listed} == {ENTRY_KEYS}
        assert [entry["principal_ref"] for entry in listed] == [
            str(world.subject_id),
            str(world.dept_id),
        ]
        assert [entry["reason"] for entry in listed] == [DEFAULT_REASON, DEFAULT_REASON]

        for entry in listed:
            assert data_of(world.revoke(entry["grant_id"]))["result"] == "revoked"
        assert data_of(world.read())["grants"] == []


def test_zero_grants_is_an_empty_array_not_a_404(tmp_path: Path) -> None:
    """一篇有文档、没授权的账面是 200 + `[]`。

    404 留给「这个坐标不属于你」。区分这两件事的意义在收权脚本上：跑到一半拿到 404 时它该停下
    来查坐标，而不是把「还没有人被他授权过」当成文档不见了。
    """
    with build_world(tmp_path) as world:
        assert data_of(world.read()) == {"grants": []}


# ------------------------------------------------------------------ 主体与理由


def test_everyone_is_a_visibility_level_not_a_grant(tmp_path: Path) -> None:
    """`everyone` 是合法枚举值但本端点拒写 → 422。

    不在 pydantic 里挡而在服务层挡是刻意的（`api/acl.py` 的 docstring）：两处各写一份判据迟早
    分叉，而 P7 通讯录那条通路不走 pydantic。开这一格会让「全员可见」有两个写法，管理员会看到
    一条「撤掉了但文档还是公开」的授权，无从解释。
    """
    with build_world(tmp_path) as world:
        response = world.add(principal_type="everyone", principal_id=1)

        assert response.status_code == 422
        assert code_of(response) == "validation_failed"
        assert world.grant_rows() == []


def test_a_subject_row_that_is_gone_is_422_not_409(tmp_path: Path) -> None:
    """主体不存在 / 跨租户 / 已软删 → 422（客户端改参数即可），三档主体各一发。

    不是 409：409 那一族留给「库里现在是什么」，而这里坏的是**这次填的坐标**。
    跨租户那一档（`stranger`）尤其要挡——`_writable_subject` 的谓词带 `tenant_id`，漏掉它就是
    「A 租户的文档授权给 B 租户的人」，而那一行看起来完全合法却永远召不回（规矩 14）。
    """
    with build_world(tmp_path) as world:
        never = world.add(principal_type="user", principal_id=4_000_000_011)
        foreign = world.add(principal_type="user", principal_id=world.stranger_id)
        gone_dept = world.add(principal_type="department", principal_id=4_000_000_012)
        gone_label = world.add(principal_type="label", principal_id=4_000_000_013)

        assert [r.status_code for r in (never, foreign, gone_dept, gone_label)] == [422] * 4
        assert {code_of(r) for r in (never, foreign, gone_dept, gone_label)} == {
            "validation_failed"
        }
        assert world.grant_rows() == []
        assert world.acl_jobs() == []


def test_a_departed_user_can_still_be_granted_today(tmp_path: Path) -> None:
    """**钉现状，不是主张它对**：已离职（`left_at` 非空）的人照样能被授权 → 200 `created`。

    写侧只查 `deleted_at IS NULL`，不查 `status` / `left_at`。这不是漏写：查询侧已经 fail-closed
    （`services/retrieval/principals.py:_load_user` 对 `left_at` 非空、`status` 为 `disabled` /
    `left`、以及枚举外的 status 一律 403），所以这一行**今天召不回任何东西**——不是越权，是一条
    暂时不生效的授权。真正要认的代价是另一面：这个人日后**复职**（`status` 改回 `active` 且清掉
    `left_at`）时，那行凭空生效，而当初批它的那位管理员多半已经忘了。

    为什么不在步尾改掉它：拒掉离职主体等于给写侧加第三条判据（软删 / 离职 / 停用），而它与
    查询侧那条 fail-closed 是**两份**必须逐字同源的裁决，抄两份正是 `guards.py` 开头那段
    「两处判据迟早分叉」点名的形状。正确处置是把「离职」这条并进查询侧那份判据再谈，
    已写进 `.claude/rules/acl.md` 的未收口项（属 P7 通讯录同步那一轮：离职事件本来就在那边）。

    同一发重放回 `already` 是这里唯一的正对照：它说明那一行**真的落了账**（不是被静默丢弃后
    假装成功），而「丢弃但回 200」正是这一族最该被钉住的形状。
    """
    with build_world(tmp_path) as world:
        world.mark_departed(world.subject_id)
        departed = world.created()
        assert int(departed["grant_id"]) > 0
        assert world.grant_rows()[0][2] == str(world.subject_id)
        assert len(world.acl_jobs()) == 1

        again = data_of(world.add())
        assert again["result"] == "already"
        assert len(world.acl_jobs()) == 1


def test_a_label_nobody_holds_yet_is_accepted(tmp_path: Path) -> None:
    """**不做**「标签至少一人持有」检查：标签是先建后打标的，硬拒会挡掉正常顺序。

    代价写在 `docs/api.md`：一条暂时无人持有的授权看起来成功而暂时无效。这条用例是那个决定的
    钉子——将来有人「顺手补上持有者检查」时它会红，逼他先读那段取舍。
    """
    with build_world(tmp_path) as world:
        data = world.created(principal_type="label", principal_id=world.label_id)

        assert data["grant_id"] is not None
        assert world.grant_rows()[0][2] == str(world.label_id)


def test_reason_bounds_are_enforced_by_two_gates_that_agree(tmp_path: Path) -> None:
    """`reason` 的两道闸（pydantic 的 `max_length` 与服务层的 `_checked_reason`）读同一个常量。

    三种非法下场分两批：空串与超长由 **pydantic** 挡（不进服务层），纯空白由**服务层**挡
    （`min_length=1` 放得过一个空格，`strip()` 后为空才拒）。缺后者就是「一句空白理由能落进
    那张为了『半年后为什么他能看』而存在的表」。上界传 `GRANT_REASON_MAX_LENGTH + 1` 而不是抄
    字面值——列宽改了而文档没改，这里红得比抄数字准。落库的是 strip 后的串，所以边界那一发
    断的是等长而不是「包含」。
    """
    with build_world(tmp_path) as world:
        empty = world.add(reason="")
        whitespace = world.add(reason="   ")
        overlong = world.add(reason="字" * (GRANT_REASON_MAX_LENGTH + 1))
        boundary = world.created(reason="字" * GRANT_REASON_MAX_LENGTH)

        assert [r.status_code for r in (empty, whitespace, overlong)] == [422, 422, 422]
        assert int(boundary["grant_id"]) > 0
        assert world.grant_rows()[0][3] == "字" * GRANT_REASON_MAX_LENGTH


def test_the_service_layer_reason_gate_runs_without_pydantic(tmp_path: Path) -> None:
    """上一用例的超长那一发由 pydantic 挡，所以**服务层那道上界在 HTTP 通路上结构上到不了**。

    它不是装饰：P7 通讯录回调与运维脚本都不过 `Body(max_length=…)`，那条通路一旦把超长串塞进来，
    MySQL 侧是 1406（`Data too long`）→ 裸异常 → 500，而列宽本身在真库上还会连带截不截的歧义。
    所以这里**绕开端点**直接调 `add_grant`，要两件事：报的是 `ValidationError`（422 那一族，
    不是 500 那一族），且**守卫排在插入之前**。

    「排在之前」这句靠的是**同一个未提交的 Session 里回读计数**（下面那发 SELECT）：文件末尾的
    `world.grant_rows()` 另开一个 Session，看不见未提交的行——只断它的话，「先插后抛、退出时
    被 `with factory()` 回滚掉」那种实现照样绿，而那是「回滚兜住了一切」的假绿，不是次序的证据。
    这条也是「两道闸读同一个常量」的下半句：常量换了，这一发跟着变。
    """
    with build_world(tmp_path) as world:
        with world.factory() as session:
            with pytest.raises(ValidationError):
                grants_module.add_grant(
                    session,
                    tenant_id=world.tenant_id,
                    operator_id=world.admin_id,
                    document_id=world.document_id,
                    principal_type=PrincipalType.USER,
                    principal_id=world.subject_id,
                    reason="字" * (GRANT_REASON_MAX_LENGTH + 1),
                )
            assert session.scalar(select(func.count()).select_from(AclGrant)) == 0
        assert world.grant_rows() == []
        assert world.acl_jobs() == []


@pytest.mark.parametrize("field", ["document_id", "principal_id"])
def test_an_out_of_range_id_is_422_at_the_service_layer_too(tmp_path: Path, field: str) -> None:
    """`positive_id` 的上界不住 pydantic，住服务层——这条钉的就是「绕开端点也挡得住」。

    形状在 `rules/http-entry.md` 的步 E 一节量过：越界整数**不是** 404 也不是 1406，而是在
    SQLite 绑定参数期抛 `OverflowError`（从 `cursor.execute`），不在 `AppError` 映射表里
    ⇒ 用户侧 500。`api/acl.py` 的 `le=` 挡的是这次请求，挡不住 P7 回调与运维脚本直调，
    所以 `guards.positive_id` 自己带一条 `> BIGINT_SIGNED_MAX`。

    断的是异常**类型**而不是状态码：这一发不经 HTTP，能观测的只有「报的是 422 那一族还是驱动层
    那个裸异常」。两档各钉一个入口——`document_id` 在角色闸之后第一次 SELECT 之前，
    `principal_id` 在主体存在性那次 SELECT 之前；越界的值若真进了绑定参数就会是 `OverflowError`。

    参数化而不是循环调用：`build_world` 按 `tmp_path` 建**文件**库，同一个 `tmp_path` 建第二次会
    在 seed 时撞 `uq_tenant_slug`——那是一场与判据无关的自身干扰（2026-12-13 首跑就是这么红的）。
    """
    with build_world(tmp_path) as world:
        kwargs: dict[str, Any] = {
            "tenant_id": world.tenant_id,
            "operator_id": world.admin_id,
            "document_id": world.document_id,
            "principal_type": PrincipalType.USER,
            "principal_id": world.subject_id,
            "reason": DEFAULT_REASON,
        }
        kwargs[field] = BIGINT_SIGNED_MAX + 1
        with pytest.raises(ValidationError), world.factory() as session:
            grants_module.add_grant(session, **kwargs)
        assert world.grant_rows() == []
        assert world.acl_jobs() == []


# ------------------------------------------------------------------ 竞态那一支
#
# `add_grant` 撞唯一约束后「回读再判」的两条分支在替身级**结构上到不了**：SQLite 上
# `FOR UPDATE` 是 no-op，而同 Session 的预检看得见已提交的行，于是永远走 `already` 那条普通支。
# 下面两条用 monkeypatch 让预检**第一次**撒谎，造出「预检没看见、INSERT 撞约束」的形状。
# 这**不是**并发证明——真库上两个管理员同键竞态属用户 2026-12-13 裁决排除的并发族（整族未跑，
# 见 `tests/test_api_acl_server.py` 的模块 docstring）。这两条证的只是那两段代码本身：
# 一段是「撞的确实是 `uq_acl_grant_document_principal` ⇒ 说成幂等成功」，另一段是
# 「回读仍为空 ⇒ 撞的是别的约束，原样上抛」，缺后者就会把「我们插不进去的别的理由」粉成 `already`。


def test_a_race_on_the_unique_key_answers_already(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """预检漏看的行由 `IntegrityError` 兜住，回读拿到它 → `already` 且不重排作业。"""
    with build_world(tmp_path) as world:
        first = int(world.created()["grant_id"])
        jobs = world.acl_jobs()
        real = grants_module._find_grant
        seen = itertools.count()

        def blind_once(session: Session, **kwargs: Any) -> int | None:
            # 第一次瞎（模拟并发者刚插完而我方锁定读没挡住），第二次老实读——正是 except 分支的语义。
            if next(seen) == 0:
                return None
            return real(session, **kwargs)

        monkeypatch.setattr(grants_module, "_find_grant", blind_once)
        again = data_of(world.add())

        assert again == {"result": "already", "grant_id": first, "job_id": None}
        assert [row[0] for row in world.grant_rows()] == [first]
        assert world.acl_jobs() == jobs


def test_an_integrity_error_from_another_constraint_is_not_a_fake_already(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """回读仍为空 ⇒ 撞的是**别的**约束，原样上抛换 500，不回 `already`。

    这里把预检两次都改成瞎的，于是 except 分支的 `raced is None` 那一支到位。它挡的变异是
    「把 `raise` 写成 `return GrantChange(ALREADY, None, None)`」——那种写法给客户端一个 200，
    而库里其实什么都没写，是规矩 10 那一族最坏的一种（留痕被顶替成成功）。
    """
    with build_world(tmp_path) as world:
        world.created()

        def blind_always(session: Session, **kwargs: Any) -> int | None:
            return None  # 两次都瞎：except 分支的回读落空，`raced is None` 那一支到位

        monkeypatch.setattr(grants_module, "_find_grant", blind_always)
        response = world.add()

        assert response.status_code == 500, response.text
        assert code_of(response) == "internal_error"
        assert len(world.grant_rows()) == 1  # 失败那一发没留下第二行
        assert len(world.acl_jobs()) == 1  # 也没排新作业


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("principal_id", True),
        ("principal_id", "7"),
        ("principal_id", 0),
        ("principal_id", 2**64),
        ("principal_type", "robot"),
        ("principal_type", 7),
        ("reason", 7),
    ],
    ids=["bool", "str", "zero", "overflow", "unknown_type", "int_type", "int_reason"],
)
def test_body_shapes_are_422_without_touching_the_table(
    tmp_path: Path, field: str, value: Any
) -> None:
    """形状全部在 pydantic 挡掉，且一行都不落。

    `strict=True` 是承重的：宽松模式把 `true` 静默折成 `1`、把 `"7"` 折成 `7`，于是「布尔顶替库
    id」这条通路要到服务层才发现（`api/fields.py` 同一处实测）。上界挡的是越界整数在 SQLite
    绑定参数期的 `OverflowError`（我方 500，见 `rules/http-entry.md` 的 `BIGINT_SIGNED_MAX` 一节）。
    `principal_type` 那一档认不出的串由 FastAPI 的枚举取值挡——它与服务层拒的 `everyone` 是
    两种形状（「拼错」与「拼对但不该走这条路」），后者另有用例。
    """
    with build_world(tmp_path) as world:
        response = world.add(**{field: value})

        assert response.status_code == 422
        assert code_of(response) == "validation_failed"
        assert world.grant_rows() == []


def test_a_missing_field_is_422(tmp_path: Path) -> None:
    """三个必填字段少任何一个都是 422。与「传了 null」是两种形状，各钉一次。"""
    with build_world(tmp_path) as world:
        bodies: list[Mapping[str, Any]] = [
            {"principal_type": "user", "principal_id": 1},
            {"principal_type": "user", "reason": DEFAULT_REASON},
            {"principal_id": 1, "reason": DEFAULT_REASON},
            {"principal_type": "user", "principal_id": 1, "reason": None},
        ]
        responses = [world.add_raw(body) for body in bodies]

        assert [r.status_code for r in responses] == [422] * len(bodies)
        assert world.grant_rows() == []


@pytest.mark.parametrize(
    "coordinate", [0, -1, 2**70, "abc"], ids=["zero", "negative", "overflow", "text"]
)
def test_path_coordinates_are_422_not_500(tmp_path: Path, coordinate: object) -> None:
    """路径参数四档越界都是 422，其中 `2**70` 那一条挡的是**我方 500**。

    上界的理由不是「客户端笔误该拒」（那是下界），而是实测：`2**70` 在 SQLite 绑定参数期抛
    `OverflowError`，不在 `AppError` 映射表里 ⇒ 用户侧 500。三枚端点共用同一条别名
    （`DocumentIdPath` / `GrantIdPath`），所以三枚各跑一发。**不带 `strict=True`**——路径值永远是
    字符串，复用请求体那个整数形状会恒 422（2026-12-13 实测，见 `api/acl.py` docstring 第四条）。
    """
    with build_world(tmp_path) as world:
        got = world.read(document_id=coordinate)
        added = world.add(document_id=coordinate)
        removed = world.revoke(7, document_id=coordinate)

        assert [r.status_code for r in (got, added, removed)] == [422, 422, 422]


def test_a_foreign_missing_and_soft_deleted_document_are_one_sentence(tmp_path: Path) -> None:
    """跨租户、真不存在、已软删三种坐标 → 逐字同句的 404。

    软删那一档单独造：`_read_document` 的谓词带 `deleted_at IS NULL`，放过它就等于给已删文档继续
    挂新授权（下一轮重算还会把它算进生效集）。三发响应体逐字相同就是这条断言的全部内容——
    分开发红话看不出「我们泄露了哪一列」。`detail` 里那些 id 只进日志，不进 HTTP 体。
    """
    with build_world(tmp_path) as world:
        foreign = world.add(document_id=world.other_document_id, as_user=world.root_id)
        never = world.add(document_id=4_000_000_021)
        world.soft_delete_document(world.document_id)
        deleted = world.add()

        assert [r.status_code for r in (foreign, never, deleted)] == [404, 404, 404]
        assert {code_of(r) for r in (foreign, never, deleted)} == {"not_found"}
        assert {message_of(r) for r in (foreign, never, deleted)} == {"文档不存在"}
        assert "detail" not in foreign.json()["error"]
        assert world.grant_rows() == []


# ------------------------------------------------------------------ 脏行那一族


def test_a_dirty_principal_type_blocks_the_list_but_not_the_revocation(
    tmp_path: Path,
) -> None:
    """一行读不懂 ⇒ **整列 409**，而同一行照样 `DELETE` 得掉。

    读写两侧方向**刻意相反**，这是本文件最承重的一条：

    - GET 报错而不是跳过那一条——跳过给管理员一份**看起来完整**的账面，他照着删完还以为收干净了，
      而脏行仍在 `acl_grant` 里继续参与物化（`rules/acl.md` 定案 4 那一族）。
    - `message` 里带 `grant_id` 而不带表名、不带脏值。带 id 是因为那是他唯一拿得到的坐标
      （列表整体 409，眼里没有「第几条」）；不带表名是把 schema 留在服务端
      （`rules/http-entry.md` 的「内部标识只进 `detail`」）；不带脏值是因为那来自库。
    - 写侧不读那一列：`revoke_grant` 只 `select(AclGrant.id)` 再批量 DELETE。若写侧也读，
      **一条脏授权就永远撤不掉**——而 GET 恰好告诉他「去撤掉它」。

    正对照：同文档那条干净行在 409 之前已经写进去了；撤掉脏行后列表恢复 200 且只剩干净那条。
    """
    with build_world(tmp_path) as world:
        clean = int(world.created()["grant_id"])
        dirty = int(
            world.created(principal_type="department", principal_id=world.dept_id)["grant_id"]
        )
        world.poison_grant(dirty, "robot")

        failed = world.read()

        assert failed.status_code == 409
        assert code_of(failed) == "conflict"
        assert str(dirty) in message_of(failed)
        assert "acl_grant" not in failed.text
        assert "robot" not in failed.text

        revoked = data_of(world.revoke(dirty))
        after = data_of(world.read())["grants"]

        assert revoked["result"] == "revoked"
        assert revoked["grant_id"] == dirty
        assert revoked["job_id"] is not None
        assert [entry["grant_id"] for entry in after] == [clean]


def test_a_malformed_principal_ref_is_listed_verbatim_and_still_revocable(
    tmp_path: Path,
) -> None:
    """`principal_ref` 长成 `user:abc`（`principals.principal_ref` 拒收的那一档）时对外是什么。

    与上一条成对但**挡的是另一件事**：上面那条脏的是 `principal_type`（枚举列，读整实体就会炸），
    这一条脏的是 `principal_ref`（普通 `String` 列，读它不炸）。于是三处判据的射程各不一样：

    - GET **原样回显**，既不校验也不报错——它只做 `str(raw_ref)`，主体串的形状不在它的职责里。
      所以「账面里有一条永远召不回主体的授权」这件事在 HTTP 面上**看不出来**，这是本轮已知的
      对外盲区（不是新造的形状：`db/models/acl.py` 开头那句「归属端必须存在」说的是同一件事）。
    - 重算那一侧**会**拒：`materialize` 走 `principals.principal_ref`，非数字 ref 在那里抛，
      作业反复重试到 `failed`。也就是说**账面干净而重算卡死**——两侧不对称，已登记进
      `.claude/rules/acl.md` 的未收口项（本轮未证 materialize 那一半，属替身级之外）。
    - DELETE 照样撤得掉：谓词三条不看 ref。不对称的另一面恰是「修得掉」，与脏
      `principal_type` 同一取舍。

    正对照：同文档那条合法 ref 的行读得出来、也撤得掉，所以本用例断的是 ref 这一维而不是整体坏了。
    """
    with build_world(tmp_path) as world:
        good = int(world.created()["grant_id"])
        bad = int(
            world.created(principal_type="department", principal_id=world.dept_id)["grant_id"]
        )
        world.poison_grant_ref(bad, "department:staff-01")

        listed = data_of(world.read())["grants"]

        assert [entry["grant_id"] for entry in listed] == [good, bad]
        assert [entry["principal_ref"] for entry in listed] == [
            str(world.subject_id),
            "department:staff-01",
        ]

        assert data_of(world.revoke(bad))["result"] == "revoked"
        assert [e["grant_id"] for e in data_of(world.read())["grants"]] == [good]


def test_a_grant_written_through_the_endpoint_survives_the_materialize_round_trip(
    tmp_path: Path,
) -> None:
    """**闭环用例**：端点写进去的那一行，重算必须读得回去并真的把它变成生效主体。

    这条是 2026-12-14 补上的缺口，也是那条写侧 bug 唯一能被判红的形状。写侧第一版把
    `principal_ref(USER, 7)` 的**产物** `user:7` 落进 `acl_grant.principal_ref`，而
    `materialize._read_grants` 按列注释把同一列当**原始 id** 再拼一次 → 每轮 ACL_RECOMPUTE 撞
    409、`document_acl` 一字不动、索引 principals 停在旧集。后果不是报错而是**授权加了永不上效**：
    grant 行在、作业排了、worker 真领走了，全程零异常回到调用方（HTTP 面回 200 + created）。

    为什么其余用例全绿而抓不住它：本文件其余断言只到「端点回什么」与「库里那一格是什么」，
    两边都以写侧的输出为准——写侧错了，期望值就跟着一起错（那条 `f"user:{subject_id}"` 就是
    现场）。只有把**读侧**接进来，两套理解才会当面对撞。所以这里断的是三件事，缺一件抓不住：

    1. `materialize` 不抛（不抛才有下一步；409 会在这一行直接炸）；
    2. 主体串里**真有**那个人——`principals` 是拼好的索引侧串，`user:7` 出现在这里是**对的**，
       它与 `acl_grant` 里那格的 `7` 不是同一个东西，正是「库里存原始 id、串在拼串处现产」的
       形状本身；
    3. `document_acl` 真的落了一行（`rows_written > 0`）。只断前两条的话，一个「读得懂但不对齐」
       的实现照样过——而定案 4 说的失效形状恰恰是「看起来重算成功而管理员那条没生效」。

    负对照在最后：把那一格改回旧写法，同一发重算必须**改口报 409**。它挡住的是「这条用例只是
    因为 materialize 压根没被跑到」而绿——没有它，把 `world.materialize()` 内部写成常量返回值
    也能过。
    """
    with build_world(tmp_path) as world:
        grant_id = int(world.created()["grant_id"])

        principals, written, _ = world.materialize()

        assert principals == (f"user:{world.subject_id}",)
        assert written > 0
        # 库里那一格是**裸 id**，不是上面那个串（口径五）。与上一条并列才看得出两侧各存什么。
        assert world.grant_rows()[0][2] == str(world.subject_id)

        world.poison_grant_ref(grant_id, f"user:{world.subject_id}")
        with pytest.raises(ConflictError, match="读不懂"):
            world.materialize()


def test_a_legacy_row_with_null_reason_is_listed_as_null(tmp_path: Path) -> None:
    """`reason` 为 `NULL` 的历史行照常被列出，且回 `null` 而不是空串。

    列可空是留给历史与导入通路的口子（写端点要求非空），所以读侧必须能表达「这条没有理由」。
    把 `None` 折成 `""` 会让「没写理由」与「写了一个空格」在响应里长得一样，而前者才是要补的。
    直接 INSERT 绕过服务层——这条测的正是「绕过写端点落进去的行读起来是什么」，同时钉
    `principal_ref` 是**原样回显**而非重新拼串（重拼会把库里那条永远改不掉：写侧存 `7` 而回显
    `user:7`，管理员照着响应去比对时对不上）。

    那一格刻意写成 `user:{id}` ——**正是修复前 `add_grant` 自己写进去的形状**（把索引侧的复合串
    当库值存，见 `grants.py` 模块口径五）。所以它同时是「历史脏行」与「旧写法的产物」，
    读侧必须原样回显、删侧必须删得掉，而**重算读不回去**（下一条用例钉这一件）。
    """
    with build_world(tmp_path) as world:
        legacy_ref = f"user:{world.subject_id}"
        with world.factory() as session:
            session.execute(
                insert(AclGrant).values(
                    tenant_id=world.tenant_id,
                    document_id=world.document_id,
                    principal_type="user",
                    principal_ref=legacy_ref,
                    reason=None,
                    created_by=world.admin_id,
                )
            )
            session.commit()

        entries = data_of(world.read())["grants"]

        assert len(entries) == 1
        assert entries[0]["reason"] is None
        assert entries[0]["principal_ref"] == legacy_ref
        assert entries[0]["principal_type"] == "user"


def test_the_ledger_is_scoped_to_the_document(tmp_path: Path) -> None:
    """隔离键：同租户另一篇文档的授权不出现在这份账面里。

    谓词两条（`tenant_id` 是隔离键、`document_id` 是坐标）。跨租户那一半由
    `test_a_cross_tenant_grant_id_...` 钉；这里钉的是「两篇文档各有一条，账面各回各的」——
    漏掉 `document_id` 那一条就会让管理员在文档 A 下看见文档 B 的授权，并按它去撤 B 的那条
    （那一发恰好是 `absent`，全程零报错）。
    """
    with build_world(tmp_path) as world:
        mine = int(world.created()["grant_id"])
        theirs = int(world.created(document_id=world.peer_document_id)["grant_id"])

        assert [e["grant_id"] for e in data_of(world.read())["grants"]] == [mine]
        other_view = data_of(world.read(document_id=world.peer_document_id))["grants"]
        assert [e["grant_id"] for e in other_view] == [theirs]


def test_a_cross_tenant_grant_id_cannot_be_revoked_through_the_other_tenant(
    tmp_path: Path,
) -> None:
    """拿 A 租户的 `grant_id` 去 B 租户的文档下撤 → 200 `absent`，A 的行还在。

    这一发的前提是两个租户各有一篇文档，而 id 是全局自增的，所以「猜一个别人的 id」是真实可试的
    攻击面。删除谓词三条（tenant + document + id）缺任何一条都变成跨租户删数据——而响应仍是
    200，那件事只有靠「那一行还在」才看得出来。
    """
    with build_world(tmp_path) as world:
        mine = int(world.created()["grant_id"])
        rows_before = world.grant_rows()

        response = world.client.request(
            "DELETE",
            f"/v1/documents/{world.other_document_id}/acl/{mine}",
            headers=auth(world.other_tenant_id, world.stranger_id),
        )

        assert response.status_code == 200, response.text
        assert data_of(response) == {"result": "absent", "grant_id": None, "job_id": None}
        assert world.grant_rows() == rows_before


# ------------------------------------------------------------------- 信封形状


def test_success_bodies_are_the_two_key_envelope(tmp_path: Path) -> None:
    """三枚端点的成功体恰好是 `{success, data}`。

    写端点最容易漂的形状是「顺手多回一个 `meta`」或「成功时也带一个 `error: null`」——前者要让
    `test_api_docs.py` 的字段表跟着改才有对拍，后者让客户端的 `if body["error"]` 分支恒真。
    这里只确认这三枚新端点没绕开既有信封，不重述信封规则（真值在 `core/errors.py` 与
    `docs/api.md`）。
    """
    with build_world(tmp_path) as world:
        bodies: list[Mapping[str, Any]] = [
            world.read().json(),
            world.add().json(),
            world.revoke(4_000_000_031).json(),
        ]

        assert {frozenset(body) for body in bodies} == {frozenset({"success", "data"})}
        assert all(body["success"] is True for body in bodies)


def test_the_operator_is_not_a_body_field(tmp_path: Path) -> None:
    """请求体里多带 `created_by` / `operator_id` / `tenant_id` 不改变归属。

    与 `api/identity.py` 那条是同一件事：能写归属字段就能伪造审计主体，且**事后不可追**
    （`document.created_by` 那一笔的教训）。断的是落库那一列，不是「响应里没有那个键」——
    FastAPI 本来就会丢掉未声明的字段，只看响应会放过「哪天端点接了 `Request` 并自己读 body」
    那种实现。
    """
    with build_world(tmp_path) as world:
        data = world.created(
            created_by=world.stranger_id,
            operator_id=world.stranger_id,
            tenant_id=world.other_tenant_id,
        )
        rows: Sequence[tuple[int, str, str, str | None, int]] = world.grant_rows()

        assert rows[0][4] == world.admin_id
        assert int(rows[0][0]) == int(data["grant_id"])
        assert len(rows) == 1
