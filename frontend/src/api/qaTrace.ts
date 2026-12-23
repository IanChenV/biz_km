// 一次问答的在线归因读端：`GET /v1/qa/messages/{message_id}/trace`。
// 契约在 `docs/api.md` 的同名小节，服务层口径在 `src/kb/services/qanswer/traces.py` 的模块头
// （七条），跨层那几条在 `rules/http-entry.md`「在线归因读端一族」。
//
// 五件决定了这里的形状：
//
// 1. **走 `requestJson` 而不是 `requestPage`**。本端点没有查询参数也没有分页——一屏的上界由
//    **写侧**的榜宽定死（四档各 `TRACE_WIDTH`），不由调用方挑。给它补一枚游标参数，页面就会
//    写出一段「翻页」的代码而真服务端把它整串忽略（`api/mcp.ts` 同一条理由）。
// 2. **`stage` 按 `string` 收，不收窄成 `TRACE_STAGES` 的联合**。库里那一列是 `VARCHAR` 而不是
//    ENUM（迁移 0008 的口径三），且读端对**认不出的档名原样交出**并排在已知档之后。收窄成联合
//    会让「第五档」在类型层根本表达不出来，于是界面写不出它唯一该做的那件事：照名字显示。
//    `TRACE_STAGES` 仍用在话术与配色上（`shared/labels.ts`），那份镜像由
//    `tests/test_frontend_contract.py` 对拍后端的 `TraceStage`。
// 3. **`request_id` 的 `null` 原样交出，不许折成空串**。它说的是「这一行落地时还没有那一列」
//    （迁移 0009 之前的历史行），翻成 `''` 就是无中生有（规矩 10）。页面那一格画「未记账」。
// 4. **`ordinal` 是本档内的名次、从 0 起，且档与档之间不可比**。读端不再排一次，界面也不许排
//    ——`dense` 的第 3 名与 `reranked` 的第 3 名没有换算关系，并排 display 成「名次」会把两件事
//    说成一件事。`kept` 取自答案的引用清单而不是检索层，所以「召回了而没进上下文」在这一列上
//    读得出来；那条不变式（凡 `kept` 必在 `reranked` 档里）是后端的闸，界面不重做判定。
// 5. **404 是一句「消息不存在」，四种事实共用**。界面因此不许把它渲染成「这条不是你的」——
//    那等于替后端补回它刻意抹掉的存在性。跨租户那一支**从本端点真打得到**且回 404 不是 403
//    （403 说的是身份没建立，404 说的是这条榜不归你，两句话不许合并）。
//
// 消费的端点：`GET /v1/qa/messages/{message_id}/trace`。

import { requestJson } from './client';

/** 榜上一个名次元素，固定三格。 */
export interface TraceEntryRow {
  /** 本档内的名次，**从 0 起**；到达序，不是分数序。 */
  ordinal: number;
  /** 块的 id。**只有 id 与名次，没有标题也没有正文**——正文走引用回查那条已在权限闸后的通路。 */
  chunk_id: number;
  /** 这一块最终进了提示词（取自引用清单，不是检索层）。 */
  kept: boolean;
}

/** 一档榜，固定三格。 */
export interface TraceStageRow {
  /** `dense` / `sparse` / `fused` / `reranked` 之一，**脏值原样交出**（本列是 VARCHAR，无折叠）。 */
  stage: string;
  /**
   * 这一档是否被榜宽截掉过。归因话术的分界全在这一格：`true` 时只能说「不在前 N 名」，
   * 不能说「没被召回」——两句话指向不同的旋钮（`TRACE_WIDTH` 与 `CANDIDATE_WIDTH` 不共用）。
   */
  truncated: boolean;
  /** 按 `ordinal` 升序。空档不产出，所以这一串非空当且仅当库里真有行。 */
  entries: TraceEntryRow[];
}

/** `data` 三格。 */
export interface TraceReadingBody {
  /** 回显路径里那一枚坐标，与 `done` 帧的 `message_id` 同值。 */
  message_id: number;
  /** `null` 画成「未记账」，不是空串、不是 0。 */
  request_id: string | null;
  /**
   * 四档榜，按**到达序**（`dense → sparse → fused → reranked`，不是字母序）。
   * 缺档不补空档：补一个空档等于宣称「这一档跑过而里面一个都没有」。
   * 空串**同时**说「没有榜」（智能体链压根不产榜）与「榜是空的」——那两件事在库里不可区分，
   * 分得开的那一格在 `refusal_reason` 上，所以界面只许说「这一条没有可出示的榜」。
   */
  stages: TraceStageRow[];
}

/**
 * 读某一条消息的四档名次榜。
 *
 * **归属只从服务端身份来**：查询串里没有 `owner_id`，也不许在界面上拼一个上去。读不到的四种
 * 事实（坐标不存在 / 跨租户 / 是别人的 / 归属被级联抹平）在后端并成同一句 404，这里原样抛
 * `ApiError` 交调用方分派——**四种下场分开渲染是页面的事，不是这一枚函数的话**。
 */
export async function readMessageTrace(messageId: number): Promise<TraceReadingBody> {
  return requestJson<TraceReadingBody>('GET', `/v1/qa/messages/${messageId}/trace`);
}
