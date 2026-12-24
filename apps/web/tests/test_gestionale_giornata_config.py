"""Gestionale: configurazione della giornata evento (opzioni, postazioni, prodotti, permessi, CSV)."""
from __future__ import annotations

import itertools
import unittest
from datetime import date, timedelta

from gestionale_helpers import GestionaleTestCase

from app.gestionale import giornata_service as gs
from app.gestionale.models_giornata import (
    EventOptionChoice,
    EventOptionGroup,
    EventOrder,
    EventProduct,
    EventStation,
    RegistrationChoice,
)
from app.models import Event, EventRegistration

P = "/gestionale"
_n = itertools.count(1)


class GiornataConfigTests(GestionaleTestCase):
    roles = ("admin", "segreteria", "tesoreria", "tecnico", "lettura", "volontario")

    def make_event(self) -> int:
        n = next(_n)
        with self.db() as db:
            ev = Event(
                title=f"Giro Config {n}", slug=f"giro-cfg-{self.tag}-{n}", description="d",
                date=date.today() + timedelta(days=30), location="Amaro", activity="Ciclismo",
            )
            db.add(ev)
            db.commit()
            return ev.id

    def with_model(self) -> int:
        eid = self.make_event()
        self.login("segreteria")
        r = self.post(f"{P}/eventi/{eid}/giornata/modello")
        self.assertRedirect(r, f"{P}/eventi/{eid}/giornata")
        return eid

    def make_reg(self, eid: int, **kw) -> int:  # type: ignore[no-untyped-def]
        with self.db() as db:
            reg = EventRegistration(
                event_id=eid, first_name=kw.pop("first_name", "Mario"), last_name=kw.pop("last_name", "Rossi"),
                payment_status="paid", total_amount_cents=2000, **kw,
            )
            db.add(reg)
            db.commit()
            return reg.id

    def choice_id(self, eid: int, code: str) -> int:
        with self.db() as db:
            for g in gs.option_groups(db, eid):
                for c in g.choices:
                    if c.code == code:
                        return c.id
        raise AssertionError(code)

    # --- modello ----------------------------------------------------------------
    def test_template_creates_giro(self) -> None:
        eid = self.with_model()
        with self.db() as db:
            groups = gs.option_groups(db, eid)
            self.assertEqual([g.label for g in groups], ["Percorso", "Pasti", "Maglia"])
            self.assertTrue(groups[0].required)
            self.assertEqual(groups[1].kind, "qty")
            self.assertEqual(groups[1].max_qty, 5)
            lungo = next(c for c in groups[0].choices if c.code == "LUNGO")
            self.assertTrue(lungo.requires_medical)
            sts = gs.stations(db, eid)
            self.assertEqual(
                [s.label for s in sts],
                ["Arrivato", "Pacco gara", "Pranzo", "Cena", "Maglia", "Partenza", "Traguardo"],
            )
            maglia = next(s for s in sts if s.label == "Maglia")
            self.assertEqual(len(maglia.condition_ids()), 4)
            self.assertEqual(next(s for s in sts if s.label == "Traguardo").timing_role, "arrivo")
        # secondo giro: non duplica
        r = self.post(f"{P}/eventi/{eid}/giornata/modello", follow_redirects=True)
        self.assertOk(r, "ha già opzioni")
        with self.db() as db:
            self.assertEqual(len(gs.option_groups(db, eid)), 3)

    def test_overview_page(self) -> None:
        eid = self.with_model()
        self.assertOk(self.client.get(f"{P}/eventi/{eid}/giornata"), "Opzioni d")
        self.assertOk(self.client.get(f"{P}/eventi/{eid}/giornata/opzioni"), "Percorso")
        self.assertOk(self.client.get(f"{P}/eventi/{eid}/giornata/postazioni"), "Pacco gara")
        self.assertOk(self.client.get(f"{P}/eventi/{eid}/giornata/prodotti"), "Vendita online")
        self.assertOk(self.client.get(f"{P}/eventi/{eid}"), "Postazioni")  # tab nel menu

    # --- opzioni ----------------------------------------------------------------
    def test_options_crud(self) -> None:
        eid = self.make_event()
        self.login("tecnico")
        url = f"{P}/eventi/{eid}/giornata/opzioni"
        r = self.post(url, {"action": "gruppo_salva", "label": "Cena sociale", "kind": "single", "required": "1", "public": "1", "max_qty": "5"})
        self.assertRedirect(r, url)
        with self.db() as db:
            g = db.query(EventOptionGroup).filter(EventOptionGroup.event_id == eid).one()
            gid = g.id
            self.assertTrue(g.required)
        r = self.post(url, {"action": "scelta_salva", "group_id": gid, "label": "Menu carne", "code": "carne", "price": "12,50", "capacity": "30", "active": "1"})
        self.assertRedirect(r, url)
        with self.db() as db:
            c = db.query(EventOptionChoice).filter(EventOptionChoice.group_id == gid).one()
            self.assertEqual((c.price_cents, c.capacity, c.code, c.active), (1250, 30, "CARNE", True))
            cid = c.id
        self.assertOk(self.client.get(url), "Menu carne")
        # modifica gruppo: ora facoltativo e solo staff
        self.post(url, {"action": "gruppo_salva", "group_id": gid, "label": "Cena sociale", "kind": "multi", "max_qty": "5"})
        with self.db() as db:
            g = db.get(EventOptionGroup, gid)
            self.assertEqual((g.kind, g.required, g.public), ("multi", False, False))
        # scelta errata: prezzo non valido
        r = self.post(url, {"action": "scelta_salva", "group_id": gid, "choice_id": cid, "label": "X", "price": "abc"}, follow_redirects=True)
        self.assertOk(r, "Importo non valido")
        # già presa: non si elimina
        reg = self.make_reg(eid)
        with self.db() as db:
            db.add(RegistrationChoice(registration_id=reg, group_id=gid, choice_id=cid, quantity=1, unit_price_cents=1250))
            db.commit()
        r = self.post(url, {"action": "scelta_elimina", "group_id": gid, "choice_id": cid}, follow_redirects=True)
        self.assertOk(r, "Disattivala")
        r = self.post(url, {"action": "gruppo_elimina", "group_id": gid}, follow_redirects=True)
        self.assertOk(r, "non si elimina")
        with self.db() as db:
            self.assertIsNotNone(db.get(EventOptionChoice, cid))
            db.query(RegistrationChoice).delete()
            db.commit()
        self.post(url, {"action": "scelta_elimina", "group_id": gid, "choice_id": cid})
        self.post(url, {"action": "gruppo_elimina", "group_id": gid})
        with self.db() as db:
            self.assertEqual(db.query(EventOptionGroup).filter(EventOptionGroup.event_id == eid).count(), 0)

    def test_move_groups(self) -> None:
        eid = self.with_model()
        url = f"{P}/eventi/{eid}/giornata/opzioni"
        with self.db() as db:
            pasti = gs.option_groups(db, eid)[1].id
        self.post(url, {"action": "gruppo_su", "group_id": pasti})
        with self.db() as db:
            self.assertEqual([g.label for g in gs.option_groups(db, eid)], ["Pasti", "Percorso", "Maglia"])

    def test_deleting_choice_cleans_station_conditions(self) -> None:
        eid = self.with_model()
        cena = self.choice_id(eid, "CENA")
        with self.db() as db:
            gid = db.get(EventOptionChoice, cena).group_id
        self.post(f"{P}/eventi/{eid}/giornata/opzioni", {"action": "scelta_elimina", "group_id": gid, "choice_id": cena})
        with self.db() as db:
            st = next(s for s in gs.stations(db, eid) if s.label == "Cena")
            self.assertEqual(st.condition_ids(), [])

    # --- postazioni --------------------------------------------------------------
    def test_stations_crud(self) -> None:
        eid = self.with_model()
        url = f"{P}/eventi/{eid}/giornata/postazioni"
        pranzo = self.choice_id(eid, "PRANZO")
        r = self.post(url, {"action": "salva", "label": "Ristoro", "kind": "consegna", "require_paid": "1",
                            "active": "1", "cond": [str(pranzo), "999999"]})
        self.assertRedirect(r, url)
        with self.db() as db:
            st = next(s for s in gs.stations(db, eid) if s.label == "Ristoro")
            self.assertEqual(st.condition_ids(), [pranzo])  # id estraneo scartato
            sid = st.id
        self.assertOk(self.client.get(url), "Ristoro")
        self.post(url, {"action": "salva", "station_id": sid, "label": "Ristoro 2", "kind": "tempo", "timing_role": "arrivo"})
        with self.db() as db:
            st = db.get(EventStation, sid)
            self.assertEqual((st.label, st.kind, st.timing_role, st.active, st.require_paid), ("Ristoro 2", "tempo", "arrivo", False, False))
        r = self.post(url, {"action": "salva", "label": "", "kind": "consegna"}, follow_redirects=True)
        self.assertOk(r, "obbligatorio")
        self.post(url, {"action": "elimina", "station_id": sid})
        with self.db() as db:
            self.assertIsNone(db.get(EventStation, sid))

    def test_station_with_marks_not_deleted(self) -> None:
        eid = self.with_model()
        reg = self.make_reg(eid)
        with self.db() as db:
            ev = db.get(Event, eid)
            st = next(s for s in gs.stations(db, eid) if s.label == "Arrivato")
            gs.mark_station(db, ev, st, db.get(EventRegistration, reg))
            db.commit()
            sid = st.id
        r = self.post(f"{P}/eventi/{eid}/giornata/postazioni", {"action": "elimina", "station_id": sid}, follow_redirects=True)
        self.assertOk(r, "passaggi registrati")

    # --- prodotti ----------------------------------------------------------------
    def test_products_crud_and_food_settings(self) -> None:
        eid = self.make_event()
        self.login("segreteria")
        url = f"{P}/eventi/{eid}/giornata/prodotti"
        self.post(url, {"action": "impostazioni", "food_online_open": "1", "food_note": "Ritiro al banco"})
        self.post(url, {"action": "salva", "name": "Panino", "category": "Cibo", "price": "4,50", "stock": "10", "online": "1", "active": "1"})
        with self.db() as db:
            ev = db.get(Event, eid)
            self.assertTrue(ev.food_online_open)
            self.assertEqual(ev.food_note, "Ritiro al banco")
            p = db.query(EventProduct).filter(EventProduct.event_id == eid).one()
            self.assertEqual((p.price_cents, p.stock, p.online), (450, 10, True))
            pid = p.id
        self.assertOk(self.client.get(url), "Panino")
        self.post(url, {"action": "salva", "product_id": pid, "name": "Panino", "price": "5"})
        with self.db() as db:
            p = db.get(EventProduct, pid)
            self.assertEqual((p.price_cents, p.stock, p.online, p.active), (500, None, False, False))
        self.post(url, {"action": "elimina", "product_id": pid})
        with self.db() as db:
            self.assertIsNone(db.get(EventProduct, pid))
        self.post(url, {"action": "impostazioni"})  # chiude
        with self.db() as db:
            self.assertFalse(db.get(Event, eid).food_online_open)

    # --- permessi ----------------------------------------------------------------
    def test_permissions(self) -> None:
        eid = self.with_model()
        base = f"{P}/eventi/{eid}/giornata"
        self.client.cookies.clear()
        self.login("lettura")
        self.assertOk(self.client.get(f"{base}/opzioni"))
        r = self.post(f"{base}/opzioni", {"action": "gruppo_salva", "label": "Zeta", "kind": "single"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.post(f"{base}/modello").status_code, 403)
        self.assertEqual(self.post(f"{base}/prodotti", {"action": "impostazioni"}).status_code, 403)
        self.client.cookies.clear()
        self._csrf = None
        self.login("volontario")
        self.assertEqual(self.client.get(base).status_code, 403)
        self.assertEqual(self.client.get(f"{base}/opzioni").status_code, 403)
        self.assertEqual(self.post(f"{base}/postazioni", {"action": "su", "station_id": 1}).status_code, 403)
        with self.db() as db:
            self.assertEqual(len(gs.option_groups(db, eid)), 3)

    # --- iscrizione: scelte -------------------------------------------------------
    def test_registration_choices_edit(self) -> None:
        eid = self.with_model()
        reg = self.make_reg(eid)
        with self.db() as db:
            groups = gs.option_groups(db, eid)
            percorso, pasti = groups[0].id, groups[1].id
        lungo, pranzo = self.choice_id(eid, "LUNGO"), self.choice_id(eid, "PRANZO")
        page = self.client.get(f"{P}/eventi/{eid}/iscrizioni/{reg}")
        self.assertOk(page, "Scelte dell")
        self.assertIn("/pass/", page.text)
        data = {"first_name": "Mario", "last_name": "Rossi", "payment_status": "paid", "total_amount": "20,00",
                "choices_form": "1", f"opt_{percorso}": str(lungo), f"qty_{pranzo}": "2"}
        r = self.post(f"{P}/eventi/{eid}/iscrizioni/{reg}", data)
        self.assertRedirect(r)
        with self.db() as db:
            rows = gs.registration_choices(db, [reg])[reg]
            self.assertEqual(sorted((x.choice.code, x.quantity) for x in rows), [("LUNGO", 1), ("PRANZO", 2)])
            self.assertEqual(db.get(EventRegistration, reg).total_amount_cents, 2000)  # non ricalcolato
            self.assertTrue(db.get(EventRegistration, reg).pass_token)
        self.assertOk(self.client.get(f"{P}/eventi/{eid}/iscrizioni/{reg}"), "Pranzo")
        # lista con badge e filtro per scelta
        listing = self.client.get(f"{P}/eventi/{eid}/iscrizioni?scelta={lungo}")
        self.assertOk(listing, "LUNGO")
        other = self.make_reg(eid, first_name="Zeno", last_name="Altro")
        listing = self.client.get(f"{P}/eventi/{eid}/iscrizioni?scelta={lungo}")
        self.assertIn("Rossi", listing.text)
        self.assertNotIn("Altro", listing.text)
        self.assertIsNotNone(other)

    # --- duplica / elimina -------------------------------------------------------
    def test_duplicate_copies_config(self) -> None:
        eid = self.with_model()
        reg = self.make_reg(eid)
        self.post(f"{P}/eventi/{eid}/giornata/prodotti", {"action": "salva", "name": "Birra", "price": "3", "online": "1", "active": "1"})
        with self.db() as db:
            db.query(Event).filter(Event.id == eid).update({"food_online_open": True})
            db.commit()
        r = self.post(f"{P}/eventi/{eid}/duplica")
        self.assertRedirect(r, f"{P}/eventi/")
        new_id = int(r.headers["location"].rstrip("/").split("/")[-1])
        with self.db() as db:
            groups = gs.option_groups(db, new_id)
            self.assertEqual([g.label for g in groups], ["Percorso", "Pasti", "Maglia"])
            self.assertEqual(sum(len(g.choices) for g in groups), 8)
            new_choice_ids = {c.id for g in groups for c in g.choices}
            old_choice_ids = {c.id for g in gs.option_groups(db, eid) for c in g.choices}
            self.assertFalse(new_choice_ids & old_choice_ids)
            sts = gs.stations(db, new_id)
            self.assertEqual(len(sts), 7)
            maglia = next(s for s in sts if s.label == "Maglia")
            self.assertEqual(set(maglia.condition_ids()) & new_choice_ids, set(maglia.condition_ids()))
            self.assertEqual(len(maglia.condition_ids()), 4)
            self.assertEqual([p.name for p in gs.products(db, new_id)], ["Birra"])
            self.assertEqual(db.query(EventRegistration).filter(EventRegistration.event_id == new_id).count(), 0)
            self.assertFalse(db.get(Event, new_id).food_online_open)
            self.assertIsNotNone(db.get(EventRegistration, reg))

    def test_delete_event_with_config(self) -> None:
        eid = self.with_model()
        reg = self.make_reg(eid)
        with self.db() as db:
            ev = db.get(Event, eid)
            p = EventProduct(event_id=eid, name="Panino", price_cents=500, online=True)
            db.add(p)
            db.flush()
            order = gs.build_order(db, ev, {p.id: 1}, channel="cassa")
            order.registration_id = reg
            db.commit()
            oid = order.id
        self.login("admin")
        self.post(f"{P}/eventi/{eid}/giornata/opzioni", {"action": "gruppo_elimina", "group_id": 0})  # 404, nessun effetto
        with self.db() as db:
            order = db.get(EventOrder, oid)
            gs.mark_order_paid(order, "contanti")
            db.commit()
        r = self.post(f"{P}/eventi/{eid}/elimina", follow_redirects=True)
        self.assertEqual(r.status_code, 400)
        self.assertIn("ordin", r.text)
        with self.db() as db:
            self.assertIsNotNone(db.get(Event, eid))
            order = db.get(EventOrder, oid)
            order.status = "pending"
            db.commit()
        r = self.post(f"{P}/eventi/{eid}/elimina")
        self.assertRedirect(r, f"{P}/eventi")
        with self.db() as db:
            self.assertIsNone(db.get(Event, eid))
            self.assertEqual(db.query(EventOptionGroup).filter(EventOptionGroup.event_id == eid).count(), 0)
            self.assertEqual(db.query(EventStation).filter(EventStation.event_id == eid).count(), 0)
            self.assertEqual(db.query(EventOrder).filter(EventOrder.event_id == eid).count(), 0)

    # --- CSV ---------------------------------------------------------------------
    def test_csv_has_option_and_station_columns(self) -> None:
        eid = self.with_model()
        reg = self.make_reg(eid)
        with self.db() as db:
            ev = db.get(Event, eid)
            r = db.get(EventRegistration, reg)
            groups = gs.option_groups(db, eid)
            lungo = next(c for c in groups[0].choices if c.code == "LUNGO")
            pranzo = next(c for c in groups[1].choices if c.code == "PRANZO")
            cena = next(c for c in groups[1].choices if c.code == "CENA")
            gs.save_choices(db, r, [gs.Selection(groups[0], lungo, 1), gs.Selection(groups[1], pranzo, 2), gs.Selection(groups[1], cena, 1)])
            gs.mark_station(db, ev, next(s for s in gs.stations(db, eid) if s.label == "Pacco gara"), r)
            db.commit()
        resp = self.client.get(f"{P}/eventi/{eid}/iscrizioni/export.csv")
        self.assertOk(resp)
        text = resp.text
        header, row = text.splitlines()[0], text.splitlines()[1]
        for col in ("Percorso", "Pasti", "Maglia", "Postazione: Pacco gara", "Postazione: Traguardo"):
            self.assertIn(col, header)
        self.assertIn("Lungo", row)
        self.assertIn("Pranzo x2; Cena x1", row)


if __name__ == "__main__":
    unittest.main()
