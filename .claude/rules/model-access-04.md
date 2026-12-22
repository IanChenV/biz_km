---
paths:
  - "src/kb/api/stream.py"
  - "src/kb/domain/model_profile.py"
  - "src/kb/tools/probe_chat_read.py"
  - "src/kb/tools/probe_chat_model.py"
  - "tests/test_tools_probe_chat_model.py"
  - "src/kb/services/generation/complete.py"
---
# model-access · 第 04 片（自动分片，内容逐字搬自 `model-access.md`）

> 母文件 `model-access.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


### 生成侧的量具：`probe_chat_model`（2026-12-13 步 N 落，**六格读数已取**）

`src/kb/tools/probe_chat_model.py`（通路 + 报告 + CLI）与 `src/kb/tools/probe_chat_read.py`
（常量、数据类、判定、解析，**不 import 通路层**，依赖单向）+ 95 条离线用例
（`tests/test_tools_probe_chat_model.py`）。现行的是这两条：真触网那一格（`make_sampler` 的取样闭包走真
`BailianChatClient`）在 `client=` 缝之外没有别的替身法；而 `raw_control` **整段有离线覆盖**——
`transport=httpx.MockTransport(...)` 是它唯一的注入缝，别去 patch 网络层凑数。逐文件覆盖率与「未盖住的
是哪几格」是带日期读数，这些逐发读数与沿革在
`docs/progress/rules-readings/model-access.md`「步 N 量具的覆盖率明细」一节（2026-12-20 外迁）。
拆分的方向选在**读数层出去**而不是报告层出去：报告要用 `Measurement` / `RawRun` / `MEASURE_POLICY`，
反向拆会形成循环 import。入口名 `kb.tools.probe_chat_model` 靠再导出保持不变，公开面一个字没改
（用例仍从入口模块 import，只有一处例外：patch `Settings` 必须打在 `probe_chat_read` 上——
名字在**定义它的模块**里查，打入口会静默失效）。
它回答三问、落成六格读数：目标名（默认 `qwen3.8-flash`，带 `qwen-plus` / `qwen3.7-max` 两个已知 200 的对照）
在当前公网百炼 `DASHSCOPE_BASE_URL` 上跑不跑得通；**被 langchain 丢掉的思考期吃掉多少秒**
（决定 `llm_first_token_timeout_seconds=15.0` 动不动）；`stream_usage=True` 的 usage-only 块、
静默块与上游 keepalive 各是什么形状。走生产链（真 `BailianChatClient.stream` + 真 `stream_chat`，
单一注入缝 `client=`），不新建 vendor 客户端；退 0/1/2 同 `probe_embeddings` 的口径
（0 = 有结论，1 = 至少一问未测出，2 = 没凭据或旗标敲错，**顺序是旗标 → 配置 → 凭据**，已实测退 2 那一发）。

**六格读数（2026-12-13，两通真跑，均退 0）**：量具是 `kb.tools.probe_chat_model --thinking both
--with-raw`，宽预算 120/300 那一发；凭据走生产那一对，由人放进进程环境——**代理不读 `.env`，输出
只印 host 与 key 长度**，问句固定且不含业务数据。表体（五个名字 × 两档的首块 / 首个正文字 / 块数 /
最大间隔 / raw 帧数）在 `docs/progress/rules-readings/model-access.md`「步 N 六格读数表」一节（2026-12-20 外迁）。

逐格结论与**它不能顶替什么**：
- **格 1 通路**：`qwen3.8-flash` 在生产凭据 + 公网 compatible-mode 上 `stream=True` **两档都跑通**，
  而档位的死活替身级永远看不出来（`ChatStub` 不吃真上游）。
  这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「步 N 格 1 通路的逐发读数」一节（2026-12-20 外迁）。
- **格 2 延迟（结论与计划原文相反，要按这一条读）**：四个 OK 格里 **`首块` 与 `首个正文字` 逐字相同**
  （0.803/0.803、2.159/2.159、0.537/0.537、15.78/15.78）。原因是构造的：`derive_stats` 取
  `arrivals[0]` 当 `first_byte`，而 SDK 迭代器在思考期**一个块都不给** ⇒ 那个减法（`first_text −
  first_byte`，报告里印成「思考 0.0s」）**恒等于 0**，它量的不是「模型不思考」，而是「SDK 通道
  把思考期整段塞进了首字时钟」。计划写的「两组延迟的差值就是被 langchain 丢掉的思考期」在
  SDK 通道上**不成立**；思考期的长度只能读 (a) 同名 off/on 的首字对照，或 (b) raw 通道的
  reasoning 帧。**连带推论（这一格最有用的部分）**：思考期整段计入 `first_token_timeout_seconds`
  ——flash 是 +1.36s（0.803→2.159，无碍），`qwen-plus` 是 **+15.2s（0.537→15.78，已超生产 15.0s）**，
  所以「开思考的模型在生产链上会被判死」是**直接读数**，不是从宽预算推导出来的（报告那句
  「推导」指的是**预算档**是宽的，不是指首字那个数本身要推）。`15.0` **本轮没动**：
  生产默认 `enable_thinking=False`（`domain/model_profile.py` 的字段默认与
  `build_default_profile` 的入参默认都是 `False`，未绑档位的知识库走 `llm/wiring.py:
  default_profile_from_settings` 拿到的就是它），off 档两个名都在 1s 内；
  要抬它得连带抬 `llm_total_budget_seconds=45`（跨字段构造期闸）。
- **格 3 raw 对照**：裸 HTTP 里的 `reasoning_content` 帧第一次给 `chat.py` 口径 7（langchain 的 delta
  转换丢掉思考）拿到直接对拍证据，此前它只是推理。另有一条不要写错：**「静默块 = 思考块」这个等式
  不成立**——全部静默块都落在首字**之后**（由 `arrivals[0]` 即首字可推），这份读数不主张它是什么。
  这些逐发读数与沿革在 `docs/progress/rules-readings/model-access.md`「步 N 格 3 raw 对照的逐帧读数」一节（2026-12-20 外迁）。
- **格 4 usage-only**：四个 OK 格里恒 **1** ⇒ 帧层必须过滤，且过滤点只有一个
  （`services/generation/complete.py` 的 `if text:` 之内）。
- **格 5 keepalive**：两发 raw 的**注释行都是 0** ⇒ 这一发没看到上游发 keepalive，但单点观测
  不足以判「不会发」（两发的首字前静默形状差一个量级，没有对照样本）。所以 `api/stream.py:ping_frame`
  **仍无发射点**，条件从「没量到」改成「量到了再说」。
