"""Test di base sulle pagine pubbliche del sito (home, associazione, calendario, galleria)."""

from __future__ import annotations

import os

import _no_real_email  # noqa: F401,E402  (prima di app.*)
import unittest

os.environ.setdefault("NEXI_ENDPOINT", "https://example.test/nexi")
os.environ.setdefault("NEXI_SUCCESS_URL", "https://example.test/success")
os.environ.setdefault("NEXI_FAILURE_URL", "https://example.test/failure")
os.environ.setdefault("SESSION_SECRET", "test-public-secret")
os.environ.setdefault("M4G_SITE_PASSWORD", "test-m4g-password")

from fastapi.testclient import TestClient  # noqa: E402

from app import site_media  # noqa: E402
from app.main import app  # noqa: E402


class PublicSiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._client = TestClient(app)
        cls.client = cls._client.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._client.__exit__(None, None, None)

    def test_home(self) -> None:
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        html = response.text
        self.assertIn("Dal nostro Instagram", html)
        self.assertIn(site_media.INSTAGRAM_PROFILE_URL, html)
        self.assertIn("Move for Gaza", html)
        self.assertIn('href="/area-tesserati#wattlab"', html)
        self.assertIn('class="nav-toggle"', html)
        self.assertIn('property="og:image"', html)
        self.assertIn('loading="lazy"', html)

    def test_associazione(self) -> None:
        response = self.client.get("/associazione")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Statuto", response.text)

    def test_calendario(self) -> None:
        response = self.client.get("/calendario")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Calendario eventi", response.text)

    def test_galleria_mostra_foto_locali(self) -> None:
        response = self.client.get("/galleria")
        self.assertEqual(response.status_code, 200)
        self.assertIn('href="/galleria"', response.text)
        # senza Drive configurato compaiono le immagini locali
        self.assertIn(site_media.M4G_2025_IMAGES[0].src, response.text)
        self.assertIn(site_media.INSTAGRAM_IMAGES[0].src, response.text)

    def test_immagini_locali_esistono(self) -> None:
        static = os.path.join(os.path.dirname(__file__), "..", "app", "static")
        images = site_media.M4G_2025_IMAGES + site_media.INSTAGRAM_IMAGES + [site_media.HERO_IMAGE]
        for image in images:
            for path in filter(None, (image.src, image.full)):
                self.assertTrue(os.path.isfile(os.path.join(static, path)), path)


if __name__ == "__main__":
    unittest.main()
