<!--
  文档面。消费 `GET /v1/documents`、`POST /v1/documents`（上传对话框），
  并为知识库过滤复用 `GET /v1/knowledge-bases`（契约见 `docs/api.md` 同名小节）。

  页面上那行「这一张表没有状态列」不是偷懒的说明，是**契约事实**：
  列表端点根本不 SELECT `source` / `status` / `acl_level` 三枚枚举列（与详情「窄读 + 自判、
  读不懂 409」刻意相反，且相反是判定——详情一行可以 409，一整页里一行脏值让整页失败不可接受，
  逐行丢掉又违反「留痕不许静默」）。所以：
  - 这里不摆状态列，也**绝不逐行拉详情补**（列表侧没有 N+1 闸，一次建库能打出几百发详情请求）；
  - 同一篇文档在列表里出现而点开详情拿 409，是契约认下的形状，界面要提前说清而不是让人重 discover。

  过滤下拉复用 `useKbList()`，不再新造第三枚 picker：两枚升序游标实现漂移过一次之后，
  「哪个是权威的」就没有答案了。代价是这枚窗口只读第一页（`KB_PAGE_SIZE` 个库），
  所以下面必须如实标「还有更多没列出来」并给一读——把截断画成完整是本仓最恨的形状。
  同一枚窗口还兼任「所属知识库」那一列的真值源：那一格原来渲染的是裸编号，而编号对人没有
  可读性，换算的三条形状口径（认不出不许画空白、读失败与少一行是两个串、非 `active` 带后缀）
  住在 `features/kb/kbName.ts`，与问答历史那一列逐字同一套。
  **列与下拉同源，所以两者一起被截断**：名单没读满时，这一列里靠后的库会显示成
  「库 7（不在已读出的名单里）」，而下拉里压根没有它——那是同一个边界的两个面，不是两件事。
-->
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import PageHeader from '../../layout/PageHeader.vue';
import UploadDialog from './UploadDialog.vue';
import { useDocList } from './useDocList';
import { useKbList } from '../kb/useKbList';
import { kbNameOf, kbRowLabel } from '../kb/kbName';
import type { UploadReceipt } from '../../api/documents';
import { formatDateTime } from '../../api/time';
import { parseRouteId } from '../../shared/format';
import { nullableSelectValue } from '../../shared/fieldValue';

const route = useRoute();
const router = useRouter();

const { rows, count, loading, loaded, error, hasMore, reload, loadMore } = useDocList();
const kb = useKbList();

const columns = [
  { title: '编号', dataIndex: 'document_id', key: 'document_id', width: 96 },
  { title: '标题', dataIndex: 'title', key: 'title' },
  { title: '所属知识库', dataIndex: 'kb_id', key: 'kb_id', width: 190 },
  { title: '创建', dataIndex: 'created_at', key: 'created_at', width: 170 },
  { title: '主档最后写入', dataIndex: 'updated_at', key: 'updated_at', width: 170 },
];

const uploadOpen = ref(false);

/** 地址栏是唯一过滤真值源：`?kb_id=` 让「从知识库面跳过来」与「刷新保持过滤」都成立。 */
const kbIdFromQuery = computed(() => parseRouteId(route.query.kb_id));

/**
 * 当前生效的过滤。
 *
 * 它与 `useDocList` 内部那一格「本窗口是用哪个 kb_id 读出来的」不是一回事：这里是「界面选着的」，
 * 那里是「数据是哪来的」。翻页时编排用自己那一格，所以不会出现
 * 「选着库 A、读着库 B」——那一格正是把过滤条件当散参数传来传去时最容易丢的。
 */
const filterKbValue = ref<number | null>(kbIdFromQuery.value);

/** 上一发上传的回执，只用来在过滤栏下面说一句「刚发生了什么」。 */
const lastReceipt = ref<UploadReceipt | null>(null);

/**
 * 换算住在共享件里，**副作用留在 `@change`**：这里换的不只是表示，还有一次「改地址栏 + 重读」。
 * 把它塞进 v-model 的 setter 会让一个渲染期取值动作悄悄发起请求。
 */
const kbSelectValue = nullableSelectValue(filterKbValue);

function onFilterChanged(): void {
  void applyFilter(filterKbValue.value);
}

const kbOptions = computed(() =>
  kb.rows.value.map((row) => ({
    value: row.knowledge_base_id,
    label: kbRowLabel(row),
  })),
);

/**
 * 换算的输入做成一枚 computed，而不是每次渲染新拼一个对象字面量：表格逐行调 `kbNameOf`，
 * 拼字面量会让每行每渲染都造一个新对象（与不可变无关，是纯浪费），而来源本来就是三枚 ref。
 */
const kbSource = computed(() => ({
  rows: kb.rows.value,
  loaded: kb.loaded.value,
  pending: kb.loading.value,
}));

async function applyFilter(kbId: number | null): Promise<void> {
  filterKbValue.value = kbId;
  const query: Record<string, string> = {};
  if (kbId !== null) {
    query.kb_id = String(kbId);
  }
  await router.replace({ path: '/documents', query });
  await reload(kbId);
}

/** 上传成功后整窗重读：排序键是自增 id 降序，新建那一行必然落在最前。 */
async function onUploaded(receipt: UploadReceipt): Promise<void> {
  lastReceipt.value = receipt;
  await reload(filterKbValue.value);
}

onMounted(() => {
  filterKbValue.value = kbIdFromQuery.value;
  void Promise.all([reload(filterKbValue.value), kb.reload()]);
});

/**
 * 地址栏是过滤条件的真值源：后退键与「从知识库面点进来」都会改 query，这里跟着重读。
 *
 * 前置判断必须是「query 与当前生效值不同」而不是「query 变了」：`applyFilter` 自己会
 * `router.replace`，那一发也会触发本 watch，只判变化就变成**同一过滤条件连打两遍读端**——
 * 症状是列表闪一下且请求翻倍，没有任何一处会报错。
 */
watch(kbIdFromQuery, (value) => {
  if (value === filterKbValue.value) {
    return;
  }
  filterKbValue.value = value;
  void reload(value);
});

/**
 * 「刷新」刷的是这一页的两个来源，不只是文档。
 *
 * 只重问文档那一发时，名单读失败后这一页**没有任何入口**能把它救回来：那一列会一直停在
 * 「库 N（名单没读出来）」而下拉一直是空的，除非刷新整页。两个来源在同一次点击里并发重问。
 */
async function refresh(): Promise<void> {
  await Promise.all([reload(filterKbValue.value), kb.reload()]);
}

function openDetail(documentId: number): void {
  void router.push(`/documents/${documentId}`);
}
</script>

<template>
  <div class="doc-page">
    <PageHeader
      title="文档"
      hint="按 id 降序读（新上传的在最前）。列表行只有五列，没有状态——状态只在详情页读，这里不逐行补。"
    >
      <template #actions>
        <a-button size="small" :loading="loading || kb.loading.value" @click="refresh()">刷新</a-button>
        <a-button type="primary" size="small" @click="uploadOpen = true">上传文档</a-button>
      </template>
    </PageHeader>

    <div class="doc-page__filters">
      <span class="doc-page__filter-label">知识库</span>
      <a-select
        v-model:value="kbSelectValue"
        :options="kbOptions"
        placeholder="全部知识库（不按库过滤）"
        allow-clear
        :disabled="loading"
        @change="onFilterChanged"
        class="doc-page__filter-select"
      />
      <!--
        `kb` 是 composable 返回的**普通对象**，Vue 只给顶层绑定脱壳，所以这里每一格都要写 `.value`。
        漏掉不会红也不会崩——`v-if="kb.hasMore"` 拿到的是 Ref 对象，恒真，
        于是这句「还有更多没列出来」从此常驻（本批修掉的就是这一发）。`vue-tsc` 同样抓不到：
        对象类型上 `hasMore` 是合法的，模板里的真值判断它不管。
      -->
      <span v-if="!kb.loaded.value && !kb.loading.value" class="doc-page__filter-note">
        知识库名单没读出来，所以下拉是空的；「所属知识库」那一列也只能显示「库 N（名单没读出来）」。
        <a-button type="link" size="small" :loading="kb.loading.value" @click="kb.reload()">
          再读一次名单
        </a-button>
      </span>
      <span v-else-if="kb.hasMore.value" class="doc-page__filter-note">
        下拉只列已读出的 {{ kb.count.value }} 个库，还有更多没列出来。
        <a-button type="link" size="small" :loading="kb.loading.value" @click="kb.loadMore()">
          再多读一页
        </a-button>
      </span>
    </div>

    <!-- 上一发上传的读数。去重命中支没有坐标可报，所以那一支只说「零写入」。 -->
    <p v-if="lastReceipt !== null" class="doc-page__receipt">
      <template v-if="lastReceipt.deduped">
        刚上传的那份字节此前已受理过（去重命中），本次零写入，所以表里不会多出一行。
      </template>
      <template v-else>
        刚受理的文档编号 {{ lastReceipt.document_id }}，作业 {{ lastReceipt.job_id ?? '（未排）' }}。
        点标题进详情页可以看到导入走到哪一步。
      </template>
    </p>

    <a-alert
      v-if="error !== null"
      type="error"
      show-icon
      class="doc-page__notice"
      message="这一页没读出来"
      :description="`${error.message}（${error.code}　${error.requestId ?? '无排障码'}）。空表与读失败是两件事。`"
    />

    <a-alert
      v-if="loaded && rows.length > 0"
      type="info"
      show-icon
      class="doc-page__notice"
      message="这张表没有状态列"
      description="列表端点根本不读 source / status / acl_level 三枚枚举列（这是判定，不是漏做）。所以这里看得到这篇文档而点进详情可能拿 409——那是库里那一行的枚举值落在成员外，与列表无关。"
    />

    <a-table
      :data-source="rows"
      :columns="columns"
      :loading="loading"
      :pagination="false"
      row-key="document_id"
      size="middle"
    >
      <template #bodyCell="{ column, record }">
        <!--
          入口做成标题里的链接，而不是整行可点（`custom-row`）：整行可点在 a-table 上要把
          onClick 挂到 tr，键盘用户拿不到焦点，且「选中一行复制标题」会变成误跳。
        -->
        <template v-if="column.key === 'title'">
          <a @click.prevent="openDetail(record.document_id)">{{ record.title }}</a>
        </template>
        <template v-else-if="column.key === 'kb_id'">
          <!--
            列表行交的是 `kb_id`（裸外键），名字不在这一族的契约上，只能由本页第二读换算。
            `kbNameOf` 恒回非空：认得出的翻成名字，认不出的翻成「库 N（为什么认不出）」，
            所以这里不需要再叠一层「读不到时显示什么」的分支。
          -->
          <a-typography-text type="secondary">{{ kbNameOf(record.kb_id, kbSource) }}</a-typography-text>
        </template>
        <template v-else-if="column.key === 'created_at'">
          {{ formatDateTime(record.created_at) }}
        </template>
        <template v-else-if="column.key === 'updated_at'">
          {{ formatDateTime(record.updated_at) }}
        </template>
      </template>

      <template #emptyText>
        <div class="doc-page__empty">
          <template v-if="loaded">
            {{
              filterKbValue === null
                ? '这个租户还没有文档。'
                : '这个知识库下还没有文档（或它属于别的租户——服务端对两档回同一句话）。'
            }}
          </template>
          <template v-else>还没读到数据。上面的错误栏说明了原因。</template>
        </div>
      </template>
    </a-table>

    <div class="doc-page__pager">
      <span class="doc-page__pager-text">
        已读出 {{ count }} 条<template v-if="hasMore">，更早的还在后面</template>
        <template v-else-if="loaded">，已经读到这批的最后</template>。
      </span>
      <a-button
        v-if="hasMore"
        size="small"
        :loading="loading"
        :disabled="error !== null"
        @click="loadMore()"
      >
        读更早的一页
      </a-button>
    </div>

    <UploadDialog
      v-model:open="uploadOpen"
      :kb-options="kb.rows.value"
      :preset-kb-id="filterKbValue"
      @uploaded="onUploaded"
    />
  </div>
</template>

<style scoped>
.doc-page {
  max-width: 1080px;
}

.doc-page__filters {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}

.doc-page__filter-label {
  color: rgba(0, 0, 0, 0.55);
  font-size: 13px;
}

.doc-page__filter-select {
  min-width: 260px;
}

.doc-page__filter-note {
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
}

.doc-page__receipt {
  color: rgba(0, 0, 0, 0.65);
  font-size: 13px;
  margin: 0 0 12px;
}

.doc-page__notice {
  margin-bottom: 12px;
}

.doc-page__empty {
  color: rgba(0, 0, 0, 0.45);
  font-size: 13px;
  padding: 24px 0;
  text-align: center;
}

.doc-page__pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 12px;
}

.doc-page__pager-text {
  color: rgba(0, 0, 0, 0.55);
  font-size: 13px;
}
</style>
