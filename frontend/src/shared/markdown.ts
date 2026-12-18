/**
 * 答案正文的 markdown 渲染：唯一产地。
 *
 * 消费端点：无（纯函数）。被 `features/chat/AnswerDoneBlock.vue` 用在落定后的正文那一格。
 *
 * ## 为什么这里必须有净化器，而不是「marked 转一下就行」
 *
 * marked 对**裸 HTML 是原样透传**的——实测（2026-12-18，marked 15.0.12）
 * `<img src=x onerror="alert(1)">` 进，`<img src="x" onerror="alert(1)">` 出。
 * 它不是「转义」，是「当作内联 HTML 保留」。而答案正文的两个来源都不可信：
 * 用户的问句原样进模型、文档正文原样进模型，模型只是把它们抄回屏幕上一个能执行脚本的地方。
 * 于是「任何能上传文档的账号」都能让一段文本在**管理员**的屏幕上执行——
 * 管理员会话是 cookie 加 localStorage 里那枚 CSRF 令牌（后者在册为「绕开」不是「修好」），
 * XSS 两样都读得到。所以次序是硬的：**marked 解析 → DOMPurify 白名单 → 属性钩子加固**，
 * 少任何一环，`v-html` 就是一个直接的项目级 XSS 注入点。
 *
 * ## 三条会让人想「顺手简化」的取舍，各自挡什么
 *
 * 1. **白名单是显式列的，不用 `USE_PROFILES`**。两者**不能混用**：DOMPurify 里
 *    `USE_PROFILES` 会**覆盖** `ALLOWED_TAGS` / `ALLOWED_ATTR`（不是叠加），
 *    所以「加个 profile 更保险」这句话在这份配置里是假的——写了 profile 就等于把下面这张表作废。
 * 2. **`img` 与 `input` 不在表里**，于是 markdown 的图片语法在这里必然丢内容。
 *    丢法被改成**看得见**：`IMAGE_FALLBACK.image` 把 `![说明](地址)` 渲染成一行
 *    「[图片未渲染：说明]」而不是静默消失。理由不是「图片危险」这一句笼统话，而是两条具体的：
 *    外链图片会让管理员的浏览器带着他的会话去请求**答案里写的任意主机**（一次免费的
 *    访问日志外泄 + IP/ UA 泄漏），而 `<img onerror>` 是 XSS 最经典的载体。
 *    `input` 同族——GFM 任务列表会发 `<input type="checkbox" disabled>`，那是**表单控件**，
 *    而本界面在这一格里不该出现任何可交互表单元素；勾选状态本来也没有后端语义。
 *    代价如实写在这：一条答案真引用了截图，界面只显示一行占位文字。这是**裁决**，不是遗漏。
 * 3. **`href` 只收绝对 http(s)**（`ALLOWED_URI_REGEXP`）。相对链接在 SPA 里会跳到前端路由，
 *    而答案里写 `/v1/documents` 这种串是常事——它应当是一行外链文本，不是一次导航；
 *    `mailto:` / `tel:` 在本产品的答案里没有正当用途。
 *
 * ## 为什么渲染只在落定之后
 *
 * 流式期每个 `delta` 都重解析一遍整段正文：132 块那一通约 500 字符，逐块 parse + sanitize
 * 是 O(帧数 x 全文长度)，且 markdown 的结构（表格、列表）在半截文本上会**反复变形**
 * （`|---|` 未闭合时是一行字，闭合后突然变成表格），比原始文本更难读。
 * 所以流式期保持纯文本插值，落定后一次性换富文本。判定住在调用方（`streaming` 那一格）。
 */

import DOMPurify from 'dompurify';
import { Marked } from 'marked';
import type { RendererObject, Tokens } from 'marked';

/** 只用于图片降级那一行文字——真正转义正文的是 marked 自己。 */
const TEXT_ESCAPES: Readonly<Record<string, string>> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
};

function escapePlainText(value: string): string {
  return value.replace(/[&<>]/g, (char) => TEXT_ESCAPES[char] ?? char);
}

/**
 * markdown 图片语法不进 DOM，折成一行说明文字（取舍与理由见文件头第 2 条）。
 *
 * **写法必须是对象字面量，不能是 `class … extends Renderer` 的实例**——
 * `use()` 装载渲染器覆盖靠 `for (const prop in pack.renderer)` 遍历键名
 * （marked 15.0.12 `lib/marked.cjs` 的 `use` 方法），而 **class 方法是不可枚举的**，
 * 所以传实例时循环体一次都不执行：既不报错，也不覆盖，`use()` 还照样把一份
 * **默认 `_Renderer`** 写回 `defaults.renderer`。实测（2026-12-18，真 Chrome + 本文件打出的包）：
 * 传 `AnswerRenderer` 实例那一版，`![示意图](…)` 出的是默认 `<img>`，被白名单抹掉后
 * 整行连占位文字都不剩（`image_placeholder_text: false`）。
 * 这是本文件第二次为同一格吃否证：第一次是「`new Marked({renderer})` 生效」，
 * 第二次是「换成 `use()` 就生效」——**生效的那第三种写法才是答案**，且它由 `RendererObject`
 * 这个类型名自己说清（marked 交的就是「方法表」，不是「Renderer 子类」）。
 */
const IMAGE_FALLBACK: RendererObject = {
  image(token: Tokens.Image): string {
    const label = token.text.trim() === '' ? token.href : token.text.trim();
    return escapePlainText(`[图片未渲染：${label}]`);
  },
};

/**
 * 富文本里允许存在的标签。缺任何一枚都会让 markdown 的某一族结构**静默降级**成纯文本
 * （DOMPurify 默认 `KEEP_CONTENT: true`，被丢的标签保留其文字——所以坏形状是「内容还在但
 * 结构没了」，正是最难从界面上看出来的一种）。
 *
 * `span` 在场只为包住 marked 的行内 HTML；`sup` / `sub` 在场是因为引用角标与制度文本里的
 * 上下标是真会出现的。
 */
const ALLOWED_TAGS: readonly string[] = [
  'p',
  'br',
  'hr',
  'h1',
  'h2',
  'h3',
  'h4',
  'h5',
  'h6',
  'strong',
  'em',
  'del',
  'ins',
  'blockquote',
  'ul',
  'ol',
  'li',
  'code',
  'pre',
  'span',
  'table',
  'thead',
  'tbody',
  'tr',
  'th',
  'td',
  'a',
  'sup',
  'sub',
];

/**
 * 属性同样显式列。**`align` 是必需的而不是可省的**：实测（marked 15.0.12）表格对齐语法
 * `|:---|` 发的是 `align="left"` 而不是 `style="text-align:..."`，
 * 不收 `align` 会让对齐表静默变成左对齐表。
 * 反过来 `style` / `class` **故意不收**——那是两条 CSS 注入通道，而本仓的样式只有一个产地。
 */
const ALLOWED_ATTR: readonly string[] = [
  'href',
  'title',
  'align',
  'colspan',
  'rowspan',
  'start',
];

/**
 * 只放绝对 http(s)。相对路径与 `mailto:` / `data:` 一起挡，理由见文件头第 3 条。
 *
 * 它交给 `ALLOWED_URI_REGEXP`，而**那一格不是「href 该长什么样」而是「任何属性值该长什么样」**——
 * DOMPurify 的 `_isValidAttribute` 次序是：名字在白名单 → 若属 `URI_SAFE_ATTRIBUTES` 直接放行 →
 * 否则**拿 `IS_ALLOWED_URI` 去匹配属性的值**（`dist/purify.cjs.js` 的 `_isValidAttribute`）。
 * 于是收紧成 `^https?://` 会把**每一个值不是 URL 的属性一起判死**：实测（2026-12-18，真 Chrome，
 * DOMPurify 3.5.1，逐轴 bisect）`align="left"` 在不带该正则时活、带上就死，
 * `colspan` / `rowspan` / `start` 同族（`title` 活着，因为它本来就在 DOMPurify 的 URI-safe 表里）。
 * 修法不是放松那条正则（放松等于放弃第 3 条），而是把这三枚**声明为不带 URL 的属性**：
 * `ADD_URI_SAFE_ATTR`。实测两样同时成立——`align="left"` 回来了，而
 * `href="/rel"` 与 `href="javascript:…"` 仍然被摘干净。
 */
const ALLOWED_URI = /^https?:\/\//i;

/** 值域里压根没有协议的属性名；不声明就会被 `ALLOWED_URI_REGEXP` 当成非法 URL 一起抹掉。 */
const NON_URI_ATTR: readonly string[] = ['align', 'colspan', 'rowspan', 'start'];

/**
 * 装载次序是硬的：**构造不吃 `renderer` 键**（构造后读 `parser.options.renderer` 不是我们给的
 * 东西，2026-12-18 本机现量），**`use()` 吃**——但只吃上面那份对象字面量，不吃 Renderer 子类实例
 * （理由见 `IMAGE_FALLBACK` 那条）。两种写错法的读数**长得一模一样**：marked 出默认 `<img>`，
 * DOMPurify 按白名单把它抹掉，于是图片从「一行占位文字」退化成「整行消失」——不红不响，
 * 界面照绿。所以这一格由 `tests/test_frontend_markdown_gate.py` 按源码结构钉住写法。
 */
const parser = new Marked({ gfm: true, breaks: true });

parser.use({ renderer: IMAGE_FALLBACK });

/**
 * 外链加固。DOMPurify **没有**逐次调用的 `hooks` 参数（配置表里没这一格），
 * 钩子只能挂在实例上——所以这是模块级唯一的一次 `addHook`。
 *
 * `rel="noopener noreferrer"` 不是装饰：`target="_blank"` 之后新页面能拿到
 * `window.opener.location`，把管理后台导航走（tabnabbing）。
 * 属性写两遍是因为历史上「只写 noopener」漏掉 noreferrer 的写法很常见。
 *
 * **幂等**：钩子只做「覆写这两个属性」，重复注册同一条钩子（Vite HMR 会重跑模块）
 * 得到的还是同两个值，所以不判「装过没有」——那种布尔反倒是一份模块级可变状态。
 */
DOMPurify.addHook('afterSanitizeAttributes', (currentNode) => {
  if (currentNode.nodeName !== 'A' || currentNode.getAttribute('href') === null) {
    return;
  }
  currentNode.setAttribute('target', '_blank');
  currentNode.setAttribute('rel', 'noopener noreferrer');
});

/**
 * 一段答案正文 → 可以进 `v-html` 的 HTML 串。
 *
 * 空串进空串出（调用方靠这个分支显示「这一轮没有带回正文」，不要在这里塞占位标签）。
 * 净化器抛错时**不兜**：那是我方 bug 的形状（规矩 21 同族），静默回退成纯文本会把
 * 「净化失败」与「这一轮没有正文」画成同一张脸。
 */
export function renderAnswerHtml(source: string): string {
  if (source === '') {
    return '';
  }
  const dirty = parser.parse(source, { async: false });
  /* 每轮新建数组而不是复用常量：DOMPurify 会把配置存进实例，共享一份可变数组就是跨调用污染。 */
  return DOMPurify.sanitize(dirty, {
    ALLOWED_TAGS: [...ALLOWED_TAGS],
    ALLOWED_ATTR: [...ALLOWED_ATTR],
    ALLOWED_URI_REGEXP: ALLOWED_URI,
    ADD_URI_SAFE_ATTR: [...NON_URI_ATTR],
  });
}
