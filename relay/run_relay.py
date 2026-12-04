"""Run the relay from this folder: ``python relay/run_relay.py serve --db relay.sqlite3``.

The relay uses the engine (``tik_manager5``): from a checkout without ``make dev`` (nothing
installed), the repository's ``src`` folder is put on the path too.
"""

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
if importlib.util.find_spec("tik_manager5") is None:
    sys.path.insert(1, str(HERE.parent / "src"))

from tik_relay.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
