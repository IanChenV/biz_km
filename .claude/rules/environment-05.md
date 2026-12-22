---
paths:
  - "src/kb/core/config.py"
  - "tests/mysql_race_support.py"
  - "tests/test_api_agent_mysql.py"
---
# environment · 第 05 片（自动分片，内容逐字搬自 `environment.md`）

> 母文件 `environment.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- 库名判据（只回库名与版本号，口令留在容器环境里不外流；容器寻址按上文 `-H` 那一条）：

  命令本体逐字在 `.claude/skills/kb-local-stack`「主栈在册库的清点判据」一节（2026-12-20 格 9 外迁）；
  口令留在容器环境里不外流，容器寻址按上文 `-H` 那一条。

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
  （`kb-local-stack` 同一节 (b) 那条）**只对 `down-local-stack` 那个不透传旋钮的脚本成立**，直接跑 compose 的孤儿是**卷**。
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
