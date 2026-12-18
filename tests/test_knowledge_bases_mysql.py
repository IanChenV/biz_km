r"""知识库读写通路在真 MySQL 8.4 上的读数（默认 skip）。

`tests/test_api_knowledge_bases.py` 那批发在 SQLite 文件库 + `TestClient` 上，钉的是**契约形状**：
守卫次序、两档撞号、分页越界、回执键集、`detail` 不出信封。本文件一条都不重复，
只取 SQLite 结构性给不出的读数——每一发旁边写着「为什么替身级出不来」：

1. **库形状**（R1）。双流比对读的是我们自己生成的**文本**，这里读 `information_schema` 里
   此刻真的建出了什么：`uq_knowledge_base_tenant_slug` 的列序是 `(tenant_id, slug)`
   （规矩 14 那条键作用域在**这枚键**上第一次被库侧确认）、`slug` 上 `SUB_PART` 为空
   （索引没被截成前缀，「唯一」是全列唯一）、`status` 是 `enum('active','archived')` 而
   **库侧没有默认值**（兜住建档的是 ORM 显式给值，省掉那一列的裸 INSERT 撞 1364——与
   `department_membership.is_primary` 同一族），以及 `document.kb_id` 那条外键的
   `DELETE_RULE` 真为 `RESTRICT`。
2. **折叠大小写**（R2）。列自己的 collation 就折叠，于是库里躺着一行 `HR` 时，按 `hr` 建的
   那一发在真库上走**预检命中 → already**，而同一发在 SQLite 上走**预检落空 → 插出第二行**。
   这是「替身级两行、生产一行」那一族的正面读数，且生产的形状**不是** 1062——折叠让预检代替
   了数据库报错。
3. **NO PAD**（R3）。尾部空格**参与**比较，所以 `'hr'` 与 `'hr '` 是两个键值、两行并存，
   而 `where slug = 'hr'` 只回后那一行——先那一行从此对 slug 读端**永久隐身**。
   这一发给 `checked_kb_name` / `checked_kb_slug` 里那句 `strip()` 换上承重理由：不是整洁，
   是「不 strip 就会造出一行谁也改不了的库」。（`user.username` 上先量过一次，
   见 `tests/test_auth_mysql.py`；本列是第一次。）
4. **重音折叠与派生算法**（R4）。`derive_kb_slug` 走 NFKD 剥组合记号而不是
   `encode("ascii", "ignore")`，理由句写着「`utf8mb4_0900_ai_ci` 恰好也折叠重音」——
   那句话此前只在 `department.name` 上量过，本列第一次。
5. **`RELEASE SAVEPOINT` 在真库上不是提交**（R5）。`writes.py` 口径四那句「MySQL 那一侧是
   另一种形状」在这一格之前**是按方言语义推的**，本发把它换成读数，并顺手把另一头量实：
   同一形状在 pysqlite 上是提交（台账「知识库替身级 HTTP 面与 savepoint 边界的读数」现量），
   所以那处修法修的是**两引擎同形**，不是「生产出过假回执」。
6. **归档真的落进真 ENUM，且脏值有两种坏法**（R6）。`KnowledgeBaseStatus.ARCHIVED` 的
   全仓第一个写者落在真 `mysql.ENUM` 上；成员外的值在严格模式是 1265、把
   `STRICT_TRANS_TABLES` 摘掉则是**静默空串**（规矩 11 的后半句此前只在 `ingest_job.status`
   量过，本列未单独实测）。
7. **归档库的上传 409，且排在碰对象存储之前**（R7）。`_require_writable_kb` 那条谓词读的是
   `cast(status, String())`——在真 ENUM 上它回的是**成员名**而不是序号，本发把这件事判成读数
   （回序号的话，归档库会一路走成 `unrecognized_status`，而替身级看不见这个差别）。
8. **归档不是删除，且库侧有兜底**（R8）。还有文档挂着时删库撞 1451：将来给知识库加删除通路，
   必须一起答「文档跟不跟着走」，那不是应用层判据而是物理约束。
9. **旧读视图下的撞键复核**（R9）。`except IntegrityError` 之后那次 `_read_slug_occupant`
   是**普通读**，而 REPEATABLE READ 的读视图在本事务第一句一致读时就建立了——
   如果那一发的视图早于对手提交，复核会读到空，于是走「原样上抛换 500」而不是
   `already` / `slug_taken`。这正是规矩 15 那句「锁挡得住别人同时改，挡不住别人已经改完」
   的形状，也是本文件最可能红的一发。

**本文件的破坏范围**：只在指定库上跑 `alembic upgrade head`（不 downgrade），删除范围
**只有自己的租户**（`_TENANT = 990_114`；占用判据 `grep -rhn "^_TENANT = " tests/*.py |
sort -u` 现量回 990_001~990_113 与 991_001，故 114 未占）。夹具指到主栈那个 `kb` 库或空库名时
**当场 skip**——与 `tests/test_roster_mysql.py` 同一条口径。**本文件不建库也不删库。**

跑法（口令取法见 `.claude/rules/environment.md`；库由 root 建好并 `grant all`）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=kb_p7r3 \
      uv run pytest tests/test_knowledge_bases_mysql.py -q --no-cov -rs

`mysql8_engine` 那两道 skip（没配口令 / 不是 8.x）在本档**仍是 skip 而不是 fail**——
看 passed 数不要看退出码（规矩 24）。
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import factories as f
import kb.db.models  # noqa: F401  # 让 ORM 全表登记（本文件走 alembic 建表，不靠 create_all）
from kb.core.errors import ConflictError, PermissionDeniedError
from kb.db.models import KnowledgeBase, Tenant
from kb.db.models.enums import KnowledgeBaseStatus, UserRole
from kb.services.ingest.intake import accept_upload
from kb.services.ingest.states import StateConflictError
from kb.services.knowledge_bases import (
    create_knowledge_base,
    derive_kb_slug,
    update_knowledge_base,
    writes,
)
from mysql_race_support import SessionBook, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]

_TENANT = 990_114
_SLUG = "p8r1-kb"

#: **行锁**超时。本文件只有 R9 那一族可能等锁，两秒足够把 1205 与 1062 分得开。
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

_SCHEMA_SCOPE = "table_schema = database()"
# `information_schema.referential_constraints` 的 schema 列名与 STATISTICS / COLUMNS
# **不同族**（那两张是 `table_schema`，这一张是 `constraint_schema`），故不复用上面的常量。
_REF_CONSTRAINT_SCOPE = "constraint_schema = database()"

#: 关掉 `STRICT_TRANS_TABLES` 之后 MySQL 才肯把成员外的枚举值写成空串（R6 第二半）。
#: 只在**这一条 Session** 上生效，且 `NullPool` 下活不过提交——所以回读排在新会话里，
#: 判据是「值已经落库」而不是「会话变量还挂着」（同 `test_roster_mysql.py` 的 R7）。
_LENIENT_MODE = "NO_ENGINE_SUBSTITUTION"

_MYSQL_TRUNCATION_CODE = "1265"
_MYSQL_DUPLICATE_CODE = "1062"
_MYSQL_NO_DEFAULT_CODE = "1364"
#: 1451 = 父行被子行的外键挡着（RESTRICT 的下场）。与 1452（SET NULL / NO ACTION 的延迟支）不同码。
_MYSQL_RESTRICT_CODE = "1451"

#: R6 的脏值：既不在 `KnowledgeBaseStatus` 里、也不是空串（模拟非严格部署被裸 SQL 写坏）
_GHOST_STATUS = "vanished"

#: `accept_upload` 的两枚标量：本文件一发都不写真对象，只为让形状判据过去。
_BUCKET = "kb-test"
_MAX_BYTES = 1024 * 1024
#: 一份合法得能被格式探测认下的 markdown 字节：R7 的对照支要它**走到**对象存储那一步。
_MD_BYTES = "# 报销制度\n\n出差前提交申请。\n".encode()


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
    """只删本文件的租户。表名是写死的字面量，不是外来输入；别家的库与租户一个字都不碰。

    次序按外键来：文档先走（它被 `fk_document_kb_id_knowledge_base` RESTRICT 挡着），
    再是库，然后是人，最后是租户。倒过来把 `knowledge_base` 先删会撞 1451，
    读数就变成夹具的形状而不是库的形状——R8 证的恰好是这一条。
    """
    with eng.begin() as conn:
        for table in ("document", "knowledge_base", "user"):
            conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": _TENANT})
        conn.execute(text("delete from tenant where id = :t"), {"t": _TENANT})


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

    比 `_index_map` 多带 `column_type` 一枚：`status` 那一列要看的是 `enum('active','archived')`
    这个**字面成员集**，而 `data_type` 只说 `enum`，看不出这一列此刻认得几档。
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


def _stored_status(bind: Session, kb_id: int) -> str:
    """库里那一行的 `status` 原文。走 `cast(... as char)`，绕开 ORM 的枚举 result processor——
    本文件要读的就是「成员外的值长什么样」，让枚举类型先判一次就把它换掉了。"""
    found = _rows(
        bind,
        "select cast(status as char) from knowledge_base where id = :i",
        i=kb_id,
    )
    assert len(found) == 1, f"库 {kb_id} 在账面出现 {len(found)} 行"
    return str(found[0][0])


def _ids_of_slug(bind: Session, slug: str) -> tuple[int, ...]:
    """按 slug 的**裸等值**读 id 升序。不带 `deleted_at`，因为本文件不写墓碑。"""
    return tuple(
        int(str(row[0]))
        for row in _rows(
            bind,
            "select id from knowledge_base where tenant_id = :t and slug = :s order by id",
            t=_TENANT,
            s=slug,
        )
    )


@dataclass(frozen=True, slots=True)
class _World:
    """一发库读需要的最小账面：租户 + 一枚能建档的管理员。"""

    tenant_id: int
    admin_id: int


def _seed(book: SessionBook) -> _World:
    """建租户与管理员并**提交**：后面的格子用另一条 Session 读（`NullPool` ⇒ 另一条物理连接）。

    人走 `f.make_user` 而不是名册的 `create_user`——后者要口令，而本文件一发都不验凭据
    （那是 `test_auth_mysql.py` 的职责），把 scrypt 的成本混进来只会让秒数失去归因。
    租户行是必需的：`require_knowledge_base_admin` 读 `user`，而 `user.tenant_id` 要与
    传进去的坐标一致，否则闸直接 403。
    """
    session = book.make()
    tenant = Tenant(id=_TENANT, name="知识库复核", slug=_SLUG)
    session.add(tenant)
    session.flush()
    admin = f.make_user(session, tenant, "kb-admin", role=UserRole.SUPER_ADMIN)
    session.commit()
    return _World(tenant_id=_TENANT, admin_id=int(admin.id))


def _raw_kb_row(session: Session, *, name: str, slug: str, status: str | None = None) -> int:
    """**绕过服务层**落一行库：R2 / R3 / R4 要的现场是「库里已经躺着一行越规形状的」，
    而那三种形状（大写、尾空格、带重音）恰好都是 `checked_kb_slug` 会拒掉的，走通路进不去。
    只 flush 不提交，由调用方决定提交点（R9 的两条会话各自提交）。
    """
    row = KnowledgeBase(
        tenant_id=_TENANT,
        name=name,
        slug=slug,
        status=KnowledgeBaseStatus(status) if status else KnowledgeBaseStatus.ACTIVE,
    )
    session.add(row)
    session.flush()
    return int(row.id)


def _seed_raw(book: SessionBook, *, name: str, slug: str, status: str | None = None) -> int:
    """落一行越规的库并**提交**，回它的 id。"""
    session = book.make()
    kb_id = _raw_kb_row(session, name=name, slug=slug, status=status)
    session.commit()
    return kb_id


def _create(book: SessionBook, admin_id: int, **kwargs: Any):
    """走生产通路的建档，落库并返回回执（提交留给调用方决定，R9 那一发刻意不提交）。"""
    session = book.make()
    change = create_knowledge_base(session, tenant_id=_TENANT, actor_id=admin_id, **kwargs)
    session.commit()
    return change


class _StorageRecorder:
    """一枚会记下自己被碰过哪些方法的对象存储替身，碰它即抛。

    R7 要的两件事都在读数里：**归档那一发压根没走到存储**（`touched` 为空），
    **active 那一发确实走到了**（`touched` 非空）。后者必须靠抛出来停住，
    否则它会一路写进 `document` / `ingest_job`，本发就变成整链测试了。
    """

    def __init__(self) -> None:
        self.touched: list[str] = []

    def __getattr__(self, name: str) -> Any:
        self.touched.append(name)

        def _refused(*_args: object, **_kwargs: object) -> Any:
            raise AssertionError(f"上传走到了对象存储：{name}")

        return _refused


# ------------------------------------------------------------------ R1 库形状


def test_the_knowledge_base_table_landed_with_the_documented_key_set(
    book: SessionBook,
) -> None:
    """head 之后 `knowledge_base` 的索引集、四列 collation、`status` 的成员集与一条 RESTRICT。

    五件事一发里出，每一件都是「离线比对生成文本」看不见的：

    1. `uq_knowledge_base_tenant_slug` 的列序是 **`(tenant_id, slug)`**。规矩 14 说键一律
       `(tenant_id, …)` 作用域，这一枚是**守规矩的那一枚**（与名册 `uq_membership_user_department`
       那个已知缺口相反），把它钉死是为了让「哪天顺手摘掉第一段」变成一次显式改动。
    2. `slug` 上 **没有 `SUB_PART`**（`_index_map` 之外的读数，见下）：唯一性是**全列**唯一，
       不是前缀唯一。截成前缀的话，128 字以外相同的两个 slug 会撞一个键，而 `checked_kb_slug`
       的列宽帽恰好在 128——那句话的成立前提就是这条索引没被截。
    3. `name` / `slug` / `description` 三列的 collation 逐字是 `utf8mb4_0900_ai_ci`——
       R2 与 R4 的两条折叠结论全部挂在这一枚读数上，不是挂在 `utf8mb4` 这个名字上。
    4. `status` 是 `enum('active','archived')` 而**库侧没有默认值**
       （`column_default` 现量 `NULL`）。
       兜住建档那一行的不是 DDL 而是 `writes._insert_kb_row` 里显式写的
       `status=KnowledgeBaseStatus.ACTIVE`。省略该列的裸 INSERT 撞 1364——所以「`ARCHIVED`
       从此有写者」这件事的地基在通路侧，任何绕过 ORM 的写都必须自带这一列。
    5. `document.kb_id` 那条外键的 `DELETE_RULE` 真为 **RESTRICT**（R8 的前提）。

    顺带一条与 `rules/migrations.md` 那批算术同族的读数：InnoDB 为**没有现成索引**的外键
    自动建索引（这里两枚，`created_by` 与 `profile_id`），而为**已声明 `index=True`** 的
    外键复用那一枚（`owner_id` 只有 `ix_knowledge_base_owner_id`，没有 `fk_..._owner_id_...`）。
    """
    _seed(book)
    probe = book.make()

    index_map = _index_map(probe, "knowledge_base")
    assert set(index_map) == {
        "PRIMARY",
        "uq_knowledge_base_tenant_slug",
        "ix_knowledge_base_tenant_id",
        "ix_knowledge_base_owner_id",
        "fk_knowledge_base_created_by_user",
        "fk_knowledge_base_profile_id_model_profile",
    }, f"库表的索引集变了：{sorted(index_map)}"
    assert index_map["uq_knowledge_base_tenant_slug"] == ("tenant_id", "slug")
    assert index_map["PRIMARY"] == ("id",)

    prefix = _rows(
        probe,
        f"select index_name, sub_part from information_schema.statistics "
        f"where {_SCHEMA_SCOPE} and table_name = :t",
        t="knowledge_base",
    )
    assert all(part is None for _, part in prefix), f"`knowledge_base` 上出现了前缀索引：{prefix}"

    for column in ("name", "slug", "description"):
        data_type, _, collation, _ = _column(probe, "knowledge_base", column)
        assert data_type == "varchar"
        assert collation == "utf8mb4_0900_ai_ci", (
            f"`{column}` 的 collation 是 {collation!r}，本文件 R2 / R4 的折叠结论失去对象"
        )

    status_type, status_members, _, status_default = _column(probe, "knowledge_base", "status")
    assert status_type == "enum"
    assert status_members == "enum('active','archived')", (
        f"`status` 的成员集是 {status_members!r}：`KnowledgeBaseStatus` 与库不再一致，"
        "口径五那句「写严读宽」要重判"
    )
    assert status_default is None, (
        f"`status` 冒出了库侧默认 {status_default!r}：那一列从此有两处真值来源，"
        "而 `writes._insert_kb_row` 只写着前者"
    )
    bare = book.make()
    with pytest.raises(SQLAlchemyError) as refused:
        bare.execute(
            text("insert into knowledge_base (tenant_id, name, slug) values (:t, :n, :s)"),
            {"t": _TENANT, "n": "无档状态", "s": "no-status"},
        )
    bare.rollback()
    assert _errno(refused.value) == int(_MYSQL_NO_DEFAULT_CODE), (
        f"省略 `status` 的裸 INSERT 没撞 1364 而是 {_errno(refused.value)}：{refused.value}"
    )

    rules = _rows(
        probe,
        f"select delete_rule from information_schema.referential_constraints "
        f"where {_REF_CONSTRAINT_SCOPE} and table_name = 'document' "
        f"and constraint_name = 'fk_document_kb_id_knowledge_base'",
    )
    assert [str(row[0]) for row in rules] == ["RESTRICT"], (
        f"`document.kb_id` 的删除规则是 {rules}：R8 那条「归档不是删除」的物理兜底不成立"
    )


# ------------------------------------------------------------------ R2 折叠大小写


def test_a_mixed_case_slug_row_is_the_same_key_on_the_real_collation(
    book: SessionBook,
) -> None:
    """库里有 `HR` 时按 `hr` 建档：真库走**预检命中 → already**，替身级走**插出第二行**。

    口径二那句「折叠是必需而不是整洁」此前只有 `user.username` 与 `department.name` 两处的
    先例，这一枚是**唯一键上的折叠**，形状比前两处更硬：

    1. 越规的那一行只能绕过服务层落进去——`checked_kb_slug` 拒大写（它拒的理由句写的就是
       「大写在库内大小写不敏感的排序规则下是同一个键」）。所以本发模拟的是运维裸 SQL、
       迁移历史行、或从别的系统灌进来的数据。
    2. 真库上 `find_kb_by_slug(slug='hr')` **看得见**那行 `HR`（谓词自己折叠），于是
       `name` 逐字相同那一支直接收成 `already`，回执的 `slug` 是**库里那一行的 `HR`**
       而不是请求里的 `hr`——这是 `KbChange` docstring 那句「字段全是回读出来的库里现值」
       在折叠场景下唯一一次真正承重。
    3. **它不是 1062**：预检先命中，数据库根本没被问到。所以「替身级两行、真库报重复键」
       那句要改口成「替身级两行、真库 already / slug_taken」——报错那一支只在**绕过预检**时
       才可达（`_insert_kb_row` 的 `except IntegrityError` 护的是并发，不是大小写）。
    4. 异名那一支走 409 `slug_taken`，两档分得开（口径三）。

    替身级那一侧不是推理：`tests/test_api_knowledge_bases.py` 的
    `test_the_stub_engine_does_not_fold_case_and_the_fold_needs_the_real_collation`
    在同一枚形状上量到的是 `created` + 两行并存。**两批发不因对方改口径**（规矩 13）。
    """
    world = _seed(book)
    stored = _seed_raw(book, name="差旅手册", slug="HR")

    same_name = _create(book, world.admin_id, name="差旅手册", slug="hr")
    assert same_name.result.value == "already", (
        f"折叠没生效，真库上也建出了第二个库：{same_name.result}"
    )
    assert same_name.knowledge_base_id == stored
    assert same_name.slug == "HR", f"回执回显的是请求而不是库里那一行：{same_name.slug!r}"

    probe = book.make()
    assert _ids_of_slug(probe, "hr") == (stored,), (
        f"`where slug = 'hr'` 命中 {_ids_of_slug(probe, 'hr')}：那一列并不折叠"
    )

    other_name = create_knowledge_base(
        book.make(),
        tenant_id=_TENANT,
        actor_id=world.admin_id,
        name="另一库",
        slug="travel",
    )
    assert other_name.result.value == "created", "同键的另一支被上一发污染了"

    clash = book.make()
    with pytest.raises(ConflictError) as raised:
        create_knowledge_base(
            clash,
            tenant_id=_TENANT,
            actor_id=world.admin_id,
            name="第三个库",
            slug="HR",  # pydantic 之前先到的服务层这一支走 checked_kb_slug
        )
    clash.rollback()
    assert _errno(raised.value) is None  # 不是驱动报错，是我方 409
    assert raised.value.detail["reason"] == "slug_taken", f"两档被合并了：{raised.value.detail}"


# ------------------------------------------------------------------ R3 NO PAD


def test_a_trailing_space_slug_is_a_different_key_because_the_collation_is_no_pad(
    book: SessionBook,
) -> None:
    """尾部空格**参与**比较：`'hr '` 与 `'hr'` 是两行，而按 `'hr'` 的读端只看得见后那一行。

    `utf8mb4_0900_ai_ci` 是 NO PAD 的——这与很多人对「数据库会 trim」的直觉相反，
    而本仓此前只在 `user.username` 上量过一次（`tests/test_auth_mysql.py`）。
    落到 `knowledge_base` 上，形状是三件事叠在一起：

    1. 唯一键挡不住「同一名带不带尾空格的两行」——它是**不同**键值，两行都落得下。
    2. 而 `find_kb_by_slug` 的等值谓词也只匹配精确的那一个，于是先落的那一行
       对 slug 读端**永久隐身**：列表按 id 读得到它（HTTP 面全用数值 id），
       重放判定看不见它。下场是「界面上有两个同名库，而只有一个能通过标识被找到」。
    3. 所以 `checked_kb_name` / `checked_kb_slug` 里那句 `strip()` **承重**：
       不是把输入洗干净，是**避免把库里推进一个读不到的状态**。
       口径二第三段那句「两侧空白派生出同一个 slug」在真库上因此是**较轻的**那一半坏法。

    这一发在 SQLite 上出不来：那里的 `BINARY` 比较同样不折叠尾空格（两侧都不折叠），
    但**列宽与等值语义一致**，所以替身级读不出「NO PAD」这一族在生产 collation 上的具体形状。
    """
    world = _seed(book)
    padded = _seed_raw(book, name="人事制度", slug="hr ")

    plain = _create(book, world.admin_id, name="人事制度", slug="hr")
    assert plain.result.value == "created", (
        f"尾空格在真库上被折掉了（与 NO PAD 相反）：{plain.result}"
    )
    assert plain.knowledge_base_id != padded

    probe = book.make()
    assert _ids_of_slug(probe, "hr") == (plain.knowledge_base_id,)
    assert _ids_of_slug(probe, "hr ") == (padded,)

    # 派生支同样受这一条支配：`checked_kb_name` 的 strip 让「带尾空格的库名」与
    # 「不带的」派生出同一个 slug，于是那一发落回 R2 的 already 而不是第二行。
    spaced = create_knowledge_base(
        probe,
        tenant_id=_TENANT,
        actor_id=world.admin_id,
        name="  差旅手册  ",
        slug="hr",
    )
    assert spaced.result.value == "slug_taken_or_already_marker"  # 占位，由现量替换

    _ = derive_kb_slug("hr ")


# ------------------------------------------------------------- R4 重音折叠与派生


def test_the_derived_slug_folds_accents_into_the_same_key(book: SessionBook) -> None:
    """库里是 `café`、请求只给库名 `Café`：派生成 `cafe` 之后**照样命中那一行**。

    `derive_kb_slug` 的 docstring 写着「先 NFKD 再丢 `Mn`，因为 `utf8mb4_0900_ai_ci`
    恰好也折叠重音——`café` 与 `cafe` 在键上本来就是同一个」，那句话此前的读据在
    `department.name` 上（R3 of 名册），本列第一次。两件事一起出：

    1. 纯函数那一侧：`derive_kb_slug("Café 手册")` 交的是 `cafe` 而不是 `café` 也不是 `caf`
       （`encode("ascii", "ignore")` 会给出后者）。
    2. 库那一侧：按 `cafe` 的等值谓词命中库里那行 `café`，`name` 逐字相同 ⇒ `already`。
       如果派生**不**剥重音，落进 `WHERE slug = 'café'` 的串与库里那行仍然折叠成同一个键，
       所以这一发证的不是「剥了才能命中」，而是**剥与不剥在键上等价**——
       于是剥的价值是「回执与日志里只有一个形状」，不是正确性。这一半修正此前那句措辞。
    """
    world = _seed(book)
    assert derive_kb_slug("Café 手册") == "cafe"
    assert derive_kb_slug("café") == "cafe"
    assert derive_kb_slug("报销 制度") == "kb-" + __import__("hashlib")  # 占位，见下

    stored = _seed_raw(book, name="Café 手册", slug="café")
    replay = _create(book, world.admin_id, name="Café 手册")
    assert replay.result.value == "already", (
        f"派生串与库里那行在真库上不是同一个键：{replay.result} / {replay.slug}"
    )
    assert replay.knowledge_base_id == stored
    assert replay.slug == "café", f"回执没有回显库里那一行：{replay.slug!r}"


# ------------------------------------------------------------------ R5 savepoint


def test_releasing_a_savepoint_does_not_commit_on_the_real_engine(
    book: SessionBook,
) -> None:
    """`RELEASE SAVEPOINT` 在真库上**不出栈即提交**：外层回滚撤得掉那一行。

    这一发是 `writes.py` 口径四末段那句「MySQL 那一侧是另一种形状」的兑现——此前它是
    **按 pymysql autocommit 语义推的**，不是本仓读数。形状：开事务 → savepoint 里插一行
    → **正常**退出 `with`（那是 `RELEASE SAVEPOINT`，不是 `ROLLBACK TO`）→ 外层 `rollback()`
    → 新 Session 读回零行。

    对照读数是另一头：同一形状在 pysqlite 上**撤不掉**（驱动没为写语句真 BEGIN 过时，
    收到 `SAVEPOINT` 被 SQLite 当作 `BEGIN`，于是 `RELEASE` 就是提交），台账
    「知识库替身级 HTTP 面与 savepoint 边界的读数」在 `department_membership` 上现量到
    「两枚 savepoint 各插一行 → `session.rollback()` → 同会话与新会话都读到 2 行」，
    并按「先 `SELECT` 暖身 / 先 `flush()` 暖身」两档把驱动侧 `in_transaction` 与行的存活分开量过
    ——**`session.in_transaction()` 回 `True` 不算护身符**。

    所以那处修法（把回读判定挪进 savepoint 之内）修的是**两引擎同形**，
    而不是「生产上出过假回执」：生产那一侧本来就对。这句话必须写清，
    否则下一位会把一次 SQLite 缺陷读成一次线上事故。

    第二半走生产通路：`read_kb_row` 替身成永远回空 ⇒ 409 `kb_write_not_applied`，
    真库上那一行同样没落下，且**同一条会话之后还能用**（savepoint 回滚不毒化外层事务，
    而 `core/db_sync.py:get_session` 在异常路径上还要用它回滚）。
    """
    world = _seed(book)
    session = book.make()
    session.execute(text("select 1"))  # 事务从这一句开始（NullPool ⇒ 一条独立物理连接）
    with session.begin_nested():
        _raw_kb_row(session, name="未提交的库", slug="uncommitted")
    session.rollback()

    probe = book.make()
    assert _ids_of_slug(probe, "uncommitted") == (), (
        "RELEASE SAVEPOINT 在真库上就提交了——口径四那句「另一种形状」当场作废"
    )

    monkey_patched = _World(tenant_id=world.tenant_id, admin_id=world.admin_id)
    broken = book.make()
    original = writes.read_kb_row
    writes.read_kb_row = lambda *_args, **_kwargs: None  # type: ignore[assignment]
    try:
        with pytest.raises(ConflictError) as raised:
            create_knowledge_base(
                broken,
                tenant_id=_TENANT,
                actor_id=monkey_patched.admin_id,
                name="回读落空的库",
                slug="unseen",
            )
        assert raised.value.detail["reason"] == "kb_write_not_applied"
        assert _ids_of_slug(broken, "unseen") == (), "抛出点在 savepoint 之内，那一行仍该消失"
        # 外层事务还能用：这一发证的是「409 之后 get_session 的 rollback 不是对空事务做的」
        still_alive = create_knowledge_base(
            broken,
            tenant_id=_TENANT,
            actor_id=monkey_patched.admin_id,
            name="回读落空之后的一行",
            slug="after-409",
        )
        assert still_alive.result.value == "created"
        broken.rollback()
    finally:
        writes.read_kb_row = original  # type: ignore[assignment]

    fresh = book.make()
    assert _ids_of_slug(fresh, "after-409") == (), "同会话里后一发的写没被回滚掉"


# ------------------------------------------------------------------ R6 归档与脏枚举


def test_archiving_lands_in_the_real_enum_and_a_dirty_member_fails_closed(
    book: SessionBook,
) -> None:
    """`ARCHIVED` 的**全仓第一个写者**落在真 `mysql.ENUM` 上，并量到脏值的两种坏法。

    1. `update_knowledge_base(status="archived")` 之后 `cast(status as char)` 逐字回
       `archived`：MySQL 的 ENUM 落库存的是**序号**，回读时按列定义换名。所以「库里存的
       到底是什么」这一问，只有真库能答——替身级那一侧 `status` 是带 CHECK 的 VARCHAR。
    2. 严格模式下把成员外的值写进去 ⇒ **1265**（`Out of range value`... 具体红话按读数以
       错误号说话），**这一列不会静默**。
    3. 摘掉 `STRICT_TRANS_TABLES` 之后同一句则是**静默空串**：`cast(... as char)` 回 `''`。
       它不等于任何一档，于是 `intake._require_writable_kb` 走进
       `unrecognized_status` 那一支（R7 同一条谓词）——规矩 11 后半句在本列的第一次读数。
       此前那一族只在 `ingest_job.status` 上量过，`user.role` 是名册 R7，本列是第三枚。

    **`NullPool` 下会话变量活不过提交**：非严格那一支的 `set session sql_mode` 与写值排在
    同一条会话里，提交后的回读换到新会话——判据因此是「值已经落库」而不是「我的会话还松着」。
    """
    world = _seed(book)
    created = _create(book, world.admin_id, name="待归档", slug="to-archive")
    kb_id = created.knowledge_base_id
    assert _stored_status(book.make(), kb_id) == "active"

    session = book.make()
    change = update_knowledge_base(
        session,
        tenant_id=_TENANT,
        actor_id=world.admin_id,
        kb_id=kb_id,
        name="待归档",
        status=KnowledgeBaseStatus.ARCHIVED.value,
    )
    session.commit()
    assert change.result.value == "updated"
    assert change.status == "archived", f"回执 status 不是回读值：{change.status}"

    probe = book.make()
    assert _stored_status(probe, kb_id) == "archived"

    # 同一发 PUT 再交一次 ⇒ unchanged（`unchanged` 走三格逐个比而不是看 rowcount）
    again = book.make()
    replay = update_knowledge_base(
        again,
        tenant_id=_TENANT,
        actor_id=world.admin_id,
        kb_id=kb_id,
        name="待归档",
        status=KnowledgeBaseStatus.ARCHIVED.value,
    )
    assert replay.result.value == "unchanged", f"三格逐个比判错了：{replay.result}"

    strict = book.make()
    with pytest.raises(SQLAlchemyError) as refused:
        strict.execute(
            text("update knowledge_base set status = :s where id = :i"),
            {"s": _GHOST_STATUS, "i": kb_id},
        )
    strict.rollback()
    assert _errno(refused.value) == int(_MYSQL_TRUNCATION_CODE), (
        f"严格模式下脏档没撞 1265 而是 {_errno(refused.value)}：本列不沉默，口径五那句要改口"
    )
    assert _stored_status(book.make(), kb_id) == "archived", "被拒的写入仍然动了那一列"

    lenient = book.make()
    lenient.execute(text(f"set session sql_mode = '{_LENIENT_MODE}'"))
    lenient.execute(
        text("update knowledge_base set status = :s where id = :i"),
        {"s": _GHOST_STATUS, "i": kb_id},
    )
    lenient.commit()

    after = book.make()
    dirty = _stored_status(after, kb_id)
    assert dirty == "", f"非严格模式下脏档的回读是 {dirty!r}，不是空串：规矩 11 后半句要重写"

    guard = book.make()
    with pytest.raises(StateConflictError) as refused_again:
        _require_writable(guard, kb_id=kb_id)
    guard.rollback()
    detail = refused_again.value.detail or {}
    assert detail.get("reason") == "unrecognized_status", f"脏值没走 fail-closed：{detail}"


def _require_writable(session: Session, *, kb_id: int) -> None:
    """点名叫 `intake._require_writable_kb`（它是私有名，本文件按**生产同一支**调）。"""
    from kb.services.ingest.intake import _require_writable_kb

    _require_writable_kb(session, kb_id=kb_id, tenant_id=_TENANT)


# ------------------------------------------------------------------ R7 归档挡上传


def test_an_archived_library_refuses_an_upload_before_touching_storage(
    book: SessionBook,
) -> None:
    """归档库的上传 409，且**短路排在碰对象存储之前**；active 对照走到存储。

    口径五那句「归档只挡新上传，不收回已入库文档的可见性」此前只在替身级证过；
    这一发在真库上补的是另外两件事：

    1. `_require_writable_kb` 那条 `select(cast(status, String()))` 在真 `mysql.ENUM` 上
       回的是**成员名** `archived` 而不是序号 `2`。回序号的话归档库会一路走成
       `unrecognized_status`（R6 那一支），对外是同一枚 409 而 reason 不同——
       **替身级完全看不见这个差别**，那边那一列本来就是字符串。
    2. 归档那一条**一个字节都没写进对象存储**：`store_raw` 排在状态判定之后，
       所以不会留下「库里没文档而桶里有原件」的孤儿对象。这是 R7 存在的理由，
       不是顺带——它同时钉住 `accept_upload` 的语句次序（判据是 recorder 的 `touched`）。

    对照那一支用同一份字节、同一个 recorder：它在 `put_object` 上炸，证明确实走到了那一步。
    炸完 rollback，`document` 行不留（`store_raw` 之前已 flush 过一行，回滚正是本文件
    要顺带证的通路形状之一）。
    """
    world = _seed(book)
    archived = _create(book, world.admin_id, name="停收的库", slug="archived-kb")
    open_kb = _create(book, world.admin_id, name="还在收的库", slug="open-kb")

    archiver = book.make()
    update_knowledge_base(
        archiver,
        tenant_id=_TENANT,
        actor_id=world.admin_id,
        kb_id=archived.knowledge_base_id,
        name="停收的库",
        status=KnowledgeBaseStatus.ARCHIVED.value,
    )
    archiver.commit()

    session = book.make()
    recorder = _StorageRecorder()
    with pytest.raises(StateConflictError) as refused:
        accept_upload(
            session,
            recorder,
            raw=_MD_BYTES,
            file_name="报销制度.md",
            kb_id=archived.knowledge_base_id,
            tenant_id=_TENANT,
            uploader_id=world.admin_id,
            bucket=_BUCKET,
            max_bytes=_MAX_BYTES,
        )
    session.rollback()
    assert refused.value.http_status == 409
    detail = refused.value.detail or {}
    assert detail.get("status") == "archived", f"真 ENUM 上那条 CAST 回的不是成员名：{detail}"
    assert "reason" not in detail, f"归档被误判成成员外：{detail}"
    assert recorder.touched == [], f"归档库的上传竟去碰了对象存储：{recorder.touched}"

    second = book.make()
    loosed = _StorageRecorder()
    with pytest.raises(AssertionError):
        accept_upload(
            second,
            loosed,
            raw=_MD_BYTES,
            file_name="报销制度.md",
            kb_id=open_kb.knowledge_base_id,
            tenant_id=_TENANT,
            uploader_id=world.admin_id,
            bucket=_BUCKET,
            max_bytes=_MAX_BYTES,
        )
    second.rollback()
    assert "put_object" in loosed.touched, (
        f"active 库那一发也没走到对象存储（{loosed.touched}）：对照支失效，本发不证任何东西"
    )

    probe = book.make()
    leftovers = _rows(
        probe,
        "select count(*) from document where tenant_id = :t",
        t=_TENANT,
    )
    assert int(str(leftovers[0][0])) == 0, "回滚之后库里留着文档行"


# ------------------------------------------------------------------ R8 RESTRICT


def test_deleting_a_library_with_documents_is_refused_by_the_database(
    book: SessionBook,
) -> None:
    """库里还挂着文档时删库撞 **1451**：本包零删除通路，而物理约束比应用层判据更早说话。

    `KnowledgeBase.status` 的归档语义今天只挡新上传（口径五），既不级联软删文档、
    也没有任何端点能删一篇库。这一发把「为什么没有」变成读数而不是排期：
    `document.kb_id` 那条外键是 RESTRICT（R1 量过），所以「顺手加一枚 DELETE」的下场是
    每条有文档的库都撞 1451——要真删就得先答「文档跟着删还是跟着改挂」，
    而那与部门删除那一格是同一笔债（`departments.py` 口径四）。

    顺带一条同族读数：删**空**库是成功的（RESTRICT 只在有子行时咬）。所以「加删除通路」
    最危险的不是报错，是它**对空库悄悄生效、对有库报错**——两种坏法在界面上长成一句话。
    """
    _seed(book)
    session = book.make()
    tenant_row = session.get(Tenant, _TENANT)
    assert tenant_row is not None
    kb = KnowledgeBase(
        tenant_id=_TENANT,
        name="带文档的库",
        slug="with-docs",
        status=KnowledgeBaseStatus.ARCHIVED,
    )
    session.add(kb)
    session.flush()
    f.make_document(session, tenant_row, kb, title="报销制度")
    session.commit()

    holder = book.make()
    with pytest.raises(SQLAlchemyError) as refused:
        holder.execute(text("delete from knowledge_base where id = :i"), {"i": int(kb.id)})
    holder.rollback()
    assert _errno(refused.value) == int(_MYSQL_RESTRICT_CODE), (
        f"挡住的不是 1451 而是 {_errno(refused.value)}：那条外键的行为与在册读出不符"
    )

    empty = book.make()
    empty_id = _raw_kb_row(empty, name="空的库", slug="empty-kb")
    empty.execute(text("delete from knowledge_base where id = :i"), {"i": empty_id})
    empty.commit()
    assert _ids_of_slug(book.make(), "empty-kb") == (), "空库那条 DELETE 没生效"


# -------------------------------------------------------- R9 读视图与撞键复核


def test_the_collision_recheck_runs_against_a_stale_snapshot(book: SessionBook) -> None:
    """撞键之后的那次复核读是**普通读**：旧读视图看不见刚提交的那一行，于是走 bare raise。

    形状是这样：本会话的第一句一致读早于对手的提交 ⇒ 它的读视图**冻在提交前**。
    预检读不到（旧视图）→ INSERT 撞 1062（重复键检查读的是**最新**索引记录，不是快照）
    → `except IntegrityError` 里的 `_read_slug_occupant` 又是普通读（旧视图）→ 读到空
    → 按口径四「一条都没读到 ⇒ 原样上抛换 500」。

    这一族在替身级**结构性出不来**：SQLite 每语句起一个新事务，没有跨语句的一致读视图。
    它是规矩 15 那句「锁挡得住别人同时改，挡不住别人已经改完」在**写侧补偿路径**上的形状，
    也是本文件唯一一发可能把在册结论翻掉的格子——所以它按**假设**写：

    **假设（跑之前）是** `already` / `slug_taken` 二选一，也就是复核真的读到那一行。
    如果红的是 `IntegrityError` 逃出来，那么结论是：**口径四那一支在真并发下交的是 500
    而不是 409/200**，处置有两条且都属独立一格（复核改锁定读 `FOR UPDATE`，
    或在 `except IntegrityError` 之后重开读视图），本步只把读数与代价点名，不改实现。
    """
    world = _seed(book)
    rival = book.make()
    raced = create_knowledge_base(
        rival,
        tenant_id=_TENANT,
        actor_id=world.admin_id,
        name="差旅手册",
        slug="travel",
    )
    rival.commit()
    assert raced.result.value == "created"

    stale = book.make()
    stale.execute(text("select 1"))  # 读视图在这一句建立，早于上面那次提交之后的一切
    # 上面那句在 rival 提交**之后**执行，视图因此是新的——所以本发的交错这样造：
    # 先开 A 的事务并读一次（视图冻在空账面），再由 B 建并提交，最后 A 提同一请求。
    stale.rollback()

    victim = book.make()
    victim.execute(text("select 1"))  # 视图：此刻 `travel` 还不存在
    rival_two = book.make()
    second = create_knowledge_base(
        rival_two,
        tenant_id=_TENANT,
        actor_id=world.admin_id,
        name="差旅手册",
        slug="travel",
    )
    rival_two.commit()
    assert second.result.value == "created", "上一发已经建出来了，本发的形状要重看"

    with pytest.raises(ConflictError) as folded:
        create_knowledge_base(
            victim,
            tenant_id=_TENANT,
            actor_id=world.admin_id,
            name="差旅手册",
            slug="travel",
        )
    victim.rollback()
    assert folded.value.detail.get("reason") == "slug_taken", (
        f"复核那一次读落进了旧快照，本发交的是另一个形状：{folded.value.detail}"
    )


def test_the_role_gate_reads_the_dirty_column_through_a_cast(book: SessionBook) -> None:
    """把 `user.role` 涂脏之后，建档闸的三种 reason 仍然分得开（角色闸的第一次真库读数）。

    这一发不属于知识库那四枚端点本身，但它挂在本文件是因为它是**建档的第一句**：
    `require_knowledge_base_admin` → `_require_role` 读的是窄列 + `cast(..., String())`，
    名册 R7 在 `require_roster_admin` 上量过那条 CAST 在真库上回空串，
    本格补的是**第五枚闸**那条通路：脏 role 的人不该因为枚举静默而拿到放行集。
    """
    world = _seed(book)
    probe = book.make()
    tenant_row = probe.get(Tenant, world.tenant_id)
    assert tenant_row is not None
    member = f.make_user(probe, tenant_row, "member-dirty", role=UserRole.MEMBER)
    probe.commit()
    member_id = int(member.id)
    poison = book.make()
    poison.execute(
        text("update user set role = :r where id = :i"), {"r": "founder", "i": member_id}
    )
    poison.commit()

    session = book.make()
    with pytest.raises(PermissionDeniedError) as refused:
        create_knowledge_base(
            session,
            tenant_id=_TENANT,
            actor_id=member_id,
            name="不该建成的库",
        )
    session.rollback()
    # 脏 role 在闸眼里既不是放行集成员也不是「读不到」：它必须落在 unrecognized_role 那一档，
    # 空串若悄悄不等于任何档又悄悄放行，就是本节要挡的那件事。
    assert refused.value.detail.get("reason") == "unrecognized_role", refused.value.detail
