---
paths:
  - "tests/test_app.py"
  - "tests/test_roster_users.py"
  - "src/kb/core/credentials.py"
  - "tests/test_process_worker.py"
  - "tests/test_bootstrap_mysql.py"
  - "src/kb/services/roster/users.py"
  - "src/kb/services/roster/__init__.py"
---
# auth-roster · 第 07 片（自动分片，内容逐字搬自 `auth-roster.md`）

> 母文件 `auth-roster.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **本族给全仓添了第一枚名册侧行锁，而它不在任何配额表的射程里**：
  `services/roster/users.py:resolve_user` 的那一读取 `with_for_update`，三个写入口共用它
  （步 C' 交付态：`grep -rn with_for_update src/kb/services/roster/` 现量一处，
  `services/roster/__init__.py` 模块头条点名它是本包唯一一处）。锁的理由在服务层：
  三个写入口全是「读前态 → 判差集 → 写」，没有锚点时两个管理员并发改同一个人会写出
  「后写的静默盖掉前写的角色格」。
  它与步 B' 那句「零新行锁」**不冲突**——那句说的是会话通路（`services/auth/`），
  但引用它的人要看清射程：**两张配额表钉的都是提交点与事务边界（`session.commit` / `session.begin`），
  不钉 `SELECT … FOR UPDATE`**。所以「加锁没红任何闸」是配额表的形状而不是「加锁被批过」。
  锁的必要性住在服务层（读现状与写差集必须同持一行，否则两个管理员的 PUT 会互相看不见对方刚写的边），
  HTTP 面唯一要知道的后果是：`get_session` 在响应**之后**才提交，那一把 `user` 行锁按住到 teardown 为止，
  所以同一人的并发写端点请求是串行的（低 QPS 面，接受；它同时挡住了「归属替换与改档位交叉写」）。
  - **追加（2026-12-17 步 D'）：那一处变成两处，判据同为
    `grep -rn with_for_update src/kb/services/roster/` → 现量 2。**
    第二处是 `services/roster/users.py:_live_super_admin_ids`——「最后一个现役超管不可被停权」
    那一档的计数读，口径与服务层判据的 canonical 在 `users.py` 模块头第八条。
    **它不是「读端加锁」**（那正是老那句谓词担心的方向），它是「写之前必须知道还有没有别人」，
    与上面规矩 15 那半句同源：不取锁的那一发读的是别人可能正在改的基数，两个管理员各停一枚
    超管时两边都看见「还有另一个」，双双放行，落库后零枚可用超管。
  - **那半句「两张配额表不钉 `SELECT … FOR UPDATE`」在两处上同样成立**：加第二处没红
    `_COMMIT_QUOTA` / `_ENTRY_TX_QUOTA` 任何一张。当场红的是 `tests/test_roster_users.py`
    那道**按计数**说话的老闸（`assert len(lock_sites) == 1`）。裁决是把闸从计数改成**点名**
    （`test_the_module_writes_no_commit_and_locks_only_the_two_named_reads`，成员恰好等于
    `{resolve_user, _live_super_admin_ids}`）——留计数式就等于下一格合法锁位要再改一次谓词，
    而「点名 + 默认红」正是两张提交点配额表一直在用的形状（`tests/test_app.py::_COMMIT_QUOTA`、
    `tests/test_process_worker.py::_ENTRY_TX_QUOTA`，缺表项按 0）。
  - **锁序钉成「范围 → 主键」**（计数读排在 `resolve_user` **之前**），代价是停权那一发多一条
    next-key 范围锁、**只在停权档数人**（`status=active` 那一发不数；判据是语句计数差额而不是
    绝对值，避免与撤销内部的读次数耦合）。两发并发 PUT 各停一枚不同超管时的形状（等待 / 死锁 /
    双通过）**未量**，真库那一发在 `tests/test_bootstrap_mysql.py`；写完判据不等于写完结论。
    SQLite 上 `FOR UPDATE` 在编译期被丢弃，所以「锁序」与「只数一次」两件事**只能按源码守**
    （同仓 AST 次序闸 `test_the_super_floor_speaks_after_the_self_gate_and_before_the_write`），
    把变异挪到 `resolve_user` 之后，替身级行为一字不差——那是本仓第三条「量具看不见但判据钉得住」的读数。
  - **追加（2026-12-17 步 A-4）：第三条角色读落地，而它刻意不取锁，上面那条判据因此换了形状**。
    `services/roster/users.py:read_actor_facts` 是全仓第一枚**回显读**（`GET /v1/whoami` 用它取
    `role` / `display_name` 两格），不锁的理由与三条代价在 `users.py` 口径九。
    **裸名那条判据一直不可复现**：`services/roster/__init__.py` 模块头条那句话里带这个词，
    而它从步 C' 起就在，于是它复现出来的数总比记下的数大一枚（C' 记 1 而量 2，D' 记 2 而量 3）——
    **坏的是命令，两处结论都对**，因为锁位真的只有点名的那两枚（本仓「判据自污染」第五发，
    同 `core/credentials.py` 那一族）。**换调用式**：
    `grep -rn "[.]with_for_update(" src/kb/services/roster/` → **2**，成员仍是点名的那两枚。
    `read_actor_facts` 不在里面**正是这一格的验收项**：把回显读改成锁定读，等于把全站最热的只读
    端点排在管理员 PUT 的行锁后面。锚是
    `tests/test_roster_users.py::test_the_module_writes_no_commit_and_locks_only_the_two_named_reads`
    ——它按**名字集合**说话，所以新增一处锁会红、新增一处无锁读不会；
    「不取锁」在替身级只能这样守（上一 bullet 已量到 SQLite 上 `FOR UPDATE` 编译期即被丢弃）。
- **三枚读端刻意不设角色闸**（两枚列表 + 一枚归属读），判据 = 租户边界。
  代价按分量排：`GET /v1/users` 交出的不是「组织长什么样」而是「公司里有谁、叫什么、担任什么角色」
  ——PII 与角色分布两份情报；`GET /v1/users/{user_id}/departments` 交出的是一张**个人画像**。
  这一句**必须写进 `docs/api.md` 而不是只留代码注释**：它是可以被收紧的一格，
  而现在被读成产品意图；日后收紧时改端点那一句 + 契约，别在端点里加一行静默的闸。
