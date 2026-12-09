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
    app_host: str = "0.0.0.0"
    app_port: int = 8000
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
    llm_model: str = "qwen3.7-plus"
    embedding_model: str = "qwen3.7-text-embedding"
    embedding_dim: int = Field(default=1024, gt=0)
    rerank_model: str = "qwen3.7-text-rerank"
    ocr_model: str = "qwen3.5-ocr"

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

    # --- 企业微信 ---
    wecom_corp_id: str = ""
    wecom_agent_id: str = ""
    wecom_corp_secret: str = ""
    wecom_contact_secret: str = ""
    wecom_callback_token: str = ""
    wecom_callback_aes_key: str = ""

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
        return (
            f"mysql+aiomysql://{self.mysql_user}:{self.mysql_password}"
            f"@{self.mysql_host}:{self.mysql_port}/{self.mysql_database}?charset=utf8mb4"
        )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def mysql_sync_dsn(self) -> str:
        """Alembic 迁移用同步驱动，与运行时连接池互不干扰。"""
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
