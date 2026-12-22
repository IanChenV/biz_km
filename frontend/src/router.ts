// 路由表与进入闸。
//
// 消费的端点：`GET /v1/whoami`（`docs/api.md`「当前身份」）——进入闸吃它。
// 四面包各自消费的读端与写端在页面文件头点名，这里不重述（一处真值）。
//
// 三件事决定了这里的形状：
// 1. **失效退回并带 `?redirect=`**：深链 `/documents/42` 上会话过期，重新登录后要回到那一格，
//    而不是被丢回答问页——用户在那里是来找某一份文档的。
// 2. **登录页是独立整屏**，不套 `AppShell`（无侧栏无顶栏）。所以它是顶层路由而不是
//    `AppShell` 的子路由，这一形状是裁定，不是「还没给登录页设计侧栏」。
// 3. **进入闸只认服务端**。`beforeEach` 里等一次 `whoami`，没身份就去登录页——
//    本机有没有一枚令牌**不是**判据（`shared/session.ts` 记的是 CSRF 令牌，不是会话）。
//    侧栏的「管理」入口隐藏是 UX，不是安全；这里的重定向也不是安全，服务端 403 才是。

import { createRouter, createWebHistory, type RouteRecordRaw, type Router } from 'vue-router';
import { refreshWhoami } from './api/auth';
import { ApiError } from './api/envelope';
import AppShell from './layout/AppShell.vue';
import PlaceholderPage from './layout/PlaceholderPage.vue';
import LoginPage from './features/auth/LoginPage.vue';
import ChatPage from './features/chat/ChatPage.vue';
import KbListPage from './features/kb/KbListPage.vue';
import AclPage from './features/documents/AclPage.vue';
import DocDetailPage from './features/documents/DocDetailPage.vue';
import DocListPage from './features/documents/DocListPage.vue';
import QaHistoryPage from './features/qa/QaHistoryPage.vue';
import QaSessionPage from './features/qa/QaSessionPage.vue';
import AuditListPage from './features/audit/AuditListPage.vue';
import AuditTrailPage from './features/audit/AuditTrailPage.vue';
import McpServersPage from './features/mcp/McpServersPage.vue';

export const LOGIN_PATH = '/login';
/** 登录后的落点。先问答面是本轮裁定的界面次序。 */
export const DEFAULT_PATH = '/chat';

/** 进入闸把「为什么被退回」带在 URL 上，而不是塞进内存态：刷新后要还能说出同一句话。 */
export const NOTICE_QUERY_KEY = 'notice';
/** 服务端够不着（没起、proxy 指错、回来的不是信封）。归因在部署，不在用户。 */
export const NOTICE_BACKEND_UNREACHABLE = 'backend_unreachable';
/** 进入闸抛出了非预期异常——那是我方 bug，不能冒充「服务端不可达」。 */
export const NOTICE_GUARD_FAILED = 'guard_failed';

/** 顶栏/侧栏可见性在这里点名，页面组件不再自己拼菜单。 */
const routes: readonly RouteRecordRaw[] = [
  {
    path: LOGIN_PATH,
    name: 'login',
    component: LoginPage,
    meta: { public: true },
  },
  {
    path: '/',
    component: AppShell,
    children: [
      // 空路径落到问答面，而不是先做一枚中转页：中转页只会多一次「菜单里哪个是当前的」的歧义。
      { path: '', redirect: DEFAULT_PATH },
      { path: 'chat', name: 'chat', component: ChatPage, meta: { title: '问答' } },
      // 业务面全部登记在兜底**之前**——vue-router 按登记序匹配，而 `:pathMatch(.*)*` 吃剩下的一切，
      // 所以这一族唯一的序要求就是「排在最后那条之前」。菜单的 `delivered: true` 与这里成对：
      // 只改菜单不改路由，症状恰好是「入口亮着、点进去说这一格未交付」，
      // 而那句话由兜底页如实写出——它不会红，只会误导。故同批改。
      { path: 'kb', name: 'kb', component: KbListPage, meta: { title: '知识库' } },
      { path: 'documents', name: 'documents', component: DocListPage, meta: { title: '文档' } },
      {
        path: 'documents/:documentId',
        name: 'document-detail',
        component: DocDetailPage,
        meta: { title: '文档详情' },
      },
      {
        path: 'documents/:documentId/acl',
        name: 'document-acl',
        component: AclPage,
        meta: { title: '文档授权' },
      },
      // 问答历史两枚。`adminOnly: false`——这一族读端按行级归属谓词只回自己的会话，
      // 非管理员同样有权看自己的历史（放行集只管写端与全租户读端）。
      // 明细那一枚的段名是 `sessionId`，与页面里的 `parseRouteId` 成对：改一处就断一处。
      {
        path: 'qa-history',
        name: 'qa-history',
        component: QaHistoryPage,
        meta: { title: '历史会话' },
      },
      {
        path: 'qa-history/:sessionId',
        name: 'qa-session',
        component: QaSessionPage,
        meta: { title: '会话明细' },
      },
      // 审计两枚。菜单那格是**第三档** `gate: 'audit'`（放行集与管理面互不包含），
      // 与这里的成对登记同批；只改一侧的症状与上面那条一样：入口亮着而产物里没有这一页。
      // 段名 `requestId` 与 `features/audit/AuditTrailPage.vue` 里读的那一枚成对——
      // **它不是整数**，所以这一族不吃 `parseRouteId`，改一处就断一处。
      { path: 'audit', name: 'audit', component: AuditListPage, meta: { title: '审计账' } },
      {
        path: 'audit/requests/:requestId',
        name: 'audit-trail',
        component: AuditTrailPage,
        meta: { title: '审计轨迹' },
      },
      // MCP 管理面。菜单那格是**第四档** `gate: 'mcp'`，与 `AppShell.vue` 的 `NAV_ITEMS` /
      // `GATE_TESTS`、以及 `shared/guards.ts` 的 `canManageMcp` 四件事同批（判据 4）。
      // 只有一枚端点级读页，没有明细路由：账每台每栏只留最近一次，「上周三也连不上」问不出来。
      { path: 'mcp', name: 'mcp', component: McpServersPage, meta: { title: 'MCP 服务' } },
      // 兜底必须挂在 `AppShell` **之内**而不是顶层：挂外面会把外壳一起丢掉（侧栏与顶栏都没），
      // 而那正是「空白页」这一症状的另一种写法——兜底页的意义就是说清「差的是这一格功能」，
      // 不是让人以为整个界面坏了。排在最后因此只吃前面谁都不认的路径。
      {
        path: ':pathMatch(.*)*',
        name: 'pending',
        component: PlaceholderPage,
        meta: { title: '未交付' },
      },
    ],
  },
];

export function createAppRouter(): Router {
  const router = createRouter({
    // 静态挂载侧的 SPA fallback 专门服务 history 模式（`src/kb/api/static.py`）；
    // 换成 hash 模式那条通路就没有消费方了。
    history: createWebHistory(),
    routes: routes as RouteRecordRaw[],
  });

  router.beforeEach(async (to) => {
    // 加载与否的判定住在 session 里，于是刷新页面后第一次导航也会走这一发。
    if (!to.meta.public) {
      let whoami: Awaited<ReturnType<typeof refreshWhoami>>;
      try {
        whoami = await refreshWhoami();
      } catch (error) {
        // **后端根本不在场**（没起、proxy 指错、跨域被挡、返回的不是信封）。
        // 这一支原先不接：`beforeEach` 里的 reject 会让 vue-router 静默放弃这次导航，
        // 症状是**一片空白页 + 一条 unhandled rejection**——后端没起时这是最常见的第一眼，
        // 而空白页读起来像「界面写坏了」。宁可退回登录页并明说是服务端够不着。
        //
        // 两档不合并（全局硬规矩 10）：`network_error` / `unexpected_response` 的含义是
        // 「够不着服务端」，归因在部署；其余抛出是我方 bug，写成「服务端不可达」就是把工单挂错人。
        const unreachable =
          error instanceof ApiError &&
          (error.code === 'network_error' || error.code === 'unexpected_response');
        return {
          path: LOGIN_PATH,
          query: {
            ...redirectQuery(to.path),
            [NOTICE_QUERY_KEY]: unreachable ? NOTICE_BACKEND_UNREACHABLE : NOTICE_GUARD_FAILED,
          },
        };
      }
      if (whoami === null) {
        return { path: LOGIN_PATH, query: redirectQuery(to.path) };
      }
    }
    return true;
  });

  return router;
}

/** 只有确实指向某个业务页面时才带 `redirect`，`/` 与 `/login` 自己不算落点。 */
function redirectQuery(path: string): Record<string, string> {
  if (path === '/' || path === LOGIN_PATH || path === DEFAULT_PATH) {
    return {};
  }
  return { redirect: path };
}

/**
 * 登录成功后的回跳目标。
 *
 * 只接受以单个 `/` 开头的站内路径：`//evil.example` 与 `https://evil.example` 都会
 * 被 `router.push` 当成路径送出去，那是自己造一个开放重定向。
 */
export function safeRedirect(raw: unknown): string | null {
  if (typeof raw !== 'string' || raw === '') {
    return null;
  }
  if (!raw.startsWith('/') || raw.startsWith('//') || raw.includes('\\')) {
    return null;
  }
  return raw;
}
