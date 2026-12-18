// 名册只读两枚：授权页的主体下拉要用人和部门，而**名册管理界面本轮不做**（用户裁定）。
// 这是射程边界不是遗漏，登记在 `docs/progress/p8-round1.md`。
//
// 两枚都是升序游标 `after_id`，与知识库同向、与文档列表反向。
// 读端刻意不设角色闸（只到租户边界），代价写在 `docs/api.md`：交出的不是组织结构而是
// 「公司里有谁、叫什么、担任什么角色」。所以这一族数据只在下拉里就地取用，
// 界面侧不再另立一个「全员清单」页面。

import { requestPage } from './client';

export interface UserRow {
  user_id: number;
  username: string;
  display_name: string | null;
  role: string;
  status: string;
  primary_dept_id: number | null;
}

export interface DepartmentRow {
  department_id: number;
  parent_id: number | null;
  name: string;
  level: number;
  sort_order: number;
}

export async function listUsers(args: {
  pageSize?: number;
  afterId?: number | null;
}): Promise<{ rows: UserRow[]; hasMore: boolean; nextAfterId: number | null }> {
  const { data, meta } = await requestPage<{ users: UserRow[] }>('GET', '/v1/users', {
    query: { page_size: args.pageSize, after_id: args.afterId },
  });
  return {
    rows: data.users,
    hasMore: meta.has_more ?? false,
    nextAfterId: meta.next_after_id ?? null,
  };
}

export async function listDepartments(args: {
  pageSize?: number;
  afterId?: number | null;
}): Promise<{ rows: DepartmentRow[]; hasMore: boolean; nextAfterId: number | null }> {
  const { data, meta } = await requestPage<{ departments: DepartmentRow[] }>(
    'GET',
    '/v1/departments',
    { query: { page_size: args.pageSize, after_id: args.afterId } },
  );
  return {
    rows: data.departments,
    hasMore: meta.has_more ?? false,
    nextAfterId: meta.next_after_id ?? null,
  };
}

/**
 * 下拉只取第一页的兜底上限。
 *
 * 部门树本轮不做整树拉平（没有「一次读全」的端点，硬要读就得循环游标），所以先给一个
 * 有界的一页并把「还有更多」如实显示出来——静默截断会让管理员以为部门不存在。
 */
export const ROSTER_DROPDOWN_PAGE_SIZE = 200;
