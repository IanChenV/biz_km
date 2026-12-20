// 审计账列表的读取编排（**降序 `before_id` 游标 + 三个筛选项**）。
// 消费的端点：`GET /v1/audit`（契约见 `docs/api.md` 同名小节，模块口径在
// `rules/http-entry.md`「审计账的 HTTP 读端」一节）。
//
// 与 `useQaHistory` 不共用实现，理由不止「游标族不同」这一条：这一族**带筛选**，
// 而筛选与游标必须同批——问答历史只有游标，漏带坐标的代价是重放第一页，
// 这里漏带筛选的代价是**第二页换了条件**（用户看到的是两份不相交的账拼成一张表，
// 而它看起来完全正常）。所以筛选项由编排记住（`applied`），而不是让页面每次传。
//
// 三条来自契约的读数口径：
// 1. **没有 `total`**（全仓零 `total` 发射点），所以只写「已读出 N 行」，不写「共 N 条」。
// 2. **排序键是 `audit_id` 而不是 `created_at`**：后者只有秒精度。文案因此**不许写「按时间倒序」**，
//    并发写下 id 序是「拿到自增值的次序」而非提交次序。
// 3. **空页有两读**：没筛中 与 这个租户还没有账。前者要连着「筛选项是原样进谓词的」那句一起说，
//    因为后端**没有动作注册表**——一个从没出现过的动作名照样回 200 空页。
//
// 翻页失败**不清已读出的行**（与 `useQaHistory` / `useDocList` 同判据）：已读出的那批是真读数，
// 失败只说明「更早的没读到」。`reload` 失败才清空。

import { computed, ref } from 'vue';
import { isApiError } from '../../api/envelope';
import { listAuditLog, type AuditRow } from '../../api/audit';

export interface AuditReadError {
  message: string;
  code: string;
  requestId: string | null;
}

/** 生效中的筛选条件。三格全可省，`null` 说的是「不按这一格筛」。 */
export interface AuditFilters {
  action: string | null;
  targetType: string | null;
  actorId: number | null;
}

export const EMPTY_AUDIT_FILTERS: AuditFilters = {
  action: null,
  targetType: null,
  actorId: null,
};

export function useAuditLog() {
  const rows = ref<AuditRow[]>([]);
  const loading = ref(false);
  const error = ref<AuditReadError | null>(null);
  /** 「成功读出过一页」。「一行都没有」与「还没读出来」的差别全在这一格。 */
  const loaded = ref(false);
  const hasMore = ref(false);
  const cursor = ref<number | null>(null);
  /** 当前这一批行是用哪组条件读出来的（见文件头：筛选与游标同批）。 */
  const applied = ref<AuditFilters>({ ...EMPTY_AUDIT_FILTERS });

  const count = computed(() => rows.value.length);
  /** 生效中有没有任何一格筛选。空表文案与「再读一次」的措辞都吃这一格。 */
  const filtering = computed(
    () =>
      applied.value.action !== null ||
      applied.value.targetType !== null ||
      applied.value.actorId !== null,
  );

  function describeFailure(cause: unknown): AuditReadError {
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

  /** 从最新一行重读。页大小不自己挑：吃 `api/audit.ts` 那个与后端默认同数的常量。 */
  async function reload(filters?: AuditFilters): Promise<void> {
    if (filters !== undefined) {
      applied.value = { ...filters };
    }
    loading.value = true;
    error.value = null;
    try {
      const page = await listAuditLog({ ...applied.value, beforeId: null });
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
   * 往「更早」接一页，**带同一组筛选**。前置与 `useQaHistory` 逐字相同：
   * `hasMore` 为假不发（省略游标会重放第一页），游标为 null 也不发（上一读压根没给坐标）。
   */
  async function loadMore(): Promise<void> {
    if (loading.value || !hasMore.value || cursor.value === null) {
      return;
    }
    loading.value = true;
    try {
      const page = await listAuditLog({ ...applied.value, beforeId: cursor.value });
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

  return {
    rows,
    count,
    loading,
    loaded,
    error,
    hasMore,
    applied,
    filtering,
    reload,
    loadMore,
  };
}
