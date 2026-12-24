"""前端**抄来的上限数字**对拍后端真值源（P8 第三轮 格 44）。

`rules/web.md`「上限一类数字要按「谁抄」分三档」那格把禁令拆成三档之后，留下的洞是第二档
自己点名的那句话：**替身必须抄，而这些副本一枚闸都没有**——此前那几道对拍闸（现量
`ls tests/test_frontend_*.py | wc -l`）拍键集、拍调用点字面量、拍回执值域，**不拍数字**。
抄件一旦过期，症状不是红而是 DEV 全绿而真后端 422（替身比后端宽松），或反过来：替身先把
一个合法请求演成 422，页面照着「这格超限」写文案而服务端根本不拒。

本格把「不拍数字」那句改口成「数字有闸」。五条判据，真值一律取自 `src/`（不在文档、不在 TS）：

1. **数字对拍**：登记表每行按 `(文件, 常量名)` 钉一枚后端真值。`eq` 行必须逐字等于现值；
   `le` 行（界面自己选的请求量）只判「不越服务端上界」——它不是任何约束的副本，按 `eq`
   判会把一次合法的选择读成漂移。红话里那句真值坐标由 `_Coord` 的**模块 + 符号名同批生成**，
   不另写一份人话：否则「红话指的符号」与「闸实际读的符号」可以各说各话，而那正是本闸要抓
   的漂移在闸自身上的重演。
2. **三向成员对拍**：新写一枚抄件而不登记 → 红；登记了而盘上没了（改名或删除）→ 红；
   豁免名单里那枚已不存在 → 红。三个方向都红，才没人能靠「删掉登记行」让闸静默。
3. **形状**：夹取表达式与 `.length` 上界判定里不许出现裸数字（`0` 与 `1` 除外）。这一条是
   前两条的承重点——裸字面量**不可能成为登记表的一行**，不钉住形状，判据一就只能拍到那些
   已经具名的副本，恰好漏掉最容易漂的那几处。
4. **后端自照**：出现 `page_size` 的 api 模块集合等于登记表，且每一处仍是
   `Query(ge=1, le=<具名常量>)`。判的是「后端有没有改成夹取」与「上界有没有被写成裸数」。
5. **夹取分支登记**：哪些替身分支还在夹取 `page_size` 是一张带理由的表，只能被显式改小。

两枚 64 各有独立来源（`db/models/audit.py` 的列宽与 `services/agent/context.py` 的关联串上界），
登记表因此是两行而不是「一枚 64 复用两次」：列宽一改只该断它自己那一行。同理四枚 api 模块
各自声明的 100/500 是**四个来源**——同名同值一旦分家，只有对应那行会红。

刻意不做与射程边界（登记而不是修）：

- **不判「替身该不该夹取 `page_size`」**。真后端八处全是越界 422 不夹取，替身四支夹取、
  一支（审计）回 422——这个不同形是 `rules/web.md` 那格的在册事实。判据五把「哪几支还夹取」
  钉成登记表，于是它只能被显式改表改掉（新写一支夹取 = 当场红）；把四支翻成 422 是行为改动，
  属另一格。
- 判据读**源码文本**，不执行替身也不起页面。证的是「写出来的数字等于后端」，
  不证「那些分支真能被走到」——后者要在 JS 侧跑起来，本轮仍未接 vitest。
- 判据三与判据五只扫 `.ts`。`.vue` 的 `<script>` 与模板混排，而模板里的 `//` 会出现在 URL 中，
  按行剥注释会连整行吃掉；页面那六枚抄件由判据一/二管，裸数字那一格留给收口档 1 时一并处理。
- `UPLOAD_MAX_BYTES` 行的真值是 **`Settings` 的字段默认**，不是运维实际配的那个数：替身在
  浏览器里读不到 `.env`。所以这一行证的是「抄的是同一个默认」，后端改默认就红，而 `.env`
  把它调大时替身不会跟——这正是档 1 说「生产页面不许抄第二份」的那件事在替身档的代价。
- 名字筛是**词根式**（`MAX` / `MIN` / `LIMIT` / `SIZE` / `LENGTH` / `CHARS` / `BYTES` / `PAGES`）：
  一枚 `const NAME_CAP = 200` 读不出来。改名要同改下面的词根表——只靠「扫到零枚」不会红，
  故另有 `test_the_scan_actually_reads_the_frontend` 那两枚下限与点名兜住它。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType
from typing import Final, Literal

import pytest

from kb.api import audit as audit_api
from kb.api import documents as documents_api
from kb.api import knowledge_bases as kb_api
from kb.api import qa_sessions as qa_api
from kb.api import roster as roster_api
from kb.core.config import Settings
from kb.db.models import audit as audit_model
from kb.db.models import content as content_model
from kb.services.agent import context as agent_context
from kb.services.agent.tools import kb_search

_REPO_ROOT = Path(__file__).resolve().parents[1]
_FRONTEND_SRC = _REPO_ROOT / "frontend" / "src"
_API_SRC = _REPO_ROOT / "src" / "kb" / "api"

#: 词根表。**改名要同改这里**：一枚不含任何词根的抄件对本闸不存在。
_LIMIT_TOKENS: Final[tuple[str, ...]] = (
    "MAX",
    "MIN",
    "LIMIT",
    "SIZE",
    "LENGTH",
    "CHARS",
    "BYTES",
    "PAGES",
)

#: 三档按 `rules/web.md` 那格的口径命名：`stub` = 替身层（必须抄）；
#: `request` = `api/` 里的默认请求量（可整枚省掉）；`page` = 生产页面（本不许抄，在册待裁）。
Tier = Literal["stub", "request", "page"]
Relation = Literal["eq", "le"]
_Kind = Literal["value", "membership", "bare", "backend", "shape", "scan"]


@dataclass(frozen=True)
class _Coord:
    """一枚后端真值的坐标：模块 + 符号名。

    红话里的指针文本由它**生成**而不是另写一份——「红话指哪个符号」与「闸实际读哪个符号」
    必须是一件事，否则本闸自己就成了它要抓的那族漂移的载体。
    """

    module: ModuleType
    label: str
    attr: str

    @property
    def pointer(self) -> str:
        return f"{self.label}.{self.attr}"

    def read(self) -> int:
        value = getattr(self.module, self.attr)
        return _as_int(value, self.pointer)


@dataclass(frozen=True)
class _SettingsField:
    """真值住 `Settings` 的**字段默认**，不住被 `.env` 覆盖后的运行值（理由见模块头）。"""

    attr: str

    @property
    def pointer(self) -> str:
        return f"core/config.Settings 的字段默认 {self.attr}"

    def read(self) -> int:
        value = Settings.model_fields[self.attr].default
        return _as_int(value, self.pointer)


@dataclass(frozen=True)
class _Pinned:
    """只给牙齿用例：把某一行的真值钉成字面量，用来证「同值的两枚各自分家」。"""

    value: int
    pointer: str = "变异用例钉的字面量"

    def read(self) -> int:
        return _as_int(self.value, self.pointer)


def _as_int(value: object, pointer: str) -> int:
    """真值读不出整数就抛：把 `None` 当 0、把字符串当数字，都会让一行恒真。"""
    if isinstance(value, bool) or not isinstance(value, int):
        msg = f"{pointer} 读不出整数：{value!r}"
        raise TypeError(msg)
    return value


_Truth = _Coord | _SettingsField | _Pinned


@dataclass(frozen=True)
class _Row:
    """一枚抄件 ↔ 它的后端真值源。键 `(文件, 常量名)` 与盘上实况同形。"""

    path: str
    name: str
    tier: Tier
    relation: Relation
    truth: _Truth

    @property
    def key(self) -> tuple[str, str]:
        return (self.path, self.name)


#: 登记表。`DOC_PAGE_SIZE_DEFAULT` / `KB_PAGE_SIZE_*` / `ROSTER_PAGE_SIZE_*` / `QA_PAGE_SIZE_*` /
#: `KB_NAME_MAX` 是本格把**树上已有的裸字面量**提出来才存在的名字——判据三逼出它们，
#: 判据一随即把「名册那支抄成 50/200」这一发现读出来（见台账 格 44 §2）。
_ROWS: Final[tuple[_Row, ...]] = (
    # --- 档 2：替身层。这些数字的唯一用途是让替身不比后端宽松。
    _Row("dev/fixtures.ts", "UPLOAD_MAX_BYTES", "stub", "eq", _SettingsField("upload_max_bytes")),
    _Row("dev/fixtures.ts", "DOCUMENTS_PAGE_SIZE_DEFAULT", "stub", "eq",
         _Coord(documents_api, "api/documents", "DOCUMENTS_PAGE_SIZE_DEFAULT")),
    _Row("dev/fixtures.ts", "DOCUMENTS_PAGE_SIZE_MAX", "stub", "eq",
         _Coord(documents_api, "api/documents", "DOCUMENTS_PAGE_SIZE_MAX")),
    _Row("dev/fixtures.ts", "KB_PAGE_SIZE_DEFAULT", "stub", "eq",
         _Coord(kb_api, "api/knowledge_bases", "_PAGE_SIZE_DEFAULT")),
    _Row("dev/fixtures.ts", "KB_PAGE_SIZE_MAX", "stub", "eq",
         _Coord(kb_api, "api/knowledge_bases", "_PAGE_SIZE_MAX")),
    _Row("dev/fixtures.ts", "ROSTER_PAGE_SIZE_DEFAULT", "stub", "eq",
         _Coord(roster_api, "api/roster", "_PAGE_SIZE_DEFAULT")),
    _Row("dev/fixtures.ts", "ROSTER_PAGE_SIZE_MAX", "stub", "eq",
         _Coord(roster_api, "api/roster", "_PAGE_SIZE_MAX")),
    _Row("dev/fixtures.ts", "QA_PAGE_SIZE_DEFAULT", "stub", "eq",
         _Coord(qa_api, "api/qa_sessions", "_PAGE_SIZE_DEFAULT")),
    _Row("dev/fixtures.ts", "QA_PAGE_SIZE_MAX", "stub", "eq",
         _Coord(qa_api, "api/qa_sessions", "_PAGE_SIZE_MAX")),
    _Row("dev/fixtures.ts", "AUDIT_PAGE_SIZE_DEFAULT", "stub", "eq",
         _Coord(audit_api, "api/audit", "_PAGE_SIZE_DEFAULT")),
    _Row("dev/fixtures.ts", "AUDIT_PAGE_SIZE_MAX", "stub", "eq",
         _Coord(audit_api, "api/audit", "_PAGE_SIZE_MAX")),
    _Row("dev/fixtures.ts", "AUDIT_FILTER_MAX", "stub", "eq",
         _Coord(audit_model, "db/models/audit", "ACTION_MAX_LENGTH")),
    _Row("dev/fixtures.ts", "AUDIT_REQUEST_ID_MAX", "stub", "eq",
         _Coord(agent_context, "services/agent/context", "REQUEST_ID_MAX_CHARS")),
    _Row("dev/fixtures.ts", "KB_SLUG_MAX", "stub", "eq",
         _Coord(content_model, "db/models/content", "KB_SLUG_MAX_LENGTH")),
    _Row("dev/fixtures.ts", "KB_NAME_MAX", "stub", "eq",
         _Coord(content_model, "db/models/content", "KB_NAME_MAX_LENGTH")),
    _Row("dev/streamFixtures.ts", "QUESTION_MAX_CHARS", "stub", "eq",
         _Coord(kb_search, "services/agent/tools/kb_search", "MAX_QUERY_CHARS")),
    # --- 档 3：`api/` 的默认请求量。等号成立只是惯性；判 `eq` 是为了让它不许长成第二份约束。
    _Row("api/audit.ts", "AUDIT_PAGE_SIZE", "request", "eq",
         _Coord(audit_api, "api/audit", "_PAGE_SIZE_DEFAULT")),
    _Row("api/qaSessions.ts", "QA_PAGE_SIZE", "request", "eq",
         _Coord(qa_api, "api/qa_sessions", "_PAGE_SIZE_DEFAULT")),
    _Row("api/roster.ts", "ROSTER_DROPDOWN_PAGE_SIZE", "request", "le",
         _Coord(roster_api, "api/roster", "_PAGE_SIZE_MAX")),
    # --- 档 1：生产页面。「该不该抄」仍是在册口径，本闸只让它不许静默变旧。
    _Row("features/kb/KbForm.vue", "NAME_MAX", "page", "eq",
         _Coord(content_model, "db/models/content", "KB_NAME_MAX_LENGTH")),
    _Row("features/kb/KbForm.vue", "DESCRIPTION_MAX", "page", "eq",
         _Coord(content_model, "db/models/content", "KB_DESCRIPTION_MAX_LENGTH")),
    _Row("features/kb/KbForm.vue", "SLUG_MAX", "page", "eq",
         _Coord(content_model, "db/models/content", "KB_SLUG_MAX_LENGTH")),
    _Row("features/chat/KbPicker.vue", "PAGE_SIZE", "page", "le",
         _Coord(kb_api, "api/knowledge_bases", "_PAGE_SIZE_MAX")),
    _Row("features/kb/useKbList.ts", "KB_PAGE_SIZE", "page", "le",
         _Coord(kb_api, "api/knowledge_bases", "_PAGE_SIZE_MAX")),
    _Row("features/documents/useDocList.ts", "DOC_PAGE_SIZE", "page", "le",
         _Coord(documents_api, "api/documents", "DOCUMENTS_PAGE_SIZE_MAX")),
)

#: 命中词根而**后端没有对应坐标**的那些枚。每枚必须给理由；理由空着也算红。
_EXEMPT: Final[Mapping[tuple[str, str], str]] = {
    (
        "features/chat/KbPicker.vue",
        "MAX_PAGES",
    ): "一次下拉最多拉几页是界面自己的止损，后端没有「页数」这一格（只有单次 page_size 上界）",
    (
        "features/jobs/useJobProgress.ts",
        "JOB_POLL_MAX_ROUNDS",
    ): "轮询轮数是界面侧的时间预算，作业侧没有任何同名上界（超时不住在这一枚上）",
}

#: 判据五的登记表：**哪些替身分支还在夹取 `page_size`**。只能被显式改小——
#: 把某支翻成 422 时同批删一行，新写一支夹取则当场红。
_CLAMPS: Final[Mapping[str, str]] = {
    "listKbs": "在册未收口：与后端不同形（后端越界 422 不夹取），翻向属另一格",
    "listDocs": "在册未收口：同上，且这一支兼着文档列表的默认请求量",
    "respondRoster": "在册未收口：同上，用户与部门两支读端共用这一处夹取",
    "respondQaHistory": "在册未收口：同上，会话与消息两支共用",
}

#: 后端出现 `page_size` 的模块集合（双向对拍）。
_API_MODULES: Final[frozenset[str]] = frozenset(
    {"audit.py", "documents.py", "knowledge_bases.py", "qa_sessions.py", "roster.py"}
)

#: 防「现量本身坏掉」：下限 + 点名。加抄件不会红在这里（该红在判据二），
#: 而 glob 或正则坏掉一定会红。
_CANDIDATE_FLOOR: Final[int] = 20
_MUST_READ: Final[frozenset[str]] = frozenset(
    {"dev/fixtures.ts::AUDIT_PAGE_SIZE_MAX", "dev/fixtures.ts::UPLOAD_MAX_BYTES"}
)

_CONST_RE = re.compile(
    r"^\s*(?:export )?const (?P<name>[A-Z][A-Z0-9_]*)\s*(?::[^=]+)?="
    r"\s*(?P<value>[0-9][0-9_]*(?: *\* *[0-9][0-9_]*)*)\s*;",
    re.MULTILINE,
)
#: 只认「夹到区间里」这一形状。`Math.max(0, ...ids)` 那种取最大 id 的写法不在射程——
#: 它是替身自造的坐标，不是任何上限。
_CLAMP_RE = re.compile(r"Math\.max\(\s*1,\s*Math\.min\(", re.S)
_FUNCTION_HEAD_RE = re.compile(
    r"^(?:export )?(?:async )?function ([A-Za-z_$][\w$]*)\(", re.MULTILINE
)
_LENGTH_RE = re.compile(r"\.length\s*(?:>|>=)\s*(?P<n>[0-9][0-9_]*)")
_BACKEND_SITE_RE = re.compile(r"page_size: Annotated\[int, Query\((?P<query>[^)]*)\)\]")
_ALLOWED_BARE: Final[frozenset[str]] = frozenset({"0", "1"})


class _ShapeError(RuntimeError):
    """数字写成了读不出来的形状。抛而不是跳过：跳过等于把「算不出来」读成「不必对拍」。"""


def _strip_comments_and_strings(text: str) -> str:
    """剥注释、把字符串与模板串内容清空但**保留引号与换行**。

    与 `tests/test_frontend_stub_values.py` 的读法**相反**，且是有意的：本格判的是「代码里
    出现一个裸数字」，而 `rules/web.md` 那格的正身与 `dev/fixtures.ts` 的文件头注里都抄着
    `Math.max(1, Math.min(size, 500))` 这样的**被引文的坏例子**——不剥注释会把「解释这里为什么
    不该夹取」的那段话数成第二处夹取。代价按族登记：注释里留一枚裸数字不再被这一族抓到，
    那是死文本而不是漏洞。
    """
    out: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        nxt = text[index + 1] if index + 1 < length else ""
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
        if char in "\"'`":
            quote = char
            out.append(char)
            index += 1
            while index < length:
                if text[index] == "\\":
                    index += 2
                    continue
                if text[index] == quote:
                    out.append(quote)
                    index += 1
                    break
                if text[index] == "\n":
                    out.append("\n")
                index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _eval_number(text: str) -> int:
    """只认「整数与整数相乘」（`20 * 1024 * 1024`）。别的一律抛，不按位置猜。"""
    value = 1
    for factor in (part.strip() for part in text.split("*")):
        if not factor.isdigit():
            msg = f"上限常量写成了读不出的形状：{text}"
            raise _ShapeError(msg)
        value *= int(factor)
    return value


def _front_sources() -> dict[str, str]:
    """`frontend/src` 下全部 `.ts` 与 `.vue`，键是相对路径。不在场就是红，不是 skip。"""
    files = sorted(_FRONTEND_SRC.rglob("*.ts")) + sorted(_FRONTEND_SRC.rglob("*.vue"))
    sources = {path.relative_to(_FRONTEND_SRC).as_posix(): path.read_text(encoding="utf-8")
               for path in files if path.is_file()}
    if not sources:
        pytest.fail(f"frontend/src 下一枚源文件都没读到：{_FRONTEND_SRC}（本闸不 skip）")
    return sources


def _backend_sources() -> dict[str, str]:
    paths = sorted(_API_SRC.glob("*.py"))
    sources = {path.name: path.read_text(encoding="utf-8") for path in paths}
    if not sources:
        pytest.fail(f"src/kb/api 下一枚模块都没读到：{_API_SRC}（后端那一发是空转）")
    return sources


def _enclosing_function(position: int, heads: list[tuple[int, str]]) -> str:
    owner = "<模块顶层>"
    for start, name in heads:
        if start >= position:
            break
        owner = name
    return owner


def _balanced_close(text: str, open_index: int) -> int:
    """从 `(` 起找到配平的 `)`。配不上抛：截断的表达式会被读成「里面没有裸数字」。"""
    depth = 0
    for index in range(open_index, len(text)):
        if text[index] == "(":
            depth += 1
        elif text[index] == ")":
            depth -= 1
            if depth == 0:
                return index
    msg = "夹取表达式的括号配不上"
    raise _ShapeError(msg)


def _candidates(code: Mapping[str, str]) -> dict[tuple[str, str], int]:
    found: dict[tuple[str, str], int] = {}
    for rel, text in code.items():
        for match in _CONST_RE.finditer(text):
            name = match.group("name")
            if any(token in name for token in _LIMIT_TOKENS):
                found[(rel, name)] = _eval_number(match.group("value"))
    return found


def _bare_problems(rel: str, text: str) -> list[tuple[_Kind, str]]:
    """判据三：夹取表达式与 `.length` 上界判定里的裸数字（`0` 与 `1` 除外）。"""
    problems: list[tuple[_Kind, str]] = []
    heads = [(head.start(), head.group(1)) for head in _FUNCTION_HEAD_RE.finditer(text)]
    for match in _CLAMP_RE.finditer(text):
        close = _balanced_close(text, text.index("(", match.start()))
        inner = text[match.start() : close + 1]
        owner = _enclosing_function(match.start(), heads)
        for literal in re.finditer(r"(?<![\w.])[0-9][0-9_]*", inner):
            if literal.group() in _ALLOWED_BARE:
                continue
            problems.append(
                (
                    "bare",
                    f"frontend/src/{rel} 的 {owner} 在夹取表达式里写了裸数字 {literal.group()}"
                    "——上限必须是登记表里的具名常量",
                )
            )
    for match in _LENGTH_RE.finditer(text):
        if match.group("n") in _ALLOWED_BARE:
            continue
        owner = _enclosing_function(match.start(), heads)
        problems.append(
            (
                "bare",
                f"frontend/src/{rel} 的 {owner} 拿 .length 与裸数字 {match.group('n')} 比"
                "——上界必须是登记表里的具名常量",
            )
        )
    return problems


def _clamp_functions(code: Mapping[str, str]) -> set[str]:
    names: set[str] = set()
    for text in code.values():
        heads = [(head.start(), head.group(1)) for head in _FUNCTION_HEAD_RE.finditer(text)]
        names.update(_enclosing_function(m.start(), heads) for m in _CLAMP_RE.finditer(text))
    return names


def _backend_problems(sources: Mapping[str, str]) -> list[tuple[_Kind, str]]:
    """判据四：后端仍是「越界 422 且上界具名」，且模块集合等于登记表。"""
    problems: list[tuple[_Kind, str]] = []
    modules: set[str] = set()
    for filename, text in sorted(sources.items()):
        for match in _BACKEND_SITE_RE.finditer(text):
            modules.add(filename)
            query = match.group("query").strip()
            bound = re.search(r"le=(?P<v>[^,)]+)", query)
            ge = re.search(r"ge=(?P<v>[^,)]+)", query)
            label = f"src/kb/api/{filename} 的一处 page_size"
            if ge is None or ge.group("v").strip() != "1":
                problems.append(("backend", f"{label} 的下界不再是 ge=1（读到 `{query}`）"))
            if bound is None:
                problems.append(("backend", f"{label} 读不出上界那一格（读到 `{query}`）"))
                continue
            upper = bound.group("v").strip()
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", upper):
                problems.append(
                    ("backend", f"{label} 的上界写成了 `{upper}`——裸数字会让前端登记表对不上")
                )
    for absent in sorted(_API_MODULES - modules):
        problems.append(("backend", f"登记表点名的模块里没有 page_size 声明了：{absent}"))
    for extra in sorted(modules - _API_MODULES):
        problems.append(("backend", f"新长出 page_size 声明的 api 模块未登记：{extra}"))
    return problems


def _problems(
    front: Mapping[str, str] | None = None,
    backend: Mapping[str, str] | None = None,
    *,
    rows: tuple[_Row, ...] = _ROWS,
    exempt: Mapping[tuple[str, str], str] = _EXEMPT,
    clamps: Mapping[str, str] = _CLAMPS,
) -> list[tuple[_Kind, str]]:
    """五条判据一次跑完，按类别返回人话。空列表 == 全绿。"""
    sources = _front_sources() if front is None else front
    try:
        code = {rel: _strip_comments_and_strings(text) for rel, text in sources.items()}
        candidates = _candidates(code)
    except _ShapeError as error:
        return [("scan", str(error))]

    problems: list[tuple[_Kind, str]] = []
    registered = {row.key for row in rows}
    live = candidates

    if not candidates:
        problems.append(("scan", "一枚上限常量都没扫到——是扫描坏了，不是前端干净"))
    if len(candidates) < _CANDIDATE_FLOOR:
        problems.append(
            ("scan", f"扫到 {len(candidates)} 枚，低于下限 {_CANDIDATE_FLOOR}：判据自己坏了")
        )
    tagged = {f"{rel}::{name}" for rel, name in live}
    for missing in sorted(_MUST_READ - tagged):
        problems.append(("scan", f"点名要读得到的常量没读到：{missing}"))

    for row in rows:
        if row.key not in live:
            problems.append(
                ("membership", f"登记表里有、盘上没有的一枚：frontend/src/{row.path}::{row.name}")
            )
            continue
        truth = row.truth.read()
        value = live[row.key]
        label = f"frontend/src/{row.path}::{row.name}（真值 {row.truth.pointer} = {truth}）"
        if row.relation == "eq":
            if value != truth:
                problems.append(
                    ("value", f"{label} 抄的是 {value}，后端是 {truth}——替身与真服务端不匹配")
                )
        elif not 0 < value <= truth:
            problems.append(
                ("value", f"{label} 发的请求量 {value} 越过后端上界 {truth}，真服务端会 422")
            )

    for rel, name in sorted(set(live) - registered - set(exempt)):
        problems.append(("membership", f"盘上长出未登记的上限：frontend/src/{rel}::{name}"))
    for (rel, name), reason in sorted(exempt.items()):
        if (rel, name) not in live:
            problems.append(
                ("membership", f"豁免名单里那枚已经不存在的上限：frontend/src/{rel}::{name}")
            )
        if not reason.strip():
            problems.append(("membership", f"豁免 {rel}::{name} 没有理由"))

    for rel in sorted(code):
        if not rel.endswith(".ts"):
            continue
        try:
            problems.extend(_bare_problems(rel, code[rel]))
        except _ShapeError as error:
            problems.append(("scan", f"frontend/src/{rel}：{error}"))

    clamping = _clamp_functions(code)
    for absent in sorted(set(clamps) - clamping):
        problems.append(
            ("shape", f"登记表说 {absent} 还在夹取 page_size，实际读不到——那支已翻向，同批改表")
        )
    for extra in sorted(clamping - set(clamps)):
        problems.append(
            ("shape", f"未登记的夹取分支：{extra}——替身每多一处「比后端宽松」都要显式登记")
        )

    problems.extend(_backend_problems(_backend_sources() if backend is None else backend))
    return problems


def _of_kind(kind: _Kind) -> list[str]:
    return [row for entry, row in _problems() if entry == kind]


def test_every_copied_limit_matches_the_python_truth() -> None:
    """判据一：抄件对真值。`eq` 逐字等，`le` 不越界。"""
    assert _of_kind("value") == []


def test_the_registry_and_the_frontend_are_the_same_set() -> None:
    """判据二：登记表 ↔ 盘上实况 ↔ 豁免名单 三向对拍。"""
    assert _of_kind("membership") == []


def test_no_bare_number_at_a_clamp_or_length_site() -> None:
    """判据三：夹取处与长度上界处不许裸数字，否则判据一根本读不到那一处。"""
    assert _of_kind("bare") == []


def test_the_backend_still_rejects_rather_than_clamps() -> None:
    """判据四：后端每一处仍是 `Query(ge=1, le=<具名常量>)`，模块集合等于登记表。"""
    assert _of_kind("backend") == []


def test_the_clamping_stub_branches_are_the_registered_ones() -> None:
    """判据五：还在夹取的替身分支恰好是登记表那几支。"""
    assert _of_kind("shape") == []


def test_the_two_64s_stay_two_sources() -> None:
    """两枚 64 不许被并成一枚：MySQL 列宽与关联串上界是两件不同的事。

    今天它们同值，于是「抽成一个常量」看着无害；改其中一枚只该断它自己那一行。
    这一发钉的是**登记表的结构**，不是数字。
    """
    by_name = {row.name: row for row in _ROWS}
    column = by_name["AUDIT_FILTER_MAX"]
    ref = by_name["AUDIT_REQUEST_ID_MAX"]
    assert column.truth.pointer != ref.truth.pointer
    assert column.truth.read() == ref.truth.read() == 64


def test_the_scan_actually_reads_the_frontend() -> None:
    """判据六：读到东西、且读的是那几族文件。"""
    candidates = _candidates(
        {rel: _strip_comments_and_strings(text) for rel, text in _front_sources().items()}
    )
    assert len(candidates) >= _CANDIDATE_FLOOR
    assert {rel for rel, _ in candidates} >= {
        "dev/fixtures.ts",
        "dev/streamFixtures.ts",
        "api/audit.ts",
        "features/kb/KbForm.vue",
    }


# --------------------------------------------------------------------------- 闸的牙齿


def _mutated(rel: str, old: str, new: str) -> dict[str, str]:
    sources = _front_sources()
    text = sources[rel]
    if old not in text:
        pytest.fail(f"变异锚点串变了：frontend/src/{rel} 里读不到 `{old[:60]}`，本发要同批改")
    return {**sources, rel: text.replace(old, new, 1)}


def test_a_roster_page_size_written_as_the_discovered_drift_is_caught() -> None:
    """立项那一发的正对照：名册那支今天抄的是 50/200，而后端是 100/500。

    登记表按后端真值钉 100/500，所以把常量抄回**修之前那两个数**必须红在 `value`，
    且只红在两行（默认与上界各自一行）。
    """
    drifted = _mutated(
        "dev/fixtures.ts",
        "const ROSTER_PAGE_SIZE_DEFAULT = 100;",
        "const ROSTER_PAGE_SIZE_DEFAULT = 50;",
    )
    problems = [row for kind, row in _problems(drifted) if kind == "value"]
    assert len(problems) == 1
    assert "ROSTER_PAGE_SIZE_DEFAULT" in problems[0]
    assert "抄的是 50" in problems[0] and "后端是 100" in problems[0]


def test_a_stub_limit_raised_past_the_backend_is_caught() -> None:
    """上界抬高（替身比后端宽松）与压低（替身比后端严）两个方向都要红。"""
    up = _mutated(
        "dev/fixtures.ts", "const AUDIT_PAGE_SIZE_MAX = 500;", "const AUDIT_PAGE_SIZE_MAX = 900;"
    )
    assert [row for kind, row in _problems(up) if kind == "value"] == [
        "frontend/src/dev/fixtures.ts::AUDIT_PAGE_SIZE_MAX（真值 api/audit._PAGE_SIZE_MAX = 500）"
        " 抄的是 900，后端是 500——替身与真服务端不匹配"
    ]
    down = _mutated("dev/fixtures.ts", "const KB_SLUG_MAX = 128;", "const KB_SLUG_MAX = 64;")
    assert any(kind == "value" for kind, _ in _problems(down))


def test_the_column_width_and_the_ref_bound_split_independently() -> None:
    """两枚 64 分家时各红各的：改列宽那行不该把关联串那行一起带红。"""
    rows = tuple(
        replace(row, truth=_Pinned(128, "变异用例：列宽那枚钉成 128"))
        if row.name == "AUDIT_FILTER_MAX"
        else row
        for row in _ROWS
    )
    problems = _problems(rows=rows)
    assert any(kind == "value" and "AUDIT_FILTER_MAX" in row for kind, row in problems)
    assert not any("AUDIT_REQUEST_ID_MAX" in row for _, row in problems)


def test_a_new_copied_number_without_a_row_is_caught() -> None:
    """新写一枚抄件而不登记 → 判据二红（这一族唯一的强制力来源）。"""
    mutated = _mutated(
        "dev/fixtures.ts",
        "const KB_SLUG_MAX = 128;",
        "const KB_SLUG_MAX = 128;\nconst TRACE_PAGE_SIZE_MAX = 77;",
    )
    problems = [row for kind, row in _problems(mutated) if kind == "membership"]
    assert any("TRACE_PAGE_SIZE_MAX" in row and "未登记" in row for row in problems)


def test_a_renamed_copied_number_is_caught_not_forgotten() -> None:
    """改名 = 登记表那一行悬空 + 新名字未登记，两向都要响。"""
    mutated = _mutated(
        "dev/fixtures.ts", "const AUDIT_FILTER_MAX = 64;", "const AUDIT_ACTION_MAX = 64;"
    )
    problems = [row for kind, row in _problems(mutated) if kind == "membership"]
    assert any("登记表里有、盘上没有" in row for row in problems)
    assert any("未登记的上限" in row for row in problems)


def test_a_stale_exemption_is_caught() -> None:
    """豁免不是永久名单：那枚名字从盘上消失，豁免自己必须喊。"""
    mutated = _mutated(
        "features/chat/KbPicker.vue", "const MAX_PAGES = 5;", "const PAGE_BUDGET = 5;"
    )
    problems = [row for kind, row in _problems(mutated) if kind == "membership"]
    assert any("已经不存在的上限" in row and "MAX_PAGES" in row for row in problems)


def test_a_bare_number_at_a_clamp_site_is_caught() -> None:
    """判据三的正反对照：具名常量不红，换回裸数字就红，且报出所在函数。"""
    named = _source_of("dev/fixtures.ts")
    assert _bare_problems("dev/fixtures.ts", _strip(named)) == []
    anchor = "DOCUMENTS_PAGE_SIZE_DEFAULT), DOCUMENTS_PAGE_SIZE_MAX)"
    if anchor not in named:
        pytest.fail("变异锚点串变了，本发要同批改")
    problems = _bare_problems("dev/fixtures.ts", _strip(named.replace(anchor, "20), 100)", 1)))
    assert [kind for kind, _ in problems] == ["bare", "bare"]
    caught = {m.group(1) for _, row in problems if (m := re.search(r"裸数字 (\d+)", row))}
    assert len(caught) == 2 and caught == {"20", "100"}


def test_a_bare_number_at_a_length_site_is_caught() -> None:
    """长度判定那一支同族：`name.length > 200` 必须在登记表里有个名字。"""
    mutated = _mutated("dev/fixtures.ts", "name.length > KB_NAME_MAX", "name.length > 200")
    problems = _bare_problems("dev/fixtures.ts", _strip(mutated["dev/fixtures.ts"]))
    assert [row for _, row in problems] == [
        "frontend/src/dev/fixtures.ts 的 createKb 拿 .length 与裸数字 200 比"
        "——上界必须是登记表里的具名常量"
    ]


def test_a_new_clamping_handler_is_caught() -> None:
    """替身多写一支夹取而不进登记表 → 判据五红，而不是悄悄比后端宽松。"""
    mutated = _mutated(
        "dev/fixtures.ts",
        "function respondMisc(",
        "function respondMcpPaged() {\n"
        "  const size = Math.max(1, Math.min("
        "num(raw, AUDIT_PAGE_SIZE_MAX), AUDIT_PAGE_SIZE_MAX));\n"
        "  return size;\n"
        "}\n"
        "function respondMisc(",
    )
    assert any(
        "respondMcpPaged" in row and kind == "shape" for kind, row in _problems(mutated)
    )


def test_a_flipped_clamp_must_take_its_registry_row_with_it() -> None:
    """把登记表里那支翻成 422 而不改表 → 红在「盘上读不到」。这是这张表能被安全改小的证明。"""
    shrunk = {name: reason for name, reason in _CLAMPS.items() if name != "respondQaHistory"}
    assert any(
        kind == "shape" and "respondQaHistory" in row for kind, row in _problems(clamps=shrunk)
    )


def test_a_backend_clamp_instead_of_a_reject_is_caught() -> None:
    """后端把上界写成裸数、或把某个模块的 page_size 删掉 → 判据四两个方向都红。"""
    drifted = dict(_backend_sources())
    drifted["audit.py"] = drifted["audit.py"].replace("le=_PAGE_SIZE_MAX", "le=500", 1)
    messages = [row for kind, row in _problems(backend=drifted) if kind == "backend"]
    assert any("裸数字" in row for row in messages)
    thinner = {n: t for n, t in _backend_sources().items() if n != "roster.py"}
    messages = [row for kind, row in _problems(backend=thinner) if kind == "backend"]
    assert any("没有 page_size 声明了" in row for row in messages)


def test_a_number_shape_the_reader_cannot_evaluate_is_an_error() -> None:
    """`20 * 1024 ** 2` 这类读不出的形状必须抛，不能被读成「等于后端」。"""
    with pytest.raises(_ShapeError, match="读不出的形状"):
        _eval_number("20 * 1024 ** 2")


def test_an_unbalanced_clamp_does_not_pass_as_clean() -> None:
    """截断的夹取表达式不许被读成「里面没有裸数字」。"""
    with pytest.raises(_ShapeError, match="括号配不上"):
        _bare_problems("dev/x.ts", "function f() {\n  const n = Math.max(1, Math.min(size, 500;\n")


def _source_of(rel: str) -> str:
    return _front_sources()[rel]


def _strip(text: str) -> str:
    return _strip_comments_and_strings(text)
