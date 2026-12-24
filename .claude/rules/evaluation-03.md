---
paths:
  - "tests/mcp_demo_child.py"
  - "tests/test_mcp_stdio.py"
  - "tests/test_server_gate.py"
  - ".github/workflows/**"
  - "scripts/**"
  - "tests/test_shell_quote_shapes.py"
---
# evaluation · 第 03 片（自动分片，内容逐字搬自 `evaluation.md`）

> 母文件 `evaluation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **CI 的射程与上面这张门控表是两把尺子，别互相顶替**（2026-12-21 P8 第三轮 格 8 落
  `.github/workflows/ci.yml`）：CI 跑的是 `lint` / `type` / `test` / **`frontend-build`** 四道，
  **不是 README「测试与门禁」那节的五道**——`make fmt` 是就地改写文件的（其只读形态本机现量
  `uv run ruff format --check src tests` → 退 1、17 份文件会被重排，钉版 ruff 0.17.6 而
  `pyproject.toml` 只写 `>=0.8`，故「17 份里有几份是版本漂移新判的」今天没量），
  `make test-cov` 的覆盖率从来没有判据。**所以「CI 绿」这四个字在这仓里不等于「五道绿」**。
  这张表那一族在 CI 上只有一格：`*_mysql.py` 走**定时 + 手动**（`if:` 把它挡在 PR 之外），
  且跑在 `alembic upgrade head` 之后的**空库**上，而本机那三通跑在**有历史状态**的 scratch 库上
  ——**前置不同则读数不可互顶**（规矩 24 同族），首通若红按「红即读数」记台账，**不改断言换绿**。
  `*_server.py` 那一族在 CI 上**刻意不跑**：它的前置是四样齐，CI 里没有，造假前置会让闸红得没信息量。
  **`.github/**` 此前不命中任何一份 rules**（与 `services/ops/**` 同一条形状），所以这条口径
  过去只活在 workflow 文件的注释里；本条 `paths:` 已把它纳入。
  **同族一条取数纪律（2026-12-24 格 36 §10 现量）**：凡拿「某 ref 上**最新那一通**」当读数，
  必须把 **run id 与 head sha 成对**写下——只写「main 那通绿」是**一句几小时后就无法复核的话**。
  本格当天就撞上一次：同一位置上午复核仍成立（当时 main 头部是 `30714d0` 那通），
  几小时后 PR #6 合并成 `0909ceb` 并自动触发新通，那句话的对象**自己换掉了**；
  判据 `gh run list --branch main --limit 3 --json databaseId,headSha,conclusion,createdAt`。
  **连带一条边界**：PR 一合并那条分支就封口（`on.push` 只列 main、`pull_request` 需开放 PR），
  之后再往该分支推的提交**结构上零 run**——「已推」不等于「已上 runner」，别把前者当后者。
  **同族又一条，是它最容易被读反的形状（2026-12-24 格 37 §6 现量）**：**同一个 sha 在不同 ref 上
  可以有两个结论，所以「那通绿了吗」必须连 ref 一起问**。PR #7 的 head 树合并成 main 的
  `d00e74f` 之后，同一颗树在 PR ref 上 `integration` 是 **skipped**、在 main 上是 **success**
  （判据 `gh run view 51499009108 --json jobs --jq '.jobs[] | "\(.name)\t\(.status)\t\(.conclusion)"'`
  → 四枚全 success，含真库档）。这不是 runner 不稳，是 `if:` 那四枚入口按设计各取各的。
  **连带一条会诱人做坏事的边界（口径要收窄到「触发那一刻的标签集」）**：给**已开的 PR** 补打
  `run-integration-mysql` 标签**不产生新 run**——但标签在场之后该分支**下一次 push** 触发的
  PR run 会带上它并跑那一档（`if:` 读的是 `github.event.pull_request.labels.*.name`，
  在事件触发那一刻求值；现量：PR #6 的 `51486452507` / `51488133110` 两通 `integration` 均
  success，而标签晚到的 PR #7 那通 `51497158557` 是 skipped，差别只在触发时标签在不在场）——`on.pull_request` 没有 `types`，而那是 `ci.yml` 里**明写的裁决**
  （加 `types: [labeled]` 会让 backend / frontend / gate-teeth 全重跑，为一档而重跑三道不值）。
  所以要真跑那一档只有三条路：等 main 推送、`gh workflow run ci.yml --ref <分支>` 手动 dispatch、
  或合并。**别为了「让 CI 跑一下」去改那个 `types`**——那笔账在 workflow 注释里已经结过。
  **同族第四格（2026-12-24 格 48 §9 现量，载体是 PR #20）**：**把 draft PR 转成 ready 也不触发**。
  上面那三条路的语境是「已经有一次 PR 触发、但它跳过了某一档」，而 `ready_for_review` **不在**默认
  `types` 集合（`opened` / `synchronize` / `reopened`）里，所以转 ready 交出的是**结构性零 run
  而不是延迟**——补跑仍只有那三条路，第二条是唯一不等合并的那条。**别改用 `types` 绕开**：
  加 `ready_for_review` 等于每次有人点 Ready 就烧一整通四门（含真库档那枚容器），是一笔独立裁决。
  **而 dispatch 那一通交出的 check-run 不挂 PR**（同族另一格，载体不同）：同一枚 sha 上
  `gh pr checks <n>` **退 1** 并回「no checks reported on the branch」，而
  `commits/<sha>/check-runs` 交出四枚 `completed` 且各自带回 run 链接——这是「同一句查询在两根
  管子上两个答案」那族的**第四枚载体**（前三枚：rowcount、跨管子的串比较、对象存储的「无异常」）。
  后果不是难看而是**误诊方向**：拿 `gh pr checks` 当「CI 响没响」的判据，在 dispatch 档恒读成
  「没响」，于是把一通已交出红灯的运行读成基建没动，下一步就去改代码或再 dispatch 一通。
  要窄读只有按 sha 取 check-runs，或按 run 列 jobs——**别按 run 的总色取**（那一通是 failure，
  而红只在真库档一枚 job 上，另外三门绿）。
  **同族第五格（2026-12-24 格 48 §11 现量，载体仍是 PR #20）**：**PR 处于 `CONFLICTING` / `DIRTY` 时
  push 结构性零 run**——不是排队慢，是根本不建 run。两档对照：DIRTY 那一推（`6004a16`）在推送后
  约 35 分钟仍交回 `check-runs total_count = 0`，而把 main 并进来解冲突后那一推（`26aa8da`）
  立刻有 `pull_request` run。所以「CI 没响」在**四枚结构性成因**上任一成立时都同形：
  往已合并 PR 的分支再推、补打标签、draft 转 ready、**PR 处于 DIRTY**。
  **恢复路径只有「合并 main 再推」这一条**——rebase 要 force-push，那是在册禁的（等于用重写已发布
  历史换一次触发）。**枚冲突件别先 `merge`**：`git merge-tree --write-tree --name-only HEAD origin/main`
  不动工作树就能列出来，而半途的未完成合并会让别的命令读不到树。
  **还有一条同批自抓**：格 34 §8 那条「`--commit` 空而 `--branch` 有」是**特定载体**的不对称，
  不是「`--commit` 不可信」的恒规则；把它当恒规则套过来，会让人在正确的管子上主动放弃取数。
  **引在册结论要引那一条，不要引自己对它的概括。**
  **同族第三格（2026-12-24 格 37 §8 现量，PR #8 的 run `51503575423`）**：**镜像预检判的是 curl
  退码而不是 HTTP 状态码，于是 403 被打印出来却不被「说出」**。那一步带着 `continue-on-error: true`，
  而其 `curl -sS -w '%{http_code}'` 在拿到 403 响应时**退 0**（本机现量：起一枚只回 403 的
  `http.server`，逐字照抄那几步 curl 形状 → 退码 0、输出 `http=403`），所以
  `|| echo "::warning::…"` 那一支只在连不上 / DNS 失败 / 超时时触发，**状态码坏值走不到它**。
  后果：真因（`mirrors.aliyun.com` 对 runner 出网 IP 的时刻性 403）比 `make sync` 死亡只早 0.41 秒
  打在日志上，而唯一成为「说法」的是下一发的原因链，它写的是「`hatchling` was not found in the
  package registry」——「索引没答复」与「索引答复了 403」被并成一句（uv 只在尾注 `hint:` 把状态码
  补回来）。**且紧随其后的「读数：实际落地的包来自哪台源」在那一通是 skipped**，于是「走了别的源」
  与「直接死」在日志上分不开，能分开的只剩那一行 `hint:`。
  处置方向不是改措辞而是**换判据载体**：预检的成败条件应从退码换成 `http_code ∈ {200, 206}`。
  同族另有一枚读数要读对：`Resolved 145 packages` 是**进展读数不是成功读数**——它来自入库的
  `uv.lock`（毫秒级、不联网），真正联网那一跳在建本项目取 `build-system.requires` 时才发生，
  所以「已解析 145 包」与「索引 403」在同一通里同时为真，不许拿前者顶掉后者（规矩 10）。
- **写 CI 侧的任何「正对照 / 注入漂移」都得照抄 teeth 档那四条纪律**（每条都是本机预音量出来的，
  不是通用洁癖）：① **锚点必须恰好命中一次**——按小节名写的散文指针与真标题同形，
  命中多次时 `replace` 会改到不该改的那格（现量：`docs/api.md` 里那枚标题串命中 3 次），
  所以锚点要带换行界定，而判定「注入失败」必须**算红**而不是短路跳过；
  ② `cmd && { check || failed=1; }` 是**假绿形状**——注入没成功时那一处既没跑也不计数，
  「牙齿没咬到」与「咬住了」在退出码上同形，写成 if/else；
  ③ 断的是「退出码**恰为 1** 且 `FAILED` 行点名那枚用例」，**不是「非零」**——收集错误也非零，
  而那条路径上压根没跑到断言（与 `tests/test_server_gate.py` 把 1 与 2 钉成事实同族）；
  ④ 每处跑完 `git checkout --`，末段用 `git diff --quiet` 把「还原干净」**证**出来，
  且**通前通后各打一次 `git status --short`**：上一通崩在中间会让下一通的「通过」
  建立在一个完全不相干的原因上（本格现量过一次，那通报的「锚点命中 0 次」是上一通的脏树）。
  **但 ④ 有一条使用前提，2026-12-22 P8 第三轮格 14 现量到代价才知道**：`git checkout --` 只对
  **工作区与 HEAD 一致的文件**无损。RED 提交与实现提交之间，被变异的那个 `src/` 文件**本身就带着
  未提交的实现**——第一通跑完 checkout 把它整份冲回上一次提交，恢复只能靠把会话转录里的编辑按序
  重放（锚点 30/30 命中）加四道门禁复验，而那只证到**行为等价**、证不到逐字相同。
  所以还原手段必须与「工作树是脏的」这一事实兼容：**先 `cp` 到临时路径再回拷**，
  且注入失败也要回滚到那份备份（`git status --short` 通前通后各打一次，正是为了看出「还原后仍应剩
  同样几份 M」——只看退出码会漏掉整份实现被抹平这件事）。
  **同族一条 shell 侧事实**：bash 3.2 在 **UTF-8 locale** 下把 `$var` 紧跟全角标点并进变量名
  （`LC_ALL=en_US.UTF-8 bash -c 'set -u; code=1; echo "$code，ok"'` → unbound variable，
  而 `C` / `POSIX` 正常——**方向与「非 UTF-8 才会炸」的直觉相反**），配 `set -u` 会直接终止脚本
  并漏跑后面的还原。所以 workflow 里的变量插值一律带花括号。
  **同族第一例落在仓内 shell 件**（2026-12-24 格 38 §6 第 4 条，`scripts/probe_agent_real.sh`）：
  `echo "…（退码 $CODE）…"` 在同一套 bash 3.2 + UTF-8 locale 下报 unbound variable，而终止点落在
  末行 `exit "$CODE"` **之前**——于是脚本交出的是 shell 的 1，不是它自己的退码（那一档本该是 0 或 2）。
  **所以那句「一律带花括号」的射程从今天起是「本仓任何 shell」而不只 workflow**，本片 `paths:`
  已把 `scripts/**` 纳入（此前它只在 `agent-10.md` 声明，而那一片讲的是工具决策环——
  与 格 36 §11 那格错配同形：口径住 A 片而 path 挂 B 片）。扫法按「`$VAR` 紧跟任意非 ASCII」判，
  比列几枚全角标点宽；现量**可执行行归零**，而全仓仍恰好 2 处命中——都在 `ci.yml` 里
  陈述这个坑自己的**注释行**（正对照，不是待修项）。命令与逐格读数在 格 38 §6。
  **这句口径从今天起有常载体闸**（2026-12-24 格 39-d，`tests/test_shell_quote_shapes.py`）：一枚用例
  同时扫两形状——双引号串内的反引号（会被当命令替换执行）与不带花括号的 `$VAR` 紧跟任意非 ASCII
  （会被并进变量名）。**刻意不分两枚**：两族同日各长一次，分钉必然只改一支。
  **判据自带一处「按设计排除」**：注释行不判——本仓 shell 件的注释大量用反引号包文件名，
  而全仓那 2 处已知命中正是 `ci.yml` 里陈述该坑自己的注释；把它们算进去闸会恒红，
  恒红的闸下一轮就被人心里跳过，故该用例配一发「注释不被 flag」的断言让排除这件事本身有牙齿。
- **`*_server.py` 这个后缀是判据，所以夹具程序不得占用它**（2026-12-20 P8 第二轮格 3 撞出来）：
  `test_every_server_module_routes_through_the_shared_gate` 按 `*_server.py` glob **在册欠账**并要求
  每个命中者调 `module_gate`；而 MCP 那条真通路的对手件是**被子进程执行的夹具程序**
  （`tests/mcp_demo_child.py`，跑的是 stdio 子进程，不是外部服务），它压根不该进 pytest 收集。
  初稿起名 `mcp_demo_server.py` 当场把那条闸炸红。**处置是改名，不是放宽 glob 也不是给它加一个豁免名单**
  ——豁免等于给「新写一份真服务端用例却忘了门控」开一个合法的逃生口，而那条闸正是挡这个形状的。
  **同族的一条反向口径**：真通路的测试本体也**不必**进 `*_server.py` 档——判据是「起的是本机子进程」
  而不是「起的是外部服务」，所以 `tests/test_mcp_stdio.py` 跑在默认门禁里（不要 `RUN_INTEGRATION`、
  不要容器、不要凭据），代价是 `make test` 多约 22s。把它门控起来等于让这条通路重新变成没人跑的绿
  （与规矩 24 要挡的静默同形）。**改名要连注释一起扫**：这一格自己漏了 `pyproject.toml` 里那条
  依赖注释仍指旧文件名，判据 `grep -rn "mcp_demo" --include="*.py" --include="*.toml" .`。

**同族第六格（2026-12-24 格 48 §13，取数纪律而非搬移）**：判「这个 PR 现在能不能合 / 会不会跑」时，
`gh pr view --json mergeable,mergeStateStatus` 的 `mergeStateStatus` **有第三档 `UNKNOWN`**，它出现在
刚 push 之后（GitHub 重算中），约十余分钟后同一句才落回 `CLEAN`。所以 `UNKNOWN` 既不构成「DIRTY
所以零 run」也不构成「干净所以会跑」——**它是一个「还没算完」的中间态，引用前必须复跑**。
同批把 `concurrency` 那条边界的**反向**半句也量齐了：`mergeable=MERGEABLE` 时 push 后 25 秒内
`gh run list` 就出现 `in_progress`（与 DIRTY 时的结构性零 run 成对）。
