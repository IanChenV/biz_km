// 开发旁路的**状态那一格**（不是旁路本身）。
//
// 为什么单独一份：旁路的替身数据住在 `dev/` 且只在 DEV 下被动态装载，而外壳要显示那条
// 「数据是替身」的横幅。若外壳直接 import `dev/bypass.ts`，替身数据就跟着进生产包。
// 所以两侧之间只放这一格极小的响应式状态：`dev/bypass.ts` 写，`layout/AppShell.vue` 读。
//
// 生产形状：这里没有任何开关能从运行时打开旁路——`bypassLogin` 只有 `dev/bypass.ts`
// 会写，而那份模块在生产构建里根本不被装载（装载条件见 `main.ts`，判据是
// `import.meta.env.DEV`，它在 build 期被静态替换成 false）。
//
// 消费的端点：无。

import { reactive } from 'vue';

export interface DevModeState {
  /** 登录旁路是否生效。为真时界面上必须有一条肉眼可见的横幅，不许静默。 */
  bypassLogin: boolean;
  /**
   * 替身未演的分支，由 `dev/bypass.ts` 逐条登记。
   *
   * 它登记的是**射程**不是待办：流式那一发自 2026-12-22 起有替身（`dev/streamFixtures.ts`），
   * 这里剩下的是它刻意不演的那几格（`error` 帧、`ping`、引用与账目）。读横幅的人要能分清
   * 「这一格没演」与「这一格演错了」——前者是这句话，后者从来不在这里。
   *
   * 只追加、整表替换，不原地 push——与仓内其余状态同一个不可变口径。
   */
  gaps: string[];
}

export const devModeState = reactive<DevModeState>({
  bypassLogin: false,
  gaps: [],
});

export function isDevBypassActive(): boolean {
  return devModeState.bypassLogin;
}

export function markDevBypassActive(active: boolean): void {
  devModeState.bypassLogin = active;
}

/** 替身没接住的通路要发声，否则「页面空白」会被读成「页面写坏了」。 */
export function declareDevGap(text: string): void {
  if (devModeState.gaps.includes(text)) {
    return;
  }
  devModeState.gaps = [...devModeState.gaps, text];
}
