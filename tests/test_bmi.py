"""HecRasBmi on HEC's examples and a FEMA BLE model, run by HEC's Linux engine.

1D: BaldEagle plan 01 (178 cross sections, bridges, a gated dam), about 3-8 s of solver time a day.
2D: BaldEagleCrkMulti2D plan 03 with the breach off (18,066 cells), minutes a day: slow tests.
1D/2D: the same project's plan 13 with its breaches off (a river linked to 2D and storage areas), seconds a window.
Stage: HEC's MixedFlow plan 02 (a stage hydrograph downstream). Groundwater: Applications Guide example 22,
GroundwaterInterac plan 01 (interflow to two reaches and two storage areas). Rain: BaldEagleCrkMulti2D plan 06
(gridded rain and infiltration on the 18,066-cell 2D area), about a minute a 6-hour window: slow.
Brushy Creek: FEMA's BLE model of HUC10 1207020504 (403,801 cells, a design-storm hyetograph), staged by
tools/graft_geometry.py: a couple of minutes for its first hour: slow.
"""

from __future__ import annotations

import numpy as np
import pytest

from hecras_bmi.bmi import _last
from hecras_bmi.units import FT3

DAY = 86400.0
WS = "channel_water_surface__elevation"
Q = "channel_water_x-section__volume_flow_rate"
XS_VOL = "channel_water_x-section__time_integral_of_volume_flow_rate"
QB = "boundary_water__volume_flow_rate"
B_VOL = "boundary_water__time_integral_of_volume_flow_rate"


def test_metadata_1d(make_bmi):
    m = make_bmi("baldeagle-1d")
    assert m.get_input_var_names() == (QB, "structure_gate__opening_height")
    assert m.get_time_units() == "s" and m.get_start_time() == 0.0
    assert m.get_end_time() == 149 * 3600
    assert m.get_time_step() == DAY
    g = m.get_var_grid(WS)
    assert m.get_grid_type(g) == "points" and m.get_grid_size(g) == 178
    ids = m.object_ids(g)
    assert ids[0] == "Bald Eagle/Loc Hav/138154.4" and len(set(ids)) == 178
    x = m.get_grid_x(g, np.empty(178))
    y = m.get_grid_y(g, np.empty(178))
    assert np.isfinite(x).all() and np.isfinite(y).all()
    # the boundary sits at the upstream cross section
    gb = m.get_var_grid(QB)
    assert m.object_ids(gb) == ["River: Bald Eagle  Reach: Loc Hav  RS: 138154.4"]
    assert m.get_grid_x(gb, np.empty(1))[0] == pytest.approx(x[0])
    # states are NaN until HEC-RAS has run; the input reads the plan's own flow
    assert np.isnan(m.get_value_ptr(WS)).all()
    assert m.get_value_ptr(QB)[0] == pytest.approx(m._bnd["flow"][0].pairs[0][1] * FT3)


def test_time_checks(make_bmi):
    m = make_bmi("baldeagle-1d")
    with pytest.raises(ValueError, match="whole hours"):
        m.update_until(1800)
    with pytest.raises(ValueError, match="past the plan's end"):
        m.update_until(m.get_end_time() + 3600)
    with pytest.raises(ValueError, match="already at"):
        m.update_until(0)


def test_daily_updates_match_one_window(make_bmi):
    """Two days as two restarted windows against the same two days as one run."""
    one = make_bmi("baldeagle-1d")
    one.update_until(2 * DAY)
    two = make_bmi("baldeagle-1d")
    two.update()
    day1_vol = two.get_value_ptr(_last(XS_VOL)).copy()
    two.update()
    assert two.get_current_time() == one.get_current_time() == 2 * DAY
    assert len(two.windows) == 2
    # restarts are close, not bit for bit (README: flows are kept in single precision in the restart file)
    assert np.abs(two.get_value_ptr(WS) - one.get_value_ptr(WS)).max() < 0.005
    q1 = one.get_value_ptr(Q)
    assert np.abs(two.get_value_ptr(Q) - q1).max() < 0.005 * q1.max()
    # volumes since the start are the sum of each update's, and agree with one window's
    assert two.get_value_ptr(XS_VOL) == pytest.approx(day1_vol + two.get_value_ptr(_last(XS_VOL)),
                                                      rel=1e-12)
    assert two.get_value_ptr(XS_VOL) == pytest.approx(one.get_value_ptr(XS_VOL), rel=1e-3)
    # the boundary's water is the plan's hydrograph, integrated as HEC-RAS interpolates it
    assert two.get_value_ptr(B_VOL)[0] == pytest.approx(one.get_value_ptr(B_VOL)[0], rel=1e-12)


def test_set_flow_reaches_hec_ras(make_bmi):
    m = make_bmi("baldeagle-1d")
    m.update()                                   # day 1 on the plan's own hydrograph
    m.set_value(QB, np.array([1000.0]))
    taken = m.get_value_ptr(QB)[0]
    # the .b file holds eight characters: 1000 m3 s-1 is 35314.67 cfs
    assert taken == pytest.approx(1000.0, rel=1e-6) and taken != 1000.0
    assert taken / FT3 == pytest.approx(35314.67, abs=1e-6)
    for day in (2, 3):                           # held until set again
        m.update()
        assert m.get_value_ptr(_last(B_VOL))[0] == pytest.approx(taken * DAY, rel=1e-12)
        # the upstream cross section carries it (within the first node's own balance)
        assert m.get_value_ptr(Q)[0] == pytest.approx(taken, rel=0.01)
        assert m.get_value_ptr(_last(XS_VOL))[0] == pytest.approx(taken * DAY, rel=0.01)


def test_values_are_si(make_bmi):
    m = make_bmi("baldeagle-1d", time_step=6 * 3600.0)
    m.update()
    assert m.get_current_time() == 6 * 3600
    ws = m.get_value_ptr(WS)
    # Bald Eagle Creek runs about 165-205 m above sea level (540-670 ft)
    assert 150 < ws.min() and ws.max() < 210
    assert np.isfinite(m.get_value_ptr("channel_water_flow__speed")).all()


@pytest.mark.slow
def test_2d_two_hours(make_bmi):
    m = make_bmi("baldeagle-2d", time_step=2 * 3600.0)
    g = m.get_var_grid("model_grid_cell_water__depth")
    assert m.get_grid_type(g) == "unstructured"
    assert m.get_grid_face_count(g) == 18066
    assert m.get_var_location("model_grid_cell_water__depth") == "face"
    assert m.get_var_location("model_grid_cell_face_water_flow__normal_component_of_velocity") == "edge"
    n_nodes = m.get_grid_node_count(g)
    face_nodes = m.get_grid_face_nodes(g, np.empty(int(m.get_grid_nodes_per_face(g, np.empty(18066, int)).sum()), int))
    assert 0 <= face_nodes.min() and face_nodes.max() < n_nodes
    assert m.object_ids(m.get_var_grid(QB)) == ["2D: BaldEagleCr BCLine: Upstream Inflow"]

    m.set_value(QB, np.array([500.0]))
    m.update()
    taken = m.get_value_ptr(QB)[0]
    assert taken == pytest.approx(500.0, rel=1e-6)           # single precision in the plan HDF
    assert m.get_value_ptr(_last(B_VOL))[0] == pytest.approx(taken * 7200, rel=1e-12)
    depth = m.get_value_ptr("model_grid_cell_water__depth")
    assert (depth >= 0).all() and (depth > 0).any()
    assert np.isfinite(m.get_value_ptr("model_grid_cell_face_water_flow__normal_component_of_velocity")).all()
    assert m.get_value_ptr("flow-area_water__volume")[0] > 0


def test_linked_1d_2d(make_bmi):
    """HEC's 'PMF with Multi 2D Areas' plan (breaches off): a 1D river joined to three 2D areas and three storage
    areas by eleven lateral structures, with point and uniform lateral inflows."""
    m = make_bmi("baldeagle-1d2d", time_step=6 * 3600.0)
    sa = m.get_var_grid("storage-area_water__volume")
    assert m.object_ids(sa) == ["190", "195", "255"]
    st = m.object_ids(m.get_var_grid("structure_water__volume_flow_rate"))
    assert "Lateral Structures/Bald Eagle Cr. Lock Haven 74000" in st         # river to 2D area 194
    assert "Connection/LockhavenTo190" in st                                   # 2D area to storage area
    assert m.object_ids(m.get_var_grid("flow-area_water__volume")) == ["193", "194", "LockHaven"]
    ids = m.object_ids(m.get_var_grid(QB))
    assert len(ids) == 8                                                       # upstream, 4 point and 3 uniform laterals
    k = ids.index("River: Bald Eagle Cr.  Reach: Lock Haven  RS: 1 to -897")
    m.set_value_at_indices(QB, np.array([k]), np.array([200.0]))
    m.update()
    assert m.get_value_ptr(_last(B_VOL))[k] == pytest.approx(m.get_value_ptr(QB)[k] * 6 * 3600, rel=1e-12)
    for name in ("storage-area_water_surface__elevation", "storage-area_water__volume",
                 "structure_water__volume_flow_rate", "structure_headwater_surface__elevation",
                 "model_grid_cell_water__depth", "channel_water_surface__elevation"):
        assert np.isfinite(m.get_value_ptr(name)).all(), name
    # the run folder doesn't fill with HEC-RAS's detailed log (over 100 MB a window for this model)
    assert not any(f.stat().st_size > 50e6 for f in m.run_dir.iterdir())


def test_water_quality_is_refused_on_a_plan_with_2d_areas(tmp_path):
    """HEC-RAS 7.0.1's water quality engine is 1D: on the linked 1D/2D plan it is refused at initialize, with the
    plan's 2D areas named, before anything else is read (docs/water-quality.md, "Plans with 2D areas")."""
    from conftest import ENGINE, _plan
    from hecras_bmi import HecRasBmi

    plan = _plan("baldeagle-1d2d")
    toml = tmp_path / "wq.toml"
    toml.write_text(f'plan = "{plan}"\nengine = "{ENGINE}"\nrun_dir = "{tmp_path / "run"}"\n'
                    "[water_quality]\nstep = 600\n")
    with pytest.raises(ValueError, match=r"has 2D flow areas \(193, 194, LockHaven\).*water quality is 1D"):
        HecRasBmi().initialize(str(toml))


def test_stage_boundary(make_bmi):
    m = make_bmi("mixed-stage", time_step=6 * 3600.0)
    s = "boundary_water_surface__elevation"
    assert s in m.get_input_var_names()
    assert m.object_ids(m.get_var_grid(s)) == ["River: Mixed Reach  Reach: Mixed Reach  RS: 0.00000"]
    own = m.get_value_ptr(s)[0]
    m.set_value(s, np.array([own + 0.5]))
    m.update()
    held = m.get_value_ptr(s)[0]
    assert held == pytest.approx(own + 0.5, abs=1e-5)                  # as written in the .b file
    assert m.get_value_ptr(WS)[-1] == pytest.approx(held, abs=1e-5)    # the downstream section is at it


def test_gate_opening(make_bmi):
    import h5py
    m = make_bmi("baldeagle-1d")
    g = "structure_gate__opening_height"
    assert m.object_ids(m.get_var_grid(g)) == ["Inline Structures/Bald Eagle Loc Hav 81500/Gate #1"]
    with pytest.raises(ValueError):
        m.set_value(g, np.array([-1.0]))
    m.set_value(g, np.array([0.5]))
    m.update()
    with h5py.File(m.run_dir / "BaldEagle.p01.tmp.hdf", "r") as h:
        gate = h["Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series/Inline Structures/"
                 "Bald Eagle Loc Hav 81500/Gate Groups/Gate #1"][()]
    assert gate[:, 1] * 0.3048 == pytest.approx(np.full(len(gate), m.get_value_ptr(g)[0]), abs=1e-6)


def test_groundwater_interflow(make_bmi):
    m = make_bmi("groundwater", time_step=6 * 3600.0)
    w, q = "groundwater-interflow_sat-zone_top__elevation", "groundwater-interflow_water__volume_flow_rate"
    ids = m.object_ids(m.get_var_grid(w))
    assert ids == ["River: Fall River  Reach: Upper Reach  RS: 10.3 to 9.9",
                   "River: Fall River  Reach: Lower Reach  RS: 9.7 to 9.4", "SA: Upper Pond", "SA: Lower Pond"]
    m.update()
    sa = m.object_ids(m.get_var_grid("storage-area_water_surface__elevation")).index("Upper Pond")
    pond = m.get_value_ptr("storage-area_water_surface__elevation")[sa]
    k = ids.index("SA: Upper Pond")
    # a water table above the pond feeds it: HEC-RAS's sign is positive from the pond into the ground
    m.set_value_at_indices(w, np.array([k]), np.array([pond + 2.0]))
    m.update()
    gv = "groundwater-interflow_water__last-update_time_integral_of_volume_flow_rate"
    assert m.get_value_ptr(q)[k] < 0 and m.get_value_ptr(gv)[k] < 0
    m.set_value_at_indices(w, np.array([k]), np.array([pond - 2.0]))
    m.update()
    assert m.get_value_ptr(q)[k] > 0 and m.get_value_ptr(gv)[k] > 0


@pytest.mark.slow
def test_rain_on_cells(make_bmi):
    m = make_bmi("baldeagle-2d-rain", time_step=6 * 3600.0)
    r = "atmosphere_water__precipitation_leq-volume_flux"
    depth = "atmosphere_water__last-update_time_integral_of_precipitation_leq-volume_flux"
    assert m.get_var_grid(r) == m.get_var_grid("model_grid_cell_water__depth") and m.get_var_location(r) == "face"
    n = m.get_grid_face_count(m.get_var_grid(r))
    rate = np.full(n, np.nan)
    rate[: n // 2] = 10 / 1000 / 3600            # 10 mm an hour on half the cells; the rest keep the plan's rain
    m.set_value(r, rate)
    m.update()
    assert m.get_value_ptr(depth)[: n // 2] == pytest.approx(np.full(n // 2, 0.06), rel=1e-6)
    assert m.get_value_ptr(depth)[n // 2:].mean() < 0.03
    infil = m.get_value_ptr("soil_surface_water__last-update_time_integral_of_infiltration_volume_flux")
    assert (infil <= m.get_value_ptr(depth) + 1e-9).all()


def _hec_ras_precipitation(m) -> np.ndarray:
    """HEC-RAS's own precipitation on each 2D cell over the last window (m), from the results the BMI read."""
    import h5py

    from hecras_bmi.bmi import TS, _DEPTH, _attr

    out = []
    with h5py.File(m._tmp, "r") as h:
        for a, n in zip(m._mesh.areas, m._mesh.cell_count):
            ds = h[f"{TS}/2D Flow Areas/{a}/Cell Cumulative Precipitation Depth"]
            d = ds[-1, :n].astype(np.float64) - ds[0, :n].astype(np.float64)
            out.append(d * _DEPTH[_attr(ds.attrs, "Units").lower()])
    return np.concatenate(out)


@pytest.mark.slow
def test_added_water_on_cells(make_bmi):
    """Water added to 2D cells (0.11.0) arrives whole: what each cell was given is what was asked (to single
    precision), HEC-RAS's precipitation on those cells rises by it and nowhere else while the precipitation totals
    (rain alone, 0.13.0) don't, and the 2D area's volume by it less what infiltration took on those cells (checked once against HEC-RAS's volume accounting: Cells Surface Area
    is the area it uses)."""
    add = "model_grid_cell_water~added__volume_flow_rate"
    got, rain = "model_grid_cell_water~added__last-update_time_integral_of_volume_flow_rate", "atmosphere_water__last-update_time_integral_of_precipitation_leq-volume_flux"
    infil, vol = "soil_surface_water__last-update_time_integral_of_infiltration_volume_flux", "flow-area_water__volume"
    runs = {}
    for q in (0.0, 2.0):
        m = make_bmi("baldeagle-2d-rain", time_step=6 * 3600.0)
        area = np.array(m.get_value_ptr("model_grid_cell__area"), float)
        cells = np.argsort(m.get_value_ptr("model_grid_cell_land_surface__min_of_elevation"))[:20]
        r = np.zeros(area.size)
        r[cells] = q
        m.set_value(add, r)
        m.update()
        runs[q] = {k: np.array(m.get_value_ptr(k), float) for k in (got, rain, infil, vol)}
        runs[q]["hec"] = _hec_ras_precipitation(m)
        assert np.all(m.get_value_ptr(add) == r)
        # the plan's own rain read back without the added water, as the rate and as the total
        assert m.get_value_ptr("atmosphere_water__precipitation_leq-volume_flux") == pytest.approx(
            runs[q][rain] / 21600, abs=1e-12)
        # 0.13.0: rain and added water make up HEC-RAS's precipitation, which the total held before
        assert runs[q][rain] + runs[q][got] / area == pytest.approx(runs[q]["hec"], abs=1e-9)
    a, b = runs[0.0], runs[2.0]
    assert a[got].sum() == 0
    assert b[got][cells] == pytest.approx(np.full(20, 2.0 * 21600), rel=1e-6)
    assert np.delete(b[got], cells).sum() == 0
    assert (b["hec"] - a["hec"])[cells] * area[cells] == pytest.approx(b[got][cells], rel=1e-6)
    assert np.abs(np.delete(b["hec"] - a["hec"], cells)).max() < 1e-8
    # rain alone doesn't move with the added water: elsewhere to 1e-8 m, and on the cells given water to the single
    # precision of HEC-RAS's cumulative depth, which the added water makes larger there
    assert np.abs(np.delete(b[rain] - a[rain], cells)).max() < 1e-8
    assert (np.abs(b[rain] - a[rain])[cells] <= 8 * np.finfo(np.float32).eps * b["hec"][cells]).all()
    taken = ((b[infil] - a[infil]) * area).sum()
    assert 0 < taken < 0.01 * b[got].sum()
    assert (b[vol] - a[vol]).sum() == pytest.approx(b[got].sum() - taken, rel=1e-5)


def test_added_water_refused(make_bmi):
    m = make_bmi("baldeagle-2d-rain", time_step=6 * 3600.0)
    add = "model_grid_cell_water~added__volume_flow_rate"
    n = m.get_grid_face_count(m.get_var_grid(add))
    with pytest.raises(ValueError, match="at least 0"):
        m.set_value(add, np.full(n, -1.0))
    with pytest.raises(ValueError, match="at least 0"):
        m.set_value(add, np.full(n, np.nan))


def test_no_added_water_without_gridded_rain(make_bmi):
    m = make_bmi("baldeagle-2d", time_step=3600.0)
    assert "model_grid_cell_water~added__volume_flow_rate" not in m.get_input_var_names()


def test_precipitation_totals_are_rain_alone():
    """0.13.0: the precipitation totals are rain alone. HEC-RAS's precipitation includes the water added to a cell
    (written into its gridded rain); the totals take it out, and rain plus the added water is HEC-RAS's
    precipitation, what the totals held before. No engine: two windows' results, as HEC-RAS writes them, read by
    the BMI's own reader."""
    import h5py
    from types import SimpleNamespace

    import hecras_bmi.bmi as B

    area = np.array([100.0, 250.0, 400.0])
    m = B.HecRasBmi()
    m._mesh = SimpleNamespace(areas=["A"], cell_count=[3], n_cells=3, cell_area=area)
    m._rain_depth = 0.001                                    # the plan's gridded rain in mm
    m._rain_held = np.full(3, np.nan)
    names = {B.INPUT_RAIN: "m s-1", B.RAIN_DEPTH: "m", B._last(B.RAIN_DEPTH): "m", B.ADDED_VOL: "m3",
             B._last(B.ADDED_VOL): "m3"}
    m._vars = {n: B._Var(0, u, np.zeros(3), "face") for n, u in names.items()}
    windows = [  # HEC-RAS's cumulative precipitation at the window's start and end (mm), and the added water (mm)
        (np.array([0.0, 0.0, 0.0]), np.array([5.0, 7.5, 10.0]), np.array([0.0, 2.5, 10.0])),
        (np.array([5.0, 7.5, 10.0]), np.array([9.0, 12.0, 21.0]), np.array([0.0, 0.5, 4.0])),
    ]
    hec_total, added_total = np.zeros(3), np.zeros(3)
    for start, end, added in windows:
        m._added_last = added
        with h5py.File("ts.h5", "w", driver="core", backing_store=False) as h:
            ds = h.create_dataset("2D Flow Areas/A/Cell Cumulative Precipitation Depth",
                                  data=np.vstack([start, end]).astype(np.float32))
            ds.attrs["Units"] = b"mm"
            m._read_rain(h, 3600.0)
        hec = (end - start) * 0.001                          # m: what the totals held before 0.13.0
        rain = m._vars[B._last(B.RAIN_DEPTH)].value
        got = m._vars[B._last(B.ADDED_VOL)].value
        assert rain == pytest.approx(hec - added * 0.001, abs=1e-12)
        assert rain + got / area == pytest.approx(hec, abs=1e-12)
        assert m._vars[B.INPUT_RAIN].value == pytest.approx(rain / 3600.0, abs=1e-15)
        hec_total += hec
        added_total += got
    assert m._vars[B.RAIN_DEPTH].value + m._vars[B.ADDED_VOL].value / area == pytest.approx(hec_total, abs=1e-12)
    assert m._vars[B.ADDED_VOL].value == pytest.approx(added_total, abs=1e-12)


def _line(m, name):
    ids = m.object_ids(m.get_var_grid(QB))
    return next(i for i, x in enumerate(ids) if x.endswith(name))


def test_internal_lines_and_outer_lines(make_bmi):
    """baldeagle-2d-line (tools/internal_lines.py): Channel Line lies inside channel cell 17296, Bank Line on a bank
    cell; the outer lines aren't internal and take no negative flow."""
    m = make_bmi("baldeagle-2d-line", time_step=2 * 3600.0)
    ch = m.internal_line(_line(m, "Channel Line"))
    assert ch.cells.tolist() == [17296] and ch.shares.tolist() == [1.0]
    assert m.internal_line(_line(m, "Bank Line")) is not None
    up = _line(m, "Upstream Inflow")
    assert m.internal_line(up) is None
    with pytest.raises(ValueError, match="outer line"):
        m.set_value_at_indices(QB, np.array([up]), np.array([-1.0]))
    with pytest.raises(ValueError, match="outer line"):
        m.set_series(QB, [up], [0.0, 7200.0], [-1.0, -1.0])


@pytest.mark.slow
def test_a_withdrawal_on_an_internal_line(make_bmi):
    """A negative flow on an internal line inside a wet channel cell leaves the 2D area whole: over a window the
    area's volume falls by exactly the water asked (against a run with the line at zero), as
    boundary_water__last-update_time_integral_of_volume_flow_rate reports it (0.11.0; HEC-RAS 7.0.1, Bald Eagle 2D
    plan 06, 2 h windows)."""
    vol, got = {}, {}
    for q in (0.0, -50.0):
        m = make_bmi("baldeagle-2d-line", time_step=2 * 3600.0)
        i = _line(m, "Channel Line")
        m.update()
        m.set_value_at_indices(QB, np.array([i]), np.array([q]))
        m.update()
        vol[q] = float(np.sum(m.get_value_ptr("flow-area_water__volume")))
        held = float(m.get_value_ptr(QB)[i])   # the flow as the plan HDF holds it (single precision)
        assert held == pytest.approx(q, rel=1e-6)
        assert m.get_value_ptr(_last(B_VOL))[i] == pytest.approx(held * 7200, rel=1e-12)
        inflow = m.get_value_ptr("internal-line_water~incoming__last-update_time_integral_of_volume_flow_rate")
        assert np.isnan(inflow[_line(m, "Upstream Inflow")])
        got[q] = float(inflow[i])
    assert vol[-50.0] - vol[0.0] == pytest.approx(-50.0 * 7200, rel=1e-5)
    # the river through the line's cell: about 80 m3 s-1 either way; with the withdrawal its neighbours gave the cell
    # most of the water taken (its own storage the rest)
    assert got[0.0] / 7200 == pytest.approx(80.0, rel=0.1)
    assert got[-50.0] > got[0.0]


@pytest.mark.slow
def test_a_dry_internal_line_is_refused_and_not_advanced(make_bmi):
    """A window in which an internal line takes water and one of its cells goes dry is refused (HEC-RAS would book
    the dry cell's share as taken) and the model stays where it was: the same window then runs with the flow
    lowered, from the same restart."""
    from hecras_bmi import DryLineError

    m = make_bmi("baldeagle-2d-line", time_step=2 * 3600.0)
    i = _line(m, "Bank Line")
    m.update()
    m.set_value_at_indices(QB, np.array([i]), np.array([-5.0]))
    with pytest.raises(DryLineError, match="Bank Line") as e:
        m.update()
    assert list(e.value.dry) == [i]
    assert m.get_current_time() == 7200.0 and len(m.windows) == 1
    m.set_value_at_indices(QB, np.array([i]), np.array([0.0]))
    m.update()
    assert m.get_current_time() == 14400.0 and len(m.windows) == 2
    assert m.get_value_ptr(_last(B_VOL))[i] == 0.0
    plain = make_bmi("baldeagle-2d-line", time_step=2 * 3600.0)
    plain.update()
    plain.update()
    ws = "model_grid_cell_water_surface__elevation"
    assert np.array_equal(m.get_value_ptr(ws), plain.get_value_ptr(ws))


@pytest.mark.slow
def test_precipitation_hydrograph_plan(make_bmi):
    """FEMA's Brushy Creek BLE model (docs/real-models.md): 403,801 cells, rain as one hyetograph on the 2D area.
    Each cell's rain is reported though it can't be set; the first hour is the hyetograph's first hour."""
    import h5py

    m = make_bmi("brushy-ble", time_step=3600.0)
    assert "atmosphere_water__precipitation_leq-volume_flux" not in m.get_input_var_names()
    assert m.get_grid_face_count(m.get_var_grid("model_grid_cell_water__depth")) == 403_801
    m.update()
    with h5py.File(m._source, "r") as h:
        p = h["Event Conditions/Unsteady/Boundary Conditions/Precipitation Hydrographs/2D: 1207020504"][()]
    want = p[(p[:, 0] > 0) & (p[:, 0] <= 1 / 24 + 1e-9), 1].sum() * 0.0254
    rain = m.get_value_ptr("atmosphere_water__last-update_time_integral_of_precipitation_leq-volume_flux")
    assert rain == pytest.approx(np.full(rain.size, want), rel=1e-4)
    infil = m.get_value_ptr("soil_surface_water__last-update_time_integral_of_infiltration_volume_flux")
    assert (infil <= rain + 1e-9).all()


# ---------------------------------------------------------------- an SI plan (0.5.0: the .b## holds U.S. units)

SI_IDS = ["River: Chester Creek  Reach: Upstream Reach  RS: 13.6",
          "River: Chester Creek  Reach: Upstream Reach  RS: 13.18 to 12.75",
          "River: Chester Creek  Reach: Upstream Reach  RS: 10.2 to 9.35",
          "River: Chester Creek  Reach: Upstream Reach  RS: 5.95 to 5.10",
          "River: Chester Creek  Reach: Upstream Reach  RS: 8.5 to 7.65"]


def _results(m):
    import h5py
    with h5py.File(m._tmp, "r") as h:
        ts = h["Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series"]
        xs = {k: ts[f"Cross Sections/{k}"][-1].astype(float) for k in ("Flow Lateral", "Water Surface")}
        gw = ts["Groundwater Interflow"]
        sv = gw[next(iter(gw))]["Structure Variables"][-1].astype(float)
    return xs, sv


def test_si_plan_inputs_are_si(make_bmi):
    """tools/si_units_probe.py's plan (HEC's Nutrient Example, SI, with a stage, a point lateral and a groundwater
    interflow): every input reads and reaches HEC-RAS in SI, though the .b## holds cfs and feet."""
    m = make_bmi("nutrient-si")
    assert m.units.system == "SI Units"
    assert m.object_ids(m.get_var_grid(QB)) == SI_IDS
    # the plan's own series, as HEC-RAS takes them: 26.486 cfs, 35.31467 cfs, ..., 5351.05 ft
    assert m.get_value_ptr(QB) == pytest.approx([0.75, 1.0, 1.0, -1.0, 0.5], rel=2e-5)
    stage, gw = "boundary_water_surface__elevation", "groundwater-interflow_sat-zone_top__elevation"
    assert m.get_value_ptr(stage)[0] == pytest.approx(1631.0, abs=2e-3)
    # Ras.exe copied the plan's 1641 m groundwater stage into the .b## as 1641, which the engine reads as feet
    assert m.get_value_ptr(gw)[0] == pytest.approx(1641 * 0.3048)
    m.update()
    xs, sv = _results(m)
    ids = m.object_ids(m.get_var_grid(WS))
    assert xs["Flow Lateral"][ids.index("Chester Creek/Upstream Reach/8.5")] == pytest.approx(0.5, rel=1e-5)
    assert sv[1] == pytest.approx(1641 * 0.3048, abs=1e-3)         # Stage GW, as the engine took it
    assert m.get_value_ptr(_last(B_VOL))[4] == pytest.approx(0.5 * DAY, rel=1e-5)

    m.set_value(QB, np.array([0.8, 2.0, 1.0, -0.5, 0.0429644]))
    m.set_value(stage, np.array([1631.5]))
    m.set_value(gw, np.array([1641.0]))
    held = m.get_value_ptr(QB).copy()
    assert held == pytest.approx([0.8, 2.0, 1.0, -0.5, 0.0429644], rel=1e-5)
    # 0.0429644 m3 s-1 is 1.517273 cfs in the .b##: what HEC-RAS takes
    assert held[4] / 0.028316846592 == pytest.approx(1.517273, abs=5e-7)
    m.update()
    xs, sv = _results(m)
    k = {i: ids.index(f"Chester Creek/Upstream Reach/{i}") for i in ("13.18", "8.5")}
    assert xs["Flow Lateral"][k["8.5"]] == pytest.approx(held[4], rel=1e-5)
    assert m.get_value_ptr(_last(B_VOL)) == pytest.approx(held * DAY, rel=1e-12)
    assert m.get_value_ptr(WS)[-1] == pytest.approx(m.get_value_ptr(stage)[0], abs=1e-4)
    assert m.get_value_ptr(stage)[0] == pytest.approx(1631.5, abs=2e-3)
    assert sv[1] == pytest.approx(1641.0, abs=1e-3)
    # a water table above the river feeds it (HEC-RAS's sign: positive into the ground)
    assert m.get_value_ptr("groundwater-interflow_water__volume_flow_rate")[0] < 0
    assert m.get_value_ptr(Q)[0] == pytest.approx(held[0], rel=1e-4)


def _wq_bmi(tmp_path, bc=None):
    from conftest import ENGINE, _plan
    from hecras_bmi import HecRasBmi

    plan = _plan("nutrient-si")
    toml = tmp_path / "wq.toml"
    toml.write_text(f'plan = "{plan}"\nengine = "{ENGINE}"\nrun_dir = "{tmp_path / "run"}"\n[water_quality]\n'
                    f'step = 600\nrunner = "native"\n' + (f'bc = "{bc}"\n' if bc else ""))
    m = HecRasBmi()
    m.initialize(str(toml))
    return m


def test_si_plan_lateral_flow_goes_into_the_bc_too(tmp_path):
    """With water quality, a flow set on a lateral is held for the .bc## too, in m3 s-1 with its sign; an upstream
    inflow isn't (the water quality engine takes it from the hydraulics)."""
    m = _wq_bmi(tmp_path)
    assert m._lat_of == {1: "Lateral Uniform Lateral: Chester Creek Upstream Reach 13.18 - 12.75",
                         2: "Lateral Uniform Lateral: Chester Creek Upstream Reach 10.2 - 9.35",
                         3: "Lateral Uniform Lateral: Chester Creek Upstream Reach 5.95 - 5.10",
                         4: "Lateral Point Lateral: Chester Creek Upstream Reach 8.5"}
    m.set_value_at_indices(QB, np.array([0, 3, 4]), np.array([0.9, -0.25, 0.0429644]))
    q = m.get_value_ptr(QB)
    assert m._wq.held_lat == {m._lat_of[3]: [(0.0, q[3])], m._lat_of[4]: [(0.0, q[4])]}
    assert q[3] < 0
    m.finalize()


def test_si_plan_bc_must_agree_with_the_b(tmp_path):
    """A .bc## whose lateral carries other water than the .b##'s is refused at initialize."""
    from hecras_bmi.wq import Bc

    from conftest import _plan
    b = Bc.read(_plan("nutrient-si").parent / "WaterQualityExamp.bc02")
    s = next(x for x in b.series() if x.label == "Lateral Point Lateral: Chester Creek Upstream Reach 8.5")
    b.set_series(s, [(0.0, 17.65733), (4.0, 17.65733)])     # cfs, as the .b## holds it
    b.write(tmp_path / "bad.bc02")
    with pytest.raises(ValueError, match="other water than the hydraulics"):
        _wq_bmi(tmp_path, tmp_path / "bad.bc02")


def test_negative_flow_only_on_laterals(make_bmi):
    """A withdrawal is a negative flow on a point or uniform lateral inflow; an upstream end can't take one (it would
    draw through the model's door, not from a reach). Laterals keep their sign in the .b##, as HEC-RAS takes it."""
    m = make_bmi("nutrient-si")
    ids = m.object_ids(m.get_var_grid(QB))
    with pytest.raises(ValueError, match="not a lateral inflow"):
        m.set_value_at_indices(QB, np.array([0]), np.array([-0.1]))
    with pytest.raises(ValueError, match="not a lateral inflow"):
        m.set_value(QB, np.array([-0.1, 1.0, 1.0, -1.0, 0.5]))
    assert m.get_value_ptr(QB)[0] == pytest.approx(0.75, rel=2e-5)   # nothing held from the refused calls
    m.set_value_at_indices(QB, np.array([1, 3, 4]), np.array([-0.05, -2.5, -0.0429644]))
    assert m.get_value_ptr(QB)[[1, 3, 4]] == pytest.approx([-0.05, -2.5, -0.0429644], rel=1e-5)
    m.update()
    xs, _ = _results(m)
    xids = m.object_ids(m.get_var_grid(WS))
    assert xs["Flow Lateral"][xids.index("Chester Creek/Upstream Reach/8.5")] == pytest.approx(-0.0429644, rel=1e-5)
    assert m.get_value_ptr(_last(B_VOL))[4] == pytest.approx(-0.0429644 * DAY, rel=1e-5)
    assert ids[0].endswith("RS: 13.6")


def test_wq_output_options_are_checked(tmp_path):
    """The engine's own outputs are asked for in [water_quality]; a pathway the plan's kinetics lack, or a flag
    that isn't true or false, is refused at initialize."""
    from conftest import ENGINE, _plan
    from hecras_bmi import HecRasBmi

    plan = _plan("nutrient-si")

    def init(extra):
        toml = tmp_path / "wq.toml"
        toml.write_text(f'plan = "{plan}"\nengine = "{ENGINE}"\nrun_dir = "{tmp_path / "run"}"\n[water_quality]\n'
                        f'step = 600\nrunner = "native"\n{extra}\n')
        m = HecRasBmi()
        m.initialize(str(toml))
        return m

    with pytest.raises(ValueError, match="no pathway \\['q_nett'\\]"):
        init('pathways = ["q_net", "q_nett"]')
    with pytest.raises(ValueError, match="summary must be true or false"):
        init('summary = "yes"')
    with pytest.raises(ValueError, match="pathways must be a list"):
        init('pathways = "q_net"')
    with pytest.raises(ValueError, match="cell_length must be one of 'engine', 'channel', not 'reach'"):
        init('cell_length = "reach"')
    init('cell_length = "channel"').finalize()
    m = init('pathways = ["q_net", "q_latent"]\nsummary = true\noutput_every_step = true')
    w = m._wq
    assert (w.pathways, w.summary, w.every_step) == (["q_net", "q_latent"], True, True)
    assert w.cell_length == "engine"                              # HEC-RAS's own, unless asked
    for name, units in (("channel_water__volume", "m3"), ("channel_water_surface__area", "m2")):
        assert name in m.get_output_var_names() and name not in m.get_input_var_names()
        assert m.get_var_units(name) == units
        assert m.get_var_grid(name) == m.get_var_grid("channel_water__temperature")
        assert np.all(np.isnan(m.get_value_ptr(name)))           # none until a window has run
    with pytest.raises(ValueError, match="no window has run"):
        m.wq_hydraulics()
    m.finalize()


# ---------------------------------------------------------------- series over an update (0.8.0)

def _all_results(m) -> dict:
    """Every dataset of the window's results time series, as HEC-RAS wrote it."""
    import h5py
    out = {}
    with h5py.File(m._tmp, "r") as h:
        h["Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series"].visititems(
            lambda k, o: out.__setitem__(k, o[()]) if isinstance(o, h5py.Dataset) else None)
    return out


def _same_results(a: dict, b: dict) -> bool:
    return a.keys() == b.keys() and all(np.array_equal(a[k], b[k]) for k in a)


def test_series_of_the_plans_own_hydrograph_runs_bit_identical(make_bmi):
    """Bald Eagle's upstream hydrograph is hourly in its .b01: given through set_series a day at a time (the plan's
    own points from plan_series), the windows' files and every result are those of the windows run on the plan's
    own series."""
    own, ser = make_bmi("baldeagle-1d"), make_bmi("baldeagle-1d")
    for _ in range(2):
        t = ser.get_current_time()
        p = ser.plan_series(QB, 0, t, t + DAY)
        assert len(p.times) == 25 and np.array_equal(p.times, t + np.arange(25) * 3600.0)
        ser.set_series(QB, [0], p.times - t, p.values)
        own.update()
        ser.update()
        assert (ser.run_dir / "BaldEagle.b01").read_text() == (own.run_dir / "BaldEagle.b01").read_text()
        assert _same_results(_all_results(ser), _all_results(own))
        assert ser.get_value_ptr(_last(B_VOL))[0] == pytest.approx(
            own.get_value_ptr(_last(B_VOL))[0], rel=1e-12)
        s = ser.boundary_series(QB, 0)
        assert np.array_equal(s.values, own.boundary_series(QB, 0).values)
        assert s.volume == ser.get_value_ptr(_last(B_VOL))[0]
        assert ser.get_value_ptr(QB)[0] == own.get_value_ptr(QB)[0] == s.values[-1]


def test_a_constant_series_is_the_held_value(make_bmi):
    """A constant flow set as a series, two points or one an hour, runs bit-identical to the same flow held by
    set_value; with two points the .b## is the same file, and the water booked the same number."""
    held, two, hourly = (make_bmi("baldeagle-1d") for _ in range(3))
    q = 1234.5678
    held.set_value(QB, np.array([q]))
    two.set_series(QB, [0], [0.0, DAY], [q, q])
    hourly.set_series(QB, [0], np.arange(25) * 3600.0, np.full(25, q))
    for m in (held, two, hourly):
        m.update()
    assert (two.run_dir / "BaldEagle.b01").read_text() == (held.run_dir / "BaldEagle.b01").read_text()
    r = _all_results(held)
    assert _same_results(_all_results(two), r) and _same_results(_all_results(hourly), r)
    vol = held.get_value_ptr(_last(B_VOL))[0]
    assert two.get_value_ptr(_last(B_VOL))[0] == vol == hourly.get_value_ptr(_last(B_VOL))[0]
    assert two.get_value_ptr(QB)[0] == held.get_value_ptr(QB)[0] == hourly.get_value_ptr(QB)[0]


def test_a_varying_series_reaches_hec_ras(make_bmi):
    """On the SI Nutrient plan: an hourly series on the upstream inflow and on a point lateral (a withdrawal part of
    the day) is the flow HEC-RAS computes at each output, the water booked is the trapezoid of the points as
    written, and the next update goes back to the boundary's own series."""
    import h5py
    m = make_bmi("nutrient-si")
    h = np.arange(25) * 3600.0
    up = 0.75 + 0.5 * np.sin(np.pi * h / DAY)                # m3 s-1
    lat = 0.05 * np.cos(2 * np.pi * h / DAY)                 # a point lateral, negative at midday
    m.set_series(QB, [0, 4], h, np.vstack([up, lat]))
    m.update()
    xids = m.object_ids(m.get_var_grid(WS))
    with h5py.File(m._tmp, "r") as f:
        ts = f["Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series"]
        assert np.allclose(ts["Time"][()] * DAY, h)
        q = ts["Cross Sections/Flow"][:, xids.index("Chester Creek/Upstream Reach/13.6")]
        ql = ts["Cross Sections/Flow Lateral"][:, xids.index("Chester Creek/Upstream Reach/8.5")]
    s_up, s_lat = m.boundary_series(QB, 0), m.boundary_series(QB, 4)
    assert np.array_equal(s_up.times, h) and np.array_equal(s_lat.times, h)
    assert s_up.values == pytest.approx(up, rel=2e-6) and s_lat.values == pytest.approx(lat, abs=2e-7)
    assert q == pytest.approx(s_up.values, rel=1e-6)          # HEC-RAS's flow at every output: the series
    assert ql[1:] == pytest.approx(s_lat.values[1:], abs=1e-6)   # (the window's first row has no lateral flow)
    vol = m.get_value_ptr(_last(B_VOL))
    trap = lambda s: float(np.sum((s.values[1:] + s.values[:-1]) / 2 * np.diff(s.times)))  # noqa: E731
    assert vol[0] == pytest.approx(trap(s_up), rel=1e-12) and vol[4] == pytest.approx(trap(s_lat), rel=1e-12)
    assert m.get_value_ptr(QB)[[0, 4]] == pytest.approx([s_up.values[-1], s_lat.values[-1]], rel=1e-12)
    m.update()                                               # back to the plan's own: 0.75 and 0.5 m3 s-1
    assert m.get_value_ptr(_last(B_VOL))[[0, 4]] == pytest.approx([0.75 * DAY, 0.5 * DAY], rel=2e-5)
    assert len(m.boundary_series(QB, 0).times) == 2


def test_series_are_checked(make_bmi):
    m = make_bmi("nutrient-si")
    h = np.arange(25) * 3600.0
    with pytest.raises(ValueError, match="between the plan's outputs"):
        m.set_series(QB, [0], [0.0, 1800.0, DAY], [1.0, 1.0, 1.0])
    with pytest.raises(ValueError, match="starting at 0"):
        m.set_series(QB, [0], h + 3600, np.ones(25))
    with pytest.raises(ValueError, match="finite"):
        m.set_series(QB, [0], h, np.full(25, np.nan))
    with pytest.raises(ValueError, match="not a lateral inflow"):
        m.set_series(QB, [0], h, -np.ones(25))
    with pytest.raises(ValueError, match="shape"):
        m.set_series(QB, [0, 1], h, np.ones((3, 25)))
    with pytest.raises(ValueError, match="past the plan's end"):
        m.set_series(QB, [0], [0.0, 5 * DAY], [1.0, 1.0])
    with pytest.raises(IndexError):
        m.set_series(QB, [9], h, np.ones(25))
    with pytest.raises(KeyError, match="can't take a series"):
        m.set_series("boundary_water__temperature", [0], h, np.ones(25))
    with pytest.raises(KeyError, match="can't take a series"):
        m.set_series("boundary_water_surface__elevation", [0], h, np.ones(25))
    m.set_series(QB, [0], h[:7], np.ones(7))                 # six hours, for a day's update
    with pytest.raises(ValueError, match="runs 21600 s, the update 86400 s"):
        m.update()
    assert m.get_current_time() == 0 and not m.windows
    m.update_until(6 * 3600)                                 # the series' span
    assert m.get_value_ptr(_last(B_VOL))[0] == pytest.approx(6 * 3600.0, rel=1e-6)


def test_series_on_a_lateral_go_into_the_bc_too(tmp_path):
    """With water quality configured, a lateral's series is refused if the .bc## has no series for it; the window's
    .bc## series is the .b##'s, converted (checked end to end in the VM: scripts/wq_series_test.py)."""
    m = _wq_bmi(tmp_path)
    h = np.arange(25) * 3600.0
    m.set_series(QB, [4], h, 0.05 * np.cos(2 * np.pi * h / DAY))
    m.set_series("boundary_water__temperature", [0], h, 15 + 5 * np.sin(2 * np.pi * h / DAY))
    t, v = m._pending["boundary_water__temperature"][0]
    assert np.array_equal(t, h) and v[6] == 20.0 and v[1] == float(f"{15 + 5 * np.sin(np.pi / 12):.7g}")
    with pytest.raises(ValueError, match="finite"):
        m.set_series("boundary_water__temperature", [0], h, np.full(25, np.nan))
    p = m.plan_series("boundary_water__temperature", 0, DAY, 2 * DAY)
    assert p.times[0] == DAY and p.times[-1] == 2 * DAY and p.volume is None
    m.finalize()


@pytest.mark.slow
def test_a_series_on_a_2d_line(make_bmi):
    """A 2D boundary line's series is written into the plan HDF (single precision; its days read to the second, as
    HEC-RAS reads them), and its water is the trapezoid of the points as stored."""
    m = make_bmi("baldeagle-2d", time_step=2 * 3600.0)
    t = np.array([0.0, 3600.0, 7200.0])
    m.set_series(QB, [0], t, [400.0, 600.123456, 500.0])
    m.update()
    s = m.boundary_series(QB, 0)
    assert np.array_equal(s.times, t)
    assert s.values == pytest.approx([400.0, 600.123456, 500.0], rel=1e-7)
    assert s.values[1] == pytest.approx(float(np.float32(600.123456 / FT3)) * FT3, rel=1e-12)
    vol = m.get_value_ptr(_last(B_VOL))[0]
    assert vol == pytest.approx(s.volume, rel=1e-12)
    assert vol == pytest.approx((400 + 2 * 600.123456 + 500) / 2 * 3600, rel=1e-6)


# ------------------------------------------------------------------ saved runs
@pytest.mark.parametrize("name", ["baldeagle-1d", "groundwater", "mixed-stage", "nutrient-si"])
def test_a_saved_run_continues_bit_identical_in_a_new_process(name, tmp_path):
    """scripts/save_state_test.py: three daily windows unbroken, against one window, the next window's inputs set (a
    series, held values), save_state, and load_state in a new process for the other two: every variable, every
    boundary's series, every dataset of each window's results, each .b## and the restart file the same, bit for
    bit."""
    import sys
    from pathlib import Path
    from conftest import ENGINE, _plan
    plan = _plan(name)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from save_state_test import main
    assert main([str(plan), "--work", str(tmp_path / "work"), "--engine", str(ENGINE)]) == 0


def test_save_state_and_load_state_refuse(make_bmi, tmp_path):
    """load_state takes the model saved, after initialize and before the first update; save_state writes only into
    an empty folder or one it wrote."""
    import json
    m = make_bmi("baldeagle-1d")
    m.update()
    m.set_value(QB, np.array([500.0]))
    saved = m.save_state(tmp_path / "saved")
    assert sorted(p.name for p in saved.iterdir()) == ["hydraulics", "manifest.json", "values.npz"]
    assert m.save_state(saved) == saved                     # its own folder: replaced
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "notes.txt").write_text("x")
    with pytest.raises(FileExistsError, match="isn't empty"):
        m.save_state(tmp_path / "other")
    with pytest.raises(RuntimeError, match="before the first update"):
        m.load_state(saved)
    with pytest.raises(FileNotFoundError, match="manifest.json"):
        make_bmi("baldeagle-1d").load_state(tmp_path / "other")
    with pytest.raises(ValueError, match="time_step 86400.0 saved, 3600.0 here"):
        make_bmi("baldeagle-1d", time_step=3600.0).load_state(saved)
    with pytest.raises(ValueError, match="the x file differs.*the plan HDF differs.*the .b02 differs.*the plan ends "
                                         "at 342000 s, before.*variables or their grids"):
        make_bmi("mixed-stage").load_state(saved)
    man = json.loads((saved / "manifest.json").read_text())
    (saved / "manifest.json").write_text(json.dumps({**man, "format": 99}))
    with pytest.raises(ValueError, match="format 99"):
        make_bmi("baldeagle-1d").load_state(saved)
    (saved / "manifest.json").write_text(json.dumps(man))
    n = make_bmi("baldeagle-1d")
    n.load_state(saved)
    assert n.get_current_time() == 86400.0 and len(n.windows) == 1
    assert n.get_value_ptr(QB)[0] == pytest.approx(500.0, rel=1e-6)    # held, as the .b## takes it
    assert n.get_value_ptr(QB)[0] == m.get_value_ptr(QB)[0]
    assert np.array_equal(n.boundary_series(QB, 0).values, m.boundary_series(QB, 0).values)


def test_a_state_saved_before_the_first_update(make_bmi, tmp_path):
    """Saved at the start, with a series set: the loaded model runs the first window as the saved one would."""
    a = make_bmi("baldeagle-1d", time_step=7200.0)
    b = make_bmi("baldeagle-1d", time_step=7200.0)
    for m in (a,):
        m.set_series(QB, [0], [0.0, 3600.0, 7200.0], [300.0, 400.0, 350.0])
    a.save_state(tmp_path / "saved")
    assert not (tmp_path / "saved" / "hydraulics").exists()
    b.load_state(tmp_path / "saved")
    a.update()
    b.update()
    assert _same_results(_all_results(a), _all_results(b))
    assert np.array_equal(a.boundary_series(QB, 0).values, b.boundary_series(QB, 0).values)


# ------------------------------------------------------------------ a later end
@pytest.mark.parametrize("save_after", [1, 2])
def test_a_run_saved_under_an_earlier_end_continues_under_a_later_one(save_after, tmp_path):
    """HEC's Nutrient Example staged twice by Ras.exe 7.0.1, ending after 2 days (nutrient-early) and after 4
    (nutrient-late): a run saved under the earlier end after a day, or at that end, loads under the later one and
    continues bit-identical to the run unbroken on either plan over the days they share, and to the run unbroken on
    the later plan to its end (scripts/save_state_test.py --later)."""
    import sys
    from pathlib import Path
    from conftest import ENGINE, _plan
    early, late = _plan("nutrient-early"), _plan("nutrient-late")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from save_state_test import main
    assert main([str(early), "--windows", "2", "--save-after", str(save_after), "--later", str(late), "--later-windows", "4",
                 "--work", str(tmp_path / "work"), "--engine", str(ENGINE)]) == 0


def test_a_later_end_is_the_only_difference_load_state_allows(make_bmi, tmp_path):
    """Saved under the later end, the earlier one is refused; a series that differs inside the saved plan's span, a
    changed line in the .b## and a changed dataset in the plan HDF are refused, each named."""
    import shutil
    import h5py
    from conftest import MODELS, _plan
    late, early = _plan("nutrient-late"), _plan("nutrient-early")
    m = make_bmi("nutrient-late")
    m.update()
    with pytest.raises(ValueError, match="the plan ends at 172800 s, before the saved plan's end, 345600 s"):
        make_bmi("nutrient-early").load_state(m.save_state(tmp_path / "saved_late"))

    e = make_bmi("nutrient-early")
    e.update()
    saved = e.save_state(tmp_path / "saved")
    make_bmi("nutrient-late").load_state(saved)                   # the later end: taken

    def variant(name: str, edit) -> str:
        d = tmp_path / name
        shutil.copytree(MODELS / "nutrient-late", d)
        edit(d)
        return name

    def b_value(d):     # the upstream flow on day 1, inside the shared span
        f = d / "WaterQualityExamp.b02"
        f.write_text(f.read_text().replace("      24  26.486", "      24  26.487", 1))

    def b_line(d):
        f = d / "WaterQualityExamp.b02"
        f.write_text(f.read_text().replace("Theta Simulation      =        1", "Theta Simulation      =      0.9", 1))

    def hdf(d):
        with h5py.File(d / late.name, "r+") as h:
            x = h["Geometry/GeomPreprocess/XSEC Properties/ZSTRT"]
            x[0] = x[0] + 1

    for name, edit, msg in (("b_value", b_value, r"the boundary series b:Upstream Flow Hydrograph.* differs over the saved "
                                                 r"plan's span, at 86400 s: 26.486 at 86400 s saved, 26.487"),
                            ("b_line", b_line, r"the .b02 differs from the one saved with in more than its end"),
                            ("hdf", hdf, r"the plan HDF differs from the one saved with in more than its end")):
        d = variant(name, edit)
        cfg = tmp_path / f"{name}.toml"
        from conftest import ENGINE
        cfg.write_text(f'plan = "{tmp_path / d / late.name}"\nengine = "{ENGINE}"\nrun_dir = "{tmp_path / ("run_" + name)}"\n')
        from hecras_bmi import HecRasBmi
        n = HecRasBmi()
        n.initialize(str(cfg))
        with pytest.raises(ValueError, match=msg):
            n.load_state(saved)
        n.finalize()
    assert early.parent.name == "nutrient-early"


def test_a_state_saved_by_0_9_still_loads(make_bmi, tmp_path):
    """A format-1 state (hecras-bmi 0.9.x: every file by its SHA-256, the end included) loads under the same files,
    and not under a later end."""
    import json
    e = make_bmi("nutrient-early")
    e.update()
    saved = e.save_state(tmp_path / "saved")
    man = json.loads((saved / "manifest.json").read_text())
    (saved / "manifest.json").write_text(json.dumps({**man, "format": 1, "model": e._identity_v1()}))
    n = make_bmi("nutrient-early")
    n.load_state(saved)
    assert n.get_current_time() == 86400.0
    with pytest.raises(ValueError, match="the plan file differs.*the b file differs.*end 172800.0 saved, 345600.0"):
        make_bmi("nutrient-late").load_state(saved)
