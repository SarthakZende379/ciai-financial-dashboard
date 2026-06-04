"""FAISS vector store over NarrativeChunks.

Embeds chunk text with the configured embedding model (Gemini text-embedding-004
by default) and persists the index + metadata to data/faiss/ so it survives
across sessions. On load, checks if the index exists and skips re-embedding.

Retrieval returns the top-k NarrativeChunk objects so callers always have
full provenance (company, section, accession, source_url).
"""

from __future__ import annotations

import json
import os
import pickle
from pathlib import Path

from src.models import NarrativeChunk

_DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
_FAISS_DIR = _DATA_DIR / "faiss"
_INDEX_PATH = _FAISS_DIR / "index.faiss"
_META_PATH = _FAISS_DIR / "chunks.pkl"


class NarrativeVectorStore:
    """FAISS index + chunk metadata store."""

    def __init__(self) -> None:
        self._index = None
        self._chunks: list[NarrativeChunk] = []

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def build(self, chunks: list[NarrativeChunk], batch_size: int = 20) -> None:
        """Embed all chunks and build the FAISS index. Slow on first run.

        Uses small batches with inter-batch sleep to stay within Gemini free-tier
        rate limits (RPM cap). Retries on 429 with exponential backoff.
        """
        import time
        import faiss
        import numpy as np
        from src.embeddings import get_embeddings

        if not chunks:
            raise ValueError("No chunks to embed.")

        embedder = get_embeddings()
        texts = [c.text for c in chunks]

        print(f"Embedding {len(texts)} chunks in batches of {batch_size}…")
        all_vectors: list[list[float]] = []
        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]
            # Retry with exponential backoff on rate-limit errors
            for attempt in range(5):
                try:
                    vecs = embedder.embed_documents(batch)
                    break
                except Exception as e:
                    if "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e):
                        wait = 2 ** attempt * 10
                        print(f"  Rate limited — waiting {wait}s before retry {attempt+1}…")
                        time.sleep(wait)
                    else:
                        raise
            else:
                raise RuntimeError(f"Embedding batch {i} failed after 5 retries")
            all_vectors.extend(vecs)
            print(f"  {min(i + batch_size, len(texts))}/{len(texts)} embedded")
            # Polite inter-batch pause (free tier: ~1500 RPM but per-day limits apply)
            if i + batch_size < len(texts):
                time.sleep(1.0)

        matrix = np.array(all_vectors, dtype="float32")
        dim = matrix.shape[1]
        index = faiss.IndexFlatIP(dim)   # inner-product (cosine after normalization)
        faiss.normalize_L2(matrix)
        index.add(matrix)

        self._index = index
        self._chunks = chunks

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save(self) -> None:
        """Persist index and chunk metadata to data/faiss/."""
        import faiss

        _FAISS_DIR.mkdir(parents=True, exist_ok=True)
        faiss.write_index(self._index, str(_INDEX_PATH))
        with open(_META_PATH, "wb") as f:
            pickle.dump(self._chunks, f)
        print(f"Saved FAISS index ({self._index.ntotal} vectors) to {_FAISS_DIR}")

    @classmethod
    def load(cls) -> "NarrativeVectorStore":
        """Load a previously saved index."""
        import faiss

        if not _INDEX_PATH.exists():
            raise FileNotFoundError(f"No FAISS index at {_INDEX_PATH}. Run build() first.")
        store = cls()
        store._index = faiss.read_index(str(_INDEX_PATH))
        with open(_META_PATH, "rb") as f:
            store._chunks = pickle.load(f)
        return store

    @classmethod
    def exists(cls) -> bool:
        return _INDEX_PATH.exists() and _META_PATH.exists()

    # ------------------------------------------------------------------
    # Retrieval
    # ------------------------------------------------------------------

    def search(
        self,
        query: str,
        k: int = 6,
        company_filter: list[str] | None = None,
        section_filter: list[str] | None = None,
    ) -> list[NarrativeChunk]:
        """Return the top-k NarrativeChunks most relevant to query.

        Optionally filter by company ticker(s) or section name(s) before ranking.
        Filtering is done by restricting the candidate set — FAISS searches all
        vectors then we post-filter and re-rank only the filtered candidates.
        This is simple and correct for our scale (~2 000 chunks).
        """
        import faiss
        import numpy as np
        from src.embeddings import get_embeddings

        embedder = get_embeddings()
        q_vec = np.array([embedder.embed_query(query)], dtype="float32")
        faiss.normalize_L2(q_vec)

        # Over-fetch to allow for post-filtering
        fetch_k = min(len(self._chunks), k * 10)
        scores, indices = self._index.search(q_vec, fetch_k)

        results: list[NarrativeChunk] = []
        for score, idx in zip(scores[0], indices[0]):
            if idx < 0:
                continue
            chunk = self._chunks[idx]
            if company_filter and chunk.company not in company_filter:
                continue
            if section_filter and chunk.section not in section_filter:
                continue
            results.append(chunk)
            if len(results) == k:
                break

        return results

    @property
    def chunk_count(self) -> int:
        return len(self._chunks)

    def stats(self) -> dict:
        from collections import Counter
        companies = Counter(c.company for c in self._chunks)
        sections = Counter(c.section for c in self._chunks)
        forms = Counter(c.form for c in self._chunks)
        return {"total": len(self._chunks), "companies": dict(companies),
                "sections": dict(sections), "forms": dict(forms)}
