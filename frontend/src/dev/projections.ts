// 替身信封的**投影层**（只在 DEV 下随 `fixtures.ts` 装载，装载条件见 `main.ts`）。
//
// 本文件是替身世界唯一允许「决定键集」的地方。`fixtures.ts` 管判定与状态推进，这里管把世界
// 实体压成 `docs/api.md` 的字段表形状。理由不是分层好看：**替身比后端宽松，是比没有替身更坏的
// 事**——一处内联的 `{ ...row }` 或多给的一格 `page_size`，都会让页面写出一段真服务端永远满足
// 不了的代码，而它在 DEV 下全绿、上线后恒空（`page_size` 那一格正是这么长出来的，见下）。
// 所以键集必须**不跑 node 也能读出来**，闸因此住在 Python 侧：
// `tests/test_frontend_stub_contract.py` 拿这里的键集逐字对拍 `docs/api.md` 的字段表，
// 并对拍由 `src/kb/api/**` 现量出的 `meta` 键全集。
//
// **形状本身也是契约**（同一条闸读它）：本文件的每个 `function` 都必须
// 1. 只有一条语句，且是 `return { ... };` 返回一个对象字面量；
// 2. 字面量里只允许两种条目——`键: 表达式` 与 `...本文件另一枚构造器(...)`。
//    三元、条件键、计算键、变量展开（`...row`）、简写条目（`result,`）一律让闸**抛错**而不是跳过：
//    它们都写得出来，但写出来之后键集就不再能从文本读出，而那正是本文件存在的全部理由。
// 3. 每一枚构造器都要登记进 `tests/test_frontend_stub_contract.py` 的构造器表，登记双向对拍
//    （漏登记与多登记一样红）——`tests/test_api_docs.py` 的 `_CALLS` 同一族纪律。
//
// 消费的端点：无（它是端点的假应答正文，不是端点）。

import type { Problem } from '../api/envelope';
import { type Whoami } from '../shared/session';
import type { McpServerRow, McpServersSnapshot, McpTurnRead } from '../api/mcp';
import type { TraceEntryRow, TraceReadingBody, TraceStageRow } from '../api/qaTrace';
import type { WorldMcpServer, WorldMcpTurn } from './mcpWorld';
import type { WorldTraceEntry, WorldTraceReading, WorldTraceStage } from './traceWorld';
import {
  type WorldAuditEntry,
  type WorldDepartment,
  type WorldDocument,
  type WorldGrant,
  type WorldJob,
  type WorldKb,
  type WorldQaMessage,
  type WorldQaSession,
  type WorldUser,
} from './world';

/** 上传受理的一行读数。`deduped` 不在这里（它由调用侧决定，见 `uploadBody`）。 */
export interface UploadReads {
  document_id: number | null;
  version_id: number | null;
  version_no: number | null;
  status: string | null;
  file_sha256: string;
  size_bytes: number;
  mime_type: string;
  job_id: number | null;
}

// --- 身份与鉴权 ---

/**
 * `GET /v1/whoami` 的 `data`（八格）。
 *
 * 逐格点名而不是展开：`Whoami` 是界面读的那份类型，它一旦多出一格，替身不该顺手跟着多发
 * ——多发一格就是一次「后端没这一格」的放行。展开与点名的区别在这里是承重的。
 */
export function whoamiBody(row: Whoami) {
  return {
    tenant_id: row.tenant_id,
    user_id: row.user_id,
    request_id: row.request_id,
    dept_count: row.dept_count,
    label_count: row.label_count,
    ref_count: row.ref_count,
    role: row.role,
    display_name: row.display_name,
  };
}

/** `POST /v1/auth/login` 的 `data`：到期时刻 + 那枚只在这里下发、界面必须自己留存的令牌。 */
export function loginBody(expiresAt: string, csrfToken: string) {
  return {
    expires_at: expiresAt,
    csrf_token: csrfToken,
  };
}

/** `POST /v1/auth/logout` 的 `data`。恒真，因为替身不做「拿不到票」那一档（那是 200 的另一支）。 */
export function logoutBody(revoked: boolean) {
  return {
    revoked: revoked,
  };
}

// --- 知识库四枚 ---

/** `GET /v1/knowledge-bases` 的元素。**四格**，`description` 只进详情。 */
export function kbListRow(row: WorldKb) {
  return {
    knowledge_base_id: row.knowledge_base_id,
    name: row.name,
    slug: row.slug,
    status: row.status,
  };
}

export function kbListBody(rows: readonly ReturnType<typeof kbListRow>[]) {
  return {
    knowledge_bases: rows,
  };
}

/** `GET /v1/knowledge-bases/{kb_id}` 的 `data`：列表四格加三格，`profile_id` 恒 null。 */
export function kbDetailBody(row: WorldKb, documentCount: number) {
  return {
    ...kbListRow(row),
    description: row.description,
    profile_id: null,
    document_count: documentCount,
  };
}

/** 建档与改档共用一张表（`POST /v1/knowledge-bases` 与 `PUT /v1/knowledge-bases/{kb_id}`）。 */
export function kbWriteBody(result: string, row: WorldKb) {
  return {
    result: result,
    knowledge_base_id: row.knowledge_base_id,
    name: row.name,
    slug: row.slug,
    description: row.description,
    status: row.status,
  };
}

// --- 文档四枚 ---

/** `GET /v1/documents` 的元素。**没有 `status`**——列表根本不 SELECT 那三枚枚举列。 */
export function docListRow(row: WorldDocument) {
  return {
    document_id: row.document_id,
    kb_id: row.kb_id,
    title: row.title,
    created_at: row.created_at,
    updated_at: row.updated_at,
  };
}

export function docListBody(rows: readonly ReturnType<typeof docListRow>[]) {
  return {
    documents: rows,
  };
}

/** `GET /v1/documents/{document_id}` 的 `data`：十四格，逐格点名而不是展开整行。 */
export function docDetailBody(row: WorldDocument) {
  return {
    document_id: row.document_id,
    kb_id: row.kb_id,
    title: row.title,
    file_name: row.file_name,
    mime_type: row.mime_type,
    size_bytes: row.size_bytes,
    file_sha256: row.file_sha256,
    source: row.source,
    acl_level: row.acl_level,
    status: row.status,
    version_no: row.version_no,
    current_version_id: row.current_version_id,
    created_at: row.created_at,
    updated_at: row.updated_at,
  };
}

/**
 * `POST /v1/documents` 的 `data`。
 *
 * `deduped` 单列成一个入参而不是从行里读：去重那一支的五格 null 是「受理层没写新行」的读数，
 * 与正常支共用同一张键表——**键永远在场，值可以是 null**，页面因此必须判值不判键。
 */
export function uploadBody(row: UploadReads, deduped: boolean) {
  return {
    document_id: row.document_id,
    version_id: row.version_id,
    version_no: row.version_no,
    status: row.status,
    file_sha256: row.file_sha256,
    size_bytes: row.size_bytes,
    mime_type: row.mime_type,
    deduped: deduped,
    job_id: row.job_id,
  };
}

/** `DELETE /v1/documents/{document_id}` 的 `data`。再删一次仍走 200，靠 `already_applied` 分支。 */
export function deleteBody(
  documentId: number,
  deletedAt: string,
  alreadyApplied: boolean,
  jobsRejected: number,
) {
  return {
    document_id: documentId,
    deleted_at: deletedAt,
    already_applied: alreadyApplied,
    jobs_rejected: jobsRejected,
  };
}

// --- 作业 ---

/** `GET /v1/jobs/{job_id}` 的 `data` 十格。没有 `last_error`——那一格今天不对外。 */
export function jobBody(row: WorldJob) {
  return {
    job_id: row.job_id,
    kind: row.kind,
    status: row.status,
    attempts: row.attempts,
    max_attempts: row.max_attempts,
    run_after: row.run_after,
    finished_at: row.finished_at,
    document_id: row.document_id,
    version_id: row.version_id,
    request_id: row.request_id,
  };
}

// --- 授权三枚 ---

/** `GET /v1/documents/{document_id}/acl` 的元素四格（`document_id` 不外发，它已在路径里）。 */
export function aclGrantRow(row: WorldGrant) {
  return {
    grant_id: row.grant_id,
    principal_type: row.principal_type,
    principal_ref: row.principal_ref,
    reason: row.reason,
  };
}

export function aclListBody(rows: readonly ReturnType<typeof aclGrantRow>[]) {
  return {
    grants: rows,
  };
}

/**
 * 加票与撤票共用一张表：`result` / `grant_id` / `job_id`，三格且撤销的 `absent` 也是 200。
 *
 * `grantId` 的可空性是契约自带的一格，不是这里的宽松：真值源
 * `src/kb/services/acl/grants.py` 的 `GrantChange` 只在 `created` / `already` / `revoked`
 * 回那一行的 id，`absent` 回 `None`——「没有行可给」。替身此前在 `absent` 分支回显请求里那个
 * 不存在的 id，界面就会把它读成「库里刚有一条被撤掉」，那是替身替后端造出来的假事实。
 */
export function grantWriteBody(result: string, grantId: number | null, jobId: number | null) {
  return {
    result: result,
    grant_id: grantId,
    job_id: jobId,
  };
}

// --- 名册读端（本轮只有读，界面侧的只读下拉） ---

/** `GET /v1/users` 的元素六格。没有 email / 手机号那一族画像字段——名册写端也不收它们。 */
export function userRow(row: WorldUser) {
  return {
    user_id: row.user_id,
    username: row.username,
    display_name: row.display_name,
    role: row.role,
    status: row.status,
    primary_dept_id: row.primary_dept_id,
  };
}

export function userListBody(rows: readonly ReturnType<typeof userRow>[]) {
  return {
    users: rows,
  };
}

/** `GET /v1/departments` 的元素五格，全部是 `department` 表自己的列（没有 `path`）。 */
export function departmentRow(row: WorldDepartment) {
  return {
    department_id: row.department_id,
    parent_id: row.parent_id,
    name: row.name,
    level: row.level,
    sort_order: row.sort_order,
  };
}

export function departmentListBody(rows: readonly ReturnType<typeof departmentRow>[]) {
  return {
    departments: rows,
  };
}

// --- 问答历史两枚读端（本轮只读，与名册那族同判：替身演常量而不是可变世界） ---

/**
 * `GET /v1/qa-sessions` 的元素八格。
 *
 * **没有 `message_count`**：后端刻意不做聚合，替身顺手加一格就等于放行「这一场有多少条」这种
 * 真服务端给不出的读数。
 */
export function qaSessionRow(row: WorldQaSession) {
  return {
    session_id: row.session_id,
    title: row.title,
    channel: row.channel,
    profile_id: row.profile_id,
    kb_ids: row.kb_ids,
    is_closed: row.is_closed,
    created_at: row.created_at,
    last_message_at: row.last_message_at,
  };
}

export function qaSessionListBody(rows: readonly ReturnType<typeof qaSessionRow>[]) {
  return {
    sessions: rows,
  };
}

/**
 * `GET /v1/qa-sessions/{session_id}/messages` 的元素十四格。
 *
 * 键集与 SSE `done` 帧同集另加 `message_id` / `created_at`——所以这里是**逐格点名**而不是
 * `...doneFrame(row)`：替身里没有 done 帧那张表，展开会把「两处同集」这件事藏起来。
 */
export function qaMessageRow(row: WorldQaMessage) {
  return {
    message_id: row.message_id,
    ordinal: row.ordinal,
    role: row.role,
    content: row.content,
    model: row.model,
    requested_model: row.requested_model,
    is_degraded: row.is_degraded,
    refusal_reason: row.refusal_reason,
    degraded_codes: row.degraded_codes,
    citations: row.citations,
    tokens_input: row.tokens_input,
    tokens_output: row.tokens_output,
    latency_ms: row.latency_ms,
    created_at: row.created_at,
  };
}

export function qaMessageListBody(rows: readonly ReturnType<typeof qaMessageRow>[]) {
  return {
    messages: rows,
  };
}

/**
 * `GET /v1/audit` 的元素十列（轨迹那一枚**逐字同集**，共用同一份渲染点，所以只登记列表那一节）。
 *
 * `detail` 原样交出——**读端不重做脱敏**（遮罩做在写入那一刻，两层遮罩必然分叉）。
 * 这里也不收敛成摘要：替身一旦替页面把六键压成一格文本，页面就再也演不出「轨迹缺格」的形状。
 */
export function auditRow(row: WorldAuditEntry) {
  return {
    audit_id: row.audit_id,
    actor_id: row.actor_id,
    request_id: row.request_id,
    action: row.action,
    target_type: row.target_type,
    target_id: row.target_id,
    detail: row.detail,
    ip: row.ip,
    user_agent: row.user_agent,
    created_at: row.created_at,
  };
}

/** 两枚审计端点的 `data` **同键名**（都叫 `entries`）但游标键不同，见 `ascPageMeta` / `descPageMeta`。 */
export function auditListBody(rows: readonly ReturnType<typeof auditRow>[]) {
  return {
    entries: rows,
  };
}

// --- MCP 管理端两枚 ---

/**
 * `turn` / `probe` 两栏的投影。**本文件唯一一枚不导出的函数**，这是裁定不是疏漏：
 *
 * 构造器表要求「一枚构造器对上一张可比的文档表」，而这八格在 `docs/api.md` 里是
 * **嵌套表**（`GET /v1/mcp/servers` 那一节的第三张），三种表种一种都不命中——表头首格是
 * `字段` 而非 `元素字段`，紧邻上一句既不是 `data` 字段也不是 `meta` 字段，而含「元素」
 * 的那一句已经分给了上面那张表（并进来会让那一节量到两张元素表，闸按「判不出唯一一张
 * 就红」当场响）。把它 `export` 出去就得登记，登记就得给它造第四种表种，那会连带放宽
 * 本文件**全部**构造器的判据。所以它留在文件内，**八键的穷尽性改由 `vue-tsc` 兜**：
 * 返回类型标注到 `api/mcp.ts:McpTurnRead`，少写一格或打错一格都编译不过。
 *
 * 代价要点名：这条通路只在有人跑 `make frontend-build` 时生效，它不在 `make test` 里，
 * 也不在 CI 里。这是五道对拍闸的共同天花板（读源码文本、读不出嵌套层级）在 MCP 这一面
 * 的具体形状，已作为盲区登记在当前轮台账的 F 格。
 */
function mcpTurn(turn: WorldMcpTurn): McpTurnRead {
  return {
    verdict: turn.verdict,
    at: turn.at,
    elapsed_ms: turn.elapsed_ms,
    discovered: turn.discovered,
    bridged: turn.bridged,
    denied_count: turn.denied_count,
    unused: turn.unused,
    stage: turn.stage,
  };
}

/**
 * 一台 MCP 的完整投影。**一枚构造器对两张表是有意**：两枚端点共用同一个渲染器，
 * 八键逐字同集（`docs/api.md` 那句「那张表就是本节的字段表」）。登记两侧之后，
 * 只改一节的列就当场红——这枚构造器的存在本身就是那条「探针只写 `probe` 栏而
 * `turn` 一字未动」的界面对拍载体。
 */
export function mcpServerRow(row: WorldMcpServer): McpServerRow {
  return {
    server: row.server,
    command: row.command,
    args: row.args,
    cwd: row.cwd,
    env_keys: row.env_keys,
    allowed_rows: row.allowed_rows,
    turn: mcpTurn(row.turn),
    probe: mcpTurn(row.probe),
  };
}

/**
 * `GET /v1/mcp/servers` 的 `data`：**三键、没有 `meta`**（本端点不分页，两列都有天然上界）。
 * 所以 `fixtures.ts` 那一发是 `ok(mcpServersBody(...))` 只有一参——给成功体补一枚空 meta
 * 会让界面写出一段真服务端不发的 `meta` 读取。
 */
export function mcpServersBody(
  rows: McpServerRow[],
  unassignedRows: string[],
  generatedAt: string,
): McpServersSnapshot {
  return {
    generated_at: generatedAt,
    servers: rows,
    unassigned_rows: unassignedRows,
  };
}

// --- 一次问答的在线归因 ---

/**
 * 榜上一个名次元素（三格）。**又一枚不导出的构造器**，理由与 `mcpTurn` 同源而不是同一条：
 *
 * `docs/api.md` 的归因小节里，`元素字段` 那一张表**出现了两次**（每档三格、每个名次元素三格），
 * 而 `_is_the_table_for` 对 element 的判据是「表头首格 == 元素字段 或 锚点含「元素」」——
 * 登记任一枚都会让那一节量到两张候选，闸按「判不出唯一一张就红」当场响（那是它的牙齿，
 * 不是它的 bug）。要 export 就得给 element 造第四种表种，那会连带放宽本文件**全部**构造器的判据。
 * 所以这两枚留在文件内，三键的穷尽性由 `vue-tsc` 的返回类型标注兜——
 * 代价与 `mcpTurn` 同一句：那条通路只在有人跑 `make frontend-build` 时生效，不在 `make test` 也不在 CI。
 *
 * 与 `mcpTurn` 不同的一点：那一枚是被**两张已登记的表**共用，这两枚被 `traceBody` 共用，
 * 而 `traceBody` 对的是 `data` 表，所以「替身发的键集 == 文档」这条链只钉到顶层三格；
 * 嵌套的六格靠类型。这一格盲区由第九道闸（`tests/test_frontend_trace_contract.py`）
 * 用**后端真值源**补一半：它现量 `TraceStage` 的成员数与 `TRACE_WIDTH`，
 * 对拍种子里的档数与每档格数是否越界——那是文档表读不出来的东西。
 */
function traceEntryBlock(entry: WorldTraceEntry): TraceEntryRow {
  return {
    ordinal: entry.ordinal,
    chunk_id: entry.chunk_id,
    kept: entry.kept,
  };
}

/** 一档榜（三格）。`stage` 按 `string` 原样交出，不照 `TRACE_STAGES` 收窄（`api/qaTrace.ts` 第 2 条）。 */
function traceStageBlock(stage: WorldTraceStage): TraceStageRow {
  return {
    stage: stage.stage,
    truncated: stage.truncated,
    entries: stage.entries.map(traceEntryBlock),
  };
}

/**
 * `GET /v1/qa/messages/{message_id}/trace` 的 `data`：**三键、没有 `meta`**（本端点不分页，
 * 上界由写侧榜宽定死）。`request_id` 的 `null` 原样交出——折成空串就是无中生有（规矩 10）。
 */
export function traceBody(reading: WorldTraceReading): TraceReadingBody {
  return {
    message_id: reading.message_id,
    request_id: reading.request_id,
    stages: reading.stages.map(traceStageBlock),
  };
}

// --- meta 与失败体 ---

/**
 * 升序游标那一族的 `meta`（知识库列表、名册两族读端、审计轨迹）。
 *
 * **没有 `page_size`**：后端全仓的 `meta` 只有 `has_more` / `next_after_id` / `next_before_id` /
 * `next_after_ordinal` / `problems` 五格，没有任何一处回显客户端提交的页大小。替身回显它 ⇒
 * 页面可以理直气壮地渲染「每页 100 条」而真服务端那里那一格恒 undefined。
 * （那句曾写「四格」，2026-12-18 随历史读端被否证，改口记录在 `rules/http-entry.md`。）
 */
export function ascPageMeta(hasMore: boolean, nextAfterId: number | null) {
  return {
    has_more: hasMore,
    next_after_id: nextAfterId,
  };
}

/**
 * 降序游标那一族（文档列表、问答会话列表、审计账列表）的 `meta`。与上一枚**刻意不合并**：
 * 方向是契约的一部分——审计那两枚端点共用一行形状却吃相反的方向，正是这一处分家的最好例子。
 *
 * 两枚降序端点的游标键同名同型（都是本页末项的主键），所以共用；**会话与消息不共用**，见下一枚。
 */
export function descPageMeta(hasMore: boolean, nextBeforeId: number | null) {
  return {
    has_more: hasMore,
    next_before_id: nextBeforeId,
  };
}

/**
 * 会话内序号那一族的 `meta`（`GET /v1/qa-sessions/{session_id}/messages`）。
 *
 * 第三族，且**序标键不是 id**：升序、排他、下界 0。它与上面两枚不可合并不是因为名字，
 * 而是因为「用主键翻页」与「用会话内序号翻页」是两套坐标——把消息分页并进 `ascPageMeta`
 * 会让替身允许界面传 `after_id`，而真服务端只认 `after_ordinal`（多传的参数被忽略，于是
 * 第二页永远读回第一页，且零报错）。
 */
export function ordinalPageMeta(hasMore: boolean, nextAfterOrdinal: number | null) {
  return {
    has_more: hasMore,
    next_after_ordinal: nextAfterOrdinal,
  };
}

/** 422 的 `meta`：只有 `problems`，且逐条不回显提交值。 */
export function problemsMeta(problems: Problem[]) {
  return {
    problems: problems,
  };
}

/** 一条逐字段原因。`field` 是字段路径，`reason` 是短码（英文，给人看的那半是 message）。 */
export function problemEntry(field: string, reason: string) {
  return {
    field: field,
    reason: reason,
  };
}
