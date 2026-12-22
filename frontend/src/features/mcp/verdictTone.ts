// 一台 MCP 的结论 → 颜色档。**只有四枚语义色**（`shared/theme.ts:semanticColors`），
// 而结论有四档加一类脏值，所以这一份映射本质上是一次**有意的压缩**，压缩规则就是本文件的口径：
//
// 1. **颜色只回答「该找谁」，不回答「是什么」**。「是什么」由 `shared/labels.ts:mcpVerdictLabel`
//    说话，且原样值同时进插槽——因此 `never_probed`（后端渲染的缺席档）与一枚名单外的脏值
//    会**同为灰色**，这是可接受的：两者在文字上必然不同（一个是「还没测过」，一个是原样串），
//    而颜色本来就承不下五档信息。反过来，如果这里给脏值单开一档，就得给 `semanticColors`
//    加第五枚颜色，那会牵动全站配色——压缩在这里比扩表便宜，且没有丢信息。
// 2. **四档不合并**（全局硬规矩 10）：`unreachable` 的处置人是「那台进程还起得来吗」，
//    `gate_rejected` 的处置人是「`AGENT_MCP_ALLOWED_TOOLS` 里那一行写错了」，
//    `never_probed` 压根没有处置动作。把前两枚都画成红色，管理员就会去重启一台本来活着的服务。
// 3. 空串落 `default` 而不是落 `never_probed`：真 MySQL 会把 ENUM 外的值静默折成空串
//    （全局硬规矩 11）。这一格的来源是 `Literal` 而非 ENUM 列，所以今天到不了那个形状——
//    但「说不清的值当成还没测过」会让一行脏账读起来像一次正常刷新，故宁可给中性色。
//
// 分派点是本仓唯一一处按 `verdict` 分支的地方，真值源登记在
// `tests/test_frontend_values_contract.py:DISPATCH_TRUTH`（那张表按 `get_args()` 现量
// `services/mcp/ledger.py:McpVerdict`，不抄字面串）。

import { semanticColors } from '../../shared/theme';

/** antd `a-tag` 的 `color` 位；这里只给语义色名，不给预设名（与 `features/jobs/jobTone.ts` 同规矩）。 */
export type McpTone = keyof typeof semanticColors;

/**
 * 结论串 → 语义色名。入参标最宽的一档：它来自 `turn.verdict` / `probe.verdict`，
 * 而后端那两栏在「没测过」时交的是 `never_probed` 而**不是缺键**，所以这里不收可空也说得通——
 * 留可空是为了让调用方不必先做一次 `?? ''`，那会把「缺席」改写成「空串」这一族另一种坏形状。
 */
export function mcpVerdictTone(verdict: string | null | undefined): McpTone {
  switch (verdict) {
    case 'connected':
      return 'ready';
    case 'unreachable':
      return 'failed';
    case 'gate_rejected':
      return 'pending';
    case 'never_probed':
      return 'neutral';
    default:
      return 'neutral';
  }
}

/** 语义色名 → 十六进制。组件里出现字面色值就是漂移的开始。 */
export function verdictToneColor(tone: McpTone): string {
  return semanticColors[tone];
}
