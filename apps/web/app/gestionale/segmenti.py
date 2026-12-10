"""Gruppi di destinatari per le comunicazioni e sostituzione dei segnaposto."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..models import MEMBERSHIP_STATUS_COMPLETED, Event, EventRegistration, Member
from .models import OrgMembership, StaffUser

# codice -> etichetta
SEGMENTS: dict[str, str] = {
    "attivi": "Tutti i soci attivi",
    "stagione": "Soci della stagione corrente",
    "tesserati": "Soci tesserati",
    "da_tesserare": "Soci da tesserare",
    "quota_non_pagata": "Soci con quota non pagata",
    "cert_scaduto": "Certificato medico scaduto",
    "cert_in_scadenza": "Certificato medico in scadenza (30 giorni)",
    "evento": "Iscritti a un evento",
    "staff": "Staff della società (utenti del gestionale)",
}

Recipient = dict[str, Any]  # {member_id, nome, cognome, email}


def _active_members(db: Session):  # type: ignore[no-untyped-def]
    return db.query(Member).filter(Member.ended_at.is_(None))


def _from_members(members) -> list[Recipient]:  # type: ignore[no-untyped-def]
    return [
        {
            "member_id": m.id,
            "nome": m.first_name or "",
            "cognome": m.last_name or "",
            "email": (m.email or "").strip(),
        }
        for m in members
    ]


def recipients_for(
    db: Session,
    org_id: int,
    code: str,
    event_id: int | None = None,
    only_paid: bool = False,
    today: date | None = None,
) -> list[Recipient]:
    """Destinatari del gruppo `code` per la società `org_id` (db già filtrata sulla società)."""
    today = today or date.today()
    if code == "staff":
        rows = (
            db.query(StaffUser)
            .join(OrgMembership, OrgMembership.user_id == StaffUser.id)
            .filter(OrgMembership.organization_id == org_id, StaffUser.is_active.is_(True))
            .order_by(StaffUser.id)
            .all()
        )
        result = []
        for user in rows:
            parts = (user.full_name or "").split(" ", 1)
            result.append(
                {
                    "member_id": None,
                    "nome": parts[0],
                    "cognome": parts[1] if len(parts) > 1 else "",
                    "email": (user.email or user.login or "").strip(),
                }
            )
        return result
    if code == "evento":
        if not event_id or db.get(Event, event_id) is None:
            return []
        query = db.query(EventRegistration).filter(EventRegistration.event_id == event_id)
        if only_paid:
            query = query.filter(EventRegistration.payment_status == "paid")
        return [
            {
                "member_id": None,
                "nome": r.first_name or "",
                "cognome": r.last_name or "",
                "email": (r.email or "").strip(),
            }
            for r in query.order_by(EventRegistration.id).all()
        ]
    query = _active_members(db)
    if code == "attivi":
        pass
    elif code == "stagione":
        query = query.filter(Member.season_year == today.year)
    elif code == "tesserati":
        query = query.filter(Member.membership_status == MEMBERSHIP_STATUS_COMPLETED)
    elif code == "da_tesserare":
        query = query.filter(
            or_(
                Member.membership_status.is_(None),
                Member.membership_status != MEMBERSHIP_STATUS_COMPLETED,
            )
        )
    elif code == "quota_non_pagata":
        query = query.filter(or_(Member.payment_status.is_(None), Member.payment_status != "paid"))
    elif code == "cert_scaduto":
        query = query.filter(
            Member.medical_certificate_expiry.isnot(None),
            Member.medical_certificate_expiry < today,
        )
    elif code == "cert_in_scadenza":
        query = query.filter(
            Member.medical_certificate_expiry >= today,
            Member.medical_certificate_expiry <= today + timedelta(days=30),
        )
    else:
        return []
    return _from_members(query.order_by(Member.last_name, Member.first_name, Member.id).all())


def segment_label(db: Session, code: str, event_id: int | None = None, only_paid: bool = False) -> str:
    label = SEGMENTS.get(code, code)
    if code == "evento" and event_id:
        event = db.get(Event, event_id)
        if event is not None:
            label = f"Iscritti a «{event.title}»" + (" (solo pagati)" if only_paid else "")
    return label


def render_text(text: str, nome: str, cognome: str, societa: str) -> str:
    """Sostituisce {nome}, {cognome}, {societa}."""
    return (
        (text or "")
        .replace("{nome}", nome or "")
        .replace("{cognome}", cognome or "")
        .replace("{societa}", societa or "")
    )
