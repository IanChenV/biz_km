<!--
  上传。消费 `POST /v1/documents`（契约见 `docs/api.md`「POST /v1/documents」小节）。

  这个对话框里每一条文案都在兑一条契约事实，挑五条最容易写歪的说明：

  1. **成功码恒 200**（新建与去重命中同形），所以「成功」不看状态码而看 `deduped`。
  2. **去重命中时四个坐标与 `job_id` 全 null，但键永远在场**——所以分支判值不判键，
     而且命中支**不许跳详情**：跳过去的路径是 `/documents/null`（这一格是踩过的，
     见 `api/documents.ts` 里 `document_id` 的注释）。
  3. **新支的 `status` 恒 `"parsing"`，它是本层写下的常量**，不是从库里读回来的状态。
     所以界面上那句话写成「受理时的状态」，不写成「当前状态」——真状态要从详情页读。
  4. **上限是服务端的 `UPLOAD_MAX_BYTES`**，这里不写第二份数字（写死 20MiB 就等于开了一个
     会随 `.env` 漂移的第二真值源），只把服务端那句话原样交出去。
  5. **失败分派按 `code` 而不是话术**：413 有两种文案、422 有两枚不同的码，按 message 分支
     会在下一次改文案时静默走错那一支。
  6. **库名怎么写不由这一层决定**，走 `features/kb/kbName.ts:kbRowLabel`（与文档面过滤下拉、
     列表那一列同一串）。这里此前自写 `status === 'archived' ? …（已归档） : …`，判的是
     「等于归档」而不是「∉ 放行集」（`rules/web.md` 第 9 格），于是脏值演成一个正常启用的库。
-->
<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import type { KbRow } from '../../api/knowledgeBases';
import { kbRowLabel } from '../kb/kbName';
import { uploadDocument, type UploadReceipt } from '../../api/documents';
import { ApiError, isApiError } from '../../api/envelope';
import { formatBytes } from '../../shared/format';
import { nullableSelectValue } from '../../shared/fieldValue';

const props = withDefaults(
  defineProps<{
    open: boolean;
    /** 可选的知识库清单，由页面用 `useKbList()` 读进来（不在这层再发一次请求）。 */
    kbOptions: KbRow[];
    /** 预选的库；从知识库面跳过来时带上。 */
    presetKbId?: number | null;
  }>(),
  { presetKbId: null },
);

const emit = defineEmits<{
  'update:open': [value: boolean];
  uploaded: [receipt: UploadReceipt];
}>();

const kbId = ref<number | null>(null);
const file = ref<File | null>(null);
const fileInput = ref<HTMLInputElement | null>(null);
const busy = ref(false);
const receipt = ref<UploadReceipt | null>(null);
/**
 * 一次失败的完整读数。`problems` 跟着失败走而不是另立一格：
 * 分开存就会有人只清一边，症状是错误栏换了、字段原因列表还挂着上一发的。
 */
const failure = ref<{
  code: string;
  message: string;
  hint: string;
  /** 422 的逐字段原因，来自信封 `meta.problems`。后端不回显提交值，这里也不回显。 */
  problems: { field: string; reason: string }[];
} | null>(null);
const localNote = ref('');

/**
 * 归档的库不能上传（409 `state_conflict`），但**归档行照样留在下拉里**并标出来。
 * 理由与知识库列表那条一致：把归档库从选择面抹掉，用户看到的是「我的库不见了」而不是
 * 「这个库被归档了」——后者才有可执行的下一步（去知识库面取消归档）。
 */
const selectedKb = computed(() =>
  kbId.value === null ? null : props.kbOptions.find((row) => row.knowledge_base_id === kbId.value) ?? null,
);

const canSubmit = computed(() => kbId.value !== null && file.value !== null && !busy.value);

/** 值域窄换算（`null ↔ undefined`）的唯一产地在 `shared/fieldValue.ts`，本层不重写一遍。 */
const kbSelectValue = nullableSelectValue(kbId);

function reset(): void {
  kbId.value = props.presetKbId ?? null;
  file.value = null;
  receipt.value = null;
  failure.value = null;
  localNote.value = '';
  if (fileInput.value !== null) {
    fileInput.value.value = '';
  }
}

watch(
  () => props.open,
  (value) => {
    if (value) {
      reset();
    }
  },
);

/**
 * 原生 `<input type="file">` 而不是 antd 的 `a-upload`。
 * 理由不是偏好：`a-upload` 的 `beforeUpload` 回调类型是 `RcFile`（`File` 的扩展接口），
 * 在 `verbatimModuleSyntax` + 严格档下要么写断言要么把整份 `ant-design-vue/es/vc-upload/interface`
 * 拉进来，两条都比「一个 input + 一行 FormData」贵，而本端点要的只有那一枚文件对象。
 */
function onFilePicked(event: Event): void {
  const target = event.target as HTMLInputElement | null;
  const picked = target?.files?.[0] ?? null;
  // 整格换新对象，不改上一份（不可变优先）。
  file.value = picked;
  receipt.value = null;
  failure.value = null;
  localNote.value = picked === null ? '' : `已选定 ${picked.name}（${formatBytes(picked.size)}）。`;
}

function describe(cause: unknown): {
  code: string;
  message: string;
  hint: string;
  problems: { field: string; reason: string }[];
} {
  if (!isApiError(cause)) {
    const message = cause instanceof Error ? cause.message : String(cause);
    return {
      code: 'internal_error',
      message,
      hint: '这一发没有拿到服务端裁决，库里应该没有任何行。',
      problems: [],
    };
  }
  return {
    code: cause.code,
    message: cause.message,
    hint: hintFor(cause),
    // 只有形状校验失败（422 validation_failed）带 problems；400 `http_error` 那发由 starlette
    // 抛出，**刻意不带**（见契约失败表那一行的括号），所以这里不给它编一份原因列表。
    problems: [...cause.problems],
  };
}

/** 按码给处置话术。没有命中的一律交一句「照服务端那句话办」，不编原因。 */
function hintFor(cause: ApiError): string {
  switch (cause.code) {
    case 'payload_too_large':
      return '上限由服务端的 UPLOAD_MAX_BYTES 决定，界面不写第二个数。两种文案分别对应「声明值就超了」与「边读边数发现有界读取超限」。';
    case 'unsupported_format':
      return '格式由三条证据探测得出（扩展名、magic、声明的 mime），改扩展名救不回来：声明只作旁证且不入库。';
    case 'empty_parse_result':
      return '文件读出来了但没有正文（零字节）。「没有内容」与「太大」处置相反，所以这一档不是 413。重传同一份不会变。';
    case 'state_conflict':
      return '两种成因：知识库已归档（去知识库面取消归档后重传），或库里那一行的 status 落在枚举成员外（那是数据坏了，重传解决不了）。';
    case 'not_found':
      return '这个 kb_id 查无此库，或那库属于别的租户——服务端对两档回同一句话（不可枚举）。';
    case 'upstream_error':
      return '对象存储写失败。受理层只 flush、提交点在请求结束时，所以三张表零行、整条请求已回滚：重试是安全的，库里没有半行。';
    case 'http_error':
      return '这一发的 multipart 形状不对（带了两个 file 部件）。界面侧只组一个 file，所以命中它说明请求被改过。';
    case 'validation_failed':
      return '提交形状不成立。逐字段原因见下面的 problems 列表；服务端不回显提交值，这里也不回显。';
    case 'permission_denied':
      return '身份展开失败，与「这个库你有没有权」无关：本端点只看身份那一层。';
    default:
      return cause.status >= 500
        ? '服务端没做成这一发。按上面的话术重试一次；仍失败就去查服务端日志（带排障码）。'
        : '按服务端那句话处置。';
  }
}

async function submit(): Promise<void> {
  if (kbId.value === null || file.value === null || busy.value) {
    return;
  }
  busy.value = true;
  failure.value = null;
  receipt.value = null;
  try {
    const result = await uploadDocument({ file: file.value, kbId: kbId.value });
    receipt.value = result;
    emit('uploaded', result);
  } catch (cause) {
    failure.value = describe(cause);
  } finally {
    busy.value = false;
  }
}

function close(): void {
  emit('update:open', false);
}

/** 底部按钮一个入口两种动作：还没出回执就上传，出了回执就关闭。 */
function onOk(): void {
  if (receipt.value === null) {
    void submit();
    return;
  }
  close();
}

/** 命中支不跳详情（坐标是 null），新建支才跳，且要带上 job_id 让详情页去轮询。 */
const detailRoute = computed(() => {
  const value = receipt.value;
  if (value === null || value.deduped || value.document_id === null) {
    return null;
  }
  const job = value.job_id === null ? null : String(value.job_id);
  return {
    path: `/documents/${value.document_id}`,
    query: job === null ? {} : { job },
  };
});

const kbSelectOptions = computed(() =>
  props.kbOptions.map((row) => ({
    value: row.knowledge_base_id,
    label: kbRowLabel(row),
  })),
);

/** 失败时的逐字段原因（`meta.problems`）。后端不回显提交值，这里也不自己造一份。 */
const problems = computed(() => (failure.value === null ? [] : failure.value.problems));

/**
 * 去重命中的说明。三条事实按契约原样搬，一句都不美化：
 * 去重键不看状态、处置是「先看那一版为什么失败」、回执刻意不回库内坐标（所以这里没有详情链接）。
 */
const dedupNote =
  '去重范围是（租户，知识库，file_sha256），且不看状态：失败态的历史版本照样命中。' +
  '所以这一档的下一步是「先看那一版为什么失败」，不是再传一次。' +
  '回执不回任何库内坐标，这里也就不给详情链接——那会指向 /documents/null。';
</script>

<template>
  <a-modal
    :open="props.open"
    title="上传文档"
    @update:open="(value: boolean) => emit('update:open', value)"
  >
    <!--
      底部两枚按钮自己摆，不吃 modal 的 ok/cancel 那一族 props。触发点是 TS2353：
      「受理成功后只剩一枚关闭」原先用 `cancel-button-props` 塞 `style: { display: 'none' }` 去藏，
      而 antd-vue 的 `ButtonProps` 声明里没有 `style` 这一格（样式走 attrs 合并，
      props 字面量却按声明逐个校验），于是类型门直接红。改成 `v-if` 不摆那一枚之后
      顺带少了一层「按钮在不在」与「按钮能看见吗」的间接性——两枚按钮的语义本来就不同，
      用同一枚 footer 的显隐去表达它是在绕路。
    -->
    <template #footer>
      <div class="upload-dialog__footer">
        <a-button v-if="receipt === null" :disabled="busy" @click="close">取消</a-button>
        <a-button type="primary" :loading="busy" :disabled="receipt === null && !canSubmit" @click="onOk">
          {{ receipt === null ? '上传' : '关闭' }}
        </a-button>
      </div>
    </template>

    <template v-if="receipt === null">
      <a-form layout="vertical">
        <a-form-item label="目标知识库">
          <a-select
            v-model:value="kbSelectValue"
            :options="kbSelectOptions"
            placeholder="选一个知识库"
            :disabled="busy"
            style="width: 100%"
          />
        </a-form-item>
        <a-form-item label="文件">
          <!--
            原生 input：只取一枚文件对象，交给 `uploadDocument` 组 FormData（字段名 `file`）。
            不做客户端体积预检——上限住服务端的 `UPLOAD_MAX_BYTES`，这里写一个数就是第二真值源。
          -->
          <input ref="fileInput" type="file" :disabled="busy" @change="onFilePicked" />
        </a-form-item>
      </a-form>

      <a-alert
        v-if="selectedKb !== null && selectedKb.status === 'archived'"
        type="warning"
        show-icon
        message="这个知识库已归档"
        description="归档只挡新上传，不收回已入库文档的可见性。要传这一份，先回知识库面取消归档。"
      />
      <p v-if="localNote" class="upload-dialog__note">{{ localNote }}</p>

      <a-alert
        v-if="failure !== null"
        type="error"
        show-icon
        :message="`上传失败（${failure.code}）`"
        :description="`${failure.message}　${failure.hint}`"
      />
      <ul v-if="problems.length > 0" class="upload-dialog__problems">
        <li v-for="problem in problems" :key="`${problem.field}-${problem.reason}`">
          <a-typography-text code>{{ problem.field }}</a-typography-text> {{ problem.reason }}
        </li>
      </ul>
    </template>

    <template v-else>
      <a-alert
        v-if="receipt.deduped"
        type="warning"
        show-icon
        message="这份字节此前已受理过，本次零写入"
        :description="dedupNote"
      />
      <a-alert
        v-else
        type="success"
        show-icon
        message="已受理"
        :description="`受理时的状态是 ${receipt.status}（这是回执里的常量，不是当前状态；要当前状态请打开详情页）。`"
      />

      <dl class="upload-dialog__receipt">
        <dt>文件指纹</dt>
        <dd><a-typography-text code>{{ receipt.file_sha256 }}</a-typography-text></dd>
        <dt>字节数</dt>
        <dd>{{ formatBytes(receipt.size_bytes) }}（{{ receipt.size_bytes }}）</dd>
        <dt>探测到的 mime</dt>
        <dd>{{ receipt.mime_type === null ? '（未探测出来）' : receipt.mime_type }}</dd>
        <template v-if="!receipt.deduped">
          <dt>文档</dt>
          <dd>{{ receipt.document_id }}</dd>
          <dt>版本</dt>
          <dd>第 {{ receipt.version_no }} 版（version_id {{ receipt.version_id }}）</dd>
          <dt>作业</dt>
          <dd>{{ receipt.job_id === null ? '（这一发没有排作业）' : receipt.job_id }}</dd>
        </template>
      </dl>

      <div v-if="detailRoute !== null" class="upload-dialog__actions">
        <router-link :to="detailRoute">打开这一篇的详情，看导入作业走到哪了</router-link>
      </div>
      <!--
        这里**不摆时刻**。上传回执九格里没有任何时间字段，摆一个「受理时刻」只能取本机时钟，
        而本机时钟既不是服务端判据也不保证对时——那是从没有的读数里造一个事实。
        要看时刻去详情页读 `created_at`（naive UTC，只走 `api/time.ts`）。
      -->
    </template>
  </a-modal>
</template>

<style scoped>
.upload-dialog__note {
  color: rgba(0, 0, 0, 0.55);
  font-size: 13px;
  margin: 8px 0 0;
}

.upload-dialog__problems {
  margin: 8px 0 0;
  padding-left: 20px;
  font-size: 13px;
}

.upload-dialog__receipt {
  display: grid;
  grid-template-columns: 108px 1fr;
  gap: 6px 12px;
  margin: 16px 0 0;
}

.upload-dialog__receipt dt {
  color: rgba(0, 0, 0, 0.55);
}

.upload-dialog__receipt dd {
  margin: 0;
  word-break: break-all;
}

.upload-dialog__actions {
  margin-top: 12px;
}

/* modal 的 footer 插槽不带对齐，自己右对齐并留一枚按钮的间距（不引 a-space，少一枚自动引入的标签）。 */
.upload-dialog__footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
