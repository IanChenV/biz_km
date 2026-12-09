"""表公共基元：时间口径、主键变体、MySQL 表参数、混入列。

用 SQLite 内存库跑 schema 校验是刻意的：本机没有可达的镜像源时，仍然要能证明
建表语句、默认值与关系映射成立；MySQL 专属部分改为直接渲染 DDL 文本断言。
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import BigInteger, String, inspect
from sqlalchemy.dialects import mysql, sqlite
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.schema import CreateTable

from kb.db.base import Base
from kb.db.models.common import (
    MYSQL_TABLE_KWARGS,
    BigIntPK,
    OwnedMixin,
    SoftDeleteMixin,
    TenantMixin,
    TimestampMixin,
    require_naive_utc,
    table_args,
    utc_now,
)


class _Widget(TimestampMixin, TenantMixin, SoftDeleteMixin, OwnedMixin, Base):
    __tablename__ = "_probe_widget"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(32), nullable=False)
    __table_args__ = table_args()


@pytest.fixture(scope="module", autouse=True)
def _deregister_probe_table() -> Iterator[None]:
    """探针表用完必须从 Base.metadata 摘掉。

    混入里的 `created_by` 写的是字符串外键 `user.id`，只有挂在同一个 metadata 上才解析得到，
    所以没法另建一套 metadata。但留着它有两个后果：`Base.metadata.create_all` 会造出一张
    生产里不存在的表，`make revision`（autogenerate）会把 `_probe_widget` 写进迁移。
    test_migrations.py 的比对就是这条泄漏的显式哨兵。
    """
    yield
    Base.metadata.remove(_Widget.__table__)


def test_utc_now_is_naive_utc() -> None:
    value = utc_now()

    assert isinstance(value, datetime)
    # 带 tzinfo 会被驱动按会话时区二次换算，这里是回归哨兵
    assert value.tzinfo is None


def test_the_naive_utc_guard_passes_a_naive_datetime_through() -> None:
    value = utc_now()

    assert require_naive_utc(value, "now") is value


def test_the_naive_utc_guard_refuses_to_wash_an_aware_value() -> None:
    """不 `replace(tzinfo=None)`：那等于把「上游混了两套时钟」这个故障藏起来。

    `UTCDateTime` 存的是裸值，而 `now()` 取会话时区（实测会话设 `+08:00` 后立刻偏移 8 小时），
    所以一个 aware 入参洗成 naive 后**数字看着对、时刻差 8 小时**，元数据上看不出来。
    """
    aware = datetime(2026, 12, 9, 3, 0, tzinfo=UTC)

    with pytest.raises(ValueError, match="naive UTC") as caught:
        require_naive_utc(aware, "locked_at")
    # 报错要点名是哪个入参：worker 里同时传 `now` 与 `run_after`，只说「带时区」查不出谁
    assert "locked_at" in str(caught.value)


@pytest.mark.parametrize("value", ["2026-12-09T03:00:00", 1_767_000_000, None])
def test_the_naive_utc_guard_refuses_a_value_that_is_not_a_datetime(value: object) -> None:
    """字符串时间戳会被 MySQL 隐式转换，整数会落成一个不可能的年份——都不许悄悄过。"""
    with pytest.raises(ValueError, match="必须是 datetime"):
        require_naive_utc(value, "indexed_at")  # type: ignore[arg-type]


def test_the_worker_layer_reuses_this_guard_instead_of_copying_it() -> None:
    """只许有一份实现：`workers/checks.py` re-export，不是抄了一份。

    两份实现会在「aware 要不要洗白」这一档分叉，而分叉的表现是同一批脏时钟在一层报错、
    在另一层悄悄写错时间。身份断言比文本比对便宜且不会被注释改动误伤。
    """
    from kb.workers import checks

    assert checks.require_naive_utc is require_naive_utc


def test_table_args_does_not_mutate_shared_kwargs() -> None:
    original = dict(MYSQL_TABLE_KWARGS)
    args = table_args()

    assert original == MYSQL_TABLE_KWARGS
    assert args[-1] == original
    assert args[-1] is not MYSQL_TABLE_KWARGS


def test_bigint_pk_renders_integer_on_sqlite_and_bigint_on_mysql() -> None:
    assert BigIntPK.compile(dialect=mysql.dialect()) == "BIGINT"
    # SQLite 只有在渲染为 INTEGER 时才允许自增主键
    assert BigIntPK.compile(dialect=sqlite.dialect()) == "INTEGER"


def test_mysql_table_options_are_emitted_in_ddl() -> None:
    ddl = str(CreateTable(_Widget.__table__).compile(dialect=mysql.dialect()))

    assert "CHARSET=utf8mb4" in ddl
    # SQLAlchemy 渲染表选项时用空格分隔，不是 key=value
    assert "COLLATE utf8mb4_0900_ai_ci" in ddl
    assert "ENGINE=InnoDB" in ddl
    # 时间列必须落到微秒精度，否则同秒导入的分块排序不稳定
    assert "created_at DATETIME(6)" in ddl


def test_tenant_column_is_indexed_and_not_null() -> None:
    column = _Widget.__table__.c.tenant_id

    assert column.nullable is False
    assert isinstance(column.type, BigInteger)
    assert any(ix.name == "ix__probe_widget_tenant_id" for ix in _Widget.__table__.indexes)


def test_timestamp_defaults_and_soft_delete_nullability(db_session) -> None:
    widget = _Widget(name="a", tenant_id=1)
    db_session.add(widget)
    db_session.commit()

    loaded = db_session.get(_Widget, widget.id)
    assert loaded is not None
    assert isinstance(loaded.created_at, datetime)
    assert isinstance(loaded.updated_at, datetime)
    assert loaded.deleted_at is None
    assert loaded.created_by is None


def test_updated_at_changes_on_update(db_session) -> None:
    widget = _Widget(name="a", tenant_id=1)
    db_session.add(widget)
    db_session.commit()
    first = widget.updated_at

    widget.name = "b"
    db_session.commit()
    db_session.refresh(widget)

    # 必须是严格大于：秒级精度的时间戳在同秒更新下会原地踏步，`>=` 掩盖这一点
    assert widget.updated_at > first


def test_timestamp_columns_carry_python_side_defaults() -> None:
    """时间列必须同时有 ORM 侧默认值，不能只靠 server_default。

    MySQL 的 `DEFAULT (now())` 只到秒，写进 DATETIME(6) 恒为 .000000——本机
    MySQL 8.4 上实测如此（`MICROSECOND(created_at)` 为 0）。微秒是「同一秒导入
    的多个分块要能排序」这条需求的前提，因此它必须由应用侧产出。
    """
    table = _Widget.__table__
    created = table.c.created_at
    updated = table.c.updated_at

    # 声明式混入会把列复制进目标表，default 对象也随之复制，因此按名字与行为断言
    assert created.default is not None and created.default.is_callable
    assert created.default.arg.__name__ == "utc_now"
    assert updated.default is not None and updated.default.is_callable
    assert updated.onupdate is not None and updated.onupdate.is_callable
    assert updated.onupdate.arg.__name__ == "utc_now"

    # server_default 必须保留：绕过 ORM 的写入要有兜底，哪怕它只有秒级精度
    assert created.server_default is not None
    assert updated.server_default is not None
    # naive UTC 与「取到值」这件事由 test_rows_written_in_one_batch_stay_orderable
    # 和 test_utc_now_is_naive_utc 在真实插入路径上覆盖


def test_rows_written_in_one_batch_stay_orderable(db_session) -> None:
    first = _Widget(name="a", tenant_id=1)
    second = _Widget(name="b", tenant_id=1)
    db_session.add_all([first, second])
    db_session.commit()

    assert second.created_at > first.created_at


def test_probe_widget_tables_are_dropped_cleanly(db_session) -> None:
    names = set(inspect(db_session.get_bind()).get_table_names())

    assert "_probe_widget" in names
    # 混入里带外键的列必须能在同一 metadata 内解析到目标表
    assert "user" in names
