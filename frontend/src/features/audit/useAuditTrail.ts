// 一次请求的审计轨迹编排（**升序 `after_id` 游标**）。
// 消费的端点：`GET /v1/audit/requests/{request_id}`
// （契约见 `docs/api.md` 同名小节，模块口径在 `rules/http-entry.md`「审计账的 HTTP 读端」一节）。
//
// 与 `useQaMessages` 形状像但**两档判定不同**，逐条说明免得下一位「顺手对齐」：
//
// 1. **本面没有 `notFound` 那一档**。问答明细会回 404（会话读不到），审计轨迹**不会**——
//    空数组是 200，而三种成因（这次走的是固定管线、`request_id` 落成了 NULL、客户端编的 id）
//    在库里不可区分。所以这里只有「读到零行」，界面只能说「这一次没有可出示的审计行」，
//    **不得暗示那个 id 无效**。
// 2. **没有「地址不成立」那一档，只有「压根没给坐标」那一档**。坐标是串不是整数，
//    它的合法性只有「至少一个非空白字符」与长度上界，而**上界不许在界面抄第二份**
//    （`rules/web.md` 控件边界那一格——抄了就会随迁移漂，漂了以后是「本地拦下、服务端放行」）。
//    于是一枚过长或非法的串照实发出去、拿回真 422：多花一发请求，换的是
//    「拒绝的理由由服务端说」而不是界面自造一码。只有 `missingCoordinate` 留在本地判，
//    因为那一格连 URL 都不成立，发出去只是拿 404 路由兜底说一句与本请求无关的话。
// 3. **升序且第一页是最早那一行**，与列表页方向刻意相反。要「从最后一步往前看」得反向游标，
//    后端未做（在册），所以这里只有往后读。
//
// 翻页失败不清已读出的行；`load` 失败才清（与 `useAuditLog` 同判据）。

import { computed, ref } from 'vue';
import { isApiError } from '../../api/envelope';
import { readAuditTrail, type AuditRow } from '../../api/audit';
import { claimsToolTrace } from './toolTrace';

export interface AuditTrailReadError {
  message: string;
  code: string;
  requestId: string | null;
}

export function useAuditTrail() {
  const rows = ref<AuditRow[]>([]);
  const loading = ref(false);
  const error = ref<AuditTrailReadError | null>(null);
  const loaded = ref(false);
  const hasMore = ref(false);
  const cursor = ref<number | null>(null);
  /** 本窗口是用哪一枚关联串读出来的（续翻要带同一个坐标）。 */
  const activeRequestId = ref<string | null>(null);
  /**
   * 压根没拿到坐标，因此**没发请求**。
   *
   * 它不并进 `error`：往 `error.code` 里塞一码会让界面显示一枚**后端永远不会发**的码，
   * 而那一族的真值源是 `docs/api.md`，界面无权扩列（与 `useQaMessages` 的 `badRouteId` 同一判断，
   * 只是这里不吃整数所以不需要「地址不成立」那一层，只需要「地址是空的」这一层）。
   */
  const missingCoordinate = ref(false);

  const count = computed(() => rows.value.length);
  /**
   * 已读出的行里**有几条声称自己是工具账**。
   *
   * 这一格是「一次问答里连了几次工具」今天唯一的读数来源，所以它由编排算而不是让页面数：
   * 页面将来若加「只看工具账」的开关，判定也得回到这里，免得两处数出两个数。
   * 注意它只判 `action`（身份），不判 `detail` 读不读得出——后者是 `toolTrace.ts` 的另一档。
   */
  const toolSteps = computed(() => rows.value.filter(claimsToolTrace).length);

  function describeFailure(cause: unknown): AuditTrailReadError {
    if (isApiError(cause)) {
      return { message: cause.message, code: cause.code, requestId: cause.requestId };
    }
    return {
      message: cause instanceof Error ? cause.message : String(cause),
      code: 'internal_error',
      requestId: null,
    };
  }

  function reset(): void {
    rows.value = [];
    error.value = null;
    loaded.value = false;
    hasMore.value = false;
    cursor.value = null;
    missingCoordinate.value = false;
  }

  /** 从这次请求的**第一行**读起（`after_id` 省略 = 不带下界）。 */
  async function load(requestId: string | null): Promise<void> {
    reset();
    activeRequestId.value = requestId;
    if (requestId === null) {
      // 不发请求、不造码：这条通路压根没到服务端。
      missingCoordinate.value = true;
      return;
    }
    loading.value = true;
    try {
      const page = await readAuditTrail({ requestId, afterId: null });
      rows.value = [...page.rows];
      hasMore.value = page.hasMore;
      cursor.value = page.nextAfterId;
      loaded.value = true;
    } catch (cause) {
      error.value = describeFailure(cause);
    } finally {
      loading.value = false;
    }
  }

  /** 往「更晚」接一页。游标可能落在任何正整数，所以判 null 而不是判假值。 */
  async function loadMore(): Promise<void> {
    const id = activeRequestId.value;
    if (id === null || loading.value || !hasMore.value || cursor.value === null) {
      return;
    }
    loading.value = true;
    try {
      const page = await readAuditTrail({ requestId: id, afterId: cursor.value });
      rows.value = [...rows.value, ...page.rows];
      hasMore.value = page.hasMore;
      cursor.value = page.nextAfterId;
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
    toolSteps,
    loading,
    loaded,
    error,
    hasMore,
    missingCoordinate,
    activeRequestId,
    load,
    loadMore,
  };
}
