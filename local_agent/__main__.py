"""Allow running via `python -m local_agent` or silent `pythonw -m local_agent tray`."""

import sys
from pathlib import Path

if sys.stdout is None or sys.stderr is None:
    log_file = Path.home() / ".local-agent" / "tray.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    fh = log_file.open("a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = fh
    if sys.stderr is None:
        sys.stderr = fh

from local_agent.cli import app

if __name__ == "__main__":
    app()
