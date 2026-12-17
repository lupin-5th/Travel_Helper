"""检索与融合：Query 向量化 → 两集合并行召回 → 阈值/配额 → MMR 去冗余 → 打包提示词块。

设计取舍（面试/答辩可直接讲）：

1. **两个集合按资料类型分**，城市靠 payload 过滤；这样「攻略（事实）」和「心得（体验）」
   可以分别设配额，回答时模型知道哪条是可执行信息、哪条只是别人的感受。
2. **相对阈值**：``score < top_score * relative_cutoff`` 的召回直接丢弃。绝对阈值在不同
   模型/语料上难调，相对阈值在小语料上也稳。
3. **MMR 去冗余**：同一篇攻略里相邻片段经常高度相似，MMR（λ=0.7）在相关性和多样性之间
   折中，避免上下文被同一段话占满。
4. **reranker 只留接口**：本项目语料只有十几个 chunk，cross-encoder 收益很小；本轮用
   「阈值 + 配额 + MMR」代替，后续接 rerank 时只替换 :meth:`KnowledgeRetriever._select`。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Sequence

from app.knowledge.cities import CityRegistry, detect_other_city
from app.knowledge.schemas import (
    KIND_GUIDE,
    KIND_INSIGHTS,
    KnowledgeContext,
    KnowledgeHit,
    kind_label,
)

__all__ = [
    "EMPTY_BLOCK",
    "ERROR_BLOCK",
    "OUT_OF_SCOPE_TEMPLATE",
    "KnowledgeRetriever",
    "RetrievalSettings",
    "build_query",
    "format_prompt_block",
]

logger = logging.getLogger(__name__)

EMPTY_BLOCK = """## 知识库参考（本轮已检索）
本轮没有检索到与问题相关的内容（可能是该城市或主题尚未收录）。涉及具体景点、票价、路线、
美食时，如实说明无法从本地资料库确认，不要编造。"""

ERROR_BLOCK = """## 知识库参考
本轮知识库检索失败（服务暂不可用）。涉及具体攻略、票价、路线等信息时，如实说明现在无法查询，
不要凭记忆编造精确信息。"""

OUT_OF_SCOPE_TEMPLATE = """## 知识库参考（本轮已检索）
用户问题里的城市「{city}」暂未收录到本地知识库（当前只收录：{covered}）。请明确告诉用户本地资料库
没有该城市的攻略 / 游记；可以基于通用知识给建议，但涉及具体票价、开放时间、路线时说明无法从资料库
确认，不要把其他城市的素材当成该城市的信息。"""

_HEADER = """## 知识库参考（本轮已检索）
以下片段来自**本地知识库**（真实游客攻略与游记，不是联网实时结果），回答时请遵守：

1. 涉及上述城市的景点、路线、美食、费用时，优先采用本段素材，并在句末用全角括号标注来源，
   例如「（攻略·济南 Day1｜泉水核心线）」「（心得·济南 泉城行记）」。
2. 攻略中的票价、开放时间、亮灯时间等可能已过期：给出时补一句「知识库整理，建议出行前核实」，
   必要时先用 tavily_search 核实；两者冲突时以工具核实结果为准。
3. 心得是游客的主观体验，只能作为氛围 / 体验参考，不要改写成确定的事实或价格。
4. 本段素材没有覆盖的信息，如实说明无法从本地资料库确认，不得编造。
5. 不要把素材原样贴给用户，要整理成自然中文（表格、清单可以）。
6. 若素材城市与用户问题中的城市不一致（例如问杭州但素材是济南），先说明资料库未收录该城市，不要混用。

### 检索到的片段"""


@dataclass(frozen=True)
class RetrievalSettings:
    """检索参数（来自 ``backend/.env``，测试可显式注入）。"""

    top_k: int = 4
    pool_size: int = 8
    per_kind_max: int = 3
    min_score: float = 0.30
    relative_cutoff: float = 0.75
    mmr_lambda: float = 0.7
    max_context_chars: int = 1600
    city_guard: bool = True


MIN_STANDALONE_QUERY_CHARS = 8
"""短于这个长度的用户消息视为「追问」，需要拼上一轮补全主语（中文问题普遍很短）。"""


def build_query(messages: Sequence[object], *, history_turns: int = 1) -> str:
    """从对话消息里拼出检索 query。

    默认用本轮用户消息；消息很短（<8 字，通常是「那门票呢？」这类追问）时，
    把上一轮用户消息拼在前面，避免 Query 没有主语。重复提问不会重复拼接。
    """
    from langchain_core.messages import HumanMessage

    users = [str(message.content).strip() for message in messages if isinstance(message, HumanMessage)]
    users = [text for text in users if text]
    if not users:
        return ""
    current = users[-1]
    if (
        len(current) >= MIN_STANDALONE_QUERY_CHARS
        or history_turns <= 0
        or len(users) < 2
    ):
        return current
    previous = users[-2][-200:]
    if previous == current:  # 同一句重复提问（重试 / 刷新），没必要拼两遍
        return current
    return f"{previous} {current}".strip()


def format_prompt_block(hits: Sequence[KnowledgeHit]) -> str:
    """命中片段 → 注入系统提示词的文本块。"""
    lines = [_HEADER, ""]
    for index, hit in enumerate(hits, start=1):
        lines.append(f"[{index}] {hit.citation}（相关度 {hit.score:.2f}）")
        lines.append(hit.text)
        lines.append("")
    return "\n".join(lines).strip()


class KnowledgeRetriever:
    """一次检索的完整流程（同步；调用方用 ``asyncio.to_thread`` 包一层）。"""

    def __init__(
        self,
        embedder,
        store,
        cities: CityRegistry,
        *,
        settings: RetrievalSettings | None = None,
    ) -> None:
        self._embedder = embedder
        self._store = store
        self._cities = cities
        self._settings = settings or RetrievalSettings()

    @property
    def settings(self) -> RetrievalSettings:
        return self._settings

    @property
    def cities(self) -> CityRegistry:
        return self._cities

    # ------------------------------------------------------------------ #
    # 主流程                                                              #
    # ------------------------------------------------------------------ #

    def retrieve(self, query: str) -> KnowledgeContext:
        """检索并返回可以直接注入提示词的上下文。"""
        started = time.monotonic()
        cleaned = " ".join((query or "").split())
        if not cleaned:
            return self._context(query or "", [], reason="empty", started=started)

        city = self._cities.find(cleaned) if self._settings.city_guard else None
        city_name = city.display if city else None

        # 城市守卫：问题点名了「知识库没收录」的常见城市 → 不检索，直接让模型如实说明。
        if city is None and self._settings.city_guard:
            other_city = detect_other_city(cleaned, self._cities)
            if other_city:
                covered = "、".join(item.display for item in self._cities.cities()) or "无"
                logger.info("知识库未收录城市「%s」，跳过检索（query=%r）", other_city, cleaned)
                return self._context(
                    cleaned,
                    [],
                    reason="out-of-scope",
                    started=started,
                    block_override=OUT_OF_SCOPE_TEMPLATE.format(city=other_city, covered=covered),
                )
        try:
            vector = self._embedder.encode_query(cleaned)
        except Exception:  # noqa: BLE001 - 嵌入失败按不可用处理，不影响对话
            logger.warning("Query 向量化失败", exc_info=True)
            return self._context(cleaned, [], reason="unavailable", started=started)

        try:
            hits = self._search_both_kinds(vector, city=city_name)
        except Exception:  # noqa: BLE001 - Qdrant 故障同样降级
            logger.warning("Qdrant 检索失败（city=%s）", city_name, exc_info=True)
            return self._context(cleaned, [], reason="unavailable", started=started)

        if not hits:
            return self._context(cleaned, [], reason="empty", started=started)

        selected = self._select(hits)
        if not selected:
            # 召回到了候选，但都没过阈值（分数太低）——如实告诉模型「没有相关内容」。
            return self._context(cleaned, [], reason="filtered", started=started, city=city_name)
        selected = self._fit_budget(selected)
        return self._context(cleaned, selected, reason="ok", started=started, city=city_name)

    # ------------------------------------------------------------------ #
    # 召回 / 融合                                                         #
    # ------------------------------------------------------------------ #

    def _search_both_kinds(self, vector: Sequence[float], *, city: str | None) -> list[KnowledgeHit]:
        settings = self._settings
        pool = max(settings.pool_size, settings.top_k, settings.per_kind_max)
        hits: list[KnowledgeHit] = []
        for kind in (KIND_GUIDE, KIND_INSIGHTS):
            hits.extend(
                self._store.search(
                    kind,
                    vector,
                    limit=pool,
                    city=city,
                    with_vectors=True,
                )
            )
        return hits

    def _select(self, hits: Sequence[KnowledgeHit]) -> list[KnowledgeHit]:
        """阈值 → 每类配额 → MMR。"""
        settings = self._settings
        ordered = sorted(hits, key=lambda hit: hit.score, reverse=True)
        top_score = ordered[0].score
        relative_floor = top_score * settings.relative_cutoff
        kept = [
            hit
            for hit in ordered
            if hit.score >= settings.min_score and hit.score >= relative_floor
        ]
        if not kept:
            return []

        # 每类保底配额：避免「心得」压掉「攻略」这类信息密度更高的素材。
        counters: dict[str, int] = {}
        capped: list[KnowledgeHit] = []
        for hit in kept:
            used = counters.get(hit.kind, 0)
            if used >= settings.per_kind_max:
                continue
            counters[hit.kind] = used + 1
            capped.append(hit)
        if not capped:
            return []

        candidates = capped[: max(settings.top_k, settings.pool_size)]
        if any(not hit.vector for hit in candidates):
            return candidates[: settings.top_k]
        # MMR 只负责「挑哪几条」；挑完再按分数重排，保证喂给模型的顺序是先相关后次要。
        return sorted(
            _mmr_select(candidates, settings.top_k, settings.mmr_lambda),
            key=lambda hit: hit.score,
            reverse=True,
        )

    def _fit_budget(self, hits: Sequence[KnowledgeHit]) -> list[KnowledgeHit]:
        """限制注入提示词的总字符数（保证至少保留 1 条）。"""
        budget = self._settings.max_context_chars
        kept: list[KnowledgeHit] = []
        used = 0
        for hit in hits:
            cost = len(hit.text) + len(hit.citation) + 32
            if kept and used + cost > budget:
                break
            kept.append(hit)
            used += cost
        return kept

    # ------------------------------------------------------------------ #
    # 上下文组装                                                          #
    # ------------------------------------------------------------------ #

    def _context(
        self,
        query: str,
        hits: Sequence[KnowledgeHit],
        *,
        reason: str,
        started: float,
        city: str | None = None,
        block_override: str | None = None,
    ) -> KnowledgeContext:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        if hits:
            block = format_prompt_block(hits)
            logger.info(
                "知识库检索：query=%r city=%s 命中 %d（%s）耗时 %dms",
                query,
                city,
                len(hits),
                "/".join(f"{kind_label(hit.kind)}{index + 1}" for index, hit in enumerate(hits)),
                elapsed_ms,
            )
        elif block_override is not None:
            block = block_override
        elif reason == "unavailable":
            block = ERROR_BLOCK
        else:
            block = EMPTY_BLOCK
            logger.info("知识库检索：query=%r city=%s 无命中（%s）耗时 %dms", query, city, reason, elapsed_ms)
        return KnowledgeContext(
            query=query,
            block=block,
            hits=list(hits),
            attempted=True,
            reason=reason,
            elapsed_ms=elapsed_ms,
        )


def _mmr_select(
    candidates: Sequence[KnowledgeHit],
    limit: int,
    lambda_: float,
) -> list[KnowledgeHit]:
    """最大边际相关性选择：``λ * relevance - (1-λ) * 与已选片段的最大相似度``。"""
    selected: list[KnowledgeHit] = []
    remaining = list(candidates)
    while remaining and len(selected) < limit:
        best: KnowledgeHit | None = None
        best_value = float("-inf")
        for candidate in remaining:
            redundancy = 0.0
            for chosen in selected:
                redundancy = max(redundancy, _dot(candidate.vector, chosen.vector))
            value = lambda_ * candidate.score - (1.0 - lambda_) * redundancy
            if value > best_value:
                best_value = value
                best = candidate
        if best is None:  # pragma: no cover - 理论上不可达
            break
        selected.append(best)
        remaining.remove(best)
    return selected


def _dot(left: Sequence[float], right: Sequence[float]) -> float:
    return float(sum(a * b for a, b in zip(left, right)))
