# 项目整体分析

生成日期：2026-12-19。口径来源：`ai-agent-resume-expert` §3 第一阶段（项目深度扫描）+ §4 输出契约。
配套：`resume/project-diagnosis.md`（评分与短板）、`resume/project-roadmap.md`（升级路线）、
`resume/technical-highlights.md`（亮点与代码依据）、`resume/jd-match.md`（岗位匹配）、
`resume/interview-questions.md`（面试训练）。

**本文的一条硬规矩**：全仓状态一律分三档写，不允许混层表述。

- **已真跑** = 在真 MySQL 8.4 / 真 Milvus standalone / 真 RustFS / 真百炼上游上拿到过带日期的读数。
- **已交付** = 代码 + 用例落住、五道门禁绿。对真依赖零证据。
- **骨架在、通路无** = 数据结构或配置项存在，但没有生产者或消费者。这一档在简历里**不写**。

---

## 一、项目定位

企业级知识库 RAG 服务：多租户、带权限模型、可审计、可随时重建索引的内部问答系统。

业务问题不是「能不能问出答案」，而是三件更硬的事：

1. **权限边界必须在召回那一刻就生效**，而不是召回后过滤——因为一旦被引用的正文进了 prompt，
   越权已经发生。
2. **答案必须可追溯到来源**，且来源必须是真的（不能是模型编的引用角标）。
3. **上游模型是会坏的**（超时、限流、内容审核、额度耗尽），坏了之后系统要给「降级但不静默」的答案，
   而不是 500 或者一段看不出可信度的文字。

用户对象是企业内部员工（按自建组织树定身份与可见范围），不是公网 C 端。

## 二、技术栈（只列实际有 import 的）

| 层 | 选型 | 备注 |
|---|---|---|
| 语言 / Web | Python 3.13、FastAPI、Pydantic v2 | 全同步数据库通路 |
| 真相源 | MySQL 8.4、SQLAlchemy 2（同步）、Alembic 0001→0007 | MySQL 是唯一真相源 |
| 向量索引 | Milvus（pymilvus），维 1024，HNSW `M=16 / efC=200` | 派生索引，可随时重建 |
| 中文分词 | jieba | 与 Milvus 原生 BM25 全文索引配合 |
| 模型编排 | LangGraph 1.x（`StateGraph` / `add_messages` / `RemoveMessage` / `GraphRecursionError`） | 见下方「框架用量现量」 |
| 上游 | 阿里云百炼（DashScope compatible-mode）：chat / embedding / rerank 三节点 | 单一入口封装 |
| 文档解析 | python-docx、openpyxl、pdfplumber、markdown | 四格式适配器 → IR |
| 可观测 | structlog（contextvars） | 六类事件单发射器 |
| 前端 | Vue 3 + Ant Design Vue 4 + Vite + vue-tsc | 同源 `StaticFiles` 挂载（`KB_WEB_DIST` opt-in） |
| 安全 | scrypt `n=32768,r=8,p=1`、SHA-256 令牌摘要、HttpOnly cookie + double-submit CSRF | |

**框架用量现量（这一组决定简历措辞的上界）**：

- LangGraph 真在 `src/` 四处 import，但 `compile_agent_graph` 落的是 `compile(checkpointer=None)`
  —— 这是显式定案不是遗漏，所以**没有** interrupt / Human-in-the-loop / 跨调用恢复。
- **两枚在 `pyproject.toml` 声明、全仓零 import 的包**：`langchain-milvus`、`langchain-community`。
  判据要含函数内延迟 import 那两种形状，否则会漏判。
  **这条 2026-12-19 曾是四枚**：`langchain-mcp-adapters` 与 `mcp` 从 2026-12-20 起在 `src/` 有 import
  （`services/mcp/stdio.py`——前者是两处**函数内延迟 import**，后者只在 `TYPE_CHECKING` 段，
  运行期真 import 在 `tests/mcp_demo_child.py`）。**所以「声明了没用」这个罪名从 MCP 那两个包上撤掉了，
  但没有换成「MCP 已接进链路」**——`grep -rn "services\.mcp" src/ --include="*.py"` 现量 0，
  新包今天零生产调用方。这条仍直接决定「MCP」在简历里只能写成什么。
- Redis：容器在 compose 里跑、`Settings.redis_url` 存在、**代码零客户端**。属于第三档。

## 三、架构与数据流

```
写路径   上传 → parsing（四格式 → 结构化 IR）→ chunking（只读 IR，不碰原始文件）
         → indexing（MySQL 落库 → 向量结算）→ Milvus
         MySQL 先行，向量随后；索引坏了重建而不修

读路径   问句 → retrieval（dense + BM25 双路独立 search → 客户端 RRF → rerank → 截 top_n）
         → ACL 判定（唯一一处）→ generation（引用角标 + 拒答）
         编排可选两支：固定管线（生产 HTTP 在用）／LangGraph 四节点图（已交付，零生产调用方）

异步面   6 种 JobKind → worker（FOR UPDATE SKIP LOCKED 领取 + 900s 租约 + 心跳独立连接）
         → 四通道结算

权限面   自建组织树：department / department_closure / department_membership
         标签那一半 label / label_assignment 至今零写者（第三档）
```

**分层铁律**（这是本项目工程性的主要体现，也是被 AST 门禁执行的那几条）：

- `chunking` / `parsing` / `evaluation` 是纯函数层，签名里不得出现 `Session` 与 ORM 模型。
  `evaluation` 那一条有真门禁（`tests/test_eval_layering.py` 按 AST 执行），
  另两处靠 review——这条差别要在面试里说清，不能笼统说「都有门禁」。
- 权限判定只住 `services/acl`，检索/问答/后台一律调它，不允许各自拼过滤条件。
- 上游调用只有一个入口 `llm/{classify,policy,call,breaker,wiring}`（向量在 `embeddings.py`，
  工具决策环在 `toolcall.py`），调用点不许自拼 try/except + sleep，也不许引入第二个 vendor 客户端。
- 事务提交点由**三张 AST 配额表按数量钉**：应用侧那张恰好四处——请求路径上两处，另两处是
  「没有请求、走不到 `get_session`」的一次性通路（引导 CLI 与评测探针各一处，各给 1 不给 2）；
  worker 侧全在 `workers/`、入口的事务形状按文件点名。改配额表等于重新裁决事务边界。

## 四、模块分析

| 包 | 职责 | 今天真实的强度 |
|---|---|---|
| `core/` | 配置、DB 同步通路、错误信封、可观测发射器、凭据原语 | 强。`Settings` 构造期做跨字段矛盾校验 |
| `db/models/` | 约 20 表 ORM，含 `ondelete=` 29 处（CASCADE 16 / SET NULL 12 / RESTRICT 1） | 强 |
| `services/parsing/` | 四格式适配器 → IR；正文渲染只走 `node_lines` | 强；无 OCR，双栏未处理 |
| `services/chunking/` | 切分 / 渲染 / 合并；金标准指纹守口径 | 强；token 是估算不是计费 |
| `services/indexing/` | 写路径 reconcile、向量半边的顺序与结算、`inventory.py` 真相源清单 | 强 |
| `services/acl/` | 主体集物化、`principal_ref` 唯一串法、六条定案、派发与滞留 | 本仓最强的一族 |
| `services/retrieval/` | 双路 + RRF + rerank + 预算常量 | 中上；query 侧优化为零 |
| `services/generation/` | 流式预算、引用角标、失败分派、两条早期拒答也进答案账 | 强 |
| `services/agent/` | LangGraph 图、四道身份闸、审计、MCP 桥、三重预算判定 | 已交付级，**零生产调用方** |
| `services/ingest/` + `workers/` | 状态迁移表按写者点名、四跳键形状、领取/心跳/结算 | 强，且真库跑过 |
| `services/roster/` | 名册写端（部门只能建，无改写与删除通路） | 中 |
| `api/` | 28 枚端点、身份接缝（三档 `IDENTITY_SOURCE`）、统一信封 | 强 |
| `llm/` | 失败分类、策略、调用、熔断、接线、向量、工具决策 | 强 |
| `vectorstore/` | schema、client（五处 query 全 Strong）、filters | 强 |
| `evaluation/` | 指标、语料、金标闸、对账内核、扫参、judge 判据 | 量具齐，真读数欠 |
| `tools/` | 六个带凭据探针（退 0/1/2 三态处方），5,266 行 | 强，五个已退 0 |
| `frontend/` | 七面全进 router | 替身级 |

## 五、功能实现情况

### 已真跑（可以当证据摆出来）

- **异步作业体系**：真 MySQL 三进程 24 作业零重复领取。
- **Milvus 一致性窗口**：撤销方向 114–287ms（中位约 193ms），Strong 首读 24/24 最新值；
  这组数驱动了一次**既有生产读路径**的修复（五处 `query` 全改 Strong）。
- **上游探针**：embedding 批量上限 20 可用 / 21 被拒（二分定位，与官方文档逐字对上）；
  七个白名单维度全接受；chat 真跑通后默认档换成 `qwen3.8-flash`；token 估算器中文高估 1.31、
  ASCII 低估 0.73–0.81；首字 TTFB 1.298–1.866s；judge 三轴都有判别信号。
- **两条端到端真栈串链**：上传→六 kind 作业→激活→引用→软删；
  引导 CLI→登录→建树建人→手种库→上传→授权→召回→停权撤票→登出。
- **自建登录 + 服务端会话 + 名册写端 + CLI 冷启动**：含「引导完真登进来再建出一枚超管」与并发停权。
- **知识库读写端点**（真 MySQL 十发）、**问答历史读端**（真 MySQL 十六发）。
  注意：两通都不经 HTTP，走服务层与 ORM 直调，所以**不构成界面那一档的证据**。
- **问答流式端点 `POST /v1/chat/stream` 真跑过**（真栈五帧逐块外吐）——但走的是固定管线那半。

### 已交付、只到替身级（可以讲实现，不能讲效果）

- **LangGraph Agentic 图**：四节点 ReAct 形 + 条件路由 + 三重预算 + `AgentNodes` 生产装配函数
  尚不存在（只在三份测试里构造过）。
- **MCP 桥**：四百行量级安全转换层（现量 `wc -l src/kb/services/agent/mcp.py`；默认全拒精确全名白名单、先筛后转、转换期复用注册表同一套判据、
  出入各设一道闸、`strip_record_marks` 防远端正文伪造来源标记）。验证分两批：**2026-12-10** 那份用
  内存假 session 驱动真包；**2026-12-20** 起在一条真 stdio 子进程会话上有 38 格往返读数
  （`tests/test_mcp_stdio.py` + `tests/mcp_demo_child.py`，传输层新建在 `services/mcp/`）。
  **但它只到进程级**：对手件是本仓自己写的 server，且这一层在 `src/` **零生产调用方**——
  既没接进 agent 图也没接进 HTTP，管理端一格没有。
- **七面 Web 界面** + 同源挂载 + 四道读源码文本的对拍闸；真浏览器只人工开过一次 Chrome。
- **统一失败控制、ACL、对账内核、审计写者**：代码与用例在位，跨真依赖的端到端组合读数部分欠。

### 骨架在、通路无（本文列出以求自洽，简历不写）

Parent-Child 三层字段俱在但引擎从不赋值、检索零消费；`label` / `label_assignment` 零写者；
`feedback` 零写者；`audit_log` 零读端；Redis 零客户端；`REINDEX_ALL` 这个 kind 既无 handler
也无生产者；主体缓存与 `CacheScope` 四档零消费者。

## 六、质量与验证体系（本项目最不寻常的一层）

| 项 | 读数 |
|---|---|
| 规模 | `src/kb` 53,609 行 / 28 包；测试 224 份 / 约 4,655 个 `def test_` |
| 门禁 | `make test` 6315 passed / 28 skipped / 覆盖率 98%（台账 2026-12-19 读数） |
| 真依赖档 | 18 份 `*_mysql.py` + 8 份 `*_server.py`，全部有带日期读数 |
| 门控 | `tests/server_gate.py:module_gate` 判「配了没有」不判「连得上没有」，且门控本身受审；`EXPECTED_SERVER_MODULES` 防「删了真栈用例文档还写已跑」 |
| 替身设计 | `tests/stubs.py` 是 RPC 契约桩而非返回值桩（只认三条全锚定的 filter 正则，认不出直接 `AssertionError`） |
| 前端 | `make frontend-build` 绿 + 四道对拍闸；但不在 `make test` 内，也无 CI |
| 文档 | `docs/api.md` 与运行时路由树 + AST 错误码双向对拍（`tests/test_api_docs.py`，28 枚端点） |
| 进度 | `docs/progress.md` 索引 + 每轮一份台账，结论分「已交付 / 已真跑」两栏 |

**一个必须如实说的结构性事实**：`make test` 全绿对前端零证据力（没有一行代码读到 `.vue`），
且 `make frontend-build` 不在任何自动门禁里。所以「测试很硬」这句话的范围要自己划出来。

## 七、项目规模与状态

188 commits，2026-12-07 至 12-19（13 天），当前分支 `feat/p8r1-web-foundation`，
主分支 `main`。无 CI、无 LICENSE。仓库公开。

**结论一句话**：后端治理面已达到甚至超过多数中小厂真实生产系统的严格度；
AI 能力面（效果证据、agent 是否落到产品面）落后一个档，且这是**同一件事的两面**——
因为没接线所以没读数，因为没读数所以无法证明接线的价值。
