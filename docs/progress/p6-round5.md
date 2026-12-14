# P6 第五轮 · 文档读端一族 + 去重竞态（步 Z 已交付，其余待办）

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
| AA | `GET /v1/documents/{document_id}` 详情读端（含先建 scratch 库 `kb_p6r5`） | 待办 |
| AB | `GET /v1/documents` 列表端点 + 分页五口径（新立） | 待办 |
| AC | `DELETE /v1/documents/{document_id}` 软删 + 第四枚结算通道 `discard_pending` + worker 侧冻结排点 | 待办 |
| AD | 端到端串链用例（上传 → 列表 → 详情 → 授权 → 引用 → 删除） | 待办 |
| AE | 去重竞态落地（`_has_duplicate` 拆两条单表锁定读并提到事务首句；kb 锚点降为 G3 的退路） | 待办（**优化项，按用户追裁排后**） |
| AF | 文档闭环（`kb-round-closure` 顺序）+ teardown 三张表 + `CLAUDE.md` 现状段 | 待办 |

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
| `tests/test_api_docs.py:167` 夹具注释 | 「`disabled` 下**十枚端点**里只有两个探针可达」 | 「`disabled` 下只有 `/healthz` 与 `/readyz` 两枚探针可达」（改成点名，比数数更可核） |
| `README.md:13` 「当前状态」段 | 「业务端点**十枚**：」 | 「业务端点逐枚列在下面（完整清单以 `docs/api.md` 的「端点」一节为准）」+ 就地写明为什么不写总数 |
| `README.md` 「测试与门禁」段 | 「**十枚端点**各发一发真请求」 | 「文档「端点」那一节里的每一枚各发一发真请求」 |

四处同族、同样会在加端点那天变假（**不在计划点名的五处之内，是复扫时另捞的**）：

1. `docs/api.md` 错误码表前言第二句：「其余各行由另外**五个端点**产出——三个只读探针、
   `POST /v1/documents`、`POST /v1/chat/stream`」——这句**已经变假**（授权写端那一族与作业进度读端
   各自也产了行，五枚这个子集数停在第三轮）。改成「产点逐行写在「触发条件」那一列里」+ 点名族。
2. `README.md` 「测试与门禁」里「**第三轮起**其中三枚带路径参数、**第四轮起**是四枚」——步 AA/AC
   各会再加一枚带路径参数的端点，这句到步 AA 就假。改成「带路径参数的那几枚（授权那一族与作业进度
   读端起，此后每加一枚都算在内）」。
3. `tests/test_api_docs.py:143` 夹具注释「升成 kb_admin 对另外**六个端点**一个字节都不变」→
   「对授权那一族以外的端点一个字节都不变」。
4. `tests/test_api_docs.py:823` 成功码用例 docstring「本轮**六个端点**全是 200」→
   「把码写死在测试里（哪怕是今天恰好全对的 `200`）」——顺带修掉「本轮」这个会随轮次推移变指称的锚点。

### 2. 复扫处方：两条，且第一条不足以证消干净

```bash
grep -rn "[一二三四五六七八九十][个枚]端点" docs README.md tests src .claude CLAUDE.md
grep -rn "端点.\{0,4\}[一二三四五六七八九十][个枚]" docs README.md tests src .claude CLAUDE.md
```

**这一格踩到的事实**：计划原验收句只写了 `九[个枚]端点\|十[个枚]端点` 一条处方。它在改前只命中
四处，`README.md:13` 那句「业务端点**十枚**」因**词序相反 + markdown 加粗**躲过；把处方放宽成
`[一二三四五六七八九十][个枚]端点` 仍然躲（同一族）。真正抓到它的是「端点在前、数词在后」那条。
所以两条都要跑，且**任何一条单独跑出的零命中不构成结论**——这条已写进
`.claude/rules/http-entry.md` 的「散文不写端点总数」那一节。

两条跑完的净命中全部落在**四类豁免**里（逐条点过，不是「大概都是噪声」）：

- **台账与 `CLAUDE.md` 现状段的历史序数**：`docs/progress.md:15`/`:78`、`p6-round4.md:493`/`:784`
  （后两条是当时那两条 grep 处方本身）、`CLAUDE.md:194`「步 W 落了第十枚端点」。说的是「当时第几枚」，
  是锚点；抹掉它反而毁掉可追溯性。
- **数固定一族而非全库总数**：`api/acl.py` 的「三枚端点」（`http-entry.md:608`、`jobs.py:6`、
  `test_api_acl.py` 六处、`test_job_chain_closed.py:15`、`test_api_jobs.py:424`）。那一族由 route
  文件钉住，加别的端点不变假——但新加一枚进**那一族**时同样要顺手改，这条限定也写进了 rules。
- **`docs/archive/` 的冻结快照**：`CLAUDE.md.2026-12-12.md:1955`（拆分前的全文快照，按定义不再改）。
- **「一个」当量词用**：「少写一个端点都会红」（`README.md:68`）、「门禁比的是缺一个端点的集合」
  （`docs/api.md:955`）、「本端点只吃一个文档」、「加一枚端点的连带必改是五件」。断的不是枚数。

### 3. 顺带修掉的一处同文件自相否证（步 E 那一节末）

`http-entry.md` 的「第一个带请求体的写端点」一节曾写着「读 `job_id` 进展的端点**今天仍不存在**」，
而同文件下面的「作业进度读端」一节明写 `GET /v1/jobs/{job_id}` 已于 2026-12-14 步 W 挂上——
**同一份文件内自相否证**，与步 Y 收窄的 `workers.md` 那处（`docs/progress/p6-round4.md:747` 记的
「`:375-377` 那句自相否证收窄为 PARSE / CHUNK 两支」）**同族**。按同一裁决「改文档不改代码」处理，
形状照 `workers.md` 的既有先例：**rules 只留收窄后的现状断言 + 日期，纠错流水写在这里**。

同格把步 W 那节的「加一枚端点的连带必改」清单校正过：旧句记「六件，其中四处没有闸」并把
「**四处「九个端点」→「十枚」**」列在其中一件，那份位置清单里两处行号已漂
（`docs/api.md:940` → `:949`、`README.md:568` → `:582`）且漏了 `README.md:13`；现在计数句整族已消，
那件从清单里摘掉，句子改成「五件，其中三处没有闸」。**旧行号为什么会漂本身就是这条口径的理由**，
但逐处流水只记在本台账，不留进 rules。

### 4. 两条都核过但**判定不改**的在场句

- `.claude/rules/workers.md:173`「判死后重传同一文件仍是去重命中……出口是后台用 `attempt + 1` 键
  重排，而**那个端点今天不存在**」——**仍为真**：它指的是「重排」那一族（`http-entry.md` 步 W 那节末
  「只有读没有出口（重排 / 取消属文档管理那一族）」同一件事），不是步 W 那枚只读进度端点。
  不改。留在这里是为了让下一次 grep 到「今天不存在」的人不必再重推一遍。
- `README.md:49`「九个键里没有 `last_error`」——数的是**响应字段**（作业进度那一发的 `data` 键集），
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

`GET /v1/documents/{document_id}` 落地，兑现 `docs/api.md:896` 挂着的那笔在册欠账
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
`test_api_documents_detail_mysql.py:53`）。**提交里枚数句零改动**——步 Z 第 6 节那句「若还得顺手改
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

机制（`db/models/common.py:98-104`，`TimestampMixin.updated_at` 带 `onupdate=utc_now`）：
seed 时 kwargs 已把 `updated_at` 插成目标值，随后 `setattr` **同值**不构成脏——UPDATE 语句根本
不带这一列，于是 SQLAlchemy 在 flush 时按 onupdate 把列盖成 `utc_now`。「我显式写了值所以 onupdate
不会动它」只在**该列出现在同一条 UPDATE 的 SET 里**时成立（替身级 30 发里指针那条 UPDATE 显式带
`updated_at = UPDATED`，所以那边一直没炸）。修法：seed 把两枚时间列都写成 CLOCK，只有指针那次
UPDATE 才显式写 UPDATED——两侧用例同批改，红话进注记。

### 5. 三发变异复验（每发记红点与绿的一侧）

| 变异 | 结果（逐字） | 绿的一侧 |
|---|---|---|
| M-A 摘掉 `reads.py:124` 的越界自查（`if not _is_plausible_id(…)` → `if False:`） | `FAILED …::test_an_absurd_document_id_is_404_not_a_driver_error` — `E Failed: DID NOT RAISE NotFoundError`（`for absurd in (True, OVERSIZED, 0, -1)` 第一颗 `True` 就中——垃圾被读成「租户的第一篇文档」） | 同文件其余 29 发**全绿**，含 HTTP 越界那组（pydantic `le=` 先跑）⇒「端点 422 / 服务层 404 互不顶替」由绿侧证成 |
| M-B 详情嵌一层 `current_version: {...}` | 替身级 6 红（`test_the_success_body_has_exactly_fourteen_keys` / `…record_shape` / `…null_progress_columns` / `…pointer_wins…` / `…shares_the_upload_receipt_vocabulary` / `…stays_unexposed`）+ `tests/test_api_docs.py::test_the_documented_response_fields_are_the_real_ones`：`E AssertionError: GET /v1/documents/{document_id} 的响应字段表与实际不符 / Extra items in the left set: 'version_no' 'current_version_id' 'status'` | 文档小节集合对拍那条仍绿（键名没变、只挪层级——**平铺才有闸**这句话的红侧与绿侧各拿到一次） |
| M-C `status` 渲染成 `DocumentStatus` 词汇（`"draft"` 顶替指针版的 `parsing`） | 替身级 4 红，设计靶 `test_the_unwritten_record_status_column_stays_unexposed` 在场；话术对齐格红话 `E AssertionError: assert 'draft' == 'parsing'` | `test_api_docs.py` 14 条全绿（键集没变、值不在对拍射程）⇒「同一词汇表」只由行为用例守着，文档闸顶替不了它 |

恢复纪律照旧：未跟踪文件 `cp` 基线 + 替换式 `assert count==1` 不唯一即中止，复验后 sha256 回
`e2df1a2c…`（documents.py）与 `c95a1cc4…`（reads.py），与变异前逐字一致。

### 6. 夹具侧新事实

- `factories.make_tenant(session, slug=…)` **不开放 `id_`**——真库档的固定租户必须直构造
  `Tenant(id=…, name=…, slug=…)`（自增号会让 `_wipe` 的 `where tenant_id = :t` 删不到本轮的行）；
  形状回码 `test_api_jobs_mysql.py:119`。租户哨兵占用集记为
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
