"""把配置翻译成运行时策略对象。

配置里是一堆扁平的环境变量，策略对象是带约束的值对象；这层翻译让两者互不污染：
policy.py 与 breaker.py 不需要知道 Settings 的存在，Settings 也不必承担校验
跨字段约束之外的构造职责。

`services/` 与 `workers/` 都禁止 import `Settings`（前者是分块层定下的边界，后者由
`test_the_worker_layer_never_imports_settings` 按 glob 守），所以这两层的调用点拿到的必须
已经是这里的产物。**装配 `BailianEmbedder` 本身不在这一层**：它要凭据，而凭据的唯一出口是
`Settings.require_dashscope_key()`，那个调用属于进程入口（P6 的注册点）而不是策略翻译——
放在这里等于让本模块决定「什么时候该因为缺 key 而起不来」。
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from ..domain.model_profile import ModelProfile, build_default_profile
from .breaker import BreakerPolicy
from .chat import ChatSpec
from .embeddings import EmbeddingSpec
from .policy import RetryPolicy, TimeoutPolicy
from .rerank import RerankSpec

if TYPE_CHECKING:
    from ..core.config import Settings


def timeout_policy_from_settings(settings: Settings) -> TimeoutPolicy:
    return TimeoutPolicy(
        connect_seconds=settings.llm_connect_timeout_seconds,
        first_token_seconds=settings.llm_first_token_timeout_seconds,
        inter_chunk_seconds=settings.llm_inter_chunk_timeout_seconds,
        total_budget_seconds=settings.llm_total_budget_seconds,
    )


def retry_policy_from_settings(settings: Settings) -> RetryPolicy:
    return RetryPolicy(
        max_attempts=settings.llm_max_attempts,
        backoff_base_ms=settings.llm_retry_base_ms,
        backoff_cap_ms=settings.llm_retry_cap_ms,
    )


#: 读侧的重试次数。**硬编码为 1，且刻意不新增 Settings 键**。
#:
#: 新增一个 `READ_MAX_ATTEMPTS` 环境变量要动 `.env.example`（由 `make env-example` 生成，
#: 禁手工维护），而这个数的正确取值不是「按部署不同」而是「按有没有人在等」：写侧没人等，
#: 读侧有。把它做成可覆盖的，等于给一个会让 `/search` 从 60s 变成 180s 的旋钮，而没有任何
#: 一份文档能说清「调到 3 是对的」的那一刻是什么时候。
#:
#: 与 `Settings.llm_first_token_timeout_seconds` 那类真按负载不同的键不是一回事——那些没有
#: 一个「显然正确」的值，这个有。
_READ_MAX_ATTEMPTS = 1


def read_retry_policy_from_settings(settings: Settings) -> RetryPolicy:
    """读侧（检索、问答）的重试预算：**单次尝试**，退避曲线仍与写侧共用。

    存在理由写在 `services/retrieval/ask.py` 的模块 docstring 里，那句话是命令而不是背景：
    读侧没有入口级 deadline，等待上界就是 `spec.timeout_seconds * retry.max_attempts + 退避`——
    按写侧现值（`EMBEDDING_TIMEOUT_SECONDS=60.0` 乘 `EMBEDDING_MAX_ATTEMPTS=3`）约 180 秒才落到
    BM25 兜底。对交互式检索那比拒答更糟，所以**不要复用** `embedding_retry_policy_from_settings`。

    只分 `max_attempts` 一个字段，与 `embedding_retry_policy_from_settings` 同一取舍：退避曲线
    说的是「同一把上游捶打的节奏」，两套迟早漂移。**max_attempts=1 时那条曲线其实走不到**
    （一次都不退避），仍然传进来是为了「有人把次数调上去时曲线跟着现有的那套」，
    而不是让他在一个读侧专用策略里重新发明退避。

    真要做入口级 deadline，得先给 `llm/call.py:run_call` 加总预算（`TimeoutPolicy
    .total_budget_seconds` 今天全仓零消费者）。**agent 的工具那一跳已有另一种入口级 deadline**
    （`llm/tool_attempt.py`，P8 第二轮起）：它不给 `run_call` 加总预算字段，而是在每次 attempt
    之前用注入时钟判一条 `min(整轮 deadline, 起点 + 工具超时)`——本函数那句话因此**只对读侧
    （`/v1/search` 与问答检索）仍然成立**。在那之前本函数是唯一的收紧手段，且它只收紧
    「重试几次」，不收紧「单跳多久」——后者住在 `EmbeddingSpec.timeout_seconds`，是部署事实，
    不在这里改。
    """
    return RetryPolicy(
        max_attempts=_READ_MAX_ATTEMPTS,
        backoff_base_ms=settings.llm_retry_base_ms,
        backoff_cap_ms=settings.llm_retry_cap_ms,
    )


def breaker_policy_from_settings(settings: Settings) -> BreakerPolicy:
    return BreakerPolicy(
        failure_threshold=settings.breaker_failure_threshold,
        min_calls=settings.breaker_min_calls,
        open_seconds=settings.breaker_open_seconds,
        max_open_seconds=settings.breaker_max_open_seconds,
    )


def embedding_spec_from_settings(settings: Settings) -> EmbeddingSpec:
    """向量作业的传输形状：模型、维度、批大小、单次超时。

    `dim` 与 `model` 是**声明值**——`EmbeddingSpec` 的职责是「回来的每条向量长度必须等于它」，
    所以这里传错不会报错，只会让入库那一批行的 `dense` 与集合 schema 对不上（或更坏：对得上但
    语义空间不是声明的那个）。`EmbeddingSpec.__post_init__` 是唯一的探测器，因此本函数**不预先
    清洗**：空串与带空白的模型名要让它自己拒，抄一份 strip 就等于把那条守卫变成第二套口径。
    """
    return EmbeddingSpec(
        model=settings.embedding_model,
        dim=settings.embedding_dim,
        batch_size=settings.embedding_batch_size,
        timeout_seconds=settings.embedding_timeout_seconds,
    )


def embedding_retry_policy_from_settings(settings: Settings) -> RetryPolicy:
    """Embedding 的重试预算：次数是自己的，退避曲线与 LLM 共用。

    刻意**只**分 `max_attempts` 一个字段：批大小与单次超时已经各自成键，再给一条独立的退避
    就是四个数互相解释。而 `llm_retry_base_ms` / `llm_retry_cap_ms` 说的是「同一把上游捶打的
    节奏」，分两套迟早漂移，漂移的表现是「这次为什么等了 4 秒」有两个答案。
    """
    return RetryPolicy(
        max_attempts=settings.embedding_max_attempts,
        backoff_base_ms=settings.llm_retry_base_ms,
        backoff_cap_ms=settings.llm_retry_cap_ms,
    )


def chat_spec_from_profile(profile: ModelProfile) -> ChatSpec:
    """档位里「会改变生成请求形状」的字段投影成 `ChatSpec`。

    **没有 model**：生成有降级链，链上是哪几个模型由 `CallChain` 说（来源是
    `profile.llm_model` + `profile.fallback_llm_model`，在装配点拼），spec 里再放一个就是两个
    真值来源。超时不在这里——那是 `timeout_policy_from_settings` 的四个键，档位刻意不覆盖
    传输形状（运维调的是集群负载，管理员调的是答案质量，两条线不该在同一个对象里交叉）。

    新增一个影响请求的档位字段必须同时出现在这里与 `ModelProfile.cache_key` 里，少前者是
    「配了不生效」，少后者是「换了档位拿到旧客户端」，两者都不报错。
    """
    return ChatSpec(
        temperature=profile.temperature,
        max_output_tokens=profile.max_output_tokens,
        enable_thinking=profile.enable_thinking,
    )


def decision_chat_spec_from_profile(profile: ModelProfile) -> ChatSpec:
    """决策步（一次**非流式** + tools 的补全）的 `ChatSpec`：档位投影，但思考模式恒关。

    恒 `enable_thinking=False` 而不是跟随档位，是一条设计约束而非偏好：本轮的决策走非流式，
    而外部文档称思考模式要求增量流式、且思考模式下 `tool_choice:"required"` 直接 400
    （计划 R2）。若某个档位把 `enable_thinking` 打开，症状不是报错而是「决策步整条路 400」
    → `BAD_REQUEST → FAIL_FAST` → 每次问答 502，而排查的人会先去翻图装配。
    探针量完若证明「思考模式 + 非流式 tools」在默认模型上可行，改的是**这一行**，
    不是往 `ModelProfile` 里加一个 agent 专用字段（那会把「答案质量旋钮」与「传输形状」
    重新搅回同一个对象里，正是 `chat_spec_from_profile` 上面那段口径要避免的）。

    走 `dataclasses.replace` 而不是重写一遍字段清单：后者就是那条口径点名的「新增一个影响
    请求的档位字段必须同时出现在两处」——重写之后新字段只会出现在生成侧，决策侧静默少带。

    **`TimeoutPolicy` 不在这里翻**：决策与生成共用 `timeout_policy_from_settings` 那四个键。
    非流式下 `first_token_seconds` 与 `inter_chunk_seconds` 语义上退化成一个「整段上限」，
    再开一套决策超时就是两个数互相解释同一跳请求。
    """
    return replace(chat_spec_from_profile(profile), enable_thinking=False)


def agent_mcp_allowed_tools_from_settings(settings: Settings) -> tuple[str, ...]:
    """把逗号分隔的 MCP 全名清单翻成 `agent/mcp.py` 收的序列。

    拆分留在这里而不是搬进 `services/agent/`（定案 8：那一层拿不到 `Settings`，也就拿不到
    「这个键原本是字符串」这件事）。三条都会写错：

    - **逐项 strip**：`"a, b"` 里那条带空白的名字匹配不到任何工具，而 `adapt` 的 `unused`
      会把它报成「白名单写了但没接到」——读起来像远端缺工具，实际是我们自己的空格。
    - **丢掉空项**：尾随逗号与连续逗号是手改 `.env` 的常态，留一个空串进 allowlist 就是
      一个谁都不可能匹配上的名字。
    - **保序不去重**：`adapt` 那边按 `frozenset` 判存在性，而 `unused` 要按**运维写的次序**
      回报，去重会吃掉「你把同一个工具写了两遍」这条线索。
    """
    parts = (raw.strip() for raw in settings.agent_mcp_allowed_tools.split(","))
    return tuple(name for name in parts if name)


def rerank_spec_from_profile(profile: ModelProfile, settings: Settings) -> RerankSpec:
    """重排形状：模型取自档位，单次超时取自 Settings。

    模型**必须**读 `profile.rerank_model` 而不是 `settings.rerank_model`：后者只是
    `default_profile_from_settings` 造兜底档位时的原料。读错了不会报错——请求照发、结果照回，
    只是某个知识库改了自己的重排模型而线上仍用全局那个。
    """
    return RerankSpec(
        model=profile.rerank_model,
        timeout_seconds=settings.rerank_timeout_seconds,
    )


#: `Settings.dashscope_base_url` 的路径尾段，也是拿错 base 时唯一可见的痕迹
_COMPATIBLE_MODE_TAIL = "/compatible-mode"


def rerank_base_url_from_settings(settings: Settings) -> str:
    """装配 `BailianReranker` 时该取的那根 base——**不是** `settings.dashscope_base_url`。

    单独开一个函数不是为了省一次属性访问，是为了让这件事有一个可指、可测的位置：本仓的
    chat 与 embeddings 打的都是 compatible-mode，P6 写注册点时照抄那一段就会顺手拿错，
    而拿错的下场是 404 → 一次 `RERANK_FAILED` 降级——答案照出、只是排序变差，没人会去查配置。

    判的是「带 compatible-mode 路径段」而不是「与 `dashscope_base_url` 相等」：后者会在
    运维把两地址都指到同一个网关时误伤一个本来能跑的部署，而前者的假阳性几乎不可能——
    没有人会故意把重排指到 OpenAI 兼容端点上。`BailianReranker` 自己不判（它只收到一个
    字符串），所以这条边只能钉在这里。不在 Settings 构造期挡：顶错是一个**取值**问题而不是
    跨字段矛盾，为一个没人会故意提交的值让进程起不来，比排序退化更糟。
    """
    rerank_base = settings.dashscope_rerank_base_url
    if _COMPATIBLE_MODE_TAIL in rerank_base:
        raise ValueError("DASHSCOPE_RERANK_BASE_URL 指向了 OpenAI 兼容端点：重排要的是原生 /api/v1")
    return rerank_base


def rerank_retry_policy_from_settings(settings: Settings) -> RetryPolicy:
    """重排的重试预算：次数是自己的，退避曲线与 LLM / Embedding 共用。

    与 `embedding_retry_policy_from_settings` 同一取舍（那是同一把上游捶打的节奏，两套退避
    迟早漂移）。这里默认只有 2 跳：重排失败有融合序兜底，多烧一跳是把用户的答案往后推。
    """
    return RetryPolicy(
        max_attempts=settings.rerank_max_attempts,
        backoff_base_ms=settings.llm_retry_base_ms,
        backoff_cap_ms=settings.llm_retry_cap_ms,
    )


def default_profile_from_settings(settings: Settings) -> ModelProfile:
    """知识库未绑定档位时的兜底档位。"""
    return build_default_profile(
        llm_model=settings.llm_model,
        rerank_model=settings.rerank_model,
        fallback_llm_model=settings.llm_fallback_model,
    )
