"""格 50 那枚闸的**判定**：七族问题生成器 + 一次算全体的驱动。

读侧与登记表在 `stub_verdict_support.py`，用例在 `tests/test_frontend_stub_verdicts.py`。
每族返回 `(_Kind, 说明)` 列表；驱动一次算完全体（`_DEFAULT_RESULTS` 记忆化，24 发用例共用），
再由 `_of_kind` 分诊——**`scan` 折进每一档**，所以「读者本身坏了」不会被读成干净。
件名刻意不带 `test_` 前缀，pytest 不收它。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from stub_verdict_support import (
    _ALLOWED_TEMPLATES,
    _BODY_SITES,
    _BODY_UNCOVERED,
    _COMPOSED_LOC_FILES,
    _INT64_CEILING,
    _NO_TABLE,
    _PATH_PARAMS,
    _QUERY_TABLES,
    _SPECIAL_BODIES,
    _VIEWS,
    _body_schema,
    _BodySite,
    _dev_sources,
    _enum_map,
    _field_schema,
    _int_map,
    _IntEntry,
    _Kind,
    _number,
    _path_ints,
    _PathParam,
    _query_ints,
    _query_tables,
    _resolve,
    _ShapeError,
    _spec,
    _strip_comments,
    _TableUse,
    _View,
    _view_sources,
)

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
