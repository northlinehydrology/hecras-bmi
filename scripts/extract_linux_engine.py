"""Pull HEC's Linux compute engines out of a "HEC-RAS <version> with Linux" Windows installer,
without Windows: decode the InstallShield ISSetupStream, inflate the MSI, unpack it with msitools
in a Debian container, and copy Program Files/HEC/HEC-RAS/<v>/Linux/Linux to <out>.

usage: uv run python scripts/extract_linux_engine.py <setup.exe> <out dir>

The ISSetupStream layout (46-byte stream header; 48-byte entry header, UTF-16 name, data XOR-encoded
in 1024-byte chunks with a key from the name and 13 35 86 07) follows the ISx project's notes.
"""
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

MAGIC = bytes([0x13, 0x35, 0x86, 0x07])
TABLE = None


def _decode(buf: bytes, key: bytes) -> bytes:
    global TABLE
    import numpy as np
    b = np.frombuffer(buf, dtype=np.uint8)
    idx = np.arange(len(b)) % 1024 % len(key)
    k = np.frombuffer(key, dtype=np.uint8)[idx]
    swapped = ((b.astype(np.uint16) << 4) | (b >> 4)).astype(np.uint8)
    return (~(k ^ swapped)).astype(np.uint8).tobytes()


def overlay_entries(exe: Path):
    data = exe.read_bytes()
    start = data.rfind(b"ISSetupStream\x00")  # the overlay sits at the end; the first hit is a string in the stub
    if start < 0:
        raise SystemExit("no ISSetupStream in installer")
    f = memoryview(data)[start:]
    _sig, nfiles, _type = struct.unpack_from("<14sHI", f, 0)
    pos = 46
    for _ in range(nfiles):
        name_len, flags, _x, flen = struct.unpack_from("<II2sI", f, pos)
        pos += 48
        name = bytes(f[pos:pos + name_len]).decode("utf-16-le"); pos += name_len
        raw = bytes(f[pos:pos + flen]); pos += flen
        if flags & 6:
            key = bytes((ord(c) & 0xFF) ^ MAGIC[i % 4] for i, c in enumerate(name))
            raw = _decode(raw, key)
        yield name, raw


def main(exe: Path, out: Path):
    msi = None
    for name, raw in overlay_entries(exe):
        if name.lower().endswith(".msi"):
            msi = zlib.decompress(raw)
            break
    if msi is None:
        raise SystemExit("no MSI in installer")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        (Path(tmp) / "ras.msi").write_bytes(msi)
        subprocess.run(["docker", "run", "--rm", "-v", f"{tmp}:/w", "debian:bookworm-slim", "bash", "-c",
                        "apt-get -qq update >/dev/null && apt-get -qq install -y msitools >/dev/null 2>&1 "
                        "&& mkdir -p /w/x && cd /w/x && msiextract ../ras.msi >/dev/null "
                        # on Linux the container's files are root's: give them back, so the folder can be removed
                        f"&& chown -R {os.getuid()}:{os.getgid()} /w"], check=True)
        linux = next(Path(tmp, "x").glob("Program Files/HEC/HEC-RAS/*/Linux/Linux"))
        shutil.rmtree(out, ignore_errors=True)
        shutil.copytree(linux, out)
    for exe_name in ("RasUnsteady", "RasGeomPreprocess", "RasSteady", "run_helper.sh"):
        p = out / exe_name
        if p.exists():
            p.chmod(0o755)
    print(f"{linux.parts[-3]} Linux engines -> {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
