"""Base per i test del gestionale: una società di prova nuova per ogni classe di test.

Il filtro per società isola i dati: la società di prova parte vuota anche se il DB di
sviluppo contiene dati veri. A fine classe tutte le sue righe vengono cancellate.

    class SociTests(GestionaleTestCase):
        def test_lista(self):
            self.login("segreteria")
            r = self.client.get("/gestionale/soci")
            r = self.post("/gestionale/soci/nuovo", {"first_name": "Ada", ...})
            with self.db() as db:            # sessione filtrata sulla società di prova
                ...
"""
from __future__ import annotations

import os
import re
import unittest
from uuid import uuid4

import _no_real_email  # noqa: F401  (prima di app.*)

os.environ.setdefault("NEXI_ENDPOINT", "https://example.test/nexi")
os.environ.setdefault("NEXI_SUCCESS_URL", "https://example.test/success")
os.environ.setdefault("NEXI_FAILURE_URL", "https://example.test/failure")
os.environ.setdefault("SESSION_SECRET", "test-gestionale-secret")
os.environ.setdefault("M4G_SITE_PASSWORD", "test-m4g-password")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import main  # noqa: E402
from app.database import SessionLocal, TenantMixin, engine  # noqa: E402
from app.gestionale import ensure_gestionale_schema, security  # noqa: E402
from app.gestionale.models import Organization, OrgMembership, StaffUser  # noqa: E402
from app.gestionale.tenancy import scoped_session  # noqa: E402

security.PBKDF2_ITERATIONS = 1_000  # login veloci nei test

PASSWORD = "Password-Prova-123"
_CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
_CSRF_FIELD_RE = re.compile(r'name="_csrf" value="([^"]+)"')


def tenant_tables() -> list[str]:
    tables = []
    for mapper in TenantMixin.__subclasses__():
        table = getattr(mapper, "__table__", None)
        if table is not None:
            tables.append(table.name)
    # sottoclassi indirette (modelli di area)
    from app.database import Base

    for mapper in Base.registry.mappers:
        cls = mapper.class_
        if issubclass(cls, TenantMixin) and cls.__table__.name not in tables:
            tables.append(cls.__table__.name)
    return tables


def purge_org(org_id: int) -> None:
    """Cancella ogni riga della società (tabelle figlie prima)."""
    with engine.begin() as conn:
        if engine.dialect.name == "sqlite":
            conn.execute(text("PRAGMA foreign_keys=OFF"))
        for table in tenant_tables():
            conn.execute(text(f"DELETE FROM {table} WHERE organization_id = :o"), {"o": org_id})
        conn.execute(text("DELETE FROM staff_memberships WHERE organization_id = :o"), {"o": org_id})
        conn.execute(text("DELETE FROM organizations WHERE id = :o"), {"o": org_id})


def purge_leftovers() -> None:
    """Società di prova rimaste da esecuzioni interrotte."""
    with SessionLocal() as db:
        ids = [o.id for o in db.query(Organization).filter(Organization.slug.like("test-%")).all()]
        users = [u.id for u in db.query(StaffUser).filter(StaffUser.login.like("%@test.gestionale")).all()]
    for org_id in ids:
        purge_org(org_id)
    if users:
        with engine.begin() as conn:
            for uid in users:
                conn.execute(text("DELETE FROM staff_memberships WHERE user_id = :u"), {"u": uid})
                conn.execute(text("DELETE FROM staff_users WHERE id = :u"), {"u": uid})


class GestionaleTestCase(unittest.TestCase):
    """Crea una società di prova con un utente per ruolo."""

    roles: tuple[str, ...] = ("admin", "segreteria", "tesoreria", "tecnico", "lettura")
    features: dict[str, bool] = {"acsi": False, "sito": True, "m4g": False, "lupo": False}
    org_id: int
    tag: str

    @classmethod
    def setUpClass(cls) -> None:
        ensure_gestionale_schema()
        purge_leftovers()
        cls.tag = uuid4().hex[:8]
        with SessionLocal() as db:
            org = Organization(
                slug=f"test-{cls.tag}",
                name=f"Società Prova {cls.tag}",
                legal_name=f"Società Prova {cls.tag} ASD",
                email="segreteria@example.test",
            )
            org.set_features(cls.features)
            db.add(org)
            db.flush()
            cls.org_id = org.id
            cls.user_ids: dict[str, int] = {}
            for role in cls.roles:
                user = StaffUser(
                    login=cls.login_for(role),
                    email=cls.login_for(role),
                    full_name=f"Utente {role.capitalize()}",
                    password_hash=security.hash_password(PASSWORD),
                )
                db.add(user)
                db.flush()
                db.add(OrgMembership(user_id=user.id, organization_id=org.id, role=role))
                cls.user_ids[role] = user.id
            db.commit()

    @classmethod
    def tearDownClass(cls) -> None:
        purge_org(cls.org_id)
        with engine.begin() as conn:
            for uid in cls.user_ids.values():
                conn.execute(text("DELETE FROM staff_memberships WHERE user_id = :u"), {"u": uid})
                conn.execute(text("DELETE FROM staff_users WHERE id = :u"), {"u": uid})

    @classmethod
    def login_for(cls, role: str) -> str:
        return f"{role}-{cls.tag}@test.gestionale"

    def setUp(self) -> None:
        security._FAILED.clear()
        self.client = TestClient(main.app)
        self._csrf: str | None = None

    # --- helper --------------------------------------------------------------
    def login(self, role: str = "admin") -> None:
        page = self.client.get("/gestionale/login")
        token = _CSRF_FIELD_RE.search(page.text).group(1)
        response = self.client.post(
            "/gestionale/login",
            data={"login": self.login_for(role), "password": PASSWORD, "_csrf": token},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 303, response.text[:500])
        self._csrf = None  # il login rigenera il token CSRF

    def csrf(self) -> str:
        if not self._csrf:
            page = self.client.get("/gestionale/profilo")
            self._csrf = _CSRF_RE.search(page.text).group(1)
        return self._csrf

    def post(self, url: str, data: dict | list | None = None, files=None, follow_redirects: bool = False, **kwargs):  # type: ignore[no-untyped-def]
        if isinstance(data, list):
            payload = list(data) + [("_csrf", self.csrf())]
        else:
            payload = dict(data or {})
            payload["_csrf"] = self.csrf()
        return self.client.post(url, data=payload, files=files, follow_redirects=follow_redirects, **kwargs)

    def db(self):  # type: ignore[no-untyped-def]
        """Sessione filtrata sulla società di prova (usare con `with`)."""
        return scoped_session(self.org_id)

    def assertOk(self, response, contains: str | None = None) -> None:  # type: ignore[no-untyped-def]
        self.assertEqual(response.status_code, 200, response.text[:800])
        if contains:
            self.assertIn(contains, response.text)

    def assertRedirect(self, response, startswith: str | None = None) -> None:  # type: ignore[no-untyped-def]
        self.assertEqual(response.status_code, 303, response.text[:800])
        if startswith:
            self.assertTrue(
                response.headers["location"].startswith(startswith),
                response.headers["location"],
            )
