---
paths:
  - "migrations/env.py"
  - "src/kb/services/mcp/**"
  - "src/kb/services/agent/**"
  - "src/kb/core/db_sync.py"
---
# indexing · 第 01 片（自动分片，内容逐字搬自 `indexing.md`）

> 母文件 `indexing.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


# 入库写路径与向量半边

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。
### 入库写路径（`services/indexing`，P3-2 第一轮）
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/indexing.md`「旧口径的否证原话与十一模块现量（Session 签名口径）」一节（2026-12-20 外迁）。

准确形状是：`Session` 与 ORM 模型允许出现在**服务层**（`services/**`），而 `chunking` /
`parsing` / `evaluation` 三个纯函数层不得出现（分块层刻意不允许，理由见 `.claude/rules/chunking.md`）。两条已定的边界：
- **同步 `Session`，不是 `AsyncSession`**。理由不是省事：`aiosqlite` 未安装（`uv.lock` 零命中），
  异步 DB 代码在现有 `db_session` fixture 上一行都跑不了，与本轮「每行新代码真跑真断」直接冲突；
  入库天然是独立 worker 进程，`Settings.mysql_sync_dsn` 已存在（`migrations/env.py` 在用），
  `pymilvus.MilvusClient` 本身也是同步客户端。**HTTP 侧也走同一条同步通路**——`core/db.py` 的
  异步四件套已在 P6 第一轮删除（`core/db_sync.py`），全仓只剩一条 Session 装配；`aiomysql`
  从直接依赖退场是本轮里程碑 E。翻案条件写在 `indexing/__init__.py` 与 `core/db_sync.py` 的
  docstring 里（装 aiosqlite **且**服务层签名改异步，两处一起动），别把它当疏漏「顺手修成 async」。
