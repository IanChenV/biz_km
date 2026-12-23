r"""冷启动引导 CLI 在真 MySQL 8.4 上的读数（默认 skip）。

`tests/test_process_bootstrap.py` 与 `tests/test_roster_seed.py` 全在真文件 SQLite + 假引擎上跑，
验的是**接口形状**（旗标集合、退码归属、口令三面不外泄、闸串次序、复用判定）。本文件一条都不
重复，只取 SQLite 结构性给不出的读数——每一发旁边点名「为什么替身级出不来」：

1. **CLI 不碰 DDL**（计划里的第 1、2 两格合成一发）。判据是**两个面积**而不是一枚版本号：
   `alembic_version` 只证「没登记新迁移」，挡不住「模型加了一列而迁移没写」——那一族由
   `tests/test_migrations.py` 的离线双流比对管，而它比对的是**我们生成的文本**，
   不是库里此刻真建出了什么，所以同一次跑之前之后各取一发 `information_schema` 的表/列/索引数
   （索引那一格 distinct 的键是 `表名.索引名` 而不是索引名单独，理由与那两代读数在 `_footprint`）。
   替身级这两发**结构性出不来**：那批用例走 `create_all`，库里根本没有 `alembic_version` 这张表。
2. **schema 未升到 head 时 CLI 的下场**。替身级的假引擎永远是刚 `create_all` 完的形状，
   于是「表在、列不在」这一族在替身级**不存在**——`0007_auth_session` 给 `user` 加的是
   **可空列** `password_hash`，可空意味着「不报错地缺席」是它的默认坏法。
   这里拿一台真停在 `0006_im_layer_removed` 的库跑一次 CLI，取三件事：退 2、话术指回
   `make migrate`、**库里零行**（`seed_root_bundle` 只 flush，那发失败的 INSERT 带着同事务里
   已 flush 的租户与部门一起被丢掉——这是「一次引导是一个原子单位」唯一可实测的形式）。
3. **重放不改凭据**。替身级证的是「第二次没新建行」；这里读的是库里那一串字节。
   `scrypt` 每次带新盐 ⇒ 两次散列必然给出两个不同的串，所以「串不变」直接等于「没重算」，
   而不是「又算了一遍一样的」这种巧合。
4. **死锁确被打开**。整步的验收项本体，且必须**带对照格**：
   「CLI 落下了一行 `user`」与「CLI 落下了一行**能被角色闸认出的** `user`」是两个命题，
   前者用手工 INSERT 也能造出来，于是只有第一格的验收等于没验收。
5. **停最后一枚超管那发的锁形状**。`users.py:_live_super_admin_ids` 的 docstring 自己写着
   「不取锁的读法在两个并发 PUT 上各自数到 2 于是都放行，写完剩 0」，而它下面那句是
   「锁行为与撞不撞 1213 在替身级出不来」。**那一格在这里现量**，拆成两发：
   一发 engineered overlap（持有者不提交 ⇒ 对面必须卡住，归因唯一），一发真并发（不变式本体，
   靠一枚起跑屏障把两发压到同一时刻出发——没这枚屏障那一发测的是串行，见该发 docstring）。
   钉的是不变式而不是错误号——「租户里至少还剩一枚现役超管」才是这条判据存在的理由，
   红在哪一枚错误号只是它的机制（步 AE 先例：不加新码、只登记暴露面）。

**夹具的三处非常规形状**，各因为一件事：

- **清理范围由 slug 解析，不由整数 id 指定**：`seed.py` 让数据库自增分配 `tenant.id`，
  本文件挑不了它。这是本档与其余真库文件在夹具上唯一的形状差。
- **每次真正跑 CLI 之前再断一次「CLI 会连的那台库就是本发要的那台」**：`get_settings()` 是
  `@lru_cache(maxsize=1)` 的进程全局单值，而 `bootstrap.main` 读的是它、不是本文件建的引擎——
  清缓存这步漏掉，引导就会写进 `.env` 里那台库（判据 `grep -n lru_cache src/kb/core/config.py`）。
  **这句不是预防性的写法**：2026-12-17 首跑它当场拦住一次——B2 用 `os.environ.pop` 还原环境变量，
  把 `MYSQL_DATABASE` 整个摘掉，于是 `Settings()` 退回 `.env` 里那台 `kb`，第 3~6 发全红在
  「拒绝跑」而不是写错库。B2 因此换成 `monkeypatch.setenv`（还原由框架负责，不留手写 restore）。
- **不建库也不删库**：`KB_BOOTSTRAP_SUBHEAD_DB` 未配置就 skip 那一发，配置了也只在它**确实停在
  head 之前**时跑。**那条裸词判据只能数文件，不能拿来主张「命中为空」**：
  `grep -rni "drop database" tests/` 今天命中**两份**文件，本文件那一处**就是本句**，
  另一处是 `tests/test_api_documents_race_rustfs.py` 末尾那句「不擅自删库」——
  命令抓到写下它时要排除的东西，属本仓「判据自污染」那一族（名单与计数在
  `docs/progress/p7-round2.md`）。判定本身不变，是**零可执行语句**：真库文件里的 DDL 只有
  `command.upgrade` / `command.downgrade`（判据 `grep -rn "command\.\(upgrade\|downgrade\)" tests/`
  现量 9 处 / 5 份文件，其中一处是本句自己，剥掉即 8 处），动的是 schema 不是库，
  仓里没有测试自建库的先例。
- **sub-head 那台库有双重身份**（2026-12-17 起在档，不在本轮修）：反例跑在 `kb_p7r2` 上，
  而那台同时是步 A'-2 双流读数的库。今天它仍停在 `0006_im_layer_removed`，判据是把 CLAUDE.md
  「容器在册」那条 `SHOW DATABASES` 换成 `-D kb_p7r2 -e "select version_num from alembic_version"`
  ——**所以这一发今天是真跑的，不是 skip**。谁把双流复跑指到同一台，它就悄悄退回 skip；
  处置是把这句话写在这里而不是另建一台（新建库要用户明说，同上一条）。

跑法（口令取法见 `.claude/rules/environment.md`；两枚库都由 root 建好并 grant 全权）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=kb_p7r4 \
      KB_BOOTSTRAP_SUBHEAD_DB=kb_p7r2 \
      uv run pytest tests/test_bootstrap_mysql.py -q --no-cov -rs

`mysql8_engine` 那两道 skip（没配口令 / 不是 8.x）在本档**仍是 skip 而不是 fail**——
看 passed 数不要看退出码（规矩 24）。
"""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from kb.core.config import Settings, get_settings
from kb.core.errors import ConflictError, PermissionDeniedError
from kb.db.models import (
    AuditLog,
    Department,
    DepartmentClosure,
    DepartmentMembership,
    Tenant,
    User,
    UserSession,
)
from kb.db.models.enums import UserStatus
from kb.processes.bootstrap import EXIT_OK, EXIT_UNAVAILABLE, main
from kb.services.acl.guards import require_role_admin
from kb.services.auth.login import authenticate
from kb.services.roster import create_user, update_user
from mysql_race_support import SessionBook, ThreadCall, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]

#: 引导落下的租户靠这一枚串找回。断言里出现的登录名同样按小写写——`users.py` 口径三
#: 把 username 归一化成小写，写 `Root-Admin` 会让回读那一发对不上。
_SLUG = "p7r3-bootstrap"
_SUBHEAD_SLUG = f"{_SLUG}-subhead"
#: 跟着 head 走，且**不只是登记**：第 1 发拿它当「夹具这台库确实在 head」的前置，
#: 第 2 发拿它判「sub-head 那台库已经追平就 skip」。加一枚迁移不改它，两发会分别红在
#: 「基线不成立」与「反例跑成功」，而不是红在各自的判据上——所以这一枚与
#: `tests/test_migrations_mysql.py:_REVISION_AT_HEAD` 是同一批要同批改的字面量。
_HEAD_REVISION = "0009_qa_message_request_id"
_ROOT_USERNAME = "root-admin"

#: 三枚都超过 `password_length_issue` 的下界（12）。`_OTHER_PASSWORD` 只服务第 3 发：
#: 用它重跑一次，若「重跑时口令参数被忽略」那条分支坏了，库里那串就会被新盐新串顶掉。
_PASSWORD = "bootstrap-real-84-schema"
_OTHER_PASSWORD = "bootstrap-replayed-different"
_SECOND_PASSWORD = "second-admin-password"

#: 行锁超时。第 5 发等的是 InnoDB **行锁**（`innodb_lock_wait_timeout`），
#: 不是 `tests/test_auth_mysql.py` 那枚元数据锁（`lock_wait_timeout`）——两个变量名差一个词而
#: 行为不同，拿错的那个会把「两秒等满」量成「二十几秒等满」（该文件模块头同一条踩坑）。
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

_LOCK_TIMEOUT_ERRNO = 1205
_DEADLOCK_ERRNO = 1213
_LOCK_ERRNOS = frozenset({_LOCK_TIMEOUT_ERRNO, _DEADLOCK_ERRNO})

#: 第 6 发那枚起跑屏障的等待上限。**必须大于** `_LOCK_WAIT_SECONDS`：屏障只负责让两发同时出发，
#: 而它们出发之后各自还会等锁，等到 1205 是那一发的正常结局之一。把它设成小于锁超时，
#: 「对面还在等锁」就会被翻译成 `BrokenBarrierError`，量具自己先把要测的形状抹掉。
_BARRIER_TIMEOUT_SECONDS = 8

#: `information_schema` 那三张视图都带 `table_schema` 列，所以一处范围谓词三发共用。
_SCHEMA_SCOPE = "table_schema = database()"

#: 夹具该连的那台库。模块导入期取，与 `mysql8_engine` 读同一套 `MYSQL_*` 环境变量。
_MAIN_DB = str(Settings().mysql_database)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    eng = mysql8_engine(lock_wait_seconds=_LOCK_WAIT_SECONDS, statement=_LOCK_WAIT_STATEMENT)
    database = str(eng.url.database or "")
    if database in ("", "kb"):
        pytest.skip(
            f"MYSQL_DATABASE 指向 {database!r}：本文件会跑 alembic upgrade head 并真落一次引导，"
            "只允许指已升到 head（或可被升到 head）的 scratch 库"
        )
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
    _wipe_slug(eng, _SLUG)


def _wipe_slug(eng: Engine, slug: str) -> None:
    """只删一枚 slug 名下的行。表名与列名都是本文件写死的字面量，不是外来输入。

    租户 id 必须先查再删：引导落下的那枚 id 由数据库自增给出（见模块头），
    所以「清理范围」只能由 slug 定义。查不到就当没有——用例可能死在任何一句断言之上。
    次序按外键倒着走：会话与审计先撤，再是边与闭包，然后部门与人，最后是租户本身。
    """
    with eng.begin() as conn:
        tenant_id = conn.execute(
            text("select id from tenant where lower(slug) = :s"), {"s": slug}
        ).scalar()
        if tenant_id is None:
            return
        scoped = {"t": int(tenant_id)}
        for model in (
            UserSession,
            AuditLog,
            DepartmentMembership,
            DepartmentClosure,
            Department,
            User,
        ):
            conn.execute(text(f"delete from {model.__tablename__} where tenant_id = :t"), scoped)
        conn.execute(text("delete from tenant where id = :t"), scoped)


def _alembic_version(session: Session) -> str | None:
    return session.execute(text("select version_num from alembic_version")).scalar()


def _schema_count(bind: Engine, view: str, expression: str | None) -> int:
    """`information_schema.<view>` 在本库的行数（给了 expression 则数 distinct）。"""
    target = "count(*)" if expression is None else f"count(distinct {expression})"
    statement = text(f"select {target} from information_schema.{view} where {_SCHEMA_SCOPE}")
    with bind.connect() as conn:
        return int(conn.execute(statement).scalar_one())


def _footprint(bind: Engine) -> tuple[int, int, int]:
    """库里此刻的 `(表数, 列数, distinct 索引数)`。

    两处口径必须点名，否则这一发量的是错觉：

    - 索引取 **distinct 名字**而不是行数：复合索引在 `statistics` 里按列占多行，
      加一列会让「面积」跳两格，把「有没有动 DDL」读成噪声。
    - distinct 的键是 **`表名 + 索引名`** 而不是索引名单独：每张 InnoDB 表都有一个叫
      `PRIMARY` 的索引，只数 `index_name` 会把整库的 `PRIMARY` 折成一格。本文件第一版就是这么
      量的，读数 89 而 A'-3a 在册的 distinct 口径是 105——那个差额不是库变了，是量具换了。
      改对之后两格才可比。
    """
    return (
        _schema_count(bind, "tables", "table_name"),
        _schema_count(bind, "columns", None),
        _schema_count(bind, "statistics", "concat(table_name, '.', index_name)"),
    )


def _tenant_id(session: Session) -> int:
    """按 slug 找回引导落下的那枚租户 id。找不到即夹具或引导本身坏了，直接红。"""
    value = session.scalar(select(Tenant.id).where(func.lower(Tenant.slug) == _SLUG))
    assert value is not None, f"库里没有 slug 为 {_SLUG} 的租户：引导那一发没落在这台库上"
    return int(value)


def _run_cli(
    capsys: pytest.CaptureFixture[str],
    *,
    slug: str = _SLUG,
    username: str = _ROOT_USERNAME,
    password: str = _PASSWORD,
    expected_database: str = _MAIN_DB,
) -> tuple[int, str, str]:
    """真的跑一次 `bootstrap.main`。

    只注入 `password_reader` 这一枚缝——其余（`get_settings` → 引擎 → 会话）全走生产默认，
    否则这一发就退化成替身级那一族。前后各清一次 `get_settings` 缓存：不清的话 CLI
    可能读到别的测试文件早先缓存下来的 DSN，而那句安全绳断言也会跟着对错了对象。
    """
    get_settings.cache_clear()
    try:
        resolved = get_settings().mysql_database
        assert resolved == expected_database, (
            f"CLI 会连 {resolved!r} 而本发要它连 {expected_database!r}：破坏范围不受控，拒绝跑"
        )
        code = main(
            ["--tenant-slug", slug, "--username", username],
            password_reader=lambda _prompt: password,
        )
    finally:
        get_settings.cache_clear()
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _errno(error: BaseException | None) -> int | None:
    """从异常里取 MySQL 错误号；取不到回 `None`（成功那一支就是 `None`）。

    1205 与 1213 同为 `OperationalError`，只看类型会把相反结论混成一件事
    （`tests/test_ingest_dedupe_mysql.py` 同一条口径），所以这里只认错误号。
    """
    if error is None:
        return None
    args = getattr(getattr(error, "orig", None), "args", ())
    if args and isinstance(args[0], int):
        return int(args[0])
    match = re.search(r"\((\d{3,5}),", str(error))
    return int(match.group(1)) if match else None


def _report(line: str) -> None:
    """读数出口（同 `mainline_stack_support.report` 的取舍：print，不进 `logging`）。"""
    print(f"[bootstrap] {line}")


def _end_snapshot(session: Session) -> None:
    """结束当前事务，让下一发读看到别人**已经提交**的那一行。

    这是本文件第一版的真库读数教给它的：`probe` 在 `_add_super_admin` 之前就读过库，
    于是它的一致性快照停在那之前，第二次数超管只数到一枚——红话长得像「夹具写坏了」，
    实际是 InnoDB 的默认隔离级别正常工作（规矩 15 那一族的另一半：那条讲的是 identity map
    挡不住别人已改完，这一条讲的是快照也挡不住）。真库上量到、SQLite 上出不来，
    因为假引擎那批用例每次都是新连接。
    """
    session.rollback()


def _live_super_ids(session: Session, tenant_id: int) -> frozenset[int]:
    """**不带锁**地数现役超管——只用来复核别人写下的结论，不参与任何判定通路。

    刻意不复用 `users._live_super_admin_ids`：那一发是 `FOR UPDATE` 的，拿它当探针会在读完之后
    自己把范围锁住，把「有没有剩下人」这个读数变成一次干预。
    """
    rows = session.execute(
        select(User.id).where(
            User.tenant_id == tenant_id,
            func.lower(User.role) == "super_admin",
            func.lower(User.status) == UserStatus.ACTIVE.value,
            User.deleted_at.is_(None),
        )
    ).all()
    return frozenset(int(row[0]) for row in rows)


def _stop_attempt(
    session: Session, tenant_id: int, *, user_id: int, operator_id: int, commit: bool = True
) -> BaseException | None:
    """跑一发「停掉某人」的 PUT，回异常而不是抛：并发格里对面那条线程的失败形状就是读数。

    `role` 传 `super_admin`（与库里相等）是**承重的**：`update_user` 只在提交值与前态不等时
    才补 `require_role_admin`，写别的档就把这一发变成了角色闸的测试而不是停权的测试。

    `commit=False` 服务第 5 发：那一发的形状是「持有者**还占着锁**」，一提交锁就放了，
    对面根本不会卡住——所以它是本文件里唯一一处「提交与否属于被测语义」而不是「忘了提交」。
    """
    try:
        update_user(
            session,
            tenant_id=tenant_id,
            operator_id=operator_id,
            user_id=user_id,
            display_name=None,
            role="super_admin",
            status=UserStatus.DISABLED,
            primary_dept_id=None,
        )
        if commit:
            session.commit()
    except BaseException as exc:  # 交回主线程判定，不是吞错
        return exc
    return None


# --------------------------------------------------------- 1 CLI 不动 DDL（两格合一）


def test_the_cli_lands_no_ddl_and_the_database_stays_at_head(
    book: SessionBook, capsys: pytest.CaptureFixture[str]
) -> None:
    """跑一次成功引导，前后各量一发版本与面积：三个数与一枚串逐字不变。

    计划把这一格拆成「正面」与「面积」两发，这里合成一发是有意的：**同一个测量对象**
    （一次 CLI 调用）两个断言面，合成之后红话仍分得开（版本那条与面积那条各断各的）。
    面积必须与版本号并列的理由：`alembic_version` 只说明登记链没动，而本步的模型改动是
    **零**——真正的风险形状是「有人给某个模型加了列却忘了写迁移」，那在版本号上完全无痕。
    """
    probe = book.make()
    version_before = _alembic_version(probe)
    assert version_before == _HEAD_REVISION, (
        f"夹具这台库停在 {version_before!r}，不是 head：「零迁移」那两格因此没有基线"
    )
    footprint_before = _footprint(book._engine)  # 面积量具要的是引擎，不参与任何锁的持有

    code, out, err = _run_cli(capsys)
    assert code == EXIT_OK, f"引导没跑成（退 {code}）：{err}"
    assert "引导完成" in out

    reader = book.make()
    assert _alembic_version(reader) == version_before, "引导改动了登记版本：CLI 偷跑了迁移"
    after = _footprint(book._engine)
    assert after == footprint_before, (
        f"库的面积从 {footprint_before} 变成 {after}——CLI 动了 DDL，而步 D' 的裁定是零迁移"
    )
    _report(f"head={version_before} 面积 前={footprint_before} 后={after}")


# ------------------------------------------------------------ 2 schema 未升到 head


def test_a_sub_head_database_refuses_the_cli_before_writing_anything(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """库停在 `0006_im_layer_removed` 时跑 CLI：退 **2**、话术指回 `make migrate`、零行落下。

    三件事里最要紧的是第三件：**库里零行**。`seed_root_bundle` 只 flush，租户与部门那两行
    早已在事务里；失败必须把它们一起带走。否则「失败的那次引导」会在库里留下一个没有管理员的
    空租户——那比失败本身糟，因为下一次重跑会判成「租户已存在，复用」，于是错误被永久埋掉。

    这一发不吃 `book` 夹具（它跑在另一台库上），所以也就没有「主库必须先升到 head」的前置。
    """
    subhead = os.environ.get("KB_BOOTSTRAP_SUBHEAD_DB", "").strip()
    if not subhead:
        pytest.skip(
            "未配置 KB_BOOTSTRAP_SUBHEAD_DB：这一发需要一台停在 head 之前的库"
            "（本轮跑法传的是 kb_p7r2，它同时是步 A'-2 双流读数的库，位置会随那边复跑而变）"
        )
    if subhead == _MAIN_DB:
        pytest.skip(f"KB_BOOTSTRAP_SUBHEAD_DB 与主库同名（{subhead!r}）：这一发要的是另一台")

    old = create_engine(
        Settings().model_copy(update={"mysql_database": subhead}).mysql_sync_dsn,
        poolclass=NullPool,
        future=True,
    )
    try:
        with old.connect() as probe:
            version = probe.execute(text("select version_num from alembic_version")).scalar()
        if version == _HEAD_REVISION:
            pytest.skip(
                f"{subhead} 已在 head：反例要的是失败形状，而跑成功会把一个租户写进它。"
                "这台库往往同时是双流读数的库，被那边复跑一次就悄悄退回 skip"
                "——双重身份写在模块头「sub-head 那台库有双重身份」那条 bullet"
            )

        # 用 monkeypatch 而不是手写 `os.environ[...] = …` + `finally: pop(...)`。
        # 本文件第一版就是那样写的，而 `pop` 把变量**整个摘掉**，于是 `Settings()` 退回
        # `.env` 里那台 `kb`，其后每一发的 CLI 都会往主栈库写——是 `_run_cli` 那句安全绳
        # 当场把它拦下来的（2026-12-17 首跑：第 3~6 发全红在 `CLI 会连 'kb'`）。
        monkeypatch.setenv("MYSQL_DATABASE", subhead)
        get_settings.cache_clear()
        code, _out, err = _run_cli(capsys, slug=_SUBHEAD_SLUG, expected_database=subhead)
        get_settings.cache_clear()

        assert code == EXIT_UNAVAILABLE, (
            f"停在 {version!r} 的库上 CLI 退了 {code}——「基础设施」那一档没接住缺列"
        )
        assert "make migrate" in err, f"话术没指回迁移：{err!r}"
        assert "1054" not in err and _SUBHEAD_SLUG not in err, (
            f"CLI 把原始错误号或库内坐标吐给了运维：{err!r}"
        )

        with old.connect() as conn:
            landed = int(
                conn.execute(
                    text("select count(*) from tenant where lower(slug) = :s"),
                    {"s": _SUBHEAD_SLUG},
                ).scalar_one()
            )
        assert landed == 0, "失败的引导在库里留下了租户行：半途状态没被回滚掉"
        _report(f"sub-head={version} 退码={code} 落库租户行={landed} stderr={err.strip()!r}")
    finally:
        _wipe_slug(old, _SUBHEAD_SLUG)
        old.dispose()


# ---------------------------------------------------------------- 3 重放不改凭据


def test_replaying_the_cli_creates_nothing_and_keeps_the_password(
    book: SessionBook, capsys: pytest.CaptureFixture[str]
) -> None:
    """同一条命令跑第二遍（换了口令）：退 0、行数一字不变、库里那串散列**没被重算**。

    运维的恢复手段就是重跑（`seed.py` 口径二明写），所以这条通路上的静默改凭据，
    代价是「引导成功了而谁也都登不进来」。替身级那一族把它测成了「没新建行」，
    而**没新建行**与**没改已有行**是两件事——只有读库里那串字节才分得开。
    """
    first_code, first_out, first_err = _run_cli(capsys, password=_PASSWORD)
    assert first_code == EXIT_OK, f"第一发就没跑成：{first_err}"
    assert "本次新建：department、tenant、user" in first_out, f"首跑的回执不对：{first_out}"

    probe = book.make()
    tenant_id = _tenant_id(probe)
    before = _row_shape(probe, tenant_id)
    hash_before = probe.execute(
        select(User.password_hash).where(User.tenant_id == tenant_id)
    ).scalar_one()
    assert hash_before and str(hash_before).startswith("scrypt$"), (
        f"落库的口令串不是在册那个自描述串形：{str(hash_before)[:16]!r}"
    )

    second_code, second_out, second_err = _run_cli(capsys, password=_OTHER_PASSWORD)
    assert second_code == EXIT_OK, f"重跑那一发退 {second_code}：{second_err}"
    assert "本次新建：无" in second_out, f"重跑声称建了东西：{second_out}"

    reader = book.make()
    assert _row_shape(reader, tenant_id) == before, "重跑改变了行数"
    hash_after = reader.execute(
        select(User.password_hash).where(User.tenant_id == tenant_id)
    ).scalar_one()
    assert str(hash_after) == str(hash_before), (
        "重跑用新口令顶掉了库里那串——运维抄下来的凭据从此失效"
    )


def _row_shape(session: Session, tenant_id: int) -> tuple[int, int, int, int]:
    """`(租户数, 部门数, 用户数, 闭包数)`。按租户取，不看全表——别家的行不是本文件的读数。"""
    return (
        _count(session, Tenant, Tenant.id == tenant_id),
        _count(session, Department, Department.tenant_id == tenant_id),
        _count(session, User, User.tenant_id == tenant_id),
        _count(session, DepartmentClosure, DepartmentClosure.tenant_id == tenant_id),
    )


def _count(session: Session, model: object, *predicates: object) -> int:
    statement = select(func.count()).select_from(model)  # type: ignore[arg-type]
    for predicate in predicates:
        statement = statement.where(predicate)  # type: ignore[arg-type]
    return int(session.scalar(statement) or 0)


# ------------------------------------------------------------------ 4 死锁被打开


def test_the_cli_unlocks_the_cold_start_and_only_the_super_role_unlocks_it(
    book: SessionBook, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI 落下的人能**真登录**并建出第二个人；而手工写进去的一枚 `kb_admin` 建不出。

    第三格是这条判据的反面，也是它真正的牙：一行 `kb_admin` 在场，`require_role_admin` 仍然拒——
    **解开死锁的是那一档角色而不是那行记录**。这正是 `seed.py` 坚持显式写 `role=super_admin`
    而不吃列默认 `member` 的理由（不吃的那一档症状是「引导退 0、建第二个人时 403」）。

    替身级这一族全是替身：`authenticate` 里的 scrypt 校验、`user_session` 落库、
    角色闸那次窄读，在 SQLite 上验的是调用顺序，而不是这台库上真登得进来。
    """
    code, _out, err = _run_cli(capsys)
    assert code == EXIT_OK, f"引导失败：{err}"

    probe = book.make()
    tenant_id = _tenant_id(probe)
    root_id = _only_user_id(probe, tenant_id)

    logged = book.make()
    principal = authenticate(
        logged,
        tenant_slug=_SLUG,
        username=_ROOT_USERNAME,
        password=_PASSWORD,
        ttl_seconds=600,
    )
    logged.commit()
    assert (principal.tenant_id, principal.user_id) == (tenant_id, root_id), (
        "真登录给出的坐标与库里那行不一致"
    )

    worker = book.make()
    created = create_user(
        worker,
        tenant_id=tenant_id,
        operator_id=root_id,
        username="second-admin",
        password=_SECOND_PASSWORD,
        role="kb_admin",
    )
    worker.commit()
    assert created.user_id, f"引导之后仍然建不出第二个人：{created}"
    assert created.role == "kb_admin", f"建号回执的档位与提交值不同：{created.role}"

    hand = book.make()
    hand.add(
        User(
            tenant_id=tenant_id,
            username="hand-kb-admin",
            role="kb_admin",
            status=UserStatus.ACTIVE,
        )
    )
    hand.commit()
    hand_id = int(
        hand.scalar(
            select(User.id).where(User.tenant_id == tenant_id, User.username == "hand-kb-admin")
        )
    )
    with pytest.raises(PermissionDeniedError) as refused:
        require_role_admin(hand, tenant_id=tenant_id, user_id=hand_id)
    detail = refused.value.detail or {}
    assert detail.get("reason") == "insufficient_role", (
        f"手工写的 kb_admin 过得了角色闸，或拒在了别的原因上：{detail}"
    )


def _only_user_id(session: Session, tenant_id: int) -> int:
    """引导刚跑完时该租户应只有一个人；不止一个说明夹具的清理范围漏了表。"""
    ids = session.execute(select(User.id).where(User.tenant_id == tenant_id)).all()
    assert len(ids) == 1, f"引导之后库里有 {len(ids)} 枚用户，夹具的清场没有生效"
    return int(ids[0][0])


# ---------------------------------------------------------- 5 计数读真的取了范围锁


def test_the_super_admin_count_read_blocks_a_concurrent_stop_attempt(
    book: SessionBook, capsys: pytest.CaptureFixture[str]
) -> None:
    """一发未提交的停权 PUT 必须把对面的停权 PUT **卡住**：那条 `FOR UPDATE` 的存在证明。

    `users.py:_live_super_admin_ids` 那句「锁行为与撞不撞 1213 在替身级出不来」在这里落地。
    形状是 engineered overlap——持有者**不提交**，所以「对面卡住」与行锁有唯一归因；
    拿两条同时启动的线程量不到这一点（谁先抢到、抢多久都不受控，那是第 6 发的靶子）。

    `user` 表除主键外只有 `uq_user_tenant_username (tenant_id, username)`，**没有 role 索引**，
    所以那发计数读沿 `tenant_id` 前缀扫该租户全部用户并取 next-key 锁——「卡住」因此发生在
    **范围**上而不是那一行上，与 `resolve_user` 的 PK 锁不是一回事。本发只证它真阻塞，
    不主张已量到 gap 的精确形状。
    """
    code, _out, err = _run_cli(capsys)
    assert code == EXIT_OK, f"引导失败：{err}"

    probe = book.make()
    tenant_id = _tenant_id(probe)
    root_id = _only_user_id(probe, tenant_id)
    other_id = _add_super_admin(book, tenant_id, root_id, "second-super")
    _end_snapshot(probe)
    assert _live_super_ids(probe, tenant_id) == frozenset({root_id, other_id})

    holder = book.make()
    held = _stop_attempt(holder, tenant_id, user_id=root_id, operator_id=other_id, commit=False)
    assert held is None, f"持有者这一发自己就红了：{held!r}"

    waiter = book.make()
    racing = ThreadCall(
        lambda: _stop_attempt(waiter, tenant_id, user_id=other_id, operator_id=root_id),
        name="second-stopper",
    ).start()
    assert racing.alive, "对面没有卡在范围锁上：那发计数读根本没取锁，口径八的串行化前提不成立"
    racing.finish()
    outcome = racing.value
    number = _errno(outcome)
    _report(
        f"范围锁交叠：等满 {racing.elapsed:.2f}s "
        f"errno={number if number is not None else '无'} "
        f"type={type(outcome).__name__ if outcome is not None else '落地'}"
    )
    assert outcome is not None, "持有者未提交时对面竟然写成功了：那发计数读没有取锁"
    assert number in _LOCK_ERRNOS, (
        f"红的是 {number} 而不是锁类错误：本格的归因要重写（连接层？驱动层？）"
    )
    assert abs(racing.elapsed - _LOCK_WAIT_SECONDS) < 3.0, (
        f"等了 {racing.elapsed:.2f}s 而锁超时设的是 {_LOCK_WAIT_SECONDS}s：等的可能不是行锁"
    )

    waiter.rollback()
    holder.rollback()
    reader = book.make()
    assert _live_super_ids(reader, tenant_id) == frozenset({root_id, other_id}), (
        "两发都回滚了而库里少了一枚超管：那两句写不在同一个事务里"
    )


def _add_super_admin(book: SessionBook, tenant_id: int, operator_id: int, username: str) -> int:
    """再落一枚现役超管并返回其 id——第 5、6 两发的夹具都需要「恰好两枚」。"""
    maker = book.make()
    created = create_user(
        maker,
        tenant_id=tenant_id,
        operator_id=operator_id,
        username=username,
        password=_SECOND_PASSWORD,
        role="super_admin",
    )
    maker.commit()
    return int(created.user_id)


# ---------------------------------------------------------- 6 真并发不摧毁最后那把钥匙


def test_a_real_race_never_leaves_the_tenant_without_a_super_admin(
    book: SessionBook, capsys: pytest.CaptureFixture[str]
) -> None:
    """租户恰好两枚超管，两发 PUT 各停对方、真并发：结束时**至少还剩一枚**。

    为什么必须恰好两枚：判据是「数出来的人恰好只剩目标自己」才拒，三枚时两发各自数到 3
    都放行而租户仍有活人——那**不是**这条判据要拦的事。恰好两枚才落在「都放行 ⇒ 归零」上，
    而不可逆的那一格正是归零（没人再能过 `require_role_admin`，恢复要直写 MySQL）。

    可接受的结局有三种，只有一种不可接受：

    - 一发落地、另一发拿 1205 / 1213 ⇒ 范围锁起了作用；
    - 一发落地、另一发拿 409 `last_super_admin_refused` ⇒ **这是串行化确实发生的正证**：
      输的那一发在锁后重读时数到的已经是 1，它走的正是交付 C 新立的那支判据；
    - 两发都被锁判死（1205 / 1213）⇒ 一枚没停掉，也安全。
    - **两发都落地** ⇒ 判据失效、租户归零。本发唯一硬断的那件事。

    错误号分布进台账不进断言（号码是**机制**读数，「还剩几个人能登进来」才是判据要守的东西）。
    步 AE 先例：不加新码、只登记暴露面——裸 `OperationalError` 越过 pydantic 即 500，
    与「服务端真坏了」同形。

    **那枚屏障是这一发成立的前提，不是讲究的写法。** 本文件第一版没有它，两发直接先后
    `ThreadCall.start()`，读数 0.022s / 0.021s——两个数几乎相等且都小到一个发没等过另一发的
    量级，说明第二发是在第一发**提交之后**才开始取范围锁的：那一刻测到的是「串行跑对了」，
    不是「并发跑对了」，而这正是本发唯一要测的东西。屏障让两发同时越过起跑线，
    耗时的差额因此第一次有了含义（对面等锁就等得久）。断屏障那条不静默放过：它意味着
    另一发根本没跑到起跑线，那一发就退化回了上面那个假读数。
    """
    code, _out, err = _run_cli(capsys)
    assert code == EXIT_OK, f"引导失败：{err}"

    probe = book.make()
    tenant_id = _tenant_id(probe)
    root_id = _only_user_id(probe, tenant_id)
    other_id = _add_super_admin(book, tenant_id, root_id, "duelling-super")
    _end_snapshot(probe)
    assert len(_live_super_ids(probe, tenant_id)) == 2, "夹具没有恰好两枚现役超管"

    first = book.make()
    second = book.make()
    gate = threading.Barrier(2)

    def _race(session: Session, *, user_id: int, operator_id: int):
        gate.wait(timeout=_BARRIER_TIMEOUT_SECONDS)
        return _stop_attempt(session, tenant_id, user_id=user_id, operator_id=operator_id)

    call_a = ThreadCall(
        lambda: _race(first, user_id=root_id, operator_id=other_id), name="stop-root"
    ).start()
    call_b = ThreadCall(
        lambda: _race(second, user_id=other_id, operator_id=root_id), name="stop-other"
    ).start()
    call_a.finish()
    call_b.finish()

    outcomes = (call_a.value, call_b.value)
    # `ThreadCall` 不回显它自己的 name（构造参数存进了私有字段），所以标签在本文件写一遍。
    _report(
        "双并发各停一枚超管："
        + " / ".join(
            f"{label} {call.elapsed:.3f}s errno={_errno(out) or '无'} "
            f"type={type(out).__name__ if out is not None else '落地'}"
            for label, call, out in zip(
                ("停root", "停对手"), (call_a, call_b), outcomes, strict=True
            )
        )
    )
    for out in outcomes:
        if out is None:
            continue
        assert not isinstance(out, threading.BrokenBarrierError), (
            f"另一发没跑到起跑线，本发退化成串行读数：{out!r}"
        )
        if isinstance(out, ConflictError):
            assert (out.detail or {}).get("reason") == "last_super_admin_refused", (
                f"输的那一发落进了别的 reason：{out.detail}"
            )
            continue
        assert _errno(out) in _LOCK_ERRNOS, f"输的那一发红在非锁类错误上：{_errno(out)} {out!r}"

    reader = book.make()
    survivors = _live_super_ids(reader, tenant_id)
    assert survivors, "并发两发都停成功了：租户一枚现役超管都不剩，那条范围锁没兜住不可逆那一格"
    _report(f"结束时仍在册的超管 id={sorted(survivors)}")
