"""ERP failure prediction framework (middleware + training)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS = ROOT / "artifacts"
DATA = ROOT / "data"

__version__ = "1.0.0"
