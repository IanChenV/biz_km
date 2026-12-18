// 所有非流式请求的唯一出口。
//
// 真值源：`src/kb/core/errors.py:error_envelope`（信封构造点全仓唯一）、
// `src/kb/api/deps.py`（`x-request-id` 回写）、`src/kb/api/auth.py`（CSRF 头名）。
//
// 四条口径在这里钉住，页面侧不再各自拼：
// 1. `credentials: 'same-origin'`。同源 + 同进程挂 `StaticFiles` 是部署裁决，写 `include`
//    是给未来反代留错误惯性；不写则 Safari 的旧默认会把 cookie 丢掉。
// 2. `x-request-id` 抓进 `ApiError`。中间件已经回写了，这是白捡的排障面，别在页面里重新想。
// 3. **401 只上报、不分派**。跳转与否由 `main.ts` 注入的处理器决定——本模块不知道 router，
//    否则它就变成整个应用的第二个真值源。
// 4. **不隐式转时间**。后端回 naive UTC，转换只走 `api/time.ts`，在这里做会让一半调用方
//    以为拿到的是 Date 可解析串。

import { csrfToken, signOutLocally } from '../shared/session';
import { ApiError, type Envelope, type Meta } from './envelope';

export const CSRF_HEADER = 'x-csrf-token';
export const REQUEST_ID_HEADER = 'x-request-id';

/** 需要带 CSRF 头的动作。后端只在 logout 上校验，但多带无害，且少一处「哪个接口要带」的名单。 */
const UNSAFE_METHODS: ReadonlySet<string> = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

/**
 * 不安全方法的头（含 CSRF）。
 *
 * 流式那一族（`sse/chatStream.ts`）不走 `send`，但它吃的是同一个凭据与同一个头名，
 * 所以这两格从这里导出而不是在对面再抄一遍字面值——两处各写 `'x-csrf-token'` 的那一刻，
 * 改名就会变成「非流式全对、流式恒 401」。
 */
export function unsafeMethodHeaders(method: string): Record<string, string> {
  const headers: Record<string, string> = {};
  if (UNSAFE_METHODS.has(method.toUpperCase())) {
    const token = csrfToken();
    if (token !== null) {
      headers[CSRF_HEADER] = token;
    }
  }
  return headers;
}

export type QueryValue = string | number | boolean | null | undefined;

export interface RequestOptions {
  query?: Record<string, QueryValue>;
  body?: unknown;
  form?: FormData;
  signal?: AbortSignal;
}

let onUnauthorized: ((error: ApiError) => void) | null = null;

/**
 * 注入「拿到 401 该做什么」。
 *
 * 参数是处理器而不是 `router` 对象：本模块因此能在没有路由的环境里被测，也保证跳转语义
 * 只有一处定义（会话过期跳登录、凭据错误留在原页，这个分派不该在十几个调用点重抄）。
 */
export function setUnauthorizedHandler(handler: (error: ApiError) => void): void {
  onUnauthorized = handler;
}

function buildUrl(path: string, query?: Record<string, QueryValue>): string {
  if (query === undefined) {
    return path;
  }
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    // null 与 undefined 都不进 query：后端把 `?kb_id=` 读成空串再判为无效，
    // 而「没传」与「传了个空」在分页游标语义上是两件事。
    if (value === null || value === undefined) {
      continue;
    }
    params.set(key, String(value));
  }
  const qs = params.toString();
  return qs === '' ? path : `${path}?${qs}`;
}

export function requestIdOf(response: Response): string | null {
  return response.headers.get(REQUEST_ID_HEADER);
}

/** 401 的唯一分派入口。流式那一族拿到裸 401 也走它，于是「会话过期跳登录」只有一处定义。 */
export function reportUnauthorized(error: ApiError): void {
  if (onUnauthorized !== null) {
    onUnauthorized(error);
  }
}

/**
 * 从坏响应造 ApiError。非 JSON 体（网关的 HTML 错误页）不炸成 SyntaxError，而是给一个自造码。
 *
 * 流式端点也用它：`POST /v1/chat/stream` 在首字之前的失败是**信封而不是帧**（`api/chat.py`
 * 先同步 peek 队首，是失败就原样 raise），所以那一支的错误码语义与非流式完全一致。
 */
export async function apiErrorFromResponse(response: Response): Promise<ApiError> {
  const requestId = requestIdOf(response);
  let payload: Envelope<unknown> | null = null;
  try {
    payload = (await response.json()) as Envelope<unknown>;
  } catch {
    payload = null;
  }
  if (payload !== null && typeof payload === 'object' && payload.error !== undefined) {
    return new ApiError({
      code: payload.error.code,
      message: payload.error.message,
      status: response.status,
      requestId,
      problems: payload.meta?.problems ?? [],
      data: payload.data,
    });
  }
  return new ApiError({
    // 前端自造码，后端不会回它。出现的含义是「拿到了不是信封的东西」，
    // 通常是对端不是本服务（反代、网关、静态目录错配）。
    code: 'unexpected_response',
    message: `服务端返回了无法解析的响应（HTTP ${response.status}）`,
    status: response.status,
    requestId,
  });
}

async function networkErrorFrom(error: unknown): Promise<ApiError> {
  const message = error instanceof Error ? error.message : String(error);
  return new ApiError({
    code: 'network_error',
    message: `请求未能送达服务端：${message}`,
    status: 0,
    requestId: null,
  });
}

/**
 * 发一次请求并解开信封。
 *
 * 返回 `data` 而不是整个 Response：`success` 为 false 的分支在这里就抛了，调用方拿到的一定
 * 是成功体，不需要再判一次 status。`meta` 只有分页四枚列表才有，需要它的人走 `requestPage`。
 */
export async function requestJson<T>(
  method: string,
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const envelope = await send<T>(method, path, options);
  return envelope.data as T;
}

/** 需要 `meta`（游标、has_more、problems）的调用走这一发。 */
export async function requestPage<T>(
  method: string,
  path: string,
  options: RequestOptions = {},
): Promise<{ data: T; meta: Meta }> {
  const envelope = await send<T>(method, path, options);
  return { data: envelope.data as T, meta: envelope.meta ?? {} };
}

async function send<T>(
  method: string,
  path: string,
  options: RequestOptions,
): Promise<Envelope<T>> {
  const headers = unsafeMethodHeaders(method);
  // FormData 不设 Content-Type：boundary 由浏览器填，手写的会坏 multipart。
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  const init: RequestInit = {
    method,
    headers,
    credentials: 'same-origin',
    signal: options.signal,
  };
  if (options.body !== undefined) {
    init.body = JSON.stringify(options.body);
  } else if (options.form !== undefined) {
    init.body = options.form;
  }

  let response: Response;
  try {
    response = await fetch(buildUrl(path, options.query), init);
  } catch (error) {
    throw await networkErrorFrom(error);
  }

  if (!response.ok) {
    const error = await apiErrorFromResponse(response);
    if (error.status === 401) {
      // 走那唯一的入口而不是在这里再判一次 null：注释写着「401 只上报、不分派」，
      // 而内联一份分派逻辑就是它的第二个真值源。
      reportUnauthorized(error);
    }
    throw error;
  }

  let envelope: Envelope<T>;
  try {
    envelope = (await response.json()) as Envelope<T>;
  } catch (error) {
    throw await networkErrorFrom(error);
  }
  if (envelope.success !== true) {
    // 2xx 但 success 不为真不是今天的任何形状。宁可在这里抛，也不让页面读到 undefined 字段。
    throw new ApiError({
      code: envelope.error?.code ?? 'unexpected_response',
      message: envelope.error?.message ?? '响应标记为成功但没有内容',
      status: response.status,
      requestId: requestIdOf(response),
    });
  }
  return envelope;
}

/** 登出拿不到令牌时的降级通路：只清本机态。服务端会话留给 TTL 收尾，话术必须如实。 */
export function abandonSessionLocally(): void {
  signOutLocally();
}
