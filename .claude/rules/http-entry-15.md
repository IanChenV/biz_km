---
paths:
  - "tests/test_app.py"
  - "src/kb/api/acl.py"
  - "src/kb/api/chat.py"
  - "src/kb/core/db_sync.py"
  - "src/kb/core/logging.py"
  - "src/kb/services/acl/grants.py"
  - "tests/test_api_chat_server.py"
  - "src/kb/tools/probe_first_token.py"
  - "src/kb/services/qanswer/records.py"
---
# http-entry · 第 15 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **门禁对 SSE 的四条实测形状**（写错就是静默跳过，不是红）：
  1. `TestClient` 没有 `stream=` 关键字，且它的传输层在 portal 跑完后**一次性交整个响应体**——
     逐行 `iter_lines()` 读到的「第一个 delta 在第几秒」**不是 TTFB**。这条限制本身没变，变的是
     「有没有别的量具」：2026-12-14 步 X 落了 `src/kb/tools/probe_first_token.py`（真起 uvicorn +
     `curl -N`，三态退码各拿到真读数），首字节 / meta 帧 / 首个带正文 delta 三个时刻**已有数字**，
     读数与「首字节不能按 INSERT 次数归因」那条否证在 `rules/model-access.md`。
     `test_api_chat_server.py` 仍只 report 整段墙钟——**门禁不测时延**（会漂），量时延的是探针。
  2. 生产形状（未捕获异常 → 500 信封而不是 traceback）只在 `TestClient(app, raise_server_exceptions=False)`
     上量得到，默认值 `True` 会把异常抛回测试里（沿用 `tests/test_app.py` 的取舍）。
  3. `_live_data_fields` 的流式分支按 `\n\n` 拆帧、只取 `event: done` 的 `data` 键集，并断**恰好一帧**
     ——不数帧数的话，后一帧会静默覆盖前一帧，字段表对拍就变成了比最后一份副本。
  4. 文档里的 SSE 帧示例**只能放端点小节**：`_prose(..., "## 统一响应信封")` 只扫那一节的 ```json 块，
     放进信封节会让「三种形状都展示全了」那条断言拿帧当信封。
- **SQLAlchemy 2.1 删了 `is_false()`**（本机实测：`ColumnOperators` 上已无此名），过滤关闭的会话要写
  `QaSession.is_closed.is_(False)`。同族的还有「`Session` 无 close 类事件也无 `__del__`」那条既有事实。
- **`question=" "`（纯空白）过得了 `min_length=1`**，于是白烧一次召回加一次生成。**收进未收口项**，
  与 `/v1/search` 的 `query` 同形同因（`api/chat.py` 明写本轮未挡）。真要收，判据应落在
  `MAX_QUERY_CHARS` 那一侧的公共校验，而不是在两个端点各 `.strip()` 一遍（两个真值来源）。
- **观测四格第一次有生产绑定**（`services/qanswer/records.py:build_sink_callbacks`：
  `MODEL_CALL` / `ANSWER` / `CITATION_DROP` / `EMBED_BATCH`）。这销掉的是 `rules/generation.md` 末尾
  「`DropReason` 分布既不到响应也不到日志」那笔——它现在到日志。负断言「正文不落日志」的牙齿来自
  `core/logging.py:LOG_JSON_RENDERER = JSONRenderer(ensure_ascii=False)`（中文原样落盘）：换成默认
  渲染器时 `\uXXXX` 让同一条子串判定恒不命中，那条断言就退化成装饰。`answer` 事件的键集在真上游上是
  15 个且**不含 `content`**（2026-12-13 `tests/test_api_chat_server.py`）。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/http-entry.md`「步 P 的真栈读数（一次性隔离栈 kbstepp，2026-12-13）」一节（2026-12-20 外迁）。
- **本轮不主张的（范围，不是遗漏）**：并发族——同一会话两个请求撞父行锁、断流后线程仍落账（用户裁决
  整族排除，属下一轮）；答案质量（只断 `[1]` 在场、正文非空、引用可回溯，不断那句话对不对）；
  `stream_aborted` 与降级链的真触发（需上游断流，没量到就不编造条件）；`feedback` 表仍零写者；
  撤销可见性与 Lite 等价（规矩 13）；TTFB（见上面量具限制第 1 条；**2026-12-14 步 X 已由
  `kb.tools.probe_first_token` 量到，步 P 那一通仍只有整段墙钟**）。
### 授权写端（P6 第三轮 步 Q：`api/acl.py`）

零迁移、零新依赖、零新配置、**零新提交点**（那一步交付时 `tests/test_app.py::_COMMIT_QUOTA` 仍是
`{core/db_sync.py: 1, api/chat.py: 1}` 两格，之后两次加键都不在这一族通路上——步 P 开的那条例外
**没有**第三处；`api/acl.py` 与
`services/acl/grants.py` 全程只 flush，`begin_nested()` 是 savepoint 不是提交）。
三枚端点把 `acl_grant` 从「有表有形零写者」接到 HTTP 面：
`GET|POST /v1/documents/{document_id}/acl`、`DELETE /v1/documents/{document_id}/acl/{grant_id}`。
服务层口径（角色闸放行集、`result` 的含义、脏 `principal_type` 的两侧方向、可复算 `batch`、
savepoint 在两种引擎上的差）canonical 在 `.claude/rules/acl.md` 的「文档授权的写侧」，
本节只留只在 HTTP 面成立的五件。
- **成功体是裸 dict `{success, data}`，不经 `error_envelope`**——与 `documents.py` / `search.py`
  同一形状，规矩 20 那句「构造点全仓唯一」指的是**失败体**。这条不是复述而是防一个具体改法：
  有人为了「统一」会把成功路径也塞进 envelope 构造函数，那会让 `data` 外面多一层且
  `tests/test_app.py` 那条按 AST 数 `JSONResponse(...)` 的闸看不见（它数的是响应构造，不是 dict 返回）。
- **GET 也在角色闸后面**，且这是全仓唯一一处正面回答「谁能看这篇文档」。`whoami` 不回主体串、
  `/v1/search` 不外发 `principals`（上面步 O 那条口径），如果这枚列表端点谁都能调，那两处的克制
  **一起作废**——拿到 `grants` 数组就等于拿到主体串清单。所以 `data.grants` 是管理员视图，
  不是成员自查视图。
