from __future__ import annotations

import os

import _no_real_email  # noqa: F401,E402  (prima di app.*)
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("NEXI_ENDPOINT", "https://example.test/nexi")
os.environ.setdefault("NEXI_SUCCESS_URL", "https://example.test/success")
os.environ.setdefault("NEXI_FAILURE_URL", "https://example.test/failure")
os.environ.setdefault("SESSION_SECRET", "test-wattlab-secret")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import wattlab_strava, wattlab_strava_cache, wattlab_strava_read, wattlab_sync  # noqa: E402
from app.database import get_session  # noqa: E402
from app.wattlab_auth import issue_wattlab_token  # noqa: E402

READ_SCOPE = "read,activity:read_all,profile:read_all,activity:write"


def _member(scope: str | None = READ_SCOPE) -> SimpleNamespace:
    return SimpleNamespace(
        id=501,
        payment_status="paid",
        strava_access_token="acc",
        strava_refresh_token="ref",
        strava_expires_at=int(time.time()) + 3600,
        strava_athlete_id=77,
        strava_scope=scope,
    )


class _FakeSession:
    def __init__(self, member) -> None:
        self.member = member

    def get(self, _model, member_id):
        return self.member if member_id == self.member.id else None

    def commit(self) -> None:
        pass


def _resp(payload, status: int = 200, headers: dict | None = None):
    return SimpleNamespace(
        status_code=status,
        headers=headers or {},
        text=str(payload),
        json=lambda: payload,
    )


ACTIVITY = {
    "id": 9001,
    "name": "Uscita",
    "updated_at": "2026-12-01T10:00:00Z",
    "moving_time": 3600,
    "segment_efforts": [{"name": "Salita", "elapsed_time": 300}],
    "laps": [],
}
STREAMS = {
    "time": {"data": [0, 1, 1.2, 2, 3]},
    "watts": {"data": [0, 200, 210, 220.4, 0]},
    "heartrate": {"data": [100, 110, 111, 120, 130]},
    "cadence": {"data": [0, 80, 81, 90, 0]},
}
LAPS = [{"name": "Giro 1", "moving_time": 600, "average_watts": 190, "average_heartrate": 140}]


class _Base(unittest.TestCase):
    scope: str | None = READ_SCOPE

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        patcher = mock.patch.object(wattlab_sync, "sync_root", lambda root_=None: root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.member = _member(self.scope)
        app = FastAPI()
        app.include_router(wattlab_strava_read.router)
        app.include_router(wattlab_strava.router)
        app.dependency_overrides[get_session] = lambda: _FakeSession(self.member)
        self.client = TestClient(app)
        self.headers = {"Authorization": f"Bearer {issue_wattlab_token(self.member.id)[0]}"}
        # azzera il contatore del limite Strava tra un test e l'altro
        wattlab_strava_read._rate.update(shortUsed=0, longUsed=0, at=0.0)
        wattlab_strava_cache._locks.clear()
        cfg = mock.patch.multiple(
            wattlab_strava.settings, strava_client_id="cid", strava_client_secret="sec"
        )
        cfg.start()
        self.addCleanup(cfg.stop)

    def fake_get(self, routes: dict):
        calls: list[str] = []

        def _get(url, **kwargs):
            path = url.replace(wattlab_strava_read.STRAVA_API, "")
            calls.append(path)
            value = routes[path]
            return value(kwargs) if callable(value) else value

        patcher = mock.patch.object(wattlab_strava_read.requests, "get", _get)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls


class LettureStravaTests(_Base):
    def test_senza_token_401(self) -> None:
        for method, url in [
            ("get", "/api/wattlab/strava/activities"),
            ("get", "/api/wattlab/strava/activities/1"),
            ("get", "/api/wattlab/strava/athlete"),
            ("get", "/api/wattlab/strava/changes"),
            ("post", "/api/wattlab/strava/synced"),
            ("post", "/api/wattlab/strava/invalidate"),
        ]:
            self.assertEqual(getattr(self.client, method)(url).status_code, 401, url)

    def test_lista_attivita_e_cache(self) -> None:
        calls = self.fake_get({"/athlete/activities": _resp([{"id": 1}, {"id": 2}])})
        first = self.client.get("/api/wattlab/strava/activities?after=100&page=1", headers=self.headers)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["activities"], [{"id": 1}, {"id": 2}])
        self.assertFalse(first.json()["cached"])
        second = self.client.get("/api/wattlab/strava/activities?after=100&page=1", headers=self.headers)
        self.assertTrue(second.json()["cached"])
        self.assertEqual(len(calls), 1)
        forced = self.client.get("/api/wattlab/strava/activities?after=100&page=1&force=1", headers=self.headers)
        self.assertFalse(forced.json()["cached"])
        self.assertEqual(len(calls), 2)

    def test_dettaglio_con_serie_e_cache(self) -> None:
        calls = self.fake_get(
            {
                "/activities/9001": _resp(ACTIVITY),
                "/activities/9001/streams": _resp(STREAMS),
                "/activities/9001/laps": _resp(LAPS),
            }
        )
        url = "/api/wattlab/strava/activities/9001?updatedAt=2026-12-01T10:00:00Z&movingTime=3600"
        first = self.client.get(url, headers=self.headers).json()
        self.assertFalse(first["cached"])
        self.assertEqual(
            first["series"],
            [
                {"t": 0, "hr": 100},
                {"t": 1, "power": 200, "hr": 110, "cadence": 80},
                {"t": 2, "power": 220, "hr": 120, "cadence": 90},
                {"t": 3, "hr": 130},
            ],
        )
        self.assertEqual(first["laps"], [{"name": "Giro 1", "min": 10, "watts": 190, "hr": 140}])
        self.assertEqual(first["segments"], [{"name": "Salita", "min": 5}])
        self.assertEqual(first["activity"]["id"], 9001)
        n = len(calls)
        second = self.client.get(url, headers=self.headers).json()
        self.assertTrue(second["cached"])
        self.assertEqual(second["series"], first["series"])
        self.assertEqual(len(calls), n)
        # attività cambiata (altro updatedAt): si richiede di nuovo
        self.client.get(
            "/api/wattlab/strava/activities/9001?updatedAt=2026-12-02T10:00:00Z&movingTime=3700",
            headers=self.headers,
        )
        self.assertGreater(len(calls), n)

    def test_serie_da_lista_di_stream(self) -> None:
        series = wattlab_strava_read.streams_to_series(
            [{"type": "time", "data": [0, 1]}, {"type": "watts", "data": [150, 160]}]
        )
        self.assertEqual(series, [{"t": 0, "power": 150}, {"t": 1, "power": 160}])

    def test_atleta(self) -> None:
        calls = self.fake_get(
            {
                "/athlete": _resp({"id": 77, "weight": 70}),
                "/athlete/zones": _resp({"heart_rate": {}}),
                "/athletes/77/stats": _resp({"all_ride_totals": {}}),
            }
        )
        out = self.client.get("/api/wattlab/strava/athlete", headers=self.headers).json()
        self.assertEqual(out["athlete"]["weight"], 70)
        self.assertFalse(out["cached"])
        self.assertTrue(self.client.get("/api/wattlab/strava/athlete", headers=self.headers).json()["cached"])
        self.assertEqual(len(calls), 3)

    def test_changes_synced_invalidate(self) -> None:
        url = "/api/wattlab/strava/changes"
        self.assertTrue(self.client.get(url, headers=self.headers).json()["pending"])
        synced = self.client.post("/api/wattlab/strava/synced", json={"imported": 4}, headers=self.headers)
        self.assertEqual(synced.status_code, 200)
        self.assertEqual(synced.json()["imported"], 4)
        self.assertTrue(synced.json()["canRead"])
        self.assertIsNotNone(synced.json()["lastSyncAt"])
        self.assertFalse(self.client.get(url, headers=self.headers).json()["pending"])
        inv = self.client.post("/api/wattlab/strava/invalidate", json={}, headers=self.headers)
        self.assertEqual(inv.json(), {"ok": True})
        self.assertTrue(self.client.get(url, headers=self.headers).json()["pending"])
        self.client.post("/api/wattlab/strava/synced", json={"imported": 0}, headers=self.headers)
        self.assertFalse(self.client.get(url, headers=self.headers).json()["pending"])

    def test_changes_pending_dopo_30_minuti(self) -> None:
        self.client.post("/api/wattlab/strava/synced", json={"imported": 1}, headers=self.headers)
        real = time.time()
        with mock.patch.object(wattlab_strava_cache.time, "time", lambda: real + 31 * 60):
            self.assertTrue(self.client.get("/api/wattlab/strava/changes", headers=self.headers).json()["pending"])
        with mock.patch.object(wattlab_strava_cache.time, "time", lambda: real + 5 * 60):
            self.assertFalse(self.client.get("/api/wattlab/strava/changes", headers=self.headers).json()["pending"])

    def test_invalidate_svuota_la_cache_liste(self) -> None:
        calls = self.fake_get({"/athlete/activities": _resp([{"id": 1}])})
        self.client.get("/api/wattlab/strava/activities", headers=self.headers)
        self.client.post("/api/wattlab/strava/invalidate", json={}, headers=self.headers)
        self.client.get("/api/wattlab/strava/activities", headers=self.headers)
        self.assertEqual(len(calls), 2)

    def test_429_diventa_503_leggibile(self) -> None:
        self.fake_get({"/athlete/activities": _resp({"message": "Rate Limit"}, 429)})
        res = self.client.get("/api/wattlab/strava/activities", headers=self.headers)
        self.assertEqual(res.status_code, 503)
        self.assertIn("Strava ha limitato", res.json()["detail"])

    def test_429_con_cache_vecchia_la_usa(self) -> None:
        calls = self.fake_get({"/athlete/activities": _resp([{"id": 1}])})
        self.client.get("/api/wattlab/strava/activities", headers=self.headers)
        self.fake_get({"/athlete/activities": _resp({}, 429)})
        res = self.client.get("/api/wattlab/strava/activities?force=1", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["activities"], [{"id": 1}])
        self.assertTrue(res.json()["nearLimit"])
        self.assertEqual(len(calls), 1)

    def test_limite_vicino_con_cache_non_chiama_strava(self) -> None:
        calls = self.fake_get(
            {
                "/athlete/activities": _resp(
                    [{"id": 1}],
                    headers={"X-RateLimit-Usage": "95,100", "X-RateLimit-Limit": "100,1000"},
                )
            }
        )
        self.client.get("/api/wattlab/strava/activities", headers=self.headers)
        res = self.client.get("/api/wattlab/strava/activities?force=1", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["nearLimit"])
        self.assertEqual(len(calls), 1)

    def test_socio_senza_scope_di_lettura(self) -> None:
        self.member.strava_scope = "activity:write"
        res = self.client.get("/api/wattlab/strava/activities", headers=self.headers)
        self.assertEqual(res.status_code, 400)
        self.assertIn("Ricollega", res.json()["detail"])
        status = self.client.get("/api/wattlab/strava/status", headers=self.headers).json()
        self.assertTrue(status["connected"])
        self.assertFalse(status["canRead"])

    def test_socio_collegato_prima_dello_scope_non_legge(self) -> None:
        self.member.strava_scope = None
        self.assertEqual(
            self.client.get("/api/wattlab/strava/athlete", headers=self.headers).status_code, 400
        )

    def test_status_can_read_con_scope(self) -> None:
        status = self.client.get("/api/wattlab/strava/status", headers=self.headers).json()
        self.assertTrue(status["canRead"])
        self.assertEqual(status["scope"], READ_SCOPE)

    def test_id_attivita_non_numerico(self) -> None:
        res = self.client.get("/api/wattlab/strava/activities/abc", headers=self.headers)
        self.assertEqual(res.status_code, 400)


if __name__ == "__main__":
    unittest.main()
