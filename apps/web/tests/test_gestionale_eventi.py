"""Gestionale: eventi, iscrizioni, lista d'attesa, giorno gara, uscite soci."""
from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from gestionale_helpers import GestionaleTestCase

from app.database import SessionLocal  # noqa: E402
from app.gestionale.models import Organization  # noqa: E402
from app.gestionale.tenancy import SKIP_TENANT_FILTER, scoped_session  # noqa: E402
from app.models import Event, EventRegistration, EventWaitlistEntry, MemberRide  # noqa: E402

GOOD_JSON = (
    '{"sports":[{"key":"mtb","label":"Mountain bike","routes":'
    '[{"key":"corto","label":"Corto 35 km"},{"key":"lungo","label":"Lungo 80 km","medical_agonistic":true}]}]}'
)
P = "/gestionale"


def event_form(**extra):  # type: ignore[no-untyped-def]
    data = {
        "title": "Gran Fondo Prova",
        "date": (date.today() + timedelta(days=30)).isoformat(),
        "location": "Amaro",
        "activity": "Ciclismo",
        "medical_certificate_policy": "optional",
        "route_option_mode": "distances",
        "is_amaro_event": "1",
        "require_first_name": "1",
    }
    data.update(extra)
    return data


class EventiTests(GestionaleTestCase):
    def setUp(self) -> None:
        super().setUp()
        from sqlalchemy import text

        from app.database import engine

        with engine.begin() as conn:
            for table in ("event_waitlist_entries", "event_registrations", "events", "member_rides"):
                conn.execute(text(f"DELETE FROM {table} WHERE organization_id = :o"), {"o": self.org_id})

    def make_event(self, **kw):  # type: ignore[no-untyped-def]
        with self.db() as db:
            ev = Event(
                title=kw.pop("title", "Evento X"),
                slug=kw.pop("slug", f"ev-{self.tag}-{id(kw)}-{datetime.now().timestamp()}"),
                description="d",
                date=kw.pop("date", date.today() + timedelta(days=10)),
                location="Qui",
                activity="Ciclismo",
                **kw,
            )
            db.add(ev)
            db.commit()
            return ev.id

    def make_reg(self, event_id, **kw):  # type: ignore[no-untyped-def]
        with self.db() as db:
            reg = EventRegistration(event_id=event_id, **kw)
            db.add(reg)
            db.commit()
            return reg.id

    # --- editor ---------------------------------------------------------------
    def test_create_and_edit(self) -> None:
        self.login("segreteria")
        self.assertOk(self.client.get(f"{P}/eventi/nuovo"), "Dati principali")
        r = self.post(f"{P}/eventi/nuovo", event_form(event_activities_config=GOOD_JSON, medical_certificate_policy="required", event_price_cents="25,50"))
        self.assertRedirect(r, f"{P}/eventi/")
        with self.db() as db:
            ev = db.query(Event).filter(Event.title == "Gran Fondo Prova").one()
            self.assertEqual(ev.slug, "gran-fondo-prova")
            self.assertEqual(ev.event_price_cents, 2550)
            self.assertTrue(ev.require_medical_certificate)
            eid = ev.id
        page = self.client.get(f"{P}/eventi/{eid}")
        self.assertOk(page, "Gran Fondo Prova")
        self.assertIn("/eventi/gran-fondo-prova", page.text)  # link pagina pubblica
        r = self.post(f"{P}/eventi/{eid}", event_form(title="Nuovo titolo", medical_certificate_policy="optional"))
        self.assertRedirect(r)
        with self.db() as db:
            ev = db.get(Event, eid)
            self.assertEqual(ev.title, "Nuovo titolo")
            self.assertEqual(ev.slug, "gran-fondo-prova")
            self.assertFalse(ev.require_medical_certificate)

    def test_validation_errors(self) -> None:
        self.login("segreteria")
        r = self.post(f"{P}/eventi/nuovo", event_form(event_activities_config="{non json"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("JSON", r.text)
        r = self.post(f"{P}/eventi/nuovo", event_form(event_activities_config='{"sports":[{"key":"A B","label":"x","routes":[]}]}'))
        self.assertEqual(r.status_code, 400)
        r = self.post(f"{P}/eventi/nuovo", event_form(title="", location="", date="31/31/2026", event_price_cents="abc"))
        self.assertEqual(r.status_code, 400)
        for text in ("Titolo", "Luogo", "data", "Quota evento"):
            self.assertIn(text, r.text)
        with self.db() as db:
            self.assertEqual(db.query(Event).count(), 0)

    def test_edit_with_errors_keeps_form(self) -> None:
        eid = self.make_event(title="Da modificare")
        self.login("segreteria")
        r = self.post(f"{P}/eventi/{eid}", event_form(title="Titolo nuovo", event_activities_config="{rotto"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("Titolo nuovo", r.text)
        with self.db() as db:
            self.assertEqual(db.get(Event, eid).title, "Da modificare")

    def test_slug_unique_across_orgs(self) -> None:
        with SessionLocal() as db:
            other = Organization(slug=f"test-altra-{self.tag}", name="Altra")
            db.add(other)
            db.flush()
            db.add(Event(title="Gara Comune", slug="gara-comune", description="", organization_id=other.id, date=date.today()))
            db.commit()
            other_id = other.id
        try:
            self.login("segreteria")
            self.post(f"{P}/eventi/nuovo", event_form(title="Gara Comune"))
            with self.db() as db:
                self.assertEqual(db.query(Event).one().slug, "gara-comune-2")
        finally:
            from gestionale_helpers import purge_org

            purge_org(other_id)

    # --- bozze ------------------------------------------------------------------
    def test_draft_preview_publish(self) -> None:
        self.login("segreteria")
        # a una bozza basta il titolo; senza titolo no
        self.assertEqual(self.post(f"{P}/eventi/nuovo", {"title": "", "action": "draft"}).status_code, 400)
        r = self.post(f"{P}/eventi/nuovo", {"title": "Gara Segreta", "is_amaro_event": "1", "action": "preview"})
        with self.db() as db:
            ev = db.query(Event).one()
            eid = ev.id
            self.assertTrue(ev.is_draft)
        self.assertRedirect(r, f"{P}/eventi/{eid}/anteprima")
        page = self.client.get(f"{P}/eventi/{eid}/anteprima")
        self.assertOk(page, "Gara Segreta")
        self.assertIn("bozza", page.text)
        self.assertRegex(page.text, r"disabled>Invia iscrizione")
        self.assertEqual(page.headers["cache-control"], "no-store")
        self.assertIn("Gara Segreta", self.client.get(f"{P}/eventi?tab=bozze").text)
        self.assertIn("Pubblica sul sito", self.client.get(f"{P}/eventi/{eid}").text)
        # per pubblicare servono data, luogo e attività; l'errore non la pubblica
        r = self.post(f"{P}/eventi/{eid}", {"title": "Gara Segreta", "action": "publish"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Pubblica sul sito", r.text)
        with self.db() as db:
            self.assertTrue(db.get(Event, eid).is_draft)
        self.assertRedirect(self.post(f"{P}/eventi/{eid}", event_form(title="Gara Segreta", action="draft")))
        with self.db() as db:
            self.assertTrue(db.get(Event, eid).is_draft)
        self.assertRedirect(self.post(f"{P}/eventi/{eid}", event_form(title="Gara Segreta", action="publish")))
        with self.db() as db:
            self.assertFalse(db.get(Event, eid).is_draft)
        # un salvataggio normale non la toglie dal sito; "Riporta in bozza" sì
        self.post(f"{P}/eventi/{eid}", event_form(title="Gara Segreta", action="save"))
        with self.db() as db:
            self.assertFalse(db.get(Event, eid).is_draft)
        self.assertRedirect(self.post(f"{P}/eventi/{eid}/bozza"))
        with self.db() as db:
            self.assertTrue(db.get(Event, eid).is_draft)

    def test_draft_permissions(self) -> None:
        eid = self.make_event(title="Riservata", is_draft=True)
        self.assertNotIn("Riservata", self.client.get(f"{P}/eventi/{eid}/anteprima").text)
        self.login("lettura")
        self.assertOk(self.client.get(f"{P}/eventi/{eid}/anteprima"), "Riservata")
        self.assertEqual(self.post(f"{P}/eventi/{eid}/bozza").status_code, 403)

    def test_draft_hidden_on_site(self) -> None:
        # società 1 = quella del dominio nei test; righe tolte alla fine
        slug, today = f"bozza-{self.tag}", date.today()
        with SessionLocal() as db:
            ev = Event(title=f"Segreto {self.tag}", slug=slug, description="", date=today, is_featured=True,
                       is_amaro_event=True, food_online_open=True, is_draft=True, organization_id=1,
                       route_gpx_urls="corto|https://example.test/x.gpx|Corto")
            db.add(ev)
            db.commit()
            eid = ev.id
        try:
            urls = [("get", ""), ("get", "/route-gpx/corto"), ("get", "/cibo"), ("post", "/cibo"),
                    ("post", "/iscrizione"), ("post", "/lista-attesa")]
            for method, path in urls:
                self.assertEqual(getattr(self.client, method)(f"/eventi/{slug}{path}").status_code, 404, path)
            for path in ("/", "/calendario", "/sitemap.xml"):
                r = self.client.get(path)
                self.assertEqual(r.status_code, 200, path)
                self.assertNotIn(slug, r.text, path)
                self.assertNotIn(f"Segreto {self.tag}", r.text, path)
            with SessionLocal() as db:
                db.get(Event, eid).is_draft = False
                db.commit()
            self.assertEqual(self.client.get(f"/eventi/{slug}").status_code, 200)
            for path in ("/calendario", "/sitemap.xml"):
                self.assertIn(slug, self.client.get(path).text, path)
        finally:
            with SessionLocal() as db:
                db.delete(db.get(Event, eid))
                db.commit()

    def test_duplicate(self) -> None:
        eid = self.make_event(title="Originale", is_featured=True, registration_capacity=50, date=date(2026, 6, 1))
        self.make_reg(eid, first_name="A", last_name="B")
        self.login("segreteria")
        r = self.post(f"{P}/eventi/{eid}/duplica")
        self.assertRedirect(r, f"{P}/eventi/")
        with self.db() as db:
            copy = db.query(Event).filter(Event.title == "Originale (copia)").one()
            self.assertEqual(copy.date, date(2027, 6, 1))
            self.assertFalse(copy.is_featured)
            self.assertTrue(copy.is_draft)
            self.assertEqual(copy.registration_capacity, 50)
            self.assertNotEqual(copy.slug, db.get(Event, eid).slug)
            self.assertEqual(db.query(EventRegistration).filter(EventRegistration.event_id == copy.id).count(), 0)

    def test_delete_rules(self) -> None:
        free = self.make_event(title="Senza paganti")
        self.make_reg(free, first_name="A", payment_status="pending", total_amount_cents=1000)
        self.login("segreteria")
        self.assertRedirect(self.post(f"{P}/eventi/{free}/elimina"), f"{P}/eventi")
        with self.db() as db:
            self.assertEqual(db.query(EventRegistration).filter(EventRegistration.event_id == free).count(), 0)
        paid = self.make_event(title="Con paganti")
        self.make_reg(paid, first_name="B", payment_status="paid", total_amount_cents=1000)
        r = self.post(f"{P}/eventi/{paid}/elimina")
        self.assertEqual(r.status_code, 403)
        self.assertIn("amministratore", r.text)
        self.login("admin")
        self.assertRedirect(self.post(f"{P}/eventi/{paid}/elimina"))
        with self.db() as db:
            self.assertIsNone(db.query(Event).filter(Event.id == paid).first())

    def test_list_tabs(self) -> None:
        self.make_event(title="Futuro Uno", date=date.today() + timedelta(days=5))
        self.make_event(title="Passato Uno", date=date.today() - timedelta(days=5))
        self.login("lettura")
        r = self.client.get(f"{P}/eventi")
        self.assertIn("Futuro Uno", r.text)
        self.assertNotIn("Passato Uno", r.text)
        r = self.client.get(f"{P}/eventi?tab=passati")
        self.assertIn("Passato Uno", r.text)
        self.assertNotIn("Futuro Uno", r.text)
        self.assertIn("Passato Uno", self.client.get(f"{P}/eventi?tab=tutti").text)
        self.assertNotIn("Futuro Uno", self.client.get(f"{P}/eventi?tab=tutti&q=Passato").text)

    def test_permissions(self) -> None:
        eid = self.make_event()
        self.login("lettura")
        self.assertOk(self.client.get(f"{P}/eventi/{eid}"))
        self.assertEqual(self.client.get(f"{P}/eventi/nuovo").status_code, 403)
        self.assertEqual(self.post(f"{P}/eventi/{eid}", event_form()).status_code, 403)
        self.assertEqual(self.post(f"{P}/eventi/{eid}/elimina").status_code, 403)
        self.assertEqual(self.post(f"{P}/uscite/nuova", {"title": "x", "date": "2030-01-01"}).status_code, 403)

    # --- iscrizioni --------------------------------------------------------------
    def setup_regs(self):  # type: ignore[no-untyped-def]
        eid = self.make_event(title="Con iscritti", registration_capacity=10, enable_route_option=True)
        now = datetime.now(timezone.utc)
        ids = {
            "ada": self.make_reg(eid, first_name="Ada", last_name="Rossi", email="ada@example.test", payment_status="paid", total_amount_cents=3000, route_length="corto", discipline="bici", intolerances="glutine", jersey_size="M", jersey_gender="donna", medical_stored_filename="cert-ada.pdf", medical_original_name="cert.pdf", medical_content_type="application/pdf"),
            "bruno": self.make_reg(eid, first_name="Bruno", last_name="Bianchi", payment_status="pending", total_amount_cents=3000, route_length="lungo", discipline="bici", bib_number="7"),
            "carla": self.make_reg(eid, first_name="Carla", last_name="Verdi", payment_status="paid", total_amount_cents=3000, route_length="corto", checked_in_at=now),
        }
        return eid, ids

    def test_registrations_list_and_filters(self) -> None:
        eid, _ = self.setup_regs()
        self.login("segreteria")
        r = self.client.get(f"{P}/eventi/{eid}/iscrizioni")
        self.assertOk(r, "Ada Rossi")
        self.assertIn("glutine", r.text)  # intolleranze aggregate (soci.sensitive)
        self.assertIn("Bruno", r.text)
        r = self.client.get(f"{P}/eventi/{eid}/iscrizioni?pagamento=pagato")
        self.assertIn("Ada Rossi", r.text)
        self.assertNotIn("Bruno Bianchi", r.text)
        r = self.client.get(f"{P}/eventi/{eid}/iscrizioni?pagamento=da_pagare")
        self.assertIn("Bruno Bianchi", r.text)
        self.assertNotIn("Ada Rossi", r.text)
        r = self.client.get(f"{P}/eventi/{eid}/iscrizioni?percorso=lungo")
        self.assertIn("Bruno Bianchi", r.text)
        self.assertNotIn("Carla Verdi", r.text)
        r = self.client.get(f"{P}/eventi/{eid}/iscrizioni?checkin=si")
        self.assertIn("Carla Verdi", r.text)
        self.assertNotIn("Ada Rossi", r.text)
        r = self.client.get(f"{P}/eventi/{eid}/iscrizioni?q=verdi")
        self.assertIn("Carla Verdi", r.text)
        self.assertNotIn("Bruno Bianchi", r.text)
        # il tecnico non vede intolleranze né documenti
        self.login("tecnico")
        r = self.client.get(f"{P}/eventi/{eid}/iscrizioni")
        self.assertOk(r, "Ada Rossi")
        self.assertNotIn("glutine", r.text)
        self.assertNotIn("/file/medical", r.text)

    def test_payment_checkin_bib_actions(self) -> None:
        eid, ids = self.setup_regs()
        self.login("segreteria")
        url = f"{P}/eventi/{eid}/iscrizioni/{ids['bruno']}/azione"
        self.assertRedirect(self.post(url, {"action": "paid"}))
        self.assertRedirect(self.post(url, {"action": "checkin"}))
        with self.db() as db:
            reg = db.get(EventRegistration, ids["bruno"])
            self.assertEqual(reg.payment_status, "paid")
            self.assertIsNotNone(reg.checked_in_at)
        self.post(url, {"action": "uncheckin"})
        self.post(url, {"action": "unpaid"})
        with self.db() as db:
            reg = db.get(EventRegistration, ids["bruno"])
            self.assertEqual(reg.payment_status, "pending")
            self.assertIsNone(reg.checked_in_at)
        # pettorale duplicato rifiutato
        self.post(f"{P}/eventi/{eid}/iscrizioni/{ids['ada']}/azione", {"action": "bib", "bib_number": "7"})
        with self.db() as db:
            self.assertIsNone(db.get(EventRegistration, ids["ada"]).bib_number)
        self.assertEqual(self.post(url, {"action": "boh"}).status_code, 400)

    def test_assign_bibs(self) -> None:
        eid, ids = self.setup_regs()  # bruno ha già il 7 ma non ha pagato
        self.login("segreteria")
        self.assertRedirect(self.post(f"{P}/eventi/{eid}/iscrizioni/assegna-pettorali"))
        with self.db() as db:
            get = lambda k: db.get(EventRegistration, ids[k]).bib_number  # noqa: E731
            self.assertEqual(get("ada"), "8")
            self.assertEqual(get("carla"), "9")
            self.assertEqual(get("bruno"), "7")

    def test_registration_detail_edit(self) -> None:
        eid, ids = self.setup_regs()
        self.login("segreteria")
        url = f"{P}/eventi/{eid}/iscrizioni/{ids['bruno']}"
        self.assertOk(self.client.get(url), "Bruno")
        data = {"first_name": "Bruno", "last_name": "Neri", "payment_status": "paid", "total_amount": "12,50", "bib_number": "99", "admin_notes": "ok", "checked_in": "1", "lunch_guests": "2"}
        self.assertRedirect(self.post(url, data))
        with self.db() as db:
            reg = db.get(EventRegistration, ids["bruno"])
            self.assertEqual((reg.last_name, reg.total_amount_cents, reg.bib_number, reg.admin_notes, reg.lunch_guests), ("Neri", 1250, "99", "ok", 2))
            self.assertIsNotNone(reg.checked_in_at)
        r = self.post(url, {**data, "total_amount": "xx"})
        self.assertEqual(r.status_code, 400)
        r = self.post(url, {**data, "payment_status": "boh"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.get(f"{P}/eventi/{eid}/iscrizioni/999999").status_code, 404)

    def test_delete_registration(self) -> None:
        eid, ids = self.setup_regs()
        self.login("segreteria")
        self.assertRedirect(self.post(f"{P}/eventi/{eid}/iscrizioni/{ids['bruno']}/elimina"))
        self.assertEqual(self.post(f"{P}/eventi/{eid}/iscrizioni/{ids['ada']}/elimina").status_code, 403)

    def test_export_csv(self) -> None:
        eid, _ = self.setup_regs()
        self.login("segreteria")
        r = self.client.get(f"{P}/eventi/{eid}/iscrizioni/export.csv")
        self.assertOk(r, "Rossi")
        self.assertIn("text/csv", r.headers["content-type"])
        self.assertIn("Intolleranze", r.text)
        self.assertIn("glutine", r.text)
        self.assertIn("30,00", r.text)
        self.login("tecnico")
        r = self.client.get(f"{P}/eventi/{eid}/iscrizioni/export.csv")
        self.assertOk(r, "Rossi")
        self.assertNotIn("Intolleranze", r.text)
        self.assertNotIn("glutine", r.text)

    def test_file_download(self) -> None:
        eid, ids = self.setup_regs()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "cert-ada.pdf").write_bytes(b"%PDF-1.4 prova")
            with mock.patch("app.main.UPLOADS_DIR", Path(tmp)):
                self.login("segreteria")
                url = f"{P}/eventi/{eid}/iscrizioni/{ids['ada']}/file/medical"
                r = self.client.get(url)
                self.assertOk(r)
                self.assertEqual(r.content, b"%PDF-1.4 prova")
                self.assertEqual(self.client.get(f"{P}/eventi/{eid}/iscrizioni/{ids['ada']}/file/waiver").status_code, 404)
                self.assertEqual(self.client.get(f"{P}/eventi/{eid}/iscrizioni/{ids['ada']}/file/altro").status_code, 400)
                other = self.make_event(title="Altro evento")
                self.assertEqual(self.client.get(f"{P}/eventi/{other}/iscrizioni/{ids['ada']}/file/medical").status_code, 404)
                self.login("tecnico")
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_file_other_org_404(self) -> None:
        with SessionLocal() as db:
            other = Organization(slug=f"test-file-{self.tag}", name="Altra")
            db.add(other)
            db.flush()
            ev = Event(title="Estranea", slug=f"estranea-{self.tag}", description="", organization_id=other.id, date=date.today())
            db.add(ev)
            db.flush()
            reg = EventRegistration(event_id=ev.id, organization_id=other.id, first_name="X", medical_stored_filename="x.pdf")
            db.add(reg)
            db.commit()
            eid, rid, oid = ev.id, reg.id, other.id
        try:
            self.login("admin")
            self.assertEqual(self.client.get(f"{P}/eventi/{eid}/iscrizioni/{rid}/file/medical").status_code, 404)
            self.assertEqual(self.client.get(f"{P}/eventi/{eid}/iscrizioni").status_code, 404)
        finally:
            from gestionale_helpers import purge_org

            purge_org(oid)

    # --- lista d'attesa e giorno gara -----------------------------------------------
    def test_waitlist(self) -> None:
        eid = self.make_event()
        with self.db() as db:
            entry = EventWaitlistEntry(event_id=eid, first_name="Wanda", last_name="Attesa", phone="333", email="w@example.test")
            db.add(entry)
            db.commit()
            entry_id = entry.id
        self.login("segreteria")
        self.assertOk(self.client.get(f"{P}/eventi/{eid}/lista-attesa"), "Wanda")
        r = self.client.get(f"{P}/eventi/{eid}/lista-attesa/export.csv")
        self.assertOk(r, "w@example.test")
        self.assertRedirect(self.post(f"{P}/eventi/{eid}/lista-attesa/{entry_id}/elimina"))
        with self.db() as db:
            self.assertEqual(db.query(EventWaitlistEntry).count(), 0)

    def test_giorno_gara(self) -> None:
        eid, ids = self.setup_regs()
        self.login("segreteria")
        r = self.client.get(f"{P}/eventi/{eid}/giorno-gara")
        self.assertOk(r, "Bruno Bianchi")
        self.assertIn("Non pagato", r.text)
        r = self.client.get(f"{P}/eventi/{eid}/giorno-gara?q=7")  # pettorale
        self.assertIn("Bruno Bianchi", r.text)
        self.assertNotIn("Ada Rossi", r.text)
        r = self.post(f"{P}/eventi/{eid}/iscrizioni/{ids['ada']}/azione", {"action": "checkin", "back": "gara", "q": "ada"})
        self.assertRedirect(r, f"{P}/eventi/{eid}/giorno-gara?q=ada")
        # lettura: vede la pagina ma non può fare check-in
        self.login("lettura")
        self.assertOk(self.client.get(f"{P}/eventi/{eid}/giorno-gara"))
        self.assertEqual(self.post(f"{P}/eventi/{eid}/iscrizioni/{ids['ada']}/azione", {"action": "uncheckin"}).status_code, 403)

    # --- uscite ------------------------------------------------------------------------
    def test_rides_crud(self) -> None:
        self.login("tecnico")
        day = (date.today() + timedelta(days=3)).isoformat()
        r = self.post(f"{P}/uscite/nuova", {"title": "Giro del lago", "date": day, "start_time": "8.30", "distance_km": "60"})
        self.assertRedirect(r, f"{P}/uscite")
        with self.db() as db:
            ride = db.query(MemberRide).one()
            self.assertEqual((ride.start_time, ride.distance_km), ("08:30", 60))
            rid = ride.id
        self.post(f"{P}/uscite/{rid}", {"title": "Giro", "date": day, "start_time": "8"})
        with self.db() as db:
            self.assertEqual(db.get(MemberRide, rid).start_time, "08:00")
        self.assertEqual(self.post(f"{P}/uscite/{rid}", {"title": "Giro", "date": day, "start_time": "25:99"}).status_code, 400)
        self.assertEqual(self.post(f"{P}/uscite/nuova", {"title": "", "date": ""}).status_code, 400)
        self.assertOk(self.client.get(f"{P}/uscite"), "Giro")
        self.assertRedirect(self.post(f"{P}/uscite/{rid}/duplica"))
        with self.db() as db:
            dates = sorted(r.date for r in db.query(MemberRide).all())
            self.assertEqual(dates[1] - dates[0], timedelta(days=7))
        self.assertOk(self.client.get(f"{P}/uscite?tab=passate"))
        self.assertRedirect(self.post(f"{P}/uscite/{rid}/elimina"), f"{P}/uscite")
        with self.db() as db:
            self.assertEqual(db.query(MemberRide).count(), 1)

    def test_rides_read_only(self) -> None:
        self.login("lettura")
        self.assertOk(self.client.get(f"{P}/uscite"))
        self.assertEqual(self.client.get(f"{P}/uscite/nuova").status_code, 403)


if __name__ == "__main__":
    unittest.main()
