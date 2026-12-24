// 作业进度读端。契约记录在 `docs/api.md` 的「读取作业进度」小节。
//
// 十格是**窄读的取舍**，不是完整实体：`last_error` 一类一律不外发。所以界面能答
// 「走到哪一步 / 还剩几次机会 / 什么时候排」，答不了「为什么判死」——那句话在本端点上
// 问到 `status="rejected"` 为止。别在界面上摆一个空的失败原因列去暗示我们有它。

import { requestJson } from './client';

export interface JobProgress {
  job_id: number;
  kind: string;
  status: string;
  attempts: number;
  max_attempts: number;
  /** 退避到的可读时刻；null 表示现在就能跑。 */
  run_after: string | null;
  finished_at: string | null;
  document_id: number | null;
  version_id: number | null;
  /**
   * 排出这一条作业的请求 id，与响应头 `x-request-id` 同源；`null` 是合法值而不是缺列。
   *
   * **界面今天不渲染它**——「从作业跳到那一发的审计轨迹」是另一格的射程（要同时决定
   * 路由形状与「没有审计读权时那一格显示什么」）。类型里带着它是为了让契约只有一份真值。
   */
  request_id: string | null;
}

/** 读不到的四种下场同句 404「作业不存在」（不可枚举性），调用方不必再分档。 */
export async function getJobProgress(jobId: number): Promise<JobProgress> {
  return requestJson<JobProgress>('GET', `/v1/jobs/${jobId}`);
}

/** 终态不再变化，轮询要停在这里，否则会一直打。 */
export const TERMINAL_JOB_STATUSES: ReadonlySet<string> = new Set<string>([
  'succeeded',
  'failed',
  'canceled',
  'rejected',
]);

export function isTerminalJob(status: string | null | undefined): boolean {
  return typeof status === 'string' && TERMINAL_JOB_STATUSES.has(status);
}
