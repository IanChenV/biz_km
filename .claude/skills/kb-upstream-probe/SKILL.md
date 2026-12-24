---
name: kb-upstream-probe
description: 要量上游（百炼 embedding / rerank / chat / judge / token 标定 / tool calling）或新写一个带凭据的探针时使用。含现成探针的命令（枚数现量，不写死）、三态判定与退出码处方、判别链（401/404/400）、凭据纪律。
---

# 量上游（步骤）

事实与已销账的读数在 `.claude/rules/model-access.md`，本文件只写怎么量、量完怎么交回。

## 1. 现成的探针

**枚数不进本文件**（活文档规矩）：现量 `ls src/kb/tools/probe_*.py | wc -l`。下面四条是最常用的
那几把的命令，不是全表——别把它读成「只有这四把」，也别在改标题时把枚数写回去。

```bash
DASHSCOPE_API_KEY=... uv run python -m kb.tools.probe_embeddings        # batch 上限 / dimensions 接受度
DASHSCOPE_API_KEY=... uv run python -m kb.tools.probe_llm_judge         # 判官三轴有没有信号
DASHSCOPE_API_KEY=... uv run python -m kb.tools.probe_token_calibration # 估算器与上游 input_tokens 比值
DASHSCOPE_API_KEY=... uv run python -m kb.tools.probe_tool_calling      # compatible-mode 认不认 tools
```

`probe_agent_tasks` 的档位是逗号列表，而**它的自检按档名点名**：注入档的码归属那一问只看
`answer-key` 档，所以只跑 `--tiers upstream` 会退 **1**（跑成了但表不构成基线，不是崩溃）。
要一张能当基线的真上游表，把桩档带上同跑（桩不吃配额）。**长命令交给人会被终端折行**（实测两次），
所以本仓把它收成一条短命令——取值与执行仍分两步，先取 key 再跑：

```bash
read -rs DASHSCOPE_API_KEY; export DASHSCOPE_API_KEY   # 从 stdin 读，不上命令行、不进 history
make probe-agent-real                                   # 就是 bash scripts/probe_agent_real.sh
```

`scripts/probe_agent_real.sh` 是本体，Makefile 只转调它（守卫一处真值）：它判 key 去空白后是否为空、
自取树锚、把 stdout+stderr 一起 tee 到 `$TMPDIR`，跑完**自己复核档位段有没有掉**。
退码原样透出，别按它自己那一句读成第二套三态。

跑完先读表头第二行「档位：」——它若写着「全是桩档，零真调用」，那这张表**不是**真上游读数，
哪怕 VERDICT 说「四条自检全过」。

`tools/reconcile_index.py` 不算探针（只读对账，不量上游），但同属「带凭据手工跑」那一族，
退出码口径一致（0 全绿 / 1 至少一篇非绿 / 2 旗标、配置或连接不可用）。

**交给人粘贴的命令必须真的是一行**：`-m` 与模块名之间断行，zsh 会先报
`Argument expected for the -m option` 再把模块名当独立命令（2026-12-23 格 31 §10 现量，
处方第一次被真人执行就死在折行上）。反斜杠续行同样不算——粘贴时那枚续行符会吃掉前面的空白。
**stderr 的首行可能是第三方的**（本机 `.env` 有解析不了的行时 python-dotenv 会先插一句
`could not parse statement starting at line N`），抄回台账时要连它一起抄，否则下一位读成我方输出。

都不进 `make test`（无网络、无凭据），要人手工跑。**退出码三态**：
`0` = 问题都有结论；`1` = 跑通了但某个问题没量出来；`2` = 没跑成（成因会增多，见下）。
**1 与 2 不是一回事**，别把「退 1」读成「上限是 0」。
**退 2 的成因不是一枚固定名单**：`probe_embeddings` 那批是「没凭据 / 旗标敲错」两枚，而
`probe_agent_tasks` 到 2026-12-23 格 31 已有**四枚**（旗标、配置、缺凭据、上游那一跳整体失败）。
所以照抄的是**分档**（0/1/2）不是枚数——新探针该往 2 里加成因，而不是为了对齐旧探针把一类失败
塞进 1。四枚成因共用一枚码，靠 stderr 那几句话分辨，不靠退码。

## 2. 一个探针的七条形状（照抄，别自造）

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
7. **上游整体失败走退 2 + stderr 人话，不走 traceback，也不走半张表**（2026-12-23 格 31 补）：
   key 失效 / 额度耗尽 / 连不通在**带真凭据那台机器上**是必然而非边角，而 traceback 交给读者的
   第一格是栈不是结论。catch 面**只许认 `llm/call.py` 的 `ModelCallError`**（那是「整条链没跑成」
   的唯一自有信号）——其余异常照旧往外逃：**量具自己坏了要长得像量具坏了**，翻成退 2 会把我方
   bug 说成账号问题。人话那几句要带分类（`kind`）、模型名、第几次尝试（401 / 429 / 400 的处置
   各不同，见第 3 节判别链）。
   **连带一条桩的落点（同批，格 31 自己的自伤）**：从被注入的客户端里抛我们自己的
   `ModelCallError` 会被 `run_call` 再分类一次（它不是 `KindedFailureError` 的后代），落
   `UNKNOWN` 并被重新包一层，于是用例断的是「第二枚的分类」而不是它以为在断的那一枚。
   造 `openai.AuthenticationError` + `httpx.Response(401)` 这种**上游那一跳的形状**，
   让 `classify` + `policy` 一起被走到。

## 3. 读数怎么判：判别链

**401 = 还没走到路由（key 不归属那台）；404 Model not exist = 路由在、名字不在那台的名单；
400 url error = 名字在名单但路由不对。** 三类错不能互相顶替。

由此得出一条会坑人的经验：`/models` 列举**不能**当「那台不含某族模型」的证明——它只是同向证据。
「平台不提供 embedding/rerank」这类话要说清是**被告知**还是**被测出**。

## 4. 凭据纪律

- 只走**启动**环境变量（`os.environ` 优先级高于 `.env` 文件），**不读也不写 `.env`**（模板禁手工维护，
  且里面的真值不该进任何输出）。**这句 2026-12-23 格 31 起有了一格前置**：`pymilvus` 在 import 期
  裸调 `load_dotenv()` 会把宿主 `.env` 整份灌进 `os.environ`，于是「不读 `.env`」在只写
  `Settings(_env_file=None)` 的探针上是**假话**（那关的是 pydantic 自己解析那一步）。机制、
  逐枚射程与判据命令在 `rules/model-access-02.md` 末条；量具侧的修法是
  `src/kb/tools/launch_env.py`（启动快照 + 构造 Settings 那一刻摘键），**新探针照它接**。
- **交回给人跑的外壳可以开一条显式授权通路，但门不许动**（2026-12-24 格 38 改口，原句是「本文件
  **不读也不写 `.env`**」）：`scripts/probe_agent_real.sh` 认 `PROBE_USE_DOTENV=1`，带旗标时它在
  spawn **之前** `set -a; . ./.env 2>/dev/null; set +a` 注键并只打一句「凭据来源：仓内 .env」，
  于是键属于启动环境、探针照旧只读 `os.environ`。三个条件，缺一条就不该开这条通路：
  ① **必须显式旗标**，默认档一字不改；② **必须吞 stderr**——现量：`.env` 里的坏行（未加引号含空格）
  裸 source 会把值的一段打进错误行（`BROKEN=one two three` → 「two: command not found」），
  与本文件「不回显任何值」的承诺直接冲突；③ **只住 shell 外壳**，探针本体一律不得读文件。
  取值判据（只回布尔，永不回值）：
  `PROBE_USE_DOTENV=1 bash -c 'set -a; . ./.env 2>/dev/null; set +a; [ -n "${DASHSCOPE_API_KEY:-}" ] && echo 键已落地 || echo 键未落地'`。
- 输出按口令 `sed` 脱敏后再贴进文档或工单；上游原文里常躺着账号与来源 IP。
- 换端点要与换 key **成对**：某些环境的 key 与模型列表互不相通，混用没有一个是能用的组合。
- 探针报「免费额度耗尽 / 配额」时，那说的是**这个模型**的计费状态，不是 key 失效——换一个已知可用
  的名字做对照再下结论。

## 5. 量完之后

- 抬默认值（例：`EMBEDDING_BATCH_SIZE`）是一次**显式改动**：改 `Settings` 默认 ⇒ 重跑
  `make env-example`，并在 rules 里注明新读数支持它。别把一个保守占位换成另一个没被观测支持的数。
- 新增上游调用点必须复用 `llm/{classify,policy,call,breaker}.py`，不得自己拼 try/except + sleep，
  也不得引第二条 vendor 客户端（见 `.claude/rules/model-access.md` 的「失败控制只有一个入口」）。