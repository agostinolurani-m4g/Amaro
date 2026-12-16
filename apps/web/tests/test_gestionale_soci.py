"""Gestionale: soci, import CSV, certificati, libro soci, ACSI."""
from __future__ import annotations

import io
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from gestionale_helpers import GestionaleTestCase, purge_org  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.gestionale import routes_soci  # noqa: E402
from app.gestionale.mailer import SendResult  # noqa: E402
from app.gestionale.models import AuditLog, Organization  # noqa: E402
from app.gestionale.tenancy import scoped_session  # noqa: E402
from app.models import Member, MemberDocument  # noqa: E402

TODAY = date.today()
BASE = "/gestionale"


def make_member(db, first, last="Prova", **extra):  # type: ignore[no-untyped-def]
    values = dict(
        name=f"{first} {last}",
        first_name=first,
        last_name=last,
        email=f"{first.lower()}.{last.lower()}@example.test",
        membership_type="socio",
        membership_status="da_tesserare",
        payment_status="pending",
    )
    values.update(extra)
    member = Member(**values)
    db.add(member)
    db.commit()
    return member.id


def new_form(**extra):  # type: ignore[no-untyped-def]
    data = {
        "first_name": "Ada",
        "last_name": "Lovelace",
        "email": "ada@example.test",
        "membership_type": "socio",
        "sport_type": "Ciclismo",
        "admitted_at": "",
        "season_year": "",
        "codice_fiscale": "",
    }
    data.update(extra)
    return data


class _Base(GestionaleTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.uploads = Path(self._tmp.name)
        self._patches = [
            mock.patch.object(routes_soci, "UPLOADS_DIR", self.uploads),
            mock.patch.object(routes_soci, "schedule_documents_ocr"),
        ]
        self.ocr = self._patches[1].start()
        self._patches[0].start()
        with self.db() as db:
            db.query(MemberDocument).delete()
            db.query(Member).delete()
            db.commit()

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    def ids(self, **kw):  # type: ignore[no-untyped-def]
        with self.db() as db:
            return {m.first_name: m.id for m in db.query(Member).all()}


class ListTests(_Base):
    def test_list_and_filters(self) -> None:
        with self.db() as db:
            make_member(db, "Anna", season_year=2026, membership_status="tesserato", payment_status="paid",
                        medical_certificate_expiry=TODAY + timedelta(days=200), codice_fiscale="RSSMRA80A01F205X")
            make_member(db, "Bruno", season_year=2025, medical_certificate_expiry=TODAY - timedelta(days=3))
            make_member(db, "Carla", medical_certificate_expiry=TODAY + timedelta(days=10))
            make_member(db, "Dario", ended_at=TODAY - timedelta(days=30))
        self.login("segreteria")
        self.assertOk(self.client.get(f"{BASE}/soci"), "Anna")
        text = self.client.get(f"{BASE}/soci").text
        self.assertNotIn("Dario", text)  # cessato
        self.assertIn("Dario", self.client.get(f"{BASE}/soci?attivi=no").text)
        self.assertIn("Dario", self.client.get(f"{BASE}/soci?attivi=tutti").text)
        t = self.client.get(f"{BASE}/soci?stato=tesserato").text
        self.assertIn("Anna", t)
        self.assertNotIn("Bruno", t)
        t = self.client.get(f"{BASE}/soci?pagamento=pagato").text
        self.assertIn("Anna", t)
        self.assertNotIn("Bruno", t)
        t = self.client.get(f"{BASE}/soci?certificato=scaduto").text
        self.assertIn("Bruno", t)
        self.assertNotIn("Anna", t)
        self.assertIn("Carla", self.client.get(f"{BASE}/soci?certificato=in_scadenza").text)
        self.assertIn("Anna", self.client.get(f"{BASE}/soci?stagione=2026").text)
        self.assertNotIn("Bruno", self.client.get(f"{BASE}/soci?stagione=2026").text)
        self.assertIn("Anna", self.client.get(f"{BASE}/soci?q=RSSMRA80").text)
        self.assertNotIn("Bruno", self.client.get(f"{BASE}/soci?q=RSSMRA80").text)

    def test_documents_to_check_filter(self) -> None:
        with self.db() as db:
            a = make_member(db, "Anna")
            make_member(db, "Bruno")
            db.add(MemberDocument(member_id=a, original_name="x.pdf", stored_filename="x", ocr_valid=False))
            db.commit()
        self.login("segreteria")
        t = self.client.get(f"{BASE}/soci?documenti=da_controllare").text
        self.assertIn("Anna", t)
        self.assertNotIn("Bruno", t)

    def test_export_sensitive_only_with_permission(self) -> None:
        with self.db() as db:
            make_member(db, "Anna", codice_fiscale="RSSMRA80A01F205X", residence="Via Roma 1")
        self.login("segreteria")
        r = self.client.get(f"{BASE}/soci/export.csv")
        self.assertOk(r, "RSSMRA80A01F205X")
        self.assertIn("Via Roma 1", r.text)
        self.login("tecnico")
        r = self.client.get(f"{BASE}/soci/export.csv")
        self.assertOk(r, "Anna")
        self.assertNotIn("RSSMRA80A01F205X", r.text)
        self.assertNotIn("Via Roma 1", r.text)
        with self.db() as db:
            self.assertTrue(db.query(AuditLog).filter(AuditLog.action == "esporta").count() >= 2)


class PermissionTests(_Base):
    def test_read_only_cannot_edit(self) -> None:
        with self.db() as db:
            mid = make_member(db, "Anna")
        self.login("lettura")
        self.assertOk(self.client.get(f"{BASE}/soci/{mid}"), "Anna")
        self.assertEqual(self.client.get(f"{BASE}/soci/nuovo").status_code, 403)
        self.assertEqual(self.client.get(f"{BASE}/soci/importa").status_code, 403)
        self.assertEqual(self.post(f"{BASE}/soci/{mid}", {"first_name": "X"}).status_code, 403)
        self.assertEqual(self.post(f"{BASE}/soci/{mid}/elimina").status_code, 403)

    def test_technician_has_no_sensitive_data(self) -> None:
        with self.db() as db:
            mid = make_member(db, "Anna", codice_fiscale="RSSMRA80A01F205X")
            doc = MemberDocument(member_id=mid, original_name="id.pdf", stored_filename="f.pdf")
            db.add(doc)
            db.commit()
            did = doc.id
        self.login("tecnico")
        page = self.client.get(f"{BASE}/soci/{mid}")
        self.assertOk(page)
        self.assertNotIn("RSSMRA80A01F205X", page.text)
        self.assertNotIn("Documenti</a>", page.text)
        self.assertEqual(self.client.get(f"{BASE}/soci/{mid}/documenti/{did}").status_code, 403)
        self.assertEqual(self.post(f"{BASE}/soci/{mid}/documenti").status_code, 403)

    def test_only_admin_can_delete(self) -> None:
        with self.db() as db:
            mid = make_member(db, "Anna")
        self.login("segreteria")
        self.assertEqual(self.post(f"{BASE}/soci/{mid}/elimina").status_code, 403)


class CrudTests(_Base):
    def test_create_edit_end_delete(self) -> None:
        self.login("segreteria")
        r = self.post(f"{BASE}/soci/nuovo", new_form(codice_fiscale="rssmra80a01f205x"))
        self.assertRedirect(r, f"{BASE}/soci/")
        with self.db() as db:
            m = db.query(Member).one()
            self.assertEqual(m.name, "Ada Lovelace")
            self.assertEqual(m.codice_fiscale, "RSSMRA80A01F205X")
            self.assertEqual(m.admitted_at, TODAY)
            self.assertEqual(m.season_year, TODAY.year)
            mid = m.id
        r = self.post(f"{BASE}/soci/{mid}", {"tab": "anagrafica", "first_name": "Augusta", "last_name": "King", "email": "ada@example.test"})
        self.assertRedirect(r)
        with self.db() as db:
            m = db.get(Member, mid)
            self.assertEqual(m.name, "Augusta King")
            self.assertEqual(m.codice_fiscale, "RSSMRA80A01F205X")  # non toccato
        r = self.post(f"{BASE}/soci/{mid}/cessa", {"ended_at": "2026-06-30"})
        self.assertRedirect(r)
        with self.db() as db:
            self.assertEqual(db.get(Member, mid).ended_at, date(2026, 6, 30))
        self.post(f"{BASE}/soci/{mid}/riattiva")
        with self.db() as db:
            self.assertIsNone(db.get(Member, mid).ended_at)
        # la segreteria non elimina, l'admin sì
        self.login("admin")
        r = self.post(f"{BASE}/soci/{mid}/elimina")
        self.assertRedirect(r, f"{BASE}/soci")
        with self.db() as db:
            self.assertEqual(db.query(Member).count(), 0)

    def test_validation_errors_do_not_crash(self) -> None:
        self.login("segreteria")
        r = self.post(f"{BASE}/soci/nuovo", new_form(codice_fiscale="123", admitted_at="31/31/2026", email="no"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("Data non valida", r.text)
        self.assertIn("Codice fiscale non valido", r.text)
        with self.db() as db:
            self.assertEqual(db.query(Member).count(), 0)

    def test_duplicates(self) -> None:
        with self.db() as db:
            mid = make_member(db, "Anna", email="anna@example.test", codice_fiscale="RSSMRA80A01F205X")
        self.login("segreteria")
        r = self.post(f"{BASE}/soci/nuovo", new_form(email="ANNA@example.test"))
        self.assertEqual(r.status_code, 400)
        self.assertIn(f"/soci/{mid}", r.text)
        r = self.post(f"{BASE}/soci/nuovo", new_form(email="altra@example.test", codice_fiscale="RSSMRA80A01F205X"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("stesso codice fiscale", r.text)

    def test_generated_password_shown_once(self) -> None:
        self.login("segreteria")
        r = self.post(f"{BASE}/soci/nuovo", new_form(genera_password="1"))
        self.assertEqual(r.status_code, 200)
        self.assertIn('class="secret"', r.text)
        with self.db() as db:
            m = db.query(Member).one()
            self.assertTrue(m.password_hash)
            secret = m.access_code
            mid = m.id
        self.assertTrue(m.password_hash.startswith("pbkdf2_sha256$"))
        page = self.client.get(f"{BASE}/soci/{mid}?tab=accesso")
        self.assertNotIn(secret, page.text)
        r = self.post(f"{BASE}/soci/{mid}/password")
        self.assertIn('class="secret"', r.text)
        with self.db() as db:
            self.assertNotEqual(db.get(Member, mid).access_code, secret)


class DocumentTests(_Base):
    def test_upload_download_delete(self) -> None:
        with self.db() as db:
            mid = make_member(db, "Anna")
        self.login("segreteria")
        r = self.post(
            f"{BASE}/soci/{mid}/documenti",
            {"categoria": "Tessera sanitaria"},
            files=[("files", ("tessera.pdf", io.BytesIO(b"%PDF-1.4 prova"), "application/pdf"))],
        )
        self.assertRedirect(r)
        self.ocr.assert_called_once()
        with self.db() as db:
            doc = db.query(MemberDocument).one()
            did, stored = doc.id, doc.stored_filename
            self.assertEqual(doc.document_category, "Tessera sanitaria")
        self.assertTrue((self.uploads / stored).exists())
        r = self.client.get(f"{BASE}/soci/{mid}/documenti/{did}")
        self.assertOk(r)
        self.assertEqual(r.content, b"%PDF-1.4 prova")
        self.assertIn("tessera.pdf", self.client.get(f"{BASE}/soci/{mid}?tab=documenti").text)
        r = self.post(f"{BASE}/soci/{mid}/documenti/{did}/elimina")
        self.assertRedirect(r)
        self.assertFalse((self.uploads / stored).exists())

    def test_bad_extension_rejected(self) -> None:
        with self.db() as db:
            mid = make_member(db, "Anna")
        self.login("segreteria")
        self.post(f"{BASE}/soci/{mid}/documenti", {}, files=[("files", ("x.exe", io.BytesIO(b"MZ"), "application/octet-stream"))])
        with self.db() as db:
            self.assertEqual(db.query(MemberDocument).count(), 0)

    def test_delete_member_removes_files(self) -> None:
        with self.db() as db:
            mid = make_member(db, "Anna")
        self.login("admin")
        self.post(f"{BASE}/soci/{mid}/documenti", {}, files=[("files", ("a.pdf", io.BytesIO(b"x"), "application/pdf"))])
        self.assertEqual(len(list(self.uploads.glob("*_a.pdf"))), 1)
        self.post(f"{BASE}/soci/{mid}/elimina")
        self.assertEqual(len(list(self.uploads.glob("*_a.pdf"))), 0)


class ImportTests(_Base):
    CSV = (
        "Nome;Cognome;Email;CF;Data_Nascita;Numero_Tessera\n"
        "Mario;Rossi;mario@example.test;RSSMRA80A01F205X;01/01/1980;A1\n"
        "Luisa;Verdi;luisa@example.test;;;\n"
        "Senza;Email;;;;\n"
        "Data;Storta;storta@example.test;;32/13/2000;\n"
        "Doppia;Mail;mario@example.test;;;\n"
        "Gia;Presente;presente@example.test;;;\n"
    )

    def _upload(self, text: str):  # type: ignore[no-untyped-def]
        return self.post(f"{BASE}/soci/importa", {}, files=[("file", ("soci.csv", io.BytesIO(text.encode()), "text/csv"))])

    def test_preview_and_confirm(self) -> None:
        with self.db() as db:
            make_member(db, "Gia", "Presente", email="presente@example.test")
        self.login("segreteria")
        self.assertOk(self.client.get(f"{BASE}/soci/importa/modello.csv"), "nome")
        r = self._upload(self.CSV)
        self.assertOk(r, "Anteprima importazione")
        self.assertIn("email mancante", r.text)
        self.assertIn("data non valida", r.text)
        self.assertIn("email ripetuta nel file", r.text)
        self.assertIn("email già presente", r.text)
        token = r.text.split('name="token" value="')[1].split('"')[0]
        self.assertTrue((self.uploads / "import-tmp" / f"{token}.json").exists())
        r = self.post(f"{BASE}/soci/importa/conferma", {"token": token})
        self.assertRedirect(r, f"{BASE}/soci")
        self.assertFalse((self.uploads / "import-tmp" / f"{token}.json").exists())
        with self.db() as db:
            names = sorted(m.first_name for m in db.query(Member).all())
            self.assertEqual(names, ["Gia", "Luisa", "Mario"])
            mario = db.query(Member).filter(Member.first_name == "Mario").one()
            self.assertEqual(mario.birth_date, date(1980, 1, 1))
            self.assertEqual(mario.membership_status, "tesserato")
            self.assertEqual(mario.admitted_at, TODAY)
        # token già usato
        self.assertEqual(self.post(f"{BASE}/soci/importa/conferma", {"token": token}).status_code, 400)

    def test_token_bound_to_user(self) -> None:
        self.login("segreteria")
        r = self._upload(self.CSV)
        token = r.text.split('name="token" value="')[1].split('"')[0]
        self.login("admin")
        self.assertEqual(self.post(f"{BASE}/soci/importa/conferma", {"token": token}).status_code, 403)
        self.assertEqual(self.post(f"{BASE}/soci/importa/conferma", {"token": "../../x"}).status_code, 400)


class CertificatesTests(_Base):
    def _seed(self) -> None:
        with self.db() as db:
            make_member(db, "Scaduto", medical_certificate_expiry=TODAY - timedelta(days=5))
            make_member(db, "Presto", medical_certificate_expiry=TODAY + timedelta(days=20))
            make_member(db, "Lontano", medical_certificate_expiry=TODAY + timedelta(days=50))
            make_member(db, "Valido", medical_certificate_expiry=TODAY + timedelta(days=300))
            make_member(db, "Senza", membership_status="tesserato")
            make_member(db, "Cessato", ended_at=TODAY - timedelta(days=1), medical_certificate_expiry=TODAY - timedelta(days=9))

    def test_states(self) -> None:
        self._seed()
        self.login("lettura")
        t = self.client.get(f"{BASE}/certificati?stato=scaduto").text
        self.assertIn("Scaduto", t)
        self.assertNotIn("Cessato", t)
        t = self.client.get(f"{BASE}/certificati?stato=in_scadenza").text
        self.assertIn("Presto", t)
        self.assertNotIn("Lontano", t)
        self.assertIn("Lontano", self.client.get(f"{BASE}/certificati?stato=in_scadenza&giorni=60").text)
        self.assertIn("Senza", self.client.get(f"{BASE}/certificati?stato=mancante").text)
        self.assertIn("Valido", self.client.get(f"{BASE}/certificati?stato=validi").text)
        self.assertOk(self.client.get(f"{BASE}/certificati/export.csv?stato=scaduto"), "Scaduto")

    def test_reminder(self) -> None:
        self._seed()
        ids = self.ids()
        self.login("segreteria")
        sent = SendResult(sent=["a"], skipped=["x"])
        with mock.patch.object(routes_soci, "smtp_configured", return_value=True), mock.patch.object(
            routes_soci, "send_many", return_value=sent
        ) as send:
            r = self.post(
                f"{BASE}/certificati/promemoria",
                {"ids": [str(ids["Scaduto"])], "subject": "Ciao {nome} - {societa}", "body": "Scade il {scadenza}, {cognome}"},
            )
        self.assertRedirect(r)
        mails = send.call_args.args[1]
        self.assertEqual(len(mails), 1)
        self.assertEqual(mails[0].subject, f"Ciao Scaduto - Società Prova {self.tag}")
        self.assertIn(f"Scade il {(TODAY - timedelta(days=5)):%d/%m/%Y}, Prova", mails[0].body)
        page = self.client.get(f"{BASE}/certificati")
        self.assertIn("Promemoria inviati: 1", page.text)

    def test_reminder_without_smtp_does_not_send(self) -> None:
        self._seed()
        ids = self.ids()
        self.login("segreteria")
        with mock.patch.object(routes_soci, "smtp_configured", return_value=False), mock.patch.object(
            routes_soci, "send_many"
        ) as send:
            self.post(f"{BASE}/certificati/promemoria", {"ids": [str(ids["Scaduto"])], "subject": "s", "body": "b"})
        send.assert_not_called()

    def test_reminder_needs_edit_permission(self) -> None:
        self.login("lettura")
        self.assertEqual(self.post(f"{BASE}/certificati/promemoria", {"subject": "s", "body": "b"}).status_code, 403)


class LibroSociTests(_Base):
    def test_book_and_numbering(self) -> None:
        with self.db() as db:
            make_member(db, "Primo", admitted_at=date(2020, 1, 1), member_number=7, codice_fiscale="RSSMRA80A01F205X")
            make_member(db, "Terzo", admitted_at=date(2024, 5, 1))
            make_member(db, "Secondo", admitted_at=date(2022, 5, 1))
            make_member(db, "Ex", admitted_at=date(2019, 1, 1), ended_at=date(2021, 1, 1))
        self.login("segreteria")
        page = self.client.get(f"{BASE}/libro-soci")
        self.assertOk(page, "RSSMRA80A01F205X")
        self.assertNotIn("Prova Ex", page.text)
        self.assertIn("Prova Ex", self.client.get(f"{BASE}/libro-soci?vista=tutti").text)
        self.assertIn("Prova Ex", self.client.get(f"{BASE}/libro-soci?alla_data=2020-06-01").text)
        r = self.post(f"{BASE}/libro-soci/numera")
        self.assertRedirect(r)
        with self.db() as db:
            numbers = {m.first_name: m.member_number for m in db.query(Member).all()}
        self.assertEqual(numbers["Primo"], 7)
        self.assertEqual(numbers["Ex"], 8)
        self.assertEqual(numbers["Secondo"], 9)
        self.assertEqual(numbers["Terzo"], 10)
        self.assertOk(self.client.get(f"{BASE}/libro-soci/export.csv"), "Primo")
        self.login("tecnico")
        self.assertNotIn("RSSMRA80A01F205X", self.client.get(f"{BASE}/libro-soci").text)
        self.assertNotIn("RSSMRA80A01F205X", self.client.get(f"{BASE}/libro-soci/export.csv").text)


class IsolationTests(_Base):
    def test_other_society_member_is_hidden(self) -> None:
        with SessionLocal() as db:
            other = Organization(slug=f"test-altra-{self.tag}", name="Altra società")
            db.add(other)
            db.commit()
            other_id = other.id
        try:
            with scoped_session(other_id) as db:
                mid = make_member(db, "Estraneo")
                doc = MemberDocument(member_id=mid, original_name="s.pdf", stored_filename="s.pdf")
                db.add(doc)
                db.commit()
                did = doc.id
            (self.uploads / "s.pdf").write_bytes(b"segreto")
            self.login("admin")
            self.assertNotIn("Estraneo", self.client.get(f"{BASE}/soci?attivi=tutti").text)
            self.assertEqual(self.client.get(f"{BASE}/soci/{mid}").status_code, 404)
            self.assertEqual(self.client.get(f"{BASE}/soci/{mid}/documenti/{did}").status_code, 404)
            self.assertEqual(self.post(f"{BASE}/soci/{mid}", {"first_name": "X"}).status_code, 404)
            self.assertEqual(self.post(f"{BASE}/soci/{mid}/elimina").status_code, 404)
        finally:
            purge_org(other_id)


class AcsiTests(_Base):
    def test_404_without_feature(self) -> None:
        self.login("admin")
        self.assertEqual(self.client.get(f"{BASE}/tesseramento-acsi").status_code, 404)


class AcsiEnabledTests(_Base):
    features = {"acsi": True, "sito": True, "m4g": False, "lupo": False}

    def test_page(self) -> None:
        with self.db() as db:
            make_member(db, "Anna", payment_status="paid")
        self.login("segreteria")
        self.assertOk(self.client.get(f"{BASE}/tesseramento-acsi"), "Anna")
        self.assertEqual(self.client.get(f"{BASE}/tesseramento-acsi/export.zip", follow_redirects=False).status_code, 200)

    def test_upload_card_sets_member_completed(self) -> None:
        with self.db() as db:
            mid = make_member(db, "Anna", payment_status="paid")
        self.login("segreteria")
        self.post(f"{BASE}/tesseramento-acsi/{mid}/tessera", {}, files=[("files", ("t.pdf", io.BytesIO(b"x"), "application/pdf"))])
        with self.db() as db:
            self.assertEqual(db.get(Member, mid).membership_status, "tesserato")

    def test_read_only_forbidden(self) -> None:
        self.login("lettura")
        self.assertEqual(self.client.get(f"{BASE}/tesseramento-acsi").status_code, 403)


if __name__ == "__main__":
    unittest.main()
