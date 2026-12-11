"""Contabilità del gestionale: prima nota, import, rendiconto per cassa, ricevute."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from ..models import Event, Member
from . import contabilita as svc
from .core import (
    PREFIX,
    Ctx,
    GestionaleError,
    csv_response,
    form_flag,
    get_ctx,
    not_found,
    paginate,
    parse_date,
    parse_euro,
    read_csv_upload,
)
from .models_contabilita import AccountingCategory, LedgerAccount, LedgerEntry

router = APIRouter(prefix=PREFIX, include_in_schema=False)

BASE = f"{PREFIX}/contabilita"
MONTHS = ["Gennaio", "Febbraio", "Marzo", "Aprile", "Maggio", "Giugno", "Luglio",
          "Agosto", "Settembre", "Ottobre", "Novembre", "Dicembre"]
MAX_IMPORT_BYTES = 2_000_000


def _lists(ctx: Ctx) -> dict:
    svc.ensure_defaults(ctx.db)
    return {
        "accounts": ctx.db.query(LedgerAccount).order_by(LedgerAccount.position, LedgerAccount.id).all(),
        "categories": ctx.db.query(AccountingCategory)
        .order_by(AccountingCategory.kind, AccountingCategory.position, AccountingCategory.id)
        .all(),
    }


def _entry_form_context(ctx: Ctx) -> dict:
    data = _lists(ctx)
    data["accounts"] = [a for a in data["accounts"] if a.is_active]
    data["categories"] = [c for c in data["categories"] if c.is_active]
    data["members"] = (
        ctx.db.query(Member).filter(Member.ended_at.is_(None)).order_by(Member.last_name, Member.first_name).all()
    )
    data["events"] = ctx.db.query(Event).order_by(Event.date.desc()).limit(150).all()
    data.update(
        kind_opts=list(svc.KINDS.items()),
        method_opts=[(m, m) for m in svc.PAYMENT_METHODS],
        account_opts=[(a.id, a.name) for a in data["accounts"]],
        member_opts=[(m.id, m.name) for m in data["members"]],
        event_opts=[(e.id, e.title) for e in data["events"]],
    )
    return data


# ---------------------------------------------------------------------------
# Prima nota
# ---------------------------------------------------------------------------


@router.get("/contabilita", response_class=HTMLResponse)
def prima_nota(request: Request, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.view")
    data = _lists(ctx)
    f = svc.filters_from_query(request.query_params)
    query = svc.entries_query(ctx.db, f)
    tot = svc.totals(query)
    page = paginate(query, request, per_page=50)
    return ctx.render(
        "contabilita_prima_nota.html",
        active="prima-nota",
        f=f,
        tot=tot,
        page=page,
        balances=svc.account_balances(ctx.db),
        years=svc.years_available(ctx.db),
        months=MONTHS,
        export_qs="&".join(f"{k}={v}" for k, v in f.params().items()),
        can_edit=ctx.can("contabilita.edit"),
        kinds=svc.KINDS,
        **data,
    )


@router.get("/contabilita/export.csv")
def esporta(request: Request, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.view")
    svc.ensure_defaults(ctx.db)
    f = svc.filters_from_query(request.query_params)
    rows = svc.entries_query(ctx.db, f).all()
    ctx.audit("esporta", "movimento", None, f"Export prima nota ({len(rows)} movimenti)")
    return csv_response(
        f"prima-nota-{f.year or 'tutti'}.csv",
        ["Data", "Tipo", "Importo", "Categoria", "Sezione", "Conto", "Descrizione", "Controparte",
         "Metodo", "Documento", "Ricevuta", "Origine", "Note"],
        [
            [e.date, e.kind, f"{e.amount_cents / 100:.2f}".replace(".", ","), e.category.name,
             e.category.section, e.account.name, e.description, e.counterparty, e.payment_method,
             e.document_ref,
             f"{e.receipt_number}/{e.receipt_year}" if e.receipt_number else "", e.source, e.notes]
            for e in rows
        ],
    )


# ---------------------------------------------------------------------------
# Movimenti: nuovo / modifica / elimina
# ---------------------------------------------------------------------------


def _blank_entry(request: Request) -> dict:
    kind = request.query_params.get("tipo")
    return {
        "kind": kind if kind in svc.KINDS else "entrata",
        "date": date.today(),
        "amount_cents": None,
        "category_id": None,
        "account_id": None,
        "description": "",
        "counterparty": "",
        "payment_method": "bonifico",
        "document_ref": "",
        "member_id": None,
        "event_id": None,
        "notes": "",
    }


@router.get("/contabilita/nuovo", response_class=HTMLResponse)
def nuovo(request: Request, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    return ctx.render("contabilita_form.html", active="prima-nota", entry=None,
                      v=_blank_entry(request), errors=[], **_entry_form_context(ctx))


@router.post("/contabilita/nuovo")
async def nuovo_salva(request: Request, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    form = await ctx.form()
    values, errors = svc.validate_entry_form(ctx.db, form)
    if errors:
        values["amount_raw"] = form.get("amount")
        return ctx.render("contabilita_form.html", status_code=400, active="prima-nota",
                          entry=None, v=values, errors=errors, **_entry_form_context(ctx))
    entry = LedgerEntry(**values, source="manuale", created_by_label=ctx.user.label)
    ctx.db.add(entry)
    ctx.db.flush()
    ctx.audit("crea", "movimento", entry.id, f"{entry.kind} {entry.amount_cents / 100:.2f} – {entry.description or ''}")
    ctx.flash("Movimento registrato.")
    return ctx.redirect(BASE)


def _get_entry(ctx: Ctx, entry_id: int) -> LedgerEntry:
    entry = ctx.db.get(LedgerEntry, entry_id)
    if entry is None:
        raise not_found("Movimento")
    return entry


@router.get("/contabilita/{entry_id:int}", response_class=HTMLResponse)
def modifica(entry_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.view")
    entry = _get_entry(ctx, entry_id)
    v = {c: getattr(entry, c) for c in (
        "kind", "date", "amount_cents", "category_id", "account_id", "description", "counterparty",
        "payment_method", "document_ref", "member_id", "event_id", "notes")}
    return ctx.render("contabilita_form.html", active="prima-nota", entry=entry, v=v, errors=[],
                      readonly=not ctx.can("contabilita.edit"), **_entry_form_context(ctx))


@router.post("/contabilita/{entry_id:int}")
async def modifica_salva(entry_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    form = await ctx.form()
    entry = _get_entry(ctx, entry_id)
    values, errors = svc.validate_entry_form(ctx.db, form)
    if errors:
        values["amount_raw"] = form.get("amount")
        return ctx.render("contabilita_form.html", status_code=400, active="prima-nota",
                          entry=entry, v=values, errors=errors, **_entry_form_context(ctx))
    for key, value in values.items():
        setattr(entry, key, value)
    ctx.audit("modifica", "movimento", entry.id, f"{entry.kind} {entry.amount_cents / 100:.2f} – {entry.description or ''}")
    ctx.flash("Movimento aggiornato.")
    return ctx.redirect(BASE)


@router.post("/contabilita/{entry_id:int}/elimina")
async def elimina(entry_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    await ctx.form()
    entry = _get_entry(ctx, entry_id)
    summary = f"{entry.date} {entry.kind} {entry.amount_cents / 100:.2f} – {entry.description or ''}"
    ctx.db.delete(entry)
    ctx.audit("elimina", "movimento", entry_id, summary)
    ctx.flash("Movimento eliminato.")
    return ctx.redirect(BASE)


# ---------------------------------------------------------------------------
# Sincronizzazione pagamenti online
# ---------------------------------------------------------------------------


@router.post("/contabilita/sincronizza")
async def sincronizza(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    await ctx.form()
    result = svc.sync_online_payments(ctx.db, ctx.user.label)
    total = result["quote"] + result["iscrizioni"]
    if total:
        ctx.audit("sincronizza", "movimento", None,
                  f"{result['quote']} quote e {result['iscrizioni']} iscrizioni online")
        ctx.flash(f"Creati {total} movimenti: {result['quote']} quote associative, "
                  f"{result['iscrizioni']} iscrizioni a eventi.")
    else:
        ctx.flash("Nessun nuovo pagamento online da registrare.", "info")
    return ctx.redirect(BASE)


# ---------------------------------------------------------------------------
# Import estratto conto
# ---------------------------------------------------------------------------


def _import_ctx(ctx: Ctx) -> dict:
    data = _lists(ctx)
    data["account_opts"] = [(a.id, a.name) for a in data["accounts"] if a.is_active]
    return data


@router.get("/contabilita/importa", response_class=HTMLResponse)
def importa(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    return ctx.render("contabilita_importa.html", active="prima-nota", preview=None, **_import_ctx(ctx))


@router.post("/contabilita/importa", response_class=HTMLResponse)
async def importa_anteprima(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    form = await ctx.form(max_files=1)
    upload = form.get("file")
    data = await upload.read() if hasattr(upload, "read") else b""
    if not data:
        ctx.flash("Scegli un file CSV da caricare.", "bad")
        return ctx.redirect(f"{BASE}/importa")
    if len(data) > MAX_IMPORT_BYTES:
        ctx.flash("Il file è troppo grande (massimo 2 MB).", "bad")
        return ctx.redirect(f"{BASE}/importa")
    rows, errors = svc.parse_statement(read_csv_upload(data))
    if not rows:
        ctx.flash("Nessuna riga valida nel file. Servono le colonne data, descrizione e importo.", "bad")
        for err in errors[:5]:
            ctx.flash(err, "warn")
        return ctx.redirect(f"{BASE}/importa")
    svc.ensure_defaults(ctx.db)
    svc.mark_duplicates(ctx.db, rows)
    token = svc.save_pending_import(ctx.org.id, rows, errors)
    preview = {
        "token": token,
        "rows": rows,
        "errors": errors,
        "new": sum(1 for r in rows if not r["duplicate"]),
        "duplicates": sum(1 for r in rows if r["duplicate"]),
    }
    return ctx.render("contabilita_importa.html", active="prima-nota", preview=preview, **_import_ctx(ctx))


@router.post("/contabilita/importa/conferma")
async def importa_conferma(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    form = await ctx.form()
    token = str(form.get("token") or "")
    pending = svc.load_pending_import(ctx.org.id, token)
    if pending is None:
        ctx.flash("Importazione scaduta: ricarica il file.", "bad")
        return ctx.redirect(f"{BASE}/importa")
    try:
        account = ctx.db.get(LedgerAccount, int(form.get("account_id") or 0))
    except ValueError:
        account = None
    if account is None:
        ctx.flash("Scegli il conto su cui registrare i movimenti.", "bad")
        return ctx.redirect(f"{BASE}/importa")
    created, skipped = svc.import_statement(ctx.db, pending["rows"], account.id, ctx.user.label)
    svc.delete_pending_import(token)
    ctx.audit("importa", "movimento", None, f"Estratto conto: {created} nuovi, {skipped} già presenti")
    ctx.flash(f"Importati {created} movimenti ({skipped} già presenti, saltati). "
              "Ora classificali scegliendo la categoria giusta.")
    return ctx.redirect(f"{BASE}?anno=tutti&da_classificare=1")


# ---------------------------------------------------------------------------
# Rendiconto per cassa
# ---------------------------------------------------------------------------


def _year_param(request: Request) -> int:
    try:
        year = int(request.query_params.get("anno") or date.today().year)
    except ValueError:
        year = date.today().year
    return year if 1990 <= year <= 2200 else date.today().year


@router.get("/contabilita/rendiconto", response_class=HTMLResponse)
def rendiconto(request: Request, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.view")
    svc.ensure_defaults(ctx.db)
    year = _year_param(request)
    return ctx.render("contabilita_rendiconto.html", active="rendiconto", year=year,
                      r=svc.build_rendiconto(ctx.db, year), years=svc.years_available(ctx.db))


@router.get("/contabilita/rendiconto.csv")
def rendiconto_csv(request: Request, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.view")
    svc.ensure_defaults(ctx.db)
    year = _year_param(request)
    r = svc.build_rendiconto(ctx.db, year)

    def eur(cents: int) -> str:
        return f"{cents / 100:.2f}".replace(".", ",")

    rows: list[list[object]] = []
    for s in r["sections"]:
        for kind, lines in (("Entrate", s.income), ("Uscite", s.expense)):
            for line in lines:
                rows.append([f"{s.letter} - {s.title}", kind, line["name"], eur(line["cents"]), eur(line["prev_cents"])])
        rows.append([f"{s.letter} - {s.title}", "Avanzo/disavanzo", "", eur(s.balance_cents), eur(s.prev_balance_cents)])
    rows.append(["Totale", "Entrate", "", eur(r["income_cents"]), eur(r["prev_income_cents"])])
    rows.append(["Totale", "Uscite", "", eur(r["expense_cents"]), eur(r["prev_expense_cents"])])
    rows.append(["Totale", "Avanzo/disavanzo d'esercizio", "", eur(r["balance_cents"]), eur(r["prev_balance_cents"])])
    ctx.audit("esporta", "rendiconto", year, f"Export rendiconto {year}")
    return csv_response(f"rendiconto-{year}.csv",
                        ["Sezione", "Tipo", "Voce", str(year), str(year - 1)], rows)


# ---------------------------------------------------------------------------
# Ricevuta
# ---------------------------------------------------------------------------


@router.get("/contabilita/{entry_id:int}/ricevuta", response_class=HTMLResponse)
def ricevuta(entry_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    entry = _get_entry(ctx, entry_id)
    if entry.kind != "entrata":
        raise GestionaleError(400, "La ricevuta si emette solo per le entrate.")
    first_print = not entry.receipt_number
    svc.assign_receipt_number(ctx.db, entry)
    if first_print:
        ctx.audit("ricevuta", "movimento", entry.id, f"Ricevuta n. {entry.receipt_number}/{entry.receipt_year}")
    member = ctx.db.get(Member, entry.member_id) if entry.member_id else None
    return ctx.render("contabilita_ricevuta.html", active="prima-nota", entry=entry, member=member,
                      institutional=entry.category.system_key == "quote_associative")


# ---------------------------------------------------------------------------
# Impostazioni contabili (conti e categorie)
# ---------------------------------------------------------------------------


@router.get("/contabilita/impostazioni", response_class=HTMLResponse)
def impostazioni(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    data = _lists(ctx)
    used_acc = {a for (a,) in ctx.db.query(LedgerEntry.account_id).distinct()}
    used_cat = {c for (c,) in ctx.db.query(LedgerEntry.category_id).distinct()}
    return ctx.render("contabilita_impostazioni.html", active="prima-nota", used_acc=used_acc,
                      used_cat=used_cat, sections=svc.SECTIONS, account_kinds=svc.ACCOUNT_KINDS,
                      kinds=svc.KINDS, **data)


def _back(ctx: Ctx, message: str | None = None, kind: str = "ok"):  # type: ignore[no-untyped-def]
    if message:
        ctx.flash(message, kind)
    return ctx.redirect(f"{BASE}/impostazioni")


@router.post("/contabilita/impostazioni/conto")
async def conto_salva(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    form = await ctx.form()
    name = str(form.get("name") or "").strip()[:120]
    if not name:
        return _back(ctx, "Il nome del conto è obbligatorio.", "bad")
    try:
        opening = parse_euro(form.get("opening"), allow_negative=True) or 0
        opening_date = parse_date(form.get("opening_date"))
    except ValueError as exc:
        return _back(ctx, str(exc), "bad")
    kind = form.get("kind") if form.get("kind") in svc.ACCOUNT_KINDS else "banca"
    raw_id = str(form.get("id") or "").strip()
    if raw_id:
        account = ctx.db.get(LedgerAccount, int(raw_id)) if raw_id.isdigit() else None
        if account is None:
            raise not_found("Conto")
        account.is_active = form_flag(form, "is_active")
    else:
        account = LedgerAccount(is_active=True, position=ctx.db.query(LedgerAccount).count())
        ctx.db.add(account)
    account.name, account.kind = name, kind
    account.iban = str(form.get("iban") or "").strip()[:40] or None
    account.opening_balance_cents, account.opening_date = opening, opening_date
    ctx.db.flush()
    ctx.audit("salva", "conto", account.id, name)
    return _back(ctx, "Conto salvato.")


@router.post("/contabilita/impostazioni/categoria")
async def categoria_salva(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    form = await ctx.form()
    name = str(form.get("name") or "").strip()[:160]
    if not name:
        return _back(ctx, "Il nome della categoria è obbligatorio.", "bad")
    section = form.get("section") if form.get("section") in svc.SECTIONS else "A"
    raw_id = str(form.get("id") or "").strip()
    if raw_id:
        cat = ctx.db.get(AccountingCategory, int(raw_id)) if raw_id.isdigit() else None
        if cat is None:
            raise not_found("Categoria")
        cat.is_active = form_flag(form, "is_active")
        if cat.system_key:
            cat.is_active = True  # le voci usate dagli import automatici restano attive
    else:
        kind = form.get("kind")
        if kind not in svc.KINDS:
            return _back(ctx, "Scegli se la categoria è di entrata o di uscita.", "bad")
        cat = AccountingCategory(kind=kind, is_active=True,
                                 position=ctx.db.query(AccountingCategory).count())
        ctx.db.add(cat)
    cat.name, cat.section = name, section
    ctx.db.flush()
    ctx.audit("salva", "categoria contabile", cat.id, f"{name} (sezione {section})")
    return _back(ctx, "Categoria salvata.")


@router.post("/contabilita/impostazioni/conto/{item_id}/elimina")
async def conto_elimina(item_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    await ctx.form()
    account = ctx.db.get(LedgerAccount, item_id)
    if account is None:
        raise not_found("Conto")
    if ctx.db.query(LedgerEntry.id).filter(LedgerEntry.account_id == item_id).first():
        return _back(ctx, "Il conto ha dei movimenti: non si elimina, puoi disattivarlo.", "bad")
    name = account.name
    ctx.db.delete(account)
    ctx.audit("elimina", "conto", item_id, name)
    return _back(ctx, "Conto eliminato.")


@router.post("/contabilita/impostazioni/categoria/{item_id}/elimina")
async def categoria_elimina(item_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("contabilita.edit")
    await ctx.form()
    cat = ctx.db.get(AccountingCategory, item_id)
    if cat is None:
        raise not_found("Categoria")
    if cat.system_key:
        return _back(ctx, "Questa categoria serve agli import automatici: non si elimina.", "bad")
    if ctx.db.query(LedgerEntry.id).filter(LedgerEntry.category_id == item_id).first():
        return _back(ctx, "La categoria ha dei movimenti: non si elimina, puoi disattivarla.", "bad")
    name = cat.name
    ctx.db.delete(cat)
    ctx.audit("elimina", "categoria contabile", item_id, name)
    return _back(ctx, "Categoria eliminata.")
