"""Info logistiche dell'evento e messaggi agli iscritti (email e testi pronti per WhatsApp).

Le email partono in background con `send_job`: una per indirizzo, e ogni iscritto ricorda quando
ha ricevuto le info (`logistics_sent_at`) e la richiesta di pagamento (`payment_requested_at`).
"""
from __future__ import annotations

import logging
import math
import re
from datetime import date, datetime, timezone
from typing import Iterable

from sqlalchemy.orm import Session

from ..models import Event, EventRegistration
from . import eventi_service as svc
from . import mailer
from .models import Organization
from .tenancy import scoped_session

logger = logging.getLogger(__name__)

_DAYS = ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")
_MONTHS = (
    "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
    "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre",
)
CHUNK = 20

KIND_PAYMENT, KIND_REMINDER, KIND_LOGISTICS = "pagamento", "sollecito", "logistica"


# ---------------------------------------------------------------------------
# Info logistiche
# ---------------------------------------------------------------------------


def long_date(value: date | None) -> str:
    if not value:
        return "data da definire"
    return f"{_DAYS[value.weekday()]} {value.day} {_MONTHS[value.month - 1]} {value.year}"


def when_text(event: Event) -> str:
    return long_date(event.date) + (f", ore {event.meeting_time}" if event.meeting_time else "")


def where_text(event: Event) -> str:
    return " – ".join(p for p in (event.meeting_point, event.location) if p) or "luogo da definire"


_PROGRAM_RE = re.compile(r"^(\d{1,2}[:.]\d{2})\s*[|\-–:]?\s*(.+)$")


def program(event: Event) -> list[tuple[str, str]]:
    """Programma: una riga per voce, con l'orario davanti ("08:30 | Ritrovo" o "8.30 Ritrovo")."""
    rows = []
    for line in (event.program_text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        match = _PROGRAM_RE.match(line)
        rows.append((match.group(1).replace(".", ":"), match.group(2).strip()) if match else ("", line))
    return rows


def bring_items(event: Event) -> list[str]:
    return [line.strip(" -•\t") for line in (event.bring_text or "").splitlines() if line.strip(" -•\t")]


_COORDS_RE = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")
_MAP_COORDS_RE = re.compile(r"(?:@|[?&](?:q|query|destination|ll)=)(-?\d{1,2}\.\d{3,}),\+?(-?\d{1,3}\.\d{3,})")


def parse_coords(raw: str | None) -> tuple[float, float] | None:
    """"45.4642, 9.1900" -> (lat, lng). None se vuoto. ValueError se non valido."""
    if not (raw or "").strip():
        return None
    match = _COORDS_RE.match(raw or "")
    if not match:
        raise ValueError("Coordinate non valide: copiale da Google Maps, ad esempio 45.4642, 9.1900")
    lat, lng = float(match.group(1)), float(match.group(2))
    if abs(lat) > 90 or abs(lng) > 180:
        raise ValueError("Coordinate non valide: copiale da Google Maps, ad esempio 45.4642, 9.1900")
    return lat, lng


def event_coords(event: Event) -> tuple[float, float] | None:
    """Punto del ritrovo: campo apposito, altrimenti il link mappa se contiene le coordinate."""
    try:
        coords = parse_coords(event.meeting_coords)
    except ValueError:
        coords = None
    if coords:
        return coords
    match = _MAP_COORDS_RE.search(event.location_map_url or "")
    return (float(match.group(1)), float(match.group(2))) if match else None


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> int:
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = math.radians(b[0] - a[0]), math.radians(b[1] - a[1])
    x = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return int(round(2 * 6_371_000 * math.asin(min(1.0, math.sqrt(x)))))


def logistics_lines(event: Event, group_link: bool = True) -> list[str]:
    """Righe di testo per email e WhatsApp. Il gruppo WhatsApp solo a chi è iscritto."""
    lines = [f"Quando: {when_text(event)}", f"Dove: {where_text(event)}"]
    if event.location_map_url:
        lines.append(f"Mappa: {event.location_map_url}")
    steps = program(event)
    if steps:
        lines += ["", "Programma:"] + [f"  {at + ' ' if at else ''}{text}" for at, text in steps]
    items = bring_items(event)
    if items:
        lines += ["", "Cosa portare:"] + [f"  - {item}" for item in items]
    if event.contact_name or event.contact_phone:
        lines += ["", "Per qualsiasi cosa: " + " ".join(p for p in (event.contact_name, event.contact_phone) if p)]
    if group_link and event.whatsapp_url:
        lines += ["", f"Gruppo WhatsApp dell'evento: {event.whatsapp_url}"]
    return lines


def has_logistics(event: Event) -> bool:
    return bool(
        event.meeting_time or event.meeting_point or event.program_text or event.bring_text
        or event.contact_name or event.contact_phone
    )


# ---------------------------------------------------------------------------
# Testi
# ---------------------------------------------------------------------------


def page_url(base: str, event: Event, reg: EventRegistration, pay: bool = False) -> str:
    return f"{base}/eventi/{event.slug}/pass/{reg.pass_token}" + ("/paga" if pay else "")


def _hi(reg: EventRegistration) -> str:
    return f"Ciao {(reg.first_name or '').strip() or 'atleta'},"


def _deadline(event: Event) -> str:
    return f" entro {long_date(event.payment_deadline)}" if event.payment_deadline else ""


def invite_text(event: Event, base: str) -> str:
    """Messaggio da girare sui gruppi per far iscrivere la gente."""
    lines = [event.title, f"Quando: {when_text(event)}", f"Dove: {where_text(event)}"]
    if event.event_price_cents:
        lines.append(f"Quota: {svc.euro_text(event.event_price_cents)}")
    if svc.pays_later(event):
        lines.append("Per ora ci si segna soltanto, si paga più avanti.")
    lines += ["", f"Segnati qui: {base}/eventi/{event.slug}"]
    return "\n".join(lines)


def payment_text(event: Event, reg: EventRegistration, base: str) -> str:
    """Promemoria personale per WhatsApp."""
    return (
        f"{_hi(reg)} per {event.title} mancano {svc.euro_text(svc.missing_cents(reg))}. "
        f"Puoi pagare qui{_deadline(event)}: {page_url(base, event, reg, True)}"
    )


def signup_email(event: Event, reg: EventRegistration, base: str) -> tuple[str, str]:
    lines = [_hi(reg), "", f"sei nella lista di {event.title}!", ""]
    if svc.missing_cents(reg) > 0:
        if svc.pays_later(event) and not event.payments_open:
            lines += [
                "Per ora non devi pagare niente: quando abbiamo i numeri definitivi ti mandiamo "
                "un'email con il link per farlo.",
                "",
            ]
        else:
            lines += [
                f"Restano da pagare {svc.euro_text(svc.missing_cents(reg))}{_deadline(event)}:",
                page_url(base, event, reg, True), "",
            ]
    elif svc.pays_later(event):
        lines += ["Per ora non devi pagare niente: la quota la comunichiamo più avanti, ti scriviamo noi.", ""]
    lines += [
        "La tua pagina personale, con tutte le info e il QR per il giorno dell'evento:",
        page_url(base, event, reg), "Tieni questo link: vale come il tuo accesso.", "",
    ]
    lines += logistics_lines(event)
    lines += ["", "A presto!"]
    return f"{event.title}: ci sei!", "\n".join(lines)


def payment_email(event: Event, reg: EventRegistration, base: str, reminder: bool, note: str = "") -> tuple[str, str]:
    missing = svc.euro_text(svc.missing_cents(reg))
    lines = [_hi(reg), ""]
    if svc.received_cents(reg) > 0:
        lines.append(
            f"per {event.title} abbiamo ricevuto {svc.euro_text(svc.received_cents(reg))}: mancano ancora {missing}."
        )
    elif reminder:
        lines.append(f"ci risulta ancora da pagare la tua iscrizione a {event.title}: {missing}.")
    else:
        lines.append(f"i numeri per {event.title} ci sono: è il momento di pagare la tua quota, {missing}.")
    if note:
        lines += ["", note]
    lines += ["", f"Paga da qui{_deadline(event)}:", page_url(base, event, reg, True), ""]
    lines += ["Se hai già pagato, apri lo stesso link e premi «Ho pagato»: controlliamo noi.",
              "Se non vieni più, rispondi a questa email così liberiamo il posto."]
    subject = f"{event.title}: promemoria pagamento" if reminder else f"{event.title}: puoi pagare la quota"
    return subject, "\n".join(lines)


def logistics_email(event: Event, regs: list[EventRegistration], base: str, note: str = "",
                    tracks: list[tuple[str, str]] | None = None) -> tuple[str, str]:
    lines = [_hi(regs[0]), "", f"ci siamo quasi: ecco tutto quello che serve per {event.title}.", ""]
    if note:
        lines += [note, ""]
    lines += logistics_lines(event)
    if tracks:
        lines += ["", "Tracce GPX:"] + [f"  {label}: {url}" for label, url in tracks]
    lines += ["", "La tua pagina personale (QR da mostrare al ritrovo):"]
    for reg in regs:
        who = f"{reg.first_name or ''} {reg.last_name or ''}".strip()
        lines.append((f"  {who}: " if len(regs) > 1 else "") + page_url(base, event, reg))
    due = [r for r in regs if svc.missing_cents(r) > 0 and (event.payments_open or not svc.pays_later(event))]
    if due:
        lines += ["", "Da pagare:"] + [
            f"  {svc.euro_text(svc.missing_cents(r))}: {page_url(base, event, r, True)}" for r in due
        ]
    lines += ["", "A presto!"]
    return f"{event.title}: info per il giorno", "\n".join(lines)


def payment_ok_email(event: Event, reg: EventRegistration, base: str) -> tuple[str, str]:
    lines = [_hi(reg), "", f"abbiamo ricevuto il tuo pagamento per {event.title} "
             f"({svc.euro_text(svc.received_cents(reg))}): è tutto a posto."]
    if svc.missing_cents(reg) > 0:
        lines[-1] = (f"abbiamo ricevuto {svc.euro_text(svc.received_cents(reg))} per {event.title}: "
                     f"mancano ancora {svc.euro_text(svc.missing_cents(reg))}.")
    lines += ["", "La tua pagina personale:", page_url(base, event, reg), ""]
    lines += logistics_lines(event)
    return f"{event.title}: pagamento ricevuto", "\n".join(lines)


# ---------------------------------------------------------------------------
# Destinatari e invio
# ---------------------------------------------------------------------------


def _active(reg: EventRegistration) -> bool:
    return (reg.payment_status or "") != "failed"


def payment_targets(regs: Iterable[EventRegistration], reminder: bool) -> list[EventRegistration]:
    """Chi deve ancora dei soldi. Richiesta: solo chi non l'ha mai ricevuta. Sollecito: gli altri."""
    return [
        r for r in regs
        if _active(r) and svc.missing_cents(r) > 0 and not r.payment_claim
        and bool(r.payment_requested_at) == reminder
    ]


def logistics_targets(regs: Iterable[EventRegistration], again: bool = False) -> list[EventRegistration]:
    return [r for r in regs if _active(r) and (again or not r.logistics_sent_at)]


def send_simple(org_id: int, to: str, subject: str, body: str) -> None:
    """Una email sola, in background, con il mittente della società."""
    with scoped_session(org_id) as db:
        mailer.send_one(db.get(Organization, org_id), to, subject, body)


def send_job(org_id: int, event_id: int, kind: str, reg_ids: list[int], base: str, note: str = "",
             tracks: list[tuple[str, str]] | None = None) -> int:
    """Invio in background. Segna la data su chi ha davvero ricevuto; restituisce quante email."""
    db: Session = scoped_session(org_id)
    sent_total = 0
    try:
        event = db.get(Event, event_id)
        org = db.get(Organization, org_id)
        if event is None:
            return 0
        regs = (
            db.query(EventRegistration)
            .filter(EventRegistration.event_id == event_id, EventRegistration.id.in_(reg_ids))
            .order_by(EventRegistration.id)
            .all()
        )
        batches: list[tuple[list[EventRegistration], mailer.OutgoingEmail]] = []
        if kind == KIND_LOGISTICS:
            by_mail: dict[str, list[EventRegistration]] = {}
            for reg in regs:
                if mailer.valid_email(reg.email):
                    by_mail.setdefault(reg.email.strip().lower(), []).append(reg)
            for group in by_mail.values():
                subject, body = logistics_email(event, group, base, note, tracks)
                batches.append((group, mailer.OutgoingEmail(group[0].email.strip(), subject, body)))
        else:
            for reg in regs:
                if mailer.valid_email(reg.email) and svc.missing_cents(reg) > 0:
                    subject, body = payment_email(event, reg, base, kind == KIND_REMINDER, note)
                    batches.append(([reg], mailer.OutgoingEmail(reg.email.strip(), subject, body)))
        for start in range(0, len(batches), CHUNK):
            chunk = batches[start:start + CHUNK]
            failed = {a.strip().lower() for a in mailer.send_many(org, [mail for _, mail in chunk]).failed}
            now = datetime.now(timezone.utc)
            for group, mail in chunk:
                if mail.to.lower() in failed:
                    continue
                sent_total += 1
                for reg in group:
                    if kind == KIND_LOGISTICS:
                        reg.logistics_sent_at = now
                    else:
                        reg.payment_requested_at = now
            db.commit()
    except Exception:
        logger.exception("Invio «%s» per l'evento %s non riuscito", kind, event_id)
        db.rollback()
    finally:
        db.close()
    return sent_total
