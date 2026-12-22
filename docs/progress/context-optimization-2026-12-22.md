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
