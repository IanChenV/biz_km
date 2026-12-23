// 一次问答的在线归因读端的应答（只在 DEV 下随 `fixtures.ts` 的应答表装载，装载条件见 `main.ts`）。
//
// 为什么另起一份而不并进 `fixtures.ts`：那一份今天 733 行，塞进来就撞本仓 800 行上限，
// 而这一族与知识库/作业/审计那些行没有共享结构（它按 `message_id` 挂，且是嵌套两层）。
// 先例是 `mcpResponses.ts`。**它仍在闸内**——`tests/test_frontend_stub_contract.py`
// 的应答扫描按 `dev/*.ts` 的 glob 派生，不点文件名；该文件名的下限另登记在同文件的
// `_ANSWER_TABLE_FLOOR`（glob 落空会静默少扫一份，而「少扫」读起来与「全绿」逐字同形）。
//
// 消费的端点：`GET /v1/qa/messages/{message_id}/trace`（假应答，不是真请求）。

import type { DevRequest, DevResponse } from '../api/client';
import { fail, ok } from './envelopes';
import { boardlessTrace, WORLD_QA_TRACES } from './traceWorld';
import { traceBody } from './projections';
// 消息行住在 `world.ts`（那一份世界持有者按域分文件，榜另起一份的理由见 `traceWorld.ts` 头注），
// 所以判「这条消息在不在世界上」要引它而不是在 `traceWorld` 里再抄一份 id 名单——
// 抄一份就是第二份真值源，改消息种子时只会改一处，而替身会安静地开始回 404。
import { WORLD_QA_MESSAGES } from './world';

/**
 * 归因榜那一枚读端。**只读，且只有一支**。
 *
 * 四件事决定了这里的形状，都不是业务而是「别说谎」：
 *
 * 1. **「消息存在而没有榜」回 200 + `stages: []`，不回 404**。真服务端把「压根没产榜」（问题行、
 *    智能体链、拒答）与「榜是空的」压成同一个形状——`docs/api.md` 那句「该同形」。
 *    替身若在此处补一发 404，页面那段「这一条没有可出示的榜」的文案就永远走不到
 *    （与 `respondAudit` 轨迹那一枚「空轨迹恒 200」同一条理由）。
 * 2. **判据只看 `message_id` 在不在世界上，不看 `role`**。后端刻意不判角色（否则「问题行 404 而
 *    答案行 200」本身就成了「这是问题还是答案」的读数），替身跟着判就把这条契约演反了。
 * 3. **四种读不到的事实同句「消息不存在」，替身也不区分**——区分就是在演一台存在性预言机
 *    （同 `respondQaHistory` 的会话那一支）。
 * 4. **零状态推进**：这张榜不随刷新改变，与 `respondMcp` 里「列表一次都不起子进程」同一族理由。
 *
 * 三档从界面上**走不到**，如实登记而不是硬演：
 * - **422**：路径里的坐标只来自已渲染的消息行（`row.message_id` 恒为正整数），没有任何输入框
 *   能把 `0` / 负数 / 非十进制 / 超 BIGINT 送进这一枚 URL；
 * - **404**：同上——世界里的消息行都在 `WORLD_QA_MESSAGES` 里，「查无此条」只能手发 fetch。
 *   这一支仍然写出来，是为了让「不在世界上」不至于无声地放行到真 fetch；
 * - **401 / 403**：替身的缝装在 `api/client.ts`，位置在身份层**之前**，所以「未登录」与
 *   「身份不在放行集」两档结构性不可达（与第 9 面那句 403 同一条天花板）。
 *   页面的失败分支因此只由「其它码」那一支演到，owner 谓词那一半只能等真栈。
 */
export function respondQaTrace(method: string, path: string, _request: DevRequest): DevResponse | null {
  if (method !== 'GET') {
    return null;
  }
  const trace = /^\/v1\/qa\/messages\/(\d+)\/trace$/.exec(path);
  if (trace === null) {
    return null;
  }
  const messageId = Number(trace[1]);
  if (!WORLD_QA_MESSAGES.some((row) => row.message_id === messageId)) {
    return fail(404, 'not_found', '消息不存在');
  }
  const reading = WORLD_QA_TRACES.find((row) => row.message_id === messageId);
  return ok(traceBody(reading ?? boardlessTrace(messageId)));
}
