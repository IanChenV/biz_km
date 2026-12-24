/**
 * 查询串上的整数坐标：把「缺失 / 空串 / 有值」分成三档判，且**判据与后端同一条**。
 *
 * 为什么单独立一份（2026-12-24 格 50）：本仓曾经同一种输入有两套写法。`dev/fixtures.ts` 里
 * `respondAudit` 按 `undefined` 分三档并回 422，而另外四支 `page_size` 写的是
 * `Math.max(1, Math.min(num(...), 上界))`——**静默夹取**。夹取比后端宽松：真服务端对
 * `?page_size=`（空串）、`?page_size=0`、`?page_size=9999` 一律 422（2026-12-24 本机实测，
 * 判据 `uv run python docs/progress/tools/stub-verdicts/backend_shapes.py`），替身却给 200。
 * 后果不是崩而是**演不出**：页面里那段「按 422 提示用户改输入」的分支在 DEV 永远走不到，
 * 而它到了真服务端才第一次被执行——正是 `rules/web.md` 那条「界面只认判据不认绿灯」的反面。
 *
 * 同批还改掉一格「少报字段」：后端把一次请求里**全部**越界字段一起交回（`?page_size=0&before_id=-3`
 * ⇒ 一枚 422 里两条 `detail`，按声明序），而早退写法只交第一条。所以这里的出口是**一次读完一枚
 * 端点的全部整数坐标再汇总**，不是读到第一枚坏值就走。
 *
 * **`problems[].field` 带 `query.` 前缀**，因为后端交的是 pydantic 的 **loc 串**而不是字段名
 * （`src/kb/core/errors.py` 的 `_validation_error` 写 `".".join(err["loc"])`，loc 首段是坐标所在的
 * 那一档）。2026-12-24 用 `docs/progress/tools/stub-verdicts/backend_shapes.py` 在三档上各实测一次：
 * 查询串 ⇒ `query.page_size`，路径 ⇒ `path.request_id`，体 ⇒ `body.name`。本函数只服务查询串，
 * 所以前缀写死在这里；**路径与体那两档由调用点自己写全名**——它们散在各自 handler 里，
 * 抽一枚 `loc` 参数进这里只会让「哪一档」这件事从字面上消失。
 *
 * 三档里最容易折掉的是**空串**：`Number('')` 是 `0`，而 `0` 是一枚有限数，所以任何
 * 「先转数再看是不是数」的写法都会把空串读成「一个合法但很小的值」。本文件因此按**文本形状**
 * 先筛（`INT_SHAPE`），再转数——顺序反了就挡不住。
 *
 * **两枚刻意不抄进来的数**：
 *
 * 1. 后端整数坐标的上界是 `db/models/common.py:BIGINT_SIGNED_MAX`。这里不复制它，改用
 *    `Number.isSafeInteger`——JS 本来就表示不了那枚 19 位整数，抄一个**表示不住的数**当判据
 *    只会造出一枚永远走不到的分支（按规矩 18「token 是估算不是计费口径」同族：抄过来的数
 *    必须是自己能执行的）。界线两侧那一格与后端不同形，登记在下面第 3 条。
 * 2. 各端点的 `page_size` 默认值与上界不住在这里，住在 `queryParams.ts` 那七张表的具名常量里
 *    （`KB_PAGE_SIZE_MAX` 那一族），由 `tests/test_frontend_stub_limits.py` 钉它们等于后端符号，
 *    再由 `tests/test_frontend_stub_verdicts.py` 钉「这一处调用配的是哪一枚端点」。**两道闸拍的是
 *    不同的东西**：前者拍数值来源，后者拍「谁用哪个区间」。
 *
 * **已知三格与后端不同形**（2026-12-24 用真 FastAPI 逐串实测得到，方向全是**替身演严**，
 * 不是演宽——演宽是这一段本来要修的那个病，演严在 DEV 会当场报 422 而不是静默放行）：
 *
 * 1. `?page_size=20.0` 后端收（pydantic 的宽松档接受小数点后全为零的串），替身 422；
 * 2. `?page_size=20_0` 后端收（`int()` 认 Python 的下划线分隔），替身 422；
 * 3. `?after_id=9223372036854775807`（恰为 `BIGINT_SIGNED_MAX`）后端 200，替身因
 *    `isSafeInteger` 判 422。真栈上这一格不改变判定结果——那个坐标不可能存在于库里，
 *    两侧都只是拿不到行，差别在 200 空页与 422 之间。
 *
 * `reason` 是**自造短码**，不是后端那句话（真服务端 422 的 `problems[].reason` 取 pydantic 的整句
 * `msg`，见 `core/errors.py:_validation_error`）。口径与 `dev/fixtures.ts` 里既有 handler 一致：
 * **页面只把它原样画出来，谁按 `reason` 分支就是照着替身的自造值写真后端代码。**
 * 同一目录里 `streamFixtures.ts` 那一族写的却是英文整句（对着 pydantic 措辞手抄），于是
 * 「短码 vs 整句」在**替身内部**就有两族——两族都不许被页面按值分支，所以差异不致错，
 * 但「抄后端那句话」那一支抄的是**没有闸对拍的**版本（它自己的注释认了这一点），改 pydantic
 * 措辞不会让它红。2026-12-24 现量：`grep -rn "Input should be\|Field required" tests/` 的命中
 * 全在后端侧与说明文字里，**没有一枚前端闸断言这些串**。这一格登记而不修——两族都不许被按值
 * 分支，所以并存的代价只是「读者以为是同一族」，而把它统一掉要连改流式那一族的既有注释与用例。
 */

import type { QueryValue } from '../api/client';
import { problemEntry } from './projections';

/** 只认「可选符号 + 一串十进制数字」。空串、`0x10`、`1e3`、`true`、阿拉伯-印度数字一律不进转数那一步。 */
const INT_SHAPE = /^[+-]?\d+$/;

export type Problem = ReturnType<typeof problemEntry>;

export interface IntSpec {
  /** 查询串上的键名。进 `problems[].field` 时前缀 `query.`（见文件头那条 loc 实测）。 */
  readonly name: string;
  /** 下界，含。后端 `ge` 与 `gt` 的差别由调用点写成 1 或 0，不在这里再猜一次。 */
  readonly min: number;
  /** 上界，含。省略表示「后端没有上界」。 */
  readonly max?: number;
  /** 缺省时的取值。省略表示「缺失 ⇒ 不过滤」，即游标那一档。 */
  readonly fallback?: number;
  /** 落进 `problems[].reason` 的那枚自造短码。 */
  readonly reason: string;
}

/** 一次读完整张 spec 表的结果：全部越界字段一起交回，取值按名字问。 */
export interface IntReads {
  /** 空数组 ⇒ 这一枚端点的整数坐标全过。非空 ⇒ 调用点原样交给 `invalid(...)`。 */
  readonly issues: readonly Problem[];
  /**
   * 读一枚**可缺席**的坐标（游标那一档）。`null` 有两种成因：键缺席，或这枚被判无效——
   * 后者到不了调用点，因为 `issues` 非空时那一支已经先返回 422。
   */
  readonly value: (name: string) => number | null;
  /**
   * 读一枚**必填**的坐标（spec 表里写了 `fallback` 的那些）。返回值恒为整数，所以调用点
   * 不必再写一次默认值——**再写一遍就是第二个真值来源**，缺省值只住在表里那一格。
   */
  readonly required: (name: string) => number;
}

/** 按后端声明序逐枚读，**不早退**：一次请求里的每一枚坏坐标都要在同一个 422 里露面。 */
export function readInts(
  query: Record<string, QueryValue>,
  specs: readonly IntSpec[],
): IntReads {
  const issues: Problem[] = [];
  const values = new Map<string, number | null>();
  const fallbacks = new Map<string, number>();
  for (const spec of specs) {
    const read = readInt(query, spec.name, spec);
    if (spec.fallback !== undefined) {
      fallbacks.set(spec.name, spec.fallback);
    }
    if (read === null || typeof read === 'number') {
      values.set(spec.name, read);
    } else {
      issues.push(read.issue);
      values.set(spec.name, null);
    }
  }
  return {
    issues,
    value: (name) => values.get(name) ?? null,
    // 最后那一支只在「问了一枚表里没有 fallback 的坐标」时到——那是调用点写错，不是输入形状，
    // 所以抛而不是回一个数。本文件没有生产者会走到它，登记为射程而非待办。
    required: (name) => {
      const read = values.get(name);
      if (typeof read === 'number') {
        return read;
      }
      const fallback = fallbacks.get(name);
      if (fallback !== undefined) {
        return fallback;
      }
      throw new Error(`readInts：「${name}」不在表里，取不到必填坐标`);
    },
  };
}

function readInt(
  query: Record<string, QueryValue>,
  name: string,
  spec: IntSpec,
): number | null | { readonly issue: Problem } {
  const raw = query[name];
  if (raw === undefined || raw === null) {
    return spec.fallback ?? null;
  }
  const parsed = asInt(raw);
  if (parsed === null || parsed < spec.min || (spec.max !== undefined && parsed > spec.max)) {
    // 前缀写在出口而不是写进表里：`value()` / `required()` 按裸名问，表里的 `name` 是查询串的键。
    return { issue: problemEntry(`query.${name}`, spec.reason) };
  }
  return parsed;
}

function asInt(value: QueryValue): number | null {
  if (typeof value === 'number') {
    return Number.isSafeInteger(value) ? value : null;
  }
  // 布尔、数组、对象在后端同样进不了整数档（实测 `?page_size=true` ⇒ 422），这里一并拒掉。
  if (typeof value !== 'string') {
    return null;
  }
  const text = value.trim();
  if (!INT_SHAPE.test(text)) {
    return null;
  }
  const parsed = Number(text);
  return Number.isSafeInteger(parsed) ? parsed : null;
}
