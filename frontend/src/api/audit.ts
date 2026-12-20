// 审计账的两枚只读端点。契约记录在 `docs/api.md` 的「GET /v1/audit」与
// 「GET /v1/audit/requests/{request_id}」两节，模块口径在 `rules/http-entry.md`
// 「审计账的 HTTP 读端」一节，闸的口径在 `rules/acl.md`「第六枚角色闸与审计账的读端」一节。
//
// 四件事决定了这里的形状：
// 1. **两枚端点方向相反**：列表是 `before_id` DESC（最新在前），轨迹是 `after_id` ASC
//    （早 → 晚）。它们与 `api/qaSessions.ts` 那一对是同一族形状（`rules/web.md` 游标那一格），
//    顺手合并封装的结果是把方向搞丢，而搞丢方向在界面上不红，只是翻页翻不对。
// 2. **停不停只判 `has_more`，绝不判游标是否为 null**：后端契约是「空页 ⇒ null，非空页 ⇒ 本页
//    末项，**末页也给数**」，拿 null 当停止条件会让恰好整页的末页多发一发空请求。
// 3. **本面没有枚举列**（`audit_log` 全是整型 / 串 / JSON），所以规矩 11 那一族在这里没有载体，
//    `api/enums.ts` 也没有对应镜像——**别为「动作名」补一份枚举表**：后端刻意没有注册表
//    （未知动作名照样 200 空页），界面先抄一份就是把一份没有真值源的名单画成事实。
// 4. **`request_id` 是串坐标不是主键**，所以详情页不吃 `parseRouteId` 那一族整数判定；
//    它的合法性只有长度与「至少一个非空白字符」，越界在真服务端是 422 而不是 404。
//
// 消费的端点：`GET /v1/audit`、`GET /v1/audit/requests/{request_id}`。

import { requestPage } from './client';

/**
 * 两枚端点共用的行形状（同一枚 `_audit_row`，逐键显式渲染），固定十列。
 *
 * **没有 `tenant_id`**：租户由身份层决定而不是由响应回显，全仓没有一枚端点回它。
 * 排序键 = 游标键 = `audit_id`，而 `created_at` **只有秒精度**，所以这一列
 * 读作「写入次序的近似」而不是「时间序」——并发写下 id 序是拿到自增值的次序而非提交次序。
 */
export interface AuditRow {
  audit_id: number;
  /**
   * 干这件事的人。**`user` 行被硬删时该列被级联抹平**，于是「谁干的」查无此人——
   * 那是一种事实而不是记录缺失，界面要说「此人已不在名册」，不许说「记录缺失」。
   */
  actor_id: number | null;
  /**
   * 关联到日志、也关联到轨迹页的那枚串。**为 `null` 的行没有轨迹页**
   * （SQL 里 `request_id = X` 永远匹配不到 NULL），所以那一行不许渲染跳转。
   */
  request_id: string | null;
  /** 动作名。两族写者各写各的串，**没有注册表**，认不出就原样显示。 */
  action: string;
  /** 客体类型，今天在册的是 `session` 与 `tool`；取值表不是放行集。 */
  target_type: string | null;
  /** 客体坐标，**是串不是整数**，含义由 `target_type` 决定（`tool` 那一族放的是工具名）。 */
  target_id: string | null;
  /**
   * 那一格的账。**读不出对象时后端交 `null` 而不是 `{}`**——`{}` 说「确实一项都没有」，
   * `null` 说「这一格读不出」，两件事不许互相顶替。
   *
   * 值按 `unknown` 收：列是 JSON，两族写者各写各的键，而**读端不重做脱敏**（遮罩做在写入那一刻）。
   * 工具账那六键的窄读住在 `features/audit/toolTrace.ts`，不在这里断言。
   */
  detail: Record<string, unknown> | null;
  /** 来源地址。今天只有登录那一族写它，工具轨迹那一族交 `null`。 */
  ip: string | null;
  user_agent: string | null;
  /** naive UTC ISO，**无 `Z` 也不带偏移**。渲染只许走 `api/time.ts` 那一根管子。 */
  created_at: string;
}

/** `GET /v1/audit` 的 `data` 键。两枚端点同名，但**游标键不同**（见各自 meta）。 */
export interface AuditPage {
  entries: AuditRow[];
}

/** 轨迹页大小与列表页大小同数；上界不抄第二份（越界是 422，不是夹取）。 */
const AUDIT_PAGE_SIZE = 100;

/**
 * 列**本租户**的审计账，`audit_id` **降序**。
 *
 * 与问答历史那族相反：这一族不是「只读自己」，而是同租户内**跨人**的合规回看
 * （谓词只有 `tenant_id` 一列）。所以三个筛选参数里 `actorId` 是**过滤坐标**而不是身份声明，
 * 「用它看某人做过什么」正是本端点的用途。
 */
export async function listAuditLog(args: {
  pageSize?: number;
  beforeId?: number | null;
  action?: string | null;
  targetType?: string | null;
  actorId?: number | null;
}): Promise<{ rows: AuditRow[]; hasMore: boolean; nextBeforeId: number | null }> {
  const { data, meta } = await requestPage<AuditPage>('GET', '/v1/audit', {
    query: {
      page_size: args.pageSize ?? AUDIT_PAGE_SIZE,
      before_id: args.beforeId,
      action: args.action,
      target_type: args.targetType,
      actor_id: args.actorId,
    },
  });
  return {
    rows: data.entries,
    hasMore: meta.has_more ?? false,
    nextBeforeId: meta.next_before_id ?? null,
  };
}

/**
 * 读**一次请求**留下的全部审计行，`audit_id` **升序**（早 → 晚）。
 *
 * **不筛 `action`，所以两族账一起回**（登录那一族与工具轨迹那一族共用 `request_id` 这一列）——
 * 同页出现是「同一次请求的两面」，不是脏数据。
 *
 * **空轨迹是 200 + `[]`，不是 404**：三种成因（这次走的是固定管线、`request_id` 落成了 NULL、
 * 客户端编的 id）在库里不可区分，所以界面只能说「这一次没有可出示的审计行」，
 * **不得暗示那个 id 无效**。
 */
export async function readAuditTrail(args: {
  requestId: string;
  pageSize?: number;
  afterId?: number | null;
}): Promise<{ rows: AuditRow[]; hasMore: boolean; nextAfterId: number | null }> {
  const { data, meta } = await requestPage<AuditPage>(
    'GET',
    `/v1/audit/requests/${encodeURIComponent(args.requestId)}`,
    { query: { page_size: args.pageSize ?? AUDIT_PAGE_SIZE, after_id: args.afterId } },
  );
  return {
    rows: data.entries,
    hasMore: meta.has_more ?? false,
    nextAfterId: meta.next_after_id ?? null,
  };
}
