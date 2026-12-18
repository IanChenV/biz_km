// 登录、登出、身份回显。契约记录在 `docs/api.md` 的「登录」「登出」「当前身份」三节。
//
// 三条现量事实决定了这里的形状：
// 1. 登录成功体**恰好两键** `expires_at` / `csrf_token`——用户身份不在里面，要靠 `whoami` 另取；
//    会话本体走 `Set-Cookie: kb_session=…`（HttpOnly），因此前端永远摸不到会话令牌。
// 2. `csrf_token` 只在登录响应里下发一次，既不落 cookie 也不在 `whoami` 里回。存 localStorage
//    是本轮裁定，代价与在册根因见 `shared/session.ts`。
// 3. 后端 `_require_csrf` 抛在清 cookie **之前**：拿不到令牌时 logout 会 401 而 cookie 原样留着。
//    所以本模块把「服务端撤销」与「本机退场」分成两件事，绝不把降级显示成「已登出」。

import { requestJson } from './client';
import { ApiError } from './envelope';
import {
  csrfToken,
  markSignOutOutcome,
  markUnauthorized,
  setSessionExpiresAt,
  setWhoami,
  signOutLocally,
  storeCsrfToken,
  type Whoami,
} from '../shared/session';

export interface LoginPayload {
  tenant: string;
  username: string;
  password: string;
}

interface LoginBody {
  expires_at: string;
  csrf_token: string;
}

/** 登出结果分三档，界面话术一一对应，不许合并前两档。 */
export type SignOutOutcome = 'revoked' | 'already_gone' | 'local_only';

export async function login(payload: LoginPayload): Promise<void> {
  const body = await requestJson<LoginBody>('POST', '/v1/auth/login', { body: payload });
  storeCsrfToken(body.csrf_token);
  setSessionExpiresAt(body.expires_at);
  // 新一轮会话开始了，上一轮登出留下的话术要清掉，否则登录页会带着「服务端会话未撤销」进外壳。
  markSignOutOutcome(null);
  // 登录响应不带身份，紧接着回读一次 whoami：外壳的顶栏在首帧就要有名字和角色，
  // 而把这次读推到各页面会让「未登录」与「读失败」在界面上长成同一个样子。
  await refreshWhoami();
}

export async function refreshWhoami(): Promise<Whoami | null> {
  try {
    const whoami = await requestJson<Whoami>('GET', '/v1/whoami');
    setWhoami(whoami);
    return whoami;
  } catch (error) {
    // 401 说明服务端会话已经没了（过期或部署未启用会话），本机态留着只会误导。
    // 码要留住：`session_expired` 与 `unauthorized` 是两个人该收的消息（`shared/session.ts`）。
    if (error instanceof ApiError && error.status === 401) {
      markUnauthorized(error.code);
      setWhoami(null);
      return null;
    }
    throw error;
  }
}

/**
 * 登出。拿不到令牌时**不发请求**——那发请求必然 401，而 401 之后 cookie 还在，
 * 用户看到的「登出失败」其实是我们自己造的。
 */
export async function signOut(): Promise<SignOutOutcome> {
  if (csrfToken() === null) {
    signOutLocally();
    return 'local_only';
  }
  try {
    const body = await requestJson<{ revoked: boolean }>('POST', '/v1/auth/logout', { body: {} });
    return body.revoked ? 'revoked' : 'already_gone';
  } finally {
    // 无论服务端怎么说，本机态都要清：留着就是一枚指向已撤销会话的令牌。
    signOutLocally();
  }
}
