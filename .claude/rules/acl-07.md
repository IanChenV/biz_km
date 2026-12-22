---
paths:
  - "src/kb/core/crypto.py"
  - "tests/test_api_roster.py"
  - "src/kb/db/models/auth.py"
  - "src/kb/core/credentials.py"
  - "src/kb/services/acl/grants.py"
  - "src/kb/services/acl/guards.py"
  - "src/kb/processes/bootstrap.py"
  - "src/kb/services/roster/seed.py"
  - "src/kb/services/roster/users.py"
  - "src/kb/services/auth/sessions.py"
---
# acl · 第 07 片（自动分片，内容逐字搬自 `acl.md`）

> 母文件 `acl.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **未收口 / 在册（步 C' 交付时成立，别读成已做）**：
  - **冷启动是死锁的，而且锁有两道**：写名册要 `kb_admin` / `super_admin`（`guards._ADMIN_ROLES`），
    而**把任何人升成这两档本身要 `super_admin`**（`require_role_admin` 的放行集只有它一枚）——
    库里第一行 `user` 只能由名册端点写，而端点要求一个已在册的高权限者，于是全新部署建不出
    第一个管理员：**即便步 D' 之前有人手工 INSERT 一行，只要那一档是 `kb_admin`，
    死锁就原封不动**（他能建号却改不了角色）。这条直接是 D' 的验收项：
    bootstrap 落的第一行必须是 `super_admin`。
    三样兜底都没有：没有引导账号、没有环境变量后门、没有一次性 CLI。
    判据两条：`ls src/kb/processes/` 只有 `__init__.py` 与 `worker.py`；
    `grep -rn bootstrap src/` 六处命中**全部在注释与 docstring 里**（其中三处明写「步 D'」，
    另外三处只点名 `processes/bootstrap.py` 这个尚未存在的路径）——那是期货而不是实现，
    **本条初稿写的是「且句句写作『步 D'』」，复跑判据时被自己否证**：`core/credentials.py`
    里 `PASSWORD_MIN_CHARS` 那条注释只说「口令由名册管理员或 `processes/bootstrap.py` 设定」，
    不带 D' 的锚。（**这是规矩 25 复扫在这里认下的第四种行号形状**——不是 `.py:NN` 也不是 `.md:NN`
    或裸 `:NNN`，而是**散文里写「第 NN 行」指另一份文件的某句**；三种 grep 一把都抓不到它，
    而它坏得比前三种更快，因为被指的那句自己一改就漂。）
    兑现方是步 D' 的 `processes/bootstrap.py`，在那之前 README 那串冒烟 curl 全不通——
    **这是有意的射程边界，不是 bug**，但它意味着「名册已交付」对外不等于「能自助建号」。
  - **追加（2026-12-17 步 D'）：上一格那两道锁里，第一道解开了，第二道原封不动。**
    解开的是「没人能写下第一行」：`services/roster/seed.py` 是本包唯一不走角色闸的写通路
    （判据是**调用式** `grep -rn "require_roster_admin(" src/kb/services/roster/*.py` →
    seed 零命中、另三份共 4 处；**裸名扫会给 seed 记 1，因为它的模块头就在说这件事**，
    同 C' 复核给 `dispatch_acl_change` 改口那一族），一次引导写四行
    （`tenant` / `department` / `department_closure` / `user`），
    且「第一行必须是 `super_admin`」那条验收项是**显式写下的字面量而不是吃列默认 `member`**
    （判据 `grep -c "UserRole.SUPER_ADMIN" src/kb/services/roster/seed.py` → 1，写在一枚
    命名常量 `_SEED_ROLE` 上，由 AST 用例钉「只许一处」——两处或零处都说明有人改成吃默认）。
    **没解的是第二道**：上面那句「手工 INSERT 一枚 `kb_admin` 死锁原封不动」**到 D' 之后仍为真**
    ——`require_role_admin` 的放行集仍只有 `super_admin`，D' 没有也不该给它加档。
    它今天只是一发**对照格用例**而不是唯一进人方式（真库那一格点名要证的就是这个对照：
    「不是『有了一行 user』而是『有了 super』」）。
    C' 那三句「三样兜底都没有」到 D' 是**两没一有**：有了一枚一次性 CLI；
    仍然没有引导账号躺在库里、没有环境变量后门（判据
    `grep -rn "bootstrap" src/kb/core/config.py` 现量 0），也仍然**没有「不需要人」的进人方式**——
    跑引导的人要能直连 MySQL，这恰恰是这一格存在的理由而不是它的缺口。
    于是 README 那串冒烟 curl 的口径从「全不通」换成「**跑过一次 `make bootstrap` 之后才通**」，
    而「名册已交付不等于能自助建号」这句仍然为真，只是**不等于**的那一格现在有人力可以补齐。
    **D' 没碰的仍是标签那一半**：`label` / `label_assignment` 到现在还零写者
    （判据见本节开头那条 2026-12-16 复跑读数），「导入时打的标签」从来没有过写端这一句不变。
  - **追加（同日）：名册侧多了一档 409 语义，它属于权限面而不只属于 CRUD。**
    `PUT /v1/users/{user_id}` 在目标是本租户**最后一个现役 `super_admin`** 时拒（409，
    `reason=last_super_admin_refused`，判据
    `grep -rn '"reason": "' src/kb/services/roster/*.py --exclude=seed.py` 现量 5 而 C' 是 4）。
    它守的正是本节反复说的那件事：**一旦零枚 super，`require_role_admin` 从此拒一切请求，
    整个名册与授权面再也进不去而库里没有任何一键能修**（恢复要手工写库，
    D' 没有给降档/复权通路）。它与 `self_change_refused` 分码（规矩 10），
    且自改闸先判；判的是**现役**（`role=super_admin` 且 `status=active` 且未软删）而不是在册——
    按 `role` 单列数会留下「另一枚已停用」那种数得出人但没人的形状。
    实现与本包第二处锁定读的锁序代价 canonical 在 `services/roster/users.py` 模块头第八条
    与 `rules/auth-roster.md` 的「名册写端一族」那节。
  - **「离职是否级联撤 `acl_grant`」这笔债步 C' 没裁，而且候选少了一枚**：本节上一段（步 B' 那次
    追加改口）写的落点是「步 C' 的 `disable_user` 写端」，**两个名字都不对**——落地的写端叫
    `update_user`（停权是 `PUT /v1/users/{user_id}` 的一档状态，没有独立的 `disable_user` 函数），
    而那枚 users 侧 AST 闸把 `add_grant` / `revoke_grant` 列进禁用集，等于**把「级联」这条路在名册侧
    结构封死**：日后真要裁「级联」，实现只能在 `services/acl/grants.py` 侧或一支一次性清点脚本里，
    写进 `services/roster/users.py` 会当场红在那发用例。
    现状不变：离职者的 `acl_grant` 行**仍然留在账上**，查询侧对同一人 fail-closed 403，
    钉住这个现状的用例仍叫 `test_a_departed_user_can_still_be_granted_today`。
  - **没有删除通路**：既无 `DELETE /v1/users/{user_id}` 也无部门删除，所以 `username_reserved_by_deleted_user`
    那枚 409 从 HTTP 面**不可达**（只有直调 `create_user` 撞墓碑名字才产得出）。
    在册的连带：墓碑行永久占着名字，`GET /v1/users` 不列它，调用方看不出「这个名字被谁占了」。
  - **部门树只平铺，但它是分页的**：`GET /v1/departments` 每行五格
    （`department_id` / `parent_id` / `name` / `level` / `sort_order`），
    **不给 `path`（祖先名串）也不给「本部门有几人」**——列表交坐标，树由界面自己拼。
    两枚列表读端同形：`page_size`（默认 100，上界 500，越界是 422 不是抛）+ `after_id` 的 keyset，
    服务层 `.limit(page_size + 1)` 探多寡，`meta` 回 `has_more` / `next_after_id`。
    - 这段沿革与逐格读数在 `docs/progress/rules-readings/acl.md`「步 C’ 初稿「部门树不回 path 也不分页」的否证记录」一节（2026-12-20 外迁）。
  - **归属是裸数组**：`PUT /v1/users/{user_id}/departments` 的体是 `[1,2]` 而不是对象，
    它是全仓第一枚「体不是对象」的端点，门禁那张请求形状表因此放宽了类型（见 `docs/api.md` 门禁一节）；
    而 `department_membership.is_primary` 那一列**既不读也不写**（Core `insert()` 走列默认 `False`），
    候选处置是 DROP，先例是 `department.is_partial`——留一列恒 False 读起来像「还有主归属这回事」。
  - **同父同名是重放不是报错**：`create_department` 撞同名回 `already` + 既有 id，
    而那一列上**没有唯一键**，数据库挡不住并发。真库读数：两笔未提交的同名创建**并存且零报错**，
    第三笔提交才判成 `already`。所以「并发下仍可能建出两行同名」是带读数的在册项，不是未收口假设。
  - **`pepper` 从哪取本步不判**：名册不收 PII 列。四列（`phone_digest` / `phone_last4` /
    `email_digest` / `avatar_url`）在 `src/` 现量 **9 处命中，没有一处是读写语句**——
    4 处列声明、1 处列注释、3 处是讲别的列时的类比引用（`db/models/auth.py` 与
    `services/auth/sessions.py` 的「库里没有看到就能用的东西」同取向句、
    `services/acl/guards.py` 那句窄读注释讲的恰是「不加载这一列」）、
    1 处是**同形不同物**（`core/crypto.py` 的函数 `phone_last4(value)` 与列同名）。
    判据：`grep -rnE "phone_digest|phone_last4|email_digest|avatar_url" src/ --include='*.py'`。
    唯一在 SQL 里点这三列的是 `tests/test_api_roster.py` 的那发 select，**它是泄露断言不是业务读端**。
    `core/crypto.py` 在 `src/` 里**仍零 import**（判据 `grep -rn "core.crypto" src/` 现量 0，
    `tests/` 恰 1 处）——见下一节末那条在册。
  - 这段沿革与逐格读数在 `docs/progress/rules-readings/acl.md`「步 C’ 初稿「pepper 四列判据」以偏概全的否证记录」一节（2026-12-20 外迁）。
  - **追加（2026-12-17 步 F'）：上面那条「级联在名册侧被结构封死」今天有了一条库层面的对照读法**。
    `acl_grant` 的唯一级联边住在 `.document_id`（指 `document` CASCADE），**没有任何外键指向
    `user` / `department`**（判据 `grep -rn 'ForeignKey("user.id"\|ForeignKey("department.id"' src/kb/db/models/acl.py`
    只命中 `label_assignment` 那两行）——所以「硬删一枚 user 会不会顺手撤掉他的显式授权」的答案是
    **不会，行留在账上而 `principal_ref` 变成悬空 id**，这与本节反复说的「离职者的 `acl_grant` 仍在账上」
    是同一件事的两个来源：一条靠 AST 闸（名册侧写不了），一条靠 schema（本来就没有边）。
    **反过来那条要当心**：硬删一篇 `document` 会把它名下的 `acl_grant` 一并带走，而步 AC 的软删
    只写 `deleted_at` 不删行 ⇒ **软删不触发级联**，两条通路不同形，别拿其中一发的读数答另一发。
    「两档不能互为见证」那条口径（同一份夹具在同一种坏法上绿一次红一次）canonical 在
    `rules/evaluation.md`「级联掩盖」那一节，本处不复述读数。
