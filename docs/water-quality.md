# Water quality (water temperature)

Status, Dec 12, 2026 (0.8.0): in the BMI, tested on HEC's Nutrient Example and the Saline-Raisin study's reach
(below), with the engine's own cell hydraulics, heat terms and continuity summary readable, withdrawals tested, and the engine's cell length correctable (opt in,
`cell_length = "channel"`). What is marked **found** was read from HEC-RAS 7.0.1's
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
- **One binary for 7.0.1 and 7.0.2.** `RasWaterQuality.exe` in the VM's HEC-RAS 7.0.1 has the same SHA-256
  (`cedd73f3...82701`) as the 7.0.2 build whose `strings` the 0.6.0 design read, so what was read from 7.0.2's
  strings holds for 7.0.1: no `2D Flow Areas` path; the summary's header has `lateral` and `outflows` but no phrase
  "lateral outflow"; `ZMN ZSTRT ZINC` among the property table names (Dec 12, 2026).
- **Hydraulics from Linux are Windows'.** On the Nutrient model's unsteady plan, HEC's Linux engine gives
  bit-identical flows, water surfaces and lateral flows to Windows HEC-RAS (largest difference 0.0), and water
  quality on either gives the same restart, bit for bit.
- **Ras.exe can't drive it per window.** `Ras.exe -c` deletes the plan's results before it runs, so it can't run
  water quality on hydraulics computed elsewhere; it waits on dialogs (a run hangs, invisible, until killed); and it
  ignores the plan's water quality period (`WQ StartDate` to `WQ EndTime`): a later start or an earlier end gives a
  byte-identical `.bc##` covering the hydraulics' whole period (`evidence/hec-ras-7.0.1/3-wq-start-later`).
- **Two faults in Ras.exe 7.0.1's `.bc##`**, without which the engine fails on HEC's own example: the line after
  `Output All Steps` that the engine reads (`Step Increment = 1`) is missing (the engine stops: "Fatal Error -
  Opening reading input file"), and `Kinetics Update Freq` is written as 0 (an integer divide by zero, `forrtl:
  severe (164)`), for every plan we have run, `Program Version` 5.00 to 7.00 (0.10.0 and earlier said "for plans
  older than 7.0"; that wasn't supported). `Bc.fix()` repairs both. Each fault alone and both, on HEC's steady
  example as shipped and on the unsteady variant: `evidence/hec-ras-7.0.1/2-bc-faults`.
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
- **A lateral's water: its amount from the hydraulics, its direction from the `.bc##`.** The `.bc##` carries its
  own flow series for each lateral inflow (`Lateral Boundary Conditions`: `Lateral Uniform Lateral: <river> <reach>
  <RS> - <RS>` for a uniform lateral, `Lateral Point Lateral: <river> <reach> <RS>` for a point lateral), in the
  plan's units: m3/s in an SI `.bc##` (the probe's `1`, `.5` and `-1`, as the `.u##` gave them, while the `.b##` has
  `35.31467`, `17.65733` and `-35.3146` cfs: `tools/si_units_probe.py`). Found by Basin Ledger on the Saline-Raisin
  study's reach (Dec 11, 2026): 0.043 m3/s of 11 C dewatering set in the `.b01` alone moved the hydraulics and left
  the reach within 0.04 C of the baseline; with the same flow in the `.bc01` too, the cell below ran 2.5 C cooler, as
  the study's own plan with the flow in its `.u##`. 0.5.0 read this as "the engine takes a lateral's water from the
  `.bc##`". The withdrawal tests (below, 2c) refine it: the engine books as much water as the hydraulics carried
  through the lateral, and the sign of the `.bc##` series decides how, an inflow at the lateral's temperature
  boundary (positive) or an outflow at the cell's own temperature (negative). With the `.bc##` empty (0), the
  Saline lateral was booked as neither. So both files must agree, which the wrapper holds them to. An upstream flow
  hydrograph has no `.bc##` flow series (the engine takes it from the hydraulics), nor does a groundwater
  interflow; whether the engine carries a groundwater interflow's water at all hasn't been checked.
- **Output rows are step averages.** `.wq##.hdf`'s cell values, labelled at step times, are averages over the step,
  not states; the restart holds the state. The wrapper reports the restart's state.
- **The cell output file** (`.wq##.hdf`, read from the engine's output on the Saline and Bald Eagle models):
  `Concentrations/Time Date Stamp` (rows at `Output Interval` from the window's start, which is row 0), and per
  cell `Concentrations/WQ Cells/Constituents/<river, padded> <reach>/<RS up> to <RS down>`, time by constituent,
  float32, columns as `Constituent List` beside them; also `US Boundary` and `DS Boundary` series and, per
  constituent, `Concentrations/Constituents/<name>` (time by the boundary and cells). `wq.read_series` reads it by
  cell name.
- **The binary output** (`.wq##`, little-endian, read from 7.0.1's own files): a header of 32-character labels,
  each followed by its value (`FIRST TIME SERIES POINTER`, the first row's 4-byte word counted from 1; `TIME SERIES
  POINTER OFFSET`, a row's length in words plus one; `VERSION` 2008 1 11; `STARTING DATE`, 12 characters;
  `STARTING TIME`, 4; the numbers of storage areas, reaches and variable groups); the variable groups (`VG TIME
  SERIES OVERALL`: `Time` in `DOUBLE PRECISION DAYS`; `VG CROSS SECTIONS (XS)`: each variable's 32-character name and
  32-character units: the constituents, then `Depth` m, `Velocity` m/s, `Shear Velocity` m/s, `Flow` m3/s, `Slope`
  m/m, `Top Width` m, `Surface Area` m2, `Volume` m3, `Salinity` ppt, the met as the cells took it, the kinetics'
  derived variables, and the pathways asked for, each listed twice, the second column always 0); each reach (river
  and reach, 16 characters each, and its record count) and its records (a label, the cell number, the upstream and
  downstream station, 16 characters each or `US Boundary`/`DS Boundary`, 32 empty bytes and a float32: the cell's
  length, below); then `START OF TIME SERIES DATA` and the rows, each the time in days (float64) and every record's
  variables (float32). A reach's records are its upstream boundary, its cells in order and its downstream boundary;
  the boundary records carry the constituents, and their hydraulics are 3.4028235e38 (no value). No storage area
  group is written when the plan has none; one with storage areas hasn't been read. Each row's time is nominal (to
  the step), and the rows are the `.wq##.hdf`'s, at the same times, for hourly and 15-minute output. A cell's
  `Depth` is its `Volume` over its `Surface Area`, and its `Top Width` the downstream face's.
- **The engine's cell length is the cross section's `ZSTRT`, not the reach length.** The length in each cell's
  record, and the one its `Volume` and `Surface Area` use, is `Geometry/GeomPreprocess/XSEC Properties/ZSTRT` of the
  cell's upstream cross section: the start elevation of that cross section's property tables. Checked again in
  0.7.0 with every variant preprocessed by HEC-RAS itself, and an opt-in correction: below, "Cell length".
- **Output at every step.** `Output Interval` set to the step (in days, as Python's `repr`, so that 600 s is
  `0.006944444444444444`: twelve digits gave stamps such as 00:19:59 and an extra row) gives a row at every step in
  the binary output, with the same temperature as hourly output at the times both have (identical). In the
  `.wq##.hdf` at every step a row is left out and the stamps run a row ahead, so with `output_every_step` the
  wrapper reads the binary. `Output All Steps = T` also garbles the `.wq##.hdf`'s stamps and isn't used. At every
  step a cell's `Flow` is the hydraulics' a step earlier (within 0.002 m3/s on Nutrient); at hourly output it is the
  plan HDF's at the row's time.
- **Pathways.** Each kinetics library's `Pathways` table in the plan HDF (`Event Conditions/Water Quality/Kinetics
  Libraries/<library>/Pathways`: `Pathway Name`, `Output`) says which the engine writes; with `Output` = 1 it writes
  them to the binary output (above) and to the `.wq##.hdf` (`Pathway Fluxes`), at the `Output Interval`
  (`Pathway Time Step(d)` changes nothing that was seen). `TemperatureEnergyBudget` has twelve: `q_net`,
  `q_solar0`, `q_latent`, `q_sensible`, `q_longwave_up`, `q_longwave_down`, `TeqC`, `Ta-Tw`, `Esat-Eair`, `Wind
  Function`, `Richardson Number`, `Richardson Function`. The `.wq##.hdf` lists them with blank units. The heat terms
  are W m-2: `q_solar0` is the shortwave the cell took, equal to its `Solar Radiation` (W/m2) at every row and cell,
  and `q_net` = `q_solar0` + `q_longwave_down` + `q_longwave_up` + `q_latent` + `q_sensible` (within 5e-5 W m-2 on
  Nutrient), positive into the water (`q_longwave_up` and, mostly, `q_latent` are negative).
- **The continuity summary.** `System Summary = T` in the `.bc##` makes the engine print a water table to its
  message file, a row per step: the time in days (six decimals), the water in all cells, then over the step the
  reaches' inflows and outflows, the lateral inflows and outflows, and the continuity error, all m3, to six or four
  significant digits. The water in cells is the sum of the binary output's cell volumes at the same time (within
  6.4e-5 on Nutrient; a few rows take their hydraulics a step apart), so it carries the cell length above. Its
  continuity error is large while a run starts (444 m3 in Nutrient's first 600 s step, as the laterals ramp in from
  the restarted window's first row) and small after (within 2 m3 a step on day 2).
- **None of these changes a result.** Pathways, the summary, output at every step and `Output All Steps` each left
  the restart state bit-identical (Nutrient, and `scripts/wq_outputs_test.py`).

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

## Withdrawals (found)

A withdrawal is a negative flow on a point or uniform lateral inflow. hecras-bmi writes it with its sign into both
the `.b##` and the `.bc##`; a negative flow on any other flow boundary (an upstream end, an internal hydrograph, a
2D line) is refused. Tests on the unsteady Nutrient model, one day, fixed 600 s steps, through the BMI with the
continuity summary on, a withdrawal of 0.05 m3/s on the uniform lateral 13.18 - 12.75 (`scripts/wq_lateral_signs_test.py`,
Dec 12, 2026):

- **2a. Heat leaves at the cell's temperature.** With the lateral's temperature boundary set to 0 C and to 40 C,
  the two runs' temperatures are identical at every cell (largest difference 0.0 C). The withdrawal changes the
  reach (by up to 3.74 C against the run without it, as less water carries the inflow's heat), but the boundary
  temperature of a withdrawal plays no part: the engine takes water out at the temperature of the cell it leaves.
- **2b. The engine books it as a lateral outflow.** The summary's lateral outflows are 630 m3 a step with the
  withdrawal and 600 without (the model's own -1 m3/s lateral at 5.95 - 5.10): 30 m3, which is 0.05 m3/s times
  600 s, at every step after the first hour. Lateral inflows are unchanged (600 m3). In the first hour of the first
  window the laterals ramp in, as the first hydraulic row has them at 0.
- **2c. Amount from the hydraulics, direction from the `.bc##`** (by hand, with the files edited after the BMI
  wrote them, since the BMI refuses files that disagree). The withdrawal in the `.b02` only (the `.bc02` series
  positive): the engine booked it as a lateral inflow of -30 m3 a step at the boundary's temperature (inflows 570
  m3, outflows 600), and temperatures differed from the run with both files negative by up to 1.10 C. The
  withdrawal in the `.bc02` only (the `.b02` positive, 1 m3/s): the 600 m3 a step the hydraulics carried in were
  booked as an outflow of -600 m3, cancelling the other lateral's 600 (outflows about 0), and temperatures differed
  by 0.88 C. So the engine's lateral volume is the hydraulics', and its treatment follows the `.bc##`'s sign.
- **2d. A withdrawal larger than the river** (0.80 m3/s against an upstream inflow of 0.75 m3/s; 60 s steps, as at
  600 s the engine's Courant limit cut the step to 197 s and the wrapper stopped). HEC-RAS 7.0.1 doesn't stop it: it
  ran to the end, reported an overall volume accounting error of 432.9% (61,000 m3), and the flow below the lateral
  settled at 0.031 m3/s, so it took water the reach didn't have. The water quality engine ran too, booking the full
  withdrawal (108 m3 a 60 s step from the second hour), with a continuity error of 532 m3 in its first step and 15 m3
  in its last. At 0.74 m3/s (just under the inflow) HEC-RAS's volume error was 0.62% (13,740 m3) and the engine's
  about 6 m3 a 60 s step. Neither engine caps a withdrawal at what the river carries; the caller must
  (Basin Ledger's design: a share of the previous day's flow, or a passby flow).

## Plans with 2D areas (found)

HEC-RAS 7.0.1's water quality is 1D. To see what it does on a plan with 2D areas, `tools/linked_temperature.py`
added water temperature (energy budget, met as in `tools/bald_eagle_temperature.py`, kinetics from the Nutrient
Example) to HEC's linked 1D/2D Bald Eagle plan (`BaldEagleDamBrk` p13, "PMF with Multi 2D Areas": a river linked by
lateral structures to three 2D areas and three storage areas), cut to one day, and it was run in Windows HEC-RAS
7.0.1 (`hecras-bmi-stage compute`, Dec 12, 2026):

- Ras.exe ran the hydraulics and wrote a `.bc13` for the 1D river alone: 192 faces and 191 cells, no junctions, the
  upstream end and the seven laterals; nothing for the storage areas, the 2D areas or the lateral structures that
  join them. Its own water quality run stopped on the `.bc##` fault above.
- The engine, given that `.bc13` repaired, read it and then stopped reading the hydraulics: "Number of storage
  areas in hydrodynamics file does not match the number in the geometry preprocessor file. recompute the
  hydrodynamics", "Error reading hydrodynamics information". The geometry tables
  (`Geometry/GeomPreprocess/Storage Areas/NSAC`) count six, the three storage areas and the three 2D areas; the
  results have three storage areas.

So water quality doesn't run on a plan with 2D areas in 7.0.1, and hecras-bmi refuses `[water_quality]` on one at
`initialize`, naming its 2D areas and the engine's message. A plan whose 2D areas are joined to the river would also
leave the water that passes through them out of the heat budget, if it ran.

## Cell length (found)

HEC-RAS 7.0.1's water quality engine takes a cell's length as `ZSTRT`, the start elevation of its upstream cross
section's property tables, where HEC's documentation has the distance between the cell's cross sections (the
HEC-RAS 5.0 User's Manual, chapter 19: cells are bounded by cross sections, and the water quality editor's Show
Table of WQ Cells lists that distance as each cell's length). Found in 0.6.0 by editing the plan HDF; checked again
for 0.7.0 with every change made in the geometry and preprocessed by HEC-RAS itself (Dec 12, 2026).

**The probe** (`tools/wq_cell_length_probe.py`): HEC's Nutrient Example made unsteady (one reach, 18 cross sections,
a rectangular channel 12.5 m wide, 17 cells of 420 to 850 m). Each version edits only the `.g01`, deletes the
geometry HDF and runs the plan in Windows HEC-RAS (`Ras.exe -c`: geometry preprocessor, unsteady hydraulics, the
`.bc02`); the engine then runs on Ras.exe's own `.p02.hdf`. At the first cell, and over the reach:

| Version | `ZSTRT` (m) | Channel length (m) | Engine's length (m) | Surface area / 12.5 m (m) | Depth (m) | Water in cells, day 2 (m3) | Last cell at the end (C) | With `cell_length = "channel"` (C) |
|---|---|---|---|---|---|---|---|---|
| as HEC's example | 1676.15 | 420 | 1676.15 | 1676.13 | 0.211 | 140,044 | 17.90 | 14.84 |
| channel lengths doubled | 1676.15 | 840 | 1676.15 | 1676.13 | 0.264 | 171,346 | 17.82 | 17.89 |
| overbank lengths doubled | 1676.15 | 420 | 1676.15 | 1676.13 | 0.211 | 140,055 | 17.90 | 14.84 |
| all lengths tripled | 1676.15 | 1260 | 1676.15 | 1676.13 | 0.305 | 193,945 | 17.92 | 19.72 |
| every elevation 1,500 m lower | 176.15 | 420 | 176.15 | 176.15 | 0.211 | 12,967 | 13.49 | 14.84 |
| every elevation 2,000 m higher | 3676.15 | 420 | 3676.15 | 3676.11 | 0.211 | 309,435 | 20.04 | 14.84 |

- Changing the reach lengths changes the hydraulics (deeper water on a flatter channel) but not the engine's
  lengths; the overbank lengths change nothing here (the water stays in the channel).
- Moving the whole model to another datum leaves the hydraulics as they were (depth to 0.1 mm) and moves every
  cell's length, volume and surface area with the elevation, and the last cell's temperature at the end by 6.5 C.
- In every version each cell's volume is the mean of its two faces' flow areas times `ZSTRT` (within 0.02% in the
  median, 0.51% at most) and its surface area the mean of their top widths times `ZSTRT`, exactly. Over the reach
  the engine holds 28,122 m of cells against 13,600 m of channel.
- `ZSTRT` is an elevation: `ZMN` (the lowest point) plus the table's first increment, moving metre for metre with
  the datum. The engine also reads it as one: it finds a cross section's flow area and top width at its water
  surface from the table's start (`ZSTRT`) and step (`ZINC`), so rewriting `ZSTRT` alone (as 0.6.0's experiment
  did) moves the lookup too and is not a clean test of the length. The engine's strings name `ZSTRT` and `ZINC`
  twice where it reads `XSEC Properties`, and not `SLGCH` or `SLGV`. They also name the cross section attributes'
  `Len Left`, `Len Channel` and `Len Right`, but in 0.6.0 doubling the reach lengths in the plan HDF (`SLGCH`,
  `SLGV`) and in the `.x##` changed nothing in its output, bit for bit.

The probe's inputs, the engine's messages, extracts of the arrays above and a check that asserts them are in
`evidence/hec-ras-7.0.1/1-cell-length-zstrt`.

Whether HEC intends this isn't known. It bears on the heat budget through
the time water spends in each cell: depth (volume over surface area) is unchanged, so a cell's heating rate is too,
but the water spends `ZSTRT` / length as long in each cell, so it comes closer to the weather's equilibrium
temperature over the reach than the river allows. Cells in high country are too long, cells near sea level too short.

### The correction: `cell_length = "channel"` (opt in)

```toml
[water_quality]
cell_length = "channel"         # default "engine": HEC-RAS's files as they are
```

By default (`"engine"`) the engine runs on HEC-RAS's files as they are: results byte-for-byte HEC-RAS 7.0.1's (on
Saline over 3 days, 0.7.0's kept `.wq##.hdf` datasets, binary outputs and restarts are identical to 0.6.0's). With
`"channel"`, in each window's copy of the plan HDF only (never the plan itself), `wq.set_cell_lengths` moves every
elevation the engine reads at each cell's upstream cross section by the cell's channel length less its `ZSTRT`: the
`XSEC Properties` elevations (`ZSTRT`, `ZMN`, `ELV`, `Z_OB_Store` and the others that are set), the elevation column
of the property table the engine reads there, and the water surface at every row. So `ZSTRT` is the channel length
and every depth, flow area and top width the engine looks up stays as it was (to single precision). After the run
the wrapper reads the lengths back from the engine's output and stops if they aren't the channel's.

The length is the channel's: the sum of `SLGCH` (the geometry's channel lengths, as the preprocessor holds them) from
the cell's upstream face to its downstream face, so a merged cell gets all its reaches. The channel is where the water
is at the low flows a temperature study is about, and it is the length HEC-RAS's hydraulics use for the channel's
storage. A cell whose water spreads onto an overbank with a different length is still sized by the channel length;
`wq.cell_lengths(hdf, layout)` gives both lengths for a plan.

Tested:
- The probe (above): with the correction the engine's volumes are the mean face areas times the channel length
  (within 0.1%), surface areas to 0.01 m in 420 m, depths and flows as before (the reach's water about 69,400 m3 in
  every version with the example's lengths), and the three datums give the same temperature (the last column), as
  they should.
- `scripts/wq_cell_length_test.py` runs a plan through the BMI both ways and checks that the engine took the channel
  lengths, that its volumes and surface areas are the mean face areas and top widths at the window's water surfaces
  times them (most cells within 0.1%, as for `ZSTRT` in 0.6.0: a few cells with the water near the bottom of their
  tables interpolate differently), and that depth and flow are unchanged. Nutrient (2 days, 600 s): all 408 values
  within 0.1%; depth within 1.7e-4; the reach's water 69,399 m3 against the engine's own 140,099; the last cell 1.70 C
  cooler on average (up to 3.30 C). Saline-Raisin reach (126 cells, 60 s steps; the baseline and
  dewatering plans, 3 days and 99 days from 24 Jun 2025): the engine took the channel lengths; each cell's volume
  and surface area are HEC-RAS's own times its channel length over its `ZSTRT` within 0.04% at every hourly output;
  depth within 4e-6 and flow the same; 98.4 to 99.2% of volumes within 2% of the mean face area times the length,
  and the reach's water within 0.2%. (The share within 0.1% falls from 98% in June to 77% at September's low water,
  in HEC-RAS's own run against `ZSTRT` exactly as in the corrected one: cells with the water near the bottom of
  their tables.)
- Unit tests: the lengths, the elevations moved and nothing else in the file (byte for byte), depths kept, the
  default leaving HEC-RAS's file untouched, and a refusal when the engine's output doesn't show the channel lengths.
- bmi-tester, every stage, on Nutrient with `cell_length = "channel"`.

The engine's Courant limit uses its cell length too, so shorter cells lower it: on Nutrient the engine's own step went
from about 50 to 13 minutes. A step under the old limit may not be under the new one; the wrapper stops when the
engine's steps aren't fixed.

**On the Saline-Raisin study's reach** (18.9 km, 126 cells, the Saline River Dam as an inline weir), `ZSTRT` runs
from 215 to 247 m and the channel lengths from 52 to 163 m: the engine holds 29,468 m of cells against 18,750 m of
river, and about 1.8 times the water (298,037 m3 against 163,475 on the first day). 99 days from 24 Jun 2025, baseline
(p01) and dewatering (p03), hourly temperatures (`scripts/wq_cell_length_test.py`):

| Place (cell) | Baseline mean, HEC-RAS's length (C) | Baseline mean, channel length (C) | Channel - HEC-RAS's, hourly (C) | Dewatering cooling, daily means, HEC-RAS's length: mean / max (C) | The same, channel length (C) |
|---|---|---|---|---|---|
| Below the campus outfall (18097 - 17947) | 21.24 | 20.93 | -2.44 to +2.92 | 2.58 / 4.09 | 2.56 / 4.03 |
| Austin Rd (13147 - 12997) | 22.11 | 21.73 | -3.19 to +2.79 | 0.43 / 0.83 | 0.73 / 1.19 |
| Dell Rd (10747 - 10597) | 22.45 | 22.03 | -2.86 to +2.41 | 0.24 / 0.44 | 0.46 / 0.81 |
| Maple Rd (247 - 97, below the weir) | 22.67 | 22.44 | -2.40 to +2.08 | 0.00 / 0.10 | 0.04 / 0.11 |
| Reach mean | 22.34 | 21.99 | -4.26 to +4.12 (any cell) | 0.44 | 0.60 |

The water is 0.35 C cooler over the reach on average with the channel lengths, and the largest difference in a
cell's daily mean is 2.1 C. Next to the outfall the dewatering cooling is about the same either way; downstream it
lasts further with the channel lengths (Dell Rd's mean cooling 0.46 C against 0.24), since the water reaches each
place in less time and has less time to come back to the weather's temperature. Over the first 3 days alone the
reach means were 25.04 and 25.09 C. Maple Rd is below the weir; the engine reads its own property tables there,
as everywhere (below).

## Property tables below a structure (found)

The engine reads each cross section's own property table, below an inline structure too. 0.7.0 reported otherwise
(that below a structure it read each cross section's table one node upstream); that was a misreading of the order in
which HEC-RAS writes the tables, corrected in 0.9.1 (Dec 12, 2026).

**How HEC-RAS writes them.** The preprocessor writes one table (`Geometry/GeomPreprocess/Property Tables/XSEC Info`)
per cross section, in the cross sections' order (the order of `Geometry/Cross Sections/Attributes` and of the
`XSEC Properties` arrays), then one per inline structure; bridges get none. They are not in the order of
`Node Info` (where a structure sits between its cross sections). Checked by each table's lowest elevation and top
width against its own cross section's station-elevation points:

| Model (preprocessed by HEC-RAS) | Nodes | Cross sections | Tables | The j-th table is the j-th cross section's | Tables after the cross sections' |
|---|---|---|---|---|---|
| Saline-Raisin study, plans 01 and 03 (an inline weir at RS 6480) | 128 | 127 | 128 | all 127 start at its lowest point (within 0.0002 m); the next node's, none | one, starting at 230.62 m: the weir's crest |
| HEC's Bald Eagle 1D (10 bridges, an inline weir at RS 81500) | 189 | 178 | 179 | all 178 start at its lowest point exactly | one, starting at 657.0 m: the weir's crest |
| HEC's Mixed Flow (no structures) | 153 | 153 | 153 | all 153 | none |

(On Bald Eagle, 19 tables' top widths differ from the bare station-elevation points: ineffective flow areas and
levees near bridges, which the tables include. Their lowest elevations are their own.) `tests/test_wq.py` checks
Bald Eagle's.

**What the engine reads** (`tools/wq_structure_tables_probe.py`). HEC's Nutrient Example made unsteady (18 cross
sections, a rectangular channel 12.5 m wide), with inline weirs added and the channel widened or narrowed below
each, so every cross section's own width is known and differs from its upstream neighbour's across a weir. Each
version edits only the `.g01`; Windows HEC-RAS runs the whole plan (`Ras.exe -c`) and the engine runs on Ras.exe's
own `.p02.hdf`. A cell's surface area over the engine's length is the mean of its two faces' top widths as the
engine looked them up:

| Version | Tables (cross sections + weirs) | Cells whose width is the mean of their own cross sections' | ... of the cross sections one node upstream |
|---|---|---|---|
| no weir, 12.5 m throughout | 18 | 17 of 17 | (the same) |
| a weir between RS 7.65 and 6.8; 30 m below it | 19 (18 + 1, last) | 17 of 17 (7.65 - 6.8: 21.25 m; 6.8 - 5.95: 30.00 m) | 0 (they'd give 12.5 and 21.25 m) |
| two weirs, between RS 9.35 and 8.5 and RS 4.25 and 3.4; 12.5, 25 and 6 m | 20 (18 + 2, last, in order) | 17 of 17 (9.35 - 8.5: 18.75; 8.5 - 7.65: 25.0; 4.25 - 3.4: 15.5; 3.4 - 2.55: 6.0 m) | 0 |

So a structure doesn't offset the tables, and two don't compound. Bridges and culverts write no table here, so
they can't offset them either (Bald Eagle's 10 bridges; not run through the engine).

**The 0.7.0 misreading.** It took the 128 tables to be one per node in `Node Info` order and mapped each cross
section to its table through `NODE2ICS/ICS2NODE`. Below the weir that compared each cross section with its
downstream neighbour's table. The engine's top widths matched the j-th table for the j-th cross section at 119 of
the 126 cells (the rest near the bottom of their tables), which is each cross section's own; at RS 6410, 7.88 m is
its own table's top width and 9.75 m is RS 6247's. `cell_length = "channel"` was right as built: it moves the j-th
table for the j-th cross section, its own. Nothing in the wrapper's results changes.

## BMI variables

| Variable | Grid | Units | |
|---|---|---|---|
| `channel_water__temperature` | water quality cells (points) | degC | the state at the window's end |
| `boundary_water__temperature` | temperature boundaries (points): upstream ends and lateral inflows | degC | **input** and output; a lateral inflow at a set temperature is a point source of heat |
| `atmosphere_bottom_air__temperature` | met datasets (points) | degC | **input** and output |
| `atmosphere_bottom_air_water~vapor__partial_pressure` | met datasets | Pa | **input** and output (the `.bc`'s humidity: vapour pressure) |
| `land_surface_radiation~incoming~shortwave__energy_flux` | met datasets | W m-2 | **input** and output |
| `atmosphere_clouds__area_fraction` | met datasets | 1 | **input** and output |
| `atmosphere_bottom_air_flow__reference_height_speed` | met datasets | m s-1 | **input** and output |
| `atmosphere_bottom_air__pressure` | met datasets | Pa | **input** and output |
| `channel_water__volume` | water quality cells | m3 | the engine's cell volume at the window's end (its binary output's row there; NaN if it wrote none); uses the engine's cell length (above), or the channel's with `cell_length = "channel"` |
| `channel_water_surface__area` | water quality cells | m2 | the engine's cell surface area at the window's end, as the volume |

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

## The engine's own outputs

Three settings in `[water_quality]` ask the engine for more than temperature; none changes a result.

```toml
pathways = ["q_net", "q_solar0", "q_longwave_down", "q_longwave_up", "q_latent", "q_sensible"]
summary = true                  # the water continuity table, a row per step
output_every_step = true        # output at every computation step, not the .bc's Output Interval
```

- **`HecRasBmi.wq_hydraulics(window=-1)`** returns `(times, values)`: `values` holds `volume` (m3),
  `surface_area` (m2), `flow` (m3 s-1) and `depth` (m), each `[time, cell]` in the cells' order, from the engine's
  binary output, single precision. They are the engine's: its volume and surface area use its cell length (above),
  not the geometry's (unless `cell_length = "channel"`), and its flow is the downstream face's. Times as `wq_series`. Always available.
- **`HecRasBmi.wq_pathways(window=-1)`** returns `(times, {name: values[time, cell]})` for the pathways named. The
  energy budget's heat terms are W m-2, positive into the water, and `q_net` is the sum of the other five.
- **`HecRasBmi.wq_summary(window=-1)`** returns `(times, columns)`, a row per step, from the message file:
  `cells`, `reach_in`, `reach_out`, `lateral_in`, `lateral_out` and `error`, m3 (over the step, except `cells`).
- **`output_every_step`** writes a row at every step (600 s: 144 a day); `wq_series` then reads the binary output,
  since the engine's `.wq##.hdf` drops a row at that interval. On Saline's 60 s steps that is 1,440 rows a day of
  126 cells and 16 or more variables, about 12 MB a day through the VM share.
- With `keep_wq = true` each window's binary output (`<project>.wq##.<start>`) and message file
  (`<project>.wq_msg##.<start>`) are kept beside its `.wq##.hdf`, and these methods read any window.
- `hecras_bmi.wq.read_output(path, layout)` and `read_summary(path)` read the files outside the BMI.

`scripts/wq_outputs_test.py` runs a plan with these off and on and checks: the state at each window's end
bit-identical, the temperatures equal at the shared times, `q_net` equal to its parts, the summary's water equal to
the cells' volumes. On Nutrient (two daily windows, 600 s steps): bit-identical, temperature differences 0.0,
`q_net` within 4.9e-5 W m-2 of its parts (from -206 to 589 W m-2), the summary within 6.4e-5 of the volumes.
On the Saline-Raisin study's plan 03 (two daily windows, 60 s steps, 1,440 rows a day of 126 cells): the same, the
summary within 6.6e-5, the engine's continuity error from -2.2 to 30 m3 a step on day 1 and 1.3 to 7.6 on day 2. Its
heat terms on 25 Jun 2025, averaged over the day and the reach: `q_net` 54 W m-2 (-326 to 290), `q_solar0` 99
(to 256), `q_longwave_down` 425, `q_longwave_up` -434, `q_latent` -26 (to -157), `q_sensible` -10 (-100 to 6).
With these off, 0.6.0 runs Saline bit-identical to 0.5.0: `scripts/saline_lateral_test.py` over 3 days under both,
the 792 datasets of the kept `.wq##.hdf` files and the restart files identical (Dec 12, 2026).

## Series over an update (found)

`set_series` (0.8.0; README, "Series over an update"; `docs/hecras-notes.md`) gives a flow or a boundary water
temperature as points over the next update. With water quality:

- **A lateral's series goes into the `.bc##` too**, as its constant does: each point as the hydraulics take it (the
  `.b##`'s eight characters in cfs, converted to m3/s, then twelve characters), days from the window's start, the
  last value held over the run's steps past the window's end. An upstream end's flow isn't written there: the engine
  takes it from the hydraulics.
- **A temperature series goes into the boundary's `.bc##` series** (twelve characters, days). Where none is set, the
  boundary keeps the value `set_value` holds or its own series. A caller mixing its own water into a boundary's
  (decision 1.3 of the HEC slots' design: the stated heat at its rate, water with none stated at the boundary's own
  temperature) reads the boundary's own series from `plan_series`.
- **Points inside a run of equal values are left out of the `.bc##`.** The engine doesn't interpolate between two
  equal values exactly: on the SI Nutrient model a constant boundary temperature and lateral written as 25 hourly
  points ended the day up to 9.9e-14 deg C away from the same constants written as two (1.1e-14 with one extra point
  at the window's end), in the cells next to the boundary. Leaving the interior points of such a run out writes the
  same series, and a constant as a series is then the constant held, bit for bit.
- **Points must be on the hydraulics' output interval.** The engine reads an upstream end's flow from the hydraulics'
  output rows, and books a lateral's water as the hydraulics carried it (above, "Withdrawals", 2c), so between rows it
  sees the series only as the rows give it. On the output interval the two engines see the same hydrograph.

Tested in the VM with `scripts/wq_series_test.py` (two daily windows; the upstream inflow, a lateral and the upstream
end's temperature set; Dec 12, 2026), on the SI Nutrient plan (600 s steps, the point lateral at 8.5) and the
Saline-Raisin study's plan 01 (60 s steps, the dewatering's lateral 18247 to 18097), each with `cell_length`
"engine" and "channel":

- **Constants as series:** the inputs held with `set_value`, given as two-point series and as hourly series: the
  water quality state at each window's end, its series, the engine's continuity summary and every hydraulic result
  bit-identical, in all four.
- **A varying series** (the inflow 30% up and down over the day, the lateral from -0.5 to 2.5 times its held flow, so
  a withdrawal part of the day, the temperature 15 C plus and minus 4 C, hourly):
  - each window's `.bc##` lateral series is its `.b##` series converted, point for point, and the temperature series
    is the one set;
  - HEC-RAS's flow at the upstream cross section at each output is the series, and the engine's flow in the first
    cell is the hydraulics' at every shared time (difference 0);
  - the engine books the lateral's water each step at the series' flow at the step's end (its continuity summary
    against the held run, from the first window's second hour): within 0.5 m3 a 600 s step on Nutrient and 0.094 m3
    a 60 s step on Saline, which is the summary's printed digits (four to six); the step's mean would be off by up to
    1.4 m3 on Nutrient;
  - the first cell's temperature follows the boundary's: up to 3.9 C from the held run on Nutrient, 4.0 C on Saline.

## Limits

- Water quality needs Windows: natively, or a Parallels VM from macOS (`prlctl`). Each window starts the engine
  once; in the VM on an Apple silicon Mac under x64 emulation that is seconds to tens of seconds.
  Parallels fails to start commands, or drops them partway, when the Mac is busy; those are tried again (`windows.py`).
- SI-unit `.bc##` files only, for now. 1D only: a plan with 2D areas is refused (above).
- **The engine's cell length** is its cross section's `ZSTRT`, not the reach length (above, "Cell length"): its
  volumes and surface areas are scaled by that ratio in every cell. By default the wrapper runs HEC-RAS's files as
  they are; `cell_length = "channel"` corrects it, with the channel length for every cell, overbank flow included.
- Neither HEC-RAS nor the water quality engine caps a withdrawal at the river's flow (above, 2d).
- The binary output of a plan with storage areas isn't read yet (`channel_water__volume` and the surface area stay
  NaN there, and `wq_hydraulics` raises).
- The step must stay under the cells' Courant limit for the whole run.
- The template `.bc##` comes from one Windows HEC-RAS run of the plan with water quality on (Ras.exe, the
  interface).
