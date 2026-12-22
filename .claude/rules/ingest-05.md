---
paths:
  - "tests/test_api_jobs.py"
  - "tests/test_ingest_keys.py"
  - "src/kb/workers/__init__.py"
  - "tests/test_ingest_states.py"
  - "tests/test_ingest_intake.py"
  - "tests/test_workers_index.py"
  - "tests/test_mainline_lite.py"
  - "src/kb/workers/hop_index.py"
  - "tests/test_api_jobs_mysql.py"
  - "tests/test_api_documents*.py"
  - "tests/test_ingest_activation.py"
  - "src/kb/services/ingest/progress.py"
---
# ingest · 第 05 片（自动分片，内容逐字搬自 `ingest.md`）

> 母文件 `ingest.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **那半句归因错了，2026-12-14 步 V 把 1213 量到时顺手改掉**：`activation.py` 写的是「反过来排
  会与并发跑动的 **ACL 作业**形成环形等待」，而真库上第一次量到的那对反序写者是 **PARSE 自己**——
  `hop_parse` 的实际次序是「UPDATE `document_version`（拿版本行锁）→ INSERT `ingest_job`
  （经 `fk_ingest_job_document_id_document` 对父 `document` 取隐式锁）」，即**先子后父**；正序者是
  `activation._read_pointer → _read_version_slot`。两者都是生产函数，不需要人为造第二支。读数
  （`tests/test_ingest_hop_race_mysql.py` 第 9 格）：`victim='activation'`、
  `parse_seconds=0.368 / activation_seconds=0.350`——两支都**远小于** 2s 的锁超时上界，所以是
  **死锁检测生效**而非各等满 1205；牺牲者那一支**整事务**回滚（版本列与它排出的下游作业一起消失）。
  两条口径：判据按**错误号 1213** 而不是异常类型（1213 与 1205 同为 `OperationalError`，只看类型会把
  相反结论混成一件事），且断「恰好一发拿 1213」不钉死哪一侧（InnoDB 按 undo 量挑牺牲者，钉固定一侧
  会在内核换策略时红在量具上）。这一格是**复刻不是 handler 本体**（桶里零 IR 对象即证据），
  所以它证的是锁序形状，**不主张线上已经死过**；`hop_parse` 侧那条实际锁序另已回填 `rules/workers.md`。

壳侧（`workers/hop_index.py`）另有两条：先写完激活列**再** `dispatch_acl_change`（激活被拒时一条 job
都不许排；同一事务内的先后不需要并发就能观察），以及派发的 `batch` 复用本跳幂等键
`hop_dedupe_key(INDEX, version_id, job.attempts)`——这是 `hop_dedupe_key` 的**第二个**生产调用方
（第一个是 `hop_chunk._queue_embed`），轮次段同样不许写死第一轮。完整推理在两份 docstring 里。
### 作业进度只有一处窄读（`services/ingest/progress.py`，2026-12-14 步 W）

它是「从 HTTP 读 `ingest_job`」的**唯一**通路，也是 `GET /v1/jobs/{job_id}` 的唯一被调方。四条口径
逐字在模块 docstring 里，端点侧（身份、路径参数上界、`_progress_reads` 的九键）在
`rules/http-entry.md` 的步 W 一节，这里只记服务层侧容易写错的四件：
- **不扩 `ClaimedJob`，另开 `JobProgress`。** `workers/__init__.py` 那句裁决（「两个出口都只给快照，
  不给 `IngestJob` 实体」）不是嫌麻烦，是把实体外流挡在 worker 边界上；从 HTTP 侧反向挤同一个 DTO 等于
  把 `status` / `finished_at` / `last_error` 三列塞进领取快照，而领取侧要的恰恰是**不含**这三列的形状
  （`claim.py` 的 UPDATE 逐字靠「不写回的列就不读」）。两个快照分开，各自随各自的调用方演化。
  `JobProgress` 只装标量与枚举：带实体的返回值在会话关闭后被读属性就是 `DetachedInstanceError`，
  与 `IntakeResult` / `ActivationResult` 同一条理由。
- **`last_error` 不外发，且这不是截断能补救的。** 它的逐字形状是「异常类名: 消息 detail={…}」
  （`workers/runner._failure_text`），里面**折进了对象存储坐标**——桶名与对象键经
  `s3.object_coords` 进 detail，那正是 2026-12-14 `a9523b5` 从错误响应里摘掉的东西。从另一扇门放回去
  等于把那个提交作废。而且这一列**没有 `AppError.code`**，外发它给不出可分支的信息，只给得出内部结构。
  「读不到失败原因」是范围不是遗漏：处置是拿 `job_id` 去 grep `request_id`，要让调用方按原因分支得先给
  `_failure_text` 补码——那是规矩 10 那一族的留痕口径变更。
- **两个 id 的坏法不对称，别顺手统一。** `tenant_id` 坏 → 裸 `ValueError`（我方装配错了，规矩 21 ⇒ 500）；
  `job_id` 坏 → 就地 404 且**不触库**。不触库那一步是必需的：越界整数在 SQLite 绑定参数期抛
  `OverflowError`，从 `cursor.execute` 出来而不在 `AppError` 映射表里 ⇒ 用户侧 500（2026-12-13 实测）。
  真让越界值触库，谓词只是恒不成立，于是把「装配错了」读成「查无此作业」。**`bool` 必须单挡**——它是
  `int` 的子类，`job_id=True` 会让谓词变成 `id == 1`，把「输入是垃圾」读成「租户的第一条作业」。
- **判脏枚举的那一支在严格模式的真库上不可达，仍要留。** 本库默认 `sql_mode` 含 `STRICT_TRANS_TABLES`，
  成员外的枚举值**写不进来**（1265，2026-12-14 真库读数，`tests/test_api_jobs_mysql.py`），而
  `intake` / `settle` 写的都是合法成员。它防的是两类现实：非严格模式的部署，以及**迁移删掉成员后留下的
  历史行**——后者才是主路径，所以它不是白写的防御，但也不是「今天就能走到」的分支，别按可达性删它。
  规矩 11 那句症状描述的方言限定了（SQLite 抛裸 `LookupError`、MySQL 静默折成空串）见上「迁移表」一节
  与 CLAUDE.md 规矩 11，canonical 在那儿。
### 证明范围（2026-12-12，步 I 于 2026-12-13 追加，步 W 于 2026-12-14 追加）

五个模块的用例在 `tests/test_ingest_{states,keys,intake,activation}.py` 与
`tests/test_api_jobs.py`（`progress.py` 没有同名的 `test_ingest_progress.py`——它唯一的一个消费者就是
那枚端点，用例按被测面归到 API 那侧，与被 `acl/grants.py` 的做法一致），壳在
`tests/test_workers_index.py`，端点面在 `tests/test_api_documents*.py`
（信封与对拍规矩见 `rules/http-entry.md`）。激活另有一条 Lite 端到端
（`tests/test_mainline_lite.py::test_activating_a_version_is_what_makes_the_index_citable`，
2026-12-13：真排队 → 真领取 → 真 handler，断「索引字节一行没动」与「引用闸随之打开」）。
