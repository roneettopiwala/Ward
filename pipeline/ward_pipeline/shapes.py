"""Hand-made 3D shapes for landmarks a single footprint and height can't show.

City data gives every building one footprint and one height, so the CN Tower
comes out as a 443 m block with no pod and no antenna. Here it is stacked
from pieces instead: its own footprint at the bottom, then rings around its
centre, each with a base and a top. Only the map tiles use this; the
buildings table keeps the city's footprint for every spatial query.

Pieces are approximate, from public figures: 553 m to the top of the antenna,
the main pod at about 335 to 368 m, the SkyPod at about 447 m.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Piece:
    base_m: float
    top_m: float
    radius_m: float | None
    """None: the building's own footprint."""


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
}


def buildings_sql() -> str:
    """The buildings to tile, with base_m: shaped landmarks replaced by their pieces."""
    names = ", ".join(f"'{n}'" for n in SHAPES)
    pieces = ", ".join(
        f"('{name}', {p.base_m}, {p.top_m}, {'NULL' if p.radius_m is None else p.radius_m})"
        for name, ps in SHAPES.items()
        for p in ps
    )
    return f"""(
        SELECT fid, height_m, NULL::real AS base_m, use, name, geom FROM buildings
        WHERE name IS NULL OR name NOT IN ({names})
        UNION ALL
        SELECT b.fid, p.top_m, NULLIF(p.base_m, 0), b.use, b.name,
               CASE WHEN p.radius_m IS NULL THEN b.geom
                    ELSE ST_Multi(ST_Buffer(
                        ST_Centroid(b.geom)::geography, p.radius_m, 8)::geometry)
               END
        FROM buildings b
        JOIN (VALUES {pieces}) AS p (name, base_m, top_m, radius_m) ON p.name = b.name
    ) AS buildings"""
