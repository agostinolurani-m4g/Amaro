import os

import _no_real_email  # noqa: F401,E402  (prima di app.*)
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("SESSION_SECRET", "test-wattlab-secret")

from app.wattlab_sync import get_member_sync, merge_member_sync  # noqa: E402


class WattlabSyncTests(unittest.TestCase):
    def test_merge_keeps_newer_calendar_entry(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            merge_member_sync(
                7,
                {
                    "calendar": [
                        {"id": "a", "title": "vecchio", "updatedAt": "2026-01-01T00:00:00Z"}
                    ]
                },
                root,
            )
            merged = merge_member_sync(
                7,
                {
                    "calendar": [
                        {"id": "a", "title": "nuovo", "updatedAt": "2026-02-01T00:00:00Z"},
                        {"id": "b", "title": "altro", "updatedAt": "2026-02-02T00:00:00Z"},
                    ]
                },
                root,
            )
            by_id = {item["id"]: item["title"] for item in merged["calendar"]}
            self.assertEqual(by_id, {"a": "nuovo", "b": "altro"})
            again = get_member_sync(7, root)
            self.assertEqual(len(again["calendar"]), 2)

    def test_coach_memory_roundtrip_and_absent_key_keeps(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            mem = {
                "pains": [{"id": "p1", "zone": "ginocchio", "severity": 2, "updatedAt": "2026-03-01T00:00:00Z"}],
                "notes": [{"id": "n1", "text": "ok", "updatedAt": "2026-03-01T00:00:00Z"}],
                "analyses": {"e1": {"entryId": "e1", "analyzedAt": "2026-03-01T00:00:00Z", "findings": []}},
                "updatedAt": "2026-03-01T00:00:00Z",
            }
            merged = merge_member_sync(9, {"coachMemory": mem}, root)
            self.assertEqual(merged["coachMemory"]["pains"], mem["pains"])
            self.assertEqual(get_member_sync(9, root)["coachMemory"]["analyses"], mem["analyses"])
            merged = merge_member_sync(9, {"calendar": []}, root)
            self.assertEqual(len(merged["coachMemory"]["notes"]), 1)
            self.assertEqual(len(get_member_sync(9, root)["coachMemory"]["pains"]), 1)

    def test_coach_memory_merge_newer_wins(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            merge_member_sync(
                9,
                {"coachMemory": {"pains": [{"id": "p1", "status": "active", "updatedAt": "2026-03-01T00:00:00Z"}],
                                 "notes": [], "constraints": ["a"], "updatedAt": "2026-03-01T00:00:00Z"}},
                root,
            )
            merged = merge_member_sync(
                9,
                {"coachMemory": {"pains": [{"id": "p1", "status": "resolved", "updatedAt": "2026-03-05T00:00:00Z"},
                                           {"id": "p2", "status": "active", "updatedAt": "2026-03-02T00:00:00Z"}],
                                 "notes": [], "constraints": ["b"], "updatedAt": "2026-03-05T00:00:00Z"}},
                root,
            )
            by_id = {p["id"]: p["status"] for p in merged["coachMemory"]["pains"]}
            self.assertEqual(by_id, {"p1": "resolved", "p2": "active"})
            self.assertEqual(merged["coachMemory"]["constraints"], ["b"])

    def test_gym_workouts_roundtrip(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            scheda = {"id": "g1", "name": "Gambe", "updatedAt": "2026-03-01T00:00:00Z"}
            merged = merge_member_sync(8, {"gymWorkouts": [scheda]}, root)
            self.assertEqual(merged["gymWorkouts"], [scheda])
            self.assertEqual(get_member_sync(8, root)["gymWorkouts"], [scheda])

    def test_gym_workouts_newer_updated_at_wins(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            merge_member_sync(
                8, {"gymWorkouts": [{"id": "g1", "name": "nuovo", "updatedAt": "2026-03-02T00:00:00Z"}]}, root
            )
            merged = merge_member_sync(
                8, {"gymWorkouts": [{"id": "g1", "name": "vecchio", "updatedAt": "2026-03-01T00:00:00Z"}]}, root
            )
            self.assertEqual([g["name"] for g in merged["gymWorkouts"]], ["nuovo"])

    def test_put_without_gym_key_keeps_saved(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            merge_member_sync(
                8, {"gymWorkouts": [{"id": "g1", "name": "Gambe", "updatedAt": "2026-03-01T00:00:00Z"}]}, root
            )
            merged = merge_member_sync(8, {"calendar": []}, root)
            self.assertEqual(len(merged["gymWorkouts"]), 1)
            self.assertEqual(len(get_member_sync(8, root)["gymWorkouts"]), 1)

    def test_gym_workouts_newer_tombstone_stays(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            merge_member_sync(
                8, {"gymWorkouts": [{"id": "g1", "name": "Gambe", "updatedAt": "2026-03-01T00:00:00Z"}]}, root
            )
            merge_member_sync(
                8,
                {"gymWorkouts": [{"id": "g1", "deleted": True, "updatedAt": "2026-03-05T00:00:00Z"}]},
                root,
            )
            # un client in ritardo rimanda la versione vecchia: il tombstone resta
            merged = merge_member_sync(
                8, {"gymWorkouts": [{"id": "g1", "name": "Gambe", "updatedAt": "2026-03-01T00:00:00Z"}]}, root
            )
            self.assertEqual(len(merged["gymWorkouts"]), 1)
            self.assertTrue(merged["gymWorkouts"][0].get("deleted"))

    def test_world_progress_merge_is_repeatable_and_kept_by_old_clients(self):
        def side(device, seconds, climb, date):
            return {
                "records": {"gavia": {"seconds": seconds, "date": date, "splits": [[0, 0], [100, seconds]]}},
                "devices": {device: {"rides": 1, "climbM": climb, "distanceM": 1000, "finished": {"gavia": 1}}},
                "unlocked": {"gavia": date},
                "jersey": "gavia" if device == "tel" else "amaro",
                "jerseyAt": date if device == "tel" else "",
                "updatedAt": date,
            }

        a = side("pc", 900, 500, "2026-12-01T00:00:00Z")
        b = side("tel", 800, 700, "2026-12-05T00:00:00Z")
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            self.assertIsNone(merge_member_sync(10, {"calendar": []}, root)["worldProgress"])
            merge_member_sync(10, {"worldProgress": a}, root)
            first = merge_member_sync(10, {"worldProgress": b}, root)["worldProgress"]
            self.assertEqual(first["rides"], 2)
            self.assertEqual(first["totalClimbM"], 1200)
            self.assertEqual(first["finished"], {"gavia": 2})
            self.assertEqual(first["records"]["gavia"]["seconds"], 800)
            self.assertEqual(first["unlocked"]["gavia"], "2026-12-01T00:00:00Z")
            self.assertEqual(first["jersey"], "gavia")
            for body in ({"worldProgress": a}, {"worldProgress": first}, {"calendar": []}, {"worldProgress": "x"}):
                self.assertEqual(merge_member_sync(10, body, root)["worldProgress"], first)
            self.assertEqual(get_member_sync(10, root)["worldProgress"], first)

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            merge_member_sync(10, {"worldProgress": b}, root)
            self.assertEqual(merge_member_sync(10, {"worldProgress": a}, root)["worldProgress"], first)


class MergeChatTest(unittest.TestCase):
    """Gemello di apps/lupo-ammaro/shared/engine/chatMerge.test.mjs."""

    @staticmethod
    def _m(content, at=None, role="user"):
        return {"role": role, "content": content, **({"at": at} if at else {})}

    def test_stessa_chat_due_volte_senza_doppioni(self):
        from app.wattlab_sync import merge_chat

        chat = [self._m("vecchio"), self._m("ciao", "2026-12-30T10:00:00.000Z")]
        self.assertEqual(merge_chat(merge_chat(chat, chat), chat), chat)

    def test_vince_la_risposta_completa(self):
        from app.wattlab_sync import merge_chat

        at = "2026-12-30T10:00:00.001Z"
        merged = merge_chat([self._m("Risposta", at, "assistant")], [self._m("Ris", at, "assistant")])
        self.assertEqual([m["content"] for m in merged], ["Risposta"])

    def test_pulisci_vale_su_tutti_i_dispositivi(self):
        from app.wattlab_sync import merge_chat

        mark = {"role": "assistant", "content": "", "at": "2026-12-30T11:00:00.000Z", "cleared": True}
        after = self._m("dopo", "2026-12-30T12:00:00.000Z")
        old = [self._m("senza ora"), self._m("uno", "2026-12-30T10:00:00.000Z"), after]
        self.assertEqual(merge_chat(old, [mark]), [mark, after])
        self.assertEqual(merge_chat([mark], old), [mark, after])

    def test_al_massimo_trenta(self):
        from app.wattlab_sync import merge_chat

        many = [self._m(f"n{i}", f"2026-12-30T10:00:{i:02d}.000Z") for i in range(40)]
        self.assertEqual([m["content"] for m in merge_chat(many, [])], [f"n{i}" for i in range(10, 40)])


if __name__ == "__main__":
    unittest.main()
