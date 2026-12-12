---
paths:
  - "src/kb/services/chunking/**"
  - "tests/test_chunking*.py"
  - "tests/test_eval_golden.py"
  - "src/kb/tools/probe_token_calibration.py"
---

# 分块口径与金标准指纹

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

### 分块口径（P3-1，改切分/渲染/合并前先读对应模块 docstring）

`chunking` 是纯函数层：只吃 `ParsedDocument`、只吐 `ChunkDraft`，签名里没有 ORM 类型 /
Milvus 客户端，运行时也不 import `Settings`（`from_settings` 走鸭子类型）。因此「只重切块不重解析」
的重建路径就是 `parsing.from_json_bytes` + `chunk_document`，在没有数据库的环境里也能重放。
这句话的边界要说准：`ChunkKind` 从 `db/models/enums.py` 取，那条 import 会执行
`db/models/__init__.py`（Alembic autogenerate 依赖它）并连带 `from sqlalchemy import Enum`，
实测 import `kb.services.chunking` 带进 143 个 sqlalchemy 模块与 `kb.db.models.content`，
但**不带进** `kb.core.config`——成立的是「无连接、无建表、无配置也能跑」，不是「图里没有
SQLAlchemy」。要把这条边界变成字面事实，得把枚举挪出 ORM 包（动 `db/models/__init__.py`，
与迁移门禁同处，故单列一轮），挪之前别拿「纯函数层」推断分块层可独立打包。
正文渲染**只允许**走 `parsing.node_lines`：分块侧另写一份「strip 每格 + 单空格连接 / 占位节点
只取 caption / 标题计入正文」的规则，`text_sha256` 圈定的正文就会与 `content_sha256` 悄悄分叉，
而「行身份判定走 `Chunk.text_sha256`」这条链就断了——`tests/test_chunking_serialize_parity.py`
与引擎的拼接回归是这一分叉的探测器。

几条会被人改错的口径：`ordinal` 从 0 稠密（`uq_chunk_version_ordinal` 最自然的满足方式），
`parent_ordinal < ordinal` 由构造防环，本轮 `parent_ordinal` 恒为 `None`；`text` 的前缀只带
**叶子标题一行**，上级标题变更只改 `section_path` 列、`text_sha256` 不变（否则调整一次文档
层级就触发全库重嵌）；表格与代码**不加**前缀；表格每组重复表头、caption 只在首组、跨页组
一律继承节点的 `(page_start, page_end)`（IR 没有逐行页码，按行数猜页是引用页码的静默错误源）；
列表前缀的序号是**项在源 ListBlock 内的 1 基下标**（跨块续编号是还原信息、块内重排才是错）；
短块合并永不跨 kind、永不跨 section，孤儿尾巴并入**下一节**的首个文本块（挂到自己节尾会误导引用）。

三个「建出来看着对、其实不对」的实测坑（都已在 `CHUNK_RULES_REVISION=2` 修掉，改回去金标准
指纹会炸）：表格首组的 caption 从未计入 token 预算，带 caption 的表能整组超一个 caption
（2026-12-08 实测：计入 → 组形状 (1,3)，不计 → (3,1) 且首组 79 token / 预算 60）；超长标题在
「`heading` 列 / 正文前缀 / 前缀预算」三处各算一次，列截到 512 而前缀不截，600 字标题配
`max_tokens=200` 会产出 160 个 601 token 的块（预算闸门形同虚设），现在 `SectionStack.push`
规范化一次、三处读同一个值，且前缀吃掉超过一半预算就退化为不加前缀；**先截断后 strip**
会让 `' '*600 + '甲'` 变成 512 个空格的标题列，用户文件里一个怪标题就是装配期 500。

token 是估算不是真分词：本机无 Qwen 词表，`dashscope` 的 `tokenization.count` 是逐条远程 HTTP，
所以 `ESTIMATOR_V1` 用纯整数规则（ASCII 字母数字连续段每 4 字符 1 token、空白 0、其余码位 1）。
中文真实约 0.6-0.9 token/字，本估算**高估 1.2-1.6 倍**；它是切块预算的唯一单位、**不是计费口径**，
`Chunk.token_count` 存估算值不留 0。换真分词器只改
`estimate_token_count` 一个函数并把 `ESTIMATOR_VERSION` +1（进 digest ⇒ 需全库重切）。

**「方向是刻意的、块只会切小不会撑爆」这句已被真读数限定住（2026-12-11 带凭据实测，
`tools/probe_token_calibration.py` 退 0，锚点是上游 `usage.input_tokens`）**：中文侧成立
（5 条比值 1.189-1.458、均值 1.31，与 1.2-1.6 的推算同向），但**长 ASCII 连续段与中英混排是反的**
——`ASCII 长串` 上游 86 而我们估 40（0.465），`中英混排` 73 对 53（0.726），`ASCII 散文` 也才
1.146。扣掉实测到的约 13 token 模板地板仍然是低估（86-12 对 40 ≈ 0.54），**不是分母假象**。
根因就在那条规则本身：「连续段每 4 字符 1 token」对有人类空格的散文接近，对无空格长串
（base64、压缩代码、长 URL、日志行）会整段按 4:1 折，而真分词器按子词切。**后果不是报错而是
预算闸门失去方向保证**：一个按 `max_tokens` 装的 ASCII 块，上游看到的可以是它的两倍，于是
`llm/` 的上下文预算与 `MILVUS_TEXT_SAFE_BYTES` 之外的「估算已挡住」这个前提在代码类内容上不成立。
本轮**只记录不改估算器**：样本是 8 条、只覆盖 `ESTIMATOR_V1` 一个点，不足以定新系数（改系数要抬
`ESTIMATOR_VERSION` ⇒ 全库重切），且按 `common/ascii/mixed` 分档修会立刻引入「分档边界」这个新错。
处置口径与 `CLAUDE.md` 里那条字节红线连起来看：`CHUNK_TEXT_MAX_STORE_BYTES` 与
`MILVUS_TEXT_SAFE_BYTES` 仍是唯一硬保障，token 估算在代码型内容上**只当弱信号**。

重切闸是 `ChunkConfig.digest()`，只覆盖影响 text 内容的字段（`_RECUT_FIELDS` +
`CHUNK_RULES_REVISION` + 估算器版本）；`path_separator` 只改一列、`max_text_bytes` 只影响告警，
两者**不入** digest。**digest 自 P3-2 第一轮起落进 `chunk.chunking_config_sha256`**（NOT NULL +
`DEFAULT ''`，迁移 `0002_chunk_plan_columns`）：该列是重切扫描的筛选谓词，若可空则
`NULL != :digest` 求值为 UNKNOWN，历史行会被**静默排除在「需重切」之外**——那个错误方向最难发现，
所以空串是有意取的「未记录」哨件，与仓库一般的「空串 vs None」偏好相反。同批新增的
`chunk.node_indices` 反而是 `JSON NULL`：MySQL 8.4 的 JSON 列不接受字面量 `DEFAULT`，要 NOT NULL
只能写 `server_default=text("(json_array())")`，而那串在测试用的 SQLite 上不是合法 DDL
（`tests/conftest.py` 直接 `create_all` 会当场炸）；写路径恒赋值，所以 NULL 有两种成因
（迁移前的历史行 / 绕过写路径的手工行），判读时要与 `chunking_config_sha256` 一起看，不能只看它。
**两个新列都不建索引**（digest 全库通常一两个取值、选择度接近 0；`node_indices` 从不进谓词），
由 `tests/test_indexing_chunks.py` 的「索引集合与上一轮逐条相同」钉住——否则「加列顺手加索引」
会把一个 0 收益的决定变成永久成本。超 `max_text_bytes` 的块
**不截断不丢弃**，照常发射并挂 `OVER_MILVUS_TEXT_CAP` note——分块只留痕，拒整版还是放行由编排裁决。

**两个字节数不是一回事，别互相顶替**：`MILVUS_TEXT_SAFE_BYTES=12288` 是索引侧舒适区（按 Milvus
`VARCHAR(16384)` 的两种单位解释都留了余量；超了究竟是被拒还是只降 BM25 **本机未测**，P3-2 不能
拿「照样能入索引」当事实），`CHUNK_TEXT_MAX_STORE_BYTES=65535` 是 `chunk.text` 的 MySQL `TEXT`
红线（列宽是我们自己声明的，越过去 INSERT 必然 1406）。后者定义在 `chunking/config.py` 而不是
`draft.py`（那里放着另外两个列宽常量）：`ChunkConfig` 要按它校验舒适区，而 `draft.py` 已经
import `config`，反向就是循环；两个字节数并列也为了让「别互相顶替」在源码里就看得出来。
它由 `ChunkDraft.is_storable` 与 `ChunkPlan.summary()["not_storable"]` 标出，并在 note 文案里
点名 65535——一个 120KB 的代码块是普通用户内容（实测 `Code(text="x = 1\n" * 20000)`），
`parse_max_bytes` 默认 50MB，分块层拦不住这种形状，所以**「有 note」推不出「能入库」**。
反方向由一条构造期不变式保证：`max_text_bytes > CHUNK_TEXT_MAX_STORE_BYTES` 直接拒
（`ChunkConfig.__post_init__`）。不挡就会破留痕承诺——note 只在 `text_bytes > max_text_bytes`
时发，把舒适区抬到红线之上就产出一块「`is_storable is False` 而 notes 为空」的计划，唯一的
运维线索静默，只剩一个没人读的计数字段。`by_kind` / `not_storable` / `notes` 三列分开计数，
混成一个数就让编排层分不清「取舍待定」与「已知必然失败」。

`chunk_max_tokens` 与 `chunk_min_tokens` 的矛盾在 **Settings 构造期**就拒（`_validate_chunk_budget`，
与 `_validate_model_resilience` 里的 `llm_total_budget_seconds > llm_first_token_timeout_seconds`、
`llm_retry_cap_ms ≥ llm_retry_base_ms`、`breaker_min_calls ≥ breaker_failure_threshold`、
`breaker_max_open_seconds ≥ breaker_open_seconds` 同一族）：原先只在
`ChunkConfig.from_settings` 才炸，于是坏配置能构造成功、一路走到入库 worker 里才失败——
而 worker 的失败没有「这是运维配错」这个形状。跨字段校验的通用教训是「加了校验不等于校验会触发」，
`tests/test_config.py::_CONSTRAINED_PAIRS` 因此成对写反方向用例（只测超限测不出比较符写反），
并按**两个** env 键名逐个断言报错文本——只 `match=` 一侧等于没钉住「报错要说清另一侧该改谁」。
`tests/test_chunking_serialize_parity.py::_body` 的剥前缀判据取引擎自己的 `_prefix_of`，
不按「heading 列非空」推断：`heading` 列无条件写，前缀还要过退化档，两者在长标题下分叉，
按列推断会让一条正确的等式失败并把故障指向引擎（`test_the_degenerate_prefix_still_concatenates_back`
是这一条的回归探测器，删掉判据它就红）。
确定性靠「全返回元组、`set`/`dict` 不参与影响输出的遍历、纯整数运算」，金标准指纹字面量
（`test_chunking_engine.py`）是跨进程哈希序漂移的唯一抓手，失败即人审重新取值。
指纹的编码口径要分清两级：**note 的 `detail` 文本参与 `fingerprint()`**（`_encode("note", code,
ordinal, detail)`），而 `_FINGERPRINT_FORMAT` 只掺在首段里代表「字段集合与编码方式」这一级。
于是改 note 文案会改变**受影响那批文档**的指纹而不必抬 `_FINGERPRINT_FORMAT`（抬号是让
**所有**文档一起变，两者范围不同），改文案的人要预期金标准炸一次。反过来，本轮加的那条
65535 分支没有让金标准 `93b41cd1af18ce1d` 移动——不是它不影响指纹，而是金标准样本在
`max_text_bytes=150` 下最大草案才 182 字节，**永远走不到**那一支；新分支由
`test_a_block_too_big_for_the_column_says_so_in_the_note` 一类用例单独钉。
「金标准没动」不等于「新代码路径不进指纹」，这两件事在不同样本上。

本轮新增的有损项：`Code.language` 不进 `text`（污染 BM25）也不加列；`merged_ranges` 不参与表格
渲染（回填值已在行内，去解析两套适配器专有格式会引入新的漂移链，留后台展示）；源文件从 7 开始
编号这类列表起始值 IR 没记，不猜；v1 不做 overlap（相邻块拼接顶替，P5 评测显示跨块断裂再加
`overlap_tokens`）。**那条前提在 P5 第一轮结束后仍未被本机回答**：`evaluation/spans.py` 的断裂判定
是结构判定（看 `parent_id + ordinal` 的断洞），金标表里 `structural` 恒 0 而 `gaps` 非零处全部落在
「标注稀疏」一侧，也就是本轮**没有跨块断裂的证据**，`overlap_would_help` 只是个计数器不是结论；
语料只有这个宽度，判不了「真实文档会不会断」，见 `.claude/rules/evaluation.md`。
