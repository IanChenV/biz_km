/**
 * 替身**在请求体上抄的那一份后端判定形状**：一格一个结论，全部判完再交回。
 *
 * 为什么单独立一份（2026-12-24 格 50）：`fixtures.ts` 是替身层的应答表本体，而这一族是**机制**
 * 不是某一位端点的判定——它把「后端逐格交回、按签名序、非对象体也算 missing」那一套钉成一段
 * 可复用的代码，四个调用点（建库 / 改库 / 授权写端 / 登录）各自只交一张字段表。抽出它同时是为了
 * 让 `fixtures.ts` 回到本仓 800 行偏好之内（拆分先例见 `auditResponses.ts` 与 `queryParams.ts`，
 * 同一格里为同一个理由拆的第三份）。
 *
 * **每格四档都量出来而不是推出来的**，真值在 `create_app().openapi()` 的
 * `components.schemas`；对拍闸是 `tests/test_frontend_stub_verdicts.py`（它同时拍查询坐标、
 * 路径坐标、字段名 loc 前缀与本文件这张表）。逐格实测读数在
 * `docs/progress/tools/stub-verdicts/backend_shapes.py` 的体那一族。
 */

import type { Problem } from './queryShape';
import { problemEntry } from './projections';

/**
 * 体里一枚格子的**声明形状**。`kind` 决定「这格坏了算哪一档理由」——**后端就是这么分的，
 * 而不是按送进来的类型分**：实测 `status: 7` 与 `status: 'nope'` 交回的是同一句枚举理由，
 * `principal_id: null` 与非整数交回的是同一句整数理由，`reason: 7` 才是「非串」那一句
 * （2026-12-24 真 `create_app()`，判据 `docs/progress/tools/stub-verdicts/backend_shapes.py`）。
 * 所以这里按声明档出理由，不写 `badType` 逐处指定——逐处指定迟早会有一处填成输入类型。
 *
 * `allowNull` 同样是逐格量出来的而不是推的：`description` 与 `slug` 的 `null` 在后端是 200，
 * 而 `status` 的 `null` 是 422。把前者判成 422 就是**演严**，会让「清空描述」这种合法写法在 DEV 报红。
 *
 * `min` 只写在**后端确实有下界**的那几格上——串那一档是 `min_length=1`（建库的 `name`、登录三格、
 * 授权的 `reason`），整数那一档是 `gt=0`（授权的 `principal_id`）。描述与标识**只有上界**：
 * 把空串判成越界同样是演严，而后端明写「空串的出路有两条语义」（`api/knowledge_bases.py` 的
 * `slug` 那一格不写 `min_length` 是判定不是疏忽），所以这里替它们不写。
 * 每一枚 `min` / `max` / `hasDefault` / `allowNull` 都是**逐格量出来的**，不是推的；
 * 2026-12-24 起这一整张表由 `tests/test_frontend_stub_verdicts.py` 与
 * `create_app().openapi()` 的 `components.schemas` 逐格对拍，漏写与多写都红。
 *
 * **`hasDefault` 是「缺席算不算 missing」那一档，而它逐格量出来的**：后端只在**没有默认值**的格上
 * 记 `Field required`。实测 `POST /v1/knowledge-bases` 带 `{}` 交回的是**一枚** `body.name`
 * （`slug` 与 `description` 各有默认值），而 `PUT /v1/knowledge-bases/1`、授权写端、登录三格
 * 带 `{}` 都交回**全部**三枚——三枚都必填。第一版把这张表写漏了，于是 `{}` 在替身里长出三条
 * 而是一条（演严），顺手还把「标识没填」报成一格问题。补上这一档之后 `{}` 两侧同为一条。
 *
 * **这一档不等于「非对象体也只有一条」**：`7` / `[]` / `null` 那种体在后端连有默认值的格一起算
 * missing（机制见下面 `bodyShape` 的注释），所以建库那种体交三条。替身把一切非对象体读成 `{}`，
 * 因此那一档替身**结构性少报两条**——它登记在下面 `bodyShape` 的例外名单里，不在这里抹平。
 *
 * 已知一族比后端严，方向是演严：`.length` 数 UTF-16 单元而 pydantic 数码点，所以一串含增补平面
 * 字符（emoji）的描述在后端按 1 字计、这里按 2 字计。
 */
export interface BodyFieldSpec {
  readonly kind: 'string' | 'int' | 'enum';
  readonly hasDefault?: boolean;
  readonly allowNull?: boolean;
  readonly min?: number;
  readonly max?: number;
  readonly values?: readonly string[];
}

/** 一格一个结论；`null` 表示这一格过。 */
function bodyFieldIssue(
  body: Record<string, unknown>,
  name: string,
  spec: BodyFieldSpec,
): Problem | null {
  const field = `body.${name}`;
  const value = body[name];
  if (value === undefined) {
    // 有默认值的格缺席**不算坏**：后端在那一格上根本不出 `Field required`（实测建库带 `{}`
    // 只交 `body.name` 一枚）。省略与显式 null 在这一档同形——两侧都不区分，所以这里也不区分。
    return spec.hasDefault === true ? null : problemEntry(field, 'missing_required');
  }
  if (value === null && spec.allowNull === true) {
    return null;
  }
  if (spec.kind === 'int') {
    if (typeof value !== 'number' || !Number.isInteger(value)) {
      return problemEntry(field, 'not_an_integer');
    }
    // 整数档也有下界：后端 `principal_id` 写的是 `Body(gt=0, …)`，所以 `0` 与负数在 pydantic
    // 期就 422，而「是不是整数」判完就放行会把它演成 200（替身此前正是这一档）。理由串沿用
    // multipart `kb_id` 那枚同名码：两格在后端同属 `gt=0` 一档（`api/acl.py` 与
    // `api/documents.py` 各写一次。替身这一族的短码与 pydantic 原句的分裂是**在册**的，
    // 口径在 `queryShape.ts` 的 `IntSpec` 注释与 `rules/web-02.md` 第 3 格）。
    return spec.min !== undefined && value < spec.min
      ? problemEntry(field, 'not_a_positive_integer')
      : null;
  }
  if (typeof value !== 'string') {
    return problemEntry(field, spec.kind === 'enum' ? 'unknown_value' : 'not_a_string');
  }
  if (spec.kind === 'enum') {
    return spec.values?.some((item) => item === value)
      ? null
      : problemEntry(field, 'unknown_value');
  }
  if (spec.min !== undefined && value.length < spec.min) {
    return problemEntry(field, 'too_short');
  }
  if (spec.max !== undefined && value.length > spec.max) {
    return problemEntry(field, 'too_long');
  }
  return null;
}

/**
 * 按签名序把一枚端点的**全部**体字段判完再交回——**早退会把「坏三格」演成「坏一格」**。
 *
 * 这一句的主语是后端，两件事都由真 `create_app()` 的量读钉住（2026-12-24，判据
 * `docs/progress/tools/stub-verdicts/backend_shapes.py` 的 `body` 那几行）：
 *
 * 1. **一次交回全部**：`PUT /v1/knowledge-bases/1` 带「名超长 + 描述超长 + 状态未知」交回**三条**；
 *    少报任何一条都会让 `features/kb/KbForm.vue` 那枚按 `field` 建的键表少显示一行。
 * 2. **顺序 = 签名序**而不是「哪一枚先被判」：上面那三条出来就是 `[name, description, status]`，
 *    授权写端是 `[principal_type, principal_id, reason]`。
 *
 * **非对象体同样逐格交回**：`[]` / `7` / `"x"` / `null` 这四种体在后端都不是单独一枚 `body`，
 * 而是**每一枚格**一条 `missing_required`——**含后端有默认值的那几枚**（实测建库带 `7` 交
 * `name/slug/description` 三条，而带 `{}` 只交 `name` 一条；`null` 那档也走这里——`None.get`
 * 抛 `AttributeError`，FastAPI 在**逐字段循环内**接住它并按格记 missing，压根没走到模型）。
 * 写成一枚 `body` 的写法在这些端点上没有生产者。
 *
 * **唯一会交裸 `body` 的形状**是「恰好一枚体字段且未嵌入」：FastAPI 在那一档把 loc 直接写成
 * `("body",)`（实测 `PUT /v1/users/{user_id}/departments` 交 `body | Input should be a valid list`）。
 * 本仓带请求体的端点现量 **11 枚**（判据：`create_app().openapi()` 的 `paths` 里数带 `requestBody`
 * 的那几格，2026-12-24 于 pwpolicy 树），其中只有 `PUT /v1/users/{user_id}/departments` 一枚是
 * 「单枚未嵌入」的形状——而它不在替身射程内（`dev/` 的零覆盖名单）。
 *
 * 另两档 loc 字面形也一并记着，免得下次按「`body.` + 字段名」拼：**元素级是 `body.kb_ids.1`**
 * （父名接下标），**坏 JSON 是 `body.19`**（那一格是**字符偏移**而不是字段名，理由是
 * `JSON decode error`）。这两档 `streamFixtures.ts` 已经在按全名写。
 */
export function bodyShape(
  body: Record<string, unknown>,
  specs: readonly (readonly [string, BodyFieldSpec])[],
): Problem[] {
  const issues: Problem[] = [];
  for (const [name, spec] of specs) {
    const issue = bodyFieldIssue(body, name, spec);
    if (issue !== null) {
      issues.push(issue);
    }
  }
  return issues;
}
