import os

import _no_real_email  # noqa: F401,E402  (prima di app.*)
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("NEXI_ENDPOINT", "https://example.test/nexi")
os.environ.setdefault("NEXI_SUCCESS_URL", "https://example.test/success")
os.environ.setdefault("NEXI_FAILURE_URL", "https://example.test/failure")
os.environ.setdefault("SESSION_SECRET", "test-wattlab-secret")

from app import wattlab_download  # noqa: E402
from app.wattlab_download import format_bytes, installer_version, wattlab_installer_info  # noqa: E402


class WattlabDownloadTests(unittest.TestCase):
    def test_format_bytes(self) -> None:
        self.assertEqual(format_bytes(0), "—")
        self.assertEqual(format_bytes(2 * 1024 * 1024), "2.0 MB")

    def test_installer_info_shape(self) -> None:
        info = wattlab_installer_info()
        self.assertIn("available", info)
        self.assertIn("version", info)
        self.assertIsInstance(info["available"], bool)

    def test_installer_version(self) -> None:
        self.assertEqual(installer_version(Path("WattLab_0.1.12_x64-setup.exe")), (0, 1, 12))
        self.assertEqual(installer_version(Path("altro.exe")), ())

    def test_newest_version_wins_over_mtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "WattLab_0.1.2_x64-setup.exe"
            new = Path(tmp) / "WattLab_0.1.10_x64-setup.exe"
            new.write_bytes(b"x")
            old.write_bytes(b"x")  # scritto dopo: mtime più recente
            with mock.patch.object(wattlab_download, "_candidate_dirs", return_value=[Path(tmp)]),                     mock.patch.object(wattlab_download.settings, "wattlab_installer_path", None):
                self.assertEqual(wattlab_download.resolve_wattlab_installer(), new)
                self.assertEqual(wattlab_installer_info()["version"], "0.1.10")

    def test_download_filename(self) -> None:
        nome = wattlab_download.download_filename
        self.assertEqual(nome(Path("WattLab_0.2.0_x64-setup.exe")), "Amaro-Lab_0.2.0_x64-setup.exe")
        self.assertEqual(nome(Path("altro.exe")), "altro.exe")


class WattlabDownloadNameTests(unittest.TestCase):
    """Su disco resta `WattLab_*`, il socio scarica `Amaro-Lab_*`."""

    def _check(self, url: str, target: str, member) -> None:
        from fastapi.testclient import TestClient

        from app.main import app

        with tempfile.TemporaryDirectory() as tmp:
            installer = Path(tmp) / "WattLab_0.2.0_x64-setup.exe"
            installer.write_bytes(b"MZ")
            module = target.rsplit(".", 1)[0]
            with mock.patch(target, return_value=member), mock.patch(
                f"{module}.resolve_wattlab_installer", return_value=installer
            ):
                response = TestClient(app).get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.headers["content-disposition"],
                'attachment; filename="Amaro-Lab_0.2.0_x64-setup.exe"',
            )
            self.assertEqual(response.content, b"MZ")

    def test_member_area(self) -> None:
        member = mock.Mock(payment_status="paid")
        self._check("/area-tesserati/wattlab/download", "app.main._member_from_session", member)

    def test_api(self) -> None:
        self._check(
            "/api/wattlab/download/windows", "app.wattlab_auth.require_wattlab_member", mock.Mock()
        )


if __name__ == "__main__":
    unittest.main()
