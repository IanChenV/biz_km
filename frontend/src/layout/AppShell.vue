<!--
  应用外壳：侧栏 + 顶栏 + 内容区。消费的端点：`GET /v1/whoami`、`POST /v1/auth/logout`
  （契约见 `docs/api.md` 的「当前身份」「登出」两节）。

  以下几条口径住在这个文件里，各页面不再重复判：

  1. **入口一律按「`role ∉ 该面的放行集` 即隐藏」判，绝不判「`role === null` 才隐藏」**
     （与 `shared/guards.ts` 同一句，两处都要成立）。真 MySQL 的 `mysql.ENUM` 会把成员外的值
     静默折成空串（规矩 11），于是 `role` 既不是合法值也不是 `null`；按后者写，脏值那一档
     显示成什么全凭运气。**隐藏是 UX，不是安全**——服务端 403 才是裁决，深链仍然可达。
     2026-12-20 起放行集**不止一枚**（管理面与审计读端互不包含），所以这一格从布尔改成了档位，
     理由与「不许取并集」都写在下面 `NavGate` 那一段。2026-12-22 起第四档 `mcp` 进来，
     它与前两档**不是**互不包含而是真子集——那条区别的理由也在同一段。
  2. **退出按钮的话术由服务端回执决定**。`signOut()` 三档（`revoked` / `already_gone` /
     `local_only`）各自写进 `shared/session.ts` 再由登录页渲染，这里不写「已退出」。
  3. **到期时刻走 `api/time.ts`**。后端回 naive UTC，直接 `new Date()` 会按本地时间解析，
     在东八区读出一个差 8 小时的钟。
  4. 会话到期只在本轮登录后可见（`whoami` 不回它），刷新后就空着——显示「未知」而不是 0 或旧值。
-->
<script setup lang="ts">
import { computed } from 'vue';
import { useRouter } from 'vue-router';
import { signOut } from '../api/auth';
import { formatDateTime } from '../api/time';
import { DEFAULT_PATH, LOGIN_PATH } from '../router';
import { canManage, canManageMcp, canReadAudit, displayIdentity, knownRole } from '../shared/guards';
import { devModeState } from '../shared/devMode';
import { sessionState } from '../shared/session';
import { roleLabel } from '../shared/labels';

/**
 * 入口吃哪一枚放行集。**这是档位而不是布尔，理由不是美观**：
 *
 * - 审计读端的放行集是 `{auditor, super_admin}`，管理面那枚是 `{kb_admin, super_admin}`，
 *   两者**互不包含**、交集恰为 `super_admin`（真值源 `src/kb/services/acl/guards.py` 的两枚常量，
 *   对拍住在 `tests/test_frontend_values_contract.py` 的集合名单里）。
 *   所以 `adminOnly` 那一格**两个方向都是错的**：`true` 会把 `auditor` 挡在门外，
 *   `false` 会让 `kb_admin` 点进去吃一发 403。
 * - 写成两枚布尔的话，「同时要求管理面与审计面」这种**服务端不存在**的组合就能被菜单写出来；
 *   写成档位则那一格不可表示。判定表声明成 `Record<NavGate, …>`，
 *   新增一档而忘了给判定，是 `vue-tsc` 当场红而不是菜单静默放行——
 *   这里没有现成的红可依赖（与 `tests/test_frontend_form_gate.py` 那种黑名单式纪律不同）。
 * - 第四档 `mcp` 与上面两档**不是同一种关系**：它的放行集 `{super_admin}` 是那两枚的**真子集**
 *   （成员今天恰好等于两枚的交集）。所以「互不包含」那条理由在这里不成立，成立的是另一条：
 *   **成员相同不等于同一枚常量**——复用 `canManage` 会让 `kb_admin` 看见一个必吃 403 的入口，
 *   复用 `canReadAudit` 会让 `auditor` 获得一个能起子进程的入口。展开在 `shared/guards.ts`。
 *   档位这一族因此不是「按集合关系分档」而是「按端点族分档」，别拿包含关系去合并它。
 */
type NavGate = 'open' | 'manage' | 'audit' | 'mcp';

interface NavItem {
  path: string;
  label: string;
  /** 这一格通向哪一族端点，决定它对谁可见。隐藏是 UX，服务端 403 才是裁决。 */
  gate: NavGate;
  /**
   * 页面是否已交付。**未交付的入口要禁用而不是删掉、也不能留成可点的死链**：
   * 删掉会让「这一格在本轮射程内」这件事对使用方不可见，留成死链则点下去是一片空白
   * （路由表里没有这一格，`RouterView` 就不渲染任何东西）。禁用 + 名字后缀是把状态如实
   * 交到眼睛那里的最小形状。交付一页就把它翻成 true，与 `router.ts` 的路由登记同一批改。
   */
  delivered: boolean;
}

const NAV_ITEMS: readonly NavItem[] = [
  { path: '/chat', label: '问答', gate: 'open', delivered: true },
  // 历史是**只读**的一格，且只看自己名下的会话，所以不吃任何角色档。
  // `selectedKeys` 按前缀匹配，`/qa-history/4` 仍点亮这一枚入口。
  { path: '/qa-history', label: '历史会话', gate: 'open', delivered: true },
  // 管理面两面。`delivered` 全为 true，但这一格**留着不删**：兜底页仍然服务
  // 「射程内但未落地」那一族地址（名册管理、作业运维），删掉它就没有机制防止
  // 有人新登记一条路由却忘了把入口解禁。
  { path: '/kb', label: '知识库', gate: 'manage', delivered: true },
  { path: '/documents', label: '文档', gate: 'manage', delivered: true },
  // 审计账。第三档，与管理面互不包含——`kb_admin` 在侧栏看不见它，`auditor` 看得见却改不动任何东西。
  // `selectedKeys` 同样按前缀匹配，`/audit/requests/<串>` 仍点亮这一枚入口。
  { path: '/audit', label: '审计账', gate: 'audit', delivered: true },
  // MCP 管理面。第四档，与管理面同成员而**不同常量**（`super_admin` 独占，见上面 `NavGate`）。
  // 它排在最后是有用的：这一档的成员是另外两档的子集，放在末尾最容易被人「顺手并进 manage」。
  { path: '/mcp', label: 'MCP 服务', gate: 'mcp', delivered: true },
];

/** 档位 → 判定。每档都点名一枚 `shared/guards.ts` 的谓词，不在这里再拼一次角色。 */
const GATE_TESTS: Readonly<Record<NavGate, (role: string | null | undefined) => boolean>> = {
  open: () => true,
  manage: canManage,
  audit: canReadAudit,
  mcp: canManageMcp,
};

const router = useRouter();
const whoami = computed(() => sessionState.whoami);
const role = computed(() => whoami.value?.role ?? null);
const isAdmin = computed(() => canManage(role.value));
const identity = computed(() =>
  displayIdentity({
    displayName: whoami.value?.display_name ?? null,
    userId: whoami.value?.user_id ?? null,
  }),
);
const expiresAtText = computed(() => formatDateTime(sessionState.expiresAt, '未知'));
/** 脏值那一档要能被看见：`role` 非空但不认识，比「没有角色」更值得问一句。 */
const roleKnown = computed(() => knownRole(role.value) !== null);

const selectedKeys = computed<string[]>(() => {
  const path = router.currentRoute.value.path;
  const hit = NAV_ITEMS.find((item) => path === item.path || path.startsWith(`${item.path}/`));
  return [hit?.path ?? DEFAULT_PATH];
});

/** 未交付入口在名字上留下的后缀。写成常量而不是散在模板里，好让下一位删干净。 */
const PENDING_SUFFIX = '（本轮未开放）';

/**
 * 开发旁路的横幅文本。
 *
 * 状态住在 `shared/devMode.ts` 而不是这里判环境变量：替身模块只在 DEV 下被装载，
 * 而外壳要能在**装载之后**知道发生过这件事，又不能因此 import 替身（那会把假数据带进生产包）。
 * 横幅**不可关闭**：一条能点掉的免责声明等于没有免责声明，而它守的是「把替身读数当服务端读数」
 * 这一笔真损失。
 */
const devBannerText = computed(() => {
  const gaps = devModeState.gaps;
  if (gaps.length === 0) {
    return '登录旁路已开启：身份与数据全部来自替身，不是服务端读数。';
  }
  return `登录旁路已开启：身份与数据全部来自替身，不是服务端读数。未覆盖 ${gaps.length} 条通路。`;
});

/** antd-vue 的 `items` 入参形状（只声明我们用到的三格，`Key` 在本仓恒为 path 字符串）。 */
interface MenuEntry {
  key: string;
  label: string;
  disabled: boolean;
}

/** 菜单项。算在这里而不是模板里 inline map：后者每次渲染都新建数组，菜单会跟着重建。 */
const menuItems = computed<MenuEntry[]>(() =>
  NAV_ITEMS.filter((item) => GATE_TESTS[item.gate](role.value)).map((item) => ({
    key: item.path,
    label: item.delivered ? item.label : `${item.label}${PENDING_SUFFIX}`,
    disabled: !item.delivered,
  })),
);

/** 菜单回调的 key 类型在 antd-vue 上是 `Key`（string | number），这里只可能拿到我们塞进去的 path。 */
function onMenuClick(info: { key: string | number }): void {
  void router.push(String(info.key));
}

async function onSignOut(): Promise<void> {
  // 三档结局都跳登录页：本机态在 `signOut()` 里已经清了，留在外壳只会显示一个空身份。
  await signOut();
  void router.replace({ path: LOGIN_PATH });
}
</script>

<template>
  <a-layout class="shell">
    <a-layout-sider :width="208" :theme="'light'" class="shell__sider">
      <div class="shell__brand">企业知识库</div>
      <a-menu
        mode="inline"
        :selected-keys="selectedKeys"
        :items="menuItems"
        @click="onMenuClick"
      />
    </a-layout-sider>
    <a-layout>
      <a-layout-header class="shell__header">
        <div class="shell__identity">
          <span class="shell__name">{{ identity }}</span>
          <a-tag v-if="role !== null && roleKnown" :color="isAdmin ? 'blue' : 'default'">
            {{ roleLabel(role) }}
          </a-tag>
          <a-tooltip v-else-if="role !== null" title="库里这一列的值不在角色枚举内，按无权限处理">
            <a-tag color="orange">角色值异常</a-tag>
          </a-tooltip>
          <a-tag v-else>未取到角色</a-tag>
        </div>
        <div class="shell__meta">
          <span class="shell__expiry">会话到期：{{ expiresAtText }}</span>
          <a-button size="small" @click="onSignOut">退出</a-button>
        </div>
      </a-layout-header>
      <a-layout-content class="shell__content">
        <a-tooltip v-if="devModeState.bypassLogin" placement="bottomLeft">
          <template #title>
            <div v-for="gap in devModeState.gaps" :key="gap">{{ gap }}</div>
          </template>
          <a-alert
            class="shell__dev"
            type="warning"
            show-icon
            banner
            :message="devBannerText"
          />
        </a-tooltip>
        <RouterView />
      </a-layout-content>
    </a-layout>
  </a-layout>
</template>

<style scoped>
.shell {
  min-height: 100vh;
}

.shell__sider {
  border-right: 1px solid #e8e8e8;
}

.shell__brand {
  height: 56px;
  display: flex;
  align-items: center;
  padding: 0 20px;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.shell__header {
  height: 56px;
  line-height: 1.4;
  padding: 0 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid #e8e8e8;
}

.shell__identity {
  display: flex;
  align-items: center;
  gap: 8px;
}

.shell__name {
  font-weight: 600;
}

.shell__meta {
  display: flex;
  align-items: center;
  gap: 16px;
}

.shell__expiry {
  color: rgba(0, 0, 0, 0.55);
  font-size: 13px;
}

.shell__content {
  padding: 24px;
  overflow: auto;
}

/* 通栏：把内容区的 padding 抵消回去，让这条横幅贴到边缘——它与页面内容不是一个层级的事实。 */
.shell__dev {
  margin: -24px -24px 16px;
  border-left: none;
  border-right: none;
  border-top: none;
}
</style>
