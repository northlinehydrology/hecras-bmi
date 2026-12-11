# Projects for staging

HEC's Nutrient Example (HEC-RAS 6.6 example projects, `Water Quality/Nutrient Example`), made unsteady by
`tools/nutrient_unsteady.py`, for `tests/test_stage.py` (`docs/staging.md`):

- `nutrient-unsteady`: the project as built, input files only, never run (plan 02 is the unsteady plan; plan 01 is
  HEC's steady one) (0.2 MB)
- `nutrient-unsteady-win`: what Windows HEC-RAS 7.0.1 (`Ras.exe -c`) wrote for plan 02 and staging reads: the plan
  HDF with Windows' results, `.b02` and `.x01` (0.9 MB). Its `.bc02` is `../wq_nutrient_unsteady.bc02`.

HEC-RAS and its examples are by the U.S. Army Corps of Engineers' Hydrologic Engineering Center.
