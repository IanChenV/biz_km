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

裁定只定框架，
不带实现细节：Vue 的大版本、构建器、是否引组件库与状态管理，本册**不预设**，属那一格开工时自己判
（预设等于替那一格做一次没跑过读数的裁决）。
**那句「不预设」到同日的计划里就把这三件预设完了**（Vue 3、Vite + vue-tsc、不引组件库也不引 pinia、
首轮不引 vitest 而把它登记成在册债）——本节保留原句是因为它讲的是一条口径而不是一个选项清单，
但今天读它要连着上面那段裁定读，否则会以为工具链还开着。

选型落定立刻带来三笔新债，登记方是这句裁定本身，读数一栏全标**待跑**：

- **仓库今天是纯 Python 后端**（判据 `ls package.json pnpm-lock.yaml yarn.lock web frontend` →
  现量 **0 枚在场**，且 `grep -c 'vue\|npm\|node' pyproject.toml docker-compose.yml` 两份都是 **0**），
  所以引入 Vue 必然带来**第二套依赖管理**与**构建产物怎么进镜像**两件事，
  与 `rules/environment.md` 的 compose 口径、`pyproject.toml` 的依赖清单、`docker*` 的构建上下文**同批动**
  ——这是本册今天唯一一条「已裁但零落点」的在册项。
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
- 连带一发工具侧读数：改口后那一行 101 字符，`make lint` 当场红在 E501——
  中文行撞线是本仓的常客，压法是删掉举例而保留判据命令（那条命令指向别的文件，结构上抓不到自己）。

### 5. 计划被现量否证的一处形状

计划写「把角色读抽成 `guards.read_user_role`，全仓仍只有一份」。它撞在本步自己新写的那条闸上：
`tests/test_acl_role_gates.py::test_the_role_read_lives_in_exactly_one_function` 的 `_tree()`
只解析 `guards.py`，而 `services/roster/users.py` 那四条 `cast(User.role, …)` 是**不同语义的读**
（回显 / 快照 / 预检 / 计数），抽进 `guards` 会让「恰好一条 select」这条判据要么红、要么被放宽。
裁决是**不抽**：判定读留在 `guards._require_role`，回显读另立 `services/roster/users.py:read_actor_facts`
（属 A-4）。两种坏法因此不同——判定读遇到脏值必须 fail-closed 换 403，回显读该把脏值原样交出去，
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
- **派发：本包一派不派**，且它与 `services/roster/` 是**相反的理由**（名册不派是因为主体集查询期现算；
  知识库不是主体集的来源）。若将来加「归档级联收回文档可见性」那一格，**必须同批接上派发**，
  口径写在 `services/knowledge_bases/__init__.py`。
- 四格刻意不留占位：`owner_id`、`profile_id` 的写入通路、`slug` 改名、知识库本身的删除通路
  （`document.kb_id` 是 `RESTRICT`，软删要先裁「库非空能不能删」）。
- **端点总数不写**（步 Z 口径），本册因此没有「全仓现在几枚」这句话。
- 继承在册未动：限流、`__Host-` 前缀、口令复杂度、pepper 来源、`label` 族写端、部门 PUT、
  用户删除通路、改口令 / 复权 / 降档。

## 开册时明确不写的东西

- 不写步序、不写预计行数 / 字节数 / 完成百分比（A'-3g 已现量否证过一次「70%」这种不带判据的数）。
- 不写端点总数（步 Z 的口径）。
- 不重复 `rules/*.md` 与 `docs/api.md` 的口径，只挂指针——同一个口径的真值只允许有一处。
