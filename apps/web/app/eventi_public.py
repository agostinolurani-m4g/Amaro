"""Eventi, lato partecipante: la pagina personale fa da "accesso" senza password.

Dal link personale `/eventi/{slug}/pass/{token}` (pagina in `giornata_public.py`) l'iscritto paga,
entra nel gruppo WhatsApp, segna partenza e arrivo, manda foto e il link Strava. Qui le azioni di
quella pagina, il recupero del link via email e la pagina pubblica dei tempi.
"""
from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import Session
from starlette.datastructures import FormData, UploadFile

from . import content
from .config import settings
from .database import DEFAULT_ORG_ID, get_session
from .gestionale import eventi_messaggi as msg
from .gestionale import eventi_pagamenti as pag
from .gestionale import eventi_service as svc
from .gestionale import giornata_service as gs
from .gestionale.models import Organization
from .gestionale.models_eventi import EventPhoto
from .giornata_public import EMAIL_RE, _find_registration_by_pass, _get_event, _page, abs_url, pass_path, raw_form
from .models import Event, EventRegistration

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_PHOTOS_PER_PERSON = 10
SESSION_KEY = "event_pass"
_FIND_COOLDOWN = 600.0  # secondi tra due email "ritrova la tua pagina" allo stesso indirizzo
_find_sent: dict[tuple[int, str], float] = {}

logistics_lines = msg.logistics_lines


# ---------------------------------------------------------------------------
# Aiuti
# ---------------------------------------------------------------------------


def organization(db: Session, event: Event) -> Organization | None:
    return db.get(Organization, event.organization_id)


def card_available(event: Event) -> bool:
    """Il conto Nexi è uno solo, quello della società n. 1."""
    from . import main

    return bool(main.nexi_client) and event.organization_id == DEFAULT_ORG_ID


def payment_methods(db: Session, event: Event) -> list[str]:
    return pag.event_methods(event, organization(db, event), card_available(event))


def remember_registration(request: Request, event: Event, reg: EventRegistration) -> None:
    """Lo stesso telefono ritrova la sua pagina dalla scheda dell'evento (cookie di sessione firmato)."""
    known = dict(request.session.get(SESSION_KEY) or {})
    known[str(event.id)] = gs.ensure_pass_token(reg)
    request.session[SESSION_KEY] = dict(list(known.items())[-5:])


def remembered_path(request: Request, db: Session, event: Event) -> str | None:
    token = (request.session.get(SESSION_KEY) or {}).get(str(event.id))
    reg = _find_registration_by_pass(db, event, token)
    return pass_path(event, reg) if reg else None


def send_signup_email(background: BackgroundTasks, request: Request, event: Event, reg: EventRegistration) -> None:
    if not EMAIL_RE.match(reg.email or ""):
        return
    subject, body = msg.signup_email(event, reg, abs_url(request, ""))
    background.add_task(msg.send_simple, event.organization_id, reg.email, subject, body)


def event_photos(db: Session, event_id: int) -> list[EventPhoto]:
    return (
        db.query(EventPhoto)
        .filter(EventPhoto.event_id == event_id, EventPhoto.approved.is_(True))
        .order_by(EventPhoto.id)
        .all()
    )


def event_page_context(request: Request, db: Session, event: Event) -> dict[str, Any]:
    """Variabili della scheda pubblica dell'evento: info pratiche, foto, "ritrova la tua pagina"."""
    cover = (event.cover_image_url or "").strip()
    return {
        "day": msg.long_date(event.date).capitalize(),
        "when": msg.when_text(event),
        "where": msg.where_text(event),
        "program": msg.program(event),
        "bring": msg.bring_items(event),
        "contact_wa": pag.wa_link(event.contact_phone),
        "has_logistics": msg.has_logistics(event),
        "event_photos": [p for p in event_photos(db, event.id) if p.photo.url != cover],  # la copertina è già in alto
        "pays_later": svc.pays_later(event),
        "my_page_url": remembered_path(request, db, event),
        "find_notice": request.query_params.get("ritrova") == "1",
        "share_image": abs_url(request, cover) if cover.startswith("/") else cover,
        "format_cents": svc.euro_text,
    }


def _own(db: Session, slug: str, token: str) -> tuple[Event, EventRegistration]:
    event = db.query(Event).filter_by(slug=slug).first()
    reg = _find_registration_by_pass(db, event, token) if event else None
    if not event or not reg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pagina non trovata")
    return event, reg


def _back(event: Event, reg: EventRegistration, query: str = "", anchor: str = "") -> RedirectResponse:
    url = pass_path(event, reg) + (f"?{query}" if query else "") + (f"#{anchor}" if anchor else "")
    return RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)


# Messaggi della pagina personale (?ok=… / ?no=…): solo codici, mai testo libero dall'URL.
NOTICES = {
    "partito": "Partenza registrata. Buon giro!",
    "arrivato": "Arrivo registrato. Grande!",
    "annullato": "Passaggio annullato.",
    "dichiarato": "Grazie! Controlliamo il pagamento e ti confermiamo via email.",
    "foto": "Foto ricevuta, grazie! La pubblichiamo appena lo staff le dà un'occhiata.",
    "strava": "Link Strava salvato.",
}
ERRORS = {
    "chiuso": "Il pulsante funziona solo il giorno dell'evento.",
    "gia": "Questo passaggio era già registrato.",
    "prima": "Prima segna la partenza.",
    "niente": "Questo passaggio non si può annullare da qui: chiedi allo staff.",
    "pagato": "La tua iscrizione risulta già pagata.",
    "foto": "Non sono riuscito a leggere la foto: usa JPG, PNG o WEBP, massimo 15 MB.",
    "troppe": f"Hai già mandato {MAX_PHOTOS_PER_PERSON} foto: per le altre c'è il gruppo.",
    "strava": "Quel link non è di Strava: copia il link dell'attività dall'app (Condividi > Copia link).",
}


def self_state(db: Session, event: Event, statuses: list[gs.StationStatus]) -> dict[str, Any] | None:
    """Cosa mostrare per i pulsanti Parto / traguardo. None se l'evento non li usa."""
    if not event.self_checkin:
        return None
    start = next((s for s in statuses if s.station.timing_role == "partenza" and s.applies), None)
    finish = next((s for s in statuses if s.station.timing_role == "arrivo" and s.applies), None)
    if start is None or finish is None:
        return None
    elapsed = gs.elapsed_for(statuses)
    return {
        "open": gs.self_open(event),
        "started": gs.rome_hm(start.mark.at) if start.mark else "",
        "finished": gs.rome_hm(finish.mark.at) if finish.mark else "",
        "elapsed": gs.format_elapsed(elapsed) if elapsed else "",
        "can_undo": gs.self_undo_role(statuses),
        "ask_position": msg.event_coords(event) is not None,
    }


def page_context(request: Request, db: Session, event: Event, reg: EventRegistration,
                 statuses: list[gs.StationStatus]) -> dict[str, Any]:
    """Variabili della pagina personale, oltre a quelle del pass."""
    from . import main

    params = request.query_params
    today = gs.to_rome(gs.utcnow()).date()  # type: ignore[union-attr]
    pay_open = event.payments_open or not svc.pays_later(event)
    mine = db.query(EventPhoto).filter(EventPhoto.event_id == event.id, EventPhoto.registration_id == reg.id)
    return {
        "notice": NOTICES.get(params.get("ok") or ""),
        "problem": ERRORS.get(params.get("no") or ""),
        "welcome": params.get("benvenuto") == "1",
        "missing": svc.missing_cents(reg),
        "received": svc.received_cents(reg),
        "pay_open": pay_open,
        "pays_later": svc.pays_later(event),
        "by_card": "nexi" in payment_methods(db, event),
        "claim_label": pag.METHODS.get(reg.payment_claim or "", ""),
        "giro": self_state(db, event, statuses),
        "when": msg.when_text(event),
        "where": msg.where_text(event),
        "program": msg.program(event),
        "bring": msg.bring_items(event),
        "tracks": main.event_route_gpx_bootstrap(request, event),
        "contact_wa": pag.wa_link(event.contact_phone),
        "after_start": bool(event.date and today >= event.date),
        "my_photos": mine.count(),
        "max_photos": MAX_PHOTOS_PER_PERSON,
    }


# ---------------------------------------------------------------------------
# Pagare
# ---------------------------------------------------------------------------


def _full_without(db: Session, event: Event, reg: EventRegistration) -> bool:
    """Pagamento fallito = posto liberato: se intanto l'evento si è riempito non si può più pagare."""
    from . import main

    return reg.payment_status == "failed" and main._event_registration_is_full(db, event)


@router.get("/eventi/{slug}/pass/{token}/paga", response_class=HTMLResponse)
def pay_page(request: Request, slug: str, token: str, db: Session = Depends(get_session)):  # type: ignore[no-untyped-def]
    event, reg = _own(db, slug, token)
    org = organization(db, event)
    missing = svc.missing_cents(reg)
    name = f"{reg.first_name or ''} {reg.last_name or ''}".strip()
    reason = f"{event.title} - {name}"[:120]
    satispay = ((org.pay_satispay if org else "") or "").strip()
    return _page(
        request,
        "evento_paga.html",
        {
            "event": event,
            "reg": reg,
            "page_url": pass_path(event, reg),
            "missing": missing,
            "received": svc.received_cents(reg),
            "open": event.payments_open or not svc.pays_later(event),
            "full": _full_without(db, event, reg),
            "methods": payment_methods(db, event) if missing else [],
            "paypal": pag.paypal_link(org, missing, reason) if missing else None,
            "satispay": satispay,
            "satispay_is_link": satispay.lower().startswith("https://"),
            "iban": ((org.iban if org else "") or "").strip(),
            "iban_owner": org.display_name if org else "",
            "reason": reason,
            "claim_label": pag.METHODS.get(reg.payment_claim or "", ""),
            "deadline": msg.long_date(event.payment_deadline) if event.payment_deadline else "",
            "euro": svc.euro_text,
        },
    )


def _payable(db: Session, event: Event, reg: EventRegistration, method: str) -> bool:
    return (
        svc.missing_cents(reg) > 0
        and (event.payments_open or not svc.pays_later(event))
        and method in payment_methods(db, event)
        and not _full_without(db, event, reg)
    )


@router.post("/eventi/{slug}/pass/{token}/carta", response_class=HTMLResponse)
def pay_card(request: Request, slug: str, token: str, db: Session = Depends(get_session)):  # type: ignore[no-untyped-def]
    from . import main

    event, reg = _own(db, slug, token)
    if not _payable(db, event, reg, "nexi"):
        return _back(event, reg)
    client = main._require_nexi_client()
    ref = main.build_payment_reference("EVT")
    amount = pag.start_card_payment(db, reg, ref)
    db.commit()
    payment = client.prepare_payment(
        amount_cents=amount,
        order_id=ref,
        description=f"Iscrizione evento {event.title}",
        email=reg.email or None,
        success_url=f"{settings.nexipay_success_url}?ref={ref}",
        failure_url=f"{settings.nexipay_failure_url}?ref={ref}",
        notify_url=main._membership_notify_url(),
    )
    return _page(
        request,
        "event_payment.html",
        {
            "event": event,
            "event_date": event.date.strftime("%d/%m/%Y") if event.date else None,
            "total": main.format_price(amount),
            "payment": payment,
            "back_url": pass_path(event, reg) + "/paga",
        },
    )


@router.post("/eventi/{slug}/pass/{token}/ho-pagato")
def pay_claim(slug: str, token: str, form: FormData = Depends(raw_form), db: Session = Depends(get_session)):  # type: ignore[no-untyped-def]
    event, reg = _own(db, slug, token)
    method = str(form.get("metodo") or "")
    if not _payable(db, event, reg, method):
        return _back(event, reg, "no=pagato" if svc.missing_cents(reg) <= 0 else "")
    try:
        pag.claim_payment(db, reg, method)
    except pag.PaymentError:
        db.rollback()
        return _back(event, reg)
    db.commit()
    return _back(event, reg, "ok=dichiarato")


# ---------------------------------------------------------------------------
# Parto / traguardo
# ---------------------------------------------------------------------------


def _position(form: FormData) -> tuple[float, float] | None:
    try:
        return msg.parse_coords(f"{form.get('lat') or ''}, {form.get('lng') or ''}")
    except ValueError:
        return None


@router.post("/eventi/{slug}/pass/{token}/passaggio")
def self_mark(slug: str, token: str, form: FormData = Depends(raw_form), db: Session = Depends(get_session)):  # type: ignore[no-untyped-def]
    """La posizione serve solo a misurare la distanza dal ritrovo: si salva la distanza, non il punto."""
    event, reg = _own(db, slug, token)
    role = str(form.get("ruolo") or "")
    if role not in ("partenza", "arrivo"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Passaggio non valido")
    point, here = msg.event_coords(event), _position(form)
    distance = msg.distance_m(point, here) if point and here else None
    try:
        gs.self_mark(db, event, reg, role, distance)
    except gs.SelfMarkError as exc:
        db.rollback()
        return _back(event, reg, f"no={exc.code}", "giro")
    db.commit()
    return _back(event, reg, "ok=partito" if role == "partenza" else "ok=arrivato", "giro")


@router.post("/eventi/{slug}/pass/{token}/passaggio-annulla")
def self_unmark(slug: str, token: str, db: Session = Depends(get_session)):  # type: ignore[no-untyped-def]
    event, reg = _own(db, slug, token)
    if not gs.self_undo(db, event, reg):
        return _back(event, reg, "no=niente", "giro")
    db.commit()
    return _back(event, reg, "ok=annullato", "giro")


# ---------------------------------------------------------------------------
# Foto e Strava
# ---------------------------------------------------------------------------


@router.post("/eventi/{slug}/pass/{token}/foto")
def self_photo(slug: str, token: str, form: FormData = Depends(raw_form), db: Session = Depends(get_session)):  # type: ignore[no-untyped-def]
    event, reg = _own(db, slug, token)
    if not event.participant_photos:
        return _back(event, reg)
    uploads = [u for u in form.getlist("foto") if isinstance(u, UploadFile) and u.filename]
    have = db.query(func.count(EventPhoto.id)).filter(EventPhoto.registration_id == reg.id).scalar() or 0
    room = MAX_PHOTOS_PER_PERSON - have
    if room <= 0:
        return _back(event, reg, "no=troppe", "foto")
    saved = 0
    author = f"{(reg.first_name or '').strip()} {(reg.last_name or '').strip()[:1]}".strip()
    for upload in uploads[:room]:
        data = upload.file.read(content.MAX_PHOTO_BYTES + 1)
        try:
            photo = content.create_photo(db, data, upload.filename, source="event")
        except content.PhotoError:
            continue
        db.add(EventPhoto(event_id=event.id, photo_id=photo.id, registration_id=reg.id, author=author or None))
        saved += 1
    db.commit()
    return _back(event, reg, "ok=foto" if saved else "no=foto", "foto")


def normalize_strava(raw: str | None) -> str | None:
    text = (raw or "").strip()
    if not text:
        return None
    if "://" not in text:
        text = "https://" + text
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in ("strava.com", "www.strava.com", "m.strava.com", "strava.app.link"):
        raise ValueError("Link Strava non valido")
    return text[:255]


@router.post("/eventi/{slug}/pass/{token}/strava")
def self_strava(slug: str, token: str, form: FormData = Depends(raw_form), db: Session = Depends(get_session)):  # type: ignore[no-untyped-def]
    event, reg = _own(db, slug, token)
    try:
        reg.strava_url = normalize_strava(str(form.get("strava_url") or ""))
    except ValueError:
        return _back(event, reg, "no=strava", "foto")
    db.commit()
    return _back(event, reg, "ok=strava", "foto")


# ---------------------------------------------------------------------------
# Ritrova la tua pagina, tempi
# ---------------------------------------------------------------------------


@router.post("/eventi/{slug}/ritrova")
def find_my_page(  # type: ignore[no-untyped-def]
    request: Request,
    slug: str,
    background: BackgroundTasks,
    form: FormData = Depends(raw_form),
    db: Session = Depends(get_session),
):
    """Rimanda il link via email. La risposta è sempre la stessa: non dice chi è iscritto."""
    event = _get_event(db, slug)
    email = str(form.get("email") or "").strip().lower()
    now = time.monotonic()
    for key in [k for k, at in _find_sent.items() if now - at > _FIND_COOLDOWN]:
        _find_sent.pop(key, None)
    if EMAIL_RE.match(email) and (event.id, email) not in _find_sent:
        regs = (
            db.query(EventRegistration)
            .filter(EventRegistration.event_id == event.id, func.lower(EventRegistration.email) == email)
            .all()
        )
        if regs:
            _find_sent[(event.id, email)] = now
            base = abs_url(request, "")
            for reg in regs:
                gs.ensure_pass_token(reg)
            db.commit()
            lines = ["Ciao,", "", f"ecco la tua pagina personale per {event.title}:", ""]
            for reg in regs:
                who = f"{reg.first_name or ''} {reg.last_name or ''}".strip()
                lines += [f"{who}: {msg.page_url(base, event, reg)}"]
            lines += ["", "Se non hai chiesto tu questo link ignora il messaggio."]
            background.add_task(
                msg.send_simple, event.organization_id, regs[0].email.strip(),
                f"{event.title}: la tua pagina", "\n".join(lines),
            )
    return RedirectResponse(f"/eventi/{event.slug}?ritrova=1#la-tua-pagina", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/eventi/{slug}/tempi", response_class=HTMLResponse)
def public_results(request: Request, slug: str, db: Session = Depends(get_session)):  # type: ignore[no-untyped-def]
    event = _get_event(db, slug)
    if not event.results_public:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tempi non pubblicati")
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in gs.results(db, event):
        reg = row["reg"]
        rows = groups.setdefault(gs.route_name(event, reg, row["choices"]) or "Tutti", [])
        rows.append(
            {
                "position": len(rows) + 1,
                "name": f"{(reg.first_name or '').strip()} {(reg.last_name or '').strip()[:1]}".strip(". ") or "—",
                "elapsed": row["elapsed_text"],
                "start": gs.rome_hm(row["start"]),
                "finish": gs.rome_hm(row["finish"]),
                "strava": reg.strava_url,
            }
        )
    return _page(request, "evento_tempi.html", {"event": event, "groups": groups, "when": msg.long_date(event.date)})
