# rules/acl.md 的带日期读数与沿革抄录（2026-12-20 外迁）

正文逐字来自 rules/acl.md，不做改写；约束本体仍住在 rules 里，本文件只是证据本体。

### ACL 判定只有一处（口径与范围） · 沿革：那句里原本列着的「机器人入口」随三家 IM 作废摘掉

来源：`.claude/rules/acl.md`「ACL 判定只有一处（口径与范围）」一节，沿革抄录/带日期读数，2026-12-20 外迁；祈使句与现行判据仍留在 rules 原位。
（这一句里**原本还列着「机器人入口」**，随 2026-12-15 三家 IM 整族作废一起摘掉——
入口没了，「一律调它」这条没有松动。`SessionChannel.ROBOT` 那枚取值因声明序在中间**不可摘**，
判据与那句「无生产者但仍留在原地」写在 `rules/migrations.md` 的 ENUM 一族里。）

### ACL 判定只有一处（口径与范围） · 沿革：2026-12-15 之前四张表「零生产写者、四处读」的形状

来源：`.claude/rules/acl.md`「ACL 判定只有一处（口径与范围）」一节，沿革抄录/带日期读数，2026-12-20 外迁；祈使句与现行判据仍留在 rules 原位。
  沿革留着读：2026-12-15 之前这四张表的形状是「**零生产写者、四处读**」，
  原计划的第一批写者长在已作废的通讯录同步里；那句「四张表零写者」当时还有一处独立错——
  第四张 `external_identity` 已被 `0006_im_layer_removed` 整表 DROP，它从来不在那四张里。

### ACL 判定只有一处（口径与范围） · 沿革：C’ 那一刻 super_admin 建不出来与 D’ 兑现那枚兑现方

来源：`.claude/rules/acl.md`「ACL 判定只有一处（口径与范围）」一节，沿革抄录/带日期读数，2026-12-20 外迁；祈使句与现行判据仍留在 rules 原位。
  **（2026-12-17 D' 兑现了那枚兑现方：`make bootstrap` 建的就是 `super_admin`，
  于是「可信身份」这一半从「建不出来」换成「**要人手工跑一次才建得出**」——
  差别不是自动化程度而是**谁有资格建**：引导要的是 MySQL 直连权而不是 HTTP 身份，
  所以下面那条「有写端但有数据是两件事」在这里多了一格：连「有数据」也要人现场制造一次。）**

### ACL 判定只有一处（口径与范围） · 2026-12-15 ORM 构造点判据读数（六行全 0）

来源：`.claude/rules/acl.md`「ACL 判定只有一处（口径与范围）」一节，沿革抄录/带日期读数，2026-12-20 外迁；祈使句与现行判据仍留在 rules 原位。
- **2026-12-15 读数**：六行全 0，`insert(` 兜查也 0（⇒ 组织与标签两半都没有生产者）。

### ACL 判定只有一处（口径与范围） · 2026-12-17 步 D’ 构造点判据复跑逐行读数

来源：`.claude/rules/acl.md`「ACL 判定只有一处（口径与范围）」一节，沿革抄录/带日期读数，2026-12-20 外迁；祈使句与现行判据仍留在 rules 原位。
- **2026-12-17 步 D' 复跑（同一条判据，一字未改）**：`User( 2`、`Department( 2`、
  `DepartmentClosure( 3`、`DepartmentMembership( 0`、`Label( 0`、`LabelAssignment( 0`，
  `insert(` 兜查**仍是 1**。三处增量全部来自 `services/roster/seed.py`
  （逐条点名：`users.py:_insert_user` + `seed.py` 建号那一发；`departments.py:create_department`
  + `seed.py` 根节点；`departments.py:_write_closure` 两处 + `seed.py` 的自反行——
  **别把那个 3 读成「三处写者」**，它是两处一函数 + 一处新模块）。

### 名册写端不派发 · 步 C’ 初稿「部门树不回 path 也不分页」的否证记录

来源：`.claude/rules/acl.md`「名册写端不派发」一节，沿革抄录/带日期读数，2026-12-20 外迁；祈使句与现行判据仍留在 rules 原位。
    **本条初稿写的是「不回 `path` 也不分页」并说「读满 `DEFAULT_QUERY_PAGE_LIMIT` 即抛那条在用户列表那一侧」——
    两句都被现量否证，且第二句错得比「记错模块」更结构**：`DEFAULT_QUERY_PAGE_LIMIT` 住在
    `vectorstore/client.py`，是 Milvus 单次批量与分页读的上限（一万六千三百八十四），
    **它从来不是 SQL 侧的闸门**。判据 `grep -rn DEFAULT_QUERY_PAGE_LIMIT src/` 命中只在
    `vectorstore/`、`services/indexing/acl_sync.py`、`tools/reconcile_index.py`，
    而 `services/roster/` 与 `api/roster.py` 零命中。名册的天花板是那个查询参数，不是规矩 12。
    ——把规矩 12 那句「分页读满即抛」顺手安到任何一枚新读端上之前，先量它到底住在哪一侧。

### 名册写端不派发 · 步 C’ 初稿「pepper 四列判据」以偏概全的否证记录

来源：`.claude/rules/acl.md`「名册写端不派发」一节，沿革抄录/带日期读数，2026-12-20 外迁；祈使句与现行判据仍留在 rules 原位。
    **本条初稿只给了一列的判据却主张四列的结论**，那是「计数不带判据」的另一种犯法：
    一条按 `phone_digest` 扫的 grep 永远扫不到 `avatar_url`。

### 文档授权的写侧 · 2026-12-14 步 S 真栈：RELEASE SAVEPOINT 后外层事务仍在的读数

来源：`.claude/rules/acl.md`「文档授权的写侧」一节，沿革抄录/带日期读数，2026-12-20 外迁；祈使句与现行判据仍留在 rules 原位。
  **2026-12-14 步 S 真栈落到位**（真 MySQL 8.4 / InnoDB）：注入「真 dispatch 跑完再抛」后
  grant 0→0 行、作业 +0、无 pending ACL 作业；撤净后重发拿到 grant 21 / 作业 85 作正对照，
  所以那句「零行」不是写路径本身坏了。而「两行一起回滚」这件事真做到了，就是
  `RELEASE SAVEPOINT` 之后外层事务仍在（未被隐式提交）的**间接**读数——用例断的是行不在，
  不是 `in_transaction`。

### 文档授权的写侧 · 2026-12-14 步 V 两层保护的逐格真库读数

来源：`.claude/rules/acl.md`「文档授权的写侧」一节，沿革抄录/带日期读数，2026-12-20 外迁；祈使句与现行判据仍留在 rules 原位。
  - **生产通路上串行的是父行锁**——同键两发 `add_grant`，后发那支等过先发那支的提交（实测等 0.61s，
    下界是持锁 0.6s），落 `already`、`job_id is None`、库里一行、键恰一条
    `acl_recompute:grant_added:{doc}:grant:{id}`。⇒ 那条 `(document_id, principal_type, principal_ref)`
    唯一索引今天仍是**兜底而不是常态路径**（第 1 格）。
  - **`_find_grant` 的 next-key 主张单独也成立**——生产通路量不到它（父行锁先把两发排开了），所以那一格
    直接调那个函数、按住一行**不存在**的键，另一条连接插同键：**等满 2.02s 拿 `OperationalError 1205`
    且那一行没进去**（第 2 格）。所以 `grants.py` 那句「让『查了再插』是原子的」不是纸面话；
    若哪天它变成假话，兜住重复的只剩唯一索引，而 `_write_grant_row` 的 `except IntegrityError` 回读会在
    「对面未提交」时落空 → 原样抛 → 用户侧 500，**要改的是 docstring 而不是代码**。
  - **同一格还钉住 `_lock_document` 口径 2**：锁定读不受该事务一致性读视图约束（B 的视图建立在 A 提交
    之前，而它的 `_find_grant` 仍回读到 A 那一行）。这与 `rules/generation.md` 步 V 那节是同一件事的两面
    ——那一节证的是**快照读会**读旧值。哪天有人把 `_find_grant` 改成普通 SELECT，这一格先红。
  - 另两格是给「四种结果只有两种派发」与「撤净」的并发版：撤→加同键 → 两个 grant id、三条键**有序**
    且互不吞（`added:old / revoked:old / added:new`，「先撤后加不能折叠成一条」第一次有真库读数——
    替身级只数了条数，而 SQLite 上没有行锁，两支其实从未真的并过）；两发撤同一条 → 第二支落
    `GrantResult.ABSENT`，**断分类不断条数**（两支若都「撤成功」，两条同键会被幂等吞回一条，账面看着对
    而实际是**用幂等键遮掉了锁的失效**）。

### 文档授权的写侧 · 步 C’/D’ 把「直调方」候选逐枚划掉的沿革

来源：`.claude/rules/acl.md`「文档授权的写侧」一节，沿革抄录/带日期读数，2026-12-20 外迁；祈使句与现行判据仍留在 rules 原位。
  **2026-12-16 步 C' 落地时从「直调方」候选里划掉名册那一枚**：名册的七枚端点自己走 pydantic
  （`Body` / `Query` 标注齐全，判据 `grep -c "actor: ActorDep" src/kb/api/roster.py` 现量 7），
  它是「过那道闸的一方」而不是绕过它的一方，剩下的真候选只有步 D' 的 CLI 与运维脚本。
  **2026-12-17 步 D' 把那枚 CLI 划掉**：引导不碰授权通路（`add_grant` / `revoke_grant` 在
  `services/roster/` 里零命中，而引导 AST 用例断的是「零派发作业、零信封」），
  所以那一支今天**只剩运维脚本**，与上面「绕过身份层」那一节是同一个下场、同一个理由——
  **两节都在预记一枚还没到的调用方，到了以后发现它不调这一支**。这类句子最坏的地方不是数字过期，
  是它把「以后会有人走这条路」写成读者以为的既定射程。

### 文档授权的写侧 · 2026-12-14 步 S 脏 principal_ref 不对称用例的替身级读数

来源：`.claude/rules/acl.md`「文档授权的写侧」一节，沿革抄录/带日期读数，2026-12-20 外迁；祈使句与现行判据仍留在 rules 原位。
  **脏 `principal_ref` 那一支的不对称已有用例**（2026-12-14 步 S 补，替身级）：
  `test_a_grant_written_through_the_endpoint_survives_the_materialize_round_trip` 先证写侧的行能被
  `materialize` 读回（主体串在场且 `rows_written > 0`），再把同一行涂成 `user:9` 复跑必报 409——
  「列表说得出、重算跑不动」从此不是只靠读代码。仍**未**在真 MySQL 上重跑，但判据住在
  `_read_grants` 的校验里、与引擎无关，故不再列作未收口，只留这一句限定；
