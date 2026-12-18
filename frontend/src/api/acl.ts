// 文档授权三枚端点。契约记录在 `docs/api.md` 的「文档授权」小节族。
//
// 两条只在这里成立的形状：
// 1. **`principal_ref` 是裸数字串**（`"7"`），不是 `acl/principals.py:principal_ref` 那个
//    `user:7` 的复合串——库里两列存的是原始标识，复合串只在索引那一侧。展示用的串在
//    `AclPanel` 一处拼，别在第二个组件里再拼一遍（两个真值源）。
// 2. **撤销不存在的行是 200 + `result="absent"`**，不是 404。文案要写「原本就没有 / 已撤掉」，
//    写成失败会让人重放第二次。四种 `result` 全 200。

import { requestJson } from './client';
import type { PrincipalType } from './enums';

export interface GrantRow {
  grant_id: number;
  principal_type: string;
  /** 裸数字串；`everyone` 那一档是占位符 `*`。 */
  principal_ref: string;
  /** 自由文本，可能为 null。这是全仓唯一对外可见的 `reason`（角色闸那族 reason 只进日志）。 */
  reason: string | null;
}

export interface GrantChangeReceipt {
  result: 'created' | 'already' | 'absent' | 'conflict';
  grant_id: number;
  /** 同批排下的一次权限重算作业坐标；幂等命中时可能为 null。 */
  job_id: number | null;
}

export async function listGrants(documentId: number): Promise<GrantRow[]> {
  const data = await requestJson<{ grants: GrantRow[] }>(
    'GET',
    `/v1/documents/${documentId}/acl`,
  );
  return data.grants;
}

export async function addGrant(
  documentId: number,
  payload: { principalType: PrincipalType; principalId: number; reason: string },
): Promise<GrantChangeReceipt> {
  return requestJson<GrantChangeReceipt>('POST', `/v1/documents/${documentId}/acl`, {
    body: {
      principal_type: payload.principalType,
      principal_id: payload.principalId,
      reason: payload.reason,
    },
  });
}

export async function revokeGrant(
  documentId: number,
  grantId: number,
): Promise<GrantChangeReceipt> {
  return requestJson<GrantChangeReceipt>('DELETE', `/v1/documents/${documentId}/acl/${grantId}`);
}

/**
 * 展示串的唯一产地。
 *
 * `everyone` 走占位符而不是 id，与后端 `principal_ref` 的拼法同向；库里那一格本来就该是 `*`。
 */
export function grantDisplayRef(row: GrantRow): string {
  if (row.principal_type === 'everyone') {
    return '全员';
  }
  return `${row.principal_type}:${row.principal_ref}`;
}
