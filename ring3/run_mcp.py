#!/usr/bin/env python3
"""Standalone entrypoint for Forever Brain Ring 3 & House Map stdio MCP Server."""
from pathlib import Path
import sys

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from forever_brain_ring3.mcp_server import main

if __name__ == "__main__":
    main()
