"""Hook launcher. Whatever happens here, the user's session must not notice."""

import contextlib
import os
import sys
from pathlib import Path

with contextlib.suppress(BaseException):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from rearview.config import INTERNAL_ENV

    # Judge and replay runs set this. Checked before the real imports to exit fast.
    if os.environ.get(INTERNAL_ENV) != "1":
        from rearview.capture import run

        run(sys.stdin.buffer, os.environ)
