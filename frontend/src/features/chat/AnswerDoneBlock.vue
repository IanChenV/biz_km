<!--
  一条回答的渲染。输入是 `AnswerView`（流式过程中与落定后同一形状），
  数据来自 `POST /v1/chat/stream` 的帧（`docs/api.md`「流式问答」）。

  **四种下场各自成句，不合并**（合并就等于把「谁该去修」抹掉）：
  - `done` → 正文 + 十二格读数 + 引用；
  - `streamError` → 首字之后的失败，带后端 `(code, message)`；
  - `transportError` → 首字之前的信封 / 网络断 / 帧序列违例，带排障码；
  - `aborted` → 用户自己停的，**同时**显示中断标记与已经吐出来的那半截正文。
    只画「已中断」会把一次部分成功的回答显示成一次空白失败。

  半截正文在 `streamError` 那一支也留着——那正是「模型已经说了这些，然后断了」的事实。
-->
<script setup lang="ts">
import { computed, ref } from 'vue';
import { refusalLabel } from '../../shared/labels';
import type { AnswerView } from './useChatRun';
import AnswerMetaBlock from './AnswerMetaBlock.vue';
import CitationList from './CitationList.vue';

const props = defineProps<{ answer: AnswerView; streaming?: boolean }>();

const showCitations = ref(false);
const citationCount = computed(() => props.answer.done?.citations.length ?? 0);
const isEmptyStreaming = computed(
  () => props.streaming === true && props.answer.text === '' && props.answer.meta === null,
);
/** 拒答那一档：`done` 带回话术但 `refusal_reason` 非空，正文要显示，但不能读成「有答案」。 */
const refused = computed(
  () => props.answer.done !== null && props.answer.done.refusal_reason !== null,
);
</script>

<template>
  <article class="answer">
    <div v-if="answer.meta" class="answer__meta">
      会话 {{ answer.meta.session_id }} · 问题行 {{ answer.meta.message_id }} ·
      档位版本 {{ answer.meta.acl_version }}
    </div>

    <a-alert v-if="isEmptyStreaming" type="info" message="正在检索并生成…" show-icon />

    <div v-if="refused" class="answer__refusal">
      {{ refusalLabel(answer.done?.refusal_reason ?? null) }}
    </div>

    <p v-if="answer.text !== ''" class="answer__text">{{ answer.text }}</p>
    <a-typography-text v-else-if="!isEmptyStreaming && !streaming" type="secondary">
      这一轮没有带回正文
    </a-typography-text>

    <a-alert
      v-if="answer.aborted"
      class="answer__note"
      type="warning"
      message="你在答案说完之前停止了这一轮。上面是已经吐出来的部分。"
      show-icon
    />

    <a-alert
      v-if="answer.streamError"
      class="answer__note"
      type="error"
      :message="`生成过程中失败：${answer.streamError.message}`"
      :description="`错误码 ${answer.streamError.code}。这一轮已经吐出的正文保留在上面。`"
      show-icon
    />

    <a-alert
      v-if="answer.transportError"
      class="answer__note"
      type="error"
      :message="answer.transportError.message"
      :description="`错误码 ${answer.transportError.code} · ${answer.transportError.traceHint}`"
      show-icon
    />

    <ul v-if="answer.anomalies.length > 0" class="answer__anomalies">
      <li v-for="(note, index) in answer.anomalies" :key="index">{{ note }}</li>
    </ul>

    <AnswerMetaBlock v-if="answer.done" :done="answer.done" />

    <div v-if="citationCount > 0" class="answer__cites">
      <a-button size="small" type="link" @click="showCitations = !showCitations">
        {{ showCitations ? '收起' : '展开' }}引用（{{ citationCount }}）
      </a-button>
      <CitationList v-if="showCitations" :citations="answer.done?.citations ?? []" />
    </div>

    <div v-if="answer.pingCount > 0" class="answer__ping">保活帧 {{ answer.pingCount }} 次</div>
  </article>
</template>

<style scoped>
.answer {
  background: #ffffff;
  border: 1px solid #ededed;
  border-radius: 6px;
  padding: 14px 16px;
}

.answer__meta {
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
  margin-bottom: 8px;
}

.answer__text {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  line-height: 1.75;
}

.answer__refusal {
  color: #a8202a;
  font-size: 13px;
  margin-bottom: 6px;
}

.answer__note {
  margin-top: 12px;
}

.answer__anomalies {
  margin: 12px 0 0;
  padding-left: 20px;
  color: #8a6d1f;
  font-size: 12px;
}

.answer__cites {
  margin-top: 8px;
}

.answer__ping {
  margin-top: 8px;
  color: rgba(0, 0, 0, 0.35);
  font-size: 12px;
}
</style>
