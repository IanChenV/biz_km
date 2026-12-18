"""同源单进程的前端托管：`StaticFiles` + SPA fallback。

装配契约记录在 `docs/api.md`，口径住在 `.claude/rules/http-entry.md`「静态挂载与 SPA fallback」
一节；界面侧的通路在 `frontend/`（消费哪些端点写在各文件头注释里）。

**这一面今天没有任何既有闸看守**：路由树形状类的断言（`tests/test_app.py`、
`tests/test_api_docs.py`）本来是把「非 APIRoute 的顶层增量」当成违规来挡的，而本模块恰好是唯一
合法的增量。所以看守它的锚只能是新写的 `tests/test_static.py`，下面每一条口径都对应一发锚。

三条不是风格偏好的判定：

1. **opt-in，默认不挂**。`web_dist=None` 读作「这一项关掉」——这是 `create_app` 七个缝之外
   第一个「None ≠ 真默认实现」的缝。理由：静态面没有「真默认实现」可言，而「测试世界恒无
   静态面」是下面全部确定性的地基（`tests/conftest.py` 的 `client` 夹具裸调 `create_app()` 并
   吃进程级 `Settings`，若这一项跟着 `.env` 走，谁本地 build 过前端，5958 通测试看到的路由树
   就变了）。
2. **404 要三分而不是一律回 shell**。保留首段（`/v1`、`/healthz`、`/docs` 那一族）必须原样
   重抛 `HTTPException`，让 app 级 handler 出**统一信封**；带扩展名的资源也必须重抛——把
   `index.html` 喂给一个要 `.js` 的请求，浏览器会报 MIME 错并把这个坏响应缓存下来。
   只有「真深链」才回 shell。
3. **缓存头首轮就钉**。`/assets/` 是 Vite 的内容哈希名，可以 `immutable` 一年；
   `index.html` 与所有 fallback 必须 `no-cache`——它被启发式缓存的下场是「发版了但用户还是
   旧页面」，那是这一族最经典的静默事故。
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Final

from fastapi import FastAPI
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

#: 挂载点。挂在根是为了让 API 前缀**由路由序**而不是由路径归属决定（见 `mount_web` 的挂载时机）。
#: 传出去的是 `/`，登记出来的那一枚 `Mount.path` 是**空串**——starlette 的 `BaseRoute.__init__`
#: 会 `rstrip("/")`。按字面值断这一格会红在一件不存在的事上，所以 `tests/test_static.py`
#: 断的是「挂载点在最后 + `/` 真回 shell」，不是这个常量的回显值。
WEB_MOUNT_PATH: Final[str] = "/"
#: 装配期唯一读一次的旋钮名。刻意不进 `Settings`，理由见 `resolve_web_dist`。
WEB_DIST_ENV: Final[str] = "KB_WEB_DIST"
#: Vite 产物里带内容哈希的那一目录名，缓存策略按它分档。
ASSET_DIR: Final[str] = "assets"
#: 深链回 shell 时响应名的固定值；`frontend/vite.config.ts` 的入口名与它一致。
INDEX_FILENAME: Final[str] = "index.html"

_CACHE_IMMUTABLE: Final[str] = "public, max-age=31536000, immutable"
_CACHE_NEVER: Final[str] = "no-cache"


def _route_paths(routes: Iterable[object]) -> Iterator[str]:
    """递归吐出路由树上所有**带路径**的节点，含被嵌套的那一批。

    这一层不是防御性写法，是 fastapi 0.165.2 的现量：`include_router` **不扁平化**——
    `app.routes` 里业务端点那一族只有**一枚** `_IncludedRouter`（它是 `BaseRoute` 而非 `Route`，
    没有 `path` 属性），真路由挂在它的 `original_router.routes` 里。按 `app.routes` 直读的结果
    本机量到只剩 `{docs, openapi.json, redoc}`，于是 `/v1/...` 与 `/healthz/...` 全都不在保留集里，
    症状是「API 未命中回一屏 HTML」——正是本函数要消掉的那一种静默。同款递归在
    `tests/test_api_docs.py` 的 `_leaf_api_routes` 已经存在，两份各自为本模块服务，不合并
    （src 不得 import tests，而测试侧那份还要认 `APIRoute` 与本模块无关的字段）。
    """
    for route in routes:
        path = getattr(route, "path", None)
        if isinstance(path, str):
            yield path
        inner = getattr(getattr(route, "original_router", None), "routes", None)
        if inner is not None:
            yield from _route_paths(inner)


def reserved_first_segments(app: FastAPI) -> frozenset[str]:
    """从**已注册的路由树**现算保留首段，不手抄第二份清单。

    手抄一份 `/v1 /healthz /readyz /docs …` 的那一刻起，「新加一枚根级端点忘进清单」就是静默的：
    端点存在、路由表对，但浏览器直接访问它会被 fallback 成 HTML，只有「用地址栏打开」这条路坏。

    必须在挂载**之前**调用（本模块自己的 Mount 挂在根，摘掉尾斜杠后没有分段，集合虽不被污染，
    但「先算再挂」这件事本身是可读的时序，见 `mount_web`）。
    """
    segments: set[str] = set()
    for path in _route_paths(app.routes):
        for part in path.split("/"):
            if part:
                segments.add(part)
                break
    return frozenset(segments)


class SpaStaticFiles(StaticFiles):
    """404 三分的静态目录。

    `html=True` 顶替不了这一发：它做的是「把目录路径翻成 `index.html`、找不到再翻 `404.html`」，
    不会把未知深链回落到应用外壳，所以 SPA history 模式必须自写子类。
    """

    def __init__(self, *, directory: Path, reserved: frozenset[str]) -> None:
        super().__init__(directory=str(directory), html=False, check_dir=True)
        self._reserved = reserved
        self._index_path = directory / INDEX_FILENAME

    def _index_response(self) -> Response:
        """回缓存的 shell。

        缺 `index.html` 时**重抛 404** 而不是装配期就炸：dist 半套在场（构建中断）要让后端照常
        起得来，把坏形状暴露成一个红响应而不是一句启动失败。

        每请求现读而不缓存字节：同一进程里重建前端产物后，深链要立刻拿到新的 shell。把字节钉在
        内存里，就把「发版了但用户还是旧页面」从缓存头那一族搬进了这一格。代价是一次几 KB 的同步
        读落在事件循环上，量级远小于它服务的这一次页面导航。
        """
        try:
            body = self._index_path.read_bytes()
        except OSError:
            raise StarletteHTTPException(status_code=404) from None
        return Response(
            content=body,
            media_type="text/html",
            headers={"cache-control": _CACHE_NEVER},
        )

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404:
                # 405 原样上抛：Mount 吃全部方法，「静态面只认 GET/HEAD」正是要如实留下的形状。
                raise
            relative = _relative(path)
            return self._miss(relative)
        relative = _relative(path)
        response.headers["cache-control"] = (
            _CACHE_IMMUTABLE if _is_asset(relative) else _CACHE_NEVER
        )
        return response

    def _miss(self, relative: str) -> Response:
        first, _, rest = relative.partition("/")
        if first in self._reserved:
            # 原样重抛，交给 `core/errors.py` 的 handler 出信封。
            # **不手拼 JSONResponse**：信封构造点全仓唯一（`tests/test_app.py` 按 AST 数它），
            # 而且这里根本不需要拼——404 的信封形状与 API 面完全同构。
            raise StarletteHTTPException(status_code=404)
        if first == ASSET_DIR or "." in rest or "." in first:
            # `assets/` 那一族永远是构建产物而不是前端路由，落空就是落空。
            # 带扩展名的资源同理：回 HTML 会让浏览器按 JS/CSS 解析一段 HTML，报错停在
            # 「MIME 类型不匹配」，而真正的成因（文件没了 / 发版换了哈希）被盖住。
            raise StarletteHTTPException(status_code=404)
        return self._index_response()


def _relative(path: str) -> str:
    """把 starlette 交给 `get_response` 的那一串归一成「相对 dist 的路径」。

    两个形状都是现量，不是防御性写法：
    - `get_path` 走的是 `os.path.normpath(os.path.join(*route_path.split('/')))`，所以结果
      **不带前导斜杠**（`/assets/app.js` → `assets/app.js`）。
    - 根路径 `/` 变成**一个点**（`normpath('')` 就是 `'.'`），不是空串。判错这一发的症状是
      「首页 404 而深链正常」——正好是被人看到的第一格。
    """
    if path in (".", "", "/"):
        return ""
    return path[2:] if path.startswith("./") else path


def _is_asset(relative: str) -> bool:
    return relative.split("/", 1)[0] == ASSET_DIR


def mount_web(app: FastAPI, dist: Path) -> Path:
    """把 `dist` 挂到应用上，返回实际挂载的目录。

    **调用时机在 `app.include_router(api_router)` 之后**：Starlette 按注册序匹配，
    这是「静态面不抢 API」的唯一原因——没有任何机制能事后修正一条排在 `/v1/...` 前面的 `/`。
    `tests/test_static.py` 因此钉的是「Mount 排在所有 APIRoute 之后」这一条序，而不是只钉数量。

    目录不在场时**装配期抛错**：`create_app` 那侧只在环境变量显式设了值时才走到这里，
    而一个显式声明的旋钮静默失效，比不开这一项危险得多（部署会以为同源托管已经生效）。
    """
    if not dist.is_dir():
        raise RuntimeError(f"前端产物目录不在场：{dist}")
    reserved = reserved_first_segments(app)
    app.mount(WEB_MOUNT_PATH, SpaStaticFiles(directory=dist, reserved=reserved), name="web")
    return dist


def resolve_web_dist(env_value: str | None) -> Path | None:
    """`KB_WEB_DIST` 的读法：未设（或空白）→ `None`，即不挂。

    刻意**不**做成 `Settings` 字段：那会让 `tests/conftest.py` 吃进程级 `.env` 的那条路改变路由树
    形状，还要连带 `make env-example`、`tests/test_env_example.py` 与 compose 必填闸三处。
    环境变量路线下，测试进程不 export 就恒干净。

    代价要连着读：谁在跑测试的那个进程里 export 了它，模块级 `app` 就会跟着挂——这是
    「显式声明就照办」的另一半，不是漏挡。
    """
    if env_value is None or env_value.strip() == "":
        return None
    return Path(env_value)


def web_dist_from_env() -> Path | None:
    """装配点（`kb.main` 的模块级 `app`）用的那一读。全仓只在这一处读这个环境变量。"""
    return resolve_web_dist(os.environ.get(WEB_DIST_ENV))


__all__ = [
    "ASSET_DIR",
    "INDEX_FILENAME",
    "WEB_DIST_ENV",
    "WEB_MOUNT_PATH",
    "SpaStaticFiles",
    "mount_web",
    "reserved_first_segments",
    "resolve_web_dist",
    "web_dist_from_env",
]
