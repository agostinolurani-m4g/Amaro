"""Isolamento dei dati tra società.

Ogni modello con `TenantMixin` (soci, eventi, iscrizioni, foto, movimenti…) appartiene a
una società. Qui due agganci SQLAlchemy globali:

- ogni SELECT ORM riceve `WHERE organization_id = <società attiva>` (anche join e lazy load);
- ogni nuova riga riceve la società attiva al flush.

La società attiva si legge, in ordine, da `session.info["org_id"]` (sessioni del
gestionale) e dal contextvar impostato da `TenantMiddleware` (sito pubblico: società del
dominio, di default la n. 1). Senza nessuna delle due (script, thread in background) le
query NON sono filtrate: chi lavora fuori da una richiesta deve filtrare da sé.

Per una query volutamente trasversale (es. pagina piattaforma del superadmin, controllo di
slug unici globali): `.execution_options(skip_tenant_filter=True)`.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

from sqlalchemy import event
from sqlalchemy.orm import Session, with_loader_criteria

from ..database import DEFAULT_ORG_ID, SessionLocal, TenantMixin

SKIP_TENANT_FILTER = "skip_tenant_filter"
SESSION_ORG_KEY = "org_id"

_current_org: ContextVar[int | None] = ContextVar("gestionale_current_org", default=None)
_installed = False


def current_org_id(session: Session | None = None) -> int | None:
    if session is not None and SESSION_ORG_KEY in session.info:
        return session.info[SESSION_ORG_KEY]
    return _current_org.get()


def set_current_org(org_id: int | None) -> None:
    """Imposta la società attiva per il resto della richiesta (il middleware la ripristina)."""
    _current_org.set(org_id)


@contextmanager
def tenant_context(org_id: int | None) -> Iterator[None]:
    """Esegue un blocco (script, test, job) come se fosse dentro la società `org_id`."""
    token = _current_org.set(org_id)
    try:
        yield
    finally:
        _current_org.reset(token)


def scoped_session(org_id: int) -> Session:
    """Sessione legata a una società, indipendente dal contesto della richiesta."""
    session = SessionLocal()
    session.info[SESSION_ORG_KEY] = org_id
    return session


def install_tenant_filters() -> None:
    """Registra gli agganci globali (idempotente)."""
    global _installed
    if _installed:
        return
    _installed = True

    @event.listens_for(Session, "do_orm_execute")
    def _filter_by_org(state) -> None:  # type: ignore[no-untyped-def]
        # SELECT, ma anche UPDATE/DELETE in blocco (query(...).delete()): senza filtro
        # cancellerebbero le righe di tutte le società.
        if not (state.is_select or state.is_update or state.is_delete):
            return
        if state.is_column_load or state.is_relationship_load:
            return
        if state.execution_options.get(SKIP_TENANT_FILTER):
            return
        org_id = current_org_id(state.session)
        if org_id is None:
            return
        state.statement = state.statement.options(
            with_loader_criteria(
                TenantMixin,
                lambda cls: cls.organization_id == org_id,
                include_aliases=True,
            )
        )

    @event.listens_for(Session, "before_flush")
    def _assign_org(session: Session, flush_context, instances) -> None:  # type: ignore[no-untyped-def]
        org_id = current_org_id(session)
        for obj in session.new:
            if isinstance(obj, TenantMixin) and getattr(obj, "organization_id", None) is None:
                obj.organization_id = org_id if org_id is not None else DEFAULT_ORG_ID


# ---------------------------------------------------------------------------
# Sito pubblico: società in base al dominio
# ---------------------------------------------------------------------------

_HOST_CACHE: dict[str, int] = {}
# -inf e non 0: l'orologio monotonic parte da zero quando si accende la macchina
_HOST_CACHE_AT = float("-inf")
_HOST_CACHE_TTL = 60.0


def invalidate_host_cache() -> None:
    global _HOST_CACHE_AT
    _HOST_CACHE_AT = float("-inf")


def org_for_host(host: str | None) -> int:
    global _HOST_CACHE, _HOST_CACHE_AT
    now = time.monotonic()
    if now - _HOST_CACHE_AT > _HOST_CACHE_TTL:
        from .models import Organization

        mapping: dict[str, int] = {}
        try:
            with SessionLocal() as session:
                for org in session.query(Organization).filter(Organization.is_active.is_(True)):
                    for name in org.host_list:
                        mapping[name] = org.id
        except Exception:  # tabella non ancora creata (primo avvio)
            mapping = {}
        _HOST_CACHE, _HOST_CACHE_AT = mapping, now
    name = (host or "").split(":")[0].strip().lower()
    return _HOST_CACHE.get(name, DEFAULT_ORG_ID)


class TenantMiddleware:
    """ASGI: imposta la società attiva per ogni richiesta.

    - `/gestionale…`: parte senza società; la imposta la dipendenza di login.
    - tutto il resto (sito, API, /admin): società del dominio, di default la n. 1.
    """

    def __init__(self, app) -> None:  # type: ignore[no-untyped-def]
        self.app = app

    async def __call__(self, scope, receive, send) -> None:  # type: ignore[no-untyped-def]
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        if path == "/gestionale" or path.startswith("/gestionale/"):
            org_id: int | None = None
        else:
            host = ""
            for key, value in scope.get("headers") or []:
                if key == b"host":
                    host = value.decode("latin-1")
                    break
            org_id = org_for_host(host)
        token = _current_org.set(org_id)
        try:
            await self.app(scope, receive, send)
        finally:
            _current_org.reset(token)
