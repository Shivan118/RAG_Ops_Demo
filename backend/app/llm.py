"""Step 7: the LLM client.

LLM_PROVIDER=openai -> real answers from OpenAI (needs OPENAI_API_KEY).
LLM_PROVIDER=mock   -> deterministic fake answers, no network, no cost.
                       Used by the test-suite and for wiring up the UI offline.

Both clients expose the same `chat(system, user)` method, so the rest of the
code never needs to know which one it is talking to.
"""
import re
from typing import Protocol

from app.config import Settings
from app.exceptions import LLMError


class LLMClient(Protocol):
    name: str

    def chat(self, system: str, user: str) -> str: ...


class OpenAIClient:
    def __init__(self, api_key: str, model: str, temperature: float, max_tokens: int):
        from openai import OpenAI

        self.client = OpenAI(api_key=api_key, timeout=60, max_retries=2)
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.name = f"openai:{model}"

    def chat(self, system: str, user: str) -> str:
        import openai

        try:
            resp = self.client.chat.completions.create(
                model=self.model,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            )
        except openai.AuthenticationError as exc:
            raise LLMError("OpenAI rejected the API key. Check OPENAI_API_KEY in .env.") from exc
        except openai.RateLimitError as exc:
            raise LLMError("OpenAI rate limit or quota exceeded. Try again shortly.") from exc
        except openai.APIError as exc:
            raise LLMError(f"OpenAI API error: {exc}") from exc
        return (resp.choices[0].message.content or "").strip()


class MockLLMClient:
    """Offline stand-in: echoes the first excerpt so citations can be tested."""

    name = "mock"

    def chat(self, system: str, user: str) -> str:
        if "Standalone question:" in user:  # query-rewrite call
            return re.search(r"Follow-up question: (.*)", user).group(1).strip()
        match = re.search(r"\[S1\][^\n]*\n(.+?)(?:\n\n\[S\d+\]|\n\nQuestion:)", user, re.S)
        if not match:
            return "[MOCK] I couldn't find that in the uploaded documents."
        snippet = " ".join(match.group(1).split())[:200]
        return f"[MOCK] Based on the document: {snippet} [S1]"


def build_llm(settings: Settings) -> LLMClient:
    provider = settings.llm_provider.lower()
    if provider == "mock":
        return MockLLMClient()
    if provider == "openai":
        if not settings.openai_api_key:
            raise LLMError("LLM_PROVIDER=openai but OPENAI_API_KEY is empty. Set it in backend/.env.")
        return OpenAIClient(
            settings.openai_api_key, settings.openai_model,
            settings.llm_temperature, settings.llm_max_tokens,
        )
    raise LLMError(f"Unknown LLM_PROVIDER '{settings.llm_provider}'. Use 'openai' or 'mock'.")
