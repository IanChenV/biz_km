---
paths:
  - "src/kb/llm/**"
  - "src/kb/tools/probe_*.py"
  - "src/kb/tools/launch_env.py"
  - "src/kb/domain/model_profile.py"
  - "src/kb/core/config.py"
  - "tests/test_llm_*.py"
  - "tests/test_config.py"
  - "tests/test_model_profile.py"
  - "tests/test_tools_probe_chat_model.py"
  - "tests/test_tools_probe_embeddings.py"
  - "tests/test_tools_probe_first_token.py"
  - "tests/test_tools_probe_tool_calling.py"
---
# model-access · 第 02 片（自动分片，内容逐字搬自 `model-access.md`）

> 母文件 `model-access.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **同一族名字会在账号侧被单独关掉，而「换名即通」就是判据（2026-12-22 现量，`docs/progress/p8-round3.md`
  格 16 §4）**：三通隔离栈的 EMBED 跳在 03:28Z 还全绿，03:31Z 起同一把 key、同一个 base_url、同一条
  生产链（`BailianEmbedder` + `embed_batch`）当场 400 `bad_request`，原文是
  `Access denied, please make sure your account is in good standing … overdue-payment`。
  对照三发把成因判开：`qwen3.7-text-embedding` 与 `qwen3.7-text-embedding-flash` **同一句被拒**，
  而 `text-embedding-v3` **通**（1024 维）、生成通路 `probe_chat_model` 退 0（首块 0.817s）。
  所以那是**这一族 embedding 名字的账单/开通状态**——不是 key 失效、不是整账号封死、不是路由坏了。
  **与上面 2026-12-13 那条「生成链曾被账号模式卡住」同形而不同族**：那条是 403 `AllocationQuota`
  （免费额度），这条是 400 + 账单状态词；处置人都是账号侧，但两句话不许互相顶替（规矩 10）。
  一条会坑人的取舍：**「换个名字能取回向量」不等于那条测量可换名继续跑**——既有索引那半边是
  旧模型写的，换名查询就是拿两个向量空间做点积，读出来的 recall 是噪声而不是分数；且换名要连
  `EmbeddingSpec` 与集合一起重建（它是「声明维度 vs 实际长度」这条判据的唯一探测器），
  那是语料重灌而不是一个参数。
  **这条今天多了一维「复跑对照」，而它否证的是本条自己的时态**（2026-12-22 现量，
  `docs/progress/p8-round3.md` 格 17 §3）：同日 03:57Z 起**零用户动作**，检索那一跳（既有的
  147 行向量 + 一次查询 embedding）走通了。所以那发 400 是一次**瞬态**，而上一通把它写成了一件
  **状态**——后果不是措辞不准，而是它成了一条**永久前置**：照那句写，§9 与 §8 两格根本不该被开出来。
  处置是给判因加一维：**账单/开通类的拒答必须带复查时刻**，否则「这一族被关掉」在下一通里就会被读成
  「这一族一直关着」。`kb-upstream-probe` 第 4 条只要求**同一轮内**补对照（证「当时被拒」），
  跨小时那一问（证「现在仍被拒」）此前**没有任何判据**，从今天起补上。
  **未被否证的那半句照旧成立**：成因是账号侧而不是代码侧，也不是 key 失效（那三发对照没变）；
  且**不许反向概括**成「账单类 400 都是瞬态」——2026-12-13 那发 403 `AllocationQuota`
  **没有自愈读数**，两族不互顶（规矩 10）。
- 重排**两条路由都通**：`/compatible-api/v1/reranks`（OpenAI 兼容形状，回 `results[{index,
  relevance_score}]`，不带文档正文）与 `/api/v1/services/rerank/text-rerank/text-rerank`（原生形状，
  回 `output.results[{document.text, index, relevance_score}]`）**同一批文档给出逐位相同的分值**
  （0.86552… / 0.55958… / 0.03455…）。我们生产走的是原生 SDK `Client.rerank.create`，即后一条。
  「仍未实测」清单里那条「这把 key 到不了 rerank 通路」已不成立；**仍成立**的是 `documents` 的
  条数与长度上限未量、`instruct` 参数我们没在用。
- **生成链曾被账号模式卡住，不是被路由卡住**：403 `AllocationQuota: Free quota exhausted` 说的是**那
  一个模型的免费额度**加上「仅免费额度」模式，不是 key 失效也不是端点坏——换名即通就是证据。默认档
  已于 2026-12-13 换成 `qwen3.8-flash`，而 `.env` 若仍写着旧名那条卡点照旧成立 ⇒ **真栈用例不继承
  `.env` 的模型名**，见 `docs/progress/p6-round3.md` 的「步 P 的读数」。同族一条承重读数：公网百炼与
  token-plan **都默认开思考**（没传 `enable_thinking` 也回 `reasoning_content`），故
  `wiring.decision_chat_spec_from_profile` 恒置 `False` 那一条在两台网关上都承重。
- 这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「生成链被账号模式卡住的那组状态码」一节（2026-12-20 外迁）。
- 现行结论：那张「三台主机 × 四条路由 × 五个名字」的矩阵**今天没有生产意义**，只留下判别方法
  （401 / 404 / 400 那句仍在上面）；`/models` 列举**不能**当「这台不含向量」的证明——同向证据不是独立
  证明，「被告知」不等于「被测出」。
- 这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「token-plan 那把 key 的逐条读数」一节（2026-12-20 外迁）。
- **`Settings(_env_file=None)` 不等于「这条链读不到 `.env`」，而上面那句「真栈用例不继承
  `.env` 的模型名」今天有了一条同族的前置**（2026-12-23 格 31 现量，`pymilvus` 3.0.4，
  `uv.lock` 钉 `>=3.0,<4.0`）：`pymilvus/settings.py` 模块顶部是 `from dotenv import load_dotenv`
  + 一句**裸** `load_dotenv()`——它把宿主 `.env` 的每一枚键写进 `os.environ`，而 pydantic-settings
  读的就是 `os.environ`。`_env_file=None` 只关掉「pydantic 自己去解析文件」那一步，关不掉已经
  进环境的值。于是任何一条走到 pymilvus 的 import 链（`kb.services.agent.nodes` 就是一条）都会
  让「凭据只走进程环境变量」这句**在有 `.env` 的机器上静默失效**：门读的是
  `settings.dashscope_api_key`，而那个值早被人灌进来——门从来没响过，不是没踩到。
  判据（只输出布尔，不回任何值）：
  ```bash
  env -u DASHSCOPE_API_KEY uv run python -c "
  import importlib, os
  print('DASHSCOPE_API_KEY' in os.environ)          # False：启动环境里没有
  importlib.import_module('kb.services.agent.nodes')
  print('DASHSCOPE_API_KEY' in os.environ)          # True：一条 import 链就请进来了
  "
  ```
  **射程按模块数而不是按措辞数**（同一批六枚探针，三命中三不命中）：受影响
  `probe_llm_judge` / `probe_token_calibration` / `probe_agent_tasks`；不受影响
  `probe_embeddings` / `probe_tool_calling` / `probe_chat_model`（后三枚的 import 面不经过
  向量库那一族）。判据是逐枚 import 后回布尔，别拿「探针都走 `llm/` 所以都一样」概括——
  那是一句没数过的话。修法与三条射程边界在 `src/kb/tools/launch_env.py`（启动环境快照 +
  构造 Settings 那一刻摘键），不在这里。连带一条**与上面「换端点要与换 key 成对」同族**的：
  `uv run` 自己**不**注入 `.env`（uv 0.12.5，`--env-file` / `--no-env-file` 都是 opt-in），
  所以「用 uv 跑就一定干净」也是假话——干净与否取决于 import 了谁。
