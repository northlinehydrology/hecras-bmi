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

The first 18 hours (the storm's first half and the rise of the flood), run through the BMI unbroken and as three
6-hour windows (`scripts/linked_test.py work/models/brushy-ble work/linked/brushy-ble-6h --hours 18 --step 6`),
each window started from the previous one's restart file. Hourly output, every cell.

| | windows vs unbroken |
|---|---|
| First window (0–6 h) | identical |
| Outflow at the boundary | peak 28,049 cfs vs 27,895 at hour 18 (0.55%); within 154 cfs at every hour |
| Cell water surface, 99% of cells | within 0.024 ft at every hour |
| Cells more than 0.1 ft off | at most 353 of 403,801 (hour 14) |
| Cells more than 1 ft off | at most 50 (hour 14), up to 12.3 ft |
| Rain per cell over a window | within 0.013 in (0.12%) |
| Infiltration per cell over a window | within 0.008 in |
| Time | 4,606 s unbroken, 6,292 s as three windows |

- **Rain timing.** HEC-RAS reads a plan-HDF series' times from the window's start and ignores the series' own
  Start Date, so each window's series is re-timed. The first version kept the single-precision rounding the times
  had at their old position, which tipped which minute some of HEC-RAS's 30 s steps took rain from: a 6-hour
  window got up to 0.053 in more rain per cell than the unbroken run, outflow was 1.2% off and 2,821 cells were more
  than 0.1 ft off at hour 12. `plan.window_days` now snaps the re-timed times to whole seconds. A residual remains
  (0.013 in) because even the unbroken run assigns the 1-minute storm to its steps through float32 times.
  Keeping each time on the same side of its exact minute as in the unbroken run, instead of snapping, made it
  worse (6–12 h window at hour 12: rain off by up to 0.0065 in against 0.0011, 61 cells more than a foot off
  against 43), so HEC-RAS's own step times aren't exact either, and how it rounds them isn't visible from outside.
  Snapping stays.
- **The far cells are the model's own.** 140 cells are more than a foot off at some hour; most for one to three
  hours, as often lower as higher, scattered over the whole basin rather than in one place. They are the cells
  HEC-RAS itself finds hardest: in the unbroken run, 21 of them are in the top 0.1% of cells by water surface
  error at convergence (0.14 would be expected by chance), 62% are small refined cells along breaklines (35% of all
  cells), 11% are pits more than a foot below their lowest face (0.8% of all cells), and their steepest drop to a
  neighbour is 7.3 ft at the median against 4.7 ft for all cells.
  A run with no restart shows the same thing. Hours 0–12 run unbroken with every rain value scaled by 1 + 10⁻⁶
  (`scripts/nudge_rain.py`; 0.000005 in of rain in all) put 12 cells more than a foot off the unperturbed run by
  hour 12, up to 8.5 ft, and 7 of those 12 are among the restart's 140. So any perturbation at rounding size moves
  these cells by feet; the restart moves more of them (43 at hour 12 against 12) because its perturbation is
  larger, mostly the rain timing residual above, about a thousand times the nudge. HEC-RAS converges each cell to
  0.01 ft, and in a pit or on a steep refined cell, which way a step tips (fill or spill, wet or dry) can turn on
  less than that. The count doesn't grow from window to window: cells over 0.1 ft fall from 353 at hour 14 to 152
  at hour 18.
- **Cost.** The three windows took 942, 1,149 and 1,166 s, 6,292 s in all against 4,606 s unbroken: 37% more,
  for the restart and the windows' starts under Rosetta. On a model this size, windows of a day or more keep that
  share down.

The earlier run without the snap is kept beside it for comparison (`work/linked/brushy-ble-6h`, not committed).
