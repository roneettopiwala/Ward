"""The analysis pipeline: proposal -> fact sheet -> pros/cons + persona reactions.

A plain async generator over an engine and Redis, so scripts (Phase 9 eval)
can run it without the web app: `async for event in analyze(engine, redis, id)`.

After the fact sheet, pros/cons and persona reactions run at the same time;
their events are merged into one stream in the order they happen.
"""

import asyncio
import hashlib
import json
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from functools import lru_cache
from typing import Any, Literal

from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from services import areas, context, impact, llm, personas, proposals, reactions, retrieval
from services.catalog import CATALOG_DIR, Stack
from services.facts import FACTS_VERSION, FactSheet, ProposalInput, build_fact_sheet
from services.pros_cons import ProsConsResult, generate
from services.rates import DATA as RATES_DATA
from settings import get_settings

log = logging.getLogger(__name__)

CACHE_TTL_S = 7 * 24 * 3600
# Below this share of valid reactions, the persona step counts as failed.
MIN_REACTION_SHARE = 0.5
# How many personas react to each proposal, across the neighbourhoods it affects.
PERSONAS_PER_PROPOSAL = 15
# Seats for people from elsewhere whose places (a stadium they go to, say) the
# proposal replaces, and for citywide personas when the site is a landmark.
AFFECTED_SEATS = 3
CITYWIDE_SEATS = 3
# Most seats one neighbourhood's pool (16 personas) fills, so its least concerned
# people sit out and the rest go to concerned people nearby.
LOCAL_CAP = 12


class AnalysisEvent(BaseModel):
    event: Literal[
        "status",
        "fact_sheet",
        "context",
        "pros_cons",
        "personas",
        "persona",
        "sentiment",
        "done",
        "error",
    ]
    data: dict[str, Any]


Emit = Callable[[AnalysisEvent], Awaitable[None]]


class PersonaError(Exception):
    pass


@lru_cache
def _data_version() -> str:
    """Changes whenever the catalog, the rates or the fact code change, so cached
    analyses built on older facts aren't served."""
    files = sorted(CATALOG_DIR.glob("*.yaml")) + [RATES_DATA]
    digest = hashlib.sha256(str(FACTS_VERSION).encode())
    for path in files:
        digest.update(path.name.encode() + path.read_bytes())
    return digest.hexdigest()[:16]


def cache_key(proposal: ProposalInput) -> str:
    geometry = hashlib.sha256(json.dumps(proposal.geometry, sort_keys=True).encode()).hexdigest()
    key = json.dumps(
        {
            "parts": [part.model_dump() for part in proposal.parts()],
            "replaces": sorted(proposal.replaces),
            "geometry": geometry,
            "model": get_settings().llm_model,
            "data": _data_version(),
        },
        sort_keys=True,
    )
    return "analysis:" + hashlib.sha256(key.encode()).hexdigest()


async def analyze(
    engine: AsyncEngine,
    redis: Redis,
    proposal_id: uuid.UUID,
    holdout: context.Holdout = context.NO_HOLDOUT,
) -> AsyncIterator[AnalysisEvent]:
    """Analyse a stored proposal. `holdout` hides a past application's own comments
    and the application itself from personas (Phase 9 replays)."""
    async with engine.connect() as conn:
        stored = await proposals.get(conn, proposal_id)
        if stored is None:
            yield AnalysisEvent(event="error", data={"message": "proposal not found"})
            return
        cards = await proposals.reaction_cards(conn, proposal_id)
        if stored.status == "done" and stored.fact_sheet and stored.pros_cons and cards:
            async for e in _replay(stored.fact_sheet, stored.pros_cons, cards, stored.context):
                yield e
            return

        await proposals.set_status(conn, proposal_id, "analyzing")
        yield AnalysisEvent(event="status", data={"status": "analyzing"})
        try:
            stack = Stack.of(stored.proposal.parts())
            key = cache_key(stored.proposal)
            cached = await redis.get(key)
            hit = json.loads(cached) if cached else None
            if hit:
                # Pros and cons come from facts only, so they're shared across
                # commitments; the sheet still carries this proposal's own.
                sheet = FactSheet.model_validate(hit["fact_sheet"]).model_copy(
                    update={"commitments": stored.proposal.commitments}
                )
            else:
                sheet = await build_fact_sheet(conn, stored.proposal)
            await proposals.save_fact_sheet(conn, proposal_id, sheet)
            yield _sheet_event(sheet)

            async def pros_cons(emit: Emit) -> None:
                if hit:
                    result = ProsConsResult.model_validate(hit["pros_cons"])
                else:
                    await emit(_status("writing pros and cons"))
                    result = await generate(sheet)
                    await redis.set(
                        key,
                        json.dumps(
                            {"fact_sheet": sheet.model_dump(), "pros_cons": result.model_dump()}
                        ),
                        ex=CACHE_TTL_S,
                    )
                async with engine.connect() as c:
                    await proposals.save_pros_cons(c, proposal_id, result)
                await emit(_pros_cons_event(result))

            async def persona_reactions(emit: Emit) -> None:
                await _personas(engine, proposal_id, stored.proposal, stack, sheet, emit, holdout)

            async for e in _merge(pros_cons, persona_reactions):
                yield e
            await proposals.set_status(conn, proposal_id, "done")
            yield AnalysisEvent(event="done", data={})
        except Exception as e:
            log.exception("analysis of %s failed", proposal_id)
            await conn.rollback()
            await proposals.set_status(conn, proposal_id, "failed")
            yield AnalysisEvent(event="error", data={"message": _message(e)})


def choose(
    seats: dict[int, int],
    pools: dict[int, list[personas.Persona]],
    *,
    outside: list[personas.Persona],
    nearby: list[personas.Persona],
    citywide: list[personas.Persona],
    citywide_seats: int,
    relevant_to: list[str],
    on_site: set[str],
    landmark: bool,
) -> list[personas.Persona]:
    """Who reacts. No LLM or database, so scripts can check it cheaply.

    Each neighbourhood's seats go to its most concerned personas, but no pool
    fills more than LOCAL_CAP seats, so the least concerned locals sit out. The
    seats that frees go to concerned people from other neighbourhoods in the
    impact area whose personas exist already. Citywide seats (landmarks, and
    places like stadiums that draw from across the city) go to concerned
    citywide personas. Whatever is left goes back to the best-ranked locals.
    """
    chosen = list(outside)

    def concerned(p: personas.Persona) -> bool:
        return personas.relevance(p, relevant_to) > 0 or personas.uses_any(p, on_site)

    def pick(candidates: list[personas.Persona], n: int, only_concerned: bool) -> int:
        taken = {p.id for p in chosen}
        free = [p for p in candidates if p.id not in taken and (concerned(p) or not only_concerned)]
        picked = personas.select(free, relevant_to, limit=n, touched=on_site) if n > 0 else []
        chosen.extend(picked)
        return len(picked)

    spare = 0
    for nid, n in seats.items():
        take = min(n, LOCAL_CAP)
        spare += n - pick(pools[nid], take, only_concerned=False)
    # A landmark's citywide seats go to anyone from across the city; a venue's only
    # to people it concerns (sports fans for an arena).
    spare += citywide_seats - pick(citywide, citywide_seats, only_concerned=not landmark)
    spare -= pick(nearby, spare, only_concerned=True)
    pick([p for pool in pools.values() for p in pool], spare, only_concerned=False)
    return chosen


async def _personas(
    engine: AsyncEngine,
    proposal_id: uuid.UUID,
    proposal: ProposalInput,
    stack: Stack,
    sheet: FactSheet,
    emit: Emit,
    holdout: context.Holdout,
) -> None:
    async with engine.begin() as conn:
        area = await areas.resolve(conn, proposal.geometry, stack.impact_radius_m)
        landmarks = await areas.landmarks(conn, proposal.geometry)
        await personas.backfill_interests(conn)
        on_site = await personas.places_on_site(conn, proposal.geometry, proposal.replaces)
        affected = await personas.load_using(conn, on_site)
    seats = areas.persona_seats(area, PERSONAS_PER_PROPOSAL)
    # People from elsewhere who use a place here: fans of a venue, say.
    outside = [p for p in affected if p.role == "citywide" or p.neighbourhood_id not in seats]
    outside = personas.select(outside, stack.relevant_to, limit=AFFECTED_SEATS, touched=on_site)
    citywide_seats = CITYWIDE_SEATS if landmarks or stack.draws_citywide else 0
    if outside or citywide_seats:
        seats = areas.persona_seats(area, PERSONAS_PER_PROPOSAL - len(outside) - citywide_seats)
    if not seats:
        if area.missing:
            raise PersonaError(
                f"Ward hasn't loaded city data for {', '.join(area.missing)} yet, "
                "so there are no personas here."
            )
        raise PersonaError("This site is outside the City of Toronto, where Ward has data.")

    # Context cards for the neighbourhoods personas come from, most affected first.
    async with engine.connect() as conn:
        cards = await context.build_many(conn, list(seats), holdout)
        await proposals.save_context(conn, proposal_id, [c.model_dump() for c in cards.values()])
    await emit(_context_event(list(cards.values())))

    # Personas are made once per neighbourhood, on first use, then reused.
    async with engine.begin() as conn:
        pools = {nid: await personas.load(conn, nid) for nid in seats}
        for pool in pools.values():
            await personas.add_missing_voices(conn, pool)
        citywide = await personas.load_citywide(conn) if citywide_seats else []
        # Already-made pools of other neighbourhoods in the impact area: spare seats
        # go to their most concerned people. Never generated here.
        nearby = [
            p
            for n in area.neighbourhoods
            if n.id not in seats
            for p in await personas.load(conn, n.id)
        ]
    new = [nid for nid, pool in pools.items() if not pool]
    if new:
        names = [n.name for n in area.neighbourhoods if n.id in new]
        await emit(_status(f"generating personas for {', '.join(names)}"))
    make_citywide = bool(citywide_seats and not citywide)
    if make_citywide:
        draws = ", ".join(landmarks) or f"A {stack.main[1].label.lower()}"
        await emit(_status(f"{draws} draws people from across the city"))

    async def no_citywide() -> list[personas.Persona]:
        return citywide

    made, citywide = await asyncio.gather(
        asyncio.gather(*(personas.ensure(engine, nid) for nid in new)),
        personas.ensure_citywide(engine) if make_citywide else no_citywide(),
    )
    pools.update({nid: pool for nid, (pool, _) in zip(new, made, strict=True)})
    chosen = choose(
        seats,
        pools,
        outside=outside,
        nearby=nearby,
        citywide=citywide,
        citywide_seats=citywide_seats,
        relevant_to=stack.relevant_to,
        on_site=on_site,
        landmark=bool(landmarks),
    )

    async with engine.connect() as conn:
        impacts = await impact.compute(
            conn, chosen, proposal.geometry, proposal.replaces, stack.impact_radius_m
        )
        references = await retrieval.for_personas(conn, chosen, sheet, holdout)
        await proposals.clear_reactions(conn, proposal_id)
        await emit(AnalysisEvent(event="personas", data={"total": len(chosen)}))
        done: list[reactions.Reaction] = []
        async for p, r in reactions.react_all(chosen, impacts, sheet, references, cards):
            if r is None:
                continue
            card = reactions.card(p, impacts[p.id], r)
            await proposals.save_reaction(
                conn,
                proposal_id,
                r.persona_id,
                r.model,
                r.reaction.stance,
                r.reaction.reasons,
                r.reaction.quote,
                {
                    "output": r.reaction.model_dump(),
                    "impact": impacts[p.id].model_dump(mode="json"),
                    "card": card,
                    "references": r.references,
                },
                r.latency_ms,
            )
            done.append(r.reaction)
            await emit(AnalysisEvent(event="persona", data=card))
    if len(done) < MIN_REACTION_SHARE * len(chosen):
        raise PersonaError(f"Only {len(done)} of {len(chosen)} personas gave a valid reaction.")
    await emit(AnalysisEvent(event="sentiment", data=reactions.sentiment(done).model_dump()))


async def _merge(*jobs: Callable[[Emit], Awaitable[None]]) -> AsyncIterator[AnalysisEvent]:
    """Run jobs concurrently and yield their events as they come. Re-raises a job's error."""
    queue: asyncio.Queue[AnalysisEvent | None] = asyncio.Queue()

    async def run(job: Callable[[Emit], Awaitable[None]]) -> None:
        try:
            await job(queue.put)
        finally:
            await queue.put(None)

    tasks = [asyncio.create_task(run(j)) for j in jobs]
    try:
        remaining = len(tasks)
        while remaining:
            item = await queue.get()
            if item is None:
                remaining -= 1
                # Fail fast: a finished job with an error stops the others.
                for t in tasks:
                    if t.done() and t.exception():
                        raise t.exception()  # type: ignore[misc]
                continue
            yield item
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _replay(
    sheet: FactSheet,
    result: ProsConsResult,
    cards: list[dict[str, Any]],
    neighbourhoods: list[dict[str, Any]] | None,
) -> AsyncIterator[AnalysisEvent]:
    yield AnalysisEvent(event="status", data={"status": "done", "cached": True})
    yield _sheet_event(sheet)
    if neighbourhoods:
        yield AnalysisEvent(event="context", data={"cards": neighbourhoods})
    yield _pros_cons_event(result)
    yield AnalysisEvent(event="personas", data={"total": len(cards)})
    for card in cards:
        yield AnalysisEvent(event="persona", data=card)
    done = [
        reactions.Reaction(
            stance=c["stance"], reasons=c["reasons"], quote=c["quote"], themes=c["themes"]
        )
        for c in cards
    ]
    yield AnalysisEvent(event="sentiment", data=reactions.sentiment(done).model_dump())
    yield AnalysisEvent(event="done", data={})


def _context_event(cards: list[context.ContextCard]) -> AnalysisEvent:
    return AnalysisEvent(event="context", data={"cards": [c.model_dump() for c in cards]})


def _status(status: str) -> AnalysisEvent:
    return AnalysisEvent(event="status", data={"status": status})


def _sheet_event(sheet: FactSheet) -> AnalysisEvent:
    return AnalysisEvent(event="fact_sheet", data=sheet.model_dump())


def _pros_cons_event(result: ProsConsResult) -> AnalysisEvent:
    return AnalysisEvent(event="pros_cons", data=result.model_dump())


def _message(e: Exception) -> str:
    """Short, safe text for the panel; details stay in the server log."""
    name = type(e).__name__
    if isinstance(e, PersonaError):
        return str(e)
    if "LLMError" in name:
        return "A model's reply didn't pass validation, even after a retry."
    if type(e).__module__.startswith("litellm"):
        return llm.friendly_error(e)
    return "Analysis failed. See the API log for details."
