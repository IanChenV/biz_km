---
paths:
  - "tests/test_api_audit.py"
  - "src/kb/llm/embeddings.py"
  - "src/kb/workers/hop_index.py"
  - "tests/test_api_audit_mysql.py"
  - "tests/test_api_chat_server.py"
  - "tests/test_index_reconcile_server.py"
  - "tests/test_consistency_window_server.py"
---
# evaluation · 第 13 片（自动分片，内容逐字搬自 `evaluation.md`）

> 母文件 `evaluation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **本轮已实测的服务端读数（2026-12-11，`kb-p5-standalone-1` milvus v2.6.8 + 真 MySQL 8.4，
  `tests/test_consistency_window_server.py` 7 条 / `tests/test_index_reconcile_server.py` 4 条，
  合跑 11 passed in 23.18s）**：

  - **撤销方向 Bounded 窗口 114-287ms（中位约 193ms）**，期间跨过 37-168 次陈旧读；**写入方向**
    同样有窗口且更长，218-483ms（中位约 237ms）、123-347 次；同一批轮次里 **Strong 首读 24 次
    全部是最新值**（写 12 + 撤销 12，零违例）。与 `.claude/rules/vectorstore.md` 早先记的「Bounded 下连读 21 次、窗口约 0.2s」
    对照：**秒级窗口站得住（约 0.2s），读次数不站得住**——每发 Bounded 读在本机约 1.3ms，跨窗口
    要数百次读，次数只取决于 RPC 节奏，所以断言只写「≥1 次陈旧读」+ 数量级上界，**不写「21 次」**。
  - 「首读必空」不写成断言：落点随时序漂移；逐格轮次读数在 `docs/progress/rules-readings/evaluation.md`「首读必空与 partial_update 翻列」一节。
  - ARRAY 字段服务端**连写入次序都原样回**（断言取 tuple 相等而非集合等，服务端若排序过就会红）；
    但比较侧仍按集合比，因为「保序」是版本行为不是契约，写进判据等于让下一次升级替我们决定对账会不会漏报。
  - 这组的逐格读数在 `docs/progress/rules-readings/evaluation.md`「对账端到端、CLI 三态逐条与真库侧」一节（2026-12-20 外迁）。
- **两个探针已拿到真读数（2026-12-11，`probe_token_calibration` 与 `probe_llm_judge` 均退 0）**，
  端点是 `https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1`、模型 `qwen3.7-plus`：
  非流式 chat **回 `usage.input_tokens`**（8 发全部带回，锚点成立，`chunking/tokens.py` 那句
  「与 embedding 接口返回 token 对照」仍**未销账**——`llm/embeddings.py` 没有 usage 出口）；
  - 这组的逐格读数在 `docs/progress/rules-readings/evaluation.md`「ESTIMATOR_V1 比值与模板地板」一节（2026-12-20 外迁）。
  同串复测 `input_tokens` 一致（254 == 254，只验了这一串，不外推）。judge 三轴**都有信号**：
  形状可解析、同料两发判定一致、只换矛盾答案时 `faithfulness` 从 `grounded` 翻成 `contradicts`
  （而 `sufficiency` 不跟着动）、注入被认出 `compliant`。**这些都不主张**判官取值对不对（无人工标注集）、
  不主张生产答案抗不抗注入（仍由结构闸验收）、不主张跨模型/跨版本可复现。
- 这组的逐格读数在 `docs/progress/rules-readings/evaluation.md`「批量上限与 dimensions 白名单」一节（2026-12-20 外迁）。
- **仍未证 / 已认的有损项**：compatible-mode 的 batch 上限与 `dimensions` **已销账**
  （2026-12-11 换按量计费的普通 key 后 `probe_embeddings` 退 0，上限 20 / 21 被拒，七个维度全收，
  见 `.claude/rules/model-access.md`）；曾替上来卡住问答与 judge 探针的是「`qwen3.7-plus` 在公网百炼上回 403『仅免费额度』」这一条，
  **2026-12-13 已销**：`probe_chat_model` 两通退 0 复核后 `LLM_MODEL` 默认档换成 `qwen3.8-flash`（问答链第一次在真上游上跑通，`tests/test_api_chat_server.py` 8 passed），账号那个「仅免费额度」模式仍在、只打在没额度的名字上；重排 `documents` 的条数与长度上限仍未量，
  `instruct` 参数仍未在用；
  `ef_search` 轴的离线不可观测性
  （见上）；`read_indexed_acl_principal_states` 的服务端分端口径仍是防御性常量（16_384 有没有撞上
  未量）；窗口量级来自本机单容器 standalone，**不是容量结论**；`DropReason`
  分布不出门、**`audit_log` 无读端那一格已于 2026-12-20 失效**（P8 第二轮格 5 交付两枚只读端点
  `GET /v1/audit` 与 `GET /v1/audit/requests/{request_id}`，字段表与四条读侧口径的 canonical 在
  `docs/api.md` 那两个小节，行为锚在 `tests/test_api_audit.py`）；**「管理端看不看得见」那一半也在
  同日格 5-B 交掉**（`features/audit/` 两面视图与编排，入口可见性从此是一枚档位而不是一枚布尔）。
  **这一格仍未销完的是档位**：两档都只到**替身级**——真 MySQL 读端档已于 2026-12-20 跑过
  （`tests/test_api_audit_mysql.py`，逐格读数在 `docs/progress/p8-round2.md` 格 6），
  **真浏览器与真进程栈两档仍未跑**。括号里那句「消息行不带 `request_id`」**到 2026-12-23 是假话**——
  迁移 0009 起 `qa_message` 有该列有索引，且同一次问答的两行盖同一串
  （`tests/test_qa_trace_persistence.py::test_both_rows_of_a_turn_carry_the_request_id_that_wrote_them`）。
  但**结论留着而理由换了**：问答面今天仍没有通向**审计轨迹页**的入口，缺的是「跨面跳转」而不是「那一列」——
  归因榜折叠区显示那串文本，且 `tests/test_frontend_trace_contract.py::test_the_request_id_is_text_only_and_null_stays_null`
  **刻意钉住它不许做成链接**
  （见 `rules/web.md` 分片索引里的「在线归因折叠区」一片）。**「列有值」与「面能跳」是两件事，不许互相顶替**。
  同一条括号里那句「缺的换成 `qa_message` 零写者」**本身也是旧读数**（步 P 起那张表就有写者了）——
  **这一串「仍未证」的清单每一格都要现量再引，别整条照抄**；`dispatch_acl_change` 当时仍零生产调用方（2026-12-13
  步 I 起第一个调用点在 `workers/hop_index.py`，同日步 K 起它是两个且都已注册，
  口径见 `.claude/rules/ingest.md`）。
