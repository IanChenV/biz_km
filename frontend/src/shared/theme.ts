// 主题 token 的唯一落点。
//
// ant-design-vue 4.x 是 CSS-in-JS：不引 less，也不写覆盖样式表，改外观只改这一份。
// 业务组件里出现十六进制色值就是漂移的开始。
import type { ThemeConfig } from 'ant-design-vue/es/config-provider/context';

/** 主色：取自知识库产品线的墨蓝，不用组件库默认蓝（默认蓝读起来像模板）。 */
const COLOR_PRIMARY = '#1d3f6e';
const COLOR_LINK = '#2a5b98';

export const theme: ThemeConfig = {
  token: {
    colorPrimary: COLOR_PRIMARY,
    colorLink: COLOR_LINK,
    borderRadius: 4,
    fontSize: 14,
    // 正文以中文为主：默认栈在 Windows 上会落到 YaHei，macOS 上落到 PingFang，够读。
    fontFamily:
      "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif",
  },
  // 组件级 token 名一律现量自 `node_modules/ant-design-vue/es/<组件>/style/index.d.ts`
  // 的 `ComponentToken`，不是 antd（React）那一套，也不是 ant-design-vue 3.x 的 less 变量名。
  // 这一族写错在 4.x 上是**编译期红**（`ThemeConfig` 是精确类型）而不是静默失效，所以别为了
  // 「先跑起来」往 `components` 里塞不认识的键。两处实测的坑：
  // 1. Layout 没有 `siderBg`——侧栏与顶栏共用 `colorBgHeader`（`layout/style/index.js` 两处引用），
  //    想让二者分色不能靠组件 token，得自己在外层容器上给背景。
  // 2. Table 的 `ComponentToken` 是**空接口**，表头底色住在别处，改不了，故这里不写 Table。
  components: {
    Layout: {
      colorBgHeader: '#ffffff',
      colorBgBody: '#f5f6f8',
    },
    Menu: {
      colorItemBg: 'transparent',
      colorItemBgSelected: '#eaf0f8',
      colorItemTextSelected: COLOR_PRIMARY,
    },
  },
};

/** 语义色只在这一处定义，组件里按语义取名而不是按色值。 */
export const semanticColors = {
  ready: '#1a7f4b',
  pending: '#8a6d1f',
  failed: '#a8202a',
  neutral: '#6b7280',
} as const;
