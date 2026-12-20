# 项目升级路线与第一阶段任务

配套文件：`resume/project-diagnosis.md`（诊断、评分、短板依据在那份）。
诊断日期 2026-12-19。目标岗位：深圳 20K~30K 中高级 AI Agent / RAG 开发工程师。

排序原则：**只按「能否改变面试官的判定」排，不按技术新奇度排**。本项目的 AI 侧均值 5.5、
工程侧均值 8.6，所以路线的全部杠杆在把工程分兑换成 AI 证据，而不是再堆一层工程。

---

## 一、四阶段路线

### 阶段 1：把「Agentic RAG」从标题变成事实（约 5~7 个工作日）

目标判定标准只有一条：**一个不熟悉本仓的人，能在 README 里看到一组带日期的真实数字，
以及一次 agent 图在真环境上跑通的记录。**

1. Agent 图接进 HTTP 问答（含生产装配函数）。
2. 真嵌入 + 真语料评测基线，产出第一组检索质量数字。
3. agent 链的真环境档（`*_server.py` / `*_mysql.py` 两族今天对它全是空白）。

阶段 1 不做任何新能力，只做接线与测量。理由：短板 1 与短板 2 是同一个病因的两种症状——
**代码写了但没人调用，所以永远拿不到读数**。

### 阶段 2：工具可靠性补到「能讲清怎么填坑」（约 3~4 个工作日）

4. 每工具超时 + 重试 + 熔断（复用既有 `llm/{classify,policy,breaker}` 单点，不新建第二套机制）。
5. MCP 最小真通路：连一个真 stdio server，把转换层跑在真往返上。
6. `audit_log` 读端 + 工具轨迹可见性（今天写了没人看得见）。
6a. **MCP 的验证要在 web 管理端有落点**（2026-12-19 用户点名追加；2026-12-20 格 3 之后前置已齐）。
    今天「配了哪个 server、连没连上、发现几枚、哪枚被 allowlist 拒、哪行配置没生效」这五件事
    **只活在 pytest 与探针里**——界面上一格都没有，而 `agent_mcp_allowed_tools` 写错形状的症状是
    「这个工具就是不好用」而不是「你那行没生效」（`unused` 那格是本仓唯一会说这句话的地方）。
    要的是：一列 server、一次「测试连接」的动作（发现 + 计数 + 逐枚放行/拒绝原因）、
    一份 `unused` allowlist 的可见清单。**不做**远端注册表的管理（那是另一裁定，见 `rules/agent.md`）。

**逐格进度不记在本文件**（读数在 `docs/progress/p8-round2.md`），这里只点名两件已改变的事实：
第 4 项 2026-12-19 交，**只到替身级**（四样前置齐备的真上游那一档仍零覆盖）；第 5 项 2026-12-20 交，
**只到进程级且未接进链路**——所以排序表下面那行「让 MCP 从半件变成一件」的兑现条件是
「接线 + 管理端」，不是这一格。

### 阶段 3：交付证据链（约 2~3 个工作日）

7. CI：把五道门禁 + `make frontend-build` + `*_mysql.py` 定时档落成可他人复现的绿。
8. README 演示资产：一组真实截图 / 一段录屏 / 一条 curl 直达的答案流。
9. `/metrics` 或等价的最小运维出口（不做告警，先把数出来）。

### 阶段 4：AI 能力面扩展（阶段 1~3 全绿之后才立项）

10. Query 侧优化（rewrite / multi-query）——**用阶段 1 的基线证明它有没有收益**，
    不证明就不留。
11. Parent-Child 真正接通（骨架已在，缺赋值与消费两侧）。
12. 长期记忆 / 摘要压缩（JD 点名，但排在阶段 4 是因为它需要阶段 1 的评测尺子才知好坏）。

---

## 二、按招聘价值 × 开发成本排序

| # | 事项 | 招聘价值 | 成本 | 收益比 | 属于阶段 |
|---|---|---:|---:|---|---|
| 1 | Agent 图接进 HTTP + 生产装配函数 | 极高 | 中 | **最高**：直接决定「Agentic RAG」四个字能不能写 | 1 |
| 2 | 真嵌入 + 真语料评测基线 | 极高 | 低 | **最高**：唯一能把 L4 工程分兑换成 AI 分的动作 | 1 |
| 3 | agent 链真环境档 | 高 | 低 | 高：补的是「两族门控文件里它压根不存在」这个空白 | 1 |
| 4 | 每工具超时 / 重试 / 熔断 | 高 | 低 | 高：把定案 5 的洞察变成等价实现 | 2 |
| 5 | CI + 前端构建进门禁 | 高 | 低 | 高：L3 与 L4 的分界线本身 | 3 |
| 6 | MCP 连一个真 server | 中高 | 中 | 中：让「MCP」从半件变成一件 | 2 |
| 7 | README 演示资产 | 中 | 极低 | 高：性价比第二，成本几乎为零 | 3 |
| 8 | `audit_log` 读端 | 中 | 低 | 中：把「有审计」写成「审计可查」 | 2 |
| 9 | Query rewrite / multi-query | 中 | 中 | 中：**必须有 2 之后才有意义** | 4 |
| 10 | Parent-Child 接通 | 中 | 中 | 中：骨架已在，但收益要靠 2 量化 | 4 |
| 11 | `/metrics` 最小出口 | 中 | 中 | 中 | 3 |
| 12 | 长期记忆 / 摘要压缩 | 中 | 中高 | 低：新能力，但不解当前致命短板 | 4 |
| 13 | 限流落地 | 中 | 低 | 中：安全面补漏，非 AI 面 | 2 之后插队 |
| 14 | `label` 权限半边写端 | 低中 | 中 | 低：C 层还有一堆同类，别单独做 | 4 |
| 15 | Redis 接入或从 compose 摘除 | 低 | 极低 | 低：**但今天它是「声明了没用」的活证据，建议摘** | 3 |
| 16 | MCP 在管理端可见（连接测试 / 发现清单 / `unused` 放行表） | 中 | 中 | 中：把「MCP 通路已验」从一句只有跑过 pytest 的人才信的话，变成面试官点得到的界面 | 2 之后插队 |

---

## 三、第一阶段具体任务

### 任务 1：真嵌入 + 真语料评测基线

**为什么排第一**：成本最低、杠杆最高。全部前置今天都已就位（`probe_embeddings` 退 0 已知批量
上限 20 与七个可用维度；`evaluation/metrics.py` 五个指标已实现；金标闸框架已就位）。
缺的只是「把 `StubEmbedder` 换成真 embedder，把手写 31 行语料换成 `docs/QA.md` 那 12 问的
真实业务文档」。

- **改哪里**：`evaluation/` 增加一条真上游评测通路（不动既有替身级金标闸——它的价值正是
  「确定性、可离线、炸了就是回归」，两条并存而不是替换）；`docs/QA.md` 的 12 问转成
  可机读的标注集，与 `docs/data/` 那 11 份政策文档对得上；语料本体入 `evaluation/corpus.py`
  同层的真语料模块（保持「语料住 src、基线数字住 tests」这条既有分工）。
- **硬约束**：`evaluation/` 全树不得出现 `Session` 与 ORM 模型（`tests/test_eval_layering.py`
  按 AST 执行）；阈值与网格不进 `Settings`（定案 9 的理由：基线要在他机可复现）。
- **验收**：一组带日期的读数——recall@k / nDCG@k / MRR，三个身份各一份，且**必须包含
  预期拒答那一档**（`docs/QA.md` 里已有拒答测试与权限流程两类）。
- **产出即简历内容**：一句「在 N 篇真实业务文档 / M 条人工标注问题上建立检索基线，
  recall@5 = x，并据此定位到 y 类问题」。这是本项目今天最缺的一类句子。
- **风险**：真嵌入下语料太窄会让数字难看（当前约 20,281 字节 / 11 份，平均 1.5KB 一份）。
  对策是**先扩语料再测**，并且允许第一版结论是「基线低、已定位到 z」——一个诚实的低位读数
  在面试里比一个漂亮的可疑数字值钱得多。

### 任务 2：Agent 图接进 HTTP 问答 + 真环境档

**为什么必须做**：短板 2。今天 `api/chat.py` 调的是 P4 固定管线；`AgentNodes` 在 `src/`
零构造点，所以接线不是「改一行 import」，是**新写一段装配并兑现装配点的义务**。

拆成四小格，顺序不可颠倒：

1. **装配函数**：在 `services/agent/` 落一个生产装配点，构造 `AgentNodes`（依赖形状已由
   `tests/test_agent_nodes.py` / `tests/test_agent_graph.py` / `tests/test_mainline_lite.py`
   三处现量钉住：registry、`ActorContext`（含 `principals_for_user` 出的 principal_view）、
   decision_client、`CallChain` 两条、chat、retry、timeout、token_budget、max_tool_calls、
   max_steps、facts_max_chars、budget_seconds、clock、sleeper）。
   **时钟与 sleeper 在生产里必须换成真的**——测试用 `clock=hand` 是手拨的。
2. **注入缝**：`api/wiring.py:make_decision_client` 已在飞（工作树未提交），它的两条规矩是
   `spec` 必须走 `decision_chat_spec_from_profile`（恒 `enable_thinking=False`），
   且复用 `app.state.chat` 使 `create_app` **不新增第 9 个注入缝**（一格两读）。
   `tests/test_api_wiring.py` 六发是这一格的锚。
3. **模式选择**：需要一个新的口径决定「什么请求走 agent、什么走固定管线」。
   `Settings` 今天**没有**任何 agent/管线开关。这是一次产品裁决，不是配置项补充——
   建议按「显式请求字段」而非全局环境变量，避免「本机配错静默换链路」。
   跨字段矛盾要落进 Settings 构造期校验（规矩 23 同族）。
4. **真环境档**：新增 `tests/test_agent_flow_server.py`（走 `tests/server_gate.py:module_gate`
   四样前置），并在 `EXPECTED_SERVER_MODULES` 字面量里同步登记——**表与字面量是同一口径的两半，
   改一处必须改另一处**。同时补一发「agent 链在真 MySQL 上端到端」的 `*_mysql.py`。

- **验收**：一次带日期的真栈读数，含 agent 相对固定管线的**对比**读数（同问句、同身份、两条链路，
  引用数 / 降级码 / 墙钟）。没有对比，「用了 LangGraph」在面试里仍只是一个形容词。
- **风险与不做的替代**：`compile(checkpointer=None)` 是定案 6，接 HTTP 不等于要引入 checkpointer。
  **不要顺手加 HITL / 断点续跑**——那是另一笔裁决，混进来会让这一格从 3 天变 2 周。

### 任务 3（简版）：每工具超时 + 重试 + 熔断

复用 `llm/` 既有单点，禁止在工具调用点自拼 try/except + sleep（规矩 6）。
落点：`llm/toolcall.py` 与 `services/agent/nodes.py` 的工具执行段。
关键约束：**不新增 `FailureKind`**（规矩 8，它连带改 `is_retryable` 分区表与 `classify._BREAKER_GROUPS`，
判错代价是「该重试的不重试」与「熔断永远空桶」）。
验收：一发「真网关挂起时，工具级超时先于 `agent_total_budget_seconds=180` 触发」的用例。

### 任务 4（简版）：CI

三个 job：`make lint && make type && make test`；`make frontend-build`；
定时档 `RUN_INTEGRATION=1` 跑 `*_mysql.py`（需要 service 容器 + `alembic upgrade head`）。
**注意门控语义**：`*_server.py` 那族要真 Milvus standalone，别在 CI 里给它假前置——
「旗标在而前置缺」按设计是抛不是跳（`tests/server_gate.py`），会让 CI 红得没有信息量。

### 任务 5（简版）：README 演示资产

一组界面截图（登录 / 问答流式 / 知识库 / 授权四张）+ 一条可复制的 curl 流式演示 +
一句 `make up-local && make bootstrap && make run` 的最小上手路径。
**别在截图里带真库凭据或真员工姓名**。

---

## 四、明确不建议做的

这些是「加了技术名词但没有业务价值」的一族，本项目今天尤其禁得起这一问：

1. **GraphRAG / 知识图谱增强**：约 20KB 语料、11 份文档，图谱构建成本远高于收益，
   且没有任何一个已识别的 badcase 指向「缺关系推理」。
2. **Multi-Agent / Agent 编排框架**：单图 + 一整套拒执闸 + 三重预算已经是这个业务面的合理上限
   （闸数随轮次长，故不写枚数）；
   多 Agent 会把短板 2（零生产调用方）复制成两个。
3. **引入 ragas / deepeval**：本仓已有明确退出理由（`ragas` 降级 `jiter` 且自带第二套不经
   `classify/policy/breaker` 的上游通道；`deepeval` 装三个全局 pytest 插件改变 `make test` 语义，
   与「红就是红」正面冲突）。见 `.claude/rules/evaluation.md`。任务 1 用既有 `metrics.py` 就够。
4. **换 pgvector / Qdrant 或同时支持三家向量库**：Milvus 侧有一整批只有它被量过的事实
   （一致性窗口、Strong 档、ARRAY 保序、native hybrid_search 吞 filter 的越权实测）。
   换库等于把这些证据全部清零，且没有任何一条短板指向向量库选型。
5. **为了「用上 Redis」而做缓存**：Redis 现在是死件（容器在跑、`Settings` 里有字段、代码零客户端）。
   正确动作是**摘掉**或明确登记为未接；为了好看而塞一层缓存属于增加名词。
6. ** cosmetic 地调整 `agent_total_budget_seconds` 等常量**：`evaluation/sweep.py` 量具在位但
   从未产出敏感性读数。**没有读数就改数，是把没测过的东西调成信仰**。先做任务 1 再谈调参。

---

## 五、依赖关系

```
任务 1（评测基线）──┬──> 阶段 2 全部（超时/熔断的收益要能量化）
                   ├──> 阶段 4 的 9/10/12（query rewrite、parent-child、记忆）
                   └──> 任务 2 的「对比读数」
任务 2（agent 接线）──> 任务 4 CI 里那一档才有内容可跑
任务 5（演示资产）──> 独立，可插队先做
```

关键路径：**任务 1 → 任务 2 → 阶段 2**。任务 1 不在最前面才是错的，因为它给了后面每一件事
「怎么证明有效」的能力。
