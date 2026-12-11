# A production model: Brushy Creek (FEMA BLE)

HEC's examples are small and clean. To see the wrapper on a model of the kind a consultant is handed, it was run on
one of FEMA's Base Level Engineering (BLE) 2D models: the Turkey Creek–Brushy Creek model (HUC10 1207020504) from
the San Gabriel BLE (HUC8 12070205, Texas), plan 05, the 1% annual-chance storm.

| | |
|---|---|
| Source | FEMA estBFE viewer download, `12070205_SanGabriel/12070205_Models.zip` (25.6 GB) |
| Model | `RAS_Submittal/LBSG_504`, HEC-RAS 6.3 (January 2023), US customary units |
| 2D area | `1207020504`: 403,801 cells, 200 ft nominal, one area over the whole HUC10 (1,346 km²) |
| Plan | `BLE_LBSG_504.p05`, "LBSG_504_1pct": 3 days from 01Jan2021, 30 s step, hourly output |
| Rain | one precipitation hydrograph on the 2D area (HEC-HMS design storm, 1-minute, 11.47 in, half by hour 12) |
| Infiltration | SCS curve number by cell (`Infiltration_CN-15`), Manning's n from NLCD 2019 |
| Boundary | normal depth (slope 0.002) on the outflow line `OUTFLOW_BrushyCrk_504` |

## Getting it

FEMA's estBFE viewer serves each HUC8's models as one zip from S3
(`https://ebfedata-new.s3.us-west-2.amazonaws.com/<folder>/<huc8>_Models.zip`; TWDB's copy of this one is in an
archive tier and refuses downloads). S3 honours Range requests, so `tools/fetch_zip_members.py` takes just this
model's inputs (240 MB of the 25.6 GB) without downloading the zip; its docstring has the command.

The zip has the DEM tiles but not the RAS terrain (`Terrain.hdf`) the model was built on, nor its terrain
modifications.

## Preprocessing

HEC-RAS 7.0.1 on Windows (ras-commander's `RasPreprocess`, as for the examples) rewrites a geometry saved by 6.3,
and to do that it recomputes the 2D property tables from the terrain. With no terrain it stops:

    1207020504: Cannot recompute 2D property tables because: Terrain file(s) are missing.

It has written the plan's event conditions, `.b05` and `.x05` by then. `tools/graft_geometry.py` stages that plan
with the model's own 6.3 geometry put back (mesh, property tables, infiltration), adjusted to what HEC-RAS 7's
engine reads; its docstring lists each adjustment. HEC-RAS 7's own rewrite of the mesh differs from 6.3's by one
face and one face point, so the boundary line's face points are taken from the original mesh too.

    uv run python tools/graft_geometry.py work/brushy_prep701 BLE_LBSG_504 05 \
        work/brushy_ble/Input/BLE_LBSG_504.g05.hdf work/models/brushy-ble

The staged plan runs on HEC's Linux engine under Rosetta at about 140 s per simulated hour, so a day of the storm
takes about 55 minutes.

## Restart results

The first 18 hours (the storm's first half and the rise of the flood), run unbroken and as three 6-hour windows,
each window started from the previous one's restart file. Hourly output, every cell.

| | windows vs unbroken |
|---|---|
| Cell water surface, face velocity, infiltration, excess rain | bit-identical at every hour (2.4 million water surfaces, 5.6 million face velocities) |
| Outflow at the boundary, and its split across the faces | bit-identical; peak 27,894.693 cfs at hour 18 in both |
| Rain per cell over a window | equal to the cumulative output's own rounding (5e-7 in); HEC-RAS restarts its rain counter at each window |
| Time | 5,438 s unbroken, 7,156 s as three windows |

Getting there took two fixes, both to how a window's rain series is timed. HEC-RAS reads a plan-HDF series' times
from the run's own start, not from the series' Start Date, so each window's series is re-timed to the window.

- **Re-timed times to the second.** Re-timing kept the single-precision rounding the times had at their old
  position. `plan.window_days` snaps them to whole seconds, as HEC-RAS reads them.
- **The step clock.** HEC-RAS's step clock also runs from the run's own start. At a step that ends exactly on a
  series point it compares the step's time in single-precision hours with the point's time in single-precision
  days times 24, and if the step's is larger the step takes the next interval's rain (`plan.takes_next`). Which
  points that happens at depends on the time since the start, so a window starting at 6 h chooses as the unbroken
  run did over its first 6 hours, not over hours 6 to 12: on Brushy's 1-minute storm, 95 of the 6–12 h window's
  360 minute marks differed, and 102 of the 12–18 h window's. `plan.as_unbroken` moves each such point one second the unbroken run's way, so the step
  chooses as it did; no step's rain amount changes. The rule was found with `scripts/rain_probe.py` (a point at
  every 30 s on HEC's small 2D rain example, output every step): it gives all 2,160 steps' choices over 18 hours,
  at 30 s and 1-minute points, in an unbroken run and in a window restarted at 6 hours, and it predicts Brushy's
  hourly rain, unbroken and in each window, to output precision.

| 6–12 h window at hour 12 | rain off by up to | cells > 1 ft off | cells bit-identical | outflow (unbroken 757.77 cfs) |
|---|---|---|---|---|
| times kept as they were | 0.050 in | 140 | 0.02% | 775.32 |
| snapped to the second | 0.0011 in | 43 | 3.6% | 758.30 |
| snapped, with the step clock | 0 | 0 | 100% | 757.77 |

- **What the far cells were.** Before the step-clock fix, up to 50 cells were more than a foot off. They are cells
  HEC-RAS converges least well (pits, small steep refined cells; 21 of the 140 were in the top 0.1% by water surface
  error at convergence), and a one-in-a-million nudge to the rain moves cells like them by feet even with no
  restart (`scripts/nudge_rain.py`: 12 cells by hour 12, up to 8.5 ft). That made them look like the model's own
  noise. They weren't: the window was giving them slightly different rain, and with the same rain they come out
  bit-identical. A wrapper that changes a model's inputs by even a rounding step can move cells like these by feet,
  so the test is bit-identity with the unbroken run, not closeness.
- **Cost.** The three windows took 1,288, 1,107 and 1,076 s, 7,156 s in all against 5,438 s unbroken: 32% more,
  for the restart and each window's start under Rosetta. On a model this size, windows of a day or more keep that
  share down. Run with `scripts/linked_test.py work/models/brushy-ble work/linked/brushy-ble-6h-rule --hours 18 --step 6`.

The runs without the fixes are kept for comparison (`work/linked/brushy-ble-6h`, `brushy-ble-6h-snap`; not committed).
