import time
from collections.abc import AsyncIterator
from typing import Annotated, get_args

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from services.reactions import Theme

router = APIRouter(tags=["stats"])
CACHE_S = 600
"""Counting half a million parcels takes about a second; the counts change only on ingest."""
_cached: tuple[float, "Stats"] | None = None


async def connection(request: Request) -> AsyncIterator[AsyncConnection]:
    async with request.app.state.engine.connect() as conn:
        yield conn


Conn = Annotated[AsyncConnection, Depends(connection)]


class Stats(BaseModel):
    neighbourhoods: int
    parcels: int
    """Parcels with an address."""
    comments: int
    """Residents' comments from planning staff reports."""
    themes: int
    """Themes comments and reactions are tagged with."""


@router.get("/stats")
async def stats(conn: Conn) -> Stats:
    """Counts of what Ward knows, for the main menu."""
    global _cached
    if _cached and time.monotonic() - _cached[0] < CACHE_S:
        return _cached[1]
    row = (
        await conn.execute(
            text(
                "SELECT (SELECT count(*) FROM neighbourhoods) AS n, "
                "(SELECT count(*) FROM parcels WHERE address IS NOT NULL) AS p, "
                "(SELECT count(*) FROM comments) AS c"
            )
        )
    ).one()
    out = Stats(neighbourhoods=row.n, parcels=row.p, comments=row.c, themes=len(get_args(Theme)))
    _cached = (time.monotonic(), out)
    return out
