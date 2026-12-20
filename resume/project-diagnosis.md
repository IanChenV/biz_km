# 项目诊断与能力评估

诊断日期：2026-12-19。目标岗位：深圳 20K~30K 中高级 AI Agent / RAG 开发工程师。
方法论：`ai-agent-offer-coach` 模式 A（全面诊断）。

口径沿用 `docs/progress.md` 的两个状态词，且**本文不允许混用**：

- **已交付** = 代码 + 用例落住、五道门禁绿。对真依赖零证据。
- **已真跑** = 在真 MySQL 8.4 / 真 Milvus standalone / 真 RustFS / 真百炼上拿到带日期的读数。

本文所有测试数引用台账 2026-12-19 的读数，**不是本次诊断重跑的读数**——本次工作树有在飞改动
（`src/kb/api/wiring.py`、`tests/stubs.py`、未跟踪的 `tests/test_api_wiring.py`），按 CLAUDE.md
规矩 24，基线数必须独占工作树才有效，故本轮不产出新基线。

指针一律按规矩 25 写成「路径 / 小节名 / 函数名」三种形状，不写行号。

---

## 一、现量事实

| 项 | 读数 | 判据 |
|---|---|---|
| `src/kb` Python | 53,609 行 / 28 个包（含 `tools/` 探针 5,266 行） | `find src/kb -name '*.py' \| xargs wc -l` |
| 对外端点 | 28 枚 | `grep -rhE "@router\.(get\|post\|put\|patch\|delete)" src/kb/api/` |
| 测试文件 | 224 份（178 普通 + 18 `*_mysql.py` + 8 `*_server.py` + 20 共用件） | `ls tests/*.py \| wc -l` |
| 测试函数 | 约 4,655 个 `def test_` | `grep -rc 'def test_' tests/` |
| 台账基线 | 6315 passed / 28 skipped / 98% 覆盖 | `docs/progress/p8-round1.md` |
| Git | 188 commits / 556 跟踪文件 / 2026-12-07→12-19（13 天） | `git log --oneline \| wc -l` |
| 前端 | 21 个 `.vue` + 40 个 `.ts`，七面全进 router；342.6 kB gzip | `find frontend/src -type f` |
| CI | 不存在 | `ls .github` |
| 仓库 | `github.com/IanChenV/biz_km`，**PUBLIC**，0 star，最后推送 2026-12-16 | `gh repo view` |

框架用量的现量（这一组决定简历措辞的上界）：

- LangGraph **真在用**：`services/agent/graph.py` 取 `StateGraph` / `END` / `START` /
  `GraphRecursionError`，`services/agent/state.py` 取 `add_messages`；`add_conditional_edges`
  四处。但 `compile_agent_graph` 落的是 `compile(checkpointer=None)`，是显式定案不是遗漏。
- **两枚声明了却零 import 的依赖**：`langchain-milvus`、`langchain-community`。
  判据要含函数内延迟 import 那两种形状，否则漏判。
  **2026-12-19 这曾是四枚**：`langchain-mcp-adapters` 与 `mcp` 自 2026-12-20 起在 `src/` 有 import
  （前者是两处函数内延迟 import，后者只在 `TYPE_CHECKING` 段，运行期真 import 在夹具
  `tests/mcp_demo_child.py`）。**罪名撤掉不等于能力成立**——新包在 `src/` 零生产调用方。
  这条仍直接决定「MCP」在简历里能写到什么程度，见第四节 B 层第 10 条。
- 检索侧三个可引用的常数：`services/retrieval/config.py` 的 `RRF_K = 60` /
  `CANDIDATE_WIDTH = 50` / `HNSW_EF_SEARCH = 64`，`rerank` 后截 `top_n = 5`。

---

## 二、总判：这是一个三档分裂的项目

它不是一根均匀的成熟度标尺，是三条严重不同步的轴。

**后端治理轴 = L4。** 多租户隔离、权限判定单点、审计落库、统一失败控制、可重建派生索引、
迁移双流离线比对、按数量钉的 AST 提交点配额表。这一轴超过多数中小厂的真实生产系统。

**AI 能力轴 = L2.5。** 两处硬事实：

1. Agentic 图**零生产调用方**。`api/chat.py` 导的是
   `from ..services.generation import answer as run_answer`（P4 固定管线）并在请求体里调它；
   `graph.py:build_runner` 在 `src/` 除自身定义与 docstring 外无人调用；`AgentNodes` 只在
   `tests/test_agent_nodes.py`、`tests/test_agent_graph.py`、`tests/test_mainline_lite.py`
   三处被构造过——**没有生产装配函数**。`api/identity.py` 的注释自己写着「那张图没有路由」。
2. 检索质量从未在真嵌入 + 真语料上量过一次（见第五节短板 1）。

**交付运维轴 = L1.5。** 无 CI、无部署证据、无 `/metrics`、无告警、无跨进程 tracing。
所有绿灯目前只有开发机这一台能证明。

**结论一句话**：问题不是做得不够多，而是**最该被 AI 岗面试官看到的那一格，恰好是唯一没跑过的那一格**。

---

## 三、技术能力评估

| 维度 | 分 | 代码依据 | 主要缺陷 |
|---|---:|---|---|
| Agent 架构 | 6.5 | `agent/graph.py:compile_agent_graph` 真 LangGraph 四节点 ReAct 形环，`route_after_decide` / `route_after_evaluate` 条件路由；`evaluate.py:judge` 三重预算（配额 / 步数 / 墙钟）+ `AgentRunner.run` 在图外补跑 finish 并预填 `STEPS_EXHAUSTED`；`state.py` 用 `add_messages` reducer，历史收缩走 `remove_oldest_round` 返回 `RemoveMessage` | 零生产接线；`checkpointer=None` 故无 interrupt / 无 HITL / 无跨调用恢复；无多 Agent；**没有任何真环境档碰过这张图** |
| RAG 技术深度 | 6.5 | BM25 走 Milvus 原生全文 + jieba（`vectorstore/schema.py` 的 `Function(chunk_bm25)`），非 ES 非自建；**刻意弃用 native hybrid_search**——Lite 实测它静默吞顶层 filter，会召回他租户行；改双路独立 `.search()` + 客户端 RRF（`retrieval/fuse.py:fuse`，按到达序不按 distance，两路方向相反）；**全量候选重排后才截 top_n**（先截再排等于混检收益作废） | query 侧优化完全为零（无 rewrite / multi-query / HyDE / 意图分类 / 同义词）；parent-child 三层骨架在但引擎从不赋值、检索零消费；PDF 无 OCR、双栏未处理 |
| Tool Calling / MCP | 6.0 | `tool.py:ToolSpec` 自建 JSON Schema 子集（只收三标量）+ 注册期 `__post_init__` 与运行期 `ToolSpec.select` 两层闸；三类失败分支独立且可回灌；`reflow.py:run_one` 钉「声明 N 条必回灌 N 条 tool message」 | 工具那一跳现在有 `llm/tool_attempt.py` 的超时 / 重试 / 熔断信封（2026-12-19 起，走的是模型侧同一个入口，不是第二套机制），折码 `tool_timed_out` 与 `tool_unavailable` / `steps_exhausted` 三档不互顶。**但只到替身级**：真上游那一档从未真触发过一次，且超时是协作式的——真挂住的 RPC 仍由它自己的传输超时兜；**工具级熔断在生产里是惰性的**（每请求新建一张图，唯一真 breaker 构造点在 `processes/worker.py`）；幂等只在同问答内 `state.py:call_key` 去重，不是下游幂等键 |
| Memory | 5.0 | `qanswer/records.py:recent_turns` 近 `HISTORY_MAX_TURNS=6` 轮真回灌进 `generation/prompt.py:build_prompt`，降序取升序回、孤儿半轮跳过、脏 role 抛 409，挤掉记 `dropped_history` 降级码——**存了且真用了** | 无长期记忆、无摘要压缩、无过期回收、无跨会话召回 |
| 工程化 | 9.0 | `workers/claim.py:claim_next_jobs` 真 `FOR UPDATE SKIP LOCKED` + `populate_existing`，900s 租约，`heartbeat.py` 独立连接；`settle.py` 四通道结算；`runner.py:_is_permanent` 按异常类而非 HTTP status 判永久失败 | 索引侧漂移只报不修：`evaluation/reconcile.py` 报 `DRIFT` 后无自动补排通路（`dispatch_acl_change` 在评测与工具树零调用方） |
| 数据与存储 | 8.5 | 约 20 表，Alembic 0001→0007 线性 + 两流离线 DDL 比对；组织树走 `department_closure` 闭包表；「MySQL 唯一真相」有兑现点（激活只写 MySQL 两列；`vectorstore/client.py` 五处 query 全 Strong 且按 AST 钉数） | `label` / `label_assignment` 零写者——「导入时打的标签」从来没有生产通路；`feedback` 表零写者 |
| 稳定性与安全 | 7.0 | `llm/{classify,policy,call,breaker}` 单点失败治理，熔断按 `(model, 失败族)` 分桶 5/10/半开 30→300s；`stream_started=True` 后 `is_retryable` 全表关闭；scrypt `n=32768,r=8,p=1` + 每支拒登恰好一次 dummy scrypt 做时序均等防枚举；身份四道闸结构封死「模型编 user_id」 | **限流零机制**（`grep -rn "raise RateLimitedError" src/` 为 0，登录每发付 0.074s scrypt）；口令复杂度零（只有长度策略）；`api/jobs.py` 与 `api/documents.py` 的 by-id 读只到租户边界未到 owner；死锁整族只写判据未量交错 |
| 可观测性 | 6.5 | `core/observability.py:emit` 六类事件单发射器，非标量整条拒发 + warning；request_id 经 structlog contextvars 单进程贯通；`agent/ledger.py:record_tool_traces` 是 `audit_log` 首个也是唯一写者 | 无 `/metrics`、无告警、无跨进程 tracing；**`audit_log` 零读端**——工具轨迹写了但没人看得见；`record_tool_traces` 自身也无生产调用方 |
| 测试 | 9.0 | 6315 发 / 98%；`tests/stubs.py` 是 RPC 契约桩而非返回值桩（`IndexStub` 只认三条全锚定 filter 正则，认不出直接 `AssertionError`）；AST 分层闸群；`tests/server_gate.py` 门控本身受审 + `EXPECTED_SERVER_MODULES` 防「删了真栈用例文档还写已跑」 | 无真浏览器 E2E（`make test` 全绿对前端零证据力，没有一行代码读到 `.vue`）；`*_mysql.py` 不进任何名单，删光也不会红 |
| 效果评估 | 4.0 | `evaluation/metrics.py` 有 recall@k / precision@k / hit@k / MRR / nDCG@k + RankMovement；金标闸两段式钉法（`EVAL_GOLDEN_REVISION`，字面值红必须人判方向后整表重抄）；六个上游探针退 0 拿到真读数 | **金标 8 用例全跑在 `StubEmbedder` 上**（向量共线 ⇒ dense 路与问句无关、`recall` 恒 1.0、`structural` 恒 0）；语料仅 31 索引行；`docs/QA.md` 12 问标注零评测落点；`sweep.py` 量具在位但从未产出敏感性读数 |

**加权总评**（权重取 `ai-agent-resume-expert` 第四节表）：

```
Agent 架构 20×6.5 + RAG 20×6.5 + Tool/MCP 15×6.0 + 工程化 15×9.0
+ 数据存储 10×8.5 + 稳定安全 10×7.0 + 测试评估 10×6.5 = 70.5 / 100
```

拆开更有意义：**工程侧均值 8.6，AI 侧均值 5.5**。短板不在工程质量，在「AI 效果证据」与
「AI 能力是否落到产品面」。

评分是工程能力参考，不等于录用概率。

---

## 四、已经完成的点（按证据强度分三层）

混层表述是本仓明令禁止的形状（记忆 `verification-claims-must-be-scoped.md`）。

### A 层：已真跑——可以当证据摆出来的

1. **真异步作业体系**：`FOR UPDATE SKIP LOCKED` + 租约 + 心跳独立连接，真 MySQL 三进程 24 作业
   **零重复领取**（读数在 `docs/progress/p6-round4.md`）。
2. **一致性窗口真量**：真 milvus v2.6.8 standalone，撤销方向 114–287ms（中位约 193ms），
   Strong 首读 24/24 最新值。这条驱动了一次**既有生产读路径**的修复（五处 `query` 全改 Strong）。
   读数在 `docs/progress/p6-round1*` 与 `.claude/rules/evaluation.md`。
3. **五个上游探针退 0**：embedding 批量上限 20 / 21 被拒（二分定位，与官方文档逐字对上）；
   `probe_chat_model` 两通退 0 后把默认档换成 `qwen3.8-flash`，问答链第一次在真上游跑通；
   token 估算器中文高估 1.31 / ASCII 低估 0.73–0.81，**并据此就地推翻了 `.claude/rules/chunking.md`
   里自己写过的旧口径**；首字 TTFB 1.298–1.866s；`probe_llm_judge` 三轴都有判别信号。
4. **两条端到端真栈串链**（`make up-local-stack` 四样齐）：上传→六 kind 作业→激活→引用→软删；
   引导 CLI→登录→建树建人→手种库→上传→授权→召回→停权撤票→登出。读数以「三通 / 四发」记在
   `docs/progress/p6-round5.md` 与 `docs/progress/p7-round2.md`。
5. **自建登录 + 服务端会话 + 名册写端 + CLI 冷启动**：真 MySQL 8.4 九发 + 六发，含「引导完真登进来、
   再建出一枚 `kb_admin`」与并发停权那一格。
6. **知识库读写四枚端点**（真 MySQL 十发）与**问答历史两枚读端**（真 MySQL 十六发）。
   注意：两通都**不经 HTTP**，走服务层与 ORM 直调，所以它不构成界面那一档的证据。
7. **API 文档对拍**：28 枚端点与运行时路由树 + AST 错误码双向对拍（`tests/test_api_docs.py`）。
8. **一条新的库侧事实进规矩 15**：一致读视图冻在第一句**触表**一致读上，`select 1` 建不出视图；
   于是「INSERT 撞 1062 → 普通读复核」这套补偿形状在视图早于对手建立时必然复核到空。
   锚在 `tests/test_knowledge_bases_mysql.py`。

### B 层：已交付、只到替身级——可以讲实现，不能讲效果

9. **Agentic 工具图**：LangGraph 四节点 + 四道身份闸 + 审计写者 + `AgentNodes` 生产装配函数
   尚不存在。`README.md`「现在能跑什么」那节自己标的就是「已交付」而非「已真跑」，
   这个自律是资产，面试要保住。
10. **MCP 桥**：`agent/mcp.py` 四百行量级（写「N 行」这种数会随 docstring 自己变旧，
    要就现量 `wc -l src/kb/services/agent/mcp.py`），安全设计一流——默认全拒精确全名白名单、先筛后转、
    转换期复用注册表同一套判据（不另写一遍）、出入各设一道闸、`strip_record_marks` 防远端正文
    伪造「【来源】」冒充两条库引用。**「未连任何真 server」与「`src/` 零 import」两句自 2026-12-20 起假**：
    那天新建 `services/mcp/stdio.py`，在一条真 stdio 子进程会话上量到 38 格往返
    （`tests/test_mcp_stdio.py`，对手件 `tests/mcp_demo_child.py` 是真 FastMCP）。
    **但档位仍是这一层，不是那一层**：只到**进程级**（对手件本仓自写）、`src/` 侧零生产调用方
    （`grep -rn "services\.mcp" src/ --include="*.py"` 现量 0）、管理端一格没有。
11. **七面 Web 界面** + 同源 `StaticFiles` 挂载：`make frontend-build` 绿 + 四道读源码文本的
    对拍闸。真浏览器只人工开过一次 Chrome（那次抓到 `<a-form>` 缺 `:model` 致提交零请求，已补闸）。
12. **问答流式端点 `POST /v1/chat/stream` 是真跑过的**（真栈五帧逐块外吐，`docs/progress/p6-round3.md`
    步 P）——但走的是固定管线那半，不是 agent 图。

### C 层：有骨架没通路——今天一个字都不能主张

13. Parent-Child Retrieval：`ChunkDraft.parent_ordinal`、`Chunk.parent_id`、
    `indexing/chunks.py:_resolve_parents` 三层俱在，但切分引擎从不赋值、检索零消费。
14. `label` / `label_assignment` 权限半边：两张表零写者。
15. `feedback` 表零写者；`audit_log` 零读端。
16. **Redis 是死件**：容器在 compose 里跑、`redis_url` 在 `Settings` 里，代码零客户端。
17. `REINDEX_ALL` 这个 `JobKind` 既无 handler 也无生产者。
18. 主体缓存与 `CacheScope` 四档：零消费者。

---

## 五、最重要的技术短板（按「面试一枪打穿」的概率排序）

### 短板 1（唯一致命）——AI 效果零证据

面试官问「你的检索准确率多少」，今天的诚实答案是**给不出数**。金标闸的 `recall` 恒 1.0 是替身
向量共线的算术结果；语料只有 31 行；真实业务标注（`docs/QA.md` 12 问，覆盖精准检索、多条件组合、
跨文档、例外规则、金额区间、拒答、SLA 判断、权限流程）**一条都没接进评测**。

这一格不补，第三节的 L4 治理分一分都换算不成 AI 岗的 offer。

### 短板 2——Agent 图没有生产调用方

「Agentic RAG」是简历标题词。今天 HTTP 问答走固定管线，图只在测试与探针里活过。被问
「agent 相对固定管线的线上收益是什么、P99 多少、什么条件下走 agent」——三问全无解。
缺的不只是接线：`AgentNodes` 没有生产装配函数，所以要新写一段装配并处理「一格两读」的替身义务
（`api/wiring.py:make_decision_client` 的 docstring 已经把这件事点出来了）。

### 短板 3——工具级可靠性三层全空

无每工具超时、无重试、无熔断。`.claude/rules/agent.md` 定案 5 拒用 `ToolNode(handle_tool_errors=True)`
的理由（兜住后熔断不记、降级码不发，失败被洗成内容）在面试里是**一等好的洞察**，但拒了自带机制
之后自己没补等价机制——面试官下一句就是「那你自己怎么做的」。这是「知道坑」与「填了坑」的距离。

### 短板 4——MCP 只能算半件（2026-12-20 换了一半的理由，判定不变）

转换语义真写了且写得好。曾列的四样空白里，**连接与发现在那天有了 stdio 那一半**——
`services/mcp/stdio.py` 真起子进程、真握手、真 `tools/list`，38 格跑在默认门禁里。
剩下三样仍零实现：**健康检查、`tools/list_changed` 热更新、鉴权**（外加 `streamable_http` 传输
与任何**非本仓自写**的 server）。更要命的是**它没接进任何东西**：`src/` 里零生产调用方，
所以「agent 一次问答连了几次 MCP」这句话今天只有代码形状、没有读数，管理端也一格没有。
JD 明写「理解 Function Calling / MCP 的边界」，所以简历仍只能写
「设计了 MCP 工具接入的安全转换层（默认全拒白名单 + 双向往来消毒），并在真 stdio 子进程上验过它」，
**不能写「实现了 MCP 能力」**——「验过」那三个字的射程是进程级，写之前要把这句一并带上。

### 短板 5——交付运维证据链断裂

6315 发绿只有本机可证明。无 CI、`make frontend-build` 不在任何门禁里、无部署产物、无 metrics。
JD 不会明写 CI，但「可他人复现的绿」是 L3 与 L4 的分界线本身。

### 短板 6——长期记忆与上下文压缩

JD 原话点名「短期会话、长期记忆、摘要压缩等机制的实践经验」。近 6 轮回灌是真的，后两个词
今天一个都不成立。

---

## 六、本轮未做，以及不能主张的东西

- 未重跑基线（工作树不独占，见开头）。
- 未量交错：死锁整族按本仓裁决只写判据。任何一句都不构成「死锁已排除」。
- 不主张生产可用性、不主张答案质量真值、不主张线上延迟分位。
- 一处工作树内的凭据形状已单独口头提示，**不在本文复述位置与内容**。

升级路线、价值成本排序与第一阶段任务见 `resume/project-roadmap.md`。
