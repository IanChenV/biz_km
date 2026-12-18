// 历史会话列表的读取编排（**降序 `before_id` 游标**）。
// 消费的端点：`GET /v1/qa-sessions`（契约见 `docs/api.md`「GET /v1/qa-sessions」，
// 模块口径在 `rules/http-entry.md`「问答历史读端一族」）。
//
// 与本目录 `useQaMessages.ts` **不共用实现**，与 `useDocList` / `useKbList` 也不共用：
// 三族游标是三种坐标（`before_id` 主键降序、`after_id` 主键升序、`after_ordinal` 会话内序号升序），
// 合成一枚就会有人顺手把参数名统一掉，而方向与「排标键是什么」一丢都不报错。完整理由在
// `features/kb/useKbList.ts` 头注。
//
// 三条读数口径直接来自契约：
// 1. **没有 `total`，行里也没有 `message_count`**。后端不做第二遍聚合，`has_more` 由多取一行判出，
//    所以界面不许说「共 N 场会话」，也不许说「这一场有 N 条」——后者点进详情才知道。
// 2. **停不停只判 `has_more`**。空页 ⇒ 游标 null、非空页 ⇒ 本页末项、**末页也给数**，
//    所以拿游标当停止条件会让恰好整页的末页多发一发空请求（不崩，但白跑一趟）。
// 3. **归属不写在查询串里**。这一族只有「读自己的」，没有 `owner_id` 参数可以拼
//    （后端交付的就是行级 `tenant_id + owner_id` 谓词，`super_admin` 也拿不到别人的）。
//    所以「怎么看不到同事的会话」不是界面 bug，是裁定；页面上要把这句话提前说出来。
//
// 翻页失败**不清已读出的行**（与 `useDocList` 同判据）：已读出的那批是真实读数，
// 失败只说明「更早的没读到」。`reload` 失败才清空——那时手里的东西可能全是陈旧读数。

import { computed, ref } from 'vue';
import { listQaSessions, type QaSessionRow } from '../../api/qaSessions';
import { isApiError } from '../../api/envelope';

export interface QaHistoryReadError {
  message: string;
  code: string;
  requestId: string | null;
}

export function useQaHistory() {
  const rows = ref<QaSessionRow[]>([]);
  const loading = ref(false);
  const error = ref<QaHistoryReadError | null>(null);
  /** 是否成功读完过一页。「一场历史都没有」与「还没读出来」的差别全在这一格。 */
  const loaded = ref(false);
  const hasMore = ref(false);
  const cursor = ref<number | null>(null);

  const count = computed(() => rows.value.length);

  function describeFailure(cause: unknown): QaHistoryReadError {
    if (isApiError(cause)) {
      return { message: cause.message, code: cause.code, requestId: cause.requestId };
    }
    // 非 ApiError 抛过来是 bug 而不是业务失败，话术要与之同向（全局硬规矩 21）。
    return {
      message: cause instanceof Error ? cause.message : String(cause),
      code: 'internal_error',
      requestId: null,
    };
  }

  /** 从最新一场重读。页大小不自己挑：吃 `api/qaSessions.ts` 那个与后端默认同数的常量。 */
  async function reload(): Promise<void> {
    loading.value = true;
    error.value = null;
    try {
      const page = await listQaSessions({ beforeId: null });
      rows.value = [...page.rows];
      hasMore.value = page.hasMore;
      cursor.value = page.nextBeforeId;
      loaded.value = true;
    } catch (cause) {
      error.value = describeFailure(cause);
      rows.value = [];
      hasMore.value = false;
      cursor.value = null;
      loaded.value = false;
    } finally {
      loading.value = false;
    }
  }

  /**
   * 往「更早」接一页。前置与 `useDocList` 逐字相同：`hasMore` 为假不发（省略游标会重放第一页），
   * 游标为 null 也不发（那是「上一读压根没给出坐标」）。
   */
  async function loadMore(): Promise<void> {
    if (loading.value || !hasMore.value || cursor.value === null) {
      return;
    }
    loading.value = true;
    try {
      const page = await listQaSessions({ beforeId: cursor.value });
      rows.value = [...rows.value, ...page.rows];
      hasMore.value = page.hasMore;
      cursor.value = page.nextBeforeId;
      error.value = null;
    } catch (cause) {
      error.value = describeFailure(cause);
    } finally {
      loading.value = false;
    }
  }

  return { rows, count, loading, loaded, error, hasMore, reload, loadMore };
}
