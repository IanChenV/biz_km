---
paths:
  - "src/kb/api/identity.py"
  - "src/kb/db/models/acl.py"
  - "src/kb/workers/dispatch.py"
  - "src/kb/workers/handlers.py"
  - "src/kb/vectorstore/client.py"
  - "src/kb/db/models/identity.py"
  - "src/kb/vectorstore/filters.py"
  - "src/kb/services/acl/principals.py"
  - "src/kb/services/acl/materialize.py"
  - "src/kb/services/acl/index_state.py"
  - "src/kb/services/indexing/acl_sync.py"
---
# acl · 第 02 片（自动分片，内容逐字搬自 `acl.md`）

> 母文件 `acl.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- 这段沿革与逐格读数在 `docs/progress/rules-readings/acl.md`「2026-12-17 步 D’ 构造点判据复跑逐行读数」一节（2026-12-20 外迁）。
  **一条否定读数值得记**：计划本来预期「Core 侧写语句在构造点判据上复现」发生在 `seed.py` 上，
  **没有发生**——`seed.py` 四行全走 ORM 构造器，所以那条量具对它完全看得见；
  仍只对 `department_membership` 瞎。也就是「量具漏内容」那一族**没有因为新模块自动加重**，
  它是那一张表的属性而不是本包的属性（判据 `grep -rn "insert(Department" src/` 现量 1）。
  另有一张表在 C' 那六行的射程**之外**：`tenant` 今天第一次有写者
  （判据 `grep -rn "Tenant(" src/kb/` 现量 2 处，其中一处是 `db/models/identity.py` 的类声明），
  所以这条六行判据本身需要扩容才能覆盖引导，本轮**没扩**——它现在量的是「主体展开读的那四张 + 标签两张」，
  不含 `tenant`。

于是这一层 2026-12-16 的形状是「**读写两侧都就位，但账面还是空的**」：
`document.acl_level` 基线与 `acl_grant` 两路真算得出、也真有写端（步 Q），
部门与人员四张表从今天起有写端（步 C'）——而**没有任何一行真数据会自动出现**：
库里仍是空的，直到有人调这些端点。`api/identity.py` 因此仍把
「查无此人 / 跨租户 / 已软删」挡在任何文档读之前（403，与 `retrieval/principals.py` 的
`_unknown_user` 刻意逐字同句），所以库里没名册时的下场是**进不来**，不是「进来但算出空集合」——
这两者对调用方完全不同，别混着写。**「有写端」与「有数据」是两件事，
写任何「权限怎么算」的对外话术要按这两件分别写**，别用前者顶替后者。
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
