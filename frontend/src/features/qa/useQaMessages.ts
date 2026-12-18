// 一场历史会话的消息读取编排（**升序 `after_ordinal` 游标**）。
// 消费的端点：`GET /v1/qa-sessions/{session_id}/messages`
// （契约见 `docs/api.md` 同名小节，模块口径在 `rules/http-entry.md`「问答历史读端一族」）。
//
// 三件让它不与 `useQaHistory` / `useDocList` / `useKbList` 合并的事实：
// 1. **序标键不是主键**。游标是会话内全序的 `ordinal`，`message_id` 只是行身份；把两者混为一谈
//    会让「带 `after_id` 的请求」被后端忽略（多余的查询参数不报错），症状是第二页永远读回第一页。
// 2. **`ordinal` 从 0 起，下界 `ge=0`**。所以续翻原样带回 `next_after_ordinal`，
//    不许客户端加一、也不许把 0 归一成「没传」——那是吃掉一个合法游标位。
// 3. **第一页是这场对话的开头，不是最近几条**。「跳到最新」要反向游标，后端未做（在册欠账），
//    所以这里只有往后读，且页面要说明「下面可能还有」。
//
// 失败分派多一档：`404 not_found` 说的是「这场对话读不到」（不存在 / 跨租户 / 别人的 /
// `owner_id` 被级联抹平，后端刻意不分档），与 `200 + messages: []` 的「这场对话没有消息」
// 是两件事——把前者渲染成后者，用户会以为自己的对话被清了。

import { computed, ref } from 'vue';
import { isApiError } from '../../api/envelope';
import { readQaMessages, type QaMessageRow } from '../../api/qaSessions';

export interface QaMessagesReadError {
  message: string;
  code: string;
  requestId: string | null;
}

export function useQaMessages() {
  const rows = ref<QaMessageRow[]>([]);
  const loading = ref(false);
  const error = ref<QaMessagesReadError | null>(null);
  const loaded = ref(false);
  const notFound = ref(false);
  /**
   * 地址栏里那一段不是一个成立的会话编号（`/qa-history/abc`），因此**压根没发请求**。
   *
   * 它不并进 `notFound`，也不自造一枚错误码填进 `error.code`：前者会把「地址不成立」说成
   * 「服务端回 404」（用户会去查自己的会话是不是被清了），后者会让界面显示一枚
   * 后端永远不会发的码——那一族的真值源是 `docs/api.md`，界面无权扩列。
   */
  const badRouteId = ref(false);
  const hasMore = ref(false);
  const cursor = ref<number | null>(null);
  /**
   * 本窗口是用哪一场会话读出来的。
   *
   * 由编排记住而不是让调用方每次传（与 `useDocList` 的 `activeKbId` 同一理由）：
   * 续翻时漏带坐标，服务端会拿 `undefined` 当「不带上界」重放第一页，
   * 症状是消息列表里出现重复行而请求方看不见任何异常。
   */
  const activeSessionId = ref<number | null>(null);

  const count = computed(() => rows.value.length);

  function describeFailure(cause: unknown): QaMessagesReadError {
    if (isApiError(cause)) {
      return { message: cause.message, code: cause.code, requestId: cause.requestId };
    }
    return {
      message: cause instanceof Error ? cause.message : String(cause),
      code: 'internal_error',
      requestId: null,
    };
  }

  /** 换一场会话就把手里的读数全部丢掉：留着会短暂显示上一场的消息。 */
  function reset(): void {
    rows.value = [];
    error.value = null;
    loaded.value = false;
    notFound.value = false;
    badRouteId.value = false;
    hasMore.value = false;
    cursor.value = null;
  }

  /** 从这场对话的第一条读起（`after_ordinal` 省略 = 不带上界之外的起点）。 */
  async function load(sessionId: number | null): Promise<void> {
    reset();
    activeSessionId.value = sessionId;
    if (sessionId === null) {
      badRouteId.value = true;
      return;
    }
    loading.value = true;
    try {
      const page = await readQaMessages({ sessionId, afterOrdinal: null });
      rows.value = [...page.rows];
      hasMore.value = page.hasMore;
      cursor.value = page.nextAfterOrdinal;
      loaded.value = true;
    } catch (cause) {
      error.value = describeFailure(cause);
      notFound.value = error.value.code === 'not_found';
    } finally {
      loading.value = false;
    }
  }

  /** 往后（更新的回合）接一页。游标可能是 `0`，所以判 null 而不是判假值。 */
  async function loadMore(): Promise<void> {
    const id = activeSessionId.value;
    if (id === null || loading.value || !hasMore.value || cursor.value === null) {
      return;
    }
    loading.value = true;
    try {
      const page = await readQaMessages({ sessionId: id, afterOrdinal: cursor.value });
      rows.value = [...rows.value, ...page.rows];
      hasMore.value = page.hasMore;
      cursor.value = page.nextAfterOrdinal;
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
    notFound,
    badRouteId,
    activeSessionId,
    hasMore,
    load,
    loadMore,
  };
}
