"""Run the relay from this folder: ``python relay/run_relay.py serve --db relay.sqlite3``."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tik_relay.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
