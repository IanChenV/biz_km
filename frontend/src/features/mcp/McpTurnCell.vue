<!--
  一栏账（`turn` 或 `probe`）的渲染。**两栏共用同一份**，因为后端交回的是同一个渲染器、
  同一个八键形状——分成两份组件的那一刻起，「两栏说法不一致」就只能靠肉眼比。

  三格是三态而不是两态，界面必须把缺席说出来：
  - `discovered = 0` 是「连上了而远端一枚工具都没报」，`null` 是「这一栏压根没测过」；
    把 null 画成 0 就是把「没做过」说成「做过且结果为空」（全局硬规矩 10）。
  - `unused` 的 `null` / `[]` / `["x"]` 三档分别对应「没比对过 / 全部生效 / 有行落空」。
    `null` 那里**压着两种成因**（这一栏没测过、以及测了但不是 `connected` 所以服务端按 verdict
    把它收窄掉了——见 `services/mcp/reads.py` 模块头口径二），界面无权把它们分开，
    因此只说「未比对」而不说「没有落空的行」。少了 `null` 那一档，一次 `unreachable`
    就会被读成「你的 allowlist 全都生效了」那句假话。
  - `stage` 有**两枚**缺席形状且不许合并：成功行照账交**空串**（读端不擦成 `null`），
    没测过那栏是 `null`。所以这里空串说「（没有失败跳）」而 `null` 说「未测」，
    两者都画成 `—` 就是把「测过且通了」与「这一栏还没发生过」写成同一句话。
-->
<script setup lang="ts">
import { computed } from 'vue';
import type { McpTurnRead } from '../../api/mcp';
import { formatDateTime } from '../../api/time';
import { mcpVerdictLabel } from '../../shared/labels';
import { ageLabel, turnAgeMs } from './useMcpServers';
import { mcpVerdictTone, verdictToneColor } from './verdictTone';

interface Props {
  turn: McpTurnRead;
  /** 快照时刻。相减得「多久以前测的」，用服务端钟而不是浏览器钟。 */
  generatedAt: string | null;
}

const props = defineProps<Props>();

const tone = computed(() => mcpVerdictTone(props.turn.verdict));
const toneColor = computed(() => verdictToneColor(tone.value));
const age = computed(() => ageLabel(turnAgeMs(props.generatedAt, props.turn)));

/** `unused` 三态里「没比对过」与「比对过且没落空」必须两样说法。 */
const unusedText = computed(() => {
  if (props.turn.unused === null) {
    return '未比对';
  }
  if (props.turn.unused.length === 0) {
    return '没有落空的行';
  }
  return props.turn.unused.join('、');
});

/** `null`（这一栏没测过，读端擦不出来）与 `''`（测过且成功，账上就是空串）是两档，分开说。 */
const stageText = computed(() => {
  if (props.turn.stage === null) {
    return '未测';
  }
  return props.turn.stage === '' ? '（没有失败跳）' : props.turn.stage;
});
</script>

<template>
  <div class="mcp-turn">
    <div class="mcp-turn__head">
      <a-tag :color="toneColor">{{ mcpVerdictLabel(turn.verdict) }}</a-tag>
      <span class="mcp-turn__age">{{ age }}</span>
    </div>
    <p class="mcp-turn__at">{{ formatDateTime(turn.at, '没有时刻') }}</p>
    <dl class="mcp-turn__facts">
      <dt>远端报回</dt>
      <dd>{{ turn.discovered === null ? '未测' : `${turn.discovered} 枚` }}</dd>
      <dt>过桥可调</dt>
      <dd>{{ turn.bridged === null ? '未测' : `${turn.bridged} 枚` }}</dd>
      <dt>被闸挡下</dt>
      <dd>{{ turn.denied_count === null ? '未测' : `${turn.denied_count} 枚` }}</dd>
      <dt>那一跳用时</dt>
      <dd>{{ turn.elapsed_ms === null ? '未测' : `${turn.elapsed_ms} ms` }}</dd>
      <dt>落空的放行行</dt>
      <dd>{{ unusedText }}</dd>
      <dt>失败跳</dt>
      <dd>{{ stageText }}</dd>
    </dl>
  </div>
</template>

<style scoped>
.mcp-turn {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.mcp-turn__head {
  display: flex;
  align-items: center;
  gap: 6px;
}

.mcp-turn__age,
.mcp-turn__at {
  margin: 0;
  color: rgba(0, 0, 0, 0.45);
  font-size: 12px;
}

.mcp-turn__facts {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 0 8px;
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 1.7;
}

.mcp-turn__facts dt {
  color: rgba(0, 0, 0, 0.55);
}

.mcp-turn__facts dd {
  margin: 0;
  word-break: break-all;
}
</style>
