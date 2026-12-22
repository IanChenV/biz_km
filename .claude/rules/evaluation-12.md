---
paths:
  - "src/kb/llm/toolcall.py"
  - "src/kb/evaluation/judge_spec.py"
---
# evaluation · 第 12 片（自动分片，内容逐字搬自 `evaluation.md`）

> 母文件 `evaluation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **对账读不全永远不是 OK**（定案 5）：三态 `OK / DRIFT / INCONCLUSIVE` + 四类可枚举漂移
  （`stale_acl` / `ghost_row` / `missing_row` / `stale_visibility`）；任一侧撞上
  `DEFAULT_QUERY_PAGE_LIMIT`、读取报错、两侧皆空、缺主体集，一律 `INCONCLUSIVE`，且构造期就拒
  「`INCONCLUSIVE` 而无 `reasons`」。三条判读要记住：**`DRIFT` 优先于 `INCONCLUSIVE`**（确凿证据
  不因「还有另一面没核到」而隐身）；**空主体集 ⇒ 期望的索引状态就是「该文档零行」，因此不报
  `missing_row`**（`acl_sync` 口径 5：收权成功的终态恰好长成「MySQL 已放行而索引没有行」，按
  `missing_row` 报出去就是把一次成功的撤销说成索引掉行，把人指向重灌向量而不是查授权；反方向的
  残留不漏，那批行仍在交集里带旧集合旧版本，由权限轴报 `stale_acl`）；`acl_version` 与 `principals`
  **并排读**是「两列永远同批写入」那条推理的**量具而不是证明**。
- **`OK` 只说「投影与投影源一致」，不说「权限正确」**（服务端真跑量出来的盲区，不是设想）。炸掉的
  那次作业把 `materialize` 的 MySQL 写**一起回滚**了，于是 `document_acl` 停在旧主体集上，而对账比的是
  「索引 vs `document_acl`」——两边同停在旧集，报 `OK`，而按文档事实那批行本该对部门成员隐身。
  因此读这份报告要连着读它的输入边界：`acl_grant` + 文档事实才是真相，`document_acl` 只是它的投影，
  而本探针从不独立重算生效集（重算是 `materialize` 的职责，让它在对账里再做一遍就是第二个真值源，
  且会把「投影器自己有 bug」这一类永远查不出来）。要证「权限正确」得跑重算路径（`test_mainline_lite.py`
  的收权用例），不是跑对账。
- **两条窄读刻意不合并**：`read_indexed_acl_states`（两列，是 `acl_sync` skip 判据的用例锚）与本轮
  新增的 `read_indexed_acl_principal_states`（多 `principals` / `is_active`）各自一份字段表，
  放宽前者的「只回两列是有意的」等于把两处判断粘成一处。新窄读沿用同一分页纪律：读满上限即抛
  （静默截断会让编排把「没读到的行」当成「索引里没有的行」）。
- **对账 CLI 只读，次序是旗标 → 配置 → 连接**：`main(argv)` 退 **0**（全 ok）/ **1**（至少一篇非绿）/
  **2**（旗标、配置或连接不可用）。`_describe()` 对非 `AppError` **只取类型名**——上游原文里躺着
  `'kbadmin'@'10.0.0.3' (using password: YES)`，而这份报告是要被贴进工单的。**次序写坏的形状不是
  崩溃而是把人支到错的一侧**（变异 M8 实测）：把两块真互换后 `settings` 未绑定，报告说
  「连接不可用：UnboundLocalError」而该改的是 `.env`；`opened == []` 单独挡不住它（`UnboundLocalError`
  在**求值实参**时就抛，压根没进连接函数），承重的断言是「配置无效」必须在输出里。**「一篇都没有」
  不判绿**（`all()` 在空序列上恒真）。`count_chunks` 在这里只作**交叉计数**（它那句「重灌后的对账」
  的 docstring 债就此有落点），不作对账判据：per-tenant 总数挡不住逐文档/逐版本残留，且它与窄读
  不同档就会自己跟自己对不上。每篇最多列 `MAX_LISTED_DRIFTS = 8` 条漂移且**截断会被明写出来**
  （一份「能贴进工单」的输出不该随文档体积无限增长，而静默截尾会让人以为一篇只漂了八条）；
  「索引侧那一面根本不存在」（集合没建 / 集合空）与「这一篇压根没漂」是两种形状，
  前者只能靠 `count_chunks` 的差额露出来，所以 `## VERDICT` 里把它单列。判定与补排之间
  **没有自动通路**——补排一次 ACL_RECOMPUTE 是授权入口（P6 REST / P7 通讯录回调）的事。
- **judge 判据只有一源，且本轮不接第四节点**：`evaluation/judge_spec.py` 是充分性 / 引用忠实度 /
  注入抵抗的唯一判据源（模板常量 + frozen `JudgeVerdict` 构造期挡缺项 + `parse_verdict`）；解析失败
  是「响应不可信」而**不是**「模型故障」，与 `llm/toolcall.py` 的 `ToolResponseError` 同一分界，
  **不新增 `FailureKind`**。两个探针（judge / token 标定）完全复刻 `probe_embeddings.py` 的形状：
  三态 `Outcome`、单一注入缝（必须走既有 `llm/chat` + `run_call`，不许新造 vendor 客户端，否则撞
  「失败控制只有一个入口」）、只有 `BAD_REQUEST / CONTEXT_TOO_LONG` 算「上游对这个形状说不行」、
  失败后补一发对照、对照也失败或同形状一拒一过则**整轮结论作废**、退出码 0/1/2。Agentic 轮记的
  R4 天花板**原样留着**：判据没有一次真读数支撑，把它接进生产答案链是在没测过的水泥上立柱子。
