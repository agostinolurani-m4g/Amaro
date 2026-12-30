"""Sincronizzazione calendario, profilo e coach per Amaro Lab."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Header
from sqlalchemy.orm import Session

from .config import settings
from .database import get_session
from .models import Member
from .wattlab_auth import require_wattlab_member

router = APIRouter(prefix="/api/wattlab", tags=["wattlab"])
WEB_DIR = Path(__file__).resolve().parent.parent


def sync_root(root: Path | None = None) -> Path:
    if root is not None:
        path = root
    else:
        path = Path(settings.uploads_path)
        if not path.is_absolute():
            path = WEB_DIR / path
        path = path / "wattlab-sync"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _member_dir(member_id: int, root: Path | None = None) -> Path:
    folder = sync_root(root) / str(int(member_id))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _read_json(path: Path, fallback):
    if not path.is_file():
        return fallback
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return fallback


def _write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _stamp(entry: dict) -> str:
    raw = entry.get("updatedAt") or entry.get("createdAt")
    if raw:
        return str(raw)
    date = entry.get("date")
    return f"{date}T00:00:00.000Z" if date else ""


def merge_by_id(local, remote) -> list:
    found: dict[str, dict] = {}
    for item in [*(local or []), *(remote or [])]:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        prev = found.get(item["id"])
        if prev is None or _stamp(item) >= _stamp(prev):
            found[item["id"]] = item
    return list(found.values())


CHAT_LIMIT = 30


def merge_chat(left, right) -> list:
    """Chat del coach senza doppioni. Gemello di apps/lupo-ammaro/shared/engine/chatMerge.mjs."""

    def at(item) -> str:
        return item["at"] if isinstance(item.get("at"), str) else ""

    found: dict[tuple, dict] = {}
    mark = None
    for item in [*(left or []), *(right or [])]:
        if not isinstance(item, dict):
            continue
        if item.get("cleared"):
            if at(item) and (mark is None or at(item) > at(mark)):
                mark = item
            continue
        text = str(item.get("content") or "")
        key = (at(item), item.get("role"), "" if at(item) else text)
        prev = found.get(key)
        # la risposta che stava ancora arrivando perde contro quella completa
        if prev is None or len(text) > len(str(prev.get("content") or "")):
            found[key] = item
    items = sorted((m for m in found.values() if mark is None or at(m) > at(mark)), key=at)
    return [mark, *items[-(CHAT_LIMIT - 1):]] if mark else items[-CHAT_LIMIT:]


def pick_newer_doc(current, incoming):
    if not incoming:
        return current if current else None
    if not current:
        return incoming
    current_stamp = str(current.get("updatedAt") or current.get("generatedAt") or "")
    incoming_stamp = str(incoming.get("updatedAt") or incoming.get("generatedAt") or "")
    return incoming if incoming_stamp >= current_stamp else current


def merge_coach_memory(current, incoming):
    """Memoria coach: pains/notes per id, analyses per entryId, campi singoli dal lato più recente."""
    if not isinstance(current, dict):
        return incoming if isinstance(incoming, dict) else None
    if not isinstance(incoming, dict):
        return current
    newer = incoming if str(incoming.get("updatedAt") or "") >= str(current.get("updatedAt") or "") else current
    analyses: dict[str, dict] = {}
    for rec in [*(current.get("analyses") or {}).values(), *(incoming.get("analyses") or {}).values()]:
        if not isinstance(rec, dict) or not rec.get("entryId"):
            continue
        prev = analyses.get(rec["entryId"])
        if prev is None or str(rec.get("analyzedAt") or "") >= str(prev.get("analyzedAt") or ""):
            analyses[rec["entryId"]] = rec
    keep = sorted(analyses.values(), key=lambda r: str(r.get("analyzedAt") or ""), reverse=True)[:60]
    return {
        "pains": merge_by_id(current.get("pains"), incoming.get("pains")),
        "notes": merge_by_id(current.get("notes"), incoming.get("notes")),
        "athleteProfile": newer.get("athleteProfile"),
        "briefing": newer.get("briefing"),
        "constraints": newer.get("constraints"),
        "analyses": {r["entryId"]: r for r in keep},
        "morning": newer.get("morning"),
        "updatedAt": newer.get("updatedAt") or "",
    }


# Gemello di apps/lupo-ammaro/shared/engine/worldPackProgress.mjs (le maglie le ricalcola l'app).
def _num(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return value if math.isfinite(value) and value > 0 else 0


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _items(value):
    return [(k, v) for k, v in value.items() if k] if isinstance(value, dict) else []


def _world_splits(points) -> list:
    if not isinstance(points, list):
        return []

    def valid(p) -> bool:
        return (
            isinstance(p, list)
            and len(p) >= 2
            and all(
                isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x >= 0
                for x in p[:2]
            )
        )

    clean = [p[:2] for p in points if valid(p)]
    if len(clean) <= 200:
        return clean
    return [clean[int(i * (len(clean) - 1) / 199 + 0.5)] for i in range(200)]


def _record_key(rec: dict):
    return (rec["seconds"], rec["date"], json.dumps(rec["splits"]))


def merge_world_progress(current, incoming):
    """Progressi dei Percorsi: record migliore, unione delle maglie, contatori per dispositivo al massimo."""
    sides = [s for s in (current, incoming) if isinstance(s, dict)]
    if not sides:
        return None
    records: dict[str, dict] = {}
    devices: dict[str, dict] = {}
    unlocked: dict[str, str] = {}
    jersey_at, jersey, updated = "", "amaro", ""
    for side in sides:
        for route, raw in _items(side.get("records")):
            if not isinstance(raw, dict) or not _num(raw.get("seconds")):
                continue
            rec = {
                "seconds": raw["seconds"],
                "date": _text(raw.get("date")),
                "splits": _world_splits(raw.get("splits")),
            }
            if route not in records or _record_key(rec) < _record_key(records[route]):
                records[route] = rec
        for device, raw in _items(side.get("devices")):
            raw = raw if isinstance(raw, dict) else {}
            tally = devices.setdefault(device, {"rides": 0, "climbM": 0, "distanceM": 0, "finished": {}})
            tally["rides"] = max(tally["rides"], int(_num(raw.get("rides"))))
            for key in ("climbM", "distanceM"):
                tally[key] = max(tally[key], _num(raw.get(key)))
            for route, count in _items(raw.get("finished")):
                if _num(count):
                    tally["finished"][route] = max(tally["finished"].get(route, 0), int(_num(count)))
        for jersey_id, date in _items(side.get("unlocked")):
            if _text(date) and (jersey_id not in unlocked or date < unlocked[jersey_id]):
                unlocked[jersey_id] = date
        chosen = (_text(side.get("jerseyAt")), _text(side.get("jersey")) or "amaro")
        if chosen > (jersey_at, jersey):
            jersey_at, jersey = chosen
        updated = max(updated, _text(side.get("updatedAt")))
    finished: dict[str, int] = {}
    for tally in devices.values():
        for route, count in tally["finished"].items():
            finished[route] = finished.get(route, 0) + count
    return {
        "records": records,
        "totalClimbM": sum(t["climbM"] for t in devices.values()),
        "totalDistanceM": sum(t["distanceM"] for t in devices.values()),
        "rides": sum(t["rides"] for t in devices.values()),
        "finished": finished,
        "jersey": jersey,
        "jerseyAt": jersey_at,
        "unlocked": unlocked,
        "devices": devices,
        "updatedAt": updated,
    }


def get_member_sync(member_id: int, root: Path | None = None) -> dict:
    folder = _member_dir(member_id, root)
    return {
        "calendar": _read_json(folder / "calendar.json", []),
        "lifeBlocks": _read_json(folder / "life_blocks.json", []),
        "chat": _read_json(folder / "chat.json", []),
        "checkins": _read_json(folder / "checkins.json", []),
        "athleteSettings": _read_json(folder / "athlete_settings.json", None),
        "profile": _read_json(folder / "profile.json", None),
        "workouts": _read_json(folder / "workouts.json", []),
        "gymWorkouts": _read_json(folder / "gym_workouts.json", []),
        "coachMemory": _read_json(folder / "coach_memory.json", None),
        "worldProgress": _read_json(folder / "world_progress.json", None),
        "serverTime": datetime.now(timezone.utc).isoformat(),
    }


def merge_member_sync(member_id: int, incoming: dict, root: Path | None = None) -> dict:
    current = get_member_sync(member_id, root)
    body = incoming or {}
    nxt = {
        "calendar": merge_by_id(current["calendar"], body.get("calendar") or []),
        "lifeBlocks": merge_by_id(current["lifeBlocks"], body.get("lifeBlocks") or []),
        "chat": merge_chat(current["chat"], body.get("chat") or []),
        "checkins": merge_by_id(current["checkins"], body.get("checkins") or []),
        "athleteSettings": pick_newer_doc(current["athleteSettings"], body.get("athleteSettings")),
        "profile": pick_newer_doc(current["profile"], body.get("profile")),
        "workouts": merge_by_id(current["workouts"], body.get("workouts") or []),
        # client vecchi non mandano la chiave: si conserva quanto salvato
        "gymWorkouts": merge_by_id(current["gymWorkouts"], body.get("gymWorkouts") or []),
        "coachMemory": merge_coach_memory(current["coachMemory"], body.get("coachMemory")),
        "worldProgress": merge_world_progress(current["worldProgress"], body.get("worldProgress")),
    }
    folder = _member_dir(member_id, root)
    _write_json(folder / "calendar.json", nxt["calendar"])
    _write_json(folder / "life_blocks.json", nxt["lifeBlocks"])
    _write_json(folder / "chat.json", nxt["chat"])
    _write_json(folder / "checkins.json", nxt["checkins"])
    if nxt["athleteSettings"]:
        _write_json(folder / "athlete_settings.json", nxt["athleteSettings"])
    if nxt["profile"]:
        _write_json(folder / "profile.json", nxt["profile"])
    _write_json(folder / "workouts.json", nxt["workouts"])
    _write_json(folder / "gym_workouts.json", nxt["gymWorkouts"])
    if nxt["coachMemory"]:
        _write_json(folder / "coach_memory.json", nxt["coachMemory"])
    if nxt["worldProgress"]:
        _write_json(folder / "world_progress.json", nxt["worldProgress"])
    return {**nxt, "serverTime": datetime.now(timezone.utc).isoformat()}


@router.get("/sync")
def wattlab_sync_get(
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict:
    member: Member = require_wattlab_member(authorization, session)
    return get_member_sync(member.id)


@router.put("/sync")
def wattlab_sync_put(
    body: dict,
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict:
    member: Member = require_wattlab_member(authorization, session)
    return merge_member_sync(member.id, body)
