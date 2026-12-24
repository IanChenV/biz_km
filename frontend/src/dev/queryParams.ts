/**
 * 替身**在查询串上抄的那一份后端判定形状**：每枚端点的整数坐标表，加上表里用到的页大小常数。
 *
 * 为什么单独立一份（2026-12-24 格 49）：这些区间住在 `src/kb/api/*.py` 的 `Query(ge=…, le=…)`
 * 里，替身必须在离线时复现同一个判定，就只能抄第二份（浏览器读不到 `src/`）。抄件有两个各不相
 * 干的漂移方向，因此各有独立一道闸——
 *
 * 1. **数字漂了**：后端把上界从 500 改成 200，而这里没跟。由
 *    `tests/test_frontend_stub_limits.py` 按 `(文件, 常量名)` 逐枚钉到 `src/` 的符号上。
 * 2. **「谁用哪个区间」漂了**：表里漏了一枚坐标、给错了端点、或把下界写成 1 而后端是 `ge=0`。
 *    这一类**没有数字可拍**，由 `tests/test_frontend_stub_verdicts.py` 与
 *    `create_app().openapi()` 的 `parameters[]` 逐端点对拍。
 *
 * 判据与后端同一条这件事住在 `queryShape.ts`；本文件只回答「每一枚端点各是什么区间」。
 * **别把这些数引出 `dev/` 之外**，页面一律不读它们：上界一类数字在界面侧的正确形状是
 * 「照实发出去，让服务端说 422」（`rules/web.md`「上限一类数字要按「谁抄」分三档」档 2）。
 *
 * 表内按后端签名里整数坐标的**声明序**写，顺序是承重的不是风格：一次请求里同时坏掉两枚时，
 * 真服务端交回的是**全部**越界字段且按声明序（2026-12-24 本机实测：`?page_size=0&before_id=-3`
 * ⇒ 一枚 422 两条 `problems`），早退写法只会交出第一条。逐枚读数在两份量具里，成对跑：
 * `docs/progress/tools/stub-verdicts/backend_shapes.py` 读**后端**那一头（挂真 `create_app()`），
 * `docs/progress/tools/stub-verdicts/stub_verdicts.mjs` 读**替身**那一头（真跑 `respond()` 缝）。
 * 表里的 `name` 是查询串的键；进 `problems[].field` 时由 `readInts` 前缀 `query.`——后端那格
 * 是 pydantic 的 **loc 串**而不是字段名（实测 `query.page_size` / `path.request_id` / `body.name`）。
 * **查询串与路径这两档从来不带裸名**。体那一档有一格例外要认：恰好一枚体字段且未嵌入时
 * FastAPI 直接写 loc `("body",)`（实测 `PUT /v1/users/{user_id}/departments`），机制与全量
 * 例外名单在 `fixtures.ts` 的 `bodyShape` 文件头——**别把「带前缀」推广成「一定还有第二段」**。
 *
 * **一格已知不同形**：`/v1/audit` 的签名把整数与串过滤器交替声明
 * （`page_size` → `before_id` → `action` → `target_type` → `actor_id`），而替身分两族读
 * （整数走 `readInts`，两枚串过滤器留在 handler 里），于是一次请求同时坏掉一串一整数时
 * **交回的字段集相同而次序不同**。不修的理由：这一格只有把一枚串坐标与一枚整数坐标同时写坏在
 * 一次请求里才看得见（手改 URL 的形状），而为了排次序把串过滤器也塞进整数坐标表，会让表的判据从
 * 「区间」扩成「两种值域」——`parameters[]` 那份真值读得出区间，读不出我们的自造短码集。
 *
 * `ROSTER_PARAMS` 被两枚端点共用（`GET /v1/users` 与 `GET /v1/departments` 的后端声明逐字同形），
 * 这不是省事——**两枚端点本就同源**，分成两份反而是两个真值来源。
 */

import type { IntSpec } from './queryShape';

/** 四组读端各有一套页大小，**同名不同源**：改一处只该断它自己那一行。 */
export const DOCUMENTS_PAGE_SIZE_DEFAULT = 20;
export const DOCUMENTS_PAGE_SIZE_MAX = 100;
export const KB_PAGE_SIZE_DEFAULT = 100;
export const KB_PAGE_SIZE_MAX = 500;
export const ROSTER_PAGE_SIZE_DEFAULT = 100;
export const ROSTER_PAGE_SIZE_MAX = 500;
export const QA_PAGE_SIZE_DEFAULT = 100;
export const QA_PAGE_SIZE_MAX = 500;

/**
 * 审计两枚读端的分页边界，真值在 `src/kb/api/audit.py`（`_PAGE_SIZE_DEFAULT` / `_PAGE_SIZE_MAX`）。
 * 它与上面那几枚同值而**不合并**：跨族共用一枚常量，下一次「审计页想放宽」就会顺手改掉问答历史的
 * 成本项（后端那两份也是分开的，见 `api/audit.py` 模块头第一条）。对外读数在 `docs/api.md`
 * 的「GET /v1/audit」两节。
 */
export const AUDIT_PAGE_SIZE_DEFAULT = 100;
export const AUDIT_PAGE_SIZE_MAX = 500;

export const KB_LIST_PARAMS: readonly IntSpec[] = [
  { name: 'page_size', min: 1, max: KB_PAGE_SIZE_MAX, fallback: KB_PAGE_SIZE_DEFAULT, reason: 'out_of_range' },
  { name: 'after_id', min: 1, reason: 'not_a_positive_integer' },
];
export const DOCUMENTS_LIST_PARAMS: readonly IntSpec[] = [
  { name: 'page_size', min: 1, max: DOCUMENTS_PAGE_SIZE_MAX, fallback: DOCUMENTS_PAGE_SIZE_DEFAULT, reason: 'out_of_range' },
  { name: 'before_id', min: 1, reason: 'not_a_positive_integer' },
  { name: 'kb_id', min: 1, reason: 'not_a_positive_integer' },
];
export const ROSTER_PARAMS: readonly IntSpec[] = [
  { name: 'page_size', min: 1, max: ROSTER_PAGE_SIZE_MAX, fallback: ROSTER_PAGE_SIZE_DEFAULT, reason: 'out_of_range' },
  { name: 'after_id', min: 1, reason: 'not_a_positive_integer' },
];
export const QA_SESSION_PARAMS: readonly IntSpec[] = [
  { name: 'page_size', min: 1, max: QA_PAGE_SIZE_MAX, fallback: QA_PAGE_SIZE_DEFAULT, reason: 'out_of_range' },
  { name: 'before_id', min: 1, reason: 'not_a_positive_integer' },
];
export const QA_MESSAGE_PARAMS: readonly IntSpec[] = [
  { name: 'page_size', min: 1, max: QA_PAGE_SIZE_MAX, fallback: QA_PAGE_SIZE_DEFAULT, reason: 'out_of_range' },
  // 下界 0 而不是 1：`ordinal` 从 0 起，`after_ordinal=0` 是一枚合法游标位（后端 `ge=0` 是这一族的破例）。
  { name: 'after_ordinal', min: 0, reason: 'not_an_integer' },
];
export const AUDIT_LIST_PARAMS: readonly IntSpec[] = [
  { name: 'page_size', min: 1, max: AUDIT_PAGE_SIZE_MAX, fallback: AUDIT_PAGE_SIZE_DEFAULT, reason: 'out_of_range' },
  { name: 'before_id', min: 1, reason: 'not_a_positive_integer' },
  { name: 'actor_id', min: 1, reason: 'not_a_positive_integer' },
];
export const AUDIT_TRAIL_PARAMS: readonly IntSpec[] = [
  { name: 'page_size', min: 1, max: AUDIT_PAGE_SIZE_MAX, fallback: AUDIT_PAGE_SIZE_DEFAULT, reason: 'out_of_range' },
  { name: 'after_id', min: 1, reason: 'not_a_positive_integer' },
];
