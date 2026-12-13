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

权限判定逻辑只允许存在于 `src/kb/services/acl`，检索、问答、后台、机器人入口一律调用它，
不得各自实现过滤条件。曾出现的风险是同一套权限在多处拼装 filter 表达式，改动漏掉一处即
造成越权可见。检索结果必须严格过滤，无「管理员调试绕过」路径进生产。

权限来源是**企业微信通讯录**同步下来的组织树 + 导入时上传者打的标签，而不是第三方文档平台
的文档级权限（企微/钉钉/飞书均不提供企业内全量文档 ACL，外部文档导入已从范围中移除）。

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
  仍未接的是**自动通路**——探针报 `DRIFT` 之后不会替你补排 ACL_RECOMPUTE（那是授权入口的事，P6/P7）。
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
  且四个组织事件（部门移动 / 调岗 / 标签改归属 / 离职）**刻意不排**——落一行 job 反而是错的，
  排队会把收权推迟到「有 worker 领到它」那一刻，而那个窗口里文档照旧可见；正确处置是查询期展开
  自然收窄 + 缓存失效。`batch` 必填：`ingest_job` 的终态行只改状态不删行，`(tenant_id, dedupe_key)`
  唯一约束是**永久**的，键里若只有 (触发点, 文档)，「一周后同一文档又收一次权」会被判成重复事件丢掉。
  `document_id` 走**列**而不是塞进 payload（它是 `queue._require_target` 的校验对象，藏在 payload 里
  就没人校验它属不属于本租户），`version_id` 恒 `None`（ACL 作用域是文档；带 version 会把 EMBED 的
  「一版一条」坐标语义混进来，而「只刷这一版」恰是滞留的形状）。`AclTrigger` 是 `StrEnum`，实例与
  裸串哈希相同，所以 `PLAN_TABLE[raw_str]` 照样命中、一路走到 `dedupe_key` 取 `.value` 才炸裸
  `AttributeError`——**必须在派发点做枚举转换**。`needs_index_rewrite` 比的是 `touches_stores`
  （rewrite **或** sync），不是 `rewrite_document_acl`：`VERSION_ACTIVATED` 为真但不重算主体集，
  想区分这两件事要读 `RecomputePlan.rewrite_document_acl`。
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
- **本轮仍没有的（不是遗漏，是范围）**：`dispatch_acl_change` 的**授权侧调用方**（P6 授权 REST /
  P7 通讯录回调。**2026-12-13 步 I**：第一个调用点在 `workers/hop_index.py`
  以 `AclTrigger.VERSION_ACTIVATED` 派发，未注册；**同日步 K**：五个 kind 全部注册，且
  `services/ingest/intake.py` 在受理同一事务里以 `DOCUMENT_LEVEL_CHANGED` 派发了首版主体集——于是
  「撤销在真进程里没有生效路径」要拆成两句读：**新文档的主体集有路径了**（不接它 EMBED 必然 409），
  **改授权仍没有路径**（删 `acl_grant` 这个动作本身不排出任何作业，要等下一个触发派发点的整轮
  materialize）。canonical 见 `.claude/rules/ingest.md`）、
  outbox 三 topic 的落行与投递器（继续零生产者）、全库回填入口（要带并发预算，
  独立一轮）、「文档软删后清理 pending ACL_RECOMPUTE」（会跑进 materialize 的 409 分支重放至
  `max_attempts` 落 `failed`，结果 fail-closed 但有噪声。永久通道 `settle.abandon` 已在 P6 第二轮
  步 F 落地，这一支**刻意不走**它——判据见 `.claude/rules/workers.md` 的「结算有三条通道」）。

### PII 只落摘要（`core/crypto.py`，P7 通讯录的前置件；2026-12-12 归口）

`user` 表不存手机号与邮箱明文：等值匹配靠 `phone_digest` / `email_digest`（带 pepper 的
HMAC-SHA256），展示靠显式尾号列 `phone_last4`（`String(4)`）。存明文会同时撞「日志脱敏」与
「送出前脱敏」两条既有约束——一旦有人把用户对象整体写进日志就泄漏。归在这里而不是 `core/` 的理由：
这两列的**唯一读者是权限主体的匹配**，改了匹配口径等于改了 ACL 的输入。

- **pepper 空白即 `RuntimeError`，绝不退化成无密钥哈希**：退化会让不同部署产出**可比对**的摘要，
  等于把整张通讯录的结构交给任何能看到库的人。2026-12-12 核对：`PII_HASH_PEPPER` 不住在
  `core/config.py` 的 `Settings` 里，因此它**不走 `make env-example` 的模板面**——读它的是调用方，
  P7 落通讯录同步时要一并决定这一项的形状（否则现场会自拼一处 `os.environ`，绕开构造期的跨字段校验）。
- **今天零生产调用方**：只有 `tests/test_db_identity.py` 用它填那三列。这是 P7 的前置件而不是
  已接线的通路，写口径时别按「同步里已经在算摘要」。（同 `dispatch_acl_change` 那条老教训：
  有实现、有测试、没有入口。）
- **摘要前必须归一化**：`normalize_phone` 去掉非数字与 `86` / `0086` 前缀、`normalize_email` 去空白
  转小写。同一号码带不带前缀算成两种摘要，表现是通讯录里同一个人匹配不上自己——不报错，只是召不回。
  `tests/test_db_identity.py::test_phone_normalization_is_format_insensitive` 按
  `+86 138-0000-1234` 与 `13800001234` 同摘要钉住；缺 pepper 那一支由同文件的
  `test_missing_pepper_fails_loudly` 钉（它断的是 `RuntimeError` 文本里的 `PII_HASH_PEPPER`，
  换成别的异常类型会红）。同文件还有一条「模型里不许出现明文 `phone` 属性」的 `hasattr` 断言，
  是给「顺手把明文列加回来」准备的，别当冗余删掉。
- `String(64)` 与 SHA-256 的 `hexdigest()` **等长，零余量**：换成 base64 或 sha512 会直接落不进列
  （MySQL strict 下报错，SQLite 静默截断），这两列又都带索引，改摘要算法是一次迁移级动作。
