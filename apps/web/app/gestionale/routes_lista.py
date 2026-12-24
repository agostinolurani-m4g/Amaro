"""Lista staff da telefono: chi arriva, parte, ritira, mangia, paga. Un tocco = una cosa segnata.

Passaggi e consegne usano le API di `routes_giornata_live.py` (`segna`, `annulla`); qui la pagina,
i dati, i pagamenti al banco e l'iscrizione al volo.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse, JSONResponse

from ..models import Event, EventRegistration
from . import eventi_pagamenti as pag
from . import eventi_service as svc
from . import giornata_service as gs
from . import lista_service as lista
from .core import PREFIX, Ctx, form_text, get_ctx, parse_euro, parse_int, public_base, utcnow
from .models_eventi import RegistrationPayment
from .routes_giornata_live import ApiError, _event, _fail, _flag, _int, _payload, _registration

router = APIRouter(prefix=PREFIX, include_in_schema=False)


def _row(ctx: Ctx, event: Event, reg: EventRegistration) -> dict[str, Any]:
    ctx.db.expire_all()
    return lista.people_rows(ctx.db, event, [reg])[0]


def _name(reg: EventRegistration) -> str:
    return f"{reg.first_name or ''} {reg.last_name or ''}".strip() or f"Iscrizione {reg.id}"


@router.get("/eventi/{event_id}/live/lista", response_class=HTMLResponse)
def live_lista(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    event = _event(ctx, event_id)
    return ctx.render(
        "giornata_live_lista.html",
        active="giornata",
        event=event,
        api=f"{PREFIX}/eventi/{event.id}/live/api",
        methods=[(m, pag.METHODS[m]) for m in pag.STAFF_METHODS],
        can_open=ctx.can("eventi.view"),
        can_confirm=ctx.can("eventi.edit") or ctx.can("contabilita.edit"),
    )


@router.get("/eventi/{event_id}/live/api/lista")
def api_lista(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    event = _event(ctx, event_id)
    data = lista.list_payload(ctx.db, event)
    if ctx.request.query_params.get("rev") == data["rev"]:
        return JSONResponse({"ok": True, "same": True, "rev": data["rev"]})
    return JSONResponse({"ok": True, **data})


@router.get("/eventi/{event_id}/live/api/scheda")
def api_scheda(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    event = _event(ctx, event_id)
    try:
        reg = _registration(ctx, event, ctx.request.query_params.get("registration_id"))
    except ApiError as err:
        return _fail(err)
    sheet = lista.person_sheet(ctx.db, event, reg, public_base(ctx))
    ctx.db.commit()  # eventuale link personale appena creato
    return JSONResponse({"ok": True, "sheet": sheet})


@router.post("/eventi/{event_id}/live/api/presenza")
async def api_presenza(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    """Arrivato / non arrivato, per gli eventi senza una postazione apposta."""
    ctx.require("giornata.operate")
    data = await _payload(ctx)
    event = _event(ctx, event_id)
    try:
        reg = _registration(ctx, event, data.get("registration_id"))
        here = _flag(data.get("on"))
        if here and reg.checked_in_at is None:
            reg.checked_in_at = utcnow()
        elif not here:
            reg.checked_in_at = None
        ctx.audit("passaggio" if here else "annulla", "giornata", reg.id,
                  f"{'Arrivato' if here else 'Arrivo annullato'}: {_name(reg)}")
    except ApiError as err:
        return _fail(err)
    return JSONResponse({"ok": True, "row": _row(ctx, event, reg)})


# ---------------------------------------------------------------------------
# Pagamenti al banco
# ---------------------------------------------------------------------------


def _payment(ctx: Ctx, reg: EventRegistration, payment_id: Any) -> RegistrationPayment:
    row = (
        ctx.db.query(RegistrationPayment)
        .filter(RegistrationPayment.id == (_int(payment_id) or 0), RegistrationPayment.registration_id == reg.id)
        .first()
    )
    if row is None:
        raise ApiError("Pagamento non trovato.", 404)
    return row


def _paid_response(ctx: Ctx, event: Event, reg: EventRegistration) -> JSONResponse:
    row = _row(ctx, event, reg)
    sheet = lista.person_sheet(ctx.db, event, reg, public_base(ctx))
    ctx.db.commit()
    return JSONResponse({"ok": True, "row": row, "sheet": sheet})


@router.post("/eventi/{event_id}/live/api/pagamento")
async def api_pagamento(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    data = await _payload(ctx)
    event = _event(ctx, event_id)
    try:
        reg = _registration(ctx, event, data.get("registration_id"))
        expected = _int(data.get("expected_got"))
        if expected is not None and expected != svc.received_cents(reg):
            raise ApiError("Qualcuno ha appena registrato un pagamento: ricontrolla.", 409, code="cambiato",
                           sheet=lista.person_sheet(ctx.db, event, reg, public_base(ctx)), row=_row(ctx, event, reg))
        try:
            amount = parse_euro(str(data.get("amount") or ""))
        except ValueError as exc:
            raise ApiError(f"Importo: {exc}", 400) from exc
        try:
            row = pag.add_payment(
                ctx.db, reg, amount, str(data.get("method") or ""), by_label=ctx.user.label, by_user_id=ctx.user.id
            )
        except pag.PaymentError as exc:
            ctx.db.rollback()
            raise ApiError(str(exc), 400) from exc
        missing = svc.missing_cents(reg)
        ctx.audit("incasso", "iscrizione evento", reg.id,
                  f"{_name(reg)}: {gs.euro(row.amount_cents)} ({pag.METHODS[row.method]})"
                  + (f", mancano {gs.euro(missing)}" if missing else ""))
    except ApiError as err:
        return _fail(err)
    return _paid_response(ctx, event, reg)


@router.post("/eventi/{event_id}/live/api/pagamento-annulla")
async def api_pagamento_annulla(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    data = await _payload(ctx)
    event = _event(ctx, event_id)
    try:
        reg = _registration(ctx, event, data.get("registration_id"))
        row = _payment(ctx, reg, data.get("payment_id"))
        if row.by_user_id != ctx.user.id and not (ctx.can("eventi.edit") or ctx.can("contabilita.edit")):
            raise ApiError("L'ha registrato un'altra persona: può annullarlo solo lei o la segreteria.", 403)
        what = f"{gs.euro(row.amount_cents)} ({pag.METHODS.get(row.method, row.method)})"
        try:
            pag.remove_payment(ctx.db, reg, row)
        except pag.PaymentError as exc:
            ctx.db.rollback()
            raise ApiError(str(exc), 409) from exc
        ctx.audit("annulla", "iscrizione evento", reg.id, f"{_name(reg)}: annullato incasso di {what}")
    except ApiError as err:
        return _fail(err)
    return _paid_response(ctx, event, reg)


@router.post("/eventi/{event_id}/live/api/pagamento-verifica")
async def api_pagamento_verifica(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    """Chi ha scritto "ho pagato": lo staff controlla PayPal/banca e conferma o respinge."""
    ctx.require("giornata.operate")
    if not (ctx.can("eventi.edit") or ctx.can("contabilita.edit")):
        return _fail(ApiError("Può confermarlo solo chi vede il conto (segreteria o tesoreria).", 403))
    data = await _payload(ctx)
    event = _event(ctx, event_id)
    try:
        reg = _registration(ctx, event, data.get("registration_id"))
        row = _payment(ctx, reg, data.get("payment_id"))
        ok = _flag(data.get("ok"))
        try:
            if ok:
                amount = parse_euro(str(data.get("amount") or ""))
                pag.confirm_claim(ctx.db, reg, row, amount, by_label=ctx.user.label)
            else:
                pag.reject_claim(ctx.db, reg, row, by_label=ctx.user.label)
        except (pag.PaymentError, ValueError) as exc:
            ctx.db.rollback()
            raise ApiError(str(exc), 409) from exc
        ctx.audit("incasso" if ok else "annulla", "iscrizione evento", reg.id,
                  f"{_name(reg)}: {pag.METHODS.get(row.method, row.method)} "
                  + (f"confermato, {gs.euro(row.amount_cents)}" if ok else "non arrivato"))
    except ApiError as err:
        return _fail(err)
    return _paid_response(ctx, event, reg)


# ---------------------------------------------------------------------------
# Iscrizione al volo
# ---------------------------------------------------------------------------


def _walkin_page(ctx: Ctx, event: Event, form=None, errors: list[str] | None = None):  # type: ignore[no-untyped-def]
    regs = ctx.db.query(EventRegistration).filter(EventRegistration.event_id == event.id).all()
    occupied = svc.occupied_count(regs)
    cap = event.registration_capacity
    groups = gs.option_groups(ctx.db, event.id)
    return ctx.render(
        "giornata_live_nuovo.html",
        status_code=400 if errors else 200,
        active="giornata",
        event=event,
        errors=errors or [],
        v=form or {},
        picked={value for g in groups for value in form.getlist(f"opt_{g.id}")} if form else set(),
        groups=groups,
        left=gs.choices_left(ctx.db, groups),
        routes=[(k, label) for k, label in svc.activity_labels(event)[1].items() if k in ("corto", "medio", "lungo") or event.event_activities_config],
        full=bool(cap and occupied >= cap),
        occupied=occupied,
    )


@router.get("/eventi/{event_id}/live/nuovo", response_class=HTMLResponse)
def live_nuovo(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    return _walkin_page(ctx, _event(ctx, event_id))


@router.post("/eventi/{event_id}/live/nuovo")
async def live_nuovo_salva(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    event = _event(ctx, event_id)
    form = await ctx.form()
    first, last = form_text(form, "first_name", 80), form_text(form, "last_name", 80)
    email, phone = form_text(form, "email", 140), form_text(form, "phone", 40)
    errors: list[str] = []
    if not first or not last:
        errors.append("Servono nome e cognome.")
    selections, choice_errors = gs.parse_form_choices(ctx.db, gs.option_groups(ctx.db, event.id), form)
    errors += choice_errors
    lunch = event.enable_lunch_option and bool(form.get("lunch"))
    try:
        guests = parse_int(form.get("lunch_guests"), minimum=0, maximum=50) or 0
    except ValueError as exc:
        guests = 0
        errors.append(f"Ospiti a pranzo: {exc}")
    if not errors and not form.get("anyway"):
        twin = next(
            (
                r for r in ctx.db.query(EventRegistration).filter(EventRegistration.event_id == event.id).all()
                if (r.first_name or "").strip().lower() == first.lower() and (r.last_name or "").strip().lower() == last.lower()
            ),
            None,
        )
        if twin is not None:
            errors.append(f"{_name(twin)} è già in lista. Se è un'altra persona con lo stesso nome, spunta «Iscrivi lo stesso».")
    if errors:
        ctx.db.rollback()
        return _walkin_page(ctx, event, form, errors)
    route = (form_text(form, "route_length", 40) or "").lower()
    reg = EventRegistration(
        event_id=event.id, first_name=first, last_name=last, email=email, phone=phone,
        route_length=route if route in svc.activity_labels(event)[1] else None,
        lunch_option=(lista.LUNCH_YES if lunch else "senza_pranzo") if event.enable_lunch_option else None,
        lunch_guests=guests if lunch and guests else None,
        admin_notes=form_text(form, "admin_notes", 500),
    )
    gs.ensure_pass_token(reg)
    ctx.db.add(reg)
    ctx.db.flush()
    if selections:
        gs.save_choices(ctx.db, reg, selections)
    total = svc.registration_total(event, lunch=bool(lunch), options_cents=gs.selections_total(selections))
    reg.total_amount_cents = total or None
    reg.payment_status = "pending" if total else None
    ctx.db.flush()
    ctx.audit("crea", "iscrizione evento", reg.id, f"{_name(reg)}: iscrizione sul posto ({event.title})")
    ctx.flash(f"{_name(reg)} è in lista" + (f": da incassare {svc.euro_text(total)}." if total else "."))
    return ctx.redirect(f"{PREFIX}/eventi/{event.id}/live/lista?apri={reg.id}")
