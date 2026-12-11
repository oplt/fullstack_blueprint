"""The squashed baseline preserves temporal fields and conservative SQL defaults."""

import importlib
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa


def test_memory_registry_temporal_schema(monkeypatch) -> None:
    migration = importlib.import_module("backend.alembic.versions.0001_initial_schema")
    operations = MagicMock()
    monkeypatch.setattr(migration, "op", operations)
    migration.upgrade()
    definition = next(
        call.args
        for call in operations.create_table.call_args_list
        if call.args[0] == "memory_registry"
    )
    metadata = sa.MetaData()
    sa.Table("users", metadata, sa.Column("id", sa.String(), primary_key=True))
    registry = sa.Table(definition[0], metadata, *definition[1:])
    now = datetime.now(UTC)
    values = {
        "id": "legacy",
        "external_memory_id": "external",
        "memory_level": "user",
        "confidence": 0.0,
        "consent_status": "implicit",
        "retention_policy": "default",
        "conflict_status": "unreviewed",
        "status": "active",
        "created_at": now,
        "updated_at": now,
    }
    engine = sa.create_engine("sqlite+pysqlite:///:memory:")
    try:
        with engine.begin() as connection:
            metadata.create_all(connection)
            connection.execute(registry.insert(), values)
            row = connection.execute(registry.select()).mappings().one()
            assert row["privacy"] == "sensitive"
            assert row["version"] == 1
            assert row["valid_from"] is None
            assert row["provenance_json"] is None
            with pytest.raises(sa.exc.IntegrityError, match="version_positive"):
                connection.execute(registry.insert(), {**values, "id": "bad", "version": 0})
    finally:
        engine.dispose()
