<!--
  本轮对话的列表。数据来自 `useChatRun`，端点是 `POST /v1/chat/stream`。

  **这里没有历史可言**：路由树上不存在「读会话消息」的端点，所以刷新即空是服务端现状，
  不是界面漏做（`docs/api.md` 的问答面只有流式那一枚）。列表标题因此写「本轮」而不是「历史」。
-->
<script setup lang="ts">
import AnswerDoneBlock from './AnswerDoneBlock.vue';
import type { AnswerView, Turn } from './useChatRun';

defineProps<{
  turns: Turn[];
  /** 正在流式的那一格。为 null 表示这一轮没有在进行中。 */
  draft: AnswerView | null;
}>();
</script>

<template>
  <div class="thread">
    <template v-for="turn in turns" :key="turn.key">
      <div v-if="turn.kind === 'question'" class="thread__question">{{ turn.text }}</div>
      <AnswerDoneBlock v-else :answer="turn" />
    </template>
    <AnswerDoneBlock v-if="draft" :answer="draft" :streaming="true" />
  </div>
</template>

<style scoped>
.thread {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.thread__question {
  align-self: flex-end;
  max-width: 76%;
  background: #eaf0f8;
  border-radius: 6px;
  padding: 10px 14px;
  white-space: pre-wrap;
  word-break: break-word;
  line-height: 1.7;
}
</style>
