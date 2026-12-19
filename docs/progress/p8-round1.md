# P8 第一轮 · 自建 Web 界面（2026-12-17 由 P7 第二轮 步 F' 建册；**同日步 A 开工，本册从此有读数**）

> **指针（dated 2026-12-17）**
>
> - 上一轮台账：`docs/progress/p7-round2.md`（2026-12-15 开册、2026-12-17 整轮收口，
>   步 A'-1 ~ E' 十四格 + 文档闭环 F'）
> - 作废的 P7 第一轮：`docs/archive/p7-round1.md.2026-12-15.md`（整轮作废，那三条读数照旧有效）
> - 阶段换名的裁定：P8 原叫「企微机器人入口」，2026-12-15 三家 IM 整族作废后换成自建 Web 界面，
>   **位置与依赖不变、内容换干净**（见 `docs/progress.md` 的「阶段划分」小节）
> - 状态词表与「一轮一份」的口径：`docs/progress.md` 的「状态词」小节
>
> **标题按追加式换过一次**：建册那天的标题是「已开册、未排期……本册今天零格开工」，
> 步 A 交付当天它就是假话，所以换掉措辞而不是留着——那句读数的本体不在这行标题上，
> 在在册各格那个 dated 短语（2026-12-17 那个早上写的，本步只勾掉一格：判据
> `grep -c "^- \[ \]" docs/progress/p8-round1.md` 数的是**全册**未勾选项而不是 A 组，
> 别拿它读成某一组的剩余数）与下面
> 「开册时明确不写的东西」那一节，它们一字未动。
> **这里刻意不给「那个短语出现几处」的数**：把判据写进同一份文件它就会把自己数进去，
> 是规矩 25 那族「复扫散文举出被排除的形状」的又一发。

## 这份册是什么、不是什么

**是登记，不是计划。** 用户 2026-12-15 的裁定是「P8 的验收走自建 web 界面，不要机器人了」，
所以本轮的主语是界面；而下面 A~F 六组全部是**界面开工前必须存在的后端通路**，或者是界面一开工
就会直接踩到的空洞。开册时**不排任何格的顺序**，因为三条前提今天没有裁定：界面技术选型、
是否与 API 同进程托管、登录页的形状。在它们之前写「先做 A 再做 B」是凭想象而不是计划。
**开册同日（2026-12-17）第一句就过期了一半**：用户裁「P8 的 web 用 Vue 框架」，于是选型那一格
从待裁换成已裁，而第二句当时把**同源**（已裁，见 `README.md` 阶段表 P8 那格的说明）与
**同进程**（未裁）混成了一件事。两句的现况与拆分写在末节「界面本体」，按追加式保留原句作开册读数。

三条写法（沿 A'-3g 当场立的那条口径）：

- 每格带**登记方**（轮次 + 步名），不写没有锚点的「本轮」；
- 每格带一条**可复现判据**（命令）。开册当天跑过并抄下读数的标「开册现量 2026-12-17」；
  没跑的只写判据、标**待跑**——不把推理写成读数（规矩 10）；
- 不写百分比、不写预计行数、不写端点总数（步 Z 立的口径：散文不写端点总数，加一枚就红在计数句上）。

## A 组 · 通路缺口（读端与写端缺一半）

- [x] **`knowledge_base` 的读端与建库通路**——E' 那条链是**手种**一行库才走得通的。
  判据三条：`grep -rn "KnowledgeBase(" src/`、`grep -rn "insert(KnowledgeBase" src/`、
  `grep -rn "knowledge-bases" src/kb/api/`。开册现量 **1 / 0 / 0**：第一枚命中是
  `db/models/content.py` 的类声明，所以零生产写者；路由里零命中，所以也没有读端。
  登记方：步 E' 第 6 节（明写「是范围不是遗漏」），且 `src/kb/db/models/content.py` 的注释
  与 `tests/roster_flow_support.py` 的模块头都把这一格点名给 P8 首格。
  **2026-12-17 步 A 勾销的是后端那一半**（服务层 + 四枚端点，读数见下面「步 A 的读数」）：
  三条判据里前两条换了读数——`git grep -n "KnowledgeBase(" HEAD -- src/kb` 对 HEAD 仍回 **1**
  （步 A 尚未提交），工作树则是 `= KnowledgeBase(` 唯一命中 `services/knowledge_bases/writes.py`；
  第三条换成点名式（裸扫会抓到本册与 `router.py` 引用它的那句散文，见读数第 2 节）。
  **这一格没勾完的是界面**：`frontend/` 尚未在场，「选库」的下拉要等步 C / 步 D。
- [ ] **`label` / `label_assignment` 仍零写者**——「导入时打的标签」从来没有过生产通路，
  它不是 IM 撤了才悬空。判据三条（构造点 + Core 侧兜查，**必须一起读**）：
  `grep -rn "Label(" src/` → 开册现量 **1**（类声明）、`grep -rn "LabelAssignment(" src/` → **1**（类声明）、
  `grep -rn "insert(Label" src/` → **0**。登记方：步 A'-3b 现量 + 步 E' 第 6 节。
- [ ] **部门改名 / 挪父 / 调排序 / 删除**：部门族今天只有建与列表。判据两条：
  `grep -rn "^def " src/kb/services/roster/departments.py` → 开册现量**三支公开函数**
  （`create_department` / `list_departments` / `require_live_departments`），其余下划线开头的是校验
  与闭包助手；`grep -rn "@router.put\|@router.delete" src/kb/api/roster.py` → **2 枚且都在用户那一族**
  （改状态、替换归属），部门零枚 PUT、两族零枚 DELETE。登记方：2026-12-16 交付前复核
  （**它否证的是 C' 计划里那句「与用户对称」**）。
- [ ] **用户删除通路**：`user.deleted_at` 零写者 ⇒ `username_reserved_by_deleted_user` 那枚 reason
  从 HTTP 面不可达。判据 `grep -rn "deleted_at = " src/kb/services/roster/` → 开册现量 **0**
  （`users.py` 里那些 `deleted_at` 命中全是读侧谓词与 docstring）。登记方：步 C' 未验清单。
- [ ] **`document.acl_level` 改档通路**：它恒为列默认 `department`，**却是活的权限输入**——
  E' 那条链的形状整条被它决定。判据 `grep -rn "acl_level" src/kb/api/` → 开册现量 **1 处**，
  且命中在 `api/documents.py` 的详情响应渲染（读，不是写）。登记方：步 E' 现量的设计事实 1；
  在册说法在 `services/documents/reads.py` 开头。
- [ ] **改口令 / 复权 / 降档**：D' 给的 `last_super_admin_refused` 是「不让它发生」，
  不是「事后一键修回来」——最后一个超管被误停 today 只能手工写库。判据两条：
  `grep -c -i "password" src/kb/api/roster.py` → 开册现量 **5**，逐条读全部属建号那一支
  （Body 参数、`PASSWORD_MAX_CHARS` 的 import、docstring），没有改口令端点；
  `ls src/kb/processes/*.py` → **三枚**（`__init__.py` / `bootstrap.py` / `worker.py`），
  CLI 里没有第二支子命令。登记方：步 D' 那格末尾（"没有降档/复权 CLI 也没有改口令通路（属独立一格）"）。
- [ ] **`department_membership.is_primary` 的 DROP 候选**。判据**不能用裸词族**：
  `grep -rn "is_primary" src/` → 开册现量 **15** 处，但其中多数是散文与 `api/roster.py` 的
  **渲染期现推同名字段**（`entry.department_id == primary_dept_id`），与本列无关。
  真判据是 `services/roster/memberships.py` 口径一登记的那条 AST（属性访问节点集合为空）
  加上「同名关键字实参那一处」的单独点名。**15 不是「有读者」**，那是本仓同名子串假阳性的一发。
  先例形状是 `department.is_partial`（随 `0006` DROP）。
- [ ] **探针报 `DRIFT` 之后没有自动通路**：对账只读，报出漂移不替你补排一次 `ACL_RECOMPUTE`。
  canonical 在 `rules/acl.md`「ACL 物化的跨层规矩」那一节末那条（它明写「这一句今天不属于任何一轮」），
  三态与四类漂移在 `rules/evaluation.md`「评测与可观测的跨层规矩」那一节里那句
  「**对账读不全永远不是 OK**」——它是加粗 bullet 而不是标题，与 D 组那条「小节名对拍会假阴」同形，
  所以指针指到**句面**而不是小节名。判据三条：
  `grep -rn "dispatch_acl_change" src/kb/evaluation/ src/kb/tools/` → 开册现量 **0**；
  `grep -rn "IngestJob(\|insert(" src/kb/evaluation/ src/kb/tools/` → **0**（两处都不写作业行）；
  `grep -rn "ACL_RECOMPUTE" src/kb/evaluation/ src/kb/tools/` → **6 处而逐条读完全是散文**
  （docstring、注释、红话文本），**词族命中不是通路**——这是本仓「按名字扫不到就以为有」的又一发。
  **结构约束要写清**：`evaluation` 是纯函数层（CLAUDE.md 规矩 4，签名里不得出现 `Session` 与 ORM 模型，
  且该层有 AST 门禁），所以补排**不可能**落在 `reconcile.py` 里，只能落 `tools/reconcile_index.py`
  或一枚新的运维端点——「在哪一侧接」本身是本格要裁的第一件事。登记方：步 E' 第 6 节。

## B 组 · 安全面（有码没机制 / 有兜底没判据）

- [ ] **限流**。`RateLimitedError` 与 429 信封**存在但零发射方**：判据
  `grep -rn "raise RateLimitedError" src/` → 开册现量 **0**。同名陷阱另有一条必须写清：
  `llm/policy.py` 的 `FailureKind.RATE_LIMITED` 是**上游 429 的分类**，与「对本机请求限流」不同物，
  别把它读成「已缓解」。成本端：登录每次付一枚 `hashlib.scrypt`（本机 0.074s，生产机未量）。
  登记方：步 B' 三件在册债之首。
- [ ] **`__Host-` cookie 前缀**。判据 `grep -rn "__Host-" src/` → 开册现量 **1 处**，
  那是 `api/auth.py` 模块头「不带是判定不是遗漏」那句话；另有 `tests/test_api_auth.py`
  里钉「响应头不以该前缀开头」的那发——**它是断当前形状**，收紧时要连用例一起改，
  且加前缀会当场弄坏本机 http 冒烟。登记方：步 B'。
- [ ] **CSRF 覆盖面**。双提交令牌今天**只在登出那一支被校验**：判据
  `grep -rn "_require_csrf(" src/` → 开册现量 **1 处调用 + 1 处定义**（余下命中是散文）。
  兜住其余带 cookie 的写端点的是 cookie 属性：`grep -rn "samesite" src/kb/api/auth.py` → **2 处**
  （发票与清票各一，均 `lax`）。界面那格要判的是「哪些写端点必须带 CSRF 头」以及闸的形状。
  **2026-12-17 同日裁了形状**（用户点头「同批给写端点补 CSRF 双提交」）：答案是**全部写端点**，
  且闸做在 **router 级依赖**而不是逐枚端点里——后者正是本册那一族「新端点忘写一行就静默放行」的形状。
  **勾销仍等交付**（步 B）：裁定改的是「要判什么」，上面那句判据的现量数要等它从 `api/auth.py`
  搬进 `api/csrf.py` 才换读数。代价一并点名：登出那支的**三档语义**里「票已失效」那一档
  **不判 CSRF**，抬进 router 级依赖时排错次序会把一次幂等登出变成 401。
  登记方：步 B'（覆盖面）+ 步 C'（「覆盖面变宽」——名册七枚写端点落地后那句）+ 2026-12-17 的裁定。
- [ ] **口令复杂度与口令库 / 复用检查**：零机制。长度策略全仓只有一处，
  判据是**调用式** `grep -rn "password_length_issue(" src/` → 一枚 def + 一枚调用。
  别把 `api/roster.py` 里那枚 `Body(min_length=1)` 读成策略——它是「别交空串进服务层」的结构帽
  （2026-12-16 交付前复核改的口）。登记方：步 B' / 步 C' 复核。
- [ ] **名册审计**：库里与日志里都查不到名册变更。判据两条：
  `grep -rn "AuditLog(" src/` → 开册现量 **3 处**（类声明 + `agent/ledger.py` + `auth/audit.py`），
  `services/roster/` 零承接；`grep -rn "logging" src/kb/services/roster/` → **0**。
  **注意另一条判据已经自污染**：`grep -rn "logger" src/kb/services/roster/` 开册现量 **1**，
  而那一处正是 `users.py` 里写下「现量 **0**」那句判据自己——复现它要换 `logging` 这个词，
  或按调用式过滤。登记方：步 C'（"库里与日志里都查不到"）。

## C 组 · 明确未裁的裁决

- [ ] **级联撤 `acl_grant` 的裁决**。`acl_grant` 没有指向 `user` / `department` 的外键：
  判据 `grep -rn 'ForeignKey("user.id"\|ForeignKey("department.id"' src/kb/db/models/acl.py`
  → 开册现量 **2 处且都在 `LabelAssignment`** 那两张入边里。所以硬删一枚用户**不会**撤他的显式授权，
  行留在账上而 `principal_ref` 变成悬空 id；反向（硬删文档）会带走它名下的 grant，
  而步 AC 的软删只写 `deleted_at` 不删行 ⇒ **软删不触发级联**，两条通路不同形。
  裁决仍在册（users 侧那枚 AST 闸把 `add_grant` / `revoke_grant` 列进禁用集）。
  canonical：`rules/acl.md`「名册写端不派发」与「级联掩盖」两处，读数是步 E' 的 S4 / S5。
- [ ] **pepper 从哪取**。判据 `grep -rn "digest_pii" src/` → 开册现量 **4 处且全在
  `core/crypto.py` 自己那份文件里**（含它 docstring 的自述），即整个模块在 `src/` 零 import。
  步 C' 明确不判，理由是「名册不收 PII 列」，并把兑现方从任何已排期格次上摘下来；
  本册登记为**等真要写那四列的人才有资格定**，不是 P8 的义务。
- [ ] **`phone_digest` / `phone_last4` / `email_digest` / `avatar_url` 四列零读零写**。判据
  `grep -rn "phone_digest" src/` → 开册现量 **5 处**，逐条读全在模型声明与 `roster/__init__.py`
  的射程说明里。它属上一条的同一族（谁写 PII 谁定 pepper）。
- [ ] **主体缓存与 `CacheScope` 四档**：今天零消费者。判据
  `grep -rn "cache_scope" src/ | grep -v "services/acl/recompute.py" | grep -v "services/roster/"`
  → 开册现量 **0**（8 处命中全在 plan 声明侧与两处「日后必须回来接」的注释里）。
  **那一格落地时必须同批接上 `cache_scope`**，否则「缓存失效」那半句又一次只有前半。登记方：步 A'-3b。
- [ ] **离职是否级联**：「离职即失权」那半已由 B' + C' 兑现（登录期前移 + 停权那一刻撤票），
  但**离职者名下文档的归属、`owner_dept_id` 的改道**没有通路（`document.owner_dept_id` 的唯一写者
  是受理期快照 `intake._resolve_owner_dept`）。登记方：步 A'-3b 现量「九档触发点只有四档有发射方」。

## D 组 · 量具与门禁债（全是「会静默」那一族）

- [ ] **`docs/api.md` 的对外 reason 名单没有闸**。判据两条：
  `grep -c reason tests/test_api_docs.py` → 开册现量 **1**（且那一处是 `_CALLS` 的请求体）、
  `grep -rn '"reason": "' src/kb/services/roster/*.py --exclude=seed.py` → **5**。
  裁决已由 F' 落在 `docs/api.md`：**不在 P7 补**，等界面那格——界面才是「按 reason 分别显示」的
  真实消费者，且补闸需要一份只有 stderr 一个消费者的「CLI 专用」白名单。
- [ ] **示例端口不在任何闸的射程内**。判据两条：`grep -c curl tests/test_api_docs.py` → **0**、
  `grep -o 'localhost:[0-9]\{4\}' docs/api.md | sort -u` → 开册现量**只有 8000 那一枚**。
  「换掉假端口」（步 C' 已做）与「钉住端口」是两件事，后者继续挂账；界面那格自己会拿
  base_url 发请求，届时端口是测试输入而不是散文里的字面量。
- [ ] **warnings 一族整体收口**：E' 之后全库仍有 **34** 枚 `unclosed database` 的产地散在七份文件，
  另有一枚连主人都没定。引用要带**三件事**（命令、是否 `--cov`、跑的范围）——它是量级不是台账数。
  登记方：步 C' 立口径、步 E' 兑现 `roster_support` 那一半。
- [ ] **模型侧 mock 污染共享的 `ForeignKeyConstraint._create_rule`**（A'-2 定位到机制、**在册未修**）：
  此后任何一次 `create_all` 都不再渲染 `fk_document_current_version`，而 `make test` 靠文件名字序
  把它掩盖掉。canonical 在 `rules/migrations.md`。判据：修好后 `tests/test_migrations.py` 里
  那条外键清单应当能独立复现，别只看整体绿。
- [ ] **`ruff format --check` 的存量债 9 份**（登记方：步 E' 第 6 节；**步 F' 收尾复量仍为 9**，
  判据 `uv run ruff format --check src tests`，且**九枚文件名单逐字对上本册的出身**：
  `src/kb/api/roster.py`、`src/kb/services/roster/{departments,memberships,users}.py`、
  `src/kb/services/auth/sessions.py`、`tests/roster_support.py`、
  `tests/test_roster_{departments,memberships,users}.py`——**全部是 B' / C' / D' 那一族的文件**，
  没有一枚来自 E' / F'。它只在有人跑 `ruff format` 时才红，
  而 `make test` / `make lint` 都不含它，所以这笔债**结构性地不会自己出声**）、
  **`tests/test_migrations.py` 行数超限**（开册现量 `wc -l < tests/test_migrations.py` → **1541**，
  本仓上限 800。它是双流离线比对那一族的宿主文件，拆它要连那批锚点一起搬，
  所以「按行数拆文件」这件事本身有成本，不是纯机械活）、
  **README 一个闸都没有**。最后这条的判据要换形状才能复现：`grep -rln README tests/` 命中的两份
  都在 docstring 里、不读文件，**可复现的判据得问谁真的把那个路径 `read_text` 过**。
  登记方：README 零覆盖由步 A'-3g 现量、判据形状由步 F' 修正。
- [ ] **小节名对拍会假阴**：`rules/ingest.md` 的「受理侧的去重窗口」是加粗 bullet 而非标题，
  而指向它的文件比 A'-3e 登记时更多：判据
  `grep -rln 受理侧的去重窗口 docs .claude CLAUDE.md README.md` → 开册现量 **8 份**
  （A'-3e 当时写的是六份；差额含**本册自己**——写这条判据的那一句就带着那个短语，
  这是本仓「判据自污染」的又一发，复现时要记住先减 1）。
  要立「按标题对拍」这类闸，得先决定这种锚点算不算小节名。登记方：步 A'-3e。

## E 组 · 运维与环境

- [ ] **`make down-local-stack` 不透传 `KB_MILVUS_*`**，而 `docker/milvus.yml` 的默认网络名不带前缀
  （`${KB_MILVUS_NETWORK:-kb}`）⇒ 「容器 / 网络 / 卷三张表 grep 前缀各 0 行」对那张默认名**必然为真**，
  拆栈后按前缀清点永远主张不了「无残留」。E' 第三次撞上。判据与处方在 `rules/environment.md`
  （那条「残留判据按前缀 grep 时结构性看不见默认那张」的 bullet，2026-12-17 步 E' 落）。
  两条修法各有一发代价：给 down 传同一个变量，或让默认名带前缀——**后者当场弄红
  `tests/test_compose_env.py::test_milvus_stack_knobs_default_to_the_original_ports_and_network`**。
- [ ] **必填插值名单**：判据 `grep -rn '\${[A-Za-z0-9_]\+:?' docker-compose.yml docker/*.yml`
  → 开册现量 **9 处 / 5 枚名字**。台账 E' 那句「8 处 / 5 枚」按它自己写的判据不可复现，
  已按追加式登记在 `rules/environment.md`。**别用裸 `:?` 扫**（它会抓到正在讲「要用 `:?`」的注释行）。
- [ ] **库面在册**：判据 `docker exec kb-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -e "SHOW DATABASES;"'`
  加各库 `select version_num from <db>.alembic_version`。开册现量（2026-12-17）**四枚业务库**：
  `kb`（`0001_initial`，落后 head 六枚）/ `kb_p7r2`（`0006_im_layer_removed`）/
  `kb_p7r3`（`0007_auth_session`）/ `kb_p7r4`（`0007_auth_session`）。
  **`kb` 不是 scratch**：compose 的 `MYSQL_DATABASE` 与健康检查都指着它，删它容器转 unhealthy。
  P6 那两枚 scratch 库（`kb_p6r4` / `kb_p6r5`）**已在 2026-12-15 由用户处置删除**，
  而 `docs/progress/p6-round5.md` 的 teardown 段仍写「三枚未删」——那是带日期锚的收口读数，
  **不改**；开工前以本条现量为准。**新建库与删库都要用户明说**。
  `kb_p7r2` 有**双重身份**：它既是 A'-2 双流读数的库，也是 `KB_BOOTSTRAP_SUBHEAD_DB`
  那发反例格的目标，复跑双流会让它离开 0006。
- [ ] **`make worker` 一启动就吃历史 pending**（步 K 起的事实）：上线前必须先清点 `ingest_job`。
  界面轮如果要「部署即可用」，这一条是清单第一项。

## F 组 · 只写判据、未量交错的并发族

- [ ] **死锁整族**：P6 四轮 / 五轮与本轮 E' 三次同一裁决——**只写判据不量交错**，
  所以文档里任何一句都不构成「死锁已排除」。具体未量：名册写端 × 授权写端抢同一列 `user.role`、
  停权 PUT 与在飞的四跳抢 `document ↔ document_version` 的外键父锁窗口、
  生产 `innodb_lock_wait_timeout=50` 下的真实形状、慢对象存储 PUT 撑开的锁窗口长度、
  PARSE / CHUNK **handler 体内**的并发、`rejected` 与 `failed` 在真库上**并发结算**。

## 界面本体（本册今天没有它的格）

**「本册今天没有它的格」这句到 2026-12-18 过期**：静态挂载那一格已交（见「同源静态挂载与
第一份前端产物的读数」一节），`frontend/` 已在场。标题按追加式口径原样留着，但今天读它要连着
这一句读——本节从「零格」换成「挂载面 + 骨架已落，管理端三面未落」。**逐格状态只在新节里，
本节其余句子是开册到裁定之间的读数，不改**（改它等于用今天的现量重写昨天的判断）。

**2026-12-17 开册同日用户裁一句：P8 的 Web 界面用 Vue。** 开册时那三条前提至此是
**两条已裁两条未裁**：选型已裁（Vue，本句）、同源已裁（README 阶段表那句，早于本册）、
**部署形态未裁**（同进程挂载还是独立进程 + 反代）、**登录页形状未裁**，所以仍不排顺序。
（登记时的原话是「三条前提没有裁定」，其中「是否同进程托管」那一半把**同源**与**同进程**混成了
一件事——前者是裁决、后者才是待裁，本句按现量拆开。）

**同日晚些（步 A 开工前）又裁三件，上面那句「两条已裁两条未裁」当场过期**：
**部署形态已裁 = `StaticFiles` 挂进同一个 FastAPI 进程**（不是独立前端进程 + 反代）、
**工具链已裁 = 标准 Vite + npm 构建**（用户明否「零构建 vendor」那条备选，所以它不是默认而是裁定）、
首格射程已裁 = **六面齐**。**只剩「登录页形状」一格未裁**，因此本节仍不排 A~F 的顺序，
但它不排的原因从「三条前提缺三」换成「一条」。上面那段按追加式保留作开册到裁定之间的读数。

**2026-12-18 补两件，都是上面那段欠下的**：

- **「六面齐」的「六面」全册未定义**——写下这四个字的人（我）脑中有集合而纸上没有，于是它读起来
  像射程实际是待补。**当时的原话只给了字数没给集合**，此处按今天的落点补一份带日期的定义：
  登录页 / 应用外壳 / 问答面 / 知识库面 / 文档面 / 授权面。
  落点与判据逐面对到文件：`frontend/src/features/auth/LoginPage.vue`、`frontend/src/layout/AppShell.vue`、
  `frontend/src/features/chat/`、`frontend/src/features/kb/`（**未落**）、`frontend/src/features/documents/`
  （**未落**）、`frontend/src/features/documents/AclPanel.vue`（**未落**）。
  现量判据（列已存在的 feature 目录，**不数文件**——数文件是自指计数，见本册那条口径）：
  `ls frontend/src/features`。**三面齐、三面未落**，所以「六面齐」今天是**射程定义**而不是完成度。
- **「只剩登录页形状一格未裁」也过期**：2026-12-18 裁 = **独立 `/login` 整屏居中卡片页，
  无侧栏无顶栏无注册入口**，会话失效退回并保留 `?redirect=`。至此本节开头那几条前提**全裁**，
  「因此本节仍不排顺序」那句的理由从「一条未裁」换成——**顺序改由用户新裁的一句顶替**：
  本轮界面次序 = **先问答面再管理端三面**。所以不排 A~F 后端债顺序那条**仍成立**，成立原因换了。

裁定只定框架，
不带实现细节：Vue 的大版本、构建器、是否引组件库与状态管理，本册**不预设**，属那一格开工时自己判
（预设等于替那一格做一次没跑过读数的裁决）。
**那句「不预设」到同日的计划里就把这三件预设完了**（Vue 3、Vite + vue-tsc、不引组件库也不引 pinia、
首轮不引 vitest 而把它登记成在册债）——本节保留原句是因为它讲的是一条口径而不是一个选项清单，
但今天读它要连着上面那段裁定读，否则会以为工具链还开着。
**而括号里那条「不引组件库」次日就被用户否证**：2026-12-18 裁 **Ant Design Vue**，所以「不引
组件库」是**计划阶段的自设前提而不是裁定**，它一落地就假。剩下两条（不引 pinia、首轮不引 vitest）
经 2026-12-18 的开工复核仍然成立，但**它们现在是被兑现的**（`frontend/package.json` 里确实没有
这两样），不再是「登记的债」。这一发也是本节那条口径的正面例证：**自设前提与裁定的区别，
就在于前者会在下一天变成假话**。

**同日步 A-4 交的是本节的一块前置而不是本节任何一格**：管理端入口按角色条件渲染的数据源
（`GET /v1/whoami` 的 `role` / `display_name`）已落地，所以「界面只能靠调一次受保护端点看 403 凑」
那一档不再成立；**界面本体那一格仍然零格**（`frontend/` 不在场）。读数在「步 A-4 的读数」。
（**「`frontend/` 不在场」到 2026-12-18 假**，新判据与读数见下面「仓库今天是纯 Python 后端」那条
的更正，以及「同源静态挂载与第一份前端产物的读数」一节。）

选型落定立刻带来三笔新债，登记方是这句裁定本身，读数一栏全标**待跑**：

- **仓库今天是纯 Python 后端**（判据 `ls package.json pnpm-lock.yaml yarn.lock web frontend` →
  现量 **0 枚在场**，且 `grep -c 'vue\|npm\|node' pyproject.toml docker-compose.yml` 两份都是 **0**），
  所以引入 Vue 必然带来**第二套依赖管理**与**构建产物怎么进镜像**两件事，
  与 `rules/environment.md` 的 compose 口径、`pyproject.toml` 的依赖清单、`docker*` 的构建上下文**同批动**
  ——这是本册今天唯一一条「已裁但零落点」的在册项。
  **2026-12-18 现量：这条口径那句话起假，且是两半里的一半假。** 同一条判据重跑：
  `ls frontend/package.json frontend/vite.config.ts` → **2 枚在场**（`frontend/` 从此存在，
  `src/` 下 **31** 个 `.ts` / `.vue`）；`grep -c 'vue\|npm\|node' pyproject.toml` 与同形换
  `docker-compose.yml` **仍是 0 / 0**——**假的是「仓内无前端产物」那半，没假的是「Python 侧配置
  零前端牵连」那半**，后者仍成立且是本轮刻意的（`pyproject.toml` 三套工具配置都不扫 `frontend/`，
  所以 `make lint` / `make type` / `make test` 的语义一字未变）。
  于是「第二套依赖管理」从在册项变成**已落地的事实**：`frontend/package.json` +
  `frontend/package-lock.json` 与 `uv.lock` 并存，两把锁互不认识，
  **没有任何一条既有闸读 `frontend/`**（这是本节那条「锚只能是新写的」的同一族，见下面那条更正）。
  「构建产物怎么进镜像」那一半**仍未落**——本仓今天还是没有 Dockerfile，属第 7 格。
- **同源早已是裁决，未裁的是「同进程还是反代」**：`README.md` 阶段表 P8 那一格写明「界面与 API 必须
  **同源部署**（仓内零 `CORSMiddleware`，这是裁决不是遗漏）」，`docs/api.md` 末节也把 CORS 与鉴权、
  限流一起挂在后续轮——**同一个口径的真值在那两处，本册只挂指针**。还开着的是达成同源的两条路：
  `StaticFiles` 挂进同一个 FastAPI 进程，还是独立前端进程 + 反向代理。后者正是下面那笔
  「独立 uvicorn 进程的 cookie 往返无读数」的前提，两格耦合，别分开排期。
  **同日裁的是前者**，所以那笔「独立进程的 cookie 往返」从「待量的前提」换成「本轮不做的通路」——
  它仍是 `README.md` 阶段表 P7 那一格挂给 P8 的在册项，只是 P8 第一轮不再替它负责；
  代价点名：同进程挂载让**静态面与 API 面共用同一个进程与同一份错误处理**，
  而 `tests/test_api_docs.py` 的按类型过滤（只收 `APIRoute`）**看不见 `Mount`**，
  所以静态面没有任何既有闸看守，锚只能是新写的 `tests/test_static.py`。
  **2026-12-18：那句预言兑现了，但兑现形状里有一格比预言更硬**——`tests/test_static.py` 已写下，
  而它自己第一版就有**两发恒绿的空转**（`_leaf_paths` 直读 `app.routes` 顶层，两边都是空列表）。
  根因是登记这条时也没量到的一件现量：**fastapi 0.165.2 的 `include_router` 不扁平化**，业务端点在
  顶层是一枚没有 `path` 属性的 `_IncludedRouter`。所以「静态面没有任何既有闸看守」要补一句：
  **连新写的闸也会空转，除非它先证明自己能数到 `/v1/*`**（正对照那一发是承重件，不是装饰）。
  通用纪律与逐条锚见 `.claude/rules/http-entry.md`「静态挂载与 SPA fallback（P8 第一轮）」一节。
- **`__Host-` 前缀那一格（B 组）与选型相关**：`__Host-` 要求 HTTPS、路径 `/`、**不带端口**，
  而前端 dev server 与后端不同源也不同端口，**开发阶段结构性用不了它**。
  所以 B 组那条「收紧项」在裁同进程托管之前无法验收，判据要连着部署形状一起写。
  **部署形状同日裁了（同进程）**，于是这一格从「前提缺」换成「前提齐但未做」：
  验收要落 dist + `make run` 那一档，而裁反代的话它连落点都没有。

另有三笔已登记的接口形状债明确挂在界面那一格而不是本册 A~F 任何一组
（**上一版这里写「两笔」而下面列三条 bullet**，是登记时的数与集合不符，开册当场改口）：

- **独立 uvicorn 进程里的 cookie 往返仍无读数**：E' 那两档跑的是**同进程 ASGI**（`TestClient`），
  README 阶段表 P7 那一格为此写明「属 P8」。
- **`docs/api.md` 整族示例换成 cookie jar 写法**：登记方是步 D' 的读数（"属 P8 界面那一格"），
  它的前提是界面自己要用浏览器语义发请求。
- **「登录后问一题」这一格要自己承担档位名**：E' 的链只走到 `POST /v1/search`，
  因为生产默认档位在当前凭据上恒回 403（`rules/model-access.md`），挂进收口链会把
  「名册与会话串通了」和「账号有没有该模型权限」混成一团。是范围不是遗漏，登记方：步 E' 第 6 节。

## 步 A 的读数（2026-12-17，A 组第 1 格的后端那一半：知识库读写通路）

状态是**已交付**（lint + type + 全量测试绿），**不是已真跑**：真 MySQL 那一档在
`tests/test_knowledge_bases_mysql.py`，属步 E-1，且它要先有一台升到 head 的库——**新建库要用户明说**。

### 1. 交付清单

- `src/kb/services/knowledge_bases/`（三份模块）：`__init__.py` 是包门面 re-export，
  `reads.py` 装四枚读数、`writes.py` 装两枚写端加四枚形状闸。
  **计划那份文件名是 `creation.py`，实落 `writes.py`**——它同时装 `update_knowledge_base`，
  按原名交付当天那句话就是假话。
- `src/kb/api/knowledge_bases.py` 四枚端点（建库 `POST`、列表 `GET`、详情 `GET`、改名改档归档 `PUT`），
  判据 `grep -c "@router\." src/kb/api/knowledge_bases.py` → **4**。
- `src/kb/api/router.py`：挂载位在 roster 与 documents 之间，那行注释点名「顺序是依赖而不是匹配」。
- `src/kb/db/models/content.py`：三枚列宽常量 `KB_NAME_MAX_LENGTH` / `KB_SLUG_MAX_LENGTH` /
  `KB_DESCRIPTION_MAX_LENGTH` 成为形状闸的唯一真值源（列定义与校验 import 同一批对象，不抄字面值）。
- `src/kb/services/acl/guards.py`：第五枚角色闸 `require_knowledge_base_admin`，复用 `_ADMIN_ROLES`
  与 `_require_role`（**不复制判定**）。`gate` 串写 `knowledge_base_admin` 而不写 `kb_admin`——
  后者是 `UserRole` 的 value，撞名会让日志里「谁拒的」与「他是什么」读成同一件事。
- `docs/api.md`：四枚小节 + 文首「已交付」与文末「本轮未交付」两处改口 + 上传可达码表新增
  「知识库已归档」那一支（`KnowledgeBaseStatus.ARCHIVED` 从此有写者，那句 409 从 HTTP 面不可达变可达）。
- `tests/test_acl_role_gates.py`：`GATES` 登记新闸（**不登记是静默族**，那套三-reason 参数化电池
  吃不到它、当场不红）、`_SHARED_SET_GATES` 扩到四枚、两枚新 `def test_`。

零迁移、零新配置、零新依赖、零新提交点：head 仍是 `0007_auth_session`，`make env-example`
不必重跑，`tests/test_app.py::_COMMIT_QUOTA` **一字未动**——新文件缺表项按 0，
所以「服务层只 flush」是被机器钉住的而不是自觉。

### 2. 判据与现量（每条都跑过）

- 端点枚数：`grep -c "@router\." src/kb/api/knowledge_bases.py` → **4**。
- 路径进 API 面：`grep -rn "knowledge-bases" src/kb/api/ | wc -l` → **5**，
  而端点是 **4** 枚——多出的一枚是 `router.py` 引用这条判据的散文。**判据自污染又一发**，
  所以这条只能点名读、不能当枚数用。
- 构造点（**必须对 HEAD 跑**）：`git grep -n "KnowledgeBase(" HEAD -- src/kb` → **1 行**（类声明，
  步 A 未提交）；工作树裸 `grep -rn` → 5 行（把本包模块头与 `writes.py` 那句引用数进去）。
  本包的构造点：`grep -rn "= KnowledgeBase(" src/kb` → 唯一命中 `services/knowledge_bases/writes.py`。
- `grep -rn "insert(KnowledgeBase" src/` → **0**。这一格因此与 `department_membership` **相反**：
  那条表走 Core 侧 `insert()`，构造点判据按形状看不见它；本包走 ORM 构造点，**判据看得见**。
  这个对照值得留下——它说明「构造点判据会漏内容」是那条表的性质，不是这条判据的普适性质。
- 第五枚闸：`grep -rn "require_knowledge_base_admin" src/kb --include='*.py'` → **9**，
  分解是 def 1 + `__all__` 1 + import 1 + **生产调用 2** + 散文 4。
- 归档档有写者：`grep -rn "KnowledgeBaseStatus.ARCHIVED" src/kb --include='*.py' | wc -l` → **4**。
- 角色读与 whoami（A-4 未交的两条锚）：`grep -c "cast(User.role" src/kb/services/roster/users.py`
  → **4**；`grep -c "role" src/kb/api/whoami.py` → **0**。
  **两条同日过期**（步 A-4 交完，判据与分解在下一节第 2 小节）。这里只补一条口径：兑现后第二条
  裸词判据量到 **5**，其中四枚是 docstring 散文、只有 1 枚是可执行的键
  （`grep -c '"role":' src/kb/api/whoami.py` → **1**）——**「0 → 非 0」是可用锚，词频不是**。

### 3. 基线读数（规矩 24）

- `make lint` → All checks passed!；`make type` → Success: no issues found in **199** source files。
- 三份点名文件：`uv run pytest tests/test_acl_role_gates.py tests/test_api_docs.py tests/test_app.py -q --no-cov`
  → **85 passed / 46 warnings / 10.81s**（warnings 按三件事引用：pytest 直跑 / **不带** `--cov` / 三个文件）。
- `make test-cov`（最终交付树、独占工作树）→ **5949 passed / 0 failed / 25 skipped / 97%**，
  TOTAL **15659 句缺 415**；warnings 按三件事引用（`make test-cov` / 带 `--cov` / 全库）⇒ **141 枚**，
  秒数 **172.69s**（只作现量，不是常数也不是身份）。
- `uv run pytest --collect-only -q --no-cov | tail -1` → **5949**：`collected − passed = 0` 而 skip 有 25，
  再撞那条「模块级 skip 不进 collected」。
- 独占性按步 D' 起的判据量：窗口前后各取一次 `git status --short` 再 diff → **输出为空**（8 行逐字相同）。
- 账三条：**passed +23**（5926 → 5949）唯一来源是 `tests/test_acl_role_gates.py`——把 HEAD 版临时复制成
  `tests/zz_head_check_role_gates.py` 量得 collect **25**，本文件现 collect **48**，差额 **23** 逐字对上
  （量完即删）。**collected +23 与 passed +23 同数**：本步没有新增文件级 skip。
  **缺行 351 → 415 的差额恰好 = 新文件未覆盖语句小计 64**（判据
  `uv run coverage report -m --include='src/kb/api/knowledge_bases.py,src/kb/services/knowledge_bases/*'`
  ⇒ api 39/0、`__init__` 3/0、`reads` 68/7、`writes` 149/57，小计 **259 句缺 64 / 75%**），
  所以 **98% → 97% 完全归因给「服务层专门用例未交」（步 E-1）而不是任何一笔回归**。
  句数 +267 对新文件 259 的差额 8 落在本步改动的存量文件上。
- **`api/knowledge_bases.py` 那 100% 不是验收覆盖**：它唯一的读者是
  `tests/test_api_docs.py::_CALLS` 的四发真打，那只供字段表形状（规矩 20 的文档对拍），
  一根业务断言都不在里面。别把它读成「四枚端点已验」。

### 4. 本步写下、又被现量否证的两句假话（回扫抓到）

- `guards.py` 那句「`cast(User.role` 的读**为 5**」：现量 **4**——第五枚是 A-4 才要添的，
  我把没写的那一行按完成时态登记了。改成「现量 4 + 按函数名点名四条」（`list_users` 的回显、
  `resolve_user` 的写前快照、`_find_username` 的撞名预检、`_live_super_admin_ids` 的谓词）。
- 同处还写道 `api/whoami.py` 的两格展示字段「走 `read_actor_facts`」：**那枚函数不存在**（属 A-4）。
  改口成「**不走这里**，等的是 `services/roster/users.py` 里一枚还没写出来的函数」。
  `tests/test_acl_role_gates.py` 同一族枚举里也带过它，一并剥。
  复扫判据 `grep -rn "read_actor_facts" src/kb tests` → 现量 **1**，且那一处明写未交付
  （这条 grep 抓的是散文而非 def，所以「1」是残留引用数而不是实现数，别读成已落）。
  **那枚函数同日就在步 A-4 落了**，所以上面两句（含这条改口）保留作 12-17 早间的读数，
  不再是今天的形状。
- 连带一发工具侧读数：改口后那一行 101 字符，`make lint` 当场红在 E501——
  中文行撞线是本仓的常客，压法是删掉举例而保留判据命令（那条命令指向别的文件，结构上抓不到自己）。

### 5. 计划被现量否证的一处形状

计划写「把角色读抽成 `guards.read_user_role`，全仓仍只有一份」。它撞在本步自己新写的那条闸上：
`tests/test_acl_role_gates.py::test_the_role_read_lives_in_exactly_one_function` 的 `_tree()`
只解析 `guards.py`，而 `services/roster/users.py` 那四条 `cast(User.role, …)` 是**不同语义的读**
（回显 / 快照 / 预检 / 计数），抽进 `guards` 会让「恰好一条 select」这条判据要么红、要么被放宽。
裁决是**不抽**：判定读留在 `guards._require_role`，回显读另立 `services/roster/users.py:read_actor_facts`
（属 A-4，**同日已交**，落点与它自己的三条取向差异见下一节）。两种坏法因此不同——判定读遇到脏值必须 fail-closed 换 403，回显读该把脏值原样交出去，
否则运维看不见自己塞进去的是什么。

### 6. 未验 / 在册（别读成已做）

- **真 MySQL 一档未跑**（步 E-1）：本轮要拿的两条读数——`utf8mb4_0900_ai_ci` 折叠大小写下
  `HR` 与 `hr` 撞同一枚 slug 键（是 1062 还是我们的 409）、以及「归档后上传确实 409」——
  **今天只有替身级**。slug 派生走 ASCII 小写折叠是**照已知方言事实写的防御**，不是本轮量过的结论。
- **替身级 HTTP 用例未写**（步 E-1）：`src/kb/api/knowledge_bases.py` 与 `services/knowledge_bases/**`
  缺的那 64 句集中在**服务层直调**的形状——`reads.py`：`list_knowledge_bases` 的 `page_size` 形状闸、
  整支 `after_id` 游标（含越界夹取那两行谓词）、`read_knowledge_base_detail` 的 `NotFoundError`；
  `writes.py`：四枚形状闸的非 happy 支（含 `derive_kb_slug` 回落 `kb-<digest>` 那一支）、
  `create_knowledge_base` 的预检冲突支与整支 `except IntegrityError`（认不出约束要原样上抛那半尤其承重）、
  `update_knowledge_base` 的 `unchanged` 重放支、以及三枚助手 `_write_not_applied` / `_slug_taken` /
  `_read_slug_occupant` 的函数体。
- **冒烟读数来自不入库的 `/tmp/kb_smoke.py`**（重放、撞键、跨档角色闸拒登、四发形状闸脏值、
  列表 / 详情 / 归档 / 空转 / 查无此行各一发，全绿）：它**不随提交活下来**，所以那批数只能当
  「本步自测跑过」的登记，不能当验收证据；E-1 要把它们补成用例。
- **A-4 未交**：`GET /v1/whoami` 没有 `role` 也没有 `display_name`（判据见第 2 节末条），
  所以管理端入口的条件渲染还没有数据源——步 D 之前它只能按「调一次受保护的端点看 403」凑。
  **同日兑现**：下一节是它的读数，「凑 403」那一档因此不再是唯一形状；但**替身级不等于真跑**——
  whoami 的两格仍未在真 MySQL 上量过（见下一节第 8 小节，并带一条界面口径）。
- **派发：本包一派不派**，且它与 `services/roster/` 是**相反的理由**（名册不派是因为主体集查询期现算；
  知识库不是主体集的来源）。若将来加「归档级联收回文档可见性」那一格，**必须同批接上派发**，
  口径写在 `services/knowledge_bases/__init__.py`。
- 四格刻意不留占位：`owner_id`、`profile_id` 的写入通路、`slug` 改名、知识库本身的删除通路
  （`document.kb_id` 是 `RESTRICT`，软删要先裁「库非空能不能删」）。
- **端点总数不写**（步 Z 口径），本册因此没有「全仓现在几枚」这句话。
- 继承在册未动：限流、`__Host-` 前缀、口令复杂度、pepper 来源、`label` 族写端、部门 PUT、
  用户删除通路、改口令 / 复权 / 降档。

## 步 A-4 的读数（2026-12-17，`GET /v1/whoami` 补 `role` 与 `display_name`）

状态是**已交付**（lint + type + 全量测试绿 + 七发变异各拿到红），**不是已真跑**：
这一格没有新文件级的真库用例，脏值那一支在真 MySQL 上只有机制推理（见第 8 小节）。

计划里这一格的措辞是「把角色读抽成 `guards.read_user_role`，全仓仍只有一份」，
**它被本步否证并换了形状**：判定读与回显读必须分家，理由不是整洁而是**两种坏法相反**
（脏值一边 fail-closed 换 403、一边原样交出），且抽进 `guards` 会撞步 A 自己那条
`test_the_role_read_lives_in_exactly_one_function`（那条闸的射程只有 `guards.py`，
见步 A 第 5 节）。落点因此是 `services/roster/users.py:read_actor_facts`。

### 1. 交付清单

- `src/kb/services/roster/users.py`：`ActorFacts`（frozen + slots，**只有两格，不含 `status`**）
  与 `read_actor_facts`，模块头添**口径九**（不取锁 / 脏值原样交出 / 行不在回 `None`，
  并明写谓词里没有 `deleted_at.is_(None)` 是判定不是漏写）。
- `src/kb/api/whoami.py`：两枚键 + 第二枚依赖 `SessionDep`——本端点从此**第一次读 `user` 表**。
  键**永远在场**，查不到时两格给 `null` 而不新造可达码（省略键会让界面与契约各多一条分支）。
- `src/kb/services/roster/__init__.py`：re-export 两枚新符号（`ActorFacts` / `read_actor_facts`），
  并把「锁定读计数」那条判据从裸名换成调用式（第 2 小节）。
- `src/kb/services/acl/guards.py`：把步 A 留下的期货口气（「等的是还没写出来的那枚函数」）改口，
  角色读枚数 4 → 5 并点名新增那处。
- `.claude/rules/http-entry.md`「名册写端一族」加一条锁位追加、whoami 那一节重写「三道闸两种答案」；
  `.claude/rules/acl.md` 给「全仓第一次读 `user.role`」补「不是唯一一处」；
  `docs/api.md` 字段表两行 + 粗体句（**主体集只回计数，不回拼好的串**）。
- 测试：`tests/test_roster_users.py` +7、`tests/test_api_identity.py` +2（另**改名** 1 发不加数）、
  `tests/test_api_docs.py` 与 `tests/test_acl_role_gates.py` 各改 docstring / 枚数句。

零迁移、零新配置、零新依赖、零新提交点：`tests/test_app.py::_COMMIT_QUOTA` 与
`tests/test_process_worker.py::_ENTRY_TX_QUOTA` **一字未动**——whoami 是只读端点，
服务层那一枚新函数按包纪律只 flush 且今天根本不写。

**为什么不复用 `resolve_user`**（本步唯一的架构取舍，值得单写）：它是 `with_for_update`
的写前快照读，服务的是「读前态 → 判差集 → 写」。回显读没有写，复用它的代价是把
**全站最热的只读端点排在管理员 PUT 的行锁后面**（`get_session` 在响应之后才提交，
锁按住到 teardown——同一条机制写在步 C' 的 rules 追加里）。
三种取向（判定 / 写前快照 / 回显）因此**刻意不统一**，各自的主语写在各自的函数头。

### 2. 判据与现量（每条都跑过）

- 角色读枚数：`grep -c "cast(User[.]role" src/kb/services/roster/users.py` → **5**（步 A 那格 4）。
  **字符类写法是必需的**：裸 `cast(User.role` 今日同为 5，但 `users.py` 模块头那句话里带这个串，
  下一位改措辞时就会被自己的判据抓到——与步 A 第 4 节那条 E501 是同一族的预防。
- 新函数分解：`grep -rn "def read_actor_[f]acts" src/kb` → **1**（定义恰一枚）。
  裸名 `grep -rn "read_actor_facts" src/kb tests` → **25 处 / 6 文件**，可执行只有 **6**
  （def 1、`users.py` 与 `__init__.py` 各一枚 `__all__` 串、`__init__.py` 的 import-from、
  whoami 的 import 与调用），其余 19 处是散文。**这条判据在兑现前测「还剩几处没落」、
  兑现后测「一共有几处提到」——同一句话换义而不换形**，所以步 A 那个「1」不能与今天的「25」对拍。
- 端点侧：`grep -c '"role":' src/kb/api/whoami.py` → **1**、`grep -c '"display_name":' …` → **1**、
  `grep -c "@router\." src/kb/api/whoami.py` → **1**（没加端点）。
  步 A 登记的 `grep -c "role" src/kb/api/whoami.py` 现量 **5**，其中 4 处是 docstring——
  **「0 → 非 0」是可用锚，词频不是**。
- 键集：`tests/test_api_identity.py::_WHOAMI_KEYS` 现量 **8** 枚（原 6 枚 + 本步 2 枚）。
- 锁位没被本步改动：`grep -rn "[.]with_for_update(" src/kb/services/roster/` → **2**，
  成员仍是点名的 `resolve_user` 与 `_live_super_admin_ids`。
  **而旧的那条裸名判据 `grep -rn with_for_update …` 现量 3**——多出的那枚是
  `services/roster/__init__.py` 模块头条那句「计数 …」本身，**它从步 C' 起就在**，
  所以 C' 记 1 而量 2、D' 记 2 而量 3：**记的数对（锁位真的只有那些），写下的命令坏**。
  本仓「判据自污染」第五发（前四发点名在 `CLAUDE.md` 规矩 19 那一族与 `core/credentials.py` 函数头）。
- 用例枚数：`grep -c '^def test_' tests/test_roster_users.py` 80 → **87**；
  `tests/test_api_identity.py` 19 → **21**（改名那一发不增数）。
  collect 分别是 **113 / 37**（判据 `uv run pytest <两文件> --collect-only -q --no-cov` → 150），
  **字面枚数与 collect 差额来自参数化，别互为顶替**（同规矩 24 那族）。
  **上面那条裸名命令在本册被逐字写了一次**——它不在 `[.]with_for_update(` 那条判据的射程里
  （那条只看 `src/kb/services/roster/`），但**任何全仓扫这个词的管道今后会抓到本册这一行**，
  属规矩 25 那条「复扫散文举出被排除的形状」的同族，登记而不是回避。
- **规矩 25 三形状复扫（本步 touched 的活文档 + `src/` 的 docstring）**。三条管道，
  前两条是同一条判据换字符类：`grep -oE '\.(py|md):[0-9]+' <文件> | wc -l`、同形换
  `grep -oE '[^0-9A-Za-z.]:[0-9]{2,}'`；第三条是拿同一管道跑 `git show HEAD:<文件>`，
  它答的是「**本步添了几枚**」而不是「此刻有几枚」——只有前一条数会读成债。逐格：
  **`docs/api.md` 0、`.claude/rules/acl.md` 0、`CLAUDE.md` 4（HEAD 同为 4）、
  `.claude/rules/` 全族 11（HEAD 同为 11）**——所以本步在 rules 与 `CLAUDE.md` 两面**添了零枚**，
  机制与 C' 那一格相同：新写的指针一律是路径 / 小节名 / 测试函数名 / 符号名，
  而 `services/roster/users.py:read_actor_facts` 冒号后跟的是标识符，同一条 grep 结构上抓不到它。
  **`http-entry.md` 那 5 枚第一次给分解**：3 枚第四族（`.venv` 里已钉版本的上游坐标）
  + 2 枚第五族（「关于行号的行号」，AD / AF 那两条口径里被引证的坏例子），**活指针 0 枚**。
  本 bullet 上一版在这里写的是「两处命中」——**被本条否证**（判据同一条，HEAD 也是 5），
  它数的是第五族而漏了第四族；结论「不在射程内、不清零」不变。
  **本册自己 2 枚**（判据同一条管道），两枚都是下面那笔漂移沿革**引证**的同一个旧值——
  一枚在散文里、一枚在那条 grep 判据命令本身（性质同 `http-entry.md` 里的第五族）——
  于是**本 bullet 上一版那句「本册零命中」被本条复扫当场否证**。它属第 5 小节那一族
  （那里记到五发，本小节另有三发同族，追加写在第 5 小节那句计数之后）——**两族都不发序数**，
  因为序数每加一条就要重数一遍而没有任何东西钉着它（同规矩 25 那条计数债）。
  `src/` 抓到**一枚活指针并当场改掉**：`guards.py` 的 `_refused` docstring 引那个旧值
  （`core/errors.py:134`），而那句 `logger.warning("app_error", …)` 今天量在 **202 行**——
  **写下时大概是对的，此后没有任何东西让它保持对**（判据 `grep -n 'logger.warning("app_error"' src/kb/core/errors.py`）。
  改道成符号名 `core/errors.py:register_error_handlers`。
  **同一个旧值另有两枚活在 `tests/`**（`test_acl_role_gates.py` 两处注释），本步未清——
  `tests/` 不在规矩 25 那六面活文档的射程里，它属 AF 登记的「`tests/` 102 处」那一桶。
  判据 `grep -rn "core/errors.py:134" src tests | wc -l` → **2**（`src/` 那半已被本步摘掉）。
  **它不是漏网**：P6 步 AF 那格写的是两件事——「本轮 `src/` footprint 4→0」与
  「**在册未清**：`src/kb` 72 处 / 35 个文件」，判据 `git show 229b638:src/kb/services/acl/guards.py`
  对同一条 grep 现量**该指针在 AF 交付树上就在**，即它是那 72 处里的一枚。
  **本步顺手清掉其中一枚，并第一次把「行号会漂」量成一个可核对的差而不是修辞**：
  那句 `logger.warning("app_error", …)` 在 `core/errors.py` 里的位置是
  **134（写下当天，判据 `git show 9648a38:src/kb/core/errors.py`）→ 199（步 B' 那发 +65 行）
  → 202（今天）**，**累计漂 68 行**；而**这两个施加方一次都没有触碰 `guards.py`**——
  指针坏掉不需要有人去改引用它的那份文件，这正是规矩 25 把「复扫」列成固定动作而不是可选的理由。
  改道后的形状（`core/errors.py:register_error_handlers`）随文件重排不动，且仍指得到那一条语句。
  裸冒号那一族**逐文件给数而不是给合计**（判据同上一条管道，逐个文件跑，除本册之外**HEAD 与今天逐格相同**）：
  `docs/api.md` **7**（分布在**三**行，示例 JSON 里的整数与字节数，逐条读完零枚行号；
  本条第一版写的是「两行」，重跑同一条管道量到三行，HEAD 亦为三行——那句话不是漂移而是写错）、
  `.claude/rules/http-entry.md` **1**（「引用别处的句子要嘛逐字抄、要嘛写句面」那一节里，
  复述那个被剥掉的坏出处时留下的裸号，第五族）、
  `CLAUDE.md` **2**（同一枚 RustFS 控制台端口两处，规矩 25 那格自己点过这一族噪声）、
  `.claude/rules/acl.md` **0**、**本册改写后 0**。
  **本 bullet 上一版在这族写的是「`docs/api.md` 八处」与「本册与两份 rules 零命中」——两句都被本条否证**：
  实为 7 处，而两份 rules 里 `http-entry.md` 有 1 处。与上面那处同类：**只错在数，不错在结论**
  （那批命中确实都不该行号清零，规矩 25 的判定不变）。
  **本册那个「0」是改写之后才成立的**：本条第一版为了说明「命中是端口与被剥的坏出处」，
  把两种被排除的形状**逐字举了出来**，于是那条管道当场抓到本册自己（0 → 2 → 改写后回到 0）——
  这是规矩 25 那条「复扫用的散文不许举一个被排除的形状」在本步**当场兑现**的一发，
  处方不是「记得别写」而是**指称用描述而不是复举**（上面那些逐文件读数因此写成「同一枚 RustFS 控制台端口」「那个被剥掉的坏出处」）。

### 3. 基线读数（规矩 24）

- **交付树那一通**（独占窗口：跑前跑后各取一次 `git status --short` 再 diff → **输出为空**，14 行逐字相同）：
  `make test-cov` → **5958 passed / 0 failed / 25 skipped / 97%**，TOTAL **15671 句缺 415**；
  warnings 按三件事引用（`make test-cov` / 带 `--cov` / 全库）⇒ **141 枚**；秒数 **173.96s**（只作现量）。
  `uv run pytest --collect-only -q --no-cov` → **5958**，`collected − passed = 0` 而 skip 仍是 25
  （又撞「模块级 skip 不进 collected」）。
- `make lint` → All checks passed!；`make type` → Success: no issues found in **199** source files
  （**文件数与步 A 相同**：本步零新 `src/` 文件，判据 `git diff HEAD --name-status | grep "^A.*src/"` → **空**）。
- 账三条：**passed +9**（5949 → 5958）= `tests/test_roster_users.py` 的 +7 + `tests/test_api_identity.py`
  的 +2（改名那一发不增数，判据见第 2 小节）；**collected 同步 +9 ⇒ 本步没有新增文件级 skip**；
  **句数 +12**（15659 → 15671）而**缺行 415 → 415 一字未动**——新落的 12 句（`ActorFacts` 的
  dataclass 声明、`read_actor_facts` 函数体、whoami 的两枚键与第二枚依赖）**全部有断言覆盖**，
  所以百分比不动不是因为「改动太小」，是因为它没带未测分支进来。
  逐文件：`src/kb/api/whoami.py` 12 句**缺 0**、`src/kb/services/roster/__init__.py` 5 句**缺 0**、
  `src/kb/services/acl/guards.py` 47 句**缺 0**（判据 `uv run coverage report -m --include=…`）；
  `users.py` 218 句缺 4，四处全在 `read_actor_facts` **之外**（`_checked_role` / `_checked_status`
  的脏输入支，存量债，非本步引入）。
- **本册第一次拿到「docstring 上方加行会伪造出一笔回归」的读数**：交付前我又给
  `services/roster/__init__.py` 的模块头补了那段判据改口（**上方**加 6 行），拿**同一份**
  `.coverage`（测量时刻在编辑之前）重跑 `coverage report` → 报 **缺 416**，phantom 恰好落在那份文件
  的 `__all__` 赋值那一行（行号 87 → 93）。**归因是现量的而不是推的**：等树再稳定、重跑一整通
  `make test-cov`，同一文件回到 **5 句缺 0**、TOTAL 回到 **缺 415**。
  **与步 C' 那条正好互补**：「docstring **内部**加减行不改语句集合」（所以改四处 docstring 而基线逐字不变），
  但 docstring **上方**加行会把它下面所有语句的起始行整体推走。
  **口径因此是：`coverage report` 只在它与被测树同一时刻成立，跨编辑不可重放**——
  要引用缺行数只能抄当时那一通的输出，事后 `report` 会造出一笔不存在的回归。
- **两通之间的十一步秒差本身也是一发**：前一通 **184.98s**、交付这一通 **173.96s**，
  两通的 passed / skipped / warnings / 覆盖率 / 句数 / 缺行**逐字相同**，差额只有
  `guards.py` 那处 docstring 换行（判据 `git diff HEAD -- src/kb/services/acl/guards.py`）——
  两件事一次拿到：**改了 `src/` 而基线不变**（机制是 `--cov` 的语句集合按 AST 起始行记，
  docstring 内部换行不改它）与**同一个数可以配任意秒数**（别把「秒数变了」读成回归，
  也别把「秒数没变」读成同一棵树——步 D' 那格已量到同一个 172.21s 出现在两棵差异巨大的树上）。
- 五文件定点（同批更早一次，改 `docs/api.md` 之前）：
  `uv run pytest tests/test_roster_users.py tests/test_api_identity.py tests/test_app.py tests/test_api_docs.py tests/test_acl_role_gates.py -q --no-cov`
  → **235 passed / 46 warnings / 14.85s**（warnings 三件事：pytest 直跑 / 不带 `--cov` / 五个文件）。
  选这五份的理由是它们是本步改动的**全部读者**：两份新用例、提交点配额表、字段表对拍、角色闸电池。
- 定点回归（交付前）：`uv run pytest tests/test_api_docs.py tests/test_api_identity.py -q --no-cov`
  → **51 passed / 2 warnings / 6.26s**（warnings 三件事：pytest 直跑 / **不带** `--cov` / 两个文件）。
  这一发是 `docs/api.md` 那行 `role` 描述改口之后补跑的——字段表对拍按**字段名**说话，
  描述文字换了它不该红，量到它确实不红（而不是假定）。

### 4. 三道闸两种答案（本步最值钱的一发）

「给既有端点加字段会不会红」今天有确定答案，而且是**不对称**的：

| 闸 | 位置 | 加字段时 | 本步实测 |
|---|---|---|---|
| ① 键集字面量 | `tests/test_api_identity.py::_WHOAMI_KEYS` | **红** | 摘掉 `role` 键 → `assert {...} == {...}` Extra items in the right set |
| ② 字段表对拍 | `tests/test_api_docs.py::test_the_documented_response_fields_are_the_real_ones` | **双向红** | 代码多回一格而 `docs/api.md` 未写也红（量法：塞一格 `zzz_extra` → 1 failed / 13 passed） |
| ③ 泄漏负断言 | `tests/test_api_docs.py::test_whoami_records_only_the_counts` | **不红** | `_LEAKY_FIELDS` 五枚名单不含 `role`，`_LEAKY_SUFFIXES` 是 `_ids` / `_refs` / `_names`（**复数**）而 `display_name` 是单数 |

三条口径由此立住：**同步 `docs/api.md` 不是自觉而是被 ② 推着走**（它是双向的，
所以「代码改了文档没改」与「文档写了代码没回」同样当场红——这一点本册此前无人写清）；
③ 那一族按名字说话，**结构上挡不住一个新字段名**，它守的是「主体串不外发」而不是「键不变」；
①② 两道闸**独立钉同一格**，删掉其中一道不会让另一道变宽。

### 5. 本步写下、又被现量否证的句子（本节三句，另有三句登记在第 2 小节）

- 我往 `.claude/rules/http-entry.md` 写了「加字段必红，而 `tests/test_api_docs.py` 那族按字段名
  集合的负断言抓不到它」——句子本身对，但**读起来像「那个文件对 whoami 的字段什么都不抓」**。
  塞 `zzz_extra` 现量当场否证那个误读（`1 failed, 13 passed`），于是那一条重写成上面那张表。
  **本册「本步写下又被现量否证」那一族到本格累计五发**（步 A 第 4 节两发 + 本节三发），
  五发全是自己写的口径或自己写的数，**没有一发是 inherited 的假话**。
  **追加：第 2 小节那条规矩 25 复扫又抓到三发**（本册「零命中」实为 1、`http-entry.md`「两处」实为 5、
  `docs/api.md`「八处」实为 7），三发同样是自己写的数，且**全部只错在数而不错在结论**——
  读数归到第 2 小节而不并进本句，「五」是本句写下那一刻为真的数。
- 锁位那条判据（裸名 `grep -rn with_for_update …`）**在我改口时才发现它一直抓到自己**：
  第 2 小节那组「C' 记 1 量 2 / D' 记 2 量 3」不是本步弄坏的，是它从写下那天就这样。
  处置是**换调用式而不是改数字**——两处结论本来就对。
- `docs/api.md` 新写的那行 `role` 我列了四枚角色值，**漏了 `auditor`**（现量
  `src/kb/db/models/enums.py:UserRole` 是五枚，判据 `grep -c " = \"" src/kb/db/models/enums.py`
  不按枚举切会混进别的类，所以这条只在源码里点名数成员）。
  **同一份 `docs/api.md` 的 `GET /v1/users` 字段表里那枚 `role` 本来就列全五枚**——
  也就是说这不是「不知道」而是**没有去抄已有的那一处，凭记忆重列了一遍**。
  这就是「不许有第二份真值源」那条口径的具体下场：它坏的时候不报错，只在一行里少一个成员，
  而字段表对拍那道闸按**字段名**说话（`test_the_documented_response_fields_are_the_real_ones`），
  **对描述文字是瞎的**。处置：新那行改成「原值 + 成员集合见 `UserRole`」并补上五枚，
  另把脏值语义（枚举外原值照抄、MySQL 上读成空串、不折成 `null`）写进同一行——
  那半句本来只在 `users.py` 口径九里，界面那一格（步 D）是唯一会踩它的读者，
  不落到对外契约上就会被读成「`role` 只会是五枚之一」而写出按值分派的分支。

### 6. 名字债的判定（不改名，改 docstring）

- `tests/test_api_identity.py::test_whoami_returns_counts_only` → 改名
  `test_whoami_returns_principal_counts_and_two_self_cells`：它现在断的就不止计数，
  且**没有别处按旧名引它**。
- `tests/test_api_docs.py::test_whoami_records_only_the_counts` → **不改名**，只改 docstring 首句
  （「**没有主体集合形状的字段**」）并写明「名字里的 only the counts 从 A-4 起只描述闸、
  不描述端点」。理由是 `docs/progress/p7-round2.md` 步 A'-2 按这个名字引了一条 **dated 读数**——
  **测试函数名是规矩 25 三种合法指针之一，被已收口台账引用时改它等于改写昨天的读数**。
  同一族判据：`grep -rn "test_whoami_records_only_the_counts" docs/` → 现量非 0 时才成立。

### 7. 变异复验（七发，各拿到红，归属互不相同）

| 编号 | 改坏什么 | 红的用例 | 红话要点 |
|---|---|---|---|
| M1 | `read_actor_facts` 摘掉 `cast` | `test_a_dirty_role_is_handed_over_verbatim_rather_than_raised` | 裸 `LookupError: 'overlord' is not among the defined enum values` 从行加载期冒出来（正是规矩 11 那一支） |
| M2 | 摘掉 `tenant_id` 谓词 | `test_the_echo_read_stays_inside_the_tenant` | `assert ActorFacts(role='kb_admin', …) is None` |
| M3 | 显示名不做 `None` 判 | `test_a_blank_display_name_echoes_as_none_not_as_the_word_none` | `assert 'None' is None`——`str(None)` 那种「空值长成字面量」的经典坏法 |
| M4 | 补上软删过滤（不该补） | `test_the_echo_read_still_answers_for_a_tombstoned_row` | `assert None is not None` |
| M5 | 给回显读加锁（不该加） | `test_the_module_writes_no_commit_and_locks_only_the_two_named_reads` | 名字集合多出 `read_actor_facts`；**红的不是行为用例**——SQLite 上 `FOR UPDATE` 编译期即丢，替身级跑不出等待 |
| M6 | whoami 摘掉 `role` 键 | `test_whoami_returns_principal_counts_and_two_self_cells` | 键集对拍 Extra items |
| M6b | 同一发改动 | `test_the_documented_response_fields_are_the_real_ones` | `GET /v1/whoami 的响应字段表与实际不符`——一发变异同时撞两道闸，即第 4 小节 ①② 的独立性 |

**M5 与 M4 是「反向变异」**（加不该加的、删不该删的各一发）：这一格的承重内容恰恰是两条
「不做」的决定，只测「做了什么」的变异集挡不住它们。

### 8. 未验 / 在册（别读成已做）

- **真 MySQL 一档未跑**：脏角色值在 `user.role` 上今天只有替身级（SQLite 抛 `LookupError`，
  `cast` 后原样交出）。真库那一支按规矩 11 的机制会**静默折成空串**，于是 `ActorFacts.role == ""`
  而**不是 `None`**——这是机制推理，不是本步读数（`ingest_job.status` 那格 2026-12-14 步 W 才是实测）。
  **连带一条界面口径**：步 D 管理端入口的条件渲染必须写成「`role` 不是 `kb_admin` / `super_admin`
  即隐藏」，**不能写成「`role` 为 `null` 才隐藏」**，否则 MySQL 上的空串那一档会让入口照显示、
  点进去被服务端 403——那正好是「界面 hide ≠ 安全」那一条要防的形状。
- **缝级锚而不是端点级证据**：「库里查不到这一行」这一档 HTTP 面够不着
  （`api/identity.py` 在任何文档读之前就把查无此人挡成 403），所以
  `test_whoami_keeps_both_keys_when_the_user_row_is_gone` 是 monkeypatch
  `kb.api.whoami.read_actor_facts` 回 `None` 打的**缝**，钉的是「两键永远在场 + 值为 null」
  这个响应形状，不主张端到端可达。
- **`ActorFacts` 不含 `status`** 是判定：管理端入口不需要「他是否停权」（能登进来就没停权），
  多带一格就多一条「界面替服务端猜人还能不能用」的通路。若将来要显示在职状态，那是另一格判据。
- 显示名宽度：列是 `String(128)` 且写侧 `checked_display_name` 同帽，所以回显不需要截断；
  **这一句按列宽推理，未按真库超长行量过**（DBA 手工写入超长值在 MySQL 上是截断还是报错，
  取决于 `sql_mode`，本轮未量）。
- `tests/test_acl_role_gates.py` 那道「只解析 `guards.py`」的闸**看不见跨文件加读**——
  本步加 `read_actor_facts` 时它不红（当场量到，不是推的）。它的措辞已从「全仓」收窄成「本文件」
  （步 A 立），本步只把里面那句「另有四条」改成「另有五条」并点明这一点。

## 一步文档面重构的读数（2026-12-18，零 `src/` 零 `tests/`，只动 `CLAUDE.md`）

### 1. 这一步的起因，与三条被否证的前提

用户要求「重构 CLAUDE.md，解决超过 40K 字符的问题」，并给出四条通用拆分去向（rules / skills / Memory /
去重）。开工前现量，**四条前提里三条在本仓不成立**，逐条带命令：

- **「当前 116.9K 字符」是过期读数**。那条数字属于 `docs/archive/CLAUDE.md.2026-12-12.md`
  （判据 `wc -m < 那个文件` → 116,904）。今天磁盘上的 `CLAUDE.md` 是 **55,415 字符 / 914 行**
  （判据 `wc -m CLAUDE.md`、`wc -l CLAUDE.md`）——2026-12-12 已拆过一轮（14 份 `rules/*.md` + 7 枚
  skill 都在册），这一轮治的是**复胖**不是首拆。区别决定做法：首拆要建目的地，复胖只需认账
  「长回来的那部分本就不该住这里」。
- **「拆 Go 规范」在本仓无物可拆**。判据 `find . -name '*.go' -not -path './.venv/*'` → **0 命中**。
  本仓纯 Python 3.13 / FastAPI。按通用模板新建 `rules/golang-*.md` 等于凭空造一份没有执行者的口径。
- **「历史问题整理到 Memory」与本仓既有纪律相反**。实测：`docs/progress/` 已按轮持有全部 dated
  证据本体（`p7-round2.md` 一份就 224,563 字符，判据 `wc -m`），而规矩 25 的例外条款明写「已收口的
  历史台账是带日期锚点的证据本体」。Memory 是用户级、一事实一文件、跨项目加载——把逐格读数塞进去
  会同时坏掉两件事：memory 索引每次进上下文，且「追加式改口」那条纪律失去落点。**已就此问用户，
  裁定：走台账。**

### 2. 胖子在哪里（量化切分，不是印象）

判据是一份脚本，按 `^## ` 切顶层节再 `len()`：

| 小节 | 字符 | 占比 |
|---|---|---|
| **现状** | **40,107** | **72.4%** |
| 跨模块硬规矩（25 条） | 11,977 | 21.6% |
| 改什么先读哪份 | 1,810 | 3.3% |
| 常用命令 + 文件头 | 1,490 | 2.7% |

**结论与直觉相反**：超标不是因为规矩多，是因为**进度叙事长在文件里**。而 25 条规矩合计只占 21.6%，
其中两条内部又长着 dated 移植——规矩 2 单条 3,671 字符（含 9 个日期锚、12 处「判据」），
规矩 25 单条 2,557 字符（含 10 处「判据」）。判据：
`uv run python` 取 `(?m)^(\d+)\. ` 切条后 `len()`，日期锚按 `2026-\d\d-\d\d` 计。

### 3. 「现状」是复述还是证据本体——这条决定能不能删

**不许按印象删**（skill §7 与安全约束都指着这里）。做了两层核对：

- 抽样层：取 20 个独特片段回查 `docs/progress/`，14 个逐字命中；剩 6 个「仅本文有」逐个换关键词复跑
  （`0.053` / `191.54` / `反序` / `package.json` / `当场核过` / `§4`）**全部命中**——它们是台账
  换了写法的复述，不是新证据。
- 全量层：从「现状」按四个正则提独特标识符（反引号符号、`kb_p\w+`、`test_\w+\.py`、`\d{4}_[a-z_]+`），
  得 **241 个**，在 `台账 + rules + docs/api.md` 合并语料里回查 → **240 直接命中**，唯一零命中的
  `JobKind.CONTACT_SYNC` 是前缀写法差（台账写 `CONTACT_SYNC`，判据 `grep -rlF CONTACT_SYNC docs/progress/`
  → `p7-round2.md`）。**241/241 有归宿，于是那一节整段降级为指针是安全的。**

### 4. 硬约束：25 条的编号是接口，不是排版

**这一步最容易被忽略的承重面**。全仓散文按编号引用 CLAUDE.md，判据
`grep -rhoE '规矩 [0-9]+' tests/ src/ docs/ .claude/ | sort | uniq -c | sort -rn`：

规矩 11 → 163 次、10 → 152、12 → 116、25 → 91、24 → 69、14 → 60、21 → 57、5 → 48、13 → 46、
15 → 23、2 → 16、20/16 → 各 14、23 → 8、19 → 7，另 8 条各 1–3 次。**合计逾千处。**

所以处置是：**编号列表原地保留、不重排、不搬文件**，只削每条**内部**的 dated 移植。
另一条好消息同批量到：**没有任何测试读 CLAUDE.md 正文**——判据 `grep -rn CLAUDE tests/ --include='*.py'`
的 20 处命中全是 docstring 里「见 CLAUDE.md 规矩 N」的散文，无一是断言。
于是改动结构上不可能让 `make test` 红，**全部风险在指针完整性上**，验收因此只能靠回扫而不是靠测试门。

### 5. 做了什么

- 备份：`cp CLAUDE.md docs/archive/CLAUDE.md.2026-12-18.md`（沿用本仓 `.2026-12-12.md` 命名法；
  放 `docs/archive/` 而非 `.claude/`，避开自动加载目录）。
- **「现状」40,107 → 1,294 字符**：逐格读数与沿革改挂指针（`p7-round2.md` / `p8-round1.md` /
  `docs/progress.md`）；**仍在承重的在册待办留下**（真 MySQL 一档、限流零机制、口令复杂度、
  名册改写与删除通路、两档串链、`feedback` 零写者、`REINDEX_ALL` 无 handler 无生产者、
  死锁只写判据未量交错），因为那些是约束不是历史。
- **规矩 2 与规矩 25 内部移植出去**（−5,000 量级）：约束句一字不动，dated 读数换成指向
  `rules/acl.md`「ACL 判定只有一处（口径与范围）」「名册写端不派发」、`rules/http-entry.md`
  「自建登录与服务端会话」的**已核实存在**的小节名。
- **本文件不再写基线数**。理由现量：旧「现状」自称「当前基线 5926 passed / 98%」，而同日台账索引里
  步 A / 步 A-4 是 **5949 与 5958 / 97%**——**这格在写下的当天就开始过期且没有任何闸读它**。
  这是规矩 24「两个数只能现量、不进结论」在本文件层面的一发正面读数。
- 新建 rules / skills / agents：**零**。14 份按模块 + `paths:` 的 rules 已覆盖，索引表也已点名全部
  14 份（判据 `uv run python` 取表体比对 `ls .claude/rules/*.md` 基名，缺项 **0**）；再建
  `coding-standards.md` 一类通用名会造出两套真值源。skill 同理。

### 6. 收尾回扫抓到三发，其中一发是我自己写下的

- **我弄断的指针 2 处**：把「容器在册」改成「环境在册」、删掉「仍在后面」这个标签，而
  `tests/test_bootstrap_mysql.py` 与 `src/kb/core/credentials.py` 正按这两个措辞指过来。
  已还原。**处置：回扫必须拿旧文有小节名、别处引用它，两条件同时成立才判活**——只跑
  「旧文有、新文没」会报出 11 处，其中 9 处是散文噪声（「三枚」「没写」一类），
  逐条 `grep -F 'CLAUDE.md「X」'` 现量紧邻引用为 0 才敢判死。
- **我校验脚本自己的两处假阴**：一条正则捕获组漏掉 `.md` 后缀，另一条按 `.` 切路径，
  于是当场报出「13 个 rules 目标不存在 + `parsing.node_lines.py` 不存在」。实际全部在场，
  `node_lines` 是 `services/parsing/serialize.py` 里的函数而非模块
  （判据 `grep -rn '^def node_lines' src/kb/services/parsing/`）。
  **本仓第 N 发「量具报错而被测物是好的」**——修脚本之前先别把结论写下来。
- **我在同一轮里自己制造一笔计数债**：新文一度写「七枚 skill」，而 `ls .claude/skills | wc -l` → **8**、
  `git ls-tree --name-only HEAD .claude/skills/ | wc -l` → **7**（`kb-claude-md-organizer` 是本步
  开工途中出现在工作树且未提交的）。已按步 Z 那条「散文里不写总数」改成**按名点名 + 附现量两条**。
  与规矩 25 的「计数债」同族，只是这一次的窗口短到同一步之内。

### 7. 顺带现量的两笔在册债（本步不修，只登记）

- **`CLAUDE.md` 里 6 处指向自家小节名的指针，在拆分前就悬空**：`枚举列的读路径`、`模型接入`、
  `入库写路径`、`模型失败控制只有一个入口`、`已实测`、`未验证`。判据三条已跑：
  旧全文快照 `grep -c` 分别为 1 / 6 / 2 / 1 / 0 / 0，`2026-12-18` 快照全为 0，
  引用方在 `tests/test_workers_acl_dispatch.py`、`tests/test_llm_embeddings.py`、
  `src/kb/workers/hop_embed.py` 等。**成因是 2026-12-12 那次拆分把小节改成编号规矩时没扫入站指针**
  ——同 A'-3e 那「六处坏指针」一族，且这一族本步又量到 4 枚更早的。修法要连改 5 份 `src/`/`tests/`
  的 docstring，属独立一格，不在本步顺手做。
- **`rules/evaluation.md` 的 frontmatter 前有一个空行**（判据 `head -10 .claude/rules/evaluation.md`
  → 首行为空，`---` 在第 2 行；其余 13 份首字节即 `---`）。若加载器要求 frontmatter 从首字节起，
  它的 `paths:` 就从未生效，那份 20,801 字符会以另一种方式进上下文。**本步只登记未验**——
  判「它到底有没有生效」需要一个读配置加载的观测，不在文档面射程内。

### 8. 度量与验证

- `CLAUDE.md`：**55,415 → 10,990 字符**（−80.2%）/ 914 → 235 行 / 102,484 → 19,558 字节。
  低于 40K 硬线，落在 skill §3.1 建议的 10K 档附近。
- 编号完整性：`(?m)^(\d+)\. ` 在「跨模块硬规矩」节内解析出 **[1..25] 连续无缺**。
- 硬约束守恒：18 句承重短语（`无「管理员调试绕过」路径进生产`、`Session 绝不挂`、
  `不得引入第二条 vendor 客户端`、`不新增 \`FailureKind\``、`码之间不许互相顶替`、`不信 rowcount`、
  `显式 \`Strong\``、`分页读满`、`populate_existing`、`principal_ref`、`越过 pydantic`、
  `独占工作树`、`路径 / 小节名 / 测试函数名` 等）**逐条命中新文**，判据用去空白比对避开换行假阴。
- 指针目标：14 份 rules、6 份 docs 路径、30 余个源码/测试路径**全部存在**（第 6 小节那两处假阴已辨明）。
- **`make test` → 6034 passed / 0 failed / 26 skipped / 86 warnings / 131.09s**。
  与台账基线的差额（+76 passed、skip +1）**归因给工作树里未提交的两份测试文件**（读数在本册
  「知识库替身级 HTTP 面与 savepoint 边界的读数」一节）
  （`tests/test_api_knowledge_bases.py`、`tests/test_knowledge_bases_mysql.py` 在册未提交），
  **不归因给本步**——本步零 `src/` 零 `tests/`。**且这一通不登记为新基线**：它跑在非独占工作树上
  （规矩 24 的「基线数那一通要独占」），此处只作「没弄坏」的反证，不作质量读数。

### 9. 未验 / 在册

- 本步**未跑** `make lint` / `make type` / `make eval`：零 `src/` 改动，它们不读 markdown。
- 「现状」那 40K 删的是复述，**复述的每一段是否都在台账里有等价措辞**只做到了标识符级 241/241，
  没做到句子级逐条比对。若要句级证明，需另起一格做双向 diff。
- `rules/http-entry.md` 单文件 **76,106 字符**（判据 `wc -m`），比重构前的 CLAUDE.md 还大，
  同一种病（dated 叙事长在口径里）。**用户已裁定本步不治**，登记为在册下一格。

## 知识库替身级 HTTP 面与 savepoint 边界的读数（2026-12-18）

收的是**开工前留在工作树里的三样**：一处 `src/` 真 bug 修正、两枚未入库的测试文件。
它们原先把读数许诺给一个**台账里不存在、且编号自相矛盾**的章节（代码写「步 A-6」，
`docs/api.md` 一侧的引用写「步 A-5」）。本节按「两族都不发序数」的既有口径用**无序数小节名**落地。

### 1. 交付清单

- `src/kb/services/knowledge_bases/writes.py`（548 行）：建档那一路的**落库 + 回读判定**抽成
  `_insert_kb_row`，并把回读判定**挪进 `session.begin_nested()` 之内**。修的是假回执，
  机制见第 2 小节第 2 条。连带把口径四里那段方言机制的重述压成
  「指向 `.claude/rules/acl.md`「文档授权的写侧」+ 本包新读数」，不在 `src/` 留第二份真值。
- `tests/test_api_knowledge_bases.py`（新，1378 行 / 62 个 `def test_` / **collect 76 发**）：
  知识库五枚端点的替身级 HTTP 面，无后缀 ⇒ 进 `make test`。
- `tests/test_knowledge_bases_mysql.py`（新，969 行 / 10 个 `def test_`，R1–R9 九族）：
  真 MySQL 一档，模块级 `skip(allow_module_level=True)` ⇒ **默认档只贡献 1 个 skip**。本机未跑。
- 文档面：`docs/api.md` 三句假话当场改口（见第 4 小节），本册「一步文档面重构的读数」第 8 小节
  那句 +76 差额的归因句补上指向本节。
- **两份测试的行数不记作超线**：判据 `wc -l tests/*.py | sort -rn | head -6` 现量同族既有
  2428 / 2143 / 1835 / 1595 / 1541 五份在前，800 行那条上限在本仓住在 `src/`。

### 2. 判据与现量（每条都跑过）

- **序数引用在 `src/` 与 `tests/` 归零**：判据
  `grep -rn "步 A-5\|步 A-6" src tests; echo "exit=$?"` → **0 命中且 `exit=1`**（不是「命中后为空」）。
  **本册不在判据射程内**，这是有意的：第 4 小节登记那两句假话时必须原样引出坏字符串，
  否则「否证」就变成「悄悄删掉」——于是这条 grep 在这份文件里永远命中，而命中的全是引文。
  同族的先例见 `CLAUDE.md`「口令复杂度」那条「按词族扫会抓到自己的否认句，要按结构扫」。
  本册保留几处按族点名而不写枚数：那是一枚会随本节改写而漂移的自指计数（见 memory
  「自指计数要停手不追」）。
- **本节最承重的新读数：触发条件不是「会话有没有事务」，而是「驱动在 savepoint 之前有没有为写语句真 BEGIN 过」。**
  同一棵交付树、`tests/roster_support.py:make_world` 的文件级 SQLite、`department_membership`
  上两枚 savepoint 各插一行 → `session.rollback()` → **新建会话**回读，三档暖身各跑一次：

  | 进 savepoint 之前的动作 | `session.in_transaction()` | 驱动 `connection().connection.in_transaction` | 外层回滚后新会话读到 |
  |---|---|---|---|
  | 无 | False | False | **2 行**（逃逸） |
  | 一句 `SELECT` | **True** | **False** | **2 行**（逃逸） |
  | 一次 `flush()`（真 INSERT） | True | True | **0 行**（撤得掉） |

  第二行就是 `create_knowledge_base` 的实况：它先跑 `_find_slug` 那一族**读**再进 savepoint，
  于是 **SQLAlchemy 以为自己在事务里而驱动没有在事务里**，`RELEASE SAVEPOINT` 就是提交。
  **`session.in_transaction()` 回 `True` 不是护身符**——这句要单独留下，它是本族下一次「顺手省掉
  savepoint」的最短路径。`.claude/rules/acl.md` 那条 canonical 用的是裸 `sqlite3` 量具，
  本表补的是**经 SQLAlchemy 连接池这一侧同样成立**：同一条口径的两个量具，不是两个结论。
- **变异复验（本步现场跑，非继承读数）**：把回读判定挪回 savepoint **之外**（最小差异：
  `new_id` 之后不判、改到 `except` 块之后判），
  `tests/test_api_knowledge_bases.py::test_a_vanished_create_is_reported_not_applied` **当场红**，
  红在最后一句而不是状态码——`assert [{'knowledge_base_id': 1, 'name': '差旅制度', …}] == []`，
  而 409 / `conflict` / 「未生效」三句全绿。**症状正是那条假回执本身**：端点说「本次改动未生效」
  而库里多了一行。复原后 1 passed。
- **`docs/api.md` 的 +76 差额从此是算术而不是归因推测**：判据
  `uv run pytest tests/test_api_knowledge_bases.py --collect-only -q | tail -1` → **76 collected**，
  与「6034 − 5958」逐字相等；skip 的 +1 由 `test_knowledge_bases_mysql.py` 的模块级 skip 单独解释。
  这两条合起来才是那句「差额归因给未提交的两份测试」的证明，缺一半就只是时间巧合。

### 3. 基线读数（规矩 24）

- **交付树那一通**（独占窗口：跑前跑后各取一次 `git status --short` 再 diff → **输出为空**，
  6 行逐字相同）：`make test-cov` → **6034 passed / 0 failed / 26 skipped / 98%**，
  TOTAL **15673 句缺 355**；warnings 按三件事引用（`make test-cov` / 带 `--cov` / 全库）⇒ **139 枚**；
  秒数 **167.68s**（只作现量，不是常数也不是身份）。
- **独占性的强度要说清**：判据 diff 的是 `git status --short`，而 `frontend/` 整目录未跟踪，
  所以它在 `git status` 里恒为一行 `?? frontend/`——**目录内部怎么改都不动那个 diff**。
  本通跑测期间 `frontend/` 内确实还在写（主题 token 改名、`package.json` 删两枚依赖、一次 build），
  但它不在测量射程（`--cov=src/kb`）且 `src/` 与 `tests/` 自快照后一字未动。
  **故这一通的独占性只对「被测源码」成立，不是「整棵树」成立**——步 A-4 那句「14 行逐字相同」
  与本句「6 行逐字相同」也不同因：那通 `frontend/` 不在场。
- `make lint` → All checks passed!；`make type` → Success: no issues found in **199** source files
  （文件数与步 A-4 相同：本步零新 `src/` 文件，两枚新测试在 `tests/` 且 mypy 不扫）。
- `uv run pytest --collect-only -q --no-cov` → **6034 tests collected**，
  `collected − passed = 0` 而 skip 有 26（又撞「模块级 skip 不进 collected」）。
- **账四条，全部是算术而不是巧合**：
  - **passed +76**（5958 → 6034）= `tests/test_api_knowledge_bases.py` 的 collect **76**（判据
    `uv run pytest tests/test_api_knowledge_bases.py --collect-only -q | tail -1`），逐字对上；
  - **skipped +1**（25 → 26）= `tests/test_knowledge_bases_mysql.py` 的模块级 skip；
  - **句数 +2**（15671 → 15673）= `writes.py` 的 149 → 151（抽 `_insert_kb_row` 带来的两句），
    本族小计 259 → 261，别处一字未动；
  - **缺行 −60**（415 → 355）= **全部落在知识库这一族**：判据
    `uv run coverage report -m --include='src/kb/api/knowledge_bases.py,src/kb/services/knowledge_bases/*'`
    → `api/knowledge_bases.py` 39 句缺 0、`__init__.py` 3 句缺 0、`reads.py` **68 句缺 0**（前次缺 7）、
    `writes.py` 151 句**缺 4**（前次 149 句缺 57），小计 **261 句缺 4 / 98%**（前次 259 句缺 64 / 75%）。
    缺 64 → 缺 4 正是 **−60**，与 TOTAL 的 −60 逐字相等，所以 **97% → 98% 完全归因给
    「知识库 HTTP 面替身级用例入场」，本步没有任何一笔回归**。
- **剩下的 4 处缺行要分两族登记，它们不是同一种债**（按结构点名，不按行号——规矩 25）：
  - `checked_kb_name` 的「非串」支、`checked_kb_slug` 的「非串」支：pydantic 在入口就把非串挡成
    422，这两支只有**直调服务层**才走得到。与 `docs/api.md` 里那两句「到场即数据坏」同族，属在册形状。
  - `checked_kb_slug` 的「至少含一个字母或数字」支：**结构上任何输入都到不了**，不是「还没测」。
    推导：`token` 非空（前一条已判）∧ 全字符 ∈ `[a-z0-9-]`（再前一条已判）∧ 不含字母数字
    ⇒ 全为 `-` ⇒ 首字符是 `-` ⇒ 被「首尾 `-`」那条先挡。**这条是本节最该被读走的一句**：
    它是死分支而不是欠账，补用例要先改判据顺序而不是加测试。
  - `_read_slug_occupant` 的 `return None` 支：撞键后复核一条都没读到 ⇒ 原样上抛换 500。
    可达（要同时注入 `IntegrityError` 与一次空复核），本步未做，属**在册未测**。
- **两通 `make test-cov` 的 warnings 数不等**（141 → 139），命令、`--cov`、范围三件事完全相同。
  这正是本册不拿 warnings 数作回归证据的现量依据，写在这里是为了让下一次比数的人不必重新发现。

### 4. 本步写下、又被现量否证的句子

- **「台账步 A-6 现量」/「步 A-5 那一格」——两处引用指向不存在的章节。** 比写错数字更坏：
  读起来像有出处。修法不是补一个编号而是取消编号（第 1 条口径），因为补编号会让下一次引用
  再漂一格。
- **`docs/api.md` 那句「savepoint 只回滚这一段」**——在 SQLite 上是假的，除非判定写在 savepoint
  之内（第 2 小节那张表）。已删。
- **`docs/api.md` 两句「今天从 HTTP 面不可达」**（`kb_write_not_applied` 的 create / update 两档）——
  注入用例入场后**形状从 HTTP 面走得到了**，只是真数据仍走不到。两句改成「真数据仍走不到，
  形状由 `test_a_vanished_create_is_reported_not_applied` 与
  `test_a_vanished_update_rolls_the_flushed_write_back` 经注入兑现」。**「不可达」与「走不到」
  不是一回事**，前者是文档判据、后者是运行时事实，混写过一次就留一句假话。
- 一条未落地的预判按第四槽登记而非静默删除：我曾在 P8 界面计划里判「挂 `StaticFiles` 的 `Mount`
  必撑破 `test_unknown_route_uses_envelope`、需把判据拆成两发」。**在「默认不挂（opt-in）」的形状下
  不撑破**，该断言一字不改仍然绿。那一格的处方因此是**加判据而不是改判据**。

### 5. 三处 sibling 站点（在册未修，指名归属）

`services/roster/users.py:_insert_user`、`services/roster/memberships.py:_apply_edges`、
`services/acl/grants.py:_write_grant_row` 都带同一枚形状。三处**savepoint 之后自己不再判失败**，
所以不会产出本端点那种假回执；但「同一发请求里后续失败挡不住已 RELEASE 出去的那一行」在 SQLite
上同样成立，且本步的三档表说明它们**恰好落在危险那一档**（角色闸与预检都是 `SELECT` 在先）。
归属：与「归档是否级联软删文档」「部门改写与删除」同批，**属后端优化那一族，用户已裁定本轮后排**。
**别把本节的修正读成「savepoint 边界已收口」**——收的是知识库建档那一路。

### 6. 未验 / 在册（别读成已做）

- **真 MySQL 那十发未跑**。前置：Docker Desktop 在跑 + 一台升到 head 的库，而**新建库要用户明说**
  （主库 `kb` 停在 `0001_initial`，落后 head 四枚迁移）。
  **【2026-12-19 销账】**那十发已在主栈既有 scratch 库 `kb_p7r3` 跑通（**不需要新建库**——本节写下的
  那句前置被现量否证第二次），读数与它否证的八条原话在本册「知识库建档那十发的真 MySQL 读数」一节；
  本小节下面那句「R5 至今仍是推的」同时失效，R5 已有库侧读数。
- **R5 那一发同时兜着一句仍未证的推论**：`test_releasing_a_savepoint_does_not_commit_on_the_real_engine`
  证的是「MySQL 侧 `RELEASE` 不提交」。它**没跑过**，所以那句至今仍是按 pymysql autocommit
  语义**推的**，不是量过的。本节那张表只替 SQLite 一侧拿到了读数。
- 本步只跑绿了知识库那两档测试文件与既有门禁，**未做**真栈串链、未做并发交错量测（死锁那一族整族
  仍只写判据）。
- `reason` 字面量**仍无闸**：`tests/test_api_docs.py` 比对端点小节、状态码、字段表、错误码，
  不比对 `detail.reason` 的取值集合。P8 界面是它的第一个真实消费者，闸的形状随界面那一格一起判。

## 同源静态挂载与第一份前端产物的读数（2026-12-18，界面本体第 1、2 格的可交付部分）

### 1. 交付清单

**状态词按本册口径分栏**：下面写「已交付」的是**替身级 + 真进程 curl**，不写「已真跑」——
真跑要真浏览器、真登录、真 SSE 流，那些全在第 5 槽。

- `src/kb/api/static.py`（**新建，全仓第一处按路由树递归取路径的 src 代码**）：
  `WEB_MOUNT_PATH` / `WEB_DIST_ENV` / `ASSET_DIR` / `INDEX_FILENAME` 四枚常量、
  `_route_paths`（递归）、`reserved_first_segments`（现算保留首段，不手抄清单）、
  `SpaStaticFiles`（404 三分 + 缓存头两档 + shell 每请求现读字节）、
  `mount_web`（目录不在场即**装配期抛错**）、`resolve_web_dist` / `web_dist_from_env`。
- `src/kb/main.py`：`create_app` 的**第八个注入缝** `web_dist: Path | None = None`，挂载点在
  `app.include_router(api_router)` **之后**；模块级 `app = create_app(web_dist=web_dist_from_env())`。
- `tests/test_static.py`：**新建，静态面今天唯一的锚**。14 个测试函数 + 两族 parametrize =
  覆盖「挂载形状 5 发 / 正路 9 发 / 404 三分 11 发 / 探针文档 4 发 / 读法与 AST 5 发」。
- `frontend/`：**全仓第一份前端产物在场**（`src/` 下 31 个 `.ts` / `.vue`，锁文件入库，
  `dist/` 与 `node_modules/` 走 gitignore）。本步动到三处：`router.ts`（兜底路由 + 一句注释）、
  `layout/AppShell.vue`（`NavItem` 加 `delivered`，未交付入口**禁用而不是删掉也不是留死链**）、
  `layout/PlaceholderPage.vue`（**新建**，兜底页）。
- `tests/test_frontend_contract.py`（**新建**）：跨语言枚举对拍闸。18 族 value 集合逐族对拍
  （17 族按枚举 + 1 族按 `AppError.code` 的 AST 扫描），外加两张名单完整性断言与一发格式自锁。
  它是 `make test` 里**唯一读 `frontend/` 的闸**（按文本读 `.ts`，不需要 node 在场），
  所以它**不 skip**：`enums.ts` 缺席即红——已入库的东西按缺席处理正是规矩 24 要挡的静默。
- `Makefile` 四目标：`frontend-install`（`npm ci`）/ `frontend-build`（内含 vue-tsc 类型门）/
  `web-dev`（5173）/ `run-web`（先建产物再同源起 8000）。`run-web` **不并进 `run`** 的理由写在该目标
  注释里：`KB_WEB_DIST` 设了而目录不在场会装配期抛错，并进去会让「只想跑后端」那一发红在无关目录上。
  两个本地默认值走 `?=`（`IDENTITY_SOURCE=session` / `AUTH_COOKIE_SECURE=false`），命令行与环境
  都能盖，不做硬编码——写死在配方里会盖掉运维 `.env` 的选择。
- 文档面四处同批：`docs/api.md` 新增 `## 同源静态面`（**章节内零 `###`**——`_HEADING` 门禁会把
  任何 `###` 当端点标题去路由树里找）；`.claude/rules/http-entry.md` 新增
  「静态挂载与 SPA fallback（P8 第一轮）」一节；`.gitignore` 补 `frontend/.vite/`；
  本节 + 上面「界面本体」节的六处 dated 否证注。
- **零迁移、零新依赖（Python 侧）、零新配置字段、零新提交点**：`_COMMIT_QUOTA` 一字未动，
  `api/static.py` 不在表里因此配额就是 0，而 `make test` 全绿证明它确实没多出提交点。

### 2. 判据与现量（每条都跑过）

- `uv run pytest tests/test_static.py -q` → **38 passed in 2.85s**（三件事：pytest 直跑 /
  **不带** `--cov` / 单文件）。
- `make lint` → **All checks passed!**；`make type` → **Success: no issues found in 200 source files**
  （前次 199，**+1 = `api/static.py`**，本步唯一的 Python 源文件增量）。
- `cd frontend && npm run build` → 绿，**它内含 `vue-tsc --noEmit -p tsconfig.app.json`**，
  所以这一条同时是类型门。产物三件（内容哈希名随内容变，**哈希本身不是常数**）：
  `dist/index.html` **0.59 kB / gzip 0.44**、`dist/assets/index-BHDygDgP.css` **4.48 kB / gzip 1.22**、
  `dist/assets/index-Dn-9GAS0.js` **651.19 kB / gzip 215.14**；built in 2.57s；
  另有一发 `>500 kB` 的 chunk 体积警告**在册未修**（第 5 槽）。
- **真进程冒烟**（`uvicorn kb.main:app --host 127.0.0.1 --port 8011`，前缀
  `KB_WEB_DIST=frontend/dist IDENTITY_SOURCE=session AUTH_COOKIE_SECURE=false`，跑完已 pkill）：
  `/`、`/login`、`/kb` 三格 → **200 `text/html; charset=utf-8` + `cache-control: no-cache`**（深链回壳）；
  `/assets/<哈希>.js` → **200 + `public, max-age=31536000, immutable`**；
  `/v1/nope` → **404 `application/json`** 且体是信封（`error.code = "http_error"`）；
  `/healthz` → **200** 探针不被抢；`/nope` → 200 壳（未登记的深链走兜底页，见下）；
  `/../pyproject.toml` → **404** 且响应体 `grep -c 'name = "kb"'` 回 **0**（穿越判据在体不在码）；
  `POST /kb` → **405**（登记为已知形状，不特修）。
- `uv run pytest tests/test_frontend_contract.py -q` → **27 passed in 1.91s**（三件事：pytest 直跑 /
  **不带** `--cov` / 单文件）。**反向变异跑过**：把 `RankSource.RERANKED` 的 value 改成
  `reranked_x`（`src/kb/services/retrieval/query.py`）⇒ **`test_each_family_matches_the_backend_value_set[RANK_SOURCES]`
  当场 1 failed / 26 passed**，`cp` 回备份后复跑回到 27 passed 且 `git status` 该文件干净——
  这一发是本闸「有牙齿」的唯一直接证据，光看 27 全绿证不了它（两侧恰好相等时，松弛的比较写法也绿）。
- `make run-web` 真跑一遍（`make -n` 之外的一次执行）：build 绿 → uvicorn 起在 8000 →
  `/` `/login` 回 **200 text/html**、`/v1/nope` 回 **404 application/json**、`/healthz` **200**。
  跑完 pkill。`make help` 渲染正常，最长目标名 `frontend-install` **恰好 16 字符**（`%-16s` 列宽的上界）。
- `grep -rn "web_dist_from_env(" src/` → **2**（定义 + `main.py` 那一发调用；**按调用式扫**，
  裸名扫会把 `static.py` 的 `__all__` 字符串算进去，同 `password_length_issue` 那一课）。
- `uv run alembic heads` → **`0007_auth_session (head)`**；`ls migrations/versions/` → 7 枚脚本。
- `ls frontend/package.json frontend/vite.config.ts` → **2 枚在场**；
  `find frontend/src \( -name '*.ts' -o -name '*.vue' \) | wc -l` → **31**。
- `node -v` → **v22.23.2**；`npm -v` → **10.9.8**（本机；镜像里那层是第 7 格，未量）。

### 3. 基线读数（规矩 24）

`make test-cov`（带 `--cov` / 全库 / 独占工作树——跑测期间 `src/` 与 `tests/` 一字未动，
唯一在写的是 `frontend/` 与 `docs/`，二者都不在 `--cov=src/kb` 射程内，这 half-例外按先例如实登记）：

- **6072 passed / 26 skipped / 0 failed / 139 warnings in 154.78s**。
- TOTAL **15757 句缺 355 / 98%**；`src/kb/api/static.py` **80 句缺 0 / 100%**、
  `src/kb/main.py` **85 句缺 0 / 100%**。
- **与上通（6034 / 26 skipped / 139 warnings / TOTAL 15673 缺 355 / 98%）的差额全部可归因**：
  passed **+38** = `tests/test_static.py` 现量 collect **38**；skip **不变**（静态面不碰服务端门控）；
  warnings **139 → 139**（命令、`--cov`、范围三件事全同，所以这一次相等**是读数不是结论**，
  见本册「两通 warnings 数不等」那条——它只说明这一族不能拿来当回归证据）；
  TOTAL **+84 句而缺行不变**：其中 **80** 句是 `api/static.py`（逐文件现量），
  余下 **4** 句归 `main.py` 的第八格（**未逐句核对**，只到「该文件现量缺 0」这一层）。
- 秒数 **154.78s**（上通 157.64s / 再上通 173.96s）——**只作现量，不作证据**。

对拍闸与 Makefile 那两发落地后再取一通（同样独占工作树，`src/` 一字未动）：

- **6099 passed / 26 skipped / 0 failed / 141 warnings in 174.99s**；
  TOTAL **15757 句缺 355 / 98%**（**逐字不变**——新增的是测试文件，不进 `--cov=src/kb` 射程）。
  passed **+27** = `tests/test_frontend_contract.py` 现量 collect **27**；skip 不变。
- **warnings 139 → 141**，命令 / `--cov` / 范围三件事**完全相同**。这一格不作回归证据，
  理由本册已登记过（同一份代码在两通之间量出 141 与 139 各一次）；写在这里是为了让下一次
  比数的人不必重新发现：这一族在本仓**双向都会漂**。
- 秒数 174.99s vs 154.78s，差额 20 秒里没有任何一句 `src/` 变化，同上不作证据。

### 4. 本步写下又被否证的句子

静态面那四句，全部按「当时怎么判、现量怎么打脸、今天改成什么」登记；对拍闸另有三发，排在它们之后：

- **「`reserved_first_segments` 直读 `app.routes` 就够了」**——**实现照这句写完，行为面那几发锚
  全绿**，补上「保留集覆盖 `/v1`」那一发才红：fastapi 0.165.2 的 `include_router` **不扁平化**，
  顶层只有四枚自带 `Route` 加一枚**没有 `path` 属性**的 `_IncludedRouter`，直读结果退化成
  `{docs, openapi.json, redoc}`，症状是「`/v1/...` 未命中回一屏 HTML」。**这一发是全步最贵的**：
  它证明「行为锚全绿」对**集合类**判据完全无证据力。
- **「静态面零新端点，所以数一下 `APIRoute` 就钉住了」**——第一版 `test_the_static_side_adds_no_routes`
  按顶层数，**两边都是空列表**，是一发**恒绿的假绿**（与上一条同根）。改名为 `…_adds_no_routes`、
  改走递归 `_leaf_paths`、并追加 `assert any(path.startswith("/v1/"))` 作**正对照**——
  没有正对照的负断言会红在「整面坏掉」而不是「越界」。
- **「`assert mounts[0].path == WEB_MOUNT_PATH` 是常量回显」**——它**红**了：starlette 的
  `BaseRoute.__init__` 对挂载路径做 `rstrip("/")`，登记下来的是**空串**。改成断
  `WEB_MOUNT_PATH.rstrip("/")`，并把「挂在根」这件事交给行为那一发负责。
- **「`test_unknown_route_uses_envelope` 必撞，需要把判据拆成两发」**（计划阶段的判断，
  第一次以台账形式登记）——在「默认不挂」的形状下**一字不改仍然绿**：opt-in 之后默认世界的 app
  根本没有 `Mount`。所以本步对既有闸的改动是**加判据而不是改判据**（追加注入假 dist 的第二世界），
  原计划里那句「必撞」作废。

对拍闸（`tests/test_frontend_contract.py`）另登记三发**第一版红**，形状各不相同，最后一发最贵：

- **「`vars(db_enums)` 里凡是 `Enum` 子类都是一族」**——红话报 `StrEnum` 未登记。根因是
  `enums.py` 头部 `from enum import StrEnum`，于是**导入进来的**类也出现在模块命名空间里。
  补 `cls.__module__ == db_enums.__name__`。
- **「补了 `__module__` 就干净了」**——同发接着红，这次报 `StrValueEnum`。它是本模块**自己定义的
  基类**，`__module__` 对得上而 `__members__` 为空。处置写成「零成员即不是族」而**不点名基类名**：
  点名就是第二个真值源，下次有人再抽一个基类时还得回来改这里。
- **「`AppError.code` 就是类体里的 `code = "..."`」**——报「镜像独有 `app_error`」，读起来像前端
  多抄了一枚，实际是后端漏收：基类那一行写的是 `code: str = "app_error"`（`ast.AnnAssign`），
  而第一版只收 `ast.Assign`。这一枚**真能下发**（任何未覆写 `code` 的子族都带着它进响应体），
  所以漏掉它不是少对一族而是让最常被下发的那一枚永远不在射程内。改法与理由钉在
  `tests/test_frontend_contract.py::_class_level_code` 的 docstring 里。

三发共同的形状：**都绿在「数据恰好相等」之外的一侧**——前两场是集合里多了不相关的元素，
第三场是少收了真值。若只做「正反各一次」的对拍而不做完整性断言，第三发会一路静默。

另登记一处**自纠**：`.claude/rules/http-entry.md` 那一节的草稿里写过「5958 通测试」与「37 发」两处
计数。CLAUDE.md 明写基线数不进**无闸读的活文档**（它曾自称 5926 / 98% 而同日台账已是 5958 / 97%），
三处全部改成不计数措辞。本册第 2 槽那些带命令的数**留在这里**，因为台账就是它们的归属地。

再登记一处**同族的自纠，且这一处更坏**：本步第一次提交时，四段信息里写了 `frontend/src/layout/AppShell.vue`、
`frontend/src/api/enums.ts`、`.claude/rules/http-entry.md`、`docs/progress.md` 四个**本批根本没改**的路径，
并附了一发 `npx vitest run → 8 passed` 的读数——**本仓今天没有 vitest**（判据
`git ls-files | grep -c 'test\.ts$'` 现量 **0**，且 `frontend/vitest.config.ts` 不在场）。
`git show --stat` 对拍实际内容只有三枚文件，于是整条信息 `--amend` 重写。
形状值得记：**它不是笔误而是「把打算做的事写成了做过的事」**——四个路径恰好都是本步*计划里*要顺带改的，
而「已实测」那一段里那发 vitest 读数带具体的毫秒数，读起来比真读数还像真读数。
提交信息的承重面从来不是描述意图而是描述**已落盘的东西**，一旦掺进意图，下一位按它去找那一格代码
就会得出「台账说交付了而文件里没有」——那正是本册反复要挡的静默。
处方：提交前 `git show --stat --oneline HEAD` 与四段信息逐条对名，**已实测那一段每一条都要能指向
本批在场文件或一条真命令的输出**，指不中就删掉那一句。

### 5. 未验 / 在册（别读成已验）

- **真浏览器一次都没打开过**。本节全部读数到「替身级 `TestClient` + `curl` 直连」为止。
  四条**只有浏览器能答**的仍零读数：SSE 流式的分帧与 TTFB、`kb_session` cookie 的真实语义
  （HttpOnly / SameSite / 端口档位）、`?redirect=` 回跳、兜底页在 `/kb` 上是否真渲染出那句话
  而不是又一次空白。**其中第一条是问答面的本体，不是边角**。
- **`frontend/**` 的闸今天是「有一份、覆盖面极窄」**，别把这条读成「前端有闸了」：
  `tests/test_frontend_contract.py` 只读 `frontend/src/api/enums.ts` **一份**文件，其余 30 份
  在 Python 侧无人读。判据两条：`grep -c '_REPO_ROOT / "frontend"' tests/test_frontend_contract.py`
  现量 **1**（全文件只拼出一枚前端路径）；`grep -rln 'frontend' tests/*.py` 现量 **2** 份文件，
  另一份 `tests/test_static.py` 的三处命中**不碰磁盘**（一处注释 + 两处喂给 `resolve_web_dist`
  的字符串字面量，而它只 `Path(env_value)` 不 stat），且它在 `tmp_path` 造假 dist，不读 `frontend/`。
  （写判据时踩到一次：先写的是 `grep -c "^from kb"`，它数的是**本文件 import 了几个 kb 模块**，
  与「读了几份前端文件」无关。两回事，别拿它当那条的证据。）`make lint` / `make type` / `make test`
  三套配置都不扫 `frontend/`（刻意，见「纯 Python 后端」那条更正）。
  业务代码的唯一类型门是 `npm run build` 内含的 `vue-tsc`，而 `make frontend-build` 今天已把
  它变成可点名入口——**但它不在 `make test` 里**，所以「前端类型正确」仍然只在有人跑过
  `make frontend-build` 时成立，CI 侧没有这一格。
- **兜底页是本步新加的形状，不在原计划的锚清单里**。它挡的是「`/kb` 深链一片空白」——
  而那是**静态面与路由表交界**上的形状，两边各自的锚都不覆盖：`tests/test_static.py` 只管
  「服务端回壳」，`frontend/` 没有测试。**登记为盲区**，销法要么给 vue-router 的记录集补一发
  Python 侧对拍（读 `router.ts` 的字面路径集，与 `docs/api.md` 的页面表对拍），要么等 vitest
  那一格一起做（首轮不引 vitest 是**明登记的债**，这条就是它正在欠的利息）。
- **bundle 651 kB 单 chunk**：build 警告在册，本轮不修（先交付）。`gzip 215.14 kB` 是**首屏**的价，
  antd-vue 按需引入后仍占大头，code-split 属优化轮。
- **镜像内构建零通路**：本仓今天没有 Dockerfile / `.dockerignore`，`node:22-alpine` 与
  `python:3.13-slim` 两个 tag 的 mirror 可达性**从未量过**（既有先例只证过 mysql/redis/milvus/
  rustfs/etcd 那一族）。属第 7 格，且**没真 build 过就不写「镜像可构建」**。
- **同源真跑仍阻塞在两件用户动作上**（代理不代做）：① 把 `kb` 主库升到 head 或新建隔离库——
  head 现量 `0007_auth_session`（脚本侧），而**库侧那一读是 2026-12-18 早先量的、本步未复量**
  （`kb` = `0001_initial`，落后 **6** 枚；复量要 `.env` 里的凭据，而 `.env*` 对代理禁读）；
  ② `make bootstrap` 要 tty + getpass。两者齐了才谈得上「登录进来看到界面」。
- **CSRF 登出死路今天是「绕开」不是「修好」**：令牌存 `localStorage` 把根因（登录响应是唯一
  下发点）留在 B 组在册；换来的新暴露面（一枚长期躺在 XSS 可读区的凭据）是这一轮的价钱。
- **`KB_WEB_DIST` 不进 `.env.example`**：它是部署期旋钮不是应用配置，做成 `Settings` 字段那条理由同上
  （`tests/conftest.py` 的 `client` 夹具裸调 `create_app()` 吃进程级 `.env`）。
  **代价**：跑测试的进程若显式 export 了它，模块级 `app` 会跟着挂——那是「显式声明就照办」的另一半。
- **`.claude/rules/web.md` 未建**（第 8 格），所以 `frontend/**` 的口径今天只散在各文件头注释里，
  **没有任何一条 `paths:` 规则会在别人改前端时加载**。这是本节最实在的一条文档债。
  **且它已经是一处死引用而不只是「将来要建」**：`frontend/vite.config.ts` 头部注释写着
  「口径在 `.claude/rules/web.md`」，判据 `grep -rn 'rules/web.md' frontend/ | wc -l` 现量 **1**、
  `ls .claude/rules/web.md` 报不存在。第 8 格建它时要连**dev proxy 的同源假象**与
  **`X-Accel-Buffering` 不被它认**这两条一起写进去，否则那条指针兑现了但内容不接住引用它的地方。

## 开发期登录旁路与替身世界的读数（2026-12-18，界面本体第 3 格的前置）

### 1. 交付清单

**状态词按本册口径分栏**：这一格交的是**开发期工具**，它不给任何业务面加读数——
写完它，「知识库面已交付」仍然只到「替身级」，而**替身级 ≠ 真服务端**这件事靠横幅与产物 grep 两道
一起说，不靠本节的措辞。

- `frontend/src/dev/world.ts`（**新建**）：替身世界的数据本体。五枚知识库/文档/授权/作业/名册常量
  + 一份可变体 `world`（每个写入**整表换新数组**，不在原数组 push/splice）。
  **刻意不交 `document_count`**：那一格只有详情交且只能现算，列表里再存一份就是第二真值源，
  替身会因此允许「列表说 2 篇、详情数出 3 篇」这种服务端给不出的读数。
- `frontend/src/dev/fixtures.ts`（**新建**）：应答表。每枚 `data` 是按 `docs/api.md` 字段表手抄的
  **窄投影**（知识库列表行恰 4 键、文档列表行恰 5 键、`grants` 不交 `document_id`），
  未命中的路径回 `null` 放行进真 fetch 并登记进 `devModeState.gaps`。
- `frontend/src/dev/bypass.ts`（**新建**）：唯一的安装动作——装缝、置位、预置三格本机态
  （CSRF 令牌 / 会话到期时刻 / 身份），并 `declareDevGap` 两条已知不覆盖。
- `frontend/src/env.d.ts`（**新建**）：`ImportMetaEnv` 的声明面。手写而不是靠 `vite/client` 的
  `[key: string]: any`——旁路开关拼错的形状是「静默失效」，与「这个构建里旁路被关掉了」逐字同形。
- `frontend/src/api/client.ts`：把信封→`ApiError` 的判定抽成 `apiErrorFromEnvelope`（真 fetch 与
  替身**共用一支**，替身不另造抛错），新增 `DevRequest` / `DevResponse` / `DevSeam` / `setDevSeam`
  与 `send()` 里 fetch 之前的那一处插入点。
- `frontend/src/main.ts`：重构为 `async bootstrap()`，旁路夹在「真处理器之后、挂载之前」
  （之后 ⇒ 替身触发的 401 走同一套分派；之前 ⇒ 首帧就有身份，不把「后端没起」渲染成「你没登录」）。
- `frontend/src/layout/AppShell.vue`：不可关闭的告警横幅（能点掉的免责声明等于没有），
  tooltip 逐条列 `gaps`；文案按 `gaps.length` 分两档。
- `frontend/src/shared/labels.ts`：补 `documentSourceLabel`（两档）与 `aclLevelLabel`（三档，
  `public` 译「全租户」不是「公开」）。
- `frontend/src/api/documents.ts`：`UploadReceipt.document_id` 由 `number` 改成 `number | null`
  （去重命中时后端四坐标全 null，旧写法会让界面跳向 `/documents/null`）。
- `tests/test_frontend_dev_seam.py`（**新建**）：装载纪律闸。剥注释后按源文本判四条
  （读点唯一 / `dev/` 只被 `main.ts` 动态引 / 装缝与置位各一个调用方 / 替身展示名一眼假 + 不取钟），
  另钉 `Makefile` 注入侧。**不 skip**：目录缺席即红。
- `Makefile`：新增 `web-dev-bypass`（同批进 `.PHONY`）。开关走**进程环境变量**不是 `frontend/.env`：
  一是 `.env*` 对代理禁写，二是一份入库的 `.env` 会让「旁路开着」变成默认状态。

### 2. 判据与现量（每条都跑过）

- `uv run pytest tests/test_frontend_dev_seam.py -q` → **9 passed in 0.21s**（三件事：pytest 直跑 /
  **不带** `--cov` / 单文件）。**反向变异跑过**：临时落一份 `frontend/src/shared/__leakprobe.ts`
  （内容是一行 `import { world } from '../dev/world';`）⇒
  `test_dev_directory_is_imported_only_by_the_loader` **当场红**，删掉复跑回 9 passed，
  `ls frontend/src/shared/` 复核探针已不在场。
- `make frontend-build` → 绿（内含 `vue-tsc --noEmit -p tsconfig.app.json`）。产物：
  `dist/index.html` **0.59 kB / gzip 0.44**、css **4.58 kB / gzip 1.25**、
  js **651.82 kB / gzip 215.37**（上通 651.19 / 215.14，增量即本步新增的横幅与旁路装载那几行）。
- **「替身不进生产包」这一句有产物级现量，不只是推理**。对 `frontend/dist/assets/*.js` 逐串
  `grep -c`：`dev-csrf-token-not-a-secret` **0**、`dev-finance` **0**、`installDevBypass` **0**、
  `VITE_DEV_BYPASS_LOGIN` **0**；`替身` **1**——定位后是 `AppShell` 的横幅**文案**（`computed`
  里的字符串常量，不被摇掉），不是数据也不是装载动作。
  所以那句裁定的**准确形状**是：替身模块与替身数据不进产物，一条指向它们的死文案进产物；
  渲染条件 `devModeState.bypassLogin` 恒 false（唯一置位方不在产物里），故它不可达。
  **这条判据不进 Python 闸**：它依赖一个 gitignored 目录此刻在不在场（同 `tests/test_static.py`
  不读 `frontend/dist` 的那条口径），只在台账留命令。
- `make lint` → **All checks passed!**；`make type` → **Success: no issues found in 200 source files**
  （与上通**同数**——本步零 `src/` 改动）；新测试文件单独 `uv run mypy tests/test_frontend_dev_seam.py`
  → **Success**。

### 3. 基线读数（规矩 24）

`make test-cov`（带 `--cov` / 全库 / 独占工作树——跑测前后 `git status --short` diff **为空**）：

- **6108 passed / 26 skipped / 141 warnings in 156.75s**；TOTAL **15757 句缺 355 / 98%**（逐字不变，
  新增的是测试文件与前端源，都不进 `--cov=src/kb` 射程）。
- passed **+9** = `tests/test_frontend_dev_seam.py` 现量 collect **9**；skip 不变（本闸不碰服务端门控）。
- 另取一通不带 `--cov` 的 `make test`（同批代码、跑测前后 status 一致）：
  **6108 passed / 26 skipped / 86 warnings in 135.01s**。
  **同一份代码 141 vs 86**——差额按既有口径归给 coverage 改变对象回收时机多出的 `ResourceWarning`，
  两通各自带命令 / `--cov` / 范围三件事，**跨通比数不构成任何一方的回归证据**。
- 秒数 156.75s / 135.01s 只作现量，不作证据。

### 4. 本步写下又被否证的句子

- **「全仓只有一处读 `VITE_DEV_BYPASS_LOGIN`，判据 `grep -rln ... frontend/src` == 2」**
  ——现量 **3**：多出来的是 `dev/bypass.ts` 头注释里那句「装载条件只有一个」。这条判据从一开始就
  数的是**提及**不是**读点**。改成按读取表达式 `import.meta.env.VITE_DEV_BYPASS_LOGIN` 判（现量
  代码里 **1** 处，另一处在 `env.d.ts` 的散文里），并把 `main.ts` 注释里那句假判据换掉——
  **这是本步唯一一处「注释写的判据被自己的判据否证」**，与规矩 25 记的那一形状同源。
- **闸的第一版红在注释上，而不是红在代码上**：`dev/world.ts` 头注释写着「常量而不是 `new Date()`」，
  于是「不取钟」那条一发**为假话的举证本身**触发了它。处置不是放宽判据而是**先剥注释再扫**
  （`_code_text`），并把剥注释的**代价**写进 docstring：被注掉的一行替身名不在射程内。
- **计划里「归档库挡上传回 `conflict`」**——契约现量是 **`state_conflict`**（`docs/api.md`），
  与撞号那枚 `conflict` 是两码事。**两枚不互相顶替**是规矩 10 的直接适用面，替身按真码演。
- **计划里文档详情要有「最后错误」那一格**——`JobProgress` 只交九键，**没有 `last_error`**，
  那一格今天凭契约画不出来。不是「先不做」，是「做出来就是编的」。
- **`fixtures.ts` 假设 `Meta` 由 `api/client.ts` 再导出**——第一次 `make frontend-build` 即红
  （TS2459 declares 'Meta' locally, but it is not exported）。改从真源 `api/envelope.ts` 引。
  这一发顺带说明「`make test` 全绿」对本步**零证据力**：Python 侧 6108 通里没有一行读到这个错误。

### 5. 未验 / 在册（别读成已验）

- **替身读数不是服务端读数，且今天没有任何一条替身通路被真服务端证实过**。这一格交完，
  「同源真跑」仍然阻塞在同上两件事：升 `kb` 主库到 head 或新建隔离库（**建库/删库要用户明说**）、
  以及 `make bootstrap` 拿第一个 super_admin（要 tty + getpass）。
- **替身应答表与 `docs/api.md` 之间没有闸**。`tests/test_api_docs.py` 对拍的是**后端 ↔ 文档**，
  替身在射程外；漂了的形状是「DEV 全绿、上线恒空」——正是本格头注释立「窄投影」要挡的那一件，
  但**它现在只靠 review**。销法二选一：给 `fixtures.ts` 的键集补一发 Python 侧对拍（读文档字段表），
  或等 vitest 那一格把契约层单测一起补。登记为债，指名属后续轮。
- **`POST /v1/chat/stream` 不走替身**（它有自己的读流通路，不经 `api/client.ts` 的缝），
  旁路下那一发仍打到真服务端。已用 `declareDevGap` 挂进横幅 tooltip，**是已知未覆盖而不是缺陷**。
- **旁路不进生产包只证到「文本层 + 产物 grep 层」**，没有浏览器层核对（network 面板 / 产物加载链）。
  真浏览器今天仍未打开过（同上一节的第 5 槽）。
- **`devModeState` 是生产代码里的一个可变单例**，它只为横幅存在。若将来给问答面加「演示模式」一类
  真功能，别复用这一枚——它的语义是「此刻的数据是假的」，与「演示数据」是两件事。
- **`make frontend-build` 不在 `make test` 里**（同上通登记的形状）：本步的 vue-tsc 绿只在有人跑过
  那条命令时成立，CI 侧没有这一格。

## 管理端三面、接线与替身值域对拍的读数（2026-12-18，界面本体第 4、5、6 格）

### 1. 交付清单

**状态词按本册口径**：三面全部只到**替身级**——没有一次真服务端读数，也没有一次真浏览器读数。

- **知识库面**（`frontend/src/features/kb/`，新建三枚）：`KbListPage.vue` 332 行 / `KbForm.vue` 297 /
  `useKbList.ts` 111。升序游标（`after_id`）与文档面的降序族**刻意不共用实现**。
- **文档面**（`frontend/src/features/documents/`，新建八枚）：`DocListPage.vue` 296 /
  `DocDetailPage.vue` 392 / `UploadDialog.vue` 376 / `AclPage.vue` 104 / `AclPanel.vue` 542 /
  `useDocList.ts` 132 / `useAclSubjects.ts` 106 / `useSoftDelete.ts` 92。
- **授权面**（`AclPanel.vue`）：账面整表升序无「读更多」；四种 `result` 各有分支；认不出的值原样显示；
  409 那一支留「按编号撤销」的窄入口（读不出来时它是唯一坐标来源，而处置恰恰是撤销那一条）。
- **作业族**（`frontend/src/features/jobs/`，新建三枚）：`useJobProgress.ts` 127 / `jobTone.ts` 76 /
  `JobStatusTag.vue` 66。详情面按 `job_id` 轮询，列表面**不轮询**（列表行没有状态可渲染）。
  `jobTone.ts` 在本步内改过一版：删掉五枚后端从不发射的状态名（第 4 槽首条），四枚集合重排为
  `pending`+`running` / `succeeded`+`ready` / `failed`+`rejected`+`canceled` / `parsing`+`indexing`，
  头注释改成「状态串的真值只允许来自 `JobStatus` 与 `VersionStatus` 两族，判据在
  `tests/test_frontend_values_contract.py`」——**要加一档得先去后端加成员**。
- `frontend/src/shared/format.ts`（新建 71 行）：字节 / 时刻 / 比率的展示投影，纯函数。
- `frontend/src/dev/projections.ts`（新建 319 行）+ `dev/fixtures.ts`（重写）+ `dev/world.ts`（改）：
  替身应答表按后端源码现量修正（见第 4 槽前两发），回执投影集中到 `grantWriteBody` 一处。
- **接线**：`router.ts` 补 `kb` / `documents` / `documents/:documentId` / `documents/:documentId/acl`
  四条子路由（登记在兜底之前），`AppShell.vue` 两枚入口 `delivered: true`，
  `PlaceholderPage.vue` 的口径由「本轮还没交付」改成「不在已交付的六面里」并列齐六面。
- **类型通路收敛**：`shared/selectValue.ts` 更名为 `shared/fieldValue.ts`，拆出
  `nullableSelectValue` 与 `nullableInputNumberValue`（两枚控件值域不同形），判定共用一支 `positiveId`。
  三名消费者（`UploadDialog.vue` / `AclPanel.vue` / `DocListPage.vue`）同批改道。
- `frontend/src/api/acl.ts`：`result` 改用 `enums.ts:GrantResult`、`grant_id` 改可空、
  `GRANT_WRITABLE_TYPES` 由 `PRINCIPAL_TYPES` **减**出来（不另写名单）；`api/enums.ts` 新增
  `GRANT_RESULTS`；`api/envelope.ts` 的 `Meta` 键集按现量四键收窄。
- **三道新闸**（都是「读源码文本」型，不执行替身、不起浏览器）：
  `tests/test_frontend_stub_contract.py` 724 行 / **39 发**（替身 ↔ `docs/api.md` ↔ 后端 AST 的**键集**对拍）；
  `tests/test_frontend_stub_values.py` 322 行 / **11 发**（授权回执的**枚举值 ↔ 后端真值源**，
  补的是「键对、值错」那一族——键集闸结构上读不出 `created` 与 `revoked` 的区别）；
  `tests/test_frontend_values_contract.py` 526 行 / **38 发**（**调用点字面量** ↔ 后端真值：
  14 张译名池**全等**、8 枚字面量集合**子集**、六处分派点**逐文件登记**、五帧覆盖**恰等**）。
  它立的是一个 TS 结构上看不见的家族：`shared/labels.ts` 的池声明成
  `Readonly<Record<string, string>>`（不是 `Record<JobStatus, string>`），于是**没有穷尽性检查**，
  少一档 / 多一档 / 键名打错一个字母在 `vue-tsc` 与 `vite build` 上双双绿，而 `render()` 的宽进兜底
  会把它们演成「原样显示」。强制力只来自**双向登记表**：新写一张表而没登记，闸当场红。
  六发变异全部**内存态**（每个判定函数直接吃源码文本），另有一发把六枚判定在未变异的源码上重跑一遍
  并要求全绿——否则「判定自己坏了」会让变异闸变成空转。
- `tests/test_frontend_contract.py`：注册 `GRANT_RESULTS`（真值源是
  `src/kb/services/acl/grants.py:GrantResult`，**不是** `db/models/enums.py`——跨语言枚举闸第一次
  吃到服务层枚举，`_truth_classes()` 与 `PYTHON_TRUTH` 两处同批）。
- 文档面：`.claude/rules/http-entry.md` 里 `meta` 那句假话当场改口（旧句称有 `total` / `page_size`，
  现量全仓零发射点）；新建 `.claude/rules/web.md`（四节：为什么界面只认判据不认绿灯 / 契约九格 /
  控件层三个边界 / 静态挂载与部署形状的两个假象 + 替身层），末节随第四道闸改写；
  `CLAUDE.md` 索引表加一行指向它、「常用命令」补 `make frontend-install` / `frontend-build` / `web-dev`、
  「现状」段删掉「登录页形状未裁」那句（已裁且已落地）并新增一条**「界面只到替身级」**。

### 2. 判据与现量（每条都跑过）

- `make frontend-build` → **绿**（内含 `vue-tsc --noEmit -p tsconfig.app.json`）。**本步末态**（即
  `jobTone.ts` 删五枚之后重跑那一通）产物 `dist/index.html` **0.59 kB / gzip 0.44**、
  css **8.45 kB / gzip 1.88**、js `index-BUuekipG.js` **977.42 kB / gzip 311.96**、
  `3260 modules transformed`、`built in 3.27s`。
  删五枚之前那一通是 **977.47 / 311.99**（模块数不变——死分支不额外进图）；
  上一格未接线时是 651.82 / 215.37、3224 modules——**增量就是四面真正进图**。
- **「页面已接线」的判据是产物的模块清单，不是 build 退出码**：
  `npx vite build --sourcemap` 后读 `dist/assets/*.js.map` 的 `sources`，自有模块 **27 → 47**，
  `KbListPage` / `DocListPage` / `DocDetailPage` / `AclPage` / `AclPanel` 逐枚在场；
  再取「磁盘自有模块 − 产物自有模块」的差集，**本步末态复跑现量 磁盘 53 / 产物 47 / 差 6 枚**：
  `api/search.ts`（**零消费方**，见第 5 槽）+ `dev/` **四枚**（`bypass` / `fixtures` / `projections` /
  `world`，`main.ts` 的 `import.meta.env.DEV` 动态 import 被摇掉——这正是上一格「替身不进生产包」
  那句的**产物级复核**）+ `env.d.ts`（环境声明文件，**结构上不可能进图**，不许读成「未接线」）。
  反向差集（产物 − 磁盘）**空**。探针已清场：`.map` 删掉后连跑两通 `make frontend-build`
  哈希逐字回到 `index-BUuekipG.js` / `index-BxHxbJC6.css`（`--sourcemap` 那一通本身是
  `index-DEJLMqFI.js`，差一枚 sourceMappingURL 注释，不构成内容漂移）。
- **双字标签这一族没有门守着，且它的必要性是反向证出来的**：临时在 `JobStatusTag.vue` 插一枚野标签
  `<a-bogu-spline />` ⇒ **`make frontend-build` 仍然全绿**、`components.d.ts` **不登记它**
  （`AntDesignVueResolver` 只解析认识的名单），而「用过的 `a-*` 标签 ↔ 已登记组件」的集合差
  **当场抓到 `ABoguSpline`**。撤掉探针后现量 **registered 23 / used 23 / 两个方向差集皆空**。
  判据（可直接复跑）：
  `python3 -c` 抽 `components.d.ts` 的 `^    A\w+:` 与 `frontend/src/**/*.vue` 的 `<a-[a-z-]+`，
  按 PascalCase 归一后取双向差。
- 四道对拍闸 + 装载纪律闸单跑（三件事：pytest 直跑 / **不带** `--cov` / 单文件）。
  **本步末态那一通**（`jobTone.ts` 改动之后）：`tests/test_frontend_contract.py` **28 passed in 2.19s**、
  `tests/test_frontend_stub_contract.py` **39 passed in 0.33s**、
  `tests/test_frontend_stub_values.py` **11 passed in 0.26s**、
  `tests/test_frontend_values_contract.py` **38 passed in 2.72s**、
  `tests/test_frontend_dev_seam.py` **9 passed in 0.20s**；五份合跑 **125 passed in 3.96s**。
  本步更早那一通同三份的 passed 数逐字不变（11 / 39 / 28），秒数差 0.02–0.10s——
  **计数守恒、秒数漂移**，按规矩 24 后者不作证据。
- 值域闸的**变异复现**用的就是本步真修的两发现场：把 `revokeGrant` 成功支写回 `created` → 红；
  把 `absent` 支写成回显 `grant_id` → 红。另三发挡现量本身坏掉（读不到分支 / 归属错 / 计算式 result）。
- `make lint` → **All checks passed!**；`make type` → **Success: no issues found in 200 source files**
  （与上通同数——本步零 `src/` 改动，只有 `tests/` 与 `frontend/`）。
- **规矩 25 的三形状复扫**（`.py:NN` / `.md:NN` / 裸 `:NNN`，同时跑）对本步新建与改动的
  `rules/web.md`、本节、`frontend/src/**` 全部 **0 命中**。全库扫下来剩两类：本册更早那节里
  `core/errors.py:134` 两枚（**是上一格判据命令的一部分，按「旧读数留到整轮闭环再改」不动**），
  以及 `tests/test_frontend_*.py` 里的 `[:40]` 一类 Python 切片（裸冒号判据的已知假阳性，
  且 `tests/` 不在规矩 25 的射程清单里）。

### 3. 基线读数（规矩 24）

`make test-cov` 两通（带 `--cov` / 全库）——**「独占」指测量期间不落改动，不是指树干净**：
两通各跑在 19 / 23 项 `git status --short` 之上，且末态那通**跑前跑后 `git status --short` 逐字节相同**
（判据：两份输出各落临时文件后 `diff`，空 = 测量期间零改动落树），Δ 归因靠逐文件 collect 数：

- **本步内第一通 6159 passed / 26 skipped / 141 warnings in 156.62s**；TOTAL **15757 句缺 355 / 98%**
  （覆盖率行从**同一次** `.coverage` 用 `uv run coverage report` 读出，不是第二通测量）。
- **末态通 6197 passed / 26 skipped / 141 warnings in 172.78s**；TOTAL **15757 句缺 355 / 98%**
  逐字不变——本步零 `src/` 改动，新增的三份文件全在 `tests/`，覆盖率一个字也不该动，它确实没动。
- 链条：上一格 **6108** → 6159（Δ **+51** = `test_frontend_stub_values.py` 11 +
  `test_frontend_stub_contract.py` 39 + `test_frontend_contract.py` 参数表新增 `GRANT_RESULTS` 一格 1）
  → **6197**（Δ **+38** 全部归 `tests/test_frontend_values_contract.py`，现量 collect **38**）。
  skip **26 不变**（三道新闸都不碰服务端门控）。
- 上一通（开发期旁路那格）带 `--cov` 是 **141 warnings**，本步两通也是 **141**；同批的不带 `--cov` 那通
  本步**未取**（上一格取到 86），所以跨格比 warnings 依旧不构成证据——按既有口径，两个数只在
  「同命令 + 同 `--cov` + 同范围」内可比。
- 秒数 156.62s / 172.78s / 2.90s / 3.15s 只作现量，不作证据（同一棵末态树连跑五份闸
  3.96s 与 3.85s 两通，计数都是 125）。

### 4. 本步写下又被否证的句子

- **`features/jobs/jobTone.ts` 的头注释自称「覆盖 `JobStatus` 六员加版本侧那一档」，四枚集合里躺着
  五枚后端从不发射的名字**：`queued` / `waiting` / `chunking` / `embedding` / `discarded`。
  现量（2026-12-18，带引号字面量扫 `src/kb` 与 `docs/api.md`）**零命中**。它们的坏形状不是崩溃而是
  **永不命中**——`Set.has()` 对空集与对死成员同样安静，所以行为一字未变（本步重跑 build 的模块数
  3260 不变即此），坏的是**读代码的人**：他会把「界面上没出现这一档」读成后端的说法。
  这条直接立项了第四道闸，也否证了我自己在闸立项前写的那句「枚举镜像闸已钉住值域」——
  `tests/test_frontend_contract.py` 只吃 `api/enums.ts` **一枚文件**，`shared/labels.ts` 的十四张池
  与 `jobTone.ts` 的四枚集合**全在它的射程之外**。
- **「差集 6 枚 = `api/search.ts` + `dev/` 五枚」这句是本步早先写下的，复跑否证**：`dev/` 只有
  **四枚**（`bypass` / `fixtures` / `projections` / `world`），第六枚是 `env.d.ts`——
  它是环境声明，**结构上不可能进构建图**，把它记成「未接线」就是把判据写成会自己长假阳性的形状。
  同一次复跑还暴露了 sourcemap 探针自身的写法坑：`sources` 的路径相对 `dist/assets/`（`../../src/...`），
  按 `../src/` 前缀抽会得到**产物自有模块 0**（我第一次就量到这个 0）。
- **`api/acl.ts` 初稿把 `result` 抄成 `'created' | 'already' | 'absent' | 'conflict'`，且
  `grant_id: number` 不可空**——两句都错：真值源 `services/acl/grants.py:GrantResult` 四档含
  `revoked` 不含 `conflict`（`conflict` 是 GET 整列 409 的**错误码**，从不出现在 `result` 里），
  而 `absent` 回 `None`（「没有行可给」）。错法的后果不是编译失败而是**语义**：撤销成功落进
  「认不出的分支」，而回显请求 id 会让人以为库里真有一条。
- **替身 `revokeGrant` 成功支回了 `created`、不存在支回显了入参 `grant_id`**——两处都是
  「键集完全合法、值域是假的」。`tests/test_frontend_stub_contract.py` **通读这两发仍然全绿**，
  因为它比的是键名。这一发直接立项了 `test_frontend_stub_values.py`。
- **「菜单已解禁 + `make frontend-build` 全绿」不等于页面进了构建图**：`router.ts` 磁盘上原本只有
  `/login`、`/chat`、兜底三条，四面从未登记，而 `AppShell.vue` 已把两个入口标 `delivered: true`。
  症状恰好是最坏的一种——入口亮着、点进去由兜底页如实说「这一格不在已交付的界面里」，
  **不红，只误导**。根因是 `vue-tsc` 按项目文件类型检查、**不看导入图**，未接线的页面在类型门里恒绿。
  判据换成产物 `sources` 差集（第 2 槽）。
- **「产物里 0 处 `resolveComponent` ⇒ 运行期组件解析正常」这条推理不成立**：压缩会重命名该绑定，
  且 esbuild 默认 `charset: 'ascii'` 把非 ASCII 转义，于是**在 dist 里 grep 中文哨兵串恒 0**——
  两个 0 都是工具的产物而不是事实。要用 sourcemap 的 `sources` 或哈希比对。
- **野双字标签在两道门上是绿的**（上一格与本格的「antd 按需引入」叙述都默认了它会红）：
  `components.d.ts` 带 `@ts-nocheck`，`AntDesignVueResolver` 对认不出的名字**不解析也不报错**，
  构建照过。所以自动引入这一族**没有类型门保护**，只有集合差判据。
- **`a-input-number` 的 `v-model:value` 绑不上 `number | null`**（TS2322），而**把 null 摆进计算属性
  的类型也绑不上**（同一枚 TS2322）：它的 `value` prop 声明是 `ValueType | undefined`（不含 null），
  但运行时清空真会回 null。第一版为此返回 `string | number | null | undefined` 再红一次。
  最终形状 = 读侧按声明、写侧按行为，`positiveId` 收 `unknown`。
- **`cancel-button-props` 塞 `style` → TS2353**：`ButtonProps` 声明里没有 `style` 格（样式走 attrs 合并，
  props 字面量却按声明逐个校验）。改 `#footer` 插槽自摆两枚按钮。
  ——本条初稿给的理由是「`display:none` 的按钮仍占可聚焦位」，**那是没核的断言，已删**，
  换成真正触发它的那发编译错。
- **`grantRowOf` 第一版形参写 `Record<string, unknown>`** → TS2352（四枚必填属性缺失 ⇒ 重叠不足），
  必须走 `unknown` 再收。顺带把「不把 `any` 引回源码」这条落成了具体的报错码。
- 计划里「`shared/selectValue.ts` 一处换算够两枚控件」不成立：两枚控件值域不同形，
  一个函数两种语义会逼调用方猜，故拆两名并更名模块。

### 5. 未验 / 在册（别读成已验）

- **真 MySQL / 真栈一档仍未跑**，前置四条一字未变（Docker Desktop 未起、`.env` 两键须用户写、
  升 `kb` 主库到 head 或新建隔离库**要用户明说**、`make bootstrap` 要 tty + getpass）。
  **界面到今天为止没有一次真浏览器读数**：`make web-dev` 与 dist 直连两档都没走过，
  dev proxy 下的同源假象与 SSE TTFB 档位差（`rules/web.md`）仍只是口径。
- **`frontend/src/api/search.ts`（57 行）零消费方**——本步产物差集现量。它是 `POST /v1/search`
  的手写客户端，而六面里没有检索面（用户裁的射程）。**未裁**：留给后续轮还是删掉；
  现在它只被 `vue-tsc` 检查、不被任何通路消费，也就不被任何运行期事实证过。
- **四道闸全是「读源码文本」型**：不执行替身、不起浏览器、不比运行期响应。
  键序、大小写、嵌套层级这类「形状合法但内容漂」的漂移读不出来；
  `components.d.ts` 与页面标签的集合差**今天是台账判据，不是 Python 闸**（它依赖 gitignored 的
  `frontend/dist` 与 node 在场，同 `tests/test_static.py` 不读 dist 的那条口径）。
- **第四道闸自己的三道天花板**（写下来免得下一格把它读成值域总闸）：
  它只比**键与成员**，不比**译名内容**——`JOB_STATUS_LABELS` 把 `pending` 翻成「排队中」还是「进行中」
  后端没有真值源可比，那是文案评审的事；它证的是「字面量 ∈ 后端枚举」，**不证「该分支运行期会走到」**
  （本步那五枚死成员恰好两头都满足：成员合法地不存在，分支存在但永不命中）；
  集合的**归属**逐文件点名，一张新池放错目录就等于没登记——红话会说是没登记，不会说是放错了。
- **`make frontend-build` 不在 `make test` 里，也没有 CI**：本步的 vue-tsc 绿只在有人跑过那条命令时成立。
- **`AclPanel.vue` 542 行**超出 200–400 的建议带（未超 800 硬线）。拆分候选是它自带的三节：
  加票表单 / 账面表 / 409 的按编号撤销。本步不拆，登记为下一格。
- **语雀同款样式仍是用户推迟的一笔**：四面继续沿用 `rgba(0, 0, 0, 0.45/0.55/0.65)` 硬编码色，
  与 `shared/theme.ts` 的 token 化是同一在册债的两个面。
- **名册管理界面不在本轮射程**（授权面只吃名册只读下拉，且下拉封顶第一页），属「范围不是遗漏」；
  后端侧部门**只能建**（无改写、无删除通路）这件事本步一个字未动。
- **`label` 档授权今天不会命中任何人**（`label_assignment` 零写者），界面上是一段警告而不是缺陷；
  这一格在页面上重写了一遍 `rules/acl.md` 的口径，**指针已挂但文案仍是第二处**，整轮闭环时并掉。

## 登录按钮不发请求：一枚可选 prop 的静默形状（2026-12-18，真浏览器 A/B）

这一格不是新功能，是**替前一格补上它欠的证据**。`LoginPage.vue` 在树里改了许久却没有台账，
而改它的那句理由当时只写在代码注释里——注释引用了本节名，本节却不存在，那是一条悬空指针。

### 1. 交付清单

- `frontend/src/features/auth/LoginPage.vue`：`<a-form>` 补 `:model="form"`（一处属性、一段说明注释，
  现 7 增 1 删）。**这是通路修复而不是样式修复**：少了它，点提交与在口令框按回车都是零请求。
- `tests/test_frontend_form_gate.py`（新建 127 行 / **3 发**）：凡绑 `@finish` 的 `<a-form>`
  必须同标签绑非空 `:model`（普遍那发）+ 点名登录页仍成对且解析器读到恰 1 枚开标签（防空转）
  + 开标签正则不许把 `<a-form-item` 读成表单（判据自身的读数干净）。

### 2. 判据与现量（每条都跑过）

- 闸：`uv run pytest tests/test_frontend_form_gate.py -q --no-cov` → **3 passed**。
  **4 发变异 N1…N4 存活 0**（N1 摘 `:model` → 2 failed；N2 登录页改走 `@click` → 2 failed；
  N3 让 `KbForm.vue` 长出一枚没绑 `model` 的 `@finish` → 1 failed；
  N4 删掉正则的 `(?![\w-])` 负向断言 → 2 failed）。逐发内存还原，替换命中 ≠1 即作废。
- **真浏览器 A/B（唯一差异是一枚 prop，真栈 `kbp8w` + 真 Chrome）**：
  - 带 `:model`：`POST /v1/auth/login` → **RESP 200** → 两发 `GET /v1/whoami` →
    `GET /v1/knowledge-bases?page_size=100`；URL 落到 `/chat`；
    字段错误集 `[]`、banner `null`；cookie `kb_session`、localStorage `kb.csrf_token`；
    控制台错 1 条 = `/favicon.ico` 404（在册）。
  - 摘掉 `:model` 后**重新构建**：`afterClick.requests []`、URL **停在 `/login`**、
    `.ant-form-item-explain-error` **也是空**（连「请填写」都没有）、banner `null`、
    口令框回车同样零请求，cookie 与 localStorage **全空**。
  - 还原后再跑一遍：请求恢复、URL `/chat`（三通之间只换了那一枚属性与一次 `npm run build`）。

### 3. 基线读数

本格不取全库基线（工作树仍另有 worker 那一格未提交，规矩 24 要求独占）。
`make lint` / `make type` 只跑 Python，对 `.vue` 零射程；`npm run build`
（= `vue-tsc --noEmit -p tsconfig.app.json && vite build`）在**摘掉 `:model` 的那一通照样绿**
（3.06s 通过）——这是本格最值得记的一句：**类型门抓不到它**，
因为 `model` 在 antd 的声明里本就是可选 prop，而自动引入的 `components.d.ts` 自带 `@ts-nocheck`。

### 4. 本步写下又被现量否证的句子

1. **「`vue-tsc` 会替我们盯住模板里的 prop 拼写」**——否证。摘掉一枚**必需的可选 prop**
   两通都绿。同族先例已在 `rules/web.md` 记过（`AntDesignVueResolver` 对野标签既不登记也不报错），
   本发是同一件事的 prop 侧。
2. **「界面上什么都没发生 = 前端报错了」**——否证。`pageErrors` 只有 favicon 那一枚，
   antd 在 `props.model` 为假时是**静默 return**（`validateFields` 那条 reject 走的是它内部的
    Promise 链，不冒泡成未处理拒绝），所以「点了没反应」既不在控制台也不在页面上留痕。

### 5. 未验 / 在册

- **只有登录页一处 `@finish`**：`KbForm.vue` 走 `a-modal` 的 `@ok` + 手工 `validate()`，
  不在这条判据的射程内。它是否也该换成一通路，属界面下一轮的一致性整理，不是缺陷。
- 普遍那发在「全仓再无 `@finish`」时**主动红**（`examined == 0` 那一路，N2 实测拿到 2 failed）。
  这是刻意的：静默空转比红更坏。
- **顺带现量一处口径待核**：登录成功后前端发的是 `GET /v1/knowledge-bases?page_size=100`，
  `page_size` 上界 500、默认 100（`docs/api.md` 知识库列表那一节）——**这条是合规的**，
  `rules/web.md` 判据 3 禁的是**响应 `meta` 里回显** `page_size` / `total`，不是请求侧。
  两处口径此前读起来像互相打脸，在此钉清。
- 这一格没有 E2E 常驻测试兜底：A/B 是带日期的量具（`/tmp/p8web/pw-login-ab.js`），
  与「净化行为正确至今没有闸」同一格已登记盲区（要一档真跑浏览器的常驻测试才能一起收）。

## 答案正文的 markdown 渲染与两道量具的读数（2026-12-18，问答面的一格）

起因是用户四条不满的第一条（「答案的 markdown 没有格式化」）。交付面是两个文件加两道量具，
但**这一格值钱的是读数**：第 4 槽那三条否证全部出在「渲染器与净化器怎么接」上，
而它们没有一条能在 `make test` 或 `make frontend-build` 的绿灯里露出来。

### 1. 交付清单

- `frontend/src/shared/markdown.ts`（新建 200 行）：全仓**唯一**的 HTML 产地。
  次序是硬的——marked 解析 → DOMPurify 白名单 → 属性钩子加固。
  头注释写三条取舍（不用 `USE_PROFILES` / `img` 与 `input` 不在表里 / `href` 只收绝对 http(s)）
  与「为什么渲染只在落定之后」。
- `frontend/src/features/chat/AnswerDoneBlock.vue`（改，现 292 行）：正文两支渲染——流式期插值 +
  `pre-wrap`，落定后 `v-html` 且**不带** `pre-wrap`（`breaks: true` 已经发 `<br>`）；
  新增 `.answer__markdown` 一族 `:deep()` 规则；另修一条与本格相邻的假话——
  `stream_error` 的下半句原来是无条件那句「正文保留在上面」，而该错误完全可以赶在任何 `delta` 之前，
  现在按「这一轮到底吐过字没有」分两支（`streamErrorHint`）。
- 依赖 +2：`marked@15.0.12`、`dompurify@3.5.1`（`frontend/package.json` 与 `package-lock.json` 同批）。
- `tests/test_frontend_markdown_gate.py`（新建 442 行 / **14 发**）：源码结构闸五族
  （`v-html` 一处 / 两套依赖各一个 import 处 / 原生 DOM 写入 API 零在场 / 配置的承重格没被顺手改 /
  两支渲染的边界）。
- 两份量具**不落库**（沿用 `pw-read` 那一族的形状）：esbuild 把 `shared/markdown.ts` 原样打成浏览器包
  （不改一行源码），真 Chrome 里逐载荷调用；另两份归因用的入口（只 DOMPurify / 只 marked）同性质。

### 2. 判据与现量（每条都跑过）

- 闸本身：`uv run pytest tests/test_frontend_markdown_gate.py -q --no-cov` → **14 passed**。
  **13 发变异 M1…M13 存活 0**（逐发内存还原，替换式命中 ≠1 即中止）。M3 逼出了 `_statement()`
  的按语句切法（上一格同族教训的延续），M11 / M12 / M13 钉的就是第 4 槽那三句。
- 真浏览器载荷面（18 发）：`pwned_sum 0`、`threw []`、危险属性集**空**、
  **跨全部载荷存活的属性名并集只有 `align` 一枚**、`page_errors 0`。载荷点名：
  `img_onerror` / `script_tag` / `svg_onload` / `iframe` / `js_href` / `md_js_link` / `data_href` /
  `relative_href` / `style_attr` / `class_attr` / `form_input` / `event_button` /
  `code_fence_payload` / `inline_html_in_paragraph` / `align_pure_dompurify` / `mxss_listing` /
  `template_math` / `empty`。
- 同一通的富结构面：`h1 1 / strong 1 / table 1 / td 6 / ul 1 / li 2 / blockquote 1 / pre 1 / code 1`、
  `th_align ["left","right",null]`（第三列声明是 `|---|` 无对齐，**这个 null 是对的**）、
  `img_tags 0 / input_tags 0`、`image_placeholder_text true`、
  外链 `{target:_blank, rel:noopener noreferrer}`、`node_count 27`。
- **真页面 + 真服务端 + 真模型**那一通（`KB_WEB_DIST=frontend/dist` 直连档，租户 `p8web`，
  模型 `qwen3.8-flash`，问句显式要求「二级标题 + `|:---|---:|` 表格 + 无序列表 + 一行图片语法」）：
  `rich_nodes 1 / plain_nodes 0`——落定的回合确实换成了富文本而不是纯文本；
  结构 `h2 1 / table 1 / th_align ["left","right"] / ul 1 / li 2`、`image_placeholder true`、
  `child_tags [h2,table,ul,p]`；**`:deep()` 真生效**（`first_child_margin_top 0px`、
  `list_padding_left 22px`）——这一条必须量：scoped 漏 `:deep()` 的形状是「规则静默不生效、
  不红不响」，而样式表读不出来。时序：`ttfb 104.9ms`、31 帧、`stream_end 3223.1ms`、
  发出到落定 `4829ms`；元信息格「令牌 入/出：864 / 103」「耗时：3104 ms」「第 1 轮 · assistant」，
  标签「正常回答 / qwen3.8-flash」，异常账空，引用 5 条。控制台错 1 条 = `/favicon.ico` 404（在册）。
- 接线（`rules/web.md` 判据 1）：`--sourcemap` 后磁盘自有模块 **54** / 产物 **48** /
  差集恰为已登记六枚（`api/search.ts` + `dev/` 四枚 + `env.d.ts`），反向差集**空**
  ⇒ `shared/markdown.ts` 真进图。`.map` 删掉后重跑，哈希回到 `index-Ca1-z0u3.js`。
- 体积代价（`make frontend-build`，同树前后两通）：js `977.42 → 1,050.91 kB`
  （gzip `311.96 → 338.51`）、css `8.45 → 10.37 kB`（gzip `1.88 → 2.21`）、
  `3260 → 3263 modules`。带 `--sourcemap` 那一通是 `index-C5E3Yu_r.js` / 1,050.95 kB / gzip 338.55，
  差额是 sourceMappingURL 注释，不构成内容漂移。

### 3. 基线读数

本格**不取全库基线**：工作树此刻另有两格未提交（登录页修正、worker 空转交事务），
规矩 24 要求那一通独占。上面所有计数都是本格自己的两道量具 + 一次真页面串链。

### 4. 本步写下又被现量否证的句子

1. **「`new Marked({ renderer })` 就能换渲染器」——否证。** 构造后 `parser.options.renderer`
   不是我们给的那个实例：装配点是 Parser 里的 `this.options.renderer = this.options.renderer || new _Renderer()`，
   构造不吃这个键。界面上**不红**——marked 出默认 `<img>`，DOMPurify 按白名单把它抹掉，
   于是图片从「一行占位文字」退化成「整行消失」，正是规矩 10 那一族。
2. **「改成 `parser.use({ renderer: new AnswerRenderer() })` 就生效」——否证，而它本身就是上一条的修法。**
   `use` 装载覆盖靠 `for (const prop in pack.renderer)` 遍历要覆写的键名（`lib/marked.cjs` 的 `use`），
   而 **class 方法不可枚举**：循环体一次都不执行，`defaults.renderer` 被换成一份**默认** `_Renderer`。
   两种错法的读数逐字相同。生效的是第三种——`use({ renderer: <对象字面量> })`，
   marked 交出的类型名 `RendererObject` 本身就在说「这是方法表，不是 Renderer 子类」。
   本格直到真浏览器读出 `image_placeholder_text` 由 `false` 翻成 `true` 才算收口。
3. **「`ALLOWED_ATTR` 收了 `align`，表格对齐就保住了」——否证。**
   `ALLOWED_URI_REGEXP` 不是 href 专用格：DOMPurify 的 `_isValidAttribute` 在「名字过白名单」之后，
   对**不在 `URI_SAFE_ATTRIBUTES` 里的属性一律拿这枚正则去匹配属性的值**。
   于是收紧成 `^https://` 会把 `align="left"` / `colspan` / `rowspan` / `start` 一起判死
   （`title` 幸存，因为它本来就在 URI-safe 默认表里）。逐轴 bisect（真 Chrome，DOMPurify 3.5.1，
   同一份 `<th align="left">`）：不带该正则 **活** → 带上 **死** → 带上且 `ADD_URI_SAFE_ATTR` 四枚 **活**，
   而同一份配置下 `href="/rel"` 与 `href="javascript:…"` 仍被摘干净。
   **修法是声明哪些属性不带协议，不是放松那枚正则**（放松等于把第 3 条裁决一起丢掉）。
   症状值得记：表格对齐整族丢失，而「后端没回对齐」与「我们把对齐判死了」在界面上逐字同形。

### 5. 未验 / 在册

- **「净化器真挡得住某个载荷」至今没有闸**，只有带日期的真浏览器读数；`make test` 里那 14 发读的是
  源文本结构。与「帧形对拍首轮不引 vitest」是同一格已登记的盲区，收口要一档真跑浏览器的常驻测试。
- **marked 与 dompurify 全在首屏 chunk**（+73 kB 原始 / +26 kB gzip）。唯一消费者是答案块，
  理论可按需切；本轮不做——要先有「首屏只登录不问答」的读数支撑，否则是给没测过的轴上旋钮。
- 引用角标在真页面上仍是**纯文本** `[3]`（模型原样发的，markdown 不认它是上标）。
  要做成角标得加一条 marked 扩展，而其语义归生成侧裁（`rules/generation.md` 引用角标那一节），
  不在本格顺手定。
- `/favicon.ico` 404 是那唯一一条控制台错误（在册，属静态面那一格）。
- 富文本的**长文**性能未量：落定后一次性解析，500 字符与 5,000 字符的差异没有读数。

## 空转的 worker 挡住受理端点：supremum 锁与一支被漏掉的回滚（2026-12-18，真 MySQL 现场 + 四发变异）

这一格不是读代码读出来的，是**上传失败**逼出来的。真栈 `kbp8w`（MySQL 8.4 停在 head
`0007_auth_session`，`make run` 加一台常驻 worker）上点上传，同一时段 uvicorn 访问日志里
15 发 `POST /v1/documents` 有 **3 回 500**，结构化日志里 **5 发** `request_failed` 全是
`(1205, 'Lock wait timeout exceeded; try restarting transaction')`，时间戳
07:48:39 / 07:51:40 / 07:52:47 / 07:54:42 / 07:55:42Z（`request_id` 前缀
`56423d40` / `d2a38db1` / `57b44c3e` / `e723d13b` / `f9c97a99`）。
**间歇而不是必现**正是这一格的形状：只有受理那发 INSERT 恰好撞进 worker 的空转睡眠才会挡。

### 1. 交付清单

- `src/kb/workers/loop.py`（35 增 14 删）：空手一轮在**决定睡不睡之前**先交出事务；
  `_discard` 改名 `_end_round_transaction`，docstring 写清三支意图（两支轮级失败 + 一支空手）
  与「三种意图共用一个调用点是刻意的」。模块 docstring 第 3 条补后半句、第 4 条跟着改名、
  「提交点」那一段补上反向的一侧（「一个调用点、三个调用方」），并在「能测到哪一步」里
  把 SQLite 挡不住的那一格点名给新文件。
- `src/kb/workers/__init__.py`（6 增 3 删）：决定 3 的配额说明同步改口。
- `tests/test_workers_claim.py`（9 增 4 删）：`_TRANSACTION_QUOTA` 里 `loop.py` 那一行的注释改口。
  **配额字面值 `(1, 1)` 一字未动**——这是本格最想留住的一句：调用方从两支变三支，配额不涨。
- `tests/test_workers_loop.py`（40 增）：`_TransactionAwareSleeper` 夹具（在真要睡的那一刻读一次
  `session.in_transaction()`，不改被测代码）+
  `test_an_idle_round_hands_the_transaction_back_before_sleeping`。
- `tests/test_worker_idle_lock_mysql.py`（新建 355 行 / **3 发**）：见下槽的第二组判据。
  文件头明写两个前置（同库不得有别的常驻 worker、`ingest_job` 不得有 pending 行），
  以及「锁的**模式**没有直读到，本文件只主张挡住 / 没挡住」。
- `.claude/rules/workers.md`：三处同批——「候选读的那把锁」那条的原句上挂 dated 补正
  （代价那句只对作业侧成立）、新增一条「空手一轮在决定睡不睡之前先交出事务」的口径
  （含三支共用一个调用点、配额不涨的理由、两档互为盲区、未验面），以及把过期引用 `_discard`
  改口成新名。判据 `grep -n _discard .claude/rules/workers.md` 现量 **3 处**且**逐处都有归属**：
  改名注记本身 1 处（「由 `_discard` 改名」），另 2 处是被引测试**文件名**
  `test_workers_discard.py`——**不是**残留的旧函数名。这条不是「归零」型判据：
  旧名字留在解释里是刻意的，读者要知道它曾叫什么。

### 2. 判据与现量（每条都跑过）

- **真库**：`RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=13348 … pytest
  tests/test_worker_idle_lock_mysql.py -q --no-cov` → **3 passed in 3.09s**
  （跑前 `select count(*) … status='pending'` 回 **0**；库在 `0007_auth_session`）。三发分工：
  `test_an_unended_idle_claim_blocks_the_intake_insert`（**机制**：手写一笔不交出的空手领取事务，
  另一条连接的 INSERT 等满 1205；`rollback` 后同一发立刻通过——它是「不修」那侧的反面对照），
  `test_the_worker_loop_does_not_sleep_on_the_intake_lock`（**产品**：真跑 `run_worker`，
  探针挂在 sleeper 上，在「决定要睡」那一格去插），
  `test_the_reclaim_commit_survives_the_idle_rollbacks`（**连带**：空手的 rollback 不许吃掉回收
  那一步已提交的 `running → pending`，换一条新物理连接读回）。
- **替身级**：`pytest tests/test_workers_loop.py tests/test_workers_claim.py
  tests/test_process_worker.py -q --no-cov` → **205 passed in 4.61s**。`make lint` / `make type` 绿。
- **四发变异存活 0**（`/tmp/p8web/lockgate_mutate.py`，逐发内存还原，替换命中 ≠1 即作废）：
  - X1 摘掉空手分支那次交出事务 → 替身级 **1 failed**
    （`test_an_idle_round_hands_the_transaction_back_before_sleeping`）；
    真库 **2 failed / 1 passed**（产品那格 + 连带那格，机制那格本就不走循环故仍绿）。
  - X2 把交出事务挪到 `sleeper(poll)` **之后**（顺序写反：不是崩溃而是「挡满一个轮询间隔」）
    → 替身级 1 failed、真库 1 failed（只有产品那格红——**这正是它必须存在的原因**：
    替身级读的是布尔，读不出「挡多久」）。
  - X3 在空手分支另起一处自写 `session.rollback()`（不共用那个调用点）→ 配额闸
    `test_only_the_step_driver_opens_a_transaction` 当场红。
  - X4 空手那一支改成 `session.commit()`（交出事务的意图成立，但把「顺手提交」开了个口子）
    → 同一发配额闸红（commit 那侧 1 → 2）。
- **修复后的现场对照**（真进程 + 真端点，与上面那批 500 同一台库同一台栈）：常驻
  `kbp8w-fixed`（16:44 起，探测时已活 1 小时 02 分、队列排空因此**正在空转轮询**）在场时，
  经真浏览器（真 Chrome + 同源 dist + 真会话 cookie）连发三上传，字节各不相同：
  三发全 **200**，`document_id` 31 / 32 / 33，`job_id` 208 / 210 / 212，`deduped` 全 false，
  耗时 **201 / 38 / 28 ms**，控制台零错误。事后 `ingest_job` 回读：三行 `parse` 全部
  `status=succeeded`、`attempts=1`、`locked_by='kbp8w-fixed'`，pending 回到 0。
  **同一条通路修复前是等满锁超时**，这才是「挡住 / 没挡住」在 HTTP 层的对照读数。

### 3. 基线读数

本格不取全库基线（工作树里另有用户自己 stage 的 `docs/QA.md`，规矩 24 要独占）。
量具把 `innodb_lock_wait_timeout` 钉成 **2 秒**（生产默认 50 秒），判读带上下界：
「挡住」的下界 1.5 秒（留 0.5 秒调度余量），「没排队」的上界 1.0 秒——**2 秒与 30 毫秒之间
没有中间态**，所以不需要读锁就能二值判定。这不是把生产参数改了：只在探针的新连接上 `set session`，
`NullPool` 下必须由 connect 事件逐条重打（那条坑记在 `tests/mysql_race_support.py` 文件头）。

### 4. 本步写下又被现量否证的句子

1. **「`loop.py` 那格 `(1, 1)` 说的是两支失败共用一个回滚点」**——否证：现量
   `_end_round_transaction` 的调用方是**三支**。配额数的是**调用点个数**而不是分支个数，
   所以三支共用一个点时配额仍是 1；把它写成「配额抬到 2」会把「一个点、三支调用方」读歪成
   「两处收尾」，而后者才是真该挡的形状（X3/X4 两发的红话指的就是这个）。
2. **「空手一轮没有写入，所以事务里没有东西可丢，不必收尾」**——否证：领取那句
   `SELECT … FOR UPDATE SKIP LOCKED` 在**扫到 0 行**时照样开事务并给 supremum 伪记录加 X 锁。
   「没东西可丢」不等于「没东西要交」，这一字的差别就是那 3 回 500。
3. **「`ingest_job` 的 INSERT 与 worker 的领取互不相干」**——否证：INSERT 的插入意向锁与那把锁冲突，
   真库上同时量到「挡住 ⇒ 等满 1205」与「交出 ⇒ 立刻通过」两个读数。
4. **「1205 只出现在受理端点」**——**只对了一半，且分母没对平**：5 发 `request_failed` 的
   `path` 串全是 `/v1/documents`（该路径 GET 与 POST 共用，日志行里不带方法），
   而访问日志同时段只有 3 行 `POST … 500`。**5 与 3 的差未解释**，按未验项登记（见第 5 槽），
   不许把「3」读成「1205 的次数」。
5. **「这套机制没人记过」——否证，而且是最该留住的一条：`rules/workers.md`「候选读的那把锁」
   早在 2026-12-14 步 T 就写对了机制（空扫照样锁到 supremum，`performance_schema.data_locks`
   直接数到 `RECORD/X@PRIMARY ×11`），**但它把代价记成「只有一个白睡的
   `WORKER_IDLE_POLL_SECONDS`」**——那句在作业侧成立，在写侧不成立。漏的不是知识而是从
   「锁住了」走到「锁多久、期间谁在等」的那一步：`claim` 留下的事务当时跨整个轮询间隔不交出。
   本步已在那条原句上挂 dated 补正，并单列一条口径（含三支共用一个调用点、两档互为盲区的形状）。
6. **「`rules/workers.md` 不在场」——**这句是我本步自己写进第 5 槽的假话，当场否证**：
   判据 `ls .claude/rules | wc -l` 现量 **15**，`workers.md` 在场（`CLAUDE.md` 索引表那一行
   也早已指向它）。成因是那条 `ls` 跑在 `/tmp/p8web` 的工作目录下，把「cwd 里没有」读成了
   「仓里没有」——**判据命令必须同时钉住自己的工作目录**，否则它给的是另一个目录的事实。
   同批还露出该文件仍写 `_discard` 是唯一的 rollback 调用点（改名后成了过期引用），两处已随
   本提交改掉。

### 5. 未验 / 在册

- **5 与 3 那个差没对平**：判据两条——
  `grep '"event": "request_failed"' <api 日志> | grep -c 1205` 给 **5**；
  `grep -o 'POST /v1/documents HTTP/1.1" [0-9]*' | sort | uniq -c` 给 12×200 + **3**×500。
  成因未分辨（可能是同刻的 GET 列表也撞上，也可能是访问日志缺行）。
- **锁的模式没有直读**：本账号在 `performance_schema.data_locks` 上是 1142、
  `information_schema.innodb_trx` 上是 1227（现测记录在 `tests/test_api_documents_delete_mysql.py`
  文件头）。所以本格只主张「这笔事务挡住了别人的 INSERT」，**不主张它是 gap / next-key /
  supremum 中的哪一种**——与 `rules/workers.md`「候选读的那把锁只有源码级证据」是同一族边界。
- **生产侧的等待时长未量**：量具钉 2 秒，生产默认 50 秒 ⇒ 真用户在修复前要等满 50 秒才拿到 500。
  这个数本机未量，别把 2 秒当成用户感知。
- **`FOR UPDATE` 若哪天被摘掉**，机制那格会当场红而产品那格会**假绿**（压根没锁 ⇒ 插得进去）。
  文件头写了这层依赖关系：第二格的绿只在第一格绿的前提下可读。
- 主栈 `kb` 库仍停在 `0001_initial`，所以本文件指着主库跑会 skip 或前提不成立；
  它今天只在 `kbp8w` 那枚一次性隔离栈上跑过（拆栈即不可复现，按带日期的读数对待）。
- 空转格的另一半——**「有活时不睡」会不会把 INSERT 饿死**——没有读数。
  本轮只修了空手那一支，busy 那一支的锁持有期是一条 job 的结算，这是设计而不是已验。
- **用户侧等了多久没有读数**：访问日志只记服务端码，那 3 回 500 之前浏览器是转圈到超时还是
  提前中断，本机未量（与上面「生产 50 秒未量」是同一格的两面）。

## 会话历史回灌与两枚历史降级码（2026-12-18，记忆 L0；用户四条问答页不满里的第 2 条）

立项句是用户报的「两个问题的关联性没有」。今天交的是**甲档**：把同会话的上文读回来、按轮次配对、
进 `messages` 而不是拼进 system 文本。L1（会话摘要）/ L2（用户长期事实）/ L3（事实的语义召回与撤销）
仍在册（任务 #16/#17/#18），**未推迟但也未开工**。跨层口径的 canonical 已挪到
`.claude/rules/generation.md`「会话历史回灌与两枚历史降级码」那一节，本节只留读数与债。

### 1. 交付清单

`src/` 六份：

- `services/qanswer/records.py` — 新 `recent_turns`（窄读三列、`cast(role, String())`、降序取行
  升序交回、`limit HISTORY_MAX_TURNS * 2`、跳过孤儿半轮、脏 `role` 抛 409）＋ `PriorTurn` 的宿主
  关系与五条口径的 docstring。
- `services/generation/prompt.py` — 口径 6 六条（历史进 `messages` / 剥旧角标 / lane 次序
  首条来源→事实→历史→其余 / `history_room` 含 `reserve` / `overflow` 不含历史 / 装不下截半）；
  新常量 `_HISTORY_TOKEN_CAP = 1600`、`_HISTORY_CLIP_TOKENS = 1200`、`_HISTORY_CLIP_MARK`。
- `services/generation/complete.py` — `dropped_history` → `history_dropped`、
  `clipped_history` → `history_truncated` 的分派。
- `services/generation/outcome.py` — `GenerationCode` 两枚新档（降级码十三档 → **十五档**）。
- `services/generation/answer.py` — `history` 参贯通（默认 `()`，守恒旧调用形状）。
- `services/qanswer/__init__.py` — 出口加 `recent_turns`；**分层那句口径就地重裁**（见第 4 槽第 4 条）。
- `api/chat.py` — `_settle_turn` 的次序注释补一行、`_settle_turn` docstring 从七步改九步
  （加「取号」「历史」）、`recent_turns` 的调用点与 `history=history` 接线。

`tests/` 六份，**新增 36 发用例**（判据：
`for f in tests/test_api_chat.py tests/test_api_chat_server.py tests/test_generation_answer.py tests/test_generation_outcome.py tests/test_generation_prompt.py tests/test_qanswer_records.py; do git diff -U0 -- $f | grep -c "^+def test_"; done`
→ 3 / 2 / 4 / 0 / 18 / 9；`test_generation_outcome.py` 那 0 是改既有码集对拍而不是加发）。

`frontend/` 两份：`api/enums.ts` 的 `DEGRADED_CODES` 加两枚、`shared/labels.ts` 两条话术
（「上文一轮都没带入」/「上文被截了一半」）。

文档三份：`docs/api.md`（`conflict` 行两处→三处并补两个别处没有的形状、`degraded_codes` 十档→十二档、
失败分界表「响应体之后」补 `conflict`、新增一段说清那发为什么必然落在帧里）；
`.claude/rules/http-entry.md`（帧里码「六枚」改口「七枚」＋两个子弹）；
`.claude/rules/generation.md`（新节）。

### 2. 判据与现量（每条都跑过）

- 常量现量：`grep -n "^HISTORY_MAX_TURNS\|^_HISTORY_TOKEN_CAP\|^_HISTORY_CLIP_TOKENS" src/kb/services/**`
  → 6 / 1600 / 1200。
- **替身级变异族：20 发，存活 1 发**。量具 `/tmp/p8web/historygate_mutate.py`（不入库），
  判据 `uv run python /tmp/p8web/historygate_mutate.py`；`preflight` 先扫锚点命中数，
  命中数不为 1 的那发当场作废。逐发 verdict 尾行（2026-12-18 复跑）：H2 1 failed、H3 3 failed、
  H4 1 failed、H5 5 failed、H6 2 failed、H7 1 failed、H9 10 failed、H10 2 failed、
  C1 1 failed、C2 1 failed、W1 2 failed、**W2 1 failed（被杀）**、R1 2 failed、
  **R2 64 passed（存活）**、R3 2 failed、R4 2 failed、R5 2 failed、R6 7 failed、R7 2 failed。
  （H1 那一发的尾行在本次 tail 之外，verdict 是被杀；总数与存活数是本通读数的承重点。）
- **R2 存活是等价而不是漏锚**，等价证明在 `rules/generation.md`：SQL 已 `limit HISTORY_MAX_TURNS * 2`
  且降序，配对后最多正好 6 轮，两个切片在可达输入上同值。失效条件同节点名（哪天加宽那个 `limit`，
  承重点从 SQL 挪回切片）。
- **W2 的击杀者是「行窗口装满」那一发**（不是任何断边界的用例）：单独复跑
  `before_ordinal=ordinal + 1` 后 `uv run pytest tests/test_api_chat.py -q --no-cov` →
  `FAILED tests/test_api_chat.py::test_the_boundary_still_excludes_this_turn_when_the_row_window_is_full`
  + `1 failed, 27 passed`。
- **本段新加的那发 HTTP 锚把 R4 / R5 的击杀数各抬一枚**（早先那通 1 failed → 本通 2 failed）。
  锚名 `tests/test_api_chat.py::test_a_dirty_role_ends_the_stream_with_a_conflict_frame_and_a_200`；
  它自己配了两发变异复验：`recent_turns` 的自判改成沉默放行 ⇒ 该发红（与
  `test_a_dirty_role_on_a_history_row_is_refused_rather_than_guessed` 同批红）；把脏值回显加进
  409 文案 ⇒ 两发同时红（负断言 `"robot" not in message` / `not in str(frames)`）。
  还原后 `uv run pytest tests/test_api_chat.py tests/test_qanswer_records.py -q --no-cov` → **64 passed**。
- 前端闸：`make frontend-build` 绿（内含 `vue-tsc --noEmit`），产物 `dist/index.html` 0.59 kB /
  gzip 0.44 kB、CSS 10.37 kB / gzip 2.21 kB、JS **1,050.99 kB / gzip 338.55 kB**（vite 自报
  chunk > 500 kB 警告；预算超支登记在第 5 槽）。枚举对拍闸随 `make test` 跑（`test_frontend_contract.py`）。
- `docs/api.md` 与代码同步由 `tests/test_api_docs.py` 钉；**端点小节里的失败表不在它的射程**（第 5 槽）。

### 3. 基线读数（独占工作树，终树）

命令：`uv run pytest -q --cov=src/kb --cov-report=term-missing`（**带 `--cov`、全库范围、不带 `-rs`**）。
跑前跑后 `git status --short` 逐字相同（判据 `diff` 两条快照 → 空）。

- **6256 passed, 27 skipped, 139 warnings in 188.50s (0:03:08)**，退出 0。
- `TOTAL 15855 358 98%`。
- 本步四份承重模块：`services/qanswer/records.py` 75/0/**100%**、`generation/complete.py` 84/0/**100%**、
  `generation/prompt.py` 187/3/98%（未覆盖 3 行）、`api/chat.py` 111/3/97%（未覆盖 3 行）。
- `ruff check` All checks passed；`ruff format --check`（本步四份）already formatted；
  `mypy src` no issues in 200 source files。
- **上一通 6255 早于本段两处修复**（`records.py` 的 409 文案 + `test_qanswer_records.py` 的断言升级 +
  本段新加的 HTTP 锚），那一通登记在册但不能当终树读数用；本通 6256 = 6255 + 本段新增那一发。
- skip 27 与上一提交台账的 26 之差**不在本步**：短摘要一行可挂两枚，且上一格新登记了门控文件；
  差额未逐枚归因，按「不可归因」登记而不是写成「本步无新增 skip」。
- 秒数（188.50s / 早先那通 197.18s）不是常数，不作回归证据（规矩 24）。

### 4. 本步写下又被现量否证的句子

1. **`_HISTORY_TOKEN_CAP` 初值 900 被否证**：1728 格扫参下它把「带记忆」与「没传历史」压成同一形状，
   抬到 1600。截半兜底那一支（其四）也是被同一读数逼出来的，不是优化。
2. **`make fmt` 只会动本步文件**：否证——它扫改 14 枚无关文件，`git restore` 后现量「HEAD 本非
   ruff-format-clean」。以后跑 `make fmt` 要按文件点名，别指望它天然收敛在本步。
3. **判据 `grep -c "^Would reformat"`**：抓到 0 而事实不为 0——ruff 的真消息是
   `unformatted: File would be reformatted`。「判据坏而此刻结论对」，判据已换。
4. **分层那句「`qanswer` 不 import `generation` 之外的生成件」**：被本步重裁成「只 import 值对象、
   不 import 机器」。重裁的理由写在 `services/qanswer/__init__.py` 模块头：不在这里另立一个同形
   dataclass 是承重选择（两份「一问一答」的字段表会在下一次加列时静默分叉）。
5. **第一版 409 文案回显脏值**（`取到 {role!r}`），与同族三处的「不带脏值」以及本步自己写进
   `docs/api.md` 的那句自相矛盾。修法不是照抄同族：这一位点 `detail` **没有读者**（SSE 帧只带
   `(code, message)`，答案线程那条日志刻意只记类型名），所以「挪进 detail」在这里等于换一种静默，
   正解是两处都不带。`http-entry.md` 早先那条「挪进 detail 的另一半必须同时做」在这里兑现不了，
   已就地写明。
6. **「W2 那一发存活」为假**：本节初稿（以及 `rules/generation.md` 的同源句子）按更早那通量具输出写成
   「存活」，本次两通复跑都是**被杀**（击杀者是行窗口装满那一发）。已按现量改口，`rules/generation.md`
   就地更正。
7. **「真上游那两发变异各被杀」今天不可复现**：`/tmp/p8web/historygate_server_mutate.py` 今复跑回的是
   `被杀 / 1 error in 2.44s` 与 `1 error in 1.92s`。裸跑对照即露出真相——
   `server_gate.ServerNotReadyError: RUN_INTEGRATION=1 而 MYSQL_PASSWORD 为空白`。
   **那是收集期前置缺失，不是断言击杀**，而这个量具只看退出码，两种红在它眼里同形。
   ⇒ 早先那通「各被杀」的读数按**继承读数**对待，本轮销不掉也重取不了：
   缺 `MYSQL_PASSWORD`（`.env` 里那一格空白）与 `DASHSCOPE_API_KEY`（只在 `.env`，任何在场容器的
   `Config.Env` 都不含它）。按裁决「取不到就回来找用户，不猜、不用空值硬跑」。
   量具本身待补一条：尾行含 `error` 的判为「作废」而不是「被杀」。

### 5. 未验 / 在册

- **真 MySQL 一档未跑**：`recent_turns` 只在 SQLite 上跑过。规矩 11 那一族的两种坏法（SQLite 裸
  `LookupError` / 真 MySQL 静默折空串）在替身级**只证了一半**，而本步的窄读 + 自判正是为另一半写的。
  前置：一台升到 head 的库（主栈 `kb` 仍停 `0001_initial`；新建库要用户明说）。
- **真浏览器读数未取**：界面侧今天只动了两枚标签与枚举镜像，「上一轮真的被记住了」这句话目前只有
  替身级断言（开流那一刻的 messages 序列）与人眼未看到的后端。
- **「历史读必须排在 `next_ordinal` 之后」那句是机制推理，没有变异锚**：`chat.py` 的注释写「挪到取号
  之前不会在替身级变红，只会在真 MySQL 上撞 `uq_qa_message_session_ordinal`」——前半句由 20 发变异族
  里**没有这一发**撑着（是真的没做），后半句是 `rules/generation.md` 步 V 那条读数（READ COMMITTED 下
  不复现、一致读视图那条）的推论。**别读成「已证」**，收口要连真库档交错用例一起做。
- **`limit` 加宽后 R2 变真 bug**：承重点现在挂在 SQL 的 `limit HISTORY_MAX_TURNS * 2` 上而不是切片上；
  加宽或改由摘要通路攒轮次（L1 在册）那一天，`turns[-HISTORY_MAX_TURNS:]` 要连用例一起审。
- **off-by-one 的覆盖很窄**：见第 4 槽第 6 条——`before_ordinal` 目前只被「窗口满」那一发守着，
  不是被边界语义守着。L1（落库之后才触发摘要）会让它变成真 bug（模型把自己刚说的当上一轮历史，
  答案越答越像复读）。
- **按状态码判失败的网关数不到这一族**：这是本步写进 `docs/api.md` 的对外宣称，界面与网关侧零锚
  （我们自己的 `frontend/src/sse/` 读帧的 `code`，所以界面侧事实上是对的但没有断言钉）。
- **`docs/api.md` 端点小节的失败表不进文档门禁闸**：`tests/test_api_docs.py` 只解析两个全局错误码小节，
  所以「给问答端点补 `conflict`」既不红也不被检查，纯靠人核。
- **首字节延迟的影响未量**：把一条 `SELECT` 排进首帧之后是**为了**不进首字节，但没有 TTFB 对照读数
  （同一份问答、带与不带历史）。
- 前端产物 JS **gzip 338.55 kB** 超 app 页 300 kB 预算（用户级 web 规则），本轮未拆；未登记为缺陷，
  登记为在册。
- **`docs/progress.md` 那一列「行数级别」与现量对不上**：本格之前它写「三百级 → 四百级」，而
  `wc -l docs/progress/p8-round1.md` 现量 **1866**。未逐格追溯它是哪一格起不再更新的，
  按「不可归因」登记并已改成本次读数 + 判据。**这是一族自指计数**（登记它的文件与它数的文件不同，
  但同一次提交里两样都在动），处方只有一条：写下现量数字的同时写下判据命令，本列已照此改。

## 问答历史的两枚读端与两枚视图（2026-12-18，#13；用户四条问答页不满里的第 3 条）

立项句是用户报的「需要保存历史会话」。两条裁定定了形状：**可见范围 = 只读自己**（一律
`tenant_id + owner_id` 行级谓词，管理员也不给跨人读数）、**交付深度 = 后端读端 + 界面接上**。
跨层口径的 canonical 在 `.claude/rules/http-entry.md`「问答历史读端一族」与
`.claude/rules/web.md`（游标那一格、译名表那一格），本节只留读数与债。
状态句：**替身级已交付，真 MySQL 未真跑，真浏览器未看**。

### 1. 交付清单

后端（`qa_session` / `qa_message` 两表此前在 HTTP 面上零读端）：

- `services/qanswer/reads.py`（新建 362 行）：两枚窄读投影。归属谓词与写侧
  `records.py:load_qa_session` **逐字相等**；窄列 + `cast(..., String())`（规矩 11 那一档）；
  JSON 三列认不出交 `null` 而不是 `[]`；两枚游标各自自校验。
- `api/qa_sessions.py`（新建 176 行）：四条只在端点成立的口径（`owner_id` 不进查询串 / 不设角色闸 /
  四种读不到的事实并成同一句 404 而其中一支经 HTTP 不可达 / 成功码恒 200）。
- `services/qanswer/__init__.py` 出口 + 读端值对象；`records.py:touch_qa_session` 的 docstring
  **收窄**（排序键那句被否证，见第 4 槽第 1 条；列仍刷新）。
- `tests/test_api_qa_sessions.py`（新建 1224 行，**36 个 `def test_` / collect 50**——参数化把
  游标与归属那两族各演成多档，所以「发数」必须点名是哪一个，判据
  `uv run pytest tests/test_api_qa_sessions.py --collect-only -q --no-cov | grep -c '::'`）；
  `tests/factories.py` 补 seed 通路；
  `tests/test_api_docs.py::_CALLS` 两发 + `live` 夹具的 seed。
- `docs/api.md` 两个 `###` 小节 + 文首那句改口（26 → **28** 枚端点）。

界面（第五面之外的第七面，`features/qa/` 全新建）：

- `api/qaSessions.ts`（127 行）：两枚只读投影通路。`page_size` 常量吃后端默认同数，
  游标键名与后端逐字对应（`before_id` / `after_ordinal`），`next_after_ordinal` 的下界是 `ge=0`。
- `features/qa/useQaHistory.ts`（99 行，降序 `before_id`）与 `useQaMessages.ts`（132 行，
  升序 `after_ordinal` 且**序标键不是 id**）。两份刻意不共用，也不与 `useKbList` / `useDocList`
  共用——三族游标是三种坐标，合并的下场是方向静默反掉。
  `useQaMessages` 另有一枚**独立标记** `badRouteId`（地址栏那一段不是合法整数，压根没发请求），
  它不并进 `notFound`、也不自造一枚错误码填进 `error.code`：前者会把「地址不成立」说成
  「服务端回 404」，后者会让界面显示一枚后端永远不会发的码。
- `QaHistoryPage.vue`（171 行，七列）与 `QaSessionPage.vue`（278 行）。后者**不复用**
  `AnswerDoneBlock.vue`，正文按纯文本渲染——理由写在页面头注第 1 条（`DoneFrame` 的
  `citations` / `degraded_codes` / `model` 非空，而读侧这三格可以是 null；为了富文本抹掉可空性，
  等于用一条真事实换一次好看；开第二个 `v-html` 消费点是对那道安全闸的重新裁决）。
- `api/enums.ts` + `SESSION_CHANNELS`（**次序是声明序**，`robot` 插在中间不可摘，MySQL ENUM 存的是
  声明序）；`shared/labels.ts` + `CHANNEL_LABELS` / `MESSAGE_ROLE_LABELS` 两张译名表
  （脏值原样显示，`robot` 译成「机器人（已无入口）」）。
- `router.ts` 两条子路由（`qa-history` / `qa-session`）+ `AppShell.vue` 侧栏一枚
  （`delivered: true`）+ `MessageList.vue` 头注那句改口（第 4 槽第 8 条）。
- `dev/world.ts` 三处假值按现量改口（第 4 槽第 6 条）。

闸（三道升格 + 一道改判据形状）：

- `tests/test_frontend_contract.py`：`SessionChannel` 从 `NOT_CONSUMED_BY_UI` **升格进**
  `PYTHON_TRUTH`，原处留 dated 否证注。
- `tests/test_frontend_values_contract.py`：两张译名表登记进 `POOL_TRUTH`；
  `useQaMessages.ts` 进 `DISPATCH_TRUTH`（分派字面量按文件粒度）。
- `tests/test_frontend_markdown_gate.py`：`_code_text` 对 `.vue` 连 HTML 注释一起剥
  （14 → **15 发**，新增那发是剥除式自己的正负对照）。
- 同发把自指枚数常数 `== 14` 改成结构判定（见第 4 槽第 7 条）。

### 2. 判据与现量（每条都跑过）

- 后端 + 文档闸：`uv run pytest tests/test_api_qa_sessions.py tests/test_api_docs.py
  tests/test_qanswer_records.py -q` → **100 passed, 2 warnings**（warnings 三件事按规矩 24 记全：
  这条命令、不带 `--cov`、范围是三个文件）。
- 前端七族闸逐档（`--no-cov`）：contract **29** / dev_seam **9** / form_gate **3** /
  markdown_gate **15** / stub_contract **44** / stub_values **11** / values_contract **40**；
  合跑 `uv run pytest tests -q -k frontend` → **151 passed, 27 skipped, 6164 deselected**。
- `make frontend-build` **绿**（`vue-tsc --noEmit` 无错 + vite 出包，`✓ built in 3.60s`）。
  这一格在本步红了两次才绿：一次是 `.ts` 里用 `#` 当注释（两发同形，第一发修完仍红，
  靠 `grep -rn "^[[:space:]]*# " frontend/src/` 才定位到第二发），一次是模板里写
  `messages.loading` 不解包（`:loading` 收到 `Ref<boolean>` 而报 TS2322，**不是渲染出一个空框**）
  ——修法在页面里留下注释，`QaHistoryPage.vue` 同判。
- 接线（`rules/web.md` 判据 1）：`npx vite build --sourcemap` 后磁盘自有模块 **59** /
  产物自有 **53** / 缺席**恰好**六枚在册（`api/search.ts`、`dev/` 四枚、`env.d.ts`），
  qa 一族五枚（`api/qaSessions.ts` + `features/qa/` 四枚）**全部在图**。
  反向差集只余 `node_modules` 一族。抽 `sources` 时要按 `../src/` 前缀剥——
  第一版按 `startswith("../src/")` 剥得到恒 0 的假读数，现量 59/53 是第二版。
- 端点现量 **28** 枚 leaf `APIRoute`（判据 `tests/test_api_docs.py::_leaf_api_routes(create_app())`）。
  **平铺 `app.routes` 数出来是 0**——这一族要递归收，见第 4 槽第 9 条。
- `make lint` → All checks passed；`make type` → Success: no issues found in **202** source files。
  ruff 本步抓到 28 处（26 发 E501 全在中文散文行、1 发 SIM102、1 发 RUF022 `__all__` 未排序），
  逐条手改而不是 `--fix`（那一条只修得动 `__all__`）。

### 3. 基线读数（独占工作树）

`make test-cov` → **6315 passed / 0 failed / 27 skipped / 139 warnings / 98%
（TOTAL 15964 359）in 258.12s**。
独占性按**被测量的那一侧**证，不是按 `git status` 的逐字相同（原判据为什么不成立见第 4 槽第 13 条）：
本通跑前取了一次 `git status --short`（26 枚已改 + 5 枚未跟踪，逐条在场），跑后代码侧
`git diff --name-only HEAD | grep -E '\.(py|ts|vue)$'` 得 **19 枚**，与跑前那一列里的代码格**逐字相同**；
中途落盘的四次写入全是 markdown（`CLAUDE.md` 两次、`.claude/rules/web.md`、本节的第 4、5 槽），
既不在 `--cov=src/kb` 的行表上，也不在 collect 的用例集合上。**这是「中途没动代码」的清单级核对，
不是两次快照的机器差集**——下一通若要严格按新判据取，就在起测量前后各跑一次那条 grep 并存盘。
上一格（记忆 L0）基线是 **6256 / 0 / 27 / 139 / 98%
（TOTAL 15855 358）**，逐栏对上：**passed +59、statements +109、missing +1、skipped 与 warnings
一字不动**（本步没加模块级 skip——`test_api_qa_sessions.py` 只跑 SQLite；warnings 按规矩 24
只作登记不作证据，这一通与上一通同数纯属巧合）。

+59 全部点名归因（判据：`git worktree add /tmp/p8head HEAD` 后在**那一棵树**里
`pytest <file> --collect-only -q --no-cov | grep '::' | sed 's/.*:://' | sort`，
与本树同形输出做 `comm -13` 取新增 id；用完 `git worktree remove --force`，
主工作树全程未被触碰）：

| 新增用例 | 枚数 | 来源 |
|---|---|---|
| `tests/test_api_qa_sessions.py` | **+50** | 新文件，36 个 `def test_` 经参数化展开成 50 |
| `[SESSION_CHANNELS]` | +1 | 该枚从 `NOT_CONSUMED_BY_UI` 升进 `PYTHON_TRUTH` |
| `[CHANNEL_LABELS]`、`[MESSAGE_ROLE_LABELS]` | +2 | 两张新译名表登记进 `POOL_TRUTH` |
| `[qaSessionRow]` `[qaSessionListBody]` `[qaMessageRow]` `[qaMessageListBody]` `[ordinalPageMeta]` | +5 | 五枚替身构造器进键集对拍 |
| `test_the_html_comment_strip_keeps_real_sites_and_drops_prose` | +1 | markdown 闸的剥除式对照 |

50 + 1 + 2 + 5 + 1 = **59**，与 passed 差额逐字相等，无未归因余量。
missing 只 +1（109 句新 `src/` 语句里一句没断言打到）——本步的覆盖代价集中在 tests 侧而不是
未覆盖的产线上，98% 因此未动。**秒数不作回归证据**（规矩 24）。

### 4. 本步写下又被现量否证的句子

后端半（都已在原句就地改口，这里按族登记，免得只留下代码里的痕迹）：

1. **`records.py:touch_qa_session` 把 `last_message_at` 称作「历史会话列表的排序键」——否证。**
   它从写下到 2026-12-18 **没有读者**，所以没有反例；本步是第一次有人拿它当排序键，而读端现量
   `order_by(QaSession.id.desc())`。已收窄成「它是将来『活跃序』那一格的输入」，列仍刷新——
   停止刷新会让补做时的历史读数回不来。现存的后果如实写：一个很久以前开、今天还在用的会话
   会排在列表后面。
2. **「信封 `meta` 键全集是四枚」——否证。** 第五枚 `next_after_ordinal` 随这一族进来，
   `frontend/src/api/envelope.ts` 的 `Meta` 与 `rules/http-entry.md` 的同款句子同批顶掉。
3. **`docs/api.md` 那张表原先写「`created_at` 是本节的排序键」——否证。** 同第 1 条同源，
   改口后明写「两者只是同向相关（自增 id 与写入时刻一起走）」。
4. **404 那一族原先把「已关闭的会话」算成一种读不到的理由——否证。** `is_closed` 今天
   **零写者**把它改成 true，且读端谓词压根不判它，所以它不是一条 404 的来源；已删，
   并在 `api/qa_sessions.py` 口径三明写「已关闭的会话不走这一支」。同条另量到：四种事实里
   「跨租户」那一支**经 HTTP 不可达**（身份接缝先给 403），从端点打得到的只有三种。
5. **`rules/web.md` 那句「`next_*` 为 null 就是后面没有更多」——否证。** 契约是
   「空页 ⇒ null，非空页 ⇒ 本页末项，**末页也给数**」，所以 null 说的是「这一页一条都没有」。
   停不停只判 `has_more`；拿游标当停止条件的下场是恰好整页的末页白跑一发空请求。
6. **`NOT_CONSUMED_BY_UI` 里 `SessionChannel` 那行的理由句「界面不读 whoami 之外的会话明细」
   ——否证。** 已升格进 `PYTHON_TRUTH`（双向对拍），原处保留 dated 否证注而不是删掉：
   那张表的价值有一半在「为什么这一族不登记」。

界面半（本段现量）：

7. **替身演了三枚后端今天发不出的值——否证。** `dev/world.ts` 里 `role: 'refusal'`
   （`MessageRole` 只有 `user` / `assistant` 两值，拒答**不是**第三档 role，它落 assistant 行 +
   `refusal_reason`；界面按 `role === 'refusal'` 找中断永远找不到）、citation 的 `kind: 'section'`
   （`ChunkKind` 真成员是 `text/table/code/list/image_caption`）、以及 `section_path` 写成数组
   （`services/retrieval/citations.py` 里它是 **join 好的一根串** `str | None`）。
   三处同批改掉。纪律是「替身不许比后端宽松」；**而脏枚举的空串反过来要演**——
   那是真 MySQL 能给的（规矩 11），且演的是「原样显示」。
8. **`MessageList.vue` 头注那句「路由树上不存在读会话消息的端点，所以刷新即空是服务端现状」
   ——否证。** 本步正是把那一枚端点交出来，已改口并留 dated 否证；
   「刷新即空」的真实原因收窄成「这一列只装本轮，状态在内存里」。
9. **「平铺 `app.routes` 就能数出端点数」——否证（本段现量）。**
   `len([r for r in create_app().routes if isinstance(r, APIRoute)])` 量到 **0**，
   而 `tests/test_api_docs.py::_leaf_api_routes` 递归收出 **28**。写「端点总数」这类数之前
   要先确认判据是哪一个函数，否则 0 会被读成「路由没装上」。
10. **markdown 闸 `_code_text` 的 docstring 那句「模板注释里没有承重的字面量」——否证。**
    `QaSessionPage.vue` 的头注要说明「为什么这一页不复用富文本管线」，那就只能点名那枚属性，
    于是「数量恰好为一」那一发把一句解释数成了第二个 XSS 点（实测 `sites` 多出该文件而当场红）。
    方向要说清：那是**过扫**不是漏扫。修法是让 `_code_text` 对 `.vue` 剥 HTML 注释
    （Vue 3 编译期丢模板注释，注释里的属性结构上渲染不出来），**不是把注释改掉绕开闸**；
    代价一并登记（注释里留一段被禁 API 名不再被这一族抓到，那是死代码不是漏洞），
    并配一发正负对照——否则「原生写入 API 零在场」那一发会因过剥而**静默空转**。
11. **`test_the_probe_reads_what_it_claims_to_read` 里的 `== 14` 是自指枚数常数——本步改掉。**
    新登记两张译名表后它报 `16 == 14`，而它想钉的是「解析器真读到了内容」，不是「恰好十四张」。
    改成 `len(pools) == len(POOL_TRUTH) > 0` + 「每张表非空」的结构判定，并把
    「枚数写在这里就是一笔会自己变旧的债」写进那张表自己的注释。
13. **「跑前跑后 `git status --short` 逐字相同」——本步按这条取基线，结果它自己会假。**
    基线跑在中途，我改了 `docs/progress.md`（那份文件此前是 clean 的），于是路径集合多出一格，
    「逐字相同」当场不成立。但它与覆盖率读数的完整性**无关**：`--cov=src/kb` 只映射 `src/kb/**/*.py`
    的行表，collect 的用例集合只取决于 `tests/**.py`，而那一格是索引 markdown。
    所以判据要换形：**跑前后各取一次「改动面里的代码文件」并做差集**
    （`git diff --name-only HEAD | grep -E '\.(py|ts|vue)$'`），差集为空才算独占。
    规矩 24 那句「独占工作树」守的是「改动落在测量中途会把行表错位并伪造出一笔回归」，
    错位只可能来自被测量的文件本身——把「status 逐字相同」当成判据，会把一条无关的文档写入
    误读成测量被污染，而反过来「status 相同」也**不保证**行表没错位（同一份 `.py` 内容相同而
    mtime 变化时 coverage 不重读，那种情形这里挡不住）。已按新判据重述第 3 槽。
12. **`CLAUDE.md` 那句「知识库那两格要先有一台升到 head 的库」——本步复核时现量否证。**
    2026-12-17 写下，2026-12-18 复核：一次性隔离栈 `kbp8w-mysql`（映射 `13348`）的
    `kb.alembic_version` 回 `0007_auth_session`，与 `migrations/versions/` 里最大那一枚同名，
    也就是**前置早就齐了**，缺的是「没人跑那一通」而不是「没有库」。已就地改口成
    「真卡点是那一通没人跑，而主库 `kb` 仍停 `0001_initial`——新建库要用户明说」。
    判据 `docker exec kbp8w-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot -N -e
    "select version_num from kb.alembic_version"'`（只回版本行、不打印口令；
    本仓口令住在 `.env` 且对代理禁读，所以这条是**不需要抄凭据就能复核真库形状**的通路）。
    同一条否证顶掉了本册两处旧写法（步 A 那节的「前置：Docker Desktop 在跑 + 一台升到 head 的库」
    与「会话历史回灌」那节的「前置：一台升到 head 的库（主栈 `kb` 仍停 `0001_initial`）」）——
    那两句写下时成立（`kbp8w` 还没起），今天不成立，按追加式在本格登记而不回改原句。
    `README.md` 不受牵连：它只登记「仓内七枚迁移，head 是 `0007_auth_session`」，那是事实不是前置。

### 5. 未验 / 在册

- **真 MySQL 一档未跑**：两枚读端只在 SQLite 上跑过。**（2026-12-18 同日本条整格作废，见下一节
  「问答历史读端的真 MySQL 读数」：文件已写出并在 `kb_p7r3` 真跑通过 16 passed；下面「其一，本族
  没有 `*_mysql.py` 那一档文件」那句同批否证。保留原文是因为它下面那条「前置不齐已经不成立」的
  自我否证仍然只对当时的我成立。）** 规矩 11 那一族的两种坏法
  （SQLite 裸 `LookupError` / 真 MySQL 把 ENUM 脏值静默折成空串）在替身级**只证了一半**，
  而窄读 + `cast` + 界面「脏值原样显示」正是为另一半写的。**前置不齐那句已经不成立**
  （见第 4 槽第 12 条）：`kbp8w-mysql` 的 `kb` 库现量在 head。真正欠的是两件事——
  其一，本族**没有 `*_mysql.py` 那一档文件**（知识库有，问答历史没有），跑之前要先照
  `tests/test_knowledge_bases_mysql.py` 的形状写出来，含 `module_gate` 的 MySQL 前置与逐表清理；
  其二，主库 `kb`（`kb-mysql`）仍停 `0001_initial`，动它要用户点头，新建库更要用户明说。
- **真浏览器读数未取**：两枚页面在浏览器里**一眼都没看过**。侧栏入口、深链刷新
  （`/qa-history/12` 直接进）、`badRouteId` 那一支的话术、`loadMore` 的按钮态，全部只有
  替身级断言与源码结构证据。按 `rules/web.md` 的口径，`make frontend-build` 绿不构成通路存在的证据。
- **本步未跑变异族**：只有 markdown 闸那发正负对照是自带对照的。三族游标方向
  （`before_id` / `after_id` / `after_ordinal`）与「停不停只判 `has_more`」目前**没有变异锚**，
  写歪成反方向在替身级不红（替身按后端契约演，两边一起歪就互相印证）。
- **`has_more` 的翻页在真数据上未量**：替身世界的会话条数不足以逼出第二页，
  所以「恰好整页的末页会不会白跑一发」这一格只是契约推理。
- **历史并进问答页「接着这场问」未做**：后端 `POST /v1/chat/stream` 收 `session_id`，
  界面侧要问答页接受一个外部 `session_id` 才能兑现；`MessageList.vue` 的头注已把它写成在册未做项。
- **`qa_session.title` 的生成规则不在本步射程**：今天它是写路径落的第一问截断，
  列表页因此可能显示很长的标题（界面上按 `orDash` 原样出，不截断——截断是产品裁决定不是界面决定）。
- **`channel` 与 `is_closed` 两格在界面上恒定**：列仍然留着，因为它们是账面事实；
  但「机器人（已无入口）」这个译名会被读成「还有一个入口没接上」，属 B/C 组在册债的可见后果。
- 前端产物 JS gzip 仍超 app 页 300 kB 预算（上一格已登记，本格未拆也未量新增量）。

## 问答历史读端的真 MySQL 读数（2026-12-18，#13 的第二档）

承上一格第 5 槽欠的那一档：`GET /v1/qa-sessions` 两枚读端在替身级只有 SQLite 读数，而本族最要紧的
四条事实（ENUM 脏值的两种坏法、`cast` 在真 ENUM 上到底做了什么、外键级联是否真点火、读端是否取锁）
**SQLite 结构性给不出**。本步不新增一行产线代码，交付的是那一档读数 + 它否证的四处原话。

### 1. 交付清单

- **`tests/test_api_qa_sessions_mysql.py`（新）**：16 个 `def test_`，按七组读数排（R1 库形状 /
  R2 窄读认档 / R3 脏枚举两种坏法 / R4 JSON 列的居民 / R5 归属与级联 / R6 排序键 / R7 时间精度）。
  跑在主栈那台真 MySQL 8.4 的既有 scratch 库 `kb_p7r3`（现量 `alembic_version` = head
  `0007_auth_session`）。**不建库也不删库**：夹具只做 `alembic upgrade head`（已在 head 即空转），
  删除范围只有自己的两枚租户号。
- **`tests/test_api_qa_sessions.py`（替身级）三处**：两处 docstring 里那句「真 MySQL 上未验」换成
  指向库侧函数名的锚；`test_the_service_layer_rejects_a_nonsense_page_size_and_cursor` 补上消息侧
  那发 `page_size`（`reads.py` 的四句裸 `ValueError` 从此各有断言，见第 4 槽第 4 条）；
  顺带清掉 HEAD 遗留的四处 `ruff format` 偏离——判据 `git stash -- tests/test_api_qa_sessions.py`
  后复跑 `ruff format --check` 仍报同四处，故那是既有债不是本步引入。
- **`CLAUDE.md`**：「现状」里「真 MySQL 一档未跑」那格改成「**问答历史已跑，知识库未跑**」并给出
  现量判据；规矩 11 补一条同族事实（`column_default IS NULL` 不等于「这列没有默认值」）。
- **`.claude/rules/http-entry.md`**「问答历史读端一族」：状态句由「替身级已交付，真 MySQL 未真跑」
  升成「替身级 + 真 MySQL 两档已跑」，判定读那一格补库侧锚，并**新增一条跨模块事实**（ENUM 隐式默认）。
- **`.claude/rules/web.md` 第 9 格**：从「真 MySQL 静默折空串」一种坏法改成**两种部署两种脏值**
  （严格模式退 1265 写不进 / 非严格折成空串），并补隐式默认对界面语义的后果。
- **`frontend/src/features/qa/QaHistoryPage.vue` 头注**：第 3 条补库侧锚；第 4 条把「`channel` 恒
  `web`」的理由补成**两半**（写端零生产者 + 库自己也不拦省略列）。
- **`README.md` 四处当下即为假的活文档句子就地改口**（按步 AC 那条分界，假话句不等整轮闭环）：
  「P8 未开工」、「仓内**零前端产物**（三样都不在场）」及其判据命令、
  「`POST /v1/documents` 必填 `kb_id` 而**没有任何读端能给出**」、
  「先用 SQL 直插三行才跑得通」那一段。前三句由本轮步 A / 静态挂载 / 界面本体直接否证，
  第四句是上面那两句的操作性后果。旧句**保留原样并挂 dated 更新段**（那是 C'/D'/步 A 三个时点的
  读数形状），改口的落点另补在场判据。同批补齐三处缺失：能力表末行换成知识库读写 / 问答历史 /
  界面七面三行（状态词与「验到哪一层」分层写），代码结构树补 `frontend/` 一整块与四个 `api/` 模块、
  `services/` 两族，快速开始与常用命令表补 `make frontend-install` / `frontend-build` / `web-dev`
  三枚目标，技术栈表补前端一行。**新写的每条断言都先现量**：`vue` / `ant-design-vue` / `vite`
  四个版本号取 `frontend/package.json`，Makefile 三目标取 `grep`，`dist` 不入库取 `.gitignore`。
  两处口述在写的时候被自己的判据挡掉：`shared/` 那族我凭记忆列了一枚不存在的 `errorCodes`
  （`ls` 现量八枚里没有它），以及「`src/api/` 覆盖九族端点」这类计数句——按步 Z 的口径
  **散文不写端点总数**，最终换成名字清单而不是改成另一个数。

### 2. 判据与现量（每条都跑过）

跑法（口令走临时凭据文件，跑完 `rm -P` 抹掉；本文件不进 `make test`，缺前置时是 skip 不是 fail）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \
      MYSQL_PASSWORD=… MYSQL_DATABASE=kb_p7r3 \
      uv run pytest tests/test_api_qa_sessions_mysql.py -q --no-cov -rs

读数：**16 passed**（本机四通 7.78s / 5.97s / 5.67s / 5.96s——同一棵树同一条命令的秒数差近两秒，
按规矩 24 只作登记不作证据）。替身级同批复跑 **50 passed**（补的那发在既有函数体内，枚数不动）。

库侧现量（判据在 `CLAUDE.md`「现状」那一格，只回版本行、不打印口令）：服务端 **8.4.13**，
`kb_p7r3.alembic_version` = **`0007_auth_session`**（与 `migrations/versions/` 里最大那一枚同名即 head）。
那枚判据第一次跑写成了 `select table_name, version_num`，退 **1054 Unknown column** ——
`alembic_version` 只有 `version_num` 一列，这个错值得留在台账里因为它是**读表名前猜列名**的一发。

- **R1 索引集是穷举而不是抽样**：`qa_session` 四枚（`PRIMARY` / `ix_qa_session_tenant_id` /
  `ix_qa_session_owner_id` / `ix_qa_session_owner_last_message`，末枚列序 `(owner_id, last_message_at)`）、
  `qa_message` 四枚（`PRIMARY` / `ix_qa_message_tenant_id` / `ix_qa_message_session_id` /
  `uq_qa_message_session_ordinal`）；两表**没有** `fk_` 前缀的自动补索引（各被现成索引兜住）。
  `uq_qa_message_session_ordinal` 的列序是 `(session_id, ordinal)` 且**不含 `tenant_id`**——
  与 `uq_knowledge_base_tenant_slug = (tenant_id, slug)` 那一族相反。这条现量的用处是**反向的**：
  下次加列时别顺手把隔离键塞进去，那会让同一会话的序号在不同租户下各算一遍，而 `meta` / `done`
  帧承诺的「第几轮」只该有一套数。
- **R1 ENUM 成员与次序逐字落地**：`qa_session.channel` = `enum('web','robot','api')`、
  `qa_message.role` = `enum('user','assistant')`。这是 `rules/migrations.md`
  「ENUM 的取值序不在离线双流比对的射程内」那一族的**库侧第一枚**——离线比对只能证「模型与迁移等价」，
  证不了「库里此刻真是这三档三名三序」。`robot` 零生产者仍不能摘：摘掉会把 `api` 的序号从 2 挪成 1，
  已入库的行读出来就成了另一档。
- **R1 隐式默认（本步最硬的一条，否证两处文档）**：省掉 `channel` 后 `_attempt` 回 `None`（不报错）、
  行数 **+1**（规矩 12：不信「没报错」，回读判定），回读
  `select cast(channel as char), channel + 0` = **`('web', 1)`**；省 `role` 同形 = **`('user', 1)`**。
  而同两列的 `information_schema.columns.column_default` 现量是 **NULL**。对照组打在真靶上：
  同一张表省掉**非 ENUM** 的 NOT NULL 列才真撞 1364（`qa_session.tenant_id`、`qa_message.ordinal` 各一发，
  且省 `channel` 那两发是 +1 而不是「不变」）。
- **R2 `cast(..., String())` 在真 ENUM 上回成员名**，且同一行 `channel + 0` 回序号——两枚读数一起才把
  「认得出 `'web'`」归给 cast 而不是归给「列里本来就存着串」。SQLite 的 ENUM 就是 TEXT，`cast` 是恒等
  变换，替身级**结构性无从证伪**这一条。
- **R3 两种部署两种脏值**：严格模式下往 `role` 塞成员外的值退 **1265**（写不进）；
  摘掉 `STRICT_TRANS_TABLES` 后静默折成**空串**，现量 `("", 0)`——空串既不是 `user` 也不是 `assistant`，
  而 `MessageRole("")` 当场 `ValueError`。前提做成断言（`select @@session.sql_mode` 必须含
  `STRICT_TRANS_TABLES`），否则非严格部署上 1265 那一发会安静变绿，那才是真危险。
- **R4 JSON 列在生产上只有四种居民**：非 JSON 文本被库直接拒（**3140**）——所以替身级「往 JSON 列塞
  一句人话」那发演法**比生产宽**，生产上那一支压根进不去。落得下的四种（对象 / 标量 / JSON 字符串 /
  JSON `null`）读端一律交 `null`，而 `[]` 仍交空列表：口径四那条「`[]` 说的是确实一个都没有」的分界
  在真库上成立。
- **R5 归属四支在 InnoDB 上全是同一句 `NotFoundError`**；其中「`owner_id` 被抹平」那一支把
  `qa_session.owner_id` 的 **SET NULL 边第一次量实**（`rules/evaluation.md` 那张级联图点名的是
  `user_session` / `department_membership` 一族，本列不在其中），并顺手量出「行还在、只是任何人都
  读不到」——那是「只读自己」裁定的下半场。外键方向同步量：`owner_id` SET NULL / `qa_message.session_id` CASCADE。
- **R5 末发：读端不取锁，且带对照**。同一把行锁持有期间，两枚只读投影照读到数；
  对照那一发 `FOR UPDATE` 等满 **1205**。**没有对照的绿灯不等于不阻塞**——它可能只是锁压根没持有。
  规矩 15 在这里说明的是它**不够**（读端不需要）而不是它必要。
- **R6 排序键钉成断言**：库里刻意让**旧**会话的 `last_message_at` 更晚，读端仍按 `id DESC`。
  为什么可以只按 id——见下一格的两条精度读数。同时记下库里有 `ix_qa_session_owner_last_message`
  这枚为「活跃序」建的索引而读端**没用它**。
- **R7 同一张表两条通路两种时间精度**：绕过 ORM 的裸 INSERT，`created_at` / `updated_at` 的
  `microsecond()` 现量 **`(0, 0)`**（`server_default` 的默认表达式无 fsp 参数，这条事实此前只在
  `user_session` 上量过，本表第一次）；对照格**不靠 `utc_now` 恰好非零**——显式带微秒的值经 ORM 写入
  逐位回读，证的是「列有 6 位」。两格合起来给出「活跃序必须用『时间 + id』复合游标」的物理理由：
  同一秒落两行时时间列相等而 `id` 单调。
- **R7 附带一格是测试自身被量坏**：`precise == []` + 连带 `StopIteration`。根因是
  **REPEATABLE READ**——`NullPool` 下一枚 Session 一根物理连接，`read` 那根连接在取 `stamped` 时就建了
  一致读快照，而对照行是**另一根连接**提交的。本步把它从「修掉」改成**读数**：新增
  `assert stale == []` 钉住「同一连接上的后发一致读看不见后提交的行」，真正要证的那发换新会话。
  SQLite 没有跨语句一致读视图，**这一族替身级结构性出不来**。
- **R7 `after_ordinal` 上界那一支**：`reads.py` 那句「真 MySQL 的 `INT` 列上它匹配空集」此前无读数，
  本步量到（夹取的是游标比较值而不是谓词上界，越界不溢出、不报错、不回全量）。
- **工具链两格现量**（记在这里免得下一位重新踩）：
  ① `uv run pytest <单文件> --cov=kb.services.qanswer.reads` 会**中止收集**（numpy
  `ImportError: cannot load module more than once per process`，`1 error in 1.33s` 且退出码非 0）——
  按模块量覆盖只能走全库 `make test-cov`；
  ② 别把 SQLite 的 `is_null(x)` 抄进 `*_mysql.py`，MySQL 没这枚函数（退 **1305**），写 `col is null`；
  ③ `make type` 只跑 `mypy src`，本文件那 16 发**不在类型闸射程内**（全仓 tests 同此，不是本格新增）。
- **租户占用判据要排除本文件**，否则数到自己那两枚：
  `grep -rhn "^_\(OTHER_\)\?TENANT = " tests/*.py --exclude=test_api_qa_sessions_mysql.py`
  `| sed 's/.*= //' | sort -u` 现量回 `1`、990_001、990_101~990_105、990_107~990_115、991_001
  与一枚派生 `_TENANT + 1`。990_116 / 990_117 因此未占。

### 3. 基线读数（独占工作树，终树）

`make test-cov` → **6315 passed / 28 skipped / 139 warnings / 98%（TOTAL 15964 358）in 198.77s**
（退出码 0；`make lint` All checks passed、`make type` Success: no issues found in 202 source files、
`make frontend-build` 绿）。

独占性按**被测量的那一侧**证：跑前跑后各取一次
`git diff --name-only HEAD | grep -E '\.(py|ts|vue)$'`（2 枚：`QaHistoryPage.vue`、
`tests/test_api_qa_sessions.py`）与未跟踪清单（1 枚：`tests/test_api_qa_sessions_mysql.py`），
**两次逐字相同**（差集为空）。中途落盘的写入全是 markdown（`CLAUDE.md`、两份 `rules/`、本文件），
既不在 `--cov=src/kb` 的行表上也不在 collect 的用例集合上。

与上一格基线逐栏对上：**passed 一字不动（6315）、statements 一字不动（15964）、
missing 359 → 358、skipped 27 → 28**：

| 差额 | 归因 |
|---|---|
| skipped **+1** | `tests/test_api_qa_sessions_mysql.py` 的模块级 skip（默认档不跑真库），`-rs` 摘要里话术把前置写全：`集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）` |
| missing **−1** | `test_the_service_layer_rejects_a_nonsense_page_size_and_cursor` 补的那发打在 `reads.py` 消息侧那句 `page_size` 守卫上（四句裸 `ValueError` 里此前唯一没断言的那一句） |
| passed **+0** | 新增的是**既有函数体内的第三个 `pytest.raises` 块**，不是新用例 |

补那一发之后 `src/kb/services/qanswer/reads.py` 现量 **82 句 / 缺 0 / 100%**——上一格第 4 槽第 13 条
换掉的那条判据形状（「按模块名数缺行」在这里恰好可用，因为它走的是全库 `make test-cov` 的行表而不是
单文件 `--cov`，后者会中止收集，见第 2 槽末格）。
warnings 按规矩 24 只作登记不作证据，且**带三件事**：本通是 `make test-cov`（带 `--cov`）、全库范围；
与上一格同数（139）纯属同命令同范围下的巧合。**秒数不作回归证据**（上一格同规模 258.12s、本格 198.77s，
代码侧差集为空而秒数差 59s）。

### 4. 本步写下又被现量否证的句子

按「原句 → 现量 → 改口落点」写，五句全部**在原文就地改**，不留修订痕迹以外的空白。

1. **「`channel` / `role` 都是 NOT NULL 且库侧无默认——省列撞 1364，兜住它们的是 ORM 显式给值」**
   （写在 `tests/test_api_qa_sessions_mysql.py` 模块头，是动真跑之前对 `migrations/*.py` 的读法推论）。
   **否证**：省略两列都**不报错**，行数 +1，回读拿到 `('web', 1)` / `('user', 1)`；而
   `column_default` 确实是 NULL。所以那句推理错在把「元数据里没写 DEFAULT」当成「库不补值」——
   ENUM 是个例外，它有隐式默认（成员表第一个），严格模式也不拦。
   改口：模块头那一段重写；R1c 那发**整发换靶并改名**（`…_reject_a_bare_insert` →
   `test_an_omitted_not_null_enum_column_lands_on_its_first_member`），并把 1364 的对照组挪到
   **非 ENUM** 的 `tenant_id` / `ordinal` 上。连带改口落在 `CLAUDE.md` 规矩 11、
   `rules/http-entry.md`、`rules/web.md` 第 9 格、`QaHistoryPage.vue` 头注第 4 条。
2. **「真 MySQL 那一档欠的是同一组用户动作（起 Docker、写 `.env`、授权升库、跑 `make bootstrap`）」**
   （上一格第 5 槽与 `CLAUDE.md` 现状段的写法）。**否证**：本档跑通全程没有 `make bootstrap`、
   没有新建库、没有起进程，只需要一台已在 head 的库 + 一枚口令。改口写进 `rules/http-entry.md`
   状态句与 `CLAUDE.md`——**仍欠的是真浏览器与真进程栈，不是这一档**。
3. **「`tests/test_api_qa_sessions.py` 里三枚 `poison_*` helper 定义后零调用」**（本步诊断时的口述判断）。
   **否证**：三枚经 `getattr(api, f"poison_{poison}")` 在参数化用例
   `test_a_json_column_holding_an_object_reads_back_as_null` 里真被调用。
   现量判据：`grep -n "poison_" tests/test_api_qa_sessions.py`。错因是「按名字 grep 找调用点」看不见
   拼出来的名字——同一族形状与 `rules/evaluation.md` 那条「`department_membership` 走 Core 侧
   `insert()`，按 ORM 构造点 grep 看不见它」是同一件事的两种写法。
4. **「`reads.py` 两处 `page_size` 裸 `ValueError` 是全仓唯一未覆盖的产线守卫」**（本步口述）。
   **半真半假**：列表侧那处早有锚（`test_the_service_layer_rejects_a_nonsense_page_size_and_cursor`），
   消息侧那处**确实零断言**——本步补上。两枚是同形状的两份拷贝而不是共用 helper，所以
   「按名字数句子」数到两处、「按通路数断言」只有一处；那句「唯一未覆盖」既高估了缺口也低估了形状。
   同一发里另量到一条**顺序不对称**：消息侧的 `page_size` 判形排在 `_require_own_session` **之前**
   （`page_size=0` 配别人的会话 id 先到 `ValueError` 而不是 404），而游标那一发是「归属先于形状」。
   两者不是同一族，别互为锚。**那句「未覆盖」当时想拿单文件 coverage 证，被工具链现量挡住**
   （`--cov=<模块>` 中止收集），于是改按源码读；补完之后按行表反证成立——
   **statements 一字不动而 missing 359 → 358**（第 3 槽），所以「消息侧那一句此前没有断言」不是错觉而是
   一笔量得出的缺口。教训的形状是：**先跑通量具再断言缺口**，否则同一句话要说两遍、还先说错一遍。
5. **「占用判据现量回 990_001~990_115 与 991_001」**（写在本步自己的模块头，跑通之前）。
   **不准三处**：`990_106` 没有任何文件按字面占；`990_104` 只出现在 `_OTHER_TENANT` 那一侧而原句把两族
   混成一族；那条 grep 没排除本文件，数出 116/117 之后「故未占」是自指。改成带 `--exclude` 的
   精确形状（见第 2 槽末格）。

另有两句**不是本步写的**但被本步补上锚，登记在此免得读成「又新发现的假话」：
`records.py:touch_qa_session` 那句「历史会话列表的排序键」（上一格第 4 槽第 1 条，本步钉成
`test_the_session_list_orders_by_id_not_by_last_message_at`）；以及 `.claude/rules/web.md` 第 9 格
原先只有「折成空串」一种坏法（本步改成两种部署两枚读数）。

### 5. 未验 / 在册（别读成已验）

- **知识库那十发仍未跑**（`tests/test_knowledge_bases_mysql.py`，步 A 交的那格）。**前置与本档逐字相同**
  ——同一台库、同一枚口令、同一套 `RUN_INTEGRATION` 门控——所以欠的只是「没人跑」，不是「跑不了」。
  主库 `kb`（`kb-mysql`）仍停 `0001_initial`；**新建库要用户明说**，动主库也要。
- **`*_mysql.py` 这一档不进任何名单**：`tests/test_server_gate.py` 只按后缀 glob 钉
  「登记过的后缀真有文件」，不钉逐文件登记（那是 `*_server.py` 那一族才有 `EXPECTED_SERVER_MODULES`）。
  后果是本文件被人删光而文档留着「真 MySQL 已跑」时**没有任何闸会红**。属观测/门禁面在册债，本轮不补。
- **生产部署的 `sql_mode` 未验**：本档量的是**主栈那台**的 `@@session.sql_mode`（含
  `STRICT_TRANS_TABLES`）。目标机上 MySQL 怎么配是运维事实，不是本仓能自证的；换部署侧口径时
  R3 / R5 三处结论一起失效（`rules/migrations.md` 的既有口径）。
- **REPEATABLE READ 只证了测试自身那一格**：`reads.py` 一次请求内确实只发一发 SELECT，
  但「同一请求里两次读会不会读到不同快照」本档**没量**——它现在是候选形状而不是已排除项。
  真进程栈（#11）那档起之后，这一族要在同一根连接上复量。
- **真浏览器 / 真进程栈两档仍欠**（#11）：两枚页面在浏览器里一眼没看过；`make frontend-build` 绿
  不构成通路存在的证据（`rules/web.md` 第一节）。
- **`docs/QA.md` 那 12 条问答用例（用户 2026-12-18 自行提交，commit `c7d3063`）零落点**：
  既没进 `src/kb/evaluation/corpus.py`，也没有对应的金标行或 `expected_docs` 字段——
  `evaluation` 的语料今天仍是 31 行那一份窄语料。它是评测页面那一格的输入，**不是本格的产出**，
  登记在此免得活文档里出现一张没有消费方的表。
- 前端产物 JS gzip **341.38 kB**（本步现量，`make frontend-build`），仍超 app 页 300 kB 预算；
  本格未拆也未量新增量（只改注释，构建产物字节数与上一格同一形状）。

## 知识库建档那十发的真 MySQL 读数（2026-12-19，#21）

承「知识库替身级 HTTP 面与 savepoint 边界的读数」第 5 槽欠的那一档，原话是「真 MySQL 那十发未跑」。
本步零 `src/` 改动：交付的是那一档读数，外加它否证的八处原话（第 4 槽）和一处**把在册结论翻成
产品发现**的格子（R9）。SQLite 结构性给不出这十族的读数——ENUM 落库存什么、collation 怎么折、
`RELEASE SAVEPOINT` 到底提没提交、读视图冻在哪一刻。
状态句：**替身级 + 真 MySQL 两档已跑，不经 HTTP**（真库那一档直调服务层与 ORM）；
真进程与真浏览器仍欠（#11）。

### 1. 交付清单

- **`tests/test_knowledge_bases_mysql.py`（改，969 → 1098 行；`def test_` 10 发，`+213 −81`）**：
  第一版是 R1–R9 九族，现量后长成 R1–R10 十族。新增/补实的是四块：
  **R10**（建档第一句的角色闸 `require_knowledge_base_admin`，此前只在替身级演过）、
  **R9 的两档暖法对照**（第一版只有一种暖法，而它恰好是建不出读视图的那一种）、
  **R6 的重放格**（同一发 PUT 再交一次 ⇒ `unchanged`，判据是三格逐个比而不是 rowcount）、
  **R8 的空库对照**（RESTRICT 只在有子行时咬，删空库是**成功**的）。
  模块 docstring 十条与正文逐条对齐（此前 R9 / R10 两句与实测不一致，且缺一枚 R10 的小节分隔头）。
- **`CLAUDE.md` 四处**（判据 `git diff --stat CLAUDE.md`）：「现状」首格从「问答历史已跑，知识库未跑」
  改成「两格已跑，`*_server.py` 那档另说」并点名两份测试与两节台账名，那句「真卡点是那一通没人跑」
  从此只对 `*_server.py` 成立；「现状」那句 parenthetical（只有问答历史有真库读数）改成两族；
  **规矩 15** 补一条同族库侧事实（读视图冻在第一句**触表**一致读上、重复键检查不看快照、
  写侧补偿路径的代价是 500 而不是 409/200）；「容器在册」那句「落后 head 四枚迁移」换掉（见第 4 槽末尾）。
- **`.claude/rules/ingest.md`「闸门次序」那条 dated 收窄**：原句「一致读视图在事务第一句
  **普通读**时建立」里的「普通读」被现量窄了一档——必须触表。排序结论不受影响，
  所以走 dated 注而不是重写。
- **`docs/api.md`「建档」那一节的闸门散文补一条 dated 收窄**：原句把「复核一条都没读到 ⇒ 原样上抛换
  500」只挂在「没预料到的约束（外键、schema 漂了）」上——现量说那一支还有第二条通路（视图冻结 +
  对手已提交），所以那句话要连着新事实读。
- **`README.md` 能力表那一行**：知识库读写四枚的状态词从「已交付」升「已真跑」，
  并把「那一档真库未跑」那句假话换成分层描述（替身级 + 真 MySQL 8.4 十发，不经 HTTP）。
- **`docs/progress.md` 索引行**：追加本格的 dated 段，并把上一格那句未验项「知识库那十发仍未跑」
  就地销账；行数级别换成新读数 + 判据。
- **`.claude/rules/environment.md`「运维账」那一格**：一句从 P6 起就静默变旧的计数句就地换掉
  （见下面第 4 槽末尾那条）。

### 2. 判据与现量（每条都跑过）

跑法（口令取法见 `.claude/rules/environment.md`；**不建库也不删库**，夹具只做 `alembic upgrade head`，
已在 head 即空转；删除范围只有自己的 `_TENANT = 990_114`）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=kb_p7r3 \
      uv run pytest tests/test_knowledge_bases_mysql.py -q --no-cov -rs

读数：**10 passed in 2.34s**（本机两通 2.28s / 2.34s，按规矩 24 秒数不作证据）。发数判据
`grep -c '^def test_' tests/test_knowledge_bases_mysql.py` → 10。

库侧现量：服务端 **8.4.13**；`kb_p7r3.alembic_version` = **`0007_auth_session`**（= head）；
schema 默认 collation **`utf8mb4_0900_ai_ci`**；`@@sql_mode` **含 `STRICT_TRANS_TABLES`**——
R6 与 R10 那两发的 1265 那一支正是它给的。

两条负对照（同一条命令换前置）：

| 档 | 读数 |
|---|---|
| 不带 `RUN_INTEGRATION` | `1 skipped`，理由把那两样前置写全（`tests/test_knowledge_bases_mysql.py` 的模块级 skip） |
| `MYSQL_PORT=1`（配了但连不上） | **10 errors 而非 skip**——门控只判「配了没有」，不判「连上没有」 |

**判据本身跑错的一发（本册第二次同族，所以升成通用一句）**：我第一版把库级 collation 写成
`select table_schema, column_name, table_collation from information_schema.schemata`，退
**1054 Unknown column**——库的 collation 住在 `schemata.default_collation_name`，而
`table_collation` 是 `tables` 的列。上一格「问答历史读端的真 MySQL 读数」第 2 槽记的是
`alembic_version` 上猜列名那一发，**两个时点两次同族**，处方统一成一句：
**读 `information_schema` 之前先 `show columns`，不许按表名猜列名。**

逐族读数（每族右边写「为什么替身级出不来」）：

- **R1 库形状**：`information_schema` 现量的索引集合按名字钉死（`PRIMARY`、
  `uq_knowledge_base_tenant_slug`、`ix_knowledge_base_tenant_id`、`ix_knowledge_base_owner_id`、
  `fk_knowledge_base_created_by_user`、`fk_knowledge_base_profile_id_model_profile`；
  判据是那一发的集合等值断言，不是枚数），
  唯一键列序是 `(tenant_id, slug)`（规矩 14 的键作用域第一次被**库侧**确认），
  `sub_part` 逐列为空（`slug` 没被截成前缀索引，「唯一」是全列唯一），
  `name` / `slug` / `description` 三列 collation 均 `utf8mb4_0900_ai_ci`，
  `status` = `enum('active','archived')` 且 `column_default` 现量 `NULL`（**不等于「这列没有默认值」**，
  见第 4 槽第 1 条），`document.kb_id` 那条外键 `DELETE_RULE` = `RESTRICT`。
  外键**不必然带来一枚新索引**：InnoDB 只为没有现成索引的外键列自动建支撑件（这里 `created_by`
  与 `profile_id` 各一枚），已声明 `index=True` 的 `owner_id` 直接复用 `ix_knowledge_base_owner_id`
  ——所以「表上有没有覆盖那一列的索引」不能按外键条数推。
  *替身级出不来：SQLite 那侧 `status` 是带 CHECK 的 VARCHAR，压根没有 ENUM 语义。*
- **R2 折叠大小写**：库存 `HR` 再按 `hr` 建档 ⇒ **预检命中走 `already`**，回执 slug 回的是
  **库里那一行的 `HR`** 而不是请求串；`where slug='hr'` 只回一行。异名同键 ⇒ 409 `slug_taken`。
  而请求侧直接交 `slug="HR"` 是 **422**（`checked_kb_slug` 那句「必须是小写」），不是 409。
  *SQLite 上同一发走「预检落空 → 插出第二行」——「替身级两行、生产一行」那一族的正面读数。*
- **R3 NO PAD**：`'hr'` 与 `'hr '` 是**两个键值、两行并存**（唯一键挡不住它们），
  而 `where slug='hr'` 只回**不带**空格那一行——先落库的 `'hr '` 那一行对 slug 等值读**永久隐身**
  （HTTP 面的列表按数值 id 读得到它，重放判定看不见它；下场是「界面上两个同名库，只有一个能被标识找到」）。
  `slug="hr "` 配名「  差旅手册  」⇒ 409 `slug_taken`（不是 `already`）：机制是 `checked_kb_slug`
  先 `strip()` 掉尾空格，于是那一发撞上的是**精确匹配**的 `plain` 行而非库里真存着 `'hr '` 的那一行，
  而两行的库名不同 ⇒ `slug_taken`。**`already` 只由同名产生**，`strip()` 修的是输入形状，
  它不会把两个不同的库名折成同一个。
  `derive_kb_slug("hr ") == derive_kb_slug("hr") == "hr"`。
  这一发把 `checked_kb_name` / `checked_kb_slug` 里那句 `strip()` 从「整洁」改成**承重**：
  不 strip 就造出一行谁也按 slug 改不了的库。*（`user.username` 上先量过，见 `tests/test_auth_mysql.py`；
`slug` 这一列是第一次。）*
- **R4 重音折叠与派生**：`derive_kb_slug("Café 手册") == "cafe"`、`derive_kb_slug("café") == "cafe"`
  —— NFKD 剥组合记号那条理由句「`utf8mb4_0900_ai_ci` 恰好也折叠重音」第一次在 `knowledge_base` 上量到。
  库存 `café` + 只交名字 ⇒ `already`，回执 slug 是库里的 `café`。两枚中文 fallback 字面值钉死：
  `kb-4cc054617598`（「报销 制度」）/ `kb-c93323bf7c22`（「差旅手册」）。
- **R5 savepoint**：savepoint 内插入 + 外层 rollback ⇒ 真 MySQL 上**零行**（`RELEASE SAVEPOINT` 不是提交）；
  把 `read_kb_row` stub 成 `None` ⇒ 409 `kb_write_not_applied` **且那一行也不在库里**。
  同一形状在 pysqlite 上是提交（台账「知识库替身级 HTTP 面与 savepoint 边界的读数」现量），
  所以 `writes.py` 那处修法修的是**两引擎同形**，不是「生产出过假回执」。
- **R6 归档落进真 ENUM + 脏值两种坏法**：`update_knowledge_base(status="archived")` 之后
  `cast(status as char)` 逐字回 `archived`；同一发 PUT 重交 ⇒ `unchanged`。
  成员外的值（哨兵串 `vanished`）在严格模式下 **1265**，且被拒的写入**没动那一列**；
  摘掉 `STRICT_TRANS_TABLES` 后同一句**静默折成空串**，`_require_writable_kb` 因此走进
  `unrecognized_status` 那一支（fail-closed，不是放行）。
  附带一条通路事实：`NullPool` 下会话变量活不过提交，所以判据只能建在「值已落库」而不是
  「我的会话还松着」。*这一列是脏枚举那族的**第三枚**（`ingest_job.status` / `user.role` / 本列）。*
- **R7 归档挡上传排在碰存储之前**：归档库的 `accept_upload` ⇒ 409 且 `detail.status == "archived"`、
  **不含 `reason` 键**——这条区分证的是「真 ENUM 上那条 CAST 回的是成员名而不是序号」，
  回序号会一路走成 R6 那一支，对外同一枚 409 而 reason 不同。
  对象存储 recorder 的 `touched` **为空**（一个字节都没写进桶里，不留「库里没文档而桶里有原件」的孤儿），
  active 对照那一支走到 `put_object` 才炸；rollback 后 `document` 行数 **0**。
- **R8 归档不是删除**：库里挂着文档时 `delete from knowledge_base` 撞 **1451**（物理约束比应用层
  判据更早说话）；删**空**库是**成功**的。合起来是本格最有运营含义的一句：
  「将来顺手加一枚 DELETE」的下场是**对空库悄悄生效、对有库报错**，两种坏法在界面上长成同一句话。
- **R9 旧读视图下的撞键复核（本步唯一一发把在册结论翻成产品发现的格子）**：
  `except IntegrityError` 之后那次 `_read_slug_occupant` 是普通读，而读视图冻在本事务
  **第一句触表一致读**上。两档暖法各留一发，同一份世界、同一个对手会话在既定时刻提交：

  | 进建档之前的暖法 | 结局 | 复核看得见对手行 | 本会话自己的行 |
  |---|---|---|---|
  | `select 1`（不触表） | `already` | 是（`same_id` 为真） | 1 行 |
  | 一发零命中的 `select id from knowledge_base …`（触表） | 裸 `IntegrityError: 1062` 越出服务层 | 否 | **0 行** |

  第二档就是产品发现：**视图冻结后撞键复核结构上是瞎的**，那一支在真并发下对外是 **500**
  （`core/errors.py` 只映射 `AppError`，1062 不在其中）。改不改属独立一格，本步只登记。
  这是规矩 15 那句「锁挡得住别人同时改，挡不住别人已经改完」在**写侧补偿路径**上的形状。
- **R10 角色闸**：`require_knowledge_base_admin` 读窄列 + `cast(..., String())`，把 `user.role`
  涂成成员外（非严格那一档）之后三种 `reason` 仍分得开——`cast` 在真 ENUM 上没有把脏值洗成合法档。

### 3. 基线读数（`make test-cov`，终树，独占）

    uv run pytest --cov=src/kb --cov-report=term-missing -q

**6315 passed / 28 skipped / 139 warnings；`TOTAL 15964 358 98%`；167.36s**。
warnings 三件事按规矩 24 齐备：命令 = `make test-cov`（**带** `--cov`）、范围 = 全库、
哨兵 = `-rs` 摘要里本模块那一行点名 `tests/test_knowledge_bases_mysql.py`（默认档它只贡献 1 个 skip）。
与上一格（问答历史那档）的基线**逐字相同**（6315 / 28 / 139 / 15964 358 98%）——本步没动 `src/`，
只在默认 skip 的测试模块与七份 markdown 里落字，coverage 行表因此不错位；
秒数从 198.77s 变 167.36s 按规矩 24 既不作回归证据、也不作加速证据。

**独占性是取了两通才拿到的，过程如实登记**。第一通跑在文档改动尚未落完时：跑前 `git status
--porcelain` 只有测试模块那一枚，跑完多出三通 md，读数同上 in 171.17s。它与终树那一通逐字相同，
但**「两通一样」不构成对「基线数那一通要独占工作树」的豁免**——那一通只能解释「md 不可能让行表错位」，
不能证明树干净。登记的是第二通：开跑前七份 md 已就位（只有本槽的措辞是跑后补的，散文不进行表），
跑前跑后 `git status --porcelain` 逐字一致（判据 `diff /tmp/快照 <(git status --porcelain)` → 空输出）。
处方因此不是「改 md 不算动树」，而是**把文档改动排在取数之前**。
下一格若要拿 6315 当对照，请按上面那条命令在自己那一通重取，不要复用本格的数。
另记一条容易读错的形状：`-rs` 摘要只有 **27 行**而汇总是 **28 skipped**——其中一行的方括号乘数是
`[2]`。数 skip 要连乘数一起看（判据 `grep -o 'SKIPPED \[[0-9]*\]' | sort | uniq -c`）。

### 4. 本步写下又被现量否证的句子

八条，按「写它的那一刻有多合理」排序，不按发现顺序：

1. **R1「省掉 `status` 的裸 INSERT 撞 1364」**——没撞。NOT NULL 的 ENUM 即便没有 DEFAULT 子句也有
   **隐式默认 = 成员表第一个**，那一发直接落成 `active` 且**零 warning**；撞 1364 的是同表里
   被省掉的 varchar 列 `slug`。与 `qa_message.role` 那一格是同一条库侧事实（`rules/http-entry.md`
   「问答历史读端一族」末节）。兜住建档的仍然只有 `writes._insert_kb_row` 里那句显式给值，
   但要说白：**库不拦这一格**。
2. **R9「读视图冻在事务第一句一致读上」→ 必须触表**。`select 1` 建不出读视图，所以第一版那句
   在本发**恰好**是错的：暖法选了 `select 1`，视图没冻住，撞键复核看得见对手行，于是 R9 在
   「该证瞎的那一格」上拿到了反的读数。同一条否证打在 `.claude/rules/ingest.md`「闸门次序」那句
   「第一句**普通读**」上（已 dated 收窄）。
3. **R9「这一发最可能红」押错了对象**。押的是并发交错本身，红的是暖法选择。教训通用：
   造「旧快照」这类现场时，**要让哪条读变瞎**必须先单独证一次，不能靠顺带。
4. **R2「预检那一档与撞键那一档分得开」写得像两档都会跑到**。真库上折叠让预检**代替**了库报错，
   1062 那一族在 R2 根本不出现——它只在 R9（视图冻结）时才露面。两句话的射程不同，得说清。
5. **R3 那句「尾部空格那一发落回 `already`」**——方向反了：`'hr '` 与 `'hr'` 是两个键值并存，
   实际落 `slug_taken`；落回 `already` 的是 R2 的折叠大小写那一族。
6. **R4 的占位断言 `== "kb-" + __import__("hashlib")`** 是写的时候省事，`TypeError` 当场抓住
   （`can only concatenate str (not "module") to str`）。两枚中文 fallback 字面值现已钉死，
   按规矩 17 那一族处理：重抄的是**现量值**，因为这两串是算法输出而不是人定的口径。
7. **R5「409 之后那个会话仍可建档」断在了 monkeypatch 窗口里**，拿到的是被 stub 成 `None` 的
   `read_kb_row`（所以是 `kb_write_not_applied`）。把那一发挪出窗口（slug `after-409`）之后
   才是原句的本意：`created`，且回滚对新会话不可见。
8. **R10「把 `user.role` 涂脏即得空串」**——默认那台库是严格模式，写侧当场 **1265**；
   改成非严格涂脏才拿到空串，并把 1265 本身钉成对照。第一版的失败行直接指向
   `Data truncated for column 'role'`，那是本格最干净的一次红话。

**另：本步顺手抓到的一处静默变旧（不是本步写下的句子，所以不进上面八条）**。取库侧现量时顺手读
`migrations/versions/` 的枚数，发现 `CLAUDE.md`「容器在册」与 `.claude/rules/environment.md`「运维账」
各写着「主栈 `kb` 库落后 head **四枚**迁移」，而差的是**六枚**（`0001_initial` → head
`0007_auth_session`，判据 `ls migrations/versions/*.py | wc -l` → 7）。那句在 P6 那格写下时是对的
（当时 head 是 `0005`），此后每加一枚迁移它就静默旧一格，且没有任何闸读它——
`tests/test_api_docs.py` 那族文档门禁管的是路由树与错误码，不管散文里的算术。
处方按本册既有口径统一成一句：**差距只写版本号 + 判据，不写「落后 N 枚」**。
同族的另一枚先例是本格第 2 槽那句「按表名猜列名」——**两格内两次**，所以也升成了通用一句。

### 5. 未验 / 在册（别读成已验）

- **R9 的两种处置都没做**：复核改成 `FOR UPDATE` + `populate_existing`，或把那一支换成读提交档。
  本步只登记结局，不判「该改」——改法要连「预检与复核谁承重」一起重看，那是独立一格。
- **「对外是 500」是推理而不是读数**：本档十发全部直调服务层与 ORM，没有一发经 `TestClient`，
  所以没有量到过 HTTP 状态码。那句靠的是 `core/errors.py` 只映射 `AppError` 这条既有事实。
- **两档是串行制造的旧视图，不是真并发交错**：对手会话在既定时刻提交。死锁整族仍只写判据未量
  交错（F 组），**别读成「并发已排除」**。
- **主库 `kb`（`kb-mysql`）仍停 `0001_initial`**，落后 head；升它或新建库都是用户动作。
  一次性隔离栈 `kbp8w-mysql`（映射 `13348`）的 `kb` 现量已在 head，但本档**没指它**——
  两档同一份判据、两个连接串，换库复跑尚未做过。
- **生产 `sql_mode` 未验**：R6 / R10 的两档坏法是在测试库的会话上 `set session` 造出来的，
  不是从任何部署配置读到的；`core/config.py` 里也没有 `sql_mode` 通路。换部署侧口径时这两族结论
  一起失效（`rules/migrations.md` 的既有口径）。
- **`*_mysql.py` 不进任何名单**：本仓没有 CI，删光这一族不会让 `make test` 变红。规矩 24 那句
  「skip 是静默的」在这一族上双重成立——既默认 skip，又没人跑。
- **本档射程只有 `knowledge_base` 与其外键两端**：`document` / `chunk` 那一族的真库形状不在这里，
  文档侧的库侧读数仍住在 P6 各格与 `tests/test_documents_flow_server.py`。

## 界面里的编号换成人话（2026-12-19，#22）

用户对着一张截图说「不要是数字，应该映射为文字」。本步零 `src/`、零迁移、零新端点、
**零新请求**（授权面那族富化吃的是本来就在发的两发名册读），落在四处显示 + 两处产地 +
一条被推翻的旧裁定 + 一枚恒真的既有判断。射程判据是一句问话：**这一格有没有一个名字换得出来**——
有而没换就是本步的债，没有（地址、指纹、排障码）就留着并明写它是编号。
状态句：**替身级 + `vue-tsc` 级，真浏览器一眼未看**（#11 照旧在册）。

### 1. 交付清单

- **新增 `frontend/src/features/kb/kbName.ts`（103 行）——「库怎么写」的唯一产地**。三条 id→名
  消费方（历史列表那一列、文档列表那一列、文档详情那一格）加两枚下拉（文档面过滤、上传对话框），
  五条消费点共用一份串；**知识库列表页排除在外**（那里的行本身就是名单，没有可换算的余地）。
  四条口径写进模块头，第四条是本批补的：**「还在路上」不许说成「没读出来」**——两读并发时表格
  常比名单先到，那一刻写失败断言等于替用户宣告一次还没发生的故障，于是 `pending` 且未 `loaded`
  只写 `库 7`（是编号但没撒谎，随后会被真名字顶掉）。
- **新增 `frontend/src/features/documents/aclSubject.ts`（113 行）——「主体怎么写」**。
  它推翻 `rules/web.md` 第 8 格那句「既有行不做姓名富化」（裁定人：用户；理由：屏上的 `user:3`
  不是人话），原裁定**成立的那一半**（换不出名字不许画成空白）改由**两行形状**兜：
  上面是人话名，下面是 `user:3` 原样留作账面坐标——富化只增加信息，从不替换掉账面串。
  五档不合并（规矩 10）：认得出 / 名册没读出来 / 名册还在读 / 不在第一页 / 名册里没有这个人，
  另加 `label`（**没有名册读端**，直说没有通路）与认不出的档（原样交出处置串，折进「用户」
  就是把一次脏值说成一档正常主体）。
- **四格改口**：
  - `features/qa/QaHistoryPage.vue`「选用的知识库」：`kb_ids.join('、')` → `kbNamesText`，
    列宽 160 → 220；两读并发（会话不等名单、名单不等会话，串行只是把首屏拉成两个往返）；
    另加两条 alert（名单没读出来 / 名单还没读满），各带回读入口；头注补第 5 条。
    **那一列的降级不承担会话读取失败的话**——两次独立请求，两条 alert 分开渲染。
  - `features/documents/DocListPage.vue`：新增 `kb_id` 的 `bodyCell` 分支；下拉与列共用同一份名单
    同一份窗口，所以截断边界是同一条；换算输入做成 `kbSource` 一枚 computed（不在每行渲染时
    新拼对象字面量）；「刷新」从只刷文档改成两读并刷；头注两条。
  - `features/documents/DocDetailPage.vue`：`kbName` 带上 `pending`；降级注收窄（见第 4 槽第 2 条）；
    头注第 4 条写清「名字来自第二次请求」。
  - `features/documents/AclPanel.vue`：主体列改两行；富化放在**数据侧**（`grantRows` computed），
    表格只管渲染；`grantRowOf()` 删掉（收窄后无消费者，原地留一句「不是漏做」）。
- **`features/documents/useAclSubjects.ts`**：补逐族失败位 `usersFailed` / `departmentsFailed`
  与两张 id 表 `usersById` / `departmentsById`。**键是字符串不是数字**——`principal_ref` 在契约上
  就是裸数字串，先 `Number()` 会把「库里写着 abc」演成「写着 NaN」，而富化失败的原因本身
  就是要给出去的信息。补这两枚的理由：`loaded` 对「读失败」与「读到空表」同形，拿它判降级档
  会把一次运维故障说成「这个人不存在」。
- **`features/documents/UploadDialog.vue`**：库名下拉改走 `kbRowLabel`。此前它自写
  `status === 'archived' ? …（已归档） : …`，判的是「等于归档」而不是「∉ 放行集」
  （`rules/web.md` 第 9 格）——于是脏值演成一个正常启用的库；头注补第 6 条点名归属。
- **文档四处**：`rules/web.md` 第 8 格重写（登记推翻 + 五档 + 两份产地不共用的理由）、
  **新增一节「模板吃到的可能是 ref 对象，而不是布尔值」**、判据 2 那句常数 `23 / 23`
  降级成「只作当次现量」并换新读数；`CLAUDE.md` 索引行补这一节；本节；`docs/progress.md` 索引行。
- **判据 4（一件事的三处）本步不涨**：零新路由、零新页面，`router.ts` 与 `AppShell.vue`
  的 `delivered` 一字未动——现量 `git diff --name-only` 里没有这两份文件。

### 2. 判据与现量（每条都跑过）

- **`make frontend-build` 退 0**（`vue-tsc --noEmit -p tsconfig.app.json && vite build`），
  登记的是**终树那一通**：**3274 modules**，`index-3z6C9lLp.js 1,065.69 kB │ gzip 342.60 kB`，
  `index-vmCLMBB9.css 11.97 kB │ gzip 2.48 kB`，built 10.01s。
  同一批还有两通：3273 modules / 1,064.03 kB / 另一枚哈希，以及 3274 / 1,065.66 kB / 又另一枚。
  **chunk 名、字节数、秒数三样都不是常数**（内容哈希随正文走，两通差 1.6 kB 只因中间改了一句注释；
  三通的 gzip 都是 342.60 kB 而 raw 字节在动），按规矩 24 只作现量、不作对照。
- **判据 1（`npx vite build --sourcemap` + 双向差集）**：产物自有 **55** / 磁盘自有 **61**；
  在盘不在产物恰好六枚 = `api/search.ts`（在册零消费方）+ `dev/` 四枚（刻意被摇掉）+
  `env.d.ts`（结构上不可能进图）；在产物不在盘（幽灵）**空集**。两份新模块**都在产物里**，
  即四格改动真进了构建图。
- **七道前端闸 151 passed**（同批三通 6.84s / 7.11s / 4.42s，计数守恒，秒数不作证据）。
- **判据 2：24 / 24**，双向差集皆空（登记名与在用名各 24）。
- **ref 脱壳的形状复扫 0 命中**——判据本体写在 `rules/web.md` 那一节，两次收窄的理由见下面第 4 槽。
- **射程复核（扫全仓 `{{` 里的 `_id`）逐处判定**。除本批四格，其余裸编号共七族，**全部判「不做」**：

  | 屏上位置 | 它是什么 | 为什么不算债 |
  |---|---|---|
  | `KbListPage.vue` 画像 `profile_id` | 编号或「未绑定（服务端今天没有写这一格的通路）」 | **无可换算的读端**，编不出名字 |
  | `CitationList.vue` `文档 7 · 版本 12` | 引用条目的坐标副行 | 同一条目**上一行已渲染 `title`**——名字在场，这一行是坐标，与 `AclPanel` 第二行同族 |
  | `AnswerDoneBlock.vue` 会话 / 问题行 / 档位版本 | 排障坐标 | 编号就是它自己，没有另一个名字 |
  | `UploadDialog.vue` 回执三枚 | 受理回执坐标 | 其中版本已写成「第 N 版（version_id …）」= 人话 + 坐标 |
  | `DocListPage.vue`「刚受理的文档编号 7，作业 12」 | 明写「编号」二字 | 标签已经把语义给出 |
  | `DocDetailPage.vue` 文档编号 / 版本坐标 | 同上 | 同上 |
  | `AclPanel.vue` 授权编号 / 同事务作业链接 | 同上 | 同上 |

  结论：**「有名字可换却没换」的四格清零**，剩下的是地址不是代号。这条表存在的意义是让下一位
  不必重新扫一遍再重新判一遍。

### 3. 基线读数（`make test-cov`，终树，独占）

- **登记通**：**6315 passed / 0 failed / 28 skipped / 139 warnings**，
  TOTAL **15964 句缺 358 / 98%**，`EXIT=0`。
  判据 `git status --porcelain` 跑前跑后逐字一致（两枚快照文件 diff 空）。
  warnings 那格按规矩 24 带三件事：命令 `uv run pytest --cov=src/kb --cov-report=term-missing -q -rs`、
  **带** `--cov`、范围是**全库**。
- **与上一格（#21 那一档）逐字相同**，且这是**应当**相同：本步零 `src/` 零 `tests/` 改动，
  八份前端文件没有一行被这六千通读到。所以这三栏不报 Δ、不做归因——**归因表在这里是空的**，
  把它写成「+0 且已对账」会让人以为量过什么，实际量到的是「什么都没动」。
- **另有一通对照**：同一份代码 168.17s（登记通 224.13s）。**秒数不作回归证据**（规矩 24），
  留这一通只作「两通独立测量」的痕。它跑完之后我才落下 `DocDetailPage.vue` 头注那处措辞修正，
  所以它量的**不是终树**，登记的是终树那一通。
  另要如实写一句判据自己的短板：`git status --porcelain` 只点名文件，**不比对内容**——
  测量中途改一个已修改文件里的字，两枚快照仍然逐字一致。所以「快照相同」证的是
  「没增删过文件」，不证「没改过内容」；后者在这一步只能靠「跑期间我只有等待，没有任何编辑动作」
  这句过程事实兜底，而那是**人证不是闸**。
- 顺带现量：`make lint` All checks passed；`make type` no issues found in **202 source files**——
  与本册「问答历史的两枚读端与两枚视图」「问答历史读端的真 MySQL 读数」两档的 202 逐字相同
  （#21 那一节没记这一项，所以「与上一格相同」这句在这里**只比得到上上格**，别读成连续三档）。
  本步零 `src/` 改动，202 不是新增文件换来的。
- **散文不进行表**：第 1、2、4、5 槽的文字写在取数之前，落笔只碰 markdown 与 `frontend/`，
  `.py` 行表一字未动，所以那一通的行号表与本节读数描述的是同一棵树。

### 4. 本步写下又被现量否证的句子

1. **`v-if="kb.hasMore"` 恒真**——`DocListPage` 那句「知识库名单还有更多没列出来」自写下起
   就一直挂在页面上，与有没有截断无关。`<script setup>` 只给顶层绑定脱壳，`kb` 是 composable
   返回的**普通对象**，`kb.hasMore` 是 `Ref` 对象而不是布尔值。本批改成 `kb.hasMore.value`，
   并把这一族升进 `rules/web.md` 成独立一节（`vue-tsc` 与 `make test` 都拦不住它）。
2. **我给 `DocDetailPage` 写的第一版降级注是「编号 7｜名单没读出来，点「重读」再问一次」**——
   与旁边那句 `kbName`（同一刻渲染成「库 7（名单没读出来）」）**重复**：同一格里挂了两个真值源，
   而第二个恰恰是本次要消掉的裸数字。收窄成只给处置动作。
3. **第一条复扫判据抓到它自己两次**。裸 `grep -v '\.value'` 那版回 **2** 命中，两处都是
   **解释这条规矩本身的注释**（`DocListPage` 的模板注释、`DocDetailPage` 的头注）——与
   `rules/web.md` 早先记的「读源码文本的闸会把注释里的名字数成使用点」同一族，处方同批：
   **判据必须剥注释**。剥完再量多出 **2** 命中是 `kb.reload()` / `kb.loadMore()`——
   **方法不脱壳，只有 ref 状态要**。两条收窄都写进判据本体，最终读数才是 0。
4. **「名册那一读成功了」不等于「这一格能判这个人不存在」**。我初版打算用 `loaded` 判降级档，
   它对「读失败」与「读到空表」同形——那会把一次身份层故障说成一条账面异常。所以补了逐族失败位，
   `AclSubjectSource` 的字段表因此比初稿多三格。
5. **「某个模块进没进那枚 chunk」是一个结构上问不出的问题**。本仓 build 只出一枚 `index-*.js`，
   我一度拿 chunk 名单推「某处没接线」——判据 1 的 `sources` 差集才是唯一通路（第一节就写着，
   这一发是我没按它跑）。登记为过程假话，结论未受影响。

### 5. 未验 / 在册（别读成已验）

- **真浏览器零读数**：四格的显示形状只有 `vue-tsc` 与源码文本闸的证据。`make test` 全绿对前端
  一个字都不证（`rules/web.md` 第一节），真浏览器与真服务端的联合读数仍欠（#11）。
- **同源 dist 档未跑**：本批全部读数落在 `make frontend-build` / `npx vite build`，
  没起过 `KB_WEB_DIST=frontend/dist … make run`，所以「富化后的那一列在真数据下多宽、
  折不折行」这类只属于真渲染的形状未量。
- **富化的射程就是两份第一页**：名册封顶 `ROSTER_DROPDOWN_PAGE_SIZE`、知识库封顶 `KB_PAGE_SIZE`。
  过界后界面给的是「不在第一页里」这句话而不是名字——这是**读端的边界**不是显示端的 bug，
  要真解得有「读全」的通路（两族都没有）。真数据过界后的读数未量。
- **`label` 档永不换名**：`label_assignment` 零写者，`api/roster.ts` 只有 users / departments 两枚
  读端。这一格属名册那一轮的在册债，不在本步。
- **`KbForm.vue` 另有一处同族脏值，本步不修（指名在册）**：`form.status` 由
  `props.editing?.status === 'archived' ? 'archived' : 'active'` 得来——判「等于归档」而非「∉ 放行集」，
  于是**认不出的状态折成 `active`**，而编辑那次 PUT 带 `status`，**保存一条脏行会静默改写它的状态**。
  与第 9 格同一族但落在**写侧**，改法要连 PUT 的字段形状一起想，属独立一格。
- **`profile_id` 无可换算读端**（CLAUDE.md 在册：零写者），所以知识库详情那一格今天只能是编号
  或「未绑定」。
- **契约面一字未动**（零新端点、零新枚举、零新降级码、零新 Settings 字段），故 `docs/api.md`、
  `make env-example`、四道枚举对拍闸无需改口——现量：闸绿。

## Agent 接进 HTTP 与真嵌入基线：开两格（2026-12-19，#23 的格 0 + 格 1）

`resume/project-roadmap.md` 阶段 1 落地。它补的是 `resume/jd-match.md` 第二节量出的那两格**同质**短板：
2.2 与 2.5 缺的是同一件（真嵌入真语料的效果数字），2.1 与 2.3 缺的是同一件（agent 链没落到生产面）。
本册按路线的八格排次登记，**本格只交「量未量的」与「让未提交产物能进仓」两格**，
后面六格（生产装配 / `mode` 字段 / 真语料 / 探针 / 真环境档 / 文档闭环）各带自己的节往下追加。
状态句：**开格零 `src/` 行为改动**（`api/wiring.py` 那一份是上一批未提交产物的审改，不是新通路）。

### 1. 交付清单

- **格 0（纯测量）**：量三件事——隔离栈 `kbp8w-mysql` 那座库的版本、主栈 `kb-mysql` 四座库的
  全量 sweep、迁移树 head 与枚数。判据与读数见第 2 槽。
- **格 1（审改三份未提交产物）**：
  - `tests/test_api_wiring.py`：模块头三处改口。① 首句「五格」换掉（它数的是**立项理由**而用例是
    六发，两个数在读者眼里是同一个东西，于是这句话从写下起就像假话）——现在既不写「共几格」
    也不写「共几发」，改为明写**为什么这两个数不相等**（第 1 格带两发：一格两读 + 它的前提本身）；
    ② 前向引用 `tests/test_api_agent.py` 与 `tests/test_api_agent_mysql.py` 加上「此刻还不在本仓」
    的限定并说明为什么不补指针（指向不存在文件的指针读起来像已交付）；③ 删掉遗留的
    `def _unused(*_args: Any)`——`Any` 未 import，那是一发潜在的 ruff F821，而它的 docstring 引的
    「夹具自己写」在本模块头根本没有对应句子，**双重悬空**。
  - `tests/stubs.py`：`__all__` 里 `"AgenticChatStub"` 的位置不合 ruff RUF022 的排序（`--fix` 落）。
  - `src/kb/api/wiring.py:make_decision_client`：**只审不改**。两条承重规则（`spec` 只许走
    `decision_chat_spec_from_profile`；复用 `app.state.chat` 因此 `create_app` 不长第九格）与
    「注入的替身必须自己实现 `invoke`」那条义务**在上一批里已经写进 docstring**——计划给这一格
    派的工作没有对象，那是**已完成**不是漏做（第 4 槽第 1 条）。
- **`docs/QA.md` 的删除暂不进本提交**（见第 5 槽第 1 条，理由与它新家的落点绑在真语料那一格）。

### 2. 判据与现量（每条都跑过）

- 库版本 sweep（只回版本行，不打印口令；口令由容器内 `$MYSQL_ROOT_PASSWORD` 就地展开）：
  `docker exec <容器> sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot -N -e "select SCHEMA_NAME
  from information_schema.SCHEMATA where SCHEMA_NAME like \"kb%\""'`，逐库换
  `select version_num from <库>.alembic_version`。**`schemata` 的列名是 `SCHEMA_NAME`**——
  写成 `column_default` 那族的老错（按表名猜列名，本册两格内同族两次）当场 1054。
  读数：**`kbp8w-mysql` 只有一座 `kb%` 库叫 `kb`，已在 head `0007_auth_session`**；
  主栈 `kb-mysql` 四座分别是 `kb`=`0001_initial` / `kb_p7r2`=`0006_im_layer_removed` /
  `kb_p7r3`=`0007_auth_session` / `kb_p7r4`=`0007_auth_session`。服务端两栈同为 **8.4.13**。
- head 与枚数：`ls migrations/versions/*.py | wc -l` → **7**；`uv run alembic heads` →
  `0007_auth_session (head)`。**库与 head 的差距只写版本号、不写「落后 N 枚」**（`CLAUDE.md`
  那条：每加一枚迁移就静默变旧一格，且没有闸读它）。
- **格 0 的结论是「没有动作」**：路线那格原写着「若未达 head 要先升库」——`kbp8w` 这一座**早就在
  head**，所以真栈 agent 档既不需要升库也不需要新建库。这是本册第三次否证
  「真 MySQL 一档的卡点是缺一台升到 head 的库」（前两次在「问答历史读端的真 MySQL 读数」与
  「知识库建档那十发的真 MySQL 读数」两节）：**卡点从来是没跑，不是没库**。
- 静态门：`uv run ruff check tests/test_api_wiring.py src/kb/api/wiring.py tests/stubs.py` → All checks passed
  （改前 2 发：RUF022 一处、E501 一处——后者是我改模块头时把首句拉长的**连带**，见第 4 槽第 3 条）；
  `uv run mypy src/kb/api/wiring.py` → no issues。
- 用例：`uv run pytest tests/test_api_wiring.py tests/test_api_chat.py -q --no-cov` → **34 passed**。
  带 `test_api_chat.py` 是刻意的对照：本批改了 `tests/stubs.py` 的 `__all__` 顺序，而问答那一族
  是 `AgenticChatStub` 之外最大的 `stubs` 消费者。

### 3. 基线读数

**本格不取全库基线**（规矩 24 要独占工作树，而此刻工作树非独占：除本批三件外另有
`AM .claude/skills/ai-coding-engineering-governance/SKILL.md` 与 ` D docs/QA.md`）。
基线留给整轮收口那一格现取，判据按 `kb-verification`。

### 4. 本格写下又被现量否证的句子

1. **「格 1 = 审改三份产物，其中两份要改」**——`make_decision_client` 那条「把注入方的义务写进
   docstring」的工作在上一批就已经做完了（现量：那句「占住这一格的替身**必须自己有 `invoke`**」
   在文件里）。计划是按**摘要**写的而不是按文件写的，所以派了一格无对象的活。登记它是为了留下
   「计划会派空格」这一族，而不是把它读成审漏了。
2. **「`tests/test_api_wiring.py` 的『五格』是个错」**——严格说不是错：那份清单数的确实是五条
   **理由**，六发用例挂在五条理由上（第 1 条挂两发，且文件自己写了「另配一发」）。坏的是**歧义**
   而不是数值：读者会拿它去数 `def test_`。所以处置是「把为什么不等于写出来」而不是「把数改对」。
3. **改模块头时把首句拉成 112 字符**，ruff E501 当场抓到——本册「修文档的人自己写进一条新债」
   那一族的又一发（同「`make fmt` 只动本步文件」那两条）。改法是换行，不是放宽行长。
4. **「未提交产物有三份」**——工作树里其实是**五处**改动，其中两处（那份新 skill、`docs/QA.md`
   的删除）不在路线射程内也不是我建的。按显式 pathspec 提交因此不是洁癖，是唯一挡住把它们扫进去
   的东西（本仓已有前例：一次裸 `git commit` 把两枚 0 字节 skill 文件带进了一发不相关的提交）。

### 5. 未验 / 在册（别读成已验）

- **`docs/data/` 整目录被 gitignore 挡在仓外**——本格新量到的一条，且它改的是路线的一处前提。
  判据 `git check-ignore -v docs/data/QA.md` → `.gitignore` 首条 `data/`（无引导斜杠，匹配任意层级）。
  所以那十份政策文档与 `QA.md` **今天不在版本库里**，只存在于本机。后果分两支：
  ①真语料抄进 `src/kb/evaluation/` 因此**不是风格选择而是唯一通路**——否则「基线在他机可复现」
  这句话直接不成立（`rules/evaluation.md` 定案 9 那条「不进 Settings 否则基线在他机不可复现」
  是同一顾虑的反面）；②凡引 `docs/QA.md` 的活文档（`resume/` 三份、`docs/progress.md` 与本册各一处）
  从此指向一个**已删且替代品不进仓**的路径，收口那一格要连着改口。
- **`docs/QA.md` 的删除押到真语料那一格再提交**：它 tracked（用户 2026-12-18 自行提交），
  内容此刻只在被 ignore 的 `docs/data/` 里。先删后抄会出现一段「仓里两边都没有那 12 条」的窗口，
  所以次序是**抄进来那天删掉它**，一次提交里同时可见。
- **`kbp8w-*` 这套隔离栈今天齐了四样前置**（现量 `docker ps`：`kbp8w-mysql` / `kbp8w-rustfs` /
  `kbp8w-srv-rustfs-1` / `kbp8w-srv-standalone-1` 均 healthy，另有 `kbp8w-srv-etcd-1` 与
  `kbp8w-redis`）。**「齐」是容器在场而不是端口与凭据已核对**——真环境那一格开跑前仍要现量
  `MILVUS_URI` / `S3_ENDPOINT` 的映射端口，别拿这张表当「直接就能跑」。
  主栈与 `kbrj-*` 同批在册且**本格一字未动**。
- **`make test` 全库未跑**（只跑了点名两文件），故本格不主张「无回归」——只主张这两文件绿 +
  lint/type 绿。全库那通留给改到 `src/` 行为的那一格。
- 那份 `ai-coding-engineering-governance` 的 skill 文件**来源未查**：它既不是路线的产物也不是
  本会话可见部分建的，本册不替它编理由，按在册项交还用户判定。

## Agent 图的生产装配函数（2026-12-19，#23 的格 2）

路线那句「`AgentNodes` 只在测试里构造过」到此有了一份反证物：`src/kb/services/agent/assembly.py`
交出 `build_agent_nodes`，这张图从此在 `src/` 有一处可读的构造点。状态句：**`src/` 只增不改**——
`api/**` 四份、`nodes.py`、`graph.py`、`gate.py`、Settings、迁移、`docs/api.md` 一字未动；
**本格交出的仍是替身级**，且装配函数**零生产调用方**（下一格接 `api/chat.py` 才有读者）。

### 1. 交付清单

- **`src/kb/services/agent/assembly.py`**：一枚只关键字的装配函数。模块头五条口径各挡一种会写歪的
  形状：① 收标量不收 `Settings`（分层闸，见第 4 槽第 2 条）；② 两枚时钟不是一枚；
  ③ `breaker` 默认 `None` 且**本模块不构造**（每请求一枚熔断器永远跳不了闸，比没有更糟）；
  ④ 观测五格由调用点传入、本模块只转发，其中 `on_drop` / `on_embed` **不进 `AgentNodes`**
  而进 `kb_search` 的构造参数；⑤ 假网关只能经绝对模块路径接进来（定案 10/11 的 grep 面）。
  另有一段单独写「`ActorContext` 为何在模块内部构造而不开放为参数」——开放那一格，就把「把请求
  那枚已 commit + close 的 Session 递进答案线程」那条路重新打开了，而它在类型上完全合法。
- **三枚工具全部注册**（`kb_search` / `expense_report` / `order_lookup`），不是模板那两枚。
- **两条链逐字相同**：`decision_chain` 与 `generation_chain` 都是 `CallChain(model_chain(profile))`，
  取向与 `services/generation/answer.py` 一致。在这里分成两条会造出一个没有出处的事实
  （「决策可以不降级而答案降级」）。`retry` 同一条喂两链**并同样喂检索工具**——一次问答里
  工具内的 RPC 与图内的 RPC 面对同一个上游，分两张表会漂。
- **`tests/test_agent_assembly.py`**：八发点名——字段表逐个有点名、真实现按 `is` 判、
  注册表按声明序点名、假网关走 AST import 集合（含「不构造 `ToolSpec` / `ResolvedTool`」那一支）、
  四枚闸值无默认值且模块不读 Settings、`ActorContext` 内部构造且签名里没有 `actor` 位、
  退路档位进链（含空的负对照）、观测缝转发到**两处**（节点三格 + 工具两格 + 熔断器两处同一枚）。

### 2. 判据与现量（每条都跑过）

- 新文件：`uv run pytest tests/test_agent_assembly.py -q --no-cov` → **8 passed in 2.29s**。
- 相邻八文件（分层、事务配额、文档对拍、评测分层、作业链闭合五道闸，加三份既有 `AgentNodes`
  构造点与主链路）：
  `uv run pytest tests/test_agent_layering.py tests/test_app.py tests/test_api_docs.py`
  `tests/test_eval_layering.py tests/test_job_chain_closed.py tests/test_agent_graph.py`
  `tests/test_agent_nodes.py tests/test_mainline_lite.py -q --no-cov` → **167 passed, 2 warnings in 19.17s**。
  按规矩 24 三件事一起记：命令如上、**不带** `--cov`、范围只有这八份文件——换范围再换一个数，
  这两条 warnings 因此不可与别的通互比。
- 静态门：`ruff check` → All checks passed；`ruff format --check` → 2 files already formatted；
  `uv run mypy` → **Success: no issues found in 203 source files**。改前 ruff 抓到三类，各是一次形状：
  `assembly.py` 的 `TYPE_CHECKING` 块 **I001**（排序在类型检查块里同样生效）、测试文件两发 **E501**
  （改法是抽内嵌 `modules_of` 与换行，不是放宽行长）、以及 **E731**（五枚 `lambda: None` 默认件
  → `_sink()` 工厂，每调一次拿到一个新的闭包）。
- `AgentNodes` 字段表现量：
  `uv run python -c "from dataclasses import fields, MISSING; from kb.services.agent.nodes import AgentNodes; ..."`
  → **total 20 / required 16 / defaulted 4**，默认那四枚逐字是 `breaker` / `on_call` / `on_answer` /
  `on_trace`。锚因此**按字段表驱动**（`fields(nodes)` 分「必需且非 None」与「有默认且为 None」两支），
  不写死枚数——加一格会红在「这一格没人认领」上，而不是红在一句需要重算的散文上。
- 装配函数签名形状：`uv run python -c "import inspect; ..."` → **total 24 / keyword_only 24 /
  required 18 / defaulted 6**，默认那六枚是 `breaker` 加观测五格。
- 构造位前后：`grep -rn "AgentNodes(" src/ tests/ | wc -l` → **4**（`src/` 一处即本模块，
  `tests/` 三处）；改前三处全在 `tests/`。
- **零提交点且不在配额表里**：`grep -c "\.commit()" src/kb/services/agent/assembly.py` → **0**；
  `tests/test_app.py::_COMMIT_QUOTA` 未登记本文件（`.get(relative, 0)` 因此恒 0）**且那发闸未红**——
  这是规矩 5 那句「HTTP 侧恰好两处」在本格仍然成立的机器读数。
- 零生产调用方：`grep -rn "build_agent_nodes" src/` → 只有定义与 `__all__` 两行，**零调用式命中**。
- 身份闸只跑一次：`grep -rn "identity_offenders" src/` → 两文件，生产调用点是
  `services/agent/tool.py` 里 `ToolSpec.__post_init__` **一处**（`gate.py` 那几行是定义、递归与
  文档引用）。装配点因此**既没有绕过通路，也没有义务重跑它**——它构造三枚工具类时已经付了这笔钱。

### 3. 基线读数

**本格不取全库基线**（规矩 24 要独占工作树）。此刻工作树仍非独占，脏件三枚且没有一枚是本格造的：
`AM .claude/skills/ai-coding-engineering-governance/SKILL.md`（来源未查，格 0+1 那节已登记）、
` D docs/QA.md`（押到真语料那一格一起提交）、`?? docs/progress/测试用户.md`（未跟踪且含明文凭据，
见第 5 槽最后一条）。基线数与全库那通 `make test` 一起留给文档闭环那一格现取。

### 4. 本格写下又被现量否证的句子

1. **「`AgentNodes` 的 18 格」**——现量 **20 枚字段**（16 必需 + 4 默认），而装配函数签名是 **24 枚
   入参**。两张数不等是形状本身：`session` / `tenant_id` / `actor_user_id` / `request_id` 四格
   折叠成一枚 `ActorContext`，`profile` 一格喂两件事（`token_budget` 与两条链），反向的
   `on_drop` / `on_embed` 两格**不进字段表**。计划里那个数既不是字段数也不是入参数——
   按它写断言当场就红。登记的是「计划给的数没有指明数的是什么」这一族。
2. **「闸值一律从 `settings.agent_*` 读」在这一包里做不到**。`tests/test_agent_layering.py` 的
   `_BANNED_PREFIXES` 含 `kb.core.config`，且它连 `TYPE_CHECKING` 块与相对 import 一起挡；
   定案 8 的原话是「节点函数只能收已翻译好的标量与策略对象，翻译是 `llm/wiring.py` 的职责」。
   处置不是放宽闸，也不是 duck-type 一枚 `settings` 参数（那是把闸降级成约定），而是
   **本模块收四枚裸标量且不给默认值，Settings 那一读落到格 3 的 `api/chat.py`**——与
   `processes/worker.py:build_handlers`「收三个标量而不是配置对象」一字同族。给默认值等于在这里
   抄第二份出厂默认，Settings 改默认后静默不跟。
3. **「全仓唯一一处完整 `AgentNodes` + `ToolRegistry` 构造」**——现量 **三处**，全在 `tests/`
   （`test_agent_nodes.py` / `test_agent_graph.py` / `test_mainline_lite.py`）。更要紧的是**模板本身
   不完整**：`test_mainline_lite.py` 的注册表只装两枚工具（无 `order_lookup`），照它抄会交出一张
   少一条工具边的图，而「少注册一枚」在替身级**不红任何东西**——模型选不到它就等于它不存在。
4. **「按 `isinstance`/模块归属判真实现」被换成按 `is` 判**。`time.monotonic` / `time.sleep` /
   `random.random` 都是内置函数：`isinstance(x, type)` 判不出「是不是它」，而 C 实现的可调用对象
   没有可靠的 `__module__` 可读。`is` 不但当场写得出来，还更硬——`lambda: time.monotonic()`
   在「模块归属」那一判下可能蒙过去，在 `is` 下必红。
5. **`ModelProfile.chat_token_budget` 不是构造字段**而是 `@property`
   （`max_context_tokens - max_output_tokens`）。第一版夹具把它当字段传 ⇒ **6 failed / 2 passed**，
   红话 `TypeError: ModelProfile.__init__() got an unexpected keyword argument 'chat_token_budget'`。
   现在夹具喂那两枚真字段，断言用的 `token_budget` 恰好是它们的差额——顺带把「预算是派生量」
   钉进了测试形状，而不是留在 `domain/model_profile.py` 的一句话里。
6. **「断工具里装的是哪一枚」没有公开缝**：`ToolRegistry.__init__` 存的是
   `ResolvedTool(tool.spec, tool.run)`，而 `ResolvedTool.__slots__ = ("_run", "spec")`——
   **注册表不持有工具实例**。按 `nodes.registry.resolve("expense_report")._clock` 取值 ⇒
   **3 failed**，红话 `AttributeError: 'ResolvedTool' object has no attribute '_clock'`。
   唯一通路是绑定方法的 `__self__`（`_tool_of`）。这是注册表的形状而不是装配的缺陷
   （节点只该拿到「名字认过之后的执行入口」），但它属于本仓那一族「**量具的坑**」：
   写「断内部注入件」之前要先确认取法存在，否则红会指向被测量。
7. **「时钟与 sleeper 换成真的」里的「时钟」是两枚**。节点那格是 `Callable[[], float]`
   （`evaluate` / `reflow` 拿它做减法，`time.monotonic`）；两枚业务工具那格是
   `Callable[[], datetime]`（`tools/period.py` 翻译 `current` 哨件，定案 12，`utc_now`）。
   类型不同所以并不成一枚，但**危险的不是并不起来，而是用 `lambda: utc_now()` 包一层塞进节点格**：
   它过 mypy 也过替身级，炸点在运行期第一次 `judge` 的减法上。故两枚各钉一处。
8. **计划写「观测三格（`on_call` / `on_answer` / `on_trace`）」，要接的其实是五格**。
   `on_drop` / `on_embed` 是 `KbSearchTool` 的构造参数，而 agent 路径的检索**发生在工具内部**——
   不接的症状是「一次问答零条丢弃账」且零报错（`rules/evaluation.md` 那句「工具自己那几次检索
   丢掉的引用在固定管线的账上不存在」今天第一次有了接得住它的地方）。另登记一处**没走的岔路**：
   `services/qanswer/records.py` 那族 `QaSinks` **没有**扩 `on_trace`——它的 `as_kwargs()` 是摊给
   `answer()` 的，多一格就让 `answer()` 收到一个它没有的关键字。装配点因此收五枚扁参数，
   这是取舍不是漏抄。

### 5. 未验 / 在册（别读成已验）

- **装配函数今天零生产调用方**（判据见第 2 槽）。所以 `resume/jd-match.md` 2.1 那句「今天答案是
  **没接**」在本格结束时**仍然为真**，它要等格 3 把 `mode` 接进 `api/chat.py` 才翻面。本格把
  「生产上那张图长什么样」从「代码里没有任何一处可读」变成「有一处」，**没有**把图接上流量。
- **运行期那半道闸不在本格射程**：注册期身份闸由 `ToolSpec.__post_init__` 在装配那一刻兑现，
  运行期参数闸（未知键 / 缺必填 / 类型不符 / enum 越界）住在 `ResolvedTool.call` → `spec.select`，
  要真跑一轮图才有效。读数在格 3（替身级）与格 6（真环境档），**别把「三枚工具装上了」读成
  「四道闸都在跑」**。
- **两枚假网关仍在生产装配里**，且这是定案 11 的有意形状不是占位：`simulated=True` 写死在类里，
  `business_data_simulated` 因此会跟着每一枚 agent 答案进 `degraded_codes`。真报销 / 订单系统
  今天**没有通路**；换成真网关是**换掉整个类**，要连 `tools/mock.py` 那句口径一起判。
- **`breaker` 恒 `None` 的连带**：agent 通路的上游失败保护今天是重试 + 降级链，**没有熔断**
  （与固定管线一致，不是本格新引入的缺口）。要接就得接**进程级**那一枚，而 HTTP 侧至今没有
  进程级熔断器（全仓唯一构造点在 `processes/worker.py`）——那是独立一格，别在格 3 顺手塞。
- **本格读了四枚工具私有槽**（`_clock` / `_on_drop` / `_on_embed` / `_breaker`）。它是**替身级量具**
  不是对外契约：哪天 `ResolvedTool` 或工具类的槽改名，红的是量具而不是装配。取法与理由已钉在
  `_tool_of` 的 docstring 与那份模块头末段，动它要连那两段一起判。
- **`rules/agent.md` 还没有「生产装配函数」那一节**：活文档按格走，本册先记账，文档闭环那一格
  一次改口（同 `rules/http-entry.md` 补 `mode` 那一格、`rules/model-access.md` 补探针读数那一格）。
- **`make test` 全库未跑**（只跑点名八文件 + 新文件），故本格只主张「这些文件绿 + lint/type 绿」，
  不主张无回归。
- **`docs/progress/测试用户.md` 仍未处置**：现量 `git status --short docs/progress/` 它是 `??`，
  而 `.gitignore` 只列了 `面试.md`（判据 `git check-ignore -v docs/progress/测试用户.md` 退 1）。
  那份文件含明文口令与一枚令牌，**本格不提交它也不替它加 ignore**（哪种处置都归用户裁定）；
  在它有了落点之前，本册每一格提交都必须带显式 pathspec。

## Agent 图接进问答端点（2026-12-19，#23 的格 3）

格 2 末节那句「`jd-match.md` 2.1 的『今天答案是没接』在本格结束时**仍然为真**，它要等格 3」到此翻面：
`POST /v1/chat/stream` 多了第四枚入参 `mode`，`services/agent/` 从此有了一处生产调用方，
`tools/mock.py` 那两枚假网关第一次被真实流量读到。状态词：**替身级**。
零迁移、零 Settings 字段、零新依赖、零新端点（`docs/api.md` 的机器闸对路由树那发未红），
提交点配额未动。八件改动 + 一份新测试文件，没有一件在 `services/**`。

### 1. 交付清单

- **`mode` 只在两条链之间选一条，不改任何权限判定**：`ChatMode = Literal["fixed", "agent"]`，
  端点缺省 `fixed`，`_Turn` 里同带一格（默认同值）。刻意**不是** `Settings` 字段——按定案 18，
  进配置就等于「改 `.env` 静默换链」，而两条链的对比必须来自同时刻同身份同问句的两发请求。
  集合外的值（`"hybrid"`、`"FIXED"`、显式 `null`）**当场 422，不回退缺省**；
  坏形状是 `mode: ChatMode | None`——FastAPI 会把「没传」与「传了 null」洗成同一种。
- **`_AgentTurn`**（frozen + slots，七格）：`decision_client` + 四枚闸值 + `on_trace`。
  四枚闸值无默认值（装配那侧的口径 ②），只在 `mode == "agent"` 时构造，读 `settings.agent_*`。
- **唯一分叉点是 `_generate`**，按 `turn.mode` 分派而**不按零件在不在**：后者会把一次装配错误
  静默洗成「这条链答得差」，症状是「agent 档的引用数与固定管线一模一样」——看起来像读数，实际是假读数。
  端点体里两格成对写，所以「mode 是 agent 而装配件缺席」不可达，仍显式 `raise RuntimeError`（规矩 21）。
- **`_run_agent`** = `assembly.build_agent_nodes` → `graph.build_runner` → `run(question).answer`；
  **`_run_fixed` 是本步之前那段代码搬了位置**（「逐字相同」这句没有机器判据，见第 5 槽）。
- **三格随分叉一起钉住**（`rules/agent.md` 那两条 + `docs/api.md` 帧表）：agent 档帧序是
  `meta → done` 且**恒零 delta**；**不吃历史**（图没有历史位，是结构不是选择）；
  `audit_log` 工具轨迹**随答案同批提交**，`_run_turn` 回滚时一起消失。
- **`tests/test_api_agent.py`（新，665 行 / 16 发定义 / 17 收集）**分五组：源码形状（别名成员、
  字面量只出现在声明内、分派比常量不比字面量）、装配两格（`_AgentTurn` 调用关键字集 == 字段表 +
  四枚闸值指回 `settings.agent_*`；`build_agent_nodes` 那一跳的五格逐枚点名）、OpenAPI 契约
  （有枚举、有默认、**不必填**）、档位边界（集合外 422 且**不触上游**；缺省与显式 `fixed` 逐帧同形）、
  agent 档的账（两行同批、`meta`/`done` 契约不变、零 delta、轨迹按 `request_id` 落库、
  答案行 INSERT 失败 ⇒ 轨迹归零、链上看不见上一轮）。
- **`tests/test_api_chat.py` 开了一格注入缝**（`build_world(..., chat_factory=…)`，默认 `None`
  时本文件装配不变），被对面 import 走。代价按 `rules/evaluation.md` 那条同款登记：
  **改本文件夹具会同时红在对面那一族**。
- 活文档四处：`docs/api.md`（入参表 + 422 那段 + 第二条 curl + 帧表两档 + `degraded_codes`
  两档之差 + 「五条必须知道的口径」新增审计同批那条）；`rules/agent.md` 台账那一格追加
  「调用方有了 HTTP 那一个」；`rules/http-entry.md` 把「`record_tool_traces` 仍没有调用端点」
  那句否证掉（**追加不覆写**，A'-3d 那句留作 dated 读数）；`api/identity.py` 的 `RequestMeta`
  文档串里「那张图没有路由」改成「当时没有路由」并补一段射程说明。

### 2. 判据与现量（每条都跑过）

- 新文件单独跑：`uv run pytest tests/test_api_agent.py -q --no-cov` → **17 passed in 2.89s**。
  16 个模块级 `def test_` 收集成 17，差额是集合外 `mode` 那发 parametrize 两支（`hybrid` / `None`）。
- 六文件：`uv run pytest tests/test_api_agent.py tests/test_api_chat.py tests/test_api_docs.py`
  `tests/test_app.py tests/test_agent_layering.py tests/test_api_identity.py -q --no-cov`
  → **130 passed, 2 warnings in 10.71s**。规矩 24 三件事齐记：命令如上、**不带** `--cov`、
  范围只这六份——换范围换数，这两条 warnings 不可与别的通互比。
- 静态门：`ruff check`（四件）→ All checks passed；`ruff format --check`（三件）→ already formatted；
  `uv run mypy` → **Success: no issues found in 203 source files**。**与格 2 同数**，
  而本格零新增 `src/` 文件——「模块数没变」这件事由此有了一枚机器读数而不是一句散文。
- 提交点：`grep -c "\.commit()" src/kb/api/chat.py` → 文本 **3**，而按 AST 是 **1**。
  差别正是 `tests/test_app.py::_commit_calls` 那句「按 AST 数不数文本」的存在理由（另两处是
  解释提交点的 docstring）。`_COMMIT_QUOTA["api/chat.py"]` 仍是 **1** 且那发闸未红
  ⇒ 规矩 5「HTTP 侧恰好两处提交」在本格仍然成立，而 `_settle_turn` 前后六步两条链共用、
  一格没有分叉。
- 生产调用式现量：`grep -rn "services\.agent" src/kb/api/` → **6 行**命中，其中三行是本格之前就在的
  常量/类型 import（`identity.py` 的 `ActorContext`、两份 `MAX_QUERY_CHARS`），
  **新增的只有 `chat.py` 那一条通路**；`grep -rn "build_agent_nodes" src/` → 定义、`__all__`、
  一处 docstring 引用、`chat.py` 的 import 与调用各一行。**格 2 记的是「零调用式命中」，本格起它是 1**。
- 三发变异（改后跑、跑完 `diff` 证还原）：
  1. 分派换成「按 `turn.agent` 在不在」→ **2 failed / 14 passed**，红的恰是「按 mode 分派」与
     「比命名常量不比裸字面量」两发。
  2. 端点缺省翻成 `agent` → agent + chat 两文件 **18 failed / 26 passed**（新面 3 + **既有问答 15**）。
     那 15 发的红话逐字是 `frames = [('meta', …), ('error', {'code': 'model_call_failed', …})]`——
     缺省档位是整族问答契约的地基，红面比「某一发偏好被改」宽得多，这是它该钉在缺省值上的理由。
  3. 删掉 `build_agent_nodes(...)` 里的 `on_trace=` 一行 → **16 passed，零红**。见第 4 槽第一条。
- `AgenticChatStub` **不是本格造的**：`git log -S "class AgenticChatStub" -- tests/stubs.py` 只有一发
  （P5 Agentic 那轮），本格拉它做决策通路替身，`tests/stubs.py` 一字未动（`git status` 里没有它）。

### 3. 基线读数（独占工作树，`make test-cov` 两通）

- **6346 passed, 28 skipped, 139 warnings**；TOTAL **16023 句缺 358 / 98%**。
  复跑计数与覆盖率**逐字相同**而耗时 **173.54s → 183.83s**——规矩 24 那句「秒数不是常数」的又一读。
  两通期间树上没有任何编辑落笔（第 4 槽那发补的锚在**第一通之前**已进树，故两通都含它）。
- 与册上上一次全库读数（第 21 格那节 **6256 / 27 / 139**，TOTAL 15757 缺 **355**）比：
  **+90 passed、+1 skipped、缺句 +3、warnings 一字未动**。可比的前提是三条相同：同命令、
  同带 `--cov`、同全库范围。**不做「+90 全归本格」的归因**——中间隔着 #22 与格 0/1/2 三格，
  本格单独能指认的是那 17 发。skip 从 27 到 28 的落点未追（`-rs` 摘要在册，两条都是 MySQL 档）。
- 工作树此刻仍非干净：`A ` 的 skill 文件与 ` D docs/QA.md` 两枚照旧在册且本格不提交它们；
  另有一枚**用户自己的提交**（见第 5 槽末条）已把 HEAD 从格 2 那一发往前挪了一格。

### 4. 本格写下又被现量否证的句子

1. **「删掉 `on_trace=` 会让测试红」——这条是本格自己交出的假读数**（笔记里写的是「7 failed」）。
   写台账前重跑那发变异，实况 **16 passed 零红**。根因是分派点看错了对象：`_AgentTurn` 那一发的
   `on_trace=sink_for(…)` **有** AST 锚（漏了当场红），而**装配件到图之间还有一跳没有锚**——
   `build_agent_nodes` 的 `on_trace` 默认 `None`，`nodes.py` 只 `if self.on_trace is not None`，
   于是漏传的唯一症状是「一次 agent 问答零条 `tool_call` 事件」，而事件那一面在替身级没有读端
   （规矩 10 那一族：静默）。处置是补锚而不是改口径：
   `test_the_agent_parts_reach_the_assembly_call_site_by_keyword` 按关键字点名那一跳的五枚
   （四枚闸值 + `on_trace`）必须从装配件同名格取；先在第 3 发变异的状态下跑到 **1 failed in 2.20s**，
   还原后随六文件 **130 passed** 绿。顺带把本仓那条老教训再钉一遍：**「我记得的变异读数」不是读数**。
2. **「agent 档有了 HTTP 写者，所以 `identity.py` 那句『审计的第一个 HTTP 写者是登录』要改」**——
   现量否证：`grep -rn "audit_columns()" src/` 的调用式命中**仍只有 `api/auth.py` 一处**，
   `RequestMeta` 在本文件之外零引用，而 `ledger.py` 的 `AuditLog(...)` 构造式里 `ip=` / `user_agent=`
   两格都没有（同形 grep 只在 `services/auth/audit.py` 命中）。所以那句不用动，要动的只有
   「那张图没有路由」。**两句射程不同，混改会把还成立的那句改坏**——这是本轮第三次撞「一个改动
   否证一段散文时，先分清这段里有几句在被否证的射程内」。
3. **在 `docs/api.md` 的 bash 围栏里写了一行顶格 `#` 注释**，以为围栏内的 `#` 与散文无关。
   当场红：`该节没有 \`done\` 帧字段：\` 清单`。机理是 `tests/test_api_docs.py::_split_sections`
   **不看围栏**，任何顶格 `#` 都截断端点小节。三种后果（字段表、成功码、`_prose`）全是「变绿」
   而不是变红，这次红纯属被截的位置恰好在锚点之前。处置：改成散文句 + 另起一个围栏，
   并把这条坑记回 `_split_sections` 自己的 docstring（**没有闸挡得住「悄悄少比一半」那一支**，
   所以它属于必须在机制本体留话的形状）。
4. **「`mode` 那格要同时把 agent 的错误码搬进 `docs/api.md` 的可达码表」**——没做，且**本格的
   现量不支持做**：`model_*` / `tool_*` 那些档不由本替身路径产出（`AgenticChatStub` 不投那些失败），
   搬进去要逐枚追 `nodes.py` 的分派，还会牵动 `test_the_error_tables_covers_every_declared_code`
   的判定。本格只改了 `tool_queries_unresolved` 那一格（它从「属未来那一轮」变成「有 HTTP 侧调用端点」），
   其余按未收口登记在第 5 槽。

### 5. 未验 / 在册（别读成已验）

- **只到替身级**：agent 通路今天绿的是「形状对、账对、帧对」，不是「答得好」。真百炼上的工具选择
  正确率、四道闸的运行期分支（未知键 / 缺必填 / 类型不符 / enum 越界）、预算怎么烧完——零读数，
  那些属格 6 的 `*_server.py` 档。
- **「`_run_fixed` 只是搬了位置」没有机器判据**：本格只有 review 与 `git diff --numstat`
  （`chat.py` +188 / -15）。要证它得对函数体做 AST 对照，没做，**别把这句读成已验**。
- **agent 档的 `degraded_codes` 可达集未逐枚追**（第 4 槽第 4 条）。当前 `docs/api.md` 的写法是
  「fixed 十二档 / agent 在此之上加十枚 Agentic、不含两枚记忆码」，那句是**读码表得推的**，
  不是跑出来的分布。
- **`breaker` 仍恒 `None`**：格 2 那条在册项在本格一字未动——`chat.py` 调装配时没传 `breaker`，
  所以 agent 通路的 HTTP 侧**没有熔断**，只有重试 + 降级链（与固定管线一致）。要接的是进程级那一枚。
- **审计随答案回滚只有替身级一发**（`test_a_failure_on_the_answer_row_takes_the_audit_rows_with_it`，
  断的是 `audit_log` 归零而不是「有 rollback 调用」）。真 MySQL 上同一条未跑，且它依赖 InnoDB 的
  事务边界——真库档那一格还没排。
- **agent 台账不带传输侧事实**：按 IP 查「谁在什么时候调了工具」这条路今天**不存在**（不是漏，
  是射程；要补就得把 `RequestMeta` 递进答案线程，而本格刻意没递，理由在 `chat.py` 模块头）。
- **限流仍零机制**（`CLAUDE.md` 在册），本格把每请求的上游调用数放大了：`mode="agent"` 会新接一枚
  decision client，一次问答在四枚闸值之内多付若干轮调用。**生产机上的代价未量**，
  而「界面与进程不得直接暴露公网」那句仍是未验项而不是已缓解。
- **`docs/progress/测试用户.md` 已由用户自己提交进本分支**（一发单独提交，2026-12-19 15:02，三行，
  形状是用户名 + 明文口令 + 令牌）。本格不碰它、不改写历史、不替它加 ignore——哪样都是用户的裁定。
  只登记一条风险：**这条分支一旦 push，那三行就进公共历史**，`git push` 之前要不要处置归用户。
## 真语料进 evaluation 包（2026-12-19，#23 的格 4）

`resume/project-roadmap.md` 任务 1 那句「把手写 31 行语料换成 `docs/QA.md` 那 12 问的**真实业务文档**」
在本格落成了代码，但它的前提同时被语料自己的 README 否证（见第 4 槽首条）。本格交的因此是
**一条真语料通路 + 一张可机读的标注表**，不是「真企业制度」这四个字。
口径（两族共用一个解析器、抄录集自称虚构、两枚指纹不是一回事）已进 `.claude/rules/evaluation.md`
新增的三条，本册只记读数与出处。

### 1. 交付清单

- **`src/kb/evaluation/policies/`**：十份 `.md`，从 `docs/data/` 逐字节抄入（出处判据见第 2 槽）。
  目录不叫 `data` 的唯一理由就是 `.gitignore` 里那条 `data/` 匹配任意层级。
- **`src/kb/evaluation/policy_corpus.py`**：清单 `POLICY_MANIFEST`、加载器 `load_policy_docs`、
  值对象 `PolicyDoc`（含 `text_sha256` / `byte_length`）、十二行标注表 `POLICY_CASES`、
  派生负档 `_blind` → `POLICY_BLIND_BLUEPRINTS`、`unasked_doc_keys`、`corpus_fingerprint`、
  `build_policy_dataset`。正文住文件、表与口径住模块，这是 `corpus.py` 那四篇的反面（理由在模块头）。
- **`src/kb/evaluation/corpus.py`**（+90 / -12）：把原先内联在 `build_dataset` 里的四向报错提成
  **`dataset_from_blueprints`**，新增两个参——`doc_versions`（必填关键字，文档宇宙由调用方点名）
  与 `declared_unreferenced`（「有正文但没人考」的声明口子）；导出 `CORPUS_DOC_VERSIONS`；
  随之内联表 `_DOC_BY_KEY` 成了死代码，删。
- **`tests/test_eval_policy_corpus.py`** 28 发。
- **`.claude/rules/evaluation.md`** 三条新口径（挂指针，不在本册重述）。

### 2. 判据与现量（每条都跑过）

- 本文件 `uv run pytest tests/test_eval_policy_corpus.py -q` → **28 passed**；
  既有全族 `tests/test_eval*.py`（**除**本文件）→ **561 passed**，金标那一族的字面值一格未动。
- `ruff check src/kb/evaluation/ tests/test_eval_policy_corpus.py` → All checks passed；
  `ruff format --check` → 21 files already formatted；`mypy src/kb/evaluation/` →
  **Success: no issues found in 10 source files**。
- `corpus_fingerprint(load_policy_docs())` = `94927eb667c6fbcb88ed86646133b99f10a6c2380eb55ffdd17864ae5091d0cf`，
  字面值钉在 `test_the_fingerprint_literal_is_pinned`。
- 规模（现量，不是估计）：十份正文合计 **18,711 字节**；标注表 **12 行 → 24 条用例**
  （`qa-01…qa-12` 再接 `qa-01-blind…qa-12-blind`）；期望文档格 **14 枚**（12 条各一枚，
  qa-04 与 qa-07 各多一枚——判据 `test_the_cross_document_cases_are_exactly_the_annotated_two`）；
  拒答探针只有 qa-11（`test_qa_11_is_a_key_point_case_flagged_as_a_refusal_probe`）；
  有正文没人考的那篇 = `{"onboarding"}`（`test_the_unasked_document_is_exactly_the_onboarding_key`，
  并有 `test_the_unasked_set_shrinks_when_a_case_references_it` 挡派生侧）。
- **出处两判据**：`diff -r docs/data src/kb/evaluation/policies` → 退 **1** 且只输出
  `Only in docs/data: QA.md` 与 `Only in docs/data: README.md` 两行，即十份正文逐字节相同；
  `git show a41a478^:docs/QA.md` 与 `docs/data/QA.md` 用 `diff` 比 → **逐字节相同**，
  所以那张标注表在仓史上从来只有一个版本，被删的那份与抄进来的这份不是两个真值。
- `git check-ignore -v src/kb/evaluation/policies/` → 退 **1**（无匹配规则）。
  另有 `test_the_corpus_directory_is_not_gitignored` 只挡目录名形式那一族，真判据是上面那条。
- **四发变异**（逐发改、逐发还原；还原后用 `shasum -a 256` 对单文件与整目录各核一次，
  两次都一致，复跑回到 28 passed）：

  | 变异 | 结果 | 红在哪 |
  |---|---|---|
  | 撤 `build_policy_dataset` 里的 `declared_unreferenced=declared` | **2 failed / 26 passed** | `test_the_dataset_builds_and_keeps_declaration_order`、`test_a_resolver_missing_a_declared_key_is_rejected` |
  | `POLICY_DOC_VERSIONS` 的值 1 → 2 | **3 failed / 25 passed** | `test_policy_versions_are_document_numbers_not_index_versions`、`test_the_one_version_per_document_assumption_holds`、`test_every_golden_document_key_exists_in_the_manifest` |
  | 某份正文改一个字节（`差旅` → `差旅X`） | **1 failed / 27 passed** | 只有 `test_the_fingerprint_literal_is_pinned` |
  | 目录里少一份文件 | **11 failed / 17 passed** | 清单、元数据、标题、版号、指纹等多发 |

  这两行读数必须一起看，否则就会写出一句假话：「正文内容变了只有一发挡（指纹），
  其余 27 发对内容不敏感」；而「少一份文件会连带炸 11 发，因为 `load_policy_docs`
  抛在断言之前」——**红点数量不是用例精度的指标**，别拿它当覆盖率的替身。

### 3. 基线读数（独占工作树，`make test-cov` 两通）

- **6374 passed, 28 skipped, 139 warnings**；TOTAL **16199 句缺 376 / 98%**。
  两通计数与覆盖率**逐字相同**，耗时 **176.92s → 173.77s**（规矩 24 那句「秒数不是常数」再添一读）。
- 与格 3 那一通（**6346 / 28 / 139**，TOTAL 16023 缺 **358**）比：**+28 passed、skip 与 warnings
  一字未动、句数 +176、缺句 +18**。可比的前提是三条相同：同命令、同带 `--cov`、同全库范围。
  +28 恰好等于本格新文件的枚数，本格是上一通之后唯一的 `src/` 改动（中间那两发用户提交只动文档），
  所以这一格**可以**归因——但**缺句 +18 不做分解**：`corpus.py` 新增分支里未被走到的部分
  与 `policy_corpus.py` 里的报错分支各占多少，本通没按模块点名（那条 grep 只留下了 TOTAL 行）。
- 两通期间 `src/` 一字未动：四发变异全在第一通开始之前与第二通结束之后完成并还原，
  第 2 槽的读数复跑也都在通外。

### 4. 本格写下又被现量否证的句子

- **「真语料 / 真实业务文档」**：`docs/data/README.md` 的「数据说明」原文是
  「公司名称、制度编号、标准和流程均为虚构，仅用于测试，不构成真实企业制度或法律意见」，
  标题行还写着「本数据集包含 10 份**虚构**企业制度/流程文档」。所以路线图任务 1 的这条前提
  **不成立**，不是「做到了」而是「问错了」：能交的是「外部执笔、自称演示件的十篇 + 一张十二行标注表」。
  连带一句要改口——`resume/jd-match.md` 里凡是写成「真实业务语料」的格子都得降档（那一格归阶段 1 收尾）。
- **「`docs/data/` 那 11 份政策文档 / 当前约 20,281 字节」**：现量 `docs/data` 共 **12 个文件**
  （十份政策 + `QA.md` + `README.md`），政策文档是 **10 份**（README 的「文档目录」也逐条列了十枚），
  十份正文 **18,711 字节**、全目录 md **23,024 字节**。判据 `ls docs/data | wc -l` 与
  `wc -c src/kb/evaluation/policies/*.md`。
- **「三个身份各一份」**（任务 1 的验收句）：这份语料**没有可见范围这一维**。十篇的元数据只有
  文档编号 / 版本 / 生效日期 / 归口部门四枚，而「归口部门」是责任归属不是 ACL——09 归口两枚部门
  （`test_the_two_owner_departments_case_survives_parsing`），正文的适用对象却写着
  「员工、实习生、外包人员及经授权的供应商」；标注表也只有五列（编号 / 测试类型 / 问题 /
  预期检索文档 / 评估关注点），**没有身份列**。所以本格只能交出**两档**（标注命中的 `staff`、
  派生的 `outsider`），第三档要等我们自己的 ACL 世界真造得出区别再说。
- **「`.gitignore` 首条是 `data/`」**（格 0/1 那节我顺手写下的措辞）：它不在首条。
  结论没变（语料目录不能叫 `data`），但那句话当时不带判据——复判据 `grep -n "^data/" .gitignore`。
- **解析器第一版的报错指错方向**：第一版按 `_META_PREFIX` 的长度切前缀，把 `文档编号` 四个字
  一起切掉了，于是抛的是「标签不在 (文档编号, 版本, 生效日期, 归口部门)」——
  红话把读者指向「这份文件的元数据写错了」，而真因是我少切了四个字符。
  现在两端只剥 `**`，那段教训留在 `_parse_meta_line` 的注释里。
- **差一点把 `README.md` 一起抄进目录**：它也是 `.md`，抄进来就会撞清单的 surplus 检查
  （`test_an_unlisted_extra_file_is_named_as_surplus` 正是这一族的形状）。这条不算被否证的句子，
  记在这里是因为「抄一个目录」这个动作默认连 README 一起抄，而挡住它的是本格自己写的用例。
- **格 0/1 第 5 槽那两句「替代品不进仓」与「一次提交里同时可见」都翻给了现量**：
  前一句——标注表今天**在仓里**（`POLICY_CASES` 是可机读的那一份，本册第 1 槽），
  「已删且替代品不进仓」这个判词在本格结束时不再成立；
  后一句——`docs/QA.md` 不是我在抄进来的同一发提交里删的，用户那发 `a41a478` 提前把它删了，
  于是那句押下来的「先抄后删、同批可见」**没有发生**，仓里两边都没有那十二行的窗口真实存在过
 （从 `a41a478` 到本发提交）。教训的形状值得记一句：那条押注只约束**我自己**的提交次序，
  而删除是一次**任何人都能先做**的动作——用次序挡一个不受自己单方控制的窗口，等于没挡。

### 5. 未验 / 在册（别读成已验）

- **零 ingest**：这十份今天只被读进内存并做了指纹，**没走 parsing / chunking / indexing，
  没有一行进过 Milvus**。所以本格不产出任何检索数字——块数、token 分布、recall 全部归格 5。
- **没钉 `dataset_sha256`**：`build_policy_dataset` 的 resolver 坐标是测试里假造的整数，
  钉它等于把「假坐标」冻成基线。本格钉的是 `corpus_fingerprint`（只吃十篇正文）。
  真 resolver 下的 `dataset_sha256` 要等格 5 装配那一刻再定，且属「人审方向后整表重抄」那一族
  （同 `EVAL_GOLDEN_REVISION` 的两档钉法）。
- **`docs/data/` 故意留在盘上但不入库**：它是出处锚，`diff -r` 那条判据要靠它才跑得起来。
  它在 `.gitignore` 射程内，**换一台机器就没了**——届时第 2 槽那条出处判据不可复现，
  只剩 `test_the_fingerprint_literal_is_pinned` 一枚锚。这是有意的取舍，不是遗漏。
- **标注表的仓内唯一落点现在是 `POLICY_CASES`**：根目录 `docs/QA.md` 已由用户删除，
  仓内不再有第二份 markdown 版。这是「一个真值源」的结果，**不等于「文档已同步」**——
  README 那「建议测试方向」八条今天没有任何闸逐条对拍，`docs/api.md` 与 `rules/*.md` 也不提它。
- **qa-11 的建模是选择不是事实**：`RefusalReason` 没有「相关但没写这件事」那一档，
  所以它被建成 key-point 用例 + `refusal_probe` 标记而不是 `expected_refusal`。
  若将来给 `RefusalReason` 增一档（那会连带改分派表与既有拒答用例），这条要重判。
- **`build_policy_dataset` 今天零生产调用方**：判据 `grep -rn "build_policy_dataset" src` →
  只有定义处与 `__all__`。它的第一个调用点在格 5 的探针里，故「两族共用一个解析器」那条口径
  目前只到**替身级**。
- **抄录集的字符集与分块没验**：十份是中文正文 + 全角标点 + 全角竖线分隔符，
  而 `MIN_DOC_BYTES / MAX_DOC_BYTES` 挡的是单份文件形状，不是切分产物；
  真正「切出多少块、块里有没有把元数据行切成孤立一块」是格 5 的第一发读数。
- `docs/progress/测试用户.md` 的处置与 push 风险沿用格 3 第 5 槽末条，本格无新读数；
  本册每格提交仍必须带显式 pathspec。**一枚不是我改的树上产物，提交时自己消失了**：
  本格测量中途 `resume/project-roadmap.md` 首行多出一个空行（`git diff` 一行，不是我改的），
  到落笔这一发它已与 HEAD 一致（`git diff HEAD -- resume/project-roadmap.md` 空）。
  来源未追——但「工作树里会出现不由我产生、也会自行消失的改动」这条事实值得记：
  它意味着显式 pathspec 不只是防误扫，也是防**把别人的未定改动冻进我的提交**。
- 不写步序、不写预计行数 / 字节数 / 完成百分比（A'-3g 已现量否证过一次「70%」这种不带判据的数）。
  本格第 1、2 槽出现的字节数与用例数**全部带判据命令**，是现量读数不是预计。
- 不写端点总数（步 Z 的口径）。
- 不重复 `rules/*.md` 与 `docs/api.md` 的口径，只挂指针——同一个口径的真值只允许有一处。

## 真嵌入基线探针与第一组数字（2026-12-19，#23 的格 5）

本格第一次把抄录集十篇打进**真上游嵌入**并量出一组检索数。交出来的东西分两件，第二件比第一件有用：
一组可复现的基线数，和一句**结构性解释**——staff 十二发的四指标齐饱和在 1.0，那不是向量分辨力的证据，
而是 `CANDIDATE_WIDTH=50` 对索引 56 行的窗口覆盖率（50/56 ≈ 89%）。
探针口径（两档派生、一次只换两个变量、集合非空退 2、指标无证据渲染成 `-`、清理侧那条）
已进 `.claude/rules/evaluation.md`，本册只记读数、判据与被现量否证的句子。

### 1. 交付清单

- **`src/kb/tools/retrieval_baseline_read.py`**（现量 590 行，新）：常量、frozen 值对象、四枚指标
  （`recall / hit / mrr / ndcg`，`ROUND_DIGITS=4`）、`exit_code_for` 的三态判定、报告渲染。
  **不 import 通路层**，所以判定层可以离线钉（拆分方向与 `probe_chat_read` / `probe_first_token_read` 一致）。
- **`src/kb/tools/probe_retrieval_baseline.py`**（现量 962 行，新）：通路 + CLI。真 `BailianEmbedder`、
  真 `vectorize_version` 写索引、真 `retrieve_by_text` 读、一次性文件 SQLite + 一次性 Milvus Lite 目录、
  `--run` 确认旗标、`--keep-scratch`、`_drop_scratch`、退 0/1/2。**全仓第四枚提交点在这里**
  （`seed_world` 尾部唯一一处 `session.commit()`）。
- **`tests/test_tools_probe_retrieval_baseline.py`**（现量 1019 行，**93 发**）。
- **`tests/test_app.py`**：`_COMMIT_QUOTA` 加第四键，并把那道闸改名
  `test_the_commit_sites_are_exactly_the_four_adjudicated_ones`——原名点名「两处」，加键之后那个名字就是假话。
- 旧名与旧列举的活引用同步四处：`src/kb/core/db_sync.py`（决定 4 那段）、`src/kb/services/auth/__init__.py`、
  `CLAUDE.md` 规矩 5（三格列举改四格）、`resume/project-analysis.md` 与 `resume/technical-highlights.md`
  （同一句三格列举，各一处）。
- **`.claude/rules/http-entry.md`**：第四枚提交点的完整理由一节，另两处旧句就地收窄
  （「`_COMMIT_QUOTA` 那两处配额未改也未红」加范围限定并指向「问答流式端点」；步 Q 那句「仍是两格」
  改成带时点的叙述——那一步交付时确实是两格，之后两次加键都不在那族通路上）。
- **`.claude/rules/evaluation.md`**：本格探针的六条口径 + 清理侧那一条（挂在「世界是一次性的，
  且『集合非空』是退 2 而不是警告」bullet 末）。

### 2. 判据与现量（每条都跑过）

- 本文件 `uv run pytest tests/test_tools_probe_retrieval_baseline.py -q --no-cov` → **93 passed**。
  scoped 覆盖 `--cov=src/kb/tools` → `probe_retrieval_baseline.py` **363 句缺 8 / 98%**、
  `retrieval_baseline_read.py` **276 句缺 1 / 99%**。未覆盖的九行**按形状点名，不写行号**（规矩 25）：
  蓝图表重名 `case_id` 那两行（拼消息 + 抛）、`--collection` 写进 `overrides` 那一行、语料加载失败的
  `except` 两支、空语料目录那一句、`prepare` 的返回尾、`__main__` 守卫，以及读数层
  `first_hit_rank` 的 `return None`——staff 十二发全部首名命中，于是「首名不在场回 `None` 而不是 0」
  这句话在替身级**没有用例锚**，只有 docstring。
- `make lint` → All checks passed；`uv run ruff format --check`（只点本次六个文件）→ **6 files already formatted**；
  `make type` → **Success: no issues found in 206 source files**。
- **三通真跑**（一次性运行器把 `.env` 的键搬进进程环境；runner 在 `/tmp`，不进仓，绝不打印任何值）：
  08:48:59 / 08:51:12 / 08:52:30 UTC，三通**退出码都是 0**；后两通除时间戳那一行**逐字相同**
  （判据 `diff <(grep -v '^- 时间' run2) <(grep -v '^- 时间' run3)` → 空），报告 49 行
  （判据 `grep -c . run3` → 49）。
- 报告头读数：后端 `milvus-lite`、集合 `kb_chunks`、模型 `qwen3.7-text-embedding` **1024 维**、
  语料 10 篇、**落库 56 块 / 索引回读 56 行**（规矩 12 的那两个数在这一格相等）、
  指纹 语料 `94927eb667c6` / 数据集 `7637f10a509f`。VERDICT `OK` —「两档结构判据齐备，逐用例数可作基线」。
- staff 逐用例：`k=5`、召回恒 5、**dense 恒 50**、sparse 31–50（qa-03 是 32、qa-07 是 31 最低）、
  融合 51–56、**收权丢恒 0**、命中 1（qa-04 与 qa-07 各 2，恰是格 4 钉的那两枚跨文档用例）、首名恒 1、
  四指标全 1.0。末节「没召回到哪些期望证据」= **无**。
- blind 十二发：召回 0 / dense 0 / sparse 0 / 收权丢 0 / **禁格中 0**（禁格数恒 1，
  qa-04-blind 与 qa-07-blind 是 2）。汇总行那一档四指标是 `-` 而不是 0——无期望证据的用例不进均值。
- **库侧独立核对**（只读第二连接，跑在 run1 用 `--keep-scratch` 留下的目录上）：`chunk` **56 行**在另一进程里
  可见 ⇒ 那一处提交真提交了；`acl_grant` **0 行**而 `document_acl` **20 行**（十篇 × `department:2` + `user:1`，
  `source='level'`）⇒ **blind 的空来自文档级 ACL 物化，不来自任何一条显式授权**。
- 变异五发，逐发改、逐发还原（还原后 `shasum -a 256` 两份文件与改前逐字一致，复跑回 93 passed）：

  | 变异 | 改哪一处 | 读数 | 红在哪 |
  |---|---|---|---|
  | M1 | 读数层 `if leaked:` 改成恒不成立 | 1 failed / 92 passed | `test_a_blind_row_that_still_recalls_leaks` |
  | M2 | `exit_code_for` 恒退 0 | 4 failed / 89 passed | 退码语义、`main` 打印报告与退码、`--keep-scratch`、种失败落 `REJECTED` 四发 |
  | M3 | 探针的两档保护改成恒不成立 | 1 failed / 92 passed | `test_a_second_staff_identity_breaks_the_two_tier_premise` |
  | M4 | 探针 `session.commit()` → `session.flush()` | 1 failed / **115 passed**（两文件同跑） | **只有 `tests/test_app.py::test_the_commit_sites_are_exactly_the_four_adjudicated_ones`** |
  | M5 | 集合占位读去掉 `consistency_level=` | 1 failed / 115 passed | `test_collection_is_occupied_reads_three_shapes` |

  **M4 是本格最想要的一发读数**：93 发行为用例对「提交还是就地 flush」**全不敏感**（同一个 Session 里
  未提交的行本来就看得见），拦住它的只有那张按 AST 数 `.commit()` 的配额表。这条把「提交点数量由表钉、
  不由行为钉」从推理变成读数。M5 是规矩 13 的另一半：`Strong` 在 **Lite 上**也被 kwargs 结构断言钉住，
  不是只有服务端才管得住——而它红的那一发读的是三种集合形状，不是召回行为。

### 3. 基线读数（独占工作树，`make test-cov` 两通 + 不带 cov 一通）

- 终树 `make test-cov` 两通**逐字相同**：**6467 passed / 28 skipped / 140 warnings**，
  TOTAL **16838 句缺 385 / 98%**；耗时 **176.73s → 187.21s**。差 10.5s 而计数一字不变，
  规矩 24 那句「秒数永远不是常数」再添一读。
- 同一棵终树不带 `--cov` 那一通（`make test`，全库范围）：**6467 passed / 28 skipped / 86 warnings in 147.71s**。
  **86 与 140 不可比**——差额是 coverage 改变对象回收时机多出的 `ResourceWarning`；跨命令比那两个数
  就是比一套没定义的口径。passed 与 skip 在两通里守恒，这一格**可以**比。
- 中途还量过一通 **6465 / 28 / 86**：它落在补 `_drop_scratch` 两发**之前**，登记的是终树这一通。
  这正是规矩 24 的立项理由——改动落在测量中途，读数是「改动前那棵树」的。
- 与格 4（**6374 / 28 / 139**，TOTAL 16199 缺 **376**）比：**+93 passed**（恰等于本格新文件的用例枚数）、
  skip 守恒、句数 **+639**、缺句 **+9**、warnings 139 → 140。可比的前提三条相同：同命令、同带 `--cov`、
  同全库范围。缺句 +9 与第 2 槽那九行**按模块对上**（探针侧八 + 读数层侧一），不做更细分解。
- 两通 cov 期间 `src/` 一字未动：五发变异全部在第一通之前完成并还原，第 2 槽的复跑也在通外；
  三通跑完后 `git status --porcelain` 仍是同一份八改三新的清单。

### 4. 本格写下又被现量否证的句子

- **「staff 四指标全 1.0 ⇒ 真向量把语义分辨出来了」**：被结构否证。dense 恒 50 而索引只有 56 行，
  融合交回 51–56 行 ⇒ 期望证据只要真落进库里就必然出现在交付列里。**这组数是回归哨兵，不是分辨力证据**。
  要分辨力得先把候选宽度收到远小于库容，那是独立一格，且改数要同时想起
  `services/retrieval/config.py` 与 `evaluation` 那两侧的常数（`rules/indexing.md` 的读侧一节）。
- **「blind 全 0 挡住的是越权，因为 `acl_grant` 里有一条拒绝行」**：现量 `acl_grant=0`。拦下它的是
  `materialize_document_acl` 按 `acl_level=DEPARTMENT` 物化出的主体集。连带一句要写清：
  「一次成功的收权」与「压根没授过权」在这一格**同形**，所以 blind 那一档**不证收权通路**，
  只证过滤谓词生效。
- **「跑完临时目录就没了」**：三通里两通在 `rmtree` 之后留下 `milvus.db/collections/<集合>` 空壳，
  而同一份代码写的最小复现又清得干净 ⇒ **成因未定**。已按规矩 10 交最小修复
  （`_drop_scratch` 清不干净就在 stderr 点名）加两发用例
  （`test_dropping_a_scratch_dir_that_refuses_to_go_is_said_out_loud` 与它的静默对照格），
  但那修的是**可见性不是残留**——「跑完就没了」在本格仍是意图，不是事实。
- **「嵌入文本 68 段」**（我第一版的算术，把 blind 那 12 发算成不付 query embedding）：
  读 `services/retrieval/ask.py:retrieve_by_text` 否证——`embed_query` 排在主体集判定**之前**，
  blind 十二发照付。段数因此是 **80 = 56 块 + 24 问句**。且它是**代码构造读数**而非计数器读数：
  探针没接请求计数，**RPC 数至今未量**。
- **「全仓的写边界仍然只有应用侧那两处」**（写在 `core/db_sync.py` 决定 4 里）：与 `workers/` 那四处正面冲突，
  就地降范围成「那枚探针造的是临时世界里的一次性事件……登记它是为了让『多了一处写边界』这件事**看得见**，
  不是为了让它合法」。
- **「给第四格登记就等于承认它合法」**：不是。登记只让它可见，配额**各给 1 不给 2**，
  且工具那一格**不继承给整族探针**——将来第二枚探针再要提交点，仍是重新裁决一次，不是引用这张表。
- **两处为长度牺牲精确的自纠**：`tests/test_app.py` 那道闸的 docstring 首句我第一版压成
  「HTTP 两处 + 一次性 CLI 两处」，它把入口 CLI 与工具 CLI 混成一族（前置完全不同：一个要 `tenant` 表，
  一个要真上游凭据），改回「HTTP 两处 + 入口 CLI 一处 + 评测探针一处」；`ruff` 先炸出两枚 E501
  （一条长指针行、一句超长 docstring），修完再炸出三枚（两枚未启用的 `# noqa: SLF001`、
  新用例签名行超长）——**修 lint 的第二轮比第一轮多一条**，这种债只能现量收，不能凭「改过了」推断。

### 5. 未验 / 在册（别读成已验）

- **后端是 Lite，不是服务端**：这组数一字不顶替 `*_server.py` 那一档。BM25 的 IDF 在 Lite 上按段内统计，
  真服务端另有口径（`rules/vectorstore.md`），所以「sparse 31–50」这个分布本身可能换后端就变。
  格 6（agent 链真环境档）不覆盖它——那是另一条链的另一组数。
- **不含真重排**（`reranker=None` ⇒ 恒等）、四常数默认（`RRF_K=60` / `CANDIDATE_WIDTH=50` /
  `HNSW_EF_SEARCH=64`）、`profile=None`。**一次只换两个变量**（embedder、语料），报告口径段明写这三条；
  读那四个 1.0 时必须连着这句话读。
- **`dataset_sha256` 未钉字面值**：`7637f10a509f` 只出现在报告里。它含真 resolver 坐标，而坐标取决于
  一次性库的自增次序，钉它等于把一次落库次序冻成基线。钉的仍是 `corpus_fingerprint`
  （`test_the_fingerprint_literal_is_pinned`，格 4）。抬 `dataset_sha256` 属「人审方向后整表重抄」那一族
  （同 `EVAL_GOLDEN_REVISION` 的两档钉法）。
- **退 2 的两支没有 CLI 真读数**（`MILVUS_URI` 非空而未给 `--collection`、集合非空）：只有替身级用例。
  三通全是退 0，也就是这两支的形状**从没在真环境上撞过**——「前置不齐会说清欠哪一样」这句话仍靠离线钉。
- **两档身份，第三档零覆盖**（承格 4 那条）：同部门不同库、同库不同部门这一族区别今天造不出来，
  所以本格不产出任何「权限粒度」的证据。
- **凭据与端点是这批数的一部分**：`.env` 只有 4 枚键（runner 现量 `MILVUS_URI` 空，
  `EMBEDDING_MODEL` / `EMBEDDING_DIM` / `EMBEDDING_BATCH_SIZE` 未写），所以模型名、维度、base_url
  取的全是 `Settings` 默认。这批数对应**进程环境里那一把 key**（长度 117，值从未打印进任何输出）。
  换 key 或换端点后这四个指标**不可与本作差分**——基线的可比性以「同一把 key + 同一个默认端点」为前提，
  而这个前提今天**没有写进任何闸**。
- **56 行是十篇各 v1 一次灌入的形状**，不是 reconcile 之后的稳态；`收权丢恒 0` 因为它压根没做撤销动作。
  规矩 13 那个撤销可见性窗口在这组数里是**缺席**的，别把它读成「窗口不影响召回」。
- **`docs/progress.md` 索引行从 #23 起连续五格未更新**（格 0/1、格 2、格 3、格 4、本格）：每格的 canonical
  都在本册，索引行目前只到 #22。补它归**格 7 文档闭环**，登记在此是为了别把「索引没写」读成「没做」。
- `docs/progress/测试用户.md` 的处置与 push 风险沿用格 3 第 5 槽末条，本格无新读数；
  本发提交仍带显式 pathspec（工作树里那三份新增 + 八份修改，逐一命名）。
- 不写步序、不写预计行数 / 字节数 / 完成百分比；第 1、2、3 槽出现的行数、句数、用例数、警告数
  **全部带判据命令与范围**，是现量读数不是预计。不写端点总数（步 Z 的口径）；
  不重复 `rules/*.md` 的口径，只挂指针。

## agent 链在真 MySQL 上端到端（2026-12-19，#23 的格 6-A）

路线图任务 2 第 4 小格的两半之一（另一半 `*_server.py` 见下一节，未交付）。这一格补的是
`resume/project-roadmap.md` 短板 3 那句「`*_mysql.py` / `*_server.py` 两族今天对 agent 链全是空白」的**前一半**：
`tests/test_api_agent_mysql.py` 从此是 agent 链在真 MySQL 8.4 上的第一档端到端读数。
它量的**不是**「agent 答得好不好」也不是「界面到没到真栈」，而是三件只有真库给得出的方言事实——
**跨物理连接的提交与回滚**（HTTP 侧那处答案线程的提交点第一次在 InnoDB 上被第二根连接读到）、
`audit_log.detail` 落**真 `json` 列**（嵌套 map 与空数组在替身级兜得住的那些写歪，在这里会露形），
以及**外键真的在执行**（`SET NULL` 的级联形状 vs SQLite 替身夹具根本不开 `PRAGMA foreign_keys`）。
链路本体口径、四道闸、`record_tool_traces` 的提交时点取舍 canonical 在
`.claude/rules/agent.md` 与 `api/chat.py` 模块头，本册只记读数、判据与被现量否证的句子。

### 1. 交付清单

- **`tests/test_api_agent_mysql.py`**（现量 599 行、**5 发**；判据 `grep -c '^def test_' tests/test_api_agent_mysql.py`）：
  模块级 `pytestmark = integration` + 文件级 `RUN_INTEGRATION != "1"` 跳过（沿用既有 `_mysql.py` 那族形状，
  **不走 `server_gate.module_gate`**——那是 `*_server.py` 唯一的门控，两族前置不同）；
  模块级 `engine` 夹具（跑 `alembic upgrade head`，`database` 为空串或主库 `kb` 时直接 skip）+
  函数级 `world` 夹具（先擦后建、退出再擦，擦表清单 `_WIPE_TABLES` 现量 **13 张** 加 `tenant` 单独一句，
  判据 `awk '/^_WIPE_TABLES = \(/{f=1;next} /^\)/{f=0} f && /^    "/{c++} END{print c+0}' tests/test_api_agent_mysql.py`）；
  五发是：五行在第二根连接上可见、嵌套 detail 落真 `json` 列、答案失败时已 flush 的审计行到不了别的连接、
  硬删 actor 走 `SET NULL` 保住那两行、SQLite 对照格留住悬空 `actor_id`。
- **零 `src/` 改动、零迁移、零新依赖、零新注入缝**。`create_app(session_factory=…)` 一直是它的第二个
  形参——这一格没有给装配面添任何新东西，只加了一个**消费者**，而且它是**第一份**经 HTTP 打真库的
  `*_mysql.py`（现量判据 `grep -ln 'create_app(' tests/*_mysql.py` → 本文件一枚命中）。我第一版把这句
  写成了「已有四份在调它」，被自己的判据当场否证，见第 4 槽第二条。
- **连带改了五处假话**（改文档不改代码，与代码同批提交）。按规矩 25 只给**路径 / 小节名**，不复举被否证的
  句子（复举就是让复扫的 grep 抓到更正自己）：四份邻居 `*_mysql.py` 的模块 docstring——
  `tests/test_api_jobs_mysql.py`、`tests/test_api_documents_list_mysql.py`、
  `tests/test_api_documents_delete_mysql.py`、`tests/test_api_documents_detail_mysql.py`——
  各有一句把「本档不打 HTTP」归因成一个**不存在的装配缺口**；同一说法在
  `.claude/rules/http-entry.md`「作业进度读端」一节步 W 那一格里也有一句。
  五处更正只摘掉「做不到」那一半，**保留原判断**（不打 HTTP 是取舍：断言住在结果处理器与方言上，
  换入口不换取新事实）。`docs/progress/p6-round4.md` 与 `p6-round5.md` 的同款句子**不改**——
  那是带日期的冻结台账（规矩 25 的例外），改它等于用今天的读数重写昨天的结论。
  复扫读数见第 2 槽「五处假话的复扫」，方法与它抓到的一发方法错判见第 4 槽第二、三条。
- **零门控表同步**（与 6-B 恰好相反，这个不对称值得记下）：`*_mysql.py` 那档在
  `tests/test_server_gate.py` 里唯一的结构锚是 `test_each_prerequisite_suffix_has_files` 的**后缀**参数化，
  它钉的是「登记过的后缀真有文件」而不是名单，所以新增一发不必改表；
  `EXPECTED_SERVER_MODULES` 只点名 `*_server.py`（现量五枚，判据 `grep -A 6 '^EXPECTED_SERVER_MODULES' tests/test_server_gate.py`）。
  `*_mysql.py` 档的文件数：`ls tests/*_mysql.py | wc -l` → **19**（本格是第 19 份，此前 18）。
- 锚的复用不是新建：跨连接可见性这条性质住在 `tests/mysql_race_support.py:mysql8_engine`——它由 env 造
  `Settings()` 且带 **NullPool**，所以每一次 `engine.connect()` 都是**另一根物理连接**。
  「第二根连接」在这一档不是修辞而是该夹具的既有形状，本格一个新 helper 都没往里加。

### 2. 判据与现量（每条都跑过，跑在终树上）

- **真库通**：`RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_DATABASE=kb_p7r4 MYSQL_USER=<容器用户> uv run pytest tests/test_api_agent_mysql.py -q --no-cov`
  → **5 passed in 8.05s**；同一棵终树稍早另一通 **5 passed in 5.54s**，计数一字不变、秒数差 2.5s
  （规矩 24「秒数永远不是常数」再添一读）。口令只由 `docker exec kb-mysql sh -c 'printenv MYSQL_PASSWORD'`
  在赋值右侧取用，**从未打印**。
- 前置是既有那一条，**不需要 `make bootstrap` 也不需要起进程**：主栈 `kb-mysql` `Up 32 hours (healthy)`、
  既有 scratch 库 `kb_p7r4`（`alembic_version` 现量 head `0007_auth_session`，升库形状复核判据在 `CLAUDE.md`
  「仍在后面」第一节）。夹具自己会 `alembic upgrade head`，且显式拒绝跑在主库 `kb` 上。
- **反证甲**（不带 `RUN_INTEGRATION`）：`uv run pytest tests/test_api_agent_mysql.py -q --no-cov -rs`
  → **1 skipped in 2.38s**，skip 话术点名两样前置（旗标 + 「`MYSQL_*` 指得到一个真 MySQL」）——
  是 skip 不是红，符合 `_mysql.py` 那档的形状（对照 6-B 的 `*_server.py`：旗标在而前置空白是**导入期抛**）。
- **反证乙**（`RUN_INTEGRATION=1 MYSQL_PORT=1`，凭据照给）：**`1 passed, 4 errors in 2.55s`**，
  红话 `sqlalchemy.exc.OperationalError: (pymysql.err.OperationalError) (2003, "Can't connect to MySQL server on '127.0.0.1' ([Errno 61] Connection refused)")`。
  四发 error 就是四发碰真库的，**那 1 passed 是刻意不碰库的 SQLite 对照格**（下一节记这条如何否证了我自己的预期）。
- 门控档与邻居：`uv run pytest tests/test_server_gate.py -q --no-cov` → **32 passed**（它的后缀参数化覆盖到新文件）；
  `uv run pytest tests/test_api_agent.py tests/test_api_chat.py tests/test_api_agent_mysql.py -q --no-cov`
  → **45 passed, 1 skipped**（skip 那一发就是无旗标通里的本档，**不是**新文件与邻居互相污染）。
- `uv run ruff check tests/test_api_agent_mysql.py` → All checks passed；
  `uv run ruff format --check`（只点本文件）→ **1 file already formatted**。
  `make type` 一字未动，但**它的绿不覆盖这一格**（见第 4 槽末条）。
- **一次 agent 问答在真库上是五行**：1 行 `qa_session` + 2 行 `qa_message` + 2 行 `audit_log`。
  两行审计的 `id` 是 29 / 30，`detail` 里的 `step` 是 1 / 2 且**同序**（排序键只认 `detail["step"]`，
  `created_at` 只到秒——同批两行在时间戳上不可分序，这是 `rules/agent.md` 既有口径第一次有真库样本）。
  detail 逐字：
  `{"ok": true, "step": 1, "codes": [], "call_id": "call-kb", "arguments": {"query": "<masked:12 chars>"}, "elapsed_ms": 5}`
  与 `{"ok": true, "step": 2, "codes": ["business_data_simulated"], "call_id": "call-expense", "arguments": {"period": "2026-12"}, "elapsed_ms": 0}`。
  整轮墙钟 0.091s；终帧账读数 `is_degraded=true` / `degraded_codes=business_data_simulated` /
  `citations_count=2` / `tokens_input` 与 `tokens_output` **为 NULL**（替身 chat 不报 usage，这不是回归）。
- **`audit_log.detail` 的 JSON 列语义**（只有真 MySQL 给得出，五件一起看才算数）：
  `information_schema.columns` 的 `data_type` 与 `column_type` 都是 **`json`**；
  `json_type(json_extract(detail,'$.codes'))` 两行都回 **`ARRAY`**，而第一行那个是**空数组**（不是 NULL）；
  `json_unquote(json_extract(detail,'$.arguments.query'))` 回的是**脱敏后的串**
  （`<masked:12 chars>` ⇒ 「脱敏发生在构造那一刻，不在列上」这条既有口径在真列上成立）；
  `$.arguments.period` 回 `2026-12`（中文与 `-` 在 `utf8mb4_0900_ai_ci` 上往返无损，同一发用例另有一格钉正文）。
  空数组 vs NULL 那一格正是 `rules/evaluation.md` 记过的「SQLite 兜得住漏带 list 的写侧」的反面：
  这类 bug 在替身级结构上不可能被发现。
- **外键真的在执行**：`information_schema.referential_constraints.delete_rule` 回 **`SET NULL`**；
  硬删 actor 后 `audit_log` 与 `qa_message` 那两行**仍在**、`actor_id` 变 NULL（连带读数一枚：
  `qa_session.owner_id` 同步被抹平）。同一形状在 SQLite 档里**故意不复现**——对照格量到的是
  悬空 `actor_id` 被原样留着，因为本仓替身级夹具**没开** `PRAGMA foreign_keys`
  （现量方 `tests/test_roster_support.py::test_roster_support_engines_do_not_enforce_sqlite_foreign_keys`）。
  **两档因此是两个命题**，别把「替身级也留住了行」读成「外键行为一致」。
- **回滚在真 InnoDB 上带走了全部轨迹**：注入答案行 INSERT 失败后，帧序是 `["meta","error"]`（**无 delta 无 done**）、
  错误帧 `code="internal_error"`、哨兵串不外泄，`(qa_session, qa_message)` 计数 **(0, 0)**，
  且**第二根连接**读到的 `audit_log` 行数为零。这把「审计随答案同批提交、回滚把轨迹一起带走」
  （`api/chat.py` 模块头第五节第二条）从推理变成真库读数——它是格 3 那条「契约不再是空话」的对账。
- **五处假话的复扫（判据按被否证的句子字面量，两条各跑一次）**：
  `grep -rln "没有接真 MySQL 的[缝]" docs README.md tests src .claude CLAUDE.md` 与同形的
  `grep -rln "本轮没有这个[缝]\|第二套注[入]" …` ⇒ **活文档各 0**，全库各 1 枚命中且**都落在冻结台账**
  （前者 `docs/progress/p6-round5.md`、后者 `docs/progress/p6-round4.md`，规矩 25 的带日期快照例外）。
  **两条 pattern 里那一枚方括号是承重的，不是排版**：判据命令必须写在台账里（规矩 25「写计数债必须
  同时写判据命令」），而把被排除的字面量原样写进命令，台账自己就成了第一条命中——**第一版就是这么撞的**
  （当时甲条报出 `p6-round5.md` + `p8-round1.md` 两文件，那第二枚是复扫语句自己）。
  把一个字符换成字符类，命令照样可复现、散文不再自抓。这是「复举会让 grep 抓到更正」那条纪律的
  **第三变体**：前两变体是「别把原句抄进更正」与「别拿转述当 pattern」，这一条是
  **「连判据命令本体都要拆形」**——它是唯一一处「写判据」与「不复举」直接相撞的地方。
  更正自己**只用转述**（「归因成一个不存在的装配缺口」一类），所以这两条 grep 在改后的树上抓不到更正。
  残留一处要说明：转述里仍带 `create_app` 与「注入」两个词，**按词族宽匹配仍会抓到更正**——
  复扫因此只认这两条字面量，不认「提到 `create_app` 就算」。
- **缝一直在，假话在写下那天就是假的**（不是「后来变旧」）：
  `git log --oneline --format='%h %ad %s' --date=short -S 'session_factory' -- src/kb/main.py` 最早一格
  **1bf7ad7 2026-12-11**，而四处文件的新增日期是 `git log --format='%ad' --date=short --diff-filter=A`
  → jobs / list / detail **2026-12-14**、delete **2026-12-15**。三天的差距意味着那句话**从来没为真过**。
- 改后复跑（只点这五份文件，`--no-cov`）：`uv run pytest tests/test_api_jobs_mysql.py
  tests/test_api_documents_list_mysql.py tests/test_api_documents_delete_mysql.py
  tests/test_api_documents_detail_mysql.py tests/test_server_gate.py -q --no-cov` →
  **32 passed, 4 skipped**（4 skipped 就是那四份模块级闸，32 全住在 `test_server_gate.py`）；
  `uv run ruff format --check tests/test_api_*_mysql.py` → **7 files already formatted**。

### 3. 基线读数（**本格未跑全库基线**）

- **`make test-cov` 这一通用户中断，本格不登记全库数**。格 5 记下的 **6467 passed / 28 skipped / 140 warnings**
  与 TOTAL **16838 缺 385 / 98%** 在本格**一个字都不改**——那两通量的不是这一棵树（本档 5 发不在其中）。
  全库基线归**格 7**（它需要独占工作树）。
- 第 2 槽出现的数**全部带命令、带是否 `--cov`、带范围**（单文件 / 两文件 / 后缀 glob），且**都是 `--no-cov`**。
- **warnings 数本格未量**：三通都是 `--no-cov` 的单文件或两文件范围，换范围就换一个数，
  按规矩 24 不登记一个与格 5 的 140 / 86 不可比的数。

### 4. 本格写下又被现量否证的句子

- **「一次 agent 问答落下四行」**（我第一版的清单，漏数了 `qa_session` 本身——它把「消息 + 工具账」当成了整轮）：
  真库现量**五行**。这条否证改了代码不只改文档：那发用例的名字从 `..._four_rows_...` 换成
  `..._five_rows_...`，模块头三处措辞同步。判据 `grep -c '五行' tests/test_api_agent_mysql.py` → **6**，
  而余下唯一的「四行」住在正对照那句注释里（**它数的是另一件事**：那一发只数消息与工具账，
  因为它的判据就是那两组行）——把这句注释也一起「修正」成五行，就会把用例断的集合改错。
- **「`tests/` 里已有四份 `*_mysql.py` 在调 `create_app`，本格只是加了一个消费者」**：假，且是我在本格
  清单里写下的第一版原话。判据 `grep -ln 'create_app(' tests/*_mysql.py` 只有**本文件一枚**命中——
  那四份的模块 docstring 说的恰好是相反的事（「本档不打 HTTP」并归因于一个不存在的装配缺口）。
  于是这一句被自己的判据否证两次：它把**取舍**读成了**先例**。改成「本文件是第一份经 HTTP 打真库的
  `*_mysql.py`」，代价是同一格要多写五条更正（见第 1 槽第二条与第 2 槽末三条）。
  **这条否证的形状值得单独记**：它是「读邻居文件时只读了结论句、没读它给出的理由」的产物，
  而理由那一半恰好是假的——只读结论就能写出「别人也这么干过」。
- **「复扫的 grep 可以拿我自己写的更正当 pattern」**：假。第一版我按更正里的转述串去搜，结果是
  **抓到更正自己**，我据此判成规矩 25 那族「判据自污染」并回去把转述改得更绕。真正该搜的是
  **被否证的那句原话**——改跑原句字面量后，活文档 **0**、冻结台账各 1，那才是这条口径要求的读数。
  用转述当 pattern 有两重坏法：**误报**（更正自己进命中集，于是看起来像没改净）与
  **漏报**（原句字面量一次都没被搜过，改没改净根本不知道）。处方就一句：**判据锚在被否证的句子本体，
  不锚在更正对它的说法**；而更正那一侧要留的是转述，两侧凑齐才是一次可复现的复扫。
- **「复扫读数是活文档各 0」（第二版，已把 pattern 换成原句字面量之后）**：仍假。那一版命中的是
  `p6-round5.md` **与本台账自己**——因为判据命令是**写在这份台账里的**，命令里的 pattern 字面量就是
  被排除的形状，于是「把命令写进活文档」与「不复举」第一次直接相撞。处方是把 pattern 拆形
  （一枚字符类，见第 2 槽那条），拆完甲乙两条各回**1 枚冻结台账命中、活文档 0**。
  这是本仓「判据自污染」的**第三变体**，前两变体（别把原句抄进更正、别拿转述当 pattern）都已登记在上面，
  而这一变的坏法更安静：**它只在「命令与计数写在同一份活文档」时成立**，
  而「写计数债必须同时写判据命令」那条规矩恰恰在要求这么写。
- **「`audit_log` 在真库上零行，所以本档是它的第一个真库写者」**：假。登录那一族早就往那列写行
  （`tests/test_auth_mysql.py` 的审计格），所以这一档**不能**拿「表从 0 变 N」当证据。
  承重的那一句收窄成：同一轮里新写的那几行带的是**工具轨迹的 detail 形状**（嵌套 map + `codes` 数组），
  那是登录审计给不出的形状，也是唯一能钉「JSON 列」这件事的东西。
- **「`MYSQL_PORT=1` 那一通应该 5 发全 error」**：实际 **4 errors + 1 passed**。那 1 passed 是 SQLite 对照格，
  它不碰真库因此照跑。**这正是这一档最容易读错的一格**——把「有一发过了」读成「MySQL 还通了一半」，
  就恰好丢掉这一档最该交出的信息（哪些断言在真库上跑、哪些不是）。已按函数名把四枚 error 点名进
  模块 docstring 的「三处不进结论」末条，下一位不必重新发明。
- **「补一发超长工具名撞 1406」**（原计划第 6 发）：被既有形状闸否证，**因此没写**。
  `NAME_PATTERN = r"[a-z][a-z0-9_]{0,63}"` 的上界已经等于列宽，且 `tests/test_agent_gate.py`
  钉了 `"x" * 64` 那一发——越界名在注册期就被拒，结构上到不了 MySQL 的 1406。
  这一格不是漏写，是射程本来不在这。
- **「`make type` 绿，所以新文件类型干净」**：`make type` 跑的是 `mypy src`（判据 `grep -n '^type:' Makefile`），
  **tests 不在射程内**。本文件里那处可空 `actor_id` 的 `int()` 转换，是我单独对该文件跑 mypy 才看到的
  （其余命中都在既有夹具与桩件里，属基线，不动）。登记这条是因为它会反复出现：本仓所有测试文件的
  类型都没人量，「make type 通过」对它们一个字都不证。

### 5. 未验 / 在册（别读成已验）

- **不构成任何界面读数**：这一档是 `TestClient` + 真库，不经真浏览器也不经真进程栈。
  `CLAUDE.md` 那句「界面只到替身级」**不因本格改口**（与 2026-12-18/19 那两通真 MySQL 读数的同一限定）。
- **真 Milvus standalone 一字未碰**（`MILVUS_URI` 空 ⇒ 走 Lite）：agent 链在**服务端索引**上仍是空白，
  那是 6-B（`tests/test_agent_flow_server.py`，四样前置 + 两处表同步 + 固定管线对比读数），本格未交付。
  所以短板 3 那句话在本格之后要读成「两族白一族」，不是「两族齐」。
- **单请求，零并发**：死锁与交错整族仍只写判据未量（沿用第四、五轮同一裁决，**别读成「已排除」**）；
  本格也不主张任何吞吐数——那个 0.091s 是一发在本机回环上的墙钟，不是基线。
- **不建库也不删库**：夹具只在 `kb_p7r4` 里按租户擦 13 张表 + `tenant` 那一行，主库 `kb`
  （仍停在 `0001_initial`）由夹具显式 skip 保护。新建库仍需用户明说。
- **`feedback` 表仍零写者**、`audit_log` 仍**无读端**（阶段 2 任务 6 那一格）：本格让轨迹**落得下**，
  没让它**看得见**——「写了没人查」这笔债在本格之后依然成立。
- **`docs/progress.md` 索引行仍只到 #22**（格 0/1、格 2、格 3、格 4、格 5、本格连续六格未补）：
  补它归格 7 文档闭环，登记在此是为了别把「索引没写」读成「没做」。
- **在册未修的一处措辞债（本格刻意不扩大射程，登记在此）**：那四份邻居 `*_mysql.py` 的「跑法」段仍写着
  「库是本轮新建的 scratch `kb_p6r4` / `kb_p6r5`」一类带**「本轮」**的锚点句，而「本轮」在 P8 已改指称
  （同 `rules/http-entry.md`「散文不写端点总数」那一节步 Z 点名的「本轮锚点会随轮次推移改指称」同族）。
  修它要逐处考古「当时的本轮」是哪一轮并换成日期，**与格 6-A 的否证无关**，故不在本发提交里；
  归格 7 文档闭环一并处理。
- `docs/progress/测试用户.md` 的处置与 push 风险沿用格 3 第 5 槽末条，本格无新读数；
  本发提交带显式 pathspec，**逐一命名七份**（一份新增 + 六份修改：四份邻居 `*_mysql.py`、
  `.claude/rules/http-entry.md`、本台账），判据 `git status --porcelain` 现量的正是这七行且没有第八行。
- 不写步序、不写预计行数 / 字节数 / 完成百分比；第 1、2、3 槽出现的行数、句数、用例数**全部带判据命令与范围**，
  是现量读数不是预计。不写端点总数（步 Z 的口径）；不重复 `rules/*.md` 的口径，只挂指针。

## agent 链的真环境档（2026-12-19，#23 的格 6-B）

路线图任务 2 第 4 小格的另一半（前一格是 `tests/test_api_agent_mysql.py`，只把 MySQL 换成真库）。
这一格交的是**四样前置齐备的那一档**：真 MySQL + 真 RustFS + 真 Milvus standalone + 真百炼
（既做决策也做生成），并第一次让 agent 链与固定管线**在同一条链路上对跑**——验收要的就是那个对比
读数，因为「用了 LangGraph」在没有对照读数时只是一个形容词。三条口径 canonical 在
`.claude/rules/agent.md`（接线那一节末的新增段）与 `.claude/rules/evaluation.md`（门控对照表那一行），
本册只记读数、判据与被现量否证的句子。

### 1. 交付清单

- **`tests/test_agent_flow_server.py`**（新增；现量 696 行、**6 发**；判据
  `wc -l < tests/test_agent_flow_server.py` 与 `grep -c '^def test_' tests/test_agent_flow_server.py`）：
  走 `tests/server_gate.py:module_gate` 的四样前置（`milvus_uri` / `mysql_password` / `s3_access_key` /
  `dashscope_api_key` 全传，`skip_reason` 点名四样），**文件内零 `pytest.skip`**——那发结构断言按 AST
  禁它（判据 `grep -c 'pytest.skip\|importorskip' tests/test_agent_flow_server.py` → **0**）。
  共用件借 `tests/mainline_stack_support.py`（`CHAIN` / `upload` / `drain` / `index_rows` / `report` / `wipe`），
  自己的坐标只有两枚前缀：租户 slug `l1agentflow-*` 与集合 `l1agentflow_main`，且集合名是随
  `AGENT = sp.CHAIN.model_copy(update={"llm_model": …, "milvus_collection": …})` 那份副本带下去的
  ——EMBED 与 ACL 两跳因此也写进这个集合，`.env` 与主栈那个集合一个字都不碰。**零 `src/` 改动、
  零迁移、零新依赖、零新注入缝**，`compile(checkpointer=None)` 一字未动。
  六发各证：两链的帧形状分岔（不是数字分岔）、引用只能来自 agent 自己发过的那次 `kb_search`、
  每枚引用追得到真库活行 ∩ standalone 活行、真模型自己挑的工具名与参数脱敏、局外人档零证据、
  同一会话先 fixed 后 agent 仍只有一个落库点。
- **登记的两半一起改**（`rules/evaluation.md` 那句「两处都点名、都不写条数」）：
  `EXPECTED_SERVER_MODULES` 追加本档（判据 `grep -c '_server\.py",' tests/test_server_gate.py` → **6**），
  同文件那份「谁要四样齐」的字面量注释把新档并进点名（它原先只点名三份，漏了会让读者按那份注释
  数前置），对照表加一行，表下面那句「有两次真跑背书」改成**按日期点名**——那个「两次」是一笔
  每加一档就静默旧一格的计数债，趁这次一起还掉。
- **三条连带更正**：`rules/agent.md` 的「仍未跑的还有」那一格里摘掉真库 `audit_log` 写入那一条
  （它由前一格拿到读数、本格补上整链那一档），并在「已认的有损项」段后补一段 dated 的
  **两档互不顶替**说明（含 TTFB 那条量具限制）；`tests/test_api_agent_mysql.py` 模块头把对比读数那一档
  指向 `tests/test_api_agent_server.py`——那是一枚指向**永远不会存在的文件**的 forward reference，
  改成本档真名。判据 `grep -rn "test_api_agent_server" tests .claude` → **0**。

### 2. 判据与现量（每条都跑过，跑在终树上）

- 默认门禁（**没有** `RUN_INTEGRATION`）：
  `uv run pytest tests/test_server_gate.py tests/test_agent_flow_server.py tests/test_api_agent_mysql.py -q --no-cov -rs`
  → **32 passed / 2 skipped / 3.77s**。两行 skip 各有各的形状：本档由 `server_gate` 给（skip 话术把
  四样前置写全），前一档由文件级旗标给。**「旗标在而前置空白」那一支不在这里量**——它由
  `tests/test_server_gate.py` 自己那几发钉，本档不自建第二套门控。
- 真栈那一通（本机 `make up-local-stack KB_STACK_PREFIX=kbp8w` 起的隔离栈；MySQL 口 13348、
  RustFS 口 19040、Milvus 口 19540，凭据只在 `/tmp/kbp8w.env` 里、不进本文）：
  `RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=13348 S3_ENDPOINT=127.0.0.1:19040 MILVUS_URI=http://127.0.0.1:19540 uv run pytest tests/test_agent_flow_server.py -q --no-cov -rs -s`
  → **6 passed in 26.50s**。秒数只作现量读数（同一棵树复跑会差几十秒，不是常数也不是身份）。
- **对比读数**（验收要的那一格：同问句「单笔超过两千元的报销需要谁审批？」、同身份、两条链）：
  固定管线引用 **5** 条、降级码空、拒答 None、tokens **335 / 12**、墙钟 2178ms、正文 22 字符；
  agent 环引用 **5** 条、降级码空、拒答 None、tokens **371 / 12**、墙钟 3941ms、正文 22 字符、
  工具账 **1 行**（`kb_search`，step 1，`ok=true`）。
  这一通读出的不是「agent 更强」而是**它的价**：同一个答案，多烧 36 个输入 token、多一倍墙钟，
  产出逐字同长。要拿它讲「为什么要这张图」，得换一个固定管线一口答不完的多事实问句——本轮没有造。
- 局外人 agent 档：帧仍只有 `meta → done`、引用 **0**、拒答 `no_relevant_sources`、
  降级码 `kb_no_hits` + `steps_exhausted`、工具账 **3 行且全部 `ok=false`**、墙钟 2857ms。
- 混档：会话一行、四行消息序号 **0..3** 连续，第二问走 agent 档（工具账 1 行、引用 5 条、
  降级码空、墙钟 2420ms）。这一格证的是 `mode` 不改变**落库形状**。
- 引用追溯：标题 `差旅报销制度` 取自 MySQL `document.title`（不是索引字段），5 枚全部落在
  真库 chunk 行与 standalone 那 **11** 枚活行的交集里（`sp.report` 那句「本版本在 MySQL 侧共 11 块可引」）。
- 脱敏现量：真模型那一发的参数**逐字放行 0 枚**，其余遮成 `<masked:N chars>`——中文串不匹配
  `[A-Za-z0-9_-]{1,32}`；并断问句原文不出现在 `json.dumps(detail)` 里。
- **在册的登记缺口**（本格引入之前就有，不顺手补）：
  `for f in tests/*_server.py; do grep -q "\"$(basename "$f")\"," tests/test_server_gate.py || basename "$f"; done`
  → `test_api_acl_server.py` / `test_api_chat_server.py` / `test_api_search_server.py` 三份未登记。
  本格只登记自己这一份——把别人的档并进字面量是另一笔裁决（它会让那三份从此受「删掉要看得见」约束，
  而它们的作者没批过）。

### 3. 基线读数（**本格未跑全库基线**）

- **`make test-cov` 本格不跑**（用户在本轮已中断过一次那一通；它需要独占工作树，属**格 7**）。
  格 5 记下的 **6467 passed / 28 skipped / 140 warnings** 与 TOTAL 那行数在本格**一个字都不改**——
  那两通量的不是这一棵树（本档 6 发不在其中）。
- 第 2 槽的每个数都带命令、带是否 `--cov`、带范围，三通全是 `--no-cov`。
- **warnings 数本格未量**：单文件与三文件范围换一次就换一个数，按规矩 24 不登记一个与格 5 不可比的数。

### 4. 本格写下又被现量否证的句子

- **「引用数是两链的分岔证据」**（我的初稿把它写进断言，另配「正文不同」作旁证）：现量 **5 vs 5**、
  正文逐字同长。路线图警告过的那格假读数——「两条链引用数一模一样」——在这一发上**真的发生了**。
  于是分岔证据只剩两处**结构性**的：帧序（固定档 ≥1 枚 delta，agent 档**恰好** `meta → done` 零 delta）
  与审计行归属（agent 请求在 `audit_log` 里有工具账，同一张表上固定档请求零行）。
  引用数 / 降级码 / 墙钟 / tokens 一律只进 `sp.report`。**这条否证改了代码不只改文档**：
  第 1 格从「比数字」重写成「比形状 + 交读数」。
- **「非 200 不发 `x-request-id`，所以它可以当失败判别式」**：假，且我照它写过一发
  `assert not request_id`。入口给**每一个**响应都写这枚头（含 4xx / 5xx），因此它永远非空。
  那半个分支整块删掉，改在 `_ask` 里断 `status == 200` 并把帧表与尾三行带进红话——
  红的时候看得见模型回了什么，比一个恒真的头有用。
- **「这一档能顺手量出 TTFB / 首字延迟」**：两重否证叠在同一格上。工具侧：`TestClient` 取回的是
  **整截响应体**，没有逐帧时刻；被测侧：agent 档**压根不发 delta**，正文整段随 `done` 落地。
  所以两行墙钟不是「agent 慢在第一个 token」，只是整轮耗时。这条写进模块 docstring 与
  `rules/evaluation.md` 对照表下面，防止下一位把墙钟差读成流式体验差。
- **「新档不进 `EXPECTED_SERVER_MODULES` 会让那发结构断言当场红」**：假。那发只单向
  （登记过的名字必须有文件），**加**文件不红——**漏登记是静默的**。这正是 `rules/evaluation.md`
  里步 E' / F' 记过的形状在本格的复现，区别只是这次两半都当场写了。处方不变：**新增 `*_server.py`
  必须同时改字面量与对照表，不能靠门禁提醒**。
- **「局外人那条问句会一条工具都不发」**：假，现量**三发** `kb_search` 全部 `kb_no_hits`，
  然后才被 `steps_exhausted` 收口。撤权挡住的是**能查到什么**，不是**能不能发起查询**——
  于是一次越权问句要付三回 embedding + 三回决策。这是**成本事实**不是安全事实（零引用、零证据那条
  契约仍在），但初稿按「零条工具调用」写过分支，那些分支在真栈上是**空转**的：改成只报读数不断言。

### 5. 未验 / 在册（别读成已做）

- **真栈读数只到这台隔离栈**（`kbp8w` 前缀，本机 Docker）；主栈那台 MySQL 未跑本档，
  且本档**不建也不删库**（夹具只擦自己的 slug 与自己的集合）。隔离栈的 teardown 仍未做——
  容器与 `<前缀>_*` 卷还在本机，拆它是用户动作。
- **仍未跑**：agent 在**真流式**出口下的帧序与 delta（本仓 agent 档无 delta，固定管线有，两者
  从未在同一根流上比过）；常驻 worker 进程里 LangGraph 自己的执行器与线程 / 事件循环交叠；
  MCP 的 `initialize` 握手与 `tools/list_changed`；`tool_choice` 各取值；流式增量里非法 `arguments`
  的可见性。**按禁区明确不做**：HITL、断点续跑、checkpointer——「让 HTTP 走到这张图」与
  「给这张图加状态持久化」是两笔裁决，混进同一格会把三天的活变成两周。
- 前端仍只到替身级（`make test` 全绿对 `.vue` 零证据力）；限流与口令复杂度仍零机制；
  名册的改写 / 删除通路仍缺。逐条在册口径见 `CLAUDE.md`「现状」那一节，本册不重述。
- **`_REFUSALS` 那两档是本档射程内的全集**，不是全局拒答码集合；把它读成「agent 只会这两样拒」
  会漏掉固定管线那几档（`upstream_*` 一族），本档没有上游故障现场（真栈上故意打挂上游属另一格）。
- 本发提交带显式 pathspec，**逐一命名六份**（一份新增 `tests/test_agent_flow_server.py` +
  五份修改 `tests/test_server_gate.py`、`tests/test_api_agent_mysql.py`、
  `.claude/rules/evaluation.md`、`.claude/rules/agent.md`、本台账），判据 `git status --porcelain`
  现量的正是这几行且没有多余项（工作树里 `docs/progress/测试用户.md` 那一族不由本格带上）。

## 文档闭环与全库基线（2026-12-19，#23 的格 7）

阶段 1 的收口格。它不交付新能力，交付的是**别人能不能复跑**：`tests/` 里那批真库档的跑法口径
从「写死一枚 2026-12-19 起已不存在的库名」换成占位 + 指向一份真列表；`services/agent/ledger.py`
那条「生产里没有调用方」的 docstring 债清偿；然后是本轮第一次（也是唯一一次）**独占工作树的全库
基线两通**。零 `src/` 语句改动——唯一一处 `src/` 改动只动一份 docstring，被两通的 TOTAL 逐字不变
证实（下面第 3 槽）。

### 1. 交付清单

- **11 份 `tests/` 真库档的库名口径改口**（现量名单：`grep -rln "已在 head 的 scratch 库" tests/`
  → 11 行，逐条即下面这些）。分两种改法，不是一种：
  - **`test_api_documents_detail_mysql.py` 与 `test_api_documents_list_mysql.py`**：跑法段整段重写。
    原文把库名写成读数出处（P6 第五轮步 AA 新建的 `kb_p6r5`，2026-12-14），而那枚库**今天已不在
    主栈**（判据见下面第 4 槽那条），于是这句话进的不是它自己的名字而是**已收口台账里的一次读数**。
    新口径明写三件事：本文件**不建表也不迁移**、`MYSQL_DATABASE` 要指一枚**已在 head** 的库、
    在册清单与口径指向 `.claude/rules/environment.md`「主栈在册库清单」一节。
  - **另 9 份**（`test_api_acl_race_mysql.py`、`test_api_jobs_mysql.py`、`test_ingest_hop_race_mysql.py`、
    `test_ingest_dedupe_mysql.py`、`test_qanswer_records_mysql.py`、`test_worker_lease_mysql.py`、
    `test_worker_processes_mysql.py`、`test_api_documents_delete_mysql.py`、
    `test_api_documents_race_rustfs.py`）：只把库名那一格从取数处换成占位 `<已在 head 的 scratch 库>`，
    同一句指向补上。**没动它们各自的用例、夹具与断言**——本格改的全是 docstring 与注释里的跑法话术。
  - 复扫判据（换库名族整族，含活文档五处）：
    `grep -rn "MYSQL_DATABASE=kb_p6r" tests/ src/ docs/api.md README.md CLAUDE.md .claude/rules/*.md`
    → **0**。
- **`.claude/rules/environment.md` 新增「主栈在册库清单」一节**。它补的是 `CLAUDE.md` 里一处
  **假指针**（下面第 4 槽第一条）。新节内容：一条可复跑的 heredoc 判据（口令只从容器内环境变量取，
  不打印）、四枚在册库 2026-12-19 的 `alembic_version` 读数、以及三条口径——旧档里的库名是**取数
  出处**不是**前置条件**；**不为让旧句子成立去新建库**（新建库是用户动作）；新写的 `*_mysql.py`
  走自迁移 + 显式拒绝主库 `kb`。
- **`src/kb/services/agent/ledger.py` 一处 docstring 债清偿**（本格唯一 `src/` 改动，见开头那句）。
  原文「今天生产里还没有任何端点走 `record_tool_traces`，所以 commit 时点归调用方仍是契约而非既成
  事实」——格 3 把 `api/chat.py` 的 `mode="agent"` 接上后那句已为假，但**当时没同步这份**（它不在
  格 3 的射程清单里，那是台账里登记的漏，不是本格的漏）。新文三件事：调用方点名、接线侧的裁决
  （审计行随那次提交一起落、随 `_run_turn` 的回滚一起消失，取舍理由不变）、两枚钉它的用例名，
  canonical 指向 `.claude/rules/agent.md`。**沿革链留在 rules 那份里，本处不重抄**。
- **两通全库基线**（`make test-cov` 独占工作树 + 同树不带 `--cov` 那一通）。
- **登记而非清偿：`src/kb` 里裸「本轮」的 docstring 债**。判据三条，一条比一条窄：
  `grep -rn "本轮" src/kb --include='*.py' | wc -l` → **141**；同形换 `-rln` → **75** 份文件；
  再叠一层轮次/日期锚 `grep -rn "本轮" src/kb --include='*.py' | grep -cE "P[0-9]|2026-"` → **11**。
  **读法只有一种成立**：141 是「出现处数」，不是「141 句无锚」。把它读成后者会低估——真正按
  `kb-round-closure` 第 4 节要补锚的只有那 130 处与 11 处的差额，而这一格**不去逐处补**：
  补锚要读懂每句说的是哪一轮，那是独立一格的工作量，塞进收口格就会让收口格变成重写全仓。
  清单不落在本册（它会随每次编辑变旧且没有闸读），判据命令就是清单。

### 2. 判据与现量

- **通一（带覆盖率，独占工作树）**：命令 `make test-cov`（展开为
  `uv run pytest -q --cov=src/kb --cov-report=term-missing`），范围**全库**，退 **0**。
  摘要行 **6467 passed, 30 skipped, 141 warnings in 196.18s**；coverage 表
  **TOTAL 16838 句缺 385 / 98%**。
- **通二（不带覆盖率，同一棵树）**：命令 `uv run pytest -q`，范围**全库**，退 **0**。
  摘要行 **6467 passed, 30 skipped, 86 warnings in 168.42s**。
- **两通按规矩 24 不可比**：passed 与 skipped 逐字相同，warnings **141 vs 86，差 55**。
  这是本轮第一次拿到**自己仓里的成对读数**而不是复述那句话。差额按既有归因属 coverage 改变对象
  回收时机多出的 `ResourceWarning`——**这句在本格是继承来的解释，不是本格量出来的**：
  本格没有逐条 diff 两通的 warning 清单（第一通那份每文件计数清单留在 `/tmp`，第二通只留了摘要行）。
- **skip 分解**（判据 `grep -c '^SKIPPED' <日志>` 得 **29** 行，再把每行的方括号计数相加得 **30**；
  差一枚是因为其中一行写着 `[2]`）。新增的两枚点名：`tests/test_api_agent_mysql.py` 的模块级
  文件级 skip（那一行的文件名自己出现），以及 `tests/test_agent_flow_server.py` 经由
  `tests/server_gate.py:module_gate` 的那一枚（**摘要行里打印的是门控模块的名字，不是用例文件名**
  ——按文件名找它找不到，这是本轮读 skip 摘要第一次撞上的形状）。
  **登记一条抄录纪律**：那两行原文自带 pytest 印的「文件名 + 冒号 + 行号」形状，
  正是规矩 25 禁进活文档的那一种。本册只记文件名与门控函数名，**不复举原文那一段**。
- **为什么新增两档而 passed 不动**（三个事实，缺一个都推不出守恒）：
  1. 格 5 → HEAD 的已提交区间**零 `src/` 改动**：`git diff --stat 1db0033..HEAD -- src/` 无输出；
     本格的 `ledger.py` 改动**尚未提交**且只动 docstring。
  2. 两份新增都是**被门控**的档（`*_mysql.py` 与 `*_server.py`），默认通里只产 skip 不产 passed。
  3. `EXPECTED_SERVER_MODULES` 在 `tests/test_server_gate.py` 由**普通 for 循环**消费（判据
     `grep -n EXPECTED_SERVER_MODULES tests/test_server_gate.py` → 定义与循环各一处），
     **不是 parametrize**——登记一枚新档不增加 passed 数。
- **lint / type**（改完 `tests/` 那 11 份与 `ledger.py` 之后）：`make lint` → All checks passed!；
  `make type` → Success: no issues found in 206 source files。
- **库侧现量**（四枚 `alembic_version`，2026-12-19，主栈 `kb-mysql`）：head
  `0007_auth_session`（判据 `ls migrations/versions/*.py | wc -l` → 7）；`kb` 停在 `0001_initial`；
  `kb_p7r2` 停在 `0006_im_layer_removed`；`kb_p7r3` 与 `kb_p7r4` 在 head。
  隔离栈 `kbp8w-mysql` 只有它自带的 `kb`，在 head。**判据命令本体只写在
  `.claude/rules/environment.md` 那一节，本处不重抄**——重抄一份就有两根管子量同一件事，
  而其中任何一份改动时另一份静默变旧（规矩 25 的计数债那条同族）。
- **规矩 25 三形状复扫**（`.py:NN` / `.md:NN` / 裸 `:NNN` 三条同跑）。**真债 0 枚**，四类命中
  逐类归因：
  - `.py:NN`：全部指向 `.venv` 里已钉版本的上游包（`fastapi/dependencies/utils.py`、
    `sqlalchemy/dialects/mysql/` 两份、`sqlalchemy/sql/sqltypes.py`、`alembic/ddl/impl.py`）
    → 例外族，换成小节名反而丢掉可核对性。
  - `.md:NN`：两枚都在 `.claude/rules/http-entry.md` 那段「引用方写对了规矩、出处本身是编的」里，
    是**被引证的坏例子** → 「关于行号的行号」那一族，留着对但每次复扫都长出一枚固定假阳性。
  - 裸 `:NNN`：`README.md` 起栈一节 curl 里的服务端口 → 已知非目标（本条不复举那个字面量）。
  - 本册更早那节里的 `core/errors.py` + 冒号 + 行号三枚：上一格判据命令的本体，且同处已有
    「按『旧读数留到整轮闭环再改』不动」的裁决。**本格仍不动**，理由是新的不是旧的：
    P8 第一轮**尚未整轮收口**（真浏览器与真进程栈读数仍欠），那一格还属于「当前轮」。
  - **本格新写的文档面（四份活文档 + 本册新增小节）复扫 0 命中**，判据同上三条、范围收窄到这些文件。

### 3. 基线读数

| 通 | 命令 | `--cov` | 范围 | passed | skipped | warnings | 耗时 | 退出 |
|---|---|---|---|---|---|---|---|---|
| 一 | `make test-cov` | 是 | 全库 | 6467 | 30 | 141 | 196.18s | 0 |
| 二 | `uv run pytest -q` | 否 | 全库 | 6467 | 30 | 86 | 168.42s | 0 |

与格 5 那两通的对照（**只作读数，不作回归证据**）：

| 树 | 带 cov | 不带 cov | TOTAL |
|---|---|---|---|
| 格 5 | 6467 / 28 / 140（176.73s 与 187.21s 两通逐字相同） | 6467 / 28 / **86**（147.71s） | 16838 缺 385 / 98% |
| 本格（HEAD + 本格改动） | 6467 / **30** / **141** | 6467 / 30 / **86** | 16838 缺 385 / 98% |

三件事一起读才有意义：**passed 与 TOTAL 两树逐字相同**（格 5 → 本格零 `src/` 语句改动，第 2 槽三条
结构事实解释了为什么）；**skip 28 → 30** 是本格区间内新增的两枚门控档，分解已在第 2 槽点名；
**不带 cov 那一通 warnings 两树同为 86**，而带 cov 那通 140 → 141——**这 1 枚未归因**（本格没有
可比的两份每文件清单，`/tmp` 里那枚 baseline 日志属于更早的一棵树，不是格 5 那通）。要归因得留
两通的完整 per-file 清单再 diff，判据：
`grep -oE '^tests/[^ ]+\.py: [0-9]+ warnings' <日志> | sort`。**秒数只作读数**（规矩 24）。

### 4. 本格写下又被现量否证的句子

1. **`CLAUDE.md` 那句「判据与逐库 `alembic_version` 在 `rules/environment.md`」是假指针**。
   补入前现量（`git show HEAD:.claude/rules/environment.md` 再 grep）：「业务库」0 处、
   「show databases」0 处、「alembic_version」只有 1 处且那是**容量核对**（列数/表数那一节），
   没有任何一条逐库版本判据。那句 `CLAUDE.md` 从写下起就指向一个不存在的节。
2. **grep 命中的归因写错过一次**：我把 `environment.md` 里那枚 `alembic_version` 命中读成
   「已有在册清单，只是我没找到」，而它服务的是另一件事。**命中不等于兑现**——指针要按**语义**核，
   按关键词核出来的「已覆盖」是本格抓到的一类新坏法。
3. **「只有四份文件带死库名」是假的，现量 11 份**。我按早先一次不完整的 grep 外推了枚数，
   而那次 grep 的 pattern 只匹到跑法段的第一行。判据用第 1 槽那条 `-rln` 现量。
4. **最重的一条：格 6-A 提交时 `make lint` 就是红的**。两枚 `E501` 经
   `git show HEAD:<file> | ruff check --stdin-filename <file>` 证实由那次提交带进去，
   而它的提交信息里写着已过 lint。**这是本仓「自我声明的绿灯没有跑过」的形状**——
   不是漏了某个规则，是那一通根本没执行就把结论写进四段式。本格补跑时抓到**三枚**而不是两枚。
5. **「以为只剩两枚 E501，实际还有第三枚」**：同一份文件里另一行也超限。按 `head -14` 截断输出
   读到两枚就以为清了，复跑才发现第三枚——**截断的输出不能当完整的读数**（同规矩 24 那句
   「看 passed 数而不是看退出码」一族）。顺带一条同族更正：`awk length()` 数的是**字节**不是
   字符，对 CJK 行全是假阳性，而 ruff 的 `E501` 按字符算——用前者复现后者的判定会指错一整批行。
6. **`docs/progress.md` 当前轮那一格是个坏行**（本格补索引时才发现，非本格写坏）：**分隔符多出两枚**
   而同表每行都是四枚，第三列的整段文字**被重复了一次半**。`git show HEAD:docs/progress.md` 里
   已经如此——**所以它是已提交的缺陷，不是本次编辑事故**。成因是我此前用同一句注释反复追加到
   行尾，而 Edit 的匹配点落在分隔符之外。后果不是难看：GFM 按分隔符切格，那一行**多出两个被丢弃的
   单元格**，读者看到第三列被截断且没有任何提示。这条与「表格纪律：每格必须是一个物理行」是同族
   的另一面——**不只是续行会断表，重复分隔符也会静默改列数**。本格把它去重并重写成单格。
   **本条最初的措辞（「竖线现量 9 枚」与那条按 `NR==15` 数裸竖线的判据）被本格收尾时的现量否证，
   更正见下一条**；这里保留的是修正后的口径，不把被否证的那句抄回来（抄回来复扫会抓到更正自己）。
7. **上一条的判据是坏的，换对判据的同时抓到另一枚同类坏行**（本格收尾现量）。旧判据数的是
   **裸竖线**，它在两件事上失真：代码段里合法的转义竖线被算成分隔符（于是**虚报**了当前轮那一格），
   而「虚报 + 漏报」同时发生（见下）。正确的口径是 **分隔符数 = 裸竖线数 − 转义竖线数**，
   且它应当**按本表第一行定标准**而不是钉某一枚行号（行号会随每次编辑漂移，规矩 25 那一族）：

   ```text
   awk 'BEGIN{std=0} {line=$0
        if (line !~ /^[[:space:]]*\|/) {std=0; next}   # 只判表格行：行首（可缩进）是竖线
        raw=gsub(/\|/,"|"); esc=gsub(/\\\|/,"x"); sep=raw-esc
        if (sep==0) next; if (std==0){std=sep; next}
        if (sep!=std) printf "L%d raw=%d esc=%d sep=%d std=%d\n", NR, raw, esc, sep, std}' <文件>
   ```

   **那枚行首锚是本格补的，因为初版判据在散文本上会虚报**：同一棵树不加锚跑本册，命中 **3** 行
   （`L1413 / L1712 / L3657`），逐行看全是**散文里带竖线的行内代码**（`number | null`、
   `grep … | grep -cE`），不是表格行。加锚后本册与 `docs/progress.md` / `CLAUDE.md` / `README.md`
   三面**同时干净**。这与第 6 条那句「不只是续行会断表，重复分隔符也会静默改列数」同族，
   方向反过来：**判据不锚行首，就会把正文里的竖线算成列数**。

   换这条判据后立刻抓到 `docs/progress.md` 里 **P7 第二轮那一格**（`progress/p7-round2.md` 那行）：
   分隔符 **6** 枚而同表 std 为 **4**，成因与当前轮那一格**不同**——是两处代码段里各躺一枚
   未转义的裸竖线（一枚在数物理行的那条判据里，一枚在 `git archive` 解包那条里）。
   旧判据把它藏住了：它只比「这行 vs 相邻行」的裸竖线数，而那一格恰好 6 vs 4 的差别被
   「代码段里本来就该有竖线」这个疑问吃掉——**归因写错的方向可以相反**，第 2 条那次是把合法的算成缺陷，
   这一次是把缺陷读成合法。两枚都在本格改掉：P7 那一格的两枚是**未转义**的裸竖线（真缺陷），
   改法是把它改写成散文叙述（「统计不以竖线字符开头的行数」/「先 `git archive HEAD src` 再解包」）；
   当前轮那一格是把带竖线的**判据命令本体**从表格里摘掉，换成指向本册那一节的指针。
   后一种改法的理由见下面「表格纪律」那一条，**不是**「转义在表格里不可靠」——那个说法本格写过，
   被同批现量否证，见下一条。
8. **上一条里「仓内零先例」那句连同它的判据都是假的**（写完几分钟内即被自己的复扫否证，本格第 8 发）。
   我写下的是「转义竖线在表格单元里没有先例，那个形是本格自创的」，判据是
   `grep -rlnE` 配一枚拆形正则扫 README / docs/api.md / `.claude/rules/*.md` / CLAUDE.md，读回「0 命中」。
   两条都是错的：
   - **口径不同形**：那条命令量的是「任何反斜杠紧跟竖线」，而我要证的是「**表格行里**的转义竖线」。
     逐字重跑它命中 **6 份文件**（不是 0）——那些命中绝大多数是 prose 里 BRE 交替写法的 `\|`
     （`grep 'a\|b'` 一类），与表格无关。所以「0 命中」那个读数本身就不是这条命令给出的。
   - **先例是既有的、已提交的**：按同形判据现量「以竖线开头且含转义竖线的行」——
     `docs/api.md` **81** 行、`README.md` **1** 行，且两枚都在 `HEAD` 里（README 那一枚来自
     2026-12-18 的 `9fa9004`，形状恰是 `POST\|GET /v1/knowledge-bases`，与本格写进索引表的那枚同类）。
     判据：`awk '/^\|/ && /\\\|/{c++} END{print c+0}' <文件>`。
   于是本格的处置换了依据，但结论没换：**转义竖线是仓内既定惯例**，用它不为错；
   把那条长命令从索引表里摘走，靠的是 `CLAUDE.md` 那句「活文档只写约束与指向证据的指针，
   证据本体住台账」，不靠渲染器赌注。仍未验的那半句照旧点名：**GFM 在代码段内是否去掉转义，
   本机取不到规范原文**——所以本格新写进表格的竖线一律走既有惯例或直接改写，不再依赖代码段内那一格。
   这一发的族别与第 2 条同（命中不等于兑现），新增的形状是**「判据跑出来的数与我写进句子的数不同」**——
   第 2 条那次是我读了命中却读错它服务的事，这一次是我**没有重跑就写下了一个数**。
9. **「逐一命名十八份」与它自己的分解相加不合**（提交前复数计数债时抓到，本格第 9 发）。
   那条枚举列的是 1 + 1 + 2 + 1 + 1 + 11 = 17，句子里写的是 18。**归因不是「多算了一份文件」**：
   多出来的是「十一份 `tests/*_mysql.py` 与 `test_api_documents_race_rustfs.py`」这一格被读成了
   「十一份 mysql 再加一份 rustfs」——而现量那份 rustfs **本来就在这十一份里**（判据
   `grep -rln "已在 head 的 scratch 库" tests/ | wc -l` → 11，其中 `*_mysql.py` 10 份 +
   `test_api_documents_race_rustfs.py` 1 份。**别把 10 读成「全仓只有十份真库档」**：
   全仓 `ls tests/*_mysql.py | wc -l` 现量 **19**，另九份没带那句库名话术，不在本格射程。
   修法是把分解逐项写出来并带相加结果，
   而不是只改那个总数：**只改总数会让下一次复数又得重新发明一遍加法**（规矩 25 的计数债那条同族）。
   提交前判据 `git status --porcelain | wc -l` → **17**。
   这一发与第 3 条（「只有四份文件带死库名」实为 11 份）同族，差别在方向：那次是**外推**了一个
   没跑过的数，这次是**跑过**了但没把自己写的加法做完。

**表格纪律追加一条（本格立）**：索引表格的单元里只放**指针**，命令本体住台账 prose。
理由与 `CLAUDE.md` 那句「活文档只写约束与指向证据的指针，证据本体住台账」同一条，
坏法形状是这一格撞出来的：一条带竖线的 grep 命令写进单元，就把「这一列会不会被切开」变成
一次渲染器依赖，而索引表是全文最先被人读的那一面。要在单元里写竖线（枚举两个取值、
`POST|GET` 一类），**按仓内惯例转义**（现量 82 行先例，见第 8 条），不要留裸的——
本格修掉的两枚坏行里有一枚正是代码段里那枚没转义的。

### 5. 未验、在册与提交

- **两通基线之后本格又写了三面**：`README.md`（新增「阶段 1 的两组带日期真读数」一节 + 两枚能力行 +
  里程碑与基线数两处改口）、`CLAUDE.md`（现状段那句「`*_server.py` 那档另说」按族收窄：agent 链真跑过、
  问答历史与知识库两族没跑过）、以及本文。**这三面全是 Markdown**，改它们不动第 3 槽那两个数——
  工作树里带 `.py` 的改动是 **12** 份（`src/kb/services/agent/ledger.py` + 十一份 tests，判据
  `git status --porcelain | grep -c '\.py$'`），**全部落在两通基线之前**，是那一通量过的同一棵树。
  （这一格我起初写的是「一个 `.py` 都没碰」并把判据结果记成 **1**——**没跑就写下的第二个数**，
  与第 8 条同形，落笔当场按同判据改成 12，不再单列一条。）
- **本格没验的**：
  - 那 1 枚 `--cov` warnings 增量（140 → 141）**未归因**。要归因得留两通的完整 per-file 清单再
    diff，本格只留了第一通的清单（`/tmp`，随机器）与第二通的摘要行；判据在第 3 槽末尾。
  - 「覆盖率差额按既有归因属 coverage 改变回收时机」这句在第 2 槽是**继承的解释**，本格没做
    两通 warning 清单的逐条 diff 去证它。
  - `src/kb` 那 141 处裸「本轮」里，**哪些真的缺锚**未逐处判（第 1 槽那条 grep 只把「同一行还带
    轮次/日期锚」的排掉，一行里锚在别句而本句裸着的仍算带锚）。所以「130 处待补」也只是上界。
  - `.claude/rules/environment.md` 那节的四枚库读数**只在主栈 `kb-mysql` 上量过**；隔离栈
    `kbp8w-mysql` 只读了它自带那一枚 `kb`，没清点是否还有别的库。
- **仍在册（不在本格射程）**：真浏览器与真进程栈的界面读数、限流、口令复杂度、名册改写与删除通路、
  `feedback` 零写者、`audit_log` 无读端、死锁交错整族只写判据未量、隔离栈 `kbp8w` 的 teardown
  （用户动作）。整轮收口（`kb-round-closure` 第 2 节第 6 条那四处同时改口径）仍欠，
  因为上面第一项没跑。
- **本发提交带显式 pathspec，逐一命名十七份**（分解：一份台账 `docs/progress/p8-round1.md` +
  一份索引 `docs/progress.md` + `CLAUDE.md` 与 `README.md` 两处现状口径 +
  一份 `.claude/rules/environment.md` + 一份 `src/kb/services/agent/ledger.py` +
  十一份 tests（十份 `tests/*_mysql.py` 与 `tests/test_api_documents_race_rustfs.py`）= 17）。
  **这句起初写的是「十八份」，枚数与它自己的分解相加不合**——按第 4 槽第 9 条处理，判据见那里。
  提交前判据 `git status --porcelain | wc -l` → **17**，且逐行就是上面这些、没有多余项。
  `docs/progress/测试用户.md` 那一族不由本格带上；**现量它已由用户自己落库**（`git log --oneline -1 -- docs/progress/测试用户.md`）。
