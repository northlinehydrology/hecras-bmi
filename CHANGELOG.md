# Changelog

## 0.3.0 (2026-12-11)

- **Each window's sub-daily water quality series.** `HecRasBmi.wq_series(window=-1, constituent="Water
  Temperature")` gives a window's output series at every water quality cell, `(times, values[time, cell])`, times in
  seconds since the plan's start, every output time after the window's start up to and including its end, so
  windows join into one series without repeats. Read from the engine's `.wq##.hdf` by cell name
  (`wq.read_series`), in the order of `channel_water__temperature`'s grid. A method beside the BMI, not a BMI
  variable: a BMI variable is one value per grid element now, and a series has a time dimension
  (docs/water-quality.md).
- `keep_wq = true` in `[water_quality]` keeps each window's `.wq##.hdf` as
  `run_dir/wq_results/<project>.wq##.<start>.hdf`, as `keep_results` keeps the hydraulics, recorded in
  `windows[k]["wq_results"]`; `wq_series(k)` then reads any window. Before, the next window cleared the file.
- **Humidity's unit documented.** The `.bc##` holds humidity as vapour pressure in mb whatever the `.w##` file's
  humidity unit: Ras.exe converts (a 3.9 deg C dew point becomes 8.0755 mb, Tetens' formula), in SI and U.S.
  customary plans alike. The input `atmosphere_bottom_air_water~vapor__partial_pressure` is that vapour pressure in
  Pa, said so in its docstring, and a negative one is refused.
- The water quality restart test (`scripts/wq_restart_test.py`, `HECRAS_BMI_WQ=1`) also compares the daily windows'
  joined series with the unbroken run's: within 4.8e-6 deg C on the Nutrient model (single-precision output), and
  the window-end state as before (1.37e-8 deg C).

## 0.2.0 (2026-12-11)

- **Water quality (water temperature), optional.** With a `[water_quality]` table in the TOML, each window runs
  HEC-RAS's water quality engine (`RasWaterQuality.exe`, Windows only: natively or in a Parallels VM through
  `prlctl`) on the window's hydraulics, from the previous window's water quality restart (`wq.py`). The input is
  Ras.exe's own `.bc##` for the plan, written once by one Windows HEC-RAS run and cut to each window; `Bc.fix()`
  repairs two faults in Ras.exe 7.0.1's `.bc##` that stop the engine on HEC's own example.
- New variables: `channel_water__temperature` (each water quality cell); inputs `boundary_water__temperature`
  (upstream ends and lateral inflows) and, per met dataset, air temperature, vapour pressure, shortwave, cloud cover,
  wind speed and pressure.
- Windows run fixed water quality steps, one step past their end, with the restart half a step before it, so the
  restart is the state at the window's end; the wrapper stops if the engine's steps weren't fixed.
- `tools/nutrient_unsteady.py` makes an unsteady plan for HEC's Nutrient Example, the test model;
  docs/water-quality.md has what was found about the engine and the restart tests.
- Water quality stops before running a window that isn't a whole number of its steps (the restart would miss the
  window's end) or a state with NaN, and each error path has a test.
- CSDMS's BMI conformance tests (bmi-tester, every stage, with its unit checks) in CI, on every push and each night,
  on three small examples of HEC's now in the repository (`tests/data/models`), with HEC-RAS 7.0.1's Linux engine
  taken out of HEC's installer; the suite runs there with the engine too. bmi-tester is pinned to CSDMS's main
  (e2d626a), whose checks know BMI 2.0's `points` grids, so none is left out.

## 0.1.1 (2026-12-10)

- **Rain in a restarted window is now exactly the unbroken run's.** HEC-RAS's step clock runs from each run's own
  start, and at a step ending on a series point it takes the next interval when the step's single-precision hours
  exceed the point's single-precision days times 24 (`plan.takes_next`). A window's period series (rain) now moves
  each point where the window would choose differently one second the unbroken run's way (`plan.as_unbroken`). FEMA's
  Brushy Creek model, restarted twice in its storm, is now bit-identical to the unbroken run; before, up to 50 of
  its 403,801 cells were more than a foot off. Needs a computation step of at least 2 s.
- `scripts/rain_probe.py` measures the rule on HEC's small 2D rain example; `scripts/nudge_rain.py` runs a plan with its rain
  nudged by a rounding step.
- docs/real-models.md corrected: the cells that were feet off came from the rain timing, not from the model.

## 0.1.0 (2026-12-09)

First version, in development.

- `HecRasBmi`: HEC-RAS unsteady flow (1D, 2D or both) under BMI 2.0, stepped one window at a time through HEC-RAS's
  restart files, every value in SI.
- Cross sections: water surface, flow, channel velocity, and RAS's cumulative flow volume (since the start and over
  the last update).
- 2D flow areas as one unstructured grid: cell water surface and depth, face velocity, each area's volume.
- Flow boundaries as an input (a constant flow over each update), with the water each put in.
- Inputs for stage boundaries, gate openings, groundwater interflow (the groundwater stage, with the exchange
  flow and volume as outputs) and rain on each 2D cell (plans with gridded rain), with each cell's rain and
  infiltration over the last update as outputs.
- The patcher cuts downstream and upstream stage hydrographs and groundwater stage series to the window; it had
  left them whole.
- Storage areas (water surface, volume, net inflow) and structures (flow, headwater and tailwater) for models
  linking 1D rivers to 2D and storage areas.
- Lateral and uniform lateral inflows as flow boundaries.
- A window's plan-HDF series times are snapped to whole seconds when re-timed to the window, so HEC-RAS assigns a
  1-minute rain series to its steps as in an unbroken run (it had kept the single-precision rounding of their old
  position).
- Each cell's rain and infiltration reported on plans with a precipitation hydrograph on a 2D area, not only on
  plans with gridded rain (rain is settable only on the latter).
- HEC-RAS's detailed computation log off in each window (over 100 MB a window for a linked model).
- `keep_results`, to keep each window's results.
- HEC's Linux engine run natively on Linux x86-64 or through Docker elsewhere.
- `tools/fetch_zip_members.py`: one model's files out of a large remote zip (FEMA's BLE models) by Range requests.
- `tools/graft_geometry.py`: stages a plan with the model's own 2D geometry tables when its terrain isn't at hand
  (HEC-RAS 7 can't rewrite an older geometry without it).
