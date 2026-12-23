---
paths:
  - "src/kb/db/models/audit.py"
  - "src/kb/services/agent/context.py"
  - "tests/test_frontend_form_gate.py"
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
  2. **替身层（`dev/`）必须抄**：它要在离线时演出后端那发 422，不抄就只会放行。
     但**今天这些副本一枚闸都没有**——那九道对拍闸拍键集与调用点字面量，**不拍数字**
     （枚数现量 `ls tests/test_frontend_*.py | wc -l`，别照抄本句）。
     现量与判据：`grep -n "^const AUDIT_" frontend/src/dev/fixtures.ts` → 四枚（两枚页大小、
     两枚串长，而**两枚 64 同数不同源**：过滤器那枚 import 自 `db/models/audit.py` 的列宽，
     路径坐标那枚 import 自 `services/agent/context.py` 的关联串上界，列宽一改就分家）。
     同族一条**既有**不同形：`grep -n "Math.max(1, Math.min" frontend/src/dev/fixtures.ts` → 四处
     handler 把 `page_size` **夹取**，而真后端八处 `page_size` 声明
     （`grep -rn "page_size: Annotated" src/kb/api/*.py`）**全部**是 `Query(ge=1, le=…)`。
     今天界面发出的值都在界内所以无现实危害，藏的是下一次；对拍闸不执行替身，**没有一道能读到它**。
  3. **`api/` 里那枚「默认请求量」可以整枚省掉**：它是「不带 `pageSize` 时发几」而不是任何服务端
     约束，抄它只是把一处惯性变成第二份数（现量 `grep -rn "^const QA_PAGE_SIZE\|^const AUDIT_PAGE_SIZE" frontend/src/api/` → 两枚皆 100）。
