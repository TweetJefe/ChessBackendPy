"""Observe delivery failures without logging match facts or credentials."""

import json
import os
import time
import urllib.request
from pathlib import Path


def delivery_counts(directory: Path) -> dict[str, int]:
    counts = dict.fromkeys(("PENDING", "SENDING", "CONFIRMED", "BLOCKED", "CORRUPT"), 0)
    for path in directory.glob("*.json"):
        try:
            state = json.loads(path.read_text(encoding="utf-8")).get("delivery_status")
            counts[state if state in counts else "CORRUPT"] += 1
        except (OSError, ValueError, AttributeError):
            counts["CORRUPT"] += 1
    return counts


def ready(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=3) as reply:
            return reply.status == 200
    except Exception:
        return False


def main() -> None:
    directory = Path(os.getenv("OUTBOX_DIRECTORY", "/game-data/results"))
    previous = None
    while True:
        counts = delivery_counts(directory)
        state = {
            "backend_ready": ready("http://backend:8000/health/ready"),
            "game_ready": ready("http://game:8765/health/ready"),
            "delivery": counts,
        }
        if state != previous:
            healthy = state["backend_ready"] and state["game_ready"]
            state["level"] = (
                "ERROR" if counts["BLOCKED"] or counts["CORRUPT"] or not healthy else "INFO"
            )
            print(json.dumps(state), flush=True)
            previous = {key: value for key, value in state.items() if key != "level"}
        time.sleep(15)


if __name__ == "__main__":
    main()
