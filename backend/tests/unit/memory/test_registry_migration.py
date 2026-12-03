"""Migration 0027 preserves known validity without inventing legacy provenance."""

import importlib
import json

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_memory_registry_temporal_backfill(monkeypatch) -> None:
    migration = importlib.import_module("backend.alembic.versions.0027_memory_temporal_registry")
    engine = sa.create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(
            sa.text("CREATE TABLE memory_registry (id VARCHAR PRIMARY KEY, provenance_json TEXT)")
        )
        connection.execute(
            sa.text("INSERT INTO memory_registry VALUES (:id, :provenance)"),
            [
                {
                    "id": "known",
                    "provenance": json.dumps(
                        {"privacy": "normal", "valid_from": "2026-01-01T00:00:00+00:00"}
                    ),
                },
                {"id": "legacy", "provenance": None},
            ],
        )
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        rows = (
            connection.execute(
                sa.text(
                    "SELECT id, privacy, version, valid_from, provenance_json "
                    "FROM memory_registry ORDER BY id"
                )
            )
            .mappings()
            .all()
        )

    assert rows[0]["id"] == "known"
    assert rows[0]["privacy"] == "normal"
    assert rows[0]["version"] == 1
    assert rows[0]["valid_from"] is not None
    assert json.loads(rows[0]["provenance_json"])["verification"] == "legacy_unverified"
    assert rows[1]["id"] == "legacy"
    assert rows[1]["privacy"] == "sensitive"
    assert rows[1]["valid_from"] is None
    assert json.loads(rows[1]["provenance_json"]) == {"verification": "legacy_unverified"}
