#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Thin wrapper: run V4.2 rebuild acceptance suite."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = "/workspace/v42-rebuild/scripts/e2e_accept.py"
PY = "/workspace/v42-rebuild/.venv-pw/bin/python"
if not os.path.isfile(PY):
    PY = sys.executable
if not os.path.isfile(SCRIPT):
    print("缺少验收脚本:", SCRIPT)
    sys.exit(2)
subprocess.run([os.path.join(ROOT, "start.sh"), "start"], check=False)
raise SystemExit(subprocess.call([PY, SCRIPT]))
