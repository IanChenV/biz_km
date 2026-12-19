// 知识库编号 → 人话名字的一处映射。三枚「按编号翻译」的消费方：`features/qa/QaHistoryPage.vue`
// 的「选用的知识库」列、`features/documents/DocListPage.vue` 与 `features/documents/DocDetailPage.vue`
// 的「所属知识库」；另有两枚「按行取名」的下拉共用 `kbRowLabel`（文档面的过滤下拉、
// 上传对话框的选库下拉）。
// 知识库列表页**不在**消费方里：它把状态单列成一格，名称格不该重复挂后缀。
//
// 这一格此前渲染的是裸编号（`1、7`），而编号对人没有可读性——它是我方内部坐标，
// 用户认识的是库名。名字的真值源是 `GET /v1/knowledge-bases`（`docs/api.md` 同名小节），
// **读端不设角色闸**（只到租户边界），所以这不是「管理员才看得到名字」那种特权富化，
// 每个登录者都能拿到自己那一页名单。
//
// 四条形状口径，各挡一种「看起来对但说错事实」的画法：
//
// 1. **认不出来的编号不许画成空白**。名字不在已读出的那一页里，与「这个库没有名字」是两件事；
//    空白会让人怀疑这条数据坏了，而真正要说的恰恰是「我方名单没覆盖到它」。
// 2. **读失败与读成功但少一行是两个串**，不是一个 fallback。合成一句「（未知）」就把一次
//    运维故障说成一次正常的数据边界（规矩 10：留痕之间不许互相顶替）。
// 3. **非 `active` 的库要带状态后缀**。归档库照样出现在历史行里（`kb_ids` 记的是当时选的库），
//    只写名字会让人以为那是一个还在收文档的库——与列表页 `（已归档）` 那一格同一口径，
//    这里把它做成通用形（认不出的状态由 `kbStatusLabel` 原样交出，不折进「启用」）。
// 4. **「还在路上」不许说成「没读出来」**。两读并发时表格常先于名单就位，那一刻写失败断言
//    等于替用户宣告一次还没发生的故障。`pending` 为真且 `loaded` 为假时只写 `库 7`——
//    它是编号但没撒谎，且随后会被真名字顶掉。
//
// 为什么是**纯函数**而不是一枚 composable：三枚消费方本来就各自持有 `useKbList()` 的返回值
// （`DocListPage` 用它做过滤下拉），再包一层就是第三份读取状态的假象，或者第一枚模块级单例——
// 后者会让「刷新按钮只刷本页」这条既有口径变得说不清。真值住在页面手里，换算住在这一处。

import { kbStatusLabel } from '../../shared/labels';
import type { KbRow } from '../../api/knowledgeBases';

/**
 * 映射要吃到的读数。
 *
 * 刻意只收 `rows` + `loaded`（外加一枚可选的 `pending`）而不是整个 composable 返回值：
 * 这一族不需要 `hasMore` / `error`，少收一格就少一处可以被顺手读成「名单是完整的」的入口。
 * `loaded` 是**成功读完过一页**，与「数组为空」不同义——后者在 `loaded` 为真时说「这个租户还没建库」。
 *
 * `pending` 管的是「还在路上」与「已经失败」这两件常被混成一件事的**时间态**：两读并发时
 * 表格往往先于名单就位，那一刻把编号写成「库 7（名单没读出来）」是在宣告一次还没发生的失败
 * （与规矩 10 同一族：不同成因不许共用一串）。省略它读作「不在这次请求的控制范围内」，
 * 于是行为与加这个字段之前逐字相同。
 */
export interface KbNameSource {
  readonly rows: readonly KbRow[];
  readonly loaded: boolean;
  readonly pending?: boolean;
}

/** `active` 那一档不写后缀：它是默认形状，每次都写「启用」会把例外淹成噪声。 */
const ACTIVE_STATUS = 'active';

/**
 * 一行库里读出来的名字怎么写，恒非空。
 *
 * 下拉选项与表格单元共用它——同一件事在界面上应当只有一种写法，此前 `DocListPage` 与
 * `UploadDialog` 各写了一遍 `status === 'archived' ? …（已归档） : …`，两枚拷贝判的都是
 * 「等于归档」而不是「∉ 放行集」（`rules/web.md` 第 9 格），于是认不出的状态**静默画成
 * 一个正常启用的库**。收成一处之后那个坏法只剩一个地方能长。
 */
export function kbRowLabel(row: KbRow): string {
  // 名字列在库侧是 NOT NULL，但空串是一个能真实存在的账面值（真 MySQL 的非严格模式那一族）。
  // 画成空白等于把一行坏数据演成一列正常空值，所以退回带编号的写法。
  if (row.name === '') {
    return `库 ${row.knowledge_base_id}（名字是空串）`;
  }
  if (row.status === ACTIVE_STATUS) {
    return row.name;
  }
  return `${row.name}（${kbStatusLabel(row.status)}）`;
}

/**
 * 一枚编号的人话写法，恒非空。
 *
 * 不返回 `null` 也不返回空串：调用点画在表格单元里，而「这一格是空的」在界面语言里等于
 * 「这里没有东西」，恰恰是这一列最想澄清的那件事。
 */
export function kbNameOf(id: number, source: KbNameSource): string {
  const row = source.rows.find((item) => item.knowledge_base_id === id);
  if (row === undefined) {
    // 还在路上 ⇒ 只写编号，不加任何断言。它既不等于「读失败」也不等于「不在名单里」。
    if (!source.loaded && source.pending === true) {
      return `库 ${id}`;
    }
    // 读失败说「没读出来」，读成功说「不在名单里」。两串分开是有意的，不要合并。
    const tail = source.loaded ? '不在已读出的名单里' : '名单没读出来';
    return `库 ${id}（${tail}）`;
  }
  return kbRowLabel(row);
}

/**
 * 一串编号 → 一串名字，分隔符沿用原来的顿号。
 *
 * **不去重、不排序、不丢认不出的那一枚**：这一列展示的是「当时那场问答选了哪些库」，
 * 它是一个账面序列而不是一个集合；去重会把「同一个库选了两回」这种历史形状抹掉，
 * 排序会把顺序带来的线索（哪一个先写进去）抹掉。
 * 空数组由调用方自己渲染成「未选库」——那是另一件事，不该在这一层掺进来。
 */
export function kbNamesText(ids: readonly number[], source: KbNameSource): string {
  return ids.map((id) => kbNameOf(id, source)).join('、');
}
