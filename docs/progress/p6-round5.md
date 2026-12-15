# P6 第五轮 · 文档读端一族 + 去重竞态（整轮已收口：步 Z~AE 六格真跑 + 一步文档闭环 AF）

> 上一轮：`p6-round4.md`（步 T~Y 六格，整轮收口）；再往前 `p6-round3.md`。
> 本轮计划全文：`~/.claude/plans/indexed-booping-sunrise.md`（九条裁决已由用户定，含三条追裁）。
> 状态词与台账写法：见 `docs/progress.md`。

目标一句话：把「一篇文档上传之后没有任何端点读得回它」这一半补上（详情 / 列表 / 软删三枚），
用一条端到端串链用例把「跑通」这句话换成有读数的东西（Lite 档 + 真栈档各一份），
并在同轮后半把到期两轮的**受理侧去重竞态**落成锁定读。本轮另立一条口径：散文里不写端点总数。

**本台账新建在步 Z 而不是收尾那一格**：「一步一提交」要求台账与 rules 回填同批，
而「一轮一份」要求它不在 `p6-round4.md` 末尾续写——两条判据合起来只能是现在就开册。

## 步表

| 步 | 交付物 | 状态 |
|---|---|---|
| Z | 文档面预备（零行为改动）：消掉**五处**端点总数句 + 四处同族；修 `http-entry.md` 那句同文件自相否证；新立「散文不写端点总数」口径 | **已交付**（2026-12-14，纯文档；门禁三绿 5300 passed / 15 skipped；读数在下） |
| AA | `GET /v1/documents/{document_id}` 详情读端（含先建 scratch 库 `kb_p6r5`） | **已交付**（2026-12-14；替身级 30 发 + 真 MySQL 6 格；基线 5330 passed / 16 skipped） |
| AB | `GET /v1/documents` 列表端点 + 分页五口径（新立） | **已交付**（2026-12-14；替身级 29 发 + 真 MySQL 5 格；基线 5359 passed / 17 skipped） |
| AC | `DELETE /v1/documents/{document_id}` 软删 + 第四枚结算通道 `discard_pending` + worker 侧冻结排点 | **已交付**（代码与替身级用例 2026-12-14 落，真库读数与变异复验 2026-12-15 落；替身级 104 发 + 真 MySQL 6 格；基线 5463 passed / 18 skipped） |
| AD | 端到端串链用例（上传 → 列表 → 详情 → 授权 → 引用 → 删除），**Lite 档 + 真栈档各一份**，零 `src/` 改动 | **已交付**（2026-12-15；替身级 3 发 + 真依赖四样齐 3 发；反证「停容器必须真红」拿到；变异复验五发全杀；基线 5466 passed / 19 skipped） |
| AE | 去重竞态落地（`_has_duplicate` 拆两条单表锁定读并提到事务首句；kb 锚点降为 G3 的退路） | **已交付**（2026-12-15；替身级新增 4 发（`test_ingest_intake.py` 76 → 80）+ 真库八格 + HTTP 面三格复跑；G3 量到 1205 ⇒ **锚点不启用**；基线 5470 passed / 20 skipped；代价是后到的那发裸 1205 → 500，登记为已知暴露面不加码） |
| AF | 文档闭环（`kb-round-closure` 顺序）+ teardown 三张表 + `CLAUDE.md` 现状段 | **已交付**（2026-12-15；零行为改动、零新真跑读数；canonical 三处落位，行号引用一族按**三种形状**分别复扫（`.py:NN` / `.md:NN` / 裸 `:NNN`），`rules/**`+`CLAUDE.md` 40→0、本轮台账 25→0、本轮 `src/` footprint 4→0，另抓到 3 枚**写的时候就错**的 md 指针；门禁两通 5470 passed / 20 skipped、`src/kb` 14326 句缺 321 = 98%；teardown 四张清单现量，三枚 scratch 库交用户裁） |

---

## 步 Z 的读数

**证据层级：门禁级**。本格零代码改动、零真依赖读数——它是文档面预备，主张只有两条：
「散文里不再有会被加端点顶假的枚数断言」与「行为一字未动」。两条各有机器证法，逐条在下面。

### 1. 改掉的射程：五处总数句 + 四处同族

五处**全库端点总数**句（2026-12-14 回码：五处当时都写「十枚」，不是步 Y 之前那份清单记的「九个」——
升数升的正是它们）：

| 现位 | 原文 | 改后 |
|---|---|---|
| `docs/api.md` 错误码表前言 | 「**今天的十枚端点能产出的** `error.code`」 | 「**下面各端点能产出的**」+ 指向本文「## 端点」那一节，并写明那边是双向对拍的真列表 |
| `docs/api.md` 门禁第 4 条 | 「对**十枚端点**各发一发真请求取键」 | 「对「## 端点」那一节里的**每一枚**各发一发真请求取键」 |
| `tests/test_api_docs.py` 的 disabled 夹具注释 | 「`disabled` 下**十枚端点**里只有两个探针可达」 | 「`disabled` 下只有 `/healthz` 与 `/readyz` 两枚探针可达」（改成点名，比数数更可核） |
| `README.md` 「当前状态」段 | 「业务端点**十枚**：」 | 「业务端点逐枚列在下面（完整清单以 `docs/api.md` 的「端点」一节为准）」+ 就地写明为什么不写总数 |
| `README.md` 「测试与门禁」段 | 「**十枚端点**各发一发真请求」 | 「文档「端点」那一节里的每一枚各发一发真请求」 |

四处同族、同样会在加端点那天变假（**不在计划点名的五处之内，是复扫时另捞的**）：

1. `docs/api.md` 错误码表前言第二句：「其余各行由另外**五个端点**产出——三个只读探针、
   `POST /v1/documents`、`POST /v1/chat/stream`」——这句**已经变假**（授权写端那一族与作业进度读端
   各自也产了行，五枚这个子集数停在第三轮）。改成「产点逐行写在「触发条件」那一列里」+ 点名族。
2. `README.md` 「测试与门禁」里「**第三轮起**其中三枚带路径参数、**第四轮起**是四枚」——步 AA/AC
   各会再加一枚带路径参数的端点，这句到步 AA 就假。改成「带路径参数的那几枚（授权那一族与作业进度
   读端起，此后每加一枚都算在内）」。
3. `tests/test_api_docs.py` 的 kb_admin 夹具注释「升成 kb_admin 对另外**六个端点**一个字节都不变」→
   「对授权那一族以外的端点一个字节都不变」。
4. `tests/test_api_docs.py` 成功码用例 docstring「本轮**六个端点**全是 200」→
   「把码写死在测试里（哪怕是今天恰好全对的 `200`）」——顺带修掉「本轮」这个会随轮次推移变指称的锚点。

### 2. 复扫处方：两条，且第一条不足以证消干净

```bash
grep -rn "[一二三四五六七八九十][个枚]端点" docs README.md tests src .claude CLAUDE.md
grep -rn "端点.\{0,4\}[一二三四五六七八九十][个枚]" docs README.md tests src .claude CLAUDE.md
```

**这一格踩到的事实**：计划原验收句只写了 `九[个枚]端点\|十[个枚]端点` 一条处方。它在改前只命中
四处，`README.md` 那句「业务端点**十枚**」因**词序相反 + markdown 加粗**躲过；把处方放宽成
`[一二三四五六七八九十][个枚]端点` 仍然躲（同一族）。真正抓到它的是「端点在前、数词在后」那条。
所以两条都要跑，且**任何一条单独跑出的零命中不构成结论**——这条已写进
`.claude/rules/http-entry.md` 的「散文不写端点总数」那一节。

两条跑完的净命中全部落在**四类豁免**里（逐条点过，不是「大概都是噪声」）：

- **台账与 `CLAUDE.md` 现状段的历史序数**：`docs/progress.md` 与 `docs/progress/p6-round4.md`
  各两处（后两条是当时那两条 grep 处方本身）、`CLAUDE.md`「步 W 落了第十枚端点」。说的是「当时第几枚」，
  是锚点；抹掉它反而毁掉可追溯性。
- **数固定一族而非全库总数**：`api/acl.py` 的「三枚端点」（`rules/http-entry.md` 的「三枚端点把 `acl_grant` 接到 HTTP 面」那句、
  `api/jobs.py` 模块 docstring 的授权段、`test_api_acl.py` 六处、
  `test_job_chain_closed.py` 的「端点型根」那段、`test_api_jobs.py` 的「普通上传者读得到」那一格）。那一族由 route
  文件钉住，加别的端点不变假——但新加一枚进**那一族**时同样要顺手改，这条限定也写进了 rules。
- **`docs/archive/` 的冻结快照**：`CLAUDE.md.2026-12-12.md:1955`（拆分前的全文快照，按定义不再改）。
- **「一个」当量词用**：「少写一个端点都会红」（`README.md` 的门禁段）、「门禁比的是缺一个端点的集合」
  （`docs/api.md` 的门禁节）、「本端点只吃一个文档」、「加一枚端点的连带必改是五件」。断的不是枚数。

### 3. 顺带修掉的一处同文件自相否证（步 E 那一节末）

`http-entry.md` 的「第一个带请求体的写端点」一节曾写着「读 `job_id` 进展的端点**今天仍不存在**」，
而同文件下面的「作业进度读端」一节明写 `GET /v1/jobs/{job_id}` 已于 2026-12-14 步 W 挂上——
**同一份文件内自相否证**，与步 Y 收窄的 `workers.md` 那处（`docs/progress/p6-round4.md` 步 Y 那节记的
「`workers.md` 那句自相否证收窄为 PARSE / CHUNK 两支」）**同族**。按同一裁决「改文档不改代码」处理，
形状照 `workers.md` 的既有先例：**rules 只留收窄后的现状断言 + 日期，纠错流水写在这里**。

同格把步 W 那节的「加一枚端点的连带必改」清单校正过：旧句记「六件，其中四处没有闸」并把
「**四处「九个端点」→「十枚」**」列在其中一件，那份位置清单里两处行号已漂
（`docs/api.md` 与 `README.md` 各一处，改后各下移 9 行 / 14 行）且漏了 `README.md`「当前状态」段那句；现在计数句整族已消，
那件从清单里摘掉，句子改成「五件，其中三处没有闸」。**旧行号为什么会漂本身就是这条口径的理由**，
但逐处流水只记在本台账，不留进 rules。

### 4. 两条都核过但**判定不改**的在场句

- `.claude/rules/workers.md`「判死后重传同一文件仍是去重命中……出口是后台用 `attempt + 1` 键
  重排，而**那个端点今天不存在**」——**仍为真**：它指的是「重排」那一族（`http-entry.md` 步 W 那节末
  「只有读没有出口（重排 / 取消属文档管理那一族）」同一件事），不是步 W 那枚只读进度端点。
  不改。留在这里是为了让下一次 grep 到「今天不存在」的人不必再重推一遍。
- `README.md`「九个键里没有 `last_error`」——数的是**响应字段**（作业进度那一发的 `data` 键集），
  那族有 `test_api_docs.py` 的键集对拍钉着，改代码会红。不属本口径射程，保留。

### 5. 零行为改动的机器证法与本格门禁

```
git diff --name-only src/                 → 空（本格没碰 src 一个文件）
置空 docstring 后 ast.dump 对拍 tests/test_api_docs.py → EQUAL
ruff check src tests                      → All checks passed!
ruff format（make fmt）                    → 355 files left unchanged（一字未格，改动本身已合规）
mypy src                                  → Success: no issues found in 178 source files
uv run pytest -q -rs                      → 5300 passed / 15 skipped in 83.41s
```

**ast 那把闸这轮的形状变了**：步 Y 用它证的是 `src/` 18 个文件，而本格 `src/` 一个字都没动
（`git diff --name-only src/` 直接为空，比 AST 对拍更强），唯一被改到的 `.py` 是
`tests/test_api_docs.py` 的四处注释与 docstring——对它跑了同一条闸（置空 docstring 后比
`ast.dump`）⇒ EQUAL。

`make test` 的 passed / skipped 与第四轮步 Y 台账末尾那份基线**一字不差**（5300 / 15），
`-rs` 明细的十五行也与步 Y 之后同集——本格既没有新增门控、也没有让任何一枚从跑变成跳。

### 6. 本格未验（不是遗漏）

- 计数句消掉之后，「加一枚端点要顺手改哪几处」这件事**只剩人核**（原清单里那一件本来也没有闸）。
  真正的兜底是 `test_api_docs.py` 的三条会红门禁，而它们本来就会红——本格没有改它们，
  所以「散文不再撒谎」这句话**只到「今天这几处已清」为止**，不到「以后再也不会漂」。
  下一次加端点（步 AA）就是这条口径的第一次实战检验：**步 AA 的提交里若还得顺手改枚数，
  就说明本格没消干净**。
- `docs/api.md` 的错误码两张表本格只改了前言那两句，**表体逐行未复核**（哪一行由哪枚端点产出）。
  步 AC 要往里加 `job_document_deleted` 时才需要逐行核，届时再验。

## 步 AA 的读数

`GET /v1/documents/{document_id}` 落地，兑现 `docs/api.md` 挂着的那笔在册欠账
（「回执交出坐标，而坐标没有读者」——步 W 在作业侧还掉的同族债，这一格在文档侧还）。

### 1. 交付清单

| 件 | 内容 |
|---|---|
| `src/kb/api/fields.py` | `DocumentIdPath` 从 `acl.py` 搬入（定义 + 「不带 `strict=True`」的理由段跟着注解走），`acl.py` 与 `documents.py` 各 import 一次；`acl.py` 原处留指针注释 |
| `src/kb/api/documents.py` | 第二枚路由 `read_document` + 显式渲染 `_document_reads`（十四键平铺，不用 `asdict`——`DocumentDetail` 没有 `IntakeResult.__post_init__` 那道构造期闸） |
| `src/kb/services/documents/` | 新包：`reads.py`（窄读、指针判版、三枚 `_checked_*` 枚举自判、`_is_plausible_id` 短路、`_unreadable_row` 的「表名只在跨表时进列名」指向规则）+ `__init__.py` 出口 |
| `tests/test_api_documents_detail.py` | 替身级 **30 发**：十四键、指针赢过最新行、激活前三列同 null、三事同句 404、脏枚举 409 指向、`Document.status` 不外发、提交点/行锁的 AST 负断言 |
| `tests/test_api_documents_detail_mysql.py` | 真库 **6 格**（新文件，租户哨兵 990_108） |
| `tests/test_api_docs.py` | `_CALLS` 补一发（用 seed 那篇无版本行的文档——字段表比键集不比值，null 不减键） |
| `docs/api.md` | 新小节按路径字典序插在 `.../acl` 之前：14 行字段表 + 五条口径 bullet + 失败表（409 两支：脏枚举点名 / 悬空指针） |

### 2. 门禁与基线

```
ruff check src tests                      → All checks passed!（初跑 3 发 E501，都在替身级文件的
                                             docstring/注释，按语义断行修掉，不改措辞）
mypy src                                  → Success: no issues found in 180 source files
uv run pytest tests/test_api_docs.py -q   → 14 passed（_CALLS 补发 + 小节落位后才跑，先跑即绿=三闸同过）
uv run pytest -q -rs                      → 5330 passed / 16 skipped in 77.77s
```

5330 = 基线 5300 + 本格 30，skip 16 = 15 + 新 `*_mysql.py` 的模块级跳（`-rs` 明细点名
那枚新 `*_mysql.py` 的文件级 `skipif`）。**提交里枚数句零改动**——步 Z 第 6 节那句「若还得顺手改
枚数就说明没消干净」的第一次实战检验：过了。

### 3. 真库档读数与反证

```
RUN_INTEGRATION=1 MYSQL_DATABASE=kb_p6r5 … pytest tests/test_api_documents_detail_mysql.py -q
→ 6 passed / 1.29s（库在主栈 kb-mysql 容器里，步 AA 开头新建并升到 head）
反证 MYSQL_PORT=1 → 6 errors，红话 OperationalError (2003, Can't connect …)——是红不是 skip
```

六格各自「只有真库给得出」的点：`CAST(col AS CHAR)` 在 native ENUM 上回 **value 串**（`upload`
而非序号——那是整套窄读自判在真库上的地基，SQLite 上列本就是 VARCHAR，量不到）；两族脏枚举 409
各一发（`document.source` 不带表名 / `document_version.status` 带全名，且 `detail["value"] == ""`
——真库折空串的形状，替身级是原样词）；严格模式反证（成员外的值**写不进** `document.source`，
1265——那两支 409 在「严格真库 + 我方写路径」上不可达，防的是非严格部署与历史行）；越界 `2**70`
是「谓词恒不成立」而不是绑定期 `OverflowError`（两方言对外同为 404、**理由不同**）；软删隐身
`deleted_at IS NULL` 在真 InnoDB 上跨连接可见（步 AC 写侧的地基读数）。

### 4. 首跑红话与新实测：`onupdate` 不吃「同值重设」

真库档第一次写出来跑，红在时间戳的逐字拍上：

```
assert '2026-12-14T12:34:45.041202' == '2026-12-14T12:05:06.654321'
```

机制（`db/models/common.py` 的 `TimestampMixin.updated_at` 带 `onupdate=utc_now`）：
seed 时 kwargs 已把 `updated_at` 插成目标值，随后 `setattr` **同值**不构成脏——UPDATE 语句根本
不带这一列，于是 SQLAlchemy 在 flush 时按 onupdate 把列盖成 `utc_now`。「我显式写了值所以 onupdate
不会动它」只在**该列出现在同一条 UPDATE 的 SET 里**时成立（替身级 30 发里指针那条 UPDATE 显式带
`updated_at = UPDATED`，所以那边一直没炸）。修法：seed 把两枚时间列都写成 CLOCK，只有指针那次
UPDATE 才显式写 UPDATED——两侧用例同批改，红话进注记。

### 5. 三发变异复验（每发记红点与绿的一侧）

| 变异 | 结果（逐字） | 绿的一侧 |
|---|---|---|
| M-A 摘掉 `reads.py` 的越界自查（`if not _is_plausible_id(…)` → `if False:`） | `FAILED …::test_an_absurd_document_id_is_404_not_a_driver_error` — `E Failed: DID NOT RAISE NotFoundError`（`for absurd in (True, OVERSIZED, 0, -1)` 第一颗 `True` 就中——垃圾被读成「租户的第一篇文档」） | 同文件其余 29 发**全绿**，含 HTTP 越界那组（pydantic `le=` 先跑）⇒「端点 422 / 服务层 404 互不顶替」由绿侧证成 |
| M-B 详情嵌一层 `current_version: {...}` | 替身级 6 红（`test_the_success_body_has_exactly_fourteen_keys` / `…record_shape` / `…null_progress_columns` / `…pointer_wins…` / `…shares_the_upload_receipt_vocabulary` / `…stays_unexposed`）+ `tests/test_api_docs.py::test_the_documented_response_fields_are_the_real_ones`：`E AssertionError: GET /v1/documents/{document_id} 的响应字段表与实际不符 / Extra items in the left set: 'version_no' 'current_version_id' 'status'` | 文档小节集合对拍那条仍绿（键名没变、只挪层级——**平铺才有闸**这句话的红侧与绿侧各拿到一次） |
| M-C `status` 渲染成 `DocumentStatus` 词汇（`"draft"` 顶替指针版的 `parsing`） | 替身级 4 红，设计靶 `test_the_unwritten_record_status_column_stays_unexposed` 在场；话术对齐格红话 `E AssertionError: assert 'draft' == 'parsing'` | `test_api_docs.py` 14 条全绿（键集没变、值不在对拍射程）⇒「同一词汇表」只由行为用例守着，文档闸顶替不了它 |

恢复纪律照旧：未跟踪文件 `cp` 基线 + 替换式 `assert count==1` 不唯一即中止，复验后 sha256 回
`e2df1a2c…`（documents.py）与 `c95a1cc4…`（reads.py），与变异前逐字一致。

### 6. 夹具侧新事实

- `factories.make_tenant(session, slug=…)` **不开放 `id_`**——真库档的固定租户必须直构造
  `Tenant(id=…, name=…, slug=…)`（自增号会让 `_wipe` 的 `where tenant_id = :t` 删不到本轮的行）；
  形状回码那一格（`test_api_jobs_mysql.py`）。租户哨兵占用集记为
  990_101~105 / 107 已占，本格取 **990_108**。
- `_Live` 夹具的 seed 文档**没有版本行**（指针 NULL），详情对拍拿到 200 + 进度三列 null——
  字段表比键集不比值，`null` 不减键，所以门禁这一发不必另造「已激活」世界。

### 7. 本格未验（不是遗漏）

- **详情读的并发形状**：本格普通窄读不取 `FOR UPDATE`（判定，AST 负断言钉写法），但「读端与
  激活/软删写端交错时读到什么」没有真库读数——去重竞态族整格挂在步 AE，激活竞态未单列。
- `Document.status` 与 `deleted_at` 零写者 ⇒ 两列**恒为默认值/NULL** 这件事只在替身级 seed 与
  `test_ingest_activation.py` 的在册断言里成立；真库上它恒 `draft` 没有单独取数（不外发所以不取）。
- 详情端点经 HTTP 打到真 MySQL **未做**：`create_app` 没有接真库的缝（与 jobs 档同一取舍，
  信封侧由替身级 30 发覆盖，真库 6 格直调服务层）。
- 悬空指针 409（`current_version_id` 指向不存在的版本行）只有替身级读数——真库上它需要绕过
  外键才能造出来，本格没造。

## 步 AB 的读数

`GET /v1/documents` 落地：全仓**第一枚查询参数**（此前 `grep -rn "Query(" src/kb` 零命中）、
第一枚分页读端、第一个带 `meta` 的成功体。五条分页口径新立（游标而非页码、不交 `total`、
`id DESC` 全序且游标键与排序键同列、列表根本不读枚举列、越界不夹取落 422），canonical 回填
在 `reads.py` 模块 docstring 与 `docs/api.md` 小节，`rules/http-entry.md` 那一节随步 AF 落。

### 1. 交付清单

| 件 | 内容 |
|---|---|
| `src/kb/services/documents/reads.py` | 列表半：`list_documents` + `DocumentListItem` / `DocumentPage` 值对象；五列 SELECT 不碰枚举列（规矩 11 的第三条出路「要么别读」，与详情格**刻意相反**且相反是判定）；`deleted_at.is_(None)`、`order_by(Document.id.desc())`、`limit(page_size + 1)` 多取一行判 `has_more`；服务层自查 `page_size < 1` 与 `_is_plausible_id`（越界空页不触库）、游标 `min(before_id, BIGINT_SIGNED_MAX)` 夹取 |
| `src/kb/api/documents.py` | 第三枚路由 `read_documents`：两枚 `Annotated` + `Query` 形状、`DOCUMENTS_PAGE_SIZE_DEFAULT = 20` / `DOCUMENTS_PAGE_SIZE_MAX = 100` 具名常量（不做签名里的字面量）；成功体首次带 `meta`（`has_more` / `next_before_id`） |
| `tests/test_api_documents_list.py` | 替身级 **29 发**：默认页降序、游标链 6 行/每页 2 条走满三页且 flags `(True, True, False)`、每行恰好一次、三向越界 422、`kb_id` 收窄、空页 `next_before_id=null`、软删隐身、只读语句的 AST 负断言 |
| `tests/test_api_documents_list_mysql.py` | 真库 **5 格**（新文件，租户哨兵 990_109——接续 107 jobs / 108 详情） |
| `tests/test_api_docs.py` | `_CALLS` 补一发 `GET /v1/documents` |
| `docs/api.md` | 新小节按路径字典序插在 `/v1/documents/{document_id}` 之前：查询参数表 + `data` 两键 + `meta` 两键 + 五条口径 bullet + 失败表；**列表元素内部列不经字段表对拍**这句话写在小节里（门禁只比 `set(body["data"])` 顶层） |

### 2. 门禁与基线

```
ruff check src tests                      → All checks passed!（过程中 3 族：RUF002 docstring 标点、
                                             I001 import 序、F401 未用 import，--fix + 语义断行）
mypy src                                  → Success: no issues found in 180 source files
uv run pytest tests/test_api_docs.py -q   → 14 passed
uv run pytest tests/test_api_documents_list.py -q → 29 passed
uv run pytest -q -rs                      → 5359 passed / 17 skipped in 78.32s
```

5359 = 步 AA 基线 5330 + 本格替身级 29。**passed 不因新增真库格而涨**——那 5 格默认模块级
skip，涨的是 skip（16 → 17，`-rs` 明细点名那枚新 `*_mysql.py` 的文件级 `skipif`）。规矩 24 的
反向读法在这里成立一次：只看 passed 会以为真库档没写进仓。

### 3. 真库档读数与反证

```
RUN_INTEGRATION=1 MYSQL_DATABASE=kb_p6r5 … pytest tests/test_api_documents_list_mysql.py -q --no-cov
→ 5 passed / 0.89s
反证 MYSQL_PORT=1 → 5 errors，红话逐字
  pymysql.err.OperationalError: (2003, "Can't connect to MySQL server on '127.0.0.1'
  ([Errno 61] Connection refused)")
→ 是红不是 skip（与步 W 反证同形）
```

五格各自「只有真库给得出」的点：**正对照**——真库列得出三行且按 id 降序（谓词写错时这格必红，
见下面 M-A 的实际读数）；软删隐身跨连接可见（裸 SQL UPDATE + 另一条 Session，删前同用例正对照）；
`LIMIT -1` 当场 **1064**（第 4 节的类型纠正）；夹取地基两侧各一次数——`id < 2**70` **匹配全部**
（所以服务的 `min(...)` 是免费保险不是语义改动）、`id = 2**70` **零行**（步 W 的「恒不成立」换到
document 主键重新点名，列不同不顶替）；**脏枚举行列表 200、详情 409** 同一行同一刻并列取数
（「详情窄读自判」与「列表根本不读」这对刻意相反第一次有真库并列读数）。

### 4. 首跑红话与新实测（三发）

1. **FastAPI 0.165 的 `Query` 不接受 `Annotated` 内默认值**：`Annotated[int, Query(20, ge=1, …)]`
   在**装饰期**抛 `AssertionError`（`fastapi/dependencies/utils.py:467`），应用直接装配失败。
   默认值只能写在 Python 签名侧（`= DOCUMENTS_PAGE_SIZE_DEFAULT`），约束留在 `Query(...)` 里。
   全仓第一枚查询参数撞的语法硬约束，不是风格选择——`Path` 没有这条，抄现成形状反而躲不开。
2. **「坏可空形状丢约束」外推到 `Query` 被否证**：`api/search.py` 那条 `Body` 读数
   （`Annotated[int, Body(...)] | None` 让越界被读成「没传」）**没有**落在 query 上——
   `?before_id=0` 在 `Annotated[int | None, Query(ge=1, …)]` 与
   `Annotated[int, Query(ge=1, …)] | None` 两种写法下**都回 422**。本格用例断的是第一枚写法，
   否证记的是「不能拿 Body 的机制解释 Query 的行为」；`Annotated[int | None, …]` 仍是钉死的写法，
   只是它的理由降级为「与既有口径一致」而不是「另一写法会静默」。
3. **`LIMIT -1` 的异常类型纠正**：初稿按步 W 那条 `2003` 读数断 `OperationalError`，真库回的是
   **`ProgrammingError`**——pymysql 把 1064 映射进 `error_map`，`2003` 那种不在表里的才落回
   `OperationalError`（`pymysql/err.py:154`）。**同族「SQL 被库拒绝」在驱动侧不是一枚异常类型**，
   这句是我起初写错、被真读数改的。

### 5. 三发变异复验 + 一发计划外组合探针

| 变异 | 结果（逐字） | 绿的一侧 |
|---|---|---|
| M-A `deleted_at.is_(None)` → `is_(False)` | **两档同红，计划预期被否证**。替身级 `13 failed / 16 passed`，红话 `AssertionError: assert 0 == (5 + 1)` `+ where 0 = len([])`（`test_the_default_page_lists_the_tenants_documents_newest_first`）；真库 `4 failed / 1 passed`，红话 `assert 0 == 3`，`() = DocumentPage(items=(), has_more=False, next_before_id=None).items`（真库档的 `test_the_real_database_lists_rows_newest_first`） | 唯一没倒的真库格是不经该谓词的那发（裸 SQL 计数格）⇒ 两档互为对证。「SQLite 全绿、真库才红」原是「NULL 比较在 SQLite 上宽容」的**外推**——处置按「改文档不改代码」：`reads.py` 口径五其三与真库档两处 docstring 已按读数重写 |
| M-B 摘 HTTP 的 `ge=1` | **替身级 29 发全绿（等价变异）**。机制：服务层那道 `page_size` 下界闸（`reads.py`）接住 `page_size < 1` 抛裸 `ValueError`，而测试装配是 `app_env=local`，`main.py` 的 local-only handler 把它糖成 422——**同一个 422 分不出是哪枚闸产的**（生产档该支走 `Exception` 分支 = 500） | 全绿本身就是读数：`ge=1` 在生产的作用是「把下场钉成 pydantic 422（带 `meta.problems`）而非 500」，这条替身级结构上区分不了，已写进 `documents.py` 下界段与越界格射程说明 |
| 组合探针（计划外，M-B 全绿后加跑：`ge=1` 与服务闸 `< 1`→`< 0` **双闸齐摘**） | 量出计划预言的**停摆形状逐字**：`?page_size=0` → `status 200`、`documents []`、`meta {'has_more': True, 'next_before_id': None}`（`limit(0+1)` 多取一行预判的下场） | 双闸全绿 ⇒ 单摘任一都不构成「这格被用例守着」；「下界承重」由设计理由升为实测，**两闸互备、都不可少** |
| M-C 摘 `order_by(Document.id.desc())` | 替身级 **3 failed**：默认页降序格、游标链格（红话 `assert [True, False] == [True, True, False]`，flags 少一环，`test_the_cursor_chain_walks_every_document_exactly_once`）、SELECT 语句形状 AST 格 | 其余 26 发绿（谓词/越界/多取一行不受影响）⇒ 排序键只在「顺序断言 + 形状闸」两层有主 |

恢复纪律照旧：`cp` 基线进 `/tmp/ab_mut/` + sha256 登记（`reads.py` `361034e7…`、
`documents.py` `3b946c50…`），替换式一律 python3 heredoc 且 `assert s.count(old) == 1` 不唯一即
中止；每发复原后核 sha256 三度吻合，复原后替身级 29 passed、真库 5 passed 重验绿。
临时凭据文件 `/tmp/.ab_pw`（0600，取自主栈容器 env）已在真库跑毕后 `rm -P` 覆写删除；
`/tmp/ab_mut/` 只有两份源码副本、无凭据，`rm -rf` 被权限拒绝后**未再尝试**——留给用户手清。

### 6. 夹具与量具侧新事实

- **`build_world` 是 `@contextmanager`**：直接 `next()` 报
  `TypeError: '_GeneratorContextManager' object is not an iterator`，量具直探必须
  `with build_world(pathlib.Path(td)) as world:`；且脚本要 `sys.path.insert(0, "tests")`，
  否则 `import factories` 落空（`ModuleNotFoundError`）。
- **local 档的 `ValueError`→422 糖（`main.py` 那个 handler）是变异判定的一处盲区**：摘闸后「端点格应红」
  的预期会被它掩盖成绿（M-B），而生产档同一支是 500。替身级跑的是 local 形状——此后每发「摘闸
  应红」的变异，红之前先问「是不是被糖住了」。
- 租户哨兵占用集更新：990_101~105 / 107（jobs）/ 108（详情）已占，本格取 **990_109**。

### 7. 本格未验（不是遗漏）

- **生产档的摘闸下场未实测**：「`ge=1` 摘掉后生产回 500」是从 `main.py` 的分支形状推的
  （三个 env 拉一起对拍的那组用例覆盖的是未知异常，不覆盖这一支），本步只量到 local 糖与停摆形状。
- 列表端点**经 HTTP 打到真 MySQL 未做**（与 jobs/详情档同一取舍：`create_app` 没有接真库的缝，
  真库 5 格直调服务层或裸 SQL）。
- **`has_more` 的并发写窗口未量**：多取一行与新行插入交错时第一页边界读成什么，单线程游标链
  证不了；整族挂步 AE 的并发预算。
- 越界 422 那一组**只断码不断 `meta.problems` 内容**（`tests/test_api_documents_list.py` 里的在册注释）：problems 的形状归信封层
  既有判据（`core/errors.py`），本格不重复钉——「越界不夹取落 422」在真库 HTTP 上没有读数。
- `LIMIT -1` 只到**方言层**：它证的是「MySQL 拒绝负 LIMIT」，不是「我方任何通路会发出它」——
  写路径恒发 `page_size + 1 >= 2`，反事实（服务闸摘掉后 HTTP 能不能把负值递下去）由 M-B/组合探针
  间接覆盖，负值真打未测。

## 步 AA / AB 的文档面补账（2026-12-14 回查，零行为改动）

触发是用户的一句「AA 和 AB 交付了吗，为什么文档没更新」。核对下来两格**确实已提交**
（`961cbd3` / `b80589f`），随批落的是**契约面**：`docs/api.md` 两枚新小节（字典序、
`- 成功状态码：`200`` 一行、`data` 字段表锚点，三道闸各自先红后绿）、台账两份读数与本节上面的
基线数、`docs/progress.md` 索引行（后者只在步 AB 那一批）。**没随批的是「在册现状陈述」那一族**——它们没有闸，
计划整族排在步 AF（`~/.claude/plans/indexed-booping-sunrise.md` 的 AF 表逐条点名），
本台账此前只在步 AB 读数开头那一段记了一句「`rules/http-entry.md` 那一节随步 AF 落」。

**但推迟的射程盖不住假话，这是本格新立的分界。**同一族散文里有两种坏法：

- **旧读数**：数停在上一次量它的时刻，句子自带轮次/日期锚点（`README.md`「门禁口径是 5192 条…」
  明写「第三轮步 S」）。它读起来是历史，不是当前主张 → **留到 AF 按处方整批改**
  （三个数一起换、`make test-cov` 取真实输出，不许心算）。
- **假话**：没有日期、读者按当下读（「知识库管理、**文档读端仍未挂上**」）。
  代码已经落了两枚读端，这句话今天就在误导人 → **当场改**，不等 AF。

按这条分界改掉的十一处：

| 落点 | 旧句怎么坏 | 改成 |
|---|---|---|
| `docs/api.md` 首段 | 「知识库管理、文档读端仍未挂上」直接否证已交付的两枚端点 | 首段的轮次清单补「第五轮已落的两枚文档读端」，末句改成「知识库管理、文档**删除与重解析**仍未挂上」 |
| `docs/api.md` 文末「本轮未交付」第一条 | 「文档管理的其余端点（**读、列表**、重解析、删除）」 | 只剩重解析与删除，并点名读端两枚的步与真库格数 |
| `README.md` 首段端点清单 | 「业务端点**逐枚**列在下面」却少列两枚（自相否证） | 补两枚 GET，带真库读数 |
| `README.md`「管理后台的其余端点…」 | 括号里点名「文档列表 / 删除」仍没有入口 | 改成「知识库读写、文档删除 / 重解析」+ 新增一句「文档读端两枚已落」并写明可见性口径 |
| `README.md` skip 三句（总数 / 分解 / 「跑过一次」） | 「15 条 skip 是十五枚…九枚 `*_mysql.py`」——**现量十七枚**，且 AA/AB 两枚已真库跑过 | 十七枚 / 十一枚 + 六枚 / 「到第五轮步 AB 为止」+ 逐枚点名补 `6` 与 `5` 及各一发 `MYSQL_PORT=1` 反证 |
| `README.md` api 树块 `documents.py` | 只写 `POST` | 补两枚 GET 路由，并写明读端不设角色闸 |
| `README.md` services 树块 | 无 `documents/` 一枚 | 新增（reads 的窄读 / 枚举自判 / 游标夹取；非纯函数层、零写所以连 flush 都没有） |
| `rules/http-entry.md` 那句「剩下的业务端点」 | 点名「文档读端 / 列表 / 删除 / 知识库读写」 | 摘掉已交付的两项，并写明 canonical 随步 AF 落、在那之前只有两处 |
| `docs/api.md` 作业进度那节的 per-owner 句 + `rules/http-entry.md` 同一条 | 「per-owner 属**文档读端那一轮**」——而那一轮（本格）已裁「只到租户边界、不判 owner」，等于把已经做过的判定说成没做 | 两处一起改成「**不属**文档读端那一轮，步 AA / AB 已裁同一取舍，收窄属后续轮」，与 `docs/api.md` 详情小节那句「per-owner 收窄属后续轮」对齐 |
| `services/documents/reads.py` 模块 docstring | **悬空指针**：「canonical 在 `rules/http-entry.md` 的文档读端一族」——那一节还不存在 | 改指已存在的 `docs/api.md` 两枚小节，并注明 rules 那一格随步 AF，「这不是遗漏」 |

另外修了本台账自己的一处不一致：**标题与步表停在「步 Z 已交付」**，而读数小节已经写到步 AB。
「一步一提交」把台账与代码绑住了，却没把步表与读数绑住——加完两格，表格仍然说它们待办。
现在标题走 `步 Z~AB 已交付`，AA / AB 两行填上状态与基线数。

复核（都是现量，不心算）：

```
ls tests/*_mysql.py tests/*_rustfs.py tests/*_server.py  → 11 + 6 = 17 枚
uv run pytest -q -rs                                     → 5359 passed / 17 skipped（基线一字未动）
grep -rn "十五枚\|九枚\|15 条 skip" README.md docs .claude CLAUDE.md
  （排除 p6-round4.md 与 archive）                        → 空
uv run ruff check src tests / uv run mypy src            → 全绿 / 180 files
```

**本格未验，以及留给 AF 的两笔**：

- 门控枚数从本次起是 **17**。AF 还要再加（步 AE 的 `test_ingest_dedupe_mysql.py`、
  步 AD 的串链 `*_server.py`），**从 17 起算**，并按计划限定 (b) 只把真跑过的数进「跑过一次」那句。
- `README.md` 的「5192 条 / 13553 条语句缺 110 行」与 `guards.py` 97% 那两行**一字未动**：
  本次没跑 `make test-cov`，改它就得凭记忆填数。属 AF 的处方（三个数一起换）。
- 结构性那条要落进 AF 的 `rules/http-entry.md` 加端点必改一节：**「假话句当场改、旧数整族留到闭环」**。
  此前那一节只按「会红 / 不会红」分界，没按「是否此刻已在误导读者」分界——所以两格交付完，
  文档仍然否认自己交付过的东西。这条判据不立，同样的窗口期每轮都会重现。

---

## 步 AC 的读数

**证据层级：替身级 + 真 MySQL 8.4 方言级**。三件事先说清楚，它们决定下面每句话能读多远：

- **不含并发交错**（用户裁决「本轮只写判据、不量交错」）⇒ 本步**没有**排除死锁，
  只证了两端各自真的持锁。
- 真库档**不打 HTTP**（与 `test_api_jobs_mysql.py` / `test_api_documents_detail_mysql.py`
  同一取舍：`create_app` 没有接真 MySQL 的缝），信封侧全部由替身级 36 条覆盖。
- **整链真栈（真 RustFS + 真 Milvus + worker 子进程）没跑**，那是步 AD 的处方。

**日期分两批**（避免半年后分不清）：代码与替身级用例 **2026-12-14** 落，真库读数与变异复验
**2026-12-15** 落。所以源码注释里那些「2026-12-14」指的是本体，不是这批读数。

### 交付了什么

| 落点 | 内容 |
|---|---|
| `src/kb/services/acl/guards.py` | 角色读抽成内部 `_require_role`（窄列 + `cast(..., String())`，两处共用），新增 `require_document_admin`（放行集同授权端点、话术「该用户无权删除文档」）——用户裁的那条「闸不复用文案」 |
| `src/kb/workers/settle.py` | 第四枚结算通道 `discard_pending`（第四枚通道那一族）：候选窄读 `FOR UPDATE` → 空候选早退 → UPDATE（三重谓词）→ 回读；只 flush 不提交 |
| `src/kb/services/documents/removal.py`（新） | `document.deleted_at` 的**全仓唯一写者**；五条口径见该文件 docstring |
| `src/kb/api/documents.py` | `DELETE /v1/documents/{document_id}`，平铺四键（`document_id / deleted_at / already_applied / jobs_rejected`） |
| `src/kb/workers/{errors,handlers}.py` | `JobDocumentDeletedError` → `job_document_deleted`（409 且永久），四跳 handler 的入口共同面 `require_document_alive` |
| `src/kb/workers/{hop_parse,hop_chunk,hop_embed,hop_index}.py`、`workers/__init__.py` | 接上入口判定；`_FROZEN_KINDS` 白名单（`REINDEX_ALL` 刻意排除） |
| 替身级四份（新） | `test_api_documents_delete.py` **36** / `test_workers_discard.py` **29** / `test_workers_tombstone.py` **14** / `test_acl_role_gates.py` **25** = **104 发** |
| 真库档（新） | `test_api_documents_delete_mysql.py` **6 格**（`6 passed / 5.46s`，两次一致） |
| 契约面 | `docs/api.md` 新小节 + 409 表新增 `job_document_deleted` + 那条在册欠账改口；`test_api_docs.py` 的 `_CALLS` 补一发 |

零迁移、零新依赖、零新配置、**零新提交点**（`_COMMIT_QUOTA` 仍是两格——`removal.py` 全程只 flush）。

### 门禁与覆盖率（现量，不心算）

```
uv run ruff check src tests            → All checks passed!
uv run mypy src                        → Success: no issues found in 181 source files
uv run pytest -q                       → 5463 passed / 18 skipped / 96 warnings / 106.79s
make test-cov（同一次跑）              → TOTAL 14322 语句缺 321 行 = 98%
```

基线 **5359 / 17 → 5463 / 18**：+104 是替身级四文件（逐份 collect 现量为
36 / 29 / 14 / 25），+1 skip 是本格新增的第 **18** 枚门控文件
（`*_mysql.py` 十枚 + `*_rustfs.py` 两枚 + `*_server.py` 六枚，与 `-rs` 明细同数）。
`README.md` 那句「5192 条 / 缺 110 行」与 `guards.py` 97% 仍**一字未动**——按计划留给 AF
（三个数一起换）。本步摸到的覆盖率只写在这里，不进 README：

| 文件 | 语句 | 缺 | |
|---|---|---|---|
| `services/documents/removal.py` | 43 | 1 | 缺的是 `_stamp_tombstone` 回读为空那一支 |
| `services/documents/reads.py` | 101 | 0 | 100%（步 AA 落的，本步未动） |
| `services/acl/guards.py` | 37 | 0 | 100%——README 那句 97% 已被本步的两处改动带过线，AF 回填 |
| `workers/settle.py` | 115 | 0 | 100% |
| `workers/handlers.py` / `workers/errors.py` | 29 / 11 | 0 | 100% |
| `api/documents.py` | 47 | 0 | 100% |

那一行**不是漏接**：它结构上不可达（FK RESTRICT + 本事务持锁），与 `reads.py` 指针那一格
同判据——「不可达仍要留」。替身级造不出「UPDATE 之后行不见了」，真库档也没为它开缝（要造得绕过
ORM 物删，属另一族）。

### 一处假话当场改：`removal.py` 的锁序归因

第一版口径五末节写「worker 领取后是 `ingest_job → document`，`activation.py` 持 INDEX 作业行
再锁 document 主行」。**两句都是假的**，2026-12-15 复核源码否证：

1. `services/ingest/activation.py` 全文不出现 `IngestJob`；三处 `with_for_update()`（document 指针、版本行、占位者扫描），模块口径 3 明写「全局锁序是
   `document → document_version`」——它是**正序者**，不是反序者。
2. `workers/runner.py:run_once` 在领取之后**先提交一次**，claim 的行锁当场释放；
   handler 与结算共用下一个事务，而 `settle._lock_job` 排在这个事务的末尾
   ⇒ worker 单事务内的次序也是 `document → ingest_job`，**与本通路同向**。

真正的反序者是 **hop 排下游的那条 INSERT**（`hop_parse._queue_chunk` / `hop_chunk._queue_embed` /
`hop_embed._queue_index`）：它先持 `document_version` 行锁，再经
`fk_ingest_job_document_id_document` 对父 `document` 取隐式锁——**先子后父**，步 V 已在真库量到
1213（读数在 `rules/ingest.md`）。本通路落进的是同一族，但**成环与否取决于两支是否重叠**，
不取决于本模块排了什么。处置是**改文档不改代码**——与步 W（规矩 11 的真库否证）、步 X
（首字归因降级）同一批裁决形状，这条已经攒成一组：三例都是「在册主张被现读源码/现跑真库否证」，
不是「跑出来的新事实」。

### 锁面只能取行为证据（两枚探针读数）

```
SELECT ... FROM performance_schema.data_locks          → 1142 SELECT command denied to user 'kb'@'192.168.65.1'
SELECT ... FROM information_schema.innodb_trx          → 1227 需要 PROCESS 权限
```

2026-12-15 现测，与 `docs/progress/p6-round4.md` 步 T 那枚 1045 同族。所以第 3~4 格**不数锁**，
改成让第二条连接去要同一把行锁、等满 `innodb_lock_wait_timeout=2` 拿 **1205**——
两支独立 1205 覆盖两张表。边界要写白：**锁的「模式」没直读到**（步 V 那一格同样的上界），
且 1205 只说「等不到」，不说「谁持着」。

### 真库六格，每格只取只有真库给得出的一件

1. **墓碑与冻结落在同一个提交**：另一条连接在提交前两者都读不到（MVCC），提交后同时可见。
   SQLite 的库级写锁让这件事结构上跑不起来。附带一条只在本引擎出现的连接语义——
   REPEATABLE READ 下同一条连接的旧快照看不见后来的提交，第二问必须换 Session。
2. **已软删文档的作业不再被领走**（`FOR UPDATE SKIP LOCKED` 的锁范围随计划漂移）。
   两条正对照同格在场：活文档的 PARSE 领得到、白名单外的 `REINDEX_ALL` 也领得到
   （断的是 `claimed_ids == {live_parse_job_id, reindex_job_id}`），所以「领不到」不是恒真；
   另断 `locked_by` 全 NULL、五行 `rejected`、零 pending 残留。
3. **删除事务按住 `document` 主行**：第二支 1205。
4. **冻结的锁 reach 到 `ingest_job` 行**：第三支 1205。**这格的主张被变异收窄过**，见下。
5. **两支留痕在同一列上分得开**（规矩 10 的真列读数）：替身 handler 走 `run_once` 既有永久通道，
   HTTP 侧的 `document_deleted: …` 与 worker 侧的 `JobDocumentDeletedError: … detail={…}`
   同为 `rejected` 而前缀互不包含、中文逐字可 grep。
6. **注入时刻与枚举回读逐字回来**：`DATETIME(6)` 保住微秒、`attempts=0`、`run_after` 仍 NULL、
   `max_attempts ≥ 1`、`mysql.ENUM` 读回 `JobStatus.REJECTED` 成员而不是空串（规矩 11 的**合法值**那一支）。

**反证（不是 skip）**：`MYSQL_PORT=1` 复跑 ⇒ **6 errors**，红话逐字
`sqlalchemy.exc.OperationalError: (pymysql.err.OperationalError) (2003, "Can't connect to MySQL
server on '127.0.0.1' ([Errno 61] Connection refused)")`，输出里没有 "skipped"。与步 S 那次「停 RustFS 后
红话是上游不可达而不是 skip」同一判据：`*_mysql.py` 那批只在 `RUN_INTEGRATION != 1` 或
口令空白时模块级跳过。

### 变异复验：本段七发，6 杀 1 存活

四份源文件的 md5 在跑前跑后核对一致（`SOURCES RESTORED`）；每发都是**语义替换**
（M11 那一课：造成 import/语法炸的变异不算杀），且替换命中数 ≠ 1 即中止。

| 发 | 改哪 | 下场 |
|---|---|---|
| AC-M1 | 摘掉 `discard_pending` 候选窄读的 `with_for_update()` | **存活**（真库档）→ 见下 |
| AC-M2 | 候选键 `document_id` 改回 `version_id` | 杀，5 failed |
| AC-M3 | 摘掉 UPDATE 的 `finished_at` | 杀，1 failed |
| AC-M4 | 摘掉 UPDATE 谓词里的 `status == PENDING` | 杀，2 failed |
| AC-M5 | 白名单改成 `JobKind` 全集（连 `REINDEX_ALL` 一起冻） | 杀，4 failed |
| AC-M6 | 删除闸复用授权那句文案 | 杀，1 failed；同批 `test_api_acl.py` 46 条**逐字全绿**（用户裁的那条不许动） |
| AC-M7 | 墓碑判定折回可重试那一支（`JobStateError`） | 杀，3 failed |

**AC-M1 存活不是「用例没牙」，是「本格主张写宽了」。**真库第 4 格绿是因为紧跟的那条 UPDATE 自己
就在同一批行上取 X 锁——**从库外面看，「读时锁」与「写时锁」在同一笔未提交事务里没有可观察差别**。
要分出两者，得让第二个写者插进「候选读与 UPDATE 之间」，正是本轮裁决不做的交错。处置三件：

- 真库档头部第 4 件与第 4 格 docstring 收窄射程，写明「只证这笔事务在 `ingest_job` 上持锁，
  不证那句 `FOR UPDATE` 单独有效」；
- 点名它的杀者是替身级 AST 闸 `test_workers_discard.py::test_the_candidate_read_is_locked_in_the_source`
  ——**同一发变异在那边是 1 failed / 28 passed**（现跑复验），所以这条判据没失守，只是换了钉法；
- 生产代码一字未改，也没为它新开测试缝（开了就等于是为量交错而量交错）。

上一段（写代码当天）已做 12 发：11 杀、1 等价存活。两批合计 **19 发，12 杀 / 2 存活**
（两枚存活各有明确归因：AC-M1 上面这条，另一枚是 `get_session` 的 rollback 等价——
`close()` 对未提交事务隐式回滚，两种写法结果等价，`rules/http-entry.md` 已诚实记录）。
**别把「19 发」读成覆盖了全部判据**：替身级 104 发里未逐格变异的那一族，是剩下那 85 发。

### 在册的代价与未收口

- **scratch 库 `kb_p6r5` 留在主栈 `kb-mysql` 容器里**，不随拆栈消失，与 `kb_p6r4` 同一处置：
  收尾向用户报告交裁决，本轮不擅自 DROP。
- **第五格 `ACL_RECOMPUTE` 只有前半**（pending 冻结，running 那支由 `materialize` 的
  `deleted_at IS NULL` 接住 → 409 不带永久标记 → 烧到 `max_attempts` 落 `failed`）；
  结果 fail-closed，代价是多烧三轮且终态记成 `failed`。翻后半要单独裁（`rules/acl.md` 那句
  「永久通道这一支刻意不走」是上一轮裁决）。
- **「删了就检索不到」的射程只在引用层**：`citations_rows.live_titles` 带 `deleted_at IS NULL`，
  Milvus 里的行仍在、`is_active` 没翻。物理删除与回收站仍没做。
- **running 那一族的入口判定不取 `FOR UPDATE`**（`handlers.py` 明写「决定不是遗漏」）：
  判定是「这篇还在不在」，锁它等于让 handler 与 HTTP 删除抢同一把 document 锁——
  那把锁的等待窗口是本项挂在未收口里的那件。
- 未收口另三件：`canceled` 一档仍零生产者；`jobs_rejected` 是计数不是 id 清单；
  「删除事务与 hop INSERT 是否真能成环」整族没量（步 AD/AE 之后另裁）。
### 文档回填与本步改口 / 没改口的分界

随本批回填的是 `rules/{workers,acl,ingest,indexing,http-entry}.md` 五处 + `CLAUDE.md` 现状段 +
`docs/progress.md` 索引行 + README（首段端点清单、正文软删那段、目录树两处、skip 三句）。
按上一节那条**「假话当场改 / 旧数留闭环」**的分界，本步的处置逐条点名：

- **当场改**（无锚点、读者按当下读）：`docs/api.md` 文首「知识库管理、文档删除与重解析仍未挂上」
  那枚清单，与文末「本轮未交付」首条的「（重解析、删除）」（**不是**「没有入口」——那句在
  README，见步 AD 那一节）；
  README 首段端点清单与「管理后台的其余端点」那句；README 的 skip 枚数（**17 → 18**，
  `*_mysql.py` 九枚 → 十枚，现量自本次 `pytest -q -rs`）；
  三处指向 `rules/workers.md`「结算有三条通道」的**小节名指针**（`indexing.md` / `ingest.md` / `docs/api.md` 各一处）——标题改成四条后它们就成了悬空指针，与上一节那条
  `reads.py` 的悬空指针同族，**改标题必须连指针一起改**。
- **留 AF**（自带轮次/日期锚点、读起来是历史）：`README.md`「门禁口径是 5192 条…
  （2026-12-14 第三轮步 S…）」那三个数（passed / 13553 语句缺 110 行 / 覆盖率）
  ——**行号不写**：本批 README 编辑后它已从 143 漂到 145，这正是步 AD 立那条「引用不写行号」的读数；
  以及同段 `guards.py` 97% 那一行——本批 `make test-cov` **已有真数**（见上），
  但仍按计划**三个一起换**，不在这里逐处补，避免同一句里两个时刻的数混着写。
- **本步新写的口径**（不是回填而是立规）：`rules/http-entry.md` 的「加一枚端点走七件」+
  「假话句当场改、旧数整族留到闭环」+「读端不设闸 / 写端设闸这条不对称」；
  `rules/workers.md` 的「`discard_pending` 不是 worker 通道」+「它那条锁只有源码级证据」+
  「`require_document_alive` 落在共用件是 C1 判定」；`rules/ingest.md` 的「软删造五枚死行，
  撞的那一天是恢复」。三处都带日期与用例名，按 `kb-round-closure` 第 3 节的格式。

---

## 步 AD 的读数

**证据层级：替身级 + 真依赖读数**（真 MySQL 8.4.13 + 真 RustFS 1.0.7 + 真 Milvus v2.6.8 standalone +
真百炼 embedding 与生成，一次性隔离栈 `kbstep5`）。本步**零 `src/` 改动**——交付的是量具，
把「上传 → 作业 → worker → 激活 → 被引用 → 被删除」这句话从各档局部绿换成**一发用例走完的读数**。

### 交付了什么（四份新件 + 两处改口）

| 件 | 行数 | 角色 |
|---|---|---|
| `tests/documents_flow_support.py` | 389 | 共用件：字面集合、两族留痕前缀、库面窄读**只有一份**（真值源不复制） |
| `tests/test_documents_flow.py` | 746 | Lite 档，**判据的建档处**（注释写每条为什么成立） |
| `tests/test_documents_flow_server.py` | 800 | 真栈档，只写「换成真依赖后多出来的那件事实」，**恰好压在 800 上限** |
| `tests/mainline_stack_support.py` | 改 | `index_rows` 带 `collection` 入参（各档删自己的集合），docstring 写明留成入参而非各自拼 `client.query` 的理由 |
| `tests/test_server_gate.py` | 改 | `EXPECTED_SERVER_MODULES` 点名登记新档（**四枚点名、不写条数**，口径见 `rules/http-entry.md` 末节） |

链条不拆成多条用例（用户裁决原话）：一发从 `POST /v1/documents` 走到引用与拒答，六个 kind 全上场。

### 门禁与基线（现量，不心算）

- `make lint` / `ruff format --check` / `make type`（`mypy src` 181 文件）三绿。
- `make test` = **5466 passed / 19 skipped in 82.63s**（AC 基线 5463 / 18：+3 是 Lite 串链档，+1 skip 是真栈档默认）。
- `make test-cov` TOTAL **98%**（14322 语句 / 缺 321）；`removal.py` 98%、`settle.py` 100%。
  **本步零代码改动，覆盖率不动是判定而不是侥幸**——它同时也是「新两档没顺手改生产」的旁证。

### 两档分开报数（计划原话：两档都要跑，分开报数）

| 档 | 命令 | 读数 |
|---|---|---|
| Lite | `uv run pytest tests/test_documents_flow.py -q` | **3 passed in 7.62s**（计入默认门禁） |
| 真栈 | 隔离栈上 `RUN_INTEGRATION=1` + 四样前置 | 首跑 **3 passed in 22.73s**；反证后恢复复跑 **3 passed in 22.66s** |

真栈档的前置与隔离：`make up-local-stack KB_STACK_PREFIX=kbstep5`（六件 healthy），栈自带卷里的 `kb`
库空库 → `alembic upgrade head` 落 0001→0005，`alembic check` → `No new upgrade operations detected.`。
默认门禁下它是 **1 skipped** 且话术点名四样前置——「不配就 skip」与「配了不齐就收集期红」两支各自拿到读数。

### 真栈档读数（独立成文，逐条；不照抄 Lite 那张表）

1. **领取序**：`['parse', 'acl_recompute', 'chunk', 'embed', 'index', 'acl_recompute']`——真库自增序 +
   真 handler 的第一次读数，与 `_CHAIN_ORDER` 逐字对上（两条 ACL_RECOMPUTE 分别来自 intake 与激活）。
2. **主体串与版本同批**（规矩 16）：授权前 `['department:1', 'user:1']` / `acl_version 711768365782594302`；
   授权后 `+user:3` / `822697959167943087`。单值 → 单值，两次都是真 standalone 上 `Strong` 读回来的。
3. **真 reranker 上场**：`POST /v1/search` 的 `source == "reranked"` 且 `degraded == []`（替身档注入的是
   `identity_reranker`，给不出这个数）。
4. **真答**：`answer` 事件 `content_chars 56`、`model == requested_model == "qwen3.8-flash"`、
   `is_degraded false`、`citations_count 4`、`tokens 315/33`、`latency_ms 1701`；
   embedding 实测模型 `qwen3.7-text-embedding`、`batch_size 2`。**档位仍是刻意的**：
   生产默认档位在当前凭据恒 403（`rules/model-access.md`），本档不继承 `CHAIN.llm_model`。
5. **软删后的拒答有直接证据**：`citation_drop` ×4 全部 `reason == document_deleted`，随后 `answer` 事件
   `model is None` + `is_degraded true` + `refusal_reason all_citations_dropped` + `citations_count 0`。
   **「没烧模型」由 `model is None` 作证**——替身档只能数 stub 的调用次数，那是另一件事。
6. **原件仍在桶里**（`removal.py` 口径四「不碰对象」的第一次真读数）：软删后 `fetch_bytes` 拿回
   **544 字节**，重算摘要与 `file_sha256` 逐字相同。
7. **两族留痕并列在真列上**（规矩 10）：worker 侧 `JobDocumentDeletedError: 任务 17 指向的…`、
   HTTP 侧 `document_deleted: 文档 4 已删除，这一条不必再跑`——同为 `rejected` 而前缀互不包含。
8. **对照篇 B 六轮全 `succeeded`**，job id `10 / 11 / 13 / 14 / 15 / 16`——缺席的 **12 正是 A 篇被冻住
   的那条 CHUNK**。「删一篇不动别篇」第一次有 id 级证据，而不是一句「按 document_id 过滤」。
9. 端点耗时（**读数不是契约**）：`POST /v1/documents` 81.72ms、`DELETE` 24.16ms、重放 11.81ms、
   软删后详情 404 `not_found`。

### 冻结时点 (b) 的落点改判（本步最重要的一条口径）

Lite 把墓碑钉在 **IR 落桶**那一刻；真栈档改挂在 **runner 委托 handler 之前**。理由是锁不是机关：
`hop_parse` 落 IR 后还要 UPDATE 版本七列并 INSERT 一条 CHUNK，那条 INSERT 经外键取 `document` 父锁
（2026-12-14 步 V 量到 **PARSE 自己就是那个反序写者**），而 HTTP 侧 `DELETE` 第一句是
`SELECT ... FOR UPDATE`——等锁时长、1205、1213 正是本轮**裁决不量**的那一族。改挂之后交错是
确定性的：无锁、无等待、无第三方调度次序。

三条代价与一条换来（逐条写在 `test_documents_flow_server.py` 第 3 节）：冻住的行不是同一行
（Lite 由 CHUNK 入口接住、本档 PARSE 自己落 `rejected` 且 CHUNK 一行不存在）；回执
`jobs_rejected` 因此是 **1 而不是 2**（那一刻 pending 的只有 intake 排的 ACL 行）；换来的是
**running 行不被 HTTP 侧改写**的实证（`attempts` 停在领取时 +1 的值，留痕是 worker 那一族）——
Lite 上 `FOR UPDATE` 是 no-op，那一格分不出「谓词挡住了」与「压根没判」。**两句判据各有一档作证，不许互相顶替。**

### 反证：停容器，不是置空变量（步 S 那条判据第二次成立）

`docker stop kbstep5-rustfs` 后复跑 → **3 errors in 14.75s，不是 skip**。红话逐字
`kb.core.errors.UpstreamError: 对象存储不可达（建桶失败）`，底层
`HTTPConnectionPool(host='127.0.0.1', port=19040): ... [Errno 61] Connection refused`。
`docker start` 回到 healthy 后复跑 3 passed——**反证是可逆的一次操作，不必整栈重起**。
反过来置空 `MILVUS_URI` 只会安静 skip：`module_gate` 判的是**配了没有**、不判连通，这是刻意的分层
（`tests/test_server_gate.py::test_the_gate_judges_configuration_and_never_connectivity`）。

### 变异复验：五发，5 杀 / 0 存活——但两发的杀者不在本档

每发都是**语义替换**（步 I 那条 M11 教训：造成 import/语法炸的变异不算杀），替换命中数 ≠ 1 即中止，
跑前跑后核 `git status --short src/` 为空。

| 发 | 改哪 | 杀它的用例 | 串链 Lite 档自己 |
|---|---|---|---|
| AD-M1 | 摘 `discard_pending` **UPDATE 侧**的 `status == PENDING` | `test_workers_discard.py` 1 failed / 28 passed | **存活**（3 passed） |
| AD-M2 | 摘 PARSE 入口的 `require_document_alive` | `test_workers_tombstone.py` 2 failed（AST 形状闸 + 行为各一发） | **存活**；`test_workers_parse.py` 55 passed 也全存活 |
| AD-M3 | 断掉 `_queue_chunk` 排下游那一行 | 串链 **3 failed** + `test_workers_parse.py` 6 failed | 杀掉（本档正身） |
| AD-M4 | 摘 `discard_pending` **候选 SELECT 侧**的 `status == PENDING` | `test_workers_discard.py` **7 failed**（含五种终态参数化那发） | **存活** |
| AD-M5 | 冻结白名单换成扫不到东西的一档（`kinds=(REINDEX_ALL,)`） | 串链 **2 failed** + `test_api_documents_delete.py` 6 failed | 杀掉（本档正身） |

三条读数：

1. **读侧谓词是承重的那一侧（M4 杀 7），写侧那一遍只有一条形状断言守着（M1 杀 1）。**
   `discard_pending` 的 docstring 说「第二遍是安全网」——现在这句话有了量的根据：安全网今天在替身级
   **只由 SQL 形状作证**，真库上「候选读与 UPDATE 之间被别处领走」仍未量（同 AC-M1 那一族，
   `rules/workers.md` 已按此收窄）。
2. **串链档的牙在排点与冻结（M3 / M5），不在 `discard_pending` 内部谓词（M1 / M4）**——后者归
   `test_workers_discard.py` 那 29 发。别把「串链没杀 M1」读成漏判：判据的建档处只有一处是刻意的分工。
3. **M2 暴露的是 Lite 的结构性盲区**：Lite 的墓碑落点在入口判定**之后**，所以摘掉入口判定它必须绿。
   那一支由 `test_workers_tombstone.py` 的两发（其中一发是行为用例）钉住。**本步没为 M2 重起栈做真栈
   变异复跑**，所以「真栈档会杀 M2」是推理不是读数——它记在下面未验里，不写进已实测。

### 文档回填与本步剥掉的两处未兑现出处

随本批回填：`rules/workers.md`（`discard_pending` 两遍谓词的分工 + 新增一节「入口墓碑判定：
Lite 结构上杀不掉它」）、`rules/evaluation.md`（门控表第七枚 + 新增「反证必须停容器」那条）、
`rules/model-access.md`（新增一节「串链真栈上的档位读数」）、`rules/http-entry.md`（末节那条
「判据落在句子上」换掉假例子，并新立「引用别处的句子不写行号」）、`CLAUDE.md` 现状段 +
`docs/progress.md` 索引行。**本轮零新端点、零新配置、零迁移**，故 `docs/api.md` 与
`.env.example` 不动（`tests/test_api_docs.py` 十四条仍绿即是旁证）。

- **剥掉两处未兑现出处**（`rules/http-entry.md`，与第四轮步 Y 那 15 处同族，但更难查——
  引用方写对了「要带出处」的规矩，出处本身是编的）。核过的方法与结论：
  1. 原文两处都写 `docs/api.md:1150`（**引的是当时的错号，本条之后不再当指针跟**）。**AC 前那份 api.md 只有 1146 行**
     （`git show 9648a38~1:docs/api.md | wc -l`），`:1150` 无处可指；
  2. 被引的那两句——「文档删除（软删与回收站）都还没有入口」与「上传 → 作业 → worker → 激活
     只在替身级跑通」——**在 api.md 里从未存在**：AC 前版本 `grep 回收站 / 替身级` 各自零命中，
     `git log --all -S"没有入口" -- docs/api.md` 零命中（`-S` 在 `*.md` 上命中的是 README 与规则文件自己）；
  3. **真出处逐条换上了**：AC 当场改的是 api.md 文首那句「知识库管理、文档删除与重解析仍未挂上」
     →「知识库管理与重解析（以及物理删除、回收站）仍未挂上」（`git show 9648a38 -- docs/api.md`
     **这份 diff 输出**的第 87 / 91 行那一对 `-` / `+`；不是 api.md 的行号），加文末「本轮未交付」
     首条的「（重解析、删除）」；而「仍没有入口」那句住在 `README.md` 首段（同一次提交第 379/380 行）。
     同一段里「假话 + 有锚点旧读数」并存的例子改用文末首条自己那两句——「（重解析、删除）」当场改，
     同一 bullet 里的「步 AA/AB 各带真 MySQL 档 6 格与 5 格」自带日期锚点、留闭环，判据一字未变。
- **台账自己也被这两处带偏过**：上面「步 AC 的读数」的「当场改」那一行原写「`docs/api.md` 文首
  与文末『本轮未交付』那两句『没有入口』」——文件名对、句子错，已改成逐字句面；
  「留 AF」那一行原指 `README.md:143`（同上，错号本身是证据）——**它在写下的当时就已经是错的**：AC 之前那句在 136 行
  （`git show 9648a38~1:README.md`），AC 把那一节推了 9 行，现量 145，而台账当时写的是 143。
  已改成句面引用。这就是「引用别处的句子不写行号」那条的读数来源——**行号不只随后续编辑漂，
  它在这条被写下来的那一秒就可能不对**，因为写下它的人测的是自己改动之前的文件。
- **README 那族计数句一字未动**（按计划交步 AF 整族换，此处只记现量免得 AF 心算）：
  门禁 passed 5466、覆盖率 98%（14322 语句 / 缺 321），skip **19 枚 = 12 枚 `*_mysql.py`/`*_rustfs.py`
  + 7 枚 `*_server.py`**（`ls tests/*_mysql.py tests/*_rustfs.py` 与 `ls tests/*_server.py` 现量），
  而 README 现在写的是「5192 条 / 13553 缺 110 / 18 条 skip 是十八枚 / 六枚 `*_server.py`」——
  **四处同错，必须一起换**，逐处补会把同一句里两个时刻的数混着写。

### 在册偏差（不是遗漏）

- **本档读数不住在任何 scratch 库里**：它跑在 `kbstep5` 隔离栈自带卷的 `kb` 库，teardown 连卷一起删。
  在册的 `kb_p6r4` 与 `kb_p6r5` 现量都在 head（`0005_job_rejected_status`），里面**没有** AD 的行。
  这与前三档（detail / list / delete 走 `kb_p6r5`）**不同形**：复现 AD 读数要再起一次栈。
  理由是硬的——本档要四样前置齐备，而 `kb_p6r5` 只有 MySQL 一侧；把真 RustFS / Milvus 指去主栈会
  动到别的 worktree 在用的桶与集合。**裁决留给收尾向用户报**（与 `kb_p6r4` 同一处置，本轮不擅自 DROP）。
- **拆栈三张表已跑**（计划把它从条件项改成本轮确定交付）：`kbstep5` 在 `docker ps -a` / `network ls` /
  `volume ls` 三处**全空**；主栈 `kb-*` 三件、`biz_km_*` 三卷、`kbrj-*` 三件三卷、`kbr` 网络、
  `rustfs-meta` 一字未动（拆前拆后各取一张表对照）。临时凭据文件走 `rm -P` 已删；全程未读 `.env`
  （凭据只用 `docker inspect <容器> .Config.Env` 那一条既有取法，所有输出经脱敏）。

### 本格未验（不是遗漏）

- **交错与死锁整族**（裁决不量，同第四轮）：第 3 发用例的两端是**串行构造**出来的，不是并发量出来的；
  别读成「死锁已排除」。
- **撤销可见性的窗口上界**（规矩 13）：索引侧一律显式 `Strong`，只证「引用层摘掉了」，不证第几毫秒。
- **M2 的真栈侧变异复跑**（栈已拆，见上面第 3 条读数）。
- **答案质量、命中序、rerank 分数**：真模型不照剧本答，只断前缀/回溯/没走模型三件。
- `absent` / `canceled` 两档、`feedback` 表、并发族整族（第四轮同一取舍）。
- **真进程里心跳把 `locked_at` 推前**：仍要 `main(argv)` 的间隔缝，属独立裁决，本档没碰。
- `document_acl` 投影的行数：属 `test_api_acl_server.py` 的射程，本档只断索引侧主体串与 `acl_version`。

---

## 步 AE 的读数

**证据层级：真库级 + HTTP 面**（`tests/test_ingest_dedupe_mysql.py` 八格 +
`tests/test_api_documents_race_rustfs.py` 三格，都在真 MySQL 8.4 的 scratch 库 `kb_p6r5` 上）。
这是本轮**唯一动到 `src/` 写路径**的一格，改的是「受理侧去重在并发下失效」那笔在册现状——
第四轮只拿读数、一字未改判据，本步兑现那句「属独立一轮」。

### 交付了什么

- **`services/ingest/intake.py`**：`_has_duplicate` 从**一条 join 普通读**换成**两条单表锁定读**，
  调用点从闸门串末尾上提成 `accept_upload` 的**第一句读**。四条判据 + 「有版本行才算命中」
  **一字未动**，改的是语句形状与它的时点。零新迁移、零新依赖、零新配置、**零新错误码**（用户裁决）。
- **`tests/test_ingest_intake.py`** 新小节「判重的语句形状（2026-12-15 步 AE）」四条（76 → 80 发）：
  两条零参数锁定读 / 查在最前短路在最后 / 软删库重传仍 404 / 「无版本候选排在前头」那个假阴性。
- **`tests/test_ingest_dedupe_mysql.py`（新建，八格）**——全仓第一份**直接**打真库量锁形状的
  `intake` 用例（此前 `intake` 只经整链用例间接过）。
- **`tests/test_api_documents_race_rustfs.py`** 三格按 AE 之后的形状重写，并**当场补上一句
  散文承诺了却从未写下的断言**（见下面第 4 条新事实）。
- **`tests/mysql_race_support.py`** 加 `ThreadCall.alive`——「对面此刻是否还卡着」的**事前**探针。
  只有 `elapsed` 与 `error` 的量具分不开「挡住了 2 秒」与「跑完花了 2 秒」，而那正是本族全部判据的分界。

### 门禁与基线（现量，不心算）

`uv run ruff check src tests` → `All checks passed!`；`ruff format --check` → 371 files already formatted；
`uv run mypy src` → `Success: no issues found in 181 source files`；
`make test` → **5470 passed / 20 skipped**（AE 前 5466 / 19：+4 是替身级形状用例，+1 skip 是新建的
`*_mysql.py` 档），覆盖率 98%（14326 语句 / 缺 321）。skip 分解现量：
`ls tests/*_mysql.py tests/*_rustfs.py` = **13 枚** + `ls tests/*_server.py` = **7 枚** = 20。
真库两档：`8 passed in 9.67s` 与 `3 passed in 7.00s`，**两档合跑（默认随机序）`11 passed in 15.84s`**——
随机序那一跑是必需的：同库同摘要的用例互不隔离，按位置序绿不代表换序也绿。

### 八格逐格读数（`kb_p6r5`，`transaction_isolation=REPEATABLE-READ`，夹具把 `innodb_lock_wait_timeout` 压到 2s）

| 格 | 量的是什么 | 读数 |
|---|---|---|
| C1 | 旧快照上两条锁定读仍命中 | `deduped=True`，而**同谓词的普通读在同一事务里回 0 行**——这一格就是 AE 真正关掉的段 |
| C2 | 判重会不会把无关写者排成串行 | **0.021s** 回 False、不排队，对面随后落住一篇 |
| C3 | 同摘要真并发（生产两步写的形状） | 卡着探针=True / a=0.850s errno=- / b=0.414s **errno=1213** / 落 **1 篇** |
| C4 | 失败以什么形状出来 | 裸 **`OperationalError` errno=1205**、等满 2.04s，且断 `not isinstance(..., AppError)`——有人接线翻译就当场红 |
| C5 | 空结果集的锁定读能不能挡 INSERT | 卡着探针=True、**errno=1205** ⇒ **kb 行锚点那笔退路不启用** |
| C6 | 两发都空判重 + 都 INSERT | a=0.004s **errno=1213** / b=0.003s errno=- ⇒ 恰好一边炸，落 ≤1 行 |
| C7 | 排除会不会溢到无关上传 | 铺 256 枚前缀后不同摘要并发 a=0.003s / b=0.002s，**两枚都落住、零 errno** |
| C8 | 牵连面到底是摘要级还是 gap 级 | 判重 `_FIRST` 挡住同 gap 的邻居：卡着探针=True、elapsed=2.022s、**errno=1205**，邻居没落住 |

C8 是本步最重要的一格，而它量到的是**代价**不是收益：排除是 **gap 级**的。判重走
`ix_document_file_sha256`，EXPLAIN 给 `type=ref` + `key_len=259` ⇒ 单列索引，`tenant_id` / `kb_id`
**不参与定位**；持锁是 `TABLE/IX` + 一条 `RECORD/X,GAP`，`lock_data` 只有摘要值与主键 id。
「同 gap 的无关摘要也会被挡」意味着生产 `innodb_lock_wait_timeout=50` 下那是一发**长等待后 500**，
于是「`file_sha256` 上唯一索引」从第四轮那句「更精确」升成**下一轮该做**。

### HTTP 面复跑：三代读数并列（同夹具、同库形状，只差 `accept_upload` 里判重的读法）

| 时点 | 两发往返 | 库里 | 键 | B 的下场 |
|---|---|---|---|---|
| 2026-12-14 步 V（`kb_p6r4`） | `a=0.253s / b=0.140s` | **两篇**（12101 / 12102）同一枚摘要 | **四条** | 200，**全程零报错** |
| 2026-12-15 步 AE 之后（`kb_p6r5`） | `a=2.114~2.171s / b=2.061~2.078s` | **一篇** | **两条**（PARSE + 受理那条 ACL） | **500 `internal_error`**、回执里没有 `data` |

另外两格：**顺序重传** 0.023~0.028s 命中 `deduped=True`、四列库内坐标全 `None`（步 R 中性化在真库上
仍成立）——这条否证「那条 `FOR UPDATE` 把每一次重传都变成了撞锁」；**窗口随提交闭合**且第三发照样
命中、作业键停在 2，并直接读 `information_schema.statistics` 的 `non_unique` 证
`ix_document_file_sha256` **此刻仍非唯一** ⇒ 这条路上结构性没有 1062，兜底的不是唯一键、
是窗口里那把锁。**B 到底卡在哪一句、拿 1205 还是 1213，本档量不到**（`kb` 用户没有 PROCESS 权限，
现量 1227；响应体也不带 errno），逐格锁形状归 C8，两档不互相顶替也不互相推论。

### 变异复验：替身级七发全杀，加一发跨三档的复现

`AE-M0` 摘掉两条 `with_for_update` → 红「锁定读 0 处，应为 2」；`M1` 第一条写 `of=Document` →
红「锁定读必须零参数」；`M2` 第一条带 `limit(1)` → **两格红**（形状闸 + 那个假阴性用例）；
`M3` 两条读合回一条 join → 红「判重不许重新 join」；`M4` 把短路提到 kb 闸之前 → **八格红**
（次序闸 + 去重命中那一族 + 软删库那格）；`M5` 判重退回闸门串末尾 → 红「判重必须是本事务的第一句读」；
`M6` 第二条去掉锁定读 → 红「锁定读 1 处，应为 2」。**每发红话都点得到名，没有一发靠夹具坏。**

跨三档那一发（`M0` 重跑，带真库）：替身级 1 failed、真库八格 **6 failed / 2 passed**、
HTTP 面三格 **2 failed / 1 passed**，红话逐字是「窗口里就留下了不止一篇：AE 的排除没生效」，
读数 `a=0.072s b=0.033s`、两篇（3373 / 3374）同一枚摘要、B 回 200——**这就是步 V 那份读数的复现**：
同一具夹具、同一枚摘要，把写路径退回普通读就长回 2026-12-14 那个形状。八格里活下来的是 C2 与 C7，
它们钉的本来就是「**不该挡**」，摘掉锁仍绿是预期而非漏检（这两格防的是反方向：过度串行）。

### 五条量具侧新事实

1. **`ServerErrorMiddleware` 送出信封之后仍 `raise exc from None`**。`@app.exception_handler(Exception)`
   装的是它，于是 `TestClient(app)` 默认档（`raise_server_exceptions=True`）把一次生产 500 变成
   「用例抛异常」——AE 之后首跑那发 1205 正是这样炸进用例的（`INSERT INTO document …
   file_sha256=None`、请求 2043.38ms，红得像是产品坏了）。真依赖那档要量**生产形状**必须
   `raise_server_exceptions=False`；`test_api_chat.py` 与 `test_app.py` 早就这么取舍，本文件是第三次撞上。
2. **purge 幽灵是量具不确定性的唯一来源**：被 `delete` 掉而 purge 没追上的记录仍占索引位置，
   宽界行罩不住它们。C8 第一版因此一红一绿——修法是把区间收到被读摘要末位十六进制的 ±2
   （`_GAP_BRACKET_OFFSET = 2`）再单取一枚邻居，幽灵结构上进不来。**界行的宽度是判据的一部分。**
3. **「锁窗口里对面停在哪」不能靠事后 `elapsed` 归因**——必须有事前探针（`ThreadCall.alive`）。
   加了它之后 C3 / C5 / C8 三格才第一次分开「挡住了」与「碰巧慢」。
4. **散文承诺了不存在的断言，是本步自己写出来的坏**：`test_api_documents_race_rustfs.py` 文件头与两处
   docstring 都写「承重的断言是『B 返回时 A 还停在里面』，见那条 `proxy.parked`」，而 grep 证明
   `parked` 只赋值、从未被 assert——缺了它，三条断言全部退化成「测了一次顺序上传」。已补真断言，
   且取记号必须排在 `release.set()` **之前**（放在 `finally` 里就是恒假）。同批立的一条已在
   `rules/http-entry.md`：**引用别处的句子要嘛逐字抄、要嘛写句面，不写行号**——本步新写的散文里
   零枚 `file.py:NN`（`grep "\.py:[0-9]"` 五份改动文件全空），并把上一批留下的
   `workers/hop_parse.py` 那句换成句面引用。
5. **一条绿话没有工具输出就不算绿**（规矩 24 的另一面）：本批更早的会话里曾无输出地声称过
   「`make lint` 通过了」，而当时它正红在三处 E501 上。上面每一句绿话都带现跑输出。

### 在册代价与本格未验（不是遗漏）

- **后到的那一发没有可分支的话术**：裸 1205 ⇒ 500 `internal_error`，与「服务端真坏了」同形。
  本轮裁决**不加新码、只登记暴露面**；两件未做的处置（翻成 503/409 / 上唯一索引接住 1062）
  都动 `core/errors.py` 的映射表或规矩 14 的键作用域，属下一轮，逐条写在
  `rules/ingest.md`「受理侧的去重窗口」那节末尾。
- **判重的锁窗口含一次 `store_raw` 的对象 PUT**（键要 `document_id`，只能排在建行之后）。
  与 `workers/hop_parse.py` 那处「不取 `FOR UPDATE`」是同一条取舍，这里**有意接受**；
  窗口长度只在夹具的 2s 上界里量过，**真 RustFS 慢 PUT 下的长度未量**。
- **交错与死锁整族只写判据、不量**（第四轮同一条裁决）：C3 / C6 量到 1213 是「这一发被撞成牺牲者」，
  **不等于「死锁已排除」**——全局锁序的反向路径由外键父锁构成，本轮没有测它。
- **生产配置下的 1205 不可达**：`innodb_lock_wait_timeout=50` 长于任何网关超时，客户端先拿 504。
  本族读数是**夹具压到 2s 才量得到的**，别把它当成生产上「用户会看到 500」的读数。
- **替身级 80 条不因八格真库改口径**：SQLite 不渲染 `FOR UPDATE`（`rules/acl.md` 已记），
  那 80 条证的是语句形状与次序，竞态语义只在真库那档。
- **`_lock_kb_anchor` 没有写**，且**没有用例能证它必要**（C5 已把裁决点量成 1205）。
  如果哪天翻案（例如换成 `READ COMMITTED`，gap 锁语义随之改变），要重写的是 C5 那一格而不是这里。
- 两枚 scratch 库 `kb_p6r4` / `kb_p6r5` **都留着**，收尾交用户裁决，本轮不擅自 `drop database`。

### 本步登记给 AF 的账（只登记，不动）

- `README.md` 那族数字**四处同错一起换**，按本步现量填：门禁 `5470 条测试通过` /
  覆盖率 **98%**（14326 条语句缺 321 行）/ skip 是**二十枚**（13 枚 `*_mysql.py` + `*_rustfs.py`
  加 7 枚 `*_server.py`，与 `make test` 的 20 skipped 对得上）/「这十八枚各自都在真依赖上跑过一次」
  那句要整族重写并**只数真跑过的文件**（新增的 `test_ingest_dedupe_mysql.py` 本步已真跑；
  逐枚清点归 AF）。旧文本里的「十二枚 / 六枚」是 AC 那一时点的数，不要心算 +1。
- `docs/progress/p6-round4.md` 那句「`intake.py` 全文件仍零 `FOR UPDATE`」：它带第四轮锚点，
  **不是假话句**，按「旧数留闭环」处置——在 AF 里给它加一句指向本节的旁注，不改原句。
  `CLAUDE.md` 同义那句无锚点，已在本步当场改口（见上面）。
- 既有行号引用整族扫一遍换成句面：`tests/test_app.py` 的装配断言那格、`workers/__init__.py` 的
  两个出口那句裁决、`core/errors.py` 的 `logger.warning` 分工句、`CLAUDE.md` 里的 `api/chat.py` 那处、
  以及上游 `enumerated.py`（上游文件的行号是**别人的**文件，可保留但要写明是上游路径）。
- 本步新写的散文里零枚 `file.py:NN`（`grep -n "\.py:[0-9]"` 五份改动文件全空），这条判据
  要在 AF 里对整轮复扫一次，别只信本步。

---

## 步 AF 的读数（整轮文档闭环 + teardown，2026-12-15）

**证据层级：文档级 + 门禁级**。本格零行为改动（`src/` 只动 docstring 里的指针）、零新真依赖读数——
本轮的真跑读数在 Z~AE 六格已拿完。AF 要证的只有两条：**同一个口径只有一处真值**，
以及**散文里没有会被下一步顶假的句子**。两条各有机器证法，逐条在下面。

### 1. canonical 落位：三处各管一层，互相都不抄

本轮新立的节在 `rules/http-entry.md` 末，标题「文档读端一族与软删」。分工是按**层**切的，
不是按主题切三份重复写：

| 现位 | 只管这一层 | 明确不管 |
|---|---|---|
| `rules/http-entry.md`「文档读端一族与软删」 | 跨层口径：六条分页判据、详情与列表那条**刻意不对称**、软删与不存在的两处反差、墓碑先于冻作业的硬次序、`job_document_deleted` 为什么必须与 `JobStateError` 分码、以及「仍未收口」那一族 | **不抄字段表**（抄了就会漂，门禁只比代码与 `docs/api.md`） |
| `docs/api.md` 三枚小节 | 对外字段表（详情十四键、列表元素五列 + `meta` 两键），键集与状态码由 `tests/test_api_docs.py` 双向对拍 | 不管服务层为什么这么选 |
| `services/documents/{reads,removal}.py` 两份模块 docstring | 服务层的完整取舍（为什么排点提首句、为什么不 join `knowledge_base`、为什么并发只能到替身级） | 不承担「别处能找到」的义务 |

同时把三处**指针本身**做实：`reads.py` 那句改指节名 + 条号（见下面第 3 条，它此前是一枚活悬空指针）、
`http-entry.md` 进程入口那节末尾那句「canonical 随步 AF 落」改成「已落在本文件末节」，
`CLAUDE.md` 现状段同批。

### 2. 行号引用一族：AE 交下来的处方是「别只信本步」，当场兑现

AE 登记的原话是「本步新写的散文里零枚 `file.py:NN`（grep 五份改动文件全空），这条判据要在 AF 里
对整轮复扫一次，**别只信本步**」。**复扫第一次就否证了那条 grep 的射程**：它只写 `.py:NN`，
而仓里的行号引用实际有**三种形状**，一种比一种隐蔽。

| 形状 | 判据 | 抓到的量 | 本轮处置 |
|---|---|---|---|
| `path/file.py:NN` | `grep -nE '\.py:[0-9]+'` | AE 那条 grep 能抓的那一类 | `rules/**` + `CLAUDE.md` **仓内坐标 32 → 0**（同一条判据跑 `git grep HEAD` 取老值：43 处命中里 11 处是第三方包坐标，见下面第四条分界）；本轮台账 25 → 0（只剩 2 处上游包坐标，属下面第四条）；本轮 `src/` footprint 4 → 0 |
| `path/file.md:NN` | **上面那条完全抓不到** | 本轮台账 21 处、`rules/vectorstore.md` 1 处（指已收口台账）、`rules/http-entry.md` 3 处（是 AD 留下的**标本**，见下） | 台账 21 处换成句面 / 小节名；`vectorstore.md` 那处换成小节名 + 句面；3 处标本保留并写明「错号本身是证据」 |
| 裸 `:NNN` / `（:181）` / `README.md` 里的 `256` | 两种都不抓 | 本轮台账 14 处、README 5 处（`256`、`259-260`、`283`、`294-295`、`:110`） | 台账与 README 全清。**同族反向也要记**：裸号判据会把 `:9001`（RustFS 控制台端口）当行号抓出来 |

新立的分界（这一条此前没有成文，本轮第一次有裁决）：

- **活文档不写行号**——`.claude/rules/**`、`CLAUDE.md`、`README.md`、`docs/api.md`、
  **当前轮**台账、`src/` 的 docstring。指针只允许三种：文件路径、小节标题、测试函数名。
- **已收口的历史台账保留原行号**——`docs/progress/p6-round1~4.md` 与 `p6-round2-readings.md`。
  它们是带日期锚点的证据本体，把 `:225` 换成句面等于**用今天的行号重写昨天的读数**；
  改一个已经提交的台账，比留着错号更坏。
- **`docs/archive/` 的冻结快照例外**（`CLAUDE.md.2026-12-12.md:1955`）：按定义不再变，行号就是它最好的坐标。
- **第四族根本不在射程内：指向第三方包源码的坐标**（复扫时逼出来的，判据与上面三条都不同）。
  现量 `rules/**` 9 处、`CLAUDE.md` 2 处、本轮台账 2 处，形如
  `sqlalchemy/dialects/mysql/enumerated.py:96-104`。留着的理由**不是**「它不会漂」——它随依赖升级照样漂——
  而是**它引的是已钉版本的上游实现，是「我们读到的事实」而不是「要回去改的地方」**：
  换成小节名等于把「上游注释明写放过空串」这类证据降级成一句无法复核的转述。
  **AF 对这一族做的是消歧义，不是清零**：HEAD 那 11 处 vendor 命中里有 7 处写成裸名
  （`enumerated.py:96-104`、`table.py:426-432`、`loading.py:1135-1142`），裸名在两个意义上骗人——
  看不出是哪个包，也看不出它不是我方文件。于是**同一条 grep 把它们数进「仓内引用」**，
  上面那句「40 → 0」就是按过滤器口径成立而不是按事实成立（按事实是 **32 → 0**，老值 43 = 32 仓内 + 11 vendor）。
  现在裸名全部换成带包名的全路径，**代价是本判据的 vendor 命中数从 4 涨到 12**——
  这是「把一个错的分法改对」必然出现的数字变坏，写在这里免得下一轮把它读成回归。
  这一族没有门禁，也不该有（`pyproject.toml` 里不存在、也不应该存在一条比对上游行号的闸）；
  要挡的是升级依赖时这些坐标静默失效，处置是**按族点名**而不是清零。

**三枚当场验伪的指针**（这是本轮最硬的一条读数，因为它把「行号会漂」从推论换成实测）：
机器把台账里每一枚 `file:NN` 拿去认证——目标行越界、目标行是空行、文件不存在，三种判一个不落。
结果 21 枚里 **3 枚可疑**：

1. `rules/workers.md:173` 指着**一个空行**。那句「判死后重传同一文件仍是去重命中」今天在第 209 行，
   而**写它的那一刻**（`9648a38`，步 AC）该句在 204 行——**偏 31 行，且不是漂移，是落笔时就错**。
   「当场核过」不成立：核的是句子在不在，不是行号对不对。
2. `docs/api.md:896` 也指着空行，同一族。
3. 唯一「合法」的那枚是 archive（见上）。

同一条处方还留着一个反向样本：`http-entry.md` 里 AD 立规矩那段**自己举的反例**就带行号
（`docs/api.md:1150`、`README.md:143`）——那是标本不是指针，处理方式是**就地写明「引的是当时的
错号，不要当指针跟」**，而不是抹掉（抹掉等于把那条否证的证据一起抹了）。台账里同类两处同法处理。

### 3. 一枚活悬空指针：「未兑现的出处引用」的第三种形状

`reads.py` 模块 docstring 写着「裁决过程在 `rules/http-entry.md` 的分页六条」，而那一节当时**还不存在**。
这与 AD 剥掉的那两处（引用别处、别处查无实据）、步 Y 剥掉的 15 处（把真库读数挂错列）
是三个不同形状：

| 形状 | 写的时候 | 病 |
|---|---|---|
| 步 Y 那 15 处 | 出处存在，但**射程不符** | 把局部读数当全局背书 |
| AD 那 2 处 | 出处**从未存在** | 编造引用 |
| AF 这 1 处 | 出处**还没写，排在后面的闭环步** | 期货：指针先于内容落地 |

第三种最容易漏，因为它不是假话，是**一句到点会成真的话**——问题只在于没人回去兑现它。
处置不是删（删掉就是把刚写完的 canonical 又弄丢一次），而是**节落地后把指针改成节名 + 条号**，
并在台账里留这一格，让下一位知道这类指针的判据是「闭环节有没有回去改」而不是「grep 有没有红」。

### 4. 一通覆盖率读数的 12 行差额：读数不能与被测的树并发

同一棵树两通 `make test-cov`：前一通报 `services/documents/removal.py` **70%（43 句缺 13）**，
后一通报 **98%（43 句缺 1）**，差额 12 行正好是 TOTAL 的 333 与 321 之差。代码一字未动。
差别只在**前一通还在跑的时候我改了 `removal.py` 的 docstring**：coverage 拿运行期数据对
**当下磁盘上的行号**，源文件在测量中途变过，整张行表就错位——它把 import 段报成未执行。

由此立一条操作口径（此前只是习惯，没成文）：**取基线数的那一通必须独占工作树**，
改动做完再跑，跑完之前不落笔。同理适用于 `make test` 的 passed 数——那一通的红话可能只是编辑期。
这不是本轮唯一的量具侧坑（AE 那节记了 `raise_server_exceptions` 与 purge 幽灵两枚），
但它是**唯一一枚会伪造回归**的：前两枚让用例变傻，这一枚让数字变谎。

### 5. 门禁与基线（现量，两通分开报）

| 通 | 结果 |
|---|---|
| `make lint` | All checks passed |
| `make type` | Success: no issues found in 181 source files |
| `make test`（不带 `--cov`） | 5470 passed, 20 skipped, 63 warnings in 85.70s |
| `make test-cov` | 5470 passed, 20 skipped, 96 warnings in 107.75s，`src/kb` 14326 句缺 321 = **98%** |

**这一表取的是改动全部落定后的那一通**（上一节那条「独占工作树」的口径当场生效：`src/` 的 docstring
换行改完才跑，于是第 4 节那个 12 行差额不再出现在收口数里）。数字与改动前那一通逐字相同
（14326 / 321 / 98%、footprint 六个文件一个不变），只有墙钟差几秒——所以那个 98% 是稳定值，
不是「恰好在那一刻对上」；秒数不跨机可比，台账记的是**同一通**里的两个数。

本轮 footprint 逐文件：`api/documents.py` 47/100%、`api/fields.py` 8/100%、
`services/documents/reads.py` 101/100%、`services/documents/__init__.py` 4/100%、
`services/ingest/intake.py` 142/100%、`services/documents/removal.py` 43 句缺 1 = 98%
（缺的那一支是 `_stamp_tombstone` 回读为空——规矩 12 要求写的防御分支，构造它得让库自己说谎）。
`api/acl.py` 100%、`services/acl/grants.py` 100%、`workers/settle.py` 115/100%（第四枚通道落在这里）、
`services/acl/guards.py` 37/100%（步 AC 起）。
文档面核数（现量，不是散文主张）：`docs/api.md` 两张错误码表 18 + 22 = 40 行数据、
`### ` 端点小节 13 枚、`tests/test_api_docs.py` 仍是 14 个 test 函数——**这三个数只在台账里出现，
不进散文**（口径见 `rules/http-entry.md`「散文不写端点总数」那节）。

### 6. `docs/api.md` 改的是三处**未来时态**，不是数字

步 Z 收掉的是枚数句那一族；AF 回查发现另一族同样会腐烂，而且更安静——**把上一轮的裁决写成
「属于下一轮」**。三处：

1. 「并发上传同摘要 → **两篇文档、两条 PARSE 键、全程零报错**」：步 V 的真库读数，
   **到步 AE 不再成立**。改成「当时是两篇」并补上今天那一篇 + 1213/1205。
2. 「并发去重那格的三条出路……**属第五轮的裁决**」：第五轮已闭。改成「读法改了，判据没改」，
   三条出路**仍未采纳**（C5 量到 1205，连锚点退路都不必启用），代价两条点名。
3. 「作业的读端只到进度，不到原因，**也没有出口**」：步 W 那节那句「只有读没有出口」同族——
   `rejected` 从步 AC 起有 HTTP 侧生产者了，**重排与取消仍然没有**。两处（`api.md` 与
   `http-entry.md` 步 W 那节末）同批改，改法是**划开而不是删**：划掉「只有读没有出口」那半截，
   留下「重排 / 取消属文档管理那一族」那半截。

判据形状值得记一句：**「本轮 / 下一轮」这种相对时间词，在闭环节必须逐处换成绝对日期或步号**，
它不会让门禁变红，只会让读者拿着过期支票去找一笔早已兑现的账。

### 7. teardown 四张清单（全部现量，不用上一轮的表）

| 面 | 现量 |
|---|---|
| 容器（7 件） | `kb-mysql`(healthy) / `kb-redis` / `kb-rustfs`(healthy) —— 主栈；`kbrj-etcd-1` / `kbrj-rustfs-1` / `kbrj-standalone-1` —— **别的 worktree 的栈，一个字节都不碰**；`rustfs-meta` —— `docker inspect` 判为 2026-12-08 的既有容器（不是残留，同第四轮那次判定） |
| 卷 | `biz_km_{mysql,redis,rustfs}-data`（主栈）+ `kbrj_{etcd,milvus,rustfs}_data`（别家）+ 一批哈希卷（不属本轮命名前缀） |
| 网络 | `biz_km_default` / `kbr`（+ `bridge` / `host` / `none` 内置） |
| 本轮前缀 | **`kbstep*` 零残留**（`docker ps -a` 全量 + grep 现量，不是照抄第四轮那句） |

**这张表与第四轮那份逐字复现**（主栈三件 + `kbrj` 三件 + `rustfs-meta` 无 project 标签、
创建于 2026-12-08；`biz_km_*` 三枚卷、`kbrj_*` 三枚卷、`biz_km_default` / `kbr` 两枚网络）——
本轮没有新增任何 compose project，是 teardown 的**干净档**。唯一的差集是 `docker volume ls` 里另有
**二十余枚 64 位哈希名的匿名卷**：它们不属于任何本轮命名前缀，`docker ps -a` 也没有对应容器，
归属查不清 ⇒ **不动**（删无名卷的风险高于留着），在此点名免得下一轮把它当本轮残留。
顺带记一条反面：本轮草稿里我曾按会话记忆写下「上一轮记的是 `kbrj-*` 四件，今天三件」——
**回查 `p6-round4.md` 那张表，它记的就是三件，四处的那个数来自我自己的上下文记忆而不是台账**。
这正是 teardown 必须现量、且现量之后还要回查台账原文的理由：错号与错数最容易从记忆里流进来。

scratch 库（走 `kb-mysql` 容器 env 取凭据、不回显）：`kb` / `kb_p6r4` / `kb_p6r5` 三枚都在。
迁移位置现量：仓库 head = `0005_job_rejected_status`（共 5 枚），`kb_p6r4` 与 `kb_p6r5` **都在 head**，
主栈 `kb` 库停在 `0001_initial` ⇒ 落后 **4 枚**——`CLAUDE.md` 那句「落后 head 四枚」这条**核实为真**，
没改成散文里的旧数。

### 8. 交用户裁的一笔（AF 不擅自 `drop database`）

三枚 scratch 库住在**主栈** `kb-mysql` 容器里，不随任何一轮拆栈消失。`kb_p6r4` 是第四轮并发读数的
证据本体、`kb_p6r5` 是第五轮的（本轮 C1~C8 八格跑在升到 head 的 `kb_p6r5` 上）。
授权范围一直是「核残留 + 临时产物 `rm -P`」，删库不在里面。留下的代价已写在 `CLAUDE.md`：
下一轮要复现那批并发读数，得先升库或改名（`kb` 落后 4 枚）。**要删请明说**，一句话的事。

### 9. 整轮未收口（范围，不是遗漏；逐条指名归哪一轮）

- **死锁整族仍未量**：本轮只写判据、不量交错（同第四轮裁决）。真库那两格只证两端各自真的持锁，
  **别读成「死锁已排除」**。
- **生产 50s 上限下的真实形状**未量：八格夹具把 `innodb_lock_wait_timeout` 压到 2s，
  所以「gap 级排除」量到的是 2s 等待，生产那是 50s 等待后 500。
- **慢对象存储 PUT 撑开的锁窗口长度**未量：AE 的锁定读排在事务首句，PUT 在提交前，
  两件事的乘积只有真延迟能给。
- **失败那发的 500 形状**：裸 `OperationalError` 越过 pydantic ⇒ `internal_error`，与「服务端真坏了」
  同形。本轮裁决**不加新码、只登记暴露面**（`rules/ingest.md`）；要分码得先给 `llm/classify`
  之外的一处驱动异常归因，属独立一轮。
- 物理删除与回收站、索引侧清理、kb 软删的连带、per-owner 可见性、重解析（`REINDEX_ALL` 零 handler）
  ——逐条在 `rules/http-entry.md` 新节末与 `docs/api.md`「本轮未交付」。
- **行号引用债未清完**：**AF 的清账射程是本轮 footprint，不是全仓**。剩余量按下面 §10 那条可复现判据
  现量：`src/kb` 72 处 / 35 个文件（含 12 处 vendor 坐标）、`tests/` 102 处 / 47 个文件、
  已收口的 round1~4 台账 57 处（**那一族按分界保留原行号，不是债**）。
  全仓整族换要么立一条「加一条 AST/文本门禁」的裁决，要么按轮次分摊；单次批量替换会造出
  几百处不可审的 diff，正是步 Y「不做批量替换」那条裁决躲开的形状。

### 10. 收尾自查：债数不带判据命令，就等于没有数

上面那条在册债，AF 初稿写的是「69 / 96，涉及 82 个文件」。**同一个仓、同一天、两种过滤法**：
初稿那版用 `git grep` 加一条「排除带包名前缀的 vendor」的管道，收尾复跑用
`grep -rnE '\.(py|md):[0-9]+' <路径> --include='*.py'`（不排除任何前缀），
于是 `src/kb` 72 / 35 文件、`tests/` 102 / 47 文件——差额全在**裸名 vendor**（`_base_client.py:1223`、
`table.py:426-432`）算不算债这一件事上。两版都不算错，但**都不自明**，而初稿那种写法读起来像事实。

由此立的第三条口径（与规矩 25 并列，属量具面）：**写计数债必须同时写判据命令**，
否则下一位复现不出来，只能重新发明一套过滤法并得到第三个数。同一个理由也解释了本文件里
「文档面核数（现量，不是散文主张）」那一族——40 行 / 13 小节 / 14 个 test 函数，
它们的判据是**数什么对象**写在句子旁边。
