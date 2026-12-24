"""Giornata evento, parte "dal vivo": postazioni veloci, ritiro cibo, cassa, cruscotto, tempi.

Pagine pensate per il telefono in piedi, al sole. Le azioni passano da API JSON
(`/eventi/{id}/live/api/...`): accettano il token CSRF nell'header `x-csrf-token` e rispondono
sempre JSON `{"ok": bool, ...}` (errori di logica = 409, richieste sbagliate = 400/404).
La logica sta in `giornata_service.py`: qui solo HTTP, permessi e registro attività.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import func

from ..models import Event, EventRegistration
from . import eventi_service as ev
from . import giornata_service as gs
from .core import (
    PREFIX,
    Ctx,
    csv_response,
    get_ctx,
    not_found,
    templates,
    utcnow,
)
from .giornata_service import GiornataError
from .models_giornata import ORDER_STATUSES, PAYMENT_METHODS, EventOrder, EventStation, StationMark

router = APIRouter(prefix=PREFIX, include_in_schema=False)

CASSA_METHODS = {"contanti": "Contanti", "pos": "POS", "omaggio": "Omaggio"}


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


_rome = gs.to_rome


def rome_hm(value: datetime | None) -> str:
    local = _rome(value)
    return local.strftime("%H:%M") if local else ""


def rome_dt(value: datetime | None) -> str:
    local = _rome(value)
    return local.strftime("%d/%m/%Y %H:%M:%S") if local else ""


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _event(ctx: Ctx, event_id: int) -> Event:
    event = ctx.db.query(Event).filter(Event.id == event_id).first()
    if event is None:
        raise not_found("Evento")
    return event


def _station(ctx: Ctx, event: Event, station_id: int) -> EventStation:
    st = (
        ctx.db.query(EventStation)
        .filter(EventStation.id == station_id, EventStation.event_id == event.id)
        .first()
    )
    if st is None:
        raise not_found("Postazione")
    return st


class ApiError(Exception):
    def __init__(self, message: str, status: int = 409, **extra: Any) -> None:
        self.message = message
        self.status = status
        self.extra = extra


def _fail(error: ApiError) -> JSONResponse:
    return JSONResponse({"ok": False, "error": error.message, **error.extra}, status_code=error.status)


def _int(value: Any, default: int | None = None) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _flag(value: Any) -> bool:
    return str(value or "").lower() in {"1", "true", "on", "yes", "si", "sì"}


async def _payload(ctx: Ctx) -> dict[str, Any]:
    """Corpo della POST (form o JSON). Il CSRF è verificato da `ctx.form()`."""
    form = await ctx.form()
    data: dict[str, Any] = {k: form.get(k) for k in form.keys()}
    if not data and "json" in (ctx.request.headers.get("content-type") or "").lower():
        try:
            body = await ctx.request.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            data = body
    return data


def _registration(ctx: Ctx, event: Event, reg_id: Any) -> EventRegistration:
    rid = _int(reg_id)
    reg = None
    if rid is not None:
        reg = (
            ctx.db.query(EventRegistration)
            .filter(EventRegistration.id == rid, EventRegistration.event_id == event.id)
            .first()
        )
    if reg is None:
        raise ApiError("Iscritto non trovato.", 404)
    return reg


def _api_station(ctx: Ctx, event: Event, station_id: Any) -> EventStation:
    sid = _int(station_id)
    st = None
    if sid is not None:
        st = (
            ctx.db.query(EventStation)
            .filter(EventStation.id == sid, EventStation.event_id == event.id)
            .first()
        )
    if st is None:
        raise ApiError("Postazione non trovata.", 404)
    return st


def _counter(ctx: Ctx, event: Event, station_id: int) -> dict[str, int]:
    for row in gs.station_counters(ctx.db, event):
        if row["station"].id == station_id:
            return {k: v for k, v in row.items() if k != "station"}
    return {"due": 0, "done": 0, "people": 0, "people_done": 0}


def _card_with_action(ctx: Ctx, event: Event, reg: EventRegistration, station: EventStation | None, station_list=None) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    card = gs.registration_card(ctx.db, event, reg, station_list)
    if station is not None:
        mine = next((s for s in card["stations"] if s["id"] == station.id), None)
        if mine is None:
            card["action"] = {"state": "non_spetta", "due": 0, "done": 0, "remaining": 0}
        else:
            if not mine["applies"]:
                state = "non_spetta"
            elif mine["complete"]:
                state = "gia_fatto"
            elif station.require_paid and not card["pay"]["ok"]:
                state = "non_pagato"
            else:
                state = "ok"
            card["action"] = {
                "state": state,
                "due": mine["due"],
                "done": mine["done"],
                "remaining": max(0, mine["due"] - mine["done"]),
                "at": mine["at"],
                "at_hm": rome_hm(datetime.fromisoformat(mine["at"])) if mine["at"] else None,
                "kind": station.kind,
                "label": station.label,
            }
    return card


def _list_row(ctx: Ctx, event: Event, reg: EventRegistration) -> dict[str, Any]:
    """Riga aggiornata per la lista staff (`lista.js`)."""
    from .lista_service import people_rows

    ctx.db.expire_all()
    return people_rows(ctx.db, event, [reg])[0]


def _order_card(order: EventOrder) -> dict[str, Any]:
    card = gs.order_card(order)
    card["collected_at"] = _iso(order.collected_at)
    card["collected_hm"] = rome_hm(order.collected_at)
    card["paid_at"] = _iso(order.paid_at)
    card["delivered_total"] = sum(i.delivered_qty or 0 for i in order.items)
    card["status_label"] = ORDER_STATUSES.get(order.status, order.status)
    return card


def _order(ctx: Ctx, event: Event, order_id: Any) -> EventOrder:
    oid = _int(order_id)
    order = None
    if oid is not None:
        order = (
            ctx.db.query(EventOrder)
            .filter(EventOrder.id == oid, EventOrder.event_id == event.id)
            .first()
        )
    if order is None:
        raise ApiError("Ordine non trovato.", 404)
    return order


def _by(ctx: Ctx) -> tuple[int, str]:
    return ctx.user.id, ctx.user.label


def _reg_name(card: dict[str, Any]) -> str:
    bib = f" (#{card['bib']})" if card.get("bib") else ""
    return f"{card['name']}{bib}"


# ---------------------------------------------------------------------------
# Elenco eventi e scelta postazione
# ---------------------------------------------------------------------------


@router.get("/giornata", response_class=HTMLResponse)
def giornata_eventi(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    events = ctx.db.query(Event).order_by(Event.date.desc(), Event.id.desc()).all()
    today = date.today()
    recent = today - timedelta(days=3)
    soon = sorted(
        [e for e in events if e.date and e.date >= recent], key=lambda e: (e.date, e.id)
    )
    others = [e for e in events if e not in soon]
    counts = dict(
        ctx.db.query(EventRegistration.event_id, func.count(EventRegistration.id))
        .filter((EventRegistration.payment_status.is_(None)) | (EventRegistration.payment_status != "failed"))
        .group_by(EventRegistration.event_id)
        .all()
    )
    return ctx.render(
        "giornata_live_eventi.html",
        active="giornata",
        soon=soon,
        others=others,
        counts=counts,
        today=today,
    )


@router.get("/eventi/{event_id}/live", response_class=HTMLResponse)
def live_home(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    event = _event(ctx, event_id)
    counters = gs.station_counters(ctx.db, event)
    return ctx.render(
        "giornata_live_home.html",
        active="giornata",
        event=event,
        counters=counters,
        has_food=bool(gs.products(ctx.db, event.id)),
        can_see_config=ctx.can("giornata.config"),
    )


# ---------------------------------------------------------------------------
# Postazione (schermata veloce)
# ---------------------------------------------------------------------------


@router.get("/eventi/{event_id}/live/postazione/{station_id}", response_class=HTMLResponse)
def live_station(event_id: int, station_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    event = _event(ctx, event_id)
    station = _station(ctx, event, station_id)
    return ctx.render(
        "giornata_live_postazione.html",
        active="giornata",
        event=event,
        station=station,
        counter=_counter(ctx, event, station.id),
        api=f"{PREFIX}/eventi/{event.id}/live/api",
    )


@router.get("/eventi/{event_id}/live/api/cerca")
def api_cerca(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    event = _event(ctx, event_id)
    q = (ctx.request.query_params.get("q") or "").strip()
    station = None
    station_id = _int(ctx.request.query_params.get("station"))
    if station_id:
        station = _station(ctx, event, station_id)
    if not q:
        return JSONResponse({"ok": True, "q": q, "results": []})
    regs = gs.lookup_registrations(ctx.db, event, q)
    station_list = gs.stations(ctx.db, event.id)
    cards = [_card_with_action(ctx, event, r, station, station_list) for r in regs]
    payload: dict[str, Any] = {"ok": True, "q": q, "results": cards}
    if station is not None:
        payload["counter"] = _counter(ctx, event, station.id)
    return JSONResponse(payload)


@router.get("/eventi/{event_id}/live/api/contatore")
def api_contatore(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    event = _event(ctx, event_id)
    station = _station(ctx, event, _int(ctx.request.query_params.get("station"), 0) or 0)
    return JSONResponse({"ok": True, "counter": _counter(ctx, event, station.id)})


@router.post("/eventi/{event_id}/live/api/segna")
async def api_segna(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    data = await _payload(ctx)
    event = _event(ctx, event_id)
    try:
        station = _api_station(ctx, event, data.get("station_id"))
        reg = _registration(ctx, event, data.get("registration_id"))
        status = gs.station_statuses(ctx.db, event, reg, [station])[0]
        if not status.applies:
            raise ApiError(f"A questo iscritto non spetta «{station.label}».", 409, code="non_spetta")
        if status.complete:
            when = f" alle {rome_hm(status.mark.at)}" if status.mark and status.mark.at else ""
            raise ApiError(
                f"«{station.label}» già fatto{when}.", 409, code="gia_fatto",
                at=_iso(status.mark.at) if status.mark else None,
            )
        unpaid = bool(station.require_paid and not gs.is_paid_or_free(reg))
        force = _flag(data.get("force"))
        if unpaid and not force:
            raise ApiError(
                "Iscrizione non pagata.", 409, code="non_pagato", can_force=True, missing=ev.missing_cents(reg)
            )
        expected = _int(data.get("expected_done"))
        if expected is not None and expected != status.done:
            raise ApiError(
                "Lo stato è cambiato nel frattempo: ricontrolla e riprova.", 409, code="cambiato",
                card=_card_with_action(ctx, event, reg, station),
            )
        qty = None
        if station.kind == "consegna":
            asked = _int(data.get("quantity"))
            if asked is not None:
                qty = max(1, min(asked, status.remaining))
        before = status.done
        try:
            result = gs.mark_station(
                ctx.db, event, station, reg, quantity=qty,
                by_user_id=ctx.user.id, by_label=ctx.user.label, force=bool(unpaid and force),
            )
        except GiornataError as exc:
            ctx.db.rollback()
            raise ApiError(str(exc), 409) from exc
        forced = bool(unpaid and force)
        if forced and result.mark is not None:
            result.mark.note = f"Consegnato senza pagamento (forzato da {ctx.user.label})"[:300]
        added = max(1, result.done - before)
        card = _card_with_action(ctx, event, reg, station)
        ctx.audit(
            "consegna" if station.kind == "consegna" else "passaggio",
            "giornata",
            reg.id,
            f"{station.label} x{added} a {_reg_name(card)}" + (" — FORZATO: iscrizione non pagata" if forced else ""),
        )
    except ApiError as err:
        return _fail(err)
    return JSONResponse(
        {
            "ok": True,
            "added": added,
            "forced": forced,
            "at": card["action"].get("at"),
            "card": card,
            "row": _list_row(ctx, event, reg),
            "counter": _counter(ctx, event, station.id),
        }
    )


@router.post("/eventi/{event_id}/live/api/annulla")
async def api_annulla(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    data = await _payload(ctx)
    event = _event(ctx, event_id)
    try:
        station = _api_station(ctx, event, data.get("station_id"))
        reg = _registration(ctx, event, data.get("registration_id"))
        mark = (
            ctx.db.query(StationMark)
            .filter(StationMark.station_id == station.id, StationMark.registration_id == reg.id)
            .first()
        )
        if mark is None:
            raise ApiError("Non c'è niente da annullare.", 409, code="niente")
        qty = _int(data.get("quantity"))
        if qty and station.kind == "consegna" and (mark.quantity or 0) > qty:
            mark.quantity = (mark.quantity or 0) - qty
            ctx.db.flush()
            removed = qty
        else:
            removed = mark.quantity or 1
            gs.unmark_station(ctx.db, station, reg)
        card = _card_with_action(ctx, event, reg, station)
        ctx.audit("annulla", "giornata", reg.id, f"{station.label} x{removed} annullato per {_reg_name(card)}")
    except ApiError as err:
        return _fail(err)
    return JSONResponse(
        {
            "ok": True, "removed": removed, "card": card, "counter": _counter(ctx, event, station.id),
            "row": _list_row(ctx, event, reg),
        }
    )


# ---------------------------------------------------------------------------
# Ritiro cibo
# ---------------------------------------------------------------------------


@router.get("/eventi/{event_id}/live/cibo", response_class=HTMLResponse)
def live_cibo(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    event = _event(ctx, event_id)
    return ctx.render(
        "giornata_live_cibo.html",
        active="giornata",
        event=event,
        api=f"{PREFIX}/eventi/{event.id}/live/api",
    )


@router.get("/eventi/{event_id}/live/api/ordine")
def api_ordine(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    event = _event(ctx, event_id)
    q = (ctx.request.query_params.get("q") or "").strip()
    order = gs.find_order(ctx.db, event, q) if q else None
    if order is None:
        return JSONResponse({"ok": True, "q": q, "found": False, "order": None})
    return JSONResponse({"ok": True, "q": q, "found": True, "order": _order_card(order)})


def _delivered_units(order: EventOrder, item_id: int | None = None) -> int:
    return sum(i.delivered_qty or 0 for i in order.items if item_id is None or i.id == item_id)


@router.post("/eventi/{event_id}/live/api/consegna")
async def api_consegna(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    data = await _payload(ctx)
    event = _event(ctx, event_id)
    try:
        order = _order(ctx, event, data.get("order_id"))
        item_id = _int(data.get("item_id"))
        if order.status != "paid":
            raise ApiError("Ordine non pagato: non consegnare.", 409, code="non_pagato")
        targets = [i for i in order.items if item_id is None or i.id == item_id]
        if item_id is not None and not targets:
            raise ApiError("Riga dell'ordine non trovata.", 404)
        if all((i.delivered_qty or 0) >= i.quantity for i in targets):
            when = f" alle {rome_hm(order.collected_at)}" if order.collected_at else ""
            raise ApiError(f"Già consegnato{when}.", 409, code="gia_fatto", at=_iso(order.collected_at))
        expected = _int(data.get("expected_delivered"))
        if expected is not None and expected != _delivered_units(order, item_id):
            raise ApiError(
                "Lo stato è cambiato nel frattempo: ricontrolla e riprova.", 409, code="cambiato",
                order=_order_card(order),
            )
        before = _delivered_units(order)
        try:
            gs.deliver_order(ctx.db, order, item_id, _int(data.get("quantity")))
        except GiornataError as exc:
            ctx.db.rollback()
            raise ApiError(str(exc), 409) from exc
        added = _delivered_units(order) - before
        ctx.audit("consegna", "ordine cibo", order.id, f"Ordine {order.short_code}: consegnati {added} pezzi")
    except ApiError as err:
        return _fail(err)
    return JSONResponse({"ok": True, "added": added, "order": _order_card(order)})


@router.post("/eventi/{event_id}/live/api/consegna-annulla")
async def api_consegna_annulla(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    data = await _payload(ctx)
    event = _event(ctx, event_id)
    try:
        order = _order(ctx, event, data.get("order_id"))
        item_id = _int(data.get("item_id"))
        if _delivered_units(order, item_id) == 0:
            raise ApiError("Non c'è niente da annullare.", 409, code="niente")
        gs.undo_delivery(ctx.db, order, item_id)
        ctx.audit("annulla", "ordine cibo", order.id, f"Ordine {order.short_code}: consegna annullata")
    except ApiError as err:
        return _fail(err)
    return JSONResponse({"ok": True, "order": _order_card(order)})


# ---------------------------------------------------------------------------
# Cassa
# ---------------------------------------------------------------------------


@router.get("/eventi/{event_id}/live/cassa", response_class=HTMLResponse)
def live_cassa(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    event = _event(ctx, event_id)
    plist = gs.products(ctx.db, event.id, online_only=False)
    left = gs.stock_left(ctx.db, plist)
    items = [
        {
            "id": p.id,
            "name": p.name,
            "category": p.category or "Altro",
            "price": p.price_cents or 0,
            "left": left.get(p.id),
        }
        for p in plist
    ]
    return ctx.render(
        "giornata_live_cassa.html",
        active="giornata",
        event=event,
        products=items,
        methods=CASSA_METHODS,
        api=f"{PREFIX}/eventi/{event.id}/live/api",
    )


def _parse_cart(raw: Any) -> dict[int, int]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise ApiError("Carrello non valido.", 400) from exc
    if not isinstance(raw, dict):
        raise ApiError("Carrello non valido.", 400)
    cart: dict[int, int] = {}
    for key, value in raw.items():
        pid, qty = _int(key), _int(value)
        if pid is None or qty is None or qty < 0:
            raise ApiError("Carrello non valido.", 400)
        if qty:
            cart[pid] = qty
    return cart


def _qr_svg(request, event: Event, order: EventOrder) -> str:  # type: ignore[no-untyped-def]
    try:
        import segno
    except ImportError:  # pragma: no cover
        return ""
    url = f"{str(request.base_url).rstrip('/')}/eventi/{event.slug}/ordine/{order.token}"
    return segno.make(url, error="q").svg_inline(scale=6, border=2)


@router.post("/eventi/{event_id}/live/api/cassa")
async def api_cassa(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    data = await _payload(ctx)
    event = _event(ctx, event_id)
    try:
        method = str(data.get("method") or "").strip()
        if method not in CASSA_METHODS:
            raise ApiError("Scegli come paga il cliente: contanti, POS o omaggio.", 400)
        cart = _parse_cart(data.get("cart"))
        deliver = _flag(data.get("deliver"))
        ref = "".join(ch for ch in str(data.get("client_ref") or "") if ch.isalnum() or ch in "-_")[:60]
        marker = f"cassa:{ref}" if ref else None
        order = None
        if marker:  # stesso invio ripetuto (rete lenta, doppio tap): restituisce l'ordine già fatto
            order = (
                ctx.db.query(EventOrder)
                .filter(EventOrder.event_id == event.id, EventOrder.notes == marker)
                .first()
            )
        created = order is None
        if order is None:
            try:
                order = gs.build_order(
                    ctx.db, event, cart, channel="cassa",
                    buyer_name=str(data.get("buyer_name") or "") or None,
                    created_by_label=ctx.user.label,
                )
            except GiornataError as exc:
                ctx.db.rollback()
                raise ApiError(str(exc), 409) from exc
            order.notes = marker
            gs.mark_order_paid(order, method)
            if deliver:
                gs.deliver_order(ctx.db, order)
            ctx.audit(
                "incasso", "ordine cibo", order.id,
                f"Cassa: ordine {order.short_code} {gs.euro(order.total_cents)} ({CASSA_METHODS[method]})"
                + (", consegnato subito" if deliver else ""),
            )
        card = _order_card(order)
        qr = "" if order.collected_at else _qr_svg(ctx.request, event, order)
    except ApiError as err:
        return _fail(err)
    return JSONResponse(
        {
            "ok": True,
            "created": created,
            "order": card,
            "total_cents": order.total_cents,
            "code": order.short_code,
            "qr": qr,
        }
    )


# ---------------------------------------------------------------------------
# Cruscotto
# ---------------------------------------------------------------------------


def _dashboard_data(ctx: Ctx, event: Event) -> dict[str, Any]:
    regs = ctx.db.query(EventRegistration).filter(EventRegistration.event_id == event.id).all()
    live_regs = [r for r in regs if (r.payment_status or "") != "failed"]
    stats = gs.order_stats(ctx.db, event)
    paid_orders = (
        ctx.db.query(EventOrder).filter(EventOrder.event_id == event.id, EventOrder.status == "paid").all()
    )
    plist = gs.products(ctx.db, event.id, online_only=False, active_only=False)
    left = gs.stock_left(ctx.db, plist)
    stock = {p.name: left.get(p.id) for p in plist}
    for row in stats.by_product:
        row["left"] = stock.get(row["name"])
    return {
        "event": event,
        "total": len(live_regs),
        "arrived": sum(1 for r in live_regs if r.checked_in_at),
        "unpaid": sum(1 for r in live_regs if not gs.is_paid_or_free(r)),
        "counters": gs.station_counters(ctx.db, event),
        "stats": stats,
        "orders_online": sum(1 for o in paid_orders if o.channel == "online"),
        "orders_cassa": sum(1 for o in paid_orders if o.channel != "online"),
        "orders_open": sum(1 for o in paid_orders if not o.collected_at),
        "show_money": ctx.can("contabilita.view") or ctx.can("eventi.edit"),
        "method_labels": PAYMENT_METHODS,
        "now": rome_dt(utcnow()),
    }


@router.get("/eventi/{event_id}/live/cruscotto", response_class=HTMLResponse)
def live_cruscotto(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    event = _event(ctx, event_id)
    data = _dashboard_data(ctx, event)
    if ctx.request.query_params.get("frag"):  # aggiornamento automatico: solo il blocco dei dati
        return templates.TemplateResponse(ctx.request, "giornata_live_cruscotto_dati.html", {"request": ctx.request, **data})
    return ctx.render(
        "giornata_live_cruscotto.html",
        active="giornata",
        event=event,
        fragment_url=f"{PREFIX}/eventi/{event.id}/live/cruscotto?frag=1",
        **{k: v for k, v in data.items() if k != "event"},
    )


# ---------------------------------------------------------------------------
# Tempi
# ---------------------------------------------------------------------------


@router.get("/eventi/{event_id}/live/tempi")
def live_tempi(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.operate")
    event = _event(ctx, event_id)
    rows = gs.results(ctx.db, event)
    badges = sorted({b["badge"] for r in rows for b in r["choices"] if b["badge"]})
    selected = (ctx.request.query_params.get("scelta") or "").strip()
    if selected:
        rows = [r for r in rows if any(b["badge"] == selected for b in r["choices"])]
    for pos, row in enumerate(rows, start=1):
        row["pos"] = pos
        row["start_text"] = rome_dt(row["start"])
        row["finish_text"] = rome_dt(row["finish"])
        row["scelte"] = ", ".join(
            f"{b['badge']} x{b['qty']}" if b["qty"] and b["qty"] > 1 else b["badge"] for b in row["choices"]
        )
    if ctx.request.query_params.get("formato") == "csv":
        ctx.audit("esporta", "giornata", event.id, f"Tempi{' ' + selected if selected else ''}")
        return csv_response(
            f"tempi-{event.slug}{'-' + selected if selected else ''}.csv",
            ["Pos", "Pettorale", "Cognome", "Nome", "Squadra", "Scelte", "Partenza", "Arrivo", "Tempo"],
            [
                [
                    r["pos"], r["reg"].bib_number or "", r["reg"].last_name or "", r["reg"].first_name or "",
                    r["reg"].team_name or "", r["scelte"], r["start_text"], r["finish_text"], r["elapsed_text"],
                ]
                for r in rows
            ],
        )
    return ctx.render(
        "giornata_live_tempi.html",
        active="giornata",
        event=event,
        rows=rows,
        badges=badges,
        selected=selected,
    )
