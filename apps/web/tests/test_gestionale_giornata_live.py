"""Gestionale: Giornata evento dal vivo (postazioni, ritiro cibo, cassa, cruscotto, tempi)."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from gestionale_helpers import GestionaleTestCase
from sqlalchemy import text

from app.database import engine
from app.gestionale import giornata_service as gs
from app.gestionale.models_giornata import (
    EventOptionChoice,
    EventOptionGroup,
    EventOrder,
    EventProduct,
    EventStation,
    RegistrationChoice,
    StationMark,
)
from app.models import Event, EventRegistration

P = "/gestionale"
TABLES = (
    "station_marks", "registration_choices", "event_order_items", "event_orders", "event_products",
    "event_stations", "event_option_choices", "event_option_groups", "event_registrations", "events",
)


class GiornataLiveTests(GestionaleTestCase):
    roles = ("admin", "segreteria", "tesoreria", "tecnico", "lettura", "volontario")

    def setUp(self) -> None:
        super().setUp()
        with engine.begin() as conn:
            for table in TABLES:
                conn.execute(text(f"DELETE FROM {table} WHERE organization_id = :o"), {"o": self.org_id})
        self.seed()

    # --- dati ---------------------------------------------------------------
    def seed(self) -> None:
        with self.db() as db:
            ev = Event(
                title="Giro Prova", slug=f"giro-{self.tag}-{datetime.now().timestamp()}", description="d",
                date=date.today(), location="Amaro", activity="Ciclismo",
            )
            db.add(ev)
            db.flush()
            route = EventOptionGroup(event_id=ev.id, label="Percorso", kind="single", position=1)
            meals = EventOptionGroup(event_id=ev.id, label="Pasti", kind="qty", max_qty=5, position=2)
            db.add_all([route, meals])
            db.flush()
            lungo = EventOptionChoice(group_id=route.id, label="Lungo 100 km", code="LUNGO")
            corto = EventOptionChoice(group_id=route.id, label="Corto 40 km", code="CORTO")
            pranzo = EventOptionChoice(group_id=meals.id, label="Pranzo", code="PRANZO")
            db.add_all([lungo, corto, pranzo])
            db.flush()
            pacco = EventStation(event_id=ev.id, label="Pacco gara", kind="consegna", position=1)
            pasto = EventStation(event_id=ev.id, label="Pranzo", kind="consegna", position=2)
            pasto.set_condition_ids([pranzo.id])
            start = EventStation(event_id=ev.id, label="Partenza", kind="tempo", timing_role="partenza", position=3)
            finish = EventStation(event_id=ev.id, label="Arrivo", kind="tempo", timing_role="arrivo", position=4)
            db.add_all([pacco, pasto, start, finish])
            panino = EventProduct(event_id=ev.id, name="Panino", price_cents=500, stock=3, online=True)
            birra = EventProduct(event_id=ev.id, name="Birra", price_cents=300, online=False)
            db.add_all([panino, birra])

            def reg(first, last, bib, route_choice, paid=True, meals_qty=0, **kw):  # type: ignore[no-untyped-def]
                r = EventRegistration(
                    event_id=ev.id, first_name=first, last_name=last, bib_number=bib,
                    payment_status="paid" if paid else "unpaid", total_amount_cents=2000,
                    pass_token=gs.new_token(), **kw,
                )
                db.add(r)
                db.flush()
                db.add(RegistrationChoice(registration_id=r.id, group_id=route.id, choice_id=route_choice.id))
                if meals_qty:
                    db.add(RegistrationChoice(registration_id=r.id, group_id=meals.id, choice_id=pranzo.id, quantity=meals_qty))
                return r

            r1 = reg("Mario", "Rossi", "101", lungo, meals_qty=3, intolerances="glutine")
            r2 = reg("Anna", "Verdi", "102", corto)
            r3 = reg("Luca", "Bianchi", "103", corto, paid=False)
            r4 = reg("Mario", "Neri", "104", lungo)
            db.commit()
            self.ev_id = ev.id
            self.ids = {
                "r1": r1.id, "r2": r2.id, "r3": r3.id, "r4": r4.id, "token1": r1.pass_token,
                "slug": ev.slug,
                "pacco": pacco.id, "pasto": pasto.id, "start": start.id, "finish": finish.id,
                "panino": panino.id, "birra": birra.id,
            }

    def api(self, path: str) -> str:
        return f"{P}/eventi/{self.ev_id}/live/api/{path}"

    def segna(self, role: str = "volontario", **data):  # type: ignore[no-untyped-def]
        return self.post(self.api("segna"), data)

    def paid_order(self, **kw):  # type: ignore[no-untyped-def]
        with self.db() as db:
            ev = db.get(Event, self.ev_id)
            order = gs.build_order(db, ev, {self.ids["panino"]: 2}, channel="online")
            if kw.get("paid", True):
                gs.mark_order_paid(order, "nexi")
            db.commit()
            return order.id, order.token, order.short_code

    # --- cerca ----------------------------------------------------------------
    def test_cerca_per_token_pettorale_nome(self) -> None:
        self.login("volontario")
        base = self.api("cerca")
        r = self.client.get(base, params={"q": f"https://x.test/eventi/y/pass/{self.ids['token1']}", "station": self.ids["pacco"]})
        self.assertOk(r)
        res = r.json()["results"]
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["name"], "Mario Rossi")
        self.assertEqual(res[0]["action"]["state"], "ok")
        labels = {b["badge"] for b in res[0]["choices"]}
        self.assertIn("LUNGO", labels)
        r = self.client.get(base, params={"q": "102", "station": self.ids["pacco"]})
        self.assertEqual(r.json()["results"][0]["name"], "Anna Verdi")
        r = self.client.get(base, params={"q": "mario", "station": self.ids["pacco"]})
        self.assertEqual(len(r.json()["results"]), 2)
        r = self.client.get(base, params={"q": "inesistente", "station": self.ids["pacco"]})
        self.assertEqual(r.json()["results"], [])
        # pranzo non spetta ad Anna, spetta a Mario Rossi per 3
        r = self.client.get(base, params={"q": "102", "station": self.ids["pasto"]})
        self.assertEqual(r.json()["results"][0]["action"]["state"], "non_spetta")
        r = self.client.get(base, params={"q": "101", "station": self.ids["pasto"]})
        self.assertEqual(r.json()["results"][0]["action"]["due"], 3)
        r = self.client.get(base, params={"q": "103", "station": self.ids["pacco"]})
        self.assertEqual(r.json()["results"][0]["action"]["state"], "non_pagato")

    # --- segna / annulla ------------------------------------------------------
    def test_segna_ok_gia_fatto_annulla(self) -> None:
        self.login("volontario")
        r = self.segna(station_id=self.ids["pacco"], registration_id=self.ids["r2"])
        self.assertOk(r)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["counter"]["done"], 1)
        self.assertEqual(body["card"]["action"]["state"], "gia_fatto")
        r = self.segna(station_id=self.ids["pacco"], registration_id=self.ids["r2"])
        self.assertEqual(r.status_code, 409)
        self.assertIn("già", r.json()["error"])
        r = self.post(self.api("annulla"), {"station_id": self.ids["pacco"], "registration_id": self.ids["r2"]})
        self.assertOk(r)
        self.assertEqual(r.json()["counter"]["done"], 0)
        r = self.post(self.api("annulla"), {"station_id": self.ids["pacco"], "registration_id": self.ids["r2"]})
        self.assertEqual(r.status_code, 409)
        with self.db() as db:
            self.assertEqual(db.query(StationMark).count(), 0)
            audit = db.execute(text("SELECT COUNT(*) FROM audit_log WHERE organization_id=:o AND entity='giornata'"), {"o": self.org_id}).scalar()
        self.assertGreaterEqual(audit, 2)

    def test_non_spetta_non_pagato_force(self) -> None:
        self.login("volontario")
        r = self.segna(station_id=self.ids["pasto"], registration_id=self.ids["r2"])
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "non_spetta")
        r = self.segna(station_id=self.ids["pacco"], registration_id=self.ids["r3"])
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.json()["can_force"])
        r = self.segna(station_id=self.ids["pacco"], registration_id=self.ids["r3"], force="1")
        self.assertOk(r)
        self.assertTrue(r.json()["forced"])
        with self.db() as db:
            mark = db.query(StationMark).filter(StationMark.registration_id == self.ids["r3"]).one()
            self.assertIn("senza pagamento", mark.note)
        # force non aggira "già fatto" né "non spetta"
        r = self.segna(station_id=self.ids["pacco"], registration_id=self.ids["r3"], force="1")
        self.assertEqual(r.status_code, 409)
        r = self.segna(station_id=self.ids["pasto"], registration_id=self.ids["r2"], force="1")
        self.assertEqual(r.status_code, 409)

    def test_quantita_parziali(self) -> None:
        self.login("volontario")
        s, rid = self.ids["pasto"], self.ids["r1"]
        r = self.segna(station_id=s, registration_id=rid, quantity="1", expected_done="0")
        self.assertOk(r)
        self.assertEqual(r.json()["card"]["action"]["done"], 1)
        # stato cambiato: expected_done sbagliato
        r = self.segna(station_id=s, registration_id=rid, quantity="1", expected_done="0")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "cambiato")
        r = self.segna(station_id=s, registration_id=rid)  # tutto il resto
        self.assertOk(r)
        self.assertEqual(r.json()["added"], 2)
        self.assertEqual(r.json()["card"]["action"]["state"], "gia_fatto")
        # annulla solo 2 unità: ne resta 1
        r = self.post(self.api("annulla"), {"station_id": s, "registration_id": rid, "quantity": "2"})
        self.assertOk(r)
        self.assertEqual(r.json()["card"]["action"]["done"], 1)

    def test_passaggio_tempo_e_tempi(self) -> None:
        self.login("volontario")
        for sid, rid in ((self.ids["start"], self.ids["r1"]), (self.ids["start"], self.ids["r2"])):
            self.assertOk(self.segna(station_id=sid, registration_id=rid))
        self.assertEqual(self.segna(station_id=self.ids["start"], registration_id=self.ids["r1"]).status_code, 409)
        base = datetime.now(timezone.utc)
        with self.db() as db:
            for name, secs in (("r1", 3600 * 3), ("r2", 3600 * 2)):
                m = db.query(StationMark).filter(
                    StationMark.station_id == self.ids["start"], StationMark.registration_id == self.ids[name]
                ).one()
                m.at = base - timedelta(seconds=secs + 10)
                db.add(StationMark(station_id=self.ids["finish"], registration_id=self.ids[name], quantity=1, at=base - timedelta(seconds=10)))
            db.commit()
        r = self.client.get(f"{P}/eventi/{self.ev_id}/live/tempi")
        self.assertOk(r, "Rossi")
        self.assertLess(r.text.index("Verdi"), r.text.index("Rossi"))  # Anna più veloce
        r = self.client.get(f"{P}/eventi/{self.ev_id}/live/tempi", params={"scelta": "LUNGO"})
        self.assertOk(r)
        self.assertIn("Rossi", r.text)
        self.assertNotIn("Verdi", r.text.split("<tbody>")[1])
        r = self.client.get(f"{P}/eventi/{self.ev_id}/live/tempi", params={"formato": "csv", "scelta": "CORTO"})
        self.assertOk(r)
        self.assertIn("text/csv", r.headers["content-type"])
        self.assertIn("Verdi", r.text)
        self.assertNotIn("Rossi", r.text)
        self.assertIn("2:00:00", r.text)

    # --- ritiro cibo -----------------------------------------------------------
    def test_ritiro_cibo(self) -> None:
        self.login("volontario")
        oid, token, code = self.paid_order()
        r = self.client.get(self.api("ordine"), params={"q": f"https://x.test/eventi/y/ordine/{token}"})
        self.assertTrue(r.json()["found"])
        self.assertEqual(r.json()["order"]["code"], code)
        r = self.client.get(self.api("ordine"), params={"q": code.lower()})
        self.assertTrue(r.json()["found"])
        self.assertFalse(self.client.get(self.api("ordine"), params={"q": "ZZZZZ"}).json()["found"])
        item = r.json()["order"]["items"][0]
        # consegna parziale di una riga
        r = self.post(self.api("consegna"), {"order_id": oid, "item_id": item["id"], "quantity": "1"})
        self.assertOk(r)
        self.assertFalse(r.json()["order"]["collected"])
        # tutto il resto
        r = self.post(self.api("consegna"), {"order_id": oid})
        self.assertOk(r)
        self.assertTrue(r.json()["order"]["collected"])
        r = self.post(self.api("consegna"), {"order_id": oid})
        self.assertEqual(r.status_code, 409)
        self.assertIn("consegnato", r.json()["error"].lower())
        r = self.post(self.api("consegna-annulla"), {"order_id": oid})
        self.assertOk(r)
        self.assertFalse(r.json()["order"]["collected"])

    def test_ordine_non_pagato_rifiutato(self) -> None:
        self.login("volontario")
        oid, _token, _code = self.paid_order(paid=False)
        r = self.post(self.api("consegna"), {"order_id": oid})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "non_pagato")
        with self.db() as db:
            self.assertIsNone(db.get(EventOrder, oid).collected_at)

    # --- cassa ----------------------------------------------------------------
    def test_cassa(self) -> None:
        self.login("volontario")
        cart = json.dumps({str(self.ids["panino"]): 2, str(self.ids["birra"]): 1})
        r = self.post(self.api("cassa"), {"cart": cart, "method": "contanti", "deliver": "1", "client_ref": "abc-1"})
        self.assertOk(r)
        body = r.json()
        self.assertEqual(body["total_cents"], 1300)
        self.assertTrue(body["order"]["paid"])
        self.assertTrue(body["order"]["collected"])
        # stesso client_ref: nessun doppione
        r = self.post(self.api("cassa"), {"cart": cart, "method": "contanti", "deliver": "1", "client_ref": "abc-1"})
        self.assertFalse(r.json()["created"])
        with self.db() as db:
            self.assertEqual(db.query(EventOrder).count(), 1)
        # scorta: panino ne aveva 3, ne restano 1
        r = self.post(self.api("cassa"), {"cart": json.dumps({str(self.ids["panino"]): 2}), "method": "pos", "deliver": "0", "client_ref": "abc-2"})
        self.assertEqual(r.status_code, 409)
        self.assertIn("restano", r.json()["error"])
        # senza consegna: codice + QR
        r = self.post(self.api("cassa"), {"cart": json.dumps({str(self.ids["panino"]): 1}), "method": "omaggio", "deliver": "0", "client_ref": "abc-3"})
        self.assertOk(r)
        self.assertFalse(r.json()["order"]["collected"])
        self.assertIn("<svg", r.json()["qr"])
        self.assertEqual(len(r.json()["code"]), 5)
        # input non validi
        self.assertEqual(self.post(self.api("cassa"), {"cart": "{}", "method": "contanti"}).status_code, 409)
        self.assertEqual(self.post(self.api("cassa"), {"cart": cart, "method": "bitcoin"}).status_code, 400)
        self.assertEqual(self.post(self.api("cassa"), {"cart": "xx", "method": "pos"}).status_code, 400)
        r = self.client.get(f"{P}/eventi/{self.ev_id}/live/cassa")
        self.assertOk(r, "Panino")

    # --- sicurezza --------------------------------------------------------------
    def test_csrf_obbligatorio(self) -> None:
        self.login("volontario")
        for path, data in (
            ("segna", {"station_id": self.ids["pacco"], "registration_id": self.ids["r2"]}),
            ("annulla", {}),
            ("consegna", {}),
            ("consegna-annulla", {}),
            ("cassa", {}),
        ):
            r = self.client.post(self.api(path), data=data)
            self.assertEqual(r.status_code, 400, path)
        # il token nell'header (come fa la fetch) va bene
        r = self.client.post(
            self.api("segna"), data={"station_id": self.ids["pacco"], "registration_id": self.ids["r2"]},
            headers={"x-csrf-token": self.csrf()},
        )
        self.assertOk(r)
        # corpo JSON
        r = self.client.post(
            self.api("annulla"), json={"station_id": self.ids["pacco"], "registration_id": self.ids["r2"]},
            headers={"x-csrf-token": self.csrf()},
        )
        self.assertOk(r)

    def test_permessi(self) -> None:
        self.login("volontario")
        self.assertOk(self.client.get(f"{P}/giornata"))
        self.assertOk(self.client.get(f"{P}/eventi/{self.ev_id}/live"))
        self.assertOk(self.client.get(f"{P}/eventi/{self.ev_id}/live/postazione/{self.ids['pacco']}"))
        self.assertOk(self.client.get(f"{P}/eventi/{self.ev_id}/live/cibo"))
        self.assertEqual(self.client.get(f"{P}/soci").status_code, 403)
        self.assertEqual(self.client.get(f"{P}/eventi").status_code, 403)
        self.assertEqual(self.client.get(f"{P}/impostazioni/utenti").status_code, 403)
        # la voce di menu compare solo per chi può operare
        self.assertIn("Postazioni", self.client.get(f"{P}/giornata").text)
        self.assertNotIn(">Soci<", self.client.get(f"{P}/giornata").text)

    def test_lettura_non_scrive(self) -> None:
        self.login("lettura")
        self.assertEqual(self.client.get(f"{P}/giornata").status_code, 403)
        self.assertEqual(self.client.get(f"{P}/eventi/{self.ev_id}/live").status_code, 403)
        r = self.segna(station_id=self.ids["pacco"], registration_id=self.ids["r2"])
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.client.get(self.api("cerca"), params={"q": "1"}).status_code, 403)
        with self.db() as db:
            self.assertEqual(db.query(StationMark).count(), 0)

    def test_landing_volontario(self) -> None:
        self.login("volontario")
        r = self.client.get(f"{P}/", follow_redirects=False)
        self.assertRedirect(r, f"{P}/giornata")
        self.login("admin")
        self.assertOk(self.client.get(f"{P}/"))

    def test_altra_societa_non_visibile(self) -> None:
        self.login("volontario")
        self.assertEqual(self.client.get(f"{P}/eventi/99999999/live").status_code, 404)
        r = self.segna(station_id=999999, registration_id=self.ids["r2"])
        self.assertEqual(r.status_code, 404)

    # --- cruscotto -----------------------------------------------------------
    def test_cruscotto(self) -> None:
        self.paid_order()
        self.login("volontario")
        r = self.client.get(f"{P}/eventi/{self.ev_id}/live/cruscotto")
        self.assertOk(r, "Iscritti")
        self.assertIn("Panino", r.text)
        self.assertNotIn("€", r.text.split('id="cruscotto-body"')[1])  # volontario: niente importi
        frag = self.client.get(f"{P}/eventi/{self.ev_id}/live/cruscotto", params={"frag": "1"})
        self.assertOk(frag, "Aggiornato alle")
        self.assertNotIn("<html", frag.text)
        self.login("admin")
        r = self.client.get(f"{P}/eventi/{self.ev_id}/live/cruscotto")
        self.assertOk(r)
        self.assertIn("€", r.text.split('id="cruscotto-body"')[1])

    def test_pagine_statiche_e_home(self) -> None:
        self.login("segreteria")
        self.assertOk(self.client.get(f"{P}/giornata"), "Giro Prova")
        r = self.client.get(f"{P}/eventi/{self.ev_id}/live")
        self.assertOk(r, "Ritiro cibo")
        self.assertIn("Cassa", r.text)
        self.assertOk(self.client.get("/static/gestionale/scanner.js"))
        self.assertOk(self.client.get("/static/gestionale/vendor/jsQR.js"))
        self.assertOk(self.client.get("/static/gestionale/live.js"))
