# Staged examples

Four of HEC's HEC-RAS 7.0.1 example projects, staged by `tools/stage_model.py` (each plan's `.b##`, geometry
`.x##` and preprocessed plan HDF, as the engine reads them), kept here so CI can run HEC-RAS on them:

- `baldeagle-1d`: HEC's BaldEagle example, plan 01 (5.6 MB)
- `mixed-stage`: MixedFlow (1D Unsteady Flow Hydraulics), plan 02 (1.4 MB)
- `groundwater`: GroundwaterInterac (Applications Guide example 22), plan 01 (0.4 MB)
- `nutrient-si`: HEC's Nutrient Example (HEC-RAS 6.6 example data, SI units) made unsteady with an upstream inflow,
  three uniform and one point lateral, a groundwater interflow and a downstream stage hydrograph
  (`tools/si_units_probe.py`), plan 02, with Ras.exe's `.bc02` (0.9 MB)
- `nutrient-early` and `nutrient-late`: HEC's Nutrient Example made unsteady (`tests/data/projects/nutrient-unsteady`),
  plan 02 run twice by Windows HEC-RAS 7.0.1 (`Ras.exe -c`) and staged, ending after 2 days (`Simulation
  Date=21AUG2000,0000,23AUG2000,0000`) and after 4 (as built), with Ras.exe's `.bc02`, for saving under one end and
  loading under a later one (0.8 and 0.9 MB)

HEC-RAS and its examples are by the U.S. Army Corps of Engineers' Hydrologic Engineering Center. The 2D examples
are too large to keep here; stage them with `tools/stage_model.py`.
