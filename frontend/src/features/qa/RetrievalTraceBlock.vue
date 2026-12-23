<!--
  一次问答的**在线归因榜**折叠区：一条答案 → 四档名次（向量召回 / 关键词召回 / 融合后 / 重排后）。
  消费 `GET /v1/qa/messages/{message_id}/trace`（契约见 `docs/api.md` 同名小节，服务层口径在
  `src/kb/services/qanswer/traces.py` 的模块头，跨层那几条在 `rules/http-entry.md`
  「在线归因读端一族」）。这一屏要回答的只有一句话：**「这块内容掉在哪一档」**——
  「答案错而文档其实已经召回」与「文档根本没召回」此前在界面上长得一模一样。

  六件必须写在组件上的事（每一条都对应一段「不这么做就静默说谎」的分支）：

  1. **展开才发请求。** 这张榜是**派生数据**——整张 `qa_retrieval_trace` 清空之后问答链一字不变
     （判据 `tests/test_qa_trace_persistence.py::test_a_clearing_of_the_trace_table_leaves_the_next_turn_untouched`）。
     既然它不影响答案，就不该在「读一场历史」时被顺手预取：一条会话几十条答案，
     预取会把一发请求放大成几十发，而其中绝大多数没人看。失败时不置 `loaded`，
     所以下一次展开自动重试（否则一次网络抖动就把这一格永久钉在错误态）。
  2. **缺档不补空档**：循环只吃响应里的 `stages`，**不吃 `TRACE_STAGES`**。用后者驱动就会凭空
     画出「重排后：0 名」，而那句话的真值是「这一档压根没跑」——补空档就是编造
     （`docs/api.md` 那句「库里缺哪档就没有哪一档」的界面侧翻版）。`TRACE_STAGES` 在本组件里
     只干一件事：判「这一档名在不在后端登记的档位里」，见第 4 条。
  3. **`truncated` 两档话术分开写死，且不抄后端那个宽度常数。** 「被截过」只能说「榜上留了前 N 名，
     之外还有东西」，「没截过」才能说「这一档一共 N 名」——两句话指向不同的旋钮（榜宽 vs 检索候选），
     并成一句就丢了「该动哪个旋钮」这条线索（全局硬规矩 10）。那个 `N` 由 `entries.length` 现算，
     不在界面写第二份 `TRACE_WIDTH`（`rules/web.md`「上限一类数字要按谁抄分三档」的第 1 档：
     生产页面不许抄第二份，抄了就随配置漂，漂了以后界面说的是假话）。
  4. **认不出的档名要有声音，但只许说「这一档不在登记的档位里」。** 那一列是 `VARCHAR` 而不是 ENUM，
     库里若被写入第五个名字，读端**原样交出并排在已知档之后**，而契约明写「判派归界面」。
     所以界面既不能把它折进已知四档（折了就看不到那次库外写入），也不能报错（它是回显读不是异常）。
     `isKnown(TRACE_STAGES, …)` 走的是「∉ 放行集」而不是「=== 某档」，与 `shared/guards.ts` 同一句纪律。
  5. **`request_id` 只显示文本，不做跳转。** 审计轨迹那一枚读端的放行集是 `auditor` / `super_admin`
     （`shared/guards.ts:canReadAudit`，与服务端 `_AUDIT_READER_ROLES` 同值），**与本页不同**：
     画一个箭头过去，普通成员点进去拿到的是一发 403，而「这条榜不归你」（404）与
     「审计面不放行」（403）是两种事实——连成一个入口就是把两档并成一档（规矩 10 同族）。
     真要串，得同批改 `guards.ts` 的放行判定与那一格的禁用态，那是独立一格而不是顺手加个 `RouterLink`。
     `null` 画「未记账」而不是空串：它说的是「这一行落地时还没有那一列」（迁移 0009 之前）。
  6. **五种下场分开渲染**：未展开 / 在读 / 404 读不到 / 其它失败 / 200 但没有榜。
     最后两档尤其不许并——「这一条没有榜」是正常事实（问题行、智能体链、拒答都该是这一档），
     而「读不出来」是故障；把它们画成同一句「无归因数据」，用户就再也分不清该重试还是该收工。
     404 那句不许写成「这条不是你的」：服务端刻意不区分四种事实，替它补回存在性判读就是说谎。

  次序：档按**到达序**（服务端给的序，界面不再排一次）；档内按 `ordinal` 升序，
  `ordinal` **原样显示不 +1**——它既是库里的值也是响应的值，界面上加一会让读者对不上账，
  而这张榜存在的全部意义就是「能对着库里那一行说话」。
-->
<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { isApiError } from '../../api/envelope';
import { TRACE_STAGES, isKnown } from '../../api/enums';
import { readMessageTrace } from '../../api/qaTrace';
import { traceStageLabel } from '../../shared/labels';
import type { TraceReadingBody, TraceStageRow } from '../../api/qaTrace';

/** 失败读数只留三格：文案、后端那枚码、排障用的请求号。 */
interface TraceFailure {
  message: string;
  code: string;
  requestId: string | null;
}

const props = defineProps<{ messageId: number }>();

const expanded = ref(false);
const loading = ref(false);
const loaded = ref(false);
const reading = ref<TraceReadingBody | null>(null);
const failure = ref<TraceFailure | null>(null);
const notFound = ref(false);

function describeFailure(cause: unknown): TraceFailure {
  if (isApiError(cause)) {
    return { message: cause.message, code: cause.code, requestId: cause.requestId };
  }
  // 非 ApiError 一律翻成 `internal_error`：这一族的码有真值源（`docs/api.md`），
  // 界面**无权扩列**，自造一枚码就是把「我这边没接住」写成「服务端回了这一档」。
  return {
    message: cause instanceof Error ? cause.message : String(cause),
    code: 'internal_error',
    requestId: null,
  };
}

async function load(): Promise<void> {
  if (loading.value) {
    return;
  }
  loading.value = true;
  try {
    reading.value = await readMessageTrace(props.messageId);
    loaded.value = true;
    failure.value = null;
    notFound.value = false;
  } catch (cause) {
    failure.value = describeFailure(cause);
    notFound.value = failure.value.code === 'not_found';
    loaded.value = false;
  } finally {
    loading.value = false;
  }
}

function toggle(): void {
  expanded.value = !expanded.value;
  if (expanded.value && !loaded.value) {
    void load();
  }
}

/**
 * 换一条消息就把状态整串丢掉。
 *
 * 今天的父组件在 `v-for` 上按 `message_id` 打 key，所以「同一枚实例换坐标」结构上走不到；
 * 这一发仍然在场，因为**它挡的是将来**：谁把 key 换成别的（或把本组件挪到别处复用），
 * 少了这里就会在切换消息时短暂显示上一名的榜——而那张榜看起来完全合理，没人会怀疑。
 */
watch(
  () => props.messageId,
  () => {
    expanded.value = false;
    loaded.value = false;
    reading.value = null;
    failure.value = null;
    notFound.value = false;
  },
);

const stages = computed<TraceStageRow[]>(() => reading.value?.stages ?? []);
const rowCount = computed(() => stages.value.reduce((sum, stage) => sum + stage.entries.length, 0));
const knownStageCount = computed(
  () => stages.value.filter((stage) => isKnown(TRACE_STAGES, stage.stage)).length,
);

function requestIdText(body: TraceReadingBody): string {
  // 只在 `reading` 在场时调用（模板那一支已经判过），所以这里不必再处理 null 的读数本身。
  return body.request_id === null ? '未记账' : body.request_id;
}

/** 这一档的名字认不认得。认不出的那一档要换色并带一句说明，而不是折进已知四档。 */
function stageIsRegistered(stage: TraceStageRow): boolean {
  return isKnown(TRACE_STAGES, stage.stage);
}

function stageTone(stage: TraceStageRow): string {
  if (!stageIsRegistered(stage)) {
    return 'purple';
  }
  return stage.truncated ? 'orange' : 'blue';
}

/**
 * 榜宽的两句话术。**两句各写各的，不共用模板**：共用就会在最该分开的地方（该调榜宽
 * 还是该调检索）给出同一个答案。`N` 来自手上这一档的行数，不是抄来的常数（头注第 3 条）。
 */
function boardScopeText(stage: TraceStageRow): string {
  const shown = stage.entries.length;
  if (stage.truncated) {
    return `榜上只留前 ${shown} 名，第 ${shown + 1} 名之外还有东西`;
  }
  return `这一档一共 ${shown} 名，没被榜宽截过`;
}
</script>

<template>
  <div class="qa-trace">
    <div class="qa-trace__bar">
      <a-button size="small" type="link" class="qa-trace__toggle" @click="toggle">
        {{ expanded ? '收起归因榜' : '展开归因榜' }}
      </a-button>
      <span v-if="!expanded" class="qa-trace__hint">
        展开才向服务端读这一条的四档名次；榜是派生数据，不影响答案本身。
      </span>
    </div>

    <template v-if="expanded">
      <a-alert
        v-if="notFound"
        type="warning"
        show-icon
        class="qa-trace__notice"
        message="这一条读不到归因榜"
        description="服务端回的是 not_found，它不区分「不存在」「不是你的」「跨租户」「归属被抹平」四种事实——这是刻意的，分开说就等于对外承认哪些编号属于别人。"
      />

      <a-alert
        v-else-if="failure !== null"
        type="error"
        show-icon
        class="qa-trace__notice"
        message="这一格没读出来"
        :description="`${failure.message}（${failure.code}　${failure.requestId ?? '无排障码'}）。`"
      />

      <div v-else-if="loading && !loaded" class="qa-trace__loading">在读归因榜…</div>

      <template v-else-if="reading !== null">
        <div class="qa-trace__meta">
          <span>排障码 {{ requestIdText(reading) }}</span>
          <span>{{ stages.length }} 档 / {{ rowCount }} 行</span>
          <a-button size="small" :loading="loading" @click="load">重读</a-button>
        </div>

        <a-alert
          v-if="stages.length === 0"
          type="info"
          show-icon
          class="qa-trace__notice"
          message="这一条没有可出示的榜"
          description="「没有榜」与「榜是空的」在服务端是同一个形状（200 + 空数组）：问题行、走智能体链的回答、被清空的派生数据都落在这里。要分清是哪一种，看的是这一条的拒答码而不是榜本身。"
        />

        <!-- 上一发 `v-if` 判的是「榜是空的」，这一发不需要 `v-else`：空数组本来就不产出行。
             写 `v-else` 会让它和 `v-for` 同标签并存（Vue 3 里 `v-if` 优先于 `v-for`，
             于是那一句判定拿不到 `stage`，是一发看着能跑、实际靠运气读顺序的形状）。 -->
        <div v-for="stage in stages" :key="stage.stage" class="qa-trace__stage">
          <div class="qa-trace__stage-head">
            <a-tag :color="stageTone(stage)">{{ traceStageLabel(stage.stage) }}</a-tag>
            <span class="qa-trace__stage-raw">{{ stage.stage }}</span>
            <span class="qa-trace__stage-scope">{{ boardScopeText(stage) }}</span>
          </div>
          <a-alert
            v-if="!stageIsRegistered(stage)"
            type="warning"
            show-icon
            class="qa-trace__notice"
            message="这一档不在后端登记的档位里"
            description="那一列是普通字符串而不是枚举，所以库里被写进什么名字，读端就原样交出什么名字并排在已知档之后。界面照名字显示，不折进已知四档，也不当成错误。"
          />
          <ul class="qa-trace__board">
            <li v-for="entry in stage.entries" :key="entry.ordinal" class="qa-trace__entry">
              <span class="qa-trace__rank">名次 {{ entry.ordinal }}</span>
              <span class="qa-trace__chunk">分块 {{ entry.chunk_id }}</span>
              <a-tag v-if="entry.kept" color="green">进了提示词</a-tag>
            </li>
          </ul>
        </div>

        <p v-if="knownStageCount < stages.length" class="qa-trace__foot">
          上面 {{ stages.length - knownStageCount }} 档的名字后端从不产出，多半是库外写入的读数。
        </p>
      </template>
    </template>
  </div>
</template>

<style scoped>
.qa-trace {
  margin-top: 10px;
  border-top: 1px dashed rgba(0, 0, 0, 0.1);
  padding-top: 6px;
}

.qa-trace__bar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.qa-trace__toggle {
  padding-left: 0;
}

.qa-trace__hint,
.qa-trace__meta,
.qa-trace__foot {
  font-size: 12px;
  color: rgba(0, 0, 0, 0.55);
}

.qa-trace__meta {
  display: flex;
  align-items: center;
  gap: 12px;
  margin: 4px 0 10px;
}

.qa-trace__loading {
  font-size: 12px;
  color: rgba(0, 0, 0, 0.45);
  padding: 8px 0;
}

.qa-trace__notice {
  margin: 8px 0;
}

.qa-trace__stage {
  margin-bottom: 12px;
}

.qa-trace__stage-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
}

.qa-trace__stage-raw {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: rgba(0, 0, 0, 0.45);
}

.qa-trace__stage-scope {
  color: rgba(0, 0, 0, 0.55);
}

.qa-trace__board {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
}

.qa-trace__entry {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: rgba(0, 0, 0, 0.65);
}

.qa-trace__rank {
  font-variant-numeric: tabular-nums;
  color: rgba(0, 0, 0, 0.45);
}

.qa-trace__chunk {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.qa-trace__foot {
  margin: 6px 0 0;
}
</style>
