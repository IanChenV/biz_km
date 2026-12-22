---
paths:
  - "src/kb/api/chat.py"
  - "tests/test_api_chat.py"
  - "src/kb/services/qanswer/records.py"
  - "src/kb/services/generation/prompt.py"
---
# generation · 第 04 片（自动分片，内容逐字搬自 `generation.md`）

> 母文件 `generation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **序列化不等于回读拿到新值**（这句此前没写，本轮补为口径）：若 B 在加锁**之前**已经发过一句普通
  SELECT，REPEATABLE READ 的一致读视图就在那一句建立；`FOR UPDATE` 必然成功（锁已释放），紧接着
  那句 `MAX(ordinal)` 读的仍是旧快照，于是又算出 0，插入撞 `uq_qa_message_session_ordinal`（1062）。
  ⇒ **那句「锁是正确性来源」有一句未写出的前提：本事务在拿锁之前不得已经建立一致读视图。**
  今天它安全的原因是 `api/chat.py:_settle_turn` 把 `next_ordinal` 放在该事务的**第一条语句**——
  是**语句次序**而不是设计。谁为「让调用方先读点别的」把一句 SELECT 挪到它前面，
  `test_a_read_view_opened_before_the_lock_still_collides_on_the_unique_index` 就是他的闸。
- **那笔账挂在隔离级别上而不是锁上**：READ COMMITTED 下同样交错**不复现**（每语句一个新视图，
  `MAX` 看得见刚提交的行）。**不主张生产该换 RC**——换隔离级别是影响整个服务的独立裁决。
  附带一条量具事实：`str(engine.url)` 把口令渲染成 `***`，照它建第二条引擎报 1045 而不是「级别没生效」，
  要 `render_as_string(hide_password=False)`（2026-12-14 首跑实测）。
### 会话历史回灌与两枚历史降级码（P8 第一轮，2026-12-18）

补的是用户报的那条缺陷（「两个问题的关联性没有」）。三份文件各占一层，**别把它们的判据混用**：
`services/qanswer/records.py:recent_turns` 只管「库里那一串配对成不成轮」，
`services/generation/prompt.py` 口径 6 只管「这串在预算里占哪一块」，
`api/chat.py` 只管「读到的那一串有没有真的交给生成链」。全链的常量现量：
`HISTORY_MAX_TURNS = 6`、`_HISTORY_TOKEN_CAP = 1600`、`_HISTORY_CLIP_TOKENS = 1200`。

下面只写跨层那一面，各模块 docstring 里的五条/六条连带不重述。
- **接线那一格只有 HTTP 档能证**（本轮最承重的一条）。`recent_turns` 有七发用例、`build_prompt`
  那一族有十几发，**没有一发碰到 `chat.py`**：那里漏写 `history=history` 是完全合法的 Python，
  两处下游默认值都是 `()`，症状是「界面永远记不住上一句」而全库一字不红。
  锚是 `tests/test_api_chat.py::test_a_follow_up_prompt_carries_the_earlier_turn_as_a_message_pair`
  ——断在开流那一刻的 messages 序列上（`["system","user","assistant","user"]`），不是断 `done` 帧：
  帧形在漏传时逐字不变。变异锚 W1（删掉那个关键字参）当场红。
- **两枚降级码不合并**：`dropped_history` → `history_dropped`、`clipped_history` → `history_truncated`
  （`complete.py`）。理由是**旋钮相反**——前者动轮数/lane 上限，后者动截半额度；合成一枚就失去了
  「该动哪个旋钮」（规矩 10）。码序互换那一发变异（C2）红。互不顶替还有一层：
  截半发生时的答案质量损失是「少了后半段」，丢弃是「整轮没有」，看板把两者数成一列会低估
  加宽 `_HISTORY_TOKEN_CAP` 的收益。
- **剥旧答案的角标必须排在截尾之前**（`prompt.py` 口径 6 的「其一」排在「其四」之前；剥这个动作本身是
  口径 3「编号与 `[n]` 同源」的兑现）。反了以后截出来那半截
  尾巴上正带着 `[1]`，而那个编号在本轮没有指代对象——留着就是让模型照着不存在的来源抄。
  两发各钉一侧：`test_a_previous_answers_markers_are_stripped_before_the_prompt_sees_them`（替身级
  正向）与 `test_the_clip_still_loses_every_marker_of_the_dropped_tail`（截掉的那一段不留残角标）。
- **`reserve` 为什么算在 `history_room` 里**：`history_room = min(_HISTORY_TOKEN_CAP, budget - fixed -
  reserve - facts_cost)`。头条来源那一格（`source_block(citations[0], 1)`）是先算成本后**预留**的，
  把它排进历史那一步的减法里，`spent + reserve ≤ budget` 就**结构上**成立，于是「历史挤掉首条来源」
  不需要额外分支去挡——`test_history_cannot_steal_the_first_source_slot` 与
  `test_the_clip_never_steals_the_first_source_slot` 各证一侧（丢弃档与截半档）。把 `reserve`
  从减法里摘掉仍然全绿，那是这一族最贵的静默。
- **等式预算杀不掉变异，只有顺序能**：`history_room` 是一个减法式，任意交换被减数的位置读数不变，
  所以「事实先算还是历史先算」这类写歪**不能靠断言数值**抓，只能靠断**结果**（谁在场谁不在场、
  头条槽位保不保）。`test_the_oldest_history_turn_gives_way_first` 与
  `test_history_is_capped_by_its_own_lane_even_when_the_budget_is_slack` 都是结果断言而不是等式断言，
  这是刻意的，别「顺手」改成算式的对拍。
- **`recent_turns` 的 R2 变异今天是等价的，别把「绿」读成「有锚」**：把保最新
  （`turns[-HISTORY_MAX_TURNS:]`）改成保最旧（`turns[:HISTORY_MAX_TURNS]`）**不红**——因为 SQL 已经
  `limit HISTORY_MAX_TURNS * 2` 且降序取行，配对后最多正好 6 轮，两个切片在可达输入上同值。
  **失效条件点名清楚**：哪天把那个 `limit` 加宽、或让摘要通路（L1 在册）自己攒轮次，承重点就从
  SQL 挪回了切片，而那一格今天无人看守。同理 R6（改升序）红、R1（`<` 写成 `<=`）红、
  R3（去 tenant 谓词）红、R5（去 `cast`）红。整族复跑读数（2026-12-18，量具在 `/tmp` 不入库）：
  20 发变异、存活 **1** 发（就是 R2）。
