// 替身世界的**应答表**：把 `client.ts` 的缝翻译成一条条假信封。
//
// 键集不住在这里，住在 `projections.ts`。本文件做的事：判定（哪个路径哪个方法走哪一支）、
// 状态推进（写端改 `world`）、以及把投影塞进信封。分开是有闸读的形状——
// `tests/test_frontend_stub_contract.py` 逐枚构造器对拍 `docs/api.md` 的字段表，
// 并钉「替身目录里每一处 `ok(...)` 的第一参必须是一枚已登记的投影构造器」。
// 于是「替身多给一格」这件事在文本层就不可能：这里压根没有能给出键的地方。
//
// **那道扫描按 `dev/*.ts` 的 glob 派生，不点本文件的名字**（2026-12-22 起，同族的先例是
// 取钟禁令）。所以应答表可以拆（`mcpResponses.ts` / `envelopes.ts` 就是这么来的）而覆盖不减；
// 反过来，谁把扫描改回单文件，就是在给拆出去的每一份模块脱闸。
//
// **查询串上的整数坐标不住在本文件**：每枚端点的区间表在 `queryParams.ts`，读它的机制在
// `queryShape.ts`。本文件只做判定（哪一支）与状态推进，区间是抄件而抄件要有主。
//
// 未命中的路径回 `null`（放行到真 fetch）并登记进 `devModeState.gaps`：
// 「哪几条通路没有替身」必须是可读出来的，否则它会在下一次被读成「页面写坏了」。
//
// 消费的端点（全部是替身，不是真请求）：`GET /v1/whoami`、鉴权两枚、知识库四枚、文档四枚、
// 授权三枚、`GET /v1/jobs/{job_id}`、名册读端两枚、问答历史读端两枚、
// 归因榜读端一枚（那一支住在 `traceResponses.ts`）、审计读端两枚、MCP 管理端两枚。
// 小节名见 `docs/api.md` 的同名章节。

import type { DevRequest, DevResponse, DevSeam } from '../api/client';
import { KB_STATUSES, PRINCIPAL_TYPES } from '../api/enums';
import type { KbStatus } from '../api/enums';
import { declareDevGap } from '../shared/devMode';
import { respondAudit } from './auditResponses';
import { bodyShape } from './bodyShape';
import { fail, invalid, ok } from './envelopes';
import { respondMcp } from './mcpResponses';
import { lastId } from './pageCursor';
import type { Problem } from './queryShape';
import { readInts } from './queryShape';
import {
  DOCUMENTS_LIST_PARAMS,
  KB_LIST_PARAMS,
  QA_MESSAGE_PARAMS,
  QA_SESSION_PARAMS,
  ROSTER_PARAMS,
} from './queryParams';
import { respondQaTrace } from './traceResponses';
import {
  aclListBody,
  aclGrantRow,
  ascPageMeta,
  deleteBody,
  departmentListBody,
  departmentRow,
  descPageMeta,
  docDetailBody,
  docListBody,
  docListRow,
  grantWriteBody,
  jobBody,
  kbDetailBody,
  kbListBody,
  kbListRow,
  kbWriteBody,
  loginBody,
  logoutBody,
  ordinalPageMeta,
  problemEntry,
  qaMessageListBody,
  qaMessageRow,
  qaSessionListBody,
  qaSessionRow,
  uploadBody,
  userListBody,
  userRow,
  whoamiBody,
  type UploadReads,
} from './projections';
import {
  DEV_WHOAMI,
  SEED_TIME_NEW,
  WORLD_DEPARTMENTS,
  WORLD_QA_MESSAGES,
  WORLD_QA_SESSIONS,
  WORLD_USERS,
  world,
  type WorldDocument,
  type WorldJob,
  type WorldKb,
} from './world';

/**
 * 与后端同源的那几枚数，**全部是抄的第二份**——替身在浏览器里读不到 `src/`，只能抄。
 *
 * 抄件与真值的对拍由 `tests/test_frontend_stub_limits.py` 承担：登记表按
 * `(文件, 常量名)` 双向钉住后端那一枚现值，于是**后端改了就红、这里多写一枚没登记的也红、
 * 长度判定处写裸数字还是红**（裸字面量不可能是登记表的一行，所以判据三先逼出名字）。
 *
 * **本文件剩下的这些枚全是「串上界」**——列宽那一族，用在 `createKb` / `updateKb` 上
 * （审计那两枚随 `respondAudit` 一起搬进 `auditResponses.ts`，对拍行同批改了路径）。
 * 查询串上的整数区间（页大小与游标）不住在这里，住在 `queryParams.ts`，
 * 因为那一族还要第二道闸：数字相等不等于「这一处调用配的是这一枚端点」，判据点名在
 * 那份文件的模块头。
 *
 * **别把这些数引出 `dev/` 之外**，页面一律不读它们：上界一类数字在界面侧的正确形状是
 * 「照实发出去，让服务端说 422」。
 */
const UPLOAD_MAX_BYTES = 20 * 1024 * 1024;

/** 建库与改库那两枚串上界加一条描述上界，真值都在 `db/models/content.py` 的列宽上。 */
const KB_NAME_MAX = 200;
const KB_SLUG_MAX = 128;
const KB_DESCRIPTION_MAX = 1000;
/**
 * 登录三格的上界。后端那一侧是 `api/auth.py` 里三枚 `Body(min_length=1, max_length=…)`
 * ——**不是**一枚 pydantic 模型，所以每格的 loc 仍是 `body.<名>` 而顺序是签名序。
 * 三个上界各有独立来源（租户标识与用户名是列宽，口令那枚是请求体止损而不是口令策略），
 * 故登记表里是三行而不是一枚 64 复用两次。下界不立常数：三格都是 `min_length=1`，而
 * `tests/test_frontend_stub_limits.py` 的判据三只扫夹取表达式与 `.length` 与裸数字的比较
 * 两形状，spec 里的 `min: 1` 落在它射程外——那一格靠后端签名同读，不靠闸。
 */
const LOGIN_TENANT_MAX = 64;
const LOGIN_USERNAME_MAX = 64;
const LOGIN_PASSWORD_MAX = 512;
/**
 * 授权理由的上界，真值在 `db/models/acl.py:GRANT_REASON_MAX_LENGTH`。本仓另有几处也是 255
 * （`db/models/audit.py` 的 UA 列宽、`db/models/auth.py` 的哈希列宽），**同值而不同源**，
 * 所以这一枚在登记表里单独一行，不与它们抽成一枚共用常数（口径见
 * `tests/test_frontend_stub_limits.py` 模块头「同值的数一律按源分行」）。
 * 后端在 `api/acl.py` 的 `reason` 上写的是 `Body(min_length=1, max_length=GRANT_REASON_MAX_LENGTH)`
 * ——本格之前替身只判「有没有这格」，于是 256 字的理由在 DEV 写进世界而真服务端 422。
 */
const GRANT_REASON_MAX = 255;
/** 受理层写下的常量，不是从库里读回来的状态（`docs/api.md`「POST /v1/documents」字段表）。 */
const ACCEPTED_VERSION_STATUS = 'parsing';
/** 替身令牌。与 `bypass.ts` 装进去的那一枚必须是同一个串，否则界面会演「本机与服务端不匹配」。 */
const DEV_CSRF_TOKEN = 'dev-csrf-token-not-a-secret';
/** 去重那一支的摘要串：形状与真 sha256 同（64 位十六进制），值本身不承重。 */
const DEV_DEDUP_SHA256 = 'dev00000000000000000000000000000000000000000000000000000000000dedup';

/**
 * **只服务 multipart 表单那一枚 `kb_id`**——查询串上的整数坐标一律走 `readInts`，不再从这里取。
 * 表单那枚不进同一张表是因为它的载体是 `FormData` 而不是 `request.query`，且后端给它的是
 * `Form(gt=0, le=…)` 而非 `Query(...)`；把它塞进整数坐标表会让「谁在拍查询串」这句话失准。
 */
function intOrNull(value: unknown): number | null {
  if (value === undefined || value === null || value === '') {
    return null;
  }
  const parsed = Number(value);
  return Number.isInteger(parsed) ? parsed : null;
}

function bodyOf(request: DevRequest): Record<string, unknown> {
  return typeof request.body === 'object' && request.body !== null
    ? (request.body as Record<string, unknown>)
    : {};
}

/** 纯中文名派生出的摘要串：12 位十六进制，与后端的形状同形（值本身不承重）。 */
function digestSuffix(text: string): string {
  let hash = 0x811c9dc5;
  for (const char of text) {
    hash ^= char.codePointAt(0) ?? 0;
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  return hash.toString(16).padStart(8, '0').repeat(2).slice(0, 12);
}

function deriveSlug(name: string): string {
  const ascii = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
  if (ascii !== '') {
    return ascii.slice(0, KB_SLUG_MAX);
  }
  return `kb-${digestSuffix(name)}`;
}

/** 替身的作业推进：同一枚 id 每读一次走一格，到终态就停（与「轮询到终态即停」互为见证）。 */
const JOB_LADDER: readonly string[] = ['pending', 'running', 'succeeded'];
const TERMINAL: ReadonlySet<string> = new Set(['succeeded', 'failed', 'canceled', 'rejected']);

function advanceJob(base: WorldJob): WorldJob {
  if (TERMINAL.has(base.status)) {
    return base;
  }
  // 这一格是「读到第几发」的计数，不是世界实体，因此就地 +1 而不是整表替换。
  const seen = (world.jobReads.get(base.job_id) ?? 0) + 1;
  world.jobReads.set(base.job_id, seen);
  const status = JOB_LADDER[Math.min(seen - 1, JOB_LADDER.length - 1)] ?? 'pending';
  const done = TERMINAL.has(status);
  if (done && base.document_id !== null) {
    // 内容链走完 ⇒ 详情那一行该看得到状态变了（整表换新数组，不在原行上改）。
    const versionStatus = status === 'succeeded' ? 'ready' : 'failed';
    world.documents = world.documents.map((doc) =>
      doc.document_id === base.document_id ? { ...doc, status: versionStatus } : doc,
    );
  }
  return {
    ...base,
    status,
    attempts: done && status !== 'succeeded' ? base.max_attempts : seen,
    finished_at: done ? SEED_TIME_NEW : null,
  };
}

function respondKnowledgeBases(method: string, path: string, request: DevRequest): DevResponse | null {
  const listMatch = /^\/v1\/knowledge-bases$/.test(path);
  const oneMatch = /^\/v1\/knowledge-bases\/(\d+)$/.exec(path);
  if (listMatch) {
    if (method !== 'GET' && method !== 'POST') {
      return fail(405, 'http_error', '该路径不接受这个方法');
    }
    return method === 'GET' ? listKbs(request) : createKb(request);
  }
  if (oneMatch !== null) {
    const kbId = Number(oneMatch[1]);
    const row = world.kbs.find((item) => item.knowledge_base_id === kbId);
    if (row === undefined) {
      return fail(404, 'not_found', '知识库不存在');
    }
    if (method === 'GET') {
      const documentCount = world.documents.filter(
        (doc) => doc.kb_id === kbId && !world.deletedDocumentIds.has(doc.document_id),
      ).length;
      return ok(kbDetailBody(row, documentCount));
    }
    if (method === 'PUT') {
      return updateKb(row.knowledge_base_id, request);
    }
    return fail(405, 'http_error', '该路径不接受这个方法');
  }
  return null;
}

function listKbs(request: DevRequest): DevResponse {
  // 升序 `after_id`（与文档列表的降序逐字相反）。
  const read = readInts(request.query ?? {}, KB_LIST_PARAMS);
  if (read.issues.length > 0) {
    return invalid([...read.issues]);
  }
  const pageSize = read.required('page_size');
  const afterId = read.value('after_id') ?? 0;
  const sorted = world.kbs
    .filter((row) => row.knowledge_base_id > afterId)
    .sort((a, b) => a.knowledge_base_id - b.knowledge_base_id);
  const page = sorted.slice(0, pageSize);
  const hasMore = sorted.length > pageSize;
  return ok(
    kbListBody(page.map(kbListRow)),
    ascPageMeta(hasMore, lastId(page, (row) => row.knowledge_base_id)),
  );
}

function createKb(request: DevRequest): DevResponse {
  const body = bodyOf(request);
  // 三格按签名序 `[name, slug, description]` 一次判完再交回（`bodyShape` 的两条实测依据）。
  const shape = bodyShape(body, [
    ['name', { kind: 'string', min: 1, max: KB_NAME_MAX }],
    // 后两格各有默认值（`slug` 由 name 派生、`description` 落 null），所以缺席不报。
    ['slug', { kind: 'string', hasDefault: true, allowNull: true, max: KB_SLUG_MAX }],
    ['description', { kind: 'string', hasDefault: true, allowNull: true, max: KB_DESCRIPTION_MAX }],
  ]);
  if (shape.length > 0) {
    return invalid(shape);
  }
  const name = String(body.name).trim();
  if (name === '') {
    // 全空白名（长度够、trim 后空）在后端走的是**不带 meta 的服务层形状**：实测
    // `{"name":"   "}` ⇒ 422 且零 `problems`。这里仍报 problems 是为了让界面那一格在 DEV
    // 看得见——与下面 `slug` 同族，登记为**演形差**（field 名同、码不同族，见 `web-02.md` 第 3 格）。
    return invalid([problemEntry('body.name', 'blank_after_trim')]);
  }
  // **缺席与显式 `null` 两档都要认**：都走「留空 ⇒ 由 name 派生」。只认 `null` 会让缺席那一档
  // 落到 `String(undefined)` 得到串 `"undefined"`，而它恰好**过**下面那条正则（全小写字母），
  // 于是「没填标识」会建成一枚标识就叫 `undefined` 的库。本格把 `createKb` 重写成一趟
  // `bodyShape` 时一度写成只认 `null`，是 `stub_verdicts.mjs` 那通读数把它暴露出来的
  // （`{}` 交回 `[body.slug, body.description]` 两格而两侧后端都不交）——修法不是把那两格
  // 的期望抄成实际值，而是补上 `hasDefault` 这一档，见上面的声明形状注释。
  const givenSlug = body.slug === undefined || body.slug === null ? '' : String(body.slug).trim();
  if (givenSlug !== '' && !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(givenSlug)) {
    // 已知一格**形状**不同形（field 名同、码不同族）：真服务端对 `slug` 的字符集判定住在**服务层**，
    // 那一档出的是具体那一句话而**不带 `meta`**（`docs/api.md`「POST /v1/knowledge-bases」的
    // `validation_failed` 行），pydantic 侧只判「非串 / 超 128 字 / 缺格」。替身在此报 422 + problems
    // 是为了让界面那段「标识不合规」的提示在 DEV 看得见——登记为**演严**，不是对齐。
    return invalid([problemEntry('body.slug', 'pattern')]);
  }
  // 判定次序照后端：**body 校验先于任何库读**，所以「描述超长 + 标识已被占用」在后端是 422 不是
  // 409——这一条由上面那一趟 `bodyShape` 兜住（它排在 slug 冲突之前），不再单列一格描述的长度判定。
  const slug = givenSlug === '' ? deriveSlug(name) : givenSlug;
  const hit = world.kbs.find((row) => row.slug === slug);
  if (hit !== undefined) {
    // 同名 ⇒ 重放，走 `already`；异名 ⇒ 409 `conflict`，且 message 里给的是**被占用的那个标识**。
    if (hit.name === name) {
      return ok(kbWriteBody('already', hit));
    }
    return fail(409, 'conflict', `标识「${slug}」已被占用`);
  }
  const created: WorldKb = {
    knowledge_base_id: Math.max(0, ...world.kbs.map((row) => row.knowledge_base_id)) + 1,
    name,
    slug,
    status: 'active',
    description: body.description === undefined || body.description === null ? null : String(body.description),
  };
  world.kbs = [...world.kbs, created];
  return ok(kbWriteBody('created', created));
}

function updateKb(kbId: number, request: DevRequest): DevResponse {
  const body = bodyOf(request);
  // 三格全必填：少一格真后端是 422，替身跟着报 422，才挡得住「界面忘了带 description」这种写法。
  // 签名序 `[name, description, status]` 与「一次交回全部」都是实测（见 `bodyShape` 的文件头），
  // 所以这里**没有**「先判在场、再判长度、再判值域」的三段早退——那会把三条压成一条。
  // `description` 的 `null` 合法而 `status` 的 `null` 不合法，两档都是量出来的不是推的。
  const shape = bodyShape(body, [
    ['name', { kind: 'string', min: 1, max: KB_NAME_MAX }],
    ['description', { kind: 'string', allowNull: true, max: KB_DESCRIPTION_MAX }],
    // `status` 是**枚举形状**的 pydantic 字段：实测 `'nope'`、`7`、`null` 三档都是 422 `body.status`
    // 且从不到服务层，而替身原先只判「是不是串」——那是**演宽**，一次拼错的状态在 DEV 会走成 200。
    // 值域只有一枚来源 `api/enums.ts:KB_STATUSES`（它与后端枚举由 `tests/test_frontend_contract.py`
    // 对拍），这里不再抄第二份名单。
    ['status', { kind: 'enum', values: KB_STATUSES }],
  ]);
  if (shape.length > 0) {
    return invalid(shape);
  }
  // 形状判定全排在库读之前——「描述超长 + 库不存在」在后端是 422 不是 404。
  const name = String(body.name).trim();
  const description = body.description === null ? null : String(body.description);
  // 这枚断言不是「也许对」：上面那一趟 `bodyShape` 的枚举档是走到这里的唯一出口（值域只有一枚来源
  // `KB_STATUSES`），所以不在此重写一次 `find`——重写就是第二个真值来源，且它坏了会静默。
  const status = body.status as KbStatus;
  const row = world.kbs.find((item) => item.knowledge_base_id === kbId);
  if (row === undefined) {
    return fail(404, 'not_found', '知识库不存在');
  }
  if (row.name === name && row.description === description && row.status === status) {
    return ok(kbWriteBody('unchanged', row));
  }
  const updated: WorldKb = { ...row, name, description, status };
  world.kbs = world.kbs.map((item) => (item.knowledge_base_id === kbId ? updated : item));
  return ok(kbWriteBody('updated', updated));
}

function respondDocuments(method: string, path: string, request: DevRequest): DevResponse | null {
  if (/^\/v1\/documents$/.test(path)) {
    return method === 'GET' ? listDocs(request) : uploadDoc(request);
  }
  const one = /^\/v1\/documents\/(\d+)$/.exec(path);
  if (one !== null) {
    const docId = Number(one[1]);
    const row = world.documents.find((doc) => doc.document_id === docId);
    // 软删后的详情读不到，与列表里「还在」是同一次删除的两面。
    if (row === undefined || world.deletedDocumentIds.has(docId)) {
      return fail(404, 'not_found', '文档不存在');
    }
    if (method === 'GET') {
      return ok(docDetailBody(row));
    }
    if (method === 'DELETE') {
      return deleteDoc(docId);
    }
    return fail(405, 'http_error', '该路径不接受这个方法');
  }
  return null;
}

function listDocs(request: DevRequest): DevResponse {
  const read = readInts(request.query ?? {}, DOCUMENTS_LIST_PARAMS);
  if (read.issues.length > 0) {
    return invalid([...read.issues]);
  }
  const pageSize = read.required('page_size');
  const kbId = read.value('kb_id');
  const beforeId = read.value('before_id');
  const pool = world.documents
    .filter((doc) => !world.deletedDocumentIds.has(doc.document_id))
    // 跨租户与不存在同回空页（不可枚举），所以这里也不区分「库不存在」。
    .filter((doc) => kbId === null || doc.kb_id === kbId)
    .filter((doc) => beforeId === null || doc.document_id < beforeId)
    .sort((a, b) => b.document_id - a.document_id);
  const page = pool.slice(0, pageSize);
  const hasMore = pool.length > pageSize;
  return ok(
    docListBody(page.map(docListRow)),
    // 末页也给游标（照它再发一发拿到的是空页），只有空页才 null。
    descPageMeta(hasMore, lastId(page, (doc) => doc.document_id)),
  );
}

function uploadDoc(request: DevRequest): DevResponse {
  // 体不是 multipart（`request.form` 缺席）在后端**也是** 422 + `meta.problems`，交回的是
  // `body.file` 与 `body.kb_id` 两枚 `Field required`（2026-12-24 实测，判据
  // `docs/progress/tools/stub-verdicts/backend_shapes.py`）。原先这里回的是「不带 meta 的一句话」
  // ——那是 `docs/api.md`「POST /v1/documents」里 **400 `http_error`** 那一档的形状（multipart
  // 部件超限，由 starlette 抛），把它用在形状校验失败上等于把两档码混成一条（规矩 10）。
  const form = request.form ?? new FormData();
  const kbId = intOrNull(form.get('kb_id'));
  const file = form.get('file');
  // 两枚一起收集、按后端声明序（`file` 在 `kb_id` 之前）：早退写法会把第二枚藏掉。
  // 「先攒一批再判长度」交不回别的东西，所以两枚条件各自钉成别名常量——`vue-tsc` 认这种
  // 别名收窄（2026-12-24 格 49 首跑前端构建量到：写成 push 进数组再 `shape.length > 0` 时，
  // 下面的 `file.size` 全族报「possibly null / 不在 FormDataEntryValue 上」）。
  const missingFile = !(file instanceof File);
  const badKbId = kbId === null || kbId <= 0;
  if (missingFile || badKbId) {
    const shape: Problem[] = [];
    if (missingFile) {
      shape.push(problemEntry('body.file', 'missing'));
    }
    if (badKbId) {
      shape.push(problemEntry('body.kb_id', 'not_a_positive_integer'));
    }
    return invalid(shape);
  }
  const kb = world.kbs.find((row) => row.knowledge_base_id === kbId);
  if (kb === undefined) {
    return fail(404, 'not_found', '知识库不存在');
  }
  if (kb.status === 'archived') {
    // 码是 `state_conflict` 而不是知识库那一族的 `conflict`——两族 409 的处置不同，不许互相顶替。
    return fail(409, 'state_conflict', `知识库当前状态为 ${kb.status}，不接受新上传`);
  }
  // 两道 413 只有第二道能从浏览器这侧造出来（第一道读的是 Content-Length 预检）。
  if (file.size > UPLOAD_MAX_BYTES) {
    return fail(413, 'payload_too_large', `文件超过上传上限 ${UPLOAD_MAX_BYTES} 字节`);
  }
  if (file.size === 0) {
    return fail(422, 'empty_parse_result', '文件没有可解析的正文');
  }
  const ext = (/\.([a-z0-9]+)$/i.exec(file.name)?.[1] ?? '').toLowerCase();
  if (!['md', 'txt', 'docx', 'pdf', 'markdown'].includes(ext)) {
    return fail(415, 'unsupported_format', '三条证据给不出可解析的格式');
  }
  const mimeType = file.type === '' ? 'text/plain' : file.type;
  // 文件名含 dedup 视为「同库同字节」，用来演去重那一支（真判据是 sha256，替身没有摘要可用）。
  if (file.name.toLowerCase().includes('dedup')) {
    return ok(
      uploadBody(
        {
          document_id: null,
          version_id: null,
          version_no: null,
          status: null,
          file_sha256: DEV_DEDUP_SHA256,
          size_bytes: file.size,
          mime_type: mimeType,
          job_id: null,
        },
        true,
      ),
    );
  }
  const documentId = Math.max(50, ...world.documents.map((doc) => doc.document_id)) + 1;
  const jobId = Math.max(700, ...world.jobs.map((job) => job.job_id)) + 1;
  const created: WorldDocument = {
    document_id: documentId,
    kb_id: kbId,
    title: file.name,
    file_name: file.name,
    mime_type: mimeType,
    size_bytes: file.size,
    file_sha256: `dev${String(file.size).padStart(61, '0')}`,
    source: 'upload',
    acl_level: 'private',
    status: ACCEPTED_VERSION_STATUS,
    version_no: 1,
    current_version_id: 9000 + documentId,
    created_at: SEED_TIME_NEW,
    updated_at: SEED_TIME_NEW,
  };
  const reads: UploadReads = {
    document_id: documentId,
    version_id: created.current_version_id,
    version_no: created.version_no,
    // 受理写下的常量，不是回读：页面若拿它当「已经解析完」就是在读一个不存在的事实。
    status: ACCEPTED_VERSION_STATUS,
    file_sha256: created.file_sha256 ?? '',
    size_bytes: file.size,
    mime_type: created.mime_type ?? 'application/octet-stream',
    job_id: jobId,
  };
  world.documents = [created, ...world.documents];
  world.jobs = [
    ...world.jobs,
    {
      job_id: jobId,
      kind: 'parse',
      status: 'pending',
      attempts: 0,
      max_attempts: 3,
      run_after: null,
      finished_at: null,
      document_id: documentId,
      version_id: created.current_version_id,
    },
  ];
  return ok(uploadBody(reads, false));
}

function deleteDoc(docId: number): DevResponse {
  if (world.deletedDocumentIds.has(docId)) {
    // 再删一次仍是 200，靠 `already_applied` 分支，不是靠状态码。
    return ok(deleteBody(docId, SEED_TIME_NEW, true, 0));
  }
  world.deletedDocumentIds = new Set([...world.deletedDocumentIds, docId]);
  return ok(deleteBody(docId, SEED_TIME_NEW, false, 1));
}

function respondAcl(method: string, path: string, request: DevRequest): DevResponse | null {
  const collection = /^\/v1\/documents\/(\d+)\/acl$/.exec(path);
  const single = /^\/v1\/documents\/(\d+)\/acl\/(\d+)$/.exec(path);
  if (collection !== null) {
    const docId = Number(collection[1]);
    // **形状先判、存在性后判**，但只对写侧：后端在文档不存在时对空体仍回 422（2026-12-24 实测），
    // 于是「404」说的是「这条读得到」而不是「这个 id 存在」。读侧反过来——GET 的 404 先走，
    // 因为它没有体可判。原先这一支把 404 排在最前，替身因此演不出那枚预言机纪律。
    if (method === 'POST') {
      const shape = grantShape(request);
      if (shape.length > 0) {
        return invalid(shape);
      }
    }
    if (world.deletedDocumentIds.has(docId) || !world.documents.some((doc) => doc.document_id === docId)) {
      return fail(404, 'not_found', '文档不存在');
    }
    if (method === 'GET') {
      return ok(
        aclListBody(
          world.grants
            .filter((row) => row.document_id === docId)
            .map(aclGrantRow),
        ),
      );
    }
    if (method === 'POST') {
      return addGrant(docId, request);
    }
    return fail(405, 'http_error', '该路径不接受这个方法');
  }
  if (single !== null && method === 'DELETE') {
    return revokeGrant(Number(single[2]));
  }
  return null;
}

/**
 * 加授权那一跳的三格形状，**逐格交回**并带 loc 全名（`body.principal_type` …）。
 *
 * 签名序 `principal_type` → `principal_id` → `reason`。三条实测形状决定了这里的写法（判据
 * `docs/progress/tools/stub-verdicts/backend_shapes.py`）：**非对象体交三枚 `Field required`**
 * 而不是单独一枚 `body`；三格**同时**坏时交回的是三条而不是一条；`principal_type` 是字面量联合，
 * 于是 `null` / `5` / `'nope'` 三档都在 pydantic 期就 422 `body.principal_type`。替身原先只判
 * 「是不是空串」，所以 `'user '`（带尾空格）这类脏值在 DEV 会写进世界而真服务端 422——那是**演宽**。
 * 值域只有一枚来源 `api/enums.ts:PRINCIPAL_TYPES`（与后端枚举由 `tests/test_frontend_contract.py` 对拍）。
 */
function grantShape(request: DevRequest): Problem[] {
  return bodyShape(bodyOf(request), [
    ['principal_type', { kind: 'enum', values: PRINCIPAL_TYPES }],
    // 后端在各档里**怎么用**这枚 id 不在这一跳的射程里，这里只挡形状那一档：`Body(gt=0, strict=True)`
    // ⇒ 布尔与数字串都拒（`typeof` 那一判已经挡住），0 与负数由下面的 `min` 挡。
    ['principal_id', { kind: 'int', min: 1 }],
    // `reason` **不是可空格**：实测 `null` 交 `body.reason | Input should be a valid string`。
    // 前一版写 `allowNull: true` 是把它当成 `description` 那一族了（那是 200），方向是演宽。
    ['reason', { kind: 'string', min: 1, max: GRANT_REASON_MAX }],
  ]);
}

function addGrant(docId: number, request: DevRequest): DevResponse {
  const body = bodyOf(request);
  const type = String(body.principal_type);
  const ref = String(body.principal_id);
  // 三格的形状与值域已由 `grantShape` 判过（调用点在 `respondAcl` 里排在 404 之前）。
  const exists = world.grants.find((row) => row.document_id === docId && row.principal_type === type);
  if (exists !== undefined) {
    return ok(grantWriteBody('already', exists.grant_id, null));
  }
  const grant = {
    grant_id: Math.max(900, ...world.grants.map((row) => row.grant_id)) + 1,
    document_id: docId,
    principal_type: type,
    // `everyone` 的 ref 是占位符 `*`，不是 id——它是这一族唯一的非数字 principal_ref。
    principal_ref: type === 'everyone' ? '*' : ref,
    // 到这里 `reason` 必然是一枚 1..255 字的串（`grantShape` 判过），所以不再兜 null。
    // 库那一侧仍可空（`db/models/acl.py` 的列是 `String(255)` 可空），那是**读端**的形状，
    // 与本跳的写端判据不同一件事——种子世界 `world.ts` 里就留着一行 `reason: null`。
    reason: String(body.reason),
  };
  world.grants = [...world.grants, grant];
  return ok(grantWriteBody('created', grant.grant_id, 4200 + grant.grant_id));
}

function revokeGrant(grantId: number): DevResponse {
  const hit = world.grants.find((row) => row.grant_id === grantId);
  if (hit === undefined) {
    // 不存在（含跨文档同 id）也是 200 + `absent`，不是 404；`grant_id` 回 null 而不是回显入参。
    return ok(grantWriteBody('absent', null, null));
  }
  world.grants = world.grants.filter((row) => row.grant_id !== grantId);
  // 撤成功是 `revoked`，不是 `created`——这两枚都在合法值域里，所以只有分支判据挡得住写串。
  return ok(grantWriteBody('revoked', grantId, 5200 + grantId));
}

function respondRoster(method: string, path: string, request: DevRequest): DevResponse | null {
  // **路径先认，坐标后判**——次序反了会让这一支替后面每一支 handler 回答 422：本仓的分派表是
  // first-match，而 `readInts` 只看 query 不看路径。2026-12-24 用
  // `docs/progress/tools/stub-verdicts/stub_verdicts.mjs` 真跑替身缝量到，那一格是
  // `GET /v1/audit?page_size=0&action=`：拿到的是名册表判出的 `[page_size]` 一条，
  // 而审计那一支的两条（`page_size` + `action`）根本没被执行。未覆盖的 GET 同理会被打回 422
  // 而不是放行到真 fetch。末段 `return null` 因此是走不到的防守支，留着是为了让分派表可读。
  if (method !== 'GET' || (path !== '/v1/users' && path !== '/v1/departments')) {
    return null;
  }
  // 这两枚此前抄的是 50/200，而 `src/kb/api/roster.py` 声明的是 100/500——
  // `tests/test_frontend_stub_limits.py` 立闸当天量到的第一发漂移：默认值不一致会让
  // 「不填 page_size」在 DEV 拿到 50 行、真后端拿到 100 行，而两边都是绿的。
  const read = readInts(request.query ?? {}, ROSTER_PARAMS);
  if (read.issues.length > 0) {
    return invalid([...read.issues]);
  }
  const pageSize = read.required('page_size');
  const afterId = read.value('after_id') ?? 0;
  // 名册本轮**只有读端**（界面侧没有写通路，后端也没有部门改写/删除端点），
  // 所以这里直接投影常量而不是可变世界——可变的那一份会暗示「这里能改」，而那正是本轮没有的事。
  if (path === '/v1/users') {
    const sorted = WORLD_USERS
      .filter((row) => row.user_id > afterId)
      .sort((a, b) => a.user_id - b.user_id);
    const page = sorted.slice(0, pageSize);
    const hasMore = sorted.length > pageSize;
    return ok(
      userListBody(page.map(userRow)),
      ascPageMeta(hasMore, lastId(page, (row) => row.user_id)),
    );
  }
  if (path === '/v1/departments') {
    const sorted = WORLD_DEPARTMENTS
      .filter((row) => row.department_id > afterId)
      .sort((a, b) => a.department_id - b.department_id);
    const page = sorted.slice(0, pageSize);
    const hasMore = sorted.length > pageSize;
    return ok(
      departmentListBody(page.map(departmentRow)),
      ascPageMeta(hasMore, lastId(page, (row) => row.department_id)),
    );
  }
  return null;
}

/**
 * 问答历史两枚读端。**只读**：没有写分支，因为后端本轮交付的就是两枚 GET。
 *
 * 游标方向两处不同形，所以分成两支而不是抽一个通用分页器（`rules/web.md` 游标那一格）：
 * 会话按 `session_id` 降序吃 `before_id`，消息按 `ordinal` 升序吃 `after_ordinal`。
 */
function respondQaHistory(method: string, path: string, request: DevRequest): DevResponse | null {
  if (method !== 'GET') {
    return null;
  }
  // 两枚端点各自一张表：`page_size` 同值，但第二枚坐标一枚是 `before_id`（下界 1）、
  // 一枚是 `after_ordinal`（下界 0），共用一张表就会把 0 那格演成 422。
  if (path === '/v1/qa-sessions') {
    const read = readInts(request.query ?? {}, QA_SESSION_PARAMS);
    if (read.issues.length > 0) {
      return invalid([...read.issues]);
    }
    const pageSize = read.required('page_size');
    const beforeId = read.value('before_id');
    const pool = WORLD_QA_SESSIONS.filter(
      (row) => beforeId === null || row.session_id < beforeId,
    ).sort((a, b) => b.session_id - a.session_id);
    const page = pool.slice(0, pageSize);
    return ok(
      qaSessionListBody(page.map(qaSessionRow)),
      descPageMeta(pool.length > pageSize, lastId(page, (row) => row.session_id)),
    );
  }
  const messages = /^\/v1\/qa-sessions\/(\d+)\/messages$/.exec(path);
  if (messages !== null) {
    const sessionId = Number(messages[1]);
    // 判定次序照真服务端：**坐标先判，存在性后判**——pydantic 在端点函数被调用之前就把 query 筛完，
    // 所以「一个不存在的会话 + `page_size=0`」在真后端是 422 而不是 404。反过来写会让页面把 404
    // 当成这一格的结论，而它到了真服务端拿到的是校验失败。
    // 下界是 0 而不是 1：`ordinal` 从 0 起，`after_ordinal=0` 是一个合法游标位。
    // 这里若把 `min` 写成 1，就演不出「第二页从序号 0 之后续」那一支。
    const read = readInts(request.query ?? {}, QA_MESSAGE_PARAMS);
    if (read.issues.length > 0) {
      return invalid([...read.issues]);
    }
    // 不存在 / 跨租户 / 别人的 / 无主 四种事实同句 404，替身也不区分（区分就是在演一台存在性预言机）。
    if (!WORLD_QA_SESSIONS.some((row) => row.session_id === sessionId)) {
      return fail(404, 'not_found', '会话不存在');
    }
    const pageSize = read.required('page_size');
    const afterOrdinal = read.value('after_ordinal');
    const pool = WORLD_QA_MESSAGES.filter((row) => row.session_id === sessionId)
      .filter((row) => afterOrdinal === null || row.ordinal > afterOrdinal)
      .sort((a, b) => a.ordinal - b.ordinal);
    const page = pool.slice(0, pageSize);
    return ok(
      qaMessageListBody(page.map(qaMessageRow)),
      ordinalPageMeta(pool.length > pageSize, lastId(page, (row) => row.ordinal)),
    );
  }
  return null;
}

function respondMisc(method: string, path: string, _request: DevRequest): DevResponse | null {
  if (path === '/v1/whoami' && method === 'GET') {
    return ok(whoamiBody(DEV_WHOAMI));
  }
  if (path === '/v1/auth/login' && method === 'POST') {
    const body = bodyOf(_request);
    // 形状先判、再看那两格填了什么。次序与后端同一条（`api/auth.py` 登录函数头那句
    // 「形状 → 限流 → scrypt」），2026-12-24 真 `create_app()` 实测：空对象交回三格各一条
    // `body.*`，全空白串交 401（`min_length=1` 不吃 strip，所以空白串过形状、倒在凭据上）。
    // 本格之前这里只有 401 一支，于是 `LoginPage.vue` 那三行字段级提示**在 DEV 永远走不到**
    // ——而它在生产上能走到，两侧一起绿的那枚死键表正是本格要抓的形状（判据同
    // `docs/progress/tools/stub-verdicts/backend_shapes.py`）。
    const shape = bodyShape(body, [
      ['tenant', { kind: 'string', min: 1, max: LOGIN_TENANT_MAX }],
      ['username', { kind: 'string', min: 1, max: LOGIN_USERNAME_MAX }],
      ['password', { kind: 'string', min: 1, max: LOGIN_PASSWORD_MAX }],
    ]);
    if (shape.length > 0) {
      return invalid(shape);
    }
    if (String(body.username ?? '').trim() === '' || String(body.password ?? '').trim() === '') {
      // 留在原页报错、不跳登录页——这条分派是按**码**做的，替身要能把它演出来。
      return fail(401, 'invalid_credentials', '用户名或口令不正确');
    }
    // **一格在册的演宽**：后端在此还要按 `tenant` 找那一行（找不到是 401 `tenant_absent`，
    // 与口令错同句），而替身不看租户是谁——它只有一枚 DEV_WHOAMI，喂着登录、外壳、审计三面。
    // 补这一支要把替身世界装进租户概念，那已不是「判定形状」而是「身份世界」，另册处理。
    return ok(loginBody('2026-12-18T09:00:00', DEV_CSRF_TOKEN));
  }
  if (path === '/v1/auth/logout' && method === 'POST') {
    return ok(logoutBody(true));
  }
  const job = /^\/v1\/jobs\/(\d+)$/.exec(path);
  if (job !== null && method === 'GET') {
    const base = world.jobs.find((row) => row.job_id === Number(job[1]));
    if (base === undefined) {
      // 四种读不到的下场同句，替身也不区分。
      return fail(404, 'not_found', '作业不存在');
    }
    return ok(jobBody(advanceJob(base)));
  }
  return null;
}

export const devSeam: DevSeam = {
  respond(method: string, path: string, request: DevRequest): DevResponse | null {
    const handlers = [
      respondMisc,
      respondKnowledgeBases,
      respondDocuments,
      respondAcl,
      respondRoster,
      respondQaHistory,
      // 归因榜排在问答历史之后：两支的路径不重叠（`/v1/qa-sessions/…` 与 `/v1/qa/messages/…`），
      // 所以次序今天不承担语义。**但它是 first-match 生效**——将来两支若出现重叠路径，
      // 放在后面那一支的分支会整串静默失效（没有任何闸读这条数组），所以把形状写在这里。
      respondQaTrace,
      respondAudit,
      respondMcp,
    ];
    for (const handler of handlers) {
      const answer = handler(method, path, request);
      if (answer !== null) {
        return answer;
      }
    }
    declareDevGap(`替身未覆盖 ${method} ${path}`);
    return null;
  },
};
