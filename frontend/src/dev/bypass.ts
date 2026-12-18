// 登录旁路的**安装动作**（唯一一处写 `setDevSeam` 与 `markDevBypassActive` 的地方）。
//
// 装载条件只有一个：`main.ts` 在 `import.meta.env.DEV` 且 `VITE_DEV_BYPASS_LOGIN === '1'`
// 时动态 import 本模块。两侧任缺其一，本模块就不会被装载，替身数据也就不进包。
// 因此「谁能打开旁路」的判定不住在这里，住在那一句装载条件里。看守它的闸是
// `tests/test_frontend_dev_seam.py`（按调用而不是提及判，并先剥注释）；
// 手工复扫 `grep -rn "setDevSeam\|markDevBypassActive" frontend/src` 只允许命中三份文件：
// 本文件，以及 `api/client.ts` / `shared/devMode.ts` 各自的声明处。
//
// 为什么要**预置身份**而不只装缝：路由守卫 `beforeEach` 会 `await refreshWhoami()`，
// 走缝也能拿到同一份 whoami（`fixtures.ts` 里那条应答在）。预置是为了另一种场合——
// 真服务端此刻压根没起，而缝未命中的通路（流式问答）会打到网络上。若身份也依赖那一发，
// 「没起后端」就会先长成「你没登录」，把一个运维事实误报成一件用户要做的事。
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
import { devSeam } from './fixtures';
import { DEV_WHOAMI, SEED_TIME_NEW } from './world';

/** 替身令牌。真值是一枚 256 位随机串的对应物，这里只要「非空」这一格事实。 */
const DEV_CSRF_TOKEN = 'dev-csrf-token-not-a-secret';

export function installDevBypass(): void {
  setDevSeam(devSeam);
  markDevBypassActive(true);

  // 三格本机态一起预置，缺一格就有一段界面永远走不到：
  // - 令牌不在 ⇒ 退出按钮只会显示降级话术，「服务端撤销」那一支就没法看；
  // - 到期时刻不在 ⇒ 顶栏那一格恒「未知」；
  // - 身份不在 ⇒ 首帧画「未登录」。
  storeCsrfToken(DEV_CSRF_TOKEN);
  setSessionExpiresAt(SEED_TIME_NEW);
  setWhoami({ ...DEV_WHOAMI });

  // 替身没接住的通路必须发声，否则「点了没反应」会被读成「页面写坏了」。
  declareDevGap(
    '流式问答不走替身：POST /v1/chat/stream 有自己的读流通路，不经 api/client.ts 的缝，' +
      '旁路下那一发仍会打到真服务端（没起就是网络错误，那是真实读数）。',
  );
  declareDevGap('替身数据不入库：刷新页面即回到种子世界，任何写入都不会留给下一次。');
}
