// 开发旁路的替身世界（**只在 DEV 下装载**，装载条件见 `main.ts`）。
//
// 这里的数据有两个互相拉扯的要求，两边都照顾了：
// 1. **一眼假**。名字全部带「替身」字样，绝不用「财务部制度」这种能被误读成真实业务数据的串。
//    旁路最大的风险不是坏，而是有人把替身读数抄进台账当实测——所以宁可难看。
// 2. **覆盖那些真数据很难凑齐的形状**。列表页的归档行、详情的「没有当前版本」、授权的
//    `everyone` 行、作业的 pending→running→succeeded 推进、409 撞号——这些正是本轮写好的
//    分支，没有替身就只能等一台升到 head 的库才看得见。
//
// 时间串按后端口径写：naive UTC、无 `Z`（`api/time.ts` 是全仓唯一解析通路）。
// 常量而不是 `new Date()`：两次刷新之间读数不该跳动，跳动的替身会被读成「数据在变」。
//
// 消费的端点：无（它是端点的假应答，不是端点）。

import type { Whoami } from '../shared/session';

/** 后端的 naive UTC 时刻替身。全仓不解析它，只按字符串交出。 */
export const SEED_TIME_OLD = '2026-12-11T02:11:04';
export const SEED_TIME_MID = '2026-12-16T09:32:41';
export const SEED_TIME_NEW = '2026-12-18T01:05:12';

/**
 * 知识库一行。
 *
 * **没有 `document_count`**：那一格只有详情交，且它只能从文档行现算——在这里再存一份就是
 * 第二真值源，替身会因此允许「列表说有 2 篇、详情数出 3 篇」这种服务端给不出的读数。
 */
export interface WorldKb {
  knowledge_base_id: number;
  name: string;
  slug: string;
  status: string;
  description: string | null;
}

export interface WorldDocument {
  document_id: number;
  kb_id: number;
  title: string;
  file_name: string | null;
  mime_type: string | null;
  size_bytes: number | null;
  file_sha256: string | null;
  source: string;
  acl_level: string;
  /** null = 这份文档没有当前版本（详情要能画出这一档）。 */
  status: string | null;
  version_no: number | null;
  current_version_id: number | null;
  created_at: string;
  updated_at: string;
}

export interface WorldGrant {
  grant_id: number;
  document_id: number;
  principal_type: string;
  principal_ref: string;
  reason: string | null;
}

export interface WorldJob {
  job_id: number;
  kind: string;
  /** 替身会按被读的次数推进，`status` 是推进后的现值。 */
  status: string;
  attempts: number;
  max_attempts: number;
  run_after: string | null;
  finished_at: string | null;
  document_id: number | null;
  version_id: number | null;
}

export const DEV_WHOAMI: Whoami = {
  tenant_id: 1,
  user_id: 1,
  request_id: 'dev-bypass-no-request-id',
  dept_count: 3,
  label_count: 0,
  ref_count: 4,
  role: 'super_admin',
  display_name: '替身超管',
};

/**
 * 知识库四行。
 *
 * 三格是刻意排的：`archived` 那一行证「归档库仍在列表里」；`kb-4a1b2c3d4e5f` 那一行证
 * 「纯中文库名派生成摘要串」；`document_count` 只进详情，列表行里没有那一格。
 */
export const WORLD_KB: readonly WorldKb[] = [
  {
    knowledge_base_id: 1,
    name: '替身库甲：财务制度',
    slug: 'dev-finance',
    status: 'active',
    description: '替身数据，不是服务端读数。描述只进详情，列表行里没有这一格。',
  },
  {
    knowledge_base_id: 2,
    name: '替身库乙：研发设计',
    slug: 'dev-rnd',
    status: 'active',
    description: null,
  },
  {
    knowledge_base_id: 3,
    name: '替身库丙：已归档',
    slug: 'dev-legacy',
    status: 'archived',
    description: '归档只挡新上传，已入库文档仍然搜得到。这一行就是给那句话配的现场。',
  },
  {
    knowledge_base_id: 4,
    // 中文名派生出来的摘要标识：可读性差但它是唯一标识，界面上必须显示出来。
    name: '替身库丁（纯中文名派生的标识）',
    slug: 'kb-4a1b2c3d4e5f',
    status: 'active',
    description: null,
  },
];

/** 文档五行，按 id 降序（列表本身就是降序游标）。 */
export const WORLD_DOCUMENTS: readonly WorldDocument[] = [
  {
    document_id: 51,
    kb_id: 1,
    title: '替身文档伍拾壹：报销标准 2026',
    file_name: 'dev-expense-2026.docx',
    mime_type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    size_bytes: 48_213,
    file_sha256: 'dev00000000000000000000000000000000000000000000000000000000000051',
    source: 'upload',
    acl_level: 'department',
    status: 'ready',
    version_no: 2,
    current_version_id: 8102,
    created_at: SEED_TIME_OLD,
    updated_at: SEED_TIME_NEW,
  },
  {
    document_id: 50,
    kb_id: 1,
    title: '替身文档伍拾：正在入库',
    file_name: 'dev-travel-policy.md',
    mime_type: 'text/markdown',
    size_bytes: 3_120,
    file_sha256: 'dev00000000000000000000000000000000000000000000000000000000000050',
    source: 'upload',
    acl_level: 'private',
    // 这一行的作业会被替身推进：排队 → 执行中 → 已完成，用来验「轮询到终态即停」。
    status: 'pending',
    version_no: 1,
    current_version_id: 8101,
    created_at: SEED_TIME_MID,
    updated_at: SEED_TIME_MID,
  },
  {
    document_id: 49,
    kb_id: 2,
    title: '替身文档肆拾玖：检索链路说明',
    file_name: 'dev-retrieval-notes.txt',
    mime_type: 'text/plain',
    size_bytes: 12_884_901_890,
    file_sha256: 'dev00000000000000000000000000000000000000000000000000000000000049',
    source: 'manual',
    acl_level: 'public',
    status: 'ready',
    version_no: 1,
    current_version_id: 8099,
    created_at: SEED_TIME_MID,
    updated_at: SEED_TIME_MID,
  },
  {
    document_id: 48,
    kb_id: 2,
    title: '替身文档肆拾捌：解析失败',
    file_name: 'dev-broken.pdf',
    mime_type: 'application/pdf',
    size_bytes: 908,
    file_sha256: 'dev00000000000000000000000000000000000000000000000000000000000048',
    source: 'upload',
    acl_level: 'private',
    status: 'failed',
    version_no: 1,
    current_version_id: 8098,
    created_at: SEED_TIME_OLD,
    updated_at: SEED_TIME_OLD,
  },
  {
    document_id: 47,
    kb_id: 1,
    // 「没有当前版本」这一档：详情页要能把它画成「没有」而不是 0 或空标签。
    title: '替身文档肆拾柒：还没有版本',
    file_name: null,
    mime_type: null,
    size_bytes: null,
    file_sha256: null,
    source: 'upload',
    acl_level: 'private',
    status: null,
    version_no: null,
    current_version_id: null,
    created_at: SEED_TIME_OLD,
    updated_at: SEED_TIME_OLD,
  },
];

/** 授权三行。`everyone` 的 `principal_ref` 是占位符 `*`，不是 id。 */
export const WORLD_GRANTS: readonly WorldGrant[] = [
  {
    grant_id: 901,
    document_id: 51,
    principal_type: 'user',
    principal_ref: '3',
    reason: '替身：同部门协作',
  },
  {
    grant_id: 902,
    document_id: 51,
    principal_type: 'department',
    principal_ref: '2',
    reason: null,
  },
  {
    grant_id: 903,
    document_id: 51,
    principal_type: 'everyone',
    principal_ref: '*',
    reason: '替身：这一行展示的是「全员」而不是某个 id',
  },
];

export const WORLD_JOBS: readonly WorldJob[] = [
  {
    job_id: 701,
    kind: 'embed',
    status: 'pending',
    attempts: 0,
    max_attempts: 3,
    run_after: null,
    finished_at: null,
    document_id: 50,
    version_id: 8101,
  },
  {
    job_id: 702,
    kind: 'parse',
    status: 'rejected',
    attempts: 3,
    max_attempts: 3,
    run_after: null,
    // 终态那一行的 `finished_at` 在场，用来验「终态不再轮询」之外还要能说「什么时候结束的」。
    finished_at: SEED_TIME_OLD,
    document_id: 48,
    version_id: 8098,
  },
];

/** 名册里一个人的世界形状。与 `GET /v1/users` 的元素表同集（投影在 `projections.ts`）。 */
export interface WorldUser {
  user_id: number;
  username: string;
  display_name: string | null;
  role: string;
  status: string;
  primary_dept_id: number | null;
}

/** 部门树里一个节点的世界形状。注意 `level` 顶级是 1 而不是 0。 */
export interface WorldDepartment {
  department_id: number;
  parent_id: number | null;
  name: string;
  level: number;
  sort_order: number;
}

export const WORLD_USERS: readonly WorldUser[] = [
  {
    user_id: 1,
    username: 'dev_super',
    display_name: '替身超管',
    role: 'super_admin',
    status: 'active',
    primary_dept_id: 1,
  },
  {
    user_id: 2,
    username: 'dev_kb_admin',
    display_name: '替身库管',
    role: 'kb_admin',
    status: 'active',
    primary_dept_id: 2,
  },
  {
    user_id: 3,
    username: 'dev_member',
    display_name: null,
    role: 'member',
    status: 'active',
    primary_dept_id: 2,
  },
  {
    user_id: 4,
    username: 'dev_left',
    display_name: '替身离职者',
    role: 'member',
    status: 'left',
    primary_dept_id: null,
  },
];

export const WORLD_DEPARTMENTS: readonly WorldDepartment[] = [
  { department_id: 1, parent_id: null, name: '替身根部门', level: 1, sort_order: 0 },
  { department_id: 2, parent_id: 1, name: '替身财务部', level: 2, sort_order: 0 },
  { department_id: 3, parent_id: 1, name: '替身研发部', level: 2, sort_order: 1 },
];

/**
 * 可变的那一份（写端点会改它）。
 *
 * 每个写入都整表换新数组，不在原数组上 push/splice——与全局不可变规矩同向，
 * 也让「读一次改一次再读」必然看到新值（替身也得守住这个形状，否则界面里那些
 * 「写完就地更新一行」的通路会在 DEV 下被写出与生产不同的行为）。
 */
export const world = {
  kbs: [...WORLD_KB],
  documents: [...WORLD_DOCUMENTS],
  grants: [...WORLD_GRANTS],
  jobs: [...WORLD_JOBS],
  /** 作业推进次数：同一枚 id 每读一次 +1，好让轮询看得见变化（而不是永远 pending）。 */
  jobReads: new Map<number, number>(),
  /** 已删过的文档 id，第二删要回 `already_applied=true`。 */
  deletedDocumentIds: new Set<number>(),
};
