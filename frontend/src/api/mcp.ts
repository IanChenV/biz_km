// MCP 管理端的两枚端点：列表快照与手点探针。
// 契约记录在 `docs/api.md` 的「GET /v1/mcp/servers」与「POST /v1/mcp/servers/{server}/probe」
// 两节；服务层口径的 canonical 在 `services/mcp/reads.py` 模块头，闸的口径在 `rules/acl.md`
// 与 `rules/agent.md`「MCP 的 stdio 层」。**这一份只管形状，不复述那些口径。**
//
// 四件事决定了这里的形状：
// 1. **两枚端点交回同一个渲染器**：`servers[]` 的元素与本节探针的 `data` **逐字同集**（八键），
//    所以这里只声明一份 `McpServerRow`。抄两份的那一刻起，「探针回执与列表不一致」这种
//    坏形状在类型层就看不见了——而那恰恰是列表这一面唯一能自证「探针只写 `probe` 栏」的证据。
// 2. **`turn` 与 `probe` 恒为对象，不是可缺键**：没测过的那一栏是八格逐字 `null` 且
//    `verdict` = `never_probed`。界面因此不许写 `row.turn ?? 空`，也不许拿「有没有这一格」
//    当「测过没测过」——那是同一件事的两种写法，而后一种在类型上根本不出现。
// 3. **`unused` 是三态而不是两态**：`null`（没比对过）/ `[]`（比对过且没落空）/ `["x"]`
//    （写了而远端没有）。把它收成 `string[]` 会让「账面上那个空数组」在 `unreachable` 那一档
//    被读成「你的 allowlist 全都生效了」——`docs/api.md` 的字段表专门为此写了一句。
// 4. **没有 `meta`、没有分页**：两列都有天然上界（配置是运维手写的短数组，账每台每栏只留
//    最近一次），所以这一族走 `requestJson` 而不是 `requestPage`，别顺手补游标参数。
//
// 消费的端点：`GET /v1/mcp/servers`、`POST /v1/mcp/servers/{server}/probe`。

import { requestJson } from './client';

/**
 * `turn` / `probe` 两栏的形状（同集，故只声明一份）。
 *
 * 四档 `verdict` 里 **`never_probed` 只在这一层出现**：账里只有前三档，第四档是「账里没有
 * 这一台」的渲染，不由写入方发射。所以它不是后端枚举列的镜像，`api/enums.ts` 里没有对应表
 * ——**别为它补一份枚举镜像**（与 `api/audit.ts` 那句「别为动作名补一份枚举表」同一条理由：
 * 镜像的效力来自有真值源，而这一档的真值源是「缺席」）。
 */
export interface McpTurnRead {
  verdict: string;
  /** naive UTC ISO，**无 `Z` 也不带偏移**。渲染只许走 `api/time.ts` 那一根管子。 */
  at: string | null;
  /** 那一跳的墙钟毫秒数。是读数不是断言，`null` 说的是「没测过」而不是「零毫秒」。 */
  elapsed_ms: number | null;
  /** 远端 `tools/list` 报回几枚。`0` 与 `null` 是两件事（连上而没报 vs 没测过）。 */
  discovered: number | null;
  /** 过桥后可被调用的枚数 = `discovered` 减去被 allowlist 挡掉的那几枚。 */
  bridged: number | null;
  /** 远端报回而 allowlist 没放行的**枚数**（不是名字——远端写的串不进响应体）。 */
  denied_count: number | null;
  /** 三态，见文件头第 3 条。 */
  unused: string[] | null;
  /** 传输失败那一跳的名字（`initialize` / `tools/list`）；成功行照账交空串，读端不擦成 `null`。 */
  stage: string | null;
}

/**
 * 一台 MCP 服务的完整形状。列表的元素、探针的 `data`，都是这一份。
 *
 * `env_keys` **只有键名**：值是凭据，而这一格的响应会把配置原样回显给界面，所以它是凭据
 * 外流唯一真正可达的路径（`docs/api.md` 口径三）。界面因此不许在这一格里显示「已注入 N 枚」
 * 之外的任何推测，也不许拿键名去拼一条可复制的命令行——那会把键名格变回值格。
 */
export interface McpServerRow {
  server: string;
  /** 可执行文件本身，**不拼成完整命令行**；要那一行由界面按 `command` + `args` 现拼。 */
  command: string;
  /** 保持声明序（字母序就是另一条命令）。 */
  args: string[];
  /** `null` 说的是「配置里没写、继承本进程」，空串不是它的替身。 */
  cwd: string | null;
  env_keys: string[];
  /** 全局 allowlist 里归属本台的那些行（全名，带 `<server>.` 前缀）。 */
  allowed_rows: string[];
  turn: McpTurnRead;
  probe: McpTurnRead;
}

/** `GET /v1/mcp/servers` 的 `data`。没有 `meta`，成功体因此只有这三键。 */
export interface McpServersSnapshot {
  /** 快照时刻。界面拿它与两栏的 `at` 相减算「多久以前测的」，于是那一句由服务端钟决定。 */
  generated_at: string;
  /** 按**声明序**，不是名字序，也不是账的序。空声明是 `[]` 而不是缺键。 */
  servers: McpServerRow[];
  /** allowlist 里不属于任何一台声明的那些行。**与有没有测过无关**，也不与 `servers` 一起清空。 */
  unassigned_rows: string[];
}

/**
 * 读快照。**本端点一次子进程都不起**：它是「刷新一下页面」的后端，任何副作用都会按刷新次数
 * 放大，花钱的那一跳由人点名（`probeMcpServer`）。没配任何 MCP 也是成功且两列空。
 */
export async function listMcpServers(): Promise<McpServersSnapshot> {
  return await requestJson<McpServersSnapshot>('GET', '/v1/mcp/servers');
}

/**
 * 手点探针：只测这一台，交回**整枚元素**（不只那一行账）。
 *
 * 三条与列表不同的失败形状，界面要分开说：`404`「配置里没有这台」（不回显那串名字）、
 * `409`「这台正在被另一次探测占用」（锁按台、取锁非阻塞）、以及**连不上是 200**——
 * 失败体现在 `verdict` / `stage` 两格上，所以这里没有「探针失败」这个分支可写。
 *
 * 探针可能阻塞到上游的 `open_timeout`（默认 20s），所以调用方要给它一枚可中止的 `signal`。
 */
export async function probeMcpServer(
  server: string,
  signal?: AbortSignal,
): Promise<McpServerRow> {
  return await requestJson<McpServerRow>(
    'POST',
    `/v1/mcp/servers/${encodeURIComponent(server)}/probe`,
    { signal },
  );
}
