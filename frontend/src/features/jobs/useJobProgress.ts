// 作业进度轮询。消费 `GET /v1/jobs/{job_id}`（契约见 `docs/api.md`「读取作业进度」一节）。
//
// 四条形状决定这里的写法：
// 1. **终态就停**。`TERMINAL_JOB_STATUSES` 四员之后的行不再变化，继续打只是把读端打成 DDoS。
// 2. **404 也停**。四种读不到的下场逐字同句「作业不存在」（不可枚举性裁决），所以拿一次 404
//    就知道「再等多久也不会有」，重试没有对象。
// 3. **上限到了不判失败**。轮询停止 ≠ 作业结束：本端点外发 `attempts / max_attempts`，
//    但界面拿不到 `last_error`（十格是窄读的取舍）。所以到上限时话术是「本轮没等到」，
//    不是「作业失败」——后者是从没有的读数里造出来的结论。
// 4. **不用 `setInterval`**。一次请求慢于间隔时 interval 会叠出发射，读端被打成并发风暴；
//    递归 `setTimeout` 保证「上一发落地才排下一发」。

import { onScopeDispose, ref } from 'vue';
import { getJobProgress, isTerminalJob, type JobProgress } from '../../api/jobs';
import { isApiError } from '../../api/envelope';

/** 两秒一档：本机 worker 的心跳与退避刻度是秒级，更快只是把读数变成噪声。 */
export const JOB_POLL_INTERVAL_MS = 2000;

/** 最多问 60 次（约两分钟）。到点停手并把「没等到」写在界面上，不无限期挂着一个转圈。 */
export const JOB_POLL_MAX_ROUNDS = 60;

export interface JobPollStopReason {
  /** 停下来的原因，供界面如实说明（不是内部状态码）。 */
  kind: 'terminal' | 'not_found' | 'rounds_exhausted' | 'failed' | 'idle';
  message: string;
}

export function useJobProgress() {
  const job = ref<JobProgress | null>(null);
  const polling = ref(false);
  const error = ref<string | null>(null);
  const stopReason = ref<JobPollStopReason>({ kind: 'idle', message: '' });
  const rounds = ref(0);

  let timer: ReturnType<typeof setTimeout> | null = null;
  /** 递增的轮次标记：停止后仍在途的那一发回来看见标记不一致就丢弃，不再排下一发。 */
  let epoch = 0;

  function clearTimer(): void {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  }

  function stop(kind: JobPollStopReason['kind'], message: string): void {
    clearTimer();
    polling.value = false;
    stopReason.value = { kind, message };
  }

  async function tick(currentEpoch: number, jobId: number): Promise<void> {
    if (currentEpoch !== epoch) {
      return;
    }
    try {
      const latest = await getJobProgress(jobId);
      if (currentEpoch !== epoch) {
        return;
      }
      // 不可变：整格换成新的读数对象，不改上一份。
      job.value = latest;
      error.value = null;
      if (isTerminalJob(latest.status)) {
        stop('terminal', `作业已进入终态「${latest.status}」，停止轮询。`);
        return;
      }
      if (rounds.value >= JOB_POLL_MAX_ROUNDS) {
        stop(
          'rounds_exhausted',
          `已问 ${rounds.value} 次仍不是终态，本轮不再等待。停止轮询不等于作业结束——` +
            '要接着看请重新发起一次。',
        );
        return;
      }
      rounds.value += 1;
      polling.value = true;
      timer = setTimeout(() => void tick(currentEpoch, jobId), JOB_POLL_INTERVAL_MS);
    } catch (cause) {
      if (currentEpoch !== epoch) {
        return;
      }
      if (isApiError(cause) && cause.status === 404) {
        // 四种读不到的下场同句，这里只判 status：码名会随话术调整而漂移，HTTP 档不会。
        stop('not_found', '这一枚作业读不到（服务端对「不存在」与「看不见」回同一句话）。');
        return;
      }
      const message = isApiError(cause)
        ? cause.message
        : cause instanceof Error
          ? cause.message
          : String(cause);
      error.value = message;
      // 非 404 的失败（连接层、5xx）不静默重试到上限：把「这一发没读到」如实写在界面上，
      // 由人决定是重发还是去查栈——运维故障与作业状态是两件事。
      stop('failed', `轮询失败：${message}`);
    }
  }

  /** 开始盯一枚作业。换 id 等于换一个观察对象，先清场再重头问。 */
  function start(jobId: number | null): void {
    epoch += 1;
    clearTimer();
    job.value = null;
    error.value = null;
    rounds.value = 0;
    if (jobId === null) {
      stop('idle', '');
      return;
    }
    polling.value = true;
    void tick(epoch, jobId);
  }

  function manualStop(): void {
    stop('idle', '已手动停止轮询。');
  }

  // 组件卸载时把定时器收掉，否则它会带着一个已死的 ref 继续打读端。
  onScopeDispose(() => {
    epoch += 1;
    clearTimer();
  });

  return { job, polling, error, rounds, stopReason, start, stop: manualStop };
}
