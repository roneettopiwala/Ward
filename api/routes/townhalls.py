"""Town halls: create one for a proposal, read it, run a round (streamed)."""

import json
import logging
import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sse_starlette import EventSourceResponse

from routes.features import Conn
from services import llm, townhall

log = logging.getLogger(__name__)

router = APIRouter(tags=["townhalls"])

ROUND_LOCK_S = 600
"""A round holds the town hall's lock at most this long (a crashed round frees it)."""


class TownHallCreated(BaseModel):
    id: uuid.UUID


@router.post("/proposals/{proposal_id}/townhalls", status_code=201)
async def create_townhall(conn: Conn, proposal_id: uuid.UUID) -> TownHallCreated:
    """A town hall whose room is everyone who reacted to the proposal."""
    try:
        return TownHallCreated(id=await townhall.create(conn, proposal_id))
    except townhall.NotFound as e:
        raise HTTPException(404, "no_reactions") from e


@router.get("/townhalls/{townhall_id}")
async def get_townhall(conn: Conn, townhall_id: uuid.UUID) -> townhall.TownHall:
    try:
        return await townhall.load(conn, townhall_id)
    except townhall.NotFound as e:
        raise HTTPException(404, "not_found") from e


@router.post("/townhalls/{townhall_id}/variant")
async def make_variant(conn: Conn, townhall_id: uuid.UUID) -> townhall.Variant:
    """The proposal revised by the room's latest compromise: new parts and commitments,
    for the web app to preview and analyze as a new version."""
    try:
        return await townhall.variant(conn, townhall_id)
    except townhall.NotFound as e:
        raise HTTPException(404, "not_found") from e
    except townhall.RoundError as e:
        raise HTTPException(409, str(e)) from e
    except llm.LLMError as e:
        raise HTTPException(422, "Couldn't turn the compromise into a variant. Try again.") from e


@router.get("/townhalls/{townhall_id}/round")
async def run_round(
    request: Request, townhall_id: uuid.UUID, question: str | None = None
) -> EventSourceResponse:
    """Server-sent events for one round: question, speaking, turn (with everyone's
    updated stance), then round_done, or error."""
    if question and len(question) > 500:
        raise HTTPException(422, "question_too_long")
    redis = request.app.state.redis
    lock = f"townhall:{townhall_id}:round"

    async def stream() -> AsyncIterator[dict[str, str]]:
        if not await redis.set(lock, "1", nx=True, ex=ROUND_LOCK_S):
            yield _error("A round is already running in this town hall.")
            return
        try:
            async for e in townhall.run_round(request.app.state.engine, townhall_id, question):
                yield {"event": e["event"], "data": json.dumps(e["data"])}
        except townhall.NotFound:
            yield _error("This town hall doesn't exist.")
        except townhall.RoundError as e:
            yield _error(str(e))
        except Exception as e:
            log.exception("town hall round failed")
            yield _error(llm.friendly_error(e))
        finally:
            await redis.delete(lock)

    return EventSourceResponse(stream())


def _error(message: str) -> dict[str, str]:
    return {"event": "error", "data": json.dumps({"message": message})}
