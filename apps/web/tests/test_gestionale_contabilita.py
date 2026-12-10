"""Gestionale: contabilità (prima nota, import, rendiconto, ricevute)."""
from __future__ import annotations

import io
import unittest
from datetime import date, datetime, timezone

from gestionale_helpers import GestionaleTestCase

from app.database import SessionLocal  # noqa: E402
from app.gestionale import contabilita as svc  # noqa: E402
from app.gestionale.models_contabilita import AccountingCategory, LedgerAccount, LedgerEntry  # noqa: E402
from app.gestionale.tenancy import scoped_session  # noqa: E402
from app.models import Event, EventRegistration, Member, MembershipPayment  # noqa: E402

YEAR = date.today().year


class ContabilitaBase(GestionaleTestCase):
    def setUp(self) -> None:
        super().setUp()
        with self.db() as db:  # ogni test parte pulito (la società di prova è per classe)
            for model in (LedgerEntry, EventRegistration, MembershipPayment, Event, Member):
                db.query(model).delete()
            db.commit()

    def ids(self) -> dict:
        with self.db() as db:
            svc.ensure_defaults(db)
            cats = {c.name: c.id for c in db.query(AccountingCategory)}
            accs = {a.name: a.id for a in db.query(LedgerAccount)}
        return {"cat": cats, "acc": accs}

    def entry_data(self, **extra) -> dict:  # type: ignore[no-untyped-def]
        ids = self.ids()
        data = {
            "kind": "entrata",
            "date": f"{YEAR}-03-10",
            "amount": "1.234,50",
            "category_id": ids["cat"]["Contributi pubblici"],
            "account_id": ids["acc"]["Banca"],
            "description": "Contributo comunale",
            "counterparty": "Comune",
            "payment_method": "bonifico",
        }
        data.update(extra)
        return data

    def add_entry(self, **kw) -> int:  # type: ignore[no-untyped-def]
        self.login("tesoreria")
        r = self.post("/gestionale/contabilita/nuovo", self.entry_data(**kw))
        self.assertRedirect(r, "/gestionale/contabilita")
        with self.db() as db:
            return db.query(LedgerEntry).order_by(LedgerEntry.id.desc()).first().id


class MovimentiTests(ContabilitaBase):
    def test_defaults_once(self) -> None:
        self.ids()
        self.ids()
        with self.db() as db:
            self.assertEqual(db.query(LedgerAccount).count(), 3)
            n = db.query(AccountingCategory).count()
            svc.ensure_defaults(db)
            self.assertEqual(db.query(AccountingCategory).count(), n)
            self.assertEqual(db.query(AccountingCategory).filter_by(system_key="quote_associative").count(), 1)

    def test_crea_modifica_elimina(self) -> None:
        eid = self.add_entry()
        with self.db() as db:
            e = db.get(LedgerEntry, eid)
            self.assertEqual(e.amount_cents, 123450)
            self.assertEqual(e.source, "manuale")
        page = self.client.get(f"/gestionale/contabilita/{eid}")
        self.assertOk(page, "Contributo comunale")
        r = self.post(f"/gestionale/contabilita/{eid}", self.entry_data(amount="10", description="Nuovo"))
        self.assertRedirect(r)
        with self.db() as db:
            e = db.get(LedgerEntry, eid)
            self.assertEqual((e.amount_cents, e.description), (1000, "Nuovo"))
        r = self.post(f"/gestionale/contabilita/{eid}/elimina")
        self.assertRedirect(r)
        with self.db() as db:
            self.assertIsNone(db.get(LedgerEntry, eid))
        self.assertEqual(self.client.get(f"/gestionale/contabilita/{eid}").status_code, 404)

    def test_validazione(self) -> None:
        self.login("tesoreria")
        ids = self.ids()
        for bad in (
            {"amount": "0"},
            {"amount": "-5"},
            {"amount": "abc"},
            {"kind": "uscita"},  # categoria di entrata
            {"date": "boh"},
            {"category_id": "99999999"},
        ):
            r = self.post("/gestionale/contabilita/nuovo", self.entry_data(**bad))
            self.assertEqual(r.status_code, 400, bad)
        r = self.post("/gestionale/contabilita/nuovo", self.entry_data(
            kind="uscita", category_id=ids["cat"]["Assicurazioni"], amount="50"))
        self.assertRedirect(r)

    def test_prima_nota_filtri_totali_saldi(self) -> None:
        ids = self.ids()
        self.login("tesoreria")
        self.post("/gestionale/contabilita/nuovo", self.entry_data(amount="1.000,00", description="Entrata uno"))
        self.post("/gestionale/contabilita/nuovo", self.entry_data(
            kind="uscita", category_id=ids["cat"]["Assicurazioni"], amount="250,00",
            description="Polizza", account_id=ids["acc"]["Cassa"], date=f"{YEAR}-05-02"))
        page = self.client.get(f"/gestionale/contabilita?anno={YEAR}")
        self.assertOk(page, "Entrata uno")
        self.assertIn("Polizza", page.text)
        page = self.client.get(f"/gestionale/contabilita?anno={YEAR}&tipo=uscita")
        self.assertNotIn("Entrata uno", page.text)
        self.assertIn("Polizza", page.text)
        page = self.client.get(f"/gestionale/contabilita?anno={YEAR}&mese=3")
        self.assertNotIn("Polizza", page.text)
        page = self.client.get(f"/gestionale/contabilita?q=polizza&anno=tutti")
        self.assertIn("Polizza", page.text)
        with self.db() as db:
            self.assertEqual(svc.totals(svc.entries_query(db, svc.Filters(year=YEAR)))["balance_cents"], 75000)
            cassa = db.get(LedgerAccount, ids["acc"]["Cassa"])
            cassa.opening_balance_cents = 10000
            db.commit()
            balances = {a.name: b for a, b in svc.account_balances(db)}
            self.assertEqual(balances["Cassa"], 10000 - 25000)
            self.assertEqual(balances["Banca"], 100000)
            cassa.opening_balance_cents = 0
            db.commit()

    def test_export_csv(self) -> None:
        self.add_entry(description="Da esportare")
        r = self.client.get(f"/gestionale/contabilita/export.csv?anno={YEAR}")
        self.assertOk(r, "Da esportare")
        self.assertIn("text/csv", r.headers["content-type"])
        self.assertIn("1234,50", r.text)

    def test_impostazioni(self) -> None:
        self.login("tesoreria")
        ids = self.ids()
        self.assertOk(self.client.get("/gestionale/contabilita/impostazioni"), "Conti e categorie")
        self.post("/gestionale/contabilita/impostazioni/conto", {"name": "Conto Etico", "kind": "banca", "opening": "500,00"})
        self.post("/gestionale/contabilita/impostazioni/categoria", {"name": "Cene sociali", "kind": "uscita", "section": "B"})
        with self.db() as db:
            acc = db.query(LedgerAccount).filter_by(name="Conto Etico").one()
            self.assertEqual(acc.opening_balance_cents, 50000)
            cat = db.query(AccountingCategory).filter_by(name="Cene sociali").one()
            self.assertEqual(cat.section, "B")
            acc_id, cat_id = acc.id, cat.id
        # voce usata: non si elimina
        self.add_entry(account_id=ids["acc"]["Banca"])
        self.post(f"/gestionale/contabilita/impostazioni/conto/{ids['acc']['Banca']}/elimina")
        self.post(f"/gestionale/contabilita/impostazioni/categoria/{ids['cat']['Contributi pubblici']}/elimina")
        with self.db() as db:
            self.assertIsNotNone(db.get(LedgerAccount, ids["acc"]["Banca"]))
            self.assertIsNotNone(db.get(AccountingCategory, ids["cat"]["Contributi pubblici"]))
        self.post(f"/gestionale/contabilita/impostazioni/conto/{acc_id}/elimina")
        self.post(f"/gestionale/contabilita/impostazioni/categoria/{cat_id}/elimina")
        with self.db() as db:
            self.assertIsNone(db.get(LedgerAccount, acc_id))
            self.assertIsNone(db.get(AccountingCategory, cat_id))


class SyncImportTests(ContabilitaBase):
    def test_sync_idempotente(self) -> None:
        with self.db() as db:
            event = Event(title="Gara Prova", slug=f"gara-{self.tag}", date=date(YEAR, 6, 1))
            member = Member(name="Ada Prova", first_name="Ada", last_name="Prova",
                            email="ada@example.test", membership_type="socio")
            db.add_all([event, member])
            db.flush()
            db.add_all([
                MembershipPayment(reference=f"P1-{self.tag}", email="ada@example.test", sport_type="Ciclismo",
                                  amount_cents=2500, status="paid", member_id=member.id,
                                  paid_at=datetime(YEAR, 2, 3, 10, tzinfo=timezone.utc)),
                MembershipPayment(reference=f"P2-{self.tag}", email="x@example.test", sport_type="Ciclismo",
                                  amount_cents=2500, status="pending"),
                EventRegistration(event_id=event.id, first_name="Luca", last_name="Rossi",
                                  payment_status="paid", total_amount_cents=1500),
                EventRegistration(event_id=event.id, first_name="Anna", last_name="Neri",
                                  payment_status="pending", total_amount_cents=1500),
            ])
            db.commit()
        self.login("tesoreria")
        self.assertRedirect(self.post("/gestionale/contabilita/sincronizza"))
        with self.db() as db:
            entries = db.query(LedgerEntry).filter(LedgerEntry.source != "manuale").all()
            self.assertEqual(len(entries), 2)
            quota = next(e for e in entries if e.source == "tesseramento_online")
            self.assertEqual((quota.amount_cents, quota.counterparty, quota.date), (2500, "Ada Prova", date(YEAR, 2, 3)))
            self.assertEqual(quota.description, "Quota associativa – Ciclismo")
            iscr = next(e for e in entries if e.source == "evento_online")
            self.assertEqual(iscr.description, "Iscrizione Gara Prova – Luca Rossi")
            self.assertEqual(iscr.amount_cents, 1500)
        self.post("/gestionale/contabilita/sincronizza")
        with self.db() as db:
            self.assertEqual(db.query(LedgerEntry).filter(LedgerEntry.source != "manuale").count(), 2)

    def test_import_csv(self) -> None:
        self.login("tesoreria")
        ids = self.ids()
        csv_text = (
            "Data;Descrizione;Importo\n"
            "05/04/2026;Bonifico socio;100,00\n"
            "06/04/2026;Canone conto;-12,50\n"
            "xx/04/2026;Riga rotta;5,00\n"
        )
        files = {"file": ("estratto.csv", io.BytesIO(csv_text.encode("utf-8")), "text/csv")}
        r = self.post("/gestionale/contabilita/importa", files=files)
        self.assertOk(r, "Bonifico socio")
        self.assertIn("Riga 4", r.text)
        token = r.text.split('name="token" value="')[1].split('"')[0]
        r = self.post("/gestionale/contabilita/importa/conferma", {"token": token, "account_id": ids["acc"]["Banca"]})
        self.assertRedirect(r)
        with self.db() as db:
            rows = db.query(LedgerEntry).filter_by(source="import_csv").order_by(LedgerEntry.date).all()
            self.assertEqual([(e.kind, e.amount_cents) for e in rows], [("entrata", 10000), ("uscita", 1250)])
            self.assertTrue(all(e.category.system_key == "da_classificare" for e in rows))
        # stesso file di nuovo: nessun doppione
        files = {"file": ("estratto.csv", io.BytesIO(csv_text.encode("utf-8")), "text/csv")}
        r = self.post("/gestionale/contabilita/importa", files=files)
        self.assertIn("già presente", r.text)
        token = r.text.split('name="token" value="')[1].split('"')[0]
        self.post("/gestionale/contabilita/importa/conferma", {"token": token, "account_id": ids["acc"]["Banca"]})
        with self.db() as db:
            self.assertEqual(db.query(LedgerEntry).filter_by(source="import_csv").count(), 2)
        # token inventato / altra società
        r = self.post("/gestionale/contabilita/importa/conferma", {"token": "../../x", "account_id": ids["acc"]["Banca"]})
        self.assertRedirect(r, "/gestionale/contabilita/importa")
        page = self.client.get("/gestionale/contabilita?anno=tutti&da_classificare=1")
        self.assertIn("Canone conto", page.text)

    def test_import_entrate_uscite_separate(self) -> None:
        rows, errors = svc.parse_statement([
            {"data": "01/02/2026", "causale": "A", "avere": "10,00", "dare": ""},
            {"data": "02/02/2026", "causale": "B", "avere": "", "dare": "4,00"},
            {"data": "", "causale": "C", "avere": "1"},
        ])
        self.assertEqual([r["amount_cents"] for r in rows], [1000, -400])
        self.assertEqual(len(errors), 1)


class RendicontoTests(ContabilitaBase):
    def test_rendiconto_sezioni(self) -> None:
        ids = self.ids()
        with self.db() as db:
            def add(kind, cat, cents, d, acc="Banca"):
                db.add(LedgerEntry(date=d, kind=kind, amount_cents=cents, category_id=ids["cat"][cat],
                                   account_id=ids["acc"][acc], source="manuale"))
            add("entrata", "Quote associative", 100000, date(YEAR, 1, 10))
            add("entrata", "Sponsorizzazioni", 30000, date(YEAR, 2, 10))
            add("uscita", "Assicurazioni", 20000, date(YEAR, 3, 10))
            add("uscita", "Affitti e utenze", 5000, date(YEAR, 3, 11), "Cassa")
            add("entrata", "Quote associative", 40000, date(YEAR - 1, 5, 1))
            db.commit()
            r = svc.build_rendiconto(db, YEAR)
            sec = {s.letter: s for s in r["sections"]}
            self.assertEqual((sec["A"].income_cents, sec["A"].expense_cents, sec["A"].balance_cents), (100000, 20000, 80000))
            self.assertEqual(sec["B"].balance_cents, 30000)
            self.assertEqual(sec["E"].balance_cents, -5000)
            self.assertEqual(r["balance_cents"], 105000)
            self.assertTrue(r["has_prev"])
            self.assertEqual(r["prev_balance_cents"], 40000)
            cash = {a.name: (o, c) for a, o, c in r["cash"]}
            self.assertEqual(cash["Banca"], (40000, 150000))
            self.assertEqual(cash["Cassa"], (0, -5000))
        self.login("lettura")
        page = self.client.get(f"/gestionale/contabilita/rendiconto?anno={YEAR}")
        self.assertOk(page, "Rendiconto per cassa")
        self.assertIn(f"Società Prova {self.tag} ASD", page.text)
        csvr = self.client.get(f"/gestionale/contabilita/rendiconto.csv?anno={YEAR}")
        self.assertOk(csvr, "Avanzo")

    def test_dashboard_summary(self) -> None:
        ids = self.ids()
        with self.db() as db:
            db.add(LedgerEntry(date=date(YEAR, 1, 1), kind="entrata", amount_cents=900, category_id=ids["cat"]["Quote associative"], account_id=ids["acc"]["Banca"], source="manuale"))
            db.add(LedgerEntry(date=date(YEAR, 1, 2), kind="uscita", amount_cents=400, category_id=ids["cat"]["Assicurazioni"], account_id=ids["acc"]["Banca"], source="manuale"))
            db.commit()
            s = svc.dashboard_summary(db, YEAR)
            self.assertEqual((s["income_cents"], s["expense_cents"], s["balance_cents"]), (900, 400, 500))
        self.login("admin")
        self.assertOk(self.client.get("/gestionale/"), "Saldo")


class RicevutaPermessiTests(ContabilitaBase):
    def test_ricevuta_numerazione(self) -> None:
        e1 = self.add_entry(description="Prima")
        e2 = self.add_entry(description="Seconda", kind="entrata")
        r1 = self.client.get(f"/gestionale/contabilita/{e1}/ricevuta")
        self.assertOk(r1, f"Ricevuta n. 1/{YEAR}")
        r2 = self.client.get(f"/gestionale/contabilita/{e2}/ricevuta")
        self.assertOk(r2, f"Ricevuta n. 2/{YEAR}")
        r1b = self.client.get(f"/gestionale/contabilita/{e1}/ricevuta")
        self.assertIn(f"Ricevuta n. 1/{YEAR}", r1b.text)
        uscita = self.add_entry(kind="uscita", category_id=self.ids()["cat"]["Assicurazioni"])
        self.assertEqual(self.client.get(f"/gestionale/contabilita/{uscita}/ricevuta").status_code, 400)

    def test_ricevuta_quota_istituzionale(self) -> None:
        ids = self.ids()
        eid = self.add_entry(category_id=ids["cat"]["Quote associative"])
        self.assertOk(self.client.get(f"/gestionale/contabilita/{eid}/ricevuta"), "art. 4 DPR 633/72")

    def test_permessi(self) -> None:
        eid = self.add_entry()
        self.login("segreteria")
        for url in ("/gestionale/contabilita", "/gestionale/contabilita/rendiconto", f"/gestionale/contabilita/{eid}"):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.login("lettura")
        self.assertOk(self.client.get("/gestionale/contabilita"))
        self.assertOk(self.client.get(f"/gestionale/contabilita/{eid}"))
        self.assertEqual(self.client.get("/gestionale/contabilita/nuovo").status_code, 403)
        self.assertEqual(self.post("/gestionale/contabilita/nuovo", self.entry_data()).status_code, 403)
        self.assertEqual(self.post(f"/gestionale/contabilita/{eid}/elimina").status_code, 403)
        self.assertEqual(self.post("/gestionale/contabilita/sincronizza").status_code, 403)
        self.assertEqual(self.client.get("/gestionale/contabilita/importa").status_code, 403)

    def test_isolamento_societa(self) -> None:
        self.add_entry(description="Solo nostro")
        from app.gestionale.models import Organization

        with SessionLocal() as db:
            other = Organization(slug=f"test-altra-{self.tag}", name="Altra", legal_name="Altra ASD")
            db.add(other)
            db.commit()
            other_id = other.id
        try:
            with scoped_session(other_id) as db:
                svc.ensure_defaults(db)
                self.assertEqual(db.query(LedgerEntry).count(), 0)
                self.assertEqual(db.query(LedgerAccount).count(), 3)
                self.assertEqual(svc.dashboard_summary(db, YEAR)["income_cents"], 0)
        finally:
            from gestionale_helpers import purge_org

            purge_org(other_id)
        with self.db() as db:
            self.assertGreaterEqual(db.query(LedgerEntry).count(), 1)


if __name__ == "__main__":
    unittest.main()
