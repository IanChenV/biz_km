r"""`services/roster/seed.py`：冷启动那一发写四行的服务层判据。

为什么这一层单独一份文件而不并进 `tests/test_process_bootstrap.py`：分层不同。入口那份管
**旗标、退出码、不外泄口令**；这一份管**库里落下来的四行对不对**。把两者混在一份文件里的下场是
「断言靠 stdout 字符串读库的形状」——那正是本仓一路在避的按噪声断。

四条只在这里成立的口径，各配一族用例：

1. **写的是四行而不是三行**：`tenant` + 根 `department` + 它的自反闭包行 + `user`。
   闭包行最容易漏——漏了以后部门看起来存在（`department` 有一行），但
   `require_live_departments` 判它 409，于是「引导成功后建第二个号」当场失败，
   而引导自己回的是 0。所以它既有计数断言，也有一发直接走 `require_live_departments` 的下游证明。
2. **第一行必须是 `super_admin`，且是显式写进去的**。列默认是 `member`，
   吃默认值的实现同样能让「建号」这一发绿，但整个租户的角色闸仍然没人能过——
   症状推迟到「引导成功后建第二个人时 403」。所以除了行为断言，另有一条 AST 断源码里
   出现 `UserRole.SUPER_ADMIN` 恰一次（不靠 `role=User(...)` 的默认参数）。
3. **重跑补齐，而不是重跑报错也不是重跑覆写**。同名 slug / 同用户名再跑一次必须零新行、
   且**绝不重算口令**（重算等于悄悄把运维已经抄下来的凭据换掉，而 CLI 不会报错）；
   缺哪一行补哪一行。反过来，「用户名已在册但那人不是超管」**不补齐**——
   升档是另一格权力，CLI 只做「让第一个人存在」，不做「把已有的人变成第一等」。
4. **只 flush 不 commit**（规矩 5）。提交点属入口层那唯一一处，所以本包任何一发都可以被
   调用方整体回滚。这条由两发钉：AST 零 `.commit()`，以及真回滚一次看库里干净。

口令侧的判据复用而不是重写：长度走 `core/credentials.password_length_issue`（全仓唯一那处，
所以短口令那一发断的是「散列被调了几次」= 0，而不是断错误消息的措辞），
登录名形状走 `users.checked_username`。本模块**不新增任何一份口令策略**。
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import String, cast, func, select, update
from sqlalchemy.orm import Session, sessionmaker

import factories as f
import kb
import roster_support as rs
from kb.core.errors import ConflictError, ValidationError
from kb.db.models import Department, DepartmentClosure, Tenant, User
from kb.db.models.enums import TenantStatus, UserRole
from kb.services.roster.departments import require_live_departments
from kb.services.roster.seed import (
    SeedResult,
    SeedTarget,
    checked_tenant_slug,
    seed_root_bundle,
)

#: 合格口令。**长度判据在 `core/credentials` 那一层，这里只给一个能过它的串**，
#: 不在测试里再写一份「多少位算短」。
GOOD_PASSWORD = "correct horse battery"
OTHER_PASSWORD = "another right horse battery staple"

_SEED_SOURCE = (Path(kb.__file__).resolve().parent / "services/roster/seed.py").read_text(
    encoding="utf-8"
)


def _bundle(**overrides: Any) -> dict[str, Any]:
    """一次引导的默认入参。`overrides` 用来逐格偏离，免得每发都重抄五句。"""
    base: dict[str, Any] = {
        "tenant_slug": "acme",
        "tenant_name": "Acme 科技",
        "department_name": "总部",
        "username": "root",
        "password": GOOD_PASSWORD,
    }
    return {**base, **overrides}


def _counts(session: Session) -> dict[str, int]:
    """四张表的行数。写成一发而不是四发是让人**只能整批读**，少一张就红话可见。"""
    return {
        "tenant": int(session.scalar(select(func.count()).select_from(Tenant)) or 0),
        "department": int(session.scalar(select(func.count()).select_from(Department)) or 0),
        "closure": int(session.scalar(select(func.count()).select_from(DepartmentClosure)) or 0),
        "user": int(session.scalar(select(func.count()).select_from(User)) or 0),
    }


def _has_row(session: Session, model: Any, row_id: int) -> bool:
    """按主键数那一行在不在。**不用 `session.get`**：它回实体，而实体会加载枚举列
    （规矩 11 那一族），本文件另有窄读用例，这里只该问「有没有」。
    """
    return bool(session.scalar(select(func.count()).select_from(model).where(model.id == row_id)))


@pytest.fixture()
def factory(tmp_path: Path) -> Iterator[sessionmaker[Session]]:
    """一台空库。**空**是这条夹具的全部意义**：本模块的存在前提就是「库里还没人」。
    用 `roster_support.make_world` 会把种子写进被测路径的前面，让「第一行」那条主张测不出来。
    """
    yield rs.make_factory(tmp_path, "seed")


# ---------------------------------------------------------------- 落库形状


def test_a_fresh_database_gets_exactly_four_rows(factory: sessionmaker[Session]) -> None:
    """引导一次 = `tenant` 1 行 + `department` 1 行 + 自反闭包 1 行 + `user` 1 行。"""
    with factory() as session:
        result = seed_root_bundle(session, **_bundle())
        session.commit()
        assert _counts(session) == {"tenant": 1, "department": 1, "closure": 1, "user": 1}
        assert result.created == frozenset(SeedTarget)
        assert result.closure_rows == 1
        # 三枚 id 各自指得住**本表**那一行。这里**不能**断「三个 id 互不相等」——
        # 空库上三张表都是第一行，`tenant_id == department_id == user_id == 1` 是**正确**的，
        # 那条判据在唯一有意义的场景下必红。撞号要防的是「把 user 的 id 抄给 tenant」，
        # 而那件事由「按 id 数本表」判，不由「互不相等」判。
        assert _has_row(session, Tenant, result.tenant_id)
        assert _has_row(session, Department, result.department_id)
        assert _has_row(session, User, result.user_id)


def test_the_bundle_is_visible_from_a_second_session(
    factory: sessionmaker[Session],
) -> None:
    """`seed_root_bundle` 只 flush：**提交前第二会话看不见它**，提交后看得见。

    这一发是「只 flush」的正反两面：它既证明本模块没自己 commit（否则第二会话当场看得见），
    也证明写进去的是真行而不是内存对象。
    """
    with factory() as session:
        seed_root_bundle(session, **_bundle())
        with factory() as other:
            assert int(other.scalar(select(func.count()).select_from(User)) or 0) == 0
        session.commit()
        with factory() as other:
            assert int(other.scalar(select(func.count()).select_from(User)) or 0) == 1


def test_the_record_is_rolled_back_as_a_whole_when_the_caller_rolls_back(
    factory: sessionmaker[Session],
) -> None:
    """调用方回滚 ⇒ 四行一起消失，不留「有租户没人」的半截引导。

    规矩 5 把提交点钉在入口层，代价是这一层必须**可整体撤销**；不可撤销的形状是
    内部某处自己 commit 了一次，那时回滚只剩半张账。
    """
    with factory() as session:
        seed_root_bundle(session, **_bundle())
        session.rollback()
        assert _counts(session) == {
            "tenant": 0,
            "department": 0,
            "closure": 0,
            "user": 0,
        }


def test_the_first_user_is_super_admin_by_value_not_by_column_default(
    factory: sessionmaker[Session],
) -> None:
    """回读 `role` 与 `status`：`super_admin` + `active`（窄读，规矩 11）。"""
    with factory() as session:
        result = seed_root_bundle(session, **_bundle())
        session.commit()
        row = session.execute(
            select(
                cast(User.role, String()).label("role"),
                cast(User.status, String()).label("status"),
                User.tenant_id,
                User.primary_dept_id,
            ).where(User.id == result.user_id)
        ).one()
        assert row.role == UserRole.SUPER_ADMIN.value
        assert row.status == "active"
        assert row.tenant_id == result.tenant_id
        # 主部门指向本次那个根部门：否则「这个人算哪一份权限」在引导完的下一秒还是空的。
        assert row.primary_dept_id == result.department_id


def test_the_tenant_row_is_active_because_login_reads_that_column(
    factory: sessionmaker[Session],
) -> None:
    """`tenant.status` 必须是 `active`：`services/auth/login.py` 认这一列，
    写成别的值就是「引导回 0 而谁也登不进来」。
    """
    with factory() as session:
        result = seed_root_bundle(session, **_bundle())
        session.commit()
        status = session.scalar(
            select(cast(Tenant.status, String())).where(Tenant.id == result.tenant_id)
        )
        assert status == TenantStatus.ACTIVE.value


def test_the_root_department_carries_a_self_reflective_closure_row(
    factory: sessionmaker[Session],
) -> None:
    """闭包自反行 `(d, d, 0)` 在场，且 `require_live_departments` 放它过去。

    后半句才是这条用例存在的理由：`closure_rows == 1` 是「我写了几行」，
    而 `departments.py` 的下游判的是「库里有没有那行」。**漏写闭包行的部门
    在计数上不存在、在建号时 409**，只有走下游才分得出来。
    """
    with factory() as session:
        result = seed_root_bundle(session, **_bundle())
        session.commit()
        pairs = session.execute(
            select(
                DepartmentClosure.ancestor_id,
                DepartmentClosure.descendant_id,
                DepartmentClosure.depth,
            ).where(DepartmentClosure.tenant_id == result.tenant_id)
        ).all()
        assert [(int(a), int(d), int(dep)) for a, d, dep in pairs] == [
            (result.department_id, result.department_id, 0)
        ]
        require_live_departments(
            session,
            tenant_id=result.tenant_id,
            department_ids=(result.department_id,),
            field_name="primary_dept_id",
        )


def test_the_root_department_is_top_level_with_level_one(
    factory: sessionmaker[Session],
) -> None:
    """根部门 `parent_id IS NULL` 且 `level == 1`（与 `create_department` 的顶级同一形状）。"""
    with factory() as session:
        result = seed_root_bundle(session, **_bundle())
        session.commit()
        row = session.execute(
            select(Department.parent_id, Department.level).where(
                Department.id == result.department_id
            )
        ).one()
        assert (row.parent_id, row.level) == (None, 1)


def test_the_password_is_stored_as_a_scrypt_digest_only(
    factory: sessionmaker[Session],
) -> None:
    """`password_hash` 以算法前缀开头，且全文不含口令原串。"""
    with factory() as session:
        result = seed_root_bundle(session, **_bundle())
        session.commit()
        stored = session.scalar(select(User.password_hash).where(User.id == result.user_id))
        assert isinstance(stored, str)
        assert stored.startswith("scrypt$")
        assert GOOD_PASSWORD not in stored


def test_the_username_is_normalised_before_it_hits_the_unique_key(
    factory: sessionmaker[Session],
) -> None:
    """入库的登录名是 strip + lower 之后的串（口径三：让两套折叠在合法输入上重合）。"""
    with factory() as session:
        result = seed_root_bundle(session, **_bundle(username="  Root  "))
        session.commit()
        stored = session.scalar(select(User.username).where(User.id == result.user_id))
        assert stored == "root"


# ---------------------------------------------------------------- 幂等与补齐


def test_a_second_run_writes_nothing_new_and_keeps_the_digest(
    factory: sessionmaker[Session],
) -> None:
    """重跑：坐标逐字相同、`created` 为空、行数不变、**口令散列没被换掉**。

    最后那一项挡的形状是「CLI 回 0，运维拿旧口令登不进来」——重算一次散列在行数上完全隐形，
    而 `password` 参数在第二次调用里可能已经被终端历史里的旧串换了。
    """
    with factory() as session:
        first = seed_root_bundle(session, **_bundle())
        session.commit()
        before = session.scalar(select(User.password_hash).where(User.id == first.user_id))

        second = seed_root_bundle(session, **_bundle(password=OTHER_PASSWORD))
        session.commit()

        assert second.tenant_id == first.tenant_id
        assert second.department_id == first.department_id
        assert second.user_id == first.user_id
        assert second.created == frozenset()
        assert _counts(session) == {"tenant": 1, "department": 1, "closure": 1, "user": 1}
        after = session.scalar(select(User.password_hash).where(User.id == first.user_id))
        assert after == before


def test_slug_case_is_folded_before_lookup_so_a_rerun_hits_the_same_tenant(
    factory: sessionmaker[Session],
) -> None:
    """`ACME` 之后 `acme` 算同一次重放。**这条在 SQLite 上尤其要紧**：
    替身级区分大小写，真库靠 collation 折叠——不做归一时替身级建出两行而真库撞 1062，
    或反过来（同族教训写在 `users.py` 口径三）。
    """
    with factory() as session:
        first = seed_root_bundle(session, **_bundle(tenant_slug="ACME"))
        session.commit()
        second = seed_root_bundle(session, **_bundle(tenant_slug="  acme  "))
        session.commit()
        assert second.tenant_id == first.tenant_id
        assert SeedTarget.TENANT not in second.created
        assert int(session.scalar(select(func.count()).select_from(Tenant)) or 0) == 1


def test_a_missing_user_row_is_filled_without_touching_the_other_two(
    factory: sessionmaker[Session],
) -> None:
    """补齐语义：账上已有租户与根部门、人没建 ⇒ 第二次只写 `user` 一行。

    这是「可重跑补齐」的全部意义：引导跑到一半失败（连接断、库被别的进程改），
    运维的下一步是**重跑同一条命令**而不是先想怎么清理。
    """
    with factory() as session:
        first = seed_root_bundle(session, **_bundle())
        session.commit()
        # 裸 SQL 摘人：本模块没有删人的通路（`user.deleted_at` 零写者），
        # 而「人不在」这一格必须能用最直白的方式造出来。
        session.execute(User.__table__.delete())
        session.commit()
        assert _counts(session) == {"tenant": 1, "department": 1, "closure": 1, "user": 0}

        second = seed_root_bundle(session, **_bundle())
        session.commit()

        assert second.created == frozenset({SeedTarget.USER})
        assert second.tenant_id == first.tenant_id
        assert second.department_id == first.department_id
        assert _counts(session) == {"tenant": 1, "department": 1, "closure": 1, "user": 1}


def test_a_missing_closure_row_is_filled_without_touching_the_department(
    factory: sessionmaker[Session],
) -> None:
    """闭包行丢了（历史脏库）⇒ 补齐那一行，而部门坐标不变。

    `require_live_departments` 对缺自反行回 409，所以这一格不补的话，
    引导「成功」以后建第二个人仍然失败——与用例 1 同一族症状，只是成因在库里。
    """
    with factory() as session:
        first = seed_root_bundle(session, **_bundle())
        session.commit()
        session.execute(DepartmentClosure.__table__.delete())
        session.commit()

        second = seed_root_bundle(session, **_bundle())
        session.commit()

        assert second.department_id == first.department_id
        assert SeedTarget.DEPARTMENT not in second.created
        assert second.closure_rows == 1
        assert int(session.scalar(select(func.count()).select_from(DepartmentClosure)) or 0) == 1


def test_an_existing_non_super_username_is_refused_rather_than_escalated(
    factory: sessionmaker[Session],
) -> None:
    """用户名已在册而那人不是超管 ⇒ 409，**不升档、不改口令**。

    升一个已有的人是另一格权力（`update_user` + 角色闸）。CLI 顺手升档的下场是
    「一个任意低权限用户名」变成提交通路：知道 `alice` 存在就能把她提成 `super_admin`。
    """
    with factory() as session:
        victim = f.make_tenant(session, "acme")
        f.make_user(session, victim, "root", role="member")
        session.commit()

        with pytest.raises(ConflictError) as raised:
            seed_root_bundle(session, **_bundle())

        assert raised.value.detail["reason"] == "username_holds_another_role"
        assert raised.value.detail["stored_role"] == "member"
        stored = session.scalar(select(cast(User.role, String())).where(User.username == "root"))
        assert stored == "member"


def test_a_suspended_tenant_with_the_same_slug_is_refused(
    factory: sessionmaker[Session],
) -> None:
    """复用租户时判 `status`：`suspended` 的租户引导成功也是登不进来，当场拒而不是回 0。"""
    with factory() as session:
        tenant = f.make_tenant(session, "acme")
        session.execute(update(Tenant).where(Tenant.id == tenant.id).values(status="suspended"))
        session.commit()

        with pytest.raises(ConflictError) as raised:
            seed_root_bundle(session, **_bundle())
        assert raised.value.detail["reason"] == "tenant_not_active"
        assert _counts(session) == {"tenant": 1, "department": 0, "closure": 0, "user": 0}


def test_two_tenants_can_be_bootstrapped_independently(
    factory: sessionmaker[Session],
) -> None:
    """两个 slug 各自一套账，且**同一个用户名可以在两个租户里各自存在**。

    唯一键是 `(tenant_id, username)`（规矩 14 的键作用域），第二个租户撞名字说明有人
    把用户名当成了全局标识——那时引导会 409，而界面上那是两个不同的人。
    """
    with factory() as session:
        first = seed_root_bundle(session, **_bundle(tenant_slug="acme"))
        session.commit()
        second = seed_root_bundle(session, **_bundle(tenant_slug="other", username="root"))
        session.commit()

        assert first.tenant_id != second.tenant_id
        assert first.department_id != second.department_id
        assert first.user_id != second.user_id
        assert _counts(session) == {"tenant": 2, "department": 2, "closure": 2, "user": 2}


# ---------------------------------------------------------------- 形状闸


def test_a_short_password_is_refused_before_any_hashing(
    factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """长度不合格 ⇒ 一次 scrypt 都不付。

    判据是**数调用**而不是断消息：消息措辞会漂，而「散列没跑」是成本事实。
    这也是 `password_length_issue` 全仓唯一那处判据在本模块成立的证明——
    这里没有第二份「至少 12 位」。
    """
    calls: list[str] = []

    def spy(password: str) -> str:
        calls.append(password)
        return "scrypt$32768$8$1$c2FsdHNhbHRzYWx0c2E$AAAA"

    monkeypatch.setattr("kb.services.roster.seed.hash_password", spy)
    with factory() as session:
        with pytest.raises(ValidationError):
            seed_root_bundle(session, **_bundle(password="short"))
        assert calls == []
        assert _counts(session) == {"tenant": 0, "department": 0, "closure": 0, "user": 0}


def test_a_guessable_password_is_refused_before_any_hashing(
    factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """长度够而猜得到 ⇒ 同样一次 scrypt 都不付，且话术指的是可猜性那一档。

    与上一发成对：上一发证「长度排在前面」，这一发证「长度之后还有一族」。
    把 `seed.py` 的调用退回只判长度，这一发会红在 `pytest.raises` 那一行
    （引导真的写下去了），而两发长度用例仍然全绿——那正是漏接的形状。
    """
    calls: list[str] = []

    def spy(password: str) -> str:
        calls.append(password)
        return "scrypt$32768$8$1$c2FsdHNhbHRzYWx0c2E$AAAA"

    monkeypatch.setattr("kb.services.roster.seed.hash_password", spy)
    with factory() as session:
        with pytest.raises(ValidationError) as raised:
            seed_root_bundle(session, **_bundle(password="Password-2026"))
        assert "常见" in str(raised.value), str(raised.value)
        assert calls == []
        assert _counts(session) == {"tenant": 0, "department": 0, "closure": 0, "user": 0}


def test_the_bootstrap_side_judges_identity_on_both_carriers(
    factory: sessionmaker[Session],
) -> None:
    """引导侧六档判满：口令等于**登录名**或等于**租户 slug** 都拒，且各回一句。

    这一发钉的是那条不对称的正半边的**牙齿**——`users.py` 只判到登录名（手上没有 slug），
    而引导侧 `slug` 在函数开头就算出来了，所以两个坐标都传得进去。只写「引导判全六档」
    在 docstring 里是一句承诺，写在这里才是一发会被读到的断言。
    """
    with factory() as session:
        with pytest.raises(ValidationError) as by_login:
            seed_root_bundle(
                session, **_bundle(username="operations-lead", password="operations-lead")
            )
        assert "登录名" in str(by_login.value), str(by_login.value)

    with factory() as session:
        with pytest.raises(ValidationError) as by_slug:
            slug = "acme-corp-tenant"
            seed_root_bundle(session, **_bundle(tenant_slug=slug, password=slug))
        assert "租户" in str(by_slug.value), str(by_slug.value)


def test_a_blank_or_oversized_slug_is_refused(factory: sessionmaker[Session]) -> None:
    """slug 的判据只有「strip 后非空且不超列宽」，**不含字符集**。

    刻意不收字符集：`services/auth/login.py:_read_tenant` 只做 `strip()` 与 `lower()`，
    这里加一档就会造出「库里存得下、CLI 建不出」与「库里那行登得进来而我拒了」两种分叉
    （同 `users.py` 口径三那句「不要把『我们收不了这个字符』说成『这个人不存在』」）。
    """
    with factory() as session:
        with pytest.raises(ValidationError):
            seed_root_bundle(session, **_bundle(tenant_slug="   "))
        with pytest.raises(ValidationError):
            seed_root_bundle(session, **_bundle(tenant_slug="s" * 65))
        assert _counts(session) == {"tenant": 0, "department": 0, "closure": 0, "user": 0}


def test_checked_tenant_slug_strips_and_loweres() -> None:
    """归一函数单独暴露，是为了让「谁在做折叠」只有一个答案。"""
    assert checked_tenant_slug("  ACME  ") == "acme"
    assert checked_tenant_slug("acme") == "acme"


def test_a_blank_department_name_falls_back_to_the_default(
    factory: sessionmaker[Session],
) -> None:
    """`department_name` 为空白时**回落到常量而不是报错**：入口层已经把缺省填成常量，
    这一层再收到空白只可能是别的调用方漏填，那时「总部」比 422 更符合意图。
    """
    with factory() as session:
        result = seed_root_bundle(session, **_bundle(department_name="   "))
        session.commit()
        stored = session.scalar(
            select(Department.name).where(Department.id == result.department_id)
        )
        assert stored == "总部"


def test_a_bad_username_shape_is_refused_by_the_shared_gate(
    factory: sessionmaker[Session],
) -> None:
    """登录名形状走 `users.checked_username`，本模块不自写第二份正则。"""
    with factory() as session:
        with pytest.raises(ValidationError):
            seed_root_bundle(session, **_bundle(username="-root"))
        assert _counts(session) == {"tenant": 0, "department": 0, "closure": 0, "user": 0}


def test_the_password_argument_is_positional_keyword_only() -> None:
    """签名形状：`password` 是 keyword-only。**没有**任何位置参数能吃下它——
    那会让「按顺序传参」的调用点把口令传到某个 id 位上去。
    """
    import inspect

    params = inspect.signature(seed_root_bundle).parameters
    assert params["password"].kind is inspect.Parameter.KEYWORD_ONLY
    assert set(params) == {
        "session",
        "tenant_slug",
        "tenant_name",
        "department_name",
        "username",
        "password",
        "display_name",
    }


# ---------------------------------------------------------------- 源码事实


def _attribute_calls(source: str, name: str) -> int:
    return sum(
        1
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == name
    )


def test_the_seed_module_opens_no_transaction() -> None:
    """零 commit / 零 rollback（规矩 5 在服务层那一半的兑现）。"""
    assert _attribute_calls(_SEED_SOURCE, "commit") == 0
    assert _attribute_calls(_SEED_SOURCE, "rollback") == 0


def test_the_super_admin_role_is_written_explicitly_exactly_once() -> None:
    """AST 断 `seed.py` 源码里 `UserRole.SUPER_ADMIN` 出现**恰好一次**。

    一次 = 「**有一处地方定义了『第一等是哪一档』**」。实现把它提成 `_SEED_ROLE` 常量，
    所以写侧（`User(role=_SEED_ROLE)`）与判侧（复用时的 `holder[1] != _SEED_ROLE.value`）
    共用同一个符号——这正是「恰一次」要钉的形状：零次意味着吃了列默认 `member`，
    两次意味着有人把字面档位抄在了两处，于是「改第一等」会变成一次漏改一半的改动。
    这是「按形状看不见」的那类断言：行为用例在默认值恰好也是 super_admin 时会绿。
    """
    hits = [
        node
        for node in ast.walk(ast.parse(_SEED_SOURCE))
        if isinstance(node, ast.Attribute)
        and node.attr == "SUPER_ADMIN"
        and isinstance(node.value, ast.Name)
        and node.value.id == "UserRole"
    ]
    assert len(hits) == 1


def test_the_seed_result_is_frozen_with_slots_and_all_four_fields() -> None:
    """回执是值对象：frozen + slots，字段逐字对拍。

    写成字段集合而不是「有几个字段」：多一格 `password` 或 `password_hash` 的回执
    在计数上照样 4-5 看不出来，而它一旦存在就会被某个调用方打印出来。
    """
    import dataclasses

    assert SeedResult.__dataclass_params__.frozen
    assert "__slots__" in SeedResult.__dict__
    assert {field.name for field in dataclasses.fields(SeedResult)} == {
        "tenant_id",
        "department_id",
        "user_id",
        "closure_rows",
        "created",
    }
    assert {member.value for member in SeedTarget} == {"tenant", "department", "user"}
