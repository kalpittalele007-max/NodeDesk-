"""NodeDesk AI voice receptionist — LiveKit Agents worker.

Pipeline: VAD (silero) → STT → NodeDesk turn endpoint (LLM) → TTS.

The worker is thin on purpose: it owns audio and transport (SIP via LiveKit),
while every answer and booking comes from the NodeDesk API so the voice channel
uses the SAME knowledge base and calendar as the chat modules:

    POST /workspaces/{ws}/voice/calls                     → greeting + call id
    POST /workspaces/{ws}/voice/calls/{id}/turns          → reply (FAQ / booking)
    POST /workspaces/{ws}/voice/calls/{id}/end            → outcome + duration

Auth: X-Service-Token header (VOICE_SERVICE_TOKEN), not a user session.

STATUS: this file is written against livekit-agents 1.8.x but was NOT executed
in the build sandbox (no LiveKit server, no SIP trunk, no provider keys). Treat
it as the wiring to finish once you have LiveKit Cloud + a SIP trunk + STT/TTS
credentials. Everything it calls is tested in the API.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time

import httpx
from livekit.agents import Agent, AgentSession, JobContext, WorkerOptions, cli, llm
from livekit.plugins import silero

logger = logging.getLogger("nodedesk.voice")

API_URL = os.environ.get("NODEDESK_API_URL", "http://localhost:8000")
SERVICE_TOKEN = os.environ.get("VOICE_SERVICE_TOKEN", "")
STT_PROVIDER = os.environ.get("VOICE_STT", "openai")      # openai | sarvam | deepgram
TTS_PROVIDER = os.environ.get("VOICE_TTS", "openai")      # openai | sarvam | elevenlabs


def _api() -> httpx.Client:
    return httpx.Client(base_url=API_URL, headers={"X-Service-Token": SERVICE_TOKEN}, timeout=20)


class NodeDeskTurnLLM(llm.LLM):
    """Turns one caller utterance into one assistant reply via the NodeDesk API."""

    def __init__(self, workspace_id: str, call_id: str, language: str = "en-IN"):
        super().__init__()
        self.workspace_id = workspace_id
        self.call_id = call_id
        self.language = language
        self._turns = 0

    async def chat(self, chat_ctx: llm.ChatContext, tools=None, conn_options=None):
        messages = [m for m in chat_ctx.messages() if m.role == "user"]
        caller_text = messages[-1].text_content if messages else ""

        started = time.perf_counter()
        try:
            with _api() as client:
                response = await asyncio.to_thread(
                    client.post,
                    f"/workspaces/{self.workspace_id}/voice/calls/{self.call_id}/turns",
                    json={"caller_text": caller_text},
                )
            response.raise_for_status()
            body = response.json()
            reply = body.get("reply") or "Sorry, could you repeat that?"
        except Exception as exc:  # error recovery: never leave the caller in silence
            logger.exception("turn failed: %s", exc)
            reply = "Sorry, I am having trouble right now. Let me transfer you to a member of our team."

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        self._turns += 1
        logger.info("turn %s: %s ms", self._turns, elapsed_ms)

        chunk = llm.ChatChunk(
            id=f"nodedesk-{self._turns}",
            delta=llm.ChoiceDelta(role="assistant", content=reply),
        )
        yield chunk


def _build_stt():
    if STT_PROVIDER == "openai":
        from livekit.plugins import openai

        return openai.STT(model="gpt-4o-mini-transcribe")
    if STT_PROVIDER == "sarvam":
        from livekit.plugins import sarvam  # pip install "livekit-agents[sarvam]"

        return sarvam.STT(language="hi-IN")
    from livekit.plugins import deepgram

    return deepgram.STT(model="nova-3")


def _build_tts():
    if TTS_PROVIDER == "openai":
        from livekit.plugins import openai

        return openai.TTS(voice="alloy")
    if TTS_PROVIDER == "sarvam":
        from livekit.plugins import sarvam  # Indian-language voices

        return sarvam.TTS(target_language_code="hi-IN", speaker="anushka")
    from livekit.plugins import elevenlabs

    return elevenlabs.TTS()


class Receptionist(Agent):
    def __init__(self, greeting: str):
        super().__init__(instructions=greeting)


async def entrypoint(ctx: JobContext) -> None:
    """Job metadata (from the SIP dispatch rule) carries the tenant context:
    {"workspace_id": "...", "from_number": "+91...", "provider_call_id": "..."}
    """
    await ctx.connect()
    meta = json.loads(ctx.job.metadata or "{}")
    workspace_id = meta["workspace_id"]

    with _api() as client:
        started = await asyncio.to_thread(
            client.post,
            f"/workspaces/{workspace_id}/voice/calls",
            json={
                "from_number": meta.get("from_number"),
                "to_number": meta.get("to_number"),
                "provider_call_id": meta.get("provider_call_id") or ctx.job.id,
                "provider": "livekit",
            },
        )
        started.raise_for_status()
        call = started.json()

    session = AgentSession(
        vad=silero.VAD.load(),                       # VAD
        stt=_build_stt(),                            # STT
        llm=NodeDeskTurnLLM(workspace_id, call["call_id"], call.get("language", "en-IN")),  # LLM
        tts=_build_tts(),                            # TTS
        allow_interruptions=True,                    # barge-in
    )

    await session.start(room=ctx.room, agent=Receptionist(call["greeting"]))
    await session.say(call["greeting"])

    outcome = "answered"
    try:
        await session.wait_for_disconnect()
    finally:
        try:
            with _api() as client:
                await asyncio.to_thread(
                    client.post,
                    f"/workspaces/{workspace_id}/voice/calls/{call['call_id']}/end",
                    json={"outcome": outcome},
                )
        except Exception:
            logger.exception("could not report call end")


if __name__ == "__main__":
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint))
