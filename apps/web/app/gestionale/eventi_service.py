"""Logica del modulo Eventi: conteggi, statistiche, validazioni (senza HTTP)."""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Session

from ..models import Event, EventRegistration

MEDICAL_POLICIES = [
    ("none", "No — campo nascosto (obbligo agonistico solo se Lungo con 3 distanze)"),
    ("optional", "Facoltativo — obbligo agonistico solo per Lungo"),
    ("required", "Obbligatorio — tutti i percorsi / trail / corsa"),
]
ROUTE_MODES = [
    ("distances", "Corto / Medio / Lungo"),
    ("trail", "Trail — percorso unico"),
    ("corsa", "Corsa — percorso unico"),
]

DEFAULT_ROUTE_LABELS = {
    "corto": "Corto",
    "medio": "Medio",
    "lungo": "Lungo",
    "trail": "Trail",
    "corsa": "Corsa",
}
DEFAULT_DISCIPLINE_LABELS = {"bici": "Bici", "corsa": "Corsa"}

_KEY_RE = re.compile(r"^[a-z0-9_-]{1,40}$")

# ---------------------------------------------------------------------------
# Pagamenti
# ---------------------------------------------------------------------------

PAYMENT_FILTERS = [
    ("pagato", "Pagato"), ("da_pagare", "Da pagare"), ("meno", "Ha pagato meno"), ("verifica", "Da verificare"),
]

PAY_ONLINE = "online"  # si paga con carta iscrivendosi
PAY_LATER = "dopo"  # prima ci si segna, poi lo staff apre i pagamenti
PAYMENT_MODES = {
    PAY_ONLINE: "Si paga subito, iscrivendosi",
    PAY_LATER: "Prima ci si segna, poi si paga",
}


def euro_text(cents: int | None) -> str:
    value = int(cents or 0)
    whole, rest = divmod(abs(value), 100)
    text = f"{whole:,}".replace(",", ".") + (f",{rest:02d}" if rest else "")
    return f"{'-' if value < 0 else ''}{text} €"


def pays_later(event: Event | None) -> bool:
    return event is not None and (event.payment_mode or PAY_ONLINE) == PAY_LATER


def received_cents(reg: EventRegistration) -> int:
    """Quanto è arrivato davvero. Le iscrizioni vecchie "paid" valgono come pagate per intero."""
    if reg.paid_amount_cents is not None:
        return reg.paid_amount_cents
    return (reg.total_amount_cents or 0) if reg.payment_status == "paid" else 0


def missing_cents(reg: EventRegistration) -> int:
    if reg.payment_status == "paid":
        return 0
    return max(0, (reg.total_amount_cents or 0) - received_cents(reg))


def is_free(reg: EventRegistration) -> bool:
    """Iscrizione gratuita: nessun importo e nessun pagamento avviato."""
    return not (reg.total_amount_cents or 0) and (reg.payment_status or "") not in (
        "paid",
        "partial",
        "pending",
        "failed",
    )


def pay_state(reg: EventRegistration) -> tuple[str, str, str]:
    """(chiave, etichetta, tipo di badge)."""
    status = reg.payment_status or ""
    if status == "paid":
        return "paid", "Pagato", "ok"
    if reg.payment_claim:
        return "claimed", "Dice di aver pagato", "warn"
    if status == "partial":
        return "partial", f"Mancano {euro_text(missing_cents(reg))}", "bad"
    if is_free(reg):
        return "free", "Gratuita", "info"
    if status == "failed":
        return "failed", "Non riuscito", "bad"
    if status == "pending":
        if pays_later(reg.event):
            if reg.event.payments_open:
                return "unpaid", "Da pagare", "warn"
            return "later", "Paga più avanti", "info"
        return "pending", "In attesa", "warn"
    return "unpaid", "Da pagare", "warn"


def is_due(reg: EventRegistration) -> bool:
    return pay_state(reg)[0] not in ("paid", "free")


def registration_total(event: Event, *, lunch: bool = False, jersey: bool = False, options_cents: int = 0) -> int:
    """Importo di un'iscrizione: quota + pranzo e maglia (campi storici) + opzioni della giornata."""
    total = (event.event_price_cents or 0) + options_cents
    if event.enable_lunch_option and lunch:
        total += event.event_lunch_price_cents or 0
    if event.enable_jersey and jersey:
        total += event.jersey_price_cents or 0
    return total


def paid_clause():  # type: ignore[no-untyped-def]
    return EventRegistration.payment_status == "paid"


def due_clause():  # type: ignore[no-untyped-def]
    return and_(
        or_(EventRegistration.payment_status.is_(None), EventRegistration.payment_status != "paid"),
        EventRegistration.total_amount_cents > 0,
    )


# Stati che tengono il posto (un pagamento con carta non riuscito lo libera).
OCCUPYING = ("paid", "partial", "pending")


def _occupied_clause():  # type: ignore[no-untyped-def]
    return or_(
        EventRegistration.payment_status.in_(OCCUPYING),
        EventRegistration.total_amount_cents.is_(None),
        EventRegistration.total_amount_cents == 0,
    )


def event_counts(db: Session, event_ids: list[int]) -> dict[int, dict[str, int]]:
    """Per evento: iscritti, pagati, posti occupati (stesse regole del sito)."""
    if not event_ids:
        return {}
    rows = (
        db.query(
            EventRegistration.event_id,
            func.count(EventRegistration.id),
            func.sum(case((paid_clause(), 1), else_=0)),
            func.sum(case((_occupied_clause(), 1), else_=0)),
        )
        .filter(EventRegistration.event_id.in_(event_ids))
        .group_by(EventRegistration.event_id)
        .all()
    )
    return {
        event_id: {"total": int(total or 0), "paid": int(paid or 0), "occupied": int(occupied or 0)}
        for event_id, total, paid, occupied in rows
    }


def occupied_count(regs: list[EventRegistration]) -> int:
    return sum(1 for r in regs if r.payment_status in OCCUPYING or not (r.total_amount_cents or 0))


# ---------------------------------------------------------------------------
# Etichette di discipline e percorsi
# ---------------------------------------------------------------------------


def _load_config(raw: str | None) -> list[dict] | None:
    if not raw or not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    sports = data.get("sports") if isinstance(data, dict) else data
    if not isinstance(sports, list):
        return None
    return [s for s in sports if isinstance(s, dict)]


def activity_labels(event: Event) -> tuple[dict[str, str], dict[str, str]]:
    """(etichette discipline, etichette percorsi): dal JSON dell'evento, altrimenti quelle standard."""
    sports = _load_config(event.event_activities_config)
    if not sports:
        return dict(DEFAULT_DISCIPLINE_LABELS), dict(DEFAULT_ROUTE_LABELS)
    disciplines: dict[str, str] = {}
    routes: dict[str, str] = {}
    for sport in sports:
        key = str(sport.get("key") or "").strip().lower()
        if key:
            disciplines[key] = str(sport.get("label") or key)
        for route in sport.get("routes") or []:
            if isinstance(route, dict) and route.get("key"):
                routes[str(route["key"]).strip().lower()] = str(route.get("label") or route["key"])
    return disciplines, routes


def route_is_agonistic(event: Event, reg: EventRegistration) -> bool:
    sports = _load_config(event.event_activities_config)
    discipline = (reg.discipline or "").strip().lower()
    route = (reg.route_length or "").strip().lower()
    if sports:
        for sport in sports:
            if str(sport.get("key") or "").strip().lower() != discipline:
                continue
            for r in sport.get("routes") or []:
                if isinstance(r, dict) and str(r.get("key") or "").strip().lower() == route:
                    return bool(r.get("medical_agonistic"))
        return False
    return bool(event.enable_route_option) and (event.route_option_mode or "distances") == "distances" and route == "lungo"


def medical_needed(event: Event, reg: EventRegistration) -> bool:
    """Il certificato medico è dovuto da questo iscritto?"""
    policy = (event.medical_certificate_policy or "").strip().lower()
    if policy not in ("none", "optional", "required"):
        policy = "required" if event.require_medical_certificate else "optional"
    if policy == "required":
        return True
    return route_is_agonistic(event, reg)


# ---------------------------------------------------------------------------
# Statistiche
# ---------------------------------------------------------------------------


def registration_stats(
    event: Event, regs: list[EventRegistration], *, sensitive: bool, capacity: int | None = None
) -> dict:
    disciplines, routes = activity_labels(event)

    def counter(values: list[str | None], labels: dict[str, str] | None = None) -> list[tuple[str, int]]:
        count = Counter((v or "").strip() or "—" for v in values)
        items = [((labels or {}).get(k.lower(), k), n) for k, n in count.items()]
        return sorted(items, key=lambda it: (-it[1], it[0]))

    total = len(regs)
    paid = [r for r in regs if r.payment_status == "paid"]
    due = [r for r in regs if is_due(r)]
    jersey: dict[str, list[tuple[str, int]]] = {}
    by_gender: dict[str, Counter] = {}
    for r in regs:
        if r.jersey_size:
            by_gender.setdefault((r.jersey_gender or "—").strip() or "—", Counter())[r.jersey_size.strip()] += 1
    for gender, count in sorted(by_gender.items()):
        jersey[gender] = sorted(count.items())
    occupied = occupied_count(regs)
    stats = {
        "total": total,
        "paid": len(paid),
        "due": len(due),
        "partial": sum(1 for r in regs if r.payment_status == "partial"),
        "claimed": sum(1 for r in regs if r.payment_claim),
        "revenue_cents": sum(received_cents(r) for r in regs),
        "due_cents": sum(missing_cents(r) for r in due),
        "occupied": occupied,
        "free_seats": None if not capacity else max(0, capacity - occupied),
        "checked_in": sum(1 for r in regs if r.checked_in_at),
        "discipline": counter([r.discipline for r in regs if r.discipline], disciplines),
        "route": counter([r.route_length for r in regs if r.route_length], routes),
        "lunch": counter([r.lunch_option for r in regs if r.lunch_option]),
        "lunch_guests": sum(r.lunch_guests or 0 for r in regs),
        "jersey": jersey,
        "jersey_total": sum(1 for r in regs if r.jersey_size),
        "medical": sum(1 for r in regs if r.medical_stored_filename),
        "acsi_fci": sum(1 for r in regs if r.acsi_fci_stored_filename),
        "waiver": sum(1 for r in regs if r.waiver_stored_filename),
        "waiver_accepted": sum(1 for r in regs if r.waiver_accepted),
        "intolerances": None,
        "intolerances_count": None,
    }
    if sensitive:
        with_int = [(r.intolerances or "").strip() for r in regs if (r.intolerances or "").strip()]
        stats["intolerances_count"] = len(with_int)
        stats["intolerances"] = sorted(Counter(t.lower() for t in with_int).items(), key=lambda it: (-it[1], it[0]))
    return stats


# ---------------------------------------------------------------------------
# Validazioni
# ---------------------------------------------------------------------------


def validate_activities_json(raw: str | None) -> str | None:
    """Messaggio d'errore leggibile se il JSON sport/percorsi non è valido, altrimenti None."""
    if not raw or not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except ValueError as exc:
        pos = f" (riga {exc.lineno}, colonna {exc.colno})" if hasattr(exc, "lineno") else ""
        return f"Il JSON di sport e percorsi non è valido{pos}: {getattr(exc, 'msg', exc)}."
    sports = data.get("sports") if isinstance(data, dict) else data
    if not isinstance(sports, list) or not sports:
        return 'Il JSON deve contenere l\'elenco "sports" con almeno uno sport.'
    seen_sports: set[str] = set()
    for index, sport in enumerate(sports, start=1):
        if not isinstance(sport, dict):
            return f"Sport n. {index}: deve essere un oggetto con key, label e routes."
        key = str(sport.get("key") or "").strip().lower()
        label = str(sport.get("label") or "").strip()
        if not _KEY_RE.match(key):
            return f"Sport n. {index}: la chiave deve avere solo lettere minuscole, numeri e trattini (max 40)."
        if not label:
            return f'Sport "{key}": manca la label (il nome mostrato).'
        if key in seen_sports:
            return f'Sport "{key}" ripetuto: le chiavi devono essere diverse.'
        seen_sports.add(key)
        routes = sport.get("routes")
        if not isinstance(routes, list) or not routes:
            return f'Sport "{key}": serve almeno un percorso in "routes".'
        seen_routes: set[str] = set()
        for r_index, route in enumerate(routes, start=1):
            if not isinstance(route, dict):
                return f'Sport "{key}", percorso n. {r_index}: deve essere un oggetto con key e label.'
            r_key = str(route.get("key") or "").strip().lower()
            if not _KEY_RE.match(r_key):
                return f'Sport "{key}", percorso n. {r_index}: chiave non valida (solo minuscole, numeri, trattini).'
            if not str(route.get("label") or "").strip():
                return f'Percorso "{r_key}": manca la label.'
            if r_key in seen_routes:
                return f'Sport "{key}": percorso "{r_key}" ripetuto.'
            seen_routes.add(r_key)
    # Conferma finale con lo stesso parser usato dalla pagina pubblica (import qui: evita giri circolari).
    from .. import main as site

    probe = SimpleNamespace(id=None, event_activities_config=raw)
    if site.parse_event_activities_config(probe) is None:  # type: ignore[arg-type]
        return "Il JSON di sport e percorsi non viene riconosciuto dal modulo di iscrizione."
    return None


def validate_gpx_lines(raw: str | None) -> str | None:
    for number, line in enumerate((raw or "").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            return f"GPX, riga {number}: usa il formato chiave|URL|etichetta."
    return None


def unsafe_url(value: str | None) -> bool:
    return (value or "").strip().lower().startswith(("javascript:", "data:", "vbscript:"))


def normalize_time(raw: str | None) -> str | None:
    """"8" -> "08:00", "8.30" -> "08:30". ValueError se non è un orario."""
    text = (raw or "").strip().replace(".", ":").replace(",", ":")
    if not text:
        return None
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?", text)
    if not match or int(match.group(1)) > 23 or int(match.group(2) or 0) > 59:
        raise ValueError("Orario non valido: scrivi ad esempio 08:30.")
    return f"{int(match.group(1)):02d}:{match.group(2) or '00'}"


def add_years(value: date, years: int) -> date:
    try:
        return value.replace(year=value.year + years)
    except ValueError:  # 29 febbraio
        return value.replace(year=value.year + years, day=28)


def next_bib_number(regs: list[EventRegistration]) -> int:
    numbers = [int(r.bib_number) for r in regs if (r.bib_number or "").strip().isdigit()]
    return (max(numbers) if numbers else 0) + 1


def uploads_dir() -> Path:
    from .. import main as site

    return Path(site.UPLOADS_DIR)


def stored_file(reg: EventRegistration, kind: str) -> tuple[str | None, str | None, str | None]:
    """(nome su disco, nome originale, content type) per medical | acsi_fci | waiver."""
    if kind == "medical":
        return reg.medical_stored_filename, reg.medical_original_name, reg.medical_content_type
    if kind == "acsi_fci":
        return reg.acsi_fci_stored_filename, reg.acsi_fci_original_name, reg.acsi_fci_content_type
    return reg.waiver_stored_filename, reg.waiver_original_name, reg.waiver_content_type


def remove_files(reg: EventRegistration) -> None:
    """Cancella dal disco i documenti dell'iscrizione (errori ignorati)."""
    base = uploads_dir().resolve()
    for kind in ("medical", "acsi_fci", "waiver"):
        stored = stored_file(reg, kind)[0]
        if not stored:
            continue
        try:
            path = (base / stored).resolve()
            if path.is_relative_to(base) and path.is_file():
                path.unlink()
        except OSError:
            pass
