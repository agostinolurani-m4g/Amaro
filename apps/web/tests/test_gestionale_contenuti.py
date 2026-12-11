"""Gestionale: merch, riordino foto, permessi e isolamento dei contenuti del sito."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gestionale_helpers import GestionaleTestCase  # noqa: E402
from test_content import _jpeg_bytes  # noqa: E402

from app import content  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.models import MerchItem, Photo, PhotoAlbum  # noqa: E402


class _Media:
    def setUp(self) -> None:
        super().setUp()  # type: ignore[misc]
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(content, "MEDIA_DIR", Path(self._tmp.name))
        self._patch.start()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()
        super().tearDown()  # type: ignore[misc]


class MerchTests(_Media, GestionaleTestCase):
    def test_merch_crud_con_immagine(self) -> None:
        self.login("segreteria")
        self.assertOk(self.client.get("/gestionale/merch"), "Merch")
        response = self.post(
            "/gestionale/merch/nuovo",
            data={"name": "Maglia Amaro", "price": "35,50", "stock": "12", "description": "Cotone"},
            files=[("image", ("m.jpg", _jpeg_bytes((300, 200)), "image/jpeg"))],
        )
        self.assertRedirect(response, "/gestionale/merch")
        with self.db() as db:
            item = db.query(MerchItem).filter(MerchItem.name == "Maglia Amaro").one()
            self.assertEqual(item.slug, "maglia-amaro")
            self.assertEqual(item.price_cents, 3550)
            self.assertEqual(item.stock, 12)
            self.assertRegex(item.image_url, r"^/media/[0-9a-f]{32}\.jpg$")
            self.assertEqual(item.organization_id, self.org_id)
            item_id, image = item.id, item.image_url
            photo = db.query(Photo).filter(Photo.source == "merch").one()
            self.assertEqual(photo.url, image)
        self.assertOk(self.client.get("/gestionale/merch"), "35,50")
        self.assertOk(self.client.get(f"/gestionale/merch/{item_id}"), "Maglia Amaro")

        response = self.post(
            f"/gestionale/merch/{item_id}",
            data={"name": "Maglia Amaro", "price": "40", "stock": "3", "image_url": image},
        )
        self.assertRedirect(response, "/gestionale/merch")
        with self.db() as db:
            self.assertEqual(db.get(MerchItem, item_id).price_cents, 4000)

        # stesso nome: slug diverso
        self.post("/gestionale/merch/nuovo", data={"name": "Maglia Amaro", "price": "1"})
        with self.db() as db:
            slugs = {m.slug for m in db.query(MerchItem).all()}
        self.assertEqual(slugs, {"maglia-amaro", "maglia-amaro-2"})

        # errori
        bad = self.post("/gestionale/merch/nuovo", data={"name": "X", "price": "abc"})
        self.assertEqual(bad.status_code, 400)
        bad = self.post("/gestionale/merch/nuovo", data={"name": "", "price": "1"})
        self.assertEqual(bad.status_code, 400)

        response = self.post(f"/gestionale/merch/{item_id}/elimina")
        self.assertRedirect(response, "/gestionale/merch")
        with self.db() as db:
            self.assertIsNone(db.get(MerchItem, item_id))

    def test_merch_immagine_file_del_sito(self) -> None:
        """Articoli storici con immagine `img/...` (in /static): si vedono e si salvano."""
        self.login("segreteria")
        response = self.post(
            "/gestionale/merch/nuovo",
            data={"name": "Gilet", "price": "20", "image_url": "img/gilet-smanicato.jpg"},
        )
        self.assertRedirect(response, "/gestionale/merch")
        with self.db() as db:
            item = db.query(MerchItem).filter(MerchItem.name == "Gilet").one()
            item_id = item.id
            self.assertEqual(item.image_url, "img/gilet-smanicato.jpg")
        self.assertOk(self.client.get("/gestionale/merch"), 'src="/static/img/gilet-smanicato.jpg"')
        self.assertOk(self.client.get(f"/gestionale/merch/{item_id}"), 'src="/static/img/gilet-smanicato.jpg"')
        response = self.post(
            f"/gestionale/merch/{item_id}",
            data={"name": "Gilet", "price": "22", "image_url": "img/gilet-smanicato.jpg"},
        )
        self.assertRedirect(response, "/gestionale/merch")
        for bad in ("javascript:alert(1)", "../segreti.txt", "img/../../x", "data:image/png;base64,AAAA"):
            response = self.post(
                f"/gestionale/merch/{item_id}", data={"name": "Gilet", "price": "22", "image_url": bad}
            )
            self.assertEqual(response.status_code, 400, bad)


class RiordinoFotoTests(_Media, GestionaleTestCase):
    def test_sposta_su_e_giu(self) -> None:
        self.login("tecnico")
        with self.db() as db:
            album = PhotoAlbum(title="A", slug=f"a-{self.tag}")
            db.add(album)
            db.flush()
            ids = [
                content.create_photo(db, _jpeg_bytes((100, 80)), f"{i}.jpg", album.id).id
                for i in range(3)
            ]
            db.commit()
            album_id = album.id

        def order() -> list[int]:
            with self.db() as db:
                return [p.id for p in db.get(PhotoAlbum, album_id).photos]

        self.assertEqual(order(), ids)
        response = self.post(f"/gestionale/foto/{ids[2]}/sposta", data={"dir": "su"})
        self.assertRedirect(response, f"/gestionale/foto?album={album_id}")
        self.assertEqual(order(), [ids[0], ids[2], ids[1]])
        self.post(f"/gestionale/foto/{ids[0]}/sposta", data={"dir": "giu"})
        self.assertEqual(order(), [ids[2], ids[0], ids[1]])
        # in cima non si sposta oltre
        self.post(f"/gestionale/foto/{ids[2]}/sposta", data={"dir": "su"})
        self.assertEqual(order(), [ids[2], ids[0], ids[1]])
        self.assertOk(self.client.get(f"/gestionale/foto?album={album_id}"), "Copertina")


class PermessiTests(_Media, GestionaleTestCase):
    def test_tesoreria_e_lettura_non_entrano(self) -> None:
        for role in ("tesoreria", "lettura"):
            self.login(role)
            for path in ("/gestionale/foto", "/gestionale/blog", "/gestionale/merch", "/gestionale/blog/nuovo"):
                self.assertEqual(self.client.get(path).status_code, 403, (role, path))
            response = self.post("/gestionale/merch/nuovo", data={"name": "X", "price": "1"})
            self.assertEqual(response.status_code, 403)
        with self.db() as db:
            self.assertEqual(db.query(MerchItem).count(), 0)

    def test_segreteria_e_tecnico_entrano(self) -> None:
        for role in ("segreteria", "tecnico"):
            self.login(role)
            for path in ("/gestionale/foto", "/gestionale/blog", "/gestionale/merch"):
                self.assertEqual(self.client.get(path).status_code, 200, (role, path))


class SenzaSitoTests(_Media, GestionaleTestCase):
    features = {"acsi": False, "sito": False, "m4g": False, "lupo": False}

    def test_funzione_non_attiva_404(self) -> None:
        self.login("admin")
        for path in ("/gestionale/foto", "/gestionale/blog", "/gestionale/merch"):
            self.assertEqual(self.client.get(path).status_code, 404, path)
        response = self.post("/gestionale/merch/nuovo", data={"name": "X", "price": "1"})
        self.assertEqual(response.status_code, 404)


class IsolamentoTests(_Media, GestionaleTestCase):
    def test_album_di_un_altra_societa_non_si_apre(self) -> None:
        with SessionLocal() as db:  # senza società attiva: prende la n. 1
            album = PhotoAlbum(title="Altra società", slug=f"altra-{self.tag}")
            item = MerchItem(name="Altro", slug=f"altro-{self.tag}", price_cents=100, stock=1)
            db.add_all([album, item])
            db.commit()
            album_id, item_id = album.id, item.id
        try:
            self.login("admin")
            self.assertEqual(self.client.get(f"/gestionale/foto?album={album_id}").status_code, 404)
            self.assertEqual(self.client.get(f"/gestionale/merch/{item_id}").status_code, 404)
            response = self.post("/gestionale/foto", data={"action": "delete_album", "album_id": str(album_id)})
            self.assertEqual(response.status_code, 404)
            response = self.post(f"/gestionale/merch/{item_id}/elimina")
            self.assertEqual(response.status_code, 404)
            self.assertNotIn("Altra società", self.client.get("/gestionale/foto").text)
            self.assertNotIn("Altro", self.client.get("/gestionale/merch").text)
        finally:
            with SessionLocal() as db:
                db.query(PhotoAlbum).filter(PhotoAlbum.id == album_id).delete()
                db.query(MerchItem).filter(MerchItem.id == item_id).delete()
                db.commit()


if __name__ == "__main__":
    unittest.main()
