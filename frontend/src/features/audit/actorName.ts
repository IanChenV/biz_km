// 审计行的「操作者」编号 → 人话名字的一处映射。
// 消费方：`features/audit/AuditListPage.vue`（「操作者」列）与 `AuditTrailPage.vue`（同一列）。
//
// 形状抄 `features/kb/kbName.ts`（同为纯函数、同为「名单读没读出来」与「名单里有没有它」
// 两个独立失败位），但这一族**多一档而且那档最重**：
//
// 1. **`actor_id` 为 `null` 说的是「账号已被硬删」**，不是「名单没读出来」也不是「这一页没有它」。
//    `audit_log.actor_id` 有外键且 `ondelete="SET NULL"`（`src/kb/db/models/audit.py`），
//    所以人删了账还在。文案必须说「此人已不在名册」——那是**一种事实**；写成「记录缺失」
//    就是把一次正常的人员离职读成一次数据损坏。
// 2. **认不出的编号不许画成空白**（同 `kbName.ts` 口径 1）：名单只读了第一页，
//    「换不出名字」与「这个人不存在」是两件事。
// 3. **读失败与读成功但少一行是两个串**，不是一个 fallback（同口径 2）。
// 4. **「还在路上」不许说成「没读出来」**（同口径 4）：两读并发，账那一读通常先到。
// 5. **停权 / 离职的人要带状态后缀**。合规回看的意义正是「这个人当时还能不能登进来」，
//    所以状态不是装饰——认不出的状态由 `userStatusLabel` 原样交出，不折进「在职」。
//
// 富化**只增加信息，从不替换账面坐标**：返回的串下面还会再画一行 `用户 7`
//    （与 `features/documents/aclSubject.ts` 那条「两行」裁定同族）。所以本函数只负责
//    上面那一行，账面串由页面自己写——两份真值不许在同一格里互相顶替。
//
// 名册读端**不设角色闸**（`GET /v1/users` 只到租户边界；锚是 `docs/api.md` 那一节的失败表里
// `403 / permission_denied` 只写身份层两句、没有角色档，另见 `api/roster.ts` 头注同句口径）。
// 所以这不是一枚「管理员才看得到的特权富化」：`auditor` 读得到别人的账，也读得到那些人的名字。
// —— 这一条不是巧合：正因为它读得到，本列才**不需要**为 `kb_admin` 之类的身份准备降级形状。

import { userStatusLabel } from '../../shared/labels';
import type { UserRow } from '../../api/roster';

/** 映射要吃到的读数。与 `KbNameSource` 同族：只收 `rows` + `loaded`（+ 可选 `pending`）。 */
export interface ActorNameSource {
  readonly rows: readonly UserRow[];
  readonly loaded: boolean;
  readonly pending?: boolean;
}

/** `active` 那一档不写后缀：它是默认形状，每次写「在职」会把例外淹成噪声。 */
const ACTIVE_STATUS = 'active';

/** 账号被硬删那一档（`ondelete="SET NULL"`）。与「名单没读出来」刻意分两个串。 */
export const ACTOR_GONE_TEXT = '此人已不在名册';

/**
 * 一格「操作者」的人话串，恒非空。
 *
 * `actorId` 为 `null` 时其余入参一概不看：那一格的结论不取决于名单读没读出来，
 * 把两个条件混在一起判，就会在「名单还在路上」的瞬间把一次硬删说成「名单没读出来」。
 */
export function actorNameText(
  actorId: number | null,
  source: ActorNameSource,
): string {
  if (actorId === null) {
    return ACTOR_GONE_TEXT;
  }
  if (source.pending === true && !source.loaded) {
    // 还在路上：只写编号。它是坐标但没撒谎，随后会被真名字顶掉。
    return `用户 ${actorId}`;
  }
  if (!source.loaded) {
    return `用户 ${actorId}（名单没读出来）`;
  }
  const hit = source.rows.find((row) => row.user_id === actorId);
  if (hit === undefined) {
    return `用户 ${actorId}（不在已读出的名单里）`;
  }
  return withStatus(hit);
}

/** 展示名可能是 `null`（库里没写），此时退回编号——与 `shared/guards.ts:displayIdentity` 同一裁定。 */
function withStatus(row: UserRow): string {
  const name =
    typeof row.display_name === 'string' && row.display_name.trim() !== ''
      ? row.display_name.trim()
      : `用户 ${row.user_id}`;
  if (row.status === ACTIVE_STATUS) {
    return name;
  }
  // 认不出的状态原样交出：折进「在职」会把一次脏值说成一档正常状态（`rules/web.md` 第 9 格）。
  return `${name}（${userStatusLabel(row.status)}）`;
}
