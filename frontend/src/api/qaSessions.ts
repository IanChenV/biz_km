// 问答历史的两枚只读端点。契约记录在 `docs/api.md` 的「GET /v1/qa-sessions」与
// 「GET /v1/qa-sessions/{session_id}/messages」两节，模块口径在 `rules/http-entry.md`
// 「问答历史读端一族」一节。
//
// 三件事决定了这里的形状：
// 1. **两枚游标不共用封装**。会话是 `before_id` DESC，消息是 `after_ordinal` ASC 且**序标键不是
//    id**。它们与文档列表、知识库列表一起构成三族方向不同的游标（`rules/web.md` 游标那一格），
//    顺手合并的结果是把方向搞丢——而搞丢方向在界面上不红，只是翻页翻不对。
// 2. **停不停只判 `has_more`，绝不判游标是否为 null**。后端契约是「空页 ⇒ null，非空页 ⇒ 本页末项，
//    末页也给数」，所以拿 null 当停止条件会让恰好整页的末页多发一发空请求。
// 3. **枚举列按 `string` 收**（规矩 11：真 MySQL 把成员外的值静默折成空串），与 `knowledgeBases.ts`
//    同一条理由。认不出的值原样显示，不折进最近的一档。
//
// 消费的端点：`GET /v1/qa-sessions`、`GET /v1/qa-sessions/{session_id}/messages`。

import { requestPage } from './client';
import type { Citation } from '../sse/frameParser';

/**
 * `GET /v1/qa-sessions` 的元素，固定八列。
 *
 * **没有 `message_count`**：计数是聚合，后端刻意不算（逐行现算会把一次浏览变成 N 条 `COUNT`），
 * 所以界面上「这一场有多少条」不显示，不是漏做。同理也不交 `total`——「共 N 场会话」渲染不出来。
 */
export interface QaSessionRow {
  session_id: number;
  /** 取自当轮第一条命中引用的文档标题，**可空**；没有命中就是 null，界面要能渲染空标题。 */
  title: string | null;
  /** `web` / `api` / `robot`。今天恒 `web`（`robot` 随三家 IM 入口作废、零生产者），仍按值分派。 */
  channel: string;
  profile_id: string | null;
  /** JSON 列读不出 list 时后端交 **`null` 而不是 `[]`**：`[]` 说「确实一个都没有」，两件事不许顶替。 */
  kb_ids: number[] | null;
  /** 今天恒 `false`（零写者把它改成 true）。读端**不筛**它——关闭只挡新写，不是删除。 */
  is_closed: boolean;
  /** naive UTC ISO，无 `Z`。排序键是 `session_id` 的降序，不是这两个时刻里的任何一个。 */
  created_at: string;
  last_message_at: string | null;
}

/**
 * `GET /v1/qa-sessions/{session_id}/messages` 的元素，固定十四列。
 *
 * 键集 = SSE `done` 帧的十二键 + `message_id` / `created_at`（对拍住在
 * `tests/test_api_qa_sessions.py::test_a_read_back_message_carries_exactly_the_done_frame_keys`）。
 * 那是裁决而不是巧合：同一轮问答在流里与库里必须是同一套键，界面才只有一种渲染输入。
 *
 * 这里**不 `extends DoneFrame`**：三格在本面要放宽成可空（用户行的 `model` / `requested_model`
 * 取列默认 null，JSON 两列读不出时交 null），而答案帧里它们非空。展开会把可空那一半抹掉，
 * 于是页面写出 `row.citations.length` 并在脏行上崩。
 */
export interface QaMessageRow {
  /** 消息行 id。**它不是游标**——游标键是 `ordinal`（会话内全序，也是 `meta` / `done` 用的坐标）。 */
  message_id: number;
  ordinal: number;
  /** `user` / `assistant` / `system` / `tool` / `refusal` 之一，**脏值原样交出**（本面零 409）。 */
  role: string;
  content: string;
  model: string | null;
  /** 与 `model` 并排是「降级不静默」的兑现：降级发生时两者不同。 */
  requested_model: string | null;
  is_degraded: boolean;
  /** 非空时 `content` 可能是半截真正文，界面要**同时**渲染中断标记与那半截正文。 */
  refusal_reason: string | null;
  degraded_codes: string[] | null;
  citations: Citation[] | null;
  /** null 显示成「未记账」而不是 0。 */
  tokens_input: number | null;
  tokens_output: number | null;
  latency_ms: number | null;
  created_at: string;
}

export interface QaSessionPage {
  sessions: QaSessionRow[];
}

export interface QaMessagePage {
  messages: QaMessageRow[];
}

/** 会话列表的页大小：与后端 `_PAGE_SIZE_DEFAULT` 同数（100）。**上界不抄第二份**——越界是 422。 */
const QA_PAGE_SIZE = 100;

/**
 * 列我自己的历史会话，`session_id` **降序**。
 *
 * 归属只从服务端身份来：查询串里没有 `owner_id` 这一格，也不许在界面上拼一个上去
 * （后端交付的就是「只读自己」，`super_admin` 与 `member` 拿到逐字相同的响应）。
 */
export async function listQaSessions(args: {
  pageSize?: number;
  beforeId?: number | null;
}): Promise<{ rows: QaSessionRow[]; hasMore: boolean; nextBeforeId: number | null }> {
  const { data, meta } = await requestPage<QaSessionPage>('GET', '/v1/qa-sessions', {
    query: { page_size: args.pageSize ?? QA_PAGE_SIZE, before_id: args.beforeId },
  });
  return {
    rows: data.sessions,
    hasMore: meta.has_more ?? false,
    nextBeforeId: meta.next_before_id ?? null,
  };
}

/**
 * 读某一场会话的一页消息，会话内 `ordinal` **升序**（旧 → 新）。
 *
 * **第一页是这场对话的开头**，不是最近几条——「跳到最新」要反向游标，后端未做（在册）。
 * `after_ordinal` 的下界是 0（`ordinal` 从 0 起），所以续翻直接把 `next_after_ordinal` 原样带回，
 * 不许在客户端加一或做「0 就当没传」的归一化：那是把合法游标位吃掉，症状是第二页永远读不到新行。
 */
export async function readQaMessages(args: {
  sessionId: number;
  pageSize?: number;
  afterOrdinal?: number | null;
}): Promise<{ rows: QaMessageRow[]; hasMore: boolean; nextAfterOrdinal: number | null }> {
  const { data, meta } = await requestPage<QaMessagePage>(
    'GET',
    `/v1/qa-sessions/${args.sessionId}/messages`,
    { query: { page_size: args.pageSize ?? QA_PAGE_SIZE, after_ordinal: args.afterOrdinal } },
  );
  return {
    rows: data.messages,
    hasMore: meta.has_more ?? false,
    nextAfterOrdinal: meta.next_after_ordinal ?? null,
  };
}
