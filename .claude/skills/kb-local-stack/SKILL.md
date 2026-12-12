---
name: kb-local-stack
description: 在本机起依赖、或要跑一次隔离栈做真跑验收时使用。含 up-local 的两个前置条件、mirror 与 Docker Hub 不可达的绕行、KB_STACK_PREFIX/COMPOSE_PROJECT_NAME 隔离、健康检查判读与 teardown 清单。
---

# 本机起依赖（步骤）

事实与踩坑记录在 `.claude/rules/environment.md`，本文件只写命令序列与判读。

## 1. 起栈

```bash
make up-local SVC="mysql redis"     # 走 docker/mirror.override.yml
make ps-local                        # 看健康检查
make down-local
```

`make up` 用官方镜像名，**本机 Docker Hub 不可达**，别用它。mirror 前缀不能写进
`docker-compose.yml`（会让部署侧拉到第三方仓库的副本），所以它只在 override 里。

`up-local` 需要两个前置条件，缺任何一个的报错都长得像凭据或网络问题：

- `DOCKER_CONFIG=<只含 auths 与 cliPluginsExtraDirs 的目录>` —— 绕开 `credsStore: desktop`
  （本机 `docker-credential-desktop` 不在 PATH）。缺它的形状是 `unknown command`。
- 显式 `DOCKER_HOST=unix://.../.docker/run/docker.sock` —— 覆盖了 `DOCKER_CONFIG` 就没有
  `currentContext`。`-H` 是 `docker` 的**全局旗标**，必须在 `compose` 子命令**之前**；
  用环境变量最省事，三个目标共用同一口径。

## 2. 隔离栈（并行轨道或做真跑验收时必用）

```bash
KB_STACK_PREFIX=kbp6 COMPOSE_PROJECT_NAME=kbp6 \
KB_MYSQL_PORT=13316 KB_REDIS_PORT=16386 \
make up-local SVC="mysql redis"
```

三条必须一起记的口径：

- **`COMPOSE_PROJECT_NAME` 与 `KB_STACK_PREFIX` 两个都要给**。命名卷的前缀来自 project name，
  只给 `KB_STACK_PREFIX` 会让两个 mysqld **共挂同一个 `biz_km_mysql-data`**——比端口冲突严重得多：
  端口冲突当场报错，共卷是静默把两份口令与两批库并成一个，故障推迟到 1045 且分不清是谁写的。
- **`SVC` 挡不住整文件插值**：compose 先插值整个文件再筛服务，所以 `.env` 里为空的那对 S3 值仍会
  被 `:?` 守卫炸出来（`required variable …`）。处置是给一次性假值让插值过，**别为此放松那个 `:?`**。
  同一句错在 teardown 之后跑 `docker compose ps` 时还会再撞一次——那是守卫在位，不是栈坏了。
- **容器名与端口现在是旋钮**，不设变量时对外形态一字未改。写死 `container_name` 时已退出的容器
  照样占名，并跑直接 Conflict。

## 3. 健康检查怎么读

mysql 的检查是**用应用账号真连一次指定的库**，不是 `mysqladmin ping`——后者不带凭据也退出 0
（输出 Access denied 但服务在说话就算健康），于是「卷里是旧口令、`.env` 换了新口令」这种漂移会让
容器照常 healthy，故障推迟到应用报 1045。实测新检查约 90s 转 `unhealthy`，旧检查 30s 就 healthy。

`make ps-local` 期望同时看到 `Up (healthy)`。redis 也补了 `redis-cli ping`，否则验不出
「进程活着但服务不可用」。

## 4. 真跑验收的最短序列

```bash
make migrate && uv run alembic check          # 见 kb-migration-change
uv run python -m kb.processes.worker --max-rounds 1
uv run uvicorn kb.main:app --port <临时端口>   # 打 /readyz 与 /v1/whoami
```

读退出码时要记住那条真跑炸出来的事实：**`0` 只说「跑过循环且没被故障预算判死」**，它兜不住
「MySQL 连不上」（`create_engine` 是惰性的）。要说库通不通得看 `failures` / `last_failure`。

## 5. Teardown

```bash
KB_STACK_PREFIX=kbp6 COMPOSE_PROJECT_NAME=kbp6 make down-local   # 同一套 config/host
docker volume rm kbp6_mysql-data kbp6_redis-data                  # 命名卷要单独删
```

- `down-local` 必须与 `up-local` 用同一套 `DOCKER_CONFIG` / `DOCKER_HOST`，否则停的是另一个上下文。
- 删自己前缀的卷，**不要**碰共享栈（`kb-mysql` / `kb-redis` / `kb-rustfs` 等）；收尾后
  `docker ps` 复核它们还在跑。
- 用完 `docker ps -a` 看有没有 `Exited` 的自己前缀的容器留着占名。