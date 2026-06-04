"""LLM provider abstraction. Set LLM_PROVIDER=gemini (default) in .env to swap later."""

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
    raise ValueError(f"Unsupported LLM_PROVIDER: {_provider!r}. Only 'gemini' is wired up.")
