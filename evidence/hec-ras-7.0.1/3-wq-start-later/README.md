# 3. `Ras.exe -c` ignores the plan's water quality start and end

Run Dec 12, 2026, 15:26 to 15:28, HEC-RAS 7.0.1 (`Ras.exe` `ce2ca395...fd72985`, `RasWaterQuality.exe`
`cedd73f3...82701`; full hashes in `../README.md`).

hecras-bmi's docs (Dec 11, 2026) recorded that Ras.exe "ignored a water quality start later than the hydraulics'
start", from an earlier run whose files weren't kept. This reproduces it, and finds the end ignored too.

## What HEC's files offer

A plan stores a water quality period of its own, apart from the hydraulics' `Simulation Date`: `WQ StartDate`,
`WQ StartTime`, `WQ EndDate`, `WQ EndTime` (HEC's Nutrient Example's plan has them). We expected a period inside the hydraulics' to set the `.bc##`'s `Sim StartDate`/`Sim StartTime` or
`Sim Start (days)` and `Sim End (days)`. We haven't found HEC's manual text on these settings; that is still to read.

## What happens

HEC's Nutrient Example made unsteady (`tests/data/projects/nutrient-unsteady`; hydraulics 21AUG2000 0000 to
25AUG2000 0000). Five versions differing only in the plan's four `WQ` date lines (`versions/<v>/WaterQualityExamp.p02`),
each run with `Ras.exe -c`:

| Version | Plan's water quality period | `.bc02` `Sim StartDate` / `Sim StartTime` | `Sim Start` / `Sim End` (days) | The engine ran (days) |
|---|---|---|---|---|
| control | 21AUG2000 0000 to 25AUG2000 0000 | 21AUG2000 / 0000 | 0 / 4 | 0 to 4 |
| later_start | 22AUG2000 0000 to 25AUG2000 0000 | 21AUG2000 / 0000 | 0 / 4 | 0 to 4 |
| earlier_end | 21AUG2000 0000 to 24AUG2000 0000 | 21AUG2000 / 0000 | 0 / 4 | 0 to 4 |
| later_start_earlier_end | 22AUG2000 0000 to 24AUG2000 0000 | 21AUG2000 / 0000 | 0 / 4 | 0 to 4 |
| later_start_1200 | 22AUG2000 1200 to 25AUG2000 0000 | 21AUG2000 / 0000 | 0 / 4 | 0 to 4 |

- The five `.bc02` files are byte-identical (SHA-256 `f234e07e...`, `results.json`), and identical to the one
  finding 1's probe got from the same plan that morning. Ras.exe left the plan's `WQ` lines as they were (it read
  them, or at least didn't rewrite them), and the plan HDF records no water quality period.
- With the `.bc02` repaired for finding 2, the engine runs the hydraulics' whole period in every version, and its
  binary outputs (`.wq02`) are byte-identical too.

## Steps to reproduce

```sh
uv run python evidence/hec-ras-7.0.1/3-wq-start-later/reproduce.py tests/data/projects/nutrient-unsteady \
    work/evidence701/defect3
uv run python evidence/hec-ras-7.0.1/3-wq-start-later/collect.py work/evidence701/defect3
uv run python evidence/hec-ras-7.0.1/check.py
```

For each version: copy the project, set the four `WQ` lines in the `.p02`, delete the plan's old results, run
`Ras.exe -c "<folder>\WaterQualityExamp.prj" "<folder>\WaterQualityExamp.p02"`, read the `.bc02`'s header, then run
`RasWaterQuality.exe` on a copy of the `.p02.hdf` with the `.bc02` repaired (`Bc.fix()`) and read the period of its
`.wq02`.

## Not yet checked

- The interface's Compute button, with the period set in the interface (only `Ras.exe -c` was run, with the period
  edited in the plan text).
- Whether the engine itself honours a later `Sim StartDate` or a nonzero `Sim Start (days)` when the `.bc##` has it
  (hecras-bmi writes its own windows that way; `docs/water-quality.md`, "Output only from day 0").
- HEC's manual on the water quality period.

## Files

- `versions/<v>/`: the plan as run, Ras.exe's log and its compute messages.
- `WaterQualityExamp.bc02.as_written_by_Ras.exe_every_version`: the `.bc02` (the same bytes in every version).
- `results.json`: each version's plan lines as run and after Ras.exe, the `.bc02` header and SHA-256, and the
  engine's first and last day and `.wq02` SHA-256. `sources.sha256`: every file of the five runs.
- `reproduce.py`, `collect.py`.
- The full runs: `hec-ras-7.0.1_defect3_wq-start-later_runs.zip` (`../README.md`).
