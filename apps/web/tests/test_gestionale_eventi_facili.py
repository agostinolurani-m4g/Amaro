"""Eventi facili: modulo rapido, lista staff, prima ti segni poi paghi, pagina personale, foto, tempi."""
from __future__ import annotations

import re
import unittest
from datetime import date, timedelta
from io import BytesIO
from unittest import mock

from gestionale_helpers import GestionaleTestCase

from fastapi.testclient import TestClient
from PIL import Image

from app import eventi_public, main
from app.gestionale import contabilita, eventi_messaggi as msg, eventi_pagamenti as pag, eventi_service as svc
from app.gestionale import giornata_service as gs, mailer
from app.gestionale.models import Organization
from app.gestionale.models_contabilita import LedgerEntry
from app.gestionale.models_eventi import EventPhoto, RegistrationPayment
from app.gestionale.models_giornata import EventStation
from app.gestionale.tenancy import invalidate_host_cache
from app.models import Event, EventRegistration, Photo

P = "/gestionale"
WA = "https://chat.whatsapp.com/AbCdEf123456"


def jpg(color: str = "red") -> bytes:
    out = BytesIO()
    Image.new("RGB", (60, 40), color).save(out, "JPEG")
    return out.getvalue()


class Base(GestionaleTestCase):
    roles = ("admin", "segreteria", "tesoreria", "lettura", "volontario")

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.host = f"{cls.tag}.example.test"
        with cls.db(cls) as db:  # type: ignore[arg-type]
            org = db.get(Organization, cls.org_id)
            org.hostnames = cls.host
            org.pay_paypal = "https://www.paypal.com/paypalme/amaroprova"
            db.commit()
        invalidate_host_cache()

    def setUp(self) -> None:
        super().setUp()
        eventi_public._find_sent.clear()
        self.site = TestClient(main.app, base_url=f"http://{self.host}")
        self.mails: list[mailer.OutgoingEmail] = []

        def fake_send(org, mails):  # type: ignore[no-untyped-def]
            self.mails.extend(mails)
            return mailer.SendResult(sent=[m.to for m in mails])

        for patch in (
            mock.patch.object(mailer, "send_many", side_effect=fake_send),
            mock.patch.object(mailer, "smtp_configured", return_value=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    # --- dati ---------------------------------------------------------------
    def quick(self, **over) -> int:  # type: ignore[no-untyped-def]
        data = {
            "title": "Gita al lago", "date": date.today().isoformat(), "location": "Lecco", "meeting_time": "8.30",
            "pay": "dopo", "price": "", "routes": "Lungo 100 km\nCorto 40 km", "lunch": "1", "lunch_price": "12",
            "pack": "1", "timing": "1", "whatsapp_url": WA, "description": "Si va al lago.", **over,
        }
        self.login("segreteria")
        r = self.post(f"{P}/eventi/rapido", data)
        self.assertRedirect(r, f"{P}/eventi/")
        return int(r.headers["location"].split("/")[3])

    def event(self, db, eid: int) -> Event:  # type: ignore[no-untyped-def]
        return db.get(Event, eid)

    def signup(self, eid: int, first: str = "Ada", last: str = "Rossi", route: str = "Corto 40 km", lunches: int = 0):  # type: ignore[no-untyped-def]
        with self.db() as db:
            ev = self.event(db, eid)
            slug = ev.slug
            groups = {g.label: g for g in gs.option_groups(db, eid)}
            data = {"first_name": first, "last_name": last, "email": f"{first.lower()}@example.test",
                    "phone": "333 1234567", "privacy_photo": "on", "privacy_other": "on"}
            if "Percorso" in groups:
                choice = next(c for c in groups["Percorso"].choices if c.label == route)
                data[f"opt_{groups['Percorso'].id}"] = str(choice.id)
            if lunches:
                data[f"qty_{groups['Pasti'].choices[0].id}"] = str(lunches)
        r = self.site.post(f"/eventi/{slug}/iscrizione", data=data, follow_redirects=False)
        self.assertEqual(r.status_code, 303, re.findall(r"(?s)(?:alert|error)[^>]*>(.{0,300})", r.text)[:4])
        return r.headers["location"].split("?")[0]

    def reg(self, db, eid: int, first: str = "Ada") -> EventRegistration:  # type: ignore[no-untyped-def]
        return db.query(EventRegistration).filter_by(event_id=eid, first_name=first).one()

    def reg_id(self, eid: int, first: str = "Ada") -> int:
        with self.db() as db:
            return self.reg(db, eid, first).id

    def station_id(self, eid: int, label: str) -> int:
        with self.db() as db:
            return db.query(EventStation).filter_by(event_id=eid, label=label).one().id

    def api(self, eid: int, path: str) -> str:
        return f"{P}/eventi/{eid}/live/api/{path}"

    def person(self, eid: int, first: str) -> dict:
        people = self.client.get(self.api(eid, "lista")).json()["people"]
        return next(p for p in people if first in p["n"])


class QuickEventTests(Base):
    def test_create_is_ready_to_use(self) -> None:
        eid = self.quick()
        with self.db() as db:
            ev = self.event(db, eid)
            self.assertTrue(ev.is_amaro_event)
            self.assertEqual((ev.payment_mode, ev.meeting_time, ev.whatsapp_url), ("dopo", "08:30", WA))
            self.assertEqual(
                [(s.label, s.require_paid) for s in gs.stations(db, eid)],
                [("Arrivato", False), ("Pacco gara", True), ("Pranzo", True), ("Partenza", False), ("Traguardo", False)],
            )
            slug = ev.slug
        page = self.site.get(f"/eventi/{slug}").text
        self.assertIn("Adesso non paghi niente", page)
        self.assertIn("Lungo 100 km", page)
        self.assertNotIn(WA, page)  # il gruppo lo vede solo chi si segna
        for path in ("info", "pagamenti", "iscrizioni", "live", "live/lista", "live/nuovo", "giornata", ""):
            self.assertOk(self.client.get(f"{P}/eventi/{eid}/{path}".rstrip("/")))
        self.assertOk(self.client.get(f"{P}/eventi/rapido"), "Prima ci si segna")
        self.assertOk(self.client.get(f"{P}/eventi"), "/eventi/rapido")

    def test_photo_becomes_cover_and_free_event(self) -> None:
        self.login("segreteria")
        r = self.post(
            f"{P}/eventi/rapido",
            {"title": "Merenda", "date": date.today().isoformat(), "location": "Milano", "pay": "gratis"},
            files=[("photos", ("a.jpg", jpg(), "image/jpeg")), ("photos", ("b.jpg", b"non una foto", "image/jpeg"))],
        )
        eid = int(r.headers["location"].split("/")[3])
        with self.db() as db:
            ev = self.event(db, eid)
            rows = db.query(EventPhoto).filter_by(event_id=eid).all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(ev.cover_image_url, rows[0].photo.url)
            self.assertEqual(rows[0].photo.source, "event")  # non finisce nella galleria del sito
        self.signup(eid)
        with self.db() as db:
            self.assertFalse(svc.is_due(self.reg(db, eid)))
        self.assertNotIn("copertina-inesistente", self.site.get("/foto").text)

    def test_validation(self) -> None:
        self.login("segreteria")
        r = self.post(f"{P}/eventi/rapido", {"title": "", "date": "boh", "location": "", "pay": "online", "whatsapp_url": "https://evil.test/x", "price": "abc"})
        self.assertEqual(r.status_code, 400)
        for text in ("Manca il nome", "Manca la data", "Manca il luogo", "Gruppo WhatsApp", "Quota"):
            self.assertIn(text, r.text)
        self.login("lettura")
        self.assertEqual(self.client.get(f"{P}/eventi/rapido").status_code, 403)

    def test_info_page_saves_and_adds_stations(self) -> None:
        eid = self.quick(timing="", whatsapp_url="")
        url = f"{P}/eventi/{eid}/info"
        r = self.post(url, {"meeting_time": "9", "program_text": "09:00 Ritrovo\n10.30 | Si parte\nFesta", "bring_text": "- Casco",
                            "contact_name": "Gio", "contact_phone": "3331112223", "self_checkin": "1", "whatsapp_url": WA,
                            "meeting_coords": "45.85, 9.39"})
        self.assertRedirect(r, url)
        with self.db() as db:
            ev = self.event(db, eid)
            self.assertEqual(msg.program(ev), [("09:00", "Ritrovo"), ("10:30", "Si parte"), ("", "Festa")])
            self.assertEqual({s.timing_role for s in gs.stations(db, eid)}, {"", "partenza", "arrivo"})
            slug = ev.slug
        page = self.site.get(f"/eventi/{slug}").text
        self.assertIn("Si parte", page)
        self.assertIn("Casco", page)
        self.assertEqual(self.post(url, {"meeting_coords": "qui"}).status_code, 400)
        self.assertEqual(self.post(url, {"whatsapp_url": "javascript:alert(1)"}).status_code, 400)

    def test_send_logistics_once(self) -> None:
        eid = self.quick()
        self.signup(eid)
        self.signup(eid, "Bea")
        self.mails.clear()
        self.assertRedirect(self.post(f"{P}/eventi/{eid}/info/invia", {"note": "Porta il sole"}))
        self.assertEqual({m.to for m in self.mails}, {"ada@example.test", "bea@example.test"})
        self.assertIn(WA, self.mails[0].body)
        self.assertIn("Porta il sole", self.mails[0].body)
        self.assertIn(f"https://{self.host}/eventi/", self.mails[0].body)
        self.post(f"{P}/eventi/{eid}/info/invia", {})
        self.assertEqual(len(self.mails), 2)
        self.post(f"{P}/eventi/{eid}/info/invia", {"again": "1"})
        self.assertEqual(len(self.mails), 4)

    def test_duplicate_and_delete(self) -> None:
        eid = self.quick()
        page = self.signup(eid)
        self.post(f"{P}/eventi/{eid}/pagamenti", {"action": "apri", "price": "10", "payment_mode": "dopo"})
        self.site.post(f"{page}/foto", files={"foto": ("a.jpg", jpg(), "image/jpeg")})
        r = self.post(f"{P}/eventi/{eid}/duplica")
        with self.db() as db:
            copy = self.event(db, int(r.headers["location"].rsplit("/", 1)[1]))
            self.assertFalse(copy.payments_open)
            self.assertIsNone(copy.whatsapp_url)
            self.assertEqual(copy.payment_mode, "dopo")
            photo_ids = [p.photo_id for p in db.query(EventPhoto).filter_by(event_id=eid)]
            self.assertEqual(len(photo_ids), 1)
        self.post(f"{P}/eventi/{eid}/iscrizioni/{self.reg_id(eid)}/pagamento", {"amount": "10", "method": "contanti"})
        self.assertEqual(self.post(f"{P}/eventi/{eid}/elimina").status_code, 403)  # soldi ricevuti: solo admin
        self.login("admin")
        self.assertRedirect(self.post(f"{P}/eventi/{eid}/elimina"))
        with self.db() as db:
            self.assertEqual(db.query(RegistrationPayment).filter_by(event_id=eid).count(), 0)
            self.assertEqual(db.query(Photo).filter(Photo.id.in_(photo_ids)).count(), 0)


class SignUpThenPayTests(Base):
    def test_full_flow(self) -> None:
        eid = self.quick(lunch="", routes="")
        page = self.signup(eid)
        self.assertRegex(page, r"^/eventi/gita-al-lago[^/]*/pass/")
        self.assertIn("non devi pagare niente", self.mails[-1].body)
        body = self.site.get(page + "?benvenuto=1").text
        self.assertIn("per ora non devi pagare", body.lower())
        self.assertIn(WA, body)
        # finché i pagamenti sono chiusi non si può pagare né dichiarare
        self.assertIn("Per ora non devi pagare", self.site.get(f"{page}/paga").text)
        self.site.post(f"{page}/ho-pagato", data={"metodo": "paypal"})
        # senza quota non si apre
        self.mails.clear()
        url = f"{P}/eventi/{eid}/pagamenti"
        self.post(url, {"action": "apri", "price": "", "payment_mode": "dopo"})
        with self.db() as db:
            self.assertFalse(self.event(db, eid).payments_open)
            self.assertIsNone(self.reg(db, eid).payment_claim)
        # apertura: quota applicata a tutti ed email col link
        self.assertRedirect(self.post(url, {"action": "apri", "price": "25", "payment_mode": "dopo", "note": "Siamo in tanti"}), url)
        self.assertEqual([m.to for m in self.mails], ["ada@example.test"])
        self.assertIn(f"{page}/paga", self.mails[0].body)
        self.assertIn("25 €", self.mails[0].body)
        pay = self.site.get(f"{page}/paga").text
        self.assertIn("https://www.paypal.com/paypalme/amaroprova/25.00EUR", pay)
        self.assertNotIn("con carta", pay)  # Nexi è solo della società 1
        # "ho pagato" -> da verificare -> arrivati solo 20
        self.site.post(f"{page}/ho-pagato", data={"metodo": "paypal"})
        self.assertIn("stiamo controllando", self.site.get(page).text)
        with self.db() as db:
            claim = pag.open_claim(db, self.reg(db, eid).id)
            self.assertEqual(claim.amount_cents, 2500)
            claim_id = claim.id
        self.assertOk(self.client.get(url), "Dicono di aver pagato")
        self.mails.clear()
        self.post(f"{url}/verifica/{claim_id}", {"esito": "ok", "amount": "20"})
        self.assertIn("mancano ancora 5 €", self.mails[0].body)
        with self.db() as db:
            reg = self.reg(db, eid)
            self.assertEqual((reg.payment_status, reg.paid_amount_cents, svc.missing_cents(reg)), ("partial", 2000, 500))
            self.assertEqual(svc.pay_state(reg)[1], "Mancano 5 €")
        self.assertOk(self.client.get(f"{P}/eventi/{eid}/iscrizioni?pagamento=meno"), "Ada")
        # promemoria solo a chi manca, poi il resto in contanti
        self.mails.clear()
        self.post(url, {"action": "sollecita"})
        self.assertIn("mancano ancora 5 €", self.mails[0].body)
        rid = self.reg_id(eid)
        self.post(f"{P}/eventi/{eid}/iscrizioni/{rid}/pagamento", {"amount": "5", "method": "contanti"})
        with self.db() as db:
            self.assertEqual(self.reg(db, eid).payment_status, "paid")
            contabilita.sync_online_payments(db)
            db.commit()
            rows = db.query(LedgerEntry).filter_by(source="evento_online").all()
            self.assertEqual(sorted(r.amount_cents for r in rows), [500, 2000])
            contabilita.sync_online_payments(db)
            db.commit()
            self.assertEqual(db.query(LedgerEntry).filter_by(source="evento_online").count(), 2)
        # annullare l'incasso toglie anche la riga in prima nota
        with self.db() as db:
            cash = db.query(RegistrationPayment).filter_by(event_id=eid, method="contanti").one().id
        self.post(f"{P}/eventi/{eid}/iscrizioni/{rid}/pagamento/{cash}/annulla")
        with self.db() as db:
            self.assertEqual(self.reg(db, eid).payment_status, "partial")
            self.assertEqual([r.amount_cents for r in db.query(LedgerEntry).filter_by(source="evento_online")], [2000])

    def test_claim_rejected_goes_back_to_due(self) -> None:
        eid = self.quick(price="20")
        page = self.signup(eid)
        url = f"{P}/eventi/{eid}/pagamenti"
        self.post(url, {"action": "apri", "price": "20", "payment_mode": "dopo"})
        self.site.post(f"{page}/ho-pagato", data={"metodo": "paypal"})
        self.site.post(f"{page}/ho-pagato", data={"metodo": "paypal"})  # doppio tocco: una sola segnalazione
        with self.db() as db:
            claims = pag.open_claims(db, eid)
            self.assertEqual(len(claims), 1)
        self.post(f"{url}/verifica/{claims[0].id}", {"esito": "no"})
        with self.db() as db:
            reg = self.reg(db, eid)
            self.assertEqual((reg.payment_status, reg.payment_claim, svc.missing_cents(reg)), ("pending", None, 2000))
        self.site.post(f"{page}/ho-pagato", data={"metodo": "bonifico"})  # metodo non proposto
        with self.db() as db:
            self.assertIsNone(self.reg(db, eid).payment_claim)

    def test_new_price_keeps_who_already_paid(self) -> None:
        eid = self.quick(price="20")
        self.signup(eid, lunches=2)  # 20 + 2×12
        self.signup(eid, "Bea")
        self.post(f"{P}/eventi/{eid}/iscrizioni/{self.reg_id(eid, 'Bea')}/pagamento", {"amount": "", "method": "contanti"})
        self.post(f"{P}/eventi/{eid}/pagamenti", {"action": "salva", "price": "30", "payment_mode": "dopo"})
        with self.db() as db:
            self.assertEqual(self.reg(db, eid).total_amount_cents, 3000 + 2400)
            bea = self.reg(db, eid, "Bea")
            self.assertEqual((bea.total_amount_cents, bea.payment_status), (2000, "paid"))

    def test_money_needs_permission(self) -> None:
        eid = self.quick(price="20")
        self.login("lettura")
        self.assertOk(self.client.get(f"{P}/eventi/{eid}/pagamenti"))
        self.assertEqual(self.post(f"{P}/eventi/{eid}/pagamenti", {"action": "apri", "price": "1"}).status_code, 403)
        self.login("tesoreria")
        self.assertRedirect(self.post(f"{P}/eventi/{eid}/pagamenti", {"action": "salva", "price": "21", "payment_mode": "dopo"}))

    def test_online_event_with_paypal_goes_to_payment_page(self) -> None:
        eid = self.quick(pay="online", price="15", routes="", lunch="")
        with self.db() as db:
            self.event(db, eid).pay_methods = "nexi,paypal"
            db.commit()
        page = self.signup(eid)
        self.assertTrue(page.endswith("/paga"), page)
        self.assertIn("amaroprova/15.00EUR", self.site.get(page).text)


class StaffListTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.eid = self.quick(price="20")
        self.signup(self.eid, "Ada", "Rossi", "Lungo 100 km", lunches=2)
        self.signup(self.eid, "Bea", "Bianchi")

    def test_list_marks_and_undo(self) -> None:
        self.login("volontario")
        self.assertOk(self.client.get(f"{P}/eventi/{self.eid}/live/lista"), "Cosa segni?")
        data = self.client.get(self.api(self.eid, "lista")).json()
        self.assertEqual([p["n"] for p in data["people"]], ["Bianchi Bea", "Rossi Ada"])
        ada = data["people"][1]
        self.assertEqual({t["t"]: t["q"] for t in ada["tags"]}, {"Lungo 100 km": 1, "Pranzo": 2})
        self.assertNotIn("phone", ada)  # contatti solo nella scheda singola
        pranzo = self.station_id(self.eid, "Pranzo")
        self.assertNotIn(str(pranzo), data["people"][0]["st"])  # Bea non pranza
        self.assertTrue(self.client.get(self.api(self.eid, "lista"), params={"rev": data["rev"]}).json()["same"])
        arrivato = self.station_id(self.eid, "Arrivato")
        r = self.post(self.api(self.eid, "segna"), {"registration_id": ada["id"], "station_id": arrivato, "expected_done": 0}).json()
        self.assertTrue(r["ok"])
        self.assertTrue(r["row"]["in"])
        self.assertEqual(r["row"]["st"][str(arrivato)]["done"], 1)
        self.assertNotIn("same", self.client.get(self.api(self.eid, "lista"), params={"rev": data["rev"]}).json())
        r = self.post(self.api(self.eid, "annulla"), {"registration_id": ada["id"], "station_id": arrivato}).json()
        self.assertEqual(r["row"]["in"], "")  # torna tra i non arrivati

    def test_unpaid_then_paid_less(self) -> None:
        ada, pranzo = self.reg_id(self.eid), self.station_id(self.eid, "Pranzo")
        self.login("volontario")
        r = self.post(self.api(self.eid, "segna"), {"registration_id": ada, "station_id": pranzo})
        self.assertEqual(r.status_code, 409)
        self.assertEqual((r.json()["can_force"], r.json()["missing"]), (True, 4400))
        r = self.post(self.api(self.eid, "pagamento"), {"registration_id": ada, "amount": "30", "method": "contanti", "expected_got": 0}).json()
        self.assertEqual((r["row"]["pay"], r["row"]["miss"], r["sheet"]["missing"]), ("partial", 1400, 1400))
        # due telefoni insieme: il secondo incasso viene fermato
        r2 = self.post(self.api(self.eid, "pagamento"), {"registration_id": ada, "amount": "30", "method": "contanti", "expected_got": 0})
        self.assertEqual((r2.status_code, r2.json()["code"]), (409, "cambiato"))
        self.assertEqual(self.post(self.api(self.eid, "pagamento"), {"registration_id": ada, "amount": "-5", "method": "contanti"}).status_code, 400)
        self.assertEqual(self.post(self.api(self.eid, "pagamento"), {"registration_id": ada, "amount": "5", "method": "nexi"}).status_code, 400)
        r = self.post(self.api(self.eid, "pagamento"), {"registration_id": ada, "amount": "", "method": "pos"}).json()
        self.assertEqual(r["row"]["pay"], "paid")
        r = self.post(self.api(self.eid, "segna"), {"registration_id": ada, "station_id": pranzo}).json()
        self.assertEqual(r["row"]["st"][str(pranzo)]["done"], 2)

    def test_who_can_undo_a_payment(self) -> None:
        ada = self.reg_id(self.eid)
        r = self.post(self.api(self.eid, "pagamento"), {"registration_id": ada, "amount": "10", "method": "contanti"}).json()
        pid = r["sheet"]["payments"][0]["id"]
        self.login("volontario")
        undo = {"registration_id": ada, "payment_id": pid}
        self.assertEqual(self.post(self.api(self.eid, "pagamento-annulla"), undo).status_code, 403)
        r = self.post(self.api(self.eid, "pagamento"), {"registration_id": ada, "amount": "5", "method": "contanti"}).json()
        mine = r["sheet"]["payments"][-1]["id"]
        r = self.post(self.api(self.eid, "pagamento-annulla"), {"registration_id": ada, "payment_id": mine}).json()
        self.assertEqual(r["row"]["got"], 1000)
        self.login("segreteria")
        self.assertTrue(self.post(self.api(self.eid, "pagamento-annulla"), undo).json()["ok"])

    def test_claims_confirmed_only_by_who_sees_the_account(self) -> None:
        ada = self.reg_id(self.eid)
        with self.db() as db:
            row = pag.claim_payment(db, self.reg(db, self.eid), "paypal")
            db.commit()
            pid = row.id
        self.login("volontario")
        data = {"registration_id": ada, "payment_id": pid, "ok": "1"}
        self.assertEqual(self.person(self.eid, "Ada")["pay"], "claimed")
        self.assertEqual(self.post(self.api(self.eid, "pagamento-verifica"), data).status_code, 403)
        self.login("tesoreria")
        self.assertEqual(self.post(self.api(self.eid, "pagamento-verifica"), data).json()["row"]["pay"], "paid")

    def test_walk_in(self) -> None:
        self.login("volontario")
        url = f"{P}/eventi/{self.eid}/live/nuovo"
        with self.db() as db:
            groups = {g.label: g for g in gs.option_groups(db, self.eid)}
            corto = next(c.id for c in groups["Percorso"].choices if "Corto" in c.label)
            data = {"first_name": "Carlo", "last_name": "Verdi", f"opt_{groups['Percorso'].id}": corto,
                    f"qty_{groups['Pasti'].choices[0].id}": "1"}
        r = self.post(url, data)
        self.assertRedirect(r, f"{P}/eventi/{self.eid}/live/lista?apri=")
        self.assertEqual(self.person(self.eid, "Carlo")["miss"], 3200)
        r = self.post(url, data)
        self.assertEqual(r.status_code, 400)
        self.assertIn("è già in lista", r.text)
        self.assertRedirect(self.post(url, {**data, "anyway": "1"}))
        self.assertEqual(self.post(url, {"first_name": "Solo"}).status_code, 400)

    def test_events_without_stations_use_presence(self) -> None:
        with self.db() as db:
            db.query(EventStation).filter_by(event_id=self.eid).delete()
            db.commit()
        self.login("volontario")
        self.assertTrue(self.client.get(self.api(self.eid, "lista")).json()["presence"])
        ada = self.reg_id(self.eid)
        self.assertTrue(self.post(self.api(self.eid, "presenza"), {"registration_id": ada, "on": "1"}).json()["row"]["in"])
        self.assertEqual(self.post(self.api(self.eid, "presenza"), {"registration_id": ada, "on": "0"}).json()["row"]["in"], "")

    def test_isolation_and_permissions(self) -> None:
        self.login("lettura")
        self.assertEqual(self.client.get(self.api(self.eid, "lista")).status_code, 403)
        self.login("volontario")
        self.assertEqual(self.post(self.api(self.eid, "pagamento"), {"registration_id": 99999999, "method": "contanti"}).status_code, 404)
        no_csrf = self.client.post(self.api(self.eid, "pagamento"), data={"registration_id": self.reg_id(self.eid), "method": "contanti"})
        self.assertEqual(no_csrf.status_code, 400)


class PersonalPageTests(Base):
    def test_start_and_finish_from_own_phone(self) -> None:
        eid = self.quick(price="20")
        page = self.signup(eid)
        with self.db() as db:
            self.event(db, eid).meeting_coords = "45.8500, 9.3900"
            db.commit()
        self.assertIn("Parto!", self.site.get(page).text)
        go = lambda role, **kw: self.site.post(f"{page}/passaggio", data={"ruolo": role, **kw}, follow_redirects=False).headers["location"]  # noqa: E731
        self.assertIn("no=prima", go("arrivo"))
        self.assertIn("ok=partito", go("partenza", lat="45.9000", lng="9.3900"))  # 5,5 km più in là, e non ha pagato
        self.assertIn("no=gia", go("partenza"))
        self.login("volontario")
        start = self.person(eid, "Ada")["st"][str(self.station_id(eid, "Partenza"))]
        self.assertTrue(start["self"])
        self.assertAlmostEqual(start["far"], 5560, delta=20)
        self.assertIn("ok=annullato", self.site.post(f"{page}/passaggio-annulla", follow_redirects=False).headers["location"])
        self.assertIn("ok=partito", go("partenza"))  # senza posizione va bene lo stesso
        self.assertIn("ok=arrivato", go("arrivo"))
        slug = page.split("/")[2]
        self.assertEqual(self.site.get(f"/eventi/{slug}/tempi").status_code, 404)
        with self.db() as db:
            self.event(db, eid).results_public = True
            db.commit()
        board = self.site.get(f"/eventi/{slug}/tempi").text
        self.assertIn("Ada R", board)
        self.assertNotIn("Rossi", board)

    def test_staff_mark_cannot_be_undone_by_participant(self) -> None:
        eid = self.quick()
        page = self.signup(eid)
        self.post(self.api(eid, "segna"), {"registration_id": self.reg_id(eid), "station_id": self.station_id(eid, "Partenza")})
        self.assertIn("no=niente", self.site.post(f"{page}/passaggio-annulla", follow_redirects=False).headers["location"])

    def test_buttons_only_on_the_day(self) -> None:
        eid = self.quick(date=(date.today() + timedelta(days=5)).isoformat())
        page = self.signup(eid)
        self.assertNotIn("Parto!", self.site.get(page).text)
        r = self.site.post(f"{page}/passaggio", data={"ruolo": "partenza"}, follow_redirects=False)
        self.assertIn("no=chiuso", r.headers["location"])

    def test_photos_need_approval(self) -> None:
        eid = self.quick()
        page = self.signup(eid)
        slug = page.split("/")[2]
        r = self.site.post(f"{page}/foto", files={"foto": ("a.jpg", b"niente", "image/jpeg")}, follow_redirects=False)
        self.assertIn("no=foto", r.headers["location"])
        r = self.site.post(f"{page}/foto", files=[("foto", ("a.jpg", jpg(), "image/jpeg"))] * 12, follow_redirects=False)
        self.assertIn("ok=foto", r.headers["location"])
        with self.db() as db:
            rows = db.query(EventPhoto).filter_by(event_id=eid).all()
            self.assertEqual((len(rows), rows[0].approved, rows[0].author), (eventi_public.MAX_PHOTOS_PER_PERSON, False, "Ada R"))
            thumb, first = rows[0].photo.thumb_url, rows[0].id
        self.assertNotIn(thumb, self.site.get(f"/eventi/{slug}").text)
        r = self.site.post(f"{page}/foto", files={"foto": ("a.jpg", jpg(), "image/jpeg")}, follow_redirects=False)
        self.assertIn("no=troppe", r.headers["location"])
        self.assertOk(self.client.get(f"{P}/eventi/{eid}/info"), "da guardare (10)")
        self.post(f"{P}/eventi/{eid}/info/foto/{first}", {"action": "approva"})
        self.assertIn(thumb, self.site.get(f"/eventi/{slug}").text)
        self.post(f"{P}/eventi/{eid}/info/approva-tutte")
        self.post(f"{P}/eventi/{eid}/info/foto/{first}", {"action": "elimina"})
        with self.db() as db:
            self.assertEqual(db.query(EventPhoto).filter_by(event_id=eid, approved=True).count(), 9)

    def test_strava_link(self) -> None:
        eid = self.quick()
        page = self.signup(eid)
        r = self.site.post(f"{page}/strava", data={"strava_url": "https://strava.com.evil.test/a"}, follow_redirects=False)
        self.assertIn("no=strava", r.headers["location"])
        self.site.post(f"{page}/strava", data={"strava_url": "www.strava.com/activities/1"})
        with self.db() as db:
            self.assertEqual(self.reg(db, eid).strava_url, "https://www.strava.com/activities/1")

    def test_find_my_page(self) -> None:
        eid = self.quick()
        page = self.signup(eid)
        slug = page.split("/")[2]
        self.assertIn(page, self.site.get(f"/eventi/{slug}").text)  # stesso telefono: ritrova la pagina
        other = TestClient(main.app, base_url=f"http://{self.host}")
        self.assertNotIn(page, other.get(f"/eventi/{slug}").text)
        self.mails.clear()
        known = other.post(f"/eventi/{slug}/ritrova", data={"email": "ADA@example.test"}, follow_redirects=False)
        unknown = other.post(f"/eventi/{slug}/ritrova", data={"email": "zoe@example.test"}, follow_redirects=False)
        self.assertEqual(known.headers["location"], unknown.headers["location"])
        self.assertEqual([m.to for m in self.mails], ["ada@example.test"])
        self.assertIn(page, self.mails[0].body)
        other.post(f"/eventi/{slug}/ritrova", data={"email": "ada@example.test"})  # troppo presto
        self.assertEqual(len(self.mails), 1)

    def test_free_event_confirmation_has_info_and_group(self) -> None:
        eid = self.quick(pay="gratis", routes="", lunch="")
        with mock.patch.object(main, "_smtp_send_transactional", return_value=True) as sent:
            self.signup(eid)
        self.assertIn(WA, sent.call_args.args[2])
        self.assertIn("ore 08:30", sent.call_args.args[2])

    def test_other_club_never_uses_the_card_account(self) -> None:
        """La carta è collegata al conto della società 1: le altre non devono mai mandarci i loro iscritti."""
        eid = self.quick(pay="online", price="15", routes="", lunch="")
        with self.db() as db:
            db.get(Organization, self.org_id).pay_paypal = None
            db.commit()
        try:
            with mock.patch.object(main, "nexi_client", mock.Mock()) as nexi:
                page = self.signup(eid)
                self.assertTrue(page.endswith("/paga"), page)
                self.assertNotIn("con carta", self.site.get(page).text)
                self.site.post(page.replace("/paga", "/carta"))
                nexi.prepare_payment.assert_not_called()
        finally:
            with self.db() as db:
                db.get(Organization, self.org_id).pay_paypal = "https://www.paypal.com/paypalme/amaroprova"
                db.commit()

    def test_wrong_token(self) -> None:
        eid = self.quick()
        slug = self.signup(eid).split("/")[2]
        for path in ("", "/paga"):
            self.assertEqual(self.site.get(f"/eventi/{slug}/pass/{'x' * 24}{path}").status_code, 404)
        self.assertEqual(self.site.post(f"/eventi/{slug}/pass/{'x' * 24}/passaggio", data={"ruolo": "partenza"}).status_code, 404)


class SettingsAndLinksTests(Base):
    def test_settings(self) -> None:
        self.login("admin")
        r = self.post(f"{P}/impostazioni", {"name": "X", "primary_color": "#112233", "fiscal_year_start_month": "1", "pay_paypal": "https://evil.test/me"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("PayPal", r.text)

    def test_paypal_values(self) -> None:
        self.assertEqual(pag.normalize_paypal("amaro.bici"), "https://www.paypal.com/paypalme/amaro.bici")
        self.assertEqual(pag.normalize_paypal(" soldi@example.test "), "soldi@example.test")
        self.assertEqual(pag.normalize_paypal("paypal.me/amaro"), "https://paypal.me/amaro")
        for bad in ("http://paypal.me/x", "https://paypal.me.evil.test/x", "https://notpaypal.com/x"):
            with self.assertRaises(ValueError, msg=bad):
                pag.normalize_paypal(bad)
        org = Organization(pay_paypal="soldi@example.test")
        url, filled = pag.paypal_link(org, 1250, "Giro & pranzo")
        self.assertTrue(filled)
        self.assertIn("amount=12.50", url)
        self.assertIn("Giro+%26+pranzo", url)
        pool = Organization(pay_paypal="https://www.paypal.com/pool/abc")
        self.assertEqual(pag.paypal_link(pool, 1250, "x"), ("https://www.paypal.com/pool/abc", False))

    def test_whatsapp_and_coords(self) -> None:
        self.assertEqual(pag.wa_number("333 123 4567"), "393331234567")
        self.assertEqual(pag.wa_number("+39 333-1234567"), "393331234567")
        self.assertIsNone(pag.wa_number("12"))
        self.assertEqual(msg.parse_coords("45.1, 9.2"), (45.1, 9.2))
        with self.assertRaises(ValueError):
            msg.parse_coords("95, 9")
        self.assertAlmostEqual(msg.distance_m((45.0, 9.0), (45.01, 9.0)), 1112, delta=2)


if __name__ == "__main__":
    unittest.main()
