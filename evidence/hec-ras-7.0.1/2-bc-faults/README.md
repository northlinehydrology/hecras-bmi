# 2. The `.bc##` Ras.exe 7.0.1 writes stops the water quality engine, on HEC's own example

Run Dec 12, 2026, 15:24 to 15:27, HEC-RAS 7.0.1 (`Ras.exe` `ce2ca395...fd72985`, `RasWaterQuality.exe`
`cedd73f3...82701`; full hashes in `../README.md`). The same failure is in every Ras.exe 7.0.1 run of water quality we
have (finding 1's six versions, 08:38 the same day: `../1-cell-length-zstrt/versions/*/compute_messages.txt`).

## What HEC documents

HEC doesn't document the `.bc##` format (the text file Ras.exe writes for `RasWaterQuality.exe`) that we have found.
The nearest thing is HEC's own example: the Nutrient Example as HEC ships it carries the `.bc01` an earlier HEC-RAS
wrote (`ras_steady_p01/WaterQualityExamp.bc01.as_shipped_by_HEC`), and that file has `Step Increment = 1` on the
line after `Output All Steps` and no `Kinetics Update Freq` line. The example is meant to run as shipped.

## What happens

Ras.exe 7.0.1, computing HEC's Nutrient Example as HEC ships it (steady plan p01, `Program Version=6.00`), writes a
`.bc01` (`ras_steady_p01/WaterQualityExamp.bc01.as_written_by_Ras.exe_7.0.1`) that:

1. has no `Step Increment = 1` after `Output All Steps =        F`, and
2. has `Kinetics Update Freq   = 0`.

Ras.exe then runs the engine on it, and the engine stops (Ras.exe's compute messages,
`ras_steady_p01/compute_messages.txt`):

```
*  Fatal Error - Opening reading input file: C:\hecras-bmi-ras\ras_steady_p01-2d953edb\WaterQualityExamp.bc01
Execution terminated
```

Ras.exe's exit code is 0, and so is the engine's after this fatal error, so from the command line the run looks
successful; only the messages and the missing `.wq01` show it wasn't.

Run directly on Ras.exe's plan HDF with each fault repaired alone and both (the two edits hecras-bmi's `Bc.fix()`
makes), the engine:

| `.bc##` | Steady plan p01 (HEC's example as shipped) | Unsteady plan p02 (`tools/nutrient_unsteady.py`) |
|---|---|---|
| as Ras.exe 7.0.1 wrote it | exit 0; `Fatal Error - Opening reading input file`; no `.wq01` | the same |
| `Step Increment = 1` added only | exit 164; `forrtl: severe (164): Program Exception - integer divide by zero` after reading the boundary conditions and met data | the same |
| `Kinetics Update Freq` 1 only | exit 0; `Fatal Error - Opening reading input file` | the same |
| both (`Bc.fix()`) | `Water Quality Simulation Complete`, 4 days | the same |

So the missing `Step Increment` line stops the engine reading the file, and with it in place, `Kinetics Update Freq
= 0` divides by zero. The value 1 is what hecras-bmi writes; we don't know what value HEC intends, or whether 0 is
meant to mean "every step".

`Kinetics Update Freq = 0` is in every `.bc##` Ras.exe 7.0.1 has written for us: plans saved as `Program
Version=5.00`, `5.10` and `6.00` (HEC's examples) and `7.00` (the Saline-Raisin study's plans, written by its build
scripts, not saved from the 7.0.1 interface). hecras-bmi's docs said "for plans older than 7.0"; that isn't
supported. We found no setting for it in the plan, `.w##` or `.w##.hdf` files. Whether a plan saved from the 7.0.1
interface gets another value hasn't been checked.

## Steps to reproduce

1. HEC's Nutrient Example as shipped (file hashes in `hec_nutrient_example.sha256`), copied, with the plan's old
   results removed (`.p01.hdf`, `.bc01`, `.wq01`, `.wq_msg01`, `.wqo`).
2. `Ras.exe -c "<folder>\WaterQualityExamp.prj" "<folder>\WaterQualityExamp.p01"` in Windows HEC-RAS 7.0.1.
3. Look at the `.bc01` it wrote, its compute messages (`Results/Summary/Compute Messages (text)` in the `.p01.hdf`)
   and the folder (no `.wq01`).
4. On copies of Ras.exe's `.p01.hdf`, run `RasWaterQuality.exe "<folder>\WaterQualityExamp.p01.hdf" 2>&1` with each
   version of the `.bc01` beside it; record the console output, the exit code and the `.wq_msg01`.
5. The same on the unsteady variant (Ras.exe's `.p02.hdf` and `.bc02` from finding 1's `base` version).

```sh
uv run python evidence/hec-ras-7.0.1/2-bc-faults/reproduce.py <HEC's Nutrient Example> work/evidence701/defect2 \
    --unsteady work/v070/probe/base
uv run python evidence/hec-ras-7.0.1/2-bc-faults/collect.py work/evidence701/defect2 <HEC's Nutrient Example>
uv run python evidence/hec-ras-7.0.1/check.py
```

(The work folder must be under the home folder when the engine runs in a Parallels VM; each run gets its own guest
folder.) The `.bc01` Ras.exe wrote today is byte-identical to the one it wrote for the same example on Dec 10, 2026,
and the unsteady `.bc02` to finding 1's and finding 3's.

## Files

- `ras_steady_p01/`: the plan and project files as run, the `.bc01` as HEC ships it and as Ras.exe 7.0.1 wrote it,
  Ras.exe's log and compute messages, and the `.wq_msg01` from Ras.exe's own run of the engine.
- `engine_p01/<version>/`, `engine_p02/<version>/`: the `.bc##` exactly as the engine read it (its SHA-256 is in
  `results.json`; `tests/test_evidence.py` checks it), the engine's console output (stdout and stderr; a complete
  run's progress lines are cut to the first and last 40, the whole log is in the archive) and its `.wq_msg##`.
- `results.json`: each run's exit code, whether it completed, the last lines of its output and messages, and the
  files it wrote. `sources.sha256`: every file of the run, the plan HDFs and the engine's outputs included
  (Ras.exe's `ras_steady_p01/WaterQualityExamp.p01.hdf` `10fa19fa...71b235c`; the unsteady `.p02.hdf`, finding 1's
  `base`, `7476bbe1...d35ce9`).
- `reproduce.py`, `collect.py`.
- The full runs and HEC's example as used: `hec-ras-7.0.1_defect2_bc-faults_runs.zip` (`../README.md`).
