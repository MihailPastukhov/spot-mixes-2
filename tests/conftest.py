import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ci"))
# automation.py reads spotify_dna.py relative to the working directory.
os.chdir(ROOT)
