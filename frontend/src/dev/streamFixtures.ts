// 替身世界的**流式应答**：把 `sse/chatStream.ts` 那枚缝翻译成一条条真的 SSE 字节。
//
// 为什么换 fetch 而不是换「读流」：`chatStream.ts` 里那四支判定（首字之前的 `!response.ok`、
// `body === null`、逐 chunk 读、`abort`）才是本轮要演的东西。替身交回来的仍是一枚真 `Response`，
// 于是它们在离线世界与真网络上跑的是**同一批代码**；若另起一条「替身专用」的读流通路，
// 分帧、半截汉字、终帧缺失这一族就恰好留在替身 coverage 之外——而那正是它立项的理由。
// （2026-12-22 格 15，前因与射程见 `.claude/rules/web.md`「替身层演的是哪几种档位」与
// `docs/progress/p8-round3.md` 格 15。）
//
// 三条它**不**证明的事，写在代码旁边而不是只写在台账里：
//
// 1. 它不证明这些字节能被 `frameParser.ts` 读回。看守本文件的是 Python 侧的结构闸
//    （`tests/test_frontend_stream_stub.py`，读源文本、不执行替身），执行级读数走一份手工复核件
//    （`frontend/scripts/selfcheck-stream-stub.ts`，既不在 `make test` 也不在 CI）。
// 2. 它不产生任何服务端读数。正文里每一句都是编的，且每一档都带「替身」字样——
//    这条纪律挡的不是 bug 而是**抄读数**（同一判例：`test_frontend_dev_seam.py` 的替身展示名）。
// 3. 它不演 `error` 帧与 `ping`：前者两支触发（链路失败、预算耗尽）都在真链路深处，
//    后者在 `src/kb/api/stream.py` 有名字零发射点。欠账由 `dev/bypass.ts` 的 `declareDevGap` 出声。
//
// 取钟在本文件里同样是禁的（`test_frontend_dev_seam.py` 的名单自 2026-12-22 起由 glob 派生，
// 本文件因此自动在射程内）：逐块到达的间隔用的是常量 `DEV_STREAM_CHUNK_GAP_MS`，不是时间戳，
// 所以两次刷新的帧序与内容完全一致，只有墙钟间隔是本机节奏。
//
// 替身的端点：`POST /v1/chat/stream`（`docs/api.md`「流式问答」小节）。

import type { Envelope, Meta, Problem } from '../api/envelope';
import { CHAT_MODES, DEFAULT_CHAT_MODE, isKnown, type ChatMode } from '../api/enums';
import { SSE_MEDIA_TYPE, STREAM_PATH, type DevStreamFetch } from '../sse/chatStream';
import type { DoneFrame, MetaFrame } from '../sse/frameParser';
import { problemEntry, problemsMeta } from './projections';
import { WORLD_QA_SESSIONS } from './world';

/**
 * 问句上界，**是抄的第二份**：真值在 `src/kb/services/agent/tools/kb_search.py:MAX_QUERY_CHARS`。
 *
 * 与 `fixtures.ts` 的 `AUDIT_*` 那一族同一档：抄它只为让替身**不比后端宽松**（要在离线时演出那发
 * 422）。这几枚数字自 2026-12-24 起由 `tests/test_frontend_stub_limits.py` 与后端现值对拍，
 * 后端改了这里会红而不是静默变旧。所以别把它引出 `dev/` 之外，页面一律不读它。
 *
 * 一条容易读歪的事实：后端**没有为「问句」另写上界**——`api/chat.py` 与 `api/search.py` 都是
 * import 这一枚进 `Body(max_length=…)`，所以问答的问句上限与 agent 工具那一跳的 query 上限
 * 今天是同一个常量。真要分家得先改后端两处，不是改这里。
 *
 * 一处**已知不等价**：这里用 `string.length`（UTF-16 码元），后端用 Python 的字符数。
 * 中日韩正文两边一致，emoji 与增补平面字会让替身**更严**（先 422）。不修：修它要在替身里
 * 写一段 `[...question].length`，而那条式子同样没有闸读。
 */
const QUESTION_MAX_CHARS = 512;

/** 帧里 `model` / `requested_model` 的取值：带「替身」字样，且两格同值 ⇒ `is_degraded` 才是假。 */
const DEV_STREAM_MODEL = '替身模型';
/**
 * 新会话与问题行的坐标。取 9xxx 段是刻意的：`world.ts` 里会话只到 4、消息只到 105，
 * 借用那一段就会让「这一场会话」在历史读端里长得像已落库的一行（而替身根本不落库）。
 */
const DEV_STREAM_NEW_SESSION_ID = 9001;
const DEV_STREAM_QUESTION_MESSAGE_ID = 9101;
/** 会话首轮的答案序标；替身不落库，所以续聊也恒 1（真服务端按会话内行数递增）。 */
const DEV_STREAM_ANSWER_ORDINAL = 1;
const DEV_STREAM_ACL_VERSION = 1;
/** 答案行的 `role`，取 `api/enums.ts:MESSAGE_ROLES` 的第二枚值（在此写死是为了不造索引表达式）。 */
const DEV_STREAM_ANSWER_ROLE = 'assistant';

/** 相邻两块之间的间隔：界面「逐块到达」的观感全部来自它，与上游无关。 */
const DEV_STREAM_CHUNK_GAP_MS = 120;

/**
 * 两档的正文。**键集与 `src/kb/api/chat.py:ChatMode` 双向相等**——那枚 `Literal` 加第三档而这里
 * 没跟上，症状是离线世界对那一档演不出东西，而横幅不会说这句话（闸：
 * `tests/test_frontend_stream_stub.py::test_the_tier_table_equals_the_backend_literal`）。
 *
 * 每档至少三块，是为了让「delta 有多块」这件事在界面上看得见；正文里那句
 * 「自 2026-12-21 起两档都发 delta」是**事实而不是愿望**：更早那一版 agent 档整段只在 `done` 里，
 * 于是「agent 不流式」这个已修好的形状会在替身世界里被重新演成现状。
 */
const TIER_ANSWERS: Readonly<Record<ChatMode, readonly string[]>> = {
  fixed: [
    '替身答案（固定管线）：这一轮演的是「检索 → 重排 → 生成」那条链。',
    '它没有真索引也没有真上游，所以下面每一句都是编的，不许抄进台账。',
    '逐块到达是本轮要演的那一格——你正在读的这一块之前，还有过一块。',
  ],
  agent: [
    '替身答案（agent 链路）：这一轮演的是「决策 → 工具 → 再决策 → 生成」。',
    '工具跳数与账目三格在本机都没有来源，所以引用列表是空的、token 与延迟留 null（不是 0）。',
    '自 2026-12-21 起两档都发 delta，于是「agent 档不流式」这个旧形状在离线世界也演不出来。',
  ],
};

/**
 * `POST /v1/chat/stream` 的**线上形状**（不是内部类型）：键名取自 `chat_stream` 的 `Body` 形参，
 * 由闸与端点签名双向对拍。替身读的就是这份，于是「前端改了线协议而服务端没跟上」在替身眼里
 * 与在服务端眼里是同一件事——它只会少一帧，不会静默成功。
 *
 * 全部标 `?` 且值型 `unknown`：替身看见的是客户端发出来的字节，任何一格都可能是没填、`null`、
 * 布尔或串。在这里写 `question: string` 等于假设客户端守规矩。
 */
interface WireChatRequest {
  question?: unknown;
  session_id?: unknown;
  kb_ids?: unknown;
  mode?: unknown;
}

const BYTE_ENCODER = new TextEncoder();

/**
 * 一帧的线格式。逐字照抄 `src/kb/api/stream.py:encode_sse`：`event: <名>\ndata: <一行 JSON>\n\n`，
 * 且 `JSON.stringify` 与后端 `json.dumps(ensure_ascii=False)` 同侧——都不把汉字转义成 `\uXXXX`，
 * 否则替身就演不出「多字节字符被切在 chunk 边界上」那一发。
 *
 * 第二参标 `object` 而不是 `Record<string, unknown>`：`MetaFrame` / `DoneFrame` 是 interface，
 * 而 TS 不给 interface 隐式索引签名，写成 `Record` 是当场 TS2345。
 */
function sseFrame(event: string, data: object): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

/** `meta` 帧载荷。键集由闸对拍后端 `stream.meta_frame` 的产物，多一格少一格都红。 */
function streamMetaFrame(chain: string, sessionId: number, messageId: number, aclVersion: number): MetaFrame {
  return {
    session_id: sessionId,
    message_id: messageId,
    model: DEV_STREAM_MODEL,
    acl_version: aclVersion,
    chain: chain,
  };
}

/**
 * `done` 帧载荷。账目三格**恒 null、引用恒空**，这不是省事而是规矩 10 落在帧上：
 * 后端交 null 说的是「没记账」，替身编一个 128 就会长出一条只能从离线世界抄进台账的假读数。
 */
function streamDoneFrame(content: string, role: string, ordinal: number): DoneFrame {
  return {
    content: content,
    model: DEV_STREAM_MODEL,
    requested_model: DEV_STREAM_MODEL,
    is_degraded: false,
    refusal_reason: null,
    degraded_codes: [],
    citations: [],
    tokens_input: null,
    tokens_output: null,
    latency_ms: null,
    role: role,
    ordinal: ordinal,
  };
}

/**
 * 把一帧的字节切成两段，切口落在**一个汉字的中间**。
 *
 * 演的是 `frameParser.ts` 头注第一条：`TextDecoder` 漏了 `{stream: true}` 时的症状是低频乱码尾字，
 * 而它只在「正好切在多字节中间」时出现。不切它就永远演不到——这就是本函数存在的全部理由。
 * 取中点之后第一个续字节（`10xxxxxx`）而不是随机位置：替身的帧序要每次刷新都一样。
 */
function splitFrame(bytes: Uint8Array): readonly Uint8Array[] {
  const from = Math.floor(bytes.length / 2);
  for (let index = from; index + 1 < bytes.length; index += 1) {
    const at = bytes[index];
    if (at !== undefined && (at & 0xc0) === 0x80) {
      return [bytes.slice(0, index), bytes.slice(index)];
    }
  }
  return [bytes];
}

/** 整轮要写出的字节块序列：`meta → delta×n（每块再切一刀）→ done`。 */
function chunkList(tier: ChatMode, sessionId: number): readonly Uint8Array[] {
  const pieces = TIER_ANSWERS[tier];
  const frames: string[] = [
    sseFrame('meta', streamMetaFrame(tier, sessionId, DEV_STREAM_QUESTION_MESSAGE_ID, DEV_STREAM_ACL_VERSION)),
  ];
  for (const piece of pieces) {
    frames.push(sseFrame('delta', { text: piece }));
  }
  frames.push(sseFrame('done', streamDoneFrame(pieces.join(''), DEV_STREAM_ANSWER_ROLE, DEV_STREAM_ANSWER_ORDINAL)));

  const chunks: Uint8Array[] = [];
  for (const frame of frames) {
    for (const part of splitFrame(BYTE_ENCODER.encode(frame))) {
      chunks.push(part);
    }
  }
  return chunks;
}

/** 停止按钮在真 fetch 上造出的那一枚：名字与 `instanceof DOMException` 都要对得上。 */
function abortError(): DOMException {
  return new DOMException('替身世界里这一轮被停止按钮切断', 'AbortError');
}

/**
 * 逐块交出的流。
 *
 * 中断这一支走 `controller.error(AbortError)` 而不是 `close()`，为的是与真 fetch 同形：
 * 浏览器 abort 一个 `fetch` 之后 `reader.read()` 是**拒绝**的，`chatStream.ts` 靠
 * `if (interrupted) return` 把「我停了它」与「它坏了」分开——`close()` 会让那条 catch 结构性
 * 到不了，于是替身演的是一个真网络上不存在的收尾。
 */
function byteStream(
  chunks: readonly Uint8Array[],
  signal: AbortSignal | null | undefined,
): ReadableStream<Uint8Array> {
  let index = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let ended = false;
  let settle: ((reason?: unknown) => void) | null = null;

  const clear = (): void => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  };

  const halt = (reason?: unknown): void => {
    if (ended) {
      return;
    }
    ended = true;
    clear();
    const sink = settle;
    settle = null;
    if (sink !== null) {
      sink(reason);
    }
  };

  const stream = new ReadableStream<Uint8Array>({
    start(controller): void {
      settle = (reason?: unknown): void => {
        if (reason === undefined) {
          controller.close();
          return;
        }
        controller.error(reason);
      };
      const step = (): void => {
        const next = chunks[index];
        if (next === undefined) {
          halt();
          return;
        }
        index += 1;
        controller.enqueue(next);
        timer = setTimeout(step, DEV_STREAM_CHUNK_GAP_MS);
      };
      step();
    },
    // 读侧先走（body 被取消）时不由我们补 close：那已经是另一个状态了。
    cancel(): void {
      ended = true;
      settle = null;
      clear();
    },
  });

  if (signal !== null && signal !== undefined) {
    if (signal.aborted) {
      halt(abortError());
    } else {
      const onAbort = (): void => {
        halt(abortError());
      };
      signal.addEventListener('abort', onAbort, { once: true });
    }
  }
  return stream;
}

/** 首字之前的失败：统一信封 + 真实状态码，与 `docs/api.md` 的失败体逐字同形。 */
function jsonEnvelope(status: number, code: string, message: string, meta?: Meta): Response {
  const envelope: Envelope<null> =
    meta === undefined
      ? { success: false, error: { code, message } }
      : { success: false, error: { code, message }, meta };
  return new Response(JSON.stringify(envelope), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

/**
 * 体读得出三种**后端各有独立形状**的结果，所以这里分三档而不是一句 `null`：
 *
 * - `object` —— 正常那一支，交给 `wireIssues` 逐字段判。
 * - `scalar` —— 解得开但**不是对象**（`7` / `"x"` / `[1,2]` / `null` 四种实测同形）：后端逐格交
 *   `Field required`，**连有默认值的三格也算**（机制：FastAPI 在逐字段循环里 `body.get(...)` 抛
 *   `AttributeError` 就按该格记一条 missing，`null` 也走这一支）。数组落这里而不是 `object`——
 *   前一版把 `[1,2]` 当成对象放过，于是替身只报 `body.question` 而真后端报四格。
 * - `broken` —— **压根解不开**：后端交的是 `body.<字符偏移>` + `JSON decode error`，
 *   与上面两档都不同形（偏移不是字段名）。取法见 `decodeOffset`。
 *
 * - `empty` —— **压根没有体**（空串，或 `undefined` / `Blob` 这类页面发不出的形状）：后端只交
 *   `body.question` 一枚，因为只有它没有 Python 侧默认值（体缺席时不进那个 `AttributeError` 支路，
 *   另三格的默认值照常生效）。**它与 `scalar` 差三行，不能并**——并了就是替身演严。
 *   这一档在页面上没有生产者（`sse/chatStream.ts` 恒发 `JSON.stringify`），留着是因为它一秒就能
 *   被手发改出来，而「演严」在 DEV 读起来与「后端也这么判」逐字同形。
 */
type WireRead =
  | { readonly kind: 'object'; readonly wire: WireChatRequest }
  | { readonly kind: 'scalar' }
  | { readonly kind: 'empty' }
  | { readonly kind: 'broken'; readonly offset: number };

function readWire(init: RequestInit): WireRead {
  const raw = init.body;
  if (typeof raw !== 'string' || raw === '') {
    return { kind: 'empty' };
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (error: unknown) {
    return { kind: 'broken', offset: decodeOffset(error, raw) };
  }
  if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
    return { kind: 'scalar' };
  }
  return { kind: 'object', wire: parsed as WireChatRequest };
}

/**
 * 坏 JSON 的偏移：**能取到就取，取不到退成串尾**。
 *
 * V8 的 `SyntaxError.message` 带「… at position N」（实测 `{oops` → 1、
 * `{"question": "x" , ,}` → 19，与后端那一格逐字同值），而 JavaScriptCore（Safari）那句里没有
 * 位置，于是退成 `raw.length`（实测后端对 `{"question": ` 与 `[1,` 交的就是串尾长度 13 / 3）。
 * **所以这一格的后缀不承重**：两侧只在「它是 `body.` 开头的一格」上同形，页面也只按前缀认它。
 */
function decodeOffset(error: unknown, raw: string): number {
  const message = error instanceof Error ? error.message : '';
  const match = /at position (\d+)/.exec(message);
  return match === null ? raw.length : Number(match[1]);
}

/**
 * 体不在对象档时交回的那几行，全部来自实测（2026-12-24 真 `create_app()`，逐格
 * `body.question` / `body.session_id` / `body.kb_ids` / `body.mode`）。
 *
 * `scalar` 档**连有默认值的三格也算 `Field required`**，`empty` 档只算 `question` 一枚——两档差三行
 * 的机制写在 `readWire` 的文件头。写成一张表而不是循环，是因为「哪几格算必填」在替身这一侧没有
 * 可推导的来源（后端签名里的 Python 默认值读不到），抄成循环就是把它推给下一个读者再猜一次。
 */
const SCALAR_BODY_PROBLEMS: readonly Problem[] = [
  problemEntry('body.question', 'Field required'),
  problemEntry('body.session_id', 'Field required'),
  problemEntry('body.kb_ids', 'Field required'),
  problemEntry('body.mode', 'Field required'),
];

const EMPTY_BODY_PROBLEMS: readonly Problem[] = [problemEntry('body.question', 'Field required')];

/**
 * 三档非对象体各自的问题；`object` 档不回东西（交给 `wireIssues` 逐字段判）。
 *
 * 交回的是**新数组**而不是那两张共享常量：`Meta.problems` 今天钉的是可变的 `Problem[]`
 * （`api/envelope.ts`，2026-12-24 第一次跑前端构建量到的——直接把常量表递进去在类型层就过不去）。
 * 按 `readonly` 收窄 `Meta` 会一路顶到 `api/client.ts` 的 `ApiError`，那是另一格的裁决，不在这里顺带。
 */
function bodyProblems(read: WireRead): Problem[] {
  if (read.kind === 'broken') {
    return [problemEntry(`body.${read.offset}`, 'JSON decode error')];
  }
  return [...(read.kind === 'scalar' ? SCALAR_BODY_PROBLEMS : EMPTY_BODY_PROBLEMS)];
}

/** 一枚 id 的严格形状：与 `api/fields.py:RequestId`（`gt=0` + `strict=True`）同判据。 */
function idIssue(value: unknown): string | null {
  if (typeof value !== 'number' || !Number.isInteger(value)) {
    return 'Input should be a valid integer';
  }
  if (value <= 0) {
    return 'Input should be greater than 0';
  }
  return null;
}

/**
 * 拼出 pydantic 那句枚举理由：它是由成员值拼出来的，不是固定句子（实测两档时为
 * `Input should be 'fixed' or 'agent'`，三档会是 `'a', 'b' or 'c'`）。
 *
 * 为什么不在调用点抄字面：抄死就多一枚**没人对拍的第二真值源**——第三档 mode 进来时这一句会
 * 静默说错话，而它说错话的形状与说对时逐字同形（都是一行英文）。值域只有一枚来源
 * `api/enums.ts:CHAT_MODES`（它与后端枚举的对拍在 `tests/test_frontend_contract.py`）。
 */
function pydanticEnumReason(values: readonly string[]): string {
  const quoted = values.map((item) => `'${item}'`);
  const last = quoted[quoted.length - 1] ?? '';
  const head = quoted.slice(0, -1).join(', ');
  return `Input should be ${head === '' ? last : `${head} or ${last}`}`;
}

/**
 * 逐字段原因。三处刻意的形状：
 *
 * - **`question=" "`（只有空白）替身也不挡**：后端 `min_length=1` 今天挡不住它，替身加一道
 *   更严的闸就等于「离线全绿而真服务端白烧一次 embedding」（`chat_stream` docstring 自己登记了
 *   这一格未收口）。替身不许比后端严格，正如不许比后端宽松。
 * - **上界 `BIGINT_SIGNED_MAX` 不演**：它要的是「替身里再抄一枚大整数常量」，而那枚常量同样没闸读。
 * - **`reason` 是给人看的英文整句**，页面只原样画它、不按它分支（`rules/web.md` 第 3 格）。
 *   下面这几串 2026-12-24 逐格对过真后端读数（八档：缺格、非串、上下界、非整数、`gt=0`、非数组、
 *   枚举，判据同 `bodyProblems` 那一段）——但**对过不等于有闸**：那句话的现量与口径写在
 *   `queryShape.ts` 文件头最后一条（短码族与整句族并存的代价也在那里），这里不复述第二份。
 */
function wireIssues(wire: WireChatRequest): Problem[] {
  const problems: Problem[] = [];

  const question = wire.question;
  if (question === undefined) {
    problems.push(problemEntry('body.question', 'Field required'));
  } else if (typeof question !== 'string') {
    problems.push(problemEntry('body.question', 'Input should be a valid string'));
  } else if (question.length === 0) {
    problems.push(problemEntry('body.question', 'String should have at least 1 character'));
  } else if (question.length > QUESTION_MAX_CHARS) {
    problems.push(
      problemEntry('body.question', `String should have at most ${QUESTION_MAX_CHARS} characters`),
    );
  }

  const sessionId = wire.session_id;
  if (sessionId !== undefined && sessionId !== null) {
    const issue = idIssue(sessionId);
    if (issue !== null) {
      problems.push(problemEntry('body.session_id', issue));
    }
  }

  const kbIds = wire.kb_ids;
  if (kbIds !== undefined && kbIds !== null) {
    if (!Array.isArray(kbIds)) {
      problems.push(problemEntry('body.kb_ids', 'Input should be a valid list'));
    } else {
      kbIds.forEach((item: unknown, position: number): void => {
        const issue = idIssue(item);
        if (issue !== null) {
          problems.push(problemEntry(`body.kb_ids.${position}`, issue));
        }
      });
    }
  }

  // 显式 `null` 也是 422 而不是「读成缺省」——后端那条理由（可空写法会让越界值被读成没传）在这里同守。
  // 理由那一句**按值域拼**而不是抄字面，见 `pydanticEnumReason`。
  const mode = wire.mode;
  if (mode !== undefined && !isKnown(CHAT_MODES, mode)) {
    problems.push(problemEntry('body.mode', pydanticEnumReason(CHAT_MODES)));
  }

  return problems;
}

/** 缺省档位的来源只有 `api/enums.ts:DEFAULT_CHAT_MODE` 一枚（它与后端那枚标量单独对拍）。 */
function askedTier(wire: WireChatRequest): ChatMode {
  return isKnown(CHAT_MODES, wire.mode) ? wire.mode : DEFAULT_CHAT_MODE;
}

function askedSessionId(wire: WireChatRequest): number | null {
  const value = wire.session_id;
  return typeof value === 'number' && Number.isInteger(value) && value > 0 ? value : null;
}

function streamResponse(wire: WireChatRequest, signal: AbortSignal | null | undefined): Response {
  const tier = askedTier(wire);
  const sessionId = askedSessionId(wire) ?? DEV_STREAM_NEW_SESSION_ID;
  return new Response(byteStream(chunkList(tier, sessionId), signal), {
    status: 200,
    // 只抄 `Content-Type`：真响应另带 `Cache-Control` 与 `X-Accel-Buffering`，而界面一个字都不读它们，
    // 抄进来只会多出两处没人对拍的副本（那一格的口径见 `docs/api.md`「流式问答」）。
    headers: { 'Content-Type': SSE_MEDIA_TYPE },
  });
}

/**
 * 装进 `sse/chatStream.ts:setDevStreamFetch` 的那一枚（装缝方只有 `dev/bypass.ts`，
 * 由 `tests/test_frontend_dev_seam.py` 的 `_SINGLE_CALL_ACTIONS` 钉）。
 *
 * 非 `STREAM_PATH` 一律**抛**而不是回 `null`：这枚缝只在流式那一发上被调，走到这里就说明
 * 生产代码换了路径而替身没跟上，那是一件要当场知道的事。JSON 通路那枚缝用 `null` 表「放行」，
 * 这里没有可放行的对象——放行的话就只能打到真网络上，而真网络正是替身要替代的那一半。
 */
export const devStreamFetch: DevStreamFetch = async (path: string, init: RequestInit): Promise<Response> => {
  if (path !== STREAM_PATH) {
    throw new Error(`流式替身只登记在 ${STREAM_PATH} 上，却收到了 ${path}`);
  }

  const read = readWire(init);
  const wire = read.kind === 'object' ? read.wire : null;
  if (wire === null) {
    // 三档体形状各自交回自己那一组 `problems`，**不再是一枚裸 `body`**——后端在这条端点上没有
    // 那个生产者（逐格读数 2026-12-24，判据 `docs/progress/tools/stub-verdicts/backend_shapes.py`）。
    return jsonEnvelope(
      422,
      'validation_failed',
      '提交的内容未通过校验',
      problemsMeta(bodyProblems(read)),
    );
  }
  const problems = wireIssues(wire);
  if (problems.length > 0) {
    return jsonEnvelope(422, 'validation_failed', '提交的内容未通过校验', problemsMeta(problems));
  }

  const session = askedSessionId(wire);
  // 会话读不到 ⇒ 信封 + 404，且**没有响应体流**：这正是「首字之前」那一支，与后端第二节同形。
  if (session !== null && !WORLD_QA_SESSIONS.some((row) => row.session_id === session)) {
    return jsonEnvelope(404, 'not_found', '会话不存在');
  }

  return streamResponse(wire, init.signal);
};
