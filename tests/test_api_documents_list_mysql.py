r"""文档列表窄读在真 MySQL 8.4 上的读数（默认 skip）。

`tests/test_api_documents_list.py` 那 29 发把**分页契约**钉在了 SQLite 上：游标链、多取一行、
三向越界、只读语句形状。本文件只取**只有真库给得出**的五件，一件不与上面重复
（同 `test_api_documents_detail_mysql.py` 的分工——机制同族不等于已验，列与谓词各是各的）：

1. **正对照：真库上列得出行，且按 id 降序**。MySQL 拿 `IS 0` 与可空时间戳比**恒不成立**，
   谓词写成 `is_(False)` 在这里就是「全库永远空列表」。**2026-12-14 变异复验把初稿的
   「替身级却全绿」换成了实际读数**：那一发在两档同红（SQLite 对同一谓词也恒假，替身级
   13 格倒下）——「NULL 比较在 SQLite 上宽容」原是外推不是实测。两档正对照格都保留，
   理由改成「列与谓词各是各的」（机制同族不等于已验），而不是方言行为差。
2. **软删隐身是跨连接看得见的改动**（裸 SQL UPDATE + 另一条 Session 窄读），删前有正对照。
3. **`LIMIT -1` 在真库上当场量**：2026-12-14 预量的读数是 **1064**，而 SQLAlchemy 侧的类型是
   `ProgrammingError` 不是 `OperationalError`（pymysql 把 1064 映射进 `error_map`，`2003`
   那种不在表里的才落回 `OperationalError`）——SQLite 的负数 LIMIT 是「不限行」（官方语义），
   MySQL 直接拒绝。这是「`page_size` 下界承重」的
   方言版证据：服务层若漏了 `page_size < 1` 那道闸，直调方的负值会让两方言的下场**不同且都坏**
   （≤ -2 时 SQLite 的 `LIMIT` 负数按官方语义是「不限行」，MySQL 一律 1064 → 驱动异常 → 500），
   HTTP 的 `ge=1` 两侧都不必讨论（2026-12-14 变异复验：单摘 `ge=1` 时服务闸在 local 档
   把 `?page_size=0` 同样接成 422，两闸互备——见替身级同名用例的射程说明）。
4. **夹取地基的两侧各取一次数**：`id < 2**70` **匹配全部**（夹到 BIGINT_SIGNED_MAX 不改变
   任何行的去留，服务层那步 `min(...)` 因此是免费保险而不是语义改动）；`id = 2**70` **零行**
   （步 W 在 jobs 侧量过的「谓词恒不成立」换到 document 列上重新点名）。
5. **脏枚举行在列表侧仍被列出，而详情侧同一行 409**——「详情窄读自判 / 列表根本不读」
   这对刻意相反第一次在真库上并列取数（MySQL 把成员外的值折成空串，列表五列里没有枚举列
   可折，所以列表照常回；详情的 `_checked_source` 拿到 `""` 抛 409）。

**为什么不打 HTTP**：与详情那档同一取舍——信封侧已被替身级 29 发覆盖，真库多出来的只有
方言。本文件全部经 `list_documents` 直调或裸 SQL。
（2026-12-19 P8 第一轮格 6-A 更正：原文此处以为 `create_app` 那一侧根本没法指向真库，
那个判断是假的——缝就是它的第二个形参 `session_factory`，一直在那儿。本文件不打 HTTP 因此是**取舍**
（断言住在结果处理器与方言上，换个入口不换取新事实），不是「做不到」。判据与首份走 HTTP 打真库的
`*_mysql.py` 见 `rules/http-entry.md` 步 W 那一节末；更正里不复举原句，免得复扫抓到自己的更正。）

跑法（读数取于 P6 第五轮步 AA 新建的 scratch 库 `kb_p6r5`（2026-12-14），见
`docs/progress/p6-round5.md`——**那枚库 2026-12-19 起已不在主栈**；本文件不建表也不迁移，
所以 `MYSQL_DATABASE` 要指一枚**已在 head** 的库，在册清单与口径见 `.claude/rules/environment.md`
「主栈在册库清单」一节。换一个还活着的库名同名重跑即可）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \\
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=<已在 head 的 scratch 库> \\
      uv run pytest tests/test_api_documents_list_mysql.py -q --no-cov
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

import factories as f
from kb.core.errors import ConflictError
from kb.db.models import Tenant
from kb.services.documents import list_documents, read_document_detail
from mysql_race_support import SessionBook, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

#: 固定租户 id：清场那句 `where tenant_id = :t` 要有确定的靶子。
#: 990_109 接续详情档的 990_108（jobs 占 990_107，其余 990_101~105 各归各家）。
_TENANT = 990_109

#: 本文件不测锁，但沿用同一份量具的钉法——真库用例挂死比红难查得多
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

#: 关掉 `STRICT_TRANS_TABLES` 后 MySQL 才肯把成员外的值折成空串写入（与详情档同源）
_LENIENT_MODE = "NO_ENGINE_SUBSTITUTION"

#: 造脏值用的成员外串（与替身级同源）。写进去之后 MySQL 自己把它折成空串
_DIRTY_SOURCE = "synced"

#: 越界坐标。比较用法在真库匹配全部、等值用法零行——第 4 格各取一次读数
_HUGE_ID = 2**70

#: 种几篇就按这个标题序建几篇。id 随插入序单调递增，「降序」= 本表倒序
_TITLES = ("差旅报销制度", "考勤制度", "员工手册")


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


def _seed_page(book: SessionBook) -> tuple[int, ...]:
    """种「主库两篇 + 隔壁库一篇」并提交，回按插入序排列的 document id。

    提交是必需的：后面每一格都用**另一条 Session**（`NullPool` ⇒ 另一条物理连接）去读。
    不建版本行也不挂指针——列表五列不碰它们，列表档的造世界取舍（替身级同款：行集可数，
    指针形状是详情档的事）。隔壁库那篇让 `has_more` 的「借行」与 kb 收窄在真库上各有一次
    暴露面。
    """
    session: Session = book.make()
    tenant = Tenant(id=_TENANT, name="列表复核", slug=f"list-{_TENANT}")
    session.add(tenant)
    session.flush()
    main_kb = f.make_kb(session, tenant, slug="list-probe")
    side_kb = f.make_kb(session, tenant, slug="list-side")
    ids: list[int] = []
    for title in _TITLES[:2]:
        ids.append(int(f.make_document(session, tenant, main_kb, title=title).id))
    ids.append(int(f.make_document(session, tenant, side_kb, title=_TITLES[2]).id))
    session.commit()
    return tuple(ids)


def _dirty(book: SessionBook, statement: str, **binds: object) -> None:
    """非严格模式下把成员外的值写进去（会话级 `sql_mode` 活不过 commit，两句挂同一条 Session）。"""
    writer: Session = book.make()
    writer.execute(text(f"set session sql_mode = '{_LENIENT_MODE}'"))
    writer.execute(text(statement), binds)
    writer.commit()


# ----------------------------------------------------------- 假绿族的裁判：正对照与隐身


def test_the_real_database_lists_rows_newest_first(book: SessionBook) -> None:
    """真库上**列得出三行**且按 id 降序——`is_(None)` 写错时这一格必红。

    MySQL 拿 `IS 0` 与可空时间戳比恒不成立：谓词若是 `is_(False)`，这里拿到的是空页。
    2026-12-14 变异复验读数：同一发在替身级**也红**（SQLite 同谓词同判），两档互为对证
    而非「只写真库才抓得住」。降序断 id 而不是断 `created_at`：三行的时间列在
    真库上可以相同（同一次 flush），id 才是分页契约里唯一的全序键。
    """
    ids = _seed_page(book)

    page = list_documents(book.make(), tenant_id=_TENANT, page_size=10)

    assert len(page.items) == len(ids)
    assert [item.document_id for item in page.items] == sorted(ids, reverse=True)
    assert page.has_more is False
    # 末页也给游标（契约：空页才 null）。客户端照它再发一发拿到的是空页，不是错误
    assert page.next_before_id == min(ids)


def test_a_soft_deleted_document_disappears_across_connections(book: SessionBook) -> None:
    """裸 SQL 软删后，另一条 Session 的窄读不再列出它；删前有同用例正对照。"""
    ids = _seed_page(book)
    victim = ids[0]
    before = list_documents(book.make(), tenant_id=_TENANT, page_size=10)
    assert victim in [item.document_id for item in before.items]

    softer = book.make()
    softer.execute(text("update document set deleted_at = now(6) where id = :d"), {"d": victim})
    softer.commit()

    after = list_documents(book.make(), tenant_id=_TENANT, page_size=10)
    assert [item.document_id for item in after.items] == sorted(
        (i for i in ids if i != victim), reverse=True
    )


# ------------------------------------------------------------------ 负 LIMIT 的方言读数


def test_a_negative_limit_is_a_syntax_error_on_mysql(book: SessionBook) -> None:
    """`LIMIT -1` 直发：真库当场 **1064 `ProgrammingError`**，而不是 SQLite 的「不限行数」。

    2026-12-14 预量读数（裸 mysql 客户端在同一库上得到同一错误号），本格把它钉成回归哨兵。
    **首跑炸出的一处类型纠正**：我先按「连不上库是 `OperationalError`」（步 W 那条 `2003` 读数）
    以为这里也抛 `OperationalError`，真库给的是 `ProgrammingError`——因为 pymysql 把 1064 映射进
    `error_map` 而 `2003` 不在表里才落回 `OperationalError`（`pymysql/err.py:154`）。
    **同族「SQL 被数据库拒绝」在驱动侧不是一枚异常类型**，这对我起初就写错了，是真读数改的。
    「`page_size` 下界承重」因此有了方言版证据：服务层漏闸时两方言都坏、**坏法不同**
    （SQLite 无上限读——正对规矩 12 想挡的形状；MySQL 炸驱动层异常 → 用户侧 500）。
    错误号按**读数**断，不翻成产品契约——我方写路径永远发的是 `page_size + 1 >= 2`。
    """
    _seed_page(book)
    probe = book.make()

    with pytest.raises(ProgrammingError) as excinfo:
        probe.execute(text("select id from document where tenant_id = :t limit -1"), {"t": _TENANT})

    assert "1064" in str(excinfo.value)


# ---------------------------------------------------------- 夹取地基：匹配全部 vs 零行


def test_the_oversized_cursor_bounds_match_all_or_nothing(book: SessionBook) -> None:
    """越界坐标的两支谓词各取一次真库读数，服务层的夹取因此是「免费保险」而非语义改动。

    `id < 2**70` **匹配全部**（与不带游标同集）——所以 `min(before_id, BIGINT_SIGNED_MAX)`
    不改变任何行的去留，它只是让同一谓词在 SQLite 绑定参数期不发抖；
    `id = 2**70` **零行**（步 W 在 jobs 侧量过的「恒不成立」换到 document 主键上重新点名，
    列不同不拿彼格顶替本格）。两读数都走裸 SQL，绕开我方代码——量的就是数据库本身。
    """
    ids = _seed_page(book)
    probe = book.make()

    matched_all = probe.execute(
        text("select count(*) from document where tenant_id = :t and id < :huge"),
        {"t": _TENANT, "huge": _HUGE_ID},
    ).scalar()
    assert int(matched_all) == len(ids)

    matched_none = probe.execute(
        text("select count(*) from document where id = :huge"),
        {"huge": _HUGE_ID},
    ).scalar()
    assert int(matched_none) == 0

    # 服务层夹取支在真库上给出同一页：上溢游标 = 第一页，不是空页也不是异常
    page = list_documents(book.make(), tenant_id=_TENANT, page_size=10, before_id=_HUGE_ID)
    assert [item.document_id for item in page.items] == sorted(ids, reverse=True)


# ------------------------------------------------------- 刻意相反的一对：列表 200、详情 409


def test_a_dirty_enum_row_still_lists_while_the_detail_409s(book: SessionBook) -> None:
    """成员外的 `document.source`（真库折成空串）：**列表照常列出那一行，详情 409**。

    这是「详情窄读 + 自判」与「列表根本不 SELECT 枚举列」这对判定在真库上的并列读数：
    同一行、同一时刻、两种下场。列表五列里没有 `source` 可折空串，所以它不受污染影响——
    代价（脏行仍在列表里）是接受项，写进 `docs/api.md` 与 `reads.py` 口径五。
    详情的 409 走空串那条真库形状（`detail["value"] == ""`，详情档已点名，这里只作对证的
    存在性断言，不重复它的逐键读数）。
    """
    ids = _seed_page(book)
    victim = ids[1]
    _dirty(
        book,
        "update document set source = :ghost where id = :i",
        ghost=_DIRTY_SOURCE,
        i=victim,
    )

    page = list_documents(book.make(), tenant_id=_TENANT, page_size=10)
    assert victim in [item.document_id for item in page.items]

    with pytest.raises(ConflictError) as excinfo:
        read_document_detail(book.make(), tenant_id=_TENANT, document_id=victim)
    assert "source" in excinfo.value.message
    assert excinfo.value.detail["value"] == ""
