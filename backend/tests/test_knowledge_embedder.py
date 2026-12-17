"""嵌入器：假嵌入器的确定性 / 归一化、dtype 映射、单例与路径校验（不需要 torch）。"""

from __future__ import annotations

import pathlib

import pytest

from app.knowledge.embedder import (
    FakeEmbedder,
    JinaClipEmbedder,
    _to_torch_dtype,
    build_embedder,
    get_embedder,
    reset_embedder,
)


class _FakeTorch:
    float16 = "float16-dtype"
    float32 = "float32-dtype"


def test_fake_embedder_is_deterministic_and_normalized() -> None:
    embedder = FakeEmbedder(dimension=64)
    first = embedder.encode_query("济南趵突泉门票多少钱")
    second = embedder.encode_query("济南趵突泉门票多少钱")
    assert first == second
    assert len(first) == 64
    assert abs(sum(value * value for value in first) - 1.0) < 1e-9
    assert embedder.encode_documents([]) == []
    assert len(embedder.encode_documents(["a", "b"])) == 2


def test_fake_embedder_prefers_texts_with_shared_characters() -> None:
    embedder = FakeEmbedder(dimension=128)
    query = embedder.encode_query("趵突泉门票")
    related = embedder.encode_documents(["趵突泉门票 40 元"])[0]
    unrelated = embedder.encode_documents(["把子肉肥而不腻"])[0]
    assert sum(a * b for a, b in zip(query, related)) > sum(a * b for a, b in zip(query, unrelated))


def test_to_torch_dtype_mapping() -> None:
    assert _to_torch_dtype(_FakeTorch, "float16") == "float16-dtype"
    assert _to_torch_dtype(_FakeTorch, "float32") == "float32-dtype"
    assert _to_torch_dtype(_FakeTorch, "fp32") == "float32-dtype"
    assert _to_torch_dtype(_FakeTorch, "auto") is None
    assert _to_torch_dtype(_FakeTorch, "") is None
    with pytest.raises(ValueError):
        _to_torch_dtype(_FakeTorch, "int8")


def test_build_embedder_fake_and_unknown_backend(tmp_path: pathlib.Path) -> None:
    embedder = build_embedder(backend="fake", model_path=tmp_path, dimension=32)
    assert isinstance(embedder, FakeEmbedder)
    assert embedder.dimension == 32
    with pytest.raises(ValueError):
        build_embedder(backend="remote", model_path=tmp_path)


def test_jina_embedder_rejects_missing_model_dir(tmp_path: pathlib.Path) -> None:
    embedder = JinaClipEmbedder(tmp_path / "not-exists")
    with pytest.raises(FileNotFoundError):
        embedder.encode_query("济南")


def test_get_embedder_singleton(monkeypatch, tmp_path: pathlib.Path) -> None:
    from app.config import get_settings

    monkeypatch.setenv("EMBEDDING_BACKEND", "fake")
    monkeypatch.setenv("EMBEDDING_DIM", "32")
    get_settings.cache_clear()
    reset_embedder()
    first = get_embedder()
    second = get_embedder()
    assert first is second
    assert first.dimension == 32
    reset_embedder()
    assert get_embedder() is not first
    reset_embedder()
    get_settings.cache_clear()
