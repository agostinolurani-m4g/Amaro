"""Giornata evento: logica del servizio (opzioni, postazioni, ordini), senza HTTP."""
from __future__ import annotations

import itertools
import unittest
from datetime import date, datetime, timedelta, timezone

from gestionale_helpers import GestionaleTestCase

from app.gestionale import giornata_service as gs
from app.gestionale.models_giornata import (
    EventOptionChoice,
    EventOptionGroup,
    EventProduct,
    EventStation,
)
from app.models import Event, EventRegistration

_counter = itertools.count(1)


class GiornataServiceBase(GestionaleTestCase):
    roles = ("admin", "segreteria", "tesoreria", "tecnico", "lettura", "volontario")

    def new_event(self, db):  # type: ignore[no-untyped-def]
        n = next(_counter)
        ev = Event(
            title=f"Giro Prova {n}", slug=f"giro-{self.tag}-{n}", description="d",
            date=date.today() + timedelta(days=20), location="Amaro", activity="Ciclismo",
        )
        db.add(ev)
        db.flush()
        return ev

    def new_reg(self, db, ev, paid=True, **kw):  # type: ignore[no-untyped-def]
        kw.setdefault("first_name", "Mario")
        kw.setdefault("last_name", "Rossi")
        reg = EventRegistration(
            event_id=ev.id, payment_status="paid" if paid else "pending",
            total_amount_cents=1000, **kw,
        )
        db.add(reg)
        db.flush()
        return reg

    def pick(self, db, ev, reg, **wanted):  # type: ignore[no-untyped-def]
        """wanted: codice scelta -> quantità."""
        selections = []
        for g in gs.option_groups(db, ev.id):
            for c in g.choices:
                if c.code in wanted:
                    selections.append(gs.Selection(g, c, wanted[c.code]))
        gs.save_choices(db, reg, selections)

    def station(self, db, ev, label):  # type: ignore[no-untyped-def]
        return next(s for s in gs.stations(db, ev.id) if s.label == label)

    def choice(self, db, ev, code):  # type: ignore[no-untyped-def]
        for g in gs.option_groups(db, ev.id):
            for c in g.choices:
                if c.code == code:
                    return g, c
        raise AssertionError(code)


class OptionsTests(GiornataServiceBase):
    def test_template_and_parse_required(self) -> None:
        with self.db() as db:
            ev = self.new_event(db)
            self.assertTrue(gs.apply_giro_template(db, ev))
            self.assertFalse(gs.apply_giro_template(db, ev))  # già configurato
            groups = gs.option_groups(db, ev.id)
            self.assertEqual([g.label for g in groups], ["Percorso", "Pasti", "Maglia"])
            sel, errors = gs.parse_form_choices(db, groups, {})
            self.assertTrue(any("Percorso" in e and "obbligatoria" in e for e in errors))
            _, lungo = self.choice(db, ev, "LUNGO")
            sel, errors = gs.parse_form_choices(db, groups, {f"opt_{groups[0].id}": str(lungo.id)})
            self.assertEqual(errors, [])
            self.assertEqual([s.choice.code for s in sel], ["LUNGO"])
            self.assertTrue(gs.selections_require_medical(sel))

    def test_not_enforce_required(self) -> None:
        with self.db() as db:
            ev = self.new_event(db)
            gs.apply_giro_template(db, ev)
            _, errors = gs.parse_form_choices(db, gs.option_groups(db, ev.id), {}, enforce_required=False)
            self.assertEqual(errors, [])

    def test_single_multi_qty(self) -> None:
        with self.db() as db:
            ev = self.new_event(db)
            single = EventOptionGroup(event_id=ev.id, label="S", kind="single", required=False)
            multi = EventOptionGroup(event_id=ev.id, label="M", kind="multi", required=False)
            qty = EventOptionGroup(event_id=ev.id, label="Q", kind="qty", required=False, max_qty=3)
            db.add_all([single, multi, qty])
            db.flush()
            cs = [EventOptionChoice(group_id=single.id, label=f"s{i}", price_cents=100) for i in range(2)]
            cm = [EventOptionChoice(group_id=multi.id, label=f"m{i}", price_cents=50) for i in range(2)]
            cq = EventOptionChoice(group_id=qty.id, label="q", price_cents=200)
            db.add_all(cs + cm + [cq])
            db.flush()
            groups = gs.option_groups(db, ev.id)

            class Form(dict):
                def getlist(self, name):  # type: ignore[no-untyped-def]
                    value = self.get(name)
                    return value if isinstance(value, list) else ([value] if value else [])

            form = Form({
                f"opt_{single.id}": [str(cs[0].id), str(cs[1].id)],  # single: vale solo il primo
                f"opt_{multi.id}": [str(cm[0].id), str(cm[1].id)],
                f"qty_{cq.id}": "2",
            })
            sel, errors = gs.parse_form_choices(db, groups, form)
            self.assertEqual(errors, [])
            self.assertEqual(len(sel), 4)
            self.assertEqual(gs.selections_total(sel), 100 + 50 + 50 + 400)
            sel, errors = gs.parse_form_choices(db, groups, Form({f"qty_{cq.id}": "9"}))
            self.assertTrue(any("quantità non valida" in e for e in errors))
            sel, errors = gs.parse_form_choices(db, groups, Form({f"opt_{single.id}": "99999"}))
            self.assertTrue(any("scelta non valida" in e for e in errors))

    def test_inactive_and_capacity(self) -> None:
        with self.db() as db:
            ev = self.new_event(db)
            gs.apply_giro_template(db, ev)
            groups = gs.option_groups(db, ev.id)
            pasti = groups[1]
            pranzo = next(c for c in pasti.choices if c.code == "PRANZO")
            cena = next(c for c in pasti.choices if c.code == "CENA")
            cena.active = False
            pranzo.capacity = 3
            db.flush()
            sel, errors = gs.parse_form_choices(db, groups, {f"qty_{cena.id}": "1"}, enforce_required=False)
            self.assertEqual(sel, [])  # scelta inattiva ignorata
            r1 = self.new_reg(db, ev)
            gs.save_choices(db, r1, [gs.Selection(pasti, pranzo, 2)])
            sel, errors = gs.parse_form_choices(db, groups, {f"qty_{pranzo.id}": "2"}, enforce_required=False)
            self.assertTrue(any("restano solo 1" in e for e in errors), errors)
            # stessa iscrizione esclusa dal conteggio: ok
            sel, errors = gs.parse_form_choices(
                db, groups, {f"qty_{pranzo.id}": "3"}, exclude_registration_id=r1.id, enforce_required=False
            )
            self.assertEqual(errors, [])
            r2 = self.new_reg(db, ev)
            gs.save_choices(db, r2, [gs.Selection(pasti, pranzo, 1)])
            sel, errors = gs.parse_form_choices(db, groups, {f"qty_{pranzo.id}": "1"}, enforce_required=False)
            self.assertTrue(any("esaurito" in e for e in errors), errors)
            self.assertEqual(gs.choices_left(db, groups)[pranzo.id], 0)

    def test_save_replaces_and_badges(self) -> None:
        with self.db() as db:
            ev = self.new_event(db)
            gs.apply_giro_template(db, ev)
            reg = self.new_reg(db, ev)
            self.pick(db, ev, reg, LUNGO=1, PRANZO=2)
            self.pick(db, ev, reg, CORTO=1)
            rows = gs.registration_choices(db, [reg.id])[reg.id]
            self.assertEqual([r.choice.code for r in rows], ["CORTO"])
            self.assertEqual(gs.choice_badges(rows)[0]["badge"], "CORTO")


class StationTests(GiornataServiceBase):
    def setup_event(self, db):  # type: ignore[no-untyped-def]
        ev = self.new_event(db)
        gs.apply_giro_template(db, ev)
        return ev

    def test_station_due_conditions_and_quantity(self) -> None:
        with self.db() as db:
            ev = self.setup_event(db)
            reg = self.new_reg(db, ev)
            self.pick(db, ev, reg, LUNGO=1, PRANZO=3)
            by = {s.station.label: s for s in gs.station_statuses(db, ev, reg)}
            self.assertEqual(by["Arrivato"].due, 1)
            self.assertEqual(by["Pranzo"].due, 3)
            self.assertEqual(by["Cena"].due, 0)
            self.assertFalse(by["Cena"].applies)
            self.assertEqual(by["Maglia"].due, 0)
            self.assertEqual(by["Partenza"].due, 1)

    def test_mark_station_rules(self) -> None:
        with self.db() as db:
            ev = self.setup_event(db)
            reg = self.new_reg(db, ev)
            self.pick(db, ev, reg, LUNGO=1, PRANZO=2)
            pranzo = self.station(db, ev, "Pranzo")
            cena = self.station(db, ev, "Cena")
            with self.assertRaises(gs.GiornataError):
                gs.mark_station(db, ev, cena, reg)  # non spetta
            st = gs.mark_station(db, ev, pranzo, reg, quantity=1)  # parziale
            self.assertEqual((st.done, st.due), (1, 2))
            self.assertFalse(st.complete)
            self.assertIsNotNone(reg.checked_in_at)
            st = gs.mark_station(db, ev, pranzo, reg)  # il resto
            self.assertTrue(st.complete)
            with self.assertRaises(gs.GiornataError) as cm:
                gs.mark_station(db, ev, pranzo, reg)
            self.assertIn("già fatto", str(cm.exception))
            self.assertTrue(gs.unmark_station(db, pranzo, reg))
            self.assertFalse(gs.unmark_station(db, pranzo, reg))
            self.assertEqual(gs.station_statuses(db, ev, reg, [pranzo])[0].done, 0)

    def test_mark_unpaid(self) -> None:
        with self.db() as db:
            ev = self.setup_event(db)
            reg = self.new_reg(db, ev, paid=False)
            pacco = self.station(db, ev, "Pacco gara")
            with self.assertRaises(gs.GiornataError) as cm:
                gs.mark_station(db, ev, pacco, reg)
            self.assertIn("non pagata", str(cm.exception))
            st = gs.mark_station(db, ev, pacco, reg, force=True)
            self.assertTrue(st.complete)

    def test_other_event_rejected(self) -> None:
        with self.db() as db:
            ev = self.setup_event(db)
            other = self.setup_event(db)
            reg = self.new_reg(db, other)
            with self.assertRaises(gs.GiornataError):
                gs.mark_station(db, ev, self.station(db, ev, "Arrivato"), reg)

    def test_lookup(self) -> None:
        with self.db() as db:
            ev = self.setup_event(db)
            reg = self.new_reg(db, ev, first_name="Giulia", last_name="Bianchi", bib_number="42")
            token = gs.ensure_pass_token(reg)
            db.flush()
            self.assertEqual(gs.lookup_registrations(db, ev, token)[0].id, reg.id)
            self.assertEqual(gs.lookup_registrations(db, ev, f"https://x.it/eventi/a/pass/{token}")[0].id, reg.id)
            self.assertEqual(gs.lookup_registrations(db, ev, "42")[0].id, reg.id)
            self.assertEqual(gs.lookup_registrations(db, ev, "bianchi giul")[0].id, reg.id)
            self.assertEqual(gs.lookup_registrations(db, ev, "zzzz"), [])
            self.assertEqual(gs.lookup_registrations(db, ev, "   "), [])

    def test_elapsed_and_results(self) -> None:
        with self.db() as db:
            ev = self.setup_event(db)
            reg = self.new_reg(db, ev)
            via = self.new_reg(db, ev, first_name="Anna")
            start = self.station(db, ev, "Partenza")
            finish = self.station(db, ev, "Traguardo")
            gs.mark_station(db, ev, start, reg)
            gs.mark_station(db, ev, finish, reg)
            gs.mark_station(db, ev, start, via)  # parte ma non arriva
            from app.gestionale.models_giornata import StationMark

            t0 = datetime(2026, 5, 10, 8, 0, 0, tzinfo=timezone.utc)
            for m in db.query(StationMark).all():
                if m.registration_id == reg.id:
                    m.at = t0 if m.station_id == start.id else t0 + timedelta(hours=2, minutes=5, seconds=7)
            db.flush()
            statuses = gs.station_statuses(db, ev, reg)
            self.assertEqual(gs.format_elapsed(gs.elapsed_for(statuses)), "2:05:07")
            self.assertIsNone(gs.elapsed_for(gs.station_statuses(db, ev, via)))
            res = gs.results(db, ev)
            self.assertEqual(len(res), 1)
            self.assertEqual(res[0]["elapsed_text"], "2:05:07")

    def test_counters(self) -> None:
        with self.db() as db:
            ev = self.setup_event(db)
            a = self.new_reg(db, ev)
            b = self.new_reg(db, ev)
            self.pick(db, ev, a, PRANZO=2)
            self.pick(db, ev, b, PRANZO=1)
            gs.mark_station(db, ev, self.station(db, ev, "Pranzo"), a, quantity=1)
            c = {x["station"].label: x for x in gs.station_counters(db, ev)}["Pranzo"]
            self.assertEqual((c["people"], c["due"], c["done"], c["people_done"]), (2, 3, 1, 0))


class OrderTests(GiornataServiceBase):
    def setup_products(self, db):  # type: ignore[no-untyped-def]
        ev = self.new_event(db)
        panino = EventProduct(event_id=ev.id, name="Panino", price_cents=500, stock=3, online=True)
        birra = EventProduct(event_id=ev.id, name="Birra", price_cents=300, online=False)
        db.add_all([panino, birra])
        db.flush()
        return ev, panino, birra

    def test_build_order(self) -> None:
        with self.db() as db:
            ev, panino, birra = self.setup_products(db)
            with self.assertRaises(gs.GiornataError):
                gs.build_order(db, ev, {})
            with self.assertRaises(gs.GiornataError):
                gs.build_order(db, ev, {panino.id: 0})
            with self.assertRaises(gs.GiornataError) as cm:
                gs.build_order(db, ev, {birra.id: 1})  # non online
            self.assertIn("non è più disponibile", str(cm.exception))
            order = gs.build_order(db, ev, {panino.id: 2}, buyer_name="Ada")
            self.assertEqual(order.total_cents, 1000)
            self.assertEqual(order.status, "pending")
            self.assertEqual(len(order.short_code), 5)
            # scorta: 2 impegnati (ordine in attesa recente), ne restano 1
            with self.assertRaises(gs.GiornataError) as cm:
                gs.build_order(db, ev, {panino.id: 2})
            self.assertIn("ne restano solo 1", str(cm.exception))
            # in cassa si vende anche il non-online
            cassa = gs.build_order(db, ev, {birra.id: 2}, channel="cassa")
            self.assertEqual(cassa.total_cents, 600)
            with self.assertRaises(gs.GiornataError):
                gs.build_order(db, ev, {panino.id: gs.MAX_CART_QTY + 1})

    def test_deliver(self) -> None:
        with self.db() as db:
            ev, panino, birra = self.setup_products(db)
            order = gs.build_order(db, ev, {panino.id: 2, birra.id: 1}, channel="cassa")
            with self.assertRaises(gs.GiornataError):
                gs.deliver_order(db, order)  # non pagato
            self.assertTrue(gs.mark_order_paid(order, "contanti"))
            self.assertFalse(gs.mark_order_paid(order, "contanti"))
            item = next(i for i in order.items if i.name == "Panino")
            gs.deliver_order(db, order, item.id, quantity=1)
            self.assertEqual(item.delivered_qty, 1)
            self.assertIsNone(order.collected_at)
            gs.deliver_order(db, order)  # tutto il resto
            self.assertIsNotNone(order.collected_at)
            with self.assertRaises(gs.GiornataError) as cm:
                gs.deliver_order(db, order)
            self.assertIn("Già consegnato", str(cm.exception))
            gs.undo_delivery(db, order)
            self.assertIsNone(order.collected_at)
            self.assertEqual(sum(i.delivered_qty for i in order.items), 0)

    def test_find_order(self) -> None:
        with self.db() as db:
            ev, panino, _ = self.setup_products(db)
            order = gs.build_order(db, ev, {panino.id: 1})
            self.assertEqual(gs.find_order(db, ev, order.short_code).id, order.id)
            self.assertEqual(gs.find_order(db, ev, order.short_code.lower()).id, order.id)
            self.assertEqual(gs.find_order(db, ev, order.token).id, order.id)
            self.assertEqual(gs.find_order(db, ev, f"https://amarobici.it/eventi/x/ordine/{order.token}").id, order.id)
            self.assertIsNone(gs.find_order(db, ev, "ZZZZZ"))
            self.assertIsNone(gs.find_order(db, ev, ""))

    def test_stats(self) -> None:
        with self.db() as db:
            ev, panino, _ = self.setup_products(db)
            o = gs.build_order(db, ev, {panino.id: 2}, channel="online")
            gs.mark_order_paid(o, "nexi")
            db.flush()
            stats = gs.order_stats(db, ev)
            self.assertEqual((stats.paid_count, stats.paid_cents, stats.online_cents), (1, 1000, 1000))
            self.assertEqual(stats.by_product[0]["sold"], 2)


if __name__ == "__main__":
    unittest.main()
