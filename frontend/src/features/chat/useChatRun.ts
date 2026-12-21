// 一轮问答的状态机。消费的端点：`POST /v1/chat/stream`（`docs/api.md`「流式问答」）。
//
// 形状由三条事实决定，它们都不是风格偏好：
//
// 1. **本状态机不接会话读端**。`GET /v1/qa-sessions` 与它那枚消息读端自 2026-12-18 就在路由树里
//    （问答历史那一面），所以「刷新后这一页是空的」从今天起是**本界面的取舍**而不是服务端现状：
//    它只攒本轮的 `turns`，不从那两枚读端回填。要说「读不到历史」得指向这一页，不能指向后端。
// 2. **失败有两支**：首字之前是信封（`transportError`），首字之后是 `error` 帧
//    （`streamError`）。两支的话术、处置人、甚至「半截正文要不要留」都不一样，
//    合成一格就再也答不出「这半截是哪一次失败留下的」。
// 3. **`stream_aborted` 那一档要同时渲染标记与正文**：`content` 里是真的已经吐给用户看过的
//    那半截，只画「已中断」会把一次成功的部分回答显示成一次空白失败（规矩 10 的反面）。
//
// 可变性：正在流式的那一格（draft）就地改，落定的格子才复制成不可变对象推入 `turns`。
// 每收一个 delta 就重建整段历史会把长答案变成二次开销，而 draft 从不外泄给列表渲染。

import { computed, reactive, ref, shallowRef, type ComputedRef, type Ref } from 'vue';
import { ApiError } from '../../api/envelope';
import type { ChatMode } from '../../api/enums';
import { streamChat, type ChatRunHandle } from '../../sse/chatStream';
import type {
  DoneFrame,
  MetaFrame,
  StreamErrorFrame,
} from '../../sse/frameParser';

/** 已落定的提问。 */
export interface QuestionTurn {
  kind: 'question';
  key: number;
  text: string;
}

/**
 * 一条回答的全部读数。`done` / `error` 帧 / 中断 / 首字前失败**四种下场共用这一格**，
 * 字段名在流式过程中与落定后完全同名——渲染组件因此只有一种输入，不必为 draft 特判一套。
 * 落定时整份复制，复制品不可变。
 */
export interface AnswerView {
  key: number;
  text: string;
  meta: MetaFrame | null;
  done: DoneFrame | null;
  /** 首字**之后**的失败：`error` 帧，带后端那对 `(code, message)`。 */
  streamError: StreamErrorFrame | null;
  /** 首字**之前**的失败（信封）＋网络断＋帧序列违例。与上一格不合并：处置人不同。 */
  transportError: ApiError | null;
  /** 用户主动停止。与「失败」不是一件事，话术也不同。 */
  aborted: boolean;
  /** 未登记的帧名、未收尾的尾巴。不静默（全局硬规矩 10）。 */
  anomalies: string[];
  pingCount: number;
}

export interface AnswerTurn extends AnswerView {
  kind: 'answer';
}

export type Turn = QuestionTurn | AnswerTurn;

export interface ChatRunOptions {
  /** 送进 `kb_ids` 的选中库。空数组按「不筛」处理，与后端 `tuple(kb_ids or ())` 同义。 */
  selectedKbIds(): number[];
  /**
   * 送进 `mode` 的档位。写成取值函数而不是快照：本 composable 在页面装配时就建好，而档位是
   * 用户随时会切的——传死值等于「发出去的是装配那一刻的档」，与界面上显示的选择不是同一件事。
   * 与 `selectedKbIds` 同一个理由。
   */
  mode(): ChatMode;
}

export interface ChatRun {
  readonly turns: Ref<Turn[]>;
  readonly draft: ComputedRef<AnswerView | null>;
  readonly running: Ref<boolean>;
  readonly sessionId: Ref<number | null>;
  /** 上一问的正文，供「改问一句」回填输入框（不是自动重发）。 */
  readonly lastQuestion: Ref<string>;
  ask(question: string): void;
  stop(): void;
  reset(): void;
}

export function useChatRun(options: ChatRunOptions): ChatRun {
  const turns = ref<Turn[]>([]);
  const running = ref(false);
  const sessionId = ref<number | null>(null);
  const lastQuestion = ref('');
  const draftRef = shallowRef<AnswerView | null>(null);
  let handle: ChatRunHandle | null = null;
  let nextKey = 1;

  /** 每一格（问与答）各自领号，不给它们共用同一个 key。 */
  function takeKey(): number {
    nextKey += 1;
    return nextKey;
  }

  function newDraft(): AnswerView {
    const draft = reactive({
      key: takeKey(),
      text: '',
      meta: null,
      done: null,
      streamError: null,
      transportError: null,
      aborted: false,
      anomalies: [],
      pingCount: 0,
    }) as AnswerView;
    draftRef.value = draft;
    return draft;
  }

  /** 把 draft 复制成不可变的一格推入历史。推完即弃 draft，避免两处渲染同一个对象。 */
  function commit(draft: AnswerView): void {
    const answer: AnswerTurn = Object.freeze({
      kind: 'answer' as const,
      key: draft.key,
      text: draft.text,
      meta: draft.meta,
      done: draft.done,
      streamError: draft.streamError,
      transportError: draft.transportError,
      aborted: draft.aborted,
      anomalies: [...draft.anomalies],
      pingCount: draft.pingCount,
    });
    turns.value = [...turns.value, answer];
    draftRef.value = null;
  }

  function ask(question: string): void {
    if (running.value) {
      return;
    }
    const trimmed = question.trim();
    if (trimmed === '') {
      return;
    }
    const questionTurn: QuestionTurn = Object.freeze({
      kind: 'question' as const,
      key: takeKey(),
      text: trimmed,
    });
    turns.value = [...turns.value, questionTurn];
    lastQuestion.value = trimmed;
    running.value = true;

    const draft = newDraft();
    const kbIds = options.selectedKbIds();
    handle = streamChat(
      {
        question: trimmed,
        sessionId: sessionId.value,
        kbIds: kbIds.length === 0 ? null : kbIds,
        // 每问现取：这一轮发出去的档位以按下发送那一刻的选择为准，不是页面打开时的。
        mode: options.mode(),
      },
      {
        onMeta(frame) {
          draft.meta = frame;
          // 新会话的 id 只在 meta 帧里出现，所以这一发之后续聊才知道接着谁。
          sessionId.value = frame.session_id;
        },
        onDelta(text) {
          draft.text += text;
        },
        onDone(frame) {
          draft.done = frame;
          // 终帧带回的是**服务端落库的那一份正文**，以它为准覆盖流式拼接的结果：
          // 界面显示的与库里存的那句话必须是同一句，否则引用与正文对不上时无从判断是哪一侧错。
          // 两者是否真的会有出入本轮未量，这里的取舍不依赖那个答案。
          if (frame.content !== '') {
            draft.text = frame.content;
          }
        },
        onStreamError(frame) {
          draft.streamError = frame;
        },
        onTransportError(error) {
          draft.transportError = error;
        },
        onPing() {
          draft.pingCount += 1;
        },
        onAnomaly(note) {
          draft.anomalies = [...draft.anomalies, note];
        },
      },
    );

    // 两支都要收尾：`settled` 万一以 reject 结束（判定链在 finally 里再抛），
    // 只挂 fulfilled 支的后果是 `running` 永远为真——发送按钮停在 loading、这一格 draft
    // 也永远不进历史，界面读成「还在想」而实际上这一轮已经死了。
    const finish = (): void => {
      commit(draft);
      running.value = false;
      handle = null;
    };
    void handle.settled.then(finish, finish);
  }

  function stop(): void {
    const draft = draftRef.value;
    if (draft !== null) {
      draft.aborted = true;
    }
    handle?.abort();
  }

  function reset(): void {
    handle?.abort();
    turns.value = [];
    draftRef.value = null;
    sessionId.value = null;
    lastQuestion.value = '';
    running.value = false;
    handle = null;
  }

  // `draft` 是 computed 而不是对象 getter：调用方要能把它解构出来仍然保持响应，
  // 解构一个 getter 求值一次就断了。
  return {
    turns,
    draft: computed(() => draftRef.value),
    running,
    sessionId,
    lastQuestion,
    ask,
    stop,
    reset,
  };
}
