"""应用配置。所有外部依赖的地址与凭据只从环境变量读取，禁止硬编码。"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    app_env: Literal["local", "staging", "production"] = "local"
    # 这里**曾经**有 `app_host` / `app_port`，2026-12-24 任务 1 步 6 摘掉：摘前按调用式扫
    # 是零读取方（判据与两档现量在 `docs/progress/p8-round3.md` 格 44——本段刻意不举可跑的
    # 判据原文，否则注释自己就是那条 grep 的第一枚命中，同 `run_tool_attempt` 那一课）。
    # 端口与绑定地址在仓里**只有一个口径 8000**：`Makefile` 的 `run` / `run-web`、
    # `Dockerfile` 的 `EXPOSE`、`run-image` 的宿主映射与 `tests/test_packaging.py` 的断言
    # 都按它写。把它接进 Settings
    # 不会多出能力，只会多一种分叉：`.env` 一行挪走开发端口，而镜像的 `HEALTHCHECK` 与
    # 端口映射仍指 8000——那正是 `tests/test_packaging.py` 注释里「与 run 目标脱钩」要挡的事。
    # 部署侧换端口已有两枚真旋钮（宿主的 `IMAGE_PORT` 与 compose 的映射），不需要第三枚。
    # 老 `.env` 里那两行不会自己消失，而 `extra="ignore"` 让它们**静默在场**：
    # 读起来像「还没接」，实际是「不再接」——与下面 `wecom_*` 那一族同形，故留话不静默。
    log_level: str = "INFO"

    # --- MySQL：唯一真相源 ---
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = "kb"
    mysql_password: str = ""
    mysql_database: str = "kb"
    # 应用侧不使用 root 凭据；此项只为让本机 compose 初始化容器而存在。
    # 留在 Settings 里是为了让 .env.example 覆盖到它——否则模板缺字段，
    # docker-compose.yml 的 ${MYSQL_ROOT_PASSWORD:?} 会在 make up 时才报错。
    mysql_root_password: str = ""

    # --- Redis：任务队列与缓存 ---
    redis_url: str = "redis://127.0.0.1:6379/0"

    # --- Milvus：派生索引，任何时候可由 MySQL 重灌 ---
    milvus_uri: str = ""
    milvus_lite_path: str = "./data/milvus_kb.db"
    milvus_token: str = ""
    milvus_collection: str = "kb_chunks"

    # --- 对象存储：原始文件 ---
    s3_endpoint: str = "127.0.0.1:9000"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = "kb-documents"
    s3_secure: bool = False

    # --- 上传受理上限：HTTP 边界的第一道闸 ---
    # 默认**紧于** `parse_max_bytes`（20MiB 对 50MiB），因为原件是**整份读进内存**再落对象存储的
    # （`api/deps.py` 的 `read_capped_body`），真正的成本驱动是「并发上传数 x 该值」而不是解析层
    # 能不能吃下它。两道闸的成对关系由 `_validate_upload_budget` 在构造期挡（D3）。
    upload_max_bytes: int = Field(default=20_971_520, gt=0)

    # --- 文档解析上限：超限即失败，不截断（截断等于让一部分内容静默不可检索）---
    parse_max_bytes: int = Field(default=52_428_800, gt=0)
    parse_pdf_max_pages: int = Field(default=800, gt=0)
    parse_xlsx_max_rows: int = Field(default=20_000, gt=0)
    parse_xlsx_max_cols: int = Field(default=200, gt=0)

    # --- 分块预算：只暴露会改变块形状的四个字段 ---
    # 字节硬闸与面包屑分隔符刻意不进 env：前者是 Milvus 列宽的事实（代码常量随 schema 走），
    # 后者只影响一列展示。放进来就等于让 .env 变成第二套算法说明书。
    chunk_max_tokens: int = Field(default=512, gt=0)
    chunk_min_tokens: int = Field(default=80, gt=0)
    chunk_table_max_rows: int = Field(default=60, gt=0)
    chunk_embed_heading_prefix: bool = True

    # --- 阿里云百炼 ---
    dashscope_api_key: str = ""
    dashscope_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    # 2026-12-13 由 `qwen3.7-plus` 换成 `qwen3.8-flash`：`kb.tools.probe_chat_model` 两通真跑
    # （thinking 两档、宽预算与生产预算各一通，均退 0）量到旧名在当前生产凭据 + 公网 base_url 上
    # **恒回 403 `ModelCallError kind=auth`**——也就是说问答链的默认档位今天一上线就必死，而替身级
    # 看不出来（`ChatStub` 不吃真上游）。新名两档都跑通，生产默认 `enable_thinking=False` 那档
    # 首字 0.803s，在 `first_token` 15s 预算内。**不主张答案质量**：探针只证「上游答了那个问题」，
    # 读数与边界见 `.claude/rules/model-access.md`。
    llm_model: str = "qwen3.8-flash"
    embedding_model: str = "qwen3.7-text-embedding"
    embedding_dim: int = Field(default=1024, gt=0)
    rerank_model: str = "qwen3.7-text-rerank"
    # `ocr_model` 与上面两枚同批摘掉（2026-12-24 任务 1 步 6）：`llm/` 里没有 OCR 客户端
    # （判据 `grep -rni "ocr" src/kb/llm/` 只回包 docstring 那一句），而解析层三处口径一致地
    # 写着「P2 只检测、不 OCR」（`services/parsing/pdf.py`、`parsing/limits.py`、`parsing/ir.py`）。
    # 它唯一的作用是让入库的 `.env.example` 多声明一行本仓没有的能力——对外声明未实现的通路，
    # 与「配了没人读」是同一件事的两种写法，按规矩 10 不许互相顶替，所以两处一起摘。
    # 真接 OCR 那天连同 `llm/` 的客户端一起加回，届时要连带 `make env-example` 与分节标题。

    # --- 模型调用的失败控制（默认档位的兜底，档位级覆盖见 model_profile 表）---
    # 分段超时：整段生成不设上限，改用「块间隔超时」，否则长答案会被误杀
    llm_connect_timeout_seconds: float = Field(default=5.0, gt=0)
    llm_first_token_timeout_seconds: float = Field(default=15.0, gt=0)
    llm_inter_chunk_timeout_seconds: float = Field(default=10.0, gt=0)
    llm_total_budget_seconds: float = Field(default=45.0, gt=0)
    llm_fallback_model: str = ""
    llm_max_attempts: int = Field(default=3, ge=1, le=5)
    llm_retry_base_ms: int = Field(default=200, gt=0)
    llm_retry_cap_ms: int = Field(default=4000, gt=0)
    breaker_failure_threshold: int = Field(default=5, ge=1)
    breaker_min_calls: int = Field(default=10, ge=1)
    breaker_open_seconds: float = Field(default=30.0, gt=0)
    breaker_max_open_seconds: float = Field(default=300.0, gt=0)

    # --- Embedding 作业的传输形状 ---
    # `embedding_batch_size` 的默认 10 是**保守占位，不是实测结论**：compatible-mode
    # `/embeddings` 的真实上限本机无凭据只能拿 401（`tools/probe_embeddings.py` 带凭据量，
    # 量到就回填 CLAUDE.md「模型接入」）。上界 256 挡的是「一次把整版塞进一个请求」——那不会
    # 报错，只是让 `embed_batch` 的「一批失败只重一批」退化成「一批失败重跑整版」，
    # 与它想避免的事一模一样（`llm/embeddings.py` 第 1 条）。
    # 退避曲线刻意**不分两套**（复用 `llm_retry_base_ms` / `llm_retry_cap_ms`）：那是同一把
    # 上游捶打的节奏，两个数迟早漂移，而漂移的表现是「这次等了 4 秒」有两个答案。
    embedding_batch_size: int = Field(default=10, ge=1, le=256)
    embedding_timeout_seconds: float = Field(default=60.0, gt=0)
    embedding_max_attempts: int = Field(default=3, ge=1, le=5)

    # --- 重排作业的传输形状 ---
    # **这个 base 与 `dashscope_base_url` 不是一回事，不能互相顶替**：后者是 OpenAI
    # compatible-mode（`/compatible-mode/v1`），重排走的是 DashScope 原生网关（`/api/v1`）。
    # 必须各一个键的原因是实测的：Settings 没有 env_prefix，`dashscope_base_url` 读的正是
    # dashscope SDK 自己读的 `DASHSCOPE_BASE_URL`（`transport/_config.py:127`）——部署侧导出
    # 它是正常操作，一旦如此，不显式传 base 的重排就会打到
    # `.../compatible-mode/v1/services/rerank/...` 上拿 404。
    # `rerank_timeout_seconds` 默认 8.0 **不是实测数**，是政策选择：重排排在检索链路里，是可选
    # 增强，它的单次预算必须明显小于 `llm_first_token_timeout_seconds`（15.0），否则一次问答会
    # 先挂在「排序更准一点」上。SDK 自带的默认是 read 300 秒（`transport/http.py:37`），
    # 那才是这里真正要挡掉的东西。connect 恒 5 秒，理由见 `llm/rerank.py` 第 3 条。
    dashscope_rerank_base_url: str = "https://dashscope.aliyuncs.com/api/v1"
    rerank_timeout_seconds: float = Field(default=8.0, gt=0)
    # 默认 2 而不是 3：重排失败有融合序兜底（`RERANK_FAILED`），多烧一跳只是把用户的答案
    # 往后推；上界与 embedding 同口径（`le=5`），挡的是「一次问答里重排占的往返比生成还多」。
    rerank_max_attempts: int = Field(default=2, ge=1, le=5)

    # --- Agentic 问答（Supervisor + 工具）---
    # 这一组数的**默认值全是政策选择，不是实测结论**：本机没有真业务系统、也没有真 MCP
    # server，`tools/probe_tool_calling.py` 量的是上游对 tools 的支持度，量不出「一次问答该调
    # 几次」。所以每个数旁边写的是它想挡的那件事，改它的人要连那句一起改。
    #
    # `agent_max_tool_calls` 是**预算的计量单位**（工具调用条数，不是轮数），`evaluate` 的软闸与
    # `reflow` 的第 4 道闸读的都是它。上界 16 与 `embedding_batch_size` 的 `le=256` 同一族理由：
    # 超了不会报错，只是让「一次问答烧的上游请求数」脱离任何容量口径——16 次决策加 16 次工具
    # 已经远超任何合理的用户等待预算，写在这儿是为了让 P6 调参的人先看见有一条线。
    # 0 是**合法值**（关掉工具，退回一次检索直接作答），不是「无上限」——后者会让一次漏配
    # 变成全放开，与 `quota_exhausted` 里 `limit <= 0` 的判读刻意一致。
    agent_max_tool_calls: int = Field(default=3, ge=0, le=16)
    # 一次问答的**总墙钟**。它必须大于 `llm_total_budget_seconds`：等于或小于意味着第一次决策
    # 就可能被截断，那这个旋钮的作用就从「兜住失控的循环」变成「随机掐掉正常请求」。
    # 180 = 4 次模型往返各烧满 45 秒，**刻意不覆盖最坏情况**（最坏是
    # `(agent_max_tool_calls + 2) 次决策 + 1 次生成`，按默认档约 270 秒）：deadline 在节点间生效
    # （`nodes.py` 口径 4），过冲上界是一整轮，而用户等待上限是产品口径不是推理口径。被截断的
    # 产物是「带 `steps_exhausted` 的、用已收集证据作答」，不是一条 502。
    agent_total_budget_seconds: float = Field(default=180.0, gt=0)
    # **单次工具调用**的墙钟上界（秒）。它是 `agent_total_budget_seconds` 之下的一道细分闸：
    # 总预算只在**节点之间**生效（`nodes.py` 口径 4），所以一条挂起的检索网关过去会被打满整轮，
    # 这一位让它最多烧掉 30 秒就把控制权交回决策模型（`llm/tool_attempt.py`）。
    # 30 秒不是实测结论而是政策选择——本机没有真业务网关，量不出「一次内部检索该等多久」；
    # 它的上界意义大于精确性意义：**没这一位时一次工具调用的上界是整轮 180 秒**。
    # `gt=0` 挡的是「配成 0 ⇒ 第一次尝试之前就判超时」，那一格的症状是「工具永远不可用」，
    # 与网关故障同形而处置完全不同。构造期另拒 `>=` 总预算（见 `_validate_agent_budget`）：
    # 那等于让运维以为「工具级超时在保护我」而它一次都不会触发（`deadline_of` 取 `min`）。
    agent_tool_timeout_seconds: float = Field(default=30.0, gt=0)
    # 回灌给**决策模型**的工具正文上限（字符）。它挡的是 R7 那条真风险：决策历史单调增长，
    # 而 `run_call` 拿到 `SHRINK_CONTEXT` 时不执行缩窗，直接上抛 → 越问越容易 502。
    # 1200 ≈ 一轮一条引用的正文规模；三档默认配额跑满是三条，加上问句与提示前缀约 4k token。
    # 与 `agent_facts_max_chars` 是**两个闸两个码**（定案 14）：这一条截了发
    # `tool_output_truncated`（模型没看全），那一条截了发 `facts_truncated`（我们把结论丢了）。
    agent_tool_result_max_chars: int = Field(default=1200, ge=1, le=20000)
    # 送进最终提示的**业务事实**上限（字符）。判定行恒排在明细行之前，所以从尾部截天然先丢明细；
    # 连判定行都装不下时 `facts` 聚合处发 `facts_truncated`，装配侧再按「facts 非空但无判定行」
    # 发 `facts_dropped`。给一个比 `agent_tool_result_max_chars` 更宽的数是有意的：事实是
    # 我们自己渲染的精简结论，比原始正文密。
    agent_facts_max_chars: int = Field(default=2000, ge=1, le=20000)
    # MCP 工具白名单，**逗号分隔的全名**（`{server}_{tool}`，前缀由桥自己拼）。
    # 用 `str` 而不是 `list[str]`：pydantic-settings 对复杂类型走 `json.loads`，于是运维要写
    # `["crm_search"]` 而不是 `crm_search`——一个「照别的清单格式写就静默不生效」的格式陷阱。
    # 空串 = **一个都不接**（默认全拒，`agent/mcp.py` 口径 1）；拆分与 strip 归 wiring。
    agent_mcp_allowed_tools: str = ""
    # 要接哪几台 MCP server：**JSON 数组串**，每项
    # `{"server": "crm", "command": "python", "args": [...], "env": {...}, "cwd": "/srv"}`。
    # 与上面那行同样是 `str` 而不是 `list[...]`，理由同族但更硬：复杂类型会让 pydantic-settings
    # 走 `json.loads`，于是「照别的清单格式写」直接变成一个解析错误而不是一次可点名的漏配。
    # **解析不在这里做**（`services/mcp/servers.py` 是唯一住所，`main.create_app` 是唯一调用点）：
    # `core/` 不得 import `services/`，而坏配置必须让进程起不来而不是活到问答里才失败（规矩 23）。
    # 空串 = 一台都不接 = 零子进程，与默认全拒同侧。
    # 名字不含 `SECRET_MARKERS` 任一枚（`tools/env_example.py` 按子串命中）：默认值是空串，
    # 所以「被当成凭据清空」与「保留默认值」在这一格上恰好同形——**但这不是它可以叫 `servers`
    # 的理由**，而是因为它的默认值本来就没什么可清。真值只出现在部署机的 `.env` 里，永不入库。
    agent_mcp_servers: str = ""

    # --- 身份来源：谁是「这个人是谁」的唯一决定者 ---
    # 默认 `disabled` 是**安全默认**而不是占位：开成 `trusted_headers` 等价于把身份交给网络边界
    # ——谁能往进程上打 `x-user-id` 谁就是那个人，而越权由 `principals_for_user` **正确地**展开出来，
    # 响应完全正常，所以配错的那一侧不会有任何报错（`api/identity.py` 的头注释）。
    # 那句「接真登录时换的是凭据来源、接缝不动」已在 2026-12-16 步 B' 兑现：`session` 档加在
    # 同一个 `resolve_actor` 里，前两档的语义与告警一字未改，装配点与 `_unknown_user` 那条
    # 不可枚举防线也没动——**加档不等于放开**，默认仍是 `disabled`。
    #
    # 它是 P6 第一轮新增的字段，且名字刻意不含 `key/token/secret/access`：`tools/env_example.py`
    # 的 `is_secret` 按名字 marker 判凭据，命中就把模板那一行清空，而这个字段必须带着默认值出现在
    # 模板里，否则 `cp .env.example .env` 之后行为与代码默认不一致（那条事故已记在 CLAUDE.md）。
    # 可选值由 `Literal` 本身挡（填错的值是 pydantic 的 `ValidationError`，进程起不来，
    # 比「认不出来就当关着」好）——不做 `bool` 是有意的：将来接真登录时会多出第三种来源，
    # 那时 `True/False` 要重新解释，而枚举直接加一员。**那一天就是 2026-12-16 的步 B'**：
    # 第三档 `session` 落地，兑现的正是上面那句预留。
    identity_source: Literal["disabled", "trusted_headers", "session"] = "disabled"
    # 这里**曾经**有六项 `wecom_*`（corp_id / agent_id / corp_secret / contact_secret /
    # callback_token / callback_aes_key），是企业微信登录、通讯录同步与回调三件事的凭据面。
    # 2026-12-15 三家 IM 整族作废后它们没有任何读取方（`settings.wecom_` 全仓零命中），
    # 连同 `0006_im_layer_removed` 撤掉的 schema 残留同批清掉。留在这里说一句而不是静默删除，
    # 是因为 `.env.example` 由 Settings 反向生成——老部署文件里那六行不会自己消失，
    # 而 pydantic-settings 默认忽略未知键，所以它们会**静默在场**：
    # 读起来像「还没接」，实际是「不再接」。

    # --- 自建登录：会话的形状 ---
    # 会话寿命（秒）。上界 30 天不是「够用就行」而是**有意的天花板**：这一列写进
    # `user_session.expires_at`，而撤销只有三条通路（登出 / 登录期判停权 / 将来的离职重算），
    # 一条挂 5 年的票等于把「撤销立刻可见」那笔本钱（步 R 量的真 standalone 窗口、步 AC 的墓碑）
    # 靠 TTL 重新借出去。下界 `gt=0` 挡的是「配成 0 或负数 ⇒ 每发请求都过期」——
    # 那种配错的症状是「登录成功但下一发就 401」，与「接缝没开」同形，最难归因。
    # 命名规避 `key/token/secret/access`：见上面 `identity_source` 那条同族理由
    # （`tools/env_example.py:SECRET_MARKERS` 按**子串**命中，`_TTL_TOKEN_SECONDS` 一类会中招）。
    auth_session_ttl_seconds: int = Field(default=8 * 3600, gt=0, le=30 * 86400)
    # Cookie 的 `Secure` 位。**默认开**：关掉它的唯一正当场景是本机 http 冒烟，
    # 而那个场景下关掉它不会让任何测试变绿——它是给部署留的逃生门，不是给开发的默认值。
    # 反向的坏配置（跑在 http 上却忘了关这一位）会表现成「登录接口 200 但浏览器从不回传
    # cookie」——浏览器直接拒收带 `Secure` 的票，症状落在运行期而不是配置期，
    # 所以默认值只能取安全那一侧，把逃生门留给显式声明。
    auth_cookie_secure: bool = True
    # 这两个字段**没有配套的跨字段校验**（规矩 23 说「跨字段矛盾在 Settings 构造期拒」，
    # 这里没有矛盾可拒）：`ttl` 的界由 `Field` 表达，`session` 档不依赖任何「非它不可」的配置项——
    # `auth_cookie_secure=False` 与 `identity_source=session` 同时出现是一个能跑的部署
    # （内网 http），不是一个自相矛盾的进程，所以它归「部署口径」而不归构造期闸。
    # 反过来，若将来给会话加「刷新窗口必须小于 TTL」这类配套项，那条**必须**是
    # `model_validator` 而不是服务层 if——worker 侧的失败没有「这是运维配错」的形状。

    # --- 登录面的入站限流（2026-12-22 P8 第三轮 任务 5）---
    # 立项那句算术：一发登录付约 0.074s scrypt（`core/credentials.py` 模块头第 4 条，
    # **本机数，生产机未量**）⇒ 约 13 QPS 就能吃满一核。这三枚就是那 13 的上界。
    # 窗取 60s、额度取 10 笔：一次真人登录（含打错一两次口令）用不满，而一个脚本化客户端
    # 从 13 QPS 掉到 0.17 QPS。两枚界都是**有意的**：
    # `le=3600` 挡的是「把窗配成一天」——那枚配错不报错，只是把登录端点变成
    # 「一分钟之后谁都用不了」，比没有限流更难查。`max_principals` 是内存上界而不是策略，
    # 理由与「键由客户端可控写法派生」写在 `core/rate_limit.py` 模块头。
    # 三枚都**没有**跨字段校验：`window` / `attempts` / `principals` 之间没有「必须怎样才自洽」
    # 的关系（与上面 `auth_*` 那两格同形，界由 `Field` 表达）。
    # 命名规避 `key/token/secret/access`（`tools/env_example.py:SECRET_MARKERS` 按子串命中）：
    # 这就是为什么是 `login_rate_window_seconds` 而不是 `login_rate_window_token`。
    login_rate_window_seconds: float = Field(default=60.0, gt=0, le=3600)
    login_rate_max_attempts: int = Field(default=10, ge=1, le=10000)
    login_rate_max_principals: int = Field(default=2048, ge=1, le=100000)

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"invalid LOG_LEVEL: {value}")
        return normalized

    @field_validator("embedding_dim")
    @classmethod
    def _validate_embedding_dim(cls, value: int) -> int:
        # 维度决定 Milvus 集合 schema，变更后必须重建集合并重灌全部向量
        if value not in {256, 512, 768, 1024, 1536, 2048, 2560}:
            raise ValueError(f"unsupported EMBEDDING_DIM: {value}")
        return value

    @model_validator(mode="after")
    def _validate_model_resilience(self) -> Settings:
        # 这些数值互相制约：预算小于首 token 超时等于永远等不到结果，
        # 熔断阈值高于样本门槛等于熔断器形同虚设
        if self.llm_total_budget_seconds <= self.llm_first_token_timeout_seconds:
            raise ValueError("LLM_TOTAL_BUDGET_SECONDS 必须大于 LLM_FIRST_TOKEN_TIMEOUT_SECONDS")
        if self.llm_retry_cap_ms < self.llm_retry_base_ms:
            raise ValueError("LLM_RETRY_CAP_MS 必须不小于 LLM_RETRY_BASE_MS")
        if self.breaker_min_calls < self.breaker_failure_threshold:
            raise ValueError("BREAKER_MIN_CALLS 必须不小于 BREAKER_FAILURE_THRESHOLD")
        if self.breaker_max_open_seconds < self.breaker_open_seconds:
            raise ValueError("BREAKER_MAX_OPEN_SECONDS 必须不小于 BREAKER_OPEN_SECONDS")
        if self.llm_fallback_model and self.llm_fallback_model.strip() == self.llm_model:
            raise ValueError("LLM_FALLBACK_MODEL 不能与 LLM_MODEL 相同")
        return self

    @model_validator(mode="after")
    def _validate_agent_budget(self) -> Settings:
        """agent 的总墙钟必须**大于**单步的模型预算，否则这条链一步都跑不完。

        与 `_validate_chunk_budget` 同一族：跨字段矛盾要在构造期结束。这里的坏配置**不报错**
        也能起进程，症状是每次问答都被 deadline 掐在第一次 `evaluate` 上，交出一条
        `steps_exhausted` 的降级答案——运维看到的是「模型答得差」，而实际是两行数对不上。
        报错文本按仓库纪律点出**两个** env 键名：只说一个，读报错的人会去改错的那个旋钮。

        第二格（工具超时 < 整轮预算）是同族的另一种坏法，且更安静：它不起进程就报错不了的
        形状，而是让新加的那道闸**恒不触发**——`AttemptBudget.deadline_of` 取两个数的 `min`，
        配成 `>=` 时永远轮到整轮那一支，于是「一次工具挂 180 秒」照旧，而配置文件读起来像已经挡了。
        """
        if self.agent_total_budget_seconds <= self.llm_total_budget_seconds:
            raise ValueError(
                "AGENT_TOTAL_BUDGET_SECONDS 必须大于 LLM_TOTAL_BUDGET_SECONDS"
                f"（收到 {self.agent_total_budget_seconds} 与 {self.llm_total_budget_seconds}）"
            )
        # 单次工具超时必须严格小于整轮预算。`>=` 而不是 `>`：等于时 `deadline_of` 的 `min` 恒取整轮
        # 那一支，于是「工具级超时」这道闸一次都不会触发而运维以为它在保护请求。
        if self.agent_tool_timeout_seconds >= self.agent_total_budget_seconds:
            raise ValueError(
                "AGENT_TOOL_TIMEOUT_SECONDS 必须小于 AGENT_TOTAL_BUDGET_SECONDS"
                f"（收到 {self.agent_tool_timeout_seconds} 与 {self.agent_total_budget_seconds}）"
            )
        return self

    @model_validator(mode="after")
    def _validate_chunk_budget(self) -> Settings:
        """分块预算的矛盾必须在启动期结束，而不是等第一篇文档切到一半。

        `ChunkConfig.from_settings` 也挡这一条，但那是运行期：应用照常起、`/readyz` 绿，
        第一份文档 ingest 才失败，且报错文本指向 `ChunkConfig` 而不是 `CHUNK_MIN_TOKENS`
        ——排障方向被推后三层，而 `ValueError` 在 HTTP 侧没有 4xx 映射，就是 500。
        两处都留着是有意的：这里管部署期配置，`from_settings` 管绕过 Settings 直接构造的对象。
        """
        if self.chunk_min_tokens > self.chunk_max_tokens:
            raise ValueError(
                "CHUNK_MIN_TOKENS 不能大于 CHUNK_MAX_TOKENS"
                f"（收到 min={self.chunk_min_tokens}, max={self.chunk_max_tokens}）"
            )
        return self

    @model_validator(mode="after")
    def _validate_upload_budget(self) -> Settings:
        """上传闸必须**不松于**解析闸，否则坏形状会先烧一次作业预算。

        放行一个解析层吃不下的文件，症状是「上传成功、页面显示排队中」，然后 PARSE 抛 413、
        作业进 `max_attempts` 重烧——同一份字节数在两个地方各判一次，而第二次的报错完全不像
        配置问题。与 `_validate_chunk_budget` 同族：跨字段矛盾必须在构造期结束。

        报错文本按仓库纪律点出**两个** env 键名并回显收到的两个值：只说一个，读报错的人会去
        改错的那个旋钮（把 `PARSE_MAX_BYTES` 调大是能「修好」这一条的，而那条修复是错的）。
        """
        if self.upload_max_bytes > self.parse_max_bytes:
            raise ValueError(
                "UPLOAD_MAX_BYTES 不能大于 PARSE_MAX_BYTES"
                f"（收到 {self.upload_max_bytes} 与 {self.parse_max_bytes}）"
            )
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def use_milvus_lite(self) -> bool:
        """未显式配置服务端地址时，回落到嵌入式 Milvus Lite（本机开发）。"""
        return not self.milvus_uri.strip()

    @computed_field  # type: ignore[prop-decorator]
    @property
    def milvus_target(self) -> str:
        return self.milvus_lite_path if self.use_milvus_lite else self.milvus_uri

    @computed_field  # type: ignore[prop-decorator]
    @property
    def mysql_async_dsn(self) -> str:
        """**今天全仓零消费者**：P6 第一轮删掉了 `core/db.py` 的异步四件套。

        留着它是因为 `tests/test_config.py` 钉着这个 computed field 的渲染形状，且 `aiomysql`
        仍在依赖里；退场与那条依赖一起处理，属后续轮。不要拿它建 engine——`core/db_sync.py`
        是全仓唯一一条 Session 装配，走的是下面那个同步 DSN。
        """
        return (
            f"mysql+aiomysql://{self.mysql_user}:{self.mysql_password}"
            f"@{self.mysql_host}:{self.mysql_port}/{self.mysql_database}?charset=utf8mb4"
        )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def mysql_sync_dsn(self) -> str:
        """同步驱动，Alembic 迁移与运行时**共用**这一条 DSN。

        P6 第一轮之前这里写的是「与运行时连接池互不干扰」——那时运行时是异步引擎，那句成立。
        现在 `core/db_sync.py:build_sync_engine` 就是运行时那一条池，两句不再互相隔开：
        迁移与进程连的是同一个地址、同一套凭据，只是各自独立的连接。改动池参数
        （`POOL_*` 那几个常量）会同时影响部署期与在线，不再只有部署期。
        """
        return (
            f"mysql+pymysql://{self.mysql_user}:{self.mysql_password}"
            f"@{self.mysql_host}:{self.mysql_port}/{self.mysql_database}?charset=utf8mb4"
        )

    def require_dashscope_key(self) -> str:
        if not self.dashscope_api_key.strip():
            raise RuntimeError("DASHSCOPE_API_KEY is not configured")
        return self.dashscope_api_key


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
