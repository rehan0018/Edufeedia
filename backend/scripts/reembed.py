"""
Batch Re-embedding Utility for Edufeedia RAG Corpus (D6).
Recomputes 384-dimensional embeddings for ContentItem and CurriculumChunk rows
using the currently configured SemanticEmbedder provider.
"""

import os
import sys

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.database import SessionLocal
from app.embeddings.embedder import embed_content
from app.models.models import ContentItem, CurriculumChunk


def reembed_all(batch_size: int = 100) -> dict:
    db = SessionLocal()
    updated_items = 0
    updated_chunks = 0
    try:
        items = db.query(ContentItem).all()
        for i in range(0, len(items), batch_size):
            for item in items[i : i + batch_size]:
                item.embedding = embed_content(
                    title=item.title or "",
                    description=item.description or "",
                    subject=item.subject or "",
                    topic=item.topic or "",
                    tags=item.tags or [],
                )
                updated_items += 1
            db.commit()

        chunks = db.query(CurriculumChunk).all()
        for i in range(0, len(chunks), batch_size):
            for chk in chunks[i : i + batch_size]:
                chk.embedding = embed_content(
                    title=chk.topic or "",
                    description=chk.chunk_text or "",
                    subject=chk.subject or "",
                    topic=chk.topic or "",
                    tags=[chk.section or "", chk.board or ""],
                )
                updated_chunks += 1
            db.commit()

        return {"content_items_reembedded": updated_items, "curriculum_chunks_reembedded": updated_chunks}
    finally:
        db.close()


if __name__ == "__main__":
    print(reembed_all())
