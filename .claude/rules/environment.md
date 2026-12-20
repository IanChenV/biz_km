---
paths:
  - "docker-compose.yml"
  - "docker/**"
  - "Makefile"
  - ".env.example"
  - "pyproject.toml"
  - "uv.lock"
  - "src/kb/tools/env_example.py"
  - "tests/test_env_example.py"
  - "tests/test_compose_env.py"
  - ".python-version"
---

# 环境约束与本机 Docker 编排的由来

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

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
  签名（`fields.py`），后者按已校验的兄弟字段算默认值，零参调用它是 TypeError（mypy 也直接报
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
  一段每次手敲、只活在 `CLAUDE.md` 里的临时 override，现已落成 `docker/mirror.override.yml` +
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
  22 张表（21 模型表 + `alembic_version`），与 `.claude/rules/migrations.md` 那节记的数**逐字对上**。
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
- **一次性隔离栈是 `make up-local-stack` / `make down-local-stack`**（2026-12-13 落，量具就是那一轮
  真跑：`KB_STACK_PREFIX=kbstepl` + 同值 `COMPOSE_PROJECT_NAME` + 四个让开的端口，凭据走
  `umask 077` 的临时文件、全程不读 `.env`、输出按口令 sed 脱敏）。它是**两个 compose project**
  而不是一份合并编排：`<prefix>` 跑 `docker-compose.yml`（容器 `<prefix>-{mysql,redis,rustfs}`、
  卷 `<prefix>_*`、网络 `<prefix>_default`），`<prefix>-srv` 跑 `docker/milvus.yml`（容器
  `<prefix>-srv-{etcd,rustfs,standalone}-1`、卷 `<prefix>-srv_*`、网络 `${KB_MILVUS_NETWORK:-kb}`）。
  合并那条（一次 `-f` 两份）刻意不走：两份各有一个 `rustfs` 服务，merge 时 `ports` 是**追加**、
  `networks` 一处有一处没有，要跑通得往已证文件里塞 `!override`。
  **并跑的第二套要同时让开四个端口和一个网络名**，两者的报案力度完全不对称，这条是实测不是推理：
  端口撞了当场 `Bind for 0.0.0.0:<p> failed: port is already allocated`、退 125，先起的那套照常服务
  （撞完量了 healthz 仍 200），但那次失败的 `docker run` 会留下一个已创建的容器要手动 `docker rm -f`；
  网络名撞了**只打一条** `a network with name kb exists but was not created for project "…"` 的
  warning、退码 0、容器照建且真的挂进别人的网络——不报错那一种才是隔离栈的隐患（两套号称互不相干的
  容器同处一个二层，只能靠 `docker network inspect` 看出来）。反过来 teardown 是安全的：手建一个不带
  compose project label 的 `kb` 网络，再跑**不设** `KB_MILVUS_NETWORK` 的 `down-local-stack`，那个
  外来网络**没被删**（compose 只拆自己 project 建的东西）。危险只在一侧，但那一侧足够坏。
  `docker/milvus.yml` 的三个宿主端口与网络名因此改成了带默认值的旋钮，默认值按字面钉在
  `tests/test_compose_env.py::test_milvus_stack_knobs_default_to_the_original_ports_and_network`
  （改默认值没有任何运行时检查会发现，同主栈那条一个道理）。
  **`down-local-stack` 的删卷那一步炸过一次 127，且是「`make -n` 全绿、真跑才炸」的老形状**：
  写成 `echo $vols | xargs $(LOCAL_DOCKER_ENV) docker volume rm` 时，xargs 把第一个词
  `DOCKER_CONFIG=/tmp/dockcfg` 当程序名去 exec（env 赋值前缀是 shell 语法，xargs 不解析），报
  `No such file or directory` 退 127——而它前面两个 project 的 down **已经成功**，所以症状是
  「容器网络都没了，卷静默留着」。改成把两个变量挂在 `xargs` 自己身上（由它继承给 docker）。
  幂等两条也真跑过：连跑两次 down 无错；不存在的 prefix 跑 down 退 0 并打印「隔离栈 … 无遗留卷」。
- **但 down 读的也是同一份插值环境，2026-12-13 的最终拆栈就是从这里炸出两条**（主栈与 `kbrj_*`
  全程没动，坏的都是隔离栈自己的收尾）：(a) `docker-compose.yml` 与 `milvus.yml` 的凭据是 `${X:?set in .env}`，
  而 **`down` 同样要插值**——不 source 起栈时那份凭据文件就跑不通：两个 project 的 down 各退 1，
  被目标里的 `-` 前缀吞成 `(ignored)`，可见的失败反而是后面的删卷报 `volume is in use`。
  红话指向卷、根因是凭据，属于「把人支去找错东西」那一族。(b) `down-local-stack` **不透传** up 侧那四个
  `KB_MILVUS_*` 旋钮（它只设 project 名与镜像名），所以带 `KB_MILVUS_NETWORK` 起的栈、down 时插值出来
  的是默认的 `kb` → `Network kb / No resource found to remove`，而真正的
  `kbstepl` 网络静默留下（`network inspect` 显示归 `kbstepl-srv`、0 个容器）。容器与卷都拆干净了，
  残留只有一枚网络。**处置没改 Makefile**（那是 B 族之外的另一笔收口，且默认值路径已证过）：
  记的是「起隔离栈时用了什么环境变量，拆的时候就得带同一套；拆完看 `docker network ls`，别只看
  `docker ps` 与 `docker volume ls`」。
  - **追加（2026-12-17 步 E' 第三次撞上，同形）：残留判据按 `<前缀>` grep 时，结构性看不见默认那张。**
    `docker/milvus.yml` 的 `networks.kb.name: ${KB_MILVUS_NETWORK:-kb}`，**不传这个变量时网络的真名
    就是不带前缀的 `kb`**——它既不含 `<前缀>` 也不含 `-srv`，于是 teardown 那张「容器 / 网络 / 卷
    三项 grep 前缀各 0 行」的表**在它身上必然为真**，无论它活没活着。本轮 up 显式传了
    `KB_MILVUS_NETWORK=kbp7e1-srv-net`、down 没传，compose 按默认插值出 `kb` 并打
    `Network kb  No resource found to remove`，真名那张留在场，靠手工 `docker network rm` 收掉
    ——**如果当时没显式命名，这张就悄悄留在场上且任何前缀判据都报干净**。
    所以拆栈后的清点判据是**全量** `docker network ls`（不带 grep），前缀 grep 只用来确认
    「属于本次的那些没了」，不能用来主张「没有残留」。
    **在册的修法仍是两条、都属独立一格**：让 down 透传同一套 `KB_MILVUS_*`，或让默认名带前缀
    （后者动的是已证过默认值的字面量，会红在
    `tests/test_compose_env.py::test_milvus_stack_knobs_default_to_the_original_ports_and_network`，
    那是那条默认值在册的用例，不是顺手改得了的）。
  - **追加（同日）：那份「必填插值」名单此前只列了两枚，现量是 5 枚 / 9 处，且旧判据量不出任何东西。**
    名单（`grep -rn '\${[A-Za-z0-9_]\+:?' docker-compose.yml docker/*.yml` 现量 **9 处命中 / 5 枚名字**）：
    `MYSQL_ROOT_PASSWORD`、`MYSQL_PASSWORD`、`S3_ACCESS_KEY`（两份文件各一枚）、`S3_SECRET_KEY`（同）、
    `MILVUS_IMAGE`。判据要点是**必须带上变量名与冒号那段字符类**：
    裸扫 `grep -rn ':?'` 现量 **12 行**：九处真插值之外还多抓三行注释，其中两行正是在讲
    「要用 `:?` 而不是给默认值」这件事本身（判据把自己要排除的东西算进来，又一发），
    而写成 `\$\{[A-Z0-9_]+:\?\}` （**结尾带右花括号**）现量 **0**——
    那些插值全都在 `?` 后面跟了一句提示文本（`set in .env` / `pin an explicit milvusdb/milvus tag`），
    所以那条正则匹配的形态本仓从来不存在。
    **`MILVUS_IMAGE` 混在凭据名单里是有意的**：`:?` 管的是「缺失就拒绝起」，与「是不是秘密」无关，
    把两件事读成一件事会让人只列那四枚。
    **台账 E' 第 6 节那句「现量 8 处 / 5 枚」按它自己写的判据不可复现**（裸扫给 12 行，锚定给 9 处），
    名字那一半对得上（5 枚）——按追加式保留旧读数，改的是判据而不是数。
  **`compose healthy` 不等于「三样依赖真能用」**，起栈后要各打一发真探针（本轮读数）：MySQL 容器内与
  宿主侧（`pymysql` 走 13326，即应用真正用的驱动）都连上，`8.4.13` / 全局与会话 `+00:00` /
  `utf8mb4_0900_ai_ci` / 新卷 `kb` 库 **0 张表**（所以它是 L3 迁移复核要的干净库），且应用账号读
  `mysql.user` 被拒（1142，最小权限在场）；RustFS `GET :19010/health` 200 而 `/` 403（与既有口径一致），
  新卷里只有 `.rustfs*` 两个内部目录 ⇒ **应用桶尚未创建**，别把「桶存在」当前提；Milvus
  `GET :9091/healthz` 200 且 `pymilvus` 按真 URI `list_collections()` 返回空。**起之前先清点场上是谁**：
  本轮 `docker ps` 里另有 `kbrj-*`（另一个 worktree 的 Milvus 栈，占 19531/9092、网络 `kbr`），
  19530/9091 是空着的，但那两个默认值是 `0.0.0.0` 发布而不是回环，同网段可访。
  `MYSQL_USER` / `MYSQL_DATABASE` 在 compose 里是 `${...:-kb}`，与 `Settings.mysql_user/database`
  的默认值同名同值——**别在隔离栈里给这两个塞别的值**，一塞就和应用侧的默认漂开，而 healthcheck 恰好
  也按它们连，漂了会表现为「容器 healthy 但应用 1045」。
- **步 O 又跑了一次同一套（2026-12-13，`KB_STACK_PREFIX=kbstepo`），三条复用性读数**：
  (a) `docker/milvus.yml` 的 `MILVUS_IMAGE` 仍是 `${…:?pin an explicit milvusdb/milvus tag}`
  **无默认**，带 mirror 前缀的镜像名由 `Makefile:LOCAL_MILVUS_IMAGE` 注入——所以「compose 文件里
  没有 daocloud 前缀」不是漂移而是设计：部署侧的默认值归运维 `.env`，本机那两个只服务 `*-local`
  目标。(b) `docker ps` 逐字读到的版本：milvus **v2.6.8**、etcd v3.5.18、rustfs 1.0.7、
  mysql 8.4、redis 7-alpine，六件全 `Up (healthy)`——v2.6.8 与 `.claude/rules/vectorstore.md`
  那条「2.5.10 建 jieba 集合被拒」的实测结论一致，别顺手抬到 2.5.x 或未 pin 的 latest。
  (c) `attu` 服务带 `profiles: ["gui"]`，`up -d` 不起它（本轮容器里确实没有它），
  它的镜像是 `zilliz/attu:latest`——**要起 GUI 才需要给 mirror 前缀**，否则本机拉不到。
  本轮端口读数：MySQL 13336、RustFS 19020/19021、Milvus 19532 + metrics 9093、redis 16396；
  起栈时网络两枚 `kbstepo_default` + `kbstepo-net`（后者由 `KB_MILVUS_NETWORK` 给）。
  **拆的时候在进程环境里导出同一个 `KB_MILVUS_NETWORK`，`down-local-stack` 就把两枚都删净**
  （2026-12-13 实测输出 `Network kbstepo-net Removing / Removed`，六枚卷同批删除，
  主栈 `kb-mysql` / `kb-redis` / `kb-rustfs` 与另一 worktree 的 `kbrj-*` 未受影响）——
  与步 L 那次「静默留一枚网络」的差别**只在有没有导出这个变量**，Makefile 本身没改。
- **步 S 又跑了一次同一套（2026-12-14，`kbstepp-*` 那六件是步 P 真跑后**故意没拆**的）**，
  四条新读数（(d) 是拆栈那天补的，与上文「但 down 读的也是同一份插值环境」那条配对读）：
  (a) **凭据不需要等人的临时文件**——`docker-compose.yml` 用 `${S3_ACCESS_KEY:?…}` 把 `.env` 的值
  注进了**容器自己的 config**，所以
  `docker inspect <容器> --format '{{range .Config.Env}}{{println .}}{{end}}' | sed -n "s/^KEY=//p"`
  是一条**完全不读 `.env`** 的取法（`.env*` 对代理禁读这条约束因此照样成立）。脚本里只打印
  `${#VAR}` 长度、用完 `rm -P`；本轮实测长度 MYSQL_PASSWORD 24 / S3_ACCESS_KEY 7 / S3_SECRET_KEY 40，
  与 compose 侧 RustFS「access ≥3、secret ≥8 字节」的下限同一量级。
  台账里那句「缺的是那份 `umask 077` 的临时凭据文件」是被这句话作废的旧处方。
  (b) **反证该停容器，不该置空变量**：`module_gate` 判的是「配了没有」而不是「连得上没有」——
  把 `MILVUS_URI` 置空会让用例**安静地 skip**（那是门控正常工作，证不出任何事），
  而 `docker stop kbstepp-rustfs` 让三条真红，红话
  `UpstreamError: 对象存储不可达（建桶失败）` + `HTTPConnection(host='127.0.0.1', port=19030)`
  连接被拒，指向栈而不是断言。**同一条判据的反面是个陷阱**：`.env` 里留 1 字符占位值同样算「配了」，
  于是本应 skip 的用例会去撞 MySQL **1045**——红话长得像凭据错，实际是模板没填。
  (c) `docker start <容器>` 之后**同一套栈复跑即回全绿**（夹具前后各一次 `sp.wipe` 没被打坏），
  所以反证是可逆的一次操作，不必整栈重起。本轮端口读数：MySQL **13337**、RustFS **19030**
  （控制台 19031）、Milvus **19533**（metrics 9094），逐枚 `docker port` 核过。
  对照步 O 那套（13336 / 19020-19021 / 19532-9093）可以看出**偏移量并不统一**（MySQL +1、
  Milvus +1、RustFS +10）——所以「下一栈端口 = 上一栈 + 1」是错的读法，坐标只能现查，
  别按规律推。印证的是另一句：同机多栈靠让开端口，而不是靠停对方。
  (d) **拆栈同批复验了上一条那两条处置，并且同一条陷阱又真踩了一次**（`kbstepp` 那六件已拆净）：
  第一次 `make down-local-stack` 的失败长这样——四条
  `error while interpolating …: required variable … is missing a value: set in .env`，两个 project 的
  down 各退 1 被 `-` 前缀吞成 `(ignored)`，最后可见的却是六条 `volume is in use`。红话指向卷、
  根因是凭据，与上文「但 down 读的也是同一份插值环境」那条的 (a) 记的形状逐字一致，
  **所以它不是一次历史，是一个还活着的陷阱**。
  起因是顺序：用户把 `.env` 里那三枚 1 字符占位改回空白，正好落在「取完读数」与「拆栈」之间。
  处置是把本条 (a) 的取法用在拆栈上（`docker inspect` 拿四枚凭据 + `KB_MILVUS_NETWORK=kbstepp-net`
  一起导出，重跑即全清），读数：`Network kbstepp_default Removed` 与 `Network kbstepp-net Removed`
  两行都在、六枚卷逐枚删除、`grep kbstepp` 在容器 / 网络 / 卷三张表里全空，主栈 `kb-*` 与
  `kbrj-*` 及其 `biz_km_*` / `kbrj_*` 卷、网络 `kbr` 的成员一字未动。
  由此多出一条**顺序**口径而非编排口径：**`docker inspect` 这条取法的生命线是「容器还在」**——
  容器一删，凭据就只剩 `.env` 一个来源，而 `.env` 为空的栈既起不来也拆不掉。所以清 `.env` 占位
  要排在拆栈之后。绕开 compose 直接 `docker rm -f` + `docker volume rm` + `docker network rm`
  是理论上的逃生口（它不插值，因此不吃这个错），**没实测**，别当已验处置用。

**2026-12-14 步 V：主栈能借，但四样前置借不齐。** 复用 `kb-mysql` / `kb-rustfs`（同一台机、同一个
docker socket，凭据同上一条 (a) 的取法、只印长度）——MySQL 24 / S3 AK 9 / S3 SK 13 字节，够跑并发族。
缺的是 `DASHSCOPE_API_KEY`：它只在 `.env` 里，任何在场容器的
`Config.Env` 都不含它（`kb-*` 是依赖栈，业务进程不在里面），而 `kbrj-*` 属另一 worktree **不可借**；
主栈也没有 Milvus 容器（`docker ps` 只有 mysql / redis / rustfs）。按裁决「取不到就回来找用户，
不猜、不用空值硬跑」，于是那一格从 `*_server.py` 档改到第三档（真 MySQL + 真 RustFS，不付
Milvus 与百炼）——改档依据是**四样前置里没有一样在靶子上**，不是省事。运维侧多出一条待办：
主栈 `kb` 库落后 head 四枚迁移（读数与出处见 `docs/progress/p6-round4.md` 的「运维账」），
本轮并发读数用的是另一个库 `kb_p6r4`，
所以那句落后**不影响本轮**，但下次有人拿主栈 `kb` 库跑业务要当心——是否 `make migrate` 由用户定。
**「四枚」是那一格当时的读数，2026-12-19 已过期**：`kb` 仍停在 `0001_initial` 而 head 现量
`0007_auth_session`，差六枚。**这类「落后 N 枚」的计数句在本仓一律换成版本号 + 判据**
（判据 `ls migrations/versions/*.py | wc -l`），因为它每加一枚迁移就静默变旧一格，而没有任何闸读它。

**主栈在册库清单（2026-12-19 P8 第一轮格 7 现量）**。`CLAUDE.md` 现状段那句「判据与逐库
`alembic_version` 在 `rules/environment.md`」到这里才有兑现处——**它指向的那节内容此前不存在**。
现量按三条关键词分别数（补入前）：`grep -c "业务库"` → 0，`grep -c "show databases"` → 0，
`grep -c "alembic_version"` → 1（同批另数 `kb_p7r2` / `kb_p7r3` / `kb_p7r4` / `version_num` 皆 0），
而那唯一一处讲的是一次容量核对
（「22 张表 = 21 模型表 + `alembic_version`」），与「哪几枚库在册、各自到哪一版」毫无关系。
**这条指针是假指针而不是旧读数**：CLAUDE.md 那句话从写下起就没有兑现方，所以它不是「过期」，是「从未成立」。

- 库名判据（只回库名与版本号，口令留在容器环境里不外流；容器寻址按上文 `-H` 那一条）：

  ```
  docker exec -i kb-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -uroot -N' <<'SQL'
  select schema_name from information_schema.schemata
   where schema_name not in ('information_schema','performance_schema','mysql','sys');
  SQL
  ```

  逐库版本要**按库名点出来**：`alembic_version` 只有 `version_num` 一列，没有 `table_schema`，
  所以跨库只能 UNION 或逐个 `-e "select version_num from <库>.alembic_version"`。
  **别顺手 `select table_name`**（CLAUDE.md 已记过这一笔），也别把 UNION 拼法抄进活文档——
  那是量具的一次性形态，抄下来就变成一枚没人再核的口径。

- 2026-12-19 的读数：主库 `kb` 停在 `0001_initial`（未升，升不升由用户定）；`kb_p7r2` 停在
  `0006_im_layer_removed`；`kb_p7r3` 与 `kb_p7r4` 都在 `0007_auth_session`；
  **`kb_p6r4` 与 `kb_p6r5` 已不在**（P6 那两枚 scratch 库由用户删除，同一条读数在
  `rules/migrations.md`「`kb` 停在 `0001`、`kb_p6r4` / `kb_p6r5` 已删」那句）。
  隔离栈 `kbp8w-mysql` 里只有它自带的那一枚 `kb`，也在 `0007_auth_session`。

- **由此得出一条口径**（这一格真正要落的不是那张表，是这句话）：旧 `*_mysql.py` 「跑法」段里的
  库名是**当时取数用的那一枚，不是可复跑的前置**。这批文件自己不建表也不迁移
  （`tests/mysql_race_support.py:mysql8_engine` 只连不建，现量方 `grep -n "command.upgrade\|create_all"` 在那四份里都是 0），
  所以库必须已经在 head——今天满足的只有 `kb_p7r3` / `kb_p7r4`。**别为了让旧句子成立去新建库**
  （建库是用户动作），也别把它读成「这一档跑不了了」：换个已升的库名重跑即可。
  新写的 `*_mysql.py` 走 `tests/test_api_agent_mysql.py` 那个形状——夹具自己
  `command.upgrade(config, "head")` 且显式拒 `kb`（主库），把「库从哪来」从注释挪进代码。

- **2026-12-14 步 X：前置不齐时「只补缺那一员」是允许的，代价写在拆栈那一侧。**
  问答首字探针需要 MySQL + RustFS + Milvus + 百炼四样，主栈只有前两样，于是**单独起
  `docker/milvus.yml` 一个 project**（`-p kbstepx-srv`，自带 etcd / rustfs / standalone）而**不跑**
  `make up-local-stack` 的两 project 全套。百炼那一样由探针自己经 `Settings` 读 `.env`
  （`core/config.py` 的 `env_file=".env"`；测试/进程环境只 export MySQL / S3 / Milvus 三组，
  key 不进任何脚本也不印出）——这与上面步 V 那条「`DASHSCOPE_API_KEY` 借不到」不矛盾：
  借不到指的是**容器 `Config.Env` 里没有它**，而探针是宿主进程，它本来就能读 `.env`。
  三条拆栈读数：(a) **`docker compose ls -a` 才看得出 project 归哪份 config**
  （`docker ps` 只看容器名，`kbstepx-srv-*` 与主栈 `kb-*` 在同一张表里长得一样）；
  (b) **`down` 带 `-p` + `--env-file` 才插得出值**（与上面「down 读的也是同一份插值环境」同一条陷阱，
  这次是在手动 compose 路径上复现），少了它红话指向卷而根因是凭据；
  (c) **`down` 删容器也删网络，但不删命名卷**——那一跑可见
  `Network kbstepx-net Removing / Removed`，而 `kbstepx-srv_{etcd,milvus,rustfs}_data` 三枚在
  `down` 之后仍在 `docker volume ls` 里，要 `docker volume rm` 指名。所以「孤儿只剩网络」那句
  （上文 (b) 那条）**只对 `down-local-stack` 那个不透传旋钮的脚本成立**，直接跑 compose 的孤儿是**卷**。
  拆完三张表核过：容器 / 卷 / 网络里 `kbstepx` 全空，主栈 `kb-*` 与别家 `kbrj-*` 一字未动。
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
- 上面那条是**炸**，还有一种更坏的是**不炸但报错的数**（2026-12-13 复现，量具
  `uv run pytest tests/test_workers_chunk.py --cov=<…> --cov-report=term-missing`）：传**叶子模块名**
  `--cov=kb.workers.hop_chunk` 得到 `82 stmts / 46 miss / 44%`，缺失区间正好是函数体
  （`100-132, 157-190, …`）而 48 条用例全绿——看着像「我的用例没进到 handler」，实际是量具的账；
  同一份代码换 `--cov=kb.workers`（**包名**）或 `--cov=src/kb`（**路径**）都是 `82 / 0 / 100%`。
  所以判据是「按包或按路径，别按叶子模块名」，不是「按模块名一定报错」。**机制未定案**：三种写法
  都指向同一个 `__file__`，为什么只有叶子名把函数体算成未执行我没查（候选是 coverage 对
  module 源的文件匹配与 tracer 的键不一致），只把可观察写下来——按规矩 24，缺证据的就不写成结论。
  实用兜底：单独量一个文件时先跑 `--cov=src/kb` 再 grep 那一行，跨全仓 import 链路会炸就退到包名。
