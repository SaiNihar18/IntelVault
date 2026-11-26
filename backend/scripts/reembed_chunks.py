"""Re-embed every stored chunk with the currently configured embedding provider.

Use this after changing the embedding model or EMBEDDING_DIMENSION, so the
whole index lives in one vector space. Run from the backend directory:

    python -m scripts.reembed_chunks [--batch-size 50] [--dry-run]
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import func, select

from app.core.config import settings
from app.db.session import async_session_maker, engine
from app.models.document_chunk import DocumentChunk
from app.services.embedding_service import DeterministicEmbeddingProvider, get_embedding_provider


async def reembed(batch_size: int, dry_run: bool) -> int:
    provider = get_embedding_provider()
    print(f"Provider: {provider.model_name} ({settings.EMBEDDING_DIMENSION} dims)")
    if isinstance(provider, DeterministicEmbeddingProvider):
        print("Refusing to re-embed with hash-based vectors. Set GEMINI_API_KEY first.")
        return 1

    async with async_session_maker() as session:
        total = (await session.execute(select(func.count(DocumentChunk.id)))).scalar_one()
        print(f"Chunks to re-embed: {total}")
        if dry_run or total == 0:
            return 0

        done = 0
        last_id = None
        while True:
            query = select(DocumentChunk).order_by(DocumentChunk.id).limit(batch_size)
            if last_id is not None:
                query = query.where(DocumentChunk.id > last_id)
            chunks = list((await session.execute(query)).scalars().all())
            if not chunks:
                break

            # Fails loudly on any provider error; already-committed batches stay updated
            # and the script can be re-run safely.
            vectors = await provider.embed_texts([chunk.content for chunk in chunks])
            for chunk, vector in zip(chunks, vectors, strict=True):
                chunk.embedding = vector
            await session.commit()

            done += len(chunks)
            last_id = chunks[-1].id
            print(f"  {done}/{total}")

    print("Done.")
    return 0


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--batch-size", type=int, default=50)
    parser.add_argument("--dry-run", action="store_true", help="Only count chunks")
    args = parser.parse_args()
    try:
        return await reembed(args.batch_size, args.dry_run)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
