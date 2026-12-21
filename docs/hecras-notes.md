# HEC-RAS behavior the wrapper relies on

HEC-RAS is closed source, so these notes come from experiments on HEC-RAS 7.0.1 and from files written by HEC-RAS
itself, not from source code. Each note says how it was found and, where one can hold it, which test checks it.
A new HEC-RAS version is supported only after these have been checked again (COMPATIBILITY.md).

## Running

- **Three files run a plan.** HEC's Linux `RasUnsteady <project>.p##.tmp.hdf x##` reads the preprocessed plan HDF,
  the boundary file `<project>.b##` and the geometry file `<project>.x##` (through `io.b`, `io.x` links), and writes
  its results into the same `.tmp.hdf`. No other project file is needed (tried by running from only those three).
- **Geometry tables.** The plan HDF needs the `Geometry/GeomPreprocess` group (hydraulic property tables, 2D cell
  and face tables). HEC's Linux `RasGeomPreprocess` writes it, with the same arguments as `RasUnsteady`; the wrapper
  runs it at `initialize` when it is missing.
- **Preprocessing needs Windows once.** The `.b##`, `.x##` and `.tmp.hdf` come from Windows HEC-RAS (Compute, or
  ras-commander's `RasPreprocess`). After that, every window is written by `plan.py` and run on Linux.
- **The engine is x86-64 Linux.** It runs natively on Linux x86-64. On a Mac with Apple silicon it runs in a
  `rockylinux:8` container through Docker and Rosetta. Wine (ras-commander's Docker images) does not: Docker hands
  Wine to qemu, which fails on Wine's fixed memory mappings.
- **Line endings.** The Linux engine needs LF line endings in `.b##` and `.x##`.
- **The detailed log.** ras-commander's preprocessing turns on HEC-RAS's detailed computation log (`Log File
  Information` followed by `T-3.4E+38 3.4E+38`). For the linked Bald Eagle model it writes a 130 MB `.bco##` file per
  window, and it nearly triples a 1D window's time (Bald Eagle 1D: 6.5 s a day with it, 2.4 s without). The patcher writes the line as HEC-RAS's interface does with the log off (`F 0 0`), unless
  `Window.detailed_log` is set; with that, its day-1 `.b01` matches Windows' own line for line.

## Where boundary series are read

Tested by changing a boundary's series in only one of the two places and running a window
(`work/exp/source_test*.py`, Dec 9, 2026):

- **1D boundaries are read from the `.b##` file**, upstream hydrographs and lateral inflows alike (in the linked
  model, lateral inflows are in the `.b13` only, not in the plan HDF). So are stage hydrographs, gate openings and
  groundwater stages: shifting each in the `.b` alone moved the results (2.3 ft of water surface for +1 ft of
  stage; 137 cfs of flow for +3 ft of groundwater stage; 12 ft of water surface for gates at 80%), and shifting
  the plan HDF's copy alone moved nothing. Gates have no HDF copy (`scripts/read_source.py`).
- **Stage and groundwater series in the `.b`.** A stage boundary is headed `Downstream Stage Hydrograph - River: ...`
  (or `Upstream`). Groundwater interflows follow `Ground Water Interflows` and a count: each is a line of
  location and Darcy terms (first and last cross section index, or a storage area index and 0; distance; K per
  hour) and a `Ground Water Stage Time Series` with no name, so the location line tells them apart. Their HDF
  copies (`Ground Water Inflows/River: ... RS: 10.3 to 9.9`, `SA: Upper Pond`) carry the names and are matched by
  values.
- **Groundwater interflow results** are under `Groundwater Interflow/<river reach RS from to, or storage area>/
  Structure Variables` (`Flow`, `Stage GW`, then each cross section's share). Flow is positive from the river or
  storage area into the ground: a groundwater stage 2 ft above Upper Pond gave -0.55 m3/s, 2 ft below +0.22.
- **Gridded rain is read from the plan HDF**, not the DSS file named beside it (a run with the DSS file deleted was
  identical). `Event Conditions/Meteorology/Precipitation` holds the raster (`Values`, stamps by rows, raster cells
  by columns, depth per period ending at each `Timestamp`, in `Units`) and, per 2D area, each cell's and face's
  raster cells and weights (`Cell Info` offset and count, `Cell Indexes`, `Cell Weights`; four each for Bald
  Eagle's 2 km raster). Each cell's rain is the weighted sum: HEC-RAS's `Cell Cumulative Precipitation Depth`
  matched it exactly. Rewritten as one raster column per cell with weight 1 (faces the mean of their two cells),
  the run was bit-identical, so per-cell rain can be set there. Doubling the Bald Eagle inflow in the `.b01` doubled the flow at
  the upstream section; doubling it in the plan HDF only changed nothing.
- **2D boundary lines are read from the plan HDF.** Setting the Bald Eagle 2D inflow line to 50,000 cfs in the plan
  HDF's `Event Conditions/Unsteady/Boundary Conditions/Flow Hydrographs/2D: BaldEagleCr BCLine: Upstream Inflow` set
  the inflow to 50,000 cfs.
- **2D lines have a placeholder in the `.b##`.** It is written as `Upstream Flow Hydrograph - River: Fake River
  Reach: Fake Reach RS: 100` with a constant series (`0 100 8760 100`), which the engine does not use.

The wrapper writes each boundary where the engine reads it, and keeps the other copy in step.

## The `.b##` file

- Lateral inflows are headed `Lateral Inflow Time Series - River: ... RS: <from> to <to>` and `Uniform Lateral
  Inflow Time Series - ...`, each after a line of section counts; their hours can be fractional (`.25`), written as
  HEC-RAS writes them (no leading zero).
- Fixed-width ASCII in labelled sections. Series are (hour, value) pairs in 8-character fields, ten fields a line.
  Full fields run together (`       034875.74`), as HEC-RAS writes them. A value set through the BMI is rounded to
  what fits in eight characters (about seven significant digits); reading the input back gives that value
  (`tests/test_bmi.py::test_set_flow_reaches_hec_ras`).
- Hours count from the window's start. Midnight is written as `2400` of the day before
  (`Start Date/Time = 18Feb1999 2400`).
- The restart settings were read from Windows HEC-RAS's own `.b01` with the options set in its interface
  (`tests/data/oracle_*.b01`); the day-1 file the patcher writes matches Windows' line for line except the
  detailed-log line (`tests/test_plan.py`).
- The plan HDF's 2D series are (day, value) pairs, single precision.

## Units in the `.b##`

Found Dec 11-12, 2026, on HEC-RAS 7.0.1 (`tools/si_units_probe.py`, and Basin Ledger's Saline-Raisin coupling):

- **The `.b##` is in U.S. customary units, whatever the plan's unit system.** In an SI plan, Ras.exe writes flows in
  cfs and stages and gate openings in feet, and the engine reads them so. The probe (HEC's Nutrient Example made
  unsteady, SI) gave: the 0.75 m3/s inflow as `26.486`, 1 m3/s uniform laterals as `35.31467`, a 0.5 m3/s point
  lateral as `17.65733`, a 1631 m downstream stage as `5351.05`, the initial flow as `26.486`, a groundwater
  interflow's 3 m distance and 0.1 m/hour Darcy K as `9.84` and `.3280833`, and the tolerances in feet (`Abort DZ
  Tolerance = 328.08`, 100 m). The engine's results, in SI, had 0.5 m3/s at the point lateral and 1631.0 m at the
  downstream section. Bald Eagle's plan with its project switched to SI (the same numbers taken as metric) gave a
  6 m gate opening as `19.685` in the `.b01`, and HEC's Linux engine reported the gate at 5.99999 m. Earlier, Basin
  Ledger set 0.042964 into the Saline-Raisin study's SI `.b01` and got 0.0012166 m3/s in the results.
- **Except a groundwater stage, which Ras.exe doesn't convert.** The probe's 1641 m groundwater stage went into the
  `.b02` as `1641`, and the engine read it as feet: `Stage GW` 500.18 m in its results, the river losing water to a
  water table 1,100 m below it. The plan HDF's copy holds 1641 (SI). So in an SI plan the plan's own groundwater
  stages reach the engine 0.3048 times as large: a fault of Ras.exe 7.0.1, not of the wrapper.
- **The plan HDF is in the plan's units.** Its copies of the 1D series (`Flow Hydrographs`, `Stage Hydrographs`,
  `Ground Water Inflows`) hold 0.75, 1631 and 1641, and a 2D boundary line's series, which the engine reads from
  there, is in the plan's units.

So the wrapper writes and reads every `.b##` series in U.S. customary units (`plan.B_UNITS`) and converts at the
file: the BMI is SI in and out, in SI and U.S. plans alike. A value set through the BMI goes into the `.b##` as cfs or
feet in eight characters, and reading the input back gives that value in SI. The plan's own series are reported as
the engine takes them: an SI plan's groundwater stage reads 500.18 m where the plan says 1641 m. The plan HDF's copy of
a 1D series is kept in step in the plan's units. hecras-bmi 0.4.0 and earlier wrote and read the `.b##` in the plan's
units, 35.3147 times off for flows (3.28 for stages and gates) in an SI plan.

The `.bc##` (water quality) is in the plan's units: an SI `.bc##` holds a lateral's flow in m3/s (`1`, `.5`, `-1` in
the probe, as the `.u##` gave them). `docs/water-quality.md` has how the wrapper keeps it in step.

## Series over an update

`set_series` (0.8.0) writes a boundary's points for the next window where HEC-RAS reads that boundary, as a held
constant is written: the `.b##`'s (hour, value) pairs, hours from the window's start in eight characters (`.25`,
`1.5`; a 10-minute point is `.166667`, 0.0012 s off, and is read back that way), values in the `.b##`'s U.S.
customary units; a 2D line's plan-HDF dataset as (day, value) in single precision; a 1D boundary's plan-HDF copy kept
in step. HEC-RAS interpolates linearly between points, so a series of equal values is the constant. Tested on HEC's
Linux engine (`tests/test_bmi.py`, Dec 12, 2026):

- **The plan's own hydrograph, given as a series, is the plan's own run.** Bald Eagle's upstream hydrograph has a
  point an hour in its `.b01`. Given through `set_series` a day at a time (the points from `plan_series`), each
  window's `.b01` is the same file as the window cut from the plan's own series, and every result dataset is
  bit-identical, over two daily windows.
- **A constant given as a series is the constant held.** 1,234.5678 m3/s set with `set_value`, as a two-point series
  and as 25 hourly points: every result bit-identical; the two-point series writes the same `.b01`, and the water
  booked is the same number.
- **HEC-RAS's flow is the series at every output.** On the SI Nutrient plan, an hourly series on the upstream inflow
  (0.525 to 0.975 m3/s) and on a point lateral (-0.025 to 0.125 m3/s, a withdrawal part of the day): the upstream
  cross section's flow, and the lateral's `Flow Lateral`, at each hourly output are the series (single precision),
  except the lateral at a window's first output row, which a restarted window writes as 0 (`docs/water-quality.md`).

Points must fall on the plan's output interval. The water quality engine reads an upstream end's flow, and the
water through a lateral, from the hydraulics' output rows (`docs/water-quality.md`), so a series finer than the output
interval would reach it smoothed, and its water and heat would differ from the hydraulics'. The hydraulics alone
would take a finer series; the wrapper refuses it so the two engines see the same hydrograph.

## Withdrawals on a 2D internal line

Checked on HEC-RAS 7.0.1 (Dec 20, 2026; Bald Eagle 2D plan 06 with lines added by `tools/internal_lines.py`, 2 h
windows, against a run with each line at zero):

- An internal boundary line (wholly inside a 2D area) is written by RAS Mapper, or into the `.g##` text, and Windows
  HEC-RAS lists its cells in the plan HDF (`Geometry/Boundary Condition Lines/Internal Cells`: each cell and the
  stations of the line in it). Its flow hydrograph is a plan-HDF series like an outer line's; its output is its flow,
  stage, and flow per cell (`<line> - Flow per Cell`).
- HEC-RAS splits the line's flow over its cells by the line's length in each, wet or dry, and reports the whole flow
  as applied. A negative flow on a line inside one wet channel cell left the area exactly: at -5 and -50 m3 s-1 its
  volume fell by 36,000 and 360,000 m3 a window, Volume Accounting's error was the control's, and a restart matched
  the unbroken run bit for bit.
- A dry cell's share is booked but not taken. A 707 ft line across a channel and its two banks, at -5 m3 s-1: the
  dry bank cell's 1.25 m3 s-1 (9,000 m3 a window) was reported and booked as outflow; the area lost 26,681 of the
  36,000 m3 asked, and Volume Accounting's error rose by the difference (9,258 m3). At -50 m3 s-1, 224,417 of
  360,000 m3, with 110 acre-ft of error. Unlike a negative flow on an outer line (which RAS cuts to what reaches the
  line, and reports cut), the reported flow isn't cut, so reading it back can't find the shortfall; nor can the
  10-minute water surfaces (an estimate from them was 30-700% off).
- So hecras-bmi refuses such a window (`DryLineError`): after the engine runs, each line taking water has its cells'
  minimum water surface over the window (HEC-RAS's summary output, every computation step) checked against the
  cells' lowest points; a cell within 1 mm of dry refuses the window, and nothing advances, so the caller can lower
  the flow and run the same window again.

## Restart files

- Written at `Time to write IC` hours after the window's start, named `<project>.p##.<DDMMMYYYY> <HHMM>.rst` with
  midnight as `2400` of the day before (`BaldEagle.p01.18FEB1999 2400.rst`).
- 1D: one record per cross section, water surface as a double and flow as a single, with the previous step's water
  surface and flow as singles. So a restarted window starts from flows rounded to about seven digits. Runs are
  deterministic, and a 1e-7 nudge to those flows gives the same differences as a restart (`docs/restart-tests.md`).
- 2D: restarts carry the cell state almost exactly; a 2D inflow line's split across its faces is the one piece found
  not to carry exactly.
- 2D, large models: restarts carry the state exactly. FEMA's Brushy Creek model (403,801 cells) restarted twice in
  a storm is bit-identical to the unbroken run, once its rain is timed as below (`docs/real-models.md`).
- 1D linked to 2D and storage areas: restarts carry the links; each day's water through each lateral structure
  agrees with an unbroken run within 0.16% (`docs/restart-tests.md`).
- A restart is written at the window's end when the `.b##` asks for one, the plan's own end included.

## Series times and the step clock

- Plan-HDF series times are read from the run's own start (the series' Start Date is ignored) and to the nearest
  second: moving every point by 0.1 s changes nothing, by 1 s changes every choice below.
- At a step that ends exactly on a series point, HEC-RAS 7.0.1 compares `float32(t / 3600)` (the step's time in
  hours from the run's start) with `float32(float32(t / 86400) * 24)` (the point's time, as single-precision days
  times 24). If the first is larger, the step takes the next interval's value. For a period series (rain) that is a
  whole interval's rate; an interpolated series has the same value either way. On a 30 s step about one point in
  six goes to the next interval, set by the time since the start alone (`plan.takes_next`, `scripts/rain_probe.py`).
- So a window restarted at time T makes the choices the unbroken run made over its first hours, not at T onwards.
  The wrapper moves each point where they would differ one second the unbroken run's way (`plan.as_unbroken`).
  This needs a step of at least 2 s; with a 1 s step, a moved point would land on the next step.

## Results

- Results are in `Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series` of the `.tmp.hdf`, at the
  plan's base output interval, from the window's start to its end. The last row is the window's end.
- A restarted window's first row repeats the previous window's last instant, with velocities and some flows not
  yet computed (zero).
- `Cross Sections/Flow Volume Cumulative` is in cubic feet (US customary), RAS's own integral at every computation
  step from the window's start. Over the Bald Eagle run it agrees with an hourly trapezoid of the flow within 0.02%.
- 2D `Computations/Volume` is in acre-feet (US customary), single precision.
- The root attribute `Units System` is `US Customary` or `SI Units`; results are in its units (metres and m3/s in an
  SI plan, 2D volumes taken as 1000 m3). Tested on SI 1D plans (the probe above, HEC's Nutrient Example, the
  Saline-Raisin study's reach); SI 2D plans not yet.
- Storage areas: `Storage Areas/<name>/Storage Area Variables` (stage ft, net inflow, total inflow and outflow cfs,
  surface area acres, volume acre-ft). Structures: `Lateral Structures/`, `Inline Structures/`, `Bridges/`, `SA 2D
  Area Conn/` and, for a connection inside a 2D area, `2D Flow Areas/<area>/2D Hyd Conn/`, each named `<river>
  <reach> <RS>` or by the connection's name, with columns named in a `Variable_Unit` attribute (`Total Flow`,
  `Stage HW`, `Stage TW`). No cumulative volumes are kept for storage areas' inflows or for structures.
- `Results/Unsteady/Summary` has `Solution = "Unsteady Finished Successfully"` when the run completed.

## Water quality

`docs/water-quality.md` has what was found about HEC-RAS 7.0.1's water quality engine (`RasWaterQuality.exe`): its
command line and files, the `.bc##` input and its two faults in Ras.exe 7.0.1, the restart file and when it is
written, fixed steps, and the incomplete first output row of a restarted hydraulic window, which the water quality
engine reads. Since 0.6.0 also: its binary output (`.wq##`) and continuity summary, the cell length it takes
(`ZSTRT`, a start elevation, not the reach length: checked in 0.7.0 with every change preprocessed by HEC-RAS, and
correctable with `cell_length = "channel"`), the property table it reads below an inline structure (each cross
section's own: 0.7.0's "one node upstream" was a misreading of the tables' order, corrected in 0.9.1), pathways, output at every step, withdrawals on laterals (heat out at the cell's
temperature; the amount from the hydraulics, the direction from the `.bc##`) and plans with 2D areas (it stops).
