// 全仓唯一的时间通路。
//
// 后端存的是 **naive UTC**（`src/kb/db/models/common.py` 的 `utc_now` 明写「不带 tzinfo」），
// 序列化出来就是 `2026-12-18T03:04:05.123456` 这种**没有 Z 也没有偏移**的串。而 ECMAScript 规定
// 不带时区标注的日期时间串按**本地时间**解析——所以直接 `new Date(s)` 在东八区会差 8 小时，
// 且不报错、不红任何闸。这一族的症状是「时间看着不对但说不清哪错了」，故把它收在一处。
//
// 规则只有两条：任何组件都不许自己 `new Date(服务端串)`；要换格式就在这一份里加函数。

/** 带 Z 或带 ±hh:mm 偏移的串不再补，避免把已经正确的读数改坏。 */
const OFFSET_SUFFIX = /(?:Z|z|[+-]\d{2}:?\d{2})$/;

/**
 * 服务端 naive UTC 串 → 可被 Date 正确解析的 ISO 串。
 *
 * 空值原样回 null 而不是空串：调用方要能区分「没有这个时间」与「时间格式我不认识」。
 */
export function toIsoUtc(raw: string | null | undefined): string | null {
  if (raw === null || raw === undefined) {
    return null;
  }
  const trimmed = raw.trim();
  if (trimmed === '') {
    return null;
  }
  // 空格分隔（`2026-12-18 03:04:05`）不是今天的形状，但 MySQL 客户端贴来的串常长成这样。
  const normalized = trimmed.includes('T') ? trimmed : trimmed.replace(' ', 'T');
  return OFFSET_SUFFIX.test(normalized) ? normalized : `${normalized}Z`;
}

export function toEpochMillis(raw: string | null | undefined): number | null {
  const iso = toIsoUtc(raw);
  if (iso === null) {
    return null;
  }
  const ms = Date.parse(iso);
  return Number.isNaN(ms) ? null : ms;
}

function pad(value: number): string {
  return value < 10 ? `0${value}` : String(value);
}

/** 本机时区的 `YYYY-MM-DD HH:mm:ss`。秒级足够，微秒在界面上是噪声。 */
export function formatDateTime(raw: string | null | undefined, fallback = '—'): string {
  const ms = toEpochMillis(raw);
  if (ms === null) {
    return fallback;
  }
  const d = new Date(ms);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

/** 短形式，给表格单元格用。 */
export function formatDate(raw: string | null | undefined, fallback = '—'): string {
  const ms = toEpochMillis(raw);
  if (ms === null) {
    return fallback;
  }
  const d = new Date(ms);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/**
 * 相对时间（「3 分钟前」）。
 *
 * 不做秒级：本仓没有秒级实时诉求，而「N 秒前」在轮询表里会显得一直在跳。
 * 未来时间（时钟偏了）如实回绝对时间而不是「0 秒前」。
 */
export function formatRelative(raw: string | null | undefined, fallback = '—'): string {
  const ms = toEpochMillis(raw);
  if (ms === null) {
    return fallback;
  }
  const delta = Date.now() - ms;
  if (delta < 0) {
    return formatDateTime(raw, fallback);
  }
  const minute = 60_000;
  const hour = 60 * minute;
  const day = 24 * hour;
  if (delta < minute) {
    return '刚刚';
  }
  if (delta < hour) {
    return `${Math.floor(delta / minute)} 分钟前`;
  }
  if (delta < day) {
    return `${Math.floor(delta / hour)} 小时前`;
  }
  if (delta < 30 * day) {
    return `${Math.floor(delta / day)} 天前`;
  }
  return formatDate(raw, fallback);
}
