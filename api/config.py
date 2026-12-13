"""Loads settings from the .env file in the project folder (if there is one).

Values already set in the environment win, so Docker Compose and hosting sites
(which pass their own environment variables) are not affected."""
import os
from pathlib import Path


def load_env_file():
    for path in (Path(__file__).resolve().parent.parent / ".env", Path.cwd() / ".env"):
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
        return path
    return None


load_env_file()
