# P7 第二轮 · 拆掉 IM 层，自建组织与自建登录（**已整轮收口**：步 A'-1 ~ A'-3g / B' / C' / D' / E' 十四格交付完，另加一步文档闭环 F'）

**标题那句状态词落后了两格，登记在这里而不是悄悄改掉**：上一格提交把交付态写成
「进行中：步 A'-1 ~ A'-3g / B' / C' 已交付」，而 D'（2026-12-17 上午）与 E'（同日下午）
各交付了一整格都没回来动这一行。**机制是明确的**：那两步各自按自己的计划改完了正文、基线数
与 `CLAUDE.md`，而标题的状态词只在**整轮收口**那一格才改——所以「缺任一处下一轮读到过期支票」
那句警告（步 Y 立的四处同改口径）本轮真的兑现了一次：**过期的是第四处，且过期了两步而不是一步**。
本轮因此把一处加进四处清单：**标题与步表是同一处**，写正文读数时顺手改标题不是可选项——
但它今天确实没做，说明那条口径缺一个能红的闸（`grep -rn 台账 tests/` 零命中，见 A'-3e 第 6 节）。

    

> 上一轮：`docs/archive/p7-round1.md.2026-12-15.md`（P7 第一轮，**整轮作废并归档**，停在步 A）；
> 再往前 `docs/progress/p6-round5.md`（P6 第五轮，2026-12-15 整轮收口）。
> 本轮计划全文：`~/.claude/plans/structured-wobbling-ladybug.md`（用户 2026-12-15 批准）。
> 状态词与台账写法：见 `docs/progress.md`。

## 本轮的输入：六条裁定（用户 2026-12-15 点选）

1. 企业微信、钉钉、飞书**三家全部移出范围**：登录、通讯录同步、变更回调、机器人入口整族作废。
   不是「延后」，不是「换一家」。
2. **全走自建组织**：用户与组织树由本项目自己维护，不接任何外部 IdP。
3. 已提交的步 A（commit `8696ff2`）**回滚**。
4. P8 的验收面是**自建 Web 界面**，机器人入口取消。
5. **自建登录是一等需求**，不是可延后的分叉。
6. 界面形态：静态页 + `fetch`，不带 node 工具链进仓；会话走 HttpOnly Cookie + CSRF 令牌；
   冷启动走新增 CLI 入口；IM 与机器人的 schema 残留**一枚迁移全清**。

三处我在计划里做了读法而用户未逐条点头，本台账按已采纳记录（若判错，后面每一步都能改）：
A'-1b 取**全族修**（双流比对直接对 ENUM 比有序元组，而不是只补 kind 那一族）；
`user.source` 取**整列删除**（留一个恒真列读起来像「还有第二种来源」）；
闭包重建**先放 HTTP 请求内 + 量一次深节点的尾部**（排 job 会把「移动部门」变异步语义）；
P8 界面验收取 **(α)**：后端侧真依赖用例 + 人工过一遍，浏览器 E2E 登记为未收口。

## 待办（规划于 2026-12-15，按步点名）

- [x] **步 A'-1** 回滚 `8696ff2` 的全部行为改动 + `p7-round1.md` 归档 + 文档面改口 —— **已交付**（读数在下）
- [x] **步 A'-1b** 双流离线比对改成**对 ENUM 比有序元组**（全族，不是只 kind 那一族）—— **已交付**（读数在下）；
      落地后 `test_status_enum_only_grows_at_the_end` 成冗余，已同批摘掉；
      判据已跑：故意把一个 ENUM 挪一位，这次它**红了**（`test_no_enum_column_moves_a_live_value`），
      而等价比对仍绿——盲区复现与修复在同一发实验里各拿到读数
- [x] **步 A'-2** schema 与配置全清：新建 `0006_im_layer_removed`（DROP 一表 + 八列 + 三枚唯一约束 +
      `user.source` 整列 + `knowledge_base.is_default` + `Platform` 枚举类 + `IdentitySource` 枚举类 +
      `Settings` 六项 `wecom_*`）；模型与迁移**必须同批**（事实：双流对拍让「删代码不删 schema」结构上不存在）；
      `DocumentSource.ROBOT` 可摘（末尾）、`SessionChannel.ROBOT` **不许摘**（在中间）—— **已交付**（读数在下）。
      同批另修掉第二处盲区（折叠器把被 DROP 的列在**模型侧**也一起裁掉，见第 2 节）。
      真库六发已在 scratch 库 `kb_p7r2` 跑绿并四发变异复验；`make env-example` **已由用户跑过**
      （`.env*` 对我禁写），那一发转绿，**本步最终基线 5471 passed / 0 failed / 21 skipped**
- [x] **步 A'-3a** 文档面第一格：`rules/migrations.md` 那批被钉死的算术改口重算
      （2026-12-11 与步 L 两段的历史读数**保留**、旁边挂过期指针，新数另起一栏「0006 之后的库形状」）—— **已交付**（读数在下）
- [x] **步 A'-3b** 文档面第二格：`rules/acl.md` 权限来源改口 + 离职那笔债从「以后的事」变「本轮必须判」
      —— **已交付**（读数在下）。零 `src/` 零 `tests/`，316 → 418 行。
      本格不只是换名词：新增四条现量（六条 ORM 构造点判据全 0、九档触发点分档 4/5、
      `CacheScope` 全仓零消费者、`phone_digest` / `email_digest` 连设计读者也没有），
      并**否证本层在册四句**（「四张表零写者」、「+ 缓存失效」那半句、
      `dept_admin` 那条「需要新数据」、`core/crypto.py` 的「pepper 只从环境变量读取」）
- [x] **步 A'-3c** 文档面第三格：`rules/http-entry.md` 的 `identity_source` 加第三档写成
      **「已定案、未落地」**（兑现方步 B'）+ 三处「P7 通讯录回调」旧名作废 —— **已交付**（读数在下）。
      同批否证本层一句：`principal_ref` 吃的是「库里存下的 `external_id`」——那张表已随 `0006` DROP，
      它吃的是**数值 id**；而这一句把 A'-3f 的射程从 16/11 抬到 **17 处 / 12 个文件**（见第 5 节追加）
- [x] **步 A'-3d** 文档面第四格：`docs/api.md` 八处命中按「沿革 / 现役」拆，改口七处（含那四处
      把现役 agentic 通路叫「机器人」的**既有误标**，与本次裁定无关），保留 `source` 那一行——
      它是 A'-2 写下且自带日期锚的沿革，还顺带钉住两枚 `ROBOT` 答案相反那族 —— **已交付**（读数在下）。
      同批跑**两族**判据：IM 词族与**按对象名**扫，后者在这份文件上零命中（字段表对拍钉住了那一族）
- [x] **步 A'-3e** 文档面最后一格：README 起栈一节与阶段表改口（**不含**面试官视角重写，那格已暂停）
      + 兑现 A'-1 第 6 节登记的那笔**断行债**（阶段表 12 行 / 续行 15 → 0）—— **已交付**（读数在下）。
      零 `src/` 零 `tests/`，759 → 791 行；同批把 `docs/progress.md` 首表同一族（续行 21 → 0）压回单行。
      真正抓到的是**七类与本次裁定无关的现役假话**（迁移枚数、表数、门禁数、skip 枚数、
      真库复核日期、「四张永远为空的表」、「补它属 P7」），另修掉**六处坏指针**，
      并登记一条会**假阴**的量具（按标题对拍小节名，接不住 bullet 载体那一族）
- [x] **步 A'-3f** `src/` docstring 与注释的 IM 残留改口 —— **已交付**（读数在下）：
      零行为改动、15 文件 / +80 −33。**在册那句射程（17 处 / 12 文件）本步自己否证了**：
      实改 23 处 / 15 文件，两族判据结构上看不到「P7 回调」与 `crypto.py` 那句 pepper；
      三把量具在 HEAD 上数出 28 / 9 / 15 三个「现役」数，**三种坏法各不相同**，
      且第三把含**方向性漏判**（把要改的读成保留）——这一格没有一把尺数对，判据只给候选清单。
      以下保留原登记口径（它记录了射程是怎么一步步抬起来的，且它自己就是那条「不带命令的计数
      读起来像事实」的现场）：
      （A'-3b 新登记，A'-3c 把射程从 16/11 抬到 **17 处 / 12 个文件**）
      `src/` docstring 的 IM 残留改口：**17 处**是仍把 IM 当现期或未来的现役口气，
      另 **20 处是 A'-2 写下的沿革、保留不动**。判据要跑**两族**（IM 词族 +
      `external_id|external_identity`），只跑前者会漏掉 `api/identity.py` 那句「ACL 吃的是库里存下的
      `external_id`」——它不含任何 IM 词却指向一张已 DROP 的表。
      含 `core/crypto.py` 那句「pepper 只从环境变量读取」与实现对不上（`digest_pii` 是显式入参、
      `Settings` 里没有这一项）、`api/search.py` 与 `docs/api.md` 同族的「机器人」既有误标、
      以及 `services/agent/gate.py` 把身份字段清单归因给「企微（P7 身份源）」——
      最后一处**不是改措辞**：规矩 19 那道闸的入参清单要不要随身份源换，得现读现判。
      现量的结果是「换主语不换名单」（命中 17 档，归一化本就覆盖被摘那三个），
      但顺带量到**两族在册缺口**：凭据/会话那六档（属步 B'）与 `emp_id` 这一处表内不对称
      （表里有 `empl` 没 `emp`，**今天就过得了闸**）——两处都只写进注释，不加词根。
      两条判据命令与「拆不干净」那条量具读数写在台账 A'-3b 第 5 节
- [x] **步 B'** 自建登录：`hashlib.scrypt` 自描述串 + **服务端会话表**（不用 JWT，理由是要兑现「登出后立刻召不回」）
      + `identity_source` 第三档 `session`（**接缝不动**，照 `api/identity.py` 自己写下的设计意图做）；
      四件必须一起定：账号枚举器（两支逐字同 401 且都跑一次 scrypt）、口令策略与 `DISABLED`/`left_at`、
      CSRF 与 Cookie 属性、限流（本轮**不落**，改为写死「不得直接暴露公网」并登记在册债）
      —— **已交付 + 真库已跑**（2026-12-16，读数在下）。上面那句「两支逐字同 401」是登记时的口径，
      实现落的是**六支**（租户查无 / 租户状态认不出 / 租户停用 / 用户查无 / 有账号无凭据 / 口令错），
      判据改住在 `login.py` 的 `reason=` 取值数；「四件必须一起定」里第三件多出一枚**计划外**的
      第四码 `account_stopped`，第四件（限流）按裁决**未落**且写成未验项
- [x] **步 C'** `src/kb/services/roster/` + 四枚端点（部门树读 / 用户列表读 / 用户建改 / 成员关系改）；
      名册变更要派发 ACL 重算 ⇒ `test_job_chain_closed.py` 的根集新增一类「名册端点型根」
      —— **已交付 + 真库已跑**（2026-12-16，读数在第 1~8 节）。登记那两句里有**三处与实现不符**，
      按追加式改口（覆掉就抹掉「登记时它确实是那么计划的」）：端点是**七枚**不是四枚，
      且**部门那一族只有建与读、没有改**（`grep -c '@router\.' src/kb/api/roster.py` → 7，
      判据另两条：`grep -n '^def ' src/kb/services/roster/departments.py` 只有
      `create_department` / `list_departments` 两支业务函数，`api/roster.py` 的七行路由里
      没有一枚 `PUT /v1/departments/{id}`）；**名册一个作业都不派**——不是「要派发」，
      三枚 AST 闸各钉一份禁用集把这条路结构封死（第 4 节 M1~M3 是它的读数）；而那句「根集新增一类」
      被本步否证成**不红**：`test_job_chain_closed.py` 12 passed 一字未改，因为名册既不是根也不是
      非根（它不派发，所以不进那张闭集），将来真接上派发时红话会从「哪个文件多排了」退化成「数目不对」——
      两代计划的同一格两个答案，**这是本轮第二发「预判会红而当场不红」**（第一发是 A'-2 的 whoami 闸）
- [x] **步 D'** `src/kb/processes/bootstrap.py` CLI：一次做完建 `tenant` + 建根 `department` + 建首个
      `super_admin`（**口令不进 argv**，走 `getpass`）；从此它是规矩 19「注册期那道闸」唯一的兑现方
      —— **已交付 + 真库已跑**（2026-12-17，替身级 30 + 25 发、真库六发，读数见「步 D' 的读数」那一格）。
      登记那句「唯一的兑现方」到落地当天**仍为真但主语换了**：CLI 落了，可它自己**不再是死锁的解**——
      它把第一行写进去，而写进去的人从此要能改口令、要被审计、要有第二枚超管，三样都没有通路
      （在册在第 6 节）。同批登记的两句里「一次做完建三样」是**欠一格的**：真正写的是**四行**
      （`tenant` / `department` / `department_closure` / `user`），漏掉闭包那一行时 CLI 仍退 0、
      界面仍看得见部门，而建第二个人当场 409——形状与账在 `services/roster/seed.py` 口径一
- [x] **步 E'** 两档端到端串链（`tests/test_roster_flow.py` Lite 八发 + `..._flow_server.py`
      真依赖四发）+ 两笔量具债（`roster_support` 引擎登记表、`KB_BOOTSTRAP_SUBHEAD_DB` 双重身份）
      + 三批真库复跑（双流、mainline 四枚字面量、bootstrap 六发）+ 基线数独占工作树
      —— **已交付 + 真依赖已跑**（2026-12-17，读数见「步 E' 的读数」那一格）。登记这行时的原话把
      收口写成**一格**，落地拆成了 E' / F' 两格两次提交（先例是 P6 的步 V 与步 AF），
      且原话那句「P8 首格开册」在本格是**新建 `docs/progress/p8-round1.md`** 而不是动 P7 的正文。
- [x] **步 F'** 整轮文档闭环：四处轮次状态词、`docs/progress.md` 的历史轮索引新行 + 那 56 行续行债、
      在册计数回扫（含 E' 自己否证的那句「恰好四份」）、`identity_source` 与 rules 对齐、
      `rules/http-entry.md` 那份 12 与 7 的清单裁决、`docs/api.md` 两格在册债、规矩 25 三形状复扫、
      P8 首格开册 —— **已交付**（2026-12-17，**零行为改动**：本步含 1 处 `src/` docstring 与 4 处
      `tests/`（三份 docstring 补读数 + `EXPECTED_SERVER_MODULES` 一枚字面量补录）。登记时的原话
      「零 `src/` 零 `tests/`」被本步自己的 `git diff --numstat` 否证，准确说法与变异复验在闸表 F'
      那行；读数见「步 F' 的读数」那一格）。开册同日用户另裁一句：**P8 的 Web 界面用 Vue**，
      于是「界面本体」那节从三条未裁前提换成两条（选型已裁、方案未排），落点在
      `docs/progress/p8-round1.md`

## 阶段 0 会红的闸（按步点名，便于逐格复验）

| 步 | 会红的闸 | 静默不红、全靠人核的 |
|---|---|---|
| A'-1 | `test_job_chain_closed` / `test_process_worker` 那几处集合与字面量；`test_migrations`（`0006` 删档后）；两条按 `set(JobKind)` 大小说话的守卫 | 台账归档、`README` / `progress` / `CLAUDE.md` 现状段 |
| A'-1b | 新的有序比对本身——**已故意弄红复验**：红只落在新闸，等价比对那侧当场复现了盲区 | `rules/migrations.md` 那句「怎么证」的口径（同批已改口）；`0005` 与两份 worker 用例里的四处旧名指针 |
| A'-2 | 双流对拍（**已故意弄红复验**，见第 2 节那两半变异）、`test_env_example.py`（四发参数化当场 `KeyError`；模板对拍那一发在用户跑完 `make env-example` 后转绿，见第 8 节末）、`test_db_identity.py` / `test_db_ops.py` 共 −3 发（对象已不存在，不是被改宽）。**计划预判会红而实际红不了的有一道**：`test_api_docs.py::test_whoami_records_only_the_counts` 按**响应字段名**keyed（`_LEAKY_FIELDS` 与 `_ids/_refs/_names` 三个后缀），撤 `user.wecom_userid` 这类**列**动不到它——34 passed 与 HEAD 逐字相同，所以「whoami 泄露闸」这一格是**预判错**而非漏验 | `rules/migrations.md` 那批算术（**自己不红**，现量数在第 4 节，重算归 A'-3）、`.env.example` 要用户生成、`docs/api.md` 的 `source` 行（已由 `test_api_docs` 的字段表对拍钉住） |
| A'-3 | 无（纯文档，**A'-3a / A'-3b / A'-3c / A'-3d / A'-3e 已交付**：五格都是零 `src/` 零 `tests/` 改动，且没有任何文档闸读 `rules/**` 的内容，判据见 A'-3a 第 4 节；A'-3b 与 A'-3c 沿用的是同一条，四步复跑仍为 0）。**有闸覆盖的两格**：A'-3d 面对 `tests/test_api_docs.py` 十四条断言（本步跑过 → 14 passed，**是预期不是验收**，因为没动小节/字段表/错误码表）；A'-3e 改了 `CLAUDE.md` 现状段，而 `tests/test_parsing_markdown.py` 是**全仓唯一解析 `CLAUDE.md` 正文的闸**（它读仓库根那一份；`test_api_docs.py` 读的是 `docs/api.md`，两份不重叠）→ 本步跑过 52 passed。**README 那一面零覆盖**（`grep -rln README tests/` 零命中），所以里面那些计数句只能人核 | `docs/api.md` 与代码同步那四处误标；`rules/migrations.md` 那批算术（A'-3a 已接）；`rules/acl.md` 全部改口与那四条现量（A'-3b 已接）；`identity_source` 加档**不红任何闸**——18 个测试文件全是传值、四条 `model_validator` 无一读它，所以 B' 的验收只能靠自己新写的用例（A'-3c 第 2 节）；`_unknown_user` 与 `api/identity.py` 的同句**无对拍闸**（同句不同源，漂了不红，在册） |
| A'-3f | 预期无（`src/` 只有 docstring 与注释改动；`test_api_docs.py` 的 AST 闸读的是错误码与响应键，不读散文） | 那 17 处的「现役口气 / 沿革」拆分**没有干净正则**（见 A'-3b 第 5 节那条 23 / 7 的量具读数，以及 A'-3c 第 4 节那条「按旧名字扫不到只提旧对象的句子」），只能按文件逐处人判 |
| B' | 实际红过并同批改口的：`test_api_docs`（新小节 + 字段表 + `_CALLS` 两发请求形状，漏补炸成 `KeyError: 'data'`）、`test_env_example`（新两行，等用户跑 `make env-example`）、`test_mainline_stack_server` 那四枚冻结字面量（真库现量改口，默认 skip 档）。**预判会红而当场不红的有一道**：登记时写的「永久码闭集」——`test_core_error_permanence.py` 没有 `_EXPECTED_CLASSES` 那张贴计划，`_all_error_classes()` 走 `pkgutil` 全量导入，而闭合集合那一发只比**永久族**，四枚非永久 401 因此结构上红不了（与 A'-2 那道 whoami 闸同族：预判的是闸的语义，不是它的键）。`_COMMIT_QUOTA` / `_TRANSACTION_QUOTA` 未改未红（验收项，不是待办）；信封唯一构造点没碰 | 七件连带必改里的 head 句 / 尾句 / 夹具种子 / 错误码表两处移动；`rules/http-entry.md` 新那一节的散文（无闸）；`SECRET_MARKERS` 逐字对过（现量九项命中、B' 两项不命中）；gate 词根那六枚是**行为改动**，配了四发用例 + 一次变异复验，误伤现量钉成断言 |
| C' | `test_job_chain_closed` 根集、`test_api_docs` | 闭包深度上限与环检测的边界条件 |
| D' | **本行原判「无（新入口）」是错的，且是本轮第一发「预判不红而当场红」**（判据与红话逐字抄在「步 D' 的读数」第 4 节）。实际当场红的有两道既有 AST 闸：`bootstrap.py` 一含字面 `.commit()` 就同时撞 `test_app.py` 的提交点配额表与 `test_process_worker.py` 的入口层事务表（后者原口径是「`processes/*.py` 一律 `(0,0)`」，本步改成点名表）。C' 那枚锁定读点名闸也在乙上红了——它逐字断 `len(lock_sites) == 1`，加第二处锁定读是**重新裁决**不是加函数。另有一格是**计划自己前后矛盾**：本行右侧写「README 起栈一节」，交付 A 却新立了一枚 reason 码，而 `docs/api.md` 那张 reason 名单**没有任何闸**（P3 复跑仍 14 passed）——改了它不红、不改它也不红，纯靠人核 | 零迁移那两格（正面 + 面积）只能靠真库那一发，`make test` 不含它；`getpass` 在非 tty 的真实行为是**人工核**（两发手工冒烟，见第 5 节），不是闸；README 起栈一节、`make bootstrap` 那一行、`docs/api.md` 的 reason 表**全仓零覆盖**（`grep -rln README tests/` 零命中；api.md 只按端点路由树与响应字段名对拍，reason 名单不在它的键集里） |
| E' | **原判「收口行只有真库那一族会红」是半对**：本步**零 `src/` 改动**，既有闸一条没红，且四条预判不红的闸当场给读数（`test_api_docs` 14 / `test_job_chain_closed` 12 / `test_app` 23 / `test_process_worker` 50，加 `test_env_example` 43，五文件合跑 **142 passed**）。真正会红的是**本步新写的那 11 发量具自测**（`test_roster_support.py`，钉 `roster_support` 引擎登记表 + 两条外键前提）与 `conftest.py` 那枚 autouse 夹具——它们的存在理由恰好是「其余三种坏法没有一种会红任何既有用例」 | 两档**共用判据但没有对拍**：真栈档不重跑 Lite 的断言集，档位差（冻结时点、`StubEmbedder` vs 真 embedding、`Strong` 读）全靠人读两份 docstring；`server_gate.module_gate` 的 `flag` 缺失是**无声模块级 skip**（不进 `collected`，所以 `--collect-only` 5926 里没有真栈那四发），「前置配了但连不上」与「前置没配」的分水岭只在 `skip_reason` 那句话术里，**无闸**；dispose 债的收窄没有闸（warnings 按规矩 24 是量级不是台账数）；`wipe` 那八张表的射程靠 S5 变异拿到现场，不靠闸；`make up-local-stack` 第一次红在 compose 的 `${VAR:?}` 插值而不是红在任何测试上——空串同样触发 |
| F' | **登记时的原话是「零 `src/` 零 `tests/`」，本行把它改口成实况**：本步含 **1 处 `src/` docstring**（`processes/bootstrap.py` 模块头那两句的下文）与 **4 处 `tests/`**（三份 docstring 补读数 + `test_server_gate.py` 的 `EXPECTED_SERVER_MODULES` 补一枚字面量），**零行为改动**才是准确说法——旧措辞与自己的 diff 同批提交会留下假话，所以按实况写。唯一碰到既有闸的是读活文档的两道：`tests/test_parsing_markdown.py`（全仓唯一解析 `CLAUDE.md` 正文的闸，本步改其现状段 → 跑过）与 `tests/test_api_docs.py`（改 `docs/api.md` 的在册债句 → 14 passed，**是预期不是验收**——reason 名单不在它的键集里，见 D' 那格右侧）；第三道是本步**新碰到**的 `tests/test_server_gate.py`：`EXPECTED_SERVER_MODULES` 补录 `test_roster_flow_server.py` 后**故意把那个文件改名复验**，红话 `assert 'test_roster_flow_server.py' in [...]`（`1 failed, 31 passed`）——**补录前它是绿的，因为结构断言按 glob 取集合**，那半已经覆盖，缺的是「删掉要看得见」这半 | **台账本体、`docs/progress.md`、`README.md`、`.claude/rules/**` 四份没有任何闸读其正文**，所以本轮四处状态词是否真改齐只能人核。**判据不能写成 `grep -rln README tests/`**——本步第一次按那句写时**当场被否证**：它命中 `tests/test_config.py` 与 `tests/test_workers_parse.py` 两处，而那两处都在 docstring 里，说的是「三处都按这三档说话」和「progress.md 步 G 的未验清单」，**不读文件**。可复现的判据是问谁真的取过内容：`grep -rn 'read_text' tests/ --include='*.py'` 配文件名（现量 `README` / `progress` 两词与 `read_text` 同行 ⇒ **0**；读正文的活文档只有 `CLAUDE.md` 一枚住在 `test_parsing_markdown.py`，`docs/api.md` 一枚住在 `test_api_docs.py`）。**在册的 README 零覆盖那句结论不变，坏的是它附的判据**——A'-3e 与 D' 两格都用的是「命中数为 0」这种词形，而它今天不为真；规矩 25 的三形状复扫没有闸，靠的是一条 grep 而那条 grep 的**散文自己会举被排除的形状**（本轮第五发判据自污染）；`rules/http-entry.md` 那份清单 12 与 7 的差额靠换旗标式判据才看得见，区间式判据在起点句出现两次时静默重启 |

---

## 步 A'-1 的读数

**证据层级：门禁级**。`make lint` / `make type` 绿 + 全量 `make test`（基线数见下）+ 双流 DDL
离线比对复跑；**零真依赖读数**——本步没有新增任何需要真库量的东西，它只做撤销，
而撤销的判据（`0006` 可删档）在规划阶段已经用三条独立证明取过交集，逐条在下面第 3 节。

### 1. 本步刻意不用 `git revert`

`8696ff2` 里混着**两类东西**：与 IM 有关的行为改动（要撤），和与 IM 无关的三件发现（要留）。
整条 revert 会把三件一起收回去，所以本步按「手改 + 逐条核对 diff」做。

要撤的（已全部撤完）：

- `migrations/versions/0006_job_contact_sync_kind.py` **删档**，head 回到 `0005_job_rejected_status`；
- `db/models/enums.py:JobKind` 摘掉 `CONTACT_SYNC`——它是**末尾追加**的，摘掉不动其余成员序数，
  与下面「两枚 ROBOT 答案相反」那一族是两回事；
- 四处按集合大小说话的既有闸回到原值：`test_job_chain_closed.py::_WITHOUT_HANDLER` 回到单成员
  `{REINDEX_ALL}`；`test_process_worker.py::EXPECTED_UNCLAIMED` 回到单成员，两处字面量与那条
  `len(EXPECTED_UNCLAIMED) == 1` 一起回到 1（它们驱动 worker 启动横幅那块 `## UNCLAIMED JOB KINDS` 的输出）；
- `test_ingest_keys.py` 的 `HOP_KINDS` 补集守卫、`test_api_documents_delete.py` 的 `_FROZEN_KINDS`
  守卫两条回到「补集恰是 `acl_recompute` + `reindex_all`」。

要保住的三件（已全部保住）：

1. **`0005_job_rejected_status` 那段 docstring 修正**——它与 IM 无关，是步 A 顺手带的一笔
   （口径 4 那句「Alembic 靠 `existing_nullable` 决定渲染时是否重述，给错会改错」被四发变异否证，
   改成「两个 kwarg 冗余，任给其一都渲染 `NOT NULL`」）。
2. **`docs/progress/p7-round1.md` 归档而不是删除**，改名 `docs/archive/p7-round1.md.2026-12-15.md`
   并在文件头写下作废裁定、作废理由、以及**哪些句子现在是历史文本**。
   规矩 25 对已收口的历史台账与 `docs/archive/` 的冻结快照有例外——那三条读数各带日期与被测文件状态，
   删掉等于用今天的行号重写昨天的读数。**它讲的都是 `tests/test_migrations.py` 与
   `rules/migrations.md`，不是通讯录的**，所以整轮作废不牵连这三条。
3. **双流盲区那两条守卫用例不删**，而是把盲区本身修掉——归步 A'-1b（见下面第 4 节）。

### 2. 一条计划里的错，当场改掉

计划原本写「`0005` 那段 docstring **保持原样**」。跑 `git show 8696ff2` 核对 diff 才看见它**两次引用
`0006`**：本步要删掉那枚 revision，保持原样等于留下一枚**指向不存在文件的活悬空指针**。
所以处置分成两半：**读数保留**（四发变异那批事实与本步无关），**指针改道**——
那句改成指向归档台账 `docs/archive/p7-round1.md.2026-12-15.md` 的读数 A-2，并且**不复述枚数**
（那批量具有一部分落在一枚后来撤档的 revision 上，写死枚数就是把「0006 加过一个 job kind」
重新说成现在时）。这与步 AF 那枚「期货式活悬空指针」是同一种形状：**指针的判据不在 grep 上，
在「被指的那一侧还在不在」**。

### 3. `0006` 能直接删档而不是补一枚撤销迁移——三条独立证明

`git revert` 只撤代码；`0006` 是**从没跑过、从没推送、从没落库**的一枚 revision，
所以它可以整个从历史里拿掉。三条各自成立、取交集：

- **`alembic_version` 现读停在 `0001`**：主栈 `kb-mysql` 容器里唯一的版本戳，`0006` 从未被任何库执行过；
- **`ingest_job.kind` 的 ENUM 定义里连 `contact_sync` 的字符都不存在**，且 `ingest_job` 零行；
- **`8696ff2` 只在本地分支**：远端停在 `229b638`，恰好落后 1，未推送（推送要用户点头，本轮没推）。

外加一条测试侧事实：测试建库走 `Base.metadata.create_all`，**从不跑 alembic**，所以删档不影响 `make test`。
**代价登记**：`0006` 这个号在本轮**换过一次内容**（旧 `0006` 加 job kind，新 `0006` 全清 IM 残留）。
旧那枚从未落库 ⇒ 复用是干净的，但这件事必须写下来，否则日后有人按号段推断历史会读成「0006 加过
一个 kind」。计划里列为风险 M2。

### 4. 读数：双流比对的盲区不在本步修，但归因要落在本步

步 A 的读数 A-1 已经量到：把一枚枚举值**同时**插进模型与迁移的 ENUM 中间，
`test_migration_ddl_is_equivalent_to_model_ddl` 是**绿的**——折叠器只折迁移侧，两侧一起挪仍逐字符相等。
本步把 `0006` 与那两条 kind 守卫撤掉后，**这个盲区回到未修状态**：
A'-1 落库那一刻，仓里只剩 `test_status_enum_only_grows_at_the_end` 一条钉 `status` 列的增量位置，
`kind` / `role` / `source` / `platform` 四族没有等价守卫。（**这一句到下一格就不成立了**——
步 A'-1b 已把那条单族守卫摘掉并换成全族链，见「步 A'-1b 的读数」第 3 节。留在这里不改成现在时，
是因为它记的是 A'-1 收口时的实存状态，不是今天的清单。）

**所以 A'-1 不是「修好了」而是「把探针撤了、病灶留着」**，这一句要写在读数里而不是留给下一位重新发现：
步 A'-1b 修的是**比对本身**（对 ENUM 比有序元组，全族），修完以后 `status` 那条也成冗余、同批摘掉——
**该步已按这句话交付**，兑现物与那次故意弄红的读数在下一节。
根因不是偏好而是那条已在 `rules/migrations.md` 别处明写过的 doctrine 的反例——
「归一化把真差异洗掉，比红得更早更糟」：这里被归一化掉的正是**取值顺序**。

另留下一件**没做也不该忘掉**的事：本步撤两条 kind 用例时，顺手把
`_downgrade_stream(step_from, step_to)` 那枚通用夹具**保留了**（不是死代码——
`status_downgrade_ddl` 正在用它）。保留的理由写在它的 docstring 里，是一条实数而不是预备性抽象：
锚点必须逐步点名、一步一次对拍，两侧各钉各的历史定义；当时 head 从 `0005` 挪到 `0006`，
原来那枚以 `head:N` 写死的夹具连跑两步必红，**红话指向的是夹具而不是判据**。

### 5. 基线数与差额

全量 `uv run pytest -q` → **5470 passed / 20 skipped / 63 warnings**（104.90s）。
`make lint` 绿；`make type` 181 文件绿。取数在本步文档面（台账 / README / progress / CLAUDE.md）
全部落完之后，且那一通独占工作树（规矩 24）。

步 A 收口时是 **5473 passed / 20 skipped**，本步摘掉步 A 新增的三发（两条 kind 用例 +
`test_a_non_hop_kind_is_refused_before_it_reaches_the_queue` 参数化补的那一格），落到 **5470 / 20**。

**这里有一处要把话说窄**：5470 / 20 与第五轮步 AE 那通**逐字相同**，但**同数不同因**——
AE 那一通的 5470 是「新增文档读端一族 + 去重窗口关掉」之后的数，本通的 5470 是「那个数 + 步 A 的三发 − 本步摘掉的三发」之后的数。
所以**不许**把这句写成「回到 AE 基线」：它是两次独立测量的巧合，
差额是按上面那三发逐条对上的，不是靠相等推出来的。这也是本节开头那句「要现量，不能拿 AE 的数顶」的兑现——
现量确实量出了同一个数，而**如果当初直接顶上去，就永远不会知道它是不是巧合**。

- 覆盖率数本步**不取**：`kb-round-closure` 要求取基线数那一通独占工作树，而后面还有步要改被测面
  （A'-1b 实际只动 `tests/`，A'-2 要动 `src/`）。按轮取数排在收口那一格，
  登记在这里是为了别让它被读成「已验 98%」。
- 受影响文件单跑（`test_migrations` / `test_ingest_keys` / `test_job_chain_closed` /
  `test_process_worker` / `test_api_documents_delete`）**157 passed**，7.80s。

### 6. 未验 / 在册（别读成已做）

- **`JobKind` 的 ENUM 定义在真库上没动过**：本步只改模型与迁移文本，`0006` 删档 ⇒ 库里那列的定义
  本来就还是 `0001` 那份（`contact_sync` 从未落库，见第 3 节）。所以这里**没有**「已验末尾摘值」这句话，
  只有「无需验」。真正的摘值发生在 A'-2（`DocumentSource.ROBOT`），那一格必须真库跑。
- **`0005` docstring 那句修正仍只有替身级证据**：四发变异是在离线 `--sql` 渲染 + `tests/test_migrations.py`
  门禁上跑的，不是真 MySQL 上的 `SHOW CREATE TABLE` 对拍。它说的是「Alembic 怎么渲染」，
  不是「MySQL 怎么解释」，所以不欠真库读数——但别把这两件事混着引用。
- **本步零 `src/` 行为改动以外的东西**：零 API 面、零 `workers/` 改动，因此 `docs/api.md` 与
  `_COMMIT_QUOTA` / `_CALLS` 那族门禁**不牵连**（不是漏了，是没有）。
- 归档台账里的**行号引用与计数句按冻结快照保留**，不适用活文档口径（规矩 25 的例外条款）。
  复扫本步的 footprint 时要把 `docs/archive/` 整目录排除，否则那批旧坐标会被当成漏改。
- **README 阶段表那张表在本步之前就已经断了**：P6 那一格从行首 `|` 起、却一路铺到下一个不带
  `|` 的行，GFM 在此处结束表格，于是紧随的 P7 / P8 两行渲染成正文而不是表格行。
  本步**没有**制造它（`git show HEAD:README.md` 里 P6 那格同形），也没有顺手修它——
  修要把 P0~P8 九格各自压回单行，属排版改动、与本步的撤销无关。登记给 A'-3 的文档面。

## 步 A'-1b 的读数（2026-12-15，修的是比对本身）

阶段 0 里唯一一处**改进而不只是撤销**的一格。计划 §10 三格里拍板的第一格（取 (ii) 全族修）在这里兑现。

### 1. 落地形状：新增第二类闸，解析件单开一份

- 解析件 `tests/migrations_enum_support.py`（**本步新建，217 行**）：读一侧 CREATE 里的 ENUM 声明序
  （`enum_declarations`）、按流内次序读改写史（`enum_histories`）、算第一个序号变动的下标
  （`ordinal_shift`）、逐字冻结 0001 那 21 枚（`SCHEMA_0001_ENUMS`）。
  放 `tests/` 不放 `src/`：它是量具不是产品；`tests/` 下扁平同级 import 有先例（`from server_gate import …`
  / `from eval_seed import …`），本文件照这条走而不是新造一个包。
- 三条闸落在 `tests/test_migrations.py`：
  `test_the_0001_enum_declarations_are_the_frozen_baseline`（0001 单独离线渲染 + **双向**对拍，
  锚不许多也不许少——「不许改初始迁移」从此有可核对的代价而不只是一句劝告）、
  `test_no_enum_column_moves_a_live_value`（沿链走完每列，**且**终态必须等于模型今天的声明）、
  `test_the_prefix_chain_reads_position_not_membership`（量具自测：认位置不认成员集合，
  与 `_WIDGET_*` 那批折叠器自测同一口径）。
- 射程是**全族**：遍历 `SCHEMA_0001_ENUMS ∪ 流内出现的键 ∪ 模型声明的键`，不点名某一族。
  这一条正是 (i) 窄修被否掉的理由——一族一条守卫会让「新加的那一列没人管」成为默认状态。
- 两处**刻意报错而不是跳过**，与折叠器同一 doctrine（归一化把真差异洗掉，比红得更早更糟）：
  `ALTER ... CHANGE`（同时改列名与取值序，这一份只判后者，接住它得先决定改名那一半归谁）、
  把 ENUM 列 `MODIFY` 成非 ENUM（取值序不再是契约）。
- `ordinal_shift` 用 `zip(..., strict=False)` 是**判据要求**不是偷懒：两串长度本来就可以不同
  （末尾追加多一个、末尾摘值少一个），`strict=True` 会把两种合法形状当场判错。

### 2. 判据：故意挪一位，这次它真的红

一发实验同时拿到三件读数（临时 revision 两半同改：`SessionChannel` 中间插一枚 `bot`，
**同时** `DocumentSource` 摘掉末尾的 `robot`——即 A'-2 打算做的那次合法摘值）：

| 闸 | 结果 | 含义 |
|---|---|---|
| `test_migration_ddl_is_equivalent_to_model_ddl` | **绿** | 盲区复现，与归档里那条读数 A-1 同形（两侧一起挪 → 逐字符相等） |
| `test_the_0001_enum_declarations_are_the_frozen_baseline` | 绿 | 它只管 0001，不欠这一族的行为——不是漏判 |
| `test_no_enum_column_moves_a_live_value` | **红** | 红话逐字：`('qa_session', 'channel') 的第 1 号取值从 'robot' 变成 'bot'` |
| 同批那发**合法末尾摘值** | 未被点名 | 新闸不过紧：A'-2 的 `DocumentSource.ROBOT` 摘得动 |

首跑 `1 failed, 26 passed`；还原后 `uv run pytest tests/test_migrations.py -q` → **27 passed**
（本步之前 25：−1 摘掉的单族守卫，+3 新增）。临时 revision 已删，
`src/kb/db/models/enums.py` 走 `git checkout --` 还原，**本步零 `src/` 改动**——
所以「故意挪一位」这件事只欠一枚从未入库的临时文件，没有污染过模型。

### 3. 摘掉单族守卫，指针同批改道

`test_status_enum_only_grows_at_the_end` 删除，两条理由叠加：它只钉 `ingest_job.status` 一族，
而新闸走的是含同一列的同一条链（0001 五值串 → 0005 六值串）；且它写的是「只能变长」，
会把 A'-2 要做的合法末尾摘值一起拦掉。`_STATUS_ENUM` 与 `_enum_values` **留着**——
`test_reverting_the_status_enum_lands_back_on_the_0001_definition` 仍在用它们。

四处按旧名说话的注释改道到新名字：`migrations/versions/0005_job_rejected_status.py` 两处
（其中「插到中间是这条门禁唯一的盲区」改成「曾是」，并补一句「只追加一枚 rejected」现在由三处交集钉住）、
`tests/test_workers_claim_mysql.py` 一处、`tests/test_mainline_stack_server.py` 一处、
`tests/test_migrations.py` 内部注释一处。判据命令：

```
grep -rn test_status_enum_only_grows_at_the_end docs/ tests/ src/ migrations/ .claude/ CLAUDE.md README.md
```

收口后原始输出 7 行，其中一行是命令自身被 grep 到，**真命中 6 处**：本轮台账 3 处（待办那句、步 A'-1 第 4 节那句按时间点保留、本节自身）、
`docs/progress/p6-round2-readings.md` 2 处（已收口轮次的冻结快照，规矩 25 的例外条款）、
`tests/test_migrations.py` 的 docstring 1 处（写的就是「它顶掉了此前那条」）。
**逐处都是「描述它已被摘掉」或历史读数，没有一处仍把它当活闸引用。**`CLAUDE.md` 那句因此改成不带具名旧闸的写法——活文档留一个不存在的测试名，
下一位会去 grep 然后找不到。

### 4. 基线数与量具边界

- 全量 `uv run pytest -q` → **5472 passed / 20 skipped / 63 warnings（81.39s）**，那一通独占工作树（规矩 24）。
  与 A'-1 那通 5470 的差额 **+2 恰好等于本步的 ±**（摘 1 加 3），逐条对得上；
  所以这不是「同数不同因」那一族——它是能对账的差额。
- `make lint` 绿；`make fmt` 只重排本步这两份文件（370 files unchanged 起步），无顺带改动既有代码。
- **`make type` 绿但射程不含本步改动**：那条命令是 `uv run mypy src`，181 个文件全在 `src/` 下。
  新落的 `tests/migrations_enum_support.py` 与改过的 `tests/test_migrations.py` **没被类型检查过**。
  别把「type 绿」读成「新解析件已过 mypy」。
- 覆盖率数本步**仍不取**（同 A'-1 第 5 节那句：按轮取数排在收口那一格）。

### 5. 未验 / 在册（别读成已全部钉住）

- **离线看不见的一半没扩**：互为前缀放过末尾摘值，而库里若已有被摘那一档的行会撞 1265——
  那一半仍由降级那条形状断言 + 真库复核管（口径在 `rules/migrations.md`）。
- **`server_default` 的字面序仍不判**：两侧同改同样被等价比对洗掉，与 ENUM 同族而没进这一格。
  `SET` 类型列**目前不存在**（判据 `grep -rn "SET(" migrations/versions/` 零命中），所以计划里那句
  「覆盖不到的族（SET、`server_default` 的字面序）」现在只剩后一件。
- **链上「无 0001 基线的列，第一步必须是声明」那一支今天是死路径**：全部表都在 0001 建、
  后续 revision 只 ADD 非枚举列，所以那条断言一次都没被真走过，也就没有用例钉它。
  上面第 2 节那次变异也没经过它（挪的是已有列）。这是本步留在量具里的一处「写了但没被兑现过」。
- **`tests/test_migrations.py` 现在 1341 行**，超出用户级 800 行上限（A'-1 收口时已 1187 行，
  本步净 +154 把它推得更远）。解析件单开一份正是为了不再继续加厚它，但**拆分本身没做**——
  按「等价比对 / 枚举序 / 降级形状」切三领会牵动既有夹具与 docstring 的互相指认，属独立一格，
  登记不顺手修。
- 本步零 `src/`、零 API 面、零迁移：head 仍是 `0005_job_rejected_status`，
  所以 `docs/api.md`、`_COMMIT_QUOTA` / `_CALLS` 那族门禁**不牵连**（不是漏了，是没有）。

## 步 A'-2 的读数（2026-12-15，schema 与配置全清）

阶段 0 的最后一格，也是本轮**唯一动 `src/` 写路径以外**的一格：一次 `DROP`，不是 `ADD`。
计划 §10 三格里拍板的第二格（`user.source` 取整列删除）在这里兑现。

### 1. 落地形状：一枚迁移 + 模型同批，13 个 `src/` 文件

- 新 `migrations/versions/0006_im_layer_removed.py`（**244 行**，`down_revision = 0005`）。
  upgrade 的方向就是删：`external_identity` 整表、八列（`tenant.wecom_corp_id` /
  `user.wecom_userid` / `user.synced_at` / `user.source` / `department.external_dept_id` /
  `department.is_partial` / `qa_session.external_key` / `knowledge_base.is_default`）、
  三枚复合唯一、`document.source` 摘末尾的 `robot`。
- **模型与迁移同批**，不是风格：`tests/test_migrations.py::test_migration_ddl_is_equivalent_to_model_ddl`
  让「删代码不删 schema」结构上不存在（模型不再声明而迁移仍建，红在「多出来」那一侧；反过来也红）。
  改到的模型文件：`db/models/{__init__,acl,content,enums,identity,job,qa}.py`。
- 配置面：`core/config.py` 摘掉六项 `wecom_*`（**留了一段说明它曾在那儿**——老部署的
  `.env` 里那六行不会自己消失，而 pydantic-settings 默认忽略未知键，所以它们是**静默在场**，
  读起来像「还没接」而实际是「不再接」）；`tools/env_example.py` 摘掉那节的标题键
  （字典按字段名 keyed，字段没了那一行不报错，只会让模板注释指向一个不存在的分节）。
- 死代码：`Platform` 与 `IdentitySource` 两枚枚举类整类删（唯一消费者是刚被 DROP 的那些列）、
  `identity.py:ROOT_DEPARTMENT_EXTERNAL_ID` 删常量。判据命令（**要排除旧 worktree**，
  否则 `.claude/worktrees/{compose-mirror,p3-2b-claim,p3-2a-dirty-read}` 三份历史副本会被算成现役命中）：

  ```
  grep -rn --exclude-dir=worktrees "ROOT_DEPARTMENT_EXTERNAL_ID\|IdentitySource\|\bPlatform\b" src/ tests/ migrations/
  ```

- 散文改口六处（`crypto.py` / `models/acl.py` / `models/enums.py` 三处 / `models/job.py` /
  `models/qa.py` / `services/ingest/intake.py` / `services/qanswer/records.py` /
  `services/retrieval/principals.py`）：讲的都是「权限来源」与「三列 vs 两列」，
  列被撤掉后不改口就是**活悬空指认**——`intake.py` 那句「`User.status / role / source` 三列
  都是 `enum_column`」在 0006 之后指的是一个不存在的列，窄读的理由当场失效一半。
- **`SessionChannel.ROBOT` 留在原地**（与 `DocumentSource.ROBOT` 同族而答案相反，
  它在 `web, robot, api` 的中间）。`enums.py` 里因此新写了两段：类 docstring 讲「为什么不能摘」，
  成员行上另挂一条注释点名会拦住它的那条闸（`test_no_enum_column_moves_a_live_value`）。

### 2. 第二处盲区：`_AlterFold._relocate` 两侧共用一个 `cut`

第一处盲区（ENUM 取值序）由 A'-1b 修掉。这一处是**本步现形的**，形状不同、根子同族：

折叠器为了让「模型侧把新列渲染进 CREATE TABLE、迁移侧是独立 ALTER」对上，会把
**本流后来 ADD 的列**从 CREATE TABLE 里摘掉再逐列比对。旧实现两侧共用一个 `cut` 集合，
于是它**顺手把 `dropped` 也当成了两侧的公共裁剪口径**——被 `DROP COLUMN` 摘掉的列
**在模型侧也被一起摘掉了**。后果：「迁移 DROP 了某列而模型仍声明那一列」是**绿的**，
正是本步最该红的那一种写法（删代码不删 schema 的反向变体：删 schema 不删代码）。

0001→0005 从不 DROP 列，所以这个缺陷空转到 0006 才现形。修法只改迁移侧那一刀：

```
cut = frozenset(name for name, _ in added)
if specs:                      # specs 非空 = 迁移侧
    cut = cut | self.dropped.get(table, frozenset())
```

**两半变异各自拿到读数**（同一发变异：0006 撤掉 `knowledge_base.is_default`，
`content.py` 里把那一列声明回去）：

| 折叠器 | 结果 | 含义 |
|---|---|---|
| 修好的（模型侧只砍 `added`） | **红**，`1 failed, 32 passed`，红话点名 `is_default` | 该红的红 |
| 旧的（两侧共享 `cut`） | **绿**，`1 passed` | 盲区复现，与 A'-1b 那一次同形 |

两处变异均已还原。**注意这一发的还原方式**见第 6 条。

同批让折叠器认 `DROP TABLE` 这一形，并挂两条 `AssertionError` 守卫（与既有「认不出的形状一律炸」
同一 doctrine）：撤掉的表**必须**先在本流里被建出来（否则「DROP 一张不认识的表」会被静默吃掉），
以及**不能紧接着又建回来**（那是重建不是删除，走 `create_table` 那一族）。
配五发用例钉住形状，其中一发点名边界：`test_a_dropped_table_the_model_still_declares_is_not_hidden`
——模型仍声明 `external_identity` 时，迁移侧为它建的 CREATE TABLE **不许**被 hide 掉。
`hides(statement)` 因此**只用在迁移侧**（`_migration_statements`），模型侧不接，
方向不对称是刻意的：模型漏建一张表要红在「模型有而迁移没有」那一侧。

另两处 `create_order_respects_foreign_keys` / `test_downgrade_undoes_everything_the_upgrade_creates`
从「只认 CREATE」改成净集合语义（`position.pop(dropped)`、加表级反向断言）。
**这里踩到一处真坑，值得单独记**：降级那半件原先复用了变量名 `dropped_in_upgrade`
——同一个名字被表 / 列 / 约束三种主张绑过三次，于是表级那段**静默减不掉**（不报错，
只是断言的对象一直是列集合）。改名 `tables_dropped_in_upgrade` 才红得出来。
这一族是规矩 10「留痕不许静默」在测试自身上的翻版：一个复用掉的绑定比一个写错的判定更难查。

### 3. 真库那一半：scratch 库 `kb_p7r2` 上的六发

新 `tests/test_migrations_mysql.py`（**264 行**，默认 skip，受 `RUN_INTEGRATION` + 真 MySQL 双门控）。
首跑 **6 passed / 4.77s**。六发按「写错了谁会静默」排序，主读数第一条：

- `test_no_unique_index_is_left_alone_on_tenant_id`——**MySQL 的 `DROP COLUMN` 会把列从索引里摘掉而
  不删索引**，三枚 `(tenant_id, X)` 复合唯一因此会塌成 `UNIQUE(tenant_id)`，
  DDL 期**一声不响**，只在写第二行时撞 1062。修法是先 `drop_constraint(type_='unique')` 再
  `drop_column`。这条判据扫**全库**而不是那三张表——将来谁再摘一个带复合唯一键的列，同一发照样红。
  读数：**全库无 `UNIQUE(tenant_id)`**，口径 2 那条沉默语义没有兑现。
- `test_the_dropped_constraint_leaves_the_surviving_keys`（反向，挡「撤过头」）：`user` 除主键外
  只剩 `uq_user_tenant_username (tenant_id, username)`，逐字还在——那是步 B' 自建登录唯一的键。
- `test_the_schema_at_head_is_the_expected_shape`、`test_the_enum_columns_kept_and_narrowed_read_back`、
  `test_the_migrated_database_matches_the_model_metadata`（进程内 `alembic check`，
  **本文件唯一一条「两边都不是我方生成的文本」的对拍**）、
  `test_downgrade_to_base_empties_the_database`（因此本档对指定库是破坏性的，
  **必须排在文件末尾**——前五发读的是「升完 head 之后库里是什么」）。

**四发变异复验**（每发命中一道不同的闸，还原后复跑 **6 passed / 3.25s**）：

| 变异 | 红在哪 |
|---|---|
| 库里加一枚只含 `tenant_id` 的 UNIQUE | 第 1 道（那条沉默语义） |
| 摘掉 `uq_user_tenant_username` | 第 2 道（撤过头） |
| 把 `document.source` 放宽回三档 | 第 4 道（ENUM 值域读回） |
| 恢复时误写成 `default 'upload'`（模型没声明 server_default） | 第 5 道（`alembic check` 报 `[('modify_default', …)]`）|

**最后一发是自伤而不是设计**：我在还原第三发时用 `default 'upload'` 重建那一列，
而模型侧的 `document.source` 只有 ORM 侧 `default=`、没有 `server_default`，
于是 `test_the_migrated_database_matches_the_model_metadata` 当场红。
**它恰好是这条闸该抓的那一族**（「库里写住了一个模型不认识的东西」），所以读数保留——
修法是 `alter table document modify column source enum('upload','manual') not null;`，不带 default。

### 4. head 之后的库形状现量（并否证 `rules/migrations.md` 那批算术）

现量：**21 张表 / 245 列**（含 `alembic_version`；仅模型表 20 / 244）、**31 个外键**、
`information_schema.statistics` 出行 **135** 而 `count(distinct table_name, index_name)` **106**、
最宽索引降到**三列**（三枚并列：`acl_grant.uq_acl_grant_document_principal`、
`document_acl.uq_document_acl_document_principal`、`document_acl.ix_document_acl_tenant_principal`）。

这批数把 `rules/migrations.md` 里五条在册主张**当场证否**（不是「漂移」，是本步撤了对象）：
「22 张 / 261 列」「22 / 262」「32 外键」「112 distinct / 147 statistics」、
以及那句「最宽的是 `external_identity.uq_external_identity_scope` 四列」——
那张表已整张 DROP。**重算与改口归步 A'-3**，本步只留现量数与判据：

```
uv run pytest tests/test_migrations_mysql.py -q --no-cov -rs   # 需 RUN_INTEGRATION=1 + MYSQL_* 指到 kb_p7r2
```

### 5. `test_mainline_stack_server.py` 的字面量改口——**继承来的，不是复核来的**

那一档 `test_the_database_under_test_is_the_migrated_one` 钉的是四个冻结字面量
（表数 / 列数 / `alembic_version` / `ingest_job.kind` 的 ENUM 定义串），0006 之后必须改口否则它红。
**但本步没有在四样前置的隔离栈上复跑那一档**——新字面量的出处是第 3 节那座 scratch 库，
不是 `make up-local-stack` 那座。这一点写在用例 docstring 里，也要写在这里：
**别把这句读成「L1 已复核」**。它仍是替身级改口 + 另一座库的读数，等收口那一格再跑。

### 6. 一处**自我制造的**还原事故（教训，不是产品事实）

第 2 节那发变异要还原 `src/kb/db/models/content.py` 时，我用了 `git checkout -- <文件>`。
它退的是 **HEAD**，不是「变异之前那一刻」——于是连同本步在该文件的 A'-2 改动一起抹掉了
（`KnowledgeBase.is_default` 那段四行说明）。已按逐字内容改回，并用
`git diff --stat`（该文件 4 insertions / 2 deletions）+ `make lint` +
`tests/test_migrations.py` 33 passed 三件复验。

**规矩**：撤自己刚下的变异要用**反向 Edit**，不要用 VCS 回滚——
`git checkout --` 撤销的是「该文件本轮的全部改动」，而工作树里同时住着本轮改动与变异。
这条与 A'-1 第 2 节那句「`git revert` 会错收回三件东西」是同一族教训的不同尺度。

### 7. 一处**既有**的量具污染（本步撞到，非本步引入）

`uv run pytest tests/test_migrations.py tests/test_db_content.py -q` 会红一发
`test_current_version_pointer_is_nulled_when_version_deleted`（`assert 1 is None`），
而两份文件各自单跑全绿（21 passed / 33 passed）。**在 HEAD（`6c2c8b4`，不含本步改动）上同样红**：

```
git worktree add -q --detach /tmp/x HEAD
cd /tmp/x && PYTHONPATH=src <仓内 venv>/bin/python -m pytest \
  "tests/test_migrations.py::test_no_table_is_left_out_of_the_migration" \
  "tests/test_db_content.py::test_current_version_pointer_is_nulled_when_version_deleted" -q --no-cov
```

**已定位到机制**（不是「次序敏感」一句含糊话）：`tests/test_migrations.py` 里那几发跑
`Base.metadata.create_all(mock_engine)`（MySQL 方言）时，SQLAlchemy 会为 `use_alter=True` 的约束
把该 `ForeignKeyConstraint` 对象的 `_create_rule` 就地设成
`_CreateDropBase._create_rule_disable` 并**永不还原**——`Base.metadata` 是**进程内全局**的，
于是**此后**任何一次 `create_all`（含 `conftest.py` 里那枚内存 SQLite 夹具）都不再渲染
`fk_document_current_version`，`ON DELETE SET NULL` 当场不存在。探针两次读 `document` 的
`sqlite_master.sql` 逐字对照：干净进程里那条内联外键在，跑过 mock 之后它没了。
走 `use_alter` 的**只有这一枚外键**（判据 `grep -rn "use_alter=True" src/ migrations/` ⇒ 两处，
`db/models/content.py` 声明 + `migrations/versions/0001_initial.py` 同形重述，是同一个约束的两份写法），
所以受害者只有这一发用例——但**同一夹具的其它用例从此失去这条外键的兜底**，只是今天没有用例依赖它。

`make test` 看不见它是因为**文件名字序**：`test_db_content.py` 排在 `test_migrations.py` 之前。
**本步不修**（它是既有缺陷，混进 A'-2 会让「schema 全清」这笔提交里分不清哪条红是本步造成的，
与 A'-1 那句「三格不合并提交」同一理由）。**在册待修**：修法要么给 mock 那一发用完之后复原
`_create_rule`，要么把模型侧的 DDL 生成搬进一份 `MetaData` 副本；两种都要配一条
「跑过迁移侧渲染之后再建一次 SQLite」的用例，否则它是靠字序活着的。

### 8. 基线数（独占工作树那一通已跑）

`make test` 在全部文档落完之后独占跑了一通（工作树无并发改动，规矩 24）：
**5470 passed / 1 failed / 21 skipped / 63 warnings / 94.33s**。那唯一一发红是
`test_env_example.py::test_the_committed_template_matches_the_generator`——
`.env.example` 由 `Settings` 反向生成而该文件对我禁写，**等用户跑 `make env-example`**，
不是待修的代码。差额与 A'-1b 那通（5472 / 20）**逐条对得上**：

```
5472  A'-1b
  +6  tests/test_migrations.py  27 → 33（第 2 节那批新闸与自测）
  -2  tests/test_db_identity.py 12 → 10（ExternalIdentity 那两发的对象已不存在）
  -1  tests/test_db_ops.py      20 → 19（test_web_sessions_may_have_null_external_key；
      同一条 NULL 语义仍由 test_db_acl.py::test_everyone_placeholder_cannot_be_duplicated 钉着，
      删的是用例不是事实——该文件 docstring 已写明）
  -4  tests/test_env_example.py  _CREDENTIALS 10 → 6（摘掉四枚 wecom_* 凭据位）
  -1  唯一那发红从 passed 挪进 failed
= 5470 passed / 1 failed，skip 20 → 21（新文件的模块级 skip）
```

**用户跑完 `make env-example` 后复测（同日，工作树只多那一枚模板）**：
`uv run pytest tests/test_env_example.py -q` → **43 passed**，全量 →
**5471 passed / 0 failed / 21 skipped / 63 warnings / 80.06s**。
所以本步的**最终基线是 5471 / 0 / 21**，上面那通 5470 / 1 是「模板还没重生成」中间态的数——
两个数都留着，因为差额 `+6 −2 −1 −4` 恰好算到 5471，那枚 −1 只是同一发从 passed 挪进又挪回 failed 之外
的一项，**别把它读成一次回归**。模板改口的内容与生成器 dry-run 一致（66 键 → 60 键，
新文本零 `wecom`），所以这一格没有手工维护模板（`.env.example` 只由 `make env-example` 生成，那条纪律没破）。

提交次序上也留一笔：`fb56248`（45 文件，**带那一发已知红**）先落，模板随后单独一枚 `chore:`。
按「提交前始终在本地进行测试」的字面读法前者是不合格的，此处按「红的归因已写明是待用户跑、
不是待修代码」处理——**这是判断，不是既有口径**，若判错该改成 amend 或先等模板。

`make lint` 绿；`make type` 的射程**不含 `tests/`**（那条命令是 `mypy src`），
所以本步新增两份测试文件**没被类型检查过**——同 A'-1b 第 4 节那句，别把「type 绿」读宽。

### 9. 未验 / 在册（别读成已做）

- **ENUM 摘末尾值的「序号不动」这一半没有拿历史行验过**。`kb_p7r2` 现状已现量（判据见下），
  `document` / `user` / `tenant` / `ingest_job` **四表全 0 行**、`alembic_version` =
  `0006_im_layer_removed`、`document.source` 的 `column_type` = `enum('upload','manual')`。
  所以第 3 节那条 ENUM 读数是**形状侧的**（列定义回到两档），不是「先塞一行 `robot` 再摘末尾再读回来」。
  口径 4 那句「库里已有被摘那一档的行 ⇒ strict 撞 1265 / 非 strict 折成空串」
  同样只在有行的库上量得到。真上线前这一列要先 `count(*)` 一次——
  **这句话今天仍只在迁移 docstring 里，没有用例兑着**。现量判据（不读 `.env`，凭据走容器自身 env）：

  ```
  docker exec kb-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -e \
    "select version_num from kb_p7r2.alembic_version; \
     select \"document\", count(*) from kb_p7r2.document; \
     select column_type from information_schema.columns \
       where table_schema=\"kb_p7r2\" and table_name=\"document\" and column_name=\"source\";"'
  ```
- **`test_mainline_stack_server.py` 的四个字面量是继承来的**（第 5 节）：出处是 `kb_p7r2`，
  不是四样前置齐备的那座隔离栈。那一档本步**没跑**。
- **`.env.example` 已由用户跑 `make env-example` 重生成**（那一发转绿，读数见第 8 节末）。
  仍要在册面留着这句：老部署的 `.env` 里那六行 `wecom_*` 不会自己消失，pydantic-settings 默认忽略未知键，
  所以它们是**静默在场**——`config.py` 那段说明是唯一的记号，没有闸会红。
- **第 2 节那处折叠器盲区修的是判据，不是全清**：`DROP COLUMN` 之后模型侧仍声明 → 现在红；
  但「模型侧改了列名而迁移只 DROP 旧名」这类**改名**形状今天仍不在射程内
  （`ALTER ... CHANGE` 那条在 A'-1b 就是「刻意报错而不是跳过」，接住它得先决定改名那一半归谁）。
- **第 7 节那处 `_create_rule` 污染在册未修**，判据与两种修法写在 `rules/migrations.md` 新增那条里。
- **`rules/migrations.md` 那批算术仍是旧数**（22 张 / 261 列 / 32 外键 / 112 distinct / 147 statistics /
  「最宽的是 `external_identity.uq_external_identity_scope` 四列」）——第 4 节已现量证否，
  **重算归 A'-3**，本步只补了两条新的判据条目（`_create_rule` 污染、裁剪集不对称）。
  同一批要接的还有 `docs/api.md` 余下的 IM/机器人行、README 起栈一节与那张断掉的阶段表（A'-1 第 6 节登记的）。
- **计划里那句「三枚按字面量点名 IM 的 AST 闸」被本步自己的 grep 否证**，A'-3 因此**没有这一格**：
  `tests/test_model_access_wiring_closed.py` 这个文件不存在（`git grep ... HEAD -- tests/` 也零命中，
  不是本步删的），那两枚闸名 `test_the_wecom_namespace_is_confined_to_two_places` /
  `test_the_wecom_user_id_keys_are_filtered_at_one_call_site` 全仓零命中，
  `_IDENTITY_STEMS` 住在 `src/kb/services/agent/gate.py` 并由 `tests/test_agent_gate.py` 钉着，
  **不在** `test_agent_layering.py`。这是「计划把待查项写成已定项」的形状，与第 5 节那条同族——
  写下的名字没有一条跑过判据。**本步的现量残留**（三条命令，别只看数）：
  `grep -rn "wecom" src/` → 3 行，全是讲「这里曾经有六项」的历史注释（`tools/env_example.py` 一枚、
  `core/config.py` 两枚），不是活引用；`grep -rn "wecom" tests/` → 5 行 / 4 个文件，其中
  `tests/migrations_enum_support.py` 那两行是**冻结的 0001 锚**（`SCHEMA_0001_ENUMS` 必须保留 0001 的
  取值与声明序，改成现在时反而是坏），其余三行是历史注释与本步第 3 节自己的读数文本；
  `grep -rn "wecom" migrations/` → 15 行，分成 `0001_initial.py` 5 行（初始 schema 本体，不动）与
  `0006_im_layer_removed.py` 10 行（DROP 清单 + downgrade 重述，本步产物）。
  **所以「IM 字面量已全清」这句不成立**，成立的是「活引用已全清，字面量只留在锚点、历史文本与本步产物里」。
- **`tests/test_migrations.py` 现在 1541 行**（A'-1b 收口时 1341，本步净 +200），
  用户级 800 行上限的债继续加深，拆分仍未做（同 A'-1b 第 5 节那条）。
- 覆盖率数本步**不取**：按轮取数排在收口那一格（`kb-round-closure`），且那一通要独占工作树——
  第 8 节那一通是 `make test`，不带 `--cov` 口径的行表。
- **scratch 库 `kb_p7r2` 留在主栈 `kb-mysql` 容器里未删**：拆栈授权只含核残留与临时产物 `rm -P`，
  删库要用户明说。**容器现量只有两枚业务库**（`SHOW DATABASES` ⇒
  `information_schema / kb / kb_p7r2 / mysql / performance_schema / sys`）——P6 第四/五轮那两枚 `kb_p6r4` / `kb_p6r5`
  已于 2026-12-15 由用户处置掉，**而那次处置没提交进仓**，所以 `CLAUDE.md` 现状段那句
  「三枚 scratch 库仍住在主栈未删」与实况不符。本轮不改它（那句话记的是第五轮收口时的状态），
  在这里登记现量：**下一轮要复现并发读数，起点是升 `kb`（停在 `0001`，落后 head 五枚）或新建带轮次锚点的库名。**

---

## 步 A'-3a 的读数（2026-12-15，`rules/migrations.md` 那批算术改口重算）

零 `src/` 零 `tests/` 改动，只动 `.claude/rules/migrations.md`（+101 / −3，现量 377 行）。
它接的是步 A'-2 第 4 节留下的那句「重算与改口归步 A'-3」。

### 1. 四条改口 + 一条新分栏

1. 2026-12-11 段末那句「最宽的是 `external_identity.uq_external_identity_scope` 四列」前面加**当时**，
   并在同一段挂出过期声明：那枚对象是被整张 `DROP TABLE` 撤掉的，**不是数值漂移**。原读数一字不改地留着。
2. 「这批**不随提交重跑**（CI 无 MySQL）」那句下面补一条：本轮**破了两次例**——
   A'-2 把「升 head → `downgrade base` → 升回 head → `alembic check`」搬进
   `tests/test_migrations_mysql.py`（真库、scratch、默认 skip），A'-3a 对同一个库重算对象数。
   同时钉死一句：`make test` 全绿**不包含**这两次（skip 是静默的，看 passed 数与 `-rs`，不看退出码——规矩 24）。
3. 步 L 那两条各补一句 0006 之后的对照：11 条外键自动索引**逐字不变**并给出为什么不变，
   26 列注释降到 23 且**那句「样例 `department.external_dept_id` 回读原样」的样例列已被 DROP**——
   它作为判据今天不可用，这一点必须写出来，否则下一位会照着那条 SQL 去数一个不存在的列。
4. 新增小节「0006 之后的库形状」：两栏对象数表 + 六条差额归因 + 两条可复现判据命令 + 四条量具假读数。

**历史读数不覆写**这条是刻意选的：规矩 25 那句「改它等于用今天的行号重写昨天的读数」讲的是行号，
同一 doctrine 用在数上成立——2026-12-11 的 `148 - 113 = 35` 是那次空库对拍的证据本体，
把它改成 `135 - 106 = 29` 就抹掉了「0003 那两条复合唯一各多出一列行」那条归因。
做法是**在原句旁边挂过期指针**，新数另起一栏。

### 2. 这次是「算平」，不是「两组数摆在一起」

A'-2 第 4 节给了现量数但没给对账链，本步把它接上，三条都闭合：

- **库里（不含版本表）105 = 模型声明 94 + InnoDB 自动 11**。那 11 条按名复验与步 L 那份**逐字相同**，
  判据是 `statistics` 与 `referential_constraints` 按 `index_name = constraint_name` 相连（`seq_in_index = 1`）
  数出 11，再逐条点名比对——不是靠肉眼觉得一样。为什么删了一张表却没动这份名单：
  `external_identity.user_id` 那条外键本来就有模型声明的 `ix_external_identity_user_id` 兜着，从未进过名单。
- **外键 31 枚 = 11 条自动 + 20 条被现成索引兜住**（0006 之前是 11 + 21）。这把上面那句从
  「看起来一样」升级成「按名点过」。
- **声明键 −7 全部点名**：`external_identity` 的 4 枚（主键 + 两枚 `Index` + 那枚四列 `uq_..._scope`）
  加三条显式 `drop_constraint` 的复合唯一。0006 之前的 101 不是凭记忆写的——
  把 `fb56248^` 的 `src/` 用 `git archive` 解到 `/tmp` 跑同一个探针脚本，量到
  `表 21 / 列 261 / Index 60 / UC 20 / PK 21 / FK 32 / 声明键 101`，**与步 L 那句逐字对上**。
  这一步是「用读数接历史读数」，不是「用历史文本接历史文本」。
- 两口径差额 35 → **29**（`135 - 106`），多列索引 26 个；注释列 **23 / 23**（模型侧与库侧同数，
  且库里 23 条全部含非 ASCII，`column_comment<>''` 与 `regexp '[^ -~]'` 两口径同数）。

### 3. 本步踩到的四条量具假读数（已回填进 rules）

- 算 `sum(seq_in_index - 1)` 写成 `count(*) - count(distinct table, index, column)` **恒为 0**——
  statistics 本来就按那个三元组唯一。我第一版就把这条错数抄进了草稿，靠「29 而不是 0」才发现。
- MySQL 正则里 `[[:print:][:space:]]` 这类 POSIX 字符类**配中文注释恒不匹配**，
  于是「非 ASCII 注释列」量出 0。可用形状是 `regexp '[^ -~]'`。
- `information_schema.check_constraints` 在 8.4 上**没有 `table_name` 列**（`desc` 只有
  `CONSTRAINT_CATALOG / CONSTRAINT_SCHEMA / CONSTRAINT_NAME / CHECK_CLAUSE`），
  写 `select table_name …` 得 `ERROR 1054`；CHECK 归因只能靠约束名
  `ck_label_assignment_exactly_one_target`。前一条查询里我还试过 `entity_type` 与
  `information_schema.constraint_table_usage`——**两者在这台上都不存在**（1054 / 1109）。
- `information_schema.tables.table_rows` 对 InnoDB 是**估算值**：判「库里有没有行」要逐张 `count(*)`。
  本步正是这么数的，二十张模型表全 0，全库只有 `alembic_version` 1 行。

### 4. 否证与未验（别读成已做）

- **本步把 A'-2 第 9 节那条在册项的射程写窄了**：那句说「`document` / `user` / `tenant` /
  `ingest_job` 四表全 0 行」，本步逐张数到**二十张全 0 行**。原句不算错但它是**下界不是全量**，
  读起来像只数了四张——已在本步的 rules 文本里按全量写。
- **ENUM 摘末尾值「历史行序号不动」那一半仍然没验**，且本步让它更清楚而不是更含糊：
  `kb_p7r2` 二十张表零行，所以这座库**结构上给不出**这个读数。A'-2 第 9 节那条继续在册。
- **主栈 `kb`（停在 `0001`）本步仍未升、仍未跑** `make migrate` / `downgrade base` / `alembic check`。
  本步所有数都住在 `kb_p7r2`；`test_mainline_stack_server.py` 那四个字面量依旧是**继承来的**
  （A'-2 第 5 节），A'-3a 没复核它。
- **本步未跑 `make test`**，理由是它零 `src/` 零 `tests/` 改动，且**没有任何文档闸读 `rules/**` 的内容**——
  判据：`grep -rn "claude/rules" tests/ | grep -cE "read_text|open\(|Path\("` 量到 **0**
  （`grep -rn "claude/rules" tests/` 本身有 13 处命中、分布在 10 个文件，全在 docstring 与注释里，
  没有一条打开文件）。所以本步不改基线数，
  `5471 passed / 0 failed / 21 skipped` 仍是 A'-2 收尾那一通的读数，**别挂到 A'-3a 名下**。
- 规矩 25 的三形状复扫本步已跑，新增文本零命中（`git diff -- .claude/rules/migrations.md` 里
  `^\+` 行过 `(:[0-9]{2,})` 与 `\.(py|md):` 两个模式，无输出）。
- A'-3 剩下的四格（`rules/acl.md` / `rules/http-entry.md` / `docs/api.md` / README）本步**未动**。
- **本步顺手修掉一处 `docs/progress.md` 的表格断行，但只修了自己那一行**：GFM 的表格行**不能跨物理行**，
  而 `progress/p7-round2.md` 那一行从 A'-2 起就被硬换行拆成多个物理行（HEAD 上是 18 行，
  本步文本落笔后 26 行；渲染时表格在那里就断了，后面的续行变成表外段落）。
  已把它折回**一个物理行**（现量 2413 字符）。
  **同一张表里还剩 21 处这样的续行**，全在 `progress/p6-round5.md` 那一行（P6 第五轮收口时写下的，
  不是本轮引入），本步**未动**——它不影响任何闸，只影响渲染，且改它要重排别人写下的文本。
  判据（数表内不以 `|` 开头的物理行）：
  `python3` 读 `docs/progress.md`，从 `^\| 文件 \| 内容` 那行扫到空行，`startswith("|")` 为假的即续行；
  现量 **11 个表格行 / 21 个续行**（HEAD 那通是 11 / 38，本步文本落笔后 11 / 46，
  折行收掉 25；余下 21 全在 `progress/p6-round5.md` 那一行）。
  同族在册还有 README 那张阶段表（A'-1 第 6 节登记的断行），属 A'-3e。

---

## 步 A'-3b 的读数（2026-12-15，`rules/acl.md` 权限来源改口 + 离职那笔债换档）

零 `src/` 零 `tests/` 改动，只动 `.claude/rules/acl.md`（316 → 418 行，`git diff --numstat` 量 +127 / −25）。
本格的目标不是「把『企业微信』三个字换掉」，而是让那一层的口径与**库里现在有什么、代码真算什么**对齐——
所以四节里有三节是现量，两节是否证。

### 1. 改口分两类：沿革留着读，现役假话当场换

1. **首节「权限来源」**：从「企业微信通讯录同步下来的组织树」换成「本项目自己维护的自建组织树
   （`user` / `department` / `department_closure` / `department_membership`）+ 导入时打的标签」，
   并**保留旧措辞作为一句带日期的沿革**。同段那句「换来源不换结论」是刻意写的：
   「外部文档导入仍在范围外」这条原本由三个前提支撑，死的只有 IM 那个，
   所以结论留着、依据换成「外部平台的 ACL 没有通路映射进自建名册」——
   计划 §4 明令「不要顺手删掉整句」，本步按那句执行。
2. **首节里「机器人入口」那一项摘掉**，同时登记它为什么不能连带摘枚举值
   （`SessionChannel.ROBOT` 在声明序中间，判据住在 `rules/migrations.md` 的 ENUM 一族）——
   只留指针不复述，避免同一事实两份真值。
3. **五处「P7 通讯录回调 / 属 P7 通讯录」的旧名**改成具体落点：`services/roster/`（步 C'）、
   `processes/bootstrap.py`（步 D'）、运维脚本。每处保留「2026-12-15 之前这里写的是…」半句，
   让后来人看得见那次裁定动过哪里。运维那一支顺手补一条现量：
   仓内**没有** `scripts/` 目录（`ls -d scripts` 退 1），所以「脚本直调」今天只是口头在册的调用方。
4. **`DRIFT` 自动通路那句**原本挂「属 P6/P7」：P6 已收口、P7 已换成自建轮且没排它，
   所以改写成「**今天不属于任何一轮**，是一支明确在册的未落项」——它不是「等下一轮」，
   而是没人认领。这是五处里唯一一处改完射程变**大**而不是变小的（原来读起来像已排期）。

### 2. 四条只有读代码才写得出的新读数

- **两半都没有生产者**：组织那半 `user` 零生产写者、另三张零 ORM 写者；
  标签那半 `Label` / `LabelAssignment` 同样零写者——所以「导入时打的标签」这一半
  **从来没过写端**，不是「IM 撤了才悬空」。判据口径是「ORM 构造点」，命令已写进 rules
  （六条 `grep … | grep -v 'class \|Mapped\[\|ForeignKey\|#'` 全 0，加 `insert(` 兜查滤 `user|depart|label` 也 0），
  2026-12-15 本步复跑六行仍是 0。
- **九档触发点分档现量**：只有**四档**有生产发射方（`DOCUMENT_LEVEL_CHANGED` 在
  `services/ingest/intake.py`、`VERSION_ACTIVATED` 在 `workers/hop_index.py`、
  `GRANT_ADDED` / `GRANT_REVOKED` 在 `services/acl/grants.py`，四处调用点三份文件），
  零发射的是**五档**——四个组织事件**加上 `DOCUMENT_OWNER_DEPT_CHANGED`**。
  最后一档是本步新读出来的，值得单独点名：它属**会重写 `document_acl` 并同步索引**那一族，
  而 `document.owner_dept_id` 的唯一写者是受理期那次快照（`intake._resolve_owner_dept`），写完不再动
  ⇒「改一篇文档归哪个部门」今天**既无端点也无通路**，日后开写端时派发必须同批接上。
- **「+ 缓存失效」那半句今天只有前半成立**：查询侧 `retrieval/principals.py` 每次现算
  （闭包 / 归属 / 用户状态逐条现读、离职与停用 fail-closed），所以收权本来即时；
  而 `CacheScope` 四档**全仓零消费者**（只有 `recompute.py` 自己写进计划表，没有一处读它），
  `TOPIC_PRINCIPALS_STALE` 同属「outbox 三 topic 零生产者」那一族。
  于是那四档 plan 的**实效**只剩 `job_kind=None` + `rewrite/sync=False`。
  rules 里因此加了一条前向约束：**日后真加主体缓存那一格必须同批把 `cache_scope` 接上**，
  否则那半句此刻替产品许下的诺（「部门移动后旧主体集不会复用」）第一次变成真问题。
- **`phone_digest` / `email_digest` 连设计上的读者也没有**：`src/` 里只有 `db/models/identity.py`
  的列声明，外加 `services/acl/guards.py` docstring 一句「别整行加载以免顺带把摘要读进内存」的
  **反面**引用——没有任何一条查询按这两列过滤。所以「唯一读者是权限主体匹配」是意图不是现状，
  rules 里那句按「现状是零读者、零写者」改写。

### 3. 否证：本步推翻的四处在册措辞（含一处推翻后仍留在册）

1. **`CLAUDE.md` 硬规矩 2 与本层旧措辞「四张表零 ORM 写者」不再成立**——第四张 `external_identity`
   已被 `0006_im_layer_removed` 整表 DROP。成立的是「三张 + `user` 零生产写者」。
2. **`dept_admin` 那条未收口的理由被否证**：原文写「需要『文档归哪个部门』这条新数据」，
   而那条数据**已经在了**（`document.owner_dept_id`）。缺的不再是列而是它的**可信度**——
   `department` / `user` 零写者 ⇒ 真实部署下根本走不到（身份层先 403），
   只有测试夹具灌进行的那些行库才拿得到非 NULL 归属部门。
   同批补一条入参形状现量：`guards.require_grant_admin` 只吃 `session` / `tenant_id` / `user_id`，
   **没有 `document_id`**，要判「这篇归哪个部门」得先扩签名。
3. **「刻意不排」那半句自带一个假话**：它写着「正确处置是查询期展开自然收窄 **+ 缓存失效**」，
   而后半今天没有对应机制（见第 2 节第三条）。定案本身**不因三家 IM 作废而翻**——
   「排 job 会把收权推迟到有 worker 领到它那一刻」的论证与来源无关——所以留定案、改那半句。
4. **`core/crypto.py` 模块 docstring 那句「pepper 只从环境变量读取」与实现对不上**：
   `digest_pii` 的 pepper 是**显式入参**，`src/` 里没有任何一处读那个环境变量
   （`grep -rn "PII_HASH_PEPPER" src/` 只命中一次，命中在 `RuntimeError` 的**字符串文本**里），
   且 `core/config.py` 的 `Settings` 里**也没有这一项**（`grep -in pii src/kb/core/config.py` 零命中）。
   **本步不改它**——A'-3 只动文档面，`src/` 那批残留另起 A'-3f（见第 5 节）。
   这一条是第 3 节里唯一「推翻但不在本格射程内修」的，所以只登记不处置。

### 4. 离职那笔债：从「以后的事」换成本轮必须判

原措辞是「等 P7 通讯录那轮判」，而 P7 现在就是自建轮，**没有下一轮替它收尾**。
裁决没下之前，rules 里钉住三条现量与两句禁令：

- ①「离职」这个状态**今天连落库通路都没有**：`User(` 在 `src/` 零构造点、`left_at` 零写者，
  `UserStatus.LEFT` / `DISABLED` 只在 `retrieval/principals.py` 的 `_STOP_GRANTING_STATUSES` 里作为**读**出现。
- ②所以那条 grant 今天的实际危害**不是越权**（查询侧对同一人已 fail-closed 403），
  而是账面残留 + 索引里多一条永不被出示的 `user:{id}` 主体。
- ③要裁的命题是「离职是否**级联撤** `acl_grant`」以及由谁触发——候选只有步 C' 的
  `disable_user` / 离职写端，或一支一次性清点脚本。
- 两句禁令：**别写「离职即失权」**（那是未裁的结论），**别在 `add_grant` 补第二份判据**
  （那是第二份真值来源）。既有的 `test_a_departed_user_can_still_be_granted_today` 只钉现状，不钉结论。
- 同时补上本格新写的对外口径形状：「**读端已就位、写端未兑现**」——
  `api/identity.py` 把「查无此人 / 跨租户 / 已软删」挡在任何文档读之前（403，
  与 `retrieval/principals.py` 的 `_unknown_user` **刻意逐字同句**，user id 因此不可枚举），
  所以库里没名册时的下场是**进不来**，不是「进来但算出空集合」。
  这两者对调用方完全不同，写任何「权限怎么算」的对外话术按前者写、不按「组织树已经在了」写。

### 5. 新登记 A'-3f：`src/` docstring 的 IM 残留（本步不动，另起一格）

`rules/acl.md` 里那句「属 `src/` docstring 残留一族（见台账步 A'-3b 的登记）」**在这里兑现**。

- 全量扫描（19 个文件 / 36 行命中）：
  `grep -rlE "通讯录|变更回调|机器人|企业微信|企微|wecom|钉钉|飞书" src/`
- 其中**仍把 IM 当现期或未来**的现役口气是 **16 处 / 11 个文件**，A'-3f 的射程就是它：
  `api/acl.py`（两处）、`api/search.py`（「即机器人走的工具」——与 `docs/api.md` 那四处**同一族既有误标**，
  把现役 agentic 通路叫机器人，早在裁定之前就错了）、`core/crypto.py`（「通讯录结构」→「名册结构」）、
  `services/acl/{__init__,guards,materialize,recompute}.py`（`__init__` 那句入口清单含「机器人」；
  `recompute.py` 三处：「每天通讯录同步都会重写整个向量库」、两处「企微事件 id」当批次键示例）、
  `services/agent/{context,gate}.py`（`gate.py` 把 `userid / open_userid / unionid / mobile` 归因给
  「企微（P7 身份源）」——那是规矩 19 那道闸的入参清单，换身份源后**判据要不要跟着换**要现读，不是改措辞）、
  `workers/{dispatch,handlers}.py`（各留一句「剩下一个入口是通讯录回调（P7）」）。
- 其余 **20 处是沿革**，句式自带日期锚（「之前这里的注释写的是…」「曾有 `ROBOT="robot"`…」），
  由 A'-2 写下，**保留不改**——`db/models/{identity,enums,qa,content,acl}.py`、`core/config.py`、
  `tools/env_example.py`、`services/qanswer/records.py`。
- **一条量具读数**：我试过把这两族用一条 grep 分开（追加
  `| grep -vE "之前|曾有|作废|裁定|随三家|全部移出|整族"`），得 23 处、其中 7 处仍是沿革
  （`config.py` 那两行用的是加粗的「**曾经**」、`identity.py` 那四行用的是「没有 `is_partial`：那个概念说的是…」句式）。
  所以**这个拆分是人工判的，没有干净正则**。A'-3f 落笔时按文件逐处判，别拿那条 grep 当验收；
  按规矩 25「写计数债必须同时写判据命令」，上面两条命令就是这笔债的判据，
  而 16 / 20 这个拆分本身要连这条「拆不干净」一起读。
- **【步 A'-3c 追加，2026-12-15】上面那个 16 / 11 是下界，判据词族漏了一族。**
  改 `rules/http-entry.md` 时读到 `src/kb/api/identity.py` 的模块 docstring，才看见它还留着
  「ACL 那条吃的是**我们自己库里存下的** `external_id`」——那是**现役假话**而不是沿革
  （`external_identity` 整表已随 `0006` DROP，`principal_ref` 今天吃的是数值 id；rules 那侧本步已改口）。
  我那条 grep 只跑 IM 词族（`通讯录|回调|机器人|企微|wecom|钉钉|飞书`），**结构上抓不到它**——
  它不含任何一个 IM 词，只含一个已消失的列名。补跑
  `grep -rnE "external_id|external_identity" src/` 得 5 处，其中 4 处是沿革
  （「已由 0006 DROP」「曾是全库最宽的唯一索引」一类，带日期锚），1 处正是这条。
  所以 A'-3f 的射程按两族并集是 **17 处 / 12 个文件**，不是 16 / 11。
  **这条留着不复述成「以后注意」**：它讲的是一类量具失效形状——按**旧名字**扫残留，
  扫不到那些**只提旧对象而不提旧名字**的句子。

### 6. 未验 / 在册（别读成已做）

- **本步未跑 `make test`**：零 `src/` 零 `tests/` 改动，且没有任何文档闸读 `rules/**` 的内容
  （判据沿用 A'-3a 第 4 节那条：`grep -rn "claude/rules" tests/ | grep -cE "read_text|open\(|Path\("` 量到 0）。
  基线数仍是 A'-2 收尾那一通的 `5471 passed / 0 failed / 21 skipped`，**别挂到 A'-3b 名下**。
- **`_unknown_user` 的归属核过**：它在 `services/retrieval/principals.py`，**不在** `api/identity.py`
  （`grep "def _unknown_user" src/kb/api/identity.py` 零命中）。
  rules 里因此写成「`api/identity.py` 的 403 与 `retrieval/principals.py` 的 `_unknown_user` 逐字同句」，
  而不是把那道防线安在身份层——两处各是各的实现，**同句不同源**，这恰好是它容易漂的地方（未加对拍闸，在册）。
- **规矩 25 三形状复扫已跑**：`.claude/rules/acl.md` 全文对 `\.(py|md):[0-9]+`、`\.(md):[0-9]+`、
  `:[0-9]{3,}` **三形零命中**（新增文本与既有文本一起过，不是只过 `^\+`）。
- **本步顺手把三条新引入的超长行折回**（166 / 177 / 168 字符 → 全部 <150）。
  不是格式洁癖：这份文件 HEAD 上只有两行超过 150（199 与 201），其余主流宽度 <150，
  加三行 166+ 会把这份的宽度基线带偏。折行只落在标点边界，未动措辞。
- 四个组织事件的「定案不改」本步**只在文档里成立**：`PLAN_TABLE` 那四行今天仍是
  `job_kind=None`，兑现方是尚未开工的步 C'。别把本步读成「部门移动会自动派发」——
  第 2 节那条分档读数就是防这一句的。
- A'-3 剩下的三格（`rules/http-entry.md` / `docs/api.md` / README）本步**未动**——`rules/http-entry.md` 由紧随的 A'-3c 接走，读数另起一节。

---

## 步 A'-3c 的读数（2026-12-15，`rules/http-entry.md` 的 `identity_source` 档位 + 一句「库里存下的 `external_id`」）

零 `src/` 零 `tests/`，只动 `.claude/rules/http-entry.md`（900 → 927 行，`git diff --numstat` 量 +31 / −4）。
本格与 A'-3b 同族（把作废的 IM 口径换成现役事实），但多一件事：这一层是**唯一一处**「`identity_source`
的第三档已有定案、却没有兑现方」的地方。所以它写成**「已定案、未落地」**而不是顺手落代码——
落代码是步 B'，而 B' 撞的那堵墙（HTTP 侧提交点配额）计划里就标着「要用户先点头」。

### 1. 新增一条 bullet：第三档钉的是三条**会静默**的口径

不写实现，写落笔时不能漏的三条——三条的共同点是漏了都不红：

- ①**默认值不动**。加档 ≠ 放开：不显式配置的部署仍是一律 401，即「红在请求上而不是红在配置上」。
  所以 `README` 起栈一节 + 按档位各写一句的告警必须同批改（归 A'-3e 与步 B'），否则默认档换形状这件事没人说过。
- ②**登录期与运行期的判据是故意不对称的**。定案 3 那句「绝不重复查询层已经做过的裁决」管运行期；
  登录期**必须**判「这行在不在、口令对不对、走没走」。不写清分工，日后一定有人去「统一」掉它——
  统一运行期那半就是拆掉不可枚举防线，统一登录期那半就是登录不校验口令。两个方向都坏，所以两句都写。
- ③**登录要写会话行，因此只能走既有 `get_session` 通路、服务层只 flush**：
  `tests/test_app.py::_COMMIT_QUOTA` 把 HTTP 侧提交点钉在**恰好两处**，开第三处是重新裁决
  `CLAUDE.md` 规矩 5，不是写代码的事（计划 M1 那一格）。

同一条 bullet 另外钉住两句容易漂的定位：`trusted_headers` 是**永久的网关部署契约**、
不是「等真登录来了就删的临时件」（否则要连带重做 `warn_trusted_identity` 那套告警与它的变异复验）；
第三档**不用 JWT** 的理由挂在本仓已经花过的本钱上（步 R 量过真 standalone 的撤后窗口、步 AC 给墓碑立了唯一写者），
**不是**挂在通用安全话术上——同一个结论，前一种写法可核、后一种不可核。

### 2. 现量：加第三档今天**不红任何闸**

三条判据（可复现，别只读结论）：

```bash
grep -rln identity_source tests/ | wc -l                                        # 18
grep -rn identity_source tests/ | grep -E "Literal|__args__|model_fields|get_type_hints"   # 0
grep -n "model_validator" src/kb/core/config.py                                 # 4 处，无一读它
```

- 那 18 个文件**全是传值**（`identity_source="trusted_headers"` 一类夹具）或散文注释，
  没有一条按 `Literal` 的成员集合说话。最接近的是
  `tests/test_tools_probe_first_token.py::test_the_report_states_the_identity_source_and_the_boundaries`
  ——它断言探针报告文本里出现 `IDENTITY_SOURCE=trusted_headers` 那一行：**钉一个具体值出现在报告里**，
  不是钉成员集合，加档碰不到它。
- 四条 `@model_validator(mode="after")`（`_validate_model_resilience` / `_validate_agent_budget` /
  `_validate_chunk_budget` / `_validate_upload_budget`）**没有一条读 `identity_source`**
  ⇒ 今天这一项上不存在跨字段校验。B' 一旦让 `session` 档依赖会话有效期一类配套项，
  `CLAUDE.md` 规矩 23（跨字段矛盾在 Settings 构造期拒）就要在这里补一条，
  否则配错的下场活到请求期才炸，而那次炸是 500。
- 结论要**反过来读**才有用：第三档落地的验收只能靠 B' 自己新写的用例，既有闸一个也不会替我发现漏配。
  这与 A'-2 那条「whoami 泄露闸按**响应字段名** keyed、撤列动不到它」是同一族形状——**计划预判会红而实际不红**。

### 3. 一句现成印证，加一处同名陷阱

- `src/kb/core/config.py` 里 `identity_source` 声明**上方那段注释**早写着：不做 `bool` 是有意的，
  「将来接真登录时会多出第三种来源……枚举直接加一员」。所以 B' 加档不是给接缝打补丁，
  是兑现接缝自己许下的设计意图——这条印证值得写下来，因为它把「为什么不拆接缝」从推测换成既有定案。
- 同名陷阱：A'-2 删掉的是 `IdentitySource` 那枚**枚举类**（`user.source` 那列的取值），
  与这个 `Literal` **无关**。两样东西同名，一个叫配置值域、一个叫已撤列的取值，
  B' 落笔时别把「加第三档」读成「把删掉的那枚类加回来」。

### 4. 否证：本层那句「`principal_ref` 吃的是库里存下的 `external_id`」

- 现量：`src/kb/services/acl/principals.py` 的 `principal_ref(kind, ref)` 签名是
  `ref: int | str | None`，拼的是 `<类型>:<十进制正整数>`、`everyone` 走占位符 `*`；
  而 `external_identity` 整表已被 `0006_im_layer_removed` DROP。所以那句话在本层是**现役假话**，不是沿革。
- 处置是**换措辞不换论证**：两侧不对称的理由（一侧是库里存下的行，坏了 409 修数据；
  一侧是网络上来的字节串，坏了要在烧查询之前 422）今天照旧成立，所以 rules 里改成
  「我们库里存下的**数值 id**」，并把旧措辞留成带日期的沿革一句。整句覆掉反而丢掉「为什么刻意各写一份」。
- 同一句话还住在 `src/kb/api/identity.py` 的模块 docstring 里，本格不动（A'-3 只动文档面），
  登记进 A'-3f 并把射程从 16 处 / 11 文件抬到 **17 处 / 12 文件**，读数写在 A'-3b 第 5 节的
  【步 A'-3c 追加】。**这条的元读数比它改掉的那句话值钱**：按 IM 词族 grep 抓不到它——
  它不含「企微 / 通讯录 / 回调」任何一个词，只含一个已消失的列名。
- 顺带复核一条，免得下一位重走：`_unknown_user` 仍在 `src/kb/services/retrieval/principals.py`，
  **不在** `api/identity.py`（沿 A'-3b 第 6 节：两处同句不同源、无对拍闸，在册未修）。

### 5. 旧名改口用的是**追加式**，不覆写带日期的沿革串

`dispatch_acl_change` 那条串里「只剩 P7 通讯录回调」是步 Q（2026-12-13）写下的，**当时为真**；
整串按派发点 1 → 2 → 4 处的递进叙述，把末尾那句覆掉就顺手抹掉了这段沿革。所以处理是在句尾**追加**
「2026-12-15 步 A'-3c 作废这一句：…兑现方是本轮步 C' 的 `services/roster/` 写端」，
并把分档读数的 canonical 留在 `.claude/rules/acl.md`（只给指针、不复述九档 4/5 那组数）
——同一事实两份真值正是这个仓一路在躲的形状。

另两处不同：「P7 通讯录回调那条通路根本不走 pydantic」与「一次回调重放」讲的是**现役机制**、
没有日期锚，所以当场改口，并各补一条现量：仓内**没有** `scripts/` 目录（`ls -d scripts` 退 1），
于是「运维脚本绕过 `ActorDep` 直调服务层」今天只是**口头在册**的调用方——这句话此前被
「通讯录回调」顶替着，读起来像已有通路。

### 6. 复扫：认出规矩 25 的**第五种形状**（关于行号的行号）

`rules/http-entry.md` 全文（不是只过加行）跑三形状：`.py:NN` 命中 3 行、`.md:NN` 命中 2 行、
裸 `:NNN` 命中 6 行，**本格新增 0**——`git diff -U0` 的加行里宽度 >150 的为 0，
且 `awk 'length>150{print NR}'` 在工作树与 HEAD 同为 5 行、最宽同为 199
（单位见本节末那条：`awk length` 量的是**字节**，不是字符）。命中按族拆：

| 形状 | 内容 | 归族 |
|---|---|---|
| `.py:NN` 三行 | `fastapi/dependencies/utils.py`、`sqlalchemy/dialects/mysql/base.py`、同包 `enumerated.py` | 第四族（vendor 坐标，规矩 25 已豁免） |
| `.md:NN` 两行 + 裸号三行 | AF 记录「原文曾指向 `docs/api.md` 与 `README.md` 的某一行」时，把那两枚**坏坐标原样抄了下来** | **新认下来的第五族** |
| 裸号一行 | RustFS 控制台的端口 | 同族噪声（AF 登记过一条同类端口误抓） |

第二族值得单独命名：它**不是**「用行号引用活文档」，而是「记录别的文件里曾有过一枚坏行号」——
**坏行号的档案**。留着是对的（它就是 AF 那次否证的证据本体，删掉等于销毁读数），
但代价是**此后每一次复扫都长出固定假阳性**：任何按行号写的判据都会稳定命中它，而它不欠修。
所以按族登记、不做清零，`docs/progress/p6-round5.md` 里那批已收口的历史命中同属这一族。
这条也是对规矩 25 那条「复扫必须同时跑三形状」的补语：**跑齐三形状只解决抓不抓得到，
不解决抓到的该不该修**——所以每种命中都要能归到某族，否则判据会越扫越像噪声，最后被整体弃用。

**顺手否证一条本层在用的量具**：上面那句「加行宽度 >150 的为 0」用的是
`awk 'length>150'`，而**本机 `awk` 的 `length` 按字节计**——`LANG` 与 `LC_ALL` 皆未设（`awk` 对
「中文中文中文」报 18），显式设成 `LC_ALL=en_US.UTF-8` 后仍报同一个数，所以不是 locale 差异而是字节。
换算下来 `rules/http-entry.md` 工作树的真实字符宽度是**最长 127 字符**（17 行 >90 字符），
而不是「最宽 199 字符」。**这条同样打在 A'-3b 第 6 节末那条上**——它写的「166 / 177 / 168 字符 → 全部 <150」
里那个词是错的，那三个数是字节。判据本身仍然成立（两侧同法、折行只落在标点边界、未动措辞），
坏的是单位名。以后写宽度按**字符**判，判据用
`python3 -c` 数 `len()`，或 `wc -m`；别拿 `awk length` 当字符数。

### 7. 未验 / 在册（别读成已做）

- **本步未跑 `make test`**：零 `src/` 零 `tests/` 改动，判据沿用 A'-3a 第 4 节那条
  （`tests/` 里按 `read_text|open\(|Path\(` 读 `rules/**` 的命中为 0）。
  基线数仍是 A'-2 收尾那一通的 `5471 passed / 0 failed / 21 skipped`，**别挂到 A'-3c 名下**。
- **第三档的射程只到「已定案」**：`config.py` 的 `Literal` 今天仍是两档，仓内零 `session` 代码、
  零会话表、零登录端点。别把本步读成「登录已经能用」——运行期认人仍是那条默认关闭的开发期接缝。
- 规矩 23 那一格本步**只登记不预判**：第 2 节写的是「今天四条 validator 不含它」，
  不是「B' 不需要加 validator」。加不加、判据长什么样属 B' 的裁决，提前替它写死就是编造。
- A'-3 余下两格（`docs/api.md` / README）本步**未动**（`docs/api.md` 由紧随的 A'-3d 接走）；A'-3f 那 17 处 / 12 文件仍是**下界**，
  理由与第 4 节那条元读数是同一件事。

---

## 步 A'-3d 的读数（2026-12-15，`docs/api.md` 的 IM 残留与四处既有误标）

零 `src/` 零 `tests/`，只动 `docs/api.md`（1258 → 1267 行，`git diff --numstat` 量 +16 / −7）。
这一格与 A'-3b / A'-3c 不同的地方是：它面对的不只是「来源换了」，还有一族**本来就写错的名字**——
四处把现役的 agentic 通路叫「机器人」，与三家 IM 无关，早在裁定之前就错了。

### 1. 八处命中里改口七处、保留一处

- **保留的那一处是 `source` 那一行**（文档来源的取值表）。它句式自带日期锚
  （「曾有第三档 `robot`，2026-12-15 随三家 IM 与机器人入口整族作废，由 `0006_im_layer_removed`
  同时从枚举与列定义里摘掉」），是 A'-2 写下的沿革，而且它顺带钉住了那族最容易被读平的事：
  `DocumentSource.ROBOT` 在声明序**末尾**所以可摘、`SessionChannel.ROBOT` 在**中间**所以答案相反。
  按 A'-3b 第 1 节那条二分，沿革留着读。
- 改口的七处分两类：**说未来**的两处（「真正的登录（企微）属 P7」、未落地清单里那行
  「企微登录 + 机器人入口」）与**说现役**的五处（错误码分组句、`tool_queries_unresolved` 的归属、
  grant 撤销那节的幂等场景、`retrieve_by_text` 的历史消费者、`query` 上界的共用来源）。
- 两处「说未来」的改法刻意不同：登录那一行改成**具体落点 + 接缝不变的定案**
  （步 B'、`hashlib.scrypt`、服务端会话、`identity_source` 加第三档而接缝不动），
  而不是把「企微」两个字换成「自建」了事——因为那行原来许的诺（「届时替换 `IDENTITY_SOURCE=trusted_headers`」）
  **本身是错的**：新档不是替换那一档，是加一档，`trusted_headers` 留作永久网关契约（定案在 A'-3c）。

### 2. 四处「机器人」是既有误标，且每处都要先判「哪半为真」

判据不是「机器人没了就把词删掉」——这四处指向的都是**现役**的 `services/agent`：工具决策环、
`kb_search.py`、`MAX_QUERY_CHARS`、`tool_queries_unresolved`。改名而非删句，并且逐处先核它附带的断言：

- `refusal_reason` 那六档里那句「`tool_queries_unresolved` **本端点今天产不出**」**仍然为真**，
  坏的只是后半句的归属。现量两笔：发射点在 `src/kb/services/agent/nodes.py`（零证据 + 工具侧降级码那一支），
  而 `src/kb/api/chat.py` 从 `services.agent` 只 import 了一个常量（`tools/kb_search.MAX_QUERY_CHARS`），
  **不跑那张图** ⇒ 归属改成「Agentic 那一族，缺的是把图接进 HTTP 的一步」。
- 「`retrieve_by_text` 此前只有一个消费者」那句是**过去式**（讲装配点落地之前），
  所以只换名字、不动时态——把它改成现在式就是新造一句假话。
- 错误码分组那句「因此只有两类」的**分类**是对的，只有族名错了：按 AST 枚举的那批未对外码，
  今天确实只剩 agentic 一族与 worker 一族。

这一族的元读数写在 A'-3b 第 5 节的【步 A'-3c 追加】里（按旧名字扫，扫不到只提旧对象的句子）；
本格补它的**反向**：按旧名字扫也会**多抓**那些与旧名字无关的现役组件名，
所以命中要逐处判指向，不能按词族批量替换。

### 3. 两族判据都跑了：这一层「按对象名」扫是零命中

```bash
grep -nE "通讯录|变更回调|机器人|企业微信|企微|wecom|钉钉|飞书" docs/api.md
grep -nE "external_key|external_dept_id|external_identity|corp_id|synced_at|is_partial|is_default|platform|Platform|IdentitySource|userid|unionid|mobile" docs/api.md
```

第二条**零命中**——这一点值得记下来：`src/` 那一层 A'-3c 抓到过「不含 IM 词却指向已 DROP 的表」的句子，
而对外契约这一层没有，因为 `test_api_docs.py` 的**响应字段表对拍**按运行时字段名比，
列撤了字段表当场红（A'-2 闸表里那句「`docs/api.md` 的 `source` 行已由字段表对拍钉住」讲的正是这件事）。
**所以同一族债在不同文件面分布不均，判据的覆盖来自「谁钉着它」而不是「谁写得仔细」**——
散文面（`rules/**`、README、`src/` docstring）没有任何等价对拍，那才是 A'-3f 那一格存在的原因。

### 4. 闸：14 passed 是预期，不是验收

`uv run pytest tests/test_api_docs.py -q` → 14 passed，与文中那句「十四条断言」逐字对上。
本步没动小节标题、成功状态码、响应字段表与错误码表，所以全绿是**预期**；
真正的验收是人核「文档没把已完成的事说成未完成、也没把没做的事说成已做」——
那正是第 1 节那两处「说未来」的坏法（一句把自建登录说成企微登录，一句把加档说成替换）。

### 5. 顺手核到一条，登记但不排期

`src/kb/api/` 目录今天**零 agent 路由**（`@router` 清单里没有一张图），
而 `services/agent` 侧的码、节点、工具与四道闸都已交付并有替身级用例。
两件事因此同时成立、且互不矛盾：**图是活的，HTTP 面碰不到它**。
这条不是本次裁定造成的（裁定前也没有），本格只在台账登记；
要不要为它开一格属 P8 排期，**本轮不动它**，别把它读成「已排期」。

### 6. 未验 / 在册（别读成已做）

- **本步未跑全量 `make test`**：零 `src/` 零 `tests/` 改动，只跑了直接覆盖这份文件的那道闸
  （14 passed）。基线数仍是 A'-2 那一通的 `5471 passed / 0 failed / 21 skipped`，**别挂到 A'-3d 名下**。
- **规矩 25 三形状复扫**：本步的加行零命中（`git diff -U0` 的加行过
  `\.(py|md):[0-9]+`、`:[0-9]{3,}` 退 1）。文件里既有裸号命中是 uvicorn 端口与 MySQL 错误码
  一类噪声（同族噪声 AF 已登记），不是债。
- 按 A'-3d 的口径，`docs/api.md` 的 IM 残留**清零**（只留带日期的沿革两处：`source` 那一行与本步新写的
  五处「之前这里写的是…」）。README（A'-3e）与 `src/` docstring（A'-3f）两格未动。
- 「`manual` 那一档今天零写者、手工创建文档的写端属后续轮」这类**未落地声明**本步**没有逐条复核**——
  它不在 IM 射程内，但三家 IM 作废后「后续轮」的名单换过一轮，值得单独扫一遍（未登记为债，只说没验）。

---

## 步 A'-3e 的读数（2026-12-15，README 那一面：断行表 + 七类与裁定无关的现役假话）

零 `src/` 零 `tests/`，动 `README.md`（759 → 791 行，numstat +69 / −37）、`docs/progress.md` 的索引行、
`CLAUDE.md` 现状段。这一格登记在册的只有**两件**（A'-1 第 6 节的断行表、起栈一节的 `identity_source` 措辞），
实际射程是这两件 + 扫出来的三类（计数族、指针族、格式族）——**因为登记的那两件只覆盖 IM 裁定留下的债，
而 README 里最坏的句子跟裁定无关**：它们是「迁移有三个」「21 张表」这一类**自己会过期的数字**。

### 1. 断行族：15 → 0 与 21 → 0，判据数的是物理行

A'-1 第 6 节写下的那笔债在这里兑现：`git show HEAD:README.md` 的阶段表是 **12 行数据 + 15 行续行**，
P6 那一格从行首 `|` 起一路铺到下一个不带 `|` 的行，GFM 在此**结束表格**，紧随的 P7 / P8 两行渲染成正文。
现在 `| P6 |` 那格是**一个 4205 字符的物理行**，整表续行 0。同一族在 `docs/progress.md` 首表更重
（**21 行续行 → 0**，158 → 137 行）——那一格是 P6 第五轮步 AD/AE/AF 的读数一路堆出来的，堆的人没在看着渲染。

判据写成一行，因为它必须能被下一个人复跑而不是「打开看看」：

```bash
for f in README.md docs/progress.md; do
  awk -v F=$f '/^\| (阶段|文件) \| 内容/{f=1} f&&NF==0{exit} f&&/^\|/{r++} f&&!/^\|/{c++} \
    END{print F": "r+0" rows / "c+0" continuation"}' $f
done
```

**这一族的坏法不报错、只静默掉格式**，所以它和规矩 12 那条「静默截断」是同一族形状：
没有任何工具会红，读者看到的是「表格到这里结束」，而作者以为那是表格里的第六行。
（这句刻意用中文数字：它讲的是「表格第几行」而不是坐标，写成 `第 6 行` 会被规矩 25
那条裸号复扫抓成假阳性——复扫确实该抓那种形状，所以措辞让开它，而不是给判据加豁免。）
修法是拼接不是重写（`''.join(seg)`），拼之前先钉首尾（`lines[i].startswith('| P6 |')`、
`lines[j].startswith('| P7 |')`），拼之后**按 ASCII 边界复查接缝**——本次一处 `+` 与
`` `identity_source` `` 之间因换行被吃掉而补回一个空格，这是拼接唯一会造出的新错。

**而本步自己把同一个错犯了两次，机制值得写下来**：修完 README 的 P6 行之后，我用一次多行编辑往同一格里
补「认证 / 限流 / CORS」那条注解，当场把它**重新拆成四行**——是随后跑那条表形状判据才发现的（12 行 / 0 续行
变成了 12 行 / 3 续行）。第二次落在本台账自己的闸表 A'-3 那一行，同一个动作、同一个后果。
**根因不是不小心，是编辑工具的多行替换落在表格里必然造续行**：Markdown 表的一行是一个物理行，
任何带换行的写入进去就是断表，而断表**不报错、不红任何闸**（README 零闸覆盖，台账更零）。
⇒ 往这五张长表（README 阶段表、`docs/progress.md` 首表、本台账步表与闸表）里改东西，
**只有两种安全形状**：改前先确认新文本是单行，或者改完立刻跑上面那条 awk 判据。
本步最终两处都是拼接修复 + 复跑判据到 0。

### 2. 两族扫描在这里都是**上升**的，所以命中数不是这一格的验收项

```bash
grep -cE "通讯录|变更回调|机器人|企业微信|企微|wecom|钉钉|飞书" README.md          # 7 → 9
grep -cE "external_identity|external_key|external_dept_id|is_partial|is_default|synced_at|wecom_corp_id|IdentitySource|Platform|contact_sync" README.md   # 1 → 4
```

IM 词族 7 → 9、按对象名族 1 → 4。上升的原因是**新写的每一条自带日期锚**
（「`0006_im_layer_removed` 之前是 21 表」「原写作『企微登录与通讯录同步』，前提于 2026-12-15 作废」），
读起来是沿革而不是残留。按 A'-3b 第 1 节那条二分（沿革留着读、现役假话当场换），
**这两族的目标从来不是零命中**——A'-3d 那条「覆盖来自谁钉着它」在这里补一句反向的：
**在散文面，命中数上升可以是修好了的证据，而下降可以是把沿革抹平了**。
判据要连着看每条命中的句式，不能只看计数。

### 3. 真正抓到的是七类与本次裁定无关的现役假话

这七类**IM 词族一条都扫不到**，是靠「读 README 里的每个数字，然后去现量」抓到的：

| 在册那句 | 现量 | 判据 |
|---|---|---|
| 「迁移有**三个**」 | **六枚**，head = `0006_im_layer_removed` | `ls migrations/versions/*.py \| wc -l`、`uv run alembic heads` |
| 「21 张表」三处（阶段表 P1 行、代码结构树、`0001` 括注） | 模型侧 **20** 张 | `grep -rhoE '__tablename__ = "[a-z_]+"' src/kb/db/models \| sort -u \| wc -l` |
| 门禁「5470 / 14326 句」 | **5471 / 14293 句缺 321 行** | 独占工作树那一通（第 5 节） |
| 「**20** 条 skip 是二十枚…十三枚 `*_mysql.py`」 | **21 枚 / 十四枚**，且 `-rs` 明细只有 **20 行** | `uv run pytest -q -rs` 后 `grep -c '^SKIPPED'`；`ls tests/*_mysql.py tests/*_rustfs.py \| wc -l` |
| 「最近一次真库复核是 2026-12-11」 | **2026-12-15 步 A'-3a**（scratch 库 `kb_p7r2`）；12-11 那批**按当时的库形状留着** | 台账 A'-3a |
| 「四张**永远为空**的表」 | **三张**（第四张 `external_identity` 已整表 DROP）；另一半「导入时打的标签」同样零写者 | 六条 ORM 构造点判据全 0（复跑 A'-3b 第 2 节那条，含 `Label` / `LabelAssignment`） |
| 「补它**属 P7**」 | 兑现方是**本轮** B' + C' + D'（P7 第一轮已整轮作废） | 本台账待办表 |

前六类是**假话**，第七类是**过期指认**——它说的方向没错，但把债推到一轮已经不存在的日程上。
同批改的还有 P7 那一格的状态串（四格已交付 + 五格待办）与 P1 行的复核日期。

### 4. 六处坏指针，以及一条会假阴的量具

`README.md` 是**面向人**的文档，它指的路径必须从仓根可解析。现量六处不满足：

- 四处 `` `rules/xxx.md` `` 少 `.claude/` 前缀（`ingest` × 1、`model-access` × 2、`migrations` × 1）。
  同一份文件里另有五处写的是全路径，**两种形状并存**——混用比统一用短名更坏，因为读者无从判断哪种是简写。
  保留未动的那一处是 `` `rules/*.md` ``（glob，不是坐标）。
- 两处「见 CLAUDE.md 的…」指向**已拆走的旧家**：「环境约束」现在 `.claude/rules/environment.md`，
  「迁移与模型的一致性怎么证」现在 `.claude/rules/migrations.md`。CLAUDE.md 在 P6 第五轮拆成
  `rules/*.md` 之后只留索引表，这两句是指向拆分前的形状的——**同族第三处**（规矩 25 那条
  「未兑现出处引用」）在步 AD/AF 已登记过，这是它在新位置的复发。

**验伪判据本身有假阴**，这一条值得单独记：按 `^#{1,4}` 抓标题再比对「」里的名字，会把
`.claude/rules/ingest.md` 的「受理侧的去重窗口」判成**不存在**——它是那条以
「受理侧的去重窗口 2026-12-15 步 AE 关掉了」开头的**加粗 bullet**，不是标题；
而全仓**六份文档**（README、CLAUDE、`rules/http-entry.md`、两份 P6 台账、`docs/progress.md`）
都往那儿指。所以「小节名」在这个仓里实际允许两种载体（标题 / bullet 首句），
对拍只跑前者就会**误报债**。另登记一处真歧义：`.claude/rules/migrations.md` 的 H1 与它下面第一个 H2
**同名**（都叫「迁移与模型的一致性怎么证」），按名字指过去能读到，但不唯一——不排期，属那份文件的收口格。

### 5. 门禁数：这一格的 5471 是**复现**，不是巧合

规矩 24 那条「取基线数的那一通必须独占工作树」本步照做，且**多跑了一通只为拿 skip 明细**：

| 通 | 命令 | 读数 |
|---|---|---|
| 覆盖率 | `make test-cov` | 5471 passed / 0 failed / 21 skipped / 95 warnings / 116.94s；`src/kb` 14293 句缺 321 行 = 98% |
| skip 明细 | `uv run pytest -q -rs` | 5471 passed / 21 skipped / **63** warnings / 92.50s；`grep -c '^SKIPPED'` = **20** |
| 交付前复跑 | 同上 | 5471 passed / 21 skipped / **63** warnings / **89.01s**——本步第二通 `-rs`，落在文档改动写完之后的树上，四项计数与上一行逐字相同，只有秒数在动 |

两通的 passed/skipped 与 A'-2 收尾那一通逐字相同。这与本台账开头那句「A'-1 的 5470 与步 AE 撞数是
**两次独立测量的巧合**」**不是同一种相同**：A'-3e 零 `src/` 零 `tests/`，代码一字未动，
所以它是**复现**。同理，`-rs` 那通的 63 warnings 与步 AF 不带 cov 那通逐字相同，而秒数在
**本步自己两通之间**就已经不同（92.50s vs 89.01s，树的差别只有文档），与 AF 那通（85.70s）也不同
——三通里计数三通相同、秒数三通互不相同，**warnings 数是可比的，秒数不是**，README 因此把秒数标成
「每次现量」。这一条不是修辞：如果引用一个常数秒数，下一位复核者量到 89s 会以为退步了。
skip 那 20 行与 21 枚的差额也在这里对上：server 那七发只占 6 行（`[2]` 那一行是 P4/P5 两份共用一句理由）。
另跑 `uv run pytest tests/test_parsing_markdown.py -q` → **52 passed**：这是唯一解析 `CLAUDE.md` 正文的闸，
而本步改了现状段，所以它在射程内。这道闸接住的是**结构**（标题层级、列表、表格能否解析），
不是内容——写坏一句假话它照样绿，所以 52 passed 也只是「没把文档弄成解析不了」这一层。

### 6. `.env.example`：现量不再红，但**不主张是本轮修好的**

`uv run pytest tests/test_env_example.py -q` → **43 passed**（HEAD 那通是 47 发，差额正是 A'-2 摘掉的
四枚 `wecom_*` 参数化用例，不是漏跑）。`test_the_committed_template_matches_the_generator` 那一发
从 A'-2 起就挂着「等用户跑 `make env-example`」，本步复跑它已绿。

**但这里没有读数说明是谁重生成的模板**：`.env*` 对代理禁读禁写（本步一次想确认模板时间的尝试被权限门挡下），
所以能主张的只有「它现在绿」，不能主张「本轮把它修好了」，也不能主张「用户跑过 `make env-example`」——
只有前者是可复现的。这条按 A'-3d 第 6 节同一口径写成**非主张**而不是删掉那句。

### 7. 未验 / 在册（别读成已做）

- **README 零闸覆盖**：`grep -rln README tests/` **零命中**——没有任何测试读这份文件。
  A'-3d 那句「覆盖来自谁钉着它」在这一面推到极值：README 里所有计数（表数、迁移枚数、门禁数、skip 枚数）
  **全靠人核**。本步**没有**为它补闸（那是 `tests/` 改动，不属文档面那一格），登记为在册、不排期。
  **（2026-12-17 步 F' 给这条判据挂指针：同一条命令现量 **1 处命中**——`tests/test_config.py`
  docstring 里一句指向 README 的散文，不是断言。改口与可复现的替代判据
  （`grep -rn 'read_text' tests/ --include='*.py' | grep -c README` → **0**）落在「步 B' 的读数」第 6 节，
  本格结论「没有闸读它的正文」一字未动，坏的是「零命中」那个词形。）**
- **规矩 25 三形状复扫已跑**（`.py:NN` / `.md:NN` / 裸 `:NNN`，对象是三个被改文件的**加行**）：
  **三族全 0**。文件里既有裸号命中是 `:8000`（uvicorn 端口）一类噪声，同族噪声 AF 已登记，不是债。
- **本步没碰的**：`src/` docstring 那一格（A'-3f，17 处 / 12 文件）；README 的**结构重写**
  （任务清单里那枚「按面试官视角重写」已暂停，本步只做改口与修坏，不做重排）。
- **A'-3d 第 6 节那句「README（A'-3e）未动」按当时读数保留**，不改写——那是带步号的在册句。
- 阶段表其余八格（P0~P5、Agentic、P8）**本步逐格看过行数但未逐句复核其数字**：
  第 3 节那七类是扫全文件命中的，不代表那八格里没有同类过期数字（未登记为债，只说没验）。

---

## 步 A'-3f 的读数（2026-12-15，`src/` docstring 与注释的 IM 残留改口）

零 `src/` 行为改动：只动 docstring 与注释。15 文件 / +80 −33
（判据 `git diff --numstat -- src/ | awk '{i+=$1; d+=$2} END {print i, d}'`——`--stat` 给的是带省略号的
图形而不是可对账的数，故这里点名 `--numstat`）。
在册口径来自步 A'-3b 第 5 节（登记）与 A'-3c（抬射程），本步是 A'-3 的最后一格。

### 1. 在册射程 17 处 / 12 文件，本步实改 23 处 / 15 文件

**在册那句偏低，且低的原因是有结构的**：它只跑了 IM 词族与 `external_id|external_identity` 两族，
两族都看不见「P7 回调」（不含 IM 词，也不含被 DROP 的列名），也看不见 `core/crypto.py`
那句「pepper 只从环境变量读取」（它一个 IM 词都没有，是 A'-3b 另行人判登记进来的）。
按第 2 节那三把量具在 HEAD 上的读数，加上人判补的两处，本步落点是 **23 处 / 15 文件**。
`+77` 里只有 **18 行**自带词族词汇，余量是断行（E501 上限 100 且 CJK 按 1 字计）与连带措辞。

### 2. 三把量具、三种坏法（HEAD 快照现量，没有一把数对）

改前先做了一份 HEAD 快照，让改前的读数可复现（工作树已被本步改脏，这些数否则再也量不出来）：
`mkdir -p /tmp/a3f_head2 && git archive HEAD src | tar -x -C /tmp/a3f_head2`。

| 量具 | 现役 | 沿革 | 怎么坏 |
|---|---|---|---|
| 行级：命中行的**自身**找沿革标记 | 28 处 / 15 文件 | 21 处 / 8 文件 | **高估现役**：沿革标记常写在相邻物理行上（换行就丢锚） |
| 块级：`ast` docstring + `tokenize` 极大注释段，标记看**整块** | 9 处 / 7 文件 | 23 处 / 15 文件 | **低估现役**：一个模块 docstring 里既有带日期的沿革句又有现役假话，整块被划进保留桶 |
| 三族 + 回看 9 行找日期锚 | 15 处 / 10 文件 | 38 处 / 16 文件 | **两向都错，且含方向性漏判**（见下） |

那把「方向性漏判」比数错更值得记：`workers/handlers.py` 派发那一节的「P7 的通讯录回调」，
被它上面 4 行处的一句「2026-12-13 步 K」吸进了保留桶——**回看窗把要改的读成不用改**。
块级那一把同理会把 `crypto.py` 那种「一块两事」读成零债。**结论不是换一把更好的尺，
而是这一格的判定只能在句子级做**；量具的用处是给出**候选清单**与改后残差，不是给出枚数。

**没有干净正则**这件事在 A'-3b 登记过一次，本步是第二次拿到证据：试着给行级那把追加
`| grep -vE "之前|曾有|作废|裁定|随三家|全部移出|整族"` 仍留下 7 处沿革混在 23 处命中里——
`core/config.py` 用的是粗体「**曾经**」，`db/models/identity.py` 用的是「没有 `is_partial`：
那个概念说的是…」这种**根本不带沿革词的正确句**。两类都靠词表判不出来。

### 3. 第三族（限定形状的回调）为什么必需，以及它的噪声实测

在册两族的判据命令与三族判据都写在这里（不写命令的计数不可复现，规矩 25）：

```bash
# 族 A（IM 词）、族 B（被 0006 摘掉的对象名）、族 C（回调的限定形状）
A='企业微信|企微|wecom|钉钉|dingtalk|飞书|lark|机器人|robot|通讯录|contact_sync|external_identity|external_dept|is_partial|synced_at|IdentitySource'
B='external_id|\bplatform\b|\bPlatform\b'
C='通讯录回调|变更回调|回调一族|P7 回调|事件回调|机器人回调'
grep -rnE -e "$A|$B|$C" src/ --include='*.py'
```

第三族在 HEAD 上**独立命中 0 处**（「P7 回调」那两处同时含「通讯录」/「机器人」）——
它不为抓新行，它给的是「回调」这个词**必须带限定**的形状。裸 `回调` 进判据在 HEAD 上命中 12 行，
其中只有 3 行属那一族，**9 行噪声**；噪声里有一枚形状值得单独点名：`evaluation/sweep.py`
的「交回调用方」——**「回调」是「回 / 调用方」的子串**。这是本仓第一次量到中文词族
在子串层面的假阳性（此前的假阳性都是 `:9001` 一类端口号）。

改后残差（同一把尺，`/tmp/a3f_scan4.py`，判据即上面三族 + 回看 9 行日期锚）：
**无锚 3 处 / 1 文件**，全在 `db/models/identity.py`，逐处读过后确认是合法沿革
（「没有 `synced_at`：那一列记的是…」一族——它写的是**为什么不留这列**，本身为真，只是不带日期词）；
**带锚 47 处 / 18 文件**。带锚数从 38 涨到 47 是本步自己写的沿革注，**命中数上升不是验收失败**
（A'-3e 同一条口径，此处复现）。

### 4. 处置分了四档，不是两档

原以为只有「现役假话改口」与「沿革保留」两档，落笔时又分出两档，分档判据是**论证是否与来源有关**：

1. **改名 + 追加日期注**（句子原本断言的通路已死，必须留下「之前写的是什么」）：
   `api/acl.py` 两处、`api/identity.py`、`core/crypto.py`、`services/acl/__init__.py`、
   `services/acl/guards.py` 两处、`services/acl/materialize.py` 模块头、
   `services/acl/recompute.py` 三处、`services/agent/context.py`、`services/agent/gate.py`、
   `workers/dispatch.py` 两处、`workers/handlers.py`。
2. **只换名、不加注**（论证与来源无关，且新主语尚未兑现——加沿革注等于宣布一次没发生过的改动）：
   `services/acl/grants.py`、`services/documents/reads.py`、`services/ingest/progress.py`
   三处「P7 回调 → 本轮步 C' 的名册写端」，形状都是「绕开 pydantic 的直调方」。
3. **既有误标只改名**（A'-3d 立的那一族，从一开始就叫错，与本次裁定无关）：
   `api/search.py` 把现役 `services/agent/tools/kb_search.py` 叫「机器人走的工具」→「Agentic 那条工具路径」。
4. **保留原句**（`db/models/identity.py` 那三处「没有 X 列：那一列记的是…」）。

外加一档**词族扫结构上看不到**的：`workers/handlers.py` 那一条 bullet 里，同一句还躺着
**两笔与 IM 无关的过期计数**——「`dispatch_acl_change` 有两个生产调用点」（步 Q 起是四处三文件）
与「`acl_grant` 连写端都没有」（步 Q 已落三枚端点）。它们一个 IM 词都不含，
所以 A'/B'/C' 三族任何一把都不会把它们报出来。这是 A'-3e 那七类在 `src/` 侧的同族。

### 5. 两处否证与一次现量

- **`core/crypto.py`「pepper 只从环境变量读取」为假**：`digest_pii` 的 pepper 是**显式位置参数**；
  那个环境变量名在 `src/` 里唯一命中是 `RuntimeError` 的文本本身，而 `PII_HASH_PEPPER`
  不在 `Settings` 里（因此不走 `make env-example` 模板面）。同批现量：**`core/crypto.py` 在 `src/`
  里零 import**——本步前它同时自称「只从环境变量读」与「调用方会用它」，两句都不成立。
  处置是把「从哪取 pepper」明确写成一格**尚未定案、属步 C' 一并判**，不在这里替它选。
- **`services/agent/gate.py` 那句「名单不需要换」需要现量而不是推理**：旧措辞点名
  「企微的 `userid` / `open_userid` / `unionid`」，改口前先跑判据
  （`uv run python -c "from kb.services.agent.gate import is_identity_name as f; print(f('username'))"`
  一类，逐名现量）。**命中 17 档**（含 `username / user_id / login_name / employee_no / mobile /
  phone / email / actor / tenant_id / kb_ids / workno / staff_id` 与归一化覆盖的 `userid` 三写法）——
  归一化（NFKC → casefold → 只留 ASCII 字母数字）**本就覆盖被摘那三个**，所以换的是主语不是名单，
  那句推理成立，只是以前没量过。
- **同一次现量量到未命中的一族，登记不修**（本步是文档面，加词根属行为改动）：
  `session_id` / `session` / `cookie` / `token` / `access_token` / `password` / `principal_view` /
  `display_name` / `emp_id` **全为 False**。前六格正是步 B' 要引入的凭据与会话坐标——
  「模型填一个会话 id 冒充别人的上下文」与「模型填一个 `user_id`」是同一件事的两种写法，
  今天只有后者有形状。**指名属步 B'**，与定案 7 一起判。刻意排除的对照在场：
  `order_id` / `file_id` / `query` 也 False，那是定案 13 破口 B 要的，不是缺口。
- **同一次现量里另有一处表内不对称，与 B' 无关、今天就在**：`emp_id` 与 `empId` 为 False，
  而 `empl_id` / `employee_id` / `staff_id` / `login_id` / `member_no` / `uid` 为 True。
  机制在 `_IDENTITY_STEMS` 里收的是 `empl` 不是 `emp`，而匹配走「stem + suffix 的 endswith」，
  所以缩写差一个字母就是全有或全无（`is_identity_name` 是**唯一**判据入口，无第二条通路绕它）。
  这条不是「B' 才会引入」的缺口——一个名为 `emp_id` 的工具参数**此刻**就能过注册期闸门。
  处置同上一条：**在册不在此修**（补词根是行为改动），但**从文档面改口那一格顺手量到，
  因此写在这里而不是等 B' 重新发明**。代价先量了一格：按 `_IDENTITY_STEMS` × `_IDENTITY_SUFFIXES`
  的 endswith 语义模拟「加一枚 `emp`」，16 个候选参数名里翻红的只有 `emp_id` / `empId` / `emp`
  与**一个无辜的 `temp_id`**（`tempid` 以 `emp` + `id` 结尾），而 `attempt_id` / `template_id` /
  `example_id` / `ramp` 都不受影响——**这处我差点写错**：初稿按词感断言「`emp` 会把 `attempt` /
  `ramp` 一类卷进来」，模拟直接否证（两者归一化后不以 `emp` 结尾）。所以那张表的可扩展性结论是
  「`temp` 是唯一现实误伤」，不是「三字母词根太宽」，B' 判它时不必为此绕路。
- `api/identity.py` 那句「库里存下的 `external_id`」按 A'-3c 的在册句兑现：改成**数值 id**
  并补 `principal_ref` 的实际形状（`<类型>:<十进制正整数>`，`everyone` 走 `*`）。

### 6. 已实测

- `make lint` → All checks passed!（本步自己写坏两行 E501 后修掉：`services/documents/reads.py`、
  `workers/handlers.py`，修法只在标点处断行，不改措辞）。
- `uv run ruff format --check src tests` → 373 files already formatted；`make type` → 181 files 无问题。
  （**别把 373 与 181 读成同一件事**：前者是 `src` + `tests` 两侧，后者只跑 `src`——
  与 A'-1b 那句「`make type` 绿但只跑 `src`」是同一条限制，本步没碰 `tests/` 所以不构成缺口。）
- **基线复跑（独占工作树）两通**：第一通 `make test` → **5471 passed / 0 failed / 21 skipped / 93.66s**；
  之后第 5 节那条 `emp_id` 不对称又给 `gate.py` 补了三行注释（`+77` 因此变 `+80`），
  复测 `make lint` / `ruff format --check src tests` / `make type` 三件仍绿，
  末通 `pytest -q` → **5471 passed / 0 failed / 21 skipped / 96.53s**。
  与 A'-2 那一通、A'-3e 复跑那两通同数——本步零 `src/` 行为改动，所以这是**复现**而非新读数；
  秒数每次现量，别引用（A'-3e 已立这条：同一棵树上两通 `-rs` 就差 3.49s，本步两通差 2.87s，同族）。
- **规矩 25 四形状复扫**（对象是 `git diff -U0 -- src/` 的 80 枚加行）：
  `.py:NN` / `.md:NN` / 裸 `:NNN` / 裸两段 `:NN` **全 0**。判据的一行式（脚本在 `/tmp`，不随提交活下来，
  所以把等价命令抄在这儿而不是留一个死指针）：
  `git diff -U0 -- src/ | grep '^+' | grep -nE '\.(py|md):[0-9]+|:[0-9]{3}'` → 空。
  本步新增的指针只有路径、小节名、测试函数名三种（含 `services/acl/guards.py:positive_id`
  这种「路径 + 符号名」形状，不是行号）。

### 7. 未验 / 在册（别读成已做）

- **A'-3f 没有任何闸读它**：`src/` docstring 的内容不被 `tests/` 任一文件断言
  （`tests/test_api_docs.py` 对拍的是 `docs/api.md` 与运行时路由，不碰 docstring 散文）。
  所以 5471 全绿**不包含**「本步改的话是对的」这件事，只包含「没把可执行的形状改坏」。
- **残差 3 处 / 1 文件是启发式噪声，不是待办**（第 3 节）；但**没有闸区分二者**，
  所以「跑判据得 3」这一条下一轮要重新读一遍，别当常数。
- **`src/` 里与 IM 无关的过期计数只查了本步碰到的那一段**（第 4 节末）：
  判据是「改哪个文件就把那一段整句读完」，它不是全仓扫描。**没有**任何量具给出
  「`src/` 还剩几处过期计数」，本步也不主张这个数存在。
- `services/agent/gate.py` 的未命中族（第 5 节）在册给步 B'，本步只写进注释、不加词根。
  **（2026-12-16 步 B' 兑现：六枚词根已落，`emp` 的误伤按本步量到的样子钉成断言——
  读数在「步 B' 的读数」那一格第 2 节第 8 条。
  这句按 A'-3c 立的追加式改口，覆掉原句就抹掉了「A'-3f 当时选择不改」这个决定本身。）**
  其中 `emp_id` / `temp_id` 那一处**不是 B' 才有的**——它今天就能过注册期闸门，只是本步是文档面所以不动表；
  第 5 节那条模拟给出的判据（加 `emp` 的现实误伤只有 `temp_id`）是替 B' 省的，不是替本步做的决定。
- 本步**没有**改 `tests/` 里同类措辞：射程按在册口径只含 `src/`。
  测试文件里的 IM 残留今天无读数（没扫过），别读成「扫过且干净」。
- **顺手扫到一笔与 A'-3e 同族、本步不修的坏格式**：跑 A'-3e 那条续行判据扫 `docs/progress.md`，
  首表（A'-3e 报 21→0 的那张）现量确实 0，但**「历史轮索引」那张表有 56 行续行**——
  P6 第三/四/五轮那三格是硬换行写进去的，GFM 里第一行不以 `|` 开头的就终止整张表，
  所以那张表渲染到 P6 三轮那一格就断掉，其后 56 行全成正文（P6 四轮、五轮两格**根本不成表**）。
  **不是本轮弄坏的**（HEAD 上同数），
  也不属 A'-3e 报的那一格（它明写的是「首表」）。登记给**收口那一格的文档闭环**，
  判据一行式在 A'-3e 第 2 节。**代价要说白**：这族坏法不报错，只静默掉格式，
  而 A'-3e 那句「首表 21→0」读起来像全文件都修过——它没有。

## 步 A'-3g 的读数（2026-12-16，README 从「第二份台账」改回「面向人的一份」）

零 `src/` 零 `tests/` 零 `docs/api.md`；动 `README.md`（**796 → 573 行 / 101,864 → 41,525 字节，
numstat +461 / −684**，最长一行 **7,683 → 265 字节**，>400 字节那 13 行归零，
且新文件 **0 行 >300 字节**）、`CLAUDE.md` 现状段（numstat +25 / −1）、本台账、`docs/progress.md` 索引一行
（numstat +1 / −1，续行仍是 0）。**计划第 4 节写的是「`CLAUDE.md` 不动」，本步破例**——
动它不是因为 README 与它口径冲突（那条判据是「以代码为准、改 README」，本步照做了），
而是因为现状段的步号清单是**面向代理的交付事实**：不改它，「A'-3f 是最后一格」当场变成假话，
而这一整轮做的恰好就是清那种句子。**破例的射程只有三处**：步号清单加一枚、A'-3g 的复跑读数一格、
A'-3g 叙事一段；**没有动任何一条规矩、口径、判据**（含那句「五个 skill」——它本步新发现是假的，
见第 4 节，登记不修）。这一格和 A'-3e 是同一份文件的两种病：
A'-3e 修的是**句子的真假**与表格断行，本格修的是**文件的职责**——README 里有 55% 的字节是逐格台账，
新人打开它先读 224 行带步号的自辩散文才遇到第一条 `make`。

**先否证计划自己那句计数**：动手前那份计划写「70% 的字节住在「状态台账」里」。按节题切正文现量
（判据在第 6 节），`当前状态` 42,247 B + `测试与门禁` 14,117 B = **56,364 / 101,648 = 55%**；
把 `目标数据链路`（6,868 B，混合性质）也算进去只到 **62%**。**「70%」是一个没有判据命令的数**——
它和 A'-3e 第 3 节那批「自己会过期的数字」是同一族，只是这次被算错的对象是**改动前的现状**而不是代码，
而它仍然把方向指对了（该删的两节确实是最大的一块）。规矩 25 那句「不带命令的计数读起来像事实」
在这里命中了计划自己。

### 1. 落位判据：234 条候选、7 条零命中、**0 条需要落位**

步 1 的口径是「先落位再删」：删每条主张前先确认它在别处有主人。量具是一份脚本
（`/tmp/a3g_claim_scan.py`，**不随提交活下来，所以口径抄在这儿**）：

- 射程 = README `## 当前状态` → `## 技术栈` 与 `## 测试与门禁` → `## 本机环境的已知坑` 两个窗口内
  所有**反引号片段**；
- 「像主张」的判据 = 反引号内容匹配 `[0-9]{2,}[a-zA-Z%]?`，或长度 ≥6 且含 `.` `_` `/` `-` 且不含空格；
- 主人语料 = `git ls-files` 后按白名单留 `CLAUDE.md` / `.claude/rules/*.md` / `docs/progress.md` /
  `docs/progress/*.md` / `docs/api.md` / `src/**/*.py` / `tests/**/*.py` / `Makefile` / `docker*` /
  `pyproject.toml`，**排除 `README.md` 自身与 `docs/archive/`**（冻结快照不算主人）。
  第一版把 `src/**/*.py` 当 glob 直接丢给 grep，shell 不展形 ⇒ 造出一批假孤儿，改成
  `git ls-files` + Python 子串匹配才对。

读数：**主人语料 403 个文件 / 5,777,833 字符；候选短语 234 条；除 README 外零命中 7 条**——
逐条人判之后 **7 条全部有主人或本就无主人可言**，所以「先落位」这一支**没有落位动作**：
两节里没有一句是 README 独有的主张。这是本格最重要的一个读数，因为它把「删 README 会不会丢信息」
从担心变成了判据：**删的是复述，不是证据**。

收尾复跑（新文件只剩后一个窗口，`## 当前状态` 已不存在）：**19 条候选 / 3 条零命中**，
三条各自的形状值得写，因为它们是**量具的三种盲区**而不是三条债：

| 零命中项 | 为什么零命中 | 主人 |
|---|---|---|
| `*_lite.py` | 是个 **glob**，没有文件会字面写出它 | `ls tests/*_lite.py` → 4 个真文件 |
| `--cov-fail-under` | 这句主张的内容就是「**它不存在**」，子串匹配永远找不到否定主张 | 现量 `grep -rn cov-fail-under pyproject.toml Makefile` → 空 |
| `@pytest.mark.integration` | 字面 `@` 开头那一串在 tests 里不是唯一写法 | `grep -rln pytest.mark.integration tests/` 有命中，且 `pyproject.toml` 注册了 `integration` marker |

⇒ **按子串找「主人」的量具看不见 glob、看不见否定句、看不见同族变体**，所以「零命中」必须逐条读，
不能当待办数（同 A'-3f 第 3 节那三把正则各自失效的读数，本格是它的文档面版本）。

### 2. 新结构、三张图、八发冒烟

新节次：目录 → 这个项目在做什么 → 现在能跑什么 → 快速开始 → 系统架构 → 端到端冒烟 → 代码结构 →
四条约束 → 技术栈 → 常用命令 → 里程碑 → 测试与门禁 → 已知坑 → 安全 → **文档地图**（新增，
七行「事实类型 / canonical / 有没有闸 / README 留哪一句」）。

- **三张 Mermaid**（`grep -c '^```mermaid' README.md` = 3）：本仓此前**零 mermaid**，所以这是新引入的
  排版元素，语法按最保守写。**没有渲染器可验**（不为此装工具链、不联网），只做人眼语法审 +
  两处当场修掉的形状问题：`wrk -.文字.-> web` 这种**紧贴式点线标签**不保险，换成
  `wrk -.->|文字| web`；节点 id 用 `loop` 与 sequenceDiagram 的关键字同形，改 `wloop`。
  节点名逐个核过：全部是 `src/kb/` 下真实目录/文件与 `docker-compose.yml` 里真实服务，
  **没有画不存在的东西**（`reindex_all` 那一格画成孤立节点，正是为了画出「没有边」）。
- **八发 curl**（`grep -c '^curl' README.md` = 8）逐条对 `docs/api.md` 的字段表，
  端口用 `localhost:8000`（`make run` 实际绑的那个，见第 4 节 8010 那条）。
  开头两句是**会静默的前提**：默认 `identity_source=disabled` 时带全身份头也一律 401；
  而库里今天没有通路写出 `tenant` / `user` / `knowledge_base` 三行
  （`user` 零生产写者、`KnowledgeBase(` 只在测试夹具构造、CLI 冷启动属步 D'），
  所以这串命令**不是照抄就能通**——README 明写这一点，而不是假装它是个 quickstart。

### 3. 阶段表：4,205 字符那种长格压回 ≤300 字节，且断行债不复现

A'-3e 压掉的是「续行」，本格压的是**格内字节**：P3 / P4 / Agentic / P5 / P6 那几格原先各是
1,000–7,700 字节的单行，现在每格是「状态词 + 一句结论 + 台账指针」，全表最长格 265 字节。
判据沿用 A'-3e 那条 awk（数物理行而不是「看渲染」）：**阶段表 12 行 / 0 续行**（HEAD 同表也是 12/0，
A'-3e 修完没退步）。全文件 `awk 'length($0)>300'` → **0**。

### 4. 改写过程中抓到三处现役假话（都不属 IM 裁定）

| 在册那句 | 现量与判据 | 处置 |
|---|---|---|
| README：`tests/test_process_worker.py`「**36 条用例**」 | **48** 个顶层用例：`grep -c '^def test_' tests/test_process_worker.py` | 新 README **不写这个数**（写了就得每次加用例来改一次，而没有任何闸读它）；旧句随删一并消失 |
| `docs/api.md` **14 处** `localhost:8010` | 全仓 `8010` 在 `src/ tests/ Makefile docker/ CLAUDE.md .claude` **零命中**；`make run` 是 `--port 8000`（Makefile 的 `run:` 那一格） | **本步不改 api.md**（射程外）。登记给下一格文档闭环：那 14 发照抄必连不上 |
| `CLAUDE.md`「**五个 skill**」 | `ls .claude/skills \| wc -l` = **6**（缺的是 `kb-documentation`，它正是本格用的那一份） | 不改 CLAUDE.md（计划第 5 节明写不动）；在册同 A'-3c 那批「计数债」 |

8010 那条值得单独写一句机制：**`tests/test_api_docs.py` 里 `grep -c curl` = 0**——
那道闸对拍的是运行时路由树、依赖树、真响应键集、AST 错误码，**从不读 curl 示例块**。
所以 api.md 的示例端口不是「闸坏了」，是**结构性不在射程内**：它会一路假下去，直到有人照抄。
这与 A'-3d 那句「覆盖来自谁钉着它，而不是谁写得仔细」是同一件事的另一半——
**同一份文件里，被钉的字段表是活的，没被钉的示例是死的**。

### 5. 与既有规矩的对账（三条判据都在新文件上跑过）

- **不写端点总数**（`rules/http-entry.md` 步 Z）：判据
  `grep -nE '[一二三四五六七八九十0-9]+ ?(枚|个|条)端点|端点(总数|共)' README.md` → **2 处命中**，
  逐条读：一处是「本文**不写**端点总数」这句话本身，一处是「少写一个端点…都会红」讲的是闸的判据。
  **两条都是人判假阳性**，所以命中数 ≠ 违规数（这条判据不能只看计数）。
- **不复述 api.md 的枚数/行数**：新 README 对 api.md 只留指针（「完整端点清单以 api.md 的「端点」一节为准」），
  旧的「十四条断言分五组」那类句子全部删掉。小节名 `## 端点` / `## 门禁` 逐个打开确认真存在
  （A'-3e 第 4 节那条「按标题对拍会假阴」在这里反过来用：人眼过，不靠脚本）。
- **基线数逐字抄 + 日期锚 + canonical 指针**：`5471 passed / 0 failed / 21 skipped / 98%（14293 句缺 321）`
  仍标 **2026-12-15 步 A'-3f 那一通**，并新写一句「A'-3g 复跑 `make test` 仍是 5471 / 0 / 21；
  **覆盖率那两项没有重跑**」——本步只跑 `make test` 不跑 `make test-cov`，所以覆盖率账**故意继承**，
  不冒充今天新量（与 A'-3f 那条分层口径一致）。
- 另补一句 README 原来没有的诚实话：**「覆盖率下限 80% / 关键路径 90%」这一条没有闸**——
  `make test-cov` 不带 `--cov-fail-under`，`pyproject.toml` 也没有覆盖率门禁，它是人审口径。

### 6. 已实测

- `make lint` → All checks passed!；`make type` → Success: no issues found in 181 source files。
- `make test` → **5471 passed / 0 failed / 21 skipped / 63 warnings / 87.17s**，与 A'-2、A'-3e 两通、
  A'-3f 两通**同数**——本步零 `src/` 零 `tests/`，所以这是本轮第四次**复现**同一个数，不是新基线。
  秒数现量（87.17s 与本步无关，别引用）。取数这一通没有并行编辑（规矩 24）。
  **交付前又复跑一通**（文档面全改完之后）：`make lint` All checks passed!、`make type` 181 files、
  `make test` → **5471 / 0 failed / 21 skipped / 63 warnings / 82.40s**——同一棵树上两通差 **4.77s**
  而四项计数逐字相同，是 A'-3e 那条「秒数每次现量」在本格的第三次读数。
- **规矩 25 三形状复扫 README**：`.py:NN` → **0**；`.md:NN` → **0**；裸 `:NNN` →
  判据 `grep -noE ':[0-9]{2,}' README.md | sort | uniq -c` 得 **12 处**：`:8000` × **10**（宿主端口）
  与 `+00:00` × **2**（`--default-time-zone` 的字面值）。**全部人判假阳性**，无一是坐标。
- 表形状：`awk '/^\| 阶段 \| 内容/{f=1} …'` → 12 行 / 0 续行；`awk 'length($0)>300'` → 空。
- 快速开始与代码结构里的每个可核事实都现量过：六枚迁移（`ls migrations/versions/*.py`）、
  `head = 0006_im_layer_removed`、20 张表、compose 端口默认 3306 / 6379 / 9000 / 9001、
  `KB_STACK_PREFIX` 回落 `kb`、`milvus_uri` 留空即 Lite（`core/config.py` 的 `use_milvus_lite`）、
  worker 只有 `--worker-id / --max-rounds / --heartbeat` 三枚旗标（所以「不提供按 kind 跑」那句为真）、
  `docker/mirror.override.yml` 恰好三枚镜像且 RustFS 不在 `library/` 下、
  `ports: !override` 那半句的主人写在 `.claude/rules/environment.md`。
- 各节字节占比（判据 `/tmp/a3g_section_share.py`，按 `^## ` 切节、节题行不计）：
  `当前状态` 42,247 → **0**；`目标数据链路` 6,868 → **0**（并进三张图）；`测试与门禁` 14,117 → 3,355；
  新增五节（在做什么 / 现在能跑什么 / 系统架构 / 目录 / 端到端冒烟）0 → **10,714**，
  另 `里程碑` 2,010、`文档地图` 1,639。

### 7. 未验 / 在册（别读成已做）

- **README 一个闸都没有**：`grep -rn "README" tests/` → **0 命中**。所以 5471 全绿**不包含**
  「这份 README 说的是对的」，只包含「没把可执行的形状改坏」。本步全部结论只到**人工对账**这一层，
  与 A'-3a / A'-3f 同一口径。
  **（2026-12-17 步 F' 复跑：那个 0 是本格当时真量到的，之后被 B' 那通提交改写——
  今天同一条判据 **1 处命中**，且那一处只是 docstring 的指向而不是断言，
  「没有闸读它的正文」仍成立。改口与替代判据在「步 B' 的读数」第 6 节，
  本格保留 0 作 12-16 的读数。**这一格是本轮「结论对而判据坏」的第三发**：
  上一格（A'-3e）同一条命令同一种坏法，两格隔了 300 行说同一件过期事。）**
- **三张 Mermaid 没有渲染验证**：只做人眼语法审（保守语法、标签里的 `/` 与 `()` 加引号）。
  图与代码的一致性只到「**节点名在 `src/` 里存在**」，**没有**逐条证「每条边对应的排点语句都在」——
  那需要读 `workers/hop_*.py` 的派发点做对拍，本步没做。若渲染失败，坏法是 GitHub 显示代码块而不是报错。
- **八发冒烟没有真跑**：缺 `tenant` / `user` / `knowledge_base` 三行（正是 B' / C' / D' 要交付的），
  所以这一节今天只有「字段名与 api.md 对得上」这一层保证，**不构成**「照抄能通」的证据。
- **覆盖率没有重跑**：`98% / 14293 句 / 缺 321` 三个数属 A'-3f 那一通，本步继承。
- **`docs/api.md` 的 14 处 8010 仍在**（本步射程外），且已证明**没有任何闸会读到它**——
  修法要么改示例、要么给 `test_api_docs.py` 加一条「示例里的 host:port 必须能被仓内某处定义解释」的
  新判据，两者都不属这一格。
- **落位量具的射程是「反引号片段」**，散文里没进反引号的主张（「静默失踪」「看着像凭据问题」一类）
  不在它的候选里。那部分靠的是人逐句读完两节（本步实际就是这么做的），**没有量具**——
  这是本步最大的一条未验面。
- 未达成的自设目标要说白：计划写的是 **380–450 行 / 30–35KB**，落在 **573 行 / 41.5KB**。
  差额来自三处刻意保留：`已知坑` 全文（A'-3e 判它是 README 的精华）、`代码结构` 的逐行注释（5,229 B）、
  `快速开始` 里那两条会静默的 Docker 前置。**没有为了凑行数再砍内容**——目标区间是估的，
  而删到 450 行要把已知坑或结构注释二次压缩，那会开始丢证据。

## 步 B' 的读数（2026-12-16，自建登录 + 服务端会话 + `identity_source` 第三档 `session`）

**证据层级先说白**：替身级（随 `make test` 跑）+ **真 MySQL 8.4 库表读数**（`tests/test_auth_mysql.py`
八发 + `tests/test_migrations_mysql.py` 六发，scratch 库 `kb_p7r3`，默认 skip）。
**整链真依赖串链没有**——「起真进程 → 登录拿 cookie → 召回一篇文档 → 登出后立刻召不回」属本轮
收口那一格，本格不含。口径的 canonical 在 `.claude/rules/http-entry.md` 的
「自建登录与服务端会话」那一节（本步在该文件 `+192 / −20`），下面只写读数与偏离，不复述那一份散文。

### 1. 已交付 / 已真跑 两栏

**已交付**（代码在场且被 `make test` 跑过）：

- `core/credentials.py`：`hashlib.scrypt` 自描述串形（`scrypt$n$r$p$salt$hash`）、`DUMMY_PASSWORD_HASH`、
  `MAXMEM=128MiB`（默认 32MB 会被 OpenSSL 当场拒绝——这是参数表里唯一一个「不写就静默起不来」的项）。
- `db/models/auth.py` 的 `UserSession` + 一枚 `0007_auth_session`（**模型与迁移同批**）；
  `User.password_hash String(255)` 可空，可空是判定不是缺口。
- `services/auth/{sessions,login,audit}.py`：发票 / 点查认票 / 撤票 / 登录五步 / 审计。
- `api/auth.py` 两枚端点；`api/identity.py` 加 `session` 分支与 `session_cookie_of`（判据全仓只有一份）。
- `core/errors.py` 四枚 401；`core/config.py` 三项；`services/agent/gate.py` 六枚词根（**行为改动**）。
- 替身级用例枚数（判据 `grep -c '^def test_' <文件>`）：`tests/test_core_credentials.py` **14**、
  `tests/test_api_auth.py` **30**、`tests/test_agent_gate.py` **20**（原 16，本格 +4）。

**已真跑**（`RUN_INTEGRATION=1`，MySQL 8.4.13.1，scratch 库 `kb_p7r3`）：

- `tests/test_auth_mysql.py` → **8 passed / 2.20s**（同批另有一通报 **2.32s**；秒数现量，别引用）。逐发点名：
  `test_the_session_table_lands_with_the_documented_keys`（`uq_user_session_token_digest` 真建出来且是 UNIQUE）、
  `test_the_unique_key_on_token_digest_actually_bites`（第二条同摘要 ⇒ **1062**）、
  `test_a_real_scrypt_string_round_trips_and_an_over_long_one_is_not_truncated`（真串落真列宽，
  超长不是被静默截断）、`test_the_username_key_folds_case_on_the_real_collation`
  （`alice` 之后建 `ALICE` ⇒ **1062**；这条是「要不要两侧 `func.lower()`」的判据——SQLite 侧删掉那两处
  替身级**照样全绿**，只有真库分得出「两个人共用一个账号」与「两个账号」。
  **同发末段还有第二条读数**：`utf8mb4_0900_*` 属 **NO PAD** 一族，尾部空格参与比较，
  所以登录侧那两句 `strip()` 是承重的而不是整洁。**代价一并登记**：两侧套 `func.lower()` 后
  `uq_user_tenant_username` 的第二段用不上，索引退化成「按 `tenant_id` 前缀扫该租户的用户」——
  已知且接受（低 QPS，且同一条通路上 0.074s 的 scrypt 比它贵几个量级）。canonical 在
  `rules/http-entry.md` 那一节）、
  `test_the_status_column_reads_back_its_name_not_ordinal`（`cast(..., String())` 回 value 串）、
  `test_expires_at_is_a_microsecond_datetime_without_offset`（`DATETIME(6)` + naive UTC）、
  `test_revoking_twice_reports_false_and_the_real_engine_rowcount_is_zero`
  （**同一条 UPDATE 第二次：MySQL 报 0（改变数）而 SQLite 报 1（匹配数）**——规矩 12 在撤销这一族的
  第一次直接读数，所以 `revoke_session` 的布尔值由「写前点读 + 写后回读」得出，不读 `rowcount`。
  **这句归因已于同日步 C' 撤掉，两处读数都不成立**：那一发的谓词带 `revoked_at IS NULL`，第一次撤销
  已把该列写上值，于是它**匹配 0 行**——匹配数与改变数在同一发上是同一个 0，落在两种口径相同的那一批上，
  证不了差别；而「MySQL 报改变数」这一整句在经本仓通路时是假的（SQLAlchemy 的 MySQL dialect 连接期
  硬 OR 上 `CLIENT.FOUND_ROWS`，`connect_args` 摘不掉）。原句按当时的写法留着，读法以
  `CLAUDE.md` 规矩 12 与台账步 C' 第 2 节末条为准，读数在 `tests/test_roster_mysql.py`）、
  `test_a_real_login_round_trip_issues_and_recalls_a_ticket`（签发 → 认票 → 撤销 → 召不回，全在真引擎上）。
- `tests/test_migrations_mysql.py` → **6 passed / 3.33s** 复跑，**A'-2 那六发在 0007 之后仍绿**。
  这一发顺带把计划 §5 那句「双流离线」兑现成**真库档**而不是纸面：本文件对指定库是破坏性的
  （`test_downgrade_to_base_empties_the_database` 撤到 base 再升回 head），而
  `test_the_migrated_database_matches_the_model_metadata` 是在真库上跑 `alembic check`。
  **它证的是「0007 落库后库面等于模型」，不是「有历史数据的库上升级安全」**——后者要有数据才量得到，
  scratch 库是空的。

**未真跑**（别读成已做）：真进程串链（属收口）；生产机 scrypt 成本；带历史行的库上 `upgrade 0007`。

### 2. 与计划逐条偏离（全量，不是摘录）

1. **凭据拒登是六支，登记时写的是两支**（租户查无 / 租户状态认不出 / 租户停用 / 用户查无 /
   有账号无凭据 / 口令错），六支共用 `_DENIED_MESSAGE`，措辞里**不含租户字样**。判据换成量具而不是
   照散文数：`grep -oE 'reason="[a-z_]+"' src/kb/services/auth/login.py | sort -u`
   （`_stop_reason` 那五档走另一条 `return` 分支，不在这条 grep 里，也不该在）。
2. **多出一枚计划外的错误码 `account_stopped`**（计划只登记三枚）。停权那一支必须与凭据那一族
   **故意不同句**且排在口令校验之后，所以「复用一枚现成的 401」不是可选项。四枚全 401、
   `is_permanent` 一律 False、永久名单**不加**（这四枚不产生作业，`workers/settle.py:abandon`
   永远看不到它们——这句写进了用例注释，因为「为什么不进名单」比「为什么不红」更容易被后人重问）。
3. **裁定后半句「撤销现役会话」的实现位置被挪了**——本格最大的一处偏离，也是唯一一处
   「裁定的落点被改」，所以它在三处各留了字（`login.py` 模块头第四条、`sessions.py` 模块头、
   `rules/http-entry.md` 那一节第五个 bullet），免得后来人以为它在跑。
   批量撤销 `revoke_all_active_for_user` **不交付**，且**不留占位符号**（判据
   `grep -rn revoke_all_active_for_user src/` → 只命中两句「不交付」的说明，零定义零调用）。
   两条理由缺一条这个挪动都不成立：*机制*——`core/db_sync.py:get_session` 在异常路径回滚
   （有用例钉着 `tests/test_core_db_sync.py::test_a_failing_request_rolls_the_flushed_write_back`），
   登录期写在 `raise` 之前 flush 过的东西随异常消失；要持久只有开第三处提交点（翻案规矩 5，本步明令不做）
   或让端点对这一支 `return error_envelope` 而不 `raise`——后者今天**不红任何闸**
   （`test_the_error_tables_covers_every_declared_code` 按全局声明集合比，不按端点追可达性），
   而「不红任何闸」正是不能选它的理由。*语义*——**登录期撤销在时间上就是错的**：已离职的人不会再来
   登录，「等他自己敲门」对绝大多数离职者一次都不触发；真正该撤的那一刻是一发会正常提交的 200，
   属步 C' 的停用端点与步 D'。代价点名：库里留着「停权者的一张现役票」到自然过期，兜它的是读侧那句
   **403**（`principals_for_user` 四档停权逐次重判），所以撤销是账面整洁 + 纵深，不是承重墙。
4. **「三支」措辞当场改口为六支**：`core/errors.py:InvalidCredentialsError` 的 docstring 与本步
   未提交那批 `src/` 改动里的 `login.py` / `services/auth/__init__.py` / `db/models/identity.py`
   同批（本格 `src/` 共 5 文件 `+66 / −28`，零行为改动，只有 docstring 与注释）。
5. **计划 §4 预判「永久码闭集那一发必红」是预判错**（本轮第二次；第一次是 A'-2 那道 whoami 泄露闸）：
   `tests/test_core_error_permanence.py` **没有** `_EXPECTED_CLASSES` 那张贴计划里写的东西，
   `_all_error_classes()` 走 `pkgutil.walk_packages` 全量导入 + 递归 `__subclasses__()`，
   而闭合集合那一发（`test_the_permanent_family_is_exactly_the_declared_membership`）只筛
   `cls.is_permanent` ⇒ 一枚**非永久**的新类从筛子外面走过去，门禁一个字都不说。
   `_MUST_STAY_RETRYABLE` 也不兜（按名字点名的反向清单，不是闭合判据）。
   处置是**主动补** `_AUTH_FAMILY_NAMES` 四发参数化（`test_the_auth_family_is_unauthorized_and_never_permanent`：
   401 + 非永久 + 挂在 `UnauthorizedError` 之下，三件一起钉，少钉任何一件都会静默漂）。
6. **`docs/api.md` 的 `localhost:8010` 从 14 处涨到 16 处**——本步新写的两发 auth 示例沿用了那个
   错误端口（`make run` 绑 8000）。判据 `grep -c 'localhost:8010' docs/api.md` → **16**。
   在册未清（属收口），且 A'-3g 已证**没有闸读到它**（`grep -c curl tests/test_api_docs.py` → **0**）——
   **所以「本步又加了两处」恰恰是那条在册债会长大的方式**，不是笔误。
7. **改掉了两句现役假话**（不是 IM 残留，是与本步撞车的在册句）：`rules/http-entry.md` 那句
   「本轮仍零生产消费者的：认证 / 限流 / CORS 中间件」里认证那一半当场过期（按步 AC 立的分界
   「假话句当场改」），以及 `api/identity.py` 那句 `RequestMeta` 零消费者的欠账——`api/auth.py` 是
   `audit_columns()` 今天的唯一生产调用方（判据 `grep -rn audit_columns src/`）。
8. **gate 六枚词根落地时量到两处结构性残留 + 一处现实误伤**，三件全钉成断言而不是注释：
   `password_hash` 与 `cookie_value` **仍判 False**（`endswith` 只看词尾，`hash` / `value` 不在后缀表），
   `runtime` 也不拒（它的成因是「值被注入槽吞掉」不是「冒名」，兜它的是 `mcp.py` 的默认全拒）——
   `test_the_word_tail_judgement_leaves_two_known_holes`；`emp` 那枚词根卷进 `temp` / `temp_id`——
   `test_the_credential_stems_carry_measured_collateral_and_it_is_written_down`（同发还钉住
   `page_token` / `next_page_token` / `max_tokens` / `token_type` 这几枚**该被卷进来的**工具分页字段名）。
   现量：词根表 **38 → 44**，判据 `uv run python -c "from kb.services.agent import gate; print(len(gate._IDENTITY_STEMS))"`。
9. **`.env.example` 那一发要等用户跑 `make env-example`**：新两枚字段 `AUTH_SESSION_TTL_SECONDS` /
   `AUTH_COOKIE_SECURE` 不在模板里，`test_the_committed_template_matches_the_generator` 因此**是唯一那发红**。
   形状与 A'-1 那格逐字同——**等的是一条用户命令，不是待修的代码**（`.env*` 对代理禁读禁写）。
   顺带现量：`tools/env_example.py:SECRET_MARKERS` 是**六个**字面（`password` / `secret` / `token` /
   `api_key` / `access_key` / `aes_key`），命中字段名后还要过一道**类型闸**（注解不可解析或属
   `str` / `SecretStr` 才当凭据）；`Settings` 现量九项命中，而 `auth_*` 两项**都不命中**（判据写在
   `rules/http-entry.md` 那一节的配置 bullet）。**`int` 那种名字撞 `token` 的因此不会中招**——
   这条曾以「`CHUNK_MAX_TOKENS` 被清空导致 `cp .env.example .env` 起不来」的形态存在过。
10. **新量到一条环境事实，它改写的是冒烟处方而不是产品**：本机 curl **8.7.1**（libcurl/8.7.1,
    SecureTransport）会把带 `Secure` 的 cookie 在**明文 http** 上照发，所以 README 那发 `session` 档
    冒烟**不必**关 `AUTH_COOKIE_SECURE`。`Secure` 只约束浏览器。**这句之前是我凭直觉写反的**
    （初稿写的是「本机 http 冒烟要关掉这一位」），量了才改过来。
11. **`_CALLS` 那两发的夹具接函数而不是字面 raw token**：库里落的是摘要，写字面 token 会把
    「文档对拍」变成对一个库里不存在的值的对拍，且哪天换熵源它照样绿。夹具把 raw 经 `token_digest`
    之后再进表。

### 3. 计数对账

- **采集口径**（判据 `uv run pytest --collect-only -q --no-cov | tail -1`，两头各跑一次；
  pre-B' 那份来自 temp worktree `0ed855c`，交付后已 `git worktree remove`）：
  **5471 → 5582 = +111**。
- **运行口径**：**5581 passed / 1 failed / 22 skipped**。`passed + failed = 5582` **正好等于 collected**
  ——差额一条不多一条不少，不需要「大概是新用例里有一发没跑」这种解释。
- 与常驻基线 **5471 / 0 failed / 21 skipped** 的账：passed **+110 = +111 新用例 − 1**
  （那枚 −1 是 `test_env_example` 从绿转红，不是用例被删）；skip **21 → 22** = 新增
  `tests/test_auth_mysql.py` 那一发**模块级** skip。**模块级 skip 不进 collected**，
  所以别拿「collected − passed」去推 skip 枚数（这一条在本格被现量：5471 collected 与 5471 passed
  在 pre-B' 那棵树上逐字相同，而它同时有 21 枚 skip）。
  **本轮「复现同一个 5471」的性质到这一步结束**，B' 之后的数与它不同**不是回归**。
- 覆盖率：`src/kb` **98%**，`TOTAL 14647 句缺 326`（上一格 14293 句缺 321）。
  **句数 +354 而缺数 +5** 才是「98%」那一个词掩盖掉的读法。
- warnings：**`make test` 65 枚**（pre-B' 同命令 63，差额正是 `tests/test_api_docs.py` 那两发
  starlette per-request `cookies=` `DeprecationWarning`）；**`make test-cov` 97 枚**。
  **这两个数不可跨命令比**：同一份代码、只挑 `tests/test_health.py` + `tests/test_acl_role_gates.py`
  两个文件，`--no-cov` 报 **23** 枚而 `--cov=src/kb` 报 **47** 枚（`passed` 数逐字相同 38），
  多出来的是 `ResourceWarning`——coverage 的追踪改了对象回收时机。
  **以后引用 warnings 数必须带命令**（判据：同两个文件各跑一次 `-rw | tail -1`）。
  这是「一个数如果不带判据命令就没有可复现性」在**同一台机器同一份代码**上的一次更尖的形态。
- skip 明细：`-rs` 输出 **21 行 / 22 枚**（`tests/server_gate.py` 那一行带 `[2]` 占两枚）。
  与 A'-3e 量到的「枚数与行数不等」同族，别把行数当枚数。

### 4. 变异复验读数（十发，锚点逐字抄在这里，因为脚本住在 `/tmp` 不随提交活下来）

判据是「一次只改一处、`try/finally` 还原、锚点命中数≠1 就报『变异未施加、读数无效』而不是当成通过」。

| 变异（改的通路） | 读数 | 红名单 |
|---|---|---|
| M1 `_deny` 不付 dummy scrypt（`login.py`） | 3 failed / 36 passed | `test_each_denial_pays_exactly_one_scrypt[user_absent / no_credential / whitespace_username]` |
| M2 会话 cookie 不再 `HttpOnly`（`api/auth.py:login`） | 2 failed / 37 passed | `test_the_set_cookie_string_carries_every_attribute_we_claim[secure / insecure]` |
| M3 CSRF 判据挪到撤销之后（**单点**，`api/auth.py:logout`） | **39 passed 全绿** | 空 |
| M4 `session` 档也认身份头（`api/identity.py:resolve_actor`） | 2 failed / 72 passed | `test_an_identity_header_does_not_pick_the_identity_under_the_session_source` + `test_the_session_source_refuses_a_header_only_request` |
| M5 重复 cookie 变成「两条才拒」（`api/identity.py:session_cookie_of`） | 2 failed / 37 passed | `test_a_repeated_session_cookie_is_refused_rather_than_first_wins[two_cookie_headers / two_pairs_in_one_header]` |
| M6 认票不再看 `revoked_at`（`sessions.py:read_session`） | 3 failed / 36 passed | `test_logging_out_recalls_the_ticket_immediately` + `test_a_tampered_cookie_says_the_same_thing_as_a_revoked_one` + `test_a_second_logout_reports_false_and_writes_no_second_audit_row` |
| M7 在 `logout` 里塞一处 `session.commit()` | 1 failed / 22 passed | 只有 `test_the_http_commit_sites_are_exactly_the_two_adjudicated_ones`，红话逐字 `AssertionError: api/auth.py 提交了 1 次，配额是 0` |
| M8 默认档位从 `disabled` 翻成 `session`（`core/config.py`） | 2 failed / 136 passed | `test_the_identity_seam_is_closed_by_default` + `test_an_unconfigured_deploy_is_closed_by_default`（两档：接缝默认关、未配置的部署默认关） |
| T1 **两点**变异：撤销排在前 **且** `except` 里 `rollback()` 改 `commit()` | 5 failed / 34 passed | `test_a_bad_csrf_leaves_the_ticket_active[header_absent / header_empty / header_blank / header_wrong_value]` + `test_two_csrf_headers_are_refused_rather_than_first_wins` |
| G1 摘掉 gate 的 `"session",` 词根（`agent/gate.py`） | 6 failed / 113 passed | `test_a_credential_or_session_coordinate_is_refused[session_id / sessionId / SESSION_ID / session / session_key]` 五发 + `test_the_credential_stems_are_in_the_table_not_just_in_the_prose[session]` |

**M3 与 T1 是同一件事的两半，也是本格最有用的一条读数**：单独把 `_require_csrf` 挪到
`revoke_session` 之后**全绿**——CSRF 那一支走 `raise`，回滚使那次撤销从未落库，症状被另一条机制盖住。
要让它现形必须同时把 `except` 里的 `rollback()` 改成 `commit()`。**这条读数的用处不是「测试不够」，
而是写下「这一族的正确性由两件事共同撑着，单点变异测不到它」**。

**量具自己的一条读数（本格新增，值得进规矩 25 那一族的账）**：第一版脚本按**裸函数名**比对红名单，
而 pytest 报的是**带参数化后缀的 id**，于是 M1 / M2 / M5 三发被误判成「期望那发未红（空转）」——
**红名单里明明有它**。第二版改前缀匹配后三发全部**点名命中**，读数一字未变。
**症状不是漏验而是「把通过报成失败」**，这类误判比假阴更难发现，因为它让人去补本已存在的闸。
判据口径因此要写成「比对 `FAILED <file>::<test>` 里的 `<test>` 时**必须含参数化后缀**」。
（同族此前四次：A'-3e 的按标题文本对拍小节名假阴、A'-3f 的中文子串级假阳性、A'-3c 的 `awk length`
按字节计、AF 的裸号判据把 `:9001` 当行号。）

**M7 复现了两次，而且第一次是失败的**：收尾另往 `login` 通路注入 `session.commit()` 时，锚点串
`    issued = authenticate(` 在 `api/auth.py` 里命中 **0** 次而当场 `AssertionError`；
紧随其后那句 `1 passed` **不是变异读数**（变异未写入，工作树当时对 HEAD 本就干净，
`git status --short` 为空）。换成 `    ttl = int(settings.auth_session_ttl_seconds)` 这个
**先 `count(...) == 1` 断言过**的锚点才拿到上面那一行。**这是「锚点命中数必须先断言」在本格的第二次兑现。**

### 5. 已实测

- `make lint` → All checks passed!；`uv run ruff format --check src tests` → **383 files already formatted**；
  `make type` → **Success: no issues found in 188 source files**（pre-B' 是 181，差额是本步新增模块）。
- 独占工作树三通（不在同一时刻，秒数互不相同、计数逐字相同）：`make test-cov` →
  **5581 passed / 1 failed / 22 skipped / 97 warnings**，`TOTAL 14647 句缺 326 / 98%`；
  `uv run pytest -q -rw`（不带 cov）→ 同计数 / **65 warnings**；再一通 `--cov` → 同计数 / 97。
  **取数三通期间零编辑**（规矩 24）。
- **文档面全部落地后又复跑两通 `make test-cov`**（回填 README / `CLAUDE.md` / `docs/progress.md` /
  本台账之后，为的是让写进文档的三数对应交付那一刻的树）：计数与覆盖率**逐字复现**
  （5581 / 1 / 22 / 97，`TOTAL 14647 缺 326 / 98%`），而秒数是 **117.03s → 191.54s → 138.39s**
  ——**同一棵树三通差到 74 秒（1.6 倍）**。这是「别把秒数当常数引用」目前最尖的一发读数：
  早前各格看到的差是 3.49s 量级，这一格是七十四。
  另跑一发**闸相关的窄通**（`--no-cov`，九个文件）→ **411 passed / 2 warnings / 15.02s**，
  那两枚 warning 是 `tests/test_api_docs.py` 的 starlette per-request `cookies=`
  `DeprecationWarning`（在册，别顺手改成 client 级 cookies——那会掩盖「登出后立刻召不回」那发验收）。
  这一发是**刻意复跑**给 `CLAUDE.md` 与 `docs/api.md` 的：`test_repo_claude_md_parses_without_warnings`
  真读 `CLAUDE.md` 正文（钉标题层级序列与零 warning，不锁节点数），所以本步改 `CLAUDE.md` 不是零闸动作。
  **要说白一处顺序**：这两通之后本台账还被改过（改的就是这段与前面几节），而**没有任何闸读台账**
  （判据同台账 A'-3a 第 4 节），所以三数不受影响——这恰好是那条判据的又一次兑现，不是免责。
- 真库两档：**8 passed / 2.20s**（`test_auth_mysql.py`）+ **6 passed / 3.33s**（`test_migrations_mysql.py`），
  凭据取自 `docker inspect kb-mysql` 的容器 config（**不读 `.env`**，同第四轮步 S 那条口径），
  口令不进输出也不进日志。
- 十发变异复验全部还原后 `git status --short src/` 只剩本步在册的 5 文件，`make lint` 复跑仍绿。
- **本步跨两通提交落地**（代码 `019aaeb` 已推送 + 文档闭环这一通），不是「一步一提交」被破：
  中间那次是用户在步中要求「先提交推送本次会话已修改的内容」。**代价要说白**：`019aaeb`
  那一通**单独看是红的**——这是**推理不是读数**（它已带 `core/config.py` 的两枚新字段而模板未重生成，
  `test_the_committed_template_matches_the_generator` 因此必红；没有为它单独跑过全量）。
  **同一结论有第二条独立证据**，来自 `git show --stat` 的文件表而非模型：那一通改了 `api/router.py`
  （挂上两枚新路由）却**没碰** `docs/api.md` 与 `tests/test_api_docs.py`，而后者按运行时路由树对拍
  小节集合——所以它至少红两发，且红的是「文档没跟上」而不是「代码有 bug」。
  这条口径值得单独记：**文件表级推理可以升级为两条独立证据交叉**，比只押一条强；
  但它仍然是推理——没有 checkout 回去跑，就不能写成读数。
  本通补齐的是文档面七件（`rules/**` 三份 + `CLAUDE.md` + `README.md` + `docs/api.md` + 本台账）
  加第四枚错误码 `account_stopped`、`gate.py` 六枚词根、`identity.py` 的列注释口径。
  所以「B' 交付」的锚点是**第二通**，引用 B' 的数不能拿 `019aaeb` 说事。
- **规矩 25 三形状复扫本步新增行**（判据：
  `sed -n "/^## 步 B'/,\$p" docs/progress/p7-round2.md` 导出本格，再分别过
  `grep -E '\.py:[0-9]+'` / `'\.md:[0-9]+'` / `':[0-9]{2,}'` 三把。
  按小节名切而不是按行号切，是因为行号本身会随后续格子漂）：
  `.py:NN` → **0**；`.md:NN` → **0**；裸 `:[0-9]{2,}` → **4 行 / 4 次**
  （`grep -oE ':[0-9]{2,}' | sort | uniq -c` 现量：8010 端口三行 + 9001 端口一行），
  逐条人判**全是端口**——要么是**在册债本身被点名**（那句 `localhost` 加 8010），
  要么是**复述既有的假阳性举例**（AF 那条「裸号判据会把 RustFS 控制台端口当行号抓」）。
  **真实行号指针 0 处。**本条刻意**不写出那两个端口名**：为说明「命中全是端口」而把端口写成
  `host:port` 形状，会让这条 note 举的例子正是它要排除的形状——**本段初稿就为此自造过一条假命中**。
  本格另有两处同类噪声被当场删掉：**第四族 vendor 坐标**（为解释「它不在射程内」而复举了一遍，
  于是 `.py:NN` 那把抓到 1 处它自己要说明的东西；处置是删例子而非加豁免——那个坐标
  `CLAUDE.md` 与本文件早前的格子已各举过，新散文再抄一遍只是给「仓内坐标命中数」添假命中）。
  **而且这个 4 是改完这段之后重量的**：改之前它是 6，第一版写的是「五处」。**同一份散文里
  「引用计数要现量」这条在本格兑现了两次，第二次是被自己的复扫逼出来的。**
  复扫在本轮第五次抓到量具自身的噪声（前四次：A'-3e 的小节名对拍假阴、A'-3f 的中文子串假阳、
  A'-3c 的 `awk length` 按字节计、AF 的裸号把端口当行号）。

### 6. 未验 / 在册（别读成已做）

- **限流没有落**（裁决就是本轮不落）。`0.074s/次` 是**本机** scrypt 读数，**生产机未量**，
  所以「约十几个 QPS 吃满一核」是**按本机外推**而不是量到的——写成未验项，**不写成「已缓解」**。
- **登录端点不校 CSRF**：它没有可信上下文可破坏，但这意味着 CSRF 防线**只覆盖登出那一族**。
- **`__Host-` 前缀**在册待收紧（http 下浏览器直接丢掉它，等于弄坏默认的本机联调）。
- **并发「登录 × 离职撤销」的交错只写判据、未量**——**别读成「竞态已排除」**
  （同第四/五轮对死锁那族的裁决口径）。今天唯一兜底是读侧那句 403。
- **`token_digest` 全表唯一 ⇒ 结构上没有「按人列出现役会话」的通路**：这是取舍不是遗漏，
  但它让「登出所有设备」今天无法实现，批量撤销因此排在 C' / D'（第 2 节第 3 条）。
- **带历史行的库上 `upgrade 0007` 没量**：真库六发跑在空 scratch 库上，「`password_hash` 可空
  所以历史行不炸」是**推理**（写在 `db/models/identity.py` 那条注释里）而不是读数。
- **`identity_source` 的 `Literal` 成员集合仍没有闸**（A'-3c 现量：18 个测试文件全是传值）——
  所以「加档 ≠ 放开」这条的正确性只由自写用例撑着，M4 / M8 两发变异就是给它补的量具。
- **`docs/api.md` 那 16 处 `localhost:8010`** 与 **`rules/http-entry.md` 那份「加一枚端点的连带」
  清单自己的沿革算不通**（那句加法给 5+4+3=**12** 而「现在逐件列」的清单是 **7**；判据
  `awk '/必改今天走的是七件/{f=1} f&&/^  [0-9]+\./{c++} /计数句不再是其中一件/{if(f){print c; exit}}' .claude/rules/http-entry.md`）
  ——两笔都在册，都留给收口那格。后者正好是该清单自己那句「没有任何一道门禁发现它变短或变长」的实证。
  **顺带量到该判据自身的一处坏法**：用区间式 `awk '/起点/,/终点/'` 写它会**静默重启**——
  起点那句在文件里出现**两次**（一次是小节标题、一次是那份 判据 把自己整条引文写进了正文），
  于是区间从头再来并把不相关的尾部算进来。本格现量两种写法都是 **7** 所以读数没错，
  **但一致是巧合不是性质**：重启后那段尾巴里没有「两空格 + 数字 + 点」开头的行
  （判据 `grep -c '必改今天走的是七件' .claude/rules/http-entry.md` → **2**、
  `grep -c '计数句不再是其中一件' …` → **2**，两个模式各出现两次，重启条件是成立的）。
  口径因此定为「**数清单用带 `exit` 的旗标式，不用区间式**」。这是本轮第六次抓到量具自造的噪声。
- **README 与 `rules/**` 零闸覆盖**：没有任何文档闸读 `rules/**` 的内容（判据在台账 A'-3a 第 4 节），
  也没有任何测试**读 README 文件**——`grep -rn README tests/` 现量 **1 处命中**，
  而那一处是 `tests/test_config.py` 里一句**指向** README 的散文（docstring 说「三处都按这三档说话」），
  不是断言。**A'-3g 当年写的是「零命中」，本步把它改成 1 处**——加它的是 B' 自己那通提交，
  所以结论没变、判据变了。要区分「提到 README」与「读 README」得再看
  `grep -rn 'read_text' tests/ | grep -c README` → **0**（判据）。
  本步写进那两处的句子因此只到**人工对账**。本格**有**闸覆盖的面：`tests/test_api_docs.py`
  （小节 / 字段表 / `_CALLS` / 错误码 AST 对拍）、`tests/test_app.py` 两张配额表、
  `tests/test_core_error_permanence.py`、`tests/test_parsing_markdown.py`（这一发真读 `CLAUDE.md` 正文）。

## 步 C' 的读数（2026-12-16，自建名册：部门树 / 用户 / 归属边 + 七枚端点）

**证据层级先说白**：替身级（随 `make test` 跑）+ **真 MySQL 8.4 读数九发**
（`tests/test_roster_mysql.py`，scratch 库 `kb_p7r3`，默认 skip）。
**整链真依赖串链没有**——「CLI 建第一个管理员 → 登录拿 cookie → 建部门树 → 授权 → 召回得到那篇文档」
属本轮收口那一格，本格不含。
`src/` 里**没有任何一处真的建出一个用户**：写端在场，读端在场，把第一行落进库的那个人还没有（步 D'）。

口径分三层，本台账只写读数与偏离，三份散文各管自己那一层、互不抄（步 AA/AB/AC 立的分界）：
业务判据在 `src/kb/services/roster/` 三份模块头，跨层口径在
`.claude/rules/acl.md`「名册写端不派发」与 `.claude/rules/http-entry.md`「名册写端一族」，
对外字段表在 `docs/api.md` 那七个小节。

### 1. 已交付 / 已真跑 两栏

**已交付**（代码在场且被 `make test` 跑过）：

- `services/roster/`（新包）：`__init__.py` 91 行 / `departments.py` 522 / `users.py` 781 /
  `memberships.py` 425（判据 `wc -l src/kb/services/roster/*.py`。**这五个数交付前复核换过一遍**：
  初版记的是 89 / 522 / 776 / 336，差额全在第 8 节那三处代码行为修正与新增的口径六，
  `memberships.py` 一次涨 89 行）。纯业务判据 + 只 flush，
  零 `Session` 出签名以外的口子，零提交点（见第 4 节 M4）。
- `api/roster.py` 438 行（初版 434；复核搬走了 `MEMBERSHIP_MAX` 的定义、换回一条指路的注释）、
  **七枚端点**（判据 `grep -c '^@router\.' src/kb/api/roster.py` → **7**）：
  `POST|GET /v1/departments`、`GET|POST /v1/users`、`PUT /v1/users/{user_id}`、
  `GET|PUT /v1/users/{user_id}/departments`。
- `services/acl/guards.py` `+118 / −15`：两枚新闸（`require_roster_admin` 放行
  `{kb_admin, super_admin}`、`require_role_admin` 只放行 `{super_admin}`）——**这两张放行集的差
  就是冷启动第二道锁的机制本体**，见第 6 节第一条。
- `services/auth/sessions.py` `+82 / −6`：`revoke_all_active_for_user` **交付**（B' 挂出去的那笔债
  的兑现方），唯一生产调用方是 `update_user` 写完停权档那一支。
  **那个数在本格写完后又动过两次**（初稿 `+78 / −3` → 落代码时 `+89 / −6` → 交付前复核 `+82 / −6`），
  最后一次是复核把「已撤的票不覆盖 `revoke_reason`」与「按档位映射」那两处手抄的谓词清单
  收成了共用的一份（少 7 行），不是回退了功能。判据 `git diff HEAD --numstat -- <路径>`——
  **必须带 `HEAD`**：`git diff --numstat` 只比工作树与暂存区，而这批文件已全部暂存，
  不带 `HEAD` 会量出 `0 0`。
- `core/credentials.py` `+64 / −1`：`password_length_issue`——全仓唯一一处长度判据，
  **下界住在服务层而不是 pydantic**（`api/roster.py` 的 `Body(min_length=1)` 只挡空串）。
- `db/models/identity.py` `+25 / −2`、`api/auth.py` `+21 / −7`、`api/router.py` `+4`：常量与挂载，
  零 schema 改动。（`api/auth.py` 初稿记的是 `+17 / −5`，差额是交付前复核给两份 docstring
  补的改口句，零行为。）
- **零迁移、零新配置、零新依赖**（三条判据：`git status --short migrations/ src/kb/core/config.py
  pyproject.toml` 为空；`ls migrations/versions/` 末尾仍是 `0007_auth_session.py`；
  本步没碰 `.env.example` 该覆盖的字段集合）。所以 0007 之后那批库形状数（步 A'-3a 算的
  20 张表 / 244 列 / 94 枚声明键）**不因本步作废**——复跑
  `tests/test_migrations_mysql.py` → **6 passed / 3.38s** 是它的读数，不是纸面推断。
- 替身级用例（判据两条，**两个数不等**）：

  | 文件 | `grep -c '^def test_'` | `--collect-only -q | grep -c '::'` |
  |---|---|---|
  | `tests/test_roster_departments.py` | 36 | 44 |
  | `tests/test_roster_users.py` | 73 | 99 |
  | `tests/test_roster_memberships.py` | 43 | 50 |
  | `tests/test_api_roster.py` | 35 | 63 |
  | 合计 | **187** | **256**（现量 `pytest` 那四文件合跑，读数写在下面第 3 节） |

  **这张表交付前复核换过一遍**：初版是 36 / 73 / 39 / 35 = **183** 与 44 / 99 / 46 / 63 = **252**。
  差额 4 枚定义 / 4 枚 collect 全在 `test_roster_memberships.py`，来自第 8 节那两处行为修正的用例
  （回读集合不符翻 409、`IntegrityError` 按「那条边在不在」分派）。
  **两列不相等仍是本表的用意**：`@pytest.mark.parametrize` 一发定义产数枚，判据得分别跑
  `grep -c '^def test_'` 与 `--collect-only`。

  **本表是刻意写的**：引用「名册替身级多少发」必须先说按哪一把量。差额 69 全来自参数化，
  而 `grep -c '^def test_'` 结构性地看不见它——同族此前一次是步 A'-3g 那句「36 条用例」实为 48
  （那一处是 docstring 写死数字没人复跑，本表是每次现量）。
- `tests/roster_support.py`（385 行）：共用夹具与量具（`World`、闭包 seed、语句序列断言）。
  名册三侧 + HTTP 侧共用它，**而闭包自反行是夹具替服务层补的**——`_CALLS` 那类门禁不能靠前一发的
  回执喂后一发（判据独立可打），这一点在 `tests/test_api_docs.py` 的 docstring 里点名了理由。
- `tests/sql_trace_support.py` `+24`：`writes()` 与 `statement_heads()` 两枚量具。
  后者存在的理由写在 docstring 里：`SAVEPOINT sa_savepoint_1` 一类短语句没有 WHERE、按 `writes()`
  的口径不算写，而「一条边套一个 savepoint」只有数它们才量得出来。

**已真跑**（`RUN_INTEGRATION=1`，凭据取 `docker inspect kb-mysql` 的容器 config，口令不进输出）：

- `tests/test_roster_mysql.py` → **9 passed / 4.35s**（同批另有一通报 **4.12s**；秒数现量，别引用）。
  逐发点名（每发旁边那句「为什么替身级出不来」是本格的主要产出）：
  - **R1** `test_the_roster_tables_landed_with_the_documented_key_set`——读 `information_schema`
    而不是读生成的文本：`uq_membership_user_department` 真建出且**不含 `tenant_id`**（规矩 14 的
    已知缺口在这一表上成立）、`department` 上**零枚 name 索引**（当场改掉 `departments.py:_find_sibling`
    的**理由**那一半）、`is_primary` **没有 `server_default`**——兜住不带值 INSERT 的是 ORM 的 Core 侧默认。
    **本文件初稿那句「省略它的裸 SQL 在 SQLite 上永远成功」被现量否证**：两侧都硬失败，
    **差别在通路不在方言**。
  - **R2** `test_the_membership_key_bites_and_one_collision_keeps_its_siblings`——逐条 savepoint 的
    失败半径：撞键只吞那一条边，其余该插的插进去了。批量 INSERT 的形态下「有一条已在」会让整段回滚，
    那段论证此前只有源码读据。
  - **R3** `test_the_department_name_equality_folds_case_and_accents_on_the_real_collation`——
    `utf8mb4_0900_ai_ci` 折叠大小写**与重音**，SQLite 两者都不折叠，于是「这两个名字算不算同一个部门」
    在两引擎上是两个答案，而 `func.lower()` 在真库上冗余、在替身级承重——**一句话在两个引擎上承重相反**。
    同发第二条读数：**REPEATABLE READ 的读视图**——一条 Session 建立读视图**之后**别家提交的行，
    它自己再也读不到（新 Session 才读得到）；SQLite 每语句起新事务，这一族在替身级**结构性出不来**，
    而它正是规矩 15 那句「挡不住别人已经改完」的机制本体。
  - **R4** `test_two_uncommitted_creates_with_the_same_name_leave_two_rows_and_no_error`——
    两笔未提交的同名创建**并存且零报错**，第三笔提交才判成 `already`。那一列上没有唯一键，
    数据库挡不住，所以「并发下仍可能建出两行同名」从此是**带读数的在册项**而不是未收口假设。
  - **R5** `test_an_out_of_range_sort_order_is_refused_before_sql_and_clamped_by_the_server`——
    三段三种现实：走生产通路 ⇒ `ValidationError` 且**不发 SQL**；裸 SQL 撞库当前 `sql_mode`
    （严格 1264 / 非严格落库，**两支不预设**）；裸 SQL **显式**关严格 ⇒ **静默截断到 2147483647** 一声不响。
  - **R6** `test_the_anchor_lock_serialises_two_reads_on_the_same_person_only`——兑现
    `memberships.py` 那句「`FOR UPDATE` 在 SQLite 上是 no-op，本步未量」：`resolve_user` 取锚点行锁、
    `list_users` 不取。
  - **R7** `test_a_dirty_role_row_is_refused_in_strict_mode_and_blanks_out_otherwise`——
    `guards._require_role` 那句「本列未单独实测」在本列兑现：严格模式 1265 写不进来（所以
    `unrecognized_role` 那一支在严格部署 + 我方写路径上不可达，它防的是非严格部署**与迁移摘掉成员后的
    历史行**——正是 `0006_im_layer_removed` 摘 `DocumentSource.ROBOT` 那种形状）、非严格读回**空串**、
    空串过不了 `UserRole(...)` ⇒ 403 且 `detail` 恰好三键**不回显库里的值**、
    反证那一半**整实体读不抛**而给 `role == ""`（一个看起来完全合法的 `str`，谁都不报错）。
  - **R8** `test_the_replacement_reads_back_instead_of_trusting_the_rowcount`——见第 2 节末条（否证规矩 12 的理由）。
  - **R9** `test_the_membership_key_gap_is_held_shut_by_the_key_itself`——那枚键**比它该有的更严**：
    拿另一家的 `tenant_id` 插同一对 `(user_id, department_id)` 也撞 `uq_membership_user_department`。
    今天不出事的原因是两个 id 全局自增、跨租户凑不出同一对——**那是自增分配给的，不是任何判据给的**。
    谓词侧带 tenant 的代价是零（唯一键以 `user_id` 打头），所以「为了性能去掉租户谓词」**没有性能可换**。

**未真跑**（别读成已做）：真进程整链（属收口）；名册 × 授权的并发交错；名册写端在**生产 `sql_mode` 部署**上
的那一支（R5/R7 都刻意不预设严格与否，两支各自有读数，但**本机这台不是生产那台**）。

### 2. 与计划逐条偏离（全量，不是摘录）

1. **计划 §7 写「四枚端点」，落地七枚**。拆分处是三处而不是两处：「用户建改」拆成
   `POST /v1/users` + `PUT /v1/users/{user_id}`（PUT 的 `role` / `status` 是必填体字段，见第 4 条），
   「成员关系改」拆成 `GET|PUT`，部门补一枚列表读端。**这是本轮第三次「计划按功能块数、落地按 HTTP 形状数」**
   （前两次是 A'-1 的枚数与 A'-2 的列数）——同一个成因：计划里「读端」是一个词，在 REST 面上是两枚路由。
2. **计划 §7 预判「会红 `test_job_chain_closed` 根集」是预判错**（本轮第二次撞同一族，第一次是 A'-2 的
   whoami 泄露闸、第二次是 A'-3c 的「加档不红任何闸」）。机制：`_ENTRY_FILES` 只有 `intake.py` 与
   `api/acl.py` 两枚根，名册不在里面，所以「后来人给名册接上派发」不会红在可达性那几条，
   只会红在「派发调用点恰好四处（三文件）」那条**计数**上。**少一枚根不等于少一道闸，但红话会从
   「哪个文件多排了」退化成「数目不对」**——这条差别已写进 `rules/http-entry.md`。
3. **名册一个作业都不派，且不是注释许诺的**：三枚 AST 闸逐模块钉住（见第 4 节 M1~M3）。
   计划 §7 那句「`pepper` 从哪取一并判」**没做也不该做**——名册不收 PII 四列，判据
   `grep -rnE "phone_digest|phone_last4|email_digest|avatar_url" src/ --include='*.py'` → **9 处命中，
   逐条读没有一处是读写语句**（4 处列声明、1 处列注释、3 处讲别的列时的类比、1 处同形不同物
   `core/crypto.py:phone_last4()`）。`core/crypto.py` 在 `src/` 仍零 import（判据
   `grep -rn "core.crypto" src/` → **0**、`tests/` 恰 **1**）。
   **本条初稿只给了一列的判据却主张四列的结论**——一条按 `phone_digest` 扫的 grep 永远扫不到
   `avatar_url`，那是「计数不带判据」的另一种犯法。
4. **`PUT /v1/users/{user_id}` 的 `role` 与 `status` 必填**，且**没有默认值**：给任何默认，
   PUT 就在语法上仍是 PUT、语义上退成 PATCH，下场是一发只带 `{"display_name": …}` 的请求把人
   **静默降成 member 并静默激活**。「不改」在这一形状里不存在。
5. **成功码恒 200，本模块不出现 201**。现量：`grep -rn "status_code" src/kb/api/` 只命中 `health.py`。
   理由是幂等语义而不是「保持一致」：`created` 与 `already`、`replaced` 与 `unchanged` 对客户端下一步
   是同一件事，分到 201/200 让重放方必须写两个分支。
6. **`PUT .../departments` 的体是裸数组**（`[1,2]`），全仓第一枚「体不是对象」的端点——
   代价落在**门禁**上：`tests/test_api_docs.py` 的 `_CALLS` 请求形状类型为此放宽（见 `docs/api.md`
   门禁一节）。这是「产品形状改到文档量具」的一处，值得点名而不是藏进 diff。
7. **三档停用与同批撤票是这一族唯一的 fail-closed 写侧动作**，且它把 B' 那两句在册话兑现成**名字不对**的形状：
   落地的写端叫 `update_user`（`PUT /v1/users/{user_id}` 的一档状态），**没有叫 `disable_user` 的东西**
   （判据 `grep -rn "disable_user" src/` → **0**）；而「级联撤 `acl_grant`」**没裁也裁不了**——
   users 侧那枚 AST 闸把 `add_grant` / `revoke_grant` 列进禁用集，等于把这条路在名册侧结构封死。
8. **`uq_membership_user_department` 不含 `tenant_id` 那笔按计划「登记不动」，但本步把它从纸面矛盾
   升成读数**（R9），并顺带量到「去掉租户谓词没有性能可换」——那条取舍因此不再只是规矩 14 的教条。
9. **本步否证了 `CLAUDE.md` 规矩 12 的理由那一半**（本格最重要的一条读数，也是本轮第二次改到
   跨模块硬规矩的措辞）：那句「MySQL 报改变数、SQLite 报匹配数」在**经本仓通路时是假的**——
   SQLAlchemy 的 MySQL dialect 在连接期把 `CLIENT.FOUND_ROWS` 硬 OR 进 `client_flag`，
   `connect_args` 摘不掉，于是经它报的是**匹配数**，与 SQLite 同侧。真实的形状是
   **同一台库、两根客户端管子两个数**：裸 `pymysql` / `mysql` 命令行报改变数，代码里的数是匹配数。
   结论（不信 `rowcount`、回读再判定）**一字未动**，动的是理由。**当时写的是「连带改口四处」，
   那个数是第一波**：把整句沿引用它的所有句子扫完以后是 **23 个文件**（三代判据与逐代漏法在
   第 7 节，那节因此是这一条的正主）。第一波那四处是：
   `CLAUDE.md` 规矩 12、`tests/test_auth_mysql.py`（那一发 B' 写的「MySQL 0 / SQLite 1」——**两处读数
   都不成立**：谓词带 `revoked_at IS NULL`，第二次匹配的就是 0 行，落在两种口径相同的那一批上）、
   `tests/test_workers_discard.py`（**双重错**：既把口径差安在方言上，又误读了注入时刻——那一发
   匹配数与改变数都是 2，对两种口径**不分辨**，它钉住的仍是「返回值不许来自这个数」）、
   `.claude/rules/workers.md`。本台账上面步 B' 第 1 节那句原话也已就地追加改口（追加不覆写）。
10. **`dept_admin` 那笔债不因名册落地而减少**：计划把它算作 C' 的顺带产出，实际一句没动——
    `guards.require_grant_admin` 的签名没有 `document_id`，名册给了部门行而没给「这篇文档归哪个部门」的
    可信判定，那是两件事。
11. **`.env.example` 那一发红与本步无关但仍然红**：`git status --short` 里 `config.py` 干净，
    红的是 B' 那两枚字段（`AUTH_SESSION_TTL_SECONDS` / `AUTH_COOKIE_SECURE`）至今不在模板里
    （判据即那条用例自己的 diff 输出）。等的是用户跑 `make env-example`，**不是待修的代码**。

### 3. 计数对账

四通都在独占工作树里跑（规矩 24），且**都在本步 `src/` 与 `tests/` 落定之后**：前三通的编辑只碰
`.md`、不进被测行表；第四通之前动了四处 `src/` docstring（`workers/hop_parse.py` +4/−1 一类），
**它同样不换语句数**——机制是 coverage 的语句集合来自 AST，多行字符串只按**起始行**记一条，
所以在 docstring 内部加减行是「行数变了而句数没变」；这与 A'-3f 那格「改了 15 个 `src/` 文件但只动
docstring 与注释，所以 5471 是复现而不是巧合」是同一条机制的第二次被用到。
**「四处」是「第四通之前」那一格的数，不是本步总数**：同一条归因改口后来铺到 9 个 `src/` 文件，
射程与判据在第 7 节；机制仍同上句，所以**不为此重取第五通**。
因此四通的 **collected / passed / skipped / TOTAL 句数缺行数 / 覆盖率**逐字相同，只有秒数在漂。

- **采集口径**：`uv run pytest --collect-only -q | grep -c '::'` → **5834**。
  与 B' 那两通的 5582 差 **+252**，而 252 **正好等于本步替身级新用例的枚数**
  （**这两句到第五通都不再成立**：collected 变 5838、枚数变 **256**，
  那句「正好等于」是四通那一格的读数，别拿它顶终版，见 8.5 节第 8 条）
  （第 1 节那张 def/case 两列表的右列合计）——于是「存量测试文件一条用例没多」是被减出来的，
  不是被断言的。
- **运行口径**：`make test-cov` → **5833 passed / 1 failed / 23 skipped / 257 warnings / 127.92s**。
  复跑第二通（`uv run pytest -q --cov=src/kb -rw -rs`）计数与覆盖率**逐字复现**，
  warnings 同为 **257**，秒数 **152.52s**。**两通差 24.6s 不是回归**，同 A'-3e 那条口径：秒数现量。
- **交付前又跑了两通**（第三通 `-rw -rs` 138.13s；第四通在四处 `src/` docstring 改口与
  `make lint` / `make type` 之后，151.81s），连同上面那两通共**四通**，
  **`5833 passed / 1 failed / 23 skipped / `TOTAL 15128 句缺 331` / 98%` 四通逐字相同**，
  而 warnings 是 **257 / 257 / 268 / 268**、同句 `ResourceWarning` **192 / 192 / 203 / 203**，
  秒数 127.92 / 152.52 / 138.13 / 151.81。
  **形状比「不复现」三个字更准**：四个数分成**两对**，而第三通之前那一族改动只有 `.md` 文档
  （第三通与第四通之间动了四处 `src/` docstring，两处都没换数）——
  所以它是**随通次漂、不随改动漂**：改动解释不了 257→268，那只能是 GC 时机。
  这比第 3 节原先那句「两通同为 257」强，见下面 warnings 那格已按四通改口。
- 唯一那一发 failed 仍是 `tests/test_env_example.py::test_the_committed_template_matches_the_generator`
  ——**等的是用户跑 `make env-example`**（`.env.example` 只由它生成、对我禁写），不是待修的代码。
  形状与 B' 那格逐字同（同一发、同两枚字段），所以它与名册无关这一点是**读出来的**，
  判据即那条用例自己的 diff 输出。
- **与 B' 基线的账**（B' 那通：5581 passed / 1 failed / 22 skipped / 97 warnings、
  `TOTAL 14647 句缺 326 / 98%`）：passed **+252**、failed **0**、skip **+1**、
  句数 **+481** 而缺行 **+5**、覆盖率仍是 **98%**。**三数一起换**，只换 passed 是本轮点名过的旧病。
  **这一格按四通记，第五通改成 passed +256 / 句数 +493（缺行仍 +5）**，两套数各归各通、不互相顶替。
- **skip 分解**：+1 来自 `tests/test_roster_mysql.py` 的**模块级** skip（无 `RUN_INTEGRATION` 时整文件跳过）。
  `-rs` 明细 **22 行 / 23 枚**（`tests/server_gate.py` 那一行自带 `[2]`，所以行数不是枚数），
  判据 `uv run pytest -q --cov=src/kb -rs 2>&1 | grep -c '^SKIPPED'` → **22**。
  **模块级 skip 不进 collected**：5834 = 5833 + 1，而 skip 报 23——别拿「collected − passed」推 skip 枚数
  （B' 那格立过这条，本步第二次撞上）。
- **覆盖率**：`src/kb` **98%**，`TOTAL 15128 句缺 331`（`--cov-report=term-missing`）。
  缺行 +5 **不读成退步**：句表随 `src/` 变大而整体错位（B' 那格已经量过 coverage 会伪造出一笔回归），
  可比的只有「缺行数 + 它落在哪」，而逐文件的落点本步**没有现量**（那一通跑在文档闭环之前，
  表在 `make test-cov` 的 stdout 里、未归档）——**这是一笔在册的量具缺口，不是结论**。
- **warnings 这格本步换了口径，且它比数字重要**：
  - `uv run pytest -q --no-cov -rw` → **65 warnings**，与 B' 同命令的 65 **逐字相同**。
    分组明细（判据 `... -rw 2>&1 | grep -E '^tests/.*: [0-9]+ warnings'`）：
    六个既有文件 30 + 23 + 4 + 2 + 2 + 2 = 63，另 2 枚未归到测试文件名下。
  - `uv run pytest -q --cov=src/kb -rw` → **257 warnings**，而 B' 同命令是 **97**。
  - 差额定位：本通里 **192 枚是同一句话**
    （`ResourceWarning: unclosed database in <sqlite3.Connection ...>`，判据
    `... -rw 2>&1 | grep -c 'ResourceWarning: unclosed database'` → 192），
    **交付前第三、四通同一判据 → 203 / 203**（前两通 192 / 192），而四通的 passed / failed /
    skipped / 覆盖率逐字相同——所以这一族不只「不相加」，它**在同一棵树上分对复现、整体不复现**；
    第四通之前动了四处 `src/` docstring 而数没动，**换数的那一步没有任何被测改动可归因**。
    逐文件现量（每通只跑一个文件，同一文件两种命令各一次）：

    | 文件 | `--no-cov` | `--cov=src/kb` |
    |---|---|---|
    | `tests/test_roster_users.py` | 0 | 79 |
    | `tests/test_roster_departments.py` | 0 | 38 |
    | `tests/test_roster_memberships.py` | 0 | 34 |
    | `tests/test_api_roster.py` | 0 | 0 |
    | `tests/test_api_acl.py`（既有对照） | 2 | 2 |

    机制点名：`tests/roster_support.py:make_factory` 把 `Engine` 吞在工厂里
    （`create_engine(f"sqlite:///{tmp_path}/{name}.db")` + `create_all`，**从不 `dispose`**），
    而同一份 support 的 `seed_world` docstring 自己写着「测试结束要 dispose，否则文件库的连接留活句柄」
    ——那是 `tests/test_api_roster.py` 走的另一条路，它 0 枚。
    **逐文件分跑三发相加 151、四发合跑 171、全库 192**，这个「不相加」本身就是它是 GC 时机
    而非确定事件的读数。**表里那一列是单文件跑出来的**，全库那一通同一判据按文件分是
    **84 / 39 / 35**（`sed -n '/warnings summary/,/short test summary/p' | grep -oE '^tests/[a-z_]+\.py' | sort | uniq -c`）
    ——**别拿 84 去对 79 读成回归**，同一次改动、两种范围、两个数。
  - 因此从此**引用 warnings 数必须带三件事**：命令、带不带 `--cov`、以及**跑的范围**
    （单文件还是全库）。B' 那条「必须带命令」在此收窄两次：带命令仍不够，`--cov` 换一个数量级，
    而同命令换范围又换一个数——它是**量级**不是**台账数**，任何「warnings 从 N 涨到 M」的
    句子在本仓都不构成回归证据。
  - **在册不修**：把 `make_factory` 改成同时交出 `Engine` 或挂 finalizer 属测试面独立一格，
    它会改 `tests/`、与本步「基线已取」冲突。登记在此，别读成「已缓解」。

- **第五通（2026-12-16 交付前复核之后重取，这一通才是本步的交付基线）**：
  `make test-cov` → **5837 passed / 1 failed / 23 skipped / 98%（TOTAL 15140 句缺 331）/
  272 warnings / 172.21s**；`uv run pytest --collect-only -q` → **5838 collected**
  （`passed + failed = collected` 逐字对上，23 枚 skip 是模块级、不进 collected，同规矩 24 那条）。
  唯一发红仍是 `tests/test_env_example.py::test_the_committed_template_matches_the_generator`
  ——**等的是用户跑 `make env-example`，不是待修的代码**。
  **与四通那组的账**（四通 5833 / 1 / 23 / 98%，15128 句缺 331）：
  **passed +4 = 第 8.1 节那三处修正带来的 4 发新用例**（替身级 252 → 256 同一批），
  **语句 +12 而缺行一字未动**——新增的判定分支全被新用例覆盖到，所以覆盖率仍是 98%；
  skip 仍 23。**因此这一通不是「同一棵树复现」而是新基线**：它与四通的差异有可归因的 `src/` 改动，
  别拿它去对四通读成「数变了」。
  **warnings 按新口径带三件事**：命令 `make test-cov`、带 `--cov`、范围全库 ⇒ **272 枚**，
  同判据（`grep -c 'unclosed database in'` 跑在整通输出上）⇒ `ResourceWarning` **208 枚**；
  四通那组是 257 / 257 / 268 / 268 与 192 / 192 / 203 / 203。**它继续随通次漂、不随改动漂**——
  本通改动确实动了被测代码，但 272 落在 268 之上而不是某个整数倍上，机制同第 3 节那格 GC 时机。
  **一条口径偏离要写白**：这一通跑在**主工作树**而不是另开的独占树。规矩 24 那句的机制是
  「测量期间被测文件不变，否则 coverage 的行表会错位」，本通满足的是机制（那 172 秒里我没有发起
  任何写文件的调用，`--collect-only` 也在其后）而非形式。**登记为形式偏离**：如果下一轮要把
  「独占工作树」当硬门，判据应该是「测量窗口内 `git status --short` 不变」，不是「有没有第二个目录」。

- **第六通（lint 整改之后、落在最终交付树上的那一通，本步真正的交付基线）**：
  `make test-cov` → **5837 passed / 1 failed / 23 skipped / 272 warnings / 169.23s**；
  覆盖率两格是从同一份 `.coverage` 里另读一次（`uv run coverage report` →
  **TOTAL 15140 句缺 331 = 98%**），不是重跑测试——**判据命令不同而读数来源相同**，
  写白以免被下一位读成又一天量到的数。
  `uv run pytest --collect-only -q` → **5838 collected**（`passed + failed = collected` 再对一次）。
  **与第五通逐项相同而树不同**：差异全在 `src/kb/services/roster/memberships.py` 与
  `tests/test_roster_memberships.py` 的 docstring 换行与 `with` 排版（合计 +4 行，见第 7 节那格），而**五项计数、覆盖率、
  warnings、collected 一字不变，只有秒数 172.21 → 169.23**。
  这是规矩 24 那条机制的又一次兑现：**coverage 按 AST 起始行记语句，docstring 内部换行不改语句集合**，
  所以「改了 `src/` 而基线不变」在换行级改动上是**预期**而不是「测不出」；
  它同时给「秒数不是常数」添一发（同一棵树的相邻两通差 2.98s，比 B' 那三通的 74s 差小一个量级，
  **但两者是同一条读数的大小版本**）。唯一发红仍是 `test_env_example` 那一发模板对拍。

- **第七通（2026-12-17，用户跑完 `make env-example` 之后重取）**：
  `uv run pytest tests/test_env_example.py -q --no-cov` → **43 passed**，随后
  `make test-cov` → **5838 passed / 0 failed / 23 skipped / 272 warnings / 145.86s**，
  覆盖率两格按同一判据从同一份 `.coverage` 读（`make test-cov` 自己的 `TOTAL` 行 →
  **15140 句缺 331 = 98%**）；`uv run pytest --collect-only -q` 未重跑，仍是 5838。
  **passed +1 与 failed −1 是同一发从红转绿**，不是新用例——判据两条：
  `git diff HEAD --stat -- src/ tests/` → **空**（第六通与第七通之间 `src/` 与 `tests/` 一字未动，
  工作树只多了用户重生成的 `.env.example`），以及 collect 数不变（5838 → 5838）。
  **于是第五、六两通那句「等的是用户跑 `make env-example`」到此兑现**，而那两通的
  `5837 / 1 / 23` 按追加式保留——覆掉就等于用 12-17 的读数重写 12-16 的测量。
  **一处读数不完整要写白**：本通 warnings 只取到 pytest 摘要那一行（**272**，与五、六两通同数），
  没有按同判据再数 `unclosed database` 那一族——那需要整通输出，而我把 stdout 过了一遍 `tail`
  所以文件里只剩末尾 30 行。**别把 272/272/272 三连读成它收敛了**：规矩 24 那条口径说的是
  「随通次漂」，三通同数与四通那组 257 / 257 / 268 / 268 的成对复现是同一件事的两个样本，
  而本步没有为它添判据（要证的不是它稳，是「拿它当回归信号」这件事不成立）。
  **口径偏离同第五、六通**：这一通也跑在主工作树；满足的是「测量窗口内零编辑」（那 146 秒里
  唯一的写动作是 pytest 自己写 `.coverage`——`make test-cov` 展开是
  `uv run pytest --cov=src/kb --cov-report=term-missing -q`，不产 html 也不碰被跟踪文件），
  `git status --short` 在窗口内不变。

### 4. 变异复验读数（八发，锚点逐字抄在这里，因为脚本住在 `/tmp` 不随提交活下来）

判据同 B' 那一格：一次只改一处、`cp` 备份 + 当场还原、锚点命中数先断言 `== 1` 再改。

| 变异（改的通路） | 读数 | 红名单与红话 |
|---|---|---|
| M1 `services/roster/departments.py` 加一行 `from kb.workers.dispatch import dispatch_acl_change` | 1 failed | `tests/test_roster_departments.py::test_the_module_never_touches_the_job_layer`，逐字 `AssertionError: assert not ({'JobKind', 'dispatch_acl_change', 'enqueue'} & {...})` |
| M2 `services/roster/memberships.py` 同一行 import | 1 failed | 同名用例，禁用集显示的是**五枚**：`{'ClaimedJob', 'JobKind', 'dispatch_acl_change', 'enqueue', 'settle'}` |
| M3 `services/roster/users.py` 加 `from kb.services.acl.grants import add_grant` | 1 failed | 同名用例，禁用集 `{'JobKind', 'add_grant', 'dispatch_acl_change', 'enqueue', 'revoke_grant'}` |
| M4 `api/roster.py` 在 `create_a_department` 的 `return` 前塞一处 `session.commit()` | 1 failed / 22 deselected | 只有 `test_the_http_commit_sites_are_exactly_the_two_adjudicated_ones`，逐字 `AssertionError: api/roster.py 提交了 1 次，配额是 0` |
| M5 `memberships.py` 把 `if missing:` 改成 `if False and missing:`（摘掉第 8 节口径六那道回读判定） | 1 failed / 112 passed | 只有 `test_a_cross_tenant_row_turns_the_replacement_into_a_conflict`，红话 `Failed: DID NOT RAISE ConflictError` |
| M6 `memberships.py:_rows` 摘掉 `Department.tenant_id == tenant_id` 那一条谓词 | 1 failed / 112 passed | 只有 `test_the_read_skips_an_edge_pointing_at_another_tenants_department`，红话 `assert [2, 4] == [2]`、`Left contains one more item: 4` |
| M7 `_edge_row_present` 函数体改成 `return True` | **0 failed / 113 passed（等价变异）** | 无红名单——见下面那条自证 |
| M8 `_edge_row_present` 函数体改成 `return False`（反方向） | 4 failed / 46 passed | `test_added_and_removed_are_differences_of_two_reads`、`test_a_kept_edge_is_the_same_row_after_a_replacement`、`test_a_cross_tenant_row_turns_the_replacement_into_a_conflict`、`test_the_read_skips_an_edge_pointing_at_another_tenants_department` |

**M7 是一发等价变异，而它的读数是「那一枚函数体在替身级零行为覆盖」，不是「用例没用」。**
机制：那发用例用 `monkeypatch.setattr(memberships_module, "_edge_row_present", …)` 换掉整个名字，
所以钉住的是**分支**（回读说「没有」时原样上抛 `IntegrityError`）而不是**函数体的 SQL**。
函数体被换成常数 `True` 时全绿的原因也要说清：那一发造不出「非唯一键违例」的现场
（`tests/roster_support.py` 的引擎没开 `foreign_keys` pragma，见用例 docstring），
于是唯一键那一条真的撞、回读真的答「在」、行为与正确实现同形。
**反方向 M8 有四发红**，所以「函数体只在一个方向上有覆盖」——
`return False` 把正常碰撞那一支全弄坏了。**这条登记为在册量具缺口**：
真库上「插一条判活过的部门却违反外键 ⇒ 原样上抛换 500」那一档属
`tests/test_roster_mysql.py`，本步未量（同第 6 节未量清单）。

**M5~M8 四发是交付前复核（第 8 节）那三处行为修正的验收，与 M1~M4 不是同一波**：
M1~M3 钉「名册不派发」，M4 钉「零提交点」，M5~M8 钉「边写侧的三种静默坏法」。
**M1~M3 三发红话逐字不同，那个不同就是「三枚禁用集不一样」的可核对形式**——
口径写在 `rules/acl.md`，此前只有散文，今天有了三份可以对拍的字符串。
**M4 顺带兑现 `rules/http-entry.md` 那句「不必登记就已经是配额 0」**：`_COMMIT_QUOTA.get(relative, 0)`
的默认值就是那条闸的牙齿，`api/roster.py` 与 `services/roster/` 全在
`_SRC_ROOT.rglob("*.py")` 的射程内（含服务层，不只是 `api/`）。

**一处量具自造的噪声（本轮第七次）**：文本 grep `\.commit()` 在名册源码里命中 **2 处**，
而 AST 那把报 **0**——两处逐条读全是 docstring 散文（`services/roster/__init__.py` 那句
「本包任何一处写 `session.commit()` 当场红」、`users.py` 那句解释配额表的）。
`tests/test_app.py::_commit_calls` 的 docstring 早就为这件事立过规矩（「按子串计数会把解释本身数成违规」，
并举了两例），本步是它在名册侧的**第三次兑现**。
**所以「零提交点」这句的判据只能是 AST，不能是 grep**——写 grep 版判据的文档句子自己就是它要排除的形状。

### 5. 已实测

- **本格的号在交付前复核后重取过**：`grep -c` 那一批与 `wc -l` 那一批见第 1 节与第 8 节，
  运行类的三条（lint / type / 用例）在下面这段第一行，替身级从 **252 passed / 16.95s** 换成
  **256 passed / 19.59s**——差额 4 枚是第 8 节那三处修正的用例，秒数是同一次现量、别当常数。
  **收尾又跑了一次同一批四文件：256 passed / 21.31s**——发数逐字相同、秒数再换一发，
  这是规矩 24 那句「秒数永远不是常数」在本步替身级合跑上的第三次读数（16.95 / 19.59 / 21.31）。
- `make lint`、`make type`、替身级四文件合跑 **256 passed / 19.59s**、真库 **9 passed / 4.62s**、
  双流复跑 **6 passed / 3.74s**、门禁窄通（`test_api_docs.py` **14 passed** +
  `test_job_chain_closed.py` **12 passed**）。
  **三档真库读数在复核后全部重取**（判据同第 1 节：`sh` 脚本从 `docker inspect kb-mysql` 的
  `Config.Env` 取口令、只印长度，库 `kb_p7r3`）：名册 **9 passed / 4.62s**（初稿 4.35s）、
  登录 **8 passed / 1.92s**、双流 **6 passed / 3.74s**（初稿 3.38s）。
  **重取不是装饰**：第 8 节改了 `memberships.py` 的写侧行为、`sessions.py` 收掉了两份手抄谓词，
  这两处都在真库档的射程内（R8 与登录撤销那几发），替身级绿推不出方言侧绿（规矩 13 / 24）。
  独占工作树四通带 `--cov`（127.92 / 152.52 / 138.13 / 151.81s，后两通跑在 `src/` 与 `tests/`
  落定之后的文档面改动中间，第四通另在四处 docstring 改口与 lint/type 之后）：
  **collected 5834 / 5833 passed / 1 failed / 23 skipped / 98%（15128 句缺 331）四通逐字相同**，
  warnings **257 / 257 / 268 / 268**——逐条对账与 warnings 判据在第 3 节。
  `make lint`（`ruff check src tests`，All checks passed）与 `make type`（`mypy src`，
  193 个源文件 no issues）在四处 `src/` docstring 改口之后复跑仍绿，交付前又各跑一遍仍绿。
- **本格初稿在这里还有一条：「`core/errors.py` 那句 warnings 口径补注落在第四通之后，
  同属只改 docstring 的一类，按 AST 起始行机制不重取基线」——复核时整条否证**：
  `git status --short src/kb/core/errors.py` → **空**，本步从未碰过那份文件，
  那句补注从未存在，所以连「它落在第几通之后」这个问法都是空的。
  **这是本步第一条被自己抓到「写了从没做过的事」的记录**（与 A'-3f 那句初稿被模拟否证同族，
  但更坏一档：那一次是读反了行为，这一次是**登记了一处不存在的改动**）——
  它活得下去是因为那句话不需要判据就能读起来通顺，而「不重取基线」恰好是个不会被追问的决定。
  处置不是删掉：留着它和它的判据，才能说明为什么「`src/` 改过几处」这种句子必须逐条点名。
- **八发变异全部还原后** `git status --short src/kb/services/roster/ src/kb/api/roster.py`
  只剩在册的新文件（判据同前），复跑八发用例所在的四份文件 →
  `uv run pytest tests/test_roster_departments.py tests/test_roster_users.py tests/test_roster_memberships.py tests/test_app.py -q --no-cov`
  → **216 passed / 13.14s**。
  **这一格初稿写的是「两份文件 / 122 passed」，跑之前先写下的那个数当场被自己的命令否证**
  （真跑只有一发 73 passed，因为漏了 M1 / M3 所在的另外两份）——
  **先写数后跑是本步在册量具债的第六种形态**：错不在数字大小，在于它读起来和读数没有区别。
  （**M7 是等价变异，它那一发本来就不会红**，所以「复跑全绿」不等于八发都被验过——
  被验的是 M5 / M6 / M8 三发的红→绿可逆，M7 的结论是「测不到」本身，见第 4 节。）
- **规矩 25 三形状复扫本格**（判据两条，跑在 `git diff HEAD` 的新增行上，不看整份文件）：
  `git diff HEAD -- docs CLAUDE.md README.md .claude src/kb tests | grep -E "^\+" | grep -oE '\.py:[0-9]+|\.md:[0-9]+'`
  → **零命中**；同管道跑裸号 `':[0-9]{2,}'`，复核重取一次、收尾再重取一次，出 **四类**
  `:8000`×27 / 端口 8010 那一族 ×**13** / `:9001`×3 / `:00`×8
  （另有 `:02` / `:04` / `:05` 各 3，是 f-string 格式位），
  逐条读全是 **curl 端口、RustFS 控制台端口、`+00:00` 时区串**，没有一枚是坐标。
  **那个 13 是「收尾最后一次」的读数，不是终值**：它一路是 7 → 12 → 13 → 14 → 13，
  升降全都由本步自己抄判据命令与归因句决定——**上一格写 14 时本格自带 3 枚，改成不带冒号的写法后是 2 枚**。
  这是本轮最直白的一发「判据量到自己」：**改写这段散文本身就是重新测量**，
  所以它是这条自污染管道的自刻度而非台账数。按文件拆的判据是
  `for f in <那六份>; do git diff HEAD -- $f | grep -E "^\+" | grep -oc ':8010'; done`，
  收尾现量：**本台账 10 / `CLAUDE.md` 2 / `docs/progress.md` 1，其余四份 0**。
  **初稿那句「五枚新命中全在 `CLAUDE.md` 与 `rules/acl.md`」因此是两处坏**：枚数错，归因也错——
  它把「我抄了改口句的另外两份文件」当成了命中来源，而那两份今天一枚没有。
  这是规矩 25「计数要带判据」的一个新切面：**不带按文件拆的判据，归因句比计数句更容易假**，
  因为计数错了读者会重跑，归因错了读者只会照抄。
  **第四类噪声的数量随「我又抄了几条判据命令」走**，它是这条自污染判据自身的刻度，不是产品的读数。
  **另登记第五类噪声，且它不在上面那条判据的射程内**：`git show HEAD:docs/api.md | grep -oE '"[a-z_]+":[0-9]{2,}'` →
  **7 枚**（`"session_id":12` / `"message_id":33` / `"tokens_input":1203` / `"latency_ms":2210` /
  `"acl_version":8392241120` 一类 JSON 示例键值）。**HEAD 上就已有**，不是本步添的；
  它逃过了上面那条管道只因那条吃 `git diff HEAD` 的新增行。**教训是判据的输入集与噪声集不重合**：
  「按新增行扫」挡住了自污染也挡住了存量假阳性，于是**下一位按整份文件扫时会多出一批他以为不存在的形状**。
  **`:8010` 那七处是复核时新增的第四类噪声，而它的成因值得单独登记**：本步为兑现 A'-3g 那笔端口债
  写下改口句，而那些句子要把判据命令本身抄进正文（`grep -c 'localhost:8010' docs/api.md`、
  `git show HEAD:docs/api.md | grep -c 'localhost:8010'`），于是**复扫抓到了它自己要说明的那个端口**——
  这是规矩 25 那条「复扫用的散文自己不许举一个被排除的形状」在**裸号族**上的第一次现量
  （此前只在 `.py:NN` 与 vendor 坐标两族登记过同族自污染）。
  **不处置**：把改口句里的命令改写掉等于丢掉可核对性（规矩 25 要求计数自带判据），
  所以按族登记，每次复扫会稳定多出这几枚。
  本格初稿把这里写成「只出三类」，那是在 `docs/api.md` 那格端口债兑现**之前**的读数——
  **同一棵树、同一条判据、两个数，差的那一类是本步自己添的**（第 7 节那条端口债格）。
  **另一处前提变更**：初稿那句「新建的未跟踪文件不在 `git diff` 射程内」到复核时**前提已不成立**——
  那十一份文件已全部 `git add`（状态 `A` / `AM`），`git diff HEAD` 覆盖它们，
  下面那条 `cat` 判据因此从「补盲区」降级为「冗余对照」；保留它的理由改成「它不问暂存状态」，
  **而这条降级本身就是规矩 25 要求写判据的代价与收益**：判据写死成命令后，前提变了会被读出来，
  不写判据的那类句子（「新建文件扫不到」）会一路假到有人重新发明过滤法。
  `cat src/kb/api/roster.py src/kb/services/roster/*.py tests/roster_support.py tests/test_roster_*.py | grep -oE '\.py:[0-9]+|\.md:[0-9]+|:[0-9]{2,}' | sort | uniq -c`
  → 前两形状**零命中**，裸号出 `:00`×4 / `:02` / `:04` / `:05` 各 1，全是时间戳与 f-string 格式位。
  **这条判据的文件集与第 7 节那句「十一份新文件」差一份**——它漏了 `tests/test_api_roster.py`
  （glob 是 `test_roster_*`，那份是 `test_api_roster`）；补上它重跑，读数**逐字相同**，
  所以这个漏项没改变结论，但**它改变「这条命令能否被复现」那件事**：按字面抄它会扫到九个文件而非十一个。
  **这是本条判据的第四次同族读数**：裸号那把永远会把端口与时间戳抓进来，所以命中数不是结论、
  逐条读才是（同 `CLAUDE.md` 规矩 25 那句「第三种形状还会把端口误抓」）。

### 6. 未验 / 在册（别读成已做）

- **冷启动是死锁的，而且锁有两道**：写名册要 `kb_admin` / `super_admin`（`guards._ADMIN_ROLES`），
  而**把任何人升成这两档本身只认 `super_admin`**（`require_role_admin` 的放行集）——所以
  **即便 D' 之前有人手工 INSERT 一行 `kb_admin`，死锁原封不动**（他能建号却改不了角色）。
  这条直接是步 D' 的验收项：bootstrap 落的**第一行必须是 `super_admin`**。
  判据两条：`ls src/kb/processes/` 只有 `__init__.py` 与 `worker.py`；
  `grep -rn bootstrap src/` → **6 处命中全部在注释与 docstring**，其中**只有 3 处明写「步 D'」**
  （判据 `grep -rn bootstrap src/ | grep -c "D'"` → 3）——**本条初稿写的是「且句句写作『步 D'』」，
  复跑判据时被自己否证**（`core/credentials.py` 那句只说「由名册管理员或 bootstrap 设定」）。
  **（2026-12-17 步 D' 交付后复跑这两条判据，两条同时失效，而且坏的方式不一样）**：
  `grep -rn bootstrap src/` → **21 处 / 12 个文件**（判据同上加 `| wc -l` 与 `| cut -d: -f1 | sort -u | wc -l`），
  `grep -c "D'"` → **6**。**交付态复跑是 22 处 / 12 个文件**（同一条判据；`CLAUDE.md` 现状段那个格
  写的就是 22），差额 1 来自这一次测量**之后**才落的 `api/roster.py` 那条改口——它为了说明
  「seed.py 不读 `checked_role`」而写出了 `src/kb/processes/bootstrap.py` 这个路径，
  于是报告计数的那句话进了被数的集合。文件数没变，只有处数变，
  所以这是「量具的射程随散文增长」而不是「通路变多」，与 CLAUDE.md 规矩 12 那句
  「23 个文件 → 复核重跑是 25 个」同族：判据不变而集合随改写增长，**因此这两个数都得留着**，
  留 22 会抹掉「21 是在文档闭环中途量到的」这一层，只留 21 会让人以为交付后又多写了一个入口。
  计数的变化是预期的（本步新建的 `processes/bootstrap.py` 自己占 6 处），
  **但「全部在注释与 docstring」这一半是被结构推翻而不是被数量推翻的**：`bootstrap.py` 里那一枚
  `prog="python -m kb.processes.bootstrap"` 是 `ArgumentParser` 的**实参**，是代码不是散文——
  所以那句判据即便数量对上也不再能证明「CLI 不存在」。第一条判据 `ls src/kb/processes/`
  另有两代坏法（第 2 节甲那一格详述）：目录含 `__pycache__` 使原句**从写下那天就不可复现**，
  要限定 `ls src/kb/processes/*.py`；而 D' 之后连限定的那条也翻红了（多出 `bootstrap.py`）。
  **这条「死锁」的结论本身到 D' 才解开**：解它的不是 CLI 存在，而是 CLI 落的**那一行的角色值**——
  对照格（手工 INSERT 一枚 `kb_admin` 仍过不了 `require_role_admin`）在真库第 5 格拿到，见本格第 5 节。
- **部门只有建与读，没有改写通路**（复核新登记，见第 8.5 节第 7 条）：`api/roster.py` 七枚路由里
  没有 `PUT /v1/departments/{department_id}`，服务层也没有 `update_department`，于是
  **建错的部门今天既改不了名也挪不了父、调不了 `sort_order`**——那三列只在 `create_department`
  那一刻写一次。它与「没有删除通路」是两格而不是一格：删除缺的是墓碑通路，改写缺的是整枚端点，
  而**改写在界面上比删除更早咬人**（组织调整是日常操作，删部门不是）。属 D' 之后的名册补全，在册。
- **没有删除通路**：既无 `DELETE /v1/users/{user_id}` 也无部门删除，于是
  `username_reserved_by_deleted_user` 那枚 409 从 HTTP 面**不可达**（只有直调 `create_user` 撞墓碑名字
  才产得出），`user.deleted_at` 仍零写者。连带在册：墓碑行永久占着名字，而 `GET /v1/users` 不列它，
  调用方看不出「这个名字被谁占了」。
- **名册零审计承接，而且比「没有审计表」更薄一层**：操作人只来自 `ActorDep`，请求体里不开
  `operator_id`；`audit_log.target_type` 冻结为 `"session"`、`user` 表没有 `created_by`（补它要一枚迁移），
  所以**「谁设的角色」今天在库里没有地方落**。**复核另量到日志那一半也没有**：
  `grep -rn logger src/kb/services/roster/` → **0**（判据写在 `services/roster/users.py` 口径七），
  所以完整说法是「**库里与日志里都查不到**」，而不是「只剩日志」。
  这一格与 B' 那次「成功登录写审计」不同形——那一张表今天接得住会话事件，接不住名册变更；
  补它的通路是放开 `target_type` 再加一枚迁移，属 D' 之后另裁。
- **乙：`kb_admin` 能把唯一的 `super_admin` 停权**——本步**登记不修**（用户裁定走 D'）。
  形状、恢复成本（只能手工写库）与为什么不属本步的三条理由在第 8.3 节；
  **它在「冷启动锁有两道」那条旁边不是巧合**：同一张纸上缺的是同一个东西——
  一个能安全落下第一行、并知道「最后一个超管」是谁的入口。
- **M-2：部门深度无上界**（`create_department` 不数祖先链）——同样登记不修，同在第 8.3 节。
  今天不出事的理由是闭包写入在服务层且没有递归 SQL，深度只影响行数；
  它与 8.2 那枚 `MEMBERSHIP_MAX` 是**同一族**（调用方可控成本没上界），
  **本步只补了归属那一枚**，所以这一格是「裁定后的部分兑现」，别读成「M 族已清」。
- **`department_membership.is_primary` 既不读也不写**（Core `insert()` 走列默认 `False`）。
  候选处置是 DROP，先例是 `department.is_partial`——留一列恒 False 读起来像「还有主归属这回事」。
- **同父同名并发**：R4 只证「两行能并存且零报错」，**没量服务层守卫在真并发下的形状**——
  别读成「竞态已排除」（同第四/五轮对死锁那族的裁决口径）。今天唯一兜底是那条重放回 `already` 的分支。
- **名册 × 授权的并发交错未量**：`update_user` 改 `user.role` 与 `add_grant` 读 `user.role`
  抢的是同一列，而名册侧不取 `FOR UPDATE`（只有 `resolve_user` 取锚点）。只写判据。
- **CSRF 不覆盖名册四枚写端点**：`session` 档的 CSRF 判据只住在登出那一发（判据
  `grep -rn "_require_csrf" src/` → **3 处命中**，逐条读是 def 一处、调用一处、第三处是
  `api/auth.py` 模块 docstring 点名自己）。这不是 B' 口径变了，是那句「防线只覆盖登出那一族」
  在 C' 之后**覆盖面变宽**：新增写端点每多一枚，那一族的暴露面就同步大一格。要收口得先裁
  「哪些端点算改状态」，属独立一格。
- **三枚读端刻意不设角色闸**（判据 = 租户边界）。代价按分量排已经写进 `docs/api.md`：
  `GET /v1/users` 交出的是「公司里有谁、叫什么、担任什么角色」——PII 与角色分布两份情报；
  `GET /v1/users/{user_id}/departments` 交出的是一张个人画像。**这一句必须住在对外契约里而不是
  代码注释里**：它是可以被收紧的一格，而现在被读成产品意图。
- **`uq_membership_user_department` 的租户缺口仍登记不修**（R9 给了它读数与「今天为什么不出事」），
  兑现方是「真按外部 id 复用行的那一格」（通讯录导入已随三家 IM 作废，所以它现在只是历史条件句）。
- **`Tenant` / `KnowledgeBase` 仍零构造点**——冷启动缺口的另一半没被 C' 填（判据带过滤器：
  `grep -rn "\b\(Tenant\|KnowledgeBase\)(" src/ --include='*.py' | grep -v "class "` → **0**；
  不过滤时那 2 处命中就是它们自己的类声明——**又一个「计数必须带过滤器」的形态**）。
- **`tests/roster_support.py:make_factory` 不 `dispose` 引擎，是上面那 **192 / 203** 枚
  `ResourceWarning` 的产地**（四通两个数，分对复现；逐文件读数与机制在第 3 节）。
  修法两条都改 `tests/`：让 `make_factory` 连同 `Engine` 一起交出，
  或在 support 里挂 finalizer。**本步不修**——基线跑到第五通为止，改测试面要再重取；
  **第五通就是为三处写侧修正重取的，没顺路把这条捎上**：它动的是 `tests/roster_support.py`，
  而 `grep -rln roster_support tests/` → 恰好四份替身级档（`test_roster_departments` /
  `test_roster_users` / `test_roster_memberships` / `test_api_roster`），
  **`test_roster_mysql.py` 不 import 它**（真库档自己走 `MYSQL_*` 那套引擎构造）——
  所以这一改的代价不在真库复跑，在**替身级基线要再取一通**，而收尾那一通的预算只够一次；
  **本格初稿把它写成「被三档真库档共用的量具」，是这条 grep 之前凭印象写的**（本节第 10 条那族）。
  在册等收口那一格（它与「真依赖串链」同批动 `tests/`，一次改一次量）。
- **2026-12-17 步 F' 复跑上面那条判据：「恰好四份」四天里变成 10 份，而那句自带判据命令。**
  上一格（A'-3b 的复跑）说「带判据不等于有人复跑」，这一格是它的**正面对照**——命令逐字可复现，
  仍然过期，因为交付链上没有人回去跑它。今天的三种形状各自一条命令，**换形状就换数**：
  其一，裸名 `grep -rln roster_support tests/` → **10**；
  其二，真 import `grep -rln "^ *import roster_support" tests/*.py` → **8**
  （多出 D' 的 `test_process_bootstrap` / `test_roster_seed`，与 E' 的 `test_roster_support`
  加 `conftest` 那枚集中 finalizer）；其三，模块自身 `roster_support.py` → 1 处命中。
  分解是 **10 = 8 + 1（自身）+ 1（只在散文里提的那份**：`roster_flow_reads.py` 三处提到，
  其中它自己第 158 行写的那条判据正是「命令抓到写下它的散文」那一族**）**。
  本格那句「`test_roster_mysql.py` 不 import 它」**仍为真**（它不在 8 份里），
  所以那一半不是过期而是被 10 这个数盖住了——**只读合计数会把它误判成也过期**，
  这是「计数债要连分解一起写」的一发：合计数变了，其中一条子断言可以一字未动。
  **`make_factory(` 同批复跑：本格的 4 处命中今天是 13**（判据
  `grep -rn "make_factory(" tests/*.py | wc -l`）。**这笔在册债已由步 E' 兑现**，
  而兑现形状与计划处方不同：计划写「六份调用方各挂 finalizer」，落的是
  `conftest._return_roster_support_engines` 一枚 autouse + `roster_support._OPEN_ENGINES`
  登记表把「谁开的」与「谁收的」拆开（理由与那条误伤判据写在 conftest 的 docstring 里），
  改动面因此**不随调用方数增长**——本格当时算的「代价 = 替身级基线再取一通」也换了形状：
  它不再是独立的一通，而是并进 E' 那通独占基线里。
- **`CLAUDE.md` 那句「五个 skill」本步仍不改，但它现在有两层错**：`git ls-tree --name-only
  HEAD .claude/skills/` → **6 枚**（A'-3g 登记的那枚 `kb-documentation` 已在 HEAD），
  而 `ls .claude/skills` → **7 枚**，多出来的是 `.claude/skills/kb-er-diagram/SKILL.md`——
  它在工作树里一度是 `AM`（已 staged、未提交），**且不属本步**，所以提交按显式路径把它留在 index 外。
  **收尾时它已退回 `??`**：`git add -A` 那一发曾把它与 `.gitignore` 一起误纳，
  靠 `git restore --staged .claude/skills/kb-er-diagram/SKILL.md .gitignore` 摘掉，
  判据 `git status --porcelain | grep -E '^(MM|.M|A.|AM)'` 现量 —— 十一份 `A ` 名册文件在场，
  ` M .gitignore` 不在场，`?? .claude/skills/kb-er-diagram/SKILL.md` 由
  `git ls-files --others --exclude-standard` 现量。**「误纳」在这一格是当场抓到的，不是设计好的**：
  `git add -A` 按路径集合作词，它不认识「本步」这个概念，而 `M` 与 `A` 在 `--short` 里同形；
  所以本步的提交一律用显式路径清单，收尾再拿上面那条 grep 对一遍（`.gitignore` 那条改动
  属本机环境，与名册无关，此前没有任何一格写过它——**这是它第一次被点名**）。
  **不改的理由是前向引用**：若 CLAUDE.md 现在写「七枚」，我这个提交落进 HEAD 时那里只有六枚，
  那句话就成了一条比原错更坏的**期货式引用**（步 AF 立的第三种形状：判据不在 grep 上，
  在「闭环节有没有回去兑现」）。**留待那一格的提交者改，且由 kb-er-diagram 自己的提交带上**。
- **README 与 `rules/**` 零闸覆盖**（同 A'-3g / B' 那条判据）：本步写进那两处的句子只到人工对账。
  本步**有**闸覆盖的面：`tests/test_api_docs.py`（小节 / 字段表 / `_CALLS` / 错误码 AST 对拍，
  含 `_CALLS` 那七发的请求形状）、`tests/test_app.py` 提交点配额表、三枚名册 AST 闸。

### 7. 文档闭环落点

- `.claude/rules/acl.md` **`+214 / −35`**（本格初稿记 `+199 / −35`；差额 15 行是复核追加的那两格——
  「四个组织事件」那一格的**第三代理由**（部门连改写通路都没有，判据在 8.5 节第 7 条）与
  「名册写端不派发」一节的读数补注。判据 `git diff HEAD --numstat -- .claude/rules/acl.md`）：
  新增「名册写端不派发」一节（判定与理由、三枚 AST 闸与
  三份禁用集、抄错方向的两种下场、三档停用与同批撤票、未收口清单）；另有六处**追加式**改口
  （步 A'-3b 那四条现量的复跑读数 1 / 1 / 2 / 0 / 0 / 0、四档触发点那句「第一个兑现方是步 C'」
  被本步自己否证、`dept_admin` 那半句、离职级联那两句名字、pepper 那句「属步 C' 一并判」、
  「零写者」那一族按调用式重扫）。
- `.claude/rules/http-entry.md` **`+114 / −7`**（初稿 `+86 / −7`；差的 28 行全在复核：上界常量搬到
  服务层之后那格的改口、`MEMBERSHIP_MAX` 的 `is` 判据、以及边写侧三处修正里 HTTP 面看得见的两枚码）：
  新增「名册写端一族」一节（跨层那一面：成功码、
  必填 PUT、操作人来源、三枚读端的取舍、两套分页常量、裸数组体与门禁放宽、三枚 409 reason、
  提交点被钉的机制、根集与计数的那条差别、CSRF、冷启动）。
- `docs/api.md` **`+658 / −53`**（1448 → **2053** 行；判据 `git diff HEAD --numstat -- docs/api.md` 加
  `wc -l docs/api.md`。本格初稿记 `+620 / −38`（1448 → 2030），差额的 33 行属复核那一波——
  **但这一格不主张逐格归因**：复核收尾时已把本步全部文件 `git add`，
  `git diff --numstat -- docs/api.md`（工作树 vs 索引）现量**空输出**，
  「初稿到终版之间哪几行是谁加的」在只有一个提交的口径下已经拿不到了，
  与下面「第三次重取」那一格是同件事的两种形态，只是这里连「新增行命中什么」都无从再问）：
  **A'-3g 那笔 `localhost:8010` 端口债在本格顺带兑现**——
  `grep -c 'localhost:8010' docs/api.md` → **0**，`grep -c 'localhost:8000'` → **23**，
  与 `make run` 真绑的那个端口一致（判据 `Makefile` 里 `uvicorn … --port 8000` 那一行）；
  HEAD 那侧是 16 枚（`git show HEAD:docs/api.md | grep -c 'localhost:8010'`），
  比当年登记的 14 多两枚，**差额没逐格查是谁加的**。**结构性那半句一字未改**：
  `grep -c curl tests/test_api_docs.py` 复跑仍是 **0**，所以示例端口至今没有任何闸读它——
  本格只是把假数换成了对数，照抄仍不会被抓到。七个小节 + 文首「此前零写者」改口 + 新增
  「## 身份来源：IDENTITY_SOURCE」全局说明那一段（**18 行「身份：需要」/ 4 行「身份：不需要」**，
  判据 `grep -c '^- 身份：需要' docs/api.md`；真值住在档位表，**改判据而不是改十八行**）+
  `csrf_token` 字段行**本句初稿写反**的改口 + **三处反向主张**（建部门 / PUT 归属 / 文末未交付）
  从「不派发 ⇒ 要等下一次重算才追上」改成「主体集查询期现算，收权本来就是即时的」——
  **这是本步最大的一处对外假话**，因为它把「不排 job」读成「不上效」，而两者的运维动作完全相反。
  复扫判据 `grep -n "要等下一次重算" docs/api.md` → **1** 处命中，**而那一处是被引用后否证的初稿本体**
  （在改口句里以引号出现），不是现役主张——**扫残留的最后一发要逐条读，命中数不等于结论**。
- `.claude/rules/workers.md` `+3 / −2`：`settle.discard_pending` 那句**回读判数**的归因改口——
  原文把「两侧都报 0」解释成「MySQL 报改变数、SQLite 报匹配数」，而本步真库现量否证了它
  （经本仓通路两侧都报**匹配数**，那发 0 落在「谓词根本不匹配」这批上，证不了方言差别）。
  这是 `rules/http-entry.md` 那条同类撤回的下游副本，**同一句假话住在两份文档**，
  改一处不够。
- **那句被撤的归因（「MySQL 报改变数、SQLite 报匹配数」）射程不是四处，是 23 个文件。**
  本格初稿写的是「`src/` 的 docstring 里还有四处」，那已经是第二判据的读数；把整批改完后重取，
  带改口标记的文件是 **9 个 `src/` + 7 个 `tests/` + 4 份 `.claude/rules/` + `CLAUDE.md` +
  `docs/progress.md` + 本台账**。判据（贴在这里，因为脚本住在 `/tmp` 不随提交活下来）：
  逐文件看 `git diff --unified=0 -- <路径>` 的新增行，命中 `FOUND_ROWS`，或同时命中「归因」与
  （「撤」或「否证」）者计入。`README.md` 与 `docs/api.md` **不在**这 23 个里——它们压根没复述过这句。
- **三代判据逐级放宽，每一级都仍有漏网，这是本步量具侧唯一的正产出**：
  1. 按短语 keyed，`grep -rn "MySQL 报改变数"` → **4 处**（就是本格初稿那个数）；
  2. 放宽成「改变 ∧ 匹配 同行共现」→ **9 处**（措辞变体各是一种漏法：`MySQL 报改变数` /
     `报**改变行数**` / `报改变 0 行` / `CursorResult.rowcount 是**改变**行数`）；
  3. 再放宽成**块级**（`匹配` ∨ `rowcount` 起词，±8 行窗口内无改口标记即报）→ 又添两处，
     而这两处的漏法彼此不同：`services/auth/sessions.py` 是「改变」与「匹配」**分在相邻两行**，
     同行判据结构上抓不到；`tests/test_ingest_activation.py` 模块头第 2 条写的是
     「SQLite 的匹配语义在重放时同样是 1」——**整句没有出现「改变」二字**，前两代判据全瞎，
     而它同样在断言方言差。
     **已知的下一级漏法当场登记**：第三代以 `匹配` / `rowcount` 为起点词，所以「只说 MySQL 报改变数、
     既不提匹配也不提 rowcount」的句子仍在射程外。**不做清零承诺**，做的是把判据与它的起点词一起留下。
  **这一处值得单独登记的不是假话本身，是它的分布**：本步改 canonical（规矩 12）时改了
  `CLAUDE.md` 与两份 rules，而**引用方一句都没跟上**，且没有任何闸读 docstring——
  与 A'-3f 那句「按旧名字扫残留，扫不到那些只提旧对象的句子」是同一条盲区的前半：
  那次是「改名扫不到没改名的句子」，这次是「**改 canonical 不会传播到引用它的句子**」。
  反面同批成立：**一个读数（四通）改了却传播得很彻底**，见下面第 ③ 条。
  改法按 A'-3f 那四种处置里的第一种（改名 + 日期注）为主，因为那些句子说的通路还活着、只是理由换了；
  `tests/` 那几处另加一句「用例本身不改判据也不改名」——它们把 `rowcount` 压成 0 证的是
  **代码压根不读那个数**，与哪种口径无关，因此假话在归因里而不在断言里。
- **本步改口过程中自己新写下一句假话，被复读源码当场否证**（与 A'-3f「初稿那句被模拟否证」、
  A'-1「计划自己那句被 `git show` 推翻」同族，是本轮第三发）：`services/documents/removal.py`
  口径五那版写了「守卫成立、值却没变的那一批（重复软删同一篇的并发对手已落过同一个时刻）
  在两根管子上是两个数：裸 `pymysql` 报 0、经本仓通路报 1」。**该批在本列是空集**——
  `_stamp_tombstone` 的 UPDATE 带 `deleted_at IS NULL` 守卫，守卫成立即原值为 NULL，
  写回一个时刻**必然改变值**；守卫不成立则两种口径同报 0。所以那一发不是方言差也不是管子差，
  是「两种口径同数」，而**判据仍只能是回读**：0 把「行不见了」（409）与「墓碑已在」（幂等）
  并成一句，1 又不带返回值。改口后的句子把这段写成了「换一根管子也换不出判据」，
  并明写本步曾写下那句读反了守卫的话——**读源码给出的纠正，不是把数字改成实际值**。
- **顺手抓到一枚坏指针**（与 A'-3e 那六处同族）：`tests/test_agent_ledger.py` 那句引
  `CLAUDE.md「结算不信任 rowcount」`——CLAUDE.md 里没有这个标题，规矩 12 的原句是
  「批量写与结算**不信 rowcount**」，而那个 bullet 名住在 `.claude/rules/indexing.md`。
  已改成两条真指针（规矩 12 + `rules/indexing.md` 的小节名）。它不是行号，所以规矩 25 那三种形状
  的复扫**本来也抓不到**——坏指针的族比行号大。
- `.claude/rules/migrations.md` `+9 / −0`：「0007 之后的库形状」那节末尾把步 B' 留下的条件句
  （「步 C' 若动 `department*` / `user` 的键或列就要重算」）**当场跑掉**，答案是「没触发」：
  名册是零迁移，判据两条——`ls migrations/versions/*.py | tail -1` → `0007_auth_session.py`、
  `git status --short migrations/` → 空；同批 `tests/test_migrations_mysql.py` 六发在 `kb_p7r3`
  复跑 6 passed。**本条初稿写过 `git show --stat` 当判据，当场否证**——那一步尚未提交，
  那条命令在测量当时不成立；同批撤掉另一句错归因（把 `tests/test_roster_mysql.py` 第二通的
  秒数挂到了双流复跑上）。
- `CLAUDE.md` **`+174 / −36`**（初稿那一格是 `+118 / −33`；复核后先到 `+163 / −36`、
  收尾又重取一次到 **`+174 / −36`**（`git diff HEAD --numstat -- CLAUDE.md`，改完再 `git add` 后复量）。
  **最后那一格不给逐行归因**：收尾那波改动同样已进索引，工作树 vs 索引现量空输出，
  能主张的只有「`+163 → +174` 那 11 行出自 `+252 → +256`、23 → 25、规矩 25 那格三处改口」这一组
  **候选**而非清单。差额 56 行出自复核：
  基线换成第五通、规矩 25 那句「现量」改口为「B' 首量、C' 复跑逐字未变」、
  「仍在后面」里那句**部门可改**的现役假话按三条判据改写（8.5 节第 5 条）与它的追加式改口。
  规矩 2 两段（组织那半的写者换人、可被认的人换形状、
  「读写两端都在但互为前置」）、规矩 12 的理由改口（**本格另把「那句旧归因散在 23 个文件」与
  三代扫法的去处写进去**，因为它原先只点名两处、那个数被本步的扫描否证；
  收尾那句又追加一次——「23」旁边现在挂着「复核重跑是 **25**」与那条 `for f in …` 循环的判据）、
  规矩 19 注册期那道闸的理由换格、A'-3g 那句 `localhost:8010` 端口债改口为「已于步 C' 顺带兑现」
  （**结构那半句保留**：示例端口仍没有闸读它）、
  A'-3b 之后那笔两句禁令的退法、A'-3f 那句 pepper「属步 C'」被否证、现状段新增 C' 一格、
  「仍在后面」两处、基线格与 warnings 口径按**五通**改口（写这一格时是四通，第五通落在后头）。
  规矩 24 那半条从「warnings 数要带命令」**收窄成「带三件事」**（命令 / 是否 `--cov` / 跑的范围），
  并把四通那组分对复现的数（257 / 257 / 268 / 268 与 192 / 192 / 203 / 203）写进去，
  第五通再追加 272 / 208 一发——这是本步唯一改到「硬规矩」正文的一格，
  它动的是怎么读一个数，不是任何行为。**规矩 5 一字未动**（本步零新提交点，M4 是它的读数）。
- `README.md` **`+48 / −20`**（初稿 `+37 / −17`；差额 11 行 = 第五通基线格与 warnings 那格的追加 10 行，
  再加收尾那发把 `+252` 换成 `+256` 并补上两条判据的一行。
  判据 `git diff HEAD --numstat -- README.md`，`wc -l README.md` → **672**）：
  边界第二条、三档条、阶段表把「自建名册」与「CLI 冷启动」拆成两格
  （**单元格单物理行**，A'-3e 那笔断行债的先例）、冒烟前置补「端点已落但要求已在册管理员」、
  约束 2 的「判据必须两种形状一起跑」、安全段那条 CSRF 覆盖面。
  基线数那一格从 B'（5581 / 1 / 22，14647 句缺 326）换成 C' **第五通**（5837 / 1 / 23，
  15140 句缺 331、collected 5838），并把四通共同读数（5833 / 1 / 23，15128 句缺 331）作对照留在旁边、
  写明「它是新基线不是漂移，别拿两代数互相顶」；warnings 那条同样换成
  「带三件事」并带上 192 / 192 / 203 / 203 与第五通的 272 / 208。
  **`+252` 那句在复核里被自己的新基线否证**：5837 − 5581 = 256，而 `CLAUDE.md` 与 `README.md`
  两处都还写着 +252（那是四通时代的差），已按两条判据改口并留旧值；
  顺带拿到规矩 24「模块级 skip 不进 collected」的一次正面读数——
  glob 判据 `tests/test_api_roster.py tests/test_roster_*.py` 比点名四份多圈进
  `tests/test_roster_mysql.py`，现量**同为 256**（那一文件整份被模块级 skip 挡在 collected 之外，
  只留 1 行 SKIPPED）。**这一格本身也栽过一次**：我先把「glob 数不是 256」写进 `CLAUDE.md`
  再去跑 glob，跑出 256——**判据写进文档前要先跑它，而不是跑完手工那份就外推 glob**（8.5 节第 2 条第四发）。
- `docs/progress.md` 首表那一行：状态词 `B' 已交付` → `B' / C' 已交付`，并在行尾追加步 C' 的浓缩读数。
  **那一行仍是单一物理行**（判据：从表头扫到空行，统计不以 `|` 开头的行数应为 0；A'-3e 立的断行债口径）。
- **上面那些 numstat 提交前重取过四次，复核收尾再取第五次，`git add` 之后取第六次，
  lint 整改与第六通基线落格之后取第七次（这才是交付时面上的数），
  而重取当场抓到四件事**
  （判据 `git diff HEAD --numstat -- <路径>`；**每一次都在提交前**，第四次是归因铺完之后那一次，
  第五次是第 8 节那三处行为修正之后，第六次是这三格改口与 `+252 → +256` 落定之后——
  **第六次与第五次之间只隔着「把读数写进文档」这一个动作**，它是这条阶梯最短的一格，
  也最短地证明了「交付时的数」必须由最后那一次给出。**每份文件的重取次数不一样，别把它读成一个全局数**：
  `CLAUDE.md` 那条阶梯是七格（`+79 → +101 → +110 → +118 → +163 → +174 → +178`，判据是下面 ② 那条），
  `README.md` 是五格（`+29 → +37 → +47 → +48 → +50`），本台账是七格，
  而 `docs/progress.md` 那一格（`+1 / −1`）**从头到尾逐字未变**——
  因为它的六处内容改动始终住在同一物理行里（首表那一行整行替换，
  这正是 A'-3e 那条断行债口径要的形态））：
  ①**清单本身漏了三份文件**——`rules/workers.md`、`rules/migrations.md`、`tests/test_api_auth.py`
  都在本步改过，中途那一版只列了五组，是重取时按 `git status --short` 逐条比对才发现的
  （**「复取不是装饰」在这一步不是修辞：第一版那份清单少写两行，而漏写的那两行读不出任何矛盾**；
  第三次那一发是同一族，靠的不是再看一眼 diff 而是拿脚本问「每个 changed file 在本节出现过吗」——
  **人重读会顺着已写的清单找漏，脚本才是按集合差说话的量具**）；
  ②`CLAUDE.md` 从 `+79 / −25` → `+101 / −29` → `+110 / −32` → `+118 / −33` → `+163 / −36` →
  **`+174 / −36`** → **`+178 / −36`**（七格。第四格是归因射程那条与端口债改口，第五格是复核：基线换第五通、
  规矩 25 那句现量改口、「仍在后面」里那句部门可改的假话；第六格是收尾那三处 `+252 → +256` /
  `23 → 25` / 规矩 25 第四种合法形状；第七格是第六通那一格与 `README.md` 基线段的同步。
  **注意 −36 到第七格仍一字未动**：
  那 15 行全是追加，没有一处是删改 B' 那一版已有的行——numstat 的删除列不随追加增长，
  这是「只看 added 会低估改动性质」的反面读数）
  ，`README.md` 从 `+29 / −12` → `+37 / −17` → `+47 / −20` → `+48 / −20` →
  **`+50 / −20`**（五格，最后一格同因）——`+29 → +37` 那次差额是基线三通之后又按第三通改了 warnings 那格（以及现状段基线格），
  后一次差额是**第四通量完之后的连锁改口**：`CLAUDE.md` 现状段基线格、步 C' 那段 warnings 读数、
  以及规矩 24 那条「带三件事」；`README.md` 那半是把基线数从 B' 换成 C' 并同步 warnings 口径。
  **中途写下的数不是交付时的数**，这条与 A'-3e 那句「秒数每次现量」同一族；
  ③**一通新读数会沿着引用它的句子扩散**：引来第四通的那件事只是四处 `src/` docstring 改口（数没换），
  而**写下它的读数**要动 `CLAUDE.md` 三处 + `README.md` 两处 + 本台账四处 + `docs/progress.md` 一行。
  这与上面那条「改 canonical 不会传播到引用它的句子」互为反面——
  **canonical 改了不传播，读数改了却传播得很彻底**，因为前者是散文里的旧名词（没有形状可扫），
  后者是同一个数在多处重复出现（可扫、可对账）。
  **第五通把这条扩散又走了一遍，而且暴露了一个更坏的子类：派生数。**
  `+252` 不是任何命令的输出，它是 `5833 − 5581` 的**心算差**，住在 `CLAUDE.md` 与 `README.md` 各一处。
  基线换成 5837 之后那两个被减数都还在原地、**差却悄悄换了值**，而全仓没有任何判据能扫出它——
  `grep -o '\\+252'` 抓得到字符串，却抓不到「它对应的那对数已经换了」这件事。
  改口时顺手把这条一般化登记下来：**减法结果是本轮唯一一种「改被减数不会让它变红」的数**，
  所以要嘛把减法连同两个被减数一起写出来（本轮两处都这么改），
  要嘛别写差值只写两端的绝对值。与规矩 25「计数要带判据」是同一族，只是这里坏在**判据本身是算式**；
  ④本台账自己的行数随填数一直涨（`+336 / −2` → `+362 / −2` → `+400 / −2` → 第一版收尾
  **`+499 / −2`**（`wc -l` = **2250**）→ 复核那一波之后 **`+761 / −3`**（`wc -l` = **2511**）→
  收尾那一波（lint 整改与本格这次改口）之后 **`+916 / −3`**（`wc -l` = **2666**）→
  第六通基线落格与那格端口归因改写之后 **`+960 / −3`**（`wc -l` = **2710**；
  判据 `git diff HEAD --numstat -- docs/progress/p7-round2.md` 加 `wc -l` 同一条）；
  2250 → 2511 那 261 行几乎全是第 8 节本体与它那七格初稿→复核对照表，
  2511 → 2666 那 155 行是第 8 节那七格的复核补写与下面 8.5 节第 8~11 条，
  2666 → 2710 那 44 行是第 5 节新添的第六通那一格、第 7 节那格的 lint 附注，以及端口那格的归因重写。
  **而这个数天生比自身晚一次**：写下「终值」这一句本身又加几行，所以它是本轮唯一
  「数与文同体」的读数——要复核只能按提交后的 `git show --numstat` 读，不能按本格这句话读；
  **本格那个 960 / 2710 也还是晚一的**（它不含从这句起到提交之间的行）。
  **提交后按 `git show --numstat --format= HEAD` 读到的是 `+965 / −3`**，比预测的 962 高三格。
  **而这句本身也是晚一的，且这次不是修辞**：第一次提交后读到 963，为了让本格不假就把它改成 963
  并 amend，那一次改动把数推到 965；再改一次就会再推高——**所以本格的处置是停下不追**：
  留一个已知偏小的数 + 一句「按 `git show` 读」的指针，而不是把回归跑到收敛。
  这是「数与文同体」这条读数的极限形态：**它不是差一次，是任何有限次修正都仍差一次**。
  **删除列从 `−2` 到 `−3` 只动过一格，而本格内部这几百次改写一次没进它**——
  机制是 numstat 按 HEAD 比：本步反复重写的那些行在 B' 那一版里根本不存在，
  改它们只加不删。**所以「删除列」量的是「对上一格交付面的触碰次数」，不是本步的编辑次数**；
  上面 `CLAUDE.md` 那格「−36 在两格里一字未动」是同一条读数的另一发，别把两者读成 numstat 坏了），
  所以下面那句 `wc -l` 原本只适用于**未跟踪的新文件**（它们在 diff 射程外，只能按行数量）——
  **这句的前提在收尾时变了**：复核后 `git add` 过，十一份文件已进索引，于是同一批文件第一次
  同时有两种判据，而**两者逐字相同**（`git diff HEAD --numstat` 的 added 列 = `wc -l`：
  91 / 522 / 425 / 781 / 438 / 385 / 1148 / 906 / 1307 / 1120 / 2001（**这一串是 lint 那一发之前的量**，
  收尾那次行长整改把它推到 1311，见本格末尾），`--numstat` 报的是新文件的全部行数因为
  删除列恒 0）。这不是「显然如此」：`--numstat` 对**已跟踪**文件报增量、对**新增**文件报全量，
  所以它与 `wc -l` 相等只在新文件上成立——**在改过的文件上两者一定不等**，
  把「两种判据对上了」写成一句通用结论就会把这条边界洗掉。
  十一份名册文件的 `wc -l`（判据 `wc -l src/kb/services/roster/*.py src/kb/api/roster.py
  tests/roster_support.py tests/test_api_roster.py tests/test_roster_*.py` →
  11 个文件 **`9128 total`**；初稿那个 `8861` 是复核前的量，中途那一格 **9124** 是 lint 之前的量。
  **差额 267 行按文件逐格对上**
  （`9128 − 8861 = 267`，而下列七项相加恰为 267，其余四份一字未动）：
  `tests/test_roster_memberships.py` **+158**
  （1153 → 1311，三处行为修正各自补的用例与变异复验，另加收尾那次行长整改的 +4）、
  `src/kb/services/roster/memberships.py` **+89**（336 → 425）、
  `src/kb/services/roster/__init__.py` **+2**（89 → 91，导出 `MEMBERSHIP_MAX`）、
  `src/kb/services/roster/users.py` **+5**、`src/kb/api/roster.py` **+4**、
  `tests/test_api_roster.py` **+5**、`tests/test_roster_users.py` **+4**。
  **这一格初稿在这里栽过一次**：我先把「169 + 57」写进正文才去逐格相减，而两个数都是错的——
  真实值当时是 154 与 89（收尾 lint 后前者变 158，见下面那条「当场加验过」的第二次否证），
  且 169 + 57 = 226 ≠ 263，**加起来对不上的分解比不分解更坏**，
  因为它读起来像已对过账。与 8.5 节第 2 条（「122 passed」那次）同族，这里是第三发
  ——编号与五发的逐条点名在 8.5 节开头那条），
  按判据输出序列出：服务层四份 **91 / 522 / 425 / 781**、HTTP 面 **438**、
  测试侧六份 **385 / 1148 / 906 / 1311 / 1120 / 2001**。
  **`9128 = 91+522+425+781+438+385+1148+906+1311+1120+2001` 当场加验过**（初稿那句
  「提交前重取与中途逐字相同」到复核就不成立了，别拿它顶今天的数）。
  **而这句「当场加验过」本身又被最后一发否证了一次**：写它的时候 `make lint` 是红的
  （`src/kb/services/roster/memberships.py` 一处 E501、`tests/test_roster_memberships.py` 四处 E501
  加一处 SIM117，判据 `uv run ruff check src tests --output-format=concise`）——
  那六处全是本步复核那一波改 docstring 时把中文行拉长的，而**行长整改的修法就是换行**，
  于是它必然改动行数：测试文件 1307 → 1311（四行拆成六行、`with` 嵌套展平成括号式多上下文又是 +2），
  合计 9124 → 9128。**因果是结构性的**：`wc -l` 量的是物理行，lint 的 E501 判的也是物理行，
  两者共用同一个自由度量，所以「先写行数、后跑 lint」在这个仓里**不可能**保住那个数。
  这是 8.5 节那条「先写后跑」族的第五发，也是唯一一发**不是笔误而是次序错**的——
  读数没错，是量它的时机错了（记进 8.5 第 11 条）。
  同批 `wc -l docs/api.md` → **2053**（初稿那一格是 **2030**，**且那一格自己重取过两次**：
  拼回两处表续行后从 2036 掉到 2030，numstat `+626 → +620`——本轮第一次出现「重取后数变小」，
  因为修的是格式不是内容。2030 → 2053 那半是内容，不是格式）。
  **但这条重取当场抓到一处写歪的顺序**：本格初稿把服务层四份写成「89 / 522 / 776 / 336」，
  按名字序应是 **89 / 522 / 336 / 776**（`memberships` 336 在 `users` 776 之前）——
  四个数都对、顺序是错的，而**按位置对清单的读者会把 776 读成 `memberships` 的行数**。
  这是规矩 25「计数要带判据」的一个新变体：**带判据还不够，列举要按判据的输出序写**，
  否则读者复现得出对的数、却对不上号。
  （第 1 节那份是按文件名逐个点名写的，所以同一批数在那里没错——**一处数写两遍，只有一遍歪**，
  这本身就是「同一句假话住在两份文档」那条分布规律的仓内版。）
  **本步唯一一处「重取后仍相同」的 md 数只有 `docs/api.md` 那一格**，其余四格（清单漏项、
  `CLAUDE.md`、`README.md`、本台账）都是重取改的，别把这一格读成「那四格也是」；
  `docs/progress.md` 那条 numstat 是 `+1 / −1`（首表一行整行替换）。
  表形状另跑 A'-3e 那张续行判据（逐张表从表头扫到空行，数不以 `|` 开头的行数）：
  **本台账 16 张表 / 续行 0**、`README.md` 6 张 / **0**、`docs/api.md` 67 张 / **0**、
  `CLAUDE.md` 1 张 / **0**、`.claude/rules/acl.md` 与 `rules/http-entry.md` 各 0 张（无表）、
  `docs/progress.md` 3 张里**只有「历史轮索引」那一张坏，续行仍是 56**——
  判据是一条 python 片段（按小节名点表，**不写行号**：规矩 25 那条「指针只允许路径 / 小节名 /
  测试函数名」对本格同样成立，而**这一格初稿写的正是「第 13 行起 / 第 503 行起 / 第 48 行起」三处，
  它自己就在违反它下面那句它所服务的规矩**；行号还会漂——README 那处在本步从 503 漂到了 504，
  因为上面加了行。改成「按 `##` 小节标题点表 + 数续行」后，同一批结论一字未变而判据不再漂）。
  片段抄在这里，因为 `/tmp` 不随提交活下来（规矩 25 要求的「计数自带判据」）：
  逐行扫，遇到以 `|` 开头的行就认定一张表开始，向后吃到空行为止，
  其间**不以 `|` 开头且非空的行**计入该表的续行数；输出按文件给「表数 / 续行总数」。
  A'-3f 登记给收口那一格的那笔断行债（`docs/progress.md`「历史轮索引」那 56 行）
  **本步没动，读数也没变**，别读成「顺手清了」。
- **而那次表形状判据当场漏了 `docs/api.md`，而它在本步坏了两处**：本步新写的错误码表
  `not_found` 那一格与 `POST /v1/users` 字段表 `username` 那一格，各被多行替换拆成了
  5 个和 3 个物理行。判据是 A'-3e 那条（逐张表从表头扫到空行，数不以 `|` 开头的行数），
  跑出来 `docs/api.md` HEAD **0 处**、worktree **2 处**（第一处在错误码那张表，第二处在字段表）。
  处置是拼回单一物理行、内容一字未动，`tests/test_api_docs.py` 复跑 **14 passed** 确认。
  **根因 A'-3e 早已写下**：「编辑工具的多行替换落在表格里必然造续行」——本台账是**第三次**犯，
  与前两次不同的是这一次落在**自己的判据没列举过的文件**上。
  **所以那条教训要改口成一般形式：一条已立的判据若写成「跑这三张表」而不是「跑这些文件里的每张表」，
  它覆盖的是清单而不是风险。**`docs/api.md` 恰好是全仓唯一有闸对拍的对外文档，而那道闸按运行时
  路由树与字段名说话，**完全不看 Markdown 表形状**——它坏了不会红，只会静默终止那张表，
  与 A'-3e 那句「这族坏法不报错、只静默掉格式」逐字吻合。
- **第三次重取是因为又追加了一波归因改口**（就是上面那条「23 个文件」的射程），落点是
  `services/documents/removal.py`、`services/acl/materialize.py`、`services/ingest/activation.py`、
  `services/indexing/vectorize.py`、`services/indexing/chunks.py`、`services/auth/sessions.py`、
  `tests/test_indexing_vectorize.py`、`tests/test_indexing_chunks.py`、`tests/test_agent_ledger.py`、
  `tests/test_ingest_activation.py`、`rules/indexing.md`、`rules/ingest.md` 十二份。
  **本格不给这一波的逐格增量数**：`git diff HEAD --numstat` 报的是**自上个提交起的累计值**，
  本步全程零提交，所以「这一波加了几行」这种问法在只有一个提交的口径下拿不到答案——
  要拿就得在波次之间插一次提交，而那违背「一步一提交」。宁可写「累计 23 个文件、清单点名」，
  也不写一个把累计当增量的数（**这是同一族债的新变体：数没错，口径名错了**）。
- **「23 个文件」那个数复核时重跑判据是 25**，而差额不是初稿数错了，是**复核自己往两份文件里
  又写了否证句**（`tests/test_roster_mysql.py`、`tests/test_roster_users.py`）。
  判据是那一整段 `for f in $(git diff HEAD --name-only)` 的循环：逐文件读新增行，
  命中 `FOUND_ROWS`，或同时命中「归因」与（「撤」或「否证」）者计入；
  按 `git diff HEAD --name-only` 的文件名字序输出，**不带判据的那个数就只是散文**。
  分栏：`.claude/rules/` **4**（`http-entry` / `indexing` / `ingest` / `workers`）、
  `CLAUDE.md` + `docs/progress.md` + 本台账 **3**、`src/` **9**（`api/auth.py`、
  `services/acl/materialize.py`、`services/auth/sessions.py`、`services/documents/removal.py`、
  `services/indexing/chunks.py`、`services/indexing/vectorize.py`、`services/ingest/activation.py`、
  `workers/hop_parse.py`、`workers/settle.py`）、`tests/` **9**。
  **集合会随改写增长而判据不变**，这正好是上面那条「canonical 改了不传播」的反面读数：
  带判据的计数每次重跑都告诉你今天集合里有哪些人，不带判据的数只在写下那一刻为真。

### 8. 交付前复核（2026-12-16，同一棵树重跑判据：三处行为修正、一处常量搬家、两处移交）

**用户裁定两件**：收尾范围 = **甲（代码真缺陷）+ 丙（文档假话）全修，乙（特权缺口）走 D'**；
M-2 / M-3 那族「调用方可控成本没上界」= **只补服务层那一枚 `MEMBERSHIP_MAX`**（HTTP 面那份并入它）。
本节按这两条裁定组织：第 1 节列三处修正，第 2 节列那处搬家，第 3 节列两处移交，第 4 节列被复核改掉的读数，
第 5 节是复核自己写下的假话。

#### 8.1 三处行为修正（甲）

三处都住在 `services/roster/memberships.py`，都属「整条链子零报错而内容不对」那一族——
**它们不是崩溃，所以替身级原来全是绿的**：M5 那一发改前钉的还是「现行为」，
而 `tests/test_roster_memberships.py` 里那一发的 docstring 自己写着「那格改动必须让这一发红」，
用例名因此从「钉现状」改成 `test_a_cross_tenant_row_turns_the_replacement_into_a_conflict`。

| # | 坏法（改前） | 为什么原来不红 | 修法 | 验收 |
|---|---|---|---|---|
| 甲-1 | `_apply_edges` 的 `except IntegrityError:` 无条件 `pass`，配的注释断言「别的约束（外键 / 非空）照样从这里上抛」——**那句为假**：两种方言都把唯一键、外键、非空一起折成同一枚 `IntegrityError`，于是 schema 漂被吞成「少一行」 | 替身级造不出非唯一键违例的现场：`tests/roster_support.py` 的引擎没开 `foreign_keys` pragma，所以真炸的只有唯一键那一支，行为与正确实现同形 | 每撞一次先按那条唯一键的列回读（`_edge_row_present`），**读得到才认「已在、跳过」**，读不到原样上抛（换 500 + 日志，与 `users.py:_insert_user` 同形） | M7 / M8（见第 4 节：M7 是**等价变异**，函数体被 monkeypatch 整名换掉，所以只有分支被钉住、函数体的 SQL 在替身级零覆盖；M8 反方向四发红） |
| 甲-2 | `replace_user_departments` 末尾拿 `target` 与回读的 `after` 作差却**不判**，差非空也回 200，回执`replaced`、`added` 少一格 | 那一发用例把「回 200」写成了断言（钉现状），所以改前它是绿的 | 差集非空即 409（`membership_edges_not_applied`，`detail` 报缺的那些坐标而不是整批），由 HTTP 层回滚把 DELETE 与已插的边一起退回 | M5：`if missing:` → `if False and missing:` ⇒ **1 failed**，红话 `Failed: DID NOT RAISE ConflictError` |
| 甲-3 | `_rows` 只带边表那一侧的 `DepartmentMembership.tenant_id`，少带 `Department.tenant_id` ⇒ 一条指向**别家租户**部门的边进 `before`，于是回执报「删掉了它」而那条 DELETE 根本没碰它（它的谓词带边表租户） | 替身级夹具里从来不造跨租户脏行，而写侧本来就被 `require_live_departments` 挡着 | 两侧租户谓词都带，docstring 里把它定性为**纵深**（挡脏行与未来的批量通路，不是当前端点能造出的形状） | M6：摘掉 `Department.tenant_id == tenant_id` ⇒ **1 failed**，红话 `assert [2, 4] == [2]` |

**甲-3 是三处里唯一一处「回执造假」而不是「少删一行」**，差别在读法上：
少删一行是**库里对、账面错**（下一发重放会修掉），而回执说「removed」而那条边还在 ⇒ 管理员读到的
是「这个人不属于那个部门了」，**而库里它属于**——这与规矩 12 那条「回读再判定」是同一件事的两半：
回读了不等于判了，判了不等于把判出来的东西交给人看。规矩 10 在这里也适用：
甲-1 的吞掉与甲-2 的放过如果合成一枚码，运维就分不清该去查 schema 还是查跨租户脏行。

**为什么这一族今天能修**：`IntegrityError` 把三种违例折成一枚类是**两个方言共同的**，
所以判据只能靠回读而不能靠异常子类型——这与规矩 11「枚举脏值在两种方言上是两种坏法」互为反面：
那一格是**同一个值两种坏法**，这一格是**两种违例一种形状**。前者要窄读，后者要回读。

#### 8.2 一处常量搬家（M-2 / M-3 的取舍落地）

`MEMBERSHIP_MAX = 100` 从 `api/roster.py` 的私有 `_MEMBERSHIP_MAX` 搬进
`services/roster/memberships.py`，HTTP 面 import 它、`Body(max_length=…)` 与服务层各用一处
**同一个对象**。判据是**身份而不是等值**：`tests/test_api_roster.py` 里
`assert roster_module.MEMBERSHIP_MAX is memberships_module.MEMBERSHIP_MAX`，
旁边另有一枚 `_MEMBERSHIP_MAX = 100` 与它做 `==` 对拍——
**`is` 钉「只有一个数」，`==` 钉「那个数是 100」**，两枚断言各挡一种坏法：
只写 `==` 时「两侧各写一份、改一侧忘另一侧」是绿的；只写 `is` 时把常量改成 10 万也是绿的。

服务层那一发把上界排在**角色闸之后、判活之前**：排在闸之后是为了让非管理员拿到的仍是 403
（否则一发越权请求能靠请求长度换到 422，等于在「你是不是管理员」之外多开一个可分辨的信号），
排在判活之前是因为它不必读库。计数口径两侧同形：**数提交的条目数，不看去重后的集合数**。

**用户裁定的是「只补服务层这一枚」**，所以 M-3 那半（建部门时调用方可控的 `parent_id` 链、
以及部门深度无上界）**没落代码**，见下一节。

#### 8.3 两处移交步 D'（在册，本步不改代码）

- **乙：`kb_admin` 能停权唯一的 `super_admin`**（`update_user` 的角色闸只认 `kb_admin` / `super_admin`，
  状态那格不数「还有几个超管」）。修法要新数据而不是新判据——「谁是最后一个超管」得数行，
  而数行的口径要连带 `deleted_at` 与停用档一起裁，所以它属 D' 那格「bootstrap 落第一行」的同一张纸。
  **恢复成本要点名**：真发生的话，恢复手段是**手工写库**（把某一行 `role` 改回 `super_admin`），
  而手工写库正是 D' 之前那个死锁的形状——所以这一格不是「留个洞」，是「洞的补法与本步交付的是同一件事」。

  **（2026-12-17 步 D' 追加。落的是「不让它发生」：`services/roster/users.py:_live_super_admin_ids`
  在 `update_user` 落到停权档时数现役超管，只剩目标自己那一枚就 409
  `last_super_admin_refused`，判据与两代锁定读点名的裁决在 `rules/acl.md`「最后一个超管」那一节，
  真库两发（等待形状 + 真并发）在 `tests/test_bootstrap_mysql.py` 第 5、6 发。）**
  **上面那句「恢复手段是手工写库」在 D' 之后仍逐字为真，不许顺手改成「已由 D' 解决」**——
  D' 交付的是判据而非通路：没有降档 / 复权 CLI，也没有改口令通路（`seed.py` 的口径二明写
  「引导不替你改状态」）。D' 反而新增一发具体证据说明这句话还得更硬：
  把引导成功后的那位超管手工停用、再重跑同一条 `make bootstrap`，
  **退 0 而那人仍登不进来**（探针读数 `重跑退码=0 status=disabled role=super_admin`），
  因为重用支只比 `role` 不比 `status`，而同一个函数对**租户**明确判了状态并 409。
  所以运维的「再敲一遍」在这里不是恢复手段而是**一枚假的恢复手段**——
  在册缺口与两条不修的理由写在「步 D' 的读数」第 6 节第一格。
- **M-2：部门深度无上界**（`create_department` 不数祖先链长度）。今天不出事的理由是
  `department_closure` 的写入与读取都在服务层、且没有递归 SQL，深度只影响闭包行数（`O(n)` 增行）；
  出事的那天是「有人拿脚本建一条 1 万层的链」，而那属运维脚本而不是界面——与 8.2 同一条理由，
  所以修法也是同一条：**上界定义在服务层**，D' 的 bootstrap 与任何脚本一起被它挡住。

  **（2026-12-17 步 D' 追加：上界落了，`DEPARTMENT_MAX_DEPTH = 32` 定义在
  `src/kb/services/roster/departments.py`，判定点在 `create_department` 里 `parent_level`
  **已取得之后**——所以本段最后那句「排在判活之前因为它不必读库」（8.2 的措辞）**在这里为假**，
  深度要读父节点，8.2 那句按计划点名移交时已改掉。错误形状按计划用 `ValidationError`（422）
  而非 `ConflictError`，消息带两个数、**不带 `reason`**，因此不触 `docs/api.md` 的表——
  与交付 C 那枚新 reason 是两种错法，差别写在「步 D' 的读数」第 1 节那张表。
  替身级 +7 发（`tests/test_roster_departments.py`）；**真库未单独量**，
  它是纯算术闸、没有方言差，所以「没有真库读数」在这里不是缺口而是判定不需要，
  这一句的口径与规矩 24「结论要分层」一致：不主张的东西不需要证据。）**
  **但本段那句「bootstrap 与任何脚本一起被它挡住」只有一半成立**：
  判定面上成立（`create_department` 从此有上界），动作面上不成立——
  `seed.py` 自己写根节点、不走 `create_department`，所以 bootstrap **今天碰不到这条闸**。
  计划里那句「M-2 挡住 bootstrap」因此要读成「挡住经由端点建部门的人」，
  别把这条当成已验事实：它没有用例，因为两个函数之间没有调用关系。
  部门**仍没有改写与删除通路**（无 `PUT /v1/departments/{department_id}`、无 DELETE），
  D' 落的是深度上界而不是那些通路。

#### 8.4 被复核改掉的读数（初稿 → 复核）

复核的性质是「同一棵树上重跑每一条判据」，所以**改掉的数全部有旧值可查**，逐格列在这里，
因为第 1 / 3 / 4 / 5 / 7 节里那些数已经按新值改写、只有这张表留着两代：

| 格子 | 初稿 | 复核 | 判据 |
|---|---|---|---|
| 服务层四份行数 | 89 / 522 / 776 / 336 | **`__init__` 91 / `departments` 522 / `memberships` 425 / `users` 781** | `wc -l src/kb/services/roster/*.py`。**这一格改成点名式是有原因的**：初稿那串按位置排，而本步同时存在两种「名字序」（shell glob 的 `__init__ / departments / memberships / users` 与按行数写的 `89 / 522 / 776 / 336`），读者无法从一串数字里判断用的是哪一种——与第 7 节那条「列举要按判据的输出序写」同族，这里是它的**修法**：带上键名，序就不承重 |
| `api/roster.py` | 434 | **438** | 同上（常量搬走、注释留在原地） |
| 名册新文件合计 | 11 份 8861 | **11 份 9128**（中途一格 9124 是 lint 之前的量） | 第 7 节那条 `wc -l` |
| `services/auth/sessions.py` | `+78 / −3` | **`+82 / −6`** | `git diff HEAD --numstat -- <路径>`（**必须带 `HEAD`**：对已 `git add` 的文件裸 `git diff --numstat` 报 `0 0`） |
| `core/credentials.py` | `+60 / −1` | **`+64 / −1`** | 同上 |
| `api/auth.py` | `+17 / −5` | **`+21 / −7`** | 同上（**纯 docstring 改口，零行为**） |
| 替身级用例 | 183 def / 252 发 | **187 def / 256 发** | `grep -c '^def test_'` 与 `--collect-only` 分开量 |
| 替身级合跑 | 252 passed / 16.95s | **256 passed / 19.59s**（收尾复跑同一批 → **256 passed / 21.31s**，判据 `uv run pytest tests/test_api_roster.py tests/test_roster_departments.py tests/test_roster_memberships.py tests/test_roster_users.py -q --no-cov`） | 同一条命令。**发数两跑逐字相同而秒数再换一发**——这是规矩 24「秒数永远不是常数」在本步的第三组读数，别把 19.59 与 21.31 中任何一个当常数引用 |
| `CLAUDE.md` / `README.md` numstat | `+118 / −33`、`+37 / −17` | **`+163 / −36`、`+47 / −20`**（`+256` 那两处改口之后还要再涨，见下注） | `git diff HEAD --numstat -- CLAUDE.md README.md` |
| `docs/api.md` numstat 与行数 | `+620 / −38`、2030 行 | **`+658 / −53`、2053 行** | `git diff HEAD --numstat` + `wc -l`；身份行 `grep -c '^- 身份：需要'` 复跑**仍 18**、`不需要` 仍 **4**（改的是内容不是清单条目数） |
| 变异发数 | 四发 | **八发** | 第 4 节那张表 |
| 真库三档秒数 | 4.35s / — / 3.38s | **4.62s / 1.92s / 3.74s** | 第 1 节那份 `sh` 脚本（口令只印长度） |
| 归因射程文件数 | 23 | **25** | 第 7 节那条 `for f in …` 循环 |

**这张表的用法**：引用本格任何数时以**复核那一列**为准，初稿那一列只在「为什么会差」这个问题上有意义。
差额来源只有三类——第 8.1 节三处修正的代码与用例、第 8.2 节那处搬家、以及第 5 节那批 docstring 改口；
**没有一类是「原来就错」**，这是复核与 A'-3e 那七类假话的分界（那一批是既有文档里一直错着的句子）。

#### 8.5 复核自己写下的假话（第 5 节那族在这里收口）

复核期间在本台账与源码里新写下的句子，**截至本格有 12 处**被自己的判据当场否证
（初稿那一格写的是 **6 处**，第 7 ~ 11 条与第 5 节末尾那处「真库档共用」是收尾这几波陆续添进来的，
而第 10 条讲的正是这个计数本身会随本节增长——**本节自己也是那条「中途写下的数不是交付时的数」的读数**，
它第 10 条之后又涨了一次，所以「截至本格」这个词在这里不是修辞，是唯一还成立的写法）——
**复核的价值不在它找到了旧假话，在于它对自己用同一把尺**：

**第 2 条那一族「先写后跑」本步共五发，其余几发按编号点名，别再让人猜它们在数什么**：
第一发 = 第 2 条本身（122 passed 那发）；第二发 = 第 7 节 `docs/api.md` 那格初稿拿
`git show --stat` 当判据（当时尚未提交，命令在测量那一刻根本不成立）；
第三发 = 第 7 节十一份新文件那格的「169 + 57」（两个加数都错，且相加凑不出当时那格的 263——
收尾 lint 后那格合计又换成 267，见第 11 条）；
第四发 = 下面第 9 条（数是对的、判据是外推的）；
第五发 = 第 11 条（读数与判据都对，输在量它之前没先跑 lint）。

1. 第 5 节那条「`core/errors.py` 补注落在第四通之后」：**那份文件本步从没被碰过**
   （`git status --short src/kb/core/errors.py` → 空）。登记的是一处**不存在的改动**。
2. 第 5 节那条「两份文件 / 122 passed」：真跑 **73**（漏了 M1 / M3 所在的另两份）；
   四文件合跑是 **216 passed / 13.14s**。**先写数后跑**——错不在数的大小，在于它读起来和读数没区别。
3. 第 5 节那条「裸号只出三类」：复核后是**四类**（收尾再升到**五类**，见下面第 10 条），
   新增的 `:8010` 是本步为兑现端口债而抄进正文的判据命令自己贡献的
   （规矩 25 那条「散文举出自己排除的形状」在裸号族上的第一发现量）。
   **初稿写的那枚数是 7，收尾重跑同一条管道是 12**——连「登记自污染几枚」这件事本身都要现量，
   否则它就成了又一格不带判据的计数。
4. 第 5 节那条「新建的未跟踪文件不在 `git diff` 射程内」：**前提变了**——十一份文件已全部 `git add`。
5. `core/credentials.py` 那句「调用方两处」：**是期货式引用**（步 AF 立的第三种形状）——
   第二处 `processes/bootstrap.py` **今天不存在**（判据 `ls src/kb/processes/`），现量一枚 def + 一枚调用。
6. `agent/gate.py` 那句「`principal_view` / `display_name` 属尚未落地的名册读端（步 C'）」：
   **`display_name` 那一半随 C' 落地了**（`services/roster/users.py` 写、`api/roster.py` 读），
   而 `principal_view` **从来不是名册的形状**，它是 `ActorContext` 的现役字段。
   两档仍不扩表的理由因此换了两条，且不比原来弱：`display_name` 不唯一指人（重名合法），
   模型填它构不成冒名；`principal_view` 反过来**比 `user_id` 更该拒**，
   但今天没有任何工具签名把它暴露成模型可填的参数——「有形状、无通路」，真暴露那天要连用例一起判。

7. **`CLAUDE.md`「仍在后面」那句「部门与用户今天都只能建与改，不能删」**：被本步自己的路由表否证——
   **部门连「改」都没有**。三条判据：`grep -c '@router\.' src/kb/api/roster.py` → **7**；
   `grep -n '^def ' src/kb/services/roster/departments.py` 里业务函数只有 `create_department`
   与 `list_departments`；路由行里没有任何 `PUT /v1/departments/{department_id}`。
   改法是换口径而不是删括号：那句原按「部门与用户对称」的直觉写，而两侧真正对称的只有一格
   （**都没有单条读**），写端一侧少整整一枚 PUT、读端一侧多一枚「按人读归属」。
   **这一处是七条里唯一落在对外语义上的**：改名 / 挪父 / 调排序今天**没有通路**。
   它把 `rules/acl.md`「四个组织事件」那一格的理由链**推进到第三代**——
   第一代「没人写」（步 A'-3b）→ 第二代「写了也不排」（本格主体，那四档是**零发射的五档**里的四档，
   不是四档有发射方那批）→ 第三代「**今天连部门改写都造不出触发**」。
   **判定一字未动**（「刻意不排」仍成立且更强），变的是射程：原先防的是「日后加了 PUT 顺手排 job」，
   今天先得回答「要不要有那枚 PUT」——它属 D' 之后的名册补全，**本步没有登记为已交付的一部分**。
8. **`+252` 是一个没有判据的派生数**。它住在 `CLAUDE.md` 与 `README.md` 各一处，写法是
   「passed +252（= 本步替身级新用例枚数）」，来源是 `5833 − 5581` 的心算，**没有任何命令输出过它**。
   基线换成第五通 5837 之后它悄悄变成 256，而两个被减数在文档里都还在原地——
   全仓没有一条 grep 能扫出这种坏法，因为要扫的不是字符串而是「这对数还对应不对应今天的基线」。
   处置：两处都改成「差 + 两个被减数 + 可重跑的 collect 判据」，并把
   `--collect-only -q` → **256** 与 `grep -c '^def test_'` → **187** 两条并列写进去（差额 69 全来自参数化）。
   **一般形式：减法结果是活文档里唯一一种「改被减数不会让它变红」的数**，要嘛连被减数一起写，要嘛只写绝对值。
9. **我在给 `CLAUDE.md` 写 collect 判据时先外推了 glob**。初稿写
   「`tests/test_api_roster.py tests/test_roster_*.py --collect-only` → 256，而点名版不是这个数」——
   理由是「glob 多圈进 `tests/test_roster_mysql.py`」。**跑下去 glob 同为 256**：
   那十一发是模块级 skip，整文件**不进 collected**（只留 1 行 SKIPPED），
   于是那句外推当场被规矩 24 自己的话推翻。**这条的真正价值不是抓错，是它抓的是「判据」而不是「数」**：
   数（256）是对的，错的是我断言两条判据不等价——**而文档里承诺的是判据，读者复现靠它**，
   判据写错时读者会得到一个「对数、错来路」的读数，比单纯写错一个数更难被发现。
   （这是本步第 2 条「先写数后跑」的第四发，形态不同：那一发没跑，这一发跑了半条。）
10. **本节开头那句「有 6 处」与第 5 节那句「出四类」都在收尾被本节自己推翻**：前者一路涨到 **11 处**，
    第 11 条之后到 **12 处**（第 8、9、10、11 条与第 5 节末尾那处「`tests/roster_support.py` 被真库档共用」是最后几波添的）；后者现在是**五类**（`docs/api.md` 在 HEAD 上就有 7 枚
    `"session_id":12` 一类 JSON 键值，被裸号判据的结构是「那条管道只吃新增行」）。
    **这一条是元级的**：一份「登记自己犯过几次错」的清单，其计数与它所登记的对象同速增长，
    所以它比任何一格都更容易过期——写它就得连「它自己会过期」一起写，
    本轮的处置是把次数改成「截至本格 11 处」而不是「共 11 处」——
    **而且这一格改完，那个数立刻就错了一次**：写下「立刻就错了一次」这句本身没有添条目，
    但第 5 节那一处在同一次编辑里刚从 10 挪到 11，读者按本节数出来的仍是 11 条编号（1~10）
    加一处未编号的，**「处」与「条」在这里不是一件事**，这又是同族债的一个新切面。
11. **第 7 节那句「`9124 = …` 当场加验过」当场又过期一次，而这次不是笔误是次序**：
    加验的那一刻 `make lint` 是红的（六处 E501 / SIM117，全在本步复核那一波改长的中文行上），
    整改的修法就是换行，于是 `tests/test_roster_memberships.py` 1307 → **1311**、
    十一份合计 9124 → **9128**、`+263` 分解 → **`+267`**。
    **这条的一般形式**：`wc -l` 与 E501 量的是同一个自由度量（物理行），
    所以「先写行数、后跑 lint」在本仓**结构上保不住那个数**——不是量错，是量早了。
    它是「先写后跑」那族的**第五发**，也是第一发**读数完全正确却仍然作废**的：
    前四发错在没跑或跑半条，这一发两条都做了，输在**没有把 lint 排在量行数之前**。
    处置不是改数字了事：收尾次序从此钉成 **lint / type → 量行数 → 写文档**（本格即按此序重排后落的数）。

**同批还否证了一处比初稿更薄的描述**：`services/roster/users.py` 口径七原本写
「留痕只有结构化日志与 `updated_at`」，而 `grep -rn logger src/kb/services/roster/` → **0**，
本包**连结构化日志都不打**；实况只有 `updated_at` 一列，且 `changed=False` 那一支连它都不动。
所以第 6 节「名册零审计承接」那一格今天的形状是**库里与日志里都查不到**，比原句描述的薄一层；
补它的通路要放开 `audit_log.target_type` 再加一枚迁移，属 D' 之后另裁。

**最后一条自证**：本节自己就是第 8.4 节那张表的产地，所以本节写完会让表里的行数再变一次——
**这不是循环论证而是同一件事**：数随文长，文随判据长，判据不变（`wc -l` 每次都给同一个数，
只是那个数今天和昨天不同）。规矩 25 要求的是**可复现**而不是**不变**，这两者在本步反复被读成同一件事。

### 9. 收尾追加（2026-12-17，模板对拍转绿那一格）

触发是一句 `!` 前缀的 shell：用户跑 `make -C <仓根> env-example` → `written .env.example`。
`.env*` 对代理禁读禁写，所以**本格不含模板内容，只含它换来的读数**——`src/` 与 `tests/` 一字未动
（判据 `git diff HEAD --stat -- src/ tests/` → **空**），变的只有那枚重生成的跟踪文件，
而它的大小也只按不碰内容的方式读：`git diff HEAD --numstat -- .env.example` → **`+2 / −0`**，
与 B' 登记的两枚新字段（`AUTH_SESSION_TTL_SECONDS` / `AUTH_COOKIE_SECURE`）同数
（本格初稿把第二枚外推成了另一个名字，判据是 `grep -n "auth_" src/kb/core/config.py` 现量两枚）——
**这是「要描述一枚禁读文件时，numstat 是唯一不越界的量具」的一发**。

**判据的锚点先钉住**：本节写的每一条 `git diff HEAD …` 里那个 HEAD 指**步 C' 本体那枚提交**
（`b802ddb`）。收尾这两枚提交落进历史后按字面重跑会得空输出，那是锚点移位，不是读数被推翻——
重跑要写成 `git diff b802ddb -- …`。

**两发读数**：`uv run pytest tests/test_env_example.py -q --no-cov` → **43 passed**（B' 起挂着的那一发），
随后 `make test-cov` 全库一通 → **5838 passed / 0 failed / 23 skipped / 98%**，
逐项与口径偏离写在第 3 节「第七通」那一格。

**三份活文档改口，全部追加式**（判据 `git diff HEAD --numstat` 在本格写完前量的）：

- `CLAUDE.md` 现状基线那格（`+8 / −2`，`wc -l` → 747）：除了添第七通，还把开头那句
  「**当前**基线属步 C' 的交付前复核那一通」里的现在时摘掉，改成「步 C' 的交付基线」并当场指向第七通。
  理由：「当前」是一个每来一通就过期一次的词，而这一格此前已经用「当前」挂着 5471 活到 B'。
- `README.md` 基线数那格（`+7 / −2`，`wc -l` → 679）：添第七通与「+1 passed 与 −1 failed 是同一发」，
  旧那句「等的是用户跑 `make env-example`」按 12-16 的读数保留。
- `docs/progress.md` 首表 `progress/p7-round2.md` 那一格（`+1 / −1`，`wc -l` → 137）：
  基线那半句尾部追加第七通，**单元格仍是单物理行**（续行判据复跑 → 56，与在册那笔「历史轮索引」
  旧债逐字相同，首表仍 0）。

**顺手抓到 C' 自己留下的一格坏形状**：`awk 'length($0)>300'` 在 README 命中 **1 行 / 323 字节**，
产地是本步把那条 collect 判据命令整条抄进一个物理行；而 A'-3g 交付 README 时同判据是
「最长 265 字节 / >300 字节行 0」。**已按 GFM 软换行拆成三行**（断点落在空格上，命令仍可整段复制），
复跑同判据 → **最长 297 / >300 行数 0 / 续行 0**。
**这条的一般形式**：「>300 字节行 0」是一次性读数而不是不变量——任何后一格只要往正文抄一条长命令
就会破它，所以要么每格复跑该判据，要么别再引用那个 0 当现状。

**规矩 25 三形状复扫（只看新增行）**：
`git diff HEAD -- CLAUDE.md README.md docs/progress/p7-round2.md | grep '^+' | grep -oE '\.(py|md):[0-9]+|:[0-9]{3,}'`
→ **空**；`docs/progress.md` 按出现次数另有 **4**，且 HEAD 版同判据也是 **4**（差额 0）——
那四枚住在首表那一整格里（端口 8010 那一族，A'-3e 起在册）。
**本格初稿为此自证了一次**：那句原本是按字面写出端口坐标的，复扫当场在这节的新增行里抓到 **1 枚**——
规矩 25 那条「复扫用的散文不许举出自己排除的形状」在本步的第二发，机制同 A'-3f 那格：
把形状写出来解释它，就被量它的尺子量到。改成描述式后复跑同判据 → **空**。
**这里拿到一条量具失真**：首表一格是一个物理行，`git diff` 把整行算成「新增」，
于是按新增行计数会把**存量**的坏形状记到本格名下。判据因此换成「新旧各跑一次取差额」而不是「数新增行」。

**本节不动第 8.5 节那个「截至本格 12 处」的计数**：添一条编号就会让它再假一次，而那一条讲的正是这件事。
收尾追加写成第 9 节，是为了让「复核自己写下的假话」那张清单停在交付当天真正数出来的值上
（自指计数交出去的是**读法**而不是**数值**——规矩 25 要求可复现，没要求那个数不变）。
本节自己的行数、numstat 与「本格添了几处某形状」一律按 `git show --numstat` 与 `wc -l` 现读，
不写进正文——写下去的那一刻它就开始漂。

**提交切分**：`.env.example`（用户生成、我不读内容）单独一枚 `chore:`；文档改口一枚 `docs:`。

---

## 步 D' 的读数（2026-12-17，冷启动引导 CLI + 两格移交债）

**证据层级：替身级 + 真 MySQL 8.4 库表与并发读数**。零迁移（head 仍是 `0007_auth_session`）、
零新配置项（因此**本步不需要用户重跑 `make env-example`**）、零新依赖（`getpass` 是标准库）。
真库那一发跑在 scratch 库 `kb_p7r4`（新建，未删；删库要用户明说），默认 skip，
**看 passed 数不看退出码**（规矩 24）。三格交付一起落是因为它们共用同一个判据主体
（「谁有资格写下第一行、以及那一行还能不能被改掉」），拆开各写一次会把一条裁决摊成三条。

### 1. 已交付 / 已真跑 两栏

| 格子 | 交付 | 验到哪一层 |
|---|---|---|
| 引导入口 | `src/kb/processes/bootstrap.py`（413 行）：四枚旗标、三枚退出码、tty 缝、唯一一处 commit | 替身级 30 发（`tests/test_process_bootstrap.py`，662 行）+ 真库 B1/B2/B3/B4 |
| 引导服务层 | `src/kb/services/roster/seed.py`（370 行）：四行 ORM 写、复用不重写、重跑补齐 | 替身级 25 发（`tests/test_roster_seed.py`，561 行）+ 真库 B1/B3/B4 |
| 移交债·乙 | `users.py:_live_super_admin_ids` + `update_user` 里那格判定，新 reason `last_super_admin_refused` | 替身级（`tests/test_roster_users.py` +7 发）+ 真库 B5（等待形状）/ B6（真并发）+ 两发变异 |
| 移交债·M-2 | `departments.py:DEPARTMENT_MAX_DEPTH = 32`，判定点在 `parent_level` 已取得之后 | 替身级（`tests/test_roster_departments.py` +7 发）；**真库未单独量**（它是纯算术闸，没有方言差） |
| 运维面 | `make bootstrap`（`Makefile` `+10 / −1`，`.PHONY` 同步） | 人工冒烟两发（第 5 节），**非 tty 结构性跑不了** |

「已真跑」这一列在乙那一格是**唯一一次本仓量到真并发**：步 AE 量的是受理侧去重锁，
步 V 量的是写端竞态族，两处都不是「两发 PUT 抢同一份角色判定」。
B6 因此同时是功能验收与一次锁行为的现量。

### 2. 与计划逐条偏离（全量，不是摘录）

计划是 2026-12-16 夜里写的，落代码时每一条都撞到了字面。逐条列，因为**下一位读者需要知道
计划的哪一半没被兑现**而不是只看到「全绿」。

1. **`password_reader` 的默认值不是 `getpass.getpass` 而是包它的一层**。计划写
   `password_reader: Callable[[], str] = getpass.getpass`；落地是
   `Callable[[str], str] = _read_password_from_tty`。多出来那一层不是讲究——
   `getpass.unix_getpass` 在拿不到 echo 控制权时**先发 `GetPassWarning` 再读**，
   也就是「非 tty」这件事在 `getpass` 的返回值里根本不存在，它只是安静地把口令读进来了。
   壳里那句 `warnings.simplefilter("error", GetPassWarning)` 把它提成异常，才有第 2 节口径
   那条「读不到口令 ⇒ 退 2 且零散列」。**这条是本轮第一条「计划的签名会漏掉它要挡的东西」**：
   签名不带提示语，就没有地方告诉调用方「为什么这次问两次」。
2. **入口层 413 行而计划写「约 260–340 行」——差额全在散文，代码本体落在计划区间内**。
   现量：模块 docstring **67 行**、行注释 22 行、空行 57 行，剩下 **267 行**（含函数级 docstring），
   正落在计划那句 260–340 里。判据
   `python3 -c "import ast,pathlib; s=pathlib.Path('src/kb/processes/bootstrap.py').read_text(); t=ast.parse(s); d=ast.get_docstring(t,clean=False); print(len(s.splitlines()), len(d.splitlines()), sum(1 for l in s.splitlines() if l.strip().startswith('#')), sum(1 for l in s.splitlines() if not l.strip()))"`
   （`413 67 22 57`，减法那一步是本段做的，不是脚本输出的）。
   登记它是为了别把「超计划行数」读成失控，也是为了给下一格立个写法：
   **报「文件比计划长」要带散文与代码的分栏**，否则那句话对「该不该担心」零贡献——
   同一条脚本对 `seed.py` 给 `370 43 13 56`（代码本体 258 行，计划没给区间，所以只登记不比对）。
3. **计划说 `docs/api.md`「判定不改」，同一份计划的交付 C 却新立一枚 reason 码**。
   两句不能同时为真：`last_super_admin_refused` 是 `PUT /v1/users/{user_id}` 的一个可观察下场，
   不写进契约就是让界面去猜。落地按后者（`docs/api.md` `+32 / −4`），并当场量到
   **那张 reason 名单没有任何闸**——P3 复跑 `tests/test_api_docs.py` 仍 **14 passed**，
   改与不改都不红（第 4 节 P3）。这是「判定不改」这一格真正的坏法：它不是漏了一个文件，
   是**它落在一个没有闸的面上，所以谁也无法定量它错没错**。
4. **计划预判「D' 会红的闸：无（新入口）」是错的**，且是本轮第一发「预判不红而当场红」。
   两道既有 AST 闸同时红（P1），第三道（P2）在乙那一格红。
   红话与锚点在本节第 4 段，改口后的闸表在「阶段 0 会红的闸（按步点名，便于逐格复验）」那一节的 D' 行。
5. **计划第 6 节那两条现量判据当场过期，且两条过期方式不同**。`grep -rn bootstrap src/`
   从 **6 处**涨到 **22 处 / 12 个文件**（数量，预期；`bootstrap.py` 自己占 6 处，
   判据 `grep -c bootstrap src/kb/processes/bootstrap.py`）；
   文档闭环中途那一发读数是 21 处，差额 1 是报告它的句子自己贡献的——
   两代并列写在上面「步 C' 的读数」第 6 节「冷启动是死锁的」那一格。
   `ls src/kb/processes/` 那句**从写下那天就不可复现**
   （目录含 `__pycache__`），要写成 `ls src/kb/processes/*.py`。
   更尖的一格：那句「6 处命中**全部在注释与 docstring**」不是数量过期而是**被结构推翻**——
   `bootstrap.py` 里 `prog="python -m kb.processes.bootstrap"` 是 `ArgumentParser` 的实参，
   是代码不是散文，所以「命中全在注释」这一判据即便数量对上也不再能证明「CLI 不存在」。
6. **计划说「AST 断 `seed.py` 里 `UserRole.SUPER_ADMIN` 恰一处，钉住显式写、不吃列默认」——
   变异否证了它**。摘掉 `User(...)` 构造里的 `role=_SEED_ROLE,` 之后，
   那枚常量仍在模块顶部被定义与赋值，AST 那一发**不红**（M-d：5 发红而它不在其中）。
   真正钉住这件事的是行为断言 `test_the_first_user_is_super_admin_by_value_not_by_column_default`。
   机制与 A'-1b 的 ENUM 取值序、C' 的 `insert()` 构造点同族：**按定义处 grep 的量具看不见引用处被摘掉**。
7. **计划说复用 `services/acl/guards.positive_id`，落地没有用**。引导写的三行 id 全部来自
   autoincrement，没有「外部传进来的 id」要判，所以那一格是 YAGNI。
   连带一句更值钱的：`api/roster.py` 那两处「不走 pydantic 的通路 ⇒ 步 D' 的 CLI」的注释
   **在 D' 兑现后是假的**（`seed.py` 根本不读 `checked_role`，判据见那份文件口径三末尾）——
   **计划把「会有一条新通路」当成了「新通路会经过这些判据」**，这是本轮第四条预判错。
8. **`(1, 0)` 落的是「逐文件恰好相等 + 未登记文件默认 `(0,0)` + 一枚点名集合」，计划只给了表**。
   计划那句是「改成按文件点名表 `_ENTRY_TX_QUOTA = {"worker.py": (0,0), "bootstrap.py": (1,0)}`」，
   **没写断言方向**。落地时断言是 `calls == quota`（按文件恰好），函数名却叫
   `..._opens_at_most_one_transaction_and_never_rolls_back`——那个「at most」说的是**表的最大值**
   （表里最多一处 commit），不是「每个文件允许少写」，两个读法在同一张表上不同形，写在台账里免得下一位猜。
   选 `==` 而放弃 `<=` 的代价是同批必须补第三道：`committing == {"bootstrap.py"}` 那枚点名集合——
   否则有人**删掉** `worker.py` 那一行，默认 `(0,0)` 把它顶上去，两格照样全绿，
   而表读起来像「worker 早就有一处提交」。**那道点名断言计划里没有**，是实现时补的，
   属本轮第二条「计划给了表没给表的失效方向」（第一条是第 4 点：预判「无闸会红」而两道同时红）。
9. **B6 的第一版是坏的，且坏得没有红**。计划只说「量三种形状」，没说要**证明交叠真的发生**。
   第一版没有起跑屏障，两发耗时 0.022s / 0.021s 且各拿到一发落地一发 409——读起来完全正确，
   实际测的是串行。修法见第 4 节那颗屏障常量与其 docstring（按追加式保留第一版的两个耗时数）。
   **这是本轮最贵的一条：一个全绿的假读数**。
10. **索引面积量具换过一次 distinct 键**（`information_schema.statistics` 只按 `index_name`
    distinct 会把整库的 `PRIMARY` 折成一格），读数从 89 换到 110 才与 A'-3a 在册的 105 可比。
    差额不是库变了，是量具换了——登记它的理由与 8.4 那张表同一句：**没有旧值可查的数不可信**。

### 3. 计数对账

**交付基线那一通（第八通，2026-12-17）**：`make test-cov` ⇒
**5907 passed / 0 failed / 24 skipped / 98%（TOTAL 15392 句缺 351）/ 321 warnings / 172.21s**，
`--collect-only` 同 5907。
**独占性按「窗口内 `git status --short` 不变」这条新判据量**（C' 那一格登记的是机制而非形式，
本通是第一次把它当可复现判据跑）：跑前跑后各取一份快照落 `/tmp` 再 `diff`，**输出为空、28 行逐字相同**——
`/tmp` 不随提交活下来，所以判据本身是「重跑一次同样的前后对照」而不是「去看那两个文件」。
对账四条各有独立量具：passed +69 == collected +69（下表）；skip +1 == `tests/test_bootstrap_mysql.py`
那一枚模块级 skip；语句 +252 / 缺行 +20（与 C' 那格 15140 / 331 相减）；
**warnings 321** 按三件事引用（`make test-cov` / 带 `--cov` / 全库），C' 那一组是 257 / 257 / 268 / 268，
本通涨 53 枚而 passed 与覆盖率不受影响——继续「随通次漂、不随改动漂」那一族。
**秒数 172.21 与第六通那个数逐字相同而两棵树差 783 行 `src/` 新代码**，
这是「秒数既不是常数也不是身份」的正面对照（同规矩 24 那条反方向）：
不同秒数可出现在同一棵树，**同一个秒数也可出现在两棵差异巨大的树上**。

**基线**：改前引用 C' 交付态 `5838 passed / 0 failed / 23 skipped / 98%`（`--collect-only` 5838）。
D' 之后现量：collected **5838 → 5907**（+69）。账要这样对，因为**+69 不等于本步新用例枚数**：

| 来源 | 发数 | 判据 |
|---|---|---|
| `tests/test_process_bootstrap.py` | 30 | `grep -c '^def test_'`；与 `--collect-only` 同数（无参数化） |
| `tests/test_roster_seed.py` | 25 | 同上 |
| `tests/test_roster_users.py` | +7 | `git show HEAD:…` 73 → 现 80 枚 `^def test_` |
| `tests/test_roster_departments.py` | +7 | 同上 36 → 43 |
| `tests/test_bootstrap_mysql.py` | **0**（collected） | 模块级 skip ⇒ 又撞规矩 24「模块级 skip 不进 collected」那条；`grep -c '^def test_'` 那份文件是 6 |
| 合计 | +69 | `uv run pytest --collect-only -q --no-cov \| tail -1` |

**替身级六份名册 + 引导文件合跑 325 发**（判据
`uv run pytest tests/test_process_bootstrap.py tests/test_roster_seed.py tests/test_roster_users.py tests/test_roster_departments.py tests/test_roster_memberships.py tests/test_api_roster.py --collect-only -q --no-cov`）。
逐文件：api_roster 63 / bootstrap 30 / departments 51 / memberships 50 / seed 25 / users 106。
它与 C' 在册的 256 的关系是 **256 + 14 + 30 + 25 = 325**，其中 14 是存量两份文件的 def 增量——
**def 增量与 collected 增量相等 ⇒ 本步新写的 14 发无一参数化**，
这条对得上是「没有用例在写的时候顺手给别的用例加了参数」的旁证，不是结论。

**tracked 文件 footprint**（判据 `git diff HEAD --numstat -- <路径>`；
`HEAD` = `03945f1`，**必须带 `HEAD`**，理由与 8.4 那张表同一格）：

| 文件 | +/− | 性质 |
|---|---|---|
| `src/kb/services/roster/users.py` | 109 / 8 | 乙（含口径八末条改口） |
| `src/kb/services/roster/departments.py` | 50 / 2 | M-2 深度上界 |
| `src/kb/services/roster/__init__.py` | 34 / 8 | 「唯一一处 with_for_update」那句作废、补 seed 一名 |
| `src/kb/processes/__init__.py` | 28 / 4 | 入口层提交点口径改口（追加式，保留「整段在甲下为假」那一代措辞） |
| `src/kb/api/roster.py` | 12 / 1 | **本节第 2 条第 7 点那条假注释的改口** |
| `src/kb/db/models/identity.py` | **20 / 1**（初量 18 / 1） | `password_hash` 与写者名单；差额 2 行是第 5 节那发 `make lint` 读数逼出来的改口 |
| `src/kb/core/credentials.py` | 10 / 5 | 「该文件今天不存在」兑现 + 第二枚调用方 |
| `src/kb/core/db_sync.py` / `services/auth/__init__.py` / `roster/memberships.py` | 7/2、3/2、6/3 | 期货口气改口 |
| `tests/test_app.py` / `tests/test_process_worker.py` | 17 / 4、39 / 7 | 两闸改口（含两处函数改名 + offender 集合钉死） |
| `CLAUDE.md` / `README.md` / `docs/api.md` / `docs/progress.md` | 71/13、35/4、32/4、1/1 | 文档闭环 |
| `.claude/rules/acl.md` / `.claude/rules/http-entry.md` | 66 / 2、46 / 8 | canonical 落位 |
| `Makefile` | 10 / 1 | `make bootstrap` |
| **新增（untracked，`wc -l`）** | 413 / 370 / 662 / 561 / 734 | `bootstrap.py` / `seed.py` / 三份测试 |

**本格自己的 numstat 不进这张表**：`docs/progress/p7-round2.md` 的 `+` 数包含本段文字，
写下来那一刻就开始漂（规矩 25 的自指计数条款 + memory 里那条「自指计数要停手不追」）。

**规矩 25 复扫（三种形状各跑一遍）**：判据
`grep -rhoE '\.(py|md):[0-9]+' .claude/rules/*.md | wc -l` → **11**；同一族对 `CLAUDE.md` → **4**。
两格与步 C' 交付态**逐字未变**，机制同 A'-3f 与 C'：本步新写的指针一律是路径 / 小节名 /
测试函数名三种形状。裸 `:NNN` 那一族本步命中全部是端口与 `--max-rounds` 一类，非坐标。

**收尾另按 C' 那格立的口径跑了一遍「只看新增行」**，判据
`git diff HEAD -- docs CLAUDE.md README.md .claude src/kb tests | grep -E "^\+" | grep -oE '\.py:[0-9]+|\.md:[0-9]+'`
→ **零命中**；同管道换裸号 `[^A-Za-z0-9_]:[0-9]{2,}` → **3 处**（端口两枚加时区一枚那一族）。
**那 3 处不是本步写下的，而是归因管道本身坏**：`docs/progress.md` 首表把整轮的读数压成**一行一格**，
所以 A'-3f / A'-3g 那两句既有散文（它们各自举了被排除的形状）随我在那一格里追加的一句**整行进入
`+` 侧**。由此得一条新形状，与上面那条不同族：**按行 diff 做「谁写的」归因，在「一格一行」的文件上不成立**——
它报的是「这行被动过」，不是「这句是新的」。同一族债在 A'-3c 已经以别的形状出现过（那条说
「按旧名字扫残留，扫不到那些只提旧对象的句子」），此处是它的反向：**按新行扫新句，扫到旧句**。
处置是不动那两句既有散文（它们是带日期锚的现量，覆掉等于用今天重写昨天的读数），把这条读数登记在这里。

**顺带跑了一判据且它此前从没被当判据用过**：全角括号栈扫描（逐字符 `（` 加一 / `）` 减一，
看末深与最低深）。判据是对本步全部改动文件跑一遍，再对同一批文件 `git show HEAD:` 跑一遍。
**五份末深与最低深逐字与 HEAD 相同**（`rules/acl.md` 与 `rules/http-entry.md`、`CLAUDE.md`、
`docs/progress.md`、本格台账各自是 −1 / 1 / 3 / 2 / 1，最低深除第一份外全是 0）。
读数里有两件事：其一，`docs/progress.md` 那一格回到 **2**，说明第 6 节登记的那笔「插入位置吃掉收尾括号」
已当场补回（它一度是 3）；其二，**HEAD 上本来就带着四枚未闭合**，所以这条扫描在收口那一格之前
**只能作差、不能作绝对门**——「末深为 0」今天不是任何文件的现状。

**本步新立的一条形状（第 6 种）**：**复扫用的判据引用了它自己要数的串**。
本节写了三处这种句子，其中**三处都是写完才发现**：
`grep -rn "Tenant(" src/kb/`（`identity.py` 那句报「2 处」而它自己就是第 3 处）、
`README.md` 那句 `\b\(Tenant\|KnowledgeBase\)(`、
`api/roster.py` 那句 `grep -rn "checked_role" src/`（写「只命中 users.py 一个文件」而它自己
在 `api/roster.py` 里，当场返回两个文件）。
三处的修法是同一个：**把模式写成不匹配自身的形式**（`Tenant[(]`）或**把范围收到引用之外**。
附带一条量具事实：**本机 `grep` 是 ugrep 7.8.4，`Tenant\(` 那种转义写法当场报
`mismatched ( )` 而不是返回 0**——所以「用反斜杠逃开自己」这条常规修法在本仓的 shell 里不成立。
同族还有第二个读数：不带 `-E` 的 `A|B` 交替在 ugrep 上是**字面量**，
打在确实含 `ActorContext` 的 `api/chat.py` 上返回 0，带 `-E` 返回 2（对照格现量，写在
`rules/acl.md`）——**「空」有两种成因而读数相同**，这是规矩 12「回读之后还要判谓词」的命令行版本。

### 4. 变异复验读数（锚点逐字抄在这里，因为脚本住在 `/tmp` 不随提交活下来）

工具是同一条一次性 `mutate.py`：位置参数 `(路径, 旧串, 新串, 期望命中次数)`，命中数不符即拒改。
**「期望命中次数」是这套变异的可信度来源**——不判命中数的批量替换会把锚点漂写当成变异成功，
M1 第一版就是被它救下的（同尾形在 `resolve_user` 也命中一次，`expect=1` 当场拒改，
补上 `cast(User.status, String()) == UserStatus.ACTIVE.value,` 一行才唯一）。

| 代号 | 锚点（被改文件里的原文，逐字） | 改成 | 红在哪一发 | 红话 / 读数 |
|---|---|---|---|---|
| M1（真库） | `cast(User.status, String()) == UserStatus.ACTIVE.value,` + `User.deleted_at.is_(None),` 之后的 `.with_for_update()` | 摘掉锁定读 | B5 + B6 | B6 两发**都落地**（0.019 / 0.018），`survivors` 归零——**范围锁是这一发的全部内容** |
| M2（真库） | `if checked_status in _STOPPING_STATUSES and live_supers == {current.user_id}:` | `== {current.user_id, -1}` | **仅 B6** | 0.019 / 0.025 双落地。**与 M1 分开放才看得出：锁单独不救不可逆那一格，救它的是「锁后重读 + 判」** |
| M3（真库） | `seed.py` 的 `else: user_id = holder[0]` | 重放时也重算散列 | B3 | 重跑前后两串 `scrypt$32768$8$1$…` **盐与摘要全不同**——B3 钉的是「重跑静默换口令」这个运维最恨的形状 |
| M4（真库） | `bootstrap.py` 的 `except SQLAlchemyError:` | `except ZeroDivisionError:` | B2 | **退码仍是 2**（generic `except Exception` 那一支同码），红的是话术：期望「库结构或写入不可用…」实得「引导不可用：OperationalError」。**这是规矩 10 的一个边角：码没被顶替，可诊断信息被顶替了** |
| M-a（替身） | `password_reader: Callable[[str], str] = _read_password_from_tty` | 默认值换成 `input` | `test_the_tty_seam_defaults_to_the_getpass_wrapper` | 默认值身份那一发红 |
| M-b（替身） | `parser.add_argument` 四枚之后**追加**一枚 `--password` | — | `test_no_flag_on_the_entry_accepts_a_password` | **恰好 1 发红**。第一版变异写的是「把必填 `--tenant-slug` 改名成 `--password`」，**19 发红**（argparse 连带炸一片）——那种变异证明不了任何事，改名与追加是两种射程 |
| M-c（替身） | `bootstrap.py` 的 `if first != second:` | `if False:` | `test_mismatched_confirmations_refuse_and_write_nothing` + `test_a_refusal_path_also_keeps_the_sentinel_off_both_streams` | 两发：一发断退码与零写入，一发断哨兵串不上 stdout/stderr |
| M-d（替身） | `seed.py` 的 `role=_SEED_ROLE,` | 整行摘掉 | 5 发红，**含 `test_the_first_user_is_super_admin_by_value_not_by_column_default`** | **而计划点名的 AST「`UserRole.SUPER_ADMIN` 恰一处」不红**（见第 2 节第 6 点） |
| P1（闸） | 只把 `bootstrap.py` 加进仓（含字面 `.commit()`），不动配额表 | — | `test_the_commit_sites_are_exactly_the_three_adjudicated_ones` **和** `test_the_entry_layer_opens_at_most_one_transaction_and_never_rolls_back` | 两道同时红——「新入口只碰一张表」这句在 2026-12-16 是错的 |
| P2（闸） | `users.py` 里临时加一枚第三处 `with_for_update()` 的探针函数 `_probe_third_lock_site` | — | `test_the_module_writes_no_commit_and_locks_only_the_two_named_reads` | 红话 `Extra items in the left set: '_probe_third_lock_site'`——**点名式闸的红话自带函数名，比计数式闸好读** |
| P3（闸） | `docs/api.md` 新写一枚 reason 名单之外的码 | — | **无** | `tests/test_api_docs.py` **14 passed**。那张表按运行时路由树与响应字段名 keyed，**reason 不在它的键集里** |

**P3 是本轮第三条「计划以为有闸而没有」的读数**（前两条：A'-2 的 whoami 泄露闸预判会红而没红、
B' 的永久码闭集闸从筛子外面走）。三格合起来是一条口径：**`docs/api.md` 的字段表有闸、
错误码与 reason 名单没有**——写错那边不会有人知道。已在第 6 节登记为在册缺口，不在本步补。

### 5. 已实测

**跑法**（凭据取法不读 `.env`，见 `rules/environment.md`；口令只打印长度不回显）：
`RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb MYSQL_PASSWORD=<docker inspect 取，24 字符> MYSQL_DATABASE=kb_p7r4 KB_BOOTSTRAP_SUBHEAD_DB=kb_p7r2 uv run pytest tests/test_bootstrap_mysql.py -q --no-cov`

**六发四通**（同一棵交付树上真库连跑四通，逐格读数）：

- **B1 零迁移**：`alembic_version` 前后逐字 `0007_auth_session`；
  面积前后 **`(表, 列, distinct 索引) = (22, 256, 110) → (22, 256, 110)`**。
  那个 110 比 A'-3a 在册的 105 多 5——差额**不是本步加了索引**（本步零 DDL），
  是主栈 `kb_p7r4` 与当年那次读数的库不是同一枚。这里**只主张前后相等**，不主张与历史值可比；
  与历史可比的是**判据形状**（distinct 键 = `表名.索引名`），第 2 节第 10 点讲了它换过一次。
- **B1 量具自测**：把一次 `create table` / `drop table` 塞在两次读数之间 ⇒
  `(22, 256, 110) → (23, 258, 112)`，说明面积那一发真的在数东西。
  **第一版自测是假绿的**：建表与删表都放在 `after` 读数之前，前后仍相等 ⇒ 1 passed。
  修法是 `try/finally` 把断言夹在中间。旧口径下同一发只让索引那一格 +1（新表的两个索引
  在按 `index_name` distinct 的算法里各折掉一半）——**这就是第 2 节第 10 点换量具的直接证据**。
- **B2 schema 未升到 head**：停在 `0006_im_layer_removed` 的库里跑 CLI ⇒ **退 2**、
  `tenant` 行数 0、stderr `库结构或写入不可用：OperationalError；先跑 make migrate 确认已到 head`。
  CLI 自己不跑 alembic（三条理由在 `bootstrap.py` 模块头，摘掉那一支会让 B1 两格恒真）。
- **B3 重跑幂等**：三行零新增、`password_hash` 逐字不变（M3 反过来证明这格不是空断言）。
- **B4 死锁确被打开 + 对照格**：CLI 落下的那枚超管真登录拿到票 → `require_role_admin` 放行 →
  `create_user` 建出一枚 `kb_admin` 并回读；**对照格手工 INSERT 一枚 `kb_admin` 后 `require_role_admin` 拒**。
  两格并排才钉住「解药是那一行的角色值，不是库里有了一行 user」。
- **B5 范围锁的等待形状**：一发持未提交事务数超管、另一发 `_live_super_admin_ids` ⇒
  **四通各等满 `2.02 / 2.02 / 2.02 / 2.01s` 后 `errno=1205`**（`innodb_lock_wait_timeout=2`）。
  计划那句「乙的并发形状（等待 / 死锁 / 双通过）今天未量，真库那一发之前不许在文档里写结论」**到此兑现**。
- **B6 真并发**：四通各落在「一发落地 + 一发 409 `last_super_admin_refused`」，
  耗时 `0.024/0.024`、`0.040/0.040`、`0.018/0.017`、`0.019/0.018`，
  **胜者每通随机翻转**（第 1 通是「停 root」被拒，后三通相反）⇒ 是真竞态而不是参数次序。
  每通 `survivors ≥ 1`。**1213 四通都没出现**——计划预设的「PK → uq 范围 vs uq 范围 → PK 成环」
  这一形状**没量到**，别读成「死锁已排除」（同 AE / V 的裁决口径）。
- **两发手工冒烟**（**这是人工核，不是闸**）：`make bootstrap < /dev/null` 与
  `printf 'x\nx\n' | make bootstrap` 各一发 ⇒ 均退 **2**、话术
  `读不到口令：终端控不住回显，引导不会冒把口令打进日志的风险`，
  跑后 `select id, slug from kb_p7r4.tenant` **仍为空**。这一发同时是 M-a 那条口径的现量证据：
  `GetPassWarning` 那支在非 tty 上**先于 EOFError 命中**，所以计划写的「EOFError ⇒ 退 2」
  在今天不是主路径。
- **一发临时探针（不进仓，跑完即删）**：把 B3 的场景推一格——引导成功后手工把那位超管
  `status` 改成 `disabled` 再跑同一条命令 ⇒ **退 0、`role` 仍是 `super_admin`、`status` 仍是
  `disabled`**。读数原文 `[probe] 重跑退码=0 status=disabled role=super_admin`。
  结论进第 6 节第一格（这条是**新发现的在册缺口**，不是已修项）。

**静态面**：`make type` 绿（`Success: no issues found in 195 source files`；
**盲区照旧**：它只跑 `src/`，本步三份新测试文件不在类型检查射程内——A'-1b 在册同一条）。
`make lint` **中途红过两发，且两发都在本步新写的散文里**（收尾复跑抓到，不是既有债）：
`src/kb/db/models/identity.py` 那段「别改成反斜杠转义」的说明**自己就写了一个反斜杠加括号**，
于是同一行同时撞 W605（docstring 里的非法转义序列——**Python 层面的坏，与 grep 能不能跑无关**）
与 E501（101 > 100 字符）。处置是把那两处字面量换成散文描述（「用反斜杠逃括号那种写法」），
判据 `awk 'length($0)>100' src/kb/db/models/identity.py` **仍报一堆命中，但那不是坏**——
本机 awk 的 `length` 按字节计（A'-3c 已立这条），中文一行三字节，而 ruff 按字符计，
所以行长这一族只能信 `make lint`，不能信 awk。**这一发是本步第 4 条自指形状**：
前三条是「散文举出自己排除的形状 / 自己数出的串」（规矩 25 那一族），
这一条是「**散文举出一个坏写法，自己正用着它**」——量具从 grep 换成了 ruff，
而它抓到的是同一族东西，只是这条通道**没有任何文档闸读它**（`make test` 不含 ruff），
所以它只在收尾复跑 `make lint` 时才出声。
八份名册 + 引导 + 两闸文件点名复跑 **398 passed / 3 warnings / 24.84s**（判据
`uv run pytest tests/test_process_bootstrap.py tests/test_roster_seed.py tests/test_roster_users.py tests/test_roster_departments.py tests/test_roster_memberships.py tests/test_api_roster.py tests/test_app.py tests/test_process_worker.py -q --no-cov`；
398 = 325（第 3 节那六份）+ 两闸文件，**别拿 325 去对 398 读成漏跑**；
warnings 那三枚按三件事引用：这条命令 / 不带 `--cov` / 八份文件范围）。
**本格初量那一发写的是 362，差额 36 没能归因**，两种可复现的候选集合都量不出来：
去掉 `tests/test_roster_seed.py` 那 25 发是 **373**、只跑两闸文件是 **73**（判据同上，
减文件即得）。所以 362 那一发跑的文件集合与今天这八份**不是同一个**，或它测在
`tests/test_roster_users.py` / `tests/test_roster_departments.py` 那 +7 / +7 落地之前
（两文件的 def 数是 73 → 80、36 → 43，判据 `git show HEAD:<路径> | grep -c '^def test_'`
与 `grep -c '^def test_' <路径>`），但**两种都凑不出 36**。
按规矩 10 登记为未归因而不是编一个成因。它能主张的只有一件事：**方向是涨不是跌**
（八份点名里没有哪一发从红转静默），所以它不构成回归证据；
但它同时说明「同一条命令两次读数不同」时的排查次序应当是先核**文件集合**再核代码——
点名式跑法不带 `--collect-only` 时输出的只是一句 `N passed`，
文件集合写错与用例真的少跑**长得一模一样**。

### 6. 未验 / 在册（别读成已做）

- **重跑不能修复「引导账号被停权」**（本步新抓到，第 5 节那发探针是读数）。
  `seed.py` 的重用支只比 `role` 不比 `status`，而同一个函数对**租户**明确判了状态并 409
  （`tenant_not_active`）——**同模块内两处对「复用一格停用的东西」给了相反答案**。
  后果的形状很具体：运维遇到「超管被停、谁也升不回来」时，第二反应是再敲一遍 `make bootstrap`，
  而它回 0，于是一枚看起来修好了、实际仍然 401 的账号被当成「修好了」。
  **本步不修**，两条理由：修它要选「重跑把 status 拉回 active」还是「像租户那样拒」，
  前者等于给 CLI 一条改状态的通路（与口径二「引导不替你改状态」正面冲突），
  后者把运维的恢复手段变成第二枚 409；两案都要连着「改口令与复权通路」一起裁，属独立一格。
  在册的是**先别让它静默**：至少退 0 那一支应当报一句「该账号已停用，引导不会改状态」。
- **「恢复手段是手工写库」到 D' 之后仍为真**，8.3 那句必须保留。乙给的是**不让它发生**，
  不是事后一键修回：没有降档 / 复权 CLI，也没有改口令通路。上一格那条是它的具体后果。
- **限流仍零机制**（B' 在册、本步未动）：引导本身不在请求路径上，但登录那一发的
  0.074s scrypt 成本没变，「界面与进程不得直接暴露公网」这句只写在 CLI 的输出尾注里。
- **部门仍没有改写与删除通路**：D' 落的是深度**上界**（M-2），不是 `PUT /v1/departments/{id}`。
  建错的部门今天仍然改不了名、挪不了父、调不了 `sort_order`。
- **`docs/api.md` 的 reason 名单无闸**（P3 现量）。本步写进去的 `last_super_admin_refused`
  是**人核对齐的**，不是被闸钉住的。补哪一型属收口那格。
- **README 的 session 示例没改**：D' 兑现的是「那一对新库上造不出来的坐标现在造得出来」，
  示例本身仍走 `trusted_headers`，只是补了一行 `make bootstrap` 作前置。
  把整族示例换成 cookie jar 写法属 P8 界面那一格。
- **真库没量的三件**：`DEPARTMENT_MAX_DEPTH` 的边界（纯算术，无方言差，判定是推理不是读数）、
  生产机 scrypt 成本、以及 `bootstrap` 在**真 MySQL 用户权限只有 DML** 时的形状
  （B2 用的是同一个 root 账号，只是把库降到 0006，没测「有表但没 DDL 权」那一格）。
- **`__Host-` cookie 前缀 / CSRF 覆盖面 / pepper 来源 / 级联撤 `acl_grant` / 名册审计 /
  `is_primary` 那列** 一律不因本步变化，逐格口径留在 C' 第 6 节与 8.3。
- **容器里的业务库从三枚变四枚，且 sub-head 那一发复用旧库**：判据
  `docker exec kb-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -e "SHOW DATABASES;"'`
  现量 `kb`（`0001_initial`）/ `kb_p7r2`（`0006_im_layer_removed`）/ `kb_p7r3` / `kb_p7r4`（两枚 `0007_auth_session` = head），
  逐库版本判据 `select version_num from <db>.alembic_version`。**四枚都未删**（删库要用户明说）。
  `kb_p7r4` 是本步新建的 scratch 库，而 B2 那发 sub-head 反例**没有再建一枚**——它读
  `KB_BOOTSTRAP_SUBHEAD_DB`，未配置或与主库同名即 skip，本轮传的是**恰好停在 0006 的 `kb_p7r2`**，
  于是那台库同时背着两个身份：A'-2 的撤销读数本体，与 D'「CLI 不跑 alembic」的反例锚。
  **代价是耦合**：谁将来把 `kb_p7r2` 升到 head，B2 那一发就从红变成 skip，而 skip 是静默的（规矩 24）——
  收口那一格要么给它一枚专用库，要么在 skip 话术里点名「这台库必须在 head 之前」。
  `CLAUDE.md`「容器在册」那格已按追加式补第四枚，「三枚」保留作 12-16 的读数。
- **工作树里有一枚与本步无关的改动**：`.gitignore` 多了一行 `面试.md`（+1 / 0）。
  它是用户自己的条目，**不随 D' 提交**，留在未暂存区。
  **（同日下文：用户确认后单独一发入库，`chore:` 而非并进 D' 那两发——判据
  `git ls-files | grep 面试` 提交前后皆空，所以那行从未被跟踪、当场生效。
  这句按追加式留着，因为它记的是「代理没有替用户决定这行算不算本步的一部分」那一刻的形状。）**
- **`docs/progress.md` 首表那一格另有两枚未闭合的 `（`**（A'-3b 与 A'-3g 两格各一处），
  **HEAD 上同数所以不是本步弄坏的**，但本步在同一条线上追加 D' 那一格时**先撞上过它**：
  追加的位置正好吃掉前一行「名册已交付…」那句的收尾 `）`，当场把未闭合数从 2 抬到 3，
  补回后复跑判据（一份栈扫描：`（` 入栈、`）` 出栈，看栈深）回到 2。
  判据对全部 14 份已改文件跑过一遍，**只有那一格变过且已修**，其余逐字与 HEAD 同深。
  那两枚既有债留给收口那一格的文档闭环（同 A'-3f 登记的 56 行续行债一起）。

**留给后面（只点名，各带一条现量判据，本步一律不动）**：

| 格子 | 今日现量与判据 | 为什么不由 D' 顺手做 |
|---|---|---|
| 级联撤 `acl_grant` | `grep -rn 'add_grant\|revoke_grant' src/kb/services/roster/ src/kb/processes/` → **0**；名册侧结构封死（users 那枚 AST 闸把两支列进禁用集） | 裁决未下（C' 明确没裁），且它撞的是「判据只住在 `services/acl`」这条硬规矩 |
| pepper 来源 | `grep -rn "digest_pii" src/` → **4 处且全在 `core/crypto.py` 自己那份文件里**（含它 docstring 那句自述）⇒ 仍零消费者 | 名册不收 PII 列，C' 已否证「属 C' 一并判」；有资格定它的人是「真要写那四列的人」 |
| 名册审计 | `grep -rn "audit" src/kb/services/roster/` → **4 处命中全是自述，零发射**；`audit_log.target_type` 冻结成 `"session"` | 补它要一枚迁移（放开那列），与本步「零迁移」是两件事 |
| 部门改名 / 挪父 / 删除 | `grep -n "router.put\|router.delete" src/kb/api/roster.py` → **只两行且都是 users**（`/v1/users/{user_id}`、`/v1/users/{user_id}/departments`），七枚端点里部门侧只有建与读 | D' 落的是深度**上界**，不是移动通路；挪父要重算整棵子树的闭包，是独立一格 |
| 限流 | `grep -rlni "rate_limit\|limiter\|throttle" src/kb/api/` → **0**（全仓 14 处命中逐条读全部属 `llm/` 上游熔断那一族与 `probe_*`） | 用户裁决本轮不落机制；登录那发的 scrypt 成本自 B' 起在册 |
| `__Host-` 前缀 | `grep -rn "__Host-" src/` → **1 处**且命中在 `api/auth.py` 那句「不带是判定不是遗漏」 | 加了当场弄坏默认的本机 http 冒烟 |
| CSRF 覆盖面 | `grep -rn "_require_csrf" src/` → **3 处 = 一处 docstring + 一枚 def + 一枚调用**，全在 `api/auth.py`（登出那一发）；带 cookie 的其余写端（roster 七枚、chat 流式）**不判它** | 与 `SameSite=Lax` 是否够用是同一个裁决，属界面那一格（P8）一起判 |
| 改口令 / 复权通路 | `grep -n "add_argument" src/kb/processes/bootstrap.py` → **4 枚旗标**，没有 `--role`、没有 `--password`、没有「修复模式」 | 见第 6 节第一格：修它要先裁「重跑拉回 active」还是「像租户那样拒」 |
| 补第二枚超管 | 同上（旗标集合逐字对拍由 `tests/test_process_bootstrap.py` 钉着） | 与升档模式同族，而升档要读角色闸、CLI 今天不 import `services/acl`（判据见 `rules/acl.md`） |
| 口令复杂度 / 复用检查 | 长度判据全仓一处：`grep -rn "password_length_issue(" src/` 现量 4 枚（一枚 def + 两枚调用 + docstring 自述一句），加 `--exclude=credentials.py` 是 **2**；`grep -rni "pwned\|common_password\|dictionary" src/` → **0** | C' 立了「判据只许一处」这条，加第二份策略就是自漂 |

### 7. 文档闭环落点

按「谁管哪一层」分派，与 C' 同一套（同一件事不在三处各写一遍）：

- **`CLAUDE.md`**：规矩 2（写者名单从三份到四份、冷启动那两段的追加式改口）、
  规矩 5（提交点从「HTTP 侧恰好两处」加限定：第三住在入口层、不在 HTTP 侧，
  配额表键集已扩、改它就是重新裁决）、规矩 19（注册期那道闸的兑现方到货）、
  现状段新增 D' 那一格与 `grep -rn bootstrap src/` 两代数字。
- **`.claude/rules/acl.md`**：canonical 在「最后一个超管」那一节（判据、reason 码、
  两代锁定读点名的裁决）与构造点判据的 2026-12-17 复跑（含那条否定读数：
  `seed.py` 全走 ORM 构造器，所以量具对它**看得见**——「漏内容」是那一张表的属性不是本包的属性）；
  另两处「候选名单里有 D' 的 CLI」在本步**划掉那枚**（CLI 到货了但它不调这两支）。
- **`.claude/rules/http-entry.md`**：入口层第三处提交点进配额表那一节；
  `make bootstrap` 不能从管道跑这件事归在那里而不是 README。
- **`docs/api.md`**：`PUT /v1/users/{user_id}` 的失败表新增 `last_super_admin_refused`（32/4）。
- **`README.md`**：命令表 `make bootstrap` 一行、能力表两行改口、边界那一节两段追加式、
  session 冒烟块补 `-1.` 那一发前置、构造点判据换形状的注（含 ugrep 那条量具事实）。
- **`src/` 的 docstring / 注释**：`processes/__init__.py`（追加式，保留「整段在甲下为假」那一代措辞）、
  `core/credentials.py`、`core/db_sync.py`、`services/auth/__init__.py`、`db/models/identity.py`、
  `api/roster.py`（第 2 节第 7 点那条假注释）、`services/roster/{__init__,users,departments,memberships}.py`。
- **提交之后那一遍回扫抓到本步自己写下的四句假话，全部按追加式改口而不是删掉**：
  ①`CLAUDE.md` 规矩 2 那格「已交付的是替身级 + 待量的真库那一格…未跑之前不许引用为已验」、
  ②现状段 D' 那格「真库那一格未跑」、③同段后面「**真库那一格未跑**（`tests/test_bootstrap_mysql.py` 默认 skip）」
  ——三句都在**文档闭环跑在真库六发之前**那一刻为真，而第 5 节的读数落地之后就成了假话，
  它们随 `feat:` 那一发进了历史。
  ①与③的改口方式是**在原句后面挂一句**「写于跑真库之前，同日已否证」并把 B4 / B5 的形状抄在旁边，
  **原句留在场**（它是「闭环与读数谁先谁后」这个次序问题的证据本体）；
  **②是改写而不是追加**：它那半句「仍未交付的是收口两档串链」保留，「以及 D' 自己的真库那一格」
  换成了否证块——**三句里只做到两句原句留存，这一点写出来，别把「追加式」当成三句都做到了**。
  ④「容器在册：三枚业务库」同族——判据复跑出第四枚 `kb_p7r4`（第 6 节那一格）。
  **由此得一条给收口那一格的次序要求**：真库读数跑完之后，文档面必须再回扫一遍
  「未跑 / 待量 / 默认 skip」那一族措辞
  （判据 `grep -n "真库那一格未跑\|待量的真库" CLAUDE.md docs/progress.md README.md`
  **已跑，现量 2 处命中**：规矩 2 那一格与现状段后面那一格，各带着一句已挂上的否证注；
  ②不在射程内是因为它的原句被改写掉了，不是因为它没问题。
  **这条 BRE 交替不带 `-E` 也能用**，与 A'-3f 那条「裸 `A|B` 在 ugrep 上是字面量」不冲突——
  反斜杠竖线是 BRE 的合法交替，坏的是不加反斜杠那一形），
  否则「先写口径后取读数」会在同一格里把两代读数叠成一句自相矛盾的话。
  **本步的提交顺序是它的一个成因**：`feat:` 那一发把文档面与代码同批提了，真库读数其实已经在手上（第 5 节），
  但当时没回头改这三句——**「同批提交」不等于「同批复核」**。
- **README 能力表那一行改准**：原写「替身级新增 55 发」，而第 3 节那张表的口径是 **+69 collected**
  （55 发在两份新文件、14 发加在存量两份）。**55 本身不算假**——它带了判据且判据只圈那两份文件——
  但它会让读表的人把「本步新增」读成 55。这是「计数带了判据仍可能误导」的一发：
  判据说的是它量的东西，不是读者以为它量的东西。
- **未做且登记为偏离的**：四处同改的口径统一（`identity_source` 三档那句在
  `README` / `CLAUDE` / `rules/http-entry` 各有一份，收口时一次对齐），
  以及 `docs/progress.md` 首表 P7 那一格的续行债（A'-3f 登记的 56 行，仍留给收口）。
  **这句的主语在 2026-12-17 步 F' 被现量否证，按追加式改口**：那 56 行**不在首表**，住在
  「历史轮索引」那张表里，且分属 P6 三轮 / 四轮 / 五轮三格（分解 6 / 31 / 19，判据两条
  `awk '/^\| 轮 \| 一句话/,/^$/' docs/progress.md | grep -cv '^|'` 与逐行起点定位）。
  上面那句是 D' 当时的读数，保留它才看得见**「计数带了判据仍会写错主语」**这一族：
  数是对的（56）、判据是对的（同一条 awk），坏的是把它安到首表 P7 那一格上——而它自己在
  同文件 A'-3f 那一格（本台账「步 A'-3f 的读数」第 6 节）明明写对了归属，**两格隔着 1900 行说了相反的事**。
  教训不是「写的时候要查前文」，而是**归属这类断言也要带判据**：`56 行`带得上，「首表那一格」没带。
  F' 兑现这笔债：表内物理行 **71 → 16**、续行 **56 → 0**。
  **「并线没吃掉内容」的证明不能拿 `wc -l` 或 `wc -c` 当判据**（前者是这次动作本身要改的量，
  后者在这里等于被删掉的换行数 56，看着精确其实什么都没证）——可复现的那条是把
  `git show HEAD:docs/progress.md` 的表区按同一条规则（非 `|` 行并入前一行）在内存里并一遍，
  再与交付树逐行比字符串：**15 行共有列全等**，唯一新增的是 P7 二轮那一行。
  这是本仓「并线类改动要按内容而不是按行数验收」的一发先例。

## 步 E' 的读数（2026-12-17，两档端到端串链 + 两笔量具债 + 三批复跑）

**证据层级：替身级 + 四样齐真依赖（真 MySQL 8.4 / 真 RustFS 1.0.7 / 真 Milvus v2.6.8 standalone /
真百炼 embedding）跑在一枚一次性隔离栈上的读数**。**零 `src/` 改动**、零迁移（head 仍是
`0007_auth_session`）、零新配置项（因此**本步不需要用户重跑 `make env-example`**）、零新依赖。

本步兑现的是两格各自在册的那句等待：B' 的「起真进程 → 登录拿 cookie → 召回一篇文档 →
登出后立刻召不回」，与 C' 的「CLI 建第一个管理员 → 登录拿 cookie → 建部门树 → 授权 →
召回得到那篇文档」。**这条链第一次在同一次运行里同时可见**——A'-1 ~ D' 那十三格各有替身级与
真库读数，但没有一格把引导、会话、名册、四跳、授权、召回、停权撤销串在**同一份判据**上。
判据只有一份（住两档共用的支持件），读数分两栏报（规矩 24）。

### 1. 已交付 / 已真跑 两栏

| 格子 | 交付 | 验到哪一层 |
|---|---|---|
| 链的共用判据 | `tests/roster_flow_support.py`（729 行）：链的字面身份、七支对外动作形状、`run_chain` 驱动器（**只走位、一条结论都不下**）、三处刻意不 import 生产常量的客户端字面量 | 两档同 import |
| 库面窄读 | `tests/roster_flow_reads.py`（235 行）：十二枚「只取列 + 枚举走 CAST」的读端（规矩 11） | 两档同 import |
| Lite 那台世界 | `tests/roster_flow_world.py`（273 行）：夹具 + 本档四枚量具；`tmp_path` 下每发一份自己的库文件，teardown 是 `engine.dispose()` | 替身级 |
| **Lite 档** | `tests/test_roster_flow.py`（781 行，**8 发**）——**判据的建档处**，注释厚 | 交付前跑绿，**台账落笔后又复跑一通**：`uv run pytest tests/test_roster_flow.py -q --no-cov -W "always::ResourceWarning"` ⇒ **8 passed / 13.31s**；把同一通的输出交给 `grep -c` 数 `unclosed database` ⇒ **0 枚**（**显式开旗标**才量得到，默认配置下这类警告本就不显示）。**本文件早前几通的秒数没有落盘，因此不按数组引用**——规矩 24 那条「秒数只能现量」在这里的自照形状 |
| **真栈档** | `tests/test_roster_flow_server.py`（673 行，**4 发**，前三发与 Lite 一一对位、第四发本档独有） | **四样齐隔离栈三通**：首通 `1 failed, 3 passed / 32.90s`（撞出一条字面量读数，见第 2 节第 5 点），改字面量后 **4 passed / 28.41s** 与 **4 passed / 27.06s** |
| 量具债一（dispose） | `roster_support._OPEN_ENGINES` 登记表 + `dispose_open_engines()` + `tests/conftest.py` 一枚 autouse | 机制自测 **11 passed**（`tests/test_roster_support.py`，237 行）+ warnings 现量（第 3 节） |
| 量具债二（双重身份） | `tests/test_bootstrap_mysql.py` 的 `KB_BOOTSTRAP_SUBHEAD_DB` 话术点名「跑在 `kb_p7r2` 上，它会随双流复跑而变」 | 该文件复跑 **6 passed / 5.67s**（`kb_p7r4` 主库 + `kb_p7r2` 停在 0006 那发） |
| 复跑项·双流 | `tests/test_migrations_mysql.py` 六发 | 主栈 `kb-mysql` 的 `kb_p7r3` 上 **6 passed / 4.26s** |
| 复跑项·L1 字面量 | `tests/test_mainline_stack_server.py` 四发**在四样齐的隔离栈上复跑**（在册那句「别读成 L1 已复核」在此兑现） | **4 passed / 11.40s**，字面量逐条现量（第 5 节） |

`wc -l tests/roster_flow_*.py tests/test_roster_flow*.py tests/test_roster_support.py` 是本表行数的判据；
六份新文件**最大 781 行**，全部落在本仓「单文件最大 800 行」以内（没有一份靠删注释压下去）。

### 2. 与计划逐条偏离（全量，不是摘录）

计划写在 2026-12-17 凌晨，落代码与起栈时每一条都撞到了字面。逐条列，因为下一位读者需要知道
**计划的哪一半没被兑现、哪一半被现量推翻**。

1. **计划事实 3（cookie jar）被实现否证**。计划写「两档都用 `TestClient(app, base_url="https://…")`
   + 真 cookie jar」。落地是 **https 仍在场，但票一律从原始 `Set-Cookie` 头取、不走 jar**——
   登出与撤销都会把 cookie 置成 `Max-Age=0`，jar 里那张票在这些点上**已经没了**，而服务端对
   「没带票 / 票查无 / 票已撤 / 票过期」**逐字同句**（B' 那条六支同句的口径），于是
   「jar 帮我们带回票」与「我们拿着一枚死票再打一次」在 jar 上同形——**计划要证的那件事恰好是
   jar 会替我们抹掉的那件事**。`base_url` 因此只负责「链不跑在 http 上」这个形状。
   这条与本仓「预判与现量相反」那一族同形（A'-2 的 whoami 闸、B' 的「必红」闸）。
2. **支撑面从一份切成三份文件**。计划只写 `roster_flow_support.py` 一份；落地是
   support / reads / world 三份，切法按**坏法是不是同族**而不是按行数平均（窄读全是规矩 11 那一族，
   Lite 世界只在 Lite 有意义）。动因有两件：一份写到八发用例后越过 800 行上限；
   以及「两档共用说什么、不共用怎么量」那条 AD 纪律需要一处放档位无关的动作、一处放档位专属的量具。
3. **拆分当场炸出一发跨文件才存在的坑**，且它最初被写成了推理：夹具搬进 `roster_flow_world.py` 后
   只 import 那两枚夹具名，八发用例**一起红在 `fixture 'settings' not found`**（全部 error 在
   setup 期——**是 error 不是 failure**，红话里没有产品断言可看）。
   **同一种坏法两个范围两个数**（台账落笔后现量，判据都是「摘掉 import 表里那一行 `settings,`」
   再跑，跑完按 sha256 校验还原）：整份文件不加 `-x` ⇒ **`8 errors in 9.41s`**；
   单发 nodeid 加 `-x`（M10 那发）⇒ **`1 error in 2.45s`**。
   **两个数都对，差别只在范围**，与第 3 节第 5 条那三个 warnings 数是同一条纪律的另一次发作：
   跨范围比它就是比一套没定义的口径。
   机制：pytest 解析夹具依赖按**消费方模块**的注册表说话，不按定义方模块。第二发用例
   （`test_the_imported_fixtures_are_live_in_this_module`）因此不测产品，测本文件的 import 表。
   `empty_index` 另有**第二种坏法而且不红**：漏掉它，autouse 的生效范围失效，每发从上一发残留的
   索引行起步，最先炸到的恰好是「撤权后召得回」那一发，红话指向权限层。
4. **计划那句「`sp.wipe` 圈不住名册世界，清理件必须自带那八张的谓词」被源码否证**。
   `mainline_stack_support.wipe` 的表集合**不是写死的**——它取 `Base.metadata` 里带 `tenant_id` 列的
   全部表按依赖序倒着删，再把 `tenant` 单独删掉；本链那八张全带该列（2026-12-17 现量，脚本逐表问
   `'tenant_id' in cols`）。所以第四发从「自带谓词」改成**钉住这个射程**：它挡的是未来某张名册表
   **漏加 `tenant_id`** 那一种坏法。**但那个射程在真库上比字面窄，窄的那一半是 FK 级联给的**：
   跳过 `user_session` 一发**照旧绿**（`models/auth.py` 那张表声明 `ondelete="CASCADE"`，
   删 `user` 时 InnoDB 把会话行带走），跳过 `knowledge_base` 一发当场红
   （`assert {0, 1} == {0}`，`wipe` 漏了这些表）——两枚同形变异的相反读数见第 4 节 S4 / S5。
   **Lite 档没有这一发的对照**：它不走 `wipe`，所以这条不对称只在真栈档成立，
   不许顺着「SQLite 不开外键」推出一句 Lite 读数来。
5. **真栈首通红在一枚我写死的会话行数上**：清理件那发断 `before["user_session"] == 1`，
   现量是 **2**（链上 root 与 alice 各持一枚现役票是阶段 5 的设计，不是泄漏）。
   这是**测量而不是修 bug**：字面值按现量改成 2，并把「谁在这台世界里登过录」写清是清理件射程的
   **前置**，不是清理件自己的属性。**Lite 档同发同数**，所以它不是档位差，是我第一版把「一发登录」
   当成了链的起点。
6. **阶段 2 那两个数（部门 5 / 闭包 11）按计划要「现量后钉」**。两档现量**同为 11**，
   推理与既有闭包写入口径没有出入，所以**字面值一字未动**——那条「若现量不同就上报而不是改成
   实际值」的纪律没被触发，但它今天有了对象。支持件里那句「尚未现量」在跑绿之后成了假话，
   本步收尾时改口（见第 5 节最后一条）。
7. **归属替换的请求体是裸数组**，不是 `{"department_ids": [...]}`——那是本仓七枚名册写端里唯一一枚
   「顶层就是一个列表」的体（`api/roster.py` 那枚 `Body(max_length=…)` 单参数）。包一层键恒
   422 `validation_failed`，而红话是 `Input should be a valid list`，**读起来像 id 类型不对而不是
   体外面多包了一层**。链上第一次真发这个体时撞到的就是它；判据与用例已在 `tests/test_api_roster.py`。
8. **手种 `knowledge_base` 那一行交出的 id 走重新按 slug 回读**，不用 `kb.id`：`flush()` 之后那个值是
   SQLAlchemy 的 autoincrement 回填，属「自己刚写的内存值」（规矩 12 在入口层那条的同一族）。
   本仓已有两处按这个口径写，这里不另立形状。
9. **计划那句「阶段 9 的 PUT 与在飞的四跳可能撞 `document ↔ document_version` 外键父锁」没发生**，
   因为链在发那一支写之前 `drain` 已把作业跑完。**冻结时点因此没挪**，也就不需要步 AD 那次
   「挪到委托之前」的处置。**这句不许读成「死锁已排除」**——本轮只写判据、不量交错（AD / AE 同一裁决）。
10. **计划说 `make type` 只跑 `src/` ⇒ 新测试文件不在射程**：兑现。读数
    `mypy` ⇒ `Success: no issues found in 195 source files`（195 是 `src/` 的文件数，
    六份新 `tests/` 文件一份都不在里面）。登记而不补开关。
11. **四条预判会红的闸全部给读数，无一红**（第 5 节第 6 项）：`test_api_docs.py` 14 passed、
    `test_job_chain_closed.py` 12 passed、`test_app.py` 23 passed、`test_process_worker.py` 50 passed。
    链不注册路由、不新增 kind、不新增提交点，所以「不红」是**判定**而不是运气。
12. **`ruff format --check src/ tests/` 现量 9 份文件未格式化，全部是存量**（`git stash` 到 HEAD 上同样红）。
    `make lint` 与 `make type` 都在自己那条命令内是绿的，所以这 9 份不进本步验收，登记为在册债。
13. **计划预告的 dispose 新暴露面没出现**（「若某发用例红，那是它一直在偷偷用已释放的引擎」）：
    登记表加上 autouse 之后三通全绿，没有一发用例依赖已 dispose 的引擎。
    **但残留警告的归因换了主人**（第 3 节第 4 条），那是同一条纪律的另一半。
14. **计划里那份「一次性凭据不落盘」的做法比字面更硬**：`/tmp/kbp7e1_creds.sh`（umask 077 + `chmod 600`）
    存随机生成的 root/app 口令与 S3 AK/SK，脚本只印 `${#VAR}` 长度；**百炼 key 不在里面**——
    它只在仓的 `.env` 里由宿主进程的 `Settings` 读（`.env` 对代理禁读禁写，本步一次都没读它）。
    跑完 `rm -P` 并验不在场。**第一次直接 `make up-local-stack` 红在 compose 插值**：仓内 `.env` 把
    `MYSQL_PASSWORD` / `S3_ACCESS_KEY` / `S3_SECRET_KEY` 留成空值、且没有 `MYSQL_ROOT_PASSWORD`，
    而 `${VAR:?…}` 对**空串同样触发**——「模板里有这一行」不等于「有值」。

### 3. 计数对账

**交付基线两通（第九、第十通，2026-12-17）**：`make test-cov` ⇒
**5926 passed / 0 failed / 25 skipped / 98%（TOTAL 15392 句缺 351）/ 99 warnings / 183.77s**，
同棵树上第二通**逐字相同**只有秒数 **186.21s**；`--collect-only` 复量 **5926 tests collected**（判据
`uv run pytest --collect-only -q --no-cov | tail -1`）。
**基线引用起点是 D' 那通的 5907 / 0 / 24 / 98%（15392 / 351）**。账四条：

1. **passed +19 == collected +19**。+19 的来源表：

| 来源 | 发数 | 判据 |
|---|---|---|
| `tests/test_roster_flow.py` | 8 | `grep -c '^def test_'`；与 collected 同数（无参数化） |
| `tests/test_roster_support.py` | 11 | 同上 |
| `tests/test_roster_flow_server.py` | **0**（collected） | 模块级 skip ⇒ 又撞规矩 24「模块级 skip 不进 collected」；`grep -c '^def test_'` 那份文件是 4 |
| 合计 | +19 | 而 `grep -c '^def test_'` 三份相加是 **23**，**差额 4 恰是真栈档那四发** |

   skip **24 → 25** 的 +1 就是那四发的整文件跳过；`5926 − 5926 = 0` 推不出 skip 枚数（同 B' / C' / D' 那条）。
2. **TOTAL 15392 句缺 351 与 D' 逐字相同**，因为 `--cov=src/kb` 的语句集合只含 `src/`，
   而**本步零 `src/` 改动**。这是「改了 `tests/` 一千多行而覆盖率分母一字不动」的第一发正面读数——
   它**不是**「测试不算覆盖率」，而是那条 `--cov` 的范围本来就不含测试。
3. **独占性按 D' 立的新判据量**：两通各在窗口前后取一次 `git status --short` 快照再 `diff`，
   **两次输出都为空、各 11 行**（5 份 tracked 改动 + 6 份新增）。`/tmp` 不随提交活下来，
   所以判据是「重跑同样的前后对照」而不是「去看那两个文件」。
4. **warnings 按三件事引用**（`make test-cov` / 带 `--cov` / 全库）⇒ 本两通 **99 枚**；
   D' 那通 321、C' 那组 257 / 257 / 268 / 268。它继续随通次漂，**跌到 99 不是归零成就**
   （本步确实把一笔产地关掉了，但同一族在别的夹具还有货，见下条）。
   **其中 `ResourceWarning: unclosed database` 剩 34 枚 / 7 份文件**，判据：
   取 `make test-cov` 输出里 warnings 摘要块，按每条警告上方的 `tests/<文件>` 头归组
   （`grep -B3 "unclosed database" <log> | grep -oE '^tests/[a-z_]+\.py' | sort | uniq -c`）
   ⇒ acl_role_gates 12 / agent_facts 10 / health 6 / indexing_chunks 2 / workers_claim 2 /
   roster_users 1 / api_acl 1。**无一份是 E' 新建文件**；那枚 `roster_users` 属 C' 存量文件
   （E' 只改过它两处 docstring）。
5. **dispose 那笔债的账要按范围分开读，三个数互不相等**（规矩 24 的 warnings 口径第一次被
   「修好了的东西」自己触发）：C' 在册那份逐文件读数是 **79 / 38 / 34 / 0**（四份名册替身级档），
   本步复跑同一判据 ⇒ **0 / 0 / 0 / 0**；四份**合跑**在册是 171，本步复跑三通 ⇒ **1 / 1 / 1**
   （**改完第一次跑时读到的是 0**）；全库合跑那两通 34 枚。
   **那 1 枚不能归因**：它的落点是 `collections/__init__.py` 里一次 tuple 构造，
   traceback **不带任何测试文件名**——按创建点归因在这里失效，这正是本仓已立那句
   「ResourceWarning 归因按 GC 时机不按创建点」的正面读数。
   **所以三条子结论**：①「`roster_support` 造引擎从不交还」这一族**已关掉**（单文件四通各归零）；
   ②合跑那一枚是**范围属性**（单文件相加 0、合跑 1、全库 34），拿 0 去对 1 读成回归是本轮最便宜的错；
   ③**不主张归零**，剩下的 34 枚产地在别的夹具，属独立一格（第 6 节）。
6. **tracked footprint**（判据 `git diff HEAD --numstat -- tests/`；本段文字自己那份不进表——规矩 25 的
   自指计数条款 + memory 那条「自指计数要停手不追」）：`conftest.py +32 / −0`、
   `roster_support.py +60 / −1`、`test_bootstrap_mysql.py +20 / −4`、`test_roster_users.py +7 / −3`、
   `test_roster_memberships.py +4 / −2`，合计 **+123 / −10**（五份 tracked 文件 + 六份新增 =
   `git status --short` 的 **11 行**，与第 3 节第 3 条那两个空 diff 快照同行数；
   **本段文字落笔后同一判据是 12 行**，多出的那一行是台账自己——正是「自指计数不进表」要防的那个形状）。
   **这一格初稿写错过一次，写在这里而不是悄悄改掉**：初稿逐份写着「+61 / −1」「+24 / −3」「+10 / −2」
   一类，而那些数是 `git diff HEAD --stat` 的**改动总行数**（插入与删除相加后只剩一个数），
   我却把它摆成了「插入 / 删除」两列的样子——**`--stat` 根本不给这个分解**。
   核对方式是把同五份文件的 `--stat` 数与 `--numstat` 两列并排列出来：61 = 60+1、24 = 20+4、
   10 = 7+3、6 = 4+2、32 = 32+0，**五份全中**，所以坏在单位而不坏在数本身。
   **命令写了而单位抄错**，与 A'-3f 那条「`awk length` 在本机按字节计却写作『字符』」是同一发形状
   （判据成立、单位名坏）。合计那个 +123 / −10 两代读法都对——相加看不出差别，
   这正是它当时没被发现的机制。
   **`src/` 与 `docs/` 之外零 tracked 改动**（判据 `git diff HEAD --name-only -- src/` 为空）。
7. **规矩 25 三形状复扫**（本步新增的 11 份测试文件一起跑）：
   `.py:NN` / `.md:NN` 两族在全部 11 份文件里 **0 命中**；裸冒号那一族命中 2 枚而两处都是
   **端口号**（环回地址后跟隔离栈映射出来的端口，以及 Milvus 的原生端口），不是坐标。
   本段刻意不复举那两个字面串——规矩 25 那条「复扫用的散文自己不许举一个被排除的形状」
   在 B' 拿到过读数（为说明「命中全是端口」而写出 host 加冒号加端口的形状，
   会让那条 grep 抓到它自己要排除的东西），这里不复犯。`rules/**` 仍 **11** / `CLAUDE.md` 仍 **4**
   （本步没碰这两处）。**第四种合法写法又长了几处**：判据
   `grep -rhoE '[a-z_/]+\.py:[A-Za-z_]+' tests/test_roster_flow*.py tests/roster_flow_*.py tests/test_roster_support.py`
   现量 **7 处**（`services/auth/sessions.py:CSRF_HEADER_NAME`、`src/kb/db/models/auth.py:UserSession` 一类）
   ——冒号后跟标识符，同一条 `.py:[0-9]` 判据结构上抓不到它，与 C' 登记那一族同形。

### 4. 变异复验读数（Lite 十发 + 真栈五发，锚点逐字抄在这里，因为脚本住在 `/tmp` 不随提交活下来）

**先写清量具的范围**，否则这张表会被读成比它实际证的更多：
`/tmp/mut_e.py` 那十发是**按 nodeid 单发跑**（`pytest <file>::<case> -x --tb=line`），
所以每发的读数是「**该红的那一发真的红**」，**不是**「没有别的行为它一起红」——
汇总行的 `N failed / M passed` 被脚本的抓行规则滤掉了（只留含 `Error` / `assert` / 绝对路径的行），
这是「量具按形状漏内容」在本步自己脚本里的一发复现。特异性因此另跑了一遍（下面 F1~F4）。

**Lite 档 M1~M10（退码逐发为 1，全部当场还原并校验 sha256）**：

| 代号 | 改的通路 | 红话逐字 |
|---|---|---|
| M1 摘掉授权那一支的并入（`services/acl/principals.py` 里那句两集合取并，改成只取主体集那一支） | `services/acl/principals.py` | `显式授权没落库`；`assert ('department', '2') in (('department', '3'), ('user', '2'))` |
| M2 全员档兜底混进每一篇 | `services/acl/principals.py` | `市场召得回：祖先链或授权范围放宽了，而那正是事实一（acl_level 恒为 department）要避开的形状`；`assert frozenset({1}) == frozenset()` |
| M3 查询侧不再沿祖先链展开 | `services/retrieval/principals.py` | `bob 召不回：祖先链或显式授权没起作用，而 HTTP 面回的是 200`；`assert 1 in frozenset()` |
| M4 停权那一刻不撤现役票 | `services/roster/users.py` | `停权那一发没撤销现役票（B' 那句在册改口没落地）`；`assert None is not None` |
| M5 登出变成空操作 | `api/auth.py` | `登出那一发没真撤掉票`；`assert False is True` |
| M6 摘掉最后一枚超管那一支 | `services/roster/users.py` | `最后一枚超管被停了：200 {"…","status":"disabled","sessions_still_active":0}`；`assert 200 == 409` |
| M7 撤权不派 ACL 作业 | `services/acl/grants.py` | `撤权那一轮跑的不是预期序列：[]`；`assert [] == ['acl_recompute']` |
| M8 角色进了主体计算 | `services/retrieval/principals.py` | `给一个看不见的人升角色让他看见了：管理员档位开了旁路（硬规矩 2：无「管理员调试绕过」路径进生产）`；`assert {1} == set()` |
| M9 import 表漏掉 autouse 夹具 | `tests/test_roster_flow.py` 的 import 表 | `夹具链没 import 全，缺：['empty_index']`（红在 `test_the_imported_fixtures_are_live_in_this_module`） |
| M10 import 表漏掉夹具的依赖 | 同上（摘 `settings,` 一行） | **`1 error in 2.45s`**：`fixture 'settings' not found`，错误行指向 `roster_flow_world.py` 的夹具形参——**是 error 不是 failure** |

**特异性那一半（F1~F4，整份 Lite 文件跑，判据 `python3 /tmp/mut_e2.py`）**：

| 代号 | 变异（同 M） | 读数 | 红名单 |
|---|---|---|---|
| F1 摘授权并集 | 同 M1 | 退码 1 / **5 failed, 3 passed** | 主链、兄弟子树、停权、撤权版本号、角色不变 —— 五发 |
| F2 停权不撤票 | 同 M4 | 退码 1 / **2 failed, 6 passed** | 停权那发，**加**「最后一枚超管」那发，逐字 `撤销原因不对：((None, None),)` |
| F3 撤权不派作业 | 同 M7 | 退码 1 / **1 failed, 7 passed** | 只有版本号那一发 |
| F4 登出空操作 | 同 M5 | 退码 1 / **1 failed, 7 passed** | 只有登出那一发 |

**F2 的第二发红不是误伤**：那发的对照格（先建第二枚超管、此时停第一枚必须放行）本来就在读会话行，
所以「撤票真的发生」这件事被**两发共用**。它的红话逐字（单发跑、`--tb=line` 现量）：
`AssertionError: 撤销原因不对：((None, None),)` 与下一行 `assert [None] == ['disabled']`
——两枚 `None` 是「撤销人与撤销时间都没写」，正是撤票那一句被短路后的形状。
F1 一次红五发是同一件事的反面——链的判据主体压在授权并集上，摘掉它没有一发能独活。
**这两行是本档最有用的读数：它们说的是重叠面积，不是「测试够不够」**。

**F1~F4 在台账落笔后整批复跑一遍，四行退码、四行汇总、四份红名单逐字复现**
（判据同一条 `python3 /tmp/mut_e2.py`，跑完 `git diff HEAD --stat -- src/` 为空 ⇒ 四份 `src/` 文件
都按 sha256 还原成功）。**这一遍不是重复劳动，是把「变异复验」与「复现」分开记账**：
第一轮证的是「改坏会红」，第二轮证的是「红名单不是撞运气撞出来的」；秒数那一列
（14.53 / 13.31 / 12.73 / 12.70s）**按规矩 24 只作现量记录，不与第一轮那几个数相比**。

**真栈档 S1~S5（四样齐的隔离栈上跑）**：

| 代号（改的通路） | 退码 | 汇总行 | 红话逐字 |
|---|---|---|---|
| S1 摘授权并集（`services/acl/principals.py`） | 退码 1 | `1 failed in 12.98s` | `授权没同步进索引`；`assert 'department:2' in frozenset({'department:3', 'user:2'})`（红在 `test_the_bootstrap_admin_walks_the_chain_on_real_dependencies`） |
| S2 停权不撤票（`services/roster/users.py`） | 退码 1 | `1 failed in 12.93s` | `停权那一发没撤销现役票（B' 那句在册改口没落地）`；`assert None is not None`（红在 `test_stopping_a_user_on_real_mysql_revokes_the_live_ticket_and_the_boundary_is_401`） |
| S3 撤权不派作业（`services/acl/grants.py`） | 退码 1 | `1 failed in 34.56s` | `撤权那轮跑的不是预期序列：[]`；`assert [] == ['acl_recompute']`（红在 `test_the_grant_revocation_restores_the_acl_version_on_a_real_standalone`） |
| S4 清理件跳过 `user_session` | **0** | **1 passed in 9.34s** | **无红，等价变异**（红名单空）：真 InnoDB 的 `ondelete="CASCADE"` 把会话行随 `user` 一起带走——**数据库替我方兜的那一半**；那一发是 `test_the_shared_wipe_reaches_every_roster_table_the_chain_writes`，与 S5 同一发 |
| S5 清理件跳过 `knowledge_base`（无父行兜底） | 退码 1 | `1 failed in 9.04s` | `wipe 漏了这些表：{'knowledge_base': 1}`；`assert {0, 1} == {0}`（红在 `test_the_shared_wipe_reaches_every_roster_table_the_chain_writes`） |

**两档变异的可重跑成本不同，判据因此不能同写一条**：Lite 那十四发只需
`python3 /tmp/mut_e2.py`（不带 `-x` 的整份文件跑，秒级）；S 系列五发**必须先起四样齐的隔离栈**
（`make up-local-stack` + 凭据注入，见第 5 节第 1 项），且第四、五发落在清理件那一发上，
它的红与绿取决于「这台库里 `user_session` 的父行有没有级联」——**栈拆了就复现不出来**，
所以 S 系列那五发的读数属「一次性隔离栈上的量具」，引用时要带这一句范围。

**S4 是本步最贵的一发读数**：同一种坏法（清理件漏一张表）在真库上**绿**，因为级联兜住了；
另一种（没有父行的 `knowledge_base`）**红**。所以第四发的准确射程是
「漏加 `tenant_id` **且没有级联父行**」，不是「全部漏表」。
**S4 与 Lite 档那条 FK 前提（`test_roster_support.py` 钉的 `PRAGMA foreign_keys` 回 0）是同一件事的两侧**：
替身级造不出级联，真库造得出——**两档不能互为见证**，这条口径进 `rules/acl.md` / `http-entry.md` 的落点见第 7 节。

### 5. 已实测

1. **起栈前后各一份现量**（前份落 `/tmp/kbp7e1_pre.txt`，`/tmp` 不随提交活下来，判据是重跑）：
   六件容器全 `healthy` —— `kbp7e1-{mysql,redis,rustfs}` 与 `kbp7e1-srv-{standalone,etcd,rustfs}`，
   镜像 `mysql:8.4` / `redis:7-alpine` / `rustfs/rustfs:1.0.7` / `milvusdb/milvus:v2.6.8` / `coreos/etcd:v3.5.18`
   （前缀 `docker.m.daocloud.io/`，见 memory 那条 Docker Hub 不可达）；网络两件
   （`kbp7e1_default`、`kbp7e1-srv-net`）、卷六件。**同一次快照里主栈 `kb-*` 三件与另一 worktree 的
   `kbrj-*` 三件在场且一字未动**。隔离栈的 MySQL 里只有 `kb`（`0007_auth_session` = head），
   **没有碰主栈那四枚业务库，也不建也不删任何库**。
2. **真依赖三批全绿**：串链四发（第 1 节）、`test_mainline_stack_server.py` 四发 11.40s、
   双流六发 4.26s、bootstrap 六发 5.67s。mainline 那一跑把冻结字面量逐条现量：
   领取序 `['parse', 'acl_recompute', 'chunk', 'embed', 'index', 'acl_recompute']`、
   整链墙钟 1.902s、分块 11 行 / 批大小 2 / 上游 RPC 约 6 次 / 估算 token 368、
   声明维度 1024 / 模型 `qwen3.7-text-embedding`、IR 三值同为 2053 字节
   （库里记 / 真对象 / 重算）、multipart 框架开销 274 字节（请求体 1457 − 正文 1183）、
   集合 `l1stack_mainline` / 桶 `kb-documents`、`rejected` 两行的真库读回
   （`BadZipFile` 与 `ChunkNothingToIndexError`）、空队后 pending 0、越界 `kb_id` 直调受理层回
   `NotFoundError / 知识库不存在`。**在册那句「别读成 L1 已复核」在此兑现。**
3. **链上三处关键现量**：
   ①`acl_version` 三个数一起印——加前 `218466489697344960`、授权后 `681422028536625345`、
   撤后 `218466489697344960`（**逐字回到加前那个数**，步 S 的判据第一次跑在真 standalone 的
   `Strong` 读下；「版本号是内容指纹而不是自增计数器」因此不是从「回到」那一格推出来的——
   只印那一格看不出中间动过）。
   ②清理件的删前/删后 dict：删前 `{user: 2, department: 2, department_closure: 3,
   department_membership: 2, user_session: 2, knowledge_base: 1, acl_grant: 0, document_acl: 0}`、
   删后八张**全 0**。
   ③真 embedding 的召回：四发里 `POST /v1/search` 各发耗时 461.65 / 473.15 / 643.89 / 679.30 / 765.13 /
   1223.31ms（**秒数只现量，不当常数**），命中判定不判 top-1（真向量与 `StubEmbedder` 的次序不可比，
   那是档位差不是回归）。
4. **拆栈表（照 P6 那两张的字段）**：容器 / 网络 / 卷 三项拆后**各 0 行**；
   **例外一件**：`kbp7e1-srv-net` 在 `make down-local-stack` 之后**存活**，因为 up 时我显式传了
   `KB_MILVUS_NETWORK=kbp7e1-srv-net` 而 down 那条命令不带该变量，compose 按
   `${KB_MILVUS_NETWORK:-kb}` 解析成 `kb`，于是打印 `Network kb  No resource found to remove`
   并把真名那张留在场 ⇒ 手工 `docker network rm` 收掉。**登记两条**：
   其一，**若 `KB_MILVUS_NETWORK` 根本不传，那张网络的真名就是不带前缀的 `kb`**，
   「按前缀 grep 查残留」这一族判据会**结构性看不见**它（本轮靠显式命名才没漏）；
   其二，`down-local-stack` 的两条 compose 命令都带 `-` 前缀，**插值失败被吞掉**——
   与「取凭据不需要读 `.env` 那一族」同形，落点写进 `rules/environment.md`（第 7 节）。
   主栈 `kb-*` 与 `kbrj-*` 全程未动；scratch 库 `kb_p7r2` / `kb_p7r3` / `kb_p7r4` **一字未删**（删库要用户明说）。
5. **临时凭据文件 `rm -P` 并验不在场**（`ls /tmp/kbp7e1_creds.sh` 报不存在）；
   脚本与日志里从未出现口令值，只有 `${#VAR}` 长度（`ROOT=24 APP=20 AK=10 SK=40`）。
   **本格落笔后同批 `rm -P` 掉本步全部 `/tmp` 产物**（起栈脚本与日志、flow server 三通日志、
   mainline / 双流 / bootstrap 复跑日志、两份 `git status` 快照、变异脚本 `mut_e.py` 与
   `mut_e1_server.py` 与 `mut_e2.py` 及其读数文件、本格的抽取副本）——
   **口径已逐字抄进本格，脚本本身按本仓惯例不随提交活下来**（A'-3f 立的：`/tmp` 里的脚本不随提交活下来，
   而规矩 25 要求计数自带判据，所以判据写在散文里而不是写在脚本里）。
   `D'` 那批 `/tmp` 产物（`mutate.py`，10:43 一枚）**不在本步射程**，留给它自己所属的格次处置。
6. **四条预判闸的读数**（同批复跑，判据
   `uv run pytest tests/test_api_docs.py tests/test_job_chain_closed.py tests/test_app.py tests/test_process_worker.py tests/test_env_example.py -q --no-cov`
   ⇒ **142 passed**）：api_docs 14 / job_chain_closed 12 / app 23 / process_worker 50 / env_example 43。
   逐文件单跑也各绿（api_docs 那一发 5.12s 带 2 枚 warning）。
7. **门禁三件**：`make lint` 形状（`ruff check tests/ src/`）⇒ `All checks passed!`；
   `mypy` ⇒ `Success: no issues found in 195 source files`；`ruff format --check src/ tests/` ⇒
   9 份**存量**文件未格式化（HEAD 上同数，非本步引入，登记为在册）。
8. **本步自抓的两处散文假话，都在提交前改掉而不是留给下一位**：
   ①`tests/test_roster_support.py` 模块头那句「台账 M7 / M8 两发变异读数的成立前提是……」
   **是引错的**——M7 是一发等价变异（0 failed / 113 passed，钉的是分支不是函数体），
   M8 反方向才四发红，两发都不是那条 FK 前提的锚；真正的锚是台账「步 C' 的读数」8.1 那一行（甲-1）。
   同一条误引在 `conftest.py` 那份 docstring 里也钉了改口，两处指针指同一行。
   ②`tests/roster_flow_support.py` 那句「这两个数是推的，**尚未现量**」在两档跑绿后成假话，
   已改成「已现量，两档同为 11，字面值一字未动」。
   **回扫判据**（D' 立的次序要求）：`grep -c "尚未\|待量\|未跑\|未现量\|未复跑" <文件>` 对上面 11 份
   逐个跑，现量只剩 **1 处**且为真（`roster_support.py` 那句「本模块开出、**尚未交还**的引擎」——
   它说的是登记表自身的语义，不是待办；其余十份各 **0**，判据是逐文件计数而非相加，相加会把
   命中位置读丢）。
   **但那条判据写进本格之后，本格自己被同一串抓到 4 次**（判据同一条换目标文件为本台账）——
   引一句被排除的形状就会抓到它自己要排除的东西，这是「判据自污染」在本仓的**第五发**，
   形状与 A'-1b 的 ENUM 取值序、C' 的 Core 侧 `insert()`、C' 复核的 `dispatch_acl_change` 裸名、
   D' 的 `bootstrap` 计数各不同：**前四发坏在量具的谓词上，这一发坏在判据被抄进散文这个动作本身**。
   处置不是删掉那 4 处（它们是改口的证据本体，删了就没人知道改过什么），而是**规定这条回扫的
   目标集合只含 `tests/`，不含台账**，并把它写进 F' 的措辞回扫项（第 7 节）。
9. **本窗口另抓到一份活文档被写坏一次**：`docs/progress/p7-round2.md` 第 6 行一度带上
   `、/` 前缀（非本步计划动作，落点在基线快照之后），`git checkout --` 还原；
   它与 15:48 那份快照里 `docs/progress/p6-round5.md` 的多空行同族——**都是本轮自己弄的，不是环境**。
   登记而不静默丢弃：这两发的意义是「文档面在测量窗口内也会漂」，而最终那两通的快照已不含它们。
10. **合跑对账（+19 那笔账的第二枚独立量具）**：变异批次与回扫全部跑完之后，
    `uv run pytest tests/test_roster_flow.py tests/test_roster_support.py -q --no-cov`
    ⇒ **19 passed / 14.93s**，与基线那一通 `5907 → 5926` 的 +19 独立对上（一个是全库计数、
    一个是两文件合跑，两套量具同数）。同批 `uv run ruff check src/ tests/` ⇒ `All checks passed!`，
    且 `git diff HEAD --stat -- src/` 为空——**四份 `src/` 文件在十发 Lite + 五发真栈变异之后
    回到交付态**，这是变异脚本的还原校验之外再一次按 git 说话。

### 6. 未验 / 在册（本步射程外，逐条点名归属）

- **链只走到 `POST /v1/search`，不走到 `POST /v1/chat/stream`**。是范围不是遗漏：问答那一跳依赖
  档位名，而生产默认档位在当前凭据上恒回 403（`rules/model-access.md`），挂进收口链会把
  「名册与会话串通了」和「账号有没有该模型权限」混成一团。若 P8 要「登录后问一题」，那格自己承担档位名。
- **真栈不做并发交错**：只写判据、不量交错（AD / AE 同一裁决）。**别读成「死锁已排除」**。
- `knowledge_base` 的写端仍未交付（本链手种那一行），`label` / `label_assignment` 仍零写者——
  两格一起进 P8 首格（`identity_source` 之外名册与库面的第一条真通路）。
- 全库那 34 枚 `unclosed database` 的产地（`test_health` / `test_agent_facts` /
  `test_acl_role_gates` 等七份文件）本步不碰；**合跑残留的那 1 枚连主人都不明**（第 3 节第 5 条），
  归「warnings 一族整体收口」而不是某一格。
- `make bootstrap` 的非 tty 结构性限制不变：链上是**注入 `password_reader=` 跑真 `main()`**，
  不是真 tty；tty 本身只在 D' 的人工冒烟里量过。
- **autoincrement id 跨轮增长**：CLI 报「租户 12 部门 50 用户 50」一类是**当前那台库的累计值**，
  不是链的属性，所以两档一律回读 id 再往下传，不钉号段。
- `docker/milvus.yml` 的 `name: ${KB_MILVUS_NETWORK:-kb}` 与 `make down-local-stack` 的 `-` 前缀
  两条组合缺陷在册（第 5 节第 4 项），修法是给 down 传同一个变量或让默认名带前缀——**属独立一格**。
- `rules/environment.md` 那句只列 `S3_ACCESS_KEY` / `S3_SECRET_KEY` 的 `${VAR:?…}` 名单不完整：
  判据 `grep -rn ':?' docker-compose.yml docker/*.yml` 现量 **8 处 / 5 枚名字**
  （另三枚是 `MYSQL_ROOT_PASSWORD` / `MYSQL_PASSWORD` / `MILVUS_IMAGE`），落点在第 7 节。
- `ruff format --check` 那 9 份存量债；`test_migrations.py` 行数超限；README 零闸；
  DRIFT 那族；级联撤 `acl_grant` 的裁决；pepper 来源；名册审计；部门改名/挪父/删除通路；
  `acl_level` 改档通路；改口令与复权；限流；`__Host-`；CSRF——**全部属独立一格或要用户明说**，
  本步未动。

### 7. 文档闭环落点（全部属步 F'，本步不预先改口径）

- 四处轮次状态词一次改齐（台账标题与步表、`docs/progress.md` 索引格、`CLAUDE.md` 现状段、
  `README.md` 阶段表 P7 行）——**本格的读数落地让「第二轮已交付到 E'」成为事实，那四句因此要重写**。
- `rules/http-entry.md` 的「加一枚端点的连带」清单 12 与 7 算不通，按**旗标式**判据裁；
  `identity_source` 三档的 canonical 对齐（README 内两份抄本）。
- 被后续步骤否证的在册计数回扫：至少「`grep -rln roster_support tests/` → 恰好四份」今天是 **6 份**，
  以及本步新否证的两句（`sp.wipe` 的射程、计划事实 3 的 cookie jar）。
  **（那句「今天是 6 份」是本格早先的读数，F' 复跑后是三种形状：裸名 10 / 真 import 8 / 自身 1。
  本格当时只复跑到 D' 添的那两份就停了笔，没再往下数 E' 自己添的 `test_roster_support` 与
  `conftest`——**写读数的那一步正是让读数变旧的那一步**，同上一条 C' 格正面对照。
  分解、三条命令与「合计数变了而子断言一字未动」那一课现在写在「步 C' 的读数」第 8 节末尾那条 F' 复跑里，
  本格不重复抄，只在此挂指针。）**
- 本步新增的两条会静默的口径进 rules：**级联掩盖**（S4 绿 / S5 红 ⇒ 清理件的射程在真库上比字面窄，
  两档不能互为见证）与**夹具依赖链要连同形参一起 import**（M9 / M10 两种坏法，后者不红）。
- 网络名与 `:?` 名单那两条进 `rules/environment.md`。
- `docs/progress.md` 历史轮索引表新增 P7 第二轮那一行 + 那张表 56 行续行债 +
  台账里我自己那句「首表 P7 那一格」的**主语错**（按追加式改口）。
- 规矩 25 三形状复扫（本步已跑一次，收口时复跑）；「未跑 / 待量 / 默认 skip」族措辞的回扫
  **目标集合要写明只含 `tests/` 与 `src/`，不含台账自己**（本格第 5 节第 8 项那第五发读数）；
  开 P8 首格册 `docs/progress/p8-round1.md`，在册项至少点名第 6 节那一串。

---

## 步 F' 的读数（2026-12-17，整轮文档闭环 + P8 开册）

计划八项全部落地，落地形状是**一份新册 + 十份活文档改口**。先例是 P6 步 AF（零行为改动的文档闭环
单列一格）与本文件步 A'-3a ~ A'-3g（纯文档面不重跑全量的那族口径），但**本格不能沿那族口径**——
理由写在第 2 节第 1 条。

### 1. 已交付 / 已真跑 两栏

**已交付（本步 footprint，判据 `git diff HEAD --numstat`，取数是「本格落笔那一刻」而不是提交那一刻）**：

| 面 | 文件 | 增量 | 性质 |
|---|---|---|---|
| rules | `.claude/rules/acl.md` | +10 | 名册写端那节的 E' / F' 下文 |
| rules | `.claude/rules/environment.md` | +26 | 网络名前缀 + 必填插值名单两条追加 |
| rules | `.claude/rules/evaluation.md` | +48 | 级联掩盖、夹具形参、服务端欠账两处点名 |
| rules | `.claude/rules/http-entry.md` | +32 / −1 | 「加一枚端点的连带」清单裁决 + 会话族回扫 |
| 根文档 | `CLAUDE.md` | 登记时 +60 起 → 收尾复量 **+82 / −9** | 现状段轮次状态词、规矩 25 分解、库面改口 |
| 根文档 | `README.md` | 登记时 +15 起 → 收尾复量 **+19 / −4** | 阶段表 P7 行、P8 那格的 Vue 裁定 |
| 契约 | `docs/api.md` | +26 / −3 | 两格在册债 + `identity_source` 的 `session` 行改口 |
| 索引 | `docs/progress.md` | +13 / −61 | 新增 P7 二轮与 P8 两行、压掉 56 行续行债 |
| 台账 | `docs/progress/p7-round2.md` | 本格一路在涨：**+332 → +406**（`−4` 不变），**落笔时的现量**；那张表写在台账里，所以改表本身又会把它推高一格——**不追平**，交付时面上的数以重跑判据为准（沿革见步 C' 第 7 节那条七次重取阶梯，它自己就止于「第六次与第五次之间只隔着把读数写进文档这一个动作」）；**它自己就是上面那 369 行差额的主要来源** | 标题 / 步表 / 闸表 / B'、C' 格的复跑段 + 本格 |
| 新册 | `docs/progress/p8-round1.md` | 新建，行数 **197 → 236 → 241**（第四代见第 3 节），bullet / 复选框两代都是 **41 / 29**，最长行 **147** 字节 | 六组在册项 + 界面本体 |
| `src/` | `processes/bootstrap.py` | +6（重排前 +5） | **只有 docstring**：D' 那两句的同日下文 |
| `tests/` | `test_mainline_stack_server.py` / `test_migrations_mysql.py` / `test_roster_flow.py` | +5 / +5 / +3 −1（前两枚重排前各 +4） | **只有 docstring**：E' 复跑的兑现说明 |
| `tests/` | `test_server_gate.py` | +10 / −2（重排前 +9） | 三份 docstring **+ 一枚字面量补录** |

**这行的准确说法是「零行为改动」而不是「零 `src/` 零 `tests/`」**——登记时的原话是后者，
被本步自己的 `git diff --numstat` 否证（1 处 `src/` + 4 处 `tests/`）。它不是「当时为真后来过期」，
而是**同一次未提交的编辑里就写错了**，所以处置是直接改口而不是按追加式保留：
待办行与闸表 F' 那行都留了一句说明。**本轮第七类自我否证，也是第一次否证同一格里刚写下的自己**。

**表里那三行「重排前 +N」不是笔误而是同一份改动的两次读数**：为了修第 3 节末那四处 `E501`，
四行中文各断成两行，于是 `src/` 与 `tests/` 的加行各涨 1。
**这条机制不是本步新发现的，是步 C' 复核那一波已经登记过的**（那格的原文：
`wc -l` 量物理行、lint 的 `E501` 判的也是物理行，两者共用同一个自由度量，
所以「先写行数、后跑 lint」在本仓**不可能**保住那个数——当时是测试文件 1307 → 1311）。
本步是**同一机制在文档面 footprint 表上的第二次现场**，且这次它改的是本格自己引用的那张表：
先按 `--numstat` 写完表、再跑 `make lint`、表里三个数当场过期。**处方**：
footprint 表的读数必须在 `make lint` **之后**取，而不是在「内容写完」之后取。
反过来说它**不动** coverage 的语句集合（第 3 节末那五项逐字相同就是这一句的证据）。

**已真跑（本步只跑与文档面相邻的闸）**：

- `uv run pytest tests/test_api_docs.py tests/test_parsing_markdown.py tests/test_server_gate.py
  tests/test_env_example.py -q --no-cov` → **141 passed / 2 warnings / 5.70s**（四文件合跑。
  两条 warning 是 starlette 的 per-request `cookies=` 弃用话术，产地唯一：
  判据 `grep -rln 'cookies=' tests/*.py` → **1 份文件**（`tests/test_api_docs.py`，形状属步 B' 那族），
  **本步未新增**——这句先前写成「与 E' 那几发同源」是**归因错**，被那条判据否证）。
- `EXPECTED_SERVER_MODULES` 补录的**变异复验**：把 `tests/test_roster_flow_server.py` 改名成
  `*.disabled` 再跑 `tests/test_server_gate.py` → **1 failed / 31 passed**，红话
  `assert 'test_roster_flow_server.py' in [...]`（`test_every_server_module_routes_through_the_shared_gate`），
  随后逐字改回并验在场。
- 全量 `make test-cov` 独占那一通见第 3 节末（**它是本步最后跑的量，写在本格其余部分之后**）。

### 2. 与计划逐条偏离（全量，不是摘录）

1. **计划八项的字面落点**：①四处状态词 → 实改**五处**（标题、步表、闸表、`progress.md` 索引行、
   `CLAUDE.md` 现状段 + `README.md` 阶段表；台账标题与步表按步 Y 那条算同一处，本格登记一个新口径：
   **标题的状态词落后了两格而不是一步**，因为 D' 与 E' 各改正文都没回来动它）；
   ②`progress.md` 索引行 + 56 行续行债 + 主语错改口 → 三项都落，续行债第 5 节给复跑数；
   ③在册计数回扫 → 落 6 组（第 5 节），其中**「带判据命令仍过期」的正面对照**是本格最硬的一发；
   ④`identity_source` canonical 对齐 + 「未跑 / 待量 / 默认 skip」族回扫 → 落 `rules/http-entry.md`
   与 `docs/api.md` 的 `session` 行（那句「不是 401」是本轮第二次改这一行）；
   ⑤清单 12 与 7 → 判**保持七件**、把机制写死成**旗标式行首锚**（canonical 在
   `rules/http-entry.md`「名册写端一族」之前那节）；⑥`docs/api.md` 两格债 → reason **不补闸**（裁决挂
   P8 D 组）、示例端口**继续挂账但换成可复现判据**；⑦规矩 25 三形状 → 第 4 节；⑧P8 开册 → 新册。
2. **计划说「纯文档面所以不必重跑全量」这一族沿用的前提在本步不成立**：A'-3a ~ A'-3g 那五格
   零 `src/` 零 `tests/`，所以 5471 那个数是**复现**；本步动了 `tests/test_server_gate.py` 的
   **一枚参与断言的字面量**，`make test` 射程因此包含它。裁决：本步**跑全量**，且不沿用「文档面免跑」那条。
3. **计划第 8 项只要求点名 `knowledge_base` 写端**，落的是**六组在册项**（A 通路缺口 / B 安全面 /
   C 未裁裁决 / D 量具与门禁债 / E 运维环境 / F 并发族）+ 界面本体一节。开册不是排期这条守住了：
   每格只有名字 + 登记方 + 一条判据 + 现量或「待跑」，**零步序、零百分比、零端点总数**（步 Z 口径）。
4. **计划没要求动 `test_server_gate.py`**：那是 E' 两处登记都没做的一笔（台账 E' 第 3 节与 rules 那张
   对照表），F' 一并补，见第 1 节「已真跑」那条变异复验。**结构断言早就覆盖了它，缺的是反方向那一半**——
   「删掉要看得见」这半是静默的。
5. **`:?` 名单被本步重测**：E' 第 6 节那句「现量 8 处 / 5 枚名字」按它自己写的判据**不可复现**——
   见第 5 节第 1 条。
6. **计划之外多裁了一件事**：用户 2026-12-17 补一句「P8 的 web 用 Vue 框架」。它落在第 8 项的
   「界面本体」里（三条前提 → 两裁两未裁），并顺带**否证本册开册时那句「是否与 API 同进程托管没有裁定」**
   的一半：把**同源**（早是裁决，`README.md` 阶段表 P8 那格）与**同进程**（仍未裁）混成了一件事。
   落点三处：新册末节、`README.md` 那段、`CLAUDE.md` 现状段，真值只写在新册，另两处挂指针。

### 3. 计数对账

- 本格与三处回扫全部落在 markdown 侧，**`src/kb` 的行集合一字未动**（唯一 `src/` 改动是 docstring，
  而 docstring 内部加减行不改 coverage 的 AST 起始行集合——机制与在册那句相同）。
  所以**预期是「计数不换」而不是「计数涨」**，实际读数在第 3 节末。
- `docs/progress.md` 的 numstat **+13 / −61**：净减 48 行。续行债**现量是 56 → 0**（判据两条同形：
  `python3` 块扫描器分别从「历史轮索引」表头扫到空行、统计不以 `|` 开头的非空行，
  HEAD 副本与当前树各跑一次），且那 56 行**全部集中在同一张表**——不是分散在多张表里。
  **本格初稿写的是「56 行里有 45 行在本文件被压平，另 11 行属表头重复行」**，那是一个**没有判据的分解**，
  复跑扫描器时当场否证：表只有一张、债只有一个来源。登记机制比那个数要紧——
  「净减 48」与「压掉 56」之间有 8 行差额，那是改写索引格本身新增的行，不是漏算。
- 新册最后一次复量 **241 行 / 41 个 bullet / 29 枚复选框 / 最长行 147 字节 / 表格续行 0**（判据五条：
  `wc -l < docs/progress/p8-round1.md`、`grep -c '^- ' 同一文件`、
  `grep -c '^- \[ \] ' 同一文件`、
  `awk '{ if (length($0) > m) m = length($0) } END { print m }'`（该条在本机按**字节**计，
  单位名坏这件事已由步 A'-3b 在册，此处沿用不另立）、以及第 5 节第 5 条那份块扫描器）。
  **初稿写的是「197 行 / 41 个 bullet」，那是在 Vue 裁定之前的一次读数**：行数四代是
  **197 → 224 → 236 → 241**，44 行增量按顺序来自——Vue 那一句及其带出的三笔新债
  （前端产物零基础、部署形态耦合、`__Host-` 在开发端口不可用）、本步收尾补登记的 **DRIFT 那一格**
  （第 8 节）、以及 D 组那条 `ruff format` 债补的**复量名单**（下面第 6 节末条）。
  bullet 三读是 **41 → 40 → 41**：中间那个 40 正是 DRIFT 落册**之前**的一次读数，
  不是谁数错——**同一份未提交的册在同一步里被量了四次得到四个行数**，这是「基线数要独占」那条口径
  在文档面上的等价物：**读数必须带它属于哪一刻**，否则「40 还是 41」读起来像谁数错了。
  另外 **bullet 数与复选框数不同形**（41 对 29）：按 `## ` 切节现量，
  **六组在册项里普通 bullet 是 0**，那 12 枚全住在三节非清单里——「这份册是什么、不是什么」3 枚、
  「界面本体」6 枚、「开册时明确不写的东西」3 枚（判据是一段 `python3` 分组计数器，
  同时数 `^- [ ] ` 与 `^- `，口径抄在这里因为脚本不随提交活下来）。
  所以**在册项枚数是 29 而不是 41**，别拿 `grep -c '^- '` 顶它；反过来也别拿 29 当「本册共几行清单」。
  另：该册此刻仍是 **untracked**（`git status --short` 给 `??`），所以它既不进 numstat 账、
  也不进 `-U0` 那条新增行账——上面那句「+13 / −61」只属 `docs/progress.md` 一份，
  本步 footprint 里另有十三份 tracked 文件各列在第 1 节那张表上。
**基线数（本步独占那一通，跑在文档编辑之后，登记为口径偏离见第 7 节）**：

```
make test-cov   → 5926 passed / 0 failed / 25 skipped / 99 warnings / 184.06s (0:03:04)
uv run coverage report | tail -2                     → TOTAL 15392 句 缺 351 = 98%
uv run pytest --collect-only -q --no-cov | tail -1   → 5926 tests collected in 3.97s
```

- **与 E' 那一通逐字相同到最后一个字段，只有秒数不同**（E' 是 5926 / 0 / 25 / 98% / 15392 缺 351 /
  99 warnings / **183.77s**，本通 **184.06s**）。这是本轮第一次两通之间**连 warnings 都相同**——
  所以「它必随通次漂」那句**口径要收窄成「常漂、但不保证漂」**：
  把它读成「每通必换一个数」是同一条错误口径的反方向。
  **「第一次」这个词在这里带不了全仓范围**——本格初稿写的正是「本轮第一次两通之间连 warnings 都相同」，
  而被 C' 那格在册的读数当场否证：同一棵树连跑四通是 **257 / 257 / 268 / 268**，
  两两相同早就出现过。成立的那半是**跨树**这一维：**E' 交付态与 F' 交付态是两棵不同的树**
  （中间隔着四份 rules、三份根文档、一册新台账、四行 `src/` docstring 与四处 docstring 重排），
  而 warnings 在两棵树之间逐字相同——此前每一次相同都发生在同一棵树内部。
  这仍然不构成「文档面不影响 warnings」的因果结论，只构成「它也不保证随改动漂」。
- `collected == passed` 而 skip 有 25 枚，再次是「模块级 skip 不进 collected」那口径的一发正读数
  （5926 − 5926 = 0 推不出 skip）。**本通没跑 `-rs`**，所以不主张 skip 明细的行数——
  那一族「枚数与明细行数不同形」（21 枚对 20 行）的读数属 A'-3e，不在此复述也不在此顶替。
- **语句集合 15392 与 D' 第八通逐字相同**，而 D' → E' → F' 三格合计新增了两份 `src/` 模块、
  一份支持件、五份测试文件——差额为零的原因是 `--cov=src/kb` 只量 `src/kb`，
  E' / F' 的 `tests/` 改动结构上不进这个分母，`src/` 侧只动了 docstring。
  **这正是「别用 98% 当『改动没写好』的判据」那格的反面对照**：它同样不能当「改动够好」的判据，
  因为对这个分母而言本步等于什么都没做。
- **独占性按 C' 第六通那条新判据量**：窗口前后各取一次 `git status --short` 快照（各 **15 行**）再
  `diff` → **输出为空**。判据逐字：`git status --short > /tmp/fp_before.txt`（跑前）、
  `git status --short > /tmp/fp_after.txt && diff /tmp/fp_before.txt /tmp/fp_after.txt`（跑后）。
- **本通之前另修了四处 `E501`**（`make lint` 在收尾复跑时报 4 errors：`src/kb/processes/bootstrap.py`、
  `tests/test_mainline_stack_server.py`、`tests/test_migrations_mysql.py`、`tests/test_server_gate.py`
  各一行超长）。**四处全是本步新写的散文**，不是既有债：判据是拿那四行的句面逐条
  `git show HEAD:<文件> | grep -cF -- '<句面>'` → **四个 0**。重排后 `make lint` 与 `make type` 双绿
  （mypy `Success: no issues found in 195 source files`）。
  这一族坑在本轮**按格点名是第四次**（步 C' 复核那波六处、步 D' 收尾两处、A'-3f 的行长整改，
  本步四处——枚数各自在册于那三格，此处不重述也不合计，因为「合计」在这条上没有判据）。
  机制是**中文按字宽计**：`ruff` 的 100 列对 CJK 一行写到 50 字左右就会炸，
  而按「看着不像超行」的直觉排版必然越界——**写中文 docstring 时先跑 `make lint` 再落笔**。
  **同批还量到一发量具矛盾，比那四行更要紧**：我先用
  `awk '{ if (length($0)>m) m=length($0) } END { print m }'` 比 HEAD 与工作树的最长行，
  四个文件**逐字相同**（145 / 142 / 132 / 141），于是当场读成「长行不是我新增的」——
  而按句面 grep HEAD 的结论正好相反。原因是**那把 awk 在本机量字节、`ruff` 量字宽**
  （字节口径已由步 A'-3b 在册），两个单位下「谁最长」可以是两行不同的行，
  所以「最长行没变」根本推不出「超长行没新增」。**验一条 lint 结论只能用 lint 自己或逐句比对，
  不能换一把量长度单位的尺。**
  顺带兑现「docstring 换行不动基线」那条机制的**直接证据第二发**：重排前后
  passed / 语句 / 缺行 / 覆盖率 / warnings 五项逐字相同，只有秒数换。

### 4. 规矩 25 三形状复扫（本步最后一次）

**绝对数**（与 CLAUDE.md 在册那格逐字相同，说明本步**没有添一处**新坐标）：

```
grep -rhoE '\.(py|md):[0-9]+' .claude/rules/*.md | wc -l   → 11
grep -rhoE '\.(py|md):[0-9]+' CLAUDE.md          | wc -l   → 4
```

**分解（本步第一次把 11 枚逐条读完并分族，旧格只给了合计数）**：

- `rules/**` 那 11 枚 = **9 枚第四族（vendor）** + **2 枚第五族（关于行号的行号）**。
  第四族点名：`fastapi/dependencies/utils.py`、`sqlalchemy/dialects/mysql/base.py` ×2、
  `sqlalchemy/dialects/mysql/enumerated.py` ×2、`sqlalchemy/sql/sqltypes.py`、
  `pdfplumber/table.py`、`alembic/ddl/impl.py`、`sqlalchemy/orm/loading.py`；
  第五族是 `rules/http-entry.md` 那句剥未兑现出处时复举的两枚**已判掉的坏坐标**（一枚指对外契约、
  一枚指阶段表；坐标本身不复举——复举就落进本节的射程，见下面第 6 条）；每次复扫固定长两枚假阳性，
  按族登记不清零。
  **本格初稿曾在那句里逐字写出过那两个坐标，于是「本轮台账 shape-one 现量 0」当场被自己否证**
  （判据 `grep -oE '\.(py|md):[0-9]+' docs/progress/p7-round2.md | tail -2` 当时抓到它们）。
  处置是**改措辞不改结论**：换成「一枚指对外契约、一枚指阶段表」这种不带数字的说法，
  那两枚坏坐标仍然可定位（`rules/http-entry.md` 里那条就是它自己的原话），而本台账回到 0。
  这是「复扫用的散文自己不许举一个被排除的形状」那口径**在本仓第一次由我自己违反**。
  **仓内活指针 0 枚**。
- `CLAUDE.md` 那 4 枚**全属第四族**（三枚 `enumerated.py` 同一坐标、一枚 openai 的 `_base_client.py`），
  即 **`CLAUDE.md` 的仓内活指针也是 0**。
- 其余活文档 shape-one 现量：`README.md` **0**、`docs/api.md` **0**、`docs/progress.md` **0**、
  本轮台账 **0**、新册 **0**。
- **新增行扫描（本步真正的验收）**：`git diff HEAD -U0` 取 `^+` 去掉 `+++`，
  这一条**三代读数并列**：登记时 **322 行** → 本格改口途中 **613 行** → 这三格最后一次落笔 **691 行**。
  差额不是步骤差，是**同一次未提交的编辑里我自己又写了 369 行**（Vue 裁定、本格的几处自否证改口、
  DRIFT 补登记、基线那一段）。**这正是本仓那条自指计数口径的适用现场**：
  「本步新增多少行」这种数在提交前必然过期，所以写的是**判据 + 已知会漂**，不再往下追平
  （追第三次就会长出第四次）。真正承重的是**两个 0**：
  shape-one 三代都是 **0 枚**；裸 `:[0-9]{3,}` 三代分别是 **5 / 7 / 7 枚**，逐条读完
  **全是端口（8000 / 8010 / 9001）与那句被否证的旧假端口，零行号**。
  **那两个数只在「加行」这一档成立，判据要连着范围一起读**：
  `git diff HEAD -U0 -- docs CLAUDE.md README.md .claude | grep '^+' | grep -v '^+++'`
  再过 `grep -oE ':[0-9]{3,}' | sort | uniq -c` → 终版 **8000×3 / 8010×2 / 9001×2 共 7 枚**；
  而**整份台账**同一条（去掉 `-U0` 管道）是 **26 枚**，多出的 19 枚里 16 枚仍是端口，
  另 3 枚是 `tokens_input` / `latency_ms` / `acl_version` 那一族 **JSON 示例键值**（键值不逐字复举——
  **本格初稿把它们的字面形态写了进去，于是自己给「加行」那一档添了两枚假命中，是判据自污染第七发**；
  处置照 A'-3c 那条：改措辞不改判据），且它们逐条住在步 C' 第 6 节那段「登记这类假阳性本身」的散文里
  （判据 `grep -nE ':[0-9]{3,}' docs/progress/p7-round2.md | grep -vE ':(8000|8010|9001)'` → 2 行）。
  所以「裸冒号命中全是端口」这句的准确射程是**加行那一档**，不是整份文件——
  与 warnings 那条「同判据换范围再换一个数」是同一族读数：**范围不写进句子，
  两个都对的数就会被读成一次回归**。
  新册单独再跑三形状 → **0 / 0 / 0**，且它此刻仍是 untracked，所以**不进 `-U0` 那一条的账**——
  用 `-U0` 当「本步全部新增行」的判据会漏掉新建文件，这是这条判据的已知射程边界。
- **新登记的第六发判据自污染**：复扫时把 `:?` 写成 `'\:\?'` 会在 BRE 里换成「**可选冒号**」，
  当场命中整份 `rules/environment.md`（数百行）。同一条判据加不加那个反斜杠是两个完全不同的谓词，
  而两者的字面差别只有一个字符。**复跑在册判据必须逐字复制文件里那条**——
  这一发与本仓前面那五发的机制相同，但它是**第一次由「复扫动作本身」造出来的**，
  不是原判据写坏。
- **序数在这里是有意保留的**，但要说清它不可复现：`CLAUDE.md` 那句「本仓『判据自污染』第四发」
  到本步已落后两格（E' 量第五发、本格量第六发），它按追加式保留作 C' 当天的分解而不是总数
  （判据 `grep -rn "判据自污染" docs/ CLAUDE.md .claude/rules/` 现量命中在四个文件、六个位置）。
  本步另有一发**不计入序数**：本节第 4 条初稿为了说明「第五族是什么」而逐字写出了那两枚坏坐标，
  于是当场否证同一节里那句「本轮台账 shape-one 现量 0」——
  **它是本仓第一发「在描述这条规矩的句子内部违反这条规矩」的**，与 A'-3e 那句
  「复扫用的散文自己不许举一个被排除的形状」是同一口径的正面撞车，处置已写在原句里。
  **序数只用于「别把它当待办数」，不用于算术**：任何「第 N 发」都不参与别的格的推导，
  否则复扫一次就多一发、总数永远追不平——这条口径本仓在 warnings 那族已经立过
  （「它是量级而不是台账数」），序数同命。

### 5. 本步复跑在册判据的读数（每条一句结论 + 一条命令）

1. **必填插值名单**：`grep -rn ':?' docker-compose.yml docker/*.yml | wc -l` → **12 行**，
   其中 **3 行是注释**（两行正在讲「要用 `:?` 而不是给默认值」，判据把自己要排除的东西数进来）；
   锚定式 `grep -rn '\${[A-Za-z0-9_]\+:?' … | wc -l` → **9 处**，distinct 名字 **5 枚**
   （`MYSQL_ROOT_PASSWORD` / `MYSQL_PASSWORD` / `S3_ACCESS_KEY` ×3 / `S3_SECRET_KEY` ×3 / `MILVUS_IMAGE`）。
   **E' 第 6 节那句「8 处 / 5 枚」：名字对、处数不可复现**（三种形状分别是 12 / 9 / 0，
   结尾带右花括号那条本仓从来不存在）。改口落在 `rules/environment.md`，台账保留旧读数挂指针。
2. **reason 名单无闸**：服务层现量 **5 枚**（判据
   `grep -rn '"reason": "' src/kb/services/roster/*.py --exclude=seed.py`），
   点名 `closure_self_row_missing` / `membership_edges_not_applied` / `last_super_admin_refused` /
   `self_change_refused` / `username_reserved_by_deleted_user`；
   `grep -c reason tests/test_api_docs.py` → **1**，而那 1 处是 `test_api_docs.py` 里一发真请求的
   **请求体值**，不是名单对拍 ⇒ **对外枚数没有任何闸**。裁决：**不在本轮补闸**，挂 P8 D 组。
3. **示例端口**：`grep -c 'localhost:8010' docs/api.md` → **0**；`grep -c 'localhost:8000' …` → **24**
   （A'-3g 登记 23，**多的那枚是本步新写的那句散文**，用 `git diff HEAD -- docs/api.md` 归因到本步）；
   结构判据 `grep -o 'localhost:[0-9]\{4\}' docs/api.md | sort -u` → **只剩 8000 一枚**。
   **但示例端口仍不在 `test_api_docs.py` 的射程内**：`grep -c curl tests/test_api_docs.py` → **0**。
   所以「换掉假端口」与「钉住端口」仍是两件事，在册的是后者。
4. **「加一枚端点的连带」清单**：锚点句出现次数 `grep -c '必改今天走的是七件' .claude/rules/http-entry.md`
   → **2**（这正是 awk 区间式静默重启的机制）。旗标式两条现量 **1 / 1**、枚数 **7**；
   第一版把区间写成同行起终点时数成 **13**，复述起点句时把出现数抬到 **3**——两发都在
   `rules/http-entry.md` 那节留了自抓记录。**裁决：清单保持七件**，12 那半是「错误码独立轴 +
   同义重复」的误并，不是漏项。
5. **表格续行**：**20 份活文档全 0**——六份面（`CLAUDE.md` / `README.md` / `docs/api.md` /
   `docs/progress.md` / 本轮台账 / 新册）+ `ls .claude/rules/*.md` 现量的 **14** 份全跑，
   逐份扫「表块内不以 `|` 开头的非空行」（判据是那段 `python3` 块扫描器，口径抄在本格第 3 节那条，
   脚本住在 `/tmp` 不随提交活下来，所以**扫描口径必须写在纸上而不是文件名上**）→ **全 0**。
   **本项初稿写的是「11 份活文档（……四份 rules / `rules/migrations.md`）」，两处坏**：
   其一是那份点名本身自相矛盾（「四份」加一枚点名是五份，而 rules 一共有十四份），
   其二是**抽样被写成了全称**——它扫的是六份文档加五份 rules，结论却写成「活文档」这一类。
   复跑时把范围补全到 20 份，数仍然全 0，所以结论不变、**射程变宽**。
   A'-3f 登记的那 56 行债因此确认已清，且本步没长回任何一行。
6. **AF 那两条存量债按原命令逐字复现**：`grep -rnE '\.(py|md):[0-9]+' src/kb --include='*.py'` →
   **72 处 / 35 文件**；同形对 `tests` → **102 处 / 47 文件**。**与 AF 登记值一字不差**，
   说明 E' / F' 两格都没长新坐标（`src` 全扫同为 72，故换范围在这一格不换数）。
7. **外键与级联面**（P8 C 组那条级联裁定的现量）：`ondelete="CASCADE"` **16**、`"SET NULL"` **12**、
   `"RESTRICT"` **1**（判据三份 `grep -rc … src/kb/db/models/*.py` 求和），
   `grep -rn 'ForeignKey("tenant.id")' src/kb/db/models/ | wc -l` → **0**——
   与「`acl_grant` 没有指向 `user` / `department` 的外键」那条在册主张一致，级联这条路**结构上不存在**。
8. **库面（本步新关的一格）**：`SHOW DATABASES` 现量四枚业务库
   `kb`（`0001_initial`）/ `kb_p7r2`（`0006_im_layer_removed`）/ `kb_p7r3` 与 `kb_p7r4`（均
   `0007_auth_session`）——**`kb_p6r4` 与 `kb_p6r5` 已不在场**。于是 `CLAUDE.md` 那两句
   「三枚未删」与「一件等用户裁」被本步改口（追加式：旧断言保留、旁边写下文与两条判据），
   代价换了方向：**要复现 P6 第四/五轮那批交错读数得先新建库**，而新建同样要用户明说。
   顺带**判据自污染一族又一发**（序数不按第 4 节那条口径累加）：
   `grep -c 'kb_p6r5' CLAUDE.md` 现量 **5** 而真实格数是 **4**，差额正是写下这条判据的那一行。
9. **`roster_support` 三形状**（本步否证「恰好四份」那格的续账）：裸名 **10** / 真 import **8** /
   模块自身 **1**，分解 10 = 8 + 1 + 1（只在散文里提的那份是 `roster_flow_reads.py`）；
   `grep -rn "make_factory(" tests/*.py | wc -l` 从交付态的 **4** 涨到 **13**，
   因为兑现形状换了（`conftest` 一枚 autouse + `roster_support._OPEN_ENGINES` 登记表，
   不是计划处方的「六份调用方各挂 finalizer」）。**合计数变了而子断言一字未动**——
   「`test_roster_mysql.py` 不 import 它」今天仍真，它只是被 10 盖住了。
10. **「没有闸读活文档正文」的结论不变、判据换形**：`grep -rln README tests/` 从 A'-3e / D' 写的
    「零命中」变成今天 **1 处命中**（`tests/test_config.py` 的 docstring 指向，不是断言）；
    可复现的那条是 `grep -rn 'read_text' tests/ --include='*.py' | grep -c README` → **0**。
    台账、`progress.md`、`README.md`、`rules/**` 四份正文至今无闸——本轮四处状态词全靠人核。

### 6. 已实测

- 规矩 25 三形状、AF 两条存量债、旗标式清单、表格续行、级联面、库面、reason 与端口——**全部现量**，
  每条带命令，且第 5 节第 3、8 两条的差额**归因到本步自己**。
- P8 开册的在册项读数全部是**开册现量（2026-12-17）**，未跑的一律标「待跑」，没有一格把推理写成读数。
- `EXPECTED_SERVER_MODULES` 补录有变异复验（红话逐字抄在第 1 节）。
- **相邻文档闸三通合跑**：`uv run pytest tests/test_parsing_markdown.py tests/test_api_docs.py
  tests/test_server_gate.py -q --no-cov` → **98 passed / 2 warnings / 10.76s**。
  那两枚 warning 的**主人本步复跑定位到了**：是 starlette 那族
  `Setting per-request cookies=<...> is being deprecated`，判据
  `grep -rln 'cookies=' tests/*.py` 命中的活文档测试只有 `tests/test_api_docs.py` 一份——
  **本格初稿把它归给 E'，那是错的**（E' 那几发不构造 per-request cookie），已就地改口。
- **门禁三件在基线通之前跑**：`make lint` 从 4 errors 修到 All checks passed!、
  `make type` → `Success: no issues found in 195 source files`（**195** 是本步现量；
  A'-3g 那格写的是 181。**两个数之间不构成回归关系，只是不同日期的文件数**，
  差额 14 没逐格归因——它按 B' / C' / D' 三格的新增模块分布，本轮不打算为它补一条对拍）。
- **基线那一通的六项读数在第 3 节末**，独占判据按 C' 第六通那条（前后 `git status --short` 快照 `diff` 空）。
- **E' 在册那格「`ruff format --check` 存量债 9 份」本步复跑复现**：判据
  `uv run ruff format --check src tests` → 末行 **9 files would be reformatted, 396 already formatted**，
  且**文件名单逐枚点名后全属 B' / C' / D' 那一族**（名单抄进 `docs/progress/p8-round1.md` 的 D 组那条，
  本处不复述以免长成第二份真值）。E' 登记时明写「开册未复量」，这一条因此从「未复量」换成「已复量且不变」。
  取名单那条判据有个坑：这个 ruff 版本的输出**不是** `Would reformat: <路径>` 那种一行式，
  而是 `unformatted: File would be reformatted` + 下一行 `--> <路径>:<列>`，
  所以 `grep 'Would reformat'` 数出来是 **0**——**又一个「按上游旧格式写死的管道在新版本上静默归零」的一发**，
  与规矩 25 那族「量具按形状漏内容」同机制，只是这次漏的是版本漂移。

### 7. 未验 / 在册（别读成已做）

- **本步的全部结论只到「文档与代码对拍一致」这一层**：没有一发用例证明「四处状态词真的改齐」，
  因为压根没有闸读它们（第 5 节第 10 条）。
- 新册里 D 组那批量具债（reason 无闸、示例端口无闸、warnings 一族、`_create_rule` 共享 mock 污染、
  `ruff format --check` 9 份、`test_migrations.py` 行数超限、README 零闸、小节名对拍假阴），
  加收尾补登记的 **A 组 DRIFT 那一格**（探针报漂移后不补排 `ACL_RECOMPUTE`）——
  **本步一条没修**，只做了「每条带可复现判据」的登记。
  **补登记这件事本身要记进账**：它不是「多写一条清单」，而是本步把移交项数错后**唯一实质的补救**，
  判据 `grep -c DRIFT docs/progress/p8-round1.md` 前后 0 → 1。
- Vue 那句裁定**只落了三处文字**，零 `package.json`、零构建配置、零挂载点——
  它是选型，不是通路。**别把「已裁 Vue」读成 P8 开工**。
- P8 新册每条现量都是**单次测量**，没有任何一条随 `make test` 复现；下一格开工时应复跑而不是照抄
  （本格第 5 节第 9 条那句「带判据不等于有人复跑」对新册同样成立）。
- 独占性按新判据量（见第 3 节末），**基线那一通跑在文档编辑之后**，本格其余部分写在它之前——
  这一条登记为口径偏离，与 C' 那格「第五通跑在主工作树」同一族。

### 8. 交接口（P8 第一轮）

计划第 8 项要求「在册项至少点名 E' 第 6 节那一串」。**本格初稿写的是「E' 第 6 节点名的 12 项全部在册」，
那一句有两处坏，都是本步自己复跑否证的**：

- **数目坏**：E' 那条 bullet 自己点名的是 **13 项**（`ruff format` 存量债、`test_migrations.py` 行数超限、
  README 零闸、DRIFT 那族、级联撤 `acl_grant`、pepper 来源、名册审计、部门改名/挪父/删除、
  `acl_level` 改档、改口令与复权、限流、`__Host-`、CSRF），我按记忆写成 12。
- **覆盖坏**：其中 **DRIFT 那一族开册时漏登记**（判据
  `grep -c DRIFT docs/progress/p8-round1.md` → 写这句话之前是 **0**）。本步已补进 A 组第 8 格
  （三条判据：`dispatch_acl_change` 与 `IngestJob(` / `insert(` 在 `evaluation/` 与 `tools/` 各 **0**，
  而词族 `ACL_RECOMPUTE` 命中 **6 处全是散文**——「词族命中不是通路」是这一格自带的量具教训，
  另一条结构约束是 `evaluation` 属纯函数层，补排**不可能**写在 `reconcile.py` 里）。
  **所以「全部在册」这句话在初稿是假的，而它恰好是那种「没有任何闸会抓」的假话**——
  台账说 E' 的移交项已进册，靠的是我数了一遍，而数的那只手正是写它的那只手。
  补完后复跑同一条 sweep（判据
  `for t in 'ruff format' test_migrations README DRIFT acl_grant pepper 审计 部门 acl_level 口令 限流 '__Host-' CSRF; do printf '%s %s\n' "$t" "$(grep -c -- "$t" docs/progress/p8-round1.md)"; done`）
  → 13 枚**全非 0**。
- **另有一条口径要写死**：E' 第 6 节除那 13 项外还有两条**结构性说明**（`make bootstrap` 的非 tty 限制、
  autoincrement id 跨轮增长），它们不是在册债而是「两档为什么回读 id 而不钉号段」的理由，
  因此**不搬进新册**（判据 `grep -c tty docs/progress/p8-round1.md` 与同形 `autoincrement` 现量**都是 0**，
  这个 0 是**裁决**不是遗漏）。早先我把它们也算进「待登记」的怀疑里，是把手册的形状读错了。

逐条落位：`knowledge_base` 写端与读端（A 组第 1 格）、
`label` / `label_assignment`（A 组第 2 格）、部门改名·挪父·删除（A 组第 3 格）、
用户删除通路（A 组第 4 格）、`acl_level` 改档（A 组第 5 格）、改口令·复权·降档（A 组第 6 格）、
`is_primary` DROP 候选（A 组第 7 格）、限流 / `__Host-` / CSRF / 口令复杂度 / 名册审计（B 组五格）、
级联撤 `acl_grant` / pepper 来源 / PII 四列 / `CacheScope` 零消费者 / 离职后 `owner_dept_id`
（C 组五格）、量具与门禁债（**D 组六格**——初稿写「八格」，那是我把「一条 bullet 里 packed 三件事」
的那两条按**事项数**而不是**格数**数的，判据
`grep -c '^- \[ \] ' docs/progress/p8-round1.md` 按组切现量 A **8** / B **5** / C **5** / D **6** / E **4** / F **1**，
合计 **29** 枚复选框而 `grep -c '^- '` 是 **41** 个 bullet——**两个数不同形，别互为顶替**）、
运维环境四条（E 组，含 `down-local-stack` 透传与
`:?` 名单——**这两条的 canonical 在 `rules/environment.md`，新册只挂指针**）、并发族（F 组）、
界面本体（含「登录后问一题」那格自己承担档位名）。
**E' 第 6 节那句「`rules/environment.md` 的 `:?` 名单不完整 → 落点在第 7 节」在本步兑现**，
落点是 `rules/environment.md` 的两条追加而非第三处复述。
