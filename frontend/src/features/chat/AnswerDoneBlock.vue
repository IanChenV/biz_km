<!--
  一条回答的渲染。输入是 `AnswerView`（流式过程中与落定后同一形状），
  数据来自 `POST /v1/chat/stream` 的帧（`docs/api.md`「流式问答」）。

  **正文有两支渲染，不是一个开关**：流式期纯文本插值，落定后才走 markdown
  （`shared/markdown.ts`，理由与 XSS 边界在那份文件头）。判定住在 `streaming` 那一格——
  `MessageList.vue` 只给进行中的草稿传 `:streaming="true"`，落定的回合不传，
  所以「历史回合重进页面后还是纯文本」是这根管子的必然形状。
  **`v-html` 只允许出现在本文件这一处**（判据在 `tests/test_frontend_markdown_gate.py`）。

  **四种下场各自成句，不合并**（合并就等于把「谁该去修」抹掉）：
  - `done` → 正文 + 十二格读数 + 引用；
  - `streamError` → 首字之后的失败，带后端 `(code, message)`；
  - `transportError` → 首字之前的信封 / 网络断 / 帧序列违例，带排障码；
  - `aborted` → 用户自己停的，**同时**显示中断标记与已经吐出来的那半截正文。
    只画「已中断」会把一次部分成功的回答显示成一次空白失败。

  半截正文在 `streamError` 那一支也留着——那正是「模型已经说了这些，然后断了」的事实。
-->
<script setup lang="ts">
import { computed, ref } from 'vue';
import { chatModeLabel, refusalLabel } from '../../shared/labels';
import { renderAnswerHtml } from '../../shared/markdown';
import type { AnswerView } from './useChatRun';
import AnswerMetaBlock from './AnswerMetaBlock.vue';
import CitationList from './CitationList.vue';

const props = defineProps<{ answer: AnswerView; streaming?: boolean }>();

const showCitations = ref(false);
const citationCount = computed(() => props.answer.done?.citations.length ?? 0);
const isEmptyStreaming = computed(
  () => props.streaming === true && props.answer.text === '' && props.answer.meta === null,
);
/** 拒答那一档：`done` 带回话术但 `refusal_reason` 非空，正文要显示，但不能读成「有答案」。 */
const refused = computed(
  () => props.answer.done !== null && props.answer.done.refusal_reason !== null,
);
/**
 * 落定后的富文本。流式期恒为 null —— 半截 markdown 的结构会反复变形（未闭合的 `|---|`
 * 先是一行字、闭合后突然成表格），且逐帧重解析整段正文是 O(帧数 x 全文长度)。
 */
const richHtml = computed(() =>
  props.streaming === true || props.answer.text === '' ? null : renderAnswerHtml(props.answer.text),
);
/**
 * 失败回执的下半句按**这一轮到底吐过字没有**分两支。
 *
 * 原来这里是一句无条件的「这一轮已经吐出的正文保留在上面」——而 `stream_error` 完全可以
 * 赶在任何 `delta` 之前到（生成线程起来就失败），那句话当时上面是空的。
 * **它不是措辞问题**：一句说「正文还在」的提示会让用户去滚找一段并不存在的文字，
 * 而这一格真正要传达的是「一个字都没出」。
 */
const streamErrorHint = computed(() => {
  const code = props.answer.streamError?.code ?? '';
  const tail =
    props.answer.text === ''
      ? '这一轮没有吐出任何正文。'
      : '这一轮已经吐出的正文保留在上面。';
  return `错误码 ${code}。${tail}`;
});
</script>

<template>
  <article class="answer">
    <!--
      第一格是本轮**实际走过的链路**，读的是服务端写下的 `meta.chain`——不是页面选择的那一枚 `mode`。
      **今天两者恒等**：`api/chat.py:chat_stream` 把同一个值既交给两条链路的分派又交进这一格，
      而「选了 agent 却没带装配件」那一支是 raise 而不是回落，所以「我要 agent 而它给了 fixed」
      这一发在当前代码里**不可达**，本格今天不构成一条可对账的告警（2026-12-22 现量，
      第一版写成「契约允许的形状」是假话，已改口）。它仍画服务端那一枚的理由有两条：
      ①这一格的权威来自签发方而不是客户端自报；②真出现回落时不必改界面就能看出来。
      另有一格在册未做：`chain` **不落库**（`db/models/qa.py` 零该列），所以刷新后从
      「历史会话」那一面读不回「这一条是谁答的」——本格的读数只在当场可见（属独立一格）。
      认不出的档位原样显示（`shared/labels.ts` 的宽进兜底），不折进最近的一档。
    -->
    <div v-if="answer.meta" class="answer__meta">
      链路 {{ chatModeLabel(answer.meta.chain) }} ·
      会话 {{ answer.meta.session_id }} · 问题行 {{ answer.meta.message_id }} ·
      权限快照版本 {{ answer.meta.acl_version }}
    </div>

    <a-alert v-if="isEmptyStreaming" type="info" message="正在检索并生成…" show-icon />

    <div v-if="refused" class="answer__refusal">
      {{ refusalLabel(answer.done?.refusal_reason ?? null) }}
    </div>

    <div v-if="richHtml !== null" class="answer__markdown" v-html="richHtml" />
    <p v-else-if="answer.text !== ''" class="answer__text">{{ answer.text }}</p>
    <a-typography-text v-else-if="!isEmptyStreaming && !streaming" type="secondary">
      这一轮没有带回正文
    </a-typography-text>

    <a-alert
      v-if="answer.aborted"
      class="answer__note"
      type="warning"
      message="你在答案说完之前停止了这一轮。上面是已经吐出来的部分。"
      show-icon
    />

    <a-alert
      v-if="answer.streamError"
      class="answer__note"
      type="error"
      :message="`生成过程中失败：${answer.streamError.message}`"
      :description="streamErrorHint"
      show-icon
    />

    <a-alert
      v-if="answer.transportError"
      class="answer__note"
      type="error"
      :message="answer.transportError.message"
      :description="`错误码 ${answer.transportError.code} · ${answer.transportError.traceHint}`"
      show-icon
    />

    <ul v-if="answer.anomalies.length > 0" class="answer__anomalies">
      <li v-for="(note, index) in answer.anomalies" :key="index">{{ note }}</li>
    </ul>

    <AnswerMetaBlock v-if="answer.done" :done="answer.done" />

    <div v-if="citationCount > 0" class="answer__cites">
      <a-button size="small" type="link" @click="showCitations = !showCitations">
        {{ showCitations ? '收起' : '展开' }}引用（{{ citationCount }}）
      </a-button>
      <CitationList v-if="showCitations" :citations="answer.done?.citations ?? []" />
    </div>

    <div v-if="answer.pingCount > 0" class="answer__ping">保活帧 {{ answer.pingCount }} 次</div>
  </article>
</template>

<style scoped>
.answer {
  background: #ffffff;
  border: 1px solid #ededed;
  border-radius: 6px;
  padding: 14px 16px;
}

.answer__meta {
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
  margin-bottom: 8px;
}

.answer__text {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  line-height: 1.75;
}

/*
 * 落定后的富文本。**必须带 `:deep()`**：Vue 的 scoped 靠给元素打 `data-v-xxx` 属性实现，
 * 而 `v-html` 注进来的子节点是运行时才存在的，拿不到那个属性——不带 `:deep()` 的这些规则
 * 会**静默不生效**（不报错、不红，只是标题和列表长回浏览器默认样子），正是最难发现的一种坏法。
 *
 * 这里**不写 `white-space: pre-wrap`**：markdown 源里块与块之间本来就有换行，
 * 而 `breaks: true` 已经把行内换行转成了 `<br>`。两个都留着，每个段落之间就会多出一整行空白。
 */
.answer__markdown {
  line-height: 1.75;
  word-break: break-word;
}

.answer__markdown :deep(> :first-child) {
  margin-top: 0;
}

.answer__markdown :deep(> :last-child) {
  margin-bottom: 0;
}

.answer__markdown :deep(p) {
  margin: 0 0 10px;
}

.answer__markdown :deep(h1),
.answer__markdown :deep(h2),
.answer__markdown :deep(h3),
.answer__markdown :deep(h4),
.answer__markdown :deep(h5),
.answer__markdown :deep(h6) {
  font-weight: 600;
  line-height: 1.4;
  margin: 18px 0 8px;
}

.answer__markdown :deep(h1) {
  font-size: 20px;
}

.answer__markdown :deep(h2) {
  font-size: 17px;
}

.answer__markdown :deep(h3),
.answer__markdown :deep(h4),
.answer__markdown :deep(h5),
.answer__markdown :deep(h6) {
  font-size: 15px;
}

.answer__markdown :deep(ul),
.answer__markdown :deep(ol) {
  margin: 0 0 10px;
  padding-left: 22px;
}

.answer__markdown :deep(li) {
  margin: 2px 0;
}

.answer__markdown :deep(li > p) {
  margin: 0;
}

.answer__markdown :deep(code) {
  background: #f5f5f5;
  border-radius: 3px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 13px;
  padding: 1px 5px;
}

.answer__markdown :deep(pre) {
  background: #f5f5f5;
  border-radius: 4px;
  margin: 0 0 10px;
  overflow-x: auto;
  padding: 10px 12px;
}

.answer__markdown :deep(pre code) {
  background: none;
  padding: 0;
}

.answer__markdown :deep(blockquote) {
  border-left: 3px solid #ededed;
  color: rgba(0, 0, 0, 0.6);
  margin: 0 0 10px;
  padding-left: 12px;
}

.answer__markdown :deep(table) {
  border-collapse: collapse;
  margin: 0 0 10px;
}

.answer__markdown :deep(th),
.answer__markdown :deep(td) {
  border: 1px solid #ededed;
  padding: 5px 10px;
}

.answer__markdown :deep(th) {
  background: #fafafa;
  font-weight: 600;
}

.answer__markdown :deep(hr) {
  border: none;
  border-top: 1px solid #ededed;
  margin: 14px 0;
}

.answer__markdown :deep(a) {
  color: #1677ff;
}

.answer__refusal {
  color: #a8202a;
  font-size: 13px;
  margin-bottom: 6px;
}

.answer__note {
  margin-top: 12px;
}

.answer__anomalies {
  margin: 12px 0 0;
  padding-left: 20px;
  color: #8a6d1f;
  font-size: 12px;
}

.answer__cites {
  margin-top: 8px;
}

.answer__ping {
  margin-top: 8px;
  color: rgba(0, 0, 0, 0.35);
  font-size: 12px;
}
</style>
