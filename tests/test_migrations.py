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


def _normalize_constraint_order(body: str) -> str:
    """列定义保持原序（影响 SELECT * 的列序），CONSTRAINT 排序后再拼回。

    MySQL 不在意 CREATE TABLE 里约束的书写顺序，而 alembic 与 SQLAlchemy 的顺序
    确实不同（同一批约束，FK 与 UNIQUE 的先后不一致）。不排序会一直红，排了列序
    仍然被检查——两边任何一项缺失、改列、改默认值都会暴露。
    """
    opening = body.index("(")
    closing = body.rindex(")")
    items = _split_top_level(body[opening + 1 : closing])
    columns = [item for item in items if not item.upper().startswith("CONSTRAINT")]
    constraints = sorted(item for item in items if item.upper().startswith("CONSTRAINT"))
    return body[:opening] + "(" + ", ".join(columns + constraints) + ")"


def _normalize(chunk: str) -> str:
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
        body = _normalize_constraint_order(body)
    return f"{body} USING {options}" if options else body


def _statements(raw: list[str]) -> list[str]:
    return sorted(item for item in map(_normalize, raw) if item)


def _migration_statements(migration_ddl: list[str]) -> list[str]:
    """迁移流里含 alembic 自己的版本表与 INSERT/UPDATE，与被检对象无关。"""
    return _statements([chunk for chunk in migration_ddl if "alembic_version" not in chunk])


def test_no_table_is_left_out_of_the_migration(
    model_ddl: list[str], migration_ddl: list[str]
) -> None:
    """漏表时两条流的**数量**先对不上，报错也比「少建了一张表」好读。"""
    model_side = _statements(model_ddl)
    migration_side = _migration_statements(migration_ddl)

    assert len(model_side) == len(migration_side)
    assert len(model_side) >= len(Base.metadata.tables)  # 每表至少一条 CREATE TABLE


def test_migration_ddl_is_equivalent_to_model_ddl(
    model_ddl: list[str], migration_ddl: list[str]
) -> None:
    """核心断言：迁移建出来的结构，与模型声明的结构逐语句一致。"""
    model_side = _statements(model_ddl)
    migration_side = _migration_statements(migration_ddl)

    missing = [item for item in model_side if item not in migration_side]
    extra = [item for item in migration_side if item not in model_side]
    # 一次只报第一条，并把两边同表语句并排给出，便于定位是哪一列跑偏
    if missing or extra:
        sample = (missing or extra)[0][:400]
        raise AssertionError(
            f"迁移与模型不一致（缺 {len(missing)} 条 / 多 {len(extra)} 条），示例：{sample}"
        )
    assert migration_side == model_side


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


def test_downgrade_undoes_everything_the_upgrade_creates(
    migration_ddl: list[str],
) -> None:
    """downgrade 只能做结构校验（无库可跑）：对象一一对应，且环形约束先被摘掉。"""
    revision = REPO_ROOT / "migrations" / "versions" / "0001_initial.py"
    source = revision.read_text(encoding="utf-8")
    upgrade = source.split("def upgrade()", 1)[1].split("def downgrade()", 1)[0]
    downgrade = source.split("def downgrade()", 1)[1]

    created_tables = set(re.findall(r"op\.create_table\(\s*'(\w+)'", upgrade))
    dropped_tables = set(re.findall(r"op\.drop_table\(\s*'(\w+)'\s*\)", downgrade))
    assert created_tables == dropped_tables == set(Base.metadata.tables)

    # 环形约束：先 drop_constraint，再 drop 被引用的 document_version
    assert downgrade.index("drop_constraint('fk_document_current_version'") < downgrade.index(
        "op.drop_table('document_version')"
    )


def test_downgrade_does_not_drop_indexes_of_dropped_tables() -> None:
    """被 DROP TABLE 连带删除的索引，不要在 downgrade 里显式删——MySQL 会报 1553。

    真实 MySQL 8.4 上第一条就是：
    `Cannot drop index 'ix_ingest_job_version_id': needed in a foreign key constraint`。
    外键列若只有模型声明的那一个索引，它必须先于约束消失是不可行的，索引只能随表一起走。
    """
    revision = REPO_ROOT / "migrations" / "versions" / "0001_initial.py"
    source = revision.read_text(encoding="utf-8")
    downgrade = source.split("def downgrade()", 1)[1]

    dropped_tables = set(re.findall(r"op\.drop_table\(\s*'(\w+)'\s*\)", downgrade))
    # 每个 drop_index 调用的第二个字面量才是表名（第一个可能是 op.f('ix_...')）
    indexed_tables = {
        quoted[1]
        for call in re.findall(r"op\.drop_index\([^\n]+", downgrade)
        for quoted in [re.findall(r"'([^']+)'", call)]
        if len(quoted) > 1
    }

    assert not (indexed_tables & dropped_tables), (
        "这些表随后会被 drop_table 连带删掉索引，显式 drop_index 在 MySQL 上触发 1553："
        f"{sorted(indexed_tables & dropped_tables)}"
    )
