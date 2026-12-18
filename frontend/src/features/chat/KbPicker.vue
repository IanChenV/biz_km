<!--
  选库下拉。消费的端点：`GET /v1/knowledge-bases`（`docs/api.md`「知识库」）。

  两条会写歪的事实：
  1. **归档库也在列表里**（后端列表行的 `status` 在场就是为此）。所以这里不是「只列可问的库」，
     而是「列全部库并标出归档」——归档只挡新上传，不收回已入库文档的可见性，
     所以归档库照样能问出内容。把它从下拉里剔掉就是替服务端做了一个它没做的限制。
  2. **游标是升序 `after_id`**，且没有「一次读全」的端点。所以要**显式决定读几页**并如实报告
     截断：静默只读第一页会让用户以为某个库不存在。
-->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { listKnowledgeBases, type KbRow } from '../../api/knowledgeBases';
import { kbStatusLabel } from '../../shared/labels';
import { ApiError } from '../../api/envelope';

/** 每页大小。后端有上界，这里取一个下拉够用又不刺眼的值。 */
const PAGE_SIZE = 100;
/** 最多读几页。乘积就是下拉里最多能出现的库数，界面上要如实报告它。 */
const MAX_PAGES = 5;

const model = defineModel<number[]>({ default: () => [] });

const rows = ref<KbRow[]>([]);
const loading = ref(false);
const truncated = ref(false);
const errorMessage = ref<string | null>(null);
const errorCode = ref<string | null>(null);
/** 下一次从哪儿接着读。null 表示从头。「继续读」必须从这里续，否则按钮是在重放第一页。 */
const cursor = ref<number | null>(null);

const options = computed(() =>
  rows.value.map((row) => ({
    value: row.knowledge_base_id,
    label: row.status === 'active' ? row.name : `${row.name}（${kbStatusLabel(row.status)}）`,
  })),
);

/**
 * 读一页接一页，最多 `MAX_PAGES` 页。
 *
 * `fresh` 为真时清空重来（重开下拉、换租户），否则从 `cursor` 往后接——接上去后仍然把
 * 截断如实报出来，因为「读完」这件事在本端点上不可保证。
 */
async function loadMore(fresh: boolean): Promise<void> {
  if (loading.value) {
    return;
  }
  loading.value = true;
  errorMessage.value = null;
  const collected: KbRow[] = fresh ? [] : [...rows.value];
  let afterId = fresh ? null : cursor.value;
  try {
    for (let page = 0; page < MAX_PAGES; page += 1) {
      const result = await listKnowledgeBases({ pageSize: PAGE_SIZE, afterId });
      collected.push(...result.rows);
      if (!result.hasMore || result.nextAfterId === null) {
        rows.value = collected;
        cursor.value = null;
        truncated.value = false;
        return;
      }
      afterId = result.nextAfterId;
    }
    rows.value = collected;
    cursor.value = afterId;
    truncated.value = true;
  } catch (error) {
    if (error instanceof ApiError) {
      errorMessage.value = error.message;
      errorCode.value = error.code;
    } else {
      errorMessage.value = error instanceof Error ? error.message : String(error);
      errorCode.value = 'internal_error';
    }
    if (fresh) {
      rows.value = [];
    }
  } finally {
    loading.value = false;
  }
}

onMounted(() => {
  void loadMore(true);
});

defineExpose({ reload: () => loadMore(true) });
</script>

<template>
  <div class="picker">
    <a-select
      v-model:value="model"
      mode="multiple"
      :options="options"
      :loading="loading"
      allow-clear
      :max-tag-count="3"
      placeholder="不限定知识库（在你可见的全部内容里找）"
      class="picker__select"
    />
    <a-alert
      v-if="errorMessage"
      class="picker__alert"
      type="error"
      :message="`读不到知识库列表：${errorMessage}`"
      :description="`错误码 ${errorCode}。不选库也能问，但那时你看不出答案出自哪些库。`"
      show-icon
    />
    <div v-else-if="truncated" class="picker__hint">
      只列出了前 {{ rows.length }} 个知识库，后面的没读——没在列表里看到不等于不存在。
      <a-button size="small" type="link" @click="loadMore(false)">继续读</a-button>
    </div>
  </div>
</template>

<style scoped>
.picker {
  width: 100%;
}

.picker__select {
  width: 100%;
}

.picker__alert,
.picker__hint {
  margin-top: 8px;
}

.picker__hint {
  color: rgba(0, 0, 0, 0.55);
  font-size: 12px;
}
</style>
