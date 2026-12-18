// 文档授权三枚端点。契约记录在 `docs/api.md` 的「文档授权」小节族。
//
// 两条只在这里成立的形状：
// 1. **`principal_ref` 是裸数字串**（`"7"`），不是 `acl/principals.py:principal_ref` 那个
//    `user:7` 的复合串——库里两列存的是原始标识，复合串只在索引那一侧。展示用的串在
//    `AclPanel` 一处拼，别在第二个组件里再拼一遍（两个真值源）。
// 2. **撤销不存在的行是 200 + `result="absent"`**，不是 404。文案要写「原本就没有 / 已撤掉」，
//    写成失败会让人重放第二次。四种 `result` 全 200。

import { requestJson } from './client';
import { PRINCIPAL_TYPES, type GrantResult } from './enums';

export interface GrantRow {
  grant_id: number;
  principal_type: string;
  /** 裸数字串；`everyone` 那一档是占位符 `*`。 */
  principal_ref: string;
  /** 自由文本，可能为 null。这是全仓唯一对外可见的 `reason`（角色闸那族 reason 只进日志）。 */
  reason: string | null;
}

export interface GrantChangeReceipt {
  /**
   * 一次写操作的**前态**，四档全 200（`GRANT_RESULTS`，真值源
   * `src/kb/services/acl/grants.py:GrantResult`）。
   *
   * 本初稿抄的是 `'created' | 'already' | 'absent' | 'conflict'`——**两句都是错的**：
   * 漏了撤销成功那一档 `revoked`，又多抄了一枚 `conflict`。`conflict` 是**错误码**
   * （GET 整列 409 那一族），从不在 `result` 里出现；把它当 result 会让界面把
   * 「撤销成功」读成不认识的分支。所以四个 result 都要有分支，认不出的值仍旧**不许折档**。
   */
  result: GrantResult;
  /** `absent` 时为 null（没有行可给，回显请求里的 id 会让人以为库里有一条）。 */
  grant_id: number | null;
  /** 同批排下的一次权限重算作业坐标；`already` / `absent` 恒 null（零写入就不排作业）。 */
  job_id: number | null;
}

export async function listGrants(documentId: number): Promise<GrantRow[]> {
  const data = await requestJson<{ grants: GrantRow[] }>(
    'GET',
    `/v1/documents/${documentId}/acl`,
  );
  return data.grants;
}

/**
 * 本端点**可写**的主体档。`everyone` 从 POST 面不可达：它是合法枚举值但写端拒绝
 * （422，「归可见性档位管」），所以它不在这里，而**在** `GrantRow.principal_type` 的射程里
 * （那张表存进过 `everyone`，列表要能把它渲染出来）。
 *
 * 由 `PRINCIPAL_TYPES` 减出来而不是另写一份名单：写端将来放开哪一档，这里跟着动，
 * 不留下第二份需要有人记得同步的真相。
 */
export const GRANT_WRITABLE_TYPES = PRINCIPAL_TYPES.filter((type) => type !== 'everyone');

export type GrantWritableType = (typeof GRANT_WRITABLE_TYPES)[number];

export async function addGrant(
  documentId: number,
  payload: { principalType: GrantWritableType; principalId: number; reason: string },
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
