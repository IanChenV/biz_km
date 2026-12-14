# 进度台账（索引）

每完成一步就更新台账，**和该步的代码在同一个提交里**。理由不是礼貌：本仓的跨层规矩要求
「已实测」与「未验证」分开写清（CLAUDE.md 与记忆 `verification-claims-must-be-scoped.md`），
而一个会话的上下文会压缩、压缩后能留下的只有落进仓库的字。没有这份台账，下一步开工时只能靠
上一轮提交信息反推「做到哪儿了」，那是最容易被读错的形状。

2026-12-13 起本文件**按轮次拆开**（原单文件 1693 行，读一次要滚过四轮）：这里只留索引、
状态词与阶段路线，逐轮明细在 `docs/progress/`。

## 去哪一份里读

| 文件 | 内容 | 行数级别 |
|---|---|---|
| `progress/p6-round4.md` | **已整轮收口**（P6 第四轮 并发族 + 作业进度读端；第五轮尚未开册，基线数暂看这一份）步表、步 T 的三节读数（含一次被实测否证的归因）、步 U 的五节读数（含那半截锁序）、步 V 的四节读数（next-key 独立成立、`next_ordinal` 那句未写出的前提、1213 的反序者是 PARSE 自己、并发上传的两篇同摘要）、步 W 的两节读数（第十枚端点落地 + **规矩 11 那句在真 MySQL 上被否证**）、步 X 的三节读数（首字节与 meta 帧逐字相同 + **首字节不能按 INSERT 次数归因** + 三态退码各一发）、**步 Y 的闭环清单（含规矩 11 债的逐处判定与那 15 处未兑现出处标签）**+ teardown 三张表、未验清单与两处档位偏离 | 八百级 |
| `progress/p6-round3.md` | P6 第三轮（查询侧端点）步表、步 N~S 读数、未验清单 | 五百级 |
| `progress/p6-round2.md` | P6 第二轮步表（A~M′）、本轮已拿到的读数、四处口径归口、仍未验证 | 二百级 |
| `progress/p6-round2-readings.md` | P6 第二轮的逐步读数流水（步 E ~ 步 L） | 七百级 |
| `progress/p6-round1.md` | P6 第一轮（地基轮）六笔明细 | 五十级 |
| `progress/p0-p5.md` | P1~P5 与 Agentic 一轮的逐轮明细 | 一百五十级 |

新写一轮就新开一份，别往既有文件末尾追加——「一轮一份」是这次拆分的目的，
追加会让它重新长成滚不动的那一个文件。基线数（passed / skipped / 覆盖率）写在**当前轮**
那份里，不写在这里。

## 状态词

| 词 | 含义 | 判定标准 |
|---|---|---|
| 待办 | 未开工 | —— |
| 进行中 | 有人在改 | 只允许一格是它 |
| 已交付 | 代码 + 用例落住，`make lint` / `make type` / `make test` 全绿 | 变异复验可选 |
| 已真跑 | 在**真依赖**上拿到读数（真 MySQL 8.4 / 真 Milvus standalone / 真 RustFS） | 必须在**当前轮那份文件**里写下读数 |
| 已推迟 | 本轮刻意不做，附理由 | 理由必须指名属于哪一轮 |

「已交付」不等于「已真跑」——桩件与 Milvus Lite 全绿不构成服务端结论。这两栏分不开，就是
「门禁全绿但线上第一次跑就炸」的来源。

---

## 历史轮索引

细节写进 `.claude/rules/*.md` 与 `docs/progress/` 下的逐轮明细，这里只留一行「能不能信」：

| 轮 | 一句话 | 真跑层级 |
|---|---|---|
| P1 数据模型 | 21 张表 + 0001/0002/0003 三次迁移，离线双流对拍 | 空库真执行过 0001→0003（MySQL 8.4） |
| P2 解析 IR | 五类格式 → 结构化 IR，四条契约 + 大量留痕告警 | 真文件样本部分未覆盖（自写自读风险已记） |
| P3-1 分块 | 纯函数层 + 金标准指纹 | 桩件级 + token 标定已拿真读数（中文高估、ASCII 低估） |
| P3-2 入库 | MySQL 半边 + 向量半边 + EMBED handler | embedding batch 上限 20 与 `dimensions` 七档已真量 |
| P3-3 ACL 物化 | `document_acl` 的唯一生产者 + 主链路端到端 | 撤销可见性窗口已在真 standalone 量过（Bounded 约 0.2s） |
| P4 检索与生成 | dense+BM25→RRF→重排→带角标答案 + 流式预算 | 两条重排路由逐位同分已真量；`enable_thinking` 真生效已量 |
| Agentic 一轮 | LangGraph + 四道闸 + 审计 + MCP 桥 | tool_calls / `parallel_tool_calls` 已真量；判官仅一次形状读数 |
| P5 评测与可观测 | 唯一发射器 + 三把尺子 + 金标闸 + 对账 | 五处 `query` 显式 `Strong` 是服务端真跑炸出来的 |
| P6 一轮 | 进程入口 + 身份接缝 + 一条同步 DB 通路 + `/readyz` | 隔离栈真跑清单已执行（炸出「退 2 兜不住库连不上」） |
| P6 二轮 | 导入链路 | 步表在 `progress/p6-round2.md`：A~M 已交付、M′ 待办。A~K 的口径仍建立在替身级上（SQLite 文件库 + 内存桶 + 注入的身份头 + 注入的模型名与切分配置）——那是形状证据，没被步 L 替换掉；**步 L 补的是同一套形状在真 MySQL 8.4 + 真 RustFS + 真 Milvus v2.6.8 standalone + 真百炼 embedding 上的读数**（整链跑通三次、`rejected` 落真库、`ir_size_bytes` 三方对拍、真进程 readiness），并发族当时整体未跑（用户裁决排除，属 B 族；**B 族的读数已在第四轮拿到**，见下面 P6 四轮那行） |
| P6 三轮（六格交付完） | 查询侧端点：`POST /v1/search` + SSE `POST /v1/chat/stream` + `qa_message` 落库 + `acl_grant` 写端 + 去重契约改写 | 步 N 六格真读数（探针两通退 0，据此切 `LLM_MODEL`）、步 O 与步 P 各在一次性隔离栈上真跑（真 MySQL 8.4 + 真 RustFS + 真 Milvus v2.6.8 standalone + 真百炼 embedding / 生成，问答那一发真出图、`[1]` 可回溯、JSON 列落 `[]` 不落 `NULL`）；**步 Q 的三枚授权写端已交付且已真跑**（替身级 46 条 + 层界闸 3 条，角色闸第一次读 `user.role`；
`tests/test_api_acl_server.py` 三条于 2026-12-14 步 S 在真栈跑绿——`GRANT_ADDED` / `GRANT_REVOKED`
第一次落真库并被 worker 领走，撤后 `acl_version` 逐字回到加前那个数。**那一跑炸出一个真 bug**：
`add_grant` 把索引侧复合串写进 `acl_grant.principal_ref`，症状是「授权加了永不上效」而非报错，已修）。**步 R 的去重契约改写已交付**（判据未动、九键未减、命中支四列回 `null`；替身级，真 MySQL 未跑）；
**步 S 整条已交付**（2026-12-14 分两通：rules 回填 + 三条 AST 闸各红一次；真栈三条 3 passed + 反证真红；
teardown 复核拆净 `kbstepp*` 的六件容器 / 两枚网络 / 六枚卷，主栈与别家不受影响）；
并发族与 TTFB 当时整族未跑（裁决排除，属下一轮 = 第四轮） |
| P6 四轮（五格交付完） | 并发族真依赖读数 + 作业进度读端 | **步 T 已交付且已真跑**（2026-12-14，scratch 库 `kb_p6r4`，两文件各 4 passed）：三个真子进程并跑一个队列第一次证「没有一条 job 被领过两次」（claimed 16/18、空手 2、未领 8 == 余量 6 + 空手 2 那条闭合等式）；SIGTERM 退 0 + `stop_reason=stopped`、被 SIGKILL 的死行留在 `running` 且回收**不涨 attempts**、库不可达时**退 0 而账上 1 次故障**——三句纸面主张各有真进程读数；双持有者心跳四格（多拍 5/侧、易主后旧持有者被**谓词**而非时钟守卫挡下、冒名者零写入、混两把时钟的 `ValueError` 分诊）。**顺带否证一次归因**：并跑空手不是 `kind IN` 降级计划造成的，是聚簇索引全扫时 `FOR UPDATE` 锁住全表（`performance_schema.data_locks` 直接数到 ×11 条记录锁），不丢作业、只白睡一轮——治不治是独立一轮。**步 U 已交付且已真跑**（2026-12-14，`tests/test_ingest_hop_race_mysql.py` 8 格 9.9s +
`tests/test_storage_rustfs.py` 第 14 格 2.1s）：两跳都不取 `FOR UPDATE`，实测**不取锁不等于不阻塞**
（1205 等满 2.03s / 2.02s，生产默认 50s）；状态谓词挡住的是**倒退而不是等待**（UPDATE 匹配 0 行、
库里一个字节都不是输家写的），但 `_write_ir_columns` 的回读在真库上把 `status_advanced` 报成
`ir_not_ours`——**规矩 10 的实测例外，顶替发生在读视图层不在分支层**，只记账不改判据；
租约易主那格 `LeaseLostError` + 赢家覆盖同一对象 + 下游只剩 `chunk:36:a2`（attempt 段第一次有真库读数）；
**最硬的一格炸在未成文的锁序上**：一条未提交的子行 INSERT 会在父行上取隐式锁，于是从没写过
`document` 任何一列的 PARSE 事务挡住了 `UPDATE document`（2.05s；回滚后同句 0.025s），
外键全集七条且 **`document ↔ document_version` 互为父子**——后果是「桶新字节 + 库旧摘要 ⇒ `load_raw` 恒 409」
的分叉而非死锁，今天产不出；`write_chunks` 交错分三层（先 1205 → 陈旧读视图才 1062 → 重放全复用
`reused=2/inserted=0`），按裁决**只测不修**。**步 V 已交付且已真跑**（2026-12-14，三文件 4+6+3 passed +
`test_ingest_hop_race_mysql.py` 第 9 格）：1213 环形等待**量到了**，而反序的写者是 PARSE 自己
（`victim='activation'`、两支都远小于 2s 超时 ⇒ 死锁检测生效而非各等满 1205）；next-key 那句单独也成立；
`next_ordinal` 那句「锁是正确性来源」缺的前提被量出来（视图先建立照样撞 1062）；并发同摘要上传 →
**两篇文档、两条 PARSE 键、全程零报错**。**步 W 已交付且已真跑**（2026-12-14，第十枚端点
`GET /v1/jobs/{job_id}`，替身级 27 passed + 真 MySQL 6 passed / 1.61s）：炸出规矩 11 那句
「枚举脏值抛裸 `LookupError` ⇒ 500」**只对 SQLite 成立**，真 MySQL 静默折成空串——按「量到主张不成立
就改文档」处理，症状已收窄、修法不变。**步 X 已交付且已真跑**（2026-12-14，TTFB 真量具
`kb.tools.probe_first_token` 两文件 + 78 条离线用例，`chat.py:256` 那一支从「代码顺序保证」升成
「用例保证」；`src/kb/api/chat.py` 一字未改、三张 AST 配额表一字未动）：真上游三通拿到退 0/1/2 各一发，
**首字节与 meta 帧逐字相同**（0.053~0.287s），首个带正文 delta 1.298~1.866s；`--reuse-session`
**否证了「首字节可按 INSERT 次数归因」**——续聊少写一行会话行，首字节分不出高低，措辞据此改窄。
**步 Y 已交付**（2026-12-14，零新真跑——它是文档闭环）：`docs/api.md` 那条「并发族按裁决整族排除」
改口为「已拿到读数 + 未量三件点名」，rules 四处回填（`acl.md` / `indexing.md` / `workers.md` 那处
自相否证 / `environment.md` 的拆栈新读数），README 五处过期断言（含「仍未跑过的是并发那一半」），
`CLAUDE.md` 现状段补步 X 与两处判定；**规矩 11 的批量同步债逐处清完**（28 处候选：26 改、
2 判不动，`src/` 18 文件用「置空 docstring 后比 AST 转写」机器证明零行为改动，
门禁复跑 5300 passed / 15 skipped），并在复核里**剥掉 15 处未兑现的出处标签**
——那批改写把「真库读数」挂在了只量过 `ingest_job.status` 之外的列上。**teardown 三张表核过**：
本轮前缀 `kbstep*` 零残留，`rustfs-meta` 经 `docker inspect` 判为 2026-12-08 的既有容器（不是残留）。
**一件交给用户裁**：scratch 库 `kb_p6r4` 是本轮读数的证据本体且**住在主栈 `kb-mysql` 里**，
不随任何一轮拆栈消失，本轮未删（授权只含核残留与临时产物 `rm -P`）。 |

---

## 阶段划分

P0 基座 → P1 数据模型 → P2 解析 IR → P3 分块/向量化/入库 → P4 检索与生成 →
P5 评测与可观测 → P6 后台与 REST API → P7 企微登录与通讯录 → P8 企微机器人入口。
后续路线图（知识治理闭环、反馈进排序、钉钉/飞书身份映射）尚未 task 化。

P3 起分轮推进，逐轮明细：`progress/p0-p5.md`（P1~P5）、`progress/p6-round1.md`、
`progress/p6-round2.md` + `progress/p6-round2-readings.md`、`progress/p6-round3.md`、
`progress/p6-round4.md`（当前轮）。
