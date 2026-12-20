# rules/environment.md 的带日期容器与库台账读数（2026-12-20 外迁）

正文逐字来自 rules/environment.md，不做改写；约束本体仍住在 rules 里，本文件只是证据本体。

外迁比例记档：移出三块正文共约 1,560 字符，rules 侧净减 1,173 字符（20,454 → 19,281，5.7%）。
比例偏低的原因是这份是几轮里**读数与现行约束绞合密度最高的一份**——多数带日期读数与「不许移」
的约束句同句或同行，按整行逐字搬运拆不开；宁可少移不可丢约束。操作型段落的整体外迁属
kb-local-stack 那一格，不在本册。

### 环境约束 · 2026-12-08 端到端真跑通的容器与迁移读数

来源：`rules/environment.md`「环境约束」一节 Docker Hub mirror 长条目内嵌的一段（2026-12-20 外迁）。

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

### 环境约束 · down-local-stack 删卷退 127 那次事故与幂等复跑读数

来源：`rules/environment.md`「环境约束」一节「一次性隔离栈是 `make up-local-stack` / `make down-local-stack`」长条目内嵌段（2026-12-20 外迁）。

  **`down-local-stack` 的删卷那一步炸过一次 127，且是「`make -n` 全绿、真跑才炸」的老形状**：
  写成 `echo $vols | xargs $(LOCAL_DOCKER_ENV) docker volume rm` 时，xargs 把第一个词
  `DOCKER_CONFIG=/tmp/dockcfg` 当程序名去 exec（env 赋值前缀是 shell 语法，xargs 不解析），报
  `No such file or directory` 退 127——而它前面两个 project 的 down **已经成功**，所以症状是
  「容器网络都没了，卷静默留着」。改成把两个变量挂在 `xargs` 自己身上（由它继承给 docker）。
  幂等两条也真跑过：连跑两次 down 无错；不存在的 prefix 跑 down 退 0 并打印「隔离栈 … 无遗留卷」。

### 环境约束 · 主栈在册库清单补入前的 grep 现量

来源：`rules/environment.md`「环境约束」一节「主栈在册库清单（2026-12-19 P8 第一轮格 7 现量）」段的首段（2026-12-20 外迁）。

**主栈在册库清单（2026-12-19 P8 第一轮格 7 现量）**。`CLAUDE.md` 现状段那句「判据与逐库
`alembic_version` 在 `rules/environment.md`」到这里才有兑现处——**它指向的那节内容此前不存在**。
现量按三条关键词分别数（补入前）：`grep -c "业务库"` → 0，`grep -c "show databases"` → 0，
`grep -c "alembic_version"` → 1（同批另数 `kb_p7r2` / `kb_p7r3` / `kb_p7r4` / `version_num` 皆 0），
而那唯一一处讲的是一次容量核对
（「22 张表 = 21 模型表 + `alembic_version`」），与「哪几枚库在册、各自到哪一版」毫无关系。
**这条指针是假指针而不是旧读数**：CLAUDE.md 那句话从写下起就没有兑现方，所以它不是「过期」，是「从未成立」。

## 格 9 指代修复的移前形态（2026-12-20）

外迁把两条被引用的子项搬进了 `.claude/skills/kb-local-stack`，于是本册里两处「上文」指空。
下面存的是修复前的逐字形态（改的是指代，不是事实），判据仍是
`python3 docs/progress/tools/rules-slim/noloss_check.py environment.md`。

```
  根因是凭据，与上文「但 down 读的也是同一份插值环境」那条的 (a) 记的形状逐字一致，
  （上文 (b) 那条）**只对 `down-local-stack` 那个不透传旋钮的脚本成立**，直接跑 compose 的孤儿是**卷**。
```
