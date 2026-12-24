#!/usr/bin/env node
/**
 * 替身判定档的量具：把 `frontend/src/dev` 的缝在 node 里真跑起来，逐串交回状态码。
 *
 *     node --experimental-strip-types docs/progress/tools/stub-verdicts/stub_verdicts.mjs
 *     KB_STUB_SRC=<某棵树>/frontend/src node --experimental-strip-types <本文件>
 *
 * **为什么要有它**（2026-12-24 格 50）：替身那几道对拍闸全读**源码文本**，于是「数字等于后端」
 * 与「这一支真能走到」是两件事，而后者此前零载体（本轮未接 vitest，也不打算为一枚判定档引入
 * node 工具链进 `make test`）。本件是那一格的**手工档**：真调用 `devSeam.respond(...)`，
 * 把每一枚输入的下场打印出来，并与 `EXPECTED` 对账——对不上退 1。手法与
 * `docs/progress/tools/mutation_probe.py` 同一条：不看「跑完了」看摘要行，把不符当回归。
 *
 * **它在 node 里而不在浏览器里**：`import.meta.env.DEV` 那套装载条件、以及页面怎么画这个信封，
 * 都不在本件射程内。本件只回答「缝交回的是 200 还是 422，`problems` 里有哪几枚字段」。
 *
 * **为什么要把源码拷进临时目录再跑**：`.ts` 的相对 import 在本仓一律不写扩展名，
 * 而 node 的类型剥离要求写全；`.vue` 更没法加载。所以建一档沙箱：只拷 `.ts`，把相对
 * import 补成 `.ts`，再放一枚 `vue` 的桩。桩不是替身——本件不验响应式，只验判定分支，
 * 所以桩里只有 `reactive` 恒等与 `computed` 现取现算两枚（名单按下面 `from 'vue'` 的现量写）。
 *
 * **`KB_STUB_SRC` 是承重的**：改口的两头（翻向前后）必须能用**同一件**量出来，
 * 否则「修之前红」这句话就只能靠会话记忆。指到一棵 `git archive` 出来的树上即可。
 */

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

// 本件住在 `docs/progress/tools/stub-verdicts/`，所以仓根在**上四级**。
const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..', '..', '..');
const SRC = process.env.KB_STUB_SRC ?? path.join(REPO, 'frontend', 'src');
const PACKAGES = ['dev', 'api', 'shared', 'sse'];

/**
 * 每一格：`[方法, 路径, 输入, 期望状态, 期望 problems 字段（按序）]`。
 * 第三格**直写就是查询串**，要带请求体就包一层 `{body: …}`（本仓没有名叫 `body` 的查询参数，
 * 所以这两族不会撞）。
 *
 * **期望里的字段名是 pydantic 的 loc 串而不是字段名**（`query.page_size` / `path.request_id` /
 * `body.name`），且**每一行的期望都抄自后端那一侧的读数**——源在
 * `backend_shapes.py` 的 `CASES`（同名格同期望），不在替身实际交回的东西上。这两件是一件事的两半：
 * 本件读「替身交回什么」，那件读「后端交回什么」，**只有两半都用同一份后端期望，本件的绿才不是
 * 「替身自己跟自己对齐」**。第一版的查询格写裸名、体格写 `['body']`（一枚替身自造的字段名），
 * 于是它拍的是一条根本不存在的口径，而 `features/kb/KbForm.vue` 的键表正按这条口径建过键。
 *
 * 几格**刻意与后端不同形**并逐格写明（其余全同；**不写枚数**——补一格就要改口径，
 * 而这句话本身没有任何闸读）：
 * - `POST /v1/knowledge-bases` 带非对象体（`7`）：后端交三格（连有默认值的两格一起算 missing），
 *   替身把一切非对象体读成 `{}` 因而只交 `body.name`——少报两格，机制在 `fixtures.ts` 的
 *   `bodyShape` 文件头，`hasDefault` 那一档。
 * - `GET /v1/audit?actor_id=0&action=`：后端按签名序交 `[query.action, query.actor_id]`
 *   （串与整数交替声明），替身分两族读、交回整数一族在前——**集合同、次序不同**，理由在
 *   `dev/queryParams.ts` 的模块头。本件因此不拍那一格（后端档拍它）。
 * - 坏 JSON 的偏移按引擎取（V8 从 `SyntaxError.message` 读，JavaScriptCore 退成串尾），
 *   所以 `dev/streamFixtures.ts` 那一档只对齐 `body.` 前缀。
 */
const EXPECTED = [
  // 知识库列表：越界与空串都该 422，缺席才走默认值。
  ['GET', '/v1/knowledge-bases', { page_size: '' }, 422, ['query.page_size']],
  ['GET', '/v1/knowledge-bases', { page_size: '0' }, 422, ['query.page_size']],
  ['GET', '/v1/knowledge-bases', { page_size: '9999' }, 422, ['query.page_size']],
  ['GET', '/v1/knowledge-bases', { page_size: 'abc' }, 422, ['query.page_size']],
  ['GET', '/v1/knowledge-bases', { after_id: '0' }, 422, ['query.after_id']],
  ['GET', '/v1/knowledge-bases', { after_id: '' }, 422, ['query.after_id']],
  ['GET', '/v1/knowledge-bases', {}, 200, []],
  ['GET', '/v1/knowledge-bases', { page_size: '500', after_id: '1' }, 200, []],
  // 一次报全部：两枚同时坏 ⇒ 两条，按声明序（page_size 在前）。
  ['GET', '/v1/knowledge-bases', { page_size: '0', after_id: '-2' }, 422, ['query.page_size', 'query.after_id']],
  // 文档列表：上界 100（不是 500），且 `kb_id` 也在整数坐标表里。
  ['GET', '/v1/documents', { page_size: '0' }, 422, ['query.page_size']],
  ['GET', '/v1/documents', { page_size: '101' }, 422, ['query.page_size']],
  ['GET', '/v1/documents', { kb_id: 'abc' }, 422, ['query.kb_id']],
  ['GET', '/v1/documents', { before_id: '' }, 422, ['query.before_id']],
  // 名册：翻页游标与页大小同族。
  ['GET', '/v1/users', { page_size: 'abc' }, 422, ['query.page_size']],
  ['GET', '/v1/departments', { after_id: '0' }, 422, ['query.after_id']],
  // 问答历史两枚：`after_ordinal` 的下界是 0 而不是 1（后端 `ge=0` 是这一族的破例）。
  ['GET', '/v1/qa-sessions', { before_id: '' }, 422, ['query.before_id']],
  ['GET', '/v1/qa-sessions/1/messages', { after_ordinal: '0' }, 200, []],
  ['GET', '/v1/qa-sessions/1/messages', { after_ordinal: '-1' }, 422, ['query.after_ordinal']],
  ['GET', '/v1/qa-sessions/1/messages', { page_size: '' }, 422, ['query.page_size']],
  // 坐标先判、存在性后判：不存在的会话 + 坏坐标是 422 不是 404。
  ['GET', '/v1/qa-sessions/999999/messages', { page_size: '0' }, 422, ['query.page_size']],
  // 审计：这一支自始就是 422，两枚串过滤器的空串也在同一发里露面。
  ['GET', '/v1/audit', { page_size: '' }, 422, ['query.page_size']],
  ['GET', '/v1/audit', { action: '' }, 422, ['query.action']],
  ['GET', '/v1/audit', { page_size: '0', action: '' }, 422, ['query.page_size', 'query.action']],
  ['GET', '/v1/audit/requests/%20', { page_size: '0' }, 422, ['path.request_id', 'query.page_size']],
  ['GET', '/v1/audit/requests/req-1', { page_size: '501' }, 422, ['query.page_size']],
  ['GET', '/v1/audit/requests/req-1', {}, 200, []],
  // **分派表的越权那一格**（2026-12-24 本件量到的第一发真 bug）：整数坐标必须**认完路径再判**，
  // 否则排在后面的 handler 会被前面那一支替它回答 422。`/v1/ops/metrics` 没有替身，未命中必须
  // 回 `null`（放行到真 fetch）而不是 422；`/v1/mcp/servers` 的签名里没有 `page_size`，
  // 所以它必须 200 而不是拿名册那张表判它。
  ['GET', '/v1/ops/metrics', { page_size: '0' }, null, []],
  ['GET', '/v1/mcp/servers', { page_size: '0' }, 200, []],
  // **路径坐标那一族替身结构性不判**：handler 按 `(\d+)` 认路径，非数字那一段连 handler 都进不去，
  // 于是回 `null`（放行到真 fetch）而真服务端 422 `path.kb_id`（对照格在 `backend_shapes.py` 的
  // 「路径坐标非数字」）。这一行拍的是**在册的形状差**，不是待修——名单在
  // `tests/test_frontend_stub_verdicts.py` 的路径坐标登记表。
  ['GET', '/v1/knowledge-bases/abc', {}, null, []],
];

const LONG_DESCRIPTION = '描'.repeat(1001);
const LONG_NAME = 'n'.repeat(201);
EXPECTED.push(
  // ---- 建库：`{}` 只缺那一枚无默认值的格（后端同期望，`backend_shapes.py` 的「建库 空对象」）。
  ['POST', '/v1/knowledge-bases', {}, 422, ['body.name']],
  ['POST', '/v1/knowledge-bases', { body: { name: LONG_NAME, description: LONG_DESCRIPTION } }, 422,
    ['body.name', 'body.description']],
  ['POST', '/v1/knowledge-bases', { body: { name: '超长描述库', description: LONG_DESCRIPTION } }, 422,
    ['body.description']],
  // 空描述合法（后端只有 max_length 没有 min_length），替身不许演严。
  ['POST', '/v1/knowledge-bases', { body: { name: '空描述库', description: '' } }, 200, []],
  // 标识留空 ⇒ 由 name 派生，**不许**因此报一格（第一版报了 `body.slug`，而那一格的值是串
  // `"undefined"`，它过正则、进世界，于是 DEV 里多出一枚标识叫 `undefined` 的库）。
  ['POST', '/v1/knowledge-bases', { body: { name: '派生标识库' } }, 200, []],
  // ---- 改库：三格全必填，所以 `{}` 就交三条（不是替身自造的那枚裸 `body`）。
  ['PUT', '/v1/knowledge-bases/1', {}, 422, ['body.name', 'body.description', 'body.status']],
  ['PUT', '/v1/knowledge-bases/1', { body: { name: LONG_NAME, description: null, status: 'nope' } }, 422,
    ['body.name', 'body.status']],
  // ---- 授权写端：体校验排在存在性之前（库里那枚文档不存在，仍是 422 不是 404）。
  ['POST', '/v1/documents/1/acl', {}, 422,
    ['body.principal_type', 'body.principal_id', 'body.reason']],
  ['POST', '/v1/documents/1/acl', { body: { principal_type: 'nope', principal_id: null, reason: 7 } }, 422,
    ['body.principal_type', 'body.principal_id', 'body.reason']],
  // `reason` 不是可空格，且只有 1..255 两道界；`principal_id` 是 `Body(gt=0, strict=True)`，
  // 所以 0 与布尔都拒。这五行与 `backend_shapes.py` 的同名格同期望（**都抄后端那一侧**）。
  ['POST', '/v1/documents/1/acl', { body: { principal_type: 'user', principal_id: 1, reason: null } }, 422,
    ['body.reason']],
  ['POST', '/v1/documents/1/acl', { body: { principal_type: 'user', principal_id: 1, reason: '' } }, 422,
    ['body.reason']],
  ['POST', '/v1/documents/1/acl',
    { body: { principal_type: 'user', principal_id: 1, reason: '理'.repeat(256) } }, 422, ['body.reason']],
  ['POST', '/v1/documents/1/acl', { body: { principal_type: 'user', principal_id: 0, reason: '量具' } }, 422,
    ['body.principal_id']],
  ['POST', '/v1/documents/1/acl', { body: { principal_type: 'user', principal_id: true, reason: '量具' } }, 422,
    ['body.principal_id']],
  // ---- 登录：本格之前替身压根不判形状（空体直接 401），于是 `LoginPage.vue` 的三行字段级
  // 提示在 DEV 恒不可达。三格全必填，所以 `{}` 交三条；空白串过形状、倒在凭据上（后端同）。
  ['POST', '/v1/auth/login', {}, 422, ['body.tenant', 'body.username', 'body.password']],
  ['POST', '/v1/auth/login', { body: { tenant: 't', username: '   ', password: '   ' } }, 401, []],
  // 口令填什么都能登进去——那是替身世界的既有裁决（DEV 只有一枚 `DEV_WHOAMI`，喂登录、外壳、
  // 审计三面），后端这一格是 401。拍它 **200** 是把现状钉住而不是认可：改成 401 要先把租户与
  // 用户装进替身世界，那一格在册（见 `fixtures.ts` 的 `respondMisc` 注释）。
  ['POST', '/v1/auth/login', { body: { tenant: 't', username: 'admin', password: 'wrong-pass' } }, 200, []],
);

function buildSandbox() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'kb-stub-verdicts-'));
  const copied = [];
  for (const pkg of PACKAGES) {
    const root = path.join(SRC, pkg);
    if (!fs.existsSync(root)) continue;
    for (const entry of fs.readdirSync(root, { recursive: true })) {
      const rel = String(entry);
      if (!rel.endsWith('.ts')) continue;
      const from = path.join(root, rel);
      const to = path.join(dir, pkg, rel);
      fs.mkdirSync(path.dirname(to), { recursive: true });
      // 相对 import 补上 `.ts`：本仓写法不带扩展名，而 node 的类型剥离按扩展名认文件。
      const text = fs.readFileSync(from, 'utf8').replace(
        /(from\s+')(\.\.?\/[^']+?)(')/g,
        (_all, head, spec, tail) => (spec.endsWith('.ts') ? `${head}${spec}${tail}` : `${head}${spec}.ts${tail}`),
      );
      fs.writeFileSync(to, text);
      copied.push(to);
    }
  }
  // 被拷的四包里从 vue 取运行时符号的只有三处：`shared/devMode.ts` 与 `shared/session.ts`
  // 取 `reactive`，`shared/fieldValue.ts` 取 `computed`（其余是 `type Ref` 一类，剥离后不留痕）。
  // 名单按这三处的现量写：谁将来在射程里点了第四枚，这一份会加载失败并退 2——那是「判据自身
  // 坏了」的形状，不是「替身干净」，所以不能静默补一枚导出把门混过去。
  const shim = path.join(dir, 'node_modules', 'vue');
  fs.mkdirSync(shim, { recursive: true });
  fs.writeFileSync(
    path.join(shim, 'index.mjs'),
    'export const reactive = (x) => x;\n' +
      'export const computed = (getter) => ({ get value() { return getter(); } });\n',
  );
  fs.writeFileSync(
    path.join(shim, 'package.json'),
    '{"name":"vue","version":"0.0.0-shim","type":"module","main":"index.mjs","exports":{".":"./index.mjs"}}\n',
  );
  return { dir, files: copied };
}

const LABEL_MAX = 72;

function clip(text) {
  return text.length <= LABEL_MAX ? text : `${text.slice(0, LABEL_MAX)}…(${text.length} 字符)`;
}

function drive(seam) {
  const rows = [];
  for (const [method, route, input, wantStatus, wantFields] of EXPECTED) {
    const request = Object.hasOwn(input, 'body') ? input : { query: input };
    const response = seam.respond(method, route, request);
    const problems = response?.envelope?.meta?.problems ?? [];
    const fields = problems.map((item) => item.field);
    const status = response === null ? null : response.status;
    const shown = Object.hasOwn(input, 'body') ? input.body : input;
    rows.push({
      // 摘要行要能整行抄进台账，所以长串（描述那一格）截断——截的是打印，不是判定。
      label: `${method} ${route} ${clip(JSON.stringify(shown))}`,
      status,
      fields,
      wantStatus,

      wantFields,
      ok: status === wantStatus && String(fields) === String(wantFields),
    });
  }
  return rows;
}

const sandbox = buildSandbox();
if (sandbox.files.length === 0) {
  console.error(`沙箱里一枚 .ts 都没拷到：${SRC}（判据本身坏了，不是替身干净）`);
  process.exit(2);
}
let seam;
try {
  ({ devSeam: seam } = await import(pathToFileURL(path.join(sandbox.dir, 'dev', 'fixtures.ts')).href));
} catch (error) {
  console.error(`加载替身缝失败：${error.message}`);
  console.error('多半是 node 版本不带类型剥离——按文件头那行加 --experimental-strip-types');
  fs.rmSync(sandbox.dir, { recursive: true, force: true });
  process.exit(2);
}
const rows = drive(seam);
fs.rmSync(sandbox.dir, { recursive: true, force: true });

console.log(`读的树：${SRC}`);
for (const row of rows) {
  console.log(
    `${row.ok ? '一致' : '**不符**'} ${row.label} ⇒ ${row.status ?? '未覆盖（回 null）'} [${row.fields.join(', ')}]` +
      (row.ok ? '' : `  期望 ${row.wantStatus ?? '未覆盖（回 null）'} [${row.wantFields.join(', ')}]`),
  );
}
const drifted = rows.filter((row) => !row.ok);
console.log(`${rows.length} 格，其中与期望不符 ${drifted.length} 格`);
process.exit(drifted.length === 0 ? 0 : 1);
