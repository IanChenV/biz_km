# 【作废归档】P7 第一轮 · 企微通讯录同步先行（停在步 A，整轮未收口）

> **2026-12-15 整轮作废**：用户同日裁定「企业微信、钉钉、飞书都不要了」「全走自建组织」，
> 本轮的前提（企微通讯录是权限模型的权威源）没有兑现方了。已交付的步 A
> （commit `8696ff2`，`JobKind.CONTACT_SYNC` + 迁移 `0006_job_contact_sync_kind`）
> 在第二轮的步 A'-1 **回滚**，`0006` 那个号段随后被全清迁移重新占用（见风险 M2）。
> 后继台账：`docs/progress/p7-round2.md`。
>
> **归档而不是删除的理由**（CLAUDE.md 规矩 25 的例外条款）：下面三份读数讲的是
> `tests/test_migrations.py` 与 `rules/migrations.md`，**与通讯录无关**，是永久发现——
> 读数 A-1 是双流离线比对那处盲区的第一份实数，A-2 否证了 `0005` docstring 里一句在册主张，
> 它们各自带日期与被测文件状态，删掉等于用今天的行号重写昨天的读数。
> 因此本文件的**行号引用与计数句按冻结快照保留**，不适用活文档口径；
> 其中「步 B~G 待办」「`rules/contacts.md` 排在步 G」「基线 5473」一类**已是历史文本，不要再照做**。

> 上一轮：`docs/progress/p6-round5.md`（P6 第五轮，2026-12-15 整轮收口，基线数看那一份）；再往前 `p6-round4.md`。
> 本轮计划全文：`~/.claude/plans/jolly-orbiting-beaver.md`（四项裁定由用户 2026-12-15 点选，两条已定由用户同日点选）——
> **该计划整份随本轮作废**，重规划后的计划在 `~/.claude/plans/structured-wobbling-ladybug.md`。
> 状态词与台账写法：见 `docs/progress.md`。

目标一句话（**已作废的前提**）：让 `department` / `department_closure` / `department_membership` /
`external_identity` 四张表**第一次有 ORM 写者**，`user` 表第一次有生产来源，
`Settings` 里那六个 `wecom_*` 字段第一次有消费者——权限模型此前只存在于纸面，
`services/acl` 的部门主体集、`retrieval/principals.py` 的部门展开、`acl_grant` 的
`department:{id}` 主体全都在读一张永远为空的表。
**最后那半句仍然成立**（四张表今天仍零 ORM 写者），换掉的只是「由外部通讯录填满」这条路。

**本台账新建在步 A**：「一步一提交」要求台账与代码同批，而本轮的口径 canonical
（`.claude/rules/contacts.md`）按计划排在步 G——所以这一份先只登记读数和中间态，
判定归口的句子留到闭环那一格，别在这里提前写成口径。
（`rules/contacts.md` 最终没有落地，随本轮一起作废。）

## 步表

| 步 | 交付物 | 状态 |
|---|---|---|
| A | `JobKind.CONTACT_SYNC` 末尾追加 + 迁移 `0006` + 四处按集合大小说话的既有闸改口 | **已交付**（2026-12-15；替身级三绿，基线 5473 passed / 20 skipped；真 MySQL 未跑，归步 G；三条读数在下） |
| B | `src/kb/wecom/{endpoints,client,errors}.py`（零新 Settings 字段；端点签名逐个对官方 doc id 核实，不凭记忆构造 API） | 待办 |
| C | 带凭据探针 `src/kb/tools/probe_wecom_contacts.py`（三态退码、整条可搬走单跑、不进 `make test`） | 待办 |
| D | `src/kb/services/contacts/{sync,departments,members,users}.py`（四张表的第一批写者；缺席不判删 + 局部失败整轮抛） | 待办 |
| E | `src/kb/workers/contact_sync.py` + `build_handlers` 装第六格 + `_TRANSACTION_QUOTA` 加一行 + **摘掉步 A 留的两处中间态豁免** | 待办 |
| F | `POST /v1/contacts/sync`（200 + `{job_id, deduped, tenant_id}`）+ 加端点的连带七件 | 待办 |
| G | `tests/test_contacts_sync_mysql.py`（跑新建库 `kb_p7r1`）+ `.claude/rules/contacts.md` + `CLAUDE.md` 索引与现状段 + 基线数独占工作树 + 清行号引用 | 待办 |

---

## 步 A 的读数

**证据层级：门禁级**。三绿（`make lint` / `make type` / `make test`）+ 双流 DDL 离线比对；
**零真依赖读数**——`0006` 从没在真 MySQL 上跑过，那一份归步 G（`tests/test_contacts_sync_mysql.py`）。
所以「新 kind 已就位」这句话目前只到「模型与迁移描述同一套库，且增量位置被钉住」，
不含「8.4 上末尾追加接受哪种 ALGORITHM」（`0005` 那批评量的是 `status` 列，**不能顶替 `kind` 列**）。

### 1. 改了哪几处

`src/kb/db/models/enums.py`（`JobKind` 末尾追加一员 + 注释）；
`migrations/versions/0006_job_contact_sync_kind.py`（新建，六条口径照 `0005` 的文体抄，
只写与 status 那一版不同的地方）；
`migrations/versions/0005_job_rejected_status.py`（**改一句被否证的主张，DDL 一字未动**，见读数 A-2）；
`tests/test_migrations.py`（新增 `test_kind_enum_only_grows_at_the_end` 与
`test_reverting_the_kind_enum_lands_back_on_the_0001_definition`，`downgrade_ddl` 夹具拆成
两枚按单步区间取数的夹具）；
`tests/test_ingest_keys.py`、`tests/test_api_documents_delete.py`（两条集合守卫改口 + 重命名，见读数 A-3）；
`tests/test_job_chain_closed.py`、`tests/test_process_worker.py`（**两处中间态豁免**，见第 4 节）。

### 2. 读数 A-1：双流离线比对的盲区是真的存在的，而且只有新加那两条用例看得见

变异 **M-A1**：把 `contact_sync` **同时**在模型与迁移里插到中间（`chunk` 与 `embed` 之间）——
这是 `0005` docstring 自陈的唯一盲区，本轮第一次拿到它的读数：

```
2 failed, 25 passed
FAILED tests/test_migrations.py::test_kind_enum_only_grows_at_the_end
FAILED tests/test_migrations.py::test_reverting_the_kind_enum_lands_back_on_the_0001_definition
```

**`test_migration_ddl_is_equivalent_to_model_ddl` 在这一发下是绿的**。折叠器从 0005 起
只折迁移侧（把 CREATE 里那一列原地换成 ALTER 的文本），两侧一起挪到中间 → 仍逐字符相等。
也就是说：只看「双流等价」那道闸，一个把既有行序号挪位的迁移可以完整通过 P6 五轮的整套门禁。
补的两条用例因此不是装饰：前者钉「既有相对序不变 + 增量恰是 `("contact_sync",)`」，
后者钉降级落回 0001 那个字面定义。

一条**没做**的对称化要说清：`tests/test_migrations.py` 里 status 与 kind 现在是**两条独立用例**、
两个 `_enum_values` 调用点，没有收成参数化。理由是历史断言不动——status 那条已交付三轮，
通用化会让它换判据（参数化后红话只说「第 1 格」，而这两列的索引位置后果不同：
`kind` 是 `ix_ingest_job_kind_status` 的**前导列**）。

### 3. 读数 A-2：`existing_nullable` 那句主张被否证——两个 kwarg 是冗余的

`0005` 的口径 4 此前写：「Alembic 靠 `existing_nullable` 决定渲染时是否重述，所以它必须给——
给错不会崩，会**改错**」。四发变异在两个文件上各跑一次（改 `upgrade` 的 `op.alter_column`，
跑 `alembic upgrade …:… --sql` 看渲染 + 跑 `tests/test_migrations.py` 看门禁）：

| 量具 | 改法 | 渲染 | 门禁 |
|---|---|---|---|
| M-A2 | 只摘 `nullable=False` | `NOT NULL` | **27 passed**（存活） |
| M-A2b | 只摘 `existing_nullable=False` | `NOT NULL` | **27 passed**（存活） |
| M-A2c | 两个都摘 | `NULL` | 1 failed，红在双流比对 |
| M-A2d | 把 `existing_nullable` 写**错**成 `True` | `NOT NULL` | **27 passed**（存活） |

结论与那句主张相反：**任给其一即重述，写错它也不改错**，只有两个一起缺才改错。
裁决按「改文档不改代码」的先例（步 W / 步 X 同一处置）——**代码保持两个都给**，
`0005` 那句改成「两个 kwarg 冗余，一起给是为了摘掉任一个仍是对的」，`0006` 的同名口径带上本列现场读数。

不顺手改成「只给一个」的理由要说白：M-A2 与 M-A2b 各**单独**存活，
说明**没有任何一道闸在守这两个 kwarg**；把冗余当成判据删掉一处，等于让下一次
Alembic 版本变更（若哪天真的分工了）静默把列放宽成可空。冗余在这里是便宜的保险，不是装饰。

### 4. 读数 A-3：计划把这三处闸排在步 E，实测它们在步 A 就红（且计划点名的两处没红）

加完枚举、迁移，未动 `workers/` 之前跑全量：

```
5 failed, 5467 passed, 20 skipped, 63 warnings in 100.86s
```

五发红（四处文件）：`test_api_documents_delete.py` 的 `_FROZEN_KINDS` 守卫、
`test_ingest_keys.py` 的 `HOP_KINDS` 补集守卫、`test_job_chain_closed.py` 的
`test_every_job_kind_is_either_registered_or_exempt`、`test_process_worker.py` 两发
（`test_the_unclaimed_registry_is_announced_on_the_way_in_and_on_the_way_out` 与
`test_the_two_announcements_have_different_sources`）。

计划那句「会红的既有闸」原本把这些写在步 E 名下——**排错了**：会红的不是「装了第六格」那一族，
是「按 `set(JobKind)` 大小说话」那一族，而它们在枚举落地当天就红。反过来，计划点名的
`test_workers_loop.py`（`set(summary.unhandled) == set(JobKind) - {JobKind.PARSE}`）与
`test_documents_flow.py` / `test_documents_flow_server.py` 两处「注册表不是五格」的字面量
**此刻都不红**——它们数的是 handler 注册表，不是枚举全集。那三处仍归步 E，
但归因要改：**不是因为「新 kind 会撞集合」，是因为「注册表加了一格」**，两件事不该混成一条风险。

两条守卫的重命名顺带把数量从名字里拿掉（`..._are_every_kind_but_the_one_with_no_handler` →
`..._but_the_exempted_ones`；`..._excludes_exactly_the_two_non_hop_kinds` →
`..._the_non_hop_kinds`）。这不是洁癖：豁免集现在是**两员且理由不同**
（`REINDEX_ALL` 无 handler；`CONTACT_SYNC` 有 handler 的计划但不挂 `document_id`），
把「几员」写进名字的用例在下一员进来时会变成一句假话，而假话写在**用例名**上比写在 docstring 里难查——
红话与 IDE 都只给你那一行。同一条口径外推自第五轮步 Z（散文不写端点总数）。

### 5. 基线数与差额

全量 `uv run pytest -q` → **5473 passed / 20 skipped / 63 warnings**（83.28s）。
第五轮收口基线是 5470 / 20，**+3 逐条对上**，不是覆盖率错位造出来的假回归
（规矩 24；本轮这一通没有并发改动）：

- `test_kind_enum_only_grows_at_the_end`（新增）
- `test_reverting_the_kind_enum_lands_back_on_the_0001_definition`（新增）
- `test_a_non_hop_kind_is_refused_before_it_reaches_the_queue` 参数化补 `CONTACT_SYNC` 一格

`make type` 181 文件绿；`make lint` 绿（两处 E501 是新写 docstring 的行宽，缩短措辞而非断行凑数）；
`make fmt` 重排两处后 `ruff format --check` 干净。五处受影响文件单跑 160 passed。
覆盖率数本轮**不取**：`kb-round-closure` 要求取基线数那一通独占工作树，而步 A 之后还有六格要动
`src/`——按轮取数排在步 G，登记在这里是为了别让它被读成「已验 98%」。

### 6. 两处中间态（步 E 必须摘，摘晚了会红）

本轮的诚实形状是「**枚举与迁移已就位，handler 与生产者都没有**」，所以有两处刻意留的豁免：

- `tests/test_job_chain_closed.py::_WITHOUT_HANDLER` 含 `contact_sync`；
- `tests/test_process_worker.py::EXPECTED_UNCLAIMED` 含 `JobKind.CONTACT_SYNC`。

两处都在注释里写明是中间态。**摘它们的动作由门禁逼，不由人记**：
`test_the_exempted_kinds_are_fully_unwired` 反查全仓不许出现 `contact_sync` 的字面量排点，
所以「先加了排点、后摘豁免」这个错序会当场红而不是静默；反方向（先摘豁免再加 handler）
红的则是那两条集合守卫。这一对把中间态的两种坏法都挡住了。

### 7. 未验 / 在册（别读成已做）

- **`0006` 在真 MySQL 8.4 上未跑**：ALGORITHM 可接受性、1265 降级形状、`kind` 列的
  `information_schema` 回读，全部归步 G 那份 `tests/test_contacts_sync_mysql.py`。
  `0005` 那批读数**只属于 `status` 列**。
- **docstring 里那句「插到中间会连索引项一起重新解释」是推理不是读数**（`kind` 是前导列）——
  已在本文件与 `0006` 里标出来，步 G 若量到就改成读数，量不到就继续标未验。
- 本轮零 `workers/` 改动、零 API 面改动，因此 `docs/api.md` 与 `_COMMIT_QUOTA` / `_CALLS` 那族
  门禁不牵连（不是漏了，是没有）。
- 计划文件 `jolly-orbiting-beaver.md` 的「三条主要风险」第 1 条仍写「本机大概率不在列」，与同日
  用户确认「企业可信 IP 已配好」冲突——同批更正，避免下一步开工时按过期风险做决定。
