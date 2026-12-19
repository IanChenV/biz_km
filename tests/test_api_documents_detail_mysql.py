r"""文档详情窄读在真 MySQL 8.4 上的读数（默认 skip）。

`tests/test_api_documents_detail.py` 那 30 发把**契约形状**钉住了：十四键、指针判据、三事同句
的 404、脏枚举的 409 指向、不取行锁（AST）。那些在 SQLite 上就能证，也只在 SQLite 上证过。
本文件只取**只有真库给得出**的四件，一件都不与上面重复（`test_api_jobs_mysql.py` 已量过的
通用机制——ENUM 折空串、`CAST AS CHAR` 回 value 串、越界谓词恒不成立——这里只换到
**document 侧的列**上取一次点名读数，因为窄读代码里的列与话术各是各的，机制同族不等于已验）：

1. **`cast(document.source, String())` 在 native ENUM 上返回 value 串**（`upload`）而不是序号。
   这是 `services/documents/reads.py` 三枚 `_checked_*` 能在真库上判成成员的地基。SQLite 上
   那一列本来就是 `VARCHAR`，CAST 是恒等变换——量不到这件事。
2. **两族脏枚举列各拿一发 409 真库读数**：`document.{source,acl_level}` 的 message 不带表名、
   `document_version.status` 的带全名——「表名只在跨表时进列名」那条指向规则（`_unreadable_row`）
   此前只有替身级读数，而**真库上脏值是空串**，`detail["value"] == ""` 这个形状（不是原样词）
   只在真库存在。两列必须各跑：顶替只发生在 message 上，`""` 顶替不了跨表列名那一格。
3. **严格模式反证**：本库默认 `sql_mode` 含 `STRICT_TRANS_TABLES`，成员外的值**写不进
   `document.source`**（1265）——所以那支 409 在「严格模式真库 + 我方写路径」上不可达，
   它防的是非严格部署与迁移删成员后的历史行（`AclLevel.TEAM` 正是删过的成员，见替身级常量注记）。
4. **软删隐身那句 `deleted_at IS NULL` 在真 InnoDB 上是另一条连接看得见的改动**，且越界
   `2**70` 在这里是「谓词恒不成立」而不是绑定期 `OverflowError`——两方言对外同为 404、**理由不同**，
   这句话只有两边都跑过才写得出来（与 `rules/http-entry.md` 步 W 那条 jobs 侧读数同族）。

**为什么不打 HTTP**：与 jobs 那档同一取舍——枚举行的读写在 SQLAlchemy 结果处理器里，与信封隔着
三层；信封侧已被替身级 30 发覆盖，真库多出来的只有方言。
（2026-12-19 P8 第一轮格 6-A 更正：原文此处以为 `create_app` 那一侧根本没法指向真库，
那个判断是假的——缝就是它的第二个形参 `session_factory`，一直在那儿。本文件不打 HTTP 是**取舍**，
不是「做不到」。判据与首份走 HTTP 打真库的 `*_mysql.py` 见 `rules/http-entry.md` 步 W 那一节末；
更正里不复举原句，免得复扫抓到自己的更正。）

跑法（只有 MySQL 必须真。读数取于 P6 第五轮步 AA 新建的 scratch 库 `kb_p6r5`（2026-12-14），见
`docs/progress/p6-round5.md`——**那枚库 2026-12-19 起已不在主栈**；本文件不建表也不迁移，
所以 `MYSQL_DATABASE` 要指一枚**已在 head** 的库，在册清单与口径见 `.claude/rules/environment.md`
「主栈在册库清单」一节。换一个还活着的库名同名重跑即可）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \\
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=<已在 head 的 scratch 库> \\
      uv run pytest tests/test_api_documents_detail_mysql.py -q --no-cov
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
from kb.db.models import Document, Tenant
from kb.db.models.enums import AclLevel, DocumentSource, VersionStatus
from kb.services.documents import read_document_detail
from mysql_race_support import SessionBook, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

#: 固定租户 id：清场那句 `where tenant_id = :t` 要有确定的靶子。
#: 990_108 是全仓真库档现量未占用的号（jobs 占 990_107，其余 990_101~105 各归各家）
_TENANT = 990_108

#: 本文件不测锁，但沿用同一份量具的钉法——真库用例挂死比红难查得多
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

#: 关掉 `STRICT_TRANS_TABLES` 后 MySQL 才肯把成员外的值折成空串写入。只在本条 Session 上生效
_LENIENT_MODE = "NO_ENGINE_SUBSTITUTION"

#: 严格模式那句报错里的错误号（`Data truncated for column ...`）。当**读数**断，不翻成产品契约
_MYSQL_TRUNCATION_CODE = "1265"

#: 越界坐标：比 `BIGINT SIGNED` 上界大，SQLite 会在绑定期抛 `OverflowError`
_HUGE_ID = 2**70

#: 造脏值用的成员外串（与替身级同源：`synced` 不在 `DocumentSource` 里，`done-ish` 不在
#: `VersionStatus` 里）。写进去之后 MySQL 自己把它折成空串，这两个词本身**不会**留在库里
_DIRTY_SOURCE = "synced"
_DIRTY_VERSION_STATUS = "done-ish"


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


def _seed_document(book: SessionBook) -> tuple[int, int]:
    """种一篇「已激活」的文档（指针指向 v1 `ready`）并**提交**，回 (document_id, version_id)。

    提交是必需的：后面每一格都用**另一条 Session**（`NullPool` ⇒ 另一条物理连接）去读。
    指针用 ORM 赋值——这条通路没有 worker，`activation.py` 不参与；测试夹具直写与
    `test_api_documents_detail.py::build_world` 同一取舍。
    """
    session = book.make()
    # 租户直构造而不是 factories.make_tenant：清场谓词与所有读都要钉在 _TENANT 上，
    # 而工厂不开放 id（自增号会让 `_wipe` 的 `where tenant_id = :t` 删不到本轮的行）
    tenant = Tenant(id=_TENANT, name="读端复核", slug=f"detail-{_TENANT}")
    session.add(tenant)
    session.flush()
    kb = f.make_kb(session, tenant, slug="detail-probe")
    document = f.make_document(session, tenant, kb, title="差旅报销制度")
    version = f.make_version(session, tenant, document, 1, status=VersionStatus.READY)
    document.current_version_id = version.id
    session.commit()
    return int(document.id), int(version.id)


def _dirty(book: SessionBook, statement: str, **binds: object) -> None:
    """非严格模式下把成员外的值写进去（会话级 `sql_mode` 活不过 commit，两句挂同一条 Session）。"""
    writer: Session = book.make()
    writer.execute(text(f"set session sql_mode = '{_LENIENT_MODE}'"))
    writer.execute(text(statement), binds)
    writer.commit()


# ----------------------------------------------------------------- 地基：CAST 的返回值


def test_the_cast_yields_enum_value_strings_on_document_columns(book: SessionBook) -> None:
    """`document.{source,acl_level}` 与 `document_version.status` 的 CAST 回 **value 串**。

    MySQL 的 `ENUM` 磁盘上是序号，`CAST(col AS CHAR)` 完全可能回 `1`——那样 `_checked_source`
    里的 `DocumentSource(str(raw))` 永远抛 `ValueError`，每一发详情读都 409。这一格是
    `services/documents/reads.py` 整套「窄读 + 自判」在真库上的地基，jobs 那档量的是
    `ingest_job` 的两列，**列不同、代码路径不同，不能拿它顶替**。
    正对照同时钉这里：合法值上三枚枚举处理器都在跑（返回成员而不是串）。
    """
    document_id, version_id = _seed_document(book)

    detail = read_document_detail(book.make(), tenant_id=_TENANT, document_id=document_id)
    assert detail.source is DocumentSource.UPLOAD
    assert detail.acl_level is AclLevel.DEPARTMENT
    assert detail.status is VersionStatus.READY
    assert detail.current_version_id == version_id
    # 整实体读作第二道正对照：枚举处理器没有被整体关掉
    entity = book.make().execute(select(Document).where(Document.id == document_id)).scalar_one()
    assert entity.source is DocumentSource.UPLOAD

    # 绕开我们自己的类型处理器，直接问数据库 CAST 给什么
    probe = book.make()
    raw = probe.execute(
        text("select cast(source as char), cast(acl_level as char) from document where id = :i"),
        {"i": document_id},
    ).first()
    assert raw is not None
    assert raw[0] == DocumentSource.UPLOAD.value
    assert raw[1] == AclLevel.DEPARTMENT.value


# ------------------------------------------------------------------- 脏枚举的两族读数


def test_a_dirty_source_is_a_409_whose_value_is_the_empty_string(book: SessionBook) -> None:
    """成员外的 `document.source`：真库折成**空串**，窄读给出可归因的 409。

    `detail["value"] == ""` 而不是 `"synced"`——那是 MySQL 自己的截断，替身级上这一格是原样词，
    两档各钉各的形状（同 `test_api_jobs_mysql.py` 的对应格）。message 指名 `source` 且**不带表名**；
    脏词本身不进 message（`_RAW_VALUE_KEEP_LENGTH` 截断进 detail，而 detail 真库上是空串）。
    """
    document_id, _ = _seed_document(book)
    _dirty(
        book,
        "update document set source = :ghost where id = :i",
        ghost=_DIRTY_SOURCE,
        i=document_id,
    )

    with pytest.raises(ConflictError) as excinfo:
        read_document_detail(book.make(), tenant_id=_TENANT, document_id=document_id)

    assert excinfo.value.http_status == 409
    assert "source" in excinfo.value.message
    assert _DIRTY_SOURCE not in excinfo.value.message
    assert excinfo.value.detail == {
        "document_id": document_id,
        "column": "source",
        # 真库读数：MySQL 把成员外的枚举值折成空串，不是原样留着那个词
        "value": "",
    }


def test_a_dirty_version_status_is_a_409_naming_the_qualified_column(book: SessionBook) -> None:
    """`document_version.status` 的脏值：message 里出现的是**表限定全名**。

    指向规则（`_unreadable_row`）说「表名只在跨表时进列名」——只写 `status` 会让读者去改
    `document.status`（那张表上真有一枚同名不同词汇表的列，且**此刻仍是合法值** upload 行的
    兄弟列）。这个歧义只有真响应才暴露：替身级两列的 message 差一个前缀，读不出「指错表」的
    代价，这里断全名在场、裸 `status` 支不顶替它。
    """
    document_id, version_id = _seed_document(book)
    _dirty(
        book,
        "update document_version set status = :ghost where id = :i",
        ghost=_DIRTY_VERSION_STATUS,
        i=version_id,
    )

    with pytest.raises(ConflictError) as excinfo:
        read_document_detail(book.make(), tenant_id=_TENANT, document_id=document_id)

    assert excinfo.value.http_status == 409
    assert "document_version.status" in excinfo.value.message
    assert excinfo.value.detail["column"] == "document_version.status"
    assert _DIRTY_VERSION_STATUS not in excinfo.value.message
    # 主档两列此刻仍是合法值——409 只能来自版本行，不是被 document 侧顶替
    assert excinfo.value.detail["value"] == ""


def test_the_default_sql_mode_refuses_the_dirty_value_on_document(book: SessionBook) -> None:
    """本库默认含 `STRICT_TRANS_TABLES`：成员外的 `source` **写不进来**（1265）。

    所以上面两支 409 在「严格模式的真库 + 我方写路径」上不可达；它们防的是非严格部署，
    以及迁移删成员后的历史行（`AclLevel.TEAM` 正是删过的成员——那一档如果真在库里，
    走的恰好就是这条非严格写入或历史行的路）。jobs 档量的是 `ingest_job.status`，
    同一机制在 document 列上重新取一次数：**错误里的列名跟着列走**，别外推。
    """
    document_id, _ = _seed_document(book)

    writer = book.make()
    with pytest.raises(Exception) as excinfo:
        writer.execute(
            text("update document set source = :ghost where id = :i"),
            {"ghost": _DIRTY_SOURCE, "i": document_id},
        )
        writer.commit()
    assert _MYSQL_TRUNCATION_CODE in str(excinfo.value)


# ------------------------------------------------------------------ 谓词的两种方言形状


def test_an_out_of_range_coordinate_matches_nothing(book: SessionBook) -> None:
    """`2**70` 作 BIGINT 比较：真 MySQL 回「不匹配」，而不是在绑定期报错。

    对照替身级：同一个值在 SQLite 从 `cursor.execute` 抛 `OverflowError` ⇒ 用户侧 500——那正是
    服务层 `is_plausible_id` 短路的存在理由。真库上**不短路也是 404**（`read_document_detail`
    的自查仍在，这一格读到的 404 走的是「查无此行」支而不是「越界不触库」支——两方言对外同码、
    内部路径不同，这句话只有两边都跑过才写得出来）。
    """
    _seed_document(book)

    probe = book.make()
    matched = probe.execute(
        text("select count(*) from document where id = :huge"),
        {"huge": _HUGE_ID},
    ).scalar()
    assert matched == 0

    with pytest.raises(NotFoundError) as excinfo:
        read_document_detail(book.make(), tenant_id=_TENANT, document_id=_HUGE_ID)
    assert excinfo.value.message == "文档不存在"


def test_the_soft_delete_hides_the_document_on_the_real_database(book: SessionBook) -> None:
    """软删隐身那句 `deleted_at IS NULL` 在真 InnoDB 上是**另一条连接看得见**的改动。

    替身级那条证的是谓词形状与同句 404；这一格证「裸 SQL 的 UPDATE 与窄读在真库上看到同一行」，
    并配同用例内正对照（删前 200 级别的读数）。步 AC 的删除端点上线后，这一判据的写侧第一次
    有生产生产者——今天的读侧承诺由这一格先垫真库读数。
    """
    document_id, _ = _seed_document(book)
    assert (
        read_document_detail(book.make(), tenant_id=_TENANT, document_id=document_id).document_id
        == document_id
    )

    soft = book.make()
    soft.execute(text("update document set deleted_at = now(6) where id = :d"), {"d": document_id})
    soft.commit()

    with pytest.raises(NotFoundError) as excinfo:
        read_document_detail(book.make(), tenant_id=_TENANT, document_id=document_id)
    assert excinfo.value.message == "文档不存在"
