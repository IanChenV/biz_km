<!--
  授权页的外壳：路由 `/documents/:documentId/acl`。只负责三件事——
  把地址栏的坐标交给 `AclPanel`、给出这篇文档是「哪一篇」的上下文、把角色不够那一档说明白。

  标题这一格是**另一发请求**（`GET /v1/documents/{document_id}`），不是授权端点给的：
  三枚授权端点里没有任何一处返回标题。读不到就退回「文档 N」并说明原因，
  绝不因为标题读不到就不让操作——那两件事的失败原因可以完全无关
  （详情的 409 来自 `source` / `acl_level` / `version.status`，授权的 409 来自 `principal_type`）。
-->
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import AclPanel from './AclPanel.vue';
import PageHeader from '../../layout/PageHeader.vue';
import { getDocument } from '../../api/documents';
import { parseRouteId } from '../../shared/format';
import { canManage } from '../../shared/guards';
import { sessionState } from '../../shared/session';

const route = useRoute();

const documentId = computed(() => parseRouteId(route.params.documentId));
const title = ref<string | null>(null);
const titleNote = ref('');

const isAdmin = computed(() => canManage(sessionState.whoami?.role));

const listRoute = computed(() =>
  documentId === null
    ? { path: '/documents' }
    : { path: `/documents/${documentId.value}` },
);

async function readTitle(): Promise<void> {
  const id = documentId.value;
  if (id === null) {
    return;
  }
  title.value = null;
  titleNote.value = '';
  try {
    const detail = await getDocument(id);
    title.value = detail.title;
  } catch (cause) {
    const message = cause instanceof Error ? cause.message : String(cause);
    titleNote.value = `标题没读出来（${message}），所以上面按编号称呼这一篇。授权操作不受这一发影响。`;
  }
}

onMounted(() => {
  void readTitle();
});

watch(documentId, () => {
  void readTitle();
});
</script>

<template>
  <div class="acl-page">
    <PageHeader
      :title="title === null ? (documentId === null ? '文档授权' : `文档 ${documentId} 的授权`) : `${title} · 授权`"
      hint="加/撤的是显式授权行（acl_grant）。可见性档位那一半今天恒 department，改档位的写端属后续轮。"
    >
      <template #actions>
        <router-link :to="listRoute">
          <a-button size="small">回详情</a-button>
        </router-link>
        <router-link to="/documents">
          <a-button size="small">文档列表</a-button>
        </router-link>
      </template>
    </PageHeader>

    <p v-if="titleNote" class="acl-page__note">{{ titleNote }}</p>

    <a-alert
      v-if="!isAdmin"
      type="warning"
      show-icon
      class="acl-page__notice"
      message="这个入口对当前身份不该出现"
      description="外壳按角色隐藏管理入口，但那是体验不是安全：真正拦你的是服务端那句 403「该用户无权修改文档授权」。这一页仍然把面板画出来，是为了让被挡住的人看清自己是被哪一档挡的，而不是对着一个空白页猜。"
    />

    <AclPanel :document-id="documentId" />
  </div>
</template>

<style scoped>
.acl-page {
  max-width: 960px;
}

.acl-page__note {
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
  margin: 0 0 12px;
}

.acl-page__notice {
  margin-bottom: 12px;
}
</style>
