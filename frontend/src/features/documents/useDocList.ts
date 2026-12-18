// 文档列表的读取编排（**降序 `before_id` 游标**）。消费的端点：`GET /v1/documents`。
//
// 不与 `features/kb/useKbList.ts` 共用实现——两族游标方向逐字相反（那边 `after_id` / ASC，
// 这边 `before_id` / DESC），合成一枚就会有人顺手把参数名统一掉，而方向一丢不报错：
// 列表照样出、照样能翻，只是「再读一页」端回来的是更早的那批。完整理由在 `useKbList.ts` 头注。
//
// 三条口径直接来自契约（`docs/api.md`「GET /v1/documents」小节）：
// 1. **没有总数**：`meta` 只有 `has_more` 与 `next_before_id` 两键，界面不许说「共 N 条」。
// 2. **空页 ⇒ `next_before_id` 为 null，末页仍给数**：所以「还能不能再读」只能读 `has_more`，
//    拿游标是否为 null 当判据会把末页误判成读满了（这一格在实现里是真会写错的）。
// 3. **列表行没有 `status`**：那三枚枚举列根本不 SELECT。所以这里不提供「补状态」的口子，
//    页面也不许逐行拉详情——列表侧没有 N+1 闸，一次建库能打出几百发详情请求。
//
// 翻页失败**不清已读出的行**：降序列表已经读出的那批是真实读数，失败只说明「后面没读到」。
// 重读（`reload`）失败才清空——那时手里的东西可能全是上一轮的陈旧读数。

import { computed, ref } from 'vue';
import { listDocuments, type DocumentRow } from '../../api/documents';
import { isApiError } from '../../api/envelope';

/** 每页大小取后端默认档 20（上界 100）。不自己挑一个：这一页没有裁过「一屏要扫完几条」。 */
export const DOC_PAGE_SIZE = 20;

export interface DocListReadError {
  message: string;
  code: string;
  requestId: string | null;
}

export function useDocList() {
  const rows = ref<DocumentRow[]>([]);
  const loading = ref(false);
  const error = ref<DocListReadError | null>(null);
  const loaded = ref(false);
  const hasMore = ref(false);
  const cursor = ref<number | null>(null);
  /**
   * 本窗口是用哪个 `kb_id` 读出来的。
   *
   * 必须由编排记住而不是让调用方每次传：翻页时漏带过滤，服务端会从「这个库的文档」换成
   * 「全租户的文档」，症状是列表里混进别库的行而**过滤器下拉仍显示着原来那个库**。
   */
  const activeKbId = ref<number | null>(null);

  const count = computed(() => rows.value.length);

  function describeFailure(cause: unknown): DocListReadError {
    if (isApiError(cause)) {
      return { message: cause.message, code: cause.code, requestId: cause.requestId };
    }
    return {
      message: cause instanceof Error ? cause.message : String(cause),
      code: 'internal_error',
      requestId: null,
    };
  }

  /** 从最新一批重读。`kbId` 为 null 读全租户（后端默认，不是「查无」）。 */
  async function reload(kbId: number | null = null): Promise<void> {
    loading.value = true;
    error.value = null;
    activeKbId.value = kbId;
    try {
      const page = await listDocuments({ kbId, pageSize: DOC_PAGE_SIZE, beforeId: null });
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
   * 往「更早」接一页。两个前置缺一不可：
   * - `hasMore` 为假就别发（后端对省略游标会重放第一页，那是重复行的来源）；
   * - 游标为 null 也别发——空页给出的游标是 null，此时发出去等于不带过滤条件重读第一批。
   */
  async function loadMore(): Promise<void> {
    if (loading.value || !hasMore.value || cursor.value === null) {
      return;
    }
    loading.value = true;
    try {
      const page = await listDocuments({
        kbId: activeKbId.value,
        pageSize: DOC_PAGE_SIZE,
        beforeId: cursor.value,
      });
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

  /** 软删成功后把那一行摘掉（整表新数组，不 splice）。 */
  function dropRow(documentId: number): void {
    rows.value = rows.value.filter((row) => row.document_id !== documentId);
  }

  /**
   * 本窗口是用哪个 `kb_id` 读出来的（只读视图）。
   *
   * 不给调用方写它的口子：改过滤条件必须走 `reload`，否则「界面上选着库 A、列表里读着库 B」
   * 这一格就在自己手里了。
   */
  const filterKbId = computed(() => activeKbId.value);

  return {
    rows,
    count,
    loading,
    loaded,
    error,
    hasMore,
    filterKbId,
    reload,
    loadMore,
    dropRow,
  };
}
