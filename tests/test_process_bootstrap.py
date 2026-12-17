r"""冷启动引导入口 `python -m kb.processes.bootstrap`：旗标、退出码、口令的三面不外泄。

与 `tests/test_roster_seed.py` 的分工是**分层**：那一份管库里落下什么行，这一份管
「一次运维动作的接口形状」。混起来写的下场是断言靠 stdout 读库，而库的形状改了断言不红。

四条只在这里成立的口径，各配一族用例：

1. **口令不进 argv**，也不进任何一条会被 `ps` 与 shell 历史留下的串。唯一的机器钉法是
   `--password` 这一旗标**不存在**（`SystemExit` + `unrecognized arguments`）——
   「我们不用它」在测试里长不出形状。tty 缝是 `main` 的 keyword-only 参数
   `password_reader`（吃提示语），默认值本身是承重事实：包着 `getpass.getpass` 的
   `_read_password_from_tty`。有人把它换成会回显的 `input()` 时，默认值身份那一发与
   「壳体内只调 getpass、没调 input」那条 AST 各红一次——**两发都要**：只钉身份
   挡不住壳里换实现。壳多出来的那一层（把 `GetPassWarning` 提成异常）来自
   2026-12-17 的一发手工核对，读数写在 `bootstrap.py` 模块头第一条。
2. **三枚退出码各有归属且互不顶替**（规矩 10）：0 引导完成 / 1 判据拒
   （口令两次不一致、太短、同名者不是超管、租户被停用、提交后回读缺行）/
   2 跑不起来（配置坏、读不到口令、连不上库）。三发各打到一枚码，
   且**「零写入」与「引擎没建」在两族之间是不同的断言**：1 那一族已经连上了库，
   2 那一族没有——把两族合成一枚码就看不出该去查库还是该改命令。
3. **次序是旗标 → 配置 → 口令 → 连接 → 写**。它挡的形状很具体：
   配错数据库的人不该先被问一遍口令（然后白打两次字），
   而口令打错的人不该已经跟库发生过关系。各发用例断的是**没发生的那一半**
   （`reader` 调用次数、`build_sync_engine` 调用次数），断发生的那一半谁都绿。
4. **提交后回读判定**（规矩 12 不信 flush，也不信「自己刚写的内存值」）。
   那一发用假回执打：把服务层返回的 id 换成一个不存在的号，入口必须退 1 并点名是哪张表，
   而不是回 0 让运维拿一个不存在的账号去登录。

替身一律走 `bootstrap.` 模块级名字（与 `tests/test_process_worker.py` 同一套做法）：
`get_settings` / `build_sync_engine` / `build_session_factory` 三样在入口是模块级 import，
就是为了这一层能在**不碰真 MySQL** 的前提下整条跑一遍。库这一侧给的是真文件 SQLite——
引导的四行是 ORM 写，替身化它等于什么都没验。

**这一层撞的两道既有闸**（`tests/test_app.py` 的提交点配额表、
`tests/test_process_worker.py` 的入口层事务闸）住在那两个文件里，本文件只重复一次
「bootstrap.py 恰好一处 commit、零处 rollback」的**文件级**断言：闸红在配额表上，
本文件红在措辞与源码漂移上，两处不同因。
"""

from __future__ import annotations

import ast
import dataclasses
import getpass
import inspect
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import kb
import roster_support as rs
from kb.db.models import Department, DepartmentClosure, Tenant, User
from kb.processes import bootstrap

_WORKER_EXIT_CODES = (bootstrap.EXIT_OK, bootstrap.EXIT_REFUSED, bootstrap.EXIT_UNAVAILABLE)

#: 哨兵口令。**只在用例内部存在**，三条不外泄断言全部拿它当右值：
#: 一旦它出现在 stdout / stderr / 异常文本里，引导就是一次口令泄露。
SENTINEL = "sentinel-horse-battery-staple"

_BASE_ARGV = ("--tenant-slug", "acme", "--username", "root")

_BOOTSTRAP_SOURCE = (Path(kb.__file__).resolve().parent / "processes/bootstrap.py").read_text(
    encoding="utf-8"
)


class _FakeEngine:
    """只有 `dispose` 的引擎替身，并记下它被释放了几次。

    真 `build_sync_engine` 是惰性的（不预检连接），所以引擎替身不需要能吃 SQL——
    会话由 `build_session_factory` 那条缝换成真工厂，SQL 走的是真文件 SQLite。
    """

    def __init__(self, log: dict[str, int]) -> None:
        self._log = log

    def dispose(self) -> None:
        self._log["disposed"] += 1


class _Harness:
    """一次用例的装配替身。三个计数器 + 一个真工厂。"""

    def __init__(self, log: dict[str, int], factory: Any) -> None:
        self.log = log
        self.factory = factory

    @property
    def built(self) -> int:
        return self.log["built"]

    @property
    def disposed(self) -> int:
        return self.log["disposed"]

    def counts(self) -> dict[str, int]:
        """引导真正落进库里的行数。走第二会话，读的是已提交的账。"""
        with self.factory() as session:
            return {
                "tenant": int(session.scalar(select(func.count()).select_from(Tenant)) or 0),
                "department": int(
                    session.scalar(select(func.count()).select_from(Department)) or 0
                ),
                "closure": int(
                    session.scalar(select(func.count()).select_from(DepartmentClosure)) or 0
                ),
                "user": int(session.scalar(select(func.count()).select_from(User)) or 0),
            }

    def stored_hash(self) -> str | None:
        with self.factory() as session:
            return session.scalar(select(User.password_hash))


def _assemble(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    settings_error: BaseException | None = None,
    engine_error: BaseException | None = None,
) -> _Harness:
    """把入口的三个模块级名字换成替身。库里**是空的**——那是本 CLI 的存在前提。"""
    log: dict[str, int] = {"built": 0, "disposed": 0}
    real_factory = rs.make_factory(tmp_path, "bootstrap")

    def fake_get_settings() -> Any:
        if settings_error is not None:
            raise settings_error
        return SimpleNamespace(app_env="test")

    def fake_build_engine(_settings: Any) -> Any:
        log["built"] += 1
        if engine_error is not None:
            raise engine_error
        return _FakeEngine(log)

    monkeypatch.setattr(bootstrap, "get_settings", fake_get_settings)
    monkeypatch.setattr(bootstrap, "build_sync_engine", fake_build_engine)
    # 入参保持在场（下划线打头表示没人读它）而不是省掉：`main` 里那句是
    # `build_session_factory(engine)()`，换成无参 lambda 会让它死在 TypeError 上，
    # 于是「配置坏」那一族用例的红话与被测分支无关。
    monkeypatch.setattr(bootstrap, "build_session_factory", lambda _engine: real_factory)
    return _Harness(log, real_factory)


def _readers(*values: str) -> tuple[list[str], Any]:
    """造一枚可控的口令阅读器：按次序吐值，并记下被调用了几次。

    入参 `_prompt` 收下但不记：记的是**值**那一侧（`seen`），因为「第几次被调」与
    「敲进了什么串」是两条判据，混在一个列表里就没法只断其中一条。提示语本身
    由 `test_the_two_prompts_are_threaded_through_the_seam` 单独钉。
    """
    seen: list[str] = []

    def reader(_prompt: str) -> str:
        token = values[len(seen)] if len(seen) < len(values) else values[-1]
        seen.append(token)
        return token

    return seen, reader


def _run(
    _harness: _Harness,
    *argv: str,
    password: str = SENTINEL,
) -> int:
    """跑一发引导。`password` 两次同值即「操作员打字一致」。

    第一枚参数**故意不用**：它逼着每个调用点先完成装配，
    免得有人写出「没装配就跑」的用例——那发会撞在真 `.env` 的库上。
    """
    return bootstrap.main(
        list(argv) if argv else list(_BASE_ARGV),
        password_reader=lambda _prompt: password,
    )


# ---------------------------------------------------------------- 旗标形状


def test_parse_args_returns_exactly_the_adjudicated_fields() -> None:
    """字段集合逐字对拍，且**没有 password**（口径一）。

    写成集合等式而不是「不含 password」：加一格 `--display-name` 也要在这里重新裁决一次，
    因为每一格都是一条对外承诺的旗标。
    """
    args = bootstrap.parse_args(list(_BASE_ARGV))
    assert {field.name for field in dataclasses.fields(args)} == {
        "tenant_slug",
        "tenant_name",
        "department_name",
        "username",
    }


def test_the_args_record_is_frozen_with_slots() -> None:
    """与 `WorkerArgs` 同形状：frozen + slots。入口的值对象不该被下游改。"""
    args = bootstrap.parse_args(list(_BASE_ARGV))
    assert type(args).__dataclass_params__.frozen
    assert "__slots__" in type(args).__dict__
    with pytest.raises(dataclasses.FrozenInstanceError):
        args.username = "someone-else"  # type: ignore[misc]


def test_no_flag_on_the_entry_accepts_a_password(capsys: pytest.CaptureFixture[str]) -> None:
    """`--password x` 必须**根本不是一个旗标**。

    断的是 `SystemExit` + argparse 自己的 `unrecognized arguments`，不是「我们忽略了它」：
    后者意味着旗标存在而值被丢掉，那时口令仍然进了 argv（`ps` 看得见），只是没往下传。
    """
    with pytest.raises(SystemExit):
        bootstrap.parse_args([*_BASE_ARGV, "--password", SENTINEL])
    assert "unrecognized arguments" in capsys.readouterr().err


def test_the_two_identity_flags_are_required() -> None:
    """slug 与 username 没有默认值：**猜一个租户名是「把人建到错的账上」**。

    两发分开打：一个 parser 只漏一格旗标时，合并成一条用例照样红得看不出漏了哪格。
    """
    with pytest.raises(SystemExit):
        bootstrap.parse_args(["--username", "root"])
    with pytest.raises(SystemExit):
        bootstrap.parse_args(["--tenant-slug", "acme"])


def test_the_display_fallbacks_are_the_slug_and_the_root_name() -> None:
    """`--tenant-name` 缺省回落到 slug，`--department-name` 缺省回落到常量。

    常量单独暴露并被这里逐字比：写死在 `--help` 文本里而改了默认值是「帮助说一套、落库一套」。
    """
    args = bootstrap.parse_args(list(_BASE_ARGV))
    assert args.tenant_name == "acme"
    assert args.department_name == bootstrap.DEFAULT_DEPARTMENT_NAME
    named = bootstrap.parse_args(
        [*_BASE_ARGV, "--tenant-name", "安科", "--department-name", "总部一号"]
    )
    assert (named.tenant_name, named.department_name) == ("安科", "总部一号")


def test_the_tty_seam_defaults_to_the_getpass_wrapper() -> None:
    """`password_reader` 的**默认值本身**是承重事实：那层包着 `getpass.getpass` 的壳。

    用例一律注入替身，所以「默认走 getpass」没有任何行为用例能打到自己——
    有人为了方便把默认换成 `input()`（会回显）时，替身级照样全绿。只能按对象身份钉。

    身份那一发在 2026-12-17 从 `is getpass.getpass` 换成 `is _read_password_from_tty`，
    因为默认值多了「把 `GetPassWarning` 提成异常」那一层。**只钉身份不够**：包装壳里
    写 `input(prompt)` 同样能让这条断言绿，所以下面那发 AST 补判壳的体内调的是谁。
    """
    default = inspect.signature(bootstrap.main).parameters["password_reader"].default
    assert default is bootstrap._read_password_from_tty
    assert (
        inspect.signature(bootstrap.main).parameters["password_reader"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )


def test_the_default_reader_calls_getpass_and_never_input() -> None:
    """按 AST 钉那层壳的体内：**调 `getpass.getpass`、没调过 `input`**。

    这是「行为用例打不到的默认值」唯一另一种量法。写成取函数源码再解析，
    是因为 `inspect.getsource` 对嵌套名不敏感——把 `getpass.getpass(...)` 换成
    `input(...)` 时前一条身份断言仍然绿（默认值还是那个函数对象）。
    """
    source = inspect.getsource(bootstrap._read_password_from_tty)
    tree = ast.parse(source)
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    dotted = {ast.unparse(node.func) for node in calls if isinstance(node.func, ast.Attribute)}
    bare = {ast.unparse(node.func) for node in calls if isinstance(node.func, ast.Name)}
    assert "getpass.getpass" in dotted, f"包装壳没再调 getpass：{dotted}"
    assert "input" not in bare, "默认阅读器里出现了裸 input()，那就是把口令打进终端"


def test_the_default_reader_fails_instead_of_reading_an_echoed_password() -> None:
    """非 tty 下**不许读到东西**：`getpass` 会先 warn 再照常读，壳必须把它翻成异常。

    这一发是 2026-12-17 那发手工核对的固化：在 pytest 的捕获 stdin 上
    `getpass.getpass` 走的是 `fallback_getpass`，它 `warnings.warn(GetPassWarning)`
    **在 `_raw_input` 之前**（上游 `getpass.py` 的顺序），所以这里断的是「抛出」而不是
    「抛之前有没有读」——后者要靠 stdin 计数，而 stdin 此刻根本不可读，形状上就分得开。
    """
    with pytest.raises(getpass.GetPassWarning):
        bootstrap._read_password_from_tty("任意提示语")


def test_the_two_prompts_are_threaded_through_the_seam(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两次问话各自带**自己的**提示语，且次序是「设置 → 确认」。

    钉的是缝的入参真的在往下传：`Callable[[], str]` 那个旧签名下，
    提示语常量是死代码，终端上打出的是 `getpass` 自己的英文 `Password: `
    （2026-12-17 手工核对读到）。两串还必须是**不同**的——只断「非空」的话，
    两次都问「设置口令」也能绿，而那时确认那一遍失去意义。
    """
    _assemble(tmp_path, monkeypatch)
    prompts: list[str] = []

    def reader(prompt: str) -> str:
        prompts.append(prompt)
        return SENTINEL

    assert bootstrap.main(list(_BASE_ARGV), password_reader=reader) == bootstrap.EXIT_OK
    assert prompts == [bootstrap._PASSWORD_PROMPT, bootstrap._CONFIRM_PROMPT]
    assert prompts[0] != prompts[1]


def test_the_three_exit_codes_are_pairwise_distinct_and_zero_is_ok() -> None:
    """三枚码两两不等，且 0 是「成了」（口径二）。"""
    assert _WORKER_EXIT_CODES == (0, 1, 2)
    assert len(set(_WORKER_EXIT_CODES)) == 3


# ---------------------------------------------------------------- 失败面行为


def test_a_green_run_returns_zero_and_writes_the_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """一次成功引导：退 0、四行落库、引擎被释放、话术里点名三个坐标。"""
    harness = _assemble(tmp_path, monkeypatch)
    assert _run(harness) == bootstrap.EXIT_OK
    assert harness.counts() == {"tenant": 1, "department": 1, "closure": 1, "user": 1}
    assert harness.built == 1 and harness.disposed == 1

    out = capsys.readouterr().out
    assert "引导完成" in out
    assert "本次新建" in out
    # 三枚主键以数字回显：运维下一步要拿它们去核对，而「成功了」三个字不可核对。
    assert "租户 1" in out and "部门 1" in out
    assert harness.stored_hash().startswith("scrypt$")


def test_the_tail_note_repeats_the_public_exposure_requirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """输出末尾那句「不得直接暴露公网」是 B' 在册那句硬要求的**唯一运维面回声**。

    本轮不落限流（用户裁决），代价改写成部署面的一句话；它没有闸，所以只能钉「CLI 说了」。
    """
    harness = _assemble(tmp_path, monkeypatch)
    assert _run(harness) == bootstrap.EXIT_OK
    assert bootstrap.PUBLIC_EXPOSURE_NOTE in capsys.readouterr().out


def test_a_second_run_is_green_and_rotates_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """重跑：仍退 0、行数一字不变、**散列还是那一串**。

    这一发挡的不是报错而是「静默改口令」：第二次运行可能带着终端历史里的另一个串，
    覆写下去以后运维手上的口令就废了，而 CLI 回的是 0。
    """
    harness = _assemble(tmp_path, monkeypatch)
    assert _run(harness) == bootstrap.EXIT_OK
    first_hash = harness.stored_hash()
    capsys.readouterr()

    assert (
        bootstrap.main(
            [*_BASE_ARGV],
            password_reader=lambda _prompt: "a-completely-different-password",
        )
        == bootstrap.EXIT_OK
    )
    assert harness.counts() == {"tenant": 1, "department": 1, "closure": 1, "user": 1}
    assert harness.stored_hash() == first_hash
    assert "无" in capsys.readouterr().out


def test_mismatched_confirmations_refuse_and_write_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """两次输入不一致 ⇒ 退 1、零写入、且**读到的两串一次都没散列**。

    本步没有改口令通路（`users.py` 口径六），所以打错一次就永久进不来——
    宁可让人重跑一次命令，也不能静默落一枚运维不知道的串。
    """
    harness = _assemble(tmp_path, monkeypatch)
    seen, reader = _readers(SENTINEL, SENTINEL + "typo")
    assert bootstrap.main(list(_BASE_ARGV), password_reader=reader) == bootstrap.EXIT_REFUSED
    assert seen == [SENTINEL, SENTINEL + "typo"]
    assert harness.counts() == {"tenant": 0, "department": 0, "closure": 0, "user": 0}
    assert harness.built == 0, "口令还没确认就连库，是把失败面从 1 那族推到 2 那族"
    assert SENTINEL not in capsys.readouterr().err


def test_the_password_is_read_twice_on_a_green_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """确认口令恰好两次。第三次意味着有人把「重输」写成了循环，那在非 tty 上会挂住。"""
    _assemble(tmp_path, monkeypatch)
    seen, reader = _readers(SENTINEL)
    assert bootstrap.main(list(_BASE_ARGV), password_reader=reader) == bootstrap.EXIT_OK
    assert len(seen) == 2


def test_an_empty_password_is_unavailable_rather_than_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """空串 = **没拿到凭据**（与 `EOFError` 同族），退 2；
    太短才是「拿到了但不合格」，退 1。两族在运维那里对应两个不同的动作。
    """
    harness = _assemble(tmp_path, monkeypatch)
    seen, reader = _readers("")
    assert bootstrap.main(list(_BASE_ARGV), password_reader=reader) == bootstrap.EXIT_UNAVAILABLE
    assert len(seen) == 1, "第一串就空时不必再问第二遍"
    assert harness.built == 0
    assert harness.counts() == {"tenant": 0, "department": 0, "closure": 0, "user": 0}


def test_a_non_interactive_reader_failure_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`EOFError`（管道、CI、无 tty）⇒ 退 2 且零散列、零连接。"""

    def reader(_prompt: str) -> str:
        raise EOFError

    harness = _assemble(tmp_path, monkeypatch)
    assert bootstrap.main(list(_BASE_ARGV), password_reader=reader) == bootstrap.EXIT_UNAVAILABLE
    assert harness.built == 0
    assert harness.counts() == {"tenant": 0, "department": 0, "closure": 0, "user": 0}


def test_a_short_but_non_empty_password_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """长度不合格 ⇒ 退 1（判据拒）而不是退 2。

    断的还包括**错误话术里没有口令**：长度消息会回显「收到 N」，那是字符数而不是内容。
    """
    harness = _assemble(tmp_path, monkeypatch)
    short = "tiny"
    assert (
        bootstrap.main(list(_BASE_ARGV), password_reader=lambda _prompt: short)
        == bootstrap.EXIT_REFUSED
    )
    assert harness.built == 1, "长度判据在连接之后跑，退码因此仍是 1 而不是 2"
    assert harness.counts() == {"tenant": 0, "department": 0, "closure": 0, "user": 0}
    err = capsys.readouterr().err
    assert short not in err
    assert SENTINEL not in err


def test_an_existing_non_super_username_refuses_rather_than_escalating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """用户名已在册而那人不是超管 ⇒ 退 1，且**没把她的角色改掉**。

    这是本 CLI 唯一能被写歪成提权通路的地方，所以它在入口层也要有一发，
    而不只住在 `tests/test_roster_seed.py`。
    """
    harness = _assemble(tmp_path, monkeypatch)
    import factories as f

    with harness.factory() as session:
        tenant = f.make_tenant(session, "acme")
        f.make_user(session, tenant, "root", role="member")
        session.commit()

    assert _run(harness) == bootstrap.EXIT_REFUSED
    with harness.factory() as session:
        assert int(session.scalar(select(func.count()).select_from(Department)) or 0) == 0
        assert session.scalar(select(User.role)) == "member"
        assert session.scalar(select(User.password_hash)) is None


def test_a_bad_config_never_prompts_for_a_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """配置坏 ⇒ 退 2、阅读器一次都没调、引擎没建（口径三的次序）。"""

    def explode() -> Any:
        raise ValueError("boom")

    monkeypatch.setattr(bootstrap, "get_settings", explode)
    log: dict[str, int] = {"built": 0, "disposed": 0}
    monkeypatch.setattr(bootstrap, "build_sync_engine", lambda _s: log.__setitem__("built", 1))
    seen, reader = _readers(SENTINEL)
    assert bootstrap.main(list(_BASE_ARGV), password_reader=reader) == bootstrap.EXIT_UNAVAILABLE
    assert seen == []
    assert log["built"] == 0
    assert "配置" in capsys.readouterr().err, "退 2 的话术必须点名是配置那一档，不是泛泛一句失败"


def test_an_unreachable_database_is_unavailable_and_leaks_no_dsn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """连不上库 ⇒ 退 2，且 stderr 只有异常**类型名**。

    抄 `worker._describe` 的判据：pymysql 的原文里躺着 `'kbadmin'@'10.0.0.3'
    (using password: YES)`，而这一行会被贴进工单。
    """
    harness = _assemble(
        tmp_path,
        monkeypatch,
        engine_error=RuntimeError("connect to db://u:p@10.0.0.3:3306/kb failed"),
    )
    assert _run(harness) == bootstrap.EXIT_UNAVAILABLE
    err = capsys.readouterr().err
    assert "连接" in err and "RuntimeError" in err
    assert "10.0.0.3" not in err and "u:p" not in err
    assert harness.disposed == 0, "引擎没建成就没有可释放的东西"


def test_the_engine_is_released_when_the_seed_blow_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """写侧抛错时 `ExitStack` 仍然把引擎 dispose 掉一次（一次性进程也不许漏连接）。"""

    def explode(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("seed died")

    harness = _assemble(tmp_path, monkeypatch)
    monkeypatch.setattr(bootstrap, "seed_root_bundle", explode)
    assert _run(harness) == bootstrap.EXIT_UNAVAILABLE
    assert harness.built == 1 and harness.disposed == 1


def test_a_missing_readback_row_is_refused_and_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """提交后回读缺行 ⇒ 退 1 并点名是哪张表（规矩 12）。

    打的是**假回执**：把服务层返回的 `user_id` 换成一个不存在的号。
    那时内存里一切正常、库里没有那行，回 0 等于让运维拿一个不存在的账号去登录。
    """
    harness = _assemble(tmp_path, monkeypatch)
    real = bootstrap.seed_root_bundle

    def lying_seed(session: Session, **kwargs: Any) -> Any:
        result = real(session, **kwargs)
        return dataclasses.replace(result, user_id=999_999)

    monkeypatch.setattr(bootstrap, "seed_root_bundle", lying_seed)
    assert _run(harness) == bootstrap.EXIT_REFUSED
    err = capsys.readouterr().err
    assert "user" in err
    assert harness.counts()["user"] == 1, "回读失败不该把已经写下的行撤掉"


# ---------------------------------------------------------------- 三面不外泄


def test_the_sentinel_password_appears_neither_on_streams_nor_in_the_record(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """三面扫：stdout、stderr、日志记录里都不许出现那串哨兵。

    日志这一面今天大概率是空的（本包 `grep -rn logger src/kb/services/roster/` 现量 0），
    留着是因为「顺手补一行调试日志」正是泄露口令最省事的写法。
    """
    harness = _assemble(tmp_path, monkeypatch)
    assert _run(harness) == bootstrap.EXIT_OK
    captured = capsys.readouterr()
    assert SENTINEL not in captured.out
    assert SENTINEL not in captured.err
    assert all(SENTINEL not in str(record.getMessage()) for record in caplog.records)
    assert harness.stored_hash() != SENTINEL


def test_a_refusal_path_also_keeps_the_sentinel_off_both_streams(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """拒登那一族同样不许回显口令：长度不合格的消息只带字符数。"""
    _assemble(tmp_path, monkeypatch)
    seen, reader = _readers(SENTINEL, SENTINEL + "x")
    assert bootstrap.main(list(_BASE_ARGV), password_reader=reader) == bootstrap.EXIT_REFUSED
    assert len(seen) == 2
    captured = capsys.readouterr()
    assert SENTINEL not in captured.out and SENTINEL not in captured.err


# ---------------------------------------------------------------- 源码事实


def _call_names(source: str) -> set[str]:
    """属性调用与裸名调用的名字集合，按 AST 取（docstring 里讲到这些名字不该被数成违规）。"""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Attribute):
            names.add(node.func.attr)
        elif isinstance(node.func, ast.Name):
            names.add(node.func.id)
    return names


def test_main_returns_a_number_and_never_exits_itself() -> None:
    """`main` 返回 int；`sys.exit` 零次（`__main__` 那句才转交）。

    与 `test_process_worker.py` 同一条判据：入口自己 exit 就没法在同一进程里跑两发。
    """
    assert callable(bootstrap.main)
    assert "exit" not in _call_names(_BOOTSTRAP_SOURCE)


def test_the_entry_reads_the_password_only_through_getpass() -> None:
    """源码里零 `input(` 调用——回显的读取器不是本入口的形态。"""
    assert "input" not in _call_names(_BOOTSTRAP_SOURCE)


def test_the_entry_opens_exactly_one_commit_and_never_rolls_back() -> None:
    """入口层那唯一一处提交点：`commit` 恰一次、`rollback` 零次。

    零 rollback 是判定而不是巧合：`Session.close()` 会把未提交的事务整段丢掉，
    再写一份是两处清理路径互相指对方漏了。
    配额表住在 `tests/test_app.py::_COMMIT_QUOTA` 与
    `tests/test_process_worker.py::_ENTRY_TX_QUOTA`，这里重复的是**文件级**那一条。
    """
    tree = ast.parse(_BOOTSTRAP_SOURCE)
    commits = rollbacks = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "commit":
                commits += 1
            elif node.func.attr == "rollback":
                rollbacks += 1
    assert (commits, rollbacks) == (1, 0)


def test_the_entry_dispatches_no_jobs_and_builds_no_envelope() -> None:
    """引导不派 ACL 作业、不产 HTTP 信封。

    四枚名字逐个点名而不是比「import 清单」：作业派发可以走 `workers.queue` 的别名，
    信封可以在 `api/` 之外被 import。零作业是因为**引导那一刻库里还没有可物化的主体**
    （没有文档、没有知识库），派一发 `DOCUMENT_LEVEL_CHANGED` 只会让 worker 空转。
    """
    names = _call_names(_BOOTSTRAP_SOURCE)
    for banned in ("enqueue", "dispatch_acl_change", "JSONResponse", "error_envelope"):
        assert banned not in names, f"入口出现了 {banned}，与「一次性 CLI 不派作业」冲突"
    imported = ast.parse(_BOOTSTRAP_SOURCE)
    symbols: set[str] = set()
    for node in ast.walk(imported):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            symbols.update(alias.asname or alias.name for alias in node.names)
    assert not {s for s in symbols if "job" in s.lower()}, f"入口 import 了作业符号：{symbols}"


def test_the_entry_does_not_import_the_worker_entry() -> None:
    """不 import `kb.processes.worker`：那枚入口会拖进 pymilvus 与整条 handler 链，
    而引导只需要 MySQL。两文件的退出码**同数不同义**（worker 的 1 是「跑过但有失败」），
    共用一份常量就是拿一个进程的错误语义冒充另一个的。
    """
    tree = ast.parse(_BOOTSTRAP_SOURCE)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.module is None or "processes.worker" not in node.module
        elif isinstance(node, ast.Import):
            assert all("processes.worker" not in alias.name for alias in node.names)
