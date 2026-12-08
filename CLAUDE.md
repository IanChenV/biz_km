# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 常用命令

```bash
make sync        # uv 安装全部依赖（含 dev）
make up          # 起本机依赖：MySQL / Redis / MinIO（colima 需先启动）
make lint        # ruff check
make fmt         # ruff format + --fix
make type        # mypy
make test        # pytest -q
make test-cov    # 覆盖率报告
make run         # uvicorn 热重载
make revision m=xxx  # 依据模型变更生成 Alembic 迁移
make migrate     # 迁移到 head
make env-example # 由 Settings 反向生成 .env.example
```

单个测试：`uv run pytest tests/test_health.py::test_liveness_is_green_without_dependencies -q`

## 环境约束

- Python 固定 3.13（`.python-version`）。3.14 下 langchain-milvus 等包不支持。
- 本机 Apple Silicon 8GB 内存跑不动 Milvus Standalone：`milvus_uri` 留空即用嵌入式
  Milvus Lite（3.2.2，纯 Python 重写，与 2.x 的 C++ segcore 不是同一代，行为差异不能
  按 2.x 的旧印象推断）。**Lite 不支持 RBAC/认证、schema 变更、单集合并发写**；
  partition key 语法上支持，但 `describe_collection` 不回显该标记，本机无法证实布局。
  因此权限与分区相关改动必须在 `docker/milvus.yml`（Linux）上验证，不能只在 Lite 上
  通过就算完成。Lite 另有三个会静默的坑：ARRAY 字段不能建标量索引（ACL 谓词只能是
  扫描期过滤）；BM25 的 IDF 只在 segment 内统计，排序与服务端不同；3.x 的 `.db` 是
  目录，与 2.x 文件不兼容。中文 BM25 依赖 `jieba`（milvus-lite 的 `chinese` extra，已进
  dev 依赖；服务端自带），缺包时建集合直接报错，不会静默退化成 standard 分词；Lite 的
  BM25 分值取负返回且按 best-first 排序，检索层不要再按 distance 降序重排。
- `.env` 不入库，`.env.example` 由 `make env-example` 生成，禁止手工维护模板。
- Docker Hub 本体不可达，但 mirror 可达（实测 2026-12-07）：`docker.m.daocloud.io`、
  `dockerproxy.net` 拉得到镜像，`mysql:8.4` 有 aarch64 构建，容器内默认 UTC。因此
  `make up` / `make migrate` / `alembic check` 都**可以**在本机真跑，只是要走 mirror：
  临时 override 文件把 image 换成 `docker.m.daocloud.io/library/...`，并且用
  `DOCKER_CONFIG=<只含 {"auths":{}} 的目录>` 绕开 `credsStore: desktop`（本机
  `docker-credential-desktop` 不在 PATH，报错像凭据问题而非网络问题）；覆盖了
  `DOCKER_CONFIG` 就没有 `currentContext`，必须再显式 `-H unix://.../.docker/run/docker.sock`。
  本机 Docker VM 实测 8 CPU / 4.1 GB，Milvus Standalone（etcd+minio+milvus）仍不在
  这个内存预算里，权限与分区那条只能留在 Linux 上验。

## 架构要点

### 数据分层的第一原则

**MySQL 是唯一真相源，Milvus 是可随时重建的派生索引。** 任何内容变更先在 MySQL 落库，
再同步到向量索引；索引丢失或 schema 变更的重建成本是可接受的，因此不做「先写向量库」
的优化。

### 迁移与模型的一致性怎么证

门禁不连库：`tests/test_migrations.py` 用**两条 DDL 流离线比对**——模型侧在
`create_mock_engine("mysql+mysqldb://", …)` 上 `create_all`，迁移侧跑
`alembic upgrade head --sql`，归一化后逐语句必须等价。四个坑：

- mock engine 的 executor 收到的是 **DDL 元素**，`str(element)` 会退回默认方言
  （ENUM 变 VARCHAR、丢 AUTO_INCREMENT），必须显式按 MySQL 方言 compile。
- `op.create_table` 里 `use_alter=True` 的外键被 SQLAlchemy 后置给 metadata 收尾，
  迁移没有 metadata 这一层，**约束会静默消失**。环形外键必须在 upgrade 末尾显式
  `create_foreign_key`，在 downgrade 里先 `drop_constraint`（否则 InnoDB 报 3730）。
- downgrade 里**不要为将被 DROP TABLE 的表单独 `op.drop_index`**：外键列若只有模型声明的
  那一个索引，MySQL 报 1553 拒绝删除。这条离线文本比对看不见（语句本身合法），只在真库
  执行时炸——2026-12-07 在 MySQL 8.4 上实测到，已补一条结构规则拦住同类写法。
- 别拿空 SQLite 的反射当日常 `alembic check` 的替身：CHECK 与 ENUM 在 SQLite 侧不可见。

真库复核（mirror 起 MySQL 8.4）已跑过一次，结论：`upgrade head` → 21 表 / 259 列 / 32 外键
/ 91 索引 / 1 CHECK，`downgrade base` 只剩 `alembic_version`，`alembic check` 无待办变更；
全库 collation 均为 `utf8mb4_0900_ai_ci`，中文列注释往返正常，ENUM 拒非法值（strict），
环形外键 `ON DELETE SET NULL` 与 `label_assignment` 的 CHECK 都在真实 INSERT 上验证过。
这批**不随提交重跑**（CI 无 MySQL），改模型后需手工再跑一次。

离线侧同一批对象数出来是 **21 表 / 258 列 / 32 外键**（`Base.metadata` 直接累加，`kb.db.base`，
另 `import kb.db.models` 才注册全）。与真库的 259 列差的那 1 列就是 `alembic_version.version_num`
——alembic 建的版本表只有这一列（`Impl.version_table_impl`，`.venv/.../alembic/ddl/impl.py:166-179`
只声明了它一个 `Column`；该方法在 alembic 各方言与本项目内都没有被覆盖，实测只有一处定义一处调用），
而它不在 `Base.metadata` 里。所以这不是模型与迁移漂移（两条 DDL 流逐语句等价已由门禁证明），而是两次统计的**口径**不同：
真库那条把版本表算进了列数却没算进表数。原查询文本没留档，无法复核它的 WHERE，改模型后重跑真库时
请显式分列「模型表」与「含 alembic_version」两组数，别再留一个孤零零的 259。索引那一栏（真库 91）
**没有**对上：离线只有 60 个 `Index` 对象 + 20 个 `UniqueConstraint` + 21 个主键，凑不出 91，且
`information_schema.statistics` 是按索引的**列**出行而非按索引出行，多列索引会重复计数。因此 91 这个
数只能当作「当时那条查询的真实返回」，不能拿来跟模型侧比对——要比就重跑真库并同时留下 SQL 文本。

`utf8mb4_0900_ai_ci` 的代价要记着：实测 `'Ä'='A'` 与 `'a'='A'` 都为真，所以 slug 的唯一索引
区分不了大小写与重音（`kb-40` 与 `KB-40` 撞 `uq_knowledge_base_tenant_slug`）。需要大小写
敏感的那一列必须显式声明 `_bin` / `_as_cs` 排序规则，不能指望全局口径。

探针表（`tests/test_db_common.py` 的 `_probe_widget`）注册在 `Base.metadata` 上，用完要
`metadata.remove`，否则 `create_all` 造幽灵表、autogenerate 把它写进迁移。

时间戳精度是另一个「建出来看着对、其实不对」的点：MySQL 接受 `DATETIME(6) DEFAULT (now())`，
但 `now()` 无 fsp 参数，**默认值只有秒精度**（实测 `MICROSECOND(created_at)=0`），同一秒批量
写入的分块会失去排序依据。所以 `TimestampMixin` 同时挂 ORM 侧 `default=utc_now` /
`onupdate=utc_now`，`server_default` 只是绕过 ORM 写入时的兜底。另外 `now()` 取的是**会话
时区**：实测把会话设成 `+08:00` 后 `now()` 立刻偏移 8 小时，而 `UTC_TIMESTAMP(6)` 仍是 UTC
且带微秒。容器默认 `time_zone=SYSTEM`（即 UTC）才让「naive UTC」成立，部署时必须显式钉住
UTC，否则这个兜底会写错时间。

### ACL 判定只有一处

权限判定逻辑只允许存在于 `src/kb/services/acl`，检索、问答、后台、机器人入口一律调用它，
不得各自实现过滤条件。曾出现的风险是同一套权限在多处拼装 filter 表达式，改动漏掉一处即
造成越权可见。检索结果必须严格过滤，无「管理员调试绕过」路径进生产。

权限来源是**企业微信通讯录**同步下来的组织树 + 导入时上传者打的标签，而不是第三方文档平台
的文档级权限（企微/钉钉/飞书均不提供企业内全量文档 ACL，外部文档导入已从范围中移除）。

### RAG 链路

```
导入 → services/parsing（结构化 IR）→ services/chunking
     → services/indexing（Embedding + Milvus upsert）
查询 → services/retrieval（dense + BM25 → RRF → rerank）→ services/generation（引用 + 拒答）
```

IR 先行：解析层输出结构化中间表示（标题层级、表格、代码块、页码），分块只看 IR，
不直接碰原始 PDF/DOCX。这样替换解析器不影响分块与检索。

### 解析层的口径与静默坑（P2 实测，改适配器前先读对应模块 docstring）

公开入口只有 `parse_document(raw, file_name=..., mime_type=..., limits=...)`，适配器不从
`services/parsing` 导出。四条契约是刻意的：页码**从 1 开始**，`None` 表示该格式没有页概念
（md / txt / docx / xlsx）；两条摘要不能合并（`ir_sha256` 含解析器标识，用来筛「需重解析」，
`content_sha256` 只含规范化正文，用来判「向量可复用」）；超限抛 `ParseTooLargeError`
**不截断**；零可检索内容抛 `EmptyParseError`，不返回「解析成功的空文档」。判空的口径是
`serialize.has_retrievable_text`（与 `content_sha256` 同源，只有占位节点算**有**内容——扫描件
不是解析失败），**不能按节点数或 `char_count` 判**：`|   |   |` 是一张合法的空白表，节点数 1、
`char_count` 也可能非零，而正文为 0；按它判会让 version 落成「解析成功但检索不到」，且
`content_sha256` 等于空串摘要（与任何另一份空正文同摘要）。上限来自 `Settings.parse_*`，
与 `ParseLimits` 默认值的一致性由 `tests/test_parsing_limits.py` 钉住。

探测层（`registry.py`）的 PDF 签名分两档：**偏移 0 直接定性**，出现在前 1024 字节的别处必须
以 `%%EOF` 收尾才算（`%%EOF` 在文件里**出现过**不算——讲 PDF 结构的说明文档就把它抄在代码块里）。
不这么分，一篇引用 `%PDF-` 的 md/txt 会与自己的扩展名冲突而被拒成 415。

会静默出错的形态（每条都是本机实测，不是旧印象）：

- **Markdown**：数「源里有几个单元格」必须按 markdown-it 看到的样子算——它先剥掉行首的
  `>`（`>` 后无空格也剥）与列表记号、再跑表格规则，不剥就会对一份**没丢字**的引用块表格发
  `table_cell_dropped`（丢字账目造假比不记更坏）。切行也不能用 `str.splitlines()`：它比
  markdown-it 多认 U+000B/000C/001C-001E/0085/2028/2029 六种换行，正文里混进一个就让
  `token.map` 的行号整体错位，实测结果是该报的丢字告警**一条都不发**（拿分隔行数了格子）。
  表头与分隔行列数不符时 markdown-it 整块退回段落，字不丢但形状丢了，这里发
  `table_not_recovered`；PDF 侧刻意**不发**同名告警（无框线表没有可靠触发条件），两边不一致
  是有意为之，别互相"对齐"。代码块有**两种** token：围栏是 `fence`，四空格缩进是
  `code_block`，只认前者的话整段缩进代码不进 IR 且**零告警**（实测过）。改适配器时把
  `parser.parse()` 出现过的 token 类型与 `_handle_*` 的分支对一遍，别只测自己记得的写法。
  「IR 里没有对应容器」的形态也要留痕：表格格子只能是字符串，装不下 `ImagePlaceholder`，
  所以格子里的图按 alt 并入正文并发一条带源行号与列号的 `unsupported_object`（无 alt 时
  格子仍是空，但告警照发）。反过来，产出了 `ImagePlaceholder` 的块**不能**再报
  `empty_block_skipped`——那是把有产出的块说成丢了，会让运维去查一段没丢的内容。
  列表项里的代码块 / 图片 / HTML 必须先 `_break_list_context` 落地父层再 emit，否则节点排在
  整个列表之前（实测：`- 项目一` 里的围栏块跑到了 ListBlock 前面），拆成两段列表换回阅读顺序
  是刻意的取舍。`_RULES_REVISION` 已抬到 r3。
- **PDF**：无 ToUnicode 的 Identity-H 子集字体有两种静默失败。映射不到的 CID 被 pdfminer 吐成
  字面量 `(cid:N)`（文本非空、不报错），已按占位符出现次数聚合成一条 `glyph_not_mapped` 告警，
  占位符原样留在 IR 里；**错位映射判不出来**——实测 GB1 排序下 CID 4664/5445 抽成「综啐」，
  看着是正常汉字，这一档只能靠真实样本复核。判据必须是占位符而不是「字体是不是 CID 字体」：
  reportlab 的 `STSong-Light` 同样没有 `ToUnicode`，但保留 `UniGB-UCS2-H` 引用，抽出照常。
  加这条告警把 `_RULES_REVISION` 抬到 r2，代价是全部 PDF 的 `ir_sha256` 变化并被筛成需重解析，
  这是刻意的选择。无框线表格（只有对齐或只有横线）`find_tables()` 返回空，只能退化成正文——
  因此 PDF 侧刻意**不发** `table_not_recovered`
  告警（没有可靠触发条件，误报比不发更可害）；表格 bbox 内的行**也在** `extract_text_lines()`
  里，不剔除就是同一份文字既进 `Table` 又进 `Paragraph`，但剔除只能按**字符 + 非空单元格**判：
  按「整行 + bbox」判会把与表格同一水平带、端头伸出边界的正文行整行吞掉（超出格子的半截
  `Table` 不认、行又不算正文，且零告警）。字符归属必须与 `Table.extract` 的判据逐条一致
  （字符水平/垂直中点落在单元格框内，`table.py:426-432`），否则「被表格认领的字符」与
  「进了 Table 的字符」两个集合错开，一侧是重复一侧是丢失；空单元格不认领（它的字在
  `extract()` 里没有落点）。顺带两条容易连带的错：「这页有没有文字层」只能按库给的行判，
  按过滤后的正文行判会让整页只有表格的表单页既出 `Table` 又排进 OCR 队列；残片文本要交给
  `utils.extract_text` 重建，`extract_text_lines()` 的 `chars` **不含**词间补出来的空格
  （实测 `'name dept city'` 逐字符拼接得 `'namedeptcity'`）。前者不改变现有 IR（r2 的判定等价于
  未过滤的行），后者只对被表格切开的片段生效——改变 IR 的是剔除口径本身，`_RULES_REVISION` 已抬到 r3。
- **DOCX**：`w:outlineLvl` 只有 0-8 是大纲级别，**9 是「正文」哨兵**（python-docx 自带模板的
  `TOCHeading` 实测就是 9），不筛掉会让一段正文 `+1` 后被压成 6 级标题并附带两个假告警；
  表宽是**全表**属性，逐行各算各的会让 `Table` 拿到 ragged 行抛裸 `ValueError`，而
  `core/errors.py` 只把 `AppError` 映射成 4xx，用户文件的形状问题于是变成 500；
  `merged_ranges` 与表头一律按 **IR 行序**——整行为空的行被跳过后，沿用 XML 行序会把合并标到
  表外；声明的表头行若正是被跳过的那行就**不认表头**（宁可没有，也不把数据行顶成列名，
  表头会被分块层当列名重复进每个表格分块）。以上四条改变 IR，`_RULES_REVISION` 已抬到 r2。
- **XLSX**：不能用 `read_only=True`（该模式的 workbook 没有 `merged_cells`，且 `max_column`
  会被只设格式没赋值的格子撑大）；`merged_cells.ranges` 是 `set`，不排序展开会让 `ir_sha256`
  随进程哈希漂；`ws.max_row` 会因纯格式单元格虚高，所以行列上限只能按**扫描进度**判；公式按
  `data_type == 'f'` 认（写成文本的 `=1+1` 是 `'s'`），数组公式的 value 是对象必须取 `.text`
  （`str()` 带内存地址，会让同一文件两次解析摘要不同）；`dt.date` 读回带午夜、`dt.timedelta`
  读回是对象，两者都要显式渲染，否则一格有值的数据会变成空串；百分比格存的是 `0.5` 不是 `50%`。
- **文本类**：GBK 文件必须走 `gb18030` 回退并把最终编码名记进告警；禁止 `errors="ignore"`
  （静默吃汉字）；含 NUL 判二进制拒收。BOM 判定表必须**长签名优先**：UTF-32-LE 的
  `FF FE 00 00` 头两字节正是 UTF-16-LE 的签名，按 UTF-16 解会得到「每个字符前夹一个 NUL」
  的正文且**不报错**——实测解析成功、`fallback_encoding` 告警照发、`char_count` 照算非零，
  只有中文全变成占位符，这类错在元数据上完全看不出来。无签名的 UTF-16/UTF-32 仍按二进制
  拒收（没有别的确定性依据可判）。
- **内存**：XLSX 满上限单张表（20000 行 x 200 列）实测 43.5-46.6s、峰值 RSS 1.09-1.11GB，
  而 `parse_xlsx_max_rows/cols` 是**每 sheet** 口径，工作簿没有总格数闸门——P3 排 worker 并发
  预算必须按这个数算，或下调默认上限。
- **只能拿真文件复核的部分**：真实 Excel/WPS 的 sharedStrings 与自定义数字格式、真实企业 PDF 的
  CID 字体与自定义 Word 中文样式名，测试夹具全是同一批库自写自读（自证风险）。批注、图表、
  透视表不进 IR 也不逐格检测（满上限时逐格读属性是四百万次访问），属已知有损项。

Milvus 侧的已知陷阱：服务端 BM25 需要 jieba 中文分析器；`insert` 对重复主键不去重（用
`upsert`）；批量写入后不要手动 flush（产生大量小 segment）；segment 行数 < 1024 时走
暴力扫描；compatible-mode 的 sparse 输出在配置错误时可能返回 200 + 空向量。

### 模型接入

统一走阿里云百炼。LLM 用 `langchain-openai` 的 ChatOpenAI 打 compatible-mode；
Embedding / Rerank 用 `langchain-community` 的 DashScope 原生类。凭据只从环境变量读取，
`Settings.require_dashscope_key()` 在调用点显式失败。

**可切换范围是刻意的边界**：`ModelProfile`（`domain/model_profile.py`）只包含生成模型与
Rerank 模型，**不含 Embedding**。Embedding 换模型等于换语义空间，老向量立刻失效且不会报错，
因此全系统只有一套向量口径。将来真要多种向量，做法是「一 embedding profile 一个 collection」
的并行索引，不是把 embedding_model 塞进 profile。

档位绑定在**知识库**上，由管理员配置（P1 建 `model_profile` 表 + `knowledge_base.profile_id`）；
用户不可自选。没绑定时用 `llm/wiring.py: default_profile_from_settings()`。

### 模型失败控制只有一个入口

分类与决策在 `llm/policy.py`，熔断状态在 `llm/breaker.py`，配置翻译在 `llm/wiring.py`。
调用点不得自行拼 try/except + sleep 重试。三条已定的规则容易写错，改动前先读这三个文件：

- **已经向用户吐过 token 就不重试**——重复输出比缺一截更糟，此时只能走降级或拒答。
- **降级不静默**：响应要能看出实际用了哪个模型、是否 degraded，否则用户拿到弱答案会当成正常答案。
- **没退路时给来源，不给编造的答案**（`Action.REFUSE_WITH_SOURCES`）。

### HTTP 层约定

所有响应走统一信封 `{success, data, error{code,message}, meta?}`，构造入口是
`core/errors.py: error_envelope()`。异常到响应的映射由 `register_error_handlers` 完成：
`AppError` 子类携带 code/http_status；校验失败只回传字段路径与原因，**不回显提交值**；
未知异常统一 `internal_error`，不泄漏内部结构。就绪探针 `/readyz` 真实探测依赖，
degraded 时同时返回 **HTTP 503**——编排器只看状态码，200 + degraded 的 body 等于让故障实例
继续接流量；`/healthz` 不探测依赖，永远 200。

## 阶段划分

P0 基座 → P1 数据模型 → P2 解析 IR → P3 分块/向量化/入库 → P4 检索与生成 →
P5 评测与可观测 → P6 后台与 REST API → P7 企微登录与通讯录 → P8 企微机器人入口。
后续路线图（知识治理闭环、反馈进排序、钉钉/飞书身份映射）尚未 task 化。
