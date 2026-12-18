// `POST /v1/search`。契约记录在 `docs/api.md` 的「检索」小节。
//
// 三条口径决定了这里为什么长这样：
// 1. **丢弃只报分布不报 id**——`dropped` 是 `{原因: 条数}`。被摘掉这件事本身就泄露那行的存在，
//    所以拿不到清单，界面也不许摆「哪几条被丢了」。
// 2. **空结果不是错误**：召回为空回 200 + `chunks: []`，`retrieval_unavailable`（502）只在
//    dense 与 BM25 两路都没回来时产。把空折进 502 就让「库里没内容」与「索引挂了」共用一个信号。
// 3. `snippet` 有 240 字符上限且**必须与 `snippet_truncated` 同时读**（截断不许静默）。

import { requestJson } from './client';

export interface SearchChunk {
  chunk_id: number;
  document_id: number;
  version_id: number;
  ordinal: number;
  kind: string;
  title: string;
  score: number;
  /** `fused` 或 `reranked`。没有 `ChunkSource` 这个类型名。 */
  source: string;
  snippet: string;
  snippet_truncated: boolean;
}

export interface SearchData {
  chunks: SearchChunk[];
  dense_hits: number;
  sparse_hits: number;
  fused_candidates: number;
  acl_dropped: number;
  /** `DegradedReason` 值域。空数组是「两路都健康」的读数，不是「没查」。 */
  degraded: string[];
  /** `DropReason` → 条数。 */
  dropped: Record<string, number>;
}

export async function searchChunks(payload: {
  query: string;
  kbIds?: number[];
  excludeDocumentIds?: number[];
  topK?: number;
}): Promise<SearchData> {
  return requestJson<SearchData>('POST', '/v1/search', {
    body: {
      query: payload.query,
      kb_ids: payload.kbIds ?? null,
      exclude_document_ids: payload.excludeDocumentIds ?? null,
      top_k: payload.topK ?? null,
    },
  });
}

/** 问答面「先看命中」那一栏用得上：把 dropped 摊成可排序的分布。 */
export function droppedEntries(dropped: Record<string, number>): Array<[string, number]> {
  return Object.entries(dropped).sort((left, right) => right[1] - left[1]);
}
