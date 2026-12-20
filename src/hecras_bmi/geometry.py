"""The plan's geometry as BMI grids: 1D cross sections as points, 2D flow areas as one unstructured mesh.

Read from the preprocessed plan HDF (``Geometry/``). Coordinates are in the model's projection and length unit,
converted to metres; no reprojection.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import h5py
import numpy as np


def _s(b) -> str:
    return (b.decode(errors="replace") if isinstance(b, bytes) else str(b)).strip()


def _along(pts: np.ndarray, frac: float) -> tuple[float, float]:
    """The point a fraction of the way along a polyline, by length."""
    seg = np.hypot(*np.diff(pts, axis=0).T)
    total = seg.sum()
    if total == 0:
        return float(pts[0, 0]), float(pts[0, 1])
    target = np.clip(frac, 0, 1) * total
    k = int(np.searchsorted(np.cumsum(seg), target))
    k = min(k, len(seg) - 1)
    before = np.cumsum(seg)[k] - seg[k]
    r = (target - before) / seg[k] if seg[k] else 0.0
    p = pts[k] + r * (pts[k + 1] - pts[k])
    return float(p[0]), float(p[1])


@dataclass
class CrossSections:
    river: list[str]
    reach: list[str]
    station: list[str]
    x: np.ndarray     # channel centre: halfway between the bank stations along the cut line
    y: np.ndarray

    @property
    def ids(self) -> list[str]:
        return [f"{r}/{c}/{s}" for r, c, s in zip(self.river, self.reach, self.station)]


@dataclass
class Mesh:
    """Every 2D flow area's computational cells, one unstructured grid; ghost (boundary) cells left out."""
    areas: list[str]
    cell_count: list[int]                 # real cells per area
    face_count: list[int]                 # faces per area
    node_x: np.ndarray                    # face points
    node_y: np.ndarray
    edge_nodes: np.ndarray                # (n_faces, 2) face point indexes of each face
    face_nodes: list[np.ndarray]          # per cell, its face point indexes
    face_edges: list[np.ndarray]          # per cell, its face indexes
    cell_x: np.ndarray
    cell_y: np.ndarray
    cell_min_elevation: np.ndarray
    area_x: np.ndarray = field(default_factory=lambda: np.zeros(0))
    area_y: np.ndarray = field(default_factory=lambda: np.zeros(0))
    cell_area: np.ndarray = field(default_factory=lambda: np.zeros(0))   # each cell's plan area (Cells Surface Area)

    @property
    def n_cells(self) -> int:
        return int(sum(self.cell_count))

    @property
    def n_faces(self) -> int:
        return int(sum(self.face_count))


def cross_sections(h: h5py.File, length: float) -> CrossSections | None:
    g = h.get("Geometry/Cross Sections")
    if g is None or "Attributes" not in g or len(g["Attributes"]) == 0:
        return None
    a = g["Attributes"][()]
    info = g["Polyline Info"][()]
    pts = g["Polyline Points"][()]
    se_info = g["Station Elevation Info"][()]
    se = g["Station Elevation Values"][()]
    xs, ys = [], []
    for k in range(len(a)):
        p = pts[info[k][0]: info[k][0] + info[k][1]].astype(np.float64)
        sta = se[se_info[k][0]: se_info[k][0] + se_info[k][1], 0]
        lo, hi = float(sta.min()), float(sta.max())
        mid = (float(a[k]["Left Bank"]) + float(a[k]["Right Bank"])) / 2
        x, y = _along(p, (mid - lo) / (hi - lo) if hi > lo else 0.5)
        xs.append(x)
        ys.append(y)
    return CrossSections([_s(r["River"]) for r in a], [_s(r["Reach"]) for r in a], [_s(r["RS"]) for r in a],
                         np.array(xs) * length, np.array(ys) * length)


def mesh(h: h5py.File, length: float) -> Mesh | None:
    g = h.get("Geometry/2D Flow Areas")
    if g is None or "Attributes" not in g or len(g["Attributes"]) == 0:
        return None
    attrs = g["Attributes"][()]
    areas, ncell, nface = [], [], []
    nx, ny, en, fn, fe, cx, cy, cz, ax, ay, ca = [], [], [], [], [], [], [], [], [], [], []
    node_off = face_off = 0
    for row in attrs:
        name = _s(row["Name"])
        a = g[name]
        n = int(row["Cell Count"])
        fp = a["FacePoints Coordinate"][()].astype(np.float64)
        cells_fp = a["Cells FacePoint Indexes"][:n]
        faces_fp = a["Faces FacePoint Indexes"][()]
        info = a["Cells Face and Orientation Info"][:n]
        vals = a["Cells Face and Orientation Values"][()]
        nx.append(fp[:, 0])
        ny.append(fp[:, 1])
        en.append(faces_fp.astype(np.int64) + node_off)
        for k in range(n):
            row_fp = cells_fp[k]
            fn.append(row_fp[row_fp >= 0].astype(np.int64) + node_off)
            fe.append(vals[info[k][0]: info[k][0] + info[k][1], 0].astype(np.int64) + face_off)
        c = a["Cells Center Coordinate"][:n].astype(np.float64)
        cx.append(c[:, 0])
        cy.append(c[:, 1])
        cz.append(a["Cells Minimum Elevation"][:n].astype(np.float64))
        ca.append(a["Cells Surface Area"][:n].astype(np.float64) if "Cells Surface Area" in a else np.full(n, np.nan))
        ax.append(c[:, 0].mean())
        ay.append(c[:, 1].mean())
        areas.append(name)
        ncell.append(n)
        nface.append(len(faces_fp))
        node_off += len(fp)
        face_off += len(faces_fp)
    cat = np.concatenate
    return Mesh(areas, ncell, nface, cat(nx) * length, cat(ny) * length, cat(en), fn, fe,
                cat(cx) * length, cat(cy) * length, cat(cz) * length, np.array(ax) * length, np.array(ay) * length,
                cat(ca) * length * length)


def boundary_points(h: h5py.File, ids: list[str], xs: CrossSections | None, length: float,
                    sa: "Points | None" = None):
    """A point for each boundary: a 2D boundary line's midpoint, a 1D boundary's cross section (midway between
    the two for a reach, 'RS: 10.3 to 9.9'), or a storage area's centroid ('SA: Upper Pond')."""
    lines = {}
    g = h.get("Geometry/Boundary Condition Lines")
    if g is not None and "Attributes" in g:
        info = g["Polyline Info"][()]
        pts = g["Polyline Points"][()]
        for k, row in enumerate(g["Attributes"][()]):
            p = pts[info[k][0]: info[k][0] + info[k][1]].astype(np.float64)
            lines[(_s(row["SA-2D"]), _s(row["Name"]))] = _along(p, 0.5)
    x, y = [], []
    for bid in ids:
        pt = (np.nan / length, np.nan / length)
        if bid.startswith("2D:") and "BCLine:" in bid:
            area, line = bid[3:].split("BCLine:")
            pt = lines.get((area.strip(), line.strip()), pt)
        elif bid.startswith("SA:") and sa is not None and bid[3:].strip() in sa.ids:
            k = sa.ids.index(bid[3:].strip())
            pt = (sa.x[k] / length, sa.y[k] / length)
        elif bid.startswith("River:") and xs is not None:
            river = bid.split("River:")[1].split("Reach:")[0].strip()
            reach = bid.split("Reach:")[1].split("RS:")[0].strip()
            found = []
            for rs in bid.split("RS:")[1].split(" to "):
                for k, (r, c, s) in enumerate(zip(xs.river, xs.reach, xs.station)):
                    if (r, c, s) == (river, reach, rs.strip()):
                        found.append((xs.x[k] / length, xs.y[k] / length))
                        break
            if found:
                pt = (float(np.mean([f[0] for f in found])), float(np.mean([f[1] for f in found])))
        x.append(pt[0])
        y.append(pt[1])
    return np.array(x) * length, np.array(y) * length


@dataclass
class Points:
    """Named points: storage areas (at their polygon's centroid) or structures (at their centreline's middle)."""
    ids: list[str]
    x: np.ndarray
    y: np.ndarray
    groups: list[str] = field(default_factory=list)   # structures: candidate result groups, "|"-separated


def storage_areas(h: h5py.File, length: float) -> Points | None:
    g = h.get("Geometry/Storage Areas")
    if g is None or "Attributes" not in g or len(g["Attributes"]) == 0:
        return None
    info = g["Polygon Info"][()]
    pts = g["Polygon Points"][()]
    names, xs, ys = [], [], []
    for k, row in enumerate(g["Attributes"][()]):
        p = pts[info[k][0]: info[k][0] + info[k][1]].astype(np.float64)
        names.append(_s(row["Name"]))
        xs.append(p[:, 0].mean())
        ys.append(p[:, 1].mean())
    return Points(names, np.array(xs) * length, np.array(ys) * length)


_STRUCT_GROUP = {"Lateral": "Lateral Structures", "Inline": "Inline Structures", "Bridge": "Bridges",
                 "Culvert": "Culverts"}


def structures(h: h5py.File, xs: CrossSections | None, length: float) -> Points | None:
    """Lateral and inline structures, bridges, culverts and storage area / 2D connections."""
    g = h.get("Geometry/Structures")
    if g is None or "Attributes" not in g or len(g["Attributes"]) == 0:
        return None
    a = g["Attributes"][()]
    info = g["Centerline Info"][()] if "Centerline Info" in g else None
    pts = g["Centerline Points"][()] if "Centerline Points" in g else None
    ids, groups, x, y = [], [], [], []
    for k, row in enumerate(a):
        kind = _s(row["Type"])
        if kind == "Connection":
            name = _s(row["Connection"])
            cand = [f"SA 2D Area Conn/{name}"]
            if "US SA/2D" in a.dtype.names:
                cand += [f"2D Flow Areas/{_s(row[c])}/2D Hyd Conn/{name}" for c in ("US SA/2D", "DS SA/2D")]
        else:
            name = f"{_s(row['River'])} {_s(row['Reach'])} {_s(row['RS'])}"
            cand = [f"{_STRUCT_GROUP.get(kind, kind)}/{name}"]
        pt = (np.nan, np.nan)
        if info is not None and k < len(info) and info[k][1] > 0:
            pt = _along(pts[info[k][0]: info[k][0] + info[k][1]].astype(np.float64), 0.5)
            pt = (pt[0] * length, pt[1] * length)
        elif xs is not None and kind != "Connection":
            # no centreline: the nearest cross section on its river and reach
            try:
                rs = float(_s(row["RS"]))
                same = [i for i in range(len(xs.station)) if xs.river[i] == _s(row["River"])
                        and xs.reach[i] == _s(row["Reach"])]
                i = min(same, key=lambda i: abs(float(xs.station[i].strip("*")) - rs))
                pt = (xs.x[i], xs.y[i])
            except (ValueError, IndexError):
                pass
        ids.append(f"{cand[0].split('/')[0]}/{name}" if kind != "Connection" else f"Connection/{name}")
        groups.append("|".join(cand))
        x.append(pt[0])
        y.append(pt[1])
    return Points(ids, np.array(x, dtype=float), np.array(y, dtype=float), groups)
