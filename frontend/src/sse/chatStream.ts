// `POST /v1/chat/stream` 的 IO 半边。分帧与协议判定在 `frameParser.ts`，这里只管收发。
//
// 真值源：`src/kb/api/chat.py`（请求四格 `question` / `session_id` / `kb_ids` / `mode`）、
// `src/kb/api/stream.py`（五帧）。契约记录在 `docs/api.md` 的「流式问答」小节。
//
// `mode` 与 `meta.chain` 是一对，但**不是同一件事**：前者是「我要哪条链」，后者是服务端回
// 「这一轮实际走了哪条」。界面上显示的是后者（见 `AnswerDoneBlock.vue`），回显前者就是把
// 客户端自报当成服务端事实。
// **今天的读数是两者恒等**（2026-12-22 现量 `src/kb/api/chat.py`）：`chat_stream` 把同一个
// `mode` 既交给 `_generate` 的分派又交进 `meta_frame(chain=turn.mode)`，而「说 agent 却没带
// 装配件」那一支按 `turn.mode` 判定后直接 raise——**回落固定管线在当前代码里不存在**。
// 所以这一对不是「一条已量到的分岔」，而是「一条留好出口的分工」：分岔的形状今天无替身、无真栈用例。
//
// 为什么不用 `EventSource`：它只支持 GET，而这一枚是 POST + JSON 体，且需要
// `credentials` 与 `x-csrf-token`。所以只能手写 `fetch` + `ReadableStream`——
// 代价是自己承担分帧与解码，那就是 `frameParser.ts` 存在的全部理由。
//
// 两支失败必须分开，它们的话术与处置人不同（`rules/http-entry.md`「问答流式端点」）：
// - **首字之前**：端点先同步 peek 队首，是失败就原样 raise，所以响应是**统一信封 + 真实状态码**，
//   没有响应体。这一支走 `onTransportError`，错误码与非流式同一套词汇。
// - **首字之后**：`error` 帧，携带 `failure_reads` 的 `(code, message)`。这一支走 `onStreamError`。
// 把两支合成一支，界面就会在「会话不存在」（该去查坐标）与「模型调用失败」（该查上游）上
// 显示同一句话。

import {
  apiErrorFromResponse,
  reportUnauthorized,
  requestIdOf,
  unsafeMethodHeaders,
} from '../api/client';
import { ApiError } from '../api/envelope';
import type { ChatMode } from '../api/enums';
import {
  createStreamDecoder,
  SseStreamViolation,
  type DoneFrame,
  type MetaFrame,
  type StreamErrorFrame,
} from './frameParser';

/** 端点路径。导出是为了替身能引用同一枚而不是抄第二份（`dev/streamFixtures.ts`）。 */
export const STREAM_PATH = '/v1/chat/stream';
export const SSE_MEDIA_TYPE = 'text/event-stream';

/**
 * 开发旁路的**流式缝**（2026-12-22 格 15）。
 *
 * 它只换「这一发怎么送出去」，不换任何判定：缝交回来的仍是一枚真 `Response`，于是下面
 * `!response.ok`（首字之前的信封）、`body === null`、逐 chunk 读、`abort` 这四支与真网络
 * **走的是同一批代码**。反过来，若把替身做成「另起一条读流的路」，本轮最该被离线世界演的那段
 * ——分帧、半截汉字、终帧缺失——就恰好留在替身 coverage 之外，而那正是它立项的理由。
 *
 * 三条安全前提与 `api/client.ts:setDevSeam` 逐字同形，缺一条它就成了后门：
 * 1. 只有 `dev/bypass.ts` 调它，而那份模块只在 `import.meta.env.DEV` 为真时被**动态**装载
 *    （装载条件见 `main.ts`；生产构建里 `dev/` 整族被摇掉）。看守它的是
 *    `tests/test_frontend_dev_seam.py` 的 `_SINGLE_CALL_ACTIONS`。
 * 2. 传 `null` 是卸载，不是「装了个永不通用的缝」。
 * 3. 不命中就交回真 fetch：替身只演它登记的分支，未覆盖通路必须打到网络上而不是静默成功。
 *
 * 与 JSON 通路那枚缝**刻意不合并**：那枚交换的是 `{status, envelope}`（一次读满的体），
 * 这一枚交换的是一条还在写的流。把两者并成一个 `respond()` 就得给「半开」造一个假形状。
 */
export type DevStreamFetch = (path: string, init: RequestInit) => Promise<Response>;

let devStreamFetch: DevStreamFetch | null = null;

export function setDevStreamFetch(next: DevStreamFetch | null): void {
  devStreamFetch = next;
}

/** 真发送。单独成函数是为了让上面那枚缝能写成一次 `??` 而不是分支，也是为了不让 `fetch` 脱绑。 */
async function browserFetch(path: string, init: RequestInit): Promise<Response> {
  return await fetch(path, init);
}

export interface ChatRunPayload {
  question: string;
  /** 缺省即开新会话；新会话 id 只在 `meta` 帧里出现，所以断流也至少拿到一次。 */
  sessionId?: number | null;
  kbIds?: number[] | null;
  /**
   * 本轮**请求**走哪条链。必填而不是可选：后端那一格有默认值（`fixed`），界面再留一个
   * 「没传」就等于留一条「发出去时到底选中了哪档」读不出来的通路——档位切换是要让人看见的
   * 功能，不是可以漏填的参数。值域只有 `enums.ts:CHAT_MODES` 那一族，不许在这里拼字面串。
   */
  mode: ChatMode;
}

export interface ChatStreamHandlers {
  onMeta(frame: MetaFrame): void;
  onDelta(text: string): void;
  onDone(frame: DoneFrame): void;
  /** 流已经开始之后的失败（`error` 帧）。 */
  onStreamError(frame: StreamErrorFrame): void;
  /** 传输层与协议层的失败：首字前的信封、网络断、序列违例。 */
  onTransportError(error: ApiError): void;
  onPing(): void;
  onAnomaly(note: string): void;
}

export interface ChatRunHandle {
  /** 用户点了「停止」。本机中断不发 `onTransportError`——那不是故障，是他做的事。 */
  abort(): void;
  /** resolve 于这一轮彻底结束（含失败与中断）。 */
  readonly settled: Promise<void>;
}

/**
 * 发起一轮流式问答。
 *
 * 返回句柄而不是 await 到底：界面要能立刻拿到「停止」按钮的落点，
 * 而把 abort 塞进调用方的闭包里就会出现第二套「谁负责 reader.cancel」。
 */
export function streamChat(
  payload: ChatRunPayload,
  handlers: ChatStreamHandlers,
): ChatRunHandle {
  const controller = new AbortController();
  let interrupted = false;

  const decoder = createStreamDecoder({
    onMeta: handlers.onMeta,
    onDelta: handlers.onDelta,
    onDone: handlers.onDone,
    onError: handlers.onStreamError,
    onPing: handlers.onPing,
    onAnomaly: handlers.onAnomaly,
  });

  const settled = (async (): Promise<void> => {
    const headers: Record<string, string> = {
      ...unsafeMethodHeaders('POST'),
      'Content-Type': 'application/json',
      Accept: SSE_MEDIA_TYPE,
    };
    let response: Response;
    try {
      response = await (devStreamFetch ?? browserFetch)(STREAM_PATH, {
        method: 'POST',
        headers,
        credentials: 'same-origin',
        signal: controller.signal,
        body: JSON.stringify({
          question: payload.question,
          session_id: payload.sessionId ?? null,
          kb_ids: payload.kbIds ?? null,
          // 逐请求选链，不是进程开关（`api/chat.py` 模块头第五节）；次序与端点形参一致。
          mode: payload.mode,
        }),
      });
    } catch (error) {
      if (interrupted) {
        return;
      }
      handlers.onTransportError(
        new ApiError({
          code: 'network_error',
          message: `问答请求未能送达服务端：${describe(error)}`,
          status: 0,
          requestId: null,
        }),
      );
      return;
    }

    if (!response.ok) {
      // 首字之前的那一支：信封在这里，状态码是真实的（401 / 403 / 404 / 422 / 500）。
      const error = await apiErrorFromResponse(response);
      if (error.status === 401) {
        reportUnauthorized(error);
      }
      handlers.onTransportError(error);
      return;
    }
    if (response.body === null) {
      // 有状态码没有体：今天的后端不会这样，但 `body === null` 在类型上是可达的，
      // 走到这里必须明说，否则界面停在「正在思考」而没有任何一句话解释。
      handlers.onTransportError(
        new ApiError({
          code: 'unexpected_response',
          message: '问答响应没有带回可读的内容流',
          status: response.status,
          requestId: requestIdOf(response),
        }),
      );
      return;
    }

    const stream = response.body;
    const reader = stream.getReader();
    try {
      for (;;) {
        const chunk = await reader.read();
        if (chunk.done) {
          break;
        }
        decoder.push(chunk.value);
      }
      decoder.finish(interrupted);
    } catch (error) {
      if (interrupted) {
        // 用户点的停止：`reader.read()` 是以 AbortError 拒绝的，半截正文已经渲染在界面上，
        // 这里不再补一句错误，否则「我停了它」会显示成「它坏了」。
        return;
      }
      if (error instanceof SseStreamViolation) {
        handlers.onTransportError(
          new ApiError({
            // 前端自造码：说的是「帧序列不合契约」，后端不会回它。
            code: 'stream_protocol_error',
            message: error.message,
            status: response.status,
            requestId: requestIdOf(response),
          }),
        );
        return;
      }
      handlers.onTransportError(
        new ApiError({
          code: 'network_error',
          message: `内容流中断：${describe(error)}`,
          status: 0,
          requestId: requestIdOf(response),
        }),
      );
    } finally {
      reader.releaseLock();
    }
  })();

  return {
    abort(): void {
      interrupted = true;
      controller.abort();
    },
    settled,
  };
}

function describe(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
