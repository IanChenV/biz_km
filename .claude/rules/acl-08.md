---
paths:
  - "src/kb/api/acl.py"
  - "src/kb/api/chat.py"
  - "tests/test_acl_role_gates.py"
  - "src/kb/services/acl/grants.py"
  - "src/kb/services/acl/guards.py"
  - "src/kb/processes/bootstrap.py"
  - "src/kb/services/roster/seed.py"
  - "src/kb/services/roster/users.py"
---
# acl · 第 08 片（自动分片，内容逐字搬自 `acl.md`）

> 母文件 `acl.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


### 文档授权的写侧（P6 第三轮 步 Q：`services/acl/{grants,guards}.py` + `api/acl.py`）

零迁移、零新依赖、零新配置。补的是上面挂了三节的那笔债：`acl_grant` 有表有形而**零写者**，
于是定案 4 那句「撤销的唯一含义是删 `acl_grant` 行」从来没有一个入口去兑现。按「写错会静默出错」排序，
完整推理在各模块 docstring 里，这里只留跨层的那一面。
- **角色闸住服务层，不住端点**（`guards.require_grant_admin`）。三个写端点各调一次就漏不了，
  而放端点侧的失效形状是「新增第四个授权端点时忘写那一行」——**忘写报 200 而不是 403**，零痕迹。
  放行集是 `{kb_admin, super_admin}` 两档，**`dept_admin` 刻意不在**：它的既有语义是「只管本部门那份」，
  需要一条「这篇文档归哪个部门」的范围判定，而闸手里只有「调用者是谁」——放行它等于把部门管理员
  当场升成全局管理员，那是**扩权**，且是放行时看不出、只有越权事后才看得见的那一种（未收口项见下）。
  `auditor` 同理：它的既有语义从没承诺过能改授权。
- **全仓第一次读 `user.role`，因此必须走窄列**：`select(cast(User.role, String()))`，
  不 `session.get(User, …)`。**「第一次」不是「唯一一处」**：名册侧读同一列的语句今天有**五处**
  （2026-12-17 步 A-4 从四处添到五处，新增那枚是 `read_actor_facts`，为 whoami 的回显读），
  分解逐条点名在 `services/roster/users.py` 口径九，而**判定读仍然只有本条这一处**——
  `tests/test_acl_role_gates.py` 那道按名字说话的闸只解析 `guards.py`，跨文件加读它看不见。
  规矩 11 在这一列的形状是**分方言的**（canonical 在 CLAUDE.md 那条）：
  DBA 手工塞一个新值，SQLite 在行加载期抛裸 `LookupError` → 用户侧 500，真 MySQL 则由
  `mysql.ENUM` 静默折成空串且零报错。**空串那一支在 `user.role` 上没单独量过**——它是
  `ingest_job.status` 那格真库读数（2026-12-14 步 W）的同一机制，别当本列的实测引用。
  窄列 + 自己 `UserRole(...)` 把**两支**都收进同一条可归因的 403
  （`unrecognized_role` 进 detail）——少了「自己判」那半步，MySQL 侧只剩沉默。
  范例同 `materialize._read_document_facts`。
- **闸内三种失败共用一句话，但不与身份层同句——承重的是次序**：
  「查无此人 / 角色不够 / 角色列读不懂」若是三种话术，调用方就能拿响应文案**枚举租户内角色分布**；
  而「该用户无权修改文档授权」与身份层那句「用户不存在或不属于本租户」**刻意分开**——
  「你是不是本租户的人」与「你够不够格」是两件事，合成一句运维就分不清该加人还是该改角色。
  不可枚举性真正靠的是**闸排在任何文档读之前**：非管理员拿一个不存在的 `document_id` 拿到 403
  而不是 404。别把这条读成「四种闸内下场与身份层同句」，`guards.py` 第一版就是这么写错的
  （2026-12-13 与代码对拍后改口）。经 HTTP 到不了 `unknown_user` 那一支——身份层先跑已保证人是本租户的，
  那支是给不走 `ActorDep` 的调用方留的——2026-12-15 之前这里点名「P7 回调」，
  回调那一族已随三家 IM 作废；当时剩下的候选写作「尚未落地的步 C' 名册写端、步 D' 的
  `processes/bootstrap.py`，以及运维脚本——仓内**没有** `scripts/` 目录（`ls -d scripts` 退 1），
  所以「脚本直调」这一支今天只是个口头在册的调用方。
  **2026-12-16 步 C' 落地时从候选名单里划掉一枚**：名册的七枚端点全部挂 `ActorDep`
  （判据 `grep -c "actor: ActorDep" src/kb/api/roster.py` 现量 7），它不是「绕过身份层的调用方」，
  它是身份层的另一个消费者。所以那一支的兑现方只剩步 D' 的 CLI 与运维脚本
  ——**「写名册的人」与「绕过接缝的人」不是一件事**，当时把前者当成后者是命名直觉不是判定。
  **2026-12-17 步 D' 兑现了那枚 CLI，而它不进这份名单**：`processes/bootstrap.py` 与
  `services/roster/seed.py` 都不调 `services/acl` 的任何一支，也不构造 `ActorContext`
  （判据 `grep -rnE "ActorContext|from kb[.]services[.]acl" src/kb/processes/bootstrap.py src/kb/services/roster/seed.py`
  → 0 命中，**必须带 `-E`**：不带时 `|` 在 ugrep 与 GNU grep 上都是字面量，那条会「因为没在找而返回空」
  而不是「因为没找到而返回空」——同一条命令两种空法读数一样，是规矩 12 那句「回读之外还要判谓词」的
  命令行版本。**对照格已跑**：同一条模式打在确实含 `ActorContext` 的 `src/kb/api/chat.py` 上，
  带 `-E` 得 2、不带得 0。另有 AST 用例断引导零派发作业）。
  于是这一支今天的候选名单**与 C' 那句相同地只剩运维脚本**，而仓内仍无 `scripts/` 目录——
  **这是「候选名单里预记的那一枚到货了却不补位置」的形状：兑现不等于接上，接上要看它调不调这一支**。
- **写侧不看 `principal_type`，读侧看**（定案 4 的两侧方向**刻意相反**，别顺手统一）。
  `DELETE` 的谓词只有 `(tenant_id, document_id, id)`：库里那行哪怕躺着一条读不懂的脏值也撤得掉——
  收权路径不能被脏数据挡住。反过来 `GET` 列表与 `materialize._read_grants` 遇到脏值报整列 409，
  因为跳过它会算出一份「看起来完整」的账面，管理员照着删完还以为收干净了。同一条数据，两侧处置相反，
  而**正是**这个相反让 GET 那句 409 的处置（「拿 `grant_id` 去调 `DELETE`」）做得动。
