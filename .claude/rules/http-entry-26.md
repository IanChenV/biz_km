---
paths:
  - "tests/test_app.py"
  - "src/kb/api/ops.py"
  - "src/kb/api/audit.py"
  - "tests/test_api_audit.py"
  - "src/kb/services/ops/reads.py"
  - "tests/test_api_audit_mysql.py"
---
# http-entry · 第 26 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **加一枚端点的连带必改七件，本格落点**：会红的三件全落（`_CALLS` 两发、小节集合对拍、
  成功码那一行）；**第 3 与第 6 件这次是有对象的**——`docs/api.md` 文末「本轮未交付」里
  确实挂着「审计查询」那一格，交付当天必须摘（问答历史那一格从未写过，所以那一轮那两件是空的）。
  第 7 件**零新码**：五枚可达码全部复用（`unauthorized` / `session_expired` / `permission_denied` /
  `validation_failed` / `internal_error`），两张错误码表因此一字未动。
  第 5 件（`live` 夹具补 seed）多了一个前例没有的动作：夹具需要**第二枚身份**而不是把主用户升档——
  主用户 `alice` 是 `kb_admin`，对审计端点必 403，而字段表闸要求 200。
  解法是 seed 一枚 `watcher`（`UserRole.AUDITOR`）并用 `_CALLS` 那条 `extra_headers` 顶掉身份头
  （该字段此前从没真的顶过身份，本格第一次）。**不升 `alice` 的档**：那会污染名册与授权那一族
  的闸前态，把两族用例变成同一族。
- **零新提交点，且新文件不在配额表里正是想要的行为**：`tests/test_app.py::_COMMIT_QUOTA` 按
  `.get(relative, 0)` 取值，`api/audit.py` 不在表内因此配额恒 0（变异复验：往列表端点塞一处
  `session.commit()` ⇒ `tests/test_api_audit.py` 与 `tests/test_app.py` **各红一发**，
  红话逐字点名「提交了 1 次，配额是 0」）。**别给它补表项**。
- **状态：替身级 + 真 MySQL 两档已跑**。`tests/test_api_audit.py` 现量 **75 passed**（40 发函数经参数化展开），
  跑在文件库 SQLite + `TestClient(raise_server_exceptions=False)` 上；
  `tests/test_api_audit_mysql.py` 现量 **17 passed**（2026-12-20，主栈 scratch 库 `kb_p7r3`，
  `alembic_version` = head，服务层直调不经 HTTP，跑法与逐格读数在
  `docs/progress/p8-round2.md` 格 6）。**仍欠真浏览器与真进程栈两档**，不是这一档。
  **那一档本来要证的那件事已量到，且比立项那句更宽**：`utf8mb4_0900_ai_ci` 的**大小写折叠**
  不止打在 `request_id` 的等值过滤上，也打在 `action` 过滤器上——只差大小写的两笔请求在
  详情页**并成一条轨迹**（现量 2 行），`main.py` 的 `_REQUEST_ID_SHAPE` 允许大写且不抹平，
  读侧**刻意不挡**（挡它要在读侧造第二份 id 判据）。本节原先挂的那笔「没测也没挡」的欠账因此改为
  **「已测、仍未挡，且真数据上今天没撞上」**（`kbp8w.kb` 现量 23 行账、折叠并键 0 枚——
  那是读数不是保证）。**同族反着来的一条立项没料到**：`0900_ai_ci` 是 **NO PAD**，
  尾随空格**不**参与折叠，所以 `"auth_login "` 与 `"auth_login"` 是两个值——
  `reads.py` 口径五那句「判空白用 strip、进谓词用原值」在真库上成立，但**理由不是折叠会吃掉空格**。
  **另外三件只在真库上有载体**：① 角色闸读的 `user.role` 是**真 ENUM**（本表无 ENUM 不等于本档无 ENUM
  可证），三档读数 = 成员外串严格模式 1265 / 非严格静默折成空串 → 闸 `unrecognized_role` 而不是 500、
  `'AUDITOR '`（大写带尾随）**收下并落成声明拼写 `auditor` 而后放行**，`' auditor'`（前导）被拒——
  **ENUM 成员解析吃尾随不吃前导，与串等值的 NO PAD 方向相反**；② 操作人被删时 `actor_id` 被
  `SET NULL` 抹平而**账仍然列出**（软删列不在本表，级联边在 `user` 那一侧）；
  ③ 两条 `EXPLAIN`：列表走 `ix_audit_log_tenant_created_at` + **`Using filesort`**
  （**否证**了 `reads.py` 口径二原先预测的「主键倒扫」），轨迹走 `ix_audit_log_request_id`
  而**租户键不在索引里**（回表后 `Using where` 再筛），跨租户同名 id 会被扫到只是不交出。
  **计划读数与库版本、行数规模绑定**（5 行时优化器确实改挑主键倒扫），换版本要重读而不是改断言。
- **「同一批写入落在同一秒」不许当断言，那是拿墙上时钟当夹具**（2026-12-24 P8 第三轮格 35 现量，
  载体是 `tests/test_api_audit_mysql.py` 的 R3a 那一发）：`server_default=now()` 不带 fsp ⇒ 每一行都是
  整秒，于是「三次连续写同秒」在多数通里成立、在**跨过一次秒跳**时交回两个不同的秒。它红了不会指向
  任何代码变更（同一份 mysql 代码在 `main` 那一通绿、在 PR 那一通红），而它只在真库档出现，
  本机默认 skip ⇒ **本地读不到**。要证「按 `created_at` 排无法定序、唯一 tiebreak 是 `id`」，
  并列那一格改由**显式同值写入**造（两行刻同一枚整秒，读回来相等），与时钟无关；
  「按秒排会漏行」那一族的闸由翻页断言承担。**同一份文件的模块头早就禁止过这个形状**
  （R3b 那句「不钉钟面串：钟面随跑的时刻漂，钉死它等于埋一发偶发红」）——所以这一格的教训不是
  「新坑」而是**同一份文件内两处口径不一致**：写下禁令的那格与写下断言的那格没有互查。
  **那句写作「三周前」的沿革是假的**（2026-12-24 格 40 §9 现量否证：禁令与那条断言在
  **同一次提交**里并排写下，文件首通 `cd2bc8c` 落在 2026-12-20，距格 35 四日）。
  **改口后教训更硬**：不是「旧禁令没管住后来的改动」，而是「同一格交付里，写禁令的那只手与
  写断言的那只手没互查」——所以复扫这类坑要按**形状**扫，不能按「这段是不是新写的」扫。
  逐格读数与变异归因在 `docs/progress/p8-round3.md` 格 35、格 40 §9。
  **同族第二次兑现（2026-12-24 格 40 §9，载体是同文件的 R3b 那一发）**：禁令原文管的是
  「同一批写入落在同一秒」，而漏网的形状是**钉两枚钟面之差**——`test_the_server_clock_follows_the_session_time_zone_not_utc`
  原先断言 `now()` 与 `utc_timestamp()` 的差**恰好** 8 小时，两枚都是整秒，于是**跨过一次墙上秒**
  就回 `28801` 而红（CI 首红，run `51560833138` 的 `integration` 那一枚 job；同 run 另外三门绿）。
  它与 R3a 那一发不同因但**同族**：差的来源仍是两次取数的墙上时刻，不是同一条语句里的常量，
  所以「把 8 小时改成 8±1 小时」是**把断言改松**而不是修坑。**修法是拆成四格互不顶替**：
  ① 默认连接上 `now()` 与 `utc_timestamp()` 在同一条语句里逐字相等（前提格，红话指向容器时区旗标）；
  ② 拨了会话时区后，**同一条语句**里两枚时钟的差恰好 8 小时（这一格不放宽，它就是要证的事；
  **且锚点必须取在 commit 之前**——`NullPool` 下 commit 即关连接、`time_zone` 复位成 `SYSTEM`，
  放 commit 之后会把这格恒判成差 0 小时而**红在错误的地方**）；
  ③ 库里两行落款的差 = 8 小时 + delta，delta 落在「0 到（两次 `utc_timestamp(6)` 量出的墙上秒区间
  + 1 秒）」之内——**界由量出来的区间推，不写死秒数，且判方向**（取绝对值连偏移正负都不判）；
  ④ 读端交出的就是库里那个裸值（逐字格，取代原先那句与③重复的「读端差仍为 8 小时」）。
  **一句要留着的元教训**：禁令与其违反者住在同一份文件，而写下禁令的那格**没读过**对面那格——
  所以复扫这类坑要按**形状**扫（「有没有把墙上时钟的差当常数钉」），按**字面**扫（找「同一秒」）
  会漏掉同族的下一个载体。逐发变异读数（含一发「注入 1.2 秒使旧恰等式必红而新界仍绿」的确定性
  复现）在 `docs/progress/p8-round3.md` 格 40 §9。
### 运维快照读端一族（2026-12-21 P8 第二轮 格 8：`api/ops.py` + `services/ops/reads.py`）

一枚只读端点 `GET /v1/ops/metrics`，把八张账目表（`ingest_job` / `knowledge_base` / `document` /
`document_version` / `chunk` / `qa_message` / `audit_log` / `user_session`）聚合成一次五区快照。
零迁移、零新依赖、零新配置字段、**零新提交点**（`api/ops.py` 与 `services/ops/**` 都不在
`_COMMIT_QUOTA` 表里，故配额恒 0；**别给它们补表项**——补表项 = 批准，而读端不需要批准）。
七条读侧口径的 canonical 在 `services/ops/reads.py` 模块头，本节只收跨层的、写错会静默出错的几件。
- **第七枚角色闸，也是第一次「成员相同而常量分开」**：`require_ops_reader` 放行
  `{auditor, super_admin}`，与 `_AUDIT_READER_ROLES` **成员相同而常量独立**（共享的是判定
  `guards._require_role`，不共享裁决——哪天要放开 `dept_admin` 看运维而不看审计，共用常量会两处
  一起放开且没人报错）。判据按话术常量数：`grep -c "^_NOT_.*_MESSAGE = " src/kb/services/acl/guards.py`。
  「读端不设角色闸」那条口径**第二个反例**（第一个是审计读端）：本出口读的是全租户的作业、
  问答与账目，租户边界在这里挡不住「同租户里一个 `member` 看整条运维链」。
