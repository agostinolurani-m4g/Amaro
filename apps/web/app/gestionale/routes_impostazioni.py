"""Impostazioni della società, utenti e ruoli, registro attività, piattaforma (superadmin)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse
from sqlalchemy import func

from ..m4g_config import M4G_EVENT
from ..models import Event, Member
from . import eventi_pagamenti, mailer, security
from .cli import (
    SLUG_RE,
    add_membership,
    ensure_staff_user,
    find_user,
    normalize_login,
    provision_organization,
    slug_taken,
)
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
)
from .eventi_service import unsafe_url
from .models import FEATURES, LEGAL_FORMS, AuditLog, Organization, OrgMembership, StaffUser
from .tenancy import SKIP_TENANT_FILTER, invalidate_host_cache

router = APIRouter(prefix=PREFIX, include_in_schema=False)

SESSION_NEW_PASSWORD = "g_new_password"
SESSION_NEW_ORG = "g_new_org"

# ---------------------------------------------------------------------------
# Dati società
# ---------------------------------------------------------------------------

TEXT_FIELDS: dict[str, tuple[str, int]] = {
    "name": ("Nome breve", 160),
    "legal_name": ("Denominazione completa", 240),
    "tax_code": ("Codice fiscale", 32),
    "vat_number": ("Partita IVA", 32),
    "registry_number": ("Registro RAS/RUNTS", 60),
    "address": ("Indirizzo", 240),
    "city": ("Città", 120),
    "province": ("Provincia", 4),
    "postal_code": ("CAP", 10),
    "email": ("Email", 160),
    "pec": ("PEC", 160),
    "phone": ("Telefono", 40),
    "website": ("Sito web", 240),
    "sports": ("Sport", 240),
    "affiliation_body": ("Ente di affiliazione", 80),
    "affiliation_code": ("Codice di affiliazione", 60),
}
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_IBAN_RE = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$")
_HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$")
_MEDIA_FILE_RE = re.compile(r"^[0-9a-f]{32}(_t)?\.(jpg|png)$")


def _org_values(org: Organization) -> dict:
    values = {key: getattr(org, key) or "" for key in TEXT_FIELDS}
    values.update(
        legal_form=org.legal_form or "",
        iban=org.iban or "",
        pay_paypal=org.pay_paypal or "",
        pay_satispay=org.pay_satispay or "",
        fee=(f"{org.membership_fee_cents / 100:.2f}".replace(".", ",") if org.membership_fee_cents is not None else ""),
        fiscal_year_start_month=org.fiscal_year_start_month or 1,
        primary_color=org.primary_color or "#4b0d36",
        logo_url=org.logo_url or "",
        slug=org.slug,
        hostnames=org.hostnames or "",
        features=org.features,
        is_active=org.is_active,
    )
    return values


def _render_settings(ctx: Ctx, values: dict, errors: list[str] | None = None, status_code: int = 200):  # type: ignore[no-untyped-def]
    return ctx.render(
        "impostazioni_societa.html",
        status_code=status_code,
        active="societa",
        v=values,
        errors=errors or [],
        m4g_paypal=M4G_EVENT["payments"]["paypal_business"] if ctx.org.feature("m4g") else "",
        legal_form_options=[(f, f) for f in LEGAL_FORMS],
        features=FEATURES,
        months=[
            (i, m)
            for i, m in enumerate(
                ["Gennaio", "Febbraio", "Marzo", "Aprile", "Maggio", "Giugno", "Luglio",
                 "Agosto", "Settembre", "Ottobre", "Novembre", "Dicembre"], start=1)
        ],
    )


@router.get("/impostazioni", response_class=HTMLResponse)
def settings_form(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("impostazioni.edit")
    return _render_settings(ctx, _org_values(ctx.org))


def _delete_media(url: str | None) -> None:
    from .. import content

    if url and url.startswith("/media/"):
        name = url[len("/media/"):]
        if _MEDIA_FILE_RE.match(name):
            for candidate in (name, name.replace(".", "_t.", 1)):
                (Path(content.MEDIA_DIR) / candidate).unlink(missing_ok=True)


@router.post("/impostazioni")
async def settings_save(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("impostazioni.edit")
    form = await ctx.form(max_files=1)
    org = ctx.org
    errors: list[str] = []
    old = _org_values(org)
    new = dict(old)

    for key, (label, max_len) in TEXT_FIELDS.items():
        new[key] = form_text(form, key, max_len) or ""
    new["legal_form"] = form_text(form, "legal_form", 20) or ""
    if not new["name"]:
        errors.append("Il nome breve è obbligatorio.")
    if new["legal_form"] and new["legal_form"] not in LEGAL_FORMS:
        errors.append("Forma giuridica non valida.")
    for key in ("email", "pec"):
        if new[key] and not mailer.valid_email(new[key]):
            errors.append(f"{TEXT_FIELDS[key][0]} non valida.")
    new["province"] = new["province"].upper()

    iban = re.sub(r"\s+", "", form_text(form, "iban", 60) or "").upper()
    if iban and not _IBAN_RE.match(iban):
        errors.append("L'IBAN non sembra valido (es. IT60X0542811101000000123456).")
    new["iban"] = iban
    new["pay_paypal"] = form_text(form, "pay_paypal", 255) or ""
    try:
        new["pay_paypal"] = eventi_pagamenti.normalize_paypal(new["pay_paypal"]) or ""
    except ValueError as exc:
        errors.append(str(exc))
    new["pay_satispay"] = form_text(form, "pay_satispay", 255) or ""
    if unsafe_url(new["pay_satispay"]):
        errors.append("Satispay: link non valido.")

    fee_raw = form_text(form, "fee", 20) or ""
    new["fee"] = fee_raw
    fee_cents = None
    try:
        fee_cents = parse_euro(fee_raw)
    except ValueError:
        errors.append("La quota associativa non è un importo valido.")
    try:
        month = parse_int(form.get("fiscal_year_start_month"), minimum=1, maximum=12) or 1
    except ValueError:
        errors.append("Il mese di inizio esercizio deve essere tra 1 e 12.")
        month = old["fiscal_year_start_month"]
    new["fiscal_year_start_month"] = month

    color = (form_text(form, "primary_color", 9) or "").lower()
    if color and not _COLOR_RE.match(color):
        errors.append("Il colore deve essere nel formato #rrggbb.")
    new["primary_color"] = color or old["primary_color"]

    # solo superadmin
    super_changes = {}
    if ctx.user.is_superadmin:
        slug = (form_text(form, "slug", 80) or "").lower()
        if not SLUG_RE.match(slug):
            errors.append("L'indirizzo breve (slug) usa solo lettere minuscole, numeri e trattini.")
        elif slug != org.slug and slug_taken(ctx.db, slug):
            errors.append("Esiste già una società con questo indirizzo breve.")
        raw_hosts = str(form.get("hostnames") or "").replace(",", "\n")
        hosts = []
        for line in raw_hosts.splitlines():
            host = line.strip().lower()
            if not host:
                continue
            if not _HOST_RE.match(host):
                errors.append(f"Dominio non valido: {host}")
            elif host not in hosts:
                hosts.append(host)
        for other in ctx.db.query(Organization).filter(Organization.id != org.id).all():
            clash = set(hosts) & set(other.host_list)
            if clash:
                errors.append(f"Il dominio {', '.join(sorted(clash))} è già usato da {other.name}.")
        is_active = form_flag(form, "is_active")
        if not is_active and (org.id == 1):
            errors.append("La società n. 1 non può essere disattivata.")
        elif not is_active and org.is_active:
            errors.append("Non puoi disattivare la società che stai usando: entra prima in un'altra.")
        feats = {key: form_flag(form, f"feat_{key}") for key in FEATURES}
        super_changes = {"slug": slug, "hostnames": "\n".join(hosts), "features": feats, "is_active": is_active}
        new.update(super_changes)

    upload = form.get("logo")
    logo_fields = None
    remove_logo = form_flag(form, "remove_logo")
    if upload is not None and getattr(upload, "filename", ""):
        data = await upload.read()
        if data:
            from ..content import PhotoError, store_photo_files

            try:
                logo_fields = store_photo_files(data, upload.filename)
            except PhotoError as exc:
                errors.append(str(exc))

    if errors:
        new["logo_url"] = old["logo_url"]
        if not ctx.user.is_superadmin:
            new.update(slug=old["slug"], hostnames=old["hostnames"], features=old["features"], is_active=old["is_active"])
        if logo_fields:  # file già salvato ma il modulo è da correggere: lo togliamo
            _delete_media(f"/media/{logo_fields['stored_filename']}")
        return _render_settings(ctx, new, errors, 400)

    for key in TEXT_FIELDS:
        setattr(org, key, new[key] or None)
    org.name = new["name"]
    org.legal_form = new["legal_form"] or None
    org.iban = new["iban"] or None
    org.pay_paypal = new["pay_paypal"] or None
    org.pay_satispay = new["pay_satispay"] or None
    fee_changed = org.membership_fee_cents != fee_cents
    org.membership_fee_cents = fee_cents
    org.fiscal_year_start_month = month
    org.primary_color = new["primary_color"]
    changed = [
        TEXT_FIELDS[k][0] for k in TEXT_FIELDS if (old[k] or "") != (new[k] or "")
    ]
    for key, label in (("legal_form", "Forma giuridica"), ("iban", "IBAN"),
                       ("pay_paypal", "PayPal"), ("pay_satispay", "Satispay"),
                       ("fiscal_year_start_month", "Inizio esercizio"), ("primary_color", "Colore")):
        if old[key] != new[key]:
            changed.append(label)

    if fee_changed:
        changed.append("Quota associativa")
    if logo_fields:
        _delete_media(org.logo_url)
        org.logo_url = f"/media/{logo_fields['stored_filename']}"
        changed.append("Logo")
    elif remove_logo and org.logo_url:
        _delete_media(org.logo_url)
        org.logo_url = None
        changed.append("Logo rimosso")

    if ctx.user.is_superadmin:
        if org.slug != super_changes["slug"]:
            org.slug = super_changes["slug"]
            changed.append("Slug")
        if (org.hostnames or "") != super_changes["hostnames"]:
            org.hostnames = super_changes["hostnames"] or None
            changed.append("Domini")
        if org.features != super_changes["features"]:
            org.set_features(super_changes["features"])
            changed.append("Funzioni attive")
        if org.is_active != super_changes["is_active"]:
            org.is_active = super_changes["is_active"]
            changed.append("Società attiva")
        invalidate_host_cache()

    ctx.audit("modifica", "società", org.id, "Campi: " + ", ".join(changed) if changed else "Nessuna modifica")
    ctx.flash("Dati della società salvati.")
    return ctx.redirect(f"{PREFIX}/impostazioni")


# ---------------------------------------------------------------------------
# Utenti e ruoli
# ---------------------------------------------------------------------------


def _admin_count(ctx: Ctx) -> int:
    return (
        ctx.db.query(OrgMembership)
        .filter(OrgMembership.organization_id == ctx.org.id, OrgMembership.role == "admin")
        .count()
    )


def _membership(ctx: Ctx, membership_id: int) -> OrgMembership:
    membership = ctx.db.get(OrgMembership, membership_id)
    if membership is None or membership.organization_id != ctx.org.id:
        raise not_found("Utente")
    return membership


@router.get("/impostazioni/utenti", response_class=HTMLResponse)
def users_list(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("utenti.manage")
    rows = (
        ctx.db.query(OrgMembership)
        .join(StaffUser, StaffUser.id == OrgMembership.user_id)
        .filter(OrgMembership.organization_id == ctx.org.id)
        .order_by(StaffUser.full_name, StaffUser.login)
        .all()
    )
    new_password = ctx.request.session.pop(SESSION_NEW_PASSWORD, None)  # si vede una volta sola
    return ctx.render(
        "utenti_lista.html",
        active="utenti",
        rows=rows,
        role_help=security.ROLE_HELP,
        new_password=new_password,
        smtp_ok=mailer.smtp_configured(),
    )


def _users_redirect(ctx: Ctx):  # type: ignore[no-untyped-def]
    return ctx.redirect(f"{PREFIX}/impostazioni/utenti")


def _stash_password(ctx: Ctx, user: StaffUser, password: str) -> None:
    ctx.request.session[SESSION_NEW_PASSWORD] = {"login": user.login, "name": user.label, "password": password}


@router.post("/impostazioni/utenti/aggiungi")
async def users_add(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("utenti.manage")
    form = await ctx.form()
    login = normalize_login(form_text(form, "login", 160))
    full_name = form_text(form, "full_name", 160)
    role = str(form.get("role") or "")
    if not login:
        ctx.flash("Scrivi l'email o il nome utente della persona.", "bad")
        return _users_redirect(ctx)
    if role not in security.ROLES:
        ctx.flash("Scegli un ruolo valido.", "bad")
        return _users_redirect(ctx)
    existing = find_user(ctx.db, login)
    if existing is not None and (
        ctx.db.query(OrgMembership)
        .filter(OrgMembership.user_id == existing.id, OrgMembership.organization_id == ctx.org.id)
        .first()
    ):
        ctx.flash("Questa persona fa già parte della società.", "warn")
        return _users_redirect(ctx)
    if existing is not None and existing.is_superadmin and not ctx.user.is_superadmin:
        ctx.flash("Questo utente non può essere aggiunto da qui.", "bad")
        return _users_redirect(ctx)
    user, temp = ensure_staff_user(ctx.db, login, full_name)
    add_membership(ctx.db, user, ctx.org.id, role)
    ctx.db.commit()
    ctx.audit(
        "crea" if temp and existing is None else "modifica",
        "utente",
        user.id,
        f"{user.label} aggiunto/a come {security.ROLES[role]}",
    )
    if temp:
        _stash_password(ctx, user, temp)
        ctx.flash(f"{user.label} aggiunto/a. Copia la password temporanea qui sotto: non sarà più visibile.")
    else:
        ctx.flash(f"{user.label} esisteva già: collegato/a alla società come {security.ROLES[role]}.")
    if form_flag(form, "send_email"):
        _send_credentials(ctx, user, temp)
    return _users_redirect(ctx)


def _send_credentials(ctx: Ctx, user: StaffUser, temp: str | None) -> None:
    target = user.email if mailer.valid_email(user.email) else user.login
    if not mailer.valid_email(target) or not mailer.smtp_configured():
        ctx.flash("Non ho potuto mandare l'email: comunica tu le credenziali.", "warn")
        return
    link = f"{ctx.request.base_url}gestionale/login"
    lines = [
        f"Ciao {user.full_name or ''}".strip() + ",",
        "",
        f"sei stato/a aggiunto/a al gestionale di {ctx.org.name}.",
        f"Accedi da: {link}",
        f"Utente: {user.login}",
    ]
    if temp:
        lines += [f"Password temporanea: {temp}", "", "Al primo accesso ti verrà chiesto di scegliere una password personale."]
    else:
        lines += ["", "Usa la tua password di sempre."]
    result = mailer.send_many(
        ctx.org,
        [mailer.OutgoingEmail(to=target, subject=f"Accesso al gestionale di {ctx.org.name}", body="\n".join(lines))],
    )
    if result.ok:
        ctx.flash(f"Credenziali mandate a {target}.", "info")
    else:
        ctx.flash("Non ho potuto mandare l'email: comunica tu le credenziali.", "warn")


@router.post("/impostazioni/utenti/{membership_id}/ruolo")
async def users_role(membership_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("utenti.manage")
    form = await ctx.form()
    membership = _membership(ctx, membership_id)
    role = str(form.get("role") or "")
    if role not in security.ROLES:
        ctx.flash("Ruolo non valido.", "bad")
    elif membership.role == "admin" and role != "admin" and _admin_count(ctx) <= 1:
        ctx.flash("Deve restare almeno un amministratore nella società.", "bad")
    elif membership.role != role:
        before = membership.role
        membership.role = role
        ctx.db.commit()
        ctx.audit(
            "modifica", "utente", membership.user_id,
            f"{membership.user.label}: ruolo da {security.ROLES.get(before, before)} a {security.ROLES[role]}",
        )
        ctx.flash("Ruolo aggiornato.")
    return _users_redirect(ctx)


@router.post("/impostazioni/utenti/{membership_id}/password")
async def users_password(membership_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("utenti.manage")
    await ctx.form()
    membership = _membership(ctx, membership_id)
    user = membership.user
    other_orgs = (
        ctx.db.query(OrgMembership)
        .filter(OrgMembership.user_id == user.id, OrgMembership.organization_id != ctx.org.id)
        .count()
    )
    if user.id == ctx.user.id:
        ctx.flash("Per cambiare la tua password usa il profilo.", "warn")
    elif (user.is_superadmin or other_orgs) and not ctx.user.is_superadmin:
        ctx.flash("Questa persona ha accesso anche ad altre società: non puoi reimpostarle la password da qui.", "bad")
    else:
        temp = security.generate_temp_password()
        user.password_hash = security.hash_password(temp)
        user.must_change_password = True
        ctx.db.commit()
        ctx.audit("modifica", "utente", user.id, f"{user.label}: nuova password temporanea")
        _stash_password(ctx, user, temp)
        ctx.flash(f"Nuova password temporanea per {user.label}: copiala qui sotto, non sarà più visibile.")
    return _users_redirect(ctx)


@router.post("/impostazioni/utenti/{membership_id}/rimuovi")
async def users_remove(membership_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("utenti.manage")
    await ctx.form()
    membership = _membership(ctx, membership_id)
    user = membership.user
    if membership.role == "admin" and _admin_count(ctx) <= 1:
        ctx.flash("Deve restare almeno un amministratore nella società.", "bad")
        return _users_redirect(ctx)
    label = user.label
    user_id = user.id
    ctx.db.delete(membership)
    ctx.db.flush()
    remaining = ctx.db.query(OrgMembership).filter(OrgMembership.user_id == user_id).count()
    deactivated = False
    if remaining == 0 and not user.is_superadmin:
        user.is_active = False
        deactivated = True
    ctx.db.commit()
    ctx.audit(
        "elimina", "utente", user_id,
        f"{label} tolto/a dalla società" + (" e disattivato/a" if deactivated else ""),
    )
    ctx.flash(f"{label} non fa più parte della società.")
    return _users_redirect(ctx)


# ---------------------------------------------------------------------------
# Registro attività
# ---------------------------------------------------------------------------


@router.get("/impostazioni/registro", response_class=HTMLResponse)
def audit_log(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    ctx.require("registro.view")
    params = ctx.request.query_params
    query = ctx.db.query(AuditLog)
    errors = []
    user_raw = params.get("utente", "")
    if user_raw.isdigit():
        query = query.filter(AuditLog.user_id == int(user_raw))
    entity = params.get("entita", "")
    if entity:
        query = query.filter(AuditLog.entity == entity)
    action = params.get("azione", "")
    if action:
        query = query.filter(AuditLog.action == action)
    for key, is_from in (("dal", True), ("al", False)):
        try:
            day = parse_date(params.get(key))
        except ValueError:
            errors.append("Data non valida.")
            continue
        if day:
            start = datetime(day.year, day.month, day.day)
            if is_from:
                query = query.filter(AuditLog.created_at >= start)
            else:
                query = query.filter(AuditLog.created_at < start + timedelta(days=1))
    query = query.order_by(AuditLog.id.desc())
    if params.get("export") == "csv":
        rows = query.limit(20000).all()
        return csv_response(
            f"registro-{ctx.org.slug}.csv",
            ["Data", "Utente", "Azione", "Elemento", "N.", "Dettaglio", "IP"],
            [[r.created_at, r.user_label, r.action, r.entity, r.entity_id, r.summary, r.ip] for r in rows],
        )
    page = paginate(query, ctx.request, 50)
    users = (
        ctx.db.query(AuditLog.user_id, AuditLog.user_label)
        .filter(AuditLog.user_id.isnot(None))
        .distinct()
        .all()
    )
    entities = [e for (e,) in ctx.db.query(AuditLog.entity).distinct().order_by(AuditLog.entity).all()]
    actions = [a for (a,) in ctx.db.query(AuditLog.action).distinct().order_by(AuditLog.action).all()]
    export_params = "&".join(f"{k}={v}" for k, v in params.items() if k not in ("page", "export"))
    return ctx.render(
        "registro.html",
        active="registro",
        page=page,
        users=[(uid, label or f"Utente {uid}") for uid, label in users],
        entities=entities,
        actions=actions,
        f={k: params.get(k, "") for k in ("utente", "entita", "azione", "dal", "al")},
        errors=errors,
        export_params=export_params,
    )


# ---------------------------------------------------------------------------
# Piattaforma (solo superadmin)
# ---------------------------------------------------------------------------


def _require_super(ctx: Ctx) -> None:
    if not ctx.user.is_superadmin:
        raise GestionaleError(403, "Questa pagina è riservata agli amministratori della piattaforma.")


def _counts(ctx: Ctx, column) -> dict[int, int]:  # type: ignore[no-untyped-def]
    rows = (
        ctx.db.query(column, func.count())
        .group_by(column)
        .execution_options(**{SKIP_TENANT_FILTER: True})
        .all()
    )
    return {org_id: n for org_id, n in rows}


@router.get("/piattaforma", response_class=HTMLResponse)
def platform(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    _require_super(ctx)
    orgs = ctx.db.query(Organization).order_by(Organization.id).all()
    members = _counts(ctx, Member.organization_id)
    events = _counts(ctx, Event.organization_id)
    staff = _counts(ctx, OrgMembership.organization_id)
    rows = [
        {"org": o, "members": members.get(o.id, 0), "events": events.get(o.id, 0), "staff": staff.get(o.id, 0)}
        for o in orgs
    ]
    new_org = ctx.request.session.pop(SESSION_NEW_ORG, None)
    return ctx.render(
        "piattaforma.html",
        active="piattaforma",
        rows=rows,
        new_org=new_org,
        legal_form_options=[(f, f) for f in LEGAL_FORMS],
        features=FEATURES,
    )


@router.post("/piattaforma/nuova")
async def platform_new(ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    _require_super(ctx)
    form = await ctx.form()
    name = form_text(form, "name", 160) or ""
    slug = (form_text(form, "slug", 80) or slugify(name, "societa")).lower()
    features = {key: form_flag(form, f"feat_{key}") for key in FEATURES}
    legal_form = form_text(form, "legal_form", 20)
    if legal_form not in LEGAL_FORMS:
        legal_form = None
    email = form_text(form, "email", 160)
    if email and not mailer.valid_email(email):
        ctx.flash("L'email della società non è valida.", "bad")
        return ctx.redirect(f"{PREFIX}/piattaforma")
    try:
        org, user, temp = provision_organization(
            ctx.db,
            name=name,
            slug=slug,
            admin_login=form_text(form, "admin_login", 160) or "",
            admin_name=form_text(form, "admin_name", 160),
            legal_form=legal_form,
            email=email,
            features=features,
        )
    except ValueError as exc:
        ctx.db.rollback()
        ctx.flash(str(exc), "bad")
        return ctx.redirect(f"{PREFIX}/piattaforma")
    ctx.db.commit()
    ctx.audit("crea", "società", org.id, f"Creata la società {org.name} (slug {org.slug}), amministratore {user.login}")
    ctx.request.session[SESSION_NEW_ORG] = {
        "org": org.name, "login": user.login, "password": temp, "existing": temp is None,
    }
    ctx.flash(f"Società {org.name} creata.")
    return ctx.redirect(f"{PREFIX}/piattaforma")


@router.post("/piattaforma/{org_id}/stato")
async def platform_toggle(org_id: int, ctx: Ctx = Depends(get_ctx)):  # type: ignore[no-untyped-def]
    _require_super(ctx)
    await ctx.form()
    org = ctx.db.get(Organization, org_id)
    if org is None:
        raise not_found("Società")
    if org.id == 1 or org.id == ctx.org.id:
        ctx.flash("Questa società non può essere disattivata (è la n. 1 o è quella in uso).", "bad")
        return ctx.redirect(f"{PREFIX}/piattaforma")
    org.is_active = not org.is_active
    ctx.db.commit()
    invalidate_host_cache()
    ctx.audit("modifica", "società", org.id, f"{org.name}: {'attivata' if org.is_active else 'disattivata'}")
    ctx.flash(f"{org.name} ora è {'attiva' if org.is_active else 'disattivata'}.")
    return ctx.redirect(f"{PREFIX}/piattaforma")
