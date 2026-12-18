<!--
  状态标签。消费的是读端交回的状态串，不消费任何枚举类型：`jobTone.ts` 与 `shared/labels.ts`
  分别管配色与译名，本组件只做「把两件事拼成一个能扫读的东西，并且不藏原样值」。

  插槽里放 `labels.ts` 的译名，`title` 上放原始值——后者是刻意留的：一行脏值在中文译名表里
  会兜底回原样，但认得的值被译成「已成功」后，运维截图里就看不见 `succeeded` 这个词了，
  而 `docs/api.md` 的字段表、后端日志、对账报告用的都是那个英文 value。
-->
<script setup lang="ts">
import { computed } from 'vue';
import { jobToneOf, toneColor } from './jobTone';
import { jobStatusLabel, versionStatusLabel } from '../../shared/labels';

const props = withDefaults(
  defineProps<{
    /** 状态串。允许 null / 空串 / 枚举外的值——那正是要被看见的形状。 */
    status: string | null | undefined;
    /**
     * 译名走哪张表。
     *
     * `job` 走 `jobStatusLabel`，`version` 走 `versionStatusLabel`：两族名字像、值域不重叠
     * （`api/documents.ts` 头注第 2 条），拿作业表去翻版本状态会把 `ready` 翻成不认识。
     * 第三档 `plain` 给「连该用哪张表都不确定」的场合，只显原样值。
     */
    table?: 'job' | 'version' | 'plain';
    /** 附在标签后面的一句说明，如「第 2/3 次」。 */
    note?: string;
  }>(),
  { table: 'job', note: '' },
);

const tone = computed(() => jobToneOf(props.status));
const color = computed(() => toneColor(tone.value));
/** 原始值串。null / undefined / 空串统一成空串，`title` 于是不渲染一个空提示。 */
const raw = computed(() => (typeof props.status === 'string' ? props.status : ''));

const label = computed(() => {
  if (props.table === 'plain') {
    // 不知道该查哪张表就别猜：原样值交出去，认不出的值本来就该长这样。
    return raw.value === '' ? '（空值）' : raw.value;
  }
  return props.table === 'version'
    ? versionStatusLabel(props.status)
    : jobStatusLabel(props.status);
});
</script>

<template>
  <span class="job-tag">
    <a-tag :color="color" :title="raw">{{ label }}</a-tag>
    <span v-if="note" class="job-tag__note">{{ note }}</span>
  </span>
</template>

<style scoped>
.job-tag {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.job-tag__note {
  color: rgba(0, 0, 0, 0.55);
  font-size: 12px;
}
</style>
