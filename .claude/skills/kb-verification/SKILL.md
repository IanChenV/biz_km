---
name: kb-verification
description: 在本仓跑验收、或要主张「某个行为已经验证」时使用。含默认测试路径、四层证据表、*_server / *_mysql / rustfs 的门控与 skip 判读、变异复验的做法（含「变异造成语法/导入炸不算杀」那条流程陷阱）。改任何服务层代码前读这份。
---

# 验收怎么跑（步骤）

口径与实测事实在 `.claude/rules/*.md`，本文件只写操作顺序与判读方法。

## 1. 默认路径（无网络、无容器）

```bash
make lint && make type && make test      # 全量条数与覆盖率基线取 docs/progress/ 当前轮那份
make test-cov                            # 覆盖率唯一入口
make eval                                # 单跑 P5 金标闸
```

- 覆盖率**只能** `--cov=src/kb`。按模块名传（`--cov=kb.services.x`）实测会让 SQLAlchemy 的
  `_cache_key_ch` 抛 `TypeError: 'InternalTraversal' object is not callable`——报错指向
  SQLAlchemy 而不是命令行，别把它当真 bug 追。
- 单条用例：`uv run pytest tests/test_health.py::test_xxx -q`。
- 基线数取自 `docs/progress/` 里当前轮那份，不取自记忆；每次交付回填新数。

## 2. 四层证据，别互相顶替

| 层 | 位置 | 能主张 | 不能主张 |
|---|---|---|---|
| 替身级 | `make test` 大部分 | 编排语义、判定表、事务配额 | 服务端行为 |
| Lite 主链路 | `tests/test_mainline_lite.py` | P1→P5 整链串得通、拼的是同一批串 | 撤销窗口、服务端分片 |
| 真 Milvus | `tests/*_server.py` | partial_update 翻列、一致性窗口、ARRAY 谓词 | 容量结论 |
| 真 MySQL | `tests/*_mysql.py` + 手工清单 | 迁移执行、行锁并行、collation、时区 | —— |

Lite 上「写完立刻读到新值」是**必然**，撤销窗口复现不出来；所以权限/分区相关改动只在 Lite
通过**不算完成**，必须走 `docker/milvus.yml` 那套真服务端（见 `.claude/rules/vectorstore.md`）。

## 3. 门控与 skip 的判读

前置条件表与 `tests/server_gate.py:module_gate` 的三态见 `.claude/rules/evaluation.md`。
操作上的三条：

- 跑真服务端用例：`RUN_INTEGRATION=1 uv run pytest tests/test_consistency_window_server.py -q`，
  且 `MILVUS_URI` 必须非空——留空会退回 Lite，所有断言在错误的后端上全绿。
- **「没红」不等于「跑了」**：`test_storage_rustfs.py` / `*_mysql.py` 缺前置时是 module-level
  skip 且静默。看摘要里的 passed 计数，不是看退出码。
- 新加 `*_server.py` 必须调 `module_gate`，不得自带 `pytest.skip`——`tests/test_server_gate.py`
  两条结构断言会红（要保的形状是「旗标在而前置缺 → 导入期抛」，不是跳）。

## 4. 变异复验（主张「用例守住了 X」之前）

一条断言如果删掉实现也照样绿，它没有守任何东西。做法：把被守的那一行改坏（写反比较符、摘掉
守卫、收窄谓词），跑相关用例，**红必须落在预期的那条上**。

- 已知的两例**等价变异**要如实记，不要谎称已验：`get_session` 异常分支的 `rollback`（被
  `close()` 的隐式回滚兜住）；`_last_success_model` 取首条与取末条（`run_call` 一成功就 return）。
- 红落在**别处**也要记，那是判据选错的信号（例：`gate.py` 那条「按字面量清单排除」的锚点）。

- **M11 首跑是「假杀」**：脚本打出 `KILLED` 而实际红话是 `1 error in 0.53s`——替换式把
  `_REASON_REPLAY = _REASON_ROLLBACK` 排到被引用常量之前，导入期 `NameError`，判据
  `"1 failed" in stdout or returncode != 0` 把退码 2 当成了命中。**变异造成语法/导入炸不算杀**
  （那条用例压根没跑），改成语义替换后由 `test_the_three_trace_keywords_are_mutually_exclusive`
  真红杀掉。下一轮的脚本要把「有 failed」与「collect error」分成两类——**一个只报「杀了几个」的
  脚本，会把「没跑到」报成「跑死了」**。逐条见 `docs/progress/p6-round2-readings.md` 的「步 I 的读数」。

  逐字来自 `.claude/rules/workers.md`「INDEX 只翻两列」一节的替身级边界（2026-12-20 格 9 外迁）。
  同一节那条 M15 是**约束**（写侧枚举越界在替身级没有形状），不属操作流程，仍留在 rules 里被注入。

## 5. 写结论时的分层措辞

- 分开写「已实现并有替身级用例」与「已在真服务端/真库拿到读数」，同一份报告里分两栏。
- 「本机没测」要写成未验项并指名待办，不要写成「应该没问题」。
- 引用读数时带上量具（哪个 `tests/*` 或 `tools/probe_*`），否则读者无法判断证据层级。

## 6. 扫仓与回灌：副本不是事实，读数不进上下文

**扫仓一律带排除**。本仓 `.claude/worktrees/` 下常驻三枚陈旧副本树（各 624M、末次提交 2026-12-08），
`.venv` 里另有装好的上游包源码。一次单符号裸扫的对照（树锚 `f3e1817`，可复算）：

```bash
grep -rn --include='*.py' "principal_ref" . | wc -l                                   # 620
grep -rn --include='*.py' --exclude-dir=.venv --exclude-dir=node_modules \
      --exclude-dir=worktrees "principal_ref" . | wc -l                               # 356
```

差额 264 行**全是副本**。它们不是噪声而是**错的**：worktree 里是旧分支的实现，按它下结论会把
「已经改掉的形状」读成在册事实（规矩 26）。两个工具不等价，按工具写旗标：

- `grep`：`--exclude-dir=`（可重复），路径参数能点名就直接点名（`src tests`）比排除更稳。
- `rg`：`-g '!.claude/worktrees' -g '!.venv'`——`--exclude-dir` 在 rg 上不是这个拼法。
- **要查历史副本时反过来说明**：写「这枚符号在 worktree X 里仍是旧实现」比静默扫出来更可用。

**子代理只回结论 + 指针**：路径 / 小节名 / 测试函数名三种（规矩 25），不要把文件正文贴回主会话。
读数超过 ~200 行（`make test` 全量摘要、coverage 行表、`alembic` 输出、探针逐格表）**先落盘再引**——
落进 `docs/progress/` 对应台账或 `docs/progress/rules-readings/`，主会话里只写一句指针。
理由不是省字：一份长读数进了上下文就在后面每一轮都跟着走，而它对结论的贡献通常只有两三行。

**别把「绿」当「跑过」**（§3 那条同族）：机器级钩子全 warn-only 且实测 stderr 不一定回模型，
2026-12-22 现量到一枚对必错文件返回 0 字节的静默绿。**接线存在 ≠ 信号存在**，主张「有类型门」
之前要先用一枚必错文件量一次牙齿。改法与四档读数在
`docs/progress/context-optimization-2026-12-22.md`「§8 L4：纪律件与钩子」。

## 7. 量具自身的形状坑（三条退 0 的假读数，2026-12-23 格 28 现量）

同族于 §3「没红不等于跑了」与 §6「别把绿当跑过」：这三条的共同点是**命令退 0、输出像结论，
而它压根没量那件东西**。报任何 0 之前先按下面三条自查。

- **`coverage run --source=` 指到 `.py` 文件会静默丢该文件**：不报错、报告里没有它、TOTAL 照打。
  指文件只能用 `--include='a/b.py'`（`--source` 收的是包/目录）。实测同一通探针在两种口径下
  交出 32%（缺两枚）与 87%（四枚齐）——**前一个是假的而不是保守的**。
- **抓 `ruff format --check` 的不合格清单不能按 `^Would reformat:` 前缀 grep**：本机这版每枚
  不合格输出的是 `unformatted: File would be reformatted` 加一行 `--> 路径:行:列`，按旧前缀抓回 **0**
  而同一通的摘要行写着 24 份。**任何 `grep -c` 回 0，在抄成读数之前先拿一句已知非零的输入验形状**
  （规矩 25 那句「复扫须带正对照」的同一件事，只是对照对象换成外部工具的输出）。
- **`| tail -N` 会吃掉 coverage 行表**：计数与秒数拿到了、`TOTAL` 没有——截断管道把一通绿变成一格
  零读数。要行表就 `> /tmp/xxx.txt 2>&1` 再 grep（`grep -E '^TOTAL'`），别对 `make test-cov` 的输出
  做尾部截断。
