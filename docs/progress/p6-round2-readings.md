# P6 第二轮 · 逐步读数（步 E ~ 步 L）

> 轮次表与「仍未验证」清单在同目录 `p6-round2.md`；这里只是按步的读数流水。
> 台账的写法与状态词：见 `docs/progress.md`。

---

## 步 E 的读数（2026-12-12）

- 基线从 4599 抬到 **`4636 passed / 4 skipped / 0 failed`**（82s）。新增分两批：步 E 主体 35 条
  （`tests/test_api_documents.py` 30 条、`tests/test_api_storage.py` 3 条、`tests/test_api_docs.py`
  从 12 条到 14 条），审查回合再补 2 条（重复身份头、`/healthz` 的配置源）。`make lint` /
  `make type`（156 个源文件）/ `ruff format --check` 干净。中途总数掉过 1，是拆文件拆丢的，
  见下面「步 E 的审查回合」——最终数以这一条为准。
- 语句覆盖率 TOTAL 99%（12189 条语句，missed 从 94 降到 89）。本轮碰到的模块逐个：
  `api/{deps,documents,health,identity,router,storage,whoami}.py`、`db/models/common.py`、
  `main.py`、`services/ingest/{intake,keys,states}.py` 全 **100%**。**`storage.py` 那个 100%
  是替身级的**——`open_client` / `close_client` 是被 patch 的，绿的只是「开一次、关一次、失败也关、注入时不碰」。
- **一条推翻先入判断的实测**：越界 `kb_id` 走的不是 404。`2**70` 在 SQLite 绑定参数期就抛
  `OverflowError: Python int too large to convert to SQLite INTEGER`（从 `cursor.execute`），
  不在 `AppError` 映射表里 ⇒ 用户侧 500。原判断「越界 id 只进 WHERE，查不到就是 404」漏掉了
  「到不了 WHERE 那一步」。修法是把上界与下界一起挡在 pydantic：数值取
  `db/models/common.py:BIGINT_SIGNED_MAX`（与 `BigIntPK` 同一列同一句话），`api/identity.py`
  原先那份 `_BIGINT_MAX` 局部常数改为共享同一个真值——漏一位的下场就是一个查不到原因的 500。
- **starlette 的原生 `max_body_size` 本轮不用，依据是实测的两种下场**（不是印象）：头诚实时
  `RequestBodyLimitResponder` 在第一个 `receive()` 就断、体不落盘（这点是好的），但它自己接住
  超限异常回 `text/plain` 的 `Content Too Large`；头谎报得小时异常从 `await request.form()`
  里冒出来，被内层 `ExceptionMiddleware` 转成 FastAPI 默认的 `{"detail": ...}`。**两种都不是
  统一信封**（规矩 20），调用方按 `error.code` 分支会拿到一个没有 code 的 413。要收进信封只能
  自建 ASGI 中间件，属后续轮；在那之前「别让这么多字节上磁盘」归网关。
- 十二项变异复验。**十项当场红**（M1 删预检 / M3 受理层提前 commit / M4 去重分支翻成 `False` /
  M5 去掉 `le=BIGINT_SIGNED_MAX` / M6 漏传 `declared_mime` / M7 文档形状表漏端点 / M8 摘掉
  `form_limits` / M9 上限改读进程级 `get_settings()` / M13 删掉 `finally` 里的 `close` /
  M14 把 `close` 挪到 `yield` 之后而无 `try`）。**两项一开始是绿的**，各自补了东西：
  - **M2（有界读换成整读 `file.file.read()`）→ 所有 413 用例全绿**。原因不是用例弱，是
    `read_capped_body` 的文案与错误码本就取自受理层那句 `require_within_upload_cap`（DRY 的
    代价），换成整读后响应逐字不变，变的只是「整份进内存」——它在 HTTP 面上不可观测。补
    `test_the_endpoint_wires_both_gates_on_one_cap`（直接看两道闸被调的次数、次序与 cap 同源），
    再跑 M2 → 红。有界读的**字节上界**仍由 `test_api_deps.py` 那条 `bytes_read` 断言守，
    两层加起来才是「机制 + 接线」。
  - **M11（`MAX_FORM_FIELDS` 从 2 抬到 1000）→ 全绿**：那两个形状常数是注释里的决心，
    没有用例接电。补 `test_extra_or_oversized_text_fields_are_refused_by_the_shape_gate`
    （字段太多、单字段太大各一发 400），再跑 → 红。
  - **M10（`file.filename or ""` 去掉回退）→ 用例全绿，但 `make type` 红**（`str | None` 递不进
    `str`）。它的守卫是**类型层**，不是用例——本文件此前那条注释写的「兜的是 `filename=""`
    那一支」是错的（`"" or ""` 仍是 `""`，让空串落 422 的是受理层的判空），已按实测改写成
    「类型收窄 + 万一 `None` 进来落 422 而非 500」。
- **一个只有写端点才会暴露的依赖错配**：`python-multipart` 此前**不是**本项目的直接依赖，它经
  `mcp`（← `langchain-mcp-adapters`）传递进来，而 MCP 那一轮至今未排期（`uv.lock` 里除了本项目
  新加的直接依赖，唯一的提供者仍只有 `mcp` 一处）。已提进 `pyproject.toml`，`uv lock` 只多两行、
  解析版本未变（0.0.34），提完后 `make sync` + 三道门禁重跑，基线数不变。「缺它」的形状本机重测过
  （假 import 钩子同时挡 `python_multipart` 与 `multipart`，fastapi 0.165.2）：`import fastapi`
  **不炸**；带 `File(...)` 的路由在**装饰期**抛 `RuntimeError: Form data requires
  "python-multipart" to be installed.`（`fastapi/dependencies/utils.py:142`
  `ensure_multipart_is_installed`），`import kb.main` 死在同一处 ⇒ 起进程装配 `kb.api.documents`
  当场失败。失败够响，所以这不是缺陷，是**依赖卫生**：直接用的东西必须是直接依赖（同 `lxml` 那条理由）。
- **上面那条的第一版陈述是错的，连错法一起记**（它错得通用）：我最初写「starlette 的
  `formparsers.py` 是模块级 `import python_multipart`，所以连 FastAPI 自己都进不来、整站起不来」。
  实际上 starlette 1.10.0 把那段 import 包在 `try/except ModuleNotFoundError` 里（先试
  `python_multipart`、退 `multipart`，两个都缺则把 `multipart = None` 交给后面），所以 `import
  fastapi` 从来不该炸。它之所以在我第一发探针里炸了：钩子抛的是**裸 `ImportError`**，而
  `ModuleNotFoundError` 才是它的子类——真缺包时解释器抛的一定是子类那个，于是那两个 `except`
  接得住、我造的接不住。**我用一个不存在的场景量出了「实测读数」。** 教训：拿 import 钩子模拟
  缺包必须抛对异常类型，否则量到的是自己捏的现场；「实测」两个字不能替探针的正确性背书。
- `docs/api.md` 的门禁从 12 条长到 14 条，补的两条都是写端点带进来的新盲区：**成功状态码**
  （此前只拍字段集，把 200 改成 201 文档不动也不红）与**两张错误码表不得共用一个码**
  （「今天不可达」那句依赖它）。另外 `_CALLS` 请求形状表的键集与运行时路由树同集——新增端点
  不补一发是**红**，不是静默跳过（M7 就是验这条，实测红在字段表那一条上）。

## 步 E 的审查回合（2026-12-12）

两个审查代理（`python-reviewer` / `security-reviewer`）跑本批未提交代码。**每条我自己复核过**——
两条不成立、一条是我自己写进文档的错误陈述，都记在下面，因为「reviewer 说了」不是修它的理由，
也不是不修的理由。

- **成立并修掉的三条**：
  - **重复身份头按「取第一条」放行**（security MEDIUM）。旧写法走 `Headers.get`，实测四发读数：
    单条 → 200；两条 → **200 且取第一条**（返回 `user_id: 3`）；一条逗号拼接 → 422；
    两条且第二条是垃圾 `zz` → **200**（第二条连合法性都不查）。风险不是看错计数而是**顶号**：
    网关若追加而不覆盖，客户端抢先塞一条就挑走身份，而 `POST /v1/documents` 把它写进
    `document.created_by` 与 `owner_dept_id`——归属伪造事后不可追。修法：`getlist` 量长度，
    >1 → 422，判据按**次数**不按「第一条能否解析」。先写 RED 用例
    `test_a_repeated_identity_header_is_refused_rather_than_first_wins`，首跑失败输出把漏洞
    （`user_id: 3`）钉在记录里；`docs/api.md` 的形状判据同步加「每个头只允许出现一次」。
  - **`/healthz` 读的是进程级缓存那份配置**（python MEDIUM）。`Depends(get_settings)` 与
    `create_app(settings=...)` 是两份东西：RED 用例构造「注入 `production`、缓存 `local`」，
    实测 `/healthz` 回 `local`。改成 `request.app.state.settings` 后，**HTTP 侧的 `get_settings()`
    调用点归零**（只剩 `main.create_app` 的默认值与 `processes/worker.py` 入口）。这条比
    「看板少一个准确字段」严重：`app_env` 是 `ValueError` 那条糖的唯一开关。
  - **文档里那条并发兜底是假的**（python HIGH，见 `p6-round2.md` 未验清单的改写）。
- **不成立的两条**：
  - 「multipart 的部件头没有上界，进闸前可以放大到几百 MB 内存」——**证伪**。
    `python_multipart/multipart.py:180 DEFAULT_MAX_HEADER_SIZE = 4096 + 128`（本机 0.0.34 直接读
    到的常量），手搭合法 multipart 体跑真端点的四发读数：正常形状 → 200（对象落住 1）；
    `filename` 3000 字符 → 422「文件名超过 512 字符」（我方受理层闸先到）；`filename` 200000
    字符 → **400 `http_error` "Invalid multipart data."**（仍在统一信封里）；单条部件头塞 5MB
    → 同 400。**未量的只剩**「一个部件带很多条头」的总量（每条 4KB 级、条数没看到上限），
    已写进 `rules/http-entry.md`。
  - 「`_upload_cap` 与端点各读一次 `app.state.settings` 是重复读」这条方向对但结论错——真正的
    问题不是重复而是**读了两遍同一个对象**（一次在函数体、一次在参数里），已收成一处派生。
- **顺手做的两条一行级修正**：`documents.py` 里 `request.app.state.settings` 读两遍 → 读一次、
  `_upload_cap(settings)` 只负责派生；`deps.reject_oversized_request` 的 docstring 写着
  「返回声明的字节数（用于日志）」而调用点把返回值丢了 → 改成实话，并补一句**不能**拿它与实读
  字节数比（声明值含 multipart 框架开销，两者本来就不等，比出来的差不是谎报——这条如果真去接
  就会造一条天天误报的日志）。
- **拆文件拆出的一次静默丢用例**：`tests/test_api_documents.py` 到 803 行（超 800 上限），拆成
  受理侧 209 行 / 拒收侧 469 行 + 夹具 `tests/documents_api_support.py` 191 行（沿用
  `acl_materialize_support.py` 的约定：跨模块引用的名字不带 `_` 前缀）。**第一版拆完少了 3 条**
  （两条 415、一条零字节 422），全量数从 4634 掉到 **4633** 才暴露——不是退出码红的，是数红的。
  规矩 24 说的「看 passed 数而不是看退出码」在这里以最少量的证据兑现了一次。补回后 **4636**。
- **审查提出但本轮不改的三条**（不是驳回，是排期与决策，逐条写在哪一层可以读到）：
  - **去重命中是一个存在性预言机**：`_find_duplicate` 命中时把 `document_id` / `version_id` /
    `status` 原样回给调用方，而调用方只被验过「这个库可写」，没被验过「这篇他读得到」。同库内
    按部门授权的文档，其存在性与状态就跨了 ACL 边界。**要改的是契约不是判据**（命中时改回中性
    的「已受理过，作业复用中」而不给 id），所以等查询侧端点带上同一个可见性判定一起做。
    **原先写「记在步 L」，步 L 不接它**（2026-12-13 的范围裁决只做 A 族 = 导入链真跑 + 读数，
    查询侧端点根本不在这一轮里）——改挂在「查询侧业务端点那一轮」，与 `acl_grant` 写端同批。
    **已销（2026-12-13 步 R）**：`_has_duplicate` 只答存在性、命中支四列回 `None`，判据未动。
    读数在 `docs/progress/p6-round3.md` 的「步 R 的读数」，**只到替身级**（真 MySQL 上未跑）。
  - **上传侧现在只有单次体积上限，没有配额**：`upload_max_bytes` 管一次多大，不管一个人一天多少、
    一个库占多少。配额要新列与新判定，属后台那一轮；速率限制则完全在网关，**本仓无证**。
  - **文件名不拦控制字符与 BIDI 覆盖符**（U+202E 之类）：落库前只判空与 512 宽度。界面欺骗
    （RTL 覆盖把 `exe.md` 显示成 `md.exe`）是展示层的事，判据要和渲染侧一起定，不然会拦掉
    合法文件名。

上面那条计数原本是「三」，审查当时还提了第四条（对象存储的失败消息把内部标识回给了客户端），
**它没有留在「不改」里**：步 E 之后单独一个提交收口，见下一节。

## 失败消息的分层收口（2026-12-12，步 E 之后单独一提交）

审查记账的那一条：`s3.py` 把 `bucket=` / `key=` 拼进 `UpstreamError` 的 **message**，而 message
原样进响应体（`errors.py:18` 的分工 + `:88` 的信封）。按 TDD 走：先 RED（17 条首跑全红，失败输出
把原话术钉在记录里：`RawIntegrityError('原文件摘要不符：记为 ccc…(64)，实算 84d8…(64)（key=…）')`
且 `.detail` 为 `None`），再改文案，最后补变异复验。

- **改了四处**：`s3.py`（新增 `object_coords`，`_classify` / `_translate` 拆成 action + coords 两段，
  四个动作全换）、`raw_store.py`、`ir_store.py`、`workers/runner.py`（新增 `_failure_text`）。
  前两个是泄漏点，后两个是**同族第二处**：`raw_store` / `ir_store` 在网关之上又拼了一遍文案，
  只改 `s3.py` 会漏在外面——这是本轮最值钱的一条发现，因为「已经修过一层」的错觉就在这里。
- **`runner.py` 那一半不是附带清理，是这件事的前提**：`_run_one` 原先写
  `last_error = f"{type(exc).__name__}: {exc}"`，而 `str(exc)` 就是 message。只清 message 会让
  worker 侧那一列退化成「对象存储失败」六个字——桶名、键、S3 码一处都没有，而它恰好是唯一不必登
  机器就能读到的故障现场。所以 `_failure_text` 折 detail 进去；不带 detail 的异常与空 detail
  **文本逐字不变**（两条用例钉），否则等于给全仓失败文本挂一个 ` detail=None` 尾巴，把所有按文本
  归类的看板和 grep 一起改写，收益为零。
- **HTTP 侧的出口本轮才第一次有用例守**：`errors.py:87` 那句 `logger.warning(..., detail=...)`
  此前语句覆盖是 100%（走过）但**零断言**，删掉它全仓不红。补了两条（`tests/test_app.py`）：
  有 detail 时日志里逐项对上 + 响应体里探针串看不见；无 detail 时**不多打一行**。
  按 recorder 断而不是 `caplog`——本仓 structlog 配的是 `PrintLoggerFactory`，caplog 恒空。
- **基线从 4636 抬到 `4659 passed / 4 skipped / 0 failed`**（新增 23 条：storage 侧 17 +
  worker 侧 4 + handler 侧 2）。`make lint` / `make type` / `ruff format` 全绿。
- **五条变异复验**（逐条只改一处、跑完立刻还原，还原后重跑 21 passed 作正对照）：
  M1 把 `bucket={bucket}` 拼回 put 的 action → 红 1 条；M2 删 `_failure_text` 的 detail 折叠 →
  红 2 条且另 2 条**仍绿**（那两条正是「文本不变」，红绿分布符合预期）；M3 把 `_classify` 的
  404 分支 detail 改成只留 `s3_code` → 红在 `KeyError`（证明 detail 断言不是只判非空）；
  M4/M5 分别把键拼回 `ir_store` 长度不符、`raw_store` 摘要不符的 message → 各红 1 条。
- **一次并发跑测的读数差**：编辑测试文件的同时后台 `make test` 报 4656，重跑 `-q` 得 4657
  （与 `--collect-only` 的 4636+21 相符）。没查根因，只记形状：**同一批代码的两个 passed 数不一致时，
  以重跑为准，且必须重跑**——规矩 24 的「看数量」在数量本身不稳时退化成噪声。教训是别把全量回归
  和编辑同一个文件并行。

## 步 F 的读数（2026-12-12）

- 基线从 4659 抬到 **`4705 passed / 4 skipped / 0 failed`**。新增 46 条拆得开：`test_migrations.py`
  18→25（+7）、`test_workers_claim.py` 124→128（+4）、`test_core_error_permanence.py` 16（新文件）、
  `test_workers_abandon.py` 19（新文件）。`make lint` / `make type`（156 个源文件，**本步没加源文件**）/
  `ruff format --check`（329 files）全绿。
- 按 TDD 走，RED 帧的四种红各说一件事，都留原话：
  - 模型加了 `REJECTED` 而迁移没跟上 → `AssertionError: 迁移与模型不一致（缺 1 条 / 多 1 条），示例：
    CREATE TABLE ingest_job (... status ENUM('pending',...`。**双流比对第一次就抓住了漏 0005**。
  - 折叠器不认新形状 → `AssertionError: 未识别的 ALTER TABLE 形状，折叠器需要扩展："ALTER TABLE
    ingest_job MODIFY status ENUM(...'rejected') NOT NULL"`。按 `kb-migration-change` 那条规矩，
    认不出的一律 `AssertionError` 而不是放过——放过就是让下一次真漂移以「多一条语句」的形式红。
  - `abandon` 未实现 → `ImportError: cannot import name 'abandon' from 'kb.workers.settle'`（整文件
    collect 期就死，19 条一条没跑）。
  - runner 还没分诊 → `AssertionError: assert [<JobStatus.P...G: 'pending'>] == [<JobStatus.R...:
    'rejected'>]`。永久失败在分诊接上之前是**退回 pending 重烧预算**，正是本步要消掉的行为。
- **MODIFY 形状只折迁移侧**（`test_folding_a_modify_replaces_the_definition_in_place` +
  `test_folding_of_modify_does_not_hide_a_spec_drift`）。两侧一起折等于拿迁移当真相源——那正是这条
  门禁要防的事，所以配套写了「改定义必红」的反例，另两条钉折叠器的边界：列名不存在、`MODIFY … FIRST`
  挪位置，两种都必须 `AssertionError` 而不是折个空。`0005` 原地改定义不追加列，所以列序那一维另用
  `test_ingest_job_column_order_is_pinned` 钉住模型侧声明序。
- **`rejected` 只能追加在 ENUM 末尾，这是物理契约不是风格**：MySQL 落库存的是序号，插到中间会让已有行
  的语义集体平移且不报错。`test_status_enum_only_grows_at_the_end` 钉这条，而它**是双流比对唯一的盲区**
  ——模型与迁移一致地把新值插到中间时，两侧 CREATE/MODIFY 逐字符仍然相等。这一条是**重跑过的**（第一版
  读数被缓存污染，见下）：清掉 `__pycache__` 后做「两侧一致地插到 `failed` 之后」这一发变异，实测
  `1 failed, 24 passed`，红的正是 `test_status_enum_only_grows_at_the_end` 一条，逐字比对全绿。
  `test_reverting_the_status_enum_lands_back_on_the_0001_definition` 管另一头：downgrade 要逐字符回到
  **0001 建出来的那一版**，不是「值差不多」。
- **一次变异复验的幻影读数，教训值得单列**：还原源文件后 `test_migrations.py` 仍报 2 条红，报错里的
  `status ENUM('pending','running','succeeded','failed','rejected','canceled')` 是**被缓存的旧类定义**
  ——`shutil.move` 换回了 `.py`，但 `__pycache__` 里的 `.pyc` 时间戳没失效。清 `find src tests -name
  __pycache__ -prune -exec rm -rf {} +` 后读数才对得上。结论：**变异复验必须在 clean cache 下做**，
  否则「红」与「绿」两个方向都可能是假的。同一批里还有一次假红：变异锚点写成 `'    FAILED = "failed"\n'`，
  命中的是另一个枚举类（`document_version.status` 一族也有 rejected），报「缺 2 条 / 多 2 条」——
  锚点必须限定在目标类内部（改成按 `class JobStatus(StrValueEnum):` 整段替换）。
- **永久标记的门禁是仓库级的，靠 `pkgutil` 全量导入撑开**（155 个模块无副作用可导入，实测）：
  `__subclasses__()` 只看得见已导入的类，手工清单会让「新写一个错误类没加进测试」静默通过。两发变异
  各 `2 failed, 14 passed`（闭合集合 + 逐类点名同时红）：把 `is_permanent = True` 挂到 `ConflictError`
  基类；以及把 `services/storage/s3.py:ObjectNotFoundError` 改挂永久族——**后者本文件没导入它**，
  仍然红，这就是「仓库级而非清单级」的兑现证据。
- 七发 `abandon` / 分诊变异，每发只改一处、全部命中预期用例：抄上 `attempts >= max_attempts` 闸门 →
  `test_abandon_lands_the_rejected_terminal_state`；写 `run_after` → `test_abandon_never_schedules_a_next_run`；
  按 `isinstance(exc, AppError)` 判死 → `test_run_once_still_requeues_on_a_retryable_app_error`；
  不校验持有者 → `test_a_non_holder_cannot_abandon`；清空租约列 →
  `test_the_lease_columns_stay_on_a_rejected_row_as_forensics`；不写 `finished_at` / 不落 `last_error` →
  同样红在 `test_abandon_lands_the_rejected_terminal_state`。**最后三条塌在同一条用例上**：那条一次断
  三个字段，红话只说「终态形状不对」而不说哪个字段——够用（都是同一族事实），但没做到「一字段一条红」，
  要更细的排查方向得把它拆成三条，记在这里而不是悄悄收下。
- **一处口径是写完后自查改掉的**：初稿断言 `abandon` 把 `run_after` 清成 NULL，与既有 `fail` 落终态
  「保留上次退避历史值」（`test_the_attempt_cap_boundary_is_a_pair`）冲突，等于偷偷开第三种清理策略。
  改成「**不新写也不清**」并写成双向用例（NULL 的行判死后仍 NULL；带旧值的行判死后旧值仍在），理由同时
  进 `settle.abandon` docstring 与 `rules/workers.md`。
- 事务配额表没动：`settle.py` 仍是 `(0, 0)`，所以 `abandon` 只能 `flush`，提交点照旧只有
  `runner.run_once` 两处。`tests/test_workers_claim.py` 里那两个显式状态列表是**手工**补 `REJECTED`
  的（结算族负命题不能用 `list(JobStatus)` 展开，否则 `RUNNING` 会把自己带进来，把正命题写成自相矛盾
  的负命题）；而 `test_renew_only_works_on_a_running_row` 用 `list(JobStatus)`，新值**自动**进负命题——
  两种形状相反是刻意的，各自注释里写了理由。
- `handlers.py` 那条记账**销账**（「409 一族今天照烧 `max_attempts`」），改写为「判死通道已在，但这两个
  handler 基本不走它」——它们抛的 409 是自愈合投影（等 `dispatch_acl_change` 补行），判死会把抖动变成工单。
- 语句覆盖率 TOTAL **99%**（12219 条，missed 仍是 89；新增 30 条语句零 miss）。本步碰到的源文件逐个
  100%：`workers/{settle,runner,handlers,__init__}.py`。`tests/test_health.py -q` 那次报 **7 warnings**，
  比 `-q` 全量的 2 条多——查了归属：全是 `ResourceWarning: unclosed database`（readiness 探针留的连接），
  **stash 到 HEAD 跑同一条命令仍报 7**，所以不是本步引入，是步 E 那批的既有尾巴（记下来是因为它只在
  带 `--cov` 时浮出来，容易被读成「这次改动搞出来的」）。

## 步 G 的读数（2026-12-12）

- 基线从 4705 抬到 **`4751 passed / 4 skipped / 0 failed`**，新增 46 条全在一个新文件
  `tests/test_workers_parse.py`（源文件数没变：`make type` 仍报 156 个）。
  `ruff check` / `ruff format --check`（330 files）/ `mypy` 全绿。
  `workers/handlers.py` 146 条语句 **100%**，TOTAL 仍是 **99% / missed 89**——与步 F 同一数，
  即新增语句零 miss 也没让既有尾巴变长（missed 那 89 条的归属清单未变）。
  时长记两个数：全量带 `--cov` **254s**，不带 **180s**（步 F 那批记的是带 cov 的 105s）。
  46 条新用例单独跑是 14.9s（约 0.32s/条，每条都要建一个文件 SQLite 库再 `create_all`）——
  **剩下那几十秒没归因**，本次跑之前还清过 `__pycache__`，所以这里不主张「时长没有回归」，
  只主张「4751 全绿」。步 H 若再涨一批同型用例，先回头看那个 `engine` 夹具能不能按模块共享。
- 按 TDD 走，RED 帧只有一种红：`ImportError: cannot import name 'build_parse_handler' from
  'kb.workers.handlers'`——整文件 collect 期就死，46 条一条没跑。这条记在这儿是因为它是
  「用例先于实现」的**存在证明**：三族用例里有两族的锚点（SET 列名名单、回读的两条 `reason`）
  只能从「我要断什么」倒推出来，先看实现就会照着实现的漏网形状写断言。
- **11 发变异全部被杀，零存活**（clean `__pycache__` 下逐发单点改 `handlers.py` 跑那 46 条；
  口径与逐发红话见 `.claude/rules/workers.md` 末节）：摘 status 谓词 1 红、摘 tenant 谓词 1 红、
  两条摘要互换 19 红、窄读去 `cast` 1 红、摘入口判定 3 红、`.values` 顺手推 status 20 红、
  摘回读两条否决 2 红、位置列只判 None 6 红、摘重解析痕 2 红、少写 `ir_bucket` 4 红、
  判档挪到读字节之后 5 红。**「窄读去 cast」那一发的红话正是
  `sqlalchemy/sql/sqltypes.py:1895: LookupError`**——规矩 11 在这一跳是承重的，不是装饰。
- **两处红话不够细，记下来而不是悄悄收下**：(a)「少写 `ir_bucket`」同时让桶名注入与摘要对账的
  三条跟着红——那几族其实都从「桶名与指纹自洽」这一个前提推，一发变异炸四条；(b)「摘掉两条回读
  否决」是一发改两个 `if`，各杀一条用例，但没有分别证「只摘其中一条」也红（两条各有独立用例，
  归属清楚，代价是能接受）。
- **一条口径是写完后自查改掉的**：初稿在 `_write_ir_columns` 的 docstring 里给 `type_coerce` 编了
  一句理由——「`cast` 在 MySQL 上会把列本身转成 CHAR 从而绕开索引」。这不是定案原文，是我造的。
  定案出处 `indexing/chunks.py:_require_readable_enums`：「要的是『别套 Enum 结果处理器』，不是
  『让数据库做一次类型转换』。后者在两种方言上是两串不同的 SQL。」已按原文改写，并把
  「SET 实际是八列（`updated_at` 由 `onupdate` 带入）」这条补进去——测试按名单认这八个，
  不写清就会有下一个人把它当「多写了一列」修掉。
- **并发那一维只用了两个诚实的杠杆**：谓词挡覆盖断的是**语句形状**（WHERE 里有状态列、` IN (`、
  `tenant_id`，绑定参数里出现入口集那几档）；两条回读否决靠 `moved_under_the_write` 在**同一连接、
  同一事务**里把行改成别的样子，注入点在 UPDATE 与回读之间——**窗口是真的，来源不是**。
  SQLite 的库级写锁让「第二条连接在 handler 跑期间提交」结构上跑不起来（实测等满 busy timeout 报
  `database is locked`，同上面心跳那一段的结论），所以这两条不许读成「并发已验」。
- 测试侧的五个坑（都会伪装成实现的 bug）：(1) 锚点 `statement.lstrip().upper().startswith(
  "UPDATE document_version")` 自相矛盾——`upper()` 之后比小写，永远不命中，红话是「期望恰有一条，
  实得 0」，因为断言里带了数量所以是红而不是假绿；(2) `"status IN" in statement` 不成立，
  `type_coerce` 渲染成 `CAST(status AS VARCHAR) IN (...)`，改断 WHERE 的三个成分而不是字面串；
  (3) SET 里冒出 `updated_at`，是 `TimestampMixin.onupdate`，单列成 `_AUTO_SET` 而不是把它并入
  七列名单（并进去就让「顺手多写一列」这个变异与它分不清）；(4) 重放用例算成 `4 == (2+1)`——
  一次跑本来就发 get + put，断言要写「put 次数 = puts+1 且零 delete」而不是总调用数；
  (5) 想让桩件在读取期抛错时我直接改了它的私有属性 `_fetch_error`，无先例且不诚实，改成构造期
  `fetch_error=` 注入缝（同 `test_storage_rustfs.py` 与 `_StubStorage` 既有形状）。
- **一处类型系统的事实**：`_read_raw_slot` 原先「过名单循环判 None」，mypy 报
  `int(row[2]) has incompatible type "int | None"`——循环里的守卫收窄不了 `row[i]`。改成逐列调用
  一个 PEP 695 泛型 helper `_require_present[T]`。两发 ruff 提示值得记：模块级 `TypeVar` 被判
  UP047（本仓 target py313），改成语法后又判 UP049「类型参数不许下划线前缀」——先例见
  `evaluation/metrics.py` 的 `Key`，同一个坑两条规则。
- `handlers.py` 涨到 695 行（house 建议 200–400，上限 800），`tests/test_workers_parse.py` 1155 行
  （既有 `test_workers_handlers.py` 1440 行，同量级）。**下一个 handler 落地时该拆**，拆缝已写进
  `rules/workers.md`；今天不拆是因为 `_require_id` / `_resolve_document` 两个共享件与事务配额表
  都按这个文件名钉着。

## 步 H 的读数（2026-12-12）

- 基线 **`4802 passed / 4 skipped / 0 failed`**，比步 G 记的 4751 多 51 条，分两段：工作区里先压了
  **+3**（下面那条「两处不属于步表的收口」），本步再 **+48**，全在一个新文件
  `tests/test_workers_chunk.py`（1353 行）。源文件数从 156 抬到 **160**（`make type` 报的数）——
  净增四个 `workers/hop_*.py` 而 `handlers.py` 本身不算新文件。`ruff check` / `ruff format`
  `ruff format` 扫 311 files（本步内两次共重排 2 个，末次全部 unchanged）/ `mypy` 160 文件全绿。
- 覆盖：`workers/hop_chunk.py` 82 条语句 **100%**，`workers/handlers.py` 23 条 **100%**，
  TOTAL 仍是 **99%**（12402 条，missed **88**，步 G 记的是 89）。少的那一条**没逐条归因**——
  `handlers.py` 拆成四份后语句总数变了（12219 → 12402），missed 的构成也随之挪动，
  这里只报数，不主张「某条尾巴被本步消掉了」。
- **时长这维出现一处对不上的读数，记下来**：本次全量带 `--cov` **76s**、不带 **63s**，
  而步 G 那节记的是 254s / 180s——同一个仓库同一台机器差三到四倍。唯一能确认的差别是本次**没有**
  清 `__pycache__`（步 G 明写清了）。所以这两个数只能当「本机本次、暖缓存」的读数用，
  **既不能读成性能改善，也不能读成上一轮记错了**。48 条新用例单独跑 6.29s（约 0.13s/条）。
- 步 G 留的那句「步 H 若再涨一批同型用例，先回头看那个 `engine` 夹具能不能按模块共享」——
  **本步没做，判据是实测而非省事**：0.13s/条（上一轮同型批次是 0.32s/条，冷缓存）说明每用例一个
  `tmp_path` 文件库 + `create_all` 没有随文件数放大成瓶颈；提到 conftest 共享会让「同模块用例共用
  一个库」变成默认，而本仓每个用例都要干净的租户 / 文档形状（`PRAGMA foreign_keys=ON` 也是 per-engine）。
  这条按「本轮不做，理由在此」结掉，不是遗留。
- 按 TDD 走（用例先落、实现后落，任务顺序即证据）。但**RED 帧的报错原文没留档**——本段会话被压缩过，
  首跑那屏输出我没有。步 G 那节能贴 `ImportError` 是当场抄下来的，这步抄不了，所以这里只主张
  「用例先于实现」，不主张「RED 只有一种红」。**缺证据就写成缺证据**，不补一句看起来像的。
- **16 发变异：首跑杀 15、存活 1；补断言后 16/16 全杀**（逐发单点改 `hop_chunk.py` 跑那 48 条，
  替换式不唯一即中止而不是静默跳过）：摘 status 谓词 1 红、摘档位回读 1 红、`is_active` 写 True 2 红、
  幂等键 attempt 写死第一轮 2 红、两支否决 reason 合并 1 红、内部自拼 `ChunkConfig()` 2 红、
  摘空计划闸 2 红、空计划顶用 `chunk_unstorable` 的码 2 红、快照计数改常量 1 红、两族留痕共用 reason
  1 红、推档目标改 `READY` 26 红、脏枚举不判 1 红、IR 四列少验 `ir_size_bytes` 1 红、
  留痕改 early-return 1 红、推档 UPDATE 顺手多写 `indexed_at` 1 红。
- **存活那一发是一条等价变异，处置值得单独记**：把 `_queue_embed` 挪到 `_advance_to_indexing` 之前，
  48 条全绿。原因不是用例弱，是**两种排法的提交后终态确实相同**——`runner.run_once` 在 handler 抛出时
  回滚整个 unit of work，那半条 EMBED 行本来就不会活到提交。所以这条不在「并发」排除之列（同事务内的
  先后不需要并发就能观察），补的是**否决支抛出时那一刻**的会话状态：两支否决用例各加一条
  `queued_embed_jobs(...) == []`。加它的理由不是「让变异死」，是它自己站得住——「这一跳没落成就不排
  下一跳」此前只由别处的回滚兜着，现在 handler 自己的顺序也保证它。附带挡到一种真形状：版本行已没了
  还排一个指向它的 EMBED。
- 三道**登记门禁**这次全炸了一遍，且红得对：新增 `ChunkNothingToIndexError` 后 `make test` 首跑
  3 failed——`docs/api.md` 错误码表缺行、`test_core_error_permanence._PERMANENT_BY_NAME` 名单不含它、
  「表里有码但没有可核对的 HTTP/类名列」。这三条正是「加一个错误类而漏写文档」的唯一防线：
  客户端拿到一个文档里没有的码，其行为与**压根没有这个码**逐字相同，所以漏写永远不会被投诉发现。
- 测试侧的六个坑（都会伪装成实现的 bug）：(1) 版本读回名单 `chunk_rows` 不含 `ir_object_key`，
  为它另起窄读 `stored_ir_key`——那张名单同时是「本跳不许碰的列」的对照表，把 IR 列并进去会让它
  说错事；(2) `ingest_job.last_error` 里搜不到 `chunk_nothing_to_index`，因为 `settle` 落的是
  `类名: message detail={...}`，改断类名 + note 码 `no_retrievable_chunks`（后者证明分块层的码
  真活到了账目里）；(3) note 痕一条都不发——`_REASON_NOTES` 里没有测试认的子串「留痕」，两族 reason
  的关键词要**既互斥又各自可 grep**，这条是文案改动打红结构断言的正例；(4) `Row.tuple()` 报
  `SADeprecationWarning`（全仓只有本文件在用），直接解包即可；(5) 一条断言写成恒真式
  （`A != x or A == y`），跑绿了而什么都没断——整条重写成 monkeypatch 版，这类只有 review 能抓，
  不会因为「用例数涨了」而暴露；(6) 批量替换脚本第 5 对未命中就 `raise SystemExit`，因为
  `write_text` 排在循环之后，**一个字节都没落盘**——那是侥幸的原子性不是设计，之后改成逐条 Edit。
- 两处**不属于步表**的收口在同一批工作区里：(a) `workers/handlers.py` 按「一跳一份」拆成
  `hop_{parse,embed,acl,chunk}.py`（`handlers.py` 695 → 172 行，正是步 G 末节承诺的那次拆），
  共享件实名 `require_filled` / `require_job_id` / `resolve_document_id` + `EXPECTED_CHUNKS_KEY`；
  (b) `services/indexing/chunks.py` 回填 `chunk_count` 处**信了 rowcount**（违 CLAUDE.md 规矩 12：
  MySQL 报改变数、SQLite 报匹配数），改成回读比数 + 两支不互顶的 reason，配套 +3 条用例。
  (b) 是本步能用「`chunk_count` 是第二条 UPDATE 且恰两条」这条断言的前提——不修它，那条断言断的是
  一个已知会误判的形状。
- 步 M 的**一半提前落在这一批里**了：新建 `.claude/rules/ingest.md`（97 行，含 CHUNK/EMBED 共用
  `INDEXING` 那条有损项「两侧都落了」的新读法）+ CLAUDE.md 的索引行 + README 那段。于是 M 记已交付，
  并新立一行 **M′** 装剩下的那半（步 D 欠的两道上限闸口径回填）。要说清的是**顺序本身没被记进流程**：
  步表 M 行排在最后，口径写在依赖它的代码之前落地，下轮照表施工会找不到它。另两处文档早于代码：
  README 与 CLAUDE.md 的「只装 EMBED / ACL_RECOMPUTE」两句是本轮新写的真话，但 `worker.py:266` 那张
  注册表（267 / 278 两格）一字未动，注册仍属步 K（**步 K 已于同日落地**，见下「步 K 的读数」）。

## 步 I 的读数（2026-12-13）

- 基线 **`4872 passed / 4 skipped / 0 failed`**（带 `--cov=src/kb` 全量 68s；skip 仍只那三条
  `RUN_INTEGRATION` 门控），比步 H 记的 4802 净增 **70** 条：`tests/test_ingest_activation.py` 48 +
  `tests/test_workers_index.py` 21 + `tests/test_mainline_lite.py` 1。`make lint` / `make fmt`
  （末次全部 unchanged）/ `make type` 干净。
- 覆盖：`services/ingest` 整包 **307 条语句 0 未命中 = 100%**（`--cov=kb.services.ingest`，
  **按包名**——`activation.py` 91/0、`errors.py` 6/0、`__init__.py` 7/0 三行都在这张表里），
  `workers/hop_index.py` 35/0 **100%**。全仓 TOTAL 仍是 **99%**（12536 条，missed **150**；
  步 H 记的是 12402 / 88）。**missed 涨了 62 条没逐条归因**：本步新增的两个文件是 0 未命中，
  涨的那一半只可能来自别处（候选是本批被改的 docstring 让语句行号重排），按规矩 24 只报数不指因。
- **18 发单点变异：首跑 16 杀 / 1 存活 / 1 假杀；两处修好后复跑 18/18 全杀，末次「存活: 无」**
  （逐发单点改 `activation.py` / `hop_index.py` 后跑 `tests/test_ingest_activation.py` +
  `tests/test_workers_index.py`，脚本 `/tmp/mut_index.py` 未入库，替换式不唯一或未命中即 `sys.exit`
  而不是静默跳过）。两发的处置要记，第二条比第一条更成问题：
  - **M15（指针那条 UPDATE 顺手多写 `status`）首跑 68 条全绿存活**，补
    `test_the_pointer_update_touches_no_other_document_column` 才杀（用例数因此从 68 涨到 69）。
    根因不是用例弱，是 `DocumentStatus` **没有对应的成员**，SQLite 上静默落一个枚举外的值而本机全绿——
    「窄读 + `cast`」那条口径（规矩 11）护住的是**读**侧，写侧的枚举越界在替身上根本没有形状。
    真 MySQL 8.4 上同一发是数据截断（1265）而非静默入库，**没量过**。
  - **M11（两族留痕共用一句话）首跑是「假杀」**：脚本打出 `KILLED  … ['1 error in 0.53s']`，
    因为它的判据是 `"1 failed" in stdout or returncode != 0`——**导入期 `NameError` 的退码是 2，
    被当成了命中**。成因是替换式把 `_REASON_REPLAY = _REASON_ROLLBACK` 排到了被引用常量之前。
    变异造成语法/导入炸**不能算杀**（那一条用例根本没跑）。改成语义替换（把 repl 的字面串换成
    rollback 那一句）后由 `test_the_three_trace_keywords_are_mutually_exclusive` 真红杀掉。
    **下一轮的脚本要把 `returncode != 0` 拆成「有 failed」与「collect error」两类**，否则这一族仍会假杀。
- 三道登记门禁各红一次，且是**当场取证**（今天在同一份工作区上重放，逐发红话）：
  - `docs/api.md` 漏那一行 → `test_the_documented_status_and_class_match_the_declaration` 红在
    `assert not ['active_version_conflict']`（:510 那条「漏登记」断言）。
  - `tests/test_core_error_permanence.py` 的 `_PERMANENT_BY_NAME` 漏那个类名 →
    `test_the_permanent_family_is_exactly_the_declared_membership` 红在
    `Extra items in the left set: 'ActiveVersionConflictError'`（:93），闭合集合按名字点名。
  - 把表里的 409 与类名改成别的声明的值 → 同一条用例红在 `assert 422 == 409`，红话把两侧实际值都打出来
    （`_DeclaredError(cls='ActiveVersionConflictError', status=409, ...)`）。**这是「码不许互相顶替」
    在文档面上的执行**：顶一个已存在的类名不会让门禁放过，因为它比的是声明处的真值。
  三发均已还原（`md5` 对拍过备份文件），还原后复跑全绿。
- 一条 Lite 端到端（`tests/test_mainline_lite.py::test_activating_a_version_is_what_makes_the_index_citable`）：
  真排队 → 真领取 → 真 handler 之后 MySQL 两列变了、**索引行逐字节不变**、同事务排出的那条
  ACL_RECOMPUTE 被领到并判 `ALREADY_CURRENT`、引用闸从「全部 `VERSION_INACTIVE` 摘掉」翻成「本版可引」。
  没走 `_ask` / ChatStub：`rerank_top_n` 截断叠上 Lite 的同分让「哪个版本活下来」不确定，所以复用同一次
  召回的 `hits` 直接调 `load_citations`——两次输入完全相同，只有 MySQL 变。
- **本步在文档面上炸出的四处假话**（都不是代码问题，是叙述过期，逐条已改）：
  (a) `docs/progress/p6-round2.md` 步表的 J 行「INDEX handler 接 `vectorize` 并落 READY / `indexed_at`」被
  `vectorize.py:_settle` 证伪——那两列 EMBED 早就写了，INDEX 缺的是 activation，J 行作废；
  (b) `docs/api.md` 把 `dispatch_acl_change` 的首个调用方归给「授权写端（`acl_grant`）」，本步落地后
  是 `hop_index.py`；(c) 我自己写进 `workers/handlers.py` 的「五个 hop 都没注册」是**新造的假话**，
  读 `processes/worker.py:build_handlers` 才纠正成「三份未注册（EMBED / ACL_RECOMPUTE 已装）」——
  **注册数与 handler 数是两个数**，这个混淆已散到 CLAUDE.md / README / 三份 rules，全部一起改；
  (d) `tests/test_api_docs.py` 的 docstring 还写着 2026-12-11 的「import 图里只见 15 / 33」，
  而门禁侧的 AST 数已涨到 37。
  收尾复扫（按「零生产调用方 / 都没注册 / 两个 handler」这类**计数句**全仓 grep）又抓到四处，
  其中前两条是本轮自己写进去的：(e) `activation.py` 口径 1 原写「`materialize_document_acl`
  零生产调用方」——不成立，`workers/hop_acl.py:85` 一直在调它，而 ACL_RECOMPUTE 是**已注册**的那两格
  之一；主体集为空的真成因是「没人派发那条 job」，改写完顺带把这条链的断点指对；
  (f) `dispatch.py` 同一句「真实边界因此更窄也更可守：」被脚本替换重复了一次（脚本按整段替换，
  新旧文本都含该句）；(g) `hop_parse.py` 的「四条硬口径与另两个 handler 完全相同」→ 另四份
  （五份 hop 之后这句话的基数变了，而它不在任何用例里）；(h) README 的「四个未领 kind 的注册」
  收成「三个的注册 + `REINDEX_ALL` 的 handler」——四个 kind 里有一个压根没有 handler，
  混在一起说会让人以为步 K 只是加四行字典项。
- 顺带把一个**长期只被断言、没被量过**的说法量了：`_declared_errors()` 与 `__subclasses__()` 的差
  （「盲区」）。临时插件（`/tmp/probe_subclasses.py`，`pytest_sessionfinish` 里对拍，未入库）在同一份
  门禁文件上按两种测试选择各跑一次：**只跑 `tests/test_api_docs.py` → AST 37 / 可见 29 / 盲区 8**
  （`chunk_*` 四条、`tool_*` 两条、`vector_write_state`、`generation_unavailable`）；**带上
  `tests/test_core_error_permanence.py`（它按 `pkgutil` 全量导入）→ 37 / 37 / 盲区 0**。
  所以「盲区有多大」不是代码属性而是**测试选择属性**——这条已写进 `docs/api.md` 的门禁段与
  `tests/test_api_docs.py` 的 docstring，替掉那个随挂载变化的旧数。本步的新码恰好落在可见侧
  （`kb.main` 一路 import 到 `services/ingest/errors.py`），**它没漏是运气不是设计**，步 H 那个
  `chunk_nothing_to_index` 在盲区侧。

## 步 K 的读数（2026-12-13）

一句话：注册表从两格到五格，三条排点补齐，导入链第一次在**生产装配**下从上传的字节跑到引用闸放行。
全部只到替身级——真 MySQL / 真 RustFS / 真 Milvus 服务端上仍是零读数。

### 交付面（文件级）

- 排点三条：`workers/hop_embed.py` 新增 `_queue_index`（结算成功之后、留痕之前）、
  `workers/hop_parse.py` 新增 `_queue_chunk`（写 IR 七列之后）、`services/ingest/intake.py` 与 PARSE
  同事务 `dispatch_acl_change(DOCUMENT_LEVEL_CHANGED, batch="intake:{version_id}")`。第三条是实施中
  新发现的缺口（`docs/progress/p6-round2.md` 步表的 K 行明写「补上排 CHUNK / INDEX 的那几行」，计划一度把
  CHUNK 那一行当成步 H 已落）——少了它整条链在 EMBED 那一跳 409 退避到烧满 `max_attempts`。
- 注册表：`processes/worker.py:build_handlers` 新增 keyword-only 的 `store` / `bucket`
  （`bucket` 取 `Connections.store_bucket`，**不是** `settings.s3_bucket`），`main()` 传
  `conns.store_client` / `conns.store_bucket`——这两个字段自步 D 起零读者，等的就是这一步。
- 新用例：`tests/test_job_chain_closed.py`（599 行 / 12 条，链路闭合守卫）+
  `tests/test_mainline_lite.py` 追加一条**以生产注册表为被测对象**的全链。

### 门禁与基线

- `uv run pytest -q`：**4908 passed / 4 skipped / 2 warnings，58.87s**。步 I 基线 4872 passed /
  4 skipped ⇒ 本步**净增 36 条**。skip 仍是那三条门控（`tests/server_gate.py:52` 两条 +
  `test_storage_rustfs.py` + `test_workers_claim_mysql.py`），无新增 skip——规矩 24，看 passed 数。
- `make lint` All checks passed；`make fmt` 重排 1 个文件（本轮新写的守卫）后 `ruff check --fix` 全绿；
  `make type` Success, no issues found in 163 source files。
- 覆盖率按**包名**量（`--cov=kb.services.ingest --cov=kb.workers --cov=kb.processes`）：
  TOTAL 1509 stmt / 2 miss = **99%**。改动面逐文件：`intake.py`、`hop_embed.py`、`hop_parse.py`、
  `dispatch.py` 各 **100%**；`worker.py` 99% 的唯一缺口是文件末尾 `if __name__ == "__main__"` 里那句
  `raise SystemExit(main())`（`git show HEAD` 可查，步 I 之前就在），`queue.py` 99% 缺的是
  `if job in session:` 的假支，本步未碰那个文件。

### 守卫用例的自检注入（当日五次，2026-12-13 本机，`uv run pytest tests/test_job_chain_closed.py -q`）

守卫不自检就只是装饰。逐支注入的结果：

| 注入 | 结果 | 红在哪 |
|---|---|---|
| 删 `hop_parse` 的 `_queue_chunk(...)` 调用行、**留着函数定义** | 3 failed / 9 passed | `test_every_registered_kind_has_a_producer`、表对拍、`test_no_enqueue_site_hangs_off_the_call_graph` |
| 注掉注册表的 `JobKind.INDEX` 一格 | 5 failed / 7 passed | 上面三支 + `test_every_job_kind_is_either_registered_or_exempt` + `test_the_probe_actually_reads_the_tree` |
| `_queue_index` 的 `kind=JobKind.INDEX` 串成 `CHUNK` | 2 failed / 10 passed | 表对拍的报话正是「chunk 的排点文件集与表不符：实测 [hop_embed, hop_parse] vs 表 [hop_parse]」 |
| 造一处非字面量排点（`kind` 取变量 + 在 `accept_upload` 里塞个 `_ghost`） | 3 failed / 9 passed | 含 `test_the_only_non_literal_enqueue_is_in_dispatch` |
| 把探针根集从「调用图可达」放宽成「整个模块」 | **7 条全绿** | 这一支不是红，是**反证**：根集收窄才让第一支（定义了却没人调）有形状可红 |

「注掉一格注册」另测了两个面（分文件跑）：`tests/test_process_worker.py` 8 failed / 42 passed
（`EXPECTED_UNCLAIMED` 与注册表键集两组），`tests/test_mainline_lite.py` 1 failed——红在入口那句
`set(handlers) == 五格`，而不是红在链路里。**UNCLAIMED 与守卫双红**这件事是被量出来的，不是推的。

### Lite 全链一条的实测读数

`tests/test_mainline_lite.py::test_the_registered_chain_carries_uploaded_bytes_to_a_citable_version`。
入口 `accept_upload`，装配只顶掉 `BailianEmbedder` 与 `embedding_spec_from_settings` 两处上游，
handler 表来自 `processes/worker.py:build_handlers` 本体，六轮 `run_once`：

| 轮 | 领到的 kind | 版本档位 |
|---|---|---|
| 1 | PARSE | parsing |
| 2 | ACL_RECOMPUTE | parsing |
| 3 | CHUNK | indexing |
| 4 | EMBED | ready |
| 5 | INDEX | ready |
| 6 | ACL_RECOMPUTE | ready |

- **第二轮是 ACL 而不是 CHUNK**：受理同事务排的 ACL 那条 id 比 PARSE 大，PARSE 自己排的 CHUNK id
  又比 ACL 大，而领取谓词是 `(run_after ASC, id ASC)`（`workers/claim.py:172`）。这句话此前只写在
  `.claude/rules/ingest.md` 里，今天是第一次被跑出来。
- 留痕恰一条，`outcome=nothing_indexed`（第二轮那跳 ACL 跑在 EMBED 之前，索引里一行都没有）——
  **它是预期而不是噪声**，所以断言写的是「只有这一条且 reason 是那一族」，不是「零 drift」。
- 账本：`embed_batch` 2 条 == `embed_log`（实测 6 块 / `BATCH_SIZE=3` ⇒ `['embed:3', 'embed:3']`）；
  `acl_sync` 恰 2 条（受理派发那条空索引，激活派发那条已对齐、幂等空转）。注册表不接 `sinks`
  这两串都是零。
- 落点：`DocumentVersion.is_active=True` 且 `document.current_version_id` 指向本版；索引行的
  `is_active` 与主体集都非空；作者召得回；`load_citations` 的 `dropped` 为空——步 I 之前这一格
  永远停在 `VERSION_INACTIVE`。
- 两处**刻意保留的不一致**才是这条用例有用的原因：Lite 集合按 `DIM=4` 建，而
  `Settings._validate_embedding_dim` 只收 {256, …, 2560}。注册表若绕开 `spec` 去重读
  `settings.embedding_*`，EMBED 会在烧第一颗 embedding 之前以 `ValidationError` 死掉
  （`vectorize.py` 口径 2），红落在本用例而不是 `test_process_worker.py` 的 kwargs 表上。
- 一条不显然的实测：**drift 那个 sink 绑的是 `worker.logger` 模块级全局，不是注入的 `event_logger`**，
  所以收全链的 drift 要顶两处（`monkeypatch.setattr(worker, "logger", ledger)` 与
  `build_sinks(event_logger=...)`）。首版只顶了注入那处，drift 全落进真 logger，表现是「断言那唯一
  一条 drift」拿到空表。`core/logging.py` 是 `PrintLoggerFactory`，caplog 在本仓恒空。

### 变异复验（13 发，0 存活）

脚本 `/tmp/mutate_k.py`（一次性，未入库）。判据按上一轮记的债拆成两类：**`N failed` 才算杀掉，
`collect/import error` 单独记**——步 I 的 M11 就是把退码 2 当成了命中。每发跑完 md5 对拍还原。

| 发 | 改动面 | 红数 | 抓到它的用例 |
|---|---|---|---|
| M01 | INDEX 键的轮次段写死第一轮 | 1 | `test_the_activation_key_follows_the_attempt_count` |
| M02 | 排点挪到 `vectorize_version` 之前 | 4 | 含 `test_a_refused_vector_write_queues_no_index_job` |
| M03 | 排出的 INDEX 带上块数快照 | 1 | `test_the_queued_activation_job_carries_no_snapshot` |
| M04 | 受理的派发挪出 `try:`（补偿边界失效） | 15 | 含 `test_a_dispatch_failure_after_the_object_lands_removes_the_object` |
| M05 | `batch` 换成不可复算的随机串 | 2 | `test_the_batch_segment_is_the_version_id_not_a_random_token` |
| M06 | 注册表的 `bucket` 改取 `settings.s3_bucket` | 1 | `test_the_bucket_handed_to_parse_is_the_connection_bucket_not_the_setting` |
| M07 | 注册表少给一格 | 13 | 守卫 5 + 进程入口 8 + Lite 1 |
| M08 | INDEX 的幂等键串到 CHUNK 档 | 3 | 含全链那条——串档在链路层面也可见 |
| M09 | 豁免集吃进「注册 ⇒ 有生产者」那一向 | 2 | `test_every_job_kind_is_either_registered_or_exempt`、`test_the_exempted_kinds_are_fully_unwired` |
| M10 | 受理派发改用 `VERSION_ACTIVATED` | 2 | `test_intake_queues_the_content_hop_and_the_principal_hop` 一族 |
| M11 | 删掉 PARSE 的排点 | 7 | PARSE 6 + Lite 全链 1（守卫另红 3） |
| M12 | PARSE 排点挪到写 IR 七列之前 | 3 | `test_the_chunk_hop_is_queued_after_the_ir_columns_land`、`test_a_refused_write_back_queues_no_chunk_job` |
| M13 | 受理干脆不派发主体集（回到只排 PARSE） | 17 | intake 10 + API 4 + Lite 1 + **守卫 2** |

M13 里守卫那一红是意外之得：`test_the_dispatch_call_sites_are_exactly_two` 把派发调用点钉成
「恰好两处、逐文件具名」，所以删掉受理那一发不只让 `counts()` 红，链路口径那一层也红。

**没有门禁盯着的一处**：`docs/api.md` 那句「受理成功提交的是四行」是散文，不在
`tests/test_api_docs.py` 的对拍面里（它比的是运行时路由树、依赖树、响应键集、状态码、AST 错误码），
所以 `make test` 全绿**不代表**那句话与代码一致——它是人审项。本步的措辞是从
`test_ingest_intake.py` 与 `test_api_documents.py` 的 `counts()` 反推的，两处都是真跑出来的数。
**步 L 给这句话补了真库计数**（`test_mainline_stack_server.py` 在真 MySQL 8.4 上回读受理落下的
`document` + `document_version` + 两条 `ingest_job`，共四行），但**门禁属性一字未改**：对拍的还是
只有 SQLite 那两处 `counts()`，真库那条受四样前置门控、默认 skip。「人审项」没有变成「门禁项」。

### 上线前动作（本步新立，属运维不属代码）

`make worker` 一启动就会吃历史 pending：注册表两格时，`eval_seed` 灌下的与隔离栈残留的
PARSE / CHUNK / INDEX 行只是在库里烂掉，五格之后它们可领，且 PARSE / CHUNK 会真去对象存储取原件。
**跑之前先清点 `ingest_job`**（按 `kind` + `status` 数一遍 pending）。入口刻意不提供「只跑某一类
kind」的旗标——那会让 `claim_next_jobs` 的谓词变成第二个真值源，理由写在
`src/kb/processes/worker.py` 的模块 docstring 里。

## 步 L 的读数（2026-12-13）

这一节把上面攒的六条「属步 L」的欠账逐条换成读数。读之前先看**范围裁决**，否则会把「没跑」读成
「跑了没量」：

- **A 族 = 整链真跑 + 读数，B 族整族排除**（用户拍板，不再讨论）：两个常驻 worker 并跑、PARSE/CHUNK
  真并发、租约易主 + 心跳、并发上传去重竞态、multipart 并发开销——`p6-round2.md` 的「本轮仍未验证的」里这三条
  并发欠账因此**原样留着**，只标注归属。
- **真 Milvus standalone 进本步**，EMBED 用**真百炼 embedding**（不 stub），链路终点是
  `load_citations`：重排与生成模型都不烧，所以召回结果上 `degraded` 恒含 `RERANK_UNAVAILABLE`
  （见下面 L1 那条断言的取舍）。
- 交付形状两件都做：门控 pytest 用例 + 本节读数。另加一次**不进用例**的一次性真进程跑（L1b），
  因为「常驻 worker 的启动/退出账」与「真 standalone 下的 readiness 毫秒」在生产进程里才有读数。

### L0 起栈：两个 make 目标，四件真依赖第一次同场

`make up-local-stack` / `make down-local-stack`，两个 compose project（`<prefix>` 跑
`docker-compose.yml` + mirror override，`<prefix>-srv` 跑 `docker/milvus.yml`），**不是**合并编排。
六个容器全 `Up (healthy)`：`kbstepl-mysql`(13326) / `kbstepl-redis`(16386) / `kbstepl-rustfs`
(19010 应用桶) / `kbstepl-srv-{etcd,rustfs,standalone-1}`(19530/9091，srv 自己那套 RustFS 在 9002)。
`healthy` 不算依赖能用，各打了一发真探针（MySQL `8.4.13`、新卷 `kb` 库 0 张表、宿主侧 `pymysql`
连得上而应用账号读 `mysql.user` 被拒 1142；RustFS `/health` 200 而 `/` 403、新卷只有 `.rustfs*`
两个内部目录；Milvus `:9091/healthz` 200、`pymilvus.list_collections()` 回空）。
并跑冲突面**不对称**是这一步最贵的读数：端口写死撞了当场 `port is already allocated` 退 125，
网络名写死撞了**只 warn、退 0、容器照建且真挂进别人的网络**——不报错那一种才是隔离栈的隐患。
细节与「最终拆栈炸出的两条」（down 也要插值凭据、down 不透传 `KB_MILVUS_*` 旋钮会留一枚网络）
见 `.claude/rules/environment.md` 的隔离栈一节。

### L3 迁移侧真库复核（独立库 `kb_mig_probe`，用完即弃，已 drop）

- 空库 `alembic upgrade head` 真跑 0001→**0005** → `alembic check` 干净 → `information_schema`
  两口径计数：**22 表 / 262 列**（2026-12-11 那次是 261，差的正是 0004 的
  `qa_message.degraded_codes`），中文列注释往返一致。
- **0005 首稿那句被 8.4.13 推翻**：ENUM 末尾追加连 `ALGORITHM=INSTANT` 都接受（不是「INSTANT 不行」），
  `INPLACE, LOCK=NONE` 同样通过，且 `innodb_tables.table_id` 两种算法都不变（确实没复制表）；
  插到中间则 `INPLACE` 被拒（1846 `Cannot change column type INPLACE`），只有 `COPY` 过而
  table_id 1140 → 1141。**规矩一条不改**（书写序仍是物理契约、仍只许末尾追加），改的是它便宜的程度。
- downgrade 两侧都量了：有 `rejected` 行时 `downgrade 0004` 退 **1265 `Data truncated for column
  'status'`**，失败后版本戳仍停在 0005、那行原样还在（DDL 非事务而 stamp 是 DML，所以「半途降级」
  这条担心不成立）；改回 `failed` 后 `downgrade base` 在**有数据的库**上通过，0004 担心的 1553 没触发。
  0004 的 1364 也按两侧量了（省掉 `degraded_codes` 的裸 INSERT → 1364；补上 → 写入并原样读回），
  判据补一条：**1364 按表内列序报第一个缺默认值的列**。
- 量具自身的坑：判 ALTER 是否重建表不能用 `information_schema.tables.CREATE_TIME`（秒粒度，探针
  落在同一秒时恒得「未变」，把对照组一起洗掉——第一次的量就是这么废掉的），要读
  `innodb_tables.table_id`，而 `kb` 账号读它被拒 1142，得走 root。
- **只改注释，不碰 upgrade/downgrade 的语句**；`tests/test_migrations.py` 离线双流对拍复跑证明
  DDL 没漂。读数回填进 `migrations/versions/0004_*.py`、`0005_*.py` 的 docstring 与
  `.claude/rules/migrations.md`。

### L2 门控泛化（L1 的硬前置）

`tests/server_gate.py:module_gate` 从「只判 `milvus_uri`」泛化成四样前置，走**可选 kwarg** 而不是
新造复合门：`None`（省略）与空串不是一回事——前者说「这项不是本模块的前置」，后者说「这是前置且
没配」。于是两个既有调用点一字不改（`test_consistency_window_server.py` /
`test_index_reconcile_server.py` 仍 2 skipped，理由仍是默认话术），新文件一次把四样判全。
**语义分层钉成了用例**：门控只判「配了没有」，绝不判「连得上没有」——四样全给「明显连不上」的值
仍然放行，import 白名单 == `{__future__, pytest}` 且不碰 `os.environ`。不写死这条，下一次有人嫌
「栈没起却跑出一堆连接错」难看就把探活塞进门控，「栈坏了」会在摘要里长成「这一轮没跑」。
`tests/test_server_gate.py` 32 passed（TDD：改判据前先写，红时 15 failed / 17 passed）。

### L1 真栈读数（`tests/test_mainline_stack_server.py`，三次全绿）

跑法（凭据一次性生成、只进进程环境，全程不读 `.env`）：
`RUN_INTEGRATION=1 MYSQL_PORT=13326 S3_ENDPOINT=127.0.0.1:19010 MILVUS_URI=http://127.0.0.1:19530
uv run pytest tests/test_mainline_stack_server.py -q --no-cov -rs -s` → **4 passed in 10.70s**
（另两次 11.43s / 14.89s）。

1. **库是迁移建的那一套**：`@@version` 8. / 22 表 / 262 列 / `alembic_version` = 0005 /
   `ingest_job.status` 的 `column_type` 逐字钉六值
   `enum('pending','running','succeeded','failed','canceled','rejected')`——**顺序也是契约**。
2. **领取序与档位序，与 Lite 那张表逐字相同**：`parse → acl_recompute → chunk → embed → index →
   acl_recompute`，档位 `parsing / parsing / indexing / ready / ready / ready`。计划里点名「MySQL 的
   autoinc 与真 RPC 可能让交错不同」，量出来是**没变**——这条是风险结案，不是没量。整链墙钟
   1.67~2.24s（**`drain` 只推业务时钟，不含用例里 `session.commit()` 等墙钟**，这个更正已写进
   `.claude/rules/ingest.md`）。
3. **`rejected` 第一次落真库**：两份真上传的坏件（一份只有标题的 `.md` → `chunk_nothing_to_index`；
   一份声明 docx 而内层坏了 → PARSE 永久码），两行回库读回 `status = rejected`、`finished_at` 非空、
   **`run_after IS NULL`**（`abandon` 不推退避）、`attempts = 1`（真值不是占位），空队后再领一轮
   **领不到**、pending = 0。对拍的是 `{(kind, 异常类名, code)}` 集合。
4. **`ir_size_bytes` 三方对齐**：库里 2053 / 真对象 2053 / 纯函数重算 2053 字节。计划里写的「重放一次
   PARSE」做不到——版本已停在 `ready`，PARSE 入口集必然 409——**降级成解析器确定性重算两次**，
   证的东西少了一点（证的是「同一份 IR 两次算出同样字节」，不是「handler 重放幂等」），这条按原话记。
5. **multipart 框架开销 = 请求体 1456 − 正文 1183 = 273 字节**，恒 < 1MiB 余量那条成立。
6. **真 embedding**：11 块 / 批大小 2 ⇒ 真 `embed_batch` 恰好 6 行（`attempt=1`、`waited_ms=0`，
   零重试），声明维度 1024 = 真回向量长度；`POST /v1/documents` 真耗时 18.9~55.1ms。
7. **规矩 13 第一次在链路上（而不是探针里）成立**：索引侧显式 `Strong` 读回 11 行且与 MySQL 是
   **同一批** `chunk_id`，`is_active` 全 True、`principals` 非空、`acl_version > 0`；作者召得回、
   局外人召回空、`acl_dropped = 0`；`load_citations` 一条不摘。
   那条召回断言的取舍写在用例里：`degraded` 断的是**恰等于** `(RERANK_UNAVAILABLE,)` 而不是空集
   （`reranker=None` 是本步的范围决定，规矩 7 要的是它**报得出来**；断成 `()` 会红在一条本来正确的
   行为上，整个不看则是放行静默），用精确等号是为了多出任何一个码都红。
8. **受理侧那条 ACL 必然空转一次**：首发 `acl_sync outcome=nothing_indexed` + WARNING `job_drift`
   （新文档导入的预期形状，不是故障），INDEX 之后那一发才是 `already_current` / `skipped_current=11`。
9. **越界 `kb_id`** 直调受理层（端点侧被 pydantic 挡着，永远量不到）：真 MySQL 上既不是 1406 也不是
   1264，而是 `NotFoundError / 知识库不存在`，`document` 一行没多。
10. **`api/storage.py` 第一次跑在真客户端上**：HTTP 夹具**刻意不注入 `object_storage`**，请求期
    真开真关；真 POST 200 之后同进程里的后续作业仍打得通桶 ⇒ `finally` 里那句 `close_client`
    关的是请求自己那个客户端，没碰 worker 从装配根拿的那一份。**默认路径上它仍是替身级**，
    别把这条读成覆盖率涨了。
11. **一条诚实的返工记录**：`assert status == JobStatus.REJECTED.value` 与
    `assert finished_at is not None` 在一次编辑中被误删，于是那次的「判死支通过」根本没有断
    `rejected` 落进真库的列——内存里的 `settled_as` 证明不了列上写住了。已恢复并写进注释。
    这是「绿的程度取决于断言在不在」的现场，按规矩 24 如实记，不当作无关紧要的返工。

### L1b 真进程跑（不进用例，计划里点名的一次性读数）

同一套栈上真起两个生产进程：`uvicorn`（`create_app` 生产装配）+ `python -m kb.processes.worker
--max-rounds 8`。`factories` 灌一次性 tenant 13 / kb 9 / dept 16 / user 16，真 multipart 上传一份
真 `.md` → `POST /v1/documents` **200 in 124.5ms**（document 13 / version 13 / job 45）→ 真 worker
在**生产集合名 `kb_chunks`** 上建集合并写入 6 行。终态回读：version `ready`、`is_active=1`、
`document.current_version_id=13`、6 chunks、六条 job 全 `succeeded`。

- `worker_starting{heartbeat:false, max_rounds:8}` 与
  `worker_stopped{rounds:8, claimed:6, succeeded:6, failed:0, reclaimed:0, aborted:0,
  stop_reason:"rounds_exhausted"}`——两行账第一次在真栈上出，退码 0，墙钟 13.27s。
- **`## UNCLAIMED JOB KINDS (1) - reindex_all`** 在启动与退出各打印一块，与步 K 的替身级读数一致；
  六个 job kind 里只有 `REINDEX_ALL` 既无 handler 也无生产者，这一行从此长期在场。
- **`/readyz` 在真 standalone 上重量过了**：首访 **63ms**、稳态 **3.4~6.0ms**，响应体逐字仍是
  `{"mysql":"ok","milvus":"absent"}`。P6 第一轮那个 **506.4ms 是 Lite 的数**，不能当成本基线搬走
  ——「大头是每请求新建 Lite 客户端」只对 Lite 成立：真服务端也每请求现开现关（定案 9 不变），
  但那份成本是几次 TCP 握手，不是加载 faiss 与起一个本地进程。同轮 `/healthz` 首访 4.75ms、
  稳态约 0.9ms（不碰依赖，那就是进程自己的信封开销）。`absent` 那一路第一次在真服务端上有读数。
- 跑完做完整清理：删 tenant 13 的全部行、`drop_collection("kb_chunks")`、杀两个进程；复核后
  真库业务表回到 0 行（22 表仍在，库不删）、`list_collections()` 回 `[]`。

### 门禁与基线

- 默认门禁 `uv run pytest -q` → **4925 passed / 5 skipped / 2 warnings in 60.02s**。
  **skip 从 4 变 5 是本轮新文件按 module 级 skip——这是有意的静默**，按规矩 24 逐条点名（`-rs`）：
  `[2] tests/server_gate.py:109`（consistency + reconcile，默认话术）、`[1] tests/server_gate.py:109`
  （整链，自定义 `skip_reason` 把四样前置写全——`skip_reason` 这个参数的第一个调用方）、
  `test_storage_rustfs.py:95` ×1、`test_workers_claim_mysql.py:74` ×1。集合与上一轮无新增。
- `make lint` / `make fmt` / `make type` 全绿（mypy 163 source files）。整链文件默认 skip，故
  **不适用覆盖率主张**（`--cov` 在默认路径上量的是一条跳过的用例）。
- `tests/test_server_gate.py` + `tests/test_api_docs.py` 复跑 46 passed。

### 两次反证（不反证就等于没验门控）

1. 旗标在而 `MILVUS_URI` 空 → **退码 2 + `Interrupted` + 输出里没有 `skipped`**（既有子进程锚点，
   四样前置下重跑仍成立）。
2. 四样配置齐备、**故意停掉 RustFS** → `1 passed, 3 errors`，红话落在 `ensure_bucket` 的
   `ConnectionRefusedError`（**栈坏了就真红**，不是 skip，也不是断言错）。

### teardown 复核

主栈三件（`kb-mysql` / `kb-redis` / `kb-rustfs`）仍 `Up (healthy)`、`biz_km_*` 三枚卷原样、
别的 worktree 那套 `kbrj-*` 三件与 `kbrj_*` 三枚卷一字未动；隔离栈六件容器与六枚卷
（`kbstepl_*` / `kbstepl-srv_*`）全部清掉；`kb_mig_probe` 已 drop。**残留一枚网络 `kbstepl`
需手工删**（`down-local-stack` 不透传 up 侧的 `KB_MILVUS_NETWORK`），根因与处置已记进
`.claude/rules/environment.md`——拆完要看 `docker network ls`，别只看 `docker ps` 与 `volume ls`。

### 计划偏离（三条，都在实施中定案）

- `poolclass=NullPool` **刻意没搬**：本文件的连接全出自生产 `build_sync_engine`（QueuePool），
  另拼一套 engine 就是在测另一件事；A 族没有并发写，NullPool 要挡的「两条独立连接变成一个隐含
  前提」在本文件不发生。搬过来的是另两条（跑前跑后各清一次 + `innodb_lock_wait_timeout`）。
- 「重放一次 PARSE 看 IR 字节数是否不变」降级为**纯函数重算两次**（版本停在 `ready`，入口集必 409），
  证的少了「handler 重放幂等」那一层。
- 每轮墙钟由 `observe` 传入而不是在 `drain` 里取，免得把用例自己的 `commit()` 算进链路的数。

