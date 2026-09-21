"""Test isolation setup. Must run before agent/store are imported by any test module, so it lives
in conftest.py (pytest always imports conftest.py in a directory before collecting sibling test
files) rather than in a fixture.

- Puts agent/ on sys.path, since agent.py/store.py/dental_agent.py use bare top-level imports
  (`import store`, not `from agent import store`) and aren't a package (no agent/__init__.py).
- Points store.DB_PATH at a throwaway temp directory via the DATA_DIR env var it already reads,
  so tests never touch a real/dev squawkvoice.db and never need real credentials to run.
"""

import os
import sys
import tempfile
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="squawkvoice-test-"))
