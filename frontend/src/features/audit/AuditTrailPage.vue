<!--
  一次请求的审计轨迹。消费 `GET /v1/audit/requests/{request_id}`
  （契约见 `docs/api.md` 同名小节，模块口径在 `rules/http-entry.md`「审计账的 HTTP 读端」一节），
  编排是 `useAuditTrail`（升序 `after_id`），工具账那四档判定住 `features/audit/toolTrace.ts`。

  这一页存在的理由是路线图那句「今天写了没人看得见」：`audit_log.detail` 里那六键
  （第几步、哪次调用、成没成、多久、入参摘要、哪些码）从写入那天起没有任何读端。

  六件页面必须说破的事：

  1. **两族账一起回，且这一族只筛关联串不筛动作**。登录那一族与工具轨迹那一族共用
     `request_id` 这一列，所以「这一次有几步工具」是数出来的而不是问出来的——
     那个数由编排算（`useAuditTrail.toolSteps`），页面不自己再数一遍（两处数出两个数是规矩 10）。
  2. **空轨迹是 200 + 空数组，不是 404**。三种成因（这次走的是固定管线、`request_id` 落成了
     NULL、那枚串是手抄来的）在库里不可区分，所以文案只能说「这一次没有可出示的审计行」，
     **不得暗示那枚串无效**——报 404 等于让界面说一句假话。
  3. **步序取 `detail.step`，不取 `created_at`**。后者只有秒精度而两次工具调用落在同一秒是常态，
     那一列里的整数是唯一定序依据。升序游标给的是写入次序，与步序应当一致——
     不一致本身就是值得看一眼的读数，故两列都摆出来而不是只摆一个。
  4. **`arguments` 里的值是写侧脱敏后的读数**（`agent/outcome.py:summarize_arguments`：
     短标量逐字留，其余折成 `<masked:N chars>` / `<masked:opaque>`）。读端**不再遮一遍**——
     两层遮罩必然分叉。那枚 N 是「遮掉多少」的读数，不许翻成「已隐藏」。
  5. **`ok=false` 不是「这一页失败了」**：它说的是那一跳没成，而整轮问答可能照常答出来了。
     所以那一格是账的一列，不参与本页的错误提示。
  6. **`detail` 为 `null` 说「这一格读不出」，不说「本次没有详情」**：列是 NOT NULL 且两族写者
     都显式交一个真 dict，走到那一支只可能是库里躺着脏值——那是数据事实不是一次空操作。

  坐标是串不是整数，所以这一页**不吃 `parseRouteId`**；它的合法性只由服务端的 `pattern` 与长度
  上界裁决，界面不抄第二份上界（`rules/web.md`「上限一类数字不许抄第二份」那一格）：
  一枚过长或非法的串照实发出去、拿回真 422。只有「压根没给坐标」在本地判。
-->
<script setup lang="ts">
import { computed, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import PageHeader from '../../layout/PageHeader.vue';
import { useAuditTrail } from './useAuditTrail';
import { useActorRoster } from './useActorRoster';
import { actorNameText } from './actorName';
import {
  claimsToolTrace,
  readToolTrace,
  toolArgsText,
  toolCodesText,
  type ToolTraceView,
} from './toolTrace';
import { canReadAudit } from '../../shared/guards';
import { sessionState } from '../../shared/session';
import { formatDateTime } from '../../api/time';
import { orDash } from '../../shared/format';
import type { AuditRow } from '../../api/audit';

const route = useRoute();
const router = useRouter();

// 主读解开（模板只对顶层绑定脱壳）；名单留成对象——它那一读的 error/loading/loaded
// 与账那一读同名，解开就把两次请求的失败混成一次。**新增第二枚嵌套 composable 时，
// `rules/web.md` 那条复扫字符类要一并加上 `actors`。**
const {
  rows,
  count,
  toolSteps,
  loading,
  loaded,
  error,
  hasMore,
  missingCoordinate,
  activeRequestId,
  load,
  loadMore,
} = useAuditTrail();
const actors = useActorRoster();

const allowed = computed(() => canReadAudit(sessionState.whoami?.role));

const columns = [
  { title: '编号', dataIndex: 'audit_id', key: 'audit_id', width: 84 },
  { title: '写入', dataIndex: 'created_at', key: 'created_at', width: 168 },
  { title: '动作', dataIndex: 'action', key: 'action', width: 170 },
  { title: '操作者', dataIndex: 'actor_id', key: 'actor_id', width: 200 },
  { title: '对象', dataIndex: 'target_type', key: 'target', width: 170 },
  { title: '详情', key: 'detail' },
];

/**
 * 路由段里的坐标。数组不猜哪一枚是对的（与 `shared/format.ts:parseRouteId` 同判据：
 * 替用户挑一枚坐标去问服务端，症状是页面显示的与读出来的不是同一次请求）。
 *
 * 这里**不 trim 也不判长度**：那两件事归服务端。空白串由 `pattern` 挡成真 422，
 * 过长同理——界面预先挡只会造出一枚后端没有的码（界面无权扩列，见 `docs/api.md`）。
 */
function coordinateOf(raw: unknown): string | null {
  return typeof raw === 'string' && raw !== '' ? raw : null;
}

// 地址变了就重读：从列表跳另一枚关联串时组件不重新挂载，只 `onMounted` 会留下上一轮的账。
// `immediate: true` 而不是另写一次首读——两发会读回同一页。
watch(
  () => route.params.requestId,
  (raw) => {
    void Promise.all([load(coordinateOf(raw)), actors.reload()]);
  },
  { immediate: true },
);

/** 刷新吃的是**本窗口那枚坐标**而不是地址：地址可能在读数之后已被改写。 */
function reloadBoth(): void {
  void load(activeRequestId.value);
}

function gotoList(): void {
  void router.push({ name: 'audit' });
}

/**
 * 这一行是不是工具账。**页里不重拼判定**：动作名是一枚跨语言抄写（`toolTrace.ts` 头注第一条），
 * 这里再比一次字面量就是第二个真值源——后端改名时两侧都静默。走 `claimsToolTrace` 之后，
 * 「表格里那几行是工具账」与「下面展开的那几节」与编排里 `toolSteps` 那个数**同源**，
 * 三处对不上只剩「有人绕过这枚函数」一种可能。
 */
function toolRow(row: AuditRow): boolean {
  return claimsToolTrace(row);
}

/** 表格里的第二行：工具账的短摘要。非工具行返回 null 就不画（两族不合并，规矩 10）。 */
function traceLine(row: AuditRow): string | null {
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
  return `第 ${read.trace.step} 步`;
}

/** 详情那一格的人话串。`null` 与 `{}` 是两个档，不许互相顶替（见文件头第 6 条）。 */
function detailText(row: AuditRow): string {
  if (row.detail === null) {
    return '读不出（列里躺着读不懂的值）';
  }
  const keys = Object.keys(row.detail);
  if (keys.length === 0) {
    return '这一格确实是空的';
  }
  if (toolRow(row)) {
    // 工具账的六键在下面那一节展开，这里不重复一遍键名。
    return '见下面的工具轨迹';
  }
  return keys.join('、');
}

function actorName(row: AuditRow): string {
  return actorNameText(row.actor_id, {
    rows: actors.rows.value,
    loaded: actors.loaded.value,
    pending: actors.loading.value,
  });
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

/**
 * 轨迹一节的展示单元：**一次判定摊成一份数据**。
 *
 * 为什么不在模板里连着调七次 `readToolTrace(row)` 再各自取一键：`ToolTraceRead` 是判别联合，
 * 模板脱不了壳，只能靠一个已经把窄化做完的中间形状。判定与 `toolSteps` 同源（都走
 * `claimsToolTrace`），所以「上面表格里的工具行数」与「下面几小节」结构性不可能对不上。
 */
interface TraceStep {
  auditId: number;
  row: AuditRow;
  /** 只有 `trace` 档非空。其余三档走 `traceLine` 那一句话。 */
  trace: ToolTraceView | null;
  argsText: string;
  codesText: string;
  missing: string;
}

const steps = computed<TraceStep[]>(() =>
  rows.value
    .filter(toolRow)
    .map((row) => {
      const read = readToolTrace(row);
      return read.kind === 'trace'
        ? {
            auditId: row.audit_id,
            row,
            trace: read.trace,
            argsText: toolArgsText(read.trace.args),
            codesText: toolCodesText(read.trace.codes),
            missing: '',
          }
        : {
            auditId: row.audit_id,
            row,
            trace: null,
            argsText: '',
            codesText: '',
            missing: read.kind === 'malformed' ? read.missing.join('、') : '',
          };
    }),
);
</script>

<template>
  <div class="trail-page">
    <PageHeader
      title="一次请求的审计轨迹"
      hint="按编号升序读回同一枚关联串留下的全部审计行：登录那一族与工具轨迹那一族共用这一列，两族一起回。"
    >
      <template #actions>
        <a-button size="small" :loading="loading" @click="reloadBoth">刷新</a-button>
        <a-button size="small" @click="gotoList">回到审计账</a-button>
      </template>
    </PageHeader>

    <p v-if="activeRequestId !== null" class="trail-page__coordinate">
      关联串：<a-typography-text code>{{ activeRequestId }}</a-typography-text>
    </p>

    <a-alert
      v-if="!allowed"
      type="warning"
      show-icon
      class="trail-page__notice"
      message="当前身份不在审计放行集内。"
      description="审计读端的放行集是 auditor 与 super_admin，与管理面那枚互不包含。侧栏隐藏是界面提示不是裁决：绕过界面直发这一发同样得到 403 permission_denied。"
    />

    <a-alert
      v-if="missingCoordinate"
      type="warning"
      show-icon
      class="trail-page__notice"
      message="地址里没有关联串。"
      description="这一发没到服务端。从审计账列表里点「看这一次」进来才带得上坐标；`request_id` 为 null 的那些行本来就没有轨迹页可去。"
    />

    <a-alert
      v-else-if="error !== null"
      type="error"
      show-icon
      class="trail-page__notice"
      message="这一次没读出来"
      :description="`${error.message}（${error.code}　${error.requestId ?? '无排障码'}）。这一族读不到行时回的是 200 空数组而不是 404，所以下面那张表的空白说的是读失败，不是「没有账」。`"
    />

    <a-alert
      v-if="rows.length > 0 && !actors.loading.value && !actors.loaded.value"
      type="warning"
      show-icon
      class="trail-page__notice"
      message="名册名单没读出来"
      description="账读出来了，人换不出名字。「操作者」这一列因此只能显示编号，那是运维故障不是数据事实。"
    >
      <template #action>
        <a-button size="small" :loading="actors.loading.value" @click="actors.reload()">
          再读一次名单
        </a-button>
      </template>
    </a-alert>

    <p v-if="loaded && rows.length > 0" class="trail-page__count">
      已读出 {{ count }} 行，其中 {{ toolSteps }} 行是工具调用账<template v-if="hasMore">
        （后面还有）</template
      >。这一族不给总数。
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
        <div class="trail-page__empty">
          <template v-if="missingCoordinate">地址没带关联串，这一发没到服务端。</template>
          <template v-else-if="!loaded">还没读成功，上面的错误栏说明了原因。</template>
          <template v-else>
            这一次没有可出示的审计行。<br />
            这不代表那枚关联串无效：走固定管线的问答压根不产生工具账，
            不经中间件的直调通路会把那一列落成 NULL，而手工抄来的串在库里就是查无其行——
            三种成因在库里不可区分，本端点对三种都回 200 空数组。
          </template>
        </div>
      </template>

      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'audit_id'">
          <a-typography-text code>{{ record.audit_id }}</a-typography-text>
        </template>

        <template v-else-if="column.key === 'created_at'">
          {{ formatDateTime(record.created_at, '没有时间') }}
        </template>

        <template v-else-if="column.key === 'action'">
          <a-tag :color="toolRow(record as AuditRow) ? 'blue' : 'default'">
            {{ orDash(record.action) }}
          </a-tag>
          <div v-if="traceLine(record as AuditRow) !== null" class="trail-page__trace">
            {{ traceLine(record as AuditRow) }}
          </div>
        </template>

        <template v-else-if="column.key === 'actor_id'">
          <div class="trail-page__actor">
            <span>{{ actorName(record as AuditRow) }}</span>
            <span v-if="record.actor_id !== null" class="trail-page__coordinate-inline">
              用户 {{ record.actor_id }}
            </span>
          </div>
        </template>

        <template v-else-if="column.key === 'target'">
          {{ targetText(record as AuditRow) }}
        </template>

        <template v-else-if="column.key === 'detail'">
          <a-typography-text
            :type="record.detail === null ? 'danger' : 'secondary'"
            :code="!toolRow(record as AuditRow)"
          >
            {{ detailText(record as AuditRow) }}
          </a-typography-text>
        </template>
      </template>
    </a-table>

    <div v-if="hasMore" class="trail-page__more">
      <a-button size="small" :loading="loading" @click="loadMore()">往后再接一页</a-button>
    </div>

    <!-- 工具轨迹那一节与上面那张表**是同一批行的两种投影**，不是第二次请求：
         所以这一节没有自己的 loading / error，也不该有——多一套状态就会与上面不同步。 -->
    <section v-if="steps.length > 0" class="trail-page__section">
      <h2 class="trail-page__title">工具轨迹</h2>
      <p class="trail-page__note">
        步序取 <a-typography-text code>detail.step</a-typography-text>（轨迹内 1 基序号），
        <strong>不取写入时刻</strong>——那一列只有秒精度，两次调用落在同一秒是常态。
        入参是写侧脱敏后的读数，读端不再遮第二遍；
        <a-typography-text code>&lt;masked:N chars&gt;</a-typography-text>
        里的 N 是「遮掉多少」的读数，不翻成「已隐藏」。
      </p>

      <div v-for="step in steps" :key="step.auditId" class="trail-page__step">
        <dl v-if="step.trace !== null" class="trail-page__fields">
          <dt>第几步</dt>
          <dd>
            {{ step.trace.step }}
            <a-tag :color="step.trace.ok ? 'green' : 'red'">
              {{ step.trace.ok ? '这一跳成' : '这一跳没成' }}
            </a-tag>
            <span class="trail-page__muted">{{ step.trace.elapsedMs }} ms</span>
          </dd>
          <dt>工具</dt>
          <dd>{{ orDash(step.row.target_id) }}</dd>
          <dt>调用</dt>
          <dd><a-typography-text code>{{ orDash(step.trace.callId) }}</a-typography-text></dd>
          <dt>入参</dt>
          <dd class="trail-page__args">{{ step.argsText }}</dd>
          <dt>码</dt>
          <dd>{{ step.codesText }}</dd>
          <dt>编号</dt>
          <dd class="trail-page__muted">{{ step.auditId }}</dd>
        </dl>
        <div v-else class="trail-page__broken">
          <a-tag color="orange">{{ traceLine(step.row) }}</a-tag>
          <span v-if="step.missing !== ''" class="trail-page__muted">缺的格：{{ step.missing }}</span>
          <span class="trail-page__muted">
            审计编号 {{ step.auditId }}。这一行声称自己是工具账却读不出轨迹，
            上面那张表里它仍是原样一行——不折成「没有这一步」。
          </span>
        </div>
      </div>
    </section>

    <p v-else-if="loaded && rows.length > 0" class="trail-page__note">
      这一次有 {{ count }} 行账，但没有一行是工具调用账——可能它走的是固定管线，也可能确实没调工具。
    </p>
  </div>
</template>

<style scoped>
.trail-page {
  max-width: 1180px;
}

.trail-page__notice {
  margin-bottom: 12px;
}

.trail-page__coordinate {
  margin: 0 0 12px;
  color: rgba(0, 0, 0, 0.55);
  font-size: 13px;
  word-break: break-all;
}

.trail-page__count {
  margin: 12px 0 10px;
  color: rgba(0, 0, 0, 0.55);
  font-size: 13px;
}

.trail-page__trace {
  color: rgba(0, 0, 0, 0.5);
  font-size: 12px;
}

.trail-page__actor {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.trail-page__coordinate-inline {
  color: rgba(0, 0, 0, 0.4);
  font-size: 12px;
}

.trail-page__empty {
  padding: 24px 0;
  color: rgba(0, 0, 0, 0.45);
  text-align: center;
  line-height: 1.8;
}

.trail-page__more {
  margin-top: 12px;
}

.trail-page__section {
  margin-top: 24px;
}

.trail-page__title {
  margin: 0 0 8px;
  font-size: 16px;
  font-weight: 600;
}

.trail-page__note {
  margin: 0 0 12px;
  color: rgba(0, 0, 0, 0.55);
  font-size: 13px;
  line-height: 1.8;
}

.trail-page__step {
  border: 1px solid #e8e8e8;
  border-radius: 6px;
  padding: 12px 16px;
  margin-bottom: 10px;
}

.trail-page__broken {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.trail-page__fields {
  display: grid;
  grid-template-columns: 72px 1fr;
  gap: 6px 12px;
  margin: 0;
  font-size: 13px;
}

.trail-page__fields dt {
  color: rgba(0, 0, 0, 0.55);
}

.trail-page__fields dd {
  margin: 0;
  word-break: break-all;
}

.trail-page__args {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.trail-page__muted {
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
}
</style>
