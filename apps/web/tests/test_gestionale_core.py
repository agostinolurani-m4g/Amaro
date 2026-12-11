"""Gestionale: accesso, ruoli, CSRF, isolamento tra società, helper comuni."""
from __future__ import annotations

import unittest
from datetime import date
from unittest import mock

from gestionale_helpers import PASSWORD, GestionaleTestCase, purge_org  # noqa: E402

from app.config import settings  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.gestionale import core, security  # noqa: E402
from app.gestionale.models import AuditLog, Organization, OrgMembership, StaffUser  # noqa: E402
from app.gestionale.tenancy import scoped_session, tenant_context  # noqa: E402
from app.models import Event, EventRegistration, Member  # noqa: E402


def _member(first: str, **extra) -> Member:  # type: ignore[no-untyped-def]
    return Member(
        name=f"{first} Prova",
        first_name=first,
        last_name="Prova",
        email=f"{first.lower()}@example.test",
        membership_type="socio",
        **extra,
    )


class AccessTests(GestionaleTestCase):
    def test_login_required_redirects_to_login(self) -> None:
        response = self.client.get("/gestionale/profilo", follow_redirects=False)
        self.assertRedirect(response, "/gestionale/login?next=/gestionale/profilo")

    def test_login_wrong_password(self) -> None:
        page = self.client.get("/gestionale/login")
        token = page.text.split('name="_csrf" value="')[1].split('"')[0]
        response = self.client.post(
            "/gestionale/login",
            data={"login": self.login_for("admin"), "password": "sbagliata", "_csrf": token},
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("Credenziali non valide", response.text)

    def test_login_without_csrf_is_rejected(self) -> None:
        self.client.get("/gestionale/login")
        response = self.client.post(
            "/gestionale/login", data={"login": self.login_for("admin"), "password": PASSWORD}
        )
        self.assertEqual(response.status_code, 400)

    def test_login_blocked_after_many_failures(self) -> None:
        page = self.client.get("/gestionale/login")
        token = page.text.split('name="_csrf" value="')[1].split('"')[0]
        for _ in range(security.MAX_FAILURES):
            self.client.post(
                "/gestionale/login",
                data={"login": self.login_for("lettura"), "password": "x", "_csrf": token},
            )
        response = self.client.post(
            "/gestionale/login",
            data={"login": self.login_for("lettura"), "password": PASSWORD, "_csrf": token},
        )
        self.assertEqual(response.status_code, 429)

    def test_dashboard_after_login(self) -> None:
        self.login("admin")
        response = self.client.get("/gestionale/")
        self.assertOk(response, "Cruscotto")
        self.assertIn(f"Società Prova {self.tag}", response.text)

    def test_next_is_kept_and_sanitized(self) -> None:
        page = self.client.get("/gestionale/login?next=https://evil.example/x")
        token = page.text.split('name="_csrf" value="')[1].split('"')[0]
        response = self.client.post(
            "/gestionale/login",
            data={
                "login": self.login_for("admin"),
                "password": PASSWORD,
                "_csrf": token,
                "next": "https://evil.example/x",
            },
            follow_redirects=False,
        )
        self.assertEqual(response.headers["location"], "/gestionale/")

    def test_logout(self) -> None:
        self.login("admin")
        self.post("/gestionale/logout")
        response = self.client.get("/gestionale/", follow_redirects=False)
        self.assertRedirect(response, "/gestionale/login")

    def test_post_without_csrf_is_rejected(self) -> None:
        self.login("admin")
        response = self.client.post("/gestionale/profilo", data={"action": "profile", "full_name": "X"})
        self.assertEqual(response.status_code, 400)

    def test_password_change_logs_out_other_sessions(self) -> None:
        self.login("tecnico")
        other = type(self)("test_dashboard_after_login")
        other.setUp()
        other.login("tecnico")
        response = self.post(
            "/gestionale/profilo",
            {
                "action": "password",
                "current_password": PASSWORD,
                "new_password": "NuovaPassword-456",
                "repeat_password": "NuovaPassword-456",
            },
        )
        self.assertRedirect(response, "/gestionale/profilo")
        self.assertOk(self.client.get("/gestionale/"))  # questa sessione resta valida
        self.assertRedirect(other.client.get("/gestionale/", follow_redirects=False), "/gestionale/login")
        with SessionLocal() as db:  # ripristino per gli altri test
            user = db.get(StaffUser, self.user_ids["tecnico"])
            user.password_hash = security.hash_password(PASSWORD)
            db.commit()

    def test_weak_password_rejected(self) -> None:
        self.login("lettura")
        response = self.post(
            "/gestionale/profilo",
            {"action": "password", "current_password": PASSWORD, "new_password": "corta", "repeat_password": "corta"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("almeno 10 caratteri", response.text)

    def test_must_change_password_forces_profile(self) -> None:
        with SessionLocal() as db:
            db.get(StaffUser, self.user_ids["segreteria"]).must_change_password = True
            db.commit()
        try:
            self.login("segreteria")
            response = self.client.get("/gestionale/", follow_redirects=False)
            self.assertRedirect(response, "/gestionale/profilo")
        finally:
            with SessionLocal() as db:
                db.get(StaffUser, self.user_ids["segreteria"]).must_change_password = False
                db.commit()

    def test_env_admin_credentials_are_a_recovery_key(self) -> None:
        login = self.login_for("admin")
        with mock.patch.object(settings, "admin_username", login), mock.patch.object(
            settings, "admin_password", "Chiave-Recupero-99"
        ):
            page = self.client.get("/gestionale/login")
            token = page.text.split('name="_csrf" value="')[1].split('"')[0]
            response = self.client.post(
                "/gestionale/login",
                data={"login": login, "password": "Chiave-Recupero-99", "_csrf": token},
                follow_redirects=False,
            )
        self.assertEqual(response.status_code, 303)
        with SessionLocal() as db:  # ripristino
            db.get(StaffUser, self.user_ids["admin"]).password_hash = security.hash_password(PASSWORD)
            db.commit()


class PermissionTests(GestionaleTestCase):
    def test_role_matrix(self) -> None:
        self.assertTrue(security.role_can("admin", "utenti.manage"))
        self.assertFalse(security.role_can("segreteria", "contabilita.view"))
        self.assertTrue(security.role_can("tesoreria", "contabilita.edit"))
        self.assertTrue(security.role_can("lettura", "contabilita.view"))
        self.assertFalse(security.role_can("lettura", "soci.edit"))
        self.assertFalse(security.role_can("tecnico", "soci.sensitive"))
        self.assertTrue(security.role_can(None, "utenti.manage", is_superadmin=True))
        with self.assertRaises(KeyError):
            security.role_can("admin", "permesso.inesistente")

    def test_menu_follows_role(self) -> None:
        self.login("tesoreria")
        page = self.client.get("/gestionale/").text
        self.assertIn("Prima nota", page)
        self.assertNotIn("Utenti e ruoli", page)
        self.assertNotIn("Tesseramento ACSI", page)  # funzione spenta per la società

    def test_profile_page_for_every_role(self) -> None:
        for role in self.roles:
            with self.subTest(role=role):
                self.setUp()
                self.login(role)
                self.assertOk(self.client.get("/gestionale/profilo"), "Il mio profilo")


class TenantIsolationTests(GestionaleTestCase):
    roles = ("admin",)

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        with SessionLocal() as db:
            other = Organization(slug=f"test-altra-{cls.tag}", name="Altra società")
            db.add(other)
            db.commit()
            cls.other_id = other.id

    @classmethod
    def tearDownClass(cls) -> None:
        purge_org(cls.other_id)
        super().tearDownClass()

    def test_queries_see_only_active_org(self) -> None:
        with scoped_session(self.org_id) as db:
            db.add(_member("Mia"))
            db.commit()
        with scoped_session(self.other_id) as db:
            db.add(_member("Altrui"))
            db.commit()
            names = [m.first_name for m in db.query(Member).all()]
            self.assertIn("Altrui", names)
            self.assertNotIn("Mia", names)
        with scoped_session(self.org_id) as db:
            names = [m.first_name for m in db.query(Member).all()]
            self.assertEqual(names, ["Mia"])
            mine = db.query(Member).first()
            self.assertEqual(mine.organization_id, self.org_id)
        with scoped_session(self.other_id) as db:
            self.assertIsNone(db.get(Member, mine.id))

    def test_bulk_update_and_delete_are_filtered(self) -> None:
        with scoped_session(self.other_id) as db:
            db.add(_member("Intoccabile"))
            db.commit()
        with scoped_session(self.org_id) as db:
            db.add(_member("Mio"))
            db.commit()
            db.query(Member).update({Member.phone: "000"}, synchronize_session=False)
            db.query(Member).delete()
            db.commit()
        with scoped_session(self.other_id) as db:
            survivor = db.query(Member).filter(Member.first_name == "Intoccabile").one()
            self.assertIsNone(survivor.phone)

    def test_join_and_count_are_filtered(self) -> None:
        with scoped_session(self.other_id) as db:
            event = Event(title="Gara altrui", slug=f"gara-altrui-{self.tag}", date=date.today())
            db.add(event)
            db.flush()
            db.add(EventRegistration(event_id=event.id, first_name="X"))
            db.commit()
        with scoped_session(self.org_id) as db:
            self.assertEqual(db.query(EventRegistration).join(Event).count(), 0)
            self.assertEqual(db.query(Event).filter(Event.title == "Gara altrui").count(), 0)

    def test_tenant_context_assigns_org_on_insert(self) -> None:
        with tenant_context(self.other_id):
            db = SessionLocal()
            member = _member("Contesto")
            db.add(member)
            db.commit()
            self.assertEqual(member.organization_id, self.other_id)
            db.close()

    def test_unique_slug_checks_all_orgs(self) -> None:
        with scoped_session(self.other_id) as db:
            db.add(Event(title="Slug", slug=f"slug-condiviso-{self.tag}"))
            db.commit()
        with scoped_session(self.org_id) as db:
            slug = core.unique_slug(db, Event, f"slug-condiviso-{self.tag}")
        self.assertEqual(slug, f"slug-condiviso-{self.tag}-2")

    def test_user_cannot_switch_to_foreign_org(self) -> None:
        self.login("admin")
        self.post("/gestionale/societa-attiva", {"org_id": str(self.other_id)})
        page = self.client.get("/gestionale/").text
        self.assertIn(f"Società Prova {self.tag}", page)
        self.assertNotIn("Ora stai lavorando su Altra società", page)

    def test_superadmin_can_switch(self) -> None:
        with SessionLocal() as db:
            db.get(StaffUser, self.user_ids["admin"]).is_superadmin = True
            db.commit()
        try:
            self.login("admin")
            self.post("/gestionale/societa-attiva", {"org_id": str(self.other_id)})
            page = self.client.get("/gestionale/").text
            self.assertIn("Ora stai lavorando su Altra società", page)
        finally:
            with SessionLocal() as db:
                db.get(StaffUser, self.user_ids["admin"]).is_superadmin = False
                db.commit()

    def test_admin_db_solo_superadmin_con_sessione_del_gestionale(self) -> None:
        """/admin (sqladmin) usa la stessa sessione: superadmin dentro, gli altri no."""
        self.login("admin")
        response = self.client.get("/admin/", follow_redirects=False)
        self.assertEqual(response.status_code, 302)  # admin di società, non superadmin
        self.assertIn("/admin/login", response.headers["location"])
        with SessionLocal() as db:
            db.get(StaffUser, self.user_ids["admin"]).is_superadmin = True
            db.commit()
        try:
            self.login("admin")
            self.assertEqual(self.client.get("/admin/", follow_redirects=False).status_code, 200)
            # /admin non deve rompere il login del gestionale
            self.assertEqual(self.client.get("/gestionale/", follow_redirects=False).status_code, 200)
            self.post("/gestionale/logout")
            response = self.client.get("/admin/", follow_redirects=False)
            self.assertEqual(response.status_code, 302)
        finally:
            with SessionLocal() as db:
                db.get(StaffUser, self.user_ids["admin"]).is_superadmin = False
                db.commit()

    def test_acsi_never_sent_for_org_without_feature(self) -> None:
        from app import acsi

        with scoped_session(self.other_id) as db:
            member = _member("Acsi", payment_status="paid")
            db.add(member)
            db.commit()
            member_id = member.id
        with mock.patch.object(acsi, "send_acsi_submission_email") as send:
            ok, message = acsi.submit_member_to_acsi(member_id, force=True)
        self.assertFalse(ok)
        self.assertIn("non attivo", message)
        send.assert_not_called()

    def test_public_site_sees_only_default_org(self) -> None:
        with scoped_session(self.other_id) as db:
            db.add(Event(title=f"Evento nascosto {self.tag}", slug=f"nascosto-{self.tag}", date=date.today()))
            db.commit()
        response = self.client.get(f"/eventi/nascosto-{self.tag}")
        self.assertEqual(response.status_code, 404)


class HelperTests(unittest.TestCase):
    def test_parse_euro(self) -> None:
        self.assertEqual(core.parse_euro("1.234,50"), 123450)
        self.assertEqual(core.parse_euro("1234.5"), 123450)
        self.assertEqual(core.parse_euro("1.500"), 150000)
        self.assertEqual(core.parse_euro("12"), 1200)
        self.assertEqual(core.parse_euro("€ 7,05"), 705)
        self.assertIsNone(core.parse_euro(""))
        for bad in ("abc", "nan", "inf", "-5", "99999999999"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                core.parse_euro(bad)
        self.assertEqual(core.parse_euro("-5", allow_negative=True), -500)

    def test_format_euro(self) -> None:
        self.assertEqual(core.format_euro(123450), "1.234,50 €")
        self.assertEqual(core.format_euro(-5), "-0,05 €")
        self.assertEqual(core.format_euro(0, symbol=False), "0,00")

    def test_parse_date(self) -> None:
        self.assertEqual(core.parse_date("31/12/2026"), date(2026, 12, 31))
        self.assertEqual(core.parse_date("2026-01-02"), date(2026, 1, 2))
        self.assertIsNone(core.parse_date(""))
        with self.assertRaises(ValueError):
            core.parse_date("31/02/2026")

    def test_csv_escapes_formulas(self) -> None:
        response = core.csv_response("x.csv", ["a", "b"], [["=SUM(A1)", 5], ["+39 333", None]])
        body = response.body.decode("utf-8")
        self.assertTrue(body.startswith("﻿"))
        self.assertIn("'=SUM(A1);5", body)
        self.assertIn("'+39 333;", body)

    def test_read_csv_upload_detects_separator(self) -> None:
        rows = core.read_csv_upload("Nome;Cognome\nAda;Lovelace\n".encode("cp1252"))
        self.assertEqual(rows, [{"nome": "Ada", "cognome": "Lovelace"}])
        rows = core.read_csv_upload("﻿nome,email\nBo,bo@x.it\n".encode("utf-8"))
        self.assertEqual(rows[0]["email"], "bo@x.it")

    def test_password_hashing(self) -> None:
        stored = security.hash_password("Segreta-123")
        self.assertTrue(security.verify_password("Segreta-123", stored))
        self.assertFalse(security.verify_password("segreta-123", stored))
        self.assertFalse(security.verify_password("x", "rotto"))
        self.assertIsNone(security.password_problem("Abbastanza-Lunga-1"))
        self.assertIsNotNone(security.password_problem("tuttominuscolo1"))


if __name__ == "__main__":
    unittest.main()
