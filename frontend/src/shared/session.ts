// 本机会话态的唯一落点。
//
// 消费端点：`POST /v1/auth/login`、`POST /v1/auth/logout`、`GET /v1/whoami`
// （契约记录在 `docs/api.md` 的同名小节）。
//
// 三件事住在这里，别的模块一律不自己拼：
// 1. **CSRF 令牌**。后端只在登录响应体里下发一次（`src/kb/api/auth.py`），既不落 cookie
//    也不在 `whoami` 里回。存 `localStorage` 是本轮裁定：代价是「一枚长期躺在 XSS 可读区的
//    凭据」，换来的是跨标签页与重启浏览器后仍能登出（否则关一次浏览器就再也登不出去，
//    整个 TTL 内点退出都拿 401 `csrf_check_failed`）。这是**绕开**不是修好，根因属 B 组在册债。
// 2. **whoami 读数**。`Whoami` 类型也住这里而不是 `api/auth.ts`，于是 import 方向只有
//    auth → session 一条，不构成循环。
// 3. **退场动作**。清本机态 + 跳登录页，由 `main.ts` 注入具体跳转，本模块不依赖 router。

import { reactive } from 'vue';

/** `GET /v1/whoami` 的 data，恰好这 8 键。 */
export interface Whoami {
  tenant_id: number;
  user_id: number;
  request_id: string;
  dept_count: number;
  label_count: number;
  ref_count: number;
  /**
   * 库里原样回读的角色串。
   *
   * 它可能是 `null`，也可能是**枚举外的值**——真 MySQL 的 `mysql.ENUM` 会把成员外的值静默
   * 折成空串，所以「非空且不认识的这一档」是真实存在的形状而不是理论。任何分派都要判
   * 「∉ 放行集」而不是「=== null 才隐藏」，见 `shared/guards.ts`。
   */
  role: string | null;
  display_name: string | null;
}

const TOKEN_STORAGE_KEY = 'kb.csrf_token';

export const sessionState = reactive<{
  whoami: Whoami | null;
  /** 本机有没有一枚可用的 CSRF 令牌。登录页之外的「退出」按钮要读它决定降级文案。 */
  hasCsrfToken: boolean;
  /**
   * 服务端下发的会话到期串，**原样存**（naive UTC，无 `Z`）。
   *
   * 换算成可 display 的时刻只走 `api/time.ts`，不在这里做——那是全仓唯一时间通路。
   * 它不进 localStorage：这台机器重启后拿不到令牌就已经登不出去，多存一枚到期串不会让
   * 降级话术变得更准，只会多一处会过期的本机真相。
   */
  expiresAt: string | null;
  /**
   * 有没有真的向服务端问过身份。
   *
   * 与「`whoami === null`」必须分开：前者是「还没问」，后者可能是「问过且没有」。
   * 合成一格，外壳在首帧就会把「正在确认身份」画成「未登录」。
   */
  identityLoaded: boolean;
  /**
   * 最近一次 401 的错误码，用来分开渲染两句归因。
   *
   * `session_expired`（会话真过期）与 `unauthorized`（部署没开 `IDENTITY_SOURCE=session`）
   * 的修复动作分属两个人——用户与运维——合成一句「登录已失效」就等于把运维该收的那条
   * 工单挂在了用户身上。后端定案 5 要求这两句分开，这里是那一句话的落点。
   */
  unauthorizedCode: string | null;
  /**
   * 最近一次主动登出的下场（`revoked` / `already_gone` / `local_only`）。
   *
   * 必须由服务端回执决定而不是由「点了退出按钮」决定：拿不到令牌时我们只清了本机态，
   * 服务端会话还活着到 TTL。把它显示成「已登出」是本轮明令禁止的一句话。
   */
  signOutOutcome: string | null;
}>({
  whoami: null,
  hasCsrfToken: readToken() !== null,
  expiresAt: null,
  identityLoaded: false,
  unauthorizedCode: null,
  signOutOutcome: null,
});

function readToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    // 隐私模式与存储配额都会让 localStorage 抛，不是致命状态，只意味着拿不到令牌。
    return null;
  }
}

export function csrfToken(): string | null {
  return readToken();
}

/** 传 null 等于清除。空串按「没有」处理，避免界面上出现一个假令牌。 */
export function storeCsrfToken(token: string | null): void {
  try {
    if (token === null || token === '') {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    } else {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
    }
  } catch {
    // 存不下去也要让内存态与真实情况一致，所以判定放在 try 之外。
  }
  sessionState.hasCsrfToken = readToken() !== null;
}

export function setWhoami(whoami: Whoami | null): void {
  sessionState.whoami = whoami;
  // 传 null 也算「问过了」：401 那一支要读这一格决定是重定向还是在原地报错。
  sessionState.identityLoaded = true;
  if (whoami !== null) {
    sessionState.unauthorizedCode = null;
  }
}

/** 记一次 401 的码，由登录页按码渲染归因。传 null 等于清除。 */
export function markUnauthorized(code: string | null): void {
  sessionState.unauthorizedCode = code;
}

/** 登出下场。传 null 等于清除（登录成功时要清，否则下次进登录页还挂着上一轮的话术）。 */
export function markSignOutOutcome(outcome: string | null): void {
  sessionState.signOutOutcome = outcome;
}

/** 空串按「没有」处理：界面上显示成「未知」，不要显示成一个空白的到期时刻。 */
export function setSessionExpiresAt(expiresAt: string | null): void {
  sessionState.expiresAt = expiresAt === '' ? null : expiresAt;
}

let onSignedOut: (() => void) | null = null;

/** 由 `main.ts` 注入「跳 /login 并带 redirect」的动作，本模块因此不知道 router 的存在。 */
export function setSignedOutHandler(handler: () => void): void {
  onSignedOut = handler;
}

/** 服务端会话是否撤销不在这里的职责内——它只清本机态，降级话术由调用方按 `hasCsrfToken` 决定。 */
export function signOutLocally(): void {
  storeCsrfToken(null);
  setWhoami(null);
  if (onSignedOut !== null) {
    onSignedOut();
  }
}
