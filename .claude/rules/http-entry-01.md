---
paths:
  - "tests/test_app.py"
  - "src/kb/core/errors.py"
  - "src/kb/core/logging.py"
  - "tests/test_api_docs.py"
  - "src/kb/workers/runner.py"
  - "tests/test_api_acl_server.py"
  - "src/kb/core/observability.py"
  - "tests/test_storage_error_text.py"
  - "tests/test_workers_failure_text.py"
---
# http-entry · 第 01 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


# REST 入口、身份接缝与进程入口

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。
### HTTP 层约定

所有响应走统一信封 `{success, data, error{code,message}, meta?}`，构造入口是
`core/errors.py: error_envelope()`。异常到响应的映射由 `register_error_handlers` 完成：
`AppError` 子类携带 code/http_status；校验失败只回传字段路径与原因，**不回显提交值**；
未知异常统一 `internal_error`，不泄漏内部结构。就绪探针 `/readyz` 真实探测依赖，**今天是两项且
都是 critical（MySQL 与 Milvus）**，任一项失败即 `degraded` 并同时返回 **HTTP 503**——编排器只看
状态码，200 + degraded 的 body 等于让故障实例继续接流量；`/healthz` 不探测依赖，永远 200。
索引那一项是三值 `ok / absent / error: 类型名`，其中 `absent`（集合未建）**算可用**，
判据与「为什么不早退」见下一节。

**`message` 里不许出现我方内部标识，坐标与指纹只进 `detail`**（2026-12-12 收口，起于
`services/storage` 那一族）。这是上面那句分工的可执行形态，不是新偏好：`error_envelope` 把
`exc.message` 原样写进响应体，于是把桶名与对象键（`raw/{tenant}/{document}/source`）拼进 message
等于把内部目录结构发给调用方——那一侧可能是另一个租户，也可能只是一个只该拿到 404 的请求；两条
64 位摘要并列在 message 里更糟，那是「库里记的」与「实算的」并列的**内容确认 oracle**（比键值得挪）。
`s3.object_coords` 是这一族的唯一产点，字段名跟**列名**走（`bucket` / `object_key`）而不跟局部变量
`key` 走——拿日志排障的人查的是库里那一列，两套词会让 grep 落空。
**「挪进 detail」的另一半必须同时做，否则只是换了种静默**：HTTP 侧的唯一出口是 handler 里那句
`logger.warning("app_error", ..., detail=...)`（`errors.py`），worker 侧是唯一入口
`workers/runner.py:_failure_text`（把 detail 折进 `ingest_job.last_error`，不折那列就退化成
「对象存储失败」六个字）。两侧同断，才不是「用运维可见性换客户端干净」（规矩 10）。用例：
`tests/test_storage_error_text.py`（message 不含 + detail 必含，含两条正对照）、
`tests/test_workers_failure_text.py`（持久化那一半）、`tests/test_app.py` 的两条（handler 那一半，
按 monkeypatch 的 recorder 断，**不用 caplog**——`core/logging.py` 配的是
`structlog.PrintLoggerFactory`，caplog 在这仓里恒空，那比没有断言更糟）。同一个文件里的
`LOG_JSON_RENDERER` 是全仓**唯一**的渲染器实例，`core/observability.py` 的事件链共用它而不是自己
再 `JSONRenderer(ensure_ascii=False)`：中文正文打成原样还是 `\uXXXX`，决定同一条 grep 在两条链上
能不能命中，分两处写早晚分叉，而分叉的表现是「采集侧查不到」，没人会怀疑到渲染参数。
射程边界：形状闸抛的 `ValueError`（`ir_store._check_object_key` 那几条）**不在**这里——规矩 21 让
它生产侧 500 且不回显原文，而那几个文案里只有长度数字、没有真实键。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/http-entry.md`「反向边界那一发：把「断 message 不回显」写反成反向假绿（2026-12-14 步 S）」一节（2026-12-20 外迁）。
要断不回显就注入 marker 断 `detail`，并配 message 等值作正对照（第三例，前两例是
`tests/test_app.py` 与 storage 那一族；本例在 `tests/test_api_acl_server.py` 第 3 条）。

**每个对外端点都要写进 `docs/api.md`，且新增端点必须同时改那份文档**（用户 2026-12-11 定的口径）。
这条不靠人记：`tests/test_api_docs.py` **十四条**断言把文档与代码对拍，漏写端点、多余小节、字段表漂移、
错误码抄错 HTTP、信封示例不是代码产出的形状，都会红。步 E（第一个带请求体的写端点）又抬出两条
**此前根本不存在的盲区**，各配一条断言：
- **成功状态码要拍真响应**。此前只拍 `data` 的字段集——把端点的 200 改成 201、文档不动，
  字段表那条照样绿；而按 200 判成功的客户端会把每一次上传读成失败。判据取**文档里那一行**
  （`- 成功状态码：` + 恰好一个反引号包住的三位数）而不是测试常量，含糊写法（「200 或 201」）
  当场红。
- **两张错误码表不得共用一个码**。可达表与「今天不可达」表一旦重叠，那句「不可达」就变成假话，
  而这恰好是错误码表唯一在提供的事实。
- **请求形状表的键集与运行时路由树同集**（`_CALLS`）。GET-only 年代「真打一发」是无脑循环，
  写端点进来后它变成一件要记形状的事（multipart、真存在的 `kb_id`、注入的存储替身）。键集对拍
  把「新增端点忘了补 `_CALLS`」从**静默跳过**变成**红**——变异复验 M7 把那条键改名，红在字段表上。

按「写错会静默出错」排序的三条既有跨层口径：
