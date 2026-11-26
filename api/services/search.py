"""The map's search bar: addresses and named places, matched loosely.

Everything searched is already in the database (parcels' addresses,
neighbourhoods, parks, landmarks, points of interest, streets and transit
stops), so nothing typed leaves Ward. Matching uses trigrams (migration 012):
exact, then starts-with, then contains, then near misses ("royl york").
"""

import json
import math
import re
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

LIMIT = 8
MIN_CHARS = 2
FUZZY = 0.35
"""Trigram similarity a near miss needs."""

Kind = Literal["address", "neighbourhood", "park", "landmark", "place", "street", "transit"]

# How addresses and street names are written in city data ("Royal York Rd").
ABBREVIATIONS = {
    "road": "rd", "street": "st", "avenue": "ave", "drive": "dr", "boulevard": "blvd",
    "crescent": "cres", "court": "crt", "place": "pl", "lane": "ln", "circle": "cir",
    "terrace": "terr", "parkway": "pkwy", "square": "sq", "trail": "trl",
    "gardens": "gdns", "heights": "hts", "east": "e", "west": "w", "north": "n",
    "south": "s",
}  # fmt: skip


class Result(BaseModel):
    label: str
    kind: Kind
    detail: str | None
    """What it is, when the kind alone doesn't say ("cafe", "subway")."""
    fid: str | None
    """A feature the map can select (address, park, street, transit stop)."""
    center: tuple[float, float]
    bbox: tuple[float, float, float, float] | None
    """West, south, east, north, for places with an extent worth fitting."""


def normalize(q: str) -> str:
    """Lower case, single spaces, and street words as city data abbreviates them."""
    words = re.sub(r"[^\w\s'-]", " ", q.lower()).split()
    return " ".join(ABBREVIATIONS.get(w, w) for w in words)


# Each source gives label, kind, detail, fid and geometry for rows matching :q
# (raw) or :a (abbreviated, for addresses and streets).
SOURCES = {
    "address": """
        SELECT address AS label, NULL AS detail, fid, geom FROM parcels
        WHERE (lower(address) LIKE :a || '%' OR lower(address) % :a)
          AND (:number = '' OR address LIKE :number || '%')""",
    "neighbourhood": """
        SELECT name, NULL, NULL, geom FROM neighbourhoods
        WHERE lower(name) LIKE '%' || :q || '%' OR lower(name) % :q""",
    "park": """
        SELECT name, NULL, fid, geom FROM parks
        WHERE name IS NOT NULL AND (lower(name) LIKE '%' || :q || '%' OR lower(name) % :q)""",
    "landmark": """
        SELECT name, replace(kind, '_', ' '),
               -- The building it is, when there is one, so the map can select it.
               (SELECT b.fid FROM buildings b
                WHERE b.name = landmarks.name AND ST_Intersects(b.geom, landmarks.geom) LIMIT 1),
               geom
        FROM landmarks
        WHERE name IS NOT NULL AND kind IS DISTINCT FROM 'bicycle_rental' AND
          (lower(name) LIKE '%' || :q || '%' OR lower(name) % :q)""",
    "place": """
        SELECT name, replace(category, '_', ' '), NULL, geom FROM pois
        WHERE name IS NOT NULL AND category <> 'bicycle_rental' AND
          (lower(name) LIKE '%' || :q || '%' OR lower(name) % :q)""",
    "street": """
        SELECT name, NULL, min(fid), ST_Collect(geom) FROM streets
        WHERE name IS NOT NULL AND (lower(name) LIKE '%' || :a || '%' OR lower(name) % :a)
        GROUP BY name""",
    "transit": """
        SELECT station, string_agg(DISTINCT mode, ', '), min(fid), ST_Centroid(ST_Collect(geom))
        FROM (
            -- "Eglinton Station - Southbound Platform" is Eglinton Station.
            SELECT regexp_replace(name, '\s*-?\s*(\w+bound\s+)?platform$', '', 'i') AS station,
                   mode, fid, geom
            FROM transit_stops
            WHERE name IS NOT NULL AND (lower(name) LIKE '%' || :q || '%' OR lower(name) % :q)
        ) t
        GROUP BY station""",
}
PRIORITY = ["neighbourhood", "park", "landmark", "transit", "address", "street", "place"]
"""Among equally good matches, the kinds people most likely mean come first. Parks
come before landmarks so a park that is both can be selected."""
NO_NUMBER = ["neighbourhood", "park", "landmark", "transit", "street", "address", "place"]
"""Without a house number, a street is likelier meant than each address on it."""
SAME_PLACE_M = 500
"""Results with the same name this close are one place (a park that is also a landmark)."""
EXTENT = {"neighbourhood", "park", "street"}


def _query(kind: str) -> str:
    match = ":a" if kind in ("address", "street") else ":q"
    return f"""
        SELECT '{kind}' AS kind, label, detail, fid,
               ST_X(ST_PointOnSurface(geom)) AS x, ST_Y(ST_PointOnSurface(geom)) AS y,
               ST_AsGeoJSON(ST_Envelope(geom)) AS box,
               CASE WHEN lower(label) = {match} THEN 0
                    WHEN lower(label) LIKE {match} || '%' THEN 1
                    WHEN lower(label) LIKE '%' || {match} || '%' THEN 2
                    ELSE 3 END AS rank,
               similarity(lower(label), {match}) AS sim
        FROM ({SOURCES[kind]}) AS s (label, detail, fid, geom)
        ORDER BY rank, sim DESC, length(label)
        LIMIT {LIMIT}"""


def _bbox(box: str | None) -> tuple[float, float, float, float] | None:
    if not box:
        return None
    g: dict[str, Any] = json.loads(box)
    if g["type"] != "Polygon":
        return None
    xs = [p[0] for p in g["coordinates"][0]]
    ys = [p[1] for p in g["coordinates"][0]]
    return (min(xs), min(ys), max(xs), max(ys))


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    dx = (a[0] - b[0]) * 111_320 * math.cos(math.radians(a[1]))
    return math.hypot(dx, (a[1] - b[1]) * 110_540)


async def search(conn: AsyncConnection, q: str) -> list[Result]:
    raw = " ".join(q.lower().split())
    if len(raw) < MIN_CHARS:
        return []
    await conn.execute(
        text("SELECT set_config('pg_trgm.similarity_threshold', :t, true)"), {"t": str(FUZZY)}
    )
    sql = " UNION ALL ".join(f"({_query(k)})" for k in SOURCES)
    number = m.group(1) + " " if (m := re.match(r"(\d+)\s", raw)) else ""
    params = {"q": raw, "a": normalize(q), "number": number}
    rows = (await conn.execute(text(sql), params)).all()
    order = PRIORITY if number else NO_NUMBER
    ranked = sorted(rows, key=lambda r: (r.rank, order.index(r.kind), -r.sim, len(r.label)))
    out: list[Result] = []
    for r in ranked:
        if any(
            o.label.lower() == r.label.lower() and _metres(o.center, (r.x, r.y)) < SAME_PLACE_M
            for o in out
        ):
            continue
        out.append(
            Result(
                label=r.label,
                kind=r.kind,
                detail=r.detail,
                fid=r.fid,
                center=(r.x, r.y),
                bbox=_bbox(r.box) if r.kind in EXTENT else None,
            )
        )
        if len(out) == LIMIT:
            break
    return out
