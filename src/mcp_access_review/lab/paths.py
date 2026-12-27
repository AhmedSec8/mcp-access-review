"""Where the lab keeps its generated secrets and state."""

from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    env = os.environ.get("MAR_ROOT")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3]


def state_dir() -> Path:
    path = repo_root() / ".state"
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def env_value(name: str) -> str:
    """Read one value from deploy/.env, which scripts/up.sh generates."""
    env_file = repo_root() / "deploy" / ".env"
    for line in env_file.read_text().splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1]
    raise KeyError(f"{name} is not set in {env_file}")
