"""A voice call with a persona over one WebSocket.

Browser -> server: binary frames of mic audio (16-bit mono PCM at 16 kHz), and
JSON {"type": "end"} to hang up.

Server -> browser, JSON:
  ready       {"voice": name, "max_seconds": n}   the call is live
  partial     {"text"}   live caption of what the caller is saying
  heard       {"text"}   the caller's finished turn
  thinking    {}         the persona is working out a reply
  reply       {"text"}   what the persona says (its caption), sent as audio starts
  reply_done  {}         the persona finished speaking
  interrupted {}         the caller talked over the persona: stop playback now
  error       {"message"}
  ended       {"reason"} the call is over (hung up, time limit, quiet too long)
and binary frames of the persona's speech (16-bit mono PCM at 24 kHz).

The caller can talk over the persona: once they've said a couple of words, the
reply in progress is cancelled. Calls are capped in length and end after a
long quiet spell, since both speech services bill by time.
"""

import asyncio
import contextlib
import logging
import re
import time
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from services import llm, speech, talk

log = logging.getLogger(__name__)

MAX_CALL_S = 300
QUIET_END_S = 60
"""End the call after this long with no one speaking."""
PLAYBACK_SLACK_S = 0.3
"""Browser buffering on top of the audio's own length."""
ECHO_SHARE = 0.7
"""Share of heard words that are the persona's own for it to count as echo."""
ECHO_AFTER_S = 2.0
"""Transcripts lag the audio: echo can still arrive this long after the reply ends."""
INTERRUPT_WORDS = 2
"""Words the caller must say over the persona to cut it off (ignores coughs and echo)."""


class Call:
    def __init__(self, ws: WebSocket, context: talk.Talk) -> None:
        self.ws = ws
        self.context = context
        self.voice = speech.voice_for(context.persona)
        self.history: list[talk.Turn] = []
        self.turns: asyncio.Queue[str] = asyncio.Queue()
        self.speaking: asyncio.Task | None = None
        self.last_activity = time.monotonic()
        self.ended: str | None = None
        self.said = ""
        """The persona's latest reply, to recognise it coming back through the mic."""
        self.said_until = 0.0

    async def send(self, kind: str, **data: Any) -> None:
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await self.ws.send_json({"type": kind, **data})

    async def run(self) -> None:
        async with speech.Transcriber() as stt:
            await self.send("ready", voice=self.voice.name, max_seconds=MAX_CALL_S)
            jobs = [
                asyncio.create_task(self._from_browser(stt)),
                asyncio.create_task(self._from_transcriber(stt)),
                asyncio.create_task(self._answer()),
                asyncio.create_task(self._clock()),
            ]
            try:
                done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
                for job in done:
                    if (e := job.exception()) and not isinstance(e, WebSocketDisconnect):
                        raise e
            finally:
                for job in [*jobs, self.speaking]:
                    if job:
                        job.cancel()
                await asyncio.gather(*jobs, return_exceptions=True)
        await self.send("ended", reason=self.ended or "hung up")

    async def _from_browser(self, stt: speech.Transcriber) -> None:
        while True:
            message = await self.ws.receive()
            if message["type"] == "websocket.disconnect":
                self.ended = "hung up"
                return
            if audio := message.get("bytes"):
                await stt.send(audio)
            elif (text := message.get("text")) and '"end"' in text:
                self.ended = "hung up"
                return

    async def _from_transcriber(self, stt: speech.Transcriber) -> None:
        async for kind, text in stt.events():
            text = text.strip()
            if not text:
                continue
            if self._echo(text):
                continue
            self.last_activity = time.monotonic()
            if kind == "partial":
                await self.send("partial", text=text)
                if self._is_speaking() and len(text.split()) >= INTERRUPT_WORDS:
                    await self._interrupt()
            else:
                await self._interrupt()
                await self.send("heard", text=text)
                await self.turns.put(text)

    async def _answer(self) -> None:
        carry: list[str] = []
        while True:
            said = carry or [await self.turns.get()]
            # The caller paused mid-thought: answer everything they said at once.
            while not self.turns.empty():
                said.append(self.turns.get_nowait())
            message = " ".join(said)
            await self.send("thinking")
            try:
                reply = await talk.reply(
                    self.context, talk.TalkRequest(message=message, history=self.history)
                )
            except llm.LLMError:
                await self.send("error", message="They didn't catch that. Try saying it again.")
                continue
            if not self.turns.empty():
                # They kept talking while the reply was written: answer all of it instead.
                carry = said
                continue
            carry = []
            self.history += [
                talk.Turn(speaker="them", text=message),
                talk.Turn(speaker="you", text=reply.reply),
            ]
            self.speaking = asyncio.create_task(self._say(reply.reply))
            with contextlib.suppress(asyncio.CancelledError):
                await self.speaking

    async def _say(self, text: str) -> None:
        """Stream the reply's audio, then wait out its playback: speech arrives faster
        than it plays, and the persona is still talking (so can be cut off) until the
        browser has played it all."""
        await self.send("reply", text=text)
        self.said = text
        started: float | None = None
        samples = 0
        async for pcm in speech.speak(text, self.voice):
            started = started or time.monotonic()
            samples += len(pcm) // 2
            await self.ws.send_bytes(pcm)
        if started is not None:
            plays_until = started + samples / speech.SPEECH_RATE + PLAYBACK_SLACK_S
            await asyncio.sleep(max(0.0, plays_until - time.monotonic()))
        await self.send("reply_done")
        self.last_activity = time.monotonic()
        self.said_until = self.last_activity + ECHO_AFTER_S

    def _echo(self, heard: str) -> bool:
        """Whether the mic picked up the persona's own voice (speakers, no headphones):
        mostly its words, while it's talking or just after."""
        if not self._is_speaking() and time.monotonic() > self.said_until:
            return False
        words = _words(heard)
        return bool(words) and len(words & _words(self.said)) / len(words) >= ECHO_SHARE

    def _is_speaking(self) -> bool:
        return self.speaking is not None and not self.speaking.done()

    async def _interrupt(self) -> None:
        if self._is_speaking():
            assert self.speaking
            self.speaking.cancel()
            await self.send("interrupted")

    async def _clock(self) -> None:
        started = time.monotonic()
        while True:
            await asyncio.sleep(1)
            now = time.monotonic()
            if now - started > MAX_CALL_S:
                self.ended = "time limit"
                return
            if not self._is_speaking() and now - self.last_activity > QUIET_END_S:
                self.ended = "quiet"
                return


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9']+", text.lower()))
