# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Joolim Lee
"""Build dist/comparable_zones-<version>.zip, ready for "Install from ZIP" in QGIS."""
import pathlib
import re
import zipfile

root = pathlib.Path(__file__).resolve().parent.parent
src = root / "comparable_zones"
version = re.search(r"^version=(.+)$", (src / "metadata.txt").read_text(encoding="utf-8"), re.M).group(1).strip()
out = root / "dist" / f"comparable_zones-{version}.zip"
out.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for f in sorted(src.iterdir()):
        if f.is_file() and f.suffix in {".py", ".txt", ".svg", ".html", ""}:
            z.write(f, f"comparable_zones/{f.name}")
print(out, out.stat().st_size, "bytes")
