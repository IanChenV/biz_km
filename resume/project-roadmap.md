# 项目升级路线与第一阶段任务

配套文件：`resume/project-diagnosis.md`（诊断、评分、短板依据在那份）。
路线日期 **2026-12-20**（上一版 2026-12-19；被现量兑现或否证的条目在第一节说明）。
目标岗位：深圳 20K~30K 中高级 AI Agent / RAG 开发工程师。

排序原则（本版换了一句）：上一版是「把工程分兑换成 AI 证据」，前提是**证据还不存在**。
今天证据存在（三通退 0 的真嵌入基线、六发真栈 agent 对照、十七发审计真库），
所以杠杆换了：**让已有的证据具备分辨力，并让它对产品面可达**。
仍然只按「能否改变面试官的判定」排，不按技术新奇度排。

---

## 一、上一版路线的兑现账（先清账，否则排序表是假的）

| 上一版条目 | 今天 | 证据档位 |
|---|---|---|
| 阶段 1 任务 1 真嵌入 + 真语料评测基线 | **已交** | 三通退 0 带日期；但被本仓否证为「回归哨兵」，见短板 1 |
| ↑ 同一任务的第二档（换成分辨力表） | **已交（2026-12-21，七步全落位）** | 上一行是 2026-12-20 版那笔账，**保留不删**。现量：`--reranker bailian` 那一通消融 recall 0.8854 / 0.8854 / 0.8698 / **0.9323**（第一组四列不全为 1.0 的数），窗 50 / 索引 849 行 = **覆盖 5.9%**，硬负例命中 23 / 26 / 28 / 24；恒等档另三通把身份从两档补到**三档**（新增 `partial`，16 发里 12 发有可见期望、隐身 12 格、`漏回` 0）。验收句那句「三个身份各一份」从此有读数——**而它原先登记的原因（语料缺可见范围维）是假的**，卡点在 `seed_world` 不读那一维。台账 `docs/progress/p8-round3.md` 格 1~6 |
| 阶段 1 任务 2 agent 图接进 HTTP + 生产装配函数 | **已交** | 装配点 `services/agent/assembly.py`，消费点 `api/chat.py`；**界面不可达**——**而这句从 2026-12-22 起不再覆盖当下**，按下一行读 |
| ↑ 同一任务的第二档：四·任务 2「agent 档在产品面上可达且不劣于固定管线」 | **已交（2026-12-22，二十格）** | 分五段交：①**契约**（`meta` 帧四键 → 五键，新增服务端回的 `chain`；三枚锚翻向在 `tests/test_agent_flow_server.py` 等）②**前端**（问答面可选档位、元信息格读服务端 `chain` 而不是客户端 `mode`；替身层 `dev/streamFixtures.ts` 把两档译成真 SSE 字节）③**真栈 GREEN**（`tests/test_agent_flow_server.py` 七发 `7 passed`，隔离栈真 MySQL + RustFS + Milvus standalone + 真百炼）④**§9 分档读数**（首字 TTFB 中位 fixed 1.610s / agent 2.417s，生成段 0.290 / 0.305 持平，工具跳数 0 对 1——故「不劣于」只能按**分解**说不能按墙钟说）⑤**§8 真浏览器**（六发、正文增长 35 / 46 次、零 console error）与**收口基线** `6919 passed / 32 skipped / 191 warnings / TOTAL 17960 · 402 · 98%`（独占 worktree，带 `--cov` 全库）。**验收两句的兑现程度按此读**：「可达」到契约 + 替身 + 真栈三级；「不劣于」在延迟分解上成立、在**质量**上既不成立也不被否证（两档引用同为 5 条，这组数分不开质量）。**仍欠的四样都不是接线**：§11「什么请求该走 agent、判据是什么」零实现（产品判断）；`acl_version` 在界面被画成一枚已丢精度的整数（需契约层裁 int 还是 string）；第五样前置「这条库上没有第二个常驻 worker」至今无闸；**本任务 §3 第 2 步那句「不能顶码」未兑现**——agent 侧摘决策历史发的是 `tool_output_truncated` 而不是 `history_dropped`（收口对账在册：台账 格 20 §7）。台账 `docs/progress/p8-round3.md` 格 9~20 |
| 阶段 1 任务 2 末格 agent 链真环境档 | **已交** | `tests/test_api_agent_mysql.py` + `tests/test_agent_flow_server.py` 六发 |
| 阶段 2 第 4 项 每工具超时 / 重试 / 熔断 | **已交** | 替身级两发；真上游零触发。**本行原写「HTTP 路径熔断惰性」——2026-12-21 四·任务 4 已把它接上（见下一行），那句从此不再覆盖当下** |
| ↑ 同一项的第二档：四·任务 4 熔断接进 HTTP 装配点 | **已交（2026-12-21，替身级）** | `create_app` 装配进程级 `CircuitBreaker`，`api/chat.py` 递给 `build_agent_nodes`，`api/ops.py` 第⑤区读它（**`create_app` 参数名集合一字未改**，绕法从「加缝」换成「读把手」）。验收那两发在 `tests/test_api_agent_breaker.py`，判据是**网关计数**而不是响应帧。**接上之后量到三条**：`allow()` 生产零调用点 ⇒ 半开并发不封顶、窗口永不翻倍、`probes_in_flight` 恒 0；`llm/call.py` 口径 2 那句「接了并发调用方时要重新权衡」的触发条件今天到点（登记未裁决）；`docs/api.md` 与 `api/ops.py` 那句「五区不是同一瞬间，因为作业正在被领走」是上一册真库读数已否证而从未回写的假话（本格一并改口）。台账 `docs/progress/p8-round3.md` 格 10 |
| 阶段 2 第 5 项 MCP 最小真通路 | **已交（进程级）** | 38 格真 stdio 往返；零生产调用方 |
| 阶段 2 第 6 项 `audit_log` 读端 + 轨迹可见性 | **已交（两半）** | 读端 + 界面两面 + 真 MySQL 十七发；问答面入口未交 |
| 阶段 2 第 6a 项 MCP 管理端 | **未交** | 一格没有 |
| 阶段 3 第 7 项 CI | **定义已落且首通 green（2026-12-21 同日两次改口）** | `.github/workflows/ci.yml` 四枚 job（backend / frontend / 常驻 teeth / 定时真 MySQL）。**本行第一版写「未交 / `.github` 不存在」，第二版写「定义已落而 runner 零读数」——两句都已作废**：四道门禁早已存在，本格只是搬上去，而 `main` 上现已有一通 completed/success 的 run（`frontend` 28s / `backend` 6m17s / `gate-teeth` 43s 三枚 green、`integration-mysql` 按设计 skipped；判据 `gh run list --workflow ci --limit 10` → 恰一行）。**「可分享的绿链接」那一半从此兑现**。剩两个限定：那通跑的是 `main` 的树，feature 分支上的改动从未上 runner（workflow 的 `push` 只列 `main`，判据 `grep -rn "branches:" .github/workflows/ci.yml` → 唯一命中）；且 green 的是**四道**门禁，不是本文别处说的五道 |
| 阶段 3 第 8 项 README 演示资产 | **已交** | 11 图 + 录屏 + curl 流，零断言无门禁 |
| 阶段 3 第 9 项 `/metrics` 等价运维出口 | **后端读端已交（2026-12-21）** | `GET /v1/ops/metrics` 五区快照：替身级 47 发（判据 `uv run pytest tests/test_api_ops_metrics.py --collect-only -q --no-cov` 末行）+ 真 MySQL 8.4 八发。**本行原写「未提交，且当前把工作树弄红了」——两句按当下的树都不成立**（它当时没进 git 是真的，红是文档半边已在同一片未提交改动里补完了；那通读数没记自己跑在哪棵树上，故今天不可复现）。**该项仍有下半**：界面零格（没有 `/ops` 页面）、Prometheus 文本出口 / 时序曲线 / 告警 / 保留期清理一律未做 |
| 阶段 4 第 10 项 query 侧优化 | **未交** | 零实现（不是零接线） |
| 阶段 4 第 11 项 parent-child 接通 | **未交** | 引擎零赋值、检索零消费，现量 grep 为 0 |
| 阶段 4 第 12 项 长期记忆 / 摘要压缩 | **未交** | 零机制 |

**上一版路线的判定被验证了一条**：阶段 1 那两个任务确实把 AI 轴从 L2.5 抬到 L3 下沿，
且它们确实「不做新能力、只做接线与测量」。同时暴露了上一版没写到的一格——
**接线与测量完成后，缺的是「测量本身有没有分辨力」这一层**。所以本版阶段 1 只有一个主语。

---

## 二、四阶段路线

### 阶段 1：让证据具备分辨力、让旗舰能力可达（约 6~8 个工作日）

1. **检索质量表从「哨兵」升级成「分辨力表」**（P0，唯一不可跳过的一格）。
2. **agent 档与固定管线对齐并上界面**：流式 `on_delta` + 消费会话历史 + 前端 mode 切换（P0）。
3. **把工作树修回绿并把五道门禁变成他人可复现的绿**：ops 那格的文档闭环 + CI（P0）。
   **2026-12-21 交到「定义落住而 runner 零读数」，同日再改口成「`main` 上首通已 green」**
   （读数与三个限定在 `docs/progress/p8-round3.md` 格 8 §4，本处不复述以免两处真值源）——
   且「五道」这个数字按今天的 CI 不成立：
   CI 跑的是 lint / type / test / **frontend-build** 四道，`make fmt` 与 `make test-cov`
   没搬上去——`make fmt` 是就地改写文件的（其只读形态本机量出 **17 份文件会被重排**，
   而整树格式化属独立裁决），`make test-cov` 的覆盖率**从来没有闸**。所以搬上去的是
   **四道而不是五道**。分解在 `docs/progress/p8-round3.md` 格 8。
   同批交出阶段 1 的最后一格——**作业失败至今对运维不可见**：`ingest_job.last_error` 一直在写，
   而 `api/jobs.py:_progress_reads` 只交九键并**显式排除**它，无 DLQ、`REJECTED` 只能人工重排。
   在飞的那枚 ops 出口已经补了一半（第①区 `failed` / `rejected` / `stale_running`），
   所以这一格的正解是**把它收完**，不是另开一条通路。

阶段 1 **不做任何新 AI 能力**。理由同上一版，但换了病因：不是「写了没人调」，
而是**「测了但测不出好坏，且调得到但用户到不了」**。

### 阶段 2：把已有机制的射程扩到生产路径（约 3~4 个工作日）

4. **工具级熔断接进 HTTP 装配点**（P1）——机制已在，缺的是跨请求携带状态的那根线。
5. **限流落地**（P1，安全面）——**已交（2026-12-22 格 21，替身级）**：进程内滑动窗落在登录那一跳，
「不暴露公网」从唯一兜法降为第二层兜法（它没被撤销，见任务 5 末段三条逃逸段）。
6. **MCP 接进链路 + 管理端可见**（P1，含上一版 6a）。

### 阶段 3：交付运维面补齐（约 2~3 个工作日）

7. **应用镜像**（无 Dockerfile 这件事在 L3/L4 分界线上，比 `/metrics` 更硬；compose 里只有
   mysql / redis / rustfs 三件依赖，`Makefile` 28 个目标里没有任何 build-image 类目标）。
8. **`LICENSE` / `CONTRIBUTING`**，以及把「声明层比实现层乐观」那一族（本次现量约二十处）
   按**三选一**收口：接上、原地清掉、或在文档里明写未接。
   注意本仓已有标准形状——不删而是钉一条「证明它没被用」的用例（先例
   `tests/test_roster_memberships.py::test_no_production_code_reads_or_writes_the_edge_is_primary_column`）。
9. **审计面补最后一格**：消息行带 `request_id` ⇒ 从问答点进轨迹（**仍未交**）；ops 出口补
   `breaker` 装配（**2026-12-21 四·任务 4 已交**：本行原写「那一格今天恒
   `instrumented is False`」，现在经 HTTP 恒 `true`，`false` 只留给直调不传那条通路）。
10. **`request_id` 进作业 payload**：`grep -rn "request_id" src/kb/workers src/kb/processes` 现量零，
    所以「谁上传的这篇 → 那批作业跑得怎么样」这条链在日志层是断的。
    **这一格是阶段 3 里性价比最高的**：一枚字段换一条真链路，而不是一整套 APM。
11. **模型档位绑定接通**（`KnowledgeBase.profile_id` 写端 + `ModelProfileRecord.is_enabled` 判定）：
    不接通就要在简历里主动把「模型路由」降级成「全局档位 + 按 profile 的兜底链」——
    **降级措辞也是合格答案，假装接通不是**。

### 阶段 4：AI 能力面扩展（阶段 1 全绿之后才立项）

10. Query 侧优化（rewrite / multi-query）——**用阶段 1 的分辨力表证明它有没有收益**，不证明就不留。
11. Parent-child 真正接通（缺赋值与消费两侧，骨架已在）。
12. 摘要压缩优先于长期记忆（它能复用已有的 `dropped_history` 留痕通路；
    长期记忆需要一个新的真值源和一套过期策略——把这句当作设计判断讲，比硬做一版更值钱）。

---

## 三、按招聘价值 × 开发成本排序

| # | 事项 | 招聘价值 | 成本 | 收益比 | 阶段 |
|---|---|---:|---:|---|---|
| 1 | **检索分辨力表**（扩语料 + 硬负例 + 收窄候选窗 + 四列消融） | 极高 | 中 | **最高**：不补它，L4 工程分在 AI 岗面试里兑换不出来；补了它，阶段 4 每一格都有了尺子 | 1 |
| 2 | agent 档流式 + 读历史 + 前端 mode | 极高 | 低 | **最高**：三格都很小，但决定「Agentic RAG」是产品还是标题 | 1 |
| 3 | 工作树修回绿 + CI | 高 | 低 | 高：L3 与 L4 的分界线本身。**「且今天红着」为假**（见任务 3 §1 的现量修正）——真靶子是「绿只对一台机器成立」＋「零 CI」，两样 2026-12-21 各交一半 | 1 |
| 4 | 工具级熔断接进 HTTP 装配点 | 中高 | 低 | 高：把一句「实现了工具熔断」从需要限定改成不需要限定 | 2 |
| 5 | 限流落地 | 中高 | 低 | 高：JD 明写「API 限流」，**「今天零机制」2026-12-22 起为假**——机制已在登录面（替身级），代价是它只在进程内 | 2 |
| 6 | 应用镜像 + `LICENSE` | 中 | 低 | 中高：开源面的最低门槛，且 clone 后第一件事 | 3 |
| 7 | MCP 接进链路 | 中高 | 中 | 中：让「MCP」从两件半成品变成一件成品 | 2 |
| 8 | MCP 管理端可见（连接测试 / 发现清单 / `unused` 放行表） | 中 | 中 | 中：把只有跑过 pytest 的人才信的话，变成面试官点得到的界面 | 2 |
| 9 | 问答面 → 轨迹页入口（消息行带 `request_id`） | 中 | 中 | 中：补「工具轨迹可见性」欠的第二半 | 3 |
| 10 | **作业失败可见性**（把在飞的 ops 那一格收完，含 `last_error` 的只读窄端） | 中 | **极低** | **高**：今天无 DLQ、无任何 HTTP 面读得到「这发为什么失败」；且它是 ops 出口的**第一件真内容** | 1（与任务 3 同批） |
| 11 | **`request_id` 进作业 payload** | 中 | 极低 | 高：「谁上传的这篇 → 那批作业跑得怎么样」在日志层是断的（`workers/` 与 `processes/` 对该词零命中）；**补这一格比接一套 APM 更值** | 3 |
| 12 | **模型档位绑定接通**（`profile_id` 写端 + `is_enabled` 判定） | 中高 | 低 | 中：25K 以上 JD 常写「模型路由」，接通后这句才成立；不接通就必须**主动把简历措辞降级**为「全局档位 + 兜底链」 | 3 |
| 13 | 「声明层比实现层乐观」一族收口（本次现量约二十处，含 `ocr_model` / `RateLimitedError` / Redis / 五枚 `AclTrigger`） | 低中 | 极低 | 中：单格都低，合计是「依赖表与 schema 谁在维护」的印象分 | 3 |
| 14 | 摘要压缩 | 中 | 中 | 中：必须有 1 才有意义（否则不知道压得好不好） | 4 |
| 15 | query rewrite / multi-query | 中 | 中 | 中：**必须有 1 才有意义** | 4 |
| 16 | parent-child 接通 | 中 | 中 | 中：同上，且今天这条链完全不存在（引擎 `grep -c parent` → 0） | 4 |
| 17 | 长期记忆 | 中 | 中高 | 低中：新能力，不解当前致命短板 | 4 |
| 18 | `label` 权限半边写端 | 低中 | 中 | 低：C 层还有一堆同类，别单独做——但注意 `user_principal_refs` **真在读** `label_assignment`，接上写侧即整条通 | 4 |
| 19 | 真浏览器断言级 E2E | 中 | 中高 | 低中：演示资产已交，断言档的边际收益不如 1~3 | 3 之后插队 |

关键路径：**1 → 4 / 14~17**（没有分辨力表，这些格子都无法证明收益）；
**2 → 3 的 CI 那一档才有内容可跑**；6、10 独立可插队。

---

## 四、第一阶段具体任务

### 任务 1：把检索评测从「回归哨兵」升级成「分辨力表」

**1. 当前问题**

`CANDIDATE_WIDTH=50` 打在 56 行索引上等于把全库交回去再排一次，所以四指标恒 1.0 是**算术**。
金标闸跑在 `StubEmbedder` 上（第 0 维 = 正文长度 ⇒ 向量共线），`recall` 恒 1.0 同样不是强度。
两侧都不是「链路很强」，而是「题目太容易」。**没有分辨力的评测无法证明任何后续优化的收益**——
这是阶段 4 全部四格的公共前置。

**2. 业务场景**

员工问「出差三天以上要谁批」。库里同时有《差旅管理制度》第 4.2 条与《费用报销补充细则》第 2 条，
后者写的是「超过 5 个工作日」——**同主题、不同阈值、不同文档**。
今天的窗口宽度下两条都在候选列里，rerank 只要不把它们排反就得分；
真实业务里 badcase 恰恰是「排反了」和「只召回了宽松的那条」。这类题现在**构造上不可能失败**。

**3. 技术方案**

三件事，全在既有骨架内做，不引入新依赖（`ragas` / `deepeval` 有明确退出理由，见第五节）：

- **扩语料**：把 `src/kb/evaluation/policies/` 从 10 篇 / 56 块扩到 **40~60 篇 / 800+ 块**，
  新增文档按「同主题不同阈值 / 例外规则覆盖一般规则 / 跨部门近似条款」三类造，
  使**硬负例在语义空间中天然接近正例**。语料仍住仓内（`docs/data/` 被 `.gitignore` 排除，
  那份不可复现——这是上一轮已登记的债，别再依赖它）。
- **收窄候选窗**：评测档显式传 `RetrievalConfig(candidate_width=..., rerank_top_n=...)`，
  让 `candidate_width` 落在库容的 5%~10%，并把「窗口覆盖率」作为**报告头的一个字段**输出
  ——把上一轮那条否证变成一条闸。
- **消融四列**：`dense` / `sparse` / `+RRF` / `+rerank`，同一批用例各跑一遍，出一张
  「每加一段链路，哪个指标动了」的表。**注意 rerank 现在是恒等替身**：
  要么这一版就把消融档接到真 `BailianReranker`，要么把第四列明确标为「恒等，不计收益」——
  **不能把恒等列写成 rerank 的贡献**（这是本仓规矩 10「码之间不许互相顶替」的同一族）。

**4. 模块设计**

| 落点 | 改动 |
|---|---|
| `src/kb/evaluation/policy_corpus.py` | 新增语料清单与 `POLICY_CASES` 扩容；`_blind()` 派生逻辑不动 |
| `src/kb/evaluation/policies/*.md` | 新增硬负例文档（逐字节抄录集是刻意的，`diff -r` 对拍闸在位） |
| `src/kb/tools/probe_retrieval_baseline.py` | 加 `--candidate-width` / `--ablate` 两枚旗标；`read_case` 接受显式 `RetrievalConfig` 覆盖 |
| `src/kb/tools/retrieval_baseline_read.py` | `WorldFacts` 增 `index_rows` / `coverage_ratio`（已有行数，缺覆盖率）；`report_lines` 增消融四列段；`judge` 增一条**分辨力前置**：覆盖率超过阈值即判 `INCONCLUSIVE` |

**5. 数据结构**

```python
# 示意，不是现有代码
@dataclass(frozen=True, slots=True)
class AblationReading:
    stage: str              # "dense" | "sparse" | "rrf" | "rerank"
    recall: float | None
    hit: float | None
    mrr: float | None
    ndcg: float | None
    hard_negative_hits: int # 期望证据之外、同主题干扰项的命中数

@dataclass(frozen=True, slots=True)
class WorldFacts:
    index_rows: int
    candidate_width: int
    ...
    @property
    def coverage_ratio(self) -> float:      # 报告头，也是判据
        return self.candidate_width / max(self.index_rows, 1)
```

用例标注里要新增一格：`distractor_ids`（已知语义近邻的干扰块）。没有它，
「recall 掉了」与「干扰项更多了」在这张表里同形——正是规矩 10 禁的那一格。

**6. 实现步骤**

1. 先只加覆盖率字段与 `INCONCLUSIVE` 那一支，跑一次现有三通：**预期当场从 OK 翻成
   INCONCLUSIVE**。这一步是整个任务的 RED，它证明新判据有牙齿。
2. 扩语料到 40~60 篇，重跑，记录块数与指纹（`corpus_fingerprint` / `dataset_sha256` 会变，
   按人判方向后 bump，不许顺手改成实际值——`PINNED_FINGERPRINT` 那个机制）。
3. 加 `distractor_ids` 标注与逐用例硬负例计数。
4. 加 `--candidate-width`，把窗口收到库容 5%~10%，重跑取第一组**有分辨力**的数。
5. 加 `--ablate` 四列；同时决定 rerank 列用真模型还是标恒等。
6. 身份档从两档补到三档：需要语料带可见范围维（十篇现在全是「全体员工」）——
   这是上一版验收句「三个身份各一份」欠的那格，补它要**同时**造出有权 sees-more 的部门。
7. 回填台账与 `README.md` 那张表（原表不删，加一行「已被 2026-12-xx 的分辨力档取代」）。

**7. 核心代码**

窄窗 + 消融的调用形状（复用生产链，不自建第二套检索）：

```python
# 示意
cfg = RetrievalConfig(
    candidate_width=width,      # 显式小于库容
    hnsw_ef_search=max(width, 8),   # __post_init__ 要求 ef >= width
    rerank_top_n=k,
)
reading = read_case(ctx, case, tier=tier, config=cfg, reranker=reranker_for(stage))
```

`judge` 里那支新前置：

```python
# 示意：把「构造上必过」判成结论不成立，退 1
if facts.coverage_ratio > INCONCLUSIVE_COVERAGE_MAX:
    return Verdict.INCONCLUSIVE   # 「窗口覆盖了 N% 的库，这组数不构成分辨力证据」
```

**8. 测试方案**

- 单元：`retrieval_baseline_read` 的覆盖率算式、`INCONCLUSIVE` 那一支（正对照：宽窗喂进去必须翻档）、
  `distractor_ids` 缺省时的向后兼容。
- 结构：`tests/test_tools_probe_retrieval_baseline.py` 现有 93 发为基座，新增「窄窗下 recall 必须
  小于 1.0 至少一格」的**反饱和锚**——如果新语料仍然让四列全 1.0，这一发就该红，
  那是语料造得不够难，不是链路强。
- 离线：`evaluation/**` 不得出现 `Session` / ORM（`tests/test_eval_layering.py` 按 AST 执行）。
- 异常场景：硬负例文档没有对应期望证据时必须抛（`EvalDataset` 空期望集**抛**而不返回 1.0，
  这条既有口径别绕）。

**9. 验收标准**

一组带日期、**四列不全为 1.0**、且报告头写着 `coverage_ratio` 的读数；
覆盖 staff / blind 两档（三档是步骤 6 的子目标，未达要在台账写成未在册债而不是悄悄少一档）；
台账明确记一句「上一组全 1.0 的数已被覆盖窗否证，本组是分辨力档」。

**10. 简历价值**

产出这一类句子——本项目今天最缺、也最难伪造的一类：
「在 N 篇企业制度 / M 条人工标注问题（含硬负例与拒答档）上建立检索评测，
把候选窗收敛到库容 x% 后量得 dense / hybrid / +rerank 的 recall@5 与 nDCG@5 增益分别是 …」
它同时证明四件事：**会建数据集、知道指标什么时候不成立、能定位 badcase、不拿漂亮数字骗人**。

**11. 面试问题**

- 「为什么你把 `CANDIDATE_WIDTH` 收小？收小不是会掉召回吗？」（要能答窗口与库容比、以及为什么
  宽窗会让 recall 变成常数）
- 「nDCG 你的 IDCG 怎么算的？」（本仓 `_window` 只按已返回槽位折算，**与 sklearn 系口径不可混用**，
  这条讲清楚是一次强信号）
- 「硬负例怎么造的，怎么知道它有效？」（答「造完先跑一遍，若恒等替身也能通过就是没造对」）
- 「12 条标注够吗？」（诚实答案：不够，量级在几十条只支持**方向**不支持**百分点**；
  这句比假装够更加分）
- 「为什么不用 ragas？」（见第五节第 3 条，本仓有退出理由，不是没查过）

---

### 任务 2：让 agent 档在产品面上可达且不劣于固定管线

**1. 当前问题**

`api/chat.py` 模块头自己钉着两条不对称：agent 侧**不发流式 delta**（帧序 `meta → done`），
agent 侧**不消费会话历史**（`AgentRunner.run` 只吃问句）。而 `AgentNodes` 的构造点不接 `on_delta`
（只有 `on_call` / `on_answer` / `on_trace`）。前端从不发 `mode`。
合起来：**旗舰能力对真实用户既不可达、又更慢更贵、还没有流式反馈。**

**2. 业务场景**

员工第二轮问「那如果是周末呢」。固定管线读近 6 轮，能接住指代；agent 档不读历史，
它会拿着「那如果是周末呢」去 `kb_search`，检索质量当场归零——**这不是理论风险，是现在的行为**。
另一面：流式是问答产品的体感主指标，`meta → done` 意味着用户盯着 3.9s 空白。

**3. 技术方案**

三格，按依赖顺序：

1. **`AgentNodes` 接 `on_delta`**：`complete()` 已能拿到生成器，把回调透传下去即可；
   注意本仓硬口径「已向用户吐过 token 就不重试」——一旦接流，`stream_started` 语义
   必须从图外一路传到 `llm/policy.py:is_retryable`（固定管线那条已有，别在 agent 侧另写一套）。
2. **问句 + 历史一起进图**：复用 `qanswer/records.py:recent_turns`，而不是在 agent 侧新造历史读取。
   落点是 `api/chat.py` 的 agent 分支把历史传入装配点，图内首条 `human` 之前的 `messages` 由
   既有 reducer 承接；被预算挤掉时同样记 `dropped_history`（规矩 10：留痕不许静默，也不能顶码）。
3. **前端一个显式切换**：`features/chat/` 加 mode 选择，请求体多一个字段；
   并在答案元信息格里让「实际走了哪条链」可见——与既有的「实际模型 / degraded」同一格形状。

**4. 模块设计**：`services/agent/nodes.py`（回调与入参）、`services/agent/assembly.py`（透传）、
`api/chat.py`（历史取数 + 分派）、`frontend/src/features/chat/*`（切换与元信息）、
`docs/api.md`（请求体新增字段）。

**5. 数据结构**：`ChatRequest.mode` 已在（`ChatMode = Literal["fixed","agent"]`），
新增的只有前端那一份；`AgentNodes` 新字段建议 `on_delta: Callable[[str], None] | None`
且**沿用现有 `__post_init__` 校验风格**（它已经拒 `tool_timeout_seconds >= budget_seconds`）。

**6. 实现步骤**：① 先把「历史注入」做成一次**对照读数**（同两轮问句、有无历史、agent 档），
证明这一格确实修了个坏行为，再动代码；② 接 `on_delta`；③ 前端；④ 补 `docs/api.md`。

**7. 核心代码**：形状是「装配点把历史交进去，图外不管」——
不在 `nodes.py` 里读库（`services/agent/**` 今天不在提交点配额里，读历史要跨请求生命周期，
取数必须留在 `api/chat.py` 那一侧，这是本仓规矩 5 的既有形状）。

**8. 测试方案**：`tests/test_api_agent.py` 现有两枚不对称锚要**改成反向断言**（现在钉的是
「agent 侧零 delta 帧」「agent 侧不读历史」，改完必须钉「有 delta 帧」「第二轮指代能接住」）；
前端四道对拍闸同步登记新面（**不登记会当场红，那是这四道闸唯一的强制力**）；
真栈那一档补一发「agent 档流式逐块到达」——否则这条改动只到替身级。

**9. 验收标准**：一次带日期的 agent vs 固定管线对照，含**两轮**用例，
且墙钟差要写清楚来源（工具跳数 / 首字 TTFB / 生成段），不接受只报一个总秒数。

**10. 简历价值**：把「用了 LangGraph」变成「我把一条 agent 链做成了用户可用的产品，
并量化了它相对固定管线的代价与收益」。后者是中高级岗的分界线。

**11. 面试问题**：「什么请求走 agent、什么走固定管线，你的判据是什么？」
（今天只有「客户端显式要」这一个判据，答不出来就是产品判断缺位——建议顺手把判据想清）；
「流式中途失败你怎么办」（要能引出 `stream_started` 后关重试）；
「为什么不给图加 checkpointer」（定案 6，多轮状态在 MySQL 的问答账里，不在图里）。

---

### 任务 3：把工作树修回绿，并把门禁变成他人可复现的绿

**1. 当前问题**

本次现量：`uv run pytest tests/test_api_docs.py -q --no-cov` → **3 failed, 11 passed**。
未提交的 `GET /v1/ops/metrics` 已挂进 router 而 `docs/api.md` 无 `/v1/ops` 条目、
`guards.py` 现有 7 枚 `_NOT_*_MESSAGE` 而文档写「六枚」；ops 代码 docstring 指向
**不存在的** `tests/test_api_ops_metrics.py`。此外全仓无 CI。

> **执行时的现量修正（2026-12-21）**：上面那通 `3 failed, 11 passed` **按当下的树不成立**
> （复跑同一文件 → 14 passed，动手前全库 6782 passed / 退 0）。原因是那三发的两处成因
> （`docs/api.md` 缺 ops 小节、`guards.py` 枚数措辞）在路线图写下之后、同一片未提交改动里已被补掉——
> 所以那句很可能在它自己的时刻为真，**缺的是树状态锚点**（无 SHA、未标「含未提交改动」）。
> 本任务的靶子因此不是「修红」，而是那句没料到的三件：**空头支票**（docstring 与文档指不存在的测试）、
> **整格从未进 git**（`src/kb/api/ops.py` 与 `src/kb/services/ops/` 是 untracked，
> 所以「工作树绿」当时只对那台机器成立）、**零 CI**。分解在 `docs/progress/p8-round2.md` 格 8 §4。
>
> **执行完的第二次修正（同日，2026-12-21）**：上面那段把靶子说成三件，兑现时**第四件才是主活**——
> 「零 CI」不是补一份 workflow 就完事，而是「一条全绿的 workflow 只证明跑通了，不证明跑红了会被
> 发现」。所以本任务实际交付的是一枚**常驻注入漂移**的 teeth job（用户裁定），而它自己本机预演
> 就红过两次：锚点在文档里命中三次（注入根本没发生）、`&&` 链式在注入失败时把缺席写成通过。
> **本任务原计划的「三 job」也扩成四 job**（多了 teeth 那一枚），且真库档用 job 内起一次性容器
> 而非 `services:` + secrets——因为「面试官 clone 后能否复现」这一格上，要先去仓库设置填密钥
> 就等于没填。逐条读数与未验项在 `docs/progress/p8-round3.md` 格 8。

**2. 业务场景**：面试官 clone → `make test`。红着的仓会让前面所有「带日期真读数」
重新进入自证状态——**这是本项目最贵的资产最容易贬值的一格**。

**3. 技术方案**：先把 ops 那一格按本仓既有的**一轮交付闭环**收完（端点 + 文档 + 自带测试 +
角色闸枚数同步），再落 CI 三 job。CI 不做任何新门禁，只把已有五道搬上去。

**4. 模块设计**：`docs/api.md`（补 ops 小节 + 枚数措辞）、新建 `tests/test_api_ops_metrics.py`
（docstring 已经承诺了它）、`.github/workflows/ci.yml`。

**5. 数据结构**：无 schema 改动。

**6. 实现步骤**：① 补文档与测试，让 `make test` 绿；② CI job1 = `make lint && make type && make test`；
③ CI job2 = `make frontend-build`；④ 定时档 `RUN_INTEGRATION=1` 跑 `*_mysql.py`
（service 容器 + `alembic upgrade head`）；⑤ **不要给 `*_server.py` 造假前置**——
本仓门控语义是「旗标在而前置缺」按设计**抛**不跳，造假前置会让 CI 红得没有信息量。

**7. 核心代码**：`ops` 那格的 docstring 既然已点名测试文件名，收口方向是**补文件**而不是删注释
——删注释等于把承诺改成事实，本仓不允许这个方向。

**8. 测试方案**：CI 首通必须包含一发**正对照**（故意让某条对拍闸红一次），
证明门禁真在拦事，而不是绿着好看。

**9. 验收标准**：`make test` 在干净工作树上绿；CI 上有一个可分享的绿链接；
`tests/test_api_ops_metrics.py` 存在且覆盖 `window_hours` 的 `ge/le` 两端。

> **到 2026-12-21 的三档对账**：第一档**成立**（干净树现量 `6832 passed / 32 skipped / 退 0`，
> 且 ops 那一格从此在 git 里）；第三档**成立**（该文件已建，`window_hours` 的 `0` / `169`
> 两端各断一发，且「非 int → 裸 `ValueError` 走 500」与「越界 → `ValidationError` 走 422」
> 两支码不许互顶）；**第二档按字面已兑现**（2026-12-21 同日改口）——push 之后 `main` 上有了
> 一通 completed/success 的 CI run，链接可分享；判据从「`git branch -vv` 当前行不带
> `[origin/…]`」换成现量 upstream 已设 + `gh run list --workflow ci --limit 10` 回一行。
> **但兑现的是链接存在，不是「本分支的改动绿了」**：那通跑的是 `main` 的树，workflow 的
> `push` 只列 `main`，故任务 2 / 任务 4 的 `src` 与 `tests` 改动至今零 runner 读数
> （判据 `git diff --name-only origin/main...HEAD -- src/ tests/ | wc -l`；
> **本行原写「那 14 份」是 2026-12-21 的读数，2026-12-22 现量为 30 份（两半 13 / 17）**，
> 而「至今零 runner 读数」这句没变——变的只是它覆盖的改动面）。要它得上 runner
> 只能开 PR 或手动 `workflow_dispatch`——两者都是用户动作。
> 同理，§8 那句「CI 首通必须包含一发正对照」现在**到了 runner 级但取证只到结论层**：
> 首通确实带着牙齿档跑过，而本轮只取了四枚 job 的结论、没逐行取日志，所以「三处漂移各自咬住」
> 在 runner 上是按设计推、不是按日志读（本机预演那三处读数仍是 bash 3.2 与本机依赖树，不是 runner）。

**10. 简历价值**：把「五道门禁」从本机主张变成他人可复核主张。

**11. 面试问题**：「你的 CI 跑多久？」（要能答本机通数与 coverage 那通的时长不是常数、
且 coverage 会因对象回收时机改变 `ResourceWarning` 计数——这一答本身就是分层验证的证据）。

---

### 任务 4（简版）：工具级熔断接进 HTTP 装配点

**已交（2026-12-21，P8 第三轮 格 10，替身级）**。当时的状态：`CircuitBreaker(` 唯一构造点在
`processes/worker.py`。落点已按原文做完：`app.state` 挂一张进程级 breaker（与 `LLMClient`
同生命周期，**不挂 Session**，且**不给注入位**——换掉它等于换掉被验对象），`build_agent_nodes`
接它（经 `api/chat.py` 的 `_AgentTurn` 递下去）。连带那条裁定守住并多了一条锚：
`breaker.snapshot()` 只读（走 `_view()` 不走 `allow()`），刷运维页不烧半开探测额度，
钉它的用例是 `tests/test_api_ops_metrics.py::test_refreshing_the_ops_page_leaves_the_half_open_probe_budget_untouched`。
**验收**：原要「两发」，交了**三发**（`tests/test_api_agent_breaker.py`）——
第二发不发 RPC 那一发、按桶只拦坏的那一枚那一发（否则「进程级但一刀切」全绿）、
外加构造点阈值来自 `Settings` 那一发（否则红话指向「熔断没生效」而不是指向构造点）。
**判据是网关计数**而不是响应帧或耗时：「我方拦了」与「模型没再要工具」在帧上完全同形
（首跑就是这么假过的）。

**注意**那句现在要说反的一半：「实现了工具级熔断」确实去掉了「仅 worker 路径」限定，
但换上的不是「在线通路已保护」，而是「**agent 档 HTTP 通路上已接，到替身级**」——
固定管线 `mode="fixed"` 不接它，真上游从未把它打跳过一次闸。**且接上之后量到一条新的在册**：
生产判据走只读的 `state()`，`allow()` 在 `src/` 里零调用点
（判据 `grep -rn "\.allow(" src/` → 0），于是半开并发不受 `half_open_max_probes` 约束、
失败窗口永不翻倍、第⑤区那列 `probes_in_flight` 恒 0 而没有生产者。
`llm/call.py` 口径 2 末尾那句「接了并发调用方时要重新权衡这一条」的触发条件**本格正是它**，
按「只登记不擅改」处理（改走 `allow()` 会把永不结算的配额泄漏引进在线通路）。
「叙事收益 > 代码收益」这句也被现量成反的：**文档代价比代码高一量级**——
七份 `src/` + 四份测试之外，改口的口径面是 rules 三份、`docs/api.md`、`CLAUDE.md`、`resume/` 两本，
且 `docs/api.md` 那些散文**没有任何闸会读**。

### 任务 5（简版）：限流落地

**已交（2026-12-22，P8 第三轮 格 21，替身级）**。落点按原文做完且多做一格：机制是新文件
`src/kb/core/rate_limit.py`（进程内滑动窗，公开面恰四枚，桶表有界而淘汰**失败开**），
`main.py` 把它挂成 `app.state.login_rate_limits`（**把手而不是注入缝**，`create_app` 参数名集合
一字未改；也**不是中间件**——限流的条件是「这一枚端点付 0.074s CPU」，按路径前缀判条件等于把
业务事实搬进传输层），`api/auth.py` 在 scrypt **之前**调它，次序 422 → 429 → 401 由**数
`verify_password` 的调用次数**钉住（429 与 401 都零 scrypt，只有计数器分得开「没付哈希」与
「哈希白付了」）。**验收**：原要「一发 429 用例」，交了**十发**（`tests/test_api_auth.py` 九发 +
一枚 AST 锚），另加机制侧 16 发（`tests/test_core_rate_limit.py`）；12 枚变异逐通红数与 M7 的拆分
在 `docs/progress/p8-round3.md` 格 21 §3。
**那句「机制住 `llm/` 之外」今天有闸而不只是有注释**：`FailureKind.RATE_LIMITED`（别人限我们）与
`RateLimitedError`（我们限别人）value 同为 `rate_limited` 而方向相反，故
`test_the_limiter_lives_outside_the_upstream_failure_control_module` 钉死「机制层不得 import 任何
路径含 `llm` 的模块」——**这一发存在的理由正是那枚撞名已经发生**，将来谁把它们并成一族必须先看见它。
**下面原文那条「省事的一条现量」从今天起失效**（`src/` 内已有一处 raise），而**那句部署硬要求
没有撤销，它换了分工**：从唯一兜法降为**第二层兜法**。三条逃逸段是射程不是缺陷——
① 桶数到上界就淘汰最久没出现的键（失败开），所以刻意轮换用户名的攻击者能绕开按 principal 的限流；
② 状态每副本各一份，n 副本就是 n 倍额度；③ 重启清空全部窗。全局 CPU 仍无硬上界，
而 0.074s 是本机数（生产机未量）。**还有一条是接上之后才量到的**：`attempts()` 与
`tracked_principals()` 在 `src/` 零调用点（判据 `grep -rnE "\.(attempts|tracked_principals)\(" src/` → 0），
而登录失败按刻意不对称不进 `audit_log`，所以「谁被拦了几发」今天只有一行 warning——
它与任务 4 那列 `probes_in_flight` 是方向相反的一对（有字段无写者 / 有面无人读），登记不补。


登录端点每发付 0.074s scrypt（`api/identity.py:warn_identity_source` 自己算过：约 13 QPS 就能吃满一核）。
至少给 `POST /v1/auth/login` 一枚按 principal 的滑动窗；机制住 `llm/` 之外（它是 HTTP 面，
不是上游失败治理——`FailureKind.RATE_LIMITED` 那格判的是**别人**限我们的流，别顶用）。
**省事的一条现量**：`core/errors.py:RateLimitedError`（429 / `rate_limited`）已定义、
`src/` 内**零 raise 站点**，所以缺的不是错误码而是机制；而信封、错误码对拍、`docs/api.md`
的槽位都已就位，补上去不会牵连其它格。
**验收**：一发 429 用例 + `docs/api.md` 同步。今天那句「界面与进程不得直接暴露公网」**是未验项**，
落地后要改写成有机制的说法。

### 任务 6（简版）：MCP 接进链路 + 管理端

`bridge_mcp_tools` 与 `services/mcp/stdio.py` 两侧都活着但没接线：装配期发现（`get_tools()` 是协程）
→ 过 allowlist → 进 `ToolRegistry` → 一次真问答里量出「连了几次 MCP」。
管理端要能回答五件事：配了哪个 server、连没连上、发现几枚、哪枚被拒、哪行 allowlist 没生效
（**`unused` 那一格是本仓唯一会说「你那行没生效」的地方**，今天只活在 pytest 里）。
**前置提醒**：新建包不在 agent 层 import 禁线的射程内（那枚 AST 闸只 glob `services/agent/**`），
所以「别在 MCP 层造第二套上游客户端」今天没有结构闸——接线时要顺手补。

---

## 五、明确不建议做的

这一问对本项目尤其禁得起，因为它已经证明过自己会为了「不造第二套真相源」而拒 Celery、
为了「权限必然生效」而拒 `native hybrid_search`。

1. **GraphRAG / 知识图谱增强**：10 篇 / 56 块的语料上图谱构建成本远高于收益，
   且**没有任何一个已识别 badcase 指向缺关系推理**。等任务 1 造出真 badcase 再谈。
2. **Multi-Agent 编排**：单图 + 一组拒执闸 + 三重预算已是这个业务面的合理上限；
   多 Agent 会把「有通路但没读数」复制成两份。
3. **引入 ragas / deepeval**：本仓有明确退出理由（`ragas` 降级 `jiter` 且自带第二套不经
   `classify/policy/breaker` 的上游通道；`deepeval` 装三个全局 pytest 插件改变 `make test` 语义，
   与「红就是红」正面冲突）。见 `.claude/rules/evaluation.md`。任务 1 用既有 `metrics.py` 就够。
4. **换 pgvector / Qdrant 或多支持三家向量库**：关于 Milvus 的事实全部是**量出来的**
   （一致性窗口、Strong 档、ARRAY 保序、`native hybrid_search` 吞 filter 的越权实测）。
   换库等于把这些证据清零，且没有一条短板指向向量库选型。
5. **为了「用上 Redis」而做缓存**：它是死件。正确动作是**摘掉**或明写未接。
6. **在没有分辨力表之前调 `agent_total_budget_seconds` / `RRF_K` / `CANDIDATE_WIDTH`**：
   `evaluation/sweep.py` 量具在位但从未产出敏感性读数。**没有读数就改数，是把没测过的东西调成信仰**。
   （注意与任务 1 的区别：任务 1 是**为了测出分辨力**而临时收窄窗口并留读数，不是调线上默认值。）
7. **给 agent 加 HITL / checkpointer 来「对齐 JD 关键词」**：这是独立一笔裁决（定案 6）。
   若要做，先在 `docs/` 写清「中断恢复之后身份从哪来」——本仓那两道身份闸（注册期 / 运行期，
   CLAUDE.md 规矩 19 原话；仓内「四道闸」一词指的是前端替身契约的对拍闸，与此无关）全部建立在
   「一次请求内装配一次」这个前提上，checkpointer 会把身份带到跨请求的状态里，
   **那才是真正的风险，而不是「少了一个特性」**。
8. **为了「可观测性」这个词新增 OpenTelemetry / APM**：`core/logging.py` 的 docstring 已经写着
   「便于后续接入 OpenTelemetry」，而全仓零 OTel——**那是愿景被写成了架构理由**。
   真正的断链是一枚字段：`request_id` 今天不进作业 payload（`workers/` 与 `processes/` 对该词零命中）。
   补那一格比接一套 APM 更值——接了 APM 而 trace 只到 HTTP 边界，是多一个名词、少一条证据。
9. **顺手加一枚全局 CSRF 中间件当安全加分项**：现状是只有登出查、其余写端靠 `samesite=lax`。
   全局中间件是十分钟的事，但它会冲掉「为什么只有登出查」这条既有理由，
   而**挡不住真正还开着的那一格**——登录 CSRF 恰好不需要已有 cookie，lax 对它不成立。
   要做就做那一格：登录一枚显式 token，或把 cookie 换成 `__Host-` 前缀（后者 README 已登记为已知限度）。

---

## 六、依赖关系

```
任务 1（分辨力表）──┬──> 阶段 4 全部四格（rewrite、parent-child、摘要压缩、长期记忆都要它当尺子）
                   ├──> 任务 2 的「对比读数」才有意义
                   └──> 熔断 / 限流的收益量化（阶段 2）
任务 2（agent 可达）──> 任务 3 的 CI 那一档才有内容可跑；且它改变「Agentic RAG」这句能不能写
任务 3（绿 + CI）──> 独立，但**优先级最高的是它的前半（把工作树修回绿）**——它今天正在贬值
                   （**2026-12-21 收盘注**：前半与 CI 定义已交，当时说「仍在贬值的只剩
                   「可分享的绿链接」那一半，而它等的是 push 而不是代码」——**后半句当天就兑现**：
                   push 之后 `main` 上有一通 completed/success 的 run，链接可分享。贬值止于此，
                   只是那条链接覆盖的是 `main` 的树，不是本分支。另有一句依赖方向当场为假——
                   上面那行「任务 2 ──> 任务 3 的 CI 那一档才有内容可跑」：CI 跑的是既有的
                   6832 发，任务 2 交付与否**不影响它有没有内容**。两格其实是可并行的，
                   这正是「先做任务 3」那次插队成立的条件，而路线图自己把它写成了串行）
任务 4（熔断接 HTTP）──> 独立，成本极低，可与任务 3 同批
                   （**2026-12-21 收盘注**：已交，且「独立」为真、「成本极低」按代码算为真——
                   `src/` 只动两份。但它**不cheap**：改口的口径面是 rules 三份 + `docs/api.md`
                   + `CLAUDE.md` + `resume/` 两本，其中散文没有任何闸会读。
                   另有一条依赖方向是**新写出来的**：任务 4 把 breaker 接进并发进程之后，
                   才量到「半开探测在生产里没有消费者」这一格——它是**任务 4 的后继**，
                   不是任何一本的前置，且需要一次裁决而不是接线）
```

关键路径：**1 → 2 → 3（前半先做）**。
上一版说「任务 1 不在最前面才是错的」，这一版仍成立，但理由换了：
不是因为「没有数字」，而是因为**「有数字而数字不分辨」会让后面每一格都无法自证**。
