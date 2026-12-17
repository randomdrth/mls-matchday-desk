"""LLM factory for the Matchday agent.

Usage::

    llm = get_chat_model("small")   # or "large"
    llm = get_chat_model("small", provider="ollama")

Provider selection is controlled by the PROVIDER env variable (default: ollama).
Anthropic and OpenAI are optional stubs; they raise ImportError with a clear
message if the respective SDK is not installed.

Confirmed ChatOllama parameter names from inspect.ChatOllama.model_fields
(langchain-ollama 0.3.4):
  model, num_ctx, temperature, seed, reasoning, base_url
  reasoning=False disables chain-of-thought / thinking tokens.
"""

from __future__ import annotations

from typing import Literal

from langchain_ollama import ChatOllama

from matchday.config import settings

DEFAULT_SEED = 42


def model_tag(role: Literal["small", "large"]) -> str:
    """Ollama tag for a role."""
    return settings.model_small if role == "small" else settings.model_large


def get_chat_model(
    role: Literal["small", "large"],
    provider: str = "ollama",
    seed: int = DEFAULT_SEED,
) -> ChatOllama:
    """Return a configured chat model for the given role.

    Args:
        role: "small" or "large" -- maps to MODEL_SMALL / MODEL_LARGE in .env.
        provider: "ollama" (default), "anthropic", or "openai".
                  Anthropic and OpenAI require their SDKs and API keys.
        seed: Sampling seed. Ollama only; the other providers ignore it.
    """
    if provider == "ollama":
        return ChatOllama(
            model=model_tag(role),
            num_ctx=settings.num_ctx,
            temperature=0,
            seed=seed,
            reasoning=settings.model_think,
            base_url=settings.ollama_base_url,
        )
    if provider == "anthropic":
        return _get_anthropic_model(role)
    if provider == "openai":
        return _get_openai_model(role)
    raise ValueError(f"Unknown provider: {provider!r}. Use 'ollama', 'anthropic', or 'openai'.")


def _get_anthropic_model(role: str):
    """Return a ChatAnthropic model (requires langchain-anthropic and ANTHROPIC_API_KEY)."""
    try:
        from langchain_anthropic import ChatAnthropic
    except ImportError as e:
        raise ImportError(
            "Anthropic provider requires 'langchain-anthropic': uv add langchain-anthropic"
        ) from e
    if not settings.anthropic_api_key:
        raise ValueError("ANTHROPIC_API_KEY is not set in .env")
    # Map role to a reasonable Anthropic model; tags can be overridden via .env if needed.
    tag = "claude-haiku-4-5-20251001" if role == "small" else "claude-sonnet-4-6"
    return ChatAnthropic(model=tag, api_key=settings.anthropic_api_key, temperature=0)


def _get_openai_model(role: str):
    """Return a ChatOpenAI model (requires langchain-openai and OPENAI_API_KEY)."""
    try:
        from langchain_openai import ChatOpenAI
    except ImportError as e:
        raise ImportError(
            "OpenAI provider requires 'langchain-openai': uv add langchain-openai"
        ) from e
    if not settings.openai_api_key:
        raise ValueError("OPENAI_API_KEY is not set in .env")
    tag = "gpt-4o-mini" if role == "small" else "gpt-4o"
    return ChatOpenAI(model=tag, api_key=settings.openai_api_key, temperature=0)
