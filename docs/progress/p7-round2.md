# P7 第二轮 · 拆掉 IM 层，自建组织与自建登录（进行中：步 A'-1 / A'-1b 已交付）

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
- [ ] **步 A'-2** schema 与配置全清：新建 `0006_im_layer_removed`（DROP 两表列 + 三枚唯一约束 +
      `user.source` 整列 + `knowledge_base.is_default` + `Platform` 枚举类 + `IdentitySource` 枚举类 +
      `Settings` 六项 `wecom_*`）；模型与迁移**必须同批**（事实：双流对拍让「删代码不删 schema」结构上不存在）；
      `DocumentSource.ROBOT` 可摘（末尾）、`SessionChannel.ROBOT` **不许摘**（在中间）；
      同批 `make env-example` 重生成（**要用户跑**，`.env*` 对我禁写禁读）
- [ ] **步 A'-3** 文档面：`rules/acl.md` 权限来源改口 + 离职那笔债从「以后的事」变「本轮必须判」；
      `rules/http-entry.md` 的 `identity_source` 加第三档；`rules/migrations.md` 那批被钉死的算术
      （表数 / 列数 / 外键数 / 索引出行 / 「最宽索引」那句）**全部过期且自己不红任何东西**，要重算重跑；
      `docs/api.md` 那四处把现役 agentic 通路叫「机器人」的既有误标；README 起栈一节
- [ ] **步 B'** 自建登录：`hashlib.scrypt` 自描述串 + **服务端会话表**（不用 JWT，理由是要兑现「登出后立刻召不回」）
      + `identity_source` 第三档 `session`（**接缝不动**，照 `api/identity.py` 自己写下的设计意图做）；
      四件必须一起定：账号枚举器（两支逐字同 401 且都跑一次 scrypt）、口令策略与 `DISABLED`/`left_at`、
      CSRF 与 Cookie 属性、限流（本轮**不落**，改为写死「不得直接暴露公网」并登记在册债）
- [ ] **步 C'** `src/kb/services/roster/` + 四枚端点（部门树读 / 用户列表读 / 用户建改 / 成员关系改）；
      名册变更要派发 ACL 重算 ⇒ `test_job_chain_closed.py` 的根集新增一类「名册端点型根」
- [ ] **步 D'** `src/kb/processes/bootstrap.py` CLI：一次做完建 `tenant` + 建根 `department` + 建首个
      `super_admin`（**口令不进 argv**，走 `getpass`）；从此它是规矩 19「注册期那道闸」唯一的兑现方
- [ ] **收口** P7 两档端到端串链（`tests/test_roster_flow.py` Lite + `..._flow_server.py` 真依赖）
      + 真库双流重跑 + 基线数独占工作树 + P8 首格（知识库读端）开册

## 阶段 0 会红的闸（按步点名，便于逐格复验）

| 步 | 会红的闸 | 静默不红、全靠人核的 |
|---|---|---|
| A'-1 | `test_job_chain_closed` / `test_process_worker` 那几处集合与字面量；`test_migrations`（`0006` 删档后）；两条按 `set(JobKind)` 大小说话的守卫 | 台账归档、`README` / `progress` / `CLAUDE.md` 现状段 |
| A'-1b | 新的有序比对本身——**已故意弄红复验**：红只落在新闸，等价比对那侧当场复现了盲区 | `rules/migrations.md` 那句「怎么证」的口径（同批已改口）；`0005` 与两份 worker 用例里的四处旧名指针 |
| A'-2 | 双流对拍（模型与迁移不同批必红）、`test_env_example.py`、枚举成员清点、`whoami` 泄露闸（若列动到） | `rules/migrations.md` 那批算术（**自己不红**）、`.env.example` 要用户生成 |
| A'-3 | 无（纯文档） | `docs/api.md` 与代码同步那四处误标 |
| B' | `_COMMIT_QUOTA`（若误开第三提交点）、`_CALLS` 漏补、`test_api_docs` 三件、永久码闭集、信封唯一构造点（若手拼响应） | 七件连带必改里的 head 句 / 尾句 / 夹具种子 / 错误码表两处移动 |
| C' | `test_job_chain_closed` 根集、`test_api_docs` | 闭包深度上限与环检测的边界条件 |
| D' | 无（新入口） | `make env-example`、README 起栈一节 |
| 收口 | 真库双流 + 真依赖串链（默认 skip，**看 passed 数不看退出码**） | scratch 库要新建或升库（主栈 `kb` 停在 `0001`） |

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
