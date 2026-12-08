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
`_ColumnFold` 把列级 ALTER 折成「`upgrade head` 之后 MySQL 里真实的列顺序」，**只放宽列位置**
这一维——`ADD COLUMN` 不带 `AFTER` 在 MySQL 上只能追加到末尾，位置差异是物理事实不是漂移；
列定义文本仍然两边逐字符相等（模型侧挪的是模型自己那条，不是 ALTER 那条），所以列宽、
可空性、默认值、注释跑偏照旧会红，`test_folding_does_not_hide_a_column_spec_drift` 钉的就是
这件事。被有意放宽的位置那一维由 `test_chunk_column_order_is_pinned` 用字面量钉回去。
折叠器认不出的 ALTER 形状一律 `AssertionError`，与 `_normalize_options` 同一 doctrine：
归一化把真差异洗掉，比红得更早更糟。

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


#: 折叠器认识的 ALTER 形状。`ADD CONSTRAINT` **不折**：0001 的环形外键两侧都是独立语句
#: （模型侧 `use_alter=True` 渲染出一条，迁移侧 `op.create_foreign_key` 渲染出一条），
#: 逐条比对本来就能对上，折进 CREATE TABLE 反而会让两侧同时缺那条独立语句而假绿。
_ALTER_ADD_COLUMN = re.compile(r"\AALTER TABLE `?(\w+)`? ADD COLUMN (.+)\Z", re.IGNORECASE)
_ALTER_DROP_COLUMN = re.compile(r"\AALTER TABLE `?(\w+)`? DROP COLUMN `?(\w+)`?\Z", re.IGNORECASE)
_ALTER_ADD_CONSTRAINT = re.compile(r"\AALTER TABLE `?\w+`? ADD CONSTRAINT\b", re.IGNORECASE)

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


@dataclass(frozen=True)
class _ColumnFold:
    """迁移流里的列级 ALTER，按表归并成「`upgrade head` 跑完之后真实的列顺序」。

    两侧做的是**不同的事**，但都只动位置：
    模型侧把 ALTER 动过的那几条列定义原样挪到列表尾部（MySQL 的 `ADD COLUMN` 只能追加），
    迁移侧把 ALTER 里的列定义文本追加到尾部。模型侧**不替换成 ALTER 的文本**——
    一替换就等于拿迁移当真相源，列宽 / 可空性 / 默认值 / 注释的漂移再也看不见，
    而那正是本门禁最值钱的检出项。

    `added` 与 `dropped` 只在构造期写入，此后只读（frozen 挡不住 dict 内容，靠纪律）。
    """

    #: 表 -> 按迁移顺序追加的 (列名, ALTER 里的列定义文本)
    added: dict[str, tuple[tuple[str, str], ...]]
    #: 表 -> 被 `DROP COLUMN` 拿掉、此后再没加回来的列名
    dropped: dict[str, frozenset[str]]

    @classmethod
    def from_migration(cls, raw: Sequence[str]) -> _ColumnFold:
        order: dict[str, dict[str, str]] = {}
        dropped: dict[str, set[str]] = {}
        for statement in _clean_statements(raw):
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
            if _ALTER_ADD_CONSTRAINT.match(statement):
                continue
            raise AssertionError(f"未识别的 ALTER TABLE 形状，折叠器需要扩展：{statement[:200]!r}")
        return cls(
            {table: tuple(entry.items()) for table, entry in order.items()},
            {table: frozenset(names) for table, names in dropped.items()},
        )

    def folds_away(self, statement: str) -> bool:
        """该语句已被折进 CREATE TABLE，不再作为独立语句参与比对。"""
        return bool(_ALTER_ADD_COLUMN.match(statement) or _ALTER_DROP_COLUMN.match(statement))

    def for_model(self, table: str, items: list[str]) -> list[str]:
        return self._relocate(table, items, specs=False)

    def for_migration(self, table: str, items: list[str]) -> list[str]:
        return self._relocate(table, items, specs=True)

    def _relocate(self, table: str, items: list[str], *, specs: bool) -> list[str]:
        added = self.added.get(table, ())
        cut = frozenset(name for name, _ in added) | self.dropped.get(table, frozenset())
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
    列位置唯一被放宽的地方在 `_fold_columns`（先于此函数执行），理由见 `_ColumnFold`。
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
        # 都由同一个 `_ColumnFold` 决定，不能只折一侧
        if fold is not None:
            body = _fold_columns(body, head.group(1), fold)
        body = _normalize_constraint_order(body)
    return f"{body} USING {options}" if options else body


def _statements(raw: Sequence[str], fold: _Fold | None = None) -> list[str]:
    return sorted(item for item in (_normalize(chunk, fold) for chunk in raw) if item)


def _migration_statements(migration_ddl: Sequence[str], fold: _ColumnFold) -> list[str]:
    """迁移流里含 alembic 自己的版本表与 INSERT/UPDATE，与被检对象无关。

    列级 ALTER 已被折叠进 CREATE TABLE，不再作为独立语句出现（否则两侧数量必然不等）。
    """
    stripped = [chunk for chunk in migration_ddl if "alembic_version" not in chunk]
    visible = [item for item in _clean_statements(stripped) if not fold.folds_away(item)]
    return _statements(visible, fold.for_migration)


def _model_statements(model_ddl: Sequence[str], fold: _ColumnFold) -> list[str]:
    return _statements(model_ddl, fold.for_model)


@pytest.fixture(scope="module")
def fold(migration_ddl: list[str]) -> _ColumnFold:
    """迁移流里的列级 ALTER。两侧都靠它对齐列位置，只喂一侧会把比对推向假绿。"""
    return _ColumnFold.from_migration(migration_ddl)


def test_no_table_is_left_out_of_the_migration(
    model_ddl: list[str], migration_ddl: list[str], fold: _ColumnFold
) -> None:
    """漏表时两条流的**数量**先对不上，报错也比「少建了一张表」好读。"""
    model_side = _model_statements(model_ddl, fold)
    migration_side = _migration_statements(migration_ddl, fold)

    assert len(model_side) == len(migration_side)
    assert len(model_side) >= len(Base.metadata.tables)  # 每表至少一条 CREATE TABLE


def test_migration_ddl_is_equivalent_to_model_ddl(
    model_ddl: list[str], migration_ddl: list[str], fold: _ColumnFold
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


def _widget_alongside(alter: str, model: str) -> tuple[list[str], list[str]]:
    """把一条 ALTER 折进两侧，返回 (模型侧, 迁移侧) 的已归一语句列表。"""
    fold = _ColumnFold.from_migration([_WIDGET_CREATE, alter])
    return _model_statements([model], fold), _migration_statements([_WIDGET_CREATE, alter], fold)


def test_folding_relaxes_only_the_column_position() -> None:
    """ALTER 加的列在模型里排在**首位**也要对得上：被放宽的只有位置。

    这条是折叠器的正例。没有它，「根本不折」的实现（变异试验过）也能让下面那条 drift
    用例通过——因为它只断言「不等」。
    """
    model_side, migration_side = _widget_alongside(
        "ALTER TABLE widget ADD COLUMN note VARCHAR(64) NOT NULL", _WIDGET_MODEL
    )
    assert model_side == migration_side
    assert len(model_side) == 1  # ALTER 已折进 CREATE TABLE，不再是独立语句


def test_folding_does_not_hide_a_column_spec_drift() -> None:
    """列宽跑偏（模型 64 vs 迁移 99）必须仍然红。折叠时若拿迁移文本替换模型条目就会放过它。"""
    model_side, migration_side = _widget_alongside(
        "ALTER TABLE widget ADD COLUMN note VARCHAR(99) NOT NULL", _WIDGET_MODEL
    )
    assert model_side != migration_side


def test_folding_applies_to_dropped_columns_too() -> None:
    """`DROP COLUMN` 之后模型里不该再有那一列（0003 那类「删列」revision 的形状）。"""
    model_side, migration_side = _widget_alongside(_DROP_NOTE, _WIDGET_MODEL)
    assert model_side == migration_side
    assert len(model_side) == 1
    assert "note" not in model_side[0]


def test_add_constraint_is_left_as_a_standalone_statement() -> None:
    """环形外键那类 ALTER **不折**：两侧各有一条独立语句，折了反而会让两侧同时缺失。"""
    statement = (
        "ALTER TABLE document ADD CONSTRAINT fk_document_current_version "
        "FOREIGN KEY (current_version_id) REFERENCES document_version (id)"
    )
    fold = _ColumnFold.from_migration([_WIDGET_CREATE, statement])

    assert fold.added == {}
    assert not fold.folds_away(statement)
    assert statement in _migration_statements([_WIDGET_CREATE, statement], fold)


def test_an_unreadable_column_alter_fails_instead_of_guessing() -> None:
    """认不出的 ALTER 形状一律报错。放过它等于让下一次真漂移以「多一条语句」的形式红。"""
    for alter in (
        "ALTER TABLE widget MODIFY COLUMN note VARCHAR(99) NOT NULL",
        "ALTER TABLE widget ADD INDEX ix_widget_note (note)",
        "ALTER TABLE widget DROP INDEX ix_widget_note",
    ):
        with pytest.raises(AssertionError, match="未识别的 ALTER TABLE 形状"):
            _ColumnFold.from_migration([_WIDGET_CREATE, alter])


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


def test_ring_foreign_key_is_restored_after_create_table(migration_ddl: list[str]) -> None:
    """use_alter 的环形外键必须由迁移显式补回，否则它谁都不出现在生成的 SQL 里。"""
    joined = " ".join(migration_ddl)

    assert "fk_document_current_version" in joined
    assert re.search(
        r"ALTER TABLE\s+`?document`?\s+ADD CONSTRAINT\s+`?fk_document_current_version`?", joined
    )


def test_create_order_respects_foreign_keys(migration_ddl: list[str]) -> None:
    """被引用表必须先建。语句集合相同但顺序错，MySQL 一样建不起来。"""
    position: dict[str, int] = {}
    for index, chunk in enumerate(migration_ddl):
        if "alembic_version" in chunk:
            continue
        match = re.search(r"CREATE TABLE\s+`?(\w+)`?", chunk)
        if match:
            position[match.group(1)] = index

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
    """逐 revision 核对结构对称：表级与列级都要一一对应，环形约束先被摘掉。

    列级那两条不是表级的重复：0002 只加列、不建表，表级断言对它完全空转。
    两个方向都查（加 ↔ 删、删 ↔ 加）——只查一边就测不出「downgrade 多删了一列」。
    """
    created_all: set[str] = set()
    ring_checked = 0
    for name, (upgrade, downgrade) in _revision_pairs().items():
        created = {table for (table,) in _ops(upgrade, "create_table", _CREATE_TABLE)}
        dropped = {table for (table,) in _ops(downgrade, "drop_table", _DROP_TABLE)}
        assert created == dropped, (
            f"{name}: upgrade 建了 {sorted(created)}，downgrade 删了 {sorted(dropped)}"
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

        created_all |= created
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

    assert created_all == set(Base.metadata.tables), "有表没被任何 revision 建出来"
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
