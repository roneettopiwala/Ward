from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncConnection

from services import search as search_

router = APIRouter(tags=["search"])


async def connection(request: Request) -> AsyncIterator[AsyncConnection]:
    async with request.app.state.engine.connect() as conn:
        yield conn


Conn = Annotated[AsyncConnection, Depends(connection)]


@router.get("/search")
async def search(conn: Conn, q: Annotated[str, Query(max_length=120)] = "") -> list[search_.Result]:
    """Addresses and named places matching what was typed, best first."""
    return await search_.search(conn, q)
