---
paths:
  - "src/kb/llm/call.py"
  - "src/kb/llm/wiring.py"
  - "src/kb/processes/worker.py"
  - "src/kb/workers/heartbeat.py"
  - "src/kb/services/agent/assembly.py"
---
# model-access · 第 09 片（自动分片，内容逐字搬自 `model-access.md`）

> 母文件 `model-access.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **`classify.py` 里那几个 `httpx.*` 分支挡不到供应商的传输故障**：本仓装的 `openai` 建在 `httpx2`
  上，它的 `HTTPError` 与 `httpx` 的同名类**没有继承关系**（实测 MRO 到 `object` 就停）。链路上的
  连接类失败靠的是 SDK 自己那句 `raise APIConnectionError(request=request) from err`——因此「追
  `__cause__`」不是锦上添花而是唯一通路，不追就把一次真故障洗成 `UNKNOWN`（既不进熔断桶也不重试）。
  同一句也说明连接类失败的 `retry_after_ms` 恒为 `None`（那层包装不带 response），不是漏读。不要为了
  「多认一类」去 import `httpx2`：那是 openai 的传递依赖，随对方版本漂移。
- **「携带 `FailureKind` 的自有信号」认的是基类而不是流式那一族**（2026-12-19 P8 第二轮格 1）：
  `classify._classify_one` 按 `policy.KindedFailureError` 判，于是 `streaming.py` 那三支与
  `tool_attempt.py` 那一支共用一个入口。把分支改回只认 `StreamFailureError`，工具超时会洗成
  `UNKNOWN`——既不进熔断桶又立刻判死，正是「熔断永远空桶」那一格。反过来，新写一条携带 kind 的信号
  **不许新增 `FailureKind` 成员**（规矩 8），要复用既有成员并把连带代价写清：`ToolTimeoutError` 借的是
  `FIRST_TOKEN_TIMEOUT`，于是一枚 kind 从此在 `model_call` 账上同时表示「模型首字没来」与「工具墙钟
  到点」，分开只靠 `model` 列的 `tool:` 前缀——前缀漏一处，归因就串到模型头上。
### 熔断器的生命期与三个方法（2026-12-21 P8 第三轮 格 10 起）

构造点从**一枚变两枚**：`processes/worker.py`（批量那一路）与 `main.create_app`（HTTP 进程自己
那一份，由 `llm/wiring.py:breaker_policy_from_settings` 把 `BREAKER_*` 四枚翻译出来）。两句必须
一起说，少一句就把读数读反：
- **任何常驻进程才是它有意义的生命期**。每请求现造一枚 = 永远跳不了闸（比没有更糟——它读起来像
  有保护），所以 `services/agent/assembly.py` 刻意**不构造也不给默认值**，只收调用点递来的那一枚；
  `app.state.breaker` **不给注入位**（换掉它等于换掉被验对象）。
- **每副本各一份，跨进程没有熔断视图**。运维页第⑤区那句 `buckets` 是本进程的真读数，
  不是集群健康度（口径在 `rules/http-entry.md` 第⑤区那两条）。

读侧三个方法与那一笔失败记账的分工是承重的，混一次就把观测面变成写侧（`_lock` 是
`threading.Lock`，非重入，所以锁内不许回调外部代码）：

| 方法 | 写什么 | 谁调 |
|---|---|---|
| `state()` → `_view()` | **不写回**，只把冷却已过的 OPEN 渲染成 HALF_OPEN | `llm/call.py:blocking_groups`（生产判据） |
| `allow()` | 唯一写 `probes_in_flight`、唯一持久化 HALF_OPEN | **生产零调用点**（判据 `grep -rn "\.allow(" src/` → 0） |
| `snapshot()` | 不写，锁内逐桶渲染 tuple | 运维页第⑤区（观测面只能走它，走 `allow()` = 刷新一次烧掉一次半开额度） |
| `record_failure()` | 计失败；**窗口翻倍条件读的是存储态** `bucket.state is HALF_OPEN` | **只有 `llm/call.py:_note_failure` 一处**（判据 `grep -rn "record_failure(" src/` → 除 `workers/heartbeat.py` 的同名私有方法外仅此一处）。工具那一跳**不直接记账**：`tool_attempt.py` 只把 breaker 透传进 `run_call`，桶键因此是 `tool:<名>` 而写者仍是模型执行器 |

由此得到一条**行为事实而不是风格问题**：因为生产只走 `state()`，HALF_OPEN 从不落进存储，于是
`record_failure()` 那个翻倍条件永不成立（`open_for_seconds` 停在出厂 `open_seconds` 而不翻倍），
半开并发也不受 `half_open_max_probes` 约束；`probes_in_flight` 恒 0（没有生产者）。
**恢复仍成立**——冷却后 `blocking_groups` 翻空，熔断不会永远开着。第二行（`allow()` 零调用点）
是本格**扩大的影响面**而不是本格制造的缺陷：它在 worker 通路上一直如此，只是那条通路串行且一次性。

**一条条件句今天到点，登记而未裁决**：`llm/call.py` 口径 2 末尾原写「接了并发调用方时要重新权衡
这一条」。HTTP 进程就是那个并发调用方，而本格没有重新权衡（改走 `allow()` 会把那句承诺的
「已消耗而永不结算」的配额泄漏引进在线通路，是一次独立裁决）。到点的形状具体是：冷却一到，
`state()` 对**所有**并发请求渲染成放行，于是一批请求同时捶同一个坏网关，而不封顶在
`half_open_max_probes`。原判据只说「配额不起作用」，这句把它补成「并发下不封顶」——两者不是
同一件事，前者像配置没读，后者是在线流量的形状。判据 `grep -rn "接了并发调用方" src/` 现量 1
（就是那句承诺本身），故这条到点事实此前**无任何登记**，2026-12-21 起在册于
`docs/progress/p8-round3.md` 格 10。
