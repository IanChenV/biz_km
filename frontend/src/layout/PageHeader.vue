<!--
  页面标题栏。放在 layout 而不是每个页面自己写一遍 div：
  六个页面的「标题 + 一句话说明 + 右侧动作」是同一个形状，散写会先漂间距再漂层级。
-->
<script setup lang="ts">
interface Props {
  title: string;
  /** 一句话说明。允许为空，空就不渲染那一行而不是留一个空段落。 */
  hint?: string;
}

defineProps<Props>();
</script>

<template>
  <header class="page-header">
    <div class="page-header__text">
      <h1 class="page-header__title">{{ title }}</h1>
      <p v-if="hint" class="page-header__hint">{{ hint }}</p>
    </div>
    <div class="page-header__actions">
      <slot name="actions" />
    </div>
  </header>
</template>

<style scoped>
.page-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
}

.page-header__title {
  margin: 0;
  font-size: 20px;
  font-weight: 600;
  line-height: 1.4;
}

.page-header__hint {
  margin: 4px 0 0;
  color: rgba(0, 0, 0, 0.55);
  font-size: 13px;
  line-height: 1.6;
}

.page-header__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
</style>
