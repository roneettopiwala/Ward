"""Who would react to each kind of building on the same sites? No LLM, no cost.

    cd api && .venv/bin/python -m scripts.persona_mix [--fid parcel:123 ...]

Runs only persona selection (services.analysis.choose) for a set of classes on
a few lots, using personas that already exist (none are generated), and
compares it with the selection before Phase 8 step 5 (stored tags only, plain
counting, no cap on one neighbourhood's seats, citywide seats for landmarks
only). For each class it prints how many reacting personas are in the class's
first (most concerned) group, how many come from beyond the site's neighbourhoods, and how
much the group overlaps with the people reacting to a warehouse on the same lot.
"""

import argparse
import asyncio
import json
from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from db import create_engine
from services import analysis, areas, personas
from services.catalog import Part, Stack, catalog
from services.personas import Persona

KINDS = [
    ("industrial", "warehouse"),
    ("school", "elementary_school"),
    ("community", "library"),
    ("community", "daycare"),
    ("health", "hospital"),
    ("recreation", "arena"),
    ("recreation", "theatre"),
    ("office", "office_tower"),
    ("residential", "condo_tower"),
]
# A residential street in Scarborough and a downtown lot (used in earlier checks).
DEFAULT_LOTS = ["960 Brimley Rd", "5 Mill St"]


def _legacy_groups(p: Persona) -> set[str]:
    out = set(p.tags)
    if p.commute_mode in personas.COMMUTE_GROUPS:
        out.add(personas.COMMUTE_GROUPS[p.commute_mode])
    return out


def _legacy(
    seats: dict[int, int],
    pools: dict[int, list[Persona]],
    citywide: list[Persona],
    landmark: bool,
    relevant_to: list[str],
) -> list[Persona]:
    wanted = set(relevant_to)

    def rank(ps: list[Persona], n: int) -> list[Persona]:
        return sorted(ps, key=lambda p: -len(wanted & _legacy_groups(p)))[:n]

    chosen = [p for nid, n in seats.items() for p in rank(pools[nid], n)]
    return chosen + (rank(citywide, analysis.CITYWIDE_SEATS) if landmark else [])


async def _lot(conn: AsyncConnection, address: str) -> tuple[str, dict]:
    row = (
        await conn.execute(
            text(
                "SELECT pa.fid, ST_AsGeoJSON(pa.geom) AS g FROM parcels pa "
                "WHERE pa.address ILIKE :a OR pa.fid = :a ORDER BY pa.area_m2 DESC LIMIT 1"
            ),
            {"a": address},
        )
    ).one()
    return row.fid, json.loads(row.g)


async def run(lots: list[str]) -> None:
    engine = create_engine()
    async with engine.connect() as conn:
        citywide_pool = await personas.load_citywide(conn)
        for lot in lots:
            fid, geometry = await _lot(conn, lot)
            print(f"\n## {lot} ({fid})")
            print(f"{'':<28}{'first group':>14}{'from beyond':>13}{'same as warehouse':>19}")
            sets: dict[str, tuple[set, set]] = {}
            for cls, sub in KINDS:
                stack = Stack.of([Part(type=cls, subtype=sub)])
                rt = stack.relevant_to
                area = await areas.resolve(conn, geometry, stack.impact_radius_m)
                landmark = bool(await areas.landmarks(conn, geometry))
                on_site = await personas.places_on_site(conn, geometry, [fid])
                citywide_seats = analysis.CITYWIDE_SEATS if landmark or stack.draws_citywide else 0
                total = analysis.PERSONAS_PER_PROPOSAL
                seats = areas.persona_seats(area, total - citywide_seats)
                pools = {nid: await personas.load(conn, nid) for nid in seats}
                if not all(pools.values()):
                    print(f"{cls}/{sub}: skipped, a neighbourhood here has no personas yet")
                    continue
                nearby = [
                    p
                    for n in area.neighbourhoods
                    if n.id not in seats
                    for p in await personas.load(conn, n.id)
                ]
                new = analysis.choose(
                    seats,
                    pools,
                    outside=[],
                    nearby=nearby,
                    citywide=citywide_pool,
                    citywide_seats=citywide_seats,
                    relevant_to=rt,
                    on_site=on_site,
                    landmark=landmark,
                )
                old = _legacy(
                    areas.persona_seats(area, total - (analysis.CITYWIDE_SEATS if landmark else 0)),
                    pools,
                    citywide_pool,
                    landmark,
                    rt,
                )
                core = {rt[0]}

                def share(
                    chosen: list[Persona],
                    groups: Callable[[Persona], set[str]],
                    core: set[str] = core,
                ) -> str:
                    n = sum(1 for p in chosen if core & groups(p))
                    return f"{n}/{len(chosen)}"

                def beyond(chosen: list[Persona], seats: dict[int, int] = seats) -> int:
                    return sum(1 for p in chosen if p.neighbourhood_id not in seats)

                sets[sub] = ({p.id for p in old}, {p.id for p in new})
                same_old = same_new = ""
                if sub != "warehouse" and "warehouse" in sets:
                    wo, wn = sets["warehouse"]
                    same_old = f"{len(wo & sets[sub][0])}"
                    same_new = f"{len(wn & sets[sub][1])}"
                label = f"{cls}/{sub}"
                print(f"{label:<28}{'before':>8} {share(old, _legacy_groups):>5}"
                      f"{beyond(old):>8}{same_old:>14}")  # fmt: skip
                after = share(new, personas.groups)
                print(f"{'  (' + ', '.join(sorted(core)) + ')':<28}{'after':>8} "
                      f"{after:>5}{beyond(new):>8}{same_new:>14}")  # fmt: skip
    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fid", nargs="*", help="lots by parcel fid or address")
    args = parser.parse_args()
    assert set(catalog()), "catalog failed to load"
    asyncio.run(run(args.fid or DEFAULT_LOTS))
