// 构建面。同源部署是裁决（后端 `src/kb/api/static.py` 挂 dist），因此这里没有 CORS 配置项。
//
// server.proxy 只为开发期存在，它制造一个必须知道的假象：浏览器眼里的 origin 是 5173 而不是
// 后端端口，cookie 的 SameSite 判定与 `__Host-` 前缀语义都跟 dist 直挂那一档不同。
// 所以「dev 档全绿」不构成同源验收，SSE 的时序读数也不能记在 dev 档上（后端那发
// `X-Accel-Buffering: no` 不被本 proxy 认）。口径在 `.claude/rules/web.md`。
import vue from '@vitejs/plugin-vue';
import { AntDesignVueResolver } from 'unplugin-vue-components/resolvers';
import Components from 'unplugin-vue-components/vite';
import { defineConfig } from 'vite';

/** 后端本机地址。只在这里出现一次，改端口不需要翻 proxy 表。 */
const BACKEND_ORIGIN = 'http://127.0.0.1:8000';

/**
 * 转发的顶层前缀，逐个点名而不是通配。
 *
 * 不写 `**` 的理由是静态面：`/assets/*` 与 `/` 必须由 Vite 自己回，否则开发期看不到
 * 「未匹配路由落到 SPA fallback」这一族的真实形状。
 */
const PROXY_PREFIXES: readonly string[] = ['/v1', '/healthz', '/readyz', '/openapi.json'];

function buildProxy(): Record<string, { target: string; changeOrigin: boolean }> {
  const table: Record<string, { target: string; changeOrigin: boolean }> = {};
  for (const prefix of PROXY_PREFIXES) {
    table[prefix] = { target: BACKEND_ORIGIN, changeOrigin: true };
  }
  return table;
}

export default defineConfig({
  // base 必须是 '/'：后端挂在根路径上，任何相对 base 都会让 index.html 里的资源坐标错位。
  base: '/',
  plugins: [
    vue(),
    Components({
      dts: 'components.d.ts',
      resolvers: [
        AntDesignVueResolver({
          // 4.x 是 CSS-in-JS，没有 less 可引；importStyle 保持 false 以免退回去找样式文件。
          importStyle: false,
        }),
      ],
    }),
  ],
  server: {
    port: 5173,
    proxy: buildProxy(),
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    // Vite 默认 es2020；界面只发给自己维护的浏览器，保持默认并让 target 与 tsconfig 同源。
    target: 'es2022',
  },
});
