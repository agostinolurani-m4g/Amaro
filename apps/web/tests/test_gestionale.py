from __future__ import annotations

import os

import _no_real_email  # noqa: F401  (prima di app.*)

os.environ.setdefault("NEXI_ENDPOINT", "https://example.test/nexi")
os.environ.setdefault("NEXI_SUCCESS_URL", "https://example.test/success")
os.environ.setdefault("NEXI_FAILURE_URL", "https://example.test/failure")
os.environ.setdefault("SESSION_SECRET", "test-gestionale-secret")
os.environ.setdefault("M4G_SITE_PASSWORD", "test-m4g-password")

import unittest  # noqa: E402
from datetime import date, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest import mock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.config import settings  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.gestionale import ai, services  # noqa: E402
from app.gestionale.models import Communication, Deadline, LedgerEntry  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Member  # noqa: E402


class ServicesUnitTests(unittest.TestCase):
    def test_parse_amount(self) -> None:
        self.assertEqual(services.parse_amount_to_cents("1.234,50"), 123450)
        self.assertEqual(services.parse_amount_to_cents("-20"), -2000)
        self.assertEqual(services.parse_amount_to_cents("€ 15,5"), 1550)
        self.assertEqual(services.parse_amount_to_cents("1,234.50"), 123450)
        self.assertIsNone(services.parse_amount_to_cents("abc"))

    def test_parse_bank_csv_signed_amount(self) -> None:
        csv_text = "Data;Descrizione;Importo\n02/03/2026;Bonifico quota tessera Rossi;50,00\n05/03/2026;Commissioni conto;-3,50\n"
        rows = services.parse_bank_csv(csv_text)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["kind"], "entrata")
        self.assertEqual(rows[0]["amount_cents"], 5000)
        self.assertEqual(rows[1]["kind"], "uscita")
        self.assertEqual(rows[1]["date"], date(2026, 3, 5))

    def test_parse_bank_csv_dare_avere(self) -> None:
        csv_text = "data contabile,causale,dare,avere\n2026-01-10,Polizza assicurativa,120.00,\n2026-01-11,Sponsor Bici Srl,,500.00\n"
        rows = services.parse_bank_csv(csv_text)
        self.assertEqual([r["kind"] for r in rows], ["uscita", "entrata"])
        self.assertEqual(rows[1]["amount_cents"], 50000)

    def test_parse_bank_csv_rejects_unknown_columns(self) -> None:
        with self.assertRaises(ValueError):
            services.parse_bank_csv("foo;bar\n1;2\n")

    def test_certificate_status(self) -> None:
        today = date(2026, 6, 1)
        self.assertEqual(services.certificate_status(None, today), "mancante")
        self.assertEqual(services.certificate_status(date(2026, 5, 1), today), "scaduto")
        self.assertEqual(services.certificate_status(date(2026, 6, 20), today), "in_scadenza")
        self.assertEqual(services.certificate_status(date(2027, 1, 1), today), "valido")

    def test_rule_categories_without_ai(self) -> None:
        with mock.patch.object(settings, "anthropic_api_key", None):
            result = ai.categorize_entries(
                [
                    {"id": 1, "kind": "uscita", "description": "Commissioni bancarie", "counterparty": None},
                    {"id": 2, "kind": "entrata", "description": "Quota tesseramento Bianchi", "counterparty": None},
                    {"id": 3, "kind": "uscita", "description": "Boh", "counterparty": None},
                ]
            )
        self.assertEqual(result, {1: "spese_bancarie", 2: "quote_associative"})

    def test_personalize(self) -> None:
        body = services.personalize("Ciao {{nome}}, scade il {{scadenza_certificato}}", {"nome": "Anna Rossi", "certificato_scadenza": "2026-12-01"})
        self.assertEqual(body, "Ciao Anna, scade il 2026-12-01")


def _fake_response(content, stop_reason):
    return SimpleNamespace(content=content, stop_reason=stop_reason)


class AssistantLoopTests(unittest.TestCase):
    def test_tool_loop_runs_tools_and_returns_text(self) -> None:
        calls = []
        responses = [
            _fake_response(
                [SimpleNamespace(type="tool_use", id="t1", name="adempimenti", input={"giorni": 30})],
                "tool_use",
            ),
            _fake_response([SimpleNamespace(type="text", text="Hai **2** scadenze.")], "end_turn"),
        ]

        def fake_create(**kwargs):
            calls.append(kwargs)
            return responses[len(calls) - 1]

        with SessionLocal() as session, mock.patch.object(ai, "_create", side_effect=fake_create):
            out = ai.run_assistant(session, [{"role": "user", "content": "Scadenze?"}], {"nome": "Test"})
        self.assertEqual(out["reply"], "Hai **2** scadenze.")
        self.assertEqual(out["tools"], ["adempimenti"])
        # il secondo giro contiene il tool_result
        last_user = calls[1]["messages"][-1]
        self.assertEqual(last_user["role"], "user")
        self.assertEqual(last_user["content"][0]["type"], "tool_result")
        self.assertEqual(last_user["content"][0]["tool_use_id"], "t1")

    def test_unknown_tool_returns_error_result(self) -> None:
        responses = [
            _fake_response([SimpleNamespace(type="tool_use", id="x", name="cancella_tutto", input={})], "tool_use"),
            _fake_response([SimpleNamespace(type="text", text="Non posso.")], "end_turn"),
        ]
        seen = []

        def fake_create(**kwargs):
            seen.append(kwargs["messages"][-1])
            return responses[len(seen) - 1]

        with SessionLocal() as session, mock.patch.object(ai, "_create", side_effect=fake_create):
            out = ai.run_assistant(session, [{"role": "user", "content": "Cancella"}], {})
        self.assertEqual(out["reply"], "Non posso.")
        self.assertTrue(seen[1]["content"][0]["is_error"])


class GestionaleRoutesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._patches = [
            mock.patch.object(settings, "admin_username", "admin"),
            mock.patch.object(settings, "admin_password", "segreta"),
            mock.patch.object(settings, "anthropic_api_key", None),
        ]
        for p in cls._patches:
            p.start()
        cls._ctx = TestClient(app)
        cls.client = cls._ctx.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._ctx.__exit__(None, None, None)
        for p in cls._patches:
            p.stop()
        with SessionLocal() as s:
            s.query(LedgerEntry).filter(LedgerEntry.description.like("TEST-GEST%")).delete(synchronize_session=False)
            s.query(Communication).filter(Communication.brief == "TEST-GEST").delete(synchronize_session=False)
            s.query(Deadline).filter(Deadline.title.like("TEST-GEST%")).delete(synchronize_session=False)
            s.query(Member).filter(Member.email == "gest-test@example.test").delete(synchronize_session=False)
            s.commit()

    def login(self) -> None:
        r = self.client.post("/gestionale/login", data={"username": "admin", "password": "segreta"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)

    def test_requires_login(self) -> None:
        self.client.post("/gestionale/logout")
        r = self.client.get("/gestionale", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("/gestionale/login", r.headers["location"])
        r = self.client.post("/gestionale/api/assistente", json={"messages": []})
        self.assertEqual(r.status_code, 401)

    def test_wrong_password(self) -> None:
        self.client.post("/gestionale/logout")
        r = self.client.post("/gestionale/login", data={"username": "admin", "password": "no"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Credenziali non valide", r.text)

    def test_pages_render(self) -> None:
        self.login()
        for path in [
            "/gestionale",
            "/gestionale/soci",
            "/gestionale/certificati",
            "/gestionale/prima-nota",
            "/gestionale/rendiconto",
            "/gestionale/adempimenti",
            "/gestionale/comunicazioni",
            "/gestionale/assistente",
            "/gestionale/impostazioni",
        ]:
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertIn("g-shell", r.text, path)

    def test_ledger_flow(self) -> None:
        self.login()
        year = date.today().year
        r = self.client.post(
            "/gestionale/prima-nota",
            data={"data": f"{year}-02-03", "tipo": "uscita", "importo": "12,40", "descrizione": "TEST-GEST commissioni bancarie", "categoria": ""},
            follow_redirects=False,
        )
        self.assertEqual(r.status_code, 303)
        csv_bytes = f"Data;Descrizione;Importo\n04/02/{year};TEST-GEST quota tesseramento Verdi;50,00\n".encode()
        r = self.client.post(
            "/gestionale/prima-nota/import-csv",
            files={"file": ("estratto.csv", csv_bytes, "text/csv")},
            follow_redirects=False,
        )
        self.assertEqual(r.status_code, 303)
        r = self.client.post("/gestionale/prima-nota/categorizza", data={"anno": year}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with SessionLocal() as s:
            rows = {e.description: e for e in s.query(LedgerEntry).filter(LedgerEntry.description.like("TEST-GEST%"))}
        self.assertEqual(rows["TEST-GEST commissioni bancarie"].category, "spese_bancarie")
        self.assertEqual(rows["TEST-GEST commissioni bancarie"].amount_cents, 1240)
        self.assertEqual(rows["TEST-GEST quota tesseramento Verdi"].category, "quote_associative")
        r = self.client.get(f"/gestionale/prima-nota.csv?anno={year}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("TEST-GEST", r.text)
        r = self.client.get(f"/gestionale/rendiconto?anno={year}")
        self.assertIn("Supporto generale", r.text)

    def test_deadlines_seed_is_idempotent(self) -> None:
        self.login()
        year = date.today().year + 5
        self.client.post("/gestionale/adempimenti/standard", data={"anno": year})
        self.client.post("/gestionale/adempimenti/standard", data={"anno": year})
        with SessionLocal() as s:
            n = s.query(Deadline).filter(Deadline.template_key.like(f"%:{year}")).count()
            s.query(Deadline).filter(Deadline.template_key.like(f"%:{year}")).delete(synchronize_session=False)
            s.commit()
        self.assertEqual(n, len(services.STANDARD_DEADLINES))

    def test_certificates_and_reminder_draft(self) -> None:
        self.login()
        with SessionLocal() as s:
            s.add(
                Member(
                    name="Gest Test",
                    first_name="Gest",
                    last_name="Test",
                    email="gest-test@example.test",
                    membership_type="annuale",
                    membership_status="tesserato",
                    payment_status="paid",
                    medical_certificate_expiry=date.today() + timedelta(days=5),
                )
            )
            s.commit()
        r = self.client.get("/gestionale/certificati")
        self.assertIn("gest-test@example.test", r.text)
        r = self.client.post("/gestionale/certificati/promemoria", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        r = self.client.get(r.headers["location"])
        self.assertEqual(r.status_code, 200)
        self.assertIn("{{nome}}", r.text)
        with SessionLocal() as s:
            s.query(Communication).filter(Communication.kind == "promemoria_certificato").delete(synchronize_session=False)
            s.commit()

    def test_writing_without_ai_creates_draft(self) -> None:
        self.login()
        r = self.client.post(
            "/gestionale/comunicazioni/genera",
            data={"tipo": "newsletter", "brief": "TEST-GEST"},
            follow_redirects=False,
        )
        self.assertEqual(r.status_code, 303)
        r = self.client.get(r.headers["location"])
        self.assertIn("configura ANTHROPIC_API_KEY", r.text)

    def test_send_requires_confirmation(self) -> None:
        self.login()
        with SessionLocal() as s:
            c = Communication(kind="newsletter", title="x", body="Oggetto: Ciao\nTesto", brief="TEST-GEST")
            s.add(c)
            s.commit()
            cid = c.id
        r = self.client.post(f"/gestionale/comunicazioni/{cid}/invia", data={"destinatari": "tesserati", "conferma": "no"}, follow_redirects=True)
        self.assertIn("scrivi INVIA", r.text)

    def test_assistant_api_without_key(self) -> None:
        self.login()
        r = self.client.post("/gestionale/api/assistente", json={"messages": [{"role": "user", "content": "ciao"}]})
        self.assertEqual(r.status_code, 400)
        self.assertIn("ANTHROPIC_API_KEY", r.json()["error"])

    def test_settings_save(self) -> None:
        self.login()
        with SessionLocal() as s:
            before = services.get_org_settings(s)["codice_fiscale"]
        self.client.post("/gestionale/impostazioni", data={"codice_fiscale": "97000000000", "campo_ignoto": "x"})
        with SessionLocal() as s:
            self.assertEqual(services.get_org_settings(s)["codice_fiscale"], "97000000000")
            services.save_org_settings(s, {"codice_fiscale": before})


if __name__ == "__main__":
    unittest.main()
