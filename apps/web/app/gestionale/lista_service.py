"""Lista iscritti per lo staff (telefono): una riga per persona con tutto quello che si può segnare.

Il telefono scarica la lista intera (200 persone sono poche decine di kB) e cerca/filtra da solo:
così un tocco è immediato anche con poca rete. Dati sanitari e contatti NON sono qui: arrivano
solo aprendo la singola scheda (`person_sheet`).
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from typing import Any

from sqlalchemy.orm import Session

from ..models import Event, EventRegistration
from . import eventi_messaggi as msg
from . import eventi_pagamenti as pag
from . import eventi_service as svc
from . import giornata_service as gs
from .models_giornata import EventStation, RegistrationChoice, StationMark

LUNCH_YES = "con_pranzo"


def list_stations(db: Session, event_id: int) -> list[EventStation]:
    return gs.stations(db, event_id)


def has_arrival(stations: list[EventStation]) -> bool:
    """Una consegna valida per tutti che si chiama "Arrivat…"/"Check-in": se manca c'è il tasto generico."""
    return any(
        s.kind == "consegna" and not s.condition_ids() and s.label.strip().lower().startswith(("arrivat", "check", "present"))
        for s in stations
    )


def _tag(rc: RegistrationChoice) -> dict[str, Any]:
    """`o` = ordine scelto dal gestionale (percorsi, pasti, taglie S-M-L e non L-M-S)."""
    label = rc.choice.label or rc.choice.badge
    if len(label) <= 3:  # una taglia da sola non dice niente: "Maglia XL"
        label = f"{rc.group.label} {label}"
    return {
        "k": f"c:{rc.choice_id}", "t": label, "q": rc.quantity or 1,
        "o": (rc.group.position or 0) * 1000 + (rc.choice.position or 0),
    }


def _legacy_tags(event: Event, reg: EventRegistration, labels: tuple[dict[str, str], dict[str, str]]) -> list[dict[str, Any]]:
    """Campi storici del modulo (percorso, disciplina, pranzo), per gli eventi senza opzioni della giornata."""
    disciplines, routes = labels
    tags = []
    if reg.route_length:
        key = reg.route_length.lower()
        tags.append({"k": f"r:{key}", "t": routes.get(key, reg.route_length), "q": 1, "o": 0})
    if reg.discipline:
        key = reg.discipline.lower()
        tags.append({"k": f"d:{key}", "t": disciplines.get(key, reg.discipline), "q": 1, "o": 1})
    if reg.lunch_option == LUNCH_YES:
        tags.append({"k": "l:pranzo", "t": "Pranzo", "q": 1 + (reg.lunch_guests or 0), "o": 2})
    if reg.jersey_size:
        size = f"Maglia {reg.jersey_size}"
        tags.append({"k": f"m:{reg.jersey_size.lower()}", "t": size, "q": 1, "o": 3})
    return tags


def people_rows(
    db: Session, event: Event, regs: list[EventRegistration] | None = None, stations: list[EventStation] | None = None
) -> list[dict[str, Any]]:
    """Righe della lista. `regs` per aggiornare solo alcune persone dopo un tocco."""
    if regs is None:
        regs = db.query(EventRegistration).filter(EventRegistration.event_id == event.id).all()
    stations = stations if stations is not None else list_stations(db, event.id)
    ids = [r.id for r in regs]
    choices = gs.registration_choices(db, ids)
    marks: dict[int, dict[int, StationMark]] = defaultdict(dict)
    if ids and stations:
        q = db.query(StationMark).filter(StationMark.station_id.in_([s.id for s in stations]))
        if len(ids) < 50:
            q = q.filter(StationMark.registration_id.in_(ids))
        for mark in q.all():
            marks[mark.registration_id][mark.station_id] = mark
    labels = svc.activity_labels(event)
    rows = []
    for reg in regs:
        mine = choices.get(reg.id, [])
        statuses = [
            gs.StationStatus(st, gs.station_due(st, gs._qty_by_choice(mine)), 0, marks[reg.id].get(st.id))
            for st in stations
        ]
        for status in statuses:
            status.done = status.mark.quantity if status.mark else 0
        key, label, tone = svc.pay_state(reg)
        tags = [_tag(rc) for rc in mine] or _legacy_tags(event, reg, labels)
        elapsed = gs.elapsed_for(statuses)
        first, last = (reg.first_name or "").strip(), (reg.last_name or "").strip()
        rows.append(
            {
                "id": reg.id,
                "n": f"{last} {first}".strip() or f"Iscrizione {reg.id}",
                "bib": reg.bib_number or "",
                "team": reg.team_name or "",
                "pay": key,
                "payt": label,
                "tone": tone,
                "ok": not svc.is_due(reg),
                "miss": svc.missing_cents(reg),
                "got": svc.received_cents(reg),
                "tags": tags,
                "in": gs.rome_hm(reg.checked_in_at),  # ora di arrivo ("" = non arrivato)
                "st": {
                    str(s.station.id): {
                        "due": s.due,
                        "done": s.done,
                        "at": gs.rome_hm(s.mark.at) if s.mark else "",
                        "self": bool(s.mark and s.mark.source == gs.SELF_SOURCE),
                        "far": s.mark.distance_m if s.mark and (s.mark.distance_m or 0) > gs.SELF_FAR_M else 0,
                    }
                    for s in statuses
                    if s.applies
                },
                "time": gs.format_elapsed(elapsed) if elapsed else "",
                "warn": bool((reg.intolerances or "").strip() or (reg.admin_notes or "").strip()),
            }
        )
    rows.sort(key=lambda r: (r["n"].lower(), r["id"]))
    return rows


def list_payload(db: Session, event: Event) -> dict[str, Any]:
    stations = list_stations(db, event.id)
    people = people_rows(db, event, stations=stations)
    data = {
        "stations": [
            {"id": s.id, "label": s.label, "kind": s.kind, "role": s.timing_role or "", "paid": bool(s.require_paid)}
            for s in stations
        ],
        "presence": not has_arrival(stations),
        "people": people,
    }
    data["rev"] = hashlib.sha1(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return data


def person_sheet(db: Session, event: Event, reg: EventRegistration, base: str) -> dict[str, Any]:
    """Scheda di una persona: contatti, note, pagamenti."""
    claim = pag.open_claim(db, reg.id)
    gs.ensure_pass_token(reg)
    missing = svc.missing_cents(reg)
    text = msg.payment_text(event, reg, base) if missing and (event.payments_open or not svc.pays_later(event)) else ""
    return {
        "id": reg.id,
        "name": f"{reg.first_name or ''} {reg.last_name or ''}".strip() or f"Iscrizione {reg.id}",
        "phone": reg.phone or "",
        "wa": pag.wa_link(reg.phone, text),
        "wa_pay": bool(text),
        "notes": reg.admin_notes or "",
        "intolerances": reg.intolerances or "",
        "total": reg.total_amount_cents or 0,
        "got": svc.received_cents(reg),
        "missing": missing,
        "claim": {"id": claim.id, "method": pag.METHODS.get(claim.method, claim.method), "amount": claim.amount_cents}
        if claim else None,
        "payments": [
            {
                "id": p.id, "method": pag.METHODS.get(p.method, p.method), "amount": p.amount_cents,
                "by": p.by_label or "", "at": gs.to_rome(p.confirmed_at).strftime("%d/%m %H:%M") if p.confirmed_at else "",
                "card": p.method == "nexi" and not p.legacy,
            }
            for p in pag.payments(db, reg.id, (pag.CONFIRMED,))
        ],
        "pass": msg.page_url(base, event, reg),
    }
