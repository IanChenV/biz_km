// 应用装配点。
//
// 消费的端点：全部（这里是 401 分派的唯一注入点）。
//
// 这一层存在的理由是**分派只有一处**。`api/client.ts` 与 `sse/chatStream.ts` 都只「上报 401」，
// 不决定跳转；跳与不跳、以及顶部挂哪一句归因，全在下面这个回调里。把分派写进各页面会长出
// 第二种「会话过期」的处置，而它恰好是最不该有两种处置的那一种。
//
// 按码分派而不是按话术（后端定案 5 的兑现）：
// - `session_expired` / 其它「会话真没了」的码 → 清本机态 + 跳 `/login?redirect=`；
// - `invalid_credentials` → **留在原页**。那是「用户名或口令不对」，跳登录页等于把刚填的表单
//   清空，而用户要改的正是它；
// - `csrf_check_failed` → **留在原页**并报「本机令牌与服务端不匹配」。登出那一发已经由
//   `api/auth.ts` 自己走完降级通路，这里不该再补一次跳转；
// - `unauthorized` → 也回登录页，但归因是「该部署未启用会话登录」，运维的事不是用户的事，
//   所以它与 `session_expired` **分开渲染**，共用跳转但不共用一句话。

import { createApp } from 'vue';
import App from './App.vue';
import { setUnauthorizedHandler } from './api/client';
import { createAppRouter, DEFAULT_PATH, LOGIN_PATH } from './router';
import { markUnauthorized, setSignedOutHandler, signOutLocally } from './shared/session';

/** 这些码意味着「服务端会话已经没了」，本机态留着只会让人以为自己还登录着。 */
const SESSION_GONE_CODES: ReadonlySet<string> = new Set<string>([
  'session_expired',
  'unauthorized',
  'account_stopped',
]);

const router = createAppRouter();

setUnauthorizedHandler((error) => {
  markUnauthorized(error.code);
  if (!SESSION_GONE_CODES.has(error.code)) {
    return;
  }
  // signOutLocally 会触发下面的退场回调，跳转逻辑不在这里重复一遍。
  // 它同时清掉 localStorage 里那枚 CSRF 令牌——会话都没了，留着只是一枚指向空科的凭据。
  signOutLocally();
});

setSignedOutHandler(() => {
  const current = router.currentRoute.value;
  if (current.path === LOGIN_PATH) {
    return;
  }
  const redirect = current.path === DEFAULT_PATH ? null : current.fullPath;
  void router.replace({
    path: LOGIN_PATH,
    query: redirect === null ? {} : { redirect },
  });
});

createApp(App).use(router).mount('#app');
