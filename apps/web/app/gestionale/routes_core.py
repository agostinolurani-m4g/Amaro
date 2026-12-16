"""Accesso, cruscotto, profilo, cambio società."""
from __future__ import annotations

import hmac
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, or_

from ..config import settings
from ..database import SessionLocal
from ..models import (
    MEMBERSHIP_STATUS_COMPLETED,
    Event,
    EventRegistration,
    Member,
    MemberDocument,
)
from . import security
from .core import (
    PREFIX,
    Ctx,
    form_text,
    get_ctx,
    login_user,
    logout_user,
    safe_next,
    templates,
    utcnow,
)
from .models import AuditLog, OrgMembership, StaffUser

router = APIRouter(prefix=PREFIX, include_in_schema=False)


# ---------------------------------------------------------------------------
# Login / logout
# ---------------------------------------------------------------------------


def _login_page(request: Request, error: str | None = None, login: str = "", status_code: int = 200):  # type: ignore[no-untyped-def]
    return templates.TemplateResponse(
        request,
        "login.html",
        {
            "request": request,
            "error": error,
            "login": login,
            "next": safe_next(request.query_params.get("next")),
            "csrf_token": security.csrf_token(request.session),
        },
        status_code=status_code,
    )


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request):  # type: ignore[no-untyped-def]
    if request.session.get("g_uid"):
        return RedirectResponse(safe_next(request.query_params.get("next")), status_code=303)
    return _login_page(request)


def _env_admin_match(login: str, password: str) -> bool:
    """Le credenziali ADMIN_USERNAME/ADMIN_PASSWORD restano una chiave di recupero."""
    env_login = (settings.admin_username or "").strip().lower()
    env_password = settings.admin_password or ""
    if not env_login or not env_password:
        return False
    return hmac.compare_digest(login, env_login) and hmac.compare_digest(password, env_password)


@router.post("/login")
async def login_submit(request: Request):  # type: ignore[no-untyped-def]
    form = await request.form()
    if not security.csrf_valid(request.session, form.get(security.CSRF_FIELD)):
        return _login_page(request, "Sessione scaduta: riprova.", status_code=400)
    login = str(form.get("login") or "").strip().lower()
    password = str(form.get("password") or "")
    ip = request.client.host if request.client else "?"
    if security.login_blocked(ip, login):
        return _login_page(
            request, "Troppi tentativi sbagliati. Riprova tra qualche minuto.", login, 429
        )
    with SessionLocal() as db:
        user = (
            db.query(StaffUser)
            .filter(or_(StaffUser.login == login, func.lower(StaffUser.email) == login))
            .first()
        )
        ok = bool(user and user.is_active and security.verify_password(password, user.password_hash))
        if not ok and user is not None and user.is_active and _env_admin_match(login, password):
            user.password_hash = security.hash_password(password)
            ok = True
        if not ok:
            security.record_failure(ip, login)
            return _login_page(request, "Credenziali non valide.", login, 401)
        security.clear_failures(ip, login)
        user.last_login_at = utcnow()
        db.commit()
        login_user(request, user)
    return RedirectResponse(safe_next(str(form.get("next") or "")), status_code=303)


@router.post("/logout")
async def logout(request: Request):  # type: ignore[no-untyped-def]
    form = await request.form()
    if security.csrf_valid(request.session, form.get(security.CSRF_FIELD)):
        logout_user(request)
    return RedirectResponse(f"{PREFIX}/login", status_code=303)


@router.post("/societa-attiva")
async def switch_org(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    form = await ctx.form()
    try:
        wanted = int(str(form.get("org_id") or ""))
    except ValueError:
        wanted = 0
    target = next((o for o in ctx.orgs if o.id == wanted), None)
    if target is None:
        ctx.flash("Società non disponibile.", "bad")
    else:
        ctx.request.session["g_org"] = target.id
        ctx.request.session["g_flash"] = [{"kind": "info", "text": f"Ora stai lavorando su {target.name}."}]
    return ctx.redirect(f"{PREFIX}/")


# ---------------------------------------------------------------------------
# Profilo
# ---------------------------------------------------------------------------


@router.get("/profilo", response_class=HTMLResponse)
def profile(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    return ctx.render("profilo.html", active="profilo", errors=[])


@router.post("/profilo")
async def profile_save(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    form = await ctx.form()
    errors: list[str] = []
    user = ctx.user
    action = form.get("action")
    if action == "password":
        current = str(form.get("current_password") or "")
        new = str(form.get("new_password") or "")
        repeat = str(form.get("repeat_password") or "")
        if not security.verify_password(current, user.password_hash):
            errors.append("La password attuale non è corretta.")
        elif new != repeat:
            errors.append("Le due password nuove non coincidono.")
        elif new == current:
            errors.append("La nuova password deve essere diversa da quella attuale.")
        else:
            problem = security.password_problem(new)
            if problem:
                errors.append(problem)
        if not errors:
            user.password_hash = security.hash_password(new)
            user.must_change_password = False
            ctx.db.commit()
            ctx.request.session["g_pwf"] = security.password_fingerprint(user.password_hash)
            ctx.audit("modifica", "utente", user.id, "Cambio password")
            ctx.flash("Password aggiornata.")
            return ctx.redirect(f"{PREFIX}/profilo")
    else:
        user.full_name = form_text(form, "full_name", 160)
        email = (form_text(form, "email", 160) or "").lower() or None
        if email and "@" not in email:
            errors.append("Email non valida.")
        else:
            user.email = email
        if not errors:
            ctx.db.commit()
            ctx.flash("Profilo aggiornato.")
            return ctx.redirect(f"{PREFIX}/profilo")
    ctx.db.rollback()
    return ctx.render("profilo.html", active="profilo", errors=errors, status_code=400)


# ---------------------------------------------------------------------------
# Cruscotto
# ---------------------------------------------------------------------------


def _member_kpis(ctx: Ctx) -> dict[str, object]:
    today = date.today()
    soon = today + timedelta(days=30)
    active = ctx.db.query(Member).filter(Member.ended_at.is_(None))
    total = active.count()
    season = active.filter(Member.season_year == today.year).count()
    completed = active.filter(Member.membership_status == MEMBERSHIP_STATUS_COMPLETED).count()
    unpaid = active.filter(or_(Member.payment_status.is_(None), Member.payment_status != "paid")).count()
    expired = active.filter(
        Member.medical_certificate_expiry.isnot(None), Member.medical_certificate_expiry < today
    ).count()
    expiring = active.filter(
        Member.medical_certificate_expiry >= today, Member.medical_certificate_expiry <= soon
    ).count()
    missing = active.filter(
        Member.membership_status == MEMBERSHIP_STATUS_COMPLETED,
        Member.medical_certificate_expiry.is_(None),
    ).count()
    new_30 = active.filter(Member.created_at >= utcnow() - timedelta(days=30)).count()
    return {
        "total": total,
        "season": season,
        "completed": completed,
        "pending": total - completed,
        "unpaid": unpaid,
        "cert_expired": expired,
        "cert_expiring": expiring,
        "cert_missing": missing,
        "new_30": new_30,
    }


def _upcoming_events(ctx: Ctx) -> list[dict[str, object]]:
    events = (
        ctx.db.query(Event)
        .filter(Event.date >= date.today())
        .order_by(Event.date.asc())
        .limit(4)
        .all()
    )
    rows = []
    for event in events:
        regs = ctx.db.query(EventRegistration).filter(EventRegistration.event_id == event.id)
        total = regs.count()
        paid = regs.filter(EventRegistration.payment_status == "paid").count()
        rows.append(
            {
                "event": event,
                "total": total,
                "paid": paid,
                "capacity": event.registration_capacity,
                "days": (event.date - date.today()).days if event.date else None,
            }
        )
    return rows


def _todo(ctx: Ctx, kpis: dict[str, object]) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    if kpis["cert_expired"]:
        items.append({"kind": "bad", "text": f"{kpis['cert_expired']} certificati medici scaduti", "href": f"{PREFIX}/certificati?stato=scaduto"})
    if kpis["cert_expiring"]:
        items.append({"kind": "warn", "text": f"{kpis['cert_expiring']} certificati in scadenza entro 30 giorni", "href": f"{PREFIX}/certificati?stato=in_scadenza"})
    if kpis["cert_missing"]:
        items.append({"kind": "warn", "text": f"{kpis['cert_missing']} tesserati senza data di scadenza del certificato", "href": f"{PREFIX}/certificati?stato=mancante"})
    if ctx.can("soci.sensitive"):
        bad_docs = (
            ctx.db.query(MemberDocument)
            .join(Member, Member.id == MemberDocument.member_id)
            .filter(MemberDocument.ocr_valid.is_(False), Member.ended_at.is_(None))
            .count()
        )
        if bad_docs:
            items.append({"kind": "warn", "text": f"{bad_docs} documenti da controllare a mano (OCR non valido)", "href": f"{PREFIX}/soci?documenti=da_controllare"})
    if ctx.org.feature("acsi") and ctx.can("soci.edit"):
        try:
            from ..acsi import members_pending_acsi

            pending = len(members_pending_acsi(ctx.db))
        except Exception:  # pragma: no cover - ACSI non configurato
            pending = 0
        if pending:
            items.append({"kind": "info", "text": f"{pending} soci pronti da inviare ad ACSI", "href": f"{PREFIX}/tesseramento-acsi"})
    unpaid_regs = (
        ctx.db.query(EventRegistration)
        .join(Event, Event.id == EventRegistration.event_id)
        .filter(Event.date >= date.today())
        .filter(or_(EventRegistration.payment_status.is_(None), EventRegistration.payment_status != "paid"))
        .count()
    )
    if unpaid_regs:
        items.append({"kind": "info", "text": f"{unpaid_regs} iscrizioni a eventi futuri non ancora pagate", "href": f"{PREFIX}/eventi"})
    return items


def _accounting_summary(ctx: Ctx) -> dict[str, object] | None:
    if not ctx.can("contabilita.view"):
        return None
    try:
        from . import contabilita  # area contabilità (se presente)
    except ImportError:
        return None
    summary = getattr(contabilita, "dashboard_summary", None)
    return summary(ctx.db, date.today().year) if summary else None


@router.get("", include_in_schema=False)
def dashboard_noslash() -> RedirectResponse:
    return RedirectResponse(f"{PREFIX}/", status_code=307)


@router.get("/", response_class=HTMLResponse)
def dashboard(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    if not ctx.can("dashboard.view") and ctx.can("giornata.operate"):
        return ctx.redirect(f"{PREFIX}/giornata")  # volontario: solo postazioni del giorno evento
    ctx.require("dashboard.view")
    kpis = _member_kpis(ctx)
    activity = []
    if ctx.can("registro.view"):
        activity = ctx.db.query(AuditLog).order_by(AuditLog.id.desc()).limit(8).all()
    staff_count = (
        ctx.db.query(OrgMembership).filter(OrgMembership.organization_id == ctx.org.id).count()
    )
    return ctx.render(
        "dashboard.html",
        active="dashboard",
        kpis=kpis,
        events=_upcoming_events(ctx),
        todo=_todo(ctx, kpis),
        accounting=_accounting_summary(ctx),
        activity=activity,
        staff_count=staff_count,
    )
