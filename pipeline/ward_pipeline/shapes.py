"""Hand-made 3D shapes for landmarks a single footprint and height can't show,
and open-air stadiums the city's 3D massing leaves out.

City data gives every building one footprint and one height, so the CN Tower
comes out as a 443 m block with no pod and no antenna. Here it is stacked
from pieces instead: its own footprint at the bottom, then rings around its
centre, each with a base and a top. Only the map tiles use this; the
buildings table keeps the city's footprint for every spatial query.

Pieces are approximate, from public figures: 553 m to the top of the antenna,
the main pod at about 335 to 368 m, the SkyPod at about 447 m.

The massing has no building for some open-air stadiums (BMO Field shows as an
empty lot). STADIUMS adds them to the buildings table from their OpenStreetMap
outline (the landmarks table), so they can be selected and built on, and
their shape draws stands around the pitch.
"""

from dataclasses import dataclass

from sqlalchemy import Engine, text


@dataclass(frozen=True)
class Piece:
    base_m: float
    top_m: float
    radius_m: float | None = None
    """A ring of this radius around the centre; None: the building's own footprint."""
    inset_m: float | None = None
    """The footprint less everything this far inside its edge: stands around a pitch."""


SHAPES: dict[str, list[Piece]] = {
    "CN Tower": [
        Piece(0, 40, None),  # the three legs
        Piece(40, 150, 16),
        Piece(150, 335, 12),
        Piece(335, 368, 23),  # main pod
        Piece(368, 440, 9),
        Piece(440, 452, 12),  # SkyPod
        Piece(452, 500, 4),  # antenna
        Piece(500, 553, 2.5),
    ],
    # Lower stands reach the pitch; upper stands sit back toward the outside.
    "BMO Field": [
        Piece(0, 14, inset_m=35),
        Piece(14, 27, inset_m=20),
    ],
}

STADIUMS: dict[str, float] = {"BMO Field": 27}
"""Open-air stadiums missing from the massing: name (as in landmarks) -> stand height."""
COVERED = 0.3
"""A stadium counts as already in the massing when buildings cover this share of it."""


def add_stadiums(eng: Engine) -> int:
    """Add STADIUMS missing from the buildings table, from their landmark outlines."""
    rows = [{"name": n, "h": h} for n, h in STADIUMS.items()]
    with eng.begin() as conn:
        added = 0
        for row in rows:
            added += conn.execute(
                text(
                    """
                    INSERT INTO buildings (fid, height_m, use, name, geom)
                    SELECT 'building:' || replace(l.fid, ':', '-'), :h, 'recreation', l.name,
                           ST_Multi(l.geom)
                    FROM landmarks l
                    WHERE l.name = :name AND ST_GeometryType(l.geom) LIKE '%Polygon'
                      AND COALESCE((
                          SELECT sum(ST_Area(ST_Intersection(b.geom, l.geom))) FROM buildings b
                          WHERE ST_Intersects(b.geom, l.geom) AND b.name IS DISTINCT FROM l.name
                      ), 0) < :covered * ST_Area(l.geom)
                    ON CONFLICT (fid) DO UPDATE
                    SET height_m = EXCLUDED.height_m, geom = EXCLUDED.geom
                    """
                ),
                {**row, "covered": COVERED},
            ).rowcount
    return added


def buildings_sql() -> str:
    """The buildings to tile, with base_m: shaped landmarks replaced by their pieces."""
    names = ", ".join(f"'{n}'" for n in SHAPES)

    def num(x: float | None) -> str:
        return "NULL" if x is None else str(x)

    pieces = ", ".join(
        f"('{name}', {p.base_m}, {p.top_m}, {num(p.radius_m)}, {num(p.inset_m)})"
        for name, ps in SHAPES.items()
        for p in ps
    )
    return f"""(
        SELECT fid, height_m, NULL::real AS base_m, use, name, geom FROM buildings
        WHERE name IS NULL OR name NOT IN ({names})
        UNION ALL
        SELECT b.fid, p.top_m, NULLIF(p.base_m, 0), b.use, b.name,
               CASE WHEN p.radius_m IS NOT NULL THEN ST_Multi(ST_Buffer(
                        ST_Centroid(b.geom)::geography, p.radius_m, 8)::geometry)
                    WHEN p.inset_m IS NOT NULL THEN ST_Multi(ST_Difference(
                        b.geom, ST_Buffer(b.geom::geography, -p.inset_m)::geometry))
                    ELSE b.geom
               END
        FROM buildings b
        JOIN (VALUES {pieces}) AS p (name, base_m, top_m, radius_m, inset_m)
          ON p.name = b.name
    ) AS buildings"""
