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
// 未命中的路径回 `null`（放行到真 fetch）并登记进 `devModeState.gaps`：
// 「哪几条通路没有替身」必须是可读出来的，否则它会在下一次被读成「页面写坏了」。
//
// 消费的端点（全部是替身，不是真请求）：`GET /v1/whoami`、鉴权两枚、知识库四枚、文档四枚、
// 授权三枚、`GET /v1/jobs/{job_id}`、名册读端两枚、问答历史读端两枚、
// 归因榜读端一枚（那一支住在 `traceResponses.ts`）、审计读端两枚、MCP 管理端两枚。
// 小节名见 `docs/api.md` 的同名章节。

import type { DevRequest, DevResponse, DevSeam } from '../api/client';
import { declareDevGap } from '../shared/devMode';
import { fail, invalid, ok } from './envelopes';
import { respondMcp } from './mcpResponses';
import { respondQaTrace } from './traceResponses';
import {
  aclListBody,
  aclGrantRow,
  ascPageMeta,
  auditListBody,
  auditRow,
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
  WORLD_AUDIT_ENTRIES,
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
 * 夹取处与长度判定处写裸数字还是红**（裸字面量不可能是登记表的一行，所以判据三先逼出名字）。
 * 判据只比数字与来源，**不判「替身该不该夹取 `page_size`」**——那一格仍与后端不同形
 * （后端越界回 422 不夹取），在册在 `.claude/rules/web.md`「上限一类数字要按「谁抄」分三档」。
 *
 * **别把这些数引出 `dev/` 之外**，页面一律不读它们：上界一类数字在界面侧的正确形状是
 * 「照实发出去，让服务端说 422」。
 */
const UPLOAD_MAX_BYTES = 20 * 1024 * 1024;

/** 四组读端各有一套页大小，**同名不同源**：改一处只该断它自己那一行。 */
const DOCUMENTS_PAGE_SIZE_DEFAULT = 20;
const DOCUMENTS_PAGE_SIZE_MAX = 100;
const KB_PAGE_SIZE_DEFAULT = 100;
const KB_PAGE_SIZE_MAX = 500;
const ROSTER_PAGE_SIZE_DEFAULT = 100;
const ROSTER_PAGE_SIZE_MAX = 500;
const QA_PAGE_SIZE_DEFAULT = 100;
const QA_PAGE_SIZE_MAX = 500;

/** 建库那一支的两条串上界，真值都在 `db/models/content.py` 的列宽上。 */
const KB_NAME_MAX = 200;
const KB_SLUG_MAX = 128;
/** 受理层写下的常量，不是从库里读回来的状态（`docs/api.md`「POST /v1/documents」字段表）。 */
const ACCEPTED_VERSION_STATUS = 'parsing';
/** 替身令牌。与 `bypass.ts` 装进去的那一枚必须是同一个串，否则界面会演「本机与服务端不匹配」。 */
const DEV_CSRF_TOKEN = 'dev-csrf-token-not-a-secret';
/** 去重那一支的摘要串：形状与真 sha256 同（64 位十六进制），值本身不承重。 */
const DEV_DEDUP_SHA256 = 'dev00000000000000000000000000000000000000000000000000000000000dedup';

/**
 * 审计两枚读端的四个边界，**是抄的第二份**：页大小两枚的真值在 `src/kb/api/audit.py`，
 * 过滤器那枚串长在 `src/kb/db/models/audit.py`（`ACTION_MAX_LENGTH`），路径坐标那一枚在
 * `src/kb/services/agent/context.py`（`REQUEST_ID_MAX_CHARS`）——**两枚 64 同数不同源**，
 * 一次改列宽只该断它自己那一行，所以不许抽成一枚。对外读数在 `docs/api.md`
 * 的「GET /v1/audit」两节。
 *
 * 抄它只为让替身**不比后端宽松**（见 `respondAudit` 第一条）。这几枚数字自 2026-12-24 起
 * 由 `tests/test_frontend_stub_limits.py` 读，后端改了这里会红而不是静默变旧。
 */
const AUDIT_PAGE_SIZE_DEFAULT = 100;
const AUDIT_PAGE_SIZE_MAX = 500;
const AUDIT_FILTER_MAX = 64;
const AUDIT_REQUEST_ID_MAX = 64;

function num(value: unknown, fallback: number): number {
  const parsed = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function intOrNull(value: unknown): number | null {
  if (value === undefined || value === null || value === '') {
    return null;
  }
  const parsed = Number(value);
  return Number.isInteger(parsed) ? parsed : null;
}

/**
 * 取末元素的游标坐标：空页 ⇒ null，**非空页 ⇒ 本页末项（末页也给数）**。
 *
 * 后半句是 2026-12-18 现量补的：本文件三处升序调用点原先写的是 `hasMore ? lastId(...) : null`，
 * 把末页的游标抹成 null——那与后端（`documents/reads.py`、`knowledge_bases/reads.py`、
 * `qanswer/reads.py` 逐字同形）和 `docs/api.md` 的三张 `meta` 表**逐字相反**。后果不是崩而是演不出：
 * 契约说「照游标再发一发拿到的是空页」，替身却说「没有游标」，于是界面里那段「按 `has_more` 停、
 * 按游标续」的写法在 DEV 下永远只走得到「游标恰好也是 null」那一支，而真服务端那一支是
 * 「游标有数但 `has_more` 为假」——恰好整页的末页。现在四处调用一律不带条件。
 */
function lastId<Row>(rows: readonly Row[], idOf: (row: Row) => number): number | null {
  const last = rows[rows.length - 1];
  return last === undefined ? null : idOf(last);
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
  const pageSize = Math.max(
    1,
    Math.min(num(request.query?.page_size, KB_PAGE_SIZE_DEFAULT), KB_PAGE_SIZE_MAX),
  );
  const afterId = intOrNull(request.query?.after_id) ?? 0;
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
  const name = String(body.name ?? '').trim();
  if (name === '' || name.length > KB_NAME_MAX) {
    return invalid([problemEntry('name', name === '' ? 'missing' : 'too_long')]);
  }
  const givenSlug = body.slug === undefined || body.slug === null ? '' : String(body.slug).trim();
  if (givenSlug !== '' && !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(givenSlug)) {
    return invalid([problemEntry('slug', 'pattern')]);
  }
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
  if (typeof body.name !== 'string' || !('description' in body) || typeof body.status !== 'string') {
    return invalid([problemEntry('body', 'missing_required')]);
  }
  const row = world.kbs.find((item) => item.knowledge_base_id === kbId);
  if (row === undefined) {
    return fail(404, 'not_found', '知识库不存在');
  }
  const name = body.name.trim();
  const description = body.description === null ? null : String(body.description);
  const status = body.status;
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
  const pageSize = Math.max(
    1,
    Math.min(num(request.query?.page_size, DOCUMENTS_PAGE_SIZE_DEFAULT), DOCUMENTS_PAGE_SIZE_MAX),
  );
  const kbId = intOrNull(request.query?.kb_id);
  const beforeId = intOrNull(request.query?.before_id);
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
  const form = request.form;
  if (form === undefined) {
    return fail(422, 'validation_failed', '请求体不是 multipart');
  }
  const kbId = intOrNull(form.get('kb_id'));
  const file = form.get('file');
  if (kbId === null || kbId <= 0) {
    return invalid([problemEntry('kb_id', 'not_a_positive_integer')]);
  }
  if (!(file instanceof File)) {
    return invalid([problemEntry('file', 'missing')]);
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

function addGrant(docId: number, request: DevRequest): DevResponse {
  const body = bodyOf(request);
  const type = String(body.principal_type ?? '');
  const ref = String(body.principal_id ?? '');
  if (type === '' || ref === '' || body.reason === undefined) {
    // 三格全必填，且**请求体里没有操作人字段**——那一格只从身份来。
    return invalid([problemEntry('body', 'missing_required')]);
  }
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
    reason: body.reason === null ? null : String(body.reason),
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
  if (method !== 'GET') {
    return null;
  }
  // 这两枚此前抄的是 50/200，而 `src/kb/api/roster.py` 声明的是 100/500——
  // `tests/test_frontend_stub_limits.py` 立闸当天量到的第一发漂移：默认值不一致会让
  // 「不填 page_size」在 DEV 拿到 50 行、真后端拿到 100 行，而两边都是绿的。
  const pageSize = Math.max(
    1,
    Math.min(num(request.query?.page_size, ROSTER_PAGE_SIZE_DEFAULT), ROSTER_PAGE_SIZE_MAX),
  );
  const afterId = intOrNull(request.query?.after_id) ?? 0;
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
  const pageSize = Math.max(
    1,
    Math.min(num(request.query?.page_size, QA_PAGE_SIZE_DEFAULT), QA_PAGE_SIZE_MAX),
  );
  if (path === '/v1/qa-sessions') {
    const beforeId = intOrNull(request.query?.before_id);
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
    // 不存在 / 跨租户 / 别人的 / 无主 四种事实同句 404，替身也不区分（区分就是在演一台存在性预言机）。
    if (!WORLD_QA_SESSIONS.some((row) => row.session_id === sessionId)) {
      return fail(404, 'not_found', '会话不存在');
    }
    // 下界是 0 而不是 1：`ordinal` 从 0 起，`after_ordinal=0` 是一个合法游标位。
    // 这里若写成 `intOrNull(...) ?? null` 再 `> 0`，就演不出「第二页从序号 0 之后续」那一支。
    const afterOrdinal = request.query?.after_ordinal === undefined
      ? null
      : intOrNull(request.query?.after_ordinal);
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

/**
 * 审计账两枚读端。**只读**：这张表只追加，后端本轮交付的就是两枚 GET，替身不演写。
 *
 * 三处与既有 handler 不同形，都是被契约逼出来的：
 *
 * 1. **越界回 422 而不是夹取**。上面几支写的是 `Math.max(1, Math.min(size, 上界))`——那是替身
 *    比后端宽松，正是本文件头注要避免的形状（哪几支还在夹取由
 *    `tests/test_frontend_stub_limits.py` 的登记表点名，新写一支会当场红）。
 *    审计的 `page_size` 上界在真服务端是 422
 *    （`docs/api.md` 的失败表），夹取会让页面写出一段真服务端拒绝的代码而 DEV 全绿。
 * 2. **空串与省略是两种输入**：省略 ⇒ 不过滤，空串 ⇒ 422。所以判定按 `undefined` 而不是按假值，
 *    顺手 `if (action)` 就会把「一条漏填的下拉框」演成「筛出了全部」——那正是后端分开两档的理由。
 * 3. **轨迹那一枚没有 404**：空轨迹恒 200 + `[]`（三种成因在库里不可区分，报 404 等于让界面
 *    说一句假话）。替身若在此处补一发 404，页面那段「不许暗示 id 无效」的文案就永远走不到。
 * 4. **下面那些 `reason` 是自造短码，不是后端那句话**：真服务端 422 的 `problems[].reason`
 *    取的是 pydantic 的整句 `msg`（`core/errors.py` 的 `_validation_error`），而本文件既有 handler
 *    一律写短码（`missing` / `too_long` / `pattern`）。这里**沿用既有写法**以免一支与另一支分叉，
 *    代价点名在 `docs/progress/p8-round2.md`「格 5-B」第 4 节与 `.claude/rules/web.md`
 *    「契约里挑出来的、界面最容易写歪的九格」第 3 格：页面只把它原样画出来，
 *    **谁按 `reason` 分支就是照着替身的自造值写真后端代码**。
 *
 * 两枚端点**方向相反**（列表 DESC 吃 `before_id`，轨迹 ASC 吃 `after_id`），与问答历史同一族理由，
 * 所以分两支而不抽通用分页器。串坐标不做长度早退之外的一切归一化：**前导空白按原值匹配**，
 * 于是 `/v1/audit/requests/%20req-0f2c8a` 在真服务端是 200 空页，这里也是。
 */
function respondAudit(method: string, path: string, request: DevRequest): DevResponse | null {
  if (method !== 'GET') {
    return null;
  }
  const query = request.query ?? {};
  const rawSize = query['page_size'];
  const size = rawSize === undefined ? AUDIT_PAGE_SIZE_DEFAULT : num(rawSize, 0);
  if (!Number.isInteger(size) || size < 1 || size > AUDIT_PAGE_SIZE_MAX) {
    return invalid([problemEntry('page_size', 'out_of_range')]);
  }

  if (path === '/v1/audit') {
    const rawCursor = query['before_id'];
    let beforeId: number | null = null;
    if (rawCursor !== undefined && rawCursor !== null) {
      const parsed = intOrNull(rawCursor);
      if (parsed === null || parsed < 1) {
        return invalid([problemEntry('before_id', 'not_a_positive_integer')]);
      }
      beforeId = parsed;
    }
    const actor = query['actor_id'];
    let actorId: number | null = null;
    if (actor !== undefined && actor !== null) {
      const parsed = intOrNull(actor);
      if (parsed === null || parsed < 1) {
        return invalid([problemEntry('actor_id', 'not_a_positive_integer')]);
      }
      actorId = parsed;
    }
    // 等值过滤的三个串：**空串是 422，未知值是 200 空页**，两档都不折进「没填」。
    const action = query['action'];
    if (action !== undefined && !usableFilter(String(action))) {
      return invalid([problemEntry('action', filterIssue(String(action)))]);
    }
    const targetType = query['target_type'];
    if (targetType !== undefined && !usableFilter(String(targetType))) {
      return invalid([problemEntry('target_type', filterIssue(String(targetType)))]);
    }
    const pool = WORLD_AUDIT_ENTRIES.filter(
      (row) => beforeId === null || row.audit_id < beforeId,
    )
      .filter((row) => action === undefined || row.action === String(action))
      .filter((row) => targetType === undefined || row.target_type === String(targetType))
      .filter((row) => actorId === null || row.actor_id === actorId)
      .sort((a, b) => b.audit_id - a.audit_id);
    const page = pool.slice(0, size);
    return ok(
      auditListBody(page.map(auditRow)),
      descPageMeta(pool.length > size, lastId(page, (row) => row.audit_id)),
    );
  }

  const trail = /^\/v1\/audit\/requests\/([^/?#]+)$/.exec(path);
  if (trail !== null) {
    // `?? ''` 不是补一个假值：捕获组在这条正则下不可能缺席（`+` 要求至少一格），
    // 但 `noUncheckedIndexedAccess` 不看正则——空串走的是下面「压根没给坐标」那一支，正是 422。
    const requestId = decodeURIComponent(trail[1] ?? '');
    // 上界与「至少一个非空白字符」都住在 `api/audit.py` 的 `pattern`；这里只挡「压根没给坐标」。
    if (requestId.trim() === '' || requestId.length > AUDIT_REQUEST_ID_MAX) {
      return invalid([problemEntry('request_id', requestId.trim() === '' ? 'blank' : 'too_long')]);
    }
    const rawCursor = query['after_id'];
    let afterId: number | null = null;
    if (rawCursor !== undefined && rawCursor !== null) {
      const parsed = intOrNull(rawCursor);
      if (parsed === null || parsed < 1) {
        return invalid([problemEntry('after_id', 'not_a_positive_integer')]);
      }
      afterId = parsed;
    }
    const pool = WORLD_AUDIT_ENTRIES.filter((row) => row.request_id === requestId)
      .filter((row) => afterId === null || row.audit_id > afterId)
      .sort((a, b) => a.audit_id - b.audit_id);
    const page = pool.slice(0, size);
    return ok(
      auditListBody(page.map(auditRow)),
      ascPageMeta(pool.length > size, lastId(page, (row) => row.audit_id)),
    );
  }
  return null;
}

/** 一枚过滤器串合不合法：非空且不超列宽。空串**不是**「不过滤」（后端刻意分开这两档）。 */
function usableFilter(raw: string): boolean {
  return raw !== '' && raw.length <= AUDIT_FILTER_MAX;
}

function filterIssue(raw: string): string {
  return raw === '' ? 'blank' : 'too_long';
}

function respondMisc(method: string, path: string, _request: DevRequest): DevResponse | null {
  if (path === '/v1/whoami' && method === 'GET') {
    return ok(whoamiBody(DEV_WHOAMI));
  }
  if (path === '/v1/auth/login' && method === 'POST') {
    const body = bodyOf(_request);
    if (String(body.username ?? '').trim() === '' || String(body.password ?? '').trim() === '') {
      // 留在原页报错、不跳登录页——这条分派是按**码**做的，替身要能把它演出来。
      return fail(401, 'invalid_credentials', '用户名或口令不正确');
    }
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
