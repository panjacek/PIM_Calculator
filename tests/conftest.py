"""Shared pytest fixtures for the root test suite."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for extra_path in (ROOT / "web", ROOT / "tools"):
    if str(extra_path) not in sys.path:
        sys.path.insert(0, str(extra_path))
