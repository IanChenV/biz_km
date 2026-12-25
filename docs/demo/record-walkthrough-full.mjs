// 十面连续录屏（一次性人工件）。产物是网页界面的一段连续操作影像，源片落 /tmp，转码后进
// `docs/demo/walkthrough-full.mp4`。本文件不进 `src/`、不进任何门禁射程，也不写断言——
// 它的验收是「人看一眼末帧」，与 `docs/progress/` 那批真浏览器读数同一口径。
//
// 为什么每枚选择器都长这样：`.claude/rules/web-05.md`「真浏览器脚本会先撞上的三枚 DOM 事实」
// 那一批。四条承重事实直接写在这里，是因为这份文件不看那片就跑不通：
//   1. antd-vue 给**两字**中文按钮标签插空格（`登 录` / `发 送` / `退 出`），四字不插
//      （`展开引用` / `探这一台` / `看这一次`）。所以主按钮一律走类名，按文本只走四字串。
//   2. 富文本 `.answer__markdown` 只在**落定后**挂载，流式期只有 `.answer__text`。
//      等前者当「流式中」的判据，会得到两张逐字节相同的画面。
//   3. 取样必须限定作用域：`document.querySelector('.answer__text')` 在第二发会读到上一轮的回合，
//      所以只盯最后一个 `article.answer`。
//   4. 退出条件等落定那一枚，不等首帧——`meta` 帧恒先于任何 delta。
//
// 凭据：口令从 `/tmp/kbp8w-demo-creds` 读（`用户名<TAB>口令` 两行）。**绝不写进本文件**——
// 这个仓是公开的，而 `docs/` 入库。世界配方（栈、端口、租户、知识库）记在对应轮次台账里。

import { createRequire } from 'node:module';
import { copyFileSync, existsSync, mkdirSync } from 'node:fs';
import path from 'node:path';

const require = createRequire('/Users/hugokchen/.local/lib/node_modules/@playwright/mcp/');
const { chromium } = require('playwright');

const BASE = process.env.DEMO_BASE ?? 'http://127.0.0.1:8010';
const CREDS_FILE = process.env.DEMO_CREDS ?? '/tmp/kbp8w-demo-creds';
const TENANT = process.env.DEMO_TENANT ?? 'p8web';
const VIDEO_DIR = process.env.DEMO_VIDEO_DIR ?? '/tmp/pwv-full';
const VIDEO_SIZE = { width: 1440, height: 900 };
// 每一拍之后停多久。录屏是给人看的，1.6s 已经偏快；调它不影响任何判据。
const DWELL = Number(process.env.DEMO_DWELL ?? 1600);
// 两问都用真上游跑：第一问走固定管线（它才写归因榜），第二问切智能体链。
const Q_FIXED = '普通员工的出差住宿标准是多少？';
const Q_AGENT = '部门负责人出差能坐公务舱吗？';
const KB_NAME = '测试企业';

if (!existsSync(CREDS_FILE)) {
  console.error(`读不到凭据件 ${CREDS_FILE}`);
  process.exit(2);
}
mkdirSync(VIDEO_DIR, { recursive: true });
const [adminLine] = (await import('node:fs')).readFileSync(CREDS_FILE, 'utf8').split('\n');
const [USERNAME] = adminLine.split('\t');
const PASSWORD = (adminLine.split('\t')[1] ?? '').trim();
if (!USERNAME || !PASSWORD) {
  console.error('凭据件形状不是「用户名<TAB>口令」');
  process.exit(2);
}

const t0 = Date.now();
const at = () => `${((Date.now() - t0) / 1000).toFixed(1)}s`;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const beatLog = (name, note = '') => console.log(`[${at()}] ${name}${note ? ` — ${note}` : ''}`);

const browser = await chromium.launch();
const context = await browser.newContext({
  viewport: { width: 1440, height: 900 },
  recordVideo: { dir: VIDEO_DIR, size: VIDEO_SIZE },
});
const page = await context.newPage();

// 交回「这一拍有没有等到」而不是静默继续：静默跳过会让一段没拍到某面的片子看起来拍到了。
async function tryBeat(name, fn) {
  try {
    await fn();
    beatLog(name, 'ok');
  } catch (error) {
    beatLog(name, `**未达成** ${String(error).slice(0, 120)}`);
  }
  await sleep(DWELL);
}

const lastAnswer = () => page.locator('article.answer').last();

async function gotoFace(href, anchor, note = '') {
  await page.goto(`${BASE}${href}`, { waitUntil: 'networkidle' });
  if (anchor) await page.locator(anchor).first().waitFor({ timeout: 15000 });
  beatLog(`面 ${href}`, note);
  await sleep(DWELL);
}

// ---------- 1 登录面 ----------
await page.goto(`${BASE}/login`, { waitUntil: 'networkidle' });
await page.locator('.login__card').first().waitFor({ timeout: 15000 });
beatLog('面 /login 已就位（未填表）');
await sleep(DWELL);

await page.fill('.login__card input[autocomplete="organization-name"]', TENANT);
await page.fill('.login__card input[autocomplete="username"]', USERNAME);
await page.fill('.login__card input[autocomplete="current-password"]', PASSWORD);
beatLog('表单三格已填（口令不进画面文本，只在输入框的掩码里）');
await sleep(DWELL);

await page.click('.login__card button.ant-btn-primary');
await page.waitForURL(/\/(chat|$)/, { timeout: 30000 });
beatLog('登录通过，落到问答面');

// ---------- 2 外壳 ----------
await tryBeat('外壳（侧栏 + 顶栏身份）', async () => {
  await page.locator('.shell__name').first().waitFor({ timeout: 15000 });
  await page.locator('.ant-menu-item').first().waitFor({ timeout: 15000 });
});

// ---------- 3 问答面：固定管线 ----------
await tryBeat('问答面·限定知识库', async () => {
  await page.click('.picker__select .ant-select-selector');
  await page
    .locator('.ant-select-dropdown .ant-select-item-option', { hasText: KB_NAME })
    .first()
    .click();
});

await page.locator('.chat__composer textarea').fill(Q_FIXED);
await page.click('.chat__composer-actions button.ant-btn-primary');
beatLog('问答面·已发送（固定管线档）');

await tryBeat('问答面·流式中间态', async () => {
  await lastAnswer().locator('.answer__text').first().waitFor({ timeout: 60000 });
  await page.waitForFunction(
    () => {
      const all = document.querySelectorAll('article.answer');
      const node = all[all.length - 1]?.querySelector('.answer__text');
      return !!node && node.innerText.length > 60;
    },
    null,
    { timeout: 90000 },
  );
});

await tryBeat('问答面·落定（富文本挂载）', async () => {
  await lastAnswer().locator('.answer__markdown').first().waitFor({ timeout: 120000 });
});

await tryBeat('问答面·展开引用', async () => {
  await lastAnswer().locator('.answer__cites button').first().click();
  // 引用列表的根是 `ol.cites`（`features/chat/CitationList.vue`），不是 ul——首通把这条写歪了，
  // 于是「等不到」被 catch 吞掉、日志照样印 ok。按规矩 10 这一格不许静默，所以这里不 catch：
  // 等不到就让 tryBeat 交「未达成」。
  await page.waitForFunction(
    () => {
      const all = document.querySelectorAll('article.answer');
      return (all[all.length - 1]?.querySelectorAll('.cites__item') ?? []).length > 0;
    },
    null,
    { timeout: 15000 },
  );
});

// ---------- 4 问答面：智能体链档 ----------
await tryBeat('问答面·切到智能体链', async () => {
  await page.click('.chat__mode .ant-select-selector');
  await page
    .locator('.ant-select-dropdown .ant-select-item-option', { hasText: '智能体链' })
    .first()
    .click();
  await page.locator('.chat__composer textarea').fill(Q_AGENT);
  await page.click('.chat__composer-actions button.ant-btn-primary');
  await lastAnswer().locator('.answer__markdown').first().waitFor({ timeout: 150000 });
});

// ---------- 5 问答历史 + 6 会话明细 + 10 归因榜 ----------
await gotoFace('/qa-history', '.qa-history__count');
await tryBeat('会话明细（取列表首行）', async () => {
  await page.locator('.qa-history tbody tr a').first().click();
  await page.waitForURL(/\/qa-history\/\d+/, { timeout: 15000 });
  await page.locator('.qa-session').first().waitFor({ timeout: 15000 });
  await page.locator('.qa-trace__toggle').first().waitFor({ timeout: 15000 });
});

await tryBeat('归因榜展开（四档名次）', async () => {
  await page.locator('.qa-trace__toggle').first().click();
  await page.waitForFunction(
    () => document.querySelectorAll('.qa-trace__stage').length >= 4,
    null,
    { timeout: 20000 },
  );
});

// ---------- 7 知识库 ----------
await gotoFace('/kb', '.kb-page');

// ---------- 8 文档列表 + 详情 ----------
await gotoFace('/documents', '.doc-page');
await tryBeat('文档详情', async () => {
  await page.locator('.doc-page tbody tr a').first().click();
  await page.waitForURL(/\/documents\/\d+$/, { timeout: 15000 });
  await page.locator('.doc-detail').first().waitFor({ timeout: 15000 });
});

// ---------- 9 授权面 ----------
await tryBeat('文档授权（从详情页入口进）', async () => {
  // 走 href 而不走文本：`<a>` 里的标签是两字串，antd 会渲染成「授 权」——
  // `has-text("授权")` 在这枚上恒 0 命中（本仓第三次中同一发，见文件头第 1 条）。
  await page.locator('.doc-detail a[href$="/acl"]').first().click();
  await page.waitForURL(/\/acl/, { timeout: 15000 });
  await page.locator('.acl-page').first().waitFor({ timeout: 15000 });
});

// ---------- 10 审计两面 ----------
await gotoFace('/audit', '.audit-page');
await tryBeat('一次请求的轨迹', async () => {
  const row = page.locator('.audit-page tbody tr', { hasText: 'agent_tool_call' }).first();
  await row.locator('button:has-text("看这一次")').click();
  await page.waitForURL(/\/audit\/requests\//, { timeout: 15000 });
  await page.locator('.trail-page').first().waitFor({ timeout: 15000 });
});

// ---------- 11 MCP 管理面：两档探针现点 ----------
await gotoFace('/mcp', '.mcp-page');
await tryBeat('MCP·探这一台（夹具，应当接通）', async () => {
  await page
    .locator('.mcp-page tbody tr', { hasText: 'mcp_demo_child' })
    .locator('button:has-text("探这一台")')
    .click();
  await page.waitForFunction(
    () => !!Array.from(document.querySelectorAll('.mcp-page tbody tr')).find(
      (r) => r.innerText.includes('mcp_demo_child') && r.innerText.includes('已接通'),
    ),
    null,
    { timeout: 60000 },
  );
});
await tryBeat('MCP·探这一台（故意退出非零，应当连不上）', async () => {
  await page
    .locator('.mcp-page tbody tr', { hasText: 'exits non-zero' })
    .locator('button:has-text("探这一台")')
    .click();
  await page.waitForFunction(
    () => !!Array.from(document.querySelectorAll('.mcp-page tbody tr')).find(
      (r) => r.innerText.includes('exits non-zero') && r.innerText.includes('连不上'),
    ),
    null,
    { timeout: 60000 },
  );
});
// 末行在 1440×900 的折线以下（`web-05.md` 第 8 枚），所以这里滚一下而不是换视口。
await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
await sleep(DWELL);

// ---------- 12 退场 ----------
await tryBeat('退出登录', async () => {
  await page.goto(`${BASE}/chat`, { waitUntil: 'networkidle' });
  await page.locator('.shell__header button').filter({ hasText: /退\s*出/ }).first().click();
  await page.waitForURL(/\/login/, { timeout: 20000 });
});

await context.close();
const videoPath = await page.video().path();
const out = '/tmp/kbp8w-full-src.webm';
copyFileSync(videoPath, out);
console.log(`\n源片 ${out}`);
console.log(`时长 ${at()}，视口 ${VIDEO_SIZE.width}x${VIDEO_SIZE.height}`);
console.log(`未复制前的原始路径 ${path.basename(videoPath)}`);
await browser.close();
