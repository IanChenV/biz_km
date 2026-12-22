---
paths:
  - "frontend/src/**"
  - "frontend/index.html"
  - "frontend/vite.config.ts"
  - "frontend/tsconfig*.json"
  - "frontend/package.json"
  - "frontend/components.d.ts"
  - "src/kb/api/static.py"
  - "tests/test_static.py"
  - "tests/test_frontend_*.py"
---

# 界面侧：写错会静默出错的那一族

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放前端与静态挂载的口径与实测出处。
> 端点契约的真值在 `docs/api.md`，模块口径在 `rules/http-entry.md`（静态挂载与 SPA fallback 那一节）、
> `rules/acl.md`（文档授权的写侧那一节）、`rules/ingest.md`（作业进度那一节）——本文件不重述它们，
> 只记「在界面这一侧写错会怎样」。逐格交付与读数在 `docs/progress/p8-round1.md`。

## 为什么界面比后端更需要判据而不是绿灯

`make test` 全绿对前端**零证据力**：Python 侧那六千通里没有一行读到 `.vue`。界面自己的门只有两道，
而它们各自漏掉的形状都不一样：

- **`vue-tsc` 按项目文件类型检查，不看导入图**。一个页面只要存在就被检查，**不需要有人路由到它**。
  于是「菜单入口已解禁 + `make frontend-build` 全绿」可以与「产物里根本没有那个页面」同时成立。
  症状不是红，是点进去由兜底页说「这一格不在已交付的界面里」——**误导，不是失败**。
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/web.md`「2026-12-18 四面未登记进 `router.ts`、两道门双双绿而产物缺席的实测」一节（2026-12-20 外迁）。
- **`components.d.ts` 是自动引入的产物且自带 `@ts-nocheck`**，所以它不校验登记名是不是真导出；
  `AntDesignVueResolver` 对认不出的 `a-xxx` 标签**既不登记也不报错**，构建照过（同一批实测：
  野标签 `<a-bogu-spline />` 插进在用组件里，`make frontend-build` 仍绿）。

四条判据，跑起来都不贵：

1. **接线**：`npx vite build --sourcemap` 后读 `dist/assets/*.js.map` 的 `sources`（相对 `dist/assets/`，
   即 `../../src/...`，按 `startswith("../src/")` 抽会得到恒 0 的假读数），
   取「磁盘自有 `.ts`/`.vue` 模块」与「产物自有模块」的**双向差集**。不在产物里又不是刻意的，就是没接线。
   差集里应当**只剩** `api/search.ts`（零消费方，在册）、`dev/` 全部模块（2026-12-22 现量五枚，
   刻意被摇掉，见下；枚数按 `ls frontend/src/dev/*.ts | wc -l` 现量，别抄这一句）、
   以及 `env.d.ts`（环境声明文件，结构上不可能进图，**不是**未接线）。
2. **组件登记**：抽 `components.d.ts` 的 `^    A\w+:` 与 `frontend/src/**/*.vue` 里的 `<a-[a-z-]+`，
   归一是「`A` 前缀 + 各段首字母大写」（`a-typography-text` → `ATypographyText`）后取双向差。
   枚数**只作当次现量、不作常数**（它在涨，且涨的是页面而不是这条判据）：最近一通 2026-12-20
   量到 **25 / 25**，双向差集皆空。**少了那枚 `A` 前缀会得到两个不相交的等长集合**——
   那是判据自己写歪，不是世界坏了，所以这一族第一次跑要拿「已知在场的一枚」正对照。
   2026-12-22 又量到**同一坏法的第二种形状**：首段那个 `a-` 若不只摘前缀而**参与归一**，
   会得到 `AASelect` 一类，于是同样量出 **25 / 25 而两差集皆满**——读起来像
   「所有组件都既在册又不在册」。**差别只在两差集是否非空满集，不在枚数**，
   所以看这条判据的结论要先看差集内容再看两个数字。
   **顺带一条设计约束**：新增控件若刻意**复用已在册的标签**（档位切换走 `a-select` 的 `:options`
   而不是造新标签），`frontend/components.d.ts` 会**一字未改**——那是一枚有意义的负读数：
   `AntDesignVueResolver` 对认不出的 `a-xxx` 既不登记也不报错，少一枚新标签就少一处只能靠本判据看见的地方。
3. **中文哨兵不许用 grep 产物判定**：esbuild 默认 `charset: 'ascii'` 把非 ASCII 转义，
   中文串在 dist 里恒 0 命中——那是转义不是缺席。要判「某段文案/某个模块进没进产物」走判据 1。
4. **改动面同批**：`router.ts` 的子路由、`AppShell.vue` 的 `delivered` **与它的 `gate` 档位**、
   当前轮台账的逐面清单是**一件事的四处**，改一处就欠三处。
   - 台账那一处的指针**不写死轮次文件名**：按 `docs/progress.md` 的索引现量找当前轮那一份。
     这里曾点名一份具体台账，而界面的读数从 P8 第二轮起分册记在该轮的**另一份**里——
     写死文件名会让这条判据指向过期那一本还不红。**代价点名**：换成索引后，这句话本身
     不再能被 grep 到具体台账，同批全靠人跑（2026-12-20 审计面那一格的裁定）。
   - `gate` 那一处是 2026-12-20 **新长出来的第四处**：此前入口只有一枚 `adminOnly` 布尔，
     它挡错人也藏不住错，形状原因见第 9 格。
   - 另两处同批是 `CLAUDE.md` 现状段与 `README.md` 的面表，都改比只改这里便宜。
   （沿革：那句话原写「六面清单」，2026-12-18 问答历史那一面进来后就不覆盖全表了——
   多出来的一面有独立路由与独立端点，不是问答面的一格。）

`make frontend-build` 不在 `make test` 里，也没有 CI：这些绿灯只在有人跑过那条命令时成立。

## 契约里挑出来的、界面最容易写歪的九格

每一格都对应一条后端事实，指针给到 `docs/api.md` 小节名或测试函数名。

1. **时间只走一根管子**。后端回的是 naive UTC ISO（无 `Z`），而 `new Date("2026-12-18T03:04:05")`
   按**本地时间**解析，antd 内部的 dayjs 默认同样。`api/time.ts` 是全仓唯一时间通路，
   `api/client.ts` 不做隐式转换。漏掉的症状是差 8 小时且没有任何闸会响。
2. **三族游标方向不可统一封装**。知识库 / 名册是 `after_id` ASC，文档是 `before_id` DESC 且数据键叫
   `documents` 而不是 `items`，问答会话是 `before_id` DESC 而它的数据键叫 `sessions`，
   问答消息是 **`after_ordinal` ASC 且序标键不是 id**。`useKbList` 与 `useDocList` 刻意不共用实现，
   历史那一族另写两份——顺手合并会把方向搞丢。**另外两格会静默**：
   `after_ordinal` 的下界是 `ge=0`（`ordinal` 从 0 起），照抄 `before_id` 那族的 `gt=0` 会把第二页
   永远 422 掉，而它看起来完全像一个正常的边界校验。
   **停不停只判 `has_more`，绝不判游标是否为 null**：后端契约是「空页 ⇒ 游标 null，非空页 ⇒ 本页末项，
   **末页也给数**」（`services/qanswer/reads.py` 的 `QaMessagePage` / `QaSessionPage`，与文档列表逐字相同）。
   所以「`next_* === null`」说的是「这一页一条都没有」，**不是**「后面没有更多」——拿它当停止条件，
   恰好整页的末页会多发一发空请求才收住（不崩，但白跑一趟，而症状是一个看不出来的性能形状）。
   另一头同理：`data.messages` 为空数组 + `has_more: false` 是「这场对话没有消息」，
   与 404「这场对话读不到」是两件事，界面要分开渲染。
3. **信封 `meta` 只有五枚键**（`has_more` / `next_after_id` / `next_before_id` /
   `next_after_ordinal` / `problems`），全仓**零 `total`、零 `page_size` 发射点**。
   所以界面不许显示「共 N 条」，也不许回显「每页 N 条」，也不许显示「共 N 场会话」（会话列表同样不交
   总数，且行里没有 `message_count`——那一格是聚合，后端刻意不算）。
   - **`problems[].reason` 是 pydantic 的整句 `msg`，不是短码**（`src/kb/core/errors.py` 的
     `_validation_error` 取的就是 `err["msg"]`，例如「Input should be greater than 0」）。
     所以页面只许把它**原样画出来**，**不许按它分支**——那是会随 pydantic 版本改写的英文句子。
     可分支的那一格是 `error.code`。（2026-12-20 现量；`frontend/src/api/envelope.ts` 的注释
     此前写的是「英文短码」，是假的，已就地改注释（`Problem` 的**接口体一字未动**）；
     改因抄在 `docs/progress/p8-round2.md` 格 5-B 第 4 节。）
   - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/web.md`「第 3 格「只有四枚」被第五枚 `meta` 键顶掉的沿革」一节（2026-12-20 外迁）。
4. **成功恒 200，没有 201**。上传看去重要看 `deduped`，不看状态码；去重命中时四个坐标加 `job_id`
   **全 null 但键永远在场**——分支判**值**不判**键**，且命中支不许跳详情（会跳向 `/documents/null`）。
5. **`GET /v1/documents` 的行里没有 `status`**。列表页因此没有状态可渲染，
   **不许逐行拉详情补状态**（列表侧没有 N+1 闸，一次建库能打出几百发详情请求）。状态只出现在详情与轮询。
6. **授权回执四档全 200**，`absent` 不是 404 也不是失败，且**它的 `grant_id` 为 null**（没有行可给；
   回显请求里的 id 会让人以为库里有一条）。`revoked` 与 `created` 都在值域里，
   所以只有分支判据挡得住把它们写串——`tests/test_frontend_stub_values.py` 就是为这一族立的。
   真值源是 `src/kb/services/acl/grants.py`（服务层枚举，不在 `db/models/enums.py`）。
7. **GET 遇到读不懂的 `principal_type` 是整列 409，写侧方向刻意相反**（加/撤都不读那一列）。
   后果是一个界面形状：整页读不出来时**没有行可以点撤销**，而处置恰恰是撤销那一条，
   所以 409 那一支必须留「按编号撤销」的窄入口。口径在 `rules/acl.md`「文档授权的写侧」一节。
8. **`principal_ref` 是裸数字串**（`"7"`，不是 `"user:7"`），展示串只在 `api/acl.ts:grantDisplayRef`
   拼一处。**「既有行不做姓名富化」这句 2026-12-19 由用户裁定推翻**（屏上一串 `user:3` 不是人话），
   原句的理由仍然成立：名册下拉只有第一页，「换不出名字」不许画成空白——所以形状改成**两行**，
   上面是人话名，下面是 `user:3` 原样留作账面坐标（富化只增加信息，从不替换掉账面串）。
   唯一产地 `features/documents/aclSubject.ts`，它吃 `useAclSubjects()` 的**逐族失败位**——
   `loaded` 对「读失败」与「读到空表」同形，拿它判降级档会把一次运维故障说成「这个人不存在」。
   五档不合并（同规矩 10）：认得出 / 名册没读出来 / 名册还在读 / 不在第一页 / 名册里没有这个人，
   另加 `label`（**没有名册读端**，直说没有通路）与认不出的 `principal_type`（原样交出处置串，
   折进「用户」就是把一次脏值说成一档正常主体，见第 9 格）。
   同一族的**库编号→库名**住在 `features/kb/kbName.ts`，两份刻意不共用：那里的边界是一枚读端的
   名单，这里是两族读端各有成败，硬合成一个可选字段笛卡尔积，少一格是静默的。
9. **角色分派一律判「∉ 放行集」，绝不写「`=== null` 才隐藏」**。规矩 11 那一档：`role` 脏值既不是
   合法档也不是 null。这一条在 `shared/guards.ts` 与 `AppShell.vue` 两处都要成立。同类：认不出的枚举值
   **原样显示**，不许折进最近的一档（折档就是把一次真写入说成没写）。
   - **同一条纪律 2026-12-20 在审计面长出第二层：入口的可见性不是一枚布尔，因为后端有两个
     互不包含的放行集。** 真值源 `src/kb/services/acl/guards.py` 的 `_ADMIN_ROLES`
     （`kb_admin` + `super_admin`）与 `_AUDIT_READER_ROLES`（`auditor` + `super_admin`），
     交集恰为 `super_admin`（判据 `grep -rn "^_ADMIN_ROLES\|^_AUDIT_READER_ROLES" src/kb/services/acl/guards.py`）。
     所以一枚 `adminOnly` 在**两个方向上都错**：`true` 把该看得见账的 `auditor` 挡在门外，
     `false` 让点得进去必吃 403 的 `kb_admin` 看见入口。**形状因此是档位**：
     `AppShell.vue` 的 `type NavGate = 'open' | 'manage' | 'audit'` 配
     `GATE_TESTS: Readonly<Record<NavGate, (role) => boolean>>`——新增一档忘了给判定是
     `vue-tsc` 当场红。**不许退成布尔，也不许拼两枚布尔**：两枚布尔能表达「同时要管理面与审计面」
     这一格服务端不存在的组合，且没人会红。同理 `shared/guards.ts` 里**不许出现取并集的封装**
     （`canManageOrReadAudit` 一类）：并集一存在，本条纪律就在共享层被绕过去，而共享层正是
     每个页面都会 import 的地方。
   - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/web.md`「第 9 格 2026-12-18 的库侧读数（退 1265、空串折叠、隐式默认）」一节（2026-12-20 外迁）。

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
- **「可选 prop」不等于「可以省略」**。`<a-form>` 的 `model` 在 antd 4.2.2 的声明里是可选的，
  而实现把 `emit('finish', values)` 整段包在 `if (props.model)` 里、`validateFields` 在没有
  `model` 时直接 reject——**少绑它，点提交与按回车都是零请求且零报错**（页面不跳、字段不标红、
  控制台只剩 favicon 那枚既有 404）。实测（2026-12-18，真 Chrome + 真栈 A/B，唯一差异是一枚属性）：
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/web.md`「2026-12-18 真 Chrome + 真栈 A/B 的 `:model` 实测读数」一节（2026-12-20 外迁）。
  **`vue-tsc` 抓不到它**（`npm run build` 两通都绿，且 `components.d.ts` 自带 `@ts-nocheck`），
  所以判据只能按源码结构建：`tests/test_frontend_form_gate.py`——凡绑 `@finish` 的 `<a-form>`
  必须同标签绑非空 `:model`，并在「全仓再无 `@finish`」时**主动红**而不是静默空转。
  同族读法：`AntDesignVueResolver` 对野标签既不登记也不报错（见本文件第一节），
  组件层的「绿」从来不是通路存在的证据。
- **上限一类数字要按「谁抄」分三档，别混成一条禁令**（2026-12-20 审计面那一格把这句话收窄了）：
  1. **生产页面不许抄第二份**（上传体积 `UPLOAD_MAX_BYTES`、`reason` 列宽 255、下拉分页
     `ROSTER_DROPDOWN_PAGE_SIZE`）——界面写死一个数，就随 `.env` 与迁移漂，漂了以后是
     「本地放行、服务端 422」，而 422 在界面上读起来像用户填错了。
  2. **替身层（`dev/`）必须抄**：它要在离线时演出后端那发 422，不抄就只会放行。
     但**今天这些副本一枚闸都没有**——五道对拍闸拍键集与调用点字面量，**不拍数字**。
     现量与判据：`grep -n "^const AUDIT_" frontend/src/dev/fixtures.ts` → 四枚（两枚页大小、
     两枚串长，而**两枚 64 同数不同源**：过滤器那枚 import 自 `db/models/audit.py` 的列宽，
     路径坐标那枚 import 自 `services/agent/context.py` 的关联串上界，列宽一改就分家）。
     同族一条**既有**不同形：`grep -n "Math.max(1, Math.min" frontend/src/dev/fixtures.ts` → 四处
     handler 把 `page_size` **夹取**，而真后端八处 `page_size` 声明
     （`grep -rn "page_size: Annotated" src/kb/api/*.py`）**全部**是 `Query(ge=1, le=…)`。
     今天界面发出的值都在界内所以无现实危害，藏的是下一次；五道闸不执行替身，**没有一道能读到它**。
  3. **`api/` 里那枚「默认请求量」可以整枚省掉**：它是「不带 `pageSize` 时发几」而不是任何服务端
     约束，抄它只是把一处惯性变成第二份数（现量 `grep -rn "^const QA_PAGE_SIZE\|^const AUDIT_PAGE_SIZE" frontend/src/api/` → 两枚皆 100）。

## 真浏览器脚本会先撞上的三枚 DOM 事实

2026-12-20 拍 `docs/demo/` 那批资产时现量，三枚都是**读源码文本那一族闸永远读不到**的形状
（它们不判红、不判绿，只让脚本静默等不到），所以写给下一次写 e2e / 演示 / 截图脚本的人。

1. **antd-vue 在「两字」中文按钮标签里插一个空格**：DOM 实测 `<span>发 送</span>`、`登 录`、`刷 新`、
   `退 出`，而**四字串不插**（`按条件读`、`展开引用`、`开始新一轮`、`重复上一问` 原样）。
   所以 `button:has-text("发送")` 超时**不是按钮没渲染也不是 disabled**，是选择器写歪。
   判据：主按钮走类（`.chat__composer-actions button.ant-btn-primary`），
   非要按文本就写 `has-text("登 录"), has-text("登录")` 两支并取第一个。
2. **富文本只在落定后挂载**：`features/chat/AnswerDoneBlock.vue` 的 `richHtml` 在
   `props.streaming === true` 时刻意是 `null`，所以流式那一段 DOM 里只有 `.answer__text`（纯文本），
   落定才换成 `.answer__markdown`。**后果**：任何「等 `.answer__markdown` 出现再拍流式中」的脚本
   结构性拍不到中间态——两张图会逐字节相同而脚本人不知道（本仓第一次就中了这一发）。
   要拍中间态：等 `.answer__text`，再按 `innerText.length` 轮询到一个既非零、又还没出现
   「展开引用」按钮的时刻，并把那两个条件写进断言一起交出来。
3. **审计列表行文本里没有 32 位 `request_id`**：`features/audit/AuditListPage.vue` 的行画的是
   编号 / 写入 / 动作 / 操作者 / 对象 / 详情，关联串**不进行文本**，进轨迹的通路是每行那枚「看这一次」。
   所以「从行里正则扫 `[0-9a-f]{32}` 拿一个 request_id」恒返回 null（本仓第二次中这一发），
   而返回 null 的脚本会**静默跳过那一格**而不是失败。深链只能由外部给出。

**同一节另两枚不在 DOM 而在量具自己**（2026-12-22 格 18 现量）。**小节名那句「三枚」从这天起
只指 DOM 本身的三枚**，这两枚另起编号而不并进标题——改标题会让既有指针（`docs/progress/` 里
按「三枚 DOM 事实」引它的地方）静默失效。它们不判红也不判绿，只让脚本**少等**或**取错回合**：
读数看着正常，只是不是这一发的。

4. **退出条件必须等落定那一枚，不能等首帧那一枚**：`meta` 帧恒先于任何 delta（`.answer__meta`
   因此从第一帧就在场），拿它当「答完了」的判据会在 0.19s 跳出，`final_len = -1` 而脚本不报错。
   要等 `.answer__markdown`（第 2 枚那条挂载时机）或「增长次数连续 N 次不变」。
5. **取样必须限定作用域**：`document.querySelector('.answer__text')` 在第二发会读到**第一发的回合**
   （历史里躺着上一轮的答案块）。只盯最后一个 `article.answer`。

**同族第三枚是数值的**：`peak_len > final_len` **不是丢字**——peak 读 `.answer__text`（流式期的**原始
markdown**），final 读 `.answer__markdown`（落定后的**渲染文本**，`###` 与表格竖线被吃掉）。
2026-12-22 六发的 735→618 / 1237→973 / 166→147 / 199→182 全是这一件事，
所以这两个数**不可比**；任何「答案变短了」的脚本都错在这里。

同族一枚**不是 DOM 而是时区**的：顶栏「会话到期」在刷新后显示「未知」是**正确**行为
（`GET /v1/whoami` 的 `data` 键集八枚、不含 `expires_at`，那一格只活在登录那一发的响应里，
`AppShell.vue` 头注自己写了这条），而 `2026-12-21 04:37:15` 这种「比现在晚 8 小时」的读数是
naive UTC 被正确渲染成本地时刻——**别把它当 bug 修**，判据是拿 `docker exec` 读库里的原始串再对一次。

再一枚**不在 DOM 而在文档**的（2026-12-20 同一批资产的收口自查现量，判据是**人眼逐张 Read PNG**，
仓内无闸也不可能有望）：给截图写图注时，**读过组件不等于知道画面上是什么**。那一通 11 枚里四枚写歪，
三种坏法各不同——授权页拍的是**空账面**而注里写着「主体行 + `user:3` 名册富化」；文档页过滤器停在
「全部知识库」而注里写「选中知识库后」；问答落定那枚的「元信息格」在 800px 视口**以下**；
流式中那枚只写「引用按钮还没在场」，漏掉画面上真正那件事（正文是**未渲染的原始 markdown**，
`###` 与半截表格行直接可见——它是第 2 枚那条挂载时机的**可见后果**，值得进注）。
所以口径是：**代码读的是契约，像素读的是那一格世界**——空表、混排、折叠线以下这三类
只在某个世界里存在，组件里根本没有对应的东西可读。写注前先跑一遍视口，注按注的判据是「图里有这句话」，
不是「组件里有这个分支」。

## 一枚 int64 在界面上显示成 double（2026-12-22 格 18）

`meta` 帧的 `acl_version` 是 `services/acl/index_state.py:acl_version_of` 的返回，docstring 明写
「非负 int64」；而 `sse/frameParser.ts` 把它声明成 `number`、`features/chat/AnswerDoneBlock.vue`
直接 `{{ answer.meta.acl_version }}` 画出来。**JS 的 `number` 是 double**，安全整数上界
`Number.MAX_SAFE_INTEGER = 9007199254740991`，而真浏览器上六发都显示 `1011776668731441800`
——比上界大两个数量级。机制可当场复现（不必起服务）：

```
JSON.parse('{"v": 1011776668731441793}')  →  1011776668731441800
```

末尾那个 `800` 是 double 的**最短往返表示**，不是原值。所以：

- 界面上那一格**不能**拿去与 `chunk.acl_version` 或对账读数做等值比较（`2^53` 之上已被抹平）；
- 这是第 3 格那族的近亲：界面把后端的**账面坐标**改写成一个更好看而**不等价**的形式，而
  `vue-tsc` 只会说类型对（`number` 配 `int64` 在类型层没有任何告警），五道对拍闸也拍不到
  （键集与调用点都在场）——**只有真浏览器上肉眼看到那串数字才暴露**；
- **未验**：本通没取到服务端那一发的原值（要重起服务或读审计账），故只登记「显示值落在 `2^53`
  之上，因此不精确」，**不写「差了几」**。修法（签发方改发字符串，或前端 `BigInt` 透传）要连带
  `docs/api.md` 的帧字段表，属独立一格，至今未做。

## 静态挂载与部署形状的两个假象

- **dev proxy 下的「同源」是假的**。浏览器眼里的 origin 是 5173，cookie 语义与 dist 直连档不同，
  `__Host-` 结构性用不了；后端那发 `X-Accel-Buffering: no` 也不被 vite proxy 认，
  所以 **SSE 的 TTFB 在 dev 档不作数**。时序与同源两类读数只能落
  `KB_WEB_DIST=frontend/dist … make run` 那一档。挂载侧的口径（opt-in、保留命名空间现算、
  缓存头这对：`/assets/` immutable / `index.html` no-cache）在 `rules/http-entry.md`
  「静态挂载与 SPA fallback」一节，锚是 `tests/test_static.py`。
- **每个 asset 一条 `request` 结构化日志是已登记的观测噪音**，别在这一层加路径特判去过滤它——
  那会变成中间件之外的第二个真值源。收口属于观测面那一轮。

## 替身层（`frontend/src/dev/`）

- 装载条件只有一个：`import.meta.env.DEV` 为真时的**动态 import**（`main.ts`）。
  生产构建里 `dev/` 整族被摇掉，判据 1 的差集里它应当**在场于磁盘、缺席于产物**——
  这条是复核项，不是每次都跑。`tests/test_frontend_dev_seam.py` 钉的是源码级装载纪律。
- 替身只演**已登记的路径**，未命中放行进真 fetch 并 `declareDevGap`，横幅不可关闭。
- **CSRF 令牌走 `localStorage` 是「绕开」不是「修好」**：根因是「登录响应是唯一的令牌下发点」，
  属 B 组在册债。代价是新暴露面——一枚长期躺在 XSS 可读区的凭据。拿不到令牌时登出**降级**为
  「清本机态 + 跳 `/login`」，文案必须写「服务端会话未撤销，将随 TTL 失效」，**不许显示「已登出」**。
- 五道对拍闸（`tests/test_frontend_contract.py` 枚举镜像 / `tests/test_frontend_stub_contract.py` 键集 /
  `tests/test_frontend_stub_values.py` 回执值域 / `tests/test_frontend_values_contract.py` **调用点字面量** /
  `tests/test_frontend_stream_stub.py` 流式替身的帧键集与线格式）
  **全部是「读源码文本」型**：不执行替身、不起浏览器。键序、大小写、嵌套层级这类合法但漂的形状
  读不出来——这是它们的共同天花板。执行级那一半今天有载体而**不在门禁里**（见下「替身层演的是哪几种
  档位」末条的手工件），所以「替身字节能被读回」这句话今天仍是**跑过的人才知道**的事实。
- 第四道补的是一个**TS 结构上看不见**的家族：`shared/labels.ts` 的译名表声明成
  `Readonly<Record<string, string>>` 而不是 `Record<JobStatus, string>`，于是**没有穷尽性检查**——
  少一档、多一档、键名打错一个字母，`vue-tsc` 与 `vite build` 双双绿，而 `render()` 的宽进兜底
  会把它们全演成「原样显示」。立项那通现量到 `features/jobs/jobTone.ts` 的四枚状态集合里躺着
  五枚后端从不发射的名字（`queued` / `waiting` / `chunking` / `embedding` / `discarded`），
  已删；判据是「集合内每一档都必须在后端枚举里」+「每张表都必须登记在闸的名单上」（双向）。
  **写新表而不登记，闸当场红**——那才是这一族唯一的强制力来源。
- **同一族「读源码文本」的闸会把注释里的名字数成使用点**，而 `.vue` 的头注正是解释「为什么这里
  没开那个洞」该待的地方。实测（2026-12-18，问答历史明细页）：`features/qa/QaSessionPage.vue`
  头注写了那枚富文本属性的名字，`tests/test_frontend_markdown_gate.py` 的「数量恰好为一」
  就把一句解释数成了第二个 XSS 点。修法是让 `_code_text` 对 `.vue` 连 HTML 注释一起剥
  （Vue 3 编译期丢模板注释，`<!-- v-html -->` 结构上渲染不出来），**不是把注释改掉绕开闸**；
  配套 `test_the_html_comment_strip_keeps_real_sites_and_drops_prose` 给剥除式自己一次正负对照——
  否则「判据 3 期望零在场」这一发会因过剥而静默空转。代价一并登记：注释里留一段被禁 API 名
  不再被这一族抓到，那是死代码而不是漏洞。
### 替身层演的是哪几种档位（流式那一发 2026-12-22 起有了替身）

- **两枚缝而不是一枚**：`api/client.ts:setDevSeam` 交换的是**一次读满的** `{status, envelope}`，
  `sse/chatStream.ts:setDevStreamFetch` 交换的是**一条还在写的字节流**。刻意不合并——合成一个
  `respond()` 就得给「半开」造一个假形状。装两枚的地方仍是唯一一处（`dev/bypass.ts`），
  看守它的是 `tests/test_frontend_dev_seam.py` 的 `_SINGLE_CALL_ACTIONS`（按调用判、先剥注释）。
- **流式替身演什么**（`dev/streamFixtures.ts`）：两档都逐块发 `delta`、`meta.chain` 跟着请求换、
  正文每档带「替身」字样（挡的是**抄读数**不是 bug）、一个汉字被切在 chunk 边界上
  （`frameParser.ts` 立项的那条理由）、首字之前的两支（越界档位 422 + `problems[].field`、
  会话读不到 404）走**统一信封**而不是断流、停止那一支走 `AbortError` **拒绝**而不是自然收尾、
  未登记的路径当场抛。它交回来的仍是一枚真 `Response`，所以界面那四支判定跑的是**同一批代码**。
- **它不演什么**（`declareDevGap` 出声，是射程不是缺陷清单）：`error` 帧（两支触发都在真链路深处，
  编不出来 ⇒ 离线世界每一轮都是成功轮）、`ping`（`stream.py` 里 `ping_frame()` 有名字**零发射点**，
  演它就是演一条后端没有的通路）、引用与账目（本机没有可指的真块，`citations` 恒空、账目三格恒
  **null 而不是 0**，所以「展开引用」与降级标记在离线世界到不了）。**别把 `null` 画成 0**——
  那是规矩 10 在界面侧的同一格。
- **两档在替身层不分岔是刻意的**：2026-12-21 起帧形两档一致（`api/stream.py:meta_frame` 头注），
  2026-12-20 那批真栈读数写的「agent 档恒零 `delta`」按今天的服务端**是假话**。照旧读数写替身，
  离线世界就会演出一条真后端不走的路。分岔今天只落在 `meta.chain` 与正文两格上。
- **执行级读数住在一份手工件里，不在任何闸里**：`frontend/scripts/selfcheck-stream-stub.ts`
  跑的是生产 `streamChat` 本体（esbuild 打包后 node 直驱），证「替身字节能被 `frameParser.ts` 读回」。
  它**既不在 `make test`、不在 CI，也不在 `tsconfig.app.json` 的 include 里**（`vue-tsc` 不检查它）——
  理由与代价是：CI 的 backend job 不装前端依赖，而这一族既有纪律是「node 不在场就是红不是跳」，
  把它塞进默认门禁等于给全库加一个**静默跳过**的分支。所以它的读数只在有人跑过那一刻成立，
  形状同 `src/kb/tools/probe_*`（带前置、要人跑、退 0/1）。
- **手工件第 8 节起演「认不出的值」与「缺终帧」两族**（2026-12-22 格 19，26 项全绿）：
  第 9 格那条「认不出的枚举值原样显示」此前在流式这一族**一个载体都没有**——译名表声明成
  `Readonly<Record<string, string>>`，少一档 / 多一档 / 键名打错，`vue-tsc` 与 `vite build` 双双绿。
  现量到的形状是 `chain: 'hybrid'` 原样穿过 `frameParser` 而 `chatModeLabel('hybrid') === 'hybrid'`、
  `chatModeLabel('') === '（空值）'`，同时 `CHAT_MODES` 仍只两档——**认得出 ≠ 选得出**，
  并成一格就是给界面开一条「能显示而后端不发」的通路。
- **「缺终帧」那一支走的是硬失败，不是软提醒，而这条分派只有一枚载体**（2026-12-22 格 19）：
  `sse/frameParser.ts:finish(false)` 在 `terminalCount === 0` 时 `throw SseStreamViolation`，
  `sse/chatStream.ts` 把它收成 `onTransportError(code='stream_protocol_error')`，
  而 `AnswerDoneBlock.vue` 的 alert 与正文是**并列分支**（正文不被撤掉）。
  所以「不完整」与「没有」各有一支话术，`anomalies` 在这一支**恒空**——这是**分工**不是漏洞：
  两道变异各抓一半（改判成软提醒红 2 发、整段摘除只红 1 发），
  故不许把「有闸守着」写成一句（规矩 10）。
  **同一格留下一条硬判据**：写「这条通路静默失败」之前必须先跑一遍它——格 19 正是按「界面会演成
  答完了」立项并写了一处**结构上不可达**的修复（`finish` 先抛，抛了就到不了那段 `if`），
  由手工件那发 FAIL 抓出来并当场撤销。这是「拿证据缺口填一个肯定句」那一族在本册的第三次
  （前两次：把已量到写成主张、把「没有用例覆盖」写成「契约允许的形状」，后者在
  下面「问答面那两格事实」一节）。

## 问答面那两格事实，与 2026-12-22 起在场的帧载荷键集闸

**两格互不顶替**：请求体的 `mode` 是「要哪条链」，`meta.chain` 是「走了哪条链」，
`AnswerDoneBlock.vue` 的元信息格只许读后者。**把回显客户端选择画进元信息格，`vue-tsc`、
八道前端闸（判据 `ls tests/test_frontend_*.py | wc -l`）、`make test`、判据 1 与 2 全绿**——它与 `ChatPage.vue` 那句曾为假的「本界面没有历史读端」
同族：文案与「读哪一格」不在任何闸的射程内，只能靠人看。本批能钉的只有两件事——
词汇表只有一份（选项由 `CHAT_MODES.map()` 派生）与键集相等（`FRAME_TRUTH`）。

- **限定必须跟着写，否则这句话本身是假话**（2026-12-22 现量 `api/chat.py`）：两格今天**恒等且
  分岔结构上不可达**——分派与签发读的是同一个值，而「说 `agent` 而装配件缺席」是裸 `RuntimeError`
  （→ 500）而不是回落。所以那条分工目前是**权威来源**的区别，不是两条已观测到的不同读数。
  **读到「没有用例覆盖」不许写成「契约允许的形状」**：「没有用例」不等于「没有通路」，
  这一发是本批自己写下又当场否证的（过程在 `docs/progress/p8-round3.md` 格 13 §3 第一条）。
- **`chain` 不落库**（`db/models/qa.py` 与 `services/qanswer/` 对 `chain` 零命中）⇒ 历史面读不到
  「这一条是谁答的」，刷新即失去读数。别在界面写「历史里也能看出链路」。
- **帧里的枚举值标 `string` 而不收窄**（判例 `DoneFrame.role`、`MetaFrame.chain`）：在这里收窄等于
  假设后端永不下发名单外档位，而那个假设破了的症状是 **TS 编译期炸**而不是界面上说错话。
  认出是哪一档住 `shared/labels.ts` 的宽进兜底；同一族的入参标 `string` 而非可空——
  `meta_frame` 的 `chain: str` 是必填参数，留可空就是留一条「服务端没写也说得出」的通路。
- **档位是逐请求的，所以 `useChatRun` 的 `mode()` 是取值函数而不是快照**：composable 在页面装配时
  就建好，而档位用户随时会切；发 `ask()` 每问现取。传快照的症状是「切了档而下一问还是旧链」。

帧载荷键集闸（`tests/test_frontend_values_contract.py` 的 `FRAME_TRUTH` 一族）有四条口径：

1. **契约块有形状互斥的两种，别指望一条正则通吃**：数组族是**值域**（`= [`），标量族是**后端入参
   缺省值**（`= '`）。**互斥就意味着「同名既在数组族又在标量族」这条判定没有执行者**——
   留着它是给自己看的一行死代码，按「零执行者的判定要删而不是留解释」处理
   （判例 `docs/progress/p8-round3.md` 格 10 那一课，本批是第二次兑现）。
2. **量词少写一个，整族会静默读空集**：`_IFACE_MEMBER` 首版把可选问号写成必有
   （`(?P<optional>\?)` 而非 `(?P<optional>\?)?`）。症状不是报错而是三支同红、红话是
   「界面独有 []」——**空集读起来像「前端把成员删光了」，不像「闸瞎了」**。守卫是一发独立用例，
   判「每一枚点名项都读到 ≥1 个成员」+「解析出的 interface 数等于两张名单之和」。
3. **一发里的第一条 assert 会遮蔽其后所有判定**：非空判定原本并在译名表那一发里，而该发第一条
   在 RED 期**必然先红**——于是「判据刚写完、还没人验过」这个最需要它的时刻恰好是瞎的。
   处置是**拆成独立一发**，不是调顺序（换个先发红就重现）。
4. **盲区要明写而不是留给读者**：键名之外的**类型与可空性本族不钉**——`AnswerOutcome.requested_model`
   与 `model` 在默认值上是空串 / `None`，而 `frameParser.ts` 把两格声明成非空 `string`，
   生产路径今天会不会交出 `null` 没量过；`FrameSink` 全是方法，成员解析结构上读不到，
   于是登记在 `FRAME_INTERFACES_NOT_PINNED`（**「不钉」而不是漏了**）。
5. **`CHAT_MODES` 与 `SSE_FRAME_NAMES` 是「非枚举的真值源」**（`api/chat.py:ChatMode` 是一枚
   `Literal`，按 `get_args()` 现量而不抄字面串）：它们**不进** `_truth_classes()`——那张表只服务
   「`db/models/enums.py` 每族要么镜像要么声明不消费」。`api/enums.ts` 头注原写「后端枚举 value 的
   手抄镜像」在同一文件里已数错两次，2026-12-22 改口为「后端下发取值的手抄镜像」。