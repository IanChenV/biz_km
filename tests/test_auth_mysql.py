r"""`0007_auth_session` 与整条登录链在真 MySQL 8.4 上落成什么（默认 skip）。

补齐 `services/auth/login.py` 写下、此前**尚未存在**的那个文件名——那句「真库读数在
`tests/test_auth_mysql.py`」挂着而没有这个文件，就是本轮点名要销的期货式引用（活悬空指针）。

**为什么这一档必须真库出读数**：`tests/test_api_auth.py` 那批用例跑在 SQLite 上，
而本文件量的每一件事都是 SQLite 结构性给不出的——

1. **collation。** `utf8mb4_0900_ai_ci` 让 `'alice' = 'ALICE'` 为真，SQLite 默认区分。
   登录查询两侧写 `func.lower()` 的全部理由是让两引擎同形；它到底是「同形」还是多余，
   只有真库那发 1062 能判（A4）。
2. **ENUM 存序号而 `cast(..., String())` 回名字。** SQLite 把枚举存成文本，
   所以替身级那一族永远证不了规矩 11 的后半句（A5）。
3. **`DATETIME(6)` 与 naive UTC。** 变体类型（`UTCDateTime`）在 SQLite 上就是 `DATETIME`，
   微秒精度与时区漂移两件事都不出现（A6）。
4. **`rowcount` 的口径在管子而不在方言。** 本条原先写的是「MySQL 的 UPDATE 报**改变**的行数、
   SQLite 报**匹配**的行数」，并把「撤一张已撤的票」当成落在两者不同的那一批——
   **两句都在 2026-12-16 步 C' 被现量否证**：经本仓通路（SQLAlchemy 的 MySQL dialect
   在连接期把 `CLIENT.FOUND_ROWS` 硬 OR 进 `client_flag`）两侧报的都是**匹配数**；
   而那条 UPDATE 的谓词带 `revoked_at IS NULL`，重放时匹配的就是 0 行，两种口径同数，
   **恰好落在两者相同的那一批上**。所以 A7 证的不是方言差，
   是「我们的返回值为何与 `rowcount` 无关」（规矩 12 的处置不变）；
   真正的口径对照住在 `tests/test_roster_mysql.py` 的归属那一发（裸 `pymysql` vs mysql CLI）。
5. **唯一索引是否真建出来。** 双流比对读的是生成的文本，A1/A2 读的是 `information_schema`
   里那枚索引的**列集**，并真撞一次 1062。

**本文件的破坏范围**：只在指定库上跑 `alembic upgrade head`（不 downgrade——那是
`tests/test_migrations_mysql.py` 的职责），删除范围**只有自己的租户**
（`_TENANT = 990_112`；占用现量 `grep -rhn "^_TENANT = " tests/*.py | sort -u` 回
990_001~990_111 与 991_001，故 112 未占）。因此它**可以**指向已有库，但**必须**是已升到
head、或允许被升到 head 的 scratch 库——`0007` 之后库里会多出 `user_session` 表与
`user.password_hash` 列。主栈那个 `kb` 库今天停在 0001，夹具**指到它就当场 skip**：
把四轮未跑的五枚迁移顺着一次测试落进主栈库，不是这一档该做的事。

跑法（口令取法见 `rules/environment.md`；库由 root 建好并 `grant all`）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=kb_p7r3 \
      uv run pytest tests/test_auth_mysql.py -q --no-cov -rs

`mysql8_engine` 那两道 skip（没配口令 / 不是 8.x）在本档**仍是 skip 而不是 fail**——
看 passed 数不要看退出码（规矩 24）。
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.engine import CursorResult, Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

import factories as f
from kb.core.credentials import hash_password
from kb.db.models import AuditLog, Tenant, User, UserSession
from kb.db.models.auth import PASSWORD_HASH_MAX_LENGTH
from kb.db.models.common import utc_now
from kb.db.models.enums import UserStatus
from kb.services.auth import (
    LOGIN_ACTION,
    issue_session,
    read_session,
    revoke_session,
    token_digest,
)
from kb.services.auth.login import _read_user, authenticate
from mysql_race_support import SessionBook, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]

_TENANT = 990_112
_SLUG = "p7r3-auth"

#: 元数据锁超时（不是行锁那一族）。DDL 挂住比红难查，宁超时报错。
_LOCK_WAIT_SECONDS = 10
_LOCK_WAIT_STATEMENT = "set session lock_wait_timeout = {seconds}"

#: `information_schema` 按当前库过滤，所以 `database()` 是本文件唯一的范围函数。
#: 与 `rules/migrations.md` 那批表数 / 列数同一出处：都走 `information_schema`，
#: 不混用 `SHOW INDEX`——两套口径迟早读出不一致的数。
_SCHEMA_SCOPE = "table_schema = database()"

#: 一条**超宽**的 `password_hash`：列宽之外还远，用于量「拒绝还是截断」。
#: 串形本身合法（前缀与三段参数都在），所以它逃得过 `parse_password_hash` 的参数检查，
#: 只剩列宽挡着——正是这一发要量的那一层。
_TOO_LONG_HASH = "scrypt$32768$8$1$" + "A" * (PASSWORD_HASH_MAX_LENGTH * 2)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    eng = mysql8_engine(lock_wait_seconds=_LOCK_WAIT_SECONDS, statement=_LOCK_WAIT_STATEMENT)
    database = str(eng.url.database or "")
    if database in ("", "kb"):
        pytest.skip(
            f"MYSQL_DATABASE 指向 {database!r}：本文件会跑 alembic upgrade head，"
            "只允许指已升到 head（或可被升到 head）的 scratch 库"
        )
    # alembic 的 `script_location` 在 ini 里是相对路径，裸 `Config()` 只在仓根起 pytest 时能用；
    # 这里按仓根绝对路径钉住（`tests/test_migrations.py` 那批离线用例同一写法）
    config = Config()
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    command.upgrade(config, "head")
    _wipe(eng)
    yield eng
    _wipe(eng)
    eng.dispose()


@pytest.fixture()
def book(engine: Engine) -> Iterator[SessionBook]:
    holder = SessionBook(engine)
    _wipe(engine)
    yield holder
    holder.close_all()
    _wipe(engine)


def _wipe(eng: Engine) -> None:
    """只删本文件的租户。表名是写死的字面量，不是外来输入；别家的库与租户一个字都不碰。"""
    with eng.begin() as conn:
        for table in ("user_session", "audit_log", "user"):
            conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": _TENANT})
        conn.execute(text("delete from tenant where id = :t"), {"t": _TENANT})


def _rows(bind: Session, statement: str, **params: object) -> list[tuple[object, ...]]:
    """`information_schema` 的读数通道。

    收 `Session` 而不是 `Engine`：真库那一档一条 Session 一条物理连接（`NullPool`），
    拿调用方手上已有的会话读，比再开一条连接少一处「读到的是不是同一时刻」的问题。
    """
    return [tuple(row) for row in bind.execute(text(statement), params)]


def _index_columns(bind: Session, table: str, index: str) -> list[str]:
    """库里**此刻**那枚索引的列序。空表说明它根本不存在。"""
    return [
        str(name)
        for (name,) in _rows(
            bind,
            f"select column_name from information_schema.statistics "
            f"where {_SCHEMA_SCOPE} and table_name = :t and index_name = :i "
            f"order by seq_in_index",
            t=table,
            i=index,
        )
    ]


def _column(bind: Session, table: str, column: str) -> tuple[str, str | None, int | None]:
    """`(类型, 排序规则, 字符长度)` 三件套。

    走 `information_schema` 拿到的是**服务端解析后**的定义，比读 `.py` 强一档：
    它证明 DDL 真的落到了列上，而不只是落到了迁移文件里。
    `datetime` 列的后两项是 `NULL`，所以返回类型里带着 `None`。
    """
    found = _rows(
        bind,
        f"select data_type, collation_name, character_maximum_length "
        f"from information_schema.columns "
        f"where {_SCHEMA_SCOPE} and table_name = :t and column_name = :c",
        t=table,
        c=column,
    )
    assert len(found) == 1, f"{table}.{column} 在库里出现 {len(found)} 次"
    data_type, collation, length = found[0]
    return (
        str(data_type),
        None if collation is None else str(collation),
        None if length is None else int(str(length)),
    )


def _seed_user(book: SessionBook, username: str, **kwargs: object) -> tuple[Session, User]:
    """建租户（一次）+ 一个用户并**提交**。

    提交是必需的：后面的格子用另一条 Session 读（`NullPool` ⇒ 另一条物理连接），
    不提交对面看不见。
    """
    session = book.make()
    tenant = session.get(Tenant, _TENANT)
    if tenant is None:
        tenant = Tenant(id=_TENANT, name="登录复核", slug=_SLUG)
        session.add(tenant)
        session.flush()
    user = f.make_user(session, tenant, username, **kwargs)
    session.commit()
    return session, user


# ------------------------------------------------------------------ A1 库形状


def test_the_session_table_lands_with_the_documented_keys(book: SessionBook) -> None:
    """`0007` 落到库里的是**那四枚索引**，且列序与我们声明的逐字相同。

    三处判据的存在理由各不相同：

    - `uq_user_session_token_digest` 必须是**单列全表唯一**。若哪天有人「顺手」补上
      `tenant_id`（看着更像本仓的其余复合键），跨租户撞摘要就从 1062 变成两行并存，
      而双流比对看不见这件事——两侧都是我们自己生成的文本。
    - `ix_user_session_user_id_tenant_id` 的列序是**承重**的，且这一发当场证到了它承重：
      库里**没有**为 `user_id` 外键自动建单列索引，说明 InnoDB 认「以 FK 列打头」这件事。
      写成 `tenant_id` 打头功能一样，代价是多一枚自动索引，让 `rules/migrations.md`
      那笔「外键 = 自动 + 被兜住」的算术在没人改它的情况下漂一格。
    - 末段那发「恰好四枚」是上面两句的合取：多一枚说明外键没被兜住（列序被改），
      少一枚说明声明本身没落到库里。

    **枚数这个数是量出来的，初稿写的是三枚并被否证**（2026-12-16 真库 `kb_p7r3`）：
    第四枚是 `ix_user_session_tenant_id`，它**不是** InnoDB 为外键自动建的——
    `TenantMixin.tenant_id` 自己写了 `index=True`（且那一列按 mixin 的口径**不建外键**），
    于是每一张带租户的表都有这么一枚。把它读成「自动建的那一枚」会把 mixin 的声明
    算到 InnoDB 头上，正是 `rules/migrations.md` 那批算术最容易漂的那种错位。
    """
    probe = book.make()
    assert _index_columns(probe, "user_session", "PRIMARY") == ["id"]
    assert _index_columns(probe, "user_session", "uq_user_session_token_digest") == ["token_digest"]
    assert _index_columns(probe, "user_session", "ix_user_session_user_id_tenant_id") == [
        "user_id",
        "tenant_id",
        "id",
    ]

    names = {
        str(name)
        for (name,) in _rows(
            probe,
            f"select distinct index_name from information_schema.statistics "
            f"where {_SCHEMA_SCOPE} and table_name = :t",
            t="user_session",
        )
    }
    assert names == {
        "PRIMARY",
        "uq_user_session_token_digest",
        "ix_user_session_tenant_id",
        "ix_user_session_user_id_tenant_id",
    }, f"user_session 的索引集变了：{sorted(names)}"

    data_type, collation, length = _column(probe, "user", "password_hash")
    assert data_type == "varchar"
    assert length == PASSWORD_HASH_MAX_LENGTH, "列宽与 `db/models/auth.py` 的常量不再同源"
    assert collation == "utf8mb4_0900_ai_ci"


# ------------------------------------------------------------------ A2 唯一键真咬


def test_the_unique_key_on_token_digest_actually_bites(book: SessionBook) -> None:
    """同一枚摘要插两次 ⇒ **1062**，且撞的是那一枚键。

    这是「库里唯一约束生效」与「ORM 声明了它」之间的差别：后者在离线比对里恒绿。
    红话必须是 1062 而不是「第二行也进去了」——后者意味着随机源或撤销语义出了问题，
    症状是「两张票共用一行」，一种登录后门。
    """
    session, user = _seed_user(book, "digest-bite", password_hash=hash_password("x"))
    issued = issue_session(session, tenant_id=_TENANT, user_id=user.id, ttl_seconds=60)
    session.commit()

    twin = book.make()
    twin.add(
        UserSession(
            tenant_id=_TENANT,
            user_id=user.id,
            token_digest=token_digest(issued.raw_token),
            csrf_token="t" * 43,
            expires_at=utc_now(),
        )
    )
    with pytest.raises(IntegrityError) as raised:
        twin.commit()

    message = str(raised.value.orig)
    assert "1062" in message, f"不是重复键：{message}"
    assert "uq_user_session_token_digest" in message, f"撞的不是那一枚键：{message}"
    twin.rollback()


# ------------------------------------------------------------------ A3 真散列串落库


def test_a_real_scrypt_string_round_trips_and_an_over_long_one_is_not_truncated(
    book: SessionBook,
) -> None:
    """现行参数那条串在真 `varchar(255)` 上逐字往返；超长那条**不许静默截断**。

    两件事分开：

    - 往返逐字相同：串里的 base64 段含 `+` 与 `/`，`utf8mb4_0900_ai_ci` 不折叠它们，
      但**折叠大小写**。今天无害，因为我们从不按这一列做等值查询（登录按用户名取行，
      再在应用侧比哈希）。登记在此是因为它将来会变成问题：哪天有人加一条「按
      `password_hash` 查重」，两条只差大小写的散列串会被判成同一条。
    - 超长那一发：严格模式下是 1406，非严格模式下是**截断后落库**。后者是本仓最坏的一族
      （静默改写凭据），所以两支都断「库里不是被截短的那一段」。**不预设走哪一支**：
      服务端 `sql_mode` 不是本仓能钉的部署面，写死某一支会把另一台机器上的复核读成回归。
    """
    stored = hash_password("hunter2")
    session, user = _seed_user(book, "hash-shape", password_hash=stored)

    assert len(stored) <= PASSWORD_HASH_MAX_LENGTH
    read_back = session.execute(select(User.password_hash).where(User.id == user.id)).scalar_one()
    assert str(read_back) == stored, "真散列串在往返中变了形"

    over = book.make()
    statement = "update `user` set password_hash = :v where tenant_id = :t and id = :i"
    try:
        over.execute(text(statement), {"v": _TOO_LONG_HASH, "t": _TENANT, "i": user.id})
        over.commit()
    except SQLAlchemyError as exc:
        over.rollback()
        assert "1406" in str(exc), f"超长值不是被 1406 拒绝，而是被别的错误接走：{exc}"
        return

    got = over.execute(
        text("select password_hash from `user` where tenant_id = :t and id = :i"),
        {"t": _TENANT, "i": user.id},
    ).scalar_one()
    assert got is not None and len(str(got)) == len(_TOO_LONG_HASH), (
        f"`password_hash` 被静默截断到 {len(str(got or ''))} 字符"
    )


# ------------------------------------------------------------------ A4 collation


def test_the_username_key_folds_case_on_the_real_collation(book: SessionBook) -> None:
    """`uq_user_tenant_username` 在真库上**不分大小写**——`LOWER()` 因此是必需而不是装饰。

    四件事一发里出：

    1. 列的 collation 现量（口径写在 `rules/migrations.md`，这里读回它确实如此）。
    2. 同租户建 `alice` 再建 `ALICE` ⇒ **1062**。这一发是「两侧 `func.lower()`」那句的
       存在理由：库里本来就只有一个位置，SQLite 上却是两行，于是替身级用例读到的形状
       与生产相反——把 `LOWER()` 删掉，替身级**照样全绿**。
    3. 折叠之后登录侧仍然找得到那一行：`_read_user` 报 `Alice` 命中的是 alice 的 id。
    4. 末段量的是**尾部空白**：`utf8mb4_0900_*` 是 NO PAD 一族，`'alice   '` 不等于
       `'alice'`。所以 `authenticate` 里那两句 `strip()` 在真库上是承重的——不 strip，
       「alice ␣」就是一发 401，而 SQLite 上同样不匹配（两引擎在此同形，坏法不偏向谁）。
       这一发预期为 `None`；若它红了，说明库不是 0900 而是某个 PAD 排序规则，
       那 strip 之外还得再判一次尾部空白。
    """
    probe = book.make()
    collation = _rows(
        probe,
        f"select collation_name from information_schema.columns "
        f"where {_SCHEMA_SCOPE} and table_name = :t and column_name = :c",
        t="user",
        c="username",
    )
    assert str(collation[0][0]) == "utf8mb4_0900_ai_ci"

    session, alice = _seed_user(book, "alice", password_hash=hash_password("hunter2"))

    twin = book.make()
    tenant = twin.get(Tenant, _TENANT)
    assert tenant is not None
    with pytest.raises(IntegrityError) as raised:
        f.make_user(twin, tenant, "ALICE", password_hash=hash_password("other"))
        twin.commit()
    assert "1062" in str(raised.value.orig)
    twin.rollback()

    row = _read_user(session, tenant_id=_TENANT, username="Alice")
    assert row is not None and row.id == alice.id, "折叠之后登录侧反而找不到了"
    assert _read_user(session, tenant_id=_TENANT, username="alice   ") is None


# ------------------------------------------------------------------ A5 枚举窄读


def test_the_status_column_reads_back_its_name_not_ordinal(book: SessionBook) -> None:
    """`cast(User.status, String())` 在真库上回 `'active'` / `'left'`，不是序号。

    规矩 11 那半句「真 MySQL 由 `mysql.ENUM` 存序号、按名字读回」今天在替身级**不可证**：
    SQLite 存的就是文本。这一发还顺带钉住 `login.py` 停权判据的输入形状——它拿的是 `str`
    而比的是 `UserStatus.*.value`，一旦库里回的是序号，四档停权会整体失效而**不报警**：
    认不出的值走 `status_unrecognized` 那一支，方向是停权，于是「所有人都登不进来」
    会被读成「配置没问题」。

    末段把库里那一列的**定义**也读回来：它是 ENUM 而不是 varchar，且成员里有点名的两档。
    """
    session, active = _seed_user(book, "status-active", status=UserStatus.ACTIVE.value)
    _, left = _seed_user(book, "status-left", status=UserStatus.LEFT.value)
    assert active.id != left.id

    active_row = _read_user(session, tenant_id=_TENANT, username="status-active")
    left_row = _read_user(session, tenant_id=_TENANT, username="status-left")
    assert active_row is not None and left_row is not None
    assert active_row.status == UserStatus.ACTIVE.value
    assert left_row.status == UserStatus.LEFT.value
    assert not active_row.status.isdigit(), "读到的是序号而不是名字"
    assert not left_row.status.isdigit(), "读到的是序号而不是名字"

    definition = _rows(
        session,
        f"select column_type from information_schema.columns "
        f"where {_SCHEMA_SCOPE} and table_name = :t and column_name = :c",
        t="user",
        c="status",
    )
    column_type = str(definition[0][0])
    assert column_type.startswith("enum("), f"`user.status` 不再是 ENUM：{column_type}"
    assert "'active'" in column_type and "'left'" in column_type


# ------------------------------------------------------------------ A6 时间列


def test_expires_at_is_a_microsecond_datetime_without_offset(book: SessionBook) -> None:
    """`UTCDateTime` 在 MySQL 上是 `datetime(6)`，写入 naive UTC 读回逐字不差。

    精度（`fsp=6`）与「不带时区」两件事都要现量：变体类型在 SQLite 上退化成一枚
    `DATETIME`，于是「截到整秒」这种坏法在替身级看不见——而 `expires_at` 一旦截到秒，
    过期判据（`sessions.py` 用应用侧 `utc_now()` 比）会在临界那一秒给出两种答案。
    时区那一半是本仓反复出现的账：会话时区一偏，`NOW()` 与 naive UTC 的列差八小时，
    症状是「票刚发就过期」或「过期票永远有效」，两者都不报错。
    """
    probe = book.make()
    shape = _rows(
        probe,
        f"select data_type, datetime_precision from information_schema.columns "
        f"where {_SCHEMA_SCOPE} and table_name = :t and column_name = :c",
        t="user_session",
        c="expires_at",
    )
    assert str(shape[0][0]) == "datetime"
    assert int(str(shape[0][1])) == 6, f"`expires_at` 精度是 {shape[0][1]}，不是 6"

    session, user = _seed_user(book, "clock-shape", password_hash=hash_password("x"))
    issued = issue_session(session, tenant_id=_TENANT, user_id=user.id, ttl_seconds=3_600)
    session.commit()

    raw = session.execute(
        select(UserSession.expires_at).where(UserSession.id == issued.session_id)
    ).scalar_one()
    assert raw == issued.expires_at, f"时间往返漂移：{raw!r} != {issued.expires_at!r}"
    assert raw.utcoffset() is None, "库里带出了偏移量——那一列不该有"
    # 微秒位真的留住了（截到秒的写法在这一发上红，而不是等到临界那一秒才现形）
    assert raw.microsecond == issued.expires_at.microsecond


# ------------------------------------------------------------------ A7 rowcount


def test_revoking_twice_reports_false_and_the_real_engine_rowcount_is_zero(
    book: SessionBook,
) -> None:
    """规矩 12 在 `revoke_session` 上的那一格：重放不报错、不覆盖。

    **而这一发测不出「两种 `rowcount`」那一格**——它原本的归因是错的，见下面第 2 条。

    `tests/test_api_auth.py::test_a_second_logout_reports_false_and_writes_no_second_audit_row`
    的 docstring 把「MySQL 侧的读数」挂在本文件身上——就是这一发。三件事：

    1. 第一次撤销：`revoke_session` 回 `True`。
    2. 同一张票再发一次那条 UPDATE：`rowcount` 是 **0**。
       **本发初稿把那个 0 归因成「MySQL 报改变数」，那是错的，已在 P7 第二轮步 C' 撤掉**：
       那条语句的谓词带着 `revoked_at is null`，而第一次撤销已把该列写上值，于是它**匹配 0 行**——
       匹配数与改变数在这一发上是同一个 0，拿它当「两种坏法」的证据是空集上的断言。
       真正落在两者不同的那一批（匹配 1 而改变 0，即**写回同一个值**）的读数量在
       `tests/test_roster_mysql.py` 的归属那一发，它顺带否证了「MySQL 报改变数」这一整句：
       经本仓通路（SQLAlchemy 的 MySQL dialect 连接期硬 OR 上 `CLIENT.FOUND_ROWS`）
       报的是**匹配数**，裸 `pymysql` 才报改变数——**差别在客户端不在方言**。
       本发因此只证两件它自己承重的东西：重放不报错、服务层的布尔不来自 `rowcount`。
    3. 第二次经服务层的撤销回 `False`，且**没有覆盖** `revoke_reason`：
       谓词里的 `revoked_at IS NULL` 挡住了它（「因离职被撤」与「自己登出」是两件事）。
    """
    session, user = _seed_user(book, "twice", password_hash=hash_password("hunter2"))
    issued = issue_session(session, tenant_id=_TENANT, user_id=user.id, ttl_seconds=60)
    session.commit()

    assert revoke_session(session, raw_token=issued.raw_token, reason="logout") is True
    session.commit()

    probe = book.make()
    again = probe.execute(
        text(
            "update `user_session` set revoked_at = :n "
            "where token_digest = :d and revoked_at is null"
        ),
        {"n": utc_now(), "d": token_digest(issued.raw_token)},
    )
    # `Session.execute` 声明返回 `Result`，而 `rowcount` 只在 DML 的 `CursorResult` 上——
    # 当场判住而不是让类型放宽：那一发真不是 DML 时，本发的读数就没有意义
    assert isinstance(again, CursorResult)
    # 读数本体：那一发**匹配 0 行**，所以这里是 0。它对「匹配数 vs 改变数」是瞎的
    # （判据见 docstring 第 2 条）。留着是因为它另外证一件事：重放那条 UPDATE 不报错也不抛，
    # 1213 / 1062 一类的动静没有出现在幂等路径上。
    assert again.rowcount == 0, f"重放那条 UPDATE 不再匹配 0 行了：{again.rowcount}"
    probe.rollback()

    second = revoke_session(probe, raw_token=issued.raw_token, reason="disabled")
    probe.commit()
    assert second is False, "第二次撤销报成了真撤"

    reason = probe.execute(
        select(UserSession.revoke_reason).where(UserSession.id == issued.session_id)
    ).scalar_one()
    assert str(reason) == "logout", f"第二次撤销覆盖了原因：{reason!r}"
    assert read_session(probe, raw_token=issued.raw_token) is None


# ------------------------------------------------------------------ A8 整链真跑


def test_a_real_login_round_trip_issues_and_recalls_a_ticket(book: SessionBook) -> None:
    """真 InnoDB 上跑一遍 `authenticate` → `read_session` → `revoke_session`。

    这一发不为证任何新判据，它证的是**替身级那批用例跑的那条链在真库上不会断**：
    窄读（`cast` + 两侧 `lower`）、发票（同批 flush 会话行与审计行）、认票（摘要点查）、
    召回到人，四段各碰一次真 SQL 方言。跑不通时红话会长得像「代码有问题」，
    所以它的价值在跑通那一次。

    scrypt 在这里是**真算**（现行参数，本机一次约 0.074s——秒数是现量的，别当常数引用），
    本文件因此不是快档；真库那一跑本来也不进 `make test`。

    审计那一行同批断：它是「成功落 `audit_log`、失败只进日志」那条不对称在真库上的对照，
    也是 `audit_log` 第一次由登录链写入（步 B' 之后、名册端点之前）。字面值 `auth_login`
    钉在 `tests/test_api_auth.py`，这里只 import 常量——一个字面值只有一处冻结。
    """
    password = "correct-horse"
    session, user = _seed_user(book, "roundtrip", password_hash=hash_password(password))

    principal = authenticate(
        session,
        tenant_slug=_SLUG,
        username="RoundTrip",  # 折叠大小写那一族在真链上的样子
        password=password,
        ttl_seconds=120,
    )
    session.commit()
    assert principal.tenant_id == _TENANT
    assert principal.user_id == user.id

    probe = book.make()
    assert read_session(probe, raw_token=principal.session.raw_token) is not None
    actions = [
        str(action)
        for (action,) in probe.execute(select(AuditLog.action).where(AuditLog.tenant_id == _TENANT))
    ]
    assert actions == [LOGIN_ACTION], f"审计形状不是「一次登录一行」：{actions}"

    assert revoke_session(probe, raw_token=principal.session.raw_token, reason="logout") is True
    probe.commit()
    assert read_session(probe, raw_token=principal.session.raw_token) is None
