# 上下文与 Token 优化（2026-12-22 开册）

**树锚**：分片前基线 `3858b68`（L1 入库后是 `6917587`）；本册 §1–§3 的读数在 L1 **入库前**的工作树上量，
§6 与 §7 的读数在入库后量，两者不混算——规矩 24 的「读数要带它跑在哪棵树上」。
**口径**：本文的「字符」一律是 python `len()` 的码位数，「字节」是 `wc -c`；两者不可互换（CJK 一个码位三字节）。
**字符不等于 Token**：本册没有任何 Token 实际值——本仓没有 count_tokens 通路，真实值只能由 `/context`
或 API 侧取。所有涉及 Token 的地方写「估算」并给出估算系数（中文按 1.3–1.8 token/字），
按规矩 24 这只算趋势量，不算契约读数。

用户裁定的范围（2026-12-22）：**L1 + L2 + L4**，不动用户级 `~/.claude` 那批（L3 去重在范围外）；
MCP 任务 6 的 D 格在途改动**留在工作树**，先做上下文整理。

## §1 病因：体积 + 粒度，不是重复

第一阶段按用户的六项检查逐条落判据。三条与本仓原假设相反，都写在这里而不是含糊过去。

| 检查项 | 判据 | 读数 | 结论 |
|---|---|---|---|
| CLAUDE.md 体积 | `python3 -c "import pathlib;t=pathlib.Path('CLAUDE.md').read_text(encoding='utf-8');print(len(t.encode()),len(t),len(t.splitlines()))"` | 48,990 字节 / 26,265 字符 / 487 行 | 常驻注入的最大单件，估算 ≈ 34k–47k token |
| rules 体积与粒度 | `cat .claude/rules/*.md \| wc -c` 与 `injection_cost.py` | 16 份 / 700,043 字节 / 381,372 字符；单份最大 144,714 字节 | 病因主体：命中即**整份**注入 |
| 重复项目文档 | 见下方三条判据（**同一个仓、同一天，三种过滤法给三个数**，故每条都带命令） | 跨册逐字重复长行 **2 条 / 192 字符 / 0.05%**；册内 **0 条**；合并池（含跨册）**14 处冗余出现** | 重复几乎不存在，**精简掉重复买不到任何东西** |
| 过长的 Skill | `python3 -c "import pathlib;sk=sorted(pathlib.Path('.claude/skills').glob('*/SKILL.md'));print(len(sk),sum(len(p.read_text(encoding='utf-8')) for p in sk),max(len(p.read_text(encoding='utf-8')) for p in sk))"` | 11 份 / 49,426 字符，最大单份 7,665 字符 | 「把大型 Skill 拆成主入口 + 参考文件」**前提不成立**：没有大型 Skill |
| MCP 返回过大 | `grep -o '"mcpServers"[^}]*}' ~/.claude.json`；`ls .mcp.json` | 三处 `"mcpServers": {}`；无 `.mcp.json` | 不成立：本仓零 MCP server 配置，工具返回体积无从谈起 |
| 常驻 vs 按需 | `python3 .claude/tools/context_rules_check.py`（第一节） | 无条件注入件 **0** | 项目级 rules 全部走 `paths:`，常驻只有 CLAUDE.md |

判据（重复那三条各写一条命令——上一段那句「18 处」就是没有命令的计数，本册不再犯同一种债）：

```bash
# 三条共用同一份读基线：`.claude/_backup_context_2026-12-22/rules`（= 分片前的 16 份，与 HEAD 逐字相同）
python3 - <<'PY'
import collections, pathlib
SRC = pathlib.Path(".claude/_backup_context_2026-12-22/rules")
long_lines = lambda f: [l.strip() for l in f.read_text(encoding="utf-8").splitlines() if len(l.strip()) >= 40]
# ① 跨册：同一行长文本出现在 >1 份册里
loc = collections.defaultdict(set)
for f in SRC.glob("*.md"):
    for s in set(long_lines(f)):
        loc[s].add(f.name)
cross = [s for s, fs in loc.items() if len(fs) > 1]
print("跨册", len(cross), "条 /", sum(len(s) for s in cross), "字符")
# ② 册内：同一份册里出现两次以上
print("册内", sum(sum(c.values()) - len(c) for c in
      (collections.Counter(long_lines(f)) for f in SRC.glob("*.md"))), "处")
# ③ 合并池：不分文件，只看文本出现次数（①+② 混在一起，故它必然大于②）
pool = collections.Counter(s for f in SRC.glob("*.md") for s in long_lines(f))
print("合并池", sum(n - 1 for n in pool.values() if n > 1), "处冗余出现")
PY
```

②③ 之差就是「同一句话在两份册里各出现两次」这类形状——按册分组与不分组是两个口径，
**别拿其中一个去否证另一个**（规矩 10 同族：不同过滤法不是不同事实）。

用户级常驻件（范围外，只登记不处置）：`~/.claude/CLAUDE.md` 2,415 字符 + `~/.claude/rules/ecc/zh/`
十份无条件注入合计 7,000 字符，最大一枚 1,739 字符。合计约 9.4k 字符——**比本仓 CLAUDE.md 小一个量级**，
所以 L3 即使做也不是主要杠杆，这与范围裁定的结论一致。

## §2 L1：按 paths 粒度分片

### 做法与四条不变式

`.claude/tools/context_rules_split.py` 把 16 份册按「块」搬进同目录的 `X-NN.md` 片，母文件改成索引桩。
**一字不删、不改写、不概括**——只动「哪一片在什么路径命中时才进上下文」。四条不变式各由一道闸把住：

1. **守恒**：原文件每个块必须在片里逐字出现，且出现次数不超过原文（`corpus.count(b) > raw.count(b)` 即崩）。
   断言在**写盘之前**——首版曾崩在第七份册上而前六份已覆成桩，那半棵树比「没分片」更难复核。
2. **母 paths 一字不动**：桩保留原 `paths:` 全量，所以任何原本会命中该册的改动仍拿得到这张地图。
   闸是 `context_rules_gate.py` 的 [A]。
3. **片不许是死片**：折出的 glob 逐枚问「仓库里有文件命中吗」，全死退回母 paths。闸是 [死 glob] + 写盘前断言。
4. **小节名留在母桩**：桩里每片一行「字节 + 命中路径 → 该片全部小节名」，别处按名指过来的指针仍指得到。

### 四个参数的现量依据

`MIN_SPLIT` 30,000 → **18,000**：30,000 时 `generation.md`（25,671 字节）整册在场，最坏格
`src/kb/api/chat.py` 里它一枚就占 14,679 字符。
`MAX_BYTES` 8,000 → **6,000**（曲线，同一棵树同一量具，不含 CLAUDE.md）：

| MAX_BYTES | 份数 | 平均字符 | 中位 | 最坏 |
|---|---|---|---|---|
| 8,000 | 115 | 11,185 | 8,538 | 75,502 |
| **6,000** | **146** | **10,219** | **8,571** | **59,896** |
| 5,000 | 176 | 11,049 | 9,629 | 56,876 |
| 4,000 | 211 | 12,976 | 11,066 | 59,793 |

**曲线不是单调的**：4,000 比 6,000 平均贵 27%。片越碎，一个 hub 文件（`api/chat.py` 同撞
api / chat / generation / agent / mcp / model-access）能匹配到的片数越多，而每片自带一段
frontmatter + 抬头开销。取 6,000 是「最坏已降四成而平均最低」那一档，不是「越小越好」。

### 分片前后的读数

加权注入量（`injection_cost.py`，482 个代码文件逐个算命中并集，字符）：

| 量 | 分片前 | 分片后 | 变化 |
|---|---|---|---|
| 平均 | 31,484 | 10,605 | −66.3% |
| 中位 | 24,829 | 8,804 | −64.5% |
| 最坏 | 107,636 | 61,004 | −43.3% |
| rules 份数 | 16 | 146（16 母 + 130 片） | — |
| 总字符（只花磁盘不花上下文） | 381,372 | 453,542 | +18.9% |
| paths 条目 | 152 | 975 | — |
| 命中至少一格的代码文件 | 466/482 | 470/482 | +4 |
| 无条件注入件 | 0 | 0 | 持平 |

> **这张表有两枚数在最终树上不成立，见本册「§11 用最终树重跑 §2 的量具」并按那一节引用**：
> 总字符（此处 453,542）与 paths 条目（此处 975）——它们量于一次未入库的中间分片态。
> 加权注入三枚（31,484 / 24,829 / 107,636）与最坏 61,004 在最终树上仍成立，差别只在**范围口径**
> （本表用 482 个代码文件，§11 另给含前端的 555 文件口径）。

五个典型改动（字节，`context_rules_check.py`）：

| 改动 | 前 | 后 | 后命中 |
|---|---|---|---|
| `src/kb/api/ops.py` | 144,714 | 31,308 | http-entry + 3 片 |
| `src/kb/services/acl/guards.py` | 73,890 | 48,700 | acl + 4 片 + auth-roster-01 + web-02 |
| `src/kb/services/mcp/wiring.py` | 46,301 | 15,243 | agent + agent-07 + indexing-01 |
| `src/kb/evaluation/dataset.py` | 66,787 | 20,526 | evaluation + 2 片 |
| `frontend/src/views/ChatPage.vue` | 41,290 | 10,743 | web + web-01 |

估算 token 侧的读法：最坏格 61,004 字符按 1.3–1.8 估 ≈ 79k–110k token，分片前是 107,636 字符
≈ 140k–194k token——**后者已经足够把一棵 200k 窗口的树推到 `Prompt is too long`**，
这与「改一个 api 文件就 compaction 失败」的现象同向。但它是估算，不是实测。

### 现量否证的两句话

- **「18 处逐字重复长行」**（本会话前一阶段的口头读数）**是假的**：按上表判据现量，跨册 2 条、
  册内 0 条，合计 0.05% 的字符。故「先删重复再谈别的」这条路在本仓**没有东西可删**，
  一切以体积与粒度为准。
- **「拆片会让某些片永不注入」**确实发生过一次并被闸抓住：`MAX_BYTES=5000` 那通量出
  `agent-08.md` 只折出 `src/kb/tools/period.py` 与 `src/kb/tools/kb_search.py` 两条 glob，
  而这两条真名住在 `src/kb/services/agent/tools/` 下——散文里的短写被 `normalize()` 补错了前缀。
  修法不是改散文，是加**死片守卫**（不变式 3）：死枚一律丢掉、全死退回母 paths。
  这一枚是本优化唯一真正危险的失败模式（静默丢规则）第一次现量成形，**别读成「已经都防住了」**：
  守卫只防「glob 指向不存在的文件」，防不了「glob 指向存在但不相关的文件」。

## §3 四道对拍闸与它的牙齿

`.claude/tools/context_rules_gate.py`（母 ∪ 片并集，基线取**分片前那一棵**）现跑：
**未过 0 处**（16 册 / 130 片 / 明示指针 136 处，指针来源含 `docs/handoff/`）。

**基线一枚会自己过期的参数**：本件写就时分片还在工作树，`BASE` 取 `HEAD` 就是分片前的树；
L1 一入库（`6917587`），`HEAD` 变成了桩本身，同一件工具改跑 `HEAD` 会报 **[B] 丢失 8 处**
（现量：acl 2 / evaluation 2 / generation 2 / http-entry 7 / indexing 2 / model-access 1 / web 2 / workers 3）。
故用法固定为 `python3 .claude/tools/context_rules_gate.py 3858b68`——**这是规矩 24 那句
「读数要带它跑在哪棵树上」落到工具参数上**，不是可选装饰。

**为什么不复用 `docs/progress/tools/rules-slim/` 那三件**：它们的解析点是「一份 rules = 一个文件」。
现量结果——`heading_check.py` 直接**崩**（`git show 858a9a1:.claude/rules/acl-01.md` 退 128），
`noloss_check.py` 报 `http-entry.md` 丢失 1,039 行、`acl.md` 丢失 592 行，而同一棵树上 gate 报 0。
那三件**保留原逻辑不改**（钉的是格 8 的基线，属那一轮的证据本体），只在各件 docstring 里加一段
限定并指向本件；改的是注解不是判据。

`pointer_check.py` 没打任何补丁，跑现树 **指空 0 处**（139 处明示指针，含 `docs/handoff/`）——靠的是不变式 4。
它一度报 2 处指空（`ingest.md`「受理侧的去重窗口」、`evaluation.md`「本轮已实测的服务端读数」），
根因是 `section_of` 只取块内**首行**，而本仓大量「小节」其实是块内的加粗引导句。
处置是把**被外部按名点到的名字**逐字抄回母桩（分片器里的 `inbound_sections()`），
而不是给旧闸打「并集补丁」蒙过去——后者会让桩在真实阅读场景里依然指空。

### 闸的牙齿（三通变异，现量）

| 变异 | 期望红在哪 | 实测 |
|---|---|---|
| M1 从 `http-entry.md` 桩的 `paths:` 删掉 `docs/api.md` 一枚 | [A] 母 paths 不一致 | 红：[A] + [B]，未过 2 处 |
| M2 从 `acl-02.md` 删掉最长的一行（恰是一枚 `###` 标题） | [B] 行守恒 | 红：**退 1**，[B] + [C] |
| M3 把 `agent-01.md` 里一枚标题改写加后缀 | [C] 标题在场 | 红：[B] + [C]，未过 2 处 |
| 复原（`tar -xf /tmp/rules_split_tree.tar`） | 全绿 | **退 0，未过 0 处** |

M1 只打印红而**没量退码**，M2 才补上退码——两通是同一棵树上的两次不同断言位置，不互相顶替（规矩 10）。
三通跑在 L1 入库**之前**（那时 `BASE=HEAD` 恰好就是分片前的树）；入库后复跑必须显式传 `3858b68`，
变异件本身不必重跑。复原用 `tar -xf /tmp/rules_split_tree.tar`——那是本机件，**不在仓里**，
下一位要自己先 `tar -cf` 一份，或直接 `git checkout 3858b68 -- .claude/rules` 后重跑分片器。

## §4 已实测 / 未验

**已实测（替身级到机械级）**：零死 glob 146/146；gate 四道闸 0 未过（基线 `3858b68`，指针 136 处）；旧三件的假阳性已逐件点名；
守恒断言在写盘前跑过（首跑曾因次数比对崩过一次并据此改判据）；三通变异证明闸会红。

**未验（别把上面读成这些）**：

- **真实加载器的 glob 语义**未逐字对齐：`injection_cost.py` 的 `**` 是手工近似展开，
  与 Claude Code 的加载实现未必同侧。所以 §2 的表是**趋势量**。
- **片是否真被注入**未由下一个新会话自证：要的是「改 `src/kb/api/chat.py` 后开新会话，
  让它只列上下文里的 `Contents of` 抬头」那一档。本轮未跑（可用 `rules/evaluation.md` 记的
  嵌套会话自证法，代价是一次真会话调用）。
- **Token 实际值零读数**：全篇只有字符/字节与系数估算。
- `make test` 全绿与否未在分片后复跑（分片只动 `.claude/`，全库零代码读过 rules 文件——
  判据 `grep -rn "rules/" src/ tests/ --include="*.py" | grep -E "read_text|glob|open\("` → 0 命中，
  故不预期有任何门禁变化，但**没跑就是没跑**）。
- **本件的三件工具不在任何门禁的射程内**：`make lint` 与 `make fmt` 的射程是 `src tests`
  （判据 `grep -n "ruff" Makefile`），`uv run ruff check .claude/tools/` 现量 **54 处风格告警**
  （全是 `%` 格式化那一族，不在门禁里故不退红）。**因此「lint 绿」不为分片器背书**，
  它的质量只由 §3 的三通变异背书。同族形状与「CI 与 Makefile 目标脱钩」那条一致。

## §5 备份的处置

`.claude/_backup_context_2026-12-22/`（19 份 / 803,225 字节，其中 `rules/` 16 份与 HEAD 逐字相同）
**刻意不入库**，已写进 `.gitignore`：它的内容等价于 `git show HEAD:.claude/rules/X.md`，
入库等于把同一批册子存两份，而两份会分叉。它是本机回滚件，不是历史证据。

## §6 L2：把 `CLAUDE.md` 的常驻那一半搬成交接件

`CLAUDE.md` 26,265 → **16,799 字符（−36.0%）**。搬的只有「仍在后面」那 12,725 字符——
它是**未收口项的正文**，属于「有人接那一格时才该打开」的材料；而它每个会话都在场。
25 条跨模块硬规矩（8,890 字符）**一字未动**：本文件自述「唯一真值在这里」，搬它等于造第二份真相。

| 件 | 前 | 后 |
|---|---|---|
| `CLAUDE.md` | 26,265 字符 | 16,799 字符 |
| `docs/handoff/2026-12-22-在册未收口项.md` | 不存在 | 12,230 字符 / 20 枚 |
| `docs/handoff/README.md`（交接件机制本身） | 不存在 | 约 1,300 字符 |
| 常驻合计（CLAUDE.md + 用户级 10 份 + `~/.claude/CLAUDE.md`） | 35,680 字符 | 26,214 字符（−26.5%） |

守恒判据（本册唯一能证明「没删东西」的机械证据，去空白/反引号/星号/连字符后按行比子串）：

```bash
python3 - <<'PY'
import pathlib, subprocess
old = subprocess.run(["git","show","3858b68:CLAUDE.md"],capture_output=True,text=True).stdout
new = pathlib.Path("CLAUDE.md").read_text(encoding="utf-8") + pathlib.Path("docs/handoff/2026-12-22-在册未收口项.md").read_text(encoding="utf-8")
flat = lambda s: "".join(s.split()).replace("`","").replace("-","")
print("丢行", sum(1 for l in old.splitlines() if len(l.strip())>=8 and flat(l) not in flat(new)))
PY
```

现量 **丢行 0**。名字仍逐枚留在 `CLAUDE.md` 的索引行里，所以 inbound 指针（现量四处按名指进
`CLAUDE.md`：「现状」「仍在后面」「界面只到替身级」「新包不在 agent 层 import 禁线的射程内」）
两侧都指得到——交接件里同名 `## ` 一节也在场。

### 这一格自己交出的一次现量否证

第一版搬动脚本用 `seg.index("仍在后面")` 断块，**崩在“仍在后面”这个词在 `CLAUDE.md` 里出现了两次**：
第一次是「所有未收口项统一在下一节「仍在后面」」这句**自指**，第二次才是小节本体。
按第一次断块把「前两册 / 框架裁定 / 八面 / 别在本文件找基线数」整族段落切掉了——
**行数守恒判据现量 38 行丢失**，改锚点（`仍在后面（在册未收口`）后复跑归零。
这条与本仓「复述本身就是一份会分叉的债」同族：**一份文档里提到自己的小节名，
任何按小节名断块的脚本都会先命中那句提及**。判据要锚在**唯一的、带限定语的**形状上，而不是锚在关键词上。

## §7 目标差与登记

- 用户第三阶段给的 `CLAUDE.md` 目标是 ≈12,000 字符，本轮落在 16,799。**差额 4,799 字符全部在
  25 条硬规矩里**，而把它们搬出 `CLAUDE.md` 同时违反用户的「不得删除重要业务规则」与本文件的
  角色自述——**故这是裁决不是没做完**。要真到 12k，得先由用户裁定「硬规矩是否允许搬到
  `.claude/rules/` 下一份无条件 `paths:` 之外的常驻册」，那是架构改动不是措辞改动。
- 分片后 `make test` 未复跑；`make lint` 的射程是 `src tests`，本册三件工具不在其内
  （现量 54 处风格告警，全是 `%` 格式化那一族）。
- 「下一会话自证片确实注入」仍未跑（见 §4 未验第一条）。

## §8 L4：纪律件与钩子（2026-12-22，树锚 `f3e1817`）

### 钩子：病因被我原本的假设否证了一次

计划里这条写的是「`post-edit-typecheck.js` 加**输出截断**与 `frontend/` 限定」——即默认它太吵。
现量正相反：**它在本仓一个字节都不出**。三处病因，逐处带量法：

1. **solution 根上它查不到东西**。Vite 前端的 `frontend/tsconfig.json` 是
   `{"files": [], "references": [app, node]}`，而脚本对最近的 `tsconfig.json` 跑
   `tsc --noEmit`——在只含 references 的根上，这**一个文件都不查**。牙齿测试：新写一枚
   `frontend/src/__hook_probe__.ts`（`const broken: number = "x"`，`tsc -p tsconfig.app.json`
   逐字报出它），喂进钩子 → **stderr 0 字节 / 524ms / 退码 0**。它看起来是绿的，因为它没在看。
2. **plain tsc 认不得 `.vue`**：`tsconfig.app.json` 上 13 行 `TS2307 Cannot find module './X.vue'`
   全是假错（真门是 `vue-tsc`，见 `make frontend-build`）。所以「改成查 leaf 配置」不能裸做，
   否则把 13 行噪声换进门。
3. **真正的体积隐患在 stdout 而不是 stderr**：旧脚本收尾 `process.stdout.write(data)` 把整个
   hook 入参原样回吐，而 `data` 里含本次编辑的 `new_string` / `file_content`——
   即**每次编辑都有一份已在场的正文被再塞一遍**，上限是它自己那枚 1MB 读入闸。

改法（机器级件，先 `cp -n` 备份：`~/.claude/scripts/hooks/post-edit-typecheck.js.2026-12-22.bak`，
原件 sha1 `14adb10132694b0103f4de132a430a0c9a1ddc11`，改后
`adb493665b399150e37081c86fbb0c88fb475137`）：solution 根下降到
**`include` 真覆盖该文件的那一枚引用配置**，无落点即静默（不声称查过）；项目自带 `vue-tsc` 时优先用它；
plain tsc 的 `.vue` TS2307 略过但**报出略过几行**；行数 ≤10、单行 ≤240 字符、总 stderr ≤4096 字节，
**超限写「已截断」而不是少给几行**（规矩 10 同族：静默截断与「没有更多要说」是两句话）；
超时不再落进「无错」分支而是明写「这一格没有检查结果」；stdout 一律不写。仍 warn-only，恒退 0。

改后四档牙齿（同一次会话内跑，全部 `退码=0 / stdout=0`）：

| 喂进去的文件 | stderr | 耗时 | 判读 |
|---|---|---|---|
| `frontend/src/main.ts`（干净） | 0 字节 | 2,022ms | 走 vue-tsc，真查过 |
| `frontend/src/__hook_probe__.ts`（必错） | 140 字节 / 抓出 TS2322 | 1,578ms | 改前这里是 **0 字节** |
| `frontend/__orphan_probe__.ts`（在 include 外） | 0 字节 | 30ms | 无落点 → 不查也不谎称查过 |
| `CLAUDE_TYPECHECK_TIMEOUT_MS=1` 强制造超时 | 「这一格没有检查结果（不是「无错」）」 | — | 超时不伪装成绿 |

`/tmp/ctxhookprobe` 那棵合成项目另量了 plain-tsc 分支：真错照报 + 「另有 1 行 `.vue` 导入解析失败已略过」
（证明第 3 档不是死代码）。两枚探针文件已删（`git status --porcelain -- frontend/` → 0）。

### 纪律件落在两处，而不是新建一份常驻 rules

- `CLAUDE.md` 新增**规矩 26**（第五族「上下文（常驻面）」，约 700 字符）：常驻面只放约束、
  扫仓必带排除、子代理只回结论 + 指针、钩子不是闸。
- 操作配方（可直接复算的旗标写法与对照数）落 `.claude/skills/kb-verification/SKILL.md`
  「## 6. 扫仓与回灌：副本不是事实，读数不进上下文」——那枚 skill 本来就是「怎么验」的落点。

**为什么不新建一份无条件 `paths:` 之外的 rules 件**：本仓项目级 rules 现量**零枚常驻件**
（判据 `python3 -c` 那套首四字节法，见 §1），新建一枚就是把常驻面从 0 加回 1——
逆着本轮目标。而 skill 按需加载、CLAUDE.md 那 700 字符是买得到行为的最低价。

排除族那一档的对照读数（规矩 25 要求计数带判据，命令逐字抄在 skill §6）：单符号裸扫
`grep -rn --include='*.py' "principal_ref" .` → **620** 行；带
`--exclude-dir=.venv --exclude-dir=node_modules --exclude-dir=worktrees` → **356** 行。
差额 264 行**全是副本**：`.claude/worktrees/` 下三枚树各 624M（`du -sh .claude/worktrees` → 1.8G），
末次提交都是 2026-12-08、工作树干净、分支未并入 `main`。

### 第二条现量否证：allow 名单不是上下文项

计划里把「509 条 allow」列成了清理候选，理由是它占上下文。**不成立**：
从 `.claude/settings.local.json`（现量 512 条，Bash 504）与用户级
`~/.claude/settings.local.json`（199 条）各取最长若干条，逐串在**本会话 transcript** 里找——
**8/8 不在场**；同一次搜索里对照组「企业知识库 RAG 服务」「跨模块硬规矩」都在场（证明 transcript
确实带着注入的 CLAUDE.md 正文）。所以权限名单**根本不在注入路径上**，清它省的是授权面不是体积面。
同批量到它也没有可清的重复：`Bash(...)` 精确重复 0 条、指向不存在路径的 Read/Edit 类 0 条。
**故本条从「上下文优化项」改登记为「授权面收敛项」，交用户裁，本轮未动任何一条。**

### 清理候选（登记不代删）

- 三枚 worktree：`compose-mirror` / `p3-2a-dirty-read` / `p3-2b-claim`，均在
  `.claude/worktrees/` 下、末次提交 2026-12-08、分支未并入 `main`（判据
  `git branch --merged main | tr -d '* ' | grep -cx "<分支>"` → 0）、树内共 52,164 个文件。
  **删树不等于删分支**；而分支未并入意味着里面有今天唯一的一份提交——**先由用户判还要不要那些提交**，
  再谈 `git worktree remove`。本轮一枚未删。
- allow 名单 512 + 199 条：按上节改口后的定位处理。

### §8 未验

- **钩子 stderr 到底回不回模型，本轮未量**——它系着这次改动的全部价值（用户级 `hooks.md`
  那条 2026-12-20 的实测说「不进模型上下文，只能在 stream-json 里看到」，若为真，本次是把一枚
  静默件改成另一枚静默件，只省下 2s/次与 stdout 回吐）。要验得开一枚新会话故意写错一行 `.ts`。
- 改动落在**机器级共享脚本**上，其它项目未量（新增的 solution 根下降 + vue-tsc 优先是按通用形状写的，
  但只有本仓与 `/tmp/ctxhookprobe` 两棵有读数）。超时上限仍 30s，`CLAUDE_TYPECHECK_TIMEOUT_MS` 可调。
- 规矩 26 与 skill §6 写就后未复跑门禁（下一步：分片后 `make test` + 四道闸）。

## §9 第五阶段验证（2026-12-22，树锚 `9ffb56a`，含 D 格在途未提交改动）

### 五档结构读数

```bash
python3 docs/progress/tools/rules-slim/pointer_check.py          # 158 份 / 指针 139 / 指空 0
python3 .claude/tools/context_rules_gate.py 3858b68              # 册 16 / 片 130 / 指针 136 / 未过 0
python3 .claude/tools/context_rules_check.py                     # 零命中件 0 / 总件 146
```

- skill 结构：11 份 `SKILL.md`，`name` 与目录一致、`description` 非空、**无一份误带 `paths:`**，异常 0。
- `CLAUDE.md` 规矩编号 **1..26 连续无缺号**（枚数 26）；**项目级 rules 无条件常驻仍 0 份**
  （首四字节判据，146 份全带 `paths:`）——分片没有把任何一片变常驻。
- `CLAUDE.md` 现量 17,455 字符 / 32,584 字节；`kb-verification` 3,868 字符 / 6,876 字节。

### 片的真注入：两通新会话（这是 §4 与 §7 各挂一次的未验第一条，现已收口）

`claude -p ... --model haiku --disallowedTools ...`，同一仓、同一份 `.claude`：

| 通 | 前置 | 会话自报的 `.claude/rules/` 抬头 |
|---|---|---|
| P1 | 不许碰任何文件 | **项目级 0 份**（只有用户级 `ecc/zh/` 那 10 份在场） |
| P2 | 只读 `src/kb/services/mcp/wiring.py` | `agent.md`、`agent-07.md`、`indexing-01.md` |

P2 那三枚与 `context_rules_check.py` 对同一路径的预测**逐字相同**（3 份 / 15,243 字节）。
于是「命中即注入、不命中不注入」第一次有了会话级证据而不只是工具里的算术。
**两通都另外吐了一条与本册无关的事实**：`"auto" is not a model this version of Claude Code recognizes,
auto-compact will keep this session within 200k tokens`——即 CLI 认不出 `ANTHROPIC_MODEL=auto`，
按 200k 收敛。这是 `Prompt is too long` / `automatic compaction failed` 的另一半病因，
文档体积治不了它；处置口径写在本册「§10 报告与下一步」。**未量真实窗口**（量它要一次超长请求）。

### `make test` 分片后复跑

`2 failed, 7034 passed, 32 skipped, 123 warnings in 270.57s`（`make test`，含 coverage 那套默认口径）。

**两发失败都不记在本轮账上，归因如下（逐字断言）**：

- `tests/test_env_example.py::test_the_committed_template_matches_the_generator` →
  `.env.example 与 Settings 已漂移`，差额一行是 `AGENT_MCP_SERVERS=`。它是 D 格在途新增的
  Settings 字段，而 `.env*` 对我禁写（模板只由 `make env-example` 生成）。**属 D 格收口步，不是分片后果。**
- `tests/test_api_agent_mcp.py::test_an_allowlist_row_that_matches_nothing_is_booked_without_failing_the_turn` →
  `assert () == ('typo_missing',)`，落在未提交的 `src/kb/services/mcp/wiring.py` 与
  `services/agent/mcp.py` 上。同上。
- 归因的结构证据：本轮三通的改动集是 `.claude/**`、`CLAUDE.md`、`docs/**`
  （`git show --stat` 对三份提交逐一体检，越界 `src|tests|frontend` 命中 0），
  而全库没有任何用例读 `.claude/rules/**` 或 `CLAUDE.md`（判据见 §4）。
  **故这 7034 发通过与分片无关也不相关——它证的是「分片没把代码门禁碰坏」，不是「分片被测过」。**
- **一条要留在纸面上的限定**：这通跑在**含六份未提交改动**的树上。规矩 24 说基线数要独占工作树——
  本轮为了「分片后复跑」这一条而放弃了独占，所以 7034 **不可当新基线引用**，只能当本通的读数。

### 未动的最大一块，量出来了（L3 范围外，仅登记）

用户级 `~/.claude/rules` 共 96 份，其中无条件 10 份 = 7,000 字符；但本会话实测被 path-scoped
命中而中途回灌的另三族是：`common/` 9 份 17,658 + 顶层 7 份 10,173 + `ecc/python/` 5 份 3,078 =
**30,909 字符（估 17,172–23,776 token）**。三族是**同一主题的对译副本**，
是本项目之外唯一真实存在的跨册重复，也是收益最大的一刀——**按用户裁定的范围未动**。

## §10 报告与下一步

对外报告落 `docs/CONTEXT_OPTIMIZATION_REPORT.md`（不在仓根，含逐文件字节对照、五格典型请求前后、
可复算判据、三种指针、四处树锚）。下一步第一条不是继续瘦身文档，而是**钉真实上下文窗口**
（`CLAUDE_CODE_MAX_CONTEXT_TOKENS` 或 `modelOverrides` 把 `auto` 映射到真身）——见 §9 那两通的告警。

## §11 用最终树重跑 §2 的量具（2026-12-22，树锚 `9ffb56a`）

§2 那张前后表是在 L1 **入库前的工作树**上量的，而 L1 之后分片器又改过两次
（`GLOB_OVERRIDE`、`keep_live()`、inbound 抄回）。所以本节点评那两枚在此刻树上读不通的数，并给出口径：

```bash
python3 docs/progress/tools/rules-slim/injection_cost.py --with-frontend .claude/rules
python3 docs/progress/tools/rules-slim/injection_cost.py --with-frontend .claude/_backup_context_2026-12-22/rules
```

| 量 | 分片前 | 分片后（最终树） | §2 旧读数 | 判读 |
|---|---|---|---|---|
| 平均注入字符 | 30,197 | **9,624** | 31,484 → 10,605 | 同向；差额是范围（555 含前端 vs 482 不含） |
| 中位 | 23,291 | **7,779** | 24,829 → 8,804 | 同上 |
| 最坏 | 107,636 | **61,004** | 107,636 → 61,004 | **逐字相同**，最坏格没被后续改动碰过 |
| rules 总字符 | 381,372 | **466,099** | 381,372 → 453,542 | 「后」那枚过期：量于一次未入库的中间态 |
| paths 条目 | 152 | **836** | 152 → 975 | 同上。**且 975 在三个提交上都不是**（`6917587` / `f3e1817` / `HEAD` 逐棵现量均 836） |
| 命中至少一格的代码文件 | 538/555 | **543/555** | 466/482 | 分片顺带补上了原先一枚 glob 都不碰的几个文件 |
| 无条件注入件 | 0 | **0** | 0 | 持平，分片没新增常驻件 |

**975 这一枚值得单记**：它从未出现在任何一棵提交树上（判据在上面第二条命令，三种口径同数 836）。
它就是规矩 24 要挡的那种数——**读数没带树锚，于是活在一个已经消失的工作树里**。
本册不删它（删掉等于抹掉一次错的形状），改成上面这句可对照的写法。

## §12 规矩 25 的三形状复扫（2026-12-22，树锚 `9ffb56a` + 本份未提交改动）

本轮动过 163 份活文档（`CLAUDE.md`、`.claude/rules/**` 146 件、`docs/handoff/**`、
`.claude/skills/**`、`README.md`、`docs/CONTEXT_OPTIMIZATION_REPORT.md`、本册）。
规矩 25 要求**三种形状同时跑**（`.py:NN`、`.md:NN`、裸 `:NNN`），只跑第一种会漏掉同一份文件里
的另两种。件数与逐件归属用一条 python 现量（把 roots 换成别的目录即复用）：

```bash
python3 - <<'PY'
import pathlib, re
pats={'一 .py:NN':r'\.py:\d+','二 .md:NN':r'\.md:\d+','三 裸 :NNN':r':\d{3,}'}
roots=[pathlib.Path('.claude/rules'),pathlib.Path('docs/handoff'),pathlib.Path('CLAUDE.md'),
       pathlib.Path('docs/CONTEXT_OPTIMIZATION_REPORT.md'),pathlib.Path('README.md'),
       pathlib.Path('docs/progress/context-optimization-2026-12-22.md'),
       pathlib.Path('.claude/skills')]
files=[]
for r in roots:
    files += [r] if r.is_file() else sorted(r.rglob('*.md'))
tot={k:0 for k in pats}; where={k:[] for k in pats}
for f in files:
    t=f.read_text(encoding='utf-8')
    for k,p in pats.items():
        n=len(re.findall(p,t)); tot[k]+=n
        if n: where[k].append('%s×%d'%(f,n))
print('活文档份数',len(files))
for k in pats: print(k, tot[k], '|', '; '.join(where[k]))
PY
```

**读数：件 163 / `.py:NN` 8 / `.md:NN` 2 / 裸 `:NNN` 37（合计 47 枚）。逐条核对后全部在射程外，
本轮新建件零命中。**

分三族交代（**不并成一句「无命中」**——并了就看不出下一位复扫时该豁免什么；三族的枚数按形状拆，
故第一族同时占两种形状）：

| 族 | 落进哪些形状 | 为什么不复举 |
|---|---|---|
| 指向 `.venv` 已钉版本的上游包坐标 | `.py:NN` 全部 8 枚，其中 6 枚**同时**被第三种形状再抓一次（冒号后 ≥3 位） | 规矩 25 明写的豁免族：那是「我们读到的事实」不是「要回去改的地方」，换成小节名反而丢掉可核对性。逐枚：`fastapi/dependencies/utils.py`、`sqlalchemy/dialects/mysql/base.py` 两枚、`mysql/enumerated.py` 两枚、`sql/sqltypes.py`、`orm/loading.py`、`pdfplumber/table.py` |
| 「关于行号的行号」 | `.md:NN` 全部 2 枚 + 裸 3 枚，全在 `http-entry-19.md` 一格 | 同族的被引证坏例子，那一节原文就在说「行号在 md 上随每次编辑漂移」。留着对，但**每次复扫都会长出这固定几枚假阳性**——本册按族登记而不清零（清零等于删掉那条教训的出处） |
| 服务端口与示例 JSON 的 `键:值` | 裸 28 枚 | 分布（**只给分布不复举字面量**）：`README.md` 22 枚 = 同源部署两节的服务地址 17 + 一段示例负载 5；`rules/vectorstore.md` 3 枚 = RustFS 的健康检查、控制台、对象端口；`rules/environment-02.md` 1 枚 = 本机 MySQL 的映射端口；`kb-local-stack` skill 2 枚 = 本机栈的两个端口。**这正是规矩 25 那句「第三种还会把服务端口误抓进来」的实测形状**，也是它明写「故本条不复举那个字面量」的原因 |

**本族记一条自伤（2026-12-22，同一通现量）**：上面那一格**第一版逐字举出了那些端口**，
于是复扫把**这段解释为什么该豁免的散文自己**抓到了——同一条命令在写完第一版后读到
件 163 / `.py:NN` 8 / `.md:NN` 2 / 裸 **49**（本册一枚就占 12），改成本表这种「只给分布」的写法后
回到 37。这就是规矩 25「两条连带形状」第一条的实测形状：**复扫用的散文不许举一个被排除的形状**，
否则那条 grep 抓到的是它自己要排除的东西。两枚数（49 与 37）都是真的，各属于改字前后那一棵树上
的不同时刻，按规矩 24 一并留下而不是只留末值。

**本轮新建的五份活文档在三种形状上是 0 / 0 / 0**：`docs/CONTEXT_OPTIMIZATION_REPORT.md`、
`docs/handoff/2026-12-22-在册未收口项.md`、`docs/handoff/README.md`、本册（含改后的 §12 自身）、
以及只新增规矩 26 之后的 `CLAUDE.md`。上面 47 枚**全部**落在既有 `.claude/rules/**`、
`README.md` 与 `kb-local-stack` skill 里——即它们都是继承形状，不是本轮写进去的。

**分片没有新增行号引用**，这一条用守恒对照量（同一段脚本换 root）：

| 树 | `.py:NN` | `.md:NN` | 裸 `:NNN` |
|---|---|---|---|
| 分片前 16 册（`.claude/_backup_context_2026-12-22/rules`） | 8 | 2 | 13 |
| 分片后 146 件（`.claude/rules`） | 8 | 2 | 13 |

**逐格相同**，所以 130 份片只是把原文连同它的坐标一起搬走，没有把某句 prose 改写成
「见 `x.py:NN`」那种新的坏指针。这也说明为什么复扫必须走**内容**而不是走**件数**：
片数从 16 涨到 146，若按件数报「新增 130 份待清行号」就是一份凭形状推出来的假账。

**同批跑的另三道结构闸（本册此前只散写在各节，这里并一次）**：
`context_rules_gate.py 3858b68` → 册 16 / 片 130 / 明示指针 136 / **未过 0**；
`pointer_check.py` → 注入路径 158 份 / 139 处 / **指空 0**；
`context_rules_check.py` → **零命中 glob 0** / 总件 146。
三道闸的口径与它们各自抓不住什么写在
`.claude/tools/` 那三件的 docstring 里（本册不复述，复述就是第二份会分叉的快照）。

## §13 分片之后：B 档的定位改判与两发新闸（2026-12-24，树锚 `d00e74f` + 未提交改动）

上面 §12 那三通是**分片当口**的读数（片 130 / 未过 0 / 指空 0 / 零命中 glob 0）。两天之后同一道
`context_rules_gate.py 3858b68` 报的是**片 139 / 未过 5**。这一节把「那 5 处是什么」结掉，
并把这一族从此需要的两发闸登记在这里——**本册是这三道闸与两发新闸口径的落点**，
逐格读数在 `docs/progress/p8-round3.md` 格 37（分工：这里写约束与判据，那里写当通证据）。

**B 档（行守恒）的射程从此按「那一次动没动内容」判，不按「rules 以后不许改词」判。**
两通现量：基线 `3858b68` vs **分片提交 `6917587`** → **0 行丢失（册 146 份）**，
即分片本身没丢句这个命题**可复跑且成立**；基线 `3858b68` vs 当前工作树 → 23 行集合差，
其中去空白与 markdown 标记后仍在场的 **4 行是纯折行**，另 **19 行是带日期的在册改口**，
**真丢 0**。而分片以来 19 通提交共删 141 行 / 残差 79 行（56%；摘掉把正文搬进
`docs/handoff/` 的 `f3e1817` 后是 74 / 58 = 78%）——**长期按整行集合判丢，必然把改词算成丢句**。
所以 B 是一次性验收件；工作树档只作盘点，不作门禁，也不接进 `make test`
（现量：`grep -rn "context_rules_gate" Makefile .github/workflows tests/` 只在
`tests/test_rules_shard_coverage.py` 的 docstring 里命中，零接线）。
**推论是一条纪律**：拿 B 的「未过 N 处」直接当「丢了 N 句」去补正文，会造成它声称在防的那种丢失
（把已改口的旧措辞写回去）。归因件与逐行输出：`attrib4.out` 一族（作业侧临时件，不入仓）。

**两条不变式是新闸的口径本体**（`tests/test_rules_shard_coverage.py`，
按「这片声明的路径，这片正文认不认」判——A/B/C/D 四道都抓不住它，A 的 docstring 自陈射程外）：

1. **主题 ↔ `paths:` 只在登记表点名的主题上判**，且三个方向缺一不可：空挂（声明而零锚）、
   漏挂（锚达阈而不声明，阈值 2）、路由（母桩声明而索引指不到任何合规片）。
   外加一发防登记表退化的绑定用例。**不泛化到全表**是实测结论而非偷懒：
   全库 823 条声明里 **112 条零锚（13%）**，头部 `evaluation-07.md` 20 条里 19 条零锚——
   那是分片规矩 3「块内折不出代码路径就整份继承母 paths」的正常产物。
2. **母桩索引的自陈体积必须等于片实体**（`tests/test_rules_index_sizes.py`）。
   立它之前全库 136 行索引里 **125 行不符**，声称 748235 / 实际 801052 字节，**少报 52817**，
   且偏差非常数（不能相加也不能比较）。根因是分片件当年写索引用的是
   「正文编码长 + 40」的估计数（`context_rules_split.py` 里那枚 `+ 40`），已改为取文件实体。
   **代价要认**：今后改一片正文就得回母桩改那枚数——这正是「索引自陈体积」这个设计本来就欠的账。
   在册最接近的那句话是 `docs/progress.md` 格 35 索引行的「母文件索引字节数随之改」，
   它写成了动作要求而零闸读；**没有一句在册话写过「无闸」**（现量
   `grep -rl --include='*.md' --exclude-dir=worktrees "字节数无" docs CLAUDE.md README.md .claude` 退 1）。

**生成器与闸必须同口径**：闸抓不住生成器，所以重跑分片前，先确认
`context_rules_split.py` 写索引那枚数取的是实体——否则一次重跑就把自己的闸改红。
本格的这条已兑现；**但本格未重跑分片**（重跑会重新装箱并挪动片边界，把上面那 19 行改口重新洗一遍），
所以「同口径」目前只到代码级，执行级仍欠。
