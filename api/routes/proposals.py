import contextlib
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from sse_starlette import EventSourceResponse

from routes.features import Conn
from services import call, llm, parse, proposals, speech, talk
from services.analysis import analyze
from services.catalog import TypeDef, catalog
from settings import get_settings

log = logging.getLogger(__name__)

router = APIRouter(tags=["proposals"])

CALLS_PER_HOUR = 20
"""Voice calls one address can start in an hour (speech is billed by the minute)."""


class ProposalCreated(BaseModel):
    id: uuid.UUID
    status: str


@router.get("/catalog")
async def get_catalog() -> list[TypeDef]:
    """Every class and listed subtype, each as its effective definition."""
    return [t for c in catalog().values() for t in c.expanded()]


@router.post("/proposals/parse")
async def parse_prompt(body: parse.ParseRequest) -> parse.ParseResult:
    """A typed prompt (and the current proposal, for follow-ups) as catalog parts."""
    try:
        return await parse.parse(body)
    except llm.LLMError as e:
        raise HTTPException(
            422, "Couldn't turn that into a proposal. Try describing it differently."
        ) from e
    except Exception as e:
        # Network, key or provider errors: answer cleanly so the browser shows a
        # message (an unhandled 500 carries no CORS headers and looks like a CORS error).
        log.exception("prompt parsing failed")
        raise HTTPException(503, llm.friendly_error(e)) from e


@router.post("/proposals", status_code=201)
async def create_proposal(conn: Conn, body: proposals.ProposalCreate) -> ProposalCreated:
    """Validate and store a proposal. Analysis streams from /proposals/{id}/events."""
    try:
        new_id = await proposals.create(conn, body)
    except proposals.ProposalError as e:
        raise HTTPException(422, str(e)) from e
    return ProposalCreated(id=new_id, status="draft")


@router.get("/proposals/{proposal_id}")
async def get_proposal(conn: Conn, proposal_id: uuid.UUID) -> proposals.StoredProposal:
    stored = await proposals.get(conn, proposal_id)
    if stored is None:
        raise HTTPException(404, "not_found")
    return stored


@router.get("/proposals/{proposal_id}/events")
async def proposal_events(request: Request, proposal_id: uuid.UUID) -> EventSourceResponse:
    """Server-sent events: status, fact_sheet, pros_cons, then done or error."""

    async def stream() -> AsyncIterator[dict[str, str]]:
        async for e in analyze(request.app.state.engine, request.app.state.redis, proposal_id):
            yield {"event": e.event, "data": json.dumps(e.data)}

    return EventSourceResponse(stream())


@router.post("/proposals/{proposal_id}/personas/{persona_id}/talk")
async def talk_to_persona(
    conn: Conn, proposal_id: uuid.UUID, persona_id: uuid.UUID, body: talk.TalkRequest
) -> talk.TalkReply:
    """A persona's spoken-style reply in a conversation about a proposal they reacted to."""
    try:
        context = await talk.load(conn, proposal_id, persona_id)
    except talk.NotFound as e:
        raise HTTPException(404, f"{e}_not_found") from e
    try:
        return await talk.reply(context, body)
    except llm.LLMError as e:
        raise HTTPException(422, "The persona couldn't answer that. Try again.") from e
    except Exception as e:
        # As with parsing: answer cleanly so the browser shows a message.
        log.exception("persona talk failed")
        raise HTTPException(503, llm.friendly_error(e)) from e


@router.websocket("/proposals/{proposal_id}/personas/{persona_id}/voice")
async def voice_call(ws: WebSocket, proposal_id: uuid.UUID, persona_id: uuid.UUID) -> None:
    """A voice call with a persona about a proposal they reacted to (see services/call.py)."""
    # Browsers don't apply CORS to WebSockets, and calls cost money: only our own pages.
    if ws.headers.get("origin") not in get_settings().cors_origins:
        await ws.close(code=1008, reason="origin not allowed")
        return
    await ws.accept()

    async def refuse(message: str) -> None:
        await ws.send_json({"type": "error", "message": message})
        await ws.send_json({"type": "ended", "reason": "refused"})
        await ws.close()

    caller = ws.client.host if ws.client else "unknown"
    key = f"voice-calls:{caller}:{int(time.time() // 3600)}"
    calls = await ws.app.state.redis.incr(key)
    await ws.app.state.redis.expire(key, 3600)
    if calls > CALLS_PER_HOUR:
        await refuse(f"That's {CALLS_PER_HOUR} calls this hour. Try again later.")
        return
    try:
        async with ws.app.state.engine.connect() as conn:
            context = await talk.load(conn, proposal_id, persona_id)
    except talk.NotFound:
        await refuse("This persona didn't react to this proposal.")
        return
    try:
        await call.Call(ws, context).run()
    except speech.SpeechError as e:
        log.warning("voice call failed: %s", e)
        await refuse("The voice service isn't available right now. Try again in a moment.")
    except WebSocketDisconnect:
        pass
    with contextlib.suppress(RuntimeError):
        await ws.close()
