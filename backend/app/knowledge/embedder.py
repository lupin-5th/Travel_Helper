"""文本嵌入：本地 JinaCLIP（多语言，1024 维）+ 测试用 FakeEmbedder。

## 为什么用 JinaCLIP 的文本塔

``embedding_model/`` 是 **jina-clip-v2**（多模态 CLIP）：文本塔是 jina-embeddings-v3 的
Jina-XLM-RoBERTa（89 种语言、8194 token、1024 维、Matryoshka），视觉塔是 EVA02-L14。
本项目 RAG 只用文本塔（图片检索留作后续扩展）。

## 两个关键工程处理

1. **LoRA 一次性合并**：checkpoint 的文本塔权重是 ``torch.nn.utils.parametrize`` 包装的
   LoRA（``retrieval.query``，rank=4，alpha=4 → scaling=1，只有 1 个适配器）。官方实现每次
   forward 都会靠 ``lora_forward`` 现场物化整张权重矩阵（embedding 250k×1024 + 24 层线性层），
   实测单条 query 要 1.5s。这里在加载后把适配器**加进基权重并清零适配器**，之后走普通前向：
   单条 query 0.23s，且输出与原实现逐位一致（delta = 0.0）。
2. **丢掉视觉塔**：文本检索不需要 EVA02，加载后释放，省约 1.2GB 内存。

## 首次运行需要在线的部分

模型代码（``jina-clip-implementation`` / ``jina-embeddings-v3`` / ``xlm-roberta-flash``）
通过 ``trust_remote_code`` 从 Hugging Face 拉取。本机 ``huggingface.co`` 的 TLS 不可达，
所以默认走镜像 ``HF_ENDPOINT=https://hf-mirror.com``（只拉几份 .py 和 config，几百 KB）；
拉过一次后走 transformers 的模块缓存，``EMBEDDING_OFFLINE=true`` 即可完全离线。
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import threading
from pathlib import Path
from typing import Protocol, Sequence, runtime_checkable

from app.knowledge.schemas import EMBEDDING_MODEL_ID

__all__ = [
    "EMBEDDING_DIM",
    "Embedder",
    "FakeEmbedder",
    "JinaClipEmbedder",
    "build_embedder",
    "get_embedder",
    "reset_embedder",
]

logger = logging.getLogger(__name__)

EMBEDDING_DIM = 1024
"""JinaCLIP 文本塔输出维度（Matryoshka，可按 32/64/.../1024 截断，这里用满维）。"""


@runtime_checkable
class Embedder(Protocol):
    """嵌入器协议：生产用 :class:`JinaClipEmbedder`，测试注入 :class:`FakeEmbedder`。"""

    model_id: str
    dimension: int

    def encode_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """编码「资料」（不加查询指令）。"""

    def encode_query(self, text: str) -> list[float]:
        """编码「查询」（加 retrieval.query 指令）。"""


def _l2_normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if norm <= 0:
        return vector
    return [value / norm for value in vector]


class FakeEmbedder:
    """确定性假嵌入器（测试专用，不加载 torch）。

    用「字符 unigram + bigram 哈希到桶」的方式生成向量：共享字符越多的文本越相似，
    足以验证检索/融合/阈值等逻辑，且完全可复现。
    """

    def __init__(self, *, dimension: int = 128, model_id: str = "fake-embedder") -> None:
        self.model_id = model_id
        self.dimension = dimension

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        cleaned = "".join(str(text).split()).lower()
        for index, char in enumerate(cleaned):
            token = char
            bucket = int.from_bytes(hashlib.sha256(token.encode("utf-8")).digest()[:4], "big")
            vector[bucket % self.dimension] += 1.0
            if index + 1 < len(cleaned):
                bigram = cleaned[index : index + 2]
                bucket = int.from_bytes(
                    hashlib.sha256(bigram.encode("utf-8")).digest()[:4], "big"
                )
                vector[bucket % self.dimension] += 1.0
        return _l2_normalize(vector)

    def encode_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def encode_query(self, text: str) -> list[float]:
        return self._vector(text)


class JinaClipEmbedder:
    """本地 JinaCLIP 文本嵌入（CPU 推理，懒加载）。

    ``dtype`` 默认 ``float32``：单条 query 0.23s、11 个片段入库约 30s、内存约 3.8GB。
    ``float16`` 内存只要 1.7GB（适合和 Ollama 抢内存的机器）、单条 query 0.68s，但**长文本
    批量编码会慢很多**（CPU fp16 走 fallback，整库入库从 30s 变成 3 分钟），所以只作为可选项。
    两者输出的向量余弦 0.9995+，检索分数差 ≤0.0002。换精度后建议 ``--recreate`` 重建索引。
    """

    model_id = EMBEDDING_MODEL_ID
    dimension = EMBEDDING_DIM

    def __init__(
        self,
        model_path: Path,
        *,
        dtype: str = "float32",
        hf_endpoint: str = "https://hf-mirror.com",
        offline: bool = False,
        threads: int = 8,
        batch_size: int = 16,
    ) -> None:
        self.model_path = Path(model_path)
        self.dtype = dtype
        self.hf_endpoint = hf_endpoint.strip()
        self.offline = offline
        self.threads = threads
        self.batch_size = batch_size
        self._model = None
        self._tokenizer = None
        self._inference_lock = threading.Lock()
        self._load_lock = threading.Lock()

    # ------------------------------------------------------------------ #
    # 加载                                                                #
    # ------------------------------------------------------------------ #

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        with self._load_lock:
            if self._model is not None:  # 双检：并发首个请求只加载一次
                return
            self._load()

    def _load(self) -> None:
        if not self.model_path.is_dir():
            raise FileNotFoundError(f"embedding_model 目录不存在：{self.model_path}")

        # 必须在 transformers / huggingface_hub 首次 import 前设置。
        if self.hf_endpoint:
            os.environ.setdefault("HF_ENDPOINT", self.hf_endpoint)
        if self.offline:
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

        import torch  # 延迟导入：不加载模型时（测试 / chat 不用 RAG）不付这份开销

        torch.set_num_threads(max(1, self.threads))
        torch_dtype = _to_torch_dtype(torch, self.dtype)

        from transformers import AutoModel, AutoTokenizer

        logger.info(
            "加载本地嵌入模型：%s（dtype=%s，首次可能需要从镜像拉取模型代码）",
            self.model_path,
            self.dtype,
        )
        kwargs = {"trust_remote_code": True}
        if torch_dtype is not None:
            kwargs["torch_dtype"] = torch_dtype
        model = AutoModel.from_pretrained(str(self.model_path), **kwargs)
        model.eval()
        merged = _merge_lora_adapters(model)
        logger.info("LoRA 已合并进基权重：%d 个权重矩阵", merged)

        # 文本检索只走文本塔：关掉默认适配器（已合并，无需再乘 LoRA），并释放视觉塔。
        text_tower = getattr(model, "text_model", None)
        if text_tower is not None:
            text_tower._default_loraid = None
            text_tower._supports_lora = False
        if getattr(model, "vision_model", None) is not None:
            model.vision_model = None
        tokenizer = AutoTokenizer.from_pretrained(str(self.model_path), trust_remote_code=True)

        model.to("cpu")
        self._model = model
        self._tokenizer = tokenizer
        logger.info(
            "嵌入模型就绪：%s（%d 维，%s，CPU %d 线程）",
            self.model_id,
            self.dimension,
            self.dtype,
            self.threads,
        )

    # ------------------------------------------------------------------ #
    # 编码                                                                #
    # ------------------------------------------------------------------ #

    def _encode(self, texts: Sequence[str], *, task: str | None) -> list[list[float]]:
        cleaned = [text.strip() for text in texts]
        if not cleaned:
            return []
        self._ensure_loaded()
        assert self._model is not None
        with self._inference_lock:
            import numpy as np

            result = self._model.encode_text(
                list(cleaned),
                task=task,
                batch_size=self.batch_size,
                normalize_embeddings=True,
                convert_to_numpy=True,
            )
            array = np.asarray(result, dtype=np.float32)
            if array.ndim == 1:  # 单条输入时官方实现返回一维
                array = array.reshape(1, -1)
            return [[float(value) for value in row] for row in array]

    def encode_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """资料侧编码：不加查询指令（官方 README 的语料编码方式）。"""
        return self._encode(texts, task=None)

    def encode_query(self, text: str) -> list[float]:
        """查询侧编码：加 ``retrieval.query`` 指令（非对称检索）。"""
        rows = self._encode([text], task="retrieval.query")
        return rows[0] if rows else [0.0] * self.dimension

    # ------------------------------------------------------------------ #
    # 运维                                                                #
    # ------------------------------------------------------------------ #

    def warmup(self) -> None:
        """预加载模型（启动时后台线程调用，避免首个请求等十几秒）。"""
        self._ensure_loaded()
        self.encode_query("预热")


def _to_torch_dtype(torch, dtype: str):
    """把配置里的 dtype 字符串映射成 ``torch.dtype``；``auto`` 返回 ``None``（交给 transformers）。"""
    mapping = {
        "float16": torch.float16,
        "fp16": torch.float16,
        "float32": torch.float32,
        "fp32": torch.float32,
    }
    key = (dtype or "").strip().lower()
    if key in ("", "auto"):
        return None
    if key not in mapping:
        raise ValueError(f"不支持的 EMBEDDING_DTYPE：{dtype}（可选 float16 / float32 / auto）")
    return mapping[key]


def _merge_lora_adapters(model) -> int:
    """把 ``torch.nn.utils.parametrize`` 的 LoRA 增量合并进 ``.original`` 基权重。

    jina 的实现里 parametrization 的 ``forward`` 是恒等（返回 X），LoRA 增量只在
    ``lora_forward(X, task_id)`` 里现场计算；因此这里手动按公式合并：

    - 线性层：``W += scaling * (B @ A)``（A: ``[rank, in]``，B: ``[out, rank]``）
    - embedding：``W += scaling * (A @ B)``（A: ``[vocab, rank]``，B: ``[rank, dim]``）
      —— 25 万行不能一次性物化，按行分块加，峰值内存只多几 MB。

    增量在 **float32** 里算完再写回基权重（float16 模型也不会累积精度误差）。
    合并后把 ``lora_A/B`` 清零：即使后续还有代码路径传了 task_id，增量也是 0，结果不变。
    """
    import torch
    from torch import nn

    merged = 0
    with torch.no_grad():
        for module in model.modules():
            parametrizations = getattr(module, "parametrizations", None)
            if parametrizations is None or "weight" not in parametrizations._modules:
                continue
            weight_list = parametrizations.weight
            lora = weight_list[0]
            base = weight_list.original
            scaling = float(getattr(lora, "scaling", 1.0))
            a = lora.lora_A[0].float()
            b = lora.lora_B[0].float()
            if isinstance(module, nn.Embedding):
                step = 16384
                for start in range(0, base.shape[0], step):
                    end = min(start + step, base.shape[0])
                    delta = torch.matmul(a[start:end], b) * scaling
                    base.data[start:end] += delta.to(base.dtype)
            else:
                delta = torch.matmul(b, a) * scaling
                base.data += delta.to(base.dtype)
            lora.lora_A.data.zero_()
            lora.lora_B.data.zero_()
            merged += 1
    return merged


def build_embedder(
    *,
    backend: str,
    model_path: Path,
    dimension: int = EMBEDDING_DIM,
    dtype: str = "float32",
    hf_endpoint: str = "https://hf-mirror.com",
    offline: bool = False,
    threads: int = 8,
) -> Embedder:
    """按配置构造嵌入器；``backend="fake"`` 时返回测试用假嵌入器。"""
    if backend == "fake":
        return FakeEmbedder(dimension=dimension)
    if backend != "local":
        raise ValueError(f"未知的嵌入后端：{backend}")
    return JinaClipEmbedder(
        model_path,
        dtype=dtype,
        hf_endpoint=hf_endpoint,
        offline=offline,
        threads=threads,
    )


_embedder_cache: dict[tuple, Embedder] = {}
_embedder_lock = threading.Lock()


def get_embedder(settings=None) -> Embedder:
    """进程级单例（同一份配置只加载一次模型）。"""
    from app.config import get_settings

    settings = settings or get_settings()
    key = (
        settings.embedding_backend,
        str(settings.embedding_model_dir),
        settings.embedding_dim,
        settings.embedding_dtype,
        settings.hf_endpoint,
        settings.embedding_offline,
        settings.embedding_threads,
    )
    with _embedder_lock:
        cached = _embedder_cache.get(key)
        if cached is not None:
            return cached
        embedder = build_embedder(
            backend=settings.embedding_backend,
            model_path=settings.embedding_model_dir,
            dimension=settings.embedding_dim,
            dtype=settings.embedding_dtype,
            hf_endpoint=settings.hf_endpoint,
            offline=settings.embedding_offline,
            threads=settings.embedding_threads,
        )
        _embedder_cache[key] = embedder
        return embedder


def reset_embedder() -> None:
    """清空单例（测试用）。"""
    with _embedder_lock:
        _embedder_cache.clear()
