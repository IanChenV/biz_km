// 知识库四枚端点。契约记录在 `docs/api.md` 的「知识库」小节族。
//
// 两条会写歪的事实：
// 1. **列表行只有四格，没有 `description`**。要描述就得逐行拉详情——那是 N+1，本轮不做，
//    所以列表页不许摆一个「描述」列再让它恒空。
// 2. **升序游标 `after_id`**，与文档列表的降序 `before_id` 不是一套。两者刻意不共用封装
//    （见 `sse` 之外的 `useKbList` / `useDocList`），合并过一次就会把方向搞丢。

import type { KbStatus } from './enums';
import { requestPage, requestJson } from './client';

/**
 * 枚举列一律按 `string` 收，不用 `enums.ts` 那些字面量联合。
 *
 * 理由不是省事：真 MySQL 会把成员外的值静默折成空串（规矩 11），所以「服务端回来的枚举列
 * 一定在联合里」这句话在真库上不为真。用联合类型等于让类型系统撒一个谎，界面上要分档时
 * 走 `shared/labels.ts` 的「认得就翻译、不认得就原样显示」，判定走 `isKnown`。
 * 提交方向相反——那是我们自己写的值，联合类型该用，见下面 `updateKnowledgeBase` 的入参。
 */
export interface KbRow {
  knowledge_base_id: number;
  name: string;
  slug: string;
  status: string;
}

/** 详情比列表多三格：`description`、恒为 null 的 `profile_id`、`document_count`。 */
export interface KbDetail extends KbRow {
  description: string | null;
  /** 今天没有任何通路给它赋值，恒 null。渲染时当「没有这一项」处理，不要显示成 0 或空标签。 */
  profile_id: string | null;
  document_count: number;
}

/** 写端回执。`result` 四档里 `already` / `unchanged` 是幂等命中，不是失败。 */
export interface KbWriteResult {
  result: 'created' | 'already' | 'updated' | 'unchanged';
  knowledge_base_id: number;
  name: string;
  slug: string;
  description: string | null;
  status: string;
}

export interface KbPage {
  knowledge_bases: KbRow[];
}

export async function listKnowledgeBases(args: {
  pageSize?: number;
  afterId?: number | null;
}): Promise<{ rows: KbRow[]; hasMore: boolean; nextAfterId: number | null }> {
  const { data, meta } = await requestPage<KbPage>('GET', '/v1/knowledge-bases', {
    query: { page_size: args.pageSize, after_id: args.afterId },
  });
  return {
    rows: data.knowledge_bases,
    hasMore: meta.has_more ?? false,
    nextAfterId: meta.next_after_id ?? null,
  };
}

export async function createKnowledgeBase(payload: {
  name: string;
  slug?: string | null;
  description?: string | null;
}): Promise<KbWriteResult> {
  return requestJson<KbWriteResult>('POST', '/v1/knowledge-bases', { body: payload });
}

export async function getKnowledgeBase(kbId: number): Promise<KbDetail> {
  return requestJson<KbDetail>('GET', `/v1/knowledge-bases/${kbId}`);
}

/**
 * 改写。**三格全必填且无默认值，也不接受 `slug`**——给了默认就等于让一发只带 `name` 的请求
 * 把状态静默改回 active（后端 PUT 的同一条口径，`services/knowledge_bases/writes.py`）。
 */
export async function updateKnowledgeBase(
  kbId: number,
  payload: { name: string; description: string | null; status: KbStatus },
): Promise<KbWriteResult> {
  return requestJson<KbWriteResult>('PUT', `/v1/knowledge-bases/${kbId}`, { body: payload });
}
