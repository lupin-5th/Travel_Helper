"""检索与融合：阈值、每类配额、MMR、城市过滤、预算、提示词渲染、失败降级。"""

from __future__ import annotations

from typing import Sequence

from app.knowledge.cities import CityRegistry
from app.knowledge.embedder import FakeEmbedder
from app.knowledge.retriever import (
    EMPTY_BLOCK,
    ERROR_BLOCK,
    KnowledgeRetriever,
    RetrievalSettings,
    build_query,
    format_prompt_block,
)
from app.knowledge.schemas import KnowledgeHit


class _StubStore:
    """按资料类型返回预设命中，记录 city 过滤参数。"""

    def __init__(self, hits: dict[str, list[KnowledgeHit]]) -> None:
        self._hits = hits
        self.last_city: str | None = None
        self.calls = 0

    def search(
        self,
        kind: str,
        vector: Sequence[float],
        *,
        limit: int,
        city: str | None = None,
        with_vectors: bool = False,
    ) -> list[KnowledgeHit]:
        self.calls += 1
        self.last_city = city
        return list(self._hits.get(kind, []))[:limit]


class _BrokenEmbedder(FakeEmbedder):
    def encode_query(self, text: str) -> list[float]:  # type: ignore[override]
        raise RuntimeError("embedding down")


def _hit(
    kind: str,
    text: str,
    score: float,
    *,
    section: str = "Day1",
    city: str = "济南",
    vector: tuple[float, ...] = (),
) -> KnowledgeHit:
    return KnowledgeHit(
        point_id=f"{kind}-{text[:6]}",
        kind=kind,
        city=city,
        doc="测试文档",
        section=section,
        text=text,
        score=score,
        vector=vector,
    )


def _registry() -> CityRegistry:
    return CityRegistry.load(__import__("pathlib").Path("/nonexistent-knowledge-root"))


def _retriever(
    hits: dict[str, list[KnowledgeHit]],
    *,
    settings: RetrievalSettings | None = None,
    embedder=None,
) -> tuple[KnowledgeRetriever, _StubStore]:
    store = _StubStore(hits)
    retriever = KnowledgeRetriever(
        embedder or FakeEmbedder(dimension=16),
        store,
        _registry(),
        settings=settings,
    )
    return retriever, store


def test_thresholds_drop_low_score_hits() -> None:
    hits = {
        "guide": [_hit("guide", "门票 40 元", 0.80), _hit("guide", "路线", 0.65), _hit("guide", "无关", 0.40)],
        "insights": [],
    }
    retriever, _ = _retriever(
        hits,
        settings=RetrievalSettings(top_k=4, min_score=0.5, relative_cutoff=0.75),
    )
    context = retriever.retrieve("济南门票多少钱")
    # 相对阈值 = top1 * 0.75 = 0.60：0.65 保留，0.40 丢弃
    assert [hit.score for hit in context.hits] == [0.80, 0.65]
    assert context.reason == "ok"


def test_all_filtered_reports_filtered_reason() -> None:
    hits = {"guide": [_hit("guide", "低分片段", 0.10)], "insights": []}
    retriever, _ = _retriever(hits, settings=RetrievalSettings(min_score=0.5))
    context = retriever.retrieve("济南门票")
    assert context.hits == []
    assert context.reason == "filtered"
    assert context.block == EMPTY_BLOCK


def test_per_kind_quota_and_merge_order() -> None:
    hits = {
        "guide": [_hit("guide", f"攻略{i}", 0.9 - i * 0.01) for i in range(3)],
        "insights": [_hit("insights", f"心得{i}", 0.85 - i * 0.01) for i in range(3)],
    }
    retriever, _ = _retriever(
        hits,
        settings=RetrievalSettings(top_k=10, per_kind_max=1, min_score=0.0, relative_cutoff=0.1, mmr_lambda=1.0),
    )
    context = retriever.retrieve("济南攻略")
    kinds = [hit.kind for hit in context.hits]
    assert kinds.count("guide") == 1
    assert kinds.count("insights") == 1


def test_mmr_prefers_diversity() -> None:
    hits = {
        "guide": [
            _hit("guide", "趵突泉门票四十元", 0.90, vector=(1.0, 0.0)),
            _hit("guide", "趵突泉门票价格", 0.88, vector=(0.99, 0.14)),
        ],
        "insights": [_hit("insights", "清晨的泉水声", 0.70, vector=(0.0, 1.0))],
    }
    retriever, _ = _retriever(
        hits,
        settings=RetrievalSettings(top_k=2, per_kind_max=3, min_score=0.0, relative_cutoff=0.1, mmr_lambda=0.7),
    )
    context = retriever.retrieve("济南门票")
    texts = {hit.text for hit in context.hits}
    assert "趵突泉门票四十元" in texts
    assert "清晨的泉水声" in texts  # 第二条选了多样的心得，而不是近似重复的攻略
    # MMR 只决定选哪几条，最终顺序仍按相关性降序（便于模型优先读到最相关的）
    assert [hit.score for hit in context.hits] == sorted(
        (hit.score for hit in context.hits), reverse=True
    )


def test_foreign_city_guard_skips_retrieval() -> None:
    hits = {"guide": [_hit("guide", "济南趵突泉门票 40 元", 0.9)], "insights": []}
    retriever, store = _retriever(hits)
    context = retriever.retrieve("杭州三天怎么玩")
    assert context.reason == "out-of-scope"
    assert context.hits == []
    assert "杭州" in context.block
    assert "未收录" in context.block
    assert store.calls == 0  # 守卫命中时不查 Qdrant


def test_foreign_city_guard_does_not_trigger_when_known_city_present() -> None:
    hits = {"guide": [_hit("guide", "济南趵突泉门票 40 元", 0.9)], "insights": []}
    retriever, store = _retriever(hits)
    context = retriever.retrieve("济南和杭州哪个更好玩")
    assert context.reason == "ok"
    assert store.last_city == "济南"


def test_context_budget_keeps_at_least_one_hit() -> None:
    hits = {"guide": [_hit("guide", "内容" * 200, 0.9)], "insights": []}
    retriever, _ = _retriever(
        hits,
        settings=RetrievalSettings(top_k=3, min_score=0.0, relative_cutoff=0.1, max_context_chars=50),
    )
    context = retriever.retrieve("济南")
    assert len(context.hits) == 1


def test_city_filter_is_passed_to_store() -> None:
    hits = {"guide": [], "insights": []}
    retriever, store = _retriever(hits)
    retriever.retrieve("济南有什么好玩的")
    assert store.last_city == "济南"
    # 未收录城市被守卫拦下：不再查 Qdrant（杭州不在 registry 里）
    calls_before = store.calls
    context = retriever.retrieve("杭州有什么好玩的")
    assert context.reason == "out-of-scope"
    assert store.calls == calls_before


def test_empty_store_returns_empty_block() -> None:
    retriever, _ = _retriever({"guide": [], "insights": []})
    context = retriever.retrieve("济南")
    assert context.reason == "empty"
    assert context.block == EMPTY_BLOCK
    assert context.attempted is True


def test_embedding_failure_degrades_to_error_block() -> None:
    retriever, _ = _retriever({"guide": [], "insights": []}, embedder=_BrokenEmbedder(dimension=16))
    context = retriever.retrieve("济南")
    assert context.reason == "unavailable"
    assert context.block == ERROR_BLOCK


def test_format_prompt_block_contains_rules_and_citations() -> None:
    block = format_prompt_block(
        [
            _hit("guide", "趵突泉门票 40 元。", 0.78, section="Day1｜泉水核心线"),
            _hit("insights", "清晨的泉水声。", 0.66, section=""),
        ]
    )
    assert "## 知识库参考" in block
    assert "[1] 攻略·济南 Day1｜泉水核心线" in block
    assert "[2] 心得·济南 测试文档" in block
    assert "过期" in block and "编造" in block


def test_build_query_uses_history_only_for_short_followup() -> None:
    from langchain_core.messages import HumanMessage

    long_query = build_query([HumanMessage(content="帮我规划济南两天的行程怎么安排")])
    assert long_query == "帮我规划济南两天的行程怎么安排"

    followup = build_query(
        [
            HumanMessage(content="帮我规划济南两天的行程"),
            HumanMessage(content="那门票呢？"),
        ]
    )
    assert "帮我规划济南两天的行程" in followup
    assert "那门票呢？" in followup

    disabled = build_query(
        [HumanMessage(content="帮我规划济南两天的行程"), HumanMessage(content="那门票呢？")],
        history_turns=0,
    )
    assert disabled == "那门票呢？"


def test_build_query_does_not_duplicate_repeated_question() -> None:
    from langchain_core.messages import HumanMessage

    repeated = build_query(
        [
            HumanMessage(content="趵突泉门票多少钱？"),
            HumanMessage(content="趵突泉门票多少钱？"),
        ]
    )
    assert repeated == "趵突泉门票多少钱？"
    # 11 字的问题本身是完整问题，即使上一轮有内容也不硬拼
    standalone = build_query(
        [
            HumanMessage(content="帮我规划济南两天的行程"),
            HumanMessage(content="趵突泉门票多少钱？"),
        ]
    )
    assert standalone == "趵突泉门票多少钱？"


def test_integration_with_real_index(indexed_kb) -> None:
    tickets = indexed_kb.retrieve("济南趵突泉门票多少钱")
    assert tickets.hits
    assert "门票" in tickets.hits[0].text or "40" in tickets.hits[0].text
    assert tickets.hits[0].kind == "guide"

    photos = indexed_kb.retrieve("济南适合拍照的老街")
    assert photos.hits
    assert any(hit.kind == "insights" for hit in photos.hits)
