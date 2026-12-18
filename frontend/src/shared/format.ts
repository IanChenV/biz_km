// 三枚「原始读数 → 能用/能看的值」的换算。放在一处而不是各页自拼，理由逐条：
//
// 1. `orDash`：后端大量格子是 `string | null`，而**空串与 null 是两种坏法**（规矩 11：真 MySQL
//    把枚举外的值静默折成空串）。`shared/labels.ts` 的译名表已经把这两种形状分开渲染，本函数
//    只管「不是枚举的原样值」，语义与它一致：null / undefined → `—`，空串 → `（空值）`。
//    把空串画成空白，一行坏数据就长得像一列正常的空值。
// 2. `formatBytes`：`size_bytes` 可为 null（详情里那格），也可能压根没读到。
//    这里**不做单位本地化**，只用十进制 KiB/MiB/GiB——它是给人扫一眼的量级，不是计费口径。
// 3. `parseRouteId`：路由参数永远是 `string | string[]`，而 `/documents/null` 与 `/documents/0`
//    是本仓真实踩过的形状（`UploadReceipt.document_id` 的 null 支），所以取坐标这一步必须先过一遍。
//    它不做「顺手 Number(raw)」：NaN 会让请求打到 `/v1/documents/NaN`，症状是一发 404
//    而不是「地址本身不成立」，把界面 bug 伪装成数据不存在。

/** 空值占位。null / undefined 与空串分开渲染，见文件头第 1 条。 */
export function orDash(value: string | number | null | undefined): string {
  if (value === null || value === undefined) {
    return '—';
  }
  if (typeof value === 'number') {
    return Number.isFinite(value) ? String(value) : '—';
  }
  return value === '' ? '（空值）' : value;
}

/**
 * 字节数读成人看的量级。
 *
 * null 走 `orDash` 而不是 0：把「没有这个读数」画成 `0 B` 是在造一个事实（详情里那一格为 null
 * 的常见原因是对象存储的元数据没落上，不是文件真空）。
 */
export function formatBytes(bytes: number | null | undefined, fallback = '—'): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes) || bytes < 0) {
    return fallback;
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  const units = ['KiB', 'MiB', 'GiB', 'TiB'] as const;
  let value = bytes / 1024;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  const rendered = value >= 100 ? value.toFixed(0) : value.toFixed(1);
  return `${rendered} ${units[index]}`;
}

/**
 * 从路由段里取一枚正整数坐标，取不出回 null。
 *
 * 入参刻意是 `unknown` 而不是 `string | string[]`：vue-router 的 query 值是
 * `LocationQueryValue | LocationQueryValue[]`（`LocationQueryValue = string | null`），
 * 那枚 `null` 成员会让 `string[]` 签名接不住它。这个函数的职责就是「对输入保持怀疑」，
 * 所以让调用方不必先自己窄化一遍——先窄化就等于每人手写一次「数组取哪一个」。
 *
 * 数组（重复出现的 `?kb_id=`）不猜哪一枚是对的，直接判 null：替用户挑一个坐标去问服务端，
 * 症状是界面显示的过滤与真实读出来的数据不是同一个库。也**不做 `Number(raw)`**：
 * NaN 会让请求打到 `/v1/documents/NaN`，那是一发 404 而不是「地址本身不成立」。
 */
export function parseRouteId(raw: unknown): number | null {
  if (typeof raw !== 'string') {
    return null;
  }
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) {
    return null;
  }
  const parsed = Number(trimmed);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}
