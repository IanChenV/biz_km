---
paths:
  - "tests/test_app.py"
  - "tests/conftest.py"
  - "src/kb/api/static.py"
  - "tests/test_static.py"
  - "src/kb/core/errors.py"
  - "tests/test_api_docs.py"
  - "tests/test_env_example.py"
---
# http-entry · 第 22 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


### 静态挂载与 SPA fallback（P8 第一轮：`api/static.py` + `main.py` 的第八格）

零迁移、零新依赖、零新配置字段、**零新提交点**（`tests/test_app.py::_COMMIT_QUOTA` 一字未动，
`api/static.py` 不在表里因此配额就是 0）。补的是「同源单进程托管前端」这一格，
它是本轮唯一**没有任何既有闸看守**的通路——`tests/test_app.py` 与 `tests/test_api_docs.py`
那几族路由树形状断言本来是把「顶层非 `APIRoute` 的增量」当违规来挡的，而 `Mount` 恰好是
唯一合法的增量，且它**不是 `Route` 子类**，那些过滤器结构上看不见它。所以看守它的锚只有
`tests/test_static.py`，本节每条口径对应那一发锚。按「写错会静默出错」排序。
- **`create_app(web_dist=…)` 是八个缝里唯一「`None` ≠ 用真默认实现」的那一个**，它读作「关掉这一项」。
  这处偏离是地基而不是风格：静态面的「真默认实现」是磁盘上一份构建产物，不是一个可默认构造的客户端，
  而**「测试世界恒无静态面」必须不依赖测试进程的环境**。做成 `Settings` 字段就做不到——
  `tests/conftest.py` 的 `client` 夹具裸调 `create_app()` 并吃进程级 `get_settings()`（含 `.env`），
  于是谁本地 `npm run build` 过、`.env` 里留一行，全库测试看到的路由树就变了，
  而它的红法是一条用例突然变绿/变红且归因指向刚改的代码。环境变量路线下测试进程不 export 就恒干净。
  **代价要连读**：跑测试的那个进程若显式 export 了 `KB_WEB_DIST`，模块级 `app` 就会跟着挂——
  这是「显式声明就照办」的另一半，不是漏挡。附带躲开的三处连带：`make env-example`、
  `tests/test_env_example.py` 的凭据/字段对拍、compose 必填闸。
  判据（现量 `web_dist_from_env` 的调用式命中）：
  `grep -rn "web_dist_from_env(" src/` → **2** = 定义与 `main.py` 那一发调用
  （**按调用式扫**，裸名扫会把 `static.py` 的 `__all__` 字符串也算进去，同 `password_length_issue` 那一课）。
- **挂载时机是承重的，且今天没有任何机制能事后修正**：Starlette 按注册序匹配，
  把挂载排在 `app.include_router(api_router)` **之前**会让静态面抢下 `/v1/...`，
  症状不是报错而是「API 全部返回一屏 HTML」。锚是
  `tests/test_static.py::test_the_mount_is_the_last_top_level_route`（钉的是**序**，不只是数量）。
- **保留首段必须从路由树「递归」现算——这一格本轮真炸过一次**（P8 第一轮：实现按
  `app.routes` 直读写完后，行为面那几发锚**全绿**，因为坏的一面恰好没打在会被误判的路径上；
  补上「保留集覆盖 `/v1`」那一发才红出来）。现量事实是：
  **fastapi 0.165.2 的 `include_router` 不扁平化**——`app.routes` 顶层只有四枚 FastAPI 自带的
  `Route`（`openapi.json` / `docs` / `docs/oauth2-redirect` / `redoc`）加**一枚** `_IncludedRouter`，
  而后者是 `BaseRoute` 而非 `Route`、**没有 `path` 属性**，真路由挂在它的
  `original_router.routes` 里（还能再嵌套）。按顶层直读得到的保留集是
  `{docs, openapi.json, redoc}`，于是 `/v1/...` 与 `/healthz/...` 全都不在保留集里。
  同款递归在 `tests/test_api_docs.py` 的 `_leaf_api_routes` 早已存在——**它早就知道这件事，
  本模块是第一处按 `app.routes` 直读的地方**。两份不合并（src 不得 import tests，
  测试侧那份还要认 `APIRoute` 上与本模块无关的字段）。
  **由此得一条通用的判据纪律**：本仓凡是「按路由树数端点/数路径」的断言，直读顶层就是一发
  **空转**——两边都是空列表，永远绿。`tests/test_static.py::_leaf_paths` 与它那条
  `assert any(path.startswith("/v1/"))` 的正对照就是给这条纪律上牙的（那一发第一版正是恒绿的）。
- **两个从 starlette 交下来的形状是现量，不是防御性写法**：
  ①`BaseRoute.__init__` 对挂载路径做 `rstrip("/")`，所以 `app.mount("/", …)` 登记下来的
  `Mount.path` 是**空串**——按 `WEB_MOUNT_PATH` 的字面值断这一格会红在一件不存在的事上；
  ②`StaticFiles.get_path` 递给 `get_response` 的 path **不带前导斜杠**，且根路径是**一个点**
  （`normpath('')`），不是空串。判错②的症状恰好是「首页 404 而深链正常」，
  那是被人看到的第一格，所以 `_relative()` 的归一有独立一发锚。
  还有一条同族的旧账：`StaticFiles(html=True)` **不做深链 fallback**（它只把目录路径翻成
  `index.html`、落空再翻 `404.html`），所以 history 模式必须自写子类——别以为加一个参数就能免掉
  `SpaStaticFiles`。
- **404 三分的承重点是「不手拼响应」**：保留首段与带扩展名的资源都是**重抛**
  `StarletteHTTPException(404)`，落回 `core/errors.py` 的 handler 出统一信封。
  手拼一份 `JSONResponse(content={...})` 当下长得对，而「恰好对」正是漂移的开始
  （同 `main.py` 文件头第 2 条那段历史），且信封构造点全仓唯一是**按 AST 数**的——
  `tests/test_static.py::test_the_static_module_writes_no_envelope_and_opens_no_transaction`
  把这一格与「零提交点」一起钉住。断言的牙齿在 **content-type** 而不是状态码：
  404 两边一样，把 HTML 当 404 交出去也「看着对」。
  保留集不手抄这件事本身有锚（`test_a_newly_registered_root_route_is_reserved_without_editing_a_list`：
  先给应用加一枚根级端点再挂载）。
