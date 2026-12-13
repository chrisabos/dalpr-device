import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_parts_tables_match_csv():
    # docs/PARTS.md and the README table are generated from docs/parts.csv.
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "make_parts.py"), "--check"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
