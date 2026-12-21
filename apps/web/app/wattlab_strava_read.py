"""Letture Strava per Lupo Ammaro: stesso contratto del server Node `server/strava.mjs`.

Rotte: activities, activities/{id}, athlete, changes, synced, invalidate.
Niente webhook: `changes` funziona a polling (vedi `wattlab_strava_cache.changes_pending`).
Cache su disco per socio in `wattlab_strava_cache` (limiti Strava: 100/15 min, 1000/giorno).
"""

from __future__ import annotations

import math
import re
import threading
import time
from typing import Any

import requests
from fastapi import APIRouter, Body, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from . import wattlab_strava_cache as cache
from .database import get_session
from .models import Member
from .wattlab_auth import require_wattlab_member
from .wattlab_strava import (
    _strava_status_payload,
    ensure_strava_access_token,
    strava_can_read,
)

router = APIRouter(prefix="/api/wattlab", tags=["wattlab-strava-read"])

STRAVA_API = "https://www.strava.com/api/v3"
PER_PAGE = 30
STREAM_KEYS = "time,watts,heartrate,cadence,velocity_smooth,altitude,distance"
NOT_LINKED = (
    "Strava non è collegato in lettura. Vai su Profilo → Strava → Ricollega per autorizzare la lettura."
)
RATE_LIMITED = "Strava ha limitato le richieste. Riprova tra qualche minuto."
RATE_NEAR = "Limite API Strava vicino: uso i dati già in cache."
NEAR_RATIO = 0.85
SHORT_WINDOW_SECS = 15 * 60


# --- stato del limite Strava (per processo: il limite è dell'app, non del socio) -----

_rate = {"shortUsed": 0, "shortLimit": 100, "longUsed": 0, "longLimit": 1000, "at": 0.0}
_rate_lock = threading.Lock()


def _note_rate(response: requests.Response) -> None:
    usage = response.headers.get("X-RateLimit-Usage")
    limit = response.headers.get("X-RateLimit-Limit")
    if not usage or not limit:
        return
    try:
        short_used, long_used = (int(x) for x in usage.split(",")[:2])
        short_limit, long_limit = (int(x) for x in limit.split(",")[:2])
    except ValueError:
        return
    with _rate_lock:
        _rate.update(
            shortUsed=short_used,
            longUsed=long_used,
            shortLimit=short_limit,
            longLimit=long_limit,
            at=time.time(),
        )


def near_limit() -> bool:
    with _rate_lock:
        if time.time() - _rate["at"] > SHORT_WINDOW_SECS:
            return False  # finestra di 15 minuti passata: il contatore non è più attendibile
        return _rate["shortLimit"] > 0 and _rate["shortUsed"] / _rate["shortLimit"] >= NEAR_RATIO


class _RateLimited(HTTPException):
    """429 di Strava o limite vicino: si può ripiegare sulla cache vecchia."""


def _strava_get(
    member: Member,
    session: Session,
    api_path: str,
    params: dict[str, Any] | None = None,
    *,
    allow_near: bool = False,
) -> Any:
    if not allow_near and near_limit():
        raise _RateLimited(status.HTTP_503_SERVICE_UNAVAILABLE, RATE_NEAR)
    token = ensure_strava_access_token(member, session)
    clean = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    try:
        response = requests.get(
            f"{STRAVA_API}{api_path}",
            headers={"Authorization": f"Bearer {token}"},
            params=clean,
            timeout=25,
        )
    except requests.RequestException as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Strava non raggiungibile. Riprova tra poco.",
        ) from exc
    _note_rate(response)
    if response.status_code == 429:
        raise _RateLimited(status.HTTP_503_SERVICE_UNAVAILABLE, RATE_LIMITED)
    if response.status_code == 401:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ricollega Strava dal profilo WattLab.",
        )
    if response.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Strava {response.status_code}: {response.text[:180]}",
        )
    try:
        return response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Risposta Strava non valida.",
        ) from exc


def _require_read(authorization: str | None, session: Session) -> Member:
    member = require_wattlab_member(authorization, session)
    if not (member.strava_access_token and member.strava_refresh_token) or not strava_can_read(
        member.strava_scope
    ):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=NOT_LINKED)
    return member


# --- trasformazioni -------------------------------------------------------------------

def _js_round(value: float) -> int:
    return int(math.floor(value + 0.5))


def _stream_data(streams: Any) -> dict[str, list]:
    """Accetta sia la lista [{type, data}] sia la forma key_by_type {tipo: {data}}."""
    out: dict[str, list] = {}
    if isinstance(streams, dict):
        for key, value in streams.items():
            if isinstance(value, dict) and isinstance(value.get("data"), list):
                out[key] = value["data"]
    elif isinstance(streams, list):
        for item in streams:
            if isinstance(item, dict) and isinstance(item.get("data"), list) and item.get("type"):
                out[item["type"]] = item["data"]
    return out


def _positive(values: list, index: int) -> int | None:
    if index >= len(values):
        return None
    value = values[index]
    if isinstance(value, (int, float)) and value > 0:
        return _js_round(value)
    return None


def streams_to_series(streams: Any) -> list[dict[str, int]]:
    by_type = _stream_data(streams)
    time_s = by_type.get("time", [])
    watts = by_type.get("watts", [])
    hr = by_type.get("heartrate", [])
    cad = by_type.get("cadence", [])
    series: list[dict[str, int]] = []
    last = -1
    for i, raw_t in enumerate(time_s):
        if not isinstance(raw_t, (int, float)):
            continue
        t = _js_round(raw_t)
        if t <= last:
            continue
        last = t
        point: dict[str, int] = {"t": t}
        for key, values in (("power", watts), ("hr", hr), ("cadence", cad)):
            value = _positive(values, i)
            if value is not None:
                point[key] = value
        series.append(point)
    return series


def _lap_rows(laps: Any) -> list[dict[str, Any]]:
    rows = []
    for lap in (laps or [])[:40]:
        if not isinstance(lap, dict):
            continue
        secs = lap.get("moving_time") or lap.get("elapsed_time") or 0
        rows.append(
            {
                "name": lap.get("name"),
                "min": _js_round(secs / 60),
                "watts": lap.get("average_watts"),
                "hr": lap.get("average_heartrate"),
            }
        )
    return rows


def _segment_rows(activity: dict) -> list[dict[str, Any]]:
    return [
        {"name": s.get("name"), "min": _js_round((s.get("elapsed_time") or 0) / 60)}
        for s in (activity.get("segment_efforts") or [])[:8]
        if isinstance(s, dict)
    ]


# --- rotte ---------------------------------------------------------------------------

@router.get("/strava/activities")
def strava_activities(
    after: int | None = None,
    page: int = 1,
    force: str | None = None,
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    member = _require_read(authorization, session)
    key = f"{after or 0}_0_{page}_{PER_PAGE}"
    with cache.member_lock(member.id):
        hit = cache.read_list(member.id, key, force=force == "1")
        if hit is not None:
            return {"activities": hit, "cached": True, "nearLimit": near_limit()}
        try:
            activities = _strava_get(
                member,
                session,
                "/athlete/activities",
                {"after": after, "page": page, "per_page": PER_PAGE},
            )
        except _RateLimited as exc:
            stale = cache.read_list(member.id, key, max_age=cache.STALE_LIST_TTL_SECS)
            if stale is not None:
                return {"activities": stale, "cached": True, "nearLimit": True, "note": exc.detail}
            raise
        if not isinstance(activities, list):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail="Risposta Strava non valida."
            )
        cache.write_list(member.id, key, activities)
        return {"activities": activities, "cached": False, "nearLimit": near_limit()}


@router.get("/strava/activities/{activity_id}")
def strava_activity_detail(
    activity_id: str,
    updatedAt: str | None = None,  # noqa: N803 (nome del parametro di query del client)
    movingTime: str | None = None,  # noqa: N803
    force: str | None = None,
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    member = _require_read(authorization, session)
    if not re.fullmatch(r"\d{1,20}", activity_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Attività non valida.")
    stamp = f"{updatedAt or ''}|{movingTime or ''}"
    with cache.member_lock(member.id):
        if force != "1":
            hit = cache.read_activity(member.id, activity_id, stamp if stamp != "|" else None)
            if hit is not None:
                return {**hit, "cached": True, "nearLimit": near_limit()}
        activity = _strava_get(member, session, f"/activities/{activity_id}")
        if not isinstance(activity, dict):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail="Risposta Strava non valida."
            )
        try:
            streams = _strava_get(
                member,
                session,
                f"/activities/{activity_id}/streams",
                {"keys": STREAM_KEYS, "key_by_type": "true"},
            )
        except _RateLimited:
            raise
        except HTTPException:
            streams = []
        laps = activity.get("laps") or []
        if not laps:
            try:
                laps = _strava_get(member, session, f"/activities/{activity_id}/laps")
            except _RateLimited:
                raise
            except HTTPException:
                laps = []
        data = {
            "activity": activity,
            "series": streams_to_series(streams),
            "laps": _lap_rows(laps),
            "segments": _segment_rows(activity),
        }
        real_stamp = f"{activity.get('updated_at') or ''}|{activity.get('moving_time') or ''}"
        cache.write_activity(member.id, activity_id, real_stamp, data)
        return {**data, "cached": False, "nearLimit": near_limit()}


@router.get("/strava/athlete")
def strava_athlete(
    force: str | None = None,
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    member = _require_read(authorization, session)
    with cache.member_lock(member.id):
        hit = cache.read_profile(member.id, force=force == "1")
        if hit is not None:
            return {**hit, "cached": True}
        athlete = _strava_get(member, session, "/athlete")
        athlete_id = athlete.get("id") if isinstance(athlete, dict) else None
        try:
            zones = _strava_get(member, session, "/athlete/zones")
        except _RateLimited:
            raise
        except HTTPException:
            zones = None
        stats = None
        if athlete_id is not None:
            try:
                stats = _strava_get(member, session, f"/athletes/{athlete_id}/stats")
            except _RateLimited:
                raise
            except HTTPException:
                stats = None
        data = {"athlete": athlete, "zones": zones, "stats": stats}
        cache.write_profile(member.id, data)
        return {**data, "cached": False}


@router.get("/strava/changes")
def strava_changes(
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    member = require_wattlab_member(authorization, session)
    pending = cache.changes_pending(member.id)
    return {"pending": pending, "at": int(time.time() * 1000) if pending else None}


@router.post("/strava/synced")
def strava_synced(
    body: dict[str, Any] | None = Body(None),
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict[str, object]:
    member = require_wattlab_member(authorization, session)
    try:
        imported = int((body or {}).get("imported") or 0)
    except (TypeError, ValueError):
        imported = 0
    cache.mark_synced(member.id, imported)
    return _strava_status_payload(member)


@router.post("/strava/invalidate")
def strava_invalidate(
    authorization: str | None = Header(None),
    session: Session = Depends(get_session),
) -> dict[str, bool]:
    member = require_wattlab_member(authorization, session)
    cache.invalidate(member.id)
    return {"ok": True}
