// 分页游标的取法，**替身目录里只此一份**（2026-12-24 格 49 从 `fixtures.ts` 析出）。
//
// 为什么另起一份而不留在 `fixtures.ts`：审计那一支应答被拆进 `auditResponses.ts`（撞 800 行
// 上限，先例是 `mcpResponses.ts` 与 `traceResponses.ts`），而它也要算末页游标。放回去任何一方
// 都会让两份应答互相 import 成环；放 `projections.ts` 又会被「构造器集合 == 登记表键集」那道双向
// 对拍当成一枚未登记的投影（它不产出键，只是取末元素）。
//
// 它也不与 `ascPageMeta` / `descPageMeta` 合并：那三枚构造器吃的是「已判定的 has_more + 游标」，
// 本函数只回答后半句，合并等于把「末页也给数」这件事散进三处。

/**
 * 取末元素的游标坐标：空页 ⇒ null，**非空页 ⇒ 本页末项（末页也给数）**。
 *
 * 后半句是 2026-12-18 现量补的：彼时三处升序调用点写的是 `hasMore ? lastId(...) : null`，
 * 把末页的游标抹成 null——那与后端（`documents/reads.py`、`knowledge_bases/reads.py`、
 * `qanswer/reads.py` 逐字同形）和 `docs/api.md` 的三张 `meta` 表**逐字相反**。后果不是崩而是演不出：
 * 契约说「照游标再发一发拿到的是空页」，替身却说「没有游标」，于是界面里那段「按 `has_more` 停、
 * 按游标续」的写法在 DEV 下永远只走得到「游标恰好也是 null」那一支，而真服务端那一支是
 * 「游标有数但 `has_more` 为假」——恰好整页的末页。现在所有调用点一律不带条件。
 */
export function lastId<Row>(rows: readonly Row[], idOf: (row: Row) => number): number | null {
  const last = rows[rows.length - 1];
  return last === undefined ? null : idOf(last);
}
