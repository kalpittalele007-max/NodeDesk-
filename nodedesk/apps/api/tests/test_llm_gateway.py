from __future__ import annotations

import pytest
from pydantic import BaseModel

from app.services import llm_gateway
from helpers import auth, create_org, create_workspace, signup, tenant_session


class Answer(BaseModel):
    greeting: str
    score: int


def _workspace(client):
    s = signup(client)
    org = create_org(client, s["access_token"])
    ws = create_workspace(client, s["access_token"], org["id"])
    return s, org, ws


def test_structured_output_is_validated_and_metered(client):
    s, org, ws = _workspace(client)
    llm_gateway.set_stub_response('{"greeting": "hello", "score": 7}')
    try:
        with tenant_session(s["user"]["id"], ws["id"]) as session:
            result = llm_gateway.generate_structured_output(
                session,
                organization_id=org["id"],
                workspace_id=ws["id"],
                target_schema=Answer,
                system_prompt="You answer briefly.",
                user_prompt="Say hello.",
                model="stub/echo",
            )
            assert result.data.score == 7
            assert result.data.greeting == "hello"
            assert result.usage_id is not None
    finally:
        llm_gateway.set_stub_response(None)

    usage = client.get(f"/workspaces/{ws['id']}/usage", headers=auth(s["access_token"])).json()
    assert usage["requests"] == 1
    assert usage["input_tokens"] > 0
    assert usage["by_model"][0]["provider"] == "stub"


def test_validation_failure_retries_then_succeeds(client, monkeypatch):
    s, org, ws = _workspace(client)

    class FlakyProvider:
        name = "stub"

        def __init__(self):
            self.calls = 0

        def generate(self, **kwargs):
            self.calls += 1
            text = "this is not json" if self.calls == 1 else '{"greeting": "hi", "score": 3}'
            return llm_gateway.ProviderResponse(text=text, input_tokens=10, output_tokens=5)

    provider = FlakyProvider()
    monkeypatch.setattr(llm_gateway, "resolve_provider", lambda name: provider)

    with tenant_session(s["user"]["id"], ws["id"]) as session:
        result = llm_gateway.generate_structured_output(
            session,
            organization_id=org["id"],
            workspace_id=ws["id"],
            target_schema=Answer,
            system_prompt="sys",
            user_prompt="hi",
            model="stub/echo",
            max_attempts=3,
        )
    assert result.attempts == 2
    assert provider.calls == 2
    assert result.data.score == 3


def test_gateway_raises_and_still_records_usage_when_all_attempts_fail(client, monkeypatch):
    s, org, ws = _workspace(client)

    class BrokenProvider:
        name = "stub"

        def generate(self, **kwargs):
            return llm_gateway.ProviderResponse(text="nope", input_tokens=7, output_tokens=2)

    monkeypatch.setattr(llm_gateway, "resolve_provider", lambda name: BrokenProvider())

    with tenant_session(s["user"]["id"], ws["id"]) as session:
        with pytest.raises(llm_gateway.LLMGatewayError):
            llm_gateway.generate_structured_output(
                session,
                organization_id=org["id"],
                workspace_id=ws["id"],
                target_schema=Answer,
                system_prompt="sys",
                user_prompt="hi",
                model="stub/echo",
                max_attempts=2,
            )

    usage = client.get(f"/workspaces/{ws['id']}/usage", headers=auth(s["access_token"])).json()
    assert usage["requests"] == 1
    assert usage["input_tokens"] == 14  # 7 tokens x 2 attempts


def test_unknown_provider_is_rejected(client):
    with pytest.raises(llm_gateway.LLMGatewayError):
        llm_gateway.split_model("no-slash")


def test_cost_table_is_used_for_real_models():
    # gpt-4o-mini: $0.15 per 1M input, $0.60 per 1M output
    cost = llm_gateway.compute_cost_micros("gpt-4o-mini", 1_000_000, 0)
    assert cost == 150_000
    cost_out = llm_gateway.compute_cost_micros("gpt-4o-mini", 0, 1_000_000)
    assert cost_out == 600_000
