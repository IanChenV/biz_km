"""格 50 那枚闸的**读侧**（`tests/test_frontend_stub_verdicts.py` 的机械半边）。

口径正文——七条判据、三枚 openapi 坑、五档刻意不做——住那份用例件的模块 docstring，
因为它是读者打开的入口。本件只搬三样：路径常量、后端投影的读法（`create_app().openapi()`
那张 spec 怎么拆）、`frontend/src/dev/` 与 `features/` 的源码文本读法，以及点名到端点的
登记表。件名刻意不带 `test_` 前缀，pytest 不收它（同 `roster_flow_support.py` 一族）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

_REPO_ROOT = Path(__file__).resolve().parents[1]
_DEV_DIR = _REPO_ROOT / "frontend" / "src" / "dev"
_VIEWS_DIR = _REPO_ROOT / "frontend" / "src" / "features"
_ENUMS_PATH = _REPO_ROOT / "frontend" / "src" / "api" / "enums.ts"

#: 后端整数坐标的上界（`db/models/common.py:BIGINT_SIGNED_MAX`）。替身**不抄它**（JS 表示不住），
#: 所以本闸只在「后端上界恰好是它」时允许表里省略 `max`。
_INT64_CEILING: Final = 9223372036854775807

_Kind = Literal["query", "roster", "coverage", "path", "loc", "view", "body", "shape", "scan"]


class _ShapeError(RuntimeError):
    """形状读不出来。抛而不是跳过：跳过会把「算不出来」读成「不必对拍」。"""


# --------------------------------------------------------------------------
# openapi 那一侧
# --------------------------------------------------------------------------

_SPEC: dict[str, Any] | None = None


def _spec() -> dict[str, Any]:
    """`create_app().openapi()` 一次，模块内复用（建它不要库也不要凭据）。"""
    global _SPEC  # 缓存一枚只读投影，不是可变状态
    if _SPEC is None:
        from kb.core.config import Settings
        from kb.main import create_app

        _SPEC = create_app(Settings(_env_file=None)).openapi()
    return _SPEC


def _unwrap(schema: Mapping[str, Any]) -> dict[str, Any]:
    """把 `anyOf[{实形}, {type: null}]` 摘成实形；**坑 3**。摘不出就原样交回。"""
    if "anyOf" not in schema:
        return dict(schema)
    for arm in schema["anyOf"]:
        if arm.get("type") != "null":
            return dict(arm)
    return dict(schema)


def _nullable(schema: Mapping[str, Any]) -> bool:
    return any(arm.get("type") == "null" for arm in schema.get("anyOf", []))


def _bounds(flat: Mapping[str, Any]) -> tuple[int | None, int | None]:
    """读出闭区间下界与上界。`exclusiveMinimum` 换算成含的那一档（**坑 1**）。"""
    if "minimum" in flat:
        low: int | None = int(flat["minimum"])
    elif "exclusiveMinimum" in flat:
        low = int(flat["exclusiveMinimum"]) + 1
    else:
        low = None
    high = int(flat["maximum"]) if "maximum" in flat else None
    return low, high


def _query_ints(op: Mapping[str, Any]) -> list[tuple[str, int | None, int | None, int | None]]:
    """一枚操作的整数 query 参数，按 `parameters[]` 的**声明序**交回。"""
    rows: list[tuple[str, int | None, int | None, int | None]] = []
    for param in op.get("parameters", []):
        if param.get("in") != "query":
            continue
        flat = _unwrap(param["schema"])
        if flat.get("type") != "integer":
            continue
        low, high = _bounds(flat)
        default = param["schema"].get("default", flat.get("default"))
        rows.append((str(param["name"]), low, high, None if default is None else int(default)))
    return rows


def _path_ints(spec: Mapping[str, Any]) -> set[tuple[str, str, str]]:
    """全部 (方法, 路径, 整数路径参数名)。"""
    rows: set[tuple[str, str, str]] = set()
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            for param in op.get("parameters", []):
                if param.get("in") != "path":
                    continue
                if _unwrap(param["schema"]).get("type") != "integer":
                    continue
                rows.add((method.upper(), path, str(param["name"])))
    return rows


def _body_schema(spec: Mapping[str, Any], method: str, path: str) -> dict[str, Any]:
    """该端点的体 schema（`$ref` 已解析）。读不到抛——路径写错要在闸里响，不许静默空拍。"""
    op = spec["paths"].get(path, {}).get(method.lower())
    if op is None:
        msg = f"openapi 里没有 {method} {path}"
        raise _ShapeError(msg)
    content = (op.get("requestBody") or {}).get("content") or {}
    media = content.get("application/json") or content.get("multipart/form-data")
    if media is None:
        msg = f"{method} {path} 没有已登记的媒体类型：{sorted(content)}"
        raise _ShapeError(msg)
    return _resolve(spec, media["schema"])


def _resolve(spec: Mapping[str, Any], schema: Mapping[str, Any]) -> dict[str, Any]:
    if "$ref" not in schema:
        return dict(schema)
    name = schema["$ref"].rsplit("/", 1)[-1]
    found = spec.get("components", {}).get("schemas", {}).get(name)
    if found is None:
        msg = f"components.schemas 里没有 {name}"
        raise _ShapeError(msg)
    return dict(found)


def _field_schema(spec: Mapping[str, Any], prop: Mapping[str, Any]) -> dict[str, Any]:
    """体里一枚格子的**可比较形状**：类型、可空、长度、枚举、界。"""
    resolved = _unwrap(prop)
    if "$ref" in prop:
        named = _resolve(spec, prop)
        resolved = {**named, **{k: v for k, v in prop.items() if k in ("default",)}}
    enum = resolved.get("enum")
    low, high = _bounds(resolved)
    return {
        "type": resolved.get("type"),
        "enum": None if enum is None else [str(item) for item in enum],
        "min_length": resolved.get("minLength"),
        "max_length": resolved.get("maxLength"),
        "low": low,
        "high": high,
        "nullable": _nullable(prop),
        "has_default": "default" in prop or "default" in resolved,
    }


# --------------------------------------------------------------------------
# 前端那一侧：读源码文本
# --------------------------------------------------------------------------


def _strip_comments(text: str) -> str:
    """剥注释，**保留串内容与行号**。

    与 `tests/test_frontend_stub_limits.py` 的读法不同且是有意的：那一族判「代码里出现裸数字」，
    解释性的散文里就带着那个坏例子本身；本格判的是**串里的字段名**，把串清空就等于把全部判据
    改成恒真。代价同族：注释里写一枚 `body.name` 不会被数成一个使用点（注释已剥），但注释里
    写一枚裸数字也不会被那一族抓到——两族各自登记了自己的盲区。
    """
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
        out.append(char)
        index += 1
    return "".join(out)


def _dev_sources(front: Mapping[str, str] | None = None) -> dict[str, str]:
    """`dev/*.ts` 全文（未剥注释）。读不到一律抛——glob 落空会让七条判据同时静默空拍。"""
    if front is not None:
        return dict(front)
    paths = sorted(_DEV_DIR.glob("*.ts"))
    if len(paths) < _DEV_FILE_FLOOR:
        msg = f"frontend/src/dev 只读到 {len(paths)} 份 .ts，低于下限 {_DEV_FILE_FLOOR}"
        raise _ShapeError(msg)
    return {f"dev/{path.name}": path.read_text(encoding="utf-8") for path in paths}


def _view_sources(views: Mapping[str, str] | None = None) -> dict[str, str]:
    if views is not None:
        return dict(views)
    return {
        f"features/{path.relative_to(_VIEWS_DIR)}": path.read_text(encoding="utf-8")
        for path in sorted(_VIEWS_DIR.rglob("*.vue"))
    }


#: 下限守卫：本仓 dev 层的文件数只会随拆文件**变多**，跌破这枚就是扫描坏了。
_DEV_FILE_FLOOR: Final = 12


def _int_map(dev: Mapping[str, str]) -> dict[str, int]:
    """`dev/*.ts` 里的**整数**常量：`const NAME = 500;` 或 `const NAME = 20 * 1024 * 1024;`。

    符号名而不是值是本闸的承重件——表里写 `max: KB_PAGE_SIZE_MAX`，闸要能把那枚**符号**读成一个数
    才能与后端对拍。非数值的常量（串、名单、正则）**不进这张表**而不是抛：同一份文件里
    `const DEV_CSRF_TOKEN = '…'` 与 `const KB_NAME_MAX = 128;` 同形出现，一抛就是把全部判据
    改成恒红。真正的「读不出」落在 `_number` 上——表里引用了一张表**该有**的符号而它不在，那才抛。
    """
    found: dict[str, int] = {}
    for text in dev.values():
        code = _strip_comments(text)
        for match in re.finditer(
            r"(?:export )?const (?P<n>[A-Z][A-Z0-9_]*) = (?P<v>[^;\n]+);", code
        ):
            value = _eval_int(match.group("v"))
            if value is not None:
                found[match.group("n")] = value
    return found


_INT_LITERAL_RE = re.compile(r"[0-9][0-9_]*")


def _eval_int(text: str) -> int | None:
    """认得「整数」与「整数之积」两形；别的交回 `None`（不抛——见 `_int_map` 的理由）。"""
    parts = [piece.strip() for piece in text.split("*")]
    if not all(_INT_LITERAL_RE.fullmatch(piece) for piece in parts):
        return None
    value = 1
    for piece in parts:
        value *= int(piece.replace("_", ""))
    return value


def _enum_map() -> dict[str, tuple[str, ...]]:
    """`api/enums.ts` 的名单（纪律：每族一行 `export const X = [...] as const;`）。"""
    text = _ENUMS_PATH.read_text(encoding="utf-8")
    found: dict[str, tuple[str, ...]] = {}
    for match in re.finditer(
        r"export const (?P<n>[A-Z][A-Z0-9_]*) = \[(?P<v>[^\]]*)\] as const;", text
    ):
        found[match.group("n")] = tuple(re.findall(r"'([^']*)'", match.group("v")))
    if "PRINCIPAL_TYPES" not in found:
        msg = "api/enums.ts 里读不出 PRINCIPAL_TYPES，枚举对拍整族会空拍"
        raise _ShapeError(msg)
    return found


@dataclass(frozen=True)
class _IntEntry:
    name: str
    low: int
    high: int | None
    fallback: int | None


_TABLE_RE = re.compile(
    r"^export const (?P<n>[A-Z][A-Z_]*_PARAMS): readonly IntSpec\[\] = \[\n(?P<b>.*?)^\];",
    re.MULTILINE | re.DOTALL,
)
_ENTRY_RE = re.compile(r"\{\s*name: '(?P<n>[a-z_]+)',(?P<b>[^}]*)\},")
_KV_RE = re.compile(r"(?P<k>min|max|fallback|reason): (?P<v>'[^']*'|[A-Za-z0-9_]+)")


def _query_tables(dev: Mapping[str, str]) -> dict[str, tuple[_IntEntry, ...]]:
    """`queryParams.ts` 里那几张表，解析成 `(名字, 下界, 上界, 缺省)` 的按序元组。"""
    text = dev.get("dev/queryParams.ts")
    if text is None:
        raise _ShapeError("dev/queryParams.ts 不在读到的文件里")
    numbers = _int_map(dev)
    tables: dict[str, tuple[_IntEntry, ...]] = {}
    for match in _TABLE_RE.finditer(_strip_comments(text)):
        entries: list[_IntEntry] = []
        for entry in _ENTRY_RE.finditer(match.group("b")):
            fields = {kv.group("k"): kv.group("v") for kv in _KV_RE.finditer(entry.group("b"))}
            if "min" not in fields:
                msg = f"{match.group('n')} 的 `{entry.group('n')}` 没写下界"
                raise _ShapeError(msg)
            entries.append(
                _IntEntry(
                    name=entry.group("n"),
                    low=_number(fields["min"], numbers),
                    high=None if "max" not in fields else _number(fields["max"], numbers),
                    fallback=None
                    if "fallback" not in fields
                    else _number(fields["fallback"], numbers),
                )
            )
        if not entries:
            msg = f"{match.group('n')} 里一枚条目都没解析出来"
            raise _ShapeError(msg)
        tables[match.group("n")] = tuple(entries)
    return tables


def _number(token: str, numbers: Mapping[str, int]) -> int:
    if re.fullmatch(r"[0-9]+", token):
        return int(token)
    if token not in numbers:
        msg = f"符号 `{token}` 在 dev/ 里读不到整数定义"
        raise _ShapeError(msg)
    return numbers[token]


# --------------------------------------------------------------------------
# 登记表（这些是本闸对「谁用哪个区间」的**主张**，逐条与 openapi 对拍）
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class _TableUse:
    """一张坐标表被谁用、在哪枚端点上用、以及调用点所在文件里必须出现的路径锚。"""

    symbol: str
    routes: tuple[tuple[str, str], ...]
    anchor: tuple[str, str]


_QUERY_TABLES: Final = (
    _TableUse(
        "KB_LIST_PARAMS",
        (("GET", "/v1/knowledge-bases"),),
        ("dev/fixtures.ts", "/^\\/v1\\/knowledge-bases$/"),
    ),
    _TableUse(
        "DOCUMENTS_LIST_PARAMS",
        (("GET", "/v1/documents"),),
        ("dev/fixtures.ts", "/^\\/v1\\/documents$/"),
    ),
    _TableUse(
        "ROSTER_PARAMS",
        (("GET", "/v1/users"), ("GET", "/v1/departments")),
        ("dev/fixtures.ts", "'/v1/departments'"),
    ),
    _TableUse(
        "QA_SESSION_PARAMS",
        (("GET", "/v1/qa-sessions"),),
        ("dev/fixtures.ts", "path === '/v1/qa-sessions'"),
    ),
    _TableUse(
        "QA_MESSAGE_PARAMS",
        (("GET", "/v1/qa-sessions/{session_id}/messages"),),
        ("dev/fixtures.ts", "/^\\/v1\\/qa-sessions\\/(\\d+)\\/messages$/"),
    ),
    _TableUse(
        "AUDIT_LIST_PARAMS",
        (("GET", "/v1/audit"),),
        ("dev/auditResponses.ts", "path === '/v1/audit'"),
    ),
    _TableUse(
        "AUDIT_TRAIL_PARAMS",
        (("GET", "/v1/audit/requests/{request_id}"),),
        ("dev/auditResponses.ts", "/^\\/v1\\/audit\\/requests\\/([^/?#]+)$/"),
    ),
)

#: 后端有整数 query 参数而替身**没有**坐标表的路由，逐枚带理由。空集不等于这一族消失：
#: 后端新加一枚而没人接，判据三会当场响。
_NO_TABLE: Final[Mapping[tuple[str, str], str]] = {
    ("GET", "/v1/ops/metrics"): "替身没有这支 handler，页面也没有运维指标那一面（在册零覆盖）",
}


@dataclass(frozen=True)
class _PathParam:
    method: str
    path: str
    name: str
    #: 替身认这枚坐标的那段字面（handler 的匹配式）。`None` = 替身对这一整条路由零覆盖。
    anchor: tuple[str, str] | None


_PATH_PARAMS: Final = (
    _PathParam(
        "GET",
        "/v1/knowledge-bases/{kb_id}",
        "kb_id",
        ("dev/fixtures.ts", "/^\\/v1\\/knowledge-bases\\/(\\d+)$/"),
    ),
    _PathParam(
        "PUT",
        "/v1/knowledge-bases/{kb_id}",
        "kb_id",
        ("dev/fixtures.ts", "/^\\/v1\\/knowledge-bases\\/(\\d+)$/"),
    ),
    _PathParam(
        "GET",
        "/v1/documents/{document_id}",
        "document_id",
        ("dev/fixtures.ts", "/^\\/v1\\/documents\\/(\\d+)$/"),
    ),
    _PathParam(
        "DELETE",
        "/v1/documents/{document_id}",
        "document_id",
        ("dev/fixtures.ts", "/^\\/v1\\/documents\\/(\\d+)$/"),
    ),
    _PathParam(
        "GET",
        "/v1/qa-sessions/{session_id}/messages",
        "session_id",
        ("dev/fixtures.ts", "/^\\/v1\\/qa-sessions\\/(\\d+)\\/messages$/"),
    ),
    _PathParam(
        "GET",
        "/v1/qa/messages/{message_id}/trace",
        "message_id",
        ("dev/traceResponses.ts", "/^\\/v1\\/qa\\/messages\\/(\\d+)\\/trace$/"),
    ),
    _PathParam(
        "GET",
        "/v1/documents/{document_id}/acl",
        "document_id",
        ("dev/fixtures.ts", "/^\\/v1\\/documents\\/(\\d+)\\/acl$/"),
    ),
    _PathParam(
        "POST",
        "/v1/documents/{document_id}/acl",
        "document_id",
        ("dev/fixtures.ts", "/^\\/v1\\/documents\\/(\\d+)\\/acl$/"),
    ),
    _PathParam(
        "DELETE",
        "/v1/documents/{document_id}/acl/{grant_id}",
        "document_id",
        ("dev/fixtures.ts", "/^\\/v1\\/documents\\/(\\d+)\\/acl\\/(\\d+)$/"),
    ),
    _PathParam(
        "DELETE",
        "/v1/documents/{document_id}/acl/{grant_id}",
        "grant_id",
        ("dev/fixtures.ts", "/^\\/v1\\/documents\\/(\\d+)\\/acl\\/(\\d+)$/"),
    ),
    _PathParam(
        "GET", "/v1/jobs/{job_id}", "job_id", ("dev/fixtures.ts", "/^\\/v1\\/jobs\\/(\\d+)$/")
    ),
    # 名册写端三枚：替身对 `/v1/users*` 的**写**路径零覆盖——DEV 只读名册，
    # 写名册只走 `make bootstrap`（规矩 2 的注册期闸），所以这三枚结构性无人判。
    _PathParam("PUT", "/v1/users/{user_id}", "user_id", None),
    _PathParam("GET", "/v1/users/{user_id}/departments", "user_id", None),
    _PathParam("PUT", "/v1/users/{user_id}/departments", "user_id", None),
)

#: 允许出现在 `problemEntry` 首参模板里的形状。每一枚都点名了它在哪份文件、拼哪一档坐标。
_ALLOWED_TEMPLATES: Final[Mapping[str, str]] = {
    "query.${name}": "dev/queryShape.ts——前缀写死在出口，表里的 name 是查询串的键",
    "body.${read.offset}": "dev/streamFixtures.ts——坏 JSON 那一格 loc 是字符偏移",
    "body.kb_ids.${position}": "dev/streamFixtures.ts——元素级 loc 是父名接下标",
}

#: 唯一允许「首参不是字面量」的文件，以及它凭什么：那张表里 field 由 `body.` + 字段名拼出，
#: 而字段名住在调用点交进来的 spec 表里（判据七逐枚与 `components.schemas` 对拍）。
_COMPOSED_LOC_FILES: Final[Mapping[str, str]] = {
    "dev/bodyShape.ts": "const field = `body.${name}`，name 由判据七钉到后端体 schema",
}


#: 提到 `problems` 的界面文件，逐枚点名。`table` 是它按 `problem.field` 查的键表变量名，
#: `routes` 是那枚表单实际会打到的端点（键必须属于这些端点**真能交回**的 loc 全集）。
@dataclass(frozen=True)
class _View:
    path: str
    #: 字面键表：`{ 'body.name': … }[problem.field]`——每一枚键都要能在后端交回的 loc 里找到。
    table: tuple[str, ...]
    #: 分组累加器：`t[problem.field] = bucket`，键由后端交回的那枚 field 自己填（没有字面键表）。
    #: 它不是「抄了一份字段名」所以不拍键集，只要求它在读侧被带 loc 前缀的键查过（见 `reads`）。
    accumulators: tuple[str, ...]
    #: 该文件里**必须出现**的读侧键字面。每一枚都要带 loc 前缀——用裸名读分组结果等于永远读空。
    #: 这一档拍不到「读的是不是同一个对象」（那是 TS 的活），它拍的是「前缀有没有写」：
    #: 2026-12-24 那两枚死键表正是两侧同时写裸名，于是键表自己不报警（见本文件判据六）。
    reads: tuple[str, ...]
    routes: tuple[tuple[str, str], ...]
    note: str


_VIEWS: Final = (
    _View(
        "features/kb/KbForm.vue",
        ("known",),
        (),
        (),
        (("POST", "/v1/knowledge-bases"), ("PUT", "/v1/knowledge-bases/{kb_id}")),
        "建档与改写共用一张字面键表，所以允许两枚端点的并集",
    ),
    _View(
        "features/auth/LoginPage.vue",
        (),
        ("table",),
        ("`body.${name}`",),
        (("POST", "/v1/auth/login"),),
        "写侧按 problem.field 原样分组，读侧只许加 `body.` 前缀现拼（字段名由判据七钉到登录体）",
    ),
    _View(
        "features/documents/UploadDialog.vue",
        (),
        (),
        (),
        (("POST", "/v1/documents"),),
        "把 `problem.field` 原样画出来，不建键表也不分组",
    ),
)


#: 每个 `bodyShape(` 调用点钉到的端点。`anchor` 只给「一支 handler 服务多枚端点」那种形状，
#: 它要求调用点所在函数的文本里出现那枚路径字面——否则登记表说的端点可以凭空换掉。
@dataclass(frozen=True)
class _BodySite:
    function: str
    method: str
    path: str
    anchor: str | None = None


_BODY_SITES: Final = (
    _BodySite("createKb", "POST", "/v1/knowledge-bases"),
    _BodySite("updateKb", "PUT", "/v1/knowledge-bases/{kb_id}"),
    _BodySite("grantShape", "POST", "/v1/documents/{document_id}/acl"),
    _BodySite("respondMisc", "POST", "/v1/auth/login", anchor="path === '/v1/auth/login'"),
)

#: 有请求体而替身**不判形状**的端点，逐枚带理由。判据七三向拍它：后端删掉一枚体端点 → 红；
#: 新加一枚而无人接 → 红（那正是「少一道判定」长出来的形状）。
_BODY_UNCOVERED: Final[Mapping[tuple[str, str], str]] = {
    ("POST", "/v1/departments"): "名册写端替身零覆盖（DEV 没有建部门的入口）",
    ("POST", "/v1/users"): "名册写端替身零覆盖，建号只走 `make bootstrap`",
    ("PUT", "/v1/users/{user_id}"): "名册改写整条通路在册未做",
    (
        "PUT",
        "/v1/users/{user_id}/departments",
    ): "本仓**唯一**交回裸 `body` 的形状，替身零覆盖；由 backend_shapes.py 拍",
    ("POST", "/v1/search"): "DEV 的检索走问答流式那一支，这枚裸检索端点没有界面入口",
}

#: 替身不走 `bodyShape` 而另有形状的两处：流式（自成一张表）与 multipart（表单不是 JSON）。
_SPECIAL_BODIES: Final = (("POST", "/v1/chat/stream"), ("POST", "/v1/documents"))
