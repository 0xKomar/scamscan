from __future__ import annotations

import unittest

from requests_oauthlib import OAuth1
from xbot.x_client import API_BASE, XApiError, XClient


class FakeResponse:
    def __init__(self, data=None, status=200, text="", headers=None):
        self._data = data if data is not None else {}
        self.status_code = status
        self.text = text
        self.headers = headers or {}

    def json(self):
        return self._data


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None, auth=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params or {}), "auth": auth})
        return self.responses.pop(0)


def client(session, **flags):
    return XClient("ak", "as", "at", "ats", session=session, **flags)


class MentionsTest(unittest.TestCase):
    def test_params_and_auth(self):
        fs = FakeSession([FakeResponse({"data": [{"id": "1"}]})])
        res = client(fs).get_mentions("999", since_id="5")

        call = fs.calls[0]
        self.assertEqual(call["url"], API_BASE + "/users/999/mentions")
        self.assertIsInstance(call["auth"], OAuth1)
        p = call["params"]
        self.assertEqual(p["max_results"], 100)
        self.assertEqual(p["since_id"], "5")
        self.assertNotIn("expansions", p)  # expand_users False -> no key at all
        for field in ("referenced_tweets", "created_at", "author_id"):
            self.assertIn(field, p["tweet.fields"])
        self.assertEqual(len(res.data), 1)

    def test_expand_users_adds_params(self):
        fs = FakeSession([FakeResponse({"data": []})])
        client(fs, expand_users=True).get_mentions("999")
        p = fs.calls[0]["params"]
        self.assertEqual(p["expansions"], "author_id")
        self.assertEqual(p["user.fields"], "id,username,name")

    def test_pagination_and_truncation(self):
        pages = [
            FakeResponse({"data": [{"id": "1"}], "meta": {"next_token": "t1"}}),
            FakeResponse({"data": [{"id": "2"}], "meta": {"next_token": "t2"}}),
            FakeResponse({"data": [{"id": "3"}]}),
        ]
        fs = FakeSession(list(pages))
        res = client(fs).get_mentions("999", max_pages=5)
        self.assertEqual([d["id"] for d in res.data], ["1", "2", "3"])
        self.assertFalse(res.truncated)
        self.assertEqual(fs.calls[1]["params"]["pagination_token"], "t1")
        self.assertEqual(fs.calls[2]["params"]["pagination_token"], "t2")

        fs2 = FakeSession(list(pages))
        res2 = client(fs2).get_mentions("999", max_pages=2)
        self.assertTrue(res2.truncated)
        self.assertEqual(len(fs2.calls), 2)


class LookupTest(unittest.TestCase):
    def test_chunks_of_100(self):
        ids = [str(i) for i in range(1, 151)]
        fs = FakeSession([FakeResponse({"data": []}), FakeResponse({"data": []})])
        client(fs).lookup_posts(ids)
        self.assertEqual(len(fs.calls), 2)
        self.assertEqual(len(fs.calls[0]["params"]["ids"].split(",")), 100)
        self.assertEqual(len(fs.calls[1]["params"]["ids"].split(",")), 50)
        self.assertEqual(fs.calls[0]["url"], API_BASE + "/tweets")

    def test_media_expansion_flag(self):
        fs = FakeSession([FakeResponse({"data": []})])
        client(fs).lookup_posts(["1"])  # expand_media default True
        p = fs.calls[0]["params"]
        self.assertEqual(p["expansions"], "attachments.media_keys")
        self.assertIn("media_key", p["media.fields"])
        self.assertNotIn("user.fields", p)

        fs2 = FakeSession([FakeResponse({"data": []})])
        client(fs2, expand_media=False).lookup_posts(["1"])
        self.assertNotIn("expansions", fs2.calls[0]["params"])
        self.assertNotIn("media.fields", fs2.calls[0]["params"])

    def test_includes_indexed_and_errors(self):
        payload = {
            "data": [{"id": "1"}],
            "includes": {
                "users": [{"id": "u1", "username": "x"}],
                "media": [{"media_key": "m1", "type": "photo"}],
            },
            "errors": [{"detail": "not found"}],
        }
        fs = FakeSession([FakeResponse(payload)])
        res = client(fs).lookup_posts(["1"])
        self.assertEqual(res.users["u1"]["username"], "x")
        self.assertEqual(res.media["m1"]["type"], "photo")
        self.assertEqual(len(res.errors), 1)

    def test_empty_ids_no_http(self):
        fs = FakeSession([])
        res = client(fs).lookup_posts([])
        self.assertEqual(fs.calls, [])
        self.assertEqual(res.data, [])

    def test_rate_limit_error(self):
        fs = FakeSession(
            [
                FakeResponse(
                    status=429,
                    text="too many",
                    headers={"x-rate-limit-reset": "1700000000"},
                )
            ]
        )
        with self.assertRaises(XApiError) as ctx:
            client(fs).get_mentions("999")
        self.assertEqual(ctx.exception.status, 429)
        self.assertIn("1700000000", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
