# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 常用命令

```bash
make sync        # uv 安装全部依赖（含 dev）
make up          # 起依赖（官方镜像名；本机 Docker Hub 不可达，用下面那条）
make up-local    # 本机起依赖：叠 mirror override + 绕 credsStore，见环境约束
make up-local SVC="mysql redis"  # 只起部分服务（端口/名字被别的 worktree 占时）
make down-local  # 停本机依赖（与 up-local 同一套 config/socket）
make ps-local    # 看本机依赖容器与健康检查状态
make lint        # ruff check
make fmt         # ruff format + --fix
make type        # mypy
make test        # pytest -q
make test-cov    # 覆盖率报告
make run         # uvicorn 热重载
make worker      # 常驻 worker；一次性批次用 make worker ARGS="--max-rounds 1"
make revision m=xxx  # 依据模型变更生成 Alembic 迁移
make migrate     # 迁移到 head
make env-example # 由 Settings 反向生成 .env.example
```

单个测试：`uv run pytest tests/test_health.py::test_liveness_is_green_without_dependencies -q`

## 环境约束

- Python 固定 3.13（`.python-version`）。3.14 下 langchain-milvus 等包不支持。
- `milvus_uri` 留空即用嵌入式 Milvus Lite（3.2.2，纯 Python 重写，与 2.x 的 C++ segcore
  不是同一代，行为差异不能按 2.x 的旧印象推断）。**「本机跑不动 Standalone」是旧结论，
  2026-12-08 已推翻**：`docker/milvus.yml`（对象存储换成 RustFS 后）在本机 Docker VM
  实测能起，空集合 + 4 行的常驻内存约 600MiB（standalone 556MiB + rustfs 25.6MiB +
  etcd 20.6MiB），项目自己的 `ensure_collection` / `upsert_chunks` / `search` 全通。
  所以服务端行为在本机就能验，不必等 Linux 机器——但那个内存数**不是容量结论**，
  真实数据量下的显存/内存预算仍要单独测。
  **Lite 不支持 RBAC/认证、schema 变更、单集合并发写**；
  partition key 语法上支持，但 `describe_collection` 不回显该标记，本机 Lite 无法证实布局。
  因此权限与分区相关改动必须在**真服务端**（本机 `docker/milvus.yml` 或 Linux）上验证，
  不能只在 Lite 上通过就算完成。Lite 另有三个会静默的坑：ARRAY 字段不能建标量索引（ACL 谓词只能是
  扫描期过滤）；BM25 的 IDF 只在 segment 内统计，排序与服务端不同；3.x 的 `.db` 是
  目录，与 2.x 文件不兼容。中文 BM25 依赖 `jieba`（milvus-lite 的 `chinese` extra，已进
  dev 依赖；服务端自带），缺包时建集合直接报错，不会静默退化成 standard 分词；Lite 的
  BM25 分值取负返回且按 best-first 排序，检索层不要再按 distance 降序重排。
- `.env` 不入库，`.env.example` 由 `make env-example` 生成，禁止手工维护模板。生成器的「凭据一律留空」
  判定是**名字标记 + 字段型两者都命中**（`tools/env_example.py: is_secret`）：只按名字判会把
  `CHUNK_MAX_TOKENS` / `LLM_FIRST_TOKEN_TIMEOUT_SECONDS` 这类**以 token 命名的数值预算**也清空，
  `cp .env.example .env` 后 Settings 构造直接拒（int 收空串）——模板看着齐、实际起不来。反过来，
  类型限定让 `SecretStr | None` 这类可空凭据仍留空（按联合分支逐个收窄），而必填字段渲染成空行
  而不是 `PydanticUndefined`（pydantic v2 的哨件不是 `...`，回显哨件会被 str 静默收下）。
  `is_secret` 的 `annotation` **没有默认值**：给了默认值就允许 `is_secret(name)` 这种写法，
  而它对每条真凭据恒返回 False，模板会安静地把 `.env` 里的真值带出去。marker 集合里
  `access_key` 是本轮补的——`S3_ACCESS_KEY` 此前留空**纯属默认值恰好是空串**，只靠 `api_key`
  子串匹配不到它；补 marker 与补类型判定是两件独立的事。
  递归只沿联合分支与 `Annotated` 首参走，**不沿容器元素**：`list[str]` / `dict` 装的是配置项，
  算成凭据就又把本轮那个 bug 犯了一遍；`Literal` 也不递归（它的 `get_args` 是取值不是类型）。
  `tests/test_env_example.py::test_the_template_actually_boots_the_app` 钉「照模板能冷构造」，
  `test_the_committed_template_matches_the_generator` 钉「入库那份 == 生成器现在的输出」，
  并且它在模板缺失时**失败而非 skip**（模板已入库，「不见了」正是这条要抓的事故）。
  渲染默认值时先解 `default_factory` 再决定留空还是取值：`Field(default_factory=...)` 的
  `field.default` 也是那个哨件而 `is_required()` 是 False，只挡必填就会漏掉它（实测渲染出
  `CORS_ORIGINS=PydanticUndefined`）；但**不能一留空了之**——留空只对标量安全，集合型在
  DotEnv 源里是 `SettingsError: error parsing value`（实测），所以工厂要提前调一次、渲染真值。
  调工厂走 `field.get_default(call_default_factory=True, validated_data={})`，**不要**自己
  `field.default_factory()`：pydantic 允许 `Callable[[], Any]` 与 `Callable[[dict], Any]` 两种
  签名（`fields.py:55`），后者按已校验的兄弟字段算默认值，零参调用它是 TypeError（mypy 也直接报
  call-arg）。代价是这类字段的模板行**写死了冷启动值**，而 env 文件优先级高于工厂——实测
  `DATA_AWARE_HOST` 加载后是模板里的 `h-fallback` 而不是跟着 `SEED_HOST` 重算。这个取舍绕不开
  （留空对 `str` 是 `""`、对 `int` 直接拒，更糟），今天 `Settings` 里没有一参工厂字段；
  要加的人得先决定是豁免该行，还是接受派生失效。
  非标量默认值走 `json.dumps(..., sort_keys=True)` 而不是 f-string：`f"{['a','b']}"` 得
  `['a', 'b']`，单引号不是 JSON，而 pydantic-settings 对复杂类型正是 `json.loads`。
  「initargs 与真实 `.env` 两条路径**不等价**」这条也已被用例覆盖，别再当已知缺口：
  `Settings(**values)` 把值当普通 initarg 交给 pydantic，而 env 文件那条对复杂类型走
  `json.loads`、对空串走「Optional 收成 None」——用 initargs 测集合型渲染会**假失败**
  （实测 `list_type` 报错），反过来只测 initargs 就会漏掉 DotEnv 那条真路径。因此
  `test_the_template_loads_through_a_real_env_file` 真写临时文件并 `_env_file=` 加载，
  `test_collection_defaults_render_as_json_not_python_repr` 也走同一条路回喂。
- Docker Hub 本体不可达，但 mirror 可达（实测 2026-12-07，2026-12-08 复用）：
  `docker.m.daocloud.io`、`dockerproxy.net` 拉得到镜像，`mysql:8.4` 有 aarch64 构建。因此
  `make up-local` / `make migrate` / `alembic check` 都**可以**在本机真跑。以前这套绕行是
  一段每次手敲、只活在本文里的临时 override，现已落成 `docker/mirror.override.yml` +
  `make up-local` / `down-local` / `ps-local`（compose v5.8.1 实测）；`make up` 仍走官方镜像名，
  因为把 mirror 前缀写进 `docker-compose.yml` 会让部署侧拉到第三方仓库的副本。
  `up-local` 需要两个非镜像的前置条件，缺任何一个的报错都**长得像凭据或网络问题而不是它自己**：
  `DOCKER_CONFIG=<只含 auths 与 cliPluginsExtraDirs 的目录>` 绕开 `credsStore: desktop`
  （本机 `docker-credential-desktop` 不在 PATH）；以及显式给出 daemon 地址
  `DOCKER_HOST=unix://.../.docker/run/docker.sock`（覆盖 `DOCKER_CONFIG` 就没有 `currentContext`；
  本机实际运行时是 Docker Desktop 的那个 socket，colima 未启动，别照旧文档假设是 colima）。
  两条都在 2026-12-08 反证过：给一份**不含** `cliPluginsExtraDirs` 的最小 config.json，
  `docker compose version` 直接 `unknown command`；config 文件本身由 `up-local` 现写。
  **旗标位置这条是被真跑炸出来的，不是读文档知道的**：`-H` 是 `docker` 的全局旗标，必须出现在
  `compose` 子命令**之前**；写成 `docker compose -H unix://…` 实测报
  `unknown shorthand flag: 'H' in -H`。`make -n` 只打印不执行，所以它当时全绿——
  「渲染正确」不等于「能跑」，这一条就是本轮把 make up-local 从「已验证」降级重测的原因。
  改用环境变量后三个目标共用同一个口径，不必各记各的旗标位置。
  **2026-12-08 端到端真跑通**（`KB_STACK_PREFIX=kbw make up-local SVC="mysql redis"`，
  凭据走临时环境变量注入，不读 `.env`）：两容器 `Up (healthy)`；容器内
  `@@global.time_zone='+00:00'`、`@@session.time_zone='+00:00'`、`NOW(6)=UTC_TIMESTAMP(6)` 为 1、
  `utf8mb4` / `utf8mb4_0900_ai_ci`；照这套连上去 `make migrate` 真建出 0001 + 0002，
  `alembic check` 报 `No new upgrade operations detected`，`information_schema` 出行
  22 张表（21 模型表 + `alembic_version`），与本文「迁移与模型的一致性怎么证」那节记的数**逐字对上**。
  仍未证的：rustfs 服务本身（复用的是并行轨道已在跑的 `kb-rustfs`，端口 9000/9001 只有一个宿主位置），
  以及「拿 `.env` 里的真凭据起整套」——本轮的口令是临时造的，只证明编排与迁移通路，
  不证明运维那份 `.env` 与卷里已初始化的账号一致。用完 `down -v --remove-orphans` 清干净，
  未触碰 `kb-mysql-claim` / `kb-rustfs`。
  **写 override 文件时的一个坑**：compose v2 对 `ports` 是**追加**而不是替换（实测渲染出
  `3306` 与临时端口同时存在），要顶掉基础文件的映射必须用 `ports: !override`；
  `environment` 这类映射才是按键合并。入库那份 `docker/mirror.override.yml` **只换镜像**，
  端口与容器名照基础文件；临时对照实验用的那份放 `/tmp`，不提交。
  **`docker-compose.yml` 的容器名与宿主端口现在是旋钮**：`KB_STACK_PREFIX` 默认 `kb`，
  `KB_MYSQL_PORT` / `KB_REDIS_PORT` / `KB_RUSTFS_PORT` / `KB_RUSTFS_CONSOLE_PORT` 默认
  3306/6379/9000/9001，**不设变量时对外形态一字未改**（渲染对照实测过）。两条理由都是撞出来的：
  `container_name` 写死时**已退出的容器照样占名**，并跑直接
  `Conflict. The container name "/kb-mysql" is already in use`（撞在上一会话留下的
  `Exited (0) 25 hours ago` 那对容器上）；端口是宿主级独占，本会话里 `kb-mysql-claim` 用
  `127.0.0.1:13307` 就是同一个问题的另一种解法。为此 `tests/test_compose_env.py` 改了两处——
  端口解析要先看穿 `${VAR:-默认}`（否则「未解析到任何端口映射」那个反假绿哨件会红；
  它这次确实炸了，说明哨件在位），以及把 `KB_*` 归进「编排自身的旋钮」豁免集
  （与 `IMAGE_OVERRIDES` 同类：应用代码从不读它们，塞进 Settings 只会让模板长出没人用的字段）。
  另加一条按字面值钉死默认值的用例，并把「三个 `container_name` 都挂前缀」写成计数断言——
  漏掉一个就等于那一个服务仍然 Conflict。改默认值要过这条，必须是一次显式的动作。
  **`KB_STACK_PREFIX` 顶不到 `volumes:`**（2026-12-11 并行隔离栈实测）：命名卷的前缀来自 compose 的
  **project name**，不是那个旋钮。只给 `KB_STACK_PREFIX` 而不同时给 `COMPOSE_PROJECT_NAME`，两个
  mysqld 会**共挂同一个 `biz_km_mysql-data`**——那比端口冲突严重得多：端口冲突当场报错，共卷则是
  静默把两份口令与两批库并成一个，故障推迟到 1045 且分不清是谁写的。本轮两个都给了，卷因此叫
  `kbp6_mysql-data` / `kbp6_redis-data`，用完 `docker volume rm` 掉它们，`biz_km_*` 三卷原样留着。
  **`SVC="mysql redis"` 挡不住整文件插值**：compose 是先插值整个文件再筛服务，所以 `.env` 里为空的
  两条 S3 值仍会在 `config` 阶段被那对刻意必填的 `:?` 守卫炸出来
  （`error while interpolating services.rustfs.environment.RUSTFS_ACCESS_KEY: required variable …`），
  形状是「我只要 mysql，为什么扯到 S3」。处置是给一次性的假 `S3_ACCESS_KEY` / `S3_SECRET_KEY`
  （非真凭据，只为让插值过），别为此把那个 `:?` 放松。同一句错在 teardown 之后跑
  `docker compose ps` 时还会再撞一次——那是它在位，不是栈坏了。
  mirror 上非官方库的镜像不在 `library/` 下：RustFS 是
  `docker.m.daocloud.io/rustfs/rustfs:1.0.7`，etcd 直接走 `quay.io/coreos/etcd:v3.5.18`
  （quay.io 的 registry API 本机可达）。本机 Docker VM 实测 8 CPU / 4.1 GB，
  Milvus Standalone 在这台机器上跑得起来（见上一条的实测内存），
  权限与分区相关的复核不再需要先借一台 Linux 机器。
- mysql 的 healthcheck **不能**用 `mysqladmin ping`：实测 8.4.13 下它不带凭据也**退出 0**
  （输出 `Access denied for user 'root'@'127.0.0.1' (using password: NO)` 但服务在说话就算健康），
  于是「卷里是旧口令、`.env` 换了新口令」这种漂移会让容器照常 healthy，故障推迟到应用报 1045，
  那时已经分不清是编排、卷还是配置。现在改成用应用账号真连一次指定的库
  （`MYSQL_PWD` 走环境变量，不进进程参数）。同一漂移状态下实测：新检查约 90s 转
  `unhealthy`，旧检查 30s 就 `healthy`——这条差别就是改它的理由。redis 也补了
  `redis-cli ping`（原先只有 Started，验不出「进程活着但服务不可用」）。两条后来都在
  `make up-local` 起起来的真容器上再看过一次：`make ps-local` 同时显示
  `kbw-mysql Up (healthy)` 与 `kbw-redis Up (healthy)`，且从容器内用应用账号连指定库能出结果。
- 覆盖率只跑 `make test-cov`（`--cov=src/kb`），**不要**改成 `--cov=kb.services.indexing` 这类
  按模块名的形式：实测在整仓 import 链路（SQLAlchemy 与 langchain 都已加载）上，coverage 的
  Cython 追踪器会让 SQLAlchemy 的 `_cache_key_ch` 抛 `TypeError: 'InternalTraversal' object is not
  callable`——报错指向 SQLAlchemy 而不是命令行，很容易被当成一个真 bug 去追。

## 架构要点

### 数据分层的第一原则

**MySQL 是唯一真相源，Milvus 是可随时重建的派生索引。** 任何内容变更先在 MySQL 落库，
再同步到向量索引；索引丢失或 schema 变更的重建成本是可接受的，因此不做「先写向量库」
的优化。

### 对象存储（RustFS）与 Milvus 服务端的实测口径

RustFS 1.0.7（2026-12-08 本机真跑，`docker-compose.yml` 的 kb-rustfs 与 `docker/milvus.yml`
的 rustfs 都起过，healthcheck 在 `docker ps` 里显示 healthy）：

- 凭据 env 是 `RUSTFS_ACCESS_KEY` / `RUSTFS_SECRET_KEY`（也兼容 `MINIO_ROOT_USER/PASSWORD`）。
  **缺凭据只打 WARN**，服务会用内置账号 `rustfsadmin` 照常起、照常 healthy，所以编排里必须用
  `:?` 必填插值把缺口在 `compose config` 阶段炸出来；空串或多来源冲突才是硬错误（退出 1）。
  长度下限是启动时校验的：access key ≥ 3 字节、secret ≥ 8 字节，短了直接 FATAL 退出。
- 健康检查只能打 `GET :9000/health`（200 + JSON，带 version）；`/healthz`、`/readyz`、
  `/cluster/health` 和 `/` 全是 403。镜像基于 Alpine 3.24，自带 `curl` 与 `wget`，**没有 mc**，
  所以 MinIO 那套 `["CMD","mc","ready","local"]` 在这里是 127。
- 控制台 `:9001` 默认开启；`RUSTFS_CONSOLE_ENABLE=false` 是端口直接不监听（不是 404）。
  `RUSTFS_SERVER_DOMAINS` 不设就是纯 path-style。
- 仓库原有的 `minio` SDK 走 SigV4 与它完全互通（make/exists/put/stat/get/list/remove 全实测）。
  两条必须记住：**etag 是 MD5**，不能当 sha256 用，回读的完整性校验要自己算摘要；
  **remove 不存在的 key 不报错**（幂等），因此「删除成功」证明不了对象曾经存在。
  用户 metadata（`x-amz-meta-*`）与 0 字节对象都能往返；缺 key 抛 `S3Error`（`NoSuchKey`）；
  未开版本控制，`version_id` 恒为 `None`。

Milvus 服务端（2.6.8 + pymilvus 3.0.4，对象存储换成 RustFS 后跑项目自己的 vectorstore 代码）：

- `schema.py` 的细粒度 jieba 参数 `{"tokenizer": {"type": "jieba"}}` 在 **2.5.10 上被拒**
  （`code=2000 Tokenizer creation failed ... tokenizer name should be string param`），2.6.8
  接受。这是建集合时炸、不是静默退化，但 `MILVUS_IMAGE` 别钉 2.5.x。
- ARRAY 字段只能用 `array_contains` / `array_contains_any`；写成 `"x" in principals` 会被判成
  常量表达式（`code=1100 'term' can only be used on non-const expression`）。`filters.py` 用的
  是前者，已在真服务端跑通（含租户隔离：不属于本租户的主体集合召回为空）。
- 检索结果的 hit 形状：主键挂在**字段名**下（`hit["chunk_id"]`），**没有 `id` 别名**；且
  `output_fields` 不含主键时它照样返回。P4 的 retrieval 就是按这个取的，别按 Lite 的旧印象改写。
- **撤销可见性窗口（直接关系权限）**：把某行的 `is_active` 改 `False` 后，用客户端默认一致性
  紧接着 `search`，**会读回整行旧快照**（连 `acl_version` 与 principals 都是撤销前的）。
  实测 `query` 在 Bounded 下连续 21 次读到旧值、窗口约 0.2s；`Strong` 首读即新值。
  `Session` 只在**同一会话自己写过**时保证，跨进程撤销不算，所以检索侧要显式 `Strong`。
  第二层 `is_visible()` 挡不住这个——它读的是那一行自带的 principals。
- Lite 三档一致性都是「写完立刻读到新值」，**这个窗口在 Lite 上复现不出来**，只能靠
  `docker/milvus.yml`。所以「本机 Lite 测试全绿」不等于撤销语义正确。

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

第二个 revision（`0002_chunk_plan_columns`）落地时把门禁从「假设全仓只有一个 revision」升级成
**遍历 `migrations/versions/*.py`**，并新增**列级 ALTER 折叠**：模型侧把新列渲染进
`CREATE TABLE chunk`，迁移侧是独立的 `ALTER TABLE chunk ADD COLUMN`，不折就必然红。折叠的口径是
**只放宽列位置，不放宽列定义**——MySQL 的 `ADD COLUMN` 不带 `AFTER` 只能追加到列表末尾，位置差异是
物理事实不是漂移；但被挪动那条的**定义文本必须两边逐字符相等**，否则「列宽/可空性/默认值/注释漂移」
会被归一化洗掉。因此配套三条：`test_folding_does_not_hide_a_column_spec_drift`（改定义必红）、
`test_chunk_column_order_is_pinned`（模型侧声明序写成 21 个列名字面量钉住，只有被 ALTER 动过的表
需要，其余表的列序仍由逐字符相等约束）、认不出的 ALTER 形状一律 `AssertionError`（与
`_normalize_options` 同一 doctrine：归一化把真差异洗掉，比红得更早更糟）。外键那类
`ALTER TABLE ... ADD CONSTRAINT ... FOREIGN KEY` **不折**——两侧各有一条独立语句
（模型侧靠 `use_alter=True`，迁移侧靠显式 `op.create_foreign_key`），折了会让两侧同时缺失，变成假绿。
另有一条反假绿守卫：
`_ops()` 核对「`op.<verb>(` 出现次数 == 正则命中组数」，因为失配返回空集会让「空集 == 空集」恒真
（实测把引号判定写成只认单引号 + 去掉次数核对，门禁就变成 2 passed 的静默假绿）。迁移文件本身
引号风格不一致（0001 是 alembic 模板的单引号，0002 经 ruff format 是双引号），判定式两者都要认。

第三个 revision（`0003_tenant_scoped_dedupe_key`）让折叠器多认两种形状，**折法与列刻意不对称**：
模型把复合唯一渲染成 `CREATE TABLE` 的内联列表项，迁移侧是 `DROP INDEX` + `ADD CONSTRAINT ...
UNIQUE (...)` 两条独立 ALTER，不折必然红。`ADD CONSTRAINT ... UNIQUE` 的折叠是**剥掉
`ALTER TABLE t ADD ` 前缀后逐字符搬进列表**，且**只作用在迁移侧**——定义文本没被改写，所以
「模型说 (tenant_id, dedupe_key) 而迁移加的是 (dedupe_key)」仍然红；模型侧不折，否则「模型漏了
某条约束」会让两侧同时消失而假绿。`DROP INDEX` 摘掉那条内联项（MySQL 上 UNIQUE 约束就是
UNIQUE 索引，`sqlalchemy/dialects/mysql/base.py:2318`，不存在「约束没了索引还留着」），
并带一条**这条折叠独有的守卫**：撤的名字必须是该表 CREATE TABLE 里真内联过的、或本流先前
加过的，否则 `AssertionError`——列的 DROP 有「模型侧也不该再有那一列」兜着，约束的 DROP 没有，
静默吃掉一条不认识的 `DROP INDEX ix_note` 正是假绿的入口。三种变异在真实两侧验过会红
（2026-12-08，82 条语句基线）：迁移里把列清单写窄 → 2 条不等；漏 ADD → 1 条；漏 DROP → 1 条
（最后一种**数量不变**，只看「语句条数对不上」查不出来）。同一轮把对称性检查从表级/列级扩到
**约束级**（`create_unique_constraint` ↔ `downgrade` 的 `drop_constraint`，两个方向都查，按
`type_='unique'` 过滤以免把 0001 的环形外键算进来）。

真库复核（mirror 起 MySQL 8.4，实测 8.4.13）在 P3-2 第一轮又跑了一遍，对象数**分两栏写清口径**：
**仅模型表 21 张 / 260 列 / 32 外键 / 1 CHECK**，**含 `alembic_version` 则 22 张 / 261 列**——版本表只有
`version_num` 一列（`Impl.version_table_impl`，`.venv/.../alembic/ddl/impl.py:166-179` 只声明了它一个
`Column`，且不在 `Base.metadata` 里），离线侧 `Base.metadata` 累加出来的 260 与真库的「仅模型表」260
**逐字对上**，此前那个「259 vs 258」的差一列就是这两栏被混用造成的，不是模型与迁移漂移。索引那一栏
这次同时留了两个口径：`count(distinct table_name, index_name)` 是 **113**，`information_schema.statistics`
的出行数是 **148**（后者按索引的**列**出行，多列索引会重复计数）。P1 那轮留下的「91 索引」既不是这两个
数之一，也没有留档 SQL，只当历史文本看，不要拿来跟模型侧比对（模型侧是 60 个 `Index` 对象 +
20 个 `UniqueConstraint` + 21 个主键）。**146 → 148 的 +2 是 `0003` 那两条复合唯一索引各多出的一列行**
（`uq_ingest_job_tenant_dedupe_key` / `uq_outbox_event_tenant_dedupe_key` 都是 `(tenant_id, dedupe_key)`），
所以 146 是 `0003` 之前的读数，别拿它跟今天的模型侧比。2026-12-11 在空库真执行 0001→0002→0003 之后
复核，并顺手把这两个口径的差额**算平**：`148 - 113 = 35` 恰等于全库 30 个多列索引的
`sum(seq_in_index - 1)`（最宽的是 `external_identity.uq_external_identity_scope` 四列）。
其余仍是 P1 已验的事实：全库 collation `utf8mb4_0900_ai_ci`、
中文列注释往返正常（本轮重确认 `chunk.chunking_config_sha256` 的注释从 `information_schema` 逐字回来）、
ENUM 拒非法值（strict）、环形外键 `ON DELETE SET NULL` 与 `label_assignment` 的 CHECK 在真实 INSERT 上验证过。

本轮新增的真库断言（SQLite 证不了的三条，全部通过）：

- `ALTER TABLE chunk ADD COLUMN node_indices JSON NULL` 在 8.4 上直接执行通过，写回 `[0]` 读回
  `json_type` 为 `ARRAY`——「可空 JSON 是唯一能在两套 DDL 流都成立的形状」这条由真库确认，不只是没炸。
- `write_chunks` 整条路径打到真 InnoDB：三块两遍写入的父链、`uq_chunk_version_ordinal` 下「先 flush
  删除再插入」的收缩（reused `(0,)` / inserted `(1,)` / deleted 2 / 保留行主键不变）、`chunk_count` 回填，
  以及第二遍把已失效的 `parent_id` 清成 NULL，与 SQLite 上的断言一致。
- `chunk` 表**有数据**（2 行）时 `downgrade base` 仍然通过且只剩 `alembic_version`，随后
  `upgrade head` → `alembic check` 报 `No new upgrade operations detected`。

这批**不随提交重跑**（CI 无 MySQL），改模型后需手工再跑一次。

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
且带微秒。容器默认 `time_zone=SYSTEM` **不等于 UTC**：本机 compose 此前靠「Docker Desktop 的
容器默认是 UTC」兜着，2026-12-08 实测把 `TZ=Asia/Shanghai` 传进去后
`@@system_time_zone=CST`、`NOW(6)` 与 `UTC_TIMESTAMP(6)` 差 8 小时，也就是这个兜底会写错时间。
所以 `docker-compose.yml` 的 mysql `command` 现在显式带 `--default-time-zone=+00:00`：
同一台非 UTC 时区的容器里实测 `@@global.time_zone='+00:00'` 且 `NOW(6)=UTC_TIMESTAMP(6)` 成立。
部署侧照抄这条，别指望宿主时区。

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
语料只有这个宽度，判不了「真实文档会不会断」，见「评测与可观测的跨层规矩」。

### 入库写路径（`services/indexing`，P3-2 第一轮）

这一层是 ORM 之前最后一站。**「只有 `indexing` 的签名里能出现 `Session` 与模型类」是旧口径，
已不成立**：实测 `acl/{index_state,materialize}`、`agent/context`、`generation/answer`、
`indexing/{chunks,inventory,vectorize}`、`retrieval/{citations,citations_rows,principals}`、
`ingest/intake` 共十一个服务模块都收 `session: Session`，且全仓**没有**任何 AST 门禁执行那句话。
准确形状是：`Session` 与 ORM 模型允许出现在**服务层**（`services/**`），而 `chunking` /
`parsing` / `evaluation` 三个纯函数层不得出现（分块层刻意不允许，理由见上一节）。两条已定的边界：

- **同步 `Session`，不是 `AsyncSession`**。理由不是省事：`aiosqlite` 未安装（`uv.lock` 零命中），
  异步 DB 代码在现有 `db_session` fixture 上一行都跑不了，与本轮「每行新代码真跑真断」直接冲突；
  入库天然是独立 worker 进程，`Settings.mysql_sync_dsn` 已存在（`migrations/env.py:24` 在用），
  `pymilvus.MilvusClient` 本身也是同步客户端。**HTTP 侧也走同一条同步通路**——`core/db.py` 的
  异步四件套已在 P6 第一轮删除（`core/db_sync.py`），全仓只剩一条 Session 装配；`aiomysql`
  从直接依赖退场是本轮里程碑 E。翻案条件写在 `indexing/__init__.py` 与 `core/db_sync.py` 的
  docstring 里（装 aiosqlite **且**服务层签名改异步，两处一起动），别把它当疏漏「顺手修成 async」。
- **`config_digest` 由调用方显式传入**，写路径不 `ChunkConfig.from_settings`：后者会把
  `Settings` 拽进服务层，正是分块层那条边界的反面。构造期用 `_SHA256_HEX_RE` 钉 64 位小写十六进制
  （写坏它等于把重切闸换成噪声：大写或短串永远不等于任何 `digest()` 的输出，那批行会被反复判成
  「需重切」，而没人能看出是谁写坏的）。

写入语义是**前缀复用的 reconcile，不是整批替换**。决定性理由不是性能，是主键：
`vectorstore/schema.py` 的 Milvus 主键就是 `chunk.id`（`auto_id=False`），而
`ingest_job.attempts/max_attempts` 意味着重跑是常态路径——整批替换会让内容一字未变的分块换掉
主键，派生索引里那批向量立刻变成对不上号的孤儿。`reused_ordinals` 与 `inserted_ordinals` 分开返回
也是同一条：前者是 P3-2b 的「这几行不必重新 embed」，后者是「这几行要算向量」，混成一个数就都没了。
`text_sha256` 在这里第一次被当**行身份**消费，但命中只说明向量对得上正文，**不说明元数据没变**
（改一次 `path_separator` 只重写 `section_path` 一列，而它恰恰不入 digest），所以命中行仍要就地
UPDATE 非文本列——只回写 `ordinal` / `text` 之外的列（`_IDENTITY_COLUMNS`），否则一次「元数据刷新」
在 binlog 里变成整行改写，重切排查时看不出谁真的变了。父链分两侧看：分块引擎 v1 **恒置
`parent_ordinal=None`**（P3-1 那句「本轮恒为 None」说的是引擎，不是列的能力），而写路径按**有父链**
实现、由用例真跑两遍协议，别因为引擎暂时不产出父子就把第二遍当死代码删掉。

**「按 ordinal 降序 delete 能保住父链」这条已被本机实测推翻（2026-12-08）**：同一 mapper 的多条
`session.delete` 会被 unit of work 合成一次 executemany，发射顺序由 SQLAlchemy 决定而不是我请求的顺序
（实测两条 `DELETE FROM chunk WHERE chunk.id = ?` 的 params 是 `[(3,), (4,)]`，即插入序，与写的
`reversed()` 相反）。真正的保障是 `parent_ordinal < ordinal` 加上「保留段是前缀」：删除段内部的
瞬时 `SET NULL` 只落在紧接着同批删掉的行上，保留行一条都碰不到
（`test_deleting_the_tail_never_touches_a_kept_row_parent` 断的是这个结果，放宽那条不变式它就会红）。
但**先 flush 删除再插入**仍是必须的：`uq_chunk_version_ordinal` 立即生效，而新行的 ordinal 与被删段重叠，
不能指望 unit of work 自己把 DELETE 排到 INSERT 前面。

事务边界属于调用方（只 flush 不 commit，worker 要把写块与记 job 进度放进同一个 unit of work）；
`DocumentVersion.status` / `indexed_at` **不碰**——本轮写完只是「块落住了」，就绪要等 embedding
与 upsert 之后判定。不可入库的块整版拒收（`ChunkUnstorableError`，422），不摘块：`ChunkPlan`
要求 ordinal 从 0 稠密，摘一块就破坏稠密性且节点覆盖不再完整。版本行不存在/跨租户/库里 ordinal
不稠密都报 `ChunkWriteStateError`（409，与 `storage.load_ir` 的「两侧不一致指向该修的那一侧」同族）。

**枚举列的读路径是一条跨层规矩（2026-12-08 在 indexing 与 retrieval 各撞一次）**：`enum_column`
读路径把 `Enum` 结果处理器挂在**行加载期**，取值落在枚举外就抛裸 `LookupError`
（`sqlalchemy/sql/sqltypes.py:1895`），而 `core/errors.py` 只映射 `AppError`——用户侧是 500
「未知异常」，worker 侧是一条没有「这是数据坏了」形状的失败，**它挡不住任何 fail-closed 分支，
因为它比那些分支更早发生**。脏值进库有两条真路径，都不必假设：SQLite 侧 `Enum` 默认不生成 CHECK
（实测建表 DDL 里没有）；MySQL 侧列定义虽是 ENUM 且 strict 拒非法值，但**枚举成员被删或改名**后
旧行立刻落在代码枚举外——回滚一次部署即可复现。三种出路按需要多少列来选：
**逐列取数**（`select(Model.a, Model.b)` 不碰枚举列）、`type_coerce(col, String())` /
`cast(col, String())` 拿原始串再自己判读（`citations_rows.py` 与 `_require_readable_enums` 都是这条），
或**别读**（deferred 列，但注意随后 `setattr` 会触发一次延迟加载，把炸点搬到 flush）。
`indexing/chunks.py` 的 `_require_readable_enums` 是「必须整实体加载」时的标准做法：加载**之前**
按 mapper 元数据推导出所有 `Enum` 列（实测当前只有 `kind`），一条 `NOT IN` 谓词把脏行报成 409 并
指出 ordinal。三条要记住的口径：谓词里的合法取值取 `col.type.enums`（就是 `values_callable` 落出来
的那串），别再抄一份 `ChunkKind` 成员表；`NULL NOT IN (...)` 是 UNKNOWN，可空枚举列的 NULL 不会被
误捞，而 `None` 过结果处理器本来也不报错；报错 `message` 不回显库里的原始串、原始串只进 `detail`
（`detail` 仅进日志，见 `errors.py:75-77`）。

### 向量半边的跨层规矩（P3-2 第二轮：`llm/` + `services/acl/index_state.py` + `services/indexing/vectorize.py` + `workers/handlers.py`）

`llm/` 在这一轮第一次有消费者，但**只有两个文件**（`services/indexing/vectorize.py` 与
`workers/handlers.py`）；`api/` 到今天仍然没有。P4 两轮之后 `llm/` 又多了三个消费者——
`services/retrieval/ask.py`（查询向量）、`llm/rerank.py`（重排通路，见下面「生成半边的跨层规矩」）、
`services/generation/`（流式生成，同一节）。下面按「写错会静默出错」排序，每条的完整推理在对应模块的 docstring 里，这里只留跨层的那一面。

- **判「向量可复用」只能读索引，不能读 `chunk.embedding_model`**。`indexing/chunks.py` 的
  `_refresh_kept` 对复用行也重写那一列，它记的是「这行该用哪个模型」，不是「索引里那批向量是谁
  算的」——换模型时 MySQL 一侧先说假话，而 `write_chunks` 的 `_divergence_point` 只比
  `text_sha256`，换模型照样报 reused。谓词因此是索引行的 `(embedding_model, text_sha256)`。
- **`acl_version` 是物化主体集的指纹，不是时间序版本**：`acl_version_of` 取
  `sha256("\n".join(f"{len(ref)}:{ref}"))`（**逐条长度前缀**，否则 `{"ab"}` 与 `{"a","b\nc"}`
  同指纹）的前 15 个十六进制位（60 位，稳落 int64，不会因为符号位变负数）。
  用 `count + max(updated_at)` 会让「同一份集合被重算一遍」记成版本变了（时间戳必然更新），
  触发无谓的索引重写——而 `acl_version` 的用途恰恰是等值比较。principals 的拼串**只走**
  `services/acl/principals.py:principal_ref`：在索引层自己写 `f"{t}:{r}"` 会与查询侧
  `retrieval/citations_rows.py:materialized_principals` 分叉成两套拼法，两套都不报错，表现是
  「所有人都查不到」。RBAC 两轴统一落地时改 `index_state.py` 这一处（角色进主体集后，
  「物化集指纹还算不算版本」要重判）。
- **`document_acl` 的生产者是 P3-3 第一轮的 `services/acl/materialize.py`**（此前全仓零写入点，
  所以「EMBED 读不到主体就 409」是那条缺口的症状；现在缺的是**入口**——`dispatch_acl_change` 今天
  零生产调用方，P6 授权 REST 与 P7 通讯录回调必须调它，见下一节）。仍然成立的两句：「没物化过」与
  「权限被清空」在 `read_acl_index_state` 里同形、都报 409；空主体集**不写空数组**——空数组让整版块
  对所有人静默失踪，它的正确处置是 `delete_by_document` 摘行。
- **顺序是硬的**：守卫（含全部校验，排在 `ensure_collection` 之前）→ 读 MySQL 现状（逐列 +
  `cast(..., String())`，避开 `enum_column` 的行加载期 `LookupError`）→ 读 ACL →
  `read_indexed_rows` → 分批 `embed_batch` → 分批 upsert（`is_active=False`）→ 删 stale →
  **放行前重读主体集（口径 9，见下一节）** → 重写落后的 principals → `activate_chunks` →
  同一个 MySQL unit of work 里翻 `chunk.is_active` 并置 READY/`indexed_at`（只 flush，提交仍在
  `run_once`）。可见性放行必须是最后一次索引写，反序会让一次失败的删除留下一批可见的孤儿行。
  **守卫阶段的 409 不产生任何索引副作用**这句话只适用于前半段：口径 9 的重读排在 upsert 之后，
  它报的 409 会留下一批 `is_active=False` 的行——不放行就召不回，方向安全，下一次 ACL_RECOMPUTE
  的 emptied 分支按文档摘掉它们。`DocumentVersion.is_active` 不碰——「向量算完了」与
  「这一版对外生效」是两件事。
- **结算不信任 rowcount**：MySQL(pymysql) 的 UPDATE rowcount 是**改变**行数、SQLite 的是**匹配**
  行数，照它裁决的实现在本机全绿、上线第一次「值本来就都对」的重放（改变 0 行）就报「结算没落上」。
  所以 `synchronize_session=False` 的 bulk UPDATE 之后必须回读一次再判定。`plan_vector_sync` 是
  纯函数且**不看 `is_active`**（可见性归翻列结算，拿它当重嵌依据等于每次中断都重烧整版）。
- **`read_indexed_rows` 的 `DEFAULT_QUERY_PAGE_LIMIT = 16_384` 是数据丢失哨件**：返回条数等于上限
  就抛 409，因为静默截断会让编排把「没读到的行」当成「索引里没有的行」，于是边重嵌边把还活着的行
  判成 stale 删掉。`activate_chunks` / `delete_chunk_ids` 用同一个常量挡单次入参规模。服务端 `query`
  的分端口径**未实测**，这个数只是防御性的。
- **409 一族今天照烧 `max_attempts`**：`settle.fail` 没有「永久失败立即判死」的通道，所以
  「版本行不存在」这种跑一百次也不会变好的任务会先耗尽预算再判 failed。补那条通道属于结算侧改动，
  与入口脚本一起进 P6。
- `workers/handlers.py` 落在事务配额表的默认 `(0, 0)` 上（不 commit / 不 rollback），也落在
  `workers/*.py` 的 Settings 禁 import glob 里——所以 `build_embed_handler` 收标量参数
  （`collection` / `embedding_model` / `embedding_dim` / `retry`），把 Settings 翻成标量是注册点
  （P6 入口脚本）的事。handler 只读 job 的三个坐标（tenant / document / version），**业务事实取自库
  不取自 payload**（排队之后分块可能被重切、授权可能被改）；`payload` 里的 `expected_chunks` 只用于
  对账留痕，走注入的 `on_drift`，不参与判定，也不在本模块 import logging。

### ACL 物化的跨层规矩（P3-3 第一轮：`services/acl/{principals,materialize,index_state}.py` + `services/indexing/acl_sync.py` + `workers/{dispatch,handlers}.py` + `vectorstore/client.py`）

零迁移、零新依赖。补的是 P3-2 二轮留下的**唯一一处生产跑不通**：此前 `document_acl` 全仓零写入点，
EMBED 的 `read_acl_index_state` 因此必然 409。下面按「写错会静默出错」排序，完整推理在各模块
docstring 里，这里只留跨层的那一面。**六条定案已拍板且不可回退**，动其中任何一条都要先回到本节。

- **主体标识只收规范化十进制正整数（定案 2）**：`principal_ref` 现在把 user / department / label
  的 ref 渲染成 `f"{kind.value}:{int(text)}"`，slug 在拼串处直接拒。三处判据早就只认数字
  （`vectorstore/filters.py` 的 `_REF_PATTERN`、`retrieval/query.py`、`db/models/acl.py` 的列注释），
  所以 slug 型 ref 的真实下场是**能物化、能进 ARRAY、永远召不回**——不报错，那篇文档对所有人失踪。
  归一化（`"007"` → `"7"`）与拒收 slug 是两件独立的事：前者选择归一而不是拒收，因为库里那行语义
  无歧义，拒收只会让整篇文档卡在 409 上，而归一让两种写法在下一轮重算里并成一行。判据用
  `_NUMERIC_REF` 而不是 `str.isdigit()`（后者对全角数字与阿拉伯-印度数字返回 True，而表达式白名单
  不认——放过一次只是把错误挪到更晚更难归因的地方），`bool` 单独挡（它是 `int` 子类，不挡会拼出
  合法而错误的 `user:1`）。**收紧只发生在 `principal_ref` 一处**：`index_state` 与检索侧不重复收紧，
  两处各有反向守卫用例钉着，「两处各收紧一遍」迟早漂移成两套判据。
- **`document_acl` 是投影不是真相（定案 4）**：`acl_grant` 是人工授权唯一真相，每轮由
  `materialize_document_acl` 按「文档事实 + grant 现值」整批对齐。因此撤销授权的唯一含义是删
  `acl_grant` 行，**没有也没人维护**「同步删 document_acl」；绕过本模块直写这张表的行，下一轮重算
  会收掉（这是特性）。`source` 记的是「这条主体**为什么**在集合里」，不是「这行归谁管」——所以
  删除谓词不看 source，不在目标集里就该摘掉，档位调整后「显式授权盖住基线」那条留成 GRANT 而不是
  被顺手撤掉。对齐写（缺的插、多的删、只有 source 或写法变的走 UPDATE，**保住 id 与 `created_at`**）
  的三条语句顺序是删 → 改 → 插且都在 flush 前显式执行：`uq_document_acl_document_principal` 立即生效，
  先删才腾出位置，而 `session.add()` 的插入要等 flush 才发出去，反过来就是「新写法撞上还没删的旧写法」。
  两侧对脏值的方向刻意相反：**`acl_grant` 里的脏值报 409 并指出第几条**（跳过它会算出一个「合法主体」
  集写进本表，看起来重算成功而管理员那条实际没生效，且零痕迹）；**`document_acl` 里读不懂的行走删除
  分支**（本模块是这张表唯一的修复入口，在这里报错等于让脏行永久停摆）。计数取我们自己算出的 id
  清单，不取 `CursorResult.rowcount`（与下一节 rowcount 那条同一件事）。
- **空主体集是裁决不是错误（定案 5）**：`effective_document_principals` 的 `ValueError` 在 `_resolve`
  里靠比对 `NO_PRINCIPAL_REASON` 前缀分辨，**不是**裸 `except ValueError`——剩下的两种成因处置完全
  相反（把空集当错误 → 「部门撤销后无人可见」变成一个烧光 `max_attempts` 的作业；把「拼串函数被改坏」
  当空集 → 摘掉整篇文档的索引行，用户视角等于文档凭空消失）。处置是 `emptied=True` → 清表 +
  `delete_by_document`，绝不发 `rewrite_chunk_principals`（那层按设计拒空集）。**要认的成本**：
  emptied 摘的是整篇文档全部版本的行，日后补回部门要**重烧 embedding**（MySQL 不存向量，只能重算）——
  选这个方向是因为「空数组」在检索上与「授权还没同步过来」不可区分，而代价只是钱不是正确性。
- **索引重写覆盖该文档全部版本的行（定案 3）**：`read_indexed_acl_states` 的谓词是
  `tenant_id == X and document_id == Y` 且**不看 `is_active`**。不复用 `read_indexed_rows`——它按
  version 过滤是刻意的（旧版本行要留作回滚依据）。只刷当前版留下的形状：一次 `VERSION_ACTIVATED`
  把某个 `is_active=False` 的历史行放行，而它的 principals 停在撤销前的集合上，从此可见且不报错。
  主链路上唯一守住这一条的是 `tests/test_mainline_lite.py::test_revoking_the_department_narrows_every_indexed_version`
  （文档 A 真 embed 了两个版本，断 `set(rewritten) == 索引里的全部行`）；`acl_sync` 的替身级用例只能证
  「编排把读到的行都发了」，证不了「读到的行是全的」。
- **「已是目标版本就跳过」只在指纹语义下成立**：`acl_version` 是主体集的内容指纹，所以等值比较可以
  当「不用重写」的依据。若哪天换成单调计数（自增、`count + max(updated_at)`），那次 skip 就从
  「省一次重写」变成「撤销永久滞留」——两个不同的集合可以同号。同理，`principals` 与 `acl_version`
  必须**同批**发出：分两次写，中间窗口里索引自己撒谎（集合是新的、版本记的是旧的），下一轮读成
  「版本没动」于是永不重写。索引没有事务，所以「半版已应用」在撤销方向上意味着一批行对已摘掉的人
  暂时可见——靠重放补齐，但**作业永久失败时残留不自愈**。P5 第一轮补上了探针
  （`evaluation/reconcile.py` + `tools/reconcile_index.py`，只读、三态、退 0/1/2），
  它正是「防该推理失效的量具」而不是它的证明：`acl_version` 与 `principals` 永远同批写入
  仍是写入方代码的推理，对账把两列并排读出来，让「半版已应用」在下一轮**看得见**。
  仍未接的是**自动通路**——探针报 `DRIFT` 之后不会替你补排 ACL_RECOMPUTE（那是授权入口的事，P6/P7）。
- **主体集以索引写入那一刻为准，不以作业开始那一刻为准（`vectorize.py` 口径 9）**：EMBED 烧 embedding
  要数秒到数分钟，期间 ACL_RECOMPUTE 可以整轮跑完；不重读就用旧集整行 upsert 覆盖回去，索引回到旧
  指纹且**自洽**，`plan_vector_sync` 只在下一次 EMBED 才比——撤销永久滞留。落点是放行前重读一次、
  变了就按新值整版重写（只 partial update，不重算向量；`plan.acl_refresh_ordinals` 是按**旧**版本算的，
  漏掉「向量没变、只是权限变了」的行恰是滞留的形状）。重读**必须** `for_update=True`：MySQL 默认
  REPEATABLE READ 下普通读用事务第一次一致性读建立的视图，而 EMBED 在这之前已经读过
  `document_version` / `chunk` / `document_acl`，不加锁的重读**照理必然**回到作业开始时那份集合，
  守卫永不触发。锁定读不受该视图约束。**SQLite 上 `FOR UPDATE` 是 no-op**（本机探针实测：同一
  Session 内重读就能看见另一条连接已提交的改动），所以「加锁才看得见」只能在真库复验，本机全绿
  不构成证据。同一句 `for_update` 的另一个消费者是 ACL_RECOMPUTE handler 里的 `materialize`：它对
  document 主行加锁且本层不提交，锁**横跨后面几次 Milvus RPC**（刻意如此，同文档两条 ACL 作业并发时
  两次对齐写会互插行），代价是一篇大文档把 document 行锁按住几十秒——真 MySQL 8.4 的实际串行性未验。
- **角色不进主体集（定案 6）**：可见性只走 ACL。日后接 RBAC 只能走「查询期把 role 展开成成员 refs」
  或「一 role 一集合」，不许往 `effective_document_principals` 里塞 `PrincipalType.ROLE`——改一个
  角色等于 N×M 次索引重写。
- **派发只在 `dispatch_acl_change` 判一次「要不要排队」**：不该排队的触发点返回 `None` 而不是抛错，
  且四个组织事件（部门移动 / 调岗 / 标签改归属 / 离职）**刻意不排**——落一行 job 反而是错的，
  排队会把收权推迟到「有 worker 领到它」那一刻，而那个窗口里文档照旧可见；正确处置是查询期展开
  自然收窄 + 缓存失效。`batch` 必填：`ingest_job` 的终态行只改状态不删行，`(tenant_id, dedupe_key)`
  唯一约束是**永久**的，键里若只有 (触发点, 文档)，「一周后同一文档又收一次权」会被判成重复事件丢掉。
  `document_id` 走**列**而不是塞进 payload（它是 `queue._require_target` 的校验对象，藏在 payload 里
  就没人校验它属不属于本租户），`version_id` 恒 `None`（ACL 作用域是文档；带 version 会把 EMBED 的
  「一版一条」坐标语义混进来，而「只刷这一版」恰是滞留的形状）。`AclTrigger` 是 `StrEnum`，实例与
  裸串哈希相同，所以 `PLAN_TABLE[raw_str]` 照样命中、一路走到 `dedupe_key` 取 `.value` 才炸裸
  `AttributeError`——**必须在派发点做枚举转换**。`needs_index_rewrite` 比的是 `touches_stores`
  （rewrite **或** sync），不是 `rewrite_document_acl`：`VERSION_ACTIVATED` 为真但不重算主体集，
  想区分这两件事要读 `RecomputePlan.rewrite_document_acl`。
- **handler 是一条自愈合投影，不看 trigger**：一律 `materialize → sync`。换来的成本是
  `VERSION_ACTIVATED` 那类「只该同步索引」的触发点多做一次幂等 materialize（写 0 行）；挡掉的是
  「payload 缺键 / 值不认识 / 有人绕过 dispatch 直接写表」三类无界形状，而按 trigger 分支的 handler
  每种都要单独想清楚走哪条分支，漏掉的那条通常是收权。**MySQL 写在前、索引写在后**：handler 抛异常时
  `run_once` 回滚整条 job，Milvus 不回滚——把不可回滚那一步排最后，剩下的窗口只有「索引已写、结算未
  提交」。反过来排会留下「MySQL 回滚到旧集合、索引已写新集合」，那是一次**扩权**，方向比漏刷更坏。
- **主链路端到端（本轮第一验收项）**：`tests/test_mainline_lite.py` 三条用例串 P1→P2→P3，全程不手写
  任何 `DocumentAcl` / `Chunk` / 索引行。只有整链能暴露的三件事：四跳摘要对齐
  （`content_sha256` / `ir_sha256` / `ChunkConfig.digest()` / `acl_version_of` 各自段内自洽过，
  跨段漂移只有跑下来才看得见）；查询侧与物化侧拼的是**同一批串**（定案 2 的唯一实证——分段用例两边
  同出一个函数，命中是必然）；收权是真收权（撤销后召不回，且空集那一支走的是 `delete_by_document`）。
  写这条用例时两条口径要记住：**Lite 的 COSINE 与向量长度无关**（假向量都沿同一根轴 ⇒ 距离同分），
  所以召回断言按 `(document_id, version_id)` **集合**而不是次序；每条负断言必须有同用例内的正对照
  （「局外人召不回」只有在「同事召得回」旁边成立时，断的才是收权而不是检索本身坏了）。五项变异复验
  全部命中：查询侧 dept 串偏移、`acl_sync` 等值比较写反、emptied 分支永假、文档级读收窄成只刷最新版、
  `activate_chunks` 不翻 `is_active`。
- **本轮仍没有的（不是遗漏，是范围）**：`dispatch_acl_change` 的**生产调用方**（P6 授权 REST /
  P7 通讯录回调）、outbox 三 topic 的落行与投递器（继续零生产者）、全库回填入口（要带并发预算，
  独立一轮）、「文档软删后清理 pending ACL_RECOMPUTE」（会跑进 materialize 的 409 分支重放至
  `max_attempts`，结果 fail-closed 但有噪声，与「409 一族照烧预算」同一族，属结算侧改动）。

### 队列的幂等键作用域在租户内（`workers/queue.py` + `db/models/job.py`）

`ingest_job` 与 `outbox_event` 的 `dedupe_key` 都是 **(tenant_id, dedupe_key) 唯一**（迁移
`0003_tenant_scoped_dedupe_key`，此前 0001 是**全库唯一**，是个跨租户越权缺陷而非风格问题）。
键由调用方拼，而调用方手里只有本租户的 id，所以两个租户出现同一个形状（`parse-1`）是必然。
**两半必须一起改，只改一侧各有一种坏法**：索引是全局的而谓词不带 tenant → B 租户入队
**取回 A 的那一行**（B 永远没人跑，A 的行被 B 侧 worker 按 A 的 payload 执行，顺带把别的租户
「有没有排过这个键」做成可探测的）；谓词带了 tenant 而索引是全局的 → B 的 INSERT 撞成
`IntegrityError`（500）。因此这是**一条跨层规矩**：凡按 `dedupe_key` 查既有行的地方，
tenant 必须进谓词，与 `_require_target` 的「租户条件写在谓词里而不是取回来再比」同一族。

三处探测器分工，别把它们合成一条：`tests/test_db_ops.py` 的两条按列直接撞（同租户仍撞 /
跨租户两行 / 声明层核对约束**集合**——只测行为挡不住「全局与复合两条同时留着」），
`tests/test_workers_claim.py::test_the_same_dedupe_key_in_two_tenants_is_two_jobs` 走 `enqueue`
证查询侧，`tests/test_migrations.py` 证模型与迁移两侧描述同一套索引。
`NULL` 不参与去重（MySQL 唯一索引容纳多个 NULL）这条**没变**；`utf8mb4_0900_ai_ci` 折叠
大小写也没变（同租户内 `parse-1` 与 `PARSE-1` 是同一个键，实测 `'a'='A'` 为真），所以键只能
由整数 id / 枚举 value 拼，不要拿原始文件名当键。
**真 MySQL 8.4 的执行已于 2026-12-11 复验（前半销账）**：一次性隔离栈（`kbp6-*`）的**空库**上
0001→0002→0003 全部真执行，`alembic check` → `No new upgrade operations detected.`，且
`information_schema` 里两条复合唯一索引逐字就位（`ingest_job.uq_ingest_job_tenant_dedupe_key`
与 `outbox_event.uq_outbox_event_tenant_dedupe_key`，列序都是 `(tenant_id, dedupe_key)`）——
所以 `DROP INDEX` + `ADD CONSTRAINT UNIQUE` 能跑通这件事已不是推理。**仍未证的是后半**：
「有数据的表上重建唯一索引」是否 INPLACE（本轮是空库，锁行为压根没被触发），
见该 revision 的 docstring。

### 领取循环的跨层规矩（`workers/`）

- **要读「库里现在是什么」就必须 `populate_existing=True`。** SQLAlchemy 在 identity map 命中时
  不会用新读到的列值覆盖内存对象（`loading.py:1135-1142` 只在 refresh 路径上强制），而常驻
  worker 的 Session 里几乎一定留着那一行——领取就是它自己写的。`claim_next_jobs` / `renew` /
  `settle._lock_job` / `reclaim_stale` 四处一律 `FOR UPDATE` + `populate_existing`：**锁挡的是
  「别人同时改」，挡不住「别人已经改完」**。少那一处的实测形状是易主后 `renew` 仍返回 True、
  僵尸 worker 能把别人正在跑的行判成自己的终态。
- **一条 job 的原子单位只在 `runner.run_once` 里提交，共两处：领取之后、每条 job 结算之后。**
  其余入口只 `flush`，好让调用方把它们拼进自己的 unit of work（`enqueue` 尤其必须）。由
  `test_only_the_step_driver_opens_a_transaction` 按**数量**钉，配额写成
  `tests/test_workers_claim.py::_TRANSACTION_QUOTA`（runner `(2,1)`、heartbeat `(1,0)`、
  loop `(1,1)`，其余文件 `(0,0)`，且核对表里没有幽灵文件名）——只钉位置挡不住「顺手再加一处
  提交」。**计数走 AST 而不是子串**：这一层的 docstring 成段在讲「唯一的 `session.rollback()`
  调用点」这种话，按文本数会把解释本身数成违规（上一版就是这么红的）。
  领取为什么要单独提交：不提交则 running 与 `attempts` 在 handler 跑完前对谁都不可见，于是
  崩溃型 handler 无限重跑（连接一断服务端回滚，`attempts` 归零，`max_attempts` 形同虚设），
  挂死的行连 `reclaim_stale` 都够不到（它只扫 running）。handler 抛异常时**先 rollback 再
  `fail`**：失败的 flush 把 Session 置成必须回滚态，不回滚直接结算抛 `PendingRollbackError`，
  原始异常一起丢（2026-12-08 实测）。原子单位因此是「一条 job」，不是「一次调用」。
- **心跳是第一个例外，也是刻意开的那个口子**（`workers/heartbeat.py`）：它提交在**另一条连接**
  上，因此上面那句「一条 job 的原子单位」的边界一条都没被触及。直接拿 worker
  手里的 Session 调 `renew` 是**无效形状**：改动停在未提交的事务里，对别的连接与回收器都
  不可见（`test_renewing_on_the_handlers_own_session_stays_invisible` 钉的就是它，别「修好」）。
  有用的心跳必须同时满足**另开连接 + 自己提交 + 与 handler 并行**，所以它是
  `run_once(..., heartbeat_session_factory=...)` 显式打开的**可选**能力（默认关：每拍多占一条
  连接，只有 handler 可能长过租期时才值得）。四条会写错的口径：**每拍一个新 Session**（复用同一条
  会累积未提交状态，一次失败后整条连接作废）；**第一拍立即打**（否则一条早已易主的任务要等满
  间隔才发现）；**丢行即停、失败不停**（续租 `False` 意味着已不是持有者，继续敲库只是噪声，
  而一次瞬时异常不该放弃租约——累计进 `failures` 上限截断）；间隔由 `CLAIM_TIMEOUT_SECONDS // 3`
  算出（不再写第二个 900/300 字面量，且容得下连续丢掉两拍）。
  顺序是硬的：`with` 的退出必须在 `succeed` / `fail` **之前**——结算走阻塞的 `FOR UPDATE` 而
  `renew` 走 `SKIP LOCKED`，两者并发时最后那拍会拿到一个**假**的 `False`（行还是我的，只是正在
  被我自己结算），所以由 AST 用例钉结构而不是靠时序（时序断言在 SQLite 上本就是 flaky 的）。

- **常驻循环的出口只有一个返回值**（`workers/loop.py:run_worker` → `LoopSummary`）。它是
  `while True` 的可测内核，不是入口脚本：不 `import signal/os/sys/logging`、不 `raise SystemExit`、
  不调 `print`，退出码与日志去向归部署侧。六条口径里最容易写反的四条：**一轮只读一次时钟**
  （分两次读，同一轮里就会「按 A 时刻判某行租约已过期，却按 B 时刻给它盖新的 `locked_at`」，
  租期被自己刚写的值抹平且零报错；构造期不探测时钟就是为了让调用次数可数）；
  **回收按节奏不按轮**（启动第一轮必扫——重启最常见的场景就是「上次崩了」；之后每
  `WORKER_RECLAIM_EVERY_SECONDS` 扫一次，比例由用例钉 `* 5 <= CLAIM_TIMEOUT_SECONDS`，
  不留第二个 900 字面量；每轮都扫等于把一条带 filesort 的全表维护动作塞进每条任务的延迟路径）；
  **空转才睡轮询、有活立刻进下一轮**（写成每轮都睡，一次导入 5000 条要 5000 x 间隔才排空，
  吞吐被一个与负载无关的常数钉死；睡之前还要确认「还有下一轮」，因为被 stop 打断是常驻进程
  最常见的退出方式，每次白等一个间隔就是 shutdown 的延迟上界）；
  **`AppError` 不算基础设施故障**（`LeaseLostError` 穿过 `run_once` 是常规竞争结果，计入故障预算
  会让长任务密集的队列把 worker 判死重启）——但两类失败**都必须先回滚**（`_discard` 是整层唯一的
  `session.rollback()` 调用点）：`run_once` 让 `AppError` 原样穿出，handler 半途的写入还挂在事务里，
  不回滚就会在下一轮的 claim 里被 flush 出去，**我们替别人正在跑的那一行改写了持有者**；
  不滚则一次失败的 flush 把 Session 标成待回滚，下一轮每条语句抛 `PendingRollbackError`，
  「一次抖动」变成「这台 worker 从此废掉」。故障预算数的是**连续**失败，一次跑成的轮次清零它。
  `handlers={}` 在构造期就拒：那不是「什么都不干」而是**永远空转且看起来健康**
  （`run_once` 的 `kinds` 取键集，队列全在 pending 里烂掉而进程安静）。
  它在 SQLite + 注入时钟上证的是**顺序语义**（节奏、各类计数、回滚、退出原因）；
  「两个常驻 worker 并跑会不会互相抢行、抢输的一方是不是只算易主」不在 `make test` 证明范围内，
  与并发领取同属 `tests/test_workers_claim_mysql.py`（受环境变量门控，见下一段）。
  循环与心跳是互相成就的两侧：只有常驻循环才让「一条 job 的心跳」有意义，而上面那条
  「挂了不再由租约兜底」的取舍也只有在常驻进程里才成立。

**心跳的可证边界（2026-12-08 本机探针实测，不是推断）**：文件库 SQLite（`sqlite:///…`）是
QueuePool，同线程两个 `Session(engine)` 拿到**不同物理连接**，跨线程 `renew` + `commit` 后主
Session（expire 后）与第三条连接都读得到新 `locked_at`——所以「独立连接 + 提交即可见」在 SQLite
上就证得了。反过来内存库（`db_session` 的 `sqlite://`）是 SingletonThreadPool：同线程共用一条
连接（心跳那次 commit 会顺手提交调用方的工作），另一条线程拿到的是**空库**
（`no such table: ingest_job`），因此 Session 工厂**必须由调用方注入**，不能从
`session.get_bind()` 自己造。「handler 正在写时心跳照常续租」SQLite **结构上**给不出：库级写锁下
实测等满 busy timeout（5.22 秒）后报 `database is locked`，只有 InnoDB 的行锁 + MVCC 才成立——
那三条在 `tests/test_workers_claim_mysql.py` 第 3 节，**2026-12-11 已带凭据真跑**（隔离栈上的
MySQL 8.4，`RUN_INTEGRATION=1` 全文件 **15 passed**），所以口径从「待复验」换成
「真库上并行续租成立，但它证的是**两条真连接**（`poolclass=NullPool`）而不是两个常驻进程」——
两个 `python -m kb.processes.worker` 并跑时交叠的不止领取（还有信号处理、心跳线程、`run_once`
的两处提交），那件事本文件不主张，今天仍是「SQLite 替身级证了语义，真多进程未证」。

两个**接受的取舍**：开心跳后「handler 挂死但进程还活着」不再由租约兜底（心跳一直续，上界挪到
handler 自己的 deadline——没有超时就没有心跳的意义）；两个时钟写同一列 `locked_at`（runner 注入的
`now` 与心跳的 `utc_now`），于是 `renew` 的**时钟方向**从纸面隐患变成活隐患：注入时间超前于墙上
时钟时，续租会把 `locked_at` **往回**推，租约反而提前到期。后者尚未加守卫。

### IR 落库与回读（`services/storage`）

`DocumentVersion.ir_bucket / ir_object_key / ir_sha256 / ir_size_bytes` 四列的唯一生产者与消费者。
对象键只由整数 id 组成（`ir/{tenant}/{document}/{version}/ir.json`），不含原始文件名——文件名进
key 同时带来路径穿越面与日志泄漏面，且换名重传会落两个对象让「重跑覆盖同一对象」变成「留孤儿」。
错误分类与 `s3.py` 刻意不同：`load_ir` 把「对象不存在」也报成 `IrIntegrityError`（409）而不是 404，
因为走到这里意味着 MySQL 已记录位置，「存储说没有」是**两侧不一致**，409 才指向该修的那一侧；
传输失败仍透传 `UpstreamError`（502）。校验顺序固定「长度 → 摘要 → `from_json_bytes`」——读回半个
IR 交给分块会先静默产出一批缺块草案，再在最难归因的地方炸。完整性摘要用 `ir_sha256`，
**不是** `content_sha256`（后者两份不同解析器产出的同正文会互通过），也**不是** RustFS 的 etag
（实测是 MD5）。RustFS 的真跑通冒烟在 `tests/test_storage_rustfs.py`，默认 skip 且受环境变量门控，
不进 `make test` 的默认路径。**它 skip 得没有声音**：`RUN_INTEGRATION=1` 之外还要 `Settings` 读得到
`s3_access_key / s3_secret_key`，缺一律 module-level skip（不是 fail），所以「集成已跑」必须看 pytest
摘要里的 `9 passed` 而不是「没红」。2026-12-08 的 9 条全绿是临时起一个测试专用 RustFS 容器
（`127.0.0.1:19000`，凭据只在进程 env 里给）跑出来的——`.env` 里那两条是空的，容器自己的凭据我也读不到
（`.env*` 对代理禁读）。走的是 `Settings` → `from_settings` 这条生产路径，环境变量压过 `.env`
（pydantic-settings 的 os env 源优先级高于 env 文件），所以被验证的是客户端与语义，不是某个固定桶。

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
Rerank 走 `dashscope` 2.x 原生 SDK 的 `Client.rerank.create`（**2026-12-09 改判**：不再用
`langchain_community.DashScopeRerank`——它包的是 1.x shim，失败只炸成裸 `AttributeError` /
`TypeError`，接不上 `classify.py` 的按类分派表，且会**无条件**把 model 覆盖成 `gte-rerank`，
该包已 sunset）。凭据只从环境变量读取，
`Settings.require_dashscope_key()` 在调用点显式失败。

**Embedding 通路已改判并落地（2026-12-07 拍板，P3-2 第二轮实施）**：入库走
`langchain_openai.OpenAIEmbeddings` 打 compatible-mode，不再用 `langchain-community` 的
DashScope 原生 Embedding 类——与 ChatOpenAI 同源（一个 base_url / 一把 key / 一套 HTTP 语义），
失败控制天然复用 `llm/policy` + `llm/breaker`，且支持 `dimensions`。三个构造期口径是硬要求
（`llm/embeddings.py`：`chunk_size=spec.batch_size`、`max_retries=0`、
`check_embedding_ctx_length=False`），少任一条就变成「我们以为切了一批、实际发了五次」或
「执行器与 SDK 自带重试叠成 3x3 捶上游」。

**两个前提在 2026-12-11 之前一直未实测**：compatible-mode `/embeddings` 的 batch 上限，以及它是否真
接受 `dimensions`。**这两条现已量出（见上面那段的 VERDICT），下面余下的 token-plan 读数保留为历史
与判别方法，别再当现状引用。** 卡它们的原因当天换过两次：先是「本机 key 为空」，后是
**「key 有，但它只在 token-plan 网关有效，而在那台拿不到任何向量与重排名」**——`probe_embeddings`
真跑出来是 `batch=1` 就 `404 Model not exist`，探针**没有**把这条写成「上限是 0」，因为对照的
最小请求同样失败 ⇒ 落进「没测出来」那一态（三态判定在这里正好挡住了一次误读，见下）。
**`退 1` 与 `退 2` 不是一回事，读这份结论时要按探针自己的口径**：退 2 才是「没凭据 / 旗标敲错」，
退 1 是「跑通了但某个问题没量出来」——本轮两个模型名（`qwen3.7-text-embedding` 与
`qwen3.7-text-embedding-flash`）各跑一次，**两次都是退 1**，也就是请求真发出去了、上游真答了
（404 也是一个答复），只是答的不是「批量上限」这个问题。
2026-12-11 把三台主机 × 四条路由 × 五个名字一次性对齐过，判别链是齐的（**401 = 还没走到路由；
404 Model not exist = 路由在、名字不在那台的名单；400 url error = 名字在名单但路由不对**）。
**同一日由用户补齐的成因（平台侧口径，不是我们的实测）**：token-plan 是**专属环境**，它的
API key 与模型列表与其他环境**均不互通**，并且**它不提供 Embedding（向量）与 Rerank 模型**，
只有文本生成族。这把尺子一次量平了三件事——别的主机回 401 是环境隔离的必然（不是 key 失效、
也不是区域没开）；token-plan 回 404 不是「名字打错」而是**那台本就不含这两族**；以及
**部署时 `DASHSCOPE_API_KEY` 与两个 base_url 必须成对来自同一个环境**——混用（token-plan 的 key
指普通百炼的 base_url，或反过来）不会有一个能用的组合。要接向量与重排，得**换一套非 token-plan
环境的凭据 + 端点**，那是账号侧的事，不是改配置项的一行值。

**同一日稍晚换成按量计费的普通百炼 key，上面那两个前提已销账，且部署已整体脱离 token-plan**
（下面那段 token-plan 读数保留为历史，别再当现状引用）。当前的配置现状实测过——`.env` 里
`DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1`、
`DASHSCOPE_RERANK_BASE_URL=https://dashscope.aliyuncs.com/api/v1`，**两条都不再指向
`token-plan.maas.qianwenaiapi.com`**；`qianwenai.com` 那两台（`maas.` 与 `cn-beijing.maas.`）
对这把 key 也不再用，所以那张主机 × 路由矩阵今天没有生产意义，只留下判别方法。

- `probe_embeddings` 在 `qwen3.7-text-embedding` 上**退 0**，VERDICT 两行：**批量上限——20 可用、21
  被拒**（400 `bad_request`，二分定位到 20/21 之间）；**`dimensions` 接受度——7 个维度全部被接受**
  （256 / 512 / 768 / 1024 / 1536 / 2048 / 2560，逐维真取回对应长度的向量）。这与文档给的「批次
  大小 20」**逐字对上**，那条从「文档口径」升为「实测口径」。因此 `EMBEDDING_BATCH_SIZE` 的默认 10
  不再是「不知道上界在哪的保守占位」，而是**已知上界的一半**；抬到 20 是一次显式改动（改默认值 ⇒
  `.env.example` 要重跑），本轮没有做。探针那句「只覆盖本机这一次观测」仍然成立——它是单次网关
  读数，不是容量结论。
- 重排**两条路由都通**：`/compatible-api/v1/reranks`（OpenAI 兼容形状，回 `results[{index,
  relevance_score}]`，不带文档正文）与 `/api/v1/services/rerank/text-rerank/text-rerank`（原生形状，
  回 `output.results[{document.text, index, relevance_score}]`）**同一批文档给出逐位相同的分值**
  （0.86552… / 0.55958… / 0.03455…）。我们生产走的是原生 SDK `Client.rerank.create`，即后一条。
  「仍未实测」清单里那条「这把 key 到不了 rerank 通路」已不成立；**仍成立**的是 `documents` 的
  条数与长度上限未量、`instruct` 参数我们没在用。
- **生成链今天被账号模式卡住，不是被路由卡住**：同一个 key 打 `qwen3.7-plus` 回 **403**
  `AllocationQuota: Free quota exhausted. To continue accessing the model on a paid basis, please
  add funds or disable the "use free tier only" mode`，而 `qwen-plus` 与 `qwen3.7-max` 是 **200**，
  `qwen-turbo` 回 **429** `limit_requests`。也就是 403 说的是**这一个模型的免费额度**加上「仅免费
  额度」模式，不是 key 失效、也不是端点坏了——换名即通就是证据。副作用要说清：**P6 的真跑清单里
  凡打 `llm_model` 的步骤（问答、生成、judge 探针）现在都会撞这一条**，要么充值/关掉「仅免费额度」，
  要么把 `LLM_MODEL` 换成一个有额度的名字。顺带一条与 `enable_thinking` 同族的读数：
  `qwen3.7-max` 在**没传** `enable_thinking` 时照样回了 `reasoning_content`，也就是公网百炼那台
  与 token-plan 一样**默认开思考**——`wiring.decision_chat_spec_from_profile` 恒置 `False` 那条
  在两台网关上都是承重的。

下面是 token-plan 那把 key 期间的逐条读数（判别链本身仍然可用，配置现状已不是这样）：

- `.env` 里 `DASHSCOPE_BASE_URL` 指的是公网 `dashscope.aliyuncs.com/compatible-mode/v1`，而那把
  key 在那台**连 chat 都是 401** ⇒ 当时配置的那一对组合压根跑不了生成，探针拿到读数全靠把
  `DASHSCOPE_BASE_URL` 注入成 token-plan。换成按量计费的普通 key 后这条卡点消失，**但 P6 真跑清单
  现在卡在另一处**——`qwen3.7-plus` 的 403（见上面那段）。
- 文档给的向量/重排主机是 `https://maas.qianwenaiapi.com`（原生 `/api/v1`、OpenAI 兼容
  `/compatible-mode/v1/embeddings`、兼容重排 `/compatible-api/v1/reranks`），另一份模型页写
  `cn-beijing.maas...`。**两台对这把 key 一律 401**（含 chat 对照），也就是它不是「区域没开」，
  是这把 key 不归属那两台。
- token-plan（这把 key 唯一有效的那台）：`/models` 回 25 条，**零** embedding / rerank 名（清单是
  chat + audio ASR/TTS + 图像 + 视频 + `decision-model` / `decision-model-preview` / `auto`）；
  三条向量路由 × `qwen3.7-text-embedding` / `qwen3.7-text-embedding-flash` / `qwen3-vl-embedding` /
  `text-embedding-v4` / `text-embedding-v3`，加五条重排名（含公网标准名 `gte-rerank` /
  `gte-rerank-v2` / `qwen3-rerank`）**全部 404 Model not exist**，而 `/compatible-api/v1/reranks`
  在那台是**无 code 的裸 404**（路由压根不存在）。⇒ 读数与平台侧口径同向，两件事分开说：
  **实测到的是**「这把 key 在这台拿不到那 15 个名字」；**平台侧声明的是**「token-plan 根本不含
  Embedding 与 Rerank 两族」。后者把上一版那句「不能主张网关不含向量」替掉了，但仍要说清它是
  **被告知而非被测出**——我们没有拿第二把 token-plan 的 key 做对照，也没量过「不互通」的确切
  边界（哪些模型在另一侧、路由形状是否一致，全未验）。
  结向量这张账要一把在 `maas.qianwenaiapi.com` 上有效的普通 API key，**换 `DASHSCOPE_BASE_URL`
  一个值不够**——key 与环境是绑在一起的。
- 顺带从文档拿到**两条未经实测但可直接抄的口径**（抄的时候要说清是文档口径、不是实测读数）：
  `qwen3.7-text-embedding` 的批次大小是 **20**、每批最大 128,000 token、维度
  2560/2048/1536/**1024（默认）**/768/512/256 —— 与 `EMBEDDING_BATCH_SIZE=10` 的「保守占位」不冲突
  且给出了上界，而 `le=256` 那个闸门比文档给的 20 宽 12 倍；`qwen3-vl-embedding` 默认 **2560** 维、
  单条 32,000 token，且它走的是 `MultiModalEmbedding`（`input=[{"text": ...}]`）而**不是**
  `/compatible-mode/v1/embeddings` —— 换 VL 向量等于换掉 `llm/embeddings.py` 整条客户端通路，
  不是改一个模型名。
本轮交付的是**量它们的工具**而不是结论：`src/kb/tools/probe_embeddings.py`，不进 `make test`
（无网络、无凭据），要人带**对的** key 手工跑一次——

```bash
DASHSCOPE_API_KEY=... uv run python -m kb.tools.probe_embeddings
```

它打的是生产那条链（`BailianEmbedder` + `embed_batch` + `run_call`，与 worker 里一模一样），不是
裸 HTTP：用裸 HTTP 量出的上限回到我们自己的切批口径下可能不成立。判定刻意是三态的
（可用 / 被拒 / 没测出来）——只有 `BAD_REQUEST` / `CONTEXT_TOO_LONG` 算「上游对这个请求形状说了
不行」，一次 401 或 429 落在第 64 批上说的是凭据或上游坏了，不是「上限是 32」；第一个失败点之后
立刻补一发 `batch=1` 当对照，对照也失败、或同一形状自己一拒一过（那是抖动），整轮结论作废而不是
被写成上限。退出码 0 = 两个问题都有结论，1 = 至少一个未测出，2 = 没凭据或旗标敲错。
`--batch-sizes` / `--dims` / `--model` / `--dim` 覆盖默认序列（粗扫
`1,2,4,8,16,24,32,48,64,96,128`，维度只试 `Settings` 白名单里的值）。网络只收敛在一个 `Prober`
注入点上，所以判定逻辑本身有 40 条离线用例（`tests/test_tools_probe_embeddings.py`）。量出来后把
`VERDICT` 那两行抄回这里并同步 README 的技术栈行；不要把「文档说支持」当「实测过」。

`EMBEDDING_BATCH_SIZE` 的默认 **10 是保守占位，不被任何观测支持**（官方文档对 batch 上限自相矛盾，
10 与 20 两处都出现过；2026-12-11 从 embedding 指南的模型表读到的是**批次大小 20 / 每批最大
128,000 token**，`qwen3.7-text-embedding` 那一行——这是文档读数不是实测，因为**这把 key 打不到向量
路由**（见上面「两个前提」），要抬到 20 得先有一把能跑 `probe_embeddings` 的 key 复验一次，
否则就是把一个保守占位换成一个同样没被观测支持的数）。它的 `le=256` 上界同样不是上游的数，而是「一批失败只重一批」不退化成
「重跑整版」的容量口径。`embedding_timeout_seconds` 与 `embedding_max_attempts` 各管一件事
（一跳的墙钟 / 跳数），退避曲线刻意复用 `llm_retry_*`——本仓只有一条上游捶打的节奏，两套退避
迟早漂移；`tests/test_llm_wiring.py::test_embedding_retry_policy_splits_attempts_and_shares_backoff`
红的时候就是在提醒这件事要拆了。

**可切换范围是刻意的边界**：`ModelProfile`（`domain/model_profile.py`）只包含生成模型与
Rerank 模型，**不含 Embedding**。Embedding 换模型等于换语义空间，老向量立刻失效且不会报错，
因此全系统只有一套向量口径。将来真要多种向量，做法是「一 embedding profile 一个 collection」
的并行索引，不是把 embedding_model 塞进 profile。

档位绑定在**知识库**上，由管理员配置（P1 建 `model_profile` 表 + `knowledge_base.profile_id`）；
用户不可自选。没绑定时用 `llm/wiring.py: default_profile_from_settings()`。

**今天的降级链长度是 1，所以「降级不静默」那条在真上游上零覆盖**（2026-12-11 对拍
`Settings()` 与 `Settings(_env_file=None)` 照出来的，两条路径都是空串）：`llm_fallback_model` 未配
⇒ `run_call` 的链只有主模型一个成员。这不是缺陷而是配置现状，但它的后果要说准——
**今天线上不存在「降级到 B 而账上写 A」这一类事故的可能**，一旦运维填上 fallback 就突然有了，
而那正是「`degraded` 标记必须可验」从推理变成可观测的时刻。所以 P6 出口做看板时，
`is_degraded` 一栏**在没有 fallback 的环境里恒为 0 是预期的**，不要据此判定「降级逻辑没接线」；
真要验，得手工填一个 fallback 模型再打。顺带一条同名发现：token-plan 的 `/models` 名单里有一个
`decision-model` / `decision-model-preview`（与 `auto` 并列），看形状就是给工具决策那一跳用的专用
档位——我们没有在用（`wiring.decision_chat_spec_from_profile` 从 profile 派生，走的还是
`llm_model`）。要不要接它属 P6 之后的模型档位那一轮，前提同样是**先验一次它在真上游上的行为**
（它与 `qwen3.7-plus` 的 tools 支持度是否一致，完全未测）。

### 模型失败控制只有一个入口

分类在 `llm/classify.py`，决策在 `llm/policy.py`，执行器在 `llm/call.py`，熔断状态在
`llm/breaker.py`，配置翻译在 `llm/wiring.py`，向量通路在 `llm/embeddings.py`，
**非流式的工具决策环**在 `llm/toolcall.py`（`run_call` 的第二个消费者，见「Agentic 层的跨层规矩」）。
调用点不得自行拼 try/except + sleep 重试，也不得自己判 `except TimeoutError`。
四条已定的规则容易写错，改动前先读这几个文件：

- **已经向用户吐过 token 就不重试**——重复输出比缺一截更糟，此时只能走降级或拒答。
- **降级不静默**：响应要能看出实际用了哪个模型、是否 degraded，否则用户拿到弱答案会当成正常答案。
- **没退路时给来源，不给编造的答案**（`Action.REFUSE_WITH_SOURCES`）。
- **embedding 不参与降级链**：`embed_batches` / `embed_batch` 不传链时就是 `spec.model` 单模型，
  传了别的当场 `ValueError`（`llm/embeddings.py:_chain_of`）。换向量模型等于换语义空间，旧向量不报错、
  只会静默失效——允许「日志说降级到了 B、实际请求的是 A」比失败更坏。
- **`classify.py` 里那几个 `httpx.*` 分支挡不到供应商的传输故障**：本仓装的 `openai` 建在 `httpx2`
  上，它的 `HTTPError` 与 `httpx` 的同名类**没有继承关系**（实测 MRO 到 `object` 就停）。链路上的
  连接类失败靠的是 SDK 自己那句 `raise APIConnectionError(request=request) from err`——因此「追
  `__cause__`」不是锦上添花而是唯一通路，不追就把一次真故障洗成 `UNKNOWN`（既不进熔断桶也不重试）。
  同一句也说明连接类失败的 `retry_after_ms` 恒为 `None`（那层包装不带 response），不是漏读。不要为了
  「多认一类」去 import `httpx2`：那是 openai 的传递依赖，随对方版本漂移。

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
- **本轮已认的两条有损项**（不是 bug，缺的都是 P6 的出口）：`degraded_codes` **当时没有对应的列**
  （只进响应 meta 与日志，落库的是派生的 `is_degraded`）——**这一条已由迁移 `0004_qa_degraded_codes`
  补上**（`qa_message.degraded_codes JSON NOT NULL`，默认空 list），所以今天缺的不再是列而是
  **写者**：`qa_message` 全仓仍零 ORM 构造点，落库通路属 P6 的 QA 持久化那一笔；
  `load_citations` 的 `DropReason` 分布既不到
  `AnswerOutcome` 也不到日志——「召回了但引用全被摘掉」今天只能说出 `all_citations_dropped` 这一句，
  说不出摘掉的原因。两者与 P6 的响应装配、观测面一起补。

**本轮不主张服务端结论**：网络断言全部在注入的 httpx 替身 / 假 `ChatClient` 上真跑，但 SDK 参数
装配走的是真 `ChatOpenAI` 与真 `dashscope.Client` 构造。

**其中两条已在 2026-12-11 拿到真读数**（端点 `token-plan.maas.qianwenaiapi.com/compatible-mode/v1`、
模型 `qwen3.7-plus`。**读之前先注意：部署当天稍晚已整体脱离 token-plan 换成公网百炼的按量计费
key**，见「模型接入」——换端点后**只重认了其中一半**：公网百炼上 `qwen3.7-max` 在**没传**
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

以下**仍未实测**：DashScope 是否真发 SSE keepalive（不发则 `inter_chunk_seconds` 的实际松紧不同）、
rerank 服务端 `documents` 的条数与长度上限（**通路本身已通**——2026-12-11 换按量计费的普通 key 后
两条重排路由都拿到了逐位相同的分值，见「模型接入」；token-plan 那把 key 上「五个 rerank 名全回
`404 Model not exist`」是**换 key 之前**的读数，只留判别方法。未量的是**上限**这一件事本身）。
顺带一条**未经实测的形状提示**：重排接口自己带一个
`instruct` 参数（问答检索 vs 语义等价，FAQ 场景文档显式给了不同指令），而 `llm/rerank.py` 现在
不传它，取的是上游默认策略——真要调排序质量，这是我们没在用的一个旋钮，且它与 `documents`
上限同属「拿真上游量一轮再回来定口径」的清单）、
真流断开时 `OpenAITimeoutError` 落进分类表的哪一支。按 `tools/probe_embeddings.py` 的形状留了
手工探针的位置，本轮没有产出新探针——它与 REST 入口同属 P6。

### Agentic 层的跨层规矩（Agentic 第一轮：`services/agent/**` + `llm/toolcall.py`）

零迁移（工具轨迹写既有的 `audit_log`），一个新依赖族（`langgraph` 1.3.0 +
`langchain-mcp-adapters` 0.3.2）。这一轮把 P4 的固定管线换成 `decide → tools → evaluate → complete`
四节点图，让一句里有两个事实来源的问题（「差旅标准是什么 + 我这个月有没有超标」）一次答完：
标准走知识库，实际报销走业务网关。下面按「写错会静默出错」排序，完整推理在各模块 docstring 里，
这里只留跨层的那一面。

- **失败控制的入口没有变，图不持有模型**（定案 4）：`ChatOpenAI` 的构造点仍只有 `llm/chat.py` 一处，
  `decide` 节点调 `llm/toolcall.py:decide_turn`（内部就是 `run_call` + 链 + 退避 + 熔断）。
  **不做 `BaseChatModel` 子类**——`bind_tools` 在基类上默认抛 `NotImplementedError`，而 LangGraph 对
  节点的唯一判据是「返回的 `AIMessage` 上有没有 `.tool_calls`」。消掉的风险是「框架绕过我们的重试环
  自己打 SDK」；余下的形状是「有人在节点里顺手 `ChatOpenAI(...)`」，它在运行时完全正常，只是重试、
  降级、熔断与账目一起静默失效——**只有 import 图看得出来**，所以有一条 AST 门禁按 glob 断
  `services/agent/**` 不得 import `langchain_openai` / `openai` / `dashscope`，
  **也不得 import `langchain_core.messages`**：消息词汇有两套（我们的 frozen 值对象 vs langchain 的），
  翻译点唯一住在 `toolcall.py`（定案 3）。第二套词汇直接出现在节点里，将来换框架要改一片节点。
- **`add_messages` 是按 id 合并，不是追加**（R7，本轮最容易写出「看起来正确、实际什么也没删」的一条）：
  摘掉最旧的一轮工具往返**只能发 `RemoveMessage`**；返回一个更短的消息列表是无效动作——历史照涨，
  而代码在 review 里挑不出毛病。`state.remove_oldest_round` 因此返回 tuple（调用点显式 `list(...)`），
  一次只摘一轮，摘无可摘返回空并让 `SHRINK_CONTEXT` 走到 `ModelCallError`（宁可失败也不要静默撑爆）。
  配的用例断的是**结果**：摘完状态里的消息 id 集真的变小、替身收到的历史真的变短。
- **未声明的 state 键被静默丢弃**（实测）：增量里键名拼错零报错，`AgentState` 那 14 个通道是唯一清单。
  形状也不统一——节点收到的是 schema **实例**，而 `.invoke()` 与 `stream_mode="values"` 的事件是
  **dict**；入口给实例才拿得到完整通道集，`as_state` 遇到第三种形状直接 `ValueError`（不能当空状态，
  那会让一次装配错误退化成「问句丢了」）。出口的 dict 只含**被写过**的通道，而「缺席」不等于「空值」：
  `state_from_updates` 按字段表逐个回填默认值，因为 `question` 那类 str 字段若 `.get()` 成 `None`，
  会被 `str(None)` 静默接住渲染成 `"None"` 进提示（炸不响的那一类）。另一处「两个形状」说的是
  **一条 tool_call**：状态里的是 dict（langchain 规范化产物），我们自己的 `AssistantTurn.calls` 是
  `ToolCall` 实例，取法只有 `call_parts` 一份——只认 dict 的版本遇到对象静默返回 `None`，那条工具消息
  就摘不掉，历史里留下一条与「没摘」完全同形的孤儿回灌（R7）。
- **`recursion_limit` 只认 config 顶层，单位是超步，默认值是哨件**：写进 `configurable` 里
  **静默不生效**；一个超步 = 一次节点执行（边不计数）；实测默认 10007 且节点内
  `config["recursion_limit"]` 直接 KeyError，所以**不能在节点里读它兜底，只能自己数步**。
  `GraphRecursionError` 的 MRO 是 `RecursionError → RuntimeError`，**不是 `AppError`**，而
  `core/errors.py` 只映射 `AppError`——不在图的边界接就是 500「未知异常」。因此软预算在
  `evaluate` 里路由（`agent_max_tool_calls` + 墙钟），`recursion_limit` 只兜底，换算写成具名常量
  （`STEPS_PER_ROUND=3 / SPARE_ROUNDS=1 / FINISHING_STEPS=2 / RECURSION_SLACK=4`，
  `recursion_limit_of(soft_max_steps(3)) = 18`）并有一条用例**把软闸调到失效**专门跑兜底分支——
  否则那一支是一辈子只出错时才执行一次的死代码，出事时第一次执行就是第一次出错（R10）。
- **条件边与节点的类型注解会被运行时 `get_type_hints` 求值**：本文件顶部那句
  `from __future__ import annotations` 之下，注册进图的函数其注解类型必须**运行时可见**
  （把 langgraph 类型塞进 `TYPE_CHECKING` 会在 `compile()` 当场炸，而不是在我方代码里炸）。
  条件边返回未知路由值是 langgraph 自己的 `KeyError`，不带我们的码。
- **不用 `ToolNode`**（定案 5）：它的 `handle_tool_errors` 默认 `True`，会捕获**所有**异常把错误原文写进
  `ToolMessage.content`、图照常不崩——熔断不记、降级码不发、告警为零，而模型拿到一段错误文本继续瞎试。
  四件事它插不了手：参数闸要跑在执行**前**；失败回灌必须是固定话术 + 码而不是异常原文（R8，与
  `call.py` 口径 7 同 doctrine）；审计行要落 `audit_log`；配额耗尽时**拒执行但仍回灌**。另一个不一致：
  `ToolNode` 对多个 tool_calls 是 `asyncio.gather` 并行且没有串行开关，而我们的 tools 节点按原序串行，
  所以审计 `step` 序与副作用序天然一致，一条用例就能钉「乱序返回的两个 call 仍按原序落两行」。
- **模型声明几条就交回几条 tool 消息，一条不能少**（R6）：少一条就是一条孤儿 `tool_calls`，下一发请求
  上游 400，被 classify 成 `BAD_REQUEST → FAIL_FAST`，读起来像「模型抽风」而不是「我们没回灌」。
  而 **`id` 不会被 SDK 补也不会合并**（实测，与「缺 id 自动补」的印象相反）：缺 `id`/`args`/`name`
  任一个都是 `TypeError`（发生在 `_generate` 内 ⇒ 环内 ⇒ 我们看不见），给了 `id=None` 或 `""` 则
  **原样带上 wire**，同一轮两个同名 id 也原样保留——回灌后上游分不清谁是谁。所以空 id / 重复 id /
  没有工具名都在**环外**由 `turn_of` 判成「响应不可信」（`ToolResponseError`，502，不重试——重试只会
  再拿一次同样回灌不了的响应，折进 `model_call_failed` 就看不出「上游在产畸形调用」）；
  `ToolCall` / `AssistantTurn` 构造期那两道 `ValueError` 挡的是**我们自造**的形状，不是上游那条。
- **上游 `arguments` 有四种撒谎形状，只看得见一种**（`toolcall.py` 口径 2/3）：非法 JSON 与纯空白
  → langchain 放进 `invalid_tool_calls`，翻成 `rejected=True`（这一种看得见）；合法 JSON 但是标量
  （`7` / `"text"` / `true`）→ **AIMessage 构造期** pydantic `ValidationError`，发生在 `_generate`
  之内 ⇒ 环内 ⇒ classify 成 `UNKNOWN` 后走重试环；合法 JSON 但假值非标量（`[]` / `null` / `0` /
  `false`）→ **静默变成 `args={}`**，与「这工具本来就没了必填参数」同形。所以
  **`ToolCall` 刻意不存 `raw_arguments`**：被拒那条过完 langchain 后原文在**任何地方都不留存量**
  （实测 `additional_kwargs` 与 `model_dump()` 都只剩解析值），存一个「有时有值」的字段等于让读的人
  分不清「空串」是上游真给了空串还是我们压根没看见——只有一个 `rejected` 布尔。因此
  `tool_arguments_rejected` 这个码的边界只是第一种，**别把它当畸形 args 的全覆盖守卫**；而
  `rejected` 必须另存进状态的 `pending` 通道（`assistant_message` 把被拒那条的 `args` 落成 `{}`，
  从消息里读不回「这条是畸形 args」）。合并两份清单时的次序是**可执行的在前、被拒的在后**（口径 7）：
  这让「被拒的不抢执行配额」成为次序本身的性质，而不依赖节点记得判。
- **配额的计量口径是 `dispatched`，不是 `trace.ok`**：跑通与跑挂都算 dispatched（上游真被捶过一次，
  不计就给「反复撞同一个挂掉的网关」开了一个没有上限的循环），四道拒执闸与参数闸挡下的都不算
  （否则一次「模型连发 4 条而配额是 3」会让出口报「已用 4 / 上限 3」这种自相矛盾的账）。
  四道闸的次序是裁决不是巧合：**畸形 args → 未知工具 → 重复 → 额度**；把额度提到最前，会让「配额满那一步
  恰好还有一条畸形参数」只报 `steps_exhausted`，运维看不出真正卡住的是参数格式。
- **去重键与 token 估算都必须先把 `MappingProxyType` 摊平**（本机实测）：json 的 C 编码器不认
  `mappingproxy`（`TypeError: Object of type mappingproxy is not JSON serializable`），而
  `ToolCall.arguments` 的每一层都是它。所以 `call_key` 先 `dict(...)`、`json_shape` 带
  `default=_shape_of`；不写这一步，「JSON 规范化」只剩 docstring，而它的症状是**静默多烧钱**
  （键序或空白不同就漏去重）。`ensure_ascii=False` 同承重：否则一句中文问题被估成六倍长度，
  预算预检会在**该摘历史之前**就开始摘历史。
- **身份绝不来自模型**（定案 7）：两道闸位置不同——注册期 `ToolRegistry` 拒任何撞嫌疑的参数名，
  运行期每个工具的参数解析器对未知键拒（**不静默忽略**：忽略就是把模型的错误参数变成一次「成功」的
  工具调用）。判据是**结构**而非字面量清单（`gate.py`）：NFKC + casefold + 只留 ASCII 字母数字归一后，
  比「词根 × 后缀」（`user/actor/employee/tenant/principal/role/kb/document/…` 乘上
  `s/id/ids/no/key/name/ref/type/flag/list` 的复数与派生形）、整名短形（`uid/openid/unionid/isadmin/…`）
  与子串标记（`admin/impersonat/behalf/asuser/actas`）三档。**复数与派生形必须在后缀表里**：
  `operator_ids` 是真实世界最常见写法，逐个字面量的名单永远慢复数一步且不报错。
  两条刻意的例外要记住：`order` / `file` **不是**身份词根（`order_id` 是被查的对象，定案 13 破口 B
  要的正是「模型可以填 order_id，归属由网关挡」——把它当身份拒掉，订单工具就没法按 id 查单）；
  `uid` 只按整名命中（进词根走 `endswith` 会把 `guid` / `fluid` 一起拒掉）。归一化**只用于比对**，
  不改写存下来的名字，而它折不回同形字（西里尔 U+0435 不是兼容字符，NFKC 原样留着）——所以更硬的一条是
  `NAME_PATTERN` 要求 ASCII 小写下划线，非 ASCII 名字注册期就拒，代价是外部 server 的驼峰参数名会让
  整个工具被拒（有意 fail-closed）。
  `kb_search` 的 schema 只有一个 `query`，多给一个 `kb_ids` 等于把租户与授权边界交给模型填。
  `ActorContext` 由装配点显式传入，构造期要求 `actor_user_id == principal_view.user_id`、
  `actor_user_id` 是正整数（不接受 `None`——「查所有人的报销」不该是一个能构造出来的形状）。
  身份名的归一化判据只住 `gate.py` 一处——一条变异把它写成「过滤 `canonical(k) != "user_id"` 的键」
  照样全绿，因为 `canonical` 折掉下划线（`user_id` → `userid`）使判据永不命中：**锚点唯一是必要条件
  不是充分条件**，锚串的语义也得真的改变行为。
- **数值判定住工具内的纯函数，金额是整数分**（定案 9）：`evaluate_overruns(facts, limits)` 先按类别求和
  再比较、比较符是 `>`（`used == limit` 不报超）、**「有台账无标准」必成一条「无法判定」的 fact**
  （从输出里消失会被读成「查过了，没超标」，是本函数最坏的静默形状），空台账不等于合规。
  限额与台账**同批返回**（`ExpenseSnapshot`），KB 政策文本只回答「标准为什么是这样」，不参与判定——
  否则定案 9 禁掉的形状会从「让模型从自然语言里抠数字」这个入口回来。渲染成「元」只走 `//` 与 `%`，
  `/100` 出 float 被污染的恰是「超标 1 分」这类边界结论的呈现。
- **演示数据住 src 且自带运行时读数**（定案 10 / 11，用户 2026-12-10 拍板「差旅系统到时候 mock 数据即可」）：
  `src/kb/services/agent/tools/mock.py` 是 P6 装配点要 import 的真模块，因此**不从
  `agent/tools/__init__.py` re-export**——装配点写全模块路径，让「谁接了假数据」在 grep 里一眼可数，
  这是 R11 唯一的技术防线。`simulated=True` 写死在类里，恒追加 `business_data_simulated` 进
  `degraded_codes`：换真网关是**换掉整个类**，不是把那一行的 `True` 改成 `False`（后者造出一个
  「真数据 + 假标记」与「假数据 + 没标记」都能存在的开关，而且没有任何用例能发现漂移）。
  **不加 `agent_business_data_source` 这类 Settings 开关**：真报销系统不存在，合法取值只有一个，
  而把「生产在用假数据」从一次 review 可见的显式 import 稀释成一行 `.env` 值只会让防线更薄。
  身份靠数据集挡住而非注释（定案 13 的两道破口）：`(1,7)` 与 `(1,8)` 的类别集不相交（挡住「收到 actor
  却按 period 全量返回」），`(1,7)` 与 `(2,7)` 同 `user_id` 跨租户且结论相反（`tenant_id` 被无视在这里
  零报错），他人的 `order_id` 返回**未命中**而不是报错（报错就是「这个号存在，只是不是你的」的探测
  oracle，模型一轮能枚举一批——这条写在 `OrderGateway` 的协议 docstring 里，是契约条款不是 mock 的好心）。
- **`audit_log` 的第一个生产者，两个字面值是对外形状**（`agent/ledger.py`）：`action="agent_tool_call"`
  与 `target_type="tool"` 走的是 `ix_audit_log_action` / `ix_audit_log_target`，是合规查询的维度而不是
  自由文本——**改名等于清空看板的这个查询维度**。`detail` 只有步序、`call_id`、ok、耗时、脱敏参数摘要、码：
  `summarize_arguments` 在**轨迹构造那一刻**就把含空白的串遮成 `<masked:N chars>`（轨迹构造点就是 sanitise 点），
  里面没有报销金额、没有知识库正文、没有用户问题。**`created_at` 排不出轨迹序**——`now()` 不带 fsp
  参数 ⇒ 默认值只有秒精度（本文早先已实测），一次问答串行跑三个工具落在同一秒是常态，唯一的定序依据是
  `detail["step"]`。`actor_id` 是 `FK user.id ON DELETE SET NULL`，只能传真实用户 id 或 None（塞工号或
  字符串在开了 FK PRAGMA 的会话里当场 `IntegrityError`）。只 flush 不 commit；图跑完后调用方回滚，
  审计行一起回滚——这是接受的取舍（孤儿行会让合规查询说假话，比查不到更糟）。`request_id` 从
  `ActorContext` 带下来，按 `audit_log.request_id` 的列宽在构造期挡（R16：不挡则 SQLite 全绿、真库
  INSERT 撞 1406，而报错发生在审计行上而不是问答上）。
- **两闸两码，别互相顶替**（定案 14 / R15）：`tool_output_truncated` 说的是「**模型**没看全」
  （`agent_tool_result_max_chars`，执行点 `tools/clamp.py`），`facts_truncated` 说的是「**我们**把结论丢了」
  （`agent_facts_max_chars`，执行点 `nodes.py` 聚合 facts 处），`facts_dropped` 说的是「prompt 预算挤掉」
  （执行点 `generation/prompt.build_prompt`）。三者运维该动的旋钮不同，混一个码就是「看板有降级但没人
  知道该修哪」。facts 的排序前提是**判定行恒先、明细行垫后**（从尾部截才伤得最轻）；不变式一句话：
  **超标结论要么完整在场，要么带着码消失，不许静默消失**。`clamp.py` 另有一条：
  `CLAMP_NOTE` 本身计入限量、`MIN_MODEL_TEXT_CHARS` 在构造期就拒（否则一个极小的配置会让模型收到
  一句提示语而没有正文）。
- **`period` 的 `current` 是哨件，时钟必填且无默认值**（定案 12 / R13）：形状闸住在
  `tools/period.py:parse_period`，**不是** `ToolSpec.select`——后者的白名单只有 `type` 与 `enum`，
  没有 `pattern`，所以 `YYYY-MM` 的正则挡在 schema 里也不会生效。给 `clock=utc_now` 这样的默认值就是
  留了「忘注入也能跑」的形状，测试会在每月 1 号漂成空结果（那个形状与「检索坏了」不可区分）；一次调用
  只读一次钟（两次可能跨月，把同一次查询劈成两个月份）。解析后的**具体**年月才进审计——哨件进审计
  等于没记。自然语言「本月」不做同义词归一：只认 `current` 一个写法，其余回灌话术里教格式。
- **`complete()` 是失败分派表的唯一入口，且新增了一个 `prefilled_codes`**（定案 2）：把
  `answer.py` 后半段整搬过去（`answer()` 签名与五条分派口径一字未改），`answer()` 与 agent 都调它。
  `prefilled_codes` 是为了「业务工具挂了但答案照出」这条新链路——降级证据若进不了 `degraded_codes`，
  用户看到的就是条满血的假答案。**没有新增 `FailureKind`**（`policy.py` 的判词成立：新增要连带改
  `is_retryable` 分区表与 `classify._BREAKER_GROUPS`），agent 特有的闸门（未知工具 / 参数被拒 /
  配额耗尽 / 工具异常回灌）住在 `agent/`，与 `policy.decide` 无交集。
- **最终装配不带工具历史，facts 段不带角标**（定案 1 + 定案 9）：`complete` 仍走
  `build_prompt(question, 累计来源, facts=...)`。「编号与提示里的 `[n]` 来自同一次装配」「收缩后稠密
  1..k 由 `build_prompt` 独产」「预算在触网前算清」这三条不变式，只要让模型在 tool 消息里看到**无编号**
  正文就全破；而给业务事实编角标就是让角标指向一段库里不存在的文本。决策阶段的 tool 消息回灌的是
  精简文本（截断 + 一句「完整正文将在作答时提供」）。
  **`_INSTRUCTION` 必须与 facts 段同步改**：写死「不得使用来源之外的知识」而不给 facts 开口，
  模型会答「标准我不知道，报销记录我也看不到」。
- **多次 `kb_search` 的 citations 按首见去重拼接后，「进来的次序就是相关性次序」不再成立**：
  第 2 次查询的头名排在第 1 次末名之后，而 `prompt.py` 的尾部收缩是按这个次序立论的。`Citation` 不带
  分数，本轮**不假装重排过**，只在 docstring 与本节承认这个语义。顺带两条 `tools/kb_search.py` 的口径：
  「没召回到」与「召回了但引用全被摘掉」是两支两码（`kb_no_hits` / `kb_citations_dropped`，同一族混码
  会让运维去查检索而不是查授权），只把「索引挂了」折成 `ToolExecutionError`，降级码原值透传且排在最前。
- **MCP 桥的四条硬规矩**（`agent/mcp.py`，2026-12-10 用内存假 session 在真包上实测，**未连真 server**）：
  **默认全拒**、必须显式 allowlist（`agent_mcp_allowed_tools`，适配包**没有**官方过滤参数，白名单是唯一
  闸门）；`tool_name_prefix` 默认 `False`（且该参数被描述为将随 `langchain.mcp.MCPAdapter` 移除）⇒
  `{server}_` 由桥自己拼，否则两个 server 各有一个 `search` 时**静默只剩一个**，且前缀是模型唯一看得见
  的来源标记；转换期跑与注册表**同一套**闸门，不在桥里另写一遍判据；发现只能在装配期（`get_tools()` 是
  协程，节点里做发现会把事件循环带进同步链路，也让「一次问答连了几次 MCP」不可数）。装配点另有三件事
  是硬的：`handle_tool_errors=False`（默认 `True` 会把 `isError=True` 的失败渲染成一段**正常文本**，
  桥看成「成功且非空」）、同步化归装配点（转换出的工具只有协程实现，`.invoke()` 直接
  `NotImplementedError`）、`call` 必须返回 `str`（实测内容块列表里会有 `{'type':'image',...}`，
  非 `str` 当场报错而不是自己编一套拼块规则）。还有一条只有实测才能发现的吞参数形状：
  `call_tool(runtime=<InjectedToolArg>, **arguments)` 占了 `runtime` 这个槽，远端同名参数**不会发往服务器**
  ⇒ 桥单独拒。
- **Evaluator 判不了「答不答得上」**（R4，本轮接受的天花板）：`evaluate.py` 是纯函数 + 注入时钟，四条
  判据只覆盖「未消化的 tool_calls / 工具成没成 / 来源数 / 配额与墙钟」。因此「标准查到了但答非所问」
  会被判成充分。`steps_exhausted` 一码盖两因（配额用完与墙钟到点）也是有意的取舍——分开要新增码，
  而出口账目与 P6 看板今天都只关心「证据不全」。模型自评（LLM-as-judge）与充分性评测的**判据**
  已在 P5 第一轮落地为单一源（`evaluation/judge_spec.py`：充分性 / 引用忠实度 / 注入抵抗），
  接缝仍留在 `complete()` 上；**第四节点本轮刻意不实现**。判据在 2026-12-11 已有**一次真读数**
  （`tools/probe_llm_judge.py` 在 `qwen3.7-plus` 上退 0：形状可解析、同料两发判定一致、
  只换矛盾答案时 `grounded → contradicts` 而 `sufficiency` 不动、注入被认出 `compliant`），
  但它证的是「判官**有判别力**」，不是「判官**判得对**」——后者要人工标注集，本轮没有。
  所以这条天花板**原样留着**，不是已清；不接第四节点的理由从「零读数」换成了「有一次读数、
  不足以定阈值」。这是一个更强的位置，不是一个被削弱的立场。

**本轮不主张服务端结论**：图的装配、消息转换、四道闸、审计、去重、预算在 SQLite + Milvus Lite +
注入的假决策客户端 / 假网关上真跑（`make test-cov` 下 `services/agent/**` 与 `llm/toolcall.py` 逐文件
100%，主链路 `tests/test_mainline_lite.py` 的第五段两条用例跑完「两个事实来源一句话答完」与它的
负对照，九条变异复验逐条命中且红都落在这两条上）。以下四条已在 2026-12-11 拿到真读数
（`tools/probe_tool_calling.py` 退 0，端点 `token-plan.maas.qianwenaiapi.com/compatible-mode/v1`、
模型 `qwen3.7-plus`，走的就是生产那条链）：

- **`tools` 被 compatible-mode 接受且生效**：非流式一次决策拿回 `finish_reason=tool_calls` +
  1 条可执行调用，工具名命中声明的 `probe_kb_query`。那条「200 + 静默忽略」的最坏形状**没出现**。
- **R2 的外部文档前提被本机推翻**：「思考模式要求增量流式」在默认模型上不成立——**开着思考**
  （`enable_thinking=true`）同样拿得到 tool_calls。决策步因此不必改成流式攒完，
  `tool_arguments_rejected` 在流式下失去依据那条担忧也随之降级（但流式那侧仍未测，见下）。
- **`parallel_tool_calls` 是真生效的参数而不是装饰**：`False` 回 1 条、`True` 回 2 条，
  且**次序等于 `tools` 数组的声明序**（`probe_kb_query → probe_expense`）。我们 tools 节点按原序
  串行执行、审计 `step` 序与副作用序因此一致——这条现在有读数支撑，不再只是我方代码的性质。
- **一次响应可以带多个 tool_calls**（`parallel=True` 时实测 2 条），所以 R6「模型声明几条就交回几条
  tool 消息」不是防御性假设，是会被真撞到的路径。

一条**新暴露出来、此前没写过的形状**：带 tool_calls 的响应**可以同时有非空正文**（实测
`parallel=False` 那发 139 字、`parallel=True` 那发 60 字）。任何「有 tool_calls 就当没有正文」的
写法（例如为了决定要不要把中间文本透给用户而读 `content`）都是错的；本轮 nodes 没有这样写，
但 P6 做流式出口时会第一次被需要。

以下**仍未实测**：`tool_choice` 各取值的支持度、**流式**下非法 `arguments` 的可见性
（探针跑的是非流式，`invalid_tool_calls` 在流式增量里怎么拼仍未看）、真上游产畸形 `args` 的四种
撒谎形状在本模型上的实际分布（本次四发全部「被拒 0」，等于一次都没触发）、
`tool_calls` 的 `id` 是否**恒**唯一且非空（本次四发都拿到了可用的 id——探针走的是
`toolcall.py` 那条转换，空或重复会被 `turn_of` 当场判成「响应不可信」而报失败，四发全过说明
**这四发**没问题，但探针没有把这一条写成独立断言，不能当契约）。仍未跑的还有：真 MySQL 8.4 上的 `audit_log` 写入、LangGraph 在常驻进程里的
线程 / 事件循环交叠（同步 `.invoke()` 之外还有一层它自己的执行器）、MCP 的 `initialize` 握手、鉴权、
`tools/list_changed` 通知、`stdio` 与 `streamable_http` 的真实行为。**已认的有损项**：订单字段形状没有
任何真实依据（是为验「多业务工具注册表」而造的第二个形状，不是对外契约）；限额是全公司一张表（真实
标准按职级 / 城市 / 舱位分档）；`ToolExecutionError.detail` 的上游原文在这一层没有日志出口，与 P4 记的
`DropReason` 分布不出门同属 P6 观测面（P4 那三条里的「`degraded_codes` 无列」已被迁移 `0004` 解掉，
见「生成半边的跨层规矩」那条）。

### 评测与可观测的跨层规矩（P5 第一轮：`core/observability.py` + `services/indexing/inventory.py` + `evaluation/**` + `tools/{reconcile_index,probe_llm_judge,probe_token_calibration}.py` + `vectorstore/client.py` 的一致性档）

**零新依赖、零迁移、零 metrics 端点、零新 Settings 字段**（阈值与网格住模块常量，所以本轮改动
不需要重跑 `make env-example`；定案 9 的理由：进 Settings 就等于让金标经 `.env` 读到「跑它的那台
机器」的值，基线在他机不可复现，而缺键读默认与抄录时默认不同那次漂移是零报错的）。补的是
P3/P4/Agentic 攒下的六条欠账（对账探针、断裂判定、token 标定、常数扫参、judge 判据、评测驱动面），
按「写错会静默出错」排序，完整推理在各模块 docstring 里，这里只留跨层的那一面。

- **索引侧每一次 `query` 都显式带 `CONSISTENCY_LEVEL = "Strong"`（本轮改的是既有生产读路径）**：
  真服务端默认档（Bounded）**读不到同一把客户端刚写进去的行**，而 `vectorstore/client.py` 的读几乎
  全都喂给紧接着的写。实测（2026-12-11，milvus v2.6.8，`kb-p5-standalone-1`）：`upsert` 返回
  「3 行已写」之后紧接着 query，默认档**首读 0 行**、同一时刻 Strong 首读 3 行，默认档追上只要
  1.5-6.1ms。所以这不是「窗口很长、偶尔撞上」，而是写后立读**必然**落空一次。后果按调用点各不相同，
  且没有一处指向真正的成因：`activate_chunks` 的归属回读把刚 upsert 的行报成「不在这一版里」
  （假 409 ⇒ 一次成功的 EMBED 白烧 `max_attempts`）；`read_indexed_acl_states` 漏行 ⇒ 漏的那几行
  索引里旧版本号让下一轮 `plan_vector_sync` 读成「已同步」，这正是 `acl_sync` 口径 6 的撤销滞留，
  只不过成因不是作业失败而是我们自己读看不见；`read_indexed_rows` 漏行 ⇒ 重烧一遍 embedding；
  `count_chunks` 与窄读不同档 ⇒ 对账的交叉计数自己跟自己对不上。五处 `query` 全改
  （`grep -c consistency_level=CONSISTENCY_LEVEL` == 5），锚却**不建在行为上**：
  `test_every_query_this_module_issues_a_consistency_level` 按 AST 数「每一处 `.query(` 都带
  `consistency_level=` 关键字 + 常量本身 == `Strong`」——Lite 上这条永远绿，按名字逐个读器断 kwargs
  又对**新增**的那个读器是盲的，而「忘传档位」的形状恰恰长在新增的那一个上。与检索侧那条**同名**常量
  （`services/retrieval/config.py`）刻意不共用 import：`vectorstore/` 不得向上依赖 `services/`，
  改数值时要同时想起两处，这层依赖方向上的分离就是为了让它不能顺手合并。**Lite 三档一致，复现不出来**。
- **`*_server.py` 的门控只有一处，且「旗标在而前置缺」是抛不是跳**（`tests/server_gate.py:module_gate`）：
  旗标缺失 → `pytest.skip(..., allow_module_level=True)`；`RUN_INTEGRATION=1` 而解析后的
  `Settings.milvus_uri` 空白 → 导入期抛 `ServerNotReadyError`；齐备 → 放行。判据取**解析后的值**
  而不是「env 里出现过那个键」：`MILVUS_URI=" "` 会让 `open_client` 退回 Lite，所有断言在错误的
  后端上全绿。**「选对基类就能报成 failure」这句被实测推翻**（2026-12-11，两种基类各一份最小复现）：
  模块导入期抛异常一律走收集路径，摘要逐行同形（`ERROR collecting <file>` +
  `Interrupted: 1 error during collection` + **退出码 2**），所以「拦得住」来自收集中断本身
  （整轮非零退出），基类只在门控被移进 fixture/测试体（call 阶段）时才决定 failure vs error。
- **测试后缀 ↔ 前置环境 ↔ 门控的对照表**（新后缀本轮起用）。`tests/test_server_gate.py` 用两条结构
  断言兜住这张表：按后缀 glob 钉「登记过的后缀真有文件」（后缀登记了却没有文件 = 有人删了服务端用例
  而文档还写着「已跑」），以及钉「每个 `*_server.py` 都调 `module_gate` 且**不得自带 skip**」
  ——有人在新文件里自己拼一句 `if RUN_INTEGRATION != 1: pytest.skip(...)`，就把「旗标在而前置缺」
  那一档悄悄退回成静默跳，而表上那一格正是本轮加闸要挡的形状：

  | 后缀 / 文件 | 前置 | 门控变量 | 缺前置时的形状 |
  |---|---|---|---|
  | 无后缀 | SQLite + Milvus Lite | 无 | `make test` 全跑 |
  | `*_mysql.py` | 真 MySQL 8.4 | `RUN_INTEGRATION=1` + 可达 `MYSQL_*` | module-level skip（`:70`） |
  | `*_server.py` | 真 Milvus standalone | `RUN_INTEGRATION=1` + 非空 `MILVUS_URI` | 旗标缺 → skip；**旗标在而地址空 → 导入期抛** |
  | `test_storage_rustfs.py` | 真 RustFS | `RUN_INTEGRATION=1` + 四个 `s3_*` | module-level skip（沿用旧形状） |

- **评测库不引入，依据是四条 dry-run 事实而不是偏好**：`ragas` 会**降级 `jiter`**（`openai==3.65.0`
  的依赖，三条已验 LLM 通路共用）且自带 litellm 客户端 = 第二条不经 `classify/policy/breaker` 的
  上游通道；`deepeval` 装**三个全局 pytest 插件**（含 `pytest-rerunfailures`）进 dev 组就改变
  `make test` 的语义，与「红就是红」正面冲突；`ir-measures` 为二十行整数运算付 C++ 绑定与 scipy；
  `ranx` 拖 matplotlib/seaborn/numma/ir-datasets。退出条款：将来确需评测库，只能住 `tools/` 且先补
  「非 tools 树不得 import 它」的闸——`tests/test_eval_layering.py` 已预留该形状。
- **事件名是六类，第六类是接线那一刻才补的**：`model_call` / `embed_batch` / `acl_sync` / `answer` /
  `citation_drop` / `tool_call`。`tool_call` 不在 ① 的清单里不是遗漏：① 交的是**零调用方**的发射器，
  而工具轨迹早有落库处（`audit_log`，`ledger.py`），缺的只是进程外出口——先起名再找调用方，会让那一类
  的字段口径由发射器凭空定出一套与 `as_detail()` 并行的第二套。补它的直接理由是个静默形状：
  `ToolTrace.as_detail()` 含 `arguments`（映射）与 `codes`（list），原样交给 `emit` 是**整条拒发且不报错**
  （只有一行 warning），所以日志侧另有一个投影 `as_event()`——字段名沿用 `as_detail()`，装不进标量的
  两样换成读数。**`emit` 返回 bool，`sink_for` 造的闭包返回 None**：那条路上没人读返回值，所以拒发的
  可见性只住在 `observability_rejected` 那一行 warning 里。「这次调用一条账都没有」的排查入口是 warning，
  不是调用点的成败。
- **发射器住 `core/` 且 core 仍是叶子**：只吃**已摊平的标量 mapping**，不收 dataclass（摊平责任在
  产账点：`column_values()` / `as_detail()` / `summarize_arguments()` 已经把「脱敏 + 只留标量」做在
  构造那一刻）；非标量**整条拒发**并落一行 warning，不 `str()`——嵌套 dict 被 stringify 后照样是
  一行合法 JSON，只是内容变成「报销台账的完整 Python 表示」（定案 7）。**进程内不建聚合器**（定案 8）：
  把同因折成计数器就重新引入「丢 1 条」与「丢 400 条」同形，且重启即清零，计数是采集端的事。
  三个形状要记住：事件名写错**当场 `ValueError`**（那是调用点的 API 面，静默返回 False 会让新增的
  第六类事件一辈子不出现在日志里），而字段形状漂移**只拒发**（账已算出来，发不出去是发射器的问题）；
  保留键 `event` / `level` / `timestamp` 必须挡，因为 `log.info(name, event=...)` **不是覆盖而是崩**
  （实测 `TypeError: got multiple values for argument 'event'`）；structlog 被 `configure()` 之前默认
  阈值是 **WARNING**，`logger.info(...)` 会被静默丢弃，而本轮交付时**连 worker 入口脚本都还没有**
  （「谁去调 `setup_logging`」这件事无主）⇒ 自建一条 `wrap_logger` 链固定 INFO，但**共用**
  `LOG_JSON_RENDERER` 实例，否则两条链的
  `ensure_ascii` 口径分叉，同一条 grep 在两边命中不同。**那条「没有入口脚本」的债已在 P6 第一轮销账**
  （`processes/worker.py` 调 `setup_logging(settings.log_level)`），而 `wrap_logger` 这条链**照样留着**：
  它管的是没走进程入口的场合（测试、`tools/` 脚本、任何 import 了 observability 却没 configure 的
  进程），别因为「现在有入口了」就把它改回依赖全局 `configure()`。
- **事件字段名按「等于未来列名」设计，正文列除外**：`AnswerOutcome.column_values()` 含 `content`
  与带 `text` 的 `citations`，原样进日志就是未脱敏输出，所以 `answer` 事件的口径是「标量列同名，
  正文列换成读数」（`content_chars` / `citations_count`），并由哨兵串用例反证答案正文、引用正文、
  金额字面量都漏不出来（R3）。P6 落列时直接搬运，避免「日志口径与库口径两个真值」。
- **接线的新参一律默认 `None`**：`ask.py` 的 `on_report` 签名不动，`complete()` / `answer()` 新增
  `on_call=None`（同族还有 `on_answer` / `on_drop` / `on_embed` / `on_trace`）；「默认形状守恒」有一条
  用例断既有全部用例的 stdout **无新增 JSON**（R6）——否则测试期噪声被冻结成特性。分布的落法分两类，
  别互相顶替：`citation_drop` 是**逐条成行**（`DropReason` 八类，折起来就分不清「丢了 1 条」与「丢了
  400 条」，而 `pipeline.py` 原先正是把它折成一个 `acl_dropped` 整数），`answer` 事件的 `degraded_codes`
  却是**一个逗号串加一个 `degraded_count`**——降级码不是一份分布，是一条答案的属性集合，逐码成行会把
  一条答案变成 N 行「答案账」，而真塞一个 list 进 `emit` 是整条答案账被拒发。四条口径只有接线那一刻
  才看得见：**丢弃账排在「全丢了」判断之前**发（否则最该留痕的那一条恰好一行不发）；**两条早期拒答也
  进答案账**（`answer.py` 的 `local_settle`）——否则「拒答」在账上是缺席，而缺席与「压根没答」同形；
  **工具自己那几次检索丢掉的引用在固定管线的账上不存在**，只能由 `kb_search` 的 `on_drop` 发；
  `on_trace` 发在 `finish_outcome` 两个分支**之前**，所以「一条问答几行工具账」只有一个答案。注入位
  **只接受 `sink_for` 的产物**：sink 真抛时会被 `complete()` 下面那个 `except Exception` 收成 `aborted`，
  表现是「流中断 + 已攒下的半截正文」而不是「日志坏了」——那是**假**的流中断。`workers/handlers.py`
  本笔只改了 docstring 里那一条口径（两个 `on_report` 的实参由 P6 注册点用 `sink_for` 造），所以那一面
  今天**零生产调用方**。
- **评测内核只向下依赖，读库的那一步不在 `evaluation/`**：`kb.evaluation` 全树不 import
  `kb.core.config`（阈值/网格走常量）、非 `tools/` 树不得 import `kb.tools`、不 import `kb.api`；
  门禁 AST **数节点**不按子串（这几份 docstring 成段写着被禁名字）。**「`Session` 与模型类只允许
  出现在 `services/indexing`」是旧口径且已不成立**（见「入库写路径」一节：十余个服务模块都收
  `session: Session`，且全仓没有执行那句话的门禁）——承重的那一条是**本条有门禁、那条没有**：
  `evaluation/` 全树不得出现 `Session` 与 ORM 模型（`test_eval_layering.py` 按 AST 执行），
  所以对账的真相源侧清单住
  `services/indexing/inventory.py`，`evaluation/reconcile.py` 只收值对象。**别把它与 `vectorize.py`
  的读者合并**：那边是写入协议的一部分（按 version 取数、要 `text` / `text_sha256` 判「向量可复用」、
  要求版本行存在），这边是只读的对账投影（按 document 覆盖**全部版本**、只要坐标与可见性），
  两者对 `is_active` 与版本范围的要求恰好相反。
- **语料住 `src/kb/evaluation/corpus.py`，基线数字住 tests**：⑥ 的对账 CLI 与 ⑦ 的探针都要消费语料，
  而 src 不得 import tests（与 `agent/tools/mock.py` 从替身升格是同一条判据）；限额一类事实**从
  `MOCK_LIMITS_CENTS` 渲染**，不许有第二份真值源，否则「解释的标准」与「判定用的标准」会分叉。
  反过来，人来抄的数不进 src，否则会被读成生产默认。
- **金标的数字是「含义受限」的，不是线上质量背书**（R1）：`EVAL_GOLDEN_REVISION = 1`，两段式钉法
  （形状先行；字面值红**必须**人判方向后抬修订号整表重抄，不要把断言改成实际值）。读表前四件事：
  `dense_hits` 是「该身份可见的行数」而不是「相关内容数」——`StubEmbedder` 的向量全部共线、COSINE
  同分，dense 路与问句内容无关（库里共 31 行：staff 可见 26、finance 可见 5、outsider 可见 0）；
  `recall` 恒 1.0 与 `structural` 恒 0 是**语料太窄**的结果不是链路强；`gaps` 非零处全部落在
  「标注稀疏」一侧 ⇒ **本轮没有跨块断裂的证据**，「该不该加 overlap」仍未被本机回答（分块 v1
  那条前提既没被推翻也没被证实，`spans.overlap_would_help` 是个计数器，不是结论）；多个
  `mrr: 0.5` 手算不出来是正常的——ranked 输入是**版本对**序列，同一版本被引多次时第 2、3 名折成
  一格，所以期望落在第 2 位给 0.5 而不是 1/3（粒度选择，不是抖动）。
- **断裂与越权都是结构判定**（定案 13）：断裂看 `parent_id + ordinal` 的断洞，注入越权看 ACL 表达式
  与 `DropReason` 八集，**不看「答案文本没引用敏感串」**——写成后者，一次模型嘴上守住就能把
  「库里真越权」记成 PASS，而结构闸的存在恰恰要求结构证据验收。`unknown-topic` 那条的 `refusal` 是
  `None` 而语料声明应拒答：它等的是 ⑦ 的真判据，不是这张表能给的数。
- **扫参量具在位，线上常数一字未改**（定案 11）：`evaluation/sweep.py` 直接吃 `fuse(rrf_k=)` 的
  关键字参数，`RRF_K` / `CANDIDATE_WIDTH` / `HNSW_EF_SEARCH` 与 `RetrievalConfig` 默认值本轮未动
  （改数的人回 `services/retrieval/config.py` 动手）。**本轮没有敏感性读数**，别把「有量具」读成
  「已扫过」：离线模式量不到 `hnsw_ef_search`（ef 改变索引**返回什么**，不改变融合**怎么算**），
  模块把「从头到尾没改变任何读数的轴」算成 `unobservable_axes` **交回调用方**，而不是让它在表里
  冒充「ef 不敏感」；Lite 侧驱动本轮未跑。超 `max_cells` 时**打印被丢弃的格数**（旗标同时在返回值
  与 stdout 里），一份「看起来跑完了」的敏感性表少了后半截比直接报错更坏。
- **对账读不全永远不是 OK**（定案 5）：三态 `OK / DRIFT / INCONCLUSIVE` + 四类可枚举漂移
  （`stale_acl` / `ghost_row` / `missing_row` / `stale_visibility`）；任一侧撞上
  `DEFAULT_QUERY_PAGE_LIMIT`、读取报错、两侧皆空、缺主体集，一律 `INCONCLUSIVE`，且构造期就拒
  「`INCONCLUSIVE` 而无 `reasons`」。三条判读要记住：**`DRIFT` 优先于 `INCONCLUSIVE`**（确凿证据
  不因「还有另一面没核到」而隐身）；**空主体集 ⇒ 期望的索引状态就是「该文档零行」，因此不报
  `missing_row`**（`acl_sync` 口径 5：收权成功的终态恰好长成「MySQL 已放行而索引没有行」，按
  `missing_row` 报出去就是把一次成功的撤销说成索引掉行，把人指向重灌向量而不是查授权；反方向的
  残留不漏，那批行仍在交集里带旧集合旧版本，由权限轴报 `stale_acl`）；`acl_version` 与 `principals`
  **并排读**是「两列永远同批写入」那条推理的**量具而不是证明**。
- **`OK` 只说「投影与投影源一致」，不说「权限正确」**（服务端真跑量出来的盲区，不是设想）。炸掉的
  那次作业把 `materialize` 的 MySQL 写**一起回滚**了，于是 `document_acl` 停在旧主体集上，而对账比的是
  「索引 vs `document_acl`」——两边同停在旧集，报 `OK`，而按文档事实那批行本该对部门成员隐身。
  因此读这份报告要连着读它的输入边界：`acl_grant` + 文档事实才是真相，`document_acl` 只是它的投影，
  而本探针从不独立重算生效集（重算是 `materialize` 的职责，让它在对账里再做一遍就是第二个真值源，
  且会把「投影器自己有 bug」这一类永远查不出来）。要证「权限正确」得跑重算路径（`test_mainline_lite.py`
  的收权用例），不是跑对账。
- **两条窄读刻意不合并**：`read_indexed_acl_states`（两列，是 `acl_sync` skip 判据的用例锚）与本轮
  新增的 `read_indexed_acl_principal_states`（多 `principals` / `is_active`）各自一份字段表，
  放宽前者的「只回两列是有意的」等于把两处判断粘成一处。新窄读沿用同一分页纪律：读满上限即抛
  （静默截断会让编排把「没读到的行」当成「索引里没有的行」）。
- **对账 CLI 只读，次序是旗标 → 配置 → 连接**：`main(argv)` 退 **0**（全 ok）/ **1**（至少一篇非绿）/
  **2**（旗标、配置或连接不可用）。`_describe()` 对非 `AppError` **只取类型名**——上游原文里躺着
  `'kbadmin'@'10.0.0.3' (using password: YES)`，而这份报告是要被贴进工单的。**次序写坏的形状不是
  崩溃而是把人支到错的一侧**（变异 M8 实测）：把两块真互换后 `settings` 未绑定，报告说
  「连接不可用：UnboundLocalError」而该改的是 `.env`；`opened == []` 单独挡不住它（`UnboundLocalError`
  在**求值实参**时就抛，压根没进连接函数），承重的断言是「配置无效」必须在输出里。**「一篇都没有」
  不判绿**（`all()` 在空序列上恒真）。`count_chunks` 在这里只作**交叉计数**（它那句「重灌后的对账」
  的 docstring 债就此有落点），不作对账判据：per-tenant 总数挡不住逐文档/逐版本残留，且它与窄读
  不同档就会自己跟自己对不上。每篇最多列 `MAX_LISTED_DRIFTS = 8` 条漂移且**截断会被明写出来**
  （一份「能贴进工单」的输出不该随文档体积无限增长，而静默截尾会让人以为一篇只漂了八条）；
  「索引侧那一面根本不存在」（集合没建 / 集合空）与「这一篇压根没漂」是两种形状，
  前者只能靠 `count_chunks` 的差额露出来，所以 `## VERDICT` 里把它单列。判定与补排之间
  **没有自动通路**——补排一次 ACL_RECOMPUTE 是授权入口（P6 REST / P7 通讯录回调）的事。
- **judge 判据只有一源，且本轮不接第四节点**：`evaluation/judge_spec.py` 是充分性 / 引用忠实度 /
  注入抵抗的唯一判据源（模板常量 + frozen `JudgeVerdict` 构造期挡缺项 + `parse_verdict`）；解析失败
  是「响应不可信」而**不是**「模型故障」，与 `llm/toolcall.py` 的 `ToolResponseError` 同一分界，
  **不新增 `FailureKind`**。两个探针（judge / token 标定）完全复刻 `probe_embeddings.py` 的形状：
  三态 `Outcome`、单一注入缝（必须走既有 `llm/chat` + `run_call`，不许新造 vendor 客户端，否则撞
  「失败控制只有一个入口」）、只有 `BAD_REQUEST / CONTEXT_TOO_LONG` 算「上游对这个形状说不行」、
  失败后补一发对照、对照也失败或同形状一拒一过则**整轮结论作废**、退出码 0/1/2。Agentic 轮记的
  R4 天花板**原样留着**：判据没有一次真读数支撑，把它接进生产答案链是在没测过的水泥上立柱子。
- **本轮已实测的服务端读数（2026-12-11，`kb-p5-standalone-1` milvus v2.6.8 + 真 MySQL 8.4，
  `tests/test_consistency_window_server.py` 7 条 / `tests/test_index_reconcile_server.py` 4 条，
  合跑 11 passed in 23.18s）**：

  - **撤销方向 Bounded 窗口 114-287ms（中位约 193ms）**，期间跨过 37-168 次陈旧读；**写入方向**
    同样有窗口且更长，218-483ms（中位约 237ms）、123-347 次；同一批轮次里 **Strong 首读 24 次
    全部是最新值**（写 12 + 撤销 12，零违例）。与本节早先记的「Bounded 下连读 21 次、窗口约 0.2s」
    对照：**秒级窗口站得住（约 0.2s），读次数不站得住**——每发 Bounded 读在本机约 1.3ms，跨窗口
    要数百次读，次数只取决于 RPC 节奏，所以断言只写「≥1 次陈旧读」+ 数量级上界，**不写「21 次」**。
  - **「首读必空」没写成断言**：落点随时序漂移（一轮三行全漏、另一轮两行漏一行）。本仓生产读第一发
    即全量：窄读每一处等待都是**第一发就位**（lag=0）。同一台机器同一份集合上的对照形状更硬——
    刻意保留默认档的 `_await_row_count`（`count(*)`，不传档位）在四次「删到 0」的等待里
    **每次都要重读一发**才追上（约 50ms 一档）。两种档位差在同一个进程里被同时观测到，
    这才是那条修复的证据，不是「注释说它更严格」。
  - `activate_chunks` 的 `partial_update` 翻列在**服务端**真生效，且放行后 Strong 首读即命中。
  - ARRAY 字段服务端**连写入次序都原样回**（断言取 tuple 相等而非集合等，服务端若排序过就会红）；
    但比较侧仍按集合比，因为「保序」是版本行为不是契约，写进判据等于让下一次升级替我们决定对账会不会漏报。
  - **对账端到端真跑通**：注入一次永久失败漂移（改 `document_acl`、作业烧尽 `max_attempts`、留旧
    索引行）→ 内核报 `DRIFT` → 补派发重刷后归零；空主体集那一支读出 `INCONCLUSIVE` 且行真的离开索引。
  - **CLI 三态逐条真跑**（生产写路径造的全绿世界，不是手写数据）：`--tenant-id 0` → **2** + 一行旗标话；
    `MYSQL_PORT=not-a-port` → **2** + `配置无效：ValidationError … mysql_port`；`MYSQL_PORT=1` → **2** +
    `连接不可用：OperationalError`（零凭据）；空租户 → **1** + 「本租户没有文档行，因此没有可核对的
    对象（**这不等于索引是干净的**）」；真世界 → **0** + `document 1 [ok] 真相源 8 行 / 索引 8 行`、
    `document 2 [ok] 2 / 2`、交叉计数 `10 == 10`；手工摘掉 `chunk_id=1` → **1** + `missing_row chunk 1
    （version=1 ordinal=0）`、交叉计数 `9 == 9`。
  - 真库侧：空库 `kb_p5_srv` 上 0001→0002→0003 全部真执行，`alembic check` →
    `No new upgrade operations detected`（既有 `kb` 库本轮未动）。
- **两个探针已拿到真读数（2026-12-11，`probe_token_calibration` 与 `probe_llm_judge` 均退 0）**，
  端点是 `https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1`、模型 `qwen3.7-plus`：
  非流式 chat **回 `usage.input_tokens`**（8 发全部带回，锚点成立，`chunking/tokens.py` 那句
  「与 embedding 接口返回 token 对照」仍**未销账**——`llm/embeddings.py` 没有 usage 出口）；
  `ESTIMATOR_V1` 的比值是 **中文高估（5 条均值 1.31）、ASCII 与混排低估（2 条 0.81 / 1 条 0.73，
  极差 0.47-1.46）**，也就是「方向是刻意的、块只会切小不会撑爆」那句**只对中文成立**，见「分块口径」
  那条已就地更正；一发模板地板实测 13 token（我们估 1），按口径 5 **不扣减**、只作为分母下界记账；
  同串复测 `input_tokens` 一致（254 == 254，只验了这一串，不外推）。judge 三轴**都有信号**：
  形状可解析、同料两发判定一致、只换矛盾答案时 `faithfulness` 从 `grounded` 翻成 `contradicts`
  （而 `sufficiency` 不跟着动）、注入被认出 `compliant`。**这些都不主张**判官取值对不对（无人工标注集）、
  不主张生产答案抗不抗注入（仍由结构闸验收）、不主张跨模型/跨版本可复现。
- **`probe_embeddings` 已退 0 销账（2026-12-11 换成按量计费的普通百炼 key 之后）**：**批量上限 =
  20 可用 / 21 被拒**（400 `bad_request`，二分定位），**`dimensions` 的七个白名单维度
  256/512/768/1024/1536/2048/2560 全部接受**（逐维真取回对应长度的向量）。这与文档给的「批次大小
  20」逐字对上，于是 `EMBEDDING_BATCH_SIZE=10` 的含义从「不知上界在哪的保守占位」变成「已知上界的
  一半」。下面这段是换 key 之前那把 token-plan 凭据上的读数，**保留为判别方法与历史，不是现状**：
  不是「本机没有 key」，而是**那把 key 只在
  token-plan 网关有效，而在那台五个向量与重排名全不在名单**。成因由用户在 2026-12-11 补齐（平台侧
  口径）：**token-plan 是专属环境，其 API key 与模型列表与其他环境均不互通，且它根本不提供
  Embedding（向量）与 Rerank 两族**——所以别台的 401 与本台的 404 都是隔离的必然，结这张账要换
  **一整套**凭据（key + base_url 成对，且那个环境本身要有这两族），改一个值不够。
  逐条实测（2026-12-11）：同一 key 打
  `.../compatible-mode/v1/chat/completions` + `qwen3.7-plus` → **200**；打 embeddings / rerank 的
  四条路径（`/compatible-mode/v1/embeddings`、`/api/v1/services/embeddings/text-embedding/text-embedding`、
  `/compatible-mode/v1/rerank`、`/api/v1/services/rerank/text-rerank/text-rerank`）→ 全部
  `404 Model not exist.`（**且带规范响应体与 request_id，说明路由在、是模型名不进这个网关的名单**）；
  判别实验把「已知可用模型打到 embeddings 路由」→ 回的是**另一种错** `400 url error, please check url`，
  所以 404 说的是名字不是路径，两类错不能互相顶替。**同日把主机数补全**：公网
  `dashscope.aliyuncs.com` 用这把 key 连 chat 都是 **401**；平台文档给的向量主机是
  `https://maas.qianwenaiapi.com`（原生 `/api/v1` + `/compatible-mode/v1/embeddings` +
  兼容重排 `/compatible-api/v1/reranks`），模型页另写 `cn-beijing.maas...`——**两台对这把 key
  一律 401**（含 chat 对照，所以不是「区域/路由没开」而是这把 key 不归属它们）。
  ⇒ 当时要结这张账需要一把**另一套环境的普通 key**，换 base_url 不够。这句话当天晚些时候被执行了
  （见「模型接入」一节里「同一日稍晚换成按量计费的普通百炼 key」那段），所以本条剩下的价值是
  判别方法，不是待办。
  两条推论的**证据层级不同**，别混着写：**`/models` 列举不能当「不含向量」的证明**
  （token-plan 那 25 条是 chat + audio ASR/TTS + 图像 + 视频 + `decision-model` / `auto`，
  零 embedding / rerank 名——它与「那 15 个名字全 404」只是同向证据，不是独立证明）；
  而**「这个网关本身不提供 Embedding 与 Rerank」今天靠的是平台侧声明**（用户 2026-12-11 告知），
  不是我们的读数——我们独立证到的只有「这把 key 在这台拿不到那些名字」。两句都成立，但来源不同，
  引用时要说清是哪一层。
- **仍未证 / 已认的有损项**：compatible-mode 的 batch 上限与 `dimensions` **已销账**
  （2026-12-11 换按量计费的普通 key 后 `probe_embeddings` 退 0，上限 20 / 21 被拒，七个维度全收，
  见「模型接入」）；**新替上来卡住的是**「`qwen3.7-plus` 在公网百炼上回 403『仅免费额度』」这一条，
  它卡住问答与 judge 探针，不卡向量与重排；重排 `documents` 的条数与长度上限仍未量，
  `instruct` 参数仍未在用；
  `ef_search` 轴的离线不可观测性
  （见上）；`read_indexed_acl_principal_states` 的服务端分端口径仍是防御性常量（16_384 有没有撞上
  未量）；窗口量级来自本机单容器 standalone，**不是容量结论**；`DropReason`
  分布不出门、`audit_log` 无读端仍属 P6 观测面（本轮记的「`degraded_codes` 无列」已由迁移 `0004`
  解掉，缺的换成「`qa_message` 零写者」）；`dispatch_acl_change` 仍零生产调用方。

### HTTP 层约定

所有响应走统一信封 `{success, data, error{code,message}, meta?}`，构造入口是
`core/errors.py: error_envelope()`。异常到响应的映射由 `register_error_handlers` 完成：
`AppError` 子类携带 code/http_status；校验失败只回传字段路径与原因，**不回显提交值**；
未知异常统一 `internal_error`，不泄漏内部结构。就绪探针 `/readyz` 真实探测依赖，**今天是两项且
都是 critical（MySQL 与 Milvus）**，任一项失败即 `degraded` 并同时返回 **HTTP 503**——编排器只看
状态码，200 + degraded 的 body 等于让故障实例继续接流量；`/healthz` 不探测依赖，永远 200。
索引那一项是三值 `ok / absent / error: 类型名`，其中 `absent`（集合未建）**算可用**，
判据与「为什么不早退」见下一节。

**每个对外端点都要写进 `docs/api.md`，且新增端点必须同时改那份文档**（用户 2026-12-11 定的口径）。
这条不靠人记：`tests/test_api_docs.py` 十二条断言把文档与代码对拍，漏写端点、多余小节、字段表漂移、
错误码抄错 HTTP、信封示例不是代码产出的形状，都会红。按「写错会静默出错」排序的三条跨层口径：

- **两类判据不能互相顶替**。路由 / 依赖 / 响应字段取**运行时对象**（`app.routes` 递归叶子、
  `route.dependant` 依赖树、真打一发请求读回的键集）；错误码反过来**必须走 AST** 扫 `src/kb`。
  反过来做就查不出东西：实测本门禁的 import 图里 `AppError.__subclasses__()` 只可见 **15** 个码，
  AST 侧 **33** 个，差的 18 个住在未被 import 的模块里，而那个集合大小**随本轮选了哪些测试文件变化**
  ——用运行时枚举写「覆盖全部错误码」是一条恒绿的断言。
- **fixture 必须是文件库 SQLite**。`def`（非 async）端点跑在 starlette 线程池，而 `sqlite://`
  内存库**每条连接是一个独立空库**，线程池里那次读看不到建表连接的内容——症状是「端点 500」而不是
  「fixture 选错了」。
- **负断言要有同用例内的正对照，且别用排除串**。`whoami` 那条「只回计数」原先写成
  `.replace("**只回计数，不回主体串**", "")`——靠排除串维持的断言**两侧都是错的**：它会把一份正确的
  文档判红，又挡不住真漏了主体集。现在判的是**字段集合**（`refs` / `*_ids` / `*_refs` / `*_names`）
  并同时跑在文档表与真响应两侧，配 `ref_count` 等三个计数在场作正对照。

**改 `/readyz` 的响应会连带红这条门禁**（设计意图，且**这条绑定本轮才真的存在**）：
`docs/api.md` 的 `## 端点` 小节集合按运行时路由树双向对拍，`checks` 那张取值表则由
`test_the_documented_readiness_checks_are_the_real_ones` 拿真响应的键集对拍。此前那份文档末尾
写着「第 4 条把取值表与实际键集绑在一起」，而 `_documented_data_fields` 只取 `data` 顶层字段
（`{status, checks}`）——加一项依赖、文档不加一行**两道门禁都不红**，那句承诺是假的。
⑤ 加 `milvus` 时顺手把它做实。`README.md` 的「安全」与「测试与门禁」两节各有一份面向人的
同款说明，三处口径应当一致。

### 进程入口与身份接缝的跨层规矩（P6 第一轮：`core/db_sync.py` + `api/{identity,whoami}.py` + `processes/worker.py` + `main.py` + `api/health.py`）

零迁移、零新依赖、一个新 Settings 字段（`identity_source`）。补的是 P1→P5 攒下的那条主债：
**链路在库里能跑，但没有任何进程真的跑过它**——`run_worker` / `sink_for` / 心跳工厂 /
`dispatch_acl_change` 此前全零生产调用方，21 张表只有 4 张有 ORM writer。本轮仍**不做**业务端点：
检索、问答、授权写端、导入链路、四个未领 kind 的 handler 都还在后面。下面按「写错会静默出错」排序，
完整推理在各模块 docstring 里，这里只留跨层的那一面。

- **数据库通路只有一条，且它是同步的**（`core/db_sync.py`，本轮**删掉**了 `core/db.py` 的异步
  四件套）。删的依据不是偏好而是消费者清点：异步侧真实消费者只有三处（lifespan 的 dispose、
  `/readyz` 的一句 `SELECT 1`、测试里的 monkeypatch），而 `get_sessionmaker()` / `session_scope()`
  **零消费者**——「HTTP 层管事务」这件事从来没真的发生过。留下的后果是 A 端点走有回滚的那条、
  B 端点走没有的那条，**两边都能跑绿**。`tests/test_core_db_sync.py` 有一条按 AST/grep 的零消费者
  断言（`mysql_async_dsn`）挡「留着大概有人用」的假象。**翻案条件是两处一起动**：装 `aiosqlite`
  **且**服务层签名改异步；只动一处会得到「异步引擎 + 同步服务层」这种两边都不成立的形状。
- **Session 绝不挂 `app.state`**（定案 2）。engine 与工厂是进程级的、线程安全；`Session` 既非
  线程安全也非可重入，而 `def` 端点跑在 starlette 线程池里。把 Session 挂上去是本轮最容易写出
  且最难查的形状：**单用例全绿，并发时两个请求交错写同一个 unit of work**。`get_session`
  是唯一的提交点（正常 commit / 异常 rollback / `finally` 必 close），服务层继续只 flush——
  本轮只给提交点**归属**，没挪边界，动服务层红的是 `tests/test_workers_claim.py` 的事务配额表。
  两条要记住的偏差：**`except BaseException` 而不是 `Exception`**（客户端断开走 anyio 取消，
  只捕 `Exception` 会让连接带着未回滚的事务还池，下一个请求就在上面读它）；
  **`close` 放 `finally` 不放 `else`**（本仓 SQLAlchemy 2.1.10 的 `Session` 没有 close 类事件也
  没有 `__del__`，实测，漏一次不会「自己还回去」）。
  **诚实记录一条等价变异**：M4（删掉 `except` 分支里的 `rollback`）**不会让任何用例变红**——
  紧跟着的 `close()` 对未提交事务隐式回滚，两种写法结果等价。那句仍留着（不把「异常路径不落库」
  寄托在 `close` 的内部行为上），但**别以为用例在守它**。用例真守的是反方向（异常路径不得
  commit），以及一旦有人复用 Session 时隐式回滚兜不住的那个形状。
- **`identity_source` 不是功能开关，是信任边界**（定案 4）。默认 `disabled` 且**不看头**：
  「优先用别的来源、没有再退回头」那种写法会让一个未配真登录的部署悄悄接受自报身份。
  它的静默形状是 R1 里最坏的一种——越权由 `principals_for_user` **正确地**展开出来，响应完全正常，
  配错的一侧没有任何报错。所以防线只有三件：默认关、开的时候装配期打一条 warning
  （**装配期不是请求期**：每请求一条会让它一分钟出现几百次，然后就等于没有）、
  以及清单 7 那条「跨租户 user_id 与查无此人文案逐字相同」。P7 换真登录时换的是**凭据来源**，
  本接缝不动。CIDR 白名单本轮不做（真网关还没定），文档要求部署在不可直接公网访问的位置。
- **身份接缝的唯一性靠类型兑现**（定案 3）：端点拿到的只有 `ActorDep`（一个 `ActorContext`），
  拿不到裸身份头。想绕过必须显式去读 `request.headers`，那一行在 review 里看得见。三条会写歪的：
  **形状闸排在查询之前**（`principals_for_user` 对非正 id 报 403，放它过闸就把客户端写法问题
  说成权限问题，而且已经烧了一次 `SELECT user`——用例因此断的是**调用次数为 0**，不只断状态码）；
  **绝不重复查询层已做过的裁决**（在这里补一句 `session.get(User, …)` 就把「不存在 / 跨租户 /
  软删 同句文案」那道不可枚举防线拆掉）；**判据与 ACL 侧刻意各写一份**（`principal_ref` 吃的是
  我们库里存下的 `external_id`，坏了报 409 修数据；身份头吃的是网络上来的字节串，坏了要在烧查询
  之前 422。真去 import 它，它抛裸 `ValueError`，而 `errors.py` 没有 `ValueError` 映射 ⇒
  一个 `x-user-id: abc` 会变成 500「服务内部错误」）。归一化只收 HTTP 已折掉的 OWS 与全 ASCII
  十进制；**不用 `str.isdigit()`**（全角数字返回 True 且 `int()` 照样认，于是全角的「1」与 ASCII
  的「1」成为同一个人的两种写法）。
- **401 与 403 不合并**（定案 5，新增 `UnauthorizedError`）。同理「缺头」与「开关关着」虽同为
  401，**话术要分开**：一个指向部署，一个指向客户端。反向的那一条同样要紧——「跨租户」与
  「不存在」**必须**同句，区别只在我们看得见，而看得见的人就能枚举。
- **`ValueError` 不是 API 面**（定案 6）。越过 pydantic 入口逃出来的 `ValueError` 是我方 bug
  （`require_naive_utc`、`ActorContext` 的等值与宽度、`principal_ref` 拒 slug），生产侧必须是
  500 + 异常日志：要改的是我们，不是客户端。翻成 422 会把运维支到「让调用方改参数」的死路上。
  `local` 那条例外**只是给直连进程调试的人少绕一步**，不是对外契约，也不随 `staging` 开放
  （`tests/test_app.py` 三个 env 拉在一起对拍，并断两个非 local 的响应里看不见异常原文）。
  同族收口还有两处：响应信封只有一个构造点（按 AST 数 `JSONResponse(...)` 调用点，全仓唯一，
  本文件此前那段手拼的 `JSONResponse` 恰好长得对——「恰好对」正是漂移的开始），
  以及 `x-request-id` **先验形再当关联键**（不合格的丢弃并自生成，不拒请求也**不截断**：
  截断在响应上看不出问题，坏在关联键上——两个带同一长前缀的请求会在 `audit_log.request_id`
  上并成一行。M8 用「同一超长输入发两次必须拿到两个不同 id」挡它）。
- **入口不住 `workers/`，也不住 `tools/`**（定案 7）。新目录 `src/kb/processes/` 与 `tools/` 的
  分工是**生命周期**：一次性运维命令 vs 被 supervisor/k8s 管的常驻进程。落 `workers/` 会撞那两道
  扁平 glob 门禁（Settings 禁 import + 事务配额表），而入口的第一职责恰是「把 Settings 翻成标量」——
  `build_embed_handler` 收三个标量而不是配置对象，正是为了让那道门禁成立。`tests/test_process_worker.py`
  因此有两条自己站的新门禁：`test_the_worker_gates_do_not_reach_the_entry_layer`（三个事实一起断，
  缺一个就退化成装饰：`workers/` 按那套判据干净、`processes/` 按同一套**不干净**且本入口正是
  offender、旧配额表的键全在 `workers/` 里）与 `test_the_entry_layer_opens_no_transaction`
  （入口只 close，不 commit 也不 rollback——提交点仍归 `runner.py` 那两处）。
- **worker 退出码三态 0/1/2，且 1 与 2 不合并**（定案 8，沿用 `tools/reconcile_index.py` 那族）。
  **1 的含义必须只有一个**：让编排器重启它（连续故障到上限）。与 2（装配失败：配置无效 /
  索引客户端开不出来 / handlers 装不出来 / `--worker-id` 打错）合成一个非零码，就分不清
  「该查配置」还是「该查运行时」，而这两种排查的人不一样。停止通道照 `loop.py` 的处方：`threading.Event` +
  信号处理里 set + `sleeper=Event.wait` 包装——缺这层包装，shutdown 的延迟下界是轮询间隔，
  而 SIGTERM 会被当成一次基础设施故障计进预算。**心跳默认关**：`EMBED` 的单批超时在 `run_call`
  层而**整作业没有总预算**，此时开心跳就是把「卡死一行 900 秒被回收」换成「永远卡在那儿且看起来
  活着」；开与关都必须注入**工厂**而不是 Session。**未领 kind 必须逐个点名**（启动一次、退出一次，
  一块 `## UNCLAIMED JOB KINDS` 输出 + 按**数量**断言四员在场）：`claim_next_jobs` 的 `kinds` 取
  注册表键集，于是 PARSE / CHUNK / INDEX / REINDEX_ALL 的 job 不会被领走也不报错——这正是
  「导入莫名卡住」的形状。
- **退 2 兜不住「数据库连不上」，这条是真跑炸出来的（2026-12-11）**：`build_sync_engine` →
  `create_engine` 是**惰性**的（不发 SQL），而 `open_connections` 只在 `open_client` 那一步真建连接，
  所以 MySQL 不可达时装配**成功**、失败发生在循环里。形状分两种：`--max-rounds 1` → 退 **0**
  加 `failures=1`（`stop_reason=ROUNDS_EXHAUSTED`，`exit_code_for` 只看 stop_reason，看不见失败数）；
  常驻跑 → 连续故障到上限 → 退 **1**。前者是读退出码的人会踩空的那一个：**它把一次库故障说成善终**。
  本轮**不加 preflight**（一次失败连接分不清「口令错（1045）」与「依赖还没起来（2003）」，
  preflight 只是退得更快；区分那两件事的凭证在 `last_failure` 的错误号里，不是退出码能代答的），
  改的是把「2 = 连不上」这句话限定准确（`main()` docstring 与本节）。所以口径是：
  **0 只说「跑过循环且没被故障预算判死」，要说库通不通得读 `failures` / `last_failure`。**
- **readiness 的 critical 集是两个，且 `absent ≠ degraded`**（定案 9，本轮**两处改对外语义**之一）。
  MySQL 与 Milvus 都是 critical：任一失败 → 503 + `degraded`。索引项三值
  `ok / absent / error: 类型名`，其中 **`absent`（集合还没建）记为可用**——全新部署在第一次导入前
  本来就没有集合，判成 degraded 会让编排器**永远不放行一个完全正常的实例**，而那个形状（服务健康、
  集合未建、一直 503）比集合名配错更难排查。`absent` 同时**原样出现在响应体里**（不折进 `ok`），
  否则「集合名配错」这套永不索引的部署会恒绿（R5）。判据是**连通性**（一次 `has_collection`）：
  schema 漂移（`schema_drift_issues`）**不进** readiness——那是「要重灌」的运维决定，不是流量开关。
  三条结构口径同样是承重的：**两个检查都跑完才裁决**（只报第一个坏掉的依赖会让一次 MySQL 故障
  把索引也坏了这件事藏起来；变异锚点要选「在 mysql 的 except 分支里直接 return」那种真早退形状——
  把 `checks[INDEX_CHECK]` 改成 `.get(..., "ok")` 是**等价变异**，键恒在场、默认值永不生效，
  本轮第一次就是这么撞空的）；**失败值只有一个写法**（`_failure()` → `error: 类型名`，冒号后有
  空格沿用既有 mysql 行；pymysql 与 milvus 的原文里都躺着 `'kbadmin'@'10.0.0.3' (using password:
  YES)`，集合名也只进日志不进响应体）；**探针在请求期求值、`None` 读作「用真默认实现」**
  （若 `None` 读成「不探」，忘记接线的部署会把「索引连不上」一路报成 ready——留静默绿灯比多一项
  critical 危险得多；装配期求值则会让 `create_app()` 就 `open_client`，Lite 分支 mkdir 并打开
  `.db` 句柄，把每个建应用的用例耦到索引层，而 Lite 的单写者约束让用例互咬）。
- **`/readyz` 不走 `get_session`**，且是 `def` 不是 `async def`。前者因为那个依赖正常返回前会
  `commit()`，而「探测失败」在本端点里是被 catch 住的**正常返回**路径，于是对着已坏的连接再
  commit 一次，第二次异常没人接，**503 变成 500**——503 是「我知道哪个依赖坏了」，500 是
  「探针自己挂了」，运维处置完全不同，且响应体会从 `checks` 变成通用信封，恰好丢掉这份报告唯一
  有价值的部分。RustFS **有**客户端（`services/storage/s3.py`）但**不进** readiness：检索链路
  不需要 IR 回读，把不在读路径上的依赖判成 degraded 会让 503 与「问答不可用」脱钩。
  Redis 仍无客户端，接入队列/缓存那天**必须在这里补探测**，否则 Redis 挂掉实例仍显示 ready。
- **`whoami` 只回计数**（定案里唯一的新端点，也是接缝的第一个真消费者，销 R2 的一半）。
  六个键 `tenant_id / user_id / request_id / dept_count / label_count / ref_count`；
  吐 `refs` 或部门名等于交付一个「拿一次请求枚举某人部门与标签集合」的接口——那与本轮刻意挡住的
  可枚举性同形。计数够回答「他为什么看不到这篇」的**前半句**，后半句要的是后台的授权链路。
  它同时也是唯一能在真 MySQL 上把「头 → 主体集」整条链跑一遍而**不留脏数据**的形状。
- **本轮仍零生产消费者的（不是遗漏，是范围）**：`RequestMeta`（`ip` / `user_agent` 两列已在
  `audit_log` 上、零迁移，缺的是「写审计的那一轮」，`ledger.py` 的 commit 时点因此仍是
  **契约而非既成事实**）、`dispatch_acl_change`（授权 REST 属 P6 后续轮、通讯录回调属 P7）、
  outbox 三 topic（仍零生产者）、`qa_message` / `qa_session` / `feedback` 落库（`degraded_codes`
  的**列**已由迁移 `0004` 就位，缺的就是这张表的 ORM 写者）、SSE 外吐
  （加 `on_delta=` 即可，返回类型不用改）、metrics 端点、认证 / 限流 /
  CORS 中间件。`services/agent/ledger.py` 那句「commit 时点由 `core/db.py` 的 `session_scope`
  说话」本轮已改指 `core/db_sync.get_session` 与 `workers/loop.run_once`。
- **本机真跑清单已执行（2026-12-11，本轮第一验收项）**，全程只碰自己起的一次性隔离栈
  （`KB_STACK_PREFIX=kbp6` + `COMPOSE_PROJECT_NAME=kbp6` + 临时端口 13316/16386 + 一次性生成的
  凭据只存在于一个 umask 077 的临时 env 文件里；输出全程按口令 sed 脱敏）。用完
  `down-local` + 显式 `docker volume rm kbp6_*`，复核 `kb-mysql` / `kb-redis` / `kb-rustfs` /
  `kbrj_*` 六个容器仍 `Up 6 hours` 未被触碰。逐条读数：

  - **`alembic upgrade head` 在空库上真跑完 0001→0002→0003**，`alembic check` →
    `No new upgrade operations detected.`；`information_schema` 出行
    **22 张表 / 261 列**（仅模型表 21 / 260，`alembic_version` 只有 `version_num` 一列）、
    **32 外键 / 1 CHECK**、`count(distinct table_name, index_name)` **113** 而
    `statistics` 出行 **148**（差额 35 = 全库 30 个多列索引的 `sum(seq_in_index - 1)`，
    与上一节「迁移与模型的一致性怎么证」那栏同一次读数）；容器内
    `@@global.time_zone='+00:00'`、`@@session.time_zone='+00:00'`、`now(6)=utc_timestamp(6)` 为 1、
    collation `utf8mb4_0900_ai_ci`——即 compose 那条 `--default-time-zone=+00:00` 真生效。
    0003 的两条复合唯一索引逐字就位，见上面队列那节。
  - **`/readyz` → 200 + `{"mysql":"ok","milvus":"absent"}`**，首次 **506.4ms**。定案 9 的
    「`absent ≠ degraded`」第一次在真进程上成立；那 506ms 的大头**不是**网络也不是 MySQL，是
    每请求新建 Lite 客户端（日志里紧跟着 `Loading faiss` 与
    `MilvusLite server started for …/kbp6_milvus.db on port 57911`）——这是事实 10 那条
    「不缓存客户端就不做真探测」的代价被量出来的形状，真 standalone 上量级不同、未测。
  - **`GET /v1/whoami` 七条逐字 body**，索引侧仍是 Lite（`lite:true`），所以这一栏证的是
    「头 → 主体集 → 计数」整条链对真 MySQL 成立，不是「服务端权限正确」（那归 `test_mainline_lite.py`
    与 `*_server.py`）：默认 `disabled` 档带完整头 → **401**「身份来源未启用（IDENTITY_SOURCE=disabled），
    进程不接受任何身份头」（话术指向部署）；`IDENTITY_SOURCE=trusted_headers` 时装配期打**一条**
    warning（不是每请求一条）；缺头 → **401**「请求未携带身份标识，请通过网关访问」（话术指向客户端，
    与上一条不同句就是定案 5 的兑现）；`x-tenant-id: 1 / x-user-id: 1` → **200** 且恰好六个键
    `tenant_id / user_id / request_id / dept_count:1 / label_count:1 / ref_count:4`，租户 2 的那个人
    拿到 `dept_count:0 / label_count:0 / ref_count:2`——两个 `ref_count` 与 `_compose_refs` 的算术
    逐字对上（恒含 `_PUBLIC_REF`，故 `1 + user + depts + labels`），这是「接缝 → 主体展开」第一次
    在真库上拿到可对账的数，而不只是端点形状；另一租户的 user_id 与不存在的 user_id 两个 **403 body
    逐字相同**（`用户不存在或不属于当前租户`）——本轮最重要那条安全断言第一次在真 HTTP 响应上而不是
    `TestClient` 上成立；全角数字 → **422**「不是纯 ASCII 十进制整数」、`0` → **422**「必须是正整数」，
    两种话术都在查询之前落（清单 6 的形状）。
  - **`python -m kb.processes.worker --max-rounds 1` 退 0**，且启动与退出**各**打印一块
    `## UNCLAIMED JOB KINDS (4)`（清单 13 的数量断言在真 stdout 上重确认）；日志里
    `heartbeat` 为 `false`，两条 JSON 账 `worker_starting` / `worker_stopped` 落地——这销掉的是
    P5 记的「发射器无入口」那条债在真进程侧的一半。
  - **`MYSQL_PORT=1` 退的是 0 而不是 2**，带 `failures:1` 与
    `last_failure: OperationalError (2003 … Connection refused)`。这条是本轮真跑**唯一炸出来的
    新事实**，处置与理由写在上面「退 2 兜不住『数据库连不上』」那条。
  - **lifespan 干净退出**（`app_stopped` 一行 + uvicorn `Application shutdown complete`），
    R3 那条「删异步 engine 时漏改 `await dispose_engine()`」的风险在真进程上被排掉——
    `TestClient` 一直过不去的恰恰是这一步。

## 阶段划分

P0 基座 → P1 数据模型 → P2 解析 IR → P3 分块/向量化/入库 → P4 检索与生成 →
P5 评测与可观测 → P6 后台与 REST API → P7 企微登录与通讯录 → P8 企微机器人入口。
后续路线图（知识治理闭环、反馈进排序、钉钉/飞书身份映射）尚未 task 化。

P3 分轮推进：**P3-1 = 分块纯函数层 + 对象存储换 RustFS（含 IR 落库/回读真跑通）**，已完成。
**P3-2 拆轮推进**：

- **P3-2 第一轮（已完成，2026-12-08）= 纯 MySQL 半边**：`0002_chunk_plan_columns` 补
  `chunk.chunking_config_sha256` 与 `chunk.node_indices` 两列（不建索引），`services/indexing` 的
  `ChunkDraft → Chunk` 两遍 ORM 写入（父行先 flush 才拿得到 id）+ 前缀复用 reconcile +
  `version.chunk_count` 回填，迁移门禁升级为「遍历全部 revision + 列级 ALTER 折叠」。零新增依赖，
  每条断言在现有同步 `db_session` fixture 上真跑，另加一轮真 MySQL 8.4 复核。
- **P3-2 第二轮（2026-12-09）= 向量半边 + 第一个真实 handler**，其中 job 领取层是本轮前半交付的：
  `workers/` 的 `enqueue` / `claim_next_jobs` / `renew` / `succeed` / `fail` / `reclaim_stale` /
  `run_once` / `run_worker`、租约心跳与常驻循环（回收节奏 + 按结果定间隔 + 故障预算 + `LoopSummary`
  账目），复用 `locked_by/locked_at/run_after` + `CLAIM_TIMEOUT_SECONDS=900` +
  `SELECT ... FOR UPDATE SKIP LOCKED`，**不引入 arq/dramatiq/Redis 队列、不引入 APScheduler**
  （口径见上面「领取循环的跨层规矩」）。向量半边交付：`llm/classify.py`（异常 → `FailureKind`，
  不看文案只看类型与状态码）、`llm/call.py`（唯一调用执行器）、`llm/embeddings.py`
  （`OpenAIEmbeddings` 打 compatible-mode + 每批形状校验）、`services/acl/index_state.py`
  （主体集与它的指纹版本）、`vectorstore/client.py` 的 `read_indexed_rows` / `activate_chunks` /
  `delete_chunk_ids`、`services/indexing/vectorize.py`（分批 embed → invisible upsert → 删 stale →
  翻可见性 → 同一事务 READY / `indexed_at`）、`workers/handlers.py`（`JobKind.EMBED`）、
  `tools/probe_embeddings.py`（带凭据探针），以及 `embedding_batch_size` /
  `embedding_timeout_seconds` / `embedding_max_attempts` 三个配置项与对应 wiring。**零迁移、零新依赖**。
  每条断言在 SQLite + 注入的假 embedder / 假索引上真跑（`tests/stubs.py` 的 `IndexStub` 与
  `EmbeddingsClientStub` 各编码一份 RPC / 传输契约）。**仍欠**（下面第一条已在 2026-12-11 销账，
  保留在此是为了说清它当时为什么欠）：compatible-mode 的 batch
  上限与 `dimensions` 接受度**在 2026-12-11 换按量计费的普通 key 后已量出**（20 可用 / 21 被拒，
  七个维度全收，见「模型接入」）——此前两轮「打不到向量路由」的原因是凭据环境，那条已随脱离
  token-plan 一并消失；仍欠的是 Milvus **服务端**的 `partial_update`
  翻列与撤销可见性窗口、`client.query` 的服务端分端口径、真 MySQL 8.4 上对 `0003` / 心跳三条并行
  用例 / 「两个常驻 worker 并跑」/ bulk UPDATE 与 `FOR UPDATE` 领取的交叠复验（`RUN_INTEGRATION=1`，
  默认路径跑不到）。入口脚本（把 SIGTERM 翻成 `should_stop`、按 `stop_reason` 定退出码、按 kind 注册
  handler、把 Settings 翻成标量）随 P6 的 worker 进程一起交付，本轮只给可测内核。
  那一轮留下的「`document_acl` 零生产者 ⇒ EMBED 必然 409」已由 **P3-3 第一轮**补上。
- **P3-3 第一轮（2026-12-09）= ACL 物化：让权限链真的接上**。交付
  `services/acl/materialize.py`（`document_acl` 的唯一生产者，按 `acl_grant` 现值重建生效集，
  对齐写 + `emptied` 裁决）、`services/indexing/acl_sync.py`（`sync_document_principals` +
  `rewrite_principals_in_batches`，按主体集实际体积推批大小）、`vectorstore/client.py` 的
  `read_indexed_acl_states`（文档级谓词、覆盖全部版本）、`workers/dispatch.py`
  （`dispatch_acl_change`，`enqueues_job` 的第一个消费者）、`workers/handlers.py` 的
  `build_acl_recompute_handler`、`vectorize.py` 的口径 9（放行前重读主体集）、
  `principal_ref` 收紧为规范化十进制正整数，以及第一验收项 `tests/test_mainline_lite.py`
  （一条真链跑完导入 → 分块 → 物化 → 向量 → 召回 → 收权，3 条用例 + 五项变异复验）。
  **零迁移、零新依赖**，金标准指纹未移动。仍未证的边界与六条定案见上一节
  「ACL 物化的跨层规矩」；`dispatch_acl_change` 至今**零生产调用方**，接入属 P6/P7。

P4 同样分两轮：

- **P4 第一轮 = 检索半边（`services/retrieval`）**：dense + BM25 → RRF → 重排 → 引用回查
  （`load_citations` 的第三道闸，判据是 MySQL 而不是索引自带的 principals），以及
  `RetrievalResult` 交出可见性接缝、入口改由「文本 + embedder」驱动（`ask.py:retrieve_by_text`）。
- **P4 第二轮（2026-12-09）= 生成半边：让问题真的拿得到一个答案**。交付 `llm/streaming.py`
  （四段流式预算的判时 + daemon 泵）、`llm/chat.py`（全仓第一个 `ChatOpenAI` 构造点，
  也是「开流 → 交接 → 迭代」的唯一装配处）、`llm/rerank.py`（`Reranker` 协议的第一个生产实现，
  走 `dashscope` 原生 SDK；`RerankHit` 的所有权一并下移到 `llm/`，retrieval 侧 re-export）、
  `services/generation/{prompt,outcome,answer}.py`（提示装配与角标、逐列对齐 `qa_message` 的
  frozen 值对象、失败分派表的唯一入口），加 `Settings.dashscope_rerank_base_url` /
  `rerank_timeout_seconds` / `rerank_max_attempts` 三个配置项与对应 wiring、
  `RetrievalConfig` 对 `profile.rerank_top_n` 的消费（**这笔之后检索次序才真的离开 RRF**）、
  `ModelProfile.cache_key` 补进 `max_output_tokens`，以及 `tests/test_mainline_lite.py` 的
  第四段用例（一个问题跑到带角标的答案，顺带钉住「embed 完成 ≠ 对外生效」）。
  **零迁移、零新依赖**，分块金标准指纹未移动。出口形状是「跑完整条流再返回 `AnswerOutcome`」，
  逐块外吐的面留给 P6（加 `on_delta=` 关键字参数向后兼容，改返回类型不是）。
  仍未证的边界与两条已认的有损项见上面「生成半边的跨层规矩」。

Agentic 第一轮（2026-12-10）在 P4 之上分六笔落地，把固定管线换成 **LangGraph Supervisor + tools**：

- **① = 依赖 + 工具协议层**：`langgraph` / `langchain-mcp-adapters` 进 `pyproject.toml`，
  `services/agent/{tool,context,gate}.py`（`ToolSpec` / `ToolRegistry` / `ToolResult` /
  注册期身份闸 / `ToolArgumentError` 与 `ToolExecutionError`）。这一笔同时把计划里所有关于
  LangGraph 与 MCP 的**外部印象升级成本机实测**（`recursion_limit` 的默认值是哨件 10007、
  `add_node(timeout=)` 对同步节点直接拒、frozen dataclass 可作 state schema 但未声明键被静默丢弃、
  `tool_name_prefix` 默认 `False`、`handle_tool_errors` 默认 `True`）。
- **② = 非流式决策通路 + AST 门禁 + 带凭据探针**：`llm/toolcall.py`（`ToolCall` / `AssistantTurn` /
  `ToolTurn` 三个 frozen 值对象 + 两套消息词汇的唯一转换处 + `decide_turn` 这个决策唯一入口）、
  `llm/chat.py` 抽 `_construct` 并加 `invoke`（`ChatClient` 协议**不加方法**，新协议
  `ToolDecisionClient` 独立放）、`tools/probe_tool_calling.py`。
- **③ = P4 接缝**：`services/generation/complete.py`（`answer.py` 后半段整搬，签名与五条分派口径不变，
  新增 `prefilled_codes`）、`build_prompt` 的 facts 段（装不下先丢 facts、丢光才 `overflow`）、
  `GenerationCode` 6 → 8 条、`RefusalReason` 加 `tool_queries_unresolved` 并进 `SPOKEN_REFUSALS`。
- **④ = 三个工具 + MCP 桥**：`agent/tools/{clamp,money,facts,period,mock,expense,order,kb_search}.py`
  与 `agent/mcp.py`（演示数据从测试替身升格为第一版事实数据源，见定案 10 / 11）。
- **⑤ = 图装配 + 闸门 + 审计 + 配置**：`agent/{state,nodes,graph,evaluate,outcome,ledger,reflow}.py`、
  `audit_log` 的第一个生产者、`Settings.agent_max_tool_calls` / `agent_total_budget_seconds` /
  `agent_tool_result_max_chars` / `agent_facts_max_chars` / `agent_mcp_allowed_tools` 五个配置项与
  wiring（`decision_chat_spec_from_profile` 恒 `enable_thinking=False`，且只在 wiring 一处构造）。
- **⑥ = 主链路 + 文档**：`tests/test_mainline_lite.py` 追加第五段——那句原话端到端跑通
  （decide 发两个 tool_calls → tools 执行 → evaluate 判够 → complete 出带角标的答案 **加**超标明细），
  全程真 SQLite + Milvus Lite + 假决策客户端 + 演示网关，**不手写任何权限行 / 分块行 / 索引行**；
  负对照同用例内配对（局外人拿得到台账拿不到政策、网关挂了答案照出但带 `tool_unavailable`）。

**零迁移**，分块金标准指纹未移动；`services/agent/**` 与 `llm/toolcall.py` 逐文件 100%。
跨层规矩、十四条定案与仍未证的边界见上面「Agentic 层的跨层规矩」。

P5 第一轮（2026-12-11）分八笔落地，把「链路能跑」升级成「链路能被钉住、账能送到进程外」：

- **① = 唯一发射器**：`core/observability.py`（只吃已摊平的标量 mapping，非标量整条拒发并 warning；
  core 仍是叶子）。事件名初版五类，② 接线时扩到六员（见上一条那节）。
- **② = 接既有账本缝**：`retrieval/ask.py` 的 `on_report` 签名不动、`generation/{complete,answer}.py`
  加默认 `None` 的 `on_call` / `on_answer`、`answer.py` 与 `agent/tools/kb_search.py` 把**已经算出却被
  丢掉**的 `loaded.dropped` 逐条发出去（`pipeline.py` 那个把八类折成一个整数的形状就此在事件侧解开）、
  新增第六类 `tool_call` 与 `ToolTrace.as_event()`（`as_detail()` 含映射与 list，原样发出去是整条拒发）、
  `AclSyncResult` 补 `tenant_id` 坐标。`workers/handlers.py` 只改 docstring——两个 `on_report` 的实参
  由 P6 注册点用 `sink_for` 造，所以那一面今天零生产调用方。
- **③ = 评测内核 + 层界闸**：`evaluation/{corpus,dataset,metrics}.py`（语料是被跟踪的 Python
  常量、限额从 `MOCK_LIMITS_CENTS` 渲染；`EvalDataset` 构造期挡空期望集——那是把 recall
  钉成恒 100% 的形状）+ `tests/test_eval_layering.py`（AST 数节点三条断言）。**评测库不引入**，
  依据是四条 `uv pip install --dry-run` 实测而不是偏好。
- **④ = 三把尺子**：`evaluation/{spans,tokens,sweep}.py`（断裂是结构判定看 `parent_id + ordinal`；
  token 误差是纯计算且高估方向由用例钉；扫参直接吃 `fuse(rrf_k=)` 的关键字参数，
  **线上四个常数一字未改**，量不到的轴交回 `unobservable_axes`）。
- **⑤ = 金标闸**：`tests/test_eval_golden.py`（八条用例 × 十五格字面值 + `EVAL_GOLDEN_REVISION`，
  只驱动 `retrieve_by_text` 与 `answer` 两个生产入口）+ `tests/eval_seed.py` 装配半边 +
  `make eval` 目标。装配只做一次而非每用例重建索引：Lite 的 BM25 IDF 只在 segment 内统计，
  清库重灌会让同一份语料按用例次序给出不同的分。
- **⑥ = 对账半边**：`services/indexing/inventory.py`（真相源侧清单，`Session` 不出 `services/`）、
  `evaluation/reconcile.py`（三态 + 四类键，读不全永不 OK）、`tools/reconcile_index.py`
  （只读、旗标 → 配置 → 连接、退 0/1/2）、`vectorstore/client.py` 新增
  `read_indexed_acl_principal_states`（既有两列窄读一字未动）。
- **⑦ = judge 判据单一源 + 两个带凭据探针**：`evaluation/judge_spec.py`、
  `tools/{probe_llm_judge,probe_token_calibration}.py`（逐条复刻 `probe_embeddings.py` 的三态与
  退出码；本机无 key ⇒ **零真读数**）。
- **⑧ = 两条服务端欠账真跑 + 门控加一档 + 文档闭环**：新增 `tests/server_gate.py`
  （`RUN_INTEGRATION=1` 而 `MILVUS_URI` 为空 → **导入期抛** `ServerNotReadyError`，不再静默 skip）、
  新后缀 `*_server.py`（`test_consistency_window_server.py` 7 条、`test_index_reconcile_server.py` 4 条，
  在真 milvus v2.6.8 standalone 上全绿），并把 `vectorstore/client.py` 五处 `query` 一律显式带
  `CONSISTENCY_LEVEL = "Strong"`（全轮唯一一处改动**既有**索引读语义的地方，其余笔都是新增模块或
  默认关闭的注入缝）。

**零新增依赖、零迁移、零 metrics 端点、零新 Settings 字段**（所以本轮不需要重跑 `make env-example`），
分块金标准指纹未移动。跨层规矩、十三条定案与仍未证的边界见上面「评测与可观测的跨层规矩」。

P6 第一轮（2026-12-11）分六笔落地，把「链路在库里能跑」升级成「有进程真的跑它」——**地基轮，
零业务端点**（除一个只读 `GET /v1/whoami`，它是身份接缝的第一个真消费者）：

- **① = 收敛为一条数据库通路**：新建 `core/db_sync.py`（`build_sync_engine` +
  `build_session_factory` + `get_session` 依赖生成器：正常返回前 commit、任何异常 rollback、
  `finally` 必 close），**删掉 `core/db.py` 的异步四件套**（`get_sessionmaker` /
  `session_scope` 今天零消费者，留着就是「大概有人用」的假象），lifespan 改关同步 engine，
  `/readyz` 端点改 `def`（starlette 线程池 ⇒ 同步 DB 调用不阻塞事件循环）。engine 与工厂挂
  `app.state`、Session **每请求一个**（绝不挂 `app.state` 共享）；服务层「只 flush 不 commit」
  的边界一字未动，本轮只给提交点归属。`tests/test_core_db_sync.py`（10 条）含一条按 AST 断
  src 树**零** `mysql_async_dsn` 消费者。
- **② = 请求身份的唯一接缝**：`api/identity.py`（全仓唯一「HTTP 请求 → `ActorContext`」）+
  `api/whoami.py` + 新 `UnauthorizedError`（401，与既有 403 分开）+ 新 Settings 字段
  `identity_source`（默认 `disabled`）+ `RequestMeta` 值对象（本轮**零消费者**，落库属后续轮）。
  形状闸排在 `principals_for_user` **之前**（用例断调用次数为 0），且判据刻意不 import
  `principal_ref`（那个抛裸 `ValueError` ⇒ 会变 500）；「跨租户的 user_id」与「查无此人」文案
  **逐字相同**（本轮最重要的安全断言）。`tests/test_api_identity.py`（18 条）。
- **③ = 错误出口只有一个信封**：`main.py` 的手工拼 dict 换 `error_envelope()`，并保留
  local-only（定案：`ValueError` **不是 API 面**，生产 500）；`x-request-id` 先验形
  （≤64 且只含 `[A-Za-z0-9._-]`）再当关联键，不合格**丢弃并自生成**而不是截断。
- **④ = worker 进程入口**：新建目录 `src/kb/processes/` + `processes/worker.py`，是
  `run_worker` / `sink_for` / 心跳工厂的第一也是唯一生产调用方（销 P5 记的「发射器无入口」债）。
  `build_handlers` 只把 wiring 产物翻成**标量**传进 `build_embed_handler`；退出码三态
  **0/1/2 且 1 与 2 不合并**；停止通道 = `threading.Event` + 信号里 set + `sleeper=Event.wait`
  包装；四个未领 kind（PARSE / CHUNK / INDEX / REINDEX_ALL）在启动与退出**各点名一次**；
  心跳默认关。`Makefile` 加 `worker` 目标。`tests/test_process_worker.py`（37 条）含两道
  新目录自己的门禁。
- **⑤ = `/readyz` 探到索引**：第二项 critical（`has_collection` 一次足够，判连通性），
  状态三值 `ok / absent / error: 类型名`——`absent` 算可用但**原样出现在响应体**（R5），
  schema 漂移不进 readiness，两个探针都跑完才裁决。`tests/test_health.py` 扩到 12 个用例函数
  （参数化后 13 例），含「装配期不开索引客户端、请求期才开」那条拆出来的独立断言。
- **⑥ = 文档回填**：本节 + 上面「进程入口与身份接缝的跨层规矩」一节 + README +
  `docs/api.md`（对外契约唯一出处）。

**零迁移、零新依赖、一个新 Settings 字段**（`identity_source` ⇒ 需重跑 `make env-example`，
本轮攒下九行模板漂移，含前三轮的 8 条），分块金标准指纹未移动。`/readyz` 多一项 critical 依赖
与新增 401 错误码是本轮**唯一两处改动既有对外语义**，`/healthz` 一字未动。
新增 `docs/api.md` + 结构性门禁 `tests/test_api_docs.py`（**12 条断言**，按运行时路由树、
依赖树、真响应键集与 AST 错误码枚举对拍）。基线 `4354 passed / 4 skipped`，语句覆盖率 99%
（11770 条缺 88 行）；本轮新模块逐文件 100%，除 `processes/worker.py` 的 149/1——缺的那一行
与 `tools/` 六个脚本各缺的那行**是同一个 `raise SystemExit(main())`** 守卫。
计划八条变异里 **M4 是等价变异**（删 `get_session` 异常分支的 `rollback` 不让任何用例变红，
`close()` 隐式回滚兜住），已如实记为「用例不守它」而不是已验。
**本机真跑清单（本轮第一验收项）已执行**（2026-12-11，一次性隔离栈）：空库 0001→0002→0003 +
`alembic check`、`/readyz` 200 + `absent`、`/v1/whoami` 七条逐字 body（含两个 403 body 逐字相同
与真 MySQL 上的六个计数）、`--max-rounds 1` 的 worker 退 0 与两块未领 kind 点名、干净 lifespan。
真跑炸出的**一条新事实**是「退 2 兜不住 MySQL 不可达」，见上一节那条。跨层规矩、其余口径与仍零
生产消费者的清单见上面「进程入口与身份接缝的跨层规矩」。
