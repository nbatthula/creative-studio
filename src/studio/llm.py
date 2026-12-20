from __future__ import annotations

from langchain_openai import ChatOpenAI

from .config import Settings


def get_chat_model(settings: Settings, max_tokens: int = 8192) -> ChatOpenAI:
    """Claude through OpenRouter's OpenAI-compatible chat API.

    No temperature is set: claude-sonnet-5.5 rejects non-default values.
    """
    if not settings.llm_api_key:
        raise SystemExit("OPENROUTER_API_KEY is not set (needed for the LLM)")
    return ChatOpenAI(
        model=settings.llm_model_id,
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        max_tokens=max_tokens,
        max_retries=4,  # backoff on rate limits and server errors
    )
