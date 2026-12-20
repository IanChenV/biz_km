// 界面侧的角色分派。**它不是安全边界**——放行集的真值源是 `src/kb/services/acl/guards.py`
// 里那**两枚互不包含**的集合（管理面 `_ADMIN_ROLES`、审计读端 `_AUDIT_READER_ROLES`），
// 服务端 403 才是裁决。这里只决定「该不该把这个入口画出来」。
//
// 一条口径在两个文件都要成立（另一处是 `layout/AppShell.vue`）：
// **判「∉ 放行集」，绝不判「=== null 才隐藏」**。真 MySQL 的 `mysql.ENUM` 会把成员外的值
// 静默折成空串（规矩 11），于是 `role` 既不是合法值也不是 `null`；按后者写，脏值那一档
// 会被读成「有角色但没进管理集」还是「无角色」全凭运气，而正确的行为是不显示。

import { USER_ROLES, type UserRole } from '../api/enums';

/** 管理面放行集，与服务端 `_ADMIN_ROLES` 同值：知识库 / 文档软删 / 授权 / 名册写端。 */
const ADMIN_ROLES: ReadonlySet<string> = new Set<string>(['kb_admin', 'super_admin']);

export function canManage(role: string | null | undefined): boolean {
  if (typeof role !== 'string' || role === '') {
    return false;
  }
  return ADMIN_ROLES.has(role);
}

/**
 * 审计账的放行集，与服务端 `_AUDIT_READER_ROLES` 同值（真值源
 * `src/kb/services/acl/guards.py`，对拍住在
 * `tests/test_frontend_values_contract.py` 的集合名单里）。
 *
 * **它与 `ADMIN_ROLES` 互不包含**——交集恰为 `super_admin`：`kb_admin` 能建库、能改授权、
 * 能删文档，却读不到审计；`auditor` 读得到每个人的登录地址与工具入参，却什么都改不动。
 * 这是裁定不是漏接（「能改东西」与「能看每个人在什么时候做过什么」是两件事，
 * 合并就等于让被审计的人掌握自己的审计清单）。
 *
 * 因此这里**故意不复用** `canManage`，也不许出现「两枚集合取并集」的那种便捷封装：
 * 并集一旦存在，`kb_admin` 就会在本界面看见一个服务端必定回 403 的入口——
 * 那正是本仓第 9 格（`adminOnly` 集合与审计放行集**两个方向都错**）要挡的形状。
 */
const AUDIT_READER_ROLES: ReadonlySet<string> = new Set<string>(['auditor', 'super_admin']);

export function canReadAudit(role: string | null | undefined): boolean {
  // 同一句纪律：判「∉ 放行集」，脏值与空值都算不够格（这里不是安全边界，服务端 403 才是）。
  if (typeof role !== 'string' || role === '') {
    return false;
  }
  return AUDIT_READER_ROLES.has(role);
}

/** 认识的角色串。用来把「脏值」与「没角色」区分开，好让外壳能显示归因而不是空白。 */
export function knownRole(role: string | null | undefined): UserRole | null {
  if (typeof role !== 'string' || !(USER_ROLES as readonly string[]).includes(role)) {
    return null;
  }
  return role as UserRole;
}

/** 展示身份用的名字：`display_name` 可能是 `null`（库里没写），此时退回 `user_id`。 */
export function displayIdentity(args: {
  displayName: string | null;
  userId: number | null;
}): string {
  if (args.displayName !== null && args.displayName.trim() !== '') {
    return args.displayName;
  }
  return args.userId === null ? '未登录' : `用户 ${args.userId}`;
}
