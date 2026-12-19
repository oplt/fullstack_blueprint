from datetime import UTC, datetime
from types import SimpleNamespace

from backend.modules.rag.router import _document_to_response
from backend.modules.rag.service import rag_document_to_ai_view


def test_document_response_does_not_expose_storage_path() -> None:
    now = datetime.now(UTC)
    document = SimpleNamespace(
        id="doc-1",
        user_id="user-1",
        project_id=None,
        organization_id=None,
        filename="document.txt",
        original_filename="document.txt",
        content_type="text/plain",
        storage_path="private-bucket/internal/object-key",
        status="uploaded",
        source_type="upload",
        current_revision_id=None,
        metadata_json="{}",
        created_at=now,
        updated_at=now,
    )

    response = _document_to_response(document)

    assert response.storage_path is None


def test_document_response_metadata_does_not_expose_storage_key() -> None:
    now = datetime.now(UTC)
    document = SimpleNamespace(
        id="doc-1",
        user_id="user-1",
        project_id=None,
        organization_id=None,
        filename="document.txt",
        original_filename="document.txt",
        content_type="text/plain",
        storage_path="private-bucket/internal/object-key",
        status="uploaded",
        source_type="upload",
        current_revision_id=None,
        metadata_json='{"storage_key":"private-bucket/internal/object-key","title":"Public title"}',
        created_at=now,
        updated_at=now,
    )
    response = _document_to_response(document)
    assert response.metadata == {"title": "Public title"}


def test_ai_document_view_metadata_does_not_expose_storage_key() -> None:
    now = datetime.now(UTC)
    document = SimpleNamespace(
        id="doc-1",
        original_filename="document.txt",
        content_type="text/plain",
        status="uploaded",
        created_at=now,
        updated_at=now,
        metadata_json='{"storage_key":"private-bucket/internal/object-key","title":"Public title"}',
    )
    response = rag_document_to_ai_view(document)
    assert response.metadata_json == {"title": "Public title"}
