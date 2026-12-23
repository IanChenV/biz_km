r"""问答历史两枚读端在真 MySQL 8.4 上的读数（默认 skip）。

`tests/test_api_qa_sessions.py` 那批跑在 SQLite 文件库 + `TestClient` 上，钉的是**契约形状**：
归属四支同一句 404、三族游标方向、`meta` 五枚键、脏枚举原样交出、JSON 认不出交 `null`。
本文件一条都不重复，只取 SQLite 结构性给不出的读数——每一发旁边写着「为什么替身级出不来」。
台账 `docs/progress/p8-round1.md`「问答历史的两枚读端与两枚视图」那一节第 5 槽欠的就是这一档。

七组读数：

1. **库形状**（R1）。`information_schema` 里此刻真的建出了什么：两表的索引集**逐名点数**
   （`uq_qa_message_session_ordinal` 的列序是 `(session_id, ordinal)` 而**不带 `tenant_id`**——
   与 `uq_knowledge_base_tenant_slug` 那一族相反，本文件把这件事量下来而不是让它留在「反正
   `session_id` 全局唯一」的推理上）、`channel` / `role` 的成员集**按声明序原样落地**
   （`rules/migrations.md`「ENUM 的取值序不在等价比对的射程内」那一族的库侧第一枚）、
   两条外键的 `DELETE_RULE` 方向（`owner_id` SET NULL / `session_id` CASCADE），以及
   `channel` / `role` 都是 NOT NULL、DDL 里**没有 DEFAULT 子句**，而省掉它们**不报错**——真 MySQL
   给无默认的 NOT NULL ENUM 一个隐式默认（成员表第一个），严格模式也不拦（2026-12-18 现量；本条
   原写「省列撞 1364」，被真跑否证后就地改口）。撞 1364 的是同表里**非 ENUM** 的那些列。
2. **窄读的 `cast(..., String())` 在真 ENUM 上回成员名**（R2）。`reads.py` 口径三那条读法
   此前只在 SQLite 上绿过，而 SQLite 的「ENUM」就是 TEXT——`cast` 在替身级**结构性无从证伪**。
   本发同时量存储侧那一面：`channel + 0` 回序号，所以「认得出 `'web'`」是 cast 在做事，
   不是列里本来就存着串。
3. **脏枚举的两种坏法落在 `qa_*` 这两列上**（R3）。严格模式 1265；摘掉
   `STRICT_TRANS_TABLES` 则静默折成**空串**——空串既不是 `user` 也不是 `assistant`，
   而 `MessageRole("")` 当场 `ValueError`。于是界面那条「角色分派一律判 ∉ 放行集」
   （`.claude/rules/web.md` 第 9 格）第一次有了库侧理由，而不只是一条预防性写法。
4. **JSON 列的「认不出」在生产上只有四种居民**（R4）。非 JSON 文本被库直接拒（3140），
   所以替身级那条「往 JSON 列塞一句人话」的演法**比生产宽**——生产上那一支压根进不去。
   落得下的对象 / 标量 / JSON 字符串 / JSON `null` 四种，读端一律交 `null`，而 `[]` 仍交空列表
   （口径四那条「`[]` 说确实一个都没有」的分界在真库上成立）。
5. **归属四支 + 级联真的点火**（R5）。四支在 InnoDB 上全是同一句 `NotFoundError`；
   其中「`owner_id` 被抹平」那一支把 `qa_session.owner_id` 的 SET NULL 边**第一次量实**
   （`rules/evaluation.md` 那张级联图点名的是 `user_session` / `department_membership` 一族，
   本列不在其中），并顺手量出「行还在、只是任何人都读不到」——那是「只读自己」的下半场。
6. **读端不取锁**（R5 末发）。`_require_own_session` 那句「规矩 15 在这里说明的是它**不够**
   而不是它必要」此前是推理。本发同一把锁下做两次读：我们的只读投影不被阻塞，
   而另一发 `FOR UPDATE` 等满 1205——**对照才让「没阻塞」成为读数而不是运气**。
7. **排序键与时间精度**（R6 / R7）。把台账那条否证（`last_message_at` 是排序键）钉成断言：
   库里刻意让旧会话的 `last_message_at` 更晚，读端仍按 `id DESC`。为什么可以只按 id：
   `qa_session` 的 `created_at` 走 `server_default` 时**只有秒精度**
   （`MICROSECOND=0`，`rules/migrations.md` 那条事实第一次落到本表），而同一张表显式写入的
   微秒逐位留得住（对照格钉的是「列有 6 位」而不是「ORM 恰好非零」）——
   两条通路两种精度，时间序因此不可依赖。另量 `after_ordinal` 上界那一支
   （`reads.py` 那句「真 MySQL 的 `INT` 列上它匹配空集」此前无读数）。

**本文件的破坏范围**：只在指定库上跑 `alembic upgrade head`（不 downgrade；指到的库若已在 head
这一句就是空转），删除范围**只有自己的两枚租户**（990_116 / 990_117，两枚各自命名成模块常量）。
占用判据**必须排除本文件**，否则数到自己那两枚：
`grep -rhn "^_\(OTHER_\)\?TENANT = " tests/*.py --exclude=test_api_qa_sessions_mysql.py`
`| sed 's/.*= //' | sort -u` 现量回 `1`、990_001、990_101~990_105、990_107~990_115、991_001
与一枚派生 `_TENANT + 1`（`990_106` 没人按字面写，但派生那枚的落点随宿主漂，故不占它）——
116 / 117 因此未占。夹具指到主栈那个 `kb` 库或空库名时**当场 skip**——
与 `tests/test_knowledge_bases_mysql.py` 同一条口径。**本文件不建库也不删库。**

跑法（口令取法见 `.claude/rules/environment.md`；库由 root 建好并 `grant all`）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=kb_p7r3 \
      uv run pytest tests/test_api_qa_sessions_mysql.py -q --no-cov -rs

`mysql8_engine` 那两道 skip（没配口令 / 不是 8.x）在本档**仍是 skip 而不是 fail**——
看 passed 数不要看退出码（规矩 24）。
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import factories as f
from kb.core.errors import NotFoundError
from kb.db.models import Tenant  # 经包出口 import，顺带让 ORM 全表登记（建表走 alembic）
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.db.models.enums import MessageRole
from kb.db.models.qa import QaMessage, QaSession
from kb.services.qanswer.reads import list_qa_sessions, read_qa_messages
from mysql_race_support import SessionBook, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]

_TENANT = 990_116
#: R5 的「跨租户」那一支要真有第二枚租户：`tenant_id` 隔离键不建外键
#: （`rules/evaluation.md`：`grep -rn 'ForeignKey("tenant.id"' src/kb/db/models/` 现量 0），
#: 但 `owner_id` 建——所以那一支必须配一个真存在的用户，不能只造一个数。
_OTHER_TENANT = 990_117

#: 行锁超时。R5 末发要的就是「等满它就报错」，两秒足够把 1205 与「压根不等」分得开。
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

_SCHEMA_SCOPE = "table_schema = database()"

#: 关掉 `STRICT_TRANS_TABLES` 之后 MySQL 才肯把成员外的枚举值写成空串（R3 第二半）。
#: 只在**这一条 Session** 上生效，且 `NullPool` 下活不过提交——所以回读排在新会话里，
#: 判据是「值已经落库」而不是「会话变量还挂着」（同 `test_roster_mysql.py` 的 R7）。
_LENIENT_MODE = "NO_ENGINE_SUBSTITUTION"

#: R3 / R5 的三处结论全依赖严格模式；口径变了它们一起失效（`rules/migrations.md`），
#: 所以把它做成**断言**而不是模块头的说明。
_REQUIRED_SQL_MODE = "STRICT_TRANS_TABLES"

_MYSQL_TRUNCATION_CODE = "1265"
_MYSQL_NO_DEFAULT_CODE = "1364"
_MYSQL_INVALID_JSON_CODE = "3140"
#: 1205 = 等锁等满 `innodb_lock_wait_timeout`。与 1213（死锁被选为牺牲者）不同码。
_MYSQL_LOCK_WAIT_CODE = "1205"

#: 既不在 `MessageRole` 里、也不是空串（模拟非 strict 部署被裸 SQL 写坏）
_DIRTY_ROLE = "refusal"
#: 一句合法得进不了 JSON 列的话：R4a 的靶子
_NOT_JSON = "这不是 JSON"

_EMPTY_ORDINAL_CURSOR = BIGINT_SIGNED_MAX

#: R7 的对照格：一个**刻意带微秒**的 naive UTC 时刻。用它而不是 `utc_now()` 的读数，
#: 因为「ORM 那一路恰好拿到非零微秒」是 1e-6 的偶发，会造出一发偶发红且归因困难的用例。
_T_SUBSECOND = datetime(2026, 12, 17, 5, 6, 7, 123456)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    eng = mysql8_engine(lock_wait_seconds=_LOCK_WAIT_SECONDS, statement=_LOCK_WAIT_STATEMENT)
    database = str(eng.url.database or "")
    if database in ("", "kb"):
        pytest.skip(
            f"MYSQL_DATABASE 指向 {database!r}：本文件会跑 alembic upgrade head，"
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
    """只删本文件的两个租户。表名是写死的字面量，不是外来输入；别家的库与租户一个字都不碰。

    次序按**现量的**外键边来（不是按表名猜——`rules/evaluation.md` 那条口径）：
    `feedback` 先走（它的 `message_id` 挂着 `qa_message`），然后消息、会话、人、租户。
    方向要说清：`qa_message.session_id` 那条 CASCADE 意味着「删会话会顺手带走消息」，
    所以把 `qa_message` 排在前面**不是必需**而是纪律——R5 那发的结论恰好依赖「级联边住在
    子表那一侧」这件事被逐条量过，清场顺手靠级联会把漏删洗成绿（同 2026-12-17 步 E' 的 S4）。
    """
    with eng.begin() as conn:
        for table in ("feedback", "qa_message", "qa_session", "user"):
            for tenant in (_TENANT, _OTHER_TENANT):
                conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": tenant})
        for tenant in (_TENANT, _OTHER_TENANT):
            conn.execute(text("delete from tenant where id = :t"), {"t": tenant})


def _rows(bind: Session, statement: str, **params: object) -> list[tuple[object, ...]]:
    """`information_schema` 与裸 SQL 的统一读数通道。"""
    return [tuple(row) for row in bind.execute(text(statement), params)]


def _index_map(bind: Session, table: str) -> dict[str, tuple[str, ...]]:
    """库里**此刻**那批索引的列序。某枚名字回 `KeyError` 就是它没建出来。"""
    grouped: dict[str, list[tuple[int, str]]] = {}
    for index, seq, column in _rows(
        bind,
        f"select index_name, seq_in_index, column_name from information_schema.statistics "
        f"where {_SCHEMA_SCOPE} and table_name = :t",
        t=table,
    ):
        grouped.setdefault(str(index), []).append((int(str(seq)), str(column)))
    return {
        index: tuple(column for _, column in sorted(columns)) for index, columns in grouped.items()
    }


def _column(bind: Session, table: str, column: str) -> tuple[str, str, str | None, str | None]:
    """`(类型, 服务端解析后的完整定义, collation, 列默认值)`。

    比 `_index_map` 多带 `column_type` 一枚：`channel` 那一列要看的是
    `enum('web','robot','api')` 这个**字面成员集与其次序**，而 `data_type` 只说 `enum`，
    看不出这一列此刻认得几档、`api` 排在第几号。
    """
    found = _rows(
        bind,
        f"select data_type, column_type, collation_name, column_default "
        f"from information_schema.columns "
        f"where {_SCHEMA_SCOPE} and table_name = :t and column_name = :c",
        t=table,
        c=column,
    )
    assert len(found) == 1, f"{table}.{column} 在库里出现 {len(found)} 次"
    data_type, column_type, collation, default = found[0]
    return (
        str(data_type),
        str(column_type),
        None if collation is None else str(collation),
        None if default is None else str(default),
    )


def _fk_delete_rules(bind: Session, table: str) -> dict[str, str]:
    """`{本表列名: 那条外键的 ON DELETE 规则}`。两表都只有单列外键，故不按约束名分组。

    走 `key_column_usage` 而不是 `information_schema.keys`：后者给的是索引，
    而「被级联吞掉」与「被 RESTRICT 挡着」是约束的属性。
    """
    return {
        str(column): str(rule)
        for column, rule in _rows(
            bind,
            "select kcu.column_name, rc.delete_rule from information_schema.key_column_usage kcu "
            "join information_schema.referential_constraints rc "
            "on rc.constraint_schema = kcu.constraint_schema "
            "and rc.constraint_name = kcu.constraint_name "
            "where kcu.table_schema = database() and kcu.table_name = :t "
            "and kcu.referenced_table_name is not null",
            t=table,
        )
    }


def _errno(error: BaseException | None) -> int | None:
    """从异常里取 MySQL 错误号；取不到回 `None`（成功那一支就是 `None`）。"""
    if error is None:
        return None
    original = getattr(error, "orig", None)
    args = getattr(original, "args", ())
    if args and isinstance(args[0], int):
        return int(args[0])
    match = re.search(r"\((\d{3,5}),", str(error))
    return int(match.group(1)) if match else None


def _attempt(book: SessionBook, statement: str, **params: object) -> int | None:
    """在一条新会话上跑裸 SQL，回 MySQL 错误号（成功回 `None`）。

    刻意**不**重抛也不断言：本文件的读数就是错误号本身，而 `None` 只说「这条语句没报错」——
    规矩 12 要求写完回读，所以「落没落」一律由调用方另发一条 SELECT 判，不靠 rowcount。
    """
    session = book.make()
    try:
        session.execute(text(statement), params)
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        return _errno(exc)
    return None


def _write_lenient(book: SessionBook, statement: str, **params: object) -> int | None:
    """先摘掉严格模式再写，回错误号。

    两句必须落在**同一条物理连接**上，`NullPool` 下才成立（一个 Session 一条连接，
    这是 `mysql8_engine` 钉住的事实）。`sql_mode` 是会话变量不是事务对象，
    所以 commit 后它随连接一起没了，而写进去的值留在库里——R3b 读的就是这个不对称。
    语句里的模式名是模块常量，不是外来输入。
    """
    session = book.make()
    session.execute(text(f"set session sql_mode = '{_LENIENT_MODE}'"))
    try:
        session.execute(text(statement), params)
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        return _errno(exc)
    return None


def _stored(book: SessionBook, statement: str, **params: object) -> object:
    """在新会话上取一个标量（回读通道，与写通道不同连接）。"""
    session = book.make()
    return session.execute(text(statement), params).scalar()


def _count(book: SessionBook, statement: str, **params: object) -> int:
    """`_stored` 的计数版：规矩 12 的回读在这里只有一个形状，就是一个数。"""
    return int(str(_stored(book, statement, **params)))


@dataclass(frozen=True, slots=True)
class _World:
    """一发库读需要的最小账面：两枚租户、三个人、一场会话、一条消息。"""

    owner_id: int
    colleague_id: int
    other_owner_id: int
    session_id: int
    message_id: int


def _seed(book: SessionBook) -> _World:
    """建账面并**提交**：后面的格子用另一条 Session 读（`NullPool` ⇒ 另一条物理连接）。

    人走 `f.make_user` 而不是名册的 `create_user`——后者要口令，而本文件一发都不验凭据
    （那是 `tests/test_auth_mysql.py` 的职责），把 scrypt 的成本混进来只会让秒数失去归因。
    租户**直构**而不走 `f.make_tenant`：那枚工厂既不收 `id` 也不收 `name`，而本文件的
    全部 `tenant_id` 谓词与 `_wipe` 都按 `_TENANT` / `_OTHER_TENANT` 两枚固定号点名，
    自增号会让清场删不到自己（同 `tests/test_knowledge_bases_mysql.py` 的取舍）。
    会话与消息同样直构：`factories` 那两枚工厂默认不落答案行的列，本文件要的是
    「列显式给齐」，好让 R1c 的 1364 那一发有对照组。
    """
    session = book.make()
    tenant = Tenant(id=_TENANT, name="问答历史复核", slug=f"p8r1-qa-{_TENANT}")
    other = Tenant(id=_OTHER_TENANT, name="旁租户", slug=f"p8r1-qa-{_OTHER_TENANT}")
    session.add_all([tenant, other])
    session.flush()
    owner = f.make_user(session, tenant, "qa-owner")
    colleague = f.make_user(session, tenant, "qa-colleague")
    other_owner = f.make_user(session, other, "qa-foreign")
    qa = QaSession(tenant_id=_TENANT, owner_id=owner.id, title="差旅报销")  # type: ignore[arg-type]
    session.add(qa)
    session.flush()
    message = QaMessage(  # type: ignore[arg-type]
        tenant_id=_TENANT,
        session_id=qa.id,
        ordinal=0,
        role=MessageRole.USER.value,
        content="差旅住宿的报销标准是多少？",
    )
    session.add(message)
    session.flush()
    world = _World(
        owner_id=int(owner.id),
        colleague_id=int(colleague.id),
        other_owner_id=int(other_owner.id),
        session_id=int(qa.id),
        message_id=int(message.id),
    )
    session.commit()
    return world


def _extra_session(
    book: SessionBook,
    *,
    owner_id: int | None,
    tenant_id: int = _TENANT,
    ordinal_start: int = 1,
    title: str | None = None,
    last_message_at: datetime | None = None,
) -> int:
    """再落一场会话（带一条同序消息），回它的 id。"""
    session = book.make()
    qa = QaSession(  # type: ignore[arg-type]
        tenant_id=tenant_id, owner_id=owner_id, title=title, last_message_at=last_message_at
    )
    session.add(qa)
    session.flush()
    session.add(
        QaMessage(  # type: ignore[arg-type]
            tenant_id=tenant_id,
            session_id=qa.id,
            ordinal=ordinal_start,
            role=MessageRole.ASSISTANT.value,
            content="市内交通每人每天 150 元。",
        )
    )
    session.commit()
    return int(qa.id)


# ------------------------------------------------------------------ R1 库形状


def test_the_qa_tables_landed_with_the_documented_key_set(book: SessionBook) -> None:
    """head 之后两表的索引集逐名点数，且那条复合唯一的列序不带隔离键。"""
    read = book.make()
    sessions = _index_map(read, "qa_session")
    messages = _index_map(read, "qa_message")

    assert set(sessions) == {
        "PRIMARY",
        "ix_qa_session_tenant_id",
        "ix_qa_session_owner_id",
        "ix_qa_session_owner_last_message",
    }
    assert sessions["PRIMARY"] == ("id",)
    assert sessions["ix_qa_session_owner_last_message"] == ("owner_id", "last_message_at")
    assert set(messages) == {
        "PRIMARY",
        "ix_qa_message_tenant_id",
        "ix_qa_message_session_id",
        "ix_qa_message_request_id",
        "uq_qa_message_session_ordinal",
    }
    assert messages["uq_qa_message_session_ordinal"] == ("session_id", "ordinal")
    # `ix_qa_message_request_id` 由 `0009_qa_message_request_id` 带来，而这个集合是**穷举**——
    # 它在 0009 之前是对的（本文件的写法命中 P8 第一轮 #19 那次真跑），此后一直旧着而没人看见：
    # `integration` 那道 job 从建起到 2026-12-23 之前对每个 PR 都是 SKIPPED，本档从未上过 runner。
    # 所以这一行的价值不在列名，在「它曾经静默过期」这件事——口径见 `rules/migrations.md`
    # 的 `migrations-08.md` 片、小节名「穷举式的库形状期望集会被自己的迁移改旧，而唯一读它的那道
    # job 默认不跑」，逐格读数在 `docs/progress/p8-round3.md` 格 32。
    assert messages["ix_qa_message_request_id"] == ("request_id",)
    # 不带 tenant_id，与 `uq_knowledge_base_tenant_slug = (tenant_id, slug)` 那一族**相反**。
    # 它安全的原因是物理性的而不是口径性的：`session_id` 是全库单调的 bigint，
    # 「同会话内序号唯一」已经蕴含「跨租户不可能撞」——所以规矩 14 那句「谓词里必须带 tenant」
    # 管的是**读端 WHERE**（本模块确实带了），不是每一枚唯一键都要挂隔离键。
    # 记下这一条是为了下一次加列时别顺手把 tenant_id 塞进这枚键：那会让同一会话的序号
    # 在不同租户下各算一遍，而 `meta` / `done` 帧承诺的是「第几轮」只有一套数。
    assert "tenant_id" not in messages["uq_qa_message_session_ordinal"]
    # 库里没有为这两条外键自动补索引（各被现成索引兜住），所以上面两个集合是**穷举**而不是抽样
    assert not [name for name in messages if name.startswith("fk_")]
    assert not [name for name in sessions if name.startswith("fk_")]


def test_the_enum_columns_landed_in_declared_order(book: SessionBook) -> None:
    """成员集与**次序**逐字落地（`rules/migrations.md` 那一族的库侧第一枚）。

    `channel` 必须是 `enum('web','robot','api')`：`robot` 今天零生产者但不能摘，
    摘掉会把 `api` 的序号从 2 挪成 1，已入库的行读出来就成了另一档。这一句在离线双流比对里
    只能证「模型与迁移等价」，证不了「库里此刻真是这三档三名三序」——那就是本发。
    """
    read = book.make()
    assert _column(read, "qa_session", "channel")[1] == "enum('web','robot','api')"
    assert _column(read, "qa_message", "role")[1] == "enum('user','assistant')"


def test_an_omitted_not_null_enum_column_lands_on_its_first_member(
    book: SessionBook,
) -> None:
    """省掉 `channel` / `role` **不报错**：MySQL 给无 DEFAULT 的 NOT NULL ENUM 隐式默认=首位成员。

    本发原写的是「各撞 1364，兜住这两列的是 ORM 显式给值而不是库」，2026-12-18 真跑否证后按现量
    改口：`information_schema.columns.column_default` 回 NULL（下面两断保留），而 NULL **不等于**
    「这列没有默认值」——ENUM 是个例外，它没有 DEFAULT 子句也照样有隐式默认，
    且在 `STRICT_TRANS_TABLES` 下省略它既不退 1364 也不产生 warning。
    对照组在本发末段：同一张表省掉**非 ENUM** 的 NOT NULL 列才真撞 1364。

    对读端要说准后果：`channel` 从此可能是「写方压根没填」而不是「写方填了 web」，两种事实在库里
    同形。`reads.py` 口径三不变（交出去仍是合法成员），但「ORM 显式给值」从**唯一防线**降级为
    **唯一意图来源**——库不拦这一格。
    """
    read = book.make()
    assert _column(read, "qa_session", "channel")[3] is None
    assert _column(read, "qa_message", "role")[3] is None

    # 整发只 `_seed` 一次：`_seed` 走的是同一对固定租户号与同一批用户名，
    # 重跑会撞 `uq_tenant_slug` 与 `uq_user_tenant_username`，那与本题无关。
    world = _seed(book)

    sentinel = "省掉 channel 的一行"
    sessions_before = _count(
        book, "select count(*) from qa_session where tenant_id = :t", t=_TENANT
    )
    assert (
        _attempt(
            book,
            "insert into qa_session (tenant_id, owner_id, kb_ids, is_closed, title) "
            "values (:t, :o, json_array(), 0, :title)",
            t=_TENANT,
            o=world.owner_id,
            title=sentinel,
        )
        is None
    ), "省 channel 竟被库拦下：隐式默认那条读数不成立"
    # 规矩 12：语句没报错不等于落上了。这里「落上了」恰恰是结论，所以必须回读。
    assert _count(book, "select count(*) from qa_session where tenant_id = :t", t=_TENANT) == (
        sessions_before + 1
    ), "省 channel 既不报错也没落行，那本发的归因两头都断了"
    landed = _rows(
        book.make(),
        "select cast(channel as char), channel + 0 from qa_session where title = :title",
        title=sentinel,
    )
    # 成员名 + 序号两个数一起取（与 R2 同一手法）：只回 `'web'` 证不了它是 ENUM 而不是串
    assert landed == [("web", 1)], f"省掉的 channel 落成了 {landed}"

    # `qa_message` 没有可当哨兵的富文本列，故这一格按 `ordinal` 定位（`_seed` 只占了 0）
    messages_before = _count(
        book, "select count(*) from qa_message where session_id = :s", s=world.session_id
    )
    assert (
        _attempt(
            book,
            "insert into qa_message (tenant_id, session_id, ordinal, content, is_degraded, "
            "degraded_codes, citations) values "
            "(:t, :s, 7, '一句问', 0, json_array(), json_array())",
            t=_TENANT,
            s=world.session_id,
        )
        is None
    ), "省 role 竟被库拦下"
    assert _count(
        book, "select count(*) from qa_message where session_id = :s", s=world.session_id
    ) == (messages_before + 1)

    role_landed = _rows(
        book.make(),
        "select cast(role as char), role + 0 from qa_message where session_id = :s and ordinal = 7",
        s=world.session_id,
    )
    assert role_landed == [("user", 1)], f"省掉的 role 落成了 {role_landed}"

    # 对照组：真无隐式默认的是**非 ENUM** 那几列。`rules/migrations.md` 记过量具自身的坑——
    # 1364 按表内列序报第一个缺默认值的 NOT NULL 列，所以两发各只缺一列，列名才可归因。
    code = _attempt(
        book,
        "insert into qa_session (channel, owner_id, kb_ids, is_closed) "
        "values ('web', :o, json_array(), 0)",
        o=world.owner_id,
    )
    assert code is not None and int(code) == int(_MYSQL_NO_DEFAULT_CODE), f"省 tenant_id 退 {code}"
    code = _attempt(
        book,
        "insert into qa_message (tenant_id, session_id, role, content, is_degraded, "
        "degraded_codes, citations) values (:t, :s, 'user', '一句问', 0, json_array(), "
        "json_array())",
        t=_TENANT,
        s=world.session_id,
    )
    assert code is not None and int(code) == int(_MYSQL_NO_DEFAULT_CODE), f"省 ordinal 退 {code}"
    # 规矩 12 的反向那一支：1364 是语句级失败，但「报了」不等于「库里干净」，仍要回读
    assert _count(book, "select count(*) from qa_session where tenant_id = :t", t=_TENANT) == (
        sessions_before + 1
    )
    assert _count(
        book, "select count(*) from qa_message where session_id = :s", s=world.session_id
    ) == (messages_before + 1)


def test_the_foreign_key_edges_point_the_documented_way(book: SessionBook) -> None:
    """`owner_id` SET NULL / `session_id` CASCADE——级联图现量，不按表名猜。"""
    read = book.make()
    assert _fk_delete_rules(read, "qa_session") == {"owner_id": "SET NULL"}
    assert _fk_delete_rules(read, "qa_message") == {"session_id": "CASCADE"}


def test_the_deployment_still_runs_strict_mode(book: SessionBook) -> None:
    """R3 / R5 三处结论的前提做成断言，而不是模块头的一句说明。

    `rules/migrations.md`：「换部署侧口径时它们一起失效」。非严格模式上跑本文件，
    1265 那一发会安静变绿（写进去了），那才是真危险——所以先判口径再谈读数。
    """
    read = book.make()
    mode = str(read.execute(text("select @@session.sql_mode")).scalar())
    assert _REQUIRED_SQL_MODE in mode, f"会话 sql_mode 不含 {_REQUIRED_SQL_MODE}：{mode}"


# ------------------------------------------------------------------ R2 窄读认档


def test_the_narrow_read_returns_member_names_not_ordinals(book: SessionBook) -> None:
    """`cast(..., String())` 在真 ENUM 上回 `'web'` / `'user'`，而列里存的是序号。

    替身级证不了这一条：SQLite 的 ENUM 就是 TEXT，`cast` 是恒等变换。若那一枚 `cast` 写成
    别的形状（或直接交 ORM 枚举列），真库上的下场是界面收到 `"1"` 而不是 `"web"`——
    `shared/labels.ts` 的译名表认不出它，于是原样显示一个数字（`.claude/rules/web.md` 第 9 格）。
    """
    world = _seed(book)
    session = book.make()
    page = list_qa_sessions(session, tenant_id=_TENANT, owner_id=world.owner_id, page_size=10)
    rows = read_qa_messages(
        session,
        tenant_id=_TENANT,
        owner_id=world.owner_id,
        session_id=world.session_id,
        page_size=10,
    )
    assert [entry.channel for entry in page.items] == ["web"]
    assert [row.role for row in rows.items] == [MessageRole.USER.value]

    # 存储侧对照：同一列 `+ 0` 回序号，证明上面那个 `'web'` 是 cast 在做事
    stored = _rows(
        book.make(),
        "select cast(channel as char), channel + 0 from qa_session where id = :i",
        i=world.session_id,
    )
    assert stored == [("web", 1)], f"channel 的库侧读数是 {stored}"


# ------------------------------------------------------------------ R3 脏枚举两种坏法


def test_a_dirty_role_is_rejected_under_strict_mode(book: SessionBook) -> None:
    """1265：严格模式把成员外的值**拒在写入期**，且原值不动。

    替身级压根没有这一步（SQLite 无 ENUM），所以「库里躺着脏 role」在测试世界是随手就能造的，
    在生产上却要绕过应用层裸写才出得来——这一句决定那一族的真实概率，此前只有推理。
    """
    world = _seed(book)
    code = _attempt(
        book,
        "update qa_message set role = :bad where id = :i",
        bad=_DIRTY_ROLE,
        i=world.message_id,
    )
    assert code is not None and int(code) == int(_MYSQL_TRUNCATION_CODE), f"脏 role 退 {code}"
    # 回读确认语句没生效（规矩 12：报错不等于什么都没发生，也不等于整行没了）
    role_read_back = _stored(
        book, "select cast(role as char) from qa_message where id = :i", i=world.message_id
    )
    assert str(role_read_back) == MessageRole.USER.value


def test_a_dirty_role_becomes_an_empty_string_when_strict_mode_is_off(book: SessionBook) -> None:
    """非严格模式下它落库成**空串**，而读端把它原样交出——既不 409 也不折档。

    这一发把三件此前只写在文档里的事换成读数：
    - 规矩 11 后半句（`mysql.ENUM` 把成员外的值静默折成空串）第一次落在 `qa_message.role` 上
      （此前只在 `ingest_job.status` 量过）；
    - `MessageRole("")` 抛 `ValueError`——空串既不是合法档也不是 null，所以界面那条
      「判 ∉ 放行集」的写法不是洁癖，是唯一挡得住它的形状；
    - `reads.py` 口径三「窄读之后**不判**」在真库上的下场：这一页仍然读得出来，
      而不是整页 409（`recent_turns` 那侧相反，它必须判）。
    """
    world = _seed(book)
    code = _write_lenient(
        book,
        "update qa_message set role = :bad where id = :i",
        bad=_DIRTY_ROLE,
        i=world.message_id,
    )
    assert code is None, f"摘掉严格模式后仍报错：{code}"

    read = book.make()
    stored = _rows(
        read,
        "select cast(role as char), role + 0 from qa_message where id = :i",
        i=world.message_id,
    )
    assert stored == [("", 0)], f"空串那一格的库侧读数是 {stored}"

    # 与 `records.py:recent_turns` 判定相反：回显读不判，脏值交出去
    rows = read_qa_messages(
        read,
        tenant_id=_TENANT,
        owner_id=world.owner_id,
        session_id=world.session_id,
        page_size=10,
    )
    assert [row.role for row in rows.items] == [""]
    with pytest.raises(ValueError):
        MessageRole("")


# ------------------------------------------------------------------ R4 JSON 的四种居民


def test_a_json_column_refuses_non_json_text(book: SessionBook) -> None:
    """3140：非 JSON 文本**进不了** JSON 列。

    替身级那条「往 `citations` 塞一句人话」的演法比生产宽——SQLite 存 JSON 就是存 TEXT，
    什么串都收。所以那条用例证的是**读端**的判据（认不出交 `null`），**不是**「生产上有这种行」。
    两件事分开写，否则读端会在一个不存在的输入上被当成已验。
    """
    world = _seed(book)
    code = _attempt(
        book,
        "update qa_message set citations = :bad where id = :i",
        bad=_NOT_JSON,
        i=world.message_id,
    )
    assert code is not None and int(code) == int(_MYSQL_INVALID_JSON_CODE), f"非 JSON 文本退 {code}"
    written = _stored(
        book, "select cast(citations as char) from qa_message where id = :i", i=world.message_id
    )
    assert written == "[]"

    kb_code = _attempt(
        book,
        "update qa_session set kb_ids = :bad where id = :i",
        bad=_NOT_JSON,
        i=world.session_id,
    )
    assert kb_code is not None
    assert int(kb_code) == int(_MYSQL_INVALID_JSON_CODE), f"kb_ids 退 {kb_code}"


def test_the_shapes_a_real_json_column_can_hold_all_read_back_as_null(book: SessionBook) -> None:
    """对象 / 标量 / JSON 字符串 / JSON `null` 四种落得下的形状，读端一律交 `null`。

    这是 `_json_list` 那条非 list 支**在生产上的真实值域**——替身级那三支 dead helper
    演的是同一个值域，但它们经 ORM 写入时压根到不了库（上一条），所以只在 SQLite 上绿。
    对照格同样承重：`[]` 仍交空列表，「确实一个都没有」与「这一格读不出」不许顶替（口径四）。
    """
    world = _seed(book)
    # 四种**落得下**的形状与它们的 `json_type` 名字：上一发（R4a）证的是非 JSON 文本进不来，
    # 这一发把「进得来的都有谁」逐个点名——断 `is not None` 太弱，`OBJECT` 与 `INTEGER`
    # 混成任何一个读数它都不红，而它红的时候恰恰要区分这两种。
    shapes: tuple[tuple[int, str, str], ...] = (
        (10, '{"doc_id": 1}', "OBJECT"),
        (11, "5", "INTEGER"),
        (12, '"一段话"', "STRING"),
        (13, "null", "NULL"),
    )
    for ordinal, payload, json_type_name in shapes:
        session = book.make()
        session.add(
            QaMessage(  # type: ignore[arg-type]
                tenant_id=_TENANT,
                session_id=world.session_id,
                ordinal=ordinal,
                role=MessageRole.ASSISTANT.value,
                content=f"第 {ordinal} 轮的答",
            )
        )
        session.commit()
        # 规矩 12：`_attempt` 回 None 只说「这条语句没报错」，落没落要回读
        assert (
            _count(
                book,
                "select count(*) from qa_message where session_id = :s and ordinal = :o",
                s=world.session_id,
                o=ordinal,
            )
            == 1
        ), f"第 {ordinal} 轮的消息没落库"
        row_id = int(
            str(
                _stored(
                    book,
                    "select id from qa_message where session_id = :s and ordinal = :o",
                    s=world.session_id,
                    o=ordinal,
                )
            )
        )
        assert (
            _attempt(
                book,
                "update qa_message set citations = :raw where id = :i",
                raw=payload,
                i=row_id,
            )
            is None
        )
        assert (
            str(
                _stored(book, "select json_type(citations) from qa_message where id = :i", i=row_id)
            )
            == json_type_name
        )

    # `null` 那一格是这一族最值得记的不对称：JSON `null` 落得进 NOT NULL 的 JSON 列
    # （那一格挡的是 SQL NULL），而读端仍交 Python `None`。于是「列里写了 null」与
    # 「这一格读不出」在对外形状上同形——口径四说清的是后者，前者只在库里看得见。
    read = book.make()
    rows = read_qa_messages(
        read,
        tenant_id=_TENANT,
        owner_id=world.owner_id,
        session_id=world.session_id,
        page_size=20,
    )
    by_ordinal = {row.ordinal: row for row in rows.items}
    assert [by_ordinal[ordinal].citations for ordinal, _, _ in shapes] == [None] * len(shapes)
    # 反面：`null` 那一格不是 SQL NULL，库里确实写着东西（`... is null` 回 0）——否则本发只是
    # 在断「一行没落上」，而 R4a 那条「非 JSON 文本进不来」会把这格顶掉。
    # 写法上别顺手抄 SQLite 的 `is_null(x)`：MySQL 没这枚函数，会退 1305 而不是退一个布尔值。
    assert (
        str(
            _stored(
                book,
                "select citations is null from qa_message where session_id = :s and ordinal = 13",
                s=world.session_id,
            )
        )
        == "0"
    )
    # 对照：默认那行是 `[]`（列里真有一个空集），不是「读不出」
    assert by_ordinal[0].citations == []
    assert by_ordinal[0].degraded_codes == []


# ------------------------------------------------------------------ R5 归属四支与不取锁


def test_all_four_ownership_facts_read_as_the_same_not_found(book: SessionBook) -> None:
    """不存在 / 跨租户 / 别人的 / 归属被抹平——四支同一句话术，且**每一支的对照支都能读通**。

    对照支是这一发的承重部分：只断「读不到」证不了是归属谓词挡住的，
    也证不了种子没写歪（`tenant_id` 不建外键，所以「跨租户」那一支在替身级可以是一个凭空数）。
    """
    world = _seed(book)
    foreign = _extra_session(book, owner_id=world.other_owner_id, tenant_id=_OTHER_TENANT)

    def read(owner: int, *, tenant: int = _TENANT, target: int) -> list[int]:
        session = book.make()
        return [
            row.message_id
            for row in read_qa_messages(
                session,
                tenant_id=tenant,
                owner_id=owner,
                session_id=target,
                page_size=10,
            ).items
        ]

    missing = world.session_id + 100_000
    for kwargs in (
        {"owner": world.owner_id, "target": missing},
        {"owner": world.owner_id, "target": foreign},
    ):
        with pytest.raises(NotFoundError):
            read(**kwargs)

    colleague_owned = _extra_session(book, owner_id=world.colleague_id)
    with pytest.raises(NotFoundError):
        read(world.owner_id, target=colleague_owned)

    # 对照：同一批行换个合法坐标就都读得通
    assert read(world.owner_id, target=world.session_id) == [world.message_id]
    assert read(world.other_owner_id, tenant=_OTHER_TENANT, target=foreign)
    assert read(world.colleague_id, target=colleague_owned)
    # 跨租户那一支的**租户内**读也通（挡住「那一支是被 tenant 谓词的写法蒙对的」）
    assert list_qa_sessions(
        book.make(), tenant_id=_OTHER_TENANT, owner_id=world.other_owner_id, page_size=10
    ).items


def test_the_owner_set_null_edge_really_empties_the_column(book: SessionBook) -> None:
    """删掉用户行 → `owner_id` 真被抹平成 NULL，会话与消息**都还在库里**但谁也读不到。

    `rules/evaluation.md` 那张级联图点名的是 `user_session`（CASCADE，实测绿）与
    `knowledge_base`（结构上吞不掉，实测红）；`qa_session.owner_id` 这条 SET NULL 边
    此前是**读声明推的**，本发换成读数。台账里「那些会话从此任何人都读不到」那句
    （`reads.py` 口径一的下半场）也是在这一刻才从推理变成读数——它同时给出代价：
    历史不会随人消失，只是没有读者，而本仓没有「按会话列无主行」的通路。
    """
    world = _seed(book)
    orphan = _extra_session(book, owner_id=world.colleague_id, title="无人认领")
    session = book.make()
    session.execute(text("delete from user where id = :i"), {"i": world.colleague_id})
    session.commit()

    read = book.make()
    assert _rows(read, "select owner_id from qa_session where id = :i", i=orphan) == [(None,)]
    with pytest.raises(NotFoundError):
        read_qa_messages(
            read,
            tenant_id=_TENANT,
            owner_id=world.colleague_id,
            session_id=orphan,
            page_size=10,
        )
    # 行还在：读不到是归属判定的结果，不是级联删除的结果
    still_there = _rows(read, "select count(*) from qa_message where session_id = :i", i=orphan)
    assert int(str(still_there[0][0])) == 1


def test_the_projection_read_is_not_blocked_by_a_row_lock(book: SessionBook) -> None:
    """同一把行锁下：我们的只读投影照读，另一发 `FOR UPDATE` 等满 1205。

    `_require_own_session` 那句「不取 `FOR UPDATE`：本模块全是只读投影」此前没有读数，
    而「没被阻塞」这件事单跑一次永远绿——**没有对照的绿灯不等于不阻塞**，
    它可能只是锁压根没持有。所以这一发先证锁真在（对照支红），再证我们不受它影响。
    规矩 15 在这里说明的是它**不够**（读端不需要）而不是它必要。
    """
    world = _seed(book)
    holder = book.make()
    holder.execute(
        text("select id from qa_session where id = :i for update"), {"i": world.session_id}
    )

    page = list_qa_sessions(book.make(), tenant_id=_TENANT, owner_id=world.owner_id, page_size=10)
    assert [entry.session_id for entry in page.items] == [world.session_id]
    assert read_qa_messages(
        book.make(),
        tenant_id=_TENANT,
        owner_id=world.owner_id,
        session_id=world.session_id,
        page_size=10,
    ).items

    code = _attempt(
        book,
        "select id from qa_session where id = :i for update",
        i=world.session_id,
    )
    assert code is not None and int(code) == int(_MYSQL_LOCK_WAIT_CODE), (
        f"取锁那发退 {code}：锁没持有，上面那两个「读到」就是运气而不是读数"
    )
    holder.rollback()


# ------------------------------------------------------------------ R6 排序键与时间精度


def test_the_session_list_orders_by_id_not_by_last_message_at(book: SessionBook) -> None:
    """把台账那条否证钉成断言：库里刻意让**旧**会话的 `last_message_at` 更晚，仍按 id 倒排。

    `reads.py` 口径五原写「排序键 `last_message_at`」，被 `order_by(QaSession.id.desc())`
    否证后就地改口。这一发是那条改口的锚——否则下一次「顺手改成活跃序」会让游标键
    与排序键分叉（`before_id` 游标配 `id DESC` 才不重不漏），而游标停住比顺序不对难查得多。
    同时记下库里**有** `ix_qa_session_owner_last_message` 这枚为活跃序建的索引而读端没用它。
    """
    world = _seed(book)
    # naive UTC，与 `UTCDateTime` 的列语义一致（`rules/migrations.md`）：传 tz-aware 既会撞
    # `require_naive_utc` 那一族的裸 `ValueError`（规矩 21 ⇒ 生产 500），
    # 且它永远不等于读回来的 naive 值
    base = datetime(2026, 12, 1, 3, 4, 5)
    newer = _extra_session(
        book,
        owner_id=world.owner_id,
        title="旧会话但最后发言更晚",
        last_message_at=base + timedelta(days=9),
    )
    older = _extra_session(
        book, owner_id=world.owner_id, title="新会话但没聊过", last_message_at=base
    )
    assert newer < older, "自增 id 与建场次序反了，本发的靶子不存在"

    page = list_qa_sessions(book.make(), tenant_id=_TENANT, owner_id=world.owner_id, page_size=10)
    # 三场都在页里：`_seed` 那一场同 owner 同租户，且自增号最小 → `id DESC` 的页尾。
    # 原写的是 `[older, newer]`（漏算种子那场），真跑回 `[older, newer, 种子]` 后按现量补。
    assert [entry.session_id for entry in page.items] == [older, newer, world.session_id]
    # `last_message_at` 仍然**在场**并交出去：列表不按它排，但界面要显示它。
    # 种子那场为 `None`——它没走 `touch_qa_session`，于是「聊过但列表给 null」这格也顺带量到。
    assert [entry.last_message_at for entry in page.items] == [
        base,
        base + timedelta(days=9),
        None,
    ]
    assert page.next_before_id == world.session_id
    assert page.has_more is False


def test_the_server_default_timestamp_only_has_second_precision(book: SessionBook) -> None:
    """绕过 ORM 写时 `created_at` 只有**秒**精度，ORM 写有微秒——两条通路两种精度。

    `rules/migrations.md` 那条事实（`DATETIME(6) DEFAULT (now())` 的默认值无 fsp 参数）此前
    只在 `user_session` 上量过，本表第一次。它顺带给出「排序键为什么必须退回创建序」的
    物理理由：同一秒落两行时 `created_at` 相等，而 `id` 单调——口径五那句
    「活跃序要时间 + id 的复合游标」因此**不是**保守，是时间列单根管子撑不住。
    另钉对外交出的仍是 naive datetime（`api/time.ts` 那根管子的前提）。
    """
    world = _seed(book)  # 租户 / 用户行先落住，否则下面那发裸 INSERT 撞外键而不是撞默认值
    raw_title = "绕过 ORM 的一行"
    assert (
        _attempt(
            book,
            "insert into qa_session (tenant_id, owner_id, channel, kb_ids, is_closed, title) "
            "values (:t, :o, 'web', json_array(), 0, :title)",
            o=world.owner_id,
            t=_TENANT,
            title=raw_title,
        )
        is None
    )
    # 规矩 12：语句没报错不等于落上了，且 `created_at` 这格**只能从库里读**（绕过 ORM 就没注入值）
    assert (
        _count(book, "select count(*) from qa_session where title = :title", title=raw_title) == 1
    ), "裸 INSERT 没报错也没落行"
    raw_id = int(
        str(_stored(book, "select id from qa_session where title = :title", title=raw_title))
    )
    read = book.make()
    stamped = _rows(
        read,
        "select microsecond(created_at), microsecond(updated_at) from qa_session where id = :i",
        i=raw_id,
    )
    assert stamped == [(0, 0)], f"裸写那行的微秒位是 {stamped}，server_default 口径与文档不同"

    # 对照**不靠 `utc_now` 恰好非零**（那是 1e-6 的偶发红）：显式带微秒的值经 ORM 写入必须
    # 逐位回读，证「列本身有 6 位精度」——否则上面那个 0 会被读成「列就没有小数位」，
    # 而那句是假的（`rules/migrations.md`：默认表达式无 fsp，列是 DATETIME(6)）。
    session = book.make()
    stamped_row = QaSession(  # type: ignore[arg-type]
        tenant_id=_TENANT,
        owner_id=world.owner_id,
        title="显式带微秒的一行",
        created_at=_T_SUBSECOND,
        updated_at=_T_SUBSECOND,
    )
    session.add(stamped_row)
    session.commit()
    # **先量测试自身那一格**：`read` 那根连接在取 `stamped` 时就建立了 REPEATABLE READ 快照，
    # 而上面那行是**另一根连接**提交的——同一根连接上的后发一致读看不见它。
    # 原写的是「拿 `read` 直接回读」，真跑回 `precise == []`（后发那发还连带 `StopIteration`）。
    # 这不是实现缺陷，是替身级不会有的形状：SQLite 的读没有跨语句一致读视图。
    # 于是这一格登记为**读数**，而真正要证「列有 6 位」的那发必须换新会话。
    stale = _rows(
        read,
        "select microsecond(created_at) from qa_session where id = :i",
        i=int(stamped_row.id),
    )
    assert stale == [], f"同一连接上的后发一致读竟看见了后提交的行：{stale}"
    read.close()

    fresh = book.make()
    precise = _rows(
        fresh,
        "select microsecond(created_at), microsecond(updated_at) from qa_session where id = :i",
        i=int(stamped_row.id),
    )
    assert precise == [(_T_SUBSECOND.microsecond, _T_SUBSECOND.microsecond)], (
        f"列的小数位没留住：{precise}"
    )

    page = list_qa_sessions(fresh, tenant_id=_TENANT, owner_id=world.owner_id, page_size=10)
    orm_row = next(entry for entry in page.items if entry.session_id == int(stamped_row.id))
    # 对外交出的必须是 naive datetime（`api/time.ts` 的前提）
    assert orm_row.created_at.tzinfo is None
    assert orm_row.created_at == _T_SUBSECOND


def test_an_out_of_range_ordinal_cursor_matches_nothing_instead_of_overflowing(
    book: SessionBook,
) -> None:
    """`after_ordinal` 顶到界外：真 MySQL 的 `INT` 列上它匹配空集，而不是绑定期炸。

    `reads.py` 那句「上溢夹到 `BIGINT_SIGNED_MAX`——真 MySQL 的 INT 列上它匹配空集」此前无读数
    （夹取只在 SQLite 上有意义，那边是 `OverflowError` ⇒ 500 的形状）。
    本发同时钉住列宽：`ordinal` 是 `int` 而 `session_id` 是 `bigint`——**不同宽**，
    所以那一枚 `min(max(...))` 夹的是游标比较值而不是谓词上界，两件事不能混着改。
    """
    world = _seed(book)
    read = book.make()
    assert _column(read, "qa_message", "ordinal")[1] == "int"
    assert _column(read, "qa_message", "session_id")[1] == "bigint"

    for cursor in (_EMPTY_ORDINAL_CURSOR, BIGINT_SIGNED_MAX + 1, 2**70):
        page = read_qa_messages(
            read,
            tenant_id=_TENANT,
            owner_id=world.owner_id,
            session_id=world.session_id,
            page_size=10,
            after_ordinal=cursor,
        )
        assert page.items == ()
        assert page.has_more is False
        assert page.next_after_ordinal is None
