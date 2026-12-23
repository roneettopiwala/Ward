"""Call a persona by voice, end to end, without a browser.

    cd api && .venv/bin/python -m scripts.voice_check [--proposal <id>] [--out <dir>]

Needs the API running on :8000 and ELEVENLABS_API_KEY. Questions are spoken by
an ElevenLabs voice and streamed into the call as if from a mic (16 kHz PCM, in
real time, with silence between). Asks two questions, then talks over the
persona's second answer to check it stops. Prints every event with its time,
how long each spoken reply took to start, and saves the persona's replies as
WAV files. Costs a few cents of speech and LLM.
"""

import argparse
import asyncio
import json
import sys
import time
import uuid
import wave
from pathlib import Path

import websockets
from sqlalchemy import text

from db import create_engine
from services import speech

URL = "ws://localhost:8000/proposals/{p}/personas/{q}/voice"
ORIGIN = "http://localhost:3000"
CHUNK_S = 0.1
ASKER = speech.Voice("iP95p4xoKVk53GoZ742B", "Chris")
QUESTIONS = [
    "Hi! What do you think about this proposal?",
    "What would change your mind about it?",
    "Sorry to cut in, but are you a real person?",
]


async def _pcm(text_: str) -> bytes:
    return b"".join([c async for c in speech.speak(text_, ASKER, rate=speech.MIC_RATE)])


async def _pick(proposal: uuid.UUID | None) -> tuple[uuid.UUID, uuid.UUID]:
    engine = create_engine()
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT r.proposal_id, r.persona_id FROM persona_reactions r "
                    "JOIN personas p ON p.id = r.persona_id "
                    "WHERE (CAST(:p AS uuid) IS NULL OR r.proposal_id = :p) "
                    "ORDER BY p.gender IS NULL, r.created_at DESC LIMIT 1"
                ),
                {"p": proposal},
            )
        ).one()
    await engine.dispose()
    return row.proposal_id, row.persona_id


async def main(proposal: uuid.UUID | None, out: Path) -> int:
    proposal_id, persona_id = await _pick(proposal)
    questions = [await _pcm(q) for q in QUESTIONS]
    start = time.monotonic()
    stamp = lambda: f"{time.monotonic() - start:6.2f}s"  # noqa: E731
    events: list[str] = []
    replies: list[bytearray] = []
    asked_at: list[float] = []
    first_audio: list[float] = []
    silence = bytes(int(speech.MIC_RATE * CHUNK_S) * 2)
    speech_queue: asyncio.Queue[bytes] = asyncio.Queue()
    second_reply_playing = asyncio.Event()
    two_replies_done = asyncio.Event()

    async with websockets.connect(
        URL.format(p=proposal_id, q=persona_id), origin=ORIGIN, max_size=None
    ) as ws:

        async def mic() -> None:
            """Real-time audio: queued speech, else silence."""
            buffer = b""
            step = len(silence)
            while True:
                if not buffer and not speech_queue.empty():
                    buffer = speech_queue.get_nowait()
                if buffer:
                    chunk, buffer = buffer[:step], buffer[step:]
                    if not buffer:
                        asked_at.append(time.monotonic())  # they stopped talking
                else:
                    chunk = silence
                await ws.send(chunk.ljust(step, b"\0"))
                await asyncio.sleep(CHUNK_S)

        async def listen() -> None:
            async for msg in ws:
                if isinstance(msg, bytes):
                    if len(first_audio) < len(replies):
                        first_audio.append(time.monotonic())
                        if len(first_audio) == 2:
                            second_reply_playing.set()
                    replies[-1].extend(msg)
                    continue
                event = json.loads(msg)
                kind = event["type"]
                if kind == "partial":
                    continue
                events.append(kind)
                print(f"{stamp()}  {kind:11} {event.get('text') or event.get('message') or ''}"
                      f"{event.get('voice', '')}{event.get('reason', '')}")  # fmt: skip
                if kind == "reply":
                    replies.append(bytearray())
                if kind == "reply_done" and len(replies) == 1:
                    await speech_queue.put(questions[1])
                if kind == "reply_done" and events.count("reply_done") == 2:
                    two_replies_done.set()
                if kind == "ended":
                    return

        listener = asyncio.create_task(listen())
        sender = asyncio.create_task(mic())
        await speech_queue.put(questions[0])
        # Talk over the second answer about a second after it starts playing.
        await asyncio.wait_for(second_reply_playing.wait(), 90)
        await asyncio.sleep(1.0)
        await speech_queue.put(questions[2])
        await asyncio.wait_for(two_replies_done.wait(), 90)
        await ws.send(json.dumps({"type": "end"}))
        await asyncio.wait_for(listener, 10)
        sender.cancel()

    for i, pcm in enumerate(replies):
        path = out / f"reply-{i + 1}.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(speech.SPEECH_RATE)
            w.writeframes(bytes(pcm))
        print(f"saved {path} ({len(pcm) / 2 / speech.SPEECH_RATE:.1f}s)")
    waits = [f"{a - q:.1f}s" for q, a in zip(asked_at, first_audio, strict=False)]
    print(f"from end of question to first spoken word: {', '.join(waits)}")
    ok = "interrupted" in events and events.count("reply") >= 3
    print(
        "voice call passed" if ok else "voice call FAILED (expected 3 replies and an interruption)"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--proposal", type=uuid.UUID)
    parser.add_argument("--out", type=Path, default=Path(".cache/voice_check"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    sys.exit(asyncio.run(main(args.proposal, args.out)))
