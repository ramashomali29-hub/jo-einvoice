"""Chooses the model for the invoice assistant. It must be able to read images.

Set LLM_PROVIDER in .env. API keys are read from the environment and never logged.
"""
import os
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()

# provider -> (variable that sets the model, default model, variable that holds the key)
PROVIDERS = {
    "gemini": ("GEMINI_MODEL", "gemini-3.5-flash-lite", "GEMINI_API_KEY"),
    "openai": ("OPENAI_MODEL", None, "OPENAI_API_KEY"),
    "claude": ("ANTHROPIC_MODEL", None, "ANTHROPIC_API_KEY"),
    "ollama": ("OLLAMA_MODEL", None, None),
}


class LLMConfigError(RuntimeError):
    """The .env settings are missing or wrong."""


def llm_settings():
    """Return (provider, model, api_key) or raise a clear error."""
    provider = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
    if provider not in PROVIDERS:
        raise LLMConfigError(f"LLM_PROVIDER must be one of: {', '.join(PROVIDERS)}")
    model_var, default_model, key_var = PROVIDERS[provider]
    model = os.getenv(model_var) or default_model
    key = os.getenv(key_var) if key_var else None
    if not model:
        raise LLMConfigError(f"Set {model_var} in .env")
    if key_var and not key:
        raise LLMConfigError(f"Set {key_var} in .env")
    return provider, model, key


@lru_cache(maxsize=1)
def get_llm():
    provider, model, key = llm_settings()
    try:
        if provider == "gemini":
            from langchain_google_genai import ChatGoogleGenerativeAI
            return ChatGoogleGenerativeAI(model=model, google_api_key=key)
        if provider == "openai":
            from langchain_openai import ChatOpenAI
            return ChatOpenAI(model=model, api_key=key)
        if provider == "claude":
            from langchain_anthropic import ChatAnthropic
            return ChatAnthropic(model=model, api_key=key, max_tokens=4096)
        from langchain_ollama import ChatOllama
        return ChatOllama(model=model, temperature=0,
                          base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"))
    except ImportError as e:
        raise LLMConfigError(f"Install the package for {provider}: pip install {e.name.replace('_', '-')}") from e
