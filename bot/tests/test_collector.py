from __future__ import annotations

import json
import unittest

from xbot.collector import STATE_KEY, collect_once, notify_pending, parent_ref
from xbot.storage import SQLiteStorage
from xbot.x_client import XApiError, XResult

BOT = "999"


class FakeClient:
    def __init__(self, mentions=None, posts=None, mention_users=None,
                 lookup_users=None, lookup_media=None, lookup_errors=None,
                 truncated=False, lookup_error=None):
        self._mentions = XResult(
            data=mentions or [], users=mention_users or {}, truncated=truncated
        )
        self._lookup = XResult(
            data=posts or [], users=lookup_users or {},
            media=lookup_media or {}, errors=lookup_errors or [],
        )
        self._lookup_error = lookup_error
        self.mention_calls = []
        self.lookup_calls = []

    def get_mentions(self, user_id, since_id=None, max_pages=5):
        self.mention_calls.append((user_id, since_id, max_pages))
        return self._mentions

    def lookup_posts(self, ids):
        self.lookup_calls.append(list(ids))
        if self._lookup_error:
            raise self._lookup_error
        return self._lookup


def mention(mid, author="u1", refs=None, **extra):
    m = {"id": mid, "author_id": author,
         "created_at": "2024-01-01T00:00:00Z"}
    if refs is not None:
        m["referenced_tweets"] = refs
    m.update(extra)
    return m


def replied(pid):
    return [{"type": "replied_to", "id": pid}]


def post(pid, author="a1", **extra):
    p = {"id": pid, "text": f"text of {pid}", "author_id": author,
         "created_at": "2024-01-01T00:00:00Z", "lang": "en"}
    p.update(extra)
    return p


def rows(storage):
    cols = [r[1] for r in storage._conn.execute("PRAGMA table_info(posts)")]
    return [
        dict(zip(cols, r))
        for r in storage._conn.execute("SELECT * FROM posts ORDER BY post_id")
    ]


class CollectorTest(unittest.TestCase):
    def setUp(self):
        self.storage = SQLiteStorage(":memory:")

    def tearDown(self):
        self.storage.close()

    def test_happy_path_row_fields(self):
        m = mention("10", refs=replied("100"))
        p = post(
            "100",
            note_tweet={"text": "full long text"},
            attachments={"media_keys": ["m2", "m1"]},
            entities={"urls": [
                {"url": "https://t.co/pic", "media_key": "m1"},
                {"url": "https://t.co/x", "expanded_url": "https://ex.com/x"},
                {"url": "https://t.co/y", "unwound_url": "https://real.com/y"},
                {"url": "https://t.co/x", "expanded_url": "https://ex.com/x"},
            ]},
        )
        media = {"m1": {"media_key": "m1", "type": "photo"},
                 "m2": {"media_key": "m2", "type": "video"}}
        client = FakeClient(mentions=[m], posts=[p], lookup_media=media)
        stats = collect_once(client, self.storage, BOT)

        self.assertEqual(stats.mentions, 1)
        self.assertEqual(stats.inserted, 1)
        self.assertEqual(client.lookup_calls, [["100"]])
        self.assertEqual(self.storage.get_state(STATE_KEY), "10")

        row = rows(self.storage)[0]
        self.assertEqual(row["post_id"], "100")
        self.assertEqual(row["text"], "full long text")  # note_tweet wins
        self.assertEqual(row["url"], "https://x.com/i/status/100")
        self.assertEqual([m_["media_key"] for m_ in json.loads(row["media"])],
                         ["m2", "m1"])  # order kept
        self.assertEqual(json.loads(row["links"]),
                         ["https://ex.com/x", "https://real.com/y"])
        self.assertEqual(row["mention_id"], "10")
        self.assertEqual(row["tagged_by_id"], "u1")
        self.assertEqual(row["tagged_at"], "2024-01-01T00:00:00Z")
        self.assertEqual(json.loads(row["raw"])["id"], "100")

    def test_row_fields_with_users(self):
        users = {
            "a1": {"id": "a1", "username": "author", "name": "Author N"},
            "u1": {"id": "u1", "username": "tagger", "name": "Tagger"},
        }
        client = FakeClient(mentions=[mention("10", refs=replied("100"))],
                            posts=[post("100")], mention_users=users)
        collect_once(client, self.storage, BOT)
        row = rows(self.storage)[0]
        self.assertEqual(row["url"], "https://x.com/author/status/100")
        self.assertEqual(row["author_username"], "author")
        self.assertEqual(row["author_name"], "Author N")
        self.assertEqual(row["tagged_by_username"], "tagger")

    def test_dedupe_same_parent_and_second_run(self):
        m_old = mention("10", author="u_old", refs=replied("100"))
        m_new = mention("11", author="u_new", refs=replied("100"))
        client = FakeClient(mentions=[m_new, m_old], posts=[post("100")])
        stats = collect_once(client, self.storage, BOT)

        self.assertEqual(client.lookup_calls, [["100"]])
        self.assertEqual(stats.candidates, 1)
        self.assertEqual(stats.inserted, 1)
        self.assertEqual(rows(self.storage)[0]["tagged_by_id"], "u_old")

        # Second run: a new mention of the already-saved parent.
        client2 = FakeClient(mentions=[mention("12", refs=replied("100"))])
        stats2 = collect_once(client2, self.storage, BOT)
        self.assertEqual(client2.mention_calls[0][1], "11")  # since_id passed
        self.assertEqual(client2.lookup_calls, [])  # no paid lookup
        self.assertEqual(stats2.inserted, 0)
        self.assertEqual(stats2.already_saved, 1)
        self.assertEqual(self.storage.get_state(STATE_KEY), "12")

    def test_skips(self):
        p_noise = post("300", entities={"mentions": [{"id": BOT}]})
        p_quote = post("400")
        mentions = [
            mention("10", refs=[{"type": "retweeted", "id": "200"}]),
            mention("11"),                      # standalone, no refs
            mention("12", author=BOT, refs=replied("500")),  # bot's own
            mention("20", refs=replied("21")),  # parent is another mention
            mention("21"),                      # the mention replied to above
            mention("22", refs=replied("300")), # parent tags the bot itself
            mention("23", refs=[{"type": "quoted", "id": "400"}]),
        ]
        client = FakeClient(mentions=mentions, posts=[p_noise, p_quote])
        stats = collect_once(client, self.storage, BOT)

        self.assertEqual(client.lookup_calls, [["300", "400"]])
        self.assertEqual(stats.fetched, 2)
        self.assertEqual(stats.inserted, 1)
        saved = rows(self.storage)
        self.assertEqual([r["post_id"] for r in saved], ["400"])
        self.assertEqual(stats.skipped, 6)

    def test_deleted_parent(self):
        client = FakeClient(
            mentions=[mention("10", refs=replied("600"))],
            posts=[],
            lookup_errors=[{"detail": "deleted"}],
        )
        stats = collect_once(client, self.storage, BOT)
        self.assertEqual(stats.inserted, 0)
        self.assertEqual(stats.skipped, 1)
        self.assertEqual(self.storage.get_state(STATE_KEY), "10")

    def test_lookup_error_leaves_state(self):
        client = FakeClient(mentions=[mention("10", refs=replied("100"))],
                            lookup_error=XApiError(500, "boom"))
        with self.assertRaises(XApiError):
            collect_once(client, self.storage, BOT)
        self.assertIsNone(self.storage.get_state(STATE_KEY))

    def test_no_mentions(self):
        client = FakeClient(mentions=[])
        stats = collect_once(client, self.storage, BOT)
        self.assertEqual(stats.mentions, 0)
        self.assertEqual(client.lookup_calls, [])
        self.assertIsNone(self.storage.get_state(STATE_KEY))

    def test_new_vocabulary(self):
        m = {"id": "10", "author_id": "u1", "created_at": "2024-01-01",
             "referenced_posts": [{"type": "replied_to", "id": "700"}]}
        p = post("700", note_post={"text": "new vocab note"})
        client = FakeClient(mentions=[m], posts=[p])
        collect_once(client, self.storage, BOT)
        self.assertEqual(rows(self.storage)[0]["text"], "new vocab note")

        self.assertIsNone(parent_ref(
            {"referenced_posts": [{"type": "reposted", "id": "1"}]}
        ))



class FakeNotifier:
    def __init__(self, fail_on=None):
        self.sent = []
        self.entered = 0
        self.fail_on = fail_on

    def __enter__(self):
        self.entered += 1
        return self

    def __exit__(self, *exc):
        return False

    def send(self, subject, body):
        if self.fail_on is not None and len(self.sent) + 1 == self.fail_on:
            raise RuntimeError("smtp boom")
        self.sent.append((subject, body))


class NotifyPendingTest(unittest.TestCase):
    def setUp(self):
        self.storage = SQLiteStorage(":memory:")

    def tearDown(self):
        self.storage.close()

    def _insert_two_posts(self):
        client = FakeClient(
            mentions=[
                mention("10", refs=replied("100")),
                mention("11", author="u2", refs=replied("200")),
            ],
            posts=[post("100"), post("200")],
        )
        collect_once(client, self.storage, BOT)

    def test_sends_each_post_once(self):
        self._insert_two_posts()
        notifier = FakeNotifier()
        self.assertEqual(notify_pending(self.storage, notifier), 2)
        self.assertEqual(len(notifier.sent), 2)
        self.assertEqual(notifier.entered, 1)

        second = FakeNotifier()
        self.assertEqual(notify_pending(self.storage, second), 0)
        self.assertEqual(second.entered, 0)  # no SMTP connection when idle

    def test_failed_send_retried_next_run(self):
        self._insert_two_posts()
        notifier = FakeNotifier(fail_on=2)
        with self.assertRaises(RuntimeError):
            notify_pending(self.storage, notifier)
        self.assertEqual(len(notifier.sent), 1)

        pending = self.storage.pending_notifications(20)
        self.assertEqual([r["post_id"] for r in pending], ["200"])

        retry = FakeNotifier()
        self.assertEqual(notify_pending(self.storage, retry), 1)
        self.assertEqual(self.storage.pending_notifications(20), [])


if __name__ == "__main__":
    unittest.main()
