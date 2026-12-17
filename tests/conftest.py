"""测试公共夹具。单元测试不依赖 MySQL / Milvus / 模型服务。"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient

if TYPE_CHECKING:
    from sqlalchemy import Engine


@pytest.fixture
def client() -> Iterator[TestClient]:
    from kb.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


def _index_probe_ready(_settings: Any) -> str:
    """索引替身：恒回「集合存在」。

    它是 `make_db_client` 的默认探针，不是一个测试用的取巧值——`/readyz` 的第二项要探的是
    Milvus，而单元测试**不该**开 Milvus 句柄（Lite 模式下 `open_client` 会 mkdir 并打开一个
    `.db` 文件，把与探针无关的用例耦到索引层上）。真探针的行为住在 `tests/test_health.py`
    里由替身与注入的假客户端分开测。
    """
    from kb.api.health import INDEX_OK

    return INDEX_OK


@pytest.fixture
def make_db_client() -> Callable[..., TestClient]:
    """按给定 engine 造一个客户端：走 `create_app(session_factory=…, index_probe=…)` 这条正式接缝。

    取代此前的 `patch_db`——那个夹具 monkeypatch 的是 `kb.api.health.get_engine`，
    本轮之后 `/readyz` 读的是 `app.state.session_factory`，「换个引擎」已经有了正门，
    不必再从模块内部掏。留着一个绕过接缝的桩件通道，等于让下一个改探针的人绕过接缝。

    索引探针默认是替身。传 `index_probe=None` 才走真默认实现（只给「装配期不碰 open_client」
    那条用例用）。返回的客户端**不进 `with`**：就绪探针不写库，而 engine 由调用方 dispose
    （谁开的谁关）。
    """

    def _apply(
        engine: Engine,
        *,
        index_probe: Any = _index_probe_ready,
        settings: Any = None,
    ) -> TestClient:
        from kb.core.db_sync import build_session_factory
        from kb.main import create_app

        return TestClient(
            create_app(
                settings,
                session_factory=build_session_factory(engine),
                index_probe=index_probe,
            )
        )

    return _apply


@pytest.fixture
def index_probe() -> Callable[[Any], str]:
    """恒「集合存在」的索引探针替身。

    给不走 `make_db_client` 的装配点用（`tests/test_api_docs.py` 的 `live` 自己 `create_app`，
    而它的文档门禁会真打一次 `/readyz`）。缺了它，那条用例会在测试进程里开出 Lite 的
    `.db` 句柄——探针测的是接线，不是索引层。
    """
    return _index_probe_ready


@pytest.fixture(autouse=True)
def _return_roster_support_engines() -> Iterator[None]:
    """每发用例结束时交还 `roster_support` 登记但未释放的 SQLite 引擎。

    **为什么是一枚 autouse 而不是各文件的 `finally`**：调用点写在**用体内**而不是挂在夹具上
    （判据 `grep -rn "rs.make_world(" tests/*.py` 现量 148 行，其中一行是本 docstring
    自己要排除的那个字符串——命令抓到写下它的散文，剥掉即 **147 处真调用 / 4 份文件**：
    `test_roster_users` 70、`test_roster_departments` 40、`test_roster_memberships` 36、
    `test_roster_support` 1）。逐点补 `finally` 等于在那三份主消费者的 166 发用例
    （`grep -c '^def test_'`：43 + 43 + 80）周围铺一层与行为无关的 diff。
    登记表（`roster_support._OPEN_ENGINES`）因此把「谁开的」与「谁收的」拆开，
    收的这一头只有一份。

    **import 在函数体内**是刻意的：conftest 在收集期就要加载，而 roster_support 拉的是
    `kb.db.models` 与 `sqlalchemy`——本文件其余重依赖（`kb.main`、`kb.core.db_sync`）
    同样只在夹具体内 import，这里保持一致。**不做 `try/except ImportError` 兜底**：
    兜住就是把「登记表坏了」从一声红换成每发用例静默不回收，正是这笔债要治的那个形状。

    红线：**这里只 dispose，绝不开 `PRAGMA foreign_keys`**。上面 `db_session` 那枚夹具开 FK
    是它自己的世界；`roster_support.make_factory` 的引擎**故意不开**——台账「步 C' 的读数」
    8.1 那一行（甲-1）写明替身级造不出非唯一键违例现场的原因就是「引擎没开 `foreign_keys`
    pragma，所以真炸的只有唯一键那一支」，开了 FK 是把那一批已交付读数换成另一种行为。
    **旧措辞那句「M7/M8 两发变异读数成立的前提」是引错的**：M7 是一发**等价变异**
    （0 failed / 113 passed，钉的是分支不是函数体），M8 反方向才四发红，两发都不是 FK 前提的锚。
    """
    yield

    import roster_support as rs

    rs.dispose_open_engines()


@pytest.fixture
def db_session():  # type: ignore[no-untyped-def]
    """SQLite 内存库上建全量表：本机没有可达镜像源时也能验证 schema、约束与关系。

    MySQL 专属行为（排序规则、DATETIME 精度、生成列）改由 DDL 文本断言覆盖。
    """
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session

    import kb.db.models  # noqa: F401  # 登记全部模型，否则外键表不存在
    from kb.db.base import Base

    engine = create_engine("sqlite://")

    # SQLite 默认不校验外键，必须显式打开，否则「引用不存在的行」这类测试
    # 会在内存库里静默通过，到 MySQL（InnoDB 强制校验）上才炸。
    # recursive_triggers 同理：SQLite 的级联删除靠触发器实现，不开就不向下嵌套，
    # document -> version -> chunk 的三级级联只会删掉一层，测试却照样是绿的。
    @event.listens_for(engine, "connect")
    def _enable_sqlite_fk(dbapi_connection, _record):  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA recursive_triggers=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()
