import os
from pathlib import Path


def env_secret(name: str, default: str = "") -> str:
    """Read a secret value or its Docker secret file without exposing its contents."""
    value, filename = os.getenv(name), os.getenv(f"{name}_FILE")
    if value is not None and filename:
        raise ValueError(f"Configure only {name} or {name}_FILE")
    if filename:
        try:
            return Path(filename).read_text(encoding="utf-8").rstrip("\r\n")
        except (OSError, UnicodeError) as error:
            raise ValueError(f"Could not read {name}_FILE") from error
    return value if value is not None else default
