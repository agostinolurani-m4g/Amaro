"""Logica di dominio del gestionale ASD (nessuna dipendenza HTTP).

Tutte le funzioni ricevono una ``Session`` SQLAlchemy e restituiscono dati
semplici (dict/list) riusabili da rotte, template e strumenti dell'assistente AI.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Iterable

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from ..config import settings
from ..database import engine
from ..models import (
    BarOrder,
    Event,
    EventRegistration,
    M4gRegistration,
    Member,
    MembershipPayment,
    MEMBERSHIP_STATUS_COMPLETED,
)
from .models import (
    DEADLINE_STATUS_DONE,
    DEADLINE_STATUS_OPEN,
    ENTRY_KIND_IN,
    ENTRY_KIND_OUT,
    Communication,
    Deadline,
    LedgerEntry,
    OrgSetting,
)

# ---------------------------------------------------------------------------
# Impostazioni associazione
# ---------------------------------------------------------------------------

ORG_SETTING_FIELDS: list[tuple[str, str, str]] = [
    # chiave, etichetta, default
    ("nome", "Denominazione ASD", "Amaro Sport e Cultura ASD"),
    ("codice_fiscale", "Codice fiscale", ""),
    ("sede", "Sede legale", "Milano"),
    ("email", "Email ufficiale", "amaro.bici@gmail.com"),
    ("pec", "PEC", ""),
    ("iban", "IBAN", ""),
    ("affiliazione", "Affiliazione (EPS/FSN)", "ACSI"),
    ("codice_affiliazione", "Codice affiliazione", ""),
    ("rasd_numero", "N. iscrizione Registro Attività Sportive (RASD)", ""),
    ("presidente", "Presidente / legale rappresentante", ""),
    ("inizio_stagione", "Inizio stagione sportiva (MM-GG)", "01-01"),
    ("regime_fiscale", "Regime fiscale", "Istituzionale (nessuna attività commerciale)"),
    ("tono_comunicazioni", "Tono delle comunicazioni (per l'AI)", "Diretto, caldo, ironico ma rispettoso; si dà del tu."),
    ("instagram", "Profilo Instagram", "amaro.bici"),
]


def get_org_settings(session: Session) -> dict[str, str]:
    values = {key: default for key, _label, default in ORG_SETTING_FIELDS}
    for row in session.query(OrgSetting).all():
        if row.value is not None:
            values[row.key] = row.value
    return values


def save_org_settings(session: Session, data: dict[str, str]) -> None:
    allowed = {key for key, _l, _d in ORG_SETTING_FIELDS}
    for key, value in data.items():
        if key not in allowed:
            continue
        row = session.get(OrgSetting, key)
        if row is None:
            row = OrgSetting(key=key)
            session.add(row)
        row.value = (value or "").strip()
    session.commit()


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


def ensure_gestionale_schema() -> None:
    """Aggiunge colonne mancanti alle tabelle gest_* (SQLite, niente Alembic)."""
    expected: dict[str, dict[str, str]] = {
        "gest_ledger_entries": {"ai_suggested": "BOOLEAN", "notes": "TEXT", "counterparty": "VARCHAR(160)"},
        "gest_communications": {"audience": "VARCHAR(40)", "sent_count": "INTEGER"},
    }
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    with engine.begin() as conn:
        for table, cols in expected.items():
            if table not in tables:
                continue
            existing = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------


def eur(cents: int | None) -> str:
    value = (cents or 0) / 100
    formatted = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"€ {formatted}"


MAX_AMOUNT_CENTS = 100_000_000_00  # 100 milioni di euro: oltre è sicuramente un errore


def csv_safe(value: object) -> str:
    """Neutralizza la formula injection nei CSV aperti con Excel/LibreOffice."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def parse_amount_to_cents(raw: str | None) -> int | None:
    """Accetta '1.234,50', '1234.50', '-20', '€ 15' → centesimi (con segno)."""
    if raw is None:
        return None
    value = str(raw).strip().replace("€", "").replace(" ", "").replace(" ", "")
    if not value:
        return None
    if "," in value and "." in value:
        if value.rfind(",") > value.rfind("."):
            value = value.replace(".", "").replace(",", ".")
        else:
            value = value.replace(",", "")
    elif "," in value:
        value = value.replace(",", ".")
    elif re.fullmatch(r"[+-]?\d{1,3}(\.\d{3})+", value):
        # "1.500" / "12.000.000": punto come separatore delle migliaia
        value = value.replace(".", "")
    if not re.fullmatch(r"[+-]?\d+(\.\d+)?", value):
        return None
    try:
        cents = int(round(float(value) * 100))
    except (ValueError, OverflowError):
        return None
    if abs(cents) > MAX_AMOUNT_CENTS:
        return None
    return cents


def parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    raw = raw.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _as_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


# ---------------------------------------------------------------------------
# Soci e certificati medici
# ---------------------------------------------------------------------------


def certificate_status(expiry: date | None, today: date | None = None) -> str:
    today = today or date.today()
    if not expiry:
        return "mancante"
    if expiry < today:
        return "scaduto"
    if expiry <= today + timedelta(days=30):
        return "in_scadenza"
    return "valido"


CERT_LABELS = {
    "mancante": "Mancante",
    "scaduto": "Scaduto",
    "in_scadenza": "In scadenza",
    "valido": "Valido",
}


def member_row(member: Member, today: date | None = None) -> dict:
    expiry = _as_date(member.medical_certificate_expiry)
    status = certificate_status(expiry, today)
    return {
        "id": member.id,
        "nome": f"{member.first_name} {member.last_name}".strip() or member.name,
        "email": member.email,
        "telefono": member.phone or "",
        "disciplina": member.sport_type or member.membership_type or "",
        "tesserato": member.membership_status == MEMBERSHIP_STATUS_COMPLETED,
        "pagamento": member.payment_status or "pending",
        "certificato_scadenza": expiry.isoformat() if expiry else None,
        "certificato_stato": status,
        "iscritto_il": _as_date(member.created_at).isoformat() if member.created_at else None,
        "codice_fiscale": member.codice_fiscale or "",
    }


def list_members(
    session: Session,
    query: str = "",
    stato: str = "",
    certificato: str = "",
    limit: int | None = None,
) -> list[dict]:
    q = session.query(Member).order_by(Member.last_name.asc(), Member.first_name.asc())
    if query:
        like = f"%{query.strip()}%"
        q = q.filter(
            (Member.first_name.ilike(like))
            | (Member.last_name.ilike(like))
            | (Member.email.ilike(like))
            | (Member.codice_fiscale.ilike(like))
        )
    if stato == "tesserati":
        q = q.filter(Member.membership_status == MEMBERSHIP_STATUS_COMPLETED)
    elif stato == "da_tesserare":
        q = q.filter(Member.membership_status != MEMBERSHIP_STATUS_COMPLETED)
    rows = [member_row(m) for m in q.all()]
    if certificato:
        rows = [r for r in rows if r["certificato_stato"] == certificato]
    if limit:
        rows = rows[:limit]
    return rows


def expiring_certificates(session: Session, days: int = 30, include_expired: bool = True) -> list[dict]:
    today = date.today()
    limit = today + timedelta(days=days)
    rows = []
    for m in session.query(Member).filter(Member.membership_status == MEMBERSHIP_STATUS_COMPLETED):
        expiry = _as_date(m.medical_certificate_expiry)
        if expiry is None:
            continue  # vedi missing_certificates
        if expiry <= limit and (include_expired or expiry >= today):
            row = member_row(m, today)
            row["giorni"] = (expiry - today).days
            rows.append(row)
    rows.sort(key=lambda r: r["giorni"])
    return rows


def missing_certificates(session: Session) -> list[dict]:
    """Tesserati senza data di scadenza del certificato (OCR fallito, revisione manuale…)."""
    return [
        member_row(m)
        for m in session.query(Member)
        .filter(Member.membership_status == MEMBERSHIP_STATUS_COMPLETED)
        .filter(Member.medical_certificate_expiry.is_(None))
        .order_by(Member.last_name.asc())
    ]


def members_csv(rows: Iterable[dict]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(
        ["n", "nome", "codice_fiscale", "email", "telefono", "disciplina", "tesserato", "pagamento", "certificato_scadenza", "certificato_stato", "data_iscrizione"]
    )
    for i, r in enumerate(rows, 1):
        writer.writerow(
            [csv_safe(v) for v in [i, r["nome"], r["codice_fiscale"], r["email"], r["telefono"], r["disciplina"], "si" if r["tesserato"] else "no", r["pagamento"], r["certificato_scadenza"] or "", CERT_LABELS[r["certificato_stato"]], r["iscritto_il"] or ""]]
        )
    return out.getvalue()


# ---------------------------------------------------------------------------
# Eventi
# ---------------------------------------------------------------------------


def events_overview(session: Session, upcoming: bool = True, limit: int = 10) -> list[dict]:
    today = date.today()
    q = session.query(Event)
    if upcoming:
        q = q.filter(Event.date >= today).order_by(Event.date.asc())
    else:
        q = q.filter(Event.date < today).order_by(Event.date.desc())
    rows = []
    for ev in q.limit(limit).all():
        regs = ev.registrations or []
        paid = sum(1 for r in regs if r.payment_status == "paid")
        rows.append(
            {
                "id": ev.id,
                "titolo": ev.title,
                "slug": ev.slug,
                "data": ev.date.isoformat() if ev.date else None,
                "luogo": ev.location or "",
                "attivita": ev.activity or "",
                "iscritti": len(regs),
                "pagati": paid,
                "capienza": ev.registration_capacity,
                "lista_attesa": len(ev.waitlist_entries or []),
                "incasso_cents": sum(r.total_amount_cents or 0 for r in regs if r.payment_status == "paid"),
                "evento_amaro": bool(ev.is_amaro_event),
            }
        )
    return rows


def event_registrations(session: Session, event_id: int) -> dict | None:
    ev = session.get(Event, event_id)
    if not ev:
        return None
    regs = []
    for r in ev.registrations:
        regs.append(
            {
                "nome": f"{r.first_name or ''} {r.last_name or ''}".strip(),
                "email": r.email or "",
                "telefono": r.phone or "",
                "disciplina": r.discipline or "",
                "percorso": r.route_length or "",
                "pranzo": r.lunch_option or "",
                "intolleranze": (r.intolerances or "").strip(),
                "maglia": f"{r.jersey_gender or ''} {r.jersey_size or ''}".strip(),
                "pagamento": r.payment_status or "pending",
            }
        )
    return {"evento": ev.title, "data": ev.date.isoformat() if ev.date else None, "iscrizioni": regs}


# ---------------------------------------------------------------------------
# Prima nota / rendiconto per cassa
# ---------------------------------------------------------------------------

# chiave: (etichetta, tipo, sezione rendiconto ETS Mod. D, commerciale)
LEDGER_CATEGORIES: dict[str, tuple[str, str, str, bool]] = {
    # Entrate
    "quote_associative": ("Quote associative e tesseramenti", ENTRY_KIND_IN, "A", False),
    "quote_eventi": ("Quote iscrizione eventi/attività", ENTRY_KIND_IN, "A", False),
    "erogazioni_liberali": ("Erogazioni liberali e donazioni", ENTRY_KIND_IN, "C", False),
    "raccolta_fondi": ("Raccolte fondi occasionali", ENTRY_KIND_IN, "C", False),
    "cinque_per_mille": ("5 per mille", ENTRY_KIND_IN, "A", False),
    "contributi_pubblici": ("Contributi enti pubblici", ENTRY_KIND_IN, "A", False),
    "sponsorizzazioni": ("Sponsorizzazioni e pubblicità", ENTRY_KIND_IN, "B", True),
    "bar_merch": ("Bar, ristoro e merchandising", ENTRY_KIND_IN, "B", True),
    "altre_entrate": ("Altre entrate", ENTRY_KIND_IN, "E", False),
    # Uscite
    "affiliazione": ("Affiliazione EPS/FSN e tessere", ENTRY_KIND_OUT, "A", False),
    "assicurazioni": ("Assicurazioni", ENTRY_KIND_OUT, "A", False),
    "compensi_sportivi": ("Compensi lavoratori sportivi", ENTRY_KIND_OUT, "A", False),
    "rimborsi": ("Rimborsi spese documentati", ENTRY_KIND_OUT, "A", False),
    "impianti": ("Affitto impianti e spazi", ENTRY_KIND_OUT, "A", False),
    "attrezzature": ("Attrezzature e materiale sportivo", ENTRY_KIND_OUT, "A", False),
    "organizzazione_eventi": ("Organizzazione eventi (ristoro, pettorali, permessi)", ENTRY_KIND_OUT, "A", False),
    "acquisto_merch": ("Acquisto merchandising", ENTRY_KIND_OUT, "B", True),
    "beneficenza": ("Devoluzioni e progetti solidali", ENTRY_KIND_OUT, "A", False),
    "comunicazione": ("Comunicazione, sito e software", ENTRY_KIND_OUT, "E", False),
    "spese_bancarie": ("Spese bancarie e commissioni", ENTRY_KIND_OUT, "D", False),
    "altre_uscite": ("Altre uscite", ENTRY_KIND_OUT, "E", False),
}

ETS_SECTIONS = {
    "A": "A) Attività di interesse generale (istituzionale)",
    "B": "B) Attività diverse (commerciali)",
    "C": "C) Raccolta fondi",
    "D": "D) Attività finanziarie e patrimoniali",
    "E": "E) Supporto generale",
}


def categories_for(kind: str) -> list[tuple[str, str]]:
    return [(k, v[0]) for k, v in LEDGER_CATEGORIES.items() if v[1] == kind]


def category_label(key: str | None) -> str:
    if not key:
        return "Da categorizzare"
    return LEDGER_CATEGORIES.get(key, (key,))[0]


def ledger_rows(session: Session, year: int | None = None, only_uncategorized: bool = False) -> list[LedgerEntry]:
    q = session.query(LedgerEntry)
    if year:
        q = q.filter(LedgerEntry.date >= date(year, 1, 1), LedgerEntry.date <= date(year, 12, 31))
    if only_uncategorized:
        q = q.filter((LedgerEntry.category.is_(None)) | (LedgerEntry.category == ""))
    return q.order_by(LedgerEntry.date.desc(), LedgerEntry.id.desc()).all()


def ledger_summary(session: Session, year: int) -> dict:
    entries = ledger_rows(session, year)
    totals = {ENTRY_KIND_IN: 0, ENTRY_KIND_OUT: 0}
    by_category: dict[str, int] = defaultdict(int)
    by_section: dict[str, dict[str, int]] = defaultdict(lambda: {ENTRY_KIND_IN: 0, ENTRY_KIND_OUT: 0})
    by_month: dict[int, dict[str, int]] = {m: {ENTRY_KIND_IN: 0, ENTRY_KIND_OUT: 0} for m in range(1, 13)}
    commercial_in = 0
    uncategorized = 0
    for e in entries:
        totals[e.kind] = totals.get(e.kind, 0) + (e.amount_cents or 0)
        by_month[e.date.month][e.kind] += e.amount_cents or 0
        if not e.category:
            uncategorized += 1
        by_category[e.category or ""] += e.amount_cents or 0
        meta = LEDGER_CATEGORIES.get(e.category or "")
        section = meta[2] if meta else "E"
        by_section[section][e.kind] += e.amount_cents or 0
        if meta and meta[3] and e.kind == ENTRY_KIND_IN:
            commercial_in += e.amount_cents or 0
    categories = []
    for key, cents in sorted(by_category.items(), key=lambda kv: -kv[1]):
        meta = LEDGER_CATEGORIES.get(key)
        categories.append(
            {
                "key": key,
                "label": category_label(key),
                "kind": meta[1] if meta else "",
                "section": meta[2] if meta else "",
                "cents": cents,
            }
        )
    return {
        "year": year,
        "entrate_cents": totals[ENTRY_KIND_IN],
        "uscite_cents": totals[ENTRY_KIND_OUT],
        "saldo_cents": totals[ENTRY_KIND_IN] - totals[ENTRY_KIND_OUT],
        "commerciale_entrate_cents": commercial_in,
        "da_categorizzare": uncategorized,
        "movimenti": len(entries),
        "categorie": categories,
        "sezioni": [
            {"key": k, "label": ETS_SECTIONS[k], "entrate": by_section[k][ENTRY_KIND_IN], "uscite": by_section[k][ENTRY_KIND_OUT]}
            for k in ETS_SECTIONS
        ],
        "mesi": [{"mese": m, "entrate": v[ENTRY_KIND_IN], "uscite": v[ENTRY_KIND_OUT]} for m, v in by_month.items()],
    }


def ledger_csv(entries: Iterable[LedgerEntry]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(["data", "tipo", "importo", "categoria", "sezione", "descrizione", "controparte", "metodo", "riferimento", "origine"])
    for e in entries:
        meta = LEDGER_CATEGORIES.get(e.category or "")
        writer.writerow(
            [csv_safe(v) for v in [
                e.date.strftime("%d/%m/%Y"),
                e.kind,
                f"{(e.amount_cents or 0) / 100:.2f}".replace(".", ","),
                category_label(e.category),
                meta[2] if meta else "",
                e.description,
                e.counterparty or "",
                e.method or "",
                e.reference or "",
                e.source or "",
            ]]
        )
    return out.getvalue()


_CSV_DATE_KEYS = ("data", "date", "data operazione", "data contabile", "data valuta")
_CSV_DESC_KEYS = ("descrizione", "description", "causale", "dettagli", "descrizione operazione")
_CSV_AMOUNT_KEYS = ("importo", "amount", "importo (eur)", "importo eur")
_CSV_IN_KEYS = ("entrate", "avere", "accrediti")
_CSV_OUT_KEYS = ("uscite", "dare", "addebiti")


def parse_bank_csv(content: str) -> list[dict]:
    """Legge un estratto conto CSV generico (separatore ; o ,).

    Riconosce colonne data/descrizione e importo con segno, oppure colonne
    separate entrate/uscite (dare/avere). Restituisce dict pronti per LedgerEntry.
    """
    content = content.lstrip("﻿")
    header = content.splitlines()[0] if content.strip() else ""
    counts = {d: header.count(d) for d in (";", ",", "\t")}
    delimiter = max(counts, key=counts.get) if any(counts.values()) else ";"
    reader = csv.DictReader(io.StringIO(content), delimiter=delimiter)
    if not reader.fieldnames:
        return []
    fields = {f.strip().lower(): f for f in reader.fieldnames if f}

    def pick(keys: tuple[str, ...]) -> str | None:
        for k in keys:
            if k in fields:
                return fields[k]
        return None

    f_date, f_desc = pick(_CSV_DATE_KEYS), pick(_CSV_DESC_KEYS)
    f_amount, f_in, f_out = pick(_CSV_AMOUNT_KEYS), pick(_CSV_IN_KEYS), pick(_CSV_OUT_KEYS)
    if not f_date or not (f_amount or f_in or f_out):
        raise ValueError(
            "Colonne non riconosciute: servono almeno 'data' e 'importo' (oppure 'entrate'/'uscite')."
        )
    rows = []
    occurrences: dict[str, int] = defaultdict(int)
    for raw in reader:
        d = parse_date(raw.get(f_date))
        if not d:
            continue
        cents = None
        if f_amount:
            cents = parse_amount_to_cents(raw.get(f_amount))
        else:
            cin = parse_amount_to_cents(raw.get(f_in)) if f_in else None
            cout = parse_amount_to_cents(raw.get(f_out)) if f_out else None
            if cin:
                cents = abs(cin)
            elif cout:
                cents = -abs(cout)
        if not cents:
            continue
        desc = re.sub(r"\s+", " ", (raw.get(f_desc) or "").strip()) if f_desc else ""
        # Riferimento stabile: reimportare lo stesso estratto non duplica i movimenti
        key = hashlib.sha1(f"{d.isoformat()}|{cents}|{desc}".encode("utf-8")).hexdigest()[:16]
        occurrences[key] += 1
        rows.append(
            {
                "date": d,
                "kind": ENTRY_KIND_IN if cents > 0 else ENTRY_KIND_OUT,
                "amount_cents": abs(cents),
                "description": desc[:300] or "Movimento bancario",
                "method": "bonifico",
                "source": "csv",
                "reference": f"csv:{key}:{occurrences[key]}",
            }
        )
    return rows


def online_payments_not_in_ledger(session: Session, year: int | None = None) -> list[dict]:
    """Pagamenti online già incassati (tesseramenti, eventi, M4G, bar) non ancora in prima nota."""
    known = {r for (r,) in session.query(LedgerEntry.reference).filter(LedgerEntry.reference.isnot(None))}
    found: list[dict] = []

    def add(ref, when, cents, desc, category, method="nexi"):
        if not ref or ref in known or not cents:
            return
        d = _as_date(when) or date.today()
        if year and d.year != year:
            return
        found.append(
            {"reference": ref, "date": d, "amount_cents": int(cents), "description": desc, "category": category, "method": method}
        )

    for p in session.query(MembershipPayment).filter(MembershipPayment.status == "paid"):
        add(p.reference, p.paid_at or p.created_at, p.amount_cents, f"Tesseramento {p.sport_type} {p.email or ''}".strip(), "quote_associative")
    for r in session.query(EventRegistration).filter(EventRegistration.payment_status == "paid"):
        title = r.event.title if r.event else "evento"
        add(r.payment_reference, r.created_at, r.total_amount_cents, f"Iscrizione {title}: {r.first_name or ''} {r.last_name or ''}".strip(), "quote_eventi")
    for r in session.query(M4gRegistration).filter(M4gRegistration.payment_status == "paid"):
        cat = {"donation": "erogazioni_liberali", "merch": "bar_merch"}.get(r.activity, "raccolta_fondi")
        add(r.reference, r.paid_at or r.created_at, r.amount_cents, f"Move for Gaza – {r.activity}: {r.first_name or ''} {r.last_name or ''}".strip(), cat)
    for o in session.query(BarOrder).filter(BarOrder.payment_status == "paid"):
        add(o.reference, o.paid_at or o.created_at, o.amount_cents, f"Ordine {o.kind} M4G", "bar_merch", o.payment_method or "nexi")
    found.sort(key=lambda r: r["date"], reverse=True)
    return found


def import_online_payments(session: Session, year: int | None = None) -> int:
    rows = online_payments_not_in_ledger(session, year)
    for r in rows:
        session.add(
            LedgerEntry(
                date=r["date"],
                kind=ENTRY_KIND_IN,
                amount_cents=r["amount_cents"],
                category=r["category"],
                description=r["description"][:300],
                method=r["method"],
                reference=r["reference"],
                source="online",
            )
        )
    session.commit()
    return len(rows)


# ---------------------------------------------------------------------------
# Adempimenti
# ---------------------------------------------------------------------------

# (chiave, mese, giorno, area, titolo, descrizione). Indicativi: da verificare col commercialista.
STANDARD_DEADLINES: list[tuple[str, int, int, str, str, str]] = [
    ("cu_compensi", 3, 16, "fiscale", "Certificazione Unica compensi sportivi",
     "Invio telematico e consegna CU per i compensi a lavoratori sportivi (D.Lgs. 36/2021) erogati l'anno precedente, se presenti."),
    ("eas_variazioni", 3, 31, "fiscale", "Modello EAS – eventuali variazioni",
     "Ripresentare il Modello EAS solo se nell'anno precedente sono variati dati rilevanti (statuto, sede, attività)."),
    ("rendiconto_approvazione", 4, 30, "assemblea", "Approvazione rendiconto anno precedente",
     "Convocare l'assemblea dei soci (di norma con almeno 8–15 giorni di preavviso, vedi statuto) e approvare il rendiconto entro 4 mesi dalla chiusura."),
    ("convocazione_assemblea", 4, 10, "assemblea", "Invio convocazione assemblea ordinaria",
     "Preparare ordine del giorno e inviare la convocazione a tutti i soci (bacheca + email). Usa 'Scrivi con l'AI' → Convocazione."),
    ("rasd_aggiornamento", 6, 30, "sportiva", "Verifica dati Registro Attività Sportive Dilettantistiche (RASD)",
     "Controllare che sul RASD siano aggiornati rendiconto, organi direttivi, statuto e attività svolte (didattiche/sportive)."),
    ("iva_398_q1", 5, 16, "fiscale", "Versamento IVA trimestrale (solo regime L. 398/91)",
     "Solo se l'ASD ha optato per la L. 398/91 e ha proventi commerciali nel trimestre."),
    ("iva_398_q2", 8, 16, "fiscale", "Versamento IVA trimestrale (solo regime L. 398/91)", "Secondo trimestre."),
    ("iva_398_q3", 11, 16, "fiscale", "Versamento IVA trimestrale (solo regime L. 398/91)", "Terzo trimestre."),
    ("redditi_enc", 10, 31, "fiscale", "Dichiarazione Redditi ENC / IRAP",
     "Solo se presenti redditi commerciali o compensi soggetti a IRAP. Verificare con il commercialista."),
    ("rinnovo_affiliazione", 9, 1, "sportiva", "Rinnovo affiliazione EPS/FSN nuova stagione",
     "Rinnovare affiliazione e tesseramenti per la nuova stagione sportiva; aggiornare polizze assicurative."),
    ("libro_soci", 12, 15, "organizzazione", "Revisione libro soci e privacy",
     "Verificare ammissioni/recessi, consensi privacy, certificati medici in scadenza a inizio stagione."),
    ("preventivo", 12, 20, "assemblea", "Bozza bilancio preventivo e calendario eventi",
     "Preparare il preventivo dell'anno successivo e il calendario eventi da presentare al direttivo."),
]

AREA_LABELS = {
    "fiscale": "Fiscale",
    "sportiva": "Sportiva",
    "assemblea": "Assemblea",
    "organizzazione": "Organizzazione",
}


def seed_standard_deadlines(session: Session, year: int, from_date: date | None = None) -> int:
    """Crea gli adempimenti standard dell'anno (idempotente). ``from_date`` salta quelli già passati."""
    existing = {
        k for (k,) in session.query(Deadline.template_key).filter(Deadline.template_key.like(f"%:{year}"))
    }
    created = 0
    for key, month, day, area, title, desc in STANDARD_DEADLINES:
        tkey = f"{key}:{year}"
        if tkey in existing:
            continue
        if from_date and date(year, month, day) < from_date:
            continue
        session.add(
            Deadline(title=title, due_date=date(year, month, day), area=area, description=desc, template_key=tkey)
        )
        created += 1
    session.commit()
    return created


def upcoming_deadlines(session: Session, days: int = 60, include_overdue: bool = True) -> list[dict]:
    today = date.today()
    q = session.query(Deadline).filter(Deadline.status == DEADLINE_STATUS_OPEN)
    q = q.filter(Deadline.due_date <= today + timedelta(days=days))
    if not include_overdue:
        q = q.filter(Deadline.due_date >= today)
    rows = []
    for d in q.order_by(Deadline.due_date.asc()).all():
        rows.append(
            {
                "id": d.id,
                "titolo": d.title,
                "scadenza": d.due_date.isoformat(),
                "area": AREA_LABELS.get(d.area, d.area),
                "giorni": (d.due_date - today).days,
                "descrizione": d.description or "",
            }
        )
    return rows


def complete_deadline(session: Session, deadline_id: int, done: bool = True) -> None:
    d = session.get(Deadline, deadline_id)
    if not d:
        return
    d.status = DEADLINE_STATUS_DONE if done else DEADLINE_STATUS_OPEN
    d.completed_at = datetime.utcnow() if done else None
    session.commit()


# ---------------------------------------------------------------------------
# Comunicazioni
# ---------------------------------------------------------------------------

AUDIENCES = {
    "tesserati": "Tutti i tesserati",
    "certificato_in_scadenza": "Tesserati con certificato scaduto o in scadenza (30 gg)",
    "certificato_mancante": "Tesserati senza data di scadenza del certificato",
    "da_tesserare": "Richieste di tesseramento non completate",
}


def audience_recipients(session: Session, audience: str) -> list[dict]:
    if audience == "tesserati":
        rows = list_members(session, stato="tesserati")
    elif audience == "certificato_in_scadenza":
        rows = expiring_certificates(session, days=30)
    elif audience == "certificato_mancante":
        rows = missing_certificates(session)
    elif audience == "da_tesserare":
        rows = list_members(session, stato="da_tesserare")
    else:
        rows = []
    seen, out = set(), []
    for r in rows:
        email = (r.get("email") or "").strip().lower()
        if email and email not in seen:
            seen.add(email)
            out.append(r)
    return out


def personalize(body: str, recipient: dict) -> str:
    nome = (recipient.get("nome") or "").split(" ")[0]
    return (
        body.replace("{{nome}}", nome or "")
        .replace("{{scadenza_certificato}}", recipient.get("certificato_scadenza") or "")
    )


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


def dashboard_data(session: Session) -> dict:
    today = date.today()
    year = today.year
    members = session.query(Member).all()
    active = [m for m in members if m.membership_status == MEMBERSHIP_STATUS_COMPLETED]
    new_this_year = [m for m in active if m.created_at and _as_date(m.created_at).year == year]
    certs = expiring_certificates(session, days=30)
    summary = ledger_summary(session, year)
    month_start = today.replace(day=1)
    month_entries = [
        e for e in ledger_rows(session, year) if e.date >= month_start and e.kind == ENTRY_KIND_IN
    ]
    pending_online = online_payments_not_in_ledger(session, year)
    by_sport: dict[str, int] = defaultdict(int)
    for m in active:
        by_sport[m.sport_type or "Non indicata"] += 1
    return {
        "oggi": today,
        "soci_attivi": len(active),
        "soci_nuovi_anno": len(new_this_year),
        "richieste_pendenti": len(members) - len(active),
        "certificati": certs,
        "certificati_scaduti": sum(1 for c in certs if c["giorni"] < 0),
        "certificati_mancanti": len(missing_certificates(session)),
        "rendiconto": summary,
        "entrate_mese_cents": sum(e.amount_cents for e in month_entries),
        "pagamenti_online_da_registrare": len(pending_online),
        "eventi": events_overview(session, upcoming=True, limit=5),
        "scadenze": upcoming_deadlines(session, days=45),
        "per_disciplina": sorted(by_sport.items(), key=lambda kv: -kv[1]),
        "bozze": session.query(Communication).filter(Communication.sent_at.is_(None)).count(),
    }


def snapshot_for_ai(session: Session) -> dict:
    """Riassunto compatto e serializzabile dello stato dell'associazione (per prompt AI)."""
    data = dashboard_data(session)
    r = data["rendiconto"]
    return {
        "data_oggi": data["oggi"].isoformat(),
        "soci_attivi": data["soci_attivi"],
        "nuovi_soci_anno": data["soci_nuovi_anno"],
        "richieste_tesseramento_pendenti": data["richieste_pendenti"],
        "tesserati_senza_data_certificato": data["certificati_mancanti"],
        "certificati_scaduti_o_in_scadenza_30gg": [
            {"nome": c["nome"], "scadenza": c["certificato_scadenza"], "giorni": c["giorni"]} for c in data["certificati"][:30]
        ],
        "prossimi_eventi": data["eventi"],
        "adempimenti_prossimi_45gg": data["scadenze"],
        "rendiconto_anno": {
            "anno": r["year"],
            "entrate": eur(r["entrate_cents"]),
            "uscite": eur(r["uscite_cents"]),
            "saldo": eur(r["saldo_cents"]),
            "entrate_commerciali": eur(r["commerciale_entrate_cents"]),
            "movimenti_da_categorizzare": r["da_categorizzare"],
        },
        "pagamenti_online_non_registrati_in_prima_nota": data["pagamenti_online_da_registrare"],
        "soci_per_disciplina": dict(data["per_disciplina"]),
        "bozze_comunicazioni": data["bozze"],
    }


def current_settings_name() -> str:
    return settings.app_name
