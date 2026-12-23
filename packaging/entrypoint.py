"""Frozen-app entry point: double-click starts the workbench; arguments keep the CLI."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from weanalyse.cli import main

if __name__ == "__main__":
    arguments = sys.argv[1:]
    if not arguments:
        # Double-clicking an installed EXE must not try to write reports into
        # its potentially read-only installation directory.
        workdir = Path.home() / "WeAnalyse"
        workdir.mkdir(parents=True, exist_ok=True)
        os.chdir(workdir)
        arguments = ["ui", "--port", "0"]
    raise SystemExit(main(arguments))
