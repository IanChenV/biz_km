"""归因榜（一次问答的在线归因）在**界面侧**的对拍闸（P8 第三轮 任务 3 的第 6 步，第九道）。

任务书在这一格只写了一句：「`frontend` 问答详情加一块 trace 折叠区（并加第九道对拍闸）」。
**为什么要单独一道闸而不是并进既有八道**：既有闸的射程是「键集 / 值域 / 调用点字面量」，
而这一面唯一承重的东西是**渲染层的取舍**——「这块内容掉在哪一档」这句话全靠界面
「不补空档、不重排、不把 `truncated` 两句并成一句、不把 404 说成『不是你的』」四件事成立。
那四件事没有一件能从键集读出来：键集全对而页面把榜画成 `TRACE_STAGES.map(...)`，
DEV 与 `make test` 双双绿，而屏幕上多出来的那一档是**编造**（`docs/api.md` 明写
「库里缺哪档就没有哪一档」）。这一族正是 `rules/web.md` 反复登记的「绿了不代表对」，
所以它需要自己的锚，而不是借别人的锚。

四条纪律承既有八道与本仓规矩：

1. **真值只从 Python 对象现量**（`kb.api.qa_trace` 的路由树、`services/qanswer/traces.py`
   的那句 404、`services/retrieval/trace.py` 的 `TraceStage` / `TRACE_WIDTH`），
   **不读 `docs/api.md`**——文档漂了自有 `tests/test_api_docs.py` 管，本闸再抄文档就是
   「两边一起错而闸绿」。
2. **剥注释之后判**：`.vue` 与 `.ts` 的头注是解释「为什么不这么做」该待的地方，里面有被禁的
   名字（`RouterLink`、`TRACE_WIDTH`）；把它们数成使用点正是第 06 片末条登记过的坏法。
   剥除式自己配一发正负对照（`test_the_comment_strip_keeps_real_sites_and_drops_prose`）。
3. **读不出形状就抛（`_ShapeError`），不返回空集**：失配返回空会让「逐条断言」对空表恒真，
   那是这一族闸最安静的坏法（`rules/web.md` 与 `kb-migration-change` 都记过同一条）。
4. **每一发配一发反证**（把已知写歪的样本喂进同一个判据函数）。判据自身的自洽性不被 RED 档
   检验（全局硬规矩 24 末条），所以只能就地钉。

盲区（明登记，不伪装成已覆盖）：

- 本闸**读源码文本，不执行 TypeScript、不起浏览器**。「键集对、分支对，但某一句中文话术写反了」
  不在射程内；「展开按钮真的能点开」也不在——那一档今天的载体是 `docs/demo/` 的定高视口截图
  （零断言、无门禁，是资产不是验收）。
- 种子的上界对拍证的是**替身不许比后端宽松**，不证后端自己没写宽——后端的界住在
  `tests/test_qa_trace_persistence.py` 与 `tests/test_api_qa_trace.py`。
- 本闸只管归因榜这一面，不改既有八道对任何面的射程。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

import pytest

from kb.api import qa_trace
from kb.services.qanswer import traces as trace_reads
from kb.services.retrieval import trace as trace_board

_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
_FRONTEND: Final[Path] = _ROOT / "frontend" / "src"

_API_FILE: Final[str] = "api/qaTrace.ts"
_BLOCK_FILE: Final[str] = "features/qa/RetrievalTraceBlock.vue"
_PAGE_FILE: Final[str] = "features/qa/QaSessionPage.vue"
_WORLD_FILE: Final[str] = "dev/traceWorld.ts"
_STUB_FILE: Final[str] = "dev/traceResponses.ts"
_FIXTURES_FILE: Final[str] = "dev/fixtures.ts"

#: 允许在**代码**（非注释）里出现归因端点路径串的两处：端点层那枚函数、替身那支路由匹配。
#: 第三处就意味着有人绕过 `api/` 拼 URL，或替身与契约各持一份路径真值。
_PATH_LITERALS_ALLOWED_IN: Final[frozenset[str]] = frozenset({_API_FILE, _STUB_FILE})

#: 全站唯一的两枚 fetch 缝（`api/client.ts` 与 `sse/chatStream.ts`）。归因榜必须复用前者。
_FETCH_SEAMS: Final[frozenset[str]] = frozenset({"api/client.ts", "sse/chatStream.ts"})

#: 归因路径的判定串。不带前导斜杠，因为替身那一支写的是**正则字面量**（斜杠要转义成 `\/`），
#: 带上前导斜杠就会漏掉它——而「漏掉替身那一份」读起来与「替身没有那一支」在集合上逐字同形。
_TRACE_PATH: Final[str] = "v1/qa/messages"

#: 替身里**刻意**登记的库外档名：它存在的唯一理由是让「后端认不出就原样交出并排在已知档之后」
#: 这一档在 DEV 里有对象可画（`docs/api.md` 的 `stage` 那一行），并由页面那发未知档告警接住。
#: 名单外的未知档名一律红——「多一档」与「少一档」在这里是两个方向不同的错。
_ALLOWED_UNKNOWN_STAGES: Final[frozenset[str]] = frozenset({"graph_walk"})


class _ShapeError(RuntimeError):
    """源码里读不出期望的形状。抛而不返回空集：空集会让判据对「什么都没读到」恒真。"""


# --------------------------------------------------------------------- 读文件与剥注释


def _read(relative: str) -> str:
    path = _FRONTEND / relative
    if not path.is_file():
        pytest.fail(f"前端文件不在场：{relative}（本闸不 skip）")
    return path.read_text(encoding="utf-8")


def _code(relative: str) -> str:
    """剥掉行注释、块注释与 HTML 注释，**保留字符串内容**。

    与 `tests/test_frontend_stub_contract.py` 的剥除式不是一套：那一发要把键读成结构
    （串内容对它无意义，所以连字符串一起抹），本闸要读**话术**（串内容就是判据主语）。
    两条各自成立，合并会让其中一条失明。
    """
    return _strip_comments(_read(relative))


def _strip_comments(text: str) -> str:
    out: list[str] = []
    index = 0
    length = len(text)
    quote = ""
    while index < length:
        char = text[index]
        nxt = text[index + 1] if index + 1 < length else ""
        if quote:
            if char == "\\":
                out.append(char)
                if index + 1 < length:
                    out.append(text[index + 1])
                    index += 2
                    continue
                index += 1
                continue
            out.append(char)
            if char == quote:
                quote = ""
            index += 1
            continue
        if char in {'"', "'", "`"}:
            quote = char
            out.append(char)
            index += 1
            continue
        if char == "/" and nxt == "/":
            while index < length and text[index] != "\n":
                index += 1
            continue
        if char == "/" and nxt == "*":
            end = text.find("*/", index + 2)
            stop = length if end == -1 else end + 2
            out.append("\n" * text[index:stop].count("\n"))
            index = stop
            continue
        if text.startswith("<!--", index):
            end = text.find("-->", index + 4)
            stop = length if end == -1 else end + 3
            out.append("\n" * text[index:stop].count("\n"))
            index = stop
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _unglue(text: str) -> str:
    """把正则字面量里的转义斜杠还原成斜杠，好让「同一个路径」在两种写法上可比。

    不做这一步，替身那一支（写成 `/^\\/v1\\/qa…$/`）就会从名单里缺席，而缺席与「替身压根
    没有这一支」在集合上同形——那是本闸最不该有的一种绿。
    """
    return text.replace("\\/", "/")


def _frontend_sources() -> list[str]:
    """`frontend/src` 下每一枚 `.ts` / `.vue` 的相对路径。"""
    return sorted(
        str(path.relative_to(_FRONTEND))
        for pattern in ("*.ts", "*.vue")
        for path in _FRONTEND.rglob(pattern)
    )


# --------------------------------------------------------------------- 1. 端点串 ↔ 路由树


_JSON_CALL: Final[re.Pattern[str]] = re.compile(
    r"requestJson<(\w+)>\(\s*'(?P<method>[A-Z]+)',\s*`(?P<path>[^`]*)`\s*\)"
)
_PATH_PARAM: Final[re.Pattern[str]] = re.compile(r"\{([a-z_]+)\}")


def _backend_trace_route() -> tuple[str, set[str]]:
    """后端运行时的那一枚归因路由 (path, methods)——**按路由树现量**。"""
    named = [
        route
        for route in qa_trace.router.routes
        if str(getattr(route, "path", "")).endswith("/trace")
    ]
    if len(named) != 1:
        msg = f"`kb.api.qa_trace` 的路由树里 /trace 那一枚量到 {len(named)} 条，期望恰好一条"
        raise _ShapeError(msg)
    return str(named[0].path), set(named[0].methods)


def _camel(name: str) -> str:
    """`message_id` → `messageId`（界面模板插值用驼峰，同 `router.ts` 的段名口径）。"""
    head, *tail = name.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in tail)


def _check_route(source: str) -> None:
    """路径模板、HTTP 方法、返回类型名三件同时对拍后端。抽成函数好让反证喂假样本。"""
    path, methods = _backend_trace_route()
    calls = list(_JSON_CALL.finditer(source))
    if len(calls) != 1:
        msg = f"归因端点层量到 {len(calls)} 处 requestJson 调用，期望恰好一处"
        raise _ShapeError(msg)
    call = calls[0]
    type_name, method, template = call.group(1), call.group("method"), call.group("path")

    assert "GET" in methods, f"后端这一枚路由的方法集是 {sorted(methods)}，不含 GET"
    assert method == "GET", f"界面发的是 {method}，后端只认 GET"
    expected = _PATH_PARAM.sub(lambda match: "${" + _camel(match.group(1)) + "}", path)
    assert template == expected, f"路径模板漂移：界面写 {template!r}，后端路由是 {path!r}"
    assert type_name == "TraceReadingBody", (
        f"返回类型名是 {type_name}，契约里与文档小节同名的那枚是 TraceReadingBody"
    )


def test_the_trace_call_site_matches_the_declared_route() -> None:
    """界面那一发 `requestJson` 与 `kb.api.qa_trace` 的运行时路由逐字对得上。

    键集那族闸拍的是**响应里有哪些键**，从不拍**这响应是从哪个 URL 读来的**——于是「路径段名
    写歪一个字母」在既有八道里全绿，症状是永远 404；而 404 在界面上恰好有一格**合法**文案，
    于是坏掉的样子与「这一条确实没有榜」在画面上逐字同形。
    """
    _check_route(_code(_API_FILE))


def test_a_drifted_path_or_method_is_reported() -> None:
    """上一发的牙齿：段名少一个字母、方法换成 POST，两样各自响。"""
    code = _code(_API_FILE)
    with pytest.raises(AssertionError, match="路径模板漂移"):
        _check_route(code.replace("${messageId}", "${massageId}"))
    with pytest.raises(AssertionError, match="后端只认 GET"):
        _check_route(code.replace("'GET', `/v1/qa", "'POST', `/v1/qa"))


# --------------------------------------------------------------------- 2. 只有一枚消费点


def test_the_endpoint_has_exactly_one_call_site() -> None:
    """声明一处、消费一处，且没有第二处摸得到这枚端点。"""
    declared = re.findall(r"export async function readMessageTrace", _code(_API_FILE))
    assert len(declared) == 1, f"端点声明量到 {len(declared)} 处，期望恰好一处"

    hits = {
        relative: len(re.findall(r"\breadMessageTrace\s*\(", _code(relative)))
        for relative in _frontend_sources()
        if relative != _API_FILE
    }
    used = {name: count for name, count in hits.items() if count}
    assert used == {_BLOCK_FILE: 1}, f"消费点应当只有归因块一处，实量 {used}"


def test_the_path_is_not_hand_written_and_no_third_fetch_seam_appears() -> None:
    """路径串只在两处合法在场，且 fetch 缝仍是全站那两枚。

    绕过 api 层的那一发是这一族最便宜的坏法：`fetch('/v1/qa/messages/…/trace')` 写得出来、
    跑得通，且从此对键集对拍完全隐形（那一族扫的是投影构造器，不是裸 fetch）。两枚名单都是
    **双向**的：多一处红（有人手拼 URL），少一处也红（判据瞎了）。
    """
    with_path = {name for name in _frontend_sources() if _TRACE_PATH in _unglue(_code(name))}
    assert with_path == _PATH_LITERALS_ALLOWED_IN, (
        f"归因路径串的代码级落点应当恰是名单那两处，实量 {sorted(with_path)}"
    )
    seams = {name for name in _frontend_sources() if re.search(r"\bfetch\s*\(", _code(name))}
    assert seams == _FETCH_SEAMS, f"fetch 缝从 {sorted(_FETCH_SEAMS)} 变成 {sorted(seams)}"


# --------------------------------------------------------------------- 3. 那句 404 只有一句


def test_the_missing_message_sentence_is_the_services_one() -> None:
    """替身回的 404 文案逐字等于服务层那枚常量，端点层散文里也点名同一句。

    后端把四种事实并成一句是**裁定**（拆开就是一台存在性预言机）。替身跟着并，页面才演得出那一句；
    替身自己发明第二句，页面就会写出一段真服务端永不产出的话术——而 DEV 全绿。
    三方对撞：服务层常量 / 替身字面串 / 端点层头注。最后那一格用**不剥注释**的原文判，因为该文件
    不产 404 串（它只把 `ApiError` 原样抛上去），散文是它唯一的点名处——**这是注释级对拍**，
    射程如实写明而不是冒充结构级。
    """
    truth = trace_reads._MESSAGE_MISSING
    literals = re.findall(r"fail\(404,\s*'not_found',\s*'([^']*)'\)", _code(_STUB_FILE))
    assert literals == [truth], f"替身的 404 句是 {literals}，服务层那句是 {truth!r}"
    assert truth in _read(_API_FILE), (
        f"`{_API_FILE}` 的头注没点名服务端那句 {truth!r}（改了那一句要同改这里）"
    )


def test_the_ui_never_rewrites_the_404_as_ownership() -> None:
    """页面那一格不许说「不是你的」——那等于替后端补回它刻意抹掉的存在性判读。

    锚取 `message=` 属性而不是整段文案：告警的 description 里逐字列了四种事实（含「不是你的」），
    那一句是在**解释后端不区分**，是诚实的；把标题写成「这条榜不是你的」才是说谎。
    """
    titles = re.findall(r'\n\s*message="([^"]*)"', _code(_BLOCK_FILE))
    assert titles, f"{_BLOCK_FILE} 里读不出任何 message 属性，判据因此空转"
    for title in titles:
        assert "不是你的" not in title and "不属于你" not in title, (
            f"标题替后端补了存在性判读：{title!r}"
        )


# --------------------------------------------------------------------- 4. 不补空档


_VFOR_STAGE: Final[re.Pattern[str]] = re.compile(r'v-for="stage in ([A-Za-z_$][\w$]*)"')


def _check_board_driven_by_response(code: str) -> None:
    """榜的驱动源必须是响应派生的那一枚；`TRACE_STAGES` 只许在 import 与放行集判定里出现。"""
    drivers = _VFOR_STAGE.findall(code)
    assert drivers == ["stages"], f"榜的驱动源应当是响应派生的 `stages`，实量 {drivers}"
    for line in code.splitlines():
        if "TRACE_STAGES" not in line:
            continue
        stripped = line.strip()
        assert stripped.startswith("import") or "isKnown(TRACE_STAGES" in stripped, (
            f"TRACE_STAGES 用在了不合法的位置：{stripped[:80]}"
        )


def test_the_board_is_driven_by_the_response_not_by_the_mirror() -> None:
    """用镜像驱动渲染，库里缺席的那一档就会被画成「0 名」，而它的真值是「这一档没跑」。

    这正是 `services/retrieval/trace.py` 口径 4 与 `docs/api.md`「补一个空档等于宣称跑过而一个
    都没有」在两处写过的同一件事。镜像仍要消费一次（判「这一档名认不认得」——契约明写判派归界面），
    所以判据不是「零在场」而是「在场的位置只有两处合法形状」。
    """
    _check_board_driven_by_response(_code(_BLOCK_FILE))


def test_a_mirror_driven_board_is_reported() -> None:
    """上一发的牙齿：把驱动源换成镜像、把镜像塞进一次赋值，两样各自响。"""
    code = _code(_BLOCK_FILE)
    with pytest.raises(AssertionError, match="驱动源"):
        _check_board_driven_by_response(
            code.replace('v-for="stage in stages"', 'v-for="stage in TRACE_STAGES"')
        )
    with pytest.raises(AssertionError, match="不合法的位置"):
        _check_board_driven_by_response(code + "\nconst order = TRACE_STAGES;\n")


# --------------------------------------------------------------------- 5. 榜宽那两句不许并


_TRUNCATED_BRANCH: Final[re.Pattern[str]] = re.compile(
    r"if \(stage\.truncated\) \{\s*return `(?P<truncated>[^`]*)`;\s*\}\s*return `(?P<whole>[^`]*)`;"
)
#: 抄来的宽度：`前 10 名` 这种写法。合法写法是 `前 ${shown} 名`（由手上的行数现算）。
_COPIED_WIDTH: Final[re.Pattern[str]] = re.compile(r"前 \d+ 名")


def _scope_texts(code: str) -> tuple[str, str]:
    """读出「被截过」与「没被截过」那两句模板串。读不出即抛。"""
    match = _TRUNCATED_BRANCH.search(code)
    if match is None:
        msg = "读不出 boardScopeText 的两句模板（并成一句、或改成非模板串，都会让这一发失明）"
        raise _ShapeError(msg)
    return match.group("truncated"), match.group("whole")


def _check_truncation_copy(code: str) -> None:
    truncated, whole = _scope_texts(code)
    assert truncated != whole, "被截过与没截过共用同一句话"
    assert "之外还有" in truncated, f"截断那一句丢了「榜外还有东西」：{truncated!r}"
    assert "没被" in whole, f"未截断那一句没有把「这就是全部」说出来：{whole!r}"
    assert _COPIED_WIDTH.search(code) is None, "界面抄了一份榜宽数字（应当由 entries.length 现算）"
    assert "TRACE_WIDTH" not in code, "界面 import 或抄写了后端的榜宽常数"


def test_the_two_truncation_sentences_are_distinct_and_copy_no_constant() -> None:
    """`truncated` 的两档话术各写各的，且界面**不抄**后端那枚榜宽。

    两句的处置动作相反：被截过 ⇒ 「不在榜上」只能说「不在前 N 名」，动的是榜宽；
    没截过 ⇒ 可以说「没被召回」，动的是检索。并成一句就把「该动哪个旋钮」这条线索丢了
    （全局硬规矩 10），而这一枚端点存在的全部意义就是给出那条线索。
    常数不抄的理由在 `rules/web.md`「上限一类数字要按谁抄分三档」的第 1 档。
    """
    _check_truncation_copy(_code(_BLOCK_FILE))
    for path in sorted((_FRONTEND / "api").glob("*.ts")):
        assert "TRACE_WIDTH" not in _strip_comments(path.read_text(encoding="utf-8")), (
            f"api/{path.name} 里出现了榜宽常数（`api/` 放契约形状，不放后端配额）"
        )


def test_a_merged_sentence_or_a_copied_width_is_reported() -> None:
    """上一发的两连牙齿：两句并一、把宽度抄成死数字，各自响在不同位置。"""
    merged = (
        "function boardScopeText(stage: TraceStageRow): string {\n"
        "  const shown = stage.entries.length;\n"
        "  if (stage.truncated) {\n"
        "    return `这一档一共 ${shown} 名`;\n"
        "  }\n"
        "  return `这一档一共 ${shown} 名`;\n"
        "}\n"
    )
    with pytest.raises(AssertionError, match="共用同一句话"):
        _check_truncation_copy(merged)

    code = _code(_BLOCK_FILE)
    copied = code.replace("榜上只留前 ${shown} 名", "榜上只留前 10 名")
    assert copied != code, "锚写歪了：那句模板串不在场，这一发反证没喂进任何东西"
    with pytest.raises(AssertionError, match="抄了一份榜宽"):
        _check_truncation_copy(copied)


# --------------------------------------------------------------------- 6. 不重排、不重做判定


def test_the_ui_does_not_rederive_rank_or_kept() -> None:
    """名次原样显示、`kept` 原样判，界面不排序也不重做后端那条不变式。

    三件事的症状各不相同：
    - **重排**（`.sort(` / `toSorted(`）把「这一档的到达序」改成「分数序」，而读端刻意不再排一次
      正是为了留住「屏上的序就是落库的序」——排一遍就把它洗平。
    - **ordinal ± 常数** 让屏上的数与库里的数错开一格，而这张榜的意义恰是「能对着库里那一行说话」。
    - **自己按 kept 过滤**会把后端那条不变式变成界面侧的第二真值源：两处不一致时页面静默少画几行，
      谁都不知道是谁在撒谎。
    """
    code = _code(_BLOCK_FILE)
    assert ".sort(" not in code and "toSorted(" not in code, "界面对榜排了序（后端交的是到达序）"
    assert re.search(r"entry\.ordinal\s*[+\-]\s*\d", code) is None, "界面对 ordinal 做了加减"
    assert re.search(r"entry\.kept\s*(?:===|!==)", code) is None, (
        "界面把 kept 写成了比较式，而不是直接判后端交出的那一格"
    )
    assert re.search(r"\.filter\([^)]*kept", code) is None, "界面按 kept 过滤掉了后端交出的行"


# --------------------------------------------------------------------- 7. request_id 只是文本


def test_the_request_id_is_text_only_and_null_stays_null() -> None:
    """`request_id` 画成文本、`null` 画「未记账」，且**不做**审计轨迹跳转。

    跳转不在射程内的理由写在组件头注第 5 条：审计那枚读端的放行集与本页不同，画个箭头过去对
    普通成员是一发 403，而「这条榜不归你」（404）与「审计面不放行」（403）是两种事实。
    这一发把它钉成结构——谁顺手加一枚 `RouterLink`，闸当场响，改动就得带着
    `shared/guards.ts` 一起过。注意组件头注里**逐字提到** `RouterLink`（正是在解释为什么不加），
    所以本发建立在剥注释之上。
    """
    code = _code(_BLOCK_FILE)
    for banned in ("RouterLink", "router-link", "audit-trail", "useRouter", "router.push"):
        assert banned not in code, f"归因榜里出现了 {banned}（跳转要同改放行集，见组件头注第 5 条）"
    assert "'未记账'" in code, "request_id 的 null 那一支没有画「未记账」"
    assert "?? ''" not in code, "把可空的一格折成空串——无中生有（规矩 10）"


# --------------------------------------------------------------------- 8. 种子不许比后端宽松


_BOARD_CALL: Final[re.Pattern[str]] = re.compile(
    r"\bboard\(\s*'(?P<stage>[a-z_]+)',\s*\[(?P<ids>[^\]]*)\]"
    r"(?:\s*,\s*(?P<kept>KEPT_[A-Z]+))?(?:\s*,\s*(?P<truncated>true|false))?\s*\)"
)
_READING_HEAD: Final[re.Pattern[str]] = re.compile(r"message_id:\s*(?P<id>\d+)")
_KEPT_SET: Final[re.Pattern[str]] = re.compile(
    r"const (KEPT_[A-Z]+)[^=]*=\s*new Set\(\[([^\]]*)\]\)"
)

#: 一条榜里一档的解析结果：(档名, 该档的 chunk id 表, kept 集名或 None, 是否标了截断)。
Board = tuple[str, list[int], str | None, bool]


def _sections(source: str) -> list[tuple[int, list[Board]]]:
    """`dev/traceWorld.ts` → [(message_id, 该条的档表)]。

    按 `message_id:` 切段而不是按括号配平：那份文件只有一个数组字面量，段内一切 `board(`
    都属于上一条消息。读不出档或读不出消息就抛——静默返回空表会让下面每一发对空集恒真。
    """
    heads = list(_READING_HEAD.finditer(source))
    if not heads:
        raise _ShapeError("traceWorld 里读不出任何 message_id：种子被改空了，还是判据写歪了？")
    sections: list[tuple[int, list[Board]]] = []
    for position, head in enumerate(heads):
        stop = heads[position + 1].start() if position + 1 < len(heads) else len(source)
        boards: list[Board] = []
        for call in _BOARD_CALL.finditer(source[head.start() : stop]):
            ids = [int(part) for part in re.findall(r"\d+", call.group("ids"))]
            truncated = call.group("truncated") == "true"
            boards.append((call.group("stage"), ids, call.group("kept"), truncated))
        if not boards:
            raise _ShapeError(f"消息 {head.group('id')} 那一段里读不出任何 board(...)")
        sections.append((int(head.group("id")), boards))
    return sections


def _check_stub_ceilings(
    sections: list[tuple[int, list[Board]]],
    stage_count: int,
    width: int,
    known: set[str],
) -> None:
    """四条上界逐条过。抽成函数好让反证喂假种子而不必改真文件。"""
    for message_id, boards in sections:
        assert len(boards) <= stage_count + len(_ALLOWED_UNKNOWN_STAGES), (
            f"消息 {message_id} 的档数 {len(boards)} 超过后端可能产出的上界"
        )
        rows = 0
        for stage, ids, _kept, truncated in boards:
            assert len(ids) <= width, (
                f"消息 {message_id} 的 {stage} 档有 {len(ids)} 格，超过后端榜宽 {width}"
            )
            if truncated:
                assert len(ids) == width, (
                    f"消息 {message_id} 的 {stage} 档标了截断却只有 {len(ids)} 格"
                    "（后端只在裁到榜宽时置真，替身这样发是在演一台不存在的形状）"
                )
            if stage not in known:
                assert stage in _ALLOWED_UNKNOWN_STAGES, (
                    f"消息 {message_id} 用了未登记的库外档名 {stage!r}（要演第五档就加进"
                    " _ALLOWED_UNKNOWN_STAGES，并同改页面那一发未知档告警）"
                )
            rows += len(ids)
        assert rows <= stage_count * width, f"消息 {message_id} 的榜共 {rows} 行，超过读端上界"


def test_the_stub_boards_obey_the_backend_ceilings() -> None:
    """替身种子的上界，全部拿**后端真值源**现量（`TraceStage` 枚数与 `TRACE_WIDTH`）。

    这是本闸唯一直接对撞后端的一发，因为「替身不许比后端宽松」那条纪律今天没有任何一道闸能读到
    数字（`rules/web.md`「上限一类数字」第 2 档的现量：那族闸拍键集与字面量，**不拍数字**）。
    超界的种子会让页面写出一段真服务端永不产出的渲染分支，而它在 DEV 下全绿、上线后恒空。
    """
    stage_count = len(trace_board.TraceStage)
    width = trace_board.TRACE_WIDTH
    known = {member.value for member in trace_board.TraceStage}
    _check_stub_ceilings(_sections(_code(_WORLD_FILE)), stage_count, width, known)


def test_an_over_wide_or_half_marked_stub_board_is_reported() -> None:
    """上一发的两连牙齿：单档越界、「标了截断却没截满」，各自响在不同句上。"""
    stage_count = len(trace_board.TraceStage)
    width = trace_board.TRACE_WIDTH
    known = {member.value for member in trace_board.TraceStage}
    source = _code(_WORLD_FILE)

    overflow = ", ".join(str(7000 + step) for step in range(width + 2))
    inflated = source.replace(
        "board('sparse', [9107, 9102], KEPT_NONE),",
        f"board('sparse', [{overflow}], KEPT_NONE),",
    )
    assert inflated != source, "锚写歪了：那一格 board 调用不在场，反证没喂进任何东西"
    with pytest.raises(AssertionError, match="超过后端榜宽"):
        _check_stub_ceilings(_sections(inflated), stage_count, width, known)

    half = source.replace(
        "board('dense', [9101, 9104, 9102, 9107], KEPT_NONE),",
        "board('dense', [9101, 9104, 9102, 9107], KEPT_NONE, true),",
    )
    assert half != source, "锚写歪了：dense 那一格不在场"
    with pytest.raises(AssertionError, match="标了截断却只有"):
        _check_stub_ceilings(_sections(half), stage_count, width, known)


def test_a_kept_marker_only_lands_on_stages_the_backend_would_keep() -> None:
    """凡被标了 `kept` 的块必须同时出现在同一条榜的 `reranked` 档里——替身也得守后端那条不变式。

    后端那条不变式钉的是**写侧**（`services/qanswer/traces.py` 口径 3）；这一发钉的是种子：
    种子若给一个不在 `reranked` 里的块标 `kept`，界面就会在一段真服务端产不出的数据上被验过。
    """
    source = _code(_WORLD_FILE)
    kept_sets = {
        name: {int(part) for part in re.findall(r"\d+", body)}
        for name, body in _KEPT_SET.findall(source)
    }
    assert kept_sets, "读不出任何 KEPT_* 集合，本发会对着空集恒绿"

    for message_id, boards in _sections(source):
        reranked = {
            chunk for stage, ids, _kept, _tr in boards if stage == "reranked" for chunk in ids
        }
        marked = {
            chunk
            for _stage, ids, kept_name, _truncated in boards
            if kept_name is not None
            for chunk in ids
            if chunk in kept_sets.get(kept_name, set())
        }
        assert marked <= reranked, (
            f"消息 {message_id} 的 kept 标记越出 reranked 榜：{sorted(marked - reranked)}"
            "（后端交不出这个形状，页面也就不该在它上面被验过）"
        )


def test_the_ordinal_is_derived_from_position() -> None:
    """名次由 `board()` 的下标派生，种子里不许出现手抄的 ordinal 清单。

    手抄一份 `ordinal: 0, 1, 2…` 在插入一格时会静默造出「两个第 3 名」，而名次正是这张榜唯一
    承重的格。判据按数量：字面键 `ordinal:` 在整份替身世界里只许出现两次（接口声明与映射体内）。
    """
    sites = [line.strip() for line in _code(_WORLD_FILE).splitlines() if "ordinal" in line]
    assert sites, "读不出任何 ordinal，判据空转"
    for line in sites:
        assert line.startswith("ordinal:") or "ordinal," in line or "ordinal)" in line, (
            f"ordinal 出现在意外的位置：{line[:80]}"
        )
    literal_keys = [line for line in sites if line.startswith("ordinal:")]
    assert len(literal_keys) == 2, (
        f"ordinal 的字面键应当只有接口声明与 board() 映射两处，实量 {len(literal_keys)}"
        "——第三处就是手抄的名次"
    )


def test_the_board_parser_refuses_an_unparseable_seed() -> None:
    """第八、九发的牙齿：种子写成别的形状时抛 `_ShapeError`，而不是读出一张空表恒绿。"""
    with pytest.raises(_ShapeError, match="board"):
        _sections("export const X = [{ message_id: 7, stages: [] }];")
    with pytest.raises(_ShapeError, match="message_id"):
        _sections("export const X = [];")


# --------------------------------------------------------------------- 9. 装载在场（双向）


_HANDLERS_ARRAY: Final[re.Pattern[str]] = re.compile(r"const handlers = \[(?P<body>[^\]]*)\];")
_RESPOND: Final[re.Pattern[str]] = re.compile(r"\b(?:function|import \{) (respond[A-Za-z]+)")


def test_every_answer_branch_is_wired_into_the_handler_list() -> None:
    """每一枚 `respondXxx` 都必须挂在应答数组里，且数组里没有多余名字。

    这一发补的是一个结构性静默：新写一支 handler 而忘记挂进数组，症状是「那枚端点没有替身」，
    而它的表现是 `declareDevGap` 出声——**只在有人真去点那一屏时**才听得见。数组是 first-match
    生效，路径若重叠则放在后面那一支整串静默失效，同样零告警。glob 扫描（第八道）保证每一支被
    **读到**，本发保证它被**装载**，两件事不同。
    """
    code = _code(_FIXTURES_FILE)
    match = _HANDLERS_ARRAY.search(code)
    if match is None:
        raise _ShapeError("读不出 devSeam.respond 里的 handlers 数组，本发无从判起")
    wired = {name.strip() for name in match.group("body").split(",") if name.strip()}
    defined = set(_RESPOND.findall(code))
    assert wired == defined, (
        f"挂了没定义：{sorted(wired - defined)}；定义了没挂：{sorted(defined - wired)}"
    )
    assert "respondQaTrace" in wired, "归因榜那一支没装进应答表（DEV 里它会退成一次真 fetch）"


# --------------------------------------------------------------------- 10. 页面判据同枚


#: 同一枚判据在页面上的字面形状（两处：读数那一格、归因榜）。
_SHARED_GATE: Final[str] = 'v-if="row.role !== \'user\'"'
#: 被禁的那枚判据——注意它**只在 `v-if` 上被禁**，见下面那发的说明。
_ASSISTANT_GATE: Final[str] = "v-if=\"row.role === 'assistant'\""


def _check_shared_gate(code: str) -> None:
    shared = code.count(_SHARED_GATE)
    assert shared >= 2, f"读数那一格与归因榜应当共用同一枚判据，实量在场 {shared} 处"


def _check_no_assistant_gate(code: str) -> None:
    assert _ASSISTANT_GATE not in code, "有一块用「是 assistant」判门，脏值那一档会凭空消失"


def test_the_trace_block_and_the_reads_block_share_one_gate() -> None:
    """页面给归因榜的判据必须与给读数那一格**逐字相同**。

    分成两发（而不是并成一发的两条 assert）是承第 08 片那条教训：一发里的第一条会遮蔽其后所有
    判定，于是「反证到底验到了哪一条」在读数上分不清。两条判据都抽成函数，正发与反证跑**同一段
    代码**，不是各写一遍。
    """
    _check_shared_gate(_code(_PAGE_FILE))


def test_no_block_on_the_page_is_gated_by_assistant_equality() -> None:
    """没有任何一块的在场由「是 assistant」决定——真 MySQL 会把 ENUM 外的值静默折成空串
    （全局硬规矩 11），按那枚判门会让一条脏 `role` 的答案行同时丢掉 token 读数与归因榜，
    而榜恰恰是那一格**最该被看一眼**的证据。

    禁令精确落在 `v-if` 而不是整份文件：标签配色那一处
    `row.role === 'assistant' ? 'blue' : 'default'` 是合法的——它只在两种画法里挑一种，
    不决定任何一块长不长出来。把它一起禁掉会得到一发为了闸而写的假规矩，
    人只能改出一个同义绕法。
    """
    _check_no_assistant_gate(_code(_PAGE_FILE))


def test_a_swapped_gate_is_reported() -> None:
    """上两发的牙齿：把归因榜那一处换成「是 assistant」，两发各自响在自己的句子上。"""
    code = _code(_PAGE_FILE)
    swapped = code.replace(
        f"<RetrievalTraceBlock {_SHARED_GATE}",
        f"<RetrievalTraceBlock {_ASSISTANT_GATE}",
    )
    assert swapped != code, "锚写歪了：归因榜那一行不在场，反证没喂进任何东西"
    with pytest.raises(AssertionError, match="实量在场 1 处"):
        _check_shared_gate(swapped)
    with pytest.raises(AssertionError, match="凭空消失"):
        _check_no_assistant_gate(swapped)


# --------------------------------------------------------------------- 闸自身的自证


def test_the_comment_strip_keeps_real_sites_and_drops_prose() -> None:
    """剥除式自己要有正负对照：过剥会让上面几发静默空转，欠剥会把解释数成违规。

    本闸大量判据的主语是**串内容**（话术），而 `.vue` 头注里躺着被禁的名字（`RouterLink`、
    `TRACE_WIDTH`）。一个把串一起抹掉的实现会让「必须在场」那几发红、让「不许在场」那几发绿——
    只有后者会响，而那恰好是反向的。所以两头都要喂。
    """
    sample = (
        "<!-- '未记账' -->\nconst a = '未记账';\n// '榜外'\nconst b = '之外还有';\n"
        "/* TRACE_WIDTH */\nconst c = 'TRACE_WIDTH';\n"
    )
    stripped = _strip_comments(sample)
    assert "'未记账'" in stripped and "'之外还有'" in stripped, "把真消费点剥掉了（判据会空转）"
    assert "'TRACE_WIDTH'" in stripped, "串内容被抹掉了（这一族的判据主语就是串）"
    assert "<!--" not in stripped and "//" not in stripped and "/*" not in stripped, (
        "注释没剥干净（散文会被数成使用点）"
    )
