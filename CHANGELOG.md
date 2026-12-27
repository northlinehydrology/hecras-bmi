# Changelog

## 0.13.3 (2026-12-27)

- Windows programs run through Parallels (`RasWaterQuality.exe`, `Ras.exe`) hold up on a busy Mac. `prlctl exec` failed
  to start 66 of 80 commands there, and 10 tries weren't enough: random failures to start are now tried up to 200
  times (`retries`), half a second apart. A run whose connection drops partway is run again from its beginning, up to
  3 times (`reruns`), and one cut off while its files were being copied back is reported.
- Fixed: a program that failed within 3 seconds was run up to 10 times. Its own exit code now comes back the first
  time.
- With the VM off, the error says so and gives Parallels' message; it was blank.

## 0.13.2 (2026-12-26)

- Fixed: `initialize` deleted whatever folder `run_dir` named. With `run_dir` the plan's own folder, or a folder that
  holds it, that was the model. It now replaces only a run folder hecras-bmi made (marked `.hecras-bmi`; run folders
  of earlier releases are known by their `.source.hdf`) or an empty one, and refuses any other with nothing touched.
- Fixed: with `overwrite`, `stage` into the folder it reads from and `build` with a `work` folder that holds the
  project deleted the project's files before reading them. Both are refused.

## 0.13.1 (2026-12-22)

- 0.13.0 was tagged but never published: the release's wheel check, which runs the tests against the installed
  wheel alone, failed because the standard names tests read `docs/standard-names.md`, which is not there. Those tests
  now skip when the page is absent, as the release and evidence tests do. 0.13.1 is 0.13.0 plus that skip; the
  changes below are in 0.13.1.

## 0.13.0 (2026-12-22)

- **Renamed: the variables now carry CSDMS Standard Names**, one name for one quantity across Northline's BMI
  wrappers (swatplus-bmi, hechms-bmi, epaswmm-bmi). 30 of the 45 names change; `docs/standard-names.md` lists each
  old name and its new one, and 13 names are now on the CSDMS registry. The main patterns: totals over time are
  `time_integral_of_` the rate, and over the last update `last-update_time_integral_of_` (`boundary_water__volume`
  is `boundary_water__time_integral_of_volume_flow_rate`, `..._volume_last_update` is
  `boundary_water__last-update_time_integral_of_volume_flow_rate`); cross sections are the registry's
  `channel_water...` (`channel_water_x-section__volume_flow_rate`); 2D cells are `model_grid_cell...`; storage areas,
  flow areas, internal lines and groundwater interflows are hyphenated (`storage-area_water__volume`); added water is
  `model_grid_cell_water~added__...`; cloud cover is `atmosphere_clouds__area_fraction` and wind
  `atmosphere_bottom_air_flow__reference_height_speed`. The old names are gone, with no aliases.
- **The precipitation totals are rain alone.** `atmosphere_water__time_integral_of_precipitation_leq-volume_flux`
  and its `last-update_` form (formerly `cell_water__precipitation_depth`) included the water added to a 2D cell,
  because HEC-RAS's precipitation depth does; they now leave it out, as the rain rate read back already did. The
  added water has its own totals, and the two together are HEC-RAS's precipitation, the value the totals held
  before.
- Temperature units are `degC`, as in the other wrappers, not `deg_C` (`channel_water__temperature`,
  `boundary_water__temperature`, `atmosphere_bottom_air__temperature`).
- A state saved by 0.12.0 or earlier is refused ("the variables or their grids differ"): the variable names
  changed. Save it again under 0.13.0.

## 0.12.0 (2026-12-20)

- **Withdrawals on a 2D area's internal line.** A negative `boundary_water__volume_flow_rate` is now taken on an
  internal 2D boundary line (one wholly inside a 2D area), as on a lateral; an upstream end, an internal hydrograph
  and a 2D area's outer line still refuse one. `internal_line(ind)` gives the line's cells and each one's share of its
  flow. HEC-RAS 7.0.1 splits the flow over the line's cells by length, wet or dry, and books a dry cell's share as
  taken though it isn't, so a window in which a cell of a line taking water goes dry (its minimum water surface within
  1 mm of its lowest point) raises `DryLineError` and doesn't advance: lower the flow and update again. Checked on
  Bald Eagle 2D plan 06 (docs/hecras-notes.md): a line inside a wet channel cell took exactly what was asked (36,000
  and 360,000 m3 a 2 h window), with the control's volume accounting error and a bit-identical restart.
  A new output, `internal_line_water__inflow_volume_last_update` (m3 per flow boundary), is the water an internal
  line's cells took from the rest of the area over the update, from HEC-RAS's face flows (positive from a face's first
  cell to its second; at -50 m3 s-1 on the channel cell its net inflow rose by 46 m3 s-1), the stream's flow where the
  line lies, for a coupled model's limit. `tools/internal_lines.py` adds lines to a project for Windows HEC-RAS to
  build; the new test model is baldeagle-2d-line.
- A state saved by 0.11.0 for a plan with an internal 2D line is refused ("the variables or their grids differ"):
  such plans now carry `internal_line_water__inflow_volume_last_update`. Save it again under 0.12.0. Other states load
  as before.

## 0.11.0 (2026-12-20)

- **Water added to 2D cells.** A new input, `cell_water__added_volume_flow_rate` (m3 s-1 per 2D cell, at least 0),
  for plans with gridded rain: each cell's rate over its plan area is added to its rain at every stamp of the window
  (the plan's stamps must cover the window), so a coupled model can put water onto a 2D cell (Basin Ledger's
  exchange with MODFLOW 6, its docs/design/ras2d-exchange.md). `cell_water__added_volume` (`_last_update`, m3) is
  what each cell was given as the plan HDF holds it (single precision); HEC-RAS's precipitation depth includes it,
  and the rain read back from `atmosphere_water__precipitation_leq-volume_flux` doesn't. Infiltration takes from it
  as from rain. A new output, `cell_surface__area` (m2), is each cell's plan area (`Cells Surface Area`). Checked on
  HEC-RAS 7.0.1 (Bald Eagle 2D, plan 06, 6 h, 2 m3 s-1 on 20 cells): HEC-RAS's precipitation on those cells rose by
  the water given (to 7e-8), nowhere else, and the 2D area's volume by that less what infiltration took on them,
  as HEC-RAS's volume accounting has it. Saved and restored with the run.
- A state saved by 0.10.x for a plan with 2D areas is refused ("the variables or their grids differ"): 2D plans
  now carry `cell_surface__area`, and with gridded rain the added-water variables. Save it again under 0.11.0. States
  for plans without 2D areas load as before.

## 0.10.0 (2026-12-12)

- **A saved run continues under a later end.** `load_state` takes a run saved under a plan in the same plan staged
  again by Ras.exe with only its end later, to run past the old end (as hechms-bmi 0.3.0 allows). The plan HDF,
  `.b##` and `.bc##` are now compared by content (`hecras_bmi.state`): a SHA-256 fingerprint of everything in each
  but the end (`Simulation End Time` and `Time Window`; `End Date/Time`; `Sim End`), the boundary series and two
  attributes Ras.exe writes whenever it processes a plan (`Event Conditions/Date Processed` and the plan's
  `Project Filename`); and every boundary series (the `.b##`'s, the plan HDF's under `Event Conditions/Unsteady/
  Boundary Conditions` and the `.bc##`'s) over the saved plan's span, point for point as the files hold them, saved
  in `values.npz`. One allowance: a constant Ras.exe writes as a point at each end of the plan may run on past the old
  end. The geometry (`.x##`, `.c##`), the kinetics and HEC's engine are still compared by SHA-256, and the settings,
  variables and grids as before. An earlier end, a series that differs inside the saved span and anything else that
  differs are refused, named. The saved state's format is 2; a state saved by 0.9.x (format 1) still loads, with
  every file byte for byte as before.
- Tested (`scripts/save_state_test.py --later`, and `--save-after` equal to `--windows` for a run saved at the old
  end): HEC's Nutrient Example, Bald Eagle 1D and the Saline-Raisin study's plan 01, each staged twice by Windows
  HEC-RAS 7.0.1 with two end dates (`docs/restart-tests.md`, "A later end"). Without water quality the continued run
  is bit-identical to the run unbroken on the later plan, and to the run unbroken on the saved plan over the span they
  share. With water quality (the VM, `cell_length` "engine" and "channel"), saved before the old end, it is
  bit-identical to the run unbroken on the later plan. On the Nutrient Example the window ending at the old end
  differs from the saved plan's own run there (nutrients and algae in its last 30 minutes; water temperature the
  same), because the water quality engine reads boundary series past a window's end and the saved plan's stop at it;
  a run saved at that end carries that window and then differs from the later plan's run by up to 0.0018 C. On
  Saline every case was bit-identical. To run past a plan's end with water quality, save before its last window.
- The gate groups' header in a `.b##` carries the count of the longest gate series; it is compared with the series.
- `tests/data/models/nutrient-early` and `nutrient-late`: the Nutrient Example staged to 2 and 4 days, for CI.

## 0.9.1 (2026-12-12)

- **Correction: below an inline structure the water quality engine reads each cross section's own property table.**
  0.7.0 reported that it read each one's table one node upstream. That was a misreading: HEC-RAS's preprocessor
  writes one table per cross section in the cross sections' order, then one per inline structure (bridges get none),
  not one per node in `Node Info` order, so the j-th table the engine reads for the j-th cross section is its own.
  Checked on HEC's Nutrient Example with one and with two inline weirs added and the channel's width changed below
  each, every version run through Windows HEC-RAS 7.0.1 (`tools/wq_structure_tables_probe.py`): every cell's top
  width is its own cross sections' (17 of 17 in each), none their upstream neighbours'; and on the Saline-Raisin
  study's plans and HEC's Bald Eagle (10 bridges and an inline weir), each table starts at its own cross section's
  lowest point and the structure's table comes last, at the weir's crest. Nothing in the code's behaviour changes:
  `cell_length = "channel"` already moved each cross section's own table. `docs/water-quality.md`, "Property tables
  below a structure", has the evidence and how the misreading happened; the README, `COMPATIBILITY.md` and
  `docs/hecras-notes.md` no longer list it as a limit.

## 0.9.0 (2026-12-12)

- **Saving and restarting.** `HecRasBmi.save_state(folder)` saves a run after any update, and
  `HecRasBmi.load_state(folder)`, after `initialize` and before the first update, continues it in another process
  as the saved model would have gone on, bit for bit (decision 3.1 of the HEC slots' design). Saved: HEC-RAS's
  restart file from the last update's end; every variable's values; the held inputs and series set for the next
  update; each window's record and boundary series; and with water quality its state (float64, as the engine's
  restart holds it), its held inputs, the last hydraulic row it carries into the next window, and the last window's
  output. `manifest.json` names the model by its files' SHA-256 (the plan, `.b##`, geometry, `.bc##`, kinetics
  and HEC's `RasUnsteady`), its settings (start and end, `time_step`, `threads`, and the water quality's step,
  `cell_length`, pathways, summary, output and engine) and its variables; `load_state` refuses any other model,
  naming what differs.
- Tested with `scripts/save_state_test.py` (three daily windows unbroken, against one window, the next window's
  inputs set, a save, and the other two after a load in a new process): bit-identical, every variable, boundary
  series, results dataset, `.b##` and restart file, on the four small examples, HEC's 2D Bald Eagle with a dam
  (2-hour windows) and the Saline-Raisin study's plan 01 with water quality off, and in the VM on the SI Nutrient plan and Saline plan 01 with water quality on,
  `cell_length` "engine" and "channel" (`docs/restart-tests.md`, "Saved runs").

## 0.8.0 (2026-12-12)

- **Series over an update.** `HecRasBmi.set_series(name, inds, times, values)` sets flow boundaries
  (`boundary_water__volume_flow_rate`, m3 s-1) and, with `[water_quality]`, boundary water temperatures
  (`boundary_water__temperature`, deg C) to (time, value) points over the next update only, for a hydrograph another
  model computes inside the day (HEC-HMS's hourly flow at RAS's upstream end). `times` are seconds from the current
  time, 0 to the update's end. Each point is written where HEC-RAS reads the boundary, as a held constant is: the
  `.b##` (cfs, hours), a 2D line's plan-HDF series, and with water quality a lateral's `.bc##` series (m3 s-1, the
  `.b##`'s values converted) and a temperature's `.bc##` series; the window's files are read back.
  `boundary_water__volume_last_update` is the trapezoid of the points as written. Refused: a point off the plan's
  output interval (the water quality engine reads an upstream end's flow and a lateral's water from the hydraulics'
  output rows, so a finer series would reach it smoothed; for HEC-HMS's hydrograph, a plan whose output interval
  divides HMS's step), times not starting at 0 or not increasing, non-finite values, a negative flow other than on a
  lateral, a lateral with no `.bc##` series, a series past the plan's end, and an update that doesn't run the series'
  span exactly. After the update the boundary goes back to what `set_value` holds, or its own series.
- `HecRasBmi.boundary_series(name, ind, window=-1)` gives the series a window ran on at any flow or temperature
  boundary (a series, a constant or the plan's own), as the files hold it: times in seconds since the plan's start,
  values SI, a flow's volume. `HecRasBmi.plan_series(name, ind, start, end)` gives the plan's own series over a
  span, for a caller that builds a series from it (a temperature mixed from the boundary's own water and water
  added). Both return a `BoundarySeries`.
- Tested on HEC's Linux engine: Bald Eagle's hourly upstream hydrograph given as a series a day at a time runs
  bit-identical to the plan's own (the same `.b01`, every result); a constant as a two-point or hourly series runs
  bit-identical to the same constant held by `set_value`; on the SI Nutrient plan an hourly series on the inflow and on
  a point lateral (a withdrawal part of the day) is HEC-RAS's flow at every output. In the VM
  (`scripts/wq_series_test.py`), on the SI Nutrient plan and the Saline-Raisin study's plan 01, `cell_length`
  "engine" and "channel": constants as series bit-identical to `set_value`'s (water quality state, series, continuity
  summary, hydraulics); a varying series' `.bc##` lateral is its `.b##` converted, the engine's first-cell flow the
  hydraulics' (difference 0), and the engine books the lateral's water each step at the series' flow at the step's end,
  to its summary's printed digits.
- A point inside a run of equal values in a `.bc##` series the wrapper writes is left out: the engine's interpolation
  between equal values isn't exact (a constant as 25 points ran up to 9.9e-14 deg C off the same constant as two).
  Series written by 0.7.0 (a held constant: two points) are unchanged. With nothing set as a series, 0.8.0 runs as
  0.7.0: `scripts/saline_lateral_test.py` over 3 days under both, every window's `.b##`, `.bc##`, kept `.wq##.hdf`
  (all datasets), `.wq##` and `.wq_msg##` identical, and the restart files (Dec 12, 2026).
- `plan.Window` has `series_b` and `series_hdf`; `plan.b_series` and `plan.hdf_pairs` read a series back;
  `WqWindows.run` takes `series_lat` and `series_bnd` for one window and keeps the window's `.bc##` as `bc`.

## 0.7.0 (2026-12-12)

- **Opt-in correction of the water quality engine's cell length.** HEC-RAS 7.0.1's engine takes each cell's length
  as `ZSTRT`, the start elevation of its upstream cross section's property tables, not the distance between its
  cross sections. Checked again with every change made in the geometry and preprocessed by HEC-RAS itself
  (`tools/wq_cell_length_probe.py`, HEC's Nutrient Example): changing reach lengths changed the hydraulics but not
  the engine's lengths; moving the whole model 1,500 m down or 2,000 m up left the hydraulics as they were and moved
  the last cell's temperature from 17.90 C to 13.49 and 20.04 C. `[water_quality] cell_length = "channel"` makes the
  engine take each cell's channel length (the sum of `SLGCH` between its faces): in each window's copy of the plan
  HDF, every elevation the engine reads at the cell's upstream cross section moves by the length less `ZSTRT`, so
  depths stay as they were, and the engine's output is checked for the lengths. With it the three datums give the
  same temperature (14.84 C). The default, `"engine"`, runs HEC-RAS's files as they are: on the Saline-Raisin reach
  over 3 days, bit-identical to 0.6.0. `wq.cell_lengths` and `wq.set_cell_lengths` do the same outside the BMI;
  `scripts/wq_cell_length_test.py` compares the two on a plan. On the Saline-Raisin study's reach over 99 days, the channel lengths make
  the water 0.35 C cooler over the reach on average (up to 2.1 C in a cell's daily mean) and carry the dewatering
  plan's cooling further downstream (at Dell Rd 0.46 C on average against 0.24).
- **Found: below an inline structure the engine reads each cross section's property table one node upstream.** HEC-RAS
  writes a table per node, the structure included (128 for Saline's 127 cross sections), and the engine reads the
  j-th for the j-th cross section: at RS 6410, below the Saline River Dam, a top width of 7.88 m where its own table
  gives 9.75 m. Reported, not corrected.

## 0.6.0 (2026-12-12)

- **The water quality engine's own hydraulics, heat terms and continuity.** New outputs `channel_water__volume` (m3)
  and `channel_water_surface__area` (m2) on the water quality cell grid: the engine's values at the window's end.
  `HecRasBmi.wq_hydraulics(window)` gives each cell's volume (m3), surface area (m2), flow (m3 s-1) and depth (m) at
  every output, read from the engine's binary output (`.wq##`, whose format is now written down: `wq.read_output`).
  `[water_quality]` takes three settings that change no result (the state bit-identical, on Nutrient and on the
  Saline-Raisin study's reach): `pathways`, kinetics pathways the engine writes, read by `wq_pathways` (the energy
  budget's `q_net`, `q_solar0`, `q_longwave_down`, `q_longwave_up`, `q_latent`, `q_sensible` in W m-2, positive into
  the water; `q_net` is the sum of the other five); `summary`, the engine's water continuity table, read by
  `wq_summary` (m3: the water in cells, and over each step the reach and lateral inflows and outflows and the
  continuity error; `wq.read_summary`); and `output_every_step`, output at every computation step (the engine's
  `.wq##.hdf` drops a row at that interval, so `wq_series` then reads the binary). `keep_wq` keeps each window's
  `.wq##` and `.wq_msg##` too. `scripts/wq_outputs_test.py` checks all of it on a plan.
- **Found: HEC-RAS 7.0.1's water quality engine takes each cell's length as its cross section's `ZSTRT`** (the start
  elevation of its property tables), not the reach length: its cell volumes and surface areas, and so its heat budget,
  are scaled by that ratio (1.39 to 4.40 on Saline, about 2 to 4 on Nutrient). Doubling the reach lengths changed
  nothing in its output; halving `ZSTRT` halved its surface areas and moved temperature by up to 2.08 C. The wrapper
  reports the engine's numbers and corrects nothing; `docs/water-quality.md` has the evidence.
- **Withdrawals.** A negative flow is taken on point and uniform lateral inflows only, written with its sign into the
  `.b##` and the `.bc##`; a negative flow on any other flow boundary (an upstream end, an internal hydrograph, a 2D
  line) is refused. Tested (`scripts/wq_lateral_signs_test.py`): the engine takes a withdrawal's heat out at the
  cell's own temperature (its boundary at 0 C or 40 C gives identical temperatures) and books it as a lateral
  outflow, its flow times the step. It books as much water as the hydraulics carried through a lateral, as an inflow
  or an outflow by the sign of the `.bc##` series (both files must agree; the wrapper holds them to it). Neither
  HEC-RAS nor the engine stops a withdrawal larger than the river (HEC-RAS reported a 433% volume error and ran on).
- **Water quality is refused on a plan with 2D areas.** On HEC's linked 1D/2D Bald Eagle plan with water temperature
  added (`tools/linked_temperature.py`), Ras.exe wrote a `.bc##` for the river alone and the engine stopped reading
  the hydraulics ("Number of storage areas in hydrodynamics file does not match the number in the geometry
  preprocessor file"): its geometry tables count each 2D area as a storage area. `initialize` now refuses
  `[water_quality]` on such a plan, naming its 2D areas.
- **Fix: large flows in the `.b##`.** `plan.fmt8` stripped trailing zeros from whole numbers too, so a value set
  through the BMI that the eight characters round to a whole number ending in zeros lost them: 2,571,050.4 cfs was
  written `257105`, -257,100.4 as `-2571` and 100,000,000.5 as `1`; a value past eight characters could overflow the
  field (`-1.23E+07`). Whole numbers now keep their zeros and scientific notation takes as many decimals as fit
  (`-1.2E+07`). Only values of a million or more (100,000 or more for negative ones) in the `.b##`'s units were
  affected.
- RasWaterQuality.exe in HEC-RAS 7.0.1 is the same file as 7.0.2's (SHA-256 `cedd73f3...82701`): no difference
  in its strings.

## 0.5.0 (2026-12-12)

- **Behaviour change for SI plans: the `.b##` is converted at the file.** HEC-RAS 7.0.1 holds every series in the
  `.b##` in U.S. customary units, in an SI plan too: flows in cfs, stages, gate openings and groundwater stages in
  feet (Ras.exe writes 1 m3/s as `35.31467` and 1631 m as `5351.05`, and the engine reads them so;
  `docs/hecras-notes.md`, "Units in the `.b##`", found with `tools/si_units_probe.py`). 0.4.0 and earlier wrote and
  read the `.b##` in the plan's units, so in an SI plan a flow set through `boundary_water__volume_flow_rate` reached
  HEC-RAS 35.3147 times too small, a stage or gate opening 3.28 times too small, and the inputs and
  `boundary_water__volume` read back from the plan's own series were as many times too large. Now inputs and outputs
  are m3/s and m in SI and U.S. plans alike. A caller that corrected for this on an SI plan must stop: with 0.5.0 the
  correction would be applied twice. U.S. customary plans are unchanged.
- **A groundwater stage in an SI plan reaches HEC-RAS as set.** Ras.exe 7.0.1 copies an SI plan's groundwater stage
  into the `.b##` without converting it, and the engine reads it as feet (the probe's 1641 m water table as 500.18 m).
  A stage set through `groundwater_interflow_water_table__elevation` is now written in feet; the plan's own stages
  are read as the engine takes them (500.18 m), and the README says so.
- **With water quality, a flow set on a lateral inflow is written into the `.bc##` too.** HEC-RAS's water quality
  engine takes a lateral's water from the `.bc##`'s own lateral series, not from the hydraulics (found by Basin Ledger
  on the Saline-Raisin study's reach: a dewatering set in the `.b##` alone left the reach within 0.04 C of the
  baseline, against 2.5 C cooler with the flow in the `.bc##` too). Each window's `.bc##` now holds the flow as the
  hydraulics take it, in m3/s, with its sign, and is read back to check (`WqWindows.held_lat`, points in days from
  the window's start). Point and uniform laterals are matched to their `.bc##` series by name
  (`wq.lateral_label`); an upstream inflow has none (the engine takes it from the hydraulics). At `initialize`,
  each lateral's `.bc##` series is checked against its `.b##` series within 1%, and a lateral set through the BMI
  with no `.bc##` series is refused. On the study's reach, its dewatering set on plan 01's empty lateral through the
  BMI now runs bit-identical, hour by hour at all 126 cells over 3 days, to the study's plan 03 with the same flow in
  its unsteady flow file (`scripts/saline_lateral_test.py`), 1.79 C cooler in the cell below than plan 01's own.
- Tests: `tests/data/models/nutrient-si`, an SI plan with an upstream inflow, uniform and point laterals, a
  groundwater interflow and a downstream stage (`tools/si_units_probe.py`, run in Windows HEC-RAS 7.0.1 and staged),
  run through the BMI on HEC's Linux engine and in CSDMS's conformance tests in CI; the `.b##` units for an SI and a
  U.S. plan; the `.bc##` laterals (layout, matching, sign, series, read-back); `HECRAS_BMI_SALINE=<study stage>`
  runs the Saline test.
- `plan.Boundary` has `si` and `hdf_si` (SI per unit of its series and of its plan-HDF copy); `plan.B_UNITS`.

## 0.4.0 (2026-12-11)

- **Staging a new project** (`hecras_bmi.stage`, command `hecras-bmi-stage`). From a model's own files (a new
  geometry, plan, unsteady flow and water quality file) to a folder `initialize` runs: `build` copies the project,
  runs each plan once in Windows HEC-RAS (`Ras.exe -c`, natively or in the Parallels VM) and stages it: the plan HDF
  without Windows' results, the `.b##` and `.x##` with LF line endings, the `.bc##` repaired, with a study's boundary
  temperatures and weather written into it from a CSV (`--series`; `series` lists the keys), a `model.toml` and a
  `stage.json` record. `compute`, `stage` and `series` run the steps alone. On a study's 13 km lidar-cut temperature
  reach, the plan staged this way runs bit-identical to the one the study staged by hand (`docs/staging.md`).
- `compute` checks the plan (unsteady flow on) before running and the run after (each file written, the hydraulics
  to the plan's end), and after a timeout stops its own Ras.exe by process id, leaving any other in the VM alone.
- HEC-RAS's Windows programs run through one runner (`windows.WindowsHost`), Ras.exe and the water quality engine
  alike. Each folder now gets its own guest folder and batch file, named for its host path, so two runs can share
  the VM (two water quality runs used to share `C:\hecras-bmi-wq\wq`).
- `tools/stage_model.py` and `tools/graft_geometry.py` stage through `hecras_bmi.stage`.
- Tests: `tests/data/projects` holds the unsteady Nutrient variant as built and Windows HEC-RAS's run of it; the
  staged plan, run on the Linux engine, is bit-identical to Windows' own results (CI), and `HECRAS_BMI_WIN=1` runs the
  build end to end in Windows HEC-RAS.

## 0.3.0 (2026-12-11)

- **Each window's sub-daily water quality series.** `HecRasBmi.wq_series(window=-1, constituent="Water
  Temperature")` gives a window's output series at every water quality cell, `(times, values[time, cell])`, times in
  seconds since the plan's start, every output time after the window's start up to and including its end, so
  windows join into one series without repeats. Read from the engine's `.wq##.hdf` by cell name
  (`wq.read_series`), in the order of `channel_water__temperature`'s grid. A method beside the BMI, not a BMI
  variable: a BMI variable is one value per grid element now, and a series has a time dimension
  (docs/water-quality.md).
- `keep_wq = true` in `[water_quality]` keeps each window's `.wq##.hdf` as
  `run_dir/wq_results/<project>.wq##.<start>.hdf`, as `keep_results` keeps the hydraulics, recorded in
  `windows[k]["wq_results"]`; `wq_series(k)` then reads any window. Before, the next window cleared the file.
- **Humidity's unit documented.** The `.bc##` holds humidity as vapour pressure in mb whatever the `.w##` file's
  humidity unit: Ras.exe converts (a 3.9 deg C dew point becomes 8.0755 mb, Tetens' formula), in SI and U.S.
  customary plans alike. The input `atmosphere_bottom_air_water~vapor__partial_pressure` is that vapour pressure in
  Pa, said so in its docstring, and a negative one is refused.
- The water quality restart test (`scripts/wq_restart_test.py`, `HECRAS_BMI_WQ=1`) also compares the daily windows'
  joined series with the unbroken run's: within 4.8e-6 deg C on the Nutrient model (single-precision output), and
  the window-end state as before (1.37e-8 deg C).

## 0.2.0 (2026-12-11)

- **Water quality (water temperature), optional.** With a `[water_quality]` table in the TOML, each window runs
  HEC-RAS's water quality engine (`RasWaterQuality.exe`, Windows only: natively or in a Parallels VM through
  `prlctl`) on the window's hydraulics, from the previous window's water quality restart (`wq.py`). The input is
  Ras.exe's own `.bc##` for the plan, written once by one Windows HEC-RAS run and cut to each window; `Bc.fix()`
  repairs two faults in Ras.exe 7.0.1's `.bc##` that stop the engine on HEC's own example.
- New variables: `channel_water__temperature` (each water quality cell); inputs `boundary_water__temperature`
  (upstream ends and lateral inflows) and, per met dataset, air temperature, vapour pressure, shortwave, cloud cover,
  wind speed and pressure.
- Windows run fixed water quality steps, one step past their end, with the restart half a step before it, so the
  restart is the state at the window's end; the wrapper stops if the engine's steps weren't fixed.
- `tools/nutrient_unsteady.py` makes an unsteady plan for HEC's Nutrient Example, the test model;
  docs/water-quality.md has what was found about the engine and the restart tests.
- Water quality stops before running a window that isn't a whole number of its steps (the restart would miss the
  window's end) or a state with NaN, and each error path has a test.
- CSDMS's BMI conformance tests (bmi-tester, every stage, with its unit checks) in CI, on every push and each night,
  on three small examples of HEC's now in the repository (`tests/data/models`), with HEC-RAS 7.0.1's Linux engine
  taken out of HEC's installer; the suite runs there with the engine too. bmi-tester is pinned to CSDMS's main
  (e2d626a), whose checks know BMI 2.0's `points` grids, so none is left out.

## 0.1.1 (2026-12-10)

- **Rain in a restarted window is now exactly the unbroken run's.** HEC-RAS's step clock runs from each run's own
  start, and at a step ending on a series point it takes the next interval when the step's single-precision hours
  exceed the point's single-precision days times 24 (`plan.takes_next`). A window's period series (rain) now moves
  each point where the window would choose differently one second the unbroken run's way (`plan.as_unbroken`). FEMA's
  Brushy Creek model, restarted twice in its storm, is now bit-identical to the unbroken run; before, up to 50 of
  its 403,801 cells were more than a foot off. Needs a computation step of at least 2 s.
- `scripts/rain_probe.py` measures the rule on HEC's small 2D rain example; `scripts/nudge_rain.py` runs a plan with its rain
  nudged by a rounding step.
- docs/real-models.md corrected: the cells that were feet off came from the rain timing, not from the model.

## 0.1.0 (2026-12-09)

First version, in development.

- `HecRasBmi`: HEC-RAS unsteady flow (1D, 2D or both) under BMI 2.0, stepped one window at a time through HEC-RAS's
  restart files, every value in SI.
- Cross sections: water surface, flow, channel velocity, and RAS's cumulative flow volume (since the start and over
  the last update).
- 2D flow areas as one unstructured grid: cell water surface and depth, face velocity, each area's volume.
- Flow boundaries as an input (a constant flow over each update), with the water each put in.
- Inputs for stage boundaries, gate openings, groundwater interflow (the groundwater stage, with the exchange
  flow and volume as outputs) and rain on each 2D cell (plans with gridded rain), with each cell's rain and
  infiltration over the last update as outputs.
- The patcher cuts downstream and upstream stage hydrographs and groundwater stage series to the window; it had
  left them whole.
- Storage areas (water surface, volume, net inflow) and structures (flow, headwater and tailwater) for models
  linking 1D rivers to 2D and storage areas.
- Lateral and uniform lateral inflows as flow boundaries.
- A window's plan-HDF series times are snapped to whole seconds when re-timed to the window, so HEC-RAS assigns a
  1-minute rain series to its steps as in an unbroken run (it had kept the single-precision rounding of their old
  position).
- Each cell's rain and infiltration reported on plans with a precipitation hydrograph on a 2D area, not only on
  plans with gridded rain (rain is settable only on the latter).
- HEC-RAS's detailed computation log off in each window (over 100 MB a window for a linked model).
- `keep_results`, to keep each window's results.
- HEC's Linux engine run natively on Linux x86-64 or through Docker elsewhere.
- `tools/fetch_zip_members.py`: one model's files out of a large remote zip (FEMA's BLE models) by Range requests.
- `tools/graft_geometry.py`: stages a plan with the model's own 2D geometry tables when its terrain isn't at hand
  (HEC-RAS 7 can't rewrite an older geometry without it).
