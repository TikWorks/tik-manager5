"""Run the gateway from this folder: ``python gateway/run_gateway.py serve --db gw.sqlite3``."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tik_gateway.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
