from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import storage
from app.core.config import settings
from app.core.errors import IntelVaultError
from app.core.files import read_upload_limited, validate_document_bytes
from app.models.document import Document
from app.models.user import User
from app.services import audit_service

logger = logging.getLogger(__name__)


class DocumentNotFoundError(IntelVaultError):
    def __init__(self) -> None:
        super().__init__("Document not found", status_code=404)


class InvalidDocumentUploadError(IntelVaultError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=400)


class DuplicateDocumentError(IntelVaultError):
    def __init__(self, existing_filename: str) -> None:
        super().__init__(
            f"This file is already in the workspace as '{existing_filename}'",
            status_code=409,
        )


class DocumentNotReprocessableError(IntelVaultError):
    def __init__(self) -> None:
        super().__init__("Document is still being processed", status_code=409)


def _sanitize_filename(name: str) -> str:
    clean = "".join(ch for ch in Path(name).name if ch.isprintable()).strip()
    if not clean:
        raise InvalidDocumentUploadError("Filename is required")
    if len(clean) > 255:
        raise InvalidDocumentUploadError("Filename is too long")
    return clean


async def upload_document(
    session: AsyncSession,
    workspace_id: UUID,
    current_user: User,
    file: UploadFile,
) -> Document:
    try:
        filename = _sanitize_filename(file.filename or "")
        data = await read_upload_limited(file, settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024)
    finally:
        await file.close()

    content_type = validate_document_bytes(filename, data)
    checksum = hashlib.sha256(data).hexdigest()

    existing = await session.execute(
        select(Document.filename).where(
            Document.workspace_id == workspace_id,
            Document.checksum_sha256 == checksum,
        )
    )
    existing_filename = existing.scalars().first()
    if existing_filename is not None:
        raise DuplicateDocumentError(existing_filename)

    document = Document(
        workspace_id=workspace_id,
        uploaded_by_user_id=current_user.id,
        filename=filename,
        content_type=content_type,
        file_size_bytes=len(data),
        storage_path="",
        checksum_sha256=checksum,
        status="processing",
    )
    session.add(document)
    await session.flush()

    relative_key = f"workspaces/{workspace_id}/documents/{document.id}/{filename}"
    stored_path = await asyncio.to_thread(storage.store_file, relative_key, data)
    document.storage_path = stored_path

    await audit_service.log_event(
        session,
        workspace_id=workspace_id,
        event_type="document.uploaded",
        actor_user_id=current_user.id,
        document_id=document.id,
        event_metadata={"filename": filename, "size_bytes": len(data)},
    )
    try:
        await session.commit()
    except Exception:
        # The DB row never landed, so remove the orphaned file.
        await asyncio.to_thread(storage.delete_file, stored_path)
        raise
    await session.refresh(document)
    return document


async def list_workspace_documents(
    session: AsyncSession,
    workspace_id: UUID,
) -> list[Document]:
    result = await session.execute(
        select(Document)
        .where(Document.workspace_id == workspace_id)
        .order_by(Document.created_at.desc())
    )
    return list(result.scalars().all())


async def get_workspace_document(
    session: AsyncSession,
    workspace_id: UUID,
    document_id: UUID,
) -> Document:
    result = await session.execute(
        select(Document).where(
            Document.id == document_id,
            Document.workspace_id == workspace_id,
        )
    )
    document = result.scalar_one_or_none()
    if document is None:
        raise DocumentNotFoundError()
    return document


async def delete_workspace_document(
    session: AsyncSession,
    workspace_id: UUID,
    document_id: UUID,
    current_user: User,
) -> None:
    document = await get_workspace_document(session, workspace_id, document_id)
    storage_path = document.storage_path
    await audit_service.log_event(
        session,
        workspace_id=workspace_id,
        event_type="document.deleted",
        actor_user_id=current_user.id,
        document_id=document.id,
        event_metadata={"filename": document.filename},
    )
    await session.delete(document)
    await session.commit()
    # Delete the file only after the DB commit succeeds, so a failed commit
    # never leaves a document row pointing at a missing file.
    if storage_path:
        await asyncio.to_thread(storage.delete_file, storage_path)


def _is_stale_processing(document: Document) -> bool:
    if document.status != "processing" or document.updated_at is None:
        return False
    updated_at = document.updated_at
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=UTC)
    cutoff = datetime.now(UTC) - timedelta(minutes=settings.PROCESSING_STALE_AFTER_MINUTES)
    return updated_at < cutoff


async def mark_for_reprocessing(
    session: AsyncSession,
    workspace_id: UUID,
    document_id: UUID,
    current_user: User,
) -> Document:
    """Queue a document for (re)processing; produces a new document version.

    Allowed for failed and ready documents, and for documents stuck in
    "processing" (e.g. the server restarted mid-job).
    """
    document = await get_workspace_document(session, workspace_id, document_id)
    if document.status == "processing" and not _is_stale_processing(document):
        raise DocumentNotReprocessableError()

    previous_status = document.status
    document.status = "processing"
    document.error_message = None
    await audit_service.log_event(
        session,
        workspace_id=workspace_id,
        event_type="document.reprocessed",
        actor_user_id=current_user.id,
        document_id=document.id,
        event_metadata={"filename": document.filename, "previous_status": previous_status},
    )
    await session.commit()
    await session.refresh(document)
    return document
