"""Phase 8 done-when check: twenty varied prompts, each analysed as what it is.

    cd api && .venv/bin/python -m scripts.phase8_check [--full] [--only library,arena]

Phase 8 is done when "twenty varied prompts are each analysed as that kind of
building, with facts that fit it and personas who care about it, and none of
them silently becomes a condo, mall or park". For each prompt this picks a
real site of the right shape (a lot in a zone that fits, a stretch of Queen St
W, a point on a street) in a neighbourhood whose personas exist, then:

- parses it (one Haiku call) and checks the class and subtype;
- builds the fact sheet (no LLM) and lists the facts only this kind of
  building gets (estimates, seats, routes along a street, places like it);
- runs persona selection (no LLM) and counts who is in the class's first group.

--full also runs the whole analysis (pros and cons and about 15 persona
reactions per prompt, roughly 300 Sonnet calls) and prints three quotes each.
Results are saved as JSON in api/.cache/phase8_check/.
"""

import argparse
import asyncio
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from db import create_engine, create_redis
from services import analysis, areas, personas
from services.analysis import analyze
from services.catalog import Part, Stack, catalog
from services.facts import ProposalInput, build_fact_sheet
from services.parse import ParseRequest, parse

OUT_DIR = Path(__file__).resolve().parent.parent / ".cache" / "phase8_check"

# (prompt, expected class/subtype per part, shape)
PROMPTS: list[tuple[str, list[str], str]] = [
    ("a public library", ["community/library"], "Polygon"),
    ("an elementary school", ["school/elementary_school"], "Polygon"),
    ("a 30-storey office tower", ["office/office_tower"], "Polygon"),
    ("a warehouse", ["industrial/warehouse"], "Polygon"),
    ("a hockey arena", ["recreation/arena"], "Polygon"),
    ("townhouses", ["residential/townhouses"], "Polygon"),
    ("a fire station", ["civic/fire_station"], "Polygon"),
    ("a plaza", ["open_space/plaza"], "Polygon"),
    ("a parking garage", ["parking/parking_garage"], "Polygon"),
    ("a bus lane on Queen", ["street/bus_lane"], "LineString"),
    ("a hospital", ["health/hospital"], "Polygon"),
    ("a hotel", ["hotel/hotel"], "Polygon"),
    ("a long-term care home", ["health/long_term_care"], "Polygon"),
    ("a mosque", ["community/place_of_worship"], "Polygon"),
    ("a brewery with a taproom", ["industrial/brewery"], "Polygon"),
    ("a cinema", ["recreation/cinema"], "Polygon"),
    ("a homeless shelter", ["community/shelter"], "Polygon"),
    ("a condo with a daycare on the ground floor",
     ["community/daycare", "residential/condo_tower"], "Polygon"),
    ("a GO station", ["transit/go_station"], "Point"),
    ("a dog park", ["open_space/dog_park"], "Polygon"),
]  # fmt: skip
# What a prompt must not quietly turn into, unless it asked for it.
DEFAULTS = {"residential/condo_tower", "retail/mall", "open_space/park"}
# Facts only some kinds of building get: what makes a fact sheet fit its kind.
KIND_FACTS = (
    "estimate.", "venue.", "same_kind.", "along.", "route.", "bike.", "cycling.", "station.",
    "garden.", "green.", "proposal.homes", "population.children", "population.seniors",
)  # fmt: skip

HAS_PERSONAS = (
    "SELECT DISTINCT neighbourhood_id FROM personas WHERE retired_at IS NULL AND role <> 'citywide'"
)


async def _polygon_site(conn: AsyncConnection, expect: str, i: int) -> tuple[list[str], dict]:
    cls, _, sub = expect.partition("/")
    t = catalog()[cls].resolve(sub)
    zones = t.zone_classes or ["commercial residential"]
    lo = max(t.draw.min_area_m2 or 0, 1500)
    hi = min(t.draw.max_area_m2 or 1e9, max(lo * 3, 8000))
    row = (
        await conn.execute(
            text(
                f"""
                SELECT pa.fid, ST_AsGeoJSON(pa.geom) AS g FROM parcels pa
                JOIN zoning z ON ST_Intersects(z.geom, ST_PointOnSurface(pa.geom))
                JOIN neighbourhoods n ON ST_Contains(n.geom, ST_PointOnSurface(pa.geom))
                WHERE z.zone_class = ANY(:zones) AND pa.area_m2 BETWEEN :lo AND :hi
                  AND n.id IN ({HAS_PERSONAS})
                ORDER BY pa.fid OFFSET :i LIMIT 1
                """
            ),
            {"zones": zones, "lo": lo, "hi": hi, "i": i * 7},
        )
    ).one()
    return [row.fid], json.loads(row.g)


async def _line_site(conn: AsyncConnection) -> tuple[list[str], dict]:
    g = await conn.scalar(
        text(
            """
            SELECT ST_AsGeoJSON(ST_LineMerge(ST_Union(geom)), 6) FROM streets
            WHERE name = 'Queen St W' AND ST_X(ST_Centroid(geom)) BETWEEN -79.3960 AND -79.3880
            """
        )
    )
    geom = json.loads(g)
    if geom["type"] == "MultiLineString":
        geom = {"type": "LineString", "coordinates": max(geom["coordinates"], key=len)}
    return [], geom


async def _point_site(conn: AsyncConnection) -> tuple[list[str], dict]:
    g = await conn.scalar(
        text(
            f"""
            SELECT ST_AsGeoJSON(ST_LineInterpolatePoint(s.geom, 0.5), 6) FROM streets s
            JOIN neighbourhoods n ON ST_Contains(n.geom, ST_Centroid(s.geom))
            WHERE s.road_class = 'major_arterial' AND n.id IN ({HAS_PERSONAS})
            ORDER BY s.fid LIMIT 1
            """
        )
    )
    return [], json.loads(g)


async def _who(
    conn: AsyncConnection, stack: Stack, geometry: dict, replaces: list[str]
) -> tuple[list[personas.Persona], list[str]]:
    """Persona selection exactly as an analysis runs it, from personas that exist."""
    rt = stack.relevant_to
    area = await areas.resolve(conn, geometry, stack.impact_radius_m)
    landmarks = await areas.landmarks(conn, geometry)
    on_site = await personas.places_on_site(conn, geometry, replaces)
    affected = await personas.load_using(conn, on_site)
    seats = areas.persona_seats(area, analysis.PERSONAS_PER_PROPOSAL)
    outside = [p for p in affected if p.role == "citywide" or p.neighbourhood_id not in seats]
    outside = personas.select(outside, rt, limit=analysis.AFFECTED_SEATS, touched=on_site)
    citywide_seats = analysis.CITYWIDE_SEATS if landmarks or stack.draws_citywide else 0
    total = analysis.PERSONAS_PER_PROPOSAL - len(outside) - citywide_seats
    seats = areas.persona_seats(area, total)
    pools = {nid: await personas.load(conn, nid) for nid in seats}
    missing = [n.name for n in area.neighbourhoods if n.id in seats and not pools[n.id]]
    nearby = [
        p for n in area.neighbourhoods if n.id not in seats for p in await personas.load(conn, n.id)
    ]
    # A neighbourhood without personas would generate them in a real analysis; skip it.
    seats = {nid: n for nid, n in seats.items() if pools[nid]}
    chosen = analysis.choose(
        seats,
        pools,
        outside=outside,
        nearby=nearby,
        citywide=await personas.load_citywide(conn) if citywide_seats else [],
        citywide_seats=citywide_seats,
        relevant_to=rt,
        on_site=on_site,
        landmark=bool(landmarks),
    )
    return chosen, missing


def _matches(part: Part, expected: str) -> bool:
    cls, _, sub = expected.partition("/")
    return part.type == cls and part.subtype == sub


async def _full(engine: Any, redis: Any, prompt: str, parts: list[Part], geometry: dict,
                replaces: list[str]) -> dict:  # fmt: skip
    pid = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO proposals (id, session_id, prompt, type, params, components, "
                "replaces, geom, status) VALUES (:id, 'phase8-check', :prompt, :type, "
                "CAST(:p AS jsonb), CAST(:c AS jsonb), :replaces, "
                "ST_SetSRID(ST_GeomFromGeoJSON(:g), 4326), 'draft')"
            ),
            {
                "id": pid,
                "prompt": prompt,
                "type": Stack.of(parts).main[0].type,
                "p": json.dumps(Stack.of(parts).main[0].params),
                "c": json.dumps([p.model_dump() for p in parts]),
                "replaces": replaces,
                "g": json.dumps(geometry),
            },
        )
    async for event in analyze(engine, redis, pid):
        if event.event == "error":
            return {"error": event.data}
    async with engine.connect() as conn:
        pc = (
            await conn.execute(
                text("SELECT pros, cons FROM pros_cons WHERE proposal_id = :id"), {"id": pid}
            )
        ).one()
        quotes = (
            await conn.execute(
                text(
                    "SELECT p.name, r.stance, r.quote FROM persona_reactions r "
                    "JOIN personas p ON p.id = r.persona_id WHERE r.proposal_id = :id "
                    "ORDER BY r.stance"
                ),
                {"id": pid},
            )
        ).all()
    return {
        "proposal_id": str(pid),
        "pros": [x["text"] for x in pc.pros],
        "cons": [x["text"] for x in pc.cons],
        "quotes": [f"{q.name} ({q.stance:+.1f}): {q.quote}" for q in quotes],
    }


async def main(full: bool, only: list[str] | None) -> int:
    engine, redis = create_engine(), create_redis()
    results = []
    cases = [c for c in PROMPTS if not only or any(o in c[0] for o in only)]
    try:
        for i, (prompt, expected, shape) in enumerate(cases):
            async with engine.connect() as conn:
                if shape == "LineString":
                    replaces, geometry = await _line_site(conn)
                elif shape == "Point":
                    replaces, geometry = await _point_site(conn)
                else:
                    replaces, geometry = await _polygon_site(conn, expected[-1], i)
            parsed = await parse(ParseRequest(prompt=prompt, geometry_type=geometry["type"]))
            parts = parsed.parts
            got = [f"{p.type}/{p.subtype}" for p in parts]
            right = len(parts) == len(expected) and all(
                any(_matches(p, e) for p in parts) for e in expected
            )
            silent = [g for g in got if g in DEFAULTS and g not in expected]
            result: dict[str, Any] = {
                "prompt": prompt,
                "expected": expected,
                "got": got or [f"clarification: {parsed.clarification}"],
                "right_kind": right,
                "became_default": silent,
            }
            if parts:
                proposal = ProposalInput(
                    type=parts[0].type,
                    params=parts[0].params,
                    geometry=geometry,
                    replaces=replaces,
                    components=parts,
                )
                async with engine.connect() as conn:
                    sheet = await build_fact_sheet(conn, proposal)
                    stack = Stack.of(parts)
                    chosen, missing = await _who(conn, stack, geometry, replaces)
                first = stack.relevant_to[0]
                result |= {
                    "site": sheet.site_name,
                    "kind_facts": [
                        f"{f.label} = {f.display}"
                        for f in sheet.facts
                        if f.id.startswith(KIND_FACTS)
                    ],  # fmt: skip
                    "first_group": first,
                    "in_first_group": sum(first in personas.groups(p) for p in chosen),
                    "reacting": len(chosen),
                    "from_beyond": sum(p.role == "citywide" for p in chosen),
                    "missing_pools": missing,
                }
                if full:
                    result["full"] = await _full(engine, redis, prompt, parts, geometry, replaces)
            results.append(result)
            _print(result)
    finally:
        await redis.aclose()
        await engine.dispose()

    ok = [r for r in results if r["right_kind"] and not r["became_default"]]
    defaults = sum(bool(r["became_default"]) for r in results)
    print(f"\n{len(ok)} of {len(results)} analysed as the right kind of building; "
          f"{defaults} became a condo, mall or park")  # fmt: skip
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{datetime.now():%Y%m%d-%H%M%S}{'-full' if full else ''}.json"
    path.write_text(json.dumps(results, indent=1, default=str))
    print(f"saved {path}")
    return 0 if len(ok) == len(results) else 1


def _print(r: dict) -> None:
    mark = "pass" if r["right_kind"] and not r["became_default"] else "FAIL"
    print(f"\n{mark}  {r['prompt']}  ->  {' + '.join(r['got'])}")
    if not r["right_kind"]:
        print(f"      expected {' + '.join(r['expected'])}")
    if "site" not in r:
        return
    print(f"      site: {r['site']}")
    for fact in r["kind_facts"][:6]:
        print(f"      fact: {fact}")
    beyond = f", {r['from_beyond']} from across the city" if r["from_beyond"] else ""
    print(f"      reacting: {r['reacting']}, {r['in_first_group']} of them {r['first_group']}"
          f"{beyond}")  # fmt: skip
    if r["missing_pools"]:
        print(f"      (no personas yet for {', '.join(r['missing_pools'])})")
    if "full" in r:
        f = r["full"]
        if "error" in f:
            print(f"      analysis error: {f['error']}")
        else:
            print(f"      pro: {f['pros'][0] if f['pros'] else '-'}")
            print(f"      con: {f['cons'][0] if f['cons'] else '-'}")
            for q in (f["quotes"][0], f["quotes"][len(f["quotes"]) // 2], f["quotes"][-1]):
                print(f"      quote: {q}")


if __name__ == "__main__":
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="also run reactions (Sonnet, ~$3-5)")
    parser.add_argument("--only", help="comma-separated words; run prompts containing one")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.full, args.only.split(",") if args.only else None)))
