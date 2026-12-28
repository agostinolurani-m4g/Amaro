"""Logica della contabilità: valori iniziali, filtri, saldi, sincronizzazione, import, rendiconto.

Tutto lavora su una sessione già filtrata sulla società attiva (nessun HTTP qui).
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import Query, Session, joinedload

from ..config import settings
from ..models import EventRegistration, Member, MembershipPayment
from .core import BASE_DIR, parse_date, parse_euro
from .eventi_pagamenti import ledger_ref
from .models_contabilita import AccountingCategory, LedgerAccount, LedgerEntry
from .models_eventi import RegistrationPayment

KINDS = {"entrata": "Entrata", "uscita": "Uscita"}
ACCOUNT_KINDS = {"cassa": "Cassa contanti", "banca": "Banca", "online": "Incassi online"}
PAYMENT_METHODS = ["contanti", "bonifico", "carta", "POS", "online", "altro"]
SECTIONS = {
    "A": "Attività di interesse generale",
    "B": "Attività diverse",
    "C": "Raccolta fondi",
    "D": "Attività finanziarie e patrimoniali",
    "E": "Supporto generale",
}

# (nome, tipo, sezione, system_key)
DEFAULT_CATEGORIES: list[tuple[str, str, str, str | None]] = [
    ("Quote associative", "entrata", "A", "quote_associative"),
    ("Iscrizioni a eventi e gare", "entrata", "A", "iscrizioni_eventi"),
    ("Contributi pubblici", "entrata", "A", None),
    ("Erogazioni liberali", "entrata", "A", None),
    ("Sponsorizzazioni", "entrata", "B", None),
    ("5 per mille", "entrata", "A", None),
    ("Raccolte fondi", "entrata", "C", None),
    ("Interessi attivi", "entrata", "D", None),
    ("Da classificare (entrate)", "entrata", "A", "da_classificare"),
    ("Tesseramenti ed affiliazione ente", "uscita", "A", None),
    ("Materiale sportivo e attrezzature", "uscita", "A", None),
    ("Organizzazione eventi e gare", "uscita", "A", None),
    ("Premi e rimborsi", "uscita", "A", None),
    ("Assicurazioni", "uscita", "A", None),
    ("Servizi per attività diverse", "uscita", "B", None),
    ("Servizi generali (commercialista, sito)", "uscita", "E", None),
    ("Affitti e utenze", "uscita", "E", None),
    ("Spese bancarie", "uscita", "D", None),
    ("Imposte e tasse", "uscita", "E", None),
    ("Da classificare (uscite)", "uscita", "E", "da_classificare"),
]
DEFAULT_ACCOUNTS = [("Cassa", "cassa"), ("Banca", "banca"), ("Pagamenti online", "online")]


# ---------------------------------------------------------------------------
# Valori iniziali
# ---------------------------------------------------------------------------


def ensure_defaults(db: Session) -> None:
    """Crea conti e categorie di base se la società non ne ha (una volta sola)."""
    changed = False
    if db.query(LedgerAccount.id).first() is None:
        for pos, (name, kind) in enumerate(DEFAULT_ACCOUNTS):
            db.add(LedgerAccount(name=name, kind=kind, position=pos))
        changed = True
    if db.query(AccountingCategory.id).first() is None:
        for pos, (name, kind, section, key) in enumerate(DEFAULT_CATEGORIES):
            db.add(
                AccountingCategory(name=name, kind=kind, section=section, system_key=key, position=pos)
            )
        changed = True
    if changed:
        db.commit()


def system_category(db: Session, key: str, kind: str = "entrata") -> AccountingCategory:
    query = db.query(AccountingCategory).filter(AccountingCategory.system_key == key)
    cat = query.filter(AccountingCategory.kind == kind).first() or query.first()
    if cat is None:
        # società con categorie personalizzate: la voce di sistema viene ricreata
        names = {
            "quote_associative": "Quote associative",
            "iscrizioni_eventi": "Iscrizioni a eventi e gare",
            "da_classificare": "Da classificare",
        }
        cat = AccountingCategory(
            name=names.get(key, key), kind=kind, section="A" if kind == "entrata" else "E",
            system_key=key, position=999,
        )
        db.add(cat)
        db.flush()
    return cat


# Metodo di incasso di un evento -> (tipo di conto, metodo in prima nota)
_EVENT_METHOD_ACCOUNT = {
    "nexi": ("online", "online"),
    "paypal": ("online", "online"),
    "satispay": ("online", "online"),
    "bonifico": ("banca", "bonifico"),
    "contanti": ("cassa", "contanti"),
    "pos": ("banca", "POS"),
    "altro": ("online", "altro"),
}


def account_of_kind(db: Session, kind: str) -> LedgerAccount:
    """Conto attivo del tipo richiesto (cassa, banca); se manca, quello degli incassi online."""
    acc = (
        db.query(LedgerAccount)
        .filter(LedgerAccount.kind == kind, LedgerAccount.is_active.is_(True))
        .order_by(LedgerAccount.position, LedgerAccount.id)
        .first()
    )
    return acc or online_account(db)


def online_account(db: Session) -> LedgerAccount:
    accounts = db.query(LedgerAccount).order_by(LedgerAccount.position, LedgerAccount.id).all()
    for acc in accounts:
        if acc.kind == "online" and acc.is_active:
            return acc
    for acc in accounts:
        if acc.is_active:
            return acc
    acc = LedgerAccount(name="Pagamenti online", kind="online", position=99)
    db.add(acc)
    db.flush()
    return acc


# ---------------------------------------------------------------------------
# Filtri e totali
# ---------------------------------------------------------------------------


@dataclass
class Filters:
    year: int | None = None
    month: int | None = None
    account_id: int | None = None
    category_id: int | None = None
    kind: str | None = None
    q: str = ""
    unclassified: bool = False

    def params(self) -> dict[str, str]:
        out = {
            "anno": str(self.year) if self.year else "tutti",
            "mese": str(self.month or ""),
            "conto": str(self.account_id or ""),
            "categoria": str(self.category_id or ""),
            "tipo": self.kind or "",
            "q": self.q,
            "da_classificare": "1" if self.unclassified else "",
        }
        return {k: v for k, v in out.items() if v}


def _int(raw: object) -> int | None:
    try:
        return int(str(raw).strip()) if str(raw or "").strip() else None
    except ValueError:
        return None


def filters_from_query(params, default_year: int | None = None) -> Filters:  # type: ignore[no-untyped-def]
    raw_year = str(params.get("anno") or "").strip()
    if raw_year == "tutti":
        year = None
    else:
        year = _int(raw_year) or default_year or date.today().year
    month = _int(params.get("mese"))
    kind = params.get("tipo") if params.get("tipo") in KINDS else None
    return Filters(
        year=year,
        month=month if month and 1 <= month <= 12 else None,
        account_id=_int(params.get("conto")),
        category_id=_int(params.get("categoria")),
        kind=kind,
        q=str(params.get("q") or "").strip(),
        unclassified=str(params.get("da_classificare") or "") == "1",
    )


def entries_query(db: Session, f: Filters) -> Query:
    query = db.query(LedgerEntry).options(
        joinedload(LedgerEntry.category), joinedload(LedgerEntry.account)
    )
    if f.year:
        if f.month:
            start = date(f.year, f.month, 1)
            end = date(f.year + (f.month == 12), f.month % 12 + 1, 1)
        else:
            start, end = date(f.year, 1, 1), date(f.year + 1, 1, 1)
        query = query.filter(LedgerEntry.date >= start, LedgerEntry.date < end)
    if f.account_id:
        query = query.filter(LedgerEntry.account_id == f.account_id)
    if f.category_id:
        query = query.filter(LedgerEntry.category_id == f.category_id)
    if f.kind:
        query = query.filter(LedgerEntry.kind == f.kind)
    if f.q:
        like = f"%{f.q}%"
        query = query.filter(
            LedgerEntry.description.ilike(like)
            | LedgerEntry.counterparty.ilike(like)
            | LedgerEntry.document_ref.ilike(like)
        )
    if f.unclassified:
        ids = [
            c.id
            for c in db.query(AccountingCategory.id).filter(
                AccountingCategory.system_key == "da_classificare"
            )
        ]
        query = query.filter(LedgerEntry.category_id.in_(ids or [0]))
    return query.order_by(LedgerEntry.date.desc(), LedgerEntry.id.desc())


def totals(query: Query) -> dict[str, int]:
    rows = (
        query.order_by(None)
        .with_entities(LedgerEntry.kind, func.coalesce(func.sum(LedgerEntry.amount_cents), 0))
        .group_by(LedgerEntry.kind)
        .all()
    )
    sums = {kind: int(total) for kind, total in rows}
    income, expense = sums.get("entrata", 0), sums.get("uscita", 0)
    return {"income_cents": income, "expense_cents": expense, "balance_cents": income - expense}


def _signed_sum(db: Session, account_id: int, before: date | None = None) -> int:
    query = db.query(LedgerEntry.kind, func.coalesce(func.sum(LedgerEntry.amount_cents), 0)).filter(
        LedgerEntry.account_id == account_id
    )
    if before:
        query = query.filter(LedgerEntry.date < before)
    sums = {k: int(v) for k, v in query.group_by(LedgerEntry.kind).all()}
    return sums.get("entrata", 0) - sums.get("uscita", 0)


def account_balances(db: Session, before: date | None = None) -> list[tuple[LedgerAccount, int]]:
    """Saldo per conto: saldo iniziale + movimenti (fino a `before` escluso, se dato)."""
    accounts = db.query(LedgerAccount).order_by(LedgerAccount.position, LedgerAccount.id).all()
    return [(a, a.opening_balance_cents + _signed_sum(db, a.id, before)) for a in accounts]


def dashboard_summary(db: Session, year: int) -> dict[str, int]:
    t = totals(entries_query(db, Filters(year=year)))
    return {"year": year, **t}


# ---------------------------------------------------------------------------
# Validazione movimento
# ---------------------------------------------------------------------------


def validate_entry_form(db: Session, form) -> tuple[dict, list[str]]:  # type: ignore[no-untyped-def]
    """Legge e valida il form di un movimento. Ritorna (valori, errori)."""
    errors: list[str] = []
    values: dict = {}

    kind = str(form.get("kind") or "")
    if kind not in KINDS:
        errors.append("Scegli se è un'entrata o un'uscita.")
    values["kind"] = kind

    try:
        entry_date = parse_date(form.get("date"))
        if entry_date is None:
            errors.append("La data è obbligatoria.")
        values["date"] = entry_date
    except ValueError as exc:
        errors.append(str(exc))
        values["date"] = None

    try:
        amount = parse_euro(form.get("amount"), allow_zero=False)
        if amount is None:
            errors.append("L'importo è obbligatorio.")
        values["amount_cents"] = amount
    except ValueError as exc:
        errors.append(str(exc))
        values["amount_cents"] = None

    category = db.get(AccountingCategory, _int(form.get("category_id")) or 0)
    if category is None:
        errors.append("Scegli una categoria.")
    elif kind in KINDS and category.kind != kind:
        errors.append("La categoria non corrisponde al tipo di movimento (entrata/uscita).")
    values["category_id"] = category.id if category else None

    account = db.get(LedgerAccount, _int(form.get("account_id")) or 0)
    if account is None:
        errors.append("Scegli un conto.")
    values["account_id"] = account.id if account else None

    def text(name: str, size: int) -> str | None:
        return (str(form.get(name) or "").strip()[:size]) or None

    values["description"] = text("description", 300)
    values["counterparty"] = text("counterparty", 200)
    method = text("payment_method", 20)
    values["payment_method"] = method if method in PAYMENT_METHODS else None
    values["document_ref"] = text("document_ref", 80)
    values["notes"] = text("notes", 4000)

    member_id = _int(form.get("member_id"))
    if member_id and db.get(Member, member_id) is None:
        errors.append("Socio non trovato.")
        member_id = None
    values["member_id"] = member_id
    event_id = _int(form.get("event_id"))
    if event_id:
        from ..models import Event

        if db.get(Event, event_id) is None:
            errors.append("Evento non trovato.")
            event_id = None
    values["event_id"] = event_id
    return values, errors


# ---------------------------------------------------------------------------
# Sincronizzazione pagamenti online
# ---------------------------------------------------------------------------


def _to_date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.today()


def sync_online_payments(db: Session, created_by: str | None = None) -> dict[str, int]:
    """Crea un movimento per ogni pagamento online riuscito non ancora in prima nota."""
    ensure_defaults(db)
    cat_quote = system_category(db, "quote_associative")
    cat_events = system_category(db, "iscrizioni_eventi")
    account = online_account(db)
    existing = {
        (src, ref)
        for src, ref in db.query(LedgerEntry.source, LedgerEntry.source_ref).filter(
            LedgerEntry.source.in_(("tesseramento_online", "evento_online"))
        )
    }
    created = {"quote": 0, "iscrizioni": 0}

    payments = db.query(MembershipPayment).filter(MembershipPayment.status == "paid").all()
    members = {m.id: m for m in db.query(Member).filter(Member.id.in_([p.member_id for p in payments if p.member_id]))} if payments else {}
    for pay in payments:
        if ("tesseramento_online", f"mp:{pay.id}") in existing or not pay.amount_cents or pay.amount_cents <= 0:
            continue
        member = members.get(pay.member_id)
        db.add(
            LedgerEntry(
                date=_to_date(pay.paid_at or pay.created_at),
                kind="entrata",
                amount_cents=pay.amount_cents,
                category_id=cat_quote.id,
                account_id=account.id,
                description=f"Quota associativa – {pay.sport_type}",
                counterparty=(member.name if member else None) or pay.email,
                member_id=member.id if member else None,
                payment_method="online",
                document_ref=pay.reference,
                source="tesseramento_online",
                source_ref=f"mp:{pay.id}",
                created_by_label=created_by,
            )
        )
        created["quote"] += 1

    # Eventi: una riga per ogni incasso confermato (carta, PayPal, contanti…) sul conto giusto.
    rows = (
        db.query(RegistrationPayment, EventRegistration)
        .join(EventRegistration, EventRegistration.id == RegistrationPayment.registration_id)
        .options(joinedload(EventRegistration.event))
        .filter(RegistrationPayment.status == "confermato", RegistrationPayment.amount_cents > 0)
        .all()
    )
    incassi = [
        (ledger_ref(row), reg, row.amount_cents, row.method, row.confirmed_at or row.created_at, row.reference)
        for row, reg in rows
    ]
    # Iscrizioni segnate pagate prima che esistessero le righe di incasso.
    with_rows = {reg.id for _, reg in rows}
    old = (
        db.query(EventRegistration)
        .options(joinedload(EventRegistration.event))
        .filter(EventRegistration.payment_status == "paid", EventRegistration.total_amount_cents > 0)
        .all()
    )
    incassi += [
        (f"er:{reg.id}", reg, reg.total_amount_cents, "nexi",
         reg.created_at or (reg.event.date if reg.event else None), reg.payment_reference)
        for reg in old
        if reg.id not in with_rows
    ]
    for ref, reg, amount, method, when, document in incassi:
        if ("evento_online", ref) in existing:
            continue
        name = " ".join(p for p in (reg.first_name, reg.last_name) if p) or reg.email
        title = reg.event.title if reg.event else "evento"
        kind, label = _EVENT_METHOD_ACCOUNT.get(method, ("online", "online"))
        db.add(
            LedgerEntry(
                date=_to_date(when),
                kind="entrata",
                amount_cents=amount,
                category_id=cat_events.id,
                account_id=account_of_kind(db, kind).id,
                description=f"Iscrizione {title} – {name}"[:300],
                counterparty=name,
                event_id=reg.event_id,
                payment_method=label,
                document_ref=document,
                source="evento_online",
                source_ref=ref,
                created_by_label=created_by,
            )
        )
        created["iscrizioni"] += 1
    db.commit()
    return created


# ---------------------------------------------------------------------------
# Import estratto conto (CSV)
# ---------------------------------------------------------------------------


def _first(row: dict[str, str], names: tuple[str, ...]) -> str:
    for name in names:
        if row.get(name):
            return row[name]
    return ""


def parse_statement(rows: list[dict[str, str]]) -> tuple[list[dict], list[str]]:
    """Righe CSV -> (movimenti validi, errori). Importo con segno in centesimi."""
    valid: list[dict] = []
    errors: list[str] = []
    for index, row in enumerate(rows, start=2):  # riga 1 = intestazione
        if not any(row.values()):
            continue
        try:
            when = parse_date(_first(row, ("data", "data operazione", "data contabile", "data valuta")))
            if when is None:
                raise ValueError("data mancante")
            amount_raw = _first(row, ("importo", "ammontare"))
            if amount_raw:
                cents = parse_euro(amount_raw, allow_negative=True)
            else:
                avere = parse_euro(_first(row, ("entrate", "avere", "accrediti")), allow_negative=True) or 0
                dare = parse_euro(_first(row, ("uscite", "dare", "addebiti")), allow_negative=True) or 0
                cents = abs(avere) - abs(dare)
            if not cents:
                raise ValueError("importo mancante o zero")
        except ValueError as exc:
            errors.append(f"Riga {index}: {exc}")
            continue
        valid.append(
            {
                "date": when.isoformat(),
                "amount_cents": cents,
                "description": _first(row, ("descrizione", "causale", "descrizione operazione"))[:300],
                "counterparty": _first(row, ("controparte", "beneficiario", "ordinante"))[:200],
            }
        )
    return valid, errors


def _pending_dir() -> Path:
    path = (BASE_DIR / settings.uploads_path).resolve() / "import-tmp"
    path.mkdir(parents=True, exist_ok=True)
    return path


_TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")


def save_pending_import(org_id: int, rows: list[dict], errors: list[str]) -> str:
    folder = _pending_dir()
    now = time.time()
    for old in folder.glob("*.json"):  # pulizia file vecchi (> 2 giorni)
        try:
            if now - old.stat().st_mtime > 172800:
                old.unlink()
        except OSError:
            pass
    token = secrets.token_hex(16)
    (folder / f"{token}.json").write_text(
        json.dumps({"org_id": org_id, "rows": rows, "errors": errors}), encoding="utf-8"
    )
    return token


def load_pending_import(org_id: int, token: str) -> dict | None:
    if not _TOKEN_RE.match(token or ""):
        return None
    path = _pending_dir() / f"{token}.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if data.get("org_id") == org_id else None


def delete_pending_import(token: str) -> None:
    if _TOKEN_RE.match(token or ""):
        (_pending_dir() / f"{token}.json").unlink(missing_ok=True)


def row_hash(row: dict) -> str:
    raw = f"{row['date']}|{row['amount_cents']}|{(row.get('description') or '').strip().lower()}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def mark_duplicates(db: Session, rows: list[dict]) -> list[dict]:
    """Aggiunge `ref` (hash + progressivo) e `duplicate` (già importata) a ogni riga."""
    seen: dict[str, int] = {}
    existing = {
        ref for (ref,) in db.query(LedgerEntry.source_ref).filter(LedgerEntry.source == "import_csv")
    }
    for row in rows:
        base = row_hash(row)
        seen[base] = seen.get(base, 0) + 1
        row["ref"] = f"{base}-{seen[base]}"
        row["duplicate"] = row["ref"] in existing
    return rows


def import_statement(db: Session, rows: list[dict], account_id: int, created_by: str | None = None) -> tuple[int, int]:
    """Crea i movimenti (categoria "Da classificare"). Ritorna (creati, già presenti)."""
    ensure_defaults(db)
    mark_duplicates(db, rows)
    cat = {
        "entrata": system_category(db, "da_classificare", "entrata"),
        "uscita": system_category(db, "da_classificare", "uscita"),
    }
    created = skipped = 0
    for row in rows:
        if row["duplicate"]:
            skipped += 1
            continue
        cents = int(row["amount_cents"])
        kind = "entrata" if cents > 0 else "uscita"
        db.add(
            LedgerEntry(
                date=date.fromisoformat(row["date"]),
                kind=kind,
                amount_cents=abs(cents),
                category_id=cat[kind].id,
                account_id=account_id,
                description=row.get("description") or None,
                counterparty=row.get("counterparty") or None,
                payment_method="bonifico",
                source="import_csv",
                source_ref=row["ref"],
                created_by_label=created_by,
            )
        )
        created += 1
    db.commit()
    return created, skipped


# ---------------------------------------------------------------------------
# Ricevute
# ---------------------------------------------------------------------------


def assign_receipt_number(db: Session, entry: LedgerEntry) -> None:
    """Assegna il numero di ricevuta alla prima stampa (progressivo per anno); poi resta."""
    if entry.receipt_number:
        return
    year = entry.date.year
    last = (
        db.query(func.max(LedgerEntry.receipt_number))
        .filter(LedgerEntry.receipt_year == year)
        .scalar()
    )
    entry.receipt_year = year
    entry.receipt_number = (last or 0) + 1
    db.commit()


# ---------------------------------------------------------------------------
# Rendiconto per cassa
# ---------------------------------------------------------------------------


@dataclass
class SectionReport:
    letter: str
    title: str
    income: list[dict] = field(default_factory=list)  # {name, cents, prev_cents}
    expense: list[dict] = field(default_factory=list)
    income_cents: int = 0
    expense_cents: int = 0
    prev_income_cents: int = 0
    prev_expense_cents: int = 0

    @property
    def balance_cents(self) -> int:
        return self.income_cents - self.expense_cents

    @property
    def prev_balance_cents(self) -> int:
        return self.prev_income_cents - self.prev_expense_cents


def _by_category(db: Session, year: int) -> dict[int, int]:
    rows = (
        db.query(LedgerEntry.category_id, func.sum(LedgerEntry.amount_cents))
        .filter(LedgerEntry.date >= date(year, 1, 1), LedgerEntry.date < date(year + 1, 1, 1))
        .group_by(LedgerEntry.category_id)
        .all()
    )
    return {cid: int(total or 0) for cid, total in rows}


def build_rendiconto(db: Session, year: int) -> dict:
    cur = _by_category(db, year)
    prev = _by_category(db, year - 1)
    categories = db.query(AccountingCategory).order_by(
        AccountingCategory.position, AccountingCategory.id
    ).all()
    sections = {letter: SectionReport(letter, title) for letter, title in SECTIONS.items()}
    for cat in categories:
        cents, prev_cents = cur.get(cat.id, 0), prev.get(cat.id, 0)
        if not cents and not prev_cents:
            continue
        sec = sections.get(cat.section) or sections["E"]
        line = {"name": cat.name, "cents": cents, "prev_cents": prev_cents}
        if cat.kind == "entrata":
            sec.income.append(line)
            sec.income_cents += cents
            sec.prev_income_cents += prev_cents
        else:
            sec.expense.append(line)
            sec.expense_cents += cents
            sec.prev_expense_cents += prev_cents
    ordered = list(sections.values())
    total_income = sum(s.income_cents for s in ordered)
    total_expense = sum(s.expense_cents for s in ordered)
    prev_income = sum(s.prev_income_cents for s in ordered)
    prev_expense = sum(s.prev_expense_cents for s in ordered)

    start = date(year, 1, 1)
    end = date(year + 1, 1, 1)
    opening = {a.id: (a, bal) for a, bal in account_balances(db, before=start)}
    closing = {a.id: bal for a, bal in account_balances(db, before=end)}
    cash = [(a, bal, closing[a.id]) for a, bal in opening.values()]
    return {
        "year": year,
        "sections": ordered,
        "income_cents": total_income,
        "expense_cents": total_expense,
        "balance_cents": total_income - total_expense,
        "prev_income_cents": prev_income,
        "prev_expense_cents": prev_expense,
        "prev_balance_cents": prev_income - prev_expense,
        "has_prev": bool(prev),
        "cash": cash,
        "cash_open_cents": sum(c[1] for c in cash),
        "cash_close_cents": sum(c[2] for c in cash),
    }


def years_available(db: Session) -> list[int]:
    this = date.today().year
    years = {this}
    first = db.query(func.min(LedgerEntry.date)).scalar()
    last = db.query(func.max(LedgerEntry.date)).scalar()
    if first and last:
        years.update(range(first.year, max(last.year, this) + 1))
    return sorted(years, reverse=True)
