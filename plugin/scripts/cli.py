"""Runs the command line from the installed plugin. Usage: cli.py DATA_DIRECTORY COMMAND ..."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rearview.cli import main
from rearview.config import PLUGIN_DATA_ENV

if __name__ == "__main__":
    # Claude Code tells hooks where the plugin data is, but not commands run by a skill.
    os.environ[PLUGIN_DATA_ENV] = sys.argv[1]
    sys.exit(main(sys.argv[2:]))
