<!--
  根组件。只做两件事：把主题 token 交给组件库、把路由出口摆出来。

  在这里配 ConfigProvider 而不是在每个页面里各配一次：`shared/theme.ts` 是全仓唯一的
  外观真值源，多一处 ConfigProvider 就多一处能悄悄改掉主色的地方。
  zh_CN 语言包同样只在这一处注入——antd-vue 的分页与表格空态文案跟着它走。
-->
<script setup lang="ts">
import zhCN from 'ant-design-vue/es/locale/zh_CN';
import { RouterView } from 'vue-router';
import { theme } from './shared/theme';
</script>

<template>
  <a-config-provider :locale="zhCN" :theme="theme">
    <RouterView />
  </a-config-provider>
</template>
