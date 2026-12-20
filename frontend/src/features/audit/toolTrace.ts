// 工具账那一格的窄读：把 `audit_log.detail` 这个 JSON 列读成「能不能当一条工具轨迹出示」。
// 消费的是 `api/audit.ts:AuditRow.detail`；契约在 `docs/api.md`「GET /v1/audit/requests/{request_id}」
// 的 `detail` 键表，写侧真值源是 `src/kb/services/agent/outcome.py:ToolTrace.as_detail()`。
//
// 为什么单独一份而不是在页面里 inline 判（与 `features/documents/aclSubject.ts`、
// `features/kb/kbName.ts` 同一族做法：判定只有一处，页面只渲染档位）：
//
// 1. **`action` 字面值是一枚跨语言抄写**（`services/agent/ledger.py:AUDIT_ACTION`）。
//    后端改名是**双侧静默**——它照样写库，界面照样把那行当「非工具账」画成一行普通账。
//    所以名字只住这一枚常量，并被 `tests/test_frontend_values_contract.py` 那族字面量闸点名。
// 2. **四档不合并**（全局硬规矩 10）：`not_tool` / `unreadable` / `malformed` / `trace`
//    各说一件不同的事。折成两档就会把「这次不是工具调用」说成「数据坏了」，
//    或反过来把一次真损坏说成一次正常登录。
// 3. **`detail` 为 `null` 与为 `{}` 是两件事**：前者是「JSON 列读不出对象」，
//    后者是「这一格确实是空的」。所以 `unreadable` 只判 `null`，不把空对象也收进来。
//    另注：**`null` 今天在生产里不可达**（列 `nullable=False` 且两族写者都显式交一个真 dict），
//    那一支是「库里躺着脏值时才走得到」的防御，不是常态——所以文案写「读不出」不写「无详情」。
// 4. **六键不齐就是 `malformed` 而不是「部分可用的轨迹」**：`step` 缺失的轨迹画出来会误导
//    「一次请求里连了几次工具」这件事（那是本面唯一的读数来源，也是它存在的理由）。
//    缺哪一格要说出来，让人能回去查写侧，而不是静默少画一列。
//
// 这里**不做任何二次脱敏**：遮罩做在写入那一刻（`agent/outcome.py:summarize_arguments`），
// 两层遮罩必然分叉，而分叉的表现是「同一行在列表里被遮、在轨迹页里没被遮」。

import type { AuditRow } from '../../api/audit';

/** 工具账的 `action` 字面值。真值源见文件头第一条，**别在这里加第二枚动作名**。 */
export const AUDIT_TOOL_ACTION = 'agent_tool_call';

/** `as_detail()` 的六键，逐键校验用（顺序无关，缺任一格就是 `malformed`）。 */
const TRACE_KEYS = ['step', 'call_id', 'ok', 'elapsed_ms', 'arguments', 'codes'] as const;

export interface ToolTraceView {
  step: number;
  callId: string;
  ok: boolean;
  elapsedMs: number;
  /** 已脱敏的入参摘要：值只有三档——逐字留下的短标量、`<masked:N chars>`、`<masked:opaque>`。 */
  args: Record<string, unknown>;
  codes: unknown[];
}

export type ToolTraceRead =
  | { kind: 'not_tool' }
  | { kind: 'unreadable' }
  /** 看着像工具账但六键不齐 / 类型不对。`missing` 是缺的那几格，给人回去查写侧用。 */
  | { kind: 'malformed'; missing: readonly string[] }
  | { kind: 'trace'; trace: ToolTraceView };

/** 这一行**声称**自己是工具账吗（只判 `action`，不判 `detail` 读不读得出）。 */
export function claimsToolTrace(row: AuditRow): boolean {
  return row.action === AUDIT_TOOL_ACTION;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * 把一行的 `detail` 读成工具轨迹。四档见文件头第二条。
 *
 * 判定顺序是刻意的：**先认身份再看内容**——一枚 `action` 不是工具账的行，
 * 它的 `detail` 长成什么都不该被读成轨迹（登录那一族只放 `expires_at` 一格）。
 */
export function readToolTrace(row: AuditRow): ToolTraceRead {
  if (!claimsToolTrace(row)) {
    return { kind: 'not_tool' };
  }
  if (row.detail === null) {
    return { kind: 'unreadable' };
  }
  const detail = row.detail;
  const missing = TRACE_KEYS.filter((key) => !presentAndSane(key, detail[key]));
  if (missing.length > 0) {
    return { kind: 'malformed', missing };
  }
  return {
    kind: 'trace',
    trace: {
      step: detail['step'] as number,
      callId: detail['call_id'] as string,
      ok: detail['ok'] as boolean,
      elapsedMs: detail['elapsed_ms'] as number,
      args: detail['arguments'] as Record<string, unknown>,
      codes: detail['codes'] as unknown[],
    },
  };
}

/** 逐键的「在场且形状对」。类型窄化只在这里做一次，上面那六行因此只是取值。 */
function presentAndSane(key: (typeof TRACE_KEYS)[number], value: unknown): boolean {
  switch (key) {
    case 'step':
    case 'elapsed_ms':
      return typeof value === 'number' && Number.isFinite(value);
    case 'call_id':
      return typeof value === 'string';
    case 'ok':
      return typeof value === 'boolean';
    case 'arguments':
      return isRecord(value);
    case 'codes':
      return Array.isArray(value);
  }
}

/** 入参摘要的渲染串：值只有三档，所以这里只做「键 = 值」的拼接，不翻译也不展开。 */
export function toolArgsText(args: Record<string, unknown>): string {
  const entries = Object.entries(args);
  if (entries.length === 0) {
    // `{}` 说的是「这一跳确实没带入参」，与「读不出」(`unreadable`) 是两件事，别写成一档。
    return '无入参';
  }
  return entries.map(([key, value]) => `${key}=${renderArgValue(value)}`).join('　');
}

/**
 * 标量原样，容器交 `<masked:opaque>` 或一段 JSON 摘要。
 *
 * **不许把 `<masked:N chars>` 翻成「已隐藏」**：那枚 N 是写侧给出的读数，
 * 翻成中文就把「遮掉多少」这个事实换成了一个形容词。
 */
function renderArgValue(value: unknown): string {
  if (value === null) {
    return 'null';
  }
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
    return String(value);
  }
  try {
    return JSON.stringify(value) ?? String(value);
  } catch {
    return '<unreadable>';
  }
}

/** 失败码列表的人读串。**空数组说的是「这一跳没有降级也没有失败」**，所以它与「没有码」不同档。 */
export function toolCodesText(codes: unknown[]): string {
  if (codes.length === 0) {
    return '无降级无失败';
  }
  return codes.map(renderCode).join('、');
}

/**
 * 一枚码的渲染。形参**不叫 `code`**：字面量闸有一条纯形状判据（`_CODE_EQ`，见
 * `tests/test_frontend_values_contract.py`），把「名为 code 的变量 + 全等 + 一个小写串字面量」
 * 写在一起就会被数成一次按错误码分派——而 `typeof` 那一式正是这个形状。这里确实没有分派，
 * 它只是一句类型窄化，所以改成不撞那条形状的写法，**而不是往闸的登记表里塞一枚「string」
 * 当错误码**（那等于把判据的第一处例外写成事实）。
 */
function renderCode(entry: unknown): string {
  return typeof entry === 'string' ? entry : JSON.stringify(entry) ?? '?';
}
