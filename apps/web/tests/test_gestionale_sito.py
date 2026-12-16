"""Gestionale: editor del sito pubblico (home, pagine, menu/contatti, tesseramento)."""
from __future__ import annotations

import tempfile
from pathlib import Path
from unittest import mock

from gestionale_helpers import GestionaleTestCase  # noqa: E402
from test_content import _jpeg_bytes  # noqa: E402

from app import content, site_content  # noqa: E402
from app.gestionale.models import Organization  # noqa: E402
from app.gestionale.models_sito import SitePage, SiteSetting  # noqa: E402
from app.gestionale.tenancy import invalidate_host_cache  # noqa: E402
from app.database import SessionLocal  # noqa: E402


class SitoTests(GestionaleTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.host = f"prova-{cls.tag}.example.test"
        with SessionLocal() as db:
            db.get(Organization, cls.org_id).hostnames = cls.host
            db.commit()
        invalidate_host_cache()

    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        invalidate_host_cache()
        site_content.invalidate()

    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(content, "MEDIA_DIR", Path(self._tmp.name))
        self._patch.start()
        site_content.invalidate()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()
        super().tearDown()

    def public(self, path: str):  # type: ignore[no-untyped-def]
        """Sito pubblico della società di prova (dal suo dominio)."""
        return self.client.get(path, headers={"host": self.host})

    # --- home ----------------------------------------------------------------
    def test_home_testi_avviso_e_foto(self) -> None:
        self.login("segreteria")
        self.assertOk(self.client.get("/gestionale/sito"), "Apertura della home")
        response = self.post(
            "/gestionale/sito",
            data={
                "hero_quote": "Pedalare <insieme>",
                "hero_cta1_label": "Unisciti",
                "hero_cta1_url": "/tesseramento",
                "hero_cta2_label": "",
                "hero_cta2_url": "",
                "notice_active": "1",
                "notice_text": "Assemblea il 3 marzo",
                "notice_url": "https://example.test/assemblea",
                "home_show_calendar": "1",
                "home_calendar_title": "Prossime uscite",
            },
            files=[("hero_image", ("h.jpg", _jpeg_bytes((600, 300)), "image/jpeg"))],
        )
        self.assertRedirect(response, "/gestionale/sito")
        home = self.public("/")
        self.assertOk(home, "Pedalare &lt;insieme&gt;")
        self.assertIn("Unisciti", home.text)
        self.assertIn("Assemblea il 3 marzo", home.text)
        self.assertIn("Prossime uscite", home.text)
        self.assertNotIn("Calendario eventi", home.text)  # secondo pulsante svuotato
        self.assertRegex(home.text, r'src="/media/[0-9a-f]{32}\.jpg"')
        # il sito di Amaro (società 1) non cambia
        self.assertNotIn("Assemblea il 3 marzo", self.client.get("/").text)

    def test_link_pericolosi_rifiutati(self) -> None:
        self.login("segreteria")
        response = self.post(
            "/gestionale/sito",
            data={"hero_cta1_label": "X", "hero_cta1_url": "javascript:alert(1)"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("inizia con /", response.text)
        with self.db() as db:
            self.assertEqual(db.query(SiteSetting).filter(SiteSetting.key == "hero_cta1_url").count(), 0)

    def test_permessi(self) -> None:
        self.login("tesoreria")
        self.assertEqual(self.client.get("/gestionale/sito").status_code, 403)
        self.assertEqual(self.post("/gestionale/sito", data={}).status_code, 403)
        self.assertEqual(self.client.get("/gestionale/sito/pagine").status_code, 403)

    # --- pagine --------------------------------------------------------------
    def test_pagina_libera_ciclo_completo(self) -> None:
        self.login("segreteria")
        response = self.post(
            "/gestionale/sito/pagine/nuova",
            data={
                "title": "Regolamento",
                "body_html": '<p>Casco <strong>obbligatorio</strong></p><script>alert(1)</script>',
                "is_published": "1",
                "show_in_nav": "1",
                "show_in_footer": "1",
            },
        )
        self.assertRedirect(response, "/gestionale/sito/pagine/")
        with self.db() as db:
            page = db.query(SitePage).filter(SitePage.slug == "regolamento").one()
            self.assertNotIn("<script", page.body_html)
            page_id = page.id
        public = self.public("/pagine/regolamento")
        self.assertOk(public, "Casco <strong>obbligatorio</strong>")
        self.assertIn('href="/pagine/regolamento"', self.public("/").text)  # nel menu
        self.assertIn("/pagine/regolamento", self.public("/sitemap.xml").text)
        # un'altra società non la vede
        self.assertEqual(self.client.get("/pagine/regolamento").status_code, 404)

        # bozza: sparisce dal sito, resta l'anteprima
        response = self.post(
            f"/gestionale/sito/pagine/{page_id}",
            data={"title": "Regolamento", "body_html": "<p>Bozza</p>"},
        )
        self.assertRedirect(response)
        self.assertEqual(self.public("/pagine/regolamento").status_code, 404)
        self.assertNotIn("/pagine/regolamento", self.public("/").text)
        self.assertOk(self.client.get(f"/gestionale/sito/pagine/{page_id}/anteprima"), "Bozza")

        self.assertRedirect(self.post(f"/gestionale/sito/pagine/{page_id}/elimina"))
        with self.db() as db:
            self.assertEqual(db.query(SitePage).filter(SitePage.slug == "regolamento").count(), 0)

    def test_pagina_associazione(self) -> None:
        self.assertOk(self.public("/associazione"), "Associazione")
        self.login("segreteria")
        self.assertOk(self.client.get("/gestionale/sito/pagine/sistema/associazione"), "testo predefinito")
        response = self.post(
            "/gestionale/sito/pagine/sistema/associazione",
            data={"title": "Chi siamo", "body_html": "<p>Siamo in tanti</p>", "is_published": "1"},
        )
        self.assertRedirect(response, "/gestionale/sito/pagine/sistema/associazione")
        self.assertOk(self.public("/associazione"), "Siamo in tanti")
        self.assertIn("Chi siamo", self.public("/associazione").text)
        # slug riservato: una pagina libera non può prenderlo
        self.post("/gestionale/sito/pagine/nuova", data={"title": "Associazione", "body_html": "<p>x</p>", "is_published": "1"})
        with self.db() as db:
            slugs = sorted(p.slug for p in db.query(SitePage).all())
            self.assertEqual(slugs, ["associazione", "associazione-2"])

    def test_associazione_amaro_predefinita(self) -> None:
        with SessionLocal() as db:
            if db.query(SitePage).filter(SitePage.organization_id == 1, SitePage.slug == "associazione").count():
                self.skipTest("Amaro ha già personalizzato la pagina")
        self.assertOk(self.client.get("/associazione"), "Statuto")

    # --- menu e contatti -----------------------------------------------------
    def test_menu_contatti_social(self) -> None:
        self.login("segreteria")
        self.assertOk(self.client.get("/gestionale/sito/contatti"), "Voci del menu")
        response = self.post(
            "/gestionale/sito/contatti",
            data={
                "site_name": "Pedale Prova",
                "seo_description": "Ciclismo per tutti",
                "contact_email": "info@example.test",
                "social_instagram": "https://instagram.com/pedaleprova",
                "nav_show_calendario": "1",
                "nav_show_tesseramento": "1",
            },
        )
        self.assertRedirect(response, "/gestionale/sito/contatti")
        home = self.public("/").text
        self.assertIn("<title>Pedale Prova</title>", home)
        self.assertIn('content="Ciclismo per tutti"', home)
        self.assertIn("mailto:info@example.test", home)
        self.assertIn("https://instagram.com/pedaleprova", home)
        self.assertNotIn('href="/blog"', home)
        self.assertIn('href="/calendario"', home)
        bad = self.post("/gestionale/sito/contatti", data={"social_facebook": "javascript:1"})
        self.assertEqual(bad.status_code, 400)

    # --- tesseramento --------------------------------------------------------
    def test_quote_e_chiusura(self) -> None:
        self.assertOk(self.public("/tesseramento"), "50 &euro;")
        self.login("segreteria")
        # la segreteria cambia i testi ma non le quote
        self.post(
            "/gestionale/sito/tesseramento",
            data={"membership_open": "1", "membership_intro": "Benvenuti!", "fee_0": "99", "fee_1": "99", "fee_2": "99"},
        )
        page = self.public("/tesseramento").text
        self.assertIn("Benvenuti!", page)
        self.assertNotIn("99 &euro;", page)

        self.login("admin")
        bad = self.post("/gestionale/sito/tesseramento", data={"membership_open": "1", "fee_0": "0", "fee_1": "60", "fee_2": "15"})
        self.assertEqual(bad.status_code, 400)
        ok = self.post("/gestionale/sito/tesseramento", data={"membership_open": "1", "fee_0": "55", "fee_1": "65", "fee_2": "20"})
        self.assertRedirect(ok)
        self.assertIn("55 &euro;", self.public("/tesseramento").text)
        self.assertEqual(site_content.get_site(self.org_id).fees["Solo ciclismo"], 55)
        self.assertEqual(site_content.get_site(1).fees["Solo ciclismo"] > 0, True)

        # chiuso: niente modulo e niente pagamento
        self.post("/gestionale/sito/tesseramento", data={"membership_closed_text": "Riapriamo a gennaio", "fee_0": "55", "fee_1": "65", "fee_2": "20"})
        closed = self.public("/tesseramento").text
        self.assertIn("Riapriamo a gennaio", closed)
        self.assertNotIn('action="/tesseramento/pagamento"', closed)
        response = self.client.post(
            "/tesseramento/pagamento",
            data={"sport_type": "Solo ciclismo", "email": "x@example.test"},
            headers={"host": self.host},
        )
        self.assertEqual(response.status_code, 400)

    def test_robots(self) -> None:
        self.assertOk(self.client.get("/robots.txt"), "Disallow: /gestionale")

    def test_privacy_predefinita_e_modificabile(self) -> None:
        page = self.public("/privacy")
        self.assertOk(page, "titolare del trattamento")
        self.assertIn(f"Società Prova {self.tag} ASD", page.text)
        self.assertIn('href="/privacy"', self.public("/").text)
        self.login("segreteria")
        self.assertOk(self.client.get("/gestionale/sito/pagine"), "Informativa privacy")
        self.assertRedirect(self.post(
            "/gestionale/sito/pagine/sistema/privacy",
            data={"title": "Privacy", "body_html": "<p>Testo del nostro legale</p>", "is_published": "1"},
        ))
        self.assertOk(self.public("/privacy"), "Testo del nostro legale")
