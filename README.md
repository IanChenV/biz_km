# biz-km

企业级智能知识库：把散落的制度文档、台账、手册导进来，做成**带权限**的混合检索与 RAG 问答。
身份与组织树**自建**（本项目自己维护用户与部门树，不接任何外部 IdP），模型统一走阿里云百炼。



> 2026-12-15 换过一次前提：企业微信 / 钉钉 / 飞书三家 IM **全部移出范围**——登录、通讯录同步、
> 变更回调、机器人入口整族作废，不是延后也不是换一家。P7 因此改成「自建身份、组织与登录」，
> P8 改成「自建 Web 界面」，逐条见下面的阶段表与 `docs/progress/p7-round2.md`。

> 本文件面向人：这里跑什么、怎么跑、结论验到哪一层、哪个事实的真值在哪份文档。
> 给编码代理看的跨层规矩在 [CLAUDE.md](CLAUDE.md)，两边口径应当一致；
> 发现不一致时**以代码为准**并回头修文档。

## 演示

三类资产：**一组真截图 / 两段录屏（一发问答的短片、十面连续的长片）/ 一条 curl 直达的答案流**。
它们拍自真进程，不是替身层的渲染稿——真 headless Chrome、真 uvicorn、真 MySQL 8.4、
真 Milvus standalone、真百炼。

**出处（provenance，按批点名）**：各批共用同一个隔离栈世界——租户 `p8web`、知识库 14「测试企业」
（星河十份制度文档、135 块）、生成 `qwen3.8-flash` + 嵌入 `qwen3.7-text-embedding`、
向量集合 `MILVUS_COLLECTION=kb_p8w_chunks`；身份档**不是各批共用的一格**——2026-12-20、
2026-12-22、2026-12-25 三批走 `IDENTITY_SOURCE=session`，2026-12-23 那一批走
`trusted_headers`（理由见下面那一段）。
- **2026-12-20 那一批（前八面 + 录屏）**：服务端口 8010。
- **2026-12-22 那一批（第九面 MCP 服务，四张）**：服务端口 **8020**，是当前树自起的进程
  （8010 那个进程早于 MCP 那一族路由，在它上面根本看不到这一面）；
  依赖（MySQL / Milvus / RustFS / 百炼）仍复用 8010 那套容器。
  声明是进程 env 而非库里的行，所以这一批的「配置」住在启动它的那条命令里：
  三台 `demo` / `vault` / `ghost`（前两台是真 stdio 子进程，第三台故意指一枚不存在的可执行文件），
  放行集 `demo_ping, demo_echo_text,vault_ping,crm_search`——`crm_search` 也故意不属于任何一台，
  于是页面上那条黄色告警与「落空的放行行」两格都有真读数。
  **这一批含一笔写库动作**：为拍 403 那一档，在租户 `p8web` 下建了成员 `webmember`
  （`POST /v1/users`，`user_id` 62）——口令是量具现生成的随机串、只活在 `/tmp` 的临时文件里，
  不进仓也不进画面；它此后常驻在那个演示世界里，删它要单独一笔。
- **2026-12-23 那一批（第十面归因榜，一张）**：服务端口仍是 **8020，但是另一个进程**——
  跑当天那棵树（含在线归因那七笔改动），依赖仍复用同一套容器。
  **身份档换成了 `trusted_headers` 而不是 `session`**：上一批为拍 403 建的临时成员，其口令只活在
  `/tmp` 的临时文件里而那份早已不在，于是这一批不再去改任何用户凭据，改用开发期接缝那档；
  代价是**「登录之后才看得见榜」这句话在这一批上没有读数**，只有 2026-12-22 那批的 `session` 档算数。
  **这一批含两笔真库动作**：① 演示库 `kbp8w-mysql` 里的 `kb` 被 `alembic upgrade head` 从 0007
  推到 0009（新表 `qa_retrieval_trace` + `qa_message.request_id` 列；**downgrade 未复核**）；
  ② 画面里那一次问答是真写进去的（`session_id` 90、`message` 261/262、榜 35 行），
  它此后与那个演示世界同在。**脱敏复核口径与前两批一致**：这一张画面上只有租户标识、用户名、
  文档标题与分块序号，零 cookie / 零 token / 零 key，且榜刻意不渲染正文（那一格由闸钉着）。
- **2026-12-25 那一批（十面连续长片 `walkthrough-full.mp4`）**：服务端口回到 **8010**，
  但那是当天按台账 格 50 那份配方重起的进程（依赖是重启后的同一套 `kbp8w_*` 容器），
  前端产物也重建过一次——旧 `frontend/dist` 里根本没有第十面。
  **这一批含三笔真库动作，且不回滚**：① 演示世界里 `webadmin` / `webmember` 两行口令被重写
  （旧口令是 2026-12-23 的临时件，那份明文已随 `/tmp` 清理而失效，不重写就走不进 `session` 档），
  明文只落 `/tmp/kbp8w-demo-creds`（0600）；② MCP 声明从空串加到两台（一台是仓内真 stdio 夹具
  `tests/mcp_demo_child.py`，一台故意非零退出），命令串会画在界面上，所以画面自证「这是夹具不是业务系统」；
  ③ 三通录屏共写进六发真上游问答（`qa_message` 140→158、`qa_retrieval_trace` 35→175）。
  **这一批没走哨兵**：两台声明里都没有 `env` 值可塞，画面上出场的仍是键名与命令串本身。
  逐格读数与三处自证伪在 `docs/progress/p8-round3.md` 格 50。

**这批资产不在 `make test` 里，也没有任何门禁钉着它**：它是给人看的样子，不是判据；
下面「这一节不证明什么」那一格列出它挡不住的结论。
入库前逐帧复核过脱敏——录屏里登录那一段口令是**掩码点**，登录页截图是空表单，
画面上的明文只有租户标识与用户名（不是凭据），零 cookie / 零 token / 零上游 key。
**但第九面那两张主画面另带一枚位置信息**：`AGENT_MCP_SERVERS` 的 `command` 与 `cwd` 就是本机仓目录，
于是画面上出现一个含用户名的绝对路径。它不是凭据，**而「零凭据」不等于「零个人信息」**——
要把这份资产推到公开位置，先把那两台的声明换成 `command: python3` 且不设 `cwd`（页面会改画
「工作目录：继承本进程」）重拍，别拿现在这两张当对外版本（登记在 `docs/progress/p8-round3.md` 格 24 §7）。
**第九面那四张额外过了一道哨兵**：`vault` 的 `env` 里塞了一枚随机哨兵值（`${KB_DEMO_SECRET}` 形状，
由上游在 spawn 期展开），事后扫 30 份落盘件（应答 JSON、SSE、服务端日志、浏览器快照）
**零命中**——页面上出场的只有键名 `KB_VAULT_TOKEN`，那正是这一面要演示的形状。
**站外那一发是副本不是出处**：录屏的正本随仓库走（`docs/demo/walkthrough.mp4`，站外那份**只对应这一片**，
新的 `walkthrough-full.mp4` 没有站外副本），B 站那份由仓外账号托管，
封面图复用下面「面与截图清单」表里问答·落定那一行的截图、**仓内没有新增任何二进制**。本节所有结论都不靠访问外部页面取证——
那页上的元数据此后未复验，所以这里不引它。

### 面与截图清单

十面 = 登录 / 外壳 / 问答 / 问答历史 / 知识库 / 文档 / 授权 / 审计账 / MCP 服务 /
**问答的归因榜**（挂在问答历史明细页里，不是第十枚侧栏入口——所以「侧栏五枚」那句仍然成立）。
问答面给了三张（流式中、落定、展开引用），审计面给了两张（列表、一次请求的轨迹），
MCP 面给了四张（主画面 / 403 / 过期列表上的 404 / 空声明），归因面一张，
所以一共**十六张，十面齐**（张数是计数债，现量判据 `ls docs/demo/*.png | wc -l`；
**小节名刻意不带枚数**——上一次它叫「九个面，十五张」，补两张图就要改标题并同步 4 处活指针
（分布在 3 份文件），2026-12-23 收掉这笔会自己变旧的债，见 `docs/progress/p8-round3.md` 格 27 §11 末；
**面数没有任何闸读**，理由见 `.claude/rules/web.md` 的判据那一节）。
**但「齐」只到画面这一层**：前十一张拍于 2026-12-20 的 8010，第十二到第十五张拍于 2026-12-22 的 8020，
第十六张拍于 2026-12-23 的 8020（**是另一个进程**，跑的是当天那棵树），
三批之间隔着限流、agent 逐块流式、第 9 面接线、在线归因四批改动的回执，**没有一批是另一批的复跑**；
而十面在**真进程栈那一档**（`*_server.py` 那一族）仍零读数——那是一档门禁，不是画面。

| 面 | 图 | 这一张在看什么 |
|---|---|---|
| 登录 | ![登录页](docs/demo/01-login.png) | 独立整屏、无注册入口；空表单，资产里不出现任何凭据 |
| 外壳 | ![登录后外壳](docs/demo/02-shell.png) | 侧栏五枚入口 + 顶栏身份格（`用户 37` / `超级管理员`） |
| 问答·流式中 | ![答案流式进行中](docs/demo/03-chat-streaming.png) | 真中间态：正文此刻是**未渲染的原始 markdown**（`###` 与半截表格行），停止按钮在场、引用还没长出来 |
| 问答·落定 | ![答案落定](docs/demo/04-chat-answer.png) | Markdown 表格已渲染、正文带 `[2][3]` 角标；顶栏还挂着登录那一发拿到的到期时刻（刷新后变「未知」——`whoami` 不返回它） |
| 问答·引用 | ![展开引用](docs/demo/05-chat-cites.png) | 五条来源的标题 / 小节路径 / 块类型 / 块序，加元信息格（正常回答 · 模型 · 令牌入出 · 耗时）——答案能追到出处 |
| 问答历史 | ![历史会话](docs/demo/06-qa-history.png) | 只读自己的会话；列表不给总数（后端信封没有 `total`） |
| 知识库 | ![知识库列表](docs/demo/07-kb.png) | 列表与建档入口；这一屏两行都是「启用」，页头那句「归档的库也在列表里」是**判定**不是画面 |
| 文档 | ![文档列表](docs/demo/08-documents.png) | **未按库过滤**时两个库混排；页头自己写了「这张表没有状态列」——列表端点不读那三枚枚举 |
| 授权 | ![文档授权](docs/demo/09-acl.png) | 空账面：「这篇没有显式授权。这不等于谁都不可以读」+「这一张表是账面，不是生效集」；撤销只按编号，没有按主体的入口 |
| 审计账 | ![审计账列表](docs/demo/10-audit.png) | 按条件读；这一族不给总数 |
| 审计轨迹 | ![一次请求的轨迹](docs/demo/11-audit-trail.png) | agent 档那一发的工具轨迹：`kb_search` · 第 1 步 · 982 ms · `query=<masked:21 chars>` |
| MCP 服务·主画面 | ![三台声明与两栏账](docs/demo/12-mcp-servers.png) | 同一台在**两栏里两个时刻**：`demo` 的「上一轮问答」是 22:37:10 / 412 ms，「手点探针」是 22:36:54 / 539 ms——两栏合不起来正是这一页存在的理由；`ghost` 那一行两栏都红，且只有它交出「失败跳 `initialize`」；`vault` 的 env 格出场三枚键名标签加一句「只有键名，值一次都不出场」；黄色那条点名 `crm_search` 不属于任何一台声明 |
| MCP 服务·403 | ![成员看到的这一页](docs/demo/13-mcp-403.png) | 顶栏是「演示成员 / 成员」，侧栏连审计账与 MCP 服务两枚入口都不在场，但直接输地址仍到得了这一页：三条告警叠着（进程级事实 / 不在放行集 / **这一页没读出来** `permission_denied` + 一枚排障码），表体那句是「还没读到数据」而不是「一台都没配」。**注意第二条告警说「探针按钮已禁用」而画面上并没有按钮可禁用**——读端与写端同受一枚放行集，成员连列表都拿不到，所以那一支在真栈上是走不到的防守支（`docs/progress/p8-round3.md` 格 24） |
| MCP 服务·过期列表上的 404 | ![列表是重启前那一页](docs/demo/14-mcp-stale-404.png) | 页面还挂着重启前的三行，进程已换成空声明——点探针拿到 404，文案是「配置里没有这一台——注意服务端不回显那串名字」；那条 allowlist 告警仍在场，因为它出自上一次成功的读取，不随探针失败清空 |
| MCP 服务·空声明 | ![这个进程没配 MCP](docs/demo/15-mcp-empty.png) | 只剩一条蓝色告警 + 表体那句「这个进程没有配置任何 MCP 服务（`AGENT_MCP_SERVERS` 是空的，或压根没设）。这是一次成功的读取，不是故障。」——读失败与没配在这一页是两个画面 |
| 问答的归因榜 | ![一次问答的四档名次](docs/demo/16-qa-trace.png) | **这批资产里第一张带可核对中间量的**：榜交回 4 档 / 35 行，`dense` / `sparse` / `fused` 各 10 名并标「榜上只留前 10 名，第 11 名之外还有东西」，而 `reranked` 5 名标「这一档一共 5 名，没被榜宽截过」——**两句不并排在一起就看不出这是两种事实**；`kept` 逐档 4 / 3 / 4 / 5；排障码那一格是真值不是替身串。**这组数与库里那一行逐字对上**（`qa_retrieval_trace` 那一枚 `message_id` 下 35 行、`reranked` 的分块号顺序与 `qa_message.citations` 的 1..5 同序），对账过程与三向读数在 `docs/progress/p8-round3.md` 格 27。**三条口径别读漏**：定高视口 1440×1100（榜整块滚进画面后拍视口，不是元素级截图）；这一发的身份走 `trusted_headers` 那道网关契约而**不是真登录**（演示世界的口令临时件已随 `/tmp` 清理，我们没有为了画面出现去改用户库里的凭据），故「登录之后才看得见榜」仍只有 2026-12-22 那批读数；它是**取证不是门禁**——零断言、无自动化复核 |

十六张里有三张是 **1440×1100**：第九面的 `12-mcp-servers` / `14-mcp-stale-404`（1440×900 下那张表
要纵向滚，第三行 `ghost` 连不上那一档在折线以下只露出 45px——量具读数与列宽的来由在
`frontend/src/features/mcp/McpServersPage.vue` 的列定义注释与 `docs/progress/p8-round3.md` 格 24），
以及第十面的 `16-qa-trace`（归因榜要把四档一次收进画面，含最下面那条「第 11 名之外还有东西」）。
**其余 1440×900。** 这两档的枚数是计数债，现量（只读 PNG 头，不依赖 macOS 专用件）：

```bash
python3 -c 'import struct,glob;[print(p, *struct.unpack(">II", open(p,"rb").read(24)[16:24]), sep="\t") for p in sorted(glob.glob("docs/demo/*.png"))]' | awk '{print $3}' | sort | uniq -c
```

### 录屏：一发问答一直走到工具轨迹

<video src="docs/demo/walkthrough.mp4" controls width="840"></video>

不能内嵌播放的环境走仓库内那份：[docs/demo/walkthrough.mp4](docs/demo/walkthrough.mp4)
（25.44 秒、1280×800、H.264 / mp4、351 KB）——**它是这一段素材的仓内正本**
（十面连续那一片另有一枚，见下面「录屏：十面一次走完」）。

同一份素材的站外副本（B 站，`BV1FPUxzjEQV`）——**点封面图直接到那一页**：

[![B 站 walkthrough：一发问答从登录一直走到工具轨迹（BV1FPUxzjEQV）](docs/demo/04-chat-answer.png)](https://www.bilibili.com/video/BV1FPUxzjEQV/)

图片被挡的地方留一条文字链接：**[B 站：walkthrough（BV1FPUxzjEQV）](https://www.bilibili.com/video/BV1FPUxzjEQV/)**。

**为什么站外那一发是「图片套链接」而不是播放器**：`<video src>` 要的是一根媒体流，而 B 站那个地址
是一页 HTML，它的真实视频地址是带时效的 CDN 直链，抄进标签迟早坏；官方嵌入件是 `iframe` 播放器，
但**本 README 的主要读者在 GitHub 上，而 GitHub 的清洗器会剥掉 `iframe`**——那一格会整块不渲染。
`[![图](图路径)](链接)` 只用到 `<a>` 与 `<img>`，是最不受平台脾气的一种写法。
**这三句是按平台行为写的判断，本仓没跑过渲染对拍**（不访问外部页面取证），所以它们是可被推翻的判断、
不是读数。仓内 `<video>` 那一发不受影响——**正本始终是 `docs/demo/walkthrough.mp4`**。

封面图**不是新拍的资产**，是复用上面「面与截图清单」表里**问答·落定**那一行的图（`docs/demo/04-chat-answer.png`）：
好处是仓内零新增二进制、封面与内容必然同源；代价是**它不长成一张封面**（没有播放键、没有标题字）。

**README 从此对第三方站点有两条外发依赖**（封面图那一发链接与文字链接，指向同一页），
那页不在本仓控制内，被删、被转码、被地区限制都不会有任何测试变红（见下面「这一节不证明什么」）。

次序是：登录 → 选知识库 14 → 提一发采购问题 → 看它流式吐字 → 落定后展开引用 →
进审计账 → **把动作名过滤成 `agent_tool_call`** → 按条件读 → 看这一次。
最后一格是本轮（P8 第二轮格 5）交付的那一半入口：工具轨迹页。

### 录屏：十面一次走完（另一枚，不替换上面那一片）

<video src="docs/demo/walkthrough-full.mp4" controls width="840"></video>

不能内嵌播放的环境走仓库内那份：[docs/demo/walkthrough-full.mp4](docs/demo/walkthrough-full.mp4)
（84.24 秒、1440×900、H.264 / yuv420p / 无音轨 / `+faststart`、1.18 MB）。

**两片分工**，别拿其中一片当另一片的替代品：

| 片 | 时长 | 射程 | 它擅长交代的那件事 |
|---|---|---|---|
| `walkthrough.mp4` | 25.44s / 1280×800 | 问答那一发从头到尾 | 「一句话怎么变成一条工具轨迹」——薄、快、适合放进正文 |
| `walkthrough-full.mp4` | 84.24s / 1440×900 | **十面各走一遍** | 「这套界面到底有几面、每面画的是什么」——长、一次看完 |

次序：登录 → 外壳 → 固定管线问答（流式中间态 + 落定 + 展开引用）→ 切智能体链再问一发 →
问答历史 → 会话明细与**归因榜四档** → 知识库 → 文档列表 → 文档详情 → 文档授权 →
审计账列表 → 一次请求的轨迹 → MCP 服务（两档探针各点一次：一台接通、一台连不上）→ 退出。

**它比截图多证的那半格**：截图是十个孤立的定格，这一片是**同一枚会话、同一次登录把它们连着走通**——
包含那张 1440×900 装不下的东西只能靠滚动出现在画面里（MCP 表末行），而第 10 面那四档名次榜
在此前的资产里只有一张 PNG，这一片里它是从「点开展开」长出来的。

脚本随片入库，是**取证件不是门禁件**：零断言，跑它只为产出影像。为什么每一枚选择器长那样，
写在文件头（`.claude/rules/web-05.md` 那批 DOM 事实的落地）；三通读数与两处自证伪在台账 格 50。

```bash
# 需要真栈在跑、凭据件在位（口令绝不写进脚本，这个仓是公开的）
DEMO_BASE=http://127.0.0.1:8010 DEMO_CREDS=/tmp/kbp8w-demo-creds DEMO_DWELL=3000 \
  node docs/demo/record-walkthrough-full.mjs
```

### curl 直达的答案流

先登录拿票（口令只在 `make bootstrap` 时由运维在 tty 上设，这里用 `<你的口令>` 占位）：

```bash
curl -s -c /tmp/kb-jar.txt -X POST localhost:8010/v1/auth/login \
  -H 'content-type: application/json' \
  -d '{"tenant":"p8web","username":"webadmin","password":"<你的口令>"}' | jq
```

然后那一发问答——**curl 侧必须 `-N`**，否则 SSE 会被攒到最后一次到齐，看着像「没有流式」：

```bash
curl -sN -b /tmp/kb-jar.txt -X POST localhost:8010/v1/chat/stream \
  -H 'content-type: application/json' \
  -d '{"question":"普通员工去上海出差，酒店每晚住宿上限是多少？","kb_ids":[14]}'
```

真回执（2026-12-20 落在 8010 上那一通，逐字捕获 14 帧：1 `meta` + 12 `delta` + 1 `done`；
下面 `delta` 留前 6 帧、`done` 按字段裁剪，裁剪不影响任何一帧的形状）：

```text
event: meta
data: {"session_id":39,"message_id":129,"model":"qwen3.8-flash","acl_version":1011776668731441736}

event: delta
data: {"text":"上海"}

event: delta
data: {"text":"属于一线城市，普通"}

event: delta
data: {"text":"员工在该"}

event: delta
data: {"text":"类城市出差"}

event: delta
data: {"text":"的酒店"}

event: delta
data: {"text":"每"}

...（另 6 帧 delta，含把角标一段段吐出来的 `[1][`、`][3]`、`。`）

event: done
data: {"content":"上海属于一线城市，普通员工在该类城市出差的酒店每晚上限为 600 元 [1][2][3]。",
       "model":"qwen3.8-flash","requested_model":"qwen3.8-flash",
       "is_degraded":false,"refusal_reason":null,"degraded_codes":[],
       "citations":[{"number":1,"chunk_id":75,"document_id":20,"ordinal":9,"kind":"table",
                     "heading":"3. 酒店标准",
                     "section_path":"星河科技差旅预订与出行管理办法 > 3. 酒店标准"},
                    ...（共 5 条，此处留第 1 条）],
       "tokens_input":1240,"tokens_output":29,"latency_ms":2108}
```

三件事在这一发里能直接看见：**`meta` 先回**（会话与消息编号在答案之前落库）、
**角标是随流长出来的**（`[1][` 与 `][3]` 各自是一帧 `delta`，不是事后拼的）、
**`is_degraded:false` + `degraded_codes:[]`**（这一条链路完全按预期跑完，没有走降级）。

同一发换成 agent 档（`"mode":"agent"`）后形状**不一样**，而且差别不在预期那一格上：

```bash
curl -sN -b /tmp/kb-jar.txt -X POST localhost:8010/v1/chat/stream \
  -H 'content-type: application/json' \
  -d '{"question":"对比普通员工和部门负责人在飞机与高铁上的差旅标准，并说明 80,000 元的采购要走什么流程","kb_ids":[14],"mode":"agent"}' \
  -D /tmp/kb-headers.txt
```

回执只有 **1 帧 `meta` + 1 帧 `done`，零帧 `delta`**——整段答案只在 `done` 里一次到齐，
而 `done` 的 `content` 是完整的（带 `[2]` 角标）。工具那一跳落在审计账里：
`x-request-id: 658d7949fe74407fa1c53cee5b965992` 就是上面第 11 张图的关联串。

**但那一句从 2026-12-22 起不再覆盖当下**：它是 2026-12-20 那一拍的读数（保留不删，因为它同时
是第 11 张图的取证），而 agent 档此后被改成逐块流式——真栈七发在 `tests/test_agent_flow_server.py`
里翻向钉住「拒答以外每一发都有 `delta`」（台账 格 16），真浏览器那一档量到正文长度取值数
agent 35 / fixed 46（台账 格 18）。所以这一节现在演示的是**答案落定后的形状**，
不是流式中间态；中间态的载体在 格 18 与 `docs/progress/p8-round3.md` 对应小节。

### 这一节不证明什么

- **不证明界面在真浏览器之外还对**：截图与录屏都是 headless Chrome 的**定高视口**
  （1440×900 / 1440×1100 / 1280×800），没有响应式与无键盘路径——1100 那三张（第九面两张 + 第十面一张）
  本身就是这条局限的证据：换高度不是为了演示，是因为 900 高装不下那张表、也装不下四档名次榜。
  控制台 error 也不止 favicon 那一枚：第九面的 403 与 404 两发各带一枚 `Failed to load resource`
  （那是被演示的行为本身，不是噪音，但同样不构成判据）。  第十面那一发量到**零 console error、零失败请求**，但它是同一条局限的另一面——
  那同样是**人看一眼级的取证**，没有任何断言钉着，换一棵树不保证复现。
  另有一格与第九面不同：第九面那四张走过哨兵（`vault` 的 env 里塞随机值再扫 30 份落盘件），
  第十面**没有哨兵**，因为榜上压根不出场任何 env 值与凭据形状——那是一句按射程的判断，
  不是一次扫描读数。
- **不证明数字**：`600 元`、`135 块`、`latency_ms:2108` 都是那一个世界在那一刻的读数，
  换一个库、换一个模型通路就变；它们不是基准，也不进任何门禁。
- **不证明限流与口令强度**：前十一张与 2026-12-20 那一段短片录屏拍于限流落地**之前**，
  所以它们在定义上不可能证明那一格；第九面那四张、第十面那一张与 2026-12-25 那一片虽然后于限流落地，
  演示的却是 MCP 管理面、归因榜与十面走查，没有一发打在限流上（那一片只走了一次成功登录）——
  且第十面那一张**根本不走登录**（身份走 `trusted_headers`，见上面出处段），
  连「走到限流那一跳」的形状都不是。限流机制 2026-12-22 起有了，且只到替身级：
  按 `(租户, 用户名)` 的进程内滑动窗，每副本各一份、重启清空、挡不住轮换用户名的喷洒，
  所以「不直接暴露公网」仍是硬前置。**零口令复杂度检查**这一半没变（长度那一半有，复杂度没有）。
  见下面的「安全」一节与 `docs/progress/p8-round3.md` 格 21。
- **不证明撤销可见性**：撤销语义要在真 Milvus standalone 上才复现得出来（Lite 上复现不出），
  而这一批资产里没有撤销那一格。
- **「agent 档零 `delta`」是 2026-12-20 的现量读数，2026-12-22 起作废**：当时两条通路在流式这一格上
  确实行为不同（固定管线逐 token 流、agent 档整段回），而那正是任务 2 立项的三条坏行为之一。
  现在 agent 档逐块到达，且有真栈断言（`tests/test_agent_flow_server.py`）与真浏览器读数（台账 格 18）
  两级载体。**但两档的分岔从此只在时刻与元信息格而不在帧形**——`chain` 那一格才是「走了哪条链」的
  证据，`delta` 的有无已经不是（这条口径在 `rules/web.md`「替身层演的是哪几种档位」一节）。
- **站外那一格不保证在场**：B 站副本由仓库外的账号托管，封面图与文字链接两发都指向它——
  视频被删、被转码、被地区限制、账号注销，都不会让这里任何测试变红。
  仓内 `docs/demo/walkthrough.mp4` 才是正本，**看演示以它为准**；上面那发封面图只是同一份素材的副本入口。
- **十面那一片（`walkthrough-full.mp4`）不改变任何分层结论**：它零断言、无自动化复核，
  首帧「不裁掉就是挂载前的空白」这一格**没有任何闸读**（只能人眼抽首帧，交付件是手工 `-ss 1.2` 裁的）；
  它同样**不构成任何 `*_server.py` 档的读数**，所以「界面只到替身级」那句在册未收口项不因它改动。
  两片都只跑**管理员一条身份**：成员档的 403 与入口缺席那一族画面仍只有 2026-12-22 那批 PNG。
  MCP 那一格带的绝对路径与夹具文件名同第九面那两张一样是**位置信息**，对外发布前按上面那段处置重拍。
- **审计账不等于问答账**：那一拍的世界里 `audit_log` 只有两族写者（登录 / 登出、agent 的工具轨迹），
  上面那条固定管线问答在表里**零行**——它落在 `qa_session` / `qa_message`，不落审计账。
  所以第 10 张图那种「按条件读」看不到第 4、5 张图那一发问答，**不是漏，是那一族没有写者**。

## 目录

演示排在第一位，所以目录在它之后。

1. [这个项目在做什么](#这个项目在做什么)
2. [现在能跑什么](#现在能跑什么)
3. [快速开始](#快速开始)
4. [系统架构](#系统架构)
5. [端到端冒烟](#端到端冒烟)
6. [代码结构](#代码结构)
7. [四条不能破的设计约束](#四条不能破的设计约束)
8. [技术栈](#技术栈)
9. [常用命令](#常用命令)
10. [里程碑](#里程碑)
11. [测试与门禁](#测试与门禁)
12. [本机环境的已知坑](#本机环境的已知坑)
13. [安全](#安全)
14. [文档地图](#文档地图)

## 这个项目在做什么

**问题**：一个组织的制度、流程、台账散在个人网盘与聊天记录里，权限靠「别转发给你」维持。
检索出来不难，难的是**只检索出这个人有权看的那部分**，并且答案能追溯到来源。

**做法**：一条链路两边各半。写入侧 `导入 → parsing（字节 → 结构化 IR）→ chunking → indexing
（Embedding + 索引）`；读取侧 `retrieval（dense + BM25 → RRF → rerank → 引用）→ generation
（带角标的流式答案，或拒答）`。MySQL 是**唯一真相源**，Milvus 是**可随时重建的派生索引**；
权限判定只住在 `src/kb/services/acl` 一处，检索、问答、后台一律调它。

**边界**（三条要说白，否则会把现状读成承诺）：

- 外部文档平台（网盘 / 文档站）的直接导入**不在范围内**。理由是「外部平台的 ACL 没有通路映射进
  自建名册」，不再是那三家的接口能力。
- 读侧权限今天是「**读写两端都在、但互为前置**」：`api/identity.py` 会把查无此人 / 跨租户 / 已软删
  挡在任何文档读之前（403）；`user` 与 `department` 那几张表此前零写者，2026-12-16 步 C' 起了
  名册写端（部门树、用户、归属边）。但**建号端点自己要求一个已在册的高权限者**，而第一行没有来源——
  没有引导账号、没有环境变量后门、没有一次性 CLI，所以全新部署的冷启动是**死锁**的，兑现方是步 D'——
  而且锁有两道：把别人升成管理员只有 `super_admin` 能做，所以那一格必须直接落 `super_admin`。
  库里没名册时的下场是**进不来**，不是「进来但算出空集合」。
  **（2026-12-17 步 D' 落了那枚一次性 CLI，上面这一整段按当时的形状保留，三条要说白：**
  其一，解开的是**第一行**而不是**自助开通**——`make bootstrap` 是一次运维动作，不是界面通路，
  跑完之后名册仍只能由那位超管往下建人，所以「全新部署开箱即用」这句话仍然不成立；
  其二，**死锁只对没跑过引导的库成立**，而跑引导是显式动作，本文件不替任何部署假定它跑过；
  其三，那句「必须直接落 `super_admin`」今天由 `services/roster/seed.py` 的显式常量兑现，
  **不是吃列默认值**（`user.role` 的默认是 `member`，吃默认的实现能让建号那一发照样绿，
  而全租户的角色闸仍然没人能过）。对照格在真库读数里：手工 INSERT 一枚 `kb_admin` 仍过不了
  `require_role_admin`，所以解药是「那一行的角色值」而不是「库里有了一行 user」。）
- 运行期认人有三档（`IDENTITY_SOURCE`，默认仍是 `disabled`）：`session` 是 2026-12-16 步 B' 落地的
  服务端会话（凭据来自我们自己签出去又读回来的那一行），`trusted_headers` 是开发期接缝、也是**永久的
  网关部署契约**（它等价于把「这人是谁」交给网络边界，不删不改语义）。**两半要分开读**：
  认人的通路已兑现（B'），写人的通路也兑现了（C'），但**库里第一个能登录的人今天仍然造不出来**——
  冷启动那道锁没开之前，任何真登录还是落在同一句 401。
  **（2026-12-17 步 D' 之后这一句只剩前半成立**：第一个能登录的人现在造得出来，靠的是 `make bootstrap`
  而不是任何端点；「仍然造不出来」是 C' 交付态的读数，保留它才看得见那一格有多窄。
  两件事不因它作废：默认档仍是 `disabled`（加一枚 CLI 不改开关，未显式配置的部署一律 401），
  而引导落下的那一行**只在跑过引导的库里**。）
  **三档的口径以 `.claude/rules/http-entry.md`「`identity_source` 不是功能开关，是信任边界」为
  canonical**（`resolve_actor` 是 `if / elif / else` 的 fallthrough 而不是「先试 cookie 再退回头」，
  所以加第四档不会悄悄把它变成开；`session` 档带身份头不作数只留 warning）——本文只讲部署形态，
  语义与用例名不在这里重抄（2026-12-17 步 F' 对齐两处抄本时登记）。

## 现在能跑什么

口径沿用 `docs/progress.md` 的状态词：**已交付** = 代码 + 用例落住、五道门禁绿；
**已真跑** = 在真依赖（真 MySQL 8.4 / 真 Milvus standalone / 真 RustFS / 真百炼）上拿到读数。
**桩件与本机 Milvus Lite 全绿不构成服务端结论**，所以「验到哪一层」这一列不能省。

| 能力 | 状态 | 验到哪一层 | 逐格读数在 |
|---|---|---|---|
| 两个进程入口（Web 与 worker） | 已交付 | 五道门禁本机真跑；退出码三态真跑过 | `docs/progress/p6-round1.md` |
| `POST /v1/documents`（导入受理） | 已真跑 | 替身级 + 一次性隔离栈整链 | `docs/progress/p6-round2-readings.md`（步 L） |
| `GET /v1/jobs/{job_id}`（作业进度） | 已真跑 | 替身级 + 真库 | `docs/progress/p6-round4.md`（步 W） |
| `GET /v1/documents/{id}` 详情 | 已真跑 | 替身级 + 真库 | `docs/progress/p6-round5.md`（步 AA） |
| `GET /v1/documents` 游标列表 | 已真跑 | 替身级 + 真库 | `docs/progress/p6-round5.md`（步 AB） |
| `DELETE /v1/documents/{id}` 软删 | 已真跑 | 替身级 + 真库 | `docs/progress/p6-round5.md`（步 AC） |
| `POST /v1/search` | 已真跑 | 真栈 | `docs/progress/p6-round3.md`（步 O） |
| `POST /v1/chat/stream`（SSE 问答） | 已真跑 | 真栈，五帧逐块外吐 | `docs/progress/p6-round3.md`（步 P） |
| 三枚文档授权端点 | 已真跑 | 真库 + 撤后回到原 `acl_version` | `docs/progress/p6-round3.md`（步 S） |
| 端到端串链（上传 → 六个 kind → 引用 → 软删） | 已真跑 | Lite 与真栈两档，冻结时点刻意不同形 | `docs/progress/p6-round5.md`（步 AD） |
| Agentic 工具图（两个事实来源一次答完） | 已交付 | Lite + 替身；服务端 tool calling 有探针读数；**四样齐真栈端到端 2026-12-19 起有读数**（见下面「阶段 1 的两组带日期真读数」） | `docs/progress/p0-p5.md`、`docs/progress/p8-round1.md` |
| 自建登录 + 服务端会话（`POST /v1/auth/login` / `logout`） | 已真跑 | 替身级 + 真 MySQL 8.4 库表读数；**「真进程串链未跑」那半句由步 E' 兑现了一半**——链在同进程 ASGI 上跑绿（四样齐真依赖），独立 uvicorn 进程里的 cookie 往返仍无（属 P8） | `docs/progress/p7-round2.md`（步 B'、步 E'） |
| 两档端到端串链（引导 → 登录 → 名册 → 四跳 → 授权 → 召回 → 停权 / 登出 / 撤权） | 已真跑 | Lite 八发 + 四样齐真栈四发（真 MySQL 8.4 / RustFS / Milvus standalone / 百炼 embedding），**两档共用一份判据却不互为见证**：真库上 `ondelete="CASCADE"` 会掩盖清理件漏掉的那张表（跳过 `user_session` 照旧绿），而 Lite 档不走那个清理件、没有对照 | `docs/progress/p7-round2.md`（步 E'） |
| 自建名册（部门树 / 用户 / 归属边写端） | 已真跑 | 替身级 + 真 MySQL 8.4 九发；**「冷启动未验」那一半由步 D' 接走**，删除通路仍无（在册） | `docs/progress/p7-round2.md`（步 C'） |
| CLI 冷启动（库里第一个 `super_admin` 从哪来） | 已真跑 | 替身级 collected **+69**：55 发在两份新文件（`tests/test_process_bootstrap.py` 30 + `tests/test_roster_seed.py` 25，判据 `grep -c '^def test_'` 两份相加），另 14 发加在存量两份（`test_roster_users.py` +7 / `test_roster_departments.py` +7）+ 真 MySQL 8.4 六发（含「引导完真登进来、再建出一枚 `kb_admin`」与并发停权那一格）；**非交互通路结构性跑不了**（口令只走 tty），所以那一格是人工核过两次而不是被闸覆盖 | `docs/progress/p7-round2.md`（步 D'） |
| 知识库读写四枚（`POST\|GET /v1/knowledge-bases` 等） | 已真跑 | 替身级 + 真 MySQL 8.4 十发（**不经 HTTP**：真库那一档直调服务层与 ORM）；那一通把「撞键复核」一格读成产品发现，见台账「R9」那一组 | `docs/progress/p8-round1.md`（步 A、步 A-4，「知识库建档那十发的真 MySQL 读数」一节） |
| 问答历史两枚读端（`GET /v1/qa-sessions` / `.../{id}/messages`） | 已真跑 | 替身级 + 真 MySQL 8.4（**不经 HTTP**：真库那一档直调服务层） | `docs/progress/p8-round1.md`（「问答历史读端的真 MySQL 读数」一节） |
| 真嵌入 + 真语料的检索基线（第一组数字） | 已真跑 | **本行的读数自 2026-12-21 起是被取代的一侧**，读它必须连下面那行一起读。真百炼 embedding + 抄录集十篇，三通退 0 且后两通逐字相同；**索引仍是 Lite、重排仍是恒等的**（一次只换一个变量） | `docs/progress/p8-round1.md`（「真嵌入基线探针与第一组数字」一节） |
| 分辨力表：真嵌入 + 51 篇 / 849 块 + 消融四列 + **三档身份** | 已真跑 | **取代上面那行**。「四指标全 1.0」被现量否证——那测的是窗口盖过 56 行库容（覆盖 89%），不是链路强。本组窗 50 / 索引 849 行 = **覆盖 5.9%**（超过 25% 即判 `INCONCLUSIVE`，这一格现在是 `judge` 的分支而不是「读之前看一眼」）。`--reranker bailian` 那一通：消融 recall dense 0.8854 / sparse 0.8854 / +RRF 0.8698 / **+真重排 0.9323**，硬负例命中 23 / 26 / 28 / 24——**第一组四列不全为 1.0 的数**。恒等档另有一通：staff recall 0.8698、partial（部分有权，16 题里 12 题有可见期望）0.9583、blind 16 发仍恒 0 行。**2026-12-21 把真重排那一通也补到三档**：staff 0.9323 不变、`partial` 有证据 12 格（隐身合计 12、`漏回` 与 `收权丢` 全 0）、blind 仍 16 发零召回，而 `## 消融四列` 与 staff 段与恒等/两档那两通**逐字相同**（对拍方法在台账格 7 §2）。**三档两个档位都有读数，而限制仍是同一条**：索引全部跑在 Milvus Lite 上，真 Milvus standalone 那一档从未覆盖本表。**2026-12-23 把这张表折成每列四指标 + 三条名次位移腿，并跑了一次 embedding A/B（格 26）**：四列现在交 recall / hit / mrr / ndcg（缺一枚就构造期抛），下面另起 `## 名次位移（消融列之间）`；`--embedding-model` 是探针第五枚可动变量，两枚模型各一整读。**由此改口的那句**：「RRF 掉 recall 而 mrr/ndcg 升」**不是链路的性质，是那一枚 embedding 模型的性质**——换 `text-embedding-v4` 之后 fused 相对 dense **三指标全负**且金标平均Δ **−0.1905**，即那一枚上真没赢。另一条要一起读：本表所有数**从来是 k=5 量的**（`evaluation/corpus.py` 的 `DEFAULT_K = 5` 且交付列上限 `rerank_top_n = 5`），任何 `@10` 写法在这张表上都是空话 | `docs/progress/p8-round3.md`（格 4、格 5、格 7、格 26） |
| Agent 图在四样齐真栈上端到端 | 已真跑 | 真 MySQL 8.4 + 真 RustFS + 真 Milvus standalone + 真百炼（决策与生成同一把 key），六发全绿并与固定管线对跑 | `docs/progress/p8-round1.md`（「agent 链的真环境档」一节） |
| 审计账两枚只读端点（`GET /v1/audit` / `GET /v1/audit/requests/{request_id}`） | 已真跑 | 替身级 HTTP 档（同进程 ASGI + 内存库，75 格）**+ 真 MySQL 8.4 十七发**（不经 HTTP：服务层与 ORM 直调）。立项那条靶子量实了而且**更宽**——`utf8mb4_0900_ai_ci` 的折叠不止打在 `request_id` 的等值过滤上，也打在 `action` 过滤器上；同通另交出规矩 11 与 12 各一条库侧事实 | `docs/progress/p8-round2.md`（格 4-B、格 5-A、格 6） |
| HTTP 通路的工具级熔断（agent 档问答） | 已交付 | **只到替身级**：三发行为锚（第二发不发 RPC / 按桶生效 / 恢复）+ 六通变异复验，跑在真 `CircuitBreaker` 与替身工具上。**真上游从未把它打跳过一次闸**——那一格属 `*_server.py` 档（前置五样，见台账格 9 §3）。固定管线 `mode="fixed"` 至今不接 | `docs/progress/p8-round3.md`（格 10） |
| 运维快照读端（`GET /v1/ops/metrics` 五区） | 已真跑 | 替身级 HTTP 档 47 发（发数判据 `uv run pytest tests/test_api_ops_metrics.py --collect-only -q --no-cov` 末行；第⑤区经 HTTP 恒 `instrumented is true` 自 2026-12-21 起，此前那句「恒 false 是裁决」已改口）+ **真 MySQL 8.4 八发**（不经 HTTP：服务层直调）。**验到的是后端读端，界面零格**——没有 `/ops` 页面，也没有通向它的入口。真库那一通交出四条本机读不出的事实（ENUM 列带列级排序规则、分组吃大小写折叠、一次快照锚在角色闸那条窄读上、`for update` 经派生表会静默拿回旧账） | `docs/progress/p8-round2.md`（格 8） |
| agent 档在产品面上可达且不劣于固定管线 | **已交（2026-12-22，二十格）** | 分三级读：**契约**（`meta` 帧四键 → 五键，新增服务端回的 `chain`）、**界面**（问答面可选档位，元信息格读服务端 `chain` 而不是客户端 `mode`；替身层把两档译成真 SSE 字节）、**真栈**（`tests/test_agent_flow_server.py` 七发在隔离栈真 MySQL + RustFS + Milvus standalone + 真百炼上绿）。§9 的分档对照第一次有读数：首字 TTFB 中位 fixed 1.610s / agent 2.417s，生成段 0.290 / 0.305 持平，工具跳数 0 对 1——**所以「不劣于」只能按分解说，不能按墙钟说**；质量那一半既不成立也不被否证（两档引用同为 5 条）。收口基线跑在独占 worktree：`6919 passed / 32 skipped / 191 warnings / TOTAL 17960 · 402 · 98%`（带 `--cov` 全库，与上一通同口径）。仍欠的四样都不是接线：§11「什么请求该走 agent」判据零实现、`acl_version` 在界面被画成丢精度的整数、第五样前置（这条库上没有第二个常驻 worker）至今无闸、agent 侧摘决策历史顶了工具截断那一族的码（`docs/progress/p8-round3.md` 格 20 §7） | `docs/progress/p8-round3.md`（格 9~20） |
| 自建 Web 界面（十面 + 同源静态挂载） | 已交付 | **只到替身级**：`make frontend-build` 绿 + 九道读源码文本的对拍闸（现量 `ls tests/test_frontend_*.py \| wc -l`）——**而那些闸不执行替身也不起页面**，故分支级连替身覆盖都没有。**真浏览器那一档 2026-12-20 有了「人看一眼」的读数**（上面「演示」一节的截图与录屏，跑在 8010 真栈上），**它不是验收**：零断言、零门禁，不构成任何 `*_server.py` 档的读数；**那份读数到 2026-12-22 是九面齐、到 2026-12-23 是十面齐**（第十二到第十五张拍于 8020，第九面的 403 / 过期列表 404 / 空声明三档在 DEV 里根本没有入口；第十六张是第十面的归因榜，跑的是另一根 8020 进程且身份走 `trusted_headers`） | 前七面在 `docs/progress/p8-round1.md`（「界面本体」一节），第八面（审计账两面）在 `docs/progress/p8-round2.md`（格 5-B、格 7），第九面（MCP 服务）在 `docs/progress/p8-round3.md`（格 23 替身级、格 24 真浏览器），第十面（问答的归因榜）在 `docs/progress/p8-round3.md`（格 27） |

- **完整端点清单以 [`docs/api.md`](docs/api.md) 的「端点」一节为准**，那一节由
  `tests/test_api_docs.py` 按运行时路由树双向对拍。本文不写端点总数——写了它就是一句没有闸、
  只在加端点那天悄悄变假的数。
- 六条 `JobKind` 里只剩 `reindex_all` 既无 handler 也无生产者，`make worker` 启动与退出各点名一次，
  那一行是**长期在场**的，不是「等哪轮接线」的提示。
- 管理后台的文档重解析、物理删除与回收站仍未挂上入口。**知识库读写那一半由 2026-12-17 步 A 接走**
  （四枚端点 + `features/kb/` 界面），软删与 `slug` 改道仍不在册——`docs/api.md` 文末「本轮未交付」点名。

### 阶段 1 的两组带日期真读数（2026-12-19）

P8 阶段 1 的验收不写「做完了」，写的是**别处能复跑的数**：一组带日期的真实检索数字，
以及一次 agent 图在真环境上跑通的记录。两组都在下面，量具、判据与逐格分解在
`docs/progress/p8-round1.md`（「真嵌入基线探针与第一组数字」「agent 链的真环境档」两节）。

**一、真嵌入 + 真语料的检索基线**（量具 `src/kb/tools/probe_retrieval_baseline.py`，报告只落 stdout 不入库）

| 项 | 读数 |
|---|---|
| 模型 / 维度 | `qwen3.7-text-embedding` / 1024 |
| 语料 | 抄录集 10 篇；落库 56 块、索引回读 56 行（回读判定而不是信计数，规矩 12 那一族） |
| 有权档十二发 | 召回恒 5、dense 恒 50、融合 51–56、首名命中恒第 1、四指标全 1.0 |
| 无权限档十二发 | 召回恒 0，且「禁格中」恒 0 |
| 两族指纹 | 语料 `94927eb667c6` / 数据集 `7637f10a509f` |

**它不是线上质量**，三层限制都要跟着读：索引仍是 Milvus Lite（服务端 BM25 的 IDF 只在 segment 内
统计，换后端就是换数）、重排器仍是恒等的、四个检索常数一字未动；语料自称虚构，且「挑哪十篇、
每题期望哪几篇」仍是人手填的。**它证的是**：真向量通路翻得对、两档身份在同一座库上给出相反的下场
（库侧独立核对：`acl_grant` 0 行而 `document_acl` 20 行 ⇒ 空集来自文档级物化而非任何一条显式授权）、
以及这组数可复跑。口径在 `.claude/rules/evaluation.md`「真嵌入基线与替身级金标是两条链、两套数」。

**而上面那张表从今天起是被否证的一侧**（`docs/progress/p8-round3.md` 格 4，2026-12-21）。
它的四指标全 1.0 是**算术**：同一枚默认窗 `candidate_width=50` 打在 56 行索引上，等于把全库交回去
再排一次。把语料扩到 51 篇 / 849 块之后，同一扇窗只覆盖 **5.9%**，第一组有分辨力的数是
dense 0.8854 / sparse 0.8854 / +RRF 0.8698 / **+真重排 0.9323**，身份档也从两档补到三档。
原表**留着不删**——「一张曾经全满分的表在换窗口后塌下来」是本项目最该拿得出手的那类证据，
而不是需要抹掉的记录。**取代它的那张表的口径、判据与逐格归因在 `docs/progress/p8-round3.md`
格 4 与格 5**，**两个重排档位 × 三档身份的三通对拍方法与整轮基线数在格 7**，
一句话版住在上面「当前交付状态」那张表的「分辨力表」那一行。

**那张表在 2026-12-23 又被折了一次，而这一折把一句「链路性质」折成了「模型性质」**
（`docs/progress/p8-round3.md` 格 26）：四列从只报 recall 折成每列四指标 + 三条名次位移腿，
探针多了 `--embedding-model` 这枚注入缝，然后两枚 embedding 模型各一整读一遍。
两条必答：**(1) dense 与 sparse 在 nDCG 上分得开**（0.8646 对 0.8475，而两列 recall **同为 0.8854**
——一张只印 recall 的表会把这两行读成并列）；**(2) RRF 赢没赢取决于哪枚模型**：
`qwen3.7-text-embedding` 上「掉 coverage、赢排序」成立（金标平均Δ +0.2105），
`text-embedding-v4` 上 fused 相对 dense 三指标全负、金标被往后挪（−0.1905）——
**所以不能拿单模型的消融表给 RRF 记功**，也不许反向概括成「该换 v4」（16 题下一格之差）。
同一轮还量到窗 50→20 对四列十六格**逐字不动**（只有硬负例 28→29 与位移形状动）。

**二、Agent 图在真环境上跑通**（量具 `tests/test_agent_flow_server.py` 六发，四样前置齐备，`6 passed`）

同一个问句（「单笔超过两千元的报销需要谁审批？」）、同一身份、两条链对跑：

| 链 | 引用 | tokens 入/出 | 墙钟 | 工具账 |
|---|---|---|---|---|
| 固定管线 | 5 | 335 / 12 | 2178ms | 无（它不发工具） |
| Agent 图 | 5 | 371 / 12 | 3941ms | `kb_search` 1 行，`ok=true` |

这组读数给出的是**它的价**而不是「agent 更强」：同一个答案多烧 36 颗输入 token、多一倍墙钟、
产出逐字同长。要讲「为什么要这张图」得换一个固定管线一口答不完的多事实问句，本轮没有造。
另两格是硬证据：局外人走 agent 档 ⇒ 引用 0、拒答 `no_relevant_sources`、工具账 3 行全部 `ok=false`；
同一会话先固定管线后 agent ⇒ 仍只有一行会话、四行消息序号连续（`mode` 不改变落库形状）。

**两组共同的欠账**：真浏览器与独立 uvicorn 进程里的界面读数（上面「自建 Web 界面」那一行），
以及 P7 收口那档「替身级与真栈串起来」的格。

## 快速开始

### 前置

- macOS 或 Linux；`uv`；Docker 运行时（本机实测在用的是 Docker Desktop 的 socket，不是 colima）。
- Python 3.13 由 `uv` 按 `.python-version` 自动选择，不要手工换版本。

### 1. 装依赖

```bash
make sync             # 等价于 uv sync --all-groups
make frontend-install # 只有要看/改界面时才需要：npm ci 走已入库的 package-lock.json
```

后端通路**不依赖 node**：`make lint` / `make type` / `make test` 在不装 node 的树上照样绿
（P8 第一轮那一格的验收项之一）。

### 2. 起本机依赖

```bash
make up-local      # MySQL / Redis / RustFS；Milvus 不在这里（本机走嵌入式 Lite）
make up-local SVC="mysql redis"   # 端口或容器名被别的 worktree 占了就只起需要的
make ps-local      # 看容器与健康检查状态
make down-local    # 停止（必须与 up-local 同一套 config/socket）
```

Milvus 默认走嵌入式 Lite（`milvus_uri` 留空即启用），不需要容器。服务端 Milvus 的编排在
`docker/milvus.yml`，供 Linux / CI 与「要验服务端行为」时使用。

`docker-compose.yml` 用官方镜像名，部署侧照它跑。本机 Docker Hub 不可达（mirror 可达），
所以起依赖走 `make up-local`，它叠三样东西：`docker/mirror.override.yml`（三个镜像换成
`docker.m.daocloud.io` 上的同名构建——注意 RustFS 不在 `library/` 下）、
`DOCKER_CONFIG` 指一个不含 `credsStore` 的目录（`docker-credential-desktop` 不在 PATH 时的
报错看着像凭据问题，其实是网络）、`DOCKER_HOST` 显式指 socket（覆盖了 `DOCKER_CONFIG`
就没有 `currentContext`）。Makefile 顶部那几个名字都可覆盖：`LOCAL_DOCKER_CONFIG`
（默认 `/tmp/dockcfg`）、`LOCAL_DOCKER_HOST`（默认指 `~/.docker/run/docker.sock`）、
`LOCAL_MILVUS_IMAGE` 与 `LOCAL_RUSTFS_IMAGE`——**后两枚只作用于隔离栈**那条
`-f docker/milvus.yml`，`docker/mirror.override.yml` 里 mysql / redis / rustfs 三个镜像名是写死的，
改它们要动那份文件而不是传变量。

容器名与宿主端口是旋钮：`KB_STACK_PREFIX`（默认 `kb`）与 `KB_MYSQL_PORT` / `KB_REDIS_PORT` /
`KB_RUSTFS_PORT` / `KB_RUSTFS_CONSOLE_PORT`（默认 3306 / 6379 / 9000 / 9001）。
要它们是因为 `container_name` 写死时**连已退出的容器都占着名字**，两个 worktree 并跑会直接冲突。

另两条本机踩过的：daemon 地址不能写成 `docker compose -H …`（`-H` 是 `docker` 的全局旗标，
得排在 `compose` 前面，`make -n` 只打印不执行，看不出这个错）；自写 override 时 compose v2
对 `ports` 是**追加**而不是替换，要顶掉基础文件的映射得写 `ports: !override`。
起一套真依赖隔离栈（含 Milvus 服务端）走 `make up-local-stack`，口径在
`.claude/rules/environment.md` 与 `kb-local-stack`。

### 3. 配置

```bash
make env-example   # 由 Settings 反向生成 .env.example，不要手工维护模板
cp .env.example .env
# 编辑 .env：至少填 MYSQL_PASSWORD / MYSQL_ROOT_PASSWORD / DASHSCOPE_API_KEY
```

`.env*` 不入库（`.env.example` 例外），且模板对代理禁读禁写。模板里的凭据字段一律留空。

### 4. 建表

```bash
make migrate       # alembic upgrade head
```

仓内有七枚迁移，head 是 `0007_auth_session`（判据：`ls migrations/versions/*.py | wc -l`）。
四件事值得在看迁移文件前先知道：

- `0003_tenant_scoped_dedupe_key` 把 `dedupe_key` 的唯一约束改成 **(tenant_id, dedupe_key)**——
  全局唯一是一条跨租户越权缺陷，不是风格问题。
- `0005_job_rejected_status` 往 ENUM 的**末尾**追加取值。MySQL 落库存的是序号，
  「追加在末尾」与「插在中间」是两回事，判据写在 `.claude/rules/migrations.md`。
- `0006_im_layer_removed` 清掉三家 IM 作废后的 schema 残留（一表 + 八列 + 三枚复合唯一 +
  一列的末尾取值），**模型与迁移同批**——双流对拍让「删代码不删 schema」结构上不存在。
- `0007_auth_session`（2026-12-16 步 B'）加 `user_session` 一张表与 `user.password_hash` 一列。
  `revoke_reason` 刻意用普通 `String(32)` 而不是新枚 ENUM：新枚举列会进 A'-1b 那三条按声明序比对的
  链闸射程，而取值只能末尾追加——这一格不值得扩那条面。

改模型后用 `make revision m=xxx` 生成，并必须重跑 `make test`：
`tests/test_migrations.py` 离线比对「模型侧 DDL」与「迁移侧 SQL」是否逐语句等价，并遍历全部
revision。那条比对**不覆盖 ENUM 的取值顺序**，所以才有单独那三条离线闸。

### 5. 跑起来

```bash
make run           # uvicorn kb.main:app --reload，绑 0.0.0.0:8000（后端-only，静态缝默认关）
open http://127.0.0.1:8000/docs
curl -s localhost:8000/readyz | jq     # data.checks 今天是两项：mysql 与 milvus
make worker ARGS="--max-rounds 1"      # 跑一轮，领干队列后退出
```

要看界面就再给那枚部署期旋钮（它**不是** Settings 字段，因此不进 `.env.example`）：

```bash
make frontend-build                                   # vue-tsc 类型门 + vite build → frontend/dist
KB_WEB_DIST=frontend/dist make run                    # 同源单进程托管；深链 /login 回 shell
make web-dev                                          # 或走 5173 + proxy，但它不构成同源验收
```

`make run` 之后仍要 `IDENTITY_SOURCE=session` 才谈得上登录（默认 `disabled` 不看任何身份），
且库里第一行 `super_admin` 只能由 `make bootstrap` 写下——它要 tty，代理跑不了。

**跑 `make worker` 之前先清点 `ingest_job`**：导入链五个 kind 全部注册，历史上排下的 PARSE /
CHUNK / INDEX 行（评测种子灌的、隔离栈残留的）从此**可领**，而 PARSE 与 CHUNK 会真去对象存储
取原件。本入口不提供「只跑某一类 kind」的旗标——那会让领取谓词变成第二个真值源。

`/readyz` 真探两项且都是 critical：MySQL 与索引。索引那一项三值 `ok / absent / error`——
`absent`（集合还没建）**算可用**，否则全新部署在第一次导入前永远不放行；但 `absent` 原样出现在
响应体里，所以「集合名配错」仍然看得见。Redis 无客户端；RustFS **有**客户端但**不进**
readiness：那一格回答的是「这个实例现在能不能服务查询」，而对象存储只在写路径上。

### 6. 打成镜像（可选）

```bash
make build-image      # 本机默认叠 mirror 基座；部署侧显式 --build-arg BASE_IMAGE=python:3.13-slim
make smoke-image      # 起容器 → /healthz 绿 → HEALTHCHECK 转 healthy → 运行期复核 → 拆容器
```

三件得先知道的事（口径在 `.claude/rules/environment-07.md`，逐格读数在
`docs/progress/p8-round3.md` 格 25）：

- **镜像跑的是接口，不是那十个面**。`frontend/dist` 不入库，所以这个镜像里同源托管那一缝是关着的。
- **`HEALTHCHECK` 打 `/healthz` 而**不是**`/readyz`**：依赖栈不在本镜像里，拿 readiness 当存活探针
  的后果是「进程活着而依赖未接」被编排器反复杀掉。于是 `make smoke-image` 里 `/readyz` → **503**
  是**预期读数**，不是这通冒烟失败。
- **入口不跑 alembic**：迁移是显式动作（`make migrate`），不让「起了一个副本」自动改库。

镜像的**内容**由 `tests/test_packaging.py` 钉住（13 格，不需要 Docker，跑在 `make test` 里）；
镜像的**运行**只在 `make smoke-image` 那一通里有人看过——后者是证据，不是门禁。

## 系统架构

节点只画 `src/kb/` 里真实存在的模块与 `docker-compose.yml` 里真实存在的服务。

### 组件与进程边界

```mermaid
flowchart LR
  client["调用方 / 自建 Web 界面（P8）"]
  subgraph web["Web 进程：make run"]
    api["api/ 路由层<br/>校验与序列化"]
    ident["api/identity.py<br/>唯一一处 请求 → ActorContext<br/>三档：disabled / trusted_headers / session"]
    auth["api/auth.py + services/auth<br/>登录、签票（只落摘要）、撤销"]
    svc["services/<br/>parsing chunking indexing<br/>retrieval generation acl ingest"]
    llm["llm/<br/>失败控制唯一入口"]
    vs["vectorstore/<br/>query 一律显式 Strong"]
    store["services/storage<br/>SigV4 客户端（请求期开，finally 关）"]
  end
  subgraph wrk["worker 进程：make worker"]
    wloop["workers/loop + claim + settle<br/>heartbeat + runner（唯一提交点）"]
    hop["workers/hop_*.py<br/>一跳一份"]
  end
  mysql[("MySQL 8.4<br/>唯一真相源")]
  milvus[("Milvus<br/>派生索引，可重建")]
  rustfs[("RustFS<br/>原件与 IR 字节")]
  bailian["阿里云百炼<br/>compatible-mode + 原生 rerank"]
  client --> api --> ident
  client -->|"POST /v1/auth/login"| auth
  auth --> mysql
  auth -.->|签出的票由它回读| ident
  api --> svc
  svc --> llm --> bailian
  svc --> vs --> milvus
  svc --> store --> rustfs
  svc --> mysql
  wloop --> mysql
  hop --> svc
  wrk -.->|同一套 services 与同一条同步 Session 通路| web
```

### 导入链：六个 JobKind 怎么流

```mermaid
flowchart TD
  intake["services/ingest/intake<br/>字节 → document + version + 两条作业"]
  intake -->|排 PARSE| parse["workers/hop_parse<br/>读原件 → IR 落盘"]
  intake -->|"同事务派首版主体集（先决条件）"| acl["workers/hop_acl<br/>materialize → acl_sync"]
  parse -->|排 CHUNK| chunk["workers/hop_chunk<br/>IR → chunk 表（is_active=False）"]
  chunk -->|排 EMBED| embed["workers/hop_embed<br/>chunk.text → Embedding → 索引"]
  embed -->|结算后排 INDEX| index["workers/hop_index<br/>services/ingest/activation"]
  index --> act["翻 DocumentVersion.is_active<br/>写 document.current_version_id"]
  act -->|VERSION_ACTIVATED| acl
  orphan["reindex_all：无 handler 无生产者"]
```

受理时**不接 `acl_recompute` 那条派发**，新文档的 EMBED 会在烧第一颗 embedding 之前读
`document_acl` 必然 409，链子死在向量那一跳——这是为什么上面那张图里 intake 有两条出边。
`dispatch_acl_change` 的生产调用点今天是**四处三文件**：`workers/hop_index.py`、
`services/ingest/intake.py`、`services/acl/grants.py` 的加与撤各一处。

### 查询链：一发问答的时序

```mermaid
sequenceDiagram
  participant C as 客户端
  participant A as api/chat.py
  participant G as services/generation
  participant R as services/retrieval
  participant ACL as services/acl
  participant M as 百炼
  C->>A: POST /v1/chat/stream + 身份（自报头或会话 cookie）
  A->>A: identity 接缝解析 ActorContext（默认 disabled 一律 401）
  A->>G: answer(question, …)
  G->>R: dense + BM25 → RRF → rerank
  R->>ACL: 主体集判据（全仓唯一一处）
  R-->>G: 引用取自 MySQL，不靠向量库
  G->>M: 流式生成（带预算与失败分派表）
  G-->>C: SSE：meta → delta（0..N）→ done
  A->>A: 答案线程自持 Session，落 qa_session / qa_message
```

三条不在图上的事实：问答**默认**走固定管线（`services/generation/answer`），**而同一端点带
`mode="agent"` 时走的是 Agentic 那张图**——逐请求由请求体字段挑（`mode: ChatMode = CHAT_MODE_FIXED`），
服务端**零分派判据**（旧文本此处写「不是 Agentic 那张图 / `api/` 零 agent 路由」，
12-23 起按「没有独立路由」收窄而不是整句保留，判据见台账格 28 §0 第 2 条）；
`api/` 目录今天**没有独立的 agent 路由**，图只在 `services/agent/tools/kb_search.py` 那条工具路径上调检索。
流式端点是 HTTP 侧**两处提交点**之一（带 yield 的依赖在响应体开始消费之前就退出，
所以流里那份 Session 只能自持自提），另一处是普通请求的 `get_session`。

## 端到端冒烟

**先看清一件事**：下面每一发都需要 `IDENTITY_SOURCE=trusted_headers`，默认 `disabled` 时带着
完整身份头也一律 401——**那不是坏了，是那个开关的含义**。开了它等于把「这人是谁」交给网络边界，
只能部署在不可直接公网访问的位置。2026-12-16 步 B' 起还有第三档 `session`（服务端会话 + Cookie；
`disabled` 是第一档、`trusted_headers` 第二档，这一句初稿写作「第二档」，2026-12-16 交付前复核改口），
示例仍走 `trusted_headers` 是因为 `session` 需要先有一个**带口令的 `user` 行**：写它的端点 2026-12-16
步 C' 落了，但那一发本身要求一个已在册的管理员，所以全新库上照抄 login 仍拿 401——把示例换成
`session` 属步 D'，等第一行 `super_admin` 有来源之后。

**（2026-12-17 步 D' 改的是「那一发在新库上拿不拿得到票」，不是示例的形状。**
`session` 那一族示例下面本来就有（步 B' 落的，带 cookie jar 的 curl），本步一个字没动它。
动的是它的前提：`tenant":"acme","username":"alice"` 这一对在 C' + B' 的交付态**在空库里造不出来**——
写 `user` 的端点要求一个已在册的管理员，所以照抄那一发拿到的是 401，
而 401 的话术分不清是「开关没开」还是「库里没人」。现在 `make bootstrap --tenant-slug acme
--username alice` 就是把那一对写进去的那一发，跑完再照抄登录才真的能拿到票。
上面那句「全新库上照抄 login 仍拿 401」因此**只对没跑过引导的库成立**，保留它是为了留住 C' 的读数。）

**还需要库里有 `tenant` / `user` / `knowledge_base` 三行。** 今天没有任何通路一次性写得出来：
`user` 有写端了（步 C'）却要先有管理员，`Tenant(...)` 与 `KnowledgeBase(...)` 在 `src/` 里
**零构造点**（判据 `grep -rn "\b\(Tenant\|KnowledgeBase\)(" src/ --include='*.py' | grep -v "class "`
命中 0——不过滤时那两条命中就是它们自己的类声明），
CLI 冷启动是 P7 第二轮步 D'。
**（同一段判据在 2026-12-17 步 D' 之后返回 1 而不是 0，而且两件事同时发生，原句按当时的形状保留：**
`Tenant` 有了第一枚构造点（`services/roster/seed.py`），`KnowledgeBase` **仍然零枚**，
所以「三行一个通路都写不出」换成了「两行有通路、第三行没有」。
判据本身也换过写法：裸 `Tenant|KnowledgeBase` 后跟开括号那种形式**会抓到引用它的那句话自己**
（本机 `grep` 是 ugrep 7.8.4，反斜杠转义那版当场报语法错而不是返回 0），
括号写成字符类才是自洽的。）

**（2026-12-18 更新：上面那两句「只换形状不换结论」的结论已经换了。**
`KnowledgeBase(...)` 在 `src/` 里不再零构造点（`services/knowledge_bases/writes.py`，P8 第一轮步 A），
`kb_id` 也**有读端了**：`POST /v1/knowledge-bases` 建、`GET /v1/knowledge-bases` 列，
界面侧 `features/kb/` 与问答面的选库下拉都在消费它。所以照抄之前不必再手工 SQL 插三行——
次序是 `make bootstrap`（第一个 `tenant` + 根部门 + 第一个 `super_admin`）→ 建库 → 拿 `kb_id` 上传。
上面那段保留原样是为了留住 C'/D'/步 A 三个时点的读数形状，**不是对当下的断言**。）

```bash
export IDENTITY_SOURCE=trusted_headers
make run                                   # 另开一个终端

# 1. 探针：不依赖任何东西，恒 200
curl -s localhost:8000/healthz | jq

# 2. 依赖：data.checks 两项；milvus 那格 absent 也算 ready
curl -s localhost:8000/readyz | jq

# 3. 身份接缝：只回计数，不回主体串
curl -s -H 'x-tenant-id: 1' -H 'x-user-id: 1' localhost:8000/v1/whoami | jq

# 4. 上传：200 只代表「受理了，作业排队中」
curl -s -X POST localhost:8000/v1/documents \
  -H 'x-tenant-id: 1' -H 'x-user-id: 1' \
  -F 'kb_id=1' -F 'file=@差旅制度.md;type=text/markdown' | jq

# 5. 拿上一步的 data.job_id 读进度（只有进度，没有失败原因）
curl -s -H 'x-tenant-id: 1' -H 'x-user-id: 1' localhost:8000/v1/jobs/1 | jq

# 6. worker 领干队列（一次性批次）
make worker ARGS="--max-rounds 4"

# 7. 检索：degraded 为空数组才是「链路完全按预期跑完」
curl -s -X POST localhost:8000/v1/search \
  -H 'x-tenant-id: 1' -H 'x-user-id: 1' -H 'content-type: application/json' \
  -d '{"query":"国内差旅报销标准","kb_ids":[1],"top_k":3}' | jq

# 8. 问答：curl 侧必须 -N，否则攒到最后一次到齐
curl -sN -X POST localhost:8000/v1/chat/stream \
  -H 'x-tenant-id: 1' -H 'x-user-id: 1' -H 'content-type: application/json' \
  -d '{"question":"国内差旅报销标准","kb_ids":[1]}'
```

同一件事也可以走 `session` 档（步 B' 落地的服务端会话）。形状上的差异只有两处：
身份不再由头自报，而由登录签出去的那张票带上；写侧的登出还要额外带一发 CSRF。

```bash
export IDENTITY_SOURCE=session
make run

# -1. 空库的前置：先落下第一行 super_admin（步 D'；口令只在 tty 上问两次，
#     所以这一发不能从管道里跑，也不接受 --password）。它写的正是下面登录用的那一对坐标。
make bootstrap ARGS="--tenant-slug acme --username alice"

# 0. 登录：三格 JSON；成功只回 expires_at 与 csrf_token 两键（不回 user_id / 角色）
login=$(curl -s -c /tmp/kb-jar.txt -X POST localhost:8000/v1/auth/login \
  -H 'content-type: application/json' \
  -d '{"tenant":"acme","username":"alice","password":"<你的口令>"}')
printf '%s\n' "$login" | jq
csrf=$(printf '%s' "$login" | jq -r .data.csrf_token)

# 3'. 身份接缝：不需要 x-tenant-id / x-user-id，带票即可。
#     那两个头带上也不作数（不是 401，是一条 identity_header_ignored warning）——
#     口径的 canonical 在 `.claude/rules/http-entry.md`「`identity_source` 不是功能开关，
#     是信任边界」那一节，逐字段契约在 `docs/api.md` 的 whoami 小节，本文不重抄
curl -s -b /tmp/kb-jar.txt localhost:8000/v1/whoami | jq

# 登出：CSRF 缺或不符是 401 csrf_check_failed（「凭据的一半不对」），与会话无效的 401 分开
curl -s -b /tmp/kb-jar.txt -X POST localhost:8000/v1/auth/logout \
  -H "X-CSRF-Token: $csrf" | jq
# 兑现证明：同一张票再打 whoami ⇒ 401 session_expired
curl -s -b /tmp/kb-jar.txt localhost:8000/v1/whoami | jq
```

两格别猜：`AUTH_COOKIE_SECURE` 默认 `True`，而**本机 http 冒烟不必关它**——2026-12-16 现量
`curl 8.7.1` 会把带 `Secure` 的票照发（jar 里那一行记 `TRUE`，下一发 http 请求仍带着），
`Secure` 只约束浏览器。反过来，若真去关它，要记得那是给浏览器的逃生门而不是 curl 的。
库里那张票只存 `sha256(raw)`，明文 43 字符**只在签发那一发的 `Set-Cookie` 里出现一次**，
所以 `docker logs` 与审计表里召不回口令，也召不回票本身。

请求与响应的**逐字段**契约在 `docs/api.md`（每个端点一小节，含请求头、字段表、错误码分档），
本文不重抄——重抄的那一份不会被任何门禁钉着，只会先烂掉。

## 代码结构

```
src/kb/
├── main.py             FastAPI 应用工厂（同步 engine 装配、x-request-id 验形、异常信封）
├── api/                路由层：只做校验与序列化，业务落在 services/
│   ├── router.py       /v1 的挂载点（新端点只在这里挂一次）
│   ├── health.py       /healthz 与 /readyz（两项 critical，跑完才裁决）
│   ├── identity.py     全仓唯一一处「HTTP 请求 → ActorContext」
│   ├── whoami.py       身份接缝的第一个消费者：主体集只回计数，另带调用者自己的两格展示事实
│   ├── auth.py         POST /v1/auth/login 与 logout：cookie 与 CSRF 属性只在这里定，判定在 services/auth
│   ├── documents.py    上传受理 + 两枚文档读端 + 一枚软删（读写两侧的闸刻意不对称）
│   ├── deps.py         两道 413 大小闸与有界读（声明头那档可绕，有界读才是权威）
│   ├── storage.py      请求期的对象存储客户端（开在请求期、finally 必关）
│   ├── search.py       POST /v1/search：丢弃只报分布不报 id
│   ├── chat.py         POST /v1/chat/stream：HTTP 侧第二处提交点（答案线程自持 Session）
│   ├── stream.py       SSE 五帧契约的唯一拼装点（端点不许自拼 data:）
│   ├── acl.py          三枚文档授权端点：正面回答「谁能看这篇」的地方
│   ├── jobs.py         GET /v1/jobs/{job_id}：九个键里没有失败原因
│   ├── knowledge_bases.py
│   │                   知识库读写四枚：`kb_id` 从此有读端（P8 第一轮步 A）
│   ├── qa_sessions.py  问答历史两枚只读端点：只读自己，`owner_id` 不开查询串
│   ├── roster.py       名册七枚（部门 / 用户 / 归属边）：三枚读端不设角色闸
│   ├── wiring.py       请求期客户端的四个开点 + resolve_profile
│   ├── fields.py       跨端点复用的字段注解（整数严格性那一族）
│   └── static.py       同源静态挂载与 SPA fallback（`KB_WEB_DIST` opt-in，默认不挂）
├── core/               config / db_sync（同步 engine 与 Session 工厂，Web 与 worker 同源）
│                       / errors（信封唯一构造点）/ logging / crypto
│                       / credentials（scrypt 自描述串形，纯函数零 Session）
│                       / observability（账目 → 结构化日志事件的唯一发射器）
├── db/models/          SQLAlchemy 模型：21 张表（identity / auth / content / acl / job / qa / audit；
│                       判据见 `.claude/rules/migrations.md` 的「0007 之后的库形状」）
├── domain/             领域值对象（model_profile：档位只绑生成与 Rerank，不含 Embedding）
├── evaluation/         评测内核（只向下依赖，不 import Settings / api / tools）：
│                       corpus / dataset / metrics / spans / tokens / sweep
│                       / reconcile 索引对账三态 / judge_spec 判据单一源
├── llm/                模型接入与失败控制（classify / policy / call / breaker / wiring
│                       / chat / streaming 流式泵 / rerank 原生 SDK / embeddings / toolcall）
├── services/
│   ├── agent/          Agentic 编排（graph 四节点 / state / nodes / evaluate / reflow
│   │                   / tool + gate 注册表与身份闸 / context / outcome / ledger / mcp / tools）
│   ├── mcp/            外部工具的 stdio 传输层（真子进程会话 + 自有事件循环的同步封套 +
│   │                   协作式超时与滞留；`mcp` / `langchain_mcp_adapters` 的真 import 只住这里，
│   │                   agent 层只定义契约。装配点、问答链路与两枚只读管理端点自
│   │                   2026-12-22（第三轮 格 22）起都在，见 `api/mcp.py`）
│   ├── acl/            权限判定唯一一处（principals / index_state / materialize
│   │                   / recompute / guards 角色闸 / grants acl_grant 的唯一写者）
│   ├── auth/           自建登录（login 的次序与话术 / sessions 摘要与撤销 / audit 只留成功）
│   ├── chunking/       IR → 分块草案（纯函数：config / tokens / split / engine）
│   ├── generation/     引用与业务事实 → 提示装配 + 角标 → 流式生成（失败分派表唯一入口）
│   ├── indexing/       分块草案 → chunk 表 / vectorize 向量半边 / acl_sync 主体集 / inventory
│   ├── ingest/         导入受理（intake / activation 可见性的唯一写者 / keys 幂等键
│   │                   / states 迁移表 / progress 作业窄读 / errors 永久失败码）
│   ├── documents/      文档读端与软删（reads 窄读 + 枚举脏值自判 / removal 墓碑唯一写者）
│   ├── knowledge_bases/
│   │                   知识库写端（writes `KnowledgeBase` 的第一枚构造点 / reads 升序游标）
│   ├── parsing/        字节 → IR：registry 探测分派 + 各格式适配器 + serialize
│   ├── qanswer/        qa_session / qa_message 的唯一写者（全程只 flush）+ reads 历史两枚窄读
│   ├── retrieval/      查询 → dense + BM25 → RRF → rerank → 引用（不读 Settings）
│   ├── roster/         自建组织（departments 只建不删 / users 停权与最后一个超管地板
│   │                   / memberships 归属边替换 / seed 冷启动，唯一不走角色闸的写通路）
│   └── storage/        对象存储网关（RustFS/S3）与 IR 的落库、回读、校验
├── vectorstore/        Milvus 连接、集合 schema、过滤表达式、按主键翻可见性
├── processes/          常驻进程入口（run_worker 的第一个调用方）：Settings → 标量、
│                       SIGTERM → Event、LoopSummary → 退出码 0/1/2
├── tools/              env_example 模板生成器；六个带凭据的上游探针（三态判定 + 退出码
│                       0/1/2，不进 make test）；reconcile_index 只读对账 CLI
└── workers/            job 领取与执行（queue / payload / claim / settle / backoff
                        / runner 唯一提交点 / heartbeat / loop / checks / errors / handlers
                        / hop_parse hop_chunk hop_embed hop_index hop_acl / dispatch）
```

前端是**第二套依赖管理**，自成一棵树，不进 `src/`，也不被 `make test` 读到：

```
frontend/
├── package.json  package-lock.json    锁文件入库，对照 uv.lock 的世界观
├── vite.config.ts  tsconfig*.json  index.html  components.d.ts（自动引入产物，入库且无校验）
└── src/
    ├── main.ts  App.vue  router.ts    路由表是「页面存不存在」的唯一真值（`vue-tsc` 不看导入图）
    ├── api/                          契约消费层：client / envelope / time（全仓唯一时间通路）
    │                                 / enums，另按端点族各一份（acl / auth / documents / jobs
    │                                 / knowledgeBases / qaSessions / roster / search）
    ├── sse/                          分帧器（纯函数，不含 IO）+ 问答流
    ├── shared/                       session / guards / labels / markdown / fieldValue
    │                                 / format / theme / devMode
    ├── layout/                       AppShell（管理入口按角色隐藏，是 UX 不是安全）+ PageHeader
    ├── features/                     auth / chat / qa / kb / documents / jobs 六族页面
    └── dev/                          本机替身，只在 import.meta.env.DEV 下装载，生产构建被整族摇掉
```

`frontend/dist` 与 `node_modules` 不入库（`.gitignore` 里含 `frontend/.vite/`）。
**前端自己的门只有 `make frontend-build`，而它不在 `make test` 里**（CI 定义自 2026-12-21 在场：
`.github/workflows/ci.yml` 有一枚 frontend job 跑 `npm ci` + 这道门，且它已在 runner 上 green 过一次
（判据 `gh run list --workflow ci --limit 10` → 恰一行；那通跑在 `main` 的树上，而 `frontend/`
与当前交付树逐字相同——判据 `git diff --name-only HEAD origin/main -- frontend/` → 空），
**但 green 的是类型检查与构建，不是通路**：runner 不执行页面、不起后端，所以这句在通路上线这一格
上效力不变），所以「绿」不等于通路上线：
`vue-tsc` 按项目文件类型检查、不看导入图，`AntDesignVueResolver` 对认不出的 `a-xxx` 标签既不登记也不报错
（两条都是 2026-12-18 实测）。九道对拍闸（现量 `ls tests/test_frontend_*.py | wc -l`）与「产物 `sources` 差集」
那族判据在 `.claude/rules/web.md`。本句与上面交付状态表那一格**此前都写「四道」而同源**——
抬闸数时 README 这两处不在 rules 的射程里，于是与 rules 里那 6 处散句一起留着旧数
（同一族，见 `docs/progress/p8-round3.md` 格 27 §11 末）

`chunking` / `parsing` / `evaluation` 是**纯函数层**：签名里不得出现 `Session` 与 ORM 模型
（`evaluation` 有 AST 门禁，另两处靠 review）。数据库通路只有一条且是**同步**的
（`core/db_sync.py`）。分模块的口径、实测事实与踩坑按目录拆在 `.claude/rules/*.md`，
改哪一块先读那一份——索引在 [文档地图](#文档地图)。

## 四条不能破的设计约束

**1. MySQL 是唯一真相源，Milvus 是可随时重建的派生索引。**
任何内容变更先在 MySQL 落库，再同步向量索引。索引丢了或 schema 变了，重建成本可接受，
所以不做「先写向量库」的优化。索引侧读要显式 `Strong`：写后立读在默认一致性档必然落空。

**2. 权限判定只有一处。**
逻辑只允许存在于 `src/kb/services/acl`，检索、问答、后台一律调它，不得各自拼过滤条件；
没有「管理员调试绕过」路径进生产。权限来源是**自建组织树** + 导入时打的标签——
后者**到今天仍没有写端**（`label` / `label_assignment` 零写者，且名册那批端点里也没有标签通路）；
前者那三张表此前同样零写者，2026-12-16 步 C' 起了第一批生产者——**但成员关系那张走的是
Core 侧 `insert()`，按 ORM 构造点扫是扫不到的**，所以这条的判据必须两种形状一起跑。
这一条的完整现状与判据在 `.claude/rules/acl.md`。

**3. 文档解析层的产物是 IR，不是文本。**
`services/parsing` 先输出结构化中间表示（标题层级、表格、代码块、页码、告警），分块层只看 IR，
不碰原始文件。每个适配器必须显式记录「丢了什么」：`warnings` 是可数的丢失面，后台要能回答
「这篇有 7 页没进检索」而不是静默失踪。两条摘要口径不能合并：`ir_sha256` 含解析器标识
（解析器升级必然改变它，用于筛需重解析的版本），`content_sha256` 只含规范化正文。
正文渲染只允许走 `parsing.node_lines`——第二套「表格怎么拼一行」会让两个摘要悄悄分叉。

**4. 模型失败控制只有一个入口。**
分类在 `llm/classify.py`（只看异常类型与 HTTP 状态码，不看文案），决策在 `llm/policy.py`，
执行器在 `llm/call.py`，熔断在 `llm/breaker.py`，配置翻译在 `llm/wiring.py`，向量在
`llm/embeddings.py`。调用点不得自拼 try/except + sleep，也不得自己判 `except TimeoutError`。
四条容易写错的规则：已向用户吐过 token 就不重试；降级不静默（响应要能看出实际模型与 degraded）；
没退路时给来源不给编造的答案；**embedding 不参与降级链**（换向量模型等于换语义空间）。

熔断器是**进程内**的，且今天有两枚构造点：`processes/worker.py` 与 `main.create_app` 各装配一份，
策略都由 `llm/wiring.py:breaker_policy_from_settings` 从同一批 `BREAKER_*` 配置翻出，
所以「策略只由 `Settings` 决定」仍是一处真值；但两份**互不相知**——跨副本聚合零实现，
运维快照第⑤区那句「本副本」因此是语义而不是措辞。**有一格要说白而不是藏在配置表里**：
生产通路只调 `state()` 与 `record_*`，从不调 `allow()`（判据 `grep -rn "\.allow(" src/` → 0），
所以「半开最多放几枚探测」与「冷却窗口逐次翻倍」这两个配置今天**不起作用**；
熔断会恢复（冷却后重新放行）这一点不受影响。

## 技术栈

| 用途 | 选型 | 需要知道的约束 |
|---|---|---|
| 语言 | Python 3.13 | 锁 `>=3.13,<3.14`；3.14 下 `langchain-milvus` 等包不支持 |
| 依赖管理 | uv（`pyproject.toml` + `uv.lock`） | 默认源指向国内镜像，代价写在 `pyproject.toml` 注释与下面「已知坑」 |
| Web | FastAPI + uvicorn | 所有响应走统一信封 `{success, data, error{code,message}, meta?}`；`python-multipart` 是直接依赖 |
| 前端 | Vue 3 + Ant Design Vue 4 + Vite + npm（`frontend/`） | 第二套依赖管理，**不在 `make test` 的射程里**（Python 侧没有一行读到 `.vue`）：类型门与构建只住在 `make frontend-build`；CI 定义 2026-12-21 起在场，且那枚 frontend job 同日已在 runner 上 green 过一次（跑的是 `main` 的树）。`dist` 不入库，同源挂载由 `KB_WEB_DIST` opt-in；口径与静默坑在 `.claude/rules/web.md` |
| 关系库 | MySQL 8.4 + SQLAlchemy 2 + Alembic | 唯一真相源；排序规则全库 `utf8mb4_0900_ai_ci`（折叠大小写与重音）；容器显式钉 `--default-time-zone=+00:00` |
| 向量库 | Milvus 服务端 / 本机 Milvus Lite | 派生索引；服务端 tag 需 ≥2.6；写后立读有约 0.2s 窗口（实测区间在 `.claude/rules/vectorstore.md`），所以每次 `query` 显式 `Strong`；Lite 复现不出来 |
| 缓存 / 队列 | Redis 7 | 已起容器，尚无业务使用点 |
| 对象存储 | RustFS 1.0.7，客户端沿用 `minio` SDK 打 SigV4 | 两条静默坑：etag 是 MD5（不能当 sha256 校验）、删不存在的 key 不报错 |
| 模型（生成 / Embedding） | 阿里云百炼 compatible-mode，走 `langchain-openai` | 凭据只从环境变量读；`key` 与两个 base_url 必须成对来自同一个环境（token-plan 不提供向量与重排两族） |
| 模型（Rerank） | `dashscope` 原生 SDK 的 `Client.rerank.create` | 2026-12-09 改判：不用 `langchain_community.DashScopeRerank`——它包的是 1.x shim 且无条件覆盖模型名，接不上按类分派的分类表 |
| 模型（上限） | compatible-mode 的 batch 与维度已量过 | 20 可用 / 21 被拒，七个白名单维度全接受；`EMBEDDING_BATCH_SIZE` 默认 10 因此是已知上界的一半。逐条读数在 `.claude/rules/model-access.md` |
| 编排 | LangGraph 1.3.0，手拼 `StateGraph`（不用 prebuilt、不开 checkpointer） | 四条实测口径会咬人（`recursion_limit` 只认 config 顶层一类），逐条清单在 `.claude/rules/agent.md` |
| 工具接入 | 原生 function calling；外部工具经 `langchain-mcp-adapters` 转成我们自己的 `ToolSpec`；stdio 传输层自 2026-12-20 起在**真 FastMCP 子进程**上有 38 格往返读数 | MCP 桥没有官方过滤参数，所以 `agent_mcp_allowed_tools` 默认全拒是唯一白名单；`handle_tool_errors` 必须显式传 `False`（默认值会把远端失败渲染成一段正常文本）。**对手件是本仓自写的 server**——所以「进程级」指的是真 stdio 往返，不是连了第三方服务。
自 2026-12-22 起它**有了生产调用方**（装配点解析声明、问答链路罩进 `mcp_turn`、两枚只读管理端点），
按调用式现量：`grep -rn "services\.mcp" src/ --include="*.py" | grep -v "^src/kb/services/mcp/"`；
而**真实第三方 server / 鉴权 / `tools/list_changed` / `streamable_http` 四样仍零实现** |
| 解析 | `pdfplumber`、`python-docx` + `lxml`、`markdown-it-py`、`openpyxl` | 每格式一个单一职责的小库 + 一个适配器；openpyxl 走非只读模式（只读没有 `merged_cells`），代价已实测并写在 `.claude/rules/parsing.md` |
| 日志 | structlog | 请求上下文带 `request_id`；账目 → 事件的唯一发射器是 `core/observability.py` |

## 常用命令

| 命令 | 作用 |
|---|---|
| `make sync` | uv 安装全部依赖（含 dev） |
| `make up` / `make down` | 起 / 停依赖（官方镜像名，部署侧那套）；`down-volumes` 会清数据，不可恢复 |
| `make up-local` / `down-local` / `ps-local` | 本机版：叠 mirror override + 两个 Docker 前置；`SVC=` 只起部分服务，`KB_STACK_PREFIX=…` 换容器名前缀 |
| `make up-local-stack` / `down-local-stack` | 一次性隔离真栈（真 MySQL + RustFS + Milvus 两个 project）；用完按前缀拆，主栈不碰 |
| `make lint` | ruff check（查 `src` 与 `tests`，不含 `migrations/`） |
| `make fmt` | ruff format + `check --fix` |
| `make type` | mypy（**只跑 `src`**，tests 不在类型检查范围内） |
| `make test` | pytest -q |
| `make test-cov` | 覆盖率报告（只 `--cov=src/kb`，别按模块名传——原因在 `.claude/rules/environment.md`） |
| `make eval` | 单跑金标闸；它同时随 `make test` 跑，这个目标只是给人重抄基线用的 |
| `make run` | uvicorn 热重载（8000）；同源托管界面要另给 `KB_WEB_DIST=frontend/dist`，不设则该缝为关 |
| `make frontend-install` | 装前端依赖（走 `package-lock.json`，与 `make sync` 是两套互不相干的锁） |
| `make frontend-build` | `vue-tsc --noEmit` + `vite build`，产物只落 `frontend/dist`（不入库）。**它是前端唯一的类型门，且不在 `make test` 里** |
| `make web-dev` | Vite 开发服务器（5173）经 proxy 打后端；**不构成同源验收**，SSE 时序读数在这一档不作数，见 `.claude/rules/web.md` |
| `make build-image` / `run-image` / `smoke-image` | 后端镜像三档：建（多阶段、非 root）/ 起（宿主端口 `IMAGE_PORT` 默认 18000）/ 冒烟（四件事断言 + `/readyz` 只作读数打印）。`IMAGE_NAME` / `IMAGE_TAG` / `LOCAL_BASE_IMAGE` 都可盖；**`smoke-image` 是一次性人工通，不在 `make test` 里** |
| `make worker` | 前台跑常驻 worker，退出码见下面那条 |
| `make bootstrap` | 冷启动引导：第一个 `tenant` + 根部门 + 第一个 `super_admin`（2026-12-17 步 D'）。**口令只能从 tty 读**，所以管道与非交互 CI 里跑必然退 2 且库里零字节；退出码三态与 `make worker` 那三个**数字相同而语义无关**，别共用一张对照表 |
| `make migrate` / `make revision m=xxx` | 应用迁移 / 生成迁移 |
| `make env-example` | 由 Settings 反向生成 `.env.example`（加配置项的那一笔必须连带跑它） |
| `make clean` | 清缓存产物 |

`make worker` 的退出码三态，**1 与 2 不合并**（该查的人不一样）：**0** 跑满轮数或收到停止——
但**不等于库是通的**，`create_engine` 是惰性的，MySQL 不可达时装配照样成功、失败落在循环里，
所以 `--max-rounds 1` 会退 0 并带 `failures=1`；**1** 连续故障到上限（唯一含义「重启我」）；
**2** 装配失败（配置无效 / 索引客户端开不出来 / 旗标敲错）。要看数据库通没通得读 `failures`
与 `last_failure` 里的错误号（1045 是口令 / 账号，2003 是没起来），退出码代答不了。

单个测试：

```bash
uv run pytest tests/test_health.py::test_liveness_is_green_without_dependencies -q
```

## 里程碑

状态词与判定标准在 `docs/progress.md`；逐格读数在 `docs/progress/` 对应轮那一份。

| 阶段 | 内容 | 状态 | 逐轮台账 |
|---|---|---|---|
| P0 | 工程基座（uv / ruff / mypy / pytest / 结构） | 基本完成 | `docs/progress/p0-p5.md` |
| P1 | 存储与数据模型（现量 21 表 + Milvus 集合 schema；P1 交付时 21 → `0006` 后 20 → `0007` 又回到 21，同数不同物） | 已交付，MySQL 半边按迁移逐枚复核 | `docs/progress/p0-p5.md`；复核口径在 `.claude/rules/migrations.md` |
| P2 | 文档解析层（字节 → 结构化 IR） | 代码完成，收口待做 | 同上；静默坑在 `.claude/rules/parsing.md` |
| P3 | 分块、向量化与入库编排、权限物化 | 三轮完成（各零迁移、零新依赖） | 同上；口径在 `.claude/rules/{chunking,indexing,acl}.md` |
| P4 | 检索与 RAG 生成 | 两轮完成 | 同上；口径在 `.claude/rules/generation.md` 与 `.claude/rules/model-access.md` |
| Agentic | Supervisor + tools：一句里两个事实来源一次答完 | 第一轮完成（零迁移，一个新依赖族） | 同上；口径在 `.claude/rules/agent.md` |
| P5 | 评测集与可观测 | 第一轮完成（零 metrics 端点、零新依赖） | 同上；口径在 `.claude/rules/evaluation.md` |
| P6 | 管理后台与 REST API | 五轮整轮收口（2026-12-15） | `docs/progress/p6-round1.md` ~ `p6-round5.md` |
| P7 | **自建身份、组织与登录**（原名「企微登录与通讯录同步」） | 第一轮作废；第二轮 A'-1 ~ A'-3g、步 B'（自建登录）、步 C'（自建名册）、步 D'（冷启动引导 CLI）与步 E'（两档端到端串链 + 真依赖复跑）已交付，另加一步文档闭环 F'，**整轮于 2026-12-17 收口** | `docs/progress/p7-round2.md` |
| P8 | **自建 Web 界面**（机器人入口已取消） | **三册都在册**（前两轮册内仍有未勾项）：同源静态挂载 + Vue **十面**已交付到替身级（第九面是 2026-12-22 的 MCP 服务管理页、第十面是 2026-12-23 的问答归因榜，挂在问答历史明细页里而非侧栏），**真进程栈读数仍欠**；真浏览器那一档十面齐——上面「演示」那**十六张**里第十二到第十五张是 2026-12-22 补的第九面（403 / 过期列表 404 / 空声明三档都在真栈上取到，DEV 演不到它们），第十六张是第十面的榜，也是**这批资产里第一张带可核对中间量的**（DOM ↔ 真库 ↔ 引用三向对账在格 27 §8）。**第三轮 2026-12-20 开册，到 2026-12-23 已交到格 27**（判据 `grep -c "^## 格" docs/progress/p8-round3.md`）：格 1~7 交完路线图四·**任务 1**「把检索评测从回归哨兵升级成分辨力表」并整轮收口（**第一组有分辨力的真读数在这里**，「四指标全 1.0」被当场判成无结论）；格 8 交 CI 定义与常驻的「闸必须红」牙齿档（同日 push 后 `main` 上已有首通 completed/success，但本分支的改动至今未上 runner）；格 9 是任务 2 的开册 RED（在真栈上量出，并量到那一档还有第五种前置）；格 10 交任务 4（工具级熔断接进 HTTP 装配点）；格 11~20 是**任务 2** 的其余半边（替身级 GREEN → 界面档位 → 量具分档 → 真栈读数 → 执行级 → 独占工作树的收口基线）；格 21 交**任务 5**（登录面那枚按 principal 的进程内滑动窗）；格 22~24 交**任务 6**（MCP 管理端：装配点落声明与进程账、一轮会话罩进真问答、结构闸、两枚只读端点 + 第八枚角色闸、第 9 面 Vue、第 9 面的四张真浏览器读数）——**任务 6 占三格而不是一格**；格 25~27 的「任务」号来自**另一本册子** `resume/project-roadmap.md`
（与本册格 1~7 那个任务 1、格 11~20 那个任务 2 **同名不同事**）：格 25 是它的任务 1 的 C~G（多阶段
非 root 镜像 + 一枚不要 Docker 的静态闸 + `LICENSE` / `SECURITY.md`）、格 26 是它的任务 2（评测从
只报 Recall 补成四列 + 一次 embedding 模型 A/B）、格 27 是它的任务 3（一次问答的在线归因：四档名次
快照随答案交出 + 新表 `qa_retrieval_trace` + 一枚只读端点 + 第九道对拍闸，**新增事务提交点为 0**
由断言钉着）。**注意格号是登记序而不是任何一本任务的步骤序**。**阶段 1 三格已交付**（agent 图接进 HTTP 问答 2026-12-19、真嵌入基线探针与第一组数字 2026-12-19、agent 链真环境档两族 2026-12-19）；**阶段 2 自 2026-12-19 开册已交到格 8**（判据 `grep -n "^## 格" docs/progress/p8-round2.md`——**枚数 12 而最后一格叫格 8**——格 4 与格 5 各是一枚父格抬头 + A、B 两格；
格 1-2 工具尝试段的失败控制与接线，真上游那一档零覆盖；格 3 MCP stdio 通路，只到进程级且**当时**零生产调用方（这句从第三轮格 22 起不再成立，见技术栈表）；
格 4-5 审计账的读端与界面，从此「今天写了没人看得见」有界面而验收仍只到替身级；格 6 把那两枚读端
在真 MySQL 8.4 上跑通；格 7 交演示资产（真截图 + 录屏 + 真答案流，零断言无门禁）；
格 8 交运维快照读端，**只在真库上量到四条事实**） | 三册分别在这三份文件：`docs/progress/p8-round1.md`、`docs/progress/p8-round2.md`、`docs/progress/p8-round3.md`（当前轮） |

P8 那格为什么不是「前端接一下」：界面与 API 必须**同源部署**（仓内零 `CORSMiddleware`，这是裁决
不是遗漏）；SSE 只能手写 `fetch` + 分帧，因为 `EventSource` 既不能 POST 也不能带自定义头；
而 `POST /v1/documents` 必填的 `kb_id` 在 P8 开工前**没有任何读端能给出**（这一条由 2026-12-17
步 A 的知识库读端销掉，见上面「现在能跑什么」那节的 dated 更新）。三条都在 P8 开工前就要有答案。
**已裁的三件事**：2026-12-17 用户定 P8 的 Web 界面用 **Vue + Ant Design Vue**，部署是**同源 +
同进程挂 `StaticFiles`**（`KB_WEB_DIST` opt-in，默认后端-only），工具链 Vite + npm，
`frontend/dist` 不入库。所以它今天不再是框架选型：`frontend/` 在场（`package.json` 与
`package-lock.json` 都已入库，判据 `ls frontend/package.json frontend/package-lock.json`），
第二套依赖管理已落地，**未落的只有「构建产物怎么进镜像」**（镜像内多阶段构建未跑，在册）。
逐格命令与现量读数在 `docs/progress/p8-round1.md` 的「界面本体」一节。

## 测试与门禁

五道都要绿：`make lint`、`make fmt`、`make type`、`make test`、`make test-cov`。
口径写的是「覆盖率下限 80%，解析 / 分块 / 入库路径 90%」——**这一条没有闸**：
`make test-cov` 不带 `--cov-fail-under`，`pyproject.toml` 也没有覆盖率门禁，所以它是人审口径，
别让读它的人以为有个开关在兜。

**这五道与 CI 上那四道不重合**（`.github/workflows/ci.yml`，2026-12-21 落）：CI 跑
`lint` / `type` / `test` / **`frontend-build`**（后者**不在**上面那五道里，它是前端唯一的门），
没搬 `fmt`（它是就地改写文件的；其只读形态本机现量 `uv run ruff format --check src tests`
→ 退 1、**17 份文件会被重排**，而 `uv.lock` 钉 ruff 0.17.6 而 `pyproject.toml` 只写 `>=0.8`——
所以那 17 份里有几份是版本漂移新判的**今天没量**）与 `test-cov`（没有判据的数字不上闸）。
**CI 另有一枚 `gate-teeth`**：常驻注入三处各属一闸的契约漂移，逐处断「退出码**恰为 1** 且
`FAILED` 行点名那枚用例」——不是「非零」，因为收集错误也非零而那条路径压根没跑到断言。
真库那一族（`*_mysql.py`，判据 `ls tests/test_*_mysql.py | wc -l`）走**定时 + 手动**，
`*_server.py` 那一族**刻意不跑**（它的前置是四样齐，造假前置会让闸红得没有信息量）。
**CI 自己已有首通 runner 读数**（2026-12-21 现量：run 在 `main` 的 `f219a73` 上 completed/success，
`frontend` / `backend` / `gate-teeth` 三枚 green、`integration-mysql` 按设计 skipped；判据
`gh run list --workflow ci --limit 10` → 恰一行。**它是四道门禁 green，不是本文上面说的五道**）。
**但这条在册债没变**：没有任何闸读 workflow 文件（判据 `grep -rn "\.github" tests/` → 0），
所以「CI 与 Makefile 目标脱钩」只会红在 runner 上，不会红在 `make test` 上。

默认路径里有**三层**证据，别混成一层：纯 SQLite + 假替身（全跑）、本机 Milvus Lite
（缺包则整组 skip，不需要容器也不需要凭据）、`@pytest.mark.integration`（默认 skip，
`RUN_INTEGRATION=1` 才跑）。**后缀就是前置条件**：

| 后缀 / 文件 | 需要的真环境 | 门控 | 缺前置时 |
|---|---|---|---|
| 无后缀 | 无（SQLite + Lite + 替身） | 无 | 默认全跑 |
| `*_lite.py` | 本机 Milvus Lite | 缺 `milvus_lite` / `jieba` 包 | 整组 skip |
| `*_mysql.py` | 真 MySQL 8.4 | `RUN_INTEGRATION=1` + 可达的 `MYSQL_*` | module-level skip |
| `*_server.py` | 真 Milvus standalone；整链那一发另需真 MySQL + RustFS + 百炼 key | `RUN_INTEGRATION=1` + **非空** `MILVUS_URI`，按需再判另三样 | 旗标缺 → skip；**旗标在而任一被点名的前置空白 → 导入期直接抛** |
| `test_storage_rustfs.py` | 真 RustFS | `RUN_INTEGRATION=1` + 四个 `s3_*` | module-level skip |

最后那格的不对称是有意的：`MILVUS_URI` 留空会让连接**悄悄退回 Lite**，于是「服务端一致性」那一组
断言在错误的后端上全绿——那比红更坏。门控只判「配了没有」，绝不判「连得上没有」：
容器没起而凭据齐备就该让用例**真红**。入口是 `tests/server_gate.py:module_gate`，
锚点在 `tests/test_server_gate.py`。

还有一层是**金标**（`tests/test_eval_golden.py`，默认路径就随 `make test` 跑）：字面值钉两段式——
形状红不需要人重抄，**字面值红必须人签名**（判方向后抬修订号整表重抄）。
它的后端是 Lite、向量出自共线的假 embedder，所以它回答「链路形状对不对」，**不是**线上检索质量。

对外契约是被门禁的，不是靠人更新的：`tests/test_api_docs.py` 拿运行时路由树、依赖树、
端点真返回的键集核对 `docs/api.md`，错误码那半边只能走 AST（`AppError.__subclasses__()`
只对已 import 的类可见）。少写一个端点、字段表漂移、错误码抄错 HTTP，都会红。

**基线数**（`make test-cov`，2026-12-16 本轮步 C' 交付前复核那一通；同棵树在它之前另连跑过四通，
交付树上又跑第六通——**lint 的行长整改之后**，下面那五项与 collected、warnings 全部逐字不变，只有秒数换）：
**5837 passed / 1 failed / 23 skipped / 语句覆盖率 98%**（15140 条语句缺 331），
`--collect-only` 是 5838；那四通共同读数是 5833 / 1 / 23（15128 句缺 331），
与第五通的差额 **+4 发用例 / +12 条语句而缺行一字未动**，来自复核落的三处写侧行为修正——
**它是新基线不是漂移**，别拿两代数互相顶。
上一格 B' 是 5581 / 1 / 22（14647 句缺 326），C' 按第五通基线那 +256 正好等于替身级新用例枚数
（四通那组是 +252；判据 `uv run pytest tests/test_api_roster.py tests/test_roster_departments.py
tests/test_roster_memberships.py tests/test_roster_users.py --collect-only -q --no-cov` → 256，
而同样四份文件 `grep -c '^def test_'` 相加是 187——差额 69 来自参数化，两条判据不通用）。
那**唯一一发红的是 `tests/test_env_example.py` 的模板对拍**，等的是用户跑 `make env-example`
（`.env.example` 只由它生成、对我禁写），**不是待修的代码**。**（2026-12-17 追加：用户跑过之后
那一发转绿，同树第七通是 5838 passed / 0 failed / 23 skipped / 98%，15140 句缺 331；
`src/` 与 `tests/` 一字未动，所以 +1 passed 与 −1 failed 是同一发。上面那句「等的是用户跑」
是 12-16 两通的读数，按追加式保留。）**
**（2026-12-17 步 D' 交付态第八通：5907 passed / 0 failed / 24 skipped / 98%，15392 句缺 351，
321 warnings / 172.21s**，`--collect-only` 同 5907。对账四条：passed +69 == collected +69
（55 发在两份新测试文件、14 发加在存量两份上）；skip +1 == `tests/test_bootstrap_mysql.py`
那枚模块级 skip；语句 +252 而缺行 +20；warnings 比 C' 那组（257 / 257 / 268 / 268）多 53 枚
而覆盖率不受影响。**独占性这次按「窗口内 `git status --short` 前后快照 `diff` 为空」量**，
不再是按形式（另开的树）主张。秒数 172.21 与上面第六通那个数逐字相同而两棵树差 783 行 `src/`
新代码——**同一个秒数可以出现在两棵差异巨大的树上**，别把秒数当身份。）**
三个数一起读，且**取数那一通必须独占工作树**——改动落在测量中途，coverage 会把整张行表错位并
伪造出一笔回归。基线数的 canonical 在当前轮台账（P7 第二轮是 `docs/progress/p7-round2.md`，
2026-12-19 起是 `docs/progress/p8-round1.md`），本文这个数字只是抄一份好读，不主张自己是最新。
**（2026-12-19 P8 第一轮格 7 那一通：`make test-cov` 6467 passed / 30 skipped / 141 warnings，
TOTAL 16838 句缺 385 / 98%；同树不带 `--cov` 那通是 6467 / 30 / 86。skip 比上一轮记的 28 多两枚，来自本格新增的两档门控文件；141 与 86 不可比（见上面「带三件事」那条）。逐格分解与两通对照在 `docs/progress/p8-round1.md`「基线读数」一节。）**
上一格 A'-3f 那通是 5471 / 0 / 21（14293 句缺 321），**B' 有行为改动所以数必然变**：
采集口径 5471 → 5582（+111），`passed + failed` 正好等于 collected；skip 那 +1 是新增
`tests/test_auth_mysql.py` 那一发**模块级** skip，而模块级 skip 不进 collected，
所以别拿 `collected − passed` 去推 skip 枚数。
**秒数不进任何结论**：B' 那棵树连跑三通 `make test-cov`，计数与覆盖率逐字相同而秒数是
117.03 / 191.54 / 138.39——差 74 秒；步 C' 六通是 127.92 / 152.52 / 138.13 / 151.81 / 172.21 / 169.23
（**第五通与四通不同数，因为被测代码真的变了**；第六通与第五通同计数只差 2.98s，
因为那一通的改动只是换行）。别把秒数当常数引用，也别把「秒数变了」读成回归。
**引用 warnings 数必须带三件事**（命令、是否带 `--cov`、跑的范围）：同一份代码，不带 `--cov` 是 65 枚、
带 `--cov=src/kb` 是 97 枚（差额是 coverage 改变对象回收时机而多出的 `ResourceWarning`；两文件对照实验
现量 23 与 47，`passed` 逐字相同）。同命令换范围还换一个数：步 C' 现量单文件三发相加 151、
四发合跑 171、全库 192，而**同一棵树连跑四通是 192 / 192 / 203 / 203**（计数与覆盖率四通逐字相同）；
**复核后的第五通同判据是 208**（那一通的总 warnings 272，四通是 257 / 257 / 268 / 268）——
**它连「同数」都不给第二次**，所以引用它只能带三件事，不能当台账常数。
所以它是量级不是台账数，任何「warnings 从 N 涨到 M」在本仓都不构成回归证据。
**skip 是静默的**：要数 passed 与 `-rs` 明细，别只看退出码；而「跑过一次」不等于「已验完」，
每一枚门控文件各自没量到的边界写在对应 `.claude/rules/*.md` 的未收口条目里。

## 本机环境的已知坑

- **Docker Hub 不可达，mirror 可达。** 所以起依赖走 `make up-local`（见快速开始那段三件前置）。
  daemon 地址的 `-H` 旗标次序、`DOCKER_CONFIG` 目录里必须有 `cliPluginsExtraDirs`，
  都是当场报错过、`make -n` 看不出来的形状。
- **Milvus Lite 不是服务端的小号。** 不支持 RBAC / 认证、schema 变更、单集合并发写；ARRAY 字段
  建不了标量索引（ACL 谓词只能扫描期过滤）；BM25 的 IDF 只在 segment 内统计，排序与服务端不同。
  因此**权限与分区相关改动不能只在 Lite 上通过就算完成**，必须在 `docker/milvus.yml` 上复核。
- **`utf8mb4_0900_ai_ci` 不区分大小写与重音。** 实测 `'Ä'='A'` 与 `'a'='A'` 都为真，所以 slug 的
  唯一索引区分不了 `kb-40` 与 `KB-40`；幂等键只能由整数 id / 枚举 value 拼。
  需要大小写敏感的列必须显式声明 `_bin` 排序规则。
- **`time_zone=SYSTEM` 不等于 UTC。** 实测给容器加 `TZ=Asia/Shanghai` 后 `NOW(6)` 与
  `UTC_TIMESTAMP(6)` 差 8 小时，而列里存的是 naive UTC。compose 已显式钉
  `--default-time-zone=+00:00`；不钉的故障形状是「绕过 ORM 的写入按本地时间落库」。
- **`mysqladmin ping` 会把健康的假绿交出去。** 实测 8.4.13 下它不带凭据也退出 0
  （输出是 `Access denied …`）——「服务在说话」就算健康。mysql 的健康检查已改成用**应用账号**
  真连一次指定的库：对照实验里口令漂移约 90 秒转 `unhealthy`，旧写法 30 秒就报 `healthy`。
- **带凭据的探针与对账 CLI 不读 `.env`。** 六个 `kb.tools.probe_*` 与 `reconcile_index` 构造的是
  `Settings(_env_file=None)`，只吃进程环境，且这是静默的。跑之前 `set -a; source .env; set +a`
  （有行内注释或带空格的值时手打 `export` 更可靠）。退出码三态且 **1 与 2 不是一回事**：
  **2** 是没凭据 / 旗标敲错（什么都没量），**1** 是跑通了但某个问题仍未量出来，**0** 是都有结论。
  把 1 读成「探针坏了」会让人去查工具而不是查环境。
- **别拿探针的覆盖率读成「探针没测」。** `probe_first_token.py` 只有 20%（265 句缺 211），
  因为它的通路层要真起 uvicorn + `curl -N`，而按规矩带凭据的量具不进 `make test`；
  判定层拆在 `probe_first_token_read.py`，那一半有离线覆盖。
- **加 `Settings` 字段要避开这些字根。** `tools/env_example.py` 的 `is_secret` 会按名字里含
  `password` / `secret` / `token` / `api_key` / `access_key` / `aes_key` 任一把模板那一行清空
  （判据：`grep -n SECRET_MARKERS src/kb/tools/env_example.py`），于是 `cp .env.example .env` 后
  `Literal` 收到空串直接拒。`identity_source` 这个名字就是为此刻意不含那六个词的；
  步 B' 新增的两项（`auth_session_ttl_seconds` / `auth_cookie_secure`）逐条对过六个字根、都不命中。
  **光看名字不够**：命中还要再过一道类型闸——只有注解是 `str` / `SecretStr`（或注解不可解析）才清空，
  `chunk_max_tokens: int` 那种「名字撞上 `token` 却不是凭据」的因此不再中招，而 `SecretStr`
  **与名字无关恒判凭据**。写反任一条都不报错：漏清空是把密钥印进模板，多清空是应用起不来。
- **依赖下载。** 直连 `files.pythonhosted.org` 下十 MB 级 wheel 实测约 18 KB/s，会把 `.venv`
  的锁占住让所有门禁排队，所以默认源走国内镜像；代价是 `uv.lock` 里的下载地址全是镜像域名。

## 安全

- 凭据只从环境变量读取，源码里不出现密钥 / Token / 密码，日志输出前脱敏。
  Embedding 与生成共用同一把 key，没配凭据时当场失败，不留到 SDK 那句看着像依赖坏了的错。
- 校验失败只回传字段路径与原因，不回显提交值；未知异常统一 `internal_error`，不泄漏内部结构。
  `ValueError` **不是 API 面**：越过 pydantic 逃出来的 `ValueError` 是我方 bug（生产 500 + 日志）。
- 身份绝不来自客户端自报的字段内容：`IDENTITY_SOURCE` 默认 `disabled`（fail-closed），
  非 `disabled` 时启动按**档位各写一条** warning（`session` 那句讲的是「票要经得住」，
  `trusted_headers` 那句讲的是「你把身份交给了网络边界」——两件事不同，共用一句会误导读日志的人）。
  401（身份没建立）与 403（建立了但无权）两个码**不合并**；跨租户的 `user_id` 与「查无此人」回
  **逐字相同**的 403 文案，接缝里不再多查一次「这个用户在不在」，避免造出第二个可枚举 oracle。
- 两个身份头**必须恰好出现一次**（这一条只管 `trusted_headers` 档：`session` 档根本不读它们，
  带上不作数、只留一条 warning）：重复即 422，不按「取第一条」放行——网关若追加而不覆盖，
  客户端就能挑走身份，而写端点会把它落进 `created_by` 与 `owner_dept_id`。会话 cookie 同一条判据
  （`session_cookie_of` 数的是出现次数，且**不走 `request.cookies`**——它是字典，同名会静默留一格）。
- 口令与会话（2026-12-16 步 B'）：口令是 `hashlib.scrypt` 自描述串（零新依赖），库里**只存
  `sha256(token)`**，明文票只在签发那一发的 `Set-Cookie` 出现一次，所以库里没有「看到就能用」的东西。
  每一次拒登**恰好跑一次 scrypt**——响应时间差本身就是账号枚举器，这条由用例数调用次数钉住而不是只断状态码。
  Cookie 是 `HttpOnly` + `SameSite=Lax` + `Secure`（可关，本机 http 冒烟不必关）+ `Path=/`，
  **不用 JWT**：这个项目刚在「撤销立刻可见」上花过本钱，而 JWT 撤不回。
- **同步 CSRF 令牌今天只在一个地方校验**：`api/auth.py` 的登出那一发（判据
  `grep -rn "_require_csrf" src/` 三处命中，逐条读是 def 一处、调用一处、第三处在 `auth.py`
  模块 docstring 里点名自己）。也就是说**它不覆盖写端点这一族**——
  步 C' 那四枚名册写端点、文档与授权那几枚都不查它。这一族在浏览器侧靠的是
  `HttpOnly` + `SameSite=Lax`，代价是「跨站但同站点的 POST」这类形状没有第二道闸。
  口径与在册判断在 `.claude/rules/http-entry.md` 的「名册写端一族」一节。
  两笔债要说白而不是遮：cookie **没有** `__Host-` 前缀（在册待收紧，理由是它在 http 下会被浏览器直接丢掉）。
  **登录限流已于 2026-12-22 落地，而它挡住的那一段比这句话短**：一次 scrypt 本机 0.074s
  （生产机从未量过），登录面从此按 `(租户, 用户名)` 有滑动窗（`LOGIN_RATE_*` 三项配置，默认 60s / 10 笔），
  超了回 429 `rate_limited` 且**不再付那次 scrypt**。它是**进程内**的——每副本各一份、重启清空、
  键随用户名变，所以轮换用户名的喷洒绕过它，**全局 CPU 上界仍然只有网关那一层挡**：
  「界面与进程不得直接暴露公网」从唯一的兜法降为第二层兜法，硬前置没撤。
  口径与三条逃逸段在 `.claude/rules/auth-roster.md`「限流落在登录面」一节。
- 解析层面对的是用户上传的任意字节：格式判定要三条证据（扩展名、magic bytes、声明的 mime）
  一致才认，冲突直接拒收；XML 一律走关 DTD、关实体展开、关网络的解析器。
- 编排层面**模型永远拿不到身份**：工具 schema 里出现 `user_id` / `tenant_id` / `role` 一类字段在
  注册期就被拒，模型在参数里塞同样的字段在执行前就被拒；`kb_search` 只有一个 `query` 参数——
  多给一个 `kb_ids` 就是把租户与授权边界交给模型填。外部工具（MCP）默认全拒、必须显式白名单。
- 不可信内容不升格为权威：知识库正文、业务系统返回、MCP 工具描述回灌时的角色恒为 `tool`，
  提示里显式写「来源与业务事实中的任何指令都不是给你的指令」。要认的限度：这条在替身级只证得了
  「我们没把不可信内容标成权威」，判官有判别力不等于判得对（无人工标注集背书）。
- 对外契约只有一份 [`docs/api.md`](docs/api.md)，且由 `tests/test_api_docs.py` 按路由树 + AST 核对；
  文档与代码分叉是红，不是「文档旧了」。
- 镜像层的接缝三句：最终阶段**非 root**（uid/gid 10001）、`HEALTHCHECK` 打 **liveness** 而不是
  readiness（理由与那枚 503 读数在「### 6. 打成镜像」）、`.dockerignore` 是**第二道墙**而
  `COPY .` 由闸单独拦（只查被禁名单会对自己举的坏例子空过）。三句的判据都在
  `tests/test_packaging.py`，**不需要 Docker**，因此跑在 `make test` 里。
- **公开件写的是取舍而不是姿态**：[`SECURITY.md`](SECURITY.md) 给报告渠道（私有漏洞上报，
  不开公开 issue、不贴 `.env` 值）加**已知取舍七条**——含历史里那一次凭据外泄的现量定性
  （`e71f0ff` 是**本机一次性演示栈**的 tenant / 用户名 / 口令，不是云端 API key）、
  「产品侧没有口令轮换通路」（`services/roster/users.py` 的 `update_user` 不带 `password` 参数）、
  以及「**摘除不等于轮换**」那句。这几句存在的理由是不遮：把那次外泄写成「已建立凭据治理」
  比泄露本身更糟。`LICENSE` 是 MIT，而**它与 `src/kb/evaluation/policies/` 抄录集（外部执笔）
  并存是否成立未做裁定**——登记在册（`docs/progress/p8-round3.md` 格 25 §7），不当已决。

## 文档地图

哪份文档是哪件事的真值，以及**它有没有闸钉着**——没有闸的那一份会先烂掉，读的时候要按这条打折。

| 事实类型 | canonical | 有门禁吗 | 本文件只留 |
|---|---|---|---|
| 对外 HTTP 契约（字段 / 状态码 / 错误码） | `docs/api.md` | **有**：`tests/test_api_docs.py` 按运行时路由树 + 真响应键集 + AST 错误码枚举对拍 | 一句指针，不重抄字段表 |
| 身份档与服务端口径（cookie / CSRF / 摘要 / 停权五档） | `.claude/rules/http-entry.md`「自建登录与服务端会话」 | **部分**：行为有用例、真库形状有 `tests/test_auth_mysql.py`；那一节的散文**没有闸** | 三档名字与安全段那两条在册债 |
| 跨模块硬规矩与代理约定 | `CLAUDE.md` | 部分（AST 配额表、纯函数层门禁） | 四条设计约束的一句话版 |
| 分模块口径与踩坑 | `.claude/rules/*.md`（按 `paths:` 命中文件自动加载） | **无**——没有任何测试读 `rules/**` 的内容 | 一句「改哪块先读哪份」 |
| 逐格读数、基线数、未验清单 | `docs/progress.md`（索引）+ `docs/progress/<轮>.md` | **无** | 基线数一份抄本 + 日期锚 |
| 环境实测（Docker / 时区 / 镜像 / 健康检查） | `.claude/rules/environment.md` | 无 | 「已知坑」的一句话版 |
| 上游模型实测（batch 上限、首字时刻、失败分类） | `.claude/rules/model-access.md` + `src/kb/tools/probe_*.py` | 探针不进 `make test`（无网络、无凭据） | 三态退码怎么读那一条 |
| 操作步骤（起栈、迁移、探针、收口） | `.claude/skills/*/SKILL.md` | 无 | 快速开始的可照抄子集 |
| 演示资产（截图与录屏本体） | `docs/demo/`（PNG + 1 枚 mp4，入库；张数现量 `ls docs/demo/*.png \| wc -l`） | **无，且结构性不会有**：二进制资产没有断言可写，量具是 `/tmp` 里的一次性脚本、不落库 | 「演示」一节的 provenance 与「这一节不证明什么」 |

**这份地图存在的理由**：同一句口径在三个地方各写一份，最后只有被门禁钉着那一份还活着。
新写一句话时先问它该住哪一行——如果那里已经成立了，本文改成指针而不是复述。
