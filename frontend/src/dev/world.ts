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
import type { Citation } from '../sse/frameParser';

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
  /** 排出这一条作业的请求 id；`null` 是合法值（历史行与无请求通路），见 `WORLD_JOBS` 那两行的对照。 */
  request_id: string | null;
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
    request_id: 'req-world-701',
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
    // 这一行留 `null` 与上一行互为对照：界面上「关联 id 缺席」是合法读数而不是渲染失败。
    request_id: null,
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
 * 一场历史会话的世界形状，与 `GET /v1/qa-sessions` 的元素表同集（投影在 `projections.ts`）。
 *
 * 历史那一族**只有读端**，所以它是常量而不是可变世界（与名册那两张同判）：可变的那一份会暗示
 * 「这里能改能删」，而后端本轮没有通路，替身替它造一个可写状态就是给界面写出一条真服务端会 404/405
 * 的通路。
 */
export interface WorldQaSession {
  session_id: number;
  title: string | null;
  channel: string;
  profile_id: string | null;
  kb_ids: number[] | null;
  is_closed: boolean;
  created_at: string;
  last_message_at: string | null;
}

/** 一条历史消息的世界形状，与 SSE `done` 帧同集另加两枚坐标。 */
export interface WorldQaMessage {
  message_id: number;
  session_id: number;
  ordinal: number;
  role: string;
  content: string;
  model: string | null;
  requested_model: string | null;
  is_degraded: boolean;
  refusal_reason: string | null;
  degraded_codes: string[] | null;
  citations: Citation[] | null;
  tokens_input: number | null;
  tokens_output: number | null;
  latency_ms: number | null;
  created_at: string;
}

/**
 * 四场会话，逐场各挡一个界面分支：正文齐备、空标题（取自「当轮第一条命中引用的文档标题」，
 * 没命中就是 null）、`kb_ids` 读不出（`null` 而非 `[]`）、从未落过消息（`last_message_at` 为 null）。
 *
 * **`is_closed` 全为 `false`、`channel` 只出现 `"web"`**——这不是省事，是「替身不许比后端宽松」那条：
 * 今天零写者把 `is_closed` 改成 true，`SessionChannel.ROBOT` 零生产者，替身给出来就等于放行一段
 * 真服务端永远走不到的分支。第 3 场那条脏 `channel`（空串）则是**后端真能给**的形状（规矩 11：
 * 真 MySQL 把 ENUM 成员外的值静默折成空串），所以要演，且演的是「按值分派 + 认不出就原样显示」。
 */
export const WORLD_QA_SESSIONS: readonly WorldQaSession[] = [
  {
    session_id: 4,
    title: '替身报销额度是多少',
    channel: 'web',
    profile_id: 'qwen3.8-flash',
    kb_ids: [1, 2],
    is_closed: false,
    created_at: SEED_TIME_NEW,
    last_message_at: SEED_TIME_NEW,
  },
  {
    session_id: 3,
    title: null,
    channel: 'web',
    profile_id: null,
    kb_ids: [],
    is_closed: false,
    created_at: SEED_TIME_MID,
    last_message_at: SEED_TIME_MID,
  },
  {
    session_id: 2,
    title: '替身脏通道的那一场',
    // 脏枚举值：既不是合法成员也不是 null，界面必须原样显示而不是折进 `web`。
    channel: '',
    profile_id: null,
    kb_ids: null,
    is_closed: false,
    created_at: SEED_TIME_OLD,
    last_message_at: SEED_TIME_OLD,
  },
  {
    session_id: 1,
    title: '替身开了个头就没问',
    channel: 'web',
    profile_id: null,
    kb_ids: null,
    is_closed: false,
    created_at: SEED_TIME_OLD,
    // 会话从没有过消息 ⇒ 这一列不刷，界面要能渲染「没有时间」而不是 1970。
    last_message_at: null,
  },
];

/**
 * 会话内的消息，覆盖四格难凑的形状：带引用的答案行、`stream_aborted` 的半截正文、
 * 未记账（token 三格全 null）、脏 `role`（空串，规矩 11 的形状——合法值只有 `user` / `assistant`
 * 两枚，所以这里没有第三档可演）。
 *
 * 用户行的答案专列取**列默认**（`null` / `false` / `[]`）而不是省略——后端交全十四格，
 * 界面因此不必先判 `role` 再挑字段表。
 */
export const WORLD_QA_MESSAGES: readonly WorldQaMessage[] = [
  {
    message_id: 101,
    session_id: 4,
    ordinal: 0,
    role: 'user',
    content: '替身报销额度是多少',
    model: null,
    requested_model: null,
    is_degraded: false,
    refusal_reason: null,
    degraded_codes: [],
    citations: [],
    tokens_input: null,
    tokens_output: null,
    latency_ms: null,
    created_at: SEED_TIME_NEW,
  },
  {
    message_id: 102,
    session_id: 4,
    ordinal: 1,
    role: 'assistant',
    content: '按替身制度，单笔上限 5000 元[1]，跨月报销需要主管签字。',
    model: 'qwen3.8-flash',
    requested_model: 'qwen3.8-flash',
    is_degraded: false,
    refusal_reason: null,
    degraded_codes: [],
    citations: [
      {
        number: 1,
        chunk_id: 9001,
        document_id: 51,
        version_id: 9051,
        ordinal: 0,
        title: '替身财务制度',
        // `kind` 取 `ChunkKind` 的真成员；`section_path` 是后端 join 好的一根串，不是数组
        // （真值源 `services/retrieval/citations.py` 的 `Citation.section_path`）。
        kind: 'text',
        heading: '报销',
        section_path: '替身财务制度 > 报销',
        page_start: null,
        page_end: null,
      },
    ],
    tokens_input: 812,
    tokens_output: 64,
    latency_ms: 1430,
    created_at: SEED_TIME_NEW,
  },
  {
    message_id: 103,
    session_id: 3,
    ordinal: 0,
    role: 'user',
    content: '替身差旅标准',
    model: null,
    requested_model: null,
    is_degraded: false,
    refusal_reason: null,
    degraded_codes: [],
    citations: [],
    tokens_input: null,
    tokens_output: null,
    latency_ms: null,
    created_at: SEED_TIME_MID,
  },
  {
    message_id: 104,
    session_id: 3,
    ordinal: 1,
    // 拒答**不是**一档 `role`：`MessageRole` 只有 `user` / `assistant` 两值
    // （真值源 `services/qanswer/records.py` 的 `known` 集合），中断那一支落的仍是 assistant 行，
    // 靠 `refusal_reason` 分派。界面按 `role === 'refusal'` 找中断永远找不到。
    role: 'assistant',
    // 中断时正文里就是那半截真话术：界面要**同时**渲染「已中断」标记与这段，而不是二选一。
    content: '按查到的资料，差旅住宿标准分两档，第一档是',
    model: 'qwen3.8-flash',
    requested_model: 'qwen3.8-flash',
    is_degraded: true,
    refusal_reason: 'stream_aborted',
    degraded_codes: ['model_fallback'],
    citations: null,
    tokens_input: null,
    tokens_output: null,
    latency_ms: 903,
    created_at: SEED_TIME_MID,
  },
  {
    message_id: 105,
    session_id: 2,
    ordinal: 0,
    role: '',
    content: '替身脏角色的那一行',
    model: null,
    requested_model: null,
    is_degraded: false,
    refusal_reason: null,
    degraded_codes: [],
    citations: [],
    tokens_input: null,
    tokens_output: null,
    latency_ms: null,
    created_at: SEED_TIME_OLD,
  },
];

/**
 * 审计账一行。与 `GET /v1/audit` 的元素表同集（投影在 `projections.ts`），固定十列。
 *
 * **没有 `tenant_id`**：租户由身份层决定而不是由响应回显，全仓没有一枚端点回它。
 * `detail` 按 `unknown` 收（列是 JSON，两族写者各写各的键），但下面的取值**逐键抄写侧真值源**：
 * 登录那一族只有 `expires_at`（`api/auth.py` 与 `services/auth/login.py` 两处同一个键），
 * 工具那一族恰好六键（`services/agent/outcome.py:ToolTrace.as_detail()`，**注意不是七字段**——
 * `tool` 落在 `target_id` 列而不是 detail 里）。替身多发一键就是放行一段真服务端凑不出的代码。
 */
export interface WorldAuditEntry {
  audit_id: number;
  /** 干这件事的人。**硬删账号时该列被 `ondelete="SET NULL"` 抹平**，所以 `null` 是一种事实。 */
  actor_id: number | null;
  /** 关联串。**为 `null` 的行没有轨迹页**（SQL 里 `request_id = X` 永远匹配不到 NULL）。 */
  request_id: string | null;
  /** 动作名。后端没有注册表，所以这里也不建——串按两族写者的字面值抄。 */
  action: string;
  target_type: string | null;
  /** 客体坐标，**是串不是整数**：`session` 放会话行的 id，`tool` 放工具名。 */
  target_id: string | null;
  detail: Record<string, unknown> | null;
  /** 只有登录那一族写它（`services/agent/ledger.py` 不交这两列），工具行恒 `null`。 */
  ip: string | null;
  user_agent: string | null;
  created_at: string;
}

/**
 * 这些替身账**按 `audit_id` 降序摆**（与列表端点的序一致，替身不排序就得存对序）。
 * **枚数不写进这句话**——加一行不必回来改标题（同 `rules/web.md`「枚数不进小节名」那条纪律）。
 *
 * 只演后端真能产出的形状，因此**没有**的那几样要逐样点名（枚数同样不写死）：
 * - **没有 `detail: null` 的行**——列是 `nullable=False` 而两族写者都显式交一个真 dict，
 *   那一支只在「库里躺着读不懂的值」时走得到，不是常态；界面仍为它写了文案（`toolTrace.ts` 第 3 条）。
 * - **没有四键以下的畸形行**——`as_detail()` 恒交六键，造一行缺格的等于演一条后端写不出的账。
 * - **没有 403**：`DEV_WHOAMI.role` 是 `super_admin`，替身演不出拒绝，那一支只能等真栈。
 *
 * 覆盖到的分支：同一 `request_id` 上的两步工具账（含一步失败带码）、`request_id` 为 `null` 的行
 * （不给跳转）、`actor_id` 为 `null` 的行（此人已不在名册）、`actor_id` 指向**已软删**账号的行
 * （`GET /v1/users` 按 `deleted_at IS NULL` 过滤，所以名单里没有它——与硬删那一档是两个串）、
 * `actor_id` 指向**已离职**账号的行（名字后面带状态后缀，`actorName.ts` 头注第 5 条那句
 * 「状态不是装饰」今天在替身里有可见形状：合规回看要的正是「这个人当时还能不能登进来」）。
 *
 * 另有几行共用同一枚秒级时间戳而 `audit_id` 不同——**列表里「写入」那一列必然并列**，
 * 那不是种子写歪了，而是「排序键是编号不是时刻」那句话在替身里的形状（页面文案因此不许写「按时间倒序」）。
 */
export const WORLD_AUDIT_ENTRIES: readonly WorldAuditEntry[] = [
  {
    // 指向**已离职**账号（在名单里，`status` 不是 `active`）：这一格要换出名字并带状态后缀。
    audit_id: 7,
    actor_id: 4,
    request_id: 'req-2e88b5',
    action: 'auth_login',
    target_type: 'session',
    target_id: '44088',
    detail: { expires_at: '2026-12-18T07:20:00' },
    ip: '198.51.100.23',
    user_agent: 'Mozilla/5.0 (替身旁路，不是真浏览器读数)',
    created_at: SEED_TIME_NEW,
  },
  {
    audit_id: 6,
    actor_id: 1,
    request_id: 'req-9c1f04',
    action: 'auth_logout',
    target_type: 'session',
    // `target_id` 是会话行的 id 的**十进制串**（`api/auth.py` 交 `str(found.session_id)`）。
    target_id: '44012',
    detail: { expires_at: '2026-12-18T09:00:00' },
    ip: '203.0.113.7',
    user_agent: 'Mozilla/5.0 (替身旁路，不是真浏览器读数)',
    created_at: SEED_TIME_NEW,
  },
  {
    // 挂起的工具那一跳：`arguments` 是**空对象**而不是缺键——拒执分支
    // （`reflow.py:_refused`）根本没把入参送出去，`{}` 与「读不出」是两件事。
    audit_id: 5,
    actor_id: 1,
    request_id: 'req-0f2c8a',
    action: 'agent_tool_call',
    target_type: 'tool',
    target_id: 'order_lookup',
    detail: {
      step: 2,
      call_id: 'call_8f21c0',
      ok: false,
      elapsed_ms: 30000,
      arguments: {},
      codes: ['tool_timed_out'],
    },
    ip: null,
    user_agent: null,
    created_at: SEED_TIME_NEW,
  },
  {
    // 入参的值是**写侧脱敏后**的读数：中文问题过不了 `[A-Za-z0-9_-]{1,32}`，
    // 折成 `<masked:N chars>`（`outcome.py:summarize_arguments`）。读端不再遮一遍。
    audit_id: 4,
    actor_id: 1,
    request_id: 'req-0f2c8a',
    action: 'agent_tool_call',
    target_type: 'tool',
    target_id: 'kb_search',
    detail: {
      step: 1,
      call_id: 'call_7d10aa',
      ok: true,
      elapsed_ms: 412,
      arguments: { query: '<masked:13 chars>' },
      codes: [],
    },
    ip: null,
    user_agent: null,
    created_at: SEED_TIME_NEW,
  },
  {
    // 硬删过账号的人留下的登录账：这一格 `null` 说的是「查无此人」而不是「记录缺失」。
    audit_id: 3,
    actor_id: null,
    request_id: 'req-4b77e1',
    action: 'auth_login',
    target_type: 'session',
    target_id: '43988',
    detail: { expires_at: '2026-12-17T02:40:00' },
    ip: '203.0.113.24',
    user_agent: 'Mozilla/5.0 (替身旁路，不是真浏览器读数)',
    created_at: SEED_TIME_MID,
  },
  {
    // 不经中间件的直调通路留下的账：没有关联串，所以这一行**没有轨迹页可跳**。
    audit_id: 2,
    actor_id: 1,
    request_id: null,
    action: 'auth_login',
    target_type: 'session',
    target_id: '43970',
    detail: { expires_at: '2026-12-16T22:00:00' },
    ip: '203.0.113.7',
    user_agent: 'curl/8.8.0 (替身)',
    created_at: SEED_TIME_MID,
  },
  {
    // 指向**已软删**账号（id 7 不在 `WORLD_USERS` 里，因为读端挡 `deleted_at IS NULL`）。
    audit_id: 1,
    actor_id: 7,
    request_id: 'req-1d0a55',
    action: 'auth_login',
    target_type: 'session',
    target_id: '43902',
    detail: { expires_at: '2026-12-12T06:00:00' },
    ip: '198.51.100.9',
    user_agent: 'Mozilla/5.0 (替身旁路，不是真浏览器读数)',
    created_at: SEED_TIME_OLD,
  },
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
