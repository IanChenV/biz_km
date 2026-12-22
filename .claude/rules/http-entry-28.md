---
paths:
  - "src/kb/api/ops.py"
  - "src/kb/llm/call.py"
  - "tests/test_api_wiring.py"
  - "src/kb/services/ops/reads.py"
  - "tests/test_api_ops_metrics.py"
---
# http-entry · 第 28 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **第⑤区（上游熔断）经 HTTP 恒 `instrumented is True`，而它不是「一切正常」**（本条 2026-12-21
  P8 第三轮 格 10 整条改口）：此前那句「恒 `False` 是裁决不是漏接」的承重理由是「接它会撞
  `tests/test_api_wiring.py` 钉住的 `create_app` 参数名集合」——**该绕法已换成读把手**：
  `api/ops.py` 传 `request.app.state.breaker`，参数名集合一字未改，缝仍在 `read_ops_snapshot(breaker=…)`。
  `false` 从此只留给**直调不传**那条通路（`services/ops/reads.py` 的默认参数），而 `True` + 空桶
  的正确读法是「装配了一次都没失败过」，不是「没有熔断」。两条连带硬约束：
  ① **`breaker.snapshot()` 必须是只读的**（走 `_view()` 不走 `allow()`）——一次页面刷新不该烧掉
  半开探测额度，钉它的锚与变异在 `tests/test_api_ops_metrics.py`
  的 `test_refreshing_the_ops_page_leaves_the_half_open_probe_budget_untouched`；
  ② 熔断状态本属进程内，**每副本各一份**，这一区不是集群健康度。**界面仍不许把它渲染成「一切正常」**；
  它今天只能 `curl`——前端没有运维页，八面那句不覆盖它（它不是一个面）。
- **第⑤区读到的两个字段有一格没有生产者**（同批现量，进规矩 10 的「不许静默」而不是修）：
  全仓**只有 `state()` 与 `record_*` 被调用，`allow()` 生产零调用点**（判据
  `grep -rn "\.allow(" src/` → 0）。后果分两半：恢复仍成立（冷却后 `llm/call.py:blocking_groups`
  翻空，故熔断不会永远开着），但**半开并发不受 `half_open_max_probes` 约束**、**失败后窗口不翻倍**
  （`record_failure` 那个翻倍条件读的是**存储态** `bucket.state is HALF_OPEN`，而 `state()` 只渲染
  不写回，于是永不成立）；`probes_in_flight` 因此**恒 0**。别把「配置里有 `BREAKER_HALF_OPEN_MAX_PROBES`」
  读成「半开探测在生效」。修复属独立一格（要么让生产路径经 `allow()`，要么把策略里那两枚参数摘掉
  并承认窗口不翻倍）。
- **加一枚端点的连带必改七件，本格落点**：会红的三件全落（`_CALLS` 一发、小节集合对拍、
  成功码那一行）；第 3 与第 6 件（文末「本轮未交付」的改口与欠账句的删除）**经现量无对象**——
  `docs/api.md` 从未写过「运维出口无端点」那一行，别为了清单好看先写一行再划掉。
  第 7 件**零新码**（复用 `permission_denied` / `validation_failed` / `internal_error`），
  两张错误码表一字未动。**第 4 件这一格特别容易漏**：`_CALLS` 里那一发必须带**够格角色**的身份，
  而夹具主用户 `alice` 是 `kb_admin` ⇒ 必 403，字段表那条闸就会拿一个 403 体当响应形状。本格**复用**
  审计那一格已 seed 的 `audit_user_id`（`extra_headers` 给的是它而不是新身份），不再 seed 第二枚，
  也**不升 `alice` 的档**——那会污染名册与授权那两族的闸前态。
