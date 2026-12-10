"""Gestionale: dati società, utenti e ruoli, registro attività, piattaforma, CLI."""
from __future__ import annotations

import io
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gestionale_helpers import PASSWORD, GestionaleTestCase, purge_org  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import content  # noqa: E402
from app.database import SessionLocal, engine  # noqa: E402
from app.gestionale import cli, security  # noqa: E402
from app.gestionale.models import AuditLog, Organization, OrgMembership, StaffUser  # noqa: E402

SECRET_RE = re.compile(r'class="secret">([^<]+)<')


def _get_user(login: str) -> StaffUser | None:
    with SessionLocal() as db:
        return db.query(StaffUser).filter(StaffUser.login == login).first()


def _org(org_id: int) -> Organization:
    with SessionLocal() as db:
        return db.get(Organization, org_id)


def _delete_users(like: str) -> None:
    with SessionLocal() as db:
        ids = [u.id for u in db.query(StaffUser).filter(StaffUser.login.like(like)).all()]
    with engine.begin() as conn:
        for uid in ids:
            conn.execute(text("DELETE FROM staff_memberships WHERE user_id = :u"), {"u": uid})
            conn.execute(text("DELETE FROM staff_users WHERE id = :u"), {"u": uid})


class ImpostazioniBase(GestionaleTestCase):
    extra_orgs: list[int]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.extra_orgs = []
        with SessionLocal() as db:
            user = StaffUser(
                login=cls.login_for("super"),
                email=cls.login_for("super"),
                full_name="Super Prova",
                password_hash=security.hash_password(PASSWORD),
                is_superadmin=True,
            )
            db.add(user)
            db.flush()
            db.add(OrgMembership(user_id=user.id, organization_id=cls.org_id, role="lettura"))
            db.commit()

    @classmethod
    def tearDownClass(cls) -> None:
        for org_id in cls.extra_orgs:
            purge_org(org_id)
        _delete_users(f"%-{cls.tag}@test.gestionale")
        super().tearDownClass()

    def login_super(self) -> None:
        self.login("super")
        self.post("/gestionale/societa-attiva", {"org_id": self.org_id})

    def email_for(self, name: str) -> str:
        return f"{name}-{self.tag}@test.gestionale"

    def membership_of(self, login: str) -> OrgMembership | None:
        user = _get_user(login)
        if user is None:
            return None
        with SessionLocal() as db:
            return (
                db.query(OrgMembership)
                .filter(OrgMembership.user_id == user.id, OrgMembership.organization_id == self.org_id)
                .first()
            )


class SettingsTests(ImpostazioniBase):
    def payload(self, **over):  # type: ignore[no-untyped-def]
        data = {
            "name": "Prova Sport",
            "legal_name": "Prova Sport ASD",
            "legal_form": "ASD",
            "city": "Sassari",
            "province": "ss",
            "email": "info@example.test",
            "iban": "IT60 X054 2811 1010 0000 0123 456",
            "fee": "25,50",
            "fiscal_year_start_month": "9",
            "primary_color": "#112233",
        }
        data.update(over)
        return data

    def test_roles_cannot_open(self) -> None:
        for role in ("segreteria", "tesoreria", "lettura"):
            self.login(role)
            self.assertEqual(self.client.get("/gestionale/impostazioni").status_code, 403)

    def test_save(self) -> None:
        self.login("admin")
        self.assertOk(self.client.get("/gestionale/impostazioni"), "Dati della società")
        r = self.post("/gestionale/impostazioni", self.payload())
        self.assertRedirect(r, "/gestionale/impostazioni")
        org = _org(self.org_id)
        self.assertEqual(org.name, "Prova Sport")
        self.assertEqual(org.province, "SS")
        self.assertEqual(org.iban, "IT60X0542811101000000123456")
        self.assertEqual(org.membership_fee_cents, 2550)
        self.assertEqual(org.fiscal_year_start_month, 9)
        self.assertEqual(org.primary_color, "#112233")
        with self.db() as db:
            log = db.query(AuditLog).filter(AuditLog.entity == "società").first()
        self.assertIsNotNone(log)
        self.assertIn("IBAN", log.summary)

    def test_invalid_color_and_iban(self) -> None:
        self.login("admin")
        r = self.post("/gestionale/impostazioni", self.payload(primary_color="rosso", iban="12345"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("#rrggbb", r.text)
        self.assertIn("IBAN", r.text)

    def test_superadmin_fields_ignored_for_admin(self) -> None:
        self.login("admin")
        before = _org(self.org_id)
        r = self.post(
            "/gestionale/impostazioni",
            self.payload(slug="hack-slug", hostnames="evil.example", feat_m4g="1", is_active=""),
        )
        self.assertRedirect(r)
        after = _org(self.org_id)
        self.assertEqual(after.slug, before.slug)
        self.assertEqual(after.hostnames, before.hostnames)
        self.assertFalse(after.feature("m4g"))
        self.assertTrue(after.is_active)

    def test_superadmin_can_edit_platform_fields(self) -> None:
        self.login_super()
        data = self.payload(slug=f"test-{self.tag}", hostnames="Prova.Example.test\nwww.prova.example.test",
                            feat_m4g="1", is_active="1")
        r = self.post("/gestionale/impostazioni", data)
        self.assertRedirect(r)
        self.addCleanup(self._reset_platform_fields)
        org = _org(self.org_id)
        self.assertEqual(org.host_list, ["prova.example.test", "www.prova.example.test"])
        self.assertTrue(org.feature("m4g"))
        self.assertFalse(org.feature("sito"))
        # non si può disattivare la società in uso
        r = self.post("/gestionale/impostazioni", {**data, "is_active": ""})
        self.assertEqual(r.status_code, 400)

    def _reset_platform_fields(self) -> None:
        with SessionLocal() as db:
            org = db.get(Organization, self.org_id)
            org.hostnames = None
            org.set_features(self.features)
            db.commit()

    def test_logo_upload_and_remove(self) -> None:
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (40, 40), (200, 30, 30)).save(buffer, "PNG")
        self.login("admin")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(content, "MEDIA_DIR", Path(tmp)):
            r = self.post("/gestionale/impostazioni", self.payload(),
                          files={"logo": ("logo.png", buffer.getvalue(), "image/png")})
            self.assertRedirect(r)
            url = _org(self.org_id).logo_url
            self.assertTrue(url.startswith("/media/"))
            self.assertTrue((Path(tmp) / url[len("/media/"):]).exists())
            self.assertIn(url, self.client.get("/gestionale/impostazioni").text)
            # file non immagine
            r = self.post("/gestionale/impostazioni", self.payload(),
                          files={"logo": ("x.png", b"non sono un'immagine", "image/png")})
            self.assertEqual(r.status_code, 400)
            # rimozione
            r = self.post("/gestionale/impostazioni", self.payload(remove_logo="1"))
            self.assertRedirect(r)
            self.assertIsNone(_org(self.org_id).logo_url)
            self.assertFalse((Path(tmp) / url[len("/media/"):]).exists())


class UsersTests(ImpostazioniBase):
    def add(self, login: str, role: str = "segreteria", **extra):  # type: ignore[no-untyped-def]
        return self.post(
            "/gestionale/impostazioni/utenti/aggiungi",
            {"login": login, "full_name": "Nuova Persona", "role": role, **extra},
        )

    def test_permission(self) -> None:
        self.login("segreteria")
        self.assertEqual(self.client.get("/gestionale/impostazioni/utenti").status_code, 403)

    def test_add_new_user_password_shown_once(self) -> None:
        self.login("admin")
        login = self.email_for("nuovo")
        self.assertRedirect(self.add(login, "tesoreria"))
        page = self.client.get("/gestionale/impostazioni/utenti")
        match = SECRET_RE.search(page.text)
        self.assertIsNotNone(match)
        temp = match.group(1)
        user = _get_user(login)
        self.assertTrue(user.must_change_password)
        self.assertTrue(security.verify_password(temp, user.password_hash))
        self.assertEqual(self.membership_of(login).role, "tesoreria")
        self.assertIsNone(SECRET_RE.search(self.client.get("/gestionale/impostazioni/utenti").text))
        with self.db() as db:
            for row in db.query(AuditLog).all():
                self.assertNotIn(temp, row.summary or "")

    def test_add_existing_user_is_linked(self) -> None:
        self.login("admin")
        login = self.email_for("esistente")
        with SessionLocal() as db:
            db.add(StaffUser(login=login, email=login, password_hash=security.hash_password(PASSWORD)))
            db.commit()
        self.assertRedirect(self.add(login, "lettura"))
        self.assertEqual(self.membership_of(login).role, "lettura")
        self.assertIsNone(SECRET_RE.search(self.client.get("/gestionale/impostazioni/utenti").text))
        self.assertTrue(security.verify_password(PASSWORD, _get_user(login).password_hash))

    def test_change_role_and_password_and_remove(self) -> None:
        self.login("admin")
        login = self.email_for("gestito")
        self.add(login, "lettura")
        self.client.get("/gestionale/impostazioni/utenti")  # consuma la password
        mid = self.membership_of(login).id
        self.post(f"/gestionale/impostazioni/utenti/{mid}/ruolo", {"role": "tecnico"})
        self.assertEqual(self.membership_of(login).role, "tecnico")
        old_hash = _get_user(login).password_hash
        self.post(f"/gestionale/impostazioni/utenti/{mid}/password")
        temp = SECRET_RE.search(self.client.get("/gestionale/impostazioni/utenti").text).group(1)
        self.assertNotEqual(_get_user(login).password_hash, old_hash)
        self.assertTrue(security.verify_password(temp, _get_user(login).password_hash))
        self.post(f"/gestionale/impostazioni/utenti/{mid}/rimuovi")
        self.assertIsNone(self.membership_of(login))
        self.assertFalse(_get_user(login).is_active)  # nessun'altra società

    def test_last_admin_protected(self) -> None:
        self.login("admin")
        mid = self.membership_of(self.login_for("admin")).id
        self.post(f"/gestionale/impostazioni/utenti/{mid}/ruolo", {"role": "lettura"})
        self.assertEqual(self.membership_of(self.login_for("admin")).role, "admin")
        self.post(f"/gestionale/impostazioni/utenti/{mid}/rimuovi")
        self.assertIsNotNone(self.membership_of(self.login_for("admin")))
        # con un secondo admin si può declassare
        second = self.email_for("secondo")
        self.add(second, "admin")
        self.post(f"/gestionale/impostazioni/utenti/{mid}/ruolo", {"role": "lettura"})
        self.assertEqual(self.membership_of(self.login_for("admin")).role, "lettura")
        # ripristino per gli altri test
        sid = self.membership_of(second).id
        self.post(f"/gestionale/impostazioni/utenti/{sid}/ruolo", {"role": "lettura"})
        self.assertEqual(self.membership_of(second).role, "admin")  # protetto: era l'ultimo admin
        with SessionLocal() as db:
            db.query(OrgMembership).filter(OrgMembership.id == mid).update({"role": "admin"})
            db.commit()


class RegistroTests(ImpostazioniBase):
    def test_filters_and_export(self) -> None:
        self.login("admin")
        self.post("/gestionale/impostazioni", {"name": "Registro Prova"})
        self.add_user = self.post(
            "/gestionale/impostazioni/utenti/aggiungi",
            {"login": self.email_for("reg"), "role": "lettura"},
        )
        page = self.client.get("/gestionale/impostazioni/registro")
        self.assertOk(page, "Registro attività")
        self.assertIn("società", page.text)
        only = self.client.get("/gestionale/impostazioni/registro?entita=utente")
        self.assertIn("aggiunto/a come", only.text)
        self.assertNotIn("Campi:", only.text)
        none = self.client.get("/gestionale/impostazioni/registro?azione=inesistente")
        self.assertIn("Nessuna attività", none.text)
        future = self.client.get("/gestionale/impostazioni/registro?dal=2100-01-01")
        self.assertIn("Nessuna attività", future.text)
        csv = self.client.get("/gestionale/impostazioni/registro?export=csv")
        self.assertOk(csv)
        self.assertIn("text/csv", csv.headers["content-type"])
        self.assertIn("Data;Utente;Azione", csv.text)

    def test_permission(self) -> None:
        self.login("tesoreria")
        self.assertEqual(self.client.get("/gestionale/impostazioni/registro").status_code, 403)


class PlatformTests(ImpostazioniBase):
    def test_forbidden_for_non_superadmin(self) -> None:
        self.login("admin")
        self.assertEqual(self.client.get("/gestionale/piattaforma").status_code, 403)
        self.assertEqual(
            self.post("/gestionale/piattaforma/nuova", {"name": "X", "admin_login": "x@y.it"}).status_code, 403
        )
        self.assertEqual(self.post(f"/gestionale/piattaforma/{self.org_id}/stato").status_code, 403)

    def test_create_org_and_toggle(self) -> None:
        self.login_super()
        self.assertOk(self.client.get("/gestionale/piattaforma"), "Società della piattaforma")
        slug = f"test-nuova-{self.tag}"
        admin_login = self.email_for("presidente")
        r = self.post(
            "/gestionale/piattaforma/nuova",
            {"name": "Nuova ASD", "slug": slug, "legal_form": "ASD", "admin_login": admin_login,
             "admin_name": "Pres Idente", "feat_sito": "1"},
        )
        self.assertRedirect(r, "/gestionale/piattaforma")
        with SessionLocal() as db:
            org = db.query(Organization).filter(Organization.slug == slug).first()
        self.assertIsNotNone(org)
        self.__class__.extra_orgs.append(org.id)
        self.assertTrue(org.feature("sito"))
        self.assertFalse(org.feature("acsi"))
        self.assertFalse(org.feature("m4g"))
        self.assertFalse(org.feature("lupo"))
        page = self.client.get("/gestionale/piattaforma")
        temp = SECRET_RE.search(page.text).group(1)
        user = _get_user(admin_login)
        self.assertTrue(security.verify_password(temp, user.password_hash))
        with SessionLocal() as db:
            m = db.query(OrgMembership).filter_by(user_id=user.id, organization_id=org.id).first()
        self.assertEqual(m.role, "admin")
        self.assertIsNone(SECRET_RE.search(self.client.get("/gestionale/piattaforma").text))
        # slug doppio rifiutato
        r = self.post("/gestionale/piattaforma/nuova", {"name": "Altra", "slug": slug, "admin_login": admin_login})
        self.assertRedirect(r)
        self.assertIn("Esiste già", self.client.get("/gestionale/piattaforma").text)
        # disattiva / riattiva
        self.post(f"/gestionale/piattaforma/{org.id}/stato")
        self.assertFalse(_org(org.id).is_active)
        self.post(f"/gestionale/piattaforma/{org.id}/stato")
        self.assertTrue(_org(org.id).is_active)
        # la n. 1 e quella in uso restano attive
        self.post("/gestionale/piattaforma/1/stato")
        self.post(f"/gestionale/piattaforma/{self.org_id}/stato")
        self.assertTrue(_org(1).is_active)
        self.assertTrue(_org(self.org_id).is_active)


class CliTests(ImpostazioniBase):
    def test_commands(self) -> None:
        login = self.email_for("cli")
        with self.assertRaises(ValueError):
            cli.crea_superadmin(login, "debole")
        user = cli.crea_superadmin(login, "Password-Cli-123", "Cli Prova")
        stored = _get_user(login)
        self.assertTrue(stored.is_superadmin)
        self.assertTrue(security.verify_password("Password-Cli-123", stored.password_hash))
        self.assertEqual(user.login, login)

        slug = f"test-cli-{self.tag}"
        org, temp = cli.crea_societa("ASD Cli", slug, self.email_for("cliadmin"), "Admin Cli")
        self.__class__.extra_orgs.append(org.id)
        self.assertTrue(temp)
        self.assertEqual(_org(org.id).slug, slug)
        with self.assertRaises(ValueError):
            cli.crea_societa("Doppia", slug, self.email_for("cliadmin"))
        self.assertEqual(cli.main(["crea-societa", "--nome", "X", "--slug", slug, "--admin-login", "a@b.it"]), 1)


if __name__ == "__main__":
    unittest.main()
