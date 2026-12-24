---
paths:
  - "tests/test_app.py"
  - "src/kb/api/jobs.py"
  - "src/kb/workers/claim.py"
  - "src/kb/workers/__init__.py"
  - "tests/test_api_jobs_mysql.py"
  - "src/kb/services/ingest/progress.py"
---
# http-entry · 第 17 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


### 作业进度读端（P6 第四轮 步 W：`api/jobs.py` + `services/ingest/progress.py`）

零迁移、零新依赖、零新配置、**零新提交点**（**「零迁移」只对步 W 那一轮成立**：2026-12-24 的
`0010_ingest_job_request_id` 给这张表追加了一列，而本端点是它唯一的 HTTP 读者——那一列没给
`get_session` 添提交点，下面的配额复验仍在）。销的是 `docs/api.md` 挂着的那笔在册欠账——「`data.job_id`
返回的是一个坐标，而没有任何端点读它」。四条只在 HTTP 面成立的口径，服务层那五条（不取行锁、
三类列不外发、脏枚举、软删隐身、**关联键外发**）canonical 在 `services/ingest/progress.py` 的模块 docstring。
响应体因此从九格变成**十格**——按 `rules/http-entry-29.md` 那条豁免，数响应字段是允许写进散文的，
因为键集由 `tests/test_api_docs.py` 钉着（改数就是改契约，改错就红）。
- **这枚端点是 `ingest_job` 的第一个 HTTP 读者，也是第一个「从 HTTP 读作业」的通路。** 它**不扩
  `ClaimedJob`**（`workers/claim.py` 那个 DTO 没有 `status` / `finished_at` / `last_error`），也不从
  worker 出口取实体——`workers/__init__.py` 那条「两个出口只给快照」的裁决因此不必重开。新写的
  `read_job_progress` 住在 `services/ingest/`（本包第五个模块），理由同前四个：它是链路语义而不是
  HTTP 拼装。
- **授权只到租户边界，不加角色闸，与三枚授权端点刻意相反。** 那三枚正面回答「谁能看这篇」——是
  **裁决结果**，所以必须管理员视图；这一枚回答「我排的那条作业走到哪儿了」，而**排队的人正是普通
  上传者**（`POST /v1/documents` 不因你是管理员才受理）。给它加 `require_grant_admin` 等于让最需要的
  读者拿不到最需要的那句话。风险不在「谁读得到进度」，在**它外发 `document_id`**：这是全仓第一处
  「同租户内把作业坐标翻成文档坐标」的通路，所以边界必须是租户 + 可见性，而不是「调用方自己填一个
  id」。per-owner（只有上传者读得到自己那篇）**不属文档读端那一轮**——步 AA / 步 AB 落详情与列表时
  同一取舍已经裁过（两枚读端同样只到租户边界），收窄属后续轮。
- **四种读不到的下场逐字同句 `作业不存在`**（404）：不存在 / 跨租户 / 所属文档已软删 / 坐标越界或
  非整数。分开报就做成了一台 id 枚举机。**软删那一支要有独立用例**：外键是 `SET NULL`，删文档不删
  作业，那一行仍在库里且窄读读得到——没有第二道谓词它就是 200，而调用方会一直等一个永不落地的终态。
  身份层那句 403「用户不存在或不属于当前租户」与这句**不合并**：那是身份、这是坐标，运维据此分得清
  该查装配还是该查数据。
- **规矩 11 那句「枚举列在行加载期抛裸 `LookupError`」在真 MySQL 上不成立——它是 SQLite 的形状**
  （2026-12-14 步 W 第一次在真库上跑，`tests/test_api_jobs_mysql.py`）。MySQL 方言把 `sqltypes.Enum`
  适配成 `mysql.ENUM`（`sqlalchemy/dialects/mysql/base.py:1239` 的 `col_type_map`），而后者对成员外的值
  **静默返回空串**（`sqlalchemy/dialects/mysql/enumerated.py:96-104`，上游注释：MySQL 自己不做校验、直接截成
  空串）。所以同一行脏数据在两种引擎上是两种坏法：SQLite 抛裸异常 ⇒ 用户侧 500，MySQL 给一个
  合法-looking 的 `""` ⇒ **零报错**，且它不等于任何一档。这把规矩 11 的**修法**变强（窄读之后必须自己
  判，否则 MySQL 侧只是把 500 换成沉默）而把它的**症状描述**收窄到替身。同一批读数里
  `CAST(col AS CHAR)` 回的是 **value 串**（`embed`）而不是序号——那正是窄读能自判的地基。
- **本端点不给 `get_session` 添第三处提交点**，且这一点由机器钉：`tests/test_app.py::_COMMIT_QUOTA`
  按 AST 数 `.commit()`，新文件配额是 0。变异复验（2026-12-14）：往 `api/jobs.py` 塞一处
  `session.commit()` ⇒ 红话逐字是「api/jobs.py 提交了 1 次，配额是 0」，不是静默通过。
