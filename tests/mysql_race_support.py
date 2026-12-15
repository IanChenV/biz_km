"""真 MySQL 并发用例共用的量具。

三件东西每份 `*_mysql.py` 并发文件都要重写一遍，而每一件都各有一笔踩过的坑（写在各自 docstring）：

- `pin_lock_wait`：`NullPool` 下 `commit()` 真的关连接，所以 `set session …` 挂在 Session 上活不过
  第一次提交（2026-12-14 首跑实测：本该两秒返回的 1205 等了二十几秒）。
- `SessionBook`：用例末尾的 `close()` 在中途失败时执行不到，未关的 Session 是一条活连接挂着未提交
  事务，下一格的清场会等满锁超时（同一批首跑把 8 格跑成 306 秒）。
- `ThreadCall`：交错需要「B 正卡着」这个状态，而顺序执行里不存在它——但它**必须**先 `start()`，
  没 start 就 `join()` 抛的是 `RuntimeError`，读数整段丢失而红话指向量具。

**`tests/test_ingest_hop_race_mysql.py` 用的是它自己那一份同名量具**（2026-12-14 那八格已在真库
跑绿并落账）。不把那份折进来：折一次要重跑八格换一点整洁，而本轮的预算是给未量的读数。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from kb.core.config import Settings


def mysql8_engine(*, lock_wait_seconds: int, statement: str) -> Engine:
    """按 `Settings` 建一条 `NullPool` 引擎，并钉好锁超时。

    「一个 Session 一条物理连接」在这里是事实而不是假设——不钉住它，`Session` 之间会复用连接，
    两个"持有者"其实是同一条会话，锁语义整个失效。

    `statement` 是版本探针之外唯一在建引擎时执行的语句，收进来是为了让「设什么变量」留在调用方
    （各文件的超时值不同），而「怎么设」只有一处。
    """
    settings = Settings()
    if not settings.mysql_password:
        pytest.skip("mysql_password 未配置，跳过真库复核")
    eng = create_engine(settings.mysql_sync_dsn, poolclass=NullPool, future=True)
    with eng.connect() as probe:
        version = probe.execute(text("select @@version")).scalar()
    if not isinstance(version, str) or not version.startswith("8."):
        pytest.skip(f"DSN 指向的不是 MySQL 8.x（{version!r}），这批文件只审 8.4 的形状")
        return eng

    def _on_connect(dbapi_conn: Any, _record: Any) -> None:
        with dbapi_conn.cursor() as cursor:
            cursor.execute(statement.format(seconds=lock_wait_seconds))

    event.listens_for(eng, "connect")(_on_connect)
    return eng


class SessionBook:
    """登记本文件开过的每一条 Session，teardown 统一收尾。

    刻意不写成 context manager：并发用例的持有者**要跨用例体的中段活着**（`with` 一退出锁就放了），
    而失败路径上的收尾又必须发生。两件事凑在一起就是「登记 + 统一 close」。
    """

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._open: list[Session] = []

    def make(self) -> Session:
        session = Session(self._engine)
        self._open.append(session)
        return session

    def forget(self, session: Session) -> None:
        """用完即关且从台账摘掉（读探针用：它不参与任何锁的持有）。"""
        session.close()
        if session in self._open:
            self._open.remove(session)

    def close_all(self) -> None:
        for session in reversed(self._open):
            session.close()
        self._open.clear()


class ThreadCall:
    """把一次调用挪进另一条线程，主线程得以在它「正卡着」的时候做别的事。

    `finish()` 回 `(耗时, 异常, 返回值)`——异常**不重抛**：并发用例里对面那条线程的失败形状
    本身就是读数（1205 还是 1062 是两个结论），重抛会让主线程的断言跑不到。
    """

    def __init__(self, action: Callable[[], Any], *, name: str = "race") -> None:
        self._action = action
        self._name = name
        self._elapsed = 0.0
        self._error: BaseException | None = None
        self._value: Any = None
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)

    def _run(self) -> None:
        started = time.monotonic()
        try:
            self._value = self._action()
        except BaseException as exc:
            # 线程里没有人接得住，兜住交回主线程判定；重抛会让主线程的断言跑不到
            self._error = exc
        finally:
            self._elapsed = time.monotonic() - started

    def start(self) -> ThreadCall:
        self._thread.start()
        return self

    @property
    def alive(self) -> bool:
        """它此刻还卡着吗——**事前**读数，与 `finish()` 那条「事后不许还活着」的断言是一对。

        竞态用例要判的是「对面发出了但没返回」，这只有在它卡着的当口才读得到；`finish()` 的
        join 断言只证「它最终回来了」，两件事互不替代（2026-12-15 步 AE 第一次用到前者）。
        """
        return self._thread.is_alive()

    def start_and_wait(self) -> ThreadCall:
        """不需要在它卡着的时候插手的格子用这条。"""
        return self.start().finish()

    def finish(self, *, timeout: float = 30.0) -> ThreadCall:
        self._thread.join(timeout)
        assert not self._thread.is_alive(), (
            f"{self._name} 在 {timeout}s 后仍活着：它等的是锁超时以外的东西，读数不可信"
        )
        return self

    @property
    def elapsed(self) -> float:
        return self._elapsed

    @property
    def error(self) -> BaseException | None:
        return self._error

    @property
    def value(self) -> Any:
        return self._value
