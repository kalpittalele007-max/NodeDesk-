"""The single LLM gateway.

Every AI call in NodeDesk goes through `generate_structured_output`. No module
talks to a provider directly. The gateway owns:

  * provider selection and adapter boundaries
  * strict structured output (Pydantic schema validation + one repair retry)
  * timeouts and bounded retry/backoff
  * token metering and cost accounting into `usage_ledger`

Model strings are "provider/model", e.g. "openai/gpt-4o-mini",
"anthropic/claude-sonnet-4-5", or "stub/echo" for the deterministic test provider.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from ..config import get_settings
from . import usage as usage_service

# Price per 1,000,000 tokens, in micro-units of the currency (1e-6 USD).
# Keep this table next to the gateway: it is the one place costs are defined.
MODEL_PRICES: dict[str, tuple[int, int]] = {
    "gpt-4o-mini": (150_000, 600_000),      # $0.15 in / $0.60 out
    "gpt-4o": (2_500_000, 10_000_000),      # $2.50 in / $10.00 out
    "claude-sonnet-4-5": (3_000_000, 15_000_000),
    "claude-haiku-4-5": (1_000_000, 5_000_000),
    "echo": (0, 0),                          # stub provider
}


class LLMGatewayError(RuntimeError):
    """Raised when the gateway could not produce a schema-valid answer."""


class LLMUsageLimitError(LLMGatewayError):
    """The workspace's plan budget is used up — the call is refused."""


@dataclass
class ProviderResponse:
    text: str
    input_tokens: int
    output_tokens: int


class Provider(Protocol):
    name: str

    def generate(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        max_output_tokens: int,
        images: list[tuple[bytes, str]] | None = None,
    ) -> ProviderResponse: ...


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------

_STUB_RESPONSE: str | None = None


def set_stub_response(text: str | None) -> None:
    """Test hook: make the stub provider return this exact text."""
    global _STUB_RESPONSE
    _STUB_RESPONSE = text


class StubProvider:
    """Deterministic, offline provider used by the test suite and local dev."""

    name = "stub"

    def generate(self, *, model: str, system_prompt: str, user_prompt: str,
                 max_output_tokens: int,
                 images: list[tuple[bytes, str]] | None = None) -> ProviderResponse:
        text = _STUB_RESPONSE if _STUB_RESPONSE is not None else "{}"
        prompt_chars = len(system_prompt) + len(user_prompt)
        return ProviderResponse(
            text=text,
            input_tokens=max(1, prompt_chars // 4),
            output_tokens=max(1, len(text) // 4),
        )


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str, timeout: float = 30.0):
        self.api_key = api_key
        self.timeout = timeout

    def generate(self, *, model: str, system_prompt: str, user_prompt: str,
                 max_output_tokens: int,
                 images: list[tuple[bytes, str]] | None = None) -> ProviderResponse:
        import base64

        import httpx

        if not self.api_key:
            raise LLMGatewayError("OPENAI_API_KEY is not configured")

        user_content: object = user_prompt
        if images:
            user_content = [{"type": "text", "text": user_prompt}]
            for data, media_type in images:
                b64 = base64.b64encode(data).decode("ascii")
                user_content.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:{media_type};base64,{b64}"},
                })

        resp = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                "max_tokens": max_output_tokens,
                "response_format": {"type": "json_object"},
                "temperature": 0,
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        body = resp.json()
        usage = body.get("usage", {})
        return ProviderResponse(
            text=body["choices"][0]["message"]["content"],
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
        )


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str, timeout: float = 30.0):
        self.api_key = api_key
        self.timeout = timeout

    def generate(self, *, model: str, system_prompt: str, user_prompt: str,
                 max_output_tokens: int,
                 images: list[tuple[bytes, str]] | None = None) -> ProviderResponse:
        import base64

        import httpx

        if not self.api_key:
            raise LLMGatewayError("ANTHROPIC_API_KEY is not configured")

        user_content: object = user_prompt
        if images:
            user_content = [{"type": "text", "text": user_prompt}]
            for data, media_type in images:
                user_content.append({
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media_type,
                        "data": base64.b64encode(data).decode("ascii"),
                    },
                })

        resp = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": model,
                "system": system_prompt,
                "max_tokens": max_output_tokens,
                "messages": [{"role": "user", "content": user_content}],
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        body = resp.json()
        text = "".join(block.get("text", "") for block in body.get("content", []))
        usage = body.get("usage", {})
        return ProviderResponse(
            text=text,
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
        )



def _extract_json(text: str) -> str:
    """Pull the JSON object out of a model reply.

    Real providers sometimes wrap the object in a ```json fence or add a
    sentence before it; the stub never does.
    """
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
        t = t.strip()
    if t.startswith("{") and t.endswith("}"):
        return t
    start, end = t.find("{"), t.rfind("}")
    if start != -1 and end > start:
        return t[start:end + 1]
    return t


def split_model(model: str) -> tuple[str, str]:
    if "/" not in model:
        raise LLMGatewayError(f'model must look like "provider/model", got {model!r}')
    provider, model_name = model.split("/", 1)
    return provider, model_name


def resolve_provider(provider_name: str) -> Provider:
    settings = get_settings()
    if provider_name == "stub":
        return StubProvider()
    if provider_name == "openai":
        return OpenAIProvider(settings.openai_api_key, settings.llm_timeout_seconds)
    if provider_name == "anthropic":
        return AnthropicProvider(settings.anthropic_api_key, settings.llm_timeout_seconds)
    raise LLMGatewayError(f"unknown provider {provider_name!r}")


def compute_cost_micros(model_name: str, input_tokens: int, output_tokens: int) -> int:
    price_in, price_out = MODEL_PRICES.get(model_name, (0, 0))
    return round(input_tokens * price_in / 1_000_000 + output_tokens * price_out / 1_000_000)


# ---------------------------------------------------------------------------
# Gateway
# ---------------------------------------------------------------------------

SchemaT = TypeVar("SchemaT", bound=BaseModel)


@dataclass
class GatewayResult:
    data: BaseModel
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    cost_micros: int
    attempts: int
    usage_id: int | None = None
    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))


def generate_structured_output(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str | None,
    target_schema: type[SchemaT],
    system_prompt: str,
    user_prompt: str,
    model: str | None = None,
    metadata: dict[str, Any] | None = None,
    max_output_tokens: int = 1024,
    max_attempts: int | None = None,
    images: list[tuple[bytes, str]] | None = None,
) -> GatewayResult:
    settings = get_settings()
    model = model or settings.llm_default_model
    provider_name, model_name = split_model(model)
    provider = resolve_provider(provider_name)
    attempts_allowed = max_attempts or settings.llm_max_attempts
    request_id = str(uuid.uuid4())

    # Phase 10: the plan's AI budget is enforced before the provider is called.
    if workspace_id:
        from . import commercial

        try:
            commercial.check_llm_budget(session, str(workspace_id))
        except commercial.UsageLimitExceeded as exc:
            raise LLMUsageLimitError(str(exc)) from exc

    schema_text = json.dumps(target_schema.model_json_schema())
    prompt = (
        f"{user_prompt}\n\n"
        "Reply with a single JSON object only. It must validate against this JSON Schema:\n"
        f"{schema_text}"
    )

    total_in = total_out = 0
    last_error: Exception | None = None
    attempts = 0

    for attempt in range(1, attempts_allowed + 1):
        attempts = attempt
        try:
            response = provider.generate(
                model=model_name,
                system_prompt=system_prompt,
                user_prompt=prompt,
                max_output_tokens=max_output_tokens,
                images=images,
            )
        except Exception as exc:  # transport error, timeout, missing key
            last_error = exc
            time.sleep(min(0.25 * attempt, 1.0))
            continue

        total_in += response.input_tokens
        total_out += response.output_tokens

        try:
            parsed = target_schema.model_validate_json(_extract_json(response.text))
        except ValidationError as exc:
            last_error = exc
            prompt = (
                f"{user_prompt}\n\n"
                f"Your previous reply was rejected: {exc.errors()[:3]}. "
                "Reply again with JSON only, matching the schema exactly."
            )
            continue

        cost_micros = compute_cost_micros(model_name, total_in, total_out)
        usage_id = usage_service.record_usage(
            session,
            organization_id=organization_id,
            workspace_id=workspace_id,
            kind="llm",
            provider=provider_name,
            model=model_name,
            input_tokens=total_in,
            output_tokens=total_out,
            cost_micros=cost_micros,
            request_id=request_id,
            metadata={"schema": target_schema.__name__, **(metadata or {})},
        )
        return GatewayResult(
            data=parsed,
            model=model_name,
            provider=provider_name,
            input_tokens=total_in,
            output_tokens=total_out,
            cost_micros=cost_micros,
            attempts=attempts,
            usage_id=usage_id,
            request_id=request_id,
        )

    # Every attempt failed: still record the tokens that were spent.
    if total_in or total_out:
        usage_service.record_usage(
            session,
            organization_id=organization_id,
            workspace_id=workspace_id,
            kind="llm",
            provider=provider_name,
            model=model_name,
            input_tokens=total_in,
            output_tokens=total_out,
            cost_micros=compute_cost_micros(model_name, total_in, total_out),
            request_id=request_id,
            metadata={"schema": target_schema.__name__, "failed": True, **(metadata or {})},
        )
    raise LLMGatewayError(
        f"no schema-valid answer after {attempts} attempt(s): {last_error}"
    ) from last_error
