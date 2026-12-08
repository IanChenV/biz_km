# biz-km

企业级智能知识库：把散落的制度文档、台账、手册导进来，做成带权限的混合检索与 RAG 问答，
最后从企业微信机器人问出来。身份与组织树来自企微通讯录，模型统一走阿里云百炼。

> 本文件面向人。给编码代理看的项目约定（阶段划分、门禁细节、环境约束的来龙去脉）在
> [CLAUDE.md](CLAUDE.md)，两边口径应当一致；发现不一致时以代码为准并回头修文档。

## 当前状态（2026-12-08）

**现在真正能跑的只有应用骨架**：`make run` 起 FastAPI，提供 `/healthz`（不探测依赖，恒 200）
与 `/readyz`（degraded 时返回 503）。`/readyz` **当前只真实探测 MySQL**——应用侧还没有 Redis 与
Milvus 的客户端使用点，所以那两个依赖挂了探针仍然显示 ready，`api/health.py` 的 docstring 把这条
写成了待补而不是已就绪。文档导入、检索、问答、后台都还没有 HTTP 入口——它们的形状已在数据模型与
解析层定死，但链路线还没接。

| 阶段 | 内容 | 状态 | 能被验证到什么程度 |
|---|---|---|---|
| P0 | 工程基座（uv / ruff / mypy / pytest / 结构） | 基本完成 | 五道门禁本机真跑 |
| P1 | 存储与数据模型（21 表 + Milvus 集合 schema） | MySQL 半边已复核 | 迁移有离线 DDL 比对 + 真库 MySQL 8.4 跑过；Milvus Standalone 侧未复核 |
| P2 | 文档解析层（字节 → 结构化 IR） | 代码完成，收口待做 | 五种输入（md / txt / docx / pdf / xlsx）各有适配器与单测；真实 Excel/WPS/PDF 文件的抽取质量还没冒烟过 |
| P3 | 分块、向量化与入库编排 | 未开始 | — |
| P4 | 检索与 RAG 生成 | 未开始（失败控制已就位） | `llm/` 三个模块有测试，但没有调用方 |
| P5 | 评测集与可观测 | 未开始 | — |
| P6 | 管理后台与 REST API | 未开始 | 只有健康探针与统一错误信封 |
| P7 | 企微登录与通讯录同步 | 未开始 | 配置项已占位 |
| P8 | 企微机器人问答入口 | 未开始 | — |

门禁口径是 711 条测试通过、语句覆盖率 98%（`make test-cov`）。这两个数字只覆盖已写出来的
部分，不代表产品链路可用。

## 技术栈

| 用途 | 选型 | 需要知道的约束 |
|---|---|---|
| 语言 | Python 3.13 | 锁 `>=3.13,<3.14`；3.14 下 `langchain-milvus` 等包不支持 |
| 依赖管理 | uv（`pyproject.toml` + `uv.lock`） | 默认 PyPI 源已指向国内镜像，理由与代价写在 `pyproject.toml` 注释里 |
| Web | FastAPI + uvicorn | 所有响应走统一信封 `{success, data, error{code,message}, meta?}` |
| 关系库 | MySQL 8.4 + SQLAlchemy 2 async + Alembic | **唯一真相源**；排序规则全库 `utf8mb4_0900_ai_ci` |
| 向量库 | Milvus（服务端）/ Milvus Lite（本机嵌入式） | **可随时重建的派生索引**；两套能力的差异见下文 |
| 缓存 / 队列 | Redis 7 | 已起容器，尚无业务使用点 |
| 对象存储 | MinIO（IR 落盘处） | 本机镜像拉不动，计划换 RustFS，尚未实测 |
| 模型 | 阿里云百炼：生成走 `langchain-openai` 的 compatible-mode，Embedding / Rerank 走 DashScope 原生类 | 凭据只从环境变量读 |
| 解析 | `pdfplumber`、`python-docx` + `lxml`、`markdown-it-py`、`openpyxl`（+ dev 侧 `reportlab` 造夹具、`types-openpyxl` 补类型） | 每个格式一个单一职责的小库 + 一个适配器，不用一体化解析器。openpyxl 走**非只读**模式（只读没有 `merged_cells`），代价已实测：满上限单张表（20000 行 x 200 列）约 45s / 1.1GB，而 `xlsx_max_rows`/`xlsx_max_cols` 是每 sheet 口径，没有工作簿总量闸门 |
| 日志 | structlog | 请求上下文带 `request_id` |

## 快速开始

### 前置

- macOS 或 Linux；`uv`；Docker 运行时（本机用 colima，需先启动）。
- Python 3.13 由 `uv` 按 `.python-version` 自动选择，不要手工换版本。

### 1. 装依赖

```bash
make sync          # 等价于 uv sync --all-groups
```

### 2. 起本机依赖

```bash
make up            # MySQL / Redis / MinIO；Milvus 不在这里
```

Milvus 走的是嵌入式 Lite（`milvus_uri` 留空即启用），不需要容器。服务端 Milvus 的编排放在
`docker/milvus.yml`，供 Linux / CI 使用——本机 Apple Silicon 8 GB 内存跑不动 Standalone。

如果 `make up` 拉不到镜像：Docker Hub 本体在本机网络下不可达，但 mirror 可达。做法是临时
override 把 image 换成 `docker.m.daocloud.io/library/...`，并用
`DOCKER_CONFIG=<只含 {"auths":{}} 的目录>` 绕开 `credsStore: desktop`（`docker-credential-desktop`
不在 PATH 时的报错看着像凭据问题，其实是网络），同时显式 `-H unix://.../.docker/run/docker.sock`。

### 3. 配置

```bash
make env-example   # 由 Settings 反向生成 .env.example，不要手工维护模板
cp .env.example .env
# 编辑 .env：至少填 MYSQL_PASSWORD / MYSQL_ROOT_PASSWORD / DASHSCOPE_API_KEY
```

`.env*` 不入库（`.env.example` 例外）。模板里的凭据字段一律留空，密钥不要写进任何提交。

### 4. 建表

```bash
make migrate       # alembic upgrade head
```

只有一个迁移 `0001_initial`，产出 21 张表。改模型后用 `make revision m=xxx` 生成，并必须重跑
`make test`——`tests/test_migrations.py` 会离线比对「模型侧 DDL」与「迁移侧 SQL」是否逐语句等价。

### 5. 跑起来

```bash
make run           # uvicorn kb.main:app --reload，默认 :8000
open http://127.0.0.1:8000/docs
curl -s localhost:8000/readyz | jq
```

## 常用命令

| 命令 | 作用 |
|---|---|
| `make sync` | uv 安装全部依赖（含 dev） |
| `make up` / `make down` | 起 / 停本机依赖容器（`down-volumes` 会清数据，不可恢复） |
| `make lint` | ruff check（`src` 与 `tests` 都查） |
| `make fmt` | ruff format + `check --fix` |
| `make type` | mypy（**只跑 `src`**，tests 不在类型检查范围内） |
| `make test` | pytest -q |
| `make test-cov` | 覆盖率报告 |
| `make run` | uvicorn 热重载 |
| `make migrate` / `make revision m=xxx` | 应用迁移 / 生成迁移 |
| `make env-example` | 由 Settings 反向生成 `.env.example` |
| `make clean` | 清缓存产物 |

单个测试：

```bash
uv run pytest tests/test_parsing_pdf.py::test_bordered_table_becomes_a_table_node -q
```

## 代码结构

```
src/kb/
├── main.py             FastAPI 应用工厂（请求上下文、异常信封）
├── api/                路由层：只做校验与序列化，业务落在 services/
│   └── health.py       /healthz 与 /readyz
├── core/               config / db / errors / logging / crypto
├── db/models/          21 张表的 SQLAlchemy 模型（identity / content / acl / job / qa / audit）
├── domain/             领域值对象（model_profile：档位只绑生成与 Rerank，不含 Embedding）
├── llm/                模型接入与失败控制（policy 判定 / breaker 熔断 / wiring 配置翻译）
├── services/
│   ├── acl/            权限判定，全仓唯一的一处
│   └── parsing/        字节 → IR：registry 探测分派 + 各格式适配器 + serialize
├── vectorstore/        Milvus 连接、集合 schema、过滤表达式
├── tools/env_example.py  模板生成器
└── workers/            入库与同步任务（P3 起）
```

## 四条不能破的设计约束

**1. MySQL 是唯一真相源，Milvus 是可随时重建的派生索引。**
任何内容变更先在 MySQL 落库，再同步向量索引。索引丢了或 schema 变了，重建成本是可接受的，
所以不做「先写向量库」的优化。

**2. 权限判定只有一处。**
逻辑只允许存在于 `src/kb/services/acl`，检索、问答、后台、机器人入口一律调它。曾经的风险是
同一套权限在多处拼装过滤条件，改一处漏一处就是越权可见。检索结果必须严格过滤，不允许任何
「管理员调试绕过」路径进生产。权限来源是企微通讯录同步下来的组织树加上导入时上传者打的标签——
企微 / 钉钉 / 飞书都不提供企业内全量文档的文档级 ACL，所以外部文档平台直接导入不在范围内。

**3. 文档解析层的产物是 IR，不是文本。**
`services/parsing` 先输出结构化中间表示（标题层级、表格、代码块、页码、告警），分块层只看 IR，
不碰原始 PDF/DOCX。这样换解析器不影响分块与检索。每个适配器都必须显式记录「丢了什么」：
IR 里的 `warnings` 是可数的丢失面，后台要能回答「这篇有 7 页没进检索」而不是静默失踪。
两条摘要口径不同且不能合并：`ir_sha256` 含解析器标识（解析器升级必然改变它，用于筛需重解析的
版本），`content_sha256` 只含规范化正文（内容没变就跳过重新 embedding）。

**4. 模型失败控制只有一个入口。**
分类与决策在 `llm/policy.py`，熔断状态在 `llm/breaker.py`，配置翻译在 `llm/wiring.py`，
调用点不得自行拼 try/except + sleep 重试。三条容易写错的规则：已经向用户吐过 token 就不重试
（重复输出比缺一截更糟）；降级不静默（响应要能看出实际用了哪个模型）；没有退路时给来源而不是
编造的答案。

## 目标数据链路

```
导入 → services/parsing（字节 → IR）→ services/chunking → services/indexing（Embedding + Milvus upsert）
查询 → services/retrieval（dense + BM25 → RRF → rerank）→ services/generation（引用 + 拒答）
```

`chunking` 与 `indexing` 尚未存在（P3）。P1 已经把 IR 的落点钉进表结构：
`DocumentVersion.parser / parser_version / ir_bucket / ir_object_key / ir_sha256`，
以及 `Chunk.kind / section_path / heading / page_start / page_end`。

## 测试与门禁

五道都要绿：`make lint`、`make fmt`、`make type`、`make test`、`make test-cov`。
覆盖率下限 80%，解析层要求 90%（纯函数、无外部依赖，可达）。

**门禁不连库。** `tests/test_migrations.py` 用两条 DDL 流离线比对：模型侧在 mock engine 上
`create_all`，迁移侧跑 `alembic upgrade head --sql`，归一化后逐语句必须等价。三个已知盲区要
靠真库补：`downgrade` 里对将被 `DROP TABLE` 的表单独 `drop_index`（语句合法但 MySQL 报 1553）、
ENUM 与 CHECK 在 SQLite 反射里不可见、`DATETIME(6) DEFAULT (now())` 的默认值其实只有秒精度。

改模型后需要手工重跑一次真库复核（起 MySQL 8.4 → `upgrade head` → `downgrade base` →
`alembic check`）——**CI 没有 MySQL，这一步不随提交重跑**。

## 本机环境的已知坑

- **Milvus Lite 不是服务端的小号。** 不支持 RBAC / 认证、schema 变更、单集合并发写；ARRAY 字段
  建不了标量索引（ACL 谓词只能扫描期过滤）；BM25 的 IDF 只在 segment 内统计，排序与服务端不同；
  3.x 的 `.db` 是目录，与 2.x 文件不兼容。因此**权限与分区相关改动不能只在 Lite 上通过就算完成**，
  必须在 `docker/milvus.yml`（Linux）上复核。
- **中文 BM25 依赖 `jieba`**（dev 依赖，服务端自带）。缺包时建集合直接报错，不会静默退化成
  standard 分词——这是好事。
- **`utf8mb4_0900_ai_ci` 不区分大小写与重音。** 实测 `'Ä'='A'` 与 `'a'='A'` 都为真，所以 slug 的
  唯一索引区分不了 `kb-40` 与 `KB-40`。需要大小写敏感的列必须显式声明 `_bin` 排序规则。
- **容器默认 `time_zone=SYSTEM`（即 UTC）才让「naive UTC」成立。** 部署时要显式钉住 UTC，
  否则 `now()` 会按会话时区写错时间；模型侧同时挂了 ORM 的 `default` / `onupdate`，
  `server_default` 只是绕过 ORM 写入时的兜底。
- **依赖下载。** 直连 `files.pythonhosted.org` 下十 MB 级 wheel 实测约 18 KB/s，会把 `.venv` 的锁
  占住让所有门禁排队。默认源已改走国内镜像，代价是 `uv.lock` 里的下载地址全部变成镜像域名。

## 安全

- 凭据只从环境变量读取，`Settings.require_dashscope_key()` 在调用点显式失败。
- 源码里不出现密钥、Token、密码；日志输出前脱敏。
- 校验失败只回传字段路径与原因，不回显提交值；未知异常统一 `internal_error`，不泄漏内部结构。
- 解析层面对的是用户上传的任意字节：格式判定要三条证据（扩展名、magic bytes、声明的 mime）
  一致才认，冲突直接拒收；XML 一律走关 DTD、关实体展开、关网络的解析器。
