---
paths:
  - "src/kb/api/chat.py"
  - "src/kb/api/stream.py"
  - "src/kb/services/agent/ledger.py"
---
# model-access · 第 07 片（自动分片，内容逐字搬自 `model-access.md`）

> 母文件 `model-access.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- `first_byte_at`——响应头之后的第一段字节。真跑三通里**它与 meta 帧逐字相同**（下表六发全是），
  因为 `_run_turn` 的次序是「会话行 → 问题行 → `RelayHead` → `run_answer`」（`api/chat.py`）。
  报告并列两列就是为了证这件事：**它一旦不等，说明有别的帧抢在 meta 之前落地，那是 SSE 契约变更**，
  不是「这次数没读准」。
  （「下表」那张逐发表已外迁：`docs/progress/rules-readings/model-access.md`「步 X 退 0 那一通的
  逐发读数」一节，与下面那枚指针同节；不是 `probe_chat_model` 那节的「步 N 六格读数表」。）
- `first_content_delta_at`——首个**带正文**的 delta。这才是业务意义上的 TTFB。
  判据认 `delta` 帧里的非空文本，空串 delta 不算（这一点被一次变异复验钉着）。

**退 0 那一通**跑在真 MySQL 8.4 + 真 RustFS + 真 Milvus v2.6.8 standalone + 真百炼上（tenant 990115 /
kb 156「报销与出差」/ 语料切成 3 块，每发新会话；readyz **不计入任何时刻**），三通里首字节与 meta 帧
逐字相同。逐发表与同通 worker 排空的回库点名在 `docs/progress/rules-readings/model-access.md`「步 X 退 0 那一通的逐发读数」一节（2026-12-20 外迁）。

三条**不能往上报**的读法：
- **`meta→正文` 是检索 + 生成首字的合计**，本探针没有两者之间的缝。对照上面步 O 那九发
  `POST /v1/search` 端到端 0.372~2.000s，两个区间**重叠**——所以减法不是归因，
  这组数**不支持**「生成首字另外加了一秒」这种读法。
- **首字节不能按 INSERT 次数归因**（这是本轮的一条否证）。探针 docstring 原先写「首字节是两行
  INSERT + 线程调度 + 帧装配的成本」；跑 `--reuse-session`（续聊少写一行会话行）量到首字节
  0.138 / 0.060 / 0.076，与首问那两发的 0.053 / 0.056 **同量级、分不出高低**。措辞因此降成
  「**包含**那两行 INSERT 但不主导」，它更像「起线程 + 拿一次连接」的下界（几十毫秒级）。
  按「量到主张不成立就改文档不改代码」处置，判据一字未动。
- **不是容量结论也不是 P50**：三发同库同问句、本机回环、同一档位。run 1 的 0.287s 比后两发高一个
  量级，**未拆开归因**（首发预热是最省的猜想，只能写成观察）。

**退 1 与退 2 是真跑出来的，且 1 与 2 不合并**（`exit_code_for`：任一 `UNAVAILABLE` → 2；
否则有 OK → 0；否则 1）：
- 退 2 = 前置不齐。真样本是 `前置不齐：数据库读不通 -> OperationalError`。preflight 那一串次序
  （curl → `--repeat < 1` → 空 key → 坐标 → 库）因此**不是只写过没跑过**；但另外两支
  （`Settings` 构造期被拒、`DASHSCOPE_API_KEY` 空白）**没有单独跑到真读数**，
  别把「退 2 拿到了」读成「退 2 的三支都拿到了」。
- 退 1 = 跑通了但没量到。真样本打空库（有租户有主体零内容）：`run 1: refused | 首字节 0.145s |
  首字 —— | 末帧 0.725s | delta 帧 0 | 字节 430`。**拒答仍拿到 430 字节**——meta 与终帧在场，
  只是零内容 delta，所以不许写成「端点不发 delta」；未量到的那一列渲染成 `——` 而不是 0
  （`aggregate_of` 让空列整列消失，填 0 会把「没测到」说成「测到是 0」，硬规矩 10 的落点）。

`STREAM_ERROR` 与 `NOT_SSE` 两态**本轮没有真样本**（要上游流内失败、首字之前失败各造一发）。
另外两条与既有口径的接缝：`api/stream.py:ping_frame` 仍是**有名字无发射点**（本探针不产 `ping`，
它的判定只认 meta / delta / 终帧）；`llm_first_token_timeout_seconds=15.0` 那一格由
`probe_chat_model` 管，本探针不判超时（断流与拒答走 `ABORTED`，不落 `REJECTED`——**我方时钟到点
不是上游说了不行**，同上面那条构造期不变式）。
### 它多出来的两维：档位与工具跳数（2026-12-22 P8 第三轮 格 14）

同一把尺子从今天起回答**四问**（第四问是「那一发到底发了几次工具」），三格口径容易写错：
- **档位**：`--mode` 可重复（`default=None`，理由见下面那条 argparse 现量），值域 import 自
  `api/chat.py` 的两枚常量而不是探针抄一份；「没传旗标」折成档位的**只有一处**（`tiers_of`），
  且兜底值由调用方递入——判定层自己写死 `"fixed"` 就成了端点枚举之外的第二份名单。
  **`chain_observed` 只从 `meta.chain` 读，缺席回空串，绝不拿请求值顶替**：顶了就把「服务端没说」
  读成「服务端说了」，而这两件事按规矩 10 不许互顶。顶替真正的落点在**回填处**（`to_sample`），
  不在 `chain_of` 里——变异复验首通只测后者，所以那一发自己也要走一遍 `to_sample`。
- **跳数**：`count_tool_hops` 从 `audit_log` 回数，谓词四件（tenant / request_id / action /
  target_type，后两枚常量 import 自 `services/agent/ledger.py`）。`HopReader` **每次读新开短
  会话**：拿一根从探针启动就开着的会话去数，读视图冻在第一句**触表**一致读上（规矩 15 那条），
  两档对照里后跑的那些发会全读到同一份旧账而报告印成 0 跳。
