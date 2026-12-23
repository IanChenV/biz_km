"""替身投影 ↔ `docs/api.md` ↔ 后端运行时的三方键集对拍（P8 第一轮）。

补的是台账在册的那格债：「替身应答表与 `docs/api.md` 之间没有闸」。链条今天有三段，
只钉住了两段——

- 后端运行时 ↔ `docs/api.md`：`tests/test_api_docs.py` 按路由树 + 真打一发对拍 `data` **顶层**
  键集与成功码；它自己明写「**元素内部没有机器闸**」，且 `meta` 不在它的射程内。
- `docs/api.md` ↔ 界面类型：没有人钉。
- 替身 ↔ 前两者：没有人钉（本文件补的就是这一格）。

第三段最值钱，因为替身是**界面唯一能跑到的服务端**。它多给一格，页面就写出一段真后端
满足不了的代码，且在 DEV 下全绿；它少给一格，页面就有一段永远走不到的死支。本轮开工第一发
现量即证明这不是设想：替身曾发过四枚 `page_size`，而 `src/kb/api/**` 全仓的 `meta` 键集
**由运行期扫描现量**（判据就是 `test_the_meta_interface_matches_the_backend_meta_universe`，
故这里不抄枚数——2026-12-18 问答消息读端就加进过 `next_after_ordinal`，抄下来的数当天变旧），
而 `page_size` 与 `total` 到今天仍**零发射点**——那句假话住在
`.claude/rules/http-entry.md`「文档读端一族与软删」一节，
从写下那天起就没被代码兑现过（判据见 `test_the_backend_emits_neither_page_size_nor_total`）。
它顺着「文档 → 替身 → TS 类型」长成了三层一致，只有对着运行时读才看得出来，
而那正是本文件唯一直接对撞后端的一发。

三条纪律抄自既有闸：

1. **不合模板就地抛错**（`_TemplateError`），不静默跳过——与 `tests/test_frontend_contract.py`
   同一前提：正则读 TS 是脆的，所以脆的一面必须当场响，而不是读出一个看着对的子集。
2. **登记双向对拍**——构造器表里多一枚与漏一枚一样红，抄的是 `tests/test_api_docs.py` 的
   `_CALLS`（漏补是红而不是静默跳过）。
3. **闸自己要有牙齿**——后半数发用例喂进假样本，确认它真的会抛、会红。

已知盲区（登记而不是修）：

- 替身覆盖哪些端点，与 `docs/api.md` 的小节集合**没有对拍**。漏一条端点，症状是
  `declareDevGap` 出声，那是一条能读的通路，故不额外加闸。
- 流式问答（`POST /v1/chat/stream` 的五帧与 `done` 的十二键）**不走 `api/client.ts` 的那枚缝**——
  它走 `sse/chatStream.ts` 的流式缝，本文件的键集对拍射程不到它。自 2026-12-22 起它有替身
  （`frontend/src/dev/streamFixtures.ts`），但那一份的闸在
  `tests/test_frontend_stream_stub.py`（线格式与帧键集，同样是读源码文本型），本文件仍不证它。
- `docs/api.md` 的 `meta` 表与后端的 `meta` 键只有**全集对拍**，没有逐端点对拍。补它要先建
  「端点函数 ↔ 小节」的映射，那是 `test_api_docs.py` 的 `_CALLS` 那一族的活。
- `GET /v1/users` 的 `meta` 在文档里没有自己的表（散文写「`meta` 字段同 `GET /v1/departments`」），
  所以用户列表那一发的 `meta` 由部门那一节代证。这是文档的形状，不是闸的偷懒。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Final

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PROJECTIONS = _REPO_ROOT / "frontend" / "src" / "dev" / "projections.ts"
_DEV_DIR = _REPO_ROOT / "frontend" / "src" / "dev"
_ENVELOPE = _REPO_ROOT / "frontend" / "src" / "api" / "envelope.ts"
_API_ROOT = _REPO_ROOT / "src" / "kb" / "api"
_ERRORS_FILE = _REPO_ROOT / "src" / "kb" / "core" / "errors.py"
_DOC_FILE = _REPO_ROOT / "docs" / "api.md"

#: 表格种类 → 它在文档里的锚点形状。`data` / `meta` 按**前缀**而不是整行相等：
#: `GET /v1/documents` 的 meta 锚点带括号补语（「全仓第一枚非空 `meta` 的成功体；…」），
#: 逐字比对会把它读成「没有 meta 表」。与 `test_api_docs.py` 的 `_documented_data_fields`
#: 在这里刻意不同——那一发比的是顶层，措辞漂移要它红；这里比的是分类，括号补语不该算漂移。
_DATA_ANCHOR: Final[str] = "`data` 字段"
_META_ANCHOR: Final[str] = "`meta` 字段"
_ELEMENT_HEADER_CELL: Final[str] = "元素字段"

#: 后端侧的两个键集用哨兵小节名登记，真值从 AST 现量而不是抄在这里。
_BACKEND: Final[str] = "backend"


class _TemplateError(RuntimeError):
    """投影文件里出现了「键集无法从文本读出」的写法。"""


# --------------------------------------------------------------------------- 通用小件


def _strip_comments_and_strings(text: str) -> str:
    """剥注释、把字符串内容清空但**保留引号与换行**。

    保留空引号而不是整串删掉，是为了不让字符串里的 `(`/`,` 影响配平：删空会把
    `f("a(")` 变成 `f()`（配平正常），而把内容换成别的字符就可能自己造出一层括号。
    已知边界：模板串里的 `${...}` 会被整段吃掉——本仓的键值不依赖插值内容，
    而 `fixtures.ts` 用它的地方全在 `fail()` 的 message 上，那不在射程内。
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
        if char in {'"', "'", "`"}:
            quote = char
            start = index
            index += 1
            while index < length and text[index] != quote:
                # 反斜杠逃掉下一格，否则 'a\'' 会在这里把串判成结束。
                index += 2 if text[index] == "\\" else 1
            index += 1
            # 换行数要保住：多行模板串（`...`）被清成两枚引号会让行号错位，
            # 而本文件后面那几处 `re.MULTILINE` 的锚都按行首匹配。
            out.append("\n" * text[start:index].count("\n"))
            out.append(quote * 2)
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _split_at_depth_zero(text: str, separator: str) -> list[str]:
    """按深度 0 的分隔符切开（圆/方/花括号都算深度）。"""
    parts: list[str] = []
    depth = 0
    buffer: list[str] = []
    for char in text:
        if char in "{[(":
            depth += 1
        elif char in "}])":
            depth -= 1
        if char == separator and depth == 0:
            parts.append("".join(buffer))
            buffer = []
            continue
        buffer.append(char)
    parts.append("".join(buffer))
    return [part for part in parts if part.strip()]


def _matching(source: str, open_index: int, opener: str, closer: str) -> int:
    depth = 0
    for index in range(open_index, len(source)):
        if source[index] == opener:
            depth += 1
        elif source[index] == closer:
            depth -= 1
            if depth == 0:
                return index
    msg = f"{opener} 找不到配对的 {closer}"
    raise _TemplateError(msg)


def _body_open(source: str, start: int) -> int:
    """从参数表的 `(` 起点找到函数体的 `{`（跳过签名里的圆括号与方括号）。"""
    depth_paren = 0
    depth_bracket = 0
    index = start
    while index < len(source):
        char = source[index]
        if char == "(":
            depth_paren += 1
        elif char == ")":
            depth_paren -= 1
        elif char == "[":
            depth_bracket += 1
        elif char == "]":
            depth_bracket -= 1
        elif char == "{" and depth_paren == 0 and depth_bracket == 0:
            return index
        index += 1
    msg = "函数签名之后找不到函数体的左花括号"
    raise _TemplateError(msg)


# --------------------------------------------------------------------------- 文档侧

_SECTION_HEADING: Final[re.Pattern[str]] = re.compile(r"\A### ([A-Z]+ /[^\s`]*)\s*\Z")


def _doc_sections(text: str) -> dict[str, list[str]]:
    """小节名 → 该小节内的行。与 `tests/test_api_docs.py` 同一口径：上一节遇更高级标题即结束。"""
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        heading = _SECTION_HEADING.match(line)
        if heading is not None:
            current = heading.group(1)
            sections[current] = []
            continue
        if current is None:
            continue
        if line.startswith("## "):
            current = None
            continue
        sections[current].append(line)
    return sections


def _row_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _tables(lines: list[str]) -> list[tuple[str, str, list[str]]]:
    """小节内的每张 markdown 表 → (表头首格, 紧邻的上一句非空行, 数据行)。"""
    out: list[tuple[str, str, list[str]]] = []
    index = 0
    while index < len(lines):
        if lines[index].startswith("| "):
            header_cell = _row_cells(lines[index])[0]
            rows: list[str] = []
            probe = index + 2  # 跳过分隔行
            while probe < len(lines) and lines[probe].startswith("|"):
                rows.append(lines[probe])
                probe += 1
            back = index - 1
            while back >= 0 and lines[back].strip() == "":
                back -= 1
            anchor = lines[back].strip() if back >= 0 else ""
            out.append((header_cell, anchor, rows))
            index = probe
        else:
            index += 1
    return out


def _is_the_table_for(header_cell: str, anchor: str, table: str) -> bool:
    """一张表是否就是 `table` 那一类。三类的判据不同形，所以不能合成一个前缀比较。"""
    if table == "data":
        return anchor.startswith(_DATA_ANCHOR)
    if table == "meta":
        return anchor.startswith(_META_ANCHOR)
    return header_cell == _ELEMENT_HEADER_CELL or "元素" in anchor


def _table_keys(lines: list[str], table: str, section: str) -> set[str]:
    """把某一类表的第二列读成键集。判不出唯一一张就红——静默挑一张正是这类闸最容易失效的地方。"""
    tables = _tables(lines)
    candidates = [rows for cell, anchor, rows in tables if _is_the_table_for(cell, anchor, table)]
    if len(candidates) != 1:
        msg = (
            f"`docs/api.md` 的「{section}」里 {table} 表匹配到 {len(candidates)} 张，期望恰好一张"
            "（锚点措辞变了要同批改本文件的判据，别改成取第一张）"
        )
        raise AssertionError(msg)
    keys: set[str] = set()
    for row in candidates[0]:
        cells = _row_cells(row)
        key = cells[0].strip("`") if cells else ""
        if key:
            keys.add(key)
    return keys


# --------------------------------------------------------------------------- 前端侧

_FUNCTION_HEAD: Final[re.Pattern[str]] = re.compile(
    r"^export function ([A-Za-z_$][\w$]*)\(", re.MULTILINE
)
_BARE_KEY: Final[re.Pattern[str]] = re.compile(r"\A(?P<key>[A-Za-z_$][\w$]*)\s*:")
_QUOTED_KEY: Final[re.Pattern[str]] = re.compile(r"\A'(?P<key>[^']*)'\s*:")
_SPREAD_BUILDER: Final[re.Pattern[str]] = re.compile(r"\A\.\.\.(?P<name>[A-Za-z_$][\w$]*)\s*\(")


def _entry_key(entry: str) -> tuple[str, str | None]:
    """一条条目 → (键, 需展开的构造器名)。读不出就抛，不猜。"""
    text = entry.strip()
    spread = _SPREAD_BUILDER.match(text)
    if spread is not None:
        return ("", spread.group("name"))
    bare = _BARE_KEY.match(text)
    if bare is not None:
        return (bare.group("key"), None)
    quoted = _QUOTED_KEY.match(text)
    if quoted is not None:
        return (quoted.group("key"), None)
    excerpt = " ".join(text.split())[:60]
    msg = f"读不出这一条的键（模板只允许「键: 表达式」与「...构造器(...)」）：{excerpt}"
    raise _TemplateError(msg)


def _builder_bodies(source: str) -> dict[str, str]:
    """构造器名 → 去掉 `return` 与外层花括号后的对象字面量内容。"""
    stripped = _strip_comments_and_strings(source)
    bodies: dict[str, str] = {}
    for head in _FUNCTION_HEAD.finditer(stripped):
        name = head.group(1)
        open_index = _body_open(stripped, head.end() - 1)
        close_index = _matching(stripped, open_index, "{", "}")
        inner = stripped[open_index + 1 : close_index].strip()
        if not inner.startswith("return"):
            msg = f"{name} 的函数体第一条语句不是 return（模板要求「只有一条 return 对象字面量」）"
            raise _TemplateError(msg)
        after_return = inner[len("return") :].strip()
        if not after_return.startswith("{"):
            msg = f"{name} 的 return 不直接返回对象字面量"
            raise _TemplateError(msg)
        literal_open = _body_open(after_return, 0)
        literal_close = _matching(after_return, literal_open, "{", "}")
        trailing = after_return[literal_close + 1 :].strip().rstrip(";").strip()
        if trailing:
            msg = f"{name} 的 return 之后还有内容：{trailing[:40]}"
            raise _TemplateError(msg)
        bodies[name] = after_return[literal_open + 1 : literal_close]
    return bodies


def _builder_keys(
    name: str,
    bodies: dict[str, str],
    seen: frozenset[str] = frozenset(),
) -> set[str]:
    """构造器发出的键集：字面键，并上展开的兄弟构造器的键集（`...kbListRow(row)` 那一族）。"""
    if name in seen:
        msg = f"构造器展开成了环：{name}"
        raise _TemplateError(msg)
    if name not in bodies:
        msg = f"展开了一枚不在本文件里的构造器：{name}"
        raise _TemplateError(msg)
    keys: set[str] = set()
    for entry in _split_at_depth_zero(bodies[name], ","):
        key, spread = _entry_key(entry)
        if spread is None:
            keys.add(key)
            continue
        keys |= _builder_keys(spread, bodies, seen | {name})
    return keys


def _projections_text() -> str:
    if not _PROJECTIONS.is_file():
        pytest.fail(f"投影文件不在场：{_PROJECTIONS.relative_to(_REPO_ROOT)}（本闸不 skip）")
    return _PROJECTIONS.read_text(encoding="utf-8")


def _projection_keys(text: str | None = None) -> dict[str, set[str]]:
    bodies = _builder_bodies(_projections_text() if text is None else text)
    return {name: _builder_keys(name, bodies) for name in bodies}


# --------------------------------------------------------------------------- 后端侧


def _dict_keys(node: ast.Dict) -> set[str]:
    return {
        key.value
        for key in node.keys
        if isinstance(key, ast.Constant) and isinstance(key.value, str)
    }


def _meta_keyword(node: ast.AST) -> ast.Dict | None:
    """`meta={...}` 形状的关键字实参（信封构造点用的是这一族）。"""
    if isinstance(node, ast.keyword) and node.arg == "meta" and isinstance(node.value, ast.Dict):
        return node.value
    return None


def _meta_dict_entry(key: ast.expr | None, value: ast.expr) -> ast.Dict | None:
    """`"meta": {...}` 形状的字典条目（`error_envelope` 内部拼的那枚用的是这一族）。"""
    if isinstance(key, ast.Constant) and key.value == "meta" and isinstance(value, ast.Dict):
        return value
    return None


def _backend_meta_keys() -> set[str]:
    """全仓 `meta` 的键全集：`"meta": {...}` 的字典字面量 + `meta={...}` 的关键字实参。

    走 AST 而不是 grep 子串：`rules/http-entry.md` 里那句「`meta` 只有 `page_size` 与 …」
    成段写在活文档里，按子串扫会把**假话本身**读成一条后端读数——这正是本轮要抓的东西。
    """
    keys: set[str] = set()
    for path in [*sorted(_API_ROOT.rglob("*.py")), _ERRORS_FILE]:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            inline = _meta_keyword(node)
            if inline is not None:
                keys |= _dict_keys(inline)
                continue
            if not isinstance(node, ast.Dict):
                continue
            for key, value in zip(node.keys, node.values, strict=False):
                nested = _meta_dict_entry(key, value)
                if nested is not None:
                    keys |= _dict_keys(nested)
    return keys


def _backend_problems_meta_keys() -> set[str]:
    """422 那一发的 `meta` 键集：从 `error_envelope(..., meta=...)` 现量，不抄字面。"""
    tree = ast.parse(_ERRORS_FILE.read_text(encoding="utf-8"), filename=str(_ERRORS_FILE))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name != "error_envelope":
            continue
        for keyword in node.keywords:
            if keyword.arg == "meta" and isinstance(keyword.value, ast.Dict):
                return _dict_keys(keyword.value)
    pytest.fail("src/kb/core/errors.py 里找不到带 meta 的 error_envelope 调用")
    raise AssertionError  # pragma: no cover


def _backend_problem_keys() -> set[str]:
    """`meta.problems` 逐条的键集：从 `problems = [...]` 那一处现量（不回显提交值那条定案）。"""
    tree = ast.parse(_ERRORS_FILE.read_text(encoding="utf-8"), filename=str(_ERRORS_FILE))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "problems" for t in node.targets):
            continue
        keys: set[str] = set()
        for sub in ast.walk(node.value):
            if isinstance(sub, ast.Dict):
                keys |= _dict_keys(sub)
        if keys:
            return keys
    pytest.fail("src/kb/core/errors.py 里找不到 problems 的构造点，422 的逐字段形状因此没有真值源")
    raise AssertionError  # pragma: no cover


# --------------------------------------------------------------------------- 登记表

#: 投影构造器 → 它必须与之逐字对齐的 (小节, 表种)。一枚构造器对多张表是**有意**的：
#: 建档与改档、加票与撤票各自有两张一模一样的表，并成一次检查比抄两遍更不易走偏，
#: 而任一张改了列都会当场红。
_STUB_TABLES: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "whoamiBody": (("GET /v1/whoami", "data"),),
    "loginBody": (("POST /v1/auth/login", "data"),),
    "logoutBody": (("POST /v1/auth/logout", "data"),),
    "kbListRow": (("GET /v1/knowledge-bases", "element"),),
    "kbListBody": (("GET /v1/knowledge-bases", "data"),),
    "kbDetailBody": (("GET /v1/knowledge-bases/{kb_id}", "data"),),
    "kbWriteBody": (
        ("POST /v1/knowledge-bases", "data"),
        ("PUT /v1/knowledge-bases/{kb_id}", "data"),
    ),
    "docListRow": (("GET /v1/documents", "element"),),
    "docListBody": (("GET /v1/documents", "data"),),
    "docDetailBody": (("GET /v1/documents/{document_id}", "data"),),
    "uploadBody": (("POST /v1/documents", "data"),),
    "deleteBody": (("DELETE /v1/documents/{document_id}", "data"),),
    "jobBody": (("GET /v1/jobs/{job_id}", "data"),),
    "aclGrantRow": (("GET /v1/documents/{document_id}/acl", "element"),),
    "aclListBody": (("GET /v1/documents/{document_id}/acl", "data"),),
    "grantWriteBody": (
        ("POST /v1/documents/{document_id}/acl", "data"),
        ("DELETE /v1/documents/{document_id}/acl/{grant_id}", "data"),
    ),
    "userRow": (("GET /v1/users", "element"),),
    "userListBody": (("GET /v1/users", "data"),),
    "departmentRow": (("GET /v1/departments", "element"),),
    "departmentListBody": (("GET /v1/departments", "data"),),
    "qaSessionRow": (("GET /v1/qa-sessions", "element"),),
    "qaSessionListBody": (("GET /v1/qa-sessions", "data"),),
    "qaMessageRow": (("GET /v1/qa-sessions/{session_id}/messages", "element"),),
    "qaMessageListBody": (("GET /v1/qa-sessions/{session_id}/messages", "data"),),
    # 归因榜只登记 `data` 那一张。小节内另有两张 `元素字段` 表（每档三格 / 每名次三格），
    # 而 element 的判据会同时抓到它们——登记任何一枚都让那一节量到两张候选，
    # 于是 `test_an_ambiguous_element_table_is_an_error` 那一族的判据当场响。
    # **那是期望行为**：嵌套两层的形状交给 `vue-tsc`（`traceStageBlock` / `traceEntryBlock`
    # 都不导出，`_FUNCTION_HEAD` 只匹配 `^export function`），与 `mcpTurn` 同一处置、同一代价。
    "traceBody": (("GET /v1/qa/messages/{message_id}/trace", "data"),),
    # 审计两枚端点**共用同一份元素形状**（同一枚 `_audit_row`），而文档只在列表那一节列了元素表
    # ——轨迹那一节写的是「与上一节逐字相同」的散文，没有第二张可比。所以元素侧只登记一次，
    # **不给轨迹节造一张元素表**：造了就是把散文抄成第二份真值源，改列时会只改一处。
    # MCP 两枚端点**共用同一份元素形状**（同一个渲染器，八键逐字同集），所以一枚构造器对两张表。
    # 登记两侧不是冗余：文档里那句「那张表就是本节的字段表」是散文，只有两次对拍能把它钉住。
    "mcpServerRow": (
        ("GET /v1/mcp/servers", "element"),
        ("POST /v1/mcp/servers/{server}/probe", "data"),
    ),
    "mcpServersBody": (("GET /v1/mcp/servers", "data"),),
    # 两枚端点都**没有 meta**，因此这里没有 MCP 的 meta 登记行。
    "auditRow": (("GET /v1/audit", "element"),),
    # `data` 顶层键则两节都有表且都只有一张（`entries`），所以两侧都登记——
    # 共用一枚构造器正是为了「只改一节就红」。
    "auditListBody": (
        ("GET /v1/audit", "data"),
        ("GET /v1/audit/requests/{request_id}", "data"),
    ),
    "ascPageMeta": (
        ("GET /v1/knowledge-bases", "meta"),
        ("GET /v1/departments", "meta"),
        # 轨迹是升序那一支：与列表同形状、反方向，并进来的唯一条件是游标键同集（`next_after_id`）。
        ("GET /v1/audit/requests/{request_id}", "meta"),
    ),
    # 会话列表与文档列表同为降序主键游标，`meta` 逐字同集，所以共用一枚构造器；
    # 消息那一枚**不并进这里**——它的游标键不是 id（`ordinalPageMeta`）。
    "descPageMeta": (
        ("GET /v1/documents", "meta"),
        ("GET /v1/qa-sessions", "meta"),
        ("GET /v1/audit", "meta"),
    ),
    "ordinalPageMeta": (("GET /v1/qa-sessions/{session_id}/messages", "meta"),),
    "problemsMeta": ((_BACKEND, "problems"),),
    "problemEntry": ((_BACKEND, "problem_entry"),),
}

#: `ok(...)` 第二参允许出现的构造器（成功体的 `meta` 那一族）。
_META_BUILDERS: Final[frozenset[str]] = frozenset(
    {"ascPageMeta", "descPageMeta", "ordinalPageMeta"}
)


def _expected_keys(section: str, table: str, doc_sections: dict[str, list[str]]) -> set[str]:
    if section == _BACKEND:
        return _backend_problems_meta_keys() if table == "problems" else _backend_problem_keys()
    if section not in doc_sections:
        msg = f"登记表指向了一个不存在的小节：{section}（文档改标题要同批改这里，别把它改成跳过）"
        raise AssertionError(msg)
    return _table_keys(doc_sections[section], table, section)


# --------------------------------------------------------------------------- 断言


def test_every_projection_builder_is_registered() -> None:
    """双向对拍：`projections.ts` 里的构造器集合 == 本文件的登记表键集。

    单向的「登记了就必须存在」挡不住**新写了一枚没登记**的投影——而那恰是最需要闸的形状：
    新端点的键集此刻对着谁都没比过。
    """
    builders = set(_projection_keys())
    registered = set(_STUB_TABLES)

    assert builders == registered, (
        f"只在投影里：{sorted(builders - registered)}；"
        f"只在登记表里：{sorted(registered - builders)}"
    )


@pytest.mark.parametrize("builder", sorted(_STUB_TABLES))
def test_each_builder_matches_the_documented_table(builder: str) -> None:
    """替身发出的每一枚键集，逐字等于 `docs/api.md` 那张表的第二列。"""
    actual = _projection_keys()[builder]
    doc_sections = _doc_sections(_DOC_FILE.read_text(encoding="utf-8"))

    for section, table in _STUB_TABLES[builder]:
        expected = _expected_keys(section, table, doc_sections)
        assert actual == expected, (
            f"{builder} 与「{section}」的 {table} 表不一致："
            f"替身多 {sorted(actual - expected)}，少 {sorted(expected - actual)}"
        )


def _call_args(source: str, open_index: int) -> list[str]:
    """从 `(` 的下标读出实参表（顶层逗号切分，字符串已剥）。"""
    close = _matching(source, open_index, "(", ")")
    return _split_at_depth_zero(source[open_index + 1 : close], ",")


def _head_name(arg: str) -> str | None:
    head = re.match(r"\A([A-Za-z_$][\w$]*)\s*\(", arg.strip())
    return head.group(1) if head is not None else None


def _unregistered_emissions(source: str) -> list[str]:
    """应答表源码 → 每一处「绕过登记投影」的写法。空表意味着真的没有，而不是扫描没命中。

    排除声明处用的是 `tests/test_frontend_dev_seam.py` 的同一招（`(?<!function )`）：
    `function ok(data: unknown, …)` 自身会匹配裸 `ok(`，把每一次调用都算成违规的错觉就来自这里。
    """
    registered = set(_STUB_TABLES)
    offenders: list[str] = []

    for call in re.finditer(r"(?<!function )\bok\(", source):
        args = _call_args(source, call.end() - 1)
        if not args:
            offenders.append("有一处 ok() 没有实参")
            continue
        first = _head_name(args[0])
        if first is None or first not in registered or first in _META_BUILDERS:
            offenders.append(f"成功体不是已登记的投影：{' '.join(args[0].split())[:40]}")
        if len(args) > 1 and _head_name(args[1]) not in _META_BUILDERS:
            offenders.append(f"meta 不是 meta 投影：{' '.join(args[1].split())[:40]}")

    for call in re.finditer(r"(?<!function )\bfail\(", source):
        args = _call_args(source, call.end() - 1)
        if len(args) > 3 and not args[3].strip().startswith("problemsMeta("):
            offenders.append(f"失败体的 meta 不是 problemsMeta：{' '.join(args[3].split())[:40]}")

    return offenders


#: 承载应答的模块**下限**（全集按 glob 现量）。前三枚是 2026-12-22 拆出来的形状：
#: 主应答表、MCP 那一支、以及信封出口（`ok` / `fail` 的声明处；调用点判据对它也有意义，
#: 因为 `invalid(...)` 那一发就住在这里）。第四枚 `traceResponses.ts` 是 2026-12-23 归因榜那一支
#: ——它不是因为超限才拆（`fixtures.ts` 当时仍在上限内），而是**为了不再撞**：那一份已 733 行，
#: 再塞一支就过线。同一条 glob 覆盖 + 同一条下限守卫，所以拆出去的那天就在射程内。
_ANSWER_TABLE_FLOOR: Final[frozenset[str]] = frozenset(
    {"fixtures.ts", "mcpResponses.ts", "envelopes.ts", "traceResponses.ts"}
)


def _answer_tables() -> dict[str, str]:
    """替身目录里每一枚 `.ts` → 剥注释与字符串后的源码（文件名 → 内容）。

    **按 glob 派生而不点名单个文件**：应答表会因为行数上限被拆成几份（本仓的 800 行偏好），
    点名「只扫 fixtures.ts」意味着拆出去的那一支从此无闸——而「无闸」在文本层看不出来，
    读起来和「扫过且干净」逐字同形。同族判例是 `tests/test_frontend_dev_seam.py` 对取钟禁令
    的处理：它扫 `dev/*.ts` 整目录，新文件自动在射程内。
    """
    files = sorted(_DEV_DIR.glob("*.ts"))
    names = {path.name for path in files}
    # 空集与「全绿」在这里同形，所以 glob 落空必须响而不是返回空表。
    if not files:
        msg = f"替身目录枚不到文件：{_DEV_DIR.relative_to(_REPO_ROOT)}（glob 写错会静默空转）"
        raise AssertionError(msg)
    # 点名的下限，与 `tests/test_frontend_dev_seam.py:_CLOCK_FLOOR` 同一手法：
    # glob 在目录改名或模块被挪走时会静默少扫，而「少扫一份」读起来和「全绿」逐字同形。
    missing = sorted(_ANSWER_TABLE_FLOOR - names)
    if missing:
        msg = f"承载应答的模块少了 {missing}（改名或搬家要同改下限名单，别把它改成跳过）"
        raise AssertionError(msg)
    return {
        path.name: _strip_comments_and_strings(path.read_text(encoding="utf-8")) for path in files
    }


def test_the_answer_table_emits_nothing_but_registered_projections() -> None:
    """替身目录里每一处 `ok(...)` 的第一参必须是已登记的投影，第二参只能是 meta 投影。

    这一发把「键集只住在 `projections.ts`」从愿望变成结构：应答表里没有能**产出**键的地方，
    于是上一发的对拍就等于钉住了替身发出的每一格。`fail(...)` 的第四参同理只允许 `problemsMeta`。
    """
    offenders = [
        f"{name}：{issue}"
        for name, source in _answer_tables().items()
        for issue in _unregistered_emissions(source)
    ]

    assert not offenders, "；".join(offenders)


def test_the_scan_finds_a_well_formed_call_and_flags_an_inline_object() -> None:
    """上一发的牙齿：同一套扫描对合规样本必须空、对内联字面量必须响。

    没有这一发，`(?<!function )` 写错、或 `_unregistered_emissions` 因为某个正则永不匹配而
    「全绿」，都正好是这一族闸最典型的失效形状。
    """
    compliant = (
        "const a = ok(kbListBody(rows), ascPageMeta(true, 4));\nfunction ok(data: unknown) {}"
    )
    offending = (
        "const a = ok({ knowledge_bases: rows, extra: 1 });\n"
        "const b = fail(409, 'x', 'y', { nope: 1 });"
    )

    assert _unregistered_emissions(_strip_comments_and_strings(compliant)) == []
    # 两处：内联的成功体，以及失败体里那枚裸 meta 字面量。
    assert len(_unregistered_emissions(_strip_comments_and_strings(offending))) == 2


def _meta_interface_keys() -> set[str]:
    if not _ENVELOPE.is_file():
        pytest.fail(f"信封类型不在场：{_ENVELOPE.relative_to(_REPO_ROOT)}（本闸不 skip）")
    source = _ENVELOPE.read_text(encoding="utf-8")
    match = re.search(r"^export interface Meta \{(.*?)^\}", source, re.MULTILINE | re.DOTALL)
    if match is None:
        pytest.fail("api/envelope.ts 里读不出 `export interface Meta`，类型侧的对拍因此没有对象")
    keys: set[str] = set()
    for line in match.group(1).splitlines():
        field = re.match(r"\A\s*(?:readonly\s+)?([A-Za-z_$][\w$]*)\??\s*:", line)
        if field is not None:
            keys.add(field.group(1))
    return keys


def test_the_meta_interface_matches_the_backend_meta_universe() -> None:
    """TS 的 `Meta` 键集 == 后端全仓实际发过的 `meta` 键集（AST 现量）。

    这一发与上面那族不同源：它比的不是文档而是**运行时**，所以文档与替身同时写错同一个键
    仍然红（那正是 `page_size` 那三层的形状）。
    """
    typed = _meta_interface_keys()
    emitted = _backend_meta_keys()

    assert typed == emitted, (
        f"类型侧多 {sorted(typed - emitted)}，后端从不发这些；"
        f"后端发了而类型没有：{sorted(emitted - typed)}"
    )


def test_the_backend_emits_neither_page_size_nor_total() -> None:
    """把那句假话钉成断言：`page_size` 与 `total` 在后端**零发射点**。

    要分清两侧：`page_size` 是**入参**（`src/kb/api` 下三处列表端点都收），只是从不**回显**。
    所以那句「`meta` 只有 `page_size` 与 …」不是笔误而是从未兑现——两条形同虚设的子串扫
    在这里都不许命中：`grep -rnE '"page_size":' src/` 与 `grep -rnE '"total"' src/` 现量各 0，
    `git log --oneline -S '"page_size":'` 全仓零命中（不是「删掉了」而是「没写过」）。
    界面因此不许显示「共 N 条」，也不许回显「每页 N 条」。
    第一发是防「现量本身坏掉」——`_backend_meta_keys()` 返回空集时，后两发会假绿。
    """
    universe = _backend_meta_keys()

    assert universe, "现量出了空的 meta 全集，说明扫描本身坏了，下面两发不成立"
    assert "page_size" not in universe
    assert "total" not in universe


def test_the_422_problem_shape_matches_the_backend() -> None:
    """422 的 `meta.problems` 逐字段形状只有一处真值源，且它在后端与替身之间同形。"""
    keys = _projection_keys()["problemEntry"]

    assert keys == _backend_problem_keys()


# --------------------------------------------------------------------------- 闸的牙齿


def test_the_template_rejects_a_shorthand_entry() -> None:
    """`result,` 这种简写条目读不出键的来处 → 抛。"""
    with pytest.raises(_TemplateError, match="读不出这一条的键"):
        _keys_of_sample("export function x() {\n  return {\n    result,\n  };\n}\n")


def test_the_template_rejects_a_variable_spread() -> None:
    """`...row` 展开的是变量而不是构造器 → 抛。那正是替身曾经撒过谎的形状（文档详情那一发）。"""
    with pytest.raises(_TemplateError, match="读不出这一条的键"):
        _keys_of_sample("export function x() {\n  return {\n    ...row,\n  };\n}\n")


def test_the_template_rejects_a_spread_of_an_unregistered_builder() -> None:
    """`...fromElsewhere(row)` 形状合规但键集住在本文件外 → 抛，不去猜也别去 import 着读。"""
    with pytest.raises(_TemplateError, match="不在本文件里的构造器"):
        _keys_of_sample("export function x() {\n  return {\n    ...elsewhere(row),\n  };\n}\n")


def test_the_template_rejects_a_computed_key() -> None:
    """计算键 `[k]: v` 让键集取决于运行时 → 抛。"""
    with pytest.raises(_TemplateError, match="读不出这一条的键"):
        _keys_of_sample("export function x() {\n  return {\n    [k]: v,\n  };\n}\n")


def test_the_template_rejects_a_builder_with_two_statements() -> None:
    """`return` 之前有别的语句 ⇒ 键可能被赋值改过，读文本就不够了 → 抛。"""
    with pytest.raises(_TemplateError, match="第一条语句不是 return"):
        _keys_of_sample("export function x() {\n  const a = 1;\n  return {\n    k: a,\n  };\n}\n")


def test_the_template_still_spreads_a_sibling_builder() -> None:
    """反证的反证：`...sibling(row)` 这种**登记过**的展开要读得出，否则上一族全是空响。"""
    sample = (
        "export function sibling(row: T) {\n  return {\n    a: row.a,\n    b: row.b,\n  };\n}\n"
        "export function outer(row: T) {\n  return {\n    ...sibling(row),\n    c: 1,\n  };\n}\n"
    )

    assert _keys_of_sample(sample, "outer") == {"a", "b", "c"}


def _keys_of_sample(source: str, name: str = "x") -> set[str]:
    bodies = _builder_bodies(source)
    return _builder_keys(name, bodies)


def test_an_unknown_section_is_an_error_not_a_skip() -> None:
    """登记表写错小节名时必须红，而不是默默通过。"""
    doc_sections = _doc_sections(_DOC_FILE.read_text(encoding="utf-8"))

    with pytest.raises(AssertionError, match="不存在的小节"):
        _expected_keys("GET /v1/nope", "data", doc_sections)


def test_an_ambiguous_element_table_is_an_error() -> None:
    """同一小节里两张都长得像元素表 → 红，不取第一张。"""
    sample = [
        "| 元素字段 | 类型 | 说明 |",
        "| --- | --- | --- |",
        "| `a` | int | x |",
        "",
        "每一个元素两格：",
        "| 字段 | 类型 | 说明 |",
        "| --- | --- | --- |",
        "| `b` | int | y |",
    ]

    with pytest.raises(AssertionError, match="期望恰好一张"):
        _table_keys(sample, "element", "GET /v1/x")


def test_the_parity_check_still_bites_on_a_mutated_projection() -> None:
    """变异复验：往真投影里塞一格，上一族的对拍必须当场红。

    没有这一发，前面所有「绿」只证明解析器没读到东西。与 `test_frontend_contract.py` 同族。
    """
    text = _projections_text()
    anchor = "profile_id: null,"
    assert anchor in text, "kbDetailBody 的锚点串变了，本发的变异注入要同批改"
    mutated = text.replace(anchor, f"{anchor}\n    injected_key: null,", 1)

    keys = _projection_keys(mutated)["kbDetailBody"]
    doc_sections = _doc_sections(_DOC_FILE.read_text(encoding="utf-8"))
    expected = _table_keys(
        doc_sections["GET /v1/knowledge-bases/{kb_id}"],
        "data",
        "GET /v1/knowledge-bases/{kb_id}",
    )

    assert keys != expected
    assert "injected_key" in keys - expected
