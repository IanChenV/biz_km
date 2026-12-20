<!--
  审计账列表。消费 `GET /v1/audit`（契约见 `docs/api.md` 同名小节，模块口径在
  `rules/http-entry.md`「审计账的 HTTP 读端」一节），编排在 `useAuditLog`；
  「操作者」那一列的名字另走 `GET /v1/users`（`useActorRoster` + `actorName.ts`）。

  七件必须写在页面上、而不只写在注释里的事：

  1. **这一面的放行集与另外三面互不包含**。审计吃的是 `{auditor, super_admin}`，
     知识库 / 文档 / 授权吃的是 `{kb_admin, super_admin}`——`kb_admin` 能改东西却读不到账，
     `auditor` 读得到每个人的登录地址却什么都改不动。两侧都是裁定不是漏做，
     所以入口的判定住 `shared/guards.ts:canReadAudit` 而**不是** `canManage`。
     隐藏入口是 UX 不是裁决：绕过界面直发这一发照样 403，本页仍然照实发一次请求，
     因为**拒绝的理由要由服务端说**，界面不许自造一码。
  2. **没有总数**。全仓零 `total` 发射点，所以状态行只写「已读出 N 行」，绝不写「共 N 条」。
  3. **排序键是 `audit_id` 而不是 `created_at`**，而后者只有秒精度。所以「写入」那一列
     不能读成「按时间排」——并发写下 id 序是「拿到自增值的次序」而不是提交次序。
     文案因此不许出现「按时间倒序」这句话。
  4. **动作名原样显示，不译名也不做下拉白名单**。后端没有动作注册表（两族写者各写各的串），
     所以一个从没出现过的动作名照样回 200 空页；界面预先摆一份候选名单，就等于造出第二份真值源，
     而它第一次过时的症状是「筛得出旧名字筛不出新名字」。
  5. **空表有两读**：没筛中 与 这个租户还没有账。前者要连着「筛选项原样进谓词」一起说。
  6. **`actor_id` 为 `null` 说的是「此人已不在名册」**（`user` 行被硬删时该列被
     `ondelete="SET NULL"` 抹平），那是一种事实而不是缺数据。所以那一格不画空白、
     也不画「记录缺失」——判定住 `features/audit/actorName.ts`。
  7. **`request_id` 为 `null` 的行没有轨迹页**（SQL 里 `request_id = X` 永远匹配不到 NULL），
     所以那一行**不渲染跳转**，而是写明没有关联串。不经中间件的直调通路就是这么长的，
     它是常态不是异常。

  筛选与游标同批这件事由 `useAuditLog` 记住（`applied`），页面不负责每页重传——
  漏带筛选的代价是「第二页换了条件」，而两张不相交的账拼成一张表看起来完全正常。
-->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import PageHeader from '../../layout/PageHeader.vue';
import { EMPTY_AUDIT_FILTERS, useAuditLog, type AuditFilters } from './useAuditLog';
import { useActorRoster } from './useActorRoster';
import { actorNameText } from './actorName';
import { readToolTrace } from './toolTrace';
import { blankToNull, nullableInputNumberValue } from '../../shared/fieldValue';
import { canReadAudit } from '../../shared/guards';
import { sessionState } from '../../shared/session';
import { formatDateTime } from '../../api/time';
import { orDash } from '../../shared/format';
import type { AuditRow } from '../../api/audit';

const router = useRouter();

// 主读整枚解开：模板只对**顶层**绑定自动脱壳（`rules/web.md`「模板吃到的可能是 ref 对象」那一格）。
const { rows, count, loading, loaded, error, hasMore, applied, filtering, reload, loadMore } =
  useAuditLog();

// 名字的另一半来源。**留成对象而不解开**：`error` / `loading` / `loaded` 三格在这一页已经有主
// （账那一读），同名解开会把两次独立请求的失败混成一次——与 `QaHistoryPage.vue` 的 `kb` 同一裁定。
// 代价点名：本页因此有第二枚嵌套 composable，`rules/web.md` 那条复扫字符类要一并加上 `actors`。
const actors = useActorRoster();

const actionText = ref('');
const targetTypeText = ref('');
const actorId = ref<number | null>(null);
const actorIdValue = nullableInputNumberValue(actorId);

const allowed = computed(() => canReadAudit(sessionState.whoami?.role));

const columns = [
  { title: '编号', dataIndex: 'audit_id', key: 'audit_id', width: 84 },
  { title: '写入', dataIndex: 'created_at', key: 'created_at', width: 168 },
  { title: '操作者', dataIndex: 'actor_id', key: 'actor_id', width: 210 },
  { title: '动作', dataIndex: 'action', key: 'action', width: 200 },
  { title: '对象', dataIndex: 'target_type', key: 'target', width: 180 },
  { title: '来源地址', dataIndex: 'ip', key: 'ip', width: 132 },
  { title: '操作', key: 'actions', width: 108 },
];

onMounted(() => {
  // 两读并发：账不等名单，名单也不等账。串行会把首屏拉长成两个往返。
  void Promise.all([reload(draftFilters()), actors.reload()]);
});

/** 输入框里的草稿 → 要发出去的条件。空白折成 null（也就是「不筛」），不发 `?action=`。 */
function draftFilters(): AuditFilters {
  return {
    action: blankToNull(actionText.value),
    targetType: blankToNull(targetTypeText.value),
    actorId: actorId.value,
  };
}

function applyFilters(): void {
  void reload(draftFilters());
}

function clearFilters(): void {
  actionText.value = '';
  targetTypeText.value = '';
  actorId.value = null;
  void reload(EMPTY_AUDIT_FILTERS);
}

/** 这一行有没有可跳的轨迹页。`request_id` 为 null 时压根没有这一页（见文件头第 7 条）。 */
function hasTrail(row: AuditRow): boolean {
  return row.request_id !== null;
}

function gotoTrail(row: AuditRow): void {
  if (row.request_id === null) {
    return;
  }
  void router.push({ name: 'audit-trail', params: { requestId: row.request_id } });
}

/**
 * 操作者那一格上面一行的人话名。判定（四档 + 硬删那一档）全在 `actorName.ts`，
 * 页面只负责把**账面坐标**再画一行在下面——富化只增加信息，从不替换账面串。
 */
function actorName(row: AuditRow): string {
  return actorNameText(row.actor_id, {
    rows: actors.rows.value,
    loaded: actors.loaded.value,
    pending: actors.loading.value,
  });
}

/**
 * 工具账那一行的摘要（第几步 / 成没成 / 耗时）。**非工具行返回 null 就不画第二行**：
 * 把登录账也标上「轨迹」是把两族不合并的规矩（全局硬规矩 10）在视觉上毁掉。
 *
 * `malformed` 那一档要把缺的格说出来——一句「轨迹读不出」会让人以为是自己看错了，
 * 而真相是写侧少交了一键，那是能回去查的。
 */
function toolLine(row: AuditRow): string | null {
  const read = readToolTrace(row);
  if (read.kind === 'not_tool') {
    return null;
  }
  if (read.kind === 'unreadable') {
    return '这条账的详情读不出';
  }
  if (read.kind === 'malformed') {
    return `轨迹缺格：${read.missing.join('、')}`;
  }
  const trace = read.trace;
  return `第 ${trace.step} 步 · ${trace.ok ? '成功' : '失败'} · ${trace.elapsedMs} ms`;
}

/** 客体坐标的含义由客体类型决定（`session` 放会话 id 的串，`tool` 放工具名），界面不解释它。 */
function targetText(row: AuditRow): string {
  if (row.target_type === null && row.target_id === null) {
    return '—';
  }
  const type = row.target_type === null ? '（无类型）' : row.target_type;
  const id = row.target_id === null ? '（无坐标）' : row.target_id;
  return `${type} · ${id}`;
}

/** 生效中的筛选项回显。翻页时它说的才是「这一批行是怎么读出来的」，而不是输入框里的草稿。 */
const appliedText = computed(() => {
  const current = applied.value;
  const parts: string[] = [];
  if (current.action !== null) {
    parts.push(`动作 = ${current.action}`);
  }
  if (current.targetType !== null) {
    parts.push(`客体类型 = ${current.targetType}`);
  }
  if (current.actorId !== null) {
    parts.push(`操作者 = ${current.actorId}`);
  }
  return parts.join('　');
});

/** 名字那一读失败时的排障话术。账读成功而名单读失败是这张表唯一自相矛盾的形状。 */
function actorReadIssue(): string {
  const rosterError = actors.error.value;
  if (rosterError === null) {
    return '名册名单一次都没有读成功。';
  }
  return `${rosterError.message}（${rosterError.code}　${rosterError.requestId ?? '无排障码'}）`;
}
</script>

<template>
  <div class="audit-page">
    <PageHeader
      title="审计账"
      hint="本租户的只追加账，按编号降序（编号序不是时间序，同秒写入的行必然并列）。只读，不给总数。"
    >
      <template #actions>
        <a-button size="small" :loading="loading" @click="reload()">刷新</a-button>
      </template>
    </PageHeader>

    <!-- 入口对 `kb_admin` 是隐藏的，但地址仍然到得了。这一条先把话说在前面，
         否则下面的 403 会被读成「界面漏做了什么」。 -->
    <a-alert
      v-if="!allowed"
      type="warning"
      show-icon
      class="audit-page__notice"
      message="当前身份不在审计放行集内。"
      :description="`审计读端的放行集是 auditor 与 super_admin，与管理面那枚互不包含——能改东西不等于能看每个人的操作记录。侧栏隐藏这一格是界面侧的提示，不是裁决：绕过界面直发请求同样得到 403 permission_denied。服务端回的 role 是「${sessionState.whoami?.role ?? '（没取到）'}」。`"
    />

    <a-alert
      v-if="error !== null"
      type="error"
      show-icon
      class="audit-page__notice"
      message="这一页没读出来"
      :description="`${error.message}（${error.code}　${error.requestId ?? '无排障码'}）。空表与读失败是两件事：读失败时下面这张表不代表这个租户的账。`"
    />

    <!-- 名字是第二次请求读来的，所以它有自己的失败形状：账读成功而名单读失败时，
         整列会变成「用户 N（名单没读出来）」，不代表这些人不存在。 -->
    <a-alert
      v-if="rows.length > 0 && !actors.loading.value && !actors.loaded.value"
      type="warning"
      show-icon
      class="audit-page__notice"
      message="名册名单没读出来"
      :description="`${actorReadIssue()}「操作者」这一列因此只能显示编号，那是运维故障不是数据事实。`"
    >
      <template #action>
        <a-button size="small" :loading="actors.loading.value" @click="actors.reload()">
          再读一次名单
        </a-button>
      </template>
    </a-alert>

    <a-alert
      v-else-if="actors.hasMore.value"
      type="info"
      show-icon
      class="audit-page__notice"
      message="名册名单还没读满"
      :description="`已读出 ${actors.count.value} 个人的名字；再往后会显示成「不在已读出的名单里」，那是名单不完整而不是这个人不存在。`"
    >
      <template #action>
        <a-button size="small" :loading="actors.loading.value" @click="actors.loadMore()">
          再多读一页
        </a-button>
      </template>
    </a-alert>

    <a-space class="audit-page__filters" wrap :size="12">
      <a-input
        v-model:value="actionText"
        class="audit-page__field"
        placeholder="动作名（原样匹配，例如 auth_login）"
        allow-clear
        @press-enter="applyFilters"
      />
      <a-input
        v-model:value="targetTypeText"
        class="audit-page__field"
        placeholder="客体类型（例如 session / tool）"
        allow-clear
        @press-enter="applyFilters"
      />
      <a-input-number
        v-model:value="actorIdValue"
        class="audit-page__field-narrow"
        placeholder="操作者编号"
        :min="1"
        :controls="false"
      />
      <a-button type="primary" size="small" :loading="loading" @click="applyFilters">按条件读</a-button>
      <a-button size="small" :disabled="!filtering" @click="clearFilters">清条件</a-button>
    </a-space>

    <p v-if="filtering" class="audit-page__applied">
      这一批行是用「{{ appliedText }}」读出来的；往后再读一页带的仍是这组条件。
    </p>

    <p v-if="loaded && rows.length > 0" class="audit-page__count">
      已读出 {{ count }} 行{{ hasMore ? '，后面还有' : '，这就是读到的全部' }}。
      这一族不给总数。
    </p>

    <a-table
      :data-source="rows"
      :columns="columns"
      :loading="loading"
      :pagination="false"
      row-key="audit_id"
      size="middle"
    >
      <template #emptyText>
        <!-- 空表两读分开：筛出来的空 与 本来就没有账。前者不能读成「这个人没做过任何动作」。 -->
        <div class="audit-page__empty">
          <template v-if="!loaded">尚未成功读出任何一行。上面的错误栏说明了原因。</template>
          <template v-else-if="filtering">
            按「{{ appliedText }}」一行都没读到。动作名是原样进谓词的，
            而这个租户里从来没出现过这个名字也回这一句——后端没有动作名单可以对照。
          </template>
          <template v-else>这个租户还没有任何审计账。</template>
        </div>
      </template>

      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'audit_id'">
          <a-typography-text code>{{ record.audit_id }}</a-typography-text>
        </template>

        <template v-else-if="column.key === 'created_at'">
          {{ formatDateTime(record.created_at, '没有时间') }}
        </template>

        <template v-else-if="column.key === 'actor_id'">
          <div class="audit-page__actor">
            <span>{{ actorName(record as AuditRow) }}</span>
            <span v-if="record.actor_id !== null" class="audit-page__coordinate">
              用户 {{ record.actor_id }}
            </span>
          </div>
        </template>

        <template v-else-if="column.key === 'action'">
          <!-- 动作名原样显示：没有注册表，译名表就会成为第二份真值源（见文件头第 4 条）。 -->
          <a-tag :color="hasTrail(record as AuditRow) ? 'blue' : 'default'">
            {{ orDash(record.action) }}
          </a-tag>
          <div v-if="toolLine(record as AuditRow) !== null" class="audit-page__trace">
            {{ toolLine(record as AuditRow) }}
          </div>
        </template>

        <template v-else-if="column.key === 'target'">
          <!-- `type` 的值域里没有 `'default'`（normal 那一档是「不传」），传它是 TS2322。 -->
          <a-typography-text :type="record.target_type === null ? 'secondary' : undefined">
            {{ targetText(record as AuditRow) }}
          </a-typography-text>
        </template>

        <template v-else-if="column.key === 'ip'">
          {{ orDash(record.ip) }}
        </template>

        <template v-else-if="column.key === 'actions'">
          <a-button
            v-if="hasTrail(record as AuditRow)"
            type="link"
            size="small"
            @click="gotoTrail(record as AuditRow)"
          >
            看这一次
          </a-button>
          <a-tooltip v-else title="这一行没落关联串，没有可对照的轨迹页（直调通路就是这么长的）">
            <span class="audit-page__unlinked">无关联串</span>
          </a-tooltip>
        </template>
      </template>
    </a-table>

    <div v-if="hasMore" class="audit-page__more">
      <a-button size="small" :loading="loading" @click="loadMore()">再往前读一页</a-button>
    </div>
  </div>
</template>

<style scoped>
.audit-page {
  max-width: 1180px;
}

.audit-page__notice {
  margin-bottom: 12px;
}

.audit-page__filters {
  margin-bottom: 12px;
}

.audit-page__field {
  width: 240px;
}

.audit-page__field-narrow {
  width: 140px;
}

.audit-page__applied {
  margin: 0 0 10px;
  color: rgba(0, 0, 0, 0.55);
  font-size: 13px;
}

.audit-page__count {
  margin: 0 0 10px;
  color: rgba(0, 0, 0, 0.55);
  font-size: 13px;
}

.audit-page__actor {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.audit-page__coordinate {
  color: rgba(0, 0, 0, 0.4);
  font-size: 12px;
}

.audit-page__trace {
  color: rgba(0, 0, 0, 0.5);
  font-size: 12px;
}

.audit-page__unlinked {
  color: rgba(0, 0, 0, 0.35);
  font-size: 12px;
}

.audit-page__empty {
  padding: 24px 0;
  color: rgba(0, 0, 0, 0.45);
  text-align: center;
}

.audit-page__more {
  margin-top: 12px;
}
</style>
