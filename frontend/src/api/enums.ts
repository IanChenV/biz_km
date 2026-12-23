// 后端下发取值的手抄镜像。对拍闸：`tests/test_frontend_contract.py`。
//
// 「取值」而不止「枚举 value」：`SSE_FRAME_NAMES` 与 `CHAT_MODES` 的真值源分别是模块级常量与
// 一枚 `Literal`，都不在 `db/models/enums.py` 里，但对拍判据完全一样（值集双向相等）。
//
// 为什么手抄而不接 openapi codegen：本轮最承重的契约恰好不在 openapi 里（五帧、`done` 的 12 键、
// `citations` 的 11 键、拒答六档、降级码十五档，schema 侧全是空白），codegen 只覆盖半张，
// 剩半张仍要手抄，于是变成「一份契约两种新鲜度」。漂移的风险改由一发跨语言闸来挡。
//
// 模板纪律（闸按此抽取，改格式等于让闸失明）：
// 1. 每族一行 `export const <大写下划线名> = [...] as const;`；
// 1b. **标量族**一行 `export const <大写下划线名> = '原样串' as const;`——只有「后端某个入参的
//     缺省值」用它（值域对拍不覆盖缺省值），所以这类行数是个位数；
// 2. 成员一律单引号、不带转义（标量就是只有一个成员的同一件事）；
// 3. 值写后端下发的**原样串**，不做大小写或命名风格转换。
// 界面文案不住这里（见 `shared/labels.ts`），本文件只放能和对拍的事实。

/* ENUM_CONTRACT_BEGIN */

/** `src/kb/db/models/enums.py:UserRole`。分派一律判「∉ 放行集」，见 `shared/guards.ts`。 */
export const USER_ROLES = ['member', 'dept_admin', 'kb_admin', 'auditor', 'super_admin'] as const;

/** `src/kb/db/models/enums.py:UserStatus`。 */
export const USER_STATUSES = ['active', 'disabled', 'left'] as const;

/** `src/kb/db/models/enums.py:DocumentStatus`。注意它**不在**文档列表行里，详情也不回它。 */
export const DOCUMENT_STATUSES = ['draft', 'active', 'archived'] as const;

/**
 * `src/kb/db/models/enums.py:VersionStatus`。
 *
 * 文档详情的 `status` 走的是这一族的值域（当前版本的状态），不是 `DOCUMENT_STATUSES`——
 * 两族名字像但值域不重叠，读错不会报错只会显示成「不认识」。
 */
export const VERSION_STATUSES = ['pending', 'parsing', 'indexing', 'ready', 'failed', 'stale'] as const;

/** `src/kb/db/models/enums.py:JobKind`。`reindex_all` 在册但既无 handler 也无生产者。 */
export const JOB_KINDS = ['parse', 'chunk', 'embed', 'index', 'acl_recompute', 'reindex_all'] as const;

/** `src/kb/db/models/enums.py:JobStatus`。 */
export const JOB_STATUSES = ['pending', 'running', 'succeeded', 'failed', 'canceled', 'rejected'] as const;

/** `src/kb/db/models/enums.py:PrincipalType`。`label` 一档的写端至今零生产者（`label_assignment` 无写者）。 */
export const PRINCIPAL_TYPES = ['user', 'department', 'label', 'everyone'] as const;

/**
 * `src/kb/services/acl/grants.py:GrantResult`，即授权写端回执的 `result`。
 *
 * 它不在 `enums.py`（不是库列，是一次写操作的**前态**分类），但界面按它分派话术，
 * 所以照同样纪律进对拍表。四值全是 200——`absent` 不是失败，别按错误渲染。
 */
export const GRANT_RESULTS = ['created', 'already', 'revoked', 'absent'] as const;

/** `src/kb/db/models/enums.py:KnowledgeBaseStatus`。归档库仍在列表里。 */
export const KB_STATUSES = ['active', 'archived'] as const;

/** `src/kb/db/models/enums.py:AclLevel`。 */
export const ACL_LEVELS = ['private', 'department', 'public'] as const;

/** `src/kb/db/models/enums.py:DocumentSource`。 */
export const DOCUMENT_SOURCES = ['upload', 'manual'] as const;

/** `src/kb/db/models/enums.py:ChunkKind`。 */
export const CHUNK_KINDS = ['text', 'table', 'code', 'list', 'image_caption'] as const;

/**
 * `src/kb/db/models/enums.py:MessageRole`。`done` 帧的 `role` 与历史消息行都取这里的值。
 *
 * **只有两枚**：拒答不是第三档 `role`，它落的仍是 `assistant` 行 + `refusal_reason`
 * （真值源 `services/qanswer/records.py` 的 `known` 集合）。界面上「这一条是答案但被中断」
 * 因此只能由 `refusal_reason` 判出，判 `role` 判不出来。
 */
export const MESSAGE_ROLES = ['user', 'assistant'] as const;

/**
 * `src/kb/db/models/enums.py:SessionChannel`。历史会话列表的 `channel` 取这里的值。
 *
 * 次序不是字典序而是**声明序**：MySQL 的 ENUM 落库存序号，`robot` 插在中间所以不能摘
 * （摘掉会把 `api` 从 2 挪成 1，已入库的会话读出来就成了 `robot`）。这条「看着能清其实不能清」
 * 与同文件的 `DocumentSource`（`robot` 在末尾，已摘）答案相反，两列放一起才是完整规矩。
 */
export const SESSION_CHANNELS = ['web', 'robot', 'api'] as const;

/** `src/kb/services/generation/outcome.py:RefusalReason`。不在 `enums.py`，故不受 DDL 约束。 */
export const REFUSAL_REASONS = ['no_relevant_sources', 'all_citations_dropped', 'context_overflow', 'model_exhausted', 'stream_aborted', 'tool_queries_unresolved'] as const;

/** `src/kb/services/generation/outcome.py:GenerationCode`，喂 `done` 帧的 `degraded_codes`。 */
export const DEGRADED_CODES = ['model_fallback', 'context_shrunk', 'citation_marker_dangling', 'tool_unavailable', 'tool_timed_out', 'tool_arguments_rejected', 'tool_output_truncated', 'duplicate_tool_call', 'steps_exhausted', 'business_data_simulated', 'facts_truncated', 'facts_dropped', 'kb_no_hits', 'kb_citations_dropped', 'history_dropped', 'history_truncated', 'mcp_server_unavailable'] as const;

/** `src/kb/services/retrieval/citations.py:DropReason`，喂 `POST /v1/search` 的 `data.dropped` 键。 */
export const DROP_REASONS = ['missing', 'tenant_mismatch', 'chunk_inactive', 'version_inactive', 'document_deleted', 'acl_revoked', 'text_drift', 'row_unreadable'] as const;

/** `src/kb/services/retrieval/query.py:DegradedReason`，喂 `POST /v1/search` 的 `data.degraded`。 */
export const SEARCH_DEGRADED_REASONS = ['dense_unavailable', 'sparse_unavailable', 'acl_dropped', 'rerank_unavailable', 'rerank_failed', 'rerank_trimmed', 'rerank_untrusted'] as const;

/** `src/kb/services/retrieval/query.py:RankSource`，即 `chunks[].source`。注意没有 `ChunkSource` 这个类型名。 */
export const RANK_SOURCES = ['fused', 'reranked'] as const;

/**
 * `src/kb/services/retrieval/trace.py:TraceStage`，即归因榜上那一档的名字（**到达序**）。
 *
 * 它与上一枚有两格重名而**不是同一族**：`RankSource` 说「这一块是被哪一步交回来的」（检索结果的
 * 出处），本族说「这一行名次属于哪个榜」（留痕的坐标）。两枚各有四档/两档、各自改名，
 * 合并的结果是归因表里那一列从此说不出「哪个榜」。
 *
 * **用途只是话术与配色，不是类型**：`api/qaTrace.ts:TraceStageRow.stage` 按 `string` 收——
 * 库里那一列是 `VARCHAR` 且读端对认不出的档名原样交出（迁移 0008 的口径三），收窄会让第五档
 * 在类型层表达不出来。这一族与 `SESSION_CHANNELS` 同属「值域在册而界面仍要写兜底分支」。
 */
export const TRACE_STAGES = ['dense', 'sparse', 'fused', 'reranked'] as const;

/** `src/kb/api/stream.py:FRAME_NAMES`。帧名改名是双侧静默，所以预先登记 + 未知帧必须有声音。 */
export const SSE_FRAME_NAMES = ['meta', 'delta', 'done', 'error', 'ping'] as const;

/**
 * `src/kb/api/chat.py:ChatMode`（值域）。
 *
 * 真值源是一枚 `Literal`，不是 `Enum`——它与上一条同属「非枚举的真值源」，闸侧因此按
 * `get_args()` 现量而不抄字面量。用途只有一个：**发请求时能填哪几档**（控件选项由它派生）。
 * 「服务端下发的档位我认不认识」今天不走这里——`meta.chain` 的显示走 `shared/labels.ts`
 * 的宽进兜底（认不出就原样显示），那是另一条通路，别把两件事读成一件事。
 * **界面不许自己拼第三份档位串**（`api/chat.py` 里 `"fixed"` / `"agent"` 的裸字面串配额已用满）。
 */
export const CHAT_MODES = ['fixed', 'agent'] as const;

/**
 * `src/kb/api/chat.py:chat_stream` 形参 `mode` 的缺省值，与 `PYTHON_SCALARS["DEFAULT_CHAT_MODE"]`
 * 对拍（那张表读的是**函数签名**，不是 `chat.CHAT_MODE_FIXED` 常量）。
 *
 * 它必须待在这份文件里而不是页面里：控件总要一个初始值，写在页面里就是一枚没人对拍的档位字面串。
 * 值域对拍**不覆盖缺省值**——后端把默认翻向时，只有这一枚标量闸会红。
 */
export const DEFAULT_CHAT_MODE = 'fixed' as const;

/**
 * 全仓 `AppError.code`（按 `code = "..."` 抽取，闸扫 `src/kb` 下的全部 .py）。
 * 前端按它分派修复动作。
 *
 * 这行注释本来写的是 glob 形式 `src/kb/**` 加 `.py`，但那两个星号紧跟一个斜杠，
 * 在块注释里就是注释结束符，会把注释从中间关掉、剩下的半句被当成代码解析（当场 8 个语法错）。
 * 块注释里不要写 glob。
 */
export const BACKEND_ERROR_CODES = ['account_stopped', 'active_version_conflict', 'app_error', 'chunk_not_indexable', 'chunk_nothing_to_index', 'chunk_unstorable', 'chunk_write_state', 'conflict', 'csrf_check_failed', 'decode_failed', 'embedding_response_invalid', 'empty_parse_result', 'generation_unavailable', 'index_shape_error', 'invalid_credentials', 'ir_integrity_error', 'ir_unreadable', 'job_document_deleted', 'job_lease_lost', 'job_state', 'model_call_failed', 'not_found', 'object_not_found', 'parse_failed', 'payload_too_large', 'permission_denied', 'rate_limited', 'raw_integrity_error', 'rerank_response_invalid', 'retrieval_config_error', 'retrieval_error', 'retrieval_unavailable', 'session_expired', 'state_conflict', 'tool_failed', 'tool_response_invalid', 'unauthorized', 'unsupported_format', 'upstream_error', 'validation_failed', 'vector_write_state', 'vectorstore_schema_drift'] as const;

/* ENUM_CONTRACT_END */

export type UserRole = (typeof USER_ROLES)[number];
export type UserStatus = (typeof USER_STATUSES)[number];
export type VersionStatus = (typeof VERSION_STATUSES)[number];
export type JobKind = (typeof JOB_KINDS)[number];
export type JobStatus = (typeof JOB_STATUSES)[number];
export type PrincipalType = (typeof PRINCIPAL_TYPES)[number];
export type GrantResult = (typeof GRANT_RESULTS)[number];
export type KbStatus = (typeof KB_STATUSES)[number];
export type RefusalReason = (typeof REFUSAL_REASONS)[number];
export type RankSource = (typeof RANK_SOURCES)[number];
export type SseFrameName = (typeof SSE_FRAME_NAMES)[number];
export type ChatMode = (typeof CHAT_MODES)[number];
export type BackendErrorCode = (typeof BACKEND_ERROR_CODES)[number];

/**
 * `http_error` 与 `internal_error` 不在上面那串里：它们由异常处理器直接传给
 * `error_envelope()`，不走 `AppError.code` 类属性，因此抽不到。列在这里是为了「认识的码」
 * 这个集合完整，闸不覆盖这两枚（对拍只证 42 枚类属性族）。
 */
export const HANDLER_ERROR_CODES = ['http_error', 'internal_error'] as const;

/** 认识的码集合 = 类属性族 + 处理器字面量。未知码一律走兜底话术而不是崩。 */
export const KNOWN_ERROR_CODES: ReadonlySet<string> = new Set<string>([
  ...BACKEND_ERROR_CODES,
  ...HANDLER_ERROR_CODES,
]);

/**
 * 后端可能下发枚举外值的字段，一律按「宽进严出」处理。
 *
 * 规矩 11 那一档：真 MySQL 把 ENUM 成员外的值静默折成**空串**，SQLite 则在行加载期抛
 * `LookupError`。所以前端拿到 `''` 或一个没登记的串都是现实可能，判「是否在放行集里」
 * 而不是判「是不是 null」。
 */
export function isKnown<T extends string>(pool: readonly T[], value: unknown): value is T {
  return typeof value === 'string' && (pool as readonly string[]).includes(value);
}
