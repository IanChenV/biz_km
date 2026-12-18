// 替身世界的**应答表**：把 `client.ts` 的缝翻译成一条条假信封。
//
// 只有一条硬要求：每枚应答的键集与 `docs/api.md` 的字段表逐字对齐。这条不是洁癖——
// 界面读的是这些键，若替身多给一格（比如给列表行塞上 `status`），页面就会写出一段
// 「真服务端拿不到」的代码，而它在 DEV 下全绿、上线后恒空。**替身比后端宽松，
// 是比没有替身更坏的事**。所以下面每一处 `data` 都是按文档表手抄的窄对象，
// 世界实体（`world.ts`）里多出来的格子一律不外发。
//
// 未命中的路径回 `null`（放行到真 fetch）并登记进 `devModeState.gaps`：
// 「哪几条通路没有替身」必须是可读出来的，否则它会在下一次被读成「页面写坏了」。
//
// 消费的端点（全部是替身，不是真请求）：`GET /v1/whoami`、`POST /v1/auth/login`、
// `POST /v1/auth/logout`、知识库四枚、文档四枚、授权三枚、`GET /v1/jobs/{job_id}`、
// 名册读端两枚。小节名见 `docs/api.md` 的同名章节。

import type { DevRequest, DevResponse, DevSeam } from '../api/client';
import type { Meta } from '../api/envelope';
import { declareDevGap } from '../shared/devMode';
import {
  DEV_WHOAMI,
  SEED_TIME_NEW,
  WORLD_DEPARTMENTS,
  WORLD_USERS,
  world,
  type WorldDocument,
  type WorldJob,
} from './world';

/** 与后端同源的两个数：`UPLOAD_MAX_BYTES` 默认 20MiB、文档列表 `page_size` 上界 100。 */
const UPLOAD_MAX_BYTES = 20 * 1024 * 1024;
const DOCUMENTS_PAGE_SIZE_MAX = 100;
const KB_SLUG_MAX = 128;
/** 受理层写下的常量，不是从库里读回来的状态（`docs/api.md`「POST /v1/documents」字段表）。 */
const ACCEPTED_VERSION_STATUS = 'parsing';

function ok(data: unknown, meta?: Meta): DevResponse {
  return { status: 200, envelope: meta === undefined ? { success: true, data } : { success: true, data, meta } };
}

function fail(status: number, code: string, message: string, meta?: Meta): DevResponse {
  return { status, envelope: { success: false, error: { code, message }, meta } };
}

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

// 各端点的字段表窄投影。多一格就是替身在替后端撒谎。

function kbListRow(row: { knowledge_base_id: number; name: string; slug: string; status: string }) {
  return {
    knowledge_base_id: row.knowledge_base_id,
    name: row.name,
    slug: row.slug,
    status: row.status,
  };
}

function kbDetail(row: (typeof world.kbs)[number]) {
  return {
    ...kbListRow(row),
    description: row.description,
    profile_id: null,
    document_count: world.documents.filter((doc) => doc.kb_id === row.knowledge_base_id).length,
  };
}

function docListRow(row: WorldDocument) {
  return {
    document_id: row.document_id,
    kb_id: row.kb_id,
    title: row.title,
    created_at: row.created_at,
    updated_at: row.updated_at,
  };
}

function jobBody(row: WorldJob) {
  return {
    job_id: row.job_id,
    kind: row.kind,
    status: row.status,
    attempts: row.attempts,
    max_attempts: row.max_attempts,
    run_after: row.run_after,
    finished_at: row.finished_at,
    document_id: row.document_id,
    version_id: row.version_id,
  };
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
      return ok(kbDetail(row));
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
  const pageSize = Math.max(1, Math.min(num(request.query?.page_size, 100), 500));
  const afterId = intOrNull(request.query?.after_id) ?? 0;
  const sorted = world.kbs
    .filter((row) => row.knowledge_base_id > afterId)
    .sort((a, b) => a.knowledge_base_id - b.knowledge_base_id);
  const page = sorted.slice(0, pageSize);
  const hasMore = sorted.length > pageSize;
  return ok(
    { knowledge_bases: page.map(kbListRow) },
    {
      page_size: pageSize,
      has_more: hasMore,
      next_after_id: hasMore ? page[page.length - 1]?.knowledge_base_id ?? null : null,
    },
  );
}

function createKb(request: DevRequest): DevResponse {
  const body = bodyOf(request);
  const name = String(body.name ?? '').trim();
  if (name === '' || name.length > 200) {
    return fail(422, 'validation_failed', '提交的内容未通过校验', {
      problems: [{ field: 'name', reason: name === '' ? 'missing' : 'too_long' }],
    });
  }
  const givenSlug = body.slug === undefined || body.slug === null ? '' : String(body.slug).trim();
  if (givenSlug !== '' && !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(givenSlug)) {
    return fail(422, 'validation_failed', '提交的内容未通过校验', {
      problems: [{ field: 'slug', reason: 'pattern' }],
    });
  }
  const slug = givenSlug === '' ? deriveSlug(name) : givenSlug;
  const hit = world.kbs.find((row) => row.slug === slug);
  if (hit !== undefined) {
    // 同名 ⇒ 重放，走 `already`；异名 ⇒ 409 `conflict`，且 message 里给的是**被占用的那个标识**。
    if (hit.name === name) {
      return ok({
        result: 'already',
        knowledge_base_id: hit.knowledge_base_id,
        name: hit.name,
        slug: hit.slug,
        description: hit.description,
        status: hit.status,
      });
    }
    return fail(409, 'conflict', `标识「${slug}」已被占用`);
  }
  const created = {
    knowledge_base_id: Math.max(0, ...world.kbs.map((row) => row.knowledge_base_id)) + 1,
    name,
    slug,
    status: 'active',
    description: body.description === undefined || body.description === null ? null : String(body.description),
  };
  world.kbs = [...world.kbs, created];
  return ok({
    result: 'created',
    knowledge_base_id: created.knowledge_base_id,
    name: created.name,
    slug: created.slug,
    description: created.description,
    status: created.status,
  });
}

function updateKb(kbId: number, request: DevRequest): DevResponse {
  const body = bodyOf(request);
  // 三格全必填：少一格真后端是 422，替身跟着报 422，才挡得住「界面忘了带 description」这种写法。
  if (typeof body.name !== 'string' || !('description' in body) || typeof body.status !== 'string') {
    return fail(422, 'validation_failed', '提交的内容未通过校验', {
      problems: [{ field: 'body', reason: 'missing_required' }],
    });
  }
  const row = world.kbs.find((item) => item.knowledge_base_id === kbId);
  if (row === undefined) {
    return fail(404, 'not_found', '知识库不存在');
  }
  const name = body.name.trim();
  const description = body.description === null ? null : String(body.description);
  const status = body.status;
  if (row.name === name && row.description === description && row.status === status) {
    return ok({ result: 'unchanged', ...kbListRow(row), description: row.description });
  }
  const updated = { ...row, name, description, status };
  world.kbs = world.kbs.map((item) => (item.knowledge_base_id === kbId ? updated : item));
  return ok({ result: 'updated', ...kbListRow(updated), description: updated.description });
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
      return ok({ ...row });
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
    Math.min(num(request.query?.page_size, 20), DOCUMENTS_PAGE_SIZE_MAX),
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
    { documents: page.map(docListRow) },
    {
      page_size: pageSize,
      has_more: hasMore,
      // 末页也给游标（照它再发一发拿到的是空页），只有空页才 null。
      next_before_id: page.length === 0 ? null : page[page.length - 1]?.document_id ?? null,
    },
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
    return fail(422, 'validation_failed', '提交的内容未通过校验', {
      problems: [{ field: 'kb_id', reason: 'not_a_positive_integer' }],
    });
  }
  if (!(file instanceof File)) {
    return fail(422, 'validation_failed', '提交的内容未通过校验', {
      problems: [{ field: 'file', reason: 'missing' }],
    });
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
  // 文件名含 dedup 视为「同库同字节」，用来演去重那一支（真判据是 sha256，替身没有摘要可用）。
  if (file.name.toLowerCase().includes('dedup')) {
    return ok({
      document_id: null,
      version_id: null,
      version_no: null,
      status: null,
      file_sha256: 'dev00000000000000000000000000000000000000000000000000000000000dedup',
      size_bytes: file.size,
      mime_type: file.type === '' ? 'text/plain' : file.type,
      deduped: true,
      job_id: null,
    });
  }
  const documentId = Math.max(50, ...world.documents.map((doc) => doc.document_id)) + 1;
  const jobId = Math.max(700, ...world.jobs.map((job) => job.job_id)) + 1;
  const created: WorldDocument = {
    document_id: documentId,
    kb_id: kbId,
    title: file.name,
    file_name: file.name,
    mime_type: file.type === '' ? 'text/plain' : file.type,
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
  return ok({
    document_id: documentId,
    version_id: created.current_version_id,
    version_no: 1,
    // 受理写下的常量，不是回读：页面若拿它当「已经解析完」就是在读一个不存在的事实。
    status: ACCEPTED_VERSION_STATUS,
    file_sha256: created.file_sha256 ?? '',
    size_bytes: file.size,
    mime_type: created.mime_type ?? 'application/octet-stream',
    deduped: false,
    job_id: jobId,
  });
}

function deleteDoc(docId: number): DevResponse {
  if (world.deletedDocumentIds.has(docId)) {
    // 再删一次仍是 200，靠 `already_applied` 分支，不是靠状态码。
    return ok({
      document_id: docId,
      deleted_at: SEED_TIME_NEW,
      already_applied: true,
      jobs_rejected: 0,
    });
  }
  world.deletedDocumentIds = new Set([...world.deletedDocumentIds, docId]);
  return ok({
    document_id: docId,
    deleted_at: SEED_TIME_NEW,
    already_applied: false,
    jobs_rejected: 1,
  });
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
      return ok({
        grants: world.grants
          .filter((row) => row.document_id === docId)
          .map((row) => ({
            grant_id: row.grant_id,
            principal_type: row.principal_type,
            principal_ref: row.principal_ref,
            reason: row.reason,
          })),
      });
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
    return fail(422, 'validation_failed', '提交的内容未通过校验', {
      problems: [{ field: 'body', reason: 'missing_required' }],
    });
  }
  const exists = world.grants.find((row) => row.document_id === docId && row.principal_type === type);
  if (exists !== undefined) {
    return ok({ result: 'already', grant_id: exists.grant_id, job_id: null });
  }
  const grant = {
    grant_id: Math.max(900, ...world.grants.map((row) => row.grant_id)) + 1,
    document_id: docId,
    principal_type: type,
    principal_ref: type === 'everyone' ? '*' : ref,
    reason: body.reason === null ? null : String(body.reason),
  };
  world.grants = [...world.grants, grant];
  return ok({ result: 'created', grant_id: grant.grant_id, job_id: 4200 + grant.grant_id });
}

function revokeGrant(grantId: number): DevResponse {
  const hit = world.grants.find((row) => row.grant_id === grantId);
  if (hit === undefined) {
    // 不存在（含跨文档同 id）也是 200 + `absent`，不是 404。
    return ok({ result: 'absent', grant_id: grantId, job_id: null });
  }
  world.grants = world.grants.filter((row) => row.grant_id !== grantId);
  return ok({ result: 'created', grant_id: grantId, job_id: 5200 + grantId });
}

function respondRoster(method: string, path: string, request: DevRequest): DevResponse | null {
  if (method !== 'GET') {
    return null;
  }
  const pageSize = Math.max(1, Math.min(num(request.query?.page_size, 50), 200));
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
      { users: page },
      {
        page_size: pageSize,
        has_more: hasMore,
        next_after_id: hasMore ? page[page.length - 1]?.user_id ?? null : null,
      },
    );
  }
  if (path === '/v1/departments') {
    const sorted = WORLD_DEPARTMENTS
      .filter((row) => row.department_id > afterId)
      .sort((a, b) => a.department_id - b.department_id);
    const page = sorted.slice(0, pageSize);
    const hasMore = sorted.length > pageSize;
    return ok(
      { departments: page },
      {
        page_size: pageSize,
        has_more: hasMore,
        next_after_id: hasMore ? page[page.length - 1]?.department_id ?? null : null,
      },
    );
  }
  return null;
}

function respondMisc(method: string, path: string, request: DevRequest): DevResponse | null {
  if (path === '/v1/whoami' && method === 'GET') {
    return ok({ ...DEV_WHOAMI });
  }
  if (path === '/v1/auth/login' && method === 'POST') {
    const body = bodyOf(request);
    if (String(body.username ?? '').trim() === '' || String(body.password ?? '').trim() === '') {
      // 留在原页报错、不跳登录页——这条分派是按**码**做的，替身要能把它演出来。
      return fail(401, 'invalid_credentials', '用户名或口令不正确');
    }
    return ok({ expires_at: '2026-12-18T09:00:00', csrf_token: 'dev-csrf-token-not-a-secret' });
  }
  if (path === '/v1/auth/logout' && method === 'POST') {
    return ok({ revoked: true });
  }
  const job = /^\/v1\/jobs\/(\d+)$/.exec(path);
  if (job !== null && method === 'GET') {
    const base = world.jobs.find((row) => row.job_id === Number(job[1]));
    if (base === undefined) {
      // 四种读不到的下场同句，替身也不区分。
      return fail(404, 'not_found', '作业不存在');
    }
    const advanced = advanceJob(base);
    return ok(jobBody(advanced));
  }
  return null;
}

export const devSeam: DevSeam = {
  respond(method: string, path: string, request: DevRequest): DevResponse | null {
    for (const handler of [respondMisc, respondKnowledgeBases, respondDocuments, respondAcl, respondRoster]) {
      const answer = handler(method, path, request);
      if (answer !== null) {
        return answer;
      }
    }
    declareDevGap(`替身未覆盖 ${method} ${path}`);
    return null;
  },
};
