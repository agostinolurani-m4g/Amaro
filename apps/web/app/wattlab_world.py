"""Amaralta, il mondo 3D di Lupo Ammaro: i soci pedalano vedendosi a vicenda.

- Presenze (`/api/wattlab/world/presence`, `/online`): solo in memoria (il server è un
  unico processo uvicorn), mai su disco; una voce scade dopo 15 s senza aggiornamenti.
  Si espongono solo un id casuale temporaneo, nome con iniziale, posizione, velocità e
  maglia: niente watt, battito, peso o email.
- Tempi sui percorsi (`/times`): miglior tempo per socio, in `_world_times.json` accanto
  al file della classifica (disco persistente in produzione).

Come la classifica: solo soci in regola, e ognuno vede solo la propria società.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from .database import get_session
from .models import Member
from .wattlab_auth import require_wattlab_member
from .wattlab_sync import sync_root

router = APIRouter(prefix="/api/wattlab/world", tags=["wattlab-world"])

PRESENCE_TTL_SECS = 15.0
MAX_RIDERS = 30
MAX_POSITION_M = 300_000
MAX_SPEED_MS = 40
# Soglia minima generica, uguale per tutti i percorsi (non li conosciamo): in 20 s anche
# a 40 m/s si fanno al più 800 m, quindi sotto non esiste un tempo plausibile.
MIN_SECONDS = 20
MAX_SECONDS = 86_400
MAX_ENTRIES = 50
MAX_ROUTES_PER_MEMBER = 200
MAX_TOTAL_TIMES = 20_000
DEFAULT_JERSEY = "amaro"

_SLUG_RE = re.compile(r"[a-z0-9-]{1,40}")


@dataclass
class _Presence:
    rider_id: str
    org_id: int
    name: str
    road: str
    position_m: float
    speed_ms: float
    jersey: str
    seen: float


_presence: dict[int, _Presence] = {}  # chiave: id del socio, mai esposto
_presence_lock = threading.Lock()
_times_lock = threading.Lock()
_clock = time.monotonic


def _invalid(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=message)


def _body(value: Any) -> dict:
    if not isinstance(value, dict):
        raise _invalid("Dati mancanti o non validi.")
    return value


def _is_slug(value: Any) -> bool:
    return isinstance(value, str) and _SLUG_RE.fullmatch(value) is not None


def _number(value: Any, low: float, high: float, message: str) -> float:
    # Il confronto scarta da sé NaN, infiniti e interi fuori misura.
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise _invalid(message)
    return float(value)


def _short_name(member: Member) -> str:
    """«Anna R.»: nome e iniziale del cognome."""
    first = (member.first_name or "").strip()
    last = (member.last_name or "").strip()
    return f"{first} {last[0].upper()}.".strip() if last else first


def _public(p: _Presence, now: float) -> dict:
    """Tutto quello che gli altri soci possono sapere."""
    return {
        "id": p.rider_id,
        "name": p.name,
        "positionM": p.position_m,
        "speedMs": p.speed_ms,
        "jersey": p.jersey,
        "ageS": round(now - p.seen, 1),
    }


def _prune(now: float) -> None:
    """Toglie le voci scadute (da chiamare con il lock preso)."""
    for member_id in [m for m, p in _presence.items() if now - p.seen > PRESENCE_TTL_SECS]:
        del _presence[member_id]


# ---------------------------------------------------------------------------
# Presenze
# ---------------------------------------------------------------------------

# Chi è in elenco ha superato il controllo di tesseramento al suo ultimo aggiornamento,
# al più 15 s fa: per mostrare gli altri non servono altre query.


@router.post("/presence")
def update_presence(
    body: Any = Body(None),
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict:
    member = require_wattlab_member(authorization, session)
    data = _body(body)
    road = data.get("road")
    if not _is_slug(road):
        raise _invalid("Strada non valida.")
    position = _number(data.get("positionM"), 0, MAX_POSITION_M, "Posizione non valida.")
    speed = _number(data.get("speedMs"), 0, MAX_SPEED_MS, "Velocità non valida.")
    jersey = data.get("jersey") if _is_slug(data.get("jersey")) else DEFAULT_JERSEY

    with _presence_lock:
        now = _clock()
        _prune(now)
        previous = _presence.get(member.id)
        _presence[member.id] = _Presence(
            rider_id=previous.rider_id if previous else secrets.token_urlsafe(9),
            org_id=member.organization_id,
            name=_short_name(member),
            road=road,
            position_m=position,
            speed_ms=speed,
            jersey=jersey,
            seen=now,
        )
        others = [
            p
            for member_id, p in _presence.items()
            if member_id != member.id and p.org_id == member.organization_id and p.road == road
        ]
        others.sort(key=lambda p: abs(p.position_m - position))
        riders = [_public(p, now) for p in others[:MAX_RIDERS]]
    return {"riders": riders}


@router.delete("/presence")
def leave(
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict:
    member = require_wattlab_member(authorization, session)
    with _presence_lock:
        _presence.pop(member.id, None)
    return {"ok": True}


@router.get("/online")
def online(
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict:
    """Chi sta pedalando e dove: serve per scegliere la strada e raggiungere qualcuno."""
    member = require_wattlab_member(authorization, session)
    roads: dict[str, int] = {}
    riders: list[dict] = []
    with _presence_lock:
        now = _clock()
        _prune(now)
        for member_id, p in _presence.items():
            if member_id != member.id and p.org_id == member.organization_id:
                roads[p.road] = roads.get(p.road, 0) + 1
                riders.append({**_public(p, now), "road": p.road})
    riders.sort(key=lambda r: (r["name"], r["id"]))
    return {"roads": roads, "riders": riders[:MAX_RIDERS]}


# ---------------------------------------------------------------------------
# Tempi sui percorsi
# ---------------------------------------------------------------------------

# File: {percorso: {id socio: {"seconds": 123.4, "date": "2026-12-30"}}}


def _times_path(root: Path | None = None) -> Path:
    return sync_root(root) / "_world_times.json"


def _valid_entry(entry: Any) -> bool:
    if not isinstance(entry, dict) or not isinstance(entry.get("date"), str):
        return False
    seconds = entry.get("seconds")
    return (
        isinstance(seconds, (int, float))
        and not isinstance(seconds, bool)
        and MIN_SECONDS <= seconds <= MAX_SECONDS
    )


def _load_times(root: Path | None = None, *, keep_corrupt: bool = False) -> dict[str, dict[str, dict]]:
    """Legge i tempi scartando le voci malformate.

    Un file illeggibile come JSON vale «nessun tempo»; prima di riscriverlo
    (`keep_corrupt`) lo si mette da parte, per non perdere i dati. Gli errori del disco
    invece risalgono: non si sovrascrive ciò che non si è potuto leggere.
    """
    path = _times_path(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError:
        data = None
    if not isinstance(data, dict):
        if keep_corrupt:
            os.replace(path, path.with_suffix(".json.corrotto"))
        return {}
    times: dict[str, dict[str, dict]] = {}
    for route_id, members in data.items():
        if isinstance(members, dict):
            valid = {k: v for k, v in members.items() if k.isdigit() and _valid_entry(v)}
            if valid:
                times[route_id] = valid
    return times


def _save_times(times: dict, root: Path | None = None) -> None:
    """Scrittura atomica: file temporaneo nella stessa cartella, poi `replace`."""
    path = _times_path(root)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix="_world_times.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(times, stream, separators=(",", ":"))
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _trim(times: dict) -> None:
    """Oltre il tetto complessivo si scartano i tempi più vecchi."""
    excess = sum(len(members) for members in times.values()) - MAX_TOTAL_TIMES
    if excess <= 0:
        return
    oldest = sorted(
        (entry["date"], route_id, key)
        for route_id, members in times.items()
        for key, entry in members.items()
    )[:excess]
    for _, route_id, key in oldest:
        del times[route_id][key]
        if not times[route_id]:
            del times[route_id]


def record_time(member_id: int, route_id: str, seconds: float, root: Path | None = None) -> float:
    """Salva il tempo se è il migliore del socio su quel percorso; ritorna il migliore."""
    key = str(int(member_id))
    with _times_lock:
        times = _load_times(root, keep_corrupt=True)
        current = times.get(route_id, {}).get(key)
        if current and current["seconds"] <= seconds:
            return current["seconds"]
        if not current and sum(key in members for members in times.values()) >= MAX_ROUTES_PER_MEMBER:
            raise _invalid("Hai già salvato tempi su troppi percorsi: cancellali per aggiungerne.")
        today = datetime.now(timezone.utc).date().isoformat()
        times.setdefault(route_id, {})[key] = {"seconds": seconds, "date": today}
        _trim(times)
        _save_times(times, root)
    return seconds


def delete_member_times(member_id: int, root: Path | None = None) -> None:
    key = str(int(member_id))
    with _times_lock:
        times = _load_times(root)
        if not any(key in members for members in times.values()):
            return
        for members in times.values():
            members.pop(key, None)
        _save_times({r: m for r, m in times.items() if m}, root)


@router.post("/times")
def submit_time(
    body: Any = Body(None),
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict:
    member = require_wattlab_member(authorization, session)
    data = _body(body)
    route_id = data.get("routeId")
    if not _is_slug(route_id):
        raise _invalid("Percorso non valido.")
    seconds = _number(data.get("seconds"), MIN_SECONDS, MAX_SECONDS, "Tempo non valido.")
    return {"ok": True, "best": record_time(member.id, route_id, round(seconds, 2))}


@router.get("/times/{route_id}")
def route_times(
    route_id: str,
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict:
    member = require_wattlab_member(authorization, session)
    if not _is_slug(route_id):
        raise _invalid("Percorso non valido.")
    with _times_lock:
        stored = _load_times().get(route_id, {})
    names: dict[int, str] = {}
    if stored:
        # Solo tesserati in regola della stessa società di chi guarda.
        query = session.query(Member).filter(
            Member.id.in_([int(key) for key in stored]),
            Member.payment_status == "paid",
            Member.organization_id == member.organization_id,
        )
        names = {m.id: _short_name(m) for m in query}
    ranked = sorted(
        (entry["seconds"], entry["date"], int(key))
        for key, entry in stored.items()
        if int(key) in names
    )
    return {
        "entries": [
            {"name": names[member_id], "seconds": seconds, "date": date, "me": member_id == member.id}
            for seconds, date, member_id in ranked[:MAX_ENTRIES]
        ]
    }


@router.delete("/times")
def delete_times(
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict:
    member = require_wattlab_member(authorization, session)
    delete_member_times(member.id)
    return {"ok": True}
