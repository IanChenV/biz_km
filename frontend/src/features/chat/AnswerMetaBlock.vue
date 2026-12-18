<!--
  一条答案的落定读数。渲染 `done` 帧里除正文与引用之外的每一格（真值源
  `src/kb/services/generation/outcome.py:AnswerOutcome.column_values`，契约见
  `docs/api.md`「流式问答」）。

  这里的原则是**一格都不许缺**：`done` 的十二格是本轮界面唯一能看出「实际用了哪个模型、
  为什么降级、记了多少 token」的地方，少渲染一格，那一格的事实就只剩日志里有了。

  三格有专门的显示口径，都不允许顶替：
  - `tokens_input` / `tokens_output` / `latency_ms` 可为 **null**。「没记账」与「记了 0」
    是两句不同的话，渲染成 0 会把上游没回 usage 说成上游回了零 token。
  - `model` ≠ `requested_model` 时要同时显示两个名字，那是「换过模型」这件事在界面上
    唯一的可见形状（降级不静默，全局硬规矩 7）。
  - `degraded_codes` 为空数组与为 null 都不显示标记，但**非空时逐个可解释**（走 labels 的
    「认得就翻译、不认得原样显示」）。
-->
<script setup lang="ts">
import { computed } from 'vue';
import { degradedCodeLabel, refusalLabel } from '../../shared/labels';
import type { DoneFrame } from '../../sse/frameParser';

const props = defineProps<{ done: DoneFrame }>();

/** 实际模型与请求模型是否不同。两格都有值才判，缺任何一格都不主张「换过」。 */
const modelSwitched = computed(
  () =>
    props.done.model !== '' &&
    props.done.requested_model !== '' &&
    props.done.model !== props.done.requested_model,
);

const tokenText = computed(() => {
  const { tokens_input: input, tokens_output: output } = props.done;
  if (input === null && output === null) {
    return '未记账';
  }
  return `${input === null ? '未记' : input} / ${output === null ? '未记' : output}`;
});

const latencyText = computed(() =>
  props.done.latency_ms === null ? '未记账' : `${props.done.latency_ms} ms`,
);
</script>

<template>
  <div class="meta">
    <div class="meta__row">
      <a-tag v-if="done.is_degraded" color="orange">降级回答</a-tag>
      <a-tag v-else color="green">正常回答</a-tag>
      <a-tag v-if="modelSwitched" :color="'blue'">
        实际 {{ done.model }}（请求 {{ done.requested_model }}）
      </a-tag>
      <a-tag v-else>{{ done.model || done.requested_model }}</a-tag>
      <span class="meta__cell">令牌 入/出：{{ tokenText }}</span>
      <span class="meta__cell">耗时：{{ latencyText }}</span>
      <span class="meta__cell">第 {{ done.ordinal }} 轮 · {{ done.role }}</span>
    </div>
    <div v-if="done.refusal_reason !== null" class="meta__note meta__note--refusal">
      这是一次拒答：{{ refusalLabel(done.refusal_reason) }}
    </div>
    <div v-if="done.degraded_codes.length > 0" class="meta__note">
      降级码：
      <a-tag v-for="code in done.degraded_codes" :key="code">{{ degradedCodeLabel(code) }}</a-tag>
    </div>
  </div>
</template>

<style scoped>
.meta {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid #f0f0f0;
}

.meta__row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.meta__cell {
  color: rgba(0, 0, 0, 0.55);
  font-size: 12px;
}

.meta__note {
  margin-top: 6px;
  color: rgba(0, 0, 0, 0.55);
  font-size: 12px;
}

.meta__note--refusal {
  color: #a8202a;
}
</style>
