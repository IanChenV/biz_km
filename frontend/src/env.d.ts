// Vite 环境变量的**声明面**。
//
// 为什么手写而不是靠 `vite/client` 的索引签名：那个签名是 `[key: string]: any`，
// 于是 `import.meta.env.VITE_DEV_BYPASS_LOGIN` 打错一个字也是 any、也编译得过，
// 而拼错旁路开关的症状是「旁路静默失效」——与「这个构建里旁路被关掉了」逐字同形，
// 恰好是本轮最不该有的一种歧义。声明成具名可选字段后，拼错当场红。
//
// 只有 DEV 期读得到值：`import.meta.env.DEV` 在 build 期被静态替换成 false，
// 因此装载旁路那一句连同替身模块一起被 Rollup 摇掉（判据见 `main.ts` 与 `dev/bypass.ts`）。
//
// 消费的端点：无。

/// <reference types="vite/client" />

interface ImportMetaEnv {
  /**
   * 置为 `'1'` 时启用登录旁路与替身世界。
   *
   * 类型是 `string` 而不是 `boolean`——env 只有字符串，`"true"` / `"0"` 这类值一律按未启用处理，
   * 判定只认 `'1'` 这一种写法（多认几种真值写法就会有人写出 `VITE_DEV_BYPASS_LOGIN=false`
   * 却以为开了旁路）。唯一注入点是 `Makefile` 的 `web-dev-bypass`。
   */
  readonly VITE_DEV_BYPASS_LOGIN?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
