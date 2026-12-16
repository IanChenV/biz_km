"""语句形状探针：录下 engine 上**真实发出**的 SQL，供「谁写了哪一列」这一族断言复用。

拆出来的理由与 `acl_materialize_support.py` 同一条：量具的形状本身就是口径，各写一遍下一次改动
必然只改一处。`test_workers_parse.py` 与 `test_workers_chunk.py` 里各有一份内联副本——**没有**回头
改它们：那两份已经在跑、且各自按本跳的语句条数收紧了断言（`find_update` 写死了表名），搬进来要连
带改 40 多条用例的调用点，超出引入 activation 这一族的范围。新用例一律走这里。

为什么断「语句形状」而不是断「 ORM 实体的属性」：规矩 12（不信 rowcount）与规矩 15（读库里现在是
什么）合起来的后果是——**判据必须落在回读上，而回读本身是可以少写一条 WHERE 的**。少带 `tenant_id`
在单租户测试库里完全看不出来（两行都匹配不上别的租户，因为它们根本不存在），只有看编译出的语句才能
发现谓词里没这一列。同理，「激活只写两列」这件事在实体属性上永远成立（ORM 不会替你多写一列），
而「把 `indexed_at` 顺手重述一遍」在属性上读起来一模一样，只在 SET 子句里露出来。

`moved_under_the_write` 一类注入走的是**同一连接、同一事务**：SQLite 的库级写锁给不出「另一连接在
被测代码跑动中提交」的时序，所以注入的是来源而不是时机——这一点与 parse / chunk 那两份的取舍一致，
别把它当成真并发验证（canonical 记在 `.claude/rules/workers.md`）。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session


def update_head(table: str) -> re.Pattern[str]:
    """`UPDATE {table}` 的前缀匹配，**带词边界**。

    裸前缀匹配会把 `UPDATE document_version` 算成 `updates(captured, "document")` 的命中——
    这一族断的是「哪张表的哪一列」，而激活那两条 UPDATE 恰好打在名字有包含关系的两张表上
    （`document` 与 `document_version`）。少这个边界，「指针那条没发」会被读成「发了一条」。
    """
    return re.compile(rf"^UPDATE {re.escape(table.upper())}\b")


@contextmanager
def traced(session: Session) -> Iterator[list[tuple[str, Any]]]:
    """录下 `(语句, 绑定参数)` 序列，按发射序。退出时摘掉监听器，不留全局 hook。"""
    captured: list[tuple[str, Any]] = []
    bound = session.get_bind()

    def _before(
        _conn: Any,
        _cursor: Any,
        statement: str,
        parameters: Any,
        _context: Any,
        _executemany: Any,
    ) -> None:
        captured.append((statement, parameters))

    event.listen(bound, "before_cursor_execute", _before)
    try:
        yield captured
    finally:
        event.remove(bound, "before_cursor_execute", _before)


def writes(captured: list[tuple[str, Any]]) -> list[str]:
    """语句清单里的**写**语句（INSERT / UPDATE / DELETE），按发射序。

    按语句清单钉而不是按「行数没变」钉：后者放过「顺手 UPDATE 一遍 `updated_at`」——
    那是「他真改了」与「他重发了一次」唯一会被折成同形的动作。名册两侧
    （`tests/test_roster_users.py` / `tests/test_roster_memberships.py`）与部门侧共用这一份。
    """
    return [
        statement
        for statement, _params in captured
        if statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
    ]


def statement_heads(captured: list[tuple[str, Any]], prefix: str) -> list[str]:
    """以 `prefix` 开头的语句（空白折成单空格）。

    存在的理由是 `SAVEPOINT sa_savepoint_1` 一类**短语句**：它们没有 WHERE，按 `writes` 的
    口径不算写，但「一条边套一个 savepoint」这件事只有数它们才量得出来。
    """
    folded = [" ".join(statement.split()) for statement, _params in captured]
    return [item for item in folded if item.upper().startswith(prefix.upper())]


def update_setting(statement: str) -> set[str]:
    """SET 子句里被赋值的列名集合。"""
    head = statement.split(" WHERE ", 1)[0]
    _, _, assignments = head.partition(" SET ")
    return {piece.split("=", 1)[0].strip() for piece in assignments.split(",") if piece.strip()}


def where_clause(statement: str) -> str:
    """WHERE 及之后的部分（谓词形状看这里，不看 SET）。"""
    _, sep, tail = statement.partition(" WHERE ")
    return tail if sep else ""


def flat_parameters(parameters: Any) -> list[Any]:
    """绑定参数拍平：编译出来的可能是嵌套元组，也可能是一个 dict。"""
    if isinstance(parameters, dict):
        return [item for value in parameters.values() for item in flat_parameters(value)]
    if isinstance(parameters, (list, tuple)):
        return [item for nested in parameters for item in flat_parameters(nested)]
    return [parameters]


def updates(captured: list[tuple[str, Any]], table: str) -> list[tuple[str, Any]]:
    """发给某张表的全部 UPDATE，按发射序。"""
    head = update_head(table)
    return [item for item in captured if head.match(item[0].lstrip().upper())]


def find_update(captured: list[tuple[str, Any]], table: str, column: str) -> tuple[str, Any] | None:
    """SET 里含某一列的那条 UPDATE；没有则 None。

    不替调用方断「恰好一条」——有的写法（本跳的两条 UPDATE 各占一列）要数条数，有的只想知道是谁
    写的。数条数请显式用 `len(updates(...))`，把断言藏在量具里会让「两条变三条」这种变化读起来
    像量具坏了。
    """
    hits = [item for item in updates(captured, table) if column in update_setting(item[0])]
    return hits[0] if hits else None


def only_update(captured: list[tuple[str, Any]], table: str, column: str) -> tuple[str, Any]:
    """SET 里含 `column` 的那条 UPDATE，且必须**恰好一条**。

    「恰好」写进量具而不是散在每条用例里：这一族断的是「这一列只有一个写者」（handlers.py 口径 6），
    而多出来的那一发往往正是被变异引进来的。
    """
    hits = [item for item in updates(captured, table) if column in update_setting(item[0])]
    assert len(hits) == 1, f"期望恰有一条写 {table}.{column} 的更新，实得 {len(hits)}：{hits}"
    return hits[0]


@contextmanager
def inject_after_update(
    session: Session,
    *,
    table: str,
    after_column: str,
    action: Callable[[Any], None],
) -> Iterator[None]:
    """在**写某一列的那条** UPDATE 落下之后、后续语句之前，插入一个动作。

    `after_column` 必填：一个 handler 常发两条 UPDATE 到同一张表（激活那两条各占一列），注入点必须
    点名跟着哪一条。`action` 收到的是同一个 DBAPI 连接——所以注入跑在被测事务内部，看到的与被测代码
    看到的是同一片现场。监听器只发一次（注入自己那条同形状语句不再触发），退出时摘掉。
    """
    bound = session.get_bind()
    fired = False
    head = update_head(table)

    def _after(
        conn: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: Any,
    ) -> None:
        nonlocal fired
        if fired or not head.match(statement.lstrip().upper()):
            return
        if after_column not in update_setting(statement):
            return
        fired = True
        action(conn)

    event.listen(bound, "after_cursor_execute", _after)
    try:
        yield
    finally:
        event.remove(bound, "after_cursor_execute", _after)


def transaction_verdicts(captured: list[tuple[str, Any]]) -> list[str]:
    """全部事务边界语句（大写）。

    用来钉「handler / 服务层不提交也不回滚」（口径 2）：`session.commit()` 在 SQL 层就是一条
    COMMIT，藏不住。SQLite 方言下 autobegin 发出的 BEGIN 也算边界，所以断言写成「无 COMMIT /
    无 ROLLBACK」而不是「零条边界语句」。
    """
    names = ("COMMIT", "ROLLBACK", "ROLLBACK TO")
    found: list[str] = []
    for statement, _ in captured:
        head = statement.strip().upper().split(None, 1)[0] if statement.strip() else ""
        if head in names:
            found.append(head)
    return found
