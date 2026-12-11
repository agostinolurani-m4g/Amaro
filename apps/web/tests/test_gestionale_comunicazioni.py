"""Gestionale: segmenti di destinatari, anteprima, prova, invio, permessi, isolamento."""
from __future__ import annotations

import unittest
from datetime import date, timedelta
from unittest import mock

from gestionale_helpers import GestionaleTestCase  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.database import SessionLocal, engine  # noqa: E402
from app.gestionale import mailer, segmenti  # noqa: E402
from app.gestionale.mailer import SendResult  # noqa: E402
from app.gestionale.models import AuditLog  # noqa: E402
from app.gestionale.models_comunicazioni import Communication, CommunicationRecipient  # noqa: E402
from app.models import Event, EventRegistration, Member  # noqa: E402

TODAY = date.today()


def _member(tag: str, key: str, first: str, **extra) -> Member:  # type: ignore[no-untyped-def]
    email = extra.pop("email", f"{key}-{tag}@example.test")
    return Member(
        name=f"{first} Test",
        first_name=first,
        last_name="Test",
        email=email,
        membership_type="socio",
        **extra,
    )


class ComunicazioniBase(GestionaleTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        t = cls.tag
        with cls_db(cls) as db:
            db.add_all(
                [
                    _member(t, "a", "Anna", membership_status="tesserato", payment_status="paid",
                            season_year=TODAY.year, medical_certificate_expiry=TODAY + timedelta(days=200)),
                    _member(t, "b", "Bruno", membership_status="da_tesserare", payment_status="pending",
                            season_year=TODAY.year - 1, medical_certificate_expiry=TODAY - timedelta(days=5)),
                    _member(t, "c", "Carla", membership_status="tesserato", payment_status="paid",
                            season_year=TODAY.year - 1, medical_certificate_expiry=TODAY + timedelta(days=10)),
                    _member(t, "d", "Dario", membership_status="tesserato", payment_status="paid",
                            season_year=TODAY.year, ended_at=TODAY - timedelta(days=30)),
                    _member(t, "e", "Elena", membership_status="da_tesserare", email="non-valida"),
                    _member(t, "f", "Anna2", membership_status="da_tesserare", email=f"a-{t}@example.test"),
                ]
            )
            event = Event(title="Gara Test", slug=f"gara-{t}", date=TODAY + timedelta(days=20))
            db.add(event)
            db.flush()
            cls.event_id = event.id
            db.add_all(
                [
                    EventRegistration(event_id=event.id, first_name="Iscr", last_name="Pagato",
                                      email=f"iscr1-{t}@example.test", payment_status="paid"),
                    EventRegistration(event_id=event.id, first_name="Iscr", last_name="Nonpagato",
                                      email=f"iscr2-{t}@example.test", payment_status="pending"),
                ]
            )
            db.commit()

    def emails(self, code: str, **kw):  # type: ignore[no-untyped-def]
        with self.db() as db:
            return sorted(r["email"] for r in segmenti.recipients_for(db, self.org_id, code, **kw))

    def e(self, key: str) -> str:
        return f"{key}-{self.tag}@example.test"

    def new_form(self, action: str, **over):  # type: ignore[no-untyped-def]
        data = {"azione": action, "segment": "attivi", "subject": "Ciao {nome}", "body": "Caro {nome} {cognome}, da {societa}."}
        data.update(over)
        return data


def cls_db(cls):  # type: ignore[no-untyped-def]
    from app.gestionale.tenancy import scoped_session

    return scoped_session(cls.org_id)


class SegmentTests(ComunicazioniBase):
    def test_segments(self) -> None:
        e = self.e
        self.assertEqual(self.emails("attivi"), sorted([e("a"), e("b"), e("c"), "non-valida", e("a")]))
        self.assertEqual(self.emails("stagione"), [e("a")])
        self.assertEqual(self.emails("tesserati"), sorted([e("a"), e("c")]))
        self.assertEqual(self.emails("da_tesserare"), sorted([e("b"), "non-valida", e("a")]))
        self.assertEqual(self.emails("quota_non_pagata"), sorted([e("b"), "non-valida", e("a")]))
        self.assertEqual(self.emails("cert_scaduto"), [e("b")])
        self.assertEqual(self.emails("cert_in_scadenza"), [e("c")])
        self.assertEqual(self.emails("evento", event_id=self.event_id), sorted([e("iscr1"), e("iscr2")]))
        self.assertEqual(self.emails("evento", event_id=self.event_id, only_paid=True), [e("iscr1")])
        self.assertEqual(self.emails("evento"), [])
        staff = self.emails("staff")
        self.assertEqual(len(staff), len(self.roles))
        self.assertIn(self.login_for("admin"), staff)
        self.assertEqual(self.emails("boh"), [])

    def test_render_text(self) -> None:
        self.assertEqual(segmenti.render_text("{nome} {cognome} @ {societa} {x}", "A", "B", "S"), "A B @ S {x}")


class SendTests(ComunicazioniBase):
    def sender(self, fail: set[str] | None = None):  # type: ignore[no-untyped-def]
        sent_mails: list = []

        def fake(org, mails):  # type: ignore[no-untyped-def]
            result = SendResult()
            for m in mails:
                sent_mails.append(m)
                (result.failed if fail and m.to in fail else result.sent).append(m.to)
            return result

        return fake, sent_mails

    def test_permissions(self) -> None:
        self.login("tesoreria")
        self.assertEqual(self.client.get("/gestionale/comunicazioni").status_code, 403)
        self.login("lettura")
        self.assertOk(self.client.get("/gestionale/comunicazioni"), "Comunicazioni")
        self.assertEqual(self.client.get("/gestionale/comunicazioni/nuova").status_code, 403)
        self.assertEqual(self.post("/gestionale/comunicazioni/nuova", self.new_form("invia")).status_code, 403)

    def test_preview(self) -> None:
        self.login("segreteria")
        self.assertOk(self.client.get("/gestionale/comunicazioni/nuova"), "Nuova comunicazione")
        r = self.post("/gestionale/comunicazioni/nuova", self.new_form("anteprima"))
        self.assertOk(r, "Anteprima")
        self.assertIn("<strong>3</strong> destinatari", r.text)  # a, b, c (a2 duplicato di a, "non-valida" saltata)
        self.assertIn("1 senza email valida", r.text)
        self.assertIn("Anna Test", r.text)
        self.assertIn("Ciao Anna", r.text)  # esempio col primo destinatario
        self.assertIn("da Società Prova", r.text)

    def test_trial(self) -> None:
        self.login("segreteria")
        fake, sent = self.sender()
        with mock.patch.object(mailer, "smtp_configured", return_value=True), \
                mock.patch.object(mailer, "send_many", fake):
            r = self.post("/gestionale/comunicazioni/nuova", self.new_form("prova"))
        self.assertOk(r, "Email di prova inviata")
        self.assertEqual([m.to for m in sent], [self.login_for("segreteria")])
        self.assertTrue(sent[0].subject.startswith("[PROVA]"))
        # senza email nel profilo
        with SessionLocal() as db:
            from app.gestionale.models import StaffUser

            db.query(StaffUser).filter(StaffUser.id == self.user_ids["segreteria"]).update({"email": None})
            db.commit()
        try:
            with mock.patch.object(mailer, "smtp_configured", return_value=True), \
                    mock.patch.object(mailer, "send_many", fake):
                r = self.post("/gestionale/comunicazioni/nuova", self.new_form("prova"))
            self.assertEqual(r.status_code, 400)
            self.assertIn("manca un", r.text)
        finally:
            with SessionLocal() as db:
                from app.gestionale.models import StaffUser

                db.query(StaffUser).filter(StaffUser.id == self.user_ids["segreteria"]).update(
                    {"email": self.login_for("segreteria")}
                )
                db.commit()

    def test_no_smtp_blocks_send(self) -> None:
        self.login("segreteria")
        with mock.patch.object(mailer, "smtp_configured", return_value=False):
            r = self.post("/gestionale/comunicazioni/nuova", self.new_form("invia"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("non è configurato", r.text)

    def test_send_with_counters(self) -> None:
        self.login("segreteria")
        fake, sent = self.sender(fail={self.e("c")})
        with mock.patch.object(mailer, "smtp_configured", return_value=True), \
                mock.patch.object(mailer, "send_many", fake):
            r = self.post("/gestionale/comunicazioni/nuova", self.new_form("invia"))
        self.assertRedirect(r, "/gestionale/comunicazioni/")
        comm_id = int(r.headers["location"].rsplit("/", 1)[1])
        with self.db() as db:
            comm = db.get(Communication, comm_id)
            rows = db.query(CommunicationRecipient).filter_by(communication_id=comm_id).all()
            audit = db.query(AuditLog).filter(AuditLog.action == "invia").first()
        self.assertIsNotNone(audit)
        self.assertEqual(comm.recipients_count, 4)  # a, b, c + non valida (a2 è doppione)
        self.assertEqual((comm.sent_count, comm.failed_count, comm.skipped_count), (2, 1, 1))
        self.assertEqual(comm.status, "errore")
        by_email = {x.email: x.status for x in rows}
        self.assertEqual(by_email[self.e("a")], "inviata")
        self.assertEqual(by_email[self.e("c")], "errore")
        self.assertEqual(by_email["non-valida"], "saltata")
        self.assertEqual(len(rows), 4)
        self.assertEqual(len(sent), 3)
        subjects = {m.to: (m.subject, m.body) for m in sent}
        self.assertEqual(subjects[self.e("a")][0], "Ciao Anna")
        self.assertIn("da Società Prova", subjects[self.e("a")][1])
        # dettaglio e storico
        detail = self.client.get(f"/gestionale/comunicazioni/{comm_id}")
        self.assertOk(detail, "Con errori")
        self.assertIn("non-valida", detail.text)
        self.assertIn("Ciao {nome}", self.client.get("/gestionale/comunicazioni").text)

    def test_send_all_ok(self) -> None:
        self.login("admin")
        fake, sent = self.sender()
        with mock.patch.object(mailer, "smtp_configured", return_value=True), \
                mock.patch.object(mailer, "send_many", fake):
            r = self.post("/gestionale/comunicazioni/nuova",
                          self.new_form("invia", segment="evento", event_id=str(self.event_id), only_paid="1"))
        comm_id = int(r.headers["location"].rsplit("/", 1)[1])
        with self.db() as db:
            comm = db.get(Communication, comm_id)
        self.assertEqual(comm.status, "inviata")
        self.assertEqual((comm.sent_count, comm.failed_count, comm.skipped_count), (1, 0, 0))
        self.assertIn("solo pagati", comm.segment_label)
        self.assertIsNotNone(comm.sent_at)

    def test_isolation(self) -> None:
        with SessionLocal() as db:
            other = Communication(organization_id=987654, subject="Altrui", body="x", segment="attivi")
            db.add(other)
            db.commit()
            other_id = other.id
        try:
            self.login("admin")
            self.assertEqual(self.client.get(f"/gestionale/comunicazioni/{other_id}").status_code, 404)
            self.assertNotIn("Altrui", self.client.get("/gestionale/comunicazioni").text)
        finally:
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM communications WHERE id = :i"), {"i": other_id})


if __name__ == "__main__":
    unittest.main()
