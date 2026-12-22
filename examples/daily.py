"""HEC's Bald Eagle Creek 1D example, a day at a time, with the inflow set each day.

    HECRAS_ENGINE=/path/to/engine uv run python examples/daily.py [work/models/baldeagle-1d/BaldEagle.p01.tmp.hdf]

Days 1-2 run on the plan's own hydrograph. From day 3 the inflow is set to the day's mean of that hydrograph,
as a coupled basin model would hand over a day's water. Prints each day's water in and out, and the stage at the
dam's headwater.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

from hecras_bmi import HecRasBmi

ROOT = Path(__file__).resolve().parents[1]
plan = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "work" / "models" / "baldeagle-1d" / "BaldEagle.p01.tmp.hdf"

m = HecRasBmi()
m.initialize(str(plan))
ids = m.object_ids(m.get_var_grid("channel_water_surface__elevation"))
rs = np.array([float(i.split("/")[-1].strip("*")) for i in ids])
dam = int(np.argmin(np.where(rs > 81500, rs, np.inf)))   # the section just upstream of the dam (RS 81500)
b = m._bnd["flow"][0]   # the plan's own inflow series
print(f"{'day':>3} {'inflow set':>11} {'in (m3)':>14} {'out (m3)':>14} {'stage at dam (m)':>17} {'run (s)':>8}")
day = 0
while m.get_current_time() < m.get_end_time():
    t0 = m.get_current_time()
    t1 = min(t0 + m.get_time_step(), m.get_end_time())
    set_to = ""
    if day >= 2:
        q = b.volume(t0 / 3600, t1 / 3600) * 3600 * m.units.flow / (t1 - t0)
        m.set_value("boundary_water__volume_flow_rate", np.array([q]))
        set_to = f"{q:.1f}"
    m.update()
    vin = m.get_value_ptr("boundary_water__last-update_time_integral_of_volume_flow_rate")[0]
    vout = m.get_value_ptr("channel_water_x-section__last-update_time_integral_of_volume_flow_rate")[-1]
    ws = m.get_value_ptr("channel_water_surface__elevation")[dam]
    print(f"{day + 1:>3} {set_to:>11} {vin:>14,.0f} {vout:>14,.0f} {ws:>17.3f} {m.windows[-1]['seconds']:>8.1f}")
    day += 1
m.finalize()
