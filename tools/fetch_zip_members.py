"""Take chosen files out of a large remote zip by HTTP range requests, without downloading the whole zip.

    uv run python tools/fetch_zip_members.py <zip url> --list [prefix]
    uv run python tools/fetch_zip_members.py <zip url> <prefix> <out folder> <regex> [<regex> ...]

Members under <prefix> whose path after the prefix matches a regex are written to <out folder>, keeping that path.
FEMA's Base Level Engineering models come as one zip per HUC8 (25.6 GB for the San Gabriel), most of it results
and terrain; the inputs of one model are a few hundred MB. The server has to honour Range requests (S3 does).

The Brushy Creek model the tests use (docs/real-models.md):

    uv run python tools/fetch_zip_members.py \\
        https://ebfedata-new.s3.us-west-2.amazonaws.com/12070205_SanGabriel/12070205_Models.zip \\
        "12070205_Models/Engineering Models/Hydraulic Models/RAS_Submittal/LBSG_504/" work/brushy_ble \\
        'Input/BLE_LBSG_504\\.(prj|rasmap|g05|g05\\.hdf|p05|u01|u01\\.hdf|b05|x05|c05)$' \\
        'Input/(HMS DSS|Simulation)/100\\.(dss|dsc\\.h5)$' 'LandCover/(Infiltration|Soils|NLCD19|STRM_BUFFER)\\.hdf$'
"""

from __future__ import annotations

import io
import re
import sys
import urllib.request
import zipfile
from pathlib import Path


class HttpFile(io.RawIOBase):
    """A remote file read by Range requests, seekable, so zipfile can read its central directory and members."""

    def __init__(self, url: str):
        self.url, self.pos, self.fetched = url, 0, 0
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=60) as r:
            self.size = int(r.headers["Content-Length"])

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = offset if whence == 0 else self.pos + offset if whence == 1 else self.size + offset
        return self.pos

    def readinto(self, b) -> int:
        if self.pos >= self.size or len(b) == 0:
            return 0
        end = min(self.pos + len(b), self.size) - 1
        req = urllib.request.Request(self.url, headers={"Range": f"bytes={self.pos}-{end}"})
        with urllib.request.urlopen(req, timeout=300) as r:
            if r.status != 206:
                raise OSError(f"{self.url} ignored the Range request (HTTP {r.status})")
            data = r.read()
        b[:len(data)] = data
        self.pos += len(data)
        self.fetched += len(data)
        return len(data)


def open_zip(url: str) -> tuple[zipfile.ZipFile, HttpFile]:
    f = HttpFile(url)
    return zipfile.ZipFile(io.BufferedReader(f, buffer_size=4 << 20)), f


def fetch(url: str, prefix: str, out: Path, patterns: list[str]) -> list[Path]:
    z, f = open_zip(url)
    want = [re.compile(p) for p in patterns]
    got = []
    for m in z.infolist():
        rel = m.filename[len(prefix):]
        if m.is_dir() or not m.filename.startswith(prefix) or not any(w.search(rel) for w in want):
            continue
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        with z.open(m) as src, open(dest, "wb") as dst:
            while chunk := src.read(8 << 20):
                dst.write(chunk)
        print(f"{m.file_size:>12,}  {rel}", flush=True)
        got.append(dest)
    print(f"{f.fetched:,} bytes fetched of a {f.size:,}-byte zip", file=sys.stderr)
    return got


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) >= 2 and a[1] == "--list":
        z, _ = open_zip(a[0])
        for m in z.infolist():
            if m.filename.startswith(a[2] if len(a) > 2 else ""):
                print(f"{m.file_size:>14,}  {m.filename}")
    elif len(a) >= 4:
        fetch(a[0], a[1], Path(a[2]), a[3:])
    else:
        sys.exit(__doc__)
