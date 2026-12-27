"""Where the lab keeps its generated secrets and state.

MAR_HOME (default: $XDG_STATE_HOME/mcp-access-review, else
~/.local/state/mcp-access-review) holds the env file with generated passwords,
lab.json with API keys and tokens, invoice files and guard's config. Nothing
there is committed; `lab down` deletes it.
"""

from __future__ import annotations

import os
from pathlib import Path

DEPLOY_DIR = Path(__file__).resolve().parent / "deploy"
PACKAGE_DIR = Path(__file__).resolve().parents[1]


def mar_home() -> Path:
    env = os.environ.get("MAR_HOME")
    if env:
        path = Path(env)
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
        path = base / "mcp-access-review"
    return path.resolve()


def state_dir() -> Path:
    path = mar_home()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.stat()
    if st.st_uid != os.getuid():
        raise SystemExit(f"{path} belongs to another user; set MAR_HOME to a folder of your own")
    path.chmod(0o700)
    return path


def env_file() -> Path:
    return mar_home() / "lab.env"


def env_value(name: str) -> str:
    """Read one value from the generated lab env file."""
    for line in env_file().read_text().splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1]
    raise KeyError(f"{name} is not set in {env_file()}")
