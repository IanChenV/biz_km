---
paths:
  - "tests/server_gate.py"
  - "tests/test_mcp_stdio.py"
  - "tests/test_api_agent_mysql.py"
  - "tests/test_agent_flow_server.py"
---
# agent · 第 09 片（自动分片，内容逐字搬自 `agent.md`）

> 母文件 `agent.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/agent.md`「2026-12-11 那四发 probe_tool_calling 真读数」一节（2026-12-20 外迁）。

一条**新暴露出来、此前没写过的形状**：带 tool_calls 的响应**可以同时有非空正文**（实测
`parallel=False` 那发 139 字、`parallel=True` 那发 60 字）。任何「有 tool_calls 就当没有正文」的
写法（例如为了决定要不要把中间文本透给用户而读 `content`）都是错的；本轮 nodes 没有这样写，
但 P6 做流式出口时会第一次被需要。

以下**仍未实测**：`tool_choice` 各取值的支持度、**流式**下非法 `arguments` 的可见性
（探针跑的是非流式，`invalid_tool_calls` 在流式增量里怎么拼仍未看）、真上游产畸形 `args` 的四种
撒谎形状在本模型上的实际分布（本次四发全部「被拒 0」，等于一次都没触发）、
`tool_calls` 的 `id` 是否**恒**唯一且非空（本次四发都拿到了可用的 id——探针走的是
`toolcall.py` 那条转换，空或重复会被 `turn_of` 当场判成「响应不可信」而报失败，四发全过说明
**这四发**没问题，但探针没有把这一条写成独立断言，不能当契约）。仍未跑的还有：LangGraph 在常驻进程里的
线程 / 事件循环交叠（同步 `.invoke()` 之外还有一层它自己的执行器）。**MCP 那一族要按两半说**（2026-12-20）：
`initialize` 握手、`tools/list`、`tools/call` 在 stdio 上**已有进程级读数**（`tests/test_mcp_stdio.py`，
下面「MCP 的 stdio 层」一节点名）；仍**零读数**的是鉴权、`tools/list_changed` 热更新、
`streamable_http` 传输，以及**任何非本仓自写的 server**。**已认的有损项**：订单字段形状没有
任何真实依据（是为验「多业务工具注册表」而造的第二个形状，不是对外契约）；限额是全公司一张表（真实
标准按职级 / 城市 / 舱位分档）；`ToolExecutionError.detail` 的上游原文在这一层没有日志出口，与 P4 记的
`DropReason` 分布不出门同属 P6 观测面（P4 那三条里的「`degraded_codes` 无列」已被迁移 `0004` 解掉，
见 `.claude/rules/generation.md` 那条）。

**2026-12-19 P8 第一轮给本层第一次拿到真环境读数**，两份新档各证一侧、互不顶替：
`tests/test_api_agent_mysql.py`（真 MySQL 8.4 + 替身向量与替身决策）证的是**落库那一侧**——
`audit_log` 的 JSON 列在真库上往返、`request_id` 与 `actor_id` 两条外键、跨连接的提交与回滚
（上面那格「仍未跑」里的真库审计写入就此有读数）；`tests/test_agent_flow_server.py`
（四样前置齐备的隔离栈，走 `tests/server_gate.py:module_gate`）证的是**只有整链给得出的那一族**：
两条链的分岔证据（**2026-12-21 起是 `meta.chain` 与工具账**——原列在这里的「帧形状分岔」随任务 2
接线作废，两档帧形从此相同）、引用只能来自 agent 自己发过的那次 `kb_search`、每枚引用追得到真库活行与
真 standalone 活行的交集、真模型自己挑的工具名与参数脱敏、局外人档零证据、同一会话先 fixed
后 agent 仍只有一个落库点。两档合起来**仍不主张**：`tool_choice`、流式下的畸形 `args`、
常驻进程里 LangGraph 的执行器交叠、也**不主张首字延迟**——
（MCP 那一族曾在这句里，2026-12-20 起它由**第三份档**单独证到进程级，见上面「MCP 的 stdio 层」；
这两档本身仍不跑 MCP。）
`TestClient` 取回的是整截响应体，所以那一档的墙钟只进 `sp.report` 读数、不进断言
（同上那条量具限制写在 `rules/evaluation.md` 的对照表下面）。**这句的理由自 2026-12-21 起换了一半**：
原先它还叠着一条「agent 那一档整档没有中间帧」，而任务 2 的接线让 agent 档也逐块外吐，
两档帧形从此逐字同形——承重的那条从「那一档没有中间帧」变成「TestClient 拿不到逐帧到达时刻」，
结论没变而支撑变了，**别把这句读成「delta 已可按时钟断」**。
**接线没有动定案 6**：`compile(checkpointer=None)` 一字未改，本轮没有 HITL 也没有断点续跑——
「让 HTTP 走到这张图」与「给这张图加状态持久化」是两笔裁决，混在一格里会把三天的活变成两周。
