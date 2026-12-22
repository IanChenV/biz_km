---
paths:
  - "src/kb/api/chat.py"
  - "src/kb/api/identity.py"
  - "src/kb/api/documents.py"
  - "src/kb/db/models/common.py"
  - "tests/test_api_jobs_mysql.py"
---
# http-entry · 第 10 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **`BIGINT_SIGNED_MAX` 是单一真值**（`db/models/common.py`），`api/identity.py` 与
  `api/documents.py` 两个消费者共享，别在各自模块再抄一遍字面值。理由是本机实测反直觉的一条：
  越界的 `kb_id` **不是 404**——`2**70` 在 SQLite 绑定参数期就抛 `OverflowError: Python int too
  large to convert to SQLite INTEGER`（从 `cursor.execute`），不在 `AppError` 映射表里 ⇒ 用户侧
  500（规矩 21 的反面：这不是客户端能造成的形状，是我方让一个客户端笔误走到了驱动层）。
  于是 Form 字段的上下界都要挡：下界 `gt=0` 挡 `require_positive_id` 的裸 `ValueError`，
  上界 `le=BIGINT_SIGNED_MAX` 挡这个 `OverflowError`。
  **真 MySQL 那一半已于 2026-12-14 步 W 量掉**（`tests/test_api_jobs_mysql.py::test_an_out_of_range_coordinate_matches_nothing`）：
  `id = 2**70` 既不报错也不截断，谓词**恒不成立** ⇒ `count(*) = 0`，于是窄读走「查无此行」那一支。
  两方言对外都是 404，但**理由不同**：SQLite 必须靠 `_is_plausible_id` 那道闸短路才到得了 404，
  MySQL 不短路也是 404——所以那句「上界是为了挡 `OverflowError`」只对替身成立，别把它写成
  「上界是防截断」；上界与短路两侧各挡一次，不互相顶替。
- **成功码恒 200，新建与去重命中同形**。调用方要分支的是「有没有新作业要等」，那个事实住在
  `data.deduped` 与 `data.job_id` 里；把布尔事实编码进 200/201 是让每个客户端写一遍状态码分支
  还看不出为什么。响应体九个字段就是 `IntakeResult` 的字段顺序（`dataclasses.asdict`），所以
  「加了个字段」在 `docs/api.md` 与两个门禁用例里同时可见。
  **`asdict` 直出=端点没有第二道渲染层**，这是步 R（2026-12-13）中性化后新长出来的一条依赖：命中支
  把库内四列置 `None` 只由 `IntakeResult.__post_init__` 守着，端点不再判形状，所以「改响应字段」这类
  改动要么落在服务层的构造期、要么根本没人守——别把它当成普通的模板渲染点顺手加判断。
  同一条原因也让**九键形状不许改成「命中时少几列」**：`test_api_docs.py` 比的是键集，删字段在文档、
  门禁、客户端三处都静默。**200 只代表受理**，而这句话的含义在 2026-12-12 步 G 之后**换过**：
  四个 hop 如今都已注册、整链也在真依赖上跑通过（步 K / 步 L），所以它说的不是「还没人跑这一跳」，
  而是「跑是异步的」——回执落下时版本仍是 `parsing`，检索侧要等 INDEX 结算才召得到那一版；坏文件
  会在某一跳落 `rejected`（`rules/ingest.md`：受理层的闸门挡不住「内容坏而声明自洽」的文件），
  于是 200 从来不等于「这篇最终会进索引」。**这句末尾原本还写着「读 `job_id` 进展的端点今天仍
  不存在」，那句到 2026-12-14 步 W 就不再成立**：同文件下面的「作业进度读端」一节明写
  `GET /v1/jobs/{job_id}` 已挂上、回执坐标从此有读者——**同一份文件内自相否证**，与步 Y 收窄的
  `workers.md` 那处同族，按「改文档不改代码」摘掉旧断言。
- **端点只做翻译**：读形状、量字节、把配置翻成标量、把 `IntakeResult` 渲染成信封、把表单字段挡在
  pydantic 里。业务判断一件不放这里（`accept_upload` 收的全是标量）。本端点的提交点仍是
  `get_session` 那一处——**2026-12-13 步 P 起 HTTP 侧一共两处**（另一处是 `api/chat.py` 的答案线程，
  见下面问答流式端点一节），但**这一处没有多出来**，别把那句「两处」读成「端点里也可以自己 commit」。
  变异 M3（受理层提前 `commit()`）红在「存储失败整条回滚」那条上，那是本轮
  唯一守着这条边界的用例。
- **`kb_id` 不给默认值**：实测带默认值的 Form 字段遇到空串读成「未提供」而静默用默认值
  （`kb_id=""` → 200 且落进默认那个库）。把一个客户端笔误变成一次错误写入的形状，本轮已排掉。
- **multipart 解析器现在是直接依赖**（`pyproject.toml` 的 `python-multipart`）。它此前只经
  `mcp` ← `langchain-mcp-adapters` 传递进来（`uv.lock` 里除本项目这条外没有第二个提供者），而
  MCP 未排期——一个用不到的包在给上传端点供地基。缺它的形状本机实测过（假 import 钩子挡两个名字）：
  `import fastapi` 不炸（starlette 把那段 import 包在 `try/except ModuleNotFoundError` 里，两级
  fallback 后置 `None`），带 `File(...)` 的路由在**装饰期**抛 `RuntimeError`
  （`fastapi/dependencies/utils.py:142:ensure_multipart_is_installed`），`import kb.main` 死在同一处
  ⇒ 起进程当场装配失败。所以这里不是「静默 500」而是「起不来」，提正它属**依赖卫生**（同 `lxml`：
  直接用的必须直接列，别跟着别人的版本漂）。哪天动 `Form` / `File` / `UploadFile` 之外的传输层依赖，
  记得这条理由只绑在 multipart 上，不要外推。**用 import 钩子量「缺包」时抛的必须是
  `ModuleNotFoundError`**：抛裸 `ImportError` 会让 starlette 那两个 `except` 接不住，于是量出一个
  不存在的场景（本条第一版就是这么错的，读数见 `docs/progress/p6-round2-readings.md`）。
