"""The fact sheet: every number about a proposal, computed with PostGIS.

Each metric named in a type's `impact_metrics` is one function here. The LLM
only ever phrases these facts; it never produces numbers of its own.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from services import areas
from services.catalog import Part, Stack, TypeDef
from services.rates import Rate, rates

NEIGHBOUR_RADIUS_M = 250
SUBWAY_SEARCH_M = 1500
NOT_IN_BYLAW = "Not in By-law 569-2013"
# OSM categories counted as shops, restaurants and other everyday retail.
RETAIL_CATEGORIES = [
    "fast_food", "restaurant", "cafe", "clothes", "convenience", "grocery", "shoes",
    "mobile_phone", "pharmacy", "bakery", "jewelry", "cosmetics", "bar", "pub", "ice_cream",
    "mall", "department_store", "electronics", "books", "gift", "optician", "beauty",
    "hairdresser", "supermarket", "variety_store", "furniture", "sports", "toys",
]  # fmt: skip
SOURCE_PROPOSAL = "Your proposal"
SOURCE_MASSING = "City 3D massing"
SOURCE_ZONING = "Zoning By-law 569-2013"
SOURCE_TTC = "TTC network"
SOURCE_PARKS = "City parkland data"
SOURCE_OSM = "OpenStreetMap"
SOURCE_CENSUS = "2021 Census"
SOURCE_WIKIDATA = "Wikidata"
SOURCE_HERITAGE = "Toronto Heritage Register"


class Fact(BaseModel):
    id: str
    label: str
    value: float | str | list[str] | None
    unit: str | None = None
    display: str
    """The value as it should read, e.g. "12 stops". Pros/cons quote this."""
    source: str


class FactSheet(BaseModel):
    type: str
    type_label: str
    """E.g. "Mall (food hall) + Rooftop park"."""
    params: dict[str, float]
    parts: list[Part] = []
    impact_radius_m: float
    site_name: str
    facts: list[Fact]
    commitments: list[str] = []
    """Conditions the plan commits to beyond what's built (from a town hall)."""

    def by_id(self) -> dict[str, Fact]:
        return {f.id: f for f in self.facts}


class ProposalInput(BaseModel):
    """What analysis needs: the structured proposal, no ids or UI state."""

    type: str
    """The main part's type; `components` has every part when there are several."""
    params: dict[str, float]
    geometry: dict[str, Any]
    replaces: list[str] = []
    components: list[Part] = []
    """All parts, bottom to top. Empty only for old callers: one part of the default subtype."""
    commitments: list[Annotated[str, StringConstraints(min_length=3, max_length=200)]] = Field(
        default=[], max_length=6
    )
    """Conditions the plan commits to beyond what's built, e.g. from a town hall."""

    def parts(self) -> list[Part]:
        return self.components or [Part(type=self.type, params=self.params)]


@dataclass
class Context:
    conn: AsyncConnection
    proposal: ProposalInput
    stack: Stack
    facts: list[Fact] = field(default_factory=list)
    values: dict[str, Any] = field(default_factory=dict)
    """Intermediate numbers later metrics build on (population, park area...)."""

    @property
    def radius(self) -> float:
        return self.stack.impact_radius_m

    @property
    def height_m(self) -> float | None:
        return self.stack.height_m

    def add(
        self,
        id: str,
        label: str,
        value: float | str | list[str] | None,
        source: str,
        unit: str | None = None,
        display: str | None = None,
    ) -> None:
        if isinstance(value, float):
            value = round(value, 1)
        shown = display if display is not None else _display(value, unit)
        self.facts.append(
            Fact(id=id, label=label, value=value, unit=unit, display=shown, source=source)
        )

    async def row(self, sql: str, **params: Any) -> Any:
        return (await self.conn.execute(text(_SITE + sql), self._bind(params))).one_or_none()

    async def rows(self, sql: str, **params: Any) -> list[Any]:
        return list((await self.conn.execute(text(_SITE + sql), self._bind(params))).all())

    def _bind(self, params: dict[str, Any]) -> dict[str, Any]:
        return {
            "geojson": json.dumps(self.proposal.geometry),
            "replaces": self.proposal.replaces,
            "radius": self.radius,
            **params,
        }


# Every metric query starts from the proposal's geometry and impact area.
_SITE = """
WITH site AS (
    SELECT g, ST_Buffer(g::geography, :radius)::geometry AS ring
    FROM (SELECT ST_SetSRID(ST_GeomFromGeoJSON(:geojson), 4326) AS g) s
)
"""


def _display(value: float | str | list[str] | None, unit: str | None) -> str:
    if value is None:
        return "unknown"
    if isinstance(value, list):
        return ", ".join(value) if value else "none"
    if isinstance(value, str):
        return value
    number = f"{value:,.0f}" if abs(value) >= 100 or value == int(value) else f"{value:,.1f}"
    if unit and value == 1 and unit.endswith("s") and "," not in unit:
        unit = unit.removesuffix("s")  # 1 school, 1 storey
    return f"{number} {unit}" if unit else number


# Heritage address points sit on the lot, not always inside the footprint.
HERITAGE_REACH_M = 15
LANDMARKS_SHOWN = 3
HERITAGE_STATUS = {
    "Part IV": "Designated heritage property (Part IV, Ontario Heritage Act)",
    "Part V": "In a Heritage Conservation District (Part V, Ontario Heritage Act)",
    "Listed": "Listed on the Heritage Register (not designated)",
}


async def _landmarks(ctx: Context) -> None:
    """What notable places the site covers: name, what it is, opening year, capacity."""
    rows = await ctx.rows(
        """
        SELECT l.name, l.kind, l.wd_description, l.wd_heritage,
               coalesce(l.wd_opened, substring(l.osm_opened FROM '^\\d{4}')::int) AS opened,
               l.wd_opened IS NOT NULL AS opened_wd,
               coalesce(l.wd_capacity, l.osm_capacity) AS capacity,
               l.wd_capacity IS NOT NULL AS capacity_wd
        FROM landmarks l, site
        WHERE ST_Intersects(l.geom, site.g)
          -- The site must cover the landmark (half of it, or its point), not sit
          -- inside it: a building on a campus doesn't replace the campus.
          AND (GeometryType(l.geom) = 'POINT'
               OR ST_Area(ST_Intersection(l.geom, site.g)) >= 0.5 * ST_Area(l.geom))
        ORDER BY coalesce(l.wd_capacity, l.osm_capacity) DESC NULLS LAST,
                 (l.wikidata IS NULL), ST_Area(l.geom::geography) DESC, l.name
        LIMIT :n
        """,
        n=LANDMARKS_SHOWN,
    )
    rows = list({r.name: r for r in rows}.values())
    if not rows:
        return
    described = [
        f"{r.name}: {r.wd_description}"
        if r.wd_description
        else f"{r.name} ({r.kind or 'landmark'})"
        for r in rows
    ]
    source = SOURCE_WIKIDATA if any(r.wd_description for r in rows) else SOURCE_OSM
    ctx.add("landmark.name", "Landmark", "; ".join(described), source)
    top = rows[0]
    if top.opened:
        ctx.add("landmark.opened", f"{top.name} opened", str(top.opened),
                SOURCE_WIKIDATA if top.opened_wd else SOURCE_OSM)  # fmt: skip
    if top.capacity:
        ctx.add("landmark.capacity", f"{top.name} capacity", top.capacity,
                SOURCE_WIKIDATA if top.capacity_wd else SOURCE_OSM, "people")  # fmt: skip
    designations = sorted({d for r in rows for d in (r.wd_heritage or [])})
    if designations:
        ctx.add("landmark.designations", "Heritage designations", ", ".join(designations),
                SOURCE_WIKIDATA)  # fmt: skip


async def _heritage(ctx: Context) -> None:
    """Heritage Register properties on the site, strongest protection first."""
    rows = await ctx.rows(
        """
        SELECT h.status, h.district, h.built, h.description
        FROM heritage_properties h, site
        WHERE ST_DWithin(h.geom::geography, site.g::geography, :reach)
        ORDER BY CASE h.status WHEN 'Part IV' THEN 0 WHEN 'Listed' THEN 1 ELSE 2 END, h.id
        """,
        reach=HERITAGE_REACH_M,
    )
    if not rows:
        return
    top = rows[0]
    status = HERITAGE_STATUS.get(top.status, top.status)
    if top.status == "Part V" and top.district:
        status += f": {top.district}"
    name = (top.description or "").split(";")[0].strip()
    if top.status != "Part V" and name and len(name) <= 60:
        status = f"{name}, {status[0].lower()}{status[1:]}"
    if top.built:
        status += f", built {top.built}"
    ctx.add("heritage.status", "Heritage status", status, SOURCE_HERITAGE)
    if len(rows) > 1:
        ctx.add("heritage.count", "Heritage properties on the site", len(rows), SOURCE_HERITAGE)


async def replaced(ctx: Context) -> None:
    await _landmarks(ctx)
    await _heritage(ctx)
    rows = await ctx.rows(
        """
        SELECT name, use, height_m, ST_Area(geom::geography) AS area
        FROM buildings WHERE fid = ANY(:replaces)
        """
    )
    # A park or an empty lot can be replaced too.
    others = await ctx.rows(
        """
        SELECT coalesce(name, 'a park') AS name FROM parks WHERE fid = ANY(:replaces)
        UNION ALL
        SELECT coalesce('the lot at ' || address, 'an empty lot') FROM parcels
        WHERE fid = ANY(:replaces)
        """
    )
    if not rows:
        if others:
            names = ", ".join(r.name for r in others)
            ctx.add("replaced.name", "Replaces", names, SOURCE_PROPOSAL)
        elif not ctx.proposal.replaces:
            ctx.add("replaced.none", "Replaces", "nothing (empty site)", SOURCE_PROPOSAL)
        return
    names = [r.name or "a building" for r in rows] + [r.name for r in others]
    # A place spanning several footprints is named once; generated names can repeat.
    named = list(dict.fromkeys(n for n in names if "-storey" not in n and n != "a building"))
    unnamed = [n for n in names if "-storey" in n or n == "a building"]
    ctx.add("replaced.name", "Replaces", ", ".join(named + unnamed), SOURCE_MASSING)
    uses = sorted({r.use for r in rows if r.use})
    if uses:
        ctx.add("replaced.use", "Current use", ", ".join(uses), SOURCE_OSM)
    heights = [r.height_m for r in rows if r.height_m]
    if heights:
        ctx.add("replaced.height_m", "Current building height", max(heights), SOURCE_MASSING, "m")
    ctx.add(
        "replaced.footprint_m2",
        "Current building footprint",
        sum(r.area for r in rows),
        SOURCE_MASSING,
        "m²",
    )


async def site(ctx: Context) -> None:
    r = await ctx.row(
        """
        SELECT ST_Area(site.g::geography) AS area,
               (SELECT name FROM neighbourhoods n
                WHERE ST_Intersects(n.geom, ST_PointOnSurface(site.g)) LIMIT 1) AS hood
        FROM site
        """
    )
    ctx.values["site_area"] = r.area
    if r.area > 0:  # lines and points have no area
        ctx.add("site.area_m2", "Site area", r.area, SOURCE_PROPOSAL, "m²")
    if r.hood:
        ctx.add("site.neighbourhood", "Neighbourhood", r.hood, SOURCE_PROPOSAL)
    area = await areas.resolve(ctx.conn, ctx.proposal.geometry, ctx.radius)
    if len(area.neighbourhoods) > 1:
        ctx.add(
            "site.neighbourhoods",
            f"Neighbourhoods within {ctx.radius:g} m",
            [n.name for n in area.neighbourhoods],
            SOURCE_PROPOSAL,
        )
    if area.missing:
        ctx.add(
            "site.missing_data",
            f"Neighbourhoods within {ctx.radius:g} m without city data yet",
            area.missing,
            SOURCE_PROPOSAL,
        )
    stack = ctx.stack
    if stack.mixed or any(p.tags for p, _ in stack.parts):
        ctx.add("proposal.parts", "Proposed uses, bottom to top", stack.label, SOURCE_PROPOSAL)
    if ctx.height_m is not None:
        ctx.add("proposal.height_m", "Proposed height", ctx.height_m, SOURCE_PROPOSAL, "m")
        if stack.storeys:
            ctx.values["storeys"] = stack.storeys
            ctx.add(
                "proposal.storeys", "Proposed storeys", stack.storeys, SOURCE_PROPOSAL, "storeys"
            )
    if stack.roof_parks:
        ctx.add(
            "proposal.rooftop_park_m2",
            "Rooftop park area (public access not known, so not counted as parkland)",
            r.area,
            SOURCE_PROPOSAL,
            "m²",
        )


def _a(noun: str) -> str:
    """The noun with "a" or "an", e.g. "an office tower"."""
    return f"{'an' if noun[:1] in 'aeiou' else 'a'} {noun}"


async def zoning_fit(ctx: Context) -> None:
    r = await ctx.row(
        """
        SELECT z.zone_code, z.zone_class, z.max_height_m FROM site, zoning z
        WHERE ST_Intersects(z.geom, ST_PointOnSurface(site.g)) LIMIT 1
        """
    )
    if r is None:
        ctx.add(
            "zoning.code",
            "Zoning",
            NOT_IN_BYLAW,
            SOURCE_ZONING,
            display=f"{NOT_IN_BYLAW} (older site-specific by-law; no open data to check against)",
        )
        return
    ctx.add("zoning.code", "Zoning", r.zone_code, SOURCE_ZONING)
    if r.zone_class:
        ctx.add("zoning.class", "Zone class", r.zone_class, SOURCE_ZONING)
        for _, t in ctx.stack.parts:
            if ctx.stack.mixed and t.render.kind == "flat":
                continue  # a rooftop park is part of the building, not a land use
            fits = r.zone_class in t.zone_classes
            ctx.add(
                f"zoning.use_fits.{t.type}",
                f"Zone class broadly permits {_a(t.label.lower())}",
                "yes" if fits else "no",
                SOURCE_ZONING,
            )
    if r.max_height_m and ctx.height_m is not None:
        ctx.add("zoning.max_height_m", "Zoning height limit", r.max_height_m, SOURCE_ZONING, "m")
        over = ctx.height_m - r.max_height_m
        if over > 0:
            ctx.add("zoning.over_limit_m", "Height over the zoning limit", over, SOURCE_ZONING, "m")
        else:
            ctx.add("zoning.within_limit", "Within the zoning height limit", "yes", SOURCE_ZONING)


async def height_context(ctx: Context) -> None:
    r = await ctx.row(
        """
        SELECT count(*) AS n,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY height_m) AS median,
               max(height_m) AS tallest,
               (array_agg(name ORDER BY height_m DESC))[1] AS tallest_name
        FROM buildings b, site
        WHERE ST_DWithin(b.geom::geography, site.g::geography, :near)
          AND NOT b.fid = ANY(:replaces) AND b.height_m > 0
        """,
        near=NEIGHBOUR_RADIUS_M,
    )
    if not r.n:
        return
    within = f"within {NEIGHBOUR_RADIUS_M} m"
    ctx.add("neighbours.count", f"Buildings {within}", r.n, SOURCE_MASSING, "buildings")
    ctx.add(
        "neighbours.median_height_m",
        f"Median building height {within}",
        r.median,
        SOURCE_MASSING,
        "m",
    )
    ctx.add("neighbours.tallest_m", f"Tallest building {within}", r.tallest, SOURCE_MASSING, "m")
    if r.tallest_name:
        ctx.add(
            "neighbours.tallest_name", f"Tallest building {within}", r.tallest_name, SOURCE_MASSING
        )
    if ctx.height_m and r.median:
        ratio = ctx.height_m / r.median
        ctx.add(
            "proposal.height_vs_median",
            f"Proposed height vs. median {within}",
            round(ratio, 1),
            SOURCE_MASSING,
            display=f"{ratio:.1f}× the median",
        )
        taller = ctx.height_m > r.tallest
        ctx.add(
            "proposal.tallest_nearby",
            f"Would be the tallest building {within}",
            "yes" if taller else "no",
            SOURCE_MASSING,
        )


async def transit(ctx: Context) -> None:
    r = await ctx.row(
        """
        SELECT count(DISTINCT s.name) AS stops,
               array(SELECT DISTINCT unnest(s2.routes) FROM transit_stops s2, site
                     WHERE ST_DWithin(s2.geom::geography, site.g::geography, :radius)
                     ORDER BY 1) AS routes
        FROM transit_stops s, site
        WHERE ST_DWithin(s.geom::geography, site.g::geography, :radius)
        """
    )
    within = f"within {ctx.radius:g} m"
    ctx.add("transit.stops", f"TTC stops {within}", r.stops, SOURCE_TTC, "stops")
    ctx.add("transit.routes", f"TTC routes {within}", r.routes, SOURCE_TTC)
    nearest = await ctx.row(
        """
        SELECT s.name, s.mode, ST_Distance(s.geom::geography, site.g::geography) AS d
        FROM transit_stops s, site ORDER BY d LIMIT 1
        """
    )
    if nearest:
        ctx.add("transit.nearest_name", "Nearest TTC stop", nearest.name, SOURCE_TTC)
        ctx.add("transit.nearest_m", "Distance to nearest TTC stop", nearest.d, SOURCE_TTC, "m")
    subway = await ctx.row(
        """
        SELECT s.name, ST_Distance(s.geom::geography, site.g::geography) AS d
        FROM transit_stops s, site WHERE s.mode = 'subway'
        ORDER BY d LIMIT 1
        """
    )
    if subway and subway.d <= SUBWAY_SEARCH_M:
        ctx.add("transit.subway_name", "Nearest subway station", _station(subway.name), SOURCE_TTC)
        ctx.add("transit.subway_m", "Distance to nearest subway station", subway.d, SOURCE_TTC, "m")
    else:
        ctx.add(
            "transit.subway_m",
            "Nearest subway station",
            None,
            SOURCE_TTC,
            display=f"none within {SUBWAY_SEARCH_M / 1000:g} km",
        )


async def parks(ctx: Context) -> None:
    r = await ctx.row(
        """
        SELECT count(*) AS n,
               coalesce(sum(ST_Area(ST_Intersection(p.geom, site.ring)::geography)), 0) AS area
        FROM parks p, site WHERE ST_Intersects(p.geom, site.ring)
        """
    )
    ctx.values["park_area"] = r.area
    within = f"within {ctx.radius:g} m"
    ctx.add("parks.count", f"Parks {within}", r.n, SOURCE_PARKS, "parks")
    ctx.add("parks.area_m2", f"Park area {within}", r.area, SOURCE_PARKS, "m²")
    nearest = await ctx.row(
        """
        SELECT p.name, ST_Distance(p.geom::geography, site.g::geography) AS d
        FROM parks p, site ORDER BY p.geom <-> site.g LIMIT 1
        """
    )
    if nearest:
        ctx.add("parks.nearest_name", "Nearest park", nearest.name, SOURCE_PARKS)
        ctx.add("parks.nearest_m", "Distance to nearest park", nearest.d, SOURCE_PARKS, "m")
    if ctx.stack.site_park:
        added = ctx.values["site_area"]
        kind = ctx.stack.main[1].label.lower()
        ctx.add("proposal.park_area_m2", f"New {kind} area", added, SOURCE_PROPOSAL, "m²")
        if r.area:
            ctx.add(
                "parks.area_increase_pct",
                f"Increase in park area {within}",
                added / r.area * 100,
                SOURCE_PARKS,
                "%",
                display=f"{added / r.area * 100:.0f}%",
            )


async def schools(ctx: Context) -> None:
    await _nearby(ctx, "schools", "Schools", ["school", "kindergarten"])


async def groceries(ctx: Context) -> None:
    await _nearby(ctx, "groceries", "Grocery stores", ["grocery", "supermarket"])


async def retail_nearby(ctx: Context) -> None:
    await _nearby(ctx, "retail", "Shops, cafés and restaurants", RETAIL_CATEGORIES, nearest=False)
    await _nearby(ctx, "malls", "Malls", ["mall", "department_store"])


async def _nearby(
    ctx: Context, key: str, label: str, categories: list[str], nearest: bool = True
) -> None:
    r = await ctx.row(
        """
        SELECT count(*) AS n FROM pois p, site
        WHERE p.category = ANY(:cats)
          AND ST_DWithin(p.geom::geography, site.g::geography, :radius)
        """,
        cats=categories,
    )
    ctx.add(f"{key}.count", f"{label} within {ctx.radius:g} m", r.n, SOURCE_OSM, label.lower())
    if not nearest:
        return
    n = await ctx.row(
        """
        SELECT p.name, ST_Distance(p.geom::geography, site.g::geography) AS d
        FROM pois p, site WHERE p.category = ANY(:cats)
        ORDER BY p.geom <-> site.g LIMIT 1
        """,
        cats=categories,
    )
    if n:
        ctx.add(f"{key}.nearest_name", f"Nearest of: {label.lower()}", n.name, SOURCE_OSM)
        ctx.add(
            f"{key}.nearest_m", f"Distance to nearest of: {label.lower()}", n.d, SOURCE_OSM, "m"
        )


async def population(ctx: Context) -> None:
    """Census values for the impact area, weighting each area by how much of it overlaps."""
    r = await ctx.row(
        """
        , w AS (
            SELECT c.*, c.population * ST_Area(ST_Intersection(c.geom, site.ring)::geography)
                        / NULLIF(ST_Area(c.geom::geography), 0) AS people
            FROM census_areas c, site WHERE ST_Intersects(c.geom, site.ring)
        )
        SELECT sum(people) AS people,
               sum(people * pct_renters) / NULLIF(sum(people), 0) AS renters,
               sum(people * pct_transit) / NULLIF(sum(people), 0) AS transit,
               sum(people * median_age) / NULLIF(sum(people), 0) AS age,
               sum(people * avg_household) / NULLIF(sum(people), 0) AS household,
               sum(people * (age_dist->>'0-14')::float) AS children,
               sum(people * (age_dist->>'65+')::float) AS seniors,
               (SELECT ST_Area(ST_Intersection(site.ring, ST_Union(n.geom))::geography)
                       / ST_Area(site.ring::geography)
                FROM neighbourhoods n, site
                WHERE EXISTS (SELECT 1 FROM census_areas c WHERE c.neighbourhood_id = n.id)
                GROUP BY site.ring) AS coverage
        FROM w
        """
    )
    if not r or r.people is None:
        return
    within = f"within {ctx.radius:g} m"
    ctx.values["population"] = r.people
    ctx.values["household"] = r.household
    ctx.values["children"] = r.children
    ctx.values["seniors"] = r.seniors
    ctx.add(
        "population.residents",
        f"Residents {within}",
        round(r.people, -1),
        SOURCE_CENSUS,
        "residents",
    )
    if r.renters is not None:
        ctx.add(
            "population.renters_pct",
            f"Households renting {within}",
            r.renters * 100,
            SOURCE_CENSUS,
            "%",
            f"{r.renters * 100:.0f}%",
        )
    if r.transit is not None:
        ctx.add(
            "population.transit_commute_pct",
            f"Commuters taking transit {within} (May 2021, during COVID-19)",
            r.transit * 100,
            SOURCE_CENSUS,
            "%",
            f"{r.transit * 100:.0f}%",
        )
    if r.age is not None:
        ctx.add("population.median_age", f"Median age {within}", r.age, SOURCE_CENSUS, "years")
    if r.coverage is not None and r.coverage < 0.98:
        ctx.add(
            "population.coverage_pct",
            "Share of the impact area with census data loaded",
            r.coverage * 100,
            SOURCE_CENSUS,
            "%",
            f"{r.coverage * 100:.0f}% (figures for the impact area are partial)",
        )


async def homes_added(ctx: Context) -> None:
    units = ctx.stack.units
    if units is None:
        return
    ctx.add("proposal.homes", "New homes", units, SOURCE_PROPOSAL, "homes")
    household = ctx.values.get("household")
    if household:
        people = round(units * household, -1)
        ctx.values["new_residents"] = people
        ctx.add(
            "proposal.new_residents",
            "Estimated new residents (homes × local average household size)",
            people,
            f"{SOURCE_PROPOSAL} + {SOURCE_CENSUS}",
            "residents",
        )
        ctx.add(
            "population.avg_household",
            f"Average household size within {ctx.radius:g} m",
            round(household, 2),
            SOURCE_CENSUS,
            "people",
        )
        if ctx.values.get("population"):
            pct = people / ctx.values["population"] * 100
            ctx.add(
                "proposal.population_increase_pct",
                f"Increase in residents within {ctx.radius:g} m",
                pct,
                f"{SOURCE_PROPOSAL} + {SOURCE_CENSUS}",
                "%",
                f"{pct:.0f}%",
            )


async def floor_area(ctx: Context) -> None:
    storeys = ctx.values.get("storeys")
    if storeys:
        area = ctx.values["site_area"] * storeys
        ctx.add(
            "proposal.floor_area_m2",
            "Gross floor area (site area × storeys)",
            round(area, -2),
            SOURCE_PROPOSAL,
            "m²",
        )
    if not ctx.stack.mixed:
        return
    for part, t in ctx.stack.parts:
        height = ctx.stack.part_height(part, t)
        if height and t.storey_m:
            part_storeys = max(1, round(height / t.storey_m))
            ctx.add(
                f"proposal.floor_area_m2.{t.type}",
                f"{ctx.stack.part_label(part, t)} floor area "
                f"({part_storeys} storey{'' if part_storeys == 1 else 's'})",
                round(ctx.values["site_area"] * part_storeys, -2),
                SOURCE_PROPOSAL,
                "m²",
            )


async def green_space_per_resident(ctx: Context) -> None:
    people = ctx.values.get("population")
    park_area = ctx.values.get("park_area")
    if not people or park_area is None:
        return
    within = f"within {ctx.radius:g} m"
    now = park_area / people
    ctx.add(
        "green.per_resident_m2",
        f"Park area per resident {within}",
        now,
        f"{SOURCE_PARKS} + {SOURCE_CENSUS}",
        "m²",
    )
    after = None
    if ctx.stack.site_park:
        after = (park_area + ctx.values["site_area"]) / people
    elif ctx.values.get("new_residents"):
        after = park_area / (people + ctx.values["new_residents"])
    if after is not None:
        ctx.add(
            "green.per_resident_after_m2",
            f"Park area per resident {within} after this proposal",
            after,
            f"{SOURCE_PARKS} + {SOURCE_CENSUS}",
            "m²",
        )


def _station(name: str) -> str:
    """'Union Station - Northbound Platform' -> 'Union Station'."""
    return name.split(" - ")[0]


# ---------------------------------------------------------------- bike lanes

# A street or cycling facility within this distance of the route runs along it.
ALONG_M = 12
ARTERIALS = ["major_arterial", "minor_arterial", "arterial_ramp"]


async def _along(ctx: Context) -> tuple[float, list[str], float]:
    """A line's length, the streets it runs along, and the share of it on arterials."""
    r = await ctx.row("SELECT ST_Length(site.g::geography) AS length FROM site")
    ctx.values["route_length"] = r.length
    # Segments mostly covered by the route are the ones it runs along (not cross streets).
    rows = await ctx.rows(
        """
        , along AS (
            SELECT s.name, s.road_class, ST_Length(s.geom::geography) AS m
            FROM streets s, site
            WHERE ST_DWithin(s.geom::geography, site.g::geography, :along)
              AND ST_Length(ST_Intersection(
                    s.geom, ST_Buffer(site.g::geography, :along)::geometry)::geography)
                  >= 0.8 * ST_Length(s.geom::geography)
        )
        SELECT name, road_class, sum(m) AS m FROM along GROUP BY name, road_class
        ORDER BY m DESC
        """,
        along=ALONG_M,
    )
    total = sum(x.m for x in rows) or 1
    names = list(dict.fromkeys(x.name for x in rows if x.name))
    arterial = sum(x.m for x in rows if x.road_class in ARTERIALS) / total * 100
    return r.length, names, arterial


async def bike_route(ctx: Context) -> None:
    """The streets the route uses, how much is on arterials, and shared streetcar streets."""
    length, names, arterial = await _along(ctx)
    ctx.add("bike.length_m", "Route length", length, SOURCE_PROPOSAL, "m")
    if names:
        ctx.add("bike.streets", "Streets along the route", names[:6], SOURCE_PROPOSAL)
    ctx.add(
        "bike.arterial_pct",
        "Share of the route on arterial roads (where lanes would come from traffic or parking)",
        arterial,
        SOURCE_PROPOSAL,
        "%",
        display=f"{arterial:.0f}%",
    )
    streetcar = await ctx.row(
        """
        SELECT array(
            SELECT DISTINCT unnest(t.routes) FROM transit_stops t
            WHERE t.mode = 'streetcar' AND ST_DWithin(t.geom::geography, site.g::geography, 20)
            ORDER BY 1
        ) AS routes
        FROM site
        """
    )
    if streetcar and streetcar.routes:
        ctx.add(
            "bike.streetcar_routes",
            "Streetcar routes on the same streets (tracks and stops to design around)",
            streetcar.routes,
            SOURCE_TTC,
        )


async def route(ctx: Context) -> None:
    """A street change's length, streets, and how much of it is on arterial roads."""
    length, names, arterial = await _along(ctx)
    ctx.add("route.length_m", "Length", length, SOURCE_PROPOSAL, "m")
    if names:
        ctx.add("route.streets", "Streets", names[:6], SOURCE_PROPOSAL)
    ctx.add(
        "route.arterial_pct",
        "Share on arterial roads (main streets that carry through traffic)",
        arterial,
        SOURCE_PROPOSAL,
        "%",
        display=f"{arterial:.0f}%",
    )


STOP_ON_LINE_M = 25
"""A stop this close to a street change is on it."""


async def transit_along(ctx: Context) -> None:
    """TTC routes and stops on the streets a street change covers."""
    r = await ctx.row(
        """
        SELECT count(*) AS stops,
               array(SELECT DISTINCT unnest(t2.routes) FROM transit_stops t2, site s2
                     WHERE t2.mode IN ('bus', 'streetcar')
                       AND ST_DWithin(t2.geom::geography, s2.g::geography, :near)
                     ORDER BY 1) AS routes,
               array(SELECT DISTINCT t3.mode FROM transit_stops t3, site s3
                     WHERE t3.mode IN ('bus', 'streetcar')
                       AND ST_DWithin(t3.geom::geography, s3.g::geography, :near)
                     ORDER BY 1) AS modes
        FROM transit_stops t, site
        WHERE t.mode IN ('bus', 'streetcar')
          AND ST_DWithin(t.geom::geography, site.g::geography, :near)
        """,
        near=STOP_ON_LINE_M,
    )
    ctx.add("along.stops", "Bus and streetcar stops along it", r.stops, SOURCE_TTC, "stops")
    ctx.add(
        "along.routes",
        f"TTC routes along it ({' and '.join(r.modes)})" if r.modes else "TTC routes along it",
        r.routes or [],
        SOURCE_TTC,
        display=", ".join(r.routes) if r.routes else "none",
    )


SHOP_ON_LINE_M = 30
"""A shop, café or restaurant this close to a street change fronts onto it."""


async def shops_along(ctx: Context) -> None:
    """Shops, cafés and restaurants fronting the street, and how dense they are."""
    r = await ctx.row(
        """
        SELECT count(*) AS n FROM pois p, site
        WHERE p.category = ANY(:cats)
          AND ST_DWithin(p.geom::geography, site.g::geography, :near)
        """,
        cats=RETAIL_CATEGORIES,
        near=SHOP_ON_LINE_M,
    )
    ctx.add(
        "along.shops",
        "Shops, cafés and restaurants fronting it",
        r.n,
        SOURCE_OSM,
        "shops, cafés and restaurants",
    )
    length = ctx.values.get("route_length")
    if length:
        ctx.add(
            "along.shops_per_100m",
            "Shops, cafés and restaurants per 100 m of street",
            r.n / length * 100,
            SOURCE_OSM,
        )


async def cycling_network(ctx: Context) -> None:
    """How the route fits the existing cycling network."""
    r = await ctx.row(
        """
        , existing AS (SELECT * FROM cycling c, site
                       WHERE ST_DWithin(c.geom::geography, site.g::geography, :radius))
        SELECT
            (SELECT ST_Length(ST_Intersection(
                        site.g, ST_Buffer(ST_Union(e.geom)::geography, :along)::geometry
                    )::geography)
             FROM existing e WHERE ST_DWithin(e.geom::geography, site.g::geography, :along))
                AS covered_m,
            (SELECT array_agg(DISTINCT e.facility_type) FROM existing e
             WHERE ST_DWithin(e.geom::geography, site.g::geography, :along)) AS covered_types,
            (SELECT sum(ST_Length(ST_Intersection(e.geom, site.ring)::geography))
             FROM existing e) AS network_m
        FROM site
        """,
        along=ALONG_M,
    )
    length = ctx.values.get("route_length") or 1
    covered = min(100.0, (r.covered_m or 0) / length * 100)
    ctx.add(
        "cycling.existing_pct",
        "Share of the route that already has a bike facility",
        covered,
        "City cycling network",
        "%",
        display=f"{covered:.0f}%"
        + (f" ({', '.join(sorted(r.covered_types))})" if covered >= 1 and r.covered_types else ""),
    )
    ctx.add(
        "cycling.network_m",
        f"Existing cycling network within {ctx.radius:g} m",
        r.network_m or 0,
        "City cycling network",
        "m",
    )
    # Routes it meets: existing facilities touching the line that don't run along it.
    meets = await ctx.rows(
        """
        SELECT DISTINCT c.name FROM cycling c, site
        WHERE c.name IS NOT NULL
          AND ST_DWithin(c.geom::geography, site.g::geography, :near)
          AND ST_Length(ST_Intersection(
                c.geom, ST_Buffer(site.g::geography, :along)::geometry)::geography)
              < 0.5 * ST_Length(c.geom::geography)
        """,
        near=25,
        along=ALONG_M,
    )
    names = sorted({m.name for m in meets})
    ctx.add(
        "cycling.connects_to",
        "Existing cycling routes it meets",
        names[:8] if names else [],
        "City cycling network",
    )


async def bike_commuters(ctx: Context) -> None:
    """How many people near the route already cycle, or take transit, to work."""
    r = await ctx.row(
        """
        , w AS (
            SELECT c.commute_dist,
                   c.population * ST_Area(ST_Intersection(c.geom, site.ring)::geography)
                       / NULLIF(ST_Area(c.geom::geography), 0) AS people
            FROM census_areas c, site
            WHERE ST_Intersects(c.geom, site.ring) AND c.commute_dist IS NOT NULL
        )
        SELECT sum(people * (commute_dist->>'bike')::float) / NULLIF(sum(people), 0) AS bike,
               sum(people * (commute_dist->>'car')::float) / NULLIF(sum(people), 0) AS car
        FROM w
        """
    )
    if r is None or r.bike is None:
        return
    within = f"within {ctx.radius:g} m"
    ctx.add(
        "commute.bike_pct",
        f"Commuters who cycle to work, {within}",
        r.bike * 100,
        SOURCE_CENSUS,
        "%",
        display=f"{r.bike * 100:.1f}%",
    )
    ctx.add(
        "commute.car_pct",
        f"Commuters who drive to work, {within}",
        r.car * 100,
        SOURCE_CENSUS,
        "%",
        display=f"{r.car * 100:.0f}%",
    )


# ---------------------------------------------------------------- stations

RAPID = ["subway", "lrt"]
WALK_M = 800
TRANSFER_M = 300


async def station_access(ctx: Context) -> None:
    """What a new station adds: rapid transit for people beyond walking distance today."""
    nearest = await ctx.row(
        """
        SELECT s.name, s.mode, ST_Distance(s.geom::geography, site.g::geography) AS d
        FROM transit_stops s, site WHERE s.mode = ANY(:rapid)
        ORDER BY s.geom <-> site.g LIMIT 1
        """,
        rapid=RAPID,
    )
    if nearest:
        ctx.add(
            "station.nearest_rapid_name",
            "Nearest existing subway or LRT station",
            _station(nearest.name),
            SOURCE_TTC,
        )
        ctx.add(
            "station.nearest_rapid_m",
            "Distance to nearest existing subway or LRT station",
            nearest.d,
            SOURCE_TTC,
            "m",
        )
    r = await ctx.row(
        """
        , w AS (
            SELECT c.population * ST_Area(ST_Intersection(c.geom, site.ring)::geography)
                        / NULLIF(ST_Area(c.geom::geography), 0) AS people,
                   (SELECT ST_Distance(s.geom::geography, ST_PointOnSurface(c.geom)::geography)
                    FROM transit_stops s WHERE s.mode = ANY(:rapid)
                    ORDER BY s.geom <-> ST_PointOnSurface(c.geom) LIMIT 1) AS to_rapid
            FROM census_areas c, site WHERE ST_Intersects(c.geom, site.ring)
        )
        SELECT sum(people) FILTER (WHERE to_rapid IS NULL OR to_rapid > :walk) AS gaining
        FROM w
        """,
        rapid=RAPID,
        walk=WALK_M,
    )
    ctx.add(
        "station.residents_gaining",
        f"Residents within {ctx.radius:g} m who are more than {WALK_M} m from a subway "
        "or LRT station today",
        round(r.gaining or 0, -1),
        f"{SOURCE_CENSUS} + {SOURCE_TTC}",
        "residents",
    )
    transfers = await ctx.row(
        """
        SELECT array(
            SELECT DISTINCT unnest(s.routes) FROM transit_stops s
            WHERE s.mode IN ('bus', 'streetcar')
              AND ST_DWithin(s.geom::geography, site.g::geography, :transfer)
            ORDER BY 1
        ) AS routes
        FROM site
        """,
        transfer=TRANSFER_M,
    )
    ctx.add(
        "station.transfer_routes",
        f"Bus and streetcar routes within {TRANSFER_M} m (connections)",
        transfers.routes if transfers else [],
        SOURCE_TTC,
    )


# ---------------------------------------------------------------- gardens


async def garden(ctx: Context) -> None:
    plots = next((p.params.get("plots") for p, _ in ctx.stack.parts if "plots" in p.params), None)
    if not plots:
        return
    ctx.add("garden.plots", "Garden plots", plots, SOURCE_PROPOSAL, "plots")
    people = ctx.values.get("population")
    if people:
        ctx.add(
            "garden.residents_per_plot",
            f"Residents within {ctx.radius:g} m per garden plot",
            people / plots,
            f"{SOURCE_PROPOSAL} + {SOURCE_CENSUS}",
            "residents",
        )


FACTS_VERSION = 3
"""Bump when a metric's code changes what it computes; cached analyses then rebuild."""

ESTIMATES = ["jobs", "pupils", "beds", "rooms", "childcare_spaces", "parking_spaces", "truck_trips"]
"""Estimate metrics, one per kind in api/data/rates.yaml."""


def _part_floor_area(ctx: Context, part: Part, t: TypeDef) -> float | None:
    """A part's gross floor area: site area × its storeys, or the site for a flat use alone
    (a surface parking lot). None for a rooftop park or a line or point."""
    site_area = ctx.values.get("site_area")
    if not site_area:
        return None
    height = ctx.stack.part_height(part, t)
    if t.render.kind == "extrusion" and height and t.storey_m:
        return site_area * max(1, round(height / t.storey_m))
    if t.render.kind == "flat" and not ctx.stack.mixed:
        return site_area
    return None


def _round_count(n: float) -> float:
    return round(n, -1) if n >= 200 else float(round(n))


def _estimate(kind: str) -> Callable[[Context], Awaitable[None]]:
    """A metric estimating `kind` (jobs, pupils...) from each part's floor area and its
    cited rate in api/data/rates.yaml. Parts without a rate add nothing."""

    async def metric(ctx: Context) -> None:
        table = rates()
        k = table.kinds[kind]
        found = []
        for part, t in ctx.stack.parts:
            rate = table.find(kind, t)
            area = _part_floor_area(ctx, part, t)
            if rate and area:
                found.append((t, rate, table.estimate(kind, rate, area)))
        if not found:
            return
        total = _round_count(sum(n for _, _, n in found))
        rough = any(r.approximate for _, r, _ in found)

        def rule(r: Rate) -> str:
            return f"{r.value:g} {k.rate_unit}"

        if len(found) == 1:
            how = f"floor area ÷ {rule(found[0][1])}"
            if k.per_1000_m2:
                how = f"{rule(found[0][1])} of floor area"
        else:
            how = "; ".join(f"{t.label.lower()}: {rule(r)}" for t, r, _ in found)
        sources = dict.fromkeys(table.sources[r.source].name for _, r, _ in found)
        ctx.values[kind] = total
        ctx.add(
            f"estimate.{kind}",
            f"{k.label}{', rough' if rough else ''} ({how})",
            total,
            f"{SOURCE_PROPOSAL} + {' + '.join(sources)}",
            k.unit,
        )

    return metric


async def event_crowd(ctx: Context) -> None:
    """Seats in a venue, and an event-day crowd against the people who live nearby."""
    seats = sum(p.params.get("capacity", 0) for p, _ in ctx.stack.parts)
    if not seats:
        return
    ctx.add("venue.capacity", "Seats", seats, SOURCE_PROPOSAL, "seats")
    people = ctx.values.get("population")
    if people:
        ctx.add(
            "venue.crowd_vs_residents",
            f"A full house compared with residents within {ctx.radius:g} m",
            seats / people,
            f"{SOURCE_PROPOSAL} + {SOURCE_CENSUS}",
            display=(
                f"{seats / people:.1f}× the residents"
                if seats >= people
                else f"{seats / people * 100:.0f}% of the residents"
            ),
        )


async def age_groups(ctx: Context) -> None:
    within = f"within {ctx.radius:g} m"
    for key, label in (("children", "Children aged 0 to 14"), ("seniors", "Seniors aged 65+")):
        n = ctx.values.get(key)
        if n is not None:
            ctx.add(f"population.{key}", f"{label} {within}", round(n, -1), SOURCE_CENSUS, "people")


async def same_kind(ctx: Context) -> None:
    """Existing places like the one proposed (other libraries, fire stations...)."""
    seen: set[str] = set()
    for _, t in ctx.stack.parts:
        if t.same_kind and t.same_kind.label not in seen:
            seen.add(t.same_kind.label)
            key = "same_kind." + "_".join(t.same_kind.categories)
            await _nearby(ctx, key, t.same_kind.label, t.same_kind.categories)


METRICS: dict[str, Callable[[Context], Awaitable[None]]] = {
    "replaced": replaced,
    "site": site,
    "zoning_fit": zoning_fit,
    "height_context": height_context,
    "transit": transit,
    "parks": parks,
    "schools": schools,
    "groceries": groceries,
    "retail_nearby": retail_nearby,
    "population": population,
    "homes_added": homes_added,
    "floor_area": floor_area,
    "green_space_per_resident": green_space_per_resident,
    "bike_route": bike_route,
    "route": route,
    "transit_along": transit_along,
    "shops_along": shops_along,
    "cycling_network": cycling_network,
    "bike_commuters": bike_commuters,
    "station_access": station_access,
    "garden": garden,
    "age_groups": age_groups,
    "same_kind": same_kind,
    "event_crowd": event_crowd,
    **{kind: _estimate(kind) for kind in ESTIMATES},
}


def _site_name(ctx: Context) -> str | None:
    """What the results call the site: what it replaces, shortened for a big drawn site."""
    fact = next((f for f in ctx.facts if f.id == "replaced.name"), None)
    if fact is None or not isinstance(fact.value, str):
        return None
    names = fact.value.split(", ")
    if len(names) <= 2:
        return fact.value
    # Generated names ("1-storey building") say less than real ones.
    named = [n for n in names if "-storey" not in n and n != "a building"] or names
    return f"{named[0]} and {len(names) - 1} more"


async def build_fact_sheet(conn: AsyncConnection, proposal: ProposalInput) -> FactSheet:
    stack = Stack.of(proposal.parts())
    ctx = Context(conn, proposal, stack)
    wanted = set(stack.impact_metrics)
    # Green space per resident builds on parks and population.
    if "green_space_per_resident" in wanted:
        wanted |= {"parks", "population"}
    # Estimates need the site area; age groups and crowds need the population.
    if wanted & set(ESTIMATES):
        wanted.add("site")
    if wanted & {"age_groups", "event_crowd"}:
        wanted.add("population")
    # Every part's metrics, in the one order dependencies need (METRICS order).
    needed = [name for name in METRICS if name in wanted]
    for name in needed:
        await METRICS[name](ctx)
    names = {f.id: f.display for f in ctx.facts}
    streets = next((f.value for f in ctx.facts if f.id in ("bike.streets", "route.streets")), None)
    along = f"Along {streets[0]}" if isinstance(streets, list) and streets else None
    site_name = _site_name(ctx) or along or names.get("site.neighbourhood") or "Selected site"
    main, main_type = stack.main
    return FactSheet(
        type=main_type.type,
        type_label=stack.label,
        params=main.params,
        parts=[p for p, _ in stack.parts],
        impact_radius_m=stack.impact_radius_m,
        site_name=site_name,
        facts=ctx.facts,
        commitments=ctx.proposal.commitments,
    )
