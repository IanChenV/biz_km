<!--
 历史会话列表。消费 `GET /v1/qa-sessions`（契约见 `docs/api.md` 同名小节，
  模块口径在 `rules/http-entry.md`「问答历史读端一族」），编排是 `useQaHistory`。

  四件页面必须自己说破的事：

  1. **这里只有自己的会话**。后端交付的是行级 `tenant_id + owner_id` 谓词，查询串里没有
     `owner_id` 可以拼，`super_admin` 拿到的响应与 `member` 逐字相同——那是裁定不是漏做，
     所以这句话写在表头，而不是等人去猜「为什么看不见同事的对话」。
  2. **没有总数，也没有每场的条数**。`meta` 不交 `total`（全仓零发射点），行里没有
     `message_count`（计数是聚合，后端刻意不做）。所以这里只写「已读出 N 场」，
     条数要点进详情才知道。
  3. **排序键是 `session_id` 降序**，不是 `last_message_at`。所以「最新写过的那场」不一定在
     第一行——新建一场就会占住最前，哪怕它只有一问。这一格与 `records.py` 里那句
     「按最后一条消息排」的原描述相反，现量口径在 `rules/http-entry.md`，
     库侧锚是 `tests/test_api_qa_sessions_mysql.py::test_the_session_list_orders_by_id_not_by_last_message_at`。
  4. **`channel` 今天恒 `web`、`is_closed` 今天恒 `false`**（零写者）。列仍然留着，
     但脏值要能看见：真 MySQL 在非严格模式下把成员外的值静默折成空串（规矩 11，
     2026-12-18 在本表现量 `("", 0)`），所以认不出的值原样显示，不折进 `web`。
     「恒 `web`」的理由有**两半**：写端零生产者，而且库自己也不拦——省略一枚 NOT NULL 的 ENUM 列
     会静默落成成员表第一个（`test_an_omitted_not_null_enum_column_lands_on_its_first_member`）。
     所以那一格读作「库里写着 web」，读不出「有人选了 web」。
-->
<script setup lang="ts">
import { onMounted } from 'vue';
import { useRouter } from 'vue-router';
import PageHeader from '../../layout/PageHeader.vue';
import { useQaHistory } from './useQaHistory';
import { formatDateTime } from '../../api/time';
import type { QaSessionRow } from '../../api/qaSessions';
import { channelLabel } from '../../shared/labels';
import { orDash } from '../../shared/format';

const router = useRouter();
const { rows, count, loading, loaded, error, hasMore, reload, loadMore } = useQaHistory();

const columns = [
  { title: '编号', dataIndex: 'session_id', key: 'session_id', width: 90 },
  { title: '标题', dataIndex: 'title', key: 'title' },
  { title: '渠道', dataIndex: 'channel', key: 'channel', width: 130 },
  { title: '选用的知识库', dataIndex: 'kb_ids', key: 'kb_ids', width: 160 },
  { title: '最后写入', dataIndex: 'last_message_at', key: 'last_message_at', width: 180 },
  { title: '创建', dataIndex: 'created_at', key: 'created_at', width: 180 },
  { title: '操作', key: 'actions', width: 96 },
];

function gotoSession(row: QaSessionRow): void {
  void router.push({ name: 'qa-session', params: { sessionId: String(row.session_id) } });
}

/**
 * `kb_ids` 三档分开渲染。
 *
 * `null` 是「JSON 列读不出 list」，`[]` 是「这一场确实没选库」——两件事不许互相顶替，
 * 画成同一个破折号就把一次数据损坏说成一次正常选择（与 `docs/api.md` 那一格同一口径）。
 */
function kbIdsText(row: QaSessionRow): string {
  if (row.kb_ids === null) {
    return '读不出';
  }
  if (row.kb_ids.length === 0) {
    return '未选库';
  }
  return row.kb_ids.join('、');
}

onMounted(() => void reload());
</script>

<template>
  <div class="qa-history">
    <PageHeader
      title="历史会话"
      hint="只列你自己名下的会话，按编号降序（新会话在最前，不是「最后写过的那场」在最前）。"
    >
      <template #actions>
        <a-button size="small" :loading="loading" @click="reload()">刷新</a-button>
      </template>
    </PageHeader>

    <a-alert
      v-if="error !== null"
      type="error"
      show-icon
      class="qa-history__notice"
      message="这一页没读出来"
      :description="`${error.message}（${error.code}　${error.requestId ?? '无排障码'}）。空表与读失败是两件事：读失败时下面这张表不代表你的历史。`"
    />

    <p v-if="loaded && rows.length > 0" class="qa-history__count">
      已读出 {{ count }} 场{{ hasMore ? '，后面还有' : '，这就是全部' }}。
      这一族不给总数，也不给每场的消息条数。
    </p>

    <a-table
      :data-source="rows"
      :columns="columns"
      :loading="loading"
      :pagination="false"
      row-key="session_id"
      size="middle"
    >
      <template #emptyText>
        <!-- 「没有历史」与「没读出来」分开：后者由上面那条 alert 承担，这里只在读成功时说话。 -->
        <div class="qa-history__empty">
          {{ loaded ? '还没有过问答会话。' : '尚未成功读出任何会话。' }}
        </div>
      </template>

      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'title'">
          <a @click.prevent="gotoSession(record as QaSessionRow)">
            {{ orDash(record.title) }}
          </a>
          <a-tag v-if="record.is_closed" color="default" class="qa-history__tag">已关闭</a-tag>
        </template>

        <template v-else-if="column.key === 'channel'">
          <!-- 认不出就原样显示：折进「网页」会把一次脏值读成一次正常来源。 -->
          <a-tag>{{ channelLabel(record.channel) }}</a-tag>
        </template>

        <template v-else-if="column.key === 'kb_ids'">
          <a-typography-text :type="record.kb_ids === null ? 'danger' : 'secondary'">
            {{ kbIdsText(record as QaSessionRow) }}
          </a-typography-text>
        </template>

        <template v-else-if="column.key === 'last_message_at'">
          {{ formatDateTime(record.last_message_at, '没有时间') }}
        </template>

        <template v-else-if="column.key === 'created_at'">
          {{ formatDateTime(record.created_at) }}
        </template>

        <template v-else-if="column.key === 'actions'">
          <a-button type="link" size="small" @click="gotoSession(record as QaSessionRow)">
            看对话
          </a-button>
        </template>
      </template>
    </a-table>

    <div v-if="hasMore" class="qa-history__more">
      <a-button size="small" :loading="loading" @click="loadMore()">再往前读一页</a-button>
    </div>
  </div>
</template>

<style scoped>
.qa-history__notice {
  margin-bottom: 12px;
}

.qa-history__count {
  margin: 0 0 10px;
  color: rgba(0, 0, 0, 0.55);
  font-size: 13px;
}

.qa-history__empty {
  padding: 24px 0;
  color: rgba(0, 0, 0, 0.45);
  text-align: center;
}

.qa-history__tag {
  margin-left: 8px;
}

.qa-history__more {
  margin-top: 12px;
}
</style>
