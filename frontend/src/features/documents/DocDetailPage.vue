<!--
  文档详情。消费 `GET /v1/documents/{document_id}` 与 `GET /v1/jobs/{job_id}`
  （契约见 `docs/api.md` 同名小节），并在这里发起软删。

  三条页面上必须说破的不对称：

  1. **作业编号来自地址栏，不来自详情**。详情十四格里没有 `job_id`（`ingest_job` 从 HTTP 只有
     一枚读端，且不嵌进详情），所以这一页的轮询坐标只能由上传回执或跳转参数 `?job=` 带进来。
     直接把这条不对称写在轮询栏上，比让人以为「页面自己会找到作业」诚实。
  2. **进展三列同生同灭**。`status` / `version_no` / `current_version_id` 取自指针指向的那一版，
     而指针的唯一写者是激活环节——**激活之前恒三个 null**。那不是缺数据，是
     「还没有任何一版对外生效」的形状，所以这里渲染成一句话而不是三个破折号。
  3. **详情 409 的码名是 `conflict`，与上传/归档那族的 `state_conflict` 不是同一枚**。
     按 message 分支会随文案漂移，按码分支才立得住；这一发的 message 会点名是哪一列落在枚举成员外。
  4. **「所属知识库」写库名，但这一格来自第二次请求**。名字经 `GET /v1/knowledge-bases` 换算
     （`features/kb/kbName.ts`），与详情各读各的；所以「详情 200 而库名换不出来」是一个能真实出现的
     组合，那一格于是退回「库 N（名单没读出来）」，而「重读」把两读一起重问。
     格内那句提示只给处置动作（点重读），不再重复原因与编号——同一格挂两个真值源时，
     第二个往往是那个裸数字。
     模板里读 `kb` 的属性一律带 `.value`——`kb` 是 composable 返回的**普通对象**，
     Vue 只给顶层绑定脱壳，`v-if="kb.loaded"` 是一枚恒真的 ref 对象而不是布尔值
     （`DocListPage` 的「还有更多没列出来」正是这么常驻的，本批改掉了）。
-->
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import PageHeader from '../../layout/PageHeader.vue';
import JobStatusTag from '../jobs/JobStatusTag.vue';
import { JOB_POLL_INTERVAL_MS, useJobProgress } from '../jobs/useJobProgress';
import { useSoftDelete, SOFT_DELETE_SCOPE_NOTE } from './useSoftDelete';
import { useKbList } from '../kb/useKbList';
import { kbNameOf } from '../kb/kbName';
import { getDocument, type DocumentDetail } from '../../api/documents';
import { isApiError } from '../../api/envelope';
import { formatDateTime } from '../../api/time';
import { aclLevelLabel, documentSourceLabel } from '../../shared/labels';
import { formatBytes, orDash, parseRouteId } from '../../shared/format';
import { sessionState } from '../../shared/session';
import { canManage } from '../../shared/guards';

const route = useRoute();

/** 地址栏给的作业坐标。不是坐标就整块轮询不存在——这里没有「猜一个」那条路。 */
const jobId = computed(() => parseRouteId(route.query.job));

const detail = ref<DocumentDetail | null>(null);
const loading = ref(false);
const readError = ref<{ code: string; message: string; hint: string } | null>(null);

const poll = useJobProgress();
const removal = useSoftDelete();
/**
 * 「所属知识库」那一格要从编号翻成名字，所以这一页多一枚独立读数。
 *
 * 它与详情是**两次请求**：详情读成功而名单读失败，是这张表唯一「文档看得见、库名看不见」的形状，
 * 所以那一格不许画成空白（`features/kb/kbName.ts` 的口径），页面也要给出重问的入口。
 */
const kb = useKbList();

const kbName = computed(() =>
  detail.value === null
    ? ''
    : kbNameOf(detail.value.kb_id, {
        rows: kb.rows.value,
        loaded: kb.loaded.value,
        pending: kb.loading.value,
      }),
);

/** 地址栏给的文档坐标。失败时也要有值，所以它不是从响应里读出来的。 */
const documentId = computed(() => parseRouteId(route.params.documentId));

const isAdmin = computed(() => canManage(sessionState.whoami?.role));

function describe(cause: unknown): { code: string; message: string; hint: string } {
  if (!isApiError(cause)) {
    const message = cause instanceof Error ? cause.message : String(cause);
    return { code: 'internal_error', message, hint: '这一发没有拿到服务端裁决。' };
  }
  if (cause.code === 'conflict') {
    return {
      code: cause.code,
      message: cause.message,
      hint:
        '库里这一行的某个枚举列落在成员之外（message 会点名是哪一列）。这是「库里坏了」的形状，' +
        '不是权限问题也不是文档不存在——重读、重传都救不回来，要按规矩 11 去查那一列的写法。',
    };
  }
  if (cause.status === 404) {
    return {
      code: cause.code,
      message: cause.message,
      hint: '服务端对「不存在 / 属别的租户 / 已软删」回同一句话（不可枚举）。这三档在这里分不开，是判定。',
    };
  }
  if (cause.status === 403) {
    return {
      code: cause.code,
      message: cause.message,
      hint: '身份层的问题（用户不在租户里、已停权、或状态是脏值），与这篇文档本身无关。',
    };
  }
  if (cause.status === 422) {
    return {
      code: cause.code,
      message: cause.message,
      hint: '路径里的编号不是一个可用的正整数。',
    };
  }
  return {
    code: cause.code,
    message: cause.message,
    hint: cause.status >= 500 ? '服务端没做成这一发。' : '按服务端那句话处置。',
  };
}

async function read(): Promise<void> {
  const id = documentId.value;
  if (id === null) {
    return;
  }
  loading.value = true;
  readError.value = null;
  try {
    detail.value = await getDocument(id);
  } catch (cause) {
    detail.value = null;
    readError.value = describe(cause);
  } finally {
    loading.value = false;
  }
}

/** 「重读」重读的是这一页，不只是详情：名字那一读失败后要有一个恢复入口，否则那格会一直停在裸号。 */
async function refresh(): Promise<void> {
  await Promise.all([read(), kb.reload()]);
}

onMounted(() => {
  void refresh();
  // 上传回执带过来的那一发作业值得盯：终态前每两秒问一次，由 composable 自己收手。
  poll.start(jobId.value);
});

// 从别的文档跳过来时地址栏会变，但组件被复用：整页重读一遍，并换一枚作业去盯。
watch(
  () => route.params.documentId,
  () => {
    detail.value = null;
    removal.clear();
    void read();
    poll.start(jobId.value);
  },
);

async function confirmDelete(): Promise<void> {
  const id = documentId.value;
  if (id === null) {
    return;
  }
  const ok = await removal.run(id);
  if (ok) {
    // 删成的那一发不再轮询：作业行已被冻结成 rejected，继续问只是把读端打成噪声。
    poll.stop();
  }
}

/** 软删成功后详情会转 404（列表也读不到它），所以这里不自动跳走，等用户自己决定。 */
const removed = computed(() => removal.outcome.value !== null);

const gotoAcl = computed(() =>
  documentId.value === null ? null : `/documents/${documentId.value}/acl`,
);

const gotoKbDocuments = computed(() =>
  detail.value === null
    ? null
    : { path: '/documents', query: { kb_id: String(detail.value.kb_id) } },
);

/** 三列同生同灭那一格：全 null 时说的是「还没有生效版」，不是「数据缺失」。 */
const noActiveVersion = computed(
  () =>
    detail.value !== null &&
    detail.value.status === null &&
    detail.value.version_no === null &&
    detail.value.current_version_id === null,
);
</script>

<template>
  <div class="doc-detail">
    <PageHeader
      :title="detail === null ? '文档详情' : detail.title"
      hint="详情读的是主档 + 现役版坐标。索引侧的行、对象存储坐标、软删列都不在这份契约上。"
    >
      <template #actions>
        <a-button size="small" :loading="loading || kb.loading.value" @click="refresh()">重读</a-button>
        <router-link v-if="gotoAcl !== null" :to="gotoAcl">
          <a-button size="small">授权</a-button>
        </router-link>
        <router-link v-if="gotoKbDocuments !== null" :to="gotoKbDocuments">
          <a-button size="small">看这个库的文档</a-button>
        </router-link>
      </template>
    </PageHeader>

    <a-alert
      v-if="documentId === null"
      type="error"
      show-icon
      class="doc-detail__notice"
      message="这个地址不成立"
      description="路径里的文档编号不是正整数，所以我没有去问服务端——发一发 `/v1/documents/NaN` 只会把界面 bug 伪装成「这篇不存在」。"
    />

    <a-alert
      v-else-if="readError !== null"
      type="error"
      show-icon
      class="doc-detail__notice"
      :message="`读不到（${readError.code}）`"
      :description="`${readError.message}　${readError.hint}`"
    />

    <a-alert
      v-if="removal.error.value !== null"
      type="error"
      show-icon
      class="doc-detail__notice"
      :message="`删除没做成（${removal.error.value.code}）`"
      :description="`${removal.error.value.message}　${removal.error.value.hint}`"
    />
    <a-alert
      v-if="removal.outcome.value !== null"
      type="warning"
      show-icon
      class="doc-detail__notice"
      :message="removal.outcome.value.already_applied ? '这一篇此前就已软删' : '墓碑已落'"
      :description="`${removal.outcome.value.note} ${SOFT_DELETE_SCOPE_NOTE} 索引清理、恢复、物理删除属回收站那一轮，今天都没有通路。`"
    />

    <template v-if="detail !== null">
      <dl class="doc-detail__grid">
        <dt>文档编号</dt>
        <dd>{{ detail.document_id }}</dd>
        <dt>所属知识库</dt>
        <dd>
          {{ kbName }}
          <!--
            `kb` 是整枚 composable 对象，模板不会替嵌套的 ref 脱壳，所以这里必须写 `.value`。
            这句话只给**处置动作**，不再重复原因与编号：`kbName` 那一串自己就说「库 7（名单没读出来）」，
            这里再写一遍「编号 7｜名单没读出来」是在同一格里挂两个真值源，而第二个还是裸数字。
          -->
          <span v-if="!kb.loaded.value && !kb.loading.value" class="doc-detail__kb-note">
            点上方「重读」再问一次名字
          </span>
        </dd>
        <dt>标题</dt>
        <dd>{{ detail.title }}</dd>
        <dt>原件文件名</dt>
        <dd>{{ orDash(detail.file_name) }}</dd>
        <dt>探测到的 mime</dt>
        <dd>{{ orDash(detail.mime_type) }}</dd>
        <dt>字节数</dt>
        <dd>
          {{ formatBytes(detail.size_bytes) }}
          <span v-if="detail.size_bytes !== null" class="doc-detail__sub">（{{ detail.size_bytes }}）</span>
        </dd>
        <dt>文件指纹</dt>
        <dd><a-typography-text code>{{ orDash(detail.file_sha256) }}</a-typography-text></dd>
        <dt>来源</dt>
        <dd>
          {{ documentSourceLabel(detail.source) }}
          <span v-if="detail.source === 'manual'" class="doc-detail__sub">
            这一档今天零写者（手工创建文档的写端属后续轮）。
          </span>
        </dd>
        <dt>可见性档位</dt>
        <dd>
          {{ aclLevelLabel(detail.acl_level) }}
          <span class="doc-detail__sub">
            今天恒 department——改档位的写端属后续轮；要给人/部门加例外去授权页。
          </span>
        </dd>
        <dt>创建</dt>
        <dd>{{ formatDateTime(detail.created_at) }}</dd>
        <dt>主档最后写入</dt>
        <dd>{{ formatDateTime(detail.updated_at) }}</dd>
      </dl>

      <section class="doc-detail__section">
        <h3 class="doc-detail__heading">现役版进展</h3>
        <p v-if="noActiveVersion" class="doc-detail__empty-line">
          还没有任何一版对外生效（<code>status</code> / <code>version_no</code> /
          <code>current_version_id</code> 三列同生同灭，指针的唯一写者是激活环节）。
          这不是缺数据：刚上传、正在导入的文档就长成这样。要看到哪一步请带上作业编号轮询。
        </p>
        <dl v-else class="doc-detail__grid">
          <dt>版本状态</dt>
          <dd>
            <JobStatusTag :status="detail.status" table="version" />
          </dd>
          <dt>版本号</dt>
          <dd>{{ orDash(detail.version_no) }}</dd>
          <dt>版本坐标</dt>
          <dd>{{ orDash(detail.current_version_id) }}</dd>
        </dl>
      </section>

      <section class="doc-detail__section">
        <h3 class="doc-detail__heading">导入作业</h3>
        <p v-if="jobId === null" class="doc-detail__empty-line">
          这一页没有作业坐标。详情端点<strong>不返回</strong> <code>job_id</code>（
          <code>ingest_job</code> 从 HTTP 只有一枚读端，且不嵌进详情），所以要看进展得从上传回执
          或列表跳转带上 <code>?job=</code>。这条不对称是契约现状，不是本页漏做。
        </p>
        <template v-else>
          <dl class="doc-detail__grid">
            <dt>作业编号</dt>
            <dd>{{ jobId }}</dd>
            <dt>状态</dt>
            <dd>
              <JobStatusTag
                v-if="poll.job.value !== null"
                :status="poll.job.value.status"
                :note="`第 ${poll.job.value.attempts}/${poll.job.value.max_attempts} 次`"
              />
              <span v-else class="doc-detail__sub">
                {{ poll.error.value === null ? '正在问…' : poll.error.value }}
              </span>
            </dd>
            <template v-if="poll.job.value !== null">
              <dt>类别</dt>
              <dd>{{ poll.job.value.kind }}</dd>
              <dt>下次可跑</dt>
              <dd>
                {{
                  poll.job.value.run_after === null
                    ? '现在就能跑'
                    : formatDateTime(poll.job.value.run_after)
                }}
              </dd>
              <dt>结束时刻</dt>
              <dd>{{ formatDateTime(poll.job.value.finished_at, '（还没结束）') }}</dd>
            </template>
          </dl>
          <p class="doc-detail__sub">
            {{
              poll.stopReason.value.message ||
              `每 ${JOB_POLL_INTERVAL_MS / 1000} 秒问一次，终态或读不到就停；已问 ${poll.rounds.value} 次。`
            }}
          </p>
          <!--
            这里**没有失败原因列**：作业进度只交九格，`last_error` 一类一律不外发。
            摆一个空列去暗示我们有它，比不摆更坏——它会让人以为「原因就是没有原因」。
          -->
          <a-button size="small" @click="poll.start(jobId)">重新问一次</a-button>
        </template>
      </section>

      <section class="doc-detail__section">
        <h3 class="doc-detail__heading">危险动作</h3>
        <a-alert
          type="warning"
          show-icon
          :message="removed ? '已落墓碑' : '软删这一篇'"
          :description="`${SOFT_DELETE_SCOPE_NOTE} 一次删除是两个主体的两次写：先落墓碑，再把它仍 pending 的导入作业按 kind 白名单判死（running 那一跳由 worker 侧接住）。重放零写入，且不再扫作业。`"
        />
        <a-popconfirm
          title="确认软删这一篇？生效射程只在引用层。"
          ok-text="落墓碑"
          cancel-text="取消"
          :disabled="!isAdmin || removal.busy.value"
          @confirm="confirmDelete"
        >
          <a-button danger :disabled="!isAdmin" :loading="removal.busy.value">
            {{ isAdmin ? '软删这一篇' : '非管理员不可删' }}
          </a-button>
        </a-popconfirm>
      </section>
    </template>
  </div>
</template>

<style scoped>
.doc-detail {
  max-width: 900px;
}

.doc-detail__notice {
  margin-bottom: 12px;
}

.doc-detail__section {
  margin-top: 24px;
}

.doc-detail__heading {
  font-size: 14px;
  font-weight: 600;
  margin: 0 0 8px;
}

.doc-detail__grid {
  display: grid;
  grid-template-columns: 128px 1fr;
  gap: 8px 12px;
  margin: 0;
}

.doc-detail__grid dt {
  color: rgba(0, 0, 0, 0.55);
}

.doc-detail__grid dd {
  margin: 0;
  word-break: break-all;
}

.doc-detail__sub {
  display: block;
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
  line-height: 1.6;
}

.doc-detail__kb-note {
  display: block;
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
}

.doc-detail__empty-line {
  color: rgba(0, 0, 0, 0.65);
  font-size: 13px;
  line-height: 1.7;
  margin: 0;
}
</style>
