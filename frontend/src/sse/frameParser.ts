// SSE 分帧。**纯函数层，不碰 fetch**，因此将来探针脚本与 Python 侧对拍都能复用。
//
// 真值源：`src/kb/api/stream.py`（`encode_sse` 逐字是 `event: <名>\ndata: <一行 JSON>\n\n`，
// 且 `json.dumps` 带 `ensure_ascii=False`；帧名全集 `FRAME_NAMES` 五枚）。
//
// 三处写错会静默：
// 1. **汉字跨 chunk 被切断**。`TextDecoder` 漏了 `{stream: true}`，症状是低频出现的乱码尾字——
//    它不报错，测试也很难抓到，因为要正好切在多字节中间。
// 2. **帧名改名是双侧静默**。SSE 对未知事件名的一贯行为是忽略，所以第六种帧冒出来时
//    界面只是「少了一块」，故每帧都要过名字白名单，认不出的**上报**而不是丢掉。
// 3. **`ping` 有名字无发射点**。今天零发射，收到也不能当异常，但它必须被记一次。
//
// 序列违例是**抛**而不是渲染成空白：`meta` 恒首帧、`done` 与 `error` 恰好一个，
// 违了说明上游或我方拼装坏了，把它画成「一个空答案」就再也查不到成因。

import { SSE_FRAME_NAMES } from '../api/enums';

export interface MetaFrame {
  session_id: number;
  /** 问题行的 id（不是答案行），续聊要拿它。 */
  message_id: number;
  model: string;
  acl_version: number;
  /**
   * 本轮**实际**走的链路（`fixed` / `agent`），由服务端写下，不是客户端发出的那一枚 `mode`。
   * 分工是「请求里那枚是要什么，这一格是给了什么」——把它画成回显客户端选择，就等于用客户端
   * 自报替换服务端事实（`api/chat.py` 的 `CHAT_MODE_*` 是唯一产地）。
   * **但今天两者恒等**（2026-12-22 现量）：分派与签发读的是同一个值，且「说 agent 而装配件缺席」
   * 是 raise 而不是回落，所以这条分工目前是**权威来源**的区别，不是两条已观测到的不同读数。
   *
   * 类型标 `string` 而不是 `ChatMode` 联合，与 `DoneFrame.role` 同一条纪律：**帧里的枚举值按
   * 原样收**，认出是哪一档是渲染侧的事（`shared/labels.ts` 宽进兜底）。在这里收窄等于假设
   * 后端永不下发名单外的档位，而那个假设一旦破了，症状是 TS 编译期炸而不是界面上说错话。
   */
  chain: string;
}

export interface Citation {
  number: number;
  chunk_id: number;
  document_id: number;
  version_id: number;
  ordinal: number;
  title: string;
  kind: string;
  heading: string | null;
  section_path: string | null;
  page_start: number | null;
  page_end: number | null;
}

/** `done` 帧十二格，与 `qa_message` 的列同名（正文列除外）。 */
export interface DoneFrame {
  content: string;
  model: string;
  requested_model: string;
  is_degraded: boolean;
  refusal_reason: string | null;
  degraded_codes: string[];
  citations: Citation[];
  /** 可能为 null：没记账就是没记账，显示成「未记账」而不是 0。 */
  tokens_input: number | null;
  tokens_output: number | null;
  latency_ms: number | null;
  role: string;
  ordinal: number;
}

export interface StreamErrorFrame {
  code: string;
  message: string;
}

export interface FrameSink {
  onMeta(frame: MetaFrame): void;
  onDelta(text: string): void;
  onDone(frame: DoneFrame): void;
  onError(frame: StreamErrorFrame): void;
  onPing(): void;
  /** 未登记的帧名与协议违例都走这里，由界面显示；不是 console 噪声。 */
  onAnomaly(note: string): void;
}

const KNOWN_FRAMES: ReadonlySet<string> = new Set<string>(SSE_FRAME_NAMES);

/** 一次流式回答的协议状态。违例抛出，由消费方收成「本轮失败」。 */
export class SseStreamViolation extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'SseStreamViolation';
  }
}

function stripOneLeadingSpace(value: string): string {
  return value.startsWith(' ') ? value.slice(1) : value;
}

interface ParsedBlock {
  event: string;
  data: string;
}

/** 一帧文本块 → `{event, data}`。`data` 恒一行是当前后端的事实，多行按规范用 \n 拼回。 */
function parseBlock(block: string): ParsedBlock | null {
  let event = 'message';
  const dataLines: string[] = [];
  for (const rawLine of block.split('\n')) {
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine;
    if (line === '') {
      continue;
    }
    if (line.startsWith(':')) {
      // 注释行（心跳有时走这一族），忽略但不丢计数由 onPing 侧记，故此处不上报。
      continue;
    }
    const colon = line.indexOf(':');
    if (colon < 0) {
      continue;
    }
    const field = line.slice(0, colon);
    const value = stripOneLeadingSpace(line.slice(colon + 1));
    if (field === 'event') {
      event = value;
    } else if (field === 'data') {
      dataLines.push(value);
    }
    // id / retry 今天后端不发；将来发了也不影响分帧，故静默。
  }
  if (event === 'message' && dataLines.length === 0) {
    return null;
  }
  return { event, data: dataLines.join('\n') };
}

/**
 * 增量解码器。
 *
 * 用法：`const decoder = createStreamDecoder(sink)`；每个网络 chunk 调 `push(bytes)`；
 * 流自然结束时调 `finish(false)`，主动中断时调 `finish(true)`。
 */
export function createStreamDecoder(sink: FrameSink): {
  push(chunk: Uint8Array): void;
  finish(interrupted: boolean): void;
} {
  const decoder = new TextDecoder('utf-8');
  let pending = '';
  let sawMeta = false;
  let sawMetaNotFirst = false;
  let terminalCount = 0;
  let deltaCount = 0;

  function dispatch(block: string): void {
    const parsed = parseBlock(block);
    if (parsed === null) {
      return;
    }
    if (!KNOWN_FRAMES.has(parsed.event)) {
      // 帧名改了或多了：这是必须让人看见的一次漂移，而不是「少渲染一块」。
      sink.onAnomaly(`收到未登记的 SSE 帧名「${parsed.event}」，已忽略该帧`);
      return;
    }
    let payload: unknown;
    try {
      payload = JSON.parse(parsed.data) as unknown;
    } catch {
      throw new SseStreamViolation(`SSE 帧「${parsed.event}」的 data 不是合法 JSON`);
    }
    if (parsed.event === 'meta') {
      if (sawMeta) {
        throw new SseStreamViolation('收到了第二个 meta 帧');
      }
      if (deltaCount > 0) {
        sawMetaNotFirst = true;
      }
      sawMeta = true;
      sink.onMeta(payload as MetaFrame);
      return;
    }
    if (!sawMeta) {
      throw new SseStreamViolation('在 meta 帧之前收到了内容帧');
    }
    if (terminalCount > 0) {
      throw new SseStreamViolation('在终帧之后还收到了帧');
    }
    switch (parsed.event) {
      case 'delta': {
        const text = (payload as { text?: unknown }).text;
        if (typeof text !== 'string') {
          throw new SseStreamViolation('delta 帧没有带回 text 字符串');
        }
        deltaCount += 1;
        sink.onDelta(text);
        return;
      }
      case 'done': {
        // 「0 个 delta + done 带话术」是合法形状（拒答就是这一支），所以这里不判 deltaCount。
        terminalCount += 1;
        sink.onDone(payload as DoneFrame);
        return;
      }
      case 'error': {
        terminalCount += 1;
        sink.onError(payload as StreamErrorFrame);
        return;
      }
      case 'ping': {
        sink.onPing();
        return;
      }
      default:
        return;
    }
  }

  return {
    push(chunk: Uint8Array): void {
      // stream: true 是这一族唯一的护身符：它让被切断的多字节序列留在解码器里等下一段。
      pending += decoder.decode(chunk, { stream: true });
      for (;;) {
        const index = pending.indexOf('\n\n');
        if (index < 0) {
          break;
        }
        const block = pending.slice(0, index);
        pending = pending.slice(index + 2);
        dispatch(block);
      }
    },
    finish(interrupted: boolean): void {
      pending += decoder.decode();
      if (!interrupted) {
        if (pending.trim() !== '') {
          sink.onAnomaly('流结束时还有一帧没有以空行收尾，已丢弃');
          pending = '';
        }
        if (!sawMeta) {
          throw new SseStreamViolation('流结束时仍没有收到 meta 帧');
        }
        if (terminalCount === 0) {
          throw new SseStreamViolation('流结束但没有终帧（done / error 各一）');
        }
        if (sawMetaNotFirst) {
          throw new SseStreamViolation('meta 帧不在首帧');
        }
      }
      pending = '';
    },
  };
}
