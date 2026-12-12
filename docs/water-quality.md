# Water quality (water temperature)

Status, Dec 12, 2026: in the BMI, tested on HEC's Nutrient Example and the Saline-Raisin study's reach (below). What is marked **found** was read from HEC-RAS 7.0.1's
own files and programs, or measured by running them.

## Why

A coupled basin study needs river temperature where heat goes in (a plant's discharge, a warm tributary) and how it
recovers downstream at low flow. HEC-RAS computes that in 1D with a full energy budget, on its own hydraulics. The
wrapper steps it a window at a time alongside the hydraulics, takes each boundary's water temperature and the weather
from a driver, and gives back temperature in each water quality cell.

## How a window runs

1. **Hydraulics on Linux**, as for every window (`plan.py`, HEC's `RasUnsteady`).
2. **The water quality input**, written by `wq.py` from a template: `<project>.bc##`, the text file Ras.exe hands
   the water quality engine. Ras.exe writes it once for the plan's full simulation (one Windows HEC-RAS run of the
   plan with water quality on); each window is cut from it.
3. **The water quality engine on Windows**: `RasWaterQuality.exe <project>.p##.hdf`, on a copy of the window's
   results HDF, natively on Windows or in a Parallels Windows VM through `prlctl exec` (the run folder on the shared
   home; the guest copies it to its own disk, runs and copies back).
4. **The state at the window's end** from the engine's restart file, which also seeds the next window.

## What HEC-RAS 7.0.1 has (found)

- **A separate engine, Windows only.** `x64\RasWaterQuality.exe`, with its kinetics in `x64\Kinetics Libraries\`
  (`TemperatureEnergyBudget.dll`, `NSMI.dll` and others). HEC ships no Linux build of it. It needs the Visual C++
  runtime and Intel Fortran's; HEC-RAS's own interface (Ras.exe), to write the template, also needs the Visual C++
  2010 x64 runtime for its HDF5 programs.
- **Its command line**: one argument, the plan's results HDF, full path (seen in the process list while Ras.exe ran
  it). It reads `Geometry/GeomPreprocess` and the unsteady results from that HDF, and `<project>.bc##` beside it. It
  writes `.wq_msg##` (messages), `.wq##` (binary results), `.wq##.hdf` (cell concentrations) and, when asked,
  `<project>.p##.wqrst` (a restart). On the Nutrient model it ran 4 days in about 15 s in the VM.
- **Hydraulics from Linux are Windows'.** On the Nutrient model's unsteady plan, HEC's Linux engine gives
  bit-identical flows, water surfaces and lateral flows to Windows HEC-RAS (largest difference 0.0), and water
  quality on either gives the same restart, bit for bit.
- **Ras.exe can't drive it per window.** `Ras.exe -c` deletes the plan's results before it runs, so it can't run
  water quality on hydraulics computed elsewhere; it waits on dialogs (a run hangs, invisible, until killed); and it
  ignored a water quality start later than the hydraulics' start.
- **Two faults in Ras.exe 7.0.1's `.bc##`**, without which the engine fails on HEC's own example: the line after
  `Output All Steps` that the engine reads (`Step Increment = 1`) is missing, and for plans older than 7.0
  `Kinetics Update Freq` is written as 0 (an integer divide by zero). `Bc.fix()` repairs both.
- **The `.bc##` format** (text, CRLF): a header (`SI Units`, `Sim Start (days)`, `Sim End (days)`, `Sim
  StartDate`, `Sim StartTime`, `Max time step(sec)`, output and restart settings, transport and dispersion); the
  water quality faces (at cross sections) and cells (between them); for unsteady hydraulics the results file and
  `Hydrodynamics date diff`; junctions; mass injections; initial conditions per constituent in 8-character fields,
  ten a line; boundary series (`<constituent> at: <river> <reach> <RS>`, laterals `... <RS> - <RS>`); lateral
  flows; per met dataset air temperature, humidity (as vapour pressure, mb: below), shortwave (a 10-minute table
  when computed), cloudiness, wind and pressure; each cell's met dataset. Series are (day, value) pairs, a
  20-character day (8 decimals) and a 12-character value, four pairs a line, days from `Sim StartDate`.
- **Humidity in the `.bc##` is vapour pressure in mb**, whatever humidity unit the `.w##` file states: Ras.exe
  converts it when it writes the `.bc##`, and the engine reads what Ras.exe wrote. A dew point of 3.9 deg C
  (`Constant Value=3.9`, `Constant Units= 4` in the `.w01`) is written as `8.0755` in the Nutrient model's SI
  `.bc02` and in Bald Eagle's U.S. customary `.bc01` alike, and 15 deg C as `17.0535` in the Saline River study's;
  both are Tetens' saturation vapour pressure at the dew point (6.108 exp(17.27 T / (T + 237.3)) mb: 8.0755 and
  17.0535). So anything that writes a `.bc##`'s humidity series itself writes vapour pressure in mb, not the
  `.w##`'s unit. (HEC's manuals could not be read for this; the conversions above are Ras.exe 7.0.1's own.) The
  wrapper's input, `atmosphere_bottom_air_water~vapor__partial_pressure`, is that vapour pressure in Pa (the `.bc`
  value times 100).
- **The restart file** (`.wqrst`): a 26-byte header (`Version 4.0 March 2008`), the constituent names in 32-byte
  fields, the cell count (int32), then each cell's constituents as float64. It holds the full state in double
  precision. But the engine doesn't read it: Ras.exe starts a run from one by writing it into the `.bc##`'s initial
  conditions, as text in 8-character fields. HEC-RAS's own restarts round the state that way, and so do the
  wrapper's (`Bc.set_initial`, the closest value that fits 8 characters).
- **When a restart is written.** At the first computation step that starts at or after `Restart SimTime`, and only
  if the run goes on past it; never at `Sim End`. Steps don't land on the restart time. So a window runs one step
  past its end and asks for the restart half a step before it: with fixed steps that is the state at exactly the
  window's end.
- **Fixed steps.** The engine's step is the smaller of `Max time step(sec)` and the cells' Courant limit. A window
  must run fixed steps for its restart to fall on its end, so the step (`step` in the TOML) must be under the
  Courant limit; the wrapper checks the engine's message file (`Minimum Time Step` = `Maximum Time Step`) and stops
  if not.
- **Hydraulics only to the window's end.** A window that runs one step past the end of its hydraulics writes the
  same restart as one on longer hydraulics (Nutrient model, day 1: identical), so each water quality window runs on
  its own hydraulic window.
- **Output only from day 0.** The engine writes cell output (`.wq##.hdf`) only when `Sim Start` is 0. A window
  therefore starts on its own date (`Sim StartDate`, `Sim StartTime`) with every series shifted to it.
- **Kinetics come from the plan HDF.** The engine reads the kinetics libraries (`Event Conditions/Water Quality`)
  from the plan HDF it is given, and stops ("No kinetics libraries are specifed") without them. A plan
  preprocessed without water quality lacks them; the `.p##.hdf` of the Windows run that wrote the `.bc##` has them,
  and the wrapper copies them into each window's hydraulics (`kinetics` in the TOML).
- **A restarted hydraulic window's first row is incomplete.** HEC-RAS writes the window's starting row with water
  surface and flow from the restart file, but lateral flows as 0 and velocities not yet computed. The water quality
  engine reads it, so the wrapper copies that row from the previous window.
- **A lateral's inflow comes from the `.bc##`, not from the hydraulics.** The `.bc##` carries its own flow series
  for each lateral inflow (`Lateral Boundary Conditions`: `Lateral Uniform Lateral: <river> <reach> <RS> - <RS>`
  for a uniform lateral, `Lateral Point Lateral: <river> <reach> <RS>` for a point lateral), in the plan's units:
  m3/s in an SI `.bc##` (the probe's `1`, `.5` and `-1`, as the `.u##` gave them, while the `.b##` has
  `35.31467`, `17.65733` and `-35.3146` cfs: `tools/si_units_probe.py`). The engine takes the lateral's water from
  that series. Found by Basin Ledger on the Saline-Raisin study's reach (Dec 11, 2026): 0.043 m3/s of 11 C
  dewatering set in the `.b01` alone moved the hydraulics and left the reach within 0.04 C of the baseline; with the
  same flow in the `.bc01` too, the cell below ran 2.5 C cooler, as the study's own plan with the flow in its
  `.u##`. An upstream flow hydrograph has no `.bc##` flow series (the engine takes it from the hydraulics), nor
  does a groundwater interflow; whether the engine carries a groundwater interflow's water at all hasn't been
  checked.
- **Output rows are step averages.** `.wq##.hdf`'s cell values, labelled at step times, are averages over the step,
  not states; the restart holds the state. The wrapper reports the restart's state.
- **The cell output file** (`.wq##.hdf`, read from the engine's output on the Saline and Bald Eagle models):
  `Concentrations/Time Date Stamp` (rows at `Output Interval` from the window's start, which is row 0), and per
  cell `Concentrations/WQ Cells/Constituents/<river, padded> <reach>/<RS up> to <RS down>`, time by constituent,
  float32, columns as `Constituent List` beside them; also `US Boundary` and `DS Boundary` series and, per
  constituent, `Concentrations/Constituents/<name>` (time by the boundary and cells). `wq.read_series` reads it by
  cell name.

## Test models

- **HEC's Nutrient Example** (HEC-RAS 6.6 example projects, `Water Quality/Nutrient Example`): Chester Creek, one
  reach of 18 cross sections (17 water quality cells), SI units, temperature by energy budget plus nutrients (NSM I,
  nine constituents), a diurnal inflow temperature and three lateral inflows with their own temperatures. HEC's plan
  is steady; `tools/nutrient_unsteady.py` adds an unsteady plan (a constant inflow, the three laterals as uniform
  lateral flows, normal depth downstream; 21-25 Aug 2000) so that the hydraulics are windowed too.
  `tests/data/wq_nutrient_unsteady.bc02` is Ras.exe's `.bc02` for it. To stage it for the tests: run the variant
  once in Windows HEC-RAS 7.0.1 (Compute, water quality on) for its `.b02`, `.x01` and `.bc02`; take its
  `.p02.hdf` as `.p02.tmp.hdf` with the `Results` group removed; put the four files in `work/models/nutrient-wq`.
  `HECRAS_BMI_WQ=1 uv run pytest tests/test_wq.py` then runs the restart test (about 2 minutes in the VM).
- **The SI units probe** (`tools/si_units_probe.py`, staged as `tests/data/models/nutrient-si`): the Nutrient
  variant with a point lateral, a groundwater interflow and a downstream stage hydrograph too, for the `.b##` and
  `.bc##` units and the lateral series' names.
- **The Saline-Raisin study's reach** (18.9 km of the Saline River, SI, 126 cells, temperature by energy budget;
  github.com/northlinehydrology/saline-raisin-study, BSD-3). `scripts/saline_lateral_test.py` runs its plan 01 with
  the study's construction dewatering (0.04296 m3/s at 11 C) set on an empty lateral through the BMI, against its
  plan 03, which has the same flow in its unsteady flow file, in daily windows with 60 s water quality steps: over 3
  days the two are bit-identical at every hour and cell (Dec 12, 2026), and the cell below the lateral runs 1.79 C
  cooler on average than plan 01's own (0.68 to 2.50 C). With 0.4.0, the same flow reached the hydraulics as 0.0012
  m3/s and the water quality engine not at all. `HECRAS_BMI_SALINE=<study>/data/ras/stage uv run pytest
  tests/test_wq.py` runs it (2 days).
- **Bald Eagle Creek with temperature** (`tools/bald_eagle_temperature.py`): HEC's 1D unsteady example with water
  temperature by energy budget. Its `.bc01` (U.S. customary units) is the next test; see below.

## Restart tests (found)

The standard is the hydraulics': a stepped run reproduces the unbroken run, bit for bit where the restart carries
the whole state, and otherwise within what the restart's own rounding gives.

1. **Water quality alone in windows** (Nutrient, unbroken hydraulics, fixed 600 s steps). Three days unbroken vs a
   day-1 restart then two days: largest temperature difference at day 3, 5.0e-13 deg C (mean 1.2e-13); other
   constituents within 2e-6 of their units. The 8-character initial conditions round temperature by up to 4.6e-6
   deg C at day 1, and the flow carries that out of this short reach within the window.
2. **Both in windows, through the BMI** (`HecRasBmi` with `[water_quality]`, `scripts/wq_restart_test.py`): three
   days as one window against three daily windows, hydraulics and water quality both restarted, fixed 600 s steps.
   Hydraulics bit-identical. Temperature at day 3 within 1.4e-8 deg C of the unbroken run; the other eight
   constituents within 3.1e-6. The first try gave 3.3e-3 deg C: a restarted hydraulic window's first output row
   (its start) has the water surface and flow but not the lateral flows (0) or velocities, and the water quality
   engine reads that row. The wrapper now takes that row from the previous window's last row, the same instant
   (`WqWindows._carry_start`); cumulative series, which count from each run's start, are left alone.
3. **Bald Eagle** (U.S. customary units, 178 cells, temperature only; scratch run with `wq.py`'s units check
   bypassed): two days as one window against two daily windows, hydraulics and water quality restarted, fixed
   20 s steps (the flood wave's Courant limit cut 300 s steps to 27-101 s). Temperature at day 2 within 3.6e-5 deg C
   of the unbroken run (mean 5.5e-6). Here the hydraulic restart itself is close, not exact (1D Bald Eagle: water
   surface within 0.001 ft, flows single precision in the restart file; `docs/restart-tests.md`), and temperature
   carries that. Its `.bc01` holds `SI Units = F` with the met and temperatures in deg C and mb as entered; whether
   the engine reads wind and the hydraulics' units as expected is not yet checked, so `wq.py` still refuses
   non-SI files.

4. **Each window's series, joined** (Nutrient, as in 2, `keep_wq = true`, Dec 11, 2026): the three daily windows'
   `wq_series`, joined, against the unbroken window's at the same times, 288 rows (15-minute output) at 17 cells.
   Same times, no repeats; temperature within 4.8e-6 deg C, about two units in the last place of the engine's
   single-precision output at 20 deg C. Day 3's state still within 1.4e-8 deg C (1.37e-8), as before the series was
   read: reading and keeping the output changes nothing.

Stated tolerance, where the hydraulics restart bit for bit: temperature within 1e-5 deg C of the unbroken run at each window's end (the restart's
8-character rounding, at most half a unit in the last place of an 8-character field: 5e-6 deg C for temperatures
from 10 to 100). In a reach that keeps its water longer than a window, these roundings add up, at most 5e-6 deg C a
window. Where the hydraulic restart is only close (1D models whose restart keeps flows in single precision), temperature
also carries the hydraulics' differences: 3.6e-5 deg C after two days on Bald Eagle.

## BMI variables

| Variable | Grid | Units | |
|---|---|---|---|
| `channel_water__temperature` | water quality cells (points) | deg_C | the state at the window's end |
| `boundary_water__temperature` | temperature boundaries (points): upstream ends and lateral inflows | deg_C | **input** and output; a lateral inflow at a set temperature is a point source of heat |
| `atmosphere_bottom_air__temperature` | met datasets (points) | deg_C | **input** and output |
| `atmosphere_bottom_air_water~vapor__partial_pressure` | met datasets | Pa | **input** and output (the `.bc`'s humidity: vapour pressure) |
| `land_surface_radiation~incoming~shortwave__energy_flux` | met datasets | W m-2 | **input** and output |
| `atmosphere__cloud_cover_fraction` | met datasets | 1 | **input** and output |
| `atmosphere_bottom_air_flow__speed` | met datasets | m s-1 | **input** and output |
| `atmosphere_bottom_air__pressure` | met datasets | Pa | **input** and output |

- **Cells** are points midway between the cross sections at their ends, named `river/reach/RS - RS`.
  Temperature boundaries are named `river/reach/RS` (upstream) or `river/reach/RS - RS` (laterals), at the cross
  section or midway along the lateral. Met datasets are named as in the plan, at the middle of the cells they cover.
- **Lateral flows.** A flow set through `boundary_water__volume_flow_rate` on a lateral inflow is written into the
  window's `.bc##` lateral series too (since 0.5.0), as the hydraulics take it (the `.b##`'s eight characters in cfs,
  converted to m3/s, then the `.bc##`'s twelve characters), with its sign, and the window's `.bc##` is read back to
  check it. At `initialize`, each lateral's `.bc##` series is checked against its `.b##` series, converted, within
  1% (Ras.exe 7.0.1 writes some `.b##` values to three digits: `9.42E-02` for 0.094290 cfs); a model whose two
  disagree beyond that, or a lateral set through the BMI that has no `.bc##` series, is refused. hecras-bmi 0.4.0
  and earlier wrote the `.b##` only, so the water quality engine never saw a flow set through the BMI.
- **Inputs** replace their series over each following window with the value, constant, until set again; NaN goes
  back to the plan's own series. Values are taken as the `.bc` holds them (12 characters) and read back that way.
  Before the first update, inputs read as their series' first value. A constant over a day flattens the diurnal
  cycle of air temperature and shortwave; a driver that has them hourly should run hourly windows.
- **Other constituents** (nutrients, dissolved oxygen) run and restart with temperature but aren't offered as
  variables yet (`wq_series` reads them).
- **Humidity** is the vapour pressure in Pa: not relative humidity, not dew point, not mb. Convert first (from a dew
  point T in deg C, Tetens' 610.8 exp(17.27 T / (T + 237.3)) Pa is what Ras.exe uses). Negative values are refused.

## Each window's series

`channel_water__temperature` is the state at the window's end. The engine also writes each window's output at the
`.bc`'s `Output Interval` (hourly, for example), in `run_dir/wq/<project>.wq##.hdf`, which the next window replaces.

- **`HecRasBmi.wq_series(window=-1, constituent="Water Temperature")`** returns `(times, values)`: `times` in
  seconds since the plan's start (as `get_current_time`), every output time after the window's start up to and
  including its end; `values[time, cell]`, cells in the order of `channel_water__temperature`'s grid, deg C for
  temperature (other constituents in the `.bc`'s units). The window's start row (the carried state, or the
  template's initial conditions in the first window) and any row past the end (the window runs one step on) are
  left out, so windows joined end to end give one series with no repeats. Values are the engine's single precision
  output, step averages.
- **`keep_wq = true`** in `[water_quality]` keeps each window's `.wq##.hdf` as
  `run_dir/wq_results/<project>.wq##.<start, YYYYmmddTHHMM>.hdf` (as `keep_results` keeps the hydraulics), records it
  in the window's `windows[k]["wq_results"]`, and lets `wq_series(k)` read any window, not only the last.
  `hecras_bmi.wq.read_series(path, layout)` reads a kept file outside the BMI.

Why a method and a file rather than a BMI variable: a BMI variable is one value per element of its grid at the
model's current time, which is how a coupler such as Basin Ledger reads it; `get_var_nbytes` must be the grid's size
times the item size, which CSDMS's conformance tests check. A series has a time dimension that a BMI grid can't
describe, and a flattened layout would change size with the window's length and give a coupler a variable it can't
map. So the window-end state stays the variable, and the series sits beside the BMI, as `object_ids` does, read
from the engine's own file. Neither changes a result: the series is read after the window has run, from the file
the engine wrote.

Joined daily series reproduce the unbroken run's: the Nutrient model's restart test (below) compares them.

## Limits

- Water quality needs Windows: natively, or a Parallels VM from macOS (`prlctl`). Each window starts the engine
  once; in the VM on an Apple silicon Mac under x64 emulation that is seconds to tens of seconds.
- SI-unit `.bc##` files only, for now. 1D only (HEC-RAS 7.0.1's water quality is 1D).
- The step must stay under the cells' Courant limit for the whole run.
- The template `.bc##` comes from one Windows HEC-RAS run of the plan with water quality on (Ras.exe, the
  interface).
