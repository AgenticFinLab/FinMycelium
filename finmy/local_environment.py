"""Keep shell overrides distinct from values loaded for an in-process Search."""
import os
from pathlib import Path
from threading import RLock

from dotenv import dotenv_values

_lock = RLock()
_loaded = {}


def _from_file(path, name):
    return name in os.environ and _loaded.get(name) == (path, os.environ[name])


def shell_override(path, name):
    with _lock:
        return name in os.environ and not _from_file(Path(path).resolve(), name)


def _values(path):
    return {k: v for k, v in dotenv_values(path).items() if v is not None} if path.is_file() else {}


def load_search_environment(path):
    path = Path(path).resolve()
    with _lock:
        values = _values(path)
        for name in list(_loaded):
            if _from_file(path, name) and name not in values:
                os.environ.pop(name)
                del _loaded[name]
        for name, value in values.items():
            if name not in os.environ or _from_file(path, name):
                os.environ[name] = value
                _loaded[name] = (path, value)


def saved_key(path, name, value):
    path = Path(path).resolve()
    with _lock:
        if _from_file(path, name):
            os.environ[name] = value
            _loaded[name] = (path, value)


def build_environment(path):
    path = Path(path).resolve()
    with _lock:
        env = {k: v for k, v in os.environ.items() if not _from_file(path, k)}
        for name, value in _values(path).items():
            env.setdefault(name, value)
        return env
