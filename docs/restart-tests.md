# Restart tests (Dec 9, 2026)

The tests that showed HEC-RAS can be stepped one window at a time through its own restart files, before
the BMI was written. The scripts are in `scripts/`; they run on the models in `work/` (not committed).

## 1D restart test

Model: Bald Eagle Creek, HEC's 1D unsteady example (178 cross sections, 10 bridges, a gated inline
dam; 18 Feb 1999 00:00 to 24 Feb 1999 05:00 at a 2-minute step, with a 50,000 cfs flood wave).

Steps:

1. **Preprocess once on Windows.** Windows HEC-RAS 7.0.1 in a Parallels Windows 11 ARM VM, through
   ras-commander 0.126.0's `RasPreprocess`, writes the plan HDF (`.p01.tmp.hdf`), the boundary file
   (`.b01`) and the geometry file (`.x01`). The VM's `RASGeomPreprocess.exe` failed with 0xC0000135
   (a DLL not found), so the geometry tables were made on Linux instead (step 3). It took 47 s.
2. **Get HEC's Linux engines without Windows.** `scripts/extract_linux_engine.py` unpacks them from
   HEC's "HEC-RAS 7.0.1 with Linux" installer (InstallShield stream, then the MSI through msitools).
3. **Run on the Mac.** HEC's Linux `RasGeomPreprocess` and `RasUnsteady` run in an x86_64 Rocky Linux 8
   container under Rosetta (`scripts/rasunsteady.sh`). The whole plan solves in about 15 s.
4. **Patch each day.** `hecras_bmi.plan` writes each window's `.b01` and plan HDF from the full-length
   files. The format was read from Windows HEC-RAS's own output with the restart options set in its
   files, and the day-1 file the patcher writes matches Windows' line for line (`tests/`).
5. **Run the chain.** `scripts/restart_test.py` runs the plan unbroken, then as seven windows (six days
   and five hours), each started from the previous window's restart file.
   `scripts/compare_restart.py` compares them hour by hour at every cross section, bridge and the dam.

Results (the daily chain against the unbroken run, hourly output, all 178 cross sections):

| window | max \|dQ\| (cfs) | mean \|dQ\| (cfs) | max \|dWS\| (ft) | flow range (cfs) |
|---|---|---|---|---|
| day 0 (no restart) | 0.00 | 0.000 | 0.00000 | 1,236 to 34,876 |
| day 1 | 3.26 | 0.163 | 0.00012 | 3,320 to 50,000 |
| day 2 | 40.49 | 0.463 | 0.00098 | 7,854 to 42,909 |
| day 3 | 14.15 | 0.420 | 0.00055 | 4,952 to 24,804 |
| day 4 | 4.09 | 0.242 | 0.00043 | 2,190 to 13,470 |
| day 5 | 3.30 | 0.169 | 0.00006 | 1,359 to 4,626 |
| day 6 (5 h) | 2.68 | 0.162 | 0.00006 | 1,279 to 3,001 |

- **Restarts are close, not bit for bit.**
  - The first window is identical to the unbroken run.
  - After a restart, water surfaces agree within 0.001 ft, which is float32 rounding at about 600 ft.
  - Flows agree within 0.25% at the worst instant (40 cfs on the flood's recession) and within
    0.5 cfs on average.
  - The differences follow the flood wave and do not grow from day to day.
  - Outlet volume over the run agrees within 0.0004%.
  - Nothing is missing from the restart; flows lose precision in it (next section).
- **One output artifact.** The first output instant of a restarted window reports channel velocity as 0
  at some sections. Take each shared instant from the earlier window.
- **Cost.** About 3 s of solver time per day here (15.4 s unbroken for the whole run), plus about 0.8 s
  per day to start the container. That is under Rosetta emulation; on x86 Linux it would be faster.
- **One preprocessing per model.** Windows is needed once per model to write the three files. After
  that, every window is patched and run on Linux.

## What the restart drops

Nothing is missing; flows are stored at single precision.

- **The restart file's layout.** HEC-RAS 7.0.1 writes one record per cross section:
  - water surface as a double;
  - flow as a single;
  - the previous time step's water surface and flow as singles;
  - the river station, river and reach names.

  So a restarted window starts from flows rounded to about seven significant digits.
- **Runs are deterministic.** Two unbroken runs are bit-for-bit identical, so the differences come
  only from the restart.
- **Any nudge of that size gives the same difference.** Scaling every flow in day 1's restart file by
  1e-7 (about single-precision rounding) moves day 2 by 3.1 cfs at the default tolerance and
  4.3 cfs at a tight one. That is the same size as the restart differences (3.3 and 4.4 cfs).
  Nudges 100 times larger barely move it further (4.9 cfs), so this is the model's noise floor,
  not error that builds up (`scripts/perturb_restart.py`).
- **The iteration tolerance sets the floor.** The solver stops iterating when water surfaces change by
  less than 0.01 ft, so a tiny difference settles out at the tolerance's scale.
  - With the tolerance at 0.0001 ft and up to 40 iterations, the worst flow difference falls from
    40.5 to 5.0 cfs, and water surface from 0.0010 to 0.0004 ft.
  - Solver time rises from 15.4 to 26.4 s for the whole run.
  - The remaining few cfs sit in the pool above the dam, where a tiny stage change over a large area
    is a measurable volume.
- **For coupling.** A restart is as good as the model's own response to a rounding-sized perturbation.
  A coupled model's inputs change far more than that each day. Tighten the tolerance where the
  differences matter.

## 2D restart test

HEC's `BaldEagleCrkMulti2D` example, plan p03 ("Single 2D Area - Internal Dam Structure"), with its dam
breach turned off so it is a plain three-day flood through a gated dam.
- **The model.** One 2D area of 18,066 cells (19,597 with boundary cells), diffusion wave, 30 s steps,
  an upstream inflow line, two normal-depth outlets, and the gated dam as a structure inside the mesh.
- **The run.** Windows preprocessed it once in the VM, then the same Linux engine on the Mac ran it
  unbroken and as three daily windows (`CASE=2d`).

| | unbroken vs daily chain |
|---|---|
| Day 1 | identical |
| Cell water surface, days 2-3 | 99.8% of values bit-identical; 8 cells differ by more than 0.001 ft, worst 0.037 ft |
| Face velocity, days 2-3 | 84-94% bit-identical; worst 0.08 ft/s |
| Volume in the area | within 0.016 acre-ft of about 230,000 (single-precision rounding) |
| Outlet and inflow totals | within float rounding (0.002-0.02 cfs) |
| Solver time | 520 s unbroken, 549 s as three windows (+5%) |

- **Closer than 1D.** The restart carries the 2D state almost exactly.
  - The only cells that differ sit within 600 ft of the upstream inflow line, at the far end of the mesh
    from the dam.
  - The inflow's total matches, but its split across the line's faces differs by up to 6.4 cfs on a
    restart. So the inflow line's per-face split is the one piece of state a restart does not carry
    exactly.
  - Differences there grow from day 2 to day 3 (0.004 to 0.037 ft), but stay local.
- **Restart files are bigger.** 463 KB per restart here, against 16 KB for the 1D model.
- **The patcher now interpolates at window edges.** This plan's inflow is two points a year apart
  (`0 100 8760 100`), so a day's window has no points inside it. The patcher writes values interpolated
  at both edges, in the `.b##` file and the plan HDF. The two Windows `.b01` reference tests still
  pass.
- **One core.** HEC's Linux 2D engine ran single-threaded here (`OMP_NUM_THREADS=1` in
  `rasunsteady.sh`). More cores would shorten both runs alike.

## 1D linked to 2D and storage areas

HEC's `BaldEagleCrkMulti2D` example, plan p13 ("PMF with Multi 2D Areas"), with its two breaches turned off: a
1D river (192 cross sections, 8 bridges, the gated dam) joined to three 2D areas (974, 1,191 and 1,955 cells) and
three storage areas by eleven lateral structures, a storage area joined to a 2D area, and seven lateral inflows.
Three days at 30 s steps. Run through the BMI itself, once as a single window and once a day at a time
(`scripts/linked_test.py`, with `keep_results`), and every result series compared at every 30-minute output.

| | daily vs one window |
|---|---|
| Day 1 | identical |
| River water surface, days 2-3 | within 0.002 ft |
| 2D cell water surface | within 0.02 ft (85-99.8% bit-identical by area) |
| Storage area water surface | within 0.012 ft |
| Each lateral structure's water over a day | within 0.16% |
| River flow | within 91 cfs at the worst instant (0.035% of the peak) |
| Time | 155 s as one window, 153 s as three |

- Days 2 and 3 run as fast as the unbroken run: the restart adds nothing measurable here.
- The largest relative differences are in face velocities in the 2D area the river floods through (0.17 ft/s at
  worst) and in one lateral structure's flow (13 cfs), both on the flood wave.
- Found on the way: the patcher didn't know the `Lateral Inflow Time Series` heading this plan uses, so those
  series would not have been cut to the window; and it looked up gate series by line numbers taken before the
  file shrank. Both fixed, with tests.

## Stage boundaries, groundwater interflow and rain

Run the same way (`scripts/linked_test.py`, one window against daily windows):

| Model | Daily vs one window |
|---|---|
| MixedFlow plan 02 (stage boundary downstream), 4 days | water surface within 0.00002 ft, flow within 0.002 cfs |
| GroundwaterInterac plan 01 (interflow to two reaches and two ponds), 3 days | interflow within 0.0001 cfs, water surface within 0.00002 ft |
| BaldEagleCrkMulti2D plan 06 (gridded rain, curve-number infiltration), first 2 days | 2D water surface within 0.0007 ft (99.9% bit-identical); each day's rain and infiltration per cell within 0.0000015 in; cell velocities within 0.003 ft/s |

- Infiltration carries across a restart: each day's infiltration matches the unbroken run's to single precision.
- In the rain model, ghost cells (the boundary cells past the 18,066 real ones, which the BMI leaves out) read 0
  velocity at some outputs of a restarted run; real cells don't.
- Two days run as one window in 333 s and as two in 342 s.

## A production model

FEMA's Brushy Creek BLE model (403,801 cells, the 1% storm, three 6-hour windows) is in `real-models.md`: with the
rain series timed as the unbroken run sees it, every result is bit-identical to the unbroken run.

## Saved runs (Dec 12, 2026)

`save_state` and `load_state` (0.9.0; README, "Saving and restarting") against the same run unbroken through the BMI,
with `scripts/save_state_test.py`: three daily windows in one process, against the first window, the second's inputs
set (the first flow boundary's own series 10% up and down as a series over the window, at the output interval; the
last flow boundary held at 1.2 times its value; the first stage, gate and groundwater boundary held at their values;
with water quality, the first temperature boundary held at 15 C), `save_state`, and in a new Python process, in
another run folder, `initialize`, `load_state` and the other two windows (with water quality, a temperature series
on the third). Compared with tolerance 0: every variable's values after the load and after each window, every
boundary's series and volume, every dataset of each window's results (`keep_results`) byte for byte, each `.b##`,
the restart file at the end, and with water quality the engine's series, hydraulics and continuity summary, every
dataset of its kept cell output, its binary output and its restart state.

| Model | Water quality | Datasets compared | Result |
|---|---|---|---|
| Bald Eagle 1D (`baldeagle-1d`, a gate held) | off | 420 | bit-identical |
| Groundwater interflow (`groundwater`, an interflow table held) | off | 484 | bit-identical |
| Mixed flow (`mixed-stage`, a stage held) | off | 252 | bit-identical |
| SI Nutrient (`nutrient-si`) | off | 292 | bit-identical |
| Bald Eagle 2D with a dam (`baldeagle-2d`, 2-hour windows, a 2D line's series) | off | 588 | bit-identical |
| SI Nutrient, 600 s steps, VM | `cell_length` "engine" | 420 | bit-identical |
| SI Nutrient, 600 s steps, VM | `cell_length` "channel" | 420 | bit-identical |
| Saline-Raisin plan 01 | off | 312 | bit-identical |
| Saline-Raisin plan 01, 60 s steps, VM | `cell_length` "engine" | 576 | bit-identical |
| Saline-Raisin plan 01, 60 s steps, VM | `cell_length` "channel" | 576 | bit-identical |

HEC-RAS's results carry no wall-clock time in their datasets: every dataset, the time stamps among them, was the
same byte for byte. The hydraulic row the water quality carries into the next window (`_carry_start`) has to be
saved: loaded without it (a check that the test sees it), the SI Nutrient run's water temperature series in the
first window after the load differed from the unbroken run's by up to 0.56 C, and the state at its end by 0.003 C.

## A later end (Dec 12, 2026)

0.10.0 lets `load_state` continue a run under the same plan staged again with a later end. Each model was run twice
by Windows HEC-RAS 7.0.1 (`Ras.exe -c` on a copy of the project with only the plan's `Simulation Date` end changed)
and staged; nothing else was edited.

**What differs between the two stagings.** Only the end (the plan HDF's `Simulation End Time` and `Time Window`, the
`.b##`'s `End Date/Time`, the `.bc##`'s `Sim End`), the boundary series that run to it (the `.b##`'s, the plan HDF's
under `Event Conditions/Unsteady/Boundary Conditions` with their `End Date`, the `.bc##`'s), and two attributes
Ras.exe writes whenever it processes a plan: `Event Conditions/Date Processed` and the plan's `Project Filename` (the
folder it ran in). The geometry `.x##` is the same bytes. `load_state` compares exactly that: fingerprints of
everything else, and the series over the saved plan's span point for point (`hecras_bmi.state`).

**The test** (`scripts/save_state_test.py --later`): the windows of the shorter plan unbroken; the same, saved after
`--save-after` windows (with the inputs of the next window set, as in "Saved runs"), or at its end; in a new process,
`load_state` under the longer plan and every window to its end; and every window of the longer plan unbroken. Compared
with tolerance 0 as in "Saved runs".

| Model (shorter plan / longer plan) | Water quality | Saved after | Datasets compared | Against the longer plan unbroken | Against the shorter plan unbroken, over its span |
|---|---|---|---|---|---|
| Nutrient Example (`nutrient-early`, 2 days / `nutrient-late`, 4) | off | 1 day | 568 | bit-identical | bit-identical |
| Nutrient Example | off | 2 days (the old end) | 284 | bit-identical | bit-identical |
| Nutrient Example, 600 s steps, VM | `cell_length` "engine" | 1 day | 824 | bit-identical | bit-identical but the window ending at the old end (below) |
| Nutrient Example, 600 s steps, VM | `cell_length` "channel" | 1 day | 824 | bit-identical | bit-identical but the window ending at the old end |
| Nutrient Example, 600 s steps, VM | `cell_length` "engine" | 2 days (the old end) | 412 | up to 0.00099 C after the load (below) | bit-identical |
| Nutrient Example, 600 s steps, VM | `cell_length` "channel" | 2 days (the old end) | 412 | up to 0.0018 C after the load | bit-identical |
| Bald Eagle 1D, a gate held (3 days / 6 days 5 hours) | off | 1 day | 1470 | bit-identical | bit-identical |
| Bald Eagle 1D | off | 3 days (the old end) | 630 | bit-identical | bit-identical |
| Saline-Raisin plan 01 (3 days / 7) | off | 1 day | 1248 | bit-identical | bit-identical |
| Saline-Raisin plan 01 | off | 3 days (the old end) | 624 | bit-identical | bit-identical |
| Saline-Raisin plan 01, 60 s steps, VM | `cell_length` "engine" | 2 days | 1728 | bit-identical | bit-identical |
| Saline-Raisin plan 01, 60 s steps, VM | `cell_length` "channel" | 2 days | 1728 | bit-identical | bit-identical |
| Saline-Raisin plan 01, 60 s steps, VM | `cell_length` "engine" | 3 days (the old end) | 1152 | bit-identical | bit-identical |
| Saline-Raisin plan 01, 60 s steps, VM | `cell_length` "channel" | 3 days (the old end) | 1152 | bit-identical | bit-identical |

Bald Eagle's `.b01` also carries, in the gate groups' header, the count of its longest gate series, which the later
end changes; it is left out of the fingerprint with the series. The two Nutrient stagings are in
`tests/data/models` and CI runs the test on them (water quality off), with the refusals: an earlier end, a series
changed inside the saved span, a changed `.b##` line and a changed plan HDF dataset.

**With water quality, the window that ends at the old end (Nutrient).** Against the shorter plan's own unbroken
run, that one window differs: the last 30 minutes of its output (22 Aug 2000 23:30 to 23 Aug 00:00) and its state at
the end, the nutrients and algae only (up to 0.026 mg/L algae at the upstream boundary, 0.0003 mg/L dissolved
oxygen), water temperature the same. The water quality engine reads the boundary series past the end of the window
it runs, and the shorter plan's `.bc##` series stop at its end while the longer plan's go on (within one plan every
window but the last has the series past its end, which is why windows match the run unbroken there). So:

- saved before the old end, a run continued under the later end is bit-identical to the run unbroken on the later
  plan, every window;
- saved at the old end, it carries the shorter plan's last window, which had no series past its end: the continued
  run then differs from the run unbroken on the later plan, by up to 0.00099 C ("engine") and 0.0018 C ("channel")
  in water temperature after the load.

On Saline the window ending at the old end was the same in both plans, and a run saved there continued
bit-identical: which series the engine reads past a window's end, and how far, is not known. To run past a plan's
end with water quality, save before the last window, or stage the longer plan from the start. The hydraulics don't
read past a window's end: without water quality every case is bit-identical to the later plan's run.

## Open questions

- Why a 2D inflow line's per-face split changes on restart, and whether more cores behave as well.
- Lateral inflows, gridded rain on 2D areas and the groundwater interflow boundary, which neither model has.
- Whether the step-clock rule holds for `.b##` series (1D boundaries), and on other HEC-RAS versions.
- The rain probe's 2D area goes unstable on a restart at 1 hour, just as its inflow enters the mesh (at 6 hours it
  restarts exactly); whether the full Bald Eagle model does the same.
- Which `.bc##` series the water quality engine reads past a window's end, and how far (a later end, Nutrient).
- A later end with gridded rain or other event data beyond the boundary series (refused: they are in the plan HDF's
  fingerprint), and with 2D areas.
- The VM's Windows `RASGeomPreprocess.exe` failure (a missing DLL, probably a runtime library).
