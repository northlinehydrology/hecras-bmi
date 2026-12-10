# Changelog

## Unreleased

- CSDMS's BMI conformance tests (bmi-tester, every stage, with its unit checks) in CI, on every push and each night,
  on three small examples of HEC's now in the repository (`tests/data/models`), with HEC-RAS 7.0.1's Linux engine
  taken out of HEC's installer; the suite runs there with the engine too. bmi-tester is pinned to CSDMS's main
  (e2d626a), whose checks know BMI 2.0's `points` grids, so none is left out.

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
