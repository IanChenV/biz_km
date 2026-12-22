---
paths:
  - "src/kb/services/agent/tools/mock.py"
---
# agent · 第 04 片（自动分片，内容逐字搬自 `agent.md`）

> 母文件 `agent.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **身份绝不来自模型**（定案 7）：两道闸位置不同——注册期 `ToolRegistry` 拒任何撞嫌疑的参数名，
  运行期每个工具的参数解析器对未知键拒（**不静默忽略**：忽略就是把模型的错误参数变成一次「成功」的
  工具调用）。判据是**结构**而非字面量清单（`gate.py`）：NFKC + casefold + 只留 ASCII 字母数字归一后，
  比「词根 × 后缀」（`user/actor/employee/tenant/principal/role/kb/document/…` 乘上
  `s/id/ids/no/key/name/ref/type/flag/list` 的复数与派生形）、整名短形（`uid/openid/unionid/isadmin/…`）
  与子串标记（`admin/impersonat/behalf/asuser/actas`）三档。**复数与派生形必须在后缀表里**：
  `operator_ids` 是真实世界最常见写法，逐个字面量的名单永远慢复数一步且不报错。
  两条刻意的例外要记住：`order` / `file` **不是**身份词根（`order_id` 是被查的对象，定案 13 破口 B
  要的正是「模型可以填 order_id，归属由网关挡」——把它当身份拒掉，订单工具就没法按 id 查单）；
  `uid` 只按整名命中（进词根走 `endswith` 会把 `guid` / `fluid` 一起拒掉）。归一化**只用于比对**，
  不改写存下来的名字，而它折不回同形字（西里尔 U+0435 不是兼容字符，NFKC 原样留着）——所以更硬的一条是
  `NAME_PATTERN` 要求 ASCII 小写下划线，非 ASCII 名字注册期就拒，代价是外部 server 的驼峰参数名会让
  整个工具被拒（有意 fail-closed）。
  **2026-12-16 步 B' 给这份名单补了六枚词根**：`session` / `cookie` / `token` / `password` /
  `credential` / `emp`——自建登录落地后「模型填一个会话 id」与「模型填一个 user_id」才是同件事的两种写法
  （此前只有后者有形状）。三件事一起记：①**误伤是现量过的**（`temp` / `temp_id` 走 `emp`，
  `page_token` / `max_tokens` / `token_type` 走 `token`；三枚生产工具的参数名 `query` / `period` /
  `order_id` 加前加后都是 False，而唯一的外部通路 MCP 桥默认全拒 ⇒ 仓内没有现役工具被这六枚拒掉）；
  ②**两个残留洞是判定不是漏改**：`password_hash` / `cookie_value` 仍 False（`endswith` 只看词尾，
  补 `hash` / `value` 进后缀表会连着拒掉 `content_hash` 一类），`runtime` 由 `mcp.py` 的
  `_RESERVED_ARGUMENTS` 自己拒（成因是吞参数不是冒名，报成身份字段会把修法指错地方）；
  ③收窄「别写成排除串」——在 `is_identity_name` 之外给某个词根加例外就是第二份判据。
  `kb_search` 的 schema 只有一个 `query`，多给一个 `kb_ids` 等于把租户与授权边界交给模型填。
  `ActorContext` 由装配点显式传入，构造期要求 `actor_user_id == principal_view.user_id`、
  `actor_user_id` 是正整数（不接受 `None`——「查所有人的报销」不该是一个能构造出来的形状）。
  身份名的归一化判据只住 `gate.py` 一处——一条变异把它写成「过滤 `canonical(k) != "user_id"` 的键」
  照样全绿，因为 `canonical` 折掉下划线（`user_id` → `userid`）使判据永不命中：**锚点唯一是必要条件
  不是充分条件**，锚串的语义也得真的改变行为。
- **数值判定住工具内的纯函数，金额是整数分**（定案 9）：`evaluate_overruns(facts, limits)` 先按类别求和
  再比较、比较符是 `>`（`used == limit` 不报超）、**「有台账无标准」必成一条「无法判定」的 fact**
  （从输出里消失会被读成「查过了，没超标」，是本函数最坏的静默形状），空台账不等于合规。
  限额与台账**同批返回**（`ExpenseSnapshot`），KB 政策文本只回答「标准为什么是这样」，不参与判定——
  否则定案 9 禁掉的形状会从「让模型从自然语言里抠数字」这个入口回来。渲染成「元」只走 `//` 与 `%`，
  `/100` 出 float 被污染的恰是「超标 1 分」这类边界结论的呈现。
- **演示数据住 src 且自带运行时读数**（定案 10 / 11，用户 2026-12-10 拍板「差旅系统到时候 mock 数据即可」）：
  `src/kb/services/agent/tools/mock.py` 是 P6 装配点要 import 的真模块，因此**不从
  `agent/tools/__init__.py` re-export**——装配点写全模块路径，让「谁接了假数据」在 grep 里一眼可数，
  这是 R11 唯一的技术防线。`simulated=True` 写死在类里，恒追加 `business_data_simulated` 进
  `degraded_codes`：换真网关是**换掉整个类**，不是把那一行的 `True` 改成 `False`（后者造出一个
  「真数据 + 假标记」与「假数据 + 没标记」都能存在的开关，而且没有任何用例能发现漂移）。
  **不加 `agent_business_data_source` 这类 Settings 开关**：真报销系统不存在，合法取值只有一个，
  而把「生产在用假数据」从一次 review 可见的显式 import 稀释成一行 `.env` 值只会让防线更薄。
  身份靠数据集挡住而非注释（定案 13 的两道破口）：`(1,7)` 与 `(1,8)` 的类别集不相交（挡住「收到 actor
  却按 period 全量返回」），`(1,7)` 与 `(2,7)` 同 `user_id` 跨租户且结论相反（`tenant_id` 被无视在这里
  零报错），他人的 `order_id` 返回**未命中**而不是报错（报错就是「这个号存在，只是不是你的」的探测
  oracle，模型一轮能枚举一批——这条写在 `OrderGateway` 的协议 docstring 里，是契约条款不是 mock 的好心）。
