"""流式替身（`frontend/src/dev/streamFixtures.ts`）与它那枚缝的结构闸（P8 第三轮格 15）。

立项是用户 2026-12-22 裁定的第 ② 格：「替身层演流式档位（`dev/fixtures.ts` 连 `mode` 都不读）。」
在此之前离线世界切到 `agent` 那一发**放行进真 fetch**（原判据见 `rules/web.md`
「替身层不演流式档位」那一条，2026-12-22 现量），于是「离线 demo 能演 agent 档」这句不成立，
而任务 2 的 §8「agent 档逐块到达」在替身层连载体都没有。

**为什么闸在 Python 侧而不是 node 侧**：本仓前端七道闸全是「读源码文本」型，`make test` 里没有
一行执行替身，`frontend/package.json` 也没有任何 JS 测试运行器；把 node 执行塞进 `make test`
会撞两件事——CI 的 backend job 不装前端依赖（skip 是静默的，规矩 24），且这一族此前的纪律是
「node 不在场就是红不是跳」（`tests/test_frontend_dev_seam.py` 头注）。所以本闸仍按结构读源文本，
**执行级读数走一份手工复核件**（`frontend/scripts/selfcheck-stream-stub.ts`，不在 `make test`
也不在 CI，形状同 `src/kb/tools/probe_*`）。这是一条**已知天花板**而不是遗漏：本文件证「替身
按契约拼帧」，不证「浏览器读得懂那些字节」。

五条承重，各配用例：

1. **缝只换「怎么送出去」**：替身只替换 fetch 本身，返回的仍是一枚真 `Response`，于是首字前信封 /
   无体 / 逐 chunk / 中断那四支与真网络**逐字同判**（另开一条「替身专用」的读流通路，就等于把
   本轮最该被演的那段代码留在离线世界之外）。
2. **帧载荷键集拍的是后端发射器的产物**，不是抄清单——复用 `FRAME_TRUTH`（导入期现量，
   见 `tests/test_frontend_values_contract.py`）。替身多一格，页面就会写出真服务端满足不了的
   分支；少一格，页面那段就永远走不到。
3. **替身不许比后端宽松，也不许比后端多话**：只演后端今天真发的三种帧（`ping` 有名字零发射点，
   `error` 帧的两支触发都在链路深处），账目三格与引用列表**留空而不是编数**（规矩 10：
   「没读到」不许写成 0，替身编一个 128 会被抄进台账）。
4. **档位名单只有一份**：替身演的档必须与 `api/chat.py:ChatMode` 那枚 `Literal` **双向相等**，
   缺省值只许取 `api/enums.ts:DEFAULT_CHAT_MODE`——后端加第三档而替身没跟上，症状是离线世界
   对那一档放行进真 fetch，而横幅不会说这句话。
5. **线上字段名拍端点签名的 AST**：缝交出去的是 `RequestInit`，替身看见的字节与服务端看见的是
   同一份，所以键集要对着 `chat_stream` 的 `Body` 形参比，而不是对着内部类型比。

已知盲区（登记而不是修）：

- 本文件不证替身交出的字节能被 `frameParser.ts` 读回（见上面「为什么闸在 Python 侧」）。
- 替身覆盖哪些流式分支，与 `docs/api.md`「流式问答」小节**没有对拍**——与
  `tests/test_frontend_stub_contract.py` 同一格债，未演分支靠 `declareDevGap` 出声。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Final, get_args

import pytest

from kb.api import chat, stream

# 单一真值源的复用，两处都不是省事：剥注释那套启发式扫两遍就会分叉（同一族判据在
# `test_frontend_dev_seam.py` 已写过它的两条边界），而帧键真值只能由发射器现量。
from test_frontend_dev_seam import _code_text
from test_frontend_values_contract import FRAME_TRUTH

_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
_FRONT: Final[Path] = _ROOT / "frontend" / "src"
_STUB: Final[Path] = _FRONT / "dev" / "streamFixtures.ts"
_SEND: Final[Path] = _FRONT / "sse" / "chatStream.ts"
_BYPASS: Final[Path] = _FRONT / "dev" / "bypass.ts"
_CHAT_ENDPOINT: Final[Path] = _ROOT / "src" / "kb" / "api" / "chat.py"
_STREAM_EMITTER: Final[Path] = _ROOT / "src" / "kb" / "api" / "stream.py"

#: 替身今天演的三种帧。`ping` / `error` 不在里面**不是漏了**：前者后端零发射点，后者的两支
#: 触发（链路失败、预算耗尽）都发生在真链路上，替身编不出来——这条欠账同时写在
#: `dev/bypass.ts` 的 `declareDevGap` 里，由 `test_the_unplayed_branches_still_speak` 钉它没被删。
_PLAYED_FRAMES: Final[frozenset[str]] = frozenset({"meta", "delta", "done"})

#: 替身里那枚「线上形状」interface 的名字。
_WIRE_INTERFACE: Final[str] = "WireChatRequest"

#: 账目三格：真后端交 `null` 说的是「没记账」，界面据此显示「未记账」。替身编一个数就会长出
#: 一条只能从离线世界抄进台账的假读数。
_UNMEASURED_CELLS: Final[frozenset[str]] = frozenset(
    {"tokens_input", "tokens_output", "latency_ms"}
)

#: 界面声明的帧载荷 interface → 替身里构造它的那枚函数。**双向**对拍：多一枚（未登记的载荷
#: 构造点）与少一枚一样红，抄的是 `test_frontend_stub_contract.py` 的 `_STUB_TABLES`。
_STUB_FRAME_BUILDERS: Final[dict[str, str]] = {
    "MetaFrame": "streamMetaFrame",
    "DoneFrame": "streamDoneFrame",
}


class _ScanError(Exception):
    """结构读不出来就抛，不让它退化成「读到空集然后全绿」。"""


# --- 读取件 ---------------------------------------------------------------

#: 帧载荷构造函数的模板纪律：一枚函数、一个返回类型、**一条** `return { ... }`、成员四空格缩进。
#: 改格式等于让本闸失明，所以「读不到」一律抛而不是跳过（与 `dev/fixtures.ts` 的投影表同口径）。
_BUILDER = re.compile(
    r"\nfunction (?P<name>[A-Za-z]\w*)\([^)]*\): (?P<iface>[A-Za-z]\w+) \{\n"
    r"  return \{\n(?P<body>(?: {4}.*\n)+?)  \};\n\}",
)
_MEMBER4 = re.compile(r"^ {4}(?P<key>[A-Za-z_]\w*): (?P<value>.*?),?$", re.MULTILINE)
_MEMBER2 = re.compile(r"^ {2}(?P<key>[A-Za-z_]\w*)\??: ", re.MULTILINE)
_FRAME_CALL = re.compile(r"\bsseFrame\(\s*'(?P<name>[a-z]+)'")
_INTERFACE_BLOCK = re.compile(
    r"\ninterface (?P<name>[A-Za-z]\w+) \{\n(?P<body>.*?\n)\}", re.DOTALL
)
_TIER_TABLE = re.compile(
    r"\nconst TIER_ANSWERS: Readonly<Record<ChatMode, readonly string\[\]>> = \{\n"
    r"(?P<body>.*?\n)\};",
    re.DOTALL,
)
#: 每行结尾的逗号**必须在提取式里**：TS 的数组元素之间要有逗号，而 `'aaa',` 这一行若不匹配逗号，
#: `+` 组就会在第一个元素后停下——症状不是报错而是**只读到首行**，于是「替身」二字只要出现在
#: 首行这发就绿，而它其实没读完那一档。2026-12-22 写实现时发现（RED 期自查），配套
#: `test_every_stub_answer_says_it_is_a_stub` 末尾那条行数对拍就是挡这一发的。
_TIER_BODY = re.compile(
    r"^ {2}(?P<key>\w+): \[\n(?P<lines>(?: {4}'.*',?\n?)+)", re.MULTILINE
)
_TIER_LINE = re.compile(r"^ {4}'", re.MULTILINE)
_GAP_CALL = re.compile(r"declareDevGap\((?P<args>.*?)\);", re.DOTALL)
_STRING_LITERAL = re.compile(r"'([^']*)'")
#: 替身那枚线格式函数的骨架：一参数表、一条 `return` 反引号串。
_TS_FRAME_FN = re.compile(
    r"function sseFrame\((?P<params>[^)]*)\): string \{\n  return `(?P<tpl>[^`]*)`;\n\}",
)
_TS_SLOT = re.compile(r"\$\{([^}]*)\}")


def _code(path: Path) -> str:
    if not path.is_file():
        pytest.fail(f"在场性不成立：{path.relative_to(_ROOT).as_posix()} 不在盘上（本闸不 skip）")
    return _code_text(path)


def _raw(path: Path) -> str:
    if not path.is_file():
        pytest.fail(f"在场性不成立：{path.relative_to(_ROOT).as_posix()} 不在盘上（本闸不 skip）")
    return path.read_text(encoding="utf-8")


def _builders(text: str) -> dict[str, tuple[str, dict[str, str]]]:
    """`{interface 名: (函数名, {键: 值字面串})}`。读出空表是红，不是绿。"""
    found: dict[str, tuple[str, dict[str, str]]] = {}
    for match in _BUILDER.finditer(text):
        iface = match.group("iface")
        if iface in found:
            msg = f"{iface} 有两处 return 载荷，本闸按「一型一构造点」读"
            raise _ScanError(msg)
        members = {m.group("key"): m.group("value") for m in _MEMBER4.finditer(match.group("body"))}
        if not members:
            msg = f"{match.group('name')} 的 return 载荷读出零成员（判据自己瞎了）"
            raise _ScanError(msg)
        found[iface] = (match.group("name"), members)
    if not found:
        msg = "替身里一枚帧载荷构造函数都没读到（模板纪律被改了？）"
        raise _ScanError(msg)
    return found


def _check_registration(builders: dict[str, tuple[str, dict[str, str]]]) -> None:
    """登记表与树上读到的构造点双向相等（抽成纯函数是为了给它一发反向对照）。"""
    assert set(builders) == set(_STUB_FRAME_BUILDERS), (
        f"替身构造的帧载荷是 {sorted(builders)}，登记表是 {sorted(_STUB_FRAME_BUILDERS)}"
    )
    for iface, name in _STUB_FRAME_BUILDERS.items():
        assert builders[iface][0] == name, (
            f"{iface} 由 {builders[iface][0]} 构造，登记表写的是 {name}"
        )


def _check_frame_keys(iface: str, members: dict[str, str]) -> None:
    truth = set(FRAME_TRUTH[iface])
    assert set(members) == truth, (
        f"{iface} 替身独有 {sorted(set(members) - truth)}；"
        f"后端有而替身没填 {sorted(truth - set(members))}"
    )


def _escape(text: str) -> str:
    """把模板骨架里的换行画出来再比——`"a\nb"` 与 `"a\n\nb"` 直接 print 出来看着一样。

    红话必须能分辨那两处差别，否则这一发红了也读不出差在哪一个换行上。
    """
    return text.replace("\n", "\\n")


def _endpoint_body_params() -> list[str]:
    """`chat_stream` 签名里带 `Body(...)` 注解的形参名——**线上字段名的唯一真值源**。

    按注解的源码文本判而不是按类型判：这四枚的共同点正是「它们在请求体里」，而 `Request` 与
    那几枚依赖注入没有 `Body(`。读出空集是红。
    """
    tree = ast.parse(_CHAT_ENDPOINT.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "chat_stream":
            names: list[str] = []
            for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
                annotation = ast.unparse(arg.annotation) if arg.annotation is not None else ""
                if "Body(" in annotation:
                    names.append(arg.arg)
            if not names:
                msg = "chat_stream 的 Body 参数读出空集（端点签名换了形状）"
                raise _ScanError(msg)
            return names
    msg = "src/kb/api/chat.py 里没有 chat_stream 这个函数"
    raise _ScanError(msg)


def _backend_frame_template() -> tuple[str, list[str], str]:
    """后端 `encode_sse` 的**返回模板**（字面骨架 + 插值名），不是它 docstring 里那句散文。

    返回 `(骨架, 插值名, 参数表)`。按 AST 读 f-string：docstring 里写着同一串形状，
    而它是散文——改实现不会让它红，拿它对拍等于拿注释当契约（同一族的判例是
    「读源码文本的闸把注释里的名字数成使用点」）。读不出唯一一枚 f-string return 就抛：
    空骨架与「一致」在断言上同形。
    """
    tree = ast.parse(_STREAM_EMITTER.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name != "encode_sse":
            continue
        joined: list[ast.JoinedStr] = []
        for stmt in ast.walk(node):
            if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.JoinedStr):
                joined.append(stmt.value)
        if len(joined) != 1:
            msg = f"encode_sse 的 f-string return 读到 {len(joined)} 处，本闸按「一函数一模板」读"
            raise _ScanError(msg)

        parts: list[str] = []
        slots: list[str] = []
        for value in joined[0].values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue):
                slots.append(ast.unparse(value.value))
                parts.append("\x00")
            else:
                msg = f"encode_sse 的模板里出现意料外的节点 {type(value).__name__}"
                raise _ScanError(msg)
        if not slots:
            msg = "encode_sse 的模板读出零插值（判据自己瞎了）"
            raise _ScanError(msg)
        params = ", ".join(arg.arg for arg in node.args.args)
        return "".join(parts), slots, params

    msg = "src/kb/api/stream.py 里没有 encode_sse 这个函数"
    raise _ScanError(msg)


def _backend_dumps_kwargs() -> dict[str, str]:
    """`encode_sse` 里那次 `json.dumps` 的关键字参数名 → 源码字面串。"""
    tree = ast.parse(_STREAM_EMITTER.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name != "encode_sse":
            continue
        for call in (n for n in ast.walk(node) if isinstance(n, ast.Call)):
            if ast.unparse(call.func).endswith("dumps"):
                return {kw.arg or "": ast.unparse(kw.value) for kw in call.keywords}
        msg = "encode_sse 里没有 json.dumps 调用（换序列化器了？）"
        raise _ScanError(msg)
    msg = "src/kb/api/stream.py 里没有 encode_sse 这个函数"
    raise _ScanError(msg)


_TS_ESCAPE = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "\\": "\\",
    "`": "`",
    "$": "$",
}


def _decode_ts_escapes(text: str) -> str:
    """把 TS 模板字面量里的**源码转义**展开成字符本体。

    两侧换行的表示天然不同形：后端那枚走 AST，拿到的是**真换行**（f-string 已解码）；
    替身这枚是从源文本里正则截出来的，拿到的是**反斜杠加 n 两个字符**。首跑就红在这一格，
    而红话读起来像「替身少了空行」——那是判据自己写歪，不是世界坏了。
    认不出的转义**抛而不是原样留**：留着会让下一次 `\\uXXXX` 静默比出一个「不一致」，
    把读者指向错的地方。
    """
    out: list[str] = []
    rest = text
    while True:
        idx = rest.find("\\")
        if idx < 0:
            out.append(rest)
            return "".join(out)
        out.append(rest[:idx])
        marker = rest[idx + 1 : idx + 2]
        if marker not in _TS_ESCAPE:
            msg = f"替身模板里出现未登记的 TS 转义 \\{marker}（展开式要一起改）"
            raise _ScanError(msg)
        out.append(_TS_ESCAPE[marker])
        rest = rest[idx + 2 :]


def _stub_frame_template() -> tuple[str, list[str], str]:
    """替身 `sseFrame` 的线格式模板：骨架、插值名、参数表原文。

    骨架与插值的形状与 `_backend_frame_template` 逐字对齐，好让两侧能直接比字符串
    （对齐包含换行：见 `_decode_ts_escapes`）。
    """
    fn = _TS_FRAME_FN.search(_raw(_STUB))
    if fn is None:
        msg = "读不到替身里的 sseFrame 函数（模板纪律改了？）"
        raise _ScanError(msg)

    pieces = _TS_SLOT.split(_decode_ts_escapes(fn.group("tpl")))
    # `split` 带捕获组 ⇒ 偶数位是字面段、奇数位是插值名，与后端那枚同序对齐。
    scaffold = "".join("\x00" if i % 2 == 1 else piece for i, piece in enumerate(pieces))
    slots = [piece.strip() for i, piece in enumerate(pieces) if i % 2 == 1]
    if not slots:
        msg = "替身的 sseFrame 模板读出零插值（判据自己瞎了）"
        raise _ScanError(msg)
    return scaffold, slots, fn.group("params").strip()


# --- 1. 缝只换「怎么送出去」 ---


def test_the_stream_seam_replaces_only_the_send() -> None:
    """缝是一枚可空的模块变量 + 一次 `??`，而 `await fetch(` 在这份文件里只剩一处。

    为什么钉 `??` 而不是钉 if 分支：分支写法迟早会长出「替身命中就走另一套读流」的第二条通路，
    而那条通路才是本轮最没人验的东西。
    """
    code = _code(_SEND)

    assert re.search(r"^let devStreamFetch: DevStreamFetch \| null = null;$", code, re.MULTILINE)
    assert code.count("devStreamFetch ?? ") == 1, "缝的比较点不止一处"
    assert code.count("await fetch(") == 1, "fetch 的调用点不再唯一"
    assert code.count("function browserFetch(") == 1, "包装函数不再唯一（会多出一条绕开缝的通路）"
    # **写点**而不是函数名：2026-12-22 变异复验时量到「再 export 一枚别名的 setter」不红——
    # 上面几发数的都是名字，而名字换个拼法就绕过。后门要落在「谁能改写那枚模块变量」上。
    writes = re.findall(r"(?<![\w.])devStreamFetch\s*=(?!=)", code)
    assert len(writes) == 1, f"缝的写点有 {len(writes)} 处，期望只有 setDevStreamFetch 那一处"


def test_the_seam_writer_is_declared_and_installed_once() -> None:
    """`setDevStreamFetch` 在 `chatStream.ts` 声明一次，且 `bypass.ts` 装它。

    「谁能打开旁路」仍要有唯一答案：调用侧的名单住在 `tests/test_frontend_dev_seam.py` 的
    `_SINGLE_CALL_ACTIONS`（那里钉「只有 `dev/bypass.ts` 调它」），这里只钉它确实在场。
    """
    assert _code(_SEND).count("export function setDevStreamFetch(") == 1
    assert "setDevStreamFetch(devStreamFetch);" in _code(_BYPASS)


# --- 2. 帧载荷键集拍后端发射器的产物 ---


def test_the_stub_frame_builders_are_exactly_the_registered_pair() -> None:
    _check_registration(_builders(_code(_STUB)))


@pytest.mark.parametrize("iface", sorted(_STUB_FRAME_BUILDERS))
def test_each_stub_frame_matches_the_emitted_key_set(iface: str) -> None:
    _, members = _builders(_code(_STUB))[iface]
    _check_frame_keys(iface, members)


def test_the_frame_truth_still_covers_both_frames() -> None:
    """正对照：`FRAME_TRUTH` 里那两枚确实非空——本文件的对拍不是拿空集比空集。

    这一族在 2026-12-22 量过一次「量词少写一个，整族静默读空集」，复用别人算好的真值
    不等于复用别人验过的眼睛。
    """
    for iface in sorted(_STUB_FRAME_BUILDERS):
        assert len(FRAME_TRUTH[iface]) > 0, f"{iface} 的后端帧形读出空集"


# --- 3. 不演后端不发的帧，不编没量到的数 ---


def test_the_stub_plays_only_frames_the_backend_emits() -> None:
    played = {m.group("name") for m in _FRAME_CALL.finditer(_code(_STUB))}

    assert played <= set(stream.FRAME_NAMES), f"替身发了后端帧名全集之外的帧：{sorted(played)}"
    assert played == _PLAYED_FRAMES, (
        f"替身演的帧是 {sorted(played)}，登记的是 {sorted(_PLAYED_FRAMES)}——"
        "多演一档要先证后端有发射点，少演一档要同时改 declareDevGap"
    )


def test_the_frame_encoder_mirrors_the_backend_template() -> None:
    """线格式逐字对拍 `encode_sse`：`event: <名>` + `data: <一行 JSON>` + 空行收尾。

    为什么在「帧名集合」之外单独立一发：上一发拍的是名字，它看不见**分隔符**。
    少一个空行时 `frameParser.ts` 会把两帧读成一帧（`sseFrame` 的注释自己写了这条后果），
    而替身与真服务端在这一点上原本没有任何对拍——两侧各自绿。

    三件一起拍，缺一件都留着一段「看起来像镜像」的余地：骨架字符串相等（含那两个换行）、
    参数次序同为「帧名在前、载荷在后」、序列化两侧同侧（后端 `ensure_ascii=False` 加紧凑
    分隔符，对 TS 侧无第二、三参的 `JSON.stringify`）。最后那件拍的是**汉字不进转义通路**：
    两侧一旦有一侧转义，替身就演不出「一个汉字被切在 chunk 边界上」。
    """
    py_scaffold, py_slots, py_params = _backend_frame_template()
    ts_scaffold, ts_slots, ts_params = _stub_frame_template()

    assert py_scaffold == ts_scaffold, (
        f"后端线格式骨架 {_escape(py_scaffold)}，替身是 {_escape(ts_scaffold)}"
    )
    assert len(py_slots) == len(ts_slots) == 2, (
        f"插值枚数两侧不等：后端 {py_slots}，替身 {ts_slots}"
    )
    assert py_params == "event, data", f"后端 encode_sse 的参数表变成 {py_params!r}"
    assert ts_params.startswith("event: string, data"), (
        f"替身 sseFrame 的参数表变成 {ts_params!r}（次序或名字与后端脱钩）"
    )
    assert py_slots == ["event", "payload"], f"后端模板的插值换了名字：{py_slots}"

    dumps = _backend_dumps_kwargs()
    assert dumps.get("ensure_ascii") == "False", f"后端 dumps 的关键字是 {dumps}"
    assert "separators" in dumps, "后端不再钉紧凑分隔符，替身那侧的 JSON.stringify 要一起重读"
    assert ts_slots[1] == "JSON.stringify(data)", (
        f"替身的载荷序列化写成 {ts_slots[1]!r}，与后端不同侧（会转义汉字或插进空格）"
    )


def test_the_frame_template_scan_bites_on_a_dropped_blank_line() -> None:
    """正对照：本闸的骨架比较不是恒真——把收尾空行少写一个就该红。

    这一族在 2026-12-22 学过的课是「提取式自己瞎了会读成一致」，所以骨架对拍必须有一发
    由**构造出来的**漂移喂进去，而不是只信盘上这一份恰好对得上。
    """
    scaffold, slots, params = _stub_frame_template()

    assert "\n\n" in scaffold, f"替身模板里没有空行收尾：{_escape(scaffold)}"
    assert slots and params, "替身模板读出空的插值或参数表（提取式瞎了）"
    assert scaffold.replace("\n\n", "\n", 1) != scaffold, "骨架对拍退化成了与常量比常量"


def test_the_unmeasured_cells_stay_null_and_citations_stay_empty() -> None:
    _, done = _builders(_code(_STUB))["DoneFrame"]

    invented = {k: v for k, v in done.items() if k in _UNMEASURED_CELLS and v != "null"}
    assert not invented, f"替身编了账目读数：{invented}（后端交 null 说的是「没记账」）"
    assert done["citations"] == "[]", f"替身的引用列表是 {done['citations']}，本机没有可指的真块"


def test_the_meta_chain_cell_comes_from_the_request_not_a_literal() -> None:
    """`chain` 的值必须是参数而不是字面串。

    写死 `'fixed'` 的替身会让「切了档而元信息格还是旧链」在离线世界永远演不出来——而那正是
    任务 2 第 ③ 格要在界面上看见的东西。真服务端那一格来自端点入参（`api/chat.py` 把同一个
    `mode` 既交给分派又交进 `meta_frame(chain=turn.mode)`）。
    """
    _, meta = _builders(_code(_STUB))["MetaFrame"]
    value = meta.get("chain", "")

    assert value and not value.startswith("'"), f"chain 被写成了字面串 {value!r}"


def test_the_stub_never_picks_the_tier_itself() -> None:
    """档位词汇只许从 `api/enums.ts` 取，不许在替身里写死 `'fixed'`。

    后端那枚缺省值有一发单独的标量闸（`PYTHON_SCALARS`），替身抄一份字面串就会在它翻向时继续
    演旧档——那是「两份真值」最典型的长法。
    """
    code = _code(_STUB)
    importing = re.search(r"import \{(?P<names>[^}]*)\} from '\.\./api/enums';", code, re.DOTALL)
    assert importing is not None, "替身没有从 api/enums 取词汇表"
    names = {n.strip() for n in importing.group("names").split(",") if n.strip()}
    assert {"CHAT_MODES", "DEFAULT_CHAT_MODE"} <= names, (
        f"替身从 api/enums 只取了 {sorted(names)}"
    )


# --- 4. 档位名单与线上字段名只有一份 ---


def test_the_tier_table_equals_the_backend_literal() -> None:
    """替身演的档位与 `api/chat.py:ChatMode` **双向相等**。

    少一档：离线世界对那一档放行进真 fetch，横幅不会说这句话；
    多一档：替身演一段真服务端会 422 掉的形状。两种都是「替身比后端宽松/多话」。
    """
    table = _TIER_TABLE.search(_raw(_STUB))
    assert table is not None, "读不到 TIER_ANSWERS 那张表（模板纪律被改了？）"
    played = {m.group("key") for m in _MEMBER2.finditer(table.group("body"))}
    truth = set(get_args(chat.ChatMode))

    assert played == truth, f"替身演 {sorted(played)}，后端 ChatMode 是 {sorted(truth)}"


def test_every_stub_answer_says_it_is_a_stub() -> None:
    """每一档的正文都要带「替身」字样。

    与 `test_frontend_dev_seam.py::test_every_seed_display_name_says_it_is_a_stub` 同一条纪律，
    挡的不是 bug 而是**抄读数**：流式正文是这一族最容易被截图进台账的一格。
    """
    table = _TIER_TABLE.search(_raw(_STUB))
    assert table is not None, "读不到 TIER_ANSWERS 那张表"
    tiers = list(_TIER_BODY.finditer(table.group("body")))
    assert tiers, "档位表读出零成员（提取式或模板变了）"
    naked = [m.group("key") for m in tiers if "替身" not in m.group("lines")]

    assert not naked, f"这些档位的替身正文不带「替身」字样，会被抄成服务端读数：{naked}"

    # 提取式的**行数**必须等于源码里的行数：少了就是它在中途停下（首版就是这样只读到每档第一行，
    # 而它照样绿——「读到一点」比「读到零」更难发现，因为红话不会写出来）。
    read = sum(m.group("lines").count("\n") for m in tiers)
    written = len(_TIER_LINE.findall(table.group("body")))
    assert read == written, (
        f"档位表里有 {written} 行正文，提取式只读到 {read} 行（提取式被逗号截断）"
    )


def test_the_wire_interface_equals_the_endpoint_body_params() -> None:
    """替身读的键是**线上名**，且与端点的 `Body` 形参双向相等。"""
    code = _code(_STUB)
    block: re.Match[str] | None = None
    for candidate in _INTERFACE_BLOCK.finditer(code):
        if candidate.group("name") == _WIRE_INTERFACE:
            block = candidate
            break
    assert block is not None, f"读不到 {_WIRE_INTERFACE} 那枚 interface"
    wire = {m.group("key") for m in _MEMBER2.finditer(block.group("body"))}
    assert wire, f"{_WIRE_INTERFACE} 读出零成员（判据自己瞎了）"
    truth = set(_endpoint_body_params())

    assert wire == truth, f"替身读到的线上键 {sorted(wire)} 与端点 Body 形参 {sorted(truth)} 不符"


def test_the_endpoint_body_scan_finds_the_four_documented_params() -> None:
    """正对照：上面那发的真值源不是瞎的（今天恰为四枚且点名 question / mode）。

    缺这一发，「`_endpoint_body_params()` 读出空集」与「端点真的只剩四枚」在断言上同形。
    """
    names = _endpoint_body_params()

    assert set(names) == {"question", "session_id", "kb_ids", "mode"}, names
    assert len(names) == len(set(names)), "同名 Body 参数出现两次，AST 扫描的形状变了"


# --- 5. 改口与发声 ---


def test_the_retracted_sentence_is_gone_from_the_whole_frontend() -> None:
    """旧那句「流式问答不走替身」在 `frontend/src` 任何角落都不许还在场（**含注释**）。

    判据故意不剥注释：那句假话此前就住在注释里，而它一旦留下就会同时误导读者与下一次 grep。
    """
    stale = [
        p.relative_to(_FRONT).as_posix()
        for p in sorted(_FRONT.rglob("*"))
        if p.is_file()
        and p.suffix in {".ts", ".vue"}
        and "不走替身" in _raw(p)
    ]

    assert not stale, f"这些文件还写着流式不走替身：{stale}"


def test_the_unplayed_branches_still_speak() -> None:
    """未演的两支（首字之后的 `error` 帧、`ping`）必须在 `declareDevGap` 里出声。

    替身少演一支而没人说，症状是「离线全绿所以这一支没问题」——那是把射程读成完成度。
    """
    code = _code(_BYPASS)
    spoken = " ".join(
        " ".join(_STRING_LITERAL.findall(m.group("args")))
        for m in _GAP_CALL.finditer(code)
    )
    assert spoken, "bypass.ts 里一条 declareDevGap 都没读到"

    assert "error" in spoken, "bypass.ts 不再声明『error 帧未演』这一格欠账"
    assert "ping" in spoken, "bypass.ts 不再声明『ping 帧未演』这一格欠账"


# --- 6. 闸自己的牙齿 ---


def test_the_builder_scan_raises_instead_of_reading_empty() -> None:
    """两种「读不到」都必须抛：整份文件没有构造点、同一型有两处载荷。

    不抛就会退化成静默通过——本族第一道闸在 2026-12-22 已为这一形状付过一次代价。
    """
    with pytest.raises(_ScanError):
        _builders("export const nothing = 1;\n")

    real = _code(_STUB)
    duplicated = real + real[real.index("\nfunction streamDoneFrame") :]
    with pytest.raises(_ScanError):
        _builders(duplicated)


def test_the_registration_check_bites_on_a_renamed_builder() -> None:
    builders = _builders(_code(_STUB))
    renamed = {k: (f"bogu{name}", members) for k, (name, members) in builders.items()}

    with pytest.raises(AssertionError):
        _check_registration(renamed)
    _check_registration(builders)


def test_the_key_check_bites_on_a_mutated_member() -> None:
    """反向对照：把替身终帧的一枚键改名，键集对拍当场红。"""
    _, done = _builders(_code(_STUB))["DoneFrame"]
    mutated = dict(done)
    mutated.pop("ordinal")
    mutated["ordinal_bogu"] = "0"

    with pytest.raises(AssertionError):
        _check_frame_keys("DoneFrame", mutated)
    _check_frame_keys("DoneFrame", done)


def test_the_played_frame_names_are_read_off_a_live_extractor() -> None:
    """正对照：帧名提取式在真实树上读得到，且改名后读到的是改名而不是空集。"""
    code = _code(_STUB)
    assert _FRAME_CALL.search(code) is not None, "帧名提取式在真实树上就读不到——本闸是瞎的"
    poisoned = _FRAME_CALL.sub("sseFrame('bogu'", code)
    played = {m.group("name") for m in _FRAME_CALL.finditer(poisoned)}

    assert played == frozenset({"bogu"})
