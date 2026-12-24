r"""冷启动引导入口：`python -m kb.processes.bootstrap`。

这一步把 P7 第二轮那把锁打开。步 C' 交付的名册通路自述过一句死锁：`create_user` 的第一句是
`require_roster_admin`，而它要求一个已在册的 `super_admin`——库里没有第一个人时建不出第一个人，
`api/roster.py` 七枚端点与 `api/auth.py` 两支端点全在那条判据的内侧。所以「谁写下第一个 admin」
不可能是一次 HTTP 调用，只能是一段不走任何角色闸的下游写。业务在
`services/roster/seed.py`（口径与它自己那四条写在那份模块头），本模块只做四件翻译：
**读旗标 → 读口令 → 开连接并提交 → 回读判定 → 打印**。

五条只在这里成立的口径。

**一、口令不进 argv，也不进 shell 历史。** 唯一的机器钉法是 `--password` 这一旗标**不存在**
（`tests/test_process_bootstrap.py` 断 `SystemExit` + argparse 自己的 `unrecognized arguments`）。
读口令只走 `password_reader`，默认 `getpass.getpass`（不回显）。为什么不做「从环境变量读」：
那是把口令从 shell 历史挪进 `/proc/<pid>/environ` 与容器 inspect 输出，攻击面变大而不是变小；
也不需要 `--password-file`——引导是一次人机协作动作，不是一次编排调用。

**「不回显」这半句在 2026-12-17 交付前被一发手工核对证过一次，结论是它需要兜**：
`getpass` 控不住 echo 时**不是抛 `EOFError`**，而是先 `warnings.warn(GetPassWarning)`、
再往 stderr 打一句 `Warning: Password input may be echoed.`，然后**照常读**
（上游 `getpass.fallback_getpass` 的顺序就是这样：warn 在 read 之前）。
那意味着「我们以为不回显」与「运维的口令被打进 CI 日志」之间只差一次 `termios.error`，
而 `GetPassWarning` 默认只是 warning、不中断。所以默认阅读器换成了
`_read_password_from_tty`——它把那枚 warning 提成异常，于是在**读到任何东西之前**就失败，
退 2 而不是拿到一串可能被回显过的口令。手工核对那一发的完整读数在台账 D' 的未验项。

**二、三枚退出码各有归属，且与 `worker.py` 的同数不同义。**
`0` 引导完成 / `1` **判据拒**（两次输入不一致、口令太短、同名者不是超管、租户被停用、
提交后回读缺行）/ `2` **跑不起来**（配置坏、读不到口令、连不上库、库结构没升到 head）。
1 与 2 不许合并的理由与 worker 那条同源但**不是同一条**：这里 1 意味着
「改你敲的命令或改库里的现状」，2 意味着「先修基础设施」，运维翻的是两节手册。
两文件的常量各写一份是刻意的——`main` 不许 import `kb.processes.worker`
（它会拖进 pymilvus 与整条 handler 链，而引导只需要 MySQL），由一发 AST 用例钉住；
代价是「同数不同义」这件事只存在于读代码的人的常识里，所以写在这里。

**三、次序是旗标 → 配置 → 口令 → 连接 → 写。** 它挡的形状很具体：配错数据库的人不该先被问一遍
口令（然后白打两次字），口令打错的人不该已经跟库发生过关系。前两段之外还有一个次要好处——
`getpass` 在管道里（`make bootstrap < /dev/null`、CI）拿到的是 `EOFError`，
那一发退 2 而库里一个字节都没动，所以「误在编排里跑了一次引导」不是半途状态而是零状态。

上面那句今日**补半格**：`< /dev/null` 那一发实际先撞 `GetPassWarning` 再撞 `EOFError`
（见第一条那条手工读数），两枚都由 `_read_password` 接住、同退 2，但**话术分开**——
「没有终端」与「有终端却控不住 echo」在运维那里是两件不同的事（前者换地方跑，
后者要查 runner 的 pty 配置）。而「库里一个字节都没动」这一句仍然成立：退码判据跑在连接之前。

**四、口令不合格退 1 而不是 2，因为判据住在服务层。** 入口自己**不写任何一份口令策略**——
建号侧唯一的判定是 `core/password_policy.password_policy_issue`（长度那一档住在它内部调用的
`core/credentials.password_length_issue`，CLAUDE.md 硬规矩 19 那枚常量一字未动）。
本模块不直接调它：口令是 tty 读进来的，判定发生在 `seed_root_bundle` 里——
**CLI 与建号端点因此吃的是同一份判据而不是两份**，调用方成员由
`tests/test_core_password_policy.py` 按调用式钉住，改名册那两处还是给 CLI 单开一条通路都会红。
代价是本模块的次序里「连接」排在口令判定**之前**：不合格那一发已经连过库了（但没写、没提交，
`seed_root_bundle` 的闸串跑在它的任何一句读之前）。反过来把判定抄进入口，
就会有两份策略互相漂——那是本仓最贵的第二种坏法。

**五、提交后回读判定，且回读失败**不**撤已写的行。** 规矩 12 在这一格的形状：
「服务层说它写了」不是「库里有那一行」，而 `flush()` 之后的 id 尤其不可信
（`Tenant.id` 靠数据库自增，SQLite 与 MySQL 给法不同）。回读缺行时退 1 并点名是哪张表，
**不 rollback**——已经提交的事务撤不回来（撤它就是往入口加第二处提交点，那张表今天只有这里那一处），
而重跑这一发是幂等的恢复手段（`seed.py` 口径二）。写一句「已提交但回读不到」比假装没发生有用。

**没有 `--dry-run`**：重跑补齐已经覆盖它唯一的用途（看会不会撞上已有的人），
加一枚旗标等于多一条要各自验一遍的代码路径。**没有「补第二枚超管」模式**：
升一个已有的人是另一格权力（`update_user` + 角色闸），CLI 顺手升档就把
「知道某个用户名存在」变成一条提交通路。这两件事连同改口令通路一起在册，属后面的格次。

能证到哪一步要说清：`tests/test_process_bootstrap.py` 全在假引擎 + 真文件 SQLite 上跑，
验的是**接口形状**（旗标集合、退出码归属、口令三面不外泄、提交与回读的次序）。
「真 MySQL 上引导完能不能真登进来」属 `tests/test_bootstrap_mysql.py`（默认 skip），
而「引导 → 建第二个部门 → 挂归属」的两档串链属整轮收口，不在本入口的验收里。
**那两句在 2026-12-17 各有下文，保留作 D' 交付态的读数**：前者同日跑绿（六发在 scratch 库
`kb_p7r4`，逐发变异复验，读数在台账「步 D' 的读数」第 5 节），后者由步 E' 兑现
（`tests/test_roster_flow.py` Lite 档 + `tests/test_roster_flow_server.py` 真依赖档，
同判据不同读数）。
**两档默认 skip 这件事不因跑绿而失效**：跑过一次与进 `make test` 是两件事，
本入口的验收今天仍不包含任何真库读数——改的只是「那一格是空的」变成「那一格有数，但不在这里」。
"""

from __future__ import annotations

import argparse
import getpass
import sys
import warnings
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from getpass import GetPassWarning

from sqlalchemy import Executable, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..core.config import Settings, get_settings
from ..core.db_sync import build_session_factory, build_sync_engine
from ..core.errors import AppError
from ..db.models import Department, DepartmentClosure, Tenant, User
from ..services.roster.seed import (
    DEFAULT_DEPARTMENT_NAME,
    SeedResult,
    SeedTarget,
    seed_root_bundle,
)

__all__ = [
    "DEFAULT_DEPARTMENT_NAME",
    "EXIT_OK",
    "EXIT_REFUSED",
    "EXIT_UNAVAILABLE",
    "BootstrapArgs",
    "main",
    "parse_args",
]

#: 退出码。字面值是给 shell 与编排器读的，不是内部枚举——改数值等于改部署手册。
#: 数值与 `worker.py` 那三枚相同而含义不同（那里 1 是「跑过但有失败，该重启」），
#: 两文件不共享常量的理由见模块 docstring 第二条。
EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_UNAVAILABLE = 2

#: 尾注那句「不得直接暴露公网」。它不是装饰：本轮**没有落限流**（用户裁决），
#: 登录端点每次付一发 scrypt，B' 在册的那句硬要求今天只有部署面这一层兜着。
#: 它没有闸（`grep -rn README tests/` 零命中那一条同族），所以这里至少保证 CLI 说过一次。
PUBLIC_EXPOSURE_NOTE = "提醒：本服务未落限流，Web 界面与进程都不得直接暴露公网。"

#: 两次口令的提示语。**不带任何变量插值**——把用户名拼进 prompt 会让人以为可以贴密码进去，
#: 而真正的泄露面是那类「方便的回显」。
#:
#: 这两枚常量在 2026-12-17 之前是**死的**：`password_reader` 的签名是 `Callable[[], str]`，
#: 默认值 `getpass.getpass` 于是用自己的 `"Password: "` 问人（一发手工核对把这句证死了——
#: 终端上打出的是英文那串，不是这里的中文）。签名改成吃 prompt 之后它们才接上线路，
#: 而「中文提示里写着输入不回显」这句话从注释搬进了运维真正看见的地方。
_PASSWORD_PROMPT = "设置口令（输入不回显）: "
_CONFIRM_PROMPT = "再输一遍确认: "


def _read_password_from_tty(prompt: str) -> str:
    """生产默认的口令阅读器：`getpass.getpass`，但**控不住 echo 时直接失败**。

    只多这一层包装的理由见模块头第一条：`getpass` 在拿不到 echo 控制权时发的是
    `GetPassWarning`（默认不中断）然后照常读，于是「口令不回显」会在部分 CI / `script`
    包起来的 pty 上变成「口令打进日志」。上游把 warning 发在 `_raw_input` **之前**，
    所以把它提成异常就正好挡在「一个字符都没读」那一刻，而不是读完之后再追悔。

    `catch_warnings` 不是线程安全的，这里成立是因为本入口是一次性 CLI、单线程、
    且在问人之前还没建任何连接。**不外抛**：调用方 `_read_password` 接住换退 2。
    """
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        return getpass.getpass(prompt)


@dataclass(frozen=True, slots=True)
class BootstrapArgs:
    """旗标翻出来的四格。**字段集合里没有 password**，那是接口而不是遗漏。

    做成值对象而不是把 `argparse.Namespace` 传下去：Namespace 的属性是运行时才定的，
    下游写 `args.password` 在 pydantic 之外没人挡（本入口不走 pydantic），
    而 frozen dataclass 让那一行在 mypy 与 `dataclasses.fields` 对拍上各红一次。
    """

    tenant_slug: str
    tenant_name: str
    department_name: str
    username: str


def parse_args(argv: Sequence[str] | None = None) -> BootstrapArgs:
    """旗标解析。次序仍是**旗标 → 配置 → 口令 → 连接**：打错一个字母就去连数据库，
    是把人支到错的那一侧（`worker.parse_args` 同一口径）。

    `--tenant-slug` 与 `--username` **没有默认值**：猜一个租户名等于把人建到另一本账上，
    而猜一个登录名会让「引导成功」之后没人知道该用哪个名字登录。
    `--tenant-name` 的默认值取 slug 而不是常量——租户显示名与标识同名是单企业阶段的常态，
    且 `seed.py` 在收到空白时也回落到同一格（两侧同一个缺省，「帮助说一套、落库一套」
    在这一格结构上不存在）。
    """
    parser = argparse.ArgumentParser(
        prog="python -m kb.processes.bootstrap",
        description=(
            "冷启动引导：建出租户、根部门与第一个 super_admin。"
            "口令从终端读取，不作为旗标（argv 会进 ps 与 shell 历史）"
        ),
    )
    parser.add_argument(
        "--tenant-slug",
        required=True,
        help="租户标识，登录时不用填但必须唯一；会 strip + 小写后比对既有行",
    )
    parser.add_argument(
        "--tenant-name",
        default=None,
        help="租户显示名，缺省与 --tenant-slug 同值",
    )
    parser.add_argument(
        "--department-name",
        default=DEFAULT_DEPARTMENT_NAME,
        help=f"根部门名，缺省「{DEFAULT_DEPARTMENT_NAME}」",
    )
    parser.add_argument(
        "--username",
        required=True,
        help="第一个超级管理员的登录名；已存在且角色不是 super_admin 时本命令拒绝",
    )
    namespace = parser.parse_args(list(argv) if argv is not None else None)
    raw_name = namespace.tenant_name
    return BootstrapArgs(
        tenant_slug=str(namespace.tenant_slug),
        tenant_name=str(namespace.tenant_slug if raw_name is None else raw_name),
        department_name=str(namespace.department_name),
        username=str(namespace.username),
    )


def _describe(exc: BaseException) -> str:
    """失败话术。非 `AppError` **只取类型名**（抄 `worker._describe` 的判据）。

    pymysql 的原文里躺着 `'kbadmin'@'10.0.0.3' (using password: YES)`，而这一行会被贴进工单。
    `AppError.detail` 也不透传：它按设计只进日志。这里多一条——detail 里可能带着**用户名**，
    而引导的输出常被整段截屏，名字与租户在工单里比类型名有用得多。
    """
    if isinstance(exc, AppError):
        return f"{type(exc).__name__}：{exc.message}"
    return type(exc).__name__


def _read_password(password_reader: Callable[[str], str]) -> str | None:
    """读两遍并确认一致。返回串，或 `None` 表示「没拿到凭据」。

    `None` 与空串**不是**同一种坏法：空串是「读到了但等于没读」，`EOFError` 是
    「这里根本没有终端」。两者今天落到同一个退码（2，都是「基础设施不对，不是命令不对」），
    但话术分开，否则 CI 里跑引导的人会先去改口令长度。

    `GetPassWarning` 是第三种，且是 2026-12-17 那发手工核对逼出来的：
    「有终端但控不住 echo」既不是「没终端」也不是「打错字」，运维要查的是 runner 的 pty。
    它与前两枚同退码不同话术（规矩 10 只管**码**不许顶替，这里三族本就共用「跑不起来」那一档）。
    """
    try:
        first = password_reader(_PASSWORD_PROMPT)
    except GetPassWarning:
        sys.stderr.write("读不到口令：终端控不住回显，引导不会冒把口令打进日志的风险\n")
        return None
    except (EOFError, KeyboardInterrupt):
        sys.stderr.write("读不到口令：当前不是可交互终端（管道 / CI 里跑不动这一发）\n")
        return None
    if not first:
        sys.stderr.write("读不到口令：输入为空\n")
        return None
    try:
        second = password_reader(_CONFIRM_PROMPT)
    except GetPassWarning:
        sys.stderr.write("读不到确认输入：终端控不住回显，引导没有写下任何东西\n")
        return None
    except (EOFError, KeyboardInterrupt):
        sys.stderr.write("读不到确认输入，引导没有写下任何东西\n")
        return None
    if first != second:
        # 不回显任何一串。本步没有改口令通路（`users.py` 口径六），
        # 一次打错就永久进不来，所以宁可让人重跑一遍命令。
        sys.stderr.write("两次输入不一致，引导没有写下任何东西\n")
        return ""
    return first


def _missing_readbacks(session: Session, result: SeedResult) -> tuple[str, ...]:
    """提交后逐格重取，回**缺**哪几格的表名。

    四格分开数而不是断「总行数」：一次半途而废的引导最坏的形状是「租户与部门在、人不在」，
    而总数 3 照样绿。表名直接进 stderr，运维由此知道该去 `select` 哪一张。
    计数而不是取实体：`user.role` / `tenant.status` 是枚举列，按规矩 11 整实体读在两种方言上
    是两种坏法，而这里要回答的只有「那一行在不在」。
    """
    checks: tuple[tuple[str, int], ...] = (
        (
            SeedTarget.TENANT.value,
            _row_count(
                session,
                select(func.count()).select_from(Tenant).where(Tenant.id == result.tenant_id),
            ),
        ),
        (
            SeedTarget.DEPARTMENT.value,
            _row_count(
                session,
                select(func.count())
                .select_from(Department)
                .where(Department.id == result.department_id),
            ),
        ),
        (
            SeedTarget.USER.value,
            _row_count(
                session,
                select(func.count()).select_from(User).where(User.id == result.user_id),
            ),
        ),
        (
            "department_closure",
            _row_count(
                session,
                select(func.count())
                .select_from(DepartmentClosure)
                .where(
                    DepartmentClosure.tenant_id == result.tenant_id,
                    DepartmentClosure.ancestor_id == result.department_id,
                    DepartmentClosure.descendant_id == result.department_id,
                ),
            ),
        ),
    )
    return tuple(name for name, count in checks if count == 0)


def _row_count(session: Session, statement: Executable) -> int:
    """把一条 count 语句收成标量。空库上 `session.scalar` 回 `None` 而不是 0（`or 0` 那一半）。"""
    return int(session.scalar(statement) or 0)


def _report(result: SeedResult) -> None:
    """成功那一段。三枚主键以数字回显——「成功了」三个字不可核对，运维下一步拿它们去查库。"""
    created = "、".join(sorted(target.value for target in result.created)) or "无"
    sys.stdout.write("引导完成\n")
    sys.stdout.write(
        f"  租户 {result.tenant_id} 部门 {result.department_id} 用户 {result.user_id}"
        f"  闭包 {result.closure_rows} 行\n"
    )
    sys.stdout.write(f"  本次新建：{created}\n")
    sys.stdout.write(f"  {PUBLIC_EXPOSURE_NOTE}\n")


def main(
    argv: Sequence[str] | None = None,
    *,
    password_reader: Callable[[str], str] = _read_password_from_tty,
) -> int:
    """跑一次引导。返回退出码，**不调 `sys.exit`**（`__main__` 那句才转交）。

    `password_reader` 是唯一注入缝：全进程内不 fork、不开 pty，测试传
    `lambda _prompt: "..."` 就能同时验「读两次」「不一致」。默认值的**对象身份**是承重事实
    （有人图方便换成 `input()` 会当场把口令打进终端），由两发钉：
    一发断 `is _read_password_from_tty`，另一发按 AST 断那层包装的体内
    只调 `getpass.getpass` 且**没调过 `input`**——2026-12-17 之前这里钉的是
    `is getpass.getpass`，包装层落进来以后那条断言若不改就成了假话，
    而「换掉默认值」这一族坏法在两种形状下都能过行为用例。

    资源作用域靠 `ExitStack`，三条理由与 `worker.open_connections` 同一条链，
    这里只用其中最要的那半：**引擎建成功之后才登记 `dispose`**——
    反过来的话「引擎构造失败」那一支会把 `NameError` 换在真错误上面，退码仍是 2 而话术变成假的。
    会话只登记 `close`，**不写 rollback**：`Session.close()` 自己把未提交的事务整段丢掉，
    再补一份就是两处清理路径互相指对方漏了（配额表因此是 `(1, 0)` 而不是 `(1, 1)`）。
    """
    try:
        args = parse_args(argv)
    except ValueError as exc:
        # argparse 自己的错走 SystemExit（也是 2），到这里的一律是形状闸
        sys.stderr.write(f"旗标无效：{exc}\n")
        return EXIT_UNAVAILABLE

    try:
        settings: Settings = get_settings()
    except Exception as exc:
        sys.stderr.write(f"配置无效：{_describe(exc)}\n")
        return EXIT_UNAVAILABLE

    password = _read_password(password_reader)
    if password is None or not password:
        # `None` = 没拿到（基础设施），`""` = 两次不一致（人的判据）——
        # 两族各自的退码与话术都在 `_read_password` 里已经写完，这里不再重复一次。
        return EXIT_UNAVAILABLE if password is None else EXIT_REFUSED

    with ExitStack() as stack:
        try:
            engine = build_sync_engine(settings)
            stack.callback(engine.dispose)
            session: Session = build_session_factory(engine)()
            stack.callback(session.close)
        except Exception as exc:
            sys.stderr.write(f"连接不可用：{_describe(exc)}\n")
            return EXIT_UNAVAILABLE

        try:
            result = seed_root_bundle(
                session,
                tenant_slug=args.tenant_slug,
                tenant_name=args.tenant_name,
                department_name=args.department_name,
                username=args.username,
                password=password,
            )
        except AppError as exc:
            # 形状闸与复用判定都住在服务层（`seed.py` 口径二/三），入口只负责把它们
            # 翻成退码 1。这里**不回滚**：闸跑在任何一句写之前，事务里根本没有东西要撤。
            sys.stderr.write(f"引导被拒：{_describe(exc)}\n")
            return EXIT_REFUSED
        except SQLAlchemyError as exc:
            # 库结构没升到 head（表不存在 / 列不存在）走这一支，与「连不上」同退 2 而话术不同：
            # 前者修的是 `make migrate`，后者修的是网络与凭据。只取类型名，SQL 原文可能带着库名。
            sys.stderr.write(
                f"库结构或写入不可用：{type(exc).__name__}；先跑 make migrate 确认已到 head\n"
            )
            return EXIT_UNAVAILABLE
        except Exception as exc:
            sys.stderr.write(f"引导不可用：{_describe(exc)}\n")
            return EXIT_UNAVAILABLE

        session.commit()

        missing = _missing_readbacks(session, result)
        if missing:
            sys.stderr.write(
                "已提交但回读缺行：" + "、".join(missing) + "\n"
                "重跑同一条命令补齐（重跑是幂等的，不会改已有行）\n"
            )
            return EXIT_REFUSED

    _report(result)
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
