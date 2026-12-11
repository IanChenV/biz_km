"""`docs/api.md` 与实际注册的路由、依赖图、错误码、响应字段必须同源。

文档的门禁价值不在「有没有写文档」，而在「改了代码不改文档会不会被发现」。十一条断言各挡一种
静默形状：漏写端点或写了不存在的端点（调用方打不到 / 照着打拿 404）、身份标注写反（把要 401 的
端点说成公开）、新增错误码不进表（调用方按不存在的码分支）、表里的 HTTP 抄上一行（413 写成 422
在通用 4xx 分支里看不出文档说过别的）、响应字段改名而文档留旧名（照着解析拿 `None`）、
把主体集合写进 `whoami`（交付一个枚举接口）。

判据有两类，各自避开一种具体的假绿：**路由与字段**取自运行时对象（`app.routes` 的递归叶子、
`route.dependant` 的依赖树、端点真返回的键集），不是从源码文本里 grep——后者会把 docstring
里的说明也算成路由；**错误码**反过来必须走 AST 而不是 `AppError.__subclasses__()`，因为未被
import 的错误类根本不在 `__subclasses__` 里，那个集合的大小随测试选择变化（见
`_declared_errors`）。两处共同的红线是 `test_workers_claim.py` 那条老教训：**按结构数，
不按子串数**。
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from starlette.routing import Route
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则建不出表
from kb.api.identity import ID_MAX_CHARS, get_actor
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.core.errors import error_envelope
from kb.db.base import Base
from kb.main import create_app
from kb.services.agent.context import REQUEST_ID_MAX_CHARS

#: 文档落点。路径写在测试里而不是 CLI 参数：换位置是一次显式动作。
DOC_PATH = Path(__file__).resolve().parents[1] / "docs" / "api.md"

#: 错误码的唯一声明地。与 `test_app.py` 的 `_SRC_ROOT` 同一个根，所以「新增模块」自动在范围内。
_SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "kb"

#: `### GET /v1/whoami` —— 方法大写 + 绝对路径，整行独占。
#: 只捕获**整行**（方法 + 空格 + 路径）：键与文档标题逐字相等，所以文档里改一个字就红。
#: 曾经多套了一层路径分组，键变成「GET /v1/whoami /v1/whoami」，端点侧几条断言全在
#: KeyError 上红——键与标题不逐字相等，这条门禁就从核对变成噪声。
_HEADING = re.compile(r"\A### ([A-Z]+ /[^\s`]*)\s*\Z")

#: 无对应异常类、由 `register_error_handlers` 的兜底分支产出的两个码（`errors.py:102-110`）。
_HANDLER_ONLY_CODES = frozenset({"http_error", "internal_error"})


def _doc() -> str:
    assert DOC_PATH.is_file(), f"API 文档不见了：{DOC_PATH}"
    return DOC_PATH.read_text(encoding="utf-8")


def _split_sections(text: str) -> dict[str, str]:
    """按 `###` 切正文。上一节在遇到**任意**更高级标题时结束，所以不会把下一章吃进来。"""
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        if line.startswith("### "):
            match = _HEADING.match(line)
            assert match, f"端点小节标题不合门禁格式（应为 `### 方法 /路径`）：{line!r}"
            current = sections.setdefault(match.group(1), [])
        elif line.startswith("#"):
            current = None
        elif current is not None:
            current.append(line)
    return {name: "\n".join(body) for name, body in sections.items()}


def _prose(text: str, heading: str) -> str:
    """取某个 `##` 章节的正文（到下一个 `#` 为止）。"""
    lines = text.splitlines()
    try:
        start = lines.index(heading)
    except ValueError:
        pytest.fail(f"文档缺少章节 {heading!r}")
    for stop in range(start + 1, len(lines)):
        if lines[stop].startswith("#"):
            return "\n".join(lines[start + 1 : stop])
    return "\n".join(lines[start + 1 :])


@dataclass(frozen=True, slots=True)
class _Live:
    """一个真跑起来的应用：文件库 SQLite（不是 `sqlite://` 内存库）。

    必须是文件库——`def` 端点由 starlette 丢进线程池执行，而内存 SQLite 每条连接是一个独立空库，
    跨线程读不到刚 seed 的行，`whoami` 会 403「用户不存在」，测的就不是文档了。
    """

    app: FastAPI
    client: TestClient
    tenant_id: int
    user_id: int


@pytest.fixture
def live(tmp_path: Path, index_probe: Callable[..., str]) -> Iterator[_Live]:
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'apidocs.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as session:
        tenant = f.make_tenant(session, "acme")
        user = f.make_user(session, tenant, "alice")
        session.commit()
        # id 在 Session 外还要可读，所以在关闭之前取出来（不是靠 expire_on_commit=False）
        tenant_id, user_id = int(tenant.id), int(user.id)

    # 开身份：文档门禁要真跑到 200，`disabled` 下三个端点里只有一个可达
    app = create_app(
        Settings(_env_file=None, identity_source="trusted_headers"),
        session_factory=factory,
        index_probe=index_probe,
    )
    try:
        yield _Live(app=app, client=TestClient(app), tenant_id=tenant_id, user_id=user_id)
    finally:
        engine.dispose()


def _leaf_api_routes(app: FastAPI) -> list[APIRoute]:
    """递归收全部 `APIRoute`。

    本版 FastAPI（0.165）的 `include_router` **不扁平化**：`app.routes` 末尾是一个
    `_IncludedRouter`，真路由挂在它的 `original_router.routes` 里（可能再嵌套一层）。
    只扫顶层会一个业务端点都收不到，端点侧那几条断言就全变成「文档与空集合比对」的假绿。
    """

    def walk(routes: Iterable[object]) -> list[APIRoute]:
        found: list[APIRoute] = []
        for route in routes:
            inner = getattr(getattr(route, "original_router", None), "routes", None)
            if isinstance(route, APIRoute):
                found.append(route)
            if inner:
                found.extend(walk(inner))
        return found

    return walk(app.routes)


def _route_key(route: APIRoute) -> str:
    """`方法 路径`——文档小节的键。

    先挡 `methods` 可能为 None（starlette 的类型如此），再断**恰好一个**：一个 `APIRoute`
    挂多个方法时这里红，而不是 `sorted()[0]` 静默取到字母序第一个、文档只写了其中一个。
    """
    methods = sorted(route.methods or ())
    assert len(methods) == 1, f"{route.path} 的方法集不是恰好一个：{methods}"
    return f"{methods[0]} {route.path}"


def _needs_identity(route: APIRoute) -> bool:
    """依赖树里有没有 `kb.api.identity.get_actor`。**按函数对象判，不按名字判**：
    接缝的唯一入口就是那个 callable，日后改名或包一层都会让这里红（而不是悄悄把
    一个要身份的端点标成公开）。
    """

    def walk(dependant: object) -> bool:
        # 不写 `# type: ignore`：`getattr` 回来的是 `Any`，加了反而是冗余告警
        for sub in getattr(dependant, "dependencies", ()):
            if sub.call is get_actor or walk(sub):
                return True
        return False

    return walk(route.dependant)


def _documented_endpoints(text: str) -> dict[str, str]:
    return _split_sections(text)


def _documented_identity(section: str) -> bool:
    lines = [line for line in section.splitlines() if line.startswith("- 身份：")]
    assert len(lines) == 1, f"该节要恰好一行 `- 身份：需要/不需要`，实得 {lines}"
    if lines[0].startswith("- 身份：需要"):
        return True
    assert lines[0].startswith("- 身份：不需要"), f"身份标注写成了别的：{lines[0]!r}"
    return False


def _documented_table_keys(section: str, anchor: str, header: str) -> set[str]:
    """取「<anchor>」之后紧挨着的那张表的第一列（去掉反引号）。

    只认锚点，所以同一节里的其它表（`checks` 取值表、「可能的失败」状态码表）不会被混进来。
    认不出的形状一律红：锚点不见了、表是空的、第一列没包反引号——三种都是「门禁看着在、
    实际比的是空集合」的入口。
    """
    lines = section.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == anchor)
    except StopIteration:
        pytest.fail(f"该节没有 {anchor} 清单，门禁无法核对响应形状")

    fields: set[str] = set()
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if not stripped:
            # 锚点与表格之间允许一个空行（Markdown 表格前留白是本文的既有排版）
            continue
        if not stripped.startswith("|"):
            break
        first = stripped.strip("|").split("|")[0].strip()
        if first == header or set(first) <= {"-", ":"}:
            continue
        assert first.startswith("`") and first.endswith("`"), (
            f"字段名没有按门禁用反引号包起来：{first!r}"
        )
        fields.add(first.strip("`"))
    assert fields, f"该节 {anchor} 之后的表是空的（或锚点后没有紧跟一张表）"
    return fields


def _documented_data_fields(section: str) -> set[str]:
    """取「`data` 字段：」之后紧挨着的那张表的第一列。"""
    return _documented_table_keys(section, "`data` 字段：", "字段")


# ------------------------------------------------------------- 路由集与文档集


def test_every_registered_endpoint_is_documented_and_no_doc_is_orphaned(live: _Live) -> None:
    """双向对拍：漏写与多余都红。

    只查「每个端点都有文档」会留下更坏的一侧——删掉端点而小节还在，调用方照着打然后拿到
    404，而文档看起来是完整的。
    """
    actual = {_route_key(route) for route in _leaf_api_routes(live.app)}
    assert actual, "一个端点都没收到，门禁在跟空集合比"

    documented = set(_documented_endpoints(_doc()))

    assert documented == actual, (
        f"文档多出（已不存在的端点）：{sorted(documented - actual)}；"
        f"文档缺少（新登记的端点）：{sorted(actual - documented)}"
    )


def test_the_documented_endpoints_are_ordered_by_path(live: _Live) -> None:
    """小节顺序 = 路径字典序。纯排版约束，但它让「漏写」在 diff 里只出现一处。"""
    documented = list(_documented_endpoints(_doc()))

    assert documented == sorted(documented, key=lambda entry: entry.split(" ", 1)[1])


def test_fastapi_own_doc_routes_are_still_the_autogenerated_ones(live: _Live) -> None:
    """顶层非 `APIRoute` 的路由必须逐字等于 FastAPI 自带那四条。

    上一条按类型过滤，因此「用一个裸 starlette `Route` 登记业务端点」会**逃出**文档门禁。
    这里按 `(路径, endpoint 限定名, 方法集)` 与一个裸 `FastAPI()` 对拍：多一条即红，
    把 `/docs` 换成自己的处理函数也红（限定名不同）。「本轮不做 OpenAPI 收敛」这句话
    因此是核对过的事实，不是假设。
    """

    def signature(app: FastAPI) -> set[tuple[str, str, tuple[str, ...]]]:
        return {
            (route.path, route.endpoint.__qualname__, tuple(sorted(route.methods or ())))
            for route in app.routes
            if isinstance(route, Route) and not isinstance(route, APIRoute)
        }

    assert signature(live.app) == signature(FastAPI())


# ------------------------------------------------- 身份标注 vs 真依赖图


def test_the_identity_marking_matches_the_real_dependency_graph(live: _Live) -> None:
    """`- 身份：需要/不需要` 必须与端点是否依赖 `get_actor` 一致。

    这是本文最要紧的一栏：标错等于把一个默认 401 的端点说成公开接口。判据取依赖树而不是
    「文档里提到 x-user-id」——后者对新增端点永远是盲的。
    """
    sections = _documented_endpoints(_doc())

    seen: dict[str, bool] = {}
    for route in _leaf_api_routes(live.app):
        key = _route_key(route)
        seen[key] = _documented_identity(sections[key]) == _needs_identity(route)

    wrong = sorted(key for key, ok in seen.items() if not ok)
    assert seen and not wrong, f"身份标注与实际依赖不符的端点：{wrong}"


def test_the_documented_failure_shapes_are_what_the_app_actually_does(live: _Live) -> None:
    """文档给 `/v1/whoami` 记的三种失败，逐条真打一遍，且 403 的说法不可枚举。

    为什么这条住在文档门禁而不是 `test_api_identity.py`：那边钉的是「接缝的行为」，
    这里钉的是「文档的行为描述」——包括那句最容易被改错的「403 的四种下场逐字相同」。
    有人给「跨租户」补一句更具体的提示，接缝的行为用例可能照旧绿（它断的是状态码分布），
    而 `user_id` 的可枚举性已经被拆掉了，本文也还在撒谎。
    """
    headers = {"x-tenant-id": str(live.tenant_id)}

    # 缺 `x-user-id` → 401，且信封里 `data` 是 null
    missing = live.client.get("/v1/whoami", headers=headers)
    assert (missing.status_code, missing.json()["error"]["code"]) == (401, "unauthorized")
    assert missing.json()["data"] is None

    # 形状错 → 422，且**不回显提交值**（文档承诺「不回显」）
    shaped = live.client.get("/v1/whoami", headers={**headers, "x-user-id": "alice123"})
    assert (shaped.status_code, shaped.json()["error"]["code"]) == (422, "validation_failed")
    assert "alice123" not in shaped.text

    # 「此人不存在」与「此人属于另一租户」必须**逐字同句**
    absent = live.client.get("/v1/whoami", headers={**headers, "x-user-id": "999999"})
    cross = live.client.get("/v1/whoami", headers={"x-tenant-id": "999999", "x-user-id": "1"})
    assert (absent.status_code, cross.status_code) == (403, 403)
    assert absent.json()["error"] == cross.json()["error"], "403 的说法分叉了，user id 变成可枚举"


# ------------------------------------------------------- 错误码表覆盖全部类


@dataclass(frozen=True, slots=True)
class _DeclaredError:
    """一个 `code` 字面量的出处：类名、生效的 HTTP 状态、所在模块。"""

    cls: str
    status: int
    module: str


def _declared_errors() -> dict[str, _DeclaredError]:
    """AST 扫 `src/kb`，收每个类体里字面声明的 `code`，并沿基类链补齐 `http_status`。

    **为什么不用 `AppError.__subclasses__()`**（这是本轮炸出来的结论，不是风格偏好）：
    本机实测（2026-12-11）本文件的 import 图里只有 **15** 个码，AST 侧是 **33** 个——
    差的 18 个错误类因所在模块没被 import 而压根不在 `__subclasses__` 里。按类对象枚举的门禁
    对「新增在一个还没人 import 的模块里的错误类」恰好是盲的——而那正是它最该红的一次，
    且**盲区大小随测试选择变化**，
    连「跑出来几个」都不稳定。与 `test_app.py` 数 `JSONResponse(...)` 同一口径：
    按 AST 数，不按 import 图数。

    状态沿链补齐是因为半数子类不写 `http_status`（`ModelCallError` 继承 `UpstreamError`
    的 502、`LeaseLostError` 继承 `JobStateError` 的 409）——响应里的数是生效值，
    文档抄的也必须是生效值，否则表里的 409 与真下发的 502 分叉而没人会去数继承。
    """
    # 键是 (模块, 类名)——仓内有重名的非错误类（`Verdict` / `_State` / `Outcome`），
    # 只按类名解析基类会把继承链接到别人的类上
    declared: dict[tuple[str, str], tuple[int | None, str]] = {}
    bases: dict[tuple[str, str], str] = {}
    rows: dict[str, tuple[str, int | None, str]] = {}

    for path in sorted(_SRC_ROOT.rglob("*.py")):
        module = ".".join(path.relative_to(_SRC_ROOT.parent).with_suffix("").parts)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ClassDef):
                continue
            status: int | None = None
            code: object = None
            for stmt in node.body:
                # `http_status: int = 400` 这种带注解的写法在 `AppError` 上是**唯一**形状，
                # 只认 ast.Assign 会漏掉基类自己，于是继承链到头仍判不出默认状态
                name: str | None = None
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    name, value = stmt.target.id, stmt.value
                elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                    target = stmt.targets[0]
                    name = target.id if isinstance(target, ast.Name) else None
                    value = stmt.value
                else:
                    continue
                if name not in {"http_status", "code"} or not isinstance(value, ast.Constant):
                    continue
                if name == "http_status" and isinstance(value.value, int):
                    status = value.value
                elif name == "code":
                    code = value.value
            key = (module, node.name)
            declared[key] = (status if isinstance(status, int) else None, module)
            if node.bases:
                bases[key] = ast.unparse(node.bases[0])
            if isinstance(code, str):
                rows[code] = (node.name, status if isinstance(status, int) else None, module)

    def resolve_base(name: str, here: str) -> tuple[str, str] | None:
        same_module = (here, name)
        if same_module in declared:
            return same_module
        candidates = [key for key in declared if key[1] == name]
        assert len(candidates) <= 1, f"基类名 {name!r} 在多个模块重名，无法判定继承哪个"
        return candidates[0] if candidates else None

    def effective_status(key: tuple[str, str], chain: tuple[str, ...] = ()) -> int:
        own = declared[key][0]
        if own is not None:
            return own
        base = bases.get(key)
        assert base is not None, f"继承链 {chain} 到头仍没有 http_status"
        nxt = resolve_base(base, key[0])
        assert nxt is not None, f"基类 {base} 不在 src/kb 内，生效状态无法判定（链 {chain}）"
        return effective_status(nxt, (*chain, base))

    return {
        code: _DeclaredError(cls=name, module=module, status=effective_status((module, name)))
        for code, (name, _own, module) in rows.items()
    }


def _error_tables() -> str:
    """两张码表拼在一起核对：本文把「今天可达」与「已定义但尚未对外」分节写。"""
    return _prose(_doc(), "## 错误码") + "\n" + _prose(_doc(), "## 已定义但尚未对外的错误码")


def test_the_error_tables_covers_every_declared_code() -> None:
    """每个声明出来的 `code` 都要在两张表之一里有一行，且表里不得列代码产不出的码。

    新增一个错误类而表里没它，调用方拿到一个文档里没有的码，只能按「未知错误」处理——
    与压根没有这个码时的行为逐字相同，所以漏写永远不会被投诉发现。
    """
    tables = _error_tables()
    reachable = set(_declared_errors()) | _HANDLER_ONLY_CODES

    missing = sorted(code for code in reachable if f"`{code}`" not in tables)
    assert not missing, f"错误码表缺少：{missing}"

    listed = set(re.findall(r"^\| `([a-z_]+)` \|", tables, flags=re.MULTILINE))
    assert listed <= reachable, f"表里列了代码产不出的码：{sorted(listed - reachable)}"


def test_the_documented_status_and_class_match_the_declaration() -> None:
    """表里的 HTTP 数与类名必须与代码声明一致。

    只核对「码在不在表里」会留下一个更容易犯的错：抄一行现成的改改名字，HTTP 列留着上一行的数。
    `413` 写成 `422` 在调用方那边是「按 4xx 通用分支处理」，看不出文档说过别的。
    """
    declared = _declared_errors()
    rows = re.findall(
        r"^\| `([a-z_]+)` \| (\d{3}) \| `([A-Za-z]+(?:Error|Exception)?)` \|",
        _error_tables(),
        flags=re.MULTILINE,
    )
    checked = {code for code, _, _ in rows}

    for code, status, cls in rows:
        if code in _HANDLER_ONLY_CODES:
            continue
        assert code in declared, f"表里的 {code} 在代码里没有声明"
        spec = declared[code]
        assert int(status) == spec.status, f"{code} 文档写 {status}，代码生效的是 {spec.status}"
        assert cls == spec.cls, f"{code} 文档写 {cls}，声明它的是 {spec.cls}"

    unverified = sorted(set(declared) - checked)
    assert not unverified, f"这些码在表里但没有可核对的 HTTP/类名列：{unverified}"


# --------------------------------------------- 响应字段 vs 端点真返回的键集


def _live_data_fields(live: _Live, method: str, path: str, *, identity: bool) -> set[str]:
    headers = (
        {"x-tenant-id": str(live.tenant_id), "x-user-id": str(live.user_id)} if identity else {}
    )
    response = live.client.request(method, path, headers=headers)
    assert response.status_code == 200, f"{method} {path} 没跑成功：{response.status_code}"
    body = response.json()
    assert body["success"] is True
    return set(body["data"])


def test_the_documented_response_fields_are_the_real_ones(live: _Live) -> None:
    """三个端点各发一发真请求，文档的 `data` 字段清单必须逐字等于返回的键集。

    字段改名或加字段而文档不动，调用方按旧名解析拿到 `None`——那是最省的一种错法，
    因为「少了一个字段」与「这个端点从来没这个字段」在响应上完全同形。
    """
    sections = _documented_endpoints(_doc())
    expected = {
        "GET /healthz": _live_data_fields(live, "GET", "/healthz", identity=False),
        "GET /readyz": _live_data_fields(live, "GET", "/readyz", identity=False),
        "GET /v1/whoami": _live_data_fields(live, "GET", "/v1/whoami", identity=True),
    }

    for key, fields in expected.items():
        assert _documented_data_fields(sections[key]) == fields, f"{key} 的响应字段表与实际不符"


def test_the_documented_readiness_checks_are_the_real_ones(live: _Live) -> None:
    """`checks` 那张取值表必须逐键等于端点真回的那一组。

    本文末尾承诺过这条绑定，而它此前**并不存在**：`_documented_data_fields` 只取 `data` 的
    顶层字段（`{status, checks}`），于是给 readiness 加一项依赖、文档不加一行，两道门禁都不红。
    P6 第一轮 ⑤ 加的 `milvus` 正是那个形状，所以趁它还在眼前把承诺做实。
    """
    section = _documented_endpoints(_doc())["GET /readyz"]
    documented = _documented_table_keys(section, "`checks` 的取值：", "键")

    response = live.client.get("/readyz")
    assert response.status_code == 200, response.text
    actual = set(response.json()["data"]["checks"])

    assert documented == actual, (
        f"/readyz 的 `checks` 取值表与实际不符：文档 {documented} / 实际 {actual}"
    )


#: 长得像「主体集合本身」而非「主体规模」的字段名。`ref_count` 与之差一个后缀，判据要分得开。
_LEAKY_FIELDS = frozenset({"refs", "principals", "dept_ids", "label_ids", "dept_names"})
_LEAKY_SUFFIXES = ("_ids", "_refs", "_names")


def _looks_like_a_principal_set(fields: set[str]) -> list[str]:
    return sorted(
        name for name in fields if name in _LEAKY_FIELDS or name.endswith(_LEAKY_SUFFIXES)
    )


def test_whoami_records_only_the_counts(live: _Live) -> None:
    """`whoami` 的字段集里只能有计数，两侧（文档表 + 真响应）一起过同一个判据。

    为什么不再 grep 正文：上一版是「把解释句排除掉再找 `refs`」，而本文在解释「为什么不吐主体
    串」时必须提到 `refs`——**正确的文档被判红**；反过来真在字段表里加一列 `refs`，挡不挡得住
    取决于写的人记不记得把排除串写对。靠排除串维持的断言两侧都是错的，所以改成对**字段集合**
    做结构判定：解释句随便写，表里多一列必红。
    """
    documented = _documented_data_fields(_documented_endpoints(_doc())["GET /v1/whoami"])
    actual = _live_data_fields(live, "GET", "/v1/whoami", identity=True)

    for fields, origin in ((documented, "文档的字段表"), (actual, "端点的响应")):
        leaky = _looks_like_a_principal_set(fields)
        assert not leaky, f"{origin}里出现了主体集合而非计数：{leaky}"

    # 正对照：负断言只有在「计数确实在场」时才断的是收口，而不是字段表整个空了
    assert {"ref_count", "dept_count", "label_count"} <= documented


# ------------------------------------------------------------ 信封形状


def test_the_envelope_examples_are_shapes_the_code_produces() -> None:
    """文档里每个 ```json 块的顶层键集，必须是代码真会产出的那三种之一。

    成功形状取自端点实际返回（`{success, data}`），失败两种取自 `error_envelope` 本身
    （带 / 不带 `meta`）——不在测试里抄第二份键清单，否则文档与门禁会一起漂。
    """
    allowed = {
        frozenset({"success", "data"}),
        frozenset(json.loads(bytes(error_envelope("c", "m", 400).body))),
        frozenset(json.loads(bytes(error_envelope("c", "m", 400, meta={}).body))),
    }
    section = _prose(_doc(), "## 统一响应信封")
    blocks = re.findall(r"```json\n(.*?)```", section, flags=re.DOTALL)
    assert blocks, "统一响应信封一节没有示例"

    shapes = {frozenset(json.loads(block)) for block in blocks}
    assert shapes <= allowed, f"文档展示了代码产不出的信封：{[sorted(s) for s in shapes - allowed]}"
    assert shapes == allowed, "三种信封形状没在文档里全展示出来"


# ------------------------------------------------------- 数值上限取自源码


def test_the_documented_length_limits_come_from_their_real_constants() -> None:
    """两处 64 是**两个不同的常量**，各按各的源核对。

    `x-request-id` 的上限是 `services/agent/context.py` 的 `REQUEST_ID_MAX_CHARS`（= 列宽），
    身份头的上限是 `api/identity.py` 的 `ID_MAX_CHARS`（= 形状闸）。今天数值相同，
    改一个不动另一个是完全可能的——只 grep「64」会让文档在其中一个改走后仍然绿。
    """
    text = _doc()

    assert f"长度 ≤ {REQUEST_ID_MAX_CHARS}" in _prose(text, "## 关联 id：`x-request-id`")
    assert f"长度 ≤ {ID_MAX_CHARS}" in _prose(text, "## 身份来源：`IDENTITY_SOURCE`")
