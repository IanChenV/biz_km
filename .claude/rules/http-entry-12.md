---
paths:
  - "src/kb/api/chat.py"
  - "src/kb/api/stream.py"
  - "src/kb/api/storage.py"
  - "tests/test_api_docs.py"
  - "tests/test_api_search_server.py"
---
# http-entry · 第 12 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **`strict=True` 与可空写法都是承重的**，不是风格：pydantic v2 宽松模式把 `[true]` 静默变成
  `[1]`，于是 `ask.py:_positive_ids` 那道专门挡 bool 的闸**在 HTTP 边上来不及拦**（拿到时已是 1）。
  可空必须写 `Annotated[int | None, Body(...)]`，写成 `Annotated[int, Body(...)] | None` 是坏形状
  （FastAPI 0.165 实测：`top_k: 0` 不报 422 而是 200 且值为 `None`——**约束随联合类型一起失效**，
  越界请求被读成「没传」，正是这一族最怕的下场）。列表**元素**标 `Field`、顶层标 `Body` 同理：
  顶层标 `Field` 会被推断成 query 参数，同一个字段在两个位置都能传而 OpenAPI 只描述一处。
- **缺凭据不翻译成业务码**：`require_dashscope_key()` 抛裸 `RuntimeError` → 500 `internal_error`
  （原文只进日志）。与 `api/storage.py` 的 `ObjectStoreConfig` 空凭据抛 `ValueError` 同形：
  「部署没配好」不是客户端能分支的条件，给它专属码会让看板把它归进业务失败率（规矩 21）。
- **带 teardown 的模块级夹具必须是生成器**（`tests/test_api_search_server.py::world`，
  2026-12-13 首跑炸出来的）：写成 `return World(...)` + `try/finally`，`finally` 在 `return`
  求值时就跑完，等于夹具建立当刻就把自己的租户删了。症状**不是**「夹具报错」而是每条用例 403
  「用户不存在或不属于当前租户」——那句话与身份层的文案逐字相同，于是 report 是绿的、看起来像
  权限层坏了。首次 6 failed / 1 passed 就是这么红的。
- **`POST /v1/search` 的可达码集里，「空结果」不是其中一个**（2026-12-14 步 S 补这段，逐行的 HTTP
  与文案以 `docs/api.md` 为准，这里只留会被改错的判定点）。召回为空是 **200 + `chunks: []`**，
  `retrieval_unavailable`（502）只在 dense 与 BM25 **两路都没回来**时产——把空折进 502 就让
  「这个库里没内容」与「索引挂了」共用一个信号，而前者的处置人是后台导入、后者是运维。
  `retrieval_config_error`（500，档位与集合维度对不上）判点**在烧 embedding 之前**，所以它必然早于
  任何上游往返（上面 `resolve_profile` 那条）；`index_shape_error`（500）是索引返回值的形状漂移，
  两支都**不重试不降级**——降级会把「我们的解析假设错了」洗成「上游慢」。401 / 403 / 422 沿用身份层
  与 pydantic 层，本端点不自建权限码。三枚 5xx 是从「已定义但尚未对外」表**搬**进可达表的
  （删一行补一行），两表不得共用一个码由 `tests/test_api_docs.py` 那条对拍兜着。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/http-entry.md`「步 O 的真栈读数（tests/test_api_search_server.py）」一节（2026-12-20 外迁）。
**这条不是主张撤销可见性等价**（规矩 13），也不是主张并发：本轮未主张的是两个请求的**命中序逐位
相同**（只 report，不 assert）、`snippet` 截断本身（`chunk_max_tokens=48` 下够不到 240 字符，
用例断的是「未截」而不是「截断可用」）、答案质量、`dept_admin`。错误码两表的搬行见 `docs/api.md`。
### 问答流式端点（P6 第三轮 步 P：`api/{chat,stream}.py` + `services/qanswer/`）

零迁移、零新依赖、一个新注入位（`create_app(chat=…)`，第七格；步 O 那句「没有第四个 `chat`」到此失效，
理由原本是「在这里开一个没人读的注入位等于让签名先于链路承诺能力」——今天它有了读者）。
补的是三条从 P4/P5 挂着的债：`answer()` 的第一个生产调用方、
`qa_session` / `qa_message` 的第一个 ORM 写者、`ANSWER` / `CITATION_DROP` / `MODEL_CALL` 的第一次真发射。
四件「只在端点才知道」的事（session 归属、首字前的失败形状、落账时点、断流之后落不落）的完整推理在
`api/chat.py` 的模块 docstring 与 `api/stream.py` 的五帧分工里，这里只留跨层的那一面。
