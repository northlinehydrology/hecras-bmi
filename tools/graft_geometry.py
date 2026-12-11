"""Stage a plan with its 2D geometry tables taken from the model's own geometry HDF, for a model whose terrain
is not at hand.

    uv run python tools/graft_geometry.py <preprocessed folder> <project> <plan ##> <original g##.hdf> <out folder>

HEC-RAS 7 rewrites a geometry saved by an older version, and to do that it recomputes the 2D property tables
from the terrain, land cover and infiltration layers. FEMA's Base Level Engineering deliveries often leave the RAS
terrain out (the zip has the DEM tiles, not the Terrain.hdf the model used), so the rewrite fails: "Cannot
recompute 2D property tables because: Terrain file(s) are missing". It still writes the plan's event conditions
and .b/.x files, and those are all RasUnsteady needs beside the geometry.

This takes that plan and puts back the model's own geometry, with its mesh and property tables exactly as the
model's authors built them:

- the Geometry group from the original g##.hdf, without GeomPreprocess (HEC's Linux RasGeomPreprocess rebuilds it;
  run it with HECRAS_ENGINE set);
- compound attribute tables in HEC-RAS 7's layout wherever HEC-RAS 7 wrote one with the same rows (2D Flow Areas,
  Reference Lines), so the newer fields it reads (Locked, Mode, ...) are present;
- fields HEC-RAS 7 reads that the older tables lack: a boundary line's Length (from its polyline) and land cover's
  Main Channel flag (0, as in a model with no main-channel regions);
- each 2D boundary condition's face and face point indexes from the original's External Faces, since HEC-RAS 7's
  rewrite can number the mesh's face points differently;
- no reference lines: they are output lines only, and the older internal-cell tables for them don't read in
  HEC-RAS 7.

The staged plan runs on HEC's own geometry, so the restart test compares HEC-RAS to itself as usual; what it does
not show is how closely HEC-RAS 7's own rebuild from the terrain would match the older tables.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import h5py
import numpy as np

from hecras_bmi.engine import Engine
from hecras_bmi.stage import stage

BC = "Event Conditions/Unsteady/Boundary Conditions"


def _widen(h: h5py.File, path: str, name: str, values) -> None:
    old = h[path][()]
    new = np.zeros(old.shape, np.dtype([(f, old.dtype[f]) for f in old.dtype.names] + [(name, "<f4")]))
    for f in old.dtype.names:
        new[f] = old[f]
    new[name] = values
    attrs = dict(h[path].attrs)
    del h[path]
    ds = h.create_dataset(path, data=new)
    for k, v in attrs.items():
        ds.attrs[k] = v


def graft(src: Path, project: str, plan: str, geometry: Path, out: Path) -> list[str]:
    """Stage the plan into out with geometry's tables. Returns what was changed, for the log."""
    hdf = src / f"{project}.p{plan}.tmp.hdf"
    with h5py.File(hdf, "r") as h:
        geom = h["Plan Data/Plan Information"].attrs["Geometry Filename"].decode().strip()[-2:]
    # the plan's files, as hecras_bmi.stage stages any plan; geometry tables come after the graft
    staged = stage(src, project, plan, out, overwrite=True)
    notes: list[str] = []
    with h5py.File(staged.plan, "r+") as t, h5py.File(geometry, "r") as g, h5py.File(hdf, "r") as new:
        del t["Geometry"]
        g.copy("Geometry", t)
        geo = t["Geometry"]
        if "GeomPreprocess" in geo:
            del geo["GeomPreprocess"]
        if "Reference Lines" in geo:
            del geo["Reference Lines"]
            notes.append("reference lines dropped")

        def newer(name, o):
            path = f"Geometry/{name}"
            if not (isinstance(o, h5py.Dataset) and o.dtype.names) or path not in t or t[path].dtype == o.dtype:
                return
            if t[path].shape != o.shape:
                raise ValueError(f"{path}: {t[path].shape} rows in {geometry.name}, {o.shape} in HEC-RAS 7's")
            del t[path]
            new.copy(o, t, name=path)
            notes.append(f"{path} in HEC-RAS 7's layout")

        new["Geometry"].visititems(newer)

        lines = "Geometry/Boundary Condition Lines/"
        if lines + "Attributes" in t:
            att = t[lines + "Attributes"]
            if "Length" not in att.dtype.names:
                info, pts = t[lines + "Polyline Info"][()], t[lines + "Polyline Points"][()]
                length = [np.hypot(*np.diff(pts[s:s + n], axis=0).T).sum() for s, n, *_ in info]
                _widen(t, lines + "Attributes", "Length", np.asarray(length, np.float32))
                notes.append("boundary line lengths from their polylines")
            names = [n.decode().strip() for n in t[lines + "Attributes"]["Name"]]
            faces = t[lines + "External Faces"][()]
            fixed = []

            def faces_of(name, o):
                if not (isinstance(o, h5py.Dataset) and "BC Line" in o.attrs and "Face Indexes" in o.attrs):
                    return
                line = o.attrs["BC Line"]
                line = (line.decode() if isinstance(line, bytes) else str(line)).strip()
                e = faces[faces["BC Line ID"] == names.index(line)]
                if not np.array_equal(o.attrs["Face Indexes"], e["Face Index"]):
                    raise ValueError(f"{name}: boundary faces differ between the two meshes")
                o.attrs["Face Point Indexes"] = np.r_[e["FP Start Index"], e["FP End Index"][-1]].astype(np.int32)
                fixed.append(name)

            t[BC].visititems(faces_of)
            if fixed:
                notes.append(f"face points of {len(fixed)} boundary line(s) from the original mesh")
        lc = "Geometry/Land Cover (Manning's n)/Calibration Table"
        if lc in t and "Main Channel" not in t[lc].dtype.names:
            _widen(t, lc, "Main Channel", 0.0)
            notes.append("land cover Main Channel = 0")
    if os.environ.get("HECRAS_ENGINE"):
        Engine(os.environ["HECRAS_ENGINE"]).run(out, project, plan, geom, program="RasGeomPreprocess")
        (out / f"geompre_{plan}.log").unlink(missing_ok=True)
    return notes


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) != 5:
        sys.exit(__doc__)
    for note in graft(Path(a[0]), a[1], a[2], Path(a[3]), Path(a[4])):
        print(note)
