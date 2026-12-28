#!/usr/bin/env python3
"""research — runs RS's control code, cli/main.py."""

import os
import sys
from pathlib import Path

os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve().parent / "cli" / "main.py"),
                          *sys.argv[1:]])
