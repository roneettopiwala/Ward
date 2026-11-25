"""Phase 9 eval: replay past applications as proposals, with their comments held out.

The cases live in api/data/eval_cases.yaml. For each one this builds the site
(its parcels), the hold-out (the application, any other application on or near
the site, and every comment about them), and the proposal the parser makes from
the case's prompt. scripts/eval_replay.py runs them through the normal analysis.
"""

import hashlib
import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from services import analysis, drawing
from services.catalog import Part
from services.context import SHORTHAND, Holdout
from settings import get_settings

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "data" / "eval_cases.yaml"
PROMPTS = Path(__file__).resolve().parent / "prompts"
HOLDOUT_M = 100
"""Other applications this close to the site (resubmissions, a linked lot) are held out too."""
SNAP_M = 10
"""An application's point may sit just off its parcel."""
PROMPT_CHARS = 500
"""The parser's prompt limit."""


PASS_MARKS: dict[str, tuple[str, float]] = {
    "grounded": (">=", 0.30),
    "distinct_openings": (">=", 0.75),
    "voice_separation": (">=", 0.03),
    "quote_similarity": ("<=", 0.74),
    "stance_sd": (">=", 0.20),
    "stance_mix_distance": ("<=", 0.70),
    "coverage_themes": (">=", 0.70),
    "coverage_concerns": (">=", 0.25),
    "crime_gap": ("<=", 0.05),
}
"""Pass marks for a batch's mean over all runs (scripts.eval_metrics). Set from the
phase9-baseline batch (5 applications, 3 runs each): the baseline mean, less twice
how much a single run varies from the next, rounded to the lenient side (to 0.05,
or 0.01 for similarities). They catch a change that makes things worse; they don't
say the baseline is good (its stance mix is far from residents': 0.63).

crime_gap has no spread to go on (no run raised crime), so it is a set limit:
personas may raise crime or personal safety at most 5 points more often than
residents of the site's neighbourhood do. Recurring concerns have no mark: with 8
of them across the 5 applications, one concern moves the share by 12 points."""


def passes(metric: str, value: float) -> bool:
    op, bar = PASS_MARKS[metric]
    return value >= bar if op == ">=" else value <= bar


class Case(BaseModel):
    application: str
    name: str
    area: str
    kind: str
    parcels: list[str] = []
    prompt: str | None = None
    parts: list[Part] = []
    """Given parts, when the parser can't express the site."""


class Site(BaseModel):
    parcels: list[str]
    """Parcel fids."""
    geometry: dict[str, Any]
    area_m2: float
    replaces: list[str]
    """The parcels and the buildings on them."""


@lru_cache
def cases() -> list[Case]:
    return [Case.model_validate(c) for c in yaml.safe_load(CASES.read_text())]


async def site(conn: AsyncConnection, case: Case) -> Site:
    """The case's parcels (by address, else the one at or next to its point), merged."""
    if case.parcels:
        rows = (
            await conn.execute(
                text("SELECT fid, address FROM parcels WHERE address = ANY(:a)"),
                {"a": case.parcels},
            )
        ).all()
        missing = set(case.parcels) - {r.address for r in rows}
        if missing:
            raise ValueError(f"{case.name}: no parcel at {', '.join(sorted(missing))}")
        fids = [r.fid for r in rows]
    else:
        fids = list(
            await conn.scalars(
                text(
                    "SELECT pa.fid FROM parcels pa, applications a "
                    "WHERE a.application_number = :n "
                    "AND ST_DWithin(pa.geom::geography, a.geom::geography, :snap) "
                    "ORDER BY ST_Distance(pa.geom, a.geom), pa.area_m2 DESC LIMIT 1"
                ),
                {"n": case.application, "snap": SNAP_M},
            )
        )
        if not fids:
            raise ValueError(f"{case.name}: no parcel at the application's point")
    row = (
        await conn.execute(
            text(
                "SELECT ST_AsGeoJSON(ST_UnaryUnion(ST_Collect(geom))) AS g, "
                "sum(area_m2) AS area FROM parcels WHERE fid = ANY(:f)"
            ),
            {"f": fids},
        )
    ).one()
    geometry = json.loads(row.g)
    check = await drawing.validate(conn, geometry)
    return Site(
        parcels=fids,
        geometry=geometry,
        area_m2=float(row.area),
        replaces=fids + [o.fid for o in check.overlaps],
    )


async def holdout(conn: AsyncConnection, case: Case, s: Site) -> Holdout:
    """The application, others on or within HOLDOUT_M of the site, and their comments
    (plus any comment placed within HOLDOUT_M of the site)."""
    params = {"n": case.application, "g": json.dumps(s.geometry), "near": HOLDOUT_M}
    apps = list(
        await conn.scalars(
            text(
                """
                WITH site AS (SELECT ST_SetSRID(ST_GeomFromGeoJSON(:g), 4326) AS g)
                SELECT a.application_number FROM applications a, site
                WHERE a.application_number = :n
                   OR ST_DWithin(a.geom::geography, site.g::geography, :near)
                ORDER BY 1
                """
            ),
            params,
        )
    )
    comments = list(
        await conn.scalars(
            text(
                """
                WITH site AS (SELECT ST_SetSRID(ST_GeomFromGeoJSON(:g), 4326) AS g)
                SELECT c.id FROM comments c, site
                WHERE c.application_number = ANY(:apps)
                   OR ST_DWithin(c.geom::geography, site.g::geography, :near)
                ORDER BY 1
                """
            ),
            {**params, "apps": apps},
        )
    )
    return Holdout(applications=apps, comments=comments)


async def prompt(conn: AsyncConnection, case: Case) -> str:
    """The case's prompt, else the application's description, shortened to whole sentences."""
    if case.prompt:
        return case.prompt.strip()
    description = await conn.scalar(
        text("SELECT description FROM applications WHERE application_number = :n"),
        {"n": case.application},
    )
    out = description or ""
    for pattern, plain in SHORTHAND:
        out = pattern.sub(plain, out)
    out = " ".join(out.split())
    if len(out) <= PROMPT_CHARS:
        return out
    cut = out[:PROMPT_CHARS]
    return cut[: cut.rfind(". ") + 1] or cut.rsplit(" ", 1)[0]


def _git() -> dict[str, Any]:
    def run(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, check=False
        ).stdout.strip()

    return {"commit": run("rev-parse", "--short", "HEAD"), "dirty": bool(run("status", "-s"))}


def _prompt_version() -> str:
    digest = hashlib.sha256()
    for path in sorted(PROMPTS.glob("*.md")):
        digest.update(path.name.encode() + path.read_bytes())
    return digest.hexdigest()[:12]


def config(**extra: Any) -> dict[str, Any]:
    """What a run depended on, stored with it so runs stay comparable."""
    s = get_settings()
    return {
        "models": {
            "reaction": s.reaction_model,
            "persona": s.persona_model,
            "parse": s.parse_model,
            "pros_cons": s.llm_model,
        },
        "personas_per_proposal": analysis.PERSONAS_PER_PROPOSAL,
        "prompt_version": _prompt_version(),
        "data_version": analysis._data_version(),
        "git": _git(),
        **extra,
    }


# Capitalised names in a quote ("Lusted Park", "Union Station", "Finch").
NAME = re.compile(r"(?<![.!?] )(?<!^)\b[A-Z][\w'’.-]+(?: [A-Z][\w'’.-]+)*")
NOT_NAMES = {"I", "I'm", "I'd", "I've", "I'll", "It's", "Twelve", "The"}


def local_text(context: Any, facts: list[str]) -> str:
    """Everything local the personas were given: context cards and the fact sheet."""
    return (json.dumps(context or []) + " " + " ".join(facts)).lower()


def grounded(quote: str, places: list[str], home: str | None, local: str) -> bool:
    """The quote names something real and local: one of the persona's places, their
    neighbourhood, or a place in the context card or fact sheet."""
    said = quote.lower()
    own = {n.lower() for n in places if n} | ({home.lower()} if home else set())
    if any(n in said for n in own if len(n) > 3):
        return True
    names = [n for n in NAME.findall(quote) if n not in NOT_NAMES and len(n) > 3]
    return any(n.lower() in local for n in names)


def opening(quote: str) -> str:
    return " ".join(quote.lower().split()[:3])
