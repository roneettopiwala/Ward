"""ElevenLabs speech for persona calls: a voice per persona, speech-to-text and
text-to-speech.

Voices are ElevenLabs' premade ones (every account has them), picked by the
persona's gender and age band and then fixed by their id, so a persona always
sounds the same. Only North American voices are used: a persona's voice never
follows from their background, the same rule as their written voice (see
services/voices.py). Personas made before gender was sampled get a neutral voice.
"""

import base64
import hashlib
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import websockets

from services.personas import Persona
from settings import get_settings

API = "https://api.elevenlabs.io"
STT_URL = "wss://api.elevenlabs.io/v1/speech-to-text/realtime"
MIC_RATE = 16000
"""The browser sends 16-bit mono PCM at this rate."""
SPEECH_RATE = 24000
"""Replies are sent back as 16-bit mono PCM at this rate."""
END_OF_TURN_S = 0.9
"""Silence that ends the caller's turn."""


@dataclass(frozen=True)
class Voice:
    id: str
    name: str


# ElevenLabs premade voices, by gender and age band.
VOICES: dict[tuple[str, str], list[Voice]] = {
    ("woman", "young"): [
        Voice("EXAVITQu4vr4xnSDxMaL", "Sarah"),
        Voice("FGY2WhTYpPnrIDTdsKH5", "Laura"),
        Voice("cgSgspJ2msm6clMCkdW9", "Jessica"),
    ],
    ("woman", "middle"): [
        Voice("hpp4J3VqNfWAUOO0d1Us", "Bella"),
        Voice("XrExE9yKIg1WjnnlVkGX", "Matilda"),
    ],
    # No older woman among the premade voices; the middle-aged ones stand in.
    ("woman", "old"): [
        Voice("XrExE9yKIg1WjnnlVkGX", "Matilda"),
        Voice("hpp4J3VqNfWAUOO0d1Us", "Bella"),
    ],
    ("man", "young"): [
        Voice("bIHbv24MWmeRgasZH58o", "Will"),
        Voice("TX3LPaxmHKxFdv7VOQHJ", "Liam"),
    ],
    ("man", "middle"): [
        Voice("CwhRBWXzGAHq8TQ4Fs17", "Roger"),
        Voice("cjVigY5qzO86Huf0OWal", "Eric"),
        Voice("iP95p4xoKVk53GoZ742B", "Chris"),
        Voice("nPczCjzI2devNBz1zQrb", "Brian"),
    ],
    ("man", "old"): [
        Voice("pqHfZKP75CvOlQylNhV4", "Bill"),
        Voice("CwhRBWXzGAHq8TQ4Fs17", "Roger"),
    ],
}
NEUTRAL = Voice("SAz9YHcvj6GT2YYXdXww", "River")


class SpeechError(Exception):
    pass


def api_key() -> str:
    key = get_settings().elevenlabs_api_key
    if not key:
        raise SpeechError("Voice calls need ELEVENLABS_API_KEY in api/.env.")
    return key


def voice_for(p: Persona) -> Voice:
    if p.gender not in ("woman", "man"):
        return NEUTRAL
    band = "young" if p.age < 35 else "middle" if p.age < 65 else "old"
    options = VOICES[(p.gender, band)]
    pick = int(hashlib.sha256(str(p.id).encode()).hexdigest(), 16) % len(options)
    return options[pick]


async def speak(text: str, voice: Voice, rate: int = SPEECH_RATE) -> AsyncIterator[bytes]:
    """The text as 16-bit mono PCM at `rate` Hz, streamed as it's made."""
    settings = get_settings()
    async with (
        httpx.AsyncClient(timeout=30) as client,
        client.stream(
            "POST",
            f"{API}/v1/text-to-speech/{voice.id}/stream",
            params={"output_format": f"pcm_{rate}"},
            headers={"xi-api-key": api_key()},
            json={"text": text, "model_id": settings.tts_model},
        ) as r,
    ):
        if r.status_code != 200:
            raise SpeechError(
                f"text-to-speech failed ({r.status_code}): {(await r.aread())[:200]!r}"
            )
        odd = b""
        async for chunk in r.aiter_bytes():
            # Keep whole 16-bit samples together.
            chunk = odd + chunk
            cut = len(chunk) - len(chunk) % 2
            odd = chunk[cut:]
            if cut:
                yield chunk[:cut]


class Transcriber:
    """A realtime speech-to-text session: send mic audio, read transcript events.
    The caller's turn ends after END_OF_TURN_S of silence (ElevenLabs' VAD)."""

    def __init__(self) -> None:
        self._ws: websockets.ClientConnection | None = None

    async def __aenter__(self) -> "Transcriber":
        params = {
            "model_id": get_settings().stt_model,
            "audio_format": f"pcm_{MIC_RATE}",
            "language_code": "en",
            "commit_strategy": "vad",
            "vad_silence_threshold_secs": str(END_OF_TURN_S),
        }
        query = "&".join(f"{k}={v}" for k, v in params.items())
        try:
            self._ws = await websockets.connect(
                f"{STT_URL}?{query}", additional_headers={"xi-api-key": api_key()}
            )
        except websockets.InvalidStatus as e:
            status = e.response.status_code
            raise SpeechError(f"speech-to-text refused the connection ({status})") from e
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._ws:
            await self._ws.close()

    async def send(self, pcm: bytes) -> None:
        assert self._ws
        await self._ws.send(
            json.dumps(
                {
                    "message_type": "input_audio_chunk",
                    "audio_base_64": base64.b64encode(pcm).decode(),
                    "commit": False,
                    "sample_rate": MIC_RATE,
                }
            )
        )

    async def events(self) -> AsyncIterator[tuple[str, str]]:
        """("partial" | "final", text) as the caller speaks; raises SpeechError on errors."""
        assert self._ws
        async for raw in self._ws:
            msg = json.loads(raw)
            kind = msg.get("message_type")
            if kind == "partial_transcript":
                yield "partial", msg.get("text", "")
            elif kind == "committed_transcript":
                yield "final", msg.get("text", "")
            elif "error" in msg:
                raise SpeechError(f"speech-to-text {kind}: {msg['error']}")
