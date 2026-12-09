"""Exact conversions from a HEC-RAS model's unit system to SI.

HEC-RAS writes its results in the plan's unit system, named in the HDF root's ``Units System`` attribute:
``US Customary`` (feet, cfs, cubic feet, acre-feet) or ``SI Units`` (metres, m3/s, m3, 1000 m3).
"""

from __future__ import annotations

from dataclasses import dataclass

FT = 0.3048                      # m, exact (international foot)
FT3 = FT**3                      # m3
ACRE_FT = 43560 * FT3            # m3, exact: 43,560 ft3


@dataclass(frozen=True)
class Units:
    system: str
    length: float        # model length unit -> m
    flow: float          # model flow unit -> m3 s-1
    volume: float        # model volume unit (cumulative flow volumes) -> m3
    storage: float       # model storage volume unit (2D area volumes) -> m3

    @classmethod
    def of(cls, system: str) -> "Units":
        s = system.strip().lower()
        if s.startswith("us"):
            return cls("US Customary", FT, FT3, FT3, ACRE_FT)
        if s.startswith("si"):
            return cls("SI Units", 1.0, 1.0, 1.0, 1000.0)
        raise ValueError(f"unknown HEC-RAS unit system {system!r}")
