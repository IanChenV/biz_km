# P6 第五轮 · 文档读端一族 + 去重竞态（步 Z~AB 已交付，AC~AF 待办）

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

## 步 AB 的读数

`GET /v1/documents` 落地：全仓**第一枚查询参数**（此前 `grep -rn "Query(" src/kb` 零命中）、
第一枚分页读端、第一个带 `meta` 的成功体。五条分页口径新立（游标而非页码、不交 `total`、
`id DESC` 全序且游标键与排序键同列、列表根本不读枚举列、越界不夹取落 422），canonical 回填
在 `reads.py` 模块 docstring 与 `docs/api.md` 小节，`rules/http-entry.md` 那一节随步 AF 落。

### 1. 交付清单

| 件 | 内容 |
|---|---|
| `src/kb/services/documents/reads.py` | 列表半：`list_documents` + `DocumentListItem` / `DocumentPage` 值对象；五列 SELECT 不碰枚举列（规矩 11 的第三条出路「要么别读」，与详情格**刻意相反**且相反是判定）；`deleted_at.is_(None)`、`order_by(Document.id.desc())`、`limit(page_size + 1)` 多取一行判 `has_more`；服务层自查 `page_size < 1` 与 `_is_plausible_id`（越界空页不触库）、游标 `min(before_id, BIGINT_SIGNED_MAX)` 夹取 |
| `src/kb/api/documents.py` | 第三枚路由 `read_documents`（:181）：两枚 `Annotated` + `Query` 形状、`DOCUMENTS_PAGE_SIZE_DEFAULT = 20` / `DOCUMENTS_PAGE_SIZE_MAX = 100` 具名常量（:93/:99，不做签名里的字面量）；成功体首次带 `meta`（`has_more` / `next_before_id`） |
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
skip，涨的是 skip（16 → 17，`-rs` 明细点名 `test_api_documents_list_mysql.py:57`）。规矩 24 的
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
2. **「坏可空形状丢约束」外推到 `Query` 被否证**：`search.py:90-92` 那条 `Body` 读数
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
| M-A `deleted_at.is_(None)` → `is_(False)` | **两档同红，计划预期被否证**。替身级 `13 failed / 16 passed`，红话 `AssertionError: assert 0 == (5 + 1)` `+ where 0 = len([])`（`test_api_documents_list.py:349`）；真库 `4 failed / 1 passed`，红话 `assert 0 == 3`，`() = DocumentPage(items=(), has_more=False, next_before_id=None).items`（`test_api_documents_list_mysql.py:151`） | 唯一没倒的真库格是不经该谓词的那发（裸 SQL 计数格）⇒ 两档互为对证。「SQLite 全绿、真库才红」原是「NULL 比较在 SQLite 上宽容」的**外推**——处置按「改文档不改代码」：`reads.py` 口径五其三与真库档两处 docstring 已按读数重写 |
| M-B 摘 HTTP 的 `ge=1` | **替身级 29 发全绿（等价变异）**。机制：服务闸 `reads.py:278` 接住 `page_size < 1` 抛裸 `ValueError`，而测试装配是 `app_env=local`，`main.py:224` 的 local-only handler 把它糖成 422——**同一个 422 分不出是哪枚闸产的**（生产档该支走 `Exception` 分支 = 500） | 全绿本身就是读数：`ge=1` 在生产的作用是「把下场钉成 pydantic 422（带 `meta.problems`）而非 500」，这条替身级结构上区分不了，已写进 `documents.py` 下界段与越界格射程说明 |
| 组合探针（计划外，M-B 全绿后加跑：`ge=1` 与服务闸 `< 1`→`< 0` **双闸齐摘**） | 量出计划预言的**停摆形状逐字**：`?page_size=0` → `status 200`、`documents []`、`meta {'has_more': True, 'next_before_id': None}`（`limit(0+1)` 多取一行预判的下场） | 双闸全绿 ⇒ 单摘任一都不构成「这格被用例守着」；「下界承重」由设计理由升为实测，**两闸互备、都不可少** |
| M-C 摘 `order_by(Document.id.desc())` | 替身级 **3 failed**：默认页降序格、游标链格（红话 `assert [True, False] == [True, True, False]`，flags 少一环，`test_api_documents_list.py:376`）、SELECT 语句形状 AST 格 | 其余 26 发绿（谓词/越界/多取一行不受影响）⇒ 排序键只在「顺序断言 + 形状闸」两层有主 |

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
- **local 档的 `ValueError`→422 糖（`main.py:224`）是变异判定的一处盲区**：摘闸后「端点格应红」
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
- 越界 422 那一组**只断码不断 `meta.problems` 内容**（:550 的在册注释）：problems 的形状归信封层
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
| `docs/api.md:3-11` 首段 | 「知识库管理、文档读端仍未挂上」直接否证已交付的两枚端点 | 首段的轮次清单补「第五轮已落的两枚文档读端」，末句改成「知识库管理、文档**删除与重解析**仍未挂上」 |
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
