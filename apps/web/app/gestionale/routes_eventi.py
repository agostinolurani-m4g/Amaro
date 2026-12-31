"""Eventi, iscrizioni, lista d'attesa, giorno gara e uscite soci."""
from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from urllib.parse import urlencode

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy import or_

from ..models import Event, EventRegistration, EventWaitlistEntry, MemberRide
from . import eventi_service as svc
from . import giornata_service as gs
from .core import (
    PREFIX,
    Ctx,
    GestionaleError,
    csv_response,
    form_flag,
    form_text,
    get_ctx,
    not_found,
    paginate,
    parse_date,
    parse_euro,
    parse_int,
    slugify,
    unique_slug,
    utcnow,
)

from .models_giornata import RegistrationChoice, StationMark

router = APIRouter(prefix=PREFIX, include_in_schema=False)

_LONG = 20000  # colonne Text


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def _event(ctx: Ctx, event_id: int) -> Event:
    event = ctx.db.query(Event).filter(Event.id == event_id).first()
    if event is None:
        raise not_found("Evento")
    return event


def _registration(ctx: Ctx, event: Event, reg_id: int) -> EventRegistration:
    reg = (
        ctx.db.query(EventRegistration)
        .filter(EventRegistration.id == reg_id, EventRegistration.event_id == event.id)
        .first()
    )
    if reg is None:
        raise not_found("Iscrizione")
    return reg


def _regs(ctx: Ctx, event: Event) -> list[EventRegistration]:
    return (
        ctx.db.query(EventRegistration)
        .filter(EventRegistration.event_id == event.id)
        .order_by(EventRegistration.created_at, EventRegistration.id)
        .all()
    )


def _full_name(reg: EventRegistration) -> str:
    return f"{reg.first_name or ''} {reg.last_name or ''}".strip() or f"Iscrizione {reg.id}"


def _is_admin(ctx: Ctx) -> bool:
    return ctx.role == "admin" or ctx.user.is_superadmin


# ---------------------------------------------------------------------------
# Elenco eventi
# ---------------------------------------------------------------------------


@router.get("/eventi")
def eventi_list(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    tab = ctx.request.query_params.get("tab", "prossimi")
    if tab not in ("prossimi", "passati", "bozze", "tutti"):
        tab = "prossimi"
    q = (ctx.request.query_params.get("q") or "").strip()
    today = date.today()
    query = ctx.db.query(Event)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Event.title.ilike(like), Event.location.ilike(like), Event.activity.ilike(like)))
    if tab == "prossimi":
        query = query.filter(or_(Event.date >= today, Event.date.is_(None))).order_by(Event.date, Event.id)
    elif tab == "passati":
        query = query.filter(Event.date < today).order_by(Event.date.desc(), Event.id.desc())
    elif tab == "bozze":
        query = query.filter(Event.is_draft.is_(True)).order_by(Event.id.desc())
    else:
        query = query.order_by(Event.date.desc(), Event.id.desc())
    page = paginate(query, ctx.request, per_page=50)
    counts = svc.event_counts(ctx.db, [e.id for e in page.items])
    tab_counts = {
        "prossimi": ctx.db.query(Event).filter(or_(Event.date >= today, Event.date.is_(None))).count(),
        "passati": ctx.db.query(Event).filter(Event.date < today).count(),
        "bozze": ctx.db.query(Event).filter(Event.is_draft.is_(True)).count(),
        "tutti": ctx.db.query(Event).count(),
    }
    return ctx.render(
        "eventi_list.html",
        active="eventi",
        page=page,
        counts=counts,
        tab=tab,
        q=q,
        tab_counts=tab_counts,
    )


# ---------------------------------------------------------------------------
# Editor evento
# ---------------------------------------------------------------------------

_TEXT_FIELDS: dict[str, int] = {
    "title": 160,
    "activity": 120,
    "location": 120,
    "location_map_url": 255,
    "hero_quote": 240,
    "teaser": 240,
    "cover_image_url": 255,
    "instagram_url": 255,
    "waiver_url": 255,
    "jersey_sizes": 140,
    "jersey_image_url_male": 255,
    "jersey_image_url_female": 255,
    "jersey_gallery_link": 255,
    "description": _LONG,
    "summary": _LONG,
    "gallery_urls": _LONG,
    "registration_notes": _LONG,
    "documents_urls": _LONG,
    "lunch_description": _LONG,
    "jersey_description": _LONG,
    "jersey_gallery_urls": _LONG,
    "sponsors_urls": _LONG,
    "route_gpx_urls": _LONG,
    "event_activities_config": 60000,
}
_URL_FIELDS = (
    "location_map_url",
    "cover_image_url",
    "instagram_url",
    "waiver_url",
    "jersey_image_url_male",
    "jersey_image_url_female",
    "jersey_gallery_link",
)
_BOOL_FIELDS = (
    "is_featured",
    "is_amaro_event",
    "require_first_name",
    "require_last_name",
    "require_email",
    "require_phone",
    "require_residence",
    "require_intolerances",
    "require_acsi_fci",
    "require_privacy_photo",
    "require_privacy_other",
    "enable_lunch_option",
    "enable_discipline_option",
    "enable_route_option",
    "require_waiver_upload",
    "require_waiver_acceptance",
    "enable_jersey",
)
_MONEY_FIELDS = {
    "event_price_cents": "Quota evento",
    "event_lunch_price_cents": "Quota pranzo",
    "jersey_price_cents": "Prezzo maglia",
}
_URL_LABELS = {
    "location_map_url": "Link mappa",
    "cover_image_url": "Copertina",
    "instagram_url": "Link Instagram",
    "waiver_url": "Liberatoria",
    "jersey_image_url_male": "Foto maglia uomo",
    "jersey_image_url_female": "Foto maglia donna",
    "jersey_gallery_link": "Galleria maglia",
}


def _new_event_defaults() -> SimpleNamespace:
    values = {name: None for name in _TEXT_FIELDS}
    values.update({name: False for name in _BOOL_FIELDS})
    values.update(
        {
            "require_first_name": True,
            "require_last_name": True,
            "require_email": True,
            "require_phone": True,
            "require_privacy_photo": True,
            "require_privacy_other": True,
            "medical_certificate_policy": "optional",
            "route_option_mode": "distances",
            "date": None,
            "registration_capacity": None,
            "event_price_cents": None,
            "event_lunch_price_cents": None,
            "jersey_price_cents": None,
            "id": None,
            "slug": None,
            "is_draft": True,
        }
    )
    return SimpleNamespace(**values)


def _parse_event_form(form, draft: bool = False) -> tuple[dict, list[str]]:  # type: ignore[no-untyped-def]
    """Valori ed errori del modulo. A una bozza basta il titolo; il resto serve per pubblicare."""
    values: dict = {}
    errors: list[str] = []
    for name, limit in _TEXT_FIELDS.items():
        values[name] = form_text(form, name, limit)
    for name in _BOOL_FIELDS:
        values[name] = form_flag(form, name)
    for name, label in _MONEY_FIELDS.items():
        try:
            values[name] = parse_euro(form.get(name))
        except ValueError as exc:
            values[name] = None
            errors.append(f"{label}: {exc}")
    try:
        values["date"] = parse_date(form.get("date"))
    except ValueError:
        values["date"] = None
        errors.append("La data non è valida.")
    try:
        values["registration_capacity"] = parse_int(form.get("registration_capacity"), minimum=1, maximum=100000)
    except ValueError as exc:
        values["registration_capacity"] = None
        errors.append(f"Capienza: {exc}")
    policy = (form.get("medical_certificate_policy") or "optional").strip()
    values["medical_certificate_policy"] = policy if policy in {k for k, _ in svc.MEDICAL_POLICIES} else "optional"
    mode = (form.get("route_option_mode") or "distances").strip()
    values["route_option_mode"] = mode if mode in {k for k, _ in svc.ROUTE_MODES} else "distances"
    values["require_medical_certificate"] = values["medical_certificate_policy"] == "required"
    if values["jersey_sizes"]:
        values["jersey_sizes"] = ",".join(p.strip() for p in values["jersey_sizes"].split(",") if p.strip())[:140] or None

    for name, label in (("title", "Titolo"), ("location", "Luogo"), ("activity", "Attività")):
        if not values[name] and (name == "title" or not draft):
            errors.append(f"{label}: campo obbligatorio.")
    if not form.get("date") and not draft:
        errors.append("Data: campo obbligatorio.")
    for name in _URL_FIELDS:
        if svc.unsafe_url(values[name]):
            errors.append(f"{_URL_LABELS[name]}: indirizzo non valido.")
    problem = svc.validate_activities_json(values["event_activities_config"])
    if problem:
        errors.append(problem)
    problem = svc.validate_gpx_lines(values["route_gpx_urls"])
    if problem:
        errors.append(problem)
    return values, errors


def _event_form_page(ctx: Ctx, event, errors: list[str] | None = None, status: int = 200):  # type: ignore[no-untyped-def]
    return ctx.render(
        "eventi_form.html",
        status_code=status,
        active="eventi",
        e=event,
        errors=errors or [],
        policies=svc.MEDICAL_POLICIES,
        route_modes=svc.ROUTE_MODES,
        section="modifica",
        event=event if getattr(event, "id", None) else None,
    )


@router.get("/eventi/nuovo")
def evento_new(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    return _event_form_page(ctx, _new_event_defaults())


@router.post("/eventi/nuovo")
async def evento_create(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    form = await ctx.form()
    publish = form.get("action") == "publish"
    values, errors = _parse_event_form(form, draft=not publish)
    if errors:
        draft = _new_event_defaults()
        draft.__dict__.update(values)
        return _event_form_page(ctx, draft, errors, 400)
    values["description"] = values["description"] or ""
    event = Event(**values, is_draft=not publish)
    event.slug = unique_slug(ctx.db, Event, slugify(values["title"], "evento"))
    ctx.db.add(event)
    ctx.db.flush()
    ctx.audit("crea", "evento", event.id, f"{event.title} ({f'{event.date:%d/%m/%Y}' if event.date else 'senza data'})" + ("" if publish else " · bozza"))
    ctx.flash("Evento pubblicato sul sito." if publish else "Bozza salvata: sul sito non si vede.")
    return _after_save(ctx, event, form)


def _after_save(ctx: Ctx, event: Event, form):  # type: ignore[no-untyped-def]
    if form.get("action") == "preview":
        return ctx.redirect(f"{PREFIX}/eventi/{event.id}/anteprima")
    return ctx.redirect(f"{PREFIX}/eventi/{event.id}")


@router.get("/eventi/{event_id}/anteprima")
def evento_preview(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    """La pagina com'è sul sito, anche se è una bozza. I moduli sono spenti."""
    from .. import main

    ctx.require("eventi.view")
    response = main.render_event_page(ctx.request, _event(ctx, event_id), ctx.db, preview=True)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/eventi/{event_id}/anteprima/gpx/{route_key}")
def evento_preview_gpx(event_id: int, route_key: str, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    from .. import main

    ctx.require("eventi.view")
    response = main.event_gpx_response(ctx.request, _event(ctx, event_id), route_key)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/eventi/{event_id}/bozza")
async def evento_unpublish(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    event = _event(ctx, event_id)
    await ctx.form()
    event.is_draft = True
    ctx.audit("bozza", "evento", event.id, f"{event.title}: tolto dal sito")
    ctx.flash("Evento riportato in bozza: sul sito non si vede più.")
    return ctx.redirect(f"{PREFIX}/eventi/{event.id}")


@router.get("/eventi/{event_id}")
def evento_edit(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    return _event_form_page(ctx, _event(ctx, event_id))


@router.post("/eventi/{event_id}")
async def evento_save(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    event = _event(ctx, event_id)
    form = await ctx.form()
    was_draft = bool(event.is_draft)
    publish = was_draft and form.get("action") == "publish"
    values, errors = _parse_event_form(form, draft=was_draft and not publish)
    if errors:
        draft = SimpleNamespace(id=event.id, slug=event.slug, is_draft=was_draft, **values)
        ctx.db.rollback()
        return _event_form_page_draft(ctx, draft, event, errors)
    values["description"] = values["description"] or ""
    for key, value in values.items():
        setattr(event, key, value)
    if not event.slug:
        event.slug = unique_slug(ctx.db, Event, slugify(event.title, "evento"), event.id)
    if publish:
        event.is_draft = False
    ctx.audit("pubblica" if publish else "modifica", "evento", event.id, event.title)
    ctx.flash(
        "Evento pubblicato sul sito." if publish
        else "Bozza salvata: sul sito non si vede." if was_draft
        else "Evento salvato."
    )
    return _after_save(ctx, event, form)


def _event_form_page_draft(ctx: Ctx, draft, event: Event, errors: list[str]):  # type: ignore[no-untyped-def]
    return ctx.render(
        "eventi_form.html",
        status_code=400,
        active="eventi",
        e=draft,
        errors=errors,
        policies=svc.MEDICAL_POLICIES,
        route_modes=svc.ROUTE_MODES,
        section="modifica",
        event=event,
    )


@router.post("/eventi/{event_id}/duplica")
async def evento_duplicate(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    event = _event(ctx, event_id)
    await ctx.form()
    skip = {"id", "slug", "organization_id", "is_featured", "is_draft", "title", "date"}
    data = {c.name: getattr(event, c.name) for c in Event.__table__.columns if c.name not in skip}
    title = f"{event.title} (copia)"[:160]
    copy = Event(
        title=title,
        date=svc.add_years(event.date, 1) if event.date else None,
        is_featured=False,
        is_draft=True,
        slug=unique_slug(ctx.db, Event, slugify(title, "evento")),
        **data,
    )
    copy.food_online_open = False  # la vendita online si riapre a mano
    ctx.db.add(copy)
    ctx.db.flush()
    gs.copy_config(ctx.db, event, copy)  # opzioni, postazioni, prodotti: mai iscrizioni o ordini
    ctx.audit("duplica", "evento", copy.id, f"Copia di «{event.title}»")
    ctx.flash("Evento duplicato in bozza: controlla data e dettagli, poi pubblicalo.", "info")
    return ctx.redirect(f"{PREFIX}/eventi/{copy.id}")


@router.post("/eventi/{event_id}/elimina")
async def evento_delete(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    event = _event(ctx, event_id)
    await ctx.form()
    regs = _regs(ctx, event)
    paid = sum(1 for r in regs if r.payment_status == "paid")
    if paid and not _is_admin(ctx):
        raise GestionaleError(
            403,
            f"L'evento ha {paid} iscrizion{'e pagata' if paid == 1 else 'i pagate'}: solo un amministratore può eliminarlo.",
        )
    paid_orders = gs.paid_orders_count(ctx.db, event.id)
    if paid_orders:
        raise GestionaleError(
            400,
            f"L'evento ha {paid_orders} ordin{'e' if paid_orders == 1 else 'i'} di cibo pagat{'o' if paid_orders == 1 else 'i'}: "
            "non si può eliminare. Chiudi la vendita online e conserva i dati per la contabilità.",
        )
    title, count = event.title, len(regs)
    for reg in regs:
        svc.remove_files(reg)
    gs.delete_event_config(ctx.db, event.id)
    ctx.db.delete(event)
    ctx.audit("elimina", "evento", event_id, f"{title} ({count} iscrizioni, {paid} pagate)")
    ctx.flash(f"Evento «{title}» eliminato.")
    return ctx.redirect(f"{PREFIX}/eventi")


# ---------------------------------------------------------------------------
# Iscrizioni
# ---------------------------------------------------------------------------


def _filtered_registrations(ctx: Ctx, event: Event):  # type: ignore[no-untyped-def]
    params = ctx.request.query_params
    q = (params.get("q") or "").strip()
    query = ctx.db.query(EventRegistration).filter(EventRegistration.event_id == event.id)
    if q:
        like = f"%{q}%"
        query = query.filter(
            or_(
                EventRegistration.first_name.ilike(like),
                EventRegistration.last_name.ilike(like),
                EventRegistration.email.ilike(like),
                EventRegistration.phone.ilike(like),
                EventRegistration.team_name.ilike(like),
                EventRegistration.bib_number == q,
            )
        )
    pay = params.get("pagamento") or ""
    if pay == "pagato":
        query = query.filter(svc.paid_clause())
    elif pay == "da_pagare":
        query = query.filter(svc.due_clause())
    if params.get("percorso"):
        query = query.filter(EventRegistration.route_length == params["percorso"])
    if params.get("disciplina"):
        query = query.filter(EventRegistration.discipline == params["disciplina"])
    choice_filter = (params.get("scelta") or "").strip()
    if choice_filter.isdigit():
        query = query.filter(
            EventRegistration.id.in_(
                ctx.db.query(RegistrationChoice.registration_id).filter(
                    RegistrationChoice.choice_id == int(choice_filter)
                )
            )
        )
    checkin = params.get("checkin") or ""
    if checkin == "si":
        query = query.filter(EventRegistration.checked_in_at.is_not(None))
    elif checkin == "no":
        query = query.filter(EventRegistration.checked_in_at.is_(None))
    return query.order_by(EventRegistration.created_at.desc(), EventRegistration.id.desc())


@router.get("/eventi/{event_id}/iscrizioni")
def iscrizioni(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    event = _event(ctx, event_id)
    all_regs = _regs(ctx, event)
    sensitive = ctx.can("soci.sensitive")
    stats = svc.registration_stats(event, all_regs, sensitive=sensitive, capacity=event.registration_capacity)
    page = paginate(_filtered_registrations(ctx, event), ctx.request, per_page=100)
    disciplines, routes = svc.activity_labels(event)
    used_routes = sorted({r.route_length for r in all_regs if r.route_length})
    used_disciplines = sorted({r.discipline for r in all_regs if r.discipline})
    unassigned = sum(1 for r in all_regs if r.payment_status == "paid" and not (r.bib_number or "").strip())
    option_groups = gs.option_groups(ctx.db, event.id)
    reg_choices = {
        rid: gs.choice_badges(items)
        for rid, items in gs.registration_choices(ctx.db, [r.id for r in page.items]).items()
    }
    return ctx.render(
        "eventi_iscrizioni.html",
        active="eventi",
        event=event,
        section="iscrizioni",
        stats=stats,
        page=page,
        sensitive=sensitive,
        disciplines=disciplines,
        routes=routes,
        used_routes=used_routes,
        used_disciplines=used_disciplines,
        unassigned_bibs=unassigned,
        option_groups=option_groups,
        reg_choices=reg_choices,
        pay_state=svc.pay_state,
        f=dict(ctx.request.query_params),
        waitlist_count=ctx.db.query(EventWaitlistEntry).filter(EventWaitlistEntry.event_id == event.id).count(),
    )


def _reg_label(value: str | None, labels: dict[str, str]) -> str:
    return labels.get((value or "").lower(), value or "")


@router.get("/eventi/{event_id}/iscrizioni/export.csv")
def iscrizioni_export(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    event = _event(ctx, event_id)
    sensitive = ctx.can("soci.sensitive")
    disciplines, routes = svc.activity_labels(event)
    header = [
        "Evento", "Nome", "Cognome", "Email", "Telefono", "Residenza", "Squadra", "Disciplina", "Percorso",
        "Pranzo", "Ospiti pranzo", "Maglia taglia", "Maglia genere", "Privacy foto", "Privacy altro",
        "Liberatoria accettata", "Riferimento pagamento", "Stato pagamento", "Importo (euro)", "Pettorale",
        "Check-in", "Data iscrizione", "Note interne",
    ]
    if sensitive:
        header.append("Intolleranze")
    option_groups = gs.option_groups(ctx.db, event.id)
    station_list = gs.stations(ctx.db, event.id, active_only=False)
    header += [g.label for g in option_groups] + [f"Postazione: {st.label}" for st in station_list]
    regs = _regs(ctx, event)
    by_reg = gs.registration_choices(ctx.db, [r.id for r in regs])
    marks = {
        (m.station_id, m.registration_id): m
        for m in ctx.db.query(StationMark).filter(StationMark.station_id.in_([st.id for st in station_list] or [0])).all()
    }
    rows = []
    for r in regs:
        row = [
            event.title, r.first_name, r.last_name, r.email, r.phone, r.residence, r.team_name,
            _reg_label(r.discipline, disciplines), _reg_label(r.route_length, routes),
            r.lunch_option, r.lunch_guests, r.jersey_size, r.jersey_gender, bool(r.privacy_photo),
            bool(r.privacy_other), bool(r.waiver_accepted), r.payment_reference, svc.pay_state(r)[1],
            f"{(r.total_amount_cents or 0) / 100:.2f}".replace(".", ","), r.bib_number, r.checked_in_at,
            r.created_at, r.admin_notes,
        ]
        if sensitive:
            row.append((r.intolerances or "").strip())
        picked: dict[int, list[str]] = {}
        for rc in by_reg.get(r.id, []):
            text = rc.choice.label + (f" x{rc.quantity}" if rc.group.kind == "qty" else "")
            picked.setdefault(rc.group_id, []).append(text)
        row += ["; ".join(picked.get(g.id, [])) for g in option_groups]
        for st in station_list:
            mark = marks.get((st.id, r.id))
            if mark is None or mark.at is None:
                row.append("")
            else:
                at = gs.to_rome(mark.at)
                row.append(at.strftime("%H:%M:%S" if st.kind == "tempo" else "%H:%M"))
        rows.append(row)
    ctx.audit("esporta", "iscrizioni", event.id, f"{event.title}: {len(rows)} righe")
    return csv_response(f"iscrizioni_{slugify(event.title, 'evento')}_{date.today():%Y%m%d}.csv", header, rows)


@router.post("/eventi/{event_id}/iscrizioni/assegna-pettorali")
async def assign_bibs(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    event = _event(ctx, event_id)
    await ctx.form()
    regs = _regs(ctx, event)
    number = svc.next_bib_number(regs)
    first = number
    count = 0
    for reg in regs:  # già in ordine di iscrizione
        if reg.payment_status == "paid" and not (reg.bib_number or "").strip():
            reg.bib_number = str(number)
            number += 1
            count += 1
    if not count:
        ctx.flash("Nessun iscritto pagato senza pettorale.", "info")
    else:
        ctx.audit("pettorali", "evento", event.id, f"Assegnati {count} pettorali ({first}-{number - 1})")
        ctx.flash(f"Assegnati {count} pettorali, dal {first} al {number - 1}.")
    return ctx.redirect(f"{PREFIX}/eventi/{event.id}/iscrizioni")


def _back_url(event: Event, form) -> str:  # type: ignore[no-untyped-def]
    if form.get("back") == "gara":
        q = (form.get("q") or "").strip()
        suffix = "?" + urlencode({"q": q}) if q else ""
        return f"{PREFIX}/eventi/{event.id}/giorno-gara{suffix}"
    return f"{PREFIX}/eventi/{event.id}/iscrizioni"


@router.post("/eventi/{event_id}/iscrizioni/{reg_id}/azione")
async def registration_action(event_id: int, reg_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    event = _event(ctx, event_id)
    reg = _registration(ctx, event, reg_id)
    form = await ctx.form()
    action = form.get("action") or ""
    name = _full_name(reg)
    if action == "paid":
        reg.payment_status = "paid"
        summary = f"{name}: segnato pagato a mano"
    elif action == "unpaid":
        reg.payment_status = "pending"
        summary = f"{name}: segnato non pagato"
    elif action == "checkin":
        reg.checked_in_at = utcnow()
        summary = f"{name}: check-in"
    elif action == "uncheckin":
        reg.checked_in_at = None
        summary = f"{name}: check-in annullato"
    elif action == "bib":
        bib = form_text(form, "bib_number", 20)
        if bib and any(
            other.bib_number == bib for other in _regs(ctx, event) if other.id != reg.id
        ):
            ctx.db.rollback()
            ctx.flash(f"Il pettorale {bib} è già assegnato a un altro iscritto.", "bad")
            return ctx.redirect(_back_url(event, form))
        reg.bib_number = bib
        summary = f"{name}: pettorale {bib or 'rimosso'}"
    else:
        raise GestionaleError(400, "Azione non valida.")
    ctx.audit("iscrizione", "iscrizione evento", reg.id, summary)
    ctx.flash(summary + ".")
    return ctx.redirect(_back_url(event, form))


@router.post("/eventi/{event_id}/iscrizioni/{reg_id}/elimina")
async def registration_delete(event_id: int, reg_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    event = _event(ctx, event_id)
    reg = _registration(ctx, event, reg_id)
    await ctx.form()
    if reg.payment_status == "paid" and not _is_admin(ctx):
        raise GestionaleError(403, "L'iscrizione è pagata: solo un amministratore può eliminarla.")
    name = _full_name(reg)
    svc.remove_files(reg)
    gs.delete_registration_data(ctx.db, reg.id)
    ctx.db.delete(reg)
    ctx.audit("elimina", "iscrizione evento", reg_id, f"{name} ({event.title})")
    ctx.flash(f"Iscrizione di {name} eliminata.")
    return ctx.redirect(f"{PREFIX}/eventi/{event.id}/iscrizioni")


_REG_TEXT = {
    "first_name": 80,
    "last_name": 80,
    "email": 140,
    "phone": 40,
    "residence": 220,
    "team_name": 120,
    "discipline": 40,
    "route_length": 40,
    "lunch_option": 40,
    "jersey_size": 40,
    "jersey_gender": 40,
    "payment_reference": 40,
    "bib_number": 20,
    "intolerances": _LONG,
    "admin_notes": _LONG,
}
_REG_STATUSES = [("", "Nessuno (gratuita)"), ("pending", "In attesa"), ("paid", "Pagato"), ("failed", "Non riuscito")]


@router.get("/eventi/{event_id}/iscrizioni/{reg_id}")
def registration_detail(event_id: int, reg_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    event = _event(ctx, event_id)
    return _registration_page(ctx, event, _registration(ctx, event, reg_id))


def _registration_page(ctx: Ctx, event: Event, reg, errors: list[str] | None = None, status: int = 200):  # type: ignore[no-untyped-def]
    disciplines, routes = svc.activity_labels(event)
    real = ctx.db.query(EventRegistration).filter(EventRegistration.id == reg.id).first() or reg
    groups = gs.option_groups(ctx.db, event.id)
    current = gs.registration_choices(ctx.db, [real.id]).get(real.id, [])
    selected = {rc.choice_id: rc.quantity for rc in current}
    pass_url = None
    if groups or gs.stations(ctx.db, event.id):
        if not real.pass_token:
            gs.ensure_pass_token(real)
            ctx.db.commit()
        pass_url = f"/eventi/{event.slug}/pass/{real.pass_token}"
    statuses = gs.station_statuses(ctx.db, event, real, choices=current) if gs.stations(ctx.db, event.id) else []
    return ctx.render(
        "eventi_iscrizione.html",
        status_code=status,
        active="eventi",
        event=event,
        section="iscrizioni",
        r=reg,
        errors=errors or [],
        sensitive=ctx.can("soci.sensitive"),
        statuses=_REG_STATUSES,
        pay=svc.pay_state(reg),
        disciplines=disciplines,
        routes=routes,
        option_groups=groups,
        selected=selected,
        choice_badges=gs.choice_badges(current),
        choices_total=sum((rc.unit_price_cents or 0) * (rc.quantity or 0) for rc in current),
        pass_url=pass_url,
        station_statuses=statuses,
    )


@router.post("/eventi/{event_id}/iscrizioni/{reg_id}")
async def registration_save(event_id: int, reg_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    event = _event(ctx, event_id)
    reg = _registration(ctx, event, reg_id)
    form = await ctx.form()
    sensitive = ctx.can("soci.sensitive")
    values: dict = {}
    errors: list[str] = []
    for name, limit in _REG_TEXT.items():
        if name == "intolerances" and not sensitive:
            continue
        values[name] = form_text(form, name, limit)
    for name in ("privacy_photo", "privacy_other", "waiver_accepted"):
        values[name] = form_flag(form, name)
    status = (form.get("payment_status") or "").strip()
    if status not in {k for k, _ in _REG_STATUSES}:
        errors.append("Stato del pagamento non valido.")
    values["payment_status"] = status or None
    try:
        values["total_amount_cents"] = parse_euro(form.get("total_amount"))
    except ValueError as exc:
        values["total_amount_cents"] = None
        errors.append(f"Importo: {exc}")
    try:
        values["lunch_guests"] = parse_int(form.get("lunch_guests"), minimum=0, maximum=500)
    except ValueError as exc:
        values["lunch_guests"] = None
        errors.append(f"Ospiti a pranzo: {exc}")
    if form_flag(form, "checked_in"):
        values["checked_in_at"] = reg.checked_in_at or utcnow()
    else:
        values["checked_in_at"] = None
    bib = values.get("bib_number")
    if bib and any(o.bib_number == bib for o in _regs(ctx, event) if o.id != reg.id):
        errors.append(f"Il pettorale {bib} è già assegnato a un altro iscritto.")
    if not (values.get("first_name") or values.get("last_name")):
        errors.append("Inserisci almeno nome o cognome.")
    selections = None
    old_total = 0
    if form.get("choices_form"):
        groups = gs.option_groups(ctx.db, event.id)
        selections, choice_errors = gs.parse_form_choices(
            ctx.db, groups, form, exclude_registration_id=reg.id, enforce_required=False
        )
        errors += choice_errors
        current = gs.registration_choices(ctx.db, [reg.id]).get(reg.id, [])
        old_total = sum((rc.unit_price_cents or 0) * (rc.quantity or 0) for rc in current)
        # le scelte ora disattivate che l'iscritto aveva già restano com'erano
        taken = {s.choice.id for s in selections}
        for rc in current:
            if not rc.choice.active and rc.choice_id not in taken:
                selections.append(gs.Selection(rc.group, rc.choice, rc.quantity))
    if errors:
        ctx.db.rollback()
        draft = SimpleNamespace(
            id=reg.id,
            created_at=reg.created_at,
            **{c.name: getattr(reg, c.name) for c in EventRegistration.__table__.columns if c.name not in values and c.name not in ("id", "created_at")},
            **{k: v for k, v in values.items()},
        )
        return _registration_page(ctx, event, draft, errors, 400)
    for key, value in values.items():
        setattr(reg, key, value)
    if selections is not None:
        gs.save_choices(ctx.db, reg, selections)
        new_total = gs.selections_total(selections)
        if new_total != old_total:
            ctx.flash(
                f"Il totale delle scelte sarebbe {gs.euro(new_total)} (prima {gs.euro(old_total)}): "
                "l'importo dell'iscrizione non è stato ricalcolato.",
                "warn",
            )
    ctx.audit("modifica", "iscrizione evento", reg.id, f"{_full_name(reg)} ({event.title})")
    ctx.flash("Iscrizione salvata.")
    return ctx.redirect(f"{PREFIX}/eventi/{event.id}/iscrizioni/{reg.id}")


@router.get("/eventi/{event_id}/iscrizioni/{reg_id}/file/{kind}")
def registration_file(event_id: int, reg_id: int, kind: str, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("soci.sensitive")
    if kind not in ("medical", "acsi_fci", "waiver"):
        raise GestionaleError(400, "Tipo di file non valido.")
    event = _event(ctx, event_id)
    reg = _registration(ctx, event, reg_id)
    stored, original, content_type = svc.stored_file(reg, kind)
    if not stored:
        raise not_found("File")
    base = svc.uploads_dir().resolve()
    path = (base / stored).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise not_found("File")
    ctx.audit("scarica", "documento iscrizione", reg.id, f"{kind} di {_full_name(reg)}")
    return FileResponse(path, media_type=content_type or "application/octet-stream", filename=original or stored)


# ---------------------------------------------------------------------------
# Lista d'attesa
# ---------------------------------------------------------------------------


def _waitlist(ctx: Ctx, event: Event) -> list[EventWaitlistEntry]:
    return (
        ctx.db.query(EventWaitlistEntry)
        .filter(EventWaitlistEntry.event_id == event.id)
        .order_by(EventWaitlistEntry.created_at, EventWaitlistEntry.id)
        .all()
    )


@router.get("/eventi/{event_id}/lista-attesa")
def lista_attesa(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    event = _event(ctx, event_id)
    entries = _waitlist(ctx, event)
    return ctx.render(
        "eventi_attesa.html",
        active="eventi",
        event=event,
        section="attesa",
        entries=entries,
        waitlist_count=len(entries),
    )


@router.get("/eventi/{event_id}/lista-attesa/export.csv")
def lista_attesa_export(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    event = _event(ctx, event_id)
    entries = _waitlist(ctx, event)
    rows = [[e.first_name, e.last_name, e.email, e.phone, e.created_at] for e in entries]
    ctx.audit("esporta", "lista d'attesa", event.id, f"{event.title}: {len(rows)} righe")
    return csv_response(
        f"lista_attesa_{slugify(event.title, 'evento')}.csv", ["Nome", "Cognome", "Email", "Telefono", "Richiesta il"], rows
    )


@router.post("/eventi/{event_id}/lista-attesa/{entry_id}/elimina")
async def lista_attesa_delete(event_id: int, entry_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    event = _event(ctx, event_id)
    entry = (
        ctx.db.query(EventWaitlistEntry)
        .filter(EventWaitlistEntry.id == entry_id, EventWaitlistEntry.event_id == event.id)
        .first()
    )
    if entry is None:
        raise not_found("Voce della lista d'attesa")
    await ctx.form()
    name = f"{entry.first_name} {entry.last_name}"
    ctx.db.delete(entry)
    ctx.audit("elimina", "lista d'attesa", entry_id, f"{name} ({event.title})")
    ctx.flash(f"{name} tolto dalla lista d'attesa.")
    return ctx.redirect(f"{PREFIX}/eventi/{event.id}/lista-attesa")


# ---------------------------------------------------------------------------
# Giorno gara
# ---------------------------------------------------------------------------


@router.get("/eventi/{event_id}/giorno-gara")
def giorno_gara(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    event = _event(ctx, event_id)
    regs = [r for r in _regs(ctx, event)]
    q = (ctx.request.query_params.get("q") or "").strip().lower()
    shown = regs
    if q:
        shown = [
            r for r in regs
            if q in _full_name(r).lower() or q in f"{r.last_name or ''} {r.first_name or ''}".lower() or q == (r.bib_number or "").lower()
        ]
    shown.sort(key=lambda r: ((r.last_name or "").lower(), (r.first_name or "").lower()))
    disciplines, routes = svc.activity_labels(event)
    rows = []
    for r in shown:
        state = svc.pay_state(r)
        rows.append(
            {
                "reg": r,
                "name": _full_name(r),
                "pay": state,
                "unpaid": svc.is_due(r),
                "cert_missing": svc.medical_needed(event, r) and not r.medical_stored_filename,
                "route": _reg_label(r.route_length, routes),
            }
        )
    return ctx.render(
        "eventi_gara.html",
        active="eventi",
        event=event,
        section="gara",
        rows=rows,
        q=ctx.request.query_params.get("q", ""),
        present=sum(1 for r in regs if r.checked_in_at),
        total=len(regs),
        waitlist_count=ctx.db.query(EventWaitlistEntry).filter(EventWaitlistEntry.event_id == event.id).count(),
    )


# ---------------------------------------------------------------------------
# Uscite soci
# ---------------------------------------------------------------------------


def _ride(ctx: Ctx, ride_id: int) -> MemberRide:
    ride = ctx.db.query(MemberRide).filter(MemberRide.id == ride_id).first()
    if ride is None:
        raise not_found("Uscita")
    return ride


@router.get("/uscite")
def uscite_list(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    tab = ctx.request.query_params.get("tab", "prossime")
    today = date.today()
    query = ctx.db.query(MemberRide)
    if tab == "passate":
        query = query.filter(MemberRide.date < today).order_by(MemberRide.date.desc(), MemberRide.id.desc())
    else:
        tab = "prossime"
        query = query.filter(MemberRide.date >= today).order_by(MemberRide.date, MemberRide.start_time)
    page = paginate(query, ctx.request, per_page=50)
    return ctx.render(
        "uscite_list.html",
        active="uscite",
        page=page,
        tab=tab,
        upcoming=ctx.db.query(MemberRide).filter(MemberRide.date >= today).count(),
        past=ctx.db.query(MemberRide).filter(MemberRide.date < today).count(),
    )


def _ride_page(ctx: Ctx, ride, errors: list[str] | None = None, status: int = 200):  # type: ignore[no-untyped-def]
    return ctx.render("uscite_form.html", status_code=status, active="uscite", r=ride, errors=errors or [])


def _parse_ride_form(form) -> tuple[dict, list[str]]:  # type: ignore[no-untyped-def]
    errors: list[str] = []
    values: dict = {
        "title": form_text(form, "title", 160),
        "meeting_point": form_text(form, "meeting_point", 200),
        "meeting_map_url": form_text(form, "meeting_map_url", 255),
        "route_url": form_text(form, "route_url", 255),
        "notes": form_text(form, "notes", _LONG),
    }
    if not values["title"]:
        errors.append("Titolo: campo obbligatorio.")
    try:
        values["date"] = parse_date(form.get("date"))
    except ValueError:
        values["date"] = None
        errors.append("La data non è valida.")
    if not form.get("date"):
        errors.append("Data: campo obbligatoria.")
    try:
        values["start_time"] = svc.normalize_time(form.get("start_time"))
    except ValueError as exc:
        values["start_time"] = (form.get("start_time") or "")[:5]
        errors.append(str(exc))
    for name, label in (("distance_km", "Km"), ("elevation_m", "Dislivello")):
        try:
            values[name] = parse_int(form.get(name), minimum=0, maximum=100000)
        except ValueError as exc:
            values[name] = None
            errors.append(f"{label}: {exc}")
    for name in ("meeting_map_url", "route_url"):
        if svc.unsafe_url(values[name]):
            errors.append("Indirizzo non valido.")
    return values, errors


@router.get("/uscite/nuova")
def uscita_new(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    blank = SimpleNamespace(
        id=None, title=None, date=None, start_time=None, meeting_point=None, meeting_map_url=None,
        distance_km=None, elevation_m=None, route_url=None, notes=None,
    )
    return _ride_page(ctx, blank)


@router.post("/uscite/nuova")
async def uscita_create(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    form = await ctx.form()
    values, errors = _parse_ride_form(form)
    if errors:
        return _ride_page(ctx, SimpleNamespace(id=None, **values), errors, 400)
    ride = MemberRide(**values)
    ctx.db.add(ride)
    ctx.db.flush()
    ctx.audit("crea", "uscita", ride.id, f"{ride.title} ({ride.date:%d/%m/%Y})")
    ctx.flash("Uscita creata.")
    return ctx.redirect(f"{PREFIX}/uscite")


@router.get("/uscite/{ride_id}")
def uscita_edit(ride_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    return _ride_page(ctx, _ride(ctx, ride_id))


@router.post("/uscite/{ride_id}")
async def uscita_save(ride_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    ride = _ride(ctx, ride_id)
    form = await ctx.form()
    values, errors = _parse_ride_form(form)
    if errors:
        return _ride_page(ctx, SimpleNamespace(id=ride.id, **values), errors, 400)
    for key, value in values.items():
        setattr(ride, key, value)
    ctx.audit("modifica", "uscita", ride.id, ride.title)
    ctx.flash("Uscita salvata.")
    return ctx.redirect(f"{PREFIX}/uscite")


@router.post("/uscite/{ride_id}/duplica")
async def uscita_duplicate(ride_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    ride = _ride(ctx, ride_id)
    await ctx.form()
    data = {c.name: getattr(ride, c.name) for c in MemberRide.__table__.columns if c.name not in ("id", "organization_id", "date")}
    copy = MemberRide(date=ride.date + timedelta(days=7), **data)
    ctx.db.add(copy)
    ctx.db.flush()
    ctx.audit("duplica", "uscita", copy.id, f"{copy.title}: copia di {ride.date:%d/%m/%Y}")
    ctx.flash("Uscita duplicata alla settimana dopo.", "info")
    return ctx.redirect(f"{PREFIX}/uscite/{copy.id}")


@router.post("/uscite/{ride_id}/elimina")
async def uscita_delete(ride_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.edit")
    ride = _ride(ctx, ride_id)
    await ctx.form()
    title = ride.title
    ctx.db.delete(ride)
    ctx.audit("elimina", "uscita", ride_id, title)
    ctx.flash("Uscita eliminata.")
    return ctx.redirect(f"{PREFIX}/uscite")
