<!--
  本轮对话的列表。数据来自 `useChatRun`，端点是 `POST /v1/chat/stream`。

  **这一列只装本轮**：`useChatRun` 的状态在内存里，刷新即空。这**不是**服务端没有历史——
  历史住在 `GET /v1/qa-sessions/{session_id}/messages`，界面侧的通路是
  `api/qaSessions.ts` 加 `features/qa/QaSessionPage.vue`（入口在侧栏「历史会话」）。
  原先这里写「路由树上不存在读会话消息的端点，所以刷新即空是服务端现状」，
  2026-12-18 随那一枚读端交付被现量否证，已改口。
  把历史并进本页继续问要问答页接受一个外部 `session_id`（后端 `POST /v1/chat/stream` 收这一格），
  那是在册未做项，不是本列漏渲染。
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
