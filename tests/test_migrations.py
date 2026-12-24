"""迁移与模型必须描述同一套表，且整个校验过程不连任何数据库。

为什么用「两条 DDL 流比对」而不是 `alembic check`：后者要反射真实 MySQL 才能比对，
门禁不该依赖容器（本机还得靠 mirror 才拉得动镜像）；拿空 SQLite 反射当真相源又会漏掉
CHECK 与 ENUM（alembic 的 CHECK 比对是 opt-in 插件，本仓库未启用）。这里的做法是：

- 模型侧：`create_mock_engine("mysql+mysqldb://", …)` 上跑 `Base.metadata.create_all`，
  拿到 MySQL 方言下的 DDL 序列；
- 迁移侧：`alembic upgrade head --sql`（离线模式，伪造 URL，不需要服务端）；
- 归一化后逐语句比对。

这套比对抓到过一条真实缺陷：`use_alter=True` 的环形外键在 `op.create_table` 里被
SQLAlchemy 后置到 metadata 层，而迁移没有 metadata 收尾，**约束会静默消失**。
所以它不是形式主义：改模型不改进迁移、或者改了迁移但语义跑偏，这里都会红。

它的边界也要写清楚：另一条缺陷——downgrade 里 autogenerate 的 `op.drop_index` 在真实
MySQL 上报 1553（外键唯一依赖的索引不能先删）——**文本比对看不见**，语句本身合法，
只有真库执行才拒绝。因此本文件额外钉了一条结构规则（见最后一个测试）拦住同类写法。

第二个 revision（`0002_chunk_plan_columns`）落地后，比对多了一道**折叠**：模型侧把新列渲染
进 `CREATE TABLE chunk`，迁移侧却是 `ALTER TABLE chunk ADD COLUMN ...`，逐条比对必然红。
`_AlterFold` 把列级 ALTER 折成「`upgrade head` 之后 MySQL 里真实的列顺序」，**只放宽列位置**
这一维——`ADD COLUMN` 不带 `AFTER` 在 MySQL 上只能追加到末尾，位置差异是物理事实不是漂移；
列定义文本仍然两边逐字符相等（模型侧挪的是模型自己那条，不是 ALTER 那条），所以列宽、
可空性、默认值、注释跑偏照旧会红，`test_folding_does_not_hide_a_column_spec_drift` 钉的就是
这件事。被有意放宽的位置那一维由 `test_chunk_column_order_is_pinned` 用字面量钉回去。

第三个 revision（`0003_tenant_scoped_dedupe_key`）让折叠器多认两种形状，**折法与列不对称**：
`ADD CONSTRAINT ... UNIQUE (...)` 只折**迁移侧**（模型侧把复合唯一渲染成 CREATE TABLE 的内联
列表项，迁移侧是独立 ALTER），做法是剥掉 `ALTER TABLE t ADD ` 前缀后逐字符搬进列表——
定义文本没被改写，所以「模型说 (a, b) 而迁移加 (a, b, c)」仍然红；
`ALTER TABLE t DROP INDEX name` 摘掉那条内联项（MySQL 上 UNIQUE 约束就是 UNIQUE 索引）。
外键的 `ADD CONSTRAINT` **不折**，两侧各有一条独立语句，折了会让两侧同时缺失而假绿。
`DROP INDEX` 折叠带一条反假绿守卫：撤的名字必须是该表 CREATE TABLE 里真内联过的（或本流
先前加过的），否则报错——静默吃掉一条不认识的 `DROP INDEX ix_note` 就等于允许
「迁移删了模型仍声明的索引」。折叠器认不出的 ALTER 形状一律 `AssertionError`，
与 `_normalize_options` 同一 doctrine：归一化把真差异洗掉，比红得更早更糟。

第四类 revision（2026-12-15 步 A'-1b）加进来的不是折叠形状，而是**第二类闸**：此前本文件只问
「两侧是否等价」，从不问「两侧是否一起动了历史」。ENUM 的**取值顺序**在等价比对里是被洗掉的那一维
——把一列的取值同时挪进模型与迁移的中间，两侧仍然逐字符相等、门禁全绿，而 MySQL 的 ENUM 落库存
的是序号，库里既有行会被静默重解释（第一次量到这个盲区是 2026-12-15，读数 A-1 在
`docs/archive/p7-round1.md.2026-12-15.md`）。所以另钉三条，解析件在 `migrations_enum_support.py`：

- `initial_schema_ddl` 把 `0001` 单独离线渲染出来，
  `test_the_0001_enum_declarations_are_the_frozen_baseline`
  拿那份冻结常量**双向**对拍——锚不许多也不许少；
- `test_no_enum_column_moves_a_live_value` 沿流内次序走完每列的改写史，判**互为前缀**：
  末尾追加与末尾摘值放过，其余形状红；
- `test_the_prefix_chain_reads_position_not_membership`
  用最小串钉「认位置而不是认成员集合」这件事本身，与 `_WIDGET_*` 那批折叠器自测同一口径。

覆盖的是**全族**而不是某一列：一族一条守卫的话，「新加的那一列没人管」就成了默认状态。
同批摘掉 `ingest_job.status` 那条单族守卫——它既被上面三条完全覆盖，
又用「只能变长」把合法的末尾摘值一起拦掉了。

仍未覆盖的部分（不要在报告里含糊过去）：
1. 本文件全程不连库，`upgrade`/`downgrade` 在真 MySQL 上能否执行、CHECK 与 ENUM 是否落地，
   由 2026-12-07 的一次手工复核覆盖（结论记在 0001_initial 的 docstring 与 CLAUDE.md），
   **不是每次提交都重跑**——CI 里没有 MySQL。
2. Milvus Standalone 侧（partition key、RBAC、BM25 全局 IDF）完全不在本文件的射程内。
"""

from __future__ import annotations

import contextlib
import io
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_mock_engine
from sqlalchemy.engine import Dialect

import kb.db.models  # noqa: F401  # 导入即把全部模型注册进 Base.metadata
from kb.db.base import Base
from migrations_enum_support import (
    SCHEMA_0001_ENUMS,
    EnumKey,
    EnumStep,
    EnumValues,
    enum_declarations,
    enum_histories,
    ordinal_shift,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
#: 与生产同口径的方言 URL；mysqldb 驱动不会被真正加载（mock 策略）
MYSQL_URL = "mysql+mysqldb://"

#: 建表尾部选项里允许出现的连接词，不携带信息
_OPTION_FILLER = frozenset({"DEFAULT"})
_EQUAL_OPTION = re.compile(r"\b([A-Za-z_]+)\s*=\s*([A-Za-z0-9_]+)")
_SPACED_OPTION = re.compile(r"\b(CHARSET|COLLATE|ENGINE)\s+([A-Za-z0-9_]+)")


def _render(element: Any, dialect: Dialect) -> str:
    """mock 引擎递来的是 DDL 元素，必须显式按 MySQL 方言编译。

    直接 str(element) 会退回 DefaultDialect，ENUM 被渲染成 VARCHAR、BOOL 变成
    BOOLEAN、AUTO_INCREMENT 整个丢掉——那是比对工具的错，不是模型的错。
    """
    if isinstance(element, str):
        return element
    compile_fn = getattr(element, "compile", None)
    if callable(compile_fn):
        return str(compile_fn(dialect=dialect))
    return str(element)


@pytest.fixture(scope="module")
def model_ddl() -> list[str]:
    """模型口径的 MySQL DDL 序列。"""
    statements: list[str] = []
    engine = create_mock_engine(MYSQL_URL, lambda stmt, *_a, **_k: statements.append(stmt))
    Base.metadata.create_all(engine)
    return [_render(item, engine.dialect) for item in statements]


@pytest.fixture(scope="module")
def migration_ddl() -> list[str]:
    """迁移口径的 MySQL DDL 序列（走 alembic 离线模式，含 env.py）。"""
    config = Config()
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        command.upgrade(config, "head", sql=True)
    return buffer.getvalue().split(";")


def _normalize_options(block: str) -> str:
    """把建表尾部选项归一成有序 key=value。

    alembic 写 `CHARSET=utf8mb4 ENGINE=InnoDB COLLATE x`，SQLAlchemy 写
    `ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=x`：顺序与拼法不同，意图相同。
    认不出的词一律报错，免得归一化把真差异洗掉。
    """
    found: dict[str, str] = {}
    remaining = block
    for pattern in (_EQUAL_OPTION, _SPACED_OPTION):
        for key, value in pattern.findall(remaining):
            name = key.upper()
            if name in found and found[name] != value:
                raise AssertionError(f"建表选项自相矛盾：{name} 同时为 {found[name]} 与 {value}")
            found[name] = value
        remaining = pattern.sub(" ", remaining)

    for word in remaining.split():
        if word.upper() not in _OPTION_FILLER:
            raise AssertionError(f"未识别的建表选项 {word!r}，来自 {block!r}")
    return " ".join(f"{key}={found[key]}" for key in sorted(found))


def _split_top_level(inner: str) -> list[str]:
    """按深度为 0 的逗号切分列表项，字符串字面量（含转义的 `''`）里的逗号不算。"""
    items: list[str] = []
    depth = 0
    quoted = False
    start = 0
    for index, char in enumerate(inner):
        if quoted:
            quoted = char != "'"
        elif char == "'":
            quoted = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            items.append(inner[start:index].strip())
            start = index + 1
    items.append(inner[start:].strip())
    return [item for item in items if item]


#: 折叠器认识的 ALTER 形状。外键的 `ADD CONSTRAINT` **不折**：0001 的环形外键两侧都是独立
#: 语句（模型侧 `use_alter=True` 渲染出一条，迁移侧 `op.create_foreign_key` 渲染出一条），
#: 逐条比对本来就能对上，折进 CREATE TABLE 反而会让两侧同时缺那条独立语句而假绿。
#: 唯一约束反过来：模型侧渲染进 `CREATE TABLE` 的列表项，迁移侧是独立 ALTER，不折就必然红，
#: 而折叠只是**剥掉 `ALTER TABLE t` 前缀**（定义文本逐字符保留），所以假绿的方向被堵住了。
_ALTER_ADD_COLUMN = re.compile(r"\AALTER TABLE `?(\w+)`? ADD COLUMN (.+)\Z", re.IGNORECASE)
_ALTER_DROP_COLUMN = re.compile(r"\AALTER TABLE `?(\w+)`? DROP COLUMN `?(\w+)`?\Z", re.IGNORECASE)
#: 0005 的第一形：`op.alter_column(type_=…)` 在 MySQL 方言下渲染成 `MODIFY`，不带 `COLUMN`
#: 关键字（离线渲染实测）。MySQL 两者等价，所以两种拼法都认——只认一种会让下一次换个写法就
#: 红在「未识别的形状」上，而那条 ALTER 明明是要折的。`CHANGE` **不认**：它同时改名，
#: 折成「原地替换定义」会把一次列重命名洗成两侧都对得上（列名不同就是不同列）。
_ALTER_MODIFY_COLUMN = re.compile(
    r"\AALTER TABLE `?(\w+)`? MODIFY(?: COLUMN)? (.+)\Z", re.IGNORECASE
)
#: `MODIFY` 的挪位尾巴。锚在**定义末尾**而不是全文搜索：列注释里出现 after / first 这类英文词
#: 是可能的（`COMMENT 'reindex 之后回填'`），那样并不挪位置。
_COLUMN_RELOCATION_TAIL = re.compile(r"\b(?:FIRST|AFTER)\b(?:\s+`?\w+`?)?\s*\Z", re.IGNORECASE)
_ALTER_ADD_CONSTRAINT = re.compile(r"\AALTER TABLE `?\w+`? ADD CONSTRAINT\b", re.IGNORECASE)
#: 只认 UNIQUE：MySQL 上 `op.drop_constraint(type_="unique")` 渲染成
#: `ALTER TABLE t DROP INDEX name`（`sqlalchemy/dialects/mysql/base.py:2318`），
#: 加回来则是 `ADD CONSTRAINT name UNIQUE (...)`。外键与 CHECK 走不到这两条。
_ALTER_ADD_UNIQUE = re.compile(
    r"\AALTER TABLE `?(\w+)`? ADD (CONSTRAINT `?\w+`? UNIQUE\s*\(.+\))\Z", re.IGNORECASE
)
_ALTER_DROP_INDEX = re.compile(r"\AALTER TABLE `?(\w+)`? DROP INDEX `?(\w+)`?\Z", re.IGNORECASE)
#: CREATE TABLE 列表项里的约束名（列定义的首词是列名，`PRIMARY KEY` 的首词是 PRIMARY，
#: 都撞不上 `CONSTRAINT` 这个词，所以不必先分辨两者）
_CONSTRAINT_ITEM = re.compile(r"\ACONSTRAINT\s+`?(\w+)`?", re.IGNORECASE)

#: 0006 的第一形：整表撤掉。它的净效果是「这张表在 head 之后不存在」，所以迁移侧为它
#: 建的 CREATE TABLE 与建在它列上的索引一并从比对里摘掉（口径见 `_AlterFold`）。
_DROP_TABLE_SQL = re.compile(r"\ADROP TABLE\s+`?(\w+)`?\Z", re.IGNORECASE)
#: `CREATE INDEX ix_t_col ON t (col)`——表名在第二处，取它才知道这条索引属于谁
_CREATE_INDEX_TARGET = re.compile(
    r"\ACREATE\s+(?:UNIQUE\s+)?INDEX\s+`?\w+`?\s+ON\s+`?(\w+)`?", re.IGNORECASE
)

#: 列表项 / 列定义的第一个标识符，即列名（约束项的首词是 `CONSTRAINT` 或 `PRIMARY`，
#: 与任何列名都不会撞上，所以按首词判定位置时不需要区分两者）
_LEADING_IDENT = re.compile(r"\A`?(\w+)`?")
_CREATE_TABLE_HEAD = re.compile(r"\ACREATE TABLE `?(\w+)`?", re.IGNORECASE)
#: 压平空白之后语句必须以这些词开头。认不出最常见的原因是字符串字面量（列注释）里
#: 有个 ASCII 分号——被检的 DDL 流是按 `;` 切的，那样一条语句会被劈成两半
_STATEMENT_HEAD = re.compile(r"\A(CREATE|ALTER|DROP|INSERT|UPDATE|SET|COMMIT)\b", re.IGNORECASE)


def _column_name(declaration: str) -> str:
    match = _LEADING_IDENT.match(declaration)
    if match is None:
        raise AssertionError(f"读不出列名：{declaration[:120]!r}")
    return match.group(1)


#: `ALTER TABLE` 的表名——四条既有列级/约束级正则各自都带这个捕获组，
#: 但 `hides()` 要的是「任何一条 ALTER」，不能只认折叠器认识的那几种形状
_ALTER_TABLE_HEAD = re.compile(r"\AALTER TABLE `?(\w+)`?", re.IGNORECASE)


def _statement_table(statement: str) -> str:
    """这条语句作用在哪张表上；不是表级语句（`SET` / `INSERT` / 裸约束项）返回空串。

    给 `DROP TABLE` 的折叠用：撤一张表要连带撤掉它的 CREATE TABLE、建在它上面的索引，
    以及任何指向它的 ALTER——留下其中任何一条，比对就红在「迁移多几条语句」而不是「漏撤一张表」。
    """
    for pattern in (_CREATE_TABLE_HEAD, _CREATE_INDEX_TARGET, _ALTER_TABLE_HEAD, _DROP_TABLE_SQL):
        match = pattern.match(statement)
        if match is not None:
            return match.group(1)
    return ""


def _clean_statements(raw: Sequence[str]) -> list[str]:
    """剥掉 alembic 离线输出的 `-- Running upgrade ...` 注释，并把空白压成单空格。

    折叠器判定的是**整条语句的形状**，必须在剥离注释之后（`_normalize` 里也做同样的剥离，
    同一个正则，不另起一套口径）。
    """
    cleaned: list[str] = []
    for chunk in raw:
        body = re.sub(r"--[^\n]*", "", chunk)
        body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
        body = re.sub(r"\s+", " ", body).strip().rstrip(",")
        if not body:
            continue
        if not _STATEMENT_HEAD.match(body):
            raise AssertionError(
                f"认不出这条语句的开头：{body[:160]!r}；"
                "若某处字符串字面量含 ASCII 分号，DDL 流会被 `;` 劈开"
            )
        cleaned.append(body)
    return cleaned


def _constraint_of(declaration: str) -> str:
    """CREATE TABLE 列表项里的约束名。列定义与 `PRIMARY KEY` 都没有这个名字，返回空串。"""
    match = _CONSTRAINT_ITEM.match(declaration)
    return match.group(1) if match is not None else ""


def _inline_constraints(statements: Sequence[str]) -> dict[str, set[str]]:
    """迁移流里各表 CREATE TABLE **内联**声明的约束名。

    `DROP INDEX` 的守卫要用它：撤一个从未内联过的名字，说明折叠器并不理解那条语句在删什么，
    此时把它从比对里吃掉就是假绿的入口（见 `_AlterFold.from_migration`）。
    """
    found: dict[str, set[str]] = {}
    for statement in statements:
        head = _CREATE_TABLE_HEAD.match(statement)
        if head is None:
            continue
        # 与 `_fold_columns` 同一套取列表体的口径：表名不含括号，
        # 而尾部选项（`ENGINE=InnoDB …`）也不含，所以首 `(` 与末 `)` 就是列表边界
        opening, closing = statement.find("("), statement.rfind(")")
        if opening < 0 or closing < opening:
            raise AssertionError(f"CREATE TABLE 的列表括号不完整：{statement[:160]!r}")
        names = found.setdefault(head.group(1), set())
        for item in _split_top_level(statement[opening + 1 : closing]):
            declared = _CONSTRAINT_ITEM.match(item)
            if declared is not None:
                names.add(declared.group(1))
    return found


@dataclass(frozen=True)
class _AlterFold:
    """迁移流里的 ALTER，按表归并成「`upgrade head` 跑完之后真实的表形状」。

    列与约束走的是**两种不对称**的折法，各自的理由：

    - **列**：两侧都要挪。MySQL 的 `ADD COLUMN` 不带 `AFTER` 只能追加到末尾，位置是物理事实
      而不是漂移，所以模型侧把 ALTER 动过的列定义原样挪到列表尾部，迁移侧把 ALTER 里的列定义
      文本追加到尾部。模型侧**不替换成 ALTER 的文本**——一替换就等于拿迁移当真相源，
      列宽 / 可空性 / 默认值 / 注释的漂移再也看不见，而那正是本门禁最值钱的检出项。
    - **列定义替换**（`MODIFY`，0005 起）：只折迁移侧。位置两侧都不变（MySQL 的 `MODIFY` 不带
      `FIRST`/`AFTER` 就原地替换），所以模型侧一条不动，拿自己声明的定义去比 ALTER 换上去的那条。
      两侧都折就等于拿迁移当真相源，列宽 / 可空性 / ENUM 取值集合的漂移再看不见——与上面列位置
      那条不对称，与下面约束那条同构。带 `FIRST`/`AFTER` 的形状直接报错：它要挪位置，而
      「谁的位置算数」这件事不该由折叠器顺手定下来。
    - **唯一约束**：只挪迁移侧。约束在 CREATE TABLE 列表里的先后不携带信息（已由
      `_normalize_constraint_order` 排序对齐），要折的只是「一条独立 ALTER vs 一条内联列表项」
      这一处形状差异。做法是**剥掉 `ALTER TABLE t ADD ` 前缀**，剩下的文本逐字符搬进列表——
      定义文本没被改写，所以「模型说 (a, b) 而迁移加的是 (a, b, c)」仍然红。

    折叠器认不出的 ALTER 形状一律 `AssertionError`，与 `_normalize_options` 同一 doctrine：
    归一化把真差异洗掉，比红得更早更糟。`added_constraints` 与 `dropped_constraints` 是本轮
    （0003 把 `dedupe_key` 的唯一作用域从全库改成租户内）为它新开的两个口子。

    五个字段只在构造期写入，此后只读（frozen 挡不住 dict 内容，靠纪律）。
    """

    #: 表 -> 按迁移顺序追加的 (列名, ALTER 里的列定义文本)
    added: dict[str, tuple[tuple[str, str], ...]]
    #: 表 -> 被 `DROP COLUMN` 拿掉、此后再没加回来的列名
    dropped: dict[str, frozenset[str]]
    #: 表 -> 按迁移顺序追加的 (约束名, CREATE TABLE 列表项文本)
    added_constraints: dict[str, tuple[tuple[str, str], ...]]
    #: 表 -> 被 `DROP INDEX` 从 CREATE TABLE 里摘掉的约束名
    dropped_constraints: dict[str, frozenset[str]]
    #: 表 -> 被 `MODIFY` 就地换掉定义的列，`{列名: ALTER 里的列定义文本}`（同名后写覆盖先写）
    modified: dict[str, dict[str, str]]
    #: 被整表 `DROP TABLE` 撤掉的表名。它的净效果是「这张表在 head 之后不存在」，
    #: 所以迁移侧为它建的 CREATE TABLE、建在它列上的索引、以及那条 DROP 本身一并从比对里摘掉
    dropped_tables: frozenset[str]

    @classmethod
    def from_migration(cls, raw: Sequence[str]) -> _AlterFold:
        statements = _clean_statements(raw)
        inline = _inline_constraints(statements)
        dropped_tables = cls._dropped_tables(statements)
        order: dict[str, dict[str, str]] = {}
        dropped: dict[str, set[str]] = {}
        added_constraints: dict[str, dict[str, str]] = {}
        dropped_constraints: dict[str, set[str]] = {}
        modified: dict[str, dict[str, str]] = {}
        for statement in statements:
            if not statement.upper().startswith("ALTER TABLE"):
                continue
            add = _ALTER_ADD_COLUMN.match(statement)
            if add is not None:
                table, spec = add.group(1), add.group(2)
                name = _column_name(spec)
                entry = order.setdefault(table, {})
                # 先摘后挂：drop 同名列再 add 回来，物理位置就是「那一刻的末尾」
                entry.pop(name, None)
                dropped.setdefault(table, set()).discard(name)
                entry[name] = spec
                continue
            drop = _ALTER_DROP_COLUMN.match(statement)
            if drop is not None:
                table, name = drop.group(1), drop.group(2)
                order.setdefault(table, {}).pop(name, None)
                dropped.setdefault(table, set()).add(name)
                continue
            modify = _ALTER_MODIFY_COLUMN.match(statement)
            if modify is not None:
                table, spec = modify.group(1), modify.group(2)
                modified.setdefault(table, {})[_column_name(spec)] = spec
                continue
            add_unique = _ALTER_ADD_UNIQUE.match(statement)
            if add_unique is not None:
                table, item = add_unique.group(1), add_unique.group(2)
                name = _constraint_of(item)
                if not name:
                    raise AssertionError(f"ADD CONSTRAINT 读不出约束名：{item[:160]!r}")
                entry = added_constraints.setdefault(table, {})
                entry.pop(name, None)
                dropped_constraints.setdefault(table, set()).discard(name)
                entry[name] = item
                continue
            drop_index = _ALTER_DROP_INDEX.match(statement)
            if drop_index is not None:
                table, name = drop_index.group(1), drop_index.group(2)
                known = inline.get(table, set()) | set(added_constraints.get(table, {}))
                if name not in known:
                    raise AssertionError(
                        f"{statement[:160]!r} 撤掉的 {name} 既不在 {table} 的 CREATE TABLE 里，"
                        "也不是本流先前加过的约束。折叠器不知道它在删什么，"
                        "静默吃掉这条会让「迁移删了模型仍声明的索引」变成假绿"
                    )
                added_constraints.setdefault(table, {}).pop(name, None)
                dropped_constraints.setdefault(table, set()).add(name)
                continue
            if _ALTER_ADD_CONSTRAINT.match(statement):
                # 外键（0001 的环）与 CHECK 的 ADD CONSTRAINT：两侧都是独立语句，不折
                continue
            raise AssertionError(f"未识别的 ALTER TABLE 形状，折叠器需要扩展：{statement[:200]!r}")
        return cls(
            {table: tuple(entry.items()) for table, entry in order.items()},
            {table: frozenset(names) for table, names in dropped.items()},
            {table: tuple(entry.items()) for table, entry in added_constraints.items()},
            {table: frozenset(names) for table, names in dropped_constraints.items()},
            modified,
            frozenset(dropped_tables),
        )

    @staticmethod
    def _dropped_tables(statements: Sequence[str]) -> set[str]:
        """扫出被 `DROP TABLE` 撤掉的表，并守住「折叠器知道它在删什么」。

        两道守卫与 `DROP INDEX` 那条同一 doctrine（静默吃掉一条不认识的语句正是假绿的入口）：
        撤的必须是本流先前建过的表；建之后又撤、撤之后又建同名表则不折——那种「先撤再建」
        是重建而不是删除，被重建那张表的形状必须回到比对里，谁的位置算数不该由折叠器定。
        """
        built: set[str] = set()
        dropped: set[str] = set()
        for statement in statements:
            create = _CREATE_TABLE_HEAD.match(statement)
            if create is not None:
                table = create.group(1)
                if table in dropped:
                    raise AssertionError(
                        f"{table} 先被 DROP TABLE 又被 CREATE TABLE：这是重建而不是删除，"
                        "折叠器只会把两张表的语句一并摘掉，那正是「表还在而比对里没有」的假绿"
                    )
                built.add(table)
                continue
            drop = _DROP_TABLE_SQL.match(statement)
            if drop is not None:
                table = drop.group(1)
                if table not in built:
                    raise AssertionError(
                        f"{statement[:160]!r} 撤掉的 {table} 从未在本流里建出来。"
                        "折叠器不知道它在删什么，静默放过就等于允许「迁移删了模型仍声明的表」"
                    )
                dropped.add(table)
        return dropped

    def folds_away(self, statement: str) -> bool:
        """该语句已被折进 CREATE TABLE，不再作为独立语句参与比对。"""
        return bool(
            _ALTER_ADD_COLUMN.match(statement)
            or _ALTER_DROP_COLUMN.match(statement)
            or _ALTER_MODIFY_COLUMN.match(statement)
            or _ALTER_ADD_UNIQUE.match(statement)
            or _ALTER_DROP_INDEX.match(statement)
            or _DROP_TABLE_SQL.match(statement)
        )

    def hides(self, statement: str) -> bool:
        """这条语句属于一张被 `DROP TABLE` 撤掉的表，因此不参与比对（**只作用在迁移侧**）。

        与列级/约束级刻意同一条不对称：模型侧不折。模型若还声明这张表，比对立刻红在
        「模型有而迁移没有」那一侧——「删代码不删 schema」与「删 schema 不删代码」
        两个方向都不许被折叠器洗掉，而本函数只在 `_migration_statements` 里被调用。
        """
        table = _statement_table(statement)
        return bool(table) and table in self.dropped_tables

    def for_model(self, table: str, items: list[str]) -> list[str]:
        return self._relocate(table, items, specs=False)

    def for_migration(self, table: str, items: list[str]) -> list[str]:
        folded = self._relocate(table, items, specs=True)
        return self._replay_constraints(table, self._replay_modifications(table, folded))

    def _replay_modifications(self, table: str, items: list[str]) -> list[str]:
        """把 `MODIFY` 的新定义换进迁移侧那一列——**只折迁移侧**，位置原地不动。

        与列级 `ADD COLUMN` 的折法关键不同：那里模型侧也要借 ALTER 的顺序（物理上只能追加到
        末尾），这里两侧位置都不变，所以**模型侧一条都不改**。模型侧仍拿自己声明的那条去比，
        于是「迁移把枚举串改错了 / 漏了 NOT NULL / 改了列宽但模型没跟上」三种都红。若两侧都折
        成 ALTER 的文本，本文件最值钱的那一维（列定义漂移）就地失效——与 `for_model` 不折约束
        是同一条理由。
        """
        mods = self.modified.get(table, {})
        if not mods:
            return items
        replayed: list[str] = []
        seen: set[str] = set()
        for item in items:
            name = _column_name(item)
            spec = mods.get(name)
            if spec is None:
                replayed.append(item)
                continue
            relocated = _COLUMN_RELOCATION_TAIL.search(spec)
            if relocated is not None:
                raise AssertionError(
                    f"{table}.{name} 的 MODIFY 带 {relocated.group(0).strip()!r}，"
                    "是要挪列位置：折叠器只做原地替换，接住它得先决定「谁的位置算数」。"
                    "MySQL 上更糟——既有行的位置变了，SELECT * 与不带列名的 INSERT 跟着变形状"
                )
            seen.add(name)
            replayed.append(spec)
        unseen = sorted(set(mods) - seen)
        if unseen:
            raise AssertionError(
                f"{table} 的 MODIFY 指向列 {unseen}，但折完列级 ALTER 之后该表没有这些列。"
                "折叠器不知道它在改什么，静默放过就等于允许「迁移改了一列、模型声明的是另一列」"
            )
        return replayed

    def _replay_constraints(self, table: str, items: list[str]) -> list[str]:
        """把约束级 ALTER 折进 CREATE TABLE 的列表项——**只作用在迁移侧**。

        摘掉被 `DROP INDEX` 撤掉的内联项（MySQL 上 UNIQUE 约束就是 UNIQUE 索引，删约束即删索引），
        再追加本流加回来的那些，文本逐字符取自 `ADD CONSTRAINT ... UNIQUE (...)`。
        模型侧不折：它声明的就是终态，两侧都折会让「模型漏了某条约束」同时消失而假绿。
        """
        cut = self.dropped_constraints.get(table, frozenset())
        added = self.added_constraints.get(table, ())
        if not cut and not added:
            return items
        kept = [item for item in items if _constraint_of(item) not in cut]
        return [*kept, *[item for name, item in added if name not in cut]]

    def _relocate(self, table: str, items: list[str], *, specs: bool) -> list[str]:
        """把列级 ALTER 折进 CREATE TABLE 的列表项。

        **两侧砍的不是同一批列名**：迁移侧砍「加过又撤、或本流撤掉」的（`added | dropped`，
        即该表在 head 之后的真实列集），模型侧只砍 `added` 的（借 ALTER 的顺序挪位置）。
        被 `DROP COLUMN` 撤掉的列因此**留在模型侧**——模型若还声明它，两侧就差一条，红。
        2026-12-15 步 A'-2 之前这里两侧共用一个 `cut`，于是「迁移删了列而模型还声明」是绿的：
        那正是本门禁最不该放过的一维（`rules/migrations.md` 那句「模型侧不折约束」同一条理由），
        而 0001→0005 从不 `DROP COLUMN`，`dropped` 恒空，所以它一直空转到 0006 才现形。
        """
        added = self.added.get(table, ())
        cut = frozenset(name for name, _ in added)
        if specs:
            cut = cut | self.dropped.get(table, frozenset())
        if not cut:
            return items
        own: dict[str, str] = {}
        rest: list[str] = []
        for item in items:
            name = _column_name(item)
            if name in cut:
                own[name] = item
            else:
                rest.append(item)
        if specs:
            return [*rest, *[spec for _, spec in added]]
        # 模型侧只借 ALTER 的**顺序**，条目本身仍是模型声明的那一条
        return [*rest, *[own[name] for name, _ in added if name in own]]


#: (表名, CREATE TABLE 列表项) -> 调整位置后的列表项
_Fold = Callable[[str, list[str]], list[str]]


def _fold_columns(body: str, table: str, fold: _Fold) -> str:
    """只对 CREATE TABLE 的列表项做一次位置调整，其余语句原样返回。"""
    opening = body.index("(")
    closing = body.rindex(")")
    items = _split_top_level(body[opening + 1 : closing])
    return body[:opening] + "(" + ", ".join(fold(table, items)) + ")" + body[closing + 1 :]


def _normalize_constraint_order(body: str) -> str:
    """列定义保持原序（影响 SELECT * 的列序），CONSTRAINT 排序后再拼回。

    MySQL 不在意 CREATE TABLE 里约束的书写顺序，而 alembic 与 SQLAlchemy 的顺序
    确实不同（同一批约束，FK 与 UNIQUE 的先后不一致）。不排序会一直红，排了列序
    仍然被检查——两边任何一项缺失、改列、改默认值都会暴露。
    列位置唯一被放宽的地方在 `_fold_columns`（先于此函数执行），理由见 `_AlterFold`；
    约束那一维只有「独立 ALTER vs 内联列表项」的形状差异被折进来，**文本仍逐字符比**。
    """
    opening = body.index("(")
    closing = body.rindex(")")
    items = _split_top_level(body[opening + 1 : closing])
    columns = [item for item in items if not item.upper().startswith("CONSTRAINT")]
    constraints = sorted(item for item in items if item.upper().startswith("CONSTRAINT"))
    return body[:opening] + "(" + ", ".join(columns + constraints) + ")"


def _normalize(chunk: str, fold: _Fold | None = None) -> str:
    """空白、尾逗号一类的书写差异归一，语义差异保留。"""
    body = re.sub(r"--[^\n]*", "", chunk)
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S).strip()
    if not body:
        return ""

    options = ""
    # 建表选项只可能出现在列表的收尾括号之后；用 rfind 而不是正则前探，
    # 否则第一个 `VARCHAR(64) NOT NULL` 的右括号就被当成了收尾，正文被吞进「选项」
    if body.lstrip().upper().startswith("CREATE TABLE"):
        closing = body.rfind(")")
        if closing != -1:
            options = _normalize_options(body[closing + 1 :])
            body = body[: closing + 1]

    body = re.sub(r"\s+", " ", body).strip().rstrip(",")
    body = re.sub(r",\s*\)", ")", body)
    body = re.sub(r"\(\s+", "(", body)
    body = re.sub(r"\s+\)", ")", body)
    body = re.sub(r"\s+,", ",", body)
    body = re.sub(r",\s+", ", ", body)
    if body.lstrip().upper().startswith("CREATE TABLE"):
        head = _CREATE_TABLE_HEAD.match(body)
        if head is None:
            raise AssertionError(f"CREATE TABLE 读不出表名：{body[:120]!r}")
        # 先按「ADD COLUMN 只能追加」调整列位置，再排序约束：顺序与两侧是否一致
        # 都由同一个 `_AlterFold` 决定，不能只折一侧
        if fold is not None:
            body = _fold_columns(body, head.group(1), fold)
        body = _normalize_constraint_order(body)
    return f"{body} USING {options}" if options else body


def _statements(raw: Sequence[str], fold: _Fold | None = None) -> list[str]:
    return sorted(item for item in (_normalize(chunk, fold) for chunk in raw) if item)


def _migration_statements(migration_ddl: Sequence[str], fold: _AlterFold) -> list[str]:
    """迁移流里含 alembic 自己的版本表与 INSERT/UPDATE，与被检对象无关。

    列级与唯一约束的 ALTER 已被折叠进 CREATE TABLE，不再作为独立语句出现
    （否则两侧数量必然不等）；被 `DROP TABLE` 撤掉的那张表整条通路也不出现
    （0006 起，**只有迁移侧**——模型侧仍只拿自己声明的那批表去比）。
    """
    stripped = [chunk for chunk in migration_ddl if "alembic_version" not in chunk]
    visible = [
        item
        for item in _clean_statements(stripped)
        if not fold.folds_away(item) and not fold.hides(item)
    ]
    return _statements(visible, fold.for_migration)


def _model_statements(model_ddl: Sequence[str], fold: _AlterFold) -> list[str]:
    return _statements(model_ddl, fold.for_model)


@pytest.fixture(scope="module")
def fold(migration_ddl: list[str]) -> _AlterFold:
    """迁移流里的 ALTER（列 + 唯一约束）。

    列位置两侧都靠它对齐，只喂一侧会把比对推向假绿；约束那一维**只喂迁移侧**，
    理由见 `_AlterFold` 的 docstring。
    """
    return _AlterFold.from_migration(migration_ddl)


def test_no_table_is_left_out_of_the_migration(
    model_ddl: list[str], migration_ddl: list[str], fold: _AlterFold
) -> None:
    """漏表时两条流的**数量**先对不上，报错也比「少建了一张表」好读。"""
    model_side = _model_statements(model_ddl, fold)
    migration_side = _migration_statements(migration_ddl, fold)

    assert len(model_side) == len(migration_side)
    assert len(model_side) >= len(Base.metadata.tables)  # 每表至少一条 CREATE TABLE


def test_migration_ddl_is_equivalent_to_model_ddl(
    model_ddl: list[str], migration_ddl: list[str], fold: _AlterFold
) -> None:
    """核心断言：迁移建出来的结构，与模型声明的结构逐语句一致。"""
    model_side = _model_statements(model_ddl, fold)
    migration_side = _migration_statements(migration_ddl, fold)

    missing = [item for item in model_side if item not in migration_side]
    extra = [item for item in migration_side if item not in model_side]
    # 一次只报第一条，并把两边同表语句并排给出，便于定位是哪一列跑偏
    if missing or extra:
        sample = (missing or extra)[0][:400]
        raise AssertionError(
            f"迁移与模型不一致（缺 {len(missing)} 条 / 多 {len(extra)} 条），示例：{sample}"
        )
    assert migration_side == model_side


#: 折叠器自测用的最小语句。真实两侧太长，测「折叠这一维」只需要一张两列的表
_WIDGET_CREATE = "CREATE TABLE widget (id INTEGER NOT NULL) ENGINE=InnoDB"
#: note 刻意摆在**首位**：`ADD COLUMN` 在 MySQL 上只能追加到末尾，位置就是被放宽的那一维
_WIDGET_MODEL = "CREATE TABLE widget (note VARCHAR(64) NOT NULL, id INTEGER NOT NULL) ENGINE=InnoDB"
_DROP_NOTE = "ALTER TABLE widget DROP COLUMN note"

#: 0003 的形状：建表时唯一键是全库的，随后 drop + add 收窄到租户内
_WIDGET_UNIQUE_CREATE = (
    "CREATE TABLE widget (id INTEGER NOT NULL, tenant_id BIGINT NOT NULL, "
    "dedupe_key VARCHAR(128), CONSTRAINT uq_widget_dedupe UNIQUE (dedupe_key)) ENGINE=InnoDB"
)
#: 模型侧的终态：内联的是复合唯一，旧名字已经不存在
_WIDGET_MODEL_UNIQUE = (
    "CREATE TABLE widget (id INTEGER NOT NULL, tenant_id BIGINT NOT NULL, "
    "dedupe_key VARCHAR(128), "
    "CONSTRAINT uq_widget_tenant_dedupe UNIQUE (tenant_id, dedupe_key)) ENGINE=InnoDB"
)
#: 两条真渲染出来的形状（MySQL 方言下 drop_constraint(type_='unique') 就是 DROP INDEX）
_DROP_WIDGET_UNIQUE = "ALTER TABLE widget DROP INDEX uq_widget_dedupe"
_ADD_WIDGET_UNIQUE = (
    "ALTER TABLE widget ADD CONSTRAINT uq_widget_tenant_dedupe UNIQUE (tenant_id, dedupe_key)"
)


def _widget_alongside(
    model: str, *alters: str, create: str = _WIDGET_CREATE
) -> tuple[list[str], list[str]]:
    """把若干条 ALTER 折进迁移侧，返回 (模型侧, 迁移侧) 的已归一语句列表。"""
    fold = _AlterFold.from_migration([create, *alters])
    return _model_statements([model], fold), _migration_statements([create, *alters], fold)


def test_folding_relaxes_only_the_column_position() -> None:
    """ALTER 加的列在模型里排在**首位**也要对得上：被放宽的只有位置。

    这条是折叠器的正例。没有它，「根本不折」的实现（变异试验过）也能让下面那条 drift
    用例通过——因为它只断言「不等」。
    """
    model_side, migration_side = _widget_alongside(
        _WIDGET_MODEL, "ALTER TABLE widget ADD COLUMN note VARCHAR(64) NOT NULL"
    )
    assert model_side == migration_side
    assert len(model_side) == 1  # ALTER 已折进 CREATE TABLE，不再是独立语句


def test_folding_does_not_hide_a_column_spec_drift() -> None:
    """列宽跑偏（模型 64 vs 迁移 99）必须仍然红。折叠时若拿迁移文本替换模型条目就会放过它。"""
    model_side, migration_side = _widget_alongside(
        _WIDGET_MODEL, "ALTER TABLE widget ADD COLUMN note VARCHAR(99) NOT NULL"
    )
    assert model_side != migration_side


def test_folding_applies_to_dropped_columns_too() -> None:
    """`DROP COLUMN` 的净效果是那一列在 head 之后不存在，**且只折迁移侧**（0006 起的形状）。

    正例：模型也撤掉了那一列，两侧仍然逐字符相等。没有它，「根本不折」的实现（变异试验过）
    也能让下面那条 drift 用例通过——那条只断言「不等」。
    """
    model_side, migration_side = _widget_alongside(_WIDGET_CREATE, _DROP_NOTE)
    assert model_side == migration_side
    assert len(model_side) == 1
    assert "note" not in model_side[0]


def test_folding_does_not_hide_a_dropped_column_the_model_still_declares() -> None:
    """迁移 `DROP COLUMN` 而模型仍声明那一列，**必须红**——这是「删 schema 不删代码」。

    2026-12-15 步 A'-2 之前本文件是绿的：`_relocate` 两侧共用一个 `cut`，于是被迁移撤掉的列
    也从**模型侧**的 CREATE TABLE 里被摘走，两侧同时缺失即假绿。这与约束那一维的既有 doctrine
    （「模型侧不折，否则『模型漏了某条约束』会让两侧同时消失」）本来就相反，而 0001→0005 从不
    `DROP COLUMN`，`dropped` 恒空，所以它一直空转到 0006 才现形。0006 一撤八列，
    这道闸同时管住「漏删模型里的列」与「漏删迁移里的列」两个方向。
    """
    model_side, migration_side = _widget_alongside(_WIDGET_MODEL, _DROP_NOTE)
    assert model_side != migration_side
    assert "note" in model_side[0]
    assert "note" not in migration_side[0]


#: `DROP TABLE` 自测用的表与索引：撤整表时它建过的每条语句都得跟着消失
_WIDGET_TWO_COLUMNS = "CREATE TABLE widget (id INTEGER NOT NULL, note VARCHAR(64) NOT NULL)"
_WIDGET_INDEX = "CREATE INDEX ix_widget_note ON widget (note)"
_DROP_WIDGET = "DROP TABLE widget"
_GADGET_CREATE = "CREATE TABLE gadget (id INTEGER NOT NULL) ENGINE=InnoDB"


def test_dropping_a_table_takes_its_whole_chain_with_it() -> None:
    """`DROP TABLE` 折成「这张表在 head 之后不存在」：CREATE、索引、后续 ALTER 与那条 DROP 全摘。

    只折那条 DROP 而留下 CREATE，比对会红在「迁移多三条语句」；只折 CREATE 而留下
    `CREATE INDEX` 同理。模型侧不折任何东西——它压根没有这张表的语句。
    """
    stream = [
        _WIDGET_TWO_COLUMNS,
        _WIDGET_INDEX,
        "ALTER TABLE widget DROP COLUMN note",
        _DROP_WIDGET,
    ]
    fold = _AlterFold.from_migration(stream)

    assert fold.dropped_tables == frozenset({"widget"})
    assert _migration_statements(stream, fold) == []
    assert _model_statements([], fold) == []


def test_dropping_a_table_hides_only_that_table() -> None:
    """摘的是**那一张表**的语句，不是「DROP TABLE 之后的全部语句」。"""
    stream = [_WIDGET_TWO_COLUMNS, _GADGET_CREATE, _DROP_WIDGET]
    fold = _AlterFold.from_migration(stream)

    migration_side = _migration_statements(stream, fold)
    assert len(migration_side) == 1
    assert migration_side[0].startswith("CREATE TABLE gadget")


def test_a_dropped_table_the_model_still_declares_is_not_hidden() -> None:
    """迁移撤掉整表而模型仍声明它，必须红——表级与列级同一条不对称。"""
    stream = [_WIDGET_TWO_COLUMNS, _DROP_WIDGET]
    fold = _AlterFold.from_migration(stream)

    assert _model_statements([_WIDGET_TWO_COLUMNS], fold) != _migration_statements(stream, fold)


def test_dropping_a_table_that_was_never_built_fails_instead_of_guessing() -> None:
    """与 `DROP INDEX` 那条守卫同一条 doctrine：不知道在删什么就报错，不静默吃掉。"""
    with pytest.raises(AssertionError, match="从未在本流里建出来"):
        _AlterFold.from_migration([_DROP_WIDGET])


def test_a_table_rebuilt_after_it_is_dropped_fails_instead_of_guessing() -> None:
    """「先撤再建同名表」是重建而不是删除：折了就把重建那张表的形状一起洗掉了。"""
    with pytest.raises(AssertionError, match="这是重建而不是删除"):
        _AlterFold.from_migration([_WIDGET_TWO_COLUMNS, _DROP_WIDGET, _WIDGET_TWO_COLUMNS])


def test_folding_a_unique_constraint_only_changes_the_statement_shape() -> None:
    """drop + add 两条独立 ALTER 必须折回模型那条内联列表项（0003 逐字就是这个形状）。

    两侧等值且**只剩一条语句**：折叠若只认列不认约束，这里会红在「迁移多两条语句」上，
    而不是让人去猜为什么数量对不上。

    三种变异在**真实两侧**上验过会红（2026-12-08，82 条语句的基线）：把迁移里的
    `UNIQUE (tenant_id, dedupe_key)` 写窄成 `(dedupe_key)` → 2 条不等；漏掉 ADD → 1 条；
    漏掉 DROP → 1 条（旧约束留在列表里，数量不变，所以只看数量对不上是查不出这一种的）。
    """
    model_side, migration_side = _widget_alongside(
        _WIDGET_MODEL_UNIQUE, _DROP_WIDGET_UNIQUE, _ADD_WIDGET_UNIQUE, create=_WIDGET_UNIQUE_CREATE
    )
    assert model_side == migration_side
    assert len(model_side) == 1
    # 旧名字整体消失（不是 `uq_widget_tenant_dedupe` 的子串），新名字来自迁移侧的 ALTER
    assert "uq_widget_dedupe" not in migration_side[0]


def test_folding_does_not_hide_a_unique_constraint_drift() -> None:
    """迁移加回的是 `(dedupe_key)`、模型声明 `(tenant_id, dedupe_key)`，必须仍然红。

    折叠剥掉的只有 `ALTER TABLE widget ADD ` 前缀，列清单逐字符保留。这一条钉的就是本轮
    最不想被洗掉的差异：把租户口径写丢，门禁却照样绿。
    """
    model_side, migration_side = _widget_alongside(
        _WIDGET_MODEL_UNIQUE,
        _DROP_WIDGET_UNIQUE,
        "ALTER TABLE widget ADD CONSTRAINT uq_widget_tenant_dedupe UNIQUE (dedupe_key)",
        create=_WIDGET_UNIQUE_CREATE,
    )
    assert model_side != migration_side


def test_dropping_a_constraint_actually_erases_it() -> None:
    """先加后撤同一个名字，折叠后那条约束**不该**还留在迁移侧的列表里。

    上一条钉的是「加回来了」，这条钉的是「摘掉了」：只折 ADD 不折 DROP 会让迁移侧比模型
    多一条内联约束。模型侧不折约束正是为了不出现「两侧同时缺失」那种假绿。
    """
    bare = (
        "CREATE TABLE widget (id INTEGER NOT NULL, tenant_id BIGINT NOT NULL, "
        "dedupe_key VARCHAR(128)) ENGINE=InnoDB"
    )
    name = "uq_widget_key"
    model_side, migration_side = _widget_alongside(
        bare,
        f"ALTER TABLE widget ADD CONSTRAINT {name} UNIQUE (tenant_id, dedupe_key)",
        f"ALTER TABLE widget DROP INDEX {name}",
        create=bare,
    )
    assert model_side == migration_side
    assert "dedupe_key" in migration_side[0]  # 列还在，撤掉的只是索引
    assert "CONSTRAINT" not in migration_side[0]


def test_add_constraint_is_left_as_a_standalone_statement() -> None:
    """环形外键那类 ALTER **不折**：两侧各有一条独立语句，折了反而会让两侧同时缺失。"""
    statement = (
        "ALTER TABLE document ADD CONSTRAINT fk_document_current_version "
        "FOREIGN KEY (current_version_id) REFERENCES document_version (id)"
    )
    fold = _AlterFold.from_migration([_WIDGET_CREATE, statement])

    assert fold.added == {}
    assert not fold.folds_away(statement)
    assert statement in _migration_statements([_WIDGET_CREATE, statement], fold)


def test_an_unreadable_column_alter_fails_instead_of_guessing() -> None:
    """认不出的 ALTER 形状一律报错。放过它等于让下一次真漂移以「多一条语句」的形式红。

    `MODIFY` 从 0005 起是**认识**的形状（见 `_replay_modifications`），这里换成 `CHANGE`：
    MySQL 的 `CHANGE` 同时改列名，按「原地替换定义」折会把一次重命名洗成两侧各自成立——
    模型侧那列还叫 `note`，迁移侧改叫 `remark`，折叠后两侧都对不上也都不报错。
    """
    for alter in (
        "ALTER TABLE widget CHANGE COLUMN note remark VARCHAR(99) NOT NULL",
        "ALTER TABLE widget ADD INDEX ix_widget_note (note)",
        "ALTER TABLE widget RENAME TO gadget",
        "ALTER TABLE widget ALTER COLUMN note SET DEFAULT 'x'",
    ):
        with pytest.raises(AssertionError, match="未识别的 ALTER TABLE 形状"):
            _AlterFold.from_migration([_WIDGET_CREATE, alter])


#: 0005 的形状：建表时 `status` 只有五个值，随后原地改定义加一个
_WIDGET_STATUS_CREATE = (
    "CREATE TABLE widget (id INTEGER NOT NULL, "
    "status ENUM('pending','running','succeeded') NOT NULL) ENGINE=InnoDB"
)
#: 模型侧的终态：同一列，多一个取值，**位置不变**（仍紧跟 id）
_WIDGET_MODEL_STATUS = (
    "CREATE TABLE widget (id INTEGER NOT NULL, "
    "status ENUM('pending','running','succeeded','rejected') NOT NULL) ENGINE=InnoDB"
)
_MODIFY_STATUS = (
    "ALTER TABLE widget MODIFY status ENUM('pending','running','succeeded','rejected') NOT NULL"
)


def test_folding_a_modify_replaces_the_definition_in_place() -> None:
    """改定义的 ALTER 折完必须与模型逐字符相等，且**只剩一条语句**。

    折叠器若把 `MODIFY` 当成独立语句留在两侧（不折），这里会红在「数量对不上」上而不是
    「定义不一致」——报错可读性差，但不会假绿；真正的假绿风险在下一条。
    """
    model_side, migration_side = _widget_alongside(
        _WIDGET_MODEL_STATUS, _MODIFY_STATUS, create=_WIDGET_STATUS_CREATE
    )

    assert model_side == migration_side
    assert len(model_side) == 1
    # 位置那一维没被放宽：`status` 仍紧跟 `id`，不像 ADD COLUMN 那样被挪到列表尾部
    assert model_side[0].index("id INTEGER") < model_side[0].index("status ENUM")


def test_folding_of_modify_does_not_hide_a_spec_drift() -> None:
    """迁移改上去的定义与模型声明不同，必须仍然红（本文件最值钱的一维）。

    三种真实跑偏都落在这条上：ENUM 串少写一个取值、漏掉 `NOT NULL`（MySQL 的 `MODIFY` 是整列
    定义替换，不重述就静默放宽成可空）、注释没重述而模型仍声明着。折法只要有一次把模型侧那条
    也换成 ALTER 文本，这里就恒绿——那才是真的把漂移洗掉。
    """
    drifts = (
        # ENUM 取值集合漏了 rejected：模型说四个，迁移只改到三个
        "ALTER TABLE widget MODIFY status ENUM('pending','running','succeeded') NOT NULL",
        # 可空性跑偏
        "ALTER TABLE widget MODIFY status ENUM('pending','running','succeeded','rejected') NULL",
        # 顺序跑偏：物理上是另一套序号（MySQL 存的是序号，不是字符串）
        "ALTER TABLE widget MODIFY status "
        "ENUM('pending','rejected','running','succeeded') NOT NULL",
    )
    for alter in drifts:
        model_side, migration_side = _widget_alongside(
            _WIDGET_MODEL_STATUS, alter, create=_WIDGET_STATUS_CREATE
        )
        assert model_side != migration_side, f"这一定义漂移被洗掉了：{alter}"


def test_modify_on_an_unknown_column_fails_instead_of_guessing() -> None:
    """MODIFY 指向一列该表根本没有的名字时必须报错，而不是折了个空。

    放过它的形状是「模型把这列改名了、迁移还按旧名 MODIFY」——两侧各说各话，静默吃掉这条
    之后比对反而更整齐（迁移侧少一条语句、模型侧那一列本来就与 ALTER 无关）。
    """
    with pytest.raises(AssertionError, match="该表没有这些列"):
        _widget_alongside(
            _WIDGET_MODEL_STATUS,
            "ALTER TABLE widget MODIFY state ENUM('a','b') NOT NULL",
            create=_WIDGET_STATUS_CREATE,
        )


def test_modify_that_reorders_columns_fails_instead_of_guessing() -> None:
    """`MODIFY … FIRST` 要挪位置，折叠器不接：谁的位置算数不该由它顺手定。

    MySQL 上这一形真的存在（`ALTER TABLE t MODIFY c INT NOT NULL FIRST`），而模型侧的声明序
    是另一回事。折成原地替换会让「迁移把首列换掉了」这种结构改动在两侧都对得上。
    """
    with pytest.raises(AssertionError, match="是要挪列位置"):
        _widget_alongside(
            _WIDGET_MODEL_STATUS,
            "ALTER TABLE widget MODIFY status "
            "ENUM('pending','running','succeeded','rejected') NOT NULL FIRST",
            create=_WIDGET_STATUS_CREATE,
        )


def test_dropping_an_unknown_constraint_fails_instead_of_guessing() -> None:
    """`DROP INDEX` 撤一个该表从未内联过、也没先前加过的名字必须报错。

    这条是折叠器**唯一一处会吃掉语句而不留下对应物**的地方（列的 DROP 有「模型侧也不该再有
    那一列」兜着，约束的 DROP 没有）。静默放过 `DROP INDEX ix_note` 的后果是：迁移真删了
    模型仍声明的索引时两侧同时消失，比对反而更整齐——假绿的方向与「不折」正好相反。
    """
    with pytest.raises(AssertionError, match="既不在 widget 的 CREATE TABLE 里"):
        _AlterFold.from_migration([_WIDGET_CREATE, "ALTER TABLE widget DROP INDEX ix_widget_note"])


def test_a_statement_the_folder_cannot_read_fails_loudly() -> None:
    """DDL 流是按 `;` 切的，列注释里一个 ASCII 分号就会把语句劈成两半。

    后半截必须炸在「认不出开头」上，而不是变成「迁移多一条语句」——后者会把人引向
    一个并不存在的漏建表。
    """
    with pytest.raises(AssertionError, match="认不出这条语句的开头"):
        _clean_statements([" NULL COMMENT 'a;b'"])


def test_chunk_column_order_is_pinned() -> None:
    """折叠放宽了列位置这一维，这里用字面量把模型侧的声明序钉回去。

    不钉的后果：调换 `Chunk` 的列声明顺序、或把两个新列挪到 mixin 列之后，门禁**不会红**，
    而 `upgrade head` 建出来的库里列序与模型不一致，`SELECT *` 与不带列名的 INSERT 会踩坑。
    只有被 ALTER 动过的表需要这条——其余表的列序仍由「两侧逐字符相等」直接约束着。
    """
    assert [column.name for column in Base.metadata.tables["chunk"].columns] == [
        "id",
        "document_id",
        "version_id",
        "ordinal",
        "kind",
        "text",
        "section_path",
        "heading",
        "page_start",
        "page_end",
        "char_count",
        "token_count",
        "embedding_model",
        "text_sha256",
        "is_active",
        "parent_id",
        "chunking_config_sha256",
        "node_indices",
        "created_at",
        "updated_at",
        "tenant_id",
    ]


def test_qa_message_column_order_is_pinned() -> None:
    """`0004` 给 `qa_message` 追加了一列，同 `chunk` 一样要钉声明序。

    折叠器只放宽位置、不放宽定义，所以「把 `degraded_codes` 挪到 `refusal_reason` 之前」这种
    改动在门禁上是**合法的位置变化**（模型侧渲染进 CREATE TABLE 的第 10 列，迁移侧只能是
    `ADD COLUMN` 追加到末尾），不钉就没人发现两边列序分叉。理由与上一条逐字相同。

    0009 让这里第二次改口（加 `request_id`）。**这一列摆在 `latency_ms` 之后是判定**：
    `AnswerOutcome.column_values()` 展开的那一块是「模型这一跳花掉什么」的账（1:1 映射由
    `tests/test_generation_outcome.py` 钉住），而 `request_id` 由调用方给、不在那一块里——
    把它塞进 `is_degraded` 附近会让人以为它也是答案账的一格。
    """
    assert [column.name for column in Base.metadata.tables["qa_message"].columns] == [
        "id",
        "session_id",
        "ordinal",
        "role",
        "content",
        "model",
        "requested_model",
        "is_degraded",
        "refusal_reason",
        "degraded_codes",
        "citations",
        "tokens_input",
        "tokens_output",
        "latency_ms",
        "request_id",
        "created_at",
        "updated_at",
        "tenant_id",
    ]


def test_ingest_job_column_order_is_pinned() -> None:
    """`0005` 原地改了 `status` 的定义（不追加列），位置那一维仍需钉住模型侧声明序。

    与 `chunk` / `qa_message` 那两条不同：那两条被放宽的是「新列只能追加到末尾」，这里被放宽的是
    「`MODIFY` 不改变位置」。折叠器按原地替换处理，所以把 `status` 挪到 `kind` 之前不会红——
    而 MySQL 侧 `upgrade head` 建出来的库里它仍在第 3 列，`SELECT *` 的形状就变了。

    0010 让这里改口（加 `request_id`）。**这一列摆在 `dedupe_key` 之后是判定**：这两列都由调用方给、
    都不参与领取判定，而 `attempts` 往下那一块是「跑起来之后发生了什么」的账。它在迁移后的库里是
    **末列**——声明序与物理序分叉是预期（`rules/migrations-08.md`），位置由折叠器放宽，
    所以这张清单钉的是「模型侧别把它塞进执行账那一块里」，不是库里第几列。
    """
    assert [column.name for column in Base.metadata.tables["ingest_job"].columns] == [
        "id",
        "kind",
        "status",
        "document_id",
        "version_id",
        "payload",
        "dedupe_key",
        "request_id",
        "attempts",
        "max_attempts",
        "run_after",
        "locked_by",
        "locked_at",
        "started_at",
        "finished_at",
        "last_error",
        "created_at",
        "updated_at",
        "tenant_id",
    ]


#: `status ENUM(...)` 的取值列表。DDL 两侧的渲染都带这一串（模型侧 CREATE、迁移侧 CREATE +
#: 0005 的 MODIFY），折叠前取的是**未折的那一份**，所以要按语句定位而不是按整串搜
_STATUS_ENUM = re.compile(r"\bstatus ENUM\(([^)]*)\)")


def _enum_values(
    stream: Sequence[str], *, table: str, column_pattern: re.Pattern[str]
) -> tuple[str, ...]:
    """从一条 CREATE TABLE 语句里读出某列的 ENUM 取值集合（按书写序）。"""
    head = re.compile(rf"\ACREATE TABLE `?{table}`?\b", re.IGNORECASE)
    chunks = [item for item in _clean_statements(stream) if head.match(item)]
    if len(chunks) != 1:
        raise AssertionError(f"{table} 的 CREATE TABLE 命中 {len(chunks)} 条，应当恰好一条")
    match = column_pattern.search(chunks[0])
    if match is None:
        raise AssertionError(f"{table} 的建表语句里读不出 ENUM 取值：{chunks[0][:200]!r}")
    return tuple(value.strip().strip("'") for value in match.group(1).split(","))


def _upgrade_stream(step_to: str) -> list[str]:
    """离线渲染 `upgrade <step_to>` 的 SQL。锚点写死 revision 名，不写 `head:N`。

    理由与 `_downgrade_stream` 同一条（那边是一次实数，不是预备性抽象）：区间随 head 漂，
    历史断言当场不再成立，而红话指向的是夹具而不是判据。
    """
    config = Config()
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        command.upgrade(config, step_to, sql=True)
    return buffer.getvalue().split(";")


@pytest.fixture(scope="module")
def initial_schema_ddl() -> list[str]:
    """只含 `0001_initial` 的 upgrade 流——全族 ENUM 序号契约的锚点。"""
    return _upgrade_stream("0001_initial")


def test_the_0001_enum_declarations_are_the_frozen_baseline(
    initial_schema_ddl: list[str],
) -> None:
    """0001 建出来的每枚 ENUM 列、每个取值序，与 `SCHEMA_0001_ENUMS` **双向**逐字相等。

    双向是这条的全部意义：只查「基线里的列都在」会放过「0001 里新加一列 ENUM」，
    而 0001 正是全族序号契约的锚——锚上多出来的一列不在任何人的射程里，
    下一轮的「不许挪动」就拿一个没人审过的东西当起点。
    改 0001 的任何一串 ENUM 都会红在这里，这是「改初始迁移」唯一的可核对代价：
    已经落过库的序号无法重算，只能逼人显式承认自己动了历史。
    """
    rendered = enum_declarations(initial_schema_ddl)

    missing = sorted(key for key in SCHEMA_0001_ENUMS if key not in rendered)
    extra = sorted(key for key in rendered if key not in SCHEMA_0001_ENUMS)
    moved = sorted(
        (key, SCHEMA_0001_ENUMS[key], rendered[key])
        for key in SCHEMA_0001_ENUMS.keys() & rendered.keys()
        if SCHEMA_0001_ENUMS[key] != rendered[key]
    )
    assert not (missing or extra or moved), (
        f"0001 的 ENUM 史被改写：读不到 {missing}，多出来 {extra}，取值序变了 {moved}。"
        "要么改的是历史（那要新库真跑一次复核），要么该改的是后续 revision 而不是 0001"
    )


def _walk_enum_chain(
    key: EnumKey, steps: Sequence[EnumStep], baseline: EnumValues | None
) -> EnumValues:
    """按流内次序走完一列 ENUM 的改写史，返回终态；任一步挪动存活取值的序号即抛。

    起点是 `baseline`（0001 那一串）。没有基线的列是新列：它的**第一步必须是声明**
    （`declare` / `add`），否则「从一处没有锚的改写开始」会把第一次定义就写错的串读成合法。
    """
    if baseline is None:
        assert steps, f"{key} 出现在集合里却没有任何迁移声明它"
        assert steps[0].kind in ("declare", "add"), (
            f"{key} 在迁移流里第一次出现就不是声明（{steps[0].kind}）："
            "没有初值的改写史无法判序号，这条不猜它原本是什么"
        )
        values = steps[0].values
        rest: Sequence[EnumStep] = steps[1:]
    else:
        values = baseline
        rest = steps

    for index, step in enumerate(rest):
        if step.kind == "drop":
            assert index == len(rest) - 1, f"{key} 被撤掉之后又出现 {len(rest) - 1 - index} 步改写"
            continue
        shift = ordinal_shift(values, step.values)
        assert shift is None, (
            f"{key} 的第 {shift} 号取值从 {values[shift]!r} 变成 {step.values[shift]!r}："
            "MySQL 的 ENUM 落库存序号，这不是重建成本问题，是把库里已有的行静默改写成另一个含义。"
            f"\n  前：{values}"
            f"\n  后：{step.values}"
            "\n  允许的只有两种形状——末尾追加、末尾摘值（互为前缀）"
        )
        values = step.values
    return values


def test_no_enum_column_moves_a_live_value(model_ddl: list[str], migration_ddl: list[str]) -> None:
    """从 0001 到 head，全族 ENUM 都不许让**存活取值**的序号移动，且终态须等于模型声明。

    这条补的是双流比对此前唯一看不见的维度。把一列 ENUM 的取值**同时**挪进模型与迁移，
    两侧仍然逐字符相等、门禁全绿（2026-12-15 第一次量到这个盲区，读数在
    `docs/archive/p7-round1.md.2026-12-15.md` 的读数 A-1）——所以「两侧等价」从来不是
    「两侧都没动过历史」。被归一化掉的那一维正是取值顺序，而同一条 doctrine 在本文件别处
    已经写明：归一化把真差异洗掉，比红得更早更糟。修的是比对本身，不是给每一族各补一条守卫。

    判据是**互为前缀**而不是「只能变长」：末尾追加与末尾摘值都不动存活取值的序号。
    位置才是判据，所以按声明序读成元组而不是集合——`SessionChannel = (web, robot, api)`
    摘掉中间的 `robot` 会把 `api` 从 2 挪成 1，而同族的 `DocumentSource` 摘末尾的 `robot`
    什么都不动，**同族两列答案相反**。

    它顶掉了此前的 `test_status_enum_only_grows_at_the_end`：那条只钉 `ingest_job.status`
    一族，`kind` / `role` / `source` / `platform` 四族没有等价守卫，且「只能变长」的写法
    会把合法的末尾摘值一起拦掉。摘值另一半（库里已有被摘那一档的行 ⇒ 撞 1265）离线看不见，
    仍由 `test_reverting_the_status_enum_lands_back_on_the_0001_definition` 的形状断言
    与 `rules/migrations.md` 记的真库复核管。
    """
    histories = enum_histories(migration_ddl)
    declared_by_model = enum_declarations(model_ddl)

    for key in sorted(set(SCHEMA_0001_ENUMS) | set(histories) | set(declared_by_model)):
        steps = histories.get(key, ())
        terminal = _walk_enum_chain(key, steps, SCHEMA_0001_ENUMS.get(key))
        model_values = declared_by_model.get(key)

        if not steps:
            raise AssertionError(
                f"{key} 在模型侧声明了 {model_values}，整条迁移流里却读不到它的 ENUM 声明"
            )
        if steps[-1].kind == "drop":
            assert model_values is None, f"{key} 的迁移史以撤掉收尾，模型侧却仍声明 {model_values}"
        else:
            assert model_values == terminal, (
                f"{key} 的迁移终态是 {terminal}，模型声明的是 {model_values}："
                "序号链走完了却没落到今天的定义上"
            )


def test_the_prefix_chain_reads_position_not_membership() -> None:
    """量具自测：`ordinal_shift` 认的是**位置**，不是「值还在不在」。

    用最小串而不是真实 DDL（与 `_WIDGET_*` 那批折叠器自测同一口径），要钉的是判据本身——
    把它写成集合包含的话，下面 `insert` 与 `drop_middle` 两发都会绿，
    而这正是读数 A-1 量到的那个失效形状。两发真实列的名字写在注释里，免得后人以为常量是编的。
    """
    session_channel: EnumValues = ("web", "robot", "api")

    append: EnumValues = ("web", "robot", "api", "imap")
    drop_tail: EnumValues = ("web", "robot")  # `DocumentSource` 摘末尾 robot 就是这一形
    drop_middle: EnumValues = ("web", "api")  # `SessionChannel` 摘中间 robot ⇒ api 从 2 挪成 1
    insert_middle: EnumValues = ("web", "bot", "robot", "api")

    assert ordinal_shift(session_channel, append) is None, "末尾追加不该动任何存活序号"
    assert ordinal_shift(session_channel, drop_tail) is None, "末尾摘值不该动任何存活序号"
    assert ordinal_shift(session_channel, drop_middle) == 1, "摘中间值必须红，且红在第 1 号位"
    assert ordinal_shift(session_channel, insert_middle) == 1, "插中间值必须红，且红在第 1 号位"


def _downgrade_stream(step_from: str, step_to: str) -> list[str]:
    """**单步**降级的离线 SQL。区间两端写死 revision 名，不写 `head:N`。

    写 `head:` 的那一版在本仓被实测炸过一次：head 一变，一个区间就会连跑两步，而历史断言里那句
    「回退应当只动某一张表一处」当场不再成立——多出一条没被任何断言点名的 `ALTER TABLE` 是漂移，
    不是噪音，所以「条数恰好一」这一项本身就是用例的意义，不能被区间变宽洗掉。
    结论：**锚点必须逐步点名，一步一次对拍，两侧各钉各的历史定义**，加一个 revision 就补一枚
    以它为起点的夹具。这不是预备性抽象，2026-12-15 那次是实数（当时 head 从 0005 挪到 0006，
    原来那枚 `head:0004` 夹具连跑两步必红，红话指向的是夹具而不是判据）。
    """
    config = Config()
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        command.downgrade(config, f"{step_from}:{step_to}", sql=True)
    return buffer.getvalue().split(";")


@pytest.fixture(scope="module")
def status_downgrade_ddl() -> list[str]:
    """只含 `0005` 的 downgrade（0005 → 0004）。"""
    return _downgrade_stream("0005_job_rejected_status", "0004_qa_degraded_codes")


def test_reverting_the_status_enum_lands_back_on_the_0001_definition(
    migration_ddl: list[str], status_downgrade_ddl: list[str]
) -> None:
    """downgrade 必须把定义改回 **0001 建出来的那一版**，逐字符而不是「值差不多」。

    0005 的两端集合都冻结在文件里，`_PREVIOUS_VALUES` 抄错（少一个、顺序换一下）在 upgrade 侧
    完全看不出来——upgrade 只看 `type_`，而比对拿的是模型的终态。回退侧此前没有任何一条断言
    对着历史 DDL，这条把它接上：降级之后再 upgrade head 应当回到与模型一致的状态，否则「回退
    再前进」会静默丢掉一个取值，而那一行里的 `rejected` 作业会撞 1265 而不是被清楚地说出来。
    """
    statements = [item for item in _clean_statements(status_downgrade_ddl) if "ingest_job" in item]
    assert len(statements) == 1, f"回退 0005 应当只动 ingest_job 一处，实得：{statements}"
    revert = _STATUS_ENUM.search(statements[0])
    assert revert is not None, f"回退语句里读不出 status 的 ENUM：{statements[0][:200]!r}"
    rolled_back = tuple(v.strip().strip("'") for v in revert.group(1).split(","))

    assert rolled_back == _enum_values(
        migration_ddl, table="ingest_job", column_pattern=_STATUS_ENUM
    )
    assert "NOT NULL" in statements[0], "回退时必须重述可空性，否则列被静默放宽"


def test_ring_foreign_key_is_restored_after_create_table(migration_ddl: list[str]) -> None:
    """use_alter 的环形外键必须由迁移显式补回，否则它谁都不出现在生成的 SQL 里。"""
    joined = " ".join(migration_ddl)

    assert "fk_document_current_version" in joined
    assert re.search(
        r"ALTER TABLE\s+`?document`?\s+ADD CONSTRAINT\s+`?fk_document_current_version`?", joined
    )


def test_create_order_respects_foreign_keys(migration_ddl: list[str]) -> None:
    """被引用表必须先建。语句集合相同但顺序错，MySQL 一样建不起来。

    0006 起 `position` 是**净集**：`DROP TABLE` 把那张表从字典里摘出去。否则这条会读成
    「迁移建了 22 张表而模型只声明 21 张」——那正是本步要主张的事（建过又撤掉了），
    而不是漂移。下面的外键环照旧按 `Base.metadata.tables` 逐表索引，
    所以「模型声明的表没被建出来」仍然是 `KeyError` 而不是空转。
    """
    position: dict[str, int] = {}
    for index, chunk in enumerate(migration_ddl):
        if "alembic_version" in chunk:
            continue
        match = re.search(r"CREATE TABLE\s+`?(\w+)`?", chunk)
        if match:
            position[match.group(1)] = index
            continue
        dropped = re.search(r"DROP TABLE\s+`?(\w+)`?", chunk)
        if dropped:
            position.pop(dropped.group(1), None)

    assert len(position) == len(Base.metadata.tables)
    for table in Base.metadata.sorted_tables:
        for foreign_key in table.foreign_keys:
            referenced = foreign_key.column.table.name
            if referenced == table.name or foreign_key.use_alter:
                continue
            assert position[referenced] < position[table.name], (
                f"{table.name} 的外键指向 {referenced}，但后者在它之后创建"
            )


#: 引用字面量的引号两种都要认：0001 是 alembic 模板生成的单引号，
#: 0002 是 ruff format 之后的双引号。只写一种会让后一个 revision 静默读出空集
_QUOTE = r"[\"']"
_CREATE_TABLE = rf"op\.create_table\(\s*{_QUOTE}(\w+){_QUOTE}"
_DROP_TABLE = rf"op\.drop_table\(\s*{_QUOTE}(\w+){_QUOTE}\s*\)"
_ADD_COLUMN = (
    rf"op\.add_column\(\s*{_QUOTE}(\w+){_QUOTE}\s*,\s*"
    rf"sa\.Column\(\s*{_QUOTE}(\w+){_QUOTE}"
)
_DROP_COLUMN = rf"op\.drop_column\(\s*{_QUOTE}(\w+){_QUOTE}\s*,\s*{_QUOTE}(\w+){_QUOTE}"
#: 原地改定义（0005 的 ENUM 末尾追加）。只取 (表, 列)：`type_` 是对象而不是字面量，按文本核对
#: 会把 `sa.Enum(...)` 的换行与引号风格算进去，那是格式而不是语义——语义那一维由上面的
#: 双流比对与 `test_no_enum_column_moves_a_live_value` 负责
_ALTER_COLUMN = rf"op\.alter_column\(\s*{_QUOTE}(\w+){_QUOTE}\s*,\s*{_QUOTE}(\w+){_QUOTE}"
#: 约束级：`create_unique_constraint('name', 'table', [cols])` 与
#: `drop_constraint('name', 'table', type_='unique')`。后者的第三个捕获组是 `type_`，
#: 一是让 `_ops` 的次数核对对 0001 那条 `type_='foreignkey'` 同样成立（漏写 `type_`
#: 的形状会读不出而红在守卫上，而不是静默少一组），二是下面按 kind 过滤时要用它
_ADD_UNIQUE = rf"op\.create_unique_constraint\(\s*{_QUOTE}(\w+){_QUOTE}\s*,\s*{_QUOTE}(\w+){_QUOTE}"
_DROP_CONSTRAINT = (
    rf"op\.drop_constraint\(\s*{_QUOTE}(\w+){_QUOTE}\s*,\s*{_QUOTE}(\w+){_QUOTE}\s*,\s*"
    rf"type_={_QUOTE}(\w+){_QUOTE}"
)


def _revision_pairs() -> dict[str, tuple[str, str]]:
    """每个 revision 文件的 (upgrade 源码, downgrade 源码)。

    点名 `0001_initial.py` 的版本只在「全仓只有一个 revision」时才是完整覆盖；
    加了 0002 之后它不会红，但**不再覆盖新 revision**——「加列忘了在 downgrade 删」
    正好落在盲区，而那正是本轮新写的形状。
    """
    pairs: dict[str, tuple[str, str]] = {}
    for path in sorted((REPO_ROOT / "migrations" / "versions").glob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "def upgrade()" not in source or "def downgrade()" not in source:
            raise AssertionError(f"{path.name} 缺 upgrade() 或 downgrade()，回退侧无从核对")
        upgrade = source.split("def upgrade()", 1)[1].split("def downgrade()", 1)[0]
        pairs[path.stem] = (upgrade, source.split("def downgrade()", 1)[1])
    assert pairs, "migrations/versions/ 下一个 revision 文件都没有"
    return pairs


def _ops(source: str, verb: str, pattern: str) -> set[tuple[str, ...]]:
    """抽取 `op.<verb>(...)` 的目标，并核对**调用次数与命中数相等**。

    次数核对是这条工具函数存在的理由：正则一旦失配就静默返回空集，而「空集 == 空集」
    永远成立——门禁看着全绿，实际什么都没查。引号风格、换行、`op.f()` 包装都能让它失配。
    """
    found = {tuple(match.groups()) for match in re.finditer(pattern, source, re.S)}
    calls = len(re.findall(rf"op\.{verb}\(", source))
    if calls != len(found):
        raise AssertionError(
            f"{calls} 个 op.{verb}() 调用只认出 {len(found)} 组目标，"
            f"正则失配会让「一一对应」的断言静默恒真：{pattern}"
        )
    return found


def test_downgrade_undoes_everything_the_upgrade_creates() -> None:
    """逐 revision 核对结构对称：表级、列级、唯一约束级都要一一对应，环形约束先被摘掉。

    列级与约束级那几组不是表级的重复：0002 只加列、0003 只换唯一键，都不建表，
    表级断言对它们完全空转。两个方向都查（加 ↔ 删、删 ↔ 加）——
    只查一边就测不出「downgrade 多删了一列」或「回退时忘了把旧索引建回来」。
    **0006 起表级也补了反方向**（upgrade `drop_table` ↔ downgrade `create_table`）：在此之前
    表级只有「建 → 删」一支是活的（0001→0005 没有任何 upgrade 侧 `drop_table`），
    「撤一张表而回退建不回来」落在盲区，而那正是本步新写的形状。
    `drop_constraint` 按 `type_='unique'` 过滤，是因为 0001 的环形外键也走同一个 op；
    把外键算进这组断言会让 0001 平白多一条不匹配，而它的正确性由下面 `released` 一段单独钉。
    """
    created_all: set[str] = set()
    ring_checked = 0
    for name, (upgrade, downgrade) in _revision_pairs().items():
        # 表级也**两个方向**查，与下面列级/约束级同形。0006 是本仓第一个 upgrade 侧
        # `drop_table` 的 revision：只查「建 ↔ 删」会让它红在「upgrade 没建而 downgrade 建了」，
        # 那句话读起来像 bug 而它其实是本步的意图（撤掉的表要能原样建回来）。
        created = {table for (table,) in _ops(upgrade, "create_table", _CREATE_TABLE)}
        dropped = {table for (table,) in _ops(downgrade, "drop_table", _DROP_TABLE)}
        assert created == dropped, (
            f"{name}: upgrade 建了 {sorted(created)}，downgrade 删了 {sorted(dropped)}"
        )
        tables_dropped_in_upgrade = {table for (table,) in _ops(upgrade, "drop_table", _DROP_TABLE)}
        tables_re_created_in_downgrade = {
            table for (table,) in _ops(downgrade, "create_table", _CREATE_TABLE)
        }
        assert tables_dropped_in_upgrade == tables_re_created_in_downgrade, (
            f"{name}: upgrade 撤掉的表 {sorted(tables_dropped_in_upgrade)} 与 downgrade 建回的 "
            f"{sorted(tables_re_created_in_downgrade)} 不一致"
        )

        added = _ops(upgrade, "add_column", _ADD_COLUMN)
        removed = _ops(downgrade, "drop_column", _DROP_COLUMN)
        assert added == removed, (
            f"{name}: upgrade 加的列 {sorted(added)} 与 downgrade 删的列 {sorted(removed)} 不一致"
        )
        # 反方向：upgrade 里删过的列，downgrade 必须按原形状加回来
        dropped_in_upgrade = _ops(upgrade, "drop_column", _DROP_COLUMN)
        re_added_in_downgrade = _ops(downgrade, "add_column", _ADD_COLUMN)
        assert dropped_in_upgrade == re_added_in_downgrade, (
            f"{name}: upgrade 删掉的列 {sorted(dropped_in_upgrade)} 与 downgrade 加回的列 "
            f"{sorted(re_added_in_downgrade)} 不一致"
        )

        # 改定义级：0005 是第一个 `op.alter_column`。此前这一组**完全没被查过**——
        # 「改了列定义忘了在回退里改回去」正落在盲区（与 0002 那条「加列忘了删」同族）
        changed = _ops(upgrade, "alter_column", _ALTER_COLUMN)
        reverted = _ops(downgrade, "alter_column", _ALTER_COLUMN)
        assert changed == reverted, (
            f"{name}: upgrade 改了 {sorted(changed)} 的定义，downgrade 改回的是 {sorted(reverted)}"
        )

        # 约束级：0003 换的唯一键就是这个形状。只查列会漏掉「改了约束忘了在 downgrade 改回来」
        added_unique = {
            (name, table)
            for (name, table) in _ops(upgrade, "create_unique_constraint", _ADD_UNIQUE)
        }
        removed_unique = {
            (name, table)
            for (name, table, kind) in _ops(downgrade, "drop_constraint", _DROP_CONSTRAINT)
            if kind == "unique"
        }
        assert added_unique == removed_unique, (
            f"{name}: upgrade 建了唯一约束 {sorted(added_unique)}，"
            f"downgrade 撤了 {sorted(removed_unique)}"
        )
        dropped_in_upgrade = {
            (name, table)
            for (name, table, kind) in _ops(upgrade, "drop_constraint", _DROP_CONSTRAINT)
            if kind == "unique"
        }
        re_added_in_downgrade = {
            (name, table)
            for (name, table) in _ops(downgrade, "create_unique_constraint", _ADD_UNIQUE)
        }
        assert dropped_in_upgrade == re_added_in_downgrade, (
            f"{name}: upgrade 撤掉的唯一约束 {sorted(dropped_in_upgrade)} 与 downgrade 加回的 "
            f"{sorted(re_added_in_downgrade)} 不一致"
        )

        created_all |= created
        # 净效果：0006 建过又撤掉的那张表**不该**留在「模型声明的表全集」里。
        # 不减的话这条会红在「多了一张 external_identity」，而那张表在 head 之后并不存在；
        # 反过来若模型仍声明它，`created_all` 少一个、断言当场红——两个方向都有牙。
        # 变量名带 `tables_` 前缀不是啰嗦：本循环体里 `dropped_in_upgrade` 被复用又重绑了三次
        # （表 / 列 / 唯一约束），写成同名会在这里减掉一批元组而**静默什么也不减**——
        # 集合差集对不上的元素不报错，那条断言于是回到「多了一张表」那侧继续红，
        # 而红话指向的是模型而不是这个赋值（2026-12-15 实踩过一次）。
        created_all -= tables_dropped_in_upgrade
        if "fk_document_current_version" in downgrade:
            released = re.search(
                rf"drop_constraint\(\s*{_QUOTE}fk_document_current_version{_QUOTE}", downgrade
            )
            assert released is not None, f"{name}: downgrade 里没摘环形外键"
            # 判据必须落在**那一行**上：downgrade 里第一条 drop_table 未必是 document_version，
            # 与「第一条」比会放过把约束摘晚了的结构
            target = re.search(rf"op\.drop_table\(\s*{_QUOTE}document_version{_QUOTE}", downgrade)
            assert target is not None, f"{name}: downgrade 里没有删 document_version"
            # 环形约束：先 drop_constraint 再 drop 被引用的表，否则 InnoDB 报 3730
            assert released.start() < target.start(), (
                f"{name}: drop_constraint 必须排在 drop document_version 之前"
            )
            ring_checked += 1

    assert created_all == set(Base.metadata.tables), (
        "建过又没被撤掉的表集合应当等于模型声明的表集合——"
        f"实际 {sorted(created_all)}，模型 {sorted(Base.metadata.tables)}"
    )
    assert ring_checked == 1, (
        "恰好一个 revision 的 downgrade 摘环形外键；0 个意味着回退会在 MySQL 上撞 3730"
    )


def test_downgrade_does_not_drop_indexes_of_dropped_tables() -> None:
    """被 DROP TABLE 连带删除的索引，不要在 downgrade 里显式删——MySQL 会报 1553。

    真实 MySQL 8.4 上第一条就是：
    `Cannot drop index 'ix_ingest_job_version_id': needed in a foreign key constraint`。
    外键列若只有模型声明的那一个索引，它必须先于约束消失是不可行的，索引只能随表一起走。
    """
    for name, (_upgrade, downgrade) in _revision_pairs().items():
        dropped_tables = {table for (table,) in _ops(downgrade, "drop_table", _DROP_TABLE)}
        # 每个 drop_index 调用的第二个字面量才是表名（第一个可能是 op.f('ix_...')），
        # 一张表多个索引会塌成集合里的一项，所以这里不能套 `_ops` 的次数核对
        indexed_tables = {
            quoted[1]
            for call in re.findall(r"op\.drop_index\([^\n]+", downgrade)
            for quoted in [re.findall(rf"{_QUOTE}([^{_QUOTE}]+){_QUOTE}", call)]
            if len(quoted) > 1
        }

        assert not (indexed_tables & dropped_tables), (
            f"{name}: 这些表随后会被 drop_table 连带删掉索引，"
            f"显式 drop_index 在 MySQL 上触发 1553：{sorted(indexed_tables & dropped_tables)}"
        )
