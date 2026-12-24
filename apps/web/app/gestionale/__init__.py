"""Gestionale multi-società (/gestionale).

- `setup_gestionale(app)`: middleware società, rotte, gestori errori.
- `ensure_gestionale_schema()`: tabelle e colonne nuove, società n. 1, primo superadmin.
"""
from __future__ import annotations

import importlib
import logging
import pkgutil

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import inspect, text

from ..config import settings
from ..database import DEFAULT_ORG_ID, Base, SessionLocal, engine
from . import security
from .core import PREFIX, GestionaleError, LoginRequired, RedirectTo, templates
from .models import Organization, OrgMembership, StaffUser
from .tenancy import TenantMiddleware, install_tenant_filters

logger = logging.getLogger(__name__)

# Tabelle esistenti che diventano "per società".
TENANT_TABLES = [
    "members",
    "member_documents",
    "membership_payments",
    "events",
    "event_registrations",
    "event_waitlist_entries",
    "merch_items",
    "photo_albums",
    "photos",
    "blog_posts",
    "member_rides",
]

# Colonne nuove su tabelle esistenti (SQLite: niente Alembic, ALTER all'avvio).
EXTRA_COLUMNS: dict[str, dict[str, str]] = {
    "members": {
        "member_number": "INTEGER",
        "admitted_at": "DATE",
        "ended_at": "DATE",
        "season_year": "INTEGER",
        "card_number": "VARCHAR(60)",
        "card_expiry": "DATE",
        "internal_notes": "TEXT",
        "privacy_consent_at": "DATETIME",
    },
    "event_registrations": {
        "bib_number": "VARCHAR(20)",
        "checked_in_at": "DATETIME",
        "admin_notes": "TEXT",
        "pass_token": "VARCHAR(40)",
        "paid_amount_cents": "INTEGER",
        "payment_claim": "VARCHAR(20)",
        "payment_requested_at": "DATETIME",
        "logistics_sent_at": "DATETIME",
        "strava_url": "VARCHAR(255)",
    },
    "events": {
        "food_online_open": "BOOLEAN NOT NULL DEFAULT 0",
        "food_note": "TEXT",
        "meeting_time": "VARCHAR(5)",
        "meeting_point": "VARCHAR(200)",
        "meeting_coords": "VARCHAR(60)",
        "program_text": "TEXT",
        "bring_text": "TEXT",
        "contact_name": "VARCHAR(120)",
        "contact_phone": "VARCHAR(40)",
        "whatsapp_url": "VARCHAR(255)",
        "payment_mode": "VARCHAR(10) NOT NULL DEFAULT 'online'",
        "payments_open": "BOOLEAN NOT NULL DEFAULT 0",
        "payment_deadline": "DATE",
        "pay_methods": "VARCHAR(120)",
        "self_checkin": "BOOLEAN NOT NULL DEFAULT 0",
        "results_public": "BOOLEAN NOT NULL DEFAULT 0",
        "participant_photos": "BOOLEAN NOT NULL DEFAULT 0",
    },
    "station_marks": {
        "source": "VARCHAR(10)",
        "distance_m": "INTEGER",
    },
    "organizations": {
        "pay_paypal": "VARCHAR(255)",
        "pay_satispay": "VARCHAR(255)",
    },
}

_ROUTE_MODULES = [
    "routes_core",
    "routes_soci",
    "routes_eventi_facili",  # evento rapido, info e foto, pagamenti (prima di routes_eventi)
    "routes_lista",  # lista staff da telefono: passaggi, incassi, iscrizioni al volo
    "routes_eventi",
    "routes_contabilita",
    "routes_comunicazioni",
    "routes_contenuti",
    "routes_sito",  # sito pubblico: home, pagine, menu, contatti, tesseramento
    "routes_impostazioni",
    "routes_giornata",  # giornata evento: configurazione (opzioni, postazioni, prodotti)
    "routes_giornata_live",  # giornata evento: scanner, consegne, cassa, cruscotto
]


def _import_area_models() -> None:
    """Importa models.py e ogni models_<area>.py del package (servono a create_all)."""
    for info in pkgutil.iter_modules(__path__):
        if info.name == "models" or info.name.startswith("models_"):
            importlib.import_module(f"{__name__}.{info.name}")


def backup_sqlite_before_upgrade() -> str | None:
    """Copia del DB SQLite prima del primo avvio col gestionale (schema che cambia).

    Scatta solo se il DB esiste, ha già tabelle e non ha ancora `organizations`.
    La copia resta accanto al DB (es. /data/amaro.db.pre-gestionale-<data>.bak).
    Se la copia non riesce si registra l'errore e si prosegue: le modifiche allo
    schema aggiungono solo tabelle e colonne, non cancellano dati.
    """
    import os
    import shutil
    import sqlite3
    from datetime import datetime

    if engine.dialect.name != "sqlite":
        return None
    db_path = engine.url.database
    if not db_path or db_path == ":memory:" or not os.path.isfile(db_path):
        return None
    try:
        tables = set(inspect(engine).get_table_names())
        if not tables or "organizations" in tables:
            return None
        size = os.path.getsize(db_path)
        folder = os.path.dirname(os.path.abspath(db_path))
        free = shutil.disk_usage(folder).free
        if free < size * 2 + 20 * 1024 * 1024:
            logger.error(
                "Backup pre-gestionale NON fatto: spazio libero %s byte, DB %s byte.", free, size
            )
            return None
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = f"{db_path}.pre-gestionale-{stamp}.bak"
        src = sqlite3.connect(db_path)
        try:
            dst = sqlite3.connect(target)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        logger.warning("Backup pre-gestionale del database: %s", target)
        return target
    except Exception:  # noqa: BLE001 - il backup non deve bloccare l'avvio
        logger.exception("Backup pre-gestionale NON riuscito.")
        return None


def ensure_gestionale_schema() -> None:
    _import_area_models()
    Base.metadata.create_all(bind=engine)
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table in TENANT_TABLES:
            if table not in tables:
                continue
            columns = {c["name"] for c in inspector.get_columns(table)}
            if "organization_id" not in columns:
                conn.execute(
                    text(
                        f"ALTER TABLE {table} ADD COLUMN organization_id INTEGER "
                        f"NOT NULL DEFAULT {DEFAULT_ORG_ID}"
                    )
                )
            conn.execute(
                text(
                    f"CREATE INDEX IF NOT EXISTS ix_{table}_organization_id "
                    f"ON {table} (organization_id)"
                )
            )
        for table, extra in EXTRA_COLUMNS.items():
            if table not in tables:
                continue
            columns = {c["name"] for c in inspector.get_columns(table)}
            for column, ddl in extra.items():
                if column not in columns:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
        if "members" in tables:
            # anno sociale dei soci già presenti = anno di iscrizione
            conn.execute(
                text(
                    "UPDATE members SET season_year = CAST(strftime('%Y', created_at) AS INTEGER) "
                    "WHERE season_year IS NULL AND created_at IS NOT NULL"
                )
                if engine.dialect.name == "sqlite"
                else text(
                    "UPDATE members SET season_year = EXTRACT(YEAR FROM created_at) "
                    "WHERE season_year IS NULL AND created_at IS NOT NULL"
                )
            )
    _bootstrap_data()


def _bootstrap_data() -> None:
    with SessionLocal() as session:
        org = session.get(Organization, DEFAULT_ORG_ID)
        if org is None:
            org = Organization(
                id=DEFAULT_ORG_ID,
                slug="amaro",
                name="Amaro",
                legal_name="Amaro Sport e Cultura ASD",
                legal_form="ASD",
                email="amaro.bici@gmail.com",
                website="https://amarobici.it",
                primary_color="#4b0d36",
                sports="Ciclismo, Atletica",
                affiliation_body="ACSI",
                membership_fee_cents=settings.membership_fee_eur * 100,
                hostnames="amarobici.it\nwww.amarobici.it",
                is_active=True,
            )
            org.set_features({"acsi": True, "sito": True, "m4g": True, "lupo": True})
            session.add(org)
            session.commit()
        username = (settings.admin_username or "").strip().lower()
        if username and settings.admin_password:
            user = session.query(StaffUser).filter(StaffUser.login == username).first()
            if user is None:
                user = StaffUser(
                    login=username,
                    email=username if "@" in username else None,
                    full_name="Amministratore",
                    password_hash=security.hash_password(settings.admin_password),
                    is_superadmin=True,
                )
                session.add(user)
                session.flush()
                session.add(
                    OrgMembership(user_id=user.id, organization_id=DEFAULT_ORG_ID, role="admin")
                )
                session.commit()
                logger.info("Gestionale: creato il superadmin %s da ADMIN_USERNAME.", username)


def _render_error(request: Request, status_code: int, message: str) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "errore.html",
        {"request": request, "status_code": status_code, "message": message},
        status_code=status_code,
    )


def setup_gestionale(app: FastAPI) -> None:
    install_tenant_filters()
    app.add_middleware(TenantMiddleware)

    @app.exception_handler(LoginRequired)
    async def _login_required(request: Request, exc: LoginRequired):  # type: ignore[no-untyped-def]
        target = f"{PREFIX}/login"
        if exc.next_url and exc.next_url not in (PREFIX, f"{PREFIX}/"):
            from urllib.parse import quote

            target += f"?next={quote(exc.next_url)}"
        return RedirectResponse(target, status_code=303)

    @app.exception_handler(RedirectTo)
    async def _redirect_to(request: Request, exc: RedirectTo):  # type: ignore[no-untyped-def]
        return RedirectResponse(exc.url, status_code=303)

    @app.exception_handler(GestionaleError)
    async def _gestionale_error(request: Request, exc: GestionaleError):  # type: ignore[no-untyped-def]
        return _render_error(request, exc.status_code, exc.message)

    for name in _ROUTE_MODULES:
        try:
            module = importlib.import_module(f"{__name__}.{name}")
        except ModuleNotFoundError as exc:
            if exc.name == f"{__name__}.{name}":
                continue  # area non ancora presente
            raise
        app.include_router(module.router)


__all__ = ["setup_gestionale", "ensure_gestionale_schema", "backup_sqlite_before_upgrade"]
