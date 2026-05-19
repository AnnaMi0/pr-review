import os
from langchain_core.language_models import BaseChatModel


def get_llm(temperature: float = 0, max_tokens: int | None = None) -> BaseChatModel:
    """Return a chat model based on LLM_PROVIDER env var (default: groq)."""
    provider = os.getenv("LLM_PROVIDER", "groq").lower()

    if provider == "groq":
        from langchain_groq import ChatGroq
        kwargs: dict = dict(
            model=os.getenv("GROQ_MODEL", "llama-3.1-8b-instant"),
            temperature=temperature,
        )
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        return ChatGroq(**kwargs)

    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        kwargs = dict(
            model=os.getenv("GEMINI_MODEL", "gemini-2.0-flash"),
            temperature=temperature,
        )
        if max_tokens is not None:
            kwargs["max_output_tokens"] = max_tokens
        return ChatGoogleGenerativeAI(**kwargs)

    raise ValueError(
        f"Unknown LLM_PROVIDER={provider!r}. Set it to 'groq' or 'gemini'."
    )
