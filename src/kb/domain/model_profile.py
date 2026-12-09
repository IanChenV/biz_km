"""模型档位（Model Profile）。

设计约束，不可放宽：

1. **Embedding 不在 profile 里**。换 embedding 模型等于换语义空间，已有向量立刻失效，
   因此全系统只有一套向量口径，由 Settings 的 embedding_model / embedding_dim 决定。
   profile 只允许切换「生成模型」与「Rerank 模型」这两类可安全切换的东西。
2. profile 是值对象，frozen 且构造后不再改动：文本规整发生在 create()，
   __post_init__ 只做校验并抛错，不写回字段。
3. 本文件不依赖 FastAPI / SQLAlchemy / langchain，P1 建表后由 ORM 行转换而来。
"""

from __future__ import annotations

from dataclasses import dataclass, field

DEFAULT_PROFILE_ID = "default"
DEFAULT_PROFILE_NAME = "系统默认档位"

# 上下文预算的保护性上限，不是模型官方规格：实际送多少上下文由检索层的 token
# 预算决定，这里只防止超限内容整段进模型。数值需按所选模型在百炼控制台核实后
# 由管理员覆盖，不能当作事实写死。
DEFAULT_MAX_CONTEXT_TOKENS = 32768
DEFAULT_MAX_OUTPUT_TOKENS = 2048
DEFAULT_RERANK_TOP_N = 5

MIN_TEMPERATURE = 0.0
MAX_TEMPERATURE = 2.0


class ModelProfileError(ValueError):
    """档位字段非法。"""


def _clean(value: str, field_name: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ModelProfileError(f"{field_name} 不能为空")
    return stripped


@dataclass(frozen=True)
class ModelProfile:
    """一次问答所用的模型组合。"""

    profile_id: str
    display_name: str
    llm_model: str
    rerank_model: str
    temperature: float = 0.2
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    max_context_tokens: int = DEFAULT_MAX_CONTEXT_TOKENS
    rerank_top_n: int = DEFAULT_RERANK_TOP_N
    enable_thinking: bool = False
    is_enabled: bool = True
    # 生成模型不可用时的退路；留空表示不降级，直接失败（由调用方转成拒答）
    fallback_llm_model: str = ""
    # 管理员备注：这个档位为什么存在（成本/合规/质量取舍），进后台展示
    note: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        for name in ("profile_id", "display_name", "llm_model", "rerank_model"):
            if not getattr(self, name).strip():
                raise ModelProfileError(f"{name} 不能为空")

        if not MIN_TEMPERATURE <= self.temperature <= MAX_TEMPERATURE:
            raise ModelProfileError(
                f"temperature 必须在 {MIN_TEMPERATURE}~{MAX_TEMPERATURE} 之间，"
                f"当前为 {self.temperature}"
            )
        for name in ("max_output_tokens", "max_context_tokens", "rerank_top_n"):
            if getattr(self, name) <= 0:
                raise ModelProfileError(f"{name} 必须为正整数，当前为 {getattr(self, name)}")

        if self.max_output_tokens >= self.max_context_tokens:
            raise ModelProfileError("max_output_tokens 必须小于 max_context_tokens")
        if self.fallback_llm_model and self.fallback_llm_model.strip() == self.llm_model:
            raise ModelProfileError("fallback_llm_model 不能与 llm_model 相同，降级会自环")

    @classmethod
    def create(cls, **kwargs: object) -> ModelProfile:
        """规整文本字段后构造。构造出来的实例永不再改。"""
        cleaned = dict(kwargs)
        for name in ("profile_id", "display_name", "llm_model", "rerank_model"):
            raw = cleaned.get(name)
            if isinstance(raw, str):
                cleaned[name] = _clean(raw, name)
        fallback = cleaned.get("fallback_llm_model")
        if isinstance(fallback, str):
            cleaned["fallback_llm_model"] = fallback.strip()
        return cls(**cleaned)  # type: ignore[arg-type]

    @property
    def cache_key(self) -> str:
        """模型客户端按此键复用，避免每次请求重建连接。

        键里必须有**每一个影响请求形状的字段**，否则「同模型同温、只有输出上限不同」的两个
        档位会共享同一个客户端，其中一个拿到另一个的上限且零报错。`max_output_tokens` 是
        2026-12-09 补进来的（P4 生成层第一次消费这些参数时发现的缺口）。
        `max_context_tokens` 与 `rerank_*` 不在键里：前者只用于我们自己的预算算术、不进请求，
        后者打的是另一条通路（`llm/rerank.py`），不与 chat 客户端同源。
        """
        return (
            f"{self.llm_model}|{self.enable_thinking}|{self.temperature}|{self.max_output_tokens}"
        )

    @property
    def chat_token_budget(self) -> int:
        """扣除输出预留后，可用于提示词与检索片段的上下文余量。"""
        return self.max_context_tokens - self.max_output_tokens

    @property
    def has_fallback(self) -> bool:
        return bool(self.fallback_llm_model)


def build_default_profile(
    *,
    llm_model: str,
    rerank_model: str,
    temperature: float = 0.2,
    enable_thinking: bool = False,
    fallback_llm_model: str = "",
) -> ModelProfile:
    """由 Settings 构造兜底档位：知识库未显式绑定 profile 时使用。"""
    return ModelProfile.create(
        profile_id=DEFAULT_PROFILE_ID,
        display_name=DEFAULT_PROFILE_NAME,
        llm_model=llm_model,
        rerank_model=rerank_model,
        temperature=temperature,
        enable_thinking=enable_thinking,
        fallback_llm_model=fallback_llm_model,
    )
