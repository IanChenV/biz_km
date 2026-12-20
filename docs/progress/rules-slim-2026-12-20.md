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

## 3 未验与在册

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
