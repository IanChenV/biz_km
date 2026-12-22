---
paths:
  - "tests/test_workers_discard.py"
---
# workers · 第 04 片（自动分片，内容逐字搬自 `workers.md`）

> 母文件 `workers.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- `fail` 看 `attempts >= max_attempts`：未到就退回 pending（清持有者、写 `next_run_after`），
  到了落 `failed`（写 `finished_at`，**保留** `run_after` 那个历史值）。
- `abandon` **不看计数**：落 `rejected` + `finished_at` + `last_error`，不写也不清 `run_after`。
  终态上给一个「下次可跑时间」是假承诺，而旧值作为留痕保留——与 `fail` 落终态那一支同一条取舍，
  不是第三种清理策略。`attempts` 保持真值（判死不篡改「这条被跑过几次」）。
  **`last_error` 的逐字形状是「异常类名: 消息 detail={…}」**（`runner._failure_text`），
  里面**没有 `AppError.code`**（2026-12-13 从真 MySQL 读回的两行就是证据：
  `ParseFailedError: DOCX 打开失败 detail={'type': 'BadZipFile', …}`）。后果要说白：
  **运维按 `parse_failed` / `chunk_nothing_to_index` grep 这一列是搜不到的**，能搜的是类名。
  与上一条「`last_error` 会截文案而码是稳定的」合起来读——码稳定，但它今天不落在这列里。
  这不是判据写错，是一条已知缺口：补它要动 `_failure_text`，属留痕口径变更（规矩 10 的族），
  不在步 L 的 A 族范围里。
- **`discard_pending` 是第四枚，但它不是 worker 通道**（2026-12-14 步 AC 落，服务
  `DELETE /v1/documents/{document_id}`）。三条差别只在落点与两个「不写」，**它连共用的那对闸都不走**：
  无 `job_id`、无持有者判定（没有 `_require_holder` 这一环）、**调用方不是 runner 而是 HTTP**。
  它按 `(tenant_id, document_id, kind ∈ 白名单, status = PENDING)` 批量判死，落 `rejected` +
  `finished_at` + `last_error`，`attempts` 不动（没跑过就是 0），只 flush 不提交。
  四件写错不红的，逐条有用例（`tests/test_workers_discard.py` 29 发）：
  **候选键必须是 `document_id` 而不是 `version_id`**——`ACL_RECOMPUTE` 由 `dispatch_acl_change`
  排点时把 `version_id` 恒置 NULL（权限变更挂在文档上，不在某一个版本上），按版本键扫会
  **静默漏掉它**（谓词不匹配 ⇒ 零行命中，回执仍然回「冻结了 N 条」，N 少一个）；
  于是键的选择与白名单互为前提，两处各有守卫，**别顺手把它们收成「按版本清」**；
  **回读判数而不是信 rowcount**（规矩 12，与上面 `abandon` 同一族——幂等重放两侧都是 0；
  注意那句「MySQL 报改变数、SQLite 报匹配数」的归因已于 2026-12-16 步 C' 撤掉，
  经本仓通路两侧都报匹配数，现由规矩 12 自己带着）；**`last_error` 前缀是 `document_deleted:`，
  刻意不带 worker 那侧的形状**——同一列上两支必须分得开（规矩 10），worker 侧是
  `JobDocumentDeletedError: … detail={…}`，运维据此知道该查排点还是查持有者；
  **候选窄读带 `FOR UPDATE`**，但它的杀者不是行为用例：2026-12-15 变异复验量到摘掉它
  **真库那格照样绿**（紧跟的 UPDATE 自己在同一批行上取 X 锁，事务内不可区分），
  所以这一句只能由 AST 闸 `test_the_candidate_read_is_locked_in_the_source` 钉。
  **别拿「真库第 4 格绿」读成「那句锁有行为证据」**——它与 `removal.py` 的锁序归因同批收窄。
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/workers.md`「两遍谓词的分工有量了（2026-12-15 步 AD 的变异表）」一节（2026-12-20 外迁）。
  所以 docstring 那句「第二遍是安全网」是**真的弱**——它今天只由形状作证，「候选读与 UPDATE 之间
  被别处领走」这一支在两档都没量到（同上一段 AC-M1 那族）。别把两遍读成互为备份的等价闸门。
  （两遍各自落在哪几枚变异上，逐发数在 `docs/progress/rules-readings/workers.md`「两遍谓词的分工有量了」一节）
