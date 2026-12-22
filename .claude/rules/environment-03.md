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
# environment · 第 03 片（自动分片，内容逐字搬自 `environment.md`）

> 母文件 `environment.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **一次性隔离栈是 `make up-local-stack` / `make down-local-stack`**（2026-12-13 落）——它是**两个
  compose project** 而不是一份合并编排，`KB_STACK_PREFIX` 与 `COMPOSE_PROJECT_NAME` **两个都要给**。
  两 project 的容器/卷/网络命名、并跑要同时让开的四个端口与一枚网络名、两份编排为何不能合并、
  以及「端口撞了当场退 125 而网络撞了只打一条 warning 且退码 0」那次不对称读数，逐字在
  `.claude/skills/kb-local-stack`「一次性隔离栈（两个 project 的完整形状）」一节（2026-12-20 格 9 外迁）。
  - 这批带日期的容器/库读数在 `docs/progress/rules-readings/environment.md`「down-local-stack 删卷退 127 那次事故与幂等复跑读数」一节（2026-12-20 外迁）。
- **但 down 读的也是同一份插值环境**——起隔离栈时用了什么环境变量，拆的时候就得带同一套；拆完的
  残留清点判据是**全量** `docker network ls`，前缀 grep 只能主张「本次那些没了」，**不能**主张
  「没有残留」（不传 `KB_MILVUS_NETWORK` 时那张网络的真名是不带前缀的 `kb`，任何前缀判据在它身上
  恒为真）。那次炸出的两条形状、必填插值名单的现量判据、`compose healthy` 之后该打哪几发真探针、
  以及「别在隔离栈里给 `MYSQL_USER` / `MYSQL_DATABASE` 塞别的值」那一格，逐字在同一份 skill 的
  「拆栈：同一份插值环境、网络残留与 healthy 之后的逐依赖真探针」一节（2026-12-20 格 9 外迁）。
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
