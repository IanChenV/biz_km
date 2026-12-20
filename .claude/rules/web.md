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
  于是「菜单入口已解禁 + `make frontend-build` 全绿」可以与「产物里根本没有那个页面」同时成立
  （2026-12-18 实测：四面未登记进 `router.ts`，类型门与构建双双绿，产物 `sources` 里少 20 枚模块）。
  症状不是红，是点进去由兜底页说「这一格不在已交付的界面里」——**误导，不是失败**。
- **`components.d.ts` 是自动引入的产物且自带 `@ts-nocheck`**，所以它不校验登记名是不是真导出；
  `AntDesignVueResolver` 对认不出的 `a-xxx` 标签**既不登记也不报错**，构建照过（同一批实测：
  野标签 `<a-bogu-spline />` 插进在用组件里，`make frontend-build` 仍绿）。

四条判据，跑起来都不贵：

1. **接线**：`npx vite build --sourcemap` 后读 `dist/assets/*.js.map` 的 `sources`（相对 `dist/assets/`，
   即 `../../src/...`，按 `startswith("../src/")` 抽会得到恒 0 的假读数），
   取「磁盘自有 `.ts`/`.vue` 模块」与「产物自有模块」的**双向差集**。不在产物里又不是刻意的，就是没接线。
   差集里应当**只剩** `api/search.ts`（零消费方，在册）、`dev/` 四枚（刻意被摇掉，见下）、
   以及 `env.d.ts`（环境声明文件，结构上不可能进图，**不是**未接线）。
2. **组件登记**：抽 `components.d.ts` 的 `^    A\w+:` 与 `frontend/src/**/*.vue` 里的 `<a-[a-z-]+`，
   归一是「`A` 前缀 + 各段首字母大写」（`a-typography-text` → `ATypographyText`）后取双向差。
   枚数**只作当次现量、不作常数**（它在涨，且涨的是页面而不是这条判据）：最近一通 2026-12-19
   量到 **24 / 24**，双向差集皆空。**少了那枚 `A` 前缀会得到两个不相交的等长集合**——
   那是判据自己写歪，不是世界坏了，所以这一族第一次跑要拿「已知在场的一枚」正对照。
3. **中文哨兵不许用 grep 产物判定**：esbuild 默认 `charset: 'ascii'` 把非 ASCII 转义，
   中文串在 dist 里恒 0 命中——那是转义不是缺席。要判「某段文案/某个模块进没进产物」走判据 1。
4. **改动面同批**：`router.ts` 的子路由、`AppShell.vue` 的 `delivered`、`docs/progress/p8-round1.md`
   的逐面清单是**一件事的三处**，改一处就欠两处。（那句话原写「六面清单」，2026-12-18 问答历史
   那一面进来后就不覆盖全表了——多出来的一面有独立路由与独立端点，不是问答面的一格。
   同批改口的还有 `CLAUDE.md` 与 `README.md`，三处都改比只改这里便宜。）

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
   **那句「只有四枚」从写下到 2026-12-18 为真**，第五枚随历史读端进来时把 `envelope.ts` 的 `Meta`
   与 `rules/http-entry.md` 的同款句子一起顶了；判据与改口记录在 `rules/http-entry.md`。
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
   **这一格 2026-12-18 起有库侧读数而不是推理**（`tests/test_api_qa_sessions_mysql.py`）：严格模式下
   成员外的值根本写不进（退 1265），摘掉 `STRICT_TRANS_TABLES` 才静默折成**空串**（现量
   `("", 0)`）。所以两种部署给界面的是两种脏值——**空串与脏串都要走「∉ 放行集」**，
   而「`=== null` 才隐藏」在两侧都是错的，因为库里压根没有 null 那一档（列是 NOT NULL）。
   同库另量一条更隐蔽的：省略 NOT NULL 的 ENUM 列**不报错**，MySQL 给它隐式默认 = 成员表第一个
   （`role` → `'user'`、`channel` → `'web'`）。于是「写方没填」与「写方填了首档」在库里同形，
   界面无法区分——所以 `features/qa/QaHistoryPage.vue` 头注那句「`channel` 今天恒 `web`」的
   **理由要补一半**：不只是零写者，写方省略那一列时库自己也折成首档。

## 模板吃到的可能是 ref 对象，而不是布尔值

`<script setup>` 只给**顶层绑定**脱壳。composable 返回的是普通对象（`const kb = useKbList()`），
于是模板里的 `kb.loaded` 是一枚 `Ref<boolean>` 而不是布尔值——**对象恒真**：

- `v-if="kb.hasMore"` 永远成立，那句话从此常驻，与数据无关；
- `v-if="!kb.loaded"` 永远为假，那个降级分支**结构性不可能命中**；
- 同一份状态在 `<script>` 里读必须写 `kb.loaded.value`，在模板里也必须写，**两边同一个规矩**。

没有任何一道门拦得住它：`vue-tsc` 给 `v-if` 的表达式做的是「任意表达式」判定，`Ref<boolean>`
不是类型错误；`make test` 一行 `.vue` 都不读；第一节那两条判据看的是模块图与组件登记，
不看表达式。所以这一族的错**只在人眼看真浏览器时暴露**，而真浏览器那一档今天仍欠（#11）。

现量一发（2026-12-19 本批修掉）：`features/documents/DocListPage.vue` 的
「知识库名单还有更多没列出来」就是这么常驻的——`v-if="kb.hasMore"` 改成 `kb.hasMore.value`
之后它才真的按数据出现。

复扫判据（形状式，且**必须剥注释**——本仓的解释性注释正好在写这句话，不剥会抓到它自己）：
模板段里 `kb.<小写名>` 后面既不跟 `(` 也不跟 `.value` 的，就是待审。2026-12-19 现量 **0**。
两种不在射程内、别当命中数：HTML 注释里的示例串（编译期就丢了）；
`kb.reload()` 这类**方法**——只有 ref 状态要脱壳，函数不用。
`kb` 是今天唯一的嵌套来源，**新增第二枚 composable 对象时要把它一并加进那条字符类**，
不加就等于看不见（与 `tests/test_frontend_form_gate.py` 那种「全仓再无 `@finish` 就主动红」的
黑名单式纪律相反，这里没有现成的红可依赖）。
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
  带 `:model="form"` 出 `POST /v1/auth/login` 200 并落 `/chat`，摘掉后 `requests []` 且停在 `/login`。
  **`vue-tsc` 抓不到它**（`npm run build` 两通都绿，且 `components.d.ts` 自带 `@ts-nocheck`），
  所以判据只能按源码结构建：`tests/test_frontend_form_gate.py`——凡绑 `@finish` 的 `<a-form>`
  必须同标签绑非空 `:model`，并在「全仓再无 `@finish`」时**主动红**而不是静默空转。
  同族读法：`AntDesignVueResolver` 对野标签既不登记也不报错（见本文件第一节），
  组件层的「绿」从来不是通路存在的证据。
- **上限一类数字不许抄第二份**（上传体积 `UPLOAD_MAX_BYTES`、`reason` 列宽 255、下拉分页
  `ROSTER_DROPDOWN_PAGE_SIZE`）。界面写死一个数，就随 `.env` 与迁移漂，漂了以后是「本地放行、服务端 422」。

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
- 四道对拍闸（`tests/test_frontend_contract.py` 枚举镜像 / `tests/test_frontend_stub_contract.py` 键集 /
  `tests/test_frontend_stub_values.py` 回执值域 / `tests/test_frontend_values_contract.py` **调用点字面量**）
  **全部是「读源码文本」型**：不执行替身、不起浏览器。键序、大小写、嵌套层级这类合法但漂的形状
  读不出来——这是它们的共同天花板。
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