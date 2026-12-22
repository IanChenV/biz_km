---
paths:
  - "src/kb/api/mcp.py"
  - "src/kb/services/mcp/ledger.py"
  - "tests/test_api_mcp.py"
---
# http-entry · 第 30 片（G 格新增的手工作品，不在 2026-12-22 那次自动分片里）

> **这一片与第 31 片是手写的，不是 `context_rules_split.py` 的产物**：母文件 `http-entry.md` 已瘦到
> 分片索引桩且低于该工具的 `MIN_SPLIT`，重跑它对本册是 no-op，所以新口径只能直接落片并手改母桩索引行。
> **代价点名**：下次真有人重跑分片，这两片不会被工具重建——编号 30 / 31 是接续号（29 为止是自动片的最后一枚）。
> 逐格推理的正文住在 `src/kb/api/mcp.py` 与 `src/kb/services/mcp/reads.py` 的模块 docstring，
> 对外字段表住在 `docs/api.md` 的 `### GET /v1/mcp/servers` 与 `### POST /v1/mcp/servers/{server}/probe`。
> 两片只收「跨层、写错会静默出错」那几条 + 实测出处：本片是**端点侧 + 交出去的形状**
> （形状与连带、角色闸、子进程副作用、状态码语义、缺席不许顶成零值、什么不许出进程），
> 第 31 片是**拼账的口径**（两栏为什么不合并、allowlist 归属怎么闭合、为什么这是进程级事实）。
> 逐格读数在 `docs/progress/p8-round3.md` 的格 22（A/C/B/E/D）与格 23（F）。

## MCP 管理端一族：端点侧（2026-12-22 P8 第三轮 格 22 的 D：`api/mcp.py` + 第八枚角色闸）

**形状先说死**：两枚只读端点（第二枚是「手点一次探针」，仍是只读业务数据、只写进程账）、
零新配置、零新提交点、零新错误码、不分页、成功体不带 `meta`。四件事都带连带：
`tests/test_app.py` 的两张配额表**没加键**（加了就等于承认它该有提交点）、
`frontend/src/api/envelope.ts` **一字不改**（而这条「不改」由
`tests/test_frontend_stub_contract.py::test_the_meta_interface_matches_the_backend_meta_universe`
反向守着——新加一枚游标键必须同时改前端类型）、`docs/api.md` 两小节走 `tests/test_api_docs.py`、
`tests/test_api_docs.py` 的 `_CALLS` 补两发请求形状。
**M9 量过牙**：撤掉那两发只红**一发**（键集同集），成功码那一发照绿——因为 `_CALLS.items()`
是循环驱动侧，少了行就是**少跑**而不是失败。这一族里「忘了补形状」唯一的机器信号就是那发红。

- **第八枚角色闸：成员相同而常量独立，且它与另两枚是真子集关系**。
  `require_mcp_admin` 只放行 `{super_admin}`。它与 `_SUPER_ONLY_ROLES` **成员逐字相同**、
  与 `_AUDIT_READER_ROLES` / `_OPS_READER_ROLES`（各 `{auditor, super_admin}`）是**真子集**。
  现量判据（import 出来直接比，不是读注释）：
  `uv run python -c "from kb.services.acl.guards import _MCP_ADMIN_ROLES as A, _SUPER_ONLY_ROLES as B, _AUDIT_READER_ROLES as C; print(sorted(r.value for r in A), A==B, A<C)"`
  → `['super_admin'] True True`。**为什么这一格必须写死在文档里**：本仓到 2026-12-22 已有三例
  「两枚常量成员相同」（第六 / 第七 / 第八枚闸），它们是**有意分开**而不是没合并，
  但**今天没有任何一条断言能区分「刻意独立」与「忘了合并」**——只有把集合关系抄在这里，
  下一次有人把 `auditor` 加进 MCP 那一族时才知道自己改的是判定而不是补的是漏。
  与「第七枚角色闸」那次同形的另一句：**共享判定不共享裁决**。
- **闸排在建会话之前，排在任何账读之前**。探针是本册射程内**唯一一枚会起子进程的端点**，
  所以 403 那一发不许已经 fork 过一条进程——那不是「多花了几毫秒」而是「无权访问有副作用」。
  承重用例因此不是「够格的人读得到」，而是**不够格的人打这枚端点得 403 且账一次都没被读**
  （`tests/test_api_mcp.py`，量具 `before_cursor_execute`）。端点侧按调用式扫**零命中**
  （闸住服务层那条纪律的又一次兑现，风险形状与「审计账两面」那一节逐字相同：
  漏闸报 200 而不是 403，零痕迹）。
- **列表一次都不起子进程**。`GET /v1/mcp/servers` 只读配置 + 进程账；「顺手测一台」加进列表
  等于给每一次页面刷新加一次 fork——而页面刷新是无授权的读操作，这条界线一破就没有回头。
  界面侧的兑现是 `frontend/src/features/mcp/useMcpServers.ts` 的 `reload()` 里没有探针调用。
- **连不上是 200**。`unreachable` / `gate_rejected` 是**业务事实**，运维要在页面上看见它落在哪一台；
  做成 5xx 就同时犯两个错：界面永远读不到 `verdict`，以及把一次部署事实送进 5xx 告警面。
  404 与 409 各只有一句固定文案且**不回显请求里那串 server 名**（回显等于让探测者拿配置做字典），
  两枚码都不携带任何上游细节。
- **`never_probed` 由读端渲染，不是账里的成员**。`ledger.py` 的 `McpVerdict` 是 `Literal[...]`
  而不是 Enum 类，所以**规矩 11 那一族（SQLite 裸 `LookupError` / MySQL 静默折空串）在本面不可达**。
  但**别把「本表无 ENUM」抄成「不需要窄读」**——`rules/web-06.md` 那句「同一族换了理由仍然成立」
  在这里的载体是别的：`verdict` 是自由串，界面拿到成员外的值必须自己判档
  （`frontend/src/features/mcp/verdictTone.ts` 的兜底与 `never_probed` **同色不同标签**）。
