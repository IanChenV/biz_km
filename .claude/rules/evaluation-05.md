---
paths:
  - "src/kb/processes/worker.py"
  - "tests/test_eval_layering.py"
---
# evaluation · 第 05 片（自动分片，内容逐字搬自 `evaluation.md`）

> 母文件 `evaluation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **评测库不引入，依据是四条 dry-run 事实而不是偏好**：`ragas` 会**降级 `jiter`**（`openai==3.65.0`
  的依赖，三条已验 LLM 通路共用）且自带 litellm 客户端 = 第二条不经 `classify/policy/breaker` 的
  上游通道；`deepeval` 装**三个全局 pytest 插件**（含 `pytest-rerunfailures`）进 dev 组就改变
  `make test` 的语义，与「红就是红」正面冲突；`ir-measures` 为二十行整数运算付 C++ 绑定与 scipy；
  `ranx` 拖 matplotlib/seaborn/numma/ir-datasets。退出条款：将来确需评测库，只能住 `tools/` 且先补
  「非 tools 树不得 import 它」的闸——`tests/test_eval_layering.py` 已预留该形状。
- **事件名是六类，第六类是接线那一刻才补的**：`model_call` / `embed_batch` / `acl_sync` / `answer` /
  `citation_drop` / `tool_call`。`tool_call` 不在 ① 的清单里不是遗漏：① 交的是**零调用方**的发射器，
  而工具轨迹早有落库处（`audit_log`，`ledger.py`），缺的只是进程外出口——先起名再找调用方，会让那一类
  的字段口径由发射器凭空定出一套与 `as_detail()` 并行的第二套。补它的直接理由是个静默形状：
  `ToolTrace.as_detail()` 含 `arguments`（映射）与 `codes`（list），原样交给 `emit` 是**整条拒发且不报错**
  （只有一行 warning），所以日志侧另有一个投影 `as_event()`——字段名沿用 `as_detail()`，装不进标量的
  两样换成读数。**`emit` 返回 bool，`sink_for` 造的闭包返回 None**：那条路上没人读返回值，所以拒发的
  可见性只住在 `observability_rejected` 那一行 warning 里。「这次调用一条账都没有」的排查入口是 warning，
  不是调用点的成败。
- **发射器住 `core/` 且 core 仍是叶子**：只吃**已摊平的标量 mapping**，不收 dataclass（摊平责任在
  产账点：`column_values()` / `as_detail()` / `summarize_arguments()` 已经把「脱敏 + 只留标量」做在
  构造那一刻）；非标量**整条拒发**并落一行 warning，不 `str()`——嵌套 dict 被 stringify 后照样是
  一行合法 JSON，只是内容变成「报销台账的完整 Python 表示」（定案 7）。**进程内不建聚合器**（定案 8）：
  把同因折成计数器就重新引入「丢 1 条」与「丢 400 条」同形，且重启即清零，计数是采集端的事。
  三个形状要记住：事件名写错**当场 `ValueError`**（那是调用点的 API 面，静默返回 False 会让新增的
  第六类事件一辈子不出现在日志里），而字段形状漂移**只拒发**（账已算出来，发不出去是发射器的问题）；
  保留键 `event` / `level` / `timestamp` 必须挡，因为 `log.info(name, event=...)` **不是覆盖而是崩**
  （实测 `TypeError: got multiple values for argument 'event'`）；structlog 被 `configure()` 之前默认
  阈值是 **WARNING**，`logger.info(...)` 会被静默丢弃，而本轮交付时**连 worker 入口脚本都还没有**
  （「谁去调 `setup_logging`」这件事无主）⇒ 自建一条 `wrap_logger` 链固定 INFO，但**共用**
  `LOG_JSON_RENDERER` 实例，否则两条链的
  `ensure_ascii` 口径分叉，同一条 grep 在两边命中不同。**那条「没有入口脚本」的债已在 P6 第一轮销账**
  （`processes/worker.py` 调 `setup_logging(settings.log_level)`），而 `wrap_logger` 这条链**照样留着**：
  它管的是没走进程入口的场合（测试、`tools/` 脚本、任何 import 了 observability 却没 configure 的
  进程），别因为「现在有入口了」就把它改回依赖全局 `configure()`。
- **事件字段名按「等于未来列名」设计，正文列除外**：`AnswerOutcome.column_values()` 含 `content`
  与带 `text` 的 `citations`，原样进日志就是未脱敏输出，所以 `answer` 事件的口径是「标量列同名，
  正文列换成读数」（`content_chars` / `citations_count`），并由哨兵串用例反证答案正文、引用正文、
  金额字面量都漏不出来（R3）。P6 落列时直接搬运，避免「日志口径与库口径两个真值」。
