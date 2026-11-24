"""Run the parser test set: does each prompt become the right class and subtype?

    cd api && .venv/bin/python -m scripts.parse_check [--only library,arena]

Cases are in api/data/parse_cases.yaml. Each prompt goes through the real
parser (one Haiku call, sometimes a retry), so a full run costs a few cents.
Prints one line per case and exits non-zero if any fail.
"""

import argparse
import asyncio
import logging
import sys
from collections import Counter
from pathlib import Path

import yaml

from services.catalog import Part, catalog
from services.parse import ParseRequest, parse

CASES = Path(__file__).resolve().parent.parent / "data" / "parse_cases.yaml"
PARALLEL = 5


def _matches(part: Part, expected: str) -> bool:
    """`expected` is class/subtype, class/* or class/free, with | between alternatives."""
    for option in expected.split("|"):
        cls, _, sub = option.strip().partition("/")
        if part.type != cls:
            continue
        listed = part.subtype in catalog()[cls].subtypes
        if sub == "*" or (sub == "free" and not listed) or part.subtype == sub:
            return True
    return False


def _paired(parts: list[Part], expected: list[str]) -> bool:
    """Every part matches a different expected entry (order doesn't matter)."""
    if len(parts) != len(expected):
        return False
    left = list(expected)
    for part in parts:
        hit = next((e for e in left if _matches(part, e)), None)
        if hit is None:
            return False
        left.remove(hit)
    return True


def _show(parts: list[Part]) -> str:
    return " + ".join(f"{p.type}/{p.subtype}" for p in parts) or "-"


async def _one(case: dict, gate: asyncio.Semaphore) -> tuple[bool, str]:
    async with gate:
        try:
            result = await parse(
                ParseRequest(prompt=case["prompt"], geometry_type=case.get("shape", "Polygon"))
            )
        except Exception as e:  # report and carry on with the other cases
            return False, f"error: {e}"
    if case.get("clarify"):
        ok = bool(result.clarification) and not result.parts
        got = f"clarification: {result.clarification}" if result.clarification else ""
        return ok, got or _show(result.parts)
    ok = _paired(result.parts, case["expect"])
    got = _show(result.parts) if result.parts else f"clarification: {result.clarification}"
    return ok, got


async def main(only: list[str] | None) -> int:
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("LiteLLM").setLevel(logging.WARNING)
    cases = yaml.safe_load(CASES.read_text())
    if only:
        cases = [c for c in cases if any(o.lower() in c["prompt"].lower() for o in only)]
    gate = asyncio.Semaphore(PARALLEL)
    results = await asyncio.gather(*(_one(c, gate) for c in cases))
    width = max(len(c["prompt"]) for c in cases)
    for case, (ok, got) in zip(cases, results, strict=True):
        want = "clarification" if case.get("clarify") else " + ".join(case["expect"])
        line = f"{'pass' if ok else 'FAIL'}  {case['prompt']:<{width}}  {got}"
        print(line if ok else f"{line}\n      {'':<{width}}  expected {want}")
    counts = Counter(ok for ok, _ in results)
    print(f"\n{counts[True]} of {len(cases)} passed")
    return 0 if not counts[False] else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", help="comma-separated words; run cases whose prompt has one")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.only.split(",") if args.only else None)))
