<!--
  文档授权面。消费 `GET|POST /v1/documents/{document_id}/acl` 与
  `DELETE /v1/documents/{document_id}/acl/{grant_id}`（契约见 `docs/api.md`「文档授权」小节族）。

  这一页要防的错，比前几面更具体，因为它管的是「谁能看见这篇」：

  1. **这张表是 `acl_grant` 的账面，不是生效集**。生效集是 `document_acl`（派生投影），
     向量库的主体列要等 worker 领走那条 `ACL_RECOMPUTE` 才对齐。所以刚加完授权、刚撤完授权，
     旧可见性**照旧**是正常现象。把它写成「已生效」是本轮最坏的一种假话——管理员会以为
     撤权已经完成，而那段窗口恰恰是撤权要防的那个人还能读到的时段。
     作业坐标只有回执给（`job_id`），且它只说明「排上了」不说明「跑完了」。
  2. **四种 `result` 全是 200**，`absent` 不是失败。按状态码分支会把一次成功的重放读成错误，
     于是有人去重放第三次。所以这里判 `result` 的值。
  3. **GET 遇到读不懂的 `principal_type` 是整列 409，不是跳过那一条**，而**写侧方向刻意相反**
     （加/撤都不读那一列，所以脏行也撤得掉）。后果是一个界面形状：整页授权**读不出来**，
     因此也**没有行可以点撤销**——但处置恰恰就是撤销那一条，`message` 里点名的 `grant_id`
     就是坐标。所以 409 那一支必须留一条「按编号撤销」的窄入口，否则本仓唯一的收权通路
     在界面上是死的。
  4. **`principal_ref` 是裸数字串**（`"7"`），展示串走 `api/acl.ts:grantDisplayRef` 一处。
     2026-12-19 起这一格**做**姓名富化（用户裁定：屏上的 `user:3` 不是人话），原裁定那句
     「不做富化」被推翻，成立的那一半（「换不出名字不许画成空白」）改由**两行形状**兜：
     上面人话名、下面裸串照旧。档位表在 `aclSubject.ts` 文件头（五档，含 `label` 与脏值两档
     不富化），富化的数据源是本页本来就在 mount 时读的 `useAclSubjects()`，**没有新增请求**。
     富化只加不换：撤销只能按 `grant_id` 撤，把裸串换成名字会误导撤销动作。
-->
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useAclSubjects } from './useAclSubjects';
import { aclSubjectDisplay } from './aclSubject';
import {
  GRANT_WRITABLE_TYPES,
  addGrant,
  listGrants,
  revokeGrant,
  type GrantChangeReceipt,
  type GrantRow,
  type GrantWritableType,
} from '../../api/acl';
import { isApiError } from '../../api/envelope';
import { principalTypeLabel } from '../../shared/labels';
import { nullableInputNumberValue, nullableSelectValue } from '../../shared/fieldValue';

const props = defineProps<{ documentId: number | null }>();

const rows = ref<GrantRow[]>([]);
const loading = ref(false);
const loaded = ref(false);
const readError = ref<{ code: string; message: string; hint: string } | null>(null);
/** 409 那一支的「按编号撤销」输入框。列表读不出来时，它是唯一的坐标来源。 */
const manualGrantId = ref('');
const writeError = ref<{ code: string; message: string; hint: string } | null>(null);
const receipt = ref<(GrantChangeReceipt & { note: string; action: 'add' | 'revoke' }) | null>(null);
const busy = ref(false);

const subjectType = ref<GrantWritableType>('user');
const subjectId = ref<number | null>(null);
const reason = ref('');

const subjects = useAclSubjects();

const columns = [
  { title: '授权编号', dataIndex: 'grant_id', key: 'grant_id', width: 110 },
  { title: '主体', dataIndex: 'principal_ref', key: 'principal' },
  { title: '类型', dataIndex: 'principal_type', key: 'principal_type', width: 110 },
  { title: '理由', dataIndex: 'reason', key: 'reason' },
  { title: '动作', key: 'actions', width: 100 },
];

/** 整表升序、无游标：契约明写「按 `grant_id` 升序」且一次给全，所以这里没有「读更多」。 */
const canSubmit = computed(
  () =>
    props.documentId !== null &&
    subjectId.value !== null &&
    subjectId.value > 0 &&
    reason.value.trim() !== '' &&
    !busy.value,
);

/**
 * `label` 档的下拉不存在（理由见 `useAclSubjects` 文件头第 1 条），所以那一档换成手填编号。
 * 界面上它是一个输入框加一段警告，而不是一个空下拉——空下拉读起来像「数据没加载」。
 */
const isLabelSubject = computed(() => subjectType.value === 'label');

/**
 * 「没选主体」在内部是 null，而 `a-select` 与 `a-input-number` 的值域都不含 null，
 * 所以两枚控件各走一份共享的窄换算（产地 `shared/fieldValue.ts`，本层不重写判定）。
 * 同一个 `subjectId` 被两枚控件绑，是因为 `label` 档换的是**控件**不是状态：
 * 切换类型时若各存一份编号，就会出现「下拉里选过 7、切成输入框后提交了另一个数」。
 */
const subjectSelectValue = nullableSelectValue(subjectId);
const subjectInputValue = nullableInputNumberValue(subjectId);

// `a-table` 的 `#bodyCell` 槽把行报成 `Record<string, any>`（antd-vue v4 的槽 props 不是泛型的），
// 所以此前这里有一枚 `grantRowOf(record) as GrantRow` 的收窄，专门喂给 `grantDisplayRef`。
// 主体那一格改成在数据侧预拼（`grantRows`，那里的行本来就是 `GrantRow`）之后，
// 槽里只读拼好的两格字符串，收窄与它那段理由一起撤掉了——不是漏做，是它没有消费者了。

const subjectOptions = computed(() =>
  subjectType.value === 'department' ? subjects.departmentOptions.value : subjects.userOptions.value,
);

/**
 * 喂给表格的行：`acl_grant` 的四枚键原样带着（`row-key` 与其余分支照旧读它们），只多出两格说法。
 *
 * 为什么在数据侧拼而不是在单元格里连调三次：主体那一格要判「有没有第二行」，
 * 在模板里调三次 `aclSubjectDisplay` 会让一次渲染出三个临时对象，且三处传的是同一个参数——
 * 那种重复是漏改的温床。拼在这里，行是新建的副本，`rows` 本身一字未动（不可变）。
 */
const grantRows = computed(() =>
  rows.value.map((row) => {
    const subject = aclSubjectDisplay(row, {
      usersById: subjects.usersById.value,
      departmentsById: subjects.departmentsById.value,
      usersFailed: subjects.usersFailed.value,
      departmentsFailed: subjects.departmentsFailed.value,
      loading: subjects.loading.value,
      usersTruncated: subjects.usersTruncated.value,
      departmentsTruncated: subjects.departmentsTruncated.value,
    });
    return { ...row, subjectName: subject.name, subjectRef: subject.ref };
  }),
);

const jobRoute = computed(() => {
  const value = receipt.value;
  if (value === null || value.job_id === null || props.documentId === null) {
    return null;
  }
  return { path: `/documents/${props.documentId}`, query: { job: String(value.job_id) } };
});

/** 认识这四个 result；认不出的值原样显示，不折成 `absent`（那会把一次真写入说成没写）。 */
const RESULT_NOTES: Readonly<Record<string, string>> = {
  created: '已新建这一条授权。',
  already: '这条授权此前就有（同一主体 + 同一篇文档只有一行），本次零写入、也没有重排作业。',
  revoked: '已撤掉这一条授权。',
  absent: '这一条原本就没有，或那个编号属于另一篇文档（删除谓词带 document_id）。这不是失败。',
};

const RESULT_ACTIONS: Readonly<Record<string, 'add' | 'revoke'>> = {
  created: 'add',
  already: 'add',
  revoked: 'revoke',
  absent: 'revoke',
};

function describeRead(cause: unknown): { code: string; message: string; hint: string } {
  if (!isApiError(cause)) {
    const message = cause instanceof Error ? cause.message : String(cause);
    return { code: 'internal_error', message, hint: '这一发没有拿到服务端裁决。' };
  }
  if (cause.code === 'conflict') {
    return {
      code: cause.code,
      message: cause.message,
      hint:
        '库里有一行的 principal_type 落在枚举成员外，所以整列都不给（跳过那一条会交出一份' +
        '看起来完整、实际还挂着脏行的账面）。`message` 点名是哪一条的 `grant_id`——' +
        '加/撤不读那一列，所以下面那个「按编号撤销」今天真能把它撤掉。这不是权限问题。',
    };
  }
  if (cause.status === 403) {
    return {
      code: cause.code,
      message: cause.message,
      hint: '授权面只对 kb_admin / super_admin 开放（dept_admin 不做——放行它等于把部门管理员升成全局管理员）。' +
        '这一发被角色闸挡下；界面隐藏入口只是体验，服务端这句才是裁决。',
    };
  }
  if (cause.status === 404) {
    return {
      code: cause.code,
      message: cause.message,
      hint: '这篇文档在本租户里读不到（不存在 / 跨租户 / 已软删，三者同句）。',
    };
  }
  return {
    code: cause.code,
    message: cause.message,
    hint: cause.status >= 500 ? '服务端没做成这一发。' : '按服务端那句话处置。',
  };
}

function describeWrite(cause: unknown): { code: string; message: string; hint: string } {
  if (!isApiError(cause)) {
    const message = cause instanceof Error ? cause.message : String(cause);
    return { code: 'internal_error', message, hint: '这一发没有拿到服务端裁决，账面未知——重读一次再决定。' };
  }
  if (cause.status === 422) {
    return {
      code: cause.code,
      message: cause.message,
      hint:
        '422 有两种成因且界面该分开说：一是这次填的坐标形状不对（`everyone` 不可写、' +
        '编号必须是严格正整数、理由 1 到 255 字符），二是那个主体行在本租户里不存在。' +
        '两档同码同句族，所以只能照服务端那句话判——改参数即可，不是库里坏了。',
    };
  }
  if (cause.status === 403) {
    return {
      code: cause.code,
      message: cause.message,
      hint: '角色闸挡下，服务端没有动那两列，也没有排作业。',
    };
  }
  if (cause.status === 404) {
    return {
      code: cause.code,
      message: cause.message,
      hint: '是 `document_id` 那一级不存在，不是授权行不存在——撤一条不存在的授权回 200 + `absent`。',
    };
  }
  return {
    code: cause.code,
    message: cause.message,
    hint: cause.status >= 500 ? '服务端没做成这一发：写侧与排作业同事务，所以整条请求已回滚，重试是安全的。' : '按服务端那句话处置。',
  };
}

async function reload(): Promise<void> {
  const id = props.documentId;
  if (id === null) {
    return;
  }
  loading.value = true;
  readError.value = null;
  try {
    rows.value = await listGrants(id);
    loaded.value = true;
  } catch (cause) {
    // 读失败不清成空表：清了就等于把「读不到」画成「这篇没有授权」，那是收权判断里最坏的一种误读。
    readError.value = describeRead(cause);
    loaded.value = false;
  } finally {
    loading.value = false;
  }
}

function toReceipt(change: GrantChangeReceipt, action: 'add' | 'revoke'): GrantChangeReceipt & {
  note: string;
  action: 'add' | 'revoke';
} {
  const note = RESULT_NOTES[change.result] ?? `服务端回了 ${change.result}，这一档界面没有登记，按原样交出。`;
  return { ...change, note, action: RESULT_ACTIONS[change.result] ?? action };
}

async function submit(): Promise<void> {
  const id = props.documentId;
  if (id === null || subjectId.value === null || busy.value) {
    return;
  }
  busy.value = true;
  writeError.value = null;
  receipt.value = null;
  try {
    const change = await addGrant(id, {
      principalType: subjectType.value,
      principalId: subjectId.value,
      reason: reason.value.trim(),
    });
    receipt.value = toReceipt(change, 'add');
    subjectId.value = null;
    reason.value = '';
    await reload();
  } catch (cause) {
    writeError.value = describeWrite(cause);
  } finally {
    busy.value = false;
  }
}

async function revoke(grantId: number | null): Promise<void> {
  const id = props.documentId;
  if (id === null || grantId === null || grantId <= 0 || busy.value) {
    return;
  }
  busy.value = true;
  writeError.value = null;
  receipt.value = null;
  try {
    const change = await revokeGrant(id, grantId);
    receipt.value = toReceipt(change, 'revoke');
    await reload();
  } catch (cause) {
    writeError.value = describeWrite(cause);
  } finally {
    busy.value = false;
  }
}

/** 409 那一支的窄入口：编号取自 `message`，不是从表里点的。 */
function revokeManual(): void {
  const raw = manualGrantId.value.trim();
  void revoke(/^\d+$/.test(raw) ? Number(raw) : null);
}

function onTypeChange(): void {
  // 换档时旧编号大概率不是同一主体的坐标，留着会让人给「部门 7」加一条其实是「用户 7」的授权。
  subjectId.value = null;
}

onMounted(() => {
  void reload();
  void subjects.load();
});

watch(
  () => props.documentId,
  () => {
    rows.value = [];
    receipt.value = null;
    writeError.value = null;
    void reload();
  },
);
</script>

<template>
  <div class="acl">
    <a-alert
      type="info"
      show-icon
      class="acl__notice"
      message="这一张表是账面，不是生效集"
      description="读的是 acl_grant（真相源）。生效集 document_acl 与向量库的主体列由同事务排下的 ACL_RECOMPUTE 作业对齐——所以刚加完、刚撤完，旧可见性照旧是正常现象。这一页不显示「已生效」，因为作业状态在这份契约上没有读端。"
    />

    <a-alert
      v-if="documentId === null"
      type="error"
      show-icon
      class="acl__notice"
      message="这个地址不成立"
      description="路径里的文档编号不是正整数，所以我没有去问服务端。"
    />

    <a-alert
      v-else-if="readError !== null"
      :type="readError.code === 'conflict' ? 'warning' : 'error'"
      show-icon
      class="acl__notice"
      :message="`读不到授权账面（${readError.code}）`"
      :description="`${readError.message}　${readError.hint}`"
    />

    <!--
      409 时的唯一通路。整列读不出来 ⇒ 没有行可点，而处置恰恰是撤销那一条，
      所以这里给一枚按编号撤销的输入框（编号从上面的 message 里抄）。
    -->
    <div v-if="readError !== null && readError.code === 'conflict'" class="acl__manual">
      <a-input
        v-model:value="manualGrantId"
        placeholder="要撤掉的授权编号（服务端那句话里点名的 grant_id）"
        style="max-width: 320px"
        :disabled="busy"
      />
      <a-popconfirm
        title="按编号撤销这一条？脏行也撤得掉（写侧不读 principal_type 那一列）。"
        ok-text="撤销"
        cancel-text="取消"
        @confirm="revokeManual"
      >
        <a-button danger :disabled="busy || manualGrantId.trim() === ''">按编号撤销</a-button>
      </a-popconfirm>
    </div>

    <a-alert
      v-if="writeError !== null"
      type="error"
      show-icon
      class="acl__notice"
      :message="`这次写没做成（${writeError.code}）`"
      :description="`${writeError.message}　${writeError.hint}`"
    />

    <a-alert
      v-if="receipt !== null"
      :type="receipt.result === 'absent' ? 'info' : 'success'"
      show-icon
      class="acl__notice"
      :message="`回执：${receipt.result}`"
    >
      <!-- 回执正文只走 slot：prop 与 slot 并存时，作业链接那一支会把另一支的正文顶掉。 -->
      <template #description>
        <p>{{ receipt.note }}</p>
        <p v-if="jobRoute !== null">
          同事务排下的作业
          <router-link :to="jobRoute">{{ receipt.job_id }}</router-link>
          ——点进去只能看到它「排上了」，等 worker 领走之后生效集才改。
        </p>
        <p v-else>这一次没有排作业（零写入就不排）。</p>
      </template>
    </a-alert>

    <section class="acl__section">
      <h3 class="acl__heading">加一条授权</h3>
      <div class="acl__form">
        <a-select
          v-model:value="subjectType"
          :options="GRANT_WRITABLE_TYPES.map((type) => ({ value: type, label: principalTypeLabel(type) }))"
          style="width: 140px"
          @change="onTypeChange"
        />
        <a-select
          v-if="!isLabelSubject"
          v-model:value="subjectSelectValue"
          :options="subjectOptions"
          :loading="subjects.loading.value"
          placeholder="选一个主体"
          show-search
          option-filter-prop="label"
          style="min-width: 260px; flex: 1"
        />
        <a-input-number
          v-else
          v-model:value="subjectInputValue"
          :min="1"
          :precision="0"
          placeholder="标签的库内编号"
          style="min-width: 200px; flex: 1"
        />
        <a-input
          v-model:value="reason"
          placeholder="授权理由（必填，1 到 255 字符）"
          style="min-width: 240px; flex: 1"
        />
        <a-button type="primary" :loading="busy" :disabled="!canSubmit" @click="submit">加上</a-button>
      </div>

      <p v-if="isLabelSubject" class="acl__note">
        标签这一档今天<b>不会命中任何人</b>：<code>label_assignment</code> 全仓零写者，
        且名册一族没有标签读端（所以上面是手填编号而不是下拉）。服务端也不做「至少一人持有」检查——
        标签是先建后打标的，硬拒会挡掉正常顺序。这条授权会看起来成功而暂时无效，这是已登记的口径而不是本页的疏漏。
      </p>
      <p v-if="!isLabelSubject && subjects.errors.value.length > 0" class="acl__note">
        <template v-for="(line, index) in subjects.errors.value" :key="index">{{ line }}　</template>
        名单读不出来不影响你手填别的档，但这条授权的编号要自己核对。
      </p>
      <p v-if="subjectId === null && !isLabelSubject && subjects.loaded.value && subjectOptions.length === 0" class="acl__note">
        下拉是空的——这可能是「本租户真没有这一族主体」，也可能是上一段说的读失败。这两件事在这里分不开，
        所以我没有把它写成「没有部门」。
      </p>
      <p v-if="subjects.usersTruncated.value || subjects.departmentsTruncated.value" class="acl__note">
        主体下拉只列已读出的第一页（封顶 {{ subjectType === 'department' ? '部门' : '用户' }}），
        还有更多没列出来——不在列表里不等于不存在，编号照样可以填（<code>label</code> 档就是手填的）。
      </p>
      <!--
        `reason` 只做非空本地检查，**不写上界 255**：那个数与 `acl_grant.reason` 的列宽是同一个常量，
        在服务端。界面抄一份就会随迁移漂，漂了以后是「本地放行、服务端 422」。
      -->
    </section>

    <section class="acl__section">
      <h3 class="acl__heading">当前账面</h3>
      <a-table
        :data-source="grantRows"
        :columns="columns"
        :loading="loading"
        :pagination="false"
        row-key="grant_id"
        size="middle"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'principal'">
            <!--
              两行是判定：上面是人话名，下面是账面坐标原样。富化**只加不换**——
              撤权要按编号撤（`DELETE .../acl/{grant_id}`），而「按主体撤销」根本没有通路，
              把裸串换成名字会让人拿名字去填撤销框。档位与理由在 `aclSubject.ts` 文件头。
            -->
            <div class="acl__subject">
              <span>{{ record.subjectName }}</span>
              <a-typography-text v-if="record.subjectRef !== null" code class="acl__subject-ref">
                {{ record.subjectRef }}
              </a-typography-text>
            </div>
          </template>
          <template v-else-if="column.key === 'principal_type'">
            {{ principalTypeLabel(record.principal_type) }}
          </template>
          <template v-else-if="column.key === 'reason'">
            {{ record.reason === null ? '（这一行没有理由——列可空是给历史与导入通路的口子）' : record.reason }}
          </template>
          <template v-else-if="column.key === 'actions'">
            <a-popconfirm
              title="撤掉这一条？生效集要等 worker 领走作业之后才改。"
              ok-text="撤销"
              cancel-text="取消"
              @confirm="revoke(record.grant_id)"
            >
              <a-button size="small" danger :disabled="busy">撤销</a-button>
            </a-popconfirm>
          </template>
        </template>

        <template #emptyText>
          <div class="acl__empty">
            <template v-if="readError !== null">上面说明了为什么读不到，这一张表不是「没有授权」。</template>
            <template v-else-if="loaded">
              这篇没有显式授权。这不等于谁都不可以读——部门那一档是可见性档位给的（今天恒
              <code>department</code>），显式授权只加不减。
            </template>
            <template v-else>还没读到数据。</template>
          </div>
        </template>
      </a-table>

      <p class="acl__footnote">
        没有「按主体撤销」的入口：同一主体可以经多条路径授权到同一篇文档上，按主体撤要么撤错要么撤多条。
        先读账面，再按编号撤。
      </p>
    </section>
  </div>
</template>

<style scoped>
.acl {
  max-width: 960px;
}

.acl__notice {
  margin-bottom: 12px;
}

.acl__manual {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

.acl__section {
  margin-top: 20px;
}

.acl__heading {
  font-size: 14px;
  font-weight: 600;
  margin: 0 0 8px;
}

.acl__form {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.acl__note {
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
  line-height: 1.7;
  margin: 8px 0 0;
}

.acl__empty {
  color: rgba(0, 0, 0, 0.45);
  font-size: 13px;
  padding: 20px 0;
  text-align: center;
  line-height: 1.7;
}

/* 主体那一格的两行：人话名在上，账面坐标在下。两行都要能看见，所以不折成一行省略号。 */
.acl__subject {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.acl__subject-ref {
  font-size: 12px;
  color: rgba(0, 0, 0, 0.45);
}

.acl__footnote {
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
  margin: 8px 0 0;
}
</style>
