// 枚举 value → 界面话术。与 `api/enums.ts` 分开是有意的：后者要和 Python 侧对拍，
// 混进中文文案会让闸的正则去解析人的措辞。
//
// 未知值一律回原样串而不是「未知」——空串在真 MySQL 侧是「成员外的脏值被静默折进来」的
// 现量形状（规矩 11），把它显示成「未知」就抹掉了这条线索；显示成 `（空）` 才看得见。

function render(pool: Readonly<Record<string, string>>, value: string | null | undefined): string {
  if (value === null || value === undefined) {
    return '—';
  }
  if (value === '') {
    return '（空值）';
  }
  return pool[value] ?? value;
}

const VERSION_STATUS_LABELS: Readonly<Record<string, string>> = {
  pending: '待处理',
  parsing: '解析中',
  indexing: '入库中',
  ready: '可检索',
  failed: '失败',
  stale: '已过期',
};

const JOB_STATUS_LABELS: Readonly<Record<string, string>> = {
  pending: '排队中',
  running: '执行中',
  succeeded: '已完成',
  failed: '失败',
  canceled: '已取消',
  rejected: '被拒绝',
};

const JOB_KIND_LABELS: Readonly<Record<string, string>> = {
  parse: '解析',
  chunk: '切分',
  embed: '向量化',
  index: '写索引',
  acl_recompute: '权限重算',
  reindex_all: '全量重建',
};

const KB_STATUS_LABELS: Readonly<Record<string, string>> = {
  active: '启用',
  archived: '已归档',
};

// 来源两档是可数集合，写第三档之前要先回 `db/models/enums.py` 看 `DocumentSource`：
// `ROBOT` 已于 2026-12-15 整族摘除（`MANUAL` 现在是末尾值），这里多写一档就是给一个
// 读不到的值留中文，而真正的脏值反倒会原样漏出来——两者都看不出区别。
const DOCUMENT_SOURCE_LABELS: Readonly<Record<string, string>> = {
  upload: '导入文件',
  manual: '手工录入',
};

// 档位话术说的是「谁能看见」，不是枚举名的直译：`public` 在本系统里指全租户可见，
// 直译成「公开」会被读成「互联网可见」，而管理员正是拿这一格决定敢不敢放一份工资表进去。
const ACL_LEVEL_LABELS: Readonly<Record<string, string>> = {
  private: '仅所有者',
  department: '本部门',
  public: '全租户',
};

const PRINCIPAL_TYPE_LABELS: Readonly<Record<string, string>> = {
  user: '用户',
  department: '部门',
  label: '标签',
  everyone: '全员',
};

const REFUSAL_LABELS: Readonly<Record<string, string>> = {
  no_relevant_sources: '没有可引用的内容',
  all_citations_dropped: '候选全部被丢弃',
  context_overflow: '上下文超出上限',
  model_exhausted: '模型调用未成功',
  stream_aborted: '答案中途中断',
  tool_queries_unresolved: '工具检索未能定位内容',
};

const DEGRADED_CODE_LABELS: Readonly<Record<string, string>> = {
  model_fallback: '换了备用模型',
  context_shrunk: '压缩了上下文',
  citation_marker_dangling: '有角标落空',
  tool_unavailable: '工具不可用',
  // 与上一档不合并的理由在 `src/kb/services/generation/outcome.py`：前者说「上游回了个错」，
  // 后者说「上游没回，我们不等了」——处置人一个查网关日志、一个调 AGENT_TOOL_TIMEOUT_SECONDS。
  tool_timed_out: '工具查询超时',
  tool_arguments_rejected: '工具入参被拒',
  tool_output_truncated: '工具输出被截断',
  duplicate_tool_call: '重复调用已合并',
  steps_exhausted: '步数用尽',
  business_data_simulated: '示例数据',
  facts_truncated: '事实被截断',
  facts_dropped: '事实被丢弃',
  kb_no_hits: '知识库无命中',
  kb_citations_dropped: '知识库引用被丢弃',
  // 两档不合并的理由在 `services/generation/outcome.py`：前者说「一个字都没带进提示」，
  // 后者说「带了一半」，前者该加轮数/预算，后者该改截半额度——处置动作相反。
  history_dropped: '上文一轮都没带入',
  history_truncated: '上文被截了一半',
  // 与 tool_unavailable 不合并的理由在 `src/kb/services/generation/outcome.py`：
  // 那说的是「接上了而上游报错」，这说的是「压根没接上」——处置人一个查网关、一个查配置。
  mcp_server_unavailable: 'MCP 服务未接入',
};

const SEARCH_DEGRADED_LABELS: Readonly<Record<string, string>> = {
  dense_unavailable: '向量路不可用',
  sparse_unavailable: '关键词路不可用',
  acl_dropped: '权限过滤有丢弃',
  rerank_unavailable: '重排未启用',
  rerank_failed: '重排调用失败',
  rerank_trimmed: '重排收窄了候选',
  rerank_untrusted: '重排结果未被采信',
};

// 归因榜的四档，**按到达序写**（不是字母序）：界面就按这份顺序问「它掉在哪一档」，
// 表序与后端 `TraceStage` 的声明序同向，读的人不必自己在心里排一遍。
// 词要说得出「这一步在干什么」而不是抄英文档名——拿这榜的人是想知道「该动哪个旋钮」的人，
// 而四个旋钮分别住在召回宽、融合、重排、榜宽上（`api/qaTrace.ts` 第 4 条）。
// 与 `SEARCH_DEGRADED_LABELS` 不合并：那一族说的是「哪一路没跑成」，这一族说的是
// 「这一行的名次属于哪个榜」，同一格同时出现两族是允许的（榜在而检索带降级码）。
const TRACE_STAGE_LABELS: Readonly<Record<string, string>> = {
  dense: '向量召回',
  sparse: '关键词召回',
  fused: '融合后',
  reranked: '重排后',
};

const DROP_REASON_LABELS: Readonly<Record<string, string>> = {
  missing: '索引缺行',
  tenant_mismatch: '租户不符',
  chunk_inactive: '分块未激活',
  version_inactive: '版本未激活',
  document_deleted: '文档已删除',
  acl_revoked: '权限已收回',
  text_drift: '正文与索引不一致',
  row_unreadable: '行不可读',
};

// MCP 一台的结论四档。真值源是 `services/mcp/ledger.py:McpVerdict`（一枚 `Literal`，
// 与 `CHAT_MODE_LABELS` 同一写法：不走枚举类，因为**没有一行库表携带它**——账在进程内存里）。
// 四档不合并成「通 / 不通」两档：`unreachable` 的处置人是「那台进程还活着吗」，
// `gate_rejected` 的处置人是「`AGENT_MCP_ALLOWED_TOOLS` 里那一行写错了」，`never_probed`
// 压根没有处置动作（它说的是「这一栏还没发生过」）。三者混成一档，管理端就退化成
// 一个只会说「不行」的面板（全局硬规矩 10）。
// 第四档只由读端渲染、不由写入方发射，所以「账里只有前三档」这件事在界面上不可见——
// 也正因为它不可见，这一档**必须**有一句中文，否则后端发来的是原样串而读者无从知道
// 「never_probed」是不是一个错误。
const MCP_VERDICT_LABELS: Readonly<Record<string, string>> = {
  connected: '已接通',
  unreachable: '连不上',
  gate_rejected: '被工具闸挡下',
  never_probed: '还没测过',
};

/** 分块类型。引用列表标这一格，管理员据此判断「这段是从表格里来的还是正文里来的」。 */
const CHUNK_KIND_LABELS: Readonly<Record<string, string>> = {
  text: '正文',
  table: '表格',
  code: '代码',
  list: '列表',
  image_caption: '图注',
};

const ROLE_LABELS: Readonly<Record<string, string>> = {
  member: '成员',
  dept_admin: '部门管理员',
  kb_admin: '知识库管理员',
  auditor: '审计员',
  super_admin: '超级管理员',
};

const USER_STATUS_LABELS: Readonly<Record<string, string>> = {
  active: '正常',
  disabled: '已停用',
  left: '已离职',
};

// 三档里有 `robot`，而它**零生产者**（机器人入口随三家 IM 一起作废）。留着不是给它写话术，
// 是因为 `SessionChannel.ROBOT` 落在 `web, robot, api` 的中间、摘掉会把 `api` 的 ENUM 序号挪位
// （已入库的会话读出来就成了 `robot`）。所以这一档必须照样有一句，否则后端发来时无话可说。
const CHANNEL_LABELS: Readonly<Record<string, string>> = {
  web: '网页',
  robot: '机器人（已无入口）',
  api: '接口直连',
};

// 只有两档：拒答不是第三档 `role`，它落的仍是 `assistant` 行（见 `api/enums.ts:MESSAGE_ROLES`）。
// 少写一档看着没事，实际是「后端加一档时界面不表态」——那张对拍表会当场红，正是想要的。
const MESSAGE_ROLE_LABELS: Readonly<Record<string, string>> = {
  user: '我问',
  assistant: '答',
};

// 问答链路两档。同一份话术被**两处**用，那两处说的是两件事：
// 控件选项（`features/chat/ChatPage.vue`）是「这一轮**要**哪条链」，
// 回答的元信息格（`features/chat/AnswerDoneBlock.vue`）是「服务端回了**走了**哪条链」。
// 两处的中文词相同，因为它们指同一个东西的两种视角；**不许把它们合成一格**——
// 元信息那一格只许读 `meta.chain`，那一发不变量由
// `tests/test_frontend_values_contract.py:CHAIN_READ_SITES` 钉（回显客户端选择会让它红）。
// 两档不合并成「普通 / 高级」一类：用户据此判断该不该等更久、该找谁查工具轨迹，
// 而这两件事的处置人不同（规矩 10）。
const CHAT_MODE_LABELS: Readonly<Record<string, string>> = {
  fixed: '固定管线',
  agent: '智能体链',
};

export function channelLabel(value: string | null | undefined): string {
  return render(CHANNEL_LABELS, value);
}

export function messageRoleLabel(value: string | null | undefined): string {
  return render(MESSAGE_ROLE_LABELS, value);
}

/**
 * 问答链路的话术。入参可以是服务端写下的 `meta.chain`，也可以是控件里那一档
 * （两处同词，见上方表注）。
 *
 * **签名比同族其余八枚窄是刻意的**：其余几枚收 `string | null | undefined` 是因为它们读的
 * 那一格真可能缺席（详情行的可选列），而 `meta.chain` 在 `frameParser.ts` 里是非空 `string`——
 * 这里留可空就等于留一条「服务端没写也照样说得出口」的通路。写成 `string` 后，
 * 谁把 `answer.meta?.chain` 传进来会撞 `vue-tsc`，而那正是该撞的（缺席要在**调用处**判，
 * 不是在这枚译名函数里静默兜底）。
 */
export function chatModeLabel(value: string): string {
  return render(CHAT_MODE_LABELS, value);
}

export function versionStatusLabel(value: string | null | undefined): string {
  return render(VERSION_STATUS_LABELS, value);
}

export function jobStatusLabel(value: string | null | undefined): string {
  return render(JOB_STATUS_LABELS, value);
}

export function jobKindLabel(value: string | null | undefined): string {
  return render(JOB_KIND_LABELS, value);
}

export function kbStatusLabel(value: string | null | undefined): string {
  return render(KB_STATUS_LABELS, value);
}

export function documentSourceLabel(value: string | null | undefined): string {
  return render(DOCUMENT_SOURCE_LABELS, value);
}

export function aclLevelLabel(value: string | null | undefined): string {
  return render(ACL_LEVEL_LABELS, value);
}

export function principalTypeLabel(value: string | null | undefined): string {
  return render(PRINCIPAL_TYPE_LABELS, value);
}

export function refusalLabel(value: string | null | undefined): string {
  return render(REFUSAL_LABELS, value);
}

export function degradedCodeLabel(value: string): string {
  return render(DEGRADED_CODE_LABELS, value);
}

export function searchDegradedLabel(value: string): string {
  return render(SEARCH_DEGRADED_LABELS, value);
}

/**
 * 归因榜那一档的中文话术。入参**只收 `string`**，与同族里收可空的那几枚不同：
 * `stages[].stage` 在契约上非空（那一列是 `VARCHAR NOT NULL`），所以「缺席」要在**调用处**判，
 * 而不是在这里给一枚 `null` 兜底成「—」（与 `chatModeLabel` 同一取舍，理由写在那枚上）。
 * 认不出的档名走 `render` 的宽进兜底：原样显示，不折成「未知」——那是后端读端把库外写入
 * 原样交出时界面唯一该做的反应。
 */
export function traceStageLabel(value: string): string {
  return render(TRACE_STAGE_LABELS, value);
}

export function dropReasonLabel(value: string): string {
  return render(DROP_REASON_LABELS, value);
}

export function chunkKindLabel(value: string | null | undefined): string {
  return render(CHUNK_KIND_LABELS, value);
}

export function roleLabel(value: string | null | undefined): string {
  return render(ROLE_LABELS, value);
}

export function userStatusLabel(value: string | null | undefined): string {
  return render(USER_STATUS_LABELS, value);
}

/**
 * 一台 MCP 的结论话术。入参收可空是因为 `verdict` 在替身之外还有一条缺席通路：
 * 空串那一句**不能**说成「没测过」——那是真 MySQL 把 ENUM 外的值静默折成空串的现量形状
 * （全局硬规矩 11），`render()` 因此把它单独渲染成「（空值）」。
 */
export function mcpVerdictLabel(value: string | null | undefined): string {
  return render(MCP_VERDICT_LABELS, value);
}
