# rules/generation.md 的带日期读数与沿革抄录（2026-12-20 外迁）

正文逐字来自 rules/generation.md，不做改写；约束本体仍住在 rules 里，本文件只是证据本体。

### 生成半边的跨层规矩 · P4 第二轮的交接口沿革

来源：`rules/generation.md`「生成半边的跨层规矩（P4 第二轮）」一节的引言段（该节其余各条与全部现行约束仍留在 rules 里）。

零迁移、零新依赖（rerank 用的 `dashscope` 早就在依赖里，只是此前没有生产实现）。这一轮把
「问题 → 带角标的答案」接上：`stream_chat` 是 `run_call` 的第一个流式消费者，`BailianReranker`
是 `Reranker` 协议的第一个生产实现，`services/generation/answer.py` 是两者与检索半边的装配点。
下面按「写错会静默出错」排序，完整推理在各模块 docstring 里，这里只留跨层的那一面。

### 生成半边的跨层规矩 · P5 接线时的实测补充（`_last_success_model` 等价变异）

来源：同文件同节「成功用的模型与尝试次数只能从 `on_report` 的最后一条 success 账里取」那条 bullet 的尾部；约束首句与「按链首猜」的反例仍留在 rules 里，等价推理另见 `services/generation/complete.py:_last_success_model` 的 docstring。

  一条 P5 接线时的实测补充：把它改成「取第一条 success」（`reversed` 改正序）是**等价变异**，红不了——
  `run_call` 一成功就 return，且一次 `complete()` 只跑一趟 `_generate`，一份 `reports` 里最多一条
  success。已写进 `_last_success_model` 的 docstring；只有入口级预算让一次问答跑多趟之后，那一列才
  重新有差别，届时别把「用例没红」读成判据错了。

### 生成半边的跨层规矩 · 2026-12-11 token-plan 真读数（`enable_thinking` 与 `stream_options`）

来源：同文件同节「其中两条已在 2026-12-11 拿到真读数」一段及其后两发 bullet；它的前文「本轮不主张服务端结论」那一段仍留在 rules 里，公网百炼一侧的同源读数与「恒置 `False` 在两台网关上都承重」那句话住在 `rules/model-access.md`。

**其中两条已在 2026-12-11 拿到真读数**（端点 `token-plan.maas.qianwenaiapi.com/compatible-mode/v1`、
模型 `qwen3.7-plus`。**读之前先注意：部署当天稍晚已整体脱离 token-plan 换成公网百炼的按量计费
key**，见 `.claude/rules/model-access.md`——换端点后**只重认了其中一半**：公网百炼上 `qwen3.7-max` 在**没传**
`enable_thinking` 时照样回 `reasoning_content`，即「网关默认开思考」在两台都成立；但
「传 `false` 就把 `reasoning_content` 整个键拿掉」与「`stream_options` 单独出现回 400」两条
**只在 token-plan 上证过，新端点未重测**。而「token-plan 的 `/models` 名单里有 `decision-model`」
那一族读数只描述那台，对我们现在的端点没有意义。用的都是裸 HTTP
打服务端语义，**不是**生产 `llm/chat.py` 的一次调用——
「我们把 `enable_thinking` 放进了 body」仍由那三层构造断言说话，这里补的是「放进去之后服务端认不认」）：

- `enable_thinking` **被服务端真生效**，不是「200 + 静默忽略」：`false` 时响应
  `message` 的键集就只有 `['content', 'role']`（`reasoning_content` **整个键不在**）；
  `true` 时同键存在且实测 1454 字；**不传这个字段时它有 506 字**——也就是
  **这个网关默认开思考**。⇒ `wiring.decision_chat_spec_from_profile` 那句恒
  `enable_thinking=False` 是**承重**的而不是保险：漏掉它不会报错，只会让每一发决策请求默默多带上
  数百 token 的思维链（时延与费用一起涨，`tokens_output` 那列的口径也跟着变）。
- 顺带一条会把自己坑掉的形状：`stream_options` 单独出现（不带 `stream: true`）直接
  **400** `invalid_parameter_error`，报的是 `'stream' and 'stream_options' must be set together`。
  手工试参数时容易把它误读成「这个网关拒 `enable_thinking`」——本次第一轮就是这么撞上的。

### 生成半边的跨层规矩 · SSE keepalive 的两通实测（2026-12-13）

来源：同文件同节「SSE keepalive 已量过两通」一段；现行约束「`ping` 有名字无发射点、条件是「没量到就不发」」仍留在 rules 里 `on_delta` 四条不变式那一族的最后一条。

**SSE keepalive 已量过两通**（2026-12-13 `kb.tools.probe_chat_model --with-raw`，thinking 两档）：
两发的 raw 注释行**都是 0**，所以帧层的 `ping` 有名字、无发射点（`api/stream.py:ping_frame`）。
「上游不会发」这句话仍未证——思考期的字节间隔在 flash 上是 0.121s、开思考时首字前静默 15.78s，
两种形状下会不会插注释行没有对照样本，因此条件是「没量到就不发」而不是「量到了不发」。

### 生成半边的跨层规矩 · 「我们 → 客户端」段的首字节实测（2026-12-14 步 X）

来源：同文件同节「上面全是「上游 → 我们」那一段的时钟」一段；逐格读数、三条不能往上报的读法（含「`meta→正文` 是检索 + 生成首字的合计」）的本体一直住在 `rules/model-access.md` 步 X 那一节。

**上面全是「上游 → 我们」那一段的时钟；「我们 → 客户端」那一段今天也有数了**（2026-12-14 步 X 的
`kb.tools.probe_first_token`，真起 uvicorn + `curl -N`）：首字节 0.053~0.287s 且与 meta 帧逐字相同，
首个带正文 delta 1.298~1.866s。别把两段混成一句话——上游的首字超时（`first_token_timeout_seconds`）
与用户看见的首字之间还隔着一次检索，逐格读数与「首字节不能按 INSERT 次数归因」那条否证在
`rules/model-access.md`。

### 会话序号在真 InnoDB 上的读数 · 步 V 的逐格读数与被否证的注释

来源：同文件「会话序号在真 InnoDB 上的读数（P6 第四轮 步 V）」一节的引言段、bullet「锁序列化写者」与后面 bullet「锁粒度是行」「`MAX + 1` 而非 `count(*)`」「一条被否证的注释」；**留在 rules 里没动的是承重的两格**——「序列化不等于回读拿到新值」（拿锁之前不得已建立一致读视图）那条前提与「那笔账挂在隔离级别上」那条（含「不主张生产该换 RC」与量具事实）。

`services/qanswer/records.py` 口径 3 那句「**锁是这条的正确性来源**——没有它，同一会话的两个并发请求会
算出同一个序号」，2026-12-14 在真 MySQL 8.4 上第一次有读数，而读数把它拆成**两问**：

- **锁序列化写者**（成立）：A 按住父会话行不提交，B 的 `next_ordinal` 等过 A 的提交才拿到 1，账面
  `[0, 1]`。**耗时是承重的一部分**——不量 B 等了多久，「B 立刻拿到 1」与「B 等过锁拿到 1」不可区分，
  而后者才是这句话的内容，前者意味着锁根本没生效。

（同节再抄一段：本节后面 bullet「锁粒度是行」「`MAX + 1` 而非 `count(*)`」「一条被否证的注释」三格，逐字如下。）

- **锁粒度是行**：A 按住一个会话时，同租户另一个会话在 0.4s 上界内落定，不等也不报错。这条给
  「同会话并发会串行到锁超时」那句已认的成本划上界——否则它就从小量级扩大成「全站问答排队」。
- **序号是 `MAX + 1` 而非 `count(*)`**：删掉中间那一行后不回退（账面 `[0, 2, 3]`）。SQLite 上这条只能
  在内存里数行数，真库上「撞不撞那条唯一约束」才是它的内容。
- **一条被否证的注释**：`records.py` 写着「谓词带 `tenant_id`：锁一个别人的会话行，本身就是
  那条越权路径」。真库读数是**反的**——越权那一发等满 2.03s 拿 1205（主键等值定位先取到那一行的记录锁，
  `tenant_id` 不匹配是服务端在锁**之后**才过滤的），放锁后重跑才看得见谓词真正做的事：**回 0**（只挡
  读数）。于是「归属判定不住在 `next_ordinal`」比原先更硬：它连**防御性**作用都不剩。**今天不可达**
  （`api/chat.py` 的 `load_qa_session` 在起答案线程之前就把越权判掉），按本轮「只测不修」的裁决
  只记账；它是一条**未爆的代价**——将来有别的路径（后台重放、P8 机器人入口）把会话 id 直接喂进结算，
  「一个外人 id 就能让真主那一发卡住」就从纸面担忧变成可用形状。谓词该往哪儿挪是独立裁决。
