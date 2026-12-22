// MCP 管理页的替身世界（**只在 DEV 下装载**，装载条件见 `main.ts`）。
//
// 为什么另起一份而不并进 `world.ts`：那一枚已经越过本仓的 800 行上限（全局偏好「典型 200-400、
// 上限 800」），而 MCP 这一族自成一体——一台声明加两栏读数，与知识库/作业/审计那些行没有任何
// 共享结构。时间串仍按后端口径（naive UTC、无 `Z`）且**取常数不取钟**，判据是
// `tests/test_frontend_dev_seam.py` 那条对 `dev/*.ts` 整目录的扫描（glob 派生，新文件自动在射程内）。
//
// 消费的端点：无（它是端点的假应答，不是端点）。

import { SEED_TIME_MID, SEED_TIME_NEW, SEED_TIME_OLD } from './world';

/**
 * 一栏账的替身形状。**与 `api/mcp.ts:McpTurnRead` 逐字同集不是巧合也不是复用**：
 * 世界层与线协议层各声明一份，「投影少写一格」才会红在构造器上，而不是被一份共享类型悄悄补齐。
 *
 * 三态格在这里必须照后端的两档缺席分开写：`stage` 成功行是**空串**（读端不擦成 `null`），
 * 只有「这一栏没测过」才是 `null`；`unused` 的 `null` 覆盖两种成因（没测过 / 测了但不是
 * `connected` 所以读端按 verdict 收窄），界面侧因此只能说「未比对」。
 */
export interface WorldMcpTurn {
  verdict: string;
  at: string | null;
  elapsed_ms: number | null;
  discovered: number | null;
  bridged: number | null;
  denied_count: number | null;
  unused: string[] | null;
  stage: string | null;
}

/** 一台 MCP 的声明 + 它的两栏读数（八键，与两枚端点交回的元素同集）。 */
export interface WorldMcpServer {
  server: string;
  command: string;
  /** 保持声明序——换成字母序就是另一条命令。 */
  args: string[];
  cwd: string | null;
  /** **只有键名**：值是凭据，而这份响应会把配置原样回显给界面。 */
  env_keys: string[];
  allowed_rows: string[];
  turn: WorldMcpTurn;
  probe: WorldMcpTurn;
}

/** 「这一栏没测过」的八格：逐格 `null` 而 `verdict` = `never_probed`，不是零值。 */
const NEVER_PROBED: WorldMcpTurn = {
  verdict: 'never_probed',
  at: null,
  elapsed_ms: null,
  discovered: null,
  bridged: null,
  denied_count: null,
  unused: null,
  stage: null,
};

/**
 * 三台各演一档，形状照 `services/mcp/reads.py:_source` 现量而不凭想象：
 *
 * - `dev-crm`：问答链上通着，探针**还没点过**（第四档在列表里的可见形状）。
 *   `unused` 那一行是**我们**写下的 allowlist，不是远端的名字，所以它进响应体。
 * - `dev-finance`：两栏**故意不同值**——上一轮 `gate_rejected`、探针 `connected`。
 *   这一格是「两栏不许合并」那条裁定唯一能被看见的证据：合并成「这台通/不通」就把它抹掉了。
 *   `gate_rejected` 那栏的 `stage` 是空串而不是 `initialize`（它压根没走到传输失败）。
 * - `dev-ops`：`unreachable`，且账里 `discovered` 是 **0 而不是 null**——写侧算不出「远端有几枚」
 *   时递的是默认 0，读端只把 `unused` 收窄成 `null`，不顺手把 0 擦成缺席。替身照这个形状写，
 *   否则界面会演出一条真后端交不出的读数。
 *
 * `dev-ops` 同时是探针必回 **409** 的那一台（锁冲突那一档要在 DEV 里看得见）。
 * 两枚端点演不到的形状要逐样点名：**404** 页面上没有入口（按钮只长在列表行上），
 * 只有手发一发 `POST /v1/mcp/servers/<没声明的名字>/probe` 才走得到；**403** 演不出
 * （`DEV_WHOAMI.role` 恒 `super_admin`，改它会连带藏掉管理面与审计面）；
 * **空声明**（`servers: []`）也没有形状——种子里就有三台。三档都只能等真栈。
 */
export const WORLD_MCP_SERVERS: readonly WorldMcpServer[] = [
  {
    server: 'dev-crm',
    command: 'npx',
    args: ['-y', '@dev/mcp-crm', '--read-only'],
    cwd: null,
    env_keys: ['API_TOKEN', 'CRM_BASE_URL'],
    allowed_rows: ['dev-crm.list_accounts', 'dev-crm.get_account', 'dev-crm.export_all'],
    turn: {
      verdict: 'connected',
      at: SEED_TIME_MID,
      elapsed_ms: 412,
      discovered: 2,
      bridged: 2,
      denied_count: 0,
      unused: ['dev-crm.export_all'],
      stage: '',
    },
    probe: NEVER_PROBED,
  },
  {
    server: 'dev-finance',
    command: 'python',
    args: ['-m', 'dev_mcp.finance', '--strict'],
    cwd: '/srv/替身/finance',
    env_keys: ['FINANCE_TOKEN'],
    allowed_rows: ['dev-finance.query_invoice', 'dev-finance.reconcile'],
    turn: {
      verdict: 'gate_rejected',
      at: SEED_TIME_OLD,
      elapsed_ms: 1180,
      discovered: 5,
      bridged: 0,
      denied_count: 5,
      unused: null,
      stage: '',
    },
    probe: {
      verdict: 'connected',
      at: SEED_TIME_MID,
      elapsed_ms: 97,
      discovered: 5,
      bridged: 2,
      denied_count: 3,
      unused: [],
      stage: '',
    },
  },
  {
    server: 'dev-ops',
    command: 'node',
    args: ['server.js'],
    cwd: null,
    env_keys: [],
    allowed_rows: [],
    turn: {
      verdict: 'unreachable',
      at: SEED_TIME_NEW,
      elapsed_ms: 20013,
      discovered: 0,
      bridged: 0,
      denied_count: 0,
      unused: null,
      stage: 'initialize',
    },
    probe: NEVER_PROBED,
  },
];

/**
 * 探针成功之后那一栏变成什么。**按台点名而不是造一个通用推进器**：
 * 替身要演的是「这三档各有可见形状」，而一个「随机挑一档」的推进器会让同一次演示两次跑出
 * 不同结论——那正是替身最不该有的性质（读数不可复现就读不出页面写错了）。
 * `dev-ops` 不在这里：它走 409 那一支。
 */
export const DEV_MCP_PROBE_OUTCOME: Readonly<Record<string, WorldMcpTurn>> = {
  'dev-crm': {
    verdict: 'connected',
    at: SEED_TIME_NEW,
    elapsed_ms: 88,
    discovered: 3,
    bridged: 3,
    denied_count: 0,
    // 探针之后那一行仍然落空：远端多报了一枚而 allowlist 没写它，这是配置事实不是连通事实。
    unused: ['dev-crm.export_all'],
    stage: '',
  },
  'dev-finance': {
    verdict: 'gate_rejected',
    at: SEED_TIME_NEW,
    elapsed_ms: 104,
    discovered: 5,
    bridged: 0,
    denied_count: 5,
    unused: null,
    stage: '',
  },
};

/** 探针锁冲突那一档的话术，与后端同一句（`ledger.py` 的对外文案）。 */
export const DEV_MCP_LOCK_MESSAGE = '这台 MCP 服务正在被另一次探测占用';

/** 快照时刻。与两栏的 `at` 同源于「服务端钟」，界面据它算「多久以前测的」。 */
export const DEV_MCP_SNAPSHOT_AT = SEED_TIME_NEW;

/**
 * 可变的那一份（探针会改它）——**另起一枚而不并进 `world.ts` 的 `world`**：
 * 那一枚 import 不到这里（`mcpWorld.ts` 反向依赖 `world.ts` 的时间常数，互引就成了环），
 * 而「探针只写 `probe` 栏」这条要证的形状本来就只属于 MCP 这一族。
 *
 * 推进方式是整表换新数组 + 整行换新对象，绝不就地改 `row.probe`：与全局不可变规矩同向，
 * 也让 `turn` 栏在探针之后**结构上不可能被动**（同一份引用原样带过去）。
 */
export const mcpWorld = {
  servers: [...WORLD_MCP_SERVERS],
};

/**
 * allowlist 里没人认领的那一行。**故意不在任何一台的 `allowed_rows` 里**：
 * 它是这一格存在的唯一理由（「写了而永远不会有读者」在页面上必须看得见），
 * 且它不与 `servers` 一起清空——空声明那一档它照样在场。
 */
export const DEV_MCP_UNASSIGNED_ROWS: readonly string[] = ['dev-legacy.ping'];
