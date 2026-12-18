// 作业 / 版本状态的「颜色档」唯一产地。与 `shared/labels.ts` 并排存在而不是并成一枚，
// 因为它们的失败形状不同：译名表判错只是「显示成原样值」，配色判错是**把死行画成活的**——
// 一次 `rejected` 渲染成绿色，管理员就会等它变成 ready，而本仓这条链上没有任何机制会替他说破。
//
// 承重的不是那张映射表，是「认不出的值不折成任何已知档」那一条。真 MySQL 的 `mysql.ENUM`
// 会把成员外的值静默折成空串（全局硬规矩 11），所以：
// - 空串 → neutral，并且**原样值仍要出现在界面上**（`a-tag` 的插槽里放 `orDash` 后的值）；
// - `unknown` 这一档存在的意义就是「别把它当成 pending」：pending 会被轮询、会被读成「还在跑」，
//   而一行脏状态既不该被等也不该被当成失败。
//
// 色值本身只住在 `shared/theme.ts` 的 `semanticColors`，本模块只做「档位 → 语义色名」的映射。

import { semanticColors } from '../../shared/theme';

/** antd `a-tag` 的 `color` 接受预设名，也接受任意色值串；这里一律给语义色，不给预设名。 */
export type JobTone = keyof typeof semanticColors;

/**
 * 状态串的真值只允许来自 `JobStatus` 与 `VersionStatus` 两族，判据在
 * `tests/test_frontend_values_contract.py`。本模块曾写着五枚**后端从不发射**的名字
 * （`queued` / `waiting` / `chunking` / `embedding` / `discarded`，2026-12-18 现量：
 * 全仓 `src/kb` 与 `docs/api.md` 里零字面量命中）。它们的坏形状不是崩溃而是**永不命中**：
 * 读的人以为覆盖了，于是把「界面上没有出现这一档」当成后端的说法而不是自己的死分支。
 * 真要加一档，先去 `db/models/enums.py` 加成员——闸会跟着要求译名表与配色表同时表态。
 */
/** 「排队中 / 执行中」：作业侧的两档。 */
const RUNNING_STATUSES: ReadonlySet<string> = new Set<string>(['pending', 'running']);

/** 「做完了，可用」那一档：作业是 `succeeded`，版本是 `ready`。 */
const DONE_STATUSES: ReadonlySet<string> = new Set<string>(['succeeded', 'ready']);

/** 「做完了，不可用」那一档。`rejected` 与 `canceled` 都是终态，只是成因不同。 */
const DEAD_STATUSES: ReadonlySet<string> = new Set<string>(['failed', 'rejected', 'canceled']);

/** 版本侧的「还没算完」那一族，与作业侧 pending 同档（轮询要等它们）。 */
const IN_PROGRESS_STATUSES: ReadonlySet<string> = new Set<string>(['parsing', 'indexing']);

/**
 * 状态串 → 语义色名。
 *
 * 入参类型写成最宽的那一档：它可能来自详情的 `status: string | null`，也可能来自列表里
 * 一个我们压根没 SELECT 的列。null / undefined / 空串 / 名单外的值全部落 `neutral`，
 * 由调用方把**原样值**显示出来。
 */
export function jobToneOf(status: string | null | undefined): JobTone {
  if (typeof status !== 'string' || status === '') {
    return 'neutral';
  }
  if (DONE_STATUSES.has(status)) {
    return 'ready';
  }
  if (DEAD_STATUSES.has(status)) {
    return 'failed';
  }
  if (RUNNING_STATUSES.has(status) || IN_PROGRESS_STATUSES.has(status)) {
    return 'pending';
  }
  return 'neutral';
}

/**
 * 这一档是否已经不会变了。
 *
 * 与 `api/jobs.ts:isTerminalJob` 不同源是故意的：那边判的是「轮询该不该停」，只看作业那四员；
 * 这边判的是「界面上该不该挂一个转圈」，还要把版本侧的终态算进来。合并的代价是
 * 轮询会对着版本行永远问下去。
 */
export function isSettledStatus(status: string | null | undefined): boolean {
  const tone = jobToneOf(status);
  return tone === 'ready' || tone === 'failed';
}

/** 语义色名 → 十六进制。组件里出现字面色值就是漂移的开始（`shared/theme.ts` 的原话）。 */
export function toneColor(tone: JobTone): string {
  return semanticColors[tone];
}
