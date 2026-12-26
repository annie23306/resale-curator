#!/usr/bin/env python3
"""One-command zero-credential demo runner for Resale Listing Curator."""

from __future__ import annotations

from pathlib import Path
from main import main

if __name__ == "__main__":
    base = Path(__file__).resolve().parent
    raise SystemExit(
        main(
            [
                "--config",
                str(base / "config.yaml"),
                "--demo",
                "--db",
                str(base / "data" / "demo_curator.db"),
                "--output",
                str(base / "output" / "digest.html"),
                "--reset-db",
            ]
        )
    )
