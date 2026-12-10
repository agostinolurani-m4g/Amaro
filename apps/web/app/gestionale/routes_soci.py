"""Gestionale: soci, tesseramento, certificati medici, libro soci, tesseramento ACSI."""
from __future__ import annotations

import json
import os
import re
import secrets
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy import func, or_
from starlette.background import BackgroundTask

from ..acsi import (
    UPLOADS_DIR,
    build_acsi_export,
    member_acsi_ready_forced,
    members_pending_acsi,
    submit_member_to_acsi,
)
from ..models import (
    DOCUMENT_CATEGORY_HEALTH,
    DOCUMENT_CATEGORY_IDENTITY,
    DOCUMENT_CATEGORY_MEDICAL,
    MEMBERSHIP_STATUS_COMPLETED,
    EventRegistration,
    Member,
    MemberDocument,
    MembershipPayment,
)
from ..ocr import schedule_documents_ocr
from . import soci_service as svc
from .core import (
    PREFIX,
    Ctx,
    GestionaleError,
    csv_response,
    form_flag,
    format_date,
    get_ctx,
    not_found,
    paginate,
    parse_date,
    read_csv_upload,
)
from .mailer import OutgoingEmail, send_many, smtp_configured, valid_email

router = APIRouter(prefix=PREFIX, include_in_schema=False)

DOCUMENT_CATEGORIES = [DOCUMENT_CATEGORY_IDENTITY, DOCUMENT_CATEGORY_HEALTH, DOCUMENT_CATEGORY_MEDICAL]
IMPORT_MAX_BYTES = 5 * 1024 * 1024
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{10,60}$")


def _load_member(ctx: Ctx, member_id: int) -> Member:
    member = ctx.db.query(Member).filter(Member.id == member_id).first()
    if member is None:
        raise not_found("Socio")
    return member


def _label(member: Member) -> str:
    return f"{member.first_name} {member.last_name}".strip() or member.name


def _active(query):  # type: ignore[no-untyped-def]
    return query.filter(Member.ended_at.is_(None))


# ---------------------------------------------------------------------------
# Elenco ed export
# ---------------------------------------------------------------------------

_FILTER_KEYS = ("q", "stagione", "stato", "pagamento", "certificato", "attivi", "documenti")


def _filter_params(request) -> dict[str, str]:  # type: ignore[no-untyped-def]
    return {k: request.query_params.get(k, "") for k in _FILTER_KEYS if request.query_params.get(k)}


@router.get("/soci")
def soci_list(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.view")
    today = date.today()
    query = svc.filter_members(ctx.db, ctx.request.query_params, today)
    page = paginate(query, ctx.request)
    params = _filter_params(ctx.request)
    return ctx.render(
        "soci_list.html",
        active="soci",
        page=page,
        f=ctx.request.query_params,
        seasons=svc.season_choices(ctx.db, today),
        cert_filters=svc.CERT_FILTERS,
        export_url=f"{PREFIX}/soci/export.csv" + ("?" + urlencode(params) if params else ""),
        svc=svc,
    )


@router.get("/soci/export.csv")
def soci_export(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.view")
    sensitive = ctx.can("soci.sensitive")
    members = svc.filter_members(ctx.db, ctx.request.query_params, date.today()).all()
    header = [
        "N. socio", "Cognome", "Nome", "Email", "Telefono", "Tipo", "Sport", "Stagione", "Data ammissione",
        "Data cessazione", "Stato tesseramento", "Pagamento", "N. tessera", "Scadenza tessera",
        "Scadenza certificato medico",
    ]
    if sensitive:
        header += ["Codice fiscale", "Data di nascita", "Luogo di nascita", "Residenza", "Tipo documento", "N. documento"]
    rows = []
    for m in members:
        row = [
            m.member_number, m.last_name, m.first_name, m.email, m.phone, m.membership_type, m.sport_type,
            m.season_year, m.admitted_at, m.ended_at, svc.membership_status_label(m.membership_status),
            svc.payment_label(m.payment_status), m.card_number, m.card_expiry, m.medical_certificate_expiry,
        ]
        if sensitive:
            row += [m.codice_fiscale, m.birth_date, m.birth_place, m.residence, m.document_type, m.document_number]
        rows.append(row)
    ctx.audit("esporta", "soci", None, f"{len(rows)} soci in CSV")
    return csv_response(f"soci_{date.today():%Y%m%d}.csv", header, rows)


# ---------------------------------------------------------------------------
# Nuovo socio
# ---------------------------------------------------------------------------


def _render_new(ctx: Ctx, values: dict, errors: dict, duplicate=None, status: int = 200):  # type: ignore[no-untyped-def]
    return ctx.render(
        "soci_form.html",
        status_code=status,
        active="soci",
        v=values,
        errors=errors,
        duplicate=duplicate,
        can_sens=ctx.can("soci.sensitive"),
        statuses=svc.MEMBERSHIP_STATUSES,
        payments=svc.PAYMENT_STATUSES,
    )


@router.get("/soci/nuovo")
def soci_new(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    today = date.today()
    values = {
        "admitted_at": today.isoformat(),
        "season_year": str(today.year),
        "membership_type": "socio",
        "payment_status": "pending",
        "membership_status": "da_tesserare",
    }
    return _render_new(ctx, values, {})


@router.post("/soci/nuovo")
async def soci_create(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    form = await ctx.form()
    values, errors = svc.parse_member_form(form, can_sensitive=ctx.can("soci.sensitive"), creating=True)
    duplicate = None
    if not errors:
        found = svc.find_duplicate(
            ctx.db, codice_fiscale=values.get("codice_fiscale"), email=values.get("email")
        )
        if found:
            duplicate = found
            errors["email"] = f"Esiste già un socio con {found[1]}."
    if errors:
        return _render_new(ctx, svc.form_values(form), errors, duplicate, status=400)
    today = date.today()
    values["admitted_at"] = values.get("admitted_at") or today
    values["season_year"] = values.get("season_year") or today.year
    values.setdefault("payment_status", "pending")
    values.setdefault("membership_status", "da_tesserare")
    member = Member(first_name="", last_name="", email="", membership_type="socio", name="")
    svc.apply_values(member, values)
    secret = None
    if form_flag(form, "genera_password"):
        secret, member.password_hash = svc.generate_member_password()
        member.access_code = secret
    ctx.db.add(member)
    ctx.db.flush()
    ctx.audit("crea", "socio", member.id, _label(member))
    if secret:
        return _scheda(ctx, member, "accesso", secret=secret, new_password=True)
    ctx.flash("Socio creato.")
    return ctx.redirect(f"{PREFIX}/soci/{member.id}")


# ---------------------------------------------------------------------------
# Import CSV (dichiarato prima di /soci/{id})
# ---------------------------------------------------------------------------


def _import_dir() -> Path:
    path = UPLOADS_DIR / "import-tmp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _cleanup_old_imports() -> None:
    limit = date.today().toordinal() - 2
    for file in _import_dir().glob("*.json"):
        try:
            if date.fromtimestamp(file.stat().st_mtime).toordinal() < limit:
                file.unlink()
        except OSError:
            pass


@router.get("/soci/importa")
def soci_import_form(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    return ctx.render("soci_import.html", active="soci", headers=svc.IMPORT_TEMPLATE_HEADER, max_rows=svc.IMPORT_MAX_ROWS)


@router.get("/soci/importa/modello.csv")
def soci_import_template(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    return csv_response("modello_import_soci.csv", svc.IMPORT_TEMPLATE_HEADER, [svc.IMPORT_TEMPLATE_ROW])


@router.post("/soci/importa")
async def soci_import_preview(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    form = await ctx.form(max_files=1)
    upload = form.get("file")
    if upload is None or not getattr(upload, "filename", ""):
        raise GestionaleError(400, "Scegli un file CSV da caricare.")
    data = await upload.read()
    if len(data) > IMPORT_MAX_BYTES:
        raise GestionaleError(400, "Il file è troppo grande (massimo 5 MB).")
    try:
        raw_rows = read_csv_upload(data)
    except Exception:  # file non testuale
        raise GestionaleError(400, "Non riesco a leggere il file: serve un CSV.") from None
    if not raw_rows:
        raise GestionaleError(400, "Il file non contiene righe.")
    if len(raw_rows) > svc.IMPORT_MAX_ROWS:
        raise GestionaleError(400, f"Troppe righe: massimo {svc.IMPORT_MAX_ROWS} per importazione.")
    today = date.today()
    existing_cf = {
        (cf or "").upper() for (cf,) in ctx.db.query(Member.codice_fiscale).filter(Member.codice_fiscale.is_not(None))
    }
    existing_email = {(e or "").lower() for (e,) in ctx.db.query(Member.email)}
    seen_cf: set[str] = set()
    seen_email: set[str] = set()
    valid_rows: list[dict] = []
    errors: list[dict] = []
    duplicates: list[dict] = []
    for index, raw in enumerate(raw_rows, start=2):  # riga 1 = intestazioni
        clean, problems = svc.parse_import_row(raw, today)
        if clean is None:
            errors.append({"line": index, "problems": problems, "raw": raw})
            continue
        cf = (clean.get("codice_fiscale") or "").upper()
        email = clean["email"].lower()
        reason = None
        if cf and cf in existing_cf:
            reason = "codice fiscale già presente tra i soci"
        elif email in existing_email:
            reason = "email già presente tra i soci"
        elif cf and cf in seen_cf:
            reason = "codice fiscale ripetuto nel file"
        elif email in seen_email:
            reason = "email ripetuta nel file"
        if reason:
            duplicates.append({"line": index, "data": clean, "reason": reason})
            continue
        seen_email.add(email)
        if cf:
            seen_cf.add(cf)
        valid_rows.append(clean)
    token = secrets.token_urlsafe(16)
    if valid_rows:
        _cleanup_old_imports()
        payload = {"org": ctx.org.id, "user": ctx.user.id, "rows": valid_rows}
        (_import_dir() / f"{token}.json").write_text(json.dumps(payload), encoding="utf-8")
    return ctx.render(
        "soci_import_preview.html",
        active="soci",
        token=token if valid_rows else "",
        valid_rows=valid_rows,
        errors=errors,
        duplicates=duplicates,
    )


@router.post("/soci/importa/conferma")
async def soci_import_confirm(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    form = await ctx.form()
    token = str(form.get("token") or "")
    path = _import_dir() / f"{token}.json"
    if not _TOKEN_RE.match(token) or not path.exists():
        raise GestionaleError(400, "Importazione scaduta o già completata: ricarica il file.")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise GestionaleError(400, "File di importazione non leggibile: ricarica il CSV.") from None
    if payload.get("org") != ctx.org.id or payload.get("user") != ctx.user.id:
        raise GestionaleError(403, "Questa importazione non è tua.")
    created = skipped = 0
    for data in payload.get("rows", []):
        if svc.find_duplicate(ctx.db, codice_fiscale=data.get("codice_fiscale"), email=data["email"]):
            skipped += 1  # nel frattempo è stato inserito altrove
            continue
        ctx.db.add(svc.create_member_from_import(data))
        ctx.db.flush()
        created += 1
    path.unlink(missing_ok=True)
    ctx.audit("importa", "soci", None, f"{created} soci creati da CSV, {skipped} saltati")
    ctx.flash(f"Importati {created} soci." + (f" Saltati {skipped} già presenti." if skipped else ""))
    return ctx.redirect(f"{PREFIX}/soci")


# ---------------------------------------------------------------------------
# Certificati medici (dichiarato prima di /soci/{id} non serve: prefisso diverso)
# ---------------------------------------------------------------------------

_CERT_TABS = [("scaduto", "Scaduti"), ("in_scadenza", "In scadenza"), ("mancante", "Mancanti"), ("validi", "Validi")]
DEFAULT_REMINDER_SUBJECT = "Certificato medico in scadenza - {societa}"
DEFAULT_REMINDER_BODY = (
    "Ciao {nome},\n\n"
    "il tuo certificato medico risulta in scadenza il {scadenza}. "
    "Ti chiediamo di rinnovarlo e di inviarcene una copia appena possibile, "
    "così puoi continuare a partecipare alle attività.\n\n"
    "Grazie e a presto,\n{societa}"
)


def _cert_query(ctx: Ctx, state: str, days: int, today: date):  # type: ignore[no-untyped-def]
    expiry = Member.medical_certificate_expiry
    query = _active(ctx.db.query(Member))
    if state == "scaduto":
        query = query.filter(expiry < today).order_by(expiry)
    elif state == "in_scadenza":
        query = query.filter(expiry >= today, expiry <= today + timedelta(days=days)).order_by(expiry)
    elif state == "mancante":
        query = query.filter(expiry.is_(None), Member.membership_status == MEMBERSHIP_STATUS_COMPLETED)
    else:
        query = query.filter(expiry >= today).order_by(expiry)
    return query.order_by(func.lower(Member.last_name), func.lower(Member.first_name))


def _cert_params(request) -> tuple[str, int]:  # type: ignore[no-untyped-def]
    state = request.query_params.get("stato") or "scaduto"
    if state not in dict(_CERT_TABS):
        state = "scaduto"
    days = request.query_params.get("giorni", "30")
    return state, int(days) if days in ("30", "60", "90") else 30


@router.get("/certificati")
def certificati(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.view")
    today = date.today()
    state, days = _cert_params(ctx.request)
    counts = {key: _cert_query(ctx, key, days, today).order_by(None).count() for key, _ in _CERT_TABS}
    page = paginate(_cert_query(ctx, state, days, today), ctx.request, per_page=100)
    return ctx.render(
        "certificati.html",
        active="certificati",
        state=state,
        days=days,
        tabs=_CERT_TABS,
        counts=counts,
        page=page,
        smtp_ok=smtp_configured(),
        default_subject=DEFAULT_REMINDER_SUBJECT,
        default_body=DEFAULT_REMINDER_BODY,
    )


@router.get("/certificati/export.csv")
def certificati_export(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.view")
    today = date.today()
    state, days = _cert_params(ctx.request)
    rows = [
        [m.last_name, m.first_name, m.email, m.phone, m.medical_certificate_expiry, svc.cert_state(m.medical_certificate_expiry, today)]
        for m in _cert_query(ctx, state, days, today).all()
    ]
    ctx.audit("esporta", "certificati", None, f"{state}: {len(rows)} soci")
    return csv_response(
        f"certificati_{state}_{today:%Y%m%d}.csv",
        ["Cognome", "Nome", "Email", "Telefono", "Scadenza certificato", "Stato"],
        rows,
    )


@router.post("/certificati/promemoria")
async def certificati_reminder(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    form = await ctx.form()
    back = f"{PREFIX}/certificati?" + urlencode(
        {"stato": str(form.get("stato") or "scaduto"), "giorni": str(form.get("giorni") or "30")}
    )
    subject = str(form.get("subject") or "").strip()
    body = str(form.get("body") or "").strip()
    ids = [int(v) for v in form.getlist("ids") if str(v).isdigit()]
    if not ids:
        ctx.flash("Seleziona almeno un socio.", "warn")
        return ctx.redirect(back)
    if not subject or not body:
        ctx.flash("Oggetto e testo del messaggio sono obbligatori.", "warn")
        return ctx.redirect(back)
    if not smtp_configured():
        ctx.flash("L'invio email non è configurato su questo server: nessun messaggio inviato.", "warn")
        return ctx.redirect(back)
    members = _active(ctx.db.query(Member)).filter(Member.id.in_(ids)).all()
    mails: list[OutgoingEmail] = []
    no_email = 0
    for m in members:
        if not valid_email(m.email):
            no_email += 1
            continue
        values = {
            "{nome}": m.first_name,
            "{cognome}": m.last_name,
            "{scadenza}": format_date(m.medical_certificate_expiry) or "data non registrata",
            "{societa}": ctx.org.name,
        }
        text_subject, text_body = subject, body
        for key, value in values.items():
            text_subject = text_subject.replace(key, value or "")
            text_body = text_body.replace(key, value or "")
        mails.append(OutgoingEmail(to=m.email, subject=text_subject, body=text_body))
    result = send_many(ctx.org, mails)
    skipped = len(result.skipped) + no_email
    message = f"Promemoria inviati: {len(result.sent)}."
    if skipped:
        message += f" Saltati (email non valida): {skipped}."
    if result.failed:
        message += f" Errori di invio: {len(result.failed)}."
    ctx.flash(message, "ok" if result.sent and not result.failed else "warn")
    ctx.audit("promemoria", "certificati", None, f"{len(result.sent)} inviati, {skipped} saltati, {len(result.failed)} errori")
    return ctx.redirect(back)


# ---------------------------------------------------------------------------
# Libro soci
# ---------------------------------------------------------------------------


def _libro_query(ctx: Ctx, request):  # type: ignore[no-untyped-def]
    on_date = date.today()
    raw = request.query_params.get("alla_data")
    if raw:
        try:
            on_date = parse_date(raw) or on_date
        except ValueError:
            pass
    view = request.query_params.get("vista") or "attivi"
    query = ctx.db.query(Member)
    if view != "tutti":
        query = query.filter(
            or_(Member.admitted_at.is_(None), Member.admitted_at <= on_date),
            or_(Member.ended_at.is_(None), Member.ended_at > on_date),
        )
    query = query.order_by(Member.member_number.is_(None), Member.member_number, Member.admitted_at, Member.id)
    return query, on_date, view


@router.get("/libro-soci")
def libro_soci(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.view")
    query, on_date, view = _libro_query(ctx, ctx.request)
    members = query.all()
    missing = ctx.db.query(Member).filter(Member.member_number.is_(None)).count()
    return ctx.render(
        "libro_soci.html",
        active="libro-soci",
        members=members,
        on_date=on_date,
        view=view,
        missing=missing,
        can_sens=ctx.can("soci.sensitive"),
    )


@router.get("/libro-soci/export.csv")
def libro_soci_export(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.view")
    query, on_date, view = _libro_query(ctx, ctx.request)
    sensitive = ctx.can("soci.sensitive")
    header = ["N.", "Cognome", "Nome"] + (["Codice fiscale"] if sensitive else []) + [
        "Data di nascita", "Data ammissione", "Data cessazione", "Qualifica"
    ]
    rows = []
    for m in query.all():
        rows.append(
            [m.member_number, m.last_name, m.first_name]
            + ([m.codice_fiscale] if sensitive else [])
            + [m.birth_date if sensitive else None, m.admitted_at, m.ended_at, m.membership_type]
        )
    ctx.audit("esporta", "libro soci", None, f"{len(rows)} righe")
    return csv_response(f"libro_soci_{on_date:%Y%m%d}.csv", header, rows)


@router.post("/libro-soci/numera")
async def libro_soci_number(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    await ctx.form()
    top = ctx.db.query(func.max(Member.member_number)).scalar() or 0
    todo = (
        ctx.db.query(Member)
        .filter(Member.member_number.is_(None))
        .order_by(Member.admitted_at.is_(None), Member.admitted_at, Member.created_at, Member.id)
        .all()
    )
    for member in todo:
        top += 1
        member.member_number = top
    ctx.audit("numera", "libro soci", None, f"{len(todo)} numeri assegnati")
    ctx.flash(f"Assegnati {len(todo)} numeri socio." if todo else "Tutti i soci hanno già un numero.")
    return ctx.redirect(f"{PREFIX}/libro-soci")


# ---------------------------------------------------------------------------
# Scheda socio
# ---------------------------------------------------------------------------


def _tabs(ctx: Ctx) -> list[tuple[str, str]]:
    tabs = [("anagrafica", "Anagrafica"), ("tesseramento", "Tesseramento")]
    if ctx.can("soci.sensitive"):
        tabs.append(("documenti", "Documenti"))
    tabs.append(("pagamenti", "Pagamenti"))
    if ctx.can("soci.edit"):
        tabs.append(("accesso", "Accesso"))
    tabs.append(("note", "Note"))
    return tabs


def _scheda(  # type: ignore[no-untyped-def]
    ctx: Ctx,
    member: Member,
    tab: str,
    values: dict | None = None,
    errors: dict | None = None,
    secret: str | None = None,
    new_password: bool = False,
    status: int = 200,
):
    tabs = _tabs(ctx)
    if tab not in dict(tabs):
        tab = "anagrafica"
    payments: list = []
    registrations: list = []
    if tab == "pagamenti":
        payments = (
            ctx.db.query(MembershipPayment)
            .filter(
                or_(
                    MembershipPayment.member_id == member.id,
                    func.lower(MembershipPayment.email) == (member.email or "").lower(),
                )
            )
            .order_by(MembershipPayment.created_at.desc())
            .all()
        )
        registrations = (
            ctx.db.query(EventRegistration)
            .filter(func.lower(EventRegistration.email) == (member.email or "").lower())
            .order_by(EventRegistration.created_at.desc())
            .all()
        )
    documents = []
    if tab == "documenti":
        documents = sorted(member.documents, key=lambda d: d.id, reverse=True)
    return ctx.render(
        "soci_detail.html",
        status_code=status,
        active="soci",
        member=member,
        tab=tab,
        tabs=tabs,
        v=values if values is not None else svc.member_values(member),
        errors=errors or {},
        can_edit=ctx.can("soci.edit"),
        can_sens=ctx.can("soci.sensitive"),
        can_delete=ctx.can("soci.delete"),
        statuses=svc.MEMBERSHIP_STATUSES,
        payments_choices=svc.PAYMENT_STATUSES,
        payments=payments,
        registrations=registrations,
        documents=documents,
        category_options=[(c, c) for c in DOCUMENT_CATEGORIES],
        secret=secret,
        new_password=new_password,
        acsi_on=ctx.org.feature("acsi"),
        svc=svc,
        label=_label(member),
    )


@router.get("/soci/{member_id}")
def soci_detail(member_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.view")
    member = _load_member(ctx, member_id)
    return _scheda(ctx, member, ctx.request.query_params.get("tab", "anagrafica"))


@router.post("/soci/{member_id}")
async def soci_save(member_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    member = _load_member(ctx, member_id)
    form = await ctx.form()
    tab = str(form.get("tab") or "anagrafica")
    values, errors = svc.parse_member_form(form, can_sensitive=ctx.can("soci.sensitive"), creating=False)
    duplicate = None
    if not errors and ("codice_fiscale" in values or "email" in values):
        duplicate = svc.find_duplicate(
            ctx.db,
            codice_fiscale=values.get("codice_fiscale"),
            email=values.get("email"),
            exclude_id=member.id,
        )
        if duplicate:
            errors["email" if "email" in values else "codice_fiscale"] = f"Esiste già un altro socio con {duplicate[1]}."
    if errors:
        merged = svc.member_values(member)
        merged.update(svc.form_values(form))
        ctx.db.rollback()
        return _scheda(ctx, _load_member(ctx, member_id), tab, merged, errors, status=400)
    svc.apply_values(member, values)
    ctx.audit("modifica", "socio", member.id, f"{_label(member)}: {', '.join(sorted(values))[:300]}")
    ctx.flash("Modifiche salvate.")
    return ctx.redirect(f"{PREFIX}/soci/{member.id}?tab={tab}")


@router.post("/soci/{member_id}/cessa")
async def soci_end(member_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    member = _load_member(ctx, member_id)
    form = await ctx.form()
    try:
        when = parse_date(form.get("ended_at")) or date.today()
    except ValueError:
        ctx.flash("Data di cessazione non valida.", "bad")
        return ctx.redirect(f"{PREFIX}/soci/{member.id}?tab=tesseramento")
    member.ended_at = when
    ctx.audit("cessa", "socio", member.id, f"{_label(member)} dal {format_date(when)}")
    ctx.flash(f"Socio cessato dal {format_date(when)}.")
    return ctx.redirect(f"{PREFIX}/soci/{member.id}?tab=tesseramento")


@router.post("/soci/{member_id}/riattiva")
async def soci_reactivate(member_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    member = _load_member(ctx, member_id)
    await ctx.form()
    member.ended_at = None
    ctx.audit("riattiva", "socio", member.id, _label(member))
    ctx.flash("Socio riattivato.")
    return ctx.redirect(f"{PREFIX}/soci/{member.id}?tab=tesseramento")


@router.post("/soci/{member_id}/password")
async def soci_password(member_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    member = _load_member(ctx, member_id)
    await ctx.form()
    secret, member.password_hash = svc.generate_member_password()
    member.access_code = secret
    ctx.audit("reset password", "socio", member.id, _label(member))
    return _scheda(ctx, member, "accesso", secret=secret)


@router.post("/soci/{member_id}/elimina")
async def soci_delete(member_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.delete")
    member = _load_member(ctx, member_id)
    await ctx.form()
    label = _label(member)
    for document in list(member.documents):
        svc.delete_stored_file(UPLOADS_DIR, document.stored_filename)
    for payment in ctx.db.query(MembershipPayment).filter(MembershipPayment.member_id == member.id):
        payment.member_id = None
    ctx.db.delete(member)
    ctx.audit("elimina", "socio", member_id, label)
    ctx.flash(f"Socio {label} eliminato.")
    return ctx.redirect(f"{PREFIX}/soci")


# --- documenti -----------------------------------------------------------------


@router.post("/soci/{member_id}/documenti")
async def soci_upload(member_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.sensitive")
    ctx.require("soci.edit")
    member = _load_member(ctx, member_id)
    form = await ctx.form(max_files=30)
    category = str(form.get("categoria") or "")
    if category not in DOCUMENT_CATEGORIES:
        category = None  # type: ignore[assignment]
    uploads = [f for f in form.getlist("files") if getattr(f, "filename", "")]
    saved, rejected = svc.save_uploads(member.id, uploads, category, UPLOADS_DIR)
    back = f"{PREFIX}/soci/{member.id}?tab=documenti"
    if rejected:
        ctx.flash("File scartati: " + ", ".join(rejected), "warn")
    if not saved:
        if not rejected:
            ctx.flash("Nessun file caricato.", "warn")
        return ctx.redirect(back)
    ctx.db.add_all(saved)
    ctx.db.flush()
    ids = [d.id for d in saved]
    ctx.audit("carica documenti", "socio", member.id, f"{len(saved)} file ({category or 'senza categoria'})")
    schedule_documents_ocr(ids, member.id)
    ctx.flash(f"Caricati {len(saved)} documenti.")
    return ctx.redirect(back)


def _load_document(ctx: Ctx, member_id: int, doc_id: int) -> MemberDocument:
    document = (
        ctx.db.query(MemberDocument)
        .filter(MemberDocument.id == doc_id, MemberDocument.member_id == member_id)
        .first()
    )
    if document is None:
        raise not_found("Documento")
    return document


@router.get("/soci/{member_id}/documenti/{doc_id}")
def soci_download(member_id: int, doc_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.sensitive")
    document = _load_document(ctx, member_id, doc_id)
    path = UPLOADS_DIR / Path(document.stored_filename).name
    if not path.is_file():
        raise not_found("File del documento")
    ctx.audit("scarica documento", "socio", member_id, document.original_name)
    return FileResponse(path, filename=document.original_name, media_type=document.content_type or None)


@router.post("/soci/{member_id}/documenti/{doc_id}/elimina")
async def soci_doc_delete(member_id: int, doc_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.sensitive")
    ctx.require("soci.edit")
    document = _load_document(ctx, member_id, doc_id)
    await ctx.form()
    name = document.original_name
    svc.delete_stored_file(UPLOADS_DIR, document.stored_filename)
    ctx.db.delete(document)
    ctx.audit("elimina documento", "socio", member_id, name)
    ctx.flash("Documento eliminato.")
    return ctx.redirect(f"{PREFIX}/soci/{member_id}?tab=documenti")


@router.post("/soci/{member_id}/acsi")
async def soci_send_acsi(member_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    ctx.require_feature("acsi")
    member = _load_member(ctx, member_id)
    await ctx.form()
    ok, message = submit_member_to_acsi(member.id, force=True)
    ctx.audit("invio ACSI", "socio", member.id, f"{_label(member)}: {message}")
    ctx.flash(message if ok else f"Invio ACSI non riuscito: {message}", "ok" if ok else "bad")
    return ctx.redirect(f"{PREFIX}/soci/{member.id}?tab=tesseramento")


# ---------------------------------------------------------------------------
# Tesseramento ACSI
# ---------------------------------------------------------------------------


@router.get("/tesseramento-acsi")
def acsi_page(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    ctx.require_feature("acsi")
    pending = members_pending_acsi(ctx.db)
    rows = []
    for member in pending:
        ready, reason = member_acsi_ready_forced(member)
        rows.append({"member": member, "ready": ready and member.acsi_submitted_at is None, "reason": reason})
    return ctx.render(
        "acsi.html",
        active="acsi",
        rows=rows,
        pending_count=len(pending),
        ready_count=sum(1 for r in rows if r["ready"]),
    )


@router.get("/tesseramento-acsi/export.zip")
def acsi_export(ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    ctx.require_feature("acsi")
    members = members_pending_acsi(ctx.db)
    if not members:
        ctx.flash("Nessun socio da inviare ad ACSI.", "warn")
        return ctx.redirect(f"{PREFIX}/tesseramento-acsi")
    export_path = build_acsi_export(members)
    ctx.audit("esporta", "ACSI", None, f"{len(members)} soci in ZIP")
    return FileResponse(
        export_path,
        media_type="application/zip",
        filename=f"acsi_tesseramento_{date.today():%Y%m%d}.zip",
        background=BackgroundTask(os.unlink, export_path),
    )


@router.post("/tesseramento-acsi/{member_id}/invia")
async def acsi_submit(member_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    ctx.require_feature("acsi")
    member = _load_member(ctx, member_id)
    await ctx.form()
    ok, message = submit_member_to_acsi(member.id, force=True)
    ctx.audit("invio ACSI", "socio", member.id, f"{_label(member)}: {message}")
    ctx.flash(message if ok else f"Invio ACSI non riuscito: {message}", "ok" if ok else "bad")
    return ctx.redirect(f"{PREFIX}/tesseramento-acsi")


@router.post("/tesseramento-acsi/{member_id}/tessera")
async def acsi_card(member_id: int, ctx: Ctx = Depends(get_ctx)):
    ctx.require("soci.edit")
    ctx.require_feature("acsi")
    member = _load_member(ctx, member_id)
    form = await ctx.form(max_files=10)
    uploads = [f for f in form.getlist("files") if getattr(f, "filename", "")]
    saved, rejected = svc.save_uploads(member.id, uploads, None, UPLOADS_DIR)
    if rejected:
        ctx.flash("File scartati: " + ", ".join(rejected), "warn")
    if not saved:
        if not rejected:
            ctx.flash("Nessun file caricato.", "warn")
        return ctx.redirect(f"{PREFIX}/tesseramento-acsi")
    ctx.db.add_all(saved)
    ctx.db.flush()
    ids = [d.id for d in saved]
    member.membership_status = MEMBERSHIP_STATUS_COMPLETED
    ctx.audit("carica tessera", "socio", member.id, f"{_label(member)}: {len(saved)} file")
    schedule_documents_ocr(ids, member.id)
    ctx.flash(f"Tessera caricata per {_label(member)}: ora risulta tesserato.")
    return ctx.redirect(f"{PREFIX}/tesseramento-acsi")
