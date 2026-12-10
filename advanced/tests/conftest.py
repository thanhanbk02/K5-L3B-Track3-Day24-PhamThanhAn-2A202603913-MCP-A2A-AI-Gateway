import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for _path in (_ROOT, _ROOT / "src"):
    text = str(_path)
    if text not in sys.path:
        sys.path.insert(0, text)
