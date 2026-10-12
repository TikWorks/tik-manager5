"""Start the hub from a source checkout or an installed Tik Manager, with any Python 3.11+
that has PySide6 (an installed Tik Manager's own Python, mayapy, a venv...).

    python hub/run_hub.py [PROJECT_ROOT] [--focus ID] [--runtime-dir DIR]

Puts this folder (the hub) and ``../src`` (the engine) on ``sys.path`` first, so the hub
always runs the engine it ships with.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for path in (os.path.join(os.path.dirname(HERE), "src"), HERE):
    if os.path.isdir(path) and path not in sys.path:
        sys.path.insert(0, path)

from tik_manager5_hub.app import main  # noqa: E402

sys.exit(main())
