"""Fixed FT-D01 entry point."""
from pathlib import Path
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.p5_ft_d01 import run_cycle
from control_queue.schema import strict_json


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("FT-D01 accepts no command-line arguments")
    try:
        request = os.environ.get("BATLAB_P5_FTD01_RESUME", "")
        test_request = os.environ.get("BATLAB_P5_FTD01_TEST", "")
        if len(request) > 256 or len(test_request) > 64 or (request and test_request):
            raise ValueError("resume request exceeds bound")
        result = run_cycle(resume_request=strict_json(request) if request else None,
                           test_request=test_request or None)
    except Exception:
        raise SystemExit("FT-D01 could not open its shared controller state") from None
    print("FT-D01:", result, flush=True)
