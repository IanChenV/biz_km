r"""前端替身**抄的那一份判定形状**与后端声明逐端点对拍（P8 第三轮 格 49）。

`tests/test_frontend_stub_limits.py`（格 46）钉的是「抄来的**数字**等于后端」，它自己登记了两格
抓不到的东西：**「谁用哪个区间」漂了**（表里漏一枚坐标、给错端点、把 `ge=0` 抄成 1）与
**「少一道判定」**（替身压根没判那一格）。这两族的共同点是**没有数字可拍**——它们坏在成员关系上，
不坏在数值上。本格把这两族立成闸：真值取 `create_app().openapi()`，替身那一侧读
`frontend/src/dev/` 的源码文本。七条判据：

1. **查询坐标表 ↔ `paths[].parameters[]`**：表名序列等于后端整数 query 参数的**声明序**
   （序是承重的：一次坏两枚时真服务端按声明序全部交回），且逐枚拍 `min` / `max` / `fallback`。
2. **表的三向成员**：`queryParams.ts` 里导出的 `*_PARAMS` ↔ 本闸登记表 ↔ `dev/*.ts` 里
   `readInts(...)` 实际用到的那张表，三个方向都红；另拍每支调用点所在文件里有该端点的**路径锚**。
3. **路由覆盖名单**：后端带整数 query 参数的路由集合 == 已覆盖与未覆盖两名单之并，三向。后端新加
   一枚整数参数而无人接 → 红（那正是「少一道判定」长出来的形状）。
4. **路径坐标登记表**：后端带整数 path 参数的 (方法, 路径, 参数名) 全集逐枚点名，并标出替身
   那支 handler 的锚。**这一族替身结构性不判**（handler 按 `(\d+)` 认路径，非数字那段连
   handler 都进不去，于是交 `null` 放行到真 fetch，而后端 422 `path.kb_id`）——登记而不是修，
   实测对照在 `docs/progress/tools/stub-verdicts/backend_shapes.py` 的「路径坐标非数字」那格。
5. **`problemEntry` 的第一实参**必须带 loc 前缀（`query.` / `path.` / `body`），模板形只许
   名单里那几种；不带字面量的调用点（`problemEntry(field, …)`）只许出现在名单点名的那一处。
   这条拍的是「**字段名对不对得上后端按键**」，而 `field` 是**被按键查的**不是被读的：
   名字差一枚前缀，页面那段提示在生产上永远不出现而 DEV 全绿（2026-12-24 量到两枚死键表）。
6. **界面的两种键表**：提到 `problems` 的 `.vue` 逐枚点名；**字面键表**里每一枚引号键必须是 loc
   全名且属于该端点**真能交回**的那几枚 loc（后端改了字段名 → 死键 → 红），**分组累加器**
   （`t[problem.field] = bucket`，没有字面键）另拍一条：它的读侧那枚表达式必须带 loc 前缀。
   两族分开登记是因为**它们抄的东西不同**——键表抄的是字段名（会漂），累加器抄的是读写口径。
7. **体字段表 ↔ `components.schemas`**：每个 `bodyShape(` 调用点按 (方法, 路径) 对拍字段**序**、
   `required` ⇔ 无 `hasDefault`、`minLength`/`maxLength`、可空 ⇔ `anyOf` 含 `null`、枚举值集
   （经 `$ref` 解析）；流式那一族另拍 `empty` / `scalar` 两张表与 multipart 那一支的字面集合。

**真值源为什么是 openapi 而不是 `src/` 的模块属性**（格 46 那枚闸读的是后者）：这一格要拍的东西
恰好在投影上而不在符号上——「哪枚端点有哪几枚参数」「体里哪几格必填」「这一枚可不可空」都是
`Annotated[..., Query(...)]` / `Body(...)` 的投影，从模块对象读要自己重推一遍 pydantic 的规则。
openapi 是**同一些声明**的另一个视图，且 0.05s 建得出（无需库、无需凭据）。代价也点名：它是
**投影**，所以读不出 pydantic 的 `strict`（`principal_id` 拒布尔与数字串那一档在 JSON Schema 里
无痕）与 `pattern` 的服务层那半边——那两档由两份手工量具跑真请求覆盖。

**读 openapi 会踩的三枚坑，都在本闸里被显式处理**（写歪任何一枚都会静默少拍一半）：

1. **游标的下界是 `exclusiveMinimum: 0` 而不是 `minimum: 1`**——后端写的是 `Query(gt=0)`。
   只读 `minimum` 会把七张表的下界全读成「没有下界」。
2. **int64 上界在 `components.schemas` 里序列化成浮点** `9.223372036854776e+18`，即
   `BIGINT_SIGNED_MAX + 1`；`parameters[]` 那一侧是精确整数。所以**体那一族不拍上界**
   （拍就等于把「比后端严一格」写成断言），下界仍拍。
3. **可选标量是 `anyOf[{…}, {type: null}]`**，直接 `schema["type"] == "integer"` 会把每一枚
   可空参数与可空体字段都筛掉——恰好是这七张表里游标与 `description` 那一族。

刻意不做与射程边界（登记而不是修）：

- **本闸不执行替身**。它读源码文本 + openapi，证的是「抄下来的形状等于后端声明」，
  不证「那些分支真能被走到」「一次坏两枚时真交回两条」。后半边住在两份**手工档**里成对跑：
  `docs/progress/tools/stub-verdicts/backend_shapes.py`（后端那一头，挂真 `create_app()`）与
  `stub_verdicts.mjs`（替身那一头，真调 `devSeam.respond(...)`）。两枚都不在 `make test` 也不在
  CI（本轮未接 vitest），坏了不会有人被通知——这是**没有常载体闸**那一格的收窄，不是消除。
- **`reason` 那一格本闸一格都不拍**：两侧的理由不同族（替身查询档是自造短码、体档是手抄的
  pydantic 整句），而页面不许按它分支。拍它等于给一条刻意不同形的口径立闸。
- ** `/v1/ops/metrics` 的 `window_hours` 零覆盖**（判据三点名）：替身没有那支 handler，
  页面也没有那一面；补齐与 `dev/` 的其余零覆盖名单一起在册，见
  `docs/handoff/2026-12-22-在册未收口项.md`「替身与后端的判定形状差」一节。
- **名册写端与 `PUT /v1/users/{user_id}/departments` 的体零覆盖**（判据七的未覆盖名单）：
  后者是本仓**唯一**交回裸 `body`（不带第二段）的端点，那一档的形状由 `backend_shapes.py` 拍。
- 登录那一格的 `tenant` 判定排最后（判据七只拍形状）：**替身不看租户是谁**，那一格在册的演宽
  要先把租户装进替身世界，属「身份世界」而不是「判定形状」。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

import pytest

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


# --------------------------------------------------------------------------
# 七条判据
# --------------------------------------------------------------------------


def _query_problems(
    spec: Mapping[str, Any],
    tables: Mapping[str, tuple[_IntEntry, ...]],
    uses: Sequence[_TableUse] = _QUERY_TABLES,
) -> list[tuple[_Kind, str]]:
    problems: list[tuple[_Kind, str]] = []
    for use in uses:
        entries = tables.get(use.symbol)
        if entries is None:
            problems.append(("roster", f"登记表点名的坐标表在盘上读不到：{use.symbol}"))
            continue
        for method, path in use.routes:
            actual = _query_ints(spec["paths"][path][method.lower()])
            labels = f"{method} {path} ← {use.symbol}"
            got = tuple(row[0] for row in actual)
            want = tuple(entry.name for entry in entries)
            if got != want:
                problems.append(
                    (
                        "query",
                        f"{labels} 的坐标集不同形：后端声明序 {list(got)}，表里 {list(want)}"
                        "（序也是断言：一次坏两枚时后端按声明序全部交回）",
                    )
                )
                continue
            for entry, (name, low, high, default) in zip(entries, actual, strict=True):
                cell = f"{labels} 的 `{name}`"
                if entry.low != low:
                    problems.append(("query", f"{cell} 下界抄的是 {entry.low}，后端是 {low}"))
                if entry.high is None:
                    if high != _INT64_CEILING:
                        problems.append(
                            (
                                "query",
                                f"{cell} 省略了 `max`（=「后端没有上界」），而后端的上界是 {high}",
                            )
                        )
                elif entry.high != high:
                    problems.append(("query", f"{cell} 上界抄的是 {entry.high}，后端是 {high}"))
                if (entry.fallback is None) != (default is None):
                    problems.append(
                        (
                            "query",
                            f"{cell} 的缺省档不同形：表里 fallback={entry.fallback}，"
                            f"后端 default={default}（省略 fallback 就是「缺席不过滤」，"
                            "而后端那一格必须有默认值才配得上必填）",
                        )
                    )
                elif entry.fallback is not None and entry.fallback != default:
                    problems.append(
                        ("query", f"{cell} 的缺省值抄的是 {entry.fallback}，后端是 {default}")
                    )
    return problems


def _roster_problems(
    dev: Mapping[str, str],
    tables: Mapping[str, tuple[_IntEntry, ...]],
    uses: Sequence[_TableUse] = _QUERY_TABLES,
) -> list[tuple[_Kind, str]]:
    """判据二：表名单三向 + 调用点的路径锚。"""
    problems: list[tuple[_Kind, str]] = []
    registered = {use.symbol for use in uses}
    on_disk = set(tables)
    if not on_disk:
        problems.append(("scan", "一枚 *_PARAMS 表都没读到——是扫描坏了，不是替身干净"))
    for extra in sorted(on_disk - registered):
        problems.append(("roster", f"queryParams.ts 新写了一张坐标表而未登记：{extra}"))
    for absent in sorted(registered - on_disk):
        problems.append(
            ("roster", f"登记表点名而盘上没有的坐标表：{absent}（改名或删除要同批改表）")
        )

    used: dict[str, list[str]] = {}
    for rel, text in dev.items():
        code = _strip_comments(text)
        for match in re.finditer(r"readInts\([^;]*?,\s*(?P<t>[A-Z][A-Z_]*_PARAMS)\s*\)", code):
            used.setdefault(match.group("t"), []).append(rel)
    for extra in sorted(set(used) - registered):
        problems.append(("roster", f"有坐标表被 readInts 用了而未登记：{extra}"))
    for absent in sorted(registered - set(used)):
        problems.append(("roster", f"登记了而没有任何调用点用到：{absent}（要么接上，要么删表）"))
    for symbol, files in sorted(used.items()):
        if len(files) > 1:
            problems.append(
                (
                    "roster",
                    f"{symbol} 被 {len(files)} 份文件用：{files}"
                    "——一张表服务一枚端点，共用要显式登记",
                )
            )
    for use in uses:
        if use.symbol not in used:
            continue
        rel, literal = use.anchor
        body = _strip_comments(dev.get(rel, ""))
        if literal not in body:
            problems.append(
                (
                    "roster",
                    f"{use.symbol} 的调用点锚不在 {rel} 里读到 `{literal}`"
                    "——这张表现在配的是别的端点",
                )
            )
    return problems


def _coverage_problems(
    spec: Mapping[str, Any],
    uses: Sequence[_TableUse] = _QUERY_TABLES,
    no_table: Mapping[tuple[str, str], str] = _NO_TABLE,
) -> list[tuple[_Kind, str]]:
    """判据三：后端带整数 query 参数的路由全集 == 已覆盖与未覆盖两名单之并。"""
    covered = {route for use in uses for route in use.routes}
    actual: set[tuple[str, str]] = set()
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            if _query_ints(op):
                actual.add((method.upper(), path))
    problems: list[tuple[_Kind, str]] = []
    for route in sorted(actual - covered - set(no_table)):
        problems.append(
            (
                "coverage",
                f"后端 {route[0]} {route[1]} 有整数 query 参数而替身无人认领"
                "——要么补表，要么带理由登记",
            )
        )
    for route in sorted(set(no_table) - actual):
        problems.append(
            ("coverage", f"未覆盖名单里那枚路由后端已经没有整数坐标了：{route}——豁免要跟着死")
        )
    for route in sorted(covered & set(no_table)):
        problems.append(("coverage", f"同一枚路由既登记为已覆盖又登记为未覆盖：{route}"))
    for route, reason in no_table.items():
        if not reason.strip():
            problems.append(("coverage", f"未覆盖名单里 {route} 没有理由"))
    for route in sorted(covered):
        if route not in actual:
            problems.append(
                (
                    "coverage",
                    f"登记表说 {route[0]} {route[1]} 用了一张坐标表，"
                    "而后端那一格已无整数参数——该撤这条登记",
                )
            )
    return problems


def _path_problems(
    spec: Mapping[str, Any],
    dev: Mapping[str, str],
    rows: Sequence[_PathParam] = _PATH_PARAMS,
) -> list[tuple[_Kind, str]]:
    """判据四：整数路径坐标的名单三向（含「替身靠哪段字面认它」）。"""
    actual = _path_ints(spec)
    registered = {(row.method, row.path, row.name) for row in rows}
    problems: list[tuple[_Kind, str]] = []
    for extra in sorted(actual - registered):
        problems.append(
            (
                "path",
                f"后端新增一枚整数路径坐标而未登记：{extra[0]} {extra[1]} 的 `{extra[2]}`"
                "——这一族替身按 `(\\d+)` 认路径，非数字那一段根本不进 handler"
                "（在册形状差，要显式记账）",
            )
        )
    for absent in sorted(registered - actual):
        problems.append(("path", f"路径坐标登记表里那枚后端已不再声明整数的格子：{absent}"))
    for row in rows:
        if row.anchor is None:
            continue
        rel, literal = row.anchor
        if literal not in _strip_comments(dev.get(rel, "")):
            problems.append(
                (
                    "path",
                    f"{row.method} {row.path} 的 `{row.name}` 说由 {rel} 的 `{literal}` 认，"
                    "而那段字面不在盘上",
                )
            )
    return problems


_ENTRY_CALL_RE = re.compile(r"problemEntry\(\s*(?P<q>['\"`])(?P<v>.*?)(?P=q)\s*,")
_NAMED_CALL_RE = re.compile(r"problemEntry\(\s*(?P<v>[A-Za-z_$][\w$]*)\s*,")


def _loc_problems(dev: Mapping[str, str]) -> list[tuple[_Kind, str]]:
    """判据五：每一枚 `problemEntry` 的 field 都带 loc 前缀，且模板形在名单里。"""
    problems: list[tuple[_Kind, str]] = []
    literals = 0
    composed: set[str] = set()
    for rel, text in sorted(dev.items()):
        code = _strip_comments(text)
        for match in _ENTRY_CALL_RE.finditer(code):
            value = match.group("v")
            literals += 1
            if value.startswith("${") or "${" in value:
                if value not in _ALLOWED_TEMPLATES:
                    problems.append(("loc", f"{rel} 写了模板 field `{value}`——不在名单里"))
                continue
            if not (
                value.startswith("query.") or value.startswith("path.") or value.startswith("body")
            ):
                problems.append(
                    (
                        "loc",
                        f"{rel} 写了 field `{value}`——后端交的是 loc 串"
                        "（`query.` / `path.` / `body`），裸名是死键",
                    )
                )
        if _NAMED_CALL_RE.search(code):
            composed.add(rel)
    for rel in sorted(composed - set(_COMPOSED_LOC_FILES)):
        problems.append(
            (
                "loc",
                f"{rel} 把 field 拼成了变量再交进去——只许在名单点名的 bodyShape 那一处"
                "（拼开的名字本闸读不到）",
            )
        )
    if literals < _LOC_FLOOR:
        problems.append(
            (
                "loc",
                f"只读到 {literals} 枚字面 field，低于下限 {_LOC_FLOOR}"
                "——是剥注释或 glob 坏了，不是替身干净",
            )
        )
    return problems


#: 现场量到的字面 field 下限。拆文件会让它变多而不会变少，跌破即「扫描坏了」。
_LOC_FLOOR: Final = 20


def _loc_universe(spec: Mapping[str, Any], routes: Sequence[tuple[str, str]]) -> set[str]:
    """一枚端点**真能交回**的全部 loc 串（体字段 + query 参数 + path 参数 + 裸 body 那一档）。"""
    names: set[str] = set()
    for method, path in routes:
        op = spec["paths"][path][method.lower()]
        for param in op.get("parameters", []):
            names.add(f"{param['in']}.{param['name']}")
        content = (op.get("requestBody") or {}).get("content") or {}
        media = content.get("application/json") or content.get("multipart/form-data")
        if media is not None:
            schema = _resolve(spec, media["schema"])
            names.update(f"body.{key}" for key in schema.get("properties", {}))
    return names


_VIEW_LOOKUP_RE = re.compile(r"(?P<t>[A-Za-z_$][\w$]*)\[\s*(?P<var>[A-Za-z_$][\w$]*)\.field\s*\]")


def _view_problems(
    spec: Mapping[str, Any],
    views: Mapping[str, str],
    registered: Sequence[_View] = _VIEWS,
) -> list[tuple[_Kind, str]]:
    """判据六：提到 problems 的界面逐枚点名，两种键表各拍各的那一档。"""
    universe = {rel for rel, text in views.items() if "problems" in text}
    named = {view.path for view in registered}
    problems: list[tuple[_Kind, str]] = []
    if len(universe) < 3:
        problems.append(
            ("view", f"只读到 {len(universe)} 份提到 problems 的 .vue，低于下限 3——扫描坏了")
        )
    for extra in sorted(universe - named):
        problems.append(
            ("view", f"新提到 problems 的界面未登记：{extra}——它有没有按字段名建键表要人判一次")
        )
    for absent in sorted(named - universe):
        problems.append(("view", f"登记表点名而不再提到 problems 的界面：{absent}"))
    for view in registered:
        text = views.get(view.path)
        if text is None:
            problems.append(("view", f"登记的界面不在盘上：{view.path}"))
            continue
        looked = {match.group("t") for match in _VIEW_LOOKUP_RE.finditer(text)}
        for extra in sorted(looked - set(view.table) - set(view.accumulators)):
            problems.append(
                ("view", f"{view.path} 里出现未登记的按 field 查表：`{extra}[problem.field]`")
            )
        for absent in sorted(set(view.table) - looked):
            problems.append(
                ("view", f"{view.path} 的字面键表 `{absent}` 不再按 problem.field 查——登记要跟着撤")
            )
        for accumulator in view.accumulators:
            if accumulator not in looked:
                problems.append(
                    (
                        "view",
                        f"登记的分组累加器 `{accumulator}` 在 {view.path} 里"
                        "不再按 problem.field 写——登记要跟着撤",
                    )
                )
        if view.accumulators and not view.reads:
            problems.append(
                ("view", f"{view.path} 登记为分组累加器而没有读侧锚：谁查这张表要能复跑出来")
            )
        for read in view.reads:
            bare = read.strip("`'\"")
            if not bare.startswith(("query.", "path.", "body")):
                problems.append(
                    (
                        "view",
                        f"{view.path} 的读侧键 `{read}` 没有 loc 前缀——后端交的是 loc 串，恒读空",
                    )
                )
            if read not in text:
                problems.append(
                    ("view", f"{view.path} 的读侧锚 `{read}` 不在盘上——那一行前缀被改掉了")
                )
        if not view.table:
            continue
        allowed = _loc_universe(spec, view.routes)
        for name in view.table:
            keys = _object_keys(text, name)
            if not keys:
                problems.append(("view", f"{view.path} 的键表 `{name}` 读不出引号键"))
            for key in keys:
                if not key.startswith(("query.", "path.", "body")):
                    problems.append(
                        (
                            "view",
                            f"{view.path} 的 `{name}` 键 `{key}` 没有 loc 前缀"
                            "——后端交的是 loc 串，这一键是死键",
                        )
                    )
                elif key not in allowed:
                    problems.append(
                        (
                            "view",
                            f"{view.path} 的 `{name}` 键 `{key}` 不在该端点能交回的 loc 全集里"
                            "——死键",
                        )
                    )
    return problems


def _object_keys(text: str, name: str) -> list[str]:
    """`const <name>: Record<…> = { 'k': v, … }` 里的引号键。"""
    head = re.search(rf"const {re.escape(name)}\s*:\s*Record<[^>]*>\s*=\s*\{{", text)
    if head is None:
        return []
    body = text[head.end() :]
    close = body.find("}")
    if close == -1:
        raise _ShapeError(f"键表 {name} 的花括号配不上")
    return re.findall(r"'([^']*)'\s*:", body[:close])


@dataclass(frozen=True)
class _Spec:
    kind: str
    has_default: bool
    allow_null: bool
    low: int | None
    high: int | None
    values: tuple[str, ...] | None


_BODY_CALL_RE = re.compile(
    r"bodyShape\(\s*[^,()]*(?:\([^()]*\))?[^,()]*,\s*\[(?P<b>.*?)\]\s*\)", re.DOTALL
)
_BODY_ENTRY_RE = re.compile(r"\[\s*'(?P<n>[a-z_]+)'\s*,\s*\{(?P<b>[^}]*)\}\s*\]")


def _body_tables(dev: Mapping[str, str]) -> dict[str, tuple[tuple[tuple[str, _Spec], ...], str]]:
    """按**所在函数名**归组的 bodyShape 字段表，连同那段函数体文本。

    函数体文本是跟着交回来的，因为判据七还要拍「这支 handler 真的服务那枚端点」——那枚路径锚
    必须落在**同一个函数**里才算数，落在同一份文件的别处只说明替身某处提过那个串。
    """
    numbers = _int_map(dev)
    enums = _enum_map()
    found: dict[str, tuple[tuple[tuple[str, _Spec], ...], str]] = {}
    for text in dev.values():
        code = _strip_comments(text)
        heads = [
            (head.start(), head.group(1))
            for head in re.finditer(r"^(?:export )?function (?P<n>[\w$]+)\(", code, re.MULTILINE)
        ]
        for match in _BODY_CALL_RE.finditer(code):
            # 调用点之前最后一个函数头就是它的主人（heads 按出现序，天然有序）。
            at = len([1 for start, _ in heads if start < match.start()]) - 1
            owner = heads[at][1] if at >= 0 else "<模块顶层>"
            owner_start = heads[at][0] if at >= 0 else 0
            owner_end = heads[at + 1][0] if at + 1 < len(heads) else len(code)
            entries: list[tuple[str, _Spec]] = []
            for entry in _BODY_ENTRY_RE.finditer(match.group("b")):
                fields = {
                    kv.group("k"): kv.group("v")
                    for kv in re.finditer(
                        r"(?P<k>kind|hasDefault|allowNull|min|max|values):\s*(?P<v>'[^']*'|[A-Za-z0-9_]+)",
                        entry.group("b"),
                    )
                }
                if "kind" not in fields:
                    msg = f"{owner} 的体字段 `{entry.group('n')}` 没写 kind"
                    raise _ShapeError(msg)
                entries.append(
                    (
                        entry.group("n"),
                        _Spec(
                            kind=fields["kind"].strip("'"),
                            has_default=fields.get("hasDefault") == "true",
                            allow_null=fields.get("allowNull") == "true",
                            low=None if "min" not in fields else _number(fields["min"], numbers),
                            high=None if "max" not in fields else _number(fields["max"], numbers),
                            values=None if "values" not in fields else enums[fields["values"]],
                        ),
                    )
                )
            if not entries:
                msg = f"{owner} 的 bodyShape 调用点读不出一枚字段"
                raise _ShapeError(msg)
            found[owner] = (tuple(entries), code[owner_start:owner_end])
    return found


def _body_problems(
    spec: Mapping[str, Any],
    dev: Mapping[str, str],
    sites: Sequence[_BodySite] = _BODY_SITES,
    uncovered: Mapping[tuple[str, str], str] = _BODY_UNCOVERED,
) -> list[tuple[_Kind, str]]:
    """判据七：替身抄的体字段表 ↔ `components.schemas`，三向含「哪些端点没人判」。"""
    problems: list[tuple[_Kind, str]] = []
    raw = _body_tables(dev)
    tables = {name: rows for name, (rows, _) in raw.items()}
    bodies = {name: body for name, (_, body) in raw.items()}
    named = {site.function for site in sites}
    for extra in sorted(set(tables) - named):
        problems.append(("body", f"新写一处 bodyShape 调用点而未登记它服务哪枚端点：{extra}"))
    for absent in sorted(named - set(tables)):
        problems.append(("body", f"登记了而盘上读不到的 bodyShape 调用点：{absent}"))

    for site in sites:
        entries = tables.get(site.function)
        if entries is None:
            continue
        text = bodies[site.function]
        if site.anchor is not None and site.anchor not in text:
            problems.append(
                (
                    "body",
                    f"{site.function} 的调用点里读不到路径锚 `{site.anchor}`"
                    "——端点归属不能只靠登记表",
                )
            )
        schema = _body_schema(spec, site.method, site.path)
        label = f"{site.method} {site.path} ← {site.function}"
        properties: Mapping[str, Any] = schema.get("properties", {})
        got = tuple(properties)
        want = tuple(name for name, _ in entries)
        if got != want:
            problems.append(
                (
                    "body",
                    f"{label} 的字段序不同形：后端签名序 {list(got)}，替身 {list(want)}"
                    "（序决定 problems 的次序）",
                )
            )
            continue
        required = set(schema.get("required", []))
        for name, cell in entries:
            field = _field_schema(spec, properties[name])
            where = f"{label} 的 `{name}`"
            expect = {"string": "string", "int": "integer", "enum": "string"}[cell.kind]
            if field["type"] != expect:
                problems.append(
                    ("body", f"{where}：替身按 `{cell.kind}` 判，后端那一格是 `{field['type']}`")
                )
            if cell.has_default == (name in required):
                problems.append(
                    (
                        "body",
                        f"{where}：hasDefault={cell.has_default} 与后端 required={name in required}"
                        " 打脸——「缺席算不算 missing」判反了",
                    )
                )
            if cell.allow_null != field["nullable"]:
                problems.append(
                    (
                        "body",
                        f"{where}：可空档不同形，替身 allowNull={cell.allow_null}，"
                        f"后端 nullable={field['nullable']}",
                    )
                )
            # 串那档的下界在 openapi 上叫 minLength，整数那档叫 minimum；
            # 整数那档后端不给 `ge` 时交回 0（不是 null），而替身不写 min 就是 None——同形。
            want_low = field["min_length"] if cell.kind == "string" else field["low"]
            if cell.kind != "string" and want_low == 0:
                want_low = None
            if cell.low != want_low:
                problems.append(
                    ("body", f"{where}：下界不同形，替身 min={cell.low}，后端那一档是 {want_low}")
                )
            if cell.kind == "string" and cell.high != field["max_length"]:
                problems.append(
                    (
                        "body",
                        f"{where}：上界抄的是 {cell.high}，后端 maxLength 是 {field['max_length']}",
                    )
                )
            if cell.kind == "enum":
                if field["enum"] is None:
                    problems.append(
                        ("body", f"{where}：替身按枚举判而后端那一格没有 enum（或 $ref 解析失败）")
                    )
                elif cell.values is None:
                    problems.append(("body", f"{where}：按枚举判却没交 values"))
                elif set(cell.values) != set(field["enum"]):
                    problems.append(
                        (
                            "body",
                            f"{where}：枚举值集分家，替身 {list(cell.values or ())}，"
                            f"后端 {field['enum']}",
                        )
                    )
            if (
                cell.kind == "int"
                and field["type"] == "integer"
                and cell.low is not None
                and field["low"] not in (None, cell.low)
            ):
                problems.append(("body", f"{where}：整数下界替身 {cell.low}，后端 {field['low']}"))

    problems.extend(_stream_problems(spec, dev))
    problems.extend(_multipart_problems(spec, dev))

    json_routes = {
        (method.upper(), path)
        for path, ops in spec["paths"].items()
        for method, op in ops.items()
        if "application/json" in ((op.get("requestBody") or {}).get("content") or {})
    }
    covered = {route for site in sites for route in [(site.method, site.path)]}
    exempt = set(_SPECIAL_BODIES)
    for route in sorted(json_routes - covered - set(uncovered) - exempt):
        problems.append(("body", f"后端新增一枚 JSON 体端点而替身不判形状：{route[0]} {route[1]}"))
    for route in sorted(set(uncovered) - json_routes):
        problems.append(
            (
                "body",
                f"体未覆盖名单里那枚端点后端已不接 JSON 体：{route[0]} {route[1]}——豁免要跟着死",
            )
        )
    for route, reason in uncovered.items():
        if not reason.strip():
            problems.append(("body", f"体未覆盖名单里 {route} 没有理由"))
    return problems


def _stream_problems(spec: Mapping[str, Any], dev: Mapping[str, str]) -> list[tuple[_Kind, str]]:
    """流式那一族：`empty` 档只算无默认值的格，`scalar` 档算全部——两档都直接来自后端 schema。"""
    text = _strip_comments(dev.get("dev/streamFixtures.ts", ""))
    if "SCALAR_BODY_PROBLEMS" not in text:
        return [("body", "dev/streamFixtures.ts 里读不到 SCALAR_BODY_PROBLEMS，流式那一族空拍了")]
    schema = _body_schema(spec, "POST", "/v1/chat/stream")
    properties: Mapping[str, Any] = schema.get("properties", {})
    required = set(schema.get("required", []))
    problems: list[tuple[_Kind, str]] = []
    for const, expected in (
        ("SCALAR_BODY_PROBLEMS", sorted(properties)),
        ("EMPTY_BODY_PROBLEMS", sorted(required)),
    ):
        block = re.search(
            rf"const {const}: readonly Problem\[\] = \[(?P<b>.*?)\];", text, re.DOTALL
        )
        if block is None:
            problems.append(("body", f"读不出 SCALAR/EMPTY 那两张表的定义：{const}"))
            continue
        names = sorted(
            {m.group(1) for m in re.finditer(r"problemEntry\('body\.([a-z_]+)'", block.group("b"))}
        )
        if names != expected:
            problems.append(
                (
                    "body",
                    f"流式 {const} 交回 {names}，而后端那一档是 {expected}"
                    f"（required={sorted(required)}）",
                )
            )
    return problems


def _multipart_problems(spec: Mapping[str, Any], dev: Mapping[str, str]) -> list[tuple[_Kind, str]]:
    """multipart 那一支不走 bodyShape，但它的 field 名同样是后端交回的 loc。"""
    schema = _body_schema(spec, "POST", "/v1/documents")
    text = _strip_comments(dev.get("dev/fixtures.ts", ""))
    names = sorted(
        {
            m.group(1)
            for m in re.finditer(r"problemEntry\('body\.([a-z_]+)'", text)
            if m.group(1) in ("file", "kb_id")
        }
    )
    expected = sorted(schema.get("properties", {}))
    if names != expected:
        return [("body", f"上传那一支判的字段是 {names}，而后端 multipart 声明的是 {expected}")]
    return []


# --------------------------------------------------------------------------
# 汇总
# --------------------------------------------------------------------------


_DEFAULT_RESULTS: list[tuple[_Kind, str]] | None = None


def _problems(
    front: Mapping[str, str] | None = None,
    views: Mapping[str, str] | None = None,
    spec: dict[str, Any] | None = None,
) -> list[tuple[_Kind, str]]:
    """七条判据一次跑完。三枚参数**任一在场就不走缓存**（牙齿用例都带变异）。

    缓存的只有「照盘上这一棵树算」那一档：输入是本进程的磁盘读 + 内存里的 openapi 投影，
    两者在一次 pytest 会话内都不变（本闸不写文件）。口径按规矩 24 写清：**这是进程内的缓存，
    换一棵树要重跑整发**，别把「同一条命令两次不同结果」当成判据不稳定——它只会因树变而变。
    """
    global _DEFAULT_RESULTS  # 只缓存无变异的那一档
    plain = front is None and views is None and spec is None
    if plain and _DEFAULT_RESULTS is not None:
        return _DEFAULT_RESULTS
    rows = _run_all(front, views, spec)
    if plain:
        _DEFAULT_RESULTS = rows
    return rows


def _run_all(
    front: Mapping[str, str] | None,
    views: Mapping[str, str] | None,
    spec: dict[str, Any] | None,
) -> list[tuple[_Kind, str]]:
    """跑七条判据；读不出形状就折成一档 `scan`（由 `_of_kind` 并回每一族）。"""
    try:
        spec = _spec() if spec is None else spec
        dev = _dev_sources(front)
        tables = _query_tables(dev)
        view_map = _view_sources(views)
        return [
            *_query_problems(spec, tables),
            *_roster_problems(dev, tables),
            *_coverage_problems(spec),
            *_path_problems(spec, dev),
            *_loc_problems(dev),
            *_view_problems(spec, view_map),
            *_body_problems(spec, dev),
        ]
    except _ShapeError as error:
        return [("scan", str(error))]


def _of_kind(kind: _Kind) -> list[str]:
    """某一族的对拍结果，**外加读法自身的失败**。

    这一句是本闸最要紧的形状：`_problems()` 把「算不出来」折成 `scan` 一档，而七条判据各看自己那一档
    ——若 `scan` 不并进每一档，那么「glob 落空 / openapi 读歪 / 符号解析不出」会让**七发同时绿**
    （「无异常」被读成「判过」，与规矩 12 那族「无异常不等于删掉了」同形）。
    """
    rows = _problems()
    if kind == "scan":
        return [row for entry, row in rows if entry == "scan"]
    return [row for entry, row in rows if entry in (kind, "scan")]


def test_the_query_coordinate_tables_match_the_backend_declarations() -> None:
    """判据一：七张表的成员、序、下界、上界、缺省档逐枚对拍 openapi。"""
    assert _of_kind("query") == []


def test_the_coordinate_table_roster_is_three_way() -> None:
    """判据二：表名 ↔ 登记表 ↔ 调用点三向，且调用点的路径锚在盘上。"""
    assert _of_kind("roster") == []


def test_every_route_with_an_integer_query_param_is_claimed() -> None:
    """判据三：后端有整数坐标而替身无人认领 → 红；认领了而后端改了 → 也红。"""
    assert _of_kind("coverage") == []


def test_the_integer_path_coordinates_are_registered() -> None:
    """判据四：整数路径坐标全集 + 替身那支 handler 的锚。"""
    assert _of_kind("path") == []


def test_every_problem_field_carries_a_loc_prefix() -> None:
    """判据五：`problemEntry` 的 field 只许 `query.` / `path.` / `body` 三档与名单里的模板。"""
    assert _of_kind("loc") == []


def test_the_problem_key_tables_use_the_names_the_backend_returns() -> None:
    """判据六：界面的键表按 loc 全名建键，且每一枚键真在该端点能交回的集合里。"""
    assert _of_kind("view") == []


def test_the_body_shape_tables_match_the_openapi_schemas() -> None:
    """判据七：体字段表 ↔ `components.schemas`（序、必填、可空、长度、枚举）+ 未覆盖名单三向。"""
    assert _of_kind("body") == []


def test_the_gate_actually_reads_both_sides() -> None:
    """下限与自照：读到东西、且 openapi 那一侧确实在说话（否则上面七条全是空拍）。"""
    assert len(_query_tables(_dev_sources())) >= len(_QUERY_TABLES)
    assert len(_path_ints(_spec())) >= 12
    assert len(_dev_sources()) >= _DEV_FILE_FLOOR
    assert _of_kind("scan") == []


# --------------------------------------------------------------------------
# 牙齿：每一条判据都要能红，否则它是装饰
# --------------------------------------------------------------------------


def _mutated(dev: Mapping[str, str], rel: str, old: str, new: str) -> dict[str, str]:
    source = dict(dev)
    if old not in source[rel]:
        pytest.fail(f"变异用例的锚点不在 {rel} 里：{old}（用例写歪了，不是判据坏了）")
    source[rel] = source[rel].replace(old, new, 1)
    return source


def test_a_lower_bound_written_as_one_where_the_backend_says_zero_is_caught() -> None:
    """判据一的牙齿：把 `after_ordinal` 的下界从 0 改成 1（替身一度就是这么写的）→ 红。"""
    dev = _mutated(
        _dev_sources(),
        "dev/queryParams.ts",
        "{ name: 'after_ordinal', min: 0",
        "{ name: 'after_ordinal', min: 1",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "query"]


def test_a_missing_query_coordinate_is_caught() -> None:
    """判据一的牙齿：从文档那张表里摘掉后端有的 `kb_id` → 红（这就是「少一道判定」）。"""
    dev = _mutated(
        _dev_sources(),
        "dev/queryParams.ts",
        "  { name: 'kb_id', min: 1, reason: 'not_a_positive_integer' },\n",
        "",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "query"]


def test_a_new_coordinate_table_without_a_registry_row_is_caught() -> None:
    """判据二的牙齿：新写一张表而不登记 → 红；同时它没有调用点，另一发也红。"""
    text = (
        _dev_sources()["dev/queryParams.ts"]
        + "\nexport const NEW_LIST_PARAMS: readonly IntSpec[] = ["
        + "\n  { name: 'page_size', min: 1, max: 100, fallback: 20, reason: 'out_of_range' },"
        + "\n];\n"
    )
    dev = {**_dev_sources(), "dev/queryParams.ts": text}
    assert [row for kind, row in _problems(front=dev) if kind == "roster"]


def test_a_renamed_coordinate_table_is_caught_not_forgotten() -> None:
    """判据二的牙齿：把登记表点名的那张表改名 → 红在**表名三向**那一族。

    预期红位置点名：它**不**红在判据一——表整个不见了就没有坐标可对拍，那种形状只会由
    「表还在而成员变了」长出来（下面两发分别钉这两档）。红在 roster 那一族即成立。
    """
    dev = _mutated(
        _dev_sources(),
        "dev/queryParams.ts",
        "export const AUDIT_LIST_PARAMS",
        "export const AUDIT_PAGE_PARAMS",
    )
    rows = [row for kind, row in _problems(front=dev) if kind == "roster"]
    assert rows and any("AUDIT_LIST_PARAMS" in row for row in rows)


def test_a_new_coordinate_on_a_covered_route_is_caught_by_the_table() -> None:
    """后端在**已有表**那枚端点上多加一枚整数坐标 → 红在判据一（表的成员与序）。"""
    spec = json.loads(json.dumps(_spec()))
    _add_int_query(spec, "/v1/qa-sessions", "owner_id")
    rows = [row for kind, row in _problems(spec=spec) if kind == "query"]
    assert rows and any("owner_id" in row for row in rows)


def test_a_new_coordinate_on_an_unclaimed_route_is_caught_by_coverage() -> None:
    """判据三的牙齿：后端在一枚**替身没有坐标表**的端点上加整数坐标 → 红在覆盖名单。

    这两发分开写是因为判据三的射程是「路由」而不是「参数」：参数级由判据一接管。合成一发
    断言会把这一层分工藏起来——而下一个人改判据三时最需要知道的就是这件事。
    """
    spec = json.loads(json.dumps(_spec()))
    _add_int_query(spec, "/v1/documents/{document_id}/acl", "grant_id")
    assert [row for kind, row in _problems(spec=spec) if kind == "coverage"]


def _add_int_query(spec: dict[str, Any], path: str, name: str) -> None:
    """给 openapi 投影（本进程内的副本）添一枚整数 query 参数，模拟后端加了道判定。"""
    spec["paths"][path]["get"]["parameters"].append(
        {
            "name": name,
            "in": "query",
            "required": False,
            "schema": {"type": "integer", "exclusiveMinimum": 0},
        }
    )


def test_a_path_coordinate_the_backend_stopped_declaring_is_caught() -> None:
    """判据四的牙齿：后端把某枚路径坐标改成串 → 登记表那行要红，不许静默空拍。"""
    spec = json.loads(json.dumps(_spec()))
    for param in spec["paths"]["/v1/jobs/{job_id}"]["get"]["parameters"]:
        param["schema"] = {"type": "string"}
    assert [row for kind, row in _problems(spec=spec) if kind == "path"]


def test_a_bare_field_name_at_a_problem_entry_is_caught() -> None:
    """判据五的牙齿：把 `path.request_id` 写成裸名（2026-12-24 那两枚死键表的前身）→ 红。"""
    dev = _mutated(
        _dev_sources(),
        "dev/auditResponses.ts",
        "problemEntry('path.request_id'",
        "problemEntry('request_id'",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "loc"]


def test_a_ui_key_written_as_a_bare_name_is_caught() -> None:
    """判据六的牙齿：`KbForm` 的键表退回裸名 → 红。这一枚就是本格抓到的原始缺陷。"""
    dev = _view_sources()
    rel = "features/kb/KbForm.vue"
    views = {**dev, rel: dev[rel].replace("'body.name': 'name'", "'name': 'name'", 1)}
    assert [row for kind, row in _problems(views=views) if kind == "view"]


def test_a_ui_key_for_a_field_the_backend_no_longer_returns_is_caught() -> None:
    """判据六的牙齿（方向相反）：后端改名而键表没跟 → 那枚键成了死键 → 红。

    两枚端点一起改：`KbForm` 的键表吃的是**建档与改写的并集**（登记表那条理由），所以只改一枚
    时另一枚仍供给 `body.name`，那**不是**漏拍而是这条射程应有的行为——先跑「只改一枚」那一发
    确认它绿，才证明「两枚一起改才红」这一发数的是并集。
    """
    spec = json.loads(json.dumps(_spec()))
    single = json.loads(json.dumps(spec))
    _rename_body_prop(single, "POST", "/v1/knowledge-bases", "name", "title")
    assert [row for kind, row in _problems(spec=single) if kind == "view"] == []
    _rename_body_prop(spec, "POST", "/v1/knowledge-bases", "name", "title")
    _rename_body_prop(spec, "PUT", "/v1/knowledge-bases/{kb_id}", "name", "title")
    rows = [row for kind, row in _problems(spec=spec) if kind == "view"]
    assert rows and any("body.name" in row for row in rows)


def _rename_body_prop(spec: dict[str, Any], method: str, path: str, old: str, new: str) -> None:
    """把一枚端点体里的字段改名（经 `$ref` 落到 components 上，**不硬钉生成出来的模型名**）。"""
    schema = _body_schema(spec, method, path)
    ref = spec["paths"][path][method.lower()]["requestBody"]["content"]["application/json"][
        "schema"
    ]["$ref"]
    props = spec["components"]["schemas"][ref.rsplit("/", 1)[-1]]["properties"]
    assert old in tuple(schema["properties"]), f"{method} {path} 的体里没有 `{old}`——用例的锚写歪了"
    props[new] = props.pop(old)


def test_dropping_a_declared_body_field_is_caught() -> None:
    """判据七的牙齿：把 `reason` 从授权那张表里摘掉（格 49 之前的形状）→ 红。"""
    dev = _mutated(
        _dev_sources(),
        "dev/fixtures.ts",
        "    ['reason', { kind: 'string', min: 1, max: GRANT_REASON_MAX }],\n",
        "",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "body"]


def test_an_allow_null_written_where_the_backend_rejects_null_is_caught() -> None:
    """判据七的牙齿：给 `reason` 加 `allowNull`（第一版就这么错过）→ 演宽 → 红。"""
    dev = _mutated(
        _dev_sources(),
        "dev/fixtures.ts",
        "['reason', { kind: 'string', min: 1,",
        "['reason', { kind: 'string', allowNull: true, min: 1,",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "body"]


def test_a_default_the_backend_does_not_declare_is_caught() -> None:
    """判据七的牙齿：给建库的 `name` 写 hasDefault（后端那格必填）→ 红。"""
    dev = _mutated(
        _dev_sources(),
        "dev/fixtures.ts",
        "['name', { kind: 'string', min: 1, max: KB_NAME_MAX }],\n    // 后两格",
        "['name', { kind: 'string', hasDefault: true, min: 1, max: KB_NAME_MAX }],\n    // 后两格",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "body"]


def test_an_enum_list_that_diverged_from_the_backend_is_caught() -> None:
    """判据七的牙齿：替身按一枚与后端分家的枚举名单判 → 红。"""
    dev = _mutated(
        _dev_sources(),
        "dev/fixtures.ts",
        "['status', { kind: 'enum', values: KB_STATUSES }]",
        "['status', { kind: 'enum', values: PRINCIPAL_TYPES }]",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "body"]


def test_a_constant_the_reader_cannot_resolve_is_an_error_not_a_skip() -> None:
    """读不出形状一律红：把上界改成 dev/ 里不存在的符号，七条判据不许静默通过。"""
    dev = _mutated(
        _dev_sources(),
        "dev/queryParams.ts",
        "max: DOCUMENTS_PAGE_SIZE_MAX",
        "max: DOCUMENTS_PAGE_SIZE_CAP",
    )
    kinds = [kind for kind, _ in _problems(front=dev) if kind == "scan"]
    assert kinds


def test_the_openapi_reader_sees_the_three_traps_it_claims() -> None:
    """判据自身的自洽性（规矩 24 那条 RED 档教训）：三枚坑必须**当场**被这套读法处理掉。

    预期红位置：这一发如果红，坏的是 `_unwrap` / `_bounds` / `_query_ints`，不是替身。
    """
    spec = _spec()
    cursor = next(
        row
        for row in _query_ints(spec["paths"]["/v1/knowledge-bases"]["get"])
        if row[0] == "after_id"
    )
    assert cursor[1] == 1, "游标的下界要从 exclusiveMinimum 换算出来"
    assert cursor[2] == _INT64_CEILING
    assert cursor[3] is None, "游标没有默认值——缺席就是不过滤"
    kb_schema = _body_schema(spec, "POST", "/v1/knowledge-bases")
    description = _field_schema(spec, kb_schema["properties"]["description"])
    assert description["nullable"] is True, "可选标量藏在 anyOf 里，直接读 type 会筛掉它"
    grant = _body_schema(spec, "POST", "/v1/documents/{document_id}/acl")
    principal_id = _field_schema(spec, grant["properties"]["principal_id"])
    assert principal_id["low"] == 1 and principal_id["type"] == "integer"
