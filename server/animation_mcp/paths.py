"""Source checkouts and installed wheels use the same bundled resources."""

import os
from pathlib import Path


def resource_dir(name):
    package = Path(__file__).resolve().parent
    source = package.parents[1] / name
    return source if source.is_dir() else package / "bundled" / name


def workspace():
    if os.environ.get("ANIMMCP_WORKSPACE"):
        return Path(os.environ["ANIMMCP_WORKSPACE"])
    repo = Path(__file__).resolve().parents[2]
    return repo if (repo / "pyproject.toml").is_file() else Path.cwd() / "animmcp-work"
