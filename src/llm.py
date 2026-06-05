"""LLM provider abstraction. Set LLM_PROVIDER in .env to swap providers.

Supported providers:
  gemini (default) — Gemini 2.0/2.5 Flash via google-genai
  groq              — LLaMA 3.3 70B via Groq (free tier, fast)
"""

import os

from dotenv import load_dotenv

load_dotenv()

_provider = os.getenv("LLM_PROVIDER", "gemini")


def get_llm():
    """Return a LangChain-compatible ChatModel configured from env vars."""
    if _provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=os.getenv("LLM_MODEL", "gemini-2.0-flash"),
            google_api_key=os.environ["GEMINI_API_KEY"],
            temperature=0,
        )

    if _provider == "groq":
        from langchain_groq import ChatGroq

        return ChatGroq(
            model=os.getenv("LLM_MODEL", "llama-3.3-70b-versatile"),
            api_key=os.environ["GROQ_API_KEY"],
            temperature=0,
        )

    raise ValueError(f"Unsupported LLM_PROVIDER: {_provider!r}. Set to 'gemini' or 'groq'.")
