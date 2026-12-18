"""GEO Lab: measure how visible an offer is in AI engine answers.

Package layout and module contract: see ../DESIGN.md (section 8).
"""
import os
from pathlib import Path

__version__ = "0.1.0"

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PACKAGE_DIR.parent  # geo-lab/


def data_root() -> Path:
    """Data root: $GEOLAB_DATA or geo-lab/data."""
    env = os.environ.get("GEOLAB_DATA")
    return Path(env) if env else PROJECT_DIR / "data"


def runs_path() -> Path:
    """Call log: $GEOLAB_RUNS or geo-lab/runs.jsonl."""
    env = os.environ.get("GEOLAB_RUNS")
    return Path(env) if env else PROJECT_DIR / "runs.jsonl"


def no_live() -> bool:
    return os.environ.get("GEOLAB_NO_LIVE", "") not in ("", "0", "false", "False")
