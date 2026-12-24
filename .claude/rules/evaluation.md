---
paths:
  - "src/kb/evaluation/**"
  - "src/kb/core/observability.py"
  - "src/kb/services/indexing/inventory.py"
  - "tests/server_gate.py"
  - "tests/test_eval*.py"
  - "src/kb/tools/reconcile_index.py"
  - "src/kb/services/audit/**"
  - "tests/test_core_observability.py"
  - "tests/test_observability_wiring.py"
  - "tests/test_tools_probe_llm_judge.py"
  - "tests/test_tools_probe_token_calibration.py"
  - "tests/test_tools_reconcile_index.py"
  - "tests/test_server_gate.py"
  - "tests/test_documents_flow*.py"
  - "tests/mainline_stack_support.py"
  - "tests/eval_seed.py"
  - "src/kb/tools/retrieval_baseline_read.py"
  - "src/kb/tools/probe_retrieval_baseline.py"
  - "tests/test_tools_probe_retrieval_baseline.py"
  - "tests/test_tools_probe_retrieval_ablation.py"
  - "tests/documents_flow_*.py"
  - ".github/workflows/**"
---
# 评测、可观测与门控的跨层规矩


> **本文件已于 2026-12-22 做分片**：正文逐字搬进同目录 `evaluation-NN.md`，
> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，
> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。
> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。

## 分片索引

> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，
> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。
> 路径只列前 3 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。

- `evaluation-01.md`（6381 字节，命中 `tests/server_gate.py`, `src/kb/evaluation/**`, `src/kb/core/observability.py`，另 6 枚见片内）
  → 评测、可观测与门控的跨层规矩 / 评测与可观测的跨层规矩（P5 第一轮：`core/observability.py` + `services/indexing/inventory.py` + `evaluation/**` + `tools/{reconcile_index,probe_llm_judge,probe_token_calibration}.py` + `vectorstore/client.py` 的一致性档） / ：
  真服务端默认档（Bounded） / 解析后的值 / 门控泛化到四样前置，且它只判「配了没有」不判「连得上没有」（2026-12-13，L2）
- `evaluation-02.md`（5538 字节，命中 `tests/roster_support.py`, `tests/test_server_gate.py`, `tests/test_documents_flow.py`，另 2 枚见片内）
  → 测试后缀 ↔ 前置环境 ↔ 门控的对照表
- `evaluation-03.md`（15008 字节 / 138 行，命中 `tests/mcp_demo_child.py`, `tests/test_mcp_stdio.py`, `tests/test_server_gate.py`，另 3 枚见片内；**2026-12-24 格 37 §8 追加末段、格 38 §6 追加同族一例并把 `scripts/**` 纳入 `paths:`、格 39-d 追加该口径的闸件、格 48 §9 追加「转 ready 不触发 + dispatch 的 check-run 不挂 PR」同族第四格、格 48 §11 追加「PR 处于 DIRTY 时 push 结构性零 run」同族第五格、格 48 §13 追加「`mergeStateStatus` 有第三档 `UNKNOWN`（还在重算，不是结论）」同族第六格，**均非搬移**）
  → CI 的射程与上面这张门控表是两把尺子，别互相顶替 / 写 CI 侧的任何「正对照 / 注入漂移」都得照抄 teeth 档那四条纪律 / 在册欠账
- `evaluation-04.md`（6300 字节，命中 `tests/roster_support.py`, `tests/test_roster_flow.py`, `src/kb/db/models/common.py`，另 2 枚见片内）
  → 夹具搬进共用件之后，测试文件必须 import 整条依赖链而不是只 import 自己用到的名字 / 共用件只清库不清桶，而「删了」在这一族里能假成功 / 级联掩盖：清理件漏一张表，在真库上只有一半会红；两档不能互为见证 / 级联图本身必须现量，不能按表名猜 / 两档的 FK 语义不是同一套，别把「替身级也拦住了」写进结论 / 反证必须停容器，不能置空变量
- `evaluation-05.md`（4502 字节，命中 `src/kb/processes/worker.py`, `tests/test_eval_layering.py`）
  → 评测库不引入，依据是四条 dry-run 事实而不是偏好 / 事件名是六类，第六类是接线那一刻才补的 / 发射器住 `core/` 且 core 仍是叶子 / 事件字段名按「等于未来列名」设计，正文列除外
- `evaluation-06.md`（4152 字节，命中 `src/kb/workers/handlers.py`, `src/kb/processes/worker.py`, `src/kb/evaluation/corpus.py`，另 2 枚见片内）
  → 接线的新参一律默认 `None` / 评测内核只向下依赖，读库的那一步不在 `evaluation/` / 语料住 `src/kb/evaluation/corpus.py`，基线数字住 tests
- `evaluation-07.md`（6662 字节，命中 `src/kb/evaluation/**`, `src/kb/core/observability.py`, `src/kb/services/indexing/inventory.py`，另 17 枚见片内）
  → 今天有两族语料，共用一个解析器 / 抄录集不是「真实语料」，它自称虚构 / 同一句「外部执笔」在 2026-12-21 之后要按子族打折 / `hard_negative_hits` 的证据强度低于 `recall` / 两族指纹是两个不同的数，都要写进台账
- `evaluation-08.md`（8360 字节，命中 `tests/test_tools_probe_retrieval_baseline.py`, `tests/test_tools_probe_retrieval_ablation.py`, `src/kb/tools/probe_retrieval_baseline.py`，另 1 枚见片内）
  → 真嵌入基线与替身级金标是两条链、两套数，不许互抄 / `--embedding-model` 只许有一枚注入缝 / 消融表带名次位移那一节之后，「恒等档末列与融合列同数」与「位移全零」是两件事 / 第一组有分辨力的读数是 2026-12-21 那两通 / 同一天补第三档后多出的那通，读数是 / 真重排那一通在 2026-12-21 也补到三档，读数是 / 替身档世界不读宿主凭据
- `evaluation-09.md`（6142 字节，命中 `src/kb/services/retrieval/search.py`）
  → 探针的注入缝是 `transport=` 与 `client=`，不是 patch 网络层 / 三档身份是从蓝图表派生的，不是写死的名单 / 第三档（`partial` = 部分有权）于 2026-12-21 交掉，它的形状有四条不能走偏 / 原先那句「卡点是语料没有可见范围那一维」是错的诊断，且它挡的其实种世界那一侧 / `partial` 不进消融四列，且它与 blind 不进的理由是两支不同的话 / 世界是一次性的，且「集合非空」是退 2 而不是警告
- `evaluation-10.md`（3725 字节，命中 `tests/test_tools_probe_retrieval_baseline.py`）
  → 凭据只从进程环境读，且不进报告 / `error` 与 `degraded` 是两截尾巴，判定表里也是两个分支
- `evaluation-11.md`（6817 字节，命中 `src/kb/evaluation/sweep.py`, `src/kb/services/retrieval/ask.py`, `src/kb/services/retrieval/config.py`，另 1 枚见片内）
  → 消融四列量的是「走完几段」，不是「跑了几次」 / 金标的数字是「含义受限」的，不是线上质量背书 / 断裂与越权都是结构判定 / 扫参量具在位，线上常数一字未改
- `evaluation-12.md`（5317 字节，命中 `src/kb/llm/toolcall.py`, `src/kb/evaluation/judge_spec.py`）
  → 对账读不全永远不是 OK / `OK` 只说「投影与投影源一致」，不说「权限正确」 / 两条窄读刻意不合并 / 对账 CLI 只读，次序是旗标 → 配置 → 连接 / judge 判据只有一源，且本轮不接第四节点
- `evaluation-13.md`（6184 字节，命中 `tests/test_api_audit.py`, `src/kb/llm/embeddings.py`, `src/kb/workers/hop_index.py`，另 4 枚见片内）
  → ：

  - / 回 `usage.input_tokens` / 这组的逐格读数在 `docs/progress/rules-readings/evaluation.md`「批量上限与 / 仍未证 / 已认的有损项

- 别处按名指过来、而不在任何片首行的块内引导句：「ESTIMATOR_V1 比值与模板地板」→ `evaluation-13.md`、「S4 / S5 两发变异的相反读数」→ `evaluation-04.md`、「两个探针已拿到真读数」→ `evaluation-13.md`、「串链那八张的级联归属」→ `evaluation-04.md`、「停容器与起回容器的复跑」→ `evaluation-04.md`、「对账端到端、CLI 三态逐条与真库侧」→ `evaluation-13.md`、「批量上限与 dimensions 白名单」→ `evaluation-13.md`、「本轮已实测的服务端读数」→ `evaluation-13.md`、「首读必空与 partial_update 翻列」→ `evaluation-13.md`。
