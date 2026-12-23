// 在线归因榜的替身世界（**只在 DEV 下装载**，装载条件见 `main.ts`）。
//
// 为什么另起一份而不并进 `world.ts`：后者今天已越过 700 行，而这一族与知识库/作业/审计那些行
// **没有任何共享结构**（它按 `message_id` 挂，且是嵌套两层而不是扁平行）。同批先例是
// `mcpWorld.ts`。时间常量仍从 `world.ts` 取（不引第二份时钟，判据是
// `tests/test_frontend_dev_seam.py` 对 `dev/*.ts` 整目录的那条扫描——glob 派生，新文件自动在射程内）。
//
// 三件决定了这份种子的形状：
//
// 1. **名次由位置派生，不手抄**。`board()` 把 id 表按下标写成 `ordinal`，因为手抄一份
//    「ordinal: 0, 1, 2…」在插入一格时会静默造出「两个第 3 名」，而那正是这张榜唯一承重的格
//    （后端读端也刻意不再排一次：`services/qanswer/traces.py` 口径 5 与 `retrieval/trace.py` 口径 2）。
// 2. **替身不许比后端宽松**（`projections.ts` 文件头的同一句纪律）。所以三件事在这里是硬约束：
//    每档最多 `TRACE_WIDTH` 格、一条榜最多 `len(TraceStage) × TRACE_WIDTH` 行、凡 `kept=true`
//    的块必须同时出现在 `reranked` 档里（`services/qanswer/traces.py` 口径 3 的不变式）。
//    前两件的逐条读数由 `tests/test_frontend_trace_contract.py` 拿后端真值源现量对拍——
//    超界的种子会让页面写出一段真服务端永不产出的渲染分支，而它在 DEV 下全绿。
// 3. **档序是到达序，替身按存好的序交**（不排序，同 `WORLD_AUDIT_ENTRIES` 那句「替身不排序就得存对序」）。
//    `graph_walk` 那一档是**库外写入**的形状：后端读端认不出它就原样交出并排在已知档之后
//    （`docs/api.md` 的 `stage` 那一行），界面唯一该做的是照名字显示，所以它必须有一份种子。
//
// 消费的端点：无（它是端点的假应答正文，不是端点）。

/** 榜上一个名次元素（世界层形状，与 `api/qaTrace.ts:TraceEntryRow` 逐字同集）。 */
export interface WorldTraceEntry {
  ordinal: number;
  chunk_id: number;
  kept: boolean;
}

/** 一档榜。 */
export interface WorldTraceStage {
  stage: string;
  truncated: boolean;
  entries: WorldTraceEntry[];
}

/** 一条消息的完整读数（三键，与 `data` 字段表同集）。 */
export interface WorldTraceReading {
  message_id: number;
  request_id: string | null;
  stages: WorldTraceStage[];
}

/** 进了提示词的那一块：与 `WORLD_QA_MESSAGES` 里消息 102 的引用 `chunk_id` 同值，不是第二份真值。 */
const KEPT_CITED: ReadonlySet<number> = new Set([9001]);

/**
 * 把一张 id 表压成一档榜。
 *
 * `truncated` 默认 `false`——「没截」是多数档，写出来比不写更容易看漏，所以它放默认而非常量。
 */
function board(
  stage: string,
  chunkIds: readonly number[],
  keptIds: ReadonlySet<number>,
  truncated = false,
): WorldTraceStage {
  return {
    stage: stage,
    truncated: truncated,
    entries: chunkIds.map((chunk_id, ordinal) => ({
      ordinal: ordinal,
      chunk_id: chunk_id,
      kept: keptIds.has(chunk_id),
    })),
  };
}

/** 一个空的 kept 集。写成常量而不是 `new Set()` 内联，是为了让「这一档一个都没进提示」在种子里可读。 */
const KEPT_NONE: ReadonlySet<number> = new Set();

/**
 * 按 `message_id` 挂的榜。**只有三条在场**，缺席的那条消息（101 / 103 两枚问题行）走
 * 「消息存在但没有榜」那一支——那与「查无此条」是两件事，`fixtures.ts` 里分开回。
 *
 * 三条各自挡的分支：
 * - **102（带引用的正常答案）**：四档齐、`dense` 被榜宽截过（`truncated=true`）、被引用的那一块
 *   在四档里都标 `kept`。这是「看一眼就知道它掉在哪一档」的本体，也是演示图要拍的那一屏。
 * - **104（`stream_aborted` 的半截答案）**：只有 `dense` 与 `sparse` 两档在场。缺的那两档
 *   **不补空档**——补一个空档等于宣称「重排跑过而里面一个都没有」，那是编造
 *   （`services/qanswer/traces.py` 口径 2 的读侧翻版）。
 * - **105（脏 `role` 的历史行）**：`request_id` 为 `null`（迁移 0009 之前落的行，画「未记账」
 *   而不是空串），且榜上带一档 `graph_walk`——库里被直连写进来的第五档，原样排在已知档之后。
 */
export const WORLD_QA_TRACES: readonly WorldTraceReading[] = [
  {
    message_id: 102,
    // 与审计种子里那几枚同形状（`req-` + 六位十六进制）但**不共用串**：界面上没有从归因榜
    // 跳到审计轨迹的通路，做成一样的值会读成「那是同一发请求」（见 `RetrievalTraceBlock.vue` 头注第 5 条）。
    request_id: 'req-4013aa',
    stages: [
      // 十格且标了截断：这一档之外还有东西，所以「不在 dense 榜上」只能说「不在前 10 名」。
      board('dense', [9007, 9011, 9001, 9002, 9010, 9004, 9008, 9012, 9006, 9003], KEPT_CITED, true),
      board('sparse', [9002, 9005, 9001, 9009], KEPT_CITED),
      board('fused', [9002, 9001, 9005, 9007, 9010, 9004], KEPT_CITED),
      // 9005 走到 fused 而没进最后五名——「召回了、融合了、被重排挤掉」这条链在界面上的形状。
      board('reranked', [9001, 9002, 9007, 9004, 9010], KEPT_CITED),
    ],
  },
  {
    message_id: 104,
    request_id: 'req-6b21c7',
    stages: [
      board('dense', [9101, 9104, 9102, 9107], KEPT_NONE),
      board('sparse', [9107, 9102], KEPT_NONE),
    ],
  },
  {
    message_id: 105,
    request_id: null,
    stages: [
      board('dense', [9203], KEPT_NONE),
      // 已知档在前、认不出的那档在后——这个序是后端读端给的，替身照抄而不是重排。
      board('graph_walk', [9210, 9211], KEPT_NONE),
    ],
  },
  // 101 / 103 是问题行，库里没有榜；它们不在这份表里，走 `fixtures.ts` 的 `boardlessTrace` 那一支。
];

/**
 * 一条消息**没有榜**时的读数（200 + `stages: []`，与「榜被整张清空」同形）。
 *
 * 这里的 `request_id` 恒 `null`，而真服务端交的是那一行的实际值——**这一格是替身的射程边界，
 * 不是后端行为的摹本**：`WORLD_QA_MESSAGES` 那十四格里没有 `request_id`（对外契约也没有它，
 * 它是这枚端点从归属那次窄读里顺带取的，见 `services/qanswer/traces.py` 口径 7）。所以 DEV 演不到
 * 「有 `request_id` 而无榜」那一支，界面为它写的分支只能等真栈。宁可在这里点名，
 * 也不要为了好看给消息行加一列后端从不下发的字段——那会被键集对拍当场判成替身撒谎。
 */
export function boardlessTrace(messageId: number): WorldTraceReading {
  return {
    message_id: messageId,
    request_id: null,
    stages: [],
  };
}
