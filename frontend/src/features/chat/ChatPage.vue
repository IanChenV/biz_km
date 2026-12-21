<!--
  问答面。消费的端点：`POST /v1/chat/stream`、`GET /v1/knowledge-bases`
  （契约见 `docs/api.md`「流式问答」「知识库列表」两节）。

  四条界面侧的判定，都写在页面上而不是只写在代码注释里，因为它们是用户会问的：
  1. **本页不跨刷新续会话**——`sessionId` 是组件态，刷新即从新会话开始。
     但**「服务端读不到历史」这句已经不成立**：`GET /v1/qa-sessions` 与
     `GET /v1/qa-sessions/{session_id}/messages` 自 2026-12-18 在场，历史在「历史会话」那一面读回。
     所以本页的措辞只能说「这一页不续」，不能说「没有读端」——后者会把一扇就在侧栏的门说成不存在；
  2. **不选库 = 在你可见的全部内容里找**，与后端 `tuple(kb_ids or ())` 同义，
     所以「清空选择」是一个有语义的动作，不是「还没选」；
  3. **空白提问不发**：后端刻意不挡 `question=" "`（它要让两个入口对同一服务层给同一句话），
     这里只是不给一个没有意义的按钮，不改写任何话术。
  4. **链路档位是逐请求的，不是页面开关**：`mode` 随每一次发送现取（见 `useChatRun`），
     所以发送过程中改它不动正在流的那一轮，只决定下一问。页面上这一格说的是「**要**哪条链」，
     而「**走了**哪条链」只在回答的元信息里由服务端回（`AnswerDoneBlock.vue` 读 `meta.chain`）。
     **今天两者恒等**——`api/chat.py:chat_stream` 把同一个值既交给分派又交进 `meta.chain`，
     而「选了 agent 却没带装配件」那一支是 raise 而不是回落，所以「选了 agent 结果由固定管线答」
     在当前代码里**不可达**（2026-12-22 现量；本页第一版把它写成「契约允许的形状」是假话，已改口）。
     两格仍然分开画不为今天的分岔，而为两件事：这一格显示的是**服务端签发**的值而不是客户端自报，
     以及真出现回落时界面不必改代码就能看出来。
-->
<script setup lang="ts">
import { computed, ref } from 'vue';
import MessageList from './MessageList.vue';
import KbPicker from './KbPicker.vue';
import { useChatRun } from './useChatRun';
import PageHeader from '../../layout/PageHeader.vue';
import { CHAT_MODES, DEFAULT_CHAT_MODE, type ChatMode } from '../../api/enums';
import { chatModeLabel } from '../../shared/labels';

const question = ref('');
const selectedKbIds = ref<number[]>([]);
/**
 * 本轮**请求**走的链路。选项与初始值都派生自 `api/enums.ts`，不在这里抄任何档位串——
 * 那是第三真值源（后端 `api/chat.py:ChatMode`、镜像 `api/enums.ts`，界面这一份只该派生）。
 * 初始值取 `DEFAULT_CHAT_MODE` 而不是写死 `'fixed'`：那枚镜像与端点形参的缺省由
 * `tests/test_frontend_contract.py` 的标量族对拍，「界面这一档与后端不填时同一档」
 * 从此是一条会被读的断言，而不是一句注释。
 */
const mode = ref<ChatMode>(DEFAULT_CHAT_MODE);
/**
 * 提到顶层算一次：`CHAT_MODES` 是常量，写在模板里每渲染一次就新建一份数组，
 * antd 的 `Select` 因此每轮都看到一枚新 prop。与 `frameParser.ts:KNOWN_FRAMES` 同一种写法。
 */
const MODE_OPTIONS = CHAT_MODES.map((value) => ({ value, label: chatModeLabel(value) }));

// 解构而不是留一个 `run` 对象：模板只对**顶层** ref 自动取值，
// 包在普通对象的属性里的 ref 要写 `run.turns.value` 才动，那种写法迟早有一处漏掉 `.value`。
const { turns, draft, running, sessionId, lastQuestion, ask, stop, reset } = useChatRun({
  selectedKbIds: () => [...selectedKbIds.value],
  // 取值函数而不是快照：档位随时会切，发出去的必须是按下发送那一刻的那一枚。
  mode: () => mode.value,
});

const canSend = computed(() => question.value.trim() !== '' && !running.value);

function send(): void {
  const text = question.value;
  if (text.trim() === '' || running.value) {
    return;
  }
  question.value = '';
  ask(text);
}

function onKeydown(event: KeyboardEvent): void {
  // 回车发、Shift+回车换行。IME 组字期间 keydown 也带 Enter，所以判 isComposing——
  // 不判的后果是中文输入「确认候选词」那一下就把半截问题发出去。
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    send();
  }
}

function refill(): void {
  question.value = lastQuestion.value;
}
</script>

<template>
  <div class="chat">
    <PageHeader
      title="问答"
      hint="答案带来源角标；生成失败或降级时会在这条回答上直接标出来，不静默。"
    >
      <template #actions>
        <a-button v-if="turns.length > 0" size="small" @click="reset()">
          开始新一轮
        </a-button>
      </template>
    </PageHeader>

    <div class="chat__panel">
      <div class="chat__scope">
        <div class="chat__scope-label">限定知识库</div>
        <KbPicker v-model="selectedKbIds" />
        <div class="chat__scope-hint">
          不选即在全部可见内容中检索；留空与「选满」不是同一件事——留空由服务端按你的权限决定范围。
          <template v-if="sessionId !== null">
            当前会话 {{ sessionId }}（刷新后本页不续，历史在「历史会话」里读回）。
          </template>
        </div>
      </div>

      <div class="chat__scope">
        <div class="chat__scope-label">本轮链路</div>
        <a-select v-model:value="mode" :options="MODE_OPTIONS" class="chat__mode" />
        <div class="chat__scope-hint">
          这里选的是「这一轮要哪条链」；回答的元信息里显示的是服务端签发的那一枚，以它为准。
          发送之后再改它不影响正在流的这一轮，只决定下一问。
        </div>
      </div>

      <MessageList :turns="turns" :draft="draft" />

      <div v-if="turns.length === 0 && draft === null" class="chat__empty">
        还没有提问。输入一个问题开始。
      </div>
    </div>

    <div class="chat__composer">
      <a-textarea
        v-model:value="question"
        :auto-size="{ minRows: 2, maxRows: 8 }"
        placeholder="要问什么？回车发送，Shift + 回车换行"
        @keydown="onKeydown"
      />
      <div class="chat__composer-actions">
        <a-button
          v-if="!canSend && question.trim() === '' && turns.length > 0"
          size="small"
          type="link"
          @click="refill"
        >
          重复上一问
        </a-button>
        <a-button v-if="running" size="small" danger @click="stop()">停止</a-button>
        <a-button type="primary" :disabled="!canSend" :loading="running" @click="send">
          发送
        </a-button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.chat {
  max-width: 900px;
}

.chat__panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.chat__scope {
  background: #ffffff;
  border: 1px solid #ededed;
  border-radius: 6px;
  padding: 12px 16px;
}

.chat__scope-label {
  font-weight: 500;
  margin-bottom: 8px;
}

.chat__mode {
  width: 160px;
}

.chat__scope-hint {
  margin-top: 8px;
  color: rgba(0, 0, 0, 0.5);
  font-size: 12px;
  line-height: 1.7;
}

.chat__empty {
  color: rgba(0, 0, 0, 0.45);
  font-size: 13px;
  padding: 24px 0;
  text-align: center;
}

.chat__composer {
  position: sticky;
  bottom: 0;
  margin-top: 16px;
  background: #ffffff;
  border: 1px solid #ededed;
  border-radius: 6px;
  padding: 12px;
}

.chat__composer-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 8px;
}
</style>
