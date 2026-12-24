r"""作业进度窄读在真 MySQL 8.4 上的读数（默认 skip）。

`tests/test_api_jobs.py` 那批用例（**枚数不抄在这里**——按
`uv run pytest tests/test_api_jobs.py -q --no-cov` 尾行现量）把**契约形状**钉住了：
十键、不外发的三类列、四事同句的 404、
不取行锁（AST）。那些在 SQLite 上就能证，也只在 SQLite 上证过。本文件只取**只有真库给得出**的三件，
一件都不重复上面那批：

1. **`cast(kind, String())` 在 native ENUM 列上返回的是 value 串**（`embed`），不是 ENUM
   内部那个序号，也不是成员名。SQLite 上这一列本来就是 `VARCHAR`，那句 CAST 是恒等变换——
   所以「窄读 + 自判」这套读法（`services/ingest/progress.py` 的口径三，也是 CLAUDE.md 规矩 11
   的正面写法）在 MySQL 侧到底成不成立，此前**从没量过**。
2. **脏枚举在真库上长什么样**：MySQL 把成员外的值写成**空串**（非严格模式，配 warning 1265），
   而严格模式下同一句直接**报错** 1265。前者决定了 `detail["value"]` 那一格实际是 `""`，
   后者决定了「409 那一支要有读者，得有一个非严格的写者」。
3. **整实体读同一行的下场不是 `LookupError`，而是那个空串**——这是本文件最要紧的一条读数，
   它**否证**了 CLAUDE.md 规矩 11 那句「行加载期抛裸 `LookupError`」在 MySQL 上的适用性：
   MySQL 方言把 `sqltypes.Enum` 换成 `mysql.ENUM`（`dialects/mysql/base.py:1239`），而后者
   专门放过空串（`dialects/mysql/enumerated.py:96-104`，上游注释：MySQL 对成员外的值
   「不做校验，直接截成空串」）。于是两种方言的两个答案互相顶替不得：SQLite 抛裸异常 ⇒ 用户侧 500，
   MySQL 静默给 `""` ⇒ 走进「哪一档都不匹配」的那个分支。**真库上的坏形状是沉默，不是噪声。**
   同一条用例配「合法值仍返回枚举成员」作正对照，证明处理器没有被整体关掉。

第四格顺手量掉 `rules/http-entry.md` 挂着的那条未验项：**越界整数（`2**70`）作 BIGINT 比较在真
MySQL 上是哪种下场**。SQLite 在绑定参数期抛 `OverflowError`（⇒ 用户侧 500，那是 `_is_plausible_id`
那道闸的存在理由），而 MySQL 直接回「不匹配」。两方言对外都是 404，但**理由不同**——这句话只有
两边都跑过才写得出来。

**为什么这一发不打 HTTP。** 枚举列的读写发生在 SQLAlchemy 的结果处理器里，与信封隔着三层；
信封那侧已被替身级那批覆盖（同一个判据命令），真库多出来的只有方言，换入口只是把同一个断言再跑一遍。
（2026-12-19 P8 第一轮格 6-A 更正：原文此处说把 `TestClient` 接到真 MySQL 还缺一格注入、那一格当时
并不存在——那是假的：它指的就是 `create_app` 的第二个形参 `session_factory`，比本文件早三天就在。
本文件不打 HTTP 因此是**取舍**，不是「做不到」。判据与首份走 HTTP 打真库的 `*_mysql.py` 见
`rules/http-entry.md` 步 W 那一节末；更正里不复举原句，免得复扫抓到自己的更正。）

跑法（只有 MySQL 必须真。**库名那一格是占位**：本文件不建表也不迁移，要指一枚**已在 head**
的 scratch 库——2026-12-14 那批读数用的 `kb_p6r4` 自 2026-12-19 起已不在主栈，在册清单与
口径见 `.claude/rules/environment.md`「主栈在册库清单」一节）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \\
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=<已在 head 的 scratch 库> \\
      uv run pytest tests/test_api_jobs_mysql.py -q --no-cov
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

import factories as f
from kb.core.errors import ConflictError, NotFoundError
from kb.db.models import IngestJob, Tenant
from kb.db.models.enums import JobKind, JobStatus
from kb.services.ingest.progress import read_job_progress
from kb.workers import enqueue
from mysql_race_support import SessionBook, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

#: 固定租户 id：清场那句 `where tenant_id = :t` 要有确定的靶子（与其余 `*_mysql.py` 同一取舍）
_TENANT = 990_107

#: 本文件不测锁，但沿用同一份量具的钉法——真库用例挂死比红难查得多
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

#: 脏枚举的写法。这个名字**不在** `JobStatus` 里，是刻意造的坏值（模拟迁移删成员后的历史行，
#: 或非严格模式部署被裸 SQL 写坏）
_GHOST_STATUS = "settled_long_ago"

#: 关掉 `STRICT_TRANS_TABLES` 后 MySQL 才肯把成员外的值写成空串。只在本条 Session 上生效
_LENIENT_MODE = "NO_ENGINE_SUBSTITUTION"

#: 越界坐标：比 `BIGINT SIGNED` 上界大，SQLite 会在绑定期抛 `OverflowError`
_HUGE_ID = 2**70

#: 严格模式那句报错里的错误号（`Data truncated for column 'status'`）。这里把它当**读数**断，
#: 不翻成产品契约——换一种方言就没有这个号
_MYSQL_TRUNCATION_CODE = "1265"


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    eng = mysql8_engine(lock_wait_seconds=_LOCK_WAIT_SECONDS, statement=_LOCK_WAIT_STATEMENT)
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
    """只按本文件的租户删。表名是本文件写死的字面量，不是外来输入；别家的库与租户一个字都不碰。"""
    with eng.begin() as conn:
        for table in ("ingest_job", "document_version", "chunk", "document", "knowledge_base"):
            conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": _TENANT})
        conn.execute(text("delete from tenant where id = :t"), {"t": _TENANT})


def _seed_job(book: SessionBook) -> tuple[int, int, int]:
    """种一篇文档 + 一版 + 一条作业并**提交**，回 (job_id, document_id, version_id)。

    提交是必需的：后面每一格都用**另一条 Session**（`NullPool` ⇒ 另一条物理连接）去读，
    不提交对面看不见。
    """
    session = book.make()
    tenant = Tenant(id=_TENANT, name="读端复核", slug=f"jobs-{_TENANT}")
    session.add(tenant)
    session.flush()
    kb = f.make_kb(session, tenant, slug="jobs-probe")
    document = f.make_document(session, tenant, kb, title="报销制度")
    version = f.make_version(session, tenant, document)
    job = enqueue(
        session,
        tenant_id=_TENANT,
        kind=JobKind.EMBED,
        dedupe_key=f"embed-{version.id}:probe",
        document_id=document.id,
        version_id=version.id,
    )
    session.commit()
    return int(job.id), int(document.id), int(version.id)


def _dirty_the_status(book: SessionBook, job_id: int) -> None:
    """把那条作业的 `status` 写成成员外的值（先关掉严格模式）。"""
    writer = book.make()
    writer.execute(text(f"set session sql_mode = '{_LENIENT_MODE}'"))
    writer.execute(
        text("update ingest_job set status = :ghost where id = :i"),
        {"ghost": _GHOST_STATUS, "i": job_id},
    )
    writer.commit()


def test_the_cast_yields_the_enum_value_string_not_the_internal_ordinal(
    book: SessionBook,
) -> None:
    """窄读回来的两个枚举是合法成员；裸 SQL 侧量到的是 value 串本身。

    MySQL 的 `ENUM` 在磁盘上是**序号**，所以 `CAST(col AS CHAR)` 完全有可能回 `1` 而不是
    `'embed'`——那样 `JobKind(str(row.kind))` 就永远抛 `ValueError`，每一发进度读都 409。
    这一条是整个读法在真库上的地基。
    """
    job_id, document_id, version_id = _seed_job(book)

    # 正对照：合法值上枚举处理器**是**在跑的（返回成员而不是串），
    # 所以下面那条「脏值拿到空串」是空串这个值的特例，不是「MySQL 侧压根不校验」。
    entity = book.make().execute(select(IngestJob).where(IngestJob.id == job_id)).scalar_one()
    assert entity.status is JobStatus.PENDING
    assert entity.kind is JobKind.EMBED

    progress = read_job_progress(book.make(), tenant_id=_TENANT, job_id=job_id)

    assert progress.kind is JobKind.EMBED
    assert progress.status is JobStatus.PENDING
    assert (progress.job_id, progress.document_id, progress.version_id) == (
        job_id,
        document_id,
        version_id,
    )
    assert (progress.attempts, progress.max_attempts) == (0, 3)
    # 绕开我们自己的类型处理器，直接问数据库 CAST 给什么
    probe = book.make()
    raw = probe.execute(
        text("select cast(kind as char), cast(status as char) from ingest_job where id = :i"),
        {"i": job_id},
    ).first()
    assert raw is not None
    assert raw[0] == JobKind.EMBED.value
    assert raw[1] == JobStatus.PENDING.value


def test_a_dirty_enum_row_is_a_409_naming_the_column(book: SessionBook) -> None:
    """成员外的值：窄读给出可归因的 409，而**同一行**的整实体读静默返回空串（见下一格）。

    两句必须挂在**同一条 Session** 上且排在 `commit()` 之前：`NullPool` 下提交即关连接，
    会话级变量活不过提交（2026-12-14 步 U 首跑那笔 306 秒的账就踩在这上面）。
    """
    job_id, _, _ = _seed_job(book)
    _dirty_the_status(book, job_id)

    with pytest.raises(ConflictError) as excinfo:
        read_job_progress(book.make(), tenant_id=_TENANT, job_id=job_id)

    assert excinfo.value.http_status == 409
    assert "status" in excinfo.value.message
    assert excinfo.value.detail == {
        "job_id": job_id,
        "column": "status",
        # 真库读数：MySQL 把成员外的枚举值折成**空串**，不是原样留着那个词
        "value": "",
    }


def test_the_entity_read_on_that_same_dirty_row_yields_a_blank_string_not_an_error(
    book: SessionBook,
) -> None:
    """**反证的一条在册主张**：MySQL 上的整实体读不抛 `LookupError`，它把脏值读成空串。

    CLAUDE.md 规矩 11 与 `.claude/rules/*` 反复写的那句「枚举列的读路径在行加载期抛裸
    `LookupError` ⇒ 用户侧 500」此前只有 SQLite 读数。2026-12-14 第一次在真库上跑，
    **结论是不成立**：机制是 MySQL 方言把通用 `Enum` 适配成 `mysql.ENUM`，后者的
    `_object_value_for_elem` 对空串直接放行（`enumerated.py:96-104`，注释说明这是 MySQL
    自己的截断行为）。所以：

    - SQLite：脏值原样留着（`VARCHAR` 存储）→ 处理器查不到 → 裸 `LookupError` → 500；
    - MySQL：脏值折成 `""` → 处理器**故意放过** → 一个合法-looking 的 `str`，谁都不报错。

    这一格不改成「断异常」而是把两种方言的形状**分开钉**：窄读那条（上面）证明我们的读法在两边
    都落 409，这一格证明**不窄读**时在真库上的下场是静默。规矩 11 的修法因此更有必要，
    但它的**症状描述只适用于替身**——这句已回填 `docs/progress/p6-round4.md` 与 rules。
    """
    job_id, _, _ = _seed_job(book)
    _dirty_the_status(book, job_id)

    reader: Session = book.make()
    entity = reader.execute(select(IngestJob).where(IngestJob.id == job_id)).scalar_one()

    assert entity.status == ""
    assert type(entity.status) is str
    assert "" not in {member.value for member in JobStatus}
    # 「静默」的具体代价：脏行看起来完全可读，且它不等于任何一档
    assert entity.status is not JobStatus.PENDING
    assert entity.status is not JobStatus.REJECTED


def test_the_default_sql_mode_refuses_the_dirty_value(book: SessionBook) -> None:
    """本库默认 `sql_mode` 含 `STRICT_TRANS_TABLES`：成员外的枚举值**写不进来**（1265）。

    所以「窄读 → 409」那一支在「严格模式的真库 + 我方写路径」上是不可达的。它防的是两类现实：
    非严格模式的部署，以及迁移删掉成员后留下的历史行——后者才是主路径，因为 `intake` 与 `settle`
    写的都是合法成员。这条要写进文档，否则读者以为那个 409 是白写的防御。
    """
    job_id, _, _ = _seed_job(book)

    writer = book.make()
    with pytest.raises(Exception) as excinfo:
        writer.execute(
            text("update ingest_job set status = :ghost where id = :i"),
            {"ghost": _GHOST_STATUS, "i": job_id},
        )
        writer.commit()
    assert _MYSQL_TRUNCATION_CODE in str(excinfo.value)


def test_an_out_of_range_coordinate_matches_nothing(book: SessionBook) -> None:
    """`2**70` 作 BIGINT 比较：真 MySQL 回「不匹配」，而不是在绑定期报错。

    对照 SQLite：同一个值在**绑定参数期**抛 `OverflowError`（从 `cursor.execute` 出来），不在
    `AppError` 映射表里 ⇒ 用户侧 500。两种方言对外都是 404，但一个必须靠 `_is_plausible_id`
    短路才到得了 404，另一个不短路也是 404。
    """
    _seed_job(book)

    probe = book.make()
    matched = probe.execute(
        text("select count(*) from ingest_job where id = :huge"),
        {"huge": _HUGE_ID},
    ).scalar()
    assert matched == 0

    with pytest.raises(NotFoundError) as excinfo:
        read_job_progress(book.make(), tenant_id=_TENANT, job_id=_HUGE_ID)
    assert excinfo.value.message == "作业不存在"


def test_the_soft_deleted_document_hides_the_job_on_the_real_database(
    book: SessionBook,
) -> None:
    """软删隐身那句 `deleted_at is null` 在真库上是**另一条连接看得见**的改动。

    替身级那条证的是谓词形状；这一格证「我方 UPDATE 与读端窄读在真 InnoDB 上看到同一行」。
    """
    job_id, document_id, _ = _seed_job(book)
    assert (
        read_job_progress(book.make(), tenant_id=_TENANT, job_id=job_id).document_id == document_id
    )

    soft = book.make()
    soft.execute(text("update document set deleted_at = now(6) where id = :d"), {"d": document_id})
    soft.commit()

    with pytest.raises(NotFoundError):
        read_job_progress(book.make(), tenant_id=_TENANT, job_id=job_id)
