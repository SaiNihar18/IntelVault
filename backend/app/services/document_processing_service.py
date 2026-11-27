from __future__ import annotations

import asyncio
import logging
from uuid import UUID

from sqlalchemy import delete, func, select

from app.core import storage
from app.core.config import settings
from app.core.errors import ExternalServiceError, IntelVaultError
from app.db.session import async_session_maker
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.document_version import DocumentVersion
from app.services.chunking_service import ChunkCandidate, build_chunks
from app.services.embedding_service import get_embedding_provider
from app.services.parser_service import parse_document, sanitize_text

logger = logging.getLogger(__name__)

MAX_ERROR_MESSAGE_CHARS = 500


def _user_facing_error(exc: Exception) -> str:
    """A short, safe message for the UI. Full details only go to the server log."""
    if isinstance(exc, ExternalServiceError):
        return f"{exc.message} Use Retry to process this document again."
    if isinstance(exc, IntelVaultError):
        return exc.message[:MAX_ERROR_MESSAGE_CHARS]
    if isinstance(exc, FileNotFoundError):
        return "The stored file could not be found. Try uploading it again."
    return f"Processing failed ({type(exc).__name__}). Use Retry, or check server logs if it keeps failing."


def _sanitize_data(val: object) -> object:
    """Recursively strip null bytes from strings, dictionaries, and lists."""
    if isinstance(val, str):
        return val.replace("\x00", "")
    if isinstance(val, dict):
        return {
            (k.replace("\x00", "") if isinstance(k, str) else k): _sanitize_data(v)
            for k, v in val.items()
        }
    if isinstance(val, list):
        return [_sanitize_data(item) for item in val]
    return val


async def process_document(document_id: UUID) -> None:
    async with async_session_maker() as session:
        result = await session.execute(select(Document).where(Document.id == document_id))
        document = result.scalar_one_or_none()
        if document is None:
            logger.warning("document_processing_missing_document", extra={"document_id": str(document_id)})
            return

        if document.status not in {"processing", "uploaded"}:
            logger.info(
                "document_processing_skipped",
                extra={"document_id": str(document_id), "status": document.status},
            )
            return

        if document.status != "processing":
            document.status = "processing"
            await session.commit()

        try:
            logger.info("document_processing_started", extra={"document_id": str(document.id)})

            # Load file bytes from the storage layer (Supabase or local).
            file_bytes = await asyncio.to_thread(storage.read_file, document.storage_path)

            parsed = await asyncio.to_thread(
                parse_document,
                file_path=document.storage_path,
                filename=document.filename,
                file_bytes=file_bytes,
            )
            raw_segments = [
                {
                    "text": sanitize_text(seg.text),
                    "metadata": _sanitize_data(seg.metadata),
                }
                for seg in parsed.segments
            ]
            candidates = build_chunks(
                raw_segments,
                strategy=settings.CHUNK_STRATEGY,
                chunk_size=settings.CHUNK_SIZE_CHARS,
                overlap=settings.CHUNK_OVERLAP_CHARS,
            )
            if not candidates:
                fallback_content = sanitize_text(parsed.full_text).strip() or f"[Document: {document.filename}]"
                candidates = [
                    ChunkCandidate(
                        content=fallback_content,
                        metadata={"source_type": "fallback", "page_number": 1, "segment_chunk_index": 0},
                    )
                ]

            clean_full_text = sanitize_text(parsed.full_text)
            clean_metadata = _sanitize_data(parsed.metadata)

            max_version_result = await session.execute(
                select(func.max(DocumentVersion.version_number)).where(
                    DocumentVersion.document_id == document.id
                )
            )
            current_max = max_version_result.scalar_one_or_none() or 0
            version = DocumentVersion(
                document_id=document.id,
                version_number=int(current_max) + 1,
                status="ready",
                source_storage_path=document.storage_path,
                extracted_text=clean_full_text,
                extraction_metadata=clean_metadata if isinstance(clean_metadata, dict) else {},
            )
            session.add(version)
            await session.flush()

            clean_contents = [sanitize_text(candidate.content) for candidate in candidates]
            provider = get_embedding_provider()
            embeddings = await provider.embed_texts(clean_contents)
            if len(embeddings) != len(clean_contents):
                raise RuntimeError("embedding count does not match chunk count")
            for idx, (content, candidate, embedding) in enumerate(zip(clean_contents, candidates, embeddings, strict=True)):
                session.add(
                    DocumentChunk(
                        document_id=document.id,
                        document_version_id=version.id,
                        chunk_index=idx,
                        content=content,
                        embedding_vector=embedding,
                        embedding_model=provider.model_name,
                        chunk_metadata=_sanitize_data(candidate.metadata) if isinstance(candidate.metadata, dict) else {},
                    )
                )

            # Search only ever reads the newest version, so older versions keep
            # their extracted text for history but drop their chunks and vectors.
            await session.execute(
                delete(DocumentChunk).where(
                    DocumentChunk.document_id == document.id,
                    DocumentChunk.document_version_id != version.id,
                )
            )

            document.status = "ready"
            document.error_message = None
            await session.commit()
            logger.info(
                "document_processing_completed",
                extra={"document_id": str(document.id), "chunks": len(candidates)},
            )
        except Exception as exc:
            logger.exception(
                "document_processing_failed",
                extra={"document_id": str(document_id), "error": str(exc)},
            )
            error_msg = sanitize_text(_user_facing_error(exc))
            try:
                await session.rollback()
                # populate_existing: the identity map still holds the pre-rollback object.
                failed_doc = await session.get(Document, document_id, populate_existing=True)
                if failed_doc is not None:
                    failed_doc.status = "failed"
                    failed_doc.error_message = error_msg
                    await session.commit()
            except Exception as db_exc:
                logger.exception(
                    "document_processing_failed_error_persistence_failed",
                    extra={"document_id": str(document_id), "error": str(db_exc)},
                )

