// 「操作者编号 → 名字」那一读的名册编排（**升序 `after_id` 游标**，与名册两枚读端同向）。
// 消费的端点：`GET /v1/users`（契约见 `docs/api.md`「GET /v1/users」）。
//
// 为什么不复用 `features/documents/useAclSubjects.ts`：那一枚服务的是授权页，
// 它**同时读人和部门**，并把两族各自的失败位摊给主体下拉与 `aclSubject.ts` 的五档判定。
// 审计这一族只要人，不需要部门——复用就会让审计页挂上一条它从不消费、却会亮红字的部门读通路
// （两族读端各有成败，硬合成一个可选字段笛卡尔积，少一格是静默的：同一句话在 `kbName.ts` 头注里
// 是为了拒绝「与名册换算合并」而写的，这里反过来用：也不与授权页合并）。
//
// 三条口径：
// 1. **读端不设角色闸**，所以 `auditor` 拿得到名单（这是富化成立的前提，见 `actorName.ts` 头注）。
// 2. **只有第一页是常态**：`ROSTER_DROPDOWN_PAGE_SIZE` 是既有常量，**不在这里抄第二个数**。
//    名单没读满时那一列写「不在已读出的名单里」而不是「此人不存在」——所以 `hasMore` 要交出去，
//    页面得能再读一页。
// 3. **这一读失败不承担账那一读的话**：两读并发，审计表读成功而名单读失败时，
//    下面那张表仍然全是真读数，只是名字换不出来（与 `QaHistoryPage` 的知识库名单同一形状）。

import { computed, ref } from 'vue';
import { isApiError } from '../../api/envelope';
import { listUsers, ROSTER_DROPDOWN_PAGE_SIZE, type UserRow } from '../../api/roster';

export interface ActorRosterReadError {
  message: string;
  code: string;
  requestId: string | null;
}

export function useActorRoster() {
  const rows = ref<UserRow[]>([]);
  const loading = ref(false);
  const error = ref<ActorRosterReadError | null>(null);
  const loaded = ref(false);
  const hasMore = ref(false);
  const cursor = ref<number | null>(null);

  const count = computed(() => rows.value.length);

  function describeFailure(cause: unknown): ActorRosterReadError {
    if (isApiError(cause)) {
      return { message: cause.message, code: cause.code, requestId: cause.requestId };
    }
    return {
      message: cause instanceof Error ? cause.message : String(cause),
      code: 'internal_error',
      requestId: null,
    };
  }

  async function reload(): Promise<void> {
    loading.value = true;
    error.value = null;
    try {
      const page = await listUsers({
        pageSize: ROSTER_DROPDOWN_PAGE_SIZE,
        afterId: null,
      });
      rows.value = [...page.rows];
      hasMore.value = page.hasMore;
      cursor.value = page.nextAfterId;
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

  /** 把名单再读宽一页。审计行里出现名单外的人时，这是唯一能让名字换出来的动作。 */
  async function loadMore(): Promise<void> {
    if (loading.value || !hasMore.value || cursor.value === null) {
      return;
    }
    loading.value = true;
    try {
      const page = await listUsers({
        pageSize: ROSTER_DROPDOWN_PAGE_SIZE,
        afterId: cursor.value,
      });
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

  return { rows, count, loading, loaded, error, hasMore, reload, loadMore };
}
