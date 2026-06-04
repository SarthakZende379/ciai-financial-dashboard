"""Embedding provider abstraction. Mirrors src/llm.py — swap with one env var."""

import os

from dotenv import load_dotenv

load_dotenv()

_provider = os.getenv("LLM_PROVIDER", "gemini")


def get_embeddings():
    """Return a LangChain-compatible Embeddings object configured from env vars."""
    if _provider == "gemini":
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        return GoogleGenerativeAIEmbeddings(
            model=os.getenv("EMBEDDING_MODEL", "models/gemini-embedding-001"),
            google_api_key=os.environ["GEMINI_API_KEY"],
        )
    raise ValueError(f"Unsupported LLM_PROVIDER: {_provider!r}. Only 'gemini' is wired up.")
