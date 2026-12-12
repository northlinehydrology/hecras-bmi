# 1. The water quality engine's cell length is `ZSTRT`, an elevation

Run Dec 12, 2026 (08:37 to 08:38 for the six HEC-RAS runs and twelve engine runs), HEC-RAS 7.0.1 (`Ras.exe`
`ce2ca395...fd72985`, `RasWaterQuality.exe` `cedd73f3...82701`; full hashes in `../README.md`), with
`tools/wq_cell_length_probe.py` as committed in 21ef693 (unchanged on main since).

## What HEC documents

The HEC-RAS 5.0 User's Manual, chapter 19 (water quality), "Water Quality Cells": water quality cells are bounded by
cross sections, and the water quality data editor's Show Table of WQ Cells lists each cell with its length, the
distance between its two cross sections. For HEC's Nutrient Example that table should list 420, 430 and 850 m for
the first three cells (not yet looked at in the 7.0.1 interface for this model: see "Not yet checked").

## What the engine does

In the engine's binary output (`.wq##`) each cell's record carries a length (a float32 after its upstream and
downstream stations), and each cell's `Volume` and `Surface Area` are the mean of its two faces' flow areas and top
widths times that length. The length is not the distance between the cross sections: it is
`Geometry/GeomPreprocess/XSEC Properties/ZSTRT` of the cell's upstream cross section in the plan HDF, the start
elevation of that cross section's property tables. On HEC's Nutrient Example the cells are 420 to 850 m long and the
engine takes them as 1,632.37 to 1,676.15 m: 28,122 m of cells against 13,600 m of channel.

## Steps to reproduce

1. HEC's Nutrient Example (HEC-RAS 6.6 example projects, `Water Quality/Nutrient Example`), made unsteady with
   `tools/nutrient_unsteady.py` (the project as used is `tests/data/projects/nutrient-unsteady`, and its text files
   are in `inputs/`): one reach of 18 cross sections, a rectangular channel 12.5 m wide, 17 cells, a constant
   0.75 m3/s inflow, three uniform laterals (+1, +1, -1 m3/s), normal depth downstream, 21 to 25 Aug 2000.
2. Six versions that differ only in the geometry text (`.g01`; each in `versions/<v>/`):
   `base` (as HEC's example), `ch2` (channel reach lengths doubled), `lr2` (overbank lengths doubled), `x3` (all three
   tripled), `dz-1500` and `dz+2000` (every station-elevation point 1,500 m lower, 2,000 m higher).
3. For each: delete the geometry HDF, run the plan in Windows HEC-RAS (`Ras.exe -c <prj> <p02>`: the geometry
   preprocessor, unsteady hydraulics and the `.bc02`). Ras.exe's own run of the engine stops on finding 2; the
   `.bc02` it wrote is identical in every version (`inputs/WaterQualityExamp.bc02.as_written_by_Ras.exe`).
4. Run `RasWaterQuality.exe <full path>\WaterQualityExamp.p02.hdf` on a copy of Ras.exe's own `.p02.hdf` with the
   `.bc02` repaired for finding 2 (`inputs/WaterQualityExamp.bc02.as_run_Bc.fix`: `Step Increment = 1` added,
   `Kinetics Update Freq` 1). Nothing else is changed.
5. Read each cell's length, `Volume`, `Surface Area` and `Water Temperature` from the `.wq02`, and `ZSTRT`, `ZMN`,
   `ZINC`, `SLGCH` and the property tables from the `.p02.hdf`.

The probe does all of it (Windows HEC-RAS 7.0.1 natively or in a Parallels VM; the work folder under the home folder,
which the VM shares), then this folder's files are taken from its output:

```sh
uv run python tools/wq_cell_length_probe.py tests/data/projects/nutrient-unsteady work/v070/probe --channel
uv run python evidence/hec-ras-7.0.1/1-cell-length-zstrt/extract.py work/v070/probe
uv run python evidence/hec-ras-7.0.1/check.py
```

`--channel` also runs the engine on a second copy of each plan HDF after hecras-bmi's correction
(`cell_length = "channel"`, `wq.set_cell_lengths`: every elevation the engine reads at a cell's upstream cross
section moved by the cell's channel length less its `ZSTRT`, so `ZSTRT` is the channel length and every depth the
engine looks up is unchanged). That run is hecras-bmi's, not HEC's; it is here as the check that the length alone
moves the result.

## Results

At the first cell (depth and surface area at the middle row, day 2), over the reach, and the last cell's temperature
at the end (`summary.csv`, `probe.json`; `check.py` recomputes them from `extracts.npz`):

| Version | `ZSTRT` (m) | Channel length (m) | Engine's length (m) | Surface area / 12.5 m (m) | Depth (m) | Water in the 17 cells, day 2 (m3) | Last cell at the end (C) | Same, after hecras-bmi's correction (C) |
|---|---|---|---|---|---|---|---|---|
| as HEC's example | 1676.15 | 420 | 1676.15 | 1676.13 | 0.211 | 140,044 | 17.90 | 14.84 |
| channel lengths doubled | 1676.15 | 840 | 1676.15 | 1676.13 | 0.264 | 171,346 | 17.82 | 17.89 |
| overbank lengths doubled | 1676.15 | 420 | 1676.15 | 1676.13 | 0.211 | 140,055 | 17.90 | 14.84 |
| all lengths tripled | 1676.15 | 1260 | 1676.15 | 1676.13 | 0.305 | 193,945 | 17.92 | 19.72 |
| every elevation 1,500 m lower | 176.15 | 420 | 176.15 | 176.15 | 0.211 | 12,967 | 13.49 | 14.84 |
| every elevation 2,000 m higher | 3676.15 | 420 | 3676.15 | 3676.11 | 0.211 | 309,435 | 20.04 | 14.84 |

- In all six versions every cell's recorded length equals its upstream cross section's `ZSTRT` (largest difference
  0.0 m), and differs from its channel length in every cell (in HEC's example by 782 to 1,256 m; at least 27 m, in
  `ch2`, where doubling made the channel lengths 840 to 1,700 m).
- Every cell's volume is the mean of its two faces' flow areas (from each cross section's own property table at its
  water surface, hourly) times `ZSTRT`: median deviation 0.001 to 0.016%, largest 0.51% (`dz+2000`). Its surface area
  is 12.5 m times `ZSTRT` within 0.0012% (single precision) at every row.
- Changing the reach lengths changes the hydraulics (depth 0.211 to 0.305 m) but not the engine's lengths. Moving the
  datum leaves the hydraulics as they were (depth to 0.1 mm) and moves every cell's length, volume and surface area
  with the elevation; the last cell's temperature at the end moves from 13.49 to 20.04 C (6.55 C).
- After the correction the engine's lengths are the channel lengths in every version and the three datums give the
  same temperature (14.84 C).
- `ZSTRT` is an elevation: it moves metre for metre with the datum (3,500.00 m between `dz-1500` and `dz+2000`).
  At the first cross section `ZSTRT` - `ZMN` is 0.147 m (`ZINC` 0.190 m).

On a real reach (the Saline-Raisin study's 18.9 km of the Saline River, 126 cells) `ZSTRT` runs 215 to 247 m against
channel lengths of 52 to 163 m; `docs/water-quality.md`, "Cell length (found)", has that case (not kept here).

## Files

- `extracts.npz`: per version and run (`<version>/<engine|channel>/<array>`): `ZSTRT`, `ZMN`, `ZINC`, `SLGCH`,
  `SLGV`, `len_left`/`len_channel`/`len_right` (18 cross sections); `engine_length` (17 cells); `days`, `volume`,
  `surface_area`, `depth`, `flow`, `temperature` at every output row (float32, as the engine wrote them);
  `xs_flow_area_hourly`, `water_surface_hourly` and `engine_rows_hourly` (the engine rows on the plan's hourly rows).
- `summary.csv`, `probe.json` (the probe's own record), `sources.sha256` (every full file the extracts came from,
  e.g. `base/WaterQualityExamp.p02.hdf` `7476bbe1...d35ce9`, `base/wq/WaterQualityExamp.wq02` `122daa8d...f947a`).
- `inputs/`: the plan, flow, water quality and project files and the `.bc02` as Ras.exe wrote it and as run.
- `versions/<v>/`: the `.g01` as edited, Ras.exe's `.x01` and `.b02`, Ras.exe's log and compute messages (its own
  engine run stopping on finding 2) and the engine's messages and console output for each run.
- `extract.py`: makes the above from a probe folder.
- The full probe folder: `hec-ras-7.0.1_defect1_wq-cell-length-zstrt_probe.zip` (`../README.md`).

## Not yet checked

- The 7.0.1 interface's Show Table of WQ Cells for this model (it should list 420, 430 and 850 m).
- HEC-RAS 6.x, and Ras.exe 7.0.2 (its `RasWaterQuality.exe` is byte-identical to 7.0.1's).
