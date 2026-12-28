"""Infrastruttura comune delle pagine del gestionale.

Ogni rotta riceve un `Ctx` con `Depends(get_ctx)`:

    @router.get("/soci")
    def soci(ctx: Ctx = Depends(get_ctx)):
        ctx.require("soci.view")
        rows = ctx.db.query(Member).all()          # già filtrati sulla società attiva
        return ctx.render("soci_list.html", rows=rows, active="soci")

    @router.post("/soci/{member_id}")
    async def soci_save(member_id: int, ctx: Ctx = Depends(get_ctx)):
        ctx.require("soci.edit")
        form = await ctx.form()                    # verifica il token CSRF
        ...
        ctx.audit("modifica", "socio", member.id, "Dati anagrafici")
        ctx.flash("Socio salvato.")
        return ctx.redirect(f"/gestionale/soci/{member.id}")
"""
from __future__ import annotations

import csv
import io
import math
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Sequence
from urllib.parse import urlencode

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from sqlalchemy.orm import Query, Session

from ..database import SessionLocal
from . import security
from .models import AuditLog, Organization, OrgMembership, StaffUser
from .tenancy import SESSION_ORG_KEY, SKIP_TENANT_FILTER, set_current_org

BASE_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = BASE_DIR / "templates" / "gestionale"
PREFIX = "/gestionale"

SESSION_USER = "g_uid"
SESSION_ORG = "g_org"
SESSION_PWD = "g_pwf"
SESSION_FLASH = "g_flash"


class LoginRequired(Exception):
    def __init__(self, next_url: str = "") -> None:
        self.next_url = next_url


class GestionaleError(Exception):
    """Errore mostrato come pagina del gestionale (403, 404, 400…)."""

    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        self.message = message


def not_found(what: str = "Elemento") -> GestionaleError:
    return GestionaleError(404, f"{what} non trovato.")


# ---------------------------------------------------------------------------
# Formattazione e parsing (italiano)
# ---------------------------------------------------------------------------


def format_euro(cents: int | None, symbol: bool = True) -> str:
    if cents is None:
        return ""
    sign = "-" if cents < 0 else ""
    whole, rest = divmod(abs(int(cents)), 100)
    text = f"{whole:,}".replace(",", ".") + f",{rest:02d}"
    return f"{sign}{text}{' €' if symbol else ''}"


_EURO_CLEAN = re.compile(r"[€\s]|EUR", re.IGNORECASE)


def parse_euro(raw: object, *, allow_negative: bool = False, allow_zero: bool = True) -> int | None:
    """"1.234,50" / "1234.5" / "1.500" / "12" -> centesimi. Vuoto -> None. ValueError se non valido."""
    text = _EURO_CLEAN.sub("", str(raw or "")).strip()
    if not text:
        return None
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", text):
        text = text.replace(".", "")  # "1.500" = millecinquecento
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"Importo non valido: {raw}") from exc
    if not value.is_finite():
        raise ValueError(f"Importo non valido: {raw}")
    cents = int((value * 100).quantize(Decimal("1")))
    if abs(cents) > 100_000_000_00:
        raise ValueError("Importo troppo grande.")
    if cents < 0 and not allow_negative:
        raise ValueError("L'importo non può essere negativo.")
    if cents == 0 and not allow_zero:
        raise ValueError("L'importo deve essere maggiore di zero.")
    return cents


def format_date(value: object) -> str:
    if isinstance(value, datetime):
        return value.strftime("%d/%m/%Y")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    return ""


def format_datetime(value: object) -> str:
    if isinstance(value, datetime):
        from .giornata_service import to_rome  # le date del database sono in UTC: qui ora italiana

        value = to_rome(value) or value
        return value.strftime("%d/%m/%Y %H:%M")
    return format_date(value)


def parse_date(raw: object) -> date | None:
    """"2026-12-31" o "31/12/2026" -> date. Vuoto -> None. ValueError se non valido."""
    text = str(raw or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y"):
        try:
            parsed = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        if not 1900 <= parsed.year <= 2200:
            break
        return parsed
    raise ValueError(f"Data non valida: {raw}")


def parse_int(raw: object, *, minimum: int | None = None, maximum: int | None = None) -> int | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        value = int(text)
    except ValueError as exc:
        raise ValueError(f"Numero non valido: {raw}") from exc
    if minimum is not None and value < minimum:
        raise ValueError(f"Il valore deve essere almeno {minimum}.")
    if maximum is not None and value > maximum:
        raise ValueError(f"Il valore non può superare {maximum}.")
    return value


def form_text(form: Any, name: str, max_len: int = 255) -> str | None:
    value = str(form.get(name) or "").strip()
    return value[:max_len] or None


def form_flag(form: Any, name: str) -> bool:
    return str(form.get(name) or "").lower() in {"1", "on", "true", "yes", "si", "sì"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def slugify(value: str, fallback: str = "voce", max_len: int = 150) -> str:
    ascii_value = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_value.lower()).strip("-")
    return slug[:max_len].strip("-") or fallback


def unique_slug(db: Session, model: type, base: str, exclude_id: int | None = None) -> str:
    """Slug libero su TUTTE le società (le colonne slug sono uniche a livello di tabella)."""
    slug, counter = base, 1
    while True:
        query = db.query(model.id).filter(model.slug == slug).execution_options(
            **{SKIP_TENANT_FILTER: True}
        )
        if exclude_id:
            query = query.filter(model.id != exclude_id)
        if query.first() is None:
            return slug
        counter += 1
        slug = f"{base}-{counter}"


# ---------------------------------------------------------------------------
# CSV (separatore ";" e BOM: si apre bene in Excel italiano)
# ---------------------------------------------------------------------------

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(value: object) -> object:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "sì" if value else "no"
    if isinstance(value, (datetime, date)):
        return format_date(value) if not isinstance(value, datetime) else format_datetime(value)
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value  # niente formule eseguite da Excel
    return value


def csv_response(filename: str, header: Sequence[str], rows: Iterable[Sequence[object]]) -> Response:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_csv_cell(v) for v in row])
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", filename)
    return Response(
        content="﻿" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )


def read_csv_upload(data: bytes) -> list[dict[str, str]]:
    """CSV caricato (Excel, Google Sheets…): separatore e codifica rilevati da soli."""
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    first_line = text.splitlines()[0] if text.strip() else ""
    delimiter = max((";", ",", "\t"), key=first_line.count)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    rows = []
    for raw in reader:
        rows.append(
            {
                (key or "").strip().lower(): (value or "").strip()
                for key, value in raw.items()
                if key is not None
            }
        )
    return rows


# ---------------------------------------------------------------------------
# Paginazione
# ---------------------------------------------------------------------------


@dataclass
class Page:
    items: list
    page: int
    per_page: int
    total: int
    base_params: dict[str, str] = field(default_factory=dict)

    @property
    def pages(self) -> int:
        return max(1, math.ceil(self.total / self.per_page)) if self.per_page else 1

    @property
    def has_prev(self) -> bool:
        return self.page > 1

    @property
    def has_next(self) -> bool:
        return self.page < self.pages

    def url(self, page: int) -> str:
        params = {k: v for k, v in self.base_params.items() if v not in (None, "")}
        params["page"] = str(page)
        return "?" + urlencode(params)


def paginate(query: Query, request: Request, per_page: int = 50) -> Page:
    try:
        page = max(1, int(request.query_params.get("page", "1")))
    except ValueError:
        page = 1
    total = query.order_by(None).count()
    items = query.limit(per_page).offset((page - 1) * per_page).all()
    params = {k: v for k, v in request.query_params.items() if k != "page"}
    return Page(items=items, page=page, per_page=per_page, total=total, base_params=params)


# ---------------------------------------------------------------------------
# Template
# ---------------------------------------------------------------------------

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.filters["euro"] = format_euro
templates.env.filters["data"] = format_date
templates.env.filters["dataora"] = format_datetime
templates.env.globals["PREFIX"] = PREFIX
templates.env.globals["ROLES"] = security.ROLES


@dataclass
class NavItem:
    key: str
    label: str
    href: str
    icon: str
    permission: str
    feature: str | None = None
    superadmin: bool = False


@dataclass
class NavGroup:
    label: str
    items: list[NavItem]


# icone: nomi dei simboli SVG in templates/gestionale/_icons.html
NAV: list[NavGroup] = [
    NavGroup("", [NavItem("dashboard", "Cruscotto", f"{PREFIX}/", "home", "dashboard.view")]),
    NavGroup(
        "Associazione",
        [
            NavItem("soci", "Soci", f"{PREFIX}/soci", "users", "soci.view"),
            NavItem("certificati", "Certificati medici", f"{PREFIX}/certificati", "heart", "soci.view"),
            NavItem("libro-soci", "Libro soci", f"{PREFIX}/libro-soci", "book", "soci.view"),
            NavItem("acsi", "Tesseramento ACSI", f"{PREFIX}/tesseramento-acsi", "id", "soci.edit", feature="acsi"),
        ],
    ),
    NavGroup(
        "Attività",
        [
            NavItem("eventi", "Eventi e iscrizioni", f"{PREFIX}/eventi", "flag", "eventi.view"),
            NavItem("uscite", "Uscite soci", f"{PREFIX}/uscite", "bike", "eventi.view"),
            NavItem("giornata", "Postazioni", f"{PREFIX}/giornata", "flag", "giornata.operate"),
        ],
    ),
    NavGroup(
        "Amministrazione",
        [
            NavItem("prima-nota", "Prima nota", f"{PREFIX}/contabilita", "wallet", "contabilita.view"),
            NavItem("rendiconto", "Rendiconto", f"{PREFIX}/contabilita/rendiconto", "chart", "contabilita.view"),
            NavItem("comunicazioni", "Comunicazioni", f"{PREFIX}/comunicazioni", "mail", "comunicazioni.view"),
        ],
    ),
    NavGroup(
        "Sito",
        [
            NavItem("sito", "Pagine e testi", f"{PREFIX}/sito", "globe", "contenuti.edit", feature="sito"),
            NavItem("foto", "Foto", f"{PREFIX}/foto", "image", "contenuti.edit", feature="sito"),
            NavItem("blog", "Blog", f"{PREFIX}/blog", "pen", "contenuti.edit", feature="sito"),
            NavItem("merch", "Merch", f"{PREFIX}/merch", "bag", "contenuti.edit", feature="sito"),
        ],
    ),
    NavGroup(
        "Impostazioni",
        [
            NavItem("societa", "Dati società", f"{PREFIX}/impostazioni", "building", "impostazioni.edit"),
            NavItem("utenti", "Utenti e ruoli", f"{PREFIX}/impostazioni/utenti", "key", "utenti.manage"),
            NavItem("registro", "Registro attività", f"{PREFIX}/impostazioni/registro", "list", "registro.view"),
            NavItem("piattaforma", "Società (piattaforma)", f"{PREFIX}/piattaforma", "globe", "dashboard.view", superadmin=True),
        ],
    ),
]


@dataclass
class Ctx:
    request: Request
    db: Session
    user: StaffUser
    org: Organization
    role: str | None
    orgs: list[Organization]

    # --- permessi -----------------------------------------------------------
    def can(self, permission: str) -> bool:
        return security.role_can(self.role, permission, self.user.is_superadmin)

    def require(self, permission: str) -> None:
        if not self.can(permission):
            raise GestionaleError(403, "Il tuo ruolo non permette questa operazione.")

    def require_feature(self, feature: str) -> None:
        if not self.org.feature(feature):
            raise GestionaleError(404, "Funzione non attiva per questa società.")

    @property
    def role_label(self) -> str:
        if self.user.is_superadmin and not self.role:
            return "Superadmin"
        return security.ROLES.get(self.role or "", self.role or "")

    # --- form con CSRF -------------------------------------------------------
    async def form(self, max_files: int = 20, max_fields: int = 2000):  # type: ignore[no-untyped-def]
        form = await self.request.form(max_files=max_files, max_fields=max_fields)
        token = form.get(security.CSRF_FIELD) or self.request.headers.get("x-csrf-token")
        if not security.csrf_valid(self.request.session, token):
            raise GestionaleError(
                400, "Sessione scaduta o modulo non valido: ricarica la pagina e riprova."
            )
        return form

    # --- messaggi ------------------------------------------------------------
    def flash(self, message: str, kind: str = "ok") -> None:
        """kind: ok | bad | warn | info"""
        messages = list(self.request.session.get(SESSION_FLASH) or [])
        messages.append({"kind": kind, "text": message})
        self.request.session[SESSION_FLASH] = messages[-6:]

    # --- risposte ------------------------------------------------------------
    def nav(self) -> list[NavGroup]:
        groups = []
        for group in NAV:
            items = [
                item
                for item in group.items
                if self.can(item.permission)
                and (not item.feature or self.org.feature(item.feature))
                and (not item.superadmin or self.user.is_superadmin)
            ]
            if items:
                groups.append(NavGroup(group.label, items))
        return groups

    def render(self, template: str, status_code: int = 200, **context: Any) -> HTMLResponse:
        flashes = self.request.session.pop(SESSION_FLASH, None) or []
        base = {
            "request": self.request,
            "ctx": self,
            "user": self.user,
            "org": self.org,
            "orgs": self.orgs,
            "nav": self.nav(),
            "flashes": flashes,
            "csrf_token": security.csrf_token(self.request.session),
            "today": date.today(),
        }
        base.update(context)
        return templates.TemplateResponse(self.request, template, base, status_code=status_code)

    def redirect(self, url: str) -> RedirectResponse:
        return RedirectResponse(url, status_code=303)

    # --- registro attività -----------------------------------------------------
    def audit(
        self, action: str, entity: str, entity_id: int | None = None, summary: str = ""
    ) -> None:
        """Aggiunge una riga al registro e fa commit (insieme alle modifiche in sospeso)."""
        client = self.request.client.host if self.request.client else None
        self.db.add(
            AuditLog(
                organization_id=self.org.id,
                user_id=self.user.id,
                user_label=self.user.label,
                action=action[:40],
                entity=entity[:60],
                entity_id=entity_id,
                summary=(summary or "")[:2000] or None,
                ip=client,
            )
        )
        self.db.commit()


def csrf_input(token: str) -> Markup:
    return Markup(f'<input type="hidden" name="{security.CSRF_FIELD}" value="{token}">')


templates.env.globals["csrf_input"] = csrf_input


def _allowed_orgs(db: Session, user: StaffUser) -> tuple[list[Organization], dict[int, str]]:
    if user.is_superadmin:
        orgs = db.query(Organization).order_by(Organization.id).all()
        roles = {m.organization_id: m.role for m in user.memberships}
        return orgs, roles
    roles = {}
    orgs = []
    for membership in sorted(user.memberships, key=lambda m: m.organization_id):
        if membership.organization and membership.organization.is_active:
            orgs.append(membership.organization)
            roles[membership.organization_id] = membership.role
    return orgs, roles


def public_base(ctx: Ctx) -> str:
    """Indirizzo pubblico del sito della società (per i link mandati agli iscritti)."""
    if ctx.org.feature("sito") and ctx.org.host_list:
        return f"https://{ctx.org.host_list[0]}"
    return str(ctx.request.base_url).rstrip("/")


async def get_ctx(request: Request):  # type: ignore[no-untyped-def]
    """Dipendenza: utente loggato + società attiva + sessione DB filtrata su quella società."""
    user_id = request.session.get(SESSION_USER)
    if not user_id:
        raise LoginRequired(request.url.path)
    db = SessionLocal()
    try:
        user = db.get(StaffUser, user_id)
        if (
            user is None
            or not user.is_active
            or request.session.get(SESSION_PWD) != security.password_fingerprint(user.password_hash)
        ):
            for key in (SESSION_USER, SESSION_ORG, SESSION_PWD):
                request.session.pop(key, None)
            raise LoginRequired(request.url.path)
        orgs, roles = _allowed_orgs(db, user)
        if not orgs:
            raise GestionaleError(403, "Il tuo utente non è collegato a nessuna società attiva.")
        wanted = request.session.get(SESSION_ORG)
        org = next((o for o in orgs if o.id == wanted), orgs[0])
        request.session[SESSION_ORG] = org.id
        db.info[SESSION_ORG_KEY] = org.id
        set_current_org(org.id)  # anche per helper che aprono una loro sessione
        ctx = Ctx(request=request, db=db, user=user, org=org, role=roles.get(org.id), orgs=orgs)
        if user.must_change_password and request.url.path not in (
            f"{PREFIX}/profilo",
            f"{PREFIX}/logout",
        ):
            ctx.flash("Scegli una password personale prima di continuare.", "warn")
            raise RedirectTo(f"{PREFIX}/profilo")
        yield ctx
    finally:
        db.close()


class RedirectTo(Exception):
    """Sollevabile ovunque in una rotta: risponde con un redirect 303."""

    def __init__(self, url: str) -> None:
        self.url = url


def login_user(request: Request, user: StaffUser) -> None:
    request.session.pop("admin_authenticated", None)  # accesso a /admin (sqladmin)
    for key in list(request.session.keys()):
        if key.startswith("g_"):
            request.session.pop(key, None)
    request.session[SESSION_USER] = user.id
    request.session[SESSION_PWD] = security.password_fingerprint(user.password_hash)


def logout_user(request: Request) -> None:
    request.session.pop("admin_authenticated", None)  # esce anche da /admin
    for key in list(request.session.keys()):
        if key.startswith("g_"):
            request.session.pop(key, None)


def safe_next(url: str | None) -> str:
    url = (url or "").strip()
    if url.startswith(PREFIX) and not url.startswith("//") and "\\" not in url:
        return url
    return f"{PREFIX}/"


def membership_role(db: Session, user_id: int, org_id: int) -> str | None:
    row = (
        db.query(OrgMembership)
        .filter(OrgMembership.user_id == user_id, OrgMembership.organization_id == org_id)
        .first()
    )
    return row.role if row else None
