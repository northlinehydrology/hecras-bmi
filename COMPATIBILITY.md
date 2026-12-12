# HEC-RAS versions

hecras-bmi runs HEC's own Linux engine, unchanged. It relies on the file formats and behavior in
`docs/hecras-notes.md`: where the engine reads each boundary, how restart files are named and what they carry, and
which units the `.b##`, `.bc##` and results are in (7.0.1's `.b##` is U.S. customary in an SI plan too). HEC-RAS is closed source, so these are found by experiment for each version. A
version is supported only when that has been done and the suite passes on it.

| HEC-RAS | Engine | Status | Tested on |
|---|---|---|---|
| 7.0.1 (June 2026) | Linux, from the "with Linux" Windows installer | **In development** | macOS 14 arm64 through Docker (`rockylinux:8`, `linux/amd64`, Rosetta); HEC's Bald Eagle 1D and 2D examples, and SI 1D plans (HEC's Nutrient Example made unsteady, the Saline-Raisin study's reach). Linux x86-64 natively in CI (GitHub's ubuntu-latest): Bald Eagle 1D, the mixed-flow stage example, the groundwater interflow example and the SI Nutrient probe |
| 6.x | Linux download | Not tested | — |
| 2025 (alpha) | | Not tested: a new solver | — |

## Platforms

HEC's Linux engine is x86-64. It runs natively on Linux x86-64 (tested in CI on three small examples) and through Docker
elsewhere.
Windows HEC-RAS is needed once per model, to preprocess the plan (`hecras-bmi-stage`, natively or in the Parallels
VM below: `docs/staging.md`); running windows with the Windows engine is not supported yet.

Water quality (optional) runs HEC-RAS 7.0.1's Windows water quality engine, `RasWaterQuality.exe`, which has no Linux
build: natively on Windows, or on macOS in a Parallels Windows 11 VM (Apple silicon, x64 emulation) through
`prlctl exec`. Tested in the VM only, on SI-unit 1D models (HEC's Nutrient Example made unsteady, the Saline-Raisin
study's reach); `docs/water-quality.md`. 7.0.1's `RasWaterQuality.exe` is the same file as 7.0.2's (SHA-256
`cedd73f3...82701`). Found in it: each cell's length is taken as its cross section's `ZSTRT`, not the reach length
(`cell_length = "channel"` corrects it; off by default); below an inline structure each cross section's property
table is read one node upstream;
it stops on a plan with 2D areas; its `.wq##.hdf` is out by a row at an output interval of one step (the binary
`.wq##` isn't).
