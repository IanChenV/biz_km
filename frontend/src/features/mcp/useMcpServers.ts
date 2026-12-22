// MCP 管理页的读取编排：一份快照 + 一次手点探针。
//
// 四件事决定了这里的形状，都不是「写业务」而是「别说谎」：
// 1. **探针成功只换那一行**。回执是**整枚元素**（八键与列表元素逐字同集），所以就地替换那一条
//    比整表重读更诚实——重读会把别台**刚刚发生过的**探针结论也一起拽回快照时刻，
//    而那一格是进程级事实，不是本页有权回滚的东西。
// 2. **探针失败绝不碰列表**。`404` / `409` 说的是「这一台这次没测成」，不是「这台不存在了」。
//    清表会把一次锁冲突演成「配置被清空」，那是本仓第 12 格那条纪律的界面版
//    （失败与空是两种事实，不许互相顶替）。
// 3. **「多久以前测的」由服务端钟决定**：拿快照的 `generated_at` 减那一栏的 `at`，
//    两边都是同一个钟，客户端时钟偏了也不影响那一句。用 `formatRelative()`（它读 `Date.now()`）
//    会把「运维的笔记本时钟」掺进一条运维读数里。
// 4. **一次只允许一台在探**：后端的锁按台、取锁非阻塞，界面上并发点两台并不违规，
//    但这里仍只留一枚 `probing`——症状不是报错而是「两台都在转」，那会让按钮的 loading 失去含义。
//
// 失败的三态在这里是分开的：`error` 说的是「快照没读出来」（整页没有可信数据），
// `probeFailure` 说的是「某一台没测成」（列表照样可信）。把它们并成一格就会让一次探针锁冲突
// 把整页画成错误页。

import { computed, ref } from 'vue';
import { listMcpServers, probeMcpServer, type McpServerRow, type McpTurnRead } from '../../api/mcp';
import { toEpochMillis } from '../../api/time';
import { isApiError } from '../../api/envelope';

export interface McpReadFailure {
  message: string;
  code: string;
  requestId: string | null;
}

export interface McpProbeFailure {
  server: string;
  message: string;
  code: string;
}

function describeFailure(cause: unknown): McpReadFailure {
  if (isApiError(cause)) {
    return { message: cause.message, code: cause.code, requestId: cause.requestId };
  }
  // 非 ApiError 是 bug 不是业务失败（全局硬规矩 21），话术要与之同向。
  return {
    message: cause instanceof Error ? cause.message : String(cause),
    code: 'internal_error',
    requestId: null,
  };
}

/**
 * 「那一栏是多久以前测的」，单位毫秒：快照钟减那一栏的 `at`，缺席与读不出来都回 `null`。
 *
 * 两枚时刻都出自**同一个服务端钟**，所以这个差值与客户端时钟无关。符号是「越早越大」
 * （`anchor - at`），未来时间如实交负数而不折成 0——折成 0 就把「服务器时钟往回跳过」
 * 说成「刚刚测过」，而那恰好是这一页最没人会去复核的一格。
 */
export function turnAgeMs(generatedAt: string | null, turn: McpTurnRead | null): number | null {
  if (turn === null || generatedAt === null) {
    return null;
  }
  const at = toEpochMillis(turn.at);
  const anchor = toEpochMillis(generatedAt);
  if (at === null || anchor === null) {
    return null;
  }
  return anchor - at;
}

/**
 * 把 `turnAgeMs` 的说法写成人话。**不做秒级**（与 `api/time.ts:formatRelative` 同一口径：
 * 「N 秒前」在刷新表里会显得一直在跳），也不说「刚刚」——那一格说的是「账上最近一次」，
 * 而不是「此刻正在发生」。
 */
export function ageLabel(ageMs: number | null): string {
  if (ageMs === null) {
    return '账上没有时刻';
  }
  if (ageMs < 0) {
    return '那一栏的时刻在快照之后（服务端时钟往回跳过）';
  }
  const minute = 60_000;
  const hour = 60 * minute;
  const day = 24 * hour;
  if (ageMs < minute) {
    return '一分钟之内';
  }
  if (ageMs < hour) {
    return `${Math.floor(ageMs / minute)} 分钟前`;
  }
  if (ageMs < day) {
    return `${Math.floor(ageMs / hour)} 小时前`;
  }
  return `${Math.floor(ageMs / day)} 天前`;
}

export function useMcpServers() {
  const servers = ref<McpServerRow[]>([]);
  const unassignedRows = ref<string[]>([]);
  const generatedAt = ref<string | null>(null);
  const loading = ref(false);
  const error = ref<McpReadFailure | null>(null);
  /** 是否成功读出过一次快照。**「一台都没配」与「没读到」的差别全在这一格**。 */
  const loaded = ref(false);
  const probing = ref<string | null>(null);
  const probeFailure = ref<McpProbeFailure | null>(null);
  /** 中止当前那一次探针。页面卸载时也必须调它——探针会阻塞到上游的 open_timeout。 */
  const controller = ref<AbortController | null>(null);

  const configured = computed(() => servers.value.length > 0);

  async function reload(): Promise<void> {
    loading.value = true;
    error.value = null;
    try {
      const snapshot = await listMcpServers();
      // 不可变：整表换新数组，声明序由服务端给（不是名字序）。
      servers.value = [...snapshot.servers];
      unassignedRows.value = [...snapshot.unassigned_rows];
      generatedAt.value = snapshot.generated_at;
      loaded.value = true;
    } catch (cause) {
      error.value = describeFailure(cause);
      servers.value = [];
      unassignedRows.value = [];
      generatedAt.value = null;
      loaded.value = false;
    } finally {
      loading.value = false;
    }
  }

  /**
   * 手点探针。**连不上也是 200**：失败体现在回执那一栏的 `verdict` / `stage` 上，
   * 所以这里没有「探针失败」这个分支——只有「HTTP 层没走通」这一种失败（404 / 409 / 网络 / 中止）。
   */
  async function probe(server: string): Promise<void> {
    if (probing.value !== null) {
      return;
    }
    probing.value = server;
    probeFailure.value = null;
    const abort = new AbortController();
    controller.value = abort;
    try {
      const row = await probeMcpServer(server, abort.signal);
      let replaced = false;
      servers.value = servers.value.map((item) => {
        if (item.server !== row.server) {
          return item;
        }
        replaced = true;
        return row;
      });
      // 回执里那台不在列表上（配置在快照之后被运维改过）：追加而不是丢弃，
      // 丢掉就等于把服务端刚说过的一句话删掉。
      if (!replaced) {
        servers.value = [...servers.value, row];
      }
      // 那一栏的新值以回执为准，快照时刻因此要往前推——否则「多久以前测的」会算出负数。
      generatedAt.value = row.probe.at ?? generatedAt.value;
    } catch (cause) {
      // 我方主动中止不算一次失败要说给用户：`api/client.ts` 把中止归到 `network_error`
      // （「请求未能送达服务端」），那对一次自己点的取消是句假话。这里静默，列表照原样留着。
      if (abort.signal.aborted) {
        return;
      }
      const failure = describeFailure(cause);
      probeFailure.value = { server, message: failure.message, code: failure.code };
    } finally {
      probing.value = null;
      controller.value = null;
    }
  }

  /** 卸载时调：中止在途探针。不等服务端回话——那一跳可能还要阻塞十几秒。 */
  function cancelProbe(): void {
    controller.value?.abort();
  }

  return {
    servers,
    unassignedRows,
    generatedAt,
    loading,
    loaded,
    configured,
    error,
    probing,
    probeFailure,
    reload,
    probe,
    cancelProbe,
  };
}
