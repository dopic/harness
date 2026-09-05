import sys
from pathlib import Path

# harness_cli is a top-level module in the package root, not an installed package here.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
