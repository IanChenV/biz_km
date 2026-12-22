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
# environment · 第 04 片（自动分片，内容逐字搬自 `environment.md`）

> 母文件 `environment.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
  根因是凭据，与 `.claude/skills/kb-local-stack`「拆栈：同一份插值环境、网络残留与 healthy 之后的
  逐依赖真探针」一节 (a) 记的形状逐字一致，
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
- 这批带日期的容器/库读数在 `docs/progress/rules-readings/environment.md`「主栈在册库清单补入前的 grep 现量」一节（2026-12-20 外迁）。

**主栈在册库清单与逐库版本判据**
