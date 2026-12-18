// 知识库列表的读取编排（**升序 `after_id` 游标**）。
//
// 为什么不与文档列表共用一个封装（那是本仓刻意留双的一处）：两族的游标**方向逐字相反**——
// 知识库是 `after_id` / `id ASC`，文档是 `before_id` / `id DESC`。合成一个「翻页 composable」
// 就会有人顺手把参数名统一掉，而方向一丢不报错：列表照样出、照样能翻，只是第 2 页端回来的
// 是「更早的那批」还是「更晚的那批」取决于谁改的。库没有「最新建的排前面」这条产品语义，
// 所以这里保持升序原样，不与 `useDocList` 互相引用。
//
// 三条读数口径：
// 1. **没有 `total`**。后端不做第二遍聚合，`has_more` 由多取一行判出，所以界面**不许显示
//    「共 N 条」**——能显示的只有「已读出 N 条，可能还有」。写成总数就是撒一个数据源不支持的谎。
// 2. **归档库必须在列表里**。列表行带 `status` 正是为此（`PUT` 是唯一能把状态改回来的通路，
//    列表看不见归档库 = 归档成单向门 = 只能靠 SQL 打开）。所以这里不做任何客户端过滤。
// 3. **失败要分「空」与「没读到」**。空页是 200 + `knowledge_bases: []`，那是「这个租户还没建库」；
//    请求失败则是另一件事。两者都渲染成空表就是把运维故障说成业务现状。

import { computed, ref } from 'vue';
import { listKnowledgeBases, type KbRow } from '../../api/knowledgeBases';
import { isApiError } from '../../api/envelope';

/** 每页大小。后端上界 500，这里取一个「管理页一屏能扫完」的值，不是为了省请求。 */
export const KB_PAGE_SIZE = 50;

export interface KbListReadError {
  message: string;
  code: string;
  requestId: string | null;
}

export function useKbList() {
  const rows = ref<KbRow[]>([]);
  const loading = ref(false);
  const error = ref<KbListReadError | null>(null);
  /** 是否成功读完过一页。**空表与「还没读出来」的差别全在这一格**。 */
  const loaded = ref(false);
  const hasMore = ref(false);
  const cursor = ref<number | null>(null);

  const count = computed(() => rows.value.length);

  function describeFailure(cause: unknown): KbListReadError {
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

  /**
   * 从头重读。刷新按钮与写成功之后都走这里——写完不重读就会让「归档」在界面上看起来没生效，
   * 而那是本页面最贵的一种误解（用户会再点一次，再点一次是 `unchanged`，仍然看不出差别）。
   */
  async function reload(): Promise<void> {
    loading.value = true;
    error.value = null;
    try {
      const page = await listKnowledgeBases({ pageSize: KB_PAGE_SIZE, afterId: null });
      // 不可变：整表换新数组，不在原 rows 上 splice。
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

  /**
   * 往后接一页。**游标为 null 就不接**——那意味着上一读没有给出坐标，此时再接等于重放第一页，
   * 症状是列表里出现重复行而请求方看不见任何异常。
   */
  async function loadMore(): Promise<void> {
    if (loading.value || cursor.value === null) {
      return;
    }
    loading.value = true;
    error.value = null;
    try {
      const page = await listKnowledgeBases({
        pageSize: KB_PAGE_SIZE,
        afterId: cursor.value,
      });
      rows.value = [...rows.value, ...page.rows];
      hasMore.value = page.hasMore;
      cursor.value = page.nextAfterId;
    } catch (cause) {
      error.value = describeFailure(cause);
    } finally {
      loading.value = false;
    }
  }

  /** 写成功后就地更新一行，避免整表重读（重读会丢滚动位置，管理员刚归档完就被弹回顶部）。 */
  function replaceRow(row: KbRow): void {
    rows.value = rows.value.map((item) =>
      item.knowledge_base_id === row.knowledge_base_id ? row : item,
    );
  }

  return { rows, count, loading, loaded, error, hasMore, reload, loadMore, replaceRow };
}
