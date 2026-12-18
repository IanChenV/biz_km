// 文档四枚端点。契约记录在 `docs/api.md` 的「文档」小节族。
//
// 三条会在界面上写成假话的事实：
// 1. **列表行没有 `status`**（只有五格）。所以列表页没有状态可渲染，也不许逐行拉详情补——
//    列表侧没有 N+1 闸，一次建库能打出几百发详情请求，症状是我们自己把读端打成 DDoS。
// 2. **详情的 `status` 取 `VersionStatus` 值域**（当前版本的状态），不是 `DocumentStatus`。
//    两族名字像、值域不重叠，读错不报错只「显示成不认识」。
// 3. **降序游标 `before_id`**，键名是 `documents`。与知识库的升序 `after_id` 不共用实现。

import { requestPage, requestJson } from './client';

export interface DocumentRow {
  document_id: number;
  kb_id: number;
  title: string;
  created_at: string;
  updated_at: string;
}

/** 详情十四格。`status` 可为 null（没有当前版本时）。 */
export interface DocumentDetail {
  document_id: number;
  kb_id: number;
  title: string;
  file_name: string | null;
  mime_type: string | null;
  size_bytes: number | null;
  file_sha256: string | null;
  source: string;
  acl_level: string;
  status: string | null;
  version_no: number | null;
  current_version_id: number | null;
  created_at: string;
  updated_at: string;
}

/** 上传回执九格。`deduped=true` 时四个坐标与 `job_id` 全为 null，但**键永远在场**。 */
export interface UploadReceipt {
  /**
   * 与其余四格同样是 `number | null`。
   *
   * `docs/api.md` 的字段表写的是 `int | null`：去重命中时**不回任何库内坐标**（定案于 2026-12-13
   * 步 R，理由是这个端点只被验过「能往这库写」，回 id 就把重传变成一台扫描库内存在性的预言机）。
   * 先前这里写成 `number`，于是页面可以直接 `receipt.document_id` 拿去跳详情而不被类型挡一下——
   * 那个形状在去重命中时是 `null`，症状是跳向 `/documents/null`。
   */
  document_id: number | null;
  version_id: number | null;
  version_no: number | null;
  status: string | null;
  file_sha256: string;
  size_bytes: number;
  mime_type: string | null;
  deduped: boolean;
  job_id: number | null;
}

export interface DeleteReceipt {
  document_id: number;
  deleted_at: string;
  already_applied: boolean;
  jobs_rejected: number;
}

export async function listDocuments(args: {
  kbId?: number | null;
  pageSize?: number;
  beforeId?: number | null;
}): Promise<{ rows: DocumentRow[]; hasMore: boolean; nextBeforeId: number | null }> {
  const { data, meta } = await requestPage<{ documents: DocumentRow[] }>('GET', '/v1/documents', {
    query: { kb_id: args.kbId, page_size: args.pageSize, before_id: args.beforeId },
  });
  return {
    rows: data.documents,
    hasMore: meta.has_more ?? false,
    nextBeforeId: meta.next_before_id ?? null,
  };
}

export async function getDocument(documentId: number): Promise<DocumentDetail> {
  return requestJson<DocumentDetail>('GET', `/v1/documents/${documentId}`);
}

/**
 * 上传。multipart 的字段名是 **`file`**，`kb_id` 是 Form 字段且**无默认值**。
 *
 * 成功码恒 200（新建与去重命中同形）；`kb_id` 传空串会让后端静默用默认库，所以这一层先拒。
 */
export async function uploadDocument(args: { file: File; kbId: number }): Promise<UploadReceipt> {
  if (!Number.isInteger(args.kbId) || args.kbId <= 0) {
    throw new Error('上传必须先选定知识库');
  }
  const form = new FormData();
  form.append('kb_id', String(args.kbId));
  form.append('file', args.file, args.file.name);
  return requestJson<UploadReceipt>('POST', '/v1/documents', { form });
}

export async function deleteDocument(documentId: number): Promise<DeleteReceipt> {
  return requestJson<DeleteReceipt>('DELETE', `/v1/documents/${documentId}`);
}
