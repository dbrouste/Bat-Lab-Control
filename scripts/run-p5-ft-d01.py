"""Fixed FT-D01 entry point."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.p5_ft_d01 import run_cycle


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("FT-D01 accepts no command-line arguments")
    try:
        result = run_cycle()
    except Exception:
        raise SystemExit("FT-D01 could not open its shared controller state") from None
    print("FT-D01:", result, flush=True)
