"""Standalone Windows executable entrypoint for Fawri (`Fawri.exe`)."""

from __future__ import annotations

import multiprocessing
import sys
from pathlib import Path

ENV_TEMPLATE = (
    "# Fawri API Keys — add at least one key and click Reload in Settings.\n"
    "GEMINI_API_KEY=\n"
    "GROQ_API_KEY=\n"
    "OPENROUTER_API_KEY=\n"
)


def _setup_runtime() -> None:
    data_dir = Path.home() / ".local-agent"
    data_dir.mkdir(parents=True, exist_ok=True)

    # Guard windowed (--noconsole) builds where stdout/stderr are None.
    if sys.stdout is None or sys.stderr is None:
        log_file = data_dir / "tray.log"
        fh = log_file.open("a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = fh
        if sys.stderr is None:
            sys.stderr = fh

    # Seed an empty .env template on first launch so Settings -> Reload works immediately.
    env_file = data_dir / ".env"
    if not env_file.exists():
        try:
            env_file.write_text(ENV_TEMPLATE, encoding="utf-8")
        except OSError:
            pass


def main() -> None:
    multiprocessing.freeze_support()
    _setup_runtime()

    if len(sys.argv) <= 1:
        from local_agent.tray import run_tray_companion

        run_tray_companion(port=8765, silent=False)
        return

    from local_agent.cli import app

    app()


if __name__ == "__main__":
    main()
