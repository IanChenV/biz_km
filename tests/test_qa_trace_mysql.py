r"""`qa_retrieval_trace` 与 `qa_message.request_id` 在真 MySQL 8.4 上的读数（默认 skip）。

同题的替身级那一档在 `tests/test_qa_trace_persistence.py`（服务层）与
`tests/test_api_qa_trace.py`（HTTP 层），钉的是**契约形状**：一行一格、`kept` 跟引用而不跟榜、
榜宽上界、清空全表之后问答链一字不变、四种读不到并成同一句 404、`None` 不折成空串。
本文件一条都不重复——那些读数换引擎不会变，重复一遍只会多一堆跑不到的绿。
这里只取 SQLite **结构性给不出**的读数，每一发旁边点名它为什么出不来。

五组：

1. **库形状**（R1，四发）。`information_schema` 里此刻真建出了什么：本表索引集**逐名点数**
   且**零枚 `fk_` 自动索引**——0008 口径 1 那条算术（「唯一键首列取 `message_id`，于是它同时
   充当那条外键的索引」）在离线 DDL 比对里**根本看不见**，两侧都会照样渲染出同一条唯一键，
   只有库里答得答「InnoDB 有没有另外补一枚」（R1a，配全库 `fk_%` 枚数作正对照，否则「零命中」
   与「探针写错」同形）；列的真类型——`stage` 是 `varchar(16)` 而**不是** ENUM，与邻表
   `qa_message.role` 的 `enum('user','assistant')` 同屏对照（R1b，那条对照同时证明探针分得开
   两者，SQLite 上两列都是 TEXT）；`0009` 那句不带 `AFTER` 的 `ADD COLUMN` 让 `request_id`
   落在库的**末列**而它在模型声明序里排第 15——「摆在 `latency_ms` 之后」只在元数据层为真
   （R1c，物理列序跟的是迁移历史，SQLite 上 `create_all` 一次成形因此永远看不出来）；
   中文列注释**逐字**回来且与模型声明逐条对拍（R1d）。
2. **外键的三条方向**（R2，三发）。两跳级联（`qa_session → qa_message → qa_retrieval_trace`）
   真点火、`delete_rule` 从库里读而不是从模型读（R2a）；`chunk_id` 无外键而 `message_id`
   撞 1452（R2b，0008 口径 9 的兑现，也是「块重建之后榜仍说它当时排第几」这句口径的库侧来源）；
   删掉主人之后榜**一行不少**而谁都读不到（R2c，`owner_id` 的 SET NULL 与 `traces.py` 口径 6
   落在同一格上）。
3. **折叠 collation**（R3，四发）。`utf8mb4_0900_ai_ci` 把 `stage` 的大小写与重音**折成一档**
   却**不折**尾部空格（NO PAD）：于是唯一键在 `'RERANKED'` 上撞 1062（R3a）、在 `'reranked '`
   上放行（R3b）；`group by stage` 把两行并成一档而 `read_retrieval_trace` 仍交两档（R3c）——
   这是硬规矩 10「并档不是少数了几条」在库侧的第二次现量；两个只差大小写的 `request_id`
   被同一条 `WHERE` 一起找回（R3d，硬规矩 14 那一族第一次落到归因读端，且它是**客户端可控**
   的：`main.py:_resolve_request_id` 的白名单含 `A-Z` 且明写不做归一，`ActorContext` 只挡空串
   与长度）。
4. **写者与提交**（R4，一发）。走生产写者落一整个回合：榜的十条 INSERT 全部排在**那一次**
   `COMMIT` 之前，且提交之前在另一条物理连接上连一行都读不到——「trace 挂在已有提交点上」
   （硬规矩 5 的那条禁语）在库侧的读法（R4a）。**本发换了量具**，理由写在 `_turn_log` 的
   docstring 里：`sql_trace_support.transaction_verdicts` 按**语句首词**认事务边界，而 pymysql
   的 `commit()` 是一条不走 cursor 的裸命令，于是那条在 SQLite 上有牙的判据在这里**恒空**——
   「量具静默返回空集」正是本仓反复登记的那一族。
5. **取值域与时间精度**（R5，两发）。`stage` 不是 ENUM，所以认不出的档名**落得下**，而 17 个
   字符在严格模式下撞 1406（R5a；SQLite 无长度约束，这一格结构性问不出）；`created_at` 的
   `server_default` 在库里回的是 `now()`，**默认值只到秒**，而列本身留得住六位微秒（R5b）——
   「微秒靠 ORM 默认」那句 0008 口径 8 的注释第一次有读数。

**量具自身的坑（本文件现量，不是推测）**：`mysql` 命令行客户端的默认字符集不是 utf8mb4，
于是 `column_comment` 里的中文回 `??????`；带 `--default-character-set=utf8mb4` 复跑即逐字
回来。**那不是库坏了**——本文件的注释回读一律走 ORM 那条连接（应用侧字符集本来就对），
拿 CLI 读数当结论会写出「中文注释没建出来」这句假话。这是硬规矩 12「同一台库两根管子两个
答案」的**第三种载体：客户端字符集**（前两种是 rowcount 与连接期排序规则）。

**破坏范围**：只在 `MYSQL_DATABASE` 指到的那一枚 scratch 库上跑 `alembic upgrade head`
（不 downgrade），指到主库 `kb` 或空库名时**当场 skip**；删除范围只有自己的两枚租户
（990_123 / 990_124）。**本文件不建库也不删库**（建库是用户动作，`rules/environment.md`）。
租户号占用判据**必须排除本文件**，否则数到自己那两枚：
`grep -rhn "^_\(OTHER_\)\?TENANT = " tests/*.py --exclude=test_qa_trace_mysql.py`
`| sed 's/.*= //' | sort -u` 现量到 990_122 为止，123 / 124 因此未占。

跑法（口令取法见 `.claude/rules/environment.md`，只从容器环境取，不落任何文件；库由 root
建好并 `grant all`）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=kb_p8r3 \
      uv run pytest tests/test_qa_trace_mysql.py -q --no-cov -rs

`mysql8_engine` 那两道 skip（没配口令 / 不是 8.x）在本档**仍是 skip 而不是 fail**——
看 passed 数不要看退出码（硬规矩 24）。
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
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
from kb.core.errors import NotFoundError
from kb.db.models import QaMessage, QaRetrievalTrace, Tenant  # 经包出口 import，全表登记
from kb.services.generation.outcome import AnswerCitation, AnswerOutcome
from kb.services.qanswer.records import open_qa_session, record_answer, record_question
from kb.services.qanswer.traces import read_retrieval_trace, record_retrieval_trace
from kb.services.retrieval.trace import RetrievalTrace, TraceStage
from mysql_race_support import SessionBook, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]

_TENANT = 990_123
#: R2c 的「别人的消息」与 R3d 的第二枚租户要真有第二枚租户：`tenant_id` 不建外键，
#: 但 `owner_id` 建，所以那一支必须配一个真存在的用户。
_OTHER_TENANT = 990_124

_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

_SCHEMA_SCOPE = "table_schema = database()"

#: R5a 的 1406 与 R3a 的「拒绝落库」都依赖严格模式；口径变了它们一起失效
#: （`rules/migrations.md`），所以做成**断言**而不是模块头的说明。
_REQUIRED_SQL_MODE = "STRICT_TRANS_TABLES"

_MYSQL_DUPLICATE_KEY = 1062
_MYSQL_CHILD_FK_FAILURE = 1452
_MYSQL_VALUE_TOO_LONG = 1406

#: 本表的三条索引全集。多一枚就是「0008 口径 1 那条算术没兑现」，少一枚就是探针或迁移坏了。
_BOARD_INDEXES = frozenset(
    {
        "PRIMARY",
        "uq_qa_retrieval_trace_message_tenant_stage_ordinal",
        "ix_qa_retrieval_trace_tenant_id",
    }
)
_UNIQUE_KEY = "uq_qa_retrieval_trace_message_tenant_stage_ordinal"
#: 全库此刻的 `fk_%` 自动索引枚数。**它是 0007 那批的同数**——本表一枚都没添。
#: 拿它作正对照挡的是「探针写错」：`index_name like 'fk_%'` 里的下划线是通配符，
#: 漏写转义会得到一个更大的集合而不是零个。
_FK_AUTO_INDEXES = 11

#: 榜上的块 id。与 `tests/test_qa_trace_persistence.py` 同源同值，但**逐字复制而不 import**：
#: 本文件要钉的是「四档各榜宽 = 落库行数」这条算术在真库上成立，而从替身级 import 常量会让
#: 那边改数值时这边静默跟着改——两条独立证据合成一条，红就分不清是谁变的。
DENSE_IDS = (7001, 7002, 7003)
SPARSE_IDS = (7003, 7004)
FUSED_IDS = (7004, 7003, 7001)
RERANKED_IDS = (7003, 7001)
#: 满榜的行数，也是 R4a 里 `INSERT INTO qa_retrieval_trace` 该出现的次数
BOARD_ROWS = len(DENSE_IDS) + len(SPARSE_IDS) + len(FUSED_IDS) + len(RERANKED_IDS)

_STAGE = "reranked"
#: 折叠后与 `_STAGE` 同值的三种写法：大小写、重音、尾部空格。**第三种不该折叠**（NO PAD）
_STAGE_UPPER = "RERANKED"
_STAGE_ACCENTED = "réranked"
_STAGE_TRAILING = "reranked "
#: 认得出档序而不在 `TraceStage` 里的档名（≤ 列宽，落得下）
_STAGE_UNKNOWN = "graph_walk"
#: 超过 `varchar(16)` 一档（R5a 的靶子，17 字符）
_STAGE_TOO_LONG = "cross_encoder_rer"

_REQUEST_ID = "p8r3-ATTRACT-7F2A"
#: 与上一枚只差大小写：我方层它是另一发请求，库里它是同一个值
_REQUEST_ID_ALT = "p8r3-attract-7f2a"

#: 一个**刻意带微秒**的 naive UTC 时刻。不用 `utc_now()` 的读数：「ORM 那一路恰好拿到非零
#: 微秒」是 1e-6 的偶发，会造出一发偶发红且归因困难的用例（同 `test_api_qa_sessions_mysql.py`）
_T_SUBSECOND = datetime(2026, 12, 17, 5, 6, 7, 123456)

_BOARD_INSERT = (
    "insert into qa_retrieval_trace "
    "(message_id, tenant_id, stage, ordinal, chunk_id, kept, truncated) "
    "values (:m, :t, :s, :o, :c, :k, :x)"
)
_TIMED_INSERT = (
    "insert into qa_retrieval_trace "
    "(message_id, tenant_id, stage, ordinal, chunk_id, kept, truncated, created_at) "
    "values (:m, :t, :s, :o, :c, :k, :x, :ts)"
)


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

    次序按**现量的**外键边来（不是按表名猜）：本表先走（它挂着 `qa_message`），
    然后 `feedback`、消息、会话、人、租户。方向要说清——`qa_message.session_id` 那条
    CASCADE 意味着「删会话会顺手带走消息与榜」，把子表排在前面**不是必需而是纪律**：
    R2a 的结论恰好依赖「级联边住在子表那一侧」被逐条量过，清场顺手靠级联会把漏删洗成绿。
    """
    with eng.begin() as conn:
        for table in ("qa_retrieval_trace", "feedback", "qa_message", "qa_session", "user"):
            for tenant in (_TENANT, _OTHER_TENANT):
                conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": tenant})
        for tenant in (_TENANT, _OTHER_TENANT):
            conn.execute(text("delete from tenant where id = :t"), {"t": tenant})


def _rows(bind: Session, statement: str, **params: object) -> list[tuple[Any, ...]]:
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


def _column(bind: Session, table: str, column: str) -> dict[str, Any]:
    """`information_schema.columns` 上那一行的读数（按列名取，不按位置取，省得加列就错位）。"""
    found = _rows(
        bind,
        f"select column_name, ordinal_position, data_type, column_type, is_nullable, "
        f"column_default, collation_name, datetime_precision, column_comment "
        f"from information_schema.columns "
        f"where {_SCHEMA_SCOPE} and table_name = :t and column_name = :c",
        t=table,
        c=column,
    )
    assert len(found) == 1, f"{table}.{column} 在库里出现 {len(found)} 次"
    keys = (
        "column_name",
        "ordinal_position",
        "data_type",
        "column_type",
        "is_nullable",
        "column_default",
        "collation_name",
        "datetime_precision",
        "column_comment",
    )
    return dict(zip(keys, found[0], strict=True))


def _fk_delete_rules(bind: Session, table: str) -> dict[str, str]:
    """`{本表列名: 那条外键的 ON DELETE 规则}`。走 `key_column_usage` 而不是 `statistics`：
    后者给的是索引，而「被级联吞掉」与「被 RESTRICT 挡着」是**约束**的属性。"""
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
    硬规矩 12 要求写完回读，所以「落没落」一律由调用方另发一条 SELECT 判。
    """
    session = book.make()
    try:
        session.execute(text(statement), params)
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        return _errno(exc)
    return None


def _insert_board_row(
    book: SessionBook,
    message_id: int,
    stage: str,
    ordinal: int,
    chunk_id: int,
    *,
    tenant_id: int = _TENANT,
    kept: int = 1,
    truncated: int = 0,
) -> int | None:
    """**绕过写侧**往榜里塞一行（库外写入的形态），回错误号。

    绕开 `record_retrieval_trace` 是这一组的本体而不是取巧：折叠、孤儿 `chunk_id`、超上界
    这些现场，生产写者在结构上产不出来（它只发 `TraceStage` 的四枚 value，且从不重复名次），
    于是「库里会出现吗」的答案是「会，只要有人直连」——R3 与 R5 的判定都挂在这句话上。
    """
    return _attempt(
        book,
        _BOARD_INSERT,
        m=message_id,
        t=tenant_id,
        s=stage,
        o=ordinal,
        c=chunk_id,
        k=kept,
        x=truncated,
    )


def _board_rows(book: SessionBook, message_id: int) -> int:
    """把满榜按库外写入落下去，回**落成的行数**（回读数的，不是 `insert` 报的）。"""
    slots = [
        (stage.value, ordinal, chunk_id)
        for stage, ids in (
            (TraceStage.DENSE, DENSE_IDS),
            (TraceStage.SPARSE, SPARSE_IDS),
            (TraceStage.FUSED, FUSED_IDS),
            (TraceStage.RERANKED, RERANKED_IDS),
        )
        for ordinal, chunk_id in enumerate(ids, start=1)
    ]
    for stage, ordinal, chunk_id in slots:
        assert _insert_board_row(book, message_id, stage, ordinal, chunk_id) is None
    read = book.make()
    return int(
        str(
            read.execute(
                text("select count(*) from qa_retrieval_trace where message_id = :m"),
                {"m": message_id},
            ).scalar()
        )
    )


def _count(book: SessionBook, statement: str, **params: object) -> int:
    """在新会话上取一个计数（回读通道，与写通道不同连接）。"""
    session = book.make()
    return int(str(session.execute(text(statement), params).scalar()))


def _scalar(book: SessionBook, statement: str, **params: object) -> Any:
    session = book.make()
    return session.execute(text(statement), params).scalar()


@dataclass(frozen=True, slots=True)
class _World:
    """一发库读需要的最小账面：两枚租户、三个人、一回合（问 + 答，**不含榜**）。"""

    owner_id: int
    colleague_id: int
    other_owner_id: int
    session_id: int
    question_id: int
    answer_id: int


def _outcome(trace: RetrievalTrace | None = None, *kept: int) -> AnswerOutcome:
    """一条答案账。引用编号必须从 1 稠密（`AnswerOutcome.__post_init__` 的构造期闸）。"""
    return AnswerOutcome(
        content="按制度需提前提交并提供发票原件。",
        citations=tuple(
            AnswerCitation(
                number=number,
                chunk_id=chunk_id,
                document_id=11,
                version_id=21,
                ordinal=number,
                title="差旅报销制度",
                kind="paragraph",
            )
            for number, chunk_id in enumerate(kept, start=1)
        ),
        requested_model="qwen-plus",
        model="qwen-plus",
        trace=trace,
    )


def _board() -> RetrievalTrace:
    """一份满榜。走 `RetrievalTrace.build` 而不手搭 `StageRanking`（那条构造期闸也要跑到）。"""
    boards: dict[TraceStage, tuple[tuple[int, ...], bool]] = {
        stage: (ids, False)
        for stage, ids in (
            (TraceStage.DENSE, DENSE_IDS),
            (TraceStage.SPARSE, SPARSE_IDS),
            (TraceStage.FUSED, FUSED_IDS),
            (TraceStage.RERANKED, RERANKED_IDS),
        )
    }
    return RetrievalTrace.build(boards)


def _seed(book: SessionBook) -> _World:
    """建账面并**提交**：后面的格子用另一条 Session 读（`NullPool` ⇒ 另一条物理连接）。

    榜**不落**——R2 / R3 要的是「库外写入」与「无榜的回合」两种现场，各自显式造；
    而榜由生产写者落下的那一格是 R4a 的本体，不能既当夹具又当被测对象。
    人走 `f.make_user` 而不是名册的 `create_user`（后者要口令，本文件一发都不验凭据）；
    租户**直构**而不走 `f.make_tenant`：那枚工厂不收 `id`，而本文件全部 `tenant_id` 谓词与
    `_wipe` 都按两枚固定号点名，自增号会让清场删不到自己。
    会话与两条消息走 `records.py` 的**生产写者**——这一档要连写者一起过库，
    直构 ORM 实体就把那一半让出去了。
    """
    session = book.make()
    tenant = Tenant(id=_TENANT, name="归因复核", slug=f"p8r3-trace-{_TENANT}")
    other = Tenant(id=_OTHER_TENANT, name="旁租户", slug=f"p8r3-trace-{_OTHER_TENANT}")
    session.add_all([tenant, other])
    session.flush()
    owner = f.make_user(session, tenant, "trace-owner")
    colleague = f.make_user(session, tenant, "trace-colleague")
    other_owner = f.make_user(session, other, "trace-foreign")
    owner_id, colleague_id, other_owner_id = int(owner.id), int(colleague.id), int(other_owner.id)
    session_id = open_qa_session(
        session,
        tenant_id=_TENANT,
        owner_id=owner_id,
        profile_id="qwen-plus",
        kb_ids=[1],
        title_seed="差旅报销",
    )
    question_id = record_question(
        session,
        tenant_id=_TENANT,
        session_id=session_id,
        ordinal=0,
        content="差旅住宿的报销标准是多少？",
        request_id=_REQUEST_ID,
    )
    answer_id = record_answer(
        session,
        tenant_id=_TENANT,
        session_id=session_id,
        ordinal=1,
        outcome=_outcome(None, 7003, 7001),
        request_id=_REQUEST_ID,
    )
    world = _World(
        owner_id=owner_id,
        colleague_id=colleague_id,
        other_owner_id=other_owner_id,
        session_id=session_id,
        question_id=question_id,
        answer_id=answer_id,
    )
    session.commit()
    return world


def _extra_answer(
    book: SessionBook,
    *,
    owner_id: int,
    tenant_id: int = _TENANT,
    request_id: str | None = None,
) -> tuple[int, int]:
    """再落一回合（新会话 + 一问一答，无榜），回 `(session_id, answer_id)`。

    本文件用它造**第二场会话**：R2a 的第二跳与 R3d 的第二枚 `request_id` 各需要一个不带榜的
    答案行，而重复 `_seed` 会撞租户主键（它是模块级常量而非自增）。
    """
    session = book.make()
    session_id = open_qa_session(
        session,
        tenant_id=tenant_id,
        owner_id=owner_id,
        profile_id="qwen-plus",
        kb_ids=[1],
        title_seed="第二场",
    )
    record_question(
        session,
        tenant_id=tenant_id,
        session_id=session_id,
        ordinal=0,
        content="市内交通呢？",
        request_id=request_id,
    )
    answer_id = record_answer(
        session,
        tenant_id=tenant_id,
        session_id=session_id,
        ordinal=1,
        outcome=_outcome(None, 7003, 7001),
        request_id=request_id,
    )
    session.commit()
    return session_id, answer_id


# ------------------------------------------------------- R1 库形状（information_schema）


def test_the_board_landed_with_exactly_three_indexes_and_no_auto_fk(book: SessionBook) -> None:
    """本表索引集逐名点数，且 0008 口径 1 那条算术兑现：**零枚 `fk_` 自动索引**。

    为什么替身级出不来：`create_all` 与 `alembic upgrade head --sql` 两侧渲染的都是同一条
    唯一键声明，离线比对**看不见** InnoDB 会不会因为「外键列不是任何索引的首列」另补一枚——
    那是执行期的库属性，不是 DDL 文本的属性。
    """
    read = book.make()
    board = _index_map(read, "qa_retrieval_trace")

    assert set(board) == _BOARD_INDEXES
    assert board["PRIMARY"] == ("id",)
    assert board["ix_qa_retrieval_trace_tenant_id"] == ("tenant_id",)
    # 列序逐位钉：首列是 message_id 而不是路线图示意里的 tenant_id（0008 口径 1 的那次改序）
    assert board[_UNIQUE_KEY] == ("message_id", "tenant_id", "stage", "ordinal")
    assert not [name for name in board if name.startswith("fk_")]

    # 正对照：全库确实有 `fk_` 自动索引，且枚数与 0007 那批**同为 11**——本表一枚都没添。
    # 少了这一发，「本表零枚」分不清是算术兑现还是探针写错（`like 'fk\_%'` 的转义也是这一发
    # 在兜：漏转义会让下划线当通配符用，数出一个更大的集合而不是零个）。
    auto = _rows(
        read,
        f"select table_name, index_name from information_schema.statistics "
        f"where {_SCHEMA_SCOPE} and index_name like 'fk\\_%' "
        f"group by table_name, index_name",
    )
    assert len(auto) == _FK_AUTO_INDEXES
    # 点名一枚同链上的兄弟表：`feedback.message_id` 有声明的 `index=True` 因此**不**自动补，
    # 而 `triaged_by` 没有声明索引因此补了——本表与 `feedback` 的差别正是这条算术的形状。
    assert ("feedback", "fk_feedback_triaged_by_user") in {
        (str(table), str(index)) for table, index in auto
    }


def test_the_stage_column_is_varchar_not_enum_while_its_neighbour_is(book: SessionBook) -> None:
    """列的真类型：`stage` 是 `varchar(16)` 且**带串排序规则**，邻表 `role` 才是 ENUM。

    为什么替身级出不来：SQLite 的 ENUM 就是 TEXT，两列在替身级逐字同形——
    「遵 0007 定案 2：新枚举一律 VARCHAR + 取值逐字冻结」这句话在 SQLite 上**无从证伪**。
    同屏对照 `qa_message.role` 挡的是另一件事：`data_type` 探针分得开 enum 与 varchar，
    否则「回 varchar」也可能只是查询压根没读到东西。
    """
    read = book.make()
    stage = _column(read, "qa_retrieval_trace", "stage")
    role = _column(read, "qa_message", "role")

    assert stage["data_type"] == "varchar"
    assert stage["column_type"] == "varchar(16)"
    assert stage["is_nullable"] == "NO"
    # 折叠 collation 挂在**列**上（与连接那枚恰好同名，所以「连接是 utf8mb4」不构成豁免——
    # 硬规矩 11 那条同族事实在本表第二次现量）
    assert stage["collation_name"] == "utf8mb4_0900_ai_ci"
    assert role["data_type"] == "enum"
    assert role["column_type"] == "enum('user','assistant')"

    assert _column(read, "qa_retrieval_trace", "kept")["column_type"] == "tinyint(1)"
    assert _column(read, "qa_retrieval_trace", "truncated")["column_type"] == "tinyint(1)"
    assert _column(read, "qa_retrieval_trace", "ordinal")["data_type"] == "int"
    assert _column(read, "qa_retrieval_trace", "created_at")["column_type"] == "datetime(6)"
    assert _column(read, "qa_retrieval_trace", "created_at")["datetime_precision"] == 6


def test_the_added_column_lands_last_not_where_the_model_declares_it(
    book: SessionBook,
) -> None:
    """0009 那句不带 `AFTER` 的 `ADD COLUMN`：库里 `request_id` 在**末列**，声明序里不是。

    为什么替身级出不来：替身级走 `Base.metadata.create_all`，物理列序**恒等于**声明序，
    这一格结构上问不出。它是 `db/models/qa.py` 那段注释的边界条件——注释说「声明在
    `latency_ms` 之后」，那在元数据层为真，而**库里它排在 `degraded_codes` 与两枚时间戳后面**。
    后果不是 bug 而是纪律：任何按列位置取数的语句（`select *` 加下标、`load data infile`）
    在两种通路下会拿到不同的列，所以本仓的读端一律按列名点。
    """
    read = book.make()
    declared = list(QaMessage.__table__.columns.keys())
    total = _count(
        book,
        f"select count(*) from information_schema.columns "
        f"where {_SCHEMA_SCOPE} and table_name = 'qa_message'",
    )

    physical = {
        str(name): int(str(pos))
        for name, pos in _rows(
            read,
            f"select column_name, ordinal_position from information_schema.columns "
            f"where {_SCHEMA_SCOPE} and table_name = 'qa_message'",
        )
    }
    assert total == len(declared)  # 两侧同数：库里没有模型之外的野列，也没有漏建的列

    request_position = physical["request_id"]
    declared_position = declared.index("request_id") + 1
    assert request_position == total  # 库里是末列
    assert declared_position < total  # 声明序里不是
    assert physical["degraded_codes"] > declared.index("degraded_codes") + 1  # 同一条历史
    # 逐位对照：**只有尾部那几列**错位，前面的列两种序一致（挡的是「整个顺序都漂了」）
    assert [physical[name] for name in ("id", "session_id", "ordinal", "role")] == [1, 2, 3, 4]


def test_the_chinese_column_comments_come_back_verbatim(book: SessionBook) -> None:
    """中文列注释从库里逐字回来，且**与模型声明逐条对拍**而不是重抄一遍字面值。

    为什么替身级出不来：SQLite 丢列注释（`information_schema` 不存在，`sqlite_master` 里
    也没有列级注释），所以「迁移把注释写丢了」这类漂移在替身级**没有任何读者**。
    对拍方向选模型 → 库：模型是唯一真值，`migrations/versions/0008_*.py` 是同形重述的那一份，
    漂移要红在重述那一份上（同一族的先例是 `rules/migrations.md` 的 DDL 文本比对）。

    **量具坑点名**：同一句查询在 `mysql` 命令行上回 `??????`（客户端默认字符集不是 utf8mb4），
    那不是库坏了——见模块 docstring。
    """
    read = book.make()
    declared = {
        column.name: column.comment
        for column in QaRetrievalTrace.__table__.columns
        if column.comment
    }
    in_library = {
        str(name): str(comment)
        for name, comment in _rows(
            read,
            f"select column_name, column_comment from information_schema.columns "
            f"where {_SCHEMA_SCOPE} and table_name = 'qa_retrieval_trace' "
            f"and column_comment <> ''",
        )
    }

    assert set(in_library) == set(declared)  # 谁都没多、谁都没少
    for name, comment in declared.items():
        assert in_library[name] == comment, f"{name} 的列注释与模型声明分叉"
    # 非空断言（挡「两个空集合也相等」）：注释确实带中文，逐字回来而不是转义残留
    assert "dense / sparse / fused / reranked" in in_library["stage"]


# --------------------------------------------------------- R2 外键的三条方向


def test_the_board_disappears_with_its_answer_across_both_cascade_hops(
    book: SessionBook,
) -> None:
    """`delete_rule` 从库里读，且两跳级联真点火：删答案、删会话，榜都跟着一起没。

    为什么替身级**这一档**给不出的是「无条件」那句：`tests/conftest.py` 的 `db_session`
    自己开 `PRAGMA foreign_keys=ON` 才让级联点火，而 `roster_support.make_factory` 的引擎
    **故意不开**——替身级「FK 生不生效」是一个每引擎自选的开关，InnoDB 不是。
    本发同时把 `information_schema.referential_constraints` 的读数钉下来，让「CASCADE」
    不只是一句注释。
    """
    world = _seed(book)
    read = book.make()
    assert _fk_delete_rules(read, "qa_retrieval_trace") == {"message_id": "CASCADE"}

    assert _board_rows(book, world.answer_id) == BOARD_ROWS
    _attempt(book, "delete from qa_message where id = :i", i=world.answer_id)
    assert (
        _count(
            book, "select count(*) from qa_retrieval_trace where message_id = :m", m=world.answer_id
        )
        == 0
    )

    # 第二跳：删**会话**（不是删消息），于是 qa_session → qa_message → 本表 连走两级
    session_id, answer_id = _extra_answer(book, owner_id=world.owner_id)
    assert _board_rows(book, answer_id) == BOARD_ROWS
    _attempt(book, "delete from qa_session where id = :i", i=session_id)
    assert _count(book, "select count(*) from qa_message where session_id = :s", s=session_id) == 0
    assert (
        _count(book, "select count(*) from qa_retrieval_trace where message_id = :m", m=answer_id)
        == 0
    )


def test_orphan_chunk_ids_are_accepted_while_unknown_message_ids_are_not(
    book: SessionBook,
) -> None:
    """`chunk_id` **刻意无外键**（0008 口径 9）而 `message_id` 撞 1452：两格同屏对照。

    为什么替身级给不出错误号：SQLite 只回一枚笼统的 `IntegrityError`，
    「外键指不到父行」与「唯一键撞了」在替身级是同一个异常——而本文件要的恰恰是**这两个的
    差别**（一次重建抹掉历史归因 vs 一次笔误落不进去）。

    两格的业务后果各钉一句：孤儿 `chunk_id` 经读端**仍能交出**（榜说的是「当时排第几」，
    块没了这个事实仍然成立）；而「指向不存在的答案」根本落不下，所以端点侧不需要再判一次。
    """
    world = _seed(book)
    orphan = _insert_board_row(book, world.answer_id, _STAGE, 1, 999_999)
    assert orphan is None
    assert (
        _scalar(
            book,
            "select chunk_id from qa_retrieval_trace "
            "where message_id = :m and stage = :s and ordinal = 1",
            m=world.answer_id,
            s=_STAGE,
        )
        == 999_999
    )
    reading = read_retrieval_trace(
        book.make(), tenant_id=_TENANT, owner_id=world.owner_id, message_id=world.answer_id
    )
    assert [(s.stage, e.chunk_id) for s in reading.stages for e in s.entries] == [(_STAGE, 999_999)]

    orphan_message = _insert_board_row(book, 999_999, _STAGE, 1, 7003)
    assert orphan_message == _MYSQL_CHILD_FK_FAILURE
    # 正对照：同一条语句换一个真存在的 message_id 就落得下——挡的是「1452 来自别的列」
    assert _insert_board_row(book, world.answer_id, _STAGE, 2, 7003) is None


def test_deleting_the_owner_leaves_the_board_readable_by_nobody(book: SessionBook) -> None:
    """删掉主人 ⇒ `owner_id` 被 SET NULL：榜**一行不少**，而原来那个人也读不到。

    为什么替身级这一档给不出的是「行还在」：替身级的同名用例
    （`tests/test_api_qa_trace.py::test_a_message_whose_owner_was_nulled_out_reads_as_missing`）
    断的是 404，它不需要榜的行数也成立；本发钉的是 `NotFoundError` **同一刻**榜在库里
    一条未少——那才是「证据不会因为人走而蒸发」这句口径的库侧兑现。
    """
    world = _seed(book)
    assert _board_rows(book, world.answer_id) == BOARD_ROWS
    before = read_retrieval_trace(
        book.make(), tenant_id=_TENANT, owner_id=world.owner_id, message_id=world.answer_id
    )
    assert len(before.stages) == len(TraceStage)

    _attempt(
        book, "delete from `user` where id = :i and tenant_id = :t", i=world.owner_id, t=_TENANT
    )

    assert _count(book, "select count(*) from qa_retrieval_trace") == BOARD_ROWS
    assert (
        _scalar(book, "select owner_id from qa_session where id = :s", s=world.session_id) is None
    )
    with pytest.raises(NotFoundError):
        read_retrieval_trace(
            book.make(), tenant_id=_TENANT, owner_id=world.owner_id, message_id=world.answer_id
        )


# ------------------------------------------------------- R3 折叠 collation 一族


def test_the_unique_key_folds_stage_case_and_accents(book: SessionBook) -> None:
    """`(message_id, tenant_id, stage, ordinal)` 在真库上**不分大小写也不分重音**。

    为什么替身级出不来：SQLite 的 `=` 对 TEXT 逐字节比，`'reranked'` 与 `'RERANKED'` 是
    两个键，那条唯一约束结构上撞不出来。

    三发一起钉的是折叠的**边界**：大小写折、重音折、换一个名次就不折——少了最后那一发，
    「两次 1062」与「这张表拒绝任何第二次写入」同形（硬规矩 12 那一族的量具纪律）。
    """
    world = _seed(book)
    assert _insert_board_row(book, world.answer_id, _STAGE, 1, 7003) is None
    assert _insert_board_row(book, world.answer_id, _STAGE_UPPER, 1, 7004) == _MYSQL_DUPLICATE_KEY
    assert (
        _insert_board_row(book, world.answer_id, _STAGE_ACCENTED, 1, 7005) == _MYSQL_DUPLICATE_KEY
    )
    assert _insert_board_row(book, world.answer_id, _STAGE_UPPER, 2, 7004) is None
    # 撞掉的那两行**没有半行进库**（1062 是整条语句失败，不是部分成功）
    assert _count(book, "select count(*) from qa_retrieval_trace") == 2


def test_the_collation_is_no_pad_so_a_trailing_space_is_another_stage(
    book: SessionBook,
) -> None:
    """`utf8mb4_0900_ai_ci` 是 **NO PAD**：`'reranked '` 与 `'reranked'` 在唯一键上是两档。

    为什么替身级出不来，也为什么**不能拿 CLI 读数当结论**：尾部空格参不参与比较，
    SQLite 上永远参与（它压根不折），而 `mysql` 命令行那根管子回的是
    `latin1_swedish_ci`（**PAD SPACE**）——同一句比较在两根管子上一个真一个假，
    这正是硬规矩 12 已登记的那次现量。本发走 ORM 连接（应用侧排序规则），并回读
    `char_length` 证明空格不是被存储层剥掉的。
    """
    world = _seed(book)
    assert _insert_board_row(book, world.answer_id, _STAGE, 1, 7003) is None
    assert _insert_board_row(book, world.answer_id, _STAGE_TRAILING, 1, 7004) is None
    # 正对照：逐字重写同一串必然撞 1062——否则「放行」可能来自任何别的原因
    assert _insert_board_row(book, world.answer_id, _STAGE, 1, 7005) == _MYSQL_DUPLICATE_KEY
    assert int(
        str(
            _scalar(
                book,
                "select char_length(stage) from qa_retrieval_trace "
                "where message_id = :m and chunk_id = :c",
                m=world.answer_id,
                c=7004,
            )
        )
    ) == len(_STAGE_TRAILING)


def test_grouping_by_stage_merges_two_boards_that_the_reader_keeps_apart(
    book: SessionBook,
) -> None:
    """同一格事实的**两侧**：`group by stage` 并成一档两行，`read_retrieval_trace` 交两档。

    为什么替身级出不来：SQLite 不折叠，两边都会交两档，那个反差根本不存在。

    这一发不为难读端（`_group` 逐字交出库里存的那串是刻意的口径，替身级已钉），
    它钉的是**运维那条聚合读法**：`select stage, count(*) … group by stage` 在真库上会
    把两种写法并成一档，于是「这一档整体掉了多少」的**行数与档数不等**。硬规矩 10 那句
    「并档不是少数了几条」在库侧的第二次现量（第一次是 `audit_log` 的 `group by`）。
    """
    world = _seed(book)
    assert _insert_board_row(book, world.answer_id, _STAGE, 1, 7003) is None
    assert _insert_board_row(book, world.answer_id, _STAGE_UPPER, 2, 7004) is None

    groups = _rows(
        book.make(),
        "select stage, count(*) from qa_retrieval_trace where message_id = :m group by stage",
        m=world.answer_id,
    )
    assert len(groups) == 1  # 并档
    assert int(str(groups[0][1])) == 2  # 而行数没少

    reading = read_retrieval_trace(
        book.make(), tenant_id=_TENANT, owner_id=world.owner_id, message_id=world.answer_id
    )
    assert tuple(s.stage for s in reading.stages) == (_STAGE, _STAGE_UPPER)  # 读端分档
    assert sum(len(s.entries) for s in reading.stages) == 2


def test_two_request_ids_differing_only_in_case_match_the_same_where(
    book: SessionBook,
) -> None:
    """两个只差大小写的 `request_id` 在库里是**同一个值**：一条 `WHERE` 找回两轮。

    为什么替身级出不来：SQLite 的 `=` 逐字节比，这条谓词只会命中一枚。

    **它是可达的，不是假想**（写这一格前先读了验形那一层，否则这条就是编的）：
    `main.py:_resolve_request_id` 的白名单是 `[A-Za-z0-9._-]`——含大写，且那个 docstring
    明写「不做 strip、也不做归一」；`services/agent/context.py` 的 `ActorContext` 只挡空串
    与长度。于是 `x-request-id: P8R3-ATTRACT-7F2A` 与另一发小写的送法都会**原样**落库。
    后果点名在运维读法上（端点按 `message_id` 直取，不受影响）：拿日志里那一串去
    「找回那一轮」会一次捞回两轮，而库里没有任何一格说「这是折叠出来的」。
    """
    world = _seed(book)
    _, second_answer = _extra_answer(book, owner_id=world.owner_id, request_id=_REQUEST_ID_ALT)

    assert len({_REQUEST_ID, _REQUEST_ID_ALT}) == 2  # 我方层它们是两发请求
    # 四行：两场会话各一问一答，两种写法各落两行。**任一种写法都一次找回全部四行。**
    assert [
        _count(
            book,
            "select count(*) from qa_message where tenant_id = :t and request_id = :r",
            t=_TENANT,
            r=r,
        )
        for r in (_REQUEST_ID, _REQUEST_ID_ALT)
    ] == [4, 4]
    groups = _rows(
        book.make(),
        "select request_id, count(*) from qa_message where tenant_id = :t group by request_id",
        t=_TENANT,
    )
    assert len(groups) == 1  # 并成一档
    assert int(str(groups[0][1])) == 4  # 而行数没少（规矩 10：并档不是少数了几条）
    # 正对照：换一个不折叠的写法（尾部加一字符）就分得开——挡的是「这条 WHERE 命中一切」
    assert (
        _scalar(
            book,
            "select count(*) from qa_message where tenant_id = :t and request_id = :r",
            t=_TENANT,
            r=f"{_REQUEST_ID}x",
        )
        == 0
    )
    assert second_answer != world.answer_id


# ------------------------------------------------- R4 写者挂在哪一次提交上


@contextmanager
def _turn_log(engine: Engine, session: Session) -> Iterator[list[str]]:
    """按**发射序**记一条 Session 上的语句与事务边界，回一个共享列表。

    为什么不用 `sql_trace_support.transaction_verdicts`（那份量具的既有消费者都在 SQLite 上）：
    它按**语句首词**认 `COMMIT` / `ROLLBACK`，而 pymysql 的 `commit()` 是一条不走 cursor 的
    DBAPI 命令，在真 MySQL 通路上**一条都不发**。于是那条在替身级有牙的判据在这里恒空——
    而「空集」读起来恰好像「零提交点」，是本仓反复登记的那一族（判据抓到它自己要挡的东西
    的反面）。改用 Engine 的 `commit` / `rollback` 事件，并让边界与语句落进**同一个有序列表**：
    顺序本身就是读数（榜的 INSERT 必须排在 COMMIT 之前），两份台账对不出顺序。
    """
    log: list[str] = []

    def _before(
        _conn: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: Any,
    ) -> None:
        log.append("S:" + " ".join(statement.split()))

    def _commit(_conn: Any) -> None:
        log.append("COMMIT")

    def _rollback(_conn: Any) -> None:
        log.append("ROLLBACK")

    event.listen(engine, "before_cursor_execute", _before)
    event.listen(engine, "commit", _commit)
    event.listen(engine, "rollback", _rollback)
    try:
        yield log
    finally:
        event.remove(engine, "before_cursor_execute", _before)
        event.remove(engine, "commit", _commit)
        event.remove(engine, "rollback", _rollback)


def test_the_board_rides_the_turns_existing_commit_and_leaks_nothing(
    engine: Engine, book: SessionBook
) -> None:
    """生产写者落一整个回合：十条榜 INSERT 全排在**那一次** COMMIT 之前，提交前另一连接零可见。

    这是 §9「新增提交点为 0」的库侧读法。替身级那两发（AST 上 `traces.py` 一个事务动词都没有、
    行为上录不到 COMMIT 语句）证的是「我方没写」；本发证的是**另一半**——「flush 确实挤在
    别人那一次提交里」，判据是边界事件的**数量与次序**，只能在真连接上量。

    「提交前另一条连接读不到」那一格钉的是 `traces.py` 口径 1 的下半场：榜不随 flush
    提前可见，于是流式端点里不会出现「答案还没提交而榜已泄露」的窗口（`NullPool` 下
    一个 Session 一条物理连接，这条对照才是真对照）。
    """
    world = _seed(book)
    session = book.make()
    outcome = _outcome(_board(), *RERANKED_IDS)

    with _turn_log(engine, session) as log:
        third_session = open_qa_session(
            session,
            tenant_id=_TENANT,
            owner_id=world.owner_id,
            profile_id="qwen-plus",
            kb_ids=[1],
            title_seed="第三场",
        )
        record_question(
            session,
            tenant_id=_TENANT,
            session_id=third_session,
            ordinal=0,
            content="餐补怎么算？",
            request_id=_REQUEST_ID,
        )
        answer_id = record_answer(
            session,
            tenant_id=_TENANT,
            session_id=third_session,
            ordinal=1,
            outcome=outcome,
            request_id=_REQUEST_ID,
        )
        assert (
            record_retrieval_trace(
                session, tenant_id=_TENANT, message_id=answer_id, outcome=outcome
            )
            == BOARD_ROWS
        )

        # 提交之前：另一条物理连接上，这一场的消息与榜**都**不可见（同一批的两个半边）
        assert (
            _count(book, "select count(*) from qa_message where session_id = :s", s=third_session)
            == 0
        )
        assert (
            _count(
                book, "select count(*) from qa_retrieval_trace where message_id = :m", m=answer_id
            )
            == 0
        )

        session.commit()

    board_inserts = [i for i, item in enumerate(log) if "INSERT INTO qa_retrieval_trace" in item]
    commits = [i for i, item in enumerate(log) if item == "COMMIT"]
    assert len(board_inserts) == BOARD_ROWS
    assert len(commits) == 1
    assert max(board_inserts) < commits[0]
    assert "ROLLBACK" not in log

    # 提交之后：同一场榜在另一条连接上逐位读得回来（含 `kept` 跟引用而不跟榜那一格）
    reading = read_retrieval_trace(
        book.make(), tenant_id=_TENANT, owner_id=world.owner_id, message_id=answer_id
    )
    assert [(s.stage, tuple(e.chunk_id for e in s.entries)) for s in reading.stages] == [
        (TraceStage.DENSE.value, DENSE_IDS),
        (TraceStage.SPARSE.value, SPARSE_IDS),
        (TraceStage.FUSED.value, FUSED_IDS),
        (TraceStage.RERANKED.value, RERANKED_IDS),
    ]
    assert reading.request_id == _REQUEST_ID
    kept = {(s.stage, e.chunk_id) for s in reading.stages for e in s.entries if e.kept}
    assert {(TraceStage.RERANKED.value, 7003), (TraceStage.RERANKED.value, 7001)} <= kept


# --------------------------------------------------- R5 取值域与时间精度


def test_an_unknown_stage_lands_while_an_overlong_one_hits_1406(book: SessionBook) -> None:
    """`stage` 不是 ENUM，所以认不出的档名**落得下**，而超长那一串撞 1406。

    两格都是替身级问不出的：SQLite 既不约束长度也不认 ENUM，两发都会静默通过。
    它们合起来才是 0008 口径 3 的完整读法——**没有数据库层的取值闸**，
    所以「取值全集只住 `TraceStage`」这句话的代价是真的代价（脏档名进得去），
    而列宽那一侧仍有闸（16 字符），它是 `TRACE_STAGE_MAX_LENGTH` 唯一的机器兜底。

    前置：严格模式。它不是环境说明而是**断言**——摘掉之后 1406 会退化成静默截断，
    那一格就同时失去结论与红话（`rules/migrations.md` 那条「模式变了这批读数一起失效」）。
    """
    read = book.make()
    sql_mode = str(read.execute(text("select @@session.sql_mode")).scalar())
    assert _REQUIRED_SQL_MODE in sql_mode

    world = _seed(book)
    assert _insert_board_row(book, world.answer_id, _STAGE_UNKNOWN, 1, 7003) is None
    assert (
        _insert_board_row(book, world.answer_id, _STAGE_TOO_LONG, 2, 7004) == _MYSQL_VALUE_TOO_LONG
    )

    reading = read_retrieval_trace(
        book.make(), tenant_id=_TENANT, owner_id=world.owner_id, message_id=world.answer_id
    )
    # 未知档原样交出（判派归界面，`traces.py` 口径 6 那句在真库上的来源）
    assert tuple(s.stage for s in reading.stages) == (_STAGE_UNKNOWN,)
    assert _count(book, "select count(*) from qa_retrieval_trace") == 1


def test_the_created_at_server_default_only_gives_seconds(book: SessionBook) -> None:
    """`created_at` 的 `server_default` 回 `now()`——**只到秒**，而列本身留得住六位微秒。

    为什么替身级出不来：SQLite 的 DDL 里没有 `DATETIME(6)` 这个概念，也没有 `now()` 默认值
    的 fsp 语义。这一发把 0008 口径 8 的两半各钉一次：

    - **不给这一列**时，库里存的微秒位恒为 0 → 「微秒靠 ORM 默认」不是注释而是**必需**
      （`UTCDateTime` + `default=utc_now` 是承重件，`server_default` 只是绕过 ORM 时的备份）；
    - **显式写**一个带 123456 微秒的时刻时逐位留得住 → `fsp=6` 真的建出来了，
      对照的是「列被建成 datetime(0)」那一种坏法（它不会报错，只会静默抹掉精度）。
    """
    world = _seed(book)
    read = book.make()
    assert str(_column(read, "qa_retrieval_trace", "created_at")["column_default"]) == "now()"

    assert _insert_board_row(book, world.answer_id, _STAGE, 1, 7003) is None
    assert (
        _scalar(
            book,
            "select microsecond(created_at) from qa_retrieval_trace "
            "where message_id = :m and ordinal = 1",
            m=world.answer_id,
        )
        == 0
    )

    assert (
        _attempt(
            book,
            _TIMED_INSERT,
            m=world.answer_id,
            t=_TENANT,
            s=_STAGE,
            o=2,
            c=7004,
            k=1,
            x=0,
            ts=_T_SUBSECOND,
        )
        is None
    )
    stored = _scalar(
        book,
        "select created_at from qa_retrieval_trace where message_id = :m and ordinal = 2",
        m=world.answer_id,
    )
    assert stored == _T_SUBSECOND  # 逐位（含微秒）而不是「到秒」
