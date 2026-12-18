<!--
  引用角标列表。数据来自 `done` 帧的 `citations`（十一格，真值源
  `src/kb/services/generation/outcome.py:AnswerCitation.as_row`，契约见 `docs/api.md`「流式问答」）。

  两格会写成假话：
  1. `page_start` / `page_end` 可为 null（非 PDF 来源就没有页码）。**null 是「没有这个坐标」，
     不是第 0 页**——按 0 渲染会凭空造出一个不存在的定位。
  2. 排序与显示都按 `number`，不用数组下标：`number` 是正文里角标的那个号，界面要能让用户
     拿它对上号。两者优先（后端会不会让下标与编号同序不是本层的契约，不去依赖它）。
-->
<script setup lang="ts">
import { computed } from 'vue';
import type { Citation } from '../../sse/frameParser';
import { chunkKindLabel } from '../../shared/labels';

const props = defineProps<{ citations: Citation[] }>();

/** 按角标编号升序，而不是按数组次序——两者不同序时正文里的「[2]」会指到别的块。 */
const ordered = computed(() =>
  [...props.citations].sort((left, right) => left.number - right.number),
);

function pageText(row: Citation): string {
  if (row.page_start === null) {
    return '无页码';
  }
  if (row.page_end === null || row.page_end === row.page_start) {
    return `第 ${row.page_start} 页`;
  }
  return `第 ${row.page_start}-${row.page_end} 页`;
}
</script>

<template>
  <ol v-if="ordered.length > 0" class="cites">
    <li v-for="row in ordered" :key="row.chunk_id" class="cites__item">
      <span class="cites__no">[{{ row.number }}]</span>
      <div class="cites__body">
        <div class="cites__title">
          {{ row.title }}
          <a-tag>{{ chunkKindLabel(row.kind) }}</a-tag>
          <a-tag v-if="row.ordinal >= 0" :color="'default'">块 {{ row.ordinal }}</a-tag>
        </div>
        <div v-if="row.section_path" class="cites__path">{{ row.section_path }}</div>
        <div v-else-if="row.heading" class="cites__path">{{ row.heading }}</div>
        <div class="cites__meta">
          {{ pageText(row) }} · 文档 {{ row.document_id }} · 版本 {{ row.version_id }}
        </div>
      </div>
    </li>
  </ol>
  <a-typography-text v-else type="secondary">本次回答没有带回引用</a-typography-text>
</template>

<style scoped>
.cites {
  list-style: none;
  margin: 0;
  padding: 0;
}

.cites__item {
  display: flex;
  gap: 8px;
  padding: 6px 0;
  border-bottom: 1px dashed #ededed;
}

.cites__item:last-child {
  border-bottom: none;
}

.cites__no {
  font-variant-numeric: tabular-nums;
  color: #2a5b98;
  min-width: 30px;
}

.cites__title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 500;
}

.cites__path {
  color: rgba(0, 0, 0, 0.55);
  font-size: 12px;
  margin-top: 2px;
}

.cites__meta {
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
  margin-top: 2px;
}
</style>
