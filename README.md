# hecras-bmi

[![PyPI](https://img.shields.io/pypi/v/hecras-bmi)](https://pypi.org/project/hecras-bmi/)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25034292.svg)](https://doi.org/10.5281/zenodo.25034292)
[![test](https://github.com/northlinehydrology/hecras-bmi/actions/workflows/test.yml/badge.svg)](https://github.com/northlinehydrology/hecras-bmi/actions/workflows/test.yml)
[![nightly](https://github.com/northlinehydrology/hecras-bmi/actions/workflows/nightly.yml/badge.svg)](https://github.com/northlinehydrology/hecras-bmi/actions/workflows/nightly.yml)

A Basic Model Interface ([BMI 2.0](https://bmi.readthedocs.io), CSDMS) for HEC-RAS unsteady flow, 1D, 2D or both.
It steps HEC's own solver one window at a time through HEC-RAS's restart files, so a driver can run HEC-RAS a day
at a time alongside other models.

**hecras-bmi is not affiliated with or endorsed by the U.S. Army Corps of Engineers or its Hydrologic Engineering
Center (HEC).** It is named for HEC-RAS so that people looking for that model can find it, and it will be renamed
if HEC asks. It contains no HEC software: you install HEC-RAS yourself, under HEC's terms.

**Status:** 0.13.1, released 2026-12-22 ([PyPI](https://pypi.org/project/hecras-bmi/), [Zenodo](https://doi.org/10.5281/zenodo.25034292)); early, expect changes. Tested on HEC-RAS 7.0.1's Linux engine with six of HEC's examples
(Bald Eagle Creek in 1D; in 2D with an internal dam; as a 1D river linked to 2D and storage areas; in 2D with
gridded rain and infiltration; a mixed-flow reach with a stage boundary; and the groundwater interflow example)
and one of FEMA's production 2D models (Brushy Creek, Texas),
on macOS (Apple silicon, through Docker), and natively on Linux x86-64 in CI with three of the examples. Water
temperature (optional) runs HEC-RAS's Windows water quality engine, tested on HEC's Nutrient Example in a Windows VM
(COMPATIBILITY.md).

## Why

HEC-RAS is the hydraulic model U.S. agencies and consultants use for rivers and floodplains. A basin model coupled
to groundwater (SWAT+ with MODFLOW, for example) needs river stage where the river meets the aquifer, and the
water that moves across that line each day. HEC-RAS could own that seam: it computes stage and flow through
bridges, dams and floodplains in a way the basin models don't.

But HEC-RAS has no library to call. Its solver, `RasUnsteady`, runs a plan from its start to its end. So this
wrapper runs it in windows: each `update_until(t)` runs HEC's unchanged solver over [now, t], starting from the
restart file the previous window wrote and writing one at t. In tests, a restarted window matches an unbroken run
closely (`docs/restart-tests.md`):

- **1D:** water surface within 0.001 ft and flow within 0.25% at the worst instant; volumes within 0.0004%.
  The restart file keeps flows in single precision, and the model responds to that rounding at its iteration
  tolerance's scale.
- **2D:** 99.8% of cell water surfaces bit-identical; a few cells near the inflow line within 0.04 ft.
- **1D linked to 2D and storage areas:** water surfaces within 0.002 ft in the river and 0.02 ft in the 2D areas
  and storage areas; each day's water through each lateral structure within 0.16%.
- **Stage boundary and groundwater interflow (1D):** water surfaces within 0.00002 ft, interflows within 0.0001 cfs.
- **2D with rain and infiltration:** water surfaces within 0.0007 ft; each day's rain and infiltration per cell to
  single precision.
- **A production 2D model** (FEMA's Brushy Creek BLE, 403,801 cells, the 1% storm in 6-hour windows): bit-identical
  to the unbroken run, every cell and face at every hour, once each window's rain series is timed so HEC-RAS's
  step clock takes it as the unbroken run did (`docs/real-models.md`).

## How it works

1. **Preprocess once, on Windows.** HEC-RAS writes the plan's `<project>.p##.tmp.hdf`, `<project>.b##` and
   `<project>.x##` (Compute, or ras-commander's `RasPreprocess`). Those three files are all the solver reads. For a
   project built from scratch, `hecras-bmi-stage` runs the plan in Windows HEC-RAS (natively, or in a Parallels VM)
   and stages its files (`docs/staging.md`).
2. **Each window, on Linux.** The wrapper writes the window into copies of those files: the time window, the
   restart settings, and every boundary and gate series cut to the window (`plan.py`). Inputs set through the BMI
   replace a boundary's series there.
3. **Run.** HEC's Linux `RasUnsteady` runs natively on Linux x86-64, or in an x86-64 Linux container through Docker
   elsewhere (on a Mac with Apple silicon, Docker runs it through Rosetta) (`engine.py`).
4. **Read.** Values at the window's end, and RAS's own cumulative volumes over the window, come from the results
   HEC-RAS wrote into the `.tmp.hdf`, converted to SI.

`docs/hecras-notes.md` lists the HEC-RAS behavior this relies on, and how each was found.

## Requirements

- Python 3.11 or later.
- **HEC's Linux engine** (`RasUnsteady`, `RasGeomPreprocess` and their `libs/`). HEC has published Linux builds of
  HEC-RAS 6.x as a separate download, and ships 7.0.1's inside its "with Linux" Windows installer
  (`scripts/extract_linux_engine.py` unpacks it).
- **Linux x86-64**, or **Docker** anywhere else (the `rockylinux:8` image, `linux/amd64`).
- **A preprocessed plan**: the three files above, from Windows HEC-RAS. `hecras-bmi-stage build` makes them from
  a new project's own files (Windows HEC-RAS 7.0.1, natively or in a Parallels VM); ras-commander's `RasPreprocess`
  also does it without the interface.

## Using it

```python
from hecras_bmi import HecRasBmi

m = HecRasBmi()
m.initialize("model.toml")
while m.get_current_time() < m.get_end_time():
    m.set_value("boundary_water__volume_flow_rate", inflow_today)   # m3 s-1, held until set again
    m.update()                                                      # one day
    stage = m.get_value_ptr("channel_water_surface__elevation")
    passed = m.get_value_ptr("channel_water_x-section__last-update_time_integral_of_volume_flow_rate")
m.finalize()
```

`model.toml`:

```toml
plan = "BaldEagle.p01.tmp.hdf"   # the preprocessed plan, relative to this file
engine = "/opt/hec-ras/7.0.1"   # HEC's Linux engine folder; default $HECRAS_ENGINE
runner = "auto"                 # native (Linux x86-64), docker, or auto
run_dir = "runs/a"              # where windows run, made anew each time; default runs/<plan> beside the plan
time_step = 86400               # seconds per update(); default one day
threads = 1                     # solver threads
keep_results = false            # keep each window's results HDF in run_dir/results
```

`initialize` also takes the `.tmp.hdf` itself, with the engine from `HECRAS_ENGINE`. `examples/daily.py` runs the
1D example a day at a time.

- **Time** is in seconds since the plan's simulation start, to the plan's end. Windows run whole hours on the plan's
  output interval.
- **Values** are in SI (m, m s-1, m3, m3 s-1), at the end of the last update. Before the first update, states are
  NaN: HEC-RAS computes its initial conditions in the first run.
- **Coordinates** are the model's own projection, in metres.

### Series over an update

`set_value` holds a boundary at one value over each update. A coupled model that has the hydrograph inside the day
(HEC-HMS's hourly flow at RAS's upstream end, say) gives it beside the BMI, for the next update only:

```python
t = np.arange(25) * 3600.0                                       # s from now: the update's start to its end
m.set_series("boundary_water__volume_flow_rate", [0], t, hourly) # m3 s-1, one row per boundary
m.update()                                                       # runs the series' span exactly
s = m.boundary_series("boundary_water__volume_flow_rate", 0)     # the points HEC-RAS read, and their volume
p = m.plan_series("boundary_water__volume_flow_rate", 0, 0, 86400)   # the plan's own series over a span
```

- `set_series(name, inds, times, values)` takes flows (`boundary_water__volume_flow_rate`, m3 s-1; a negative flow on
  a lateral inflow or a 2D area's internal line only) and, with `[water_quality]`, boundary water temperatures (`boundary_water__temperature`,
  deg C). `times` are seconds from the current time, from 0 to the next update's end, and every point must fall on
  the plan's output interval (`Base Output Interval`): the water quality engine reads an upstream end's flow, and the
  water through a lateral, from the hydraulics' output, so points between outputs would reach it smoothed. A
  hydrograph from another model then needs a plan whose output interval divides that model's step.
- Each point is written where HEC-RAS reads the boundary, as `set_value` writes a constant: the `.b##` (cfs, eight
  characters, hours), a 2D line's plan-HDF series (single precision), and with water quality a lateral's `.bc##`
  series (m3 s-1) and a temperature's `.bc##` series (twelve characters, days). The window's files are read back.
  The update must run the series' span exactly, or it stops; afterwards the boundary goes back to what `set_value`
  holds, or its own series.
- `boundary_water__last-update_time_integral_of_volume_flow_rate` is the trapezoid of the points as written. `boundary_series(name, ind,
  window=-1)` gives the series a window ran on at any flow or temperature boundary (a series set, a constant or the
  plan's own), times in seconds since the plan's start, values SI, and a flow's volume. `plan_series` gives the
  plan's own series over any span, for a caller that builds a series from it (a temperature mixed from the
  boundary's own water and water added).
- A constant given as a series runs bit-identical to the same constant held by `set_value`, and the plan's own
  hourly hydrograph given as a series bit-identical to the plan run on its own (`docs/hecras-notes.md`, "Series over
  an update").

### Saving and restarting

A run can be saved after any update and continued in another process, as Basin Ledger's runs are when they stop
and start again:

```python
m.save_state("saved")       # after an update, and after setting the next update's inputs if wanted
...
n = HecRasBmi()
n.initialize("model.toml")  # the same model: the same files and settings, or the plan staged again to a later end
n.load_state("saved")       # after initialize, before the first update
n.update()                  # continues as the saved model would have, bit for bit
```

- `save_state(folder)` writes `manifest.json` (the geometry `.x##` and `.c##`, the kinetics with water quality and
  HEC's `RasUnsteady` by SHA-256; the plan HDF, `.b##` and, with water quality, `.bc##` by content, below; the
  settings that change a result; the variables and grids; the time, each window so far and the held inputs),
  `values.npz` (the plan's boundary series up to its end, every variable's values,
  running totals among them, the held values, series set for the next update, each window's boundary series, the
  water quality state in float64 as the engine's restart holds it, and the last hydraulic row the water quality
  carries into the next window), HEC-RAS's restart file from the last update's end, and with water quality the last
  window's output, so `wq_series` and the rest read the last window after a load. A folder it wrote before is
  replaced; any other must be empty or not exist.
- `load_state(folder)` refuses a model that isn't the one saved, naming what differs: another geometry, kinetics or
  engine, another start, `time_step`, `threads`, water quality step, `cell_length`, pathways, summary, output or
  engine, other variables, or an earlier end. It must come after `initialize` and before the first update.
- **A later end** (0.10.0): a run saved under a plan can go on under the same plan staged again (Ras.exe run on the
  same project) with only its end later, to run past the old end. The plan HDF, `.b##` and `.bc##` are compared by
  content: a fingerprint (SHA-256) of everything in each but the end (`Simulation End Time` and `Time Window`,
  `End Date/Time`, `Sim End`), the boundary series (and the gate groups' longest count), and two attributes Ras.exe writes whenever it processes a plan
  (`Event Conditions/Date Processed`, the plan's `Project Filename`); and every boundary series over the saved
  plan's span, point for point, as the files hold them (a constant Ras.exe writes as a point at each end of the plan
  may run on past the old end). Anything else that differs is refused, named. Continued under the later end, the
  run is bit-identical to the same run unbroken on the later plan. With water quality, save before the old plan's
  last window: the engine reads boundary series past a window's end, and in that window the old plan's stop, so a
  run saved at the old end can differ from the later plan's run (by up to 0.0018 C on the Nutrient Example;
  `docs/restart-tests.md`, "A later end"). A state saved by 0.9.x still loads, with every file byte for byte.
- Inputs held with `set_value` stay held, and a series set with `set_series` before saving runs in the next update
  after loading.
- Earlier windows' kept files (`keep_results`, `keep_wq`) stay where they were written; initializing a model in the
  same `run_dir` removes them, so give the loaded run its own `run_dir` to keep reading them. The last window's
  water quality output is put back.
- Tested to tolerance 0 against the same run unbroken through the BMI (`docs/restart-tests.md`, "Saved runs").

### Water temperature

HEC-RAS's 1D water quality (temperature by full energy budget, and nutrients) can run after each window's hydraulics.
Its engine, `RasWaterQuality.exe`, is Windows only, so this runs natively on Windows or, from macOS, in a Parallels
Windows VM through `prlctl`. Add to the TOML:

```toml
[water_quality]
bc = "BaldEagle.bc01"           # Ras.exe's .bc## for the plan; default <project>.bc<plan> beside the plan
step = 600                      # fixed computation step, seconds, under the cells' Courant limit
kinetics = "win/BaldEagle.p01.hdf"   # that Windows run's plan HDF, if the preprocessed plan lacks the kinetics
runner = "auto"                 # native (Windows) or parallels (macOS host)
vm = "Windows 11"               # the Parallels VM; the run folder must be under the home folder
keep_wq = false                 # keep each window's output (.wq##.hdf, .wq##, .wq_msg##) in run_dir/wq_results
pathways = ["q_net"]            # kinetics pathways to write: the energy budget's heat terms, W m-2
summary = false                 # the engine's water continuity table, a row per step
output_every_step = false       # the engine's output at every step, not the .bc's output interval
cell_length = "engine"          # "engine": HEC-RAS's own (ZSTRT, below); "channel": each cell's channel length
```

The `.bc##` comes from running the plan once, with water quality on, in Windows HEC-RAS 7.0.1. Each window then
runs on that window's hydraulics from the previous window's water quality restart, and
`channel_water__temperature` is the state at its end. The window's sub-daily series at every cell (the engine's
output at the `.bc`'s output interval) comes from `m.wq_series()`: `(times, values[time, cell])`, times in seconds
since the plan's start, after the window's start up to its end, so daily windows join into one series. With
`keep_wq = true`, `m.wq_series(k)` reads any window `k`, not only the last. Humidity is an input as vapour pressure
in Pa (the `.bc##` holds it in mb, whatever unit the `.w##` file gives).

The engine's own numbers come out too, without changing a result: `channel_water__volume` and
`channel_water_surface__area` at the window's end, and per window `m.wq_hydraulics()` (each cell's volume, surface
area, flow and depth at every output), `m.wq_pathways()` (the heat terms named in `pathways`, W m-2, positive into
the water) and `m.wq_summary()` (the engine's water continuity, m3 a step). HEC-RAS 7.0.1's engine takes a cell's
length as its cross section's `ZSTRT` (its property tables' start elevation), not the reach length, so its volumes
and surface areas, and its heat budget, differ from the geometry's. By default the wrapper runs the engine on
HEC-RAS's files as they are and reports its numbers; `cell_length = "channel"` in `[water_quality]` makes the engine
take each cell's channel length instead (in each window's copy of the plan HDF only). A
withdrawal is a negative flow on a lateral inflow; the engine takes its heat out at the cell's temperature.
`docs/water-quality.md` has how it works, what was found and the tests.

### A new project

A model built from scratch (a new geometry, plan, unsteady flow and water quality file) has never been run in
Windows HEC-RAS, which alone writes the geometry's tables and the files the wrapper reads. `hecras-bmi-stage` runs
each plan once in Windows HEC-RAS (`Ras.exe -c`, natively or in the Parallels VM the water quality engine uses) and
stages it into a folder `initialize` runs:

```bash
hecras-bmi-stage build ras/model/Saline.prj data/stage --plan 01 --series forcing.csv
```

That copies the project to `data/stage/windows`, runs plan 01 there, and writes `data/stage/p01`: the plan HDF without
Windows' results, the `.b01` and `.x01` with LF line endings, the `.bc01` repaired and with the CSV's boundary
temperatures and weather written into it (`hecras-bmi-stage series <bc>` lists the keys), a `model.toml` for
`initialize` and a `stage.json` record. `compute`, `stage` and `series` run the steps separately, and
`hecras_bmi.stage` offers the same from Python. On a study's 13 km lidar-cut temperature reach, the plan staged
this way ran bit-identical to the one the study staged by hand (`docs/staging.md`).

## Variables

| Variable | Grid | Units | |
|---|---|---|---|
| `channel_water_surface__elevation` | cross sections (points) | m | 1D |
| `channel_water_x-section__volume_flow_rate` | cross sections | m3 s-1 | 1D |
| `channel_water_flow__speed` | cross sections | m s-1 | 1D, main channel |
| `channel_water_x-section__time_integral_of_volume_flow_rate` (and its `last-update_` form) | cross sections | m3 | 1D, RAS's cumulative volume since the start (over the last update) |
| `model_grid_cell_water_surface__elevation` | 2D cells (unstructured, on faces) | m | 2D |
| `model_grid_cell_water__depth` | 2D cells | m | 2D, water surface less the cell's lowest point |
| `model_grid_cell_land_surface__min_of_elevation` | 2D cells | m | 2D, fixed |
| `model_grid_cell__area` | 2D cells | m2 | 2D, fixed: each cell's plan area (HEC-RAS's `Cells Surface Area`), the area rain falls on |
| `model_grid_cell_face_water_flow__normal_component_of_velocity` | 2D cells (on edges) | m s-1 | 2D, across each cell face |
| `flow-area_water__volume` | 2D flow areas (points) | m3 | 2D |
| `storage-area_water_surface__elevation` | storage areas (points) | m | |
| `storage-area_water__volume` | storage areas | m3 | |
| `storage-area_water~incoming~net__volume_flow_rate` | storage areas | m3 s-1 | |
| `structure_water__volume_flow_rate` | structures (points) | m3 s-1 | lateral and inline structures, bridges, connections; HEC-RAS's sign |
| `structure_headwater_surface__elevation`, `structure_tailwater_surface__elevation` | structures | m | |
| `boundary_water__volume_flow_rate` | flow boundaries (points) | m3 s-1 | **input** and output |
| `boundary_water__time_integral_of_volume_flow_rate` (and its `last-update_` form) | flow boundaries | m3 | water each boundary put in |
| `boundary_water_surface__elevation` | stage boundaries (points) | m | **input** and output |
| `structure_gate__opening_height` | gates (points, at their structure) | m | **input** and output |
| `groundwater-interflow_sat-zone_top__elevation` | groundwater interflows (points) | m | **input** and output: the groundwater stage behind each |
| `groundwater-interflow_water__volume_flow_rate` | groundwater interflows | m3 s-1 | HEC-RAS's Darcy flow; positive from the river or storage area into the ground |
| `groundwater-interflow_water__time_integral_of_volume_flow_rate` (and its `last-update_` form) | groundwater interflows | m3 | the flow integrated over each output interval |
| `atmosphere_water__precipitation_leq-volume_flux` | 2D cells | m s-1 | **input** and output, plans with gridded rain; NaN keeps a cell's own rain |
| `internal-line_water~incoming__last-update_time_integral_of_volume_flow_rate` | boundaries | m3 | output, plans with an internal 2D line: the water the line's cells took from the area's other cells over the last update (the trapezoid of the inflow through their faces at each output; NaN for other boundaries): the stream's flow where the line lies |
| `model_grid_cell_water~added__volume_flow_rate` | 2D cells | m3 s-1 | **input** and output, plans with gridded rain: water added to each cell (at least 0), written into the gridded rain over the cell's plan area at every stamp of the window, on top of its rain |
| `model_grid_cell_water~added__time_integral_of_volume_flow_rate` (and its `last-update_` form) | 2D cells | m3 | the water each cell was given, as the plan HDF holds it (single precision) |
| `atmosphere_water__time_integral_of_precipitation_leq-volume_flux` (and its `last-update_` form) | 2D cells | m | rain each cell took, from HEC-RAS's cumulative depths less any added water (which has its own totals); plans with gridded rain or a precipitation hydrograph on a 2D area |
| `soil_surface_water__time_integral_of_infiltration_volume_flux` (and its `last-update_` form) | 2D cells | m | plans with infiltration |
| `channel_water__temperature` | water quality cells (points) | degC | with `[water_quality]` |
| `channel_water__volume`, `channel_water_surface__area` | water quality cells | m3, m2 | with `[water_quality]`: the water quality engine's own, at the window's end (its cell length is HEC-RAS 7.0.1's `ZSTRT`: `docs/water-quality.md`) |
| `boundary_water__temperature` | temperature boundaries (points) | degC | **input** and output, with `[water_quality]`: upstream ends and lateral inflows (a lateral inflow at a set temperature is a point source of heat) |
| `atmosphere_bottom_air__temperature`, `atmosphere_bottom_air_water~vapor__partial_pressure` (Pa), `land_surface_radiation~incoming~shortwave__energy_flux` (W m-2), `atmosphere_clouds__area_fraction`, `atmosphere_bottom_air_flow__reference_height_speed`, `atmosphere_bottom_air__pressure` (Pa) | met datasets (points) | | **inputs** and outputs, with `[water_quality]` |

- **Grids.** Cross sections are points at the channel's centre (halfway between the bank stations). All 2D flow
  areas form one unstructured grid: nodes are HEC-RAS's face points, BMI faces are its cells, BMI edges its faces.
  Storage areas are points at their polygon's centroid; structures at the middle of their centreline (or, without
  one, at the nearest cross section). `object_ids(grid)` names each element: `river/reach/station`, `area/cell`,
  a storage area's name, a structure as HEC-RAS groups its results (`Lateral Structures/Bald Eagle Cr. Lock Haven
  74000`, `Connection/LockhavenTo190`), or HEC-RAS's own boundary name (`2D: BaldEagleCr BCLine: Upstream Inflow`,
  `River: Bald Eagle  Reach: Loc Hav  RS: 138154.4`).
- **Inputs.** Flow boundaries are upstream and internal flow hydrographs, 2D boundary-line inflows, and point and
  uniform lateral inflows (a negative flow, a withdrawal, on laterals and on a 2D area's internal lines only: see
  *Withdrawals on a 2D internal line* below); stage boundaries are stage hydrographs; gates are each gate's opening series; groundwater
  interflows are the groundwater stage series HEC-RAS computes the exchange from; rain is each 2D cell's. Setting one
  replaces its series with that value, constant over each following update, until set again. HEC-RAS takes the
  value as written in its files (eight characters in the `.b##`, single precision in the plan HDF), and reading the
  input back gives that value, so the water booked is the water RAS took. The `.b##` holds U.S. customary units
  (cfs, feet) in an SI plan too, and the wrapper converts at the file, so inputs and outputs are SI in either
  (`docs/hecras-notes.md`, "Units in the `.b##`"; hecras-bmi 0.4.0 and earlier were 35.3147 times off for flows in
  an SI plan). With `[water_quality]`, a flow set on a lateral inflow is written into the `.bc##` too, whose sign the
  water quality engine takes to book the lateral's water as an inflow or a withdrawal (`docs/water-quality.md`). Gates are named by their structure
  (`Inline Structures/Bald Eagle Loc Hav 81500/Gate #1`), interflows by HEC-RAS (`River: Fall River  Reach: Upper
  Reach  RS: 10.3 to 9.9`, `SA: Upper Pond`) and placed midway along their reach or at the storage area.
- **Rain.** Setting rain rewrites the plan's precipitation raster as one value per 2D cell, keeping every other
  cell's rain as HEC-RAS spread it from the raster (with nothing changed, the rewrite runs bit-identical to the
  original). Rain can only be set on plans that already have gridded precipitation: turn it on in HEC-RAS, with any
  raster, before preprocessing. A plan with a precipitation hydrograph on a 2D area (a design storm, as in FEMA's
  BLE models) runs on it as written; each cell's rain and infiltration are still reported.

### Standard names

Names follow the CSDMS Standard Names rules (`object__quantity`), with one name for one quantity across Northline's
BMI wrappers. The CSDMS registry was last updated in 2016, so 13 of the 45 names are on it and 32 are new, built by
the same rules. `docs/standard-names.md` lists each name with its status, the closest registry name and the HEC-RAS
variable it maps to, and the names 0.13.0 changed; a test holds it to the BMI.

## Limits

- One plan per model. Each update is a run of HEC's engine. On one core under Rosetta, a day takes about 2.4 s for
  the 1D example (Docker's start included), under a minute for the linked 1D/2D one, and minutes for the 18,000-cell
  2D one.
- Restarts are close, not exact, in 1D and where a 2D inflow line splits its flow across faces (above); a 2D model
  with rain and normal-depth boundaries restarts exactly. Rain series are timed for HEC-RAS 7.0.1's step clock,
  which was measured on its Linux engine (`docs/hecras-notes.md`); that needs a step of at least 2 s. Cells that
  converge poorly (pits, steep refined cells) move by feet on any change to the inputs, so compare a wrapper's runs
  with an unbroken run by bit-identity, not by closeness.
- Not settable yet: rating curves and normal depth, rules, internal stage and flow boundaries, gridded
  evapotranspiration and wind, and rain on plans without gridded rain. Untested: 2D boundary-line stage
  hydrographs, SI-unit 2D models, HEC-RAS 6.x engines, Windows.
- In an SI plan, Ras.exe 7.0.1 copies a groundwater stage into the `.b##` without converting it, and the engine
  reads it as feet: the plan's own groundwater stages reach HEC-RAS 0.3048 times as large, and the input reads them
  so. A groundwater stage set through the BMI reaches HEC-RAS as set.
- Structure flows are rates at the window's end. HEC-RAS keeps no cumulative volume for structures, so none is
  offered; groundwater interflow volumes are the flow integrated at the plan's output interval, not at each
  computation step.
- No `mark()` yet: volumes come since the start and over the last update.
- Water quality: Windows only (natively, or a Parallels VM from macOS); SI-unit 1D models only so far (a plan with 2D
  areas is refused: HEC-RAS 7.0.1's engine stops on one); a fixed step under the Courant limit; temperature is the
  only constituent offered as a variable. HEC-RAS 7.0.1's engine sizes each cell by its cross section's `ZSTRT`, not
  its length (reported; `cell_length = "channel"` corrects it, off by default). Below an inline structure it reads
  each cross section's own property table (0.7.0 reported otherwise; corrected in 0.9.1). Neither engine caps a withdrawal at the river's flow. Restarted, temperature is within
  1e-5 deg C of the unbroken run at each window's end: the engine takes initial conditions as 8-character text.

## Tests

```bash
uv sync
uv run pytest                                # unit tests; engine tests where the engine and models are present
HECRAS_BMI_SLOW=1 uv run pytest              # and the 2D models
HECRAS_BMI_WIN=1 uv run pytest tests/test_stage.py   # and staging end to end in Windows HEC-RAS (a VM on macOS)
uv run python tools/bmi_conformance.py baldeagle-1d    # CSDMS's BMI tests (or any other staged model)
```

Tests that run HEC-RAS need the engine (`HECRAS_ENGINE`, default `work/engines/7.0.1`) and HEC's example models
staged by `tools/stage_model.py` into `HECRAS_BMI_MODELS` (default `work/models`); without them they are skipped.
The staged names and plans are listed in `tools/stage_model.py`. The engine isn't in this repository. Four small
examples are, staged and preprocessed, in `tests/data/models` (8.4 MB: `baldeagle-1d`, `mixed-stage`,
`groundwater`, and `nutrient-si`, an SI plan with every 1D boundary kind but gates, from `tools/si_units_probe.py`);
the 2D ones are too large to keep here. `scripts/saline_lateral_test.py` runs the Saline-Raisin study's dewatering
set through the BMI against the study's own plan with it (the study's staged plans, the VM);
`scripts/wq_outputs_test.py` runs a plan with the water quality engine's own outputs off and on,
`scripts/wq_lateral_signs_test.py` tests withdrawals on a lateral, and `scripts/wq_cell_length_test.py` runs a plan
with `cell_length` "engine" and "channel" and checks the second's volumes (the VM). `scripts/wq_series_test.py` gives flows and temperatures as series through both engines and checks them against
the same values held (the VM). `scripts/save_state_test.py` saves a run and loads it in a new process, against the
same run unbroken (the Linux engine; with `--wq`, the VM), and with `--later` loads it under the plan staged to a
later end. `tools/wq_cell_length_probe.py`
has Windows HEC-RAS preprocess HEC's Nutrient Example with its lengths and datum changed, to see which length the
engine takes.

CI runs the tests that need no HEC-RAS on Linux, macOS and Windows, and on Linux, with HEC-RAS 7.0.1's Linux engine
taken out of HEC's installer (`scripts/extract_linux_engine.py`), the whole suite on the four small examples and
CSDMS's BMI conformance tests (bmi-tester, every stage, with its unit checks) on each, on every push and each night.
HEC's six staged examples, the 2D ones included, pass every stage of the conformance tests locally (Dec 10, 2026,
bmi-tester at CSDMS's main e2d626a). FEMA's Brushy Creek model wasn't run: its staged plan has no geometry tables,
so each of the tests' initializes preprocesses its geometry, over an hour each under Rosetta.

## Layout

- `src/hecras_bmi/`: `bmi.py` (the BMI), `plan.py` (writes each window's `.b##` and plan HDF), `engine.py` (runs
  HEC's Linux engine), `wq.py` (water quality: each window's `.bc##`, the restart file, the Windows engine),
  `stage.py` (a new project to a staged plan: Ras.exe, then the plan's files; `hecras-bmi-stage`), `windows.py`
  (HEC-RAS's Windows programs, natively or in a Parallels VM), `geometry.py` (grids), `units.py`.
- `tools/`: staging a model (`stage_model.py`; `graft_geometry.py` for a model whose terrain isn't at hand),
  taking one model's files out of a remote zip (`fetch_zip_members.py`), the conformance tests, the water quality
  test models (`nutrient_unsteady.py`, `bald_eagle_temperature.py`), the engine's cell length probe
  (`wq_cell_length_probe.py`), and the `.b##` and `.bc##` units probe
  (`si_units_probe.py`).
- `scripts/`: the restart tests (`linked_test.py` runs any staged model unbroken and daily through the BMI and
  compares every result series; `rain_probe.py` measures which interval of a rain series each step takes;
  `nudge_rain.py` runs a plan with its rain nudged by a rounding step), `read_source.py` (which file the engine reads each boundary from) and the Linux
  engine's extraction (`docs/restart-tests.md`).
- `docs/`: HEC-RAS notes, restart tests, a production model (`real-models.md`: FEMA's Brushy Creek BLE), water
  quality (`water-quality.md`), staging a new project (`staging.md`), variable names (`standard-names.md`).

## License

BSD 3-Clause (LICENSE). HEC-RAS itself is HEC's, under HEC's terms.
