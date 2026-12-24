"""Pagamenti delle iscrizioni agli eventi (senza HTTP).

Un'iscrizione può essere pagata in più volte e in modi diversi: ogni incasso è una riga di
`RegistrationPayment`; `EventRegistration.paid_amount_cents` è la somma dei confermati e
`payment_status` ne discende ("paid", "partial" = ha pagato meno, "pending").

Regola: importi e stato si cambiano SOLO da qui, così lista staff, iscrizioni e prima nota
raccontano sempre la stessa cosa.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterable
from urllib.parse import quote, urlencode, urlparse

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import Event, EventRegistration
from . import eventi_service as svc
from .models import Organization
from .models_contabilita import LedgerEntry
from .models_eventi import RegistrationPayment

METHODS: dict[str, str] = {
    "nexi": "Carta online",
    "paypal": "PayPal",
    "satispay": "Satispay",
    "bonifico": "Bonifico",
    "contanti": "Contanti",
    "pos": "POS",
    "altro": "Altro",
}
# Bottoni dello staff, nell'ordine in cui servono al banco.
STAFF_METHODS = ("contanti", "paypal", "satispay", "pos", "bonifico")
# Metodi che si possono proporre agli iscritti nella loro pagina.
PUBLIC_METHODS = ("nexi", "paypal", "satispay", "bonifico", "contanti")
MAX_AMOUNT_CENTS = 5_000_00

CONFIRMED, STARTED, CLAIMED, REJECTED = "confermato", "avviato", "dichiarato", "respinto"


class PaymentError(Exception):
    """Errore da mostrare così com'è."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Lettura
# ---------------------------------------------------------------------------


def payments(db: Session, reg_id: int, statuses: Iterable[str] | None = None) -> list[RegistrationPayment]:
    q = db.query(RegistrationPayment).filter(RegistrationPayment.registration_id == reg_id)
    if statuses is not None:
        q = q.filter(RegistrationPayment.status.in_(tuple(statuses)))
    return q.order_by(RegistrationPayment.id).all()


def open_claim(db: Session, reg_id: int) -> RegistrationPayment | None:
    rows = payments(db, reg_id, (CLAIMED,))
    return rows[-1] if rows else None


def open_claims(db: Session, event_id: int) -> list[RegistrationPayment]:
    return (
        db.query(RegistrationPayment)
        .filter(RegistrationPayment.event_id == event_id, RegistrationPayment.status == CLAIMED)
        .order_by(RegistrationPayment.id)
        .all()
    )


def totals_by_method(db: Session, event_id: int) -> list[tuple[str, int]]:
    rows = (
        db.query(RegistrationPayment.method, func.sum(RegistrationPayment.amount_cents))
        .filter(RegistrationPayment.event_id == event_id, RegistrationPayment.status == CONFIRMED)
        .group_by(RegistrationPayment.method)
        .all()
    )
    found = {m: int(total or 0) for m, total in rows}
    return [(METHODS.get(m, m), found[m]) for m in METHODS if found.get(m)]


def methods_by_registration(db: Session, event_id: int) -> dict[int, list[str]]:
    """Con cosa ha pagato ognuno (etichette, senza ripetizioni)."""
    out: dict[int, list[str]] = {}
    rows = (
        db.query(RegistrationPayment.registration_id, RegistrationPayment.method)
        .filter(RegistrationPayment.event_id == event_id, RegistrationPayment.status == CONFIRMED)
        .order_by(RegistrationPayment.id)
        .all()
    )
    for reg_id, method in rows:
        label = METHODS.get(method, method)
        if label not in out.setdefault(reg_id, []):
            out[reg_id].append(label)
    return out


# ---------------------------------------------------------------------------
# Scrittura
# ---------------------------------------------------------------------------


def _freeze_legacy(db: Session, reg: EventRegistration) -> None:
    """Prima modifica su un'iscrizione già "paid" senza righe: mette per iscritto quell'incasso."""
    if reg.paid_amount_cents is not None:
        return
    total = reg.total_amount_cents or 0
    if reg.payment_status == "paid" and total > 0:
        db.add(
            RegistrationPayment(
                event_id=reg.event_id, registration_id=reg.id, amount_cents=total,
                method="nexi" if (reg.payment_reference or "").startswith("EVT") else "altro",
                status=CONFIRMED, legacy=True, confirmed_at=reg.created_at or _now(),
                note="Pagamento registrato in precedenza",
            )
        )
        db.flush()
        reg.paid_amount_cents = total
    else:
        reg.paid_amount_cents = 0


def refresh(db: Session, reg: EventRegistration) -> None:
    """Ricalcola ricevuto e stato dalle righe confermate."""
    db.flush()
    got = (
        db.query(func.coalesce(func.sum(RegistrationPayment.amount_cents), 0))
        .filter(RegistrationPayment.registration_id == reg.id, RegistrationPayment.status == CONFIRMED)
        .scalar()
    )
    reg.paid_amount_cents = int(got or 0)
    claim = open_claim(db, reg.id)
    reg.payment_claim = claim.method if claim else None
    total = reg.total_amount_cents or 0
    if reg.paid_amount_cents > 0:
        reg.payment_status = "paid" if reg.paid_amount_cents >= total else "partial"
    elif reg.payment_status in ("paid", "partial"):
        reg.payment_status = "pending" if total > 0 or svc.pays_later(reg.event) else None
    db.flush()


def add_payment(
    db: Session,
    reg: EventRegistration,
    amount_cents: int | None,
    method: str,
    *,
    by_label: str | None = None,
    by_user_id: int | None = None,
    note: str | None = None,
) -> RegistrationPayment:
    """Incasso registrato dallo staff. `amount_cents` None = tutto quello che manca."""
    if method not in METHODS or method == "nexi":
        raise PaymentError("Metodo di pagamento non valido.")
    _freeze_legacy(db, reg)
    if amount_cents is None:
        amount_cents = svc.missing_cents(reg)
        if amount_cents <= 0:
            raise PaymentError("Non manca niente: è già tutto pagato.")
    if amount_cents <= 0:
        raise PaymentError("L'importo deve essere maggiore di zero.")
    if amount_cents > MAX_AMOUNT_CENTS:
        raise PaymentError("Importo troppo alto: controlla di averlo scritto bene.")
    row = RegistrationPayment(
        event_id=reg.event_id, registration_id=reg.id, amount_cents=amount_cents, method=method,
        status=CONFIRMED, by_label=(by_label or "")[:160] or None, by_user_id=by_user_id,
        note=(note or "")[:300] or None, confirmed_at=_now(),
    )
    db.add(row)
    # chi aveva scritto "ho pagato" ora è a posto: la dichiarazione non serve più
    for claim in payments(db, reg.id, (CLAIMED,)):
        claim.status = REJECTED
        claim.note = "Sostituito dall'incasso registrato dallo staff"
    refresh(db, reg)
    return row


def _drop_ledger_entry(db: Session, row: RegistrationPayment) -> None:
    entry = db.query(LedgerEntry).filter(
        LedgerEntry.source == "evento_online", LedgerEntry.source_ref == ledger_ref(row)
    ).first()
    if entry is None:
        return
    if entry.receipt_number:
        raise PaymentError("Per questo pagamento è già stata emessa una ricevuta: correggilo in contabilità.")
    db.delete(entry)


def ledger_ref(row: RegistrationPayment) -> str:
    return f"er:{row.registration_id}" if row.legacy else f"ep:{row.id}"


def remove_payment(db: Session, reg: EventRegistration, row: RegistrationPayment) -> None:
    """Annulla un incasso segnato per sbaglio (non quelli incassati davvero da Nexi)."""
    if row.registration_id != reg.id or row.status != CONFIRMED:
        raise PaymentError("Pagamento non trovato.")
    if row.method == "nexi" and not row.legacy:
        raise PaymentError(
            "Pagato con carta: i soldi sono arrivati davvero. Un rimborso si fa dal pannello Nexi "
            "e si registra in contabilità."
        )
    _drop_ledger_entry(db, row)
    db.delete(row)
    refresh(db, reg)


def mark_unpaid(db: Session, reg: EventRegistration) -> None:
    """"Non pagato": annulla tutti gli incassi segnati a mano."""
    _freeze_legacy(db, reg)
    for row in payments(db, reg.id, (CONFIRMED,)):
        remove_payment(db, reg, row)
    reg.payment_status = "pending"
    db.flush()


def set_total(db: Session, reg: EventRegistration, total_cents: int | None) -> None:
    """Cambia l'importo dovuto (es. aggiunge il pranzo): chi aveva pagato risulta "ha pagato meno"."""
    if (total_cents or 0) == (reg.total_amount_cents or 0):
        return
    _freeze_legacy(db, reg)
    reg.total_amount_cents = total_cents or None
    refresh(db, reg)
    if (total_cents or 0) > 0 and not reg.payment_status:
        reg.payment_status = "pending"


# --- dichiarazioni ("ho pagato con PayPal") ----------------------------------


def claim_payment(db: Session, reg: EventRegistration, method: str) -> RegistrationPayment:
    if method not in ("paypal", "satispay", "bonifico"):
        raise PaymentError("Metodo di pagamento non valido.")
    missing = svc.missing_cents(reg)
    if missing <= 0:
        raise PaymentError("La tua iscrizione risulta già pagata.")
    _freeze_legacy(db, reg)
    row = open_claim(db, reg.id)
    if row is None:
        row = RegistrationPayment(
            event_id=reg.event_id, registration_id=reg.id, amount_cents=missing, method=method, status=CLAIMED
        )
        db.add(row)
    row.method, row.amount_cents = method, missing
    refresh(db, reg)
    return row


def confirm_claim(
    db: Session, reg: EventRegistration, row: RegistrationPayment, amount_cents: int | None = None,
    by_label: str | None = None,
) -> None:
    if row.registration_id != reg.id or row.status != CLAIMED:
        raise PaymentError("Questa segnalazione è già stata gestita.")
    if amount_cents is not None:
        if not 0 < amount_cents <= MAX_AMOUNT_CENTS:
            raise PaymentError("Importo non valido.")
        row.amount_cents = amount_cents
    _freeze_legacy(db, reg)
    row.status, row.confirmed_at, row.by_label = CONFIRMED, _now(), (by_label or "")[:160] or None
    refresh(db, reg)


def reject_claim(db: Session, reg: EventRegistration, row: RegistrationPayment, by_label: str | None = None) -> None:
    if row.registration_id != reg.id or row.status != CLAIMED:
        raise PaymentError("Questa segnalazione è già stata gestita.")
    row.status, row.by_label = REJECTED, (by_label or "")[:160] or None
    refresh(db, reg)


# --- carta (Nexi) ------------------------------------------------------------


def start_card_payment(db: Session, reg: EventRegistration, reference: str) -> int:
    """Prepara un pagamento con carta di quello che manca. Restituisce i centesimi."""
    amount = svc.missing_cents(reg)
    if amount <= 0:
        raise PaymentError("Non c'è niente da pagare.")
    db.add(
        RegistrationPayment(
            event_id=reg.event_id, registration_id=reg.id, amount_cents=amount, method="nexi",
            status=STARTED, reference=reference,
        )
    )
    reg.payment_reference = reference
    if reg.payment_status not in ("partial", "paid"):
        reg.payment_status = "pending"
    db.flush()
    return amount


def find_by_reference(db: Session, reference: str | None) -> EventRegistration | None:
    """Iscrizione di un codTrans Nexi (anche di un tentativo precedente all'ultimo)."""
    if not reference:
        return None
    row = db.query(RegistrationPayment).filter(RegistrationPayment.reference == reference).first()
    if row is not None:
        return db.query(EventRegistration).filter(EventRegistration.id == row.registration_id).first()
    return db.query(EventRegistration).filter(EventRegistration.payment_reference == reference).first()


def confirm_card_payment(
    db: Session, reg: EventRegistration, reference: str | None, amount_cents: int | None = None
) -> bool:
    """Esito positivo di Nexi. True solo la prima volta (ritorno dal browser + notifica arrivano in due)."""
    if amount_cents is not None and amount_cents <= 0:
        amount_cents = None
    row = None
    if reference:
        row = db.query(RegistrationPayment).filter(RegistrationPayment.reference == reference).first()
    if row is None:
        if reg.payment_status == "paid":
            return False
        _freeze_legacy(db, reg)
        amount = amount_cents or svc.missing_cents(reg)
        if amount <= 0:
            reg.payment_status = "paid"
            db.commit()
            return True
        db.add(
            RegistrationPayment(
                event_id=reg.event_id, registration_id=reg.id, amount_cents=amount, method="nexi",
                status=CONFIRMED, reference=reference, confirmed_at=_now(),
            )
        )
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            return False
    else:
        values: dict[str, Any] = {"status": CONFIRMED, "confirmed_at": _now()}
        if amount_cents:
            values["amount_cents"] = amount_cents
        changed = (
            db.query(RegistrationPayment)
            .filter(RegistrationPayment.id == row.id, RegistrationPayment.status != CONFIRMED)
            .update(values, synchronize_session=False)
        )
        if not changed:
            return False
        db.expire(row)
        _freeze_legacy(db, reg)
    refresh(db, reg)
    db.commit()
    return True


def fail_card_payment(db: Session, reg: EventRegistration, reference: str | None) -> None:
    """Carta rifiutata o annullata. Chi si è solo segnato tiene il posto e può riprovare."""
    if reference:
        db.query(RegistrationPayment).filter(
            RegistrationPayment.reference == reference, RegistrationPayment.status == STARTED
        ).update({"status": REJECTED}, synchronize_session=False)
    if reg.payment_status not in ("paid", "partial") and not svc.pays_later(reg.event) and not reg.payment_claim:
        reg.payment_status = "failed"
    db.commit()


# --- quota decisa dopo --------------------------------------------------------


def apply_new_price(db: Session, event: Event, new_cents: int | None) -> tuple[int, int]:
    """Cambia la quota base e aggiorna chi non ha ancora dato niente.

    Restituisce (aggiornati, lasciati com'erano perché avevano già pagato qualcosa).
    La differenza si somma all'importo di ciascuno: opzioni e sconti a mano restano.
    """
    old, new = event.event_price_cents or 0, new_cents or 0
    event.event_price_cents = new_cents or None
    if old == new:
        return 0, 0
    updated = kept = 0
    for reg in db.query(EventRegistration).filter(EventRegistration.event_id == event.id).all():
        if svc.received_cents(reg) > 0 or reg.payment_status == "paid" or reg.payment_claim:
            kept += 1
            continue
        set_total(db, reg, max(0, (reg.total_amount_cents or 0) - old + new))
        updated += 1
    return updated, kept


# ---------------------------------------------------------------------------
# Metodi proposti agli iscritti
# ---------------------------------------------------------------------------


def configured_methods(org: Organization | None, card_available: bool) -> list[str]:
    """Metodi pronti all'uso per la società (dati compilati in Impostazioni)."""
    ready = {
        "nexi": card_available,
        "paypal": bool(org and (org.pay_paypal or "").strip()),
        "satispay": bool(org and (org.pay_satispay or "").strip()),
        "bonifico": bool(org and (org.iban or "").strip()),
        "contanti": True,
    }
    return [m for m in PUBLIC_METHODS if ready[m]]


def event_methods(event: Event, org: Organization | None, card_available: bool) -> list[str]:
    """Metodi mostrati per questo evento. Senza scelta: solo carta se si paga subito (e la carta
    c'è), altrimenti tutti quelli digitali configurati."""
    ready = configured_methods(org, card_available)
    chosen = [m for m in (event.pay_methods or "").split(",") if m in PUBLIC_METHODS]
    if chosen:
        return [m for m in ready if m in chosen]
    if "nexi" in ready and not svc.pays_later(event):
        return ["nexi"]
    return [m for m in ready if m != "contanti"]


_HANDLE_RE = re.compile(r"^[A-Za-z0-9.]{3,40}$")


def normalize_paypal(raw: str | None) -> str | None:
    """Accetta link PayPal.me, link di raccolta, email dell'account o nome PayPal.me. ValueError se altro."""
    text = (raw or "").strip()
    if not text:
        return None
    if "@" in text and "/" not in text and " " not in text:
        return text
    if _HANDLE_RE.match(text) and "paypal" not in text.lower():
        return f"https://www.paypal.com/paypalme/{text}"
    if "://" not in text:
        text = "https://" + text
    host = (urlparse(text).hostname or "").lower()
    if urlparse(text).scheme != "https" or not (
        host in ("paypal.me", "paypal.com") or host.endswith((".paypal.com", ".paypal.me"))
    ):
        raise ValueError("PayPal: scrivi il link PayPal.me, l'email dell'account o il link di una raccolta PayPal.")
    return text


def paypal_link(org: Organization | None, amount_cents: int, item: str) -> tuple[str, bool] | None:
    """(link, importo già compilato). None se PayPal non è configurato."""
    raw = ((org.pay_paypal if org else "") or "").strip()
    if not raw:
        return None
    amount = f"{amount_cents / 100:.2f}"
    if "@" in raw and "://" not in raw:
        params = {
            "cmd": "_xclick", "business": raw, "item_name": item[:120], "amount": amount,
            "currency_code": "EUR", "no_shipping": "1", "charset": "utf-8",
        }
        return "https://www.paypal.com/cgi-bin/webscr?" + urlencode(params), True
    parsed = urlparse(raw)
    host, path = (parsed.hostname or "").lower(), parsed.path.strip("/")
    handle = None
    if host.endswith("paypal.me"):
        handle = path.split("/")[0]
    elif path.lower().startswith("paypalme/"):
        handle = path.split("/")[1]
    if handle:
        return f"https://www.paypal.com/paypalme/{quote(handle)}/{amount}EUR", True
    return raw, False  # raccolta (pool) o altro link: l'importo lo scrive chi paga


# ---------------------------------------------------------------------------
# WhatsApp
# ---------------------------------------------------------------------------


def wa_number(phone: str | None) -> str | None:
    """Numero per wa.me: solo cifre con prefisso internazionale. None se non è un cellulare plausibile."""
    text = re.sub(r"[^\d+]", "", phone or "")
    if text.startswith("+"):
        digits = text[1:]
    elif text.startswith("00"):
        digits = text[2:]
    elif text.startswith("39") and len(text) == 12:
        digits = text
    else:
        digits = "39" + text if text.startswith("3") and 9 <= len(text) <= 10 else ""
    digits = digits.replace("+", "")
    return digits if 9 <= len(digits) <= 15 else None


def wa_link(phone: str | None, text: str = "") -> str | None:
    number = wa_number(phone)
    if not number:
        return None
    return f"https://wa.me/{number}" + (f"?text={quote(text)}" if text else "")


def wa_share(text: str) -> str:
    return f"https://wa.me/?text={quote(text)}"


def normalize_whatsapp_group(raw: str | None) -> str | None:
    """Link d'invito a un gruppo WhatsApp. ValueError se è un altro indirizzo."""
    text = (raw or "").strip()
    if not text:
        return None
    if "://" not in text:
        text = "https://" + text
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in ("chat.whatsapp.com", "wa.me", "whatsapp.com", "www.whatsapp.com"):
        raise ValueError("Gruppo WhatsApp: incolla il link d'invito, comincia con https://chat.whatsapp.com/")
    return text[:255]
