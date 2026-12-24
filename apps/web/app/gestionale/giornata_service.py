"""Logica della Giornata evento (senza HTTP): opzioni d'iscrizione, postazioni, ordini cibo.

Usata sia dal gestionale (configurazione, scanner, cassa) sia dal sito pubblico (modulo
d'iscrizione, pass, ordini online). Le query passano dal filtro società automatico
(`tenancy.py`) quando girano dentro una richiesta.
"""
from __future__ import annotations

import re
import secrets
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import Event, EventRegistration
from . import eventi_service as ev
from .models_eventi import EventPhoto, RegistrationPayment
from .models_giornata import (
    EventOptionChoice,
    EventOptionGroup,
    EventOrder,
    EventOrderItem,
    EventProduct,
    EventStation,
    RegistrationChoice,
    StationMark,
)

SHORT_CODE_ALPHABET = "ACDEFGHJKLMNPQRTUVWXY34679"  # niente 0/O, 1/I, 2/Z, 5/S, 8/B
MAX_CART_QTY = 30  # pezzi per prodotto in un ordine
PENDING_ORDER_TTL = timedelta(hours=2)  # un ordine online non pagato non tiene più la scorta


class GiornataError(Exception):
    """Errore da mostrare così com'è all'utente (staff o pubblico)."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_token() -> str:
    return secrets.token_urlsafe(18)


def ensure_pass_token(reg: EventRegistration) -> str:
    if not reg.pass_token:
        reg.pass_token = new_token()
    return reg.pass_token


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def to_rome(value: datetime | None) -> datetime | None:
    """Ora italiana (CET/CEST, regola UE) senza dipendere dal database dei fusi del server.

    Su Render il server è in UTC e `tzdata` non c'è: `astimezone()` darebbe l'ora UTC.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    value = value.astimezone(timezone.utc)

    def last_sunday(month: int) -> datetime:
        d = datetime(value.year, month, 31, 1, tzinfo=timezone.utc)
        return d - timedelta(days=(d.weekday() + 1) % 7)

    dst = last_sunday(3) <= value < last_sunday(10)
    local = value + timedelta(hours=2 if dst else 1)
    return local.replace(tzinfo=None)


def rome_hm(value: datetime | None) -> str:
    local = to_rome(value)
    return local.strftime("%H:%M") if local else ""


def euro(cents: int | None) -> str:
    value = (cents or 0) / 100
    text = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"€ {text}"


# ---------------------------------------------------------------------------
# Opzioni d'iscrizione
# ---------------------------------------------------------------------------


@dataclass
class Selection:
    group: EventOptionGroup
    choice: EventOptionChoice
    quantity: int = 1

    @property
    def total_cents(self) -> int:
        return (self.choice.price_cents or 0) * self.quantity


def option_groups(db: Session, event_id: int, public_only: bool = False) -> list[EventOptionGroup]:
    q = db.query(EventOptionGroup).filter(EventOptionGroup.event_id == event_id)
    if public_only:
        q = q.filter(EventOptionGroup.public.is_(True))
    return q.order_by(EventOptionGroup.position, EventOptionGroup.id).all()


def has_options(db: Session, event_id: int, public_only: bool = True) -> bool:
    q = db.query(EventOptionGroup.id).filter(EventOptionGroup.event_id == event_id)
    if public_only:
        q = q.filter(EventOptionGroup.public.is_(True))
    return q.first() is not None


def choice_usage(db: Session, choice_ids: Iterable[int], exclude_registration_id: int | None = None) -> dict[int, int]:
    """Quantità già prese per ogni scelta (escluse le iscrizioni col pagamento fallito)."""
    ids = list({int(i) for i in choice_ids})
    if not ids:
        return {}
    q = (
        db.query(RegistrationChoice.choice_id, func.coalesce(func.sum(RegistrationChoice.quantity), 0))
        .join(EventRegistration, EventRegistration.id == RegistrationChoice.registration_id)
        .filter(RegistrationChoice.choice_id.in_(ids))
        .filter(
            (EventRegistration.payment_status.is_(None)) | (EventRegistration.payment_status != "failed")
        )
    )
    if exclude_registration_id:
        q = q.filter(RegistrationChoice.registration_id != exclude_registration_id)
    return {cid: int(total) for cid, total in q.group_by(RegistrationChoice.choice_id).all()}


def choices_left(db: Session, groups: list[EventOptionGroup]) -> dict[int, int | None]:
    """Posti rimasti per scelta (None = illimitati). Per il modulo pubblico."""
    capped = [c for g in groups for c in g.choices if c.capacity is not None]
    used = choice_usage(db, [c.id for c in capped])
    left: dict[int, int | None] = {c.id: None for g in groups for c in g.choices}
    for c in capped:
        left[c.id] = max(0, (c.capacity or 0) - used.get(c.id, 0))
    return left


def _form_values(form: Mapping[str, Any], name: str) -> list[str]:
    getlist = getattr(form, "getlist", None)
    if callable(getlist):
        return [str(v) for v in getlist(name) if str(v).strip()]
    value = form.get(name)
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if str(v).strip()]
    return [str(value)] if str(value).strip() else []


def parse_form_choices(
    db: Session,
    groups: list[EventOptionGroup],
    form: Mapping[str, Any],
    exclude_registration_id: int | None = None,
    enforce_required: bool = True,
) -> tuple[list[Selection], list[str]]:
    """Legge le scelte dal modulo.

    Nomi dei campi: `opt_<group_id>` (single: un id scelta; multi: più valori) e
    `qty_<choice_id>` (kind=qty: numero da 0 a max_qty).
    """
    selections: list[Selection] = []
    errors: list[str] = []
    for group in groups:
        active = {c.id: c for c in group.choices if c.active}
        picked: list[Selection] = []
        if group.kind == "qty":
            for choice in active.values():
                qty = _as_int(form.get(f"qty_{choice.id}"), 0)
                if qty < 0 or qty > max(1, group.max_qty or 1):
                    errors.append(f"{group.label}: quantità non valida per {choice.label}.")
                    continue
                if qty:
                    picked.append(Selection(group, choice, qty))
        else:
            raw = _form_values(form, f"opt_{group.id}")
            if group.kind == "single" and len(raw) > 1:
                raw = raw[:1]
            for value in raw:
                choice = active.get(_as_int(value, -1))
                if choice is None:
                    errors.append(f"{group.label}: scelta non valida.")
                    continue
                if all(s.choice.id != choice.id for s in picked):
                    picked.append(Selection(group, choice, 1))
        if enforce_required and group.required and not picked:
            errors.append(f"{group.label}: scelta obbligatoria.")
        selections.extend(picked)

    capped = [s for s in selections if s.choice.capacity is not None]
    if capped:
        used = choice_usage(db, [s.choice.id for s in capped], exclude_registration_id)
        for s in capped:
            left = (s.choice.capacity or 0) - used.get(s.choice.id, 0)
            if s.quantity > left:
                if left <= 0:
                    errors.append(f"{s.group.label}: «{s.choice.label}» è esaurito.")
                else:
                    errors.append(f"{s.group.label}: per «{s.choice.label}» restano solo {left} posti.")
    return selections, errors


def selections_total(selections: Iterable[Selection]) -> int:
    return sum(s.total_cents for s in selections)


def selections_require_medical(selections: Iterable[Selection]) -> bool:
    return any(s.choice.requires_medical for s in selections)


def save_choices(db: Session, reg: EventRegistration, selections: Iterable[Selection]) -> None:
    """Sostituisce le scelte dell'iscrizione con quelle date."""
    if reg.id is None:
        db.flush()
    db.query(RegistrationChoice).filter(RegistrationChoice.registration_id == reg.id).delete(
        synchronize_session=False
    )
    for s in selections:
        db.add(
            RegistrationChoice(
                registration_id=reg.id,
                group_id=s.group.id,
                choice_id=s.choice.id,
                quantity=s.quantity,
                unit_price_cents=s.choice.price_cents or 0,
            )
        )
    db.flush()


def registration_choices(db: Session, registration_ids: Iterable[int]) -> dict[int, list[RegistrationChoice]]:
    ids = list({int(i) for i in registration_ids})
    out: dict[int, list[RegistrationChoice]] = defaultdict(list)
    if not ids:
        return out
    rows = (
        db.query(RegistrationChoice)
        .filter(RegistrationChoice.registration_id.in_(ids))
        .join(EventOptionGroup, EventOptionGroup.id == RegistrationChoice.group_id)
        .join(EventOptionChoice, EventOptionChoice.id == RegistrationChoice.choice_id)
        .order_by(EventOptionGroup.position, EventOptionGroup.id, EventOptionChoice.position, EventOptionChoice.id)
        .all()
    )
    for row in rows:
        out[row.registration_id].append(row)
    return out


def choice_badges(choices: Iterable[RegistrationChoice]) -> list[dict[str, Any]]:
    """[{group, label, badge, qty}] per pass, scanner ed elenchi."""
    return [
        {
            "group": rc.group.label,
            "label": rc.choice.label,
            "badge": rc.choice.badge,
            "qty": rc.quantity,
            "group_kind": rc.group.kind,
        }
        for rc in choices
    ]


# ---------------------------------------------------------------------------
# Postazioni e consegne
# ---------------------------------------------------------------------------


@dataclass
class StationStatus:
    station: EventStation
    due: int  # 0 = a questo iscritto non spetta
    done: int
    mark: StationMark | None = None

    @property
    def applies(self) -> bool:
        return self.due > 0

    @property
    def complete(self) -> bool:
        return self.applies and self.done >= self.due

    @property
    def remaining(self) -> int:
        return max(0, self.due - self.done)


def stations(db: Session, event_id: int, active_only: bool = True) -> list[EventStation]:
    q = db.query(EventStation).filter(EventStation.event_id == event_id)
    if active_only:
        q = q.filter(EventStation.active.is_(True))
    return q.order_by(EventStation.position, EventStation.id).all()


def station_due(station: EventStation, qty_by_choice: Mapping[int, int]) -> int:
    cond = station.condition_ids()
    if not cond:
        return 1
    if station.kind == "tempo":
        return 1 if any(qty_by_choice.get(cid, 0) > 0 for cid in cond) else 0
    return sum(int(qty_by_choice.get(cid, 0)) for cid in cond)


def _qty_by_choice(choices: Iterable[RegistrationChoice]) -> dict[int, int]:
    out: dict[int, int] = defaultdict(int)
    for rc in choices:
        out[rc.choice_id] += rc.quantity or 0
    return out


def station_statuses(
    db: Session,
    event: Event,
    reg: EventRegistration,
    station_list: list[EventStation] | None = None,
    choices: list[RegistrationChoice] | None = None,
) -> list[StationStatus]:
    station_list = station_list if station_list is not None else stations(db, event.id)
    if choices is None:
        choices = registration_choices(db, [reg.id]).get(reg.id, [])
    qty = _qty_by_choice(choices)
    marks = {
        m.station_id: m
        for m in db.query(StationMark).filter(StationMark.registration_id == reg.id).all()
    }
    out = []
    for st in station_list:
        mark = marks.get(st.id)
        out.append(StationStatus(st, station_due(st, qty), mark.quantity if mark else 0, mark))
    return out


def is_paid_or_free(reg: EventRegistration) -> bool:
    return not ev.is_due(reg)


def mark_station(
    db: Session,
    event: Event,
    station: EventStation,
    reg: EventRegistration,
    quantity: int | None = None,
    by_user_id: int | None = None,
    by_label: str | None = None,
    force: bool = False,
) -> StationStatus:
    """Registra una consegna/passaggio. `quantity` None = tutto il dovuto.

    Alza GiornataError se non spetta, se è già completo o se manca il pagamento.
    `force` salta SOLO il controllo del pagamento (lo staff consegna lo stesso a chi non
    ha pagato): non permette mai di consegnare oltre il dovuto né a chi non spetta.
    """
    if station.event_id != event.id or reg.event_id != event.id:
        raise GiornataError("Postazione o iscritto di un altro evento.")
    status = next(s for s in station_statuses(db, event, reg, [station]))
    if not status.applies:
        raise GiornataError(f"A questo iscritto non spetta «{station.label}».")
    if station.require_paid and not is_paid_or_free(reg) and not force:
        raise GiornataError("Iscrizione non pagata.")
    due = max(status.due, 1)
    if status.complete:
        when = _aware(status.mark.at) if status.mark else None
        extra = f" alle {rome_hm(when)}" if when else ""
        raise GiornataError(f"«{station.label}» già fatto{extra}.")
    add = status.remaining if quantity is None else max(1, int(quantity))
    add = min(add, status.remaining) or 1
    mark = status.mark
    if mark is None:
        mark = StationMark(
            station_id=station.id,
            registration_id=reg.id,
            quantity=add if station.kind == "consegna" else 1,
            at=utcnow(),
            by_user_id=by_user_id,
            by_label=by_label,
        )
        db.add(mark)
        try:
            db.flush()
        except IntegrityError:  # doppio tap da due telefoni nello stesso istante
            db.rollback()
            raise GiornataError(f"«{station.label}» appena registrato da un altro telefono.")
    else:
        mark.quantity = min(due, (mark.quantity or 0) + add)
        mark.at = utcnow()
        mark.by_user_id = by_user_id
        mark.by_label = by_label
        db.flush()
    # "Arrivato" della vecchia schermata giorno gara: il primo passaggio vale come check-in.
    if reg.checked_in_at is None:
        reg.checked_in_at = utcnow()
    return StationStatus(station, status.due, mark.quantity, mark)


# --- passaggi segnati dal partecipante, dalla sua pagina ---------------------

SELF_SOURCE = "pass"
SELF_UNDO = timedelta(minutes=15)
SELF_FAR_M = 700  # oltre questa distanza dal ritrovo lo staff vede un avviso


class SelfMarkError(GiornataError):
    """`code`: chiuso | gia | prima (vedi eventi_public.ERRORS)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def self_open(event: Event) -> bool:
    """I pulsanti valgono il giorno dell'evento (fino alle 6 del giorno dopo, per chi arriva tardi)."""
    now = to_rome(utcnow())
    if not event.self_checkin or event.date is None or now is None:
        return False
    return (now - timedelta(hours=6)).date() == event.date or now.date() == event.date


def _timing_status(db: Session, event: Event, reg: EventRegistration, role: str) -> StationStatus | None:
    st_list = [s for s in stations(db, event.id) if s.timing_role == role]
    return next((s for s in station_statuses(db, event, reg, st_list) if s.applies), None) if st_list else None


def self_mark(db: Session, event: Event, reg: EventRegistration, role: str, distance: int | None = None) -> StationMark:
    if not self_open(event):
        raise SelfMarkError("chiuso")
    status = _timing_status(db, event, reg, role)
    if status is None:
        raise SelfMarkError("chiuso")
    if status.complete:
        raise SelfMarkError("gia")
    if role == "arrivo":
        start = _timing_status(db, event, reg, "partenza")
        if start is None or not start.complete:
            raise SelfMarkError("prima")
    try:
        # force: chi non ha ancora pagato parte lo stesso, lo staff lo vede in lista
        result = mark_station(db, event, status.station, reg, by_label="Dal suo telefono", force=True)
    except GiornataError as exc:
        raise SelfMarkError("gia") from exc
    assert result.mark is not None
    result.mark.source = SELF_SOURCE
    result.mark.distance_m = distance
    db.flush()
    return result.mark


def self_undo_role(statuses: Iterable[StationStatus]) -> str:
    """Quale passaggio il partecipante può ancora annullare da solo ("" = nessuno)."""
    marks = {s.station.timing_role: s.mark for s in statuses if s.station.timing_role and s.mark}
    last = "arrivo" if "arrivo" in marks else "partenza"
    mark = marks.get(last)
    at = _aware(mark.at) if mark else None
    if mark is None or at is None or mark.source != SELF_SOURCE or utcnow() - at > SELF_UNDO:
        return ""
    return last


def self_undo(db: Session, event: Event, reg: EventRegistration) -> bool:
    statuses = station_statuses(db, event, reg)
    role = self_undo_role(statuses)
    if not role:
        return False
    target = next(s for s in statuses if s.station.timing_role == role and s.mark)
    return unmark_station(db, target.station, reg)


def ensure_timing_stations(db: Session, event: Event) -> bool:
    """Crea Partenza e Arrivo se mancano (servono ai pulsanti del partecipante)."""
    have = {s.timing_role for s in stations(db, event.id)}
    position = max([s.position or 0 for s in stations(db, event.id, active_only=False)] or [-1]) + 1
    created = False
    for role, label in (("partenza", "Partenza"), ("arrivo", "Traguardo")):
        if role not in have:
            db.add(EventStation(event_id=event.id, label=label, kind="tempo", timing_role=role,
                                require_paid=False, position=position))
            position += 1
            created = True
    db.flush()
    return created


def route_name(event: Event, reg: EventRegistration, badges: Iterable[Mapping[str, Any]]) -> str:
    """Percorso dell'iscritto: la scelta "Percorso…" o il vecchio campo route_length."""
    for b in badges:
        if b["group_kind"] == "single" and "percors" in b["group"].lower():
            return b["label"]
    if reg.route_length:
        return ev.activity_labels(event)[1].get(reg.route_length.lower(), reg.route_length)
    return ""


def unmark_station(db: Session, station: EventStation, reg: EventRegistration) -> bool:
    """Annulla un passaggio. Se era l'unico, l'iscritto torna "non arrivato"."""
    marks = db.query(StationMark).filter(StationMark.registration_id == reg.id).all()
    mine = [m for m in marks if m.station_id == station.id]
    for mark in mine:
        db.delete(mark)
    db.flush()
    checked = _aware(reg.checked_in_at)
    # il check-in fatto a mano prima del passaggio resta; quello messo da mark_station se ne va
    if mine and len(mine) == len(marks) and checked is not None:
        first = _aware(mine[0].at)
        if first is None or checked >= first - timedelta(seconds=5):
            reg.checked_in_at = None
            db.flush()
    return bool(mine)


_PASS_URL_RE = re.compile(r"/pass/([A-Za-z0-9_-]{16,})")
_ORDER_URL_RE = re.compile(r"/ordine/([A-Za-z0-9_-]{16,})")


def parse_scan(raw: str) -> tuple[str, str]:
    """Interpreta un testo scansionato o digitato: ("pass"|"ordine"|"testo", valore)."""
    text = (raw or "").strip()
    m = _PASS_URL_RE.search(text)
    if m:
        return "pass", m.group(1)
    m = _ORDER_URL_RE.search(text)
    if m:
        return "ordine", m.group(1)
    return "testo", text


def lookup_registrations(db: Session, event: Event, raw: str, limit: int = 15) -> list[EventRegistration]:
    """Cerca iscritti per QR del pass, pettorale, nome/cognome, email o telefono."""
    kind, value = parse_scan(raw)
    base = db.query(EventRegistration).filter(EventRegistration.event_id == event.id)
    if not value:
        return []
    if kind == "pass" or (kind == "testo" and len(value) >= 20 and " " not in value):
        found = base.filter(EventRegistration.pass_token == value).first()
        if found or kind == "pass":
            return [found] if found else []
    bib = base.filter(EventRegistration.bib_number == value).first()
    if bib:
        return [bib]
    needle = value.lower()
    words = [w for w in re.split(r"\s+", needle) if w]
    q = base
    for w in words:
        like = f"%{w}%"
        q = q.filter(
            func.lower(EventRegistration.first_name).like(like)
            | func.lower(EventRegistration.last_name).like(like)
            | func.lower(EventRegistration.email).like(like)
            | EventRegistration.phone.like(like)
            | func.lower(EventRegistration.team_name).like(like)
        )
    return q.order_by(EventRegistration.last_name, EventRegistration.first_name).limit(limit).all()


def registration_card(db: Session, event: Event, reg: EventRegistration, station_list: list[EventStation] | None = None) -> dict[str, Any]:
    """Tutto quello che serve allo scanner per un iscritto (serializzabile in JSON)."""
    choices = registration_choices(db, [reg.id]).get(reg.id, [])
    statuses = station_statuses(db, event, reg, station_list, choices)
    pay_key, pay_label, pay_tone = ev.pay_state(reg)
    elapsed = elapsed_for(statuses)
    return {
        "id": reg.id,
        "name": f"{reg.first_name or ''} {reg.last_name or ''}".strip() or f"Iscrizione {reg.id}",
        "bib": reg.bib_number,
        "team": reg.team_name,
        "phone": reg.phone,
        "missing": ev.missing_cents(reg),
        "intolerances": reg.intolerances,
        "notes": reg.admin_notes,
        "pay": {"key": pay_key, "label": pay_label, "tone": pay_tone, "ok": not ev.is_due(reg)},
        "total": euro(reg.total_amount_cents) if reg.total_amount_cents else None,
        "choices": choice_badges(choices),
        "stations": [
            {
                "id": s.station.id,
                "label": s.station.label,
                "kind": s.station.kind,
                "applies": s.applies,
                "due": s.due,
                "done": s.done,
                "complete": s.complete,
                "at": _aware(s.mark.at).isoformat() if s.mark and s.mark.at else None,
                "by": s.mark.by_label if s.mark else None,
            }
            for s in statuses
        ],
        "elapsed": format_elapsed(elapsed) if elapsed else None,
    }


def elapsed_for(statuses: Iterable[StationStatus]) -> timedelta | None:
    start = finish = None
    for s in statuses:
        if not s.mark or not s.mark.at:
            continue
        if s.station.timing_role == "partenza":
            start = _aware(s.mark.at)
        elif s.station.timing_role == "arrivo":
            finish = _aware(s.mark.at)
    if start and finish and finish >= start:
        return finish - start
    return None


def format_elapsed(delta: timedelta) -> str:
    total = int(delta.total_seconds())
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def station_counters(db: Session, event: Event) -> list[dict[str, Any]]:
    """Per ogni postazione: quanti devono riceverla (unità) e quante già consegnate."""
    st_list = stations(db, event.id)
    regs = db.query(EventRegistration).filter(EventRegistration.event_id == event.id).all()
    regs = [r for r in regs if (r.payment_status or "") != "failed"]
    choices = registration_choices(db, [r.id for r in regs])
    marks: dict[tuple[int, int], int] = {
        (m.station_id, m.registration_id): m.quantity or 0
        for m in db.query(StationMark).join(EventStation, EventStation.id == StationMark.station_id)
        .filter(EventStation.event_id == event.id).all()
    }
    out = []
    for st in st_list:
        due = done = people = people_done = 0
        for r in regs:
            d = station_due(st, _qty_by_choice(choices.get(r.id, [])))
            if d <= 0:
                continue
            people += 1
            due += d
            got = marks.get((st.id, r.id), 0)
            done += min(got, d)
            if got >= d:
                people_done += 1
        out.append({"station": st, "due": due, "done": done, "people": people, "people_done": people_done})
    return out


def results(db: Session, event: Event) -> list[dict[str, Any]]:
    """Tempi (partenza→arrivo) per classifica/esportazione, dal più veloce."""
    st_list = stations(db, event.id, active_only=False)
    start_ids = {s.id for s in st_list if s.timing_role == "partenza"}
    finish_ids = {s.id for s in st_list if s.timing_role == "arrivo"}
    if not start_ids or not finish_ids:
        return []
    marks = db.query(StationMark).filter(StationMark.station_id.in_(start_ids | finish_ids)).all()
    starts: dict[int, datetime] = {}
    finishes: dict[int, datetime] = {}
    by_self = {m.registration_id for m in marks if m.source == SELF_SOURCE}
    far = {
        m.registration_id: m.distance_m for m in marks if m.station_id in start_ids and (m.distance_m or 0) > SELF_FAR_M
    }
    for m in marks:
        target = starts if m.station_id in start_ids else finishes
        target[m.registration_id] = _aware(m.at)
    reg_ids = [rid for rid in finishes if rid in starts]
    regs = {
        r.id: r
        for r in db.query(EventRegistration).filter(EventRegistration.id.in_(reg_ids)).all()
    } if reg_ids else {}
    choices = registration_choices(db, reg_ids)
    rows = []
    for rid in reg_ids:
        reg = regs.get(rid)
        if reg is None or finishes[rid] < starts[rid]:
            continue
        delta = finishes[rid] - starts[rid]
        rows.append(
            {
                "reg": reg,
                "start": starts[rid],
                "finish": finishes[rid],
                "elapsed": delta,
                "elapsed_text": format_elapsed(delta),
                "choices": choice_badges(choices.get(rid, [])),
                "self": rid in by_self,
                "far_m": far.get(rid),
            }
        )
    rows.sort(key=lambda r: r["elapsed"])
    return rows


# ---------------------------------------------------------------------------
# Prodotti e ordini (cibo, bevande)
# ---------------------------------------------------------------------------


def products(db: Session, event_id: int, online_only: bool = False, active_only: bool = True) -> list[EventProduct]:
    q = db.query(EventProduct).filter(EventProduct.event_id == event_id)
    if active_only:
        q = q.filter(EventProduct.active.is_(True))
    if online_only:
        q = q.filter(EventProduct.online.is_(True))
    return q.order_by(EventProduct.category, EventProduct.position, EventProduct.id).all()


def product_sold(db: Session, product_ids: Iterable[int]) -> dict[int, int]:
    """Pezzi già impegnati: ordini pagati + ordini online in attesa da poco."""
    ids = list({int(i) for i in product_ids})
    if not ids:
        return {}
    cutoff = utcnow() - PENDING_ORDER_TTL
    rows = (
        db.query(EventOrderItem.product_id, func.coalesce(func.sum(EventOrderItem.quantity), 0))
        .join(EventOrder, EventOrder.id == EventOrderItem.order_id)
        .filter(EventOrderItem.product_id.in_(ids))
        .filter(
            (EventOrder.status == "paid")
            | ((EventOrder.status == "pending") & (EventOrder.created_at >= cutoff.replace(tzinfo=None)))
        )
        .group_by(EventOrderItem.product_id)
        .all()
    )
    return {pid: int(total) for pid, total in rows}


def stock_left(db: Session, product_list: list[EventProduct]) -> dict[int, int | None]:
    capped = [p for p in product_list if p.stock is not None]
    sold = product_sold(db, [p.id for p in capped])
    left: dict[int, int | None] = {p.id: None for p in product_list}
    for p in capped:
        left[p.id] = max(0, (p.stock or 0) - sold.get(p.id, 0))
    return left


def new_short_code(db: Session) -> str:
    for _ in range(60):
        code = "".join(secrets.choice(SHORT_CODE_ALPHABET) for _ in range(5))
        if db.query(EventOrder.id).filter(EventOrder.short_code == code).first() is None:
            return code
    return "".join(secrets.choice(SHORT_CODE_ALPHABET) for _ in range(7))


def build_order(
    db: Session,
    event: Event,
    cart: Mapping[int, int],
    *,
    channel: str = "online",
    buyer_name: str | None = None,
    buyer_email: str | None = None,
    buyer_phone: str | None = None,
    registration_id: int | None = None,
    created_by_label: str | None = None,
) -> EventOrder:
    """Crea un ordine (stato pending) dal carrello {product_id: quantità}.

    I prezzi vengono dal database, mai dal browser. Alza GiornataError se un prodotto
    non è disponibile o la scorta non basta.
    """
    wanted = {int(pid): int(q) for pid, q in cart.items() if int(q) > 0}
    if not wanted:
        raise GiornataError("Il carrello è vuoto.")
    if any(q > MAX_CART_QTY for q in wanted.values()):
        raise GiornataError(f"Massimo {MAX_CART_QTY} pezzi per prodotto.")
    available = {p.id: p for p in products(db, event.id, online_only=(channel == "online"))}
    missing = [pid for pid in wanted if pid not in available]
    if missing:
        raise GiornataError("Un prodotto del carrello non è più disponibile: ricarica la pagina.")
    left = stock_left(db, [available[pid] for pid in wanted])
    for pid, qty in wanted.items():
        rest = left.get(pid)
        if rest is not None and qty > rest:
            name = available[pid].name
            raise GiornataError(f"«{name}»: " + ("esaurito." if rest <= 0 else f"ne restano solo {rest}."))
    order = EventOrder(
        event_id=event.id,
        token=new_token(),
        short_code=new_short_code(db),
        channel=channel,
        status="pending",
        buyer_name=(buyer_name or "").strip()[:160] or None,
        buyer_email=(buyer_email or "").strip()[:140] or None,
        buyer_phone=(buyer_phone or "").strip()[:40] or None,
        registration_id=registration_id,
        created_by_label=created_by_label,
    )
    total = 0
    for pid, qty in wanted.items():
        p = available[pid]
        order.items.append(
            EventOrderItem(product_id=p.id, name=p.name, unit_price_cents=p.price_cents or 0, quantity=qty)
        )
        total += (p.price_cents or 0) * qty
    order.total_cents = total
    db.add(order)
    db.flush()
    return order


def mark_order_paid(order: EventOrder, method: str) -> bool:
    """True se l'ordine è appena passato a pagato."""
    if order.status == "paid":
        return False
    order.status = "paid"
    order.payment_method = method
    order.paid_at = utcnow()
    return True


def find_order(db: Session, event: Event, raw: str) -> EventOrder | None:
    """Per token (QR, anche dentro un URL /ordine/<token>) o codice breve."""
    kind, value = parse_scan(raw)
    if not value:
        return None
    base = db.query(EventOrder).filter(EventOrder.event_id == event.id)
    if kind == "ordine" or len(value) >= 16:
        return base.filter(EventOrder.token == value).first()
    return base.filter(EventOrder.short_code == value.upper().replace(" ", "")).order_by(EventOrder.id.desc()).first()


def deliver_order(db: Session, order: EventOrder, item_id: int | None = None, quantity: int | None = None) -> EventOrder:
    """Consegna un pezzo/una riga (item_id) o tutto quello che resta (item_id None)."""
    if order.status != "paid":
        raise GiornataError("Ordine non pagato: non consegnare.")
    targets = [i for i in order.items if item_id is None or i.id == item_id]
    if item_id is not None and not targets:
        raise GiornataError("Riga dell'ordine non trovata.")
    if all(i.delivered_qty >= i.quantity for i in targets):
        when = _aware(order.collected_at)
        extra = f" alle {rome_hm(when)}" if when else ""
        raise GiornataError(f"Già consegnato{extra}.")
    for item in targets:
        rest = item.quantity - (item.delivered_qty or 0)
        step = rest if quantity is None else max(1, min(rest, int(quantity)))
        item.delivered_qty = (item.delivered_qty or 0) + step
    if all(i.delivered_qty >= i.quantity for i in order.items):
        order.collected_at = utcnow()
    db.flush()
    return order


def undo_delivery(db: Session, order: EventOrder, item_id: int | None = None) -> EventOrder:
    for item in order.items:
        if item_id is None or item.id == item_id:
            item.delivered_qty = 0
    order.collected_at = None
    db.flush()
    return order


def order_card(order: EventOrder) -> dict[str, Any]:
    return {
        "id": order.id,
        "code": order.short_code,
        "status": order.status,
        "paid": order.status == "paid",
        "channel": order.channel,
        "method": order.payment_method,
        "buyer": order.buyer_name,
        "total": euro(order.total_cents),
        "collected": bool(order.collected_at),
        "items": [
            {
                "id": i.id,
                "name": i.name,
                "qty": i.quantity,
                "delivered": i.delivered_qty or 0,
                "complete": (i.delivered_qty or 0) >= i.quantity,
            }
            for i in order.items
        ],
    }


@dataclass
class OrderStats:
    paid_count: int = 0
    paid_cents: int = 0
    online_cents: int = 0
    cassa_cents: int = 0
    by_method: dict[str, int] = field(default_factory=dict)
    by_product: list[dict[str, Any]] = field(default_factory=list)


def order_stats(db: Session, event: Event) -> OrderStats:
    stats = OrderStats()
    orders = (
        db.query(EventOrder)
        .filter(EventOrder.event_id == event.id, EventOrder.status == "paid")
        .all()
    )
    per_product: dict[str, dict[str, int]] = defaultdict(lambda: {"sold": 0, "delivered": 0, "cents": 0})
    for o in orders:
        stats.paid_count += 1
        stats.paid_cents += o.total_cents or 0
        if o.channel == "online":
            stats.online_cents += o.total_cents or 0
        else:
            stats.cassa_cents += o.total_cents or 0
        key = o.payment_method or "altro"
        stats.by_method[key] = stats.by_method.get(key, 0) + (o.total_cents or 0)
        for i in o.items:
            row = per_product[i.name]
            row["sold"] += i.quantity
            row["delivered"] += i.delivered_qty or 0
            row["cents"] += i.quantity * (i.unit_price_cents or 0)
    stats.by_product = [
        {"name": name, **vals} for name, vals in sorted(per_product.items(), key=lambda kv: -kv[1]["sold"])
    ]
    return stats


# ---------------------------------------------------------------------------
# Configurazione: modello Giro d'Amaro, copia tra eventi, pulizia
# ---------------------------------------------------------------------------


def has_config(db: Session, event_id: int) -> bool:
    """True se l'evento ha già opzioni, postazioni o prodotti."""
    return any(
        db.query(model.id).filter(model.event_id == event_id).first() is not None
        for model in (EventOptionGroup, EventStation, EventProduct)
    )


def apply_giro_template(db: Session, event: Event) -> bool:
    """Crea opzioni e postazioni del Giro d'Amaro. False se l'evento ha già opzioni/postazioni."""
    if (
        db.query(EventOptionGroup.id).filter(EventOptionGroup.event_id == event.id).first()
        or db.query(EventStation.id).filter(EventStation.event_id == event.id).first()
    ):
        return False

    def group(label, kind, required, position, **kw):  # type: ignore[no-untyped-def]
        g = EventOptionGroup(event_id=event.id, label=label, kind=kind, required=required, position=position, **kw)
        db.add(g)
        db.flush()
        return g

    def choice(g, label, position, code=None, **kw):  # type: ignore[no-untyped-def]
        c = EventOptionChoice(group_id=g.id, label=label, code=code, position=position, **kw)
        db.add(c)
        db.flush()
        return c

    percorso = group("Percorso", "single", True, 0)
    lungo = choice(percorso, "Lungo", 0, "LUNGO", requires_medical=True)
    corto = choice(percorso, "Corto", 1, "CORTO")
    pasti = group("Pasti", "qty", False, 1, max_qty=5, help_text="anche per gli accompagnatori")
    pranzo = choice(pasti, "Pranzo", 0, "PRANZO")
    cena = choice(pasti, "Cena", 1, "CENA")
    maglia = group("Maglia", "single", False, 2)
    taglie = [choice(maglia, t, i, t) for i, t in enumerate(["S", "M", "L", "XL"])]
    del lungo, corto

    # Chi arriva, parte o rientra si segna sempre; pacco e pasti chiedono il pagamento.
    def station(label, kind, position, cond=(), role="", paid=True):  # type: ignore[no-untyped-def]
        st = EventStation(
            event_id=event.id, label=label, kind=kind, timing_role=role, position=position, require_paid=paid
        )
        st.set_condition_ids([c.id for c in cond])
        db.add(st)

    station("Arrivato", "consegna", 0, paid=False)
    station("Pacco gara", "consegna", 1)
    station("Pranzo", "consegna", 2, [pranzo])
    station("Cena", "consegna", 3, [cena])
    station("Maglia", "consegna", 4, taglie)
    station("Partenza", "tempo", 5, role="partenza", paid=False)
    station("Traguardo", "tempo", 6, role="arrivo", paid=False)
    db.flush()
    return True


def copy_config(db: Session, src: Event, dst: Event) -> None:
    """Copia opzioni, scelte, postazioni (condizioni rimappate) e prodotti. Mai iscrizioni o ordini."""
    choice_map: dict[int, int] = {}
    for g in option_groups(db, src.id):
        ng = EventOptionGroup(
            event_id=dst.id, label=g.label, help_text=g.help_text, kind=g.kind, required=g.required,
            public=g.public, max_qty=g.max_qty, position=g.position,
        )
        db.add(ng)
        db.flush()
        for c in g.choices:
            nc = EventOptionChoice(
                group_id=ng.id, label=c.label, code=c.code, description=c.description,
                price_cents=c.price_cents, capacity=c.capacity, requires_medical=c.requires_medical,
                active=c.active, position=c.position,
            )
            db.add(nc)
            db.flush()
            choice_map[c.id] = nc.id
    for st in stations(db, src.id, active_only=False):
        ns = EventStation(
            event_id=dst.id, label=st.label, kind=st.kind, timing_role=st.timing_role,
            require_paid=st.require_paid, instructions=st.instructions, active=st.active, position=st.position,
        )
        ns.set_condition_ids([choice_map[i] for i in st.condition_ids() if i in choice_map])
        db.add(ns)
    for p in products(db, src.id, active_only=False):
        db.add(
            EventProduct(
                event_id=dst.id, name=p.name, description=p.description, category=p.category,
                price_cents=p.price_cents, stock=p.stock, online=p.online, active=p.active, position=p.position,
            )
        )
    db.flush()


def paid_orders_count(db: Session, event_id: int) -> int:
    return db.query(EventOrder.id).filter(EventOrder.event_id == event_id, EventOrder.status == "paid").count()


def delete_event_config(db: Session, event_id: int) -> None:
    """Cancella tutto ciò che la giornata appoggia sull'evento (prima di eliminarlo)."""
    reg_ids = [r for (r,) in db.query(EventRegistration.id).filter(EventRegistration.event_id == event_id).all()]
    order_ids = [o for (o,) in db.query(EventOrder.id).filter(EventOrder.event_id == event_id).all()]
    if order_ids:
        db.query(EventOrderItem).filter(EventOrderItem.order_id.in_(order_ids)).delete(synchronize_session=False)
        db.query(EventOrder).filter(EventOrder.id.in_(order_ids)).delete(synchronize_session=False)
    st_ids = [s for (s,) in db.query(EventStation.id).filter(EventStation.event_id == event_id).all()]
    if st_ids:
        db.query(StationMark).filter(StationMark.station_id.in_(st_ids)).delete(synchronize_session=False)
    if reg_ids:
        db.query(StationMark).filter(StationMark.registration_id.in_(reg_ids)).delete(synchronize_session=False)
        db.query(RegistrationChoice).filter(RegistrationChoice.registration_id.in_(reg_ids)).delete(
            synchronize_session=False
        )
    db.query(RegistrationPayment).filter(RegistrationPayment.event_id == event_id).delete(synchronize_session=False)
    for row in db.query(EventPhoto).filter(EventPhoto.event_id == event_id).all():
        delete_event_photo(db, row)
    db.query(EventStation).filter(EventStation.event_id == event_id).delete(synchronize_session=False)
    db.query(EventProduct).filter(EventProduct.event_id == event_id).delete(synchronize_session=False)
    group_ids = [g for (g,) in db.query(EventOptionGroup.id).filter(EventOptionGroup.event_id == event_id).all()]
    if group_ids:
        db.query(RegistrationChoice).filter(RegistrationChoice.group_id.in_(group_ids)).delete(
            synchronize_session=False
        )
        db.query(EventOptionChoice).filter(EventOptionChoice.group_id.in_(group_ids)).delete(
            synchronize_session=False
        )
        db.query(EventOptionGroup).filter(EventOptionGroup.id.in_(group_ids)).delete(synchronize_session=False)
    db.flush()


def delete_event_photo(db: Session, row: EventPhoto) -> None:
    """Toglie la foto dall'evento e cancella i file."""
    from .. import content

    photo = row.photo
    db.delete(row)
    db.flush()
    if photo is not None:
        content.delete_photo(db, photo)


def delete_registration_data(db: Session, registration_id: int) -> None:
    """Scelte, passaggi, pagamenti e foto di un'iscrizione che sta per essere eliminata (gli ordini
    restano, scollegati; in contabilità restano i movimenti già registrati)."""
    db.query(RegistrationPayment).filter(RegistrationPayment.registration_id == registration_id).delete(
        synchronize_session=False
    )
    for row in db.query(EventPhoto).filter(EventPhoto.registration_id == registration_id).all():
        if row.approved:
            row.registration_id = None  # già pubblicata: resta dell'evento
            row.author = None
        else:
            delete_event_photo(db, row)
    db.query(StationMark).filter(StationMark.registration_id == registration_id).delete(synchronize_session=False)
    db.query(RegistrationChoice).filter(RegistrationChoice.registration_id == registration_id).delete(
        synchronize_session=False
    )
    db.query(EventOrder).filter(EventOrder.registration_id == registration_id).update(
        {EventOrder.registration_id: None}, synchronize_session=False
    )
    db.flush()
