---
paths:
  - "src/kb/llm/toolcall.py"
  - "tests/test_mainline_lite.py"
  - "src/kb/evaluation/judge_spec.py"
  - "src/kb/tools/probe_tool_calling.py"
---
# agent · 第 08 片（自动分片，内容逐字搬自 `agent.md`）

> 母文件 `agent.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **Evaluator 判不了「答不答得上」**（R4，本轮接受的天花板）：`evaluate.py` 是纯函数 + 注入时钟，四条
  判据只覆盖「未消化的 tool_calls / 工具成没成 / 来源数 / 配额与墙钟」。因此「标准查到了但答非所问」
  会被判成充分。`steps_exhausted` 一码盖两因（配额用完与墙钟到点）也是有意的取舍——分开要新增码，
  而出口账目与 P6 看板今天都只关心「证据不全」。模型自评（LLM-as-judge）与充分性评测的**判据**
  已在 P5 第一轮落地为单一源（`evaluation/judge_spec.py`：充分性 / 引用忠实度 / 注入抵抗），
  接缝仍留在 `complete()` 上；**第四节点本轮刻意不实现**。判据在 2026-12-11 已有**一次真读数**
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/agent.md`「判据在 2026-12-11 的那一次真读数」一节（2026-12-20 外迁）。
  所以这条天花板**原样留着**，不是已清；不接第四节点的理由从「零读数」换成了「有一次读数、
  不足以定阈值」。这是一个更强的位置，不是一个被削弱的立场。

**本轮不主张服务端结论**：图的装配、消息转换、那一族拒执闸（闸数随轮次长，2026-12-19 格 2 起是五道，
故此处不写枚数）、审计、去重、预算在 SQLite + Milvus Lite +
注入的假决策客户端 / 假网关上真跑（`make test-cov` 下 `services/agent/**` 与 `llm/toolcall.py` 逐文件
100%，主链路 `tests/test_mainline_lite.py` 的第五段两条用例跑完「两个事实来源一句话答完」与它的
负对照，九条变异复验逐条命中且红都落在这两条上）。以下四条已在 2026-12-11 拿到真读数
（`tools/probe_tool_calling.py` 退 0，端点 `token-plan.maas.qianwenaiapi.com/compatible-mode/v1`、
模型 `qwen3.7-plus`，走的就是生产那条链）：
