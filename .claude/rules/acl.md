---
paths:
  - "src/kb/services/acl/**"
  - "src/kb/vectorstore/filters.py"
  - "src/kb/workers/dispatch.py"
  - "src/kb/core/crypto.py"
  - "tests/test_mainline_lite.py"
  - "tests/test_db_identity.py"
---

# ACL 物化的跨层规矩

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

### ACL 判定只有一处（口径与范围）

权限判定逻辑只允许存在于 `src/kb/services/acl`，检索、问答、后台一律调用它，
不得各自实现过滤条件。曾出现的风险是同一套权限在多处拼装 filter 表达式，改动漏掉一处即
造成越权可见。检索结果必须严格过滤，无「管理员调试绕过」路径进生产。
（这一句里**原本还列着「机器人入口」**，随 2026-12-15 三家 IM 整族作废一起摘掉——
入口没了，「一律调它」这条没有松动。`SessionChannel.ROBOT` 那枚取值因声明序在中间**不可摘**，
判据与那句「无生产者但仍留在原地」写在 `rules/migrations.md` 的 ENUM 一族里。）

权限来源是**本项目自己维护的自建组织树**（`user` / `department` / `department_closure` /
`department_membership`）+ 导入时打的标签，而不是第三方文档平台的文档级权限。
2026-12-15 之前这里写的是「**企业微信通讯录**同步下来的组织树」，裁定把来源换掉了一次；
**换来源不换结论**：外部文档导入仍在范围外，但依据改成「外部平台的 ACL 没有通路映射进自建名册」，
不再是「三家均不提供企业内全量文档 ACL」。

**两半今天都没有生产者**，而这两件事都不红任何东西（`CLAUDE.md` 硬规矩 2 记了组织那半，
这里补齐 ACL 侧的现量读数）：

- 组织那半：`user` 表零生产写者（唯一构造点在 `tests/factories.py`），
  `department` / `department_closure` / `department_membership` 三张表零 ORM 写者——
  原计划的第一批写者长在已作废的通讯录同步里。**旧措辞「四张表零写者」不再成立**：
  第四张 `external_identity` 已被 `0006_im_layer_removed` 整表 DROP。
  兑现方是本轮步 B'（登录：`user` 从此有凭据列）与步 C'（`services/roster/` 写端）。
- 标签那半：`label` 与 `label_assignment` 同样零 ORM 写者——`Label(` 与 `LabelAssignment(`
  在 `src/` 里只出现在类声明处，构造点只在 `tests/factories.py` 与 `tests/test_db_acl.py`。
  所以「导入时打的标签」这一半不是「IM 撤了才悬空」，它**从来没有过写端**（在册未落，
  与 `label` 主体那条通路同批，见下一节的「本轮仍没有的」）。

判据（2026-12-15 现量；口径是「ORM 构造点」，所以先滤掉类声明、注释、`Mapped[...]` 与外键行）：

```bash
for s in "User(" "Department(" "DepartmentClosure(" "DepartmentMembership(" "Label(" "LabelAssignment("; do
  echo "$s $(grep -rn -- "$s" src/ | grep -v 'class \|Mapped\[\|ForeignKey\|#' | wc -l | tr -d ' ')"
done   # 六行全部输出 0
grep -rn "insert(" src/ | grep -icE "user|depart|label"   # 也输出 0：没有绕构造器的批量写
```

于是这一层今天的形状是「**读端已就位、写端未兑现**」：`document.acl_level` 基线与 `acl_grant`
两路真算得出、也真有写端（步 Q），而部门那一路要成立得先有 `department` /
`department_membership` 行，认人那一路要成立得先有 `user` 行。`api/identity.py` 因此把
「查无此人 / 跨租户 / 已软删」挡在任何文档读之前（403，与 `retrieval/principals.py` 的
`_unknown_user` 刻意逐字同句），所以库里没名册时的下场是**进不来**，不是「进来但算出空集合」——
这两者对调用方完全不同，别混着写。写任何「权限怎么算」的对外话术按这个形状写，
不要按「组织树已经在了」写。

### ACL 物化的跨层规矩（P3-3 第一轮：`services/acl/{principals,materialize,index_state}.py` + `services/indexing/acl_sync.py` + `workers/{dispatch,handlers}.py` + `vectorstore/client.py`）

零迁移、零新依赖。补的是 P3-2 二轮留下的**唯一一处生产跑不通**：此前 `document_acl` 全仓零写入点，
EMBED 的 `read_acl_index_state` 因此必然 409。下面按「写错会静默出错」排序，完整推理在各模块
docstring 里，这里只留跨层的那一面。**六条定案已拍板且不可回退**，动其中任何一条都要先回到本节。

- **主体标识只收规范化十进制正整数（定案 2）**：`principal_ref` 现在把 user / department / label
  的 ref 渲染成 `f"{kind.value}:{int(text)}"`，slug 在拼串处直接拒。三处判据早就只认数字
  （`vectorstore/filters.py` 的 `_REF_PATTERN`、`retrieval/query.py`、`db/models/acl.py` 的列注释），
  所以 slug 型 ref 的真实下场是**能物化、能进 ARRAY、永远召不回**——不报错，那篇文档对所有人失踪。
  归一化（`"007"` → `"7"`）与拒收 slug 是两件独立的事：前者选择归一而不是拒收，因为库里那行语义
  无歧义，拒收只会让整篇文档卡在 409 上，而归一让两种写法在下一轮重算里并成一行。判据用
  `_NUMERIC_REF` 而不是 `str.isdigit()`（后者对全角数字与阿拉伯-印度数字返回 True，而表达式白名单
  不认——放过一次只是把错误挪到更晚更难归因的地方），`bool` 单独挡（它是 `int` 子类，不挡会拼出
  合法而错误的 `user:1`）。**收紧只发生在 `principal_ref` 一处**：`index_state` 与检索侧不重复收紧，
  两处各有反向守卫用例钉着，「两处各收紧一遍」迟早漂移成两套判据。
- **`document_acl` 是投影不是真相（定案 4）**：`acl_grant` 是人工授权唯一真相，每轮由
  `materialize_document_acl` 按「文档事实 + grant 现值」整批对齐。因此撤销授权的唯一含义是删
  `acl_grant` 行，**没有也没人维护**「同步删 document_acl」；绕过本模块直写这张表的行，下一轮重算
  会收掉（这是特性）。`source` 记的是「这条主体**为什么**在集合里」，不是「这行归谁管」——所以
  删除谓词不看 source，不在目标集里就该摘掉，档位调整后「显式授权盖住基线」那条留成 GRANT 而不是
  被顺手撤掉。对齐写（缺的插、多的删、只有 source 或写法变的走 UPDATE，**保住 id 与 `created_at`**）
  的三条语句顺序是删 → 改 → 插且都在 flush 前显式执行：`uq_document_acl_document_principal` 立即生效，
  先删才腾出位置，而 `session.add()` 的插入要等 flush 才发出去，反过来就是「新写法撞上还没删的旧写法」。
  两侧对脏值的方向刻意相反：**`acl_grant` 里的脏值报 409 并指出第几条**（跳过它会算出一个「合法主体」
  集写进本表，看起来重算成功而管理员那条实际没生效，且零痕迹）；**`document_acl` 里读不懂的行走删除
  分支**（本模块是这张表唯一的修复入口，在这里报错等于让脏行永久停摆）。计数取我们自己算出的 id
  清单，不取 `CursorResult.rowcount`（与 `.claude/rules/indexing.md` 的 rowcount 那条同一件事）。
- **空主体集是裁决不是错误（定案 5）**：`effective_document_principals` 的 `ValueError` 在 `_resolve`
  里靠比对 `NO_PRINCIPAL_REASON` 前缀分辨，**不是**裸 `except ValueError`——剩下的两种成因处置完全
  相反（把空集当错误 → 「部门撤销后无人可见」变成一个烧光 `max_attempts` 的作业；把「拼串函数被改坏」
  当空集 → 摘掉整篇文档的索引行，用户视角等于文档凭空消失）。处置是 `emptied=True` → 清表 +
  `delete_by_document`，绝不发 `rewrite_chunk_principals`（那层按设计拒空集）。**要认的成本**：
  emptied 摘的是整篇文档全部版本的行，日后补回部门要**重烧 embedding**（MySQL 不存向量，只能重算）——
  选这个方向是因为「空数组」在检索上与「授权还没同步过来」不可区分，而代价只是钱不是正确性。
- **索引重写覆盖该文档全部版本的行（定案 3）**：`read_indexed_acl_states` 的谓词是
  `tenant_id == X and document_id == Y` 且**不看 `is_active`**。不复用 `read_indexed_rows`——它按
  version 过滤是刻意的（旧版本行要留作回滚依据）。只刷当前版留下的形状：一次 `VERSION_ACTIVATED`
  把某个 `is_active=False` 的历史行放行，而它的 principals 停在撤销前的集合上，从此可见且不报错。
  主链路上唯一守住这一条的是 `tests/test_mainline_lite.py::test_revoking_the_department_narrows_every_indexed_version`
  （文档 A 真 embed 了两个版本，断 `set(rewritten) == 索引里的全部行`）；`acl_sync` 的替身级用例只能证
  「编排把读到的行都发了」，证不了「读到的行是全的」。
- **「已是目标版本就跳过」只在指纹语义下成立**：`acl_version` 是主体集的内容指纹，所以等值比较可以
  当「不用重写」的依据。若哪天换成单调计数（自增、`count + max(updated_at)`），那次 skip 就从
  「省一次重写」变成「撤销永久滞留」——两个不同的集合可以同号。同理，`principals` 与 `acl_version`
  必须**同批**发出：分两次写，中间窗口里索引自己撒谎（集合是新的、版本记的是旧的），下一轮读成
  「版本没动」于是永不重写。索引没有事务，所以「半版已应用」在撤销方向上意味着一批行对已摘掉的人
  暂时可见——靠重放补齐，但**作业永久失败时残留不自愈**。P5 第一轮补上了探针
  （`evaluation/reconcile.py` + `tools/reconcile_index.py`，只读、三态、退 0/1/2），
  它正是「防该推理失效的量具」而不是它的证明：`acl_version` 与 `principals` 永远同批写入
  仍是写入方代码的推理，对账把两列并排读出来，让「半版已应用」在下一轮**看得见**。
  仍未接的是**自动通路**——探针报 `DRIFT` 之后不会替你补排 ACL_RECOMPUTE。
  这一句原本挂着「P6/P7」两个候选轮次；P6 已收口、P7 已换成自建轮且没排它，所以
  **它今天不属于任何一轮**，是一支明确在册的未落项（不是「等下一轮」）。
- **主体集以索引写入那一刻为准，不以作业开始那一刻为准（`vectorize.py` 口径 9）**：EMBED 烧 embedding
  要数秒到数分钟，期间 ACL_RECOMPUTE 可以整轮跑完；不重读就用旧集整行 upsert 覆盖回去，索引回到旧
  指纹且**自洽**，`plan_vector_sync` 只在下一次 EMBED 才比——撤销永久滞留。落点是放行前重读一次、
  变了就按新值整版重写（只 partial update，不重算向量；`plan.acl_refresh_ordinals` 是按**旧**版本算的，
  漏掉「向量没变、只是权限变了」的行恰是滞留的形状）。重读**必须** `for_update=True`：MySQL 默认
  REPEATABLE READ 下普通读用事务第一次一致性读建立的视图，而 EMBED 在这之前已经读过
  `document_version` / `chunk` / `document_acl`，不加锁的重读**照理必然**回到作业开始时那份集合，
  守卫永不触发。锁定读不受该视图约束。**SQLite 上 `FOR UPDATE` 是 no-op**（本机探针实测：同一
  Session 内重读就能看见另一条连接已提交的改动），所以「加锁才看得见」只能在真库复验，本机全绿
  不构成证据。同一句 `for_update` 的另一个消费者是 ACL_RECOMPUTE handler 里的 `materialize`：它对
  document 主行加锁且本层不提交，锁**横跨后面几次 Milvus RPC**（刻意如此，同文档两条 ACL 作业并发时
  两次对齐写会互插行），代价是一篇大文档把 document 行锁按住几十秒——真 MySQL 8.4 的实际串行性未验。
- **角色不进主体集（定案 6）**：可见性只走 ACL。日后接 RBAC 只能走「查询期把 role 展开成成员 refs」
  或「一 role 一集合」，不许往 `effective_document_principals` 里塞 `PrincipalType.ROLE`——改一个
  角色等于 N×M 次索引重写。
- **派发只在 `dispatch_acl_change` 判一次「要不要排队」**：不该排队的触发点返回 `None` 而不是抛错，
  且四个组织事件（`DEPARTMENT_MOVED` / `USER_MEMBERSHIP_CHANGED` / `LABEL_MEMBERSHIP_CHANGED` /
  `USER_LEFT`）**刻意不排**——落一行 job 反而是错的，排队会把收权推迟到「有 worker 领到它」那一刻，
  而那个窗口里文档照旧可见；那四档今天的**实效**与三条现量写在下一条。`batch` 必填：
  `ingest_job` 的终态行只改状态不删行，`(tenant_id, dedupe_key)` 唯一约束是**永久**的，
  键里若只有 (触发点, 文档)，「一周后同一文档又收一次权」会被判成重复事件丢掉。
  `document_id` 走**列**而不是塞进 payload（它是 `queue._require_target` 的校验对象，藏在 payload 里
  就没人校验它属不属于本租户），`version_id` 恒 `None`（ACL 作用域是文档；带 version 会把 EMBED 的
  「一版一条」坐标语义混进来，而「只刷这一版」恰是滞留的形状）。`AclTrigger` 是 `StrEnum`，实例与
  裸串哈希相同，所以 `PLAN_TABLE[raw_str]` 照样命中、一路走到 `dedupe_key` 取 `.value` 才炸裸
  `AttributeError`——**必须在派发点做枚举转换**。`needs_index_rewrite` 比的是 `touches_stores`
  （rewrite **或** sync），不是 `rewrite_document_acl`：`VERSION_ACTIVATED` 为真但不重算主体集，
  想区分这两件事要读 `RecomputePlan.rewrite_document_acl`。
- **四个组织事件：定案不改，但 2026-12-15 改口时它自己那半句是假的**（步 A'-3b 现量）。
  「刻意不排」这条**不因三家 IM 作废而翻**——排 job 把收权推迟的论证与来源无关。要一并写下的是三条：
  - 那四档的**生产者原本长在通讯录回调里**，所以今天是「有分类、无来源」：
    `services/acl/recompute.py` 的 `PLAN_TABLE` 读得到它们，而 `dispatch_acl_change`
    从未以这四档被调过。第一个兑现方是本轮步 C' 的 `services/roster/` 写端——
    别把它们当已接线的通路，也别在对外文档里写「部门移动会自动让谁看不见」。
  - **现量的分档（步 A'-3b）**：九档触发点里只有**四档**有生产发射方——
    `DOCUMENT_LEVEL_CHANGED`（`services/ingest/intake.py`）、`VERSION_ACTIVATED`
    （`workers/hop_index.py`）、`GRANT_ADDED` / `GRANT_REVOKED`（`services/acl/grants.py`，
    四处调用点三份文件，与 `tests/test_job_chain_closed.py` 的根集同源）。
    零发射的是**五档**：上面那四档组织事件，**加上 `DOCUMENT_OWNER_DEPT_CHANGED`**。
    最后一档值得单独点名：它属**会重写 `document_acl` 并同步索引**那一族，
    所以「改一篇文档归属哪个部门」今天既无端点也无通路——`document.owner_dept_id`
    的唯一写者是受理期那次快照（`intake._resolve_owner_dept`），写完不再动。
    日后开这枚写端时派发点必须同批接上，否则就是一次**静默的扩权/收权不生效**。
  - 「正确处置是查询期展开自然收窄 **+ 缓存失效**」这半句里**只有前半今天成立**：
    查询侧 `retrieval/principals.py` 每次检索现算（闭包 / 归属 / 用户状态逐条现读，
    离职与停用 fail-closed 停权），所以收权本来就是即时的。而 `CacheScope` 那四档
    （`DEPARTMENT_SUBTREE` / `SINGLE_USER` / `LABEL_HOLDERS` / `TENANT_ALL`）**全仓零消费者**——
    只有 `recompute.py` 自己把它们写进计划表，没有任何一处读它；
    `TOPIC_PRINCIPALS_STALE` 同属「outbox 三个 topic 继续零生产者」那一族。
    于是那四档 plan 的**实效**只剩 `job_kind=None`（不排）+ `rewrite/sync=False`（不动索引）。
    缓存那一半是给「日后真加主体缓存」预留的形状，而**加缓存那一格必须同批把 `cache_scope` 接上**——
    否则「部门移动后旧主体集被复用」会第一次变成真问题，而那正是这半句此刻替产品许下的诺。
- **handler 是一条自愈合投影，不看 trigger**：一律 `materialize → sync`。换来的成本是
  `VERSION_ACTIVATED` 那类「只该同步索引」的触发点多做一次幂等 materialize（写 0 行）；挡掉的是
  「payload 缺键 / 值不认识 / 有人绕过 dispatch 直接写表」三类无界形状，而按 trigger 分支的 handler
  每种都要单独想清楚走哪条分支，漏掉的那条通常是收权。**MySQL 写在前、索引写在后**：handler 抛异常时
  `run_once` 回滚整条 job，Milvus 不回滚——把不可回滚那一步排最后，剩下的窗口只有「索引已写、结算未
  提交」。反过来排会留下「MySQL 回滚到旧集合、索引已写新集合」，那是一次**扩权**，方向比漏刷更坏。
- **主链路端到端（本轮第一验收项）**：`tests/test_mainline_lite.py` 三条用例串 P1→P2→P3，全程不手写
  任何 `DocumentAcl` / `Chunk` / 索引行。只有整链能暴露的三件事：四跳摘要对齐
  （`content_sha256` / `ir_sha256` / `ChunkConfig.digest()` / `acl_version_of` 各自段内自洽过，
  跨段漂移只有跑下来才看得见）；查询侧与物化侧拼的是**同一批串**（定案 2 的唯一实证——分段用例两边
  同出一个函数，命中是必然）；收权是真收权（撤销后召不回，且空集那一支走的是 `delete_by_document`）。
  写这条用例时两条口径要记住：**Lite 的 COSINE 与向量长度无关**（假向量都沿同一根轴 ⇒ 距离同分），
  所以召回断言按 `(document_id, version_id)` **集合**而不是次序；每条负断言必须有同用例内的正对照
  （「局外人召不回」只有在「同事召得回」旁边成立时，断的才是收权而不是检索本身坏了）。五项变异复验
  全部命中：查询侧 dept 串偏移、`acl_sync` 等值比较写反、emptied 分支永假、文档级读收窄成只刷最新版、
  `activate_chunks` 不翻 `is_active`。
- **本轮仍没有的（不是遗漏，是范围）**：~~`dispatch_acl_change` 的**授权侧调用方**~~ ——
  **2026-12-13 步 Q 已销账**；本项余下那一路**换了名字**——2026-12-15 之前写的是「P7 通讯录回调」，
  现在是自建名册的写端（本轮步 C' 的 `services/roster/`，组织与人员一变就要重算主体集）。
  沿革留着读：步 I 第一个调用点在
  `workers/hop_index.py` 以 `AclTrigger.VERSION_ACTIVATED` 派发（当时未注册）；步 K 五个 kind 全部
  注册，且 `services/ingest/intake.py` 在受理同一事务里以 `DOCUMENT_LEVEL_CHANGED` 派发首版主体集；
  **步 Q** 补上的是最后一类——`services/acl/grants.py` 的 `add_grant` / `revoke_grant` 以
  `GRANT_ADDED` / `GRANT_REVOKED` 派发，于是「改授权没有生效路径」那句不再成立，
  新增口径见下一节。canonical 见 `.claude/rules/ingest.md`）、
  outbox 三 topic 的落行与投递器（继续零生产者）、全库回填入口（要带并发预算，
  独立一轮）。**「文档软删后清理 pending ACL_RECOMPUTE」已于 2026-12-14 步 AC 落前半**——
  新通道 `settle.discard_pending`（不是 `abandon`，判据不套「无持有者」那半条）按
  `(tenant_id, document_id, kind ∈ 白名单, PENDING)` 定点判死，白名单**含** `ACL_RECOMPUTE`；
  **而它能扫到那一员靠的是候选键取 `document_id` 而不是 `version_id`**——`dispatch_acl_change`
  排它时 `version_id` 恒 NULL（`workers/dispatch.py`，权限变更挂在文档上），
  按版本键扫会**静默漏掉**（零行命中而回执仍报「冻结了 N 条」）。
  **后半没做**：running 那一族撞上墓碑时，接住它的仍是 `materialize._read_document_facts`
  那句 `deleted_at IS NULL` → 409 **不带**永久标记 → 重放到 `max_attempts` 落 `failed`。
  结果 fail-closed（已删文档不会被刷进索引），代价是多烧三轮 + 终态与其余四跳分叉
  （`rejected` = 无人跑、`failed` = 跑过且每次 409）。不在本跳入口加判定的两条理由与「结算有
  **四条**通道」那条一起写在 `.claude/rules/workers.md`；翻后半要单独裁，
  它动的是本节定案那一族「不存在 / 跨租户 / 已软删同句」的不可枚举性——在入口再判一次
  等于给同一件事第二个真值来源。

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
  不 `session.get(User, …)`。规矩 11 在这一列的形状是**分方言的**（canonical 在 CLAUDE.md 那条）：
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
  回调那一族已随三家 IM 作废；剩下的候选是**尚未落地**的步 C' 名册写端、步 D' 的
  `processes/bootstrap.py`，以及运维脚本——仓内**没有** `scripts/` 目录（`ls -d scripts` 退 1），
  所以「脚本直调」这一支今天只是个口头在册的调用方。
- **写侧不看 `principal_type`，读侧看**（定案 4 的两侧方向**刻意相反**，别顺手统一）。
  `DELETE` 的谓词只有 `(tenant_id, document_id, id)`：库里那行哪怕躺着一条读不懂的脏值也撤得掉——
  收权路径不能被脏数据挡住。反过来 `GET` 列表与 `materialize._read_grants` 遇到脏值报整列 409，
  因为跳过它会算出一份「看起来完整」的账面，管理员照着删完还以为收干净了。同一条数据，两侧处置相反，
  而**正是**这个相反让 GET 那句 409 的处置（「拿 `grant_id` 去调 `DELETE`」）做得动。
- **两张表存的是原始标识，不是索引侧那个复合串**（2026-12-14 步 S 真栈炸出来的；canonical 在
  `services/acl/grants.py` 的模块口径五）：`acl_grant.principal_ref` 与 `document_acl.principal_ref`
  都存 `9`，`user:9` 只活在 Milvus 的 principals 数组里。同一次真栈读数把两侧并排量出来了：
  用例直接读 `acl_grant` / `document_acl` 那两列拿到裸 id（`str(outsider_id)`），
  而同一条链在索引侧的 principals 是 `['department:15', 'user:15']`。写侧因此仍以 `principal_ref` 为**唯一**校验与
  归一地点（规矩 16 不动），入库取 `parse_principal_ref` 拆回来那一段；直接 `str(principal_id)`
  会给「`007` → `7`」的归一开出第二个产地。
  **坏法是静默的**：`user:9` 写得进去、GET 回得出来、端点回 200，而 `materialize._read_grants`
  拿裸 id 去校验撞脏值整列报 409 ⇒ **授权加了却永不上效**，`document_acl` 一字未改。
  钉它的是往返用例 `test_a_grant_written_through_the_endpoint_survives_the_materialize_round_trip`
  （`tests/test_api_acl.py`，本文件此前从不调 `materialize`，正是这条缺位让 bug 活到真栈才炸）。
  负对照不可省：把那一行涂回 `user:9` 后 materialize 必报 409，否则「materialize 压根没被跑到」也绿。
  同一条教训的一般形状——**断言不能与被测实现在同一份形状认知下诞生**：替身级那五处期望当时是照写侧
  输出抄的，于是两边一起错而全绿，真栈首跑才把写侧读出来。
- **`result` 说的是 grant 行的**前态**，不是作业的新旧**。`dispatch_acl_change` 对「新排」与
  「命中既有」不给区分（`workers/dispatch.py` 自陈），所以 `created` 配一个早就存在的 `job_id`
  是正常形状；反过来 `already` / `absent` **零写入零派发**且 `job_id=null`。拿 `job_id` 去推
  `result` 会把重放读成新建。
- **`batch` 用可复算串 `grant:{grant_id}`，不用 uuid4**。uuid 让「重放同一发 POST」多排一条作业，
  而可复算键配上 `already` 不派发才是真幂等，且与 intake 侧 `intake:{version_id}` 同形
  （规矩 14：键只由整数 id 拼）。`version_id` 恒 `None`——ACL 作用域是文档，带上版本就是
  「只刷这一版」那个滞留形状。
- **INSERT 包在 `begin_nested()` 里，是为了撞唯一约束之后还能在同一事务里回读再判 `already`**。
  代价是一条只在真库上成立的口径：**InnoDB 上 `RELEASE SAVEPOINT` 不提交外层事务**，所以
  「派发失败 → grant 行与 job 行一起回滚」这件事只有真栈用例能证（`tests/test_api_acl_server.py`
  第 3 条）。**替身级测了会测反**：2026-12-13 用裸 `sqlite3` 隔离量到 pysqlite 只为
  INSERT/UPDATE/DELETE 发隐式 `BEGIN`、**不给 `SAVEPOINT` 发**，于是 `SAVEPOINT` + `INSERT` +
  `RELEASE SAVEPOINT` 之后 `connection.in_transaction` 变 `False`，外层 `rollback()` 成 no-op，
  那一行留在库里。`tests/test_api_acl.py` 因此只断响应形状，原子性那条移交真栈文件——
  这不是降低覆盖，是**避免一条会教错人的断言**。
  **2026-12-14 步 S 真栈落到位**（真 MySQL 8.4 / InnoDB）：注入「真 dispatch 跑完再抛」后
  grant 0→0 行、作业 +0、无 pending ACL 作业；撤净后重发拿到 grant 21 / 作业 85 作正对照，
  所以那句「零行」不是写路径本身坏了。而「两行一起回滚」这件事真做到了，就是
  `RELEASE SAVEPOINT` 之后外层事务仍在（未被隐式提交）的**间接**读数——用例断的是行不在，
  不是 `in_transaction`。
- **预检带 `with_for_update()`，而 SQLite 上它是 no-op**。「两个管理员同时加同一条 grant」那一支
  （撞 `uq_acl_grant_document_principal` → 回读再判）在替身级**不会自然走到**——真并发只有真库才有。
  但**别据此说那两条分支没测**：2026-12-13 用 monkeypatch 把它们强行到位，各一条用例
  （`test_a_race_on_the_unique_key_answers_already`：第一次 `_find_grant` 瞎、第二次走真函数 →
  `already`、零新行、作业数不变；`test_an_integrity_error_from_another_constraint_is_not_a_fake_already`：
  两次都瞎 → 原样 `raise` 换 500，**不把别的约束粉成幂等成功**）。**那是「代码分支对不对」的读数，
  不是「两个人同时点保存会怎样」的读数**——后者仍属下面整族排除的并发族。第二种写法挡的变异是
  「把 `raise` 改成 `return GrantChange(ALREADY, …)`」：那种实现回 200 而库里什么都没写。
- **那两层保护 2026-12-14 步 V 各有了一条真库读数，两层都成立**（`tests/test_api_acl_race_mysql.py`，
  4 passed）：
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
- **`guards.positive_id` 自带 `> BIGINT_SIGNED_MAX`，不依赖 pydantic 那一层**（2026-12-13 补，
  端点侧那三处 `le=` 同步保留）。HTTP 那道只挡这次请求，不走 pydantic 的直调方（2026-12-15 之前
  这里点名「P7 回调」，现已换成尚未落地的步 C' 名册写端与运维脚本）直调 `add_grant` 时没有它，
  而越界整数的真实下场是驱动层裸 `OverflowError` → 我方 500（形状在 `rules/http-entry.md` 步 E
  一节量过，不是推断）。那个数仍以 `db/models/common.py` 为唯一真值，`guards.py` import 它而非重抄。
  钉它的是 `test_an_out_of_range_id_is_422_at_the_service_layer_too`（两档 `document_id` /
  `principal_id` 各一发，绕开端点直调，断 `ValidationError` 而不是 `OverflowError`，并断零写入
  零派发）。同一条上界在 pydantic 侧**保留**，两侧不互相顶替：一边证「HTTP 形状」，一边证「服务层自守」。
- **`grants` 不在本包 re-export 清单里，不是漏写**：它顶层 import `kb.workers.dispatch`，而
  `dispatch` 顶层 import 本包。挂进 `__init__` 的下场**按插入位置分两种**（2026-12-13 各复现一次，
  改回后两条 import 通路各退 0）：按字母序插 → 装应用期 `ImportError: cannot import name
  'AclTrigger' from partially initialized module 'kb.services.acl'`；追加到文件末尾 →
  `import kb.main` **仍然绿的**，只有先 import `kb.workers.dispatch` 的通路报 `dispatch_acl_change`
  同名错误——「这次改动坏没坏」变成取决于测试收集先后。钉它的是
  `tests/test_acl_layer_boundaries.py::test_the_acl_package_does_not_reexport_the_grants_module`
  （按 AST 折算绝对名，两种插法都拦：前者红在收集期，后者红在断言）。用 `grants` 一律走全路径。
- **两条写入点 AST 闸**（`tests/test_acl_layer_boundaries.py`，步 Q 加第二条）：`DocumentAcl` 的
  构造点只许在 `materialize.py`（扫 `services/acl`），`AclGrant` 的构造点全仓只许一个且在
  `grants.py`（**扫 `src/kb` 全体**——两条挡的是相反方向的漏水：投影怕的是本层再冒写者，
  真相怕的是有人绕过本层直改，那种代码天然长在别处）。探测器**解析绑定而不是匹配字面量**：
  第一版按 `"AclGrant"` 子串判，`from kb.db.models import AclGrant as _AG` 之后 `_AG(...)` 绕得过去
  而门禁仍绿（2026-12-13 实测报 passed），现已连同三种绕法固化成用例（别名 import、文件内再赋值、
  全限定属性），并断 `select(...)` / `session.get(...)` 不算写入点。同一轮里 `tests/test_job_chain_closed.py`
  跟着改了两处口径：派发调用点清单两格→四处，以及 `_ENTRY_FILES` 新增 `api/acl.py` 作为**端点型根**
  （它自己不排 job，排点在被它调的 `grants.py` 里）——根落在端点而不是服务层，才会让「端点断开与派发
  之间那一行」变红。这条已按变异复验（断 `add_grant(...)` 那一行 → `test_no_enqueue_site_hangs_off_the_call_graph`
  点名 `services/acl/grants.py:add_grant`，复原 12 passed）。
- **未收口 / 仍未落的**：`dept_admin` 的部门范围判定。**这句的理由 2026-12-15 换了**——
  原文写的是「需要『文档归哪个部门』这条新数据」，而那条数据**已经在了**
  （`document.owner_dept_id`，受理期快照，唯一写者 `intake._resolve_owner_dept`）。
  缺的不再是列而是它的**可信度**：`department` 与 `user` 零生产写者 ⇒ 真实部署下这一步
  根本走不到（身份层先 403），只有测试夹具灌进行的那些年库才拿得到非 NULL 的归属部门。
  所以 `dept_admin` 的范围判定要等步 C' 之后才谈得上，且届时还得先定「文档归属部门改了怎么办」
  （见上面 `DOCUMENT_OWNER_DEPT_CHANGED` 那条零发射的读数）。闸自身的入参形状也还不兼容
  （`guards.require_grant_admin` 的签名只吃 `session` / `tenant_id` / `user_id`，
  没有 `document_id`，要判「这篇归哪个部门」得先扩签名），仍属独立一轮；
  **并发族里前两项已有读数（2026-12-14 步 V，见上一条）**：
  「两个管理员同键竞态」与「`_lock_document` 在真库上的实际串行性」不再是整族未量，只剩
  **HTTP 事务与 ACL 作业抢同一把 document 锁时 `run_once` 的等待窗口**未量（步 S 那次排除仍成立，
  `tests/test_api_acl_server.py` 的模块 docstring 逐条点名）；脏 `principal_ref` 的历史行清点入口
  按用户裁决属第五轮，不是遗漏；
  `label` 主体这条通路（`principal_ref` 认得 `label:{id}`，授权端点也**放行** `PrincipalType.LABEL`，
  但那条主体要有 `label_assignment` 持有者才有意义，而 `Label` / `LabelAssignment` 全仓零 ORM 写者——
  见本节开头「两半都没有生产者」那条。它原先挂在「属 P7 通讯录」，2026-12-15 之后
  兑现方换成自建名册那一族（步 C' 起），而标签写端**不在步 C' 拟做的四枚端点里**，
  所以它仍是一笔在册的「通路齐全、无人使用」）；
  ~~「文档软删后清理 pending ACL_RECOMPUTE」~~ 的**前半已落**（2026-12-14 步 AC 的
  `discard_pending`，见上面「本轮仍没有的」那节），只剩 running 那一支仍走 materialize 的 409 重放
  落 `failed`——**同一裁决，不是漏接**。
  步 Q 审查后**新增四条**，都钉现状而非主张：
  **离职/停用主体照样能被授权**——`_writable_subject` 只看「存在且属本租户」，不看 `left_at` 与
  `disabled`，而查询侧 `retrieval/principals.py:_load_user` 对同一个人是 fail-closed 403。
  这个相反**是刻意的**（写侧再判一遍就是与 `_load_user` 同源的第二份裁决，正是本节开头点名的漂移
  形状），但「人已离职、grant 仍有效且没人收」今天确实成立，用例
  `test_a_departed_user_can_still_be_granted_today` 只钉住这个现状。
  **这笔债 2026-12-15 起从「以后的事」变成本轮必须判**：它原先挂在「等 P7 通讯录那轮」，
  而 P7 现在就是自建轮，没有下一轮替它收尾。判之前有三条现量得先摆平：
  ①「离职」这个状态**今天连落库的通路都没有**——`user` 表零 `User(...)` 构造点（`src/` 现量），
  `left_at` 只有列声明与读端，`UserStatus.LEFT` / `DISABLED` 只在
  `retrieval/principals.py` 的 `_STOP_GRANTING_STATUSES` 里作为**读**出现，写端是步 C' 的事；
  ②所以那条 grant 今天的实际危害不是越权（查询侧对同一人已 fail-closed 403），
  而是账面残留 + 索引里多一条永不被出示的 `user:{id}` 主体；
  ③要裁的命题是「离职是否**级联撤** `acl_grant`」以及由谁触发——候选只有步 C' 的
  `disable_user` / 离职写端，或一支一次性清点脚本。裁决没下之前，别在对外文档写「离职即失权」，
  也别顺手在 `add_grant` 里补一遍判据（那是第二份真值来源）。
  **2026-12-16 步 B' 把这笔债拆成两半，只判掉前半**（追加而不覆掉上面那段——那是当时的现量）：
  ①「失权」这一维**第一次有了写端之外的兑现方**：`services/auth/login.py` 把读侧那同一批停权判据
  **前移到登录期**（四条账面痕迹 `deleted_at` / `left_at` / `status=left` / `status=disabled`
  再加一档「`status` 的值认不出」，优先级 `deleted_at > left_at > status`），所以「离职即失权」
  从在册禁令改口为**限「再进来」这一维已兑现**——对外文档可以说了，但必须带这个限定：
  它说的是「拿不到新票」，不是「已有的 grant 行被收走」。
  一张现役票 + 一个已离职的人**仍然走 403 不走 401**（接缝不判停权，定案 3），
  这条不对称是刻意的，`_unknown_user` 那句同形话没动。
  ②**后半仍未裁，且现在有了明确的落点**：级联撤 `acl_grant` 与否属步 C' 的 `disable_user` 写端——
  那一刻是一发会正常提交的 200，因此它同时是**撤销现役会话**的第一个真调用方
  （口径与「为什么不在登录路径上撤销」见 `rules/http-entry.md` 的「自建登录与服务端会话」那一节）。
  ③那两句禁令**继续成立**：B' 没有在 `add_grant` 里补第二份判据，也没有让登录层读 `user.role`——
  判据仍只住 `services/acl`，本层判的是「能不能进来」不是「能看什么」。
  **脏 `principal_ref` 那一支的不对称已有用例**（2026-12-14 步 S 补，替身级）：
  `test_a_grant_written_through_the_endpoint_survives_the_materialize_round_trip` 先证写侧的行能被
  `materialize` 读回（主体串在场且 `rows_written > 0`），再把同一行涂成 `user:9` 复跑必报 409——
  「列表说得出、重算跑不动」从此不是只靠读代码。仍**未**在真 MySQL 上重跑，但判据住在
  `_read_grants` 的校验里、与引擎无关，故不再列作未收口，只留这一句限定；
  **修复前写下的带前缀行没有批量清理入口**：旧写法 `user:9` 与新写法 `9` 在
  `uq_acl_grant_document_principal` 下互不认（同一条授权会并成两行），单条仍有出口
  （GET 原样回显 `grant_id` + DELETE 的谓词不看 `principal_type`，正上方那条），但「全库数一下
  还剩几条脏行」今天没人做，属**未上线**故无历史包袱——真环境若已跑过写端，这条要先清点；
  **`revoke_grant` 是物理删除且零留痕**——撤了谁、撤的是哪条，只在 `ingest_job` 的 payload 里
  间接可见，`audit_log` 至今零业务写者，归属「写审计」那一轮（不是本轮遗漏）；
  **真栈三条已于 2026-12-14 步 S 跑绿**（`user` 与 `department` 两支各一遍 + 派发失败回滚那条），
  `absent`（撤一条不存在的）在真 InnoDB 上仍没落过，
  撤销生效的时间上界与 `document_acl` 的投影行数刻意不主张（见 `rules/http-entry.md` 步 Q 一节）。

### PII 只落摘要（`core/crypto.py`，自建名册录入的前置件；2026-12-12 归口、2026-12-15 改口）

`user` 表不存手机号与邮箱明文：等值匹配靠 `phone_digest` / `email_digest`（带 pepper 的
HMAC-SHA256），展示靠显式尾号列 `phone_last4`（`String(4)`）。存明文会同时撞「日志脱敏」与
「送出前脱敏」两条既有约束——一旦有人把用户对象整体写进日志就泄漏。归在这里而不是 `core/` 的理由：
这两列**设计上的读者是权限主体的匹配**（改了匹配口径等于改了 ACL 的输入）。
但 2026-12-15 现量它连这个读者也没有：`phone_digest` / `email_digest` 在 `src/` 里只有
`db/models/identity.py` 的列声明，外加 `services/acl/guards.py` docstring 里一句
「别整行加载以免顺带把摘要读进内存」的反面引用——**没有任何一条查询按这两列过滤**。
所以「唯一读者是权限主体的匹配」是意图，不是现状；现状是零读者、零写者。

- **pepper 空白即 `RuntimeError`，绝不退化成无密钥哈希**：退化会让不同部署产出**可比对**的摘要，
  等于把整张名册的结构交给任何能看到库的人。2026-12-12 核对的那条仍成立：`PII_HASH_PEPPER`
  不住在 `core/config.py` 的 `Settings` 里，因此它**不走 `make env-example` 的模板面**。
  但 2026-12-15 现量补一句更要紧的：`digest_pii` 的 pepper 是**显式入参**，`src/` 里没有任何一处
  读那个环境变量（全仓只有那条 `RuntimeError` 文本里出现过这个名字）——
  `core/crypto.py` 模块 docstring 那句「pepper 只从环境变量读取」因此与实现对不上，
  属 `src/` docstring 残留一族（见台账步 A'-3b 的登记）。**这一项今天没有形状**，
  步 C' 落名册写端时要一并定（进 `Settings` 还是留给调用方），否则现场会自拼一处
  `os.environ`，绕开构造期的跨字段校验。
- **今天零生产调用方**：`core.crypto` 在 `src/` 里零 import，只有 `tests/test_db_identity.py`
  用 `digest_phone` / `phone_last4` 填那三列。这是名册写端的前置件而不是已接线的通路，
  写口径时别按「录入里已经在算摘要」。（同 `dispatch_acl_change` 那条老教训：
  有实现、有测试、没有入口。）
- **摘要前必须归一化**：`normalize_phone` 去掉非数字与 `86` / `0086` 前缀、`normalize_email` 去空白
  转小写。同一号码带不带前缀算成两种摘要，表现是名册里同一个人匹配不上自己——不报错，只是召不回。
  自建录入下这条**比同步时代更要紧**：手机号是管理员手输的，而 `+86` / `86` / 无前缀三种写法
  都会出现，不再有外部通讯录替我们归一化。
  `tests/test_db_identity.py::test_phone_normalization_is_format_insensitive` 按
  `+86 138-0000-1234` 与 `13800001234` 同摘要钉住；缺 pepper 那一支由同文件的
  `test_missing_pepper_fails_loudly` 钉（它断的是 `RuntimeError` 文本里的 `PII_HASH_PEPPER`，
  换成别的异常类型会红）。同文件还有一条「模型里不许出现明文 `phone` 属性」的 `hasattr` 断言，
  是给「顺手把明文列加回来」准备的，别当冗余删掉。
- `String(64)` 与 SHA-256 的 `hexdigest()` **等长，零余量**：换成 base64 或 sha512 会直接落不进列
  （MySQL strict 下报错，SQLite 静默截断），这两列又都带索引，改摘要算法是一次迁移级动作。
