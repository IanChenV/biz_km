"""配置校验：维度、日志级别与连接串是后续所有阶段的依赖前提。"""

from __future__ import annotations

import typing

import pytest
from pydantic import ValidationError

from kb.core.config import Settings


def build(**overrides: object) -> Settings:
    # _env_file=None：单测不受本机 .env 影响
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def test_defaults_target_milvus_lite_when_uri_missing() -> None:
    settings = build()

    assert settings.use_milvus_lite is True
    assert settings.milvus_target == settings.milvus_lite_path


def test_explicit_uri_switches_to_server_mode() -> None:
    settings = build(milvus_uri="http://milvus:19530")

    assert settings.use_milvus_lite is False
    assert settings.milvus_target == "http://milvus:19530"


def test_log_level_is_normalized() -> None:
    assert build(log_level=" debug ").log_level == "DEBUG"


def test_invalid_log_level_is_rejected() -> None:
    with pytest.raises(ValidationError):
        build(log_level="verbose")


@pytest.mark.parametrize("dim", [256, 512, 768, 1024, 1536, 2048, 2560])
def test_supported_embedding_dims_are_accepted(dim: int) -> None:
    assert build(embedding_dim=dim).embedding_dim == dim


@pytest.mark.parametrize("dim", [0, 300, 4096])
def test_unsupported_embedding_dims_are_rejected(dim: int) -> None:
    # 维度不匹配会在写入向量时报错，配置阶段就要拦下
    with pytest.raises(ValidationError):
        build(embedding_dim=dim)


def test_dsn_carries_utf8mb4() -> None:
    settings = build(mysql_password="secret-pw")

    assert settings.mysql_async_dsn.startswith("mysql+aiomysql://kb:secret-pw@")
    assert settings.mysql_sync_dsn.startswith("mysql+pymysql://kb:secret-pw@")
    assert settings.mysql_async_dsn.endswith("charset=utf8mb4")
    assert settings.mysql_sync_dsn.endswith("charset=utf8mb4")


def test_dashscope_key_is_required_at_call_site() -> None:
    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        build(dashscope_api_key="  ").require_dashscope_key()

    assert build(dashscope_api_key="sk-x").require_dashscope_key() == "sk-x"


def test_settings_are_immutable() -> None:
    settings = build()

    # 载体原是 `app_port`，2026-12-24 任务 1 步 6 摘掉那枚零消费者字段时换成 `mysql_port`：
    # 同为 `int`、赋值必抛，而它有真消费者（`mysql_sync_dsn` 读它）。否则「冻结实例」这一格
    # 要拿一枚没人读的配置当载体——而「没人读」正是步 6 判它该走的理由。
    with pytest.raises(ValidationError):
        settings.mysql_port = 3307  # type: ignore[misc]


#: 互相制约的配置对：(overrides, 报错里必须同时出现的**两个** env 键名)
_CONSTRAINED_PAIRS: tuple[tuple[dict[str, object], tuple[str, ...]], ...] = (
    (
        {"llm_total_budget_seconds": 5, "llm_first_token_timeout_seconds": 15},
        ("LLM_TOTAL_BUDGET_SECONDS", "LLM_FIRST_TOKEN_TIMEOUT_SECONDS"),
    ),
    (
        {"llm_retry_cap_ms": 100, "llm_retry_base_ms": 200},
        ("LLM_RETRY_CAP_MS", "LLM_RETRY_BASE_MS"),
    ),
    (
        {"breaker_min_calls": 2, "breaker_failure_threshold": 5},
        ("BREAKER_MIN_CALLS", "BREAKER_FAILURE_THRESHOLD"),
    ),
    (
        {"breaker_open_seconds": 60, "breaker_max_open_seconds": 30},
        ("BREAKER_MAX_OPEN_SECONDS", "BREAKER_OPEN_SECONDS"),
    ),
    (
        {"llm_model": "qwen-x", "llm_fallback_model": "qwen-x"},
        ("LLM_FALLBACK_MODEL", "LLM_MODEL"),
    ),
    (
        {"chunk_max_tokens": 80, "chunk_min_tokens": 512},
        ("CHUNK_MIN_TOKENS", "CHUNK_MAX_TOKENS"),
    ),
    (
        {"agent_total_budget_seconds": 5, "llm_total_budget_seconds": 45},
        ("AGENT_TOTAL_BUDGET_SECONDS", "LLM_TOTAL_BUDGET_SECONDS"),
    ),
    (
        # 相等也拒：等于单步预算意味着第一次决策就能把整条问答的额度吃光，
        # 也就是「这个上限存在的意义（兜住失控循环）」被一个数抹掉。
        {"agent_total_budget_seconds": 45, "llm_total_budget_seconds": 45},
        ("AGENT_TOTAL_BUDGET_SECONDS", "LLM_TOTAL_BUDGET_SECONDS"),
    ),
    (
        # 上传闸松于解析闸：坏文件能进库、烧一次 PARSE 才 413，
        # 而第二次的报错完全不像配置问题（D3）。
        {"upload_max_bytes": 60_000_000, "parse_max_bytes": 50_000_000},
        ("UPLOAD_MAX_BYTES", "PARSE_MAX_BYTES"),
    ),
    (
        # 工具级超时**等于**整轮预算：`deadline_of` 取 `min`，于是这道新闸一次都不会触发，
        # 而 `.env` 读起来像「一次工具挂不住整轮」。这一格比 `>` 更难查，因为它没有任何报错，
        # 只在真挂起时表现为「等了 180 秒才降级」——与没配这道闸逐字相同。
        {"agent_tool_timeout_seconds": 180, "agent_total_budget_seconds": 180},
        ("AGENT_TOOL_TIMEOUT_SECONDS", "AGENT_TOTAL_BUDGET_SECONDS"),
    ),
    (
        # 更宽的对照：工具闸反而大于整轮预算，同样必须拒（同一个 `>=` 分支的另一侧）。
        {"agent_tool_timeout_seconds": 300, "agent_total_budget_seconds": 180},
        ("AGENT_TOOL_TIMEOUT_SECONDS", "AGENT_TOTAL_BUDGET_SECONDS"),
    ),
)


@pytest.mark.parametrize(("overrides", "mentions"), _CONSTRAINED_PAIRS)
def test_contradictory_budgets_fail_at_construction(
    overrides: dict[str, object], mentions: tuple[str, ...]
) -> None:
    """互相矛盾的数值必须在 `Settings()` 当场炸，而不是等到第一次调用。

    这些分支此前一句测试都没有（`--cov` 显示 `_validate_model_resilience` 的五个 `if`
    全是 miss）——「有校验」与「校验会触发」是两件事，后者只有测过才知道没写反方向。

    报错文本必须点出**两个** env 键名，所以这里逐个 assert，而不是把第一个名字塞进
    `pytest.raises(match=...)` 就完事：只提一侧的报错会把排障推回读源码那一层——运维看着
    `BREAKER_MIN_CALLS 太小`去翻 `.env`，而真正该改的是 `BREAKER_FAILURE_THRESHOLD`。
    原先 `match=` 只 checked 一个名字，docstring 却写着「必须点出两个」，那条承诺是空的。
    """
    with pytest.raises(ValidationError) as excinfo:
        build(**overrides)

    message = str(excinfo.value)
    for key in mentions:
        assert key in message, f"报错文本没点出 {key}：{message}"


@pytest.mark.parametrize(
    "overrides",
    [
        {"llm_total_budget_seconds": 60, "llm_first_token_timeout_seconds": 15},
        {"llm_retry_cap_ms": 4000, "llm_retry_base_ms": 200},
        {"breaker_min_calls": 10, "breaker_failure_threshold": 5},
        {"breaker_open_seconds": 30, "breaker_max_open_seconds": 300},
        {"llm_model": "qwen-x", "llm_fallback_model": "qwen-y"},
        {"chunk_max_tokens": 512, "chunk_min_tokens": 80},
        {"agent_total_budget_seconds": 180, "llm_total_budget_seconds": 45},
        {"agent_total_budget_seconds": 46, "llm_total_budget_seconds": 45},
        # 工具闸严格小于整轮预算：与上面 `>=` 那两格相对，证明方向没写反。
        # 整轮那一位要同时压到 40，否则会先撞上「AGENT 必须大于 LLM」那一格而假绿；
        # LLM 那一位则必须仍大于默认的 `LLM_FIRST_TOKEN_TIMEOUT_SECONDS`，否则撞的是第三条闸。
        {
            "agent_tool_timeout_seconds": 10,
            "agent_total_budget_seconds": 40,
            "llm_total_budget_seconds": 30,
        },
        # 两闸**相等**在这里是合法的，与上面 AGENT/LLM 那条相反：两道闸量的是同一件事
        # （字节数），相等只是「解析侧不再留余量」，不会让上传闸失去意义。
        {"upload_max_bytes": 52_428_800, "parse_max_bytes": 52_428_800},
        {"upload_max_bytes": 1024, "parse_max_bytes": 52_428_800},
    ],
)
def test_matching_budgets_are_accepted(overrides: dict[str, object]) -> None:
    """反方向也要测：把 `<=` 写成 `>=` 时，只有正例能让它变红。"""
    build(**overrides)  # 不抛即通过


# ---------------------------------------------------------------------------
# Embedding 的传输形状：单边界的三个字段
# ---------------------------------------------------------------------------

#: (字段, 边界值)。四个都是「刚好在闸口上」的取值——只测中间值测不出 `le` 写成了 `lt`。
_EMBEDDING_EDGES: tuple[tuple[str, object], ...] = (
    ("embedding_batch_size", 1),
    ("embedding_batch_size", 256),
    ("embedding_timeout_seconds", 0.001),
    ("embedding_max_attempts", 1),
    ("embedding_max_attempts", 5),
)

#: (字段, 越界值)。`0` 那一族是「不抛就等于允许一次请求发 0 条正文」的形状。
_EMBEDDING_VIOLATIONS: tuple[tuple[str, object], ...] = (
    ("embedding_batch_size", 0),
    ("embedding_batch_size", 257),
    ("embedding_timeout_seconds", 0),
    ("embedding_timeout_seconds", -1.0),
    ("embedding_max_attempts", 0),
    ("embedding_max_attempts", 6),
)


@pytest.mark.parametrize(("field", "value"), _EMBEDDING_EDGES)
def test_embedding_budget_edges_are_accepted(field: str, value: object) -> None:
    assert getattr(build(**{field: value}), field) == value


@pytest.mark.parametrize(("field", "value"), _EMBEDDING_VIOLATIONS)
def test_embedding_budget_violations_name_the_field_they_came_from(
    field: str, value: object
) -> None:
    """越界要当场炸，且报错点得出**是哪个字段**。

    `EMBEDDING_BATCH_SIZE=0` 若被收下，表现不是启动失败而是「一次请求发 0 条正文」，一路走到
    `embed_batch` 才以空向量或除零的形状出现——那一串里没有 env 键名，运维无从连回配置。
    pydantic 自己就带字段路径（这里是 `ValueError` 分支才需要手写大写键名），因此断的是
    小写字段名，不是再造一条文案。
    """
    with pytest.raises(ValidationError) as excinfo:
        build(**{field: value})

    assert field in str(excinfo.value)


# ---------------------------------------------------------------------------
# Agentic 问答的旋钮：单边界取值（**不写枚数**——每加一位就静默旧一格，现量看下面那张表）
# ---------------------------------------------------------------------------

#: 「刚好在闸口上」的取值。与 `_EMBEDDING_EDGES` 同一形状：只测中间值就测不出 `le` 写成 `lt`。
_AGENT_EDGES: tuple[tuple[str, object], ...] = (
    # 0 在**这里**是合法值，与 `embedding_batch_size=0` 是越界恰好相反，且两侧都不报错：
    # `agent_max_tool_calls=0` 读作「一条工具都不许发」（退回纯检索问答），而
    # `quota_exhausted` 对 `limit <= 0` 返回 True，所以 0 真的关得掉。若这里改成 `ge=1`，
    # 想临时关掉业务工具就只能把一个非零数配成零之外的别的含义，那道闸也就失去唯一的关闭口径。
    ("agent_max_tool_calls", 0),
    ("agent_max_tool_calls", 16),
    ("agent_total_budget_seconds", 46.0),
    # 工具闸的两个边界各自挡一种写反：`0.001` 挡 `gt` 写成了 `ge`（配上「永远等不到」的值
    # 比不配更糟，而 0 本身在 `_AGENT_VIOLATIONS` 里），`179.9` 挡跨字段那道 `>=` 写成了 `>`
    # ——后者会让「工具闸 == 整轮预算」这一格合法，而那恰好是一次静默的失效（见上面那两发）。
    ("agent_tool_timeout_seconds", 0.001),
    ("agent_tool_timeout_seconds", 179.9),
    ("agent_tool_result_max_chars", 1),
    ("agent_tool_result_max_chars", 20000),
    ("agent_facts_max_chars", 1),
    ("agent_facts_max_chars", 20000),
    ("agent_mcp_allowed_tools", ""),
)

#: 越界值。`0` 那一族仍然是「不抛就等于一个永远不会满足的预算」，只有 `agent_max_tool_calls`
#: 例外（见上）。
_AGENT_VIOLATIONS: tuple[tuple[str, object], ...] = (
    ("agent_max_tool_calls", -1),
    ("agent_max_tool_calls", 17),
    ("agent_total_budget_seconds", 0),
    ("agent_total_budget_seconds", -1.0),
    # `0` 收下以后不是启动失败，是「每一条工具调用都在派发前判超时」——症状是工具永远不可用，
    # 与网关彻底挂了同形，而处置完全不同（改配置 vs 查上游）
    ("agent_tool_timeout_seconds", 0),
    ("agent_tool_timeout_seconds", -1.0),
    ("agent_tool_result_max_chars", 0),
    ("agent_tool_result_max_chars", 20001),
    ("agent_facts_max_chars", 0),
    ("agent_facts_max_chars", 20001),
)


@pytest.mark.parametrize(("field", "value"), _AGENT_EDGES)
def test_agent_knobs_at_their_edges_are_accepted(field: str, value: object) -> None:
    assert getattr(build(**{field: value}), field) == value


@pytest.mark.parametrize(("field", "value"), _AGENT_VIOLATIONS)
def test_agent_knob_violations_name_the_field_they_came_from(field: str, value: object) -> None:
    """与 embedding 那一族同一条纪律：越界当场炸，且报错点得出是哪个字段。

    `AGENT_FACTS_MAX_CHARS=0` 收下以后不是启动失败，是「每一条业务事实都被折掉」——
    超标明细从答案里消失而答案照出，运维看到的是模型答得差。那一串里没有 env 键名。
    """
    with pytest.raises(ValidationError) as excinfo:
        build(**{field: value})

    assert field in str(excinfo.value)


# ---------------------------------------------------------------------------
# 自建登录：身份档位与会话形状（2026-12-16 步 B'）
# ---------------------------------------------------------------------------


def test_the_identity_seam_is_closed_by_default() -> None:
    """默认值必须是 `disabled` + `Secure` 开 + 8 小时，三样一起钉。

    这一发守的是步 A'-3c 那句「加档不等于放开」。A'-3c 的现量是：`session` 档落地当天
    **没有任何既有闸会红**（身份那 18 个测试文件全是传值、无一按 `Literal` 成员集合说话，
    四条 `model_validator` 没有一条读这一项），于是「不显式配置的部署仍一律 401」这一条
    只剩配置层钉得住。端点侧的用例会随夹具走（夹具自己传值），只有这一发读的是默认值本身。
    """
    settings = build()

    assert settings.identity_source == "disabled"
    assert settings.auth_cookie_secure is True
    assert settings.auth_session_ttl_seconds == 8 * 3600


def test_the_identity_source_members_are_exactly_the_three_adjudicated_ones() -> None:
    """按成员集合说话的那道闸——A'-3c 量到它全仓不存在，这里补第一枚。

    判据是 `Literal` 的参数元组，不是任何文案，因此它同时是「`identity_source` 仍是
    `Literal` 而不是被改成 `str`」的读数（改成 `str` 之后 `get_args` 回空元组，这一发就红）。
    它挡的是代码侧：新增或摘掉一档必须在这里改字面值，逼一次 review——`docs/api.md` 的身份章节、
    `api/identity.py:warn_identity_source`、`README.md` 起栈一节**三处**都按这三档说话，
    而没有任何一处对拍它们（`tests/test_api_docs.py` 对拍的是路由树、字段名与错误码）。
    """
    members = typing.get_args(Settings.model_fields["identity_source"].annotation)

    assert members == ("disabled", "trusted_headers", "session")


@pytest.mark.parametrize("value", ["disabled", "trusted_headers", "session"])
def test_every_adjudicated_identity_mode_constructs(value: str) -> None:
    assert build(identity_source=value).identity_source == value


@pytest.mark.parametrize("value", ["", "sesion", "SESSION", "true", "none"])
def test_an_unknown_identity_mode_fails_at_construction(value: str) -> None:
    """`IDENTITY_SOURCE=sesion` 必须让进程起不来，而不是静默当成关着。

    这一条正是 `core/config.py` 里「不做 `bool` 是有意的」那段预留的兑现：配错的名字
    认不出来时，「就当关着」在生产里的形状是「配了登录而所有人都拿到 401」，且配置面读不出
    任何异常。大小写敏感是同一族（`SESSION` 也拒）——写法由 `.env.example` 那一侧统一，
    不由 `Settings` 兜。
    """
    with pytest.raises(ValidationError):
        build(identity_source=value)


#: 「刚好在闸口上」的取值。与 `_AGENT_EDGES` 同一形状：只测中间值测不出 `gt` 写成了 `ge`。
_AUTH_TTL_EDGES: tuple[tuple[str, object], ...] = (
    ("auth_session_ttl_seconds", 1),
    ("auth_session_ttl_seconds", 30 * 86400),
)

#: 越界值。`0` 那一族的失效形状写在用例里，因为它是这一族最难归因的配错。
_AUTH_TTL_VIOLATIONS: tuple[tuple[str, object], ...] = (
    ("auth_session_ttl_seconds", 0),
    ("auth_session_ttl_seconds", -1),
    ("auth_session_ttl_seconds", 30 * 86400 + 1),
)


@pytest.mark.parametrize(("field", "value"), _AUTH_TTL_EDGES)
def test_session_ttl_at_its_edges_is_accepted(field: str, value: object) -> None:
    assert getattr(build(**{field: value}), field) == value


@pytest.mark.parametrize(("field", "value"), _AUTH_TTL_VIOLATIONS)
def test_session_ttl_violations_name_the_field_they_came_from(field: str, value: object) -> None:
    """下界与上界各有名字，且都不是「够用就行」那一档。

    `AUTH_SESSION_TTL_SECONDS=0` 收下以后不是启动失败，是「签发一张已经过期的票」——
    症状是「登录 200，下一发 401」，与「接缝没开」「口令错」同形，是这一族最难归因的配错。
    上界 30 天是**有意的天花板**而不是余量：会话撤销只有三条通路（登出、登录期判停权、
    将来的离职重算），一条挂很久的票等于把「撤销立刻可见」那笔本钱靠 TTL 重新借出去。
    """
    with pytest.raises(ValidationError) as excinfo:
        build(**{field: value})

    assert field in str(excinfo.value)


def test_the_session_knobs_have_no_cross_field_constraint_to_reject() -> None:
    """登记一条**判定**而不是加一条闸：`Secure=False` 与 `session` 档同时出现是合法的。

    规矩 23 要求跨字段矛盾在构造期拒，而这一对不是矛盾——内网 http 部署就是这么跑的
    （理由与两处后果逐字写在 `core/config.py` 那两个字段之间）。本文件因此**故意**没有
    属于 `session` 档的 `_CONSTRAINED_PAIRS` 条目。这一发的价值是让「没有配套项」这件事
    有个可指认的地方：将来若引入「刷新窗口必须小于 TTL」一类配套项，要动的是 `Settings`
    的 `model_validator` **和这一发**（那时它应改成断 `ValidationError`，而不是继续不抛）。
    """
    build(identity_source="session", auth_cookie_secure=False, auth_session_ttl_seconds=30)


def test_the_agent_defaults_leave_room_for_the_llm_budget() -> None:
    """默认值本身必须过**每一道**跨字段闸，且新那一位的默认要钉住字面值。

    两个数各自合法而合起来配坏，是这一族校验唯一还没覆盖的形状：把
    `AGENT_TOTAL_BUDGET_SECONDS` 的默认调到 30 以下，进程照样起、`make test` 里除了这条
    没有一处会红，而线上每次问答都在第一次 `evaluate` 上被掐断。

    第二次加的那一道闸同样只在默认值上会配坏：把 `AGENT_TOOL_TIMEOUT_SECONDS` 的默认抬到
    180 以上，`make test` 里那两发 `_CONSTRAINED_PAIRS` 用例（显式传两个数）一字不动地继续绿，
    而全库默认形状变成「工具级超时永不触发」。所以这里除了比大小还钉 `== 30.0`——
    两段式：抬它是一次显式裁决，不是让默认漂移顺手溜过（`EVAL_GOLDEN_REVISION` 同族纪律）。
    """
    settings = build()

    assert settings.agent_total_budget_seconds > settings.llm_total_budget_seconds
    assert settings.agent_tool_timeout_seconds < settings.agent_total_budget_seconds
    assert settings.agent_tool_timeout_seconds == 30.0
    assert settings.agent_max_tool_calls == 3
