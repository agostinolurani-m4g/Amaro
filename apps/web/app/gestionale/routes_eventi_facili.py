"""Eventi "facili": crearne uno in un minuto, info pratiche e foto, gruppo WhatsApp, pagamenti.

- `/eventi/rapido`: modulo corto (gli eventi piccoli, uno ogni due mesi). Il modulo completo resta
  in `routes_eventi.py`.
- `/eventi/{id}/info`: ritrovo, programma, contatti, gruppo WhatsApp, foto, cosa può fare l'iscritto.
- `/eventi/{id}/pagamenti`: "prima vi segnate, poi pagate": quota definitiva, apertura, solleciti,
  verifica di chi ha scritto "ho pagato".
"""
from __future__ import annotations

from types import SimpleNamespace

from fastapi import APIRouter, BackgroundTasks, Depends

from ..models import Event, EventRegistration, EventWaitlistEntry
from . import eventi_messaggi as msg
from . import eventi_pagamenti as pag
from . import eventi_service as svc
from . import giornata_service as gs
from .core import (
    PREFIX,
    Ctx,
    GestionaleError,
    form_flag,
    form_text,
    get_ctx,
    not_found,
    parse_date,
    parse_euro,
    parse_int,
    public_base,
    slugify,
    unique_slug,
)
from .models_eventi import EventPhoto, RegistrationPayment
from .models_giornata import EventOptionChoice, EventOptionGroup, EventStation
from .routes_contenuti import _save_uploads_as_photos, _uploaded_files

router = APIRouter(prefix=PREFIX, include_in_schema=False)

_LONG = 20000
MAX_FILES = 40


def _event(ctx: Ctx, event_id: int) -> Event:
    event = ctx.db.query(Event).filter(Event.id == event_id).first()
    if event is None:
        raise not_found("Evento")
    return event


def _regs(ctx: Ctx, event: Event) -> list[EventRegistration]:
    regs = ctx.db.query(EventRegistration).filter(EventRegistration.event_id == event.id).all()
    return sorted(regs, key=lambda r: ((r.last_name or "").lower(), (r.first_name or "").lower(), r.id))


def _nav(ctx: Ctx, event: Event) -> dict:
    return {
        "active": "eventi",
        "event": event,
        "waitlist_count": ctx.db.query(EventWaitlistEntry).filter(EventWaitlistEntry.event_id == event.id).count(),
    }


def _name(reg: EventRegistration) -> str:
    return f"{reg.first_name or ''} {reg.last_name or ''}".strip() or f"Iscrizione {reg.id}"


def _card_available(event: Event) -> bool:
    from .. import eventi_public

    return eventi_public.card_available(event)


async def _add_photos(ctx: Ctx, event: Event, form) -> tuple[int, list[str]]:  # type: ignore[no-untyped-def]
    uploads = _uploaded_files(form, "photos")
    if not uploads:
        return 0, []
    saved, errors = await _save_uploads_as_photos(ctx, uploads, source="event")
    for photo in saved:
        ctx.db.add(EventPhoto(event_id=event.id, photo_id=photo.id, approved=True))
    if saved and not event.cover_image_url:
        event.cover_image_url = saved[0].url
    ctx.db.flush()
    return len(saved), errors


# ---------------------------------------------------------------------------
# Info pratiche: campi in comune tra modulo rapido e scheda
# ---------------------------------------------------------------------------


def _parse_info(form) -> tuple[dict, list[str]]:  # type: ignore[no-untyped-def]
    errors: list[str] = []
    values: dict = {
        "meeting_point": form_text(form, "meeting_point", 200),
        "location_map_url": form_text(form, "location_map_url", 255),
        "program_text": form_text(form, "program_text", _LONG),
        "bring_text": form_text(form, "bring_text", _LONG),
        "contact_name": form_text(form, "contact_name", 120),
        "contact_phone": form_text(form, "contact_phone", 40),
    }
    raw_time = form_text(form, "meeting_time", 8)
    try:
        values["meeting_time"] = svc.normalize_time(raw_time) if raw_time else None
    except ValueError as exc:
        values["meeting_time"] = raw_time
        errors.append(str(exc))
    raw_coords = form_text(form, "meeting_coords", 60)
    values["meeting_coords"] = raw_coords
    try:
        msg.parse_coords(raw_coords)
    except ValueError as exc:
        errors.append(str(exc))
    if svc.unsafe_url(values["location_map_url"]):
        errors.append("Link della mappa: indirizzo non valido.")
    raw_group = form_text(form, "whatsapp_url", 255)
    values["whatsapp_url"] = raw_group
    try:
        values["whatsapp_url"] = pag.normalize_whatsapp_group(raw_group)
    except ValueError as exc:
        errors.append(str(exc))
    return values, errors


# ---------------------------------------------------------------------------
# Nuovo evento, versione corta
# ---------------------------------------------------------------------------

PAY_CHOICES = [
    (svc.PAY_LATER, "Prima ci si segna, poi si paga", "Vedi quanti siete, prenoti e poi apri i pagamenti."),
    (svc.PAY_ONLINE, "Si paga subito", "L'iscrizione vale quando è pagata."),
    ("gratis", "È gratis", "Ci si segna e basta."),
]


def _quick_page(ctx: Ctx, values=None, errors: list[str] | None = None):  # type: ignore[no-untyped-def]
    return ctx.render(
        "eventi_rapido.html",
        status_code=400 if errors else 200,
        active="eventi",
        v=values or SimpleNamespace(pay=svc.PAY_LATER, price=None, lunch_price=None),
        errors=errors or [],
        pay_choices=PAY_CHOICES,
    )


@router.get("/eventi/rapido")
def evento_rapido(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    return _quick_page(ctx)


@router.post("/eventi/rapido")
async def evento_rapido_crea(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    form = await ctx.form(max_files=MAX_FILES)
    info, errors = _parse_info(form)
    values = {
        "title": form_text(form, "title", 160),
        "description": form_text(form, "description", _LONG),
        "location": form_text(form, "location", 120),
    }
    pay = form.get("pay") if form.get("pay") in {k for k, _, _ in PAY_CHOICES} else svc.PAY_LATER
    extra: dict = {"routes": form_text(form, "routes", 2000), "timing": form_flag(form, "timing"),
                   "lunch": form_flag(form, "lunch"), "pack": form_flag(form, "pack"), "pay": pay}
    if not values["title"]:
        errors.append("Manca il nome dell'evento.")
    if not values["location"]:
        errors.append("Manca il luogo.")
    try:
        values["date"] = parse_date(form.get("date"))
    except ValueError:
        values["date"] = None
    if values["date"] is None:
        errors.append("Manca la data, o non è valida.")
    for name, label in (("price", "Quota"), ("lunch_price", "Prezzo del pranzo")):
        try:
            extra[name] = parse_euro(form.get(name))
        except ValueError as exc:
            extra[name] = None
            errors.append(f"{label}: {exc}")
    try:
        values["registration_capacity"] = parse_int(form.get("registration_capacity"), minimum=1, maximum=100000)
    except ValueError as exc:
        values["registration_capacity"] = None
        errors.append(f"Posti: {exc}")
    if pay == svc.PAY_ONLINE and not extra["price"] and not (extra["lunch"] and extra["lunch_price"]):
        errors.append("Se si paga subito serve la quota.")
    if errors:
        return _quick_page(ctx, SimpleNamespace(**values, **info, **extra), errors)

    free = pay == "gratis"
    event = Event(
        **values, **info,
        activity="Evento",
        is_amaro_event=True,
        payment_mode=svc.PAY_ONLINE if free else pay,
        event_price_cents=None if free else (extra["price"] or None),
        require_first_name=True, require_last_name=True, require_email=True, require_phone=True,
        require_privacy_photo=True, require_privacy_other=True,
        medical_certificate_policy="none",
        participant_photos=True,
        self_checkin=extra["timing"],
    )
    event.description = event.description or ""
    event.slug = unique_slug(ctx.db, Event, slugify(values["title"], "evento"))
    ctx.db.add(event)
    ctx.db.flush()
    _quick_setup(ctx, event, extra, free)
    count, photo_errors = await _add_photos(ctx, event, form)
    ctx.audit("crea", "evento", event.id, f"{event.title} ({event.date:%d/%m/%Y}), modulo rapido")
    ctx.flash("Evento creato: è già sul sito e ci si può segnare. Qui sotto trovi il messaggio da girare.")
    for error in photo_errors:
        ctx.flash(error, "warn")
    return ctx.redirect(f"{PREFIX}/eventi/{event.id}/info")


def _quick_setup(ctx: Ctx, event: Event, extra: dict, free: bool) -> None:
    """Percorsi, pranzo e postazioni minime, così la lista staff è pronta all'uso."""
    db = ctx.db

    def group(label: str, kind: str, position: int, **kw):  # type: ignore[no-untyped-def]
        row = EventOptionGroup(event_id=event.id, label=label, kind=kind, position=position, **kw)
        db.add(row)
        db.flush()
        return row

    names = list(dict.fromkeys(line.strip()[:120] for line in (extra["routes"] or "").splitlines() if line.strip()))[:12]
    if names:
        routes = group("Percorso", "single", 0, required=True)
        for i, name in enumerate(names):
            db.add(EventOptionChoice(group_id=routes.id, label=name, position=i))
    stations = [EventStation(event_id=event.id, label="Arrivato", require_paid=False, position=0)]
    if extra["pack"]:
        stations.append(EventStation(event_id=event.id, label="Pacco gara", position=1, require_paid=not free))
    if extra["lunch"]:
        meals = group("Pasti", "qty", 1, required=False, max_qty=5, help_text="Anche per chi ti accompagna.")
        lunch = EventOptionChoice(group_id=meals.id, label="Pranzo", price_cents=0 if free else (extra["lunch_price"] or 0))
        db.add(lunch)
        db.flush()
        station = EventStation(event_id=event.id, label="Pranzo", position=2, require_paid=not free)
        station.set_condition_ids([lunch.id])
        stations.append(station)
    db.add_all(stations)
    db.flush()
    if extra["timing"]:
        gs.ensure_timing_stations(db, event)


# ---------------------------------------------------------------------------
# Info e foto
# ---------------------------------------------------------------------------


def _info_page(ctx: Ctx, event: Event, values=None, errors: list[str] | None = None):  # type: ignore[no-untyped-def]
    regs = _regs(ctx, event)
    base = public_base(ctx)
    photos = ctx.db.query(EventPhoto).filter(EventPhoto.event_id == event.id).order_by(EventPhoto.id.desc()).all()
    invite = msg.invite_text(event, base)
    return ctx.render(
        "eventi_info.html",
        status_code=400 if errors else 200,
        section="info",
        v=values or event,
        errors=errors or [],
        invite=invite,
        invite_wa=pag.wa_share(invite),
        public_url=f"{base}/eventi/{event.slug}",
        photos=[p for p in photos if p.approved],
        waiting=[p for p in photos if not p.approved],
        to_send=len(msg.logistics_targets(regs)),
        already=sum(1 for r in regs if r.logistics_sent_at),
        phones=[r.phone.strip() for r in regs if (r.phone or "").strip() and r.payment_status != "failed"],
        has_logistics=msg.has_logistics(event),
        has_coords=msg.event_coords(event) is not None,
        **_nav(ctx, event),
    )


@router.get("/eventi/{event_id}/info")
def evento_info(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    return _info_page(ctx, _event(ctx, event_id))


@router.post("/eventi/{event_id}/info")
async def evento_info_salva(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    event = _event(ctx, event_id)
    form = await ctx.form()
    values, errors = _parse_info(form)
    for name in ("self_checkin", "results_public", "participant_photos"):
        values[name] = form_flag(form, name)
    if errors:
        return _info_page(ctx, event, SimpleNamespace(**values), errors)
    for key, value in values.items():
        setattr(event, key, value)
    if event.self_checkin and gs.ensure_timing_stations(ctx.db, event):
        ctx.flash("Ho aggiunto Partenza e Arrivo alla lista dello staff.", "info")
    ctx.audit("modifica", "evento", event.id, f"{event.title}: info pratiche")
    ctx.flash("Info salvate.")
    return ctx.redirect(f"{PREFIX}/eventi/{event.id}/info")


@router.post("/eventi/{event_id}/info/foto")
async def evento_foto_carica(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    event = _event(ctx, event_id)
    form = await ctx.form(max_files=MAX_FILES)
    count, errors = await _add_photos(ctx, event, form)
    for error in errors:
        ctx.flash(error, "bad")
    if count:
        ctx.audit("carica", "evento", event.id, f"{event.title}: {count} foto")
        ctx.flash("Foto caricata." if count == 1 else f"{count} foto caricate.")
    elif not errors:
        ctx.flash("Scegli almeno una foto.", "warn")
    return ctx.redirect(f"{PREFIX}/eventi/{event.id}/info#foto")


@router.post("/eventi/{event_id}/info/foto/{photo_id}")
async def evento_foto_azione(event_id: int, photo_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    event = _event(ctx, event_id)
    form = await ctx.form()
    row = ctx.db.query(EventPhoto).filter(EventPhoto.id == photo_id, EventPhoto.event_id == event.id).first()
    if row is None:
        raise not_found("Foto")
    action = form.get("action")
    if action == "approva":
        row.approved = True
        text = "Foto pubblicata."
    elif action == "copertina":
        row.approved = True
        event.cover_image_url = row.photo.url
        text = "Copertina cambiata."
    elif action == "elimina":
        if event.cover_image_url == row.photo.url:
            event.cover_image_url = None
        gs.delete_event_photo(ctx.db, row)
        text = "Foto eliminata."
    else:
        raise GestionaleError(400, "Azione non valida.")
    ctx.audit("foto", "evento", event.id, f"{event.title}: {text.lower().rstrip('.')}")
    ctx.flash(text)
    return ctx.redirect(f"{PREFIX}/eventi/{event.id}/info#foto")


@router.post("/eventi/{event_id}/info/approva-tutte")
async def evento_foto_approva_tutte(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    event = _event(ctx, event_id)
    await ctx.form()
    count = (
        ctx.db.query(EventPhoto)
        .filter(EventPhoto.event_id == event.id, EventPhoto.approved.is_(False))
        .update({EventPhoto.approved: True}, synchronize_session=False)
    )
    ctx.audit("foto", "evento", event.id, f"{event.title}: pubblicate {count} foto dei partecipanti")
    ctx.flash(f"{count} foto pubblicate.")
    return ctx.redirect(f"{PREFIX}/eventi/{event.id}/info#foto")


@router.post("/eventi/{event_id}/info/invia")
async def evento_info_invia(event_id: int, background: BackgroundTasks, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    """Manda ritrovo, programma, link al gruppo e pagina personale a chi non li ha ancora ricevuti."""
    ctx.require("eventi.edit")
    from .. import main

    event = _event(ctx, event_id)
    form = await ctx.form()
    again = form_flag(form, "again")
    targets = msg.logistics_targets(_regs(ctx, event), again)
    tracks = [(t["label"], t["download_url"]) for t in main.event_route_gpx_bootstrap(ctx.request, event)]
    return _send(ctx, background, event, msg.KIND_LOGISTICS, targets, form_text(form, "note", 2000) or "",
                 f"{PREFIX}/eventi/{event.id}/info", tracks)


def _send(ctx: Ctx, background: BackgroundTasks, event: Event, kind: str, targets: list[EventRegistration],
          note: str, back: str, tracks: list[tuple[str, str]] | None = None):  # type: ignore[no-untyped-def]
    from . import mailer

    with_mail = [r for r in targets if mailer.valid_email(r.email)]
    if not with_mail:
        ctx.flash("Nessuno a cui scrivere." if not targets else "Nessuno di loro ha un'email valida.", "info")
        ctx.db.commit()
        return ctx.redirect(back)
    if not mailer.smtp_configured():
        ctx.flash("L'invio delle email non è configurato sul server: usa i messaggi WhatsApp.", "bad")
        ctx.db.commit()
        return ctx.redirect(back)
    for reg in with_mail:
        gs.ensure_pass_token(reg)
    ctx.audit("invia", "evento", event.id, f"{event.title}: email «{kind}» a {len(with_mail)} iscritti")
    background.add_task(msg.send_job, event.organization_id, event.id, kind, [r.id for r in with_mail],
                        public_base(ctx), note, tracks)
    skipped = len(targets) - len(with_mail)
    ctx.flash(f"Email in partenza per {len(with_mail)} person{'a' if len(with_mail) == 1 else 'e'}."
              + (f" Senza email: {skipped}, scrivi loro su WhatsApp." if skipped else ""))
    return ctx.redirect(back)


# ---------------------------------------------------------------------------
# Pagamenti
# ---------------------------------------------------------------------------


def _can_money(ctx: Ctx) -> bool:
    return ctx.can("eventi.edit") or ctx.can("contabilita.edit")


def _require_money(ctx: Ctx) -> None:
    if not _can_money(ctx):
        ctx.require("eventi.edit")


@router.get("/eventi/{event_id}/pagamenti")
def pagamenti(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    event = _event(ctx, event_id)
    regs = [r for r in _regs(ctx, event)]
    live = [r for r in regs if r.payment_status != "failed"]
    base = public_base(ctx)
    by_id = {r.id: r for r in regs}
    claims = [
        {"row": c, "reg": by_id[c.registration_id], "name": _name(by_id[c.registration_id]),
         "method": pag.METHODS.get(c.method, c.method)}
        for c in pag.open_claims(ctx.db, event.id) if c.registration_id in by_id
    ]
    can_ask = event.payments_open or not svc.pays_later(event)
    due = []
    for reg in live:
        if svc.missing_cents(reg) <= 0 or reg.payment_claim:
            continue
        if not reg.pass_token:
            gs.ensure_pass_token(reg)
        due.append({
            "reg": reg, "name": _name(reg), "missing": svc.missing_cents(reg), "received": svc.received_cents(reg),
            "asked": reg.payment_requested_at,
            "wa": pag.wa_link(reg.phone, msg.payment_text(event, reg, base)) if can_ask else None,
        })
    ctx.db.commit()
    ready = pag.configured_methods(ctx.org, _card_available(event))
    return ctx.render(
        "eventi_pagamenti.html",
        section="pagamenti",
        can_edit=_can_money(ctx),
        people=len(live),
        paid=sum(1 for r in live if r.payment_status == "paid"),
        received=sum(svc.received_cents(r) for r in live),
        missing=sum(svc.missing_cents(r) for r in live),
        claims=claims,
        due=due,
        can_ask=can_ask,
        later=svc.pays_later(event),
        modes=list(svc.PAYMENT_MODES.items()),
        methods=[(m, pag.METHODS[m], m in ready) for m in pag.PUBLIC_METHODS],
        chosen=pag.event_methods(event, ctx.org, _card_available(event)),
        to_ask=len(msg.payment_targets(live, False)),
        to_remind=len(msg.payment_targets(live, True)),
        by_method=pag.totals_by_method(ctx.db, event.id),
        can_settings=ctx.can("impostazioni.edit"),
        **_nav(ctx, event),
    )


@router.post("/eventi/{event_id}/pagamenti")
async def pagamenti_salva(event_id: int, background: BackgroundTasks, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    """`action`: salva | apri (salva, apre e scrive a tutti) | chiudi | sollecita."""
    _require_money(ctx)
    event = _event(ctx, event_id)
    form = await ctx.form()
    back = f"{PREFIX}/eventi/{event.id}/pagamenti"
    action = form.get("action") or "salva"
    note = form_text(form, "note", 2000) or ""
    if action == "chiudi":
        event.payments_open = False
        ctx.audit("pagamenti", "evento", event.id, f"{event.title}: pagamenti chiusi")
        ctx.flash("Pagamenti chiusi: per ora nessuno può pagare online.")
        return ctx.redirect(back)
    if action == "sollecita":
        if svc.pays_later(event) and not event.payments_open:
            ctx.flash("Prima apri i pagamenti.", "warn")
            return ctx.redirect(back)
        return _send(ctx, background, event, msg.KIND_REMINDER, msg.payment_targets(_regs(ctx, event), True), note, back)
    if action not in ("salva", "apri"):
        raise GestionaleError(400, "Azione non valida.")

    try:
        price = parse_euro(form.get("price"))
        deadline = parse_date(form.get("payment_deadline"))
    except ValueError as exc:
        ctx.flash(f"Controlla quota e scadenza: {exc}", "bad")
        return ctx.redirect(back)
    mode = form.get("payment_mode")
    if mode in svc.PAYMENT_MODES:
        event.payment_mode = mode
    picked = [m for m in form.getlist("pay_methods") if m in pag.PUBLIC_METHODS]
    event.pay_methods = ",".join(picked) or None
    event.payment_deadline = deadline
    updated, kept = pag.apply_new_price(ctx.db, event, price)
    if updated:
        ctx.flash(f"Quota aggiornata per {updated} iscritt{'o' if updated == 1 else 'i'}.", "info")
    if kept:
        ctx.flash(f"{kept} avevano già pagato: per loro l'importo non è cambiato.", "warn")
    if action == "salva":
        ctx.audit("modifica", "evento", event.id, f"{event.title}: impostazioni pagamenti")
        ctx.flash("Salvato.")
        return ctx.redirect(back)

    if not any(svc.missing_cents(r) > 0 for r in _regs(ctx, event)) and not event.event_price_cents:
        ctx.audit("modifica", "evento", event.id, f"{event.title}: impostazioni pagamenti")
        ctx.flash("Prima di aprire i pagamenti scrivi la quota.", "bad")
        return ctx.redirect(back)
    ready = [m for m in pag.event_methods(event, ctx.org, _card_available(event)) if m != "contanti"]
    if not ready:
        ctx.audit("modifica", "evento", event.id, f"{event.title}: impostazioni pagamenti")
        ctx.flash("Prima di aprire i pagamenti serve almeno un modo per pagare: aggiungi PayPal o l'IBAN nei Dati società.", "bad")
        return ctx.redirect(back)
    event.payments_open = True
    ctx.db.flush()
    ctx.audit("pagamenti", "evento", event.id, f"{event.title}: pagamenti aperti")
    ctx.flash("Pagamenti aperti.")
    return _send(ctx, background, event, msg.KIND_PAYMENT, msg.payment_targets(_regs(ctx, event), False), note, back)


@router.post("/eventi/{event_id}/pagamenti/verifica/{payment_id}")
async def pagamenti_verifica(event_id: int, payment_id: int, background: BackgroundTasks, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    _require_money(ctx)
    event = _event(ctx, event_id)
    form = await ctx.form()
    row = (
        ctx.db.query(RegistrationPayment)
        .filter(RegistrationPayment.id == payment_id, RegistrationPayment.event_id == event.id)
        .first()
    )
    reg = ctx.db.query(EventRegistration).filter(EventRegistration.id == row.registration_id).first() if row else None
    if row is None or reg is None:
        raise not_found("Pagamento")
    back = f"{PREFIX}/eventi/{event.id}/pagamenti"
    ok = form.get("esito") == "ok"
    try:
        if ok:
            pag.confirm_claim(ctx.db, reg, row, parse_euro(form.get("amount")), by_label=ctx.user.label)
        else:
            pag.reject_claim(ctx.db, reg, row, by_label=ctx.user.label)
    except (pag.PaymentError, ValueError) as exc:
        ctx.db.rollback()
        ctx.flash(str(exc), "bad")
        return ctx.redirect(back)
    ctx.audit("incasso" if ok else "annulla", "iscrizione evento", reg.id,
              f"{_name(reg)}: {pag.METHODS.get(row.method, row.method)} " + (f"confermato, {svc.euro_text(row.amount_cents)}" if ok else "non arrivato"))
    if ok and reg.email:
        gs.ensure_pass_token(reg)
        ctx.db.commit()
        subject, body = msg.payment_ok_email(event, reg, public_base(ctx))
        background.add_task(msg.send_simple, event.organization_id, reg.email, subject, body)
    ctx.flash(f"{_name(reg)}: pagamento confermato." if ok else f"{_name(reg)}: segnato come non arrivato, torna tra chi deve pagare.")
    return ctx.redirect(back)


# --- dalla scheda di un iscritto ---------------------------------------------


def _reg(ctx: Ctx, event: Event, reg_id: int) -> EventRegistration:
    reg = ctx.db.query(EventRegistration).filter(
        EventRegistration.id == reg_id, EventRegistration.event_id == event.id
    ).first()
    if reg is None:
        raise not_found("Iscrizione")
    return reg


@router.post("/eventi/{event_id}/iscrizioni/{reg_id}/pagamento")
async def scheda_pagamento(event_id: int, reg_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    _require_money(ctx)
    event = _event(ctx, event_id)
    reg = _reg(ctx, event, reg_id)
    form = await ctx.form()
    try:
        row = pag.add_payment(ctx.db, reg, parse_euro(form.get("amount")), str(form.get("method") or ""),
                              by_label=ctx.user.label, by_user_id=ctx.user.id, note=form_text(form, "pay_note", 300))
        ctx.audit("incasso", "iscrizione evento", reg.id, f"{_name(reg)}: {gs.euro(row.amount_cents)} ({pag.METHODS[row.method]})")
        ctx.flash("Pagamento registrato.")
    except (pag.PaymentError, ValueError) as exc:
        ctx.db.rollback()
        ctx.flash(str(exc), "bad")
    return ctx.redirect(f"{PREFIX}/eventi/{event_id}/iscrizioni/{reg_id}")


@router.post("/eventi/{event_id}/iscrizioni/{reg_id}/pagamento/{payment_id}/annulla")
async def scheda_pagamento_annulla(event_id: int, reg_id: int, payment_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    _require_money(ctx)
    event = _event(ctx, event_id)
    reg = _reg(ctx, event, reg_id)
    await ctx.form()
    row = ctx.db.query(RegistrationPayment).filter(
        RegistrationPayment.id == payment_id, RegistrationPayment.registration_id == reg.id
    ).first()
    if row is None:
        raise not_found("Pagamento")
    amount = gs.euro(row.amount_cents)
    try:
        pag.remove_payment(ctx.db, reg, row)
        ctx.audit("annulla", "iscrizione evento", reg.id, f"{_name(reg)}: annullato incasso di {amount}")
        ctx.flash("Pagamento annullato.")
    except pag.PaymentError as exc:
        ctx.db.rollback()
        ctx.flash(str(exc), "bad")
    return ctx.redirect(f"{PREFIX}/eventi/{event_id}/iscrizioni/{reg_id}")
