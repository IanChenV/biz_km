// 「可空数字坐标」与控件值域之间的那一次窄换算，全仓一处。
//
// 为什么需要它：本仓「没填」的内部表示一律是 **null**（`uploadDocument` 对非正整数直接抛、
// `addGrant` 的 `principal_id` 要求严格正整数、`GET /v1/documents` 的 `kb_id` 省略即不过滤、
// 授权页的 `documentId` 读不出来就是 null）。而 ant-design-vue 的两枚控件都不收 null：
//
// - `a-select` 的 `SelectValue` 是 `string | number | (string|number)[] | undefined`；
// - `a-input-number` 的 `ValueType` 是 `string | number`（十进制格式化期它确实回字符串）。
//
// 于是每个绑定点都要写一遍「null ↔ undefined」的换算，写漏一次就是 vue-tsc 的
// `Type 'number | null' is not assignable to type 'SelectValue'`（本轮实修的第一发）与
// `... not assignable to type 'ValueType | undefined'`（同一族的第二发，长在输入框那一侧）。
//
// 为什么不干脆把内部状态改成 `undefined`：那样「没填」与「填了一个空值」就同一个值，
// 而本仓最恨的形状恰恰是把两种不同的空折成一种（与规矩 11 的空串 / null 同一族）。
// 所以这里换的是**边界上的表示**，内部状态照旧是 null。
//
// 写入侧的判定不是 `typeof value === 'number'` 就放行：0 与负数在服务端是 422 而不是「不过滤」，
// 而输入框在删除过程中会先后回 `null`、空串、`NaN`。折成 null 是让「按 X 过滤」退回「不过滤」、
// 让「主体编号」退回「没填」，比带着一个非法坐标去问服务端诚实。

import { computed, type Ref, type WritableComputedRef } from 'vue';

/** 控件回的东西 → 一枚正整数或 null。两条通路共用，判定不许分叉。 */
function positiveId(raw: unknown): number | null {
  if (typeof raw === 'number') {
    return Number.isInteger(raw) && raw > 0 ? raw : null;
  }
  if (typeof raw === 'string' && /^\d+$/.test(raw.trim())) {
    const parsed = Number(raw.trim());
    return parsed > 0 ? parsed : null;
  }
  return null;
}

/** 给 `a-select` 用：没填时交 `undefined`（它的值域不含 null）。 */
export function nullableSelectValue(source: Ref<number | null>): WritableComputedRef<number | undefined> {
  return computed<number | undefined>({
    get: () => source.value ?? undefined,
    set: (value) => {
      source.value = positiveId(value);
    },
  });
}

/**
 * 给 `a-input-number` 用。返回类型**不含 null**：它的 `value` prop 声明是
 * `ValueType | undefined`，把 null 摆进计算属性的类型里，绑定当场 TS2322
 * （`Type 'null' is not assignable to type 'ValueType | undefined'`）——本轮实测的第一发。
 *
 * 但**清空输入框时它运行时真会回 null**（声明与行为不合，所以写入侧接的是 `unknown`）：
 * 删除过程中依次回 `null`、空串、`NaN`，三种都得折成 null 而不是留下一个非法编号。
 * 也就是「读侧按声明走、写侧按行为走」——两侧不对称，是因为不对称长在控件里。
 */
export function nullableInputNumberValue(
  source: Ref<number | null>,
): WritableComputedRef<string | number | undefined> {
  return computed<string | number | undefined>({
    get: () => source.value ?? undefined,
    set: (value) => {
      source.value = positiveId(value);
    },
  });
}
