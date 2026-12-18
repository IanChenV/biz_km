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
      title="这一格不在已交付的界面里"
      hint="界面已起、后端已连上，缺的是这一段功能本身。已交付的六面是登录 / 外壳 / 问答 / 知识库 / 文档（含详情）/ 授权；名册管理、问答会话审计、作业运维、注册入口都还没做。"
    />
    <a-alert type="info" show-icon :message="`你想到达的地址：${attempted}`">
      <template #description>
        这一页存在的原因是**服务端对任何深链都回 200 的一屏 shell**（静态挂载侧的 SPA fallback），
        所以地址敲错时后端是绿的、页面是起来的，只有路由表匹配不到记录。它不是「404 页面」：
        API 面的未命中仍走统一信封。地址里如果本该有一枚编号，检查它是不是被填成了
        <code>0</code> 或 <code>null</code>——那是本仓踩过的形状（去重命中的回执不交坐标）。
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
