"""Finer concerns than the shared theme list, for the Phase 9 eval.

Comments are grouped by their main (first) theme, then within it by their
embeddings (Ward linkage, about sqrt(n) groups per theme, over every tagged
comment so groups don't depend on which applications are evaluated), and a fast
model names each group: "parking overflow onto nearby residential streets".

An application's concerns are the groups its own comments fall into. Each is
named again from just those comments, since a citywide group's name describes
most of its members, not necessarily this application's ("medical waste left
outdoors" sits in a group about garbage storage). Names are cached on disk.

Matching asks the same model which of an application's concerns a replay's
persona reactions raised; embeddings alone miss paraphrases ("I already circle
the block to park"). An embedding similarity is kept beside each match as a
cross-check.
"""

import asyncio
import hashlib
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from services import llm, retrieval
from settings import get_settings

CACHE = Path(__file__).resolve().parent.parent / ".cache" / "eval"
SAMPLES = 8
"""Comments shown per citywide group when naming it: the ones nearest its centre."""
SAMPLE_CHARS = 300
VERSION = 2
MATCH_MODEL: str | None = None
"""The judge for matching; None means the reaction model (Sonnet). The fast model
was too lenient, crediting reactions that never made the point."""
"""Bump when the grouping changes, so cached groups are rebuilt."""


class Concern(BaseModel):
    """A citywide group of similar comments sharing a main theme."""

    id: str
    """E.g. "traffic_and_parking/4"."""
    theme: str
    label: str
    substantive: bool
    comments: list[str]


class Local(BaseModel):
    """One of an application's concerns: a group, named from its own comments in it."""

    id: str
    """The group's id."""
    theme: str
    label: str
    group_label: str
    """The citywide group's name."""
    comments: list[str]
    """The application's comments in it."""


class Comment(BaseModel):
    id: str
    text: str
    themes: list[str]
    vector: list[float]


async def _comments(conn: AsyncConnection) -> list[Comment]:
    rows = await conn.execute(
        text(
            "SELECT id, text, themes, embedding::text AS v FROM comments "
            "WHERE themes IS NOT NULL AND cardinality(themes) > 0 AND embedding_model = :m "
            "ORDER BY id"
        ),
        {"m": retrieval.MODEL},
    )
    return [Comment(id=r.id, text=r.text, themes=r.themes, vector=json.loads(r.v)) for r in rows]


def _unit(vectors: list[list[float]]) -> np.ndarray:
    x = np.array(vectors, dtype=float)
    return x / np.linalg.norm(x, axis=1, keepdims=True)


def group(comments: list[Comment]) -> dict[str, list[list[Comment]]]:
    """Comments by main theme, each theme's split into about sqrt(n) groups. Deterministic."""
    from sklearn.cluster import AgglomerativeClustering

    out: dict[str, list[list[Comment]]] = {}
    for theme in sorted({c.themes[0] for c in comments}):
        members = [c for c in comments if c.themes[0] == theme]
        k = math.ceil(math.sqrt(len(members)))
        if k < 2:
            out[theme] = [members]
            continue
        labels = AgglomerativeClustering(n_clusters=k, linkage="ward").fit_predict(
            _unit([c.vector for c in members])
        )
        groups = [[c for c, lab in zip(members, labels, strict=True) if lab == g] for g in range(k)]
        # Largest first, so ids read in order of how often a point came up.
        out[theme] = sorted(groups, key=lambda g: (-len(g), g[0].id))
    return out


def _samples(members: list[Comment]) -> list[str]:
    x = _unit([c.vector for c in members])
    centre = x.mean(axis=0)
    nearest = np.argsort(-(x @ centre))[:SAMPLES]
    return [members[i].text[:SAMPLE_CHARS] for i in nearest]


class _Named(BaseModel):
    id: str
    label: str = Field(min_length=3, max_length=120)
    substantive: bool


class _Names(BaseModel):
    groups: list[_Named]


async def _label(groups: dict[str, tuple[str, list[str]]]) -> dict[str, _Named]:
    """Names for groups given as id -> (theme, sample comment texts)."""
    ids = set(groups)
    payload = {
        "groups": [
            {"id": i, "theme": theme.replace("_", " "), "comments": texts}
            for i, (theme, texts) in groups.items()
        ]
    }

    def check(reply: _Names) -> list[str]:
        got = {g.id for g in reply.groups}
        out = []
        if missing := ids - got:
            out.append(f"missing groups: {sorted(missing)}")
        if extra := got - ids:
            out.append(f"unknown groups: {sorted(extra)}")
        return out

    reply, _ = await llm.complete_json(
        system=llm.prompt("concern_label"),
        user=json.dumps(payload, ensure_ascii=False, indent=1),
        schema=_Names,
        check=check,
        model=get_settings().parse_model,
        max_tokens=4000,
    )
    return {g.id: g for g in reply.groups}


async def _name(theme: str, groups: list[list[Comment]]) -> list[Concern]:
    ids = [f"{theme}/{i}" for i in range(len(groups))]
    named = await _label({i: (theme, _samples(g)) for i, g in zip(ids, groups, strict=True)})
    return [
        Concern(
            id=i,
            theme=theme,
            label=named[i].label,
            substantive=named[i].substantive,
            comments=[c.id for c in g],
        )
        for i, g in zip(ids, groups, strict=True)
    ]


def _fingerprint(comments: list[Comment]) -> str:
    digest = hashlib.sha256(f"{VERSION}:{retrieval.MODEL}".encode())
    for c in comments:
        digest.update(f"{c.id}|{','.join(c.themes)}\n".encode())
    return digest.hexdigest()[:16]


async def build(conn: AsyncConnection, rebuild: bool = False) -> list[Concern]:
    """Every theme's named groups, from the cache when the comments haven't changed."""
    comments = await _comments(conn)
    path = CACHE / f"concerns-{_fingerprint(comments)}.json"
    if path.exists() and not rebuild:
        return [Concern.model_validate(c) for c in json.loads(path.read_text())]
    grouped = group(comments)
    named = await asyncio.gather(*(_name(t, gs) for t, gs in grouped.items()))
    concerns = [c for theme in named for c in theme]
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([c.model_dump() for c in concerns], indent=1))
    return concerns


async def for_application(
    concerns: list[Concern], own: dict[str, str], rebuild: bool = False
) -> list[Local]:
    """The application's substantive concerns, most comments first. `own` maps its
    comment ids to their text."""
    hits = [(c, sorted(set(own) & set(c.comments))) for c in concerns]
    hit = sorted([(c, ids) for c, ids in hits if ids], key=lambda ci: (-len(ci[1]), ci[0].id))
    if not hit:
        return []
    digest = hashlib.sha256(
        json.dumps([VERSION, [[c.id, ids] for c, ids in hit]]).encode()
    ).hexdigest()[:16]
    path = CACHE / "local" / f"{digest}.json"
    if path.exists() and not rebuild:
        return [Local.model_validate(x) for x in json.loads(path.read_text())]
    named = await _label({c.id: (c.theme, [own[i][:SAMPLE_CHARS] for i in ids]) for c, ids in hit})
    out = [
        Local(id=c.id, theme=c.theme, label=named[c.id].label, group_label=c.label, comments=ids)
        for c, ids in hit
        if named[c.id].substantive
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([x.model_dump() for x in out], indent=1))
    return out


class _Match(BaseModel):
    point: str
    reactions: list[str]


class _Matches(BaseModel):
    matches: list[_Match]


class Match(BaseModel):
    concern: str
    personas: list[str]
    """Ids of personas whose reaction raised it."""
    similarity: float
    """Highest similarity between a reaction and the application's comments in this
    concern (local embeddings): the cross-check."""


async def match(
    concerns: list[tuple[Local, list[dict[str, Any]]]], reactions: list[dict[str, Any]]
) -> list[Match]:
    """Which concerns the reactions raised. `concerns` pairs each concern with the
    application's own comments in it ({id, text, vector}); `reactions` are
    {persona_id, reasons, quote}."""
    points = {f"c{i}": c for i, (c, _) in enumerate(concerns, 1)}
    people = {f"r{i}": r for i, r in enumerate(reactions, 1)}
    payload = {
        "points": [
            {"id": pid, "label": c.label, "examples": [o["text"][:SAMPLE_CHARS] for o in own]}
            for pid, (c, own) in zip(points, concerns, strict=True)
        ],
        "reactions": [
            {"id": rid, "reasons": r["reasons"], "quote": r["quote"]} for rid, r in people.items()
        ],
    }

    def check(reply: _Matches) -> list[str]:
        bad = [m.point for m in reply.matches if m.point not in points]
        bad += [r for m in reply.matches for r in m.reactions if r not in people]
        return [f"unknown ids: {sorted(set(bad))}"] if bad else []

    reply, _ = await llm.complete_json(
        system=llm.prompt("concern_match"),
        user=json.dumps(payload, ensure_ascii=False, indent=1),
        schema=_Matches,
        check=check,
        model=MATCH_MODEL or get_settings().reaction_model,
        max_tokens=3000,
    )
    raised: dict[str, set[str]] = {}
    for m in reply.matches:
        raised.setdefault(m.point, set()).update(people[r]["persona_id"] for r in m.reactions)

    texts = [" ".join([*r["reasons"], r["quote"]]) for r in reactions]
    said = _unit(await asyncio.to_thread(_embed, texts))
    out = []
    for pid, (c, own) in zip(points, concerns, strict=True):
        sims = said @ _unit([o["vector"] for o in own]).T
        out.append(
            Match(
                concern=c.id,
                personas=sorted(raised.get(pid, set())),
                similarity=round(float(sims.max()), 3),
            )
        )
    return out


def _embed(texts: list[str]) -> list[list[float]]:
    # Reactions are queries against stored comment passages, as in retrieval.
    vectors = retrieval._embedder().embed([retrieval.QUERY_PREFIX + t for t in texts])
    return [list(v) for v in vectors]
