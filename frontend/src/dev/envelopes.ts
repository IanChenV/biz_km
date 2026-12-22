// 替身信封的**三个出口**（只在 DEV 下随应答表装载，装载条件见 `main.ts`）。
//
// 为什么从 `fixtures.ts` 里拆出来：应答表越过了本仓的 800 行上限，而它要拆。本批两处都拆了
// （这一份 + `mcpResponses.ts`），前提在下段——**拆出去的每一份仍须在闸内**，否则「脱闸」与
// 「扫过且干净」在文本层逐字同形。键集仍然只住在 `projections.ts`：这一份拼的是信封，不是 `data`。
//
// 覆盖不丢：`tests/test_frontend_stub_contract.py` 的应答扫描自本批起按 `dev/*.ts` 的 glob
// 派生（与 `tests/test_frontend_dev_seam.py` 的取钟禁令同一族），所以拆出去的模块**自动在场**。
// 正因如此 `ok(` / `fail(` 的调用点判据不许退回单文件名——那会让拆出去的每一份静默脱闸。
//
// 消费的端点：无（它是应答的拼装件，不是端点）。

import type { DevResponse } from '../api/client';
import type { Meta } from '../api/envelope';
import { problemsMeta, type problemEntry } from './projections';

export function ok(data: unknown, meta?: Meta): DevResponse {
  return {
    status: 200,
    envelope: meta === undefined ? { success: true, data } : { success: true, data, meta },
  };
}

export function fail(status: number, code: string, message: string, meta?: Meta): DevResponse {
  return { status, envelope: { success: false, error: { code, message }, meta } };
}

/** 422 的统一出口：话术恒「提交的内容未通过校验」，逐字段原因只在 `meta.problems` 里。 */
export function invalid(problems: ReturnType<typeof problemEntry>[]): DevResponse {
  return fail(422, 'validation_failed', '提交的内容未通过校验', problemsMeta(problems));
}
