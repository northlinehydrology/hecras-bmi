# Staging a new project

Status, Dec 11, 2026: in the package (`hecras_bmi.stage`, command `hecras-bmi-stage`), tested on HEC's Nutrient
Example (made unsteady) and on a study's own 13 km lidar-cut temperature reach (below).

## Why

The wrapper runs a plan that Windows HEC-RAS has already preprocessed. A study that builds its own model (a new
geometry cut from lidar, a plan, an unsteady flow file and a water quality file) has two steps between those files
and `HecRasBmi.initialize`, and until now each study did them by hand:

1. **Run the plan once in Windows HEC-RAS.** Only Ras.exe writes the geometry's tables for a new geometry, the plan's
   `.b##`, the geometry's `.x##` and, with water quality on, the `.bc##` and the water quality kinetics.
2. **Stage the plan's files** in the form the wrapper reads: the plan HDF without Windows' results, the engine's
   text files with LF line endings, and a `.bc##` with Ras.exe 7.0.1's faults repaired and, usually, the study's own
   boundary temperatures and weather written into it.

`hecras-bmi-stage` does both, the same way every time.

## Why in the package, not `tools/`

- A study installs hecras-bmi from PyPI (`uv run --with hecras-bmi==...`); `tools/` isn't in the wheel.
- The staging has to match the wrapper version that runs it: the `.bc##` repairs (`Bc.fix`), the series format
  (`Bc.set_series`), and what `initialize` expects beside the plan.
- Ras.exe runs through the same Windows path as the water quality engine (`windows.WindowsHost`): one
  implementation of the Parallels VM handling, its retries and its guest folders.

`tools/stage_model.py` (staging the test models) and `tools/graft_geometry.py` (FEMA's BLE models, whose terrain isn't
public) now stage through `hecras_bmi.stage` too.

## Use

```bash
hecras-bmi-stage build ras/model/Saline.prj data/ras/stage --plan 01 --plan 02 --series forcing.csv
```

copies the project folder to `data/ras/stage/windows`, runs plans 01 and 02 there in Windows HEC-RAS, and stages
each into `data/ras/stage/p01` and `p02`. The project folder itself isn't changed. Each staged folder holds:

| File | From |
|---|---|
| `<project>.p##.tmp.hdf` | Ras.exe's `.p##.hdf`, with its `Results` group removed. The geometry tables, the plan's boundary data and the water quality kinetics stay |
| `<project>.b##`, `<project>.x##` | Ras.exe's, with LF line endings (HEC's Linux engine reads LF) |
| `<project>.c##`, `<project>.g##.hdf` | Ras.exe's, if it wrote them |
| `<project>.bc##` | Ras.exe's water quality input, repaired (`Bc.fix`), with `--series` written into it |
| `model.toml` | a config `initialize` takes: the plan and, with water quality, `[water_quality] bc` |
| `stage.json` | what was staged: hecras-bmi's version, the source folder, each file's SHA-256, the `.bc` repairs, the series replaced, notes |

The steps run separately too:

```bash
hecras-bmi-stage compute data/win Saline 01 02              # Ras.exe -c, in place, on a folder the VM shares
hecras-bmi-stage stage data/win Saline 01 data/stage/p01 --series forcing.csv
hecras-bmi-stage series data/win/Saline.bc01                 # the keys --series takes
```

`stage` also takes a plan that was only preprocessed (`<project>.p##.tmp.hdf`, as ras-commander's `RasPreprocess`
leaves it); with `--engine` (default `$HECRAS_ENGINE`) a plan without geometry tables gets them once, from HEC's
Linux `RasGeomPreprocess`, instead of at every `initialize`. It won't replace an earlier staging's
`<project>.*` files without `--force`; other files in the folder are left alone.

From Python:

```python
from hecras_bmi import stage

staged = stage.build("ras/model/Saline.prj", ["01"], "data/stage", series={
    "Water Temperature at: Saline River Austin-Maple 13033": upstream,   # [(datetime, deg C), ...]
    "Saline: Short Wave": shortwave,                                     # [(datetime, W m-2), ...]
})
m = HecRasBmi()
m.initialize(str(staged["01"].toml))
```

### Series

`--series` is a CSV: a `time` column (`YYYY-MM-DD HH:MM`, in the plan's own clock), then one column per series,
headed by its key. `hecras-bmi-stage series <bc>` lists the keys:

- each boundary series by its label in the `.bc`: `Water Temperature at: <river> <reach> <RS>` for an upstream end,
  `... <RS> - <RS>` for a lateral inflow (other constituents likewise);
- each weather series as `<met dataset>: <series>`: `Air Temperature`, `Humidity` (vapour pressure, mb),
  `Short Wave` (W m-2), `Cloudiness` (0-1), `Wind Speed` (m/s), `Barometric Pressure` (mb), in the units the SI `.bc`
  holds them.

Lateral flows are the hydraulics' and can't be replaced here. A series must cover the `.bc`'s whole run (day 0 to
`Sim End`); points before the start are dropped, except the last one before it when no point falls on the start.
Values are written as the `.bc` holds them (12 characters, `Bc.set_series`). Per-window inputs through the BMI
(`boundary_water__temperature` and the met inputs) still replace these during a run.

## What Ras.exe does here (found)

- **`Ras.exe -c <project.prj> <plan file>`** runs one plan unattended: geometry preprocessing, unsteady hydraulics,
  post-processing and, with `Run WQNet` on, the `.bc##` and the water quality engine. It needs the plan's `Run UNet`
  on (checked first) and, for a new geometry, `Run HTab` on. It deletes the plan's previous results first; staging
  also removes the plan's old `.p##.hdf`, `.b##` and `.bc##` before the run, so whatever is there after was written by
  it.
- **Its own water quality run fails on 7.0.1's `.bc` fault** ("Fatal Error - Opening reading input file"), as it
  does on HEC's own example. The `.bc##` it wrote is what staging needs, and `Bc.fix` repairs it; `compute` notes the
  fault and goes on.
- **It runs in the guest's own disk.** The folder is copied to `C:\hecras-bmi-ras\<name>-<hash>` in the VM, run
  there and copied back. The hash, of the host path, keeps runs of different folders apart on a shared VM (the water
  quality engine's runs now get their own folders the same way, under `C:\hecras-bmi-wq`).
- **It can wait on a dialog**, invisibly, until killed. `compute` stops after `--timeout` seconds (default two
  hours) and stops its own Ras.exe by process id, found from its command line (which holds the run's own guest
  folder), with its child processes; any other Ras.exe in the VM is left alone. Windows 11 25H2 has no `wmic`, so
  the process list comes from PowerShell's CIM query, with its input closed.
- **What it writes beyond the plan.** The `.x##` holds the short identifier of the last plan run on that geometry
  (one line), and the plan HDF the time it was processed, the `.g##` file's modification time (`Geometry Time`) and
  the guest's project path. Nothing else differs between two runs of the same files.
- A plan's hydraulics that stop early in Windows HEC-RAS stop `compute` (the plan HDF's last output time is checked
  against the plan's end), with HEC-RAS's own compute messages.

## Tests

- **Unit** (CI, every platform): `tests/test_stage.py` stages `tests/data/projects/nutrient-unsteady-win`, Windows
  HEC-RAS 7.0.1's run of the unsteady Nutrient variant (`tools/nutrient_unsteady.py`), and checks every file
  against the run's own; the series, the CSV, the command line; `compute`'s checks with a stand-in for the VM; and
  the Windows runner's batch file, retries and timeout with a stand-in for `prlctl`.
- **The staged plan runs as Windows ran it** (CI, with HEC's Linux engine): the wrapper runs the staged Nutrient
  plan, and the cross sections' water surfaces and flows at hours 24, 48 and 96 are bit-identical to Windows
  HEC-RAS's own results in the run's `.p02.hdf`.
- **End to end in Windows HEC-RAS** (`HECRAS_BMI_WIN=1`, about 15 s in the VM): `build` on the project as built
  (`tests/data/projects/nutrient-unsteady`, never run) gives the same `.b02`, `.x01` and `.bc02`, byte for byte,
  and the same plan HDF, every dataset and attribute but when and where it ran and the `.g01`'s file time, as
  staging the recorded run. The
  water quality restart test (`scripts/wq_restart_test.py`, three daily windows against one) on that freshly staged
  plan gives 1.37e-8 deg C at day 3, as on the plan staged by hand.

### A study's own model

The Saline-Raisin study's 13 km lidar-cut temperature reach (Saline River, Austin Rd to Maple Rd; 88 cross sections,
an inline dam, 12 laterals, temperature by energy budget; saline-raisin-study 768939f) was staged by hand on
Dec 11, 2026 (its `ras/vm_compute.py` and `ras/stage.py`). From the committed project files, `build` on plan 01 (the
baseline; Ras.exe about 90 s in the VM), with the study's series passed through `set_series` (its Mohseni upstream
temperature, the plants' fixed temperatures, gridMET's hourly weather with 40% shade), gave:

- `.b01` and `.bc01` byte-identical to the study's staged files; the `.x01` differs only in the plan identifier
  line (the study ran three plans in one folder); the plan HDF and the geometry HDF identical in every dataset, and
  in every attribute but the processing time, the geometry file's time and the guest's project path;
- through the BMI, 99 days unbroken (Linux hydraulics, water quality in the VM, 60 s steps): water temperature at
  all 87 cells, and flow and water surface at all 88 cross sections, at the run's end, bit-identical to the
  study's own run.

## Limits

- Windows HEC-RAS 7.0.1 (`--ras` names another `Ras.exe`), natively on Windows or in a Parallels VM from macOS; the
  folder Ras.exe runs in must be under the folder the VM shares (the home folder by default).
- One plan per staged folder, as the wrapper takes it.
- Series are replaced for the whole run, not per window; series in U.S. customary `.bc` files are written as given,
  and the wrapper's water quality refuses those files for now.
