"""Phase 9: did the personas raise what real residents raised?

    cd api && .venv/bin/python -m scripts.eval_themes [--batch phase9-baseline]
        [--only Weston ...] [--rebuild]

For each replayed application (scripts.eval_replay), compares its own comments
(planning staff's summaries of what residents raised) with each run's persona
reactions, two ways:

- themes: the shared theme list. A real theme is one of the application's top
  TOP_THEMES (ties included); personas raised it when at least MIN_PERSONAS of
  them tagged it. Also lists themes many personas raised that no real comment did.
- concerns: finer points (services.concerns), e.g. "parking overflow onto
  nearby residential streets". A concern counts as raised when at least one
  persona made the point, as judged by a fast model; the best embedding
  similarity is shown beside it as a cross-check. Most concerns rest on one
  comment, so recurring ones (RECURRING comments or more) are counted apart.

Prints a report and saves it as JSON in api/.cache/eval/. Uses the fast model:
once per theme to name concern groups (cached), then once per run (cached).
"""

import argparse
import asyncio
import hashlib
import json
import statistics
import sys
from collections import Counter
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from db import create_engine
from services import concerns as concerns_
from services.concerns import CACHE, Concern, Local, Match

TOP_THEMES = 3
MIN_PERSONAS = 2
"""Personas (of about 15) who must tag a theme for the group to have raised it."""
EXTRA_SHARE = 0.2
"""A theme this share of personas raised, absent from the real comments, is listed."""
RECURRING = 2
"""A concern this many of the application's comments make is a recurring one."""


def top(counts: Counter[str], n: int) -> list[str]:
    """The n most common, plus any tied with the n-th."""
    ranked = counts.most_common()
    if len(ranked) <= n:
        return [k for k, _ in ranked]
    cutoff = ranked[n - 1][1]
    return [k for k, v in ranked if v >= cutoff]


async def _batch(conn: AsyncConnection, batch: str | None) -> tuple[str, list[Any]]:
    if batch is None:
        batch = await conn.scalar(
            text("SELECT config->>'batch' FROM eval_runs ORDER BY created_at DESC LIMIT 1")
        )
    rows = (
        await conn.execute(
            text(
                "SELECT id, application_number, proposal_id, config FROM eval_runs "
                "WHERE config->>'batch' = :b ORDER BY created_at"
            ),
            {"b": batch},
        )
    ).all()
    return batch or "", rows


async def _real(conn: AsyncConnection, application: str) -> list[dict[str, Any]]:
    rows = await conn.execute(
        text(
            "SELECT id, text, themes, stance, embedding::text AS v FROM comments "
            "WHERE application_number = :n AND themes IS NOT NULL ORDER BY id"
        ),
        {"n": application},
    )
    return [
        {"id": r.id, "text": r.text, "themes": r.themes, "stance": r.stance,
         "vector": json.loads(r.v) if r.v else None}
        for r in rows
    ]  # fmt: skip


async def _reactions(conn: AsyncConnection, proposal_id: Any) -> list[dict[str, Any]]:
    rows = await conn.execute(
        text(
            "SELECT persona_id::text AS persona_id, stance, reasons, quote, "
            "raw->'output'->'themes' AS themes FROM persona_reactions "
            "WHERE proposal_id = :p ORDER BY persona_id"
        ),
        {"p": proposal_id},
    )
    return [dict(r._mapping) for r in rows]


async def _matches(
    proposal_id: Any,
    picked: list[tuple[Local, list[dict[str, Any]]]],
    reactions: list[dict[str, Any]],
) -> list[Match]:
    key = hashlib.sha256(
        json.dumps([str(proposal_id), [(c.id, c.label) for c, _ in picked]]).encode()
    ).hexdigest()[:16]
    path = CACHE / "matches" / f"{key}.json"
    if path.exists():
        return [Match.model_validate(m) for m in json.loads(path.read_text())]
    found = await concerns_.match(picked, reactions)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([m.model_dump() for m in found], indent=1))
    return found


def _theme_run(real: Counter[str], wanted: list[str], reactions: list[dict]) -> dict[str, Any]:
    tagged = Counter(t for r in reactions for t in (r["themes"] or []))
    raised = [t for t in wanted if tagged[t] >= MIN_PERSONAS]
    extra = [
        t for t, n in tagged.most_common() if t not in real and n >= EXTRA_SHARE * len(reactions)
    ]
    return {
        "reactions": len(reactions),
        "persona_themes": dict(tagged.most_common()),
        "raised": raised,
        "missed": [t for t in wanted if t not in raised],
        "extra": extra,
    }


async def _case(
    conn: AsyncConnection,
    application: str,
    runs: list[Any],
    all_concerns: list[Concern],
    rebuild: bool,
) -> dict[str, Any]:
    case = runs[0].config["case"]
    real = await _real(conn, application)
    counts = Counter(t for c in real for t in c["themes"])
    wanted = top(counts, TOP_THEMES)
    own = {c["id"]: c for c in real}
    mine = await concerns_.for_application(
        all_concerns, {i: c["text"] for i, c in own.items()}, rebuild
    )
    top_ids = [c.id for c in mine if len(c.comments) >= RECURRING]
    picked = [(c, [own[i] for i in c.comments]) for c in mine]
    out_runs = []
    for run in runs:
        reactions = await _reactions(conn, run.proposal_id)
        themes = _theme_run(counts, wanted, reactions)
        matches = await _matches(run.proposal_id, picked, reactions)
        raised = [m.concern for m in matches if m.personas]
        out_runs.append(
            {
                "run_id": str(run.id),
                "run": run.config.get("run"),
                "themes": themes,
                "concerns": {
                    "raised": raised,
                    "top_raised": [i for i in top_ids if i in raised],
                    "matches": [m.model_dump() for m in matches],
                },
            }
        )
    return {
        "application": application,
        "name": case["name"],
        "area": case["area"],
        "kind": case["kind"],
        "comments": len(real),
        "real_themes": dict(counts.most_common()),
        "top_themes": wanted,
        "concerns": [
            {
                "id": c.id,
                "label": c.label,
                "group": c.group_label,
                "comments": len(c.comments),
                "top": c.id in top_ids,
            }
            for c in mine
        ],
        "runs": out_runs,
    }


def _mean(xs: list[float]) -> float:
    return statistics.mean(xs) if xs else 0.0


def report(batch: str, cases: list[dict[str, Any]]) -> str:
    lines = [f"Phase 9 themes: batch {batch!r}", ""]
    sums = Counter()
    sims: dict[bool, list[float]] = {True: [], False: []}
    for c in cases:
        n_runs = len(c["runs"])
        lines += [
            f"## {c['name']} ({c['area']}, {c['kind']}), {c['comments']} comments, {n_runs} runs",
            "  real themes: "
            + ", ".join(f"{t} {n}" for t, n in list(c["real_themes"].items())[:6]),
        ]
        per_run = [len(r["themes"]["raised"]) for r in c["runs"]]
        lines.append(
            f"  top {len(c['top_themes'])} real themes raised: "
            + ", ".join(f"{n}/{len(c['top_themes'])}" for n in per_run)
        )
        for t in c["top_themes"]:
            got = [r["themes"]["persona_themes"].get(t, 0) for r in c["runs"]]
            lines.append(f"    {t:<24} personas tagging it per run: {got}")
        extra = Counter(t for r in c["runs"] for t in r["themes"]["extra"])
        if extra:
            lines.append(
                "  raised by personas, not by residents: "
                + ", ".join(f"{t} ({n}/{n_runs} runs)" for t, n in extra.most_common())
            )
        tops = [x for x in c["concerns"] if x["top"]]
        lines.append(
            f"  concerns: {len(c['concerns'])} real; raised per run: "
            + ", ".join(f"{len(r['concerns']['raised'])}/{len(c['concerns'])}" for r in c["runs"])
            + f"; recurring ({len(tops)}) raised: "
            + ", ".join(f"{len(r['concerns']['top_raised'])}/{len(tops)}" for r in c["runs"])
        )
        by_id = {
            m["concern"]: m for r in c["runs"] for m in r["concerns"]["matches"]
        }  # last run, for the listing
        for x in c["concerns"]:
            hits = [
                len(m["personas"])
                for r in c["runs"]
                for m in r["concerns"]["matches"]
                if m["concern"] == x["id"]
            ]
            mark = "*" if x["top"] else " "
            lines.append(
                f"   {mark}{x['label'][:58]:<58} {x['comments']:>2} comments  "
                f"personas per run: {hits}  sim {by_id[x['id']]['similarity']:.2f}"
            )
        for r in c["runs"]:
            for m in r["concerns"]["matches"]:
                sims[bool(m["personas"])].append(m["similarity"])
        sums["themes"] += len(c["top_themes"])
        sums["themes_raised"] += _mean(per_run)
        sums["concerns"] += len(c["concerns"])
        sums["concerns_raised"] += _mean([len(r["concerns"]["raised"]) for r in c["runs"]])
        sums["top_concerns"] += len(tops)
        sums["top_raised"] += _mean([len(r["concerns"]["top_raised"]) for r in c["runs"]])
        lines.append("")
    lines += [
        "## All cases (mean over runs)",
        f"  top real themes raised:   {sums['themes_raised']:.1f} of {sums['themes']}",
        f"  recurring real concerns raised: {sums['top_raised']:.1f} of {sums['top_concerns']}",
        f"  all real concerns raised: {sums['concerns_raised']:.1f} of {sums['concerns']}",
        f"  cross-check, best embedding similarity: {_mean(sims[True]):.3f} where the model "
        f"found a match, {_mean(sims[False]):.3f} where it didn't",
        f"  (* = recurring: {RECURRING}+ of the application's comments)",
    ]
    return "\n".join(lines)


async def main(batch: str | None, only: list[str] | None, rebuild: bool) -> int:
    engine = create_engine()
    async with engine.connect() as conn:
        batch, rows = await _batch(conn, batch)
        if not rows:
            print(f"no eval runs in batch {batch!r}; run scripts.eval_replay first")
            return 1
        all_concerns = await concerns_.build(conn, rebuild)
        by_app: dict[str, list[Any]] = {}
        for r in rows:
            by_app.setdefault(r.application_number, []).append(r)
        cases = []
        for application, runs in by_app.items():
            name = runs[0].config["case"]["name"]
            if only and not any(o.lower() in f"{name} {application}".lower() for o in only):
                continue
            cases.append(await _case(conn, application, runs, all_concerns, rebuild))
    await engine.dispose()
    print(report(batch, cases))
    out = CACHE / f"themes-{batch}.json"
    out.write_text(json.dumps({"batch": batch, "cases": cases}, indent=1))
    print(f"\nsaved {out}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", help="eval_replay batch (default: the latest)")
    parser.add_argument("--only", nargs="*", help="cases by name or application number")
    parser.add_argument("--rebuild", action="store_true", help="regroup and rename concerns")
    a = parser.parse_args()
    sys.exit(asyncio.run(main(a.batch, a.only, a.rebuild)))
