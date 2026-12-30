from __future__ import annotations

import os

import _no_real_email  # noqa: F401,E402  (prima di app.*)
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

os.environ.setdefault("NEXI_ENDPOINT", "https://example.test/nexi")
os.environ.setdefault("NEXI_SUCCESS_URL", "https://example.test/success")
os.environ.setdefault("NEXI_FAILURE_URL", "https://example.test/failure")
os.environ.setdefault("SESSION_SECRET", "test-wattlab-secret")
os.environ.setdefault("M4G_SITE_PASSWORD", "test-m4g-password")

from fastapi.testclient import TestClient  # noqa: E402

from app import main, wattlab_world  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.gestionale import ensure_gestionale_schema  # noqa: E402
from app.gestionale.models import Organization  # noqa: E402
from app.gestionale.tenancy import invalidate_host_cache  # noqa: E402
from app.models import Member  # noqa: E402
from app.wattlab_auth import issue_wattlab_token  # noqa: E402

BASE = "/api/wattlab/world"


class WorldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_gestionale_schema()
        cls.client = TestClient(main.app)
        cls.host = f"{uuid4().hex[:8]}.altra.test"
        with SessionLocal() as db:
            org = Organization(slug=f"test-{uuid4().hex[:8]}", name="Altra", hostnames=cls.host, is_active=True)
            db.add(org)
            db.commit()
            cls.other_org = org.id
        invalidate_host_cache()
        cls.member_ids: list[int] = []

    @classmethod
    def tearDownClass(cls) -> None:
        with SessionLocal() as db:
            db.query(Member).filter(Member.id.in_(cls.member_ids)).delete()
            db.query(Organization).filter(Organization.id == cls.other_org).delete()
            db.commit()
        invalidate_host_cache()

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = 1000.0
        for patcher in (
            mock.patch.object(wattlab_world, "sync_root", lambda root=None: root or self.root),
            mock.patch.object(wattlab_world, "_clock", lambda: self.now),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        wattlab_world._presence.clear()

    def member(self, first="Anna", last="Rossi", paid=True, org=1) -> dict:
        with SessionLocal() as db:
            row = Member(
                name=f"{first} {last}", first_name=first, last_name=last,
                email=f"{uuid4().hex}@example.test", membership_type="annuale",
                payment_status="paid" if paid else "pending", organization_id=org,
            )
            db.add(row)
            db.commit()
            self.member_ids.append(row.id)
            headers = {"Authorization": f"Bearer {issue_wattlab_token(row.id)[0]}"}
        if org != 1:
            headers["Host"] = self.host
        return headers

    def ride(self, who: dict, position=100, road="giro", **extra):
        body = {"road": road, "positionM": position, "speedMs": 8, "jersey": "amaro", **extra}
        return self.client.post(f"{BASE}/presence", json=body, headers=who)

    def riders(self, who: dict, **kwargs) -> list[dict]:
        response = self.ride(who, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["riders"]

    def time(self, who: dict, seconds, route="muro"):
        return self.client.post(f"{BASE}/times", json={"routeId": route, "seconds": seconds}, headers=who)

    def entries(self, who: dict, route="muro") -> list[dict]:
        return self.client.get(f"{BASE}/times/{route}", headers=who).json()["entries"]

    def test_access_denied_without_token_or_payment(self) -> None:
        calls = [
            ("POST", "/presence"), ("DELETE", "/presence"), ("GET", "/online"),
            ("POST", "/times"), ("GET", "/times/muro"), ("DELETE", "/times"),
        ]
        unpaid = self.member(paid=False)
        for method, path in calls:
            self.assertEqual(self.client.request(method, BASE + path).status_code, 401, path)
            self.assertEqual(self.client.request(method, BASE + path, headers=unpaid).status_code, 403, path)

    def test_others_on_same_road_without_extra_fields(self) -> None:
        anna, bea = self.member(), self.member("Bea", "verdi")
        self.assertEqual(self.riders(anna, watts=250, heartRate=150), [])
        self.now += 2
        (seen,) = self.riders(bea)
        self.assertEqual(set(seen), {"id", "name", "positionM", "speedMs", "jersey", "ageS"})
        self.assertEqual((seen["name"], seen["positionM"], seen["ageS"]), ("Anna R.", 100, 2.0))
        self.assertNotIn(seen["id"], [str(i) for i in self.member_ids])
        self.assertEqual(self.riders(anna)[0]["name"], "Bea V.")
        self.assertEqual(self.riders(anna, road="altrove"), [])

    def test_organizations_are_separated(self) -> None:
        anna, carlo = self.member(), self.member("Carlo", "Neri", org=self.other_org)
        self.ride(anna)
        self.assertEqual(self.riders(carlo), [])
        self.assertEqual(self.riders(anna), [])
        self.assertEqual(self.client.get(f"{BASE}/online", headers=carlo).json(), {"roads": {}, "riders": []})
        self.time(anna, 100)
        self.time(carlo, 90)
        self.assertEqual([e["name"] for e in self.entries(anna)], ["Anna R."])
        self.assertEqual([e["name"] for e in self.entries(carlo)], ["Carlo N."])

    def test_expiry_delete_and_online(self) -> None:
        anna, bea = self.member(), self.member("Bea", "Verdi")
        self.ride(anna)
        online = self.client.get(f"{BASE}/online", headers=bea).json()
        self.assertEqual(online["roads"], {"giro": 1})
        (seen,) = online["riders"]
        self.assertEqual(set(seen), {"id", "name", "road", "positionM", "speedMs", "jersey", "ageS"})
        self.assertEqual((seen["name"], seen["road"], seen["positionM"]), ("Anna R.", "giro", 100))
        self.assertEqual(seen["id"], self.riders(bea)[0]["id"])
        self.client.delete(f"{BASE}/presence", headers=bea)
        self.assertEqual(self.client.get(f"{BASE}/online", headers=anna).json(), {"roads": {}, "riders": []})
        self.now += 15
        self.assertEqual(len(self.riders(bea)), 1)
        self.now += 1
        self.assertEqual(self.riders(bea), [])
        self.ride(anna)
        self.assertEqual(self.client.delete(f"{BASE}/presence", headers=anna).json(), {"ok": True})
        self.assertEqual(self.riders(bea), [])

    def test_nearest_thirty(self) -> None:
        me = self.member()
        for index in range(32):
            self.ride(self.member(f"R{index}"), position=index * 100)
        riders = self.riders(me, position=0)
        self.assertEqual([r["positionM"] for r in riders], [i * 100 for i in range(30)])

    def test_presence_validation(self) -> None:
        anna, bea = self.member(), self.member("Bea", "Verdi")
        for extra in (
            {"road": "Giro!"}, {"road": "a" * 41}, {"road": "giro\n"}, {"positionM": -1},
            {"positionM": 300001}, {"positionM": "10"}, {"speedMs": 41}, {"speedMs": True},
        ):
            body = {"road": "giro", "positionM": 1, "speedMs": 1, "jersey": "amaro", **extra}
            response = self.client.post(f"{BASE}/presence", json=body, headers=anna)
            self.assertEqual(response.status_code, 422, extra)
            self.assertIn("valid", response.json()["detail"])
        headers = {**anna, "Content-Type": "application/json"}
        nan = '{"road":"giro","positionM":NaN,"speedMs":1}'
        self.assertEqual(self.client.post(f"{BASE}/presence", content=nan, headers=headers).status_code, 422)
        self.ride(anna, jersey="<script>")
        self.assertEqual(self.riders(bea)[0]["jersey"], "amaro")

    def test_best_time_kept_ranked_and_deleted(self) -> None:
        anna, bea = self.member(), self.member("Bea", "Verdi")
        self.assertEqual(self.time(anna, 120).json(), {"ok": True, "best": 120})
        self.assertEqual(self.time(anna, 150).json()["best"], 120)
        self.assertEqual(self.time(anna, 110.456).json()["best"], 110.46)
        self.time(bea, 100)
        self.time(anna, 500, route="altro")
        entries = self.entries(anna)
        self.assertEqual([(e["name"], e["seconds"], e["me"]) for e in entries],
                         [("Bea V.", 100, False), ("Anna R.", 110.46, True)])
        self.assertEqual(set(entries[0]), {"name", "seconds", "date", "me"})
        self.assertEqual(self.client.delete(f"{BASE}/times", headers=anna).json(), {"ok": True})
        self.assertEqual([e["name"] for e in self.entries(bea)], ["Bea V."])
        self.assertEqual(self.entries(bea, route="altro"), [])
        self.assertEqual([p.name for p in self.root.iterdir()], ["_world_times.json"])

    def test_corrupt_file(self) -> None:
        anna = self.member()
        path = self.root / "_world_times.json"
        path.write_text("{rotto", encoding="utf-8")
        self.assertEqual(self.entries(anna), [])
        self.assertEqual(self.time(anna, 60).status_code, 200)
        self.assertEqual(len(self.entries(anna)), 1)
        self.assertEqual(path.with_suffix(".json.corrotto").read_text(encoding="utf-8"), "{rotto")
        path.write_text('{"muro": {"x": 1, "5": "boh"}, "giro": []}', encoding="utf-8")
        self.assertEqual(self.entries(anna), [])

    def test_time_validation_and_limits(self) -> None:
        anna = self.member()
        for seconds in (19.9, 86401, "100", None, True):
            self.assertEqual(self.time(anna, seconds).status_code, 422, seconds)
        self.assertEqual(self.time(anna, 100, route="No Buono").status_code, 422)
        self.assertEqual(self.client.get(f"{BASE}/times/NO_", headers=anna).status_code, 422)
        self.assertEqual(self.client.post(f"{BASE}/times", json=[1], headers=anna).status_code, 422)
        with mock.patch.object(wattlab_world, "MAX_ROUTES_PER_MEMBER", 1):
            self.assertEqual(self.time(anna, 100, route="uno").status_code, 200)
            self.assertEqual(self.time(anna, 100, route="due").status_code, 422)
            self.assertEqual(self.time(anna, 90, route="uno").status_code, 200)
        with mock.patch.object(wattlab_world, "MAX_TOTAL_TIMES", 1):
            self.time(anna, 80, route="tre")
        self.assertEqual(sum(len(m) for m in wattlab_world._load_times().values()), 1)

    def test_cors_allows_delete(self) -> None:
        response = self.client.options(f"{BASE}/presence")
        self.assertIn("DELETE", response.headers["Access-Control-Allow-Methods"])


if __name__ == "__main__":
    unittest.main()
