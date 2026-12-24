---
paths:
  - "src/kb/db/models/audit.py"
  - "src/kb/services/agent/context.py"
  - "tests/test_frontend_form_gate.py"
  - "tests/test_frontend_stub_limits.py"
---
# web · 第 04 片（自动分片，内容逐字搬自 `web.md`）

> 母文件 `web.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
     **2026-12-24 格 46 起这些页面抄件也进了同一枚闸的登记表**（档位 `page`）：闸只让它们
     **不许静默变旧**，**不裁该不该抄**——那条裁决仍在本档，且至今未翻。
  2. **替身层（`dev/`）必须抄**：它要在离线时演出后端那发 422，不抄就只会放行。
     抄件**从 2026-12-24 格 46 起有闸**（此前那句「今天这些副本一枚闸都没有——对拍闸只拍键集
     与调用点字面量、不拍数字」已被它自己兑现，别再照抄本句）：`tests/test_frontend_stub_limits.py`
     按 `(文件, 常量名)` 把三档抄件逐枚钉到 `src/` 里的真值符号上（`eq` 逐字等、`le` 不越服务端
     上界），并**三向**对拍成员：新写一枚抄件不登记 → 红；登记了而盘上没了（改名或删除）→ 红；
     豁免名单里那枚已不存在 → 红。立闸当天量到的第一发漂移在名册那支：替身抄的是 50/200，
     而 `api/roster.py` 声明的是 100/500——**两边都是绿的**，因为不填 `page_size` 时 DEV 给 50 行、
     真后端给 100 行，谁也没 422。
     **闸不判的三件事要逐样点名**，否则「数字有闸」会被读成「数字全管住了」：
     ① **不判该不该夹取**（见下面那条既有不同形）；② **不执行替身**——读的是源码文本，
     所以证的是「写出来的数字等于后端」，而**那几支分支真能被走到仍零常载体**（本轮未接 vitest；
     2026-12-24 格 49 起了两枚**手工**量具 `docs/progress/tools/stub-verdicts/`，
     其中 `stub_verdicts.mjs` 真调 `devSeam.respond(...)`，所以「零载体」今天要说成
     「有量具而无人被强制跑」——它们在 `make test` 与 CI 之外，机制在册见
     `docs/handoff/2026-12-22-在册未收口项.md`「替身与后端的判定形状差」第 4 项）；
     ③ **名字筛是词根式**（`MAX` / `MIN` / `LIMIT` / `SIZE` / `LENGTH` / `CHARS` / `BYTES` /
     `PAGES`），一枚 `const NAME_CAP = 200` 结构性读不出来，故另有下限与点名两枚守卫，
     改词根表要同改那两枚。
     现量与判据（**判据按目录不按文件**——2026-12-24 格 49 把逐字段判定抽进了
     `dev/auditResponses.ts`，按单文件写的旧判据当场读到 0，而东西一枚没少）：
     `grep -rn "^const AUDIT_" frontend/src/dev/`；**两枚 64 仍是同数不同源**
     （过滤器那枚的真值在 `db/models/audit.py` 的列宽，路径坐标那枚在 `services/agent/context.py`
     的关联串上界，列宽一改就分家——登记表刻意是两行，并由
     `test_the_two_64s_stay_two_sources` 钉住「不许抽成一枚复用两次」）。
     立闸当天还量到一格**闸结构上看不到**的洞：`createKb` 验 `name` 与 `slug` 而**不验
     `description` 长度**，而后端 POST 与 PUT 两档都写着 `Body(max_length=…)`——
     **「少一道判定」不是「写错一个数字」**，本闸抓不到它；要抓得拍「替身演了后端哪几道 422」——
     **那根轴 2026-12-24 格 49 已立**（`tests/test_frontend_stub_verdicts.py`，真值取
     `create_app().openapi()`，口径在 `web-02.md`「`problems[].field` 是 loc 串而不是字段名」那节），
     上面这个 `description` 例子已按表补上。**它没有让本节那枚闸失去主语**：数字仍归本闸，
     形状归那枚；两枚各自的下限守卫都在，**别指望其中一枚替另一枚响**。
     仍零的是三档：非整数的 query 判定、整数 path 坐标（替身结构性不判）、执行级——
     逐样带理由在册，`docs/handoff/2026-12-22-在册未收口项.md`
     「替身与后端的判定形状差：夹取那一族与少一道判定那一格」第 2~4 项。
     同族一条**既有**不同形**仍在**：若干支替身 handler 把 `page_size` **夹取**，而真后端八处
     `page_size` 声明（`grep -rn "page_size: Annotated" src/kb/api/*.py`）**全部**是
     `Query(ge=1, le=…)`，即**越界 422 而不是夹取**。今天界面发出的值都在界内所以无现实危害，
     藏的是下一次。今天**哪几支还夹取**由那枚闸的 `_CLAMPS` 表逐枚点名（带理由、只能被显式改小、
     新写一支当场红）；把夹取翻成 422 是行为改动，属另一格。
  3. **`api/` 里那枚「默认请求量」可以整枚省掉**：它是「不带 `pageSize` 时发几」而不是任何服务端
     约束，抄它只是把一处惯性变成第二份数（现量 `grep -rn "^const QA_PAGE_SIZE\|^const AUDIT_PAGE_SIZE" frontend/src/api/` → 两枚皆 100）。
     这一档在闸里标 `request`：等号成立只是惯性，判它**是为了让它不许长成第二份约束**；
     下拉分页那枚判 `le`（它是界面自己选的量，按 `eq` 判会把一次合法选择读成漂移）。
