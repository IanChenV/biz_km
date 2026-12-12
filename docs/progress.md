# 进度台账

每完成一步就更新这份文档，**和该步的代码在同一个提交里**。理由不是礼貌：本仓的跨层规矩要求
「已实测」与「未验证」分开写清（CLAUDE.md 与记忆 `verification-claims-must-be-scoped.md`），
而一个会话的上下文会压缩、压缩后能留下的只有落进仓库的字。没有这份台账，下一步开工时只能靠
上一轮提交信息反推「做到哪儿了」，那是最容易被读错的形状。

## 状态词

| 词 | 含义 | 判定标准 |
|---|---|---|
| 待办 | 未开工 | —— |
| 进行中 | 有人在改 | 只允许一格是它 |
| 已交付 | 代码 + 用例落住，`make lint` / `make type` / `make test` 全绿 | 变异复验可选 |
| 已真跑 | 在**真依赖**上拿到读数（真 MySQL 8.4 / 真 Milvus standalone / 真 RustFS） | 必须在本文件写下读数 |
| 已推迟 | 本轮刻意不做，附理由 | 理由必须指名属于哪一轮 |

「已交付」不等于「已真跑」——桩件与 Milvus Lite 全绿不构成服务端结论。这两栏分不开，就是
「门禁全绿但线上第一次跑就炸」的来源。

## 当前轮：P6 第二轮（导入链路：上传 → 解析 → 分块 → 索引）

目标：让「一个文件进来一直到可被检索」在**有进程真的跑它**的前提下成立。P6 第一轮交的是地基
（进程入口、身份接缝、一条同步 DB 通路、`/readyz`），本轮往上接业务链路，仍然不做后台管理面。

| 步 | 交付物 | 状态 |
|---|---|---|
| A | `tests/test_ingest_intake.py`：让受理层真跑真断（docstring 指名的三处锚点落地） | 已交付 |
| B | ingest 前半作为独立提交落住（`states` / `keys` / `intake` / `raw_store` + 配套配置与测试） | 已交付 |
| C | 请用户执行 `make env-example`，把入库模板与生成器重新对齐 | 已交付 |
| D | `api/deps.py`：`read_capped_body`（Content-Length 预检 + 分块累计，超限 413 且不整读进内存） | 待办 |
| E | `POST /v1/documents` + `docs/api.md` 端点小节（不同步改文档则 `test_api_docs.py` 红） | 待办 |
| F | 结算侧永久失败通道（409 一族不再烧 `max_attempts`） | 待办 |
| G | PARSE handler：`load_raw` → `parse_document` → `save_ir` → `PARSING→PARSED` | 待办 |
| H | CHUNK handler：`load_ir` → `chunk_document` → `write_chunks` → `CHUNKED` + 同事务排 EMBED | 待办 |
| I | `services/ingest/activation.py`：物化 ACL + 版本激活 + `dispatch_acl_change` 的首个生产调用方 | 待办 |
| J | INDEX handler 接 `vectorize` 并落 READY / `indexed_at` | 待办 |
| K | `processes/worker.py` 注册四个 hop，收敛 `## UNCLAIMED JOB KINDS` 点名 | 待办 |
| L | 导入链本机端到端真跑（一次性隔离栈：真 MySQL 8.4 + 真 RustFS） | 待办 |
| M | CLAUDE.md 新增「导入链路的跨层规矩（P6 第二轮）」一节 + README | 待办 |

步 F 排在 G 之前是刻意的：PARSE 的「内容坏了不该重试」正需要那条通道，先接 handler 再接通道
会让中间提交带一组注定要改的用例。

## 本轮已拿到的读数

- 基线：`4573 passed / 4 skipped / 0 failed`（`uv run pytest -q`，58s）。三条 skip 是
  `*_server.py`、`test_storage_rustfs.py`、`test_workers_claim_mysql.py`，全部受 `RUN_INTEGRATION=1`
  门控，**默认路径跑不到**。
- `make lint` 与 `make type`（153 个源文件）干净；`make fmt` 顺带规范化了三处既有格式偏差
  （`parsing/registry.py`、`tests/test_health.py`、`tests/test_process_worker.py`）。
- `tests/test_ingest_intake.py` 70 条全绿，`services/ingest/intake.py` **一字未改**：四处失败
  全部定位在测试自身（见下「写这批用例时炸到的三个测试侧的坑」）。
- 两条变异复验命中（在真实两侧跑，不在替身上跑）：
  - 去掉 `_require_writable_kb` 里 `KnowledgeBase.status` 外层的 `cast(..., String())` →
    `test_every_rejection_leaves_no_rows_and_no_object[kb_dirty_status]` 与
    `test_a_dirty_kb_status_reaches_the_409_instead_of_a_500` 双双红，报错是
    `sqlalchemy/sql/sqltypes.py:1895: LookupError`。窄读**是承重的**，不是装饰。
  - 删掉 `_compensate(...)` 调用 → 三条补偿用例全红（含「删除也失败时只 `add_note`、
    不盖原异常」那条）。补偿方向**有用例守着**。

## 写这批用例时炸到的三个测试侧的坑

记下来是因为它们都会**伪装成实现的 bug**，而实际动的是测试自己的代码：

1. **脏值用例的 `expire_all()` 之后读 `ctx.kb.id`**：为读主键触发整行重载，撞的正是被测代码
   要绕开的那道枚举行加载期炸点——于是「脏值不该变成 500」这条断言，会在**测试自己的辅助
   代码**里抛 `LookupError`。修法是夹具构造期就把 id 取成标量。
2. **autoflush 让「按 flush 次数选锚点」不成立**：任何 `execute(select(...))` 之前 SQLAlchemy
   都会调一次 `flush(objects=None)`，所以「第 2 次 flush」发生在 `store_raw` **之前**。锚点必须
   绑在可观测事件上（这里改成「`store_raw` 返回后的第一次 flush」，并配 `put_object == 1` 作
   正对照）。
3. **`SourceFormat` 不在 `db/models/enums.py`**：它在 `services/parsing/ir.py`。枚举列的枚举
   成员与领域枚举值对象分处两层，导入时不能想当然。

## 本轮仍未验证的（不要读成已验）

- **RustFS 真存储**：raw 与 IR 两类对象的 put/get/delete 只在内存桩件上跑过。真桶、真摘要、
  真幂等删除属 `test_storage_rustfs.py`（`RUN_INTEGRATION=1`，需真实凭据）。
- **真 MySQL 8.4 上的列宽与唯一约束形状**：`document.file_name` / `title` / `mime_type` 的 1406、
  `uq_ingest_job_tenant_dedupe_key` 的 1062，SQLite 上**结构上证明不了**（列宽不强制）。
- **并发上传同一份文件**：去重短路是「读到已有行就返回」，两个请求同时到达时的竞态未验——
  靠的是 `(tenant_id, dedupe_key)` 唯一约束兜底，而「约束真挡住了」这件事只在单线程用例里
  跳过。属步 L 要补的一条。
- **上传体的有界读取**（步 D）：尚不存在的代码，自然也谈不上验过 Content-Length 谎报。
- **四个 hop 的 handler**（步 G~J）：此前只有 EMBED 与 ACL_RECOMPUTE 有实现，
  `## UNCLAIMED JOB KINDS (4)` 是启动时打印的事实，不是文档滞后。

## 历史轮索引

细节写进 CLAUDE.md 对应小节，这里只留一行「能不能信」：

| 轮 | 一句话 | 真跑层级 |
|---|---|---|
| P1 数据模型 | 21 张表 + 0001/0002/0003 三次迁移，离线双流对拍 | 空库真执行过 0001→0003（MySQL 8.4） |
| P2 解析 IR | 五类格式 → 结构化 IR，四条契约 + 大量留痕告警 | 真文件样本部分未覆盖（自写自读风险已记） |
| P3-1 分块 | 纯函数层 + 金标准指纹 | 桩件级 + token 标定已拿真读数（中文高估、ASCII 低估） |
| P3-2 入库 | MySQL 半边 + 向量半边 + EMBED handler | embedding batch 上限 20 与 `dimensions` 七档已真量 |
| P3-3 ACL 物化 | `document_acl` 的唯一生产者 + 主链路端到端 | 撤销可见性窗口已在真 standalone 量过（Bounded 约 0.2s） |
| P4 检索与生成 | dense+BM25→RRF→重排→带角标答案 + 流式预算 | 两条重排路由逐位同分已真量；`enable_thinking` 真生效已量 |
| Agentic 一轮 | LangGraph + 四道闸 + 审计 + MCP 桥 | tool_calls / `parallel_tool_calls` 已真量；判官仅一次形状读数 |
| P5 评测与可观测 | 唯一发射器 + 三把尺子 + 金标闸 + 对账 | 五处 `query` 显式 `Strong` 是服务端真跑炸出来的 |
| P6 一轮 | 进程入口 + 身份接缝 + 一条同步 DB 通路 + `/readyz` | 隔离栈真跑清单已执行（炸出「退 2 兜不住库连不上」） |
| P6 二轮 | 导入链路 | 见上表：A~C 已交付，D 之后待办 |
