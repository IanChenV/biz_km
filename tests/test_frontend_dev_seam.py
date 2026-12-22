"""开发期登录旁路的装载纪律（P8 第一轮）。

`frontend/src/dev/` 是一份**假的服务端**：它预置身份、代答端点、写进本机态。它一旦漏进生产包，
症状不是崩溃而是「界面看起来能用」——身份是真的、数据是假的、后端一个字都没问过。这一族的坏形状
没法用运行时测试挡（运行时已经在浏览器里了），只能按**源文本的结构**读，所以闸在 Python 侧。

和 `tests/test_frontend_contract.py` 同一个前提：`frontend/` 不在 `make lint` / `make type`
的射程内，`make test` 是它唯一的执行入口；本文件读源文件文本，不需要 node 在场，
且**不在场就是红不是跳**。

**扫描前一律先剥注释**（`_code_text`）。不剥会拿到两种相反的错：本仓的注释里成段写着被判据的
那些名字（「常量而不是 `new Date()`」「装载条件见 main.ts」），按原文扫就红在注释上；
反过来若把注释也当代码，「谁读了开关」这件事就量不出读点而只量出提及。

四条承重，各配一发用例：

1. 开关只有一个**读点**（多一处就多一处「旁路在这里也被打开了」）；
2. `dev/` 只能被 `main.ts` 的**动态** import 引到，且那一句在 `import.meta.env.DEV` 分支里
   （静态 import 无论怎么判都会先进依赖图，运行时判等于给生产包留后门）；
3. 装缝与置位动作各只有一个调用方（否则「谁打开了旁路」这个问题没有唯一答案）；
4. 替身世界里每一枚展示名都带「替身」字样——这一条挡的不是 bug 而是**人**：
   旁路最现实的损失是有人把替身读数抄进台账当服务端实测。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_FRONTEND_SRC = _REPO_ROOT / "frontend" / "src"
_MAKEFILE = _REPO_ROOT / "Makefile"

#: 开关名。读点判据只扫 `frontend/src` 的**代码文本**，`Makefile` 是注入侧（另有一发单独钉）。
_SWITCH: Final[str] = "VITE_DEV_BYPASS_LOGIN"
#: 真正的读取表达式。声明面（`env.d.ts` 的 `readonly` 那一行）不含它，故与读点判得开。
_SWITCH_READ: Final[str] = f"import.meta.env.{_SWITCH}"
_SWITCH_READER: Final[str] = "main.ts"
_SWITCH_DECLARER: Final[str] = "env.d.ts"

#: 允许 import `dev/` 的文件。替身内部互相引用不算泄漏，所以 `dev/` 整目录另外放行。
_DEV_IMPORTERS: Final[set[str]] = {"main.ts"}

#: 装缝与置位动作 → 声明它的那份文件。调用处只允许 `dev/bypass.ts`。
#: 第三枚 2026-12-22 随流式替身进来（P8 第三轮格 15）：流式问答不经 `api/client.ts` 那枚缝，
#: 它有自己的「送出去」那一跳，所以「谁能打开旁路」这个问题的答案要连它一起数。
_SINGLE_CALL_ACTIONS: Final[dict[str, str]] = {
    "setDevSeam": "frontend/src/api/client.ts",
    "markDevBypassActive": "frontend/src/shared/devMode.ts",
    "setDevStreamFetch": "frontend/src/sse/chatStream.ts",
}

_BLOCK_COMMENT: Final[re.Pattern[str]] = re.compile(r"/\*.*?\*/", re.DOTALL)


def _frontend_files() -> list[Path]:
    if not _FRONTEND_SRC.is_dir():
        pytest.fail(f"前端源目录不在场：{_FRONTEND_SRC.relative_to(_REPO_ROOT)}（本闸不 skip）")
    return sorted(p for p in _FRONTEND_SRC.rglob("*") if p.is_file())


def _ts_and_vue() -> list[Path]:
    return [p for p in _frontend_files() if p.suffix in {".ts", ".vue"}]


def _rel(path: Path) -> str:
    return path.relative_to(_REPO_ROOT).as_posix()


def _code_text(path: Path) -> str:
    """剥掉块注释与行注释后的源文本。

    **这是启发式，不是 TS 词法分析**，两条已知边界写在这里而不是留给下一位重新发现：
    字符串里的 `://`（协议分隔符）不会被行注释截断，因为只在 `//` 前一个字符不是 `:` 时才切；
    反过来，字符串里真出现 `//` 而不带协议前缀（例如路径 `'/dev/bypass'` 被写成 `'//dev/x'`）
    会被误当注释吃掉——本仓没有这种写法，一旦有了，这里会**少扫**而不是**多扫**，
    所以形状是「闸漏掉一处」，需要按族补判据。
    """
    text = _BLOCK_COMMENT.sub(" ", path.read_text(encoding="utf-8"))
    return re.sub(r"(?<!:)//[^\n]*", "", text)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# --- 1. 开关只有一个读点 ---


def test_the_switch_has_exactly_one_reader_and_one_declarer() -> None:
    """读取表达式只允许在 `main.ts`，类型声明只允许在 `env.d.ts`。

    多一处读点就是多一处「旁路在这里也被打开了」，而那恰好是本轮最难查的形状：
    它不改变任何断言，只改变「这台机器上的界面是不是真的」。
    """
    readers = {_rel(p) for p in _ts_and_vue() if _SWITCH_READ in _code_text(p)}

    assert readers == {_rel(_FRONTEND_SRC / _SWITCH_READER)}, (
        f"{_SWITCH_READ} 的读点是 {sorted(readers)}，期望只有 main.ts"
    )


def test_the_declaration_of_the_switch_lives_in_env_d_ts() -> None:
    """`readonly VITE_DEV_BYPASS_LOGIN` 的声明面只在 `env.d.ts` 一份。

    声明面存在的全部理由是「拼错当场红」——`vite/client` 的索引签名是 `any`，
    而旁路开关拼错的形状是**静默失效**，与「这个构建里旁路被关掉了」逐字同形。
    两份声明就会长出两种 `ImportMetaEnv`，那份 `any` 的洞反而从合并里钻回来。
    """
    declarers = {
        _rel(p) for p in _ts_and_vue() if re.search(rf"\breadonly {_SWITCH}\??:", _read(p))
    }

    assert declarers == {_rel(_FRONTEND_SRC / _SWITCH_DECLARER)}


def test_the_loader_requires_both_dev_and_the_switch_value() -> None:
    """装载条件必须是「DEV 且开关等于 `'1'`」两个合取，且判定只认 `'1'`。

    少 `import.meta.env.DEV` 就等于生产包里带着一枚「读 env 开后门」的开关；
    判成 `!== '0'` 一类的宽写法，则会让 `VITE_DEV_BYPASS_LOGIN=false` 读起来像开着的。
    """
    main = _code_text(_FRONTEND_SRC / "main.ts")

    assert re.search(
        r"import\.meta\.env\.DEV\s*&&\s*" + re.escape(_SWITCH_READ) + r"\s*===\s*'1'", main
    ), "main.ts 的旁路装载条件不再是「DEV 且开关 === '1'」两个合取"


# --- 2. dev/ 只能被动态引到 ---


_DEV_REFERENCE: Final[re.Pattern[str]] = re.compile(r"""(?:from|import)\s*\(?['"][^'"]*dev/""")


def test_dev_directory_is_imported_only_by_the_loader() -> None:
    """除 `main.ts` 外，任何前端源文件都不得引用 `dev/`。

    替身一旦被页面直接引，它就在依赖图里了，`import.meta.env.DEV` 那个分支保不住它——
    生产构建会把它连同假数据一起打进产物，而这是本闸要挡的第一形状。
    """
    refs = [
        _rel(p)
        for p in _ts_and_vue()
        if p.parent.name != "dev" and _DEV_REFERENCE.search(_code_text(p))
    ]
    # 红话只报越界的那些：把 `main.ts` 也列进「引用了替身目录」会指向一条合法引用，
    # 而读红话的人下一步就是去删它。
    offenders = sorted(o for o in refs if Path(o).name not in _DEV_IMPORTERS)

    assert not offenders, f"这些文件引用了替身目录：{offenders}"


def test_the_loader_imports_the_bypass_dynamically() -> None:
    """`main.ts` 引 `dev/bypass` 必须是 `await import(...)`，不得写成静态 import。"""
    main = _code_text(_FRONTEND_SRC / "main.ts")

    assert re.search(r"""await\s+import\(\s*['"]\./dev/bypass['"]""", main), (
        "main.ts 不再以动态 import 装载旁路（静态 import 会进依赖图，等于给生产包留后门）"
    )
    static = re.search(r"""^import\s+\{[^}]*installDevBypass[^}]*\}\s+from""", main, re.MULTILINE)
    assert static is None, "main.ts 里出现了 installDevBypass 的静态 import"


# --- 3. 装缝与置位各只有一个调用方 ---


def test_only_the_bypass_installer_calls_the_seam_writers() -> None:
    """`setDevSeam(...)` 与 `markDevBypassActive(...)` 的调用处只允许 `dev/bypass.ts`。

    「谁能打开旁路」必须有唯一答案。声明处不计调用：`export function setDevSeam(` 里名字紧邻
    `function`，按负向后顾排除；声明所在的那份文件另外整份跳过（它自己转调不算泄漏）。
    """
    pattern = re.compile(r"(?<!function )\b(?P<action>" + "|".join(_SINGLE_CALL_ACTIONS) + r")\(")

    found: dict[str, set[str]] = {name: set() for name in _SINGLE_CALL_ACTIONS}
    for path in _ts_and_vue():
        text = _code_text(path)
        for match in pattern.finditer(text):
            action = match.group("action")
            if _rel(path) == _SINGLE_CALL_ACTIONS[action]:
                continue
            found[action].add(_rel(path))

    for action, callers in found.items():
        assert callers == {"frontend/src/dev/bypass.ts"}, (
            f"{action} 的调用方是 {sorted(callers)}，期望只有 dev/bypass.ts"
        )


# --- 4. 替身世界一眼假 ---


_SEED_NAME: Final[re.Pattern[str]] = re.compile(
    r"""^\s*(?:name|title|display_name):\s*'(?P<text>[^']*)'""", re.MULTILINE
)


def test_every_seed_display_name_says_it_is_a_stub() -> None:
    """`dev/world.ts` 里每一枚展示名都要带「替身」字样。

    这条挡的不是代码错误而是**抄读数**：`name: '财务部制度'` 与 `name: '替身库乙：…'` 对界面
    等价，但前者会被抄进台账当成服务端实测。`slug` / `username` 不在射程内（它们不是给人读的
    那一格，且已经带 `dev-` / `dev_` 前缀）。

    **扫描对象是剥注释后的文本**，代价写清：注释里被注掉的一行替身名不在射程内（它不会被渲染，
    所以这一条放过它是取舍而非遗漏）；而 `dev/world.ts` 头注释那句「不用能被误读成真实业务数据的
    串」如果按原文扫，会把自己要举的反例算成一条读数——正是规矩 25 记过的那一形状。
    """
    world = _code_text(_FRONTEND_SRC / "dev" / "world.ts")

    naked = [m.group("text") for m in _SEED_NAME.finditer(world) if "替身" not in m.group("text")]

    assert not naked, f"这些替身展示名不带「替身」字样，会被抄成服务端读数：{naked}"


#: 取钟判据点名必须存在的替身模块（**下限而不是全集**：全集按 glob 现量）。
#: 点名是为了挡一种具体的坏法：目录改名或模块被挪走时 glob 会静默读到更少的文件，
#: 于是「少扫一份」读起来像「全绿」。
_CLOCK_FLOOR: Final[frozenset[str]] = frozenset({"world.ts", "fixtures.ts", "bypass.ts"})


def _dev_modules() -> list[Path]:
    return sorted((_FRONTEND_SRC / "dev").glob("*.ts"))


def test_no_seed_timestamp_comes_from_a_clock() -> None:
    """替身世界不得调用取钟。

    两次刷新之间读数不该跳动——会跳的替身会被读成「数据在变」，而那些变化根本没有服务端来源。
    判据取剥注释后的文本：`dev/world.ts` 的头注释里正写着「常量而不是取钟」那句理由本身。

    **名单从 2026-12-22 起由 glob 派生而不是写死**：此前这里是三份文件的名字排成一行，
    于是新开一份 `dev/` 模块就结构性落在射程外而零红（本格新进的
    `dev/streamFixtures.ts` 正是第四份——它演的是帧序列，最容易顺手用取钟造「逐块到达」的观感）。
    """
    modules = _dev_modules()
    assert modules, "dev 目录里读不到任何 .ts，glob 本身写歪了"
    names = {p.name for p in modules}
    assert _CLOCK_FLOOR <= names, f"替身世界的承重模块少了 {sorted(_CLOCK_FLOOR - names)}"

    for path in modules:
        text = _code_text(path)
        assert "new Date(" not in text and "Date.now(" not in text, (
            f"{_rel(path)} 里出现了取钟调用，读数会随刷新时刻漂移"
        )


# --- 注入侧 ---


def test_makefile_injects_the_switch_only_for_the_bypass_target() -> None:
    """`Makefile` 里只有 `web-dev-bypass` 带开关，且该目标在 `.PHONY` 名单内。

    开关若同时出现在 `web-dev` 上，「无旁路的开发档」就不存在了，同源验收之外那一半也就没了；
    漏进 `.PHONY` 则只在一台恰好有同名文件的机器上才暴露，那种红没人会归因到这一行。
    """
    makefile = _MAKEFILE.read_text(encoding="utf-8")
    lines = makefile.splitlines()

    bypass = re.search(r"^web-dev-bypass:.*?##.*$\n(?:\t.*$\n?)+", makefile, re.MULTILINE)
    plain = re.search(r"^web-dev:.*?##.*$\n(?:\t.*$\n?)+", makefile, re.MULTILINE)
    assert bypass is not None, "Makefile 里没有带说明的 web-dev-bypass 目标"
    assert plain is not None, "无旁路的 web-dev 目标不见了，两档不再是对照关系"

    assert _SWITCH + "=1" in bypass.group(0), "web-dev-bypass 没有把开关置为 1"
    assert _SWITCH not in plain.group(0), "web-dev 也带上了旁路开关，于是没有旁路的开发档不存在了"
    assert bypass.group(0).count(_SWITCH) == 1

    phony = next((line for line in lines if line.startswith(".PHONY:")), "")
    assert "web-dev-bypass" in phony.split(), "web-dev-bypass 未登记进 .PHONY"

    # 两条目标的配方都要真进 `npm run dev`：一个只 echo 的目标在 help 里长得一模一样。
    for target in (bypass, plain):
        assert "run dev" in target.group(0), "开发档目标没有起 Vite"
