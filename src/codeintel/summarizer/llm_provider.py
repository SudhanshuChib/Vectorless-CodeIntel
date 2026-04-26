"""LLM provider abstraction for summarization.

Supports four backends:
  - OpenAI (via openai package)
  - Anthropic (via anthropic package)
  - Ollama (via ollama package, local models)
  - NoOp (rule-based fallback when LLM is disabled)

API keys come from environment variables, never from config files.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod

from codeintel.utils.logging import get_logger

log = get_logger(__name__)


class LLMProvider(ABC):
    """Base class for all LLM backends."""

    @abstractmethod
    def generate(self, prompt: str, max_tokens: int = 800, temperature: float = 0.1) -> str:
        """Send a prompt and return the generated text."""
        pass


class OpenAIProvider(LLMProvider):
    """OpenAI API provider (gpt-4o-mini, gpt-4o, etc.)."""

    def __init__(self, model: str, api_key: str) -> None:
        try:
            import openai
        except ImportError as exc:
            raise ImportError(
                "openai package not installed. Run: pip install openai"
            ) from exc
        self.client = openai.OpenAI(api_key=api_key)
        self.model = model
        log.info("Initialized OpenAI provider with model: %s", model)

    def generate(self, prompt: str, max_tokens: int = 800, temperature: float = 0.1) -> str:
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=temperature,
                max_tokens=max_tokens,
            )
            return response.choices[0].message.content or ""
        except Exception as exc:
            log.error("OpenAI API call failed: %s", exc)
            return f"[Summary generation failed: {exc}]"


class AnthropicProvider(LLMProvider):
    """Anthropic API provider (Claude models)."""

    def __init__(self, model: str, api_key: str) -> None:
        try:
            import anthropic
        except ImportError as exc:
            raise ImportError(
                "anthropic package not installed. Run: pip install anthropic"
            ) from exc
        self.client = anthropic.Anthropic(api_key=api_key)
        self.model = model
        log.info("Initialized Anthropic provider with model: %s", model)

    def generate(self, prompt: str, max_tokens: int = 800, temperature: float = 0.1) -> str:
        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                temperature=temperature,
                messages=[{"role": "user", "content": prompt}],
            )
            return response.content[0].text
        except Exception as exc:
            log.error("Anthropic API call failed: %s", exc)
            return f"[Summary generation failed: {exc}]"


class OllamaProvider(LLMProvider):
    """Ollama provider for local models (llama3.2, mistral, etc.)."""

    def __init__(self, model: str, host: str) -> None:
        try:
            import ollama
        except ImportError as exc:
            raise ImportError(
                "ollama package not installed. Run: pip install ollama"
            ) from exc
        self.client = ollama.Client(host=host)
        self.model = model
        log.info("Initialized Ollama provider with model: %s at %s", model, host)

    def generate(self, prompt: str, max_tokens: int = 800, temperature: float = 0.1) -> str:
        try:
            response = self.client.chat(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                options={"temperature": temperature, "num_predict": max_tokens},
            )
            return response["message"]["content"]
        except Exception as exc:
            log.error("Ollama API call failed: %s", exc)
            return f"[Summary generation failed: {exc}]"


class NoOpProvider(LLMProvider):
    """Rule-based fallback when LLM is disabled.

    Produces one-line summaries from component metadata without calling an LLM.
    """

    def __init__(self) -> None:
        log.info("Using NoOp provider (LLM disabled, rule-based summaries only)")

    def generate(self, prompt: str, max_tokens: int = 800, temperature: float = 0.1) -> str:
        # We can't parse the prompt programmatically here, so we return a generic marker.
        # The actual summarizers will call rule-based logic directly when they detect NoOp.
        return "[LLM disabled — rule-based summary]"


def get_provider(config: dict) -> LLMProvider:
    """Factory: returns the configured LLM provider.

    Raises ValueError if the provider is enabled but API keys are missing.
    """
    if not config["llm"]["enabled"]:
        return NoOpProvider()

    provider_name = config["llm"]["provider"]

    if provider_name == "openai":
        env_key = config["llm"]["openai"]["env_key"]
        api_key = os.getenv(env_key)
        if not api_key:
            raise ValueError(
                f"OpenAI API key not found. Set environment variable: {env_key}"
            )
        return OpenAIProvider(
            model=config["llm"]["openai"]["model"],
            api_key=api_key,
        )

    elif provider_name == "anthropic":
        env_key = config["llm"]["anthropic"]["env_key"]
        api_key = os.getenv(env_key)
        if not api_key:
            raise ValueError(
                f"Anthropic API key not found. Set environment variable: {env_key}"
            )
        return AnthropicProvider(
            model=config["llm"]["anthropic"]["model"],
            api_key=api_key,
        )

    elif provider_name == "ollama":
        return OllamaProvider(
            model=config["llm"]["ollama"]["model"],
            host=config["llm"]["ollama"]["host"],
        )

    elif provider_name == "none":
        return NoOpProvider()

    else:
        raise ValueError(f"Unknown LLM provider: {provider_name}")
