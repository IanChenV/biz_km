/**
 * 流式替身的**执行级**复核件（手工跑，不在 `make test`、不在 CI、不在 `make frontend-build`）。
 *
 * 它存在的理由是 Python 侧那道闸的天花板：`tests/test_frontend_stream_stub.py` 读源文本，
 * 证「替身按契约拼帧」，**不证那些字节能被 `frameParser.ts` 读回**。这一件证后半句，且它跑的是
 * **生产那条读流代码**（`streamChat` 本体），不是替身专用通路——那正是缝立项时的承诺。
 *
 * 为什么是手工件而不是第 ⑧ 道前端闸：CI 的 backend job 不装前端依赖，而 `make test` 这一族的
 * 既有纪律是「node 不在场就是红不是跳」（`tests/test_frontend_dev_seam.py` 头注）。把 node
 * 塞进默认门禁等于给全库加一个静默跳过的分支，代价比这一件的收益大。同一形状的先例是
 * `src/kb/tools/probe_*`：带前置、要人跑、退 0/1。
 *
 * 跑法（本机 node v22 实测；退 0 = 逐项通过，退 1 = 有任一项不通过）：
 *
 * ```bash
 * cd frontend && ./node_modules/.bin/esbuild scripts/selfcheck-stream-stub.ts \
 *   --bundle --platform=node --format=esm --target=node20 \
 *   "--define:import.meta.env={}" --outfile=/tmp/selfcheck-stream-stub.mjs \
 *   && node /tmp/selfcheck-stream-stub.mjs
 * ```
 *
 * 两件**不在这里演**的事，别把通过读成它们过了：一是真浏览器——node 的 `ReadableStream` /
 * `TextDecoder` 与 Chrome 是两套实现，所以这一件到的是「读流逻辑与帧序列正确」，不是
 * 「界面渲染正确」；二是真服务端——这里从头到尾没有一次网络请求，任何读数都不构成
 * `docs/api.md`「流式问答」那一节的后端事实。
 *
 * 本文件不在 `tsconfig.app.json` 的 include 里（那里只有 `src/**`），所以 `vue-tsc` **不检查它**。
 * 这是登记而不是疏忽：把它纳进类型门就要让一个手工件参与交付判定，而它的前置（node + 打包）
 * 与其余四道「读源码文本」型前端闸不是同一族。
 */

import type { ApiError } from '../src/api/envelope';
import type { ChatMode } from '../src/api/enums';
import { CHAT_MODES } from '../src/api/enums';
import { chatModeLabel } from '../src/shared/labels';
import type { DoneFrame, MetaFrame, StreamErrorFrame } from '../src/sse/frameParser';

/** 一轮读流的全部读数（界面拿到的就是这些，别的东西在界面上不存在）。 */
interface Outcome {
  deltas: string[];
  meta: MetaFrame | null;
  done: DoneFrame | null;
  streamError: StreamErrorFrame | null;
  transportError: ApiError | null;
  anomalies: string[];
  pingCount: number;
}

const notes: string[] = [];
let failures = 0;

function check(name: string, passed: boolean, detail: string): void {
  notes.push(`${passed ? 'PASS' : 'FAIL'} ${name} :: ${detail}`);
  if (!passed) {
    failures += 1;
  }
}

function fresh(): Outcome {
  return {
    deltas: [],
    meta: null,
    done: null,
    streamError: null,
    transportError: null,
    anomalies: [],
    pingCount: 0,
  };
}

/**
 * node 上没有 `window`，而 `shared/session.ts` 拼头部时会读 `window.localStorage` 取 CSRF 令牌。
 * 补一枚最小垫片：真模块那段本就按「拿不到就当没有」处理，这里不是测它，只是让头部拼装走下去。
 * 垫片必须先于被测模块存在，所以下面用的是动态 import 而不是顶层 import。
 */
function installDomShim(): void {
  const store = new Map<string, string>();
  (globalThis as unknown as { window: unknown }).window = {
    localStorage: {
      getItem: (key: string): string | null => store.get(key) ?? null,
      setItem: (key: string, value: string): void => {
        store.set(key, value);
      },
      removeItem: (key: string): void => {
        store.delete(key);
      },
    },
  };
}

installDomShim();

const { setDevStreamFetch, streamChat, SSE_MEDIA_TYPE } = await import('../src/sse/chatStream');
const { devStreamFetch } = await import('../src/dev/streamFixtures');
setDevStreamFetch(devStreamFetch);

function sink(outcome: Outcome) {
  return {
    onMeta(frame: MetaFrame): void {
      outcome.meta = frame;
    },
    onDelta(text: string): void {
      outcome.deltas.push(text);
    },
    onDone(frame: DoneFrame): void {
      outcome.done = frame;
    },
    onStreamError(frame: StreamErrorFrame): void {
      outcome.streamError = frame;
    },
    onTransportError(error: ApiError): void {
      outcome.transportError = error;
    },
    onPing(): void {
      outcome.pingCount += 1;
    },
    onAnomaly(note: string): void {
      outcome.anomalies.push(note);
    },
  };
}

/** 走生产读流跑一轮，返回它的全部读数。 */
async function runTurn(question: string, mode: ChatMode): Promise<Outcome> {
  const outcome = fresh();
  const handle = streamChat({ question, sessionId: null, kbIds: null, mode }, sink(outcome));
  await handle.settled;
  return outcome;
}

/** 替身交出的字节（不分帧，只看线格式本身）。 */
async function rawChunks(body: ReadableStream<Uint8Array> | null): Promise<Uint8Array[]> {
  if (body === null) {
    return [];
  }
  const reader = body.getReader();
  const collected: Uint8Array[] = [];
  for (;;) {
    const next = await reader.read();
    if (next.done === true) {
      break;
    }
    collected.push(next.value);
  }
  reader.releaseLock();
  return collected;
}

// --- 1. 两档都逐块到达，且 `chain` 跟着请求换（路线图任务 2 第 ② 格的产品面说法）---

const agentTurn = await runTurn('替身：周末的规则是什么', 'agent');
const fixedTurn = await runTurn('替身：报销额度是多少', 'fixed');

check(
  'agent 档逐块到达',
  agentTurn.deltas.length >= 3 && agentTurn.transportError === null,
  `delta ${agentTurn.deltas.length} 块，终帧在场=${agentTurn.done !== null}`,
);
check(
  '固定管线同样逐块到达',
  fixedTurn.deltas.length >= 3 && fixedTurn.transportError === null,
  `delta ${fixedTurn.deltas.length} 块`,
);
check(
  '两档帧序都是 meta 首帧 + done 终帧且无协议违例',
  agentTurn.meta !== null &&
    agentTurn.done !== null &&
    agentTurn.anomalies.length === 0 &&
    fixedTurn.meta !== null &&
    fixedTurn.done !== null &&
    fixedTurn.anomalies.length === 0,
  `agent anomalies=${JSON.stringify(agentTurn.anomalies)} / fixed anomalies=${JSON.stringify(fixedTurn.anomalies)}`,
);
check(
  'chain 取自请求而不是写死',
  agentTurn.meta?.chain === 'agent' && fixedTurn.meta?.chain === 'fixed',
  `agent→${String(agentTurn.meta?.chain)}，fixed→${String(fixedTurn.meta?.chain)}`,
);
check(
  '流式拼接与终帧正文同句',
  agentTurn.deltas.join('') === (agentTurn.done?.content ?? ''),
  `拼接 ${agentTurn.deltas.join('').length} 字，终帧 ${String(agentTurn.done?.content ?? '').length} 字`,
);
// 判据是「**每档首块**带字样」而不是「每一块都带」：后者是我在写这一件时自己加严的主张，
// 首跑就红了（agent 档第二、三块只说「本机」「离线世界」，没有那三个字）。真正被 Python 侧
// 钉住的纪律是**每档正文里出现一次**（`tests/test_frontend_stream_stub.py::test_every_stub_answer_says_it_is_a_stub`），
// 而界面第一块就先画上这一句已足够挡住「截图被当成服务端读数」。别把加严版当契约抄进台账。
check(
  '每档首块带「替身」字样，且拼接全文也带',
  (agentTurn.deltas[0] ?? '').includes('替身') &&
    (fixedTurn.deltas[0] ?? '').includes('替身') &&
    agentTurn.deltas.join('').includes('替身') &&
    fixedTurn.deltas.join('').includes('替身'),
  `agent 首块「${agentTurn.deltas[0] ?? ''}」`,
);

// --- 2. 替身不编数、不演后端不发的帧（规矩 10 落在帧上）---

check(
  '账目三格是 null 而不是 0，引用是空表',
  agentTurn.done?.tokens_input === null &&
    agentTurn.done?.tokens_output === null &&
    agentTurn.done?.latency_ms === null &&
    agentTurn.done?.citations.length === 0,
  `tokens_input=${String(agentTurn.done?.tokens_input)} tokens_output=${String(agentTurn.done?.tokens_output)} latency_ms=${String(agentTurn.done?.latency_ms)} citations=${agentTurn.done?.citations.length ?? 'n/a'}`,
);
check(
  '本轮零 ping、零 error 帧',
  agentTurn.pingCount === 0 && agentTurn.streamError === null,
  `ping=${agentTurn.pingCount} streamError=${agentTurn.streamError === null ? '无' : '在场'}`,
);

// --- 3. 汉字真的被切在 chunk 边界上（这是 `frameParser.ts` 头注第一条的立项理由）---

const streamBody = await devStreamFetch('/v1/chat/stream', {
  method: 'POST',
  body: JSON.stringify({ question: '替身：一块汉字会被切成两段', mode: 'agent' }),
});
const pieces = await rawChunks(streamBody.body);
// 判据是「**下一块的第一字节**是 UTF-8 续字节（10xxxxxx）」，不是「上一块的最后一字节是续字节」。
// 后者是个假判据：汉字在 JSON 里是相邻的，「切在某个字符之前」同样让前一块以续字节收尾，
// 于是它把「切在字外面」也数成切口。首跑用错这一枚，是被变异 N2（把切口改成落在首字节上）
// 量出来的——那发本该红而它绿了。第 0 块前面什么都没有，故从 1 起。
const edges = pieces.slice(1).filter((piece) => {
  const first = piece[0];
  return first !== undefined && (first & 0xc0) === 0x80;
}).length;
const totalBytes = pieces.reduce((sum, piece) => sum + piece.length, 0);
check(
  '确有 chunk 落在多字节字符中间',
  pieces.length > 1 && edges > 0,
  `${pieces.length} 块 / ${totalBytes} 字节里有 ${edges} 处切口`,
);
const joined = new Uint8Array(totalBytes);
let offset = 0;
for (const piece of pieces) {
  joined.set(piece, offset);
  offset += piece.length;
}
const decodedText = new TextDecoder().decode(joined);
check(
  '整段字节重新解码不留替换字符，且帧模板在场',
  !decodedText.includes('\uFFFD') &&
    decodedText.includes('event: meta') &&
    decodedText.includes('event: delta') &&
    decodedText.includes('event: done'),
  `解码 ${decodedText.length} 字，delta 帧 ${decodedText.split('event: delta').length - 1} 次`,
);
check(
  '线格式逐字是 `event: <名>\\ndata: <一行 JSON>\\n\\n`',
  decodedText.split('\n\n').every((block) => block === '' || /^event: \w+\ndata: [^\n]*$/.test(block)),
  `分帧 ${decodedText.split('\n\n').length - 1} 段`,
);

// --- 4. 首字之前的两支走信封，且**不**开流；界面读到的是同一套错误码词汇 ---

const badModeTurn = await runTurn('替身：越界档位', 'hybrid' as ChatMode);
check(
  '越界档位经界面是 transportError 而不是断流',
  badModeTurn.transportError !== null && badModeTurn.deltas.length === 0 && badModeTurn.meta === null,
  `code=${badModeTurn.transportError?.code ?? '无'} status=${badModeTurn.transportError?.status ?? 'n/a'}`,
);
check(
  '那一发的码与逐字段原因是 422 / validation_failed / body.mode',
  badModeTurn.transportError?.status === 422 &&
    badModeTurn.transportError?.code === 'validation_failed' &&
    badModeTurn.transportError?.problems[0]?.field === 'body.mode',
  `problems=${JSON.stringify(badModeTurn.transportError?.problems ?? [])}`,
);

const ghostTurn = fresh();
const ghostHandle = streamChat(
  { question: '替身：续一场不存在的会话', sessionId: 9999, kbIds: null, mode: 'fixed' },
  sink(ghostTurn),
);
await ghostHandle.settled;
check(
  '会话读不到是 404 + not_found，且一个 delta 都没吐',
  ghostTurn.transportError?.status === 404 &&
    ghostTurn.transportError?.code === 'not_found' &&
    ghostTurn.deltas.length === 0,
  `code=${ghostTurn.transportError?.code ?? '无'} status=${ghostTurn.transportError?.status ?? 'n/a'}`,
);

const notJson = await devStreamFetch('/v1/chat/stream', { method: 'POST', body: '不是 JSON' });
check(
  '送不上 JSON 体也是信封 422 而不是崩',
  notJson.status === 422 && notJson.headers.get('content-type') === 'application/json',
  `status=${notJson.status} content-type=${String(notJson.headers.get('content-type'))}`,
);

// --- 5. 停止按钮那一支：拒绝而不是收尾（替身走 controller.error 与真 fetch 同形）---

const aborted = fresh();
let abortHandle: { abort(): void; settled: Promise<void> } | null = null;
let alreadyAborted = false;
const abortSink = {
  ...sink(aborted),
  onDelta(text: string): void {
    aborted.deltas.push(text);
    if (!alreadyAborted && abortHandle !== null) {
      alreadyAborted = true;
      abortHandle.abort();
    }
  },
};
abortHandle = streamChat({ question: '替身：读到一半就停', sessionId: null, kbIds: null, mode: 'agent' }, abortSink);
await abortHandle.settled;
const fullLength = agentTurn.done?.content.length ?? 0;
check(
  '中断不报传输错误、不落终帧、只留半截正文',
  aborted.transportError === null && aborted.done === null && aborted.deltas.length >= 1,
  `delta ${aborted.deltas.length} 块，transportError=${aborted.transportError === null ? '无' : aborted.transportError.code}`,
);
check(
  '中断那一轮确实没读完整段',
  aborted.deltas.join('').length > 0 && aborted.deltas.join('').length < fullLength,
  `半截 ${aborted.deltas.join('').length} 字 < 全段 ${fullLength} 字`,
);

// 上面两发经 `streamChat` 量不到「拒绝还是收尾」这一格：替身中断时若改走 `close()`，
// `interrupted` 已经为真，于是读循环正常结束、`decoder.finish(true)` 跳过违例，**外面一样安静**。
// 而 `streamFixtures.ts` 里那句「`close()` 会让真网络上不存在的那个 catch 结构性到不了」
// 是一条**关于读侧怎么拒绝**的主张，只能绕开 `streamChat` 直接量。这一发就是为它立的
// （变异 N5 首跑量出：不加它，把 `error()` 改成 `close()` 全绿）。
const probeController = new AbortController();
const probeResponse = await devStreamFetch('/v1/chat/stream', {
  method: 'POST',
  body: JSON.stringify({ question: '替身：中断要看读侧怎么拒绝', mode: 'agent' }),
  signal: probeController.signal,
});
const probeReader = probeResponse.body?.getReader();
await probeReader?.read();
probeController.abort();
let rejection = '没有拒绝';
try {
  const next = await probeReader?.read();
  rejection = next?.done === true ? '以 done 正常收尾' : '又给了一块数据';
} catch (error) {
  rejection = error instanceof Error ? `${error.name}：${error.message}` : String(error);
}
probeReader?.releaseLock();
check(
  '中断时读侧是**拒绝**（AbortError）而不是自然收尾',
  rejection.startsWith('AbortError'),
  rejection,
);

// --- 6. 缝只在登记路径上工作（走错路径要当场知道，而不是静默打到网络上）---

let offPath = '没有抛';
try {
  await devStreamFetch('/v1/chat', { method: 'POST', body: '{}' });
} catch (error) {
  offPath = error instanceof Error ? error.message : String(error);
}
check('送错路径当场抛而不是静默放行', offPath !== '没有抛', offPath);

// --- 7. 卸载缝之后不再拦截（`setDevStreamFetch(null)` 是卸载而不是「永不通用的缝」）---

setDevStreamFetch(null);
const unloaded = fresh();
const unloadHandle = streamChat(
  { question: '替身：缝已卸载', sessionId: null, kbIds: null, mode: 'fixed' },
  sink(unloaded),
);
await unloadHandle.settled;
// 真 fetch 在 node 上拿到相对路径会以「URL 解析失败」收场，而 `streamChat` 把它收成
// `network_error`。所以这一发的判据是**它没有替身应答**（零 delta + 网络错），而不是它报了哪一种错。
check(
  '卸载缝之后不再由替身应答',
  unloaded.deltas.length === 0 && unloaded.meta === null && unloaded.transportError?.code === 'network_error',
  `code=${unloaded.transportError?.code ?? '无'} status=${unloaded.transportError?.status ?? 'n/a'}`,
);

// --- 8. 服务端回一枚界面**认不出**的链路值：原样交回而不折档 ---

// 立项理由：`rules/web.md` 第 9 格那条纪律（认不出的枚举值原样显示，不许折进最近的一档）
// 此前在流式这一族**一个载体都没有**——译名表 `CHAT_MODE_LABELS` 声明成
// `Readonly<Record<string, string>>`，少一档 / 多一档 / 键名打错，`vue-tsc` 与 `vite build`
// 双双绿，而 `render()` 的宽进兜底会把它们全演成「原样显示」。「原样显示」是一句**行为主张**，
// 读源文本的闸证不了它，只有把一帧 `chain: 'hybrid'` 真喂进生产读流才证得到。
// 这一发钉的是三件事：分帧器不收窄（`MetaFrame.chain` 标 `string` 而非 `ChatMode`）、
// 译名函数对认不出的值交回原串、控件值域仍只两档（认得出≠选得出，两件事不许并成一格）。
const foreign = fresh();
const foreignQuestion = '替身：服务端回了一枚没登记的档位';
setDevStreamFetch(async (): Promise<Response> => {
  const meta = {
    session_id: 91,
    message_id: 402,
    model: 'qwen3.8-flash',
    acl_version: 1,
    chain: 'hybrid',
  };
  const wire =
    `event: meta\ndata: ${JSON.stringify(meta)}\n\n` +
    `event: delta\ndata: ${JSON.stringify({ text: foreignQuestion.slice(0, 4) })}\n\n` +
    `event: delta\ndata: ${JSON.stringify({ text: foreignQuestion.slice(4) })}\n\n`;
  return new Response(new Blob([wire]).stream(), {
    status: 200,
    headers: { 'Content-Type': SSE_MEDIA_TYPE },
  });
});
const foreignHandle = streamChat(
  { question: foreignQuestion, sessionId: null, kbIds: null, mode: 'agent' },
  sink(foreign),
);
await foreignHandle.settled;
// 交回缝，免得这一发的世界漏进后面任何一发。
setDevStreamFetch(devStreamFetch);
check(
  '认不出的 `chain` 原样交回分帧器（不折档、不丢帧）',
  foreign.meta?.chain === 'hybrid' && foreign.deltas.length === 2,
  `meta.chain=${foreign.meta?.chain ?? '缺席'}，delta ${foreign.deltas.length} 块，` +
    `终帧在场=${foreign.done !== null}`,
);
// **这一发原本要钉的主张是假的，而它是本通自己写下又当场否证的**（同 格 13 那一课：
// 「读到没有用例覆盖」不等于「读到静默通路」）。我先按「缺终帧会被演成答完了」立项，
// 跑出来是「零异常」——真因不是漏判，而是 `frameParser.ts:finish` 早已
// `throw SseStreamViolation('流结束但没有终帧…')`，`chatStream.ts` 把它收成
// `stream_protocol_error`。所以**这一族缺的从来不是判定，是载体**：
// 读源文本的闸只把 `stream_protocol_error` 记进码表，没有任何一件东西跑过这一支。
// 于是断言翻向，钉三样：它**出声**、出声在 **transportError 而不是 anomaly**（两支话术与
// 处置人不同，并成一支就丢了「该查上游还是该查我方拼装」）、且**半截正文不被撤掉**。
check(
  '缺终帧出声：走 transportError 且错误码是前端自造的帧序列违例',
  foreign.transportError?.code === 'stream_protocol_error' &&
    (foreign.transportError?.message ?? '').includes('终帧'),
  `code=${foreign.transportError?.code ?? '无'} message=${foreign.transportError?.message ?? '无'}`,
);
check(
  '缺终帧那一轮正文仍在而不被整段撤掉',
  foreign.deltas.join('').length > 0 && foreign.meta !== null,
  `已渲染 ${foreign.deltas.join('').length} 字，meta=${foreign.meta !== null}`,
);
// 反向钉分派：缺终帧**不进** anomalies。它今天不进，而这条不钉的话，
// 下一次有人把违例改判成「软提醒」就会同时改掉界面话术而零红。
check(
  '缺终帧走的是硬失败而不是软提醒（分派只有一支）',
  foreign.anomalies.length === 0,
  `anomalies=${JSON.stringify(foreign.anomalies)}`,
);
check(
  '译名函数对认不出的值交回原串，对空串交回空值话术',
  chatModeLabel('hybrid') === 'hybrid' && chatModeLabel('') === '（空值）',
  `hybrid -> ${chatModeLabel('hybrid')}；空串 -> ${chatModeLabel('')}`,
);
check(
  '控件值域仍只两档：认得出不等于选得出',
  CHAT_MODES.length === 2 && !(CHAT_MODES as readonly string[]).includes('hybrid'),
  `CHAT_MODES=${CHAT_MODES.join('/')}，hybrid 在值域内=${(CHAT_MODES as readonly string[]).includes('hybrid')}`,
);

console.log(notes.join('\n'));
console.log(failures === 0 ? `\n全部通过（${notes.length} 项）` : `\n${failures} 项未通过（共 ${notes.length} 项）`);
if (failures > 0) {
  process.exitCode = 1;
}
