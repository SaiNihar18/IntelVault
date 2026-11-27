"""Reprocess documents so their chunks use the current chunking strategy and embedding model.

Run after deploying the pgvector migration, or after changing the embedding
provider. By default only documents whose chunks lack vectors from the active
model are reprocessed. Run from the backend directory:

    python -m scripts.reindex_documents            # only documents that need it
    python -m scripts.reindex_documents --all      # every ready or failed document
    python -m scripts.reindex_documents --dry-run  # list what would be reprocessed
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import and_, exists, select

from app.db.session import async_session_maker, engine
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.services.document_processing_service import process_document
from app.services.embedding_service import DeterministicEmbeddingProvider, get_embedding_provider


async def documents_to_reindex(reindex_all: bool) -> list[tuple]:
    model = get_embedding_provider().model_name
    query = select(Document.id, Document.filename, Document.status).where(Document.status.in_(["ready", "failed"]))
    if not reindex_all:
        current_chunk = exists().where(
            and_(
                DocumentChunk.document_id == Document.id,
                DocumentChunk.embedding_vector.is_not(None),
                DocumentChunk.embedding_model == model,
            )
        )
        query = query.where(~current_chunk)
    async with async_session_maker() as session:
        return list((await session.execute(query.order_by(Document.created_at))).all())


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--all", action="store_true", help="Reprocess every ready or failed document")
    parser.add_argument("--dry-run", action="store_true", help="Only list the documents")
    args = parser.parse_args()

    provider = get_embedding_provider()
    print(f"Embedding model: {provider.model_name}")
    if isinstance(provider, DeterministicEmbeddingProvider) and not args.dry_run:
        print("Refusing to reindex with hash-based vectors. Set GEMINI_API_KEY or EMBEDDING_PROVIDER first.")
        return 1

    try:
        docs = await documents_to_reindex(args.all)
        print(f"Documents to reprocess: {len(docs)}")
        if args.dry_run or not docs:
            for doc_id, filename, status in docs:
                print(f"  {doc_id}  {status:<8} {filename}")
            return 0

        failed = 0
        for i, (doc_id, filename, _) in enumerate(docs, start=1):
            async with async_session_maker() as session:
                doc = await session.get(Document, doc_id)
                if doc is None:
                    continue
                doc.status = "processing"
                doc.error_message = None
                await session.commit()
            await process_document(doc_id)
            async with async_session_maker() as session:
                status = (await session.execute(select(Document.status).where(Document.id == doc_id))).scalar_one()
            failed += status != "ready"
            print(f"  [{i}/{len(docs)}] {status:<6} {filename}")
        print(f"Done: {len(docs) - failed} reprocessed, {failed} failed (they can be retried from the UI).")
        return 1 if failed else 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
