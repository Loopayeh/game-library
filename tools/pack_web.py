#!/usr/bin/env python3
"""Build the encrypted Game Library web UI bundle (webbundle.bin).

Wraps ``webbundle.ensure_bundles``: inlines web/index.html + app.css + app.js
and the logo/format icons into one HTML document, compresses it with zlib and
encrypts it. Called by the PyInstaller specs before Analysis and usable on its
own:

    python tools/pack_web.py [--root .] [--out build/web_bundles]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import webbundle  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build the encrypted Game Library UI bundle.")
    parser.add_argument("--root", default=str(ROOT), help="project root (default: repo root)")
    parser.add_argument("--out", default=None,
                        help="output folder (default: <root>/build/web_bundles)")
    args = parser.parse_args(argv)
    bundles = webbundle.ensure_bundles(args.root, out_dir=args.out)
    for key, path in bundles.items():
        p = Path(path)
        print("%s: %s (%d bytes)" % (key, p, p.stat().st_size))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
