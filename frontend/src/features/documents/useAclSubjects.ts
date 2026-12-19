// 授权页的主体下拉数据源。消费 `GET /v1/users` 与 `GET /v1/departments`
// （契约见 `docs/api.md`「名册」那一族小节）。
//
// 三条口径，都是被契约现状逼出来的而不是设计偏好：
//
// 1. **`label` 档没有下拉**。`label` 是 `PrincipalType` 的合法成员，但 `label_assignment` 全仓
//    零写者（CLAUDE.md 在册），且名册一族**没有标签读端**（`api/roster.ts` 只有 users / departments
//    两枚）。所以选了 `label` 之后界面给的是一个**手填编号**的输入框 + 一句「这一档今天不会命中
//    任何人」——把「我们读不到标签清单」画成「没有这个选项」是隐瞒，而画成一个空下拉是更糟的
//    隐瞒（它会让人以为是数据没加载）。
// 2. **只有第一页，且如实标出截断**。名册两族都是升序游标，本轮不做「一次读全」的循环拉取
//    （没有那样的端点，硬读就得自己转游标）。封顶值复用 `ROSTER_DROPDOWN_PAGE_SIZE`，
//    不在这层再写一个 200——那是第二个真值源，而它只会在新建第 201 个部门时漂。
// 3. **两族任一族读失败不拦另一族**。名册读端只到租户边界、不设角色闸，所以它失败的原因
//    通常是身份层；这时仍要把另一族的读数交出去，让人至少能选部门。失败逐条进 `errors`。

import { computed, ref } from 'vue';
import {
  ROSTER_DROPDOWN_PAGE_SIZE,
  listDepartments,
  listUsers,
  type DepartmentRow,
  type UserRow,
} from '../../api/roster';

export interface SubjectOption {
  value: number;
  label: string;
}

export function useAclSubjects() {
  const users = ref<UserRow[]>([]);
  const departments = ref<DepartmentRow[]>([]);
  const loading = ref(false);
  const loaded = ref(false);
  /**
   * 逐族的失败位。`loaded` 是「两族都问完了」，它对失败与空表同形，所以**不能**拿来判
   * 「这一格为什么换不出名字」——那条判断要区分「名册读失败」与「这个人不在第一页」，
   * 合成一句就把一次运维故障说成一条账面边界（规矩 10）。
   */
  const usersFailed = ref(false);
  const departmentsFailed = ref(false);
  /** 逐族的失败话术。两族独立失败，所以是列表而不是单格。 */
  const errors = ref<string[]>([]);
  const usersTruncated = ref(false);
  const departmentsTruncated = ref(false);

  async function load(): Promise<void> {
    loading.value = true;
    errors.value = [];
    const failures: string[] = [];
    // 并发发两发：它们互不依赖，串行只是把一次加载拉成两倍的等待。
    const [userRead, deptRead] = await Promise.allSettled([
      listUsers({ pageSize: ROSTER_DROPDOWN_PAGE_SIZE }),
      listDepartments({ pageSize: ROSTER_DROPDOWN_PAGE_SIZE }),
    ]);
    if (userRead.status === 'fulfilled') {
      users.value = [...userRead.value.rows];
      usersTruncated.value = userRead.value.hasMore;
      usersFailed.value = false;
    } else {
      users.value = [];
      usersTruncated.value = false;
      usersFailed.value = true;
      failures.push(`用户清单没读出来：${reasonText(userRead.reason)}`);
    }
    if (deptRead.status === 'fulfilled') {
      departments.value = [...deptRead.value.rows];
      departmentsTruncated.value = deptRead.value.hasMore;
      departmentsFailed.value = false;
    } else {
      departments.value = [];
      departmentsTruncated.value = false;
      departmentsFailed.value = true;
      failures.push(`部门清单没读出来：${reasonText(deptRead.reason)}`);
    }
    errors.value = failures;
    loaded.value = true;
    loading.value = false;
  }

  /**
   * 停权 / 离职的人**仍然列出来**。
   *
   * 理由在契约那一侧：`acl_grant` 是账面，给一个已离职的人授权是**可读的历史**，
   * 而授权写端不校验主体的在职状态（它只校验那一行存不存在）。把它从下拉里抹掉，
   * 管理员就看不到「这条授权还挂在谁身上」。
   */
  const userOptions = computed<SubjectOption[]>(() =>
    users.value.map((row) => ({
      value: row.user_id,
      label: `${row.display_name ?? row.username}（${row.username}·${row.user_id}）`,
    })),
  );

  const departmentOptions = computed<SubjectOption[]>(() =>
    departments.value.map((row) => ({
      value: row.department_id,
      label: `${row.name}（${row.department_id}${row.parent_id === null ? '' : `·上级 ${row.parent_id}`}）`,
    })),
  );

  /**
   * 「按编号找人 / 找部门」的两张表，供既有授权行做姓名富化（`aclSubject.ts`）。
   *
   * 键取**字符串**而不是数字：`principal_ref` 在契约上就是裸数字串（`api/acl.ts` 文件头第 1 条），
   * 拿它直查即可。反过来先 `Number(ref)` 再查，会把「库里那一格写着 abc」演成「写着 NaN」——
   * 富化失败的原因本身也是要给出去的信息。
   */
  const usersById = computed(() => new Map(users.value.map((row) => [String(row.user_id), row])));

  const departmentsById = computed(() =>
    new Map(departments.value.map((row) => [String(row.department_id), row])),
  );

  return {
    loading,
    loaded,
    errors,
    usersFailed,
    departmentsFailed,
    usersTruncated,
    departmentsTruncated,
    userOptions,
    departmentOptions,
    usersById,
    departmentsById,
    load,
  };
}

function reasonText(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}
