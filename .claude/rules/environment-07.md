---
paths:
  - "Dockerfile"
  - ".dockerignore"
  - "Makefile"
  - "LICENSE"
  - "SECURITY.md"
  - "tests/test_packaging.py"
  - ".github/workflows/ci.yml"
---

# environment · 第 07 片（交付面：镜像 / 公开件 / 门禁的两档）

> 母文件 `environment.md` 只留分片索引。本片命中路径见上方 `paths:`。
> 2026-12-22 任务 1 新开的一片（此前交付运维的口径散在 03 / 04 的「本机起栈」叙事里，没有落点）。

## 交付面只有两档，混档会让「跑过」这句话撒谎

- **静态档**：`tests/test_packaging.py` 按**文本结构**断镜像与公开件（多阶段、非 root、基座精确 tag、
  探针打在册路由、`.dockerignore` 覆盖、make 目标进 help）。它**不需要 Docker**，因此跑在默认门禁里。
  为什么必须是文本断：镜像类的失败有两种，「建不出来」由 `make build-image` 自己报，而
  **「建得出来但内容不对」全都建得出来且构建日志一个字不报错**——把 `.env` 打进层、以 root 跑、
  探针指到不存在的端点、求职材料随 `COPY .` 进层，都是内容级缺陷，只能在内容上断。
- **运行时档**：`make smoke-image` 是一次性人工通，读数进轮次台账，**是证据不是门禁**
  （与 `docs/demo/` 那批截图同档）。
- **刻意没接 `tests/server_gate.py`**（这是相对原处方的改口，别顺手「统一」回去）：那套三态门控的
  四种前置全是**解析后的 Settings 值**，而一枚已建好的镜像引用不是任何一项配置；硬塞进 `module_gate`
  会让 `-rs` 摘要里的 skip 话术说谎——运维照话术补 Milvus，而本模块压根不看它。
- 同一条改口的连带：**镜像里换 base 到 distroless 会让 HEALTHCHECK 静默失效**（那一档没有 python，
  探针是 `python -c` + urllib 而不是 `curl`——runtime 基座里没有 curl，装它等于为一个探针引入一个包）。
  这一格今天**没有任何闸读**。

## HEALTHCHECK 只许打 liveness，readiness 归编排侧

探针打 `/healthz` 而**不是** `/readyz`：后者要连 MySQL 与 Milvus 才回绿，而依赖栈不在本镜像里。
拿 readiness 当存活探针的后果是「进程活着而依赖未接」被编排器反复杀掉，日志里一条应用错误都没有。
`make smoke-image` 那通量到 `/readyz` → **503**，它同时是这条口径的证据与「镜像只验过后端-only 无依赖
那一档」的边界读数——处方原文要的那半段（`/readyz` 绿 + 一发带身份头的 `/v1/whoami` 通）**需要镜像接进
依赖栈**，尚未做。探针路径与 `api/health.py` 的在册路由由 `test_packaging.py` 对拍，**端点改名即红**；
而该 router 若哪天加 `/v1` 前缀，那两格会一起红，那是**正确的红**。

## 基座名走 ARG，不写死 mirror 前缀

与 `Makefile:LOCAL_MILVUS_IMAGE`、`docker/mirror.override.yml` 同一族规矩（本机 Docker Hub 不可达，
见本文件 03 / 04 片）：默认值是**官方精确 tag**，本机由 `make build-image` 传
`--build-arg BASE_IMAGE=<mirror>/python:…`。把前缀写进 `Dockerfile` 会让所有部署侧跟着拉第三方副本。
`test_the_base_image_is_pinned_and_parameterised` 同时钉两端——默认值要精确（非 `latest`、带 tag）、
名字要能盖。**判据只看 `ARG BASE_IMAGE` 的默认值，不看 `FROM`**：`FROM ${BASE_IMAGE}` 里根本没有冒号，
按 `FROM` 判会把自己正当的写法判成红（写完几分钟后翻向才量到，同规矩 24 那句「RED 档不检验判据自身的
自洽性」）。

## `.dockerignore` 是第二道墙，且 `COPY .` 要单独拦

当前 `Dockerfile` 走**显式 COPY**，所以忽略清单没有一条是唯一防线——也正因为如此它更容易在没人看的时候
漂。两族判据分开钉：**(1)** `.gitignore` 里「目录形态且此刻在盘上」的每一枚必须同时在 `.dockerignore`
在场（把它挡在 git 外的理由就是挡在镜像外的理由：凭据、求职材料、缓存、副本树）；**(2)** `COPY` 的源
既不许命中本地专属名单，也不许**就是一枚点**——`COPY . .` 不含名单里任何一个字符串，只查名单会对自己
docstring 举的那个坏例子**空过**。新增一条 `.gitignore` 目录而忘了 `.dockerignore`，症状是「别人 clone
出来没事，拿这份建镜像就泄露」，两种坏法都不会出现在构建日志里。

## `if: >-` 的续行必须与首行同缩进（CI 那一族唯一的静默坑）

折叠标量**不是语法糖**：`>-` 只把「与首行齐平」的换行折成空格，**比首行更缩进的行按字面量保留 `\n`**。
`ci.yml` 的 `integration-mysql.if` 首版按 `||` 对齐续行，经 PyYAML 解出的是含三枚换行的串——yml 不炸、
lint 不炸、肉眼看也像对的。判据是把值真解出来打印一次（`换行数 == 0`），不是「文件能 parse」。
Actions 的求值器能不能吃换行**未证**（`act` 不在依赖里），所以这条是避免一个未证风险，不是修一个已证 bug。
**这条「解出来打印一次」从今天起不必靠人手动跑**（2026-12-24 格 40）：`tests/test_ci_workflow_shape.py`
把 `folded_line_issues` 钉成常载体闸（值里含换行即红），同一件还钉 `on.pull_request` 无 `types`、
标签名、`continue-on-error` 只许落在预检、`gate-teeth` 的 `needs`。所以本节剩下的「未证」只有一句——
**runner 的求值器能不能吃换行**，本机没有任何量具能答它。
另一格同族口径：`integration-mysql` 的第三入口走 **job 级 `if:` 加标签分支**，而不是给
`on.pull_request` 加 `types: [labeled]`——后者按事件模型会让整份工作流在打标签那刻重跑，
而需要的只是一枚 job 多一个入口。**这句写下时是推理，2026-12-23/24 已有读数**：标签先挂、
之后再 push 那一通走进真库档（PR #4）；「本分支至今未上 runner」那半句自 2026-12-23 起不再成立，
逐 run 读数在 `docs/progress/p8-round3.md` 格 29 §5 与格 34 §8。
**但同格另半句「标签与 PR 同时在场时首通（`opened`）就走进真库档」已被 2026-12-24 格 47 §8 否证并
就地改口**：`gh pr create --label` 是 create **之后**的另一次调用，而 `if:` 读的是**事件 payload
里那一刻的标签集**——现量 PR #21：PR 建 10:44:47Z、`labeled` 落地 10:44:50Z、`opened` 那通起于
10:44:51Z 而 `integration` 仍 **skipped**（**早一秒挂上也不进那份 payload**）；同一分支第二次 push
的 `synchronize` 通才拿到 PR 档首读（`51582539088` 的 `integration` = success）。
**连带否证另一支**：那通的 base 是 `feat/p8r3-task4-two-rulings`（非默认分支，stacked），
照样走进那一档，所以「stacked base 挡住真库档」不成立。
**旧引证要一并降级**：PR #6 那两通 run 起于 01:53:27Z / 02:04:41Z 而 PR 建于 01:32:29Z
（晚 21 与 32 分钟），与「`opened` 首通」不合；本格**未复算其事件类型**（用户止住了那条旧 PR 考古），
故它不能再作为 opened 档的证据——旧判据 `gh run view <id> --json jobs` 只证得到「不是 skipped」，
证不到它是哪一枚事件。**所以「建 PR 时带标签」这条配方不满足「首通跑真库档」那个前提**：要拿 PR 档
真库读数仍只有三条——该分支**再推一次**、`gh workflow run ci.yml --ref <分支>` 手动 dispatch、或合并。第四入口（`push` 到 `main`）的首通也在
同批现量到：main 的 merge commit 那一通四 job 全绿（`30714d0` 与 2026-12-24 的 `0909ceb`
各一通，后者含真库档；读数与 `concurrency` **条件句**那一格（「会取消在跑那通」只在两通时间上有交集时成立）
在 `docs/handoff/2026-12-22-在册未收口项.md` 的 CI 节，2026-12-24 第七次改口）。
