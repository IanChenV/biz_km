# Rules 精简与优化（2026-12-20 开册）

这不是路线图的一轮，是**配置面的一册**：主语是 `.claude/rules/` 与 `~/.claude/rules/` 两棵
规则树，零 `src/` 零 `tests/`。开册理由是一条实测到的成本而不是「文档可以更漂亮」：本会话
上下文里每会话固定注入的 rules 约 50k token，其中**两个数占了大头**（用户级 48 份无
frontmatter 的文件、以及项目侧一份 frontmatter 解析失败的文件），而这两件事都没有闸读，
所以它们不会自己变好。

按用户 2026-12-20 的三条裁定开工：**两层都改**、用户级三族冗余**整族移出注入路径**、
**每格一提交**。

## 0 审计的现量（阶段一，只读）

判据命令与单位口径全部写出——按规矩 24，不带命令的计数读起来像事实但下一位只能重新发明
一套过滤法。字符数一律用 Python `len(文本)`（**不是 `wc -c`**：`wc -c` 数的是字节，中文
UTF-8 三字一码位，本册曾把字节当字符报过一次，`harmonyos.md` 13,656 字节实为 5,684 字符）。

| 对象 | 份数 | 字符 | 行 | 估 token | 无条件注入 |
|---|---|---|---|---|---|
| `~/.claude/rules/**` | 113 | 188,307 | 7,286 | 59.2k | 48 份 / 72,338 字符 / 26.8k |
| `.claude/rules/*.md` | 15 | 359,246 | 6,233 | 190.0k | 1 份 / 26,276 字符 / 13.9k |
| `CLAUDE.md` | 1 | 17,241 | — | 9.6k | 1（它本就全局） |

估算口径（**不是真分词器，只是量级**）：CJK 码位记 1 token、其余字符记 0.28。判据是内联
脚本，两条树各跑一次。固定注入合计 ≈ 50.3k token/会话。

另两条结构性现量：

- **逐字重复按「是否落在无条件注入文件里」分栏**才有效。用户级全树 474 组，但**落在每会话
  真注入那批里的是 347 组**；项目侧全树 5 组、无条件注入那批 **0 组**。判据：归一化（去
  空白/反引号/星号/方括号）后取长度 ≥18 码位的句子做 md5，跨文件同值即一组。
  347 组的 **324 组（93%）来自一对文件族**：`common/*` ↔ `ecc/common/*`（判据
  `diff -rq ~/.claude/rules/common ~/.claude/rules/ecc/common` → **输出为空 = 逐字相同**）。
- **paths 覆盖盲区**：`git ls-files` 里 src/tests/migrations/frontend/docs+构建文件共 515 个，
  命中 0 份 rules 的有 **132 个（25%）**。零命中的恰是被正文反复点名的当事文件
  （`core/credentials.py`、`services/roster/users.py`、`services/auth/session.py`、
  `services/qanswer/reads.py`、`tests/test_env_example.py`、`tests/test_compose_env.py`）。
  反向一例：`environment.md` 只罩住 2 个文件，而 `web.md` 靠 `frontend/**` 命中 22,989 个
  **未追踪**文件（含 gitignored 的 node_modules 与 dist）。25 条 paths 复扫**死路径 0 条**。

## 1 两条裁定（用户未点名，我按审计给的推荐取了默认）

- 用户级 `ecc/zh/` 十一份（与 `common/` 是**中文对译**）与顶层八份（与 `common/` 各差
  **47–128 行**，是并行的手写变体，**不是副本**）→ **不删不 archive，只转窄 paths 保留**。
  动它需要知道用户在其他哪些工程用哪一版，我没有这个信息。
  **本册更正一处**：审计初稿曾判「顶层八份是纯冗余可整族 archive」，被逐份 `diff` 否证
  （判据 `for f in coding-style testing git-workflow agents patterns performance hooks security;
  do diff -q ~/.claude/rules/$f.md ~/.claude/rules/common/$f.md; done` 八份全不同）。
- `http-entry.md` 1,527 行的处置 → **切出 `auth-roster.md`**，顺带解掉上面那三处身份名册盲区。
  备选（只外迁读数不新建文件）登记在册，若后续发现新文件的注入面反而更难推理可回退。

## 2 逐格交付

### 格 1（备份）

两棵树各一份快照，落点**必须在自动加载树之外**（skill Phase 4 那条要求的实质：备份若留在
`rules/**` 里会被自己加载回去，等于把成本翻倍而不是降低）。

- `docs/archive/rules-project-2026-12-20.tar.gz`（进本仓，与既有 `CLAUDE.md.<日期>.md` 同一惯例）
- `~/.claude/rules-backup-user-2026-12-20.tar.gz`（用户级不进项目仓）
- `/tmp/rules-backup-2026-12-20/{project,user}/`（松散副本，供逐文件比对）

已实测：备份与原树**逐字符对拍一致**（项目 15 份 / 359,246；用户级 113 份 / 188,307）。
未验：tar 解包后未重算（只验了松散副本）。

### 格 2（`evaluation.md` 的 frontmatter）

`.claude/rules/evaluation.md` 的**首字节是换行**，`---` 从第二行才开始；其余 14 份都以
`---\n` 开头（判据 `python3 -c` 读每份前 4 字节，或 `head -c 4 <文件> | od -c`）。后果是它的
`paths:` 从未被识别，26,275 字符（删掉那个空行后）每会话无条件注入。

改动是删一行（`git diff --stat` → `1 file changed, 1 deletion(-)`），正文一字未动。改后复扫
15 份首 4 字节全部为 `---\n`。

**成因是分推断，未证**。支撑是排除法：会话开始时工作树里同时有 `services/agent/**` 与
`llm/tool_attempt.py` 的改动，若「按被改动文件匹配 paths」成立则 `agent.md`、`http-entry.md`
也该注入，实际没有——注入的唯一一份恰是首行有空行的那一份。**销账条件：下一个新会话里
不再出现该文件的 `Contents of` 抬头**。本会话内无法自证（上下文已经带着它了）。

### 格 3（用户级逐字相同族移出 + 相对引用改写）

挪出 `~/.claude/rules/` 到 `~/.claude/rules-archive/2026-12-20/`（siblings 不被扫描）：

| 挪出 | 份数 | 判据 | 损失 |
|---|---|---|---|
| `ecc/common/` | 10 | `diff -rq` 与 `common/` 全等 | 零 |
| `ecc/typescript/` | 5 | `diff -rq` 与顶层 `typescript/` 全等 | 零 |
| `ecc/README.md`、`ecc/zh/README.md` | 2 | 规则包安装说明，不是约束 | 零（留档） |

**留哪一侧不是任意决定的**：`ecc/<语言>/*.md` 里的 `../common/` 从自身目录解析到
`ecc/common/`（69 处），而顶层 `typescript/*.md` 的解析到顶层 `common/`（8 处）。挪走
`ecc/common/` 会打断 67 条引用，所以同批把这些引用机械改写为 `../../common/`（判据
`grep -rno '\.\./\.\./common/' ~/.claude/rules/ecc | wc -l` → 62）。改写后全树 markdown
相对链接逐条按所在目录解析：**73 条，指空 0 条**。

`~/.claude` **不是 git 仓库**（`git rev-parse --show-toplevel` → 致命错误：不是 git 仓库），
所以用户级的改动没有提交可用——本节就是它的留痕，随项目侧改动一起提交进本仓。

读数（同一脚本改前/改后各跑一遍）：无条件注入 **48 份 / 72,338 字符 / 26.8k → 36 份 /
49,467 字符 / 19.9k token**，单格 −6.9k token/会话。

### 格 4（`harmonyos.md` 与 `ecc/web/` 转按路径加载）

本格**正文一字未动**，只给八份文件补 frontmatter，把它们从「每会话注入」改成「改到对口文件才注入」。

- `~/.claude/rules/harmonyos.md`（5,684 字符，本册最大的单份冗余）→ `**/*.ets`、
  `**/module.json5`、`**/oh-package.json5`、`**/build-profile.json5`。
- `~/.claude/rules/ecc/web/` 七份（共 13,685 字符）→ `**/*.tsx`、`**/*.jsx`、
  `**/tailwind.config.*`、`**/postcss.config.*`。

**为什么是这四个 glob 而不是 `**/*.vue`**：`ecc/web/` 的内容预设 React + Tailwind + shadcn
（`Button.tsx`、`pnpm prettier`、`--color-surface: oklch(…)`），而本工程的前端是 Vue 3 +
Ant Design Vue 4，且**项目侧已有 `.claude/rules/web.md` 罩住 `frontend/**`**。把 `**/*.vue`
写进来会让两套口径不一致的前端规则在同一批文件上同时注入——那是新增冲突，不是精简。
代价说清：在真正的 React/Tailwind 工程里这七份照常回来（`**/*.tsx` 命中）。

已实测：
- 八份改后首 4 字节均为 `---\n`；注入集 **36 份 / 19.9k → 28 份 / 30,098 字符 / 12.2k token**，
  单格 −7.7k，两格累计 −14.6k（−54%）。
- 两组新 glob 在本仓**追踪 + 未追踪且非 gitignored** 的文件上命中 **0 个**（判据：`git ls-files`
  与 `git ls-files --others --exclude-standard` 合并后逐 glob `fnmatch`），所以它们对本会话确实归零。
- **用户级 `paths:` 与项目级同机制**，这一格顺带把它证到了：`ecc/python/*.md` 带
  `paths: **/*.py`，而本仓满是 `.py`，它**仍不在注入清单里**（对比同为无 frontmatter 的
  `ecc/web/` 在）。推论是加载器只在会话真碰到匹配文件时才注入路径件，不是开局按仓库内容预扫——
  这也是格 2 那句「销账条件看下一个新会话」成立的机制前提。**属推断，未读加载器源码。**

在册（本格不做，留给格 10）：剩余 28 份里 `common/` 十份 16,104 字符是语言无关内核（保留无条件），
另两族是它的**对译与手写变体**——`ecc/zh/` 十份 6,809 字符（对译）与顶层八份 7,185 字符（各差
47–128 行的变体）。三份同题并存 = 每会话同一套规矩读三遍；挑哪一族做唯一活体是**语言与版本偏好**，
归用户裁决，本格不擅自动手。

### 格 5（四处「文件内部自相矛盾」的定点修正）

审计列了四条「现量可证的矛盾」，跑下来是**三条成立、一条要改写我的判定**：

- **成立①**`model-access.md` 同文件两个口径打架：2026-12-11 那条说批量上限**已量出**
  （20 可用 / 21 被拒，默认 10 是「已知上界的一半」），下面另一段仍说「默认 10 是保守占位，
  **不被任何观测支持**」并附「这把 key 打不到向量路由」。后者写于换 key 之前，是被前者否证的旧话。
  处置：把旧段改写成**留痕式**（明说它已被否证、它当时为何成立、两者差别属规矩 10 那一族），
  保留它仍对的那一半——`le=256` 至今不是上游给的数，是「一批失败只重一批」的容量口径。
- **成立②**同文件把 `qwen3.7-plus` 写成「生产默认档」（2026-12-15 那一节），而 `core/config.py`
  的 `llm_model` 默认值 2026-12-13 就换成了 `qwen3.8-flash`（同文件另有那节改动的记录）。判据
  `grep -n 'llm_model: str' src/kb/core/config.py`。处置：钉模型的**真理由**换写成
  「`CHAIN.llm_model` 来自跑用例那台机器的 `.env`，继承它就是把真栈用例交给一份不入库的配置」，
  并登记**同一句错话仍留在 `tests/test_documents_flow_server.py` 的 `_MODEL` 注释里**（本册射程外）。
- **成立③**同文件的「不主张清单」把 `qwen3.8-flash` 的 tools 支持度列为完全未测，而 2026-12-19
  的 agent 真栈六发已在真网关上落下真工具账。判据（读该模块的断言与台账那节）：
  `grep -n '工具账' tests/test_agent_flow_server.py`。**同时补一句反向限定**：那六发对工具账
  不做断言只报读数，且从未挂起过一次工具调用，所以它**不能**被读成「工具级超时已验」——
  那一档仍零覆盖（`CLAUDE.md`「仍在后面」第一条）。
- **不成立④（我判错的一条）**：审计曾把 `ingest.md`「五个模块」与磁盘上六个 `.py` 列为矛盾。
  现量 `src/kb/services/ingest/` 是 `states/keys/intake/activation/progress` **五个职责模块**
  加 `errors.py`（本包错误声明处），而 `__init__.py` 的 docstring **自己就写明了这个区分**，
  所以 rules 那句不是错话。真正的债在那句 docstring 的另一处措辞——它说「今天这五个模块就是
  本包的全部」，与同段点名 `errors.py` 矛盾（属 `src/`，本册不改业务代码，登记在册）。
  rules 侧只做了一处消歧：把「五个模块」写成「五个**职责**模块」并括注 `ls` 会数出六个，
  免得下一位把口径差异读成规则失效。

`vectorstore.md` 那条「Bounded 下连读 21 次」也在本格改掉（它是第五处，审计时归在「矛盾」族）。
`rules/evaluation.md` 已用 2026-12-11 的真服务端复跑否证过次数（每发约 1.3ms，跨窗口 37-168 次，
次数只取决于 RPC 节奏），而 `vectorstore.md` 一直没同步。处置：次数换成「若干次」+ **指名
canonical 在 `evaluation.md` 哪一节**，站得住的两件事（约 0.2s 窗口、至少一次陈旧读）保留。
复扫判据 `grep -rn '21 次' .claude/rules/` → 三处，其中两处是「说它已被否证」的那两句。

已实测：四条改动全部是**替换措辞**，未删任何约束（`le=256` 的容量口径、403 归 `probe_chat_model`
管、工具账不断言只读数、约 0.2s 窗口，四句原样在位）。
未验：没有跑 `make test`——本格只动 `.claude/rules/*.md`，零 `src/` 零 `tests/`，测试对此无读数。

### 格 6（paths 漏项补全 + 一处过宽收窄）

改的是 15 份的 frontmatter，**正文一字未动**。判据范围是 `git ls-files` 里 `src/ tests/ migrations/`
三棵树共 **454 个文件**（§0 那句「132 / 515」含 `frontend/` 与 `docs/`，两处的分母不同，别横比）。

- paths 条目 **72 → 146**；代码树零命中 **132 → 9**。
- 剩余 9 格是刻意的，不是漏的：六枚 `__init__.py`（包声明没有主题）加 `tests/{conftest,factories,stubs,documents_flow_support}.py`
  里除最后一枚外的三份跨切夹具——`conftest.py` 与 `factories.py` 被全部主题的测试共用，
  把它们罩进任何一份 rules 都会让「改夹具」注入一份不相干口径。
  （`documents_flow_support.py` 已在补全第二轮归给 `evaluation.md`，因为门控对照表就点名它。）
- 归属不是按目录猜的，是**按「哪份正文已经点名了它」**：判据
  `grep -l <名字> .claude/rules/*.md`。据此落地的几例——`generation.md` 收了正文写过的
  `src/kb/services/documents/**`、`api/{chat,stream}.py`、`domain/model_profile.py`；
  `indexing.md` 收了正文两处点名的 `workers/hop_embed.py` 与 `acl/index_state.py`；
  `http-entry.md` 收了身份名册一族（`core/credentials.py`、`services/{auth,roster,knowledge_bases}/**`
  及六族测试），因为那些口径今天就写在这份文件里。
- **一处收窄**：`web.md` 的 `frontend/**` → `frontend/src/**` 加五枚点名配置。现量效果：该 glob
  集合在被 gitignore 的未追踪文件（`node_modules`、`dist`）上命中 **22,920 → 0**。
  代价登记：改 `frontend/package-lock.json` 不再注入 `web.md`，而锁文件变更常连着依赖口径——
  若后续证明该格需要留痕，补一枚 `frontend/package-lock.json` 即可，不必退回整目录。
- **两处审计判定被现量否证，本格不做**：① 曾列「`vectorstore.md` 的 `tests/*_server.py` 过宽」——
  现量它只命中 7 个追踪文件，而那份正文仅 4,831 字符，收窄省不下任何注入；② 曾列
  「`chunking.md` 漏 `parsing/serialize.py`」——它已被 `parsing.md` 的 `src/kb/services/parsing/**`
  罩住，是假空隙。**两处都记「不收窄/不补」而不改文件**。

**本格把按次注入成本抬高了，这是设计而不是副作用**，所以读数要写清：同一 454 文件集上，
改一个代码文件平均注入 **24,236 → 36,152 字符**（估算 +7.2k token/次），中位 21,984 → 26,780，
最坏 120,948 → 121,603（同一格，`src/kb/processes/worker.py` = `http-entry.md` + `workers.md`）。
抬价的根因只有一枚：`http-entry.md` 现在被 **93 个**代码文件命中而它有 **89,891 字符**（≈35k token）。
于是原本「可选的瘦身」变成承重项——**格 7（带日期读数外迁）与格 11（拆 `auth-roster.md`）
从优化升级为必要**，且顺序改为先拆再瘦（先拆可避免同一段文字搬两次）。
各份的射程现量：http-entry 93 / agent 55 / generation 43 / workers 41 / model-access 41 /
evaluation 40 / migrations 29 / vectorstore 29 / parsing 24 / acl 21 / indexing 17 /
chunking 14 / ingest 14 / web 9 / environment 3。
复扫：146 条 paths 逐条 `git ls-files` 对拍，**死路径 0 条**。

### 格 7（`http-entry.md` 整节切出 `auth-roster.md`）

原编号格 11，按格 6 末段那句「先拆再瘦」提到外迁之前执行。**切的是两节**：「自建登录与服务端会话」
＋「名册写端一族」，合 303 行 / 17,759 字符。判据就是格 6 那一发现量：`http-entry.md` 被 93 个代码
文件命中而它有 89,891 字符，而其中身份那一族（`services/roster/**`、`core/credentials.py`、六族测试）
与信封/进程入口的命中面几乎不重叠——**同一份文字同时为「改一个 HTTP 信封」和「改一条名册校验」收款**。

- 新文件 `.claude/rules/auth-roster.md`：18,551 字符 / 329 行 / 14 条 paths / 射程 30（`src/tests/migrations`
  三棵树口径）。正文**逐字**搬运：与备份对拍，303 行里只差 **3 行**，且那三行全是文件指代
  （「本文件那句」→`rules/http-entry.md`、「同文件…那一节」→ 点名、「而它下面」→ 补上文件名）——
  搬运不改判据，判据 `python3` 逐行 difflib 对拍（`/tmp/he-orig` 解出的备份 vs 现版），差异行已逐条列在本册。
- `http-entry.md`：89,891 → **72,148 字符**，1,543 → 1,237 行，paths 摘掉已交出去的 10 条（余 15 条），
  射程 93 → **67**。删除处留一段六行位置说明（分界句仍是原来那句：本文件管「怎么进来、错了怎么回」，
  auth-roster 管「这个人是谁」，acl 管「他能看什么」），不让读者以为那两节被删了。
- 指代同步改了五处：`http-entry.md` 内两处「见下面」；`acl.md` 两处（「名册写端一族」「自建登录与服务端
  会话」）；`CLAUDE.md` 规矩 2 那句 canonical 指针 + 口令复杂度那条判据；并在 `CLAUDE.md` 索引表**新增一行**
  （`services/{auth,roster}/`、`core/credentials.py`、`api/{auth,roster}.py` → `rules/auth-roster.md`）。
  全仓复扫 `grep -rn '自建登录\|名册写端一族'` 确认没有留下指向 `http-entry.md` 的活指针。
- **按次注入成本重算**（同一 454 文件集、同一脚本）：平均 **36,152 → 29,611 字符**（≈ −4.4k token/次），
  中位 26,780 → 24,391，最坏 121,603 → **103,860**（仍是 `src/kb/processes/worker.py`）。
  单格最狠的读数：改 `src/kb/services/roster/users.py` 或 `tests/test_roster_flow.py` 注入
  **89,891 → 18,551 字符**（−71,340）；改 `src/kb/api/auth.py` 反向多付 808 字符（90,699），因为两份
  现在都命中它——**这是刻意的双层，不是漏摘**。
- 全库现状：**16 份 / 363,984 字符 / paths 条目 150 条 / 死路径 0**。条目数从 146 起算（格 6 收尾）
  加 14 减 10；判据是 `python3` 逐份 `yaml.safe_load` 取 `paths` 求和。**别用
  `grep -c '  - "'` 数它**——那会把正文里同缩进的破折号条目算进来，现量同一条管道给 158，
  差的八条全在 `---` 之后的散文里（本册「计数句必须带判据」那条又多一发实证）。
  死路径判据把 `git ls-files` **全量**当分母：`Makefile`、`.env.example`、`uv.lock`、
  `.python-version` 都是真文件，只按代码后缀筛会误报四条死路径。

## 3 未验与在册

- **`auth-roster.md` 是否真按 `paths` 加载，本会话不可自证**：新文件的注入行为只能由**下一个新会话**
  读到 `.claude/rules/*.md` 时是否带上它来确认（同格 2 那句销账条件）。已证的只有形状：首字节 `---\n`、
  `yaml.safe_load` 解出 14 条、每条对 `git ls-files` 全量都有命中。若加载器其实只看目录而忽略 `paths`，
  这一格（以及前面所有收窄）省的都不是注入量而是行数——**在册未验，不当已交付**。
- 切出**没有**解掉格 6 末登记的那条根因的另一半：`http-entry.md` 的 paths 仍含 `docs/api.md`，
  而规矩 20 要求每个端点改动都同步它 ⇒ 改一份 130,264 字符的文档仍注入 `http-entry.md` 1,237 行。
  这一格把它从 1,543 行降到 1,237 行，**没有把它从文档通路上摘掉**（摘不摘属独立裁决，理由见那条）。

- 两处**代码注释里带着已被否证的口径**，本册射程外（不动业务代码与用例），在此点名待后续一格：
  `tests/test_documents_flow_server.py` 的 `_MODEL` 注释仍写「生产默认值在当前凭据恒回 403」
  （`config.py` 的默认值 2026-12-13 起是 `qwen3.8-flash`），`src/kb/services/ingest/__init__.py`
  的 docstring 说「今天这五个模块就是本包的全部」而同段点名了 `errors.py`。
- 上面那句「siblings 目录不被扫描」是**从本会话的注入清单反推的**（加载过的文件全部住在
  `rules/` 之下），没有读过加载器源码。若它是扫 `~/.claude/**/*.md`，`rules-archive/` 就会被
  加载，那这一格只是把重复换了个目录。**销账条件同格 2：看下一个新会话的注入清单**。
- 用户级 `~/.claude/rules/hooks.md` 声称「当前已配置的钩子（位于 `~/.claude/settings.json`
  中）」并列出八枚，现量 `grep -c '"hooks"' ~/.claude/settings.json` → **0**。它把不存在的
  机器闸写成在场事实，是本册抓到**最危险**的一条（读者会据此认为「有东西会替我拦住」）。
  处置需用户裁决：真建钩子，还是把那句改成「处方（未启用）」。本册默认**不擅自加钩子**。
- `git-workflow.md` 四份副本里的「归属已通过 `~/.claude/settings.json` 全局禁用」：结论为真
  （`git log --pretty=%b | grep -ci co-authored-by` 在本仓全史 → 0），**但它指名的机制不在
  那个文件里**（`settings.json` 无对应键）。真成因未定位 ⇒ 按规矩 10 写未验，不改写成另一套
  没量过的归因。
- `CLAUDE.md` 两张表已失效但属另一层（不在用户点名的两棵树内）：「模块化规则」表列九行
  顶层文件名，而实际每会话注入的是 30+ 份 `common/`/`ecc/` 文件；「可用智能体」表列十枚而
  `ls ~/.claude/agents/*.md | wc -l` → **49**，且 `harmonyos-app-reviewer` 不存在
  （实为 `harmonyos-app-resolver.md`）。登记不修。
- 项目侧 `docs/api.md`（130,264 字符）与 `README.md`（41,484 字符）不在本册射程内，但
  `http-entry.md` 的 paths 含 `docs/api.md`，而规矩 20 要求每个端点都改它——**改一份文档
  注入 1,527 行**这件事是格 4 的立项理由，不是本格已解。
