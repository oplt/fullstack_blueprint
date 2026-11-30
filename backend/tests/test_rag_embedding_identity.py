from __future__ import annotations

from backend.modules.rag.embedding_registry import EmbeddingModelRegistry, EmbeddingModelSpec


def _spec(key: str, model: str, preprocessing: str = "unicode-nfc-v1") -> EmbeddingModelSpec:
    return EmbeddingModelSpec(
        key=key,
        provider="openai_compatible",
        model=model,
        model_version="v1",
        dimensions=1024,
        distance_metric="cosine",
        preprocessing_version=preprocessing,
        index_version="pgvector-fts-v1",
    )


def test_embedding_registry_resolves_exact_identity_not_first_entry() -> None:
    first = _spec("first", "model-a")
    second = _spec("second", "model-b")
    registry = EmbeddingModelRegistry([first, second])

    resolved = registry.resolve(
        provider=second.provider,
        model=second.model,
        model_version=second.model_version,
        dimensions=second.dimensions,
        distance_metric=second.distance_metric,
        preprocessing_version=second.preprocessing_version,
        index_version=second.index_version,
    )
    assert resolved.key == "second"


def test_embedding_registry_rejects_ambiguous_or_missing_identity() -> None:
    registry = EmbeddingModelRegistry([_spec("a", "model-a"), _spec("b", "model-b")])
    try:
        registry.resolve(
            provider="openai_compatible",
            model="missing",
            model_version="v1",
            dimensions=1024,
        )
    except RuntimeError as exc:
        assert "does not match exactly one" in str(exc)
    else:
        raise AssertionError("missing identity should fail closed")
