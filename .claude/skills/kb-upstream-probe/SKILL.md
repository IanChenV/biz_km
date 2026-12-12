---
name: kb-upstream-probe
description: 要量上游（百炼 embedding / rerank / chat / judge / token 标定 / tool calling）或新写一个带凭据的探针时使用。含四把现成探针的命令、三态判定与退出码处方、判别链（401/404/400）、凭据纪律。
---

# 量上游（步骤）

事实与已销账的读数在 `.claude/rules/model-access.md`，本文件只写怎么量、量完怎么交回。

## 1. 现成的四把探针

```bash
DASHSCOPE_API_KEY=... uv run python -m kb.tools.probe_embeddings        # batch 上限 / dimensions 接受度
DASHSCOPE_API_KEY=... uv run python -m kb.tools.probe_llm_judge         # 判官三轴有没有信号
DASHSCOPE_API_KEY=... uv run python -m kb.tools.probe_token_calibration # 估算器与上游 input_tokens 比值
DASHSCOPE_API_KEY=... uv run python -m kb.tools.probe_tool_calling      # compatible-mode 认不认 tools
```

`tools/reconcile_index.py` 不算探针（只读对账，不量上游），但同属「带凭据手工跑」那一族，
退出码口径一致（0 全绿 / 1 至少一篇非绿 / 2 旗标、配置或连接不可用）。

都不进 `make test`（无网络、无凭据），要人手工跑。**退出码三态**：
`0` = 问题都有结论；`1` = 跑通了但某个问题没量出来；`2` = 没凭据或旗标敲错。
**1 与 2 不是一回事**，别把「退 1」读成「上限是 0」。

## 2. 一个探针的六条形状（照抄，别自造）

1. **走生产那条链**，不是裸 HTTP：`BailianEmbedder` + `embed_batch` + `run_call`。用裸 HTTP 量出的
   上限回到我们自己的切批口径下可能不成立。
2. **网络只收敛在一个注入点**（`Prober` 一类的缝），这样判定逻辑有离线用例覆盖。
3. **判定三态**：只有 `BAD_REQUEST` / `CONTEXT_TOO_LONG` 算「上游对这个请求形状说了不行」。
   401 / 429 落在第 64 批上说的是凭据坏了或上游坏了，**不是**「上限是 64」。
4. **失败点之后立刻补一发 `batch=1` 对照**：对照也失败，或同一形状自己一拒一过（那是抖动），
   **整轮结论作废**，而不是被写成上限。
5. **VERDICT 打到 stdout**，人抄回 `.claude/rules/model-access.md`，并注明日期与「这只覆盖本机
   这一次观测，不是容量结论」。
6. 不进 `make test`，不进 CI。

## 3. 读数怎么判：判别链

**401 = 还没走到路由（key 不归属那台）；404 Model not exist = 路由在、名字不在那台的名单；
400 url error = 名字在名单但路由不对。** 三类错不能互相顶替。

由此得出一条会坑人的经验：`/models` 列举**不能**当「那台不含某族模型」的证明——它只是同向证据。
「平台不提供 embedding/rerank」这类话要说清是**被告知**还是**被测出**。

## 4. 凭据纪律

- 只走进程环境变量（`os.environ` 优先级高于 `.env` 文件），**不读也不写 `.env`**（模板禁手工维护，
  且里面的真值不该进任何输出）。
- 输出按口令 `sed` 脱敏后再贴进文档或工单；上游原文里常躺着账号与来源 IP。
- 换端点要与换 key **成对**：某些环境的 key 与模型列表互不相通，混用没有一个是能用的组合。
- 探针报「免费额度耗尽 / 配额」时，那说的是**这个模型**的计费状态，不是 key 失效——换一个已知可用
  的名字做对照再下结论。

## 5. 量完之后

- 抬默认值（例：`EMBEDDING_BATCH_SIZE`）是一次**显式改动**：改 `Settings` 默认 ⇒ 重跑
  `make env-example`，并在 rules 里注明新读数支持它。别把一个保守占位换成另一个没被观测支持的数。
- 新增上游调用点必须复用 `llm/{classify,policy,call,breaker}.py`，不得自己拼 try/except + sleep，
  也不得引第二条 vendor 客户端（见 `.claude/rules/model-access.md` 的「失败控制只有一个入口」）。