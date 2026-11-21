from __future__ import annotations

import json
import unittest

from xbot.storage import SQLiteStorage, StorageError, SupabaseStorage


def row(post_id="1", **extra):
    r = {
        "post_id": post_id, "text": "t", "author_id": "a",
        "author_username": "au", "author_name": "A",
        "created_at": "2024-01-01T00:00:00Z", "lang": "en",
        "url": "https://x.com/i/status/1",
        "media": [{"media_key": "m1"}], "links": ["https://x.co"],
        "mention_id": "10", "tagged_by_id": "u1",
        "tagged_by_username": "u", "tagged_at": "2024-01-01T00:00:00Z",
        "raw": {"id": post_id},
    }
    r.update(extra)
    return r


class SQLiteTest(unittest.TestCase):
    def setUp(self):
        self.s = SQLiteStorage(":memory:")

    def tearDown(self):
        self.s.close()

    def test_insert_ignores_duplicates_and_counts(self):
        self.assertEqual(self.s.insert_posts([row("1"), row("2")]), 2)
        self.assertEqual(self.s.insert_posts([row("2"), row("3")]), 1)

    def test_existing_post_ids(self):
        self.s.insert_posts([row("1"), row("2")])
        self.assertEqual(self.s.existing_post_ids(["1", "9", "2"]), {"1", "2"})
        self.assertEqual(self.s.existing_post_ids([]), set())

    def test_state_overwrite(self):
        self.assertIsNone(self.s.get_state("k"))
        self.s.set_state("k", "v1")
        self.s.set_state("k", "v2")
        self.assertEqual(self.s.get_state("k"), "v2")

    def test_json_roundtrip(self):
        self.s.insert_posts([row("1", media=[{"media_key": "m1", "w": 1}])])
        raw = self.s._conn.execute(
            "SELECT media, raw FROM posts WHERE post_id='1'"
        ).fetchone()
        self.assertEqual(json.loads(raw[0]), [{"media_key": "m1", "w": 1}])
        self.assertEqual(json.loads(raw[1]), {"id": "1"})

    def test_pending_and_mark(self):
        self.s.insert_posts([row("9"), row("1")])
        # Deterministic order: older saved_at first.
        self.s._conn.execute(
            "UPDATE posts SET saved_at='2024-01-02' WHERE post_id='9'")
        self.s._conn.execute(
            "UPDATE posts SET saved_at='2024-01-01' WHERE post_id='1'")
        self.s._conn.commit()

        pending = self.s.pending_notifications(20)
        self.assertEqual([r["post_id"] for r in pending], ["1", "9"])
        self.assertEqual(pending[0]["media"], [{"media_key": "m1"}])
        self.assertEqual(pending[0]["raw"], {"id": "1"})
        self.assertIsNone(pending[0]["notified_at"])

        self.s.mark_notified("1")
        remaining = self.s.pending_notifications(20)
        self.assertEqual([r["post_id"] for r in remaining], ["9"])
        marked = self.s._conn.execute(
            "SELECT notified_at FROM posts WHERE post_id='1'").fetchone()
        self.assertIsNotNone(marked[0])

    def test_pending_limit(self):
        self.s.insert_posts([row("1"), row("2"), row("3")])
        self.assertEqual(len(self.s.pending_notifications(2)), 2)


class FakeResponse:
    def __init__(self, data=None, status=200, text=""):
        self._data = data
        self.status_code = status
        self.text = text

    def json(self):
        return self._data


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, headers=None, params=None, json=None,
                timeout=None):
        self.calls.append({
            "method": method, "url": url, "headers": headers or {},
            "params": params or {}, "json": json,
        })
        return self.responses.pop(0)


class SupabaseTest(unittest.TestCase):
    def storage(self, key, responses):
        fs = FakeSession(responses)
        return SupabaseStorage("https://x.supabase.co/", key, session=fs), fs

    def test_secret_key_headers(self):
        s, fs = self.storage("sb_secret_abc", [FakeResponse([])])
        s.get_state("k")
        h = fs.calls[0]["headers"]
        self.assertEqual(h["apikey"], "sb_secret_abc")
        self.assertNotIn("Authorization", h)

    def test_jwt_key_headers(self):
        s, fs = self.storage("eyJabc", [FakeResponse([])])
        s.get_state("k")
        h = fs.calls[0]["headers"]
        self.assertEqual(h["Authorization"], "Bearer eyJabc")

    def test_insert_posts(self):
        s, fs = self.storage(
            "sb_secret_k", [FakeResponse([{"post_id": "1"}, {"post_id": "2"}])]
        )
        n = s.insert_posts([row("1"), row("2")])
        self.assertEqual(n, 2)
        call = fs.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["url"],
                         "https://x.supabase.co/rest/v1/posts")
        self.assertEqual(call["params"]["on_conflict"], "post_id")
        self.assertEqual(call["params"]["select"], "post_id")
        self.assertIn("resolution=ignore-duplicates",
                      call["headers"]["Prefer"])
        self.assertIn("return=representation", call["headers"]["Prefer"])

    def test_existing_post_ids_in_filter(self):
        s, fs = self.storage("sb_secret_k", [FakeResponse([{"post_id": "1"}])])
        self.assertEqual(s.existing_post_ids(["1", "2"]), {"1"})
        self.assertEqual(fs.calls[0]["params"]["post_id"], "in.(1,2)")

    def test_get_state(self):
        s, fs = self.storage("sb_secret_k", [FakeResponse([])])
        self.assertIsNone(s.get_state("k"))
        self.assertEqual(fs.calls[0]["params"]["key"], "eq.k")

        s2, fs2 = self.storage("sb_secret_k",
                               [FakeResponse([{"value": "v"}])])
        self.assertEqual(s2.get_state("k"), "v")

    def test_set_state_upsert(self):
        s, fs = self.storage("sb_secret_k", [FakeResponse(None)])
        s.set_state("k", "v")
        call = fs.calls[0]
        self.assertEqual(call["url"],
                         "https://x.supabase.co/rest/v1/bot_state")
        self.assertEqual(call["params"]["on_conflict"], "key")
        self.assertEqual(call["json"][0]["key"], "k")
        self.assertEqual(call["json"][0]["value"], "v")

    def test_pending_notifications_params(self):
        s, fs = self.storage("sb_secret_k",
                             [FakeResponse([{"post_id": "1"}])])
        self.assertEqual(s.pending_notifications(20), [{"post_id": "1"}])
        call = fs.calls[0]
        self.assertEqual(call["method"], "GET")
        p = call["params"]
        self.assertEqual(p["select"], "*")
        self.assertEqual(p["notified_at"], "is.null")
        self.assertEqual(p["order"], "saved_at.asc,post_id.asc")
        self.assertEqual(p["limit"], 20)

    def test_mark_notified(self):
        s, fs = self.storage("sb_secret_k", [FakeResponse(None)])
        s.mark_notified("1")
        call = fs.calls[0]
        self.assertEqual(call["method"], "PATCH")
        self.assertTrue(call["url"].endswith("/rest/v1/posts"))
        self.assertEqual(call["params"]["post_id"], "eq.1")
        self.assertEqual(call["headers"]["Prefer"], "return=minimal")
        self.assertIn("notified_at", call["json"])

    def test_http_error(self):
        s, _ = self.storage("sb_secret_k",
                            [FakeResponse(status=401, text="bad key")])
        with self.assertRaises(StorageError):
            s.get_state("k")


if __name__ == "__main__":
    unittest.main()
