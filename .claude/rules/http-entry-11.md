---
paths:
  - "src/kb/api/wiring.py"
  - "src/kb/api/search.py"
  - "tests/test_health.py"
  - "src/kb/llm/wiring.py"
  - "tests/test_api_search.py"
  - "tests/test_api_documents_race_rustfs.py"
---
# http-entry · 第 11 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **multipart 的部件头有上界，且不在我方**：`python_multipart.multipart.DEFAULT_MAX_HEADER_SIZE`
  = 4096+128（本机 0.0.34 直接读到），实测一个部件塞 5MB 头 → **400 `http_error`
  "Invalid multipart data."**（统一信封，`error.code` 在）。所以「解析器把无边界的头喂给我方」
  不成立；未量的只剩「一个部件带很多条头」的**总量**（每个 4KB 级、条数无上限）。别把这条读成
  「部件头是零成本」——它只是有界。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/http-entry.md`「步 E 欠的两条已在真栈上销账（2026-12-13 步 L）」一节（2026-12-20 外迁）。
- **仍然未验的（别读成服务端已验）**：客户端在响应开始前断开（anyio 取消）时依赖 teardown
  是否仍关连接——`TestClient` 造不出来；网关有没有配自己的字节界。逐条与读数见
  `docs/progress/p6-round2-readings.md` 的「步 E 的读数」与「步 L 的读数」。
- **第三件已有读数，且它换了结局（2026-12-14 步 V 首量 / 2026-12-15 步 AE 改掉，
  `tests/test_api_documents_race_rustfs.py`）**：并发上传同一份文件时**没有唯一约束出场**——
  `document.file_sha256` 上只有普通索引（`ix_document_file_sha256`），且 AE 之后仍**直接读
  `information_schema.statistics` 的 `non_unique` 证它非唯一**（不引建形语句，审的是这座库此刻的形状）。
  步 V 当时量到的是竞态两发各拿不同 `version.id`、于是 PARSE 幂等键也不同、`uq_ingest_job_tenant_dedupe_key`
  一次都没被撞：两篇文档（12101 / 12102）同一枚摘要、四条作业键、B 的往返 0.140s
  （远小于 2s 锁超时上界 ⇒ 两发之间没有任何锁参与）、**零 500 零报错**。**那句「200 与库里多了一篇在
  并发下同义」到步 AE 为止不再成立**：`_has_duplicate` 换成两条单表锁定读后，后到的那一发排到锁超时、
  拿 500 `internal_error`，库里停在 1 篇、PARSE 键 1 条。代价是并发命中的调用方拿到的是**通用 500 而不是
  可分支的话术**——本轮裁决不加新错误码，只登记暴露面（判据与「翻成 503/409」那条出路都记在
  `rules/ingest.md`「受理侧的去重窗口」那节，此处不重述）。同批否证一条误读：挡住之后去重**没废**
  ——A 提交后第三发顺序重传照样 200 命中、库里停在 1 篇，所以这条路上结构性没有 1062，兜底的也不是
  唯一键，是**窗口里那把锁**。
### 第一个查询侧端点（P6 第三轮 步 O：`api/{search,wiring}.py` + `llm/wiring.py`）

零迁移、零新依赖、三个新注入位（`create_app(index_client=…, embedder=…, reranker=…)`）、
一个真读上游的业务端点 `POST /v1/search`。它把 `services/retrieval` 从「只有一个 agent 工具消费者」
接进 API 面。按「写错会静默出错」排序：
- **六个缝都读作「没注入 = 用真默认实现」，且装配期一个都不开**。后三个的开点在 `api/wiring.py`：
  `BailianEmbedder` / `BailianReranker` 在空 key 上是**构造期**抛 `RuntimeError`、`open_client`
  会真建 grpc 连接，任何一处挪到 `create_app` 就让「装配一个应用」变成一件必须先配好百炼才能做的事
  （`make test` 全红且红得莫名其妙）。钉这条的用例是
  `tests/test_api_search.py::test_assembling_the_app_opens_none_of_the_three_seams`（三缝一起）与
  `test_a_failed_search_still_closes_the_index_client`；**`tests/test_health.py` 那条只钉
  `index_probe` 一格，本轮刻意不回填**——同一个形状在两处断就是两个真值源，改缝时必然只改一处。
- **没有第四个 `chat`**。`BailianChatClient` 的消费点是问答端点（步 P），在这里开一个没人读的
  注入位就是让 `main` 的签名先于链路对外承诺一个还不存在的能力（`create_app` docstring 明写）。
  `index_client` 的标注是 `object` 而不是 `MilvusClient`：`retrieve_by_text` 收的就是 `object`
  （真服务端与 Lite 是两种结构兼容的客户端），收窄会逼出一条 cast。
- **`resolve_profile` 排在任何 RPC 之前**（端点第一行）：档位决定重排模型与最终条数，而
  `retrieval_config_error`（500）这类「装配就错了」的判定必须早于烧掉一次 embedding。
  判据与「为什么住 `api/` 不住 `services/`」见 `.claude/rules/indexing.md` 的读侧一节。
- **四条对外口径**（完整推理在 `api/search.py` 的模块 docstring，这里只留名字）：
  `top_k` 是端点侧截断，**绝不塞进 `RetrievalConfig.rerank_top_n`**（`ask.py` 先套 config 后
  `applied_profile`，塞进去会被档位的同一个字段静默顶掉：客户端说 3 条、响应给 5 条、零报错）；
  命中的 `title` 与 `snippet` 来自 **MySQL**（`load_citations`，与问答层同一份八闸判据，于是
  「`/search` 召得回而 `/chat` 引不了」在结构上不存在）；**丢弃只报分布不报 id**（`dropped`
  是 `{原因: 条数}`——被摘掉这件事本身泄露那行的存在）；`visibility` 与 `principals` 不外发。
  `SNIPPET_MAX_CHARS = 240` 必须与 `snippet_truncated` 同时出现（规矩 10：截断不许静默）。
