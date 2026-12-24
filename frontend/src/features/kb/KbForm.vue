<!--  建档 / 改写知识库的表单弹窗。消费的端点：`POST /v1/knowledge-bases`、
  `PUT /v1/knowledge-bases/{kb_id}`（契约见 `docs/api.md`「知识库」小节族）。

  四条只在写侧成立的判定，界面必须替用户想清楚：

  1. **`slug` 只在建档时出现，改写时改不动**。后端 PUT 的字段表里没有它（多收一格再丢弃是更坏
     的形状），所以编辑态要把它渲染成只读事实并说明「改不了」，而不是给一个填了也不生效的输入框。
  2. **不做悄悄改写**。`HR-2024` 不会被存成 `hr-2024`——那是后端口径，界面若先替用户小写化，
     就会把「撞号」这一现实发生成一个我们这边看着合法、发出去 409 的形状。这里只**校验并报错**，
     不改写用户敲进去的字符。
  3. **改写那一发三格全必填**。所以提交时必须把当前 `description` 与 `status` 一起带上，
     省略任一格在界面上是「我什么都没改」，到后端是 422；更坏的是若给它们兜默认值，
     一发只想归档的请求会顺手抹掉 1000 字描述，而**两档都是 200 不报错**——那是本模块
     唯一一处不报错的丢数据。
  4. **`already` / `unchanged` 不是失败**。建档与重放共用 200，「这次有没有落下新行」在 `result` 里；
     把幂等回执渲染成红色报错会让人重放第二次。
-->
<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import {
  createKnowledgeBase,
  updateKnowledgeBase,
  type KbRow,
  type KbWriteResult,
} from '../../api/knowledgeBases';
import type { KbStatus } from '../../api/enums';
import { ApiError, isApiError } from '../../api/envelope';

interface Props {
  open: boolean;
  /** null = 建档模式；非 null = 改写那一行。 */
  editing: KbRow | null;
}

const props = defineProps<Props>();
const emit = defineEmits<{
  'update:open': [value: boolean];
  /** 写成功（含幂等命中）。父组件据此就地更新那一行并重读。 */
  saved: [result: KbWriteResult];
}>();

/** 与后端同源的两个长度上界：`KB_NAME_MAX_LENGTH` = 200、描述列 = 1000 字。 */
const NAME_MAX = 200;
const DESCRIPTION_MAX = 1000;
const SLUG_MAX = 128;
/** 规范形状：小写字母数字与单枚 `-`，`-` 不出现在首尾。只用于校验，不用于改写。 */
const SLUG_PATTERN = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;

const form = reactive({
  name: '',
  slug: '',
  description: '',
  status: 'active' as KbStatus,
});
const submitting = ref(false);
/** 逐字段的本地校验话术。后端 422 的 `problems[].field` 也写进这里，两侧同一处显示。 */
const fieldErrors = reactive<{ name: string | null; slug: string | null; description: string | null }>(
  { name: null, slug: null, description: null },
);
const submitFailure = ref<{ message: string; code: string; hint: string } | null>(null);
const receipt = ref<KbWriteResult | null>(null);

const isEdit = computed(() => props.editing !== null);
const title = computed(() => (isEdit.value ? `改写知识库「${props.editing?.name ?? ''}」` : '新建知识库'));

// 打开时按模式重置。用 watch 而不是只在 mount 里读：弹窗常驻在同一组件树上，
// 建档→关闭→改写 连续两次打开若不清场，上一次填了一半的 name 会带着走。
watch(
  () => props.open,
  (opened) => {
    if (!opened) {
      return;
    }
    form.name = props.editing?.name ?? '';
    form.slug = '';
    form.description = '';
    form.status = props.editing?.status === 'archived' ? 'archived' : 'active';
    fieldErrors.name = null;
    fieldErrors.slug = null;
    fieldErrors.description = null;
    submitFailure.value = null;
    receipt.value = null;
  },
);

/** 本地校验。返回真表示可以继续发请求；**不改写任何字段**。 */
function validate(): boolean {
  const name = form.name.trim();
  fieldErrors.name =
    name === '' ? '库名必填' : name.length > NAME_MAX ? `库名最长 ${NAME_MAX} 字` : null;

  if (!isEdit.value && form.slug.trim() !== '' && !SLUG_PATTERN.test(form.slug)) {
    fieldErrors.slug = `标识只能是小写字母数字与单枚 -（不能在首尾、不能重复），最长 ${SLUG_MAX} 字`;
  } else if (!isEdit.value && form.slug.length > SLUG_MAX) {
    fieldErrors.slug = `标识最长 ${SLUG_MAX} 字`;
  } else {
    fieldErrors.slug = null;
  }

  fieldErrors.description =
    form.description.trim().length > DESCRIPTION_MAX ? `描述最长 ${DESCRIPTION_MAX} 字` : null;

  return fieldErrors.name === null && fieldErrors.slug === null && fieldErrors.description === null;
}

/**
 * 把后端 422 的 `problems` 摊进字段。注意后端**不回显提交值**，所以只能按 field 定位。
 *
 * **键是 loc 全名而不是裸字段名**：`core/errors.py` 的 `_validation_error` 写的是
 * `".".join(err["loc"])`，体那一档的 loc 首段是 `body`，所以后端交回的是 `body.name`。
 * 裸名在这张表里不是「宽松一点」而是**死键**——2026-12-24 本格实测到这张表原先正是死的：
 * 替身与真服务端都交 `body.name`，表里写 `name`，于是下面那段「服务端拒绝（…）」
 * 在生产上永远不出现，而 DEV 全绿（替身当时也写裸名，两侧一起绿）。判据
 * `docs/progress/tools/stub-verdicts/backend_shapes.py`，钉住它的闸是
 * `tests/test_frontend_stub_verdicts.py`（它同时扫 `dev/` 与这里的键表）。
 */
function applyProblems(error: ApiError): void {
  const known: Record<string, keyof typeof fieldErrors> = {
    'body.name': 'name',
    'body.slug': 'slug',
    'body.description': 'description',
  };
  for (const problem of error.problems) {
    const slot = known[problem.field];
    if (slot !== undefined && fieldErrors[slot] === null) {
      fieldErrors[slot] = `服务端拒绝（${problem.reason}）`;
    }
  }
}

async function submit(): Promise<void> {
  const target = props.editing;
  if (submitting.value || !validate()) {
    return;
  }
  submitting.value = true;
  submitFailure.value = null;
  receipt.value = null;
  try {
    const name = form.name.trim();
    const description = form.description.trim() === '' ? null : form.description.trim();
    const result = target !== null
      ? // 三格全带：省略任何一格在后端是 422，而给默认值会顺手抹掉没打算改的那一格。
        await updateKnowledgeBase(target.knowledge_base_id, {
          name,
          description,
          status: form.status,
        })
      : await createKnowledgeBase({
          name,
          // 留空 ⇒ 交给后端按 name 派生（纯中文名会派生成 `kb-<12 位十六进制>`，
          // 所以回执里的 slug 一定要显示出来：它就是这一库的唯一标识。
          slug: form.slug.trim() === '' ? null : form.slug,
          description,
        });
    receipt.value = result;
    emit('saved', result);
  } catch (cause: unknown) {
    if (isApiError(cause)) {
      if (cause.problems.length > 0) {
        applyProblems(cause);
      }
      submitFailure.value = {
        message: cause.message,
        code: cause.code,
        hint: failureHint(cause.code, cause.message),
      };
    } else {
      submitFailure.value = {
        message: cause instanceof Error ? cause.message : String(cause),
        code: 'internal_error',
        hint: '这是一次未预期的失败，请把上面的排障码带到工单里。',
      };
    }
  } finally {
    submitting.value = false;
  }
}

/**
 * 按码分派修复动作。合并计数就失去了「该动哪个旋钮」的线索（全局硬规矩 10），
 * 所以 409 的两种 `reason` 与 403 都各写一句。
 */
function failureHint(code: string, message: string): string {
  if (code === 'conflict') {
    // 两档 `conflict` 只能按 message 分派：`detail.reason` 不进响应体（`core/errors.py` 明写
    // detail 是 log-only），所以接口上能读的只有那句话。判据取「已被占用」这个**固定句式**而不是
    // 'slug'——后者是被占用的那个标识本身，它由用户输入决定，撞上「标识里恰好带 slug」就是纯巧合。
    return message.includes('已被占用')
      ? '这个标识已被租户内另一个异名的库占着。出路只有换一个标识——服务端给的是被占用的标识，不给占用者的 id。'
      : '这次写入没有生效（服务端判定为冲突）。请先刷新列表确认那一行现在是什么，再决定要不要重发。';
  }
  if (code === 'permission_denied') {
    return '写端点按角色放行（知识库管理员 / 超级管理员）。非管理员拿到的是这一句而不是「库不存在」——那是刻意的，不能让 id 变成一条免权限的探针。';
  }
  if (code === 'not_found') {
    return '那一行读不到（不存在 / 跨租户 / 已软删，三者同句）。刷新列表看它是不是已经被别人改掉了。';
  }
  if (code === 'validation_failed') {
    return '形状没过校验。逐字段的原因已经标在对应输入框下面。';
  }
  return '按错误码分派修复动作，这句话术未覆盖该码，请连同排障码一起反馈。';
}

function close(): void {
  emit('update:open', false);
}

/** 幂等回执的话术。`already` / `unchanged` 是黄底「没改动」，不是绿底成功也不是红底失败。 */
const receiptTone = computed<'success' | 'info'>(() =>
  receipt.value?.result === 'created' || receipt.value?.result === 'updated' ? 'success' : 'info',
);
const receiptText = computed(() => {
  switch (receipt.value?.result) {
    case 'created':
      return `已新建，标识 ${receipt.value?.slug ?? ''}`;
    case 'already':
      return '同标识同名的库已经存在，本次零写入，坐标就是它那一个';
    case 'updated':
      return '已改写';
    case 'unchanged':
      return '提交内容与账上一字不差，因此没有任何一行被改';
    default:
      return '';
  }
});
</script>

<template>
  <a-modal
    :open="open"
    :title="title"
    :confirm-loading="submitting"
    :ok-text="isEdit ? '保存' : '建档'"
    ok-button-type="primary"
    width="560px"
    @ok="submit"
    @cancel="close"
    @update:open="(value: boolean) => emit('update:open', value)"
  >
    <a-form layout="vertical" class="kb-form">
      <a-form-item label="库名" :validate-status="fieldErrors.name ? 'error' : ''" :help="fieldErrors.name">
        <a-input
          v-model:value="form.name"
          :maxlength="NAME_MAX"
          placeholder="界面显示的是库名，不是标识"
        />
        <div class="kb-form__hint">两侧空白会被服务端去掉——「研发库」与「研发库␣」派生出同一个标识。</div>
      </a-form-item>

      <a-form-item v-if="!isEdit" label="标识（slug，可留空）" :validate-status="fieldErrors.slug ? 'error' : ''" :help="fieldErrors.slug">
        <a-input v-model:value="form.slug" :maxlength="SLUG_MAX" placeholder="留空则由库名派生" />
        <div class="kb-form__hint">
          留空时由库名派生；纯中文库名会派生成 <code>kb-</code> 加一串摘要，那不是一段可读的名字，
          但它是这一库的唯一标识。服务端不做大小写改写，填进去什么就按什么判。
        </div>
      </a-form-item>

      <a-form-item v-else label="标识（slug）">
        <a-input :value="editing?.slug ?? ''" disabled />
        <div class="kb-form__hint">改写碰不到标识，也碰不到归属——这是端点的字段表决定的，不是界面没做。</div>
      </a-form-item>

      <a-form-item label="描述" :validate-status="fieldErrors.description ? 'error' : ''" :help="fieldErrors.description">
        <a-textarea v-model:value="form.description" :maxlength="DESCRIPTION_MAX" :rows="3" placeholder="可留空" />
        <div class="kb-form__hint">列表行里没有描述（只有四列），要读描述得进详情。</div>
      </a-form-item>

      <a-form-item v-if="isEdit" label="状态">
        <a-radio-group v-model:value="form.status">
          <a-radio value="active">启用</a-radio>
          <a-radio value="archived">归档</a-radio>
        </a-radio-group>
        <a-alert
          v-if="form.status === 'archived'"
          class="kb-form__alert"
          type="warning"
          show-icon
          message="归档只挡新上传，不收回已入库文档的可见性"
          description="归档之后：这个库里已有的文档仍然搜得到、仍然能问答；只是再也传不进新东西。它不是「下线」。"
        />
      </a-form-item>

      <a-alert
        v-if="submitFailure"
        type="error"
        show-icon
        :message="`${submitFailure.code}：${submitFailure.message}`"
        :description="submitFailure.hint"
      />
      <a-alert v-else-if="receipt" :type="receiptTone" show-icon :message="receiptText" />
    </a-form>
  </a-modal>
</template>

<style scoped>
.kb-form__hint {
  margin-top: 4px;
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
  line-height: 1.6;
}

.kb-form__alert {
  margin-top: 8px;
}
</style>
