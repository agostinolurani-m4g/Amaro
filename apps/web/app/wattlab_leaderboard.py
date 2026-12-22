"""Classifica di Lupo Ammaro: sessioni al rullo inviate dai tesserati.

Stesso contratto del server Node di sviluppo (`apps/lupo-ammaro/server/index.mjs`):
POST /api/wattlab/sessions e GET /api/wattlab/leaderboard?period=week|month|all.
Le sessioni stanno in un file accanto ai dati di sync (disco persistente in produzione).
"""

from __future__ import annotations

import json
import math
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header
from sqlalchemy.orm import Session

from .database import get_session
from .models import Member
from .wattlab_auth import require_wattlab_member
from .wattlab_sync import sync_root

router = APIRouter(prefix="/api/wattlab", tags=["wattlab-leaderboard"])

MAX_SESSIONS = 20_000
MAX_BESTS = 40
PERIOD_DAYS = {"week": 7, "month": 30}

_lock = threading.Lock()


def _path(root: Path | None = None) -> Path:
    return sync_root(root) / "_club_sessions.json"


def load_sessions(root: Path | None = None) -> list[dict]:
    try:
        data = json.loads(_path(root).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _number(value: Any) -> float | None:
    """Numero finito non negativo, altrimenti None."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) and number >= 0 else None


def add_session(member_id: int, body: dict, root: Path | None = None, now: datetime | None = None) -> dict:
    bests = []
    raw_bests = body.get("bests")
    for best in raw_bests[:MAX_BESTS] if isinstance(raw_bests, list) else []:
        if not isinstance(best, dict):
            continue
        window, watts = _number(best.get("windowSecs")), _number(best.get("watts"))
        if window and watts is not None:
            bests.append({"windowSecs": window, "watts": watts})
    entry = {
        "id": str(uuid.uuid4()),
        "memberId": int(member_id),
        "submittedAt": (now or datetime.now(timezone.utc)).isoformat(),
        "title": str(body.get("title") or "Sessione")[:120],
        "durationSecs": _number(body.get("durationSecs")) or 0,
        "distanceM": _number(body.get("distanceM")) or 0,
        "workKj": _number(body.get("workKj")) or 0,
        "avgPower": _number(body.get("avgPower")),
        "maxPower": _number(body.get("maxPower")),
        "bests": bests,
    }
    with _lock:
        sessions = load_sessions(root)
        sessions.append(entry)
        _path(root).write_text(json.dumps(sessions[-MAX_SESSIONS:], ensure_ascii=False), encoding="utf-8")
    return entry


def _submitted_at(session: dict) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(session.get("submittedAt") or ""))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def build_leaderboard(
    sessions: list[dict],
    names: dict[int, tuple[str, str]],
    period: str,
    now: datetime | None = None,
) -> list[dict]:
    """Somma le sessioni del periodo per socio; `names` sono i soli soci da mostrare."""
    days = PERIOD_DAYS.get(period)
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days) if days else None
    rows: dict[int, dict] = {}
    for session in sessions:
        at = _submitted_at(session)
        if at is None or (cutoff and at < cutoff):
            continue
        member_id = session.get("memberId")
        if member_id not in names:
            continue
        row = rows.setdefault(
            member_id,
            {
                "memberId": member_id,
                "firstName": names[member_id][0],
                "lastName": names[member_id][1],
                "sessions": 0,
                "durationSecs": 0,
                "distanceM": 0,
                "workKj": 0,
            },
        )
        row["sessions"] += 1
        for field in ("durationSecs", "distanceM", "workKj"):
            row[field] += _number(session.get(field)) or 0
        max_power = _number(session.get("maxPower"))
        if max_power is not None:
            row["maxPower"] = max(row.get("maxPower", 0), max_power)
        for best in session.get("bests") or []:
            if isinstance(best, dict) and _number(best.get("windowSecs")) == 1200:
                watts = _number(best.get("watts"))
                if watts is not None:
                    row["best20min"] = max(row.get("best20min", 0), watts)
    return sorted(rows.values(), key=lambda row: row["distanceM"], reverse=True)


@router.post("/sessions")
def submit_session(
    body: dict,
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict:
    member: Member = require_wattlab_member(authorization, session)
    entry = add_session(member.id, body)
    return {"ok": True, "id": entry["id"]}


@router.get("/leaderboard")
def leaderboard(
    period: str = "month",
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict:
    member: Member = require_wattlab_member(authorization, session)
    if period not in ("week", "month", "all"):
        period = "month"
    sessions = load_sessions()
    ids = {s.get("memberId") for s in sessions if isinstance(s.get("memberId"), int)}
    names: dict[int, tuple[str, str]] = {}
    if ids:
        # Solo tesserati in regola della stessa società di chi guarda.
        query = session.query(Member).filter(
            Member.id.in_(ids),
            Member.payment_status == "paid",
            Member.organization_id == member.organization_id,
        )
        names = {m.id: (m.first_name, m.last_name) for m in query}
    return {"period": period, "entries": build_leaderboard(sessions, names, period)}
