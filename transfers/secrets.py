"""Passwords and keys for the other programs. They live in your user folder, never in the project, the database or config.json."""
import json
import os
from pathlib import Path


def folder():
    base = os.environ.get("APPDATA") if os.name == "nt" else None
    return Path(base or Path.home() / ".config") / "books-assistant"


def read(name):
    """The saved values of one program, or None when nothing usable is saved."""
    try:
        d = json.loads((folder() / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def write(name, values):
    """Saves in one step, readable only by you. On Windows the user folder itself is already private."""
    path = folder() / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        path.parent.chmod(0o700)
    part = path.with_suffix(".part")
    part.unlink(missing_ok=True)
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:  # private from the first byte
        json.dump(values, f, ensure_ascii=False)
    os.replace(part, path)
