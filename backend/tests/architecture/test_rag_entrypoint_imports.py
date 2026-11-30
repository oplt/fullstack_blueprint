import importlib

import pytest


@pytest.mark.parametrize(
    "module_name",
    (
        "backend.tests.benchmarks.rag.chunking_experiments",
        "backend.tests.evaluations.rag.end_to_end_eval",
        "backend.tests.benchmarks.rag.live_benchmark",
        "backend.tests.benchmarks.rag.pgvector_benchmark",
        "backend.tests.evaluations.rag.run_end_to_end",
        "backend.tests.benchmarks.rag.run_pgvector_load",
    ),
)
def test_rag_cli_and_benchmark_modules_import_from_canonical_paths(module_name: str) -> None:
    importlib.import_module(module_name)
