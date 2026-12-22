---
paths:
  - "tests/test_compose_env.py"
---
# environment · 第 02 片（自动分片，内容逐字搬自 `environment.md`）

> 母文件 `environment.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
  - 这批带日期的容器/库读数在 `docs/progress/rules-readings/environment.md`「2026-12-08 端到端真跑通的容器与迁移读数」一节（2026-12-20 外迁）。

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
