# HEC-RAS 7.0.1 water quality: evidence

Proof, kept so it can be checked again and written up for HEC, of three things HEC-RAS 7.0.1's 1D water quality
(water temperature by energy budget) does that differ from what we expected, found while building hecras-bmi
(`docs/water-quality.md`). Each folder has a README with what HEC documents, what the programs do, the steps and
commands to reproduce it from HEC's public Nutrient Example, the results, and the files that carry them. Nothing here
has been sent to HEC.

| Folder | Finding | Status |
|---|---|---|
| `1-cell-length-zstrt/` | RasWaterQuality.exe takes each cell's length as its upstream cross section's `XSEC Properties/ZSTRT` (a property-table start elevation), not the distance between cross sections | reproduced, six geometry versions each preprocessed by HEC-RAS |
| `2-bc-faults/` | The `.bc##` Ras.exe 7.0.1 writes lacks `Step Increment = 1` and has `Kinetics Update Freq = 0`; the engine stops on it, on HEC's own example | reproduced Dec 12, 2026: each fault alone and both, on HEC's steady example as shipped and on the unsteady variant |
| `3-wq-start-later/` | `Ras.exe -c` ignores the plan's water quality start and end: the `.bc##` covers the hydraulics' period whatever they are | reproduced Dec 12, 2026 (the end too, which hadn't been noticed); through `Ras.exe -c` only, not the interface's Compute |

Checked and dropped: the property tables below an inline structure. hecras-bmi 0.7.0 reported that the engine read
each cross section's table one node upstream below a structure; that was our misreading of the order the tables are
written in, corrected in 0.9.1 (`docs/water-quality.md`, "Property tables below a structure"). Not a defect.

## Versions, as run

Windows 11 Pro 10.0.26200 (ARM64, x64 emulation) in a Parallels VM on an Apple silicon Mac; HEC-RAS 7.0.1 installed
from HEC's installer. SHA-256 read in the VM with `Get-FileHash`, Dec 12, 2026:

| File (`C:\Program Files (x86)\HEC\HEC-RAS\7.0.1\`) | Version | SHA-256 |
|---|---|---|
| `Ras.exe` | 7.00.0001 (28,303,360 bytes, 2026-06-01) | `ce2ca395c68c4ee17387376ea3a7152c24db483488dced4eb96a59e85fd72985` |
| `x64\RasWaterQuality.exe` | (no version resource; 3,577,344 bytes, 2026-04-16) | `cedd73f38dad506c389d22aaf31946a64e2b35b4892c1105ab6c32f422282701` |
| `x64\RasUnsteady.exe` | | `e1dbfd2fa1fc8f5f111207fbd9af274540ec1fd0c4b19745ceba24feb1966d05` |
| `x64\RasGeomPreprocess.exe` | | `4ff25afba3f07ab0872ebf1aad3e965615cbdb9ff5b6f985d2613762f4ff1791` |
| `x64\Kinetics Libraries\TemperatureEnergyBudget.dll` | | `c5a2e25f06dbd9729e635abf327d23a716061246daeae551ba33c1cee8346b21` |
| `x64\Kinetics Libraries\NSMI.dll` | | `8ba9049d32ae5b30525094262f2b4879aa1ed3d5737634f4882ed30d68e432d9` |

`RasWaterQuality.exe` has the same SHA-256 in HEC-RAS 7.0.2 (`docs/water-quality.md`), so findings 1 and 2's engine
side hold there; Ras.exe 7.0.2 hasn't been run. Not checked on 6.x.

HEC's data: the Nutrient Example from HEC's HEC-RAS 6.6 example projects
(https://github.com/HydrologicEngineeringCenter/hec-downloads/releases/download/1.0.33/Example_Projects_6_6.zip,
`Water Quality/Nutrient Example`); the SHA-256 of its files as used are in `2-bc-faults/hec_nutrient_example.sha256`.
The unsteady variant is `tests/data/projects/nutrient-unsteady` (made by `tools/nutrient_unsteady.py`).

## Check it

```sh
uv run python evidence/hec-ras-7.0.1/check.py        # re-reads the saved extracts and prints the key numbers
uv run pytest tests/test_evidence.py                 # asserts them, and the saved inputs' SHA-256 as run
```

Both need only numpy. To rerun the programs themselves you need Windows HEC-RAS 7.0.1 (natively or in a Parallels VM
through `hecras_bmi.windows`); the commands are in each README.

## The full runs (not in git)

Every file of each run, inputs and outputs (as HEC asks for with File > Zip Plan), is zipped and kept by Northline
outside the repository (not uploaded anywhere; available on request), with `SHA256SUMS` beside them:

| Archive | Bytes | SHA-256 | Holds |
|---|---|---|---|
| `hec-ras-7.0.1_defect1_wq-cell-length-zstrt_probe.zip` | 17,502,178 | `a041ebb4e783d2d1f54c4c98527781218966a9f9180a46ab9c15042177e7904d` | `probe/`: the six versions, each with Ras.exe's whole run (`.g01` as edited, `.p02.hdf`, `.g01.hdf`, `.b02`, `.x01`, `.bc02`, `.O02`, `.dss`, logs) and the engine's two runs (`wq/`, `wq_channel/`: plan HDF, `.bc02`, `.wq02`, `.wq02.hdf`, messages), and `probe.json` |
| `hec-ras-7.0.1_defect2_bc-faults_runs.zip` | 3,542,201 | `d1487e382f17b87399741316273ab62c99ad16786ad07c63d76bbf842267c6ac` | `defect2/` (Ras.exe's run of HEC's steady example and the eight engine runs, with every output) and `hec_nutrient_example/` (HEC's example as shipped) |
| `hec-ras-7.0.1_defect3_wq-start-later_runs.zip` | 6,370,919 | `66b8f5bb9d648da4e77c5a99e6a3d39893d6e58d3faeaa99abcc2bd9be0e708d` | `defect3/`: the five versions, Ras.exe's whole run and the engine's run on each |

Each folder's `sources.sha256` lists the SHA-256 of every full file its extracts came from, so a file in an archive
can be matched to what is recorded here.
