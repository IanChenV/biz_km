<!--
  兜底页：路由表里没登记的那一切深链。

  **它为什么必须存在**——静态挂载侧的 SPA fallback 对任何未知深链都回 200 的一屏 shell
  （`src/kb/api/static.py`「404 三分」，口径见 `.claude/rules/http-entry.md`「静态挂载与 SPA
  fallback」一节），所以地址栏敲 `/kb` 时后端是绿的、页面是起来的，而 `RouterView` 匹配不到
  任何记录 —— 症状是**内容区一片空白，一句报错都没有**。那恰好是本轮最容易被人撞到的一格
  （管理端三面在裁定射程里、还没写完），也是最难归因的一格（看着像界面写坏了）。

  它不是「404 页面」：API 面的未命中仍走统一信封，那一族不由这一发负责。
  消费的端点：无。
-->
<script setup lang="ts">
import { computed } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { DEFAULT_PATH } from '../router';
import PageHeader from './PageHeader.vue';

const route = useRoute();
const router = useRouter();

const attempted = computed(() => route.fullPath);

/** 显式函数而不是模板里 inline 调 `router.replace`：后者返回的 Promise 在模板里没有落点。 */
function backToChat(): void {
  void router.replace(DEFAULT_PATH);
}
</script>

<template>
  <div class="placeholder">
    <PageHeader
      title="这一格本轮还没交付"
      hint="界面已起、后端已连上，缺的是这一段功能本身。管理端三面（知识库 / 文档 / 授权）在 P8 第一轮的射程内，尚未逐一落地。"
    />
    <a-alert type="info" show-icon :message="`你想到达的地址：${attempted}`">
      <template #description>
        侧栏里带「（本轮未开放）」的入口就是这些地址；它们已禁用，不会把人送进空白页。
      </template>
    </a-alert>
    <div class="placeholder__actions">
      <a-button type="primary" @click="backToChat">回到问答</a-button>
    </div>
  </div>
</template>

<style scoped>
.placeholder__actions {
  margin-top: 16px;
}
</style>
