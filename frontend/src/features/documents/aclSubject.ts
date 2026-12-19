// 授权行里「主体」那一格怎么写。唯一消费方是 `features/documents/AclPanel.vue` 的主体列。
//
// 这一处推翻了一条写进 `.claude/rules/web.md` 第 8 格的裁定（原句：「既有行不做姓名富化」）。
// 推翻它的理由是用户的直接要求（屏上一串 `user:3` 不是人话），而原裁定**成立的那一半**是：
// 富化只覆盖名册第一页，「换不出名字」必须有一个不像空白的画法。所以这里的形状是
// **两行**——上面是人话名，下面是 `user:3` 这枚账面坐标原样留着。
// 富化只增加信息，从不替换掉账面串；查不到时说的是「为什么查不到」，不是空白。
// （`api/acl.ts:grantDisplayRef` 仍是裸展示串的唯一产地，这一层在它之上而不是替代它。）
//
// 五档写法各挡一种混淆，两两不许互相顶替（规矩 10）：
//
// 1. **认得出**：`张三（zhangsan）`，副行 `user:3`。停权 / 离职的人照样有名——
//    `acl_grant` 是账面，给已离职的人授权是可读的历史（口径在 `useAclSubjects.ts` 头注）。
// 2. **名册这一族读失败**：`用户 3（名册没读出来）`。那是运维故障，与「这个人不存在」是两件事。
// 3. **名册读成功但没这个人，且被第一页封顶**：`用户 3（不在名册第一页里）`。
//    这一档说的是我方读端的射程，不是账面异常。
// 4. **名册读成功、没封顶、也没这个人**：`用户 3（名册里没有这个人）`。名册两族今天都没有删除
//    通路（CLAUDE.md 在册），所以这一档是真的对不上，值得当错处看。
// 5. **`label` 与认不出的 `principal_type`**：不富化。标签**没有名册读端**（`api/roster.ts` 只有
//    users / departments 两枚），而认不出的档——含真 MySQL 静默折出来的空串——原样交出处置串，
//    折进「用户」就是把一次脏值说成一档正常主体（`rules/web.md` 第 9 格）。
//
// 与 `features/kb/kbName.ts` 是同一族的两个件，不合并：那里的边界是「一次读端的名单」，
// 这里的边界是「两族读端各有成败」，输入形状与降级档数都不同。硬要共用会把两处的档位并成
// 一个可选字段的笛卡尔积，而那一格少一格都是静默的。

import { grantDisplayRef, type GrantRow } from '../../api/acl';
import { principalTypeLabel } from '../../shared/labels';
import type { DepartmentRow, UserRow } from '../../api/roster';

/** 富化要吃到的读数，全部来自 `useAclSubjects()` 的返回值。 */
export interface AclSubjectSource {
  readonly usersById: ReadonlyMap<string, UserRow>;
  readonly departmentsById: ReadonlyMap<string, DepartmentRow>;
  /** 逐族失败位。`loaded` 对「读失败」与「读到空表」同形，所以不能用它判这一格。 */
  readonly usersFailed: boolean;
  readonly departmentsFailed: boolean;
  /** 名册那一读是否还在路上（含「压根还没开始」）。 */
  readonly loading: boolean;
  /** 两族各自是否被 `ROSTER_DROPDOWN_PAGE_SIZE` 截断——决定第 3 / 4 档哪一档成立。 */
  readonly usersTruncated: boolean;
  readonly departmentsTruncated: boolean;
}

export interface AclSubjectDisplay {
  /** 第一行，恒非空。 */
  readonly name: string;
  /**
   * 第二行的账面坐标串。`null` 说「这一档没有第二个说法可给」：
   * `everyone` 的名字就是全部（库里那一格是占位符 `*`，不是坐标），
   * 认不出的 `principal_type` 则与第一行同串，重复画一行只是噪声。
   */
  readonly ref: string | null;
}

/** 「换不出名字」的三档原因，逐族取用；顺序不许合并。 */
function missTail(failed: boolean, loading: boolean, truncated: boolean): string {
  if (failed) {
    return '名册没读出来';
  }
  if (loading) {
    return '名册还在读';
  }
  return truncated ? '不在名册第一页里' : '名册里没有这个人';
}

/**
 * 一行授权里的主体怎么写。恒回两格，调用点不需要再判空。
 *
 * 输入是 `principal_ref` 这枚**裸数字串**（`"7"`），不是 `user:7` 的复合串——后者只在索引
 * 那一侧存在。查表按串查，不做 `Number()` 换算：换算会把「库里写着 abc」演成「写着 NaN」，
 * 而富化失败的原因本身就是要给出去的信息。
 */
export function aclSubjectDisplay(row: GrantRow, source: AclSubjectSource): AclSubjectDisplay {
  const raw = grantDisplayRef(row);

  if (row.principal_type === 'everyone') {
    return { name: raw, ref: null };
  }

  if (row.principal_type === 'user') {
    const hit = source.usersById.get(row.principal_ref);
    if (hit === undefined) {
      const tail = missTail(source.usersFailed, source.loading, source.usersTruncated);
      return { name: `${principalTypeLabel('user')} ${row.principal_ref}（${tail}）`, ref: raw };
    }
    const display = hit.display_name === null ? hit.username : `${hit.display_name}（${hit.username}）`;
    return { name: display, ref: raw };
  }

  if (row.principal_type === 'department') {
    const hit = source.departmentsById.get(row.principal_ref);
    if (hit === undefined) {
      const tail = missTail(
        source.departmentsFailed,
        source.loading,
        source.departmentsTruncated,
      );
      return { name: `${principalTypeLabel('department')} ${row.principal_ref}（${tail}）`, ref: raw };
    }
    const parent = hit.parent_id === null ? '' : `（上级 ${hit.parent_id}）`;
    return { name: `${hit.name}${parent}`, ref: raw };
  }

  if (row.principal_type === 'label') {
    // 标签这一档今天不会命中任何人（`label_assignment` 零写者），但它**能出现在库里**，
    // 而这里没有第三种读端可以把编号翻成标签名——直说没有通路，不画成空白也不画成编号。
    return { name: `标签 ${row.principal_ref}（标签没有名册读端）`, ref: raw };
  }

  // 认不出的档（含空串）：原样交出处置串，且不重复挂第二行。
  return { name: raw, ref: null };
}
