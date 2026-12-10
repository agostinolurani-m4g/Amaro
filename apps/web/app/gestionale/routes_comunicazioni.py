"""Comunicazioni email ai soci: storico, nuova comunicazione (anteprima, prova, invio)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import HTMLResponse

from ..models import Event
from . import mailer, segmenti
from .core import (
    PREFIX,
    Ctx,
    form_flag,
    get_ctx,
    not_found,
    paginate,
)
from .models import Organization
from .models_comunicazioni import (
    RECIPIENT_ERROR,
    RECIPIENT_QUEUED,
    RECIPIENT_SENT,
    RECIPIENT_SKIPPED,
    STATUS_ERROR,
    STATUS_SENDING,
    STATUS_SENT,
    Communication,
    CommunicationRecipient,
)
from .tenancy import scoped_session

logger = logging.getLogger(__name__)
router = APIRouter(prefix=PREFIX, include_in_schema=False)

CHUNK = 25
PREVIEW_NAMES = 50


# ---------------------------------------------------------------------------
# Storico
# ---------------------------------------------------------------------------


@router.get("/comunicazioni", response_class=HTMLResponse)
def comunicazioni_list(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("comunicazioni.view")
    page = paginate(
        ctx.db.query(Communication).order_by(Communication.id.desc()), ctx.request, 30
    )
    return ctx.render(
        "comunicazioni_list.html",
        active="comunicazioni",
        page=page,
        can_send=ctx.can("comunicazioni.send"),
        smtp_ok=mailer.smtp_configured(),
    )


# ---------------------------------------------------------------------------
# Nuova comunicazione
# ---------------------------------------------------------------------------


def _event_options(ctx: Ctx) -> list[tuple[int, str]]:
    events = ctx.db.query(Event).order_by(Event.date.desc(), Event.id.desc()).limit(200).all()
    return [(e.id, f"{e.title}" + (f" ({e.date.strftime('%d/%m/%Y')})" if e.date else "")) for e in events]


def _render_new(ctx: Ctx, values: dict, preview: dict | None = None, status_code: int = 200):  # type: ignore[no-untyped-def]
    return ctx.render(
        "comunicazioni_nuova.html",
        status_code=status_code,
        active="comunicazioni",
        values=values,
        preview=preview,
        segments=list(segmenti.SEGMENTS.items()),
        events=_event_options(ctx),
        smtp_ok=mailer.smtp_configured(),
    )


def _split(recipients: list[dict]) -> tuple[list[dict], list[dict]]:
    """(validi senza doppioni, saltati). Doppioni per email in minuscolo."""
    valid, skipped, seen = [], [], set()
    for rec in recipients:
        email = (rec.get("email") or "").strip()
        if not mailer.valid_email(email):
            skipped.append(rec)
            continue
        key = email.lower()
        if key in seen:
            continue
        seen.add(key)
        valid.append({**rec, "email": email})
    return valid, skipped


def _values_from_form(form) -> dict:  # type: ignore[no-untyped-def]
    event_raw = str(form.get("event_id") or "").strip()
    return {
        "segment": str(form.get("segment") or "attivi"),
        "event_id": int(event_raw) if event_raw.isdigit() else None,
        "only_paid": form_flag(form, "only_paid"),
        "subject": str(form.get("subject") or "").strip()[:200],
        "body": str(form.get("body") or "").strip()[:20000],
    }


@router.get("/comunicazioni/nuova", response_class=HTMLResponse)
def comunicazione_new(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("comunicazioni.send")
    values = {"segment": "attivi", "event_id": None, "only_paid": False, "subject": "", "body": ""}
    return _render_new(ctx, values)


@router.post("/comunicazioni/nuova")
async def comunicazione_post(background: BackgroundTasks, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("comunicazioni.send")
    form = await ctx.form()
    values = _values_from_form(form)
    action = str(form.get("azione") or "anteprima")
    if values["segment"] not in segmenti.SEGMENTS:
        ctx.flash("Scegli a chi mandare il messaggio.", "bad")
        return _render_new(ctx, values, status_code=400)
    if values["segment"] == "evento" and not values["event_id"]:
        ctx.flash("Scegli l'evento.", "bad")
        return _render_new(ctx, values, status_code=400)

    recipients = segmenti.recipients_for(
        ctx.db, ctx.org.id, values["segment"], values["event_id"], values["only_paid"]
    )
    valid, skipped = _split(recipients)
    society = ctx.org.name

    if action == "anteprima":
        first = valid[0] if valid else {"nome": "Mario", "cognome": "Rossi"}
        preview = {
            "count": len(valid),
            "skipped": len(skipped),
            "names": [
                f"{r['nome']} {r['cognome']}".strip() or r["email"] for r in valid[:PREVIEW_NAMES]
            ],
            "more": max(0, len(valid) - PREVIEW_NAMES),
            "subject": segmenti.render_text(values["subject"], first["nome"], first["cognome"], society),
            "body": segmenti.render_text(values["body"], first["nome"], first["cognome"], society),
        }
        return _render_new(ctx, values, preview)

    # prova e invio richiedono oggetto, testo e SMTP
    if not values["subject"] or not values["body"]:
        ctx.flash("Scrivi l'oggetto e il testo del messaggio.", "bad")
        return _render_new(ctx, values, status_code=400)
    if not mailer.smtp_configured():
        ctx.flash("L'invio email non è configurato sul server (SMTP): non posso spedire.", "warn")
        return _render_new(ctx, values, status_code=400)

    if action == "prova":
        target = (ctx.user.email or "").strip()
        if not mailer.valid_email(target):
            ctx.flash("Nel tuo profilo manca un'email valida: aggiungila e riprova.", "warn")
            return _render_new(ctx, values, status_code=400)
        parts = (ctx.user.full_name or "").split(" ", 1)
        nome, cognome = parts[0], parts[1] if len(parts) > 1 else ""
        mail = mailer.OutgoingEmail(
            to=target,
            subject="[PROVA] " + segmenti.render_text(values["subject"], nome, cognome, society),
            body=segmenti.render_text(values["body"], nome, cognome, society),
        )
        result = mailer.send_many(ctx.org, [mail])
        if result.ok:
            ctx.flash(f"Email di prova inviata a {target}.")
        else:
            ctx.flash("Non sono riuscito a inviare la prova: controlla la configurazione email.", "bad")
        return _render_new(ctx, values)

    if action != "invia":
        return _render_new(ctx, values, status_code=400)
    if not valid:
        ctx.flash("Nessun destinatario con un'email valida: niente da inviare.", "warn")
        return _render_new(ctx, values, status_code=400)

    label = segmenti.segment_label(ctx.db, values["segment"], values["event_id"], values["only_paid"])
    comm = Communication(
        subject=values["subject"],
        body=values["body"],
        segment=values["segment"],
        segment_label=label[:200],
        status=STATUS_SENDING,
        recipients_count=len(valid) + len(skipped),
        skipped_count=len(skipped),
        created_by_user_id=ctx.user.id,
        created_by_label=ctx.user.label[:160],
    )
    ctx.db.add(comm)
    ctx.db.flush()
    for rec in valid:
        ctx.db.add(_recipient(comm.id, rec, RECIPIENT_QUEUED))
    for rec in skipped:
        ctx.db.add(_recipient(comm.id, rec, RECIPIENT_SKIPPED))
    ctx.db.commit()
    ctx.audit(
        "invia",
        "comunicazione",
        comm.id,
        f"«{comm.subject}» a {len(valid)} destinatari ({label})",
    )
    background.add_task(send_communication_job, ctx.org.id, comm.id)
    ctx.flash(f"Invio avviato a {len(valid)} destinatari. Ricarica la pagina per vedere l'esito.")
    return ctx.redirect(f"{PREFIX}/comunicazioni/{comm.id}")


def _recipient(comm_id: int, rec: dict, status: str) -> CommunicationRecipient:
    name = f"{rec.get('nome') or ''} {rec.get('cognome') or ''}".strip()
    return CommunicationRecipient(
        communication_id=comm_id,
        member_id=rec.get("member_id"),
        name=name[:200] or None,
        first_name=(rec.get("nome") or "")[:100] or None,
        last_name=(rec.get("cognome") or "")[:100] or None,
        email=(rec.get("email") or "")[:200] or None,
        status=status,
    )


# ---------------------------------------------------------------------------
# Invio in background
# ---------------------------------------------------------------------------


def send_communication_job(org_id: int, comm_id: int) -> None:
    """Spedisce i destinatari in coda a gruppi, aggiornando stati e contatori."""
    db = scoped_session(org_id)
    try:
        comm = db.get(Communication, comm_id)
        org = db.get(Organization, org_id)
        if comm is None:
            return
        queued = (
            db.query(CommunicationRecipient)
            .filter(
                CommunicationRecipient.communication_id == comm_id,
                CommunicationRecipient.status == RECIPIENT_QUEUED,
            )
            .order_by(CommunicationRecipient.id)
            .all()
        )
        society = org.name if org else ""
        for start in range(0, len(queued), CHUNK):
            chunk = queued[start : start + CHUNK]
            mails = [
                mailer.OutgoingEmail(
                    to=r.email or "",
                    subject=segmenti.render_text(comm.subject, r.first_name or "", r.last_name or "", society),
                    body=segmenti.render_text(comm.body, r.first_name or "", r.last_name or "", society),
                )
                for r in chunk
            ]
            try:
                sent = {a.lower() for a in mailer.send_many(org, mails).sent}
            except Exception:  # pragma: no cover - difesa
                logger.exception("Invio comunicazione %s non riuscito", comm_id)
                sent = set()
            now = datetime.now(timezone.utc)
            for r in chunk:
                if (r.email or "").lower() in sent:
                    r.status, r.sent_at = RECIPIENT_SENT, now
                    comm.sent_count += 1
                else:
                    r.status = RECIPIENT_ERROR
                    comm.failed_count += 1
            db.commit()
        comm.status = STATUS_ERROR if comm.failed_count else STATUS_SENT
        comm.sent_at = datetime.now(timezone.utc)
        db.commit()
    except Exception:
        logger.exception("Comunicazione %s: errore imprevisto", comm_id)
        db.rollback()
        comm = db.get(Communication, comm_id)
        if comm is not None:
            comm.status = STATUS_ERROR
            db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Dettaglio
# ---------------------------------------------------------------------------


@router.get("/comunicazioni/{comm_id}", response_class=HTMLResponse)
def comunicazione_detail(comm_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("comunicazioni.view")
    comm = ctx.db.get(Communication, comm_id)
    if comm is None or comm.organization_id != ctx.org.id:
        raise not_found("Comunicazione")
    page = paginate(
        ctx.db.query(CommunicationRecipient)
        .filter(CommunicationRecipient.communication_id == comm.id)
        .order_by(CommunicationRecipient.id),
        ctx.request,
        100,
    )
    return ctx.render("comunicazioni_dettaglio.html", active="comunicazioni", comm=comm, page=page)
