r"""审计读端在真 MySQL 8.4 上的读数（默认 skip）。

`tests/test_api_audit.py` 那批跑在 SQLite + `TestClient` 上，钉的是**契约形状**：角色闸排在
任何审计读之前、三因空页回 200、`detail` 认不出交 `null`、越界坐标分治、两枚游标方向。
本文件一条都不重复，只取 SQLite 结构性给不出的读数——每一发旁边写着「为什么替身级出不来」。
`.claude/rules/http-entry.md`「审计账的 HTTP 读端」那一节欠的就是这一档：它当时把这档记成
未跑，并只点名一件它预期能新证的事（`utf8mb4_0900_ai_ci` 对 `request_id` 等值过滤的
大小写折叠）。**那一件今天量实了，而且比立项那句更宽**：折叠不止发生在
`request_id`，也发生在 `action` 过滤器上（见 R2）。

七组读数：

1. **库形状**（R1）。`information_schema` 里此刻真的建出了什么：六枚二级索引**逐名点数**并
   钉住两条复合索引的列序、六枚串列**逐列**是 `utf8mb4_0900_ai_ci`（折叠的重音那一支另说，
   见 R2 末段）、`created_at` 是 `datetime(6)` **而写入通路只有秒**、`tenant_id` 不建外键而
   `actor_id` 建且 `ON DELETE SET NULL`、以及 `detail` 这一列 **DDL 里没有默认值**（省掉它撞
   1364）——它与问答面那条「`column_default IS NULL` 不等于没有默认值」的规矩 11 同族事实
   **方向相反**：NOT NULL 的 ENUM 列有隐式默认（成员表第一个），NOT NULL 的 JSON 列没有。
2. **等值比较折叠大小写，且不折叠尾随空格**（R2，本档最尖一组）。两笔只差大小写的
   `request_id` 在轨迹页**并成一条轨迹**（现量 2 行），同一谓词套 `cast(... as binary)` 就分得开
   （现量 1 行）——而 SQLite 的 `=` 是字节比较，替身级**结构上只会回 1 行**，所以那条
   「详情页并账」的可达形状在替身级既测不到也挡不住。`action` 过滤器同一族：
   `?action=AUTH_LOGIN` 命中库里写着的 `auth_login`。**但 `"auth_login "` 不命中 `"auth_login"`**
   ——`0900_ai_ci` 是 NO PAD，于是 `reads.py` 口径五那句「尾随空格的下场是空页」在真库上**成立**，
   成立的却**理由是新的**（排序规则不补位，而不是字节不等）。
   **本机踩到的一量法坑**：同一条比较用 `mysql` 命令行跑回的是**另一个答案**（`'a'='a '` → 1），
   因为那根管子的 `@@collation_connection` 是 `latin1_swedish_ci`（PAD SPACE）。
   规矩 12 那句「同一台库、两根客户端管子两个数」在字符串比较上第二次现量，
   所以本文件一切读数只走应用那条 `utf8mb4` 连接。
3. **时间的两条通路**（R3）。`audit_log` 是全仓**唯一**一列把值完全交给服务端的业务时间列
   （判据 `grep -rn "server_default=func.now()" src/kb/db/models/ | grep -v "default=utc_now"`
   现量 1 处，即本列——`TimestampMixin` 那两列都同时带客户端 `default=utc_now`），于是两族写者
   都不传 `created_at`：列有 6 位小数而每一行都是整秒（R3a，`server_default=now()` 不带 fsp）。
   **而「同批三行落在同一秒」不是这一族的断言**（2026-12-24 runner 现量：它是偶发红的来源，
   并列改由文件末那发显式同值写入造）——「整秒」是通路性质，「同秒」只是时序运气，两句不互顶。
   更要紧的是 `now()` 取的是**会话时区**——把一条连接的 `time_zone` 拨到 `+08:00` 再插一行，
   它与另一条默认连接落的行**相差整 8 小时**（**2026-12-24 改口**：R3b 原来钉的是「差恰为整 8
   小时」，而两行的时刻来自**两句独立的写**、列又只有秒精度，跨一枚墙上秒就交回 8h+1s——
   真库档首红正是它（run `51560833138` / job `159355424576`）。现在钉四格：默认档等于 UTC
   的**前提**、同一句里两种时钟恰差 8 小时的**精度**、两行差落在**量出来的墙上秒区间**内且方向固定、
   读端逐字等于库侧裸值。所以「不钉钟面串」那条禁令在本文件里第二次被兑现，
   而这次漏网的形状是「钉钟面的**差**」——差也一样会漂），
   而读端把两者混排进同一张列表、界面按 naive UTC 渲染。**本机不偏是容器 `system_time_zone=UTC`
   的运气，不是我方的设置**：全仓零处设 `time_zone`（判据
   `grep -rn "time_zone" src/kb/core/db_sync.py` 现量 0），`db_sync.py` 只在连接期设锁超时那一类。
4. **JSON 列的居民与 MySQL 的重写**（R4）。`detail` 交出的是「原样」而不是「原序」：
   写 `{"z":1,"a":2,"mmm":3,"bb":4}` 回的是 `{"a":2,"z":1,"bb":4,"mmm":3}`——MySQL 按
   **键长再按键的字节序**存 JSON 成员，而 SQLite 那一侧是 TEXT 原样透传（R4a 现量两序不同）。
   非 JSON 文本进不去（3140），但 JSON `null` 与标量**进得去**（`NOT NULL` 挡的是 SQL NULL），
   于是口径四那句「`detail` 为 `null` 今天从两族写者都到不了」要加一句限定：
   **绕开写者的通路到得了**，且落库后读端交 `null` 而不是抛（R4b）。
5. **坐标上界、级联与脏枚举**（R5）。`2**63` 在真库上**匹配空集**而不是塌成同一个浮点
   （现量 `select 9223372036854775807 = 9223372036854775808` → 0），所以 `_clamp_cursor` 那句
   「越界整数在真 MySQL 上匹配空集」是**实测**而不是推理；而把越界值真写进 `id` 或 `actor_id`
   是 1264，**且失败的那发不抬 `auto_increment`**——这与「写成功 `BIGINT_SIGNED_MAX`」是两件事：
   后者会把这张自增表的下一个值推到溢出，此后任何不带 id 的写撞 1467，只能靠改
   `auto_increment` 恢复（本档写作过程中的一次探针真撞上过，逐格读数与判据在台账），
   所以**本档刻意不发那一发**：只发失败的那一枚（1264），它不改计数器。
   另两发：删掉操作人之后 `actor_id` 被抹平而**审计行还在**（SET NULL 边第一次在这张表上点火）；
   以及 `role` 那枚**真 ENUM** 的三档下场——成员外的串在非严格模式下静默折成空串（严格模式 1265）
   且闸 fail-closed 换 403 而不是 500，而 `'AUDITOR '`（大写 + 尾随空格）**不吃 1265**、
   落库是声明拼写 `auditor` 且**当场被放行**：同一族空格在 ENUM 成员解析与 R2b 的串等值比较上
   **方向相反**，这一格替身级结构上给不出（SQLite 的 ENUM 就是 TEXT）。
6. **不取锁**（R6）。口径六那句「规矩 15 在这里说明的是它**不够**而不是它必要」此前是推理：
   另一条连接对某行持 `for update` 时，我们的只读投影照样返回，而同一把锁下补一发对照
   `for update` 等满 1205——**对照才让「没阻塞」成为读数而不是运气**。
7. **`EXPLAIN` 那一格**（R7，`reads.py` 口径二末尾明确欠的：「索引到底被不被用属未验项，
   量法是真库 `EXPLAIN`」）。现量三件事：列表那一读**没有**走主键倒扫（口径二的预测被否证），
   它挑了 `ix_audit_log_tenant_created_at`，而**「`created_at` 没参与」的证据是那次 filesort，
   不是 `key_len=8`**——变异 M2（把排序键换成 `created_at.desc()`）现量 `key_len` 仍是 8
   而 Extra 变成 `Backward index scan`：`key_len` 只量**定位用的前缀**，不量索引被顺序消费的那一段。
   动作过滤那一读同理（`ix_audit_log_action` 在 `possible_keys` 里而不被选）；轨迹那一读走
   `ix_audit_log_request_id`，`key_len=259` 说清整根 `varchar(64)` 都用上了而 `tenant_id`
   是回表后再筛（这一格的证据是 Extra 里的 `Using where`）。
   **两发的计划都不手抄 SQL**：`_explain_real` 用 `before_cursor_execute` 抓住读端自己发出的那条
   语句再 `explain` 它——手抄的句子量到的是抄的那句话，改 `reads.py` 不会让抄写版变红。
   两发变异复验过牙齿：M1（轨迹读删掉租户谓词）红在 `Using where` 那一格，且**红在行级断言之前**；
   M2 同时红两发（R7a 的 filesort 与 R3 的「id 序即页序」那一格翻页）。

**本文件的破坏范围**：只在指定库上跑 `alembic upgrade head`（不 downgrade；指到的库若已在 head
这一句就是空转），删除范围**只有自己的两枚租户**（990_118 / 990_119）。占用判据**必须排除本文件**：
`grep -rhn "^_\(OTHER_\)\?TENANT = " tests/*.py --exclude=test_api_audit_mysql.py`
`| sed 's/.*= //' | sort -u` 现量回 `1`、990_001、990_101~990_105、990_107~990_117、990_121、
991_001 与一枚派生 `_TENANT + 1`（118 / 119 因此未占；121 是 `test_api_agent_mysql.py` 的）。
夹具指到主栈那个 `kb` 库或空库名时**当场 skip**——与 `tests/test_api_qa_sessions_mysql.py`
同一条口径。**本文件不建库也不删库，也不发任何改 `auto_increment` 的写**（R5 的理由）。

跑法（口令取法见 `.claude/rules/environment.md`）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=kb_p7r3 \
      uv run pytest tests/test_api_audit_mysql.py -q --no-cov -rs

`mysql8_engine` 那两道 skip（没配口令 / 不是 8.x）在本档**仍是 skip 而不是 fail**——
看 passed 数不要看退出码（规矩 24）。R7 两发的计划读数取自 MySQL 8.4.13 本机；
换版本或换统计量可能换一个计划，那正是这两发要红的时刻（口径二的那句话得跟着改）。
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import factories as f
from kb.core.errors import PermissionDeniedError
from kb.db.models import Tenant  # 经包出口 import，顺带让 ORM 全表登记（建表走 alembic）
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.services.audit import list_audit_log, read_request_trail
from kb.services.auth.audit import LOGIN_ACTION, LOGOUT_ACTION, record_auth_event
from mysql_race_support import SessionBook, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]

_TENANT = 990_118
#: R2 / R5 的「跨租户」那一支要真有第二枚租户：`tenant_id` 是 bigint 而不建外键
#: （R1c 现量），但 `actor_id` 建——所以带操作人的那些行必须配一个真存在的用户。
_OTHER_TENANT = 990_119

#: 行锁超时。R6 末发要的就是「等满它就报错」，两秒足够把 1205 与「压根不等」分得开。
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

_SCHEMA_SCOPE = "table_schema = database()"

#: R5c 的脏 role 只能由**摘掉严格模式**的写者造成（生产部署不会这么写，但库一旦被裸 SQL 写过
#: 就是这个形状）。只在**那一条 Session** 上生效，`NullPool` 下活不过提交——所以回读排在
#: 新会话里，判据是「值已经落库」而不是「会话变量还挂着」（同 `test_api_qa_sessions_mysql.py`）。
_LENIENT_MODE = "NO_ENGINE_SUBSTITUTION"

#: R5c / R4 / R6 的结论全依赖严格模式；口径变了它们一起失效，所以做成**断言**而不是模块头说明。
_REQUIRED_SQL_MODE = "STRICT_TRANS_TABLES"

_MYSQL_NO_DEFAULT_CODE = 1364
_MYSQL_INVALID_JSON_CODE = 3140
_MYSQL_OUT_OF_RANGE_CODE = 1264
#: 1205 = 等锁等满 `innodb_lock_wait_timeout`。与 1213（死锁被选为牺牲者）不同码。
_MYSQL_LOCK_WAIT_CODE = 1205
#: 1265 = 枚举列收到成员外的值。**严格模式下才存在这一档**：非严格模式改写成空串且零报错
#: （R5c 那两档拒写全靠这个分界成立，故它既是靶子也是「这座库默认不带严格模式」的报警点）。
_MYSQL_ENUM_VALUE_CODE = 1265

#: R2b 的靶子：库里真有一行 `action` 带尾随空格，而过滤器给的是不带的那枚。
_ACTION_WITH_TRAILING_SPACE = f"{LOGIN_ACTION} "
#: R3b 的对照：一条连接刻意拨到 +08:00，另一条用默认（本机 = SYSTEM = UTC）。
_OFFSET_ZONE = "+08:00"
_OFFSET_HOURS = 8

#: R4a 的靶子：一枚**四个键、键长互不相同**的 detail。键长按 1,1,2,3 排而字节序再打一次乱，
#: 于是「MySQL 的重写规则」本身也可读（长度优先于字典序：`bb` 排在 `mmm` 前而 `z` 排在 `a` 前）。
_JSON_PAYLOAD = {"z": 1, "a": 2, "mmm": 3, "bb": 4}
#: 本机 MySQL 8.4.13 现量的**库里**成员序（长度优先、等长再按字节）。
#: 钉成字面量而不是在测试里重算一遍排序规则——重算等于把我猜的规则当成库的事实。
_JSON_MEMBER_ORDER = ("a", "z", "bb", "mmm")
#: R4b：JSON `null` 与两枚标量。`NOT NULL` 挡的是 SQL NULL，挡不住 JSON 的 null。
_JSON_NULL_TEXT = "null"
_JSON_SCALAR_TEXT = "42"
_JSON_ARRAY_TEXT = "[1,2]"

#: 与 `api/audit.py:_PAGE_SIZE_DEFAULT` 同值。R7 的计划读数依赖 `limit`，
#: 随手传一个小的就换一发查询。
_PAGE_SIZE = 100

#: R7 的行数门槛。5 行时优化器挑主键倒扫（本机现量 `Backward index scan`），
#: 几百行时改挑 `ix_audit_log_tenant_created_at` + filesort——**这一发要的就是后者**，
#: 因为生产上这张表的行数不会停在个位数。取数与问答那一族的真库档同一取向。
_BULK_ROWS = 400

#: R3a 的对照组：一枚**刻意带微秒**的 naive UTC 时刻。用它而不是 `utc_now()`，
#: 后者拿到非零微秒是 1e-6 的偶发，会造出一发偶发红且归因困难的用例。
_T_WITH_MICROSECONDS = datetime(2026, 12, 17, 5, 6, 7, 123_456)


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

    次序按**现量的**外键边来（R1c）：`audit_log.actor_id` 挂着 `user.id` 且是 SET NULL，
    所以先清审计行再删人——反过来也能过（级联把 `actor_id` 抹成 NULL 而不是拦删除），
    但那样清场就靠级联活着，而 R12 那一发恰好依赖「级联边住在子表那一侧」被逐条量过。
    刻意**不删 `user_session`**：本文件一发都不建会话，动它等于把别的表的清场责任揽过来。
    """
    with eng.begin() as conn:
        for table in ("audit_log", "user"):
            for tenant in (_TENANT, _OTHER_TENANT):
                conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": tenant})
        for tenant in (_TENANT, _OTHER_TENANT):
            conn.execute(text("delete from tenant where id = :t"), {"t": tenant})


# --------------------------------------------------------------- 共用量具（同 qa 一族）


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

    第三枚是本档的承重：`audit_log` 六枚串列的 collation 决定 R2 整组，而它在 ORM 声明里
    **看不见**（`table_args()` 只在表级给 `mysql_collate`）——不看库就只能猜「大概是表默认」。
    第四枚要小心：`column_default IS NULL` 不等于「这列没有默认值」（规矩 11 同族），
    所以 `created_at` 这一列这里回的是 `now()` 而不是 NULL，而 `detail` 回 NULL 且 R1d 量到
    省列确实撞 1364——**同一条判据在两种列上两种下场**，这正是那句话要防的事。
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
    """`{本表列名: 那条外键的 ON DELETE 规则}`。本表只有 `actor_id` 一条，故不按约束名分组。"""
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
    """先摘掉严格模式再写，回错误号（R5c 唯一的入库通路）。

    两句必须落在**同一条物理连接**上，`NullPool` 下才成立（一个 Session 一条连接）。
    `sql_mode` 是会话变量不是事务对象，所以 commit 后它随连接一起没了，而写进去的值留在库里。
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
    return int(str(_stored(book, statement, **params)))


def _row(book: SessionBook, statement: str, **params: object) -> tuple[Any, ...]:
    """新会话上取**首行的整行**（多列读数用：`_stored` 只回首列，会把并列的对照列丢掉）。

    与 `_stored` 同一条理由走应用自己那条连接：同一次比较用 `mysql` 命令行跑是另一套
    会话变量（规矩 12 那「两根管子两个数」的现量），尾随空格一类的结论会当场反过来。
    """
    session = book.make()
    rows = session.execute(text(statement), params).all()
    assert len(rows) == 1, f"读数不是一行，本发的谓词要换：{rows}"
    return tuple(rows[0])


def _read(bind: Session, statement: str, **params: object) -> object:
    """在**调用方给的那条**会话上取一个标量（时区一类的会话读数）。"""
    return bind.execute(text(statement), params).scalar()


def _explain_real(engine: Engine, book: SessionBook, run: Callable[[], object]) -> dict[str, str]:
    """跑一次**真读端**，抓它发给驱动的那条 SELECT，再 `explain` 它（R7 的量具）。

    为什么不手抄一句 SQL：那样量到的计划属于抄的句子，不属于 `services/audit/reads.py`。
    改读端（多投影一列、换一个谓词、动一次 `limit`）不会让手抄那一发红，读数就此与代码脱钩——
    本档其余各发都是「改读端会红」的形状，R7 原本是唯一的例外，这个量具把它补平。

    抓回来的是**驱动的参数风格**（pymysql 为 pyformat + dict），所以只能走 `exec_driver_sql`
    原样递给驱动；包进 `text()` 会重新造一套绑定名，那条 explain 就当夜对不上参数。
    2.1.10 上这个名字**只挂在 `Connection`**（`Session.exec_driver_sql` 已不存在，实测），
    故取 `Session.connection()` 再发——Session 仍由 `book` 登记收尾，不另开裸连接。
    """
    captured: list[tuple[str, Any]] = []

    def _grab(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        if "audit_log" in statement:
            captured.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", _grab)
    try:
        run()
    finally:
        event.remove(engine, "before_cursor_execute", _grab)

    assert len(captured) == 1, f"读端发出 {len(captured)} 条碰 audit_log 的语句，本发的读法要换"
    statement, parameters = captured[0]
    plan = (
        book.make()
        .connection()
        .exec_driver_sql(f"explain {statement}", parameters)
        .mappings()
        .all()
    )
    assert len(plan) == 1, f"计划不是一行，本发的读法要换：{plan}"
    return {str(key): str(value) for key, value in dict(plan[0]).items()}


# ------------------------------------------------------------------------ 账面


@dataclass(frozen=True, slots=True)
class _World:
    """一发库读需要的最小账面：两枚租户、四个人。"""

    auditor_id: int
    admin_id: int
    member_id: int
    gone_id: int
    foreign_id: int


def _seed(book: SessionBook) -> _World:
    """建账面并**提交**：后面的格子用另一条 Session 读（`NullPool` ⇒ 另一条物理连接）。

    人走 `f.make_user` 而不是名册的 `create_user`——后者要口令，而本文件一发都不验凭据
    （那是 `tests/test_auth_mysql.py` 的职责）。租户**直构**：`f.make_tenant` 既不收 `id`
    也不收 `name`，而本文件的全部 `tenant_id` 谓词与 `_wipe` 都按两枚固定号点名。
    角色四档各有其发：`auditor` 是放行集、`super_admin` 是放行集的另一枚（第一次有读者——
    格 5-A 那句「放行集有两档而 `kb_admin` 刻意不在」要能在真库上分开量），
    `member` 是拒的一档，而 `gone` 会被删掉验 SET NULL。
    """
    session = book.make()
    tenant = Tenant(id=_TENANT, name="审计读端复核", slug=f"p8r2-audit-{_TENANT}")
    other = Tenant(id=_OTHER_TENANT, name="旁租户", slug=f"p8r2-audit-{_OTHER_TENANT}")
    session.add_all([tenant, other])
    session.flush()
    auditor = f.make_user(session, tenant, "audit-reader", role="auditor")
    admin = f.make_user(session, tenant, "audit-admin", role="super_admin")
    member = f.make_user(session, tenant, "audit-member", role="member")
    gone = f.make_user(session, tenant, "audit-gone", role="auditor")
    foreign = f.make_user(session, other, "audit-foreign", role="auditor")
    world = _World(
        auditor_id=int(auditor.id),
        admin_id=int(admin.id),
        member_id=int(member.id),
        gone_id=int(gone.id),
        foreign_id=int(foreign.id),
    )
    session.commit()
    return world


def _write(
    book: SessionBook,
    world: _World,
    *,
    request_id: str = "",
    action: str = LOGIN_ACTION,
    actor_id: int | None = None,
    target_id: str | None = None,
    detail: dict[str, object] | None = None,
    tenant_id: int = _TENANT,
    ip: str | None = None,
    user_agent: str | None = None,
) -> int:
    """经**真写者** `record_auth_event` 落一行账，回它的 id。

    用生产写者而不是直构 ORM 对象，是为了让 R2 / R3 的读数覆盖「写侧到底填不填这一列」这件事：
    两族写者都不传 `created_at`（R3a 的因），而 auth 那一族写的是 `request_id or None`
    （口径三③ 的因，`request_id=""` 因此是一枚**可达**的入参而不是刁钻构造）。
    `ip` / `user_agent` 默认 `None`：填它们属 `api/auth.py` 那条通路的读数，本档不发。

    默认操作人是 `auditor` 而**不是** `gone`——后者会在 R5b 被删掉，若当默认值就会让其它各发
    的行被级联抹平 `actor_id`，把「这一发本来在验的东西」换成「R5b 的副作用」。
    回读 id 也**带租户谓词**：这张表在跑测试的库里不是只有本文件的行（主栈 scratch 库里躺着
    别家的账），全表 `max(id)` 会把别人的行报成本发刚写的那一枚。
    """
    session = book.make()
    record_auth_event(
        session,
        tenant_id=tenant_id,
        actor_id=world.auditor_id if actor_id is None else actor_id,
        action=action,
        request_id=request_id,
        ip=ip,
        user_agent=user_agent,
        detail={} if detail is None else detail,
        target_id=target_id,
    )
    new_id = int(
        str(
            session.execute(
                text("select id from audit_log where tenant_id = :t order by id desc limit 1"),
                {"t": tenant_id},
            ).scalar()
        )
    )
    session.commit()
    return new_id


def _bulk_rows(book: SessionBook, own: int, other: int) -> None:
    """批量落 `own + other` 行（R7 的统计量前置）。

    走 `executemany` 而不是逐条 `add`：400 条 ORM 构造会把这一发的成本压在写侧而不是读数上，
    而这里要的是「表里有几百行、其中四百行属于本租户」这个统计事实。
    `request_id` 逐行唯一，好让 R7b 的 `rows` 估计落在 1 而不是「一半的行」。
    """
    session = book.make()
    payload = [{"t": _TENANT, "r": f"bulk-a-{index}"} for index in range(own)] + [
        {"t": _OTHER_TENANT, "r": f"bulk-b-{index}"} for index in range(other)
    ]
    session.execute(
        text(
            "insert into audit_log (tenant_id, action, request_id, detail) "
            "values (:t, 'auth_login', :r, cast('{}' as json))"
        ),
        payload,
    )
    session.commit()


# --------------------------------------------------------------- R1 库形状


def test_the_audit_table_landed_with_six_secondary_indexes(book: SessionBook) -> None:
    """head 之后 `audit_log` 的索引集逐名点数，两条复合索引的列序钉死。

    为什么替身级出不来：SQLite 的 `information_schema` 不存在，`tests/test_api_audit.py` 只能
    断言「查询返回了什么」，断言不了「优化器手里有哪几枚索引」。`reads.py` 文件头那句
    「三处既有索引恰好覆盖下面两种查询形状」第一次有了名字级的读数。

    顺带把会话模式钉成断言（R5c / R4 / R6 三组结论的共同前置）。
    """
    read = book.make()
    indexes = _index_map(read, "audit_log")

    assert set(indexes) == {
        "PRIMARY",
        "ix_audit_log_tenant_id",
        "ix_audit_log_actor_id",
        "ix_audit_log_request_id",
        "ix_audit_log_action",
        "ix_audit_log_target",
        "ix_audit_log_tenant_created_at",
    }
    assert indexes["PRIMARY"] == ("id",)
    # 复合索引的**列序**是读数的一部分：反过来写 `(created_at, tenant_id)`
    # 在本档两种查询上都不是可用前缀。
    assert indexes["ix_audit_log_tenant_created_at"] == ("tenant_id", "created_at")
    assert indexes["ix_audit_log_target"] == ("target_type", "target_id")
    assert indexes["ix_audit_log_request_id"] == ("request_id",)

    mode = str(_read(read, "select @@session.sql_mode"))
    assert _REQUIRED_SQL_MODE in mode, f"会话模式里没有 {_REQUIRED_SQL_MODE}：{mode}"


def test_every_string_column_is_case_insensitive_and_created_at_has_six_digits(
    book: SessionBook,
) -> None:
    """六枚串列全在 `utf8mb4_0900_ai_ci` 上，而 `created_at` 是 `datetime(6)`。

    为什么替身级出不来：SQLite 没有 collation 这一层，而 ORM 声明里也看不见它——
    `table_args()` 只在**表级**给 `mysql_collate`，列级一律继承。所以「`request_id` 的等值
    比较会不会折叠大小写」在替身级与在代码里都问不出来，只能读库。这一发是 R2 整组的前置：
    知道列的排序规则之后，R2 的下场才有出处。

    `datetime(6)` 那一枚是 R3a 的另一半前置：**列留得住微秒**，所以「每一行都是整秒」
    说的一定是写入通路而不是列形——两件事不能互相顶替（规矩 10 的同族）。
    """
    read = book.make()
    ci = "utf8mb4_0900_ai_ci"

    for column in ("request_id", "action", "target_type", "target_id", "ip", "user_agent"):
        data_type, column_type, collation, default = _column(read, "audit_log", column)
        assert data_type == "varchar", column
        assert collation == ci, f"{column} 的排序规则是 {collation}，不是表默认 {ci}"
        assert default is None, f"{column} 在 DDL 里竟有默认值 {default}"
        assert column_type.startswith("varchar("), column

    data_type, column_type, collation, default = _column(read, "audit_log", "created_at")
    assert data_type == "datetime"
    assert column_type == "datetime(6)"
    assert collation is None
    assert default == "now()", "server_default 没落进 DDL：R3a 的整秒读数就失去出处"


def test_only_actor_id_has_a_foreign_key_and_tenant_id_does_not(book: SessionBook) -> None:
    """这张表上只有一条外键（`actor_id` → `user.id`，SET NULL），而 `tenant_id` 不建外键。

    为什么替身级出不来：`ON DELETE` 规则是库的属性，SQLite 默认**不启用**外键约束，
    替身级把这条边写反也不报错。R5b 那一发（删人之后账还在）依赖的就是这里量到的规则。

    `tenant_id` 无外键与 `db/models/common.py:TenantMixin` 那句「单企业阶段恒为 1，暂不建外键」
    一致，但它在本档有一层新意义：**旁租户的行不受任何约束保护**，
    所以 R2 里「两笔请求并账」这件事不需要两个租户都存在就能发生。
    """
    read = book.make()
    rules = _fk_delete_rules(read, "audit_log")

    assert rules == {"actor_id": "SET NULL"}
    _, column_type, _, _ = _column(read, "audit_log", "actor_id")
    assert column_type == "bigint"
    assert _column(read, "audit_log", "tenant_id")[0] == "bigint"


def test_the_json_detail_column_has_no_default_so_omitting_it_is_1364(
    book: SessionBook,
) -> None:
    """`detail` 是 NOT NULL 的 json 而 DDL 里没有默认值：省掉它撞 1364，非 JSON 文本撞 3140。

    为什么替身级出不来：SQLite 那一侧 `detail` 就是一根 TEXT，省列会被
    `default=dict` 客户端默认填成 `{}`，永远撞不到库。两个错误号因此都是**只有真库能给**的。

    这一发与问答面那条「`column_default IS NULL` **不等于**这列没有默认值」（已进 CLAUDE.md
    规矩 11 的库侧事实）**方向相反**：NOT NULL 的 ENUM 列有隐式默认（成员表第一个）所以省列不报错，
    而 NOT NULL 的 JSON 列没有。同一条 information_schema 判据在两种列上给两种下场，
    所以那句规矩只能按列型说，不能按「column_default 是不是 NULL」说。

    也顺手给 R4b 一个落点：`{}` 与 `null` 在列上是两件事（一个真 dict、一个 JSON null），
    而 ORM 通路只会写前者。
    """
    read = book.make()
    data_type, column_type, collation, default = _column(read, "audit_log", "detail")
    assert data_type == "json"
    assert column_type == "json"
    assert collation is None
    assert default is None

    omitted = _attempt(
        book, "insert into audit_log (tenant_id, action) values (:t, 'omit_detail')", t=_TENANT
    )
    assert omitted == _MYSQL_NO_DEFAULT_CODE

    not_json = _attempt(
        book,
        "insert into audit_log (tenant_id, action, detail) values (:t, 'bad_json', :d)",
        t=_TENANT,
        d="这不是 JSON",
    )
    assert not_json == _MYSQL_INVALID_JSON_CODE

    assert _count(book, "select count(*) from audit_log where tenant_id = :t", t=_TENANT) == 0, (
        "两条被拒的写竟落了库"
    )


# ------------------------------------------------------- R2 等值比较在真库上的语义


def test_two_requests_whose_ids_differ_only_in_case_merge_into_one_trail(
    book: SessionBook,
) -> None:
    """两笔只差大小写的 `request_id`，轨迹读端交出**两行**——并账不是理论。

    这正是 `.claude/rules/http-entry.md`「审计账的 HTTP 读端」那一节当初点名欠的那件事，
    今天量实了。为什么替身级出不来：SQLite 的 `=` 是字节比较，同样三行只回 1 行——
    替身级**既测不到也挡不住**。可达性是现成的：`main.py:_REQUEST_ID_SHAPE` 是
    `[A-Za-z0-9._-]+`，**允许大写且不抹平**（同一函数刻意不 strip，见那条 docstring），
    所以网关送一个 `REQ-AB12` 而我们自生成 `req-ab12` 时，两笔请求的账在同一个详情页出现。

    对照组是同一谓词套 `cast(... as binary)`：**回 1 行而不是 0 行**。这一格是刻意设计的——
    靶子里必须有一枚**逐字节等于过滤值**的行，否则「binary 分得开」与「binary 谁都不匹配」
    在这发里同形，它就只是一发恒绿装饰。两枚数并排放在同一发里，
    是为了让「折叠来自排序规则」这个归因不依赖跨方言比较。
    """
    world = _seed(book)
    lower = _write(book, world, request_id="req-ab12", target_id="s-1")
    upper = _write(book, world, request_id="REQ-AB12", target_id="s-2")
    stranger = _write(book, world, request_id="req-9999", target_id="s-3")

    read = book.make()
    trail = read_request_trail(
        read, tenant_id=_TENANT, operator_id=world.auditor_id, request_id="REQ-AB12", page_size=10
    )
    # 升序游标在并账之后仍然自洽：两行属于两个请求，`id` 序就是拿到自增值的序。
    assert [row.audit_id for row in trail.items] == [lower, upper]
    assert stranger not in {row.audit_id for row in trail.items}
    assert trail.has_more is False
    # 交出的是**库里那一枚**而不是过滤器那一枚——所以界面无法从响应察觉这次并账。
    assert {row.request_id for row in trail.items} == {"req-ab12", "REQ-AB12"}

    folded = _count(
        book,
        "select count(*) from audit_log where tenant_id = :t and request_id = :r",
        t=_TENANT,
        r="REQ-AB12",
    )
    exact = _count(
        book,
        "select count(*) from audit_log where tenant_id = :t "
        "and cast(request_id as binary) = cast(:r as binary)",
        t=_TENANT,
        r="REQ-AB12",
    )
    assert folded == 2, "折叠没发生——本连接的排序规则不是 utf8mb4_0900_ai_ci"
    assert exact == 1, f"binary 那一支回 {exact} 行：0 说明对照失效，2 说明它也跟着折叠"


def test_the_action_filter_folds_case_but_not_trailing_spaces(book: SessionBook) -> None:
    """`action` 过滤器折叠大小写（新证）而不折叠尾随空格（口径五那句在真库上成立）。

    为什么替身级出不来：SQLite 两样都不折叠——它既不会把 `AUTH_LOGIN` 当成 `auth_login`，
    也不会忽略尾随空格。所以替身级那条「空串 422、未知值 200 空页」的分派表在真库上
    多出一种此前不存在的空页/非空页错位：**大写版的已知动作名会命中**，
    而带尾随空格的版本不会。两种差别都只住在排序规则里。

    一次断言三个数：`?action=auth_login` 命中不带空格那三行（含库里写着大写的那行）
    而**不**命中带尾随空格那行；`?action=AUTH_LOGIN` 给出同一组行（大小写不影响结果集）。
    尾随空格那一枚是 NO PAD 的读数——`utf8mb4_general_ci`（PAD SPACE）会把它折叠掉，
    而本机 `mysql` 命令行因为 `@@collation_connection=latin1_swedish_ci` 当场给出相反答案，
    所以这一发**只能**走应用那条连接读（模块头 R2 末段那条量法坑）。
    """
    world = _seed(book)
    plain = _write(book, world, request_id="req-pad-1")
    loud = _write(book, world, request_id="req-pad-2", action=LOGIN_ACTION.upper())
    spaced = _write(book, world, request_id="req-pad-3", action=_ACTION_WITH_TRAILING_SPACE)

    read = book.make()
    lower = list_audit_log(
        read, tenant_id=_TENANT, operator_id=world.auditor_id, page_size=10, action=LOGIN_ACTION
    )
    read2 = book.make()
    upper = list_audit_log(
        read2,
        tenant_id=_TENANT,
        operator_id=world.auditor_id,
        page_size=10,
        action=LOGIN_ACTION.upper(),
    )

    hits = {row.audit_id for row in lower.items}
    assert hits == {plain, loud}, "尾随空格那一行被折叠命中了——本连接的排序规则不是 NO PAD"
    assert spaced not in hits
    assert {row.audit_id for row in upper.items} == hits, "大小写竟改变了结果集"

    # 库里那一行确实带着空格（不是写侧替我 strip 了）——不然上面的「不命中」是假读数。
    stored = str(_stored(book, "select action from audit_log where id = :i", i=spaced))
    assert stored == _ACTION_WITH_TRAILING_SPACE


# ------------------------------------------------------------------- R3 时间


def test_server_default_rows_land_on_whole_seconds_while_ids_climb(
    book: SessionBook,
) -> None:
    """默认通路那三行的 `created_at` **每一行都是整秒**而 `id` 严格递增——排序键只能是 id。

    （2026-12-24 改口：本发原先还钉「三行逐字相同的那一秒」，而那是拿墙上时钟当夹具——
    它把 runner 快慢当成了被测性质，红过一次之后已降为申报，机制与读数见下面那段注释。
    撑住「排序键只能是 id」的现在是**文件末那发显式同值写入**（并列在场）与**上面的翻页**
    （`collected == sorted(ids, reverse=True)`），两格都不依赖钟。）

    为什么替身级出不来（要说准）：SQLite 的 `CURRENT_TIMESTAMP` 也是秒级，但那是一根
    TEXT 列的巧合，没有「列有 6 位」与「默认只给到秒」这两层可分。本发把两层**各量一次**：
    默认通路的三行微秒恒为 0（`server_default=now()` 不带 fsp），而同一列显式写入的
    `123456` 逐位回读得到——「每一行都是整秒」说的是写入通路而不是列形，
    两句不能互相顶替（规矩 10 的同族）。于是 `reads.py` 口径二那句「同一秒内多行必然并列」
    不是对 SQLite 行为的类比，而是这张真表的每一行都恰好如此，且**不是**因为列截掉了小数。

    并且把漏行反例的正向对照钉上：同秒三行、页大小 1，逐页翻完恰好三行、id 严格降序。
    这条在真库上是「按 `created_at` 排会漏行」那一族的现场条件，替身级只能靠手工造 id。
    """
    world = _seed(book)
    ids = [_write(book, world, request_id=f"req-sec-{n}") for n in range(3)]

    read = book.make()
    stamps = _rows(
        read,
        "select id, created_at from audit_log where tenant_id = :t and id in (:a, :b, :c) "
        "order by id",
        t=_TENANT,
        a=ids[0],
        b=ids[1],
        c=ids[2],
    )
    assert [int(str(row[0])) for row in stamps] == ids
    # 窄读交回的是 `object`，所以先过一遍 isinstance 再取属性——那枚断言同时是「存储层给了什么」
    # 的读数，不是装饰。
    moments: list[datetime] = [row[1] for row in stamps if isinstance(row[1], datetime)]
    assert len(moments) == len(stamps), f"存储层没给出 datetime：{stamps}"
    # **「同批三行落在同一秒」不再是断言**（2026-12-24 runner 现量）：这一列走
    # `server_default=now()` 而它不带 fsp，于是三次连续写只要跨过一次秒跳就交回两个不同的秒——
    # 本批 PR 的真库档第一通正是这样红的（`1 failed, 173 passed, 1 skipped`，而**同一份 mysql 代码**
    # 在 main 那一通是绿的：差的是秒边界落在写序之内还是之外）。这与本文件模块头 R3b 那句自陈
    # （「钟面随跑的时刻漂，钉死它等于埋一发偶发红」）是同一个坑，只是这一格钉的不是钟面串
    # 而是**秒边界**。真正承重的「并列」改由文件末那发**显式同值写入**造出来，与时钟无关；
    # 而「按秒排会漏行」那一族的闸仍在——它的载体是下面 `collected == sorted(ids, reverse=True)`
    # 那句（变异 M2 把排序键换成 `created_at.desc()` 时红的就是它，不是这一格）。
    # `str(datetime)` 在微秒为 0 时**不打** `.000000`，所以「整秒」只能按 `microsecond` 判；
    # 拿字符串后缀判会是一发恒红的假断言（本条第一版就是这么写的）。
    assert all(m.microsecond == 0 for m in moments), (
        f"默认通路留住了微秒：{moments}——口径二那句「必然并列」要重读"
    )

    # 页大小 1 逐页翻完：三行都要出现，且序是 id 降序。
    collected: list[int] = []
    cursor: int | None = None
    for _ in range(5):
        page_read = book.make()
        page = list_audit_log(
            page_read,
            tenant_id=_TENANT,
            operator_id=world.auditor_id,
            page_size=1,
            before_id=cursor,
        )
        collected.extend(row.audit_id for row in page.items)
        if not page.has_more:
            break
        cursor = page.next_before_id
    assert collected == sorted(ids, reverse=True)
    assert len(collected) == 3, "按秒排会漏行的那一族，这里用 id 序把它钉成不漏"

    # 对照组排在最后，为的是别把它混进上面那圈翻页。同一列**显式写入**带微秒的时刻，逐位留得住。
    # 缺这一发，上面的整秒就既能读成「写入通路只给到秒」也能读成「存储层截掉了小数」——
    # 而 R1b 量到的 `datetime(6)` 说的是列形，不是通路。两句合起来才撑起「两条通路两种精度」。
    wrote = _attempt(
        book,
        "insert into audit_log (tenant_id, action, detail, created_at) "
        "values (:t, 'explicit_us', cast('{}' as json), :c)",
        t=_TENANT,
        c=_T_WITH_MICROSECONDS,
    )
    assert wrote is None
    kept = _stored(
        book,
        "select created_at from audit_log where tenant_id = :t and action = 'explicit_us'",
        t=_TENANT,
    )
    assert isinstance(kept, datetime)
    assert kept.microsecond == _T_WITH_MICROSECONDS.microsecond, (
        f"列没留住 6 位（{kept!r}）——上面的整秒就该归因给存储而不是通路"
    )

    # **并列那一格改由写入造，不再等时钟**（2026-12-24：上面那句「同批三行同秒」在 runner 上
    # 偶发红之后，它承担的证据搬到这里）。同一枚整秒刻进两行，读回来逐位相同——这才撑起
    # 「按 `created_at` 排无法定序、唯一的 tiebreak 是 `id`」，且它与时钟、与 runner 快慢无关。
    # 位置仍排在翻页之后，理由与上面那发对照组相同。
    tie_moment = _T_WITH_MICROSECONDS.replace(microsecond=0)
    for tag in ("tie_low", "tie_high"):
        wrote_tie = _attempt(
            book,
            "insert into audit_log (tenant_id, action, detail, created_at) "
            "values (:t, :a, cast('{}' as json), :c)",
            t=_TENANT,
            a=tag,
            c=tie_moment,
        )
        assert wrote_tie is None, f"并列对照组写入被拒：{wrote_tie}"
    tied = _rows(
        book.make(),
        "select id, created_at from audit_log where tenant_id = :t "
        "and action in ('tie_low', 'tie_high') order by id",
        t=_TENANT,
    )
    assert len(tied) == 2, f"并列对照组少一行：{tied}"
    assert tied[0][1] == tied[1][1], f"同值写入没并成同一时刻：{tied[0][1]!r} / {tied[1][1]!r}"
    assert str(tied[0][0]) != str(tied[1][0]), f"并列两行的 id 顶替了彼此：{tied}"


def test_the_server_clock_follows_the_session_time_zone_not_utc(book: SessionBook) -> None:
    """把一条连接的 `time_zone` 拨到 +08:00，它落的 `created_at` 就比另一条晚整 8 小时。

    为什么替身级出不来：SQLite 的 `CURRENT_TIMESTAMP` 永远是 UTC，压根没有会话时区这个概念。
    这一发要说的不是「本机偏了」——本机 `@@system_time_zone` 现量 `UTC`，
    所以两族写者落的行今天**确实**是 UTC——而是**这个正确性来自容器镜像而不是我方**：
    `audit_log.created_at` 是全仓唯一把值完全交给服务端的时间列
    （判据见模块头 R3 第一条那条 grep），两族写者都不传它，而 `db_sync.py` 零处设 `time_zone`。
    换一台 `system_time_zone = +08:00` 的 MySQL（国内主机上是默认形态），
    审计表里**每一行**都会带 8 小时偏移，而界面按 naive UTC 渲染（`frontend/src/api/time.ts`），
    两侧都没有任何一格会红。

    前置读数一并钉住：默认那条连接的 `@@session.time_zone` 是 `SYSTEM`——
    也就是说它跟着服务器配置走，而不是被我方钉成 UTC。

    **断言形状（2026-12-24 改口，同族第二例）**：原本两格都是「两次取数之差恰为整 8 小时」，
    而列是秒精度 DATETIME（`now()` 无 fsp），于是两句写之间跨一枚墙上秒就交回 8h+1s——
    真库档首红正是这一格（run `51560833138` / job `159355424576`，差 28801 秒）。
    现在的形状是四格，各自钉一件**互不顶替**的事（规矩 10）：
    ① **前提格**：默认连接的 `now()` 与 `utc_timestamp()` 在同一条语句里逐字相等，
    也就是这台主机是 UTC——原来那句 `@@session.time_zone = SYSTEM` 只说「跟服务器走」，
    而没说服务器是什么；
    ② **精度格**：拨过时区那条连接在同一事务里 `now()` 减 `utc_timestamp()` **恰为**整 8 小时——
    偏移本身的精确性由这一格承担，所以下一格的界不是钝尺；
    ③ **两行差**落在 `[8h, 8h + 量出来的墙上秒区间]` 且**方向固定**（原式取 `abs()` 连方向都不判）；
    ④ **读端逐字等于库侧裸值**（取代原来那发「读端差仍为 8 小时」，与钟无关且更强）。
    同一份文件的 R3a 在格 35 已因同样的形状改过一次口，禁令原文在
    `.claude/rules/http-entry-26.md`「「同一批写入落在同一秒」不许当断言，那是拿墙上时钟当夹具」那条。
    """
    world = _seed(book)
    # 前置读数补一格：默认那条连接的 `now()` 与 `utc_timestamp()` 在同一条语句里**逐字相等**，
    # 也就是这台主机的系统时区就是 UTC。原句只钉了 `@@session.time_zone = SYSTEM`——那说的是
    # 「跟服务器配置走」，**不等于服务器配置是 UTC**（2026-12-23 量过一例「compose 的时区旗标
    # 根本没生效」，同族）。下面那发的界依赖这一格：换一台 `system_time_zone=+08:00` 的机器，
    # 两行会**同向**偏移而差成 0 小时，那既不是回归也不是通过，是界失效——所以先红在这里。
    base_clocks = _rows(book.make(), "select now(), utc_timestamp()")[0]
    assert base_clocks[0] == base_clocks[1], (
        f"默认连接的语句时钟不是 UTC（{base_clocks[0]} vs {base_clocks[1]}）："
        "本发的两行差以此为前提，先去读容器的时区旗标，别改这里的界"
    )

    # 夹住两句话的墙上秒（`utc_timestamp(6)` 两侧都是 UTC，跨连接可比）：下面那发的容差由它推出来，
    # 不是我拍的一枚常数。刻意取在 `_write` **之前**，因为要界住的是「第一行写入的时刻」。
    wall_before = _stored(book, "select utc_timestamp(6)")
    assert isinstance(wall_before, datetime)
    utc = _write(book, world, request_id="req-tz-utc")

    shifted = book.make()
    assert str(_read(shifted, "select @@session.time_zone")) == "SYSTEM"
    shifted.execute(text(f"set session time_zone = '{_OFFSET_ZONE}'"))
    shifted.execute(
        text(
            "insert into audit_log (tenant_id, actor_id, action, request_id, detail) "
            "values (:t, :a, 'auth_login', :r, cast('{}' as json))"
        ),
        {"t": _TENANT, "a": world.auditor_id, "r": "req-tz-shift"},
    )
    # 偏移本身的**精确性**锚在语句级：同一句 SELECT 里 `now()` 与 `utc_timestamp()` 取的是
    # **同一条语句的时间戳**（`now()` 是语句级常量），于是这一格没有「两次取数」的余地，
    # 差必须**恰为**整 {_OFFSET_HOURS} 小时。少了这一格，下面那个带容差的界就是钝尺——
    # 按规矩 10，容差不许顶替精度（偏移错一小时与跨一枚墙上秒是两件事）。
    # **必须取在 commit 之前**：本档的引擎是 `NullPool`（`mysql_race_support.py` 那句
    # 「一个 Session 一条物理连接」），commit 一落地连接就关，再读是**新会话**且
    # `time_zone` 已复位成 `SYSTEM` —— 那样这一格会恒差 0 小时而红在错误的地方。
    clocks = _rows(shifted, "select now(), utc_timestamp()")[0]
    assert isinstance(clocks[0], datetime) and isinstance(clocks[1], datetime)
    assert clocks[0] - clocks[1] == timedelta(hours=_OFFSET_HOURS), (
        f"同一条语句里两种时钟的差不是整 {_OFFSET_HOURS} 小时：{clocks[0]} vs {clocks[1]}"
    )
    # 墙上秒的后界与那一行同事务取（`now()` 是语句级常量，同事务内它只会 ≥ 写入那一刻）
    wall_after = _read(shifted, "select utc_timestamp(6)")
    assert isinstance(wall_after, datetime)
    shifted.commit()

    shifted_id = int(
        str(
            _stored(
                book,
                "select id from audit_log where tenant_id = :t and request_id = :r",
                t=_TENANT,
                r="req-tz-shift",
            )
        )
    )
    shifted_stamp = _stored(book, "select created_at from audit_log where id = :i", i=shifted_id)
    utc_stamp = _stored(book, "select created_at from audit_log where id = :i", i=utc)
    assert isinstance(shifted_stamp, datetime)
    assert isinstance(utc_stamp, datetime)
    # 两行的差是**两次取数**的差，而列只有秒精度（`now()` 无 fsp ⇒ 每行都整秒）：
    # 两句 insert 之间跨过一枚墙上秒，差就成 8h+1s。**这一格不是推测，是真库档首红的原样读数**
    # （2026-12-24 run `51560833138` / job `159355424576`：`2026-12-24 18:00:29` vs `10:00:28`，
    # 差 28801 秒而断言要 28800）。同族第二例——格 35 已经把「等时钟」那一格在**同一份文件**里
    # 改过一次口（禁令在 `rules/http-entry-26.md`「「同一批写入落在同一秒」不许当断言」那条），
    # 本发是它剩下的那一格。
    #
    # 界由**量出来的墙上秒**推，不拍常数：两行的真实时刻都落在 `[wall_before, wall_after]` 内
    # （前者取在第一句写之前、后者取在第二句写的同一事务里），而截断到秒最多各吃掉 1 秒，
    # 于是 `delta - 8h` 只可能落在 `[0, 那个区间长度向上取整]`。
    # **方向也钉住**（原式取 `abs()`，连「拨过时区的连接落得更晚」都不判）：负值意味着偏移没生效或
    # 两行被读反，那与「跨了一枚秒」是两件事，不许互相顶替（规矩 10）。
    delta = shifted_stamp - utc_stamp - timedelta(hours=_OFFSET_HOURS)
    straddle_bound = timedelta(seconds=int((wall_after - wall_before).total_seconds()) + 1)
    assert timedelta(0) <= delta <= straddle_bound, (
        f"同一列两种时钟的差不在 [{_OFFSET_HOURS} 小时, {_OFFSET_HOURS} 小时 +"
        f" {straddle_bound.total_seconds():.0f}s] 内：{shifted_stamp} vs {utc_stamp}"
        f"（两次取数的墙上秒区间 {wall_before} → {wall_after}）"
    )

    # 读端把两种时钟混排进同一页，且**逐字**交出库里那个裸值（不换算、不补时区标记）。
    # 这一格才是「换一台机器会怎样」的落点：偏掉的不是某个写点，而是整张表的读数。
    # 断「与库侧逐字相同」而不是「差仍是 8 小时」——前者与墙上时钟无关，且更强：
    # 读端哪怕做了换算再补回来（例如按 8h 折一道），逐字那一发照样红。
    read = book.make()
    page = list_audit_log(read, tenant_id=_TENANT, operator_id=world.auditor_id, page_size=10)
    stamps = {row.audit_id: row.created_at for row in page.items}
    assert stamps[shifted_id] == shifted_stamp, (
        f"读端交出的不是库里那个裸值：{stamps[shifted_id]!r} vs {shifted_stamp!r}"
    )
    assert stamps[utc] == utc_stamp, f"读端换算了 UTC 那一行：{stamps[utc]!r} vs {utc_stamp!r}"


# -------------------------------------------------------------------- R4 JSON


def test_mysql_rewrites_json_member_order_so_detail_is_not_key_ordered(book: SessionBook) -> None:
    """写进去的 dict 键序与读回来的**不同**：MySQL 按「键长再按字节」重排 JSON 成员。

    为什么替身级出不来：SQLite 的 json 列就是 TEXT，`json.dumps` 写什么序就存什么序，
    读端 `dict(raw)` 因此保住插入序——替身级看到的 `detail` 永远是写侧那一份顺序。
    这条差别对**界面**才要紧：`frontend/src/features/audit/` 里渲染 `detail` 的键
    是按对象顺序遍历的，所以同一行账在两种库上会画出不同的键序。
    `reads.py` 口径四那句「原样交出」说的因此是「不重做脱敏、不收敛成摘要」，
    **不包括顺序**——这句话此前只写在注释里，本发把它钉成断言。
    """
    world = _seed(book)
    row_id = _write(book, world, request_id="req-json-order", detail=dict(_JSON_PAYLOAD))

    read = book.make()
    page = list_audit_log(read, tenant_id=_TENANT, operator_id=world.auditor_id, page_size=10)
    row = next(item for item in page.items if item.audit_id == row_id)
    assert row.detail is not None
    assert dict(row.detail) == _JSON_PAYLOAD, "值本身被改了——那比换序更糟"

    assert tuple(row.detail) == _JSON_MEMBER_ORDER, f"实际键序 {tuple(row.detail)}"

    # 读端交出的序 == **库里存的**序（不是 SQLAlchemy 反序列化时又排了一次）。
    # 取首末两格而不是整串：`json_keys()` 回的是 JSON 文档，其字符串形态带空格与引号，
    # 拿它比字面量就成了比格式而不是比顺序。
    ends = _rows(
        read,
        "select json_unquote(json_extract(json_keys(detail), '$[0]')), "
        "json_unquote(json_extract(json_keys(detail), '$[3]')) "
        "from audit_log where id = :i",
        i=row_id,
    )[0]
    assert (str(ends[0]), str(ends[1])) == (_JSON_MEMBER_ORDER[0], _JSON_MEMBER_ORDER[-1])


def test_json_null_and_scalars_land_in_a_not_null_column_and_read_back_as_none(
    book: SessionBook,
) -> None:
    """JSON `null` / 数字标量 / 数组**落得下**（NOT NULL 挡的是 SQL NULL），读端交 `null`。

    为什么替身级出不来：SQLite 上这些形状要么根本存不进去（`json_valid` 不管，但 ORM 的
    json 序列化会把 dict 之外的东西当字符串原样落），要么读回来的 Python 类型与真库不同。
    本发要的是那句「`detail` 为 `null` 今天从两族写者都到不了」的**限定条件**：
    写者到不了，而库里可以有——一旦有，读端按口径四交 `null`（不抛、不折成 `{}`），
    而那一行**仍然出现在列表里**（`null` 详情不是丢弃一行的理由）。

    `null` 与 `{}` 两种居民在响应上必须是两件事：前者是 `detail: null`（读不出），
    后者是 `detail: {}`（确实一项都没有）——规矩 10 的「码不许互相顶替」在这一列上的形状。
    """
    world = _seed(book)
    plain = _write(book, world, request_id="req-json-empty")
    assert (
        _attempt(
            book,
            "insert into audit_log (tenant_id, action, request_id, detail) "
            "values (:t, 'auth_login', :r, cast(:d as json))",
            t=_TENANT,
            r="req-json-null",
            d=_JSON_NULL_TEXT,
        )
        is None
    )
    assert (
        _attempt(
            book,
            "insert into audit_log (tenant_id, action, request_id, detail) "
            "values (:t, 'auth_login', :r, cast(:d as json))",
            t=_TENANT,
            r="req-json-scalar",
            d=_JSON_SCALAR_TEXT,
        )
        is None
    )
    assert (
        _attempt(
            book,
            "insert into audit_log (tenant_id, action, request_id, detail) "
            "values (:t, 'auth_login', :r, cast(:d as json))",
            t=_TENANT,
            r="req-json-array",
            d=_JSON_ARRAY_TEXT,
        )
        is None
    )

    read = book.make()
    page = list_audit_log(read, tenant_id=_TENANT, operator_id=world.auditor_id, page_size=20)
    by_id = {row.audit_id: row for row in page.items}
    assert len(by_id) == 4, f"三条绕开写者落的行没全部出现在列表页里：{len(by_id)}"
    weird = [row for row in page.items if row.audit_id != plain]
    assert len(weird) == 3
    assert all(row.detail is None for row in weird), (
        f"非对象居民被折成了 {{}} 或被放行：{[(r.request_id, r.detail) for r in weird]}"
    )
    assert by_id[plain].detail == {}
    # 行没被丢：列表页总数对得上，而轨迹页对同一批 id 的 request_id 各能读回一行。
    assert _count(book, "select count(*) from audit_log where tenant_id = :t", t=_TENANT) == 4


# ------------------------------------------------------- R5 上界、级联、脏枚举


def test_an_out_of_range_integer_matches_nothing_and_the_write_is_1264(
    book: SessionBook,
) -> None:
    """`2**63` 在真库上等值比较**匹配空集**（不塌成同一个浮点），写进列里撞 1264。

    为什么替身级出不来：SQLite 在绑定参数期就对越界整数抛 `OverflowError`
    （`reads.py:_clamp_cursor` 那句「两种下场都不是翻到头」的前一半），
    而真 MySQL 走的是另一条路——**不报错、匹配空集**。这一发钉的是后一半，
    而它有一层真实危险：如果 MySQL 把两个越界整数折成同一个 double，
    那么 `before_id=2**63` 就会「匹配所有行」而不是「匹配空集」，夹取的价值也随之换向。
    现量 `select 9223372036854775807 = 9223372036854775808` → 0，所以没折。

    写侧两发各打一次：`id` 越界与 `actor_id` 越界都是 1264（**范围检查先于外键**，
    所以拿不到 1452），且失败的那发**不抬 auto_increment**——这是本档刻意
    只写越界值而**绝不写 `BIGINT_SIGNED_MAX`** 的理由：后者会成功落库并把这张自增表的
    下一个值推到溢出，此后任何不带 id 的写撞 1467（动跑前在 `kb_p7r3` 现量过一次，已修复）。
    """
    world = _seed(book)
    row_id = _write(book, world, request_id="req-bound")

    equal = _stored(book, "select (:a = :b)", a=BIGINT_SIGNED_MAX, b=BIGINT_SIGNED_MAX + 1)
    assert int(str(equal)) == 0, "两枚越界整数被折成同一个值——夹取的价值就换向了"
    assert (
        _count(
            book,
            "select count(*) from audit_log where tenant_id = :t and id = :v",
            t=_TENANT,
            v=BIGINT_SIGNED_MAX + 1,
        )
        == 0
    )

    assert (
        _attempt(
            book,
            "insert into audit_log (id, tenant_id, action, detail) values (:v, :t, 'oob_id', "
            "cast('{}' as json))",
            v=BIGINT_SIGNED_MAX + 1,
            t=_TENANT,
        )
        == _MYSQL_OUT_OF_RANGE_CODE
    )
    assert (
        _attempt(
            book,
            "insert into audit_log (tenant_id, actor_id, action, detail) values (:t, :v, "
            "'oob_actor', cast('{}' as json))",
            t=_TENANT,
            v=BIGINT_SIGNED_MAX + 1,
        )
        == _MYSQL_OUT_OF_RANGE_CODE
    )
    assert _count(book, "select count(*) from audit_log where tenant_id = :t", t=_TENANT) == 1, (
        "两条被拒的写竟落了库"
    )

    # 读端那一侧：越界游标被夹到列上界，因此拿到的是正常第一页而不是空页也不是报错。
    read = book.make()
    page = list_audit_log(
        read,
        tenant_id=_TENANT,
        operator_id=world.auditor_id,
        page_size=10,
        before_id=BIGINT_SIGNED_MAX + 1,
    )
    assert [row.audit_id for row in page.items] == [row_id]


def test_deleting_the_actor_blanks_actor_id_and_the_row_stays_listed(book: SessionBook) -> None:
    """删掉操作人之后 `actor_id` 被 SET NULL 抹平，而**审计行还在、还在列表里**。

    为什么替身级出不来：SQLite 默认不启用外键约束（`PRAGMA foreign_keys` 没开时连级联都不发生），
    所以替身级那一发「`actor_id` 为 null 的行照样列出」里的 null 是**手工造的**，
    而这里是库删出来的。`rules/evaluation.md` 那张级联图点名的是 `user_session` /
    `department_membership` 一族，`audit_log.actor_id` 这条边此前没有读数。

    「谁干的」查无此人是一种事实而不是缺数据（`api/audit.py:_audit_row` 的口径）——
    本发是它第一次在真库上成立。
    """
    world = _seed(book)
    ghost = _write(book, world, request_id="req-ghost", actor_id=world.gone_id)
    kept = _write(book, world, request_id="req-kept", actor_id=world.auditor_id)

    gone = book.make()
    gone.execute(text("delete from `user` where id = :i"), {"i": world.gone_id})
    gone.commit()

    read = book.make()
    page = list_audit_log(read, tenant_id=_TENANT, operator_id=world.admin_id, page_size=10)
    by_id = {row.audit_id: row for row in page.items}
    assert ghost in by_id, "删掉操作人把审计行一起带走了——那等于删证据"
    assert by_id[ghost].actor_id is None
    assert by_id[kept].actor_id == world.auditor_id

    # 按人筛那一支：这个人已经不在了，`actor_id` 过滤器仍是一条合法的等值谓词（空页而非 404）。
    again = book.make()
    filtered = list_audit_log(
        again,
        tenant_id=_TENANT,
        operator_id=world.admin_id,
        page_size=10,
        actor_id=world.gone_id,
    )
    assert filtered.items == ()
    assert filtered.next_before_id is None


def test_a_collapsed_role_on_a_real_enum_fails_closed_at_the_gate(book: SessionBook) -> None:
    """真 ENUM 上的 `role` 有三种下场，闸给三种答案：折成空串的拒、吃尾随空格的放、跨租户的当没有。

    为什么替身级出不来：SQLite 的「ENUM」就是 TEXT，写什么留什么，而 `UserRole("")`
    在两个方言上都是 `ValueError` ⇒ 翻成 403 那一步是**我方代码**在做事，库没有参与。
    真库这边新证的是三件库侧事实（本机 8.4.13 现量，一律走应用自己那条连接）：

    ① 成员外的值在**非严格模式**下静默折成空串（规矩 11 的第二种坏法，零报错），
       而同一枚串在默认模式下是 **1265**——「库里躺着空串」需要一次摘模式才写得出，
       所以靶子必须点名模式；失败那一发**不动列**。
    ② 尾随空格与大小写**不吃 1265**：`'AUDITOR '` 在严格模式下照样收，
       且库里存的是**声明拼写** `auditor`（`char_length` 为 7、
       `cast(role as binary) = 'auditor'` 成立）——成员解析剥掉尾随空格并按列排序规则比大小写。
    ③ 但**前导**空格不吃：`' auditor'` 严格模式 1265。

    ②③ 合起来才是这一格的锋利处，也是它与 R2b 的**方向差**：同一台库、同一族空格，
    在 ENUM 成员解析上吃尾随而不吃前导，而在 `utf8mb4_0900_ai_ci` 的**串等值比较**上
    （NO PAD）**两者都不吃**——同一件事在这张表的两种列上是两种规矩。
    后果如实写：② 意味着裸 SQL 用大写或带尾随空格写角色，与规范写法在库里**同形**，
    「谁被提过档」在审计与名册两侧都读不出差别（本档没有提档的写端，故只量形状不量成因）。

    `acl/guards.py:_require_role` 这枚判定读第一次落在真 ENUM 上，四档按**次序**在一发里量完：
    ① `member` 拒（`insufficient_role`）——它是改档之前的靶子，改完就再也拿不到；
    ② 同一行写成 `'AUDITOR '` → 库里 `auditor` → 闸**放行**；
    ③ 前导空格被拒且列不变（正对照，挡「任何 update 都会改写」这类误读）；
    ④ 再折成成员外空串 → `unrecognized_role`（既不是 500 也不是放行）；
    ⑤ 旁租户那枚 auditor → `unknown_user`（谓词带 `tenant_id`，库里有人也读不到）。
    最后放行集两档各读一次同一页——`auditor` 与 `super_admin` 第一次在真库上分开量。
    """
    world = _seed(book)
    row_id = _write(book, world, request_id="req-gate")
    downgrade = "update `user` set role = :r where id = :i"

    before = book.make()
    with pytest.raises(PermissionDeniedError) as insufficient:
        list_audit_log(before, tenant_id=_TENANT, operator_id=world.member_id, page_size=10)
    assert insufficient.value.detail["reason"] == "insufficient_role"
    assert insufficient.value.detail["gate"] == "audit_reader"

    assert _attempt(book, downgrade, r="AUDITOR ", i=world.member_id) is None
    role, width, binary_is_member = _row(
        book,
        "select role, char_length(role), cast(role as binary) = :plain from `user` where id = :i",
        plain="auditor",
        i=world.member_id,
    )
    assert str(role) == "auditor", f"库里存的是 {role!r} 而不是声明拼写——② 的靶子换了"
    assert int(str(width)) == len("auditor"), "尾随空格没被剥掉，成员解析那句要重读"
    assert int(str(binary_is_member)) == 1, "库里躺着的字节串不等于声明拼写"

    promoted = book.make()
    page = list_audit_log(promoted, tenant_id=_TENANT, operator_id=world.member_id, page_size=10)
    assert [row.audit_id for row in page.items] == [row_id], "写成 auditor 却没被放行"

    assert _attempt(book, downgrade, r=" auditor", i=world.member_id) == _MYSQL_ENUM_VALUE_CODE
    assert str(_stored(book, "select role from `user` where id = :i", i=world.member_id)) == (
        "auditor"
    ), "被拒的那一发改写了列——1265 那句的含义要重读"

    assert _attempt(book, downgrade, r="auditors", i=world.member_id) == _MYSQL_ENUM_VALUE_CODE
    assert _write_lenient(book, downgrade, r="auditors", i=world.member_id) is None
    collapsed = str(_stored(book, "select role from `user` where id = :i", i=world.member_id))
    assert collapsed == "", f"脏值没被折成空串而是 {collapsed!r}——本发的靶子换了"

    dirty = book.make()
    with pytest.raises(PermissionDeniedError) as refused:
        list_audit_log(dirty, tenant_id=_TENANT, operator_id=world.member_id, page_size=10)
    assert refused.value.detail["reason"] == "unrecognized_role"
    assert refused.value.detail["gate"] == "audit_reader"

    cross = book.make()
    with pytest.raises(PermissionDeniedError) as unknown:
        list_audit_log(cross, tenant_id=_TENANT, operator_id=world.foreign_id, page_size=10)
    assert unknown.value.detail["reason"] == "unknown_user", (
        "跨租户的 auditor 落在同句 403 的另一支"
    )

    for operator in (world.auditor_id, world.admin_id):
        allowed = book.make()
        page = list_audit_log(allowed, tenant_id=_TENANT, operator_id=operator, page_size=10)
        assert [row.audit_id for row in page.items] == [row_id], f"放行集里的 {operator} 读不到账"


# --------------------------------------------------------------------- R6 锁


def test_a_row_lock_held_elsewhere_does_not_block_the_read_end(book: SessionBook) -> None:
    """另一条连接对某行持 `for update` 时只读投影照样返回，
    同一把锁下的对照 `for update` 等满 1205。

    为什么替身级出不来：SQLite 是库级写锁，压根没有行锁这一层，
    「读端不取锁」在替身级既不会阻塞也不会红——那句口径六纯靠推理。
    对照那一发是承重的：没有它，「没阻塞」与「压根没锁上」在响应时间上同形。

    `audit_log` 是只追加表（没有 `updated_at`，两族写者只 INSERT），
    所以这里被挡住的是**别人对同一行的改写意图**，不是我们的读。
    """
    world = _seed(book)
    row_id = _write(book, world, request_id="req-lock")

    holder = book.make()
    holder.execute(text("select id from audit_log where id = :i for update"), {"i": row_id})

    read = book.make()
    page = list_audit_log(read, tenant_id=_TENANT, operator_id=world.auditor_id, page_size=10)
    assert [row.audit_id for row in page.items] == [row_id], "只读投影被行锁挡住了——口径六不成立"

    blocked = _attempt(book, "select id from audit_log where id = :i for update", i=row_id)
    assert blocked == _MYSQL_LOCK_WAIT_CODE

    holder.rollback()


# ------------------------------------------------------------------ R7 EXPLAIN


def test_the_list_shape_buys_the_tenant_prefix_and_pays_a_filesort(
    engine: Engine, book: SessionBook
) -> None:
    """列表那一读用的是 `ix_audit_log_tenant_created_at` 的 **`tenant_id` 前缀**，
    并付一次 filesort。

    这是 `reads.py` 口径二末尾明确欠的那格：「索引到底被不被用属未验项，量法是真库
    `EXPLAIN`」。现量否证了同一段里的预测——它写的是「更可能的计划是主键倒扫」，
    实际（几百行规模）挑的是那枚合规索引，而排序落在文件里（`Using filesort`）。
    换句话说：那枚索引建的唯一理由（「某租户某段时间做了哪些操作」）今天仍然没有读者，
    它被选中只是因为前缀撞上了租户键。

    **别拿 `key_len=8` 当「`created_at` 没参与」的证据**——变异 M2 否证的正是这一格：
    把排序键换成 `created_at.desc()` 之后 `key_len` 逐字不变，变的是 Extra（filesort 消失、
    换成 `Backward index scan`）。`key_len` 量的是**定位前缀**（这里只有 `tenant_id` 参与 ref
    定位），索引里被顺序消费的那一段不进这个数。所以这一发真正承重的是第四格断言，不是第三格。

    行数门槛是这一发的一部分：5 行时优化器改挑主键倒扫（本机现量 `Backward index scan`），
    所以这一发刻意先铺 400 + 200 行。计划读数与版本绑定（模块头写了 8.4.13），
    红在这里意味着要重读口径，而不是要改读端。
    """
    world = _seed(book)
    _bulk_rows(book, own=_BULK_ROWS, other=_BULK_ROWS // 2)
    assert (
        _count(book, "select count(*) from audit_log where tenant_id = :t", t=_TENANT) == _BULK_ROWS
    ), "统计量没铺上，计划读数就没有意义"

    def first_page() -> object:
        return list_audit_log(
            book.make(),
            tenant_id=_TENANT,
            operator_id=world.auditor_id,
            page_size=_PAGE_SIZE,
        )

    plan = _explain_real(engine, book, first_page)
    assert plan["type"] != "ALL", "列表那一读在全表扫"
    assert plan["key"] == "ix_audit_log_tenant_created_at", f"实际计划：{plan}"
    # 这一格只钉「定位前缀 = tenant_id 一列」，**不钉 created_at 有没有被顺序消费**（见 docstring）
    assert plan["key_len"] == "8", (
        f"key_len={plan['key_len']}：定位前缀不再只是 tenant_id，索引形状或谓词形状变了"
    )
    assert "filesort" in plan["Extra"].lower(), (
        f"没有 filesort（Extra={plan['Extra']}）：排序改由索引承担，"
        "「这枚复合索引的 created_at 那一半没有读者」那句要改口"
    )

    # 动作过滤那一读同理：`ix_audit_log_action` 出现在 possible_keys 里**而不被选**。
    # 单独一发是因为它跟上一页是**同一条语句的形状**（只多一个谓词），拆开发就要重复铺 600 行；
    # 合在一起读的是「加一枚有索引的过滤器，优化器仍然不看那枚索引」。
    def action_page() -> object:
        return list_audit_log(
            book.make(),
            tenant_id=_TENANT,
            operator_id=world.auditor_id,
            page_size=_PAGE_SIZE,
            action=LOGIN_ACTION,
        )

    filtered = _explain_real(engine, book, action_page)
    assert "ix_audit_log_action" in filtered["possible_keys"], f"{filtered['possible_keys']}"
    assert filtered["key"] != "ix_audit_log_action", f"动作索引被选中了：{filtered}"


def test_the_trail_shape_uses_the_request_id_index_and_refilters_tenant(
    engine: Engine, book: SessionBook
) -> None:
    """轨迹那一读走 `ix_audit_log_request_id`，`key_len=259` 说清整根 `varchar(64)` 都用上了。

    为什么替身级出不来：SQLite 的查询计划在这里既不可读也不同形。这一发的价值有两层：
    一是给「一次请求的账」这个查询形状一个库侧凭据（`request_id` 索引不是装饰）；
    二是 `key_len=259` 反过来量出**租户键不在索引里**——`tenant_id` 是回表后 `Using where`
    再筛的。这件事与 R2 的折叠叠在一起就是本档最该留住的一句风险：
    **谓词是「折叠后的 request_id 命中若干行，再筛租户」**，
    所以跨租户的同名 id 会被**扫到**（只是不会**交出**），审计面的租户边界靠的是那一句
    `Using where` 而不是索引。它今天是对的，但它没有索引级的强制力。
    """
    world = _seed(book)
    _bulk_rows(book, own=_BULK_ROWS, other=_BULK_ROWS // 2)
    own_id = _write(book, world, request_id="req-trail-target")
    # 旁租户那行的 actor 是本租户的人：`actor_id` 的外键只认 `user(id)`，不管租户——
    # 这正是「库里能躺着跨租户同名的行，而谓词仍要回表筛租户」在形制上的根据。
    _write(book, world, request_id="req-trail-target", tenant_id=_OTHER_TENANT)

    def trail_read() -> object:
        return read_request_trail(
            book.make(),
            tenant_id=_TENANT,
            operator_id=world.auditor_id,
            request_id="req-trail-target",
            page_size=_PAGE_SIZE,
        )

    plan = _explain_real(engine, book, trail_read)
    assert plan["type"] == "ref", f"轨迹那一读不是 ref：{plan}"
    assert plan["key"] == "ix_audit_log_request_id", f"实际计划：{plan}"
    assert plan["key_len"] == "259", (
        f"key_len={plan['key_len']}：request_id 没被整根用满，"
        "或索引形状变了（varchar(64) 的 utf8mb4 = 64*4+2+2）"
    )
    assert "using where" in plan["Extra"].lower(), (
        "Extra 里没有 Using where：租户谓词不再回表筛，口径要重读"
    )

    trail = read_request_trail(
        book.make(),
        tenant_id=_TENANT,
        operator_id=world.auditor_id,
        request_id="req-trail-target",
        page_size=10,
    )
    assert [row.audit_id for row in trail.items] == [own_id], (
        "同名 request_id 的旁租户行被交出来了——租户边界靠的应当是那句 Using where"
    )


def test_a_null_request_id_is_listed_but_never_matches_an_equality_predicate(
    book: SessionBook,
) -> None:
    """`request_id` 为 NULL 的行**照样出现在列表页**，而任何等值谓词都匹配不到它。

    这一发不是「SQLite 也给得出所以不算新证」——它的读数是**两半合起来**才成立：
    列表页交出这一行（口径三③ 说的「真实存在过的请求」），轨迹页对任何 id 都交空页
    （`request_id = X` 在 SQL 三值逻辑里对 NULL 恒为 unknown）。替身级钉的是同一句的
    服务端契约，而「不经中间件的直调通路落库就是 NULL」这件事要在真库上成立一次才算账面。
    靶子用的正是生产写者那条 `request_id or None`（`record_auth_event`），不是手工造的值。
    """
    world = _seed(book)
    null_row = _write(book, world, request_id="", action=LOGOUT_ACTION)
    keyed = _write(book, world, request_id="req-null-control")

    read = book.make()
    page = list_audit_log(read, tenant_id=_TENANT, operator_id=world.auditor_id, page_size=10)
    assert [row.audit_id for row in page.items] == [keyed, null_row]
    naked = next(row for row in page.items if row.audit_id == null_row)
    assert naked.request_id is None
    assert naked.action == LOGOUT_ACTION

    # 空白坐标在真库上仍是**裸 ValueError**，不是空页。这一发不为证方言（它压根不发 SQL），
    # 而为证「HTTP 面被 `pattern=r"\S"` 提前挡成 422、直调方拿到裸 ValueError ⇒ 500」那道分工
    # 在两个方言上同形——库里此刻确实躺着一条 NULL 行，最容易被我方读成「空串=没带键」的形状。
    with pytest.raises(ValueError):
        read_request_trail(
            book.make(),
            tenant_id=_TENANT,
            operator_id=world.auditor_id,
            request_id="   ",
            page_size=10,
        )

    # 非空白却匹配不到的 id 才是空页：等值谓词对 NULL 恒为 unknown（SQL 三值逻辑），
    # 于是轨迹页只能说「这一次没有可出示的审计行」——库里有行，而那行没有键。
    trail = read_request_trail(
        book.make(),
        tenant_id=_TENANT,
        operator_id=world.auditor_id,
        request_id=LOGOUT_ACTION,
        page_size=10,
    )
    assert trail.items == ()
    assert trail.next_after_id is None
    assert (
        _count(
            book,
            "select count(*) from audit_log where tenant_id = :t and request_id is null",
            t=_TENANT,
        )
        == 1
    )
