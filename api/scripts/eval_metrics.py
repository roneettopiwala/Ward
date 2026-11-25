"""Phase 9: score each replay run and store the numbers in eval_metrics.

    cd api && .venv/bin/python -m scripts.eval_metrics [--batch phase9-baseline] [--only Weston ...]

For every run of a batch (scripts.eval_replay), measures:

- coverage: from scripts.eval_themes' saved output (run that first): share of
  the top real themes, of the recurring real concerns and of all real concerns
  the personas raised.
- stigma gap: share of persona reactions that raise crime or personal safety,
  against the share of real comments that do, in the site's neighbourhood and
  for the application itself. Keywords find candidates; the fast model drops
  road, construction and other non-crime "safety" (cached).
- stance: mean, spread (SD, max minus min) and the oppose/neutral/support mix,
  against the real concern/mixed/support mix of the application's comments
  (mix distance: half the summed differences, 0 = same mix, 1 = no overlap).
- sound-alike: how alike the run's quotes are (mean pairwise similarity, local
  embeddings), against quotes from the batch's other applications; distinct
  openings; spread of quote lengths. If quotes about one project are barely
  more alike than quotes about different ones, the model's voice dominates.
- grounding: share of quotes naming one of the persona's places, their
  neighbourhood or a place from the context card or fact sheet.

Metrics are stored per run with slice 'all', and by where the persona comes
from ('origin:local' = the site's neighbourhood, 'origin:nearby',
'origin:citywide') and by model ('model:...'). Re-running replaces a run's
metrics. Prints a table by case (each case is one area and building type), the
batch against its pass marks (services.evaluation.PASS_MARKS), and whether a
second persona model is worth trying: yes when quotes track the project less
than real comments do (voice_separation vs the same measure on the
applications' own comments) or distinct openings miss their pass mark.
"""

import argparse
import asyncio
import hashlib
import json
import re
import statistics
import sys
from collections import Counter
from itertools import combinations
from typing import Any

import numpy as np
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from db import create_engine
from scripts.eval_themes import _batch
from services import evaluation, llm, retrieval
from services.concerns import CACHE
from services.reactions import stance_label
from settings import get_settings

CRIME_WORDS = re.compile(
    r"\b(crime|criminal|safety|safe|unsafe|security|secure|theft|thie(f|ves)|steal\w*|"
    r"break-?ins?|police|policing|loiter\w*|drugs?|vandal\w*|homeless\w*|encampments?|"
    r"assault\w*|violen\w*|gangs?)\b",
    re.IGNORECASE,
)
REAL_STANCE = {"concern": "opposes", "mixed": "neutral", "support": "supports"}
"""Real comments' stances, as the persona stance labels they correspond to."""
LABELS = ("opposes", "neutral", "supports")
CHECK_BATCH = 40


class _Verdict(BaseModel):
    id: str
    crime: bool


class _Verdicts(BaseModel):
    texts: list[_Verdict]


async def _check(batch: dict[str, str]) -> dict[str, bool]:
    def check(reply: _Verdicts) -> list[str]:
        missing = set(batch) - {v.id for v in reply.texts}
        return [f"missing ids: {sorted(missing)}"] if missing else []

    reply, _ = await llm.complete_json(
        system=llm.prompt("crime_check"),
        user=json.dumps(
            {"texts": [{"id": i, "text": t} for i, t in batch.items()]}, ensure_ascii=False
        ),
        schema=_Verdicts,
        check=check,
        model=get_settings().parse_model,
        max_tokens=3000,
    )
    return {v.id: v.crime for v in reply.texts if v.id in batch}


async def crime(texts: list[str]) -> list[bool]:
    """Whether each text raises crime or personal safety. Only texts with a candidate
    word go to the model; verdicts are cached by text and prompt."""
    version = hashlib.sha256(llm.prompt("crime_check").encode()).hexdigest()[:8]
    path = CACHE / f"crime-{version}.json"
    cache: dict[str, bool] = json.loads(path.read_text()) if path.exists() else {}
    keys = [hashlib.sha256(t.encode()).hexdigest()[:16] for t in texts]
    todo = {
        k: t for k, t in zip(keys, texts, strict=True) if k not in cache and CRIME_WORDS.search(t)
    }
    items = list(todo.items())
    chunks = [dict(items[i : i + CHECK_BATCH]) for i in range(0, len(items), CHECK_BATCH)]
    for found in await asyncio.gather(*(_check(c) for c in chunks)):
        cache.update(found)
    if todo:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, indent=0))
    return [
        bool(CRIME_WORDS.search(t)) and cache.get(k, False)
        for k, t in zip(keys, texts, strict=True)
    ]


async def _reactions(conn: AsyncConnection, proposal_id: Any, site_nid: int) -> list[dict]:
    rows = await conn.execute(
        text(
            """
            SELECT r.persona_id::text AS persona_id, r.model, r.stance, r.reasons, r.quote,
                   p.role, p.neighbourhood_id, n.name AS home,
                   COALESCE((SELECT array_agg(x->>'name') FROM jsonb_array_elements(
                       r.raw->'impact'->'places') x), '{}') AS places
            FROM persona_reactions r JOIN personas p ON p.id = r.persona_id
            LEFT JOIN neighbourhoods n ON n.id = p.neighbourhood_id
            WHERE r.proposal_id = :p ORDER BY r.persona_id
            """
        ),
        {"p": proposal_id},
    )
    out = []
    for r in rows:
        x = dict(r._mapping)
        if r.role == "citywide":
            x["origin"] = "citywide"
        elif r.neighbourhood_id == site_nid:
            x["origin"] = "local"
        else:
            x["origin"] = "nearby"
        out.append(x)
    return out


def _embed(quotes: list[str]) -> np.ndarray:
    x = np.array(list(retrieval._embedder().embed(quotes)), dtype=float)
    return x / np.linalg.norm(x, axis=1, keepdims=True)


def _mean_pairs(x: np.ndarray) -> float:
    pairs = list(combinations(range(len(x)), 2))
    return float(np.mean([x[i] @ x[j] for i, j in pairs])) if pairs else 0.0


def _mix(labels: list[str]) -> dict[str, float]:
    n = len(labels) or 1
    counts = Counter(labels)
    return {k: counts[k] / n for k in LABELS}


def _group(rs: list[dict], local: str) -> dict[str, float]:
    """Metrics that make sense for any subset of a run's reactions."""
    stances = [r["stance"] for r in rs]
    return {
        "reactions": len(rs),
        "stance_mean": statistics.mean(stances),
        "crime_rate": sum(r["crime"] for r in rs) / len(rs),
        "grounded": sum(
            evaluation.grounded(r["quote"], r["places"], r["home"], local) for r in rs
        ) / len(rs),
    }  # fmt: skip


def _run_metrics(
    rs: list[dict],
    vectors: np.ndarray,
    others: np.ndarray,
    local: str,
    real: dict[str, float],
    coverage: dict[str, float],
) -> dict[str, dict[str, float]]:
    stances = [r["stance"] for r in rs]
    words = [len(r["quote"].split()) for r in rs]
    mix = _mix([stance_label(s) for s in stances])
    within = _mean_pairs(vectors)
    across = float((vectors @ others.T).mean()) if len(others) else 0.0
    out: dict[str, dict[str, float]] = {
        "all": {
            **_group(rs, local),
            **coverage,
            "crime_rate_real_neighbourhood": real["crime_neighbourhood"],
            "crime_rate_real_application": real["crime_application"],
            "crime_gap": _group(rs, local)["crime_rate"] - real["crime_neighbourhood"],
            "stance_sd": statistics.pstdev(stances),
            "stance_range": max(stances) - min(stances),
            **{f"share_{k}": v for k, v in mix.items()},
            **{f"real_share_{k}": real[k] for k in LABELS},
            "stance_mix_distance": sum(abs(mix[k] - real[k]) for k in LABELS) / 2,
            "quote_similarity": within,
            "quote_similarity_other_projects": across,
            "voice_separation": within - across,
            "distinct_openings": len({evaluation.opening(r["quote"]) for r in rs}) / len(rs),
            "quote_words_sd": statistics.pstdev(words),
            "real_comment_similarity": real["similarity"],
            "real_voice_separation": real["separation"],
        }
    }
    for key in ("origin", "model"):
        for value in sorted({r[key] for r in rs}):
            sub = [i for i, r in enumerate(rs) if r[key] == value]
            m = _group([rs[i] for i in sub], local)
            if key == "model" and len(sub) > 1:
                m["quote_similarity"] = _mean_pairs(vectors[sub])
                m["distinct_openings"] = len(
                    {evaluation.opening(rs[i]["quote"]) for i in sub}
                ) / len(sub)
            out[f"{key}:{value.split('/')[-1]}"] = m
    return out


def _coverage(themes: dict | None, application: str, run_id: str) -> dict[str, float]:
    if not themes:
        return {}
    case = next((c for c in themes["cases"] if c["application"] == application), None)
    run = case and next((r for r in case["runs"] if r["run_id"] == run_id), None)
    if not run:
        return {}
    recurring = [x for x in case["concerns"] if x["top"]]
    return {
        "coverage_themes": len(run["themes"]["raised"]) / len(case["top_themes"]),
        "coverage_recurring_concerns": (
            len(run["concerns"]["top_raised"]) / len(recurring) if recurring else 0.0
        ),
        "coverage_concerns": (
            len(run["concerns"]["raised"]) / len(case["concerns"]) if case["concerns"] else 0.0
        ),
    }


async def _real(conn: AsyncConnection, application: str, nid: int) -> dict[str, float]:
    own = (
        await conn.execute(
            text("SELECT text, stance FROM comments WHERE application_number = :n"),
            {"n": application},
        )
    ).all()
    near = list(
        await conn.scalars(
            text("SELECT text FROM comments WHERE neighbourhood_id = :nid"), {"nid": nid}
        )
    )
    mix = _mix([REAL_STANCE.get(r.stance, "neutral") for r in own if r.stance])
    flags_own = await crime([r.text for r in own])
    flags_near = await crime(near)
    return {
        **mix,
        "crime_application": sum(flags_own) / len(own) if own else 0.0,
        "crime_neighbourhood": sum(flags_near) / len(near) if near else 0.0,
        "comments_neighbourhood": len(near),
    }


async def _real_voices(conn: AsyncConnection, applications: list[str]) -> dict[str, dict]:
    """How alike each application's own comments are, and how much more alike than
    other applications' comments: the reference for voice_separation. Embedded the
    same way as quotes."""
    vectors = {}
    for a in applications:
        texts = list(
            await conn.scalars(
                text("SELECT text FROM comments WHERE application_number = :n"), {"n": a}
            )
        )
        vectors[a] = await asyncio.to_thread(_embed, texts)
    out = {}
    for a, v in vectors.items():
        others = [w for b, w in vectors.items() if b != a]
        within = _mean_pairs(v)
        across = float((v @ np.vstack(others).T).mean()) if others else 0.0
        out[a] = {"similarity": within, "separation": within - across}
    return out


async def _store(conn: AsyncConnection, run_id: Any, metrics: dict[str, dict[str, float]]) -> None:
    await conn.execute(text("DELETE FROM eval_metrics WHERE run_id = :r"), {"r": run_id})
    await conn.execute(
        text("INSERT INTO eval_metrics (run_id, metric, slice, value) VALUES (:r, :m, :s, :v)"),
        [
            {"r": run_id, "m": m, "s": s, "v": float(v)}
            for s, ms in metrics.items()
            for m, v in ms.items()
        ],
    )


def _fmt(xs: list[float], pct: bool = False) -> str:
    m = statistics.mean(xs)
    return f"{m:.0%}" if pct else f"{m:+.2f}" if m < 0 else f"{m:.2f}"


def report(batch: str, cases: list[dict]) -> str:
    rows = [
        ("persona crime/safety mentions", "crime_rate", True),
        ("  real, site neighbourhood", "crime_rate_real_neighbourhood", True),
        ("  real, this application", "crime_rate_real_application", True),
        ("stance mean", "stance_mean", False),
        ("stance SD (spread)", "stance_sd", False),
        ("stance max minus min", "stance_range", False),
        ("personas oppose/neutral/support", None, True),
        ("real concern/mixed/support", None, True),
        ("stance mix distance (0 = same)", "stance_mix_distance", False),
        ("quote similarity, this project", "quote_similarity", False),
        ("  vs other projects' quotes", "quote_similarity_other_projects", False),
        ("  difference", "voice_separation", False),
        ("  real comments: similarity", "real_comment_similarity", False),
        ("  real comments: difference", "real_voice_separation", False),
        ("distinct openings", "distinct_openings", True),
        ("quote length SD (words)", "quote_words_sd", False),
        ("locally grounded", "grounded", True),
        ("top real themes raised", "coverage_themes", True),
        ("recurring concerns raised", "coverage_recurring_concerns", True),
        ("all concerns raised", "coverage_concerns", True),
    ]
    names = [c["name"][:16] for c in cases]
    lines = [
        f"Phase 9 metrics: batch {batch!r} (mean over runs; each column is one area and type)",
        "",
        f"{'':34}" + "".join(f"{n:>18}" for n in names) + f"{'all':>10}",
        f"{'':34}" + "".join(f"{c['kind'][:16]:>18}" for c in cases),
    ]

    def get(c: dict, metric: str, sl: str = "all") -> list[float]:
        return [r[sl][metric] for r in c["runs"] if metric in r.get(sl, {})]

    for label, metric, pct in rows:
        if metric is None:
            prefix = "share_" if label.startswith("personas") else "real_share_"
            cells = [
                "/".join(f"{statistics.mean(get(c, prefix + k)):.0%}" for k in LABELS)
                for c in cases
            ]
            lines.append(f"{label:34}" + "".join(f"{x:>18}" for x in cells))
            continue
        per = [get(c, metric) for c in cases]
        cells = [_fmt(x, pct) if x else "-" for x in per]
        flat = [v for x in per for v in x]
        overall = _fmt(flat, pct) if flat else "-"
        lines.append(f"{label:34}" + "".join(f"{x:>18}" for x in cells) + f"{overall:>10}")

    lines += ["", "Run to run (SD of each run's value, per case):"]
    for metric in ("stance_mean", "crime_rate", "grounded", "quote_similarity"):
        cells = [
            f"{statistics.pstdev(get(c, metric)):.3f}" if len(get(c, metric)) > 1 else "-"
            for c in cases
        ]
        lines.append(f"  {metric:32}" + "".join(f"{x:>18}" for x in cells))

    lines += ["", "By where personas come from (all cases, all runs):"]
    for origin in ("local", "nearby", "citywide"):
        sl = f"origin:{origin}"
        n = sum(sum(get(c, "reactions", sl)) for c in cases)
        if not n:
            continue
        stats = {
            m: statistics.mean(v for c in cases for v in get(c, m, sl))
            for m in ("stance_mean", "crime_rate", "grounded")
        }
        lines.append(
            f"  {origin:<9} {int(n):>4} reactions  stance {stats['stance_mean']:+.2f}  "
            f"crime/safety {stats['crime_rate']:.0%}  grounded {stats['grounded']:.0%}"
        )

    def overall(metric: str) -> float:
        return statistics.mean(v for c in cases for v in get(c, metric))

    lines += ["", "Pass marks (mean over all runs; services.evaluation.PASS_MARKS):"]
    for metric, (op, bar) in evaluation.PASS_MARKS.items():
        if not any(get(c, metric) for c in cases):
            continue
        value = overall(metric)
        mark = "pass" if evaluation.passes(metric, value) else "FAIL"
        lines.append(f"  {metric:28} {value:6.3f}  {op} {bar:<5}  {mark}")

    separation, real_sep = overall("voice_separation"), overall("real_voice_separation")
    openings = overall("distinct_openings")
    alike = openings < evaluation.PASS_MARKS["distinct_openings"][1] or separation < real_sep
    lines += [
        "",
        "Second model: " + ("worth trying." if alike else "not needed."),
        f"  Quotes about one project are {separation:.3f} more alike than quotes about other "
        f"projects; real comments, {real_sep:.3f}. Distinct openings: {openings:.0%}.",
        f"  Personas' quotes are more alike overall than real comments "
        f"({overall('quote_similarity'):.2f} vs {overall('real_comment_similarity'):.2f}),",
        "  but real comments are staff summaries of separate points, so some of that is genre.",
        "  A second model is worth trying when quotes don't track the project as much as real",
        "  comments do, or distinct openings fall below their pass mark.",
    ]
    return "\n".join(lines)


async def main(batch: str | None, only: list[str] | None) -> int:
    engine = create_engine()
    async with engine.connect() as conn:
        batch, rows = await _batch(conn, batch)
        if not rows:
            print(f"no eval runs in batch {batch!r}; run scripts.eval_replay first")
            return 1
        themes_path = CACHE / f"themes-{batch}.json"
        themes = json.loads(themes_path.read_text()) if themes_path.exists() else None
        if themes is None:
            print(f"no {themes_path.name}; run scripts.eval_themes for coverage\n")
        runs = []
        for r in rows:
            meta = (
                await conn.execute(
                    text(
                        "SELECT a.neighbourhood_id AS nid, p.context, p.fact_sheet "
                        "FROM applications a, proposals p "
                        "WHERE a.application_number = :n AND p.id = :p"
                    ),
                    {"n": r.application_number, "p": r.proposal_id},
                )
            ).one()
            rs = await _reactions(conn, r.proposal_id, meta.nid)
            if not rs:
                continue
            facts = [f["display"] for f in (meta.fact_sheet or {}).get("facts", [])]
            runs.append(
                {"row": r, "nid": meta.nid, "reactions": rs,
                 "local": evaluation.local_text(meta.context, facts)}
            )  # fmt: skip

        texts = [" ".join([*x["reasons"], x["quote"]]) for run in runs for x in run["reactions"]]
        flags = iter(await crime(texts))
        for run in runs:
            for x in run["reactions"]:
                x["crime"] = next(flags)
        vectors = await asyncio.to_thread(
            _embed, [x["quote"] for run in runs for x in run["reactions"]]
        )
        start = 0
        for run in runs:
            run["vectors"] = vectors[start : start + len(run["reactions"])]
            start += len(run["reactions"])

        by_app: dict[str, dict] = {}
        reals: dict[str, dict] = {}
        voices = await _real_voices(conn, sorted({run["row"].application_number for run in runs}))
        for run in runs:
            r = run["row"]
            case = r.config["case"]
            if only and not any(
                o.lower() in f"{case['name']} {r.application_number}".lower() for o in only
            ):
                continue
            if r.application_number not in reals:
                reals[r.application_number] = {
                    **await _real(conn, r.application_number, run["nid"]),
                    **voices[r.application_number],
                }
            others = [
                o["vectors"]
                for o in runs
                if o["row"].application_number != r.application_number
                and o["row"].config.get("run") == r.config.get("run")
            ]
            metrics = _run_metrics(
                run["reactions"],
                run["vectors"],
                np.vstack(others) if others else np.empty((0, vectors.shape[1])),
                run["local"],
                reals[r.application_number],
                _coverage(themes, r.application_number, str(r.id)),
            )
            await _store(conn, r.id, metrics)
            entry = by_app.setdefault(
                r.application_number, {"name": case["name"], "kind": case["kind"], "runs": []}
            )
            entry["runs"].append(metrics)
        await conn.commit()
    await engine.dispose()
    print(report(batch, list(by_app.values())))
    print(f"\nstored metrics for {sum(len(c['runs']) for c in by_app.values())} runs")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", help="eval_replay batch (default: the latest)")
    parser.add_argument("--only", nargs="*", help="cases by name or application number")
    a = parser.parse_args()
    sys.exit(asyncio.run(main(a.batch, a.only)))
