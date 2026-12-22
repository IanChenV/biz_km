// 登录旁路的**安装动作**（唯一一处写 `setDevSeam` / `markDevBypassActive` / `setDevStreamFetch` 的地方）。
//
// 装载条件只有一个：`main.ts` 在 `import.meta.env.DEV` 且 `VITE_DEV_BYPASS_LOGIN === '1'`
// 时动态 import 本模块。两侧任缺其一，本模块就不会被装载，替身数据也就不进包。
// 因此「谁能打开旁路」的判定不住在这里，住在那一句装载条件里。看守它的闸是
// `tests/test_frontend_dev_seam.py`（按调用而不是提及判，并先剥注释）；
// 手工复扫 `grep -rn "setDevSeam\|markDevBypassActive\|setDevStreamFetch" frontend/src`
// 只允许命中四份文件：本文件，以及 `api/client.ts` / `shared/devMode.ts` / `sse/chatStream.ts`
// 各自的声明处。名单与闸的 `_SINGLE_CALL_ACTIONS` 同集，加一枚缝要同时改两处。
//
// 为什么要**预置身份**而不只装缝：路由守卫 `beforeEach` 会 `await refreshWhoami()`，
// 走缝也能拿到同一份 whoami（`fixtures.ts` 里那条应答在）。预置是为了另一种场合——
// 真服务端此刻压根没起。若身份也依赖那一发，「没起后端」就会先长成「你没登录」，
// 把一个运维事实误报成一件用户要做的事。
//
// 两枚缝不是一枚，也不合并（2026-12-22 格 15）：`setDevSeam` 交换的是一次读满的 `{status, envelope}`，
// `setDevStreamFetch` 交换的是一条还在写的字节流。合成一个 `respond()` 就得给「半开」造一个假形状。
//
// 消费的端点：无（它不请求，它只装假应答）。

import { setDevSeam } from '../api/client';
import {
  declareDevGap,
  markDevBypassActive,
} from '../shared/devMode';
import {
  setSessionExpiresAt,
  setWhoami,
  storeCsrfToken,
} from '../shared/session';
import { setDevStreamFetch } from '../sse/chatStream';
import { devSeam } from './fixtures';
import { devStreamFetch } from './streamFixtures';
import { DEV_WHOAMI, SEED_TIME_NEW } from './world';

/** 替身令牌。真值是一枚 256 位随机串的对应物，这里只要「非空」这一格事实。 */
const DEV_CSRF_TOKEN = 'dev-csrf-token-not-a-secret';

export function installDevBypass(): void {
  setDevSeam(devSeam);
  setDevStreamFetch(devStreamFetch);
  markDevBypassActive(true);

  // 三格本机态一起预置，缺一格就有一段界面永远走不到：
  // - 令牌不在 ⇒ 退出按钮只会显示降级话术，「服务端撤销」那一支就没法看；
  // - 到期时刻不在 ⇒ 顶栏那一格恒「未知」；
  // - 身份不在 ⇒ 首帧画「未登录」。
  storeCsrfToken(DEV_CSRF_TOKEN);
  setSessionExpiresAt(SEED_TIME_NEW);
  setWhoami({ ...DEV_WHOAMI });

  // 替身没演到的分支必须发声，否则「点了没反应」会被读成「页面写坏了」。
  // 下面三条是**射程而不是缺陷清单**：流式那一发今天有替身（`dev/streamFixtures.ts`），
  // 演的是后端真发的三种帧；剩下这三格是它刻意不演的，别把它们读成「已验过所以没问题」。
  declareDevGap(
    '流式替身不演 error 帧：首字之后那两支触发（链路失败、预算耗尽）都在真链路深处，' +
      '编不出来。所以离线世界看到的每一轮都是成功轮，而 `onStreamError` 那一支只能靠真栈演。',
  );
  declareDevGap(
    '流式替身不演 ping：`src/kb/api/stream.py` 里 `ping_frame()` 有名字零发射点，' +
      '替身发它就是在演一条后端没有的通路（顶栏那一格 pingCount 在离线世界恒 0）。',
  );
  declareDevGap(
    '流式替身的引用列表恒空、账目三格恒 null：本机没有可指的真块，也没记账。' +
      '所以「展开引用」那一支与降级标记在离线世界到不了。',
  );
  declareDevGap('替身数据不入库：刷新页面即回到种子世界，任何写入都不会留给下一次。');
}
