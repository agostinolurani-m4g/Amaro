"""Giornata evento, lato pubblico: opzioni nel modulo d'iscrizione, pass con QR, cibo online.

Logica di dominio in `gestionale/giornata_service.py`; qui solo HTTP/template.
Le rotte girano con il filtro società del dominio (come le altre rotte eventi).
Gli aiuti di `main.py` (template, Nexi, email) si importano al momento dell'uso per
evitare l'import circolare.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Mapping

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from .config import settings
from .database import get_session
from .gestionale import eventi_service as ev
from .gestionale import giornata_service as gs
from .gestionale.models_giornata import ORDER_STATUSES, EventOrder
from .m4g_qr import make_qr
from .models import Event, EventRegistration

logger = logging.getLogger(__name__)
router = APIRouter()

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _main():  # type: ignore[no-untyped-def]
    from . import main

    return main


# ---------------------------------------------------------------------------
# Aiuti
# ---------------------------------------------------------------------------


async def raw_form(request: Request) -> FormData:
    """Form grezzo (Starlette lo memorizza: vale anche insieme ai parametri Form/File)."""
    return await request.form()


async def nexi_return_params(request: Request) -> dict[str, str]:
    """Parametri di ritorno Nexi: query string + eventuale form (POST)."""
    params: dict[str, str] = dict(request.query_params)
    if request.method == "POST":
        try:
            form = await request.form()
            params.update({k: str(v) for k, v in form.items() if isinstance(v, str)})
        except Exception:  # corpo non form: si usano solo i parametri in query
            logger.warning("Corpo del ritorno Nexi non leggibile come form")
    return params


def abs_url(request: Request | None, path: str) -> str:
    base = (settings.app_public_url or "").strip().rstrip("/")
    if not base and request is not None:
        base = str(request.base_url).rstrip("/")
    return f"{base}{path}"


def pass_path(event: Event, reg: EventRegistration) -> str:
    return f"/eventi/{event.slug}/pass/{gs.ensure_pass_token(reg)}"


def order_path(event: Event, order: EventOrder) -> str:
    return f"/eventi/{event.slug}/ordine/{order.token}"


def qr_svg(url: str) -> str:
    from markupsafe import Markup

    return Markup(make_qr(url).svg_inline(scale=8, border=3, dark="#000000", light="#ffffff"))


def local_time(value: datetime | None) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo

        value = value.astimezone(ZoneInfo("Europe/Rome"))
    except Exception:
        value = value.astimezone()
    return value.strftime("%H:%M")


def _get_event(db: Session, slug: str) -> Event:
    event = db.query(Event).filter_by(slug=slug).first()
    if not event:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evento non trovato")
    return event


def _get_public_event(db: Session, slug: str) -> Event:
    """Come `_get_event`, ma le bozze non esistono. Pass e ordini già emessi restano invece validi."""
    event = _get_event(db, slug)
    if event.is_draft:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evento non trovato")
    return event


def _page(request: Request, template: str, context: dict[str, Any], status_code: int = 200, private: bool = True):  # type: ignore[no-untyped-def]
    main = _main()
    response = main.templates.TemplateResponse(
        template,
        {"request": request, "settings": settings, "euro": gs.euro, **context},
        status_code=status_code,
    )
    if private:
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers["Cache-Control"] = "no-store"
    return response


# ---------------------------------------------------------------------------
# Modulo d'iscrizione: opzioni
# ---------------------------------------------------------------------------


def _values_from_form(groups: list, form: Mapping[str, Any] | None) -> dict[str, Any]:
    """Valori scelti da ripresentare nel modulo: {"opt_<gid>": [ids], "qty_<cid>": n}."""
    values: dict[str, Any] = {}
    if form is None:
        return values
    getlist = getattr(form, "getlist", None)
    for group in groups:
        if group.kind == "qty":
            for choice in group.choices:
                raw = form.get(f"qty_{choice.id}")
                values[f"qty_{choice.id}"] = gs._as_int(raw, 0)
        else:
            raw_list = getlist(f"opt_{group.id}") if callable(getlist) else [form.get(f"opt_{group.id}")]
            values[f"opt_{group.id}"] = [str(v) for v in raw_list if v is not None and str(v).strip()]
    return values


def option_context(db: Session, event: Event, form: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Variabili di template per le opzioni d'iscrizione (vuote se l'evento non ne ha)."""
    groups = gs.option_groups(db, event.id, public_only=True)
    if not groups:
        return {"option_groups": []}
    return {
        "option_groups": groups,
        "option_left": gs.choices_left(db, groups),
        "option_values": _values_from_form(groups, form),
        "option_base_cents": event.event_price_cents or 0,
        "option_medical_ids": [c.id for g in groups for c in g.choices if c.requires_medical],
        "euro": gs.euro,
    }


def parse_registration_options(
    db: Session, event: Event, form: Mapping[str, Any]
) -> tuple[list[gs.Selection], list[str]]:
    groups = gs.option_groups(db, event.id, public_only=True)
    if not groups:
        return [], []
    return gs.parse_form_choices(db, groups, form)


def registration_confirmation_email(request: Request, event: Event, reg: EventRegistration) -> None:
    """Iscrizione gratuita con pass: manda il link (le iscrizioni a pagamento hanno la loro email)."""
    if not reg.email:
        return
    try:
        db = Session.object_session(reg)
        uses_giornata = bool(
            db is not None
            and (gs.has_options(db, event.id) or gs.stations(db, event.id) or event.food_online_open)
        )
        if not uses_giornata:
            return
        first = (reg.first_name or "").strip() or "atleta"
        body = (
            f"Ciao {first},\n\nla tua iscrizione a \"{event.title}\" è registrata.\n\n"
            "Il tuo pass personale (QR da mostrare alle postazioni il giorno dell'evento):\n"
            f"{abs_url(request, pass_path(event, reg))}\n\n"
            f"— {settings.app_name}\n"
        )
        _main()._smtp_send_transactional(reg.email, f"{event.title} - il tuo pass", body)
    except Exception:
        logger.exception("Email del pass non inviata")


def pass_link_lines(event: Event, reg: EventRegistration) -> list[str]:
    """Righe da aggiungere alle email di conferma pagamento."""
    if not reg.pass_token:
        return []
    base = (settings.app_public_url or "").strip().rstrip("/")
    if not base:
        return [f"Il tuo pass con QR per le postazioni: /eventi/{event.slug}/pass/{reg.pass_token}"]
    return [
        "Il tuo pass con QR da mostrare alle postazioni:",
        f"{base}/eventi/{event.slug}/pass/{reg.pass_token}",
    ]


# ---------------------------------------------------------------------------
# Pass
# ---------------------------------------------------------------------------


def _find_registration_by_pass(db: Session, event: Event, token: str | None) -> EventRegistration | None:
    if not token:
        return None
    return (
        db.query(EventRegistration)
        .filter(EventRegistration.event_id == event.id, EventRegistration.pass_token == token)
        .first()
    )


@router.get("/eventi/{slug}/pass/{token}", response_class=HTMLResponse, name="giornata_pass")
def pass_page(request: Request, slug: str, token: str, db: Session = Depends(get_session)):  # type: ignore[no-untyped-def]
    event = db.query(Event).filter_by(slug=slug).first()
    reg = _find_registration_by_pass(db, event, token) if event else None
    if not event or not reg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pass non trovato")
    choices = gs.registration_choices(db, [reg.id]).get(reg.id, [])
    statuses = gs.station_statuses(db, event, reg, choices=choices)
    pay_key, pay_label, _tone = ev.pay_state(reg)
    stations_view = []
    for s in statuses:
        if not s.applies:
            continue
        when = local_time(s.mark.at) if s.mark and s.mark.at else ""
        stations_view.append(
            {
                "label": s.station.label,
                "kind": s.station.kind,
                "complete": s.complete,
                "due": s.due,
                "done": s.done,
                "when": when,
            }
        )
    orders = (
        db.query(EventOrder)
        .filter(EventOrder.registration_id == reg.id, EventOrder.status.in_(("pending", "paid")))
        .order_by(EventOrder.id.desc())
        .all()
    )
    url = abs_url(request, f"/eventi/{event.slug}/pass/{reg.pass_token}")
    return _page(
        request,
        "giornata_pass.html",
        {
            "event": event,
            "reg": reg,
            "pass_url": url,
            "qr": qr_svg(url),
            "badges": gs.choice_badges(choices),
            "pay_key": pay_key,
            "pay_label": pay_label,
            "due": ev.is_due(reg),
            "stations_view": stations_view,
            "orders": [(o, order_path(event, o)) for o in orders],
            "total": gs.euro(reg.total_amount_cents) if reg.total_amount_cents else None,
        },
    )


# ---------------------------------------------------------------------------
# Cibo online
# ---------------------------------------------------------------------------


def _menu(db: Session, event: Event) -> tuple[list[tuple[str, list]], dict[int, int | None]]:
    items = gs.products(db, event.id, online_only=True)
    left = gs.stock_left(db, items)
    groups: dict[str, list] = {}
    for p in items:
        groups.setdefault((p.category or "Menu").strip() or "Menu", []).append(p)
    return list(groups.items()), left


def _food_context(
    db: Session,
    event: Event,
    reg: EventRegistration | None,
    form: Mapping[str, Any] | None = None,
    errors: list[str] | None = None,
) -> dict[str, Any]:
    menu, left = _menu(db, event)
    cart: dict[int, int] = {}
    if form is not None:
        for p in [p for _, items in menu for p in items]:
            q = gs._as_int(form.get(f"qty_{p.id}"), 0)
            if q > 0:
                cart[p.id] = q
    values = {
        "name": (form.get("name") if form is not None else None)
        or (f"{reg.first_name or ''} {reg.last_name or ''}".strip() if reg else ""),
        "email": (form.get("email") if form is not None else None) or (reg.email if reg and reg.email else ""),
        "phone": (form.get("phone") if form is not None else None) or (reg.phone if reg and reg.phone else ""),
    }
    return {
        "event": event,
        "open": bool(event.food_online_open),
        "menu": menu,
        "left": left,
        "cart": cart,
        "values": values,
        "errors": errors or [],
        "pass_token": reg.pass_token if reg else "",
        "max_qty": gs.MAX_CART_QTY,
    }


@router.get("/eventi/{slug}/cibo", response_class=HTMLResponse, name="giornata_food")
def food_page(request: Request, slug: str, db: Session = Depends(get_session)):  # type: ignore[no-untyped-def]
    event = _get_public_event(db, slug)
    reg = _find_registration_by_pass(db, event, request.query_params.get("pass"))
    return _page(request, "giornata_food.html", _food_context(db, event, reg), private=False)


@router.post("/eventi/{slug}/cibo", response_class=HTMLResponse)
def food_checkout(  # type: ignore[no-untyped-def]
    request: Request,
    slug: str,
    form: FormData = Depends(raw_form),
    db: Session = Depends(get_session),
):
    main = _main()
    event = _get_public_event(db, slug)
    reg = _find_registration_by_pass(db, event, str(form.get("pass") or ""))
    if not event.food_online_open:
        return _page(request, "giornata_food.html", _food_context(db, event, reg), private=False)

    name = str(form.get("name") or "").strip()
    email = str(form.get("email") or "").strip()
    phone = str(form.get("phone") or "").strip()
    errors: list[str] = []
    if not name:
        errors.append("Il nome è obbligatorio.")
    if not EMAIL_RE.match(email):
        errors.append("Serve un'email valida: ti mandiamo lì il QR dell'ordine.")
    cart: dict[int, int] = {}
    for key in form.keys():
        if key.startswith("qty_"):
            pid = gs._as_int(key[4:], -1)
            qty = gs._as_int(form.get(key), 0)
            if pid > 0 and qty > 0:
                cart[pid] = qty
    if not cart:
        errors.append("Il carrello è vuoto.")
    order = None
    if not errors:
        main._require_nexi_client()  # prima di riservare la scorta
        try:
            order = gs.build_order(
                db,
                event,
                cart,
                channel="online",
                buyer_name=name,
                buyer_email=email,
                buyer_phone=phone,
                registration_id=reg.id if reg else None,
            )
        except gs.GiornataError as exc:
            db.rollback()
            errors.append(str(exc))
    if errors or order is None:
        return _page(
            request, "giornata_food.html", _food_context(db, event, reg, form, errors),
            status_code=status.HTTP_400_BAD_REQUEST, private=False,
        )
    if (order.total_cents or 0) <= 0:
        gs.mark_order_paid(order, "omaggio")
        db.commit()
        return RedirectResponse(order_path(event, order), status_code=status.HTTP_303_SEE_OTHER)
    order.reference = main.build_payment_reference("EVO")
    db.commit()
    return _payment_page(request, event, order)


def _payment_page(request: Request, event: Event, order: EventOrder):  # type: ignore[no-untyped-def]
    main = _main()
    ref = order.reference or ""
    ctx = main._require_nexi_client().prepare_payment(
        amount_cents=order.total_cents,
        order_id=ref,
        description=f"Ordine cibo {event.title}",
        email=order.buyer_email,
        success_url=f"{settings.nexipay_success_url}?ref={ref}",
        failure_url=f"{settings.nexipay_failure_url}?ref={ref}",
        notify_url=main._membership_notify_url(),
    )
    return _page(
        request,
        "giornata_food_payment.html",
        {"event": event, "order": order, "payment": ctx, "order_url": order_path(event, order)},
    )


# ---------------------------------------------------------------------------
# Ordine
# ---------------------------------------------------------------------------


def _find_order(db: Session, event: Event, token: str) -> EventOrder:
    order = (
        db.query(EventOrder).filter(EventOrder.event_id == event.id, EventOrder.token == token).first()
    )
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ordine non trovato")
    return order


@router.get("/eventi/{slug}/ordine/{token}", response_class=HTMLResponse, name="giornata_order")
def order_page(request: Request, slug: str, token: str, db: Session = Depends(get_session)):  # type: ignore[no-untyped-def]
    event = _get_event(db, slug)
    order = _find_order(db, event, token)
    url = abs_url(request, order_path(event, order))
    return _page(
        request,
        "giornata_order.html",
        {
            "event": event,
            "order": order,
            "card": gs.order_card(order),
            "status_label": ORDER_STATUSES.get(order.status, order.status),
            "order_url": url,
            "qr": qr_svg(url),
            "verifying": request.query_params.get("verifica") == "1",
            "payable": order.status in ("pending", "failed") and order.channel == "online",
            "food_note": event.food_note,
        },
    )


@router.get("/eventi/{slug}/ordine/{token}/stato", name="giornata_order_status")
def order_status(slug: str, token: str, db: Session = Depends(get_session)) -> JSONResponse:
    event = _get_event(db, slug)
    order = _find_order(db, event, token)
    card = gs.order_card(order)
    return JSONResponse(
        {
            "status": order.status,
            "label": ORDER_STATUSES.get(order.status, order.status),
            "paid": card["paid"],
            "collected": card["collected"],
            "items": card["items"],
        },
        headers={"Cache-Control": "no-store"},
    )


@router.get("/eventi/{slug}/ordine/{token}/paga", response_class=HTMLResponse)
def order_pay(request: Request, slug: str, token: str, db: Session = Depends(get_session)):  # type: ignore[no-untyped-def]
    main = _main()
    event = _get_event(db, slug)
    order = _find_order(db, event, token)
    if order.status == "paid" or order.channel != "online" or (order.total_cents or 0) <= 0:
        return RedirectResponse(order_path(event, order), status_code=status.HTTP_303_SEE_OTHER)
    if order.status == "annullato":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ordine annullato")
    main._require_nexi_client()
    if order.status == "failed" or not order.reference:
        # nuovo tentativo: Nexi vuole un codTrans diverso per ogni tentativo
        order.reference = main.build_payment_reference("EVO")
        order.status = "pending"
        db.commit()
    return _payment_page(request, event, order)


# ---------------------------------------------------------------------------
# Esito Nexi (ritorno del browser e notifica server-to-server)
# ---------------------------------------------------------------------------


def _verified_ok(params: Mapping[str, Any], order: EventOrder) -> bool:
    """MAC valido, stesso codTrans, esito OK, importo e divisa esatti."""
    client = _main().nexi_client
    if client is None or not params:
        return False
    if not client.verify_result(params):
        return False
    return (
        str(params.get("codTrans") or "") == (order.reference or "\0")
        and str(params.get("esito") or "") == "OK"
        and str(params.get("importo") or "") == str(order.total_cents)
        and str(params.get("divisa") or "EUR") == "EUR"
    )


def _send_order_email(request: Request | None, event: Event, order: EventOrder) -> None:
    if not order.buyer_email:
        return
    lines = [
        f"Ciao {(order.buyer_name or '').strip() or 'amico'},",
        "",
        f"il pagamento del tuo ordine per \"{event.title}\" è andato a buon fine.",
        "",
        f"Codice ordine: {order.short_code}",
    ]
    for item in order.items:
        lines.append(f"  {item.quantity} x {item.name}")
    lines += [
        f"Totale: {gs.euro(order.total_cents)}",
        "",
        "Mostra il QR di questa pagina allo stand (o detta il codice) per ritirare senza coda:",
        abs_url(request, order_path(event, order)),
        "",
        f"— {settings.app_name}",
    ]
    _main()._smtp_send_transactional(order.buyer_email, f"{event.title} - il tuo ordine {order.short_code}", "\n".join(lines))


def settle_order(db: Session, request: Request | None, event: Event, order: EventOrder) -> bool:
    """Segna pagato (una volta sola) e manda l'email col QR. True se appena pagato."""
    if order.status == "annullato":
        return False
    if not gs.mark_order_paid(order, "nexi"):
        return False
    db.commit()
    try:
        _send_order_email(request, event, order)
    except Exception:
        logger.exception("Email ordine %s non inviata", order.short_code)
    return True


def apply_evo_return(ref: str, db: Session, success: bool, params: Mapping[str, Any] | None, request: Request | None) -> dict[str, object]:
    """Ritorno del browser per un ordine EVO: paga SOLO con MAC, esito e importo verificati."""
    order = db.query(EventOrder).filter(EventOrder.reference == ref).first()
    event = db.get(Event, order.event_id) if order else None
    if not order or not event:
        return {"return_url": "/", "label": "Ordine non trovato"}
    url = order_path(event, order)
    if success:
        if _verified_ok(params or {}, order):
            settle_order(db, request, event, order)
        elif order.status != "paid":
            url += "?verifica=1"
    return {"redirect_url": url, "return_url": url}


def apply_evo_notification(db: Session, params: Mapping[str, Any], request: Request | None) -> str:
    """Notifica server-to-server (MAC già verificato dal chiamante)."""
    ref = str(params.get("codTrans") or "")
    order = db.query(EventOrder).filter(EventOrder.reference == ref).first()
    if not order:
        logger.info("Notifica Nexi %s: nessun ordine collegato", ref)
        return "nessun ordine"
    event = db.get(Event, order.event_id)
    if event is None:
        return "evento mancante"
    if str(params.get("importo") or "") != str(order.total_cents) or str(params.get("divisa") or "EUR") != "EUR":
        logger.warning("Notifica Nexi %s scartata: importo %s, atteso %s", ref, params.get("importo"), order.total_cents)
        return "importo errato"
    if str(params.get("esito") or "") == "OK":
        settle_order(db, request, event, order)
        return "pagato"
    if order.status == "pending":
        order.status = "failed"
        db.commit()
    return "non riuscito"
