"""Verify the real OpenAI / Anthropic / Meta WhatsApp credentials.

Reads the same environment variables the API reads (.env), makes the smallest
possible real call to each provider and prints PASS or FAIL with the provider's
own message. It never prints a key.

    python scripts/verify_integrations.py                 # every configured provider
    python scripts/verify_integrations.py --llm openai
    python scripts/verify_integrations.py --whatsapp
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import get_settings  # noqa: E402
from app.services import llm_gateway  # noqa: E402


def check_llm(provider: str) -> bool:
    settings = get_settings()
    if provider == "openai":
        if not settings.openai_api_key:
            print("FAIL openai — OPENAI_API_KEY is not set")
            return False
        model = "gpt-4o-mini"
        client = llm_gateway.OpenAIProvider(settings.openai_api_key, settings.llm_timeout_seconds)
    elif provider == "anthropic":
        if not settings.anthropic_api_key:
            print("FAIL anthropic — ANTHROPIC_API_KEY is not set")
            return False
        model = "claude-haiku-4-5"
        client = llm_gateway.AnthropicProvider(settings.anthropic_api_key, settings.llm_timeout_seconds)
    else:
        print(f"FAIL unknown provider {provider!r} (use openai or anthropic)")
        return False

    try:
        out = client.generate(
            model=model,
            system_prompt='Reply with JSON only: {"ok": true}',
            user_prompt="Say ok.",
            max_output_tokens=20,
        )
    except Exception as exc:  # the provider's own message, verbatim
        print(f"FAIL {provider} — {type(exc).__name__}: {exc}")
        return False

    try:
        parsed = json.loads(out.text)
    except Exception:
        print(f"FAIL {provider} — model returned non-JSON: {out.text[:120]!r}")
        return False

    if parsed.get("ok") is not True:
        print(f"FAIL {provider} — unexpected answer: {parsed}")
        return False

    print(f"PASS {provider} — model {model} answered JSON "
          f"(in {out.input_tokens} tok, out {out.output_tokens} tok)")
    return True


def check_whatsapp() -> bool:
    import httpx

    settings = get_settings()
    if not settings.meta_whatsapp_access_token or not settings.meta_whatsapp_phone_number_id:
        print("FAIL whatsapp — META_WHATSAPP_ACCESS_TOKEN and META_WHATSAPP_PHONE_NUMBER_ID must be set")
        return False

    url = (
        f"https://graph.facebook.com/{settings.meta_whatsapp_api_version}/"
        f"{settings.meta_whatsapp_phone_number_id}"
    )
    try:
        resp = httpx.get(
            url,
            params={"fields": "display_phone_number,verified_name,quality_rating"},
            headers={"Authorization": f"Bearer {settings.meta_whatsapp_access_token}"},
            timeout=20.0,
        )
    except Exception as exc:
        print(f"FAIL whatsapp — {type(exc).__name__}: {exc}")
        return False

    if resp.status_code != 200:
        try:
            err = resp.json().get("error", {})
            message = err.get("message") or resp.text[:200]
            code = err.get("code")
        except Exception:
            message, code = resp.text[:200], None
        print(f"FAIL whatsapp — HTTP {resp.status_code} (code {code}): {message}")
        return False

    body = resp.json()
    print(f"PASS whatsapp — {body.get('verified_name', '?')} · "
          f"{body.get('display_phone_number', '?')} · quality {body.get('quality_rating', '?')}")

    if not settings.meta_whatsapp_verify_token:
        print("WARN whatsapp — META_WHATSAPP_VERIFY_TOKEN is empty: the webhook GET will be refused")
    if not settings.meta_whatsapp_app_secret:
        print("WARN whatsapp — META_WHATSAPP_APP_SECRET is empty: inbound webhooks will be rejected")
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--llm", choices=["openai", "anthropic"], help="check one LLM provider")
    parser.add_argument("--whatsapp", action="store_true", help="check the Meta WhatsApp credentials")
    args = parser.parse_args()

    settings = get_settings()
    results: list[bool] = []

    if args.llm:
        results.append(check_llm(args.llm))
    elif not args.whatsapp:
        for provider in ("openai", "anthropic"):
            if (provider == "openai" and settings.openai_api_key) or (
                provider == "anthropic" and settings.anthropic_api_key
            ):
                results.append(check_llm(provider))
        if not results:
            print("no LLM key is set — set OPENAI_API_KEY or ANTHROPIC_API_KEY")

    if args.whatsapp or not args.llm:
        if args.whatsapp or settings.meta_whatsapp_access_token:
            results.append(check_whatsapp())

    if not results:
        print("nothing to check — set a key in the environment and run again")
        return 2
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
