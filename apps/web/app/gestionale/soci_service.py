"""Logica del modulo soci: filtri, validazione dei moduli, duplicati, import CSV, password.

Nessuna dipendenza da `app.main`. Le funzioni ricevono la sessione già filtrata sulla società.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import shutil
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Query, Session

from ..models import (
    MEMBERSHIP_STATUS_COMPLETED,
    MEMBERSHIP_STATUS_PENDING,
    Member,
    MemberDocument,
)
from . import security
from .core import form_text, parse_date, parse_int
from .mailer import valid_email

# ---------------------------------------------------------------------------
# Password area soci (stesso schema di main.py: sha256 esadecimale)
# ---------------------------------------------------------------------------


def hash_member_password(raw: str) -> str:
    return security.hash_password(raw)


def generate_member_password() -> tuple[str, str]:
    password = secrets.token_urlsafe(6)
    return password, hash_member_password(password)


# ---------------------------------------------------------------------------
# Codice fiscale
# ---------------------------------------------------------------------------

_CF_RE = re.compile(r"^[A-Z0-9]{16}$")
_PIVA_RE = re.compile(r"^\d{11}$")


def normalize_cf(raw: object) -> str | None:
    text = re.sub(r"\s+", "", str(raw or "")).upper()
    return text or None


def valid_cf(value: str) -> bool:
    return bool(_CF_RE.match(value) or _PIVA_RE.match(value))


# ---------------------------------------------------------------------------
# Elenco e filtri
# ---------------------------------------------------------------------------

MEMBERSHIP_STATUSES = [(MEMBERSHIP_STATUS_COMPLETED, "Tesserato"), (MEMBERSHIP_STATUS_PENDING, "Da tesserare")]
PAYMENT_STATUSES = [("paid", "Pagato"), ("pending", "In attesa"), ("failed", "Non riuscito")]
CERT_FILTERS = [
    ("valido", "Valido"),
    ("in_scadenza", "In scadenza (30 giorni)"),
    ("scaduto", "Scaduto"),
    ("mancante", "Mancante"),
]


def membership_status_label(status: str | None) -> str:
    return "Tesserato" if status == MEMBERSHIP_STATUS_COMPLETED else "Da tesserare"


def payment_label(status: str | None) -> str:
    return dict(PAYMENT_STATUSES).get(status or "", "Da pagare" if not status else status)


def cert_state(expiry: date | None, today: date, days: int = 30) -> str:
    if not expiry:
        return "mancante"
    if expiry < today:
        return "scaduto"
    if (expiry - today).days <= days:
        return "in_scadenza"
    return "valido"


def filter_members(db: Session, params: Any, today: date) -> Query:
    """Query soci secondo i filtri dell'elenco (params = query_params o dict)."""
    get = lambda key: (str(params.get(key) or "")).strip()  # noqa: E731
    query = db.query(Member)

    q = get("q")
    if q:
        like = f"%{q.lower()}%"
        conditions = [
            func.lower(Member.first_name).like(like),
            func.lower(Member.last_name).like(like),
            func.lower(Member.name).like(like),
            func.lower(Member.email).like(like),
            func.lower(Member.codice_fiscale).like(like),
            func.lower(Member.card_number).like(like),
        ]
        if q.isdigit():
            conditions.append(Member.member_number == int(q))
        query = query.filter(or_(*conditions))

    season = get("stagione")
    if season.isdigit():
        query = query.filter(Member.season_year == int(season))

    status = get("stato")
    if status == "tesserato":
        query = query.filter(Member.membership_status == MEMBERSHIP_STATUS_COMPLETED)
    elif status == "da_tesserare":
        query = query.filter(
            or_(Member.membership_status.is_(None), Member.membership_status != MEMBERSHIP_STATUS_COMPLETED)
        )

    payment = get("pagamento")
    if payment == "pagato":
        query = query.filter(Member.payment_status == "paid")
    elif payment == "da_pagare":
        query = query.filter(or_(Member.payment_status.is_(None), Member.payment_status != "paid"))

    cert = get("certificato")
    expiry = Member.medical_certificate_expiry
    if cert == "valido":
        query = query.filter(expiry > today + timedelta(days=30))
    elif cert == "in_scadenza":
        query = query.filter(and_(expiry >= today, expiry <= today + timedelta(days=30)))
    elif cert == "scaduto":
        query = query.filter(expiry < today)
    elif cert == "mancante":
        query = query.filter(expiry.is_(None))

    active = get("attivi") or "si"
    if active == "si":
        query = query.filter(Member.ended_at.is_(None))
    elif active == "no":
        query = query.filter(Member.ended_at.is_not(None))

    if get("documenti") == "da_controllare":
        query = query.filter(Member.documents.any(MemberDocument.ocr_valid.is_(False)))

    return query.order_by(func.lower(Member.last_name), func.lower(Member.first_name), Member.id)


def season_choices(db: Session, today: date) -> list[int]:
    years = {row[0] for row in db.query(Member.season_year).distinct().all() if row[0]}
    years.add(today.year)
    return sorted(years, reverse=True)


# ---------------------------------------------------------------------------
# Modulo socio
# ---------------------------------------------------------------------------

# nome campo -> (lunghezza massima, sensibile)
TEXT_FIELDS: dict[str, tuple[int, bool]] = {
    "first_name": (80, False),
    "last_name": (80, False),
    "email": (140, False),
    "phone": (40, False),
    "membership_type": (80, False),
    "sport_type": (80, False),
    "card_number": (60, False),
    "birth_place": (140, True),
    "residence": (220, True),
    "document_type": (80, True),
    "document_number": (60, True),
    "document_id": (90, True),
    "tessera_sanitaria": (80, True),
}
# nome campo -> sensibile
DATE_FIELDS: dict[str, bool] = {
    "birth_date": True,
    "medical_certificate_expiry": False,
    "admitted_at": False,
    "ended_at": False,
    "card_expiry": False,
}
INT_FIELDS: dict[str, tuple[int, int]] = {"season_year": (1990, 2100), "member_number": (1, 10_000_000)}
REQUIRED = {
    "first_name": "Il nome è obbligatorio.",
    "last_name": "Il cognome è obbligatorio.",
    "email": "L'email è obbligatoria.",
    "membership_type": "Indica il tipo di socio.",
}
ALL_FIELDS = (
    list(TEXT_FIELDS)
    + list(DATE_FIELDS)
    + list(INT_FIELDS)
    + ["codice_fiscale", "internal_notes", "membership_status", "payment_status"]
)


def parse_member_form(form: Any, *, can_sensitive: bool, creating: bool) -> tuple[dict[str, Any], dict[str, str]]:
    """Valori da applicare al socio ed errori per campo. In modifica contano solo i campi presenti."""
    values: dict[str, Any] = {}
    errors: dict[str, str] = {}

    def present(name: str) -> bool:
        return creating or name in form

    for name, (max_len, sensitive) in TEXT_FIELDS.items():
        if (sensitive and not can_sensitive) or not present(name):
            continue
        values[name] = form_text(form, name, max_len)
    for name, sensitive in DATE_FIELDS.items():
        if (sensitive and not can_sensitive) or not present(name):
            continue
        try:
            values[name] = parse_date(form.get(name))
        except ValueError:
            errors[name] = "Data non valida (usa gg/mm/aaaa)."
    for name, (low, high) in INT_FIELDS.items():
        if not present(name):
            continue
        try:
            values[name] = parse_int(form.get(name), minimum=low, maximum=high)
        except ValueError as exc:
            errors[name] = str(exc)
    if can_sensitive and present("codice_fiscale"):
        cf = normalize_cf(form.get("codice_fiscale"))
        if cf and not valid_cf(cf):
            errors["codice_fiscale"] = "Codice fiscale non valido (16 caratteri, o 11 cifre)."
        values["codice_fiscale"] = cf
    if present("internal_notes"):
        values["internal_notes"] = form_text(form, "internal_notes", 4000)
    if "membership_status" in form:
        status = str(form.get("membership_status") or "")
        if status in dict(MEMBERSHIP_STATUSES):
            values["membership_status"] = status
    if "payment_status" in form:
        status = str(form.get("payment_status") or "")
        if status in dict(PAYMENT_STATUSES):
            values["payment_status"] = status

    for name, message in REQUIRED.items():
        if name in values and not values[name]:
            errors[name] = message
    if values.get("email") and not valid_email(values["email"]):
        errors["email"] = "Indirizzo email non valido."
    return values, errors


def apply_values(member: Member, values: dict[str, Any]) -> None:
    for key, value in values.items():
        setattr(member, key, value)
    if "first_name" in values or "last_name" in values:
        member.name = f"{member.first_name} {member.last_name}".strip()


def member_values(member: Member | None) -> dict[str, str]:
    """Valori del socio come testo (date ISO) per ripopolare i moduli."""
    if member is None:
        return {}
    out: dict[str, str] = {}
    for name in ALL_FIELDS:
        value = getattr(member, name, None)
        out[name] = value.isoformat() if isinstance(value, date) else ("" if value is None else str(value))
    return out


def form_values(form: Any) -> dict[str, str]:
    return {name: str(form.get(name) or "") for name in ALL_FIELDS if name in form}


def find_duplicate(
    db: Session, *, codice_fiscale: str | None, email: str | None, exclude_id: int | None = None
) -> tuple[Member, str] | None:
    """Socio della società con lo stesso CF o la stessa email."""
    for column, value, label in (
        (func.upper(Member.codice_fiscale), (codice_fiscale or "").upper(), "lo stesso codice fiscale"),
        (func.lower(Member.email), (email or "").strip().lower(), "la stessa email"),
    ):
        if not value:
            continue
        query = db.query(Member).filter(column == value)
        if exclude_id:
            query = query.filter(Member.id != exclude_id)
        found = query.first()
        if found:
            return found, label
    return None


# ---------------------------------------------------------------------------
# File dei documenti
# ---------------------------------------------------------------------------

ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
MAX_UPLOAD_BYTES = 15 * 1024 * 1024


def save_uploads(
    member_id: int, uploads: list[Any], category: str | None, uploads_dir: Path
) -> tuple[list[MemberDocument], list[str]]:
    """Salva i file su disco e restituisce (documenti da aggiungere, file scartati)."""
    saved: list[MemberDocument] = []
    rejected: list[str] = []
    uploads_dir.mkdir(parents=True, exist_ok=True)
    for upload in uploads:
        name = Path(getattr(upload, "filename", "") or "").name
        if not name:
            continue
        if Path(name).suffix.lower() not in ALLOWED_EXTENSIONS:
            rejected.append(f"{name} (formato non ammesso)")
            continue
        size = getattr(upload, "size", None)
        if size is not None and size > MAX_UPLOAD_BYTES:
            rejected.append(f"{name} (oltre 15 MB)")
            continue
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_") or "file"
        stored = f"{member_id}_{uuid4().hex}_{safe}"
        upload.file.seek(0)
        with (uploads_dir / stored).open("wb") as out:
            shutil.copyfileobj(upload.file, out)
        upload.file.close()
        saved.append(
            MemberDocument(
                member_id=member_id,
                document_category=category,
                original_name=name,
                stored_filename=stored,
                content_type=getattr(upload, "content_type", None),
            )
        )
    return saved, rejected


def delete_stored_file(uploads_dir: Path, stored_filename: str) -> None:
    try:
        (uploads_dir / Path(stored_filename).name).unlink(missing_ok=True)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Import CSV
# ---------------------------------------------------------------------------

IMPORT_MAX_ROWS = 5000

IMPORT_ALIASES = {
    "nome": "first_name",
    "cognome": "last_name",
    "email": "email",
    "e-mail": "email",
    "mail": "email",
    "telefono": "phone",
    "cellulare": "phone",
    "codice_fiscale": "codice_fiscale",
    "cf": "codice_fiscale",
    "data_nascita": "birth_date",
    "luogo_nascita": "birth_place",
    "residenza": "residence",
    "indirizzo": "residence",
    "tipo": "membership_type",
    "tipo_socio": "membership_type",
    "sport": "sport_type",
    "numero_tessera": "card_number",
    "scadenza_tessera": "card_expiry",
    "scadenza_certificato": "medical_certificate_expiry",
    "data_ammissione": "admitted_at",
    "numero_socio": "member_number",
    "stagione": "season_year",
    "note": "internal_notes",
}
IMPORT_TEMPLATE_HEADER = [
    "nome", "cognome", "email", "telefono", "codice_fiscale", "data_nascita", "luogo_nascita",
    "residenza", "tipo", "sport", "numero_tessera", "scadenza_tessera", "scadenza_certificato",
    "data_ammissione", "numero_socio", "stagione", "note",
]
IMPORT_TEMPLATE_ROW = [
    "Mario", "Rossi", "mario.rossi@example.it", "333 1234567", "RSSMRA80A01F205X", "01/01/1980",
    "Milano", "Via Roma 1, Milano", "socio", "Ciclismo", "A12345", "31/12/2026", "30/06/2026",
    "15/09/2025", "1", "2026", "",
]


def canonical_headers(row: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in row.items():
        field = IMPORT_ALIASES.get(re.sub(r"[\s]+", "_", key.strip().lower()))
        if field and field not in out:
            out[field] = value
    return out


def parse_import_row(raw: dict[str, str], today: date) -> tuple[dict[str, Any] | None, list[str]]:
    """Riga CSV -> dati puliti (date ISO, numeri) oppure elenco di errori."""
    row = canonical_headers(raw)
    errors: list[str] = []
    data: dict[str, Any] = {}
    for name, label in (("first_name", "nome"), ("last_name", "cognome")):
        value = (row.get(name) or "").strip()
        if not value:
            errors.append(f"manca il {label}")
        data[name] = value[:80]
    email = (row.get("email") or "").strip()
    if not valid_email(email):
        errors.append("email mancante o non valida")
    data["email"] = email[:140]
    cf = normalize_cf(row.get("codice_fiscale"))
    if cf and not valid_cf(cf):
        errors.append(f"codice fiscale non valido ({cf})")
    data["codice_fiscale"] = cf
    for name, max_len in (
        ("phone", 40), ("birth_place", 140), ("residence", 220), ("membership_type", 80),
        ("sport_type", 80), ("card_number", 60), ("internal_notes", 4000),
    ):
        data[name] = (row.get(name) or "").strip()[:max_len] or None
    data["membership_type"] = data["membership_type"] or "socio"
    for name in ("birth_date", "card_expiry", "medical_certificate_expiry", "admitted_at"):
        try:
            parsed = parse_date(row.get(name))
        except ValueError:
            errors.append(f"data non valida in {name}: {row.get(name)}")
            parsed = None
        data[name] = parsed.isoformat() if parsed else None
    for name, (low, high) in INT_FIELDS.items():
        try:
            data[name] = parse_int(row.get(name), minimum=low, maximum=high)
        except ValueError:
            errors.append(f"numero non valido in {name}: {row.get(name)}")
            data[name] = None
    if errors:
        return None, errors
    data["admitted_at"] = data["admitted_at"] or today.isoformat()
    data["season_year"] = data["season_year"] or today.year
    return data, []


def create_member_from_import(data: dict[str, Any]) -> Member:
    """Socio da riga importata: soci già esistenti nella società che migra, quindi quota pagata."""
    values = dict(data)
    for name in ("birth_date", "card_expiry", "medical_certificate_expiry", "admitted_at"):
        values[name] = date.fromisoformat(values[name]) if values.get(name) else None
    member = Member(
        **values,
        name=f"{data['first_name']} {data['last_name']}".strip(),
        payment_status="paid",
        membership_status=MEMBERSHIP_STATUS_COMPLETED if data.get("card_number") else MEMBERSHIP_STATUS_PENDING,
    )
    return member
