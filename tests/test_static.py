"""同源静态挂载与 SPA fallback。

**静态面今天没有任何既有闸看守**（`tests/test_app.py` 与 `tests/test_api_docs.py` 那几族形状断言
结构上看不见 `Mount`），所以这一份是它唯一的锚。每条口径与 `src/kb/api/static.py` 的模块 docstring
一一对应，改名任一处都要同时动另一处。

夹具刻意**不用 `frontend/dist`**：同一句断言的语义不能取决于一个 gitignored 目录此刻在不在场。
这里一律用 `tmp_path` 造假产物。
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.routing import Mount

from kb.api.static import (
    ASSET_DIR,
    INDEX_FILENAME,
    WEB_MOUNT_PATH,
    mount_web,
    reserved_first_segments,
    resolve_web_dist,
)
from kb.core.config import Settings
from kb.main import create_app

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "kb"
_INDEX_BODY = "<!doctype html><title>shell</title><div id=app></div>"
_ASSET_BODY = "console.log(1)"
#: 落在 dist **外面**的哨兵：路径穿越一旦成立，它就会出现在响应体里。
_OUTSIDE_MARKER = "sentinel-outside-dist-DO-NOT-SERVE"


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    root = tmp_path / "dist"
    (root / ASSET_DIR).mkdir(parents=True)
    (root / INDEX_FILENAME).write_text(_INDEX_BODY, encoding="utf-8")
    (root / ASSET_DIR / "app-abc123.js").write_text(_ASSET_BODY, encoding="utf-8")
    (tmp_path / "secret.txt").write_text(_OUTSIDE_MARKER, encoding="utf-8")
    return root


def _settings() -> Settings:
    return Settings(_env_file=None)


def _mounted(dist: Path) -> TestClient:
    return TestClient(create_app(_settings(), web_dist=dist))


def _bare() -> TestClient:
    return TestClient(create_app(_settings()))


def _top_level(app: FastAPI) -> list[str]:
    return [type(route).__name__ for route in app.routes]


def _leaf_paths(app: FastAPI) -> list[str]:
    """业务端点的路径清单，**必须递归**。

    fastapi 0.165.2 的 `include_router` 不扁平化：`app.routes` 里业务那一族只有**一枚**
    `_IncludedRouter`（没有 `path`），真路由在它的 `original_router.routes` 里。本文件里凡是
    「按路由树数端点」的断言，直读顶层就是一发**空转**——两边都是空列表，永远绿。
    """
    found: list[str] = []

    def walk(routes: Iterable[object]) -> None:
        for route in routes:
            path = getattr(route, "path", None)
            if isinstance(path, str) and path:
                found.append(path)
            inner = getattr(getattr(route, "original_router", None), "routes", None)
            if inner is not None:
                walk(inner)

    walk(app.routes)
    return sorted(found)


# --- 挂载形状（钉住「opt-in」与「不抢 API」这两条地基）---


def test_the_default_world_mounts_nothing() -> None:
    """`web_dist=None` 读作「关掉这一项」，不是「用真默认实现」。

    这一发是整个文件的地基：它不在场，下面每条断言都会被测试进程自己的环境或某次本地
    `npm run build` 影响，而归因方式是「5958 通里突然红了一条」。
    """
    assert "Mount" not in _top_level(create_app(_settings()))


def test_injecting_a_dist_adds_exactly_one_mount_at_the_root(dist: Path) -> None:
    """注入后顶层恰有一枚 `Mount`，且它替的是根。

    这里**不**断 `mount.path == WEB_MOUNT_PATH`：starlette 的 `BaseRoute.__init__` 会把尾斜杠
    剥掉，登记下来的实际是空串（现量 `repr('')`）。断字面值会红在一件不存在的事上，
    「挂在根」这件事由 `test_the_shell_is_served_at_the_root…` 那一发的行为负责。
    """
    app = create_app(_settings(), web_dist=dist)
    mounts = [route for route in app.routes if isinstance(route, Mount)]

    assert len(mounts) == 1
    assert mounts[0].path == WEB_MOUNT_PATH.rstrip("/")
    assert mounts[0].name == "web"


def test_the_mount_is_the_last_top_level_route(dist: Path) -> None:
    """序即裁决。Starlette 按注册序匹配，排在 API 之前的挂载点事后修不回来。

    「排在所有 APIRoute 之后」在这一版 FastAPI 上读作「排在 `_IncludedRouter` 之后」——业务端点
    在顶层就是一枚嵌套节点（见 `_leaf_paths`）。行为那一半由
    `test_reserved_first_segments_keep_the_envelope_shape` 负责，两发不重叠。
    """
    app = create_app(_settings(), web_dist=dist)
    kinds = _top_level(app)

    assert kinds[-1] == "Mount"
    assert kinds.count("Mount") == 1
    assert "_IncludedRouter" in kinds[:-1]


def test_the_static_side_adds_no_routes(dist: Path) -> None:
    """静态面零新路由。这条同时挡「把 fallback 改成 `@app.get('/{full_path:path}')`」那种改法。

    计数必须走 `_leaf_paths`：直读 `app.routes` 时两边都是空列表，**这一发会恒绿**——
    本文件写完第一版就是这么绿的（同上面那条 `_IncludedRouter` 现量一起暴露）。
    """
    before = _leaf_paths(create_app(_settings()))
    after = _leaf_paths(create_app(_settings(), web_dist=dist))

    assert before == after
    assert any(path.startswith("/v1/") for path in before)


def test_the_reserved_set_reaches_the_nested_api_routes(dist: Path) -> None:
    """保留集**非空且覆盖三族根**：根级探针、`/v1`、文档页。

    这一发钉的是 `_route_paths` 那段递归本身。摘掉递归，集合退化成 `{docs, openapi.json, redoc}`，
    `/v1/nope` 就回一屏 HTML——红话在这里比在行为那一发上直白。
    """
    reserved = reserved_first_segments(create_app(_settings()))

    assert {"v1", "healthz", "readyz", "docs", "openapi.json"} <= reserved


# --- 正路：shell、深链、缓存头 ---


def test_the_shell_is_served_at_the_root_with_the_middleware_still_on_it(dist: Path) -> None:
    """`GET /` 回 shell，且**仍走同一份中间件**——`x-request-id` 在场就是那一件事的读数。

    星号的另一面：`static.py` 的 `_relative` 要把 starlette 交下来的「根 = 一个点」判成根，
    判错的症状恰好是这一发（首页 404 而深链正常）。
    """
    response = _mounted(dist).get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers.get("x-request-id")
    assert response.text == _INDEX_BODY


@pytest.mark.parametrize(
    "path",
    ["/login", "/chat", "/documents/42", "/documents/42/acl", "/kb", "/anything/else/deep"],
)
def test_client_side_routes_fall_back_to_the_shell(dist: Path, path: str) -> None:
    """history 模式的深链：刷新要落在同一份 shell 上，而不是一个 404。

    `/login` 在场是裁定的兑现（登录页是独立顶层路由），`/documents/42/acl` 那两发是**还没做的
    页面**——fallback 与路由是否已注册无关，这正是它必须在界面之前就成立的理由。
    """
    response = _mounted(dist).get(path)

    assert response.status_code == 200
    assert response.text == _INDEX_BODY
    assert response.headers["cache-control"] == "no-cache"


def test_hashed_assets_are_cached_immutable_and_the_shell_never_is(dist: Path) -> None:
    response = _mounted(dist).get(f"/{ASSET_DIR}/app-abc123.js")

    assert response.status_code == 200
    assert response.text == _ASSET_BODY
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_a_real_file_inside_the_dist_is_still_readable(dist: Path) -> None:
    """穿越那批负断言的正对照：`assets/` 真取得到，才说明负断言红在「越界」而不是「整面坏掉」。"""
    assert _mounted(dist).get(f"/{ASSET_DIR}/app-abc123.js").status_code == 200


# --- 404 的三分 ---


@pytest.mark.parametrize("path", ["/v1/nope", "/healthz/nope", "/v1/documents/nope/nope"])
def test_reserved_first_segments_keep_the_envelope_shape(dist: Path, path: str) -> None:
    """保留首段必须原样落回 app 级 handler。

    断言的重心在 **content-type**：状态码 404 两边一样，把 HTML 当 404 交出去也「看着对」，
    而那是把一次 API 未命中伪装成一个页面。
    """
    response = _mounted(dist).get(path)

    assert response.status_code == 404
    assert not response.headers["content-type"].startswith("text/html")
    body = response.json()
    assert body["success"] is False
    assert body["error"]["code"] == "http_error"


@pytest.mark.parametrize(
    "path",
    ["/assets/missing.js", "/assets/missing.css", "/missing.png", "/favicon.ico"],
)
def test_a_missing_asset_is_a_404_not_a_shell(dist: Path, path: str) -> None:
    """带扩展名的资源拿不到就重抛：让浏览器按 JS/CSS 解析一段 HTML，报错会停在 MIME 上，
    真正的成因（文件没了 / 发版换了哈希）被盖住。`assets/` 目录下的落空同判——那一族
    永远是构建产物，不是前端路由。
    """
    response = _mounted(dist).get(path)

    assert response.status_code == 404
    assert _OUTSIDE_MARKER not in response.text
    assert "<div id=app></div>" not in response.text


def test_a_newly_registered_root_route_is_reserved_without_editing_a_list(dist: Path) -> None:
    """保留集从**已注册路由树现算**，不手抄清单——这一发钉的就是「不抄」这件事本身。

    写法：先给应用加一枚根级端点，再挂载（顺序与 `create_app` 一致）。若清单是手抄的，
    这发会拿到 shell 而不是信封，症状只在「用地址栏打开那条路」上可见。
    """
    app = create_app(_settings())

    @app.get("/metrics-preview")
    async def _preview() -> dict[str, str]:
        return {"ok": "yes"}

    mount_web(app, dist)

    response = TestClient(app).get("/metrics-preview/nope")

    assert response.status_code == 404
    assert not response.headers["content-type"].startswith("text/html")
    assert "v1" in reserved_first_segments(create_app(_settings()))


@pytest.mark.parametrize(
    "path",
    ["/../secret.txt", "/%2e%2e/secret.txt", f"/{ASSET_DIR}/../../secret.txt", "/./../secret.txt"],
)
def test_paths_cannot_escape_the_dist(dist: Path, path: str) -> None:
    """判据是**响应体不含哨兵串**，不是状态码——403/404/200 里只有 200 才真的坏，
    而一个「200 + 壳」与「200 + 越界字节」在状态码上长得一样。
    """
    response = _mounted(dist).get(path)

    assert _OUTSIDE_MARKER not in response.text


def test_a_state_change_on_a_deep_link_is_405_not_shell(dist: Path) -> None:
    """Mount 吃全部方法，而 `StaticFiles` 自己挡 GET/HEAD 之外的一切。

    登记为**已知形状**而不是待修：同源部署里前端不会 POST 到一个非 API 路径，
    真出现 405 只可能是笔误，此时如实报「方法不对」比回一个 200 的壳可诊断。
    """
    assert _mounted(dist).post("/some/deep/link").status_code == 405


# --- 探针与文档页不被抢；半套 dist 不静默 ---


@pytest.mark.parametrize("path", ["/healthz", "/docs", "/redoc", "/openapi.json"])
def test_the_probes_and_docs_answer_the_same_with_a_dist_mounted(dist: Path, path: str) -> None:
    """`/healthz` 不探测依赖，因此可以逐字比状态码。

    `/readyz` 刻意**不在**这里：它要真探 MySQL 与 Milvus（Lite 会开 `.db` 句柄），而「根级端点
    不被抢」这件事已经由 `/healthz` 这一发同形状的证明覆盖——挂载排在最后，谁都抢不走。
    """
    assert _mounted(dist).get(path).status_code == _bare().get(path).status_code


def test_a_dist_without_an_index_page_still_assembles_and_answers_404(tmp_path: Path) -> None:
    """构建中断留下的半套产物：后端照常起得来，坏形状暴露成一个红响应而不是一句启动失败。

    这一发同时钉住「装配期只查目录在场，不查文件在场」——查文件的那一半挪到了请求期。
    """
    half = tmp_path / "half-dist"
    (half / ASSET_DIR).mkdir(parents=True)

    response = _mounted(half).get("/chat")

    assert response.status_code == 404


# --- 读法与 AST 族 ---


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_the_knob_off_shapes_all_read_as_no_static_side(raw: str | None) -> None:
    assert resolve_web_dist(raw) is None


def test_a_set_knob_reads_as_a_path_not_as_a_string() -> None:
    """设了值就返回 `Path`：`mount_web` 要 `dist.is_dir()`，把 str 漏下去会在装配期 AttributeError，
    而那句报错读起来像「配置错了」而不是「读法写错了」。相对路径原样保留（部署方给的就是相对的）。
    """
    resolved = resolve_web_dist("frontend/dist")

    assert resolved == Path("frontend/dist")
    assert isinstance(resolved, Path)


def test_a_missing_dist_is_an_assembly_error_not_a_silent_no_op(tmp_path: Path) -> None:
    """显式声明的旋钮静默失效，比不开这一项危险得多：部署会以为同源托管已经生效。"""
    with pytest.raises(RuntimeError, match="不在场"):
        mount_web(create_app(_settings()), tmp_path / "nope")


def test_the_static_module_writes_no_envelope_and_opens_no_transaction() -> None:
    """信封构造点全仓唯一（`core/errors.py`），提交点只有裁决过的那几处。

    本模块两样都不许碰：404 靠**重抛**落回 handler，静态面不产生任何提交点。
    按 AST 数而不是按子串——`static.py` 的 docstring 里成段写着这两个名字。
    """
    tree = ast.parse((_SRC_ROOT / "api" / "static.py").read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    named = {
        getattr(node.func, "id", getattr(node.func, "attr", None))
        for node in calls
        if isinstance(node.func, (ast.Name, ast.Attribute))
    }

    assert "JSONResponse" not in named
    assert "commit" not in named
    assert "error_envelope" not in named
