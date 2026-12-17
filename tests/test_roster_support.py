r"""量具自测：`roster_support` 的引擎登记表，以及两份「没开外键」的前提。

为什么**量具自己也要有测试**：登记表是 2026-12-17 步 E' 为还那笔 warnings 债新加的机制
（`make_factory` 开出引擎却从不交还，台账在册那 192/203 枚 `ResourceWarning` 的产地）。
它一旦被写坏，坏法全是**静默**的：`_OPEN_ENGINES` 漏 append 就没人 dispose（警告回来，
而测试照样绿）；autouse 夹具被人当冗余删掉，警告也回来；把 `dispose()` 换成「清空列表」，
警告同样回来——三种坏法没有一种会红任何用例，只有 warnings 计数会动，而本仓明写
**warnings 是量级不是台账数**（规矩 24：同命令复跑它自己就从 257 漂到 268）。
所以这里钉的是机制，不是那个数。

另外两发是**替散文补上被引用却没量过的前提**：`tests/test_roster_users.py` 与
`tests/test_roster_memberships.py` 各有一发用「本夹具的引擎没开 `foreign_keys` pragma」
解释为什么「非唯一键违例」在替身级没有自然现场。那句话此前只在散文里，且它附的判据
数的是**提到**而不是**执行**（详见那两份 docstring 的 2026-12-17 改口）。
这里改成直接问库：`PRAGMA foreign_keys` 现在回几。

一条红线在最后一发钉住：**登记表只 dispose，绝不开外键**。那句前提的锚在台账「步 C' 的读数」
8.1 那一行（甲-1）：替身级造不出非唯一键违例现场，是因为引擎没开 `foreign_keys` pragma，
所以真炸的只有唯一键那一支；开了 pragma 就把已交付的读数换成另一种行为。
（早先这里写的是「M7 / M8 两发变异读数的成立前提」，**那是引错的**：M7 是一发等价变异
（0 failed / 113 passed，钉的是分支不是函数体），M8 反方向才四发红，两发都不是这条前提的锚。
同一条误引在 `conftest.py` 那份 docstring 里也钉了改口，两处 canonical 指同一行台账。）
"""

from __future__ import annotations

import ast
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

import roster_support as rs

_CONFTEST_SOURCE = Path(__file__).resolve().parent / "conftest.py"


def _fk_flag(session: Session) -> int:
    """当前连接上 SQLite 的外键约束开关。

    问的是**连接**而不是引擎：pragma 是 per-connection 的，`db_session` 与
    `roster_support.make_factory` 的差别正好落在「建连接时有没有插那句 PRAGMA」。
    """
    value = session.execute(text("PRAGMA foreign_keys")).scalar()
    assert value is not None, "PRAGMA 回了 None：连接没建起来，这一发没有量到任何东西"
    return int(value)


# ---------------------------------------------------------------- 登记表本身


def test_make_factory_registers_the_engine_the_factory_binds(tmp_path: Path) -> None:
    """登记的那台**就是**工厂绑上的那台，不是另一枚对象。

    断 `is` 而不是断「两台都能连」：登记错了对象（比如登记了一枚新建的引擎）时
    dispose 会关掉一台没人在用的，而真正泄漏的那台照样留下警告——测试仍然绿。
    """
    before = len(rs._OPEN_ENGINES)
    factory = rs.make_factory(tmp_path, "register")
    try:
        assert len(rs._OPEN_ENGINES) == before + 1
        bound = factory.kw["bind"]
        assert any(bound is engine for engine in rs._OPEN_ENGINES[before:])
    finally:
        rs.dispose_open_engines()


def test_make_world_registers_the_engine_it_seeds(tmp_path: Path) -> None:
    """`make_world` 走的是 `make_factory`，所以它开的库也在册。

    这一发存在是因为**用体内那些 `make_world` 调用**才是泄漏主体，而不是 `make_factory`
    那两处仓外调用（`test_process_bootstrap` / `test_roster_seed`）。枚数与判据只写在
    `tests/conftest.py` 那枚 autouse 夹具的 docstring 一处——同一个数抄第二份就会漂，
    本步已经为此改过一次口。
    """
    before = len(rs._OPEN_ENGINES)
    try:
        rs.make_world(tmp_path, name="world")
        assert len(rs._OPEN_ENGINES) == before + 1
    finally:
        rs.dispose_open_engines()


def test_dispose_open_engines_reports_how_many_it_handed_back(tmp_path: Path) -> None:
    """返回值是**交还了几台**，空表回 0，所以重复调用无害。

    断返回数而不是只断「登记空了」：那枚数是「dispose 真的执行过」的唯一可读证据
    （`Engine.dispose()` 本身不回话）。
    """
    rs.make_factory(tmp_path, "one")
    rs.make_factory(tmp_path, "two")
    rs.make_factory(tmp_path, "three")
    assert len(rs._OPEN_ENGINES) == 3
    assert rs.dispose_open_engines() == 3
    assert rs._OPEN_ENGINES == []


def test_dispose_open_engines_on_an_empty_registry_is_a_no_op() -> None:
    """空表回 0。autouse 夹具每发都要跑一次，绝大多数时候登记本就是空的。"""
    assert rs._OPEN_ENGINES == []
    assert rs.dispose_open_engines() == 0


# ---------------------------------------------------------------- autouse 钩子


def test_a_case_may_leave_the_registry_dirty_for_the_hook_to_drain(tmp_path: Path) -> None:
    """**故意不结清**：开两台就返回，让下一发去验 conftest 那枚钩子真的收过。

    这里不写 `finally: dispose`——写了就测不到钩子。配对的那发按 pytest 的**文件内声明序**
    取空表；「同文件内后发看到前发的残留」这件事在别的档位不成立（跨文件顺序不受控），
    所以这条只在相邻两发之间用，不推广成仓内规则。
    """
    rs.make_factory(tmp_path, "dirty-a")
    rs.make_factory(tmp_path, "dirty-b")
    assert len(rs._OPEN_ENGINES) == 2


def test_the_autouse_hook_drained_the_previous_case() -> None:
    """上一发留下两台，本发进来是 0 —— conftest 的 autouse 钩子在场并且真的执行了。

    这是「把 dispose 换成清空列表」那一种坏法的唯一现场：清空列表会让本发绿，
    但上一发的两台句柄仍在，警告回来（而这里没有任何用例会红）。
    所以另有一发按 AST 钉钩子**调的是哪枚函数**，两发一起才把三种坏法都盖住。
    """
    assert rs._OPEN_ENGINES == []


def test_the_hook_is_declared_autouse_and_names_the_support_module() -> None:
    """按 AST 钉 conftest 里那枚钩子的三个形状：autouse、`yield` 在前、调登记表。

    为什么不只靠上一发的行为对拍：本发**删掉 conftest 里那个夹具**时，只要本文件以外
    没有别的用例先开引擎，上一发就会因为「本来就没人登记」而绿。行为对拍按顺序说话，
    结构对拍按源码说话，缺一半就有静默的缝。
    """
    tree = ast.parse(_CONFTEST_SOURCE.read_text(encoding="utf-8"))
    hook = _find_fixture(tree, "autouse")
    assert hook is not None, "conftest 里没有 autouse 夹具"
    body = [node for node in hook.body if not isinstance(node, ast.Expr)]
    yields = [node for node in ast.walk(hook) if isinstance(node, ast.Yield)]
    assert yields, "那枚 autouse 夹具没有 yield，它不在 teardown 期做任何事"
    calls = [node for node in ast.walk(hook) if isinstance(node, ast.Call)]
    names = [_call_name(node.func) for node in calls]
    assert "rs.dispose_open_engines" in names, f"钩子调的不是登记表：{names}"
    assert body, "钩子体是空的"


def _find_fixture(tree: ast.Module, flag: str) -> ast.FunctionDef | None:
    """找一枚标了 `autouse=True` 的顶层夹具函数。"""
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            for keyword in decorator.keywords:
                if keyword.arg == flag and _literal_true(keyword.value):
                    return node
    return None


def _literal_true(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _call_name(node: ast.expr) -> str:
    """把 `rs.dispose_open_engines()` 这类被调用表达式还原成点号串，别的形状原样回一个标记。"""
    parts: list[str] = []
    cursor: ast.expr = node
    while isinstance(cursor, ast.Attribute):
        parts.append(cursor.attr)
        cursor = cursor.value
    if isinstance(cursor, ast.Name):
        parts.append(cursor.id)
    return ".".join(reversed(parts)) if parts else type(node).__name__


# ---------------------------------------------------------------- 两条外键前提


def test_roster_support_engines_do_not_enforce_sqlite_foreign_keys(
    tmp_path: Path,
) -> None:
    """`make_factory` 的引擎回 **0**：外键在替身级不生效。

    这是 `test_roster_users.py` 与 `test_roster_memberships.py` 各那一发的前提本体
    （此前只在散文里，判据还数错了对象）。它同时也是红线：登记表只负责交还，
    **没有谁在 dispose 前后插 pragma**——否则这两发会一起翻。
    """
    factory = rs.make_factory(tmp_path, "pragma")
    try:
        with factory() as session:
            assert _fk_flag(session) == 0
    finally:
        rs.dispose_open_engines()


def test_the_conftest_db_session_engine_does_enforce_sqlite_foreign_keys(
    db_session: Session,
) -> None:
    """`conftest.py:db_session` 回 **1**。两发并排，才把「夹具的形状」与「仓的形状」分开。

    上一版这里想说的是「本仓另有十份测试文件开了它」——那个数没有判据命令，
    也没有区分「提到 PRAGMA」与「执行 PRAGMA」（11 份命中里真执行的只有 7 份，
    且这两个数在任何人把判据抄进散文之后都会变，所以本文件不写它们）。
    """
    assert _fk_flag(db_session) == 1


# ---------------------------------------------------------------- 交还之后


def test_a_disposed_factory_still_opens_a_fresh_connection(tmp_path: Path) -> None:
    """dispose **不毁掉工厂**：它交还的是连接池，之后再连会重开一台。

    记这一发是为了「dispose 之后若某发用例红，那是它一直在偷偷用已释放的引擎」那句在册
    暴露面的**反面**：真的偷偷用已释放引擎时并不会炸，SQLite 会静默重开。
    所以那族暴露面不能靠 `dispose` 的副作用测出来，只能靠「用例结束时登记表是空的」这条
    结构断言（上面那发）兜住。
    """
    factory = rs.make_factory(tmp_path, "after")
    first = rs.dispose_open_engines()
    assert first == 1
    with factory() as session:
        assert session.execute(text("SELECT 1")).scalar() == 1


def test_the_public_surface_names_the_drain_but_not_the_registry() -> None:
    """`__all__` 收 `dispose_open_engines`，**不收** `_OPEN_ENGINES`。

    两半各自会坏：漏了前者，下一个按 `__all__` 找出口的人会在用例里自己 `dispose()` 引擎，
    回到逐点手写；漏了后者（把登记表本身公开），就会有人往那枚 list 里 append
    一枚**不是本模块开的**引擎——那时 `dispose_open_engines()` 交还的是别人的句柄，
    红话会落在无关文件里。所以这里是一枚正断言加一枚反断言，而不是只数列表长度。
    """
    assert "dispose_open_engines" in rs.__all__
    assert "_OPEN_ENGINES" not in rs.__all__
