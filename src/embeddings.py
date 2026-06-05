"""Embedding provider abstraction.

The FAISS index is always built with Gemini embeddings (models/gemini-embedding-001).
Embeddings always use Gemini regardless of LLM_PROVIDER — the LLM provider only
controls the generation model (classify / synthesize / verify), not the vector search.
"""

import os

from dotenv import load_dotenv

load_dotenv()


def get_embeddings():
    """Return Gemini embeddings. GEMINI_API_KEY must be set in .env."""
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    return GoogleGenerativeAIEmbeddings(
        model=os.getenv("EMBEDDING_MODEL", "models/gemini-embedding-001"),
        google_api_key=os.environ["GEMINI_API_KEY"],
    )
