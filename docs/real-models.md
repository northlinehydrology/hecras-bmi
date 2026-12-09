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
