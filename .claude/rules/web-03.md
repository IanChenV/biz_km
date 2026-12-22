---
paths:
  - "tests/test_frontend_form_gate.py"
---
# web · 第 03 片（自动分片，内容逐字搬自 `web.md`）

> 母文件 `web.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


## 模板吃到的可能是 ref 对象，而不是布尔值

`<script setup>` 只给**顶层绑定**脱壳。composable 返回的是普通对象（`const kb = useKbList()`），
于是模板里的 `kb.loaded` 是一枚 `Ref<boolean>` 而不是布尔值——**对象恒真**：
- `v-if="kb.hasMore"` 永远成立，那句话从此常驻，与数据无关；
- `v-if="!kb.loaded"` 永远为假，那个降级分支**结构性不可能命中**；
- 同一份状态在 `<script>` 里读必须写 `kb.loaded.value`，在模板里也必须写，**两边同一个规矩**。

没有任何一道门拦得住它：`vue-tsc` 给 `v-if` 的表达式做的是「任意表达式」判定，`Ref<boolean>`
不是类型错误；`make test` 一行 `.vue` 都不读；第一节那两条判据看的是模块图与组件登记，
不看表达式。所以这一族的错**只在人眼看真浏览器时暴露**，而真浏览器那一档今天仍欠（#11）。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/web.md`「2026-12-19 现量一发（`DocListPage` 的 `kb.hasMore` 未脱壳）」一节（2026-12-20 外迁）。

复扫判据（形状式，且**必须剥注释**——本仓的解释性注释正好在写这句话，不剥会抓到它自己）：
模板段里「嵌套 composable 对象名 `.` 小写名」后面既不跟 `(` 也不跟 `.value` 的，就是待审。
2026-12-19 与 2026-12-20 两通现量都是 **0**。判据命令（字符类就是「嵌套来源」的名单，改一处要改这里）：

```bash
python3 - <<'PY'   # 只看模板段，先剥 HTML 注释；字符类 = 嵌套 composable 对象的名单
import re, pathlib
PAT = re.compile(r"\b(kb|actors)\.([a-z]\w*)\b(?!\s*\.value)(?!\s*\()")
for p in sorted(pathlib.Path("frontend/src").rglob("*.vue")):
    tpl = re.search(r"<template[^>]*>.*</template>", p.read_text(encoding="utf-8"), re.S)
    if not tpl:
        continue
    body = re.sub(r"<!--.*?-->", "", tpl.group(0), flags=re.S)
    for m in PAT.finditer(body):
        print(p, m.group(0))
PY
```

两种不在射程内、别当命中数：HTML 注释里的示例串（编译期就丢了）；
`kb.reload()` 这类**方法**——只有 ref 状态要脱壳，函数不用。

**今天有两名嵌套来源，不再是一枚**：`kb`（`useKbList`，问答历史明细页）与 `actors`
（`useActorRoster`，2026-12-20 审计账列表页的第二枚 composable 对象——它**刻意不解开**，
因为 `error` / `loading` / `loaded` 三名已被账那一读占了名，同名解开会把两次独立请求的失败混成一次）。
**新增第二枚对象时不把它加进那条字符类，就等于看不见**（与 `tests/test_frontend_form_gate.py`
那种「全仓再无 `@finish` 就主动红」的黑名单式纪律相反，这里没有现成的红可依赖）。

判据自己有四处会写歪（2026-12-20 全部现量过，每一处都曾给出过一个**看起来像结论**的错读数）：
- `\b` 必须放在 lookahead **之前**（`([a-z]\w*)\b(?!\s*\.value)`）。缺它时回溯会把捕获组截短，
  报出 `actors.loadin` 这种**源码里根本不存在的名字**——看着像命中却指不回原文。
- 报出的序号是「模板段去注释后的行序」而**不是文件行号**，按它回原文会指错地方；定位请用 `m.group(0)`。
- **必须剥注释**（上面那句解释本身就在字符类射程内）。
- 做正对照时**别用 `perl -0pi`**（不带 `/g` 且把整份文件当一条记录，只替换第一处，
  而第一处往往在 `<script>` 里）——那会得到一发**假阴性**，读起来像「判据没牙齿」。
  2026-12-20 的正对照是摘掉 `AuditListPage.vue` 模板里一处 `.value`，判据当场报 `actors.loading`。
更省事的一条写法是在 `<script>` 里把要用的那几枚**拆成顶层绑定**（`const kbLoaded = kb.loaded`），
顶层会脱壳，模板里就不再有漏写 `.value` 的机会。
## 控件层的边界（枚数不进小节名，加一条不必改标题）
- **antd 控件的值域不含 null，而本仓「没填」的内部表示恒为 null**。所以换算只住在
  `shared/fieldValue.ts` 一处，页面里不重写判定。两枚控件形状不同：`a-select` 要 `number | undefined`，
  `a-input-number` 的 `value` 声明是 `ValueType | undefined`（`string | number`，**不含 null**）
  但运行时清空真会回 `null`——**读侧按声明、写侧按行为**。把 null 写进计算属性的类型里当场 TS2322。
  0 与负数在服务端是 422 而不是「不过滤」，所以写入侧折成 null，不带着非法坐标去问。
- **`ButtonProps` 声明里没有 `style` 格**（样式走 attrs 合并，props 字面量却按声明逐个校验），
  往 `ok-button-props` / `cancel-button-props` 里塞 `style` 是 TS2353。要控制底部按钮的**有无**
  就走 `#footer` 插槽自己摆——「在不在」与「能不能看见」本来就该是两个表达。
