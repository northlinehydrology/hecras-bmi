# Staged examples

Four of HEC's HEC-RAS 7.0.1 example projects, staged by `tools/stage_model.py` (each plan's `.b##`, geometry
`.x##` and preprocessed plan HDF, as the engine reads them), kept here so CI can run HEC-RAS on them:

- `baldeagle-1d`: HEC's BaldEagle example, plan 01 (5.6 MB)
- `mixed-stage`: MixedFlow (1D Unsteady Flow Hydraulics), plan 02 (1.4 MB)
- `groundwater`: GroundwaterInterac (Applications Guide example 22), plan 01 (0.4 MB)
- `nutrient-si`: HEC's Nutrient Example (HEC-RAS 6.6 example data, SI units) made unsteady with an upstream inflow,
  three uniform and one point lateral, a groundwater interflow and a downstream stage hydrograph
  (`tools/si_units_probe.py`), plan 02, with Ras.exe's `.bc02` (0.9 MB)

HEC-RAS and its examples are by the U.S. Army Corps of Engineers' Hydrologic Engineering Center. The 2D examples
are too large to keep here; stage them with `tools/stage_model.py`.
