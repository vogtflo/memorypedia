"""Paths and the optional ~/agent-memory/config.json."""
import json
import os
import re
import sys
from pathlib import Path

H = Path.home()
W = H / "agent-memory"
CLAUDE = Path(os.environ.get("CLAUDE_CONFIG_DIR") or H / ".claude")


def load():
    path = W / "config.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(config, dict):
            raise ValueError("it must be a JSON object")
        return config
    except FileNotFoundError:
        return {}
    except ValueError as err:
        print(f"Shared memory: {path} is not valid, settings are ignored: {err}", file=sys.stderr)
        return {}


def repos(config):
    """Listed repository folders. Never the whole disk or home folder."""
    value = config.get("repos", [])
    value = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    found = [Path(v).expanduser() for v in value if isinstance(v, str)]
    return [p for p in found if p.is_dir() and p.resolve() not in (H.resolve(), *H.resolve().parents)]


def folder(config, key):
    value = config.get(key)
    if value and not isinstance(value, str):
        print(f"Shared memory: `{key}` in config.json must be a path in quotes, it is ignored", file=sys.stderr)
        return None
    return Path(value).expanduser() if value else None


def project_name(memory_dir):
    """Readable name of a ~/.claude/projects/<slug>/memory folder."""
    home = re.sub(r"[^A-Za-z0-9]", "-", str(H))
    rest = memory_dir.parent.name.removeprefix(home)
    short = rest.removeprefix("-Documents-").strip("-")
    if short != rest.strip("-") and (memory_dir.parent.parent / f"{home}-{short}" / "memory").is_dir():
        short = rest.strip("-")  # ~/x and ~/Documents/x need two names
    return short or "home"


def slug(name):
    """A name or folder path in the form that project names have, so spelling cannot undo an exclusion."""
    try:
        path = Path(name).expanduser()
        name = path.relative_to(H).as_posix() if path.is_relative_to(H) else name
    except RuntimeError:  # ~unknownuser
        pass
    return re.sub(r"^documents(-|$)", "", re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"))


def skipped(config, project):
    value = config.get("skip_projects", [])
    names = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    return any(isinstance(n, str) and (s := slug(n)) and s in slug(project) for n in names)


def session_pages(config):
    """Session pages that the settings allow. Excluded ones are neither shown nor copied."""
    if config.get("sessions") is not True:
        return []
    found = []
    for page in sorted((W / "sessions").glob("*.md")):
        m = re.search(r"^project: (.+)$", page.read_text(encoding="utf-8", errors="replace"), re.M)
        if not (m and skipped(config, m[1])):
            found.append(page)
    return found
