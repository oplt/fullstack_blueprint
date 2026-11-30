from __future__ import annotations

import hashlib
import importlib.util
import json
from dataclasses import asdict, dataclass

from sqlalchemy import text

from backend.core.config import settings
from backend.modules.rag.contracts import resolve_reranker_mode


@dataclass(frozen=True, slots=True)
class ComponentConfig:
    def canonical_provenance_dict(self) -> dict:
        return asdict(self)

    def fingerprint(self) -> str:
        payload = json.dumps(
            self.canonical_provenance_dict(), sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(payload.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class ParsingConfig(ComponentConfig):
    parser_version: str
    pdf_parser: str
    unicode_normalization: str = "NFC"
    text_decode_max_replacement_ratio: float = 0.02
    pdf_ocr_enabled: bool = False
    pdf_ocr_min_text_chars: int = 40
    pdf_text_quality_threshold: float = 0.65
    pdf_table_extraction_enabled: bool = False
    pdf_header_footer_suppression: bool = True


@dataclass(frozen=True, slots=True)
class ChunkingConfig(ComponentConfig):
    chunker_version: str
    policy_version: str
    chunk_size: int
    chunk_overlap: int
    parent_window_size: int


@dataclass(frozen=True, slots=True)
class EmbeddingConfig(ComponentConfig):
    provider: str
    model: str
    model_version: str | None
    dimensions: int
    preprocessing_version: str


@dataclass(frozen=True, slots=True)
class RetrievalConfig(ComponentConfig):
    algorithm_version: str
    index_version: str
    fusion_method: str
    rrf_k: int
    dense_candidates: int
    lexical_candidates: int
    top_k: int
    score_threshold: float
    parent_context_enabled: bool
    retrieval_branch_concurrency: int = 2
    query_variant_concurrency: int = 3
    pgvector_iterative_scan: bool = False


@dataclass(frozen=True, slots=True)
class RerankingConfig(ComponentConfig):
    enabled: bool
    heuristic_enabled: bool
    max_depth: int
    # Intent-specific depth overrides; missing intents fall back to max_depth.
    # FACT is forced to 0 by the planner regardless of this map.
    intent_depth_overrides: dict[str, int] | None = None
    mode: str | None = None
    model: str = ""
    timeout_seconds: float = 2.0


@dataclass(frozen=True, slots=True)
class GenerationConfig(ComponentConfig):
    max_context_tokens: int
    context_overlap_dedupe_threshold: float
    context_ordering_policy: str = "relevance"


@dataclass(frozen=True, slots=True)
class SynthesisConfig(ComponentConfig):
    passages_per_document: int
    reduce_token_budget: int
    batch_size: int


@dataclass(frozen=True, slots=True)
class EvaluationConfig(ComponentConfig):
    """Offline evaluation harness identity; never affects live retrieval answers."""

    schema_version: int = 1
    end_to_end_qrels_version: str = "fixture-v1"


SUPPORTED_VECTOR_BACKENDS = frozenset({"pgvector"})
SUPPORTED_FUSION_METHODS = frozenset({"rrf"})
SUPPORTED_PDF_PARSERS = frozenset({"auto", "pymupdf", "pypdf", "docling"})


@dataclass(frozen=True, slots=True)
class RagConfig:
    enabled: bool
    vector_backend: str
    embedding_provider: str
    embedding_model: str
    embedding_dimensions: int
    chunk_size: int
    chunk_overlap: int
    top_k: int
    score_threshold: float
    max_context_tokens: int
    allowed_file_types: tuple[str, ...]
    max_file_bytes: int
    malware_scan_enabled: bool = False
    malware_scan_required: bool = False
    malware_scanner: str = "none"
    docling_enabled: bool = False
    embedding_model_version: str | None = None
    embedding_preprocessing_version: str = "unicode-nfc-v1"
    embedding_query_instruction: str = ""
    rerank_enabled: bool = False
    rerank_heuristic_enabled: bool = False
    rerank_max_depth: int = 40
    rerank_mode: str | None = None
    rerank_model: str = ""
    rerank_timeout_seconds: float = 2.0
    context_overlap_dedupe_threshold: float = 0.8
    context_ordering_policy: str = "relevance"
    pdf_ocr_enabled: bool = False
    pdf_ocr_min_text_chars: int = 40
    pdf_text_quality_threshold: float = 0.65
    pdf_table_extraction_enabled: bool = False
    pdf_header_footer_suppression: bool = True
    text_decode_max_replacement_ratio: float = 0.02
    unicode_normalization: str = "NFC"
    rerank_intent_depth_overrides: dict[str, int] | None = None
    dense_candidates: int = 40
    lexical_candidates: int = 40
    fusion_method: str = "rrf"
    rrf_k: int = 60
    source_max_chunks_per_document: int = 3
    evidence_top_k: int = 12
    synthesis_max_documents: int = 25
    synthesis_reduce_token_budget: int = 6000
    synthesis_batch_size: int = 8
    synthesis_async_document_threshold: int = 8
    synthesis_passages_per_document: int = 3
    parent_context_enabled: bool = False
    retrieval_branch_concurrency: int = 2
    query_variant_concurrency: int = 3
    pdf_parser: str = "auto"
    retrieval_algorithm_version: str = "hybrid-rrf-v2"
    chunker_version: str = "structure-v2"
    chunk_policy_version: str = "structure-v2"
    parent_window_size: int = 3
    parser_version: str = "pdf-auto-v1"
    index_version: str = "pgvector-fts-v1"
    expected_vector_dimensions: int = 1536
    require_ann_index: bool = False
    pgvector_iterative_scan: bool = False
    exact_vector_fallback_max_rows: int = 5000
    retrieval_cache_artifact_version: str = "v2"
    max_document_pages: int = 2000
    max_document_characters: int = 5_000_000
    max_ingestion_chunks: int = 2000
    max_ingestion_tokens: int = 1_000_000

    @property
    def parsing(self) -> ParsingConfig:
        return ParsingConfig(
            self.parser_version,
            self.pdf_parser,
            unicode_normalization=self.unicode_normalization,
            text_decode_max_replacement_ratio=self.text_decode_max_replacement_ratio,
            pdf_ocr_enabled=self.pdf_ocr_enabled,
            pdf_ocr_min_text_chars=self.pdf_ocr_min_text_chars,
            pdf_text_quality_threshold=self.pdf_text_quality_threshold,
            pdf_table_extraction_enabled=self.pdf_table_extraction_enabled,
            pdf_header_footer_suppression=self.pdf_header_footer_suppression,
        )

    @property
    def chunking(self) -> ChunkingConfig:
        return ChunkingConfig(
            self.chunker_version,
            self.chunk_policy_version,
            self.chunk_size,
            self.chunk_overlap,
            self.parent_window_size,
        )

    @property
    def embedding(self) -> EmbeddingConfig:
        return EmbeddingConfig(
            self.embedding_provider,
            self.embedding_model,
            self.embedding_model_version,
            self.embedding_dimensions,
            self.embedding_preprocessing_version,
        )

    @property
    def retrieval(self) -> RetrievalConfig:
        return RetrievalConfig(
            self.retrieval_algorithm_version,
            self.index_version,
            self.fusion_method,
            self.rrf_k,
            self.dense_candidates,
            self.lexical_candidates,
            self.top_k,
            self.score_threshold,
            self.parent_context_enabled,
            self.retrieval_branch_concurrency,
            self.query_variant_concurrency,
            self.pgvector_iterative_scan,
        )

    @property
    def reranking(self) -> RerankingConfig:
        return RerankingConfig(
            self.rerank_enabled,
            self.rerank_heuristic_enabled,
            self.rerank_max_depth,
            intent_depth_overrides=self.rerank_intent_depth_overrides,
            mode=self.rerank_mode,
            model=self.rerank_model,
            timeout_seconds=self.rerank_timeout_seconds,
        )

    @property
    def generation(self) -> GenerationConfig:
        return GenerationConfig(
            self.max_context_tokens,
            self.context_overlap_dedupe_threshold,
            context_ordering_policy=self.context_ordering_policy,
        )

    @property
    def synthesis(self) -> SynthesisConfig:
        return SynthesisConfig(
            self.synthesis_passages_per_document,
            self.synthesis_reduce_token_budget,
            self.synthesis_batch_size,
        )

    @property
    def evaluation(self) -> EvaluationConfig:
        return EvaluationConfig()

    @classmethod
    def from_settings(cls) -> RagConfig:
        raw_types = settings.RAG_ALLOWED_FILE_TYPES.strip()
        allowed = tuple(t.strip().lower() for t in raw_types.split(",") if t.strip())
        embedding_provider = (
            settings.RAG_EMBEDDING_PROVIDER.strip() or settings.AI_EMBEDDING_PROVIDER
        ).lower()
        return cls(
            enabled=settings.RAG_ENABLED,
            vector_backend=settings.RAG_VECTOR_BACKEND.lower(),
            embedding_provider=embedding_provider,
            embedding_model=settings.RAG_EMBEDDING_MODEL,
            embedding_model_version=settings.RAG_EMBEDDING_MODEL_VERSION or None,
            embedding_dimensions=settings.RAG_EMBEDDING_DIMENSIONS,
            embedding_preprocessing_version=settings.RAG_EMBEDDING_PREPROCESSING_VERSION,
            embedding_query_instruction=settings.RAG_EMBEDDING_QUERY_INSTRUCTION.strip(),
            chunk_size=settings.RAG_CHUNK_SIZE,
            chunk_overlap=settings.RAG_CHUNK_OVERLAP,
            top_k=settings.RAG_TOP_K,
            score_threshold=settings.RAG_SCORE_THRESHOLD,
            rerank_enabled=settings.RAG_RERANK_ENABLED,
            rerank_heuristic_enabled=settings.RAG_RERANK_HEURISTIC_ENABLED,
            rerank_max_depth=max(0, settings.RAG_RERANK_MAX_DEPTH),
            rerank_mode=settings.RAG_RERANK_MODE,
            rerank_model=settings.RAG_RERANK_MODEL.strip(),
            rerank_timeout_seconds=settings.RAG_RERANK_TIMEOUT_SECONDS,
            context_overlap_dedupe_threshold=min(
                1.0, max(0.0, settings.RAG_CONTEXT_OVERLAP_DEDUPE_THRESHOLD)
            ),
            context_ordering_policy=(
                getattr(settings, "RAG_CONTEXT_ORDERING_POLICY", "relevance") or "relevance"
            )
            .strip()
            .lower(),
            pdf_ocr_enabled=bool(settings.RAG_PDF_OCR_ENABLED),
            pdf_ocr_min_text_chars=max(1, settings.RAG_PDF_OCR_MIN_TEXT_CHARS),
            pdf_text_quality_threshold=float(settings.RAG_PDF_TEXT_QUALITY_THRESHOLD),
            pdf_table_extraction_enabled=bool(settings.RAG_PDF_TABLE_EXTRACTION_ENABLED),
            pdf_header_footer_suppression=bool(
                getattr(settings, "RAG_PDF_HEADER_FOOTER_SUPPRESSION", True)
            ),
            text_decode_max_replacement_ratio=float(settings.RAG_TEXT_DECODE_MAX_REPLACEMENT_RATIO),
            unicode_normalization="NFC",
            rerank_intent_depth_overrides=None
            if settings.RAG_RERANK_MODE == "provider"
            else {
                "fact": 0,
                "definition": 0,
                "evidence": min(20, max(0, settings.RAG_RERANK_MAX_DEPTH)),
                "semantic_search": min(40, max(0, settings.RAG_RERANK_MAX_DEPTH)),
                "comparison": min(40, max(0, settings.RAG_RERANK_MAX_DEPTH)),
                "synthesis": min(40, max(0, settings.RAG_RERANK_MAX_DEPTH)),
                "contradiction": min(40, max(0, settings.RAG_RERANK_MAX_DEPTH)),
            },
            max_context_tokens=settings.RAG_MAX_CONTEXT_TOKENS,
            allowed_file_types=allowed or ("pdf", "txt", "md", "docx", "csv"),
            max_file_bytes=settings.RAG_MAX_FILE_BYTES,
            malware_scan_enabled=settings.RAG_MALWARE_SCAN_ENABLED,
            malware_scan_required=settings.RAG_MALWARE_SCAN_REQUIRED,
            malware_scanner=settings.RAG_MALWARE_SCANNER.strip().lower() or "none",
            docling_enabled=settings.RAG_DOCLING_ENABLED,
            dense_candidates=max(1, settings.RAG_DENSE_CANDIDATES),
            lexical_candidates=max(1, settings.RAG_LEXICAL_CANDIDATES),
            fusion_method=settings.RAG_FUSION_METHOD.lower().strip() or "rrf",
            rrf_k=max(1, settings.RAG_RRF_K),
            source_max_chunks_per_document=max(1, settings.RAG_SOURCE_MAX_CHUNKS_PER_DOCUMENT),
            evidence_top_k=max(1, settings.RAG_EVIDENCE_TOP_K),
            synthesis_max_documents=max(1, settings.RAG_SYNTHESIS_MAX_DOCUMENTS),
            synthesis_reduce_token_budget=max(512, settings.RAG_SYNTHESIS_REDUCE_TOKEN_BUDGET),
            synthesis_batch_size=max(1, settings.RAG_SYNTHESIS_BATCH_SIZE),
            synthesis_async_document_threshold=max(
                1, settings.RAG_SYNTHESIS_ASYNC_DOCUMENT_THRESHOLD
            ),
            synthesis_passages_per_document=max(1, settings.RAG_SYNTHESIS_PASSAGES_PER_DOCUMENT),
            parent_context_enabled=settings.RAG_PARENT_CONTEXT_ENABLED,
            retrieval_branch_concurrency=max(1, settings.RAG_RETRIEVAL_BRANCH_CONCURRENCY),
            query_variant_concurrency=max(1, settings.RAG_QUERY_VARIANT_CONCURRENCY),
            pdf_parser=settings.RAG_PDF_PARSER.strip().lower() or "auto",
            retrieval_algorithm_version=settings.RAG_RETRIEVAL_ALGORITHM_VERSION,
            chunker_version=settings.RAG_CHUNKER_VERSION,
            chunk_policy_version=settings.RAG_CHUNK_POLICY_VERSION,
            parent_window_size=max(2, settings.RAG_PARENT_WINDOW_SIZE),
            parser_version=settings.RAG_PARSER_VERSION,
            index_version=settings.RAG_INDEX_VERSION,
            expected_vector_dimensions=settings.RAG_EXPECTED_VECTOR_DIMENSIONS,
            require_ann_index=settings.RAG_REQUIRE_ANN_INDEX,
            pgvector_iterative_scan=settings.RAG_PGVECTOR_ITERATIVE_SCAN,
            exact_vector_fallback_max_rows=max(1, settings.RAG_EXACT_VECTOR_FALLBACK_MAX_ROWS),
            retrieval_cache_artifact_version=settings.RAG_RETRIEVAL_CACHE_ARTIFACT_VERSION,
            max_document_pages=settings.RAG_MAX_DOCUMENT_PAGES,
            max_document_characters=settings.RAG_MAX_DOCUMENT_CHARACTERS,
            max_ingestion_chunks=settings.RAG_MAX_INGESTION_CHUNKS,
            max_ingestion_tokens=settings.RAG_MAX_INGESTION_TOKENS,
        )


def validate_rag_config(config: RagConfig | None = None) -> None:
    """Fail fast when RAG is enabled with an unsupported vector backend."""
    resolved = config or RagConfig.from_settings()
    if not resolved.enabled:
        return
    _validate_ranking(resolved)
    if resolved.vector_backend not in SUPPORTED_VECTOR_BACKENDS:
        supported = ", ".join(sorted(SUPPORTED_VECTOR_BACKENDS))
        raise RuntimeError(
            f"RAG_VECTOR_BACKEND={resolved.vector_backend!r} is not implemented. "
            f"Supported backends: {supported}."
        )
    if resolved.fusion_method not in SUPPORTED_FUSION_METHODS:
        supported = ", ".join(sorted(SUPPORTED_FUSION_METHODS))
        raise RuntimeError(
            f"RAG_FUSION_METHOD={resolved.fusion_method!r} is not supported. "
            f"Supported methods: {supported}."
        )
    if resolved.pdf_parser not in SUPPORTED_PDF_PARSERS:
        supported = ", ".join(sorted(SUPPORTED_PDF_PARSERS))
        raise RuntimeError(
            f"RAG_PDF_PARSER={resolved.pdf_parser!r} is not supported. "
            f"Supported parsers: {supported}."
        )
    _validate_docling_selection(resolved)
    if resolved.malware_scanner not in {"none", "clamd"}:
        raise RuntimeError("RAG_MALWARE_SCANNER must be 'none' or 'clamd'")
    if resolved.malware_scan_required and not resolved.malware_scan_enabled:
        raise RuntimeError("RAG_MALWARE_SCAN_REQUIRED requires RAG_MALWARE_SCAN_ENABLED=true")
    if resolved.dense_candidates < resolved.top_k:
        raise RuntimeError("RAG_DENSE_CANDIDATES must be >= RAG_TOP_K")
    if resolved.lexical_candidates < 1:
        raise RuntimeError("RAG_LEXICAL_CANDIDATES must be >= 1")
    if resolved.embedding_dimensions != resolved.expected_vector_dimensions:
        raise RuntimeError(
            f"RAG_EMBEDDING_DIMENSIONS={resolved.embedding_dimensions} does not match "
            f"schema contract RAG_EXPECTED_VECTOR_DIMENSIONS="
            f"{resolved.expected_vector_dimensions}. "
            "Changing embedding dimensionality requires an explicit re-index migration."
        )


def _validate_ranking(config: RagConfig) -> None:
    if not -1 <= config.score_threshold <= 1:
        raise RuntimeError("RAG_SCORE_THRESHOLD must be between -1 and 1")
    mode = resolve_reranker_mode(config)
    if mode == "provider" and (
        not config.rerank_model or not settings.RAG_COHERE_API_KEY.get_secret_value().strip()
    ):
        raise RuntimeError("Provider reranking requires RAG_RERANK_MODEL and RAG_COHERE_API_KEY")


def _validate_docling_selection(config: RagConfig) -> None:
    if config.pdf_parser != "docling":
        return
    if not config.docling_enabled:
        raise RuntimeError("RAG_PDF_PARSER=docling requires RAG_DOCLING_ENABLED=true")
    if (
        importlib.util.find_spec("docling") is None
        or importlib.util.find_spec("docling.document_converter") is None
    ):
        raise RuntimeError(
            "RAG_PDF_PARSER=docling requires the optional 'docling' package in this runtime"
        )


async def validate_rag_index_health(  # noqa: C901, PLR0912 - explicit schema contract
    db,
    *,
    config: RagConfig | None = None,
    strict: bool | None = None,
) -> None:
    """Validate the versioned pgvector schema, not the obsolete fixed column."""
    from backend.modules.rag.embedding_registry import resolve_embedding_spec  # noqa: PLC0415
    from backend.modules.rag.indexing import ann_index_name  # noqa: PLC0415

    config = config or RagConfig.from_settings()
    if not config.enabled:
        return
    validate_rag_config(config)
    enforce_health = (
        strict if strict is not None else config.require_ann_index or settings.is_production
    )
    if not enforce_health:
        return

    schema = (
        (
            await db.execute(
                text(
                    """
                SELECT
                    (SELECT extversion FROM pg_extension WHERE extname = 'vector')
                        AS vector_version,
                    (
                        SELECT format_type(a.atttypid, a.atttypmod)
                        FROM pg_attribute a
                        JOIN pg_class c ON c.oid = a.attrelid
                        JOIN pg_namespace n ON n.oid = c.relnamespace
                        WHERE n.nspname = current_schema()
                          AND c.relname = 'rag_chunk_embeddings'
                          AND a.attname = 'embedding'
                          AND NOT a.attisdropped
                    ) AS embedding_type,
                    to_regclass('rag_chunk_embeddings') IS NOT NULL AS table_exists
                """
                )
            )
        )
        .mappings()
        .one()
    )
    if not schema["vector_version"]:
        raise RuntimeError(
            "RAG pgvector health check failed: the vector extension is missing. "
            "Install pgvector and run the RAG migrations."
        )
    if not schema["table_exists"] or not str(schema["embedding_type"] or "").startswith("vector"):
        raise RuntimeError(
            "RAG pgvector health check failed: rag_chunk_embeddings.embedding is "
            "missing or is not a pgvector column."
        )

    try:
        spec = resolve_embedding_spec(config)
    except RuntimeError as exc:
        raise RuntimeError(f"RAG embedding identity is invalid: {exc}") from exc

    counts = (
        (
            await db.execute(
                text(
                    """
                SELECT
                    EXISTS (SELECT 1 FROM rag_chunks) AS has_chunks,
                    EXISTS (SELECT 1 FROM rag_chunk_embeddings) AS has_vectors,
                    EXISTS (SELECT 1 FROM rag_index_versions) AS has_generations
                """
                )
            )
        )
        .mappings()
        .one()
    )

    model = (
        (
            await db.execute(
                text(
                    """
                SELECT id, key, provider, model, model_version, dimensions,
                       distance_metric, preprocessing_version, index_version,
                       chunking_config_json, status
                FROM rag_embedding_models
                WHERE key = :key
                """
                ),
                {"key": spec.key},
            )
        )
        .mappings()
        .first()
    )
    if model is None:
        if not counts["has_chunks"] and not counts["has_vectors"] and not counts["has_generations"]:
            # Valid empty installation before the first ingestion.
            return
        raise RuntimeError(
            "RAG pgvector health check failed: documents or vectors exist but the "
            f"configured embedding model {spec.key!r} is not registered. "
            "Run the RAG reindex command."
        )

    expected = {
        "provider": spec.provider,
        "model": spec.model,
        "model_version": spec.model_version,
        "dimensions": spec.dimensions,
        "distance_metric": spec.distance_metric,
        "preprocessing_version": spec.preprocessing_version,
        "index_version": spec.index_version,
        "chunking_config_json": spec.chunking_config,
    }
    mismatched = [name for name, value in expected.items() if model[name] != value]
    if mismatched:
        raise RuntimeError(
            "RAG pgvector health check failed: registered embedding model "
            f"{spec.key!r} differs from configuration in: {', '.join(mismatched)}."
        )
    if model["dimensions"] != config.expected_vector_dimensions:
        raise RuntimeError(
            "RAG pgvector health check failed: embedding model dimensions "
            f"{model['dimensions']} do not match RAG_EXPECTED_VECTOR_DIMENSIONS="
            f"{config.expected_vector_dimensions}."
        )

    generation = (
        (
            await db.execute(
                text(
                    """
                SELECT id, status, vector_count, document_count
                FROM rag_index_versions
                WHERE embedding_model_id = :model_id
                  AND status = 'active'
                ORDER BY switched_at DESC NULLS LAST, created_at DESC
                LIMIT 1
                """
                ),
                {"model_id": model["id"]},
            )
        )
        .mappings()
        .first()
    )
    if generation is None:
        model_vectors = (
            await db.execute(
                text(
                    "SELECT EXISTS ("
                    "SELECT 1 FROM rag_chunk_embeddings WHERE embedding_model_id = :model_id"
                    ")"
                ),
                {"model_id": model["id"]},
            )
        ).scalar_one()
        if counts["has_chunks"] or model_vectors:
            raise RuntimeError(
                "RAG pgvector health check failed: indexed content exists but the "
                "configured embedding model has no active index generation. "
                "Build and activate the generation, or run the RAG reindex command."
            )
        return

    index_name = ann_index_name(str(generation["id"]))
    physical = (
        (
            await db.execute(
                text(
                    """
                SELECT i.indisvalid, i.indisready, pg_get_indexdef(i.indexrelid) AS indexdef
                FROM pg_class c
                JOIN pg_index i ON i.indexrelid = c.oid
                WHERE c.relname = :index_name
                """
                ),
                {"index_name": index_name},
            )
        )
        .mappings()
        .first()
    )
    if physical is None:
        raise RuntimeError(
            "RAG pgvector health check failed: the ANN index for active generation "
            f"{generation['id']} is missing. Run the background index build."
        )
    if not physical["indisvalid"] or not physical["indisready"]:
        raise RuntimeError(
            "RAG pgvector health check failed: the ANN index for active generation "
            f"{generation['id']} is invalid or not ready."
        )
    indexdef = str(physical["indexdef"]).lower()
    operator = {
        "cosine": "vector_cosine_ops",
        "dot": "vector_ip_ops",
        "euclidean": "vector_l2_ops",
    }.get(spec.distance_metric)
    if "using hnsw" not in indexdef or (operator and operator not in indexdef):
        raise RuntimeError(
            "RAG pgvector health check failed: the active ANN index does not use "
            f"HNSW with {operator or spec.distance_metric}."
        )

    dimensions = (
        (
            await db.execute(
                text(
                    """
                SELECT DISTINCT vector_dims(embedding) AS dimensions
                FROM rag_chunk_embeddings
                WHERE index_version_id = :index_id
                """
                ),
                {"index_id": generation["id"]},
            )
        )
        .scalars()
        .all()
    )
    if not dimensions and (counts["has_chunks"] or generation["vector_count"]):
        raise RuntimeError(
            "RAG pgvector health check failed: the active generation contains no vectors."
        )
    invalid_dimensions = [int(value) for value in dimensions if int(value) != spec.dimensions]
    if invalid_dimensions:
        raise RuntimeError(
            "RAG pgvector health check failed: active generation contains vectors "
            f"with dimensions {invalid_dimensions}, expected {spec.dimensions}."
        )
