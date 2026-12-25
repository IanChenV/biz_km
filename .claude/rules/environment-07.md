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
  （与 `docs/demo/` 那批截图同档）。同档今天还有 `make run-image-ready`（把交付镜像接进依赖栈再看
  `/readyz`）与 `make test-image`（容器内跑一遍 `make test`）。**这一族的枚数不在本文件复举**——
  现量走 `make help`，写死就会在下次加 target 时静默变旧（规矩 24）。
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
那一档」的边界读数。处方原文要的那半段里 **`/readyz` 绿那一半已挣到读数**（2026-12-24
`make run-image-ready`：交付镜像接进依赖栈两张网络后回 **200**）——**但本节的口径一字不改**：
绿的那一通前提正是「编排侧已经把依赖接上了」，镜像自己不带它，把 readiness 当存活探针就退回本节
开头那种坏法。**剩下的一半不是没做而是没验**：`/v1/whoami` 那一通回 **401**，那在默认
`IDENTITY_SOURCE=disabled` 下是**正确**行为而不是「带身份头通」的读数。另有两格射程按规矩 10
不许被「`/readyz` 绿」顶掉：`milvus: absent` 与 `ok` 是两个值（集合未建也算可用，故那一通**没走**
`INDEX_OK` 分支），逐格读数在 `docs/progress/p8-round3.md`「格 46」一节。
探针路径与 `api/health.py` 的在册路由由 `test_packaging.py` 对拍，**端点改名即红**；
而该 router 若哪天加 `/v1` 前缀，那两格会一起红，那是**正确的红**。

## 容器内测试档证的是「套件 × 镜像依赖集 × 镜像自带那份 src」

`make test-image` 建的是 `--target testbed`（`FROM builder`，自己补一次**带 dev** 的 `uv sync`），
开跑前把宿主工作树 `tar` 一份**快照**进容器自己的 `/app`，而**不是挂载**、也**不是 COPY 进层**。
四个决定各有理由，且都是**口径**不是口味：

- **为什么不 COPY 测试面**：本仓的测试套件有一半是**文档与结构**闸（读 `docs/`、`.claude/rules/`、
  `.github/`），而这些全在 `.dockerignore` 里——把 `tests/` COPY 进层要么拆掉那道墙（它与
  `.gitignore` 的对拍由静态闸钉着，见下节），要么给镜像装一批只为跑测试而存在的文档，
  而 `testbed` 之外的层是交付物。**判据**：`Dockerfile` 里任何 `COPY` 的首段路径不得命中
  测试面名单，这一格由 `test_the_test_tier_snapshots_the_worktree_instead_of_shipping_it` 钉住。
- **为什么是快照而不是挂载**：挂载版跑过一次就被杀了，两件事都是实测才知道的。
  **(1) 管子**：挂载把 I/O 全压在 virtiofs 上——同 47 发用例，宿主 10.9s / 挂载 84.6s /
  快照 32.1s；全库那一通在挂载版里按 22% / 70 分钟外推是**小时级**，读数拿不到（那一通
  `docker stop` 掉的中断**不是读数**，别把它当「跑过了」）。**(2) 遮住 src**：挂载点就是 `/app`，
  于是镜像 `COPY` 进去的那份 `src` 压根没被读到。快照把 `./src` 放进排除名单，这一档因此**同时**
  证「镜像的依赖集够不够」与「交付那份 src 跑不跑得动」——后者此前只能靠 `smoke-image`
  的运行期复核。目标里那行 `import 到的 kb -> /app/src/kb` 就是为了让这件事当场可见，
  别把它当装饰删掉；旁边那行 `快照条目数` 是同一族（带进去多少东西得在读数里）。
- **黑名单会误伤入库的公开件**：`--exclude=./.env.*` 连 `.env.example`（入库、由
  `make env-example` 生成、且有闸钉它与生成器逐字节相同）一起挡掉。容器档首通**唯一**那发红就是
  那句「`.env.example` 未入库或缺失」——它在容器里是**假话**，而它长得像一条真缺陷。**处置是点名
  补回（`cp /src/.env.example`）而不是收窄名单**：收窄会把未知形状的 `.env.prod` 一类放进来，
  那正是名单要挡的东西。同族另两枚被同一名单挡掉的入库件今天没有（`docs/` 与 `.claude/` 是
  测试要读的，故它们在名单之外）——**这条只在「新增一条 exclude 时顺手量一遍谁被误伤了」时起作用**，
  别把它读成已经扫全过。GNU tar 的 `--exclude` 能不能用 `!` 反向匹配**未实测**，别拿它当逃生口。
- **快照树与宿主树不同形，所以少数闸的前提要显式区分**：排除名单挡掉了 `resume/`、`data/`、
  `.venv` 这些**本机专属目录**，于是那几枚以「盘上此刻有什么」为前提的闸在容器档里读到空。
  判据拆成两件事：文本前提（`.gitignore` 里有没有目录形态条目）在两档都必须成立，宿主状态前提
  由 `KB_TEST_TREE_SNAPSHOT=1` 这枚标记区分——**有标记才 skip 并带话术，没标记就是「正则或前提
  失效」的红**。把空盘一律当通过会让这格在容器档里永远绿（而它本来就是为了抓「新增一条
  `.gitignore` 目录而忘了 `.dockerignore`」）。标记由 `Makefile` 写、由交付面那族闸对拍，
  两侧任何一处单独改名都会红。
- **它仍不进 `make test`**：与 `smoke-image` 同一档（要 docker daemon），是证据不是门禁。
  **但「容器内通过」仍指代 `make test` 那条命令**：两者共用 `PYTEST_ARGS`，否则日后 `test:`
  加了选择器或旗标，容器那一发会静默跑成另一套口径。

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
