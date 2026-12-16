"""Giornata evento: configurazione (opzioni d'iscrizione, postazioni, prodotti cibo)."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from ..models import Event
from . import giornata_service as gs
from .core import (
    PREFIX,
    Ctx,
    GestionaleError,
    form_flag,
    form_text,
    get_ctx,
    not_found,
    parse_euro,
    parse_int,
)
from .models_giornata import (
    OPTION_KINDS,
    STATION_KINDS,
    TIMING_ROLES,
    EventOptionChoice,
    EventOptionGroup,
    EventProduct,
    EventStation,
    RegistrationChoice,
    StationMark,
)

router = APIRouter(prefix=PREFIX, include_in_schema=False)


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def _event(ctx: Ctx, event_id: int) -> Event:
    event = ctx.db.query(Event).filter(Event.id == event_id).first()
    if event is None:
        raise not_found("Evento")
    return event


def _base(event: Event) -> str:
    return f"{PREFIX}/eventi/{event.id}/giornata"


def _back(ctx: Ctx, url: str, message: str | None = None, kind: str = "ok"):  # type: ignore[no-untyped-def]
    if message:
        ctx.flash(message, kind)
    return ctx.redirect(url)


def _move(items: list, item, direction: int) -> None:  # type: ignore[no-untyped-def]
    """Sposta `item` su (-1) o giù (+1) nella lista già ordinata, rinumerando `position`."""
    for i, it in enumerate(items):
        it.position = i
    idx = next((i for i, it in enumerate(items) if it.id == item.id), None)
    if idx is None:
        return
    target = idx + direction
    if 0 <= target < len(items):
        items[idx].position, items[target].position = items[target].position, items[idx].position


def _next_position(items: list) -> int:
    return max((it.position or 0 for it in items), default=-1) + 1


def _strip_conditions(ctx: Ctx, event: Event, choice_ids: set[int]) -> None:
    """Toglie scelte eliminate dalle condizioni delle postazioni."""
    for st in gs.stations(ctx.db, event.id, active_only=False):
        ids = st.condition_ids()
        if choice_ids & set(ids):
            st.set_condition_ids([i for i in ids if i not in choice_ids])


def _group(ctx: Ctx, event: Event, group_id: int | None) -> EventOptionGroup:
    g = (
        ctx.db.query(EventOptionGroup)
        .filter(EventOptionGroup.id == (group_id or 0), EventOptionGroup.event_id == event.id)
        .first()
    )
    if g is None:
        raise not_found("Opzione")
    return g


def _int_field(form, name: str, minimum: int, maximum: int, label: str, errors: list[str]) -> int | None:  # type: ignore[no-untyped-def]
    try:
        return parse_int(form.get(name), minimum=minimum, maximum=maximum)
    except ValueError as exc:
        errors.append(f"{label}: {exc}")
        return None


def _money_field(form, name: str, label: str, errors: list[str]) -> int:  # type: ignore[no-untyped-def]
    try:
        return parse_euro(form.get(name)) or 0
    except ValueError as exc:
        errors.append(f"{label}: {exc}")
        return 0


def _fail(ctx: Ctx, url: str, errors: list[str]):  # type: ignore[no-untyped-def]
    ctx.db.rollback()
    return _back(ctx, url, " ".join(errors), "bad")


def _action_id(form, name: str) -> int | None:  # type: ignore[no-untyped-def]
    try:
        return int(str(form.get(name) or "").strip())
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Panoramica
# ---------------------------------------------------------------------------


@router.get("/eventi/{event_id}/giornata")
def giornata_home(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    event = _event(ctx, event_id)
    groups = gs.option_groups(ctx.db, event.id)
    all_stations = gs.stations(ctx.db, event.id, active_only=False)
    prods = gs.products(ctx.db, event.id, active_only=False)
    counters = {c["station"].id: c for c in gs.station_counters(ctx.db, event)}
    usage = gs.choice_usage(ctx.db, [c.id for g in groups for c in g.choices])
    stats = gs.order_stats(ctx.db, event)
    return ctx.render(
        "giornata_home.html",
        active="eventi",
        event=event,
        section="giornata",
        groups=groups,
        stations=all_stations,
        counters=counters,
        usage=usage,
        products=prods,
        stats=stats,
        can_config=ctx.can("giornata.config"),
        is_empty=not gs.has_config(ctx.db, event.id),
        can_template=not groups and not all_stations,
    )


@router.post("/eventi/{event_id}/giornata/modello")
async def giornata_template(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.config")
    event = _event(ctx, event_id)
    await ctx.form()
    if not gs.apply_giro_template(ctx.db, event):
        return _back(ctx, _base(event), "L'evento ha già opzioni o postazioni: il modello non è stato applicato.", "warn")
    ctx.audit("modello", "giornata evento", event.id, f"Modello Giro d'Amaro su «{event.title}»")
    return _back(ctx, _base(event), "Modello creato: ora regola prezzi, posti e postazioni.")


# ---------------------------------------------------------------------------
# Opzioni d'iscrizione
# ---------------------------------------------------------------------------


@router.get("/eventi/{event_id}/giornata/opzioni")
def opzioni_page(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    event = _event(ctx, event_id)
    groups = gs.option_groups(ctx.db, event.id)
    choice_ids = [c.id for g in groups for c in g.choices]
    usage = gs.choice_usage(ctx.db, choice_ids)
    return ctx.render(
        "giornata_opzioni.html",
        active="eventi",
        event=event,
        section="giornata",
        groups=groups,
        usage=usage,
        kinds=list(OPTION_KINDS.items()),
        can_config=ctx.can("giornata.config"),
    )


@router.post("/eventi/{event_id}/giornata/opzioni")
async def opzioni_save(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.config")
    event = _event(ctx, event_id)
    form = await ctx.form()
    url = f"{_base(event)}/opzioni"
    action = form.get("action") or ""
    errors: list[str] = []

    if action == "gruppo_salva":
        gid = _action_id(form, "group_id")
        label = form_text(form, "label", 120)
        if not label:
            errors.append("Nome dell'opzione obbligatorio.")
        kind = (form.get("kind") or "single").strip()
        if kind not in OPTION_KINDS:
            errors.append("Tipo di opzione non valido.")
        max_qty = _int_field(form, "max_qty", 1, 50, "Quantità massima", errors)
        if errors:
            return _fail(ctx, url, errors)
        if gid:
            g = _group(ctx, event, gid)
            summary = f"modificata «{label}»"
        else:
            g = EventOptionGroup(event_id=event.id, position=_next_position(gs.option_groups(ctx.db, event.id)))
            ctx.db.add(g)
            summary = f"creata «{label}»"
        g.label = label
        g.help_text = form_text(form, "help_text", 300)
        g.kind = kind
        g.required = form_flag(form, "required")
        g.public = form_flag(form, "public")
        g.max_qty = max_qty or 5
        ctx.db.flush()
        ctx.audit("opzione", "giornata evento", g.id, f"{event.title}: {summary}")
        return _back(ctx, url, "Opzione salvata.")

    if action in ("gruppo_su", "gruppo_giu"):
        g = _group(ctx, event, _action_id(form, "group_id"))
        _move(gs.option_groups(ctx.db, event.id), g, -1 if action == "gruppo_su" else 1)
        ctx.audit("sposta", "giornata evento", g.id, f"{event.title}: opzione «{g.label}»")
        return _back(ctx, url)

    if action == "gruppo_elimina":
        g = _group(ctx, event, _action_id(form, "group_id"))
        ids = [c.id for c in g.choices]
        if ids and ctx.db.query(RegistrationChoice.id).filter(RegistrationChoice.choice_id.in_(ids)).first():
            return _back(
                ctx, url,
                f"«{g.label}» ha scelte già prese da iscritti: non si elimina. Disattiva le scelte che non vuoi più offrire.",
                "bad",
            )
        label = g.label
        _strip_conditions(ctx, event, set(ids))
        ctx.db.delete(g)
        ctx.audit("elimina", "giornata evento", g.id, f"{event.title}: opzione «{label}»")
        return _back(ctx, url, f"Opzione «{label}» eliminata.")

    if action in ("scelta_salva", "scelta_su", "scelta_giu", "scelta_elimina"):
        gid = _action_id(form, "group_id")
        g = _group(ctx, event, gid)
        cid = _action_id(form, "choice_id")
        choice = None
        if cid:
            choice = next((c for c in g.choices if c.id == cid), None)
            if choice is None:
                raise not_found("Scelta")

        if action == "scelta_salva":
            label = form_text(form, "label", 120)
            if not label:
                errors.append("Nome della scelta obbligatorio.")
            price = _money_field(form, "price", "Prezzo", errors)
            capacity = _int_field(form, "capacity", 0, 100000, "Posti", errors)
            if errors:
                return _fail(ctx, url, errors)
            if choice is None:
                choice = EventOptionChoice(group_id=g.id, position=_next_position(list(g.choices)))
                ctx.db.add(choice)
            choice.label = label
            code = form_text(form, "code", 20)
            choice.code = code.upper() if code else None
            choice.description = form_text(form, "description", 300)
            choice.price_cents = price
            choice.capacity = capacity
            choice.requires_medical = form_flag(form, "requires_medical")
            choice.active = form_flag(form, "active")
            ctx.db.flush()
            ctx.audit("scelta", "giornata evento", choice.id, f"{event.title}: «{g.label}» → «{label}»")
            return _back(ctx, url, "Scelta salvata.")

        if choice is None:
            raise not_found("Scelta")
        if action in ("scelta_su", "scelta_giu"):
            _move(list(g.choices), choice, -1 if action == "scelta_su" else 1)
            ctx.audit("sposta", "giornata evento", choice.id, f"{event.title}: scelta «{choice.label}»")
            return _back(ctx, url)
        # scelta_elimina
        if ctx.db.query(RegistrationChoice.id).filter(RegistrationChoice.choice_id == choice.id).first():
            return _back(
                ctx, url,
                f"«{choice.label}» è già stata presa da qualche iscritto: non si elimina. Disattivala, così non compare più nel modulo.",
                "bad",
            )
        label = choice.label
        _strip_conditions(ctx, event, {choice.id})
        ctx.db.delete(choice)
        ctx.audit("elimina", "giornata evento", choice.id, f"{event.title}: scelta «{label}»")
        return _back(ctx, url, f"Scelta «{label}» eliminata.")

    raise GestionaleError(400, "Azione non valida.")


# ---------------------------------------------------------------------------
# Postazioni
# ---------------------------------------------------------------------------


@router.get("/eventi/{event_id}/giornata/postazioni")
def postazioni_page(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    event = _event(ctx, event_id)
    groups = gs.option_groups(ctx.db, event.id)
    counters = {c["station"].id: c for c in gs.station_counters(ctx.db, event)}
    return ctx.render(
        "giornata_postazioni.html",
        active="eventi",
        event=event,
        section="giornata",
        stations=gs.stations(ctx.db, event.id, active_only=False),
        groups=groups,
        counters=counters,
        kinds=list(STATION_KINDS.items()),
        roles=list(TIMING_ROLES.items()),
        can_config=ctx.can("giornata.config"),
    )


def _station(ctx: Ctx, event: Event, station_id: int | None) -> EventStation:
    st = (
        ctx.db.query(EventStation)
        .filter(EventStation.id == (station_id or 0), EventStation.event_id == event.id)
        .first()
    )
    if st is None:
        raise not_found("Postazione")
    return st


@router.post("/eventi/{event_id}/giornata/postazioni")
async def postazioni_save(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.config")
    event = _event(ctx, event_id)
    form = await ctx.form()
    url = f"{_base(event)}/postazioni"
    action = form.get("action") or ""

    if action == "salva":
        sid = _action_id(form, "station_id")
        errors: list[str] = []
        label = form_text(form, "label", 120)
        if not label:
            errors.append("Nome della postazione obbligatorio.")
        kind = (form.get("kind") or "consegna").strip()
        if kind not in STATION_KINDS:
            errors.append("Tipo di postazione non valido.")
        role = (form.get("timing_role") or "").strip()
        if role not in TIMING_ROLES:
            errors.append("Ruolo cronometrico non valido.")
        valid_ids = {c.id for g in gs.option_groups(ctx.db, event.id) for c in g.choices}
        cond: list[int] = []
        for raw in form.getlist("cond"):
            try:
                value = int(raw)
            except ValueError:
                continue
            if value in valid_ids:
                cond.append(value)
        if errors:
            return _fail(ctx, url, errors)
        if sid:
            st = _station(ctx, event, sid)
        else:
            st = EventStation(event_id=event.id, position=_next_position(gs.stations(ctx.db, event.id, False)))
            ctx.db.add(st)
        st.label = label
        st.kind = kind
        st.timing_role = role if kind == "tempo" else ""
        st.set_condition_ids(cond)
        st.require_paid = form_flag(form, "require_paid")
        st.instructions = form_text(form, "instructions", 300)
        st.active = form_flag(form, "active")
        ctx.db.flush()
        ctx.audit("postazione", "giornata evento", st.id, f"{event.title}: «{label}»")
        return _back(ctx, url, "Postazione salvata.")

    if action in ("su", "giu"):
        st = _station(ctx, event, _action_id(form, "station_id"))
        _move(gs.stations(ctx.db, event.id, False), st, -1 if action == "su" else 1)
        ctx.audit("sposta", "giornata evento", st.id, f"{event.title}: postazione «{st.label}»")
        return _back(ctx, url)

    if action == "elimina":
        st = _station(ctx, event, _action_id(form, "station_id"))
        if ctx.db.query(StationMark.id).filter(StationMark.station_id == st.id).first():
            return _back(
                ctx, url,
                f"«{st.label}» ha già dei passaggi registrati: non si elimina. Disattivala per nasconderla.",
                "bad",
            )
        label = st.label
        ctx.db.delete(st)
        ctx.audit("elimina", "giornata evento", st.id, f"{event.title}: postazione «{label}»")
        return _back(ctx, url, f"Postazione «{label}» eliminata.")

    raise GestionaleError(400, "Azione non valida.")


# ---------------------------------------------------------------------------
# Prodotti cibo
# ---------------------------------------------------------------------------


@router.get("/eventi/{event_id}/giornata/prodotti")
def prodotti_page(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("eventi.view")
    event = _event(ctx, event_id)
    prods = gs.products(ctx.db, event.id, active_only=False)
    left = gs.stock_left(ctx.db, prods)
    sold = gs.product_sold(ctx.db, [p.id for p in prods])
    return ctx.render(
        "giornata_prodotti.html",
        active="eventi",
        event=event,
        section="giornata",
        products=prods,
        left=left,
        sold=sold,
        stats=gs.order_stats(ctx.db, event),
        can_config=ctx.can("giornata.config"),
    )


def _product(ctx: Ctx, event: Event, product_id: int | None) -> EventProduct:
    p = (
        ctx.db.query(EventProduct)
        .filter(EventProduct.id == (product_id or 0), EventProduct.event_id == event.id)
        .first()
    )
    if p is None:
        raise not_found("Prodotto")
    return p


@router.post("/eventi/{event_id}/giornata/prodotti")
async def prodotti_save(event_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("giornata.config")
    event = _event(ctx, event_id)
    form = await ctx.form()
    url = f"{_base(event)}/prodotti"
    action = form.get("action") or ""

    if action == "impostazioni":
        event.food_online_open = form_flag(form, "food_online_open")
        event.food_note = form_text(form, "food_note", 2000)
        ctx.audit(
            "cibo online", "giornata evento", event.id,
            f"{event.title}: vendita online {'aperta' if event.food_online_open else 'chiusa'}",
        )
        return _back(ctx, url, "Impostazioni del cibo salvate.")

    if action == "salva":
        pid = _action_id(form, "product_id")
        errors: list[str] = []
        name = form_text(form, "name", 120)
        if not name:
            errors.append("Nome del prodotto obbligatorio.")
        price = _money_field(form, "price", "Prezzo", errors)
        stock = _int_field(form, "stock", 0, 1000000, "Scorta", errors)
        if errors:
            return _fail(ctx, url, errors)
        if pid:
            p = _product(ctx, event, pid)
        else:
            p = EventProduct(event_id=event.id, position=_next_position(gs.products(ctx.db, event.id, active_only=False)))
            ctx.db.add(p)
        p.name = name
        p.description = form_text(form, "description", 300)
        p.category = form_text(form, "category", 60)
        p.price_cents = price
        p.stock = stock
        p.online = form_flag(form, "online")
        p.active = form_flag(form, "active")
        ctx.db.flush()
        ctx.audit("prodotto", "giornata evento", p.id, f"{event.title}: «{name}»")
        return _back(ctx, url, "Prodotto salvato.")

    if action in ("su", "giu"):
        p = _product(ctx, event, _action_id(form, "product_id"))
        _move(gs.products(ctx.db, event.id, active_only=False), p, -1 if action == "su" else 1)
        ctx.audit("sposta", "giornata evento", p.id, f"{event.title}: prodotto «{p.name}»")
        return _back(ctx, url)

    if action == "elimina":
        p = _product(ctx, event, _action_id(form, "product_id"))
        name = p.name
        # le righe d'ordine tengono una copia del nome: il collegamento si scioglie
        from .models_giornata import EventOrderItem

        ctx.db.query(EventOrderItem).filter(EventOrderItem.product_id == p.id).update(
            {EventOrderItem.product_id: None}, synchronize_session=False
        )
        ctx.db.delete(p)
        ctx.audit("elimina", "giornata evento", p.id, f"{event.title}: prodotto «{name}»")
        return _back(ctx, url, f"Prodotto «{name}» eliminato.")

    raise GestionaleError(400, "Azione non valida.")
