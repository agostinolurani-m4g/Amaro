"""Cache su disco per le letture Strava di Lupo Ammaro (limite Strava: 100 richieste/15 min).

Per ogni socio, sotto `wattlab-sync/<id>/strava-cache/`:
- `state.json`: liste attività, profilo atleta e metadati di sync (un solo file);
- `activity_<id>.json`: dettaglio attività con serie (uno per attività, per non far
  crescere il file principale).
Scrittura atomica (file temporaneo + replace) e un lock per socio.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from . import wattlab_sync

LIST_TTL_SECS = 10 * 60
STALE_LIST_TTL_SECS = 7 * 86400
PROFILE_TTL_SECS = 6 * 3600
MAX_ACTIVITIES = 150
MAX_LISTS = 40
# Oltre questo tempo dall'ultimo sync il client deve risincronizzare (niente webhook: polling).
SYNC_POLL_SECS = 30 * 60

_locks: dict[int, threading.RLock] = {}
_locks_guard = threading.Lock()


def member_lock(member_id: int) -> threading.RLock:
    with _locks_guard:
        lock = _locks.get(int(member_id))
        if lock is None:
            lock = threading.RLock()
            _locks[int(member_id)] = lock
        return lock


def _dir(member_id: int) -> Path:
    folder = wattlab_sync.sync_root() / str(int(member_id)) / "strava-cache"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _read(path: Path, fallback: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback


def _write(path: Path, value: Any) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def _state(member_id: int) -> dict:
    state = _read(_dir(member_id) / "state.json", {})
    if not isinstance(state, dict):
        state = {}
    state.setdefault("lists", {})
    state.setdefault("profile", {})
    state.setdefault("meta", {})
    return state


def _save_state(member_id: int, state: dict) -> None:
    _write(_dir(member_id) / "state.json", state)


# --- liste e profilo -------------------------------------------------------

def read_list(member_id: int, key: str, *, max_age: float = LIST_TTL_SECS, force: bool = False):
    if force:
        return None
    with member_lock(member_id):
        row = _state(member_id)["lists"].get(key)
    if not row or time.time() - row.get("savedAt", 0) > max_age:
        return None
    return row.get("data")


def write_list(member_id: int, key: str, data: Any) -> None:
    with member_lock(member_id):
        state = _state(member_id)
        state["lists"][key] = {"savedAt": time.time(), "data": data}
        if len(state["lists"]) > MAX_LISTS:
            oldest = sorted(state["lists"], key=lambda k: state["lists"][k].get("savedAt", 0))
            for k in oldest[: len(state["lists"]) - MAX_LISTS]:
                del state["lists"][k]
        _save_state(member_id, state)


def read_profile(member_id: int, *, force: bool = False):
    if force:
        return None
    with member_lock(member_id):
        row = _state(member_id)["profile"]
    if not row or time.time() - row.get("savedAt", 0) > PROFILE_TTL_SECS:
        return None
    return row.get("data")


def write_profile(member_id: int, data: Any) -> None:
    with member_lock(member_id):
        state = _state(member_id)
        state["profile"] = {"savedAt": time.time(), "data": data}
        _save_state(member_id, state)


# --- dettaglio attività ----------------------------------------------------

def _activity_path(member_id: int, activity_id: str) -> Path:
    safe = "".join(ch for ch in str(activity_id) if ch.isalnum())
    return _dir(member_id) / f"activity_{safe}.json"


def read_activity(member_id: int, activity_id: str, stamp: str | None):
    with member_lock(member_id):
        path = _activity_path(member_id, activity_id)
        row = _read(path, None)
        if not isinstance(row, dict):
            return None
        if stamp and row.get("stamp") and row["stamp"] != stamp:
            return None
        row["lastAccess"] = time.time()
        _write(path, row)
        return row.get("data")


def write_activity(member_id: int, activity_id: str, stamp: str, data: Any) -> None:
    with member_lock(member_id):
        _write(
            _activity_path(member_id, activity_id),
            {"stamp": stamp or "", "lastAccess": time.time(), "data": data},
        )
        files = sorted(
            _dir(member_id).glob("activity_*.json"),
            key=lambda p: (_read(p, {}) or {}).get("lastAccess", 0),
        )
        for old in files[: max(0, len(files) - MAX_ACTIVITIES)]:
            try:
                old.unlink()
            except OSError:
                pass


# --- metadati di sync / invalidazione -------------------------------------

def invalidate(member_id: int) -> None:
    """Svuota liste e profilo e segna la cache come da rifare (il prossimo `changes` è pending)."""
    with member_lock(member_id):
        state = _state(member_id)
        state["lists"] = {}
        state["profile"] = {}
        state["meta"]["invalidatedAt"] = time.time()
        _save_state(member_id, state)


def mark_synced(member_id: int, imported: int) -> dict:
    with member_lock(member_id):
        state = _state(member_id)
        state["meta"]["lastSyncAt"] = time.time()
        state["meta"]["imported"] = imported
        state["meta"].pop("invalidatedAt", None)
        _save_state(member_id, state)
        return state["meta"]


def sync_meta(member_id: int) -> dict:
    with member_lock(member_id):
        return dict(_state(member_id)["meta"])


def changes_pending(member_id: int) -> bool:
    meta = sync_meta(member_id)
    last = meta.get("lastSyncAt")
    if not last:
        return True
    if meta.get("invalidatedAt", 0) > last:
        return True
    return time.time() - last > SYNC_POLL_SECS
