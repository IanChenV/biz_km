"""ORM 声明基类与命名约束。迁移可预测回滚依赖稳定的约束名。"""

from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """所有表继承此基类。MySQL 8.x 统一 utf8mb4 / utf8mb4_0900_ai_ci，

    join 列的 collation 必须一致，否则索引静默失效（查询不报错但全表扫）。
    """

    metadata = MetaData(
        naming_convention=NAMING_CONVENTION,
        schema=None,
    )
