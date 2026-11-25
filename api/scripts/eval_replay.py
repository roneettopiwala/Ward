"""Phase 9: replay past applications through the analysis, with their comments held out.

    cd api && .venv/bin/python -m scripts.eval_replay [--runs 3] [--only "Weston" ...]
        [--batch name] [--dry-run]

Each case in api/data/eval_cases.yaml becomes a proposal on its parcels, parsed
once from its prompt, then analysed --runs times (a new proposal each time, so
every run gets fresh reactions). The application's own comments, other
applications on the site and their comments are hidden from retrieval and from
the context cards. Each run is stored in eval_runs with its config; the
reactions are the proposal's persona_reactions. --dry-run builds the sites,
hold-outs and parsed parts without running the analysis.

Every run is checked for leaks: no reference a persona was shown and no context
card may come from the held-out set. Uses the LLM: about 15 reactions per run,
plus pros and cons once per case (cached after) and persona pools for
neighbourhoods that don't have them yet.
"""

import argparse
import asyncio
import json
import sys
import uuid
from collections import Counter
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from db import create_engine, create_redis
from services import evaluation, proposals
from services.analysis import analyze
from services.context import Holdout
from services.evaluation import Case, Site
from services.parse import ParseRequest, ParseResult, Selection, parse
from services.proposals import ProposalCreate


async def _prepare(engine: AsyncEngine, case: Case) -> tuple[Site, Holdout, str, ParseResult]:
    async with engine.connect() as conn:
        site = await evaluation.site(conn, case)
        held = await evaluation.holdout(conn, case, site)
        prompt = await evaluation.prompt(conn, case)
    if case.parts:
        parts = proposals.validate_parts(case.parts, site.geometry["type"])
        given = {"parts": parts, "replaces_existing": True, "assumptions": [], "model": "given"}
        return site, held, prompt, ParseResult.model_validate({**given, "clarification": None})
    parsed = await parse(
        ParseRequest(
            prompt=prompt,
            geometry_type=site.geometry["type"],
            selection=Selection(name=case.name, lot_area_m2=round(site.area_m2)),
        )
    )
    if not parsed.parts:
        raise ValueError(f"{case.name}: the parser asked {parsed.clarification!r}")
    return site, held, prompt, parsed


async def _create(engine: AsyncEngine, site: Site, prompt: str, parsed: dict) -> uuid.UUID:
    async with engine.connect() as conn:
        pid = await proposals.create(
            conn,
            ProposalCreate(
                type=parsed["parts"][0]["type"],
                params=parsed["parts"][0]["params"],
                components=parsed["parts"],
                geometry=site.geometry,
                replaces=site.replaces if parsed["replaces_existing"] else [],
                prompt=prompt,
            ),
        )
        await conn.execute(
            text("UPDATE proposals SET session_id = 'eval' WHERE id = :id"), {"id": pid}
        )
        await conn.commit()
    return pid


async def _leaks(engine: AsyncEngine, pid: uuid.UUID, held: Holdout, case: Case) -> list[str]:
    """Held-out material that reached the personas anyway."""
    async with engine.connect() as conn:
        shown = set(
            await conn.scalars(
                text(
                    "SELECT jsonb_array_elements_text(raw->'references') FROM persona_reactions "
                    "WHERE proposal_id = :id"
                ),
                {"id": pid},
            )
        )
        cards = await conn.scalar(text("SELECT context FROM proposals WHERE id = :id"), {"id": pid})
        address = await conn.scalar(
            text("SELECT address FROM applications WHERE application_number = :n"),
            {"n": case.application},
        )
    out = [f"comment {c} was shown to a persona" for c in sorted(shown & set(held.comments))]
    if address and address.lower() in json.dumps(cards or []).lower():
        out.append(f"a context card mentions {address}")
    return out


async def _summary(engine: AsyncEngine, pid: uuid.UUID) -> str:
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT stance, raw->'output'->'themes' AS themes FROM persona_reactions "
                    "WHERE proposal_id = :id"
                ),
                {"id": pid},
            )
        ).all()
    if not rows:
        return "no reactions"
    themes = Counter(t for r in rows for t in (r.themes or []))
    mean = sum(r.stance for r in rows) / len(rows)
    top = ", ".join(t for t, _ in themes.most_common(3))
    return f"{len(rows)} reactions, mean stance {mean:+.2f}, top themes: {top}"


async def _run(
    engine: AsyncEngine, redis: Redis, case: Case, runs: int, batch: str, dry: bool
) -> int:
    site, held, prompt, result = await _prepare(engine, case)
    parsed = result.model_dump()
    parts = ", ".join(f"{p['type']}/{p['subtype']}" for p in parsed["parts"])
    print(f"\n## {case.name} ({case.application}), {case.area}, {case.kind}")
    print(f"  site: {len(site.parcels)} parcel(s), {site.area_m2:,.0f} m², "
          f"replaces {len(site.replaces)} feature(s)")  # fmt: skip
    print(f"  holdout: {len(held.applications)} application(s), {len(held.comments)} comment(s)")
    print(f"  parsed: {parts}")
    for a in parsed["assumptions"]:
        print(f"    assumes: {a}")
    if dry:
        return 0
    failed = 0
    for i in range(1, runs + 1):
        pid = await _create(engine, site, prompt, parsed)
        error = None
        async for event in analyze(engine, redis, pid, held):
            if event.event == "error":
                error = event.data.get("message")
        if error:
            print(f"  run {i}: FAILED: {error}")
            failed += 1
            continue
        leaks = await _leaks(engine, pid, held, case)
        config = evaluation.config(
            batch=batch,
            run=i,
            case=case.model_dump(),
            prompt=prompt,
            parsed=parsed,
            site={"parcels": site.parcels, "area_m2": round(site.area_m2)},
            holdout={"applications": held.applications, "comments": len(held.comments)},
            leaks=leaks,
        )
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO eval_runs (application_number, proposal_id, config) "
                    "VALUES (:n, :p, CAST(:c AS jsonb))"
                ),
                {"n": case.application, "p": pid, "c": json.dumps(config)},
            )
        print(f"  run {i}: {await _summary(engine, pid)}")
        for leak in leaks:
            print(f"    LEAK: {leak}")
            failed += 1
    return failed


async def main(runs: int, only: list[str] | None, batch: str, dry: bool) -> int:
    chosen = [
        c
        for c in evaluation.cases()
        if not only or any(o.lower() in f"{c.name} {c.application}".lower() for o in only)
    ]
    if not chosen:
        print("no case matches --only")
        return 1
    engine, redis = create_engine(), create_redis()
    failed = 0
    try:
        for case in chosen:
            failed += await _run(engine, redis, case, runs, batch, dry)
    finally:
        await redis.aclose()
        await engine.dispose()
    if not dry:
        print(f"\nbatch {batch!r}: {len(chosen) * runs - failed} of {len(chosen) * runs} runs ok")
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--only", nargs="*", help="cases by name or application number")
    parser.add_argument("--batch", default=datetime.now(UTC).strftime("%Y-%m-%d-%H%M"))
    parser.add_argument("--dry-run", action="store_true")
    a = parser.parse_args()
    sys.exit(asyncio.run(main(a.runs, a.only, a.batch, a.dry_run)))
