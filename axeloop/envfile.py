"""Minimal ``.env`` reader for the Nexus API key.

The user drops the key into a git-ignored ``.env`` file in the repo root:

    NEXUS_API_KEY=...

The environment variable wins when set. The key value is never printed, logged
or placed in an exception message by this module. Set ``AXELOOP_NO_DOTENV=1`` to
ignore ``.env`` (the test-suite does) or ``AXELOOP_DOTENV=<path>`` to point at
another file.
"""
from __future__ import annotations

import os
import pathlib

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
KEY_NAMES = ("NEXUS_API_KEY", "FIREWORKS_API_KEY")


def default_dotenv_path(env=None):
    env = os.environ if env is None else env
    override = (env.get("AXELOOP_DOTENV") or "").strip()
    return pathlib.Path(override) if override else REPO_ROOT / ".env"


def dotenv_disabled(env=None):
    env = os.environ if env is None else env
    return (env.get("AXELOOP_NO_DOTENV") or "").strip().lower() in {"1", "true", "yes"}


def _decode(raw):
    """Decode bytes written by Notepad, VS Code or PowerShell 5.1 (UTF-8, UTF-8-BOM, UTF-16)."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    if b"\x00" in raw[:64]:
        return raw.decode("utf-16-le" if raw[1:2] == b"\x00" else "utf-16-be", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def parse_dotenv(text):
    """Parse ``KEY=value`` lines. Supports ``export``, quotes and ``#`` comments."""
    values = {}
    for line in text.splitlines():
        line = line.strip().lstrip("\ufeff")
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, _, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not name:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            hash_at = value.find(" #")
            if hash_at != -1:
                value = value[:hash_at].rstrip()
        values[name] = value
    return values


def load_dotenv_values(path=None, names=KEY_NAMES, env=None):
    """Return ``{name: value}`` for the wanted names found in the file; ``{}`` if missing/disabled."""
    if path is None:
        if dotenv_disabled(env):
            return {}
        path = default_dotenv_path(env)
    path = pathlib.Path(path)
    try:
        raw = path.read_bytes()
    except OSError:
        return {}
    parsed = parse_dotenv(_decode(raw))
    return {name: parsed[name] for name in names if parsed.get(name, "").strip()}


def find_api_key(env=None, dotenv_path=None, use_dotenv=True):
    """Return ``(key, source)`` where source is ``"environment"`` or ``".env"``; ``(None, None)`` if absent."""
    real_env = env is None
    env_map = os.environ if env is None else env
    for name in KEY_NAMES:
        value = (env_map.get(name) or "").strip()
        if value:
            return value, "environment"
    if use_dotenv and (real_env or dotenv_path is not None):
        found = load_dotenv_values(dotenv_path, env=env_map if real_env else None)
        for name in KEY_NAMES:
            if name in found:
                return found[name].strip(), ".env"
    return None, None
