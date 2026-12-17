"""后端测试共享夹具。

约定：

- **不访问真实网络**：第三方 HTTP 一律用 ``httpx.MockTransport`` 注入；
- **不依赖 ``backend/.env``**：每个测试自动清空第三方密钥环境变量并重置
  ``get_settings()`` 缓存，保证测试从「什么都没配置」的干净状态开始；
- 导入路径由 ``pytest.ini`` 的 ``pythonpath = .`` 保证，测试里直接 ``import app.xxx``。

各模块测试的统一写法：

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["key"] == "test-amap-key-0123456789"
        return httpx.Response(200, json={"status": "1", "info": "OK", "infocode": "10000", ...})

    transport = httpx.MockTransport(handler)
    client = AmapClient("test-amap-key-0123456789", transport=transport)
    plan = await client.route("杭州西湖", "杭州东站")

工具工厂同样支持注入 transport，用于测试「模型 → 工具」这一层：

    tools = build_traffic_tools(service_config, transport=transport)
    payload = json.loads(await tools[1].ainvoke({"origin": "杭州西湖", "destination": "杭州东站"}))
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# 允许从仓库根目录运行：python -m pytest backend/tests
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.config import get_settings  # noqa: E402 - 必须在 sys.path 处理之后导入
from app.models.config import ServiceKeys, TravelConfig  # noqa: E402

__all__ = ["BACKEND_ROOT", "SECRET_ENV_NAMES"]

SECRET_ENV_NAMES = ("AMAP_API_KEY", "XINZHI_API_KEY", "TAVILY_API_KEY")


@pytest.fixture(autouse=True)
def _clean_service_env(monkeypatch: pytest.MonkeyPatch):
    """每个测试都从「未配置第三方密钥」的干净状态开始，并隔离环境变量。"""
    for name in SECRET_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _isolate_knowledge(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """知识库测试隔离：临时 Qdrant + 假嵌入 + 临时语料目录，绝不碰真实数据和模型。

    默认 ``RAG_ENABLED=0``：既有对话 / 工具测试流程不受检索节点影响；
    需要测 RAG 的用例自己把 ``RAG_ENABLED`` 打开（见 ``indexed_kb`` 夹具）。
    """
    monkeypatch.setenv("QDRANT_URL", "")
    monkeypatch.setenv("QDRANT_PATH", str(tmp_path / "qdrant"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "fake")
    monkeypatch.setenv("KNOWLEDGE_ROOT", str(tmp_path / "knowledge"))
    monkeypatch.setenv("RAG_ENABLED", "0")
    monkeypatch.setenv("RAG_WARMUP", "0")
    monkeypatch.setenv("RAG_MIN_SCORE", "0.0")
    monkeypatch.setenv("RAG_RELATIVE_CUTOFF", "0.5")
    get_settings.cache_clear()
    from app.knowledge.embedder import reset_embedder
    from app.knowledge.service import reset_knowledge_runtime

    reset_embedder()
    reset_knowledge_runtime()
    yield
    reset_knowledge_runtime()
    reset_embedder()
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _isolate_artifact_store(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """结构化数据（行程 / 预算 / 地图）测试隔离：用临时 SQLite，绝不写真实 backend/data。"""
    monkeypatch.setenv("CONVERSATION_DB_PATH", str(tmp_path / "conversations.db"))
    get_settings.cache_clear()
    from app.artifacts.store import get_artifact_store  # 延迟导入，避免无谓的模块加载
    from app.trips.store import get_trip_store

    get_artifact_store.cache_clear()
    get_trip_store.cache_clear()
    yield
    get_artifact_store.cache_clear()
    get_trip_store.cache_clear()


@pytest.fixture
def service_config() -> TravelConfig:
    """带三个假 Key 的请求配置（模拟前端设置页填了 Key）。"""
    return TravelConfig(
        services=ServiceKeys(
            amap_key="test-amap-key-0123456789",
            xinzhi_key="test-xinzhi-key-0123456789",
            tavily_key="test-tavily-key-0123456789",
        )
    )


@pytest.fixture
def empty_config() -> TravelConfig:
    """三个 Key 都没填的请求配置（工具不应注册）。"""
    return TravelConfig()


# ---------------------------------------------------------------------- #
# 知识库（RAG）夹具                                                       #
# ---------------------------------------------------------------------- #

SAMPLE_GUIDE = """# 济南测试攻略

## Day1｜泉水核心线

趵突泉门票 40 元，学生半价，尽量早上去避开人流。

## 必吃美食

把子肉肥而不腻，配米饭一绝；油旋酥脆葱香。
"""

SAMPLE_INSIGHTS = """# 泉城小记

清晨的趵突泉雾气很轻，三股泉眼翻涌不息，亭台回廊依泉而建，站在水边能听见水声。

傍晚走进曲水亭街，青石板路蜿蜒曲折，泉水顺着街巷流过民居门前，非常适合拍照。
"""


@pytest.fixture
def knowledge_docs(tmp_path, monkeypatch) -> "Path":
    """在临时目录造一套语料（攻略 + 心得 + cities.json），并让配置指向它。"""
    from pathlib import Path
    import json

    root = tmp_path / "knowledge"
    guide_dir = root / "Travel_Guide" / "jinan" / "docs"
    insights_dir = root / "Travel_Insights" / "Jinan" / "docs"
    guide_dir.mkdir(parents=True)
    insights_dir.mkdir(parents=True)
    (guide_dir / "济南测试攻略.md").write_text(SAMPLE_GUIDE, encoding="utf-8")
    (insights_dir / "泉城小记.md").write_text(SAMPLE_INSIGHTS, encoding="utf-8")
    (root / "cities.json").write_text(
        json.dumps([{"slug": "jinan", "name": "济南", "aliases": ["泉城"]}], ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setenv("KNOWLEDGE_ROOT", str(root))
    get_settings.cache_clear()
    return root


@pytest.fixture
def fake_embedder():
    """测试用假嵌入器（不加载 torch）。"""
    from app.knowledge.embedder import FakeEmbedder

    return FakeEmbedder(dimension=128)


@pytest.fixture
def indexed_kb(knowledge_docs, monkeypatch):
    """打开 RAG、入库临时语料，返回可用的 ``KnowledgeRuntime``。"""
    monkeypatch.setenv("RAG_ENABLED", "1")
    get_settings.cache_clear()
    from app.knowledge.ingest import ingest
    from app.knowledge.service import get_knowledge_runtime, reset_knowledge_runtime

    reset_knowledge_runtime()
    reports = ingest()
    assert sum(report.chunks for report in reports) > 0
    runtime = get_knowledge_runtime()
    assert runtime is not None
    yield runtime
    reset_knowledge_runtime()
