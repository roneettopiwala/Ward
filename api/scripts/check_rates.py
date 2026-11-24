"""Check api/data/rates.yaml against the catalog and print every rate in use.

    cd api && .venv/bin/python -m scripts.check_rates

Fails if a rate names a class or subtype the catalog doesn't have (a typo would
silently drop an estimate). Loading the file already checks that every rate
cites a known source. Lists each class/subtype with the estimates it gets, and
the estimate metrics a class asks for that none of its subtypes have a rate for.
"""

import sys

from services.catalog import catalog
from services.facts import ESTIMATES
from services.rates import rates


def main() -> int:
    types, table = catalog(), rates()
    problems: list[str] = []
    known = {t.type for t in types.values()} | {
        f"{t.type}/{s}" for t in types.values() for s in t.subtypes
    }
    for kind, k in table.kinds.items():
        if kind not in ESTIMATES:
            problems.append(f"{kind}: not an estimate metric in services/facts.py")
        unknown = [key for key in k.rates if key not in known]
        problems += [f"{kind}.{key}: no such class or subtype" for key in unknown]

    for t in types.values():
        for x in t.expanded():
            got = []
            for kind in ESTIMATES:
                if kind not in x.impact_metrics:
                    continue
                rate = table.find(kind, x)
                if rate:
                    mark = " (rough)" if rate.approximate else ""
                    got.append(f"{kind} {rate.value:g} {table.kinds[kind].rate_unit}{mark}")
            print(f"{x.type}/{x.subtype}: {'; '.join(got) or '-'}")
        for kind in ESTIMATES:
            if kind in t.impact_metrics and not any(table.find(kind, x) for x in t.expanded()):
                problems.append(f"{t.type}: asks for {kind} but has no rate for it")

    print("\nSources:")
    for key, s in table.sources.items():
        print(f"  {key}: {s.name}\n    {s.url}")
    if problems:
        print("\nProblems:\n  " + "\n  ".join(problems))
        return 1
    print("\nNo problems.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
