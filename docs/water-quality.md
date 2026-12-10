# Water quality (water temperature): design and restart-test plan

Status, Dec 10, 2026: design. What is marked **found** was read from HEC-RAS's own files or programs; what is marked
**to learn** is the next experiment. Nothing here is in the BMI yet.

## Why

A coupled basin study needs river temperature where heat goes in (a plant's discharge, a warm tributary) and how it
recovers downstream at low flow. HEC-RAS computes that in 1D with a full energy budget, on its own hydraulics. The
wrapper should step it a day at a time alongside the hydraulics, take each boundary's water temperature and the
weather from a driver, and give back temperature at each cross section.

## What HEC-RAS 7.0.1 has (found)

- **A separate engine.** Water quality is `x64\RasWaterQuality.exe`, with its kinetics in `x64\Kinetics Libraries\`
  (`TemperatureEnergyBudget.dll`, `TemperatureEquilibrium.dll`, `TemperatureConstant.dll`, `NSMI.dll`, `GCSM.dll`,
  `Solid.dll`). HEC ships no Linux build of it: the Linux folder holds only `RasUnsteady`, `RasGeomPreprocess` and
  `RasSteady`. So water quality runs on Windows; on a Mac, in a Windows VM.
- **It does not read HDF.** Its imports are the C runtime (`VCRUNTIME140.dll`, the `api-ms-win-crt-*` set) and
  Intel Fortran's (`libifcoremd.dll`, `libmmd.dll`), not HDF5. So HEC-RAS's interface must hand it the hydraulics
  and the water quality data in files of its own, and read its results back.
- **Inputs, in the project's `.w##` file** (text, CRLF), by constituent:
  - `BC=<river>,<reach>,<RS>,,,,<RS to>,,,` then a `BC Time Series` block: `Time Series Mode=` 1 (a table), 4
    (a constant, `Constant Value=`, `Constant Units=`) or 5 (computed, for shortwave and pressure); a table is
    `Table Data= n` then (time, value) pairs, the time as a 16-character serial day (days since 30 Dec 1899) and the
    value in 8 characters, five pairs a line. Upstream boundaries have one RS; lateral inflows a range.
  - `IC Use Restart=`, `Restart Filename=`, then each constituent's initial value per reach (`IC=`, `IC Value=`).
  - Dispersion, shading, `Min Cell Length=` (the water quality cells are built from the cross sections).
  - One meteorological region (or more, `Met Assignment=`): latitude, longitude, meridian, reference elevation, and
    time series for barometric pressure, air temperature, humidity, shortwave (or computed, with a dust
    coefficient), cloudiness and wind.
- **Kinetics, in `.w##.hdf`**: each library's state variables, parameters, thetas and pathways, and whether it is
  selected (`Is Selected`). The plan HDF carries a copy under `Event Conditions/Water Quality/Kinetics Libraries`.
- **Plan settings, in the `.p##` file**: `Run WQNet=-1`, `WQ StartDate/StartTime/EndDate/EndTime` (a window of its
  own, inside the hydraulics), `WQ Max Comp Step`, `WQ Output Interval`, extra outputs (face flows, cell volumes,
  mass, source and sink terms), and the restart settings `WQ Create Restart`, `WQ Fixed Restart`,
  `WQ Restart Simtime`, `WQ Restart Date`, `WQ Restart Hour`.
- **Restarts exist.** The plan can write a water quality restart file (`.p##.wqrst##`, per HEC-RAS users), and the
  `.w##` can start from one (`IC Use Restart`, `Restart Filename`). The engine's log says "restart file: none
  requested" when it isn't asked for one.
- **Results.** HEC's 6.0 example wrote them to a labelled binary file (`.wq01`: `STARTING DATE`, `NUMBER OF
  REACHES`, `VG CROSS SECTIONS`, `START OF TIME SERIES DATA`, values per cross section and output time) and a log
  (`.wq_msg01`, `.wqo`) with the computed time step (13.32 min there, from the cells' Courant limit and the
  maximum step).
- **Windows HEC-RAS in the Parallels VM can't run its x64 HDF5 programs.** `Ras.exe -c` on the test plan stopped at
  Windows' `RASGeomPreprocess.exe` with 0xC0000135 (DLL not found), as the 1D restart test found. HEC-RAS's
  `hdf5.dll` needs `MSVCR100.dll` (the Visual C++ 2010 x64 runtime), and the VM's `System32` has none (only a
  32-bit `msvcp100.dll` in `SysWOW64`). `RasWaterQuality.exe` needs `VCRUNTIME140.dll` and the universal C runtime,
  which the VM has (`System32\vcruntime140.dll`, `ucrtbase.dll`), so the water quality engine itself should start
  there; HEC-RAS's interface runs need the 2010 x64 runtime installed first.

## Test models

- **HEC's Nutrient Example** (HEC-RAS 6.6 example projects, `Water Quality/Nutrient Example`): Chester Creek, one
  reach of 18 cross sections, SI units, temperature by energy budget plus nutrients (NSM I), four days, a diurnal
  inflow temperature and three lateral inflows with their own temperatures. Its hydraulics are steady, so it tests
  the water quality engine's own restart apart from any hydraulic restart.
- **Bald Eagle Creek with temperature** (built here, `tools/` script to follow): HEC's 1D unsteady example (178
  cross sections, bridges, the gated dam, the flood wave), with water temperature only, by energy budget: a diurnal
  inflow temperature at the upstream boundary, diurnal air temperature, constant humidity, cloudiness and wind,
  shortwave computed for 41.13 N, 77.45 W. It tests temperature on hydraulics that are themselves restarted daily.
- Published models (USGS's Mohawk River temperature model, SIR 2024-5005; North Santiam, OFR 2015-1006) are the
  real-model test, as Brushy Creek is for 2D. The Mohawk release is one 104 GB zip, so it waits for disk space and a
  way to read its members by range.

## How a window would run

Two ways, to choose between by experiment:

1. **The engine alone (preferred).** Learn which files the interface writes for `RasWaterQuality.exe` and how it
   calls it (its command line, from the process list during a Windows run). If the hydraulic hand-over can be
   written from the window's results HDF in Python, each window is: hydraulics on Linux as now, then the water
   quality files written by the wrapper, then `RasWaterQuality.exe` on Windows (natively, or in the VM through
   `prlctl exec` with the run folder on the shared home), starting from the previous window's water quality restart
   and writing one at the window's end.
2. **HEC-RAS's interface per window (fallback).** `Ras.exe -c` with `Run UNet=0` and `Run WQNet=-1` on the window's
   hydraulics. Simpler, but it is the .NET interface (tens of seconds a start), it needs the window's hydraulics in
   the plan's results HDF, and it needs a Windows that can run HEC-RAS's x64 programs.

## Restart-test plan

The standard is the hydraulics': a stepped run reproduces the unbroken run, bit for bit where the restart file
carries the whole state, and otherwise within what the model's own response to a rounding-sized nudge gives.

1. **Unbroken runs, twice.** Each test model's full plan with water quality, twice, to show runs are deterministic.
2. **Water quality alone in windows.** The same unbroken hydraulics, water quality run as daily windows, each from
   the previous window's water quality restart. Compare temperature at every cross section and output time. The
   restart should carry the whole state: expect bit-identical, and if not, find what the restart file drops
   (its precision, the time step's phase, the met series' interval choice at the window's start; see the step clock
   below).
3. **Both in windows.** Hydraulics and water quality as daily windows, as the BMI would run them. Temperature then
   carries the hydraulic restart's differences (1D: water surface within 0.001 ft, flow within 0.25% on Bald Eagle).
   Report the worst and mean temperature difference per window, and separate it from step 2's.
4. **A nudge.** Scale the hydraulic restart's flows by 1 + 1e-7 (as `scripts/perturb_restart.py` does) and run the
   water quality unbroken on it, to give the model's own response to rounding, the floor step 3 is judged against.
5. **Series timing.** Water quality inputs are table series in the `.w##`. If the engine takes a step ending on a
   series point the way `RasUnsteady` does (`plan.takes_next`: its clock from each run's start, single precision),
   windows must re-time their points as the hydraulics' do. Test with a period-like input (a step change in inflow
   temperature at a window edge) and a 1 s nudge of the series.

Stated tolerance, to be confirmed by steps 2-4: temperature within 0.001 deg C of the unbroken run with water quality
alone restarted, and within the nudge's response (expected under 0.01 deg C) with both restarted.

## BMI variables (proposed)

Water quality cells are built from the cross sections, and results are reported at cross sections, so temperature
lives on the cross-section grid.

| Variable | Grid | Units | |
|---|---|---|---|
| `cross_section_water__temperature` | cross sections | degC | output |
| `boundary_water__temperature` | flow boundaries (upstream and lateral inflows) | degC | **input** and output: the temperature of the water each boundary brings; with `boundary_water__volume_flow_rate`, a point source's heat |
| `atmosphere_air__temperature` | met regions (points) | degC | **input** |
| `atmosphere_air_water~vapor__relative_saturation` (or the form the plan uses) | met regions | 1 | **input** |
| `atmosphere_bottom_air__pressure` | met regions | Pa | **input**, plans with a pressure series |
| `land_surface_radiation~incoming~shortwave__energy_flux` | met regions | W m-2 | **input**, plans with a shortwave series |
| `atmosphere__cloud_cover_fraction` | met regions | 1 | **input** |
| `atmosphere_bottom_air_flow__speed` | met regions | m s-1 | **input** |

Temperature stays in degrees Celsius, as HEC-RAS and the models it couples to report it; every other value stays SI.
Inputs replace their series over each following window and hold until set again, as the flow inputs do. Constants
and computed series (`Time Series Mode` 4 and 5) become tables when set. Other constituents (nutrients, DO,
arbitrary ones) can follow the same pattern once temperature works.
