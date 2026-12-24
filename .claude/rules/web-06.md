---
paths:
  - "tests/test_static.py"
  - "tests/test_frontend_dev_seam.py"
  - "tests/test_frontend_contract.py"
  - "tests/test_frontend_stream_stub.py"
  - "tests/test_frontend_stub_values.py"
  - "tests/test_frontend_markdown_gate.py"
  - "tests/test_frontend_stub_contract.py"
  - "tests/test_frontend_values_contract.py"
---
# web · 第 06 片（自动分片，内容逐字搬自 `web.md`）

> 母文件 `web.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- 这是第 3 格那族的近亲：界面把后端的**账面坐标**改写成一个更好看而**不等价**的形式，而
  `vue-tsc` 只会说类型对（`number` 配 `int64` 在类型层没有任何告警），对拍闸族也拍不到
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
- 对拍闸一族（**本句刻意不写枚数**：引它一律现量 `ls tests/test_frontend_*.py | wc -l`。
  2026-12-23 前本句写「五道」而散在多份片里长期未抬，2026-12-24 起改成「不写数」——
  机制与教训的正文在 `web-10.md` 末条）。
  这里逐枚点名的是**拍契约与替身**那一组（`tests/test_frontend_contract.py` 枚举镜像 /
  `tests/test_frontend_stub_contract.py` 键集 /
  `tests/test_frontend_stub_values.py` 回执值域 / `tests/test_frontend_values_contract.py` **调用点字面量** /
  `tests/test_frontend_stream_stub.py` 流式替身的帧键集与线格式）；
  另几道按主题另片登记：表单闸与 `v-if` 那一族在 `web-03.md`、开发接缝在本片首段、
  markdown 渲染闸在本片下方那格、**归因榜闸在 `web-10.md`**、
  **抄来的上限数字在 `web-04.md`**（`tests/test_frontend_stub_limits.py`，2026-12-24 格 46）。
  **全部是「读源码文本」型**：不执行替身、不起浏览器。键序、大小写、嵌套层级这类合法但漂的形状
  读不出来——这是它们的共同天花板。2026-12-24 那一枚新闸把**射程**抬到了数字上（此前「不拍数字」
  是全族共同的缺口，正文在 `web-04.md` 档 2），**天花板没有因此动过一格**：它也不执行替身。执行级那一半今天有载体而**不在门禁里**（见下「替身层演的是哪几种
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
