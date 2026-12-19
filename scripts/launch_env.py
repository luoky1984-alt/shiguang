# -*- coding: utf-8 -*-
"""Prepare environment for 时光对望光影墙 portable app."""
from __future__ import annotations

import os
import sys


def app_root() -> str:
    # scripts/ -> app/
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def prepare_env(root: str | None = None) -> str:
    root = root or app_root()
    resources = os.path.join(root, "resources")
    models = os.path.join(resources, "models")
    # rembg resolves models under {U2NET_HOME}/models/<name>/
    os.environ.setdefault("U2NET_HOME", resources)
    os.environ.setdefault("LIGHTWALL_SOURCE_PKG_DIR", os.path.join(resources, "source-pkg"))
    # Prefer the same interpreter that is running the server for rembg subprocess.
    os.environ.setdefault("LIGHTWALL_REMBG_PYTHON", sys.executable)
    os.environ.setdefault("LIGHTWALL_HOST", "127.0.0.1")
    os.environ.setdefault("LIGHTWALL_PORT", os.environ.get("LIGHTWALL_PORT", "8890"))
    # Ensure project root on path
    if root not in sys.path:
        sys.path.insert(0, root)
    # Create writable dirs
    for rel in (
        "data",
        "storage/uploads",
        "storage/generated",
        "storage/thumbs/styles",
        "storage/thumbs/copies",
        "storage/thumbs/uploads",
        "storage/thumbs/generated",
        "storage/signatures",
        "storage/frames/presets",
        "storage/frames/custom",
    ):
        os.makedirs(os.path.join(root, rel), exist_ok=True)
    if not os.path.isdir(models):
        raise SystemExit(f"缺少本机抠图模型目录: {models}")
    return root


def main() -> None:
    root = prepare_env()
    from backend.server import run_server

    print(f"[时光对望光影墙] 应用目录: {root}", flush=True)
    print(f"[时光对望光影墙] 模型目录: {os.environ.get('U2NET_HOME')}/models", flush=True)
    print(f"[时光对望光影墙] Python: {sys.executable}", flush=True)
    run_server()


if __name__ == "__main__":
    main()
