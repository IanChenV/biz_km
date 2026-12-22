---
paths:
  - "src/kb/processes/worker.py"
  - "tests/test_process_worker.py"
  - "src/kb/services/storage/s3.py"
---
# http-entry · 第 06 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **注册表现在五格，而入口是 Settings 的唯一翻译点**（2026-12-13 步 K）。三条只在入口成立的口径，
  完整推理在 `processes/worker.py:build_handlers` 的 docstring 里：**`bucket` 取
  `Connections.store_bucket` 而不是 `settings.s3_bucket`**（桶名口径的唯一来源是
  `ObjectStoreConfig.from_settings`，两处各读一次会漂，漂了的表现是 PARSE 去一个不存在的桶里取原件、
  报「对象不存在」，看图的人以为文件被删了）；**`store` / `bucket` 只给真读对象存储的两跳**，
  INDEX 一格连 `client` 都不收（「接线员觉得对称」的典型产物是多给两个没人读的参数，而签名从此骗人）；
  **`embedding_model` / `embedding_dim` 取 `embedding_spec_from_settings(...)` 而不是再读一次
  `settings.embedding_model`**（`EmbeddingSpec.__post_init__` 是「声明维度与实际向量长度」这条判据的
  唯一探测器）。三条各有用例（`tests/test_process_worker.py`）：
  `test_the_bucket_handed_to_parse_is_the_connection_bucket_not_the_setting`（按「注入桶名 ≠
  `settings.s3_bucket`」构造差异，断传进 builder 的是前者）、
  `test_only_the_hops_that_read_objects_receive_the_store`、
  `test_the_vector_coordinates_come_from_the_spec_not_a_second_read`。
- **退 2 兜不住「数据库连不上」，这条是真跑炸出来的（2026-12-11）**：`build_sync_engine` →
  `create_engine` 是**惰性**的（不发 SQL），而 `open_connections` 只在 `open_client` 那一步真建连接，
  所以 MySQL 不可达时装配**成功**、失败发生在循环里。形状分两种：`--max-rounds 1` → 退 **0**
  加 `failures=1`（`stop_reason=ROUNDS_EXHAUSTED`，`exit_code_for` 只看 stop_reason，看不见失败数）；
  常驻跑 → 连续故障到上限 → 退 **1**。前者是读退出码的人会踩空的那一个：**它把一次库故障说成善终**。
  本轮**不加 preflight**（一次失败连接分不清「口令错（1045）」与「依赖还没起来（2003）」，
  preflight 只是退得更快；区分那两件事的凭证在 `last_failure` 的错误号里，不是退出码能代答的），
  改的是把「2 = 连不上」这句话限定准确（`main()` docstring 与本节）。所以口径是：
  **0 只说「跑过循环且没被故障预算判死」，要说库通不通得读 `failures` / `last_failure`。**
- **readiness 的 critical 集是两个，且 `absent ≠ degraded`**（定案 9，本轮**两处改对外语义**之一）。
  MySQL 与 Milvus 都是 critical：任一失败 → 503 + `degraded`。索引项三值
  `ok / absent / error: 类型名`，其中 **`absent`（集合还没建）记为可用**——全新部署在第一次导入前
  本来就没有集合，判成 degraded 会让编排器**永远不放行一个完全正常的实例**，而那个形状（服务健康、
  集合未建、一直 503）比集合名配错更难排查。`absent` 同时**原样出现在响应体里**（不折进 `ok`），
  否则「集合名配错」这套永不索引的部署会恒绿（R5）。判据是**连通性**（一次 `has_collection`）：
  schema 漂移（`schema_drift_issues`）**不进** readiness——那是「要重灌」的运维决定，不是流量开关。
  三条结构口径同样是承重的：**两个检查都跑完才裁决**（只报第一个坏掉的依赖会让一次 MySQL 故障
  把索引也坏了这件事藏起来；变异锚点要选「在 mysql 的 except 分支里直接 return」那种真早退形状——
  把 `checks[INDEX_CHECK]` 改成 `.get(..., "ok")` 是**等价变异**，键恒在场、默认值永不生效，
  本轮第一次就是这么撞空的）；**失败值只有一个写法**（`_failure()` → `error: 类型名`，冒号后有
  空格沿用既有 mysql 行；pymysql 与 milvus 的原文里都躺着 `'kbadmin'@'10.0.0.3' (using password:
  YES)`，集合名也只进日志不进响应体）；**探针在请求期求值、`None` 读作「用真默认实现」**
  （若 `None` 读成「不探」，忘记接线的部署会把「索引连不上」一路报成 ready——留静默绿灯比多一项
  critical 危险得多；装配期求值则会让 `create_app()` 就 `open_client`，Lite 分支 mkdir 并打开
  `.db` 句柄，把每个建应用的用例耦到索引层，而 Lite 的单写者约束让用例互咬）。
- **`/readyz` 不走 `get_session`**，且是 `def` 不是 `async def`。前者因为那个依赖正常返回前会
  `commit()`，而「探测失败」在本端点里是被 catch 住的**正常返回**路径，于是对着已坏的连接再
  commit 一次，第二次异常没人接，**503 变成 500**——503 是「我知道哪个依赖坏了」，500 是
  「探针自己挂了」，运维处置完全不同，且响应体会从 `checks` 变成通用信封，恰好丢掉这份报告唯一
  有价值的部分。RustFS **有**客户端（`services/storage/s3.py`），且步 E 起 `POST /v1/documents`
  每请求开一个——它比第一轮更贴近链路，却**仍然不进** readiness，而理由**换了**（别再把两轮说成
  同一条）：第一轮那句是「检索链路不需要 IR 回读」，今天这句是「`/readyz` 回答的是这个实例现在
  能不能服务**查询**，而对象存储只在**写路径**上」。把它算进 critical，一次 RustFS 抖动会让一批
  查询完全正常的实例拿到 503 被摘出流量池，恰好制造它本想防的那种不可用；上传侧的失败另有归宿
  （502 `upstream_error` + 整条回滚）。**读路径哪天用上 IR 回读，这条要重判。**
  Redis 仍无客户端，接入队列/缓存那天**必须在这里补探测**，否则 Redis 挂掉实例仍显示 ready。
