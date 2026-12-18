<!--
  知识库面。消费的端点：`GET /v1/knowledge-bases`、`GET /v1/knowledge-bases/{kb_id}`、
  `POST /v1/knowledge-bases`、`PUT /v1/knowledge-bases/{kb_id}`
  （契约见 `docs/api.md`「知识库」一族小节；读取编排在 `useKbList`，写表单在 `KbForm`）。

  四条界面上的不对称，都写在页面上而不只写在注释里：

  1. **没有总数**。后端不做第二遍聚合（口径见 `docs/api.md` 列表小节），所以状态行只说
     「已读出 N 条」，绝不说「共 N 条」——写总数是撒一个数据源不支持的谎。
  2. **归档行留在列表里**。`PUT` 是唯一能把 `archived` 改回来的通路，列表看不见归档库
     就等于把归档做成单向门（只能靠 SQL 打开）。
  3. **详情才有 `document_count`**。列表行五格里没有它，所以文档数不出现在列表列上——
     那会是从没有的数据里造一个读数，而不是「顺手补一列」。
  4. **写入口的禁用是 UX 不是裁决**。`role` 的放行集真值源在服务端，非管理员点得动也会 403，
     所以那一行的文案明说服务端才是判据（规矩 11 的同族：真 MySQL 把脏 `role` 折成空串，
     `canManage` 判「∉ 放行集」而不是判 null）。
-->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import PageHeader from '../../layout/PageHeader.vue';
import KbForm from './KbForm.vue';
import { useKbList } from './useKbList';
import {
  getKnowledgeBase,
  type KbDetail,
  type KbRow,
  type KbWriteResult,
} from '../../api/knowledgeBases';
import { isApiError } from '../../api/envelope';
import { sessionState } from '../../shared/session';
import { canManage } from '../../shared/guards';
import { kbStatusLabel } from '../../shared/labels';

/** 与 `KbForm` 的归档告警逐字同源的那一句。两处都写而不是抽常量：它是给用户看的判定原句。 */
const ARCHIVED_HINT = '归档只挡新上传，不收回已入库文档的可见性。';

/** 列定义。`dataIndex` 只挑列表真交的那几格，文档数刻意不在里面（见文件头第 3 条）。 */
const columns = [
  { title: '名称', dataIndex: 'name', key: 'name' },
  { title: '标识', dataIndex: 'slug', key: 'slug' },
  { title: '状态', dataIndex: 'status', key: 'status' },
  { title: '操作', key: 'actions' },
];

const router = useRouter();

// 解构而不是留一个 list 对象：模板只对**顶层** ref 自动取值。
const { rows, count, loading, loaded, error, hasMore, reload, loadMore, replaceRow } = useKbList();

const isAdmin = computed(() => canManage(sessionState.whoami?.role));

const formOpen = ref(false);
const editing = ref<KbRow | null>(null);

const detailOpen = ref(false);
const detail = ref<KbDetail | null>(null);
const detailLoading = ref(false);
const detailError = ref<string | null>(null);

onMounted(() => {
  void reload();
});

function openCreate(): void {
  editing.value = null;
  formOpen.value = true;
}

function openEdit(row: KbRow): void {
  editing.value = row;
  formOpen.value = true;
}

/**
 * 写成功之后按 `result` 分两种处置，不能一律重读也不能一律就地改：
 * - `created`：新行的 id 比本次游标**大**，就地 push 会让它同时出现在下一发的第一格里
 *   （升序游标 ⇒ 重复行且不报错），所以重读。代价是丢掉滚动位置，而建档本来就在表头。
 * - 其余三档：那一行已经在窗口里，就地替换保住滚动位置。
 */
function onSaved(result: KbWriteResult): void {
  if (result.result === 'created') {
    void reload();
    return;
  }
  replaceRow({
    knowledge_base_id: result.knowledge_base_id,
    name: result.name,
    slug: result.slug,
    status: result.status,
  });
}

/** 详情单独读：`description` / `document_count` 只在这一枚端点上交。 */
async function openDetail(row: KbRow): Promise<void> {
  detailOpen.value = true;
  detail.value = null;
  detailLoading.value = true;
  detailError.value = null;
  try {
    detail.value = await getKnowledgeBase(row.knowledge_base_id);
  } catch (cause) {
    detailError.value = isApiError(cause)
      ? `${cause.message}（${cause.code}）${cause.traceHint}`
      : cause instanceof Error
        ? cause.message
        : String(cause);
  } finally {
    detailLoading.value = false;
  }
}

/** 跳到文档面并把过滤带上。库归档也允许跳——归档库里已有的文档照样看得见。 */
function gotoDocuments(row: KbRow): void {
  void router.push({ path: '/documents', query: { kb_id: String(row.knowledge_base_id) } });
}

/** 读失败那一档的话术：码与排障码一起交，运维据此分辨「配错」与「数据坏」。 */
const failureHint = computed(() =>
  error.value === null ? '' : `${error.value.code}　${error.value.requestId ?? '无排障码'}`,
);
</script>

<template>
  <div class="kb-page">
    <PageHeader
      title="知识库"
      hint="列表按 id 升序读，归档的库也在列表里（归档只挡新上传，不收回已入库文档的可见性）。"
    >
      <template #actions>
        <a-button size="small" :loading="loading" @click="reload()">刷新</a-button>
        <a-button type="primary" size="small" :disabled="!isAdmin" @click="openCreate">
          新建知识库
        </a-button>
      </template>
    </PageHeader>

    <a-alert
      v-if="!isAdmin"
      type="warning"
      show-icon
      class="kb-page__notice"
      message="当前身份不在管理放行集内，写入口已禁用。"
      :description="`这是界面侧的提示，不是裁决：放行集的真值源在服务端，绕过界面直发请求同样会得到 403 permission_denied。${
        sessionState.whoami?.role ? ` 服务端回的 role 是「${sessionState.whoami.role}」。` : ''
      }`"
    />

    <a-alert
      v-if="error !== null"
      type="error"
      show-icon
      class="kb-page__notice"
      message="这一页没读出来"
      :description="`${error.message}（${failureHint}）。空表与读失败是两件事：读失败时下面这张表不代表这个租户的库清单。`"
    />

    <a-table
      :data-source="rows"
      :columns="columns"
      :loading="loading"
      :pagination="false"
      row-key="knowledge_base_id"
      size="middle"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'name'">
          <a @click.prevent="gotoDocuments(record as KbRow)">{{ record.name }}</a>
        </template>

        <template v-else-if="column.key === 'slug'">
          <a-typography-text code>{{ record.slug }}</a-typography-text>
        </template>

        <template v-else-if="column.key === 'status'">
          <a-tooltip v-if="record.status === 'archived'" :title="ARCHIVED_HINT">
            <a-tag color="orange">{{ kbStatusLabel(record.status) }}</a-tag>
          </a-tooltip>
          <!--
            认不出的状态值原样显示（`kbStatusLabel` 兜底回原值），不折成「未归档」：
            真 MySQL 把枚举脏值静默折成空串，界面要是把空串画成绿色标签，
            一行坏数据就成了一个看着正常的库（规矩 11）。
          -->
          <a-tag v-else-if="record.status === 'active'" color="green">
            {{ kbStatusLabel(record.status) }}
          </a-tag>
          <a-tag v-else color="red">{{ kbStatusLabel(record.status) || '（空值）' }}</a-tag>
        </template>

        <template v-else-if="column.key === 'actions'">
          <div class="kb-page__row-actions">
            <a-button type="link" size="small" @click="openDetail(record as KbRow)">详情</a-button>
            <a-button
              type="link"
              size="small"
              :disabled="!isAdmin"
              @click="openEdit(record as KbRow)"
            >
              改写
            </a-button>
          </div>
        </template>
      </template>

      <template #emptyText>
        <div class="kb-page__empty">
          <template v-if="loaded">
            这个租户还没有知识库。<template v-if="isAdmin">可以新建一个。</template>
          </template>
          <template v-else>还没读到数据。上面的错误栏说明了原因。</template>
        </div>
      </template>
    </a-table>

    <div class="kb-page__pager">
      <span class="kb-page__pager-text">
        已读出 {{ count }} 条<template v-if="hasMore">，后面还有</template>
        <template v-else-if="loaded">，这一页是最后一批</template>。
      </span>
      <a-button
        v-if="hasMore"
        size="small"
        :loading="loading"
        :disabled="error !== null"
        @click="loadMore()"
      >
        再读一页
      </a-button>
    </div>

    <KbForm v-model:open="formOpen" :editing="editing" @saved="onSaved" />

    <a-modal
      :open="detailOpen"
      :footer="null"
      title="知识库详情"
      @update:open="(value: boolean) => (detailOpen = value)"
    >
      <a-alert
        v-if="detailError !== null"
        type="error"
        show-icon
        class="kb-page__notice"
        message="这一枚库没读出来"
        :description="detailError"
      />
      <div v-if="detailLoading" class="kb-page__empty">正在读…</div>
      <dl v-else-if="detail !== null" class="kb-page__detail">
        <dt>名称</dt>
        <dd>{{ detail.name }}</dd>
        <dt>标识</dt>
        <dd><a-typography-text code>{{ detail.slug }}</a-typography-text></dd>
        <dt>状态</dt>
        <dd>
          {{ kbStatusLabel(detail.status) }}
          <span v-if="detail.status === 'archived'" class="kb-page__hint">{{ ARCHIVED_HINT }}</span>
        </dd>
        <dt>描述</dt>
        <dd>{{ detail.description === null ? '（没有描述）' : detail.description }}</dd>
        <!--
          `profile_id` 今天没有任何通路给它赋值，恒 null。渲染成「未绑定」而不是 0 或空标签：
          0 会被读成一个真实存在的档位编号。
        -->
        <dt>检索档位</dt>
        <dd>{{ detail.profile_id === null ? '未绑定（服务端今天没有写这一格的通路）' : detail.profile_id }}</dd>
        <dt>文档数</dt>
        <dd>
          {{ detail.document_count }}
          <span class="kb-page__hint">这一格只有详情交，列表行里没有它。</span>
        </dd>
      </dl>
    </a-modal>
  </div>
</template>

<style scoped>
.kb-page {
  max-width: 960px;
}

.kb-page__notice {
  margin-bottom: 12px;
}

.kb-page__row-actions {
  display: flex;
  gap: 4px;
}

.kb-page__pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 12px;
}

.kb-page__pager-text {
  color: rgba(0, 0, 0, 0.55);
  font-size: 13px;
}

.kb-page__empty {
  color: rgba(0, 0, 0, 0.45);
  font-size: 13px;
  padding: 24px 0;
  text-align: center;
}

.kb-page__detail {
  display: grid;
  grid-template-columns: 96px 1fr;
  gap: 8px 12px;
  margin: 0;
}

.kb-page__detail dt {
  color: rgba(0, 0, 0, 0.55);
}

.kb-page__detail dd {
  margin: 0;
  word-break: break-all;
}

.kb-page__hint {
  display: block;
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
  line-height: 1.6;
}
</style>
