---
paths:
  - "src/kb/services/generation/**"
  - "src/kb/services/retrieval/**"
---

# 检索与生成半边的跨层规矩

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

### 生成半边的跨层规矩（P4 第二轮：`llm/{streaming,chat,rerank}.py` + `services/generation/`）

零迁移、零新依赖（rerank 用的 `dashscope` 早就在依赖里，只是此前没有生产实现）。这一轮把
「问题 → 带角标的答案」接上：`stream_chat` 是 `run_call` 的第一个流式消费者，`BailianReranker`
是 `Reranker` 协议的第一个生产实现，`services/generation/answer.py` 是两者与检索半边的装配点。
下面按「写错会静默出错」排序，完整推理在各模块 docstring 里，这里只留跨层的那一面。

- **四段流式预算传输层结构上表达不了，只能我们自己判**（`llm/streaming.py` 的全部立意）：
  `request_timeout` 传 float 会展开成 httpx2 四段同值，而 `read` 是**字节间**超时
  （收到任何字节就重置，含 SSE keepalive），`httpx2.Timeout` **没有总墙钟字段**；
  `stream_chunk_timeout`（默认 120s）**仅异步**，
  同步 `.stream()` 不受它保护。⇒ 首字 / 块间隔 / 整段三个语义超时由 `judge_deadline`（纯函数 +
  注入时钟）判，泵（daemon 线程 + 有界队列）只负责让一次阻塞的 `next()` 不再决定本层何时返回。
  要认的成本是**每条在途答案多一条线程**（形状同 `workers/heartbeat.py`）。
- **`stream_chat` 的 `finally` 只发停止旗标、不 join 泵线程**，而 `close()` 发生在泵里——所以
  **关流计数在替身级是竞态**：生成层与主链层的用例只断「开流几次」（`len(chat.calls)`），
  「每条开出的流恰好关一次」住在 `tests/test_llm_streaming.py`，那里泵是直接被测的。
  把这条搬上层的做法是给 `abandon()` 加 join，那会把一次关流阻塞算进用户时延。
- **`ChatOpenAI(request_timeout=None)` 是默认值，且 langchain 显式传 `timeout=None`**，绕过 openai
  自己的 `DEFAULT_TIMEOUT(600s / connect=5s)` 落到**完全无超时**。同理 `stream_usage` 在自定义
  base_url 下**不会自动开**（不给就没有 `tokens_output`，那一列只会恒为 `None`），
  `enable_thinking` **不是** ChatOpenAI 参数（要走 `extra_body`，实测平铺进顶层 JSON body），
  `max_tokens` 在线上 body 改名成 `max_completion_tokens`。这一组断言分**三层**：传进构造函数的
  参数、真构造出的 `ChatOpenAI` 实例上留下的值、最后一跳 body 里的键名——只断 kwargs 会放过
  「langchain 改名或吞字段」（`enable_thinking` 写进 `model_kwargs` 就是这一类：静默不进 body），
  只断实例又看不出我们到底传了什么。
- **`call(model)` 必须把「开流 + 首拉」都包在重试保护区内**才返回：`BaseChatModel.stream` 是
  生成器函数，实测调用它**不发任何请求**（`create` 在第一次 `next()` 里才跑），所以状态码错误是
  在**首拉**时抛的、不是在 `.stream()` 那一行（按 openai SDK 的旧印象推断会得到相反的结论，
  别照它改）。首拉留在保护区外，一次 429 与首字超时就会一起逃出 `run_call`，
  `stream_started` 的语义同时变假。交接后重试**整表关掉**（`is_retryable(stream_started=True)` 直接 `False`，不是按 kind 的
  黑名单——原先那张黑名单实测漏了 `CONNECT_TIMEOUT`，而交接后的读超时从 `next()` 里抛出来时分类
  恰恰就是它，放它过表的表现是「用户看到半截答案后来又收到一整段」）。
- **成功用的模型与尝试次数只能从 `on_report` 的最后一条 success 账里取**（`run_call` 不回传）。
  按链首猜 ⇒ `QaMessage.model` 与 `requested_model` 恒等，「降级到了 B」在库里说成 A 且零报错。
  一条 P5 接线时的实测补充：把它改成「取第一条 success」（`reversed` 改正序）是**等价变异**，红不了——
  `run_call` 一成功就 return，且一次 `complete()` 只跑一趟 `_generate`，一份 `reports` 里最多一条
  success。已写进 `_last_success_model` 的 docstring；只有入口级预算让一次问答跑多趟之后，那一列才
  重新有差别，届时别把「用例没红」读成判据错了。
- **`judge_deadline` 不收 `seen_content`**：「有没有吐过字」已由 `first_chunk_at is None` 表达，
  再传一个布尔就是两个真值来源，迟早互相矛盾。整段预算超限按有无首字折进 `FIRST_TOKEN_TIMEOUT` /
  `STREAM_STALLED`，**不新增 kind**——新增要连带改 `is_retryable` 的分区表与 `classify._BREAKER_GROUPS`，
  那两处判错的代价分别是「该重试的不重试」与「熔断永远空桶」。
- **SDK 自己那层重试必须关成 0，且两处一起关**（`llm/rerank.py`）。实测 dashscope 2.x 的 retry 环在
  `SyncTransport.request` 里，把 `self._client.send()` 包在 `for attempt in range(max_retries + 1)` 内，
  **注入 `http_client` 也绕不开它**，且 500 属可重试状态码——不关就是 `run_call(3) × SDK(3) = 9` 发
  捶上游，而熔断只看得见最后一跳。客户端级与 per-call 级谁覆盖谁在 SDK 里没有公开契约，实测两者
  **各自独立生效**：2026-12-09 的变异复验显示只删任一处**仍不发第二发**，
  `test_the_sdk_does_not_retry_underneath_us` 只在两处同时被删时才红。
  所以「删掉一处照样绿」是守卫而不是冗余，别顺手清理掉。
  `llm/embeddings.py` 的 `max_retries=0` 是同一条 doctrine。
- **两个 base 不是一回事，必须显式分键**：`Settings.dashscope_base_url` 是
  `.../compatible-mode/v1`，rerank 要的是原生 `.../api/v1`；Settings 无 env_prefix，它读的正是 SDK
  自己也会读的 `DASHSCOPE_BASE_URL`——部署侧一导出该变量，compatible-mode 的地址就会顶到 rerank
  通路上，而**下场不是报错**：404 被认成一次 `RERANK_FAILED` 降级，答案照出、只是排序退回融合序，
  没人会去查配置。因此新键 `dashscope_rerank_base_url` 独立一条，且
  `wiring.rerank_base_url_from_settings` 判的是「值里带 compatible-mode 路径段」而不是「与
  `dashscope_base_url` 相等」（后者会误伤两个地址指到同一网关的部署）。**不在 Settings 构造期挡**：
  顶错是一个取值问题而非跨字段矛盾，为一个没人会故意提交的值让进程起不来比排序退化更糟。
- **rerank 的裸 `ValueError`（空 query / 空 documents）不折进失败族**：那是调用方的形状 bug，不是
  上游故障，触网前就挡掉。放它进 `run_call` 会把一次编程错误记进模型健康度样本，还会喂熔断。
- **`RerankHit` 的所有权在 `llm/rerank.py`**：`llm/` 从不 import `services/`（实测只有
  `..core.errors` 与 `..domain.model_profile` 两条边），而 `services/retrieval/ask.py` 已经 import
  `llm.*`——类型定义若留在上层就是反向依赖。所以下层定义、上层 re-export（名字与 `__all__` 不变）。
  「响应可不可信」的判定（下标合法 / 不重复 / 分值有限）**留在 retrieval 侧**：那是我们的信任边界，
  不是供应商语义。
- **`SHRINK_CONTEXT` 的唯一执行点在 `generation/prompt.build_prompt`，且排在触网前**：`classify.py`
  写明「无法从异常推出上下文超长」，而 `run_call` 拿到 `SHRINK_CONTEXT` 时**不执行**它
  （`test_llm_call.py` 钉着）。缩的是**引用集**不是问题本身；二次仍装不下就 `context_overflow` 拒答，
  不交一个零来源的提示给刚说过「只能依据来源作答」的指令。
- **引用编号稠密 1..k 由装配循环保证，越界角标只发降级码、不静默**：`AnswerOutcome` 构造期就拒断档
  （「留原号、跳过被裁那条」在结构上完全自洽，只有这个闸门看得见它）。`dangling_markers` 只在
  **跑完**的答案上判——中断那条的最后一个标记可能是被截断的半个数字，报成「引用了不存在的来源」
  会把人指向模型幻觉，而实际原因是连接断了。
- **`profile` 必须显式传到检索入口**：`ask.py` 写明生产读路径漏传**不报错**，表现是某个库把
  `rerank_top_n` 调成 3 而线上仍交 5 条。`answer(...)` 因此把它做成必填参数，不给「忘记传」这个
  形状存在的机会；`ModelProfile.cache_key` 本轮补进 `max_output_tokens`（此前同模型同温不同输出上限
  的档位会共享客户端、拿错上限）。
- **失败分派表只有一处**（`answer.py` 的 docstring 五条）：检索挂了 502 **上抛**，不折成拒答——把
  基础设施故障伪装成内容缺失正是 `pipeline.py` 花力气避免的形状；`FAIL_FAST`（认证 / 参数 / 内容审查）
  原样上抛，只有 `REFUSE_WITH_SOURCES` 变 `model_exhausted` 并交出来源；交接后的失败看**有没有正文**：
  有则 `stream_aborted` 交半截真答案（那半截往往正是答案），一个字都没有是 502 而不是话术。
- **P4 认下的两条有损项，2026-12-13 步 P 各落了一半**（原先都写作「缺的是 P6 的出口」）：
  - `degraded_codes` 的**列**由迁移 `0004_qa_degraded_codes` 就位（`JSON NOT NULL`，默认空 list），
    **写者**现在是 `services/qanswer/records.py:record_answer`——`qa_session` / `qa_message`
    不再是零 ORM 构造点。判据**只在真库上分得开**：SQLite 兜得住「写侧漏带显式 list」，而 MySQL 的
    JSON 列不接受字面量 DEFAULT（裸 INSERT 撞 1364，读数见 `rules/migrations.md` 步 L），
    漏带就是 1364 或 `NULL`。2026-12-13 在真 MySQL 8.4 上回读到 `[]` 而非 `NULL`
    （`tests/test_api_chat_server.py`，8 passed），`citations` 同理。
  - `load_citations` 的 `DropReason` 分布**到日志了**：`build_sink_callbacks` 把 `CITATION_DROP`
    逐条发进事件账（`on_drop` 不折集合，定案 8；事件名与四格绑定钉在
    `tests/test_qanswer_records.py`）。**仍不到 `AnswerOutcome`**——终帧里没有那一格，
    「召回了但引用全被摘掉」在响应侧今天仍只有 `all_citations_dropped` 一句；而真栈那一发**零丢弃**，
    所以 `citation_drop` 事件本身**没有真依赖读数**，别把「发射点已接」读成「服务端已验」。
- **`on_delta` 的四条不变式在 2026-12-13 步 P 变成有牙的**（此前它只是 `outcome.py` 里备案过的
  「将来加参数」）。推理在 `services/generation/complete.py:171-183` 与 `api/stream.py:248-261`，
  这里只留跨层的那一面，且**每条都点名钉它的用例**——因为这一族写歪的形状全都不报错：

  - **发射点全仓一处**，紧跟 `pieces.append(text)`。从 `stream_chat` 那一层发要重抄一遍 `chunk_text`
    的判据，于是「什么算正文」有两个真值来源，而 usage-only 块与思考块恰好落在那条判据的边界上
    （`llm/chat.py` 口径 3、5）。钉的是 AST 而不是行为：
    `test_the_generation_module_has_exactly_one_delta_emission_point`、
    `test_the_emission_sits_behind_the_append_it_mirrors`、
    `test_nothing_above_the_emission_point_renders_a_delta_of_its_own`。
  - **恒等关系而不只是前缀**：正常答案的 delta 拼接串**等于**落库正文
    （`test_deltas_concatenate_to_exactly_the_stored_answer`），`stream_aborted` 时等于那半截真正文
    （`test_an_abort_midway_leaves_the_deltas_equal_to_the_half_answer`），四类话术拒答**恒空**
    （`test_a_budget_refusal_emits_nothing_before_the_final_frame` /
    `test_a_chain_that_never_produces_a_token_refuses_without_a_delta`）。⇒ 「一个 delta 都没收到而
    终帧带着话术」是合法形状，前端必须能只靠 `done` 渲染。`on_delta` **不参与聚合**：落库与终帧只用
    `on_answer` 交出的 `AnswerOutcome`，让 delta 通道也能结算就开出一个「客户端看到的」与「库里存的」
    分叉的窗口。
  - **回调永不抛**，注入位只接受 `api/stream.py:DeltaRelay.offer` 或等价产物。理由是 P5 那条 sink 教训的
    翻版：`_generate` 外面那个 `except Exception` 会把回调自己的异常收成假的 `stream_aborted`——
    队列满 / 客户端已走时若 `offer` 抛，表现是「流中断 + 半截正文」，真实原因却是我们自己弃流。
    relay 的另一半是**可封口**：`done` / `error` 之后 `stop()`，已排队的仍交出去而后续投递返回
    `False`（`test_a_stopped_channel_keeps_already_queued_events_and_reports_false`、
    `test_stop_is_idempotent`），所以任何失败路径都不会发第二串 delta。
  - **帧名五只、拼装点唯一**（`encode_sse`），且「不许有第六个名字」也是按 AST 数的
    （`test_the_frame_vocabulary_is_exactly_the_five_agreed_names`、
    `test_no_call_site_can_invent_a_sixth_frame_name`）。`ping` 有名字无发射点，条件是「没量到就不发」
    而不是「量到了不发」（见下面 keepalive 那一节）。

**本轮不主张服务端结论**：网络断言全部在注入的 httpx 替身 / 假 `ChatClient` 上真跑，但 SDK 参数
装配走的是真 `ChatOpenAI` 与真 `dashscope.Client` 构造。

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

**SSE keepalive 已量过两通**（2026-12-13 `kb.tools.probe_chat_model --with-raw`，thinking 两档）：
两发的 raw 注释行**都是 0**，所以帧层的 `ping` 有名字、无发射点（`api/stream.py:ping_frame`）。
「上游不会发」这句话仍未证——思考期的字节间隔在 flash 上是 0.121s、开思考时首字前静默 15.78s，
两种形状下会不会插注释行没有对照样本，因此条件是「没量到就不发」而不是「量到了不发」。

**上面全是「上游 → 我们」那一段的时钟；「我们 → 客户端」那一段今天也有数了**（2026-12-14 步 X 的
`kb.tools.probe_first_token`，真起 uvicorn + `curl -N`）：首字节 0.053~0.287s 且与 meta 帧逐字相同，
首个带正文 delta 1.298~1.866s。别把两段混成一句话——上游的首字超时（`first_token_timeout_seconds`）
与用户看见的首字之间还隔着一次检索，逐格读数与「首字节不能按 INSERT 次数归因」那条否证在
`rules/model-access.md`。

以下**仍未实测**：rerank 服务端 `documents` 的条数与长度上限（**通路本身已通**——2026-12-11 换按量计费的普通 key 后
两条重排路由都拿到了逐位相同的分值，见 `.claude/rules/model-access.md`；token-plan 那把 key 上「五个 rerank 名全回
`404 Model not exist`」是**换 key 之前**的读数，只留判别方法。未量的是**上限**这一件事本身）。
顺带一条**未经实测的形状提示**：重排接口自己带一个
`instruct` 参数（问答检索 vs 语义等价，FAQ 场景文档显式给了不同指令），而 `llm/rerank.py` 现在
不传它，取的是上游默认策略——真要调排序质量，这是我们没在用的一个旋钮，且它与 `documents`
上限同属「拿真上游量一轮再回来定口径」的清单）、
真流断开时 `OpenAITimeoutError` 落进分类表的哪一支。按 `tools/probe_embeddings.py` 的形状留了
手工探针的位置。**这两项已在 P6 落地**：探针是 `src/kb/tools/probe_chat_model.py`（六格读数在
`.claude/rules/model-access.md`，2026-12-13），REST 入口是 `api/chat.py` 的 `POST /v1/chat/stream`
（口径见 `.claude/rules/http-entry.md` 的「问答流式端点」）。仍没量的是上面点名的那三件。

### 会话序号在真 InnoDB 上的读数（P6 第四轮 步 V：`tests/test_qanswer_records_mysql.py`）

`services/qanswer/records.py` 口径 3 那句「**锁是这条的正确性来源**——没有它，同一会话的两个并发请求会
算出同一个序号」，2026-12-14 在真 MySQL 8.4 上第一次有读数，而读数把它拆成**两问**：

- **锁序列化写者**（成立）：A 按住父会话行不提交，B 的 `next_ordinal` 等过 A 的提交才拿到 1，账面
  `[0, 1]`。**耗时是承重的一部分**——不量 B 等了多久，「B 立刻拿到 1」与「B 等过锁拿到 1」不可区分，
  而后者才是这句话的内容，前者意味着锁根本没生效。
- **序列化不等于回读拿到新值**（这句此前没写，本轮补为口径）：若 B 在加锁**之前**已经发过一句普通
  SELECT，REPEATABLE READ 的一致读视图就在那一句建立；`FOR UPDATE` 必然成功（锁已释放），紧接着
  那句 `MAX(ordinal)` 读的仍是旧快照，于是又算出 0，插入撞 `uq_qa_message_session_ordinal`（1062）。
  ⇒ **那句「锁是正确性来源」有一句未写出的前提：本事务在拿锁之前不得已经建立一致读视图。**
  今天它安全的原因是 `api/chat.py:_settle_turn` 把 `next_ordinal` 放在该事务的**第一条语句**——
  是**语句次序**而不是设计。谁为「让调用方先读点别的」把一句 SELECT 挪到它前面，
  `test_a_read_view_opened_before_the_lock_still_collides_on_the_unique_index` 就是他的闸。
- **那笔账挂在隔离级别上而不是锁上**：READ COMMITTED 下同样交错**不复现**（每语句一个新视图，
  `MAX` 看得见刚提交的行）。**不主张生产该换 RC**——换隔离级别是影响整个服务的独立裁决。
  附带一条量具事实：`str(engine.url)` 把口令渲染成 `***`，照它建第二条引擎报 1045 而不是「级别没生效」，
  要 `render_as_string(hide_password=False)`（2026-12-14 首跑实测）。
- **锁粒度是行**：A 按住一个会话时，同租户另一个会话在 0.4s 上界内落定，不等也不报错。这条给
  「同会话并发会串行到锁超时」那句已认的成本划上界——否则它就从小量级扩大成「全站问答排队」。
- **序号是 `MAX + 1` 而非 `count(*)`**：删掉中间那一行后不回退（账面 `[0, 2, 3]`）。SQLite 上这条只能
  在内存里数行数，真库上「撞不撞那条唯一约束」才是它的内容。
- **一条被否证的注释**：`records.py:135-136` 写着「谓词带 `tenant_id`：锁一个别人的会话行，本身就是
  那条越权路径」。真库读数是**反的**——越权那一发等满 2.03s 拿 1205（主键等值定位先取到那一行的记录锁，
  `tenant_id` 不匹配是服务端在锁**之后**才过滤的），放锁后重跑才看得见谓词真正做的事：**回 0**（只挡
  读数）。于是「归属判定不住在 `next_ordinal`」比原先更硬：它连**防御性**作用都不剩。**今天不可达**
  （`api/chat.py:200` 的 `load_qa_session` 在起答案线程之前就把越权判掉），按本轮「只测不修」的裁决
  只记账；它是一条**未爆的代价**——将来有别的路径（后台重放、P8 机器人入口）把会话 id 直接喂进结算，
  「一个外人 id 就能让真主那一发卡住」就从纸面担忧变成可用形状。谓词该往哪儿挪是独立裁决。
