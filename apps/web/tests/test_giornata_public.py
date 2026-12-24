"""Giornata evento, lato pubblico: opzioni nel modulo, pass, cibo online, esito Nexi."""
from __future__ import annotations

import os
import re
from uuid import uuid4

import _no_real_email  # noqa: F401,E402  (prima di app.*)
import unittest
from unittest import mock

os.environ.setdefault("NEXI_ENDPOINT", "https://example.test/nexi")
os.environ.setdefault("NEXI_SUCCESS_URL", "https://example.test/nexi/success")
os.environ.setdefault("NEXI_FAILURE_URL", "https://example.test/nexi/failure")
os.environ.setdefault("SESSION_SECRET", "test-giornata-secret")
os.environ.setdefault("M4G_SITE_PASSWORD", "test-m4g-password")

from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.gestionale import ensure_gestionale_schema  # noqa: E402
from app.gestionale.models_giornata import (  # noqa: E402
    EventOptionChoice,
    EventOptionGroup,
    EventOrder,
    EventOrderItem,
    EventProduct,
    EventStation,
    RegistrationChoice,
    StationMark,
)
from app.gestionale.models_eventi import RegistrationPayment  # noqa: E402
from app.models import Event, EventRegistration  # noqa: E402
from app.nexi import NexiXpayClient  # noqa: E402

TEST_CLIENT = NexiXpayClient(
    merchant_id="ALIAS_TEST",
    api_key="CHIAVE_SEGRETA",
    endpoint="https://example.test/nexi",
    success_url="https://example.test/nexi/success",
    failure_url="https://example.test/nexi/failure",
)

PRIVACY = {"privacy_photo": "on", "privacy_other": "on"}


def nexi_params(ref: str, importo: int, esito: str = "OK", **over: str) -> dict[str, str]:
    params = {
        "alias": "ALIAS_TEST",
        "codTrans": ref,
        "esito": esito,
        "importo": str(importo),
        "divisa": "EUR",
        "data": "20260510",
        "orario": "101500",
        "codAut": "ABC123" if esito == "OK" else "",
    }
    params.update(over)
    params["mac"] = TEST_CLIENT.result_mac(params)
    return params


class GiornataBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_gestionale_schema()
        cls._tc = TestClient(main.app)
        cls.client = cls._tc.__enter__()
        cls.slug = f"test-giornata-{uuid4().hex[:8]}"
        with SessionLocal() as db:
            event = Event(
                title="Giro di prova",
                slug=cls.slug,
                is_amaro_event=True,
                event_price_cents=1000,
                registration_capacity=None,
            )
            db.add(event)
            db.flush()
            cls.event_id = event.id
            percorso = EventOptionGroup(event_id=event.id, label="Percorso", kind="single", required=True, position=1)
            db.add(percorso)
            db.flush()
            cls.lungo = EventOptionChoice(group_id=percorso.id, label="Lungo", price_cents=500, requires_medical=True, position=1)
            cls.corto = EventOptionChoice(group_id=percorso.id, label="Corto", price_cents=0, position=2)
            cls.pieno = EventOptionChoice(group_id=percorso.id, label="Gita", price_cents=0, capacity=1, position=3)
            pasti = EventOptionGroup(event_id=event.id, label="Pasti", kind="qty", required=False, max_qty=4, position=2)
            db.add_all([cls.lungo, cls.corto, cls.pieno, pasti])
            db.flush()
            cls.pranzo = EventOptionChoice(group_id=pasti.id, label="Pranzo", price_cents=1200, position=1)
            db.add(cls.pranzo)
            db.flush()
            cls.percorso_id, cls.pasti_id = percorso.id, pasti.id
            cls.lungo_id, cls.corto_id, cls.pieno_id, cls.pranzo_id = (
                cls.lungo.id, cls.corto.id, cls.pieno.id, cls.pranzo.id,
            )
            # la scelta "Gita" ha 1 posto già preso da un altro iscritto
            other = EventRegistration(event_id=event.id, first_name="Altro", last_name="Iscritto", payment_status="paid")
            db.add(other)
            db.flush()
            db.add(RegistrationChoice(registration_id=other.id, group_id=percorso.id, choice_id=cls.pieno.id, quantity=1))
            cls.panino = EventProduct(event_id=event.id, name="Panino", category="Cibo", price_cents=500, stock=60, online=True)
            cls.birra = EventProduct(event_id=event.id, name="Birra", category="Bevande", price_cents=300, online=True)
            cls.solo_cassa = EventProduct(event_id=event.id, name="Caffè", category="Bevande", price_cents=100, online=False)
            db.add_all([cls.panino, cls.birra, cls.solo_cassa])
            db.add(EventStation(event_id=event.id, label="Pacco gara", kind="consegna"))
            db.commit()
            cls.panino_id, cls.birra_id, cls.cassa_id = cls.panino.id, cls.birra.id, cls.solo_cassa.id

    @classmethod
    def tearDownClass(cls) -> None:
        with SessionLocal() as db:
            reg_ids = [r.id for r in db.query(EventRegistration.id).filter_by(event_id=cls.event_id)]
            order_ids = [o.id for o in db.query(EventOrder.id).filter_by(event_id=cls.event_id)]
            station_ids = [s.id for s in db.query(EventStation.id).filter_by(event_id=cls.event_id)]
            if order_ids:
                db.query(EventOrderItem).filter(EventOrderItem.order_id.in_(order_ids)).delete(synchronize_session=False)
                db.query(EventOrder).filter(EventOrder.id.in_(order_ids)).delete(synchronize_session=False)
            if station_ids:
                db.query(StationMark).filter(StationMark.station_id.in_(station_ids)).delete(synchronize_session=False)
            if reg_ids:
                db.query(RegistrationChoice).filter(RegistrationChoice.registration_id.in_(reg_ids)).delete(synchronize_session=False)
            group_ids = [g.id for g in db.query(EventOptionGroup.id).filter_by(event_id=cls.event_id)]
            if group_ids:
                db.query(EventOptionChoice).filter(EventOptionChoice.group_id.in_(group_ids)).delete(synchronize_session=False)
                db.query(EventOptionGroup).filter(EventOptionGroup.id.in_(group_ids)).delete(synchronize_session=False)
            db.query(EventStation).filter_by(event_id=cls.event_id).delete(synchronize_session=False)
            db.query(EventProduct).filter_by(event_id=cls.event_id).delete(synchronize_session=False)
            db.query(RegistrationPayment).filter_by(event_id=cls.event_id).delete(synchronize_session=False)
            db.query(EventRegistration).filter_by(event_id=cls.event_id).delete(synchronize_session=False)
            db.query(Event).filter_by(id=cls.event_id).delete(synchronize_session=False)
            db.commit()
        cls._tc.__exit__(None, None, None)

    def setUp(self) -> None:
        self._patch = mock.patch.object(main, "nexi_client", TEST_CLIENT)
        self._patch.start()
        self.addCleanup(self._patch.stop)

    # --- helpers -------------------------------------------------------------
    def register(self, extra: dict | None = None, slug: str | None = None, **kw):  # type: ignore[no-untyped-def]
        data = {
            "first_name": "Maria",
            "last_name": "Rossi",
            "email": "maria@example.test",
            "phone": "3331234567",
            **PRIVACY,
        }
        data.update(extra or {})
        return self.client.post(f"/eventi/{slug or self.slug}/iscrizione", data=data, follow_redirects=False, **kw)

    def registration(self, email: str = "maria@example.test") -> EventRegistration:
        with SessionLocal() as db:
            reg = (
                db.query(EventRegistration)
                .filter_by(event_id=self.event_id, email=email)
                .order_by(EventRegistration.id.desc())
                .first()
            )
            assert reg is not None
            db.expunge(reg)
            return reg

    def set_food(self, open_: bool) -> None:
        with SessionLocal() as db:
            db.query(Event).filter_by(id=self.event_id).update({"food_online_open": open_, "food_note": "Ritiro allo stand A"})
            db.commit()

    def checkout(self, cart: dict[int, int], **extra: str):  # type: ignore[no-untyped-def]
        data = {"name": "Luca Verdi", "email": "luca@example.test", "phone": ""}
        data.update({f"qty_{pid}": str(q) for pid, q in cart.items()})
        data.update(extra)
        return self.client.post(f"/eventi/{self.slug}/cibo", data=data)

    def last_order(self) -> EventOrder:
        with SessionLocal() as db:
            order = db.query(EventOrder).filter_by(event_id=self.event_id).order_by(EventOrder.id.desc()).first()
            assert order is not None
            _ = list(order.items)
            db.expunge(order)
            return order

    def order_status(self, order_id: int) -> str:
        with SessionLocal() as db:
            return db.get(EventOrder, order_id).status


class RegistrationOptionsTests(GiornataBase):
    def test_form_renders_options(self) -> None:
        response = self.client.get(f"/eventi/{self.slug}")
        self.assertEqual(response.status_code, 200)
        html = response.text
        self.assertIn(f'name="opt_{self.percorso_id}"', html)
        self.assertIn(f'name="qty_{self.pranzo_id}"', html)
        self.assertIn("Lungo", html)
        self.assertRegex(html, r"Esaurito")  # "Gita" ha 0 posti rimasti
        self.assertIn('id="gi-total"', html)

    def test_valid_registration_saves_choices_and_total(self) -> None:
        email = f"ok-{uuid4().hex[:6]}@example.test"
        response = self.register(
            {
                "email": email,
                f"opt_{self.percorso_id}": str(self.corto_id),
                f"qty_{self.pranzo_id}": "2",
            }
        )
        self.assertEqual(response.status_code, 200, response.text[:500])  # pagina di pagamento Nexi
        reg = self.registration(email)
        self.assertEqual(reg.total_amount_cents, 1000 + 2 * 1200)
        self.assertTrue(reg.pass_token)
        with SessionLocal() as db:
            saved = {c.choice_id: c.quantity for c in db.query(RegistrationChoice).filter_by(registration_id=reg.id)}
        self.assertEqual(saved, {self.corto_id: 1, self.pranzo_id: 2})
        self.assertIn(str(1000 + 2 * 1200), response.text)  # importo nel payload Nexi

    def test_missing_required_choice(self) -> None:
        response = self.register({"first_name": "Zeno", f"qty_{self.pranzo_id}": "1"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("scelta obbligatoria", response.text)
        # il valore scelto viene ripresentato
        self.assertRegex(response.text, rf'name="qty_{self.pranzo_id}"[^>]*value="1"')

    def test_sold_out_choice(self) -> None:
        response = self.register({f"opt_{self.percorso_id}": str(self.pieno_id)})
        self.assertEqual(response.status_code, 400)
        self.assertIn("esaurito", response.text)

    def test_requires_medical_without_certificate(self) -> None:
        response = self.register({f"opt_{self.percorso_id}": str(self.lungo_id)})
        self.assertEqual(response.status_code, 400)
        self.assertIn("certificato medico", response.text.lower())

    def test_invalid_quantity(self) -> None:
        response = self.register({f"opt_{self.percorso_id}": str(self.corto_id), f"qty_{self.pranzo_id}": "9"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("quantità non valida", response.text)

    def test_event_without_options_still_works(self) -> None:
        slug = f"test-giornata-free-{uuid4().hex[:8]}"
        with SessionLocal() as db:
            db.add(Event(title="Uscita libera", slug=slug, is_amaro_event=True, event_price_cents=0))
            db.commit()
        try:
            page = self.client.get(f"/eventi/{slug}")
            self.assertEqual(page.status_code, 200)
            self.assertNotIn('id="gi-options"', page.text)
            email = f"free-{uuid4().hex[:6]}@example.test"
            response = self.register({"email": email}, slug=slug)
            self.assertEqual(response.status_code, 303)
            self.assertIn("registered=1", response.headers["location"])
            self.assertIn("pass=", response.headers["location"])
            followed = self.client.get(response.headers["location"])
            self.assertEqual(followed.status_code, 200)
            self.assertIn("/pass/", followed.text)
        finally:
            with SessionLocal() as db:
                event = db.query(Event).filter_by(slug=slug).first()
                db.query(EventRegistration).filter_by(event_id=event.id).delete(synchronize_session=False)
                db.query(Event).filter_by(id=event.id).delete(synchronize_session=False)
                db.commit()


class EventCardTests(GiornataBase):
    """Iscrizione pagata con carta: un incasso per ogni pagamento confermato, mai doppi."""

    def setUp(self) -> None:
        self.nexi = mock.patch.object(main, "nexi_client", TEST_CLIENT)
        self.nexi.start()
        self.addCleanup(self.nexi.stop)
        sent = mock.patch.object(main, "_send_event_payment_emails")
        self.mail = sent.start()
        self.addCleanup(sent.stop)

    def register(self, name: str) -> tuple[int, str, str]:
        data = {"first_name": name, "last_name": "Carta", "email": "carta@example.test", "phone": "3330001112",
                f"opt_{self.percorso_id}": str(self.corto_id), f"qty_{self.pranzo_id}": "1", **PRIVACY}
        r = self.client.post(f"/eventi/{self.slug}/iscrizione", data=data)
        self.assertEqual(r.status_code, 200, r.text[:300])
        ref = re.search(r'name="codTrans" value="([^"]+)"', r.text).group(1)
        with SessionLocal() as db:
            reg = db.query(EventRegistration).filter_by(payment_reference=ref).one()
            return reg.id, ref, f"/eventi/{self.slug}/pass/{reg.pass_token}"

    def state(self, reg_id: int) -> tuple[str, int, int]:
        with SessionLocal() as db:
            reg = db.get(EventRegistration, reg_id)
            rows = db.query(RegistrationPayment).filter_by(registration_id=reg_id, status="confermato").count()
            return reg.payment_status, reg.paid_amount_cents or 0, rows

    def test_return_and_notification_count_once(self) -> None:
        reg_id, ref, page = self.register("Uno")
        self.assertEqual(self.state(reg_id), ("pending", 0, 0))
        params = nexi_params(ref, 2200)
        self.client.post("/nexi/notifica", data=params)
        self.client.get("/nexi/success", params={**params, "ref": ref}, follow_redirects=False)
        self.client.post("/nexi/notifica", data=params)
        self.assertEqual(self.state(reg_id), ("paid", 2200, 1))
        self.assertEqual(self.mail.call_count, 1)
        self.assertIn("Pagamento a posto", self.client.get(page).text)

    def test_forged_result_is_ignored(self) -> None:
        reg_id, ref, _ = self.register("Falso")
        self.client.post("/nexi/notifica", data={**nexi_params(ref, 2200), "mac": "0" * 40})
        self.client.get("/nexi/success", params={"ref": ref, "esito": "OK", "codTrans": ref}, follow_redirects=False)
        self.assertEqual(self.state(reg_id), ("pending", 0, 0))

    def test_failed_then_retry_from_personal_page(self) -> None:
        reg_id, ref, page = self.register("Due")
        self.client.post("/nexi/notifica", data=nexi_params(ref, 2200, esito="KO"))
        self.assertEqual(self.state(reg_id)[0], "failed")
        self.assertIn("con carta", self.client.get(f"{page}/paga").text)
        retry = self.client.post(f"{page}/carta")
        new_ref = re.search(r'name="codTrans" value="([^"]+)"', retry.text).group(1)
        self.assertNotEqual(new_ref, ref)
        self.client.post("/nexi/notifica", data=nexi_params(new_ref, 2200))
        self.assertEqual(self.state(reg_id), ("paid", 2200, 1))
        # la notifica KO del primo tentativo, arrivata tardi, non toglie il pagamento
        self.client.post("/nexi/notifica", data=nexi_params(ref, 2200, esito="KO"))
        self.assertEqual(self.state(reg_id), ("paid", 2200, 1))
        again = self.client.post(f"{page}/carta", follow_redirects=False)
        self.assertEqual(again.status_code, 303)  # già pagato: niente secondo pagamento


class PassTests(GiornataBase):
    def test_pass_page_and_404(self) -> None:
        email = f"pass-{uuid4().hex[:6]}@example.test"
        self.register({"email": email, f"opt_{self.percorso_id}": str(self.corto_id)})
        reg = self.registration(email)
        response = self.client.get(f"/eventi/{self.slug}/pass/{reg.pass_token}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("<svg", response.text)
        self.assertIn("Mostra questo QR", response.text)
        self.assertIn("Corto", response.text)
        self.assertIn("noindex", response.headers.get("x-robots-tag", ""))
        self.assertEqual(self.client.get(f"/eventi/{self.slug}/pass/token-sbagliato-0123456789").status_code, 404)
        self.assertEqual(self.client.get(f"/eventi/altro-evento/pass/{reg.pass_token}").status_code, 404)

    def test_pass_shows_station_mark(self) -> None:
        email = f"mark-{uuid4().hex[:6]}@example.test"
        self.register({"email": email, f"opt_{self.percorso_id}": str(self.corto_id)})
        reg = self.registration(email)
        with SessionLocal() as db:
            station = db.query(EventStation).filter_by(event_id=self.event_id).first()
            db.add(StationMark(station_id=station.id, registration_id=reg.id, quantity=1))
            db.commit()
        page = self.client.get(f"/eventi/{self.slug}/pass/{reg.pass_token}")
        self.assertIn("Pacco gara", page.text)
        self.assertIn("consegnato", page.text)


class FoodTests(GiornataBase):
    def test_closed_then_open(self) -> None:
        self.set_food(False)
        closed = self.client.get(f"/eventi/{self.slug}/cibo")
        self.assertEqual(closed.status_code, 200)
        self.assertIn("chiusi", closed.text)
        self.assertNotIn("Panino", closed.text)
        self.assertNotIn("Ordina online", self.client.get(f"/eventi/{self.slug}").text)
        self.set_food(True)
        try:
            page = self.client.get(f"/eventi/{self.slug}/cibo")
            self.assertEqual(page.status_code, 200)
            self.assertIn("Panino", page.text)
            self.assertIn("Birra", page.text)
            self.assertNotIn("Caffè", page.text)  # solo cassa
            self.assertIn("Ritiro allo stand A", page.text)
            self.assertIn("/cibo", self.client.get(f"/eventi/{self.slug}").text)
        finally:
            self.set_food(False)

    def test_checkout_closed_is_refused(self) -> None:
        self.set_food(False)
        response = self.checkout({self.birra_id: 1})
        self.assertEqual(response.status_code, 200)
        self.assertIn("chiusi", response.text)

    def test_checkout_uses_db_prices(self) -> None:
        self.set_food(True)
        try:
            response = self.checkout({self.panino_id: 2, self.birra_id: 1}, **{f"price_{self.panino_id}": "1", "total": "1"})
            self.assertEqual(response.status_code, 200, response.text[:500])
            order = self.last_order()
            self.assertEqual(order.total_cents, 2 * 500 + 300)
            self.assertEqual(order.status, "pending")
            self.assertTrue(order.reference.startswith("EVO"))
            self.assertEqual(order.channel, "online")
            self.assertIn(f'name="importo" value="{order.total_cents}"', response.text)
            self.assertIn(f'name="codTrans" value="{order.reference}"', response.text)
            self.assertIn('name="urlpost"', response.text)
            self.assertIn(f"ref={order.reference}", response.text)
        finally:
            self.set_food(False)

    def test_checkout_validation(self) -> None:
        self.set_food(True)
        try:
            self.assertEqual(self.checkout({self.birra_id: 1}, email="non-una-email").status_code, 400)
            self.assertEqual(self.checkout({}).status_code, 400)
            solo_cassa = self.checkout({self.cassa_id: 1})
            self.assertEqual(solo_cassa.status_code, 400)
            troppi = self.checkout({self.panino_id: 99})
            self.assertEqual(troppi.status_code, 400)
        finally:
            self.set_food(False)

    def test_pass_links_order_to_registration(self) -> None:
        email = f"cibo-{uuid4().hex[:6]}@example.test"
        self.register({"email": email, f"opt_{self.percorso_id}": str(self.corto_id)})
        reg = self.registration(email)
        self.set_food(True)
        try:
            page = self.client.get(f"/eventi/{self.slug}/cibo", params={"pass": reg.pass_token})
            self.assertIn(email, page.text)
            self.checkout({self.birra_id: 1}, **{"pass": reg.pass_token})
            self.assertEqual(self.last_order().registration_id, reg.id)
        finally:
            self.set_food(False)


class OrderPaymentTests(GiornataBase):
    def setUp(self) -> None:
        super().setUp()
        self.set_food(True)
        self.addCleanup(self.set_food, False)
        self.checkout({self.panino_id: 1, self.birra_id: 2})
        self.order = self.last_order()
        self.url = f"/eventi/{self.slug}/ordine/{self.order.token}"

    def test_order_page_and_status_json(self) -> None:
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertIn(self.order.short_code, page.text)
        self.assertNotIn("<svg", page.text)  # QR solo a ordine pagato
        data = self.client.get(self.url + "/stato").json()
        self.assertEqual(data["status"], "pending")
        self.assertFalse(data["paid"])
        self.assertEqual(self.client.get(f"/eventi/{self.slug}/ordine/token-sbagliato-0123456789").status_code, 404)

    def test_success_without_mac_does_not_mark_paid(self) -> None:
        ref = self.order.reference
        response = self.client.get("/nexi/success", params={"ref": ref}, follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertIn("verifica=1", response.headers["location"])
        self.assertEqual(self.order_status(self.order.id), "pending")
        # MAC falso e parametri manomessi
        fake = {**nexi_params(ref, self.order.total_cents), "mac": "0" * 40, "ref": ref}
        self.client.get("/nexi/success", params=fake, follow_redirects=False)
        self.assertEqual(self.order_status(self.order.id), "pending")
        tampered = {**nexi_params(ref, 1), "ref": ref}  # MAC valido ma importo diverso dall'ordine
        self.client.get("/nexi/success", params=tampered, follow_redirects=False)
        self.assertEqual(self.order_status(self.order.id), "pending")
        ko = {**nexi_params(ref, self.order.total_cents, esito="KO"), "ref": ref}
        self.client.get("/nexi/success", params=ko, follow_redirects=False)
        self.assertEqual(self.order_status(self.order.id), "pending")

    def test_success_with_valid_mac_marks_paid_and_shows_qr(self) -> None:
        ref = self.order.reference
        params = {**nexi_params(ref, self.order.total_cents), "ref": ref}
        with mock.patch.object(main, "_smtp_send_transactional", return_value=True) as sent:
            response = self.client.get("/nexi/success", params=params, follow_redirects=False)
            self.assertEqual(response.status_code, 303)
            self.assertEqual(response.headers["location"], f"/eventi/{self.slug}/ordine/{self.order.token}")
            self.client.get("/nexi/success", params=params, follow_redirects=False)  # ripetuto
            self.assertEqual(sent.call_count, 1)
            self.assertIn(self.order.token, sent.call_args.args[2])
        self.assertEqual(self.order_status(self.order.id), "paid")
        page = self.client.get(self.url)
        self.assertIn("<svg", page.text)
        self.assertTrue(self.client.get(self.url + "/stato").json()["paid"])

    def test_notification_valid_marks_paid_idempotent(self) -> None:
        ref = self.order.reference
        with mock.patch.object(main, "_smtp_send_transactional", return_value=True) as sent:
            for _ in range(2):
                response = self.client.post("/nexi/notifica", data=nexi_params(ref, self.order.total_cents))
                self.assertEqual(response.status_code, 200)
            self.assertEqual(sent.call_count, 1)
        self.assertEqual(self.order_status(self.order.id), "paid")

    def test_notification_wrong_amount_or_mac_rejected(self) -> None:
        ref = self.order.reference
        self.client.post("/nexi/notifica", data=nexi_params(ref, 1))
        self.assertEqual(self.order_status(self.order.id), "pending")
        self.client.post("/nexi/notifica", data={**nexi_params(ref, self.order.total_cents), "mac": "f" * 40})
        self.assertEqual(self.order_status(self.order.id), "pending")

    def test_notification_ko_marks_failed_and_retry_new_reference(self) -> None:
        ref = self.order.reference
        self.client.post("/nexi/notifica", data=nexi_params(ref, self.order.total_cents, esito="KO"))
        self.assertEqual(self.order_status(self.order.id), "failed")
        page = self.client.get(self.url)
        self.assertIn("Riprova il pagamento", page.text)
        retry = self.client.get(self.url + "/paga")
        self.assertEqual(retry.status_code, 200)
        new = self.last_order()
        self.assertEqual(new.status, "pending")
        self.assertNotEqual(new.reference, ref)
        self.assertIn(f'name="codTrans" value="{new.reference}"', retry.text)


if __name__ == "__main__":
    unittest.main()
