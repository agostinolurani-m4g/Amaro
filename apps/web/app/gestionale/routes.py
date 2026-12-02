"""Rotte del gestionale ASD AI-native: ``/gestionale/*``.

Accesso con le stesse credenziali del pannello /admin (ADMIN_USERNAME/ADMIN_PASSWORD):
il flag di sessione ``admin_authenticated`` è condiviso, quindi un login vale per entrambi.
"""
from __future__ import annotations

import secrets
from datetime import date, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_session
from . import ai, mailer, services
from .models import (
    DEADLINE_STATUS_CANCELLED,
    DEADLINE_STATUS_DONE,
    DEADLINE_STATUS_OPEN,
    ENTRY_KIND_IN,
    ENTRY_KIND_OUT,
    Communication,
    Deadline,
    LedgerEntry,
)

router = APIRouter(prefix="/gestionale", include_in_schema=False)
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))
templates.env.globals.update(
    eur=services.eur,
    category_label=services.category_label,
    cert_labels=services.CERT_LABELS,
    area_labels=services.AREA_LABELS,
)

YEAR = Query(None, ge=2000, le=2100)
DAYS = Query(60, ge=0, le=3650)

MONTHS = ["", "Gen", "Feb", "Mar", "Apr", "Mag", "Giu", "Lug", "Ago", "Set", "Ott", "Nov", "Dic"]


class NotAuthenticated(Exception):
    pass


def _is_admin(request: Request) -> bool:
    return bool(request.session.get("admin_authenticated"))


def require_admin(request: Request) -> None:
    if not _is_admin(request):
        raise NotAuthenticated()


def _render(request: Request, template: str, session: Session | None = None, **context) -> HTMLResponse:
    flash = request.session.pop("gest_flash", None)
    org = services.get_org_settings(session) if session is not None else {}
    return templates.TemplateResponse(
        request,
        f"gestionale/{template}",
        {
            "request": request,
            "flash": flash,
            "ai_enabled": ai.ai_enabled(),
            "org": org,
            "section": context.pop("section", ""),
            **context,
        },
    )


def _flash(request: Request, message: str, kind: str = "ok") -> None:
    request.session["gest_flash"] = {"message": message, "kind": kind}


def _back(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/gestionale"):
    if _is_admin(request):
        return _back("/gestionale")
    configured = bool(settings.admin_username and settings.admin_password)
    return _render(request, "login.html", configured=configured, next=next, error=None)


@router.post("/login", response_class=HTMLResponse)
def login_submit(request: Request, username: str = Form(""), password: str = Form(""), next: str = Form("/gestionale")):
    ok = (
        settings.admin_username
        and settings.admin_password
        and secrets.compare_digest(username, settings.admin_username)
        and secrets.compare_digest(password, settings.admin_password)
    )
    if not ok:
        return _render(request, "login.html", configured=True, next=next, error="Credenziali non valide.")
    request.session["admin_authenticated"] = True
    target = next if next.startswith("/gestionale") else "/gestionale"
    return _back(target)


@router.post("/logout")
def logout(request: Request):
    request.session.pop("admin_authenticated", None)
    return _back("/gestionale/login")


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


@router.get("", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def dashboard(request: Request, session: Session = Depends(get_session)):
    data = services.dashboard_data(session)
    max_month = max([m["entrate"] for m in data["rendiconto"]["mesi"]] + [m["uscite"] for m in data["rendiconto"]["mesi"]] + [1])
    return _render(request, "dashboard.html", session, section="dashboard", d=data, months=MONTHS, max_month=max_month)


@router.post("/api/briefing", dependencies=[Depends(require_admin)])
def api_briefing(session: Session = Depends(get_session)):
    try:
        text = ai.briefing(services.snapshot_for_ai(session), services.get_org_settings(session))
    except ai.AiError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"text": text}


# ---------------------------------------------------------------------------
# Soci e certificati
# ---------------------------------------------------------------------------


@router.get("/soci", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def soci(request: Request, q: str = "", stato: str = "", certificato: str = "", session: Session = Depends(get_session)):
    rows = services.list_members(session, query=q, stato=stato, certificato=certificato)
    return _render(request, "soci.html", session, section="soci", rows=rows, q=q, stato=stato, certificato=certificato)


@router.get("/soci.csv", dependencies=[Depends(require_admin)])
def soci_csv(q: str = "", stato: str = "", certificato: str = "", session: Session = Depends(get_session)):
    rows = services.list_members(session, query=q, stato=stato, certificato=certificato)
    filename = f"libro_soci_{date.today():%Y%m%d}.csv"
    return Response(
        "﻿" + services.members_csv(rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/certificati", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def certificati(request: Request, giorni: int = DAYS, session: Session = Depends(get_session)):
    rows = services.expiring_certificates(session, days=giorni)
    missing = services.missing_certificates(session)
    return _render(request, "certificati.html", session, section="certificati", rows=rows, missing=missing, giorni=giorni)


@router.post("/certificati/promemoria", dependencies=[Depends(require_admin)])
def certificati_promemoria(request: Request, session: Session = Depends(get_session)):
    org = services.get_org_settings(session)
    try:
        body, used_ai = ai.draft_text("promemoria_certificato", "", org)
    except ai.AiError as exc:
        body, used_ai = ai._fallback_draft("promemoria_certificato", "", org), False
        _flash(request, f"{exc} Ho preparato un testo standard.", "warn")
    comm = Communication(
        kind="promemoria_certificato",
        title=f"Promemoria certificati {date.today():%d/%m/%Y}",
        body=body,
        ai_generated=used_ai,
        audience="certificato_in_scadenza",
    )
    session.add(comm)
    session.commit()
    return _back(f"/gestionale/comunicazioni/{comm.id}")


# ---------------------------------------------------------------------------
# Prima nota
# ---------------------------------------------------------------------------


def _year(anno: int | None) -> int:
    return anno or date.today().year


@router.get("/prima-nota", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def prima_nota(request: Request, anno: int | None = YEAR, filtro: str = "", session: Session = Depends(get_session)):
    year = _year(anno)
    entries = services.ledger_rows(session, year, only_uncategorized=filtro == "da_categorizzare")
    summary = services.ledger_summary(session, year)
    pending = services.online_payments_not_in_ledger(session, year)
    return _render(
        request,
        "prima_nota.html",
        session,
        section="prima_nota",
        entries=entries,
        summary=summary,
        year=year,
        filtro=filtro,
        pending=pending,
        cats_in=services.categories_for(ENTRY_KIND_IN),
        cats_out=services.categories_for(ENTRY_KIND_OUT),
        today=date.today().isoformat(),
    )


@router.post("/prima-nota", dependencies=[Depends(require_admin)])
def prima_nota_add(
    request: Request,
    data: str = Form(...),
    tipo: str = Form(ENTRY_KIND_IN),
    importo: str = Form(...),
    descrizione: str = Form(...),
    categoria: str = Form(""),
    controparte: str = Form(""),
    metodo: str = Form(""),
    session: Session = Depends(get_session),
):
    d = services.parse_date(data)
    cents = services.parse_amount_to_cents(importo)
    if not d or not cents or not 2000 <= d.year <= 2100:
        _flash(request, "Data o importo non validi.", "error")
        return _back("/gestionale/prima-nota")
    kind = ENTRY_KIND_OUT if tipo == ENTRY_KIND_OUT else ENTRY_KIND_IN
    if categoria and services.LEDGER_CATEGORIES.get(categoria, ("", ""))[1] != kind:
        categoria = ""
    session.add(
        LedgerEntry(
            date=d,
            kind=kind,
            amount_cents=abs(cents),
            description=descrizione.strip()[:300],
            category=categoria or None,
            counterparty=controparte.strip() or None,
            method=metodo or None,
            source="manuale",
        )
    )
    session.commit()
    _flash(request, "Movimento registrato.")
    return _back(f"/gestionale/prima-nota?anno={d.year}")


@router.post("/prima-nota/{entry_id}/categoria", dependencies=[Depends(require_admin)])
def prima_nota_categoria(entry_id: int, request: Request, categoria: str = Form(""), session: Session = Depends(get_session)):
    entry = session.get(LedgerEntry, entry_id)
    if entry:
        meta = services.LEDGER_CATEGORIES.get(categoria)
        entry.category = categoria if meta and meta[1] == entry.kind else None
        entry.ai_suggested = False
        session.commit()
    return _back(request.headers.get("referer") or "/gestionale/prima-nota")


@router.post("/prima-nota/{entry_id}/elimina", dependencies=[Depends(require_admin)])
def prima_nota_delete(entry_id: int, request: Request, session: Session = Depends(get_session)):
    entry = session.get(LedgerEntry, entry_id)
    if entry:
        session.delete(entry)
        session.commit()
        _flash(request, "Movimento eliminato.")
    return _back(request.headers.get("referer") or "/gestionale/prima-nota")


@router.post("/prima-nota/import-online", dependencies=[Depends(require_admin)])
def prima_nota_import_online(request: Request, anno: int | None = Form(None), session: Session = Depends(get_session)):
    n = services.import_online_payments(session, anno)
    _flash(request, f"Importati {n} pagamenti online in prima nota.")
    return _back(f"/gestionale/prima-nota?anno={_year(anno)}")


@router.post("/prima-nota/import-csv", dependencies=[Depends(require_admin)])
async def prima_nota_import_csv(request: Request, file: UploadFile = File(...), session: Session = Depends(get_session)):
    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:
        _flash(request, "File troppo grande (max 5 MB).", "error")
        return _back("/gestionale/prima-nota")
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            content = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    try:
        rows = services.parse_bank_csv(content)
    except ValueError as exc:
        _flash(request, str(exc), "error")
        return _back("/gestionale/prima-nota")
    known = {ref for (ref,) in session.query(LedgerEntry.reference).filter(LedgerEntry.reference.like("csv:%"))}
    new_rows = [r for r in rows if r["reference"] not in known]
    for r in new_rows:
        session.add(LedgerEntry(**r))
    session.commit()
    skipped = len(rows) - len(new_rows)
    note = f" ({skipped} già presenti, saltati)" if skipped else ""
    _flash(request, f"Importati {len(new_rows)} movimenti dal CSV{note}. Usa «Categorizza» per classificarli.")
    year = rows[0]["date"].year if rows else _year(None)
    return _back(f"/gestionale/prima-nota?anno={year}&filtro=da_categorizzare")


@router.post("/prima-nota/categorizza", dependencies=[Depends(require_admin)])
def prima_nota_categorize(request: Request, anno: int | None = Form(None), session: Session = Depends(get_session)):
    year = _year(anno)
    entries = services.ledger_rows(session, year, only_uncategorized=True)[:80]
    payload = [
        {
            "id": e.id,
            "kind": e.kind,
            "description": e.description,
            "amount": round((e.amount_cents or 0) / 100, 2),
            "counterparty": e.counterparty,
        }
        for e in entries
    ]
    try:
        result = ai.categorize_entries(payload)
    except ai.AiError as exc:
        _flash(request, str(exc), "error")
        return _back(f"/gestionale/prima-nota?anno={year}")
    for e in entries:
        if e.id in result:
            e.category = result[e.id]
            e.ai_suggested = True
    session.commit()
    how = "con l'AI" if ai.ai_enabled() else "con le regole automatiche (AI non configurata)"
    _flash(request, f"Categorizzati {len(result)} movimenti su {len(entries)} {how}. Controlla quelli marcati ✨.")
    return _back(f"/gestionale/prima-nota?anno={year}")


@router.get("/prima-nota.csv", dependencies=[Depends(require_admin)])
def prima_nota_csv(anno: int | None = YEAR, session: Session = Depends(get_session)):
    year = _year(anno)
    entries = list(reversed(services.ledger_rows(session, year)))
    return Response(
        "﻿" + services.ledger_csv(entries),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="prima_nota_{year}.csv"'},
    )


@router.get("/rendiconto", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def rendiconto(request: Request, anno: int | None = YEAR, session: Session = Depends(get_session)):
    year = _year(anno)
    return _render(request, "rendiconto.html", session, section="prima_nota", summary=services.ledger_summary(session, year), year=year)


# ---------------------------------------------------------------------------
# Adempimenti
# ---------------------------------------------------------------------------


@router.get("/adempimenti", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def adempimenti(request: Request, anno: int | None = YEAR, session: Session = Depends(get_session)):
    year = _year(anno)
    rows = (
        session.query(Deadline)
        .filter(Deadline.due_date >= date(year, 1, 1), Deadline.due_date <= date(year, 12, 31))
        .filter(Deadline.status != DEADLINE_STATUS_CANCELLED)
        .order_by(Deadline.due_date.asc())
        .all()
    )
    return _render(
        request,
        "adempimenti.html",
        session,
        section="adempimenti",
        rows=rows,
        year=year,
        today=date.today(),
        done_status=DEADLINE_STATUS_DONE,
    )


@router.post("/adempimenti", dependencies=[Depends(require_admin)])
def adempimenti_add(
    request: Request,
    titolo: str = Form(...),
    scadenza: str = Form(...),
    area: str = Form("organizzazione"),
    descrizione: str = Form(""),
    session: Session = Depends(get_session),
):
    d = services.parse_date(scadenza)
    if not d or not titolo.strip():
        _flash(request, "Titolo e data sono obbligatori.", "error")
        return _back("/gestionale/adempimenti")
    session.add(
        Deadline(
            title=titolo.strip()[:200],
            due_date=d,
            area=area if area in services.AREA_LABELS else "organizzazione",
            description=descrizione.strip() or None,
        )
    )
    session.commit()
    _flash(request, "Scadenza aggiunta.")
    return _back(f"/gestionale/adempimenti?anno={d.year}")


@router.post("/adempimenti/standard", dependencies=[Depends(require_admin)])
def adempimenti_seed(request: Request, anno: int = Form(..., ge=2000, le=2100), session: Session = Depends(get_session)):
    n = services.seed_standard_deadlines(session, anno)
    _flash(request, f"Aggiunti {n} adempimenti standard per il {anno}.")
    return _back(f"/gestionale/adempimenti?anno={anno}")


@router.post("/adempimenti/{deadline_id}/stato", dependencies=[Depends(require_admin)])
def adempimenti_toggle(deadline_id: int, request: Request, fatto: str = Form("1"), session: Session = Depends(get_session)):
    services.complete_deadline(session, deadline_id, done=fatto == "1")
    return _back(request.headers.get("referer") or "/gestionale/adempimenti")


@router.post("/adempimenti/{deadline_id}/elimina", dependencies=[Depends(require_admin)])
def adempimenti_delete(deadline_id: int, request: Request, session: Session = Depends(get_session)):
    d = session.get(Deadline, deadline_id)
    if d:
        # soft delete: gli adempimenti standard non vengono ricreati al riavvio
        d.status = DEADLINE_STATUS_CANCELLED
        session.commit()
    return _back(request.headers.get("referer") or "/gestionale/adempimenti")


# ---------------------------------------------------------------------------
# Comunicazioni e scrittura AI
# ---------------------------------------------------------------------------


@router.get("/comunicazioni", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def comunicazioni(request: Request, tipo: str = "", session: Session = Depends(get_session)):
    items = session.query(Communication).order_by(Communication.created_at.desc(), Communication.id.desc()).limit(100).all()
    events = services.events_overview(session, upcoming=True, limit=20)
    return _render(
        request,
        "comunicazioni.html",
        session,
        section="comunicazioni",
        items=items,
        kinds=ai.WRITING_KINDS,
        selected=tipo,
        events=events,
    )


@router.post("/comunicazioni/genera", dependencies=[Depends(require_admin)])
def comunicazioni_genera(
    request: Request,
    tipo: str = Form(...),
    brief: str = Form(""),
    evento_id: str = Form(""),
    session: Session = Depends(get_session),
):
    org = services.get_org_settings(session)
    extra = ""
    if evento_id.isdigit():
        ev = next((e for e in services.events_overview(session, upcoming=True, limit=50) if e["id"] == int(evento_id)), None)
        if ev:
            extra = f"Evento: {ev['titolo']} – {ev['data']} – {ev['luogo']} – attività: {ev['attivita']} – iscritti: {ev['iscritti']}"
    try:
        body, used_ai = ai.draft_text(tipo, brief, org, extra)
    except ai.AiError as exc:
        _flash(request, str(exc), "error")
        return _back(f"/gestionale/comunicazioni?tipo={tipo}")
    label = ai.WRITING_KINDS[tipo][0]
    comm = Communication(
        kind=tipo,
        title=f"{label} – {date.today():%d/%m/%Y}",
        brief=brief.strip() or None,
        body=body,
        ai_generated=used_ai,
    )
    session.add(comm)
    session.commit()
    return _back(f"/gestionale/comunicazioni/{comm.id}")


@router.get("/comunicazioni/{comm_id}", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def comunicazione_detail(comm_id: int, request: Request, session: Session = Depends(get_session)):
    comm = session.get(Communication, comm_id)
    if not comm:
        return _back("/gestionale/comunicazioni")
    audiences = {key: (label, len(services.audience_recipients(session, key))) for key, label in services.AUDIENCES.items()}
    return _render(
        request,
        "comunicazione.html",
        session,
        section="comunicazioni",
        c=comm,
        kinds=ai.WRITING_KINDS,
        audiences=audiences,
        smtp=mailer.smtp_configured(),
    )


@router.post("/comunicazioni/{comm_id}", dependencies=[Depends(require_admin)])
def comunicazione_save(
    comm_id: int, request: Request, titolo: str = Form(...), testo: str = Form(""), session: Session = Depends(get_session)
):
    comm = session.get(Communication, comm_id)
    if comm:
        comm.title = titolo.strip()[:200] or comm.title
        comm.body = testo
        session.commit()
        _flash(request, "Bozza salvata.")
    return _back(f"/gestionale/comunicazioni/{comm_id}")


@router.post("/comunicazioni/{comm_id}/invia", dependencies=[Depends(require_admin)])
def comunicazione_send(
    comm_id: int,
    request: Request,
    destinatari: str = Form(...),
    conferma: str = Form(""),
    session: Session = Depends(get_session),
):
    comm = session.get(Communication, comm_id)
    if not comm:
        return _back("/gestionale/comunicazioni")
    expected = "REINVIA" if comm.sent_at else "INVIA"
    if conferma != expected:
        msg = "Già inviata: per inviarla di nuovo scrivi REINVIA." if comm.sent_at else "Per inviare scrivi INVIA nel campo di conferma."
        _flash(request, msg, "error")
        return _back(f"/gestionale/comunicazioni/{comm_id}")
    if not mailer.smtp_configured():
        _flash(request, "SMTP non configurato: impossibile inviare email.", "error")
        return _back(f"/gestionale/comunicazioni/{comm_id}")
    recipients = services.audience_recipients(session, destinatari)
    subject, body = mailer.split_subject(comm.body, comm.title)
    messages = [(r["email"], subject, services.personalize(body, r)) for r in recipients]
    sent = mailer.send_bulk(messages)
    comm.sent_at = datetime.utcnow()
    comm.sent_count = sent
    comm.audience = destinatari
    session.commit()
    _flash(request, f"Inviate {sent} email su {len(messages)} destinatari.", "ok" if sent == len(messages) else "warn")
    return _back(f"/gestionale/comunicazioni/{comm_id}")


@router.post("/comunicazioni/{comm_id}/elimina", dependencies=[Depends(require_admin)])
def comunicazione_delete(comm_id: int, request: Request, session: Session = Depends(get_session)):
    comm = session.get(Communication, comm_id)
    if comm:
        session.delete(comm)
        session.commit()
        _flash(request, "Comunicazione eliminata.")
    return _back("/gestionale/comunicazioni")


# ---------------------------------------------------------------------------
# Assistente
# ---------------------------------------------------------------------------


@router.get("/assistente", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def assistente(request: Request, session: Session = Depends(get_session)):
    suggestions = [
        "Chi ha il certificato medico scaduto o in scadenza questo mese?",
        "Come sta andando il rendiconto di quest'anno rispetto alle uscite?",
        "Quanti iscritti ha il prossimo evento e quante intolleranze devo comunicare al catering?",
        "Quali adempimenti ho nei prossimi 60 giorni?",
        "Quanti soci per disciplina abbiamo?",
    ]
    return _render(request, "assistente.html", session, section="assistente", suggestions=suggestions)


@router.post("/api/assistente", dependencies=[Depends(require_admin)])
async def api_assistente(request: Request, session: Session = Depends(get_session)):
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"error": "Richiesta non valida."}, status_code=400)
    history = payload.get("messages") if isinstance(payload, dict) else None
    if not isinstance(history, list):
        return JSONResponse({"error": "Richiesta non valida."}, status_code=400)
    try:
        # run_assistant è sincrono (più chiamate di rete): fuori dal loop asyncio
        result = await run_in_threadpool(ai.run_assistant, session, history, services.get_org_settings(session))
    except ai.AiError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return result


# ---------------------------------------------------------------------------
# Impostazioni
# ---------------------------------------------------------------------------


@router.get("/impostazioni", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def impostazioni(request: Request, session: Session = Depends(get_session)):
    return _render(
        request,
        "impostazioni.html",
        session,
        section="impostazioni",
        fields=services.ORG_SETTING_FIELDS,
        ai_model=settings.ai_model,
        smtp=mailer.smtp_configured(),
    )


@router.post("/impostazioni", dependencies=[Depends(require_admin)])
async def impostazioni_save(request: Request, session: Session = Depends(get_session)):
    form = await request.form()
    services.save_org_settings(session, {k: str(v) for k, v in form.items()})
    _flash(request, "Impostazioni salvate.")
    return _back("/gestionale/impostazioni")


def not_authenticated_handler(request: Request, exc: NotAuthenticated):
    if request.url.path.startswith("/gestionale/api/"):
        return JSONResponse({"error": "Sessione scaduta: accedi di nuovo."}, status_code=401)
    return RedirectResponse(f"/gestionale/login?next={request.url.path}", status_code=303)
