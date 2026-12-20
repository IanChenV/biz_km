---
name: kb-local-stack
description: 在本机起依赖、或要跑一次隔离栈做真跑验收时使用。含 up-local 的两个前置条件、mirror 与 Docker Hub 不可达的绕行、KB_STACK_PREFIX/COMPOSE_PROJECT_NAME 隔离、一次性隔离栈（两个 compose project 的命名与并跑读数）、teardown 的插值陷阱与全量网络清点、healthy 之后逐依赖的真探针、主栈在册库与逐库版本的清点判据。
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

## 6. 一次性隔离栈（两个 project 的完整形状）

以下逐字来自 `.claude/rules/environment.md`「环境约束」（2026-12-20 格 9 外迁），rules 只留下
「两个变量都要给」与「并跑要让开四个端口和一个网络名」这两句约束。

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

## 7. 拆栈：同一份插值环境、网络残留与 healthy 之后的逐依赖真探针

同样逐字来自 `environment.md`。承重的两句（拆的时候要带起栈时那同一套变量、清点要跑全量
`docker network ls`）留在 rules 里被注入，剩下的现场形状与判据命令住这里。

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

## 8. 主栈在册库的清点判据

逐字来自 `environment.md`「主栈在册库清单与逐库版本判据」一节。只回库名与版本号，
口令留在容器环境里不外流；容器寻址按上面第 1 节那条 `-H` / `DOCKER_HOST` 口径。

  ```
  docker exec -i kb-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -uroot -N' <<'SQL'
  select schema_name from information_schema.schemata
   where schema_name not in ('information_schema','performance_schema','mysql','sys');
  SQL
  ```
