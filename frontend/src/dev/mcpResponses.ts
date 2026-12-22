// MCP 管理端两枚的应答（只在 DEV 下随 `fixtures.ts` 的应答表装载，装载条件见 `main.ts`）。
//
// 为什么另起一份：`fixtures.ts` 越过本仓 800 行上限，而这一族自成一体（一台声明 + 两栏读数，
// 与知识库/作业/审计那些行没有共享结构）。键集仍然只住在 `projections.ts`——本文件只判定与推进。
// 它仍在闸内：`tests/test_frontend_stub_contract.py` 的应答扫描按 `dev/*.ts` 的 glob 派生。
//
// 消费的端点：`GET /v1/mcp/servers`、`POST /v1/mcp/servers/{server}/probe`（假应答，不是真请求）。

import type { DevRequest, DevResponse } from '../api/client';
import { fail, ok } from './envelopes';
import {
  DEV_MCP_LOCK_MESSAGE,
  DEV_MCP_PROBE_OUTCOME,
  DEV_MCP_SNAPSHOT_AT,
  DEV_MCP_UNASSIGNED_ROWS,
  mcpWorld,
} from './mcpWorld';
import { mcpServerRow, mcpServersBody } from './projections';

/**
 * MCP 管理端两枚。**这一族的状态推进全仓独一份**：它改的是「一台 MCP 的探针读数」，
 * 而那是进程级事实的替身，没有租户列、没有 id 坐标，所以按台名整行替换而不是按主键找行。
 *
 * 四件事决定了这里的形状，都不是业务而是「别说谎」：
 *
 * 1. **列表一次都不起子进程**——它只读 `mcpWorld`，与 `respondMisc` 里作业那一枚调
 *    `advanceJob` 不同形。列表推进账会把「刷新页面」变成一次花钱的上游调用，而那正是
 *    契约把探针拆成独立端点的全部理由。
 * 2. **失败的那三支碰不到世界**。`404` / `409` 一支都不写 `mcpWorld`：一次锁冲突说不上
 *    「这台不存在了」，把状态改动挂在校验之前就会演出一句假话。
 * 3. **判存先于判锁**，次序照 `services/mcp/reads.py:probe_declared_server`（闸 → 查存 → 锁
 *    → 子进程）。反过来就会替 DEV 造出一条后端没有的通路：未声明的名字拿到 409，
 *    等于允许用错误码二分配置里有哪几台。DEV 的闸恒过（`DEV_WHOAMI.role` 是 `super_admin`），
 *    所以「闸排在最前」这一档在替身层**演不出来**，只能等真栈。
 * 4. **成功只换 `probe` 栏**：`turn` 由对象展开原样带过去（同一份引用），于是「探针只写
 *    `probe`」这条在替身层也是结构性的而不是巧合。
 */
export function respondMcp(method: string, path: string, _request: DevRequest): DevResponse | null {
  if (path === '/v1/mcp/servers' && method === 'GET') {
    return ok(
      mcpServersBody(
        mcpWorld.servers.map(mcpServerRow),
        [...DEV_MCP_UNASSIGNED_ROWS],
        DEV_MCP_SNAPSHOT_AT,
      ),
    );
  }

  const probe = /^\/v1\/mcp\/servers\/([^/?#]+)\/probe$/.exec(path);
  if (probe === null || method !== 'POST') {
    return null;
  }
  const server = decodeURIComponent(probe[1] ?? '');
  const base = mcpWorld.servers.find((row) => row.server === server);
  if (base === undefined) {
    // 恒为这一句，**不回显那串名字**：它是客户端写进 URL 的任意串，而 message 原样进响应体。
    return fail(404, 'not_found', '配置里没有这台 MCP 服务');
  }
  if (!Object.prototype.hasOwnProperty.call(DEV_MCP_PROBE_OUTCOME, server)) {
    // `dev-ops` 那一台：替身里唯一演得到的 HTTP 层失败。真栈上的并发两发才有 409 的成因，
    // 这里拿「某一台恒占用」替它，为的是让页面那一支文案有形状可跑。
    return fail(409, 'conflict', DEV_MCP_LOCK_MESSAGE);
  }
  const outcome = DEV_MCP_PROBE_OUTCOME[server];
  if (outcome === undefined) {
    // 上面那一发 hasOwnProperty 已经排掉了这一支；留着是因为 `Record` 的索引签名不保证非空，
    // 而这里没有「大概不会发生」这种位置——走到这里就是世界表自相矛盾，得说出来。
    return fail(500, 'internal_error', '替身世界的探针结果表自相矛盾');
  }
  const updated = { ...base, probe: { ...outcome } };
  // 整表换新数组 + 整行换新对象：绝不就地改 `base.probe`（全局不可变规矩，也让 `turn`
  // 结构上不可能被顺手动到）。
  mcpWorld.servers = mcpWorld.servers.map((row) => (row.server === updated.server ? updated : row));
  return ok(mcpServerRow(updated));
}

