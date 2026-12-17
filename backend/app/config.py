"""后端配置。

所有密钥 / 私有地址都从 **被 git 忽略** 的 ``backend/.env`` 读取（模板见
``backend/.env.example``），源码里不出现任何真实密钥。

优先级：前端随请求带来的配置 > ``backend/.env`` 里的服务端默认值 > 代码里的兜底默认值。
前端没填某个字段时自动回退到服务端默认值，所以只改 ``.env`` 也能跑通对话。

新增配置项（例如后续接入高德 / 心知天气 / Tavily / Qdrant）直接加在这里，
并在 ``backend/.env.example`` 里补一行说明即可。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[1]
"""``backend/`` 目录（与启动时的工作目录无关，保证 ``.env`` 路径稳定）。"""

REPO_ROOT = BACKEND_ROOT.parent
"""仓库根目录（``knowledge/``、``embedding_model/`` 都在这里）。"""

ENV_FILE = BACKEND_ROOT / ".env"

ProviderId = Literal["ollama", "siliconflow"]
"""模型供应商标识，与前端 ``ProviderId`` 保持一致。"""

EmbeddingBackend = Literal["local", "fake"]
"""嵌入后端：``local`` = 本地 JinaCLIP，``fake`` = 测试用确定性假嵌入。"""


def _resolve_repo_path(value: str, default: Path) -> Path:
    """把 ``.env`` 里的相对路径解析到仓库根目录。"""
    cleaned = (value or "").strip()
    if not cleaned:
        return default
    path = Path(cleaned).expanduser()
    return path if path.is_absolute() else (REPO_ROOT / path)

MIN_WINDOW_TOKENS = 2000
"""上下文窗口下限：再小连系统提示词 + 摘要 + 当前消息都放不下。"""

MAX_WINDOW_TOKENS = 8_000_000
"""上下文窗口上限：防止误配置成天文数字。"""


class Settings(BaseSettings):
    """服务端配置：环境变量 > ``backend/.env`` > 默认值。"""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---- 服务 ----
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # ---- 模型供应商默认值（请求里没填时使用）----
    default_provider: ProviderId = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = ""
    ollama_num_ctx: int = 4096
    siliconflow_base_url: str = "https://api.siliconflow.cn/v1"
    siliconflow_api_key: SecretStr = SecretStr("")
    siliconflow_model: str = ""

    # ---- 模型调用 ----
    llm_temperature: float = 0.6
    llm_timeout_seconds: float = 120.0

    # ---- 多轮对话 / 上下文窗口 ----
    conversation_db_path: str = "data/conversations.db"
    context_window_tokens: int = Field(default=1_000_000, ge=MIN_WINDOW_TOKENS, le=MAX_WINDOW_TOKENS)
    context_trigger_fraction: float = Field(default=0.8, gt=0, le=1)
    context_keep_fraction: float = Field(default=0.3, gt=0, le=1)
    context_summary_max_tokens: int = Field(default=4000, ge=128)
    context_summary_input_tokens: int = Field(default=8000, ge=512)

    # ---- 第三方服务（Agent 工具：高德地图 / 心知天气 / Tavily 搜索）----
    # Key 优先级：请求体 config.services.* > backend/.env > 空。
    # 留空时对应工具不会注册，Agent 只靠模型自身知识回答。
    amap_api_key: SecretStr = SecretStr("")
    amap_base_url: str = "https://restapi.amap.com"
    xinzhi_api_key: SecretStr = SecretStr("")
    xinzhi_base_url: str = "https://api.seniverse.com"
    tavily_api_key: SecretStr = SecretStr("")
    tavily_base_url: str = "https://api.tavily.com"
    # 第三方接口 HTTP 超时（秒）：工具在对话流里同步执行，不能等太久
    third_party_timeout_seconds: float = Field(default=15.0, gt=0, le=120)

    # ---- 结构化数据（行程 / 预算 / 地图）----
    # 回答流结束后，用模型从本轮对话提取结构化行程 / 预算（前端行程页、预算页展示）。
    # 关闭后只有模型主动调用 save_itinerary / save_budget 工具时才有结构化数据。
    artifact_extraction_enabled: bool = True
    artifact_extraction_timeout_seconds: float = Field(default=30.0, gt=0, le=180)
    # 根据行程自动生成地图点位与路线（需要请求里或 backend/.env 中有高德 Key）
    artifact_map_enabled: bool = True
    artifact_map_timeout_seconds: float = Field(default=20.0, gt=0, le=180)
    artifact_map_max_points: int = Field(default=20, ge=1, le=50)
    artifact_map_max_route_segments: int = Field(default=8, ge=0, le=30)

    # ---- 知识库（RAG：攻略 / 心得）----
    # 两个 Qdrant 集合：攻略（knowledge/Travel_Guide）与心得（knowledge/Travel_Insights），
    # 城市放在 payload 里过滤。QDRANT_URL 为空时退回 QDRANT_PATH 本地嵌入式模式。
    rag_enabled: bool = True
    rag_warmup: bool = True
    knowledge_root: str = ""
    embedding_model_path: str = ""
    embedding_backend: EmbeddingBackend = "local"
    embedding_dim: int = Field(default=1024, ge=8, le=4096)
    embedding_dtype: str = "float32"
    """float32（默认）内存约 3.8GB / query 0.25s；float16 内存 1.7GB / query 0.7s，但入库明显更慢。"""
    embedding_threads: int = Field(default=8, ge=1, le=64)
    embedding_offline: bool = False
    hf_endpoint: str = "https://hf-mirror.com"
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_path: str = ""
    qdrant_api_key: SecretStr = SecretStr("")
    qdrant_collection_guide: str = "travel_guide"
    qdrant_collection_insights: str = "travel_insights"
    rag_qdrant_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    rag_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    rag_top_k: int = Field(default=4, ge=1, le=20)
    rag_pool_size: int = Field(default=8, ge=1, le=50)
    rag_per_kind_max: int = Field(default=3, ge=1, le=10)
    rag_min_score: float = Field(default=0.30, ge=-1.0, le=1.0)
    rag_relative_cutoff: float = Field(default=0.75, gt=0, le=1)
    rag_mmr_lambda: float = Field(default=0.7, ge=0, le=1)
    rag_max_context_chars: int = Field(default=1600, ge=200, le=8000)
    rag_query_history_turns: int = Field(default=1, ge=0, le=5)
    rag_city_guard: bool = True

    # ---- 日志 ----
    log_level: str = "INFO"

    @model_validator(mode="after")
    def _check_context_fractions(self) -> Settings:
        if self.context_keep_fraction >= self.context_trigger_fraction:
            raise ValueError("CONTEXT_KEEP_FRACTION 必须小于 CONTEXT_TRIGGER_FRACTION")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        """逗号分隔的来源列表。"""
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def knowledge_root_dir(self) -> Path:
        """语料目录（默认仓库根目录下的 ``knowledge/``）。"""
        return _resolve_repo_path(self.knowledge_root, REPO_ROOT / "knowledge")

    @property
    def embedding_model_dir(self) -> Path:
        """本地嵌入模型目录（默认仓库根目录下的 ``embedding_model/``）。"""
        return _resolve_repo_path(self.embedding_model_path, REPO_ROOT / "embedding_model")

    def known_secrets(self) -> list[str]:
        """服务端已配置的密钥明文，仅用于日志 / 错误信息脱敏。"""
        candidates = (
            self.siliconflow_api_key,
            self.amap_api_key,
            self.xinzhi_api_key,
            self.tavily_api_key,
            self.qdrant_api_key,
        )
        return [value.get_secret_value() for value in candidates if value.get_secret_value()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """进程内只解析一次 ``.env``。"""
    return Settings()
