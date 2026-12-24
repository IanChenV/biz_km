<!--
  登录页。**独立整屏居中卡片**：无侧栏、无顶栏、无注册入口（本轮裁定）。
  消费的端点：`POST /v1/auth/login`、`GET /v1/whoami`（`docs/api.md`「登录」「当前身份」）。

  没有注册入口是判定不是遗漏：账号由 `make bootstrap` 与名册写端产生（规矩 19 的注册期闸是
  唯一开户通路），这里放一个「注册」按钮等于在界面上许诺一条不存在的通路。

  三句话必须分开渲染，它们各自指向不同的人：
  - `invalid_credentials` → 留在本页，让用户改刚填的那一格（跳走等于清空他要改的东西）；
  - `session_expired` → 「会话已到期」，用户的事；
  - `unauthorized` → 「该部署未启用会话登录」，运维的事（`IDENTITY_SOURCE` 不是 `session`）。
  后两档在本页各占一句，合成「登录已失效」就是把工单挂错人（后端定案 5）。

  登出那一族的三档话术同样不许合并：`local_only` 的含义是**服务端会话还活着**，
  显示成「已登出」是本轮明令禁止的一句话（`shared/session.ts` 记的就是它的下场）。
-->
<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ApiError } from '../../api/envelope';
import { login } from '../../api/auth';
import {
  DEFAULT_PATH,
  NOTICE_BACKEND_UNREACHABLE,
  NOTICE_GUARD_FAILED,
  NOTICE_QUERY_KEY,
  safeRedirect,
} from '../../router';
import { markSignOutOutcome, markUnauthorized, sessionState } from '../../shared/session';

/**
 * 进入闸退回时带在 URL 上的两句归因。写在这里而不是只留在控制台：
 * 后端没起时的第一眼就是这一屏，没有一句话就只剩一个登录框让人猜。
 */
const NOTICE_COPY: Readonly<Record<string, string>> = {
  [NOTICE_BACKEND_UNREACHABLE]:
    '连不上服务端（`/v1/whoami` 没有可达的回应）。先确认后端进程在跑、' +
    '开发模式下 Vite 的代理指向了它——这不是账号问题。',
  [NOTICE_GUARD_FAILED]: '进入界面时出了意外，已停在登录页。这是界面侧的问题，不是你的账号问题。',
};

const SIGN_OUT_COPY: Readonly<Record<string, string>> = {
  revoked: '已退出，服务端会话同时撤销。',
  already_gone: '已退出。服务端在那之前就已不认识这张会话（多半是到期）。',
  local_only:
    '本机已退出，但服务端会话未撤销——它会把这台机器上没有令牌当成登不出的原因，' +
    '会话本身要等到期才失效。',
};

const route = useRoute();
const router = useRouter();

const form = reactive({ tenant: '', username: '', password: '' });
const submitting = ref(false);
/** 本次提交带回来的失败。用户改动任一格即清空，避免「已经改了还在报旧错」。 */
const submitError = ref<ApiError | null>(null);
/** 进页时从会话态取走的归因码，取完就清，免得下次进登录页还挂着上一轮的话术。 */
const entryCode = ref<string | null>(null);
const entryOutcome = ref<string | null>(null);

onMounted(() => {
  entryCode.value = sessionState.unauthorizedCode;
  entryOutcome.value = sessionState.signOutOutcome;
  markUnauthorized(null);
  markSignOutOutcome(null);
});

const banner = computed<{ kind: 'error' | 'info' | 'warning'; text: string } | null>(() => {
  if (submitError.value !== null) {
    return { kind: 'error', text: submitError.value.message };
  }
  const notice = NOTICE_COPY[String(route.query[NOTICE_QUERY_KEY] ?? '')];
  if (notice !== undefined) {
    return { kind: 'warning' as const, text: notice };
  }
  if (entryCode.value === 'unauthorized') {
    return {
      kind: 'error',
      text: '该部署未启用会话登录（服务端未把身份来源设为会话档），这里怎么填都登不进去。',
    };
  }
  if (entryCode.value === 'session_expired') {
    return { kind: 'info', text: '会话已到期，请重新登录。' };
  }
  if (entryCode.value === 'csrf_check_failed') {
    return {
      kind: 'info',
      text: '上次退出没有走到服务端（本机令牌与服务端不匹配），已按本机退场处理。',
    };
  }
  if (entryOutcome.value !== null) {
    const copy = SIGN_OUT_COPY[entryOutcome.value];
    if (copy !== undefined) {
      return { kind: 'info', text: copy };
    }
  }
  return null;
});

/**
 * 422 的逐字段原因挂在字段下方。后端不回显提交值，这里也不自己补一份。
 *
 * 键是后端交回的 `problem.field` **原样**，也就是 pydantic 的 loc 串（`body.tenant` 那一族），
 * 不做剥前缀的处理——剥前缀要在每一枚调用点上再拼一次，就成了「谁记得拼谁对」。
 */
const problemsByField = computed(() => {
  const table: Record<string, string[]> = {};
  for (const problem of submitError.value?.problems ?? []) {
    const bucket = table[problem.field] ?? [];
    bucket.push(problem.reason);
    table[problem.field] = bucket;
  }
  return table;
});

/**
 * 参数写裸字段名（模板里 `fieldError('tenant')` 读起来问的是「这格字段」），前缀加在这里。
 *
 * 这不是风格选择：`core/errors.py` 的 `_validation_error` 写 `".".join(err["loc"])`，所以
 * `POST /v1/auth/login` 交回的是 `body.tenant` / `body.username` / `body.password`（2026-12-24
 * 真 `create_app()` 实测，判据 `docs/progress/tools/stub-verdicts/backend_shapes.py`）。本格之前
 * 这里按裸名查，于是三行服务端提示在**生产与 DEV 两侧都是死分支**——DEV 也曾是死的，因为替身当时
 * 同样写裸名：两侧一起错的键表不会自己报警。钉住它的是 `tests/test_frontend_stub_verdicts.py`。
 */
function fieldError(name: string): string | undefined {
  const reasons = problemsByField.value[`body.${name}`];
  return reasons === undefined ? undefined : reasons.join('；');
}

function clearError(): void {
  submitError.value = null;
}

async function onSubmit(): Promise<void> {
  if (submitting.value) {
    return;
  }
  submitError.value = null;
  submitting.value = true;
  try {
    await login({ ...form });
    const target = safeRedirect(route.query.redirect) ?? DEFAULT_PATH;
    await router.replace(target);
  } catch (error) {
    if (error instanceof ApiError) {
      submitError.value = error;
    } else {
      submitError.value = new ApiError({
        code: 'internal_error',
        message: error instanceof Error ? error.message : String(error),
        status: 0,
        requestId: null,
      });
    }
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <div class="login">
    <div class="login__card">
      <div class="login__brand">
        <h1 class="login__title">企业知识库</h1>
        <p class="login__subtitle">使用管理员开通的账号登录</p>
      </div>

      <a-alert
        v-if="banner !== null"
        class="login__banner"
        :type="banner.kind"
        :message="banner.text"
        show-icon
      />

      <!--
        `:model` 不是装饰，它是 `finish` 能不能发出去的前提：antd-vue 的 `handleSubmit` 把
        `emit('finish', values)` 整段包在 `if (props.model)` 里，而 `validateFields` 在没有
        `model` 时直接 `Promise.reject`。少了这一格，点提交与按回车都**零请求零报错**——
        2026-12-18 真浏览器读数量到的正是这个形状（台账「登录按钮不发请求」那一节）。
      -->
      <a-form :model="form" layout="vertical" :colon="false" @finish="onSubmit">
        <a-form-item label="租户标识" :validate-status="fieldError('tenant') ? 'error' : ''" :help="fieldError('tenant')">
          <a-input
            v-model:value="form.tenant"
            autocomplete="organization-name"
            placeholder="bootstrap 时登记的租户标识"
            @input="clearError"
          />
        </a-form-item>
        <a-form-item
          label="用户名"
          :validate-status="fieldError('username') ? 'error' : ''"
          :help="fieldError('username')"
        >
          <a-input
            v-model:value="form.username"
            autocomplete="username"
            @input="clearError"
          />
        </a-form-item>
        <a-form-item
          label="口令"
          :validate-status="fieldError('password') ? 'error' : ''"
          :help="fieldError('password')"
        >
          <a-input-password
            v-model:value="form.password"
            autocomplete="current-password"
            @input="clearError"
          />
        </a-form-item>
        <a-form-item>
          <a-button type="primary" html-type="submit" block :loading="submitting">
            登录
          </a-button>
        </a-form-item>
      </a-form>

      <p v-if="submitError?.requestId" class="login__trace">{{ submitError.traceHint }}</p>
    </div>
  </div>
</template>

<style scoped>
.login {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #f2f4f7;
  padding: 24px;
}

.login__card {
  width: 100%;
  max-width: 380px;
  background: #ffffff;
  border-radius: 8px;
  padding: 32px 28px 24px;
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.06), 0 8px 24px rgba(16, 24, 40, 0.08);
}

.login__title {
  margin: 0;
  font-size: 22px;
  font-weight: 600;
}

.login__subtitle {
  margin: 4px 0 24px;
  color: rgba(0, 0, 0, 0.55);
  font-size: 13px;
}

.login__banner {
  margin-bottom: 20px;
}

.login__trace {
  margin: 8px 0 0;
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
}
</style>
