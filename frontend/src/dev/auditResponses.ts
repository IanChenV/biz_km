// 审计账两枚读端的应答（只在 DEV 下随 `fixtures.ts` 的应答表装载，装载条件见 `main.ts`）。
//
// 为什么另起一份：`fixtures.ts` 那一份今天越过本仓 800 行上限，而审计这一族与知识库/文档/名册
// 那些行没有共享结构（它的两枚端点**方向相反**，且带两枚自造值域的串过滤器）。先例是
// `mcpResponses.ts` 与 `traceResponses.ts`。**它仍在闸内**——
// `tests/test_frontend_stub_contract.py` 的应答扫描按 `dev/*.ts` 的 glob 派生，不点文件名；
// 该文件名的下限另登记在同文件的 `_ANSWER_TABLE_FLOOR`（glob 落空会静默少扫一份，而「少扫」
// 读起来与「全绿」逐字同形）。

import type { DevRequest, DevResponse } from '../api/client';
import { invalid, ok } from './envelopes';
import { lastId } from './pageCursor';
import { AUDIT_LIST_PARAMS, AUDIT_TRAIL_PARAMS } from './queryParams';
import { readInts } from './queryShape';
import {
  ascPageMeta,
  auditListBody,
  auditRow,
  descPageMeta,
  problemEntry,
} from './projections';
import { WORLD_AUDIT_ENTRIES } from './world';

/**
 * 审计两枚读端的**两枚串**边界，**是抄的第二份**：过滤器那枚串长在
 * `src/kb/db/models/audit.py`（`ACTION_MAX_LENGTH`），路径坐标那一枚在
 * `src/kb/services/agent/context.py`（`REQUEST_ID_MAX_CHARS`）——**两枚 64 同数不同源**，
 * 一次改列宽只该断它自己那一行，所以不许抽成一枚。对外读数在 `docs/api.md`
 * 的「GET /v1/audit」两节。分页那两枚不住在这里，在 `queryParams.ts`。
 *
 * 抄它只为让替身**不比后端宽松**。这两枚自 2026-12-24 起由 `tests/test_frontend_stub_limits.py`
 * 读，后端改了这里会红而不是静默变旧。
 */
const AUDIT_FILTER_MAX = 64;
const AUDIT_REQUEST_ID_MAX = 64;

/**
 * 审计账两枚读端。**只读**：这张表只追加，后端本轮交付的就是两枚 GET，替身不演写。
 *
 * 整数坐标按 `queryParams.ts` 的表读、越界回 422 而**不夹取**，与其余读端同一条形状
 * （2026-12-24 格 49 之前，这一支是全目录唯一回 422 的，另外四支写的是
 * `Math.max(1, Math.min(size, 上界))`——那种替身比后端宽松，页面里「按 422 提示改输入」那段
 * 分支在 DEV 永远走不到。夹取处现在由 `tests/test_frontend_stub_limits.py` 钉成零枚，
 * 新写一支当场红）。这一支另有三处与被翻过来的那些 handler 不同形，都是被契约逼出来的：
 *
 * 1. **空串与省略是两种输入**：省略 ⇒ 不过滤，空串 ⇒ 422。所以判定按 `undefined` 而不是按假值，
 *    顺手 `if (action)` 就会把「一条漏填的下拉框」演成「筛出了全部」——那正是后端分开两档的理由。
 * 2. **轨迹那一枚没有 404**：空轨迹恒 200 + `[]`（三种成因在库里不可区分，报 404 等于让界面
 *    说一句假话）。替身若在此处补一发 404，页面那段「不许暗示 id 无效」的文案就永远走不到。
 * 3. **下面那些 `reason` 是自造短码，不是后端那句话**：真服务端 422 的 `problems[].reason`
 *    取的是 pydantic 的整句 `msg`（`core/errors.py` 的 `_validation_error`），而应答表既有 handler
 *    一律写短码（`missing` / `too_long` / `pattern`）。这里**沿用既有写法**以免一支与另一支分叉，
 *    代价点名在 `docs/progress/p8-round2.md`「格 5-B」第 4 节与 `.claude/rules/web.md`
 *    「契约里挑出来的、界面最容易写歪的九格」第 3 格：页面只把它原样画出来，
 *    **谁按 `reason` 分支就是照着替身的自造值写真后端代码**。
 * 4. **`field` 反过来必须与后端逐字同形**，所以这里写的是 `query.action` / `path.request_id`
 *    而不是裸名：后端那一格取的是 pydantic 的 loc 串（`core/errors.py` 的 `_validation_error`
 *    写 `".".join(err["loc"])`），2026-12-24 由 `docs/progress/tools/stub-verdicts/backend_shapes.py`
 *    实测到 `query.` / `path.` / `body.` 三档前缀。与上面第 3 条**方向相反**，理由是
 *    **`field` 是被按键查的而不是被读的**——页面拿它建键表（`features/kb/KbForm.vue` 与
 *    `features/auth/LoginPage.vue`），名字差一枚前缀就是「那段显示在生产上永远不出现」，
 *    而 DEV 全绿。2026-12-24 本格正是这样量到两枚死键表的。
 *
 * 两枚端点**方向相反**（列表 DESC 吃 `before_id`，轨迹 ASC 吃 `after_id`），与问答历史同一族理由，
 * 所以分两支而不抽通用分页器。串坐标不做长度早退之外的一切归一化：**前导空白按原值匹配**，
 * 于是 `/v1/audit/requests/%20req-0f2c8a` 在真服务端是 200 空页，这里也是。
 *
 * **路径先认、坐标后判**（下面两支都是这个次序）：分派表是 first-match，整数坐标若在认路径之前
 * 就判，这一支会替后面每一支 handler 回答 422。2026-12-24 用
 * `docs/progress/tools/stub-verdicts/stub_verdicts.mjs` 真跑替身缝在 `respondRoster` 上量到过
 * 这一发的形状（`/v1/ops/metrics` 拿到的是名册表判出的 422 而不是「未覆盖」）。
 */
export function respondAudit(method: string, path: string, request: DevRequest): DevResponse | null {
  if (method !== 'GET') {
    return null;
  }
  const query = request.query ?? {};

  if (path === '/v1/audit') {
    const read = readInts(query, AUDIT_LIST_PARAMS);
    const issues = [...read.issues];
    // 等值过滤的三个串：**空串是 422，未知值是 200 空页**，两档都不折进「没填」。
    const action = query['action'];
    if (action !== undefined && !usableFilter(String(action))) {
      issues.push(problemEntry('query.action', filterIssue(String(action))));
    }
    const targetType = query['target_type'];
    if (targetType !== undefined && !usableFilter(String(targetType))) {
      issues.push(problemEntry('query.target_type', filterIssue(String(targetType))));
    }
    if (issues.length > 0) {
      return invalid(issues);
    }
    const size = read.required('page_size');
    const beforeId = read.value('before_id');
    const actorId = read.value('actor_id');
    const pool = WORLD_AUDIT_ENTRIES.filter(
      (row) => beforeId === null || row.audit_id < beforeId,
    )
      .filter((row) => action === undefined || row.action === String(action))
      .filter((row) => targetType === undefined || row.target_type === String(targetType))
      .filter((row) => actorId === null || row.actor_id === actorId)
      .sort((a, b) => b.audit_id - a.audit_id);
    const page = pool.slice(0, size);
    return ok(
      auditListBody(page.map(auditRow)),
      descPageMeta(pool.length > size, lastId(page, (row) => row.audit_id)),
    );
  }

  const trail = /^\/v1\/audit\/requests\/([^/?#]+)$/.exec(path);
  if (trail !== null) {
    // `?? ''` 不是补一个假值：捕获组在这条正则下不可能缺席（`+` 要求至少一格），
    // 但 `noUncheckedIndexedAccess` 不看正则——空串走的是下面「压根没给坐标」那一支，正是 422。
    const requestId = decodeURIComponent(trail[1] ?? '');
    const read = readInts(query, AUDIT_TRAIL_PARAMS);
    // 上界与「至少一个非空白字符」都住在 `api/audit.py` 的 `pattern`；这里只挡「压根没给坐标」。
    // 排在整数坐标**之前**：后端签名里 `request_id` 就在 `page_size` 前头，那条序是有主的。
    const pathIssue = requestId.trim() === '' || requestId.length > AUDIT_REQUEST_ID_MAX
      ? [problemEntry('path.request_id', requestId.trim() === '' ? 'blank' : 'too_long')]
      : [];
    const issues = [...pathIssue, ...read.issues];
    if (issues.length > 0) {
      return invalid(issues);
    }
    const size = read.required('page_size');
    const afterId = read.value('after_id');
    const pool = WORLD_AUDIT_ENTRIES.filter((row) => row.request_id === requestId)
      .filter((row) => afterId === null || row.audit_id > afterId)
      .sort((a, b) => a.audit_id - b.audit_id);
    const page = pool.slice(0, size);
    return ok(
      auditListBody(page.map(auditRow)),
      ascPageMeta(pool.length > size, lastId(page, (row) => row.audit_id)),
    );
  }
  return null;
}

/** 一枚过滤器串合不合法：非空且不超列宽。空串**不是**「不过滤」（后端刻意分开这两档）。 */
function usableFilter(raw: string): boolean {
  return raw !== '' && raw.length <= AUDIT_FILTER_MAX;
}

function filterIssue(raw: string): string {
  return raw === '' ? 'blank' : 'too_long';
}
