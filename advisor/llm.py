"""Chat model factory.

The model is used for (1) routing ambiguous requests and (2) the General Advisor agent, which answers
questions no specialist covers by calling READ-ONLY tools. Academic calculations, rule checks,
registration and exception decisions never depend on model output.

ADVISOR_LLM_PROVIDER = gemini | groq | openrouter | openai | ollama | anthropic | none
ADVISOR_LLM_MODEL    = e.g. gemini-3.8-flash (Gemini free tier), qwen/qwen3.8-27b:free (OpenRouter)

Optional automatic fallback (e.g. when the Gemini free-tier quota returns 429):
ADVISOR_LLM_FALLBACK_PROVIDER = openrouter        ADVISOR_LLM_FALLBACK_MODEL = qwen/qwen3.8-27b:free

groq / openrouter use the OpenAI-compatible client (pip install langchain-openai) with:
    GROQ_API_KEY        (https://console.groq.com/keys)
    OPENROUTER_API_KEY  (https://openrouter.ai/keys)
Model IDs change often: copy the exact ID from the provider's model page.
"""
from __future__ import annotations

import os

from . import config

_OPENAI_COMPATIBLE = {
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
}


class FallbackLLM:
    """Try the primary model; on any error (quota 429, timeout, outage) retry the same call on the fallback.
    Supports the two methods the graph uses: invoke() and bind_tools()."""

    def __init__(self, primary, fallback):
        self.primary, self.fallback = primary, fallback

    def bind_tools(self, tools):
        return FallbackLLM(self.primary.bind_tools(tools), self.fallback.bind_tools(tools))

    def invoke(self, messages, *args, **kwargs):
        try:
            return self.primary.invoke(messages, *args, **kwargs)
        except Exception:  # noqa: BLE001
            return self.fallback.invoke(messages, *args, **kwargs)


def get_llm():
    primary = _make(config.LLM_PROVIDER, config.LLM_MODEL)
    fb_provider = os.getenv("ADVISOR_LLM_FALLBACK_PROVIDER", "").strip()
    fb_model = os.getenv("ADVISOR_LLM_FALLBACK_MODEL", "").strip()
    if fb_provider and fb_model:
        try:
            return FallbackLLM(primary, _make(fb_provider, fb_model))
        except Exception:  # noqa: BLE001 - a broken fallback must not disable the primary model
            return primary
    return primary


def _make(provider: str, model: str):
    provider, temp = provider.lower(), config.LLM_TEMPERATURE
    if provider in ("none", "off", ""):
        raise RuntimeError("LLM disabled (ADVISOR_LLM_PROVIDER=none)")
    if provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(model=model, temperature=temp)
    if provider == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=model, temperature=temp)
    if provider in _OPENAI_COMPATIBLE:
        from langchain_openai import ChatOpenAI

        base_url, key_name = _OPENAI_COMPATIBLE[provider]
        api_key = os.getenv(key_name)
        if not api_key:
            raise RuntimeError(f"{key_name} is not set")
        return ChatOpenAI(model=model, temperature=temp, base_url=os.getenv("OPENAI_BASE_URL", base_url),
                          api_key=api_key, max_retries=2, timeout=60)
    if provider == "gemini":
        # native client (needs GOOGLE_API_KEY); keeps Gemini "thought signatures" that tool calling requires
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(model=model)
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(model=model)
    raise ValueError(f"Unknown LLM provider '{provider}'")
