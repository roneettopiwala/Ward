"""Cited planning rates (api/data/rates.yaml): floor area per job, per pupil...

The fact sheet turns a part's floor area into estimates with these. Every rate
names a source; a class or subtype without a rate gets no estimate rather than
a guess.
"""

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, model_validator

from services.catalog import TypeDef

DATA = Path(__file__).resolve().parent.parent / "data" / "rates.yaml"


class Source(BaseModel):
    name: str
    url: str


class Rate(BaseModel):
    value: float
    source: str
    approximate: bool = False
    note: str = ""


class Kind(BaseModel):
    label: str
    """E.g. "Estimated jobs"."""
    unit: str
    """Unit of the estimate, e.g. jobs."""
    rate_unit: str
    """E.g. "m² per job"."""
    per_1000_m2: bool = False
    """The rate is per 1,000 m² of floor area (multiply) rather than m² per unit (divide)."""
    rates: dict[str, Rate]


class Rates(BaseModel):
    sources: dict[str, Source]
    kinds: dict[str, Kind]

    @model_validator(mode="after")
    def _cited(self) -> "Rates":
        for kind, k in self.kinds.items():
            for key, r in k.rates.items():
                if r.source not in self.sources:
                    raise ValueError(f"{kind}.{key}: unknown source {r.source!r}")
                if r.value <= 0:
                    raise ValueError(f"{kind}.{key}: rate must be positive")
        return self

    def find(self, kind: str, t: TypeDef) -> Rate | None:
        """The rate for a resolved class/subtype: its own, else its class's."""
        rates = self.kinds[kind].rates
        return rates.get(f"{t.type}/{t.subtype}") or rates.get(t.type)

    def estimate(self, kind: str, rate: Rate, floor_area_m2: float) -> float:
        if self.kinds[kind].per_1000_m2:
            return floor_area_m2 / 1000 * rate.value
        return floor_area_m2 / rate.value


@lru_cache
def rates() -> Rates:
    return Rates.model_validate(yaml.safe_load(DATA.read_text()))
