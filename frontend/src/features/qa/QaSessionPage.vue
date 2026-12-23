<!--
  一场历史会话的明细。消费 `GET /v1/qa-sessions/{session_id}/messages`
  （契约见 `docs/api.md` 同名小节，模块口径在 `rules/http-entry.md`「问答历史读端一族」），
  编排是 `useQaMessages`。地址栏那一段是唯一的坐标来源。
  每一条非用户行下面另挂一块归因榜（`RetrievalTraceBlock.vue`，消费
  `GET /v1/qa/messages/{message_id}/trace`）——它**不在本页发请求**，展开才发，
  所以本页的读取次数与它的在场与否无关（六件里的第五条）。

  六件必须写在页面上的事：

  1. **这一页只读，且正文不做富文本渲染。** 全仓 `v-html` 只允许有一处（判据在
     `tests/test_frontend_markdown_gate.py`，落点 `features/chat/AnswerDoneBlock.vue`）。
     把历史并进那条管线要先把 `AnswerView.done` 的可空性放宽——而那里的
     `citations` / `degraded_codes` / `model` 非空，本面这三格**可以是 null**
     （JSON 读不出就是读不出，不许折成空数组）。为了渲染富文本去抹掉那一格的可空性，
     等于用一条真 facts 换一次好看。开第二个 `v-html` 消费点是对那道安全闸的重新裁决，
     不在本步射程内。
  2. **四种下场分开渲染**：地址里的编号不成立（没发请求）/ 404 读不到这场 /
     200 但这场没有消息 / 请求失败。把 404 画成空列表，用户会以为自己的对话被清了。
  3. **null 不画成 0**。`tokens_*` 为 null 是「这一条没记账」，`latency_ms` 同理；
     画成 0 就是凭空造一个读数（规矩 10）。
  4. **`refusal_reason` 非空时，中断标记与那半截正文要同时出现。** 只画标记会把一次
     部分成功的回答显示成一次空白失败——与 `AnswerDoneBlock.vue` 同一条判据。
  5. **归因榜只交一枚坐标（`message_id`），不在本页发请求、也不在本页判榜。** 它的六条口径
     （为什么不预取、为什么不补空档、为什么 `request_id` 不做跳转）全在
     `RetrievalTraceBlock.vue` 的头注里，页面这一侧只负责「哪一行下面长这一块」。
  6. **那一行的判据与下面读数那一格逐字相同**：`row.role !== 'user'` 而不是 `=== 'assistant'`。
     真 MySQL 会把 ENUM 外的值折成空串（规矩 11），按后者写会让一条脏值的答案行既没有 token
     读数也没有归因榜——而榜恰恰是脏值那一格**最该被看一眼**的证据。

  次序：消息按会话内 `ordinal` 升序（旧 → 新），第一屏是对话的**开头**而不是最近几条。
-->
<script setup lang="ts">
import { computed, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import PageHeader from '../../layout/PageHeader.vue';
import RetrievalTraceBlock from './RetrievalTraceBlock.vue';
import { useQaMessages } from './useQaMessages';
import type { QaMessageRow } from '../../api/qaSessions';
import { formatDateTime } from '../../api/time';
import { degradedCodeLabel, messageRoleLabel, refusalLabel } from '../../shared/labels';
import { orDash, parseRouteId } from '../../shared/format';

const route = useRoute();
const router = useRouter();
// **必须解构**：模板只对「setup 直接绑定的 ref」自动解包，`loading` 这种「对象里的一格」
// 在模板里是那枚 `Ref` 本身（判据是 `:loading` 收到 `Ref<boolean>` 而报 TS2322，
// 不是渲染出一个空框）。`QaHistoryPage.vue` 那枚同判。
const { rows, loading, loaded, error, notFound, badRouteId, hasMore, load, loadMore } =
  useQaMessages();

const sessionId = computed(() => parseRouteId(route.params.sessionId));

/** 「未记账」而不是 0：null 说的是这一格没有读数。 */
function tokenText(value: number | null): string {
  return value === null ? '未记账' : String(value);
}

/**
 * 引用那一格的三档话术。
 *
 * `null` = 记录读不出（JSON 列里不是 list），`[]` = 确实一个都没有，非空 = 有 n 条。
 * 前两档折成一档，就分不清「库里坏了」与「这一答没引用」。
 */
function citationText(row: QaMessageRow): string {
  if (row.citations === null) {
    return '引用记录读不出';
  }
  if (row.citations.length === 0) {
    return '无引用';
  }
  return `${row.citations.length} 条引用`;
}

function degradedText(row: QaMessageRow): string {
  if (row.degraded_codes === null) {
    return '降级码读不出';
  }
  if (row.degraded_codes.length === 0) {
    return '';
  }
  return row.degraded_codes.map(degradedCodeLabel).join(' · ');
}

/** 引用的正文只在本页显示「是哪一块」，不逐条展开——展开要再拉一次分块，列表侧没有那一枚读端。 */
function citationBrief(row: QaMessageRow): string[] {
  if (row.citations === null) {
    return [];
  }
  return row.citations.map(
    (item) => `[${item.number}] ${orDash(item.title)} · 分块 ${item.chunk_id}`,
  );
}

function backToList(): void {
  void router.push({ name: 'qa-history' });
}

// `immediate: true` 让「刷新直接进这一页」与「从列表点进来」走同一条通路：
// 前者不会触发 `sessionId` 的变化，少了它这一页就停在空态。
watch(sessionId, (value) => void load(value), { immediate: true });
</script>

<template>
  <div class="qa-session">
    <PageHeader
      :title="sessionId === null ? '会话明细' : `会话 ${sessionId}`"
      hint="按会话内序号升序（最早的在最上）。这一页只读，正文按纯文本渲染。"
    >
      <template #actions>
        <a-button size="small" @click="backToList">返回历史</a-button>
        <a-button
          size="small"
          :loading="loading"
          @click="load(sessionId)"
        >
          重读
        </a-button>
      </template>
    </PageHeader>

    <a-alert
      v-if="badRouteId"
      type="warning"
      show-icon
      class="qa-session__notice"
      message="地址里的会话编号不成立"
      description="这一格没有向服务端发过请求，所以下面这些条既不是「你的对话被清了」也不是「查无此项」。"
    />

    <a-alert
      v-else-if="notFound"
      type="warning"
      show-icon
      class="qa-session__notice"
      message="这一场会话读不到"
      description="服务端回的是 not_found，它不区分「不存在」「不是你的」「归属被抹平」四种事实——这是刻意的，分开说就等于对外承认哪些编号属于别人。"
    />

    <a-alert
      v-else-if="error !== null"
      type="error"
      show-icon
      class="qa-session__notice"
      message="这一页没读出来"
      :description="`${error.message}（${error.code}　${error.requestId ?? '无排障码'}）。`"
    />

    <a-empty
      v-else-if="loaded && rows.length === 0"
      description="这一场会话没有消息行。"
      class="qa-session__empty"
    />

    <ol v-if="rows.length > 0" class="qa-session__list">
      <li v-for="row in rows" :key="row.message_id" class="qa-message">
        <div class="qa-message__head">
          <a-tag :color="row.role === 'assistant' ? 'blue' : 'default'">
            {{ messageRoleLabel(row.role) }}
          </a-tag>
          <span class="qa-message__ordinal">序号 {{ row.ordinal }}</span>
          <span class="qa-message__time">{{ formatDateTime(row.created_at) }}</span>
        </div>

        <a-alert
          v-if="row.refusal_reason !== null"
          type="warning"
          show-icon
          class="qa-message__refusal"
          :message="refusalLabel(row.refusal_reason)"
          description="下面保留的是这一条实际落库的正文，可能是半截。"
        />

        <p class="qa-message__body">{{ row.content }}</p>

        <!--
          判据是「不是 user 行」而不是「是 assistant 行」：`MessageRole` 今天只有两值，
          但真 MySQL 会把成员外的值折成空串（规矩 11），按后者写就会让一行的模型与 token
          读数在脏值上凭空消失——那一格明明是库里存在的事实。
        -->
        <div v-if="row.role !== 'user'" class="qa-message__reads">
          <span>
            实际模型 {{ orDash(row.model) }}
            <template v-if="row.requested_model !== row.model">
              （请求 {{ orDash(row.requested_model) }}）
            </template>
          </span>
          <span>入 {{ tokenText(row.tokens_input) }} / 出 {{ tokenText(row.tokens_output) }}</span>
          <span>耗时 {{ row.latency_ms === null ? '未记账' : `${row.latency_ms} ms` }}</span>
          <span>{{ citationText(row) }}</span>
          <a-tag v-if="row.is_degraded" color="orange">已降级</a-tag>
          <span v-if="degradedText(row) !== ''" class="qa-message__codes">{{ degradedText(row) }}</span>
        </div>

        <ul v-if="citationBrief(row).length > 0" class="qa-message__cites">
          <li v-for="brief in citationBrief(row)" :key="brief">{{ brief }}</li>
        </ul>

        <!-- 判据与上面 `.qa-message__reads` 逐字相同（页面头注第 6 条），所以这里不复用那个容器：
             榜自带折叠区与告警块，塞进那一行 flex 会把「读数」与「派生榜」画成同一层东西。 -->
        <RetrievalTraceBlock v-if="row.role !== 'user'" :message-id="row.message_id" />
      </li>
    </ol>

    <div v-if="hasMore" class="qa-session__more">
      <a-button size="small" :loading="loading" @click="loadMore()">
        往后读一页
      </a-button>
      <span class="qa-session__more-note">
        这一族只有「往后读」，没有「跳到最新」——反向游标后端未做。
      </span>
    </div>
  </div>
</template>

<style scoped>
.qa-session__notice {
  margin-bottom: 12px;
}

.qa-session__empty {
  padding: 32px 0;
}

.qa-session__list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.qa-message {
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 6px;
  padding: 12px 14px;
  background: #fff;
}

.qa-message__head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
  font-size: 12px;
  color: rgba(0, 0, 0, 0.55);
}

.qa-message__body {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  line-height: 1.7;
}

.qa-message__refusal {
  margin-bottom: 8px;
}

.qa-message__reads {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 10px;
  font-size: 12px;
  color: rgba(0, 0, 0, 0.55);
}

.qa-message__codes {
  color: #d46b08;
}

.qa-message__cites {
  margin: 8px 0 0;
  padding-left: 20px;
  font-size: 12px;
  color: rgba(0, 0, 0, 0.65);
}

.qa-session__more {
  margin-top: 14px;
  display: flex;
  align-items: center;
  gap: 10px;
}

.qa-session__more-note {
  font-size: 12px;
  color: rgba(0, 0, 0, 0.45);
}
</style>
