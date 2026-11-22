from __future__ import annotations

import unittest
from unittest.mock import patch

from xbot.notifier import EmailNotifier, _default_connect, format_email


def row(**extra):
    r = {
        "post_id": "100",
        "text": "post text",
        "author_id": "a1",
        "author_username": "author",
        "author_name": "Author N",
        "created_at": "2024-01-01T00:00:00Z",
        "lang": "en",
        "url": "https://x.com/author/status/100",
        "media": [],
        "links": [],
        "mention_id": "10",
        "tagged_by_id": "u1",
        "tagged_by_username": "tagger",
        "tagged_at": "2024-01-02T00:00:00Z",
        "raw": {},
    }
    r.update(extra)
    return r


class FormatEmailTest(unittest.TestCase):
    def test_subject_collapses_whitespace(self):
        subject, _ = format_email(row(text="  line one\n\nline\ttwo  "))
        self.assertEqual(subject, "[X bot] line one line two")
        self.assertNotIn("\n", subject)

    def test_subject_truncates_at_80(self):
        subject, _ = format_email(row(text="x" * 100))
        self.assertEqual(subject, "[X bot] " + "x" * 80 + "…")

    def test_subject_fallback_no_text(self):
        self.assertEqual(format_email(row(text=""))[0], "[X bot] Post 100")
        self.assertEqual(format_email(row(text=None))[0], "[X bot] Post 100")

    def test_body_full(self):
        r = row(
            media=[
                {"media_key": "m1", "type": "photo", "url": "https://pbs/photo.jpg"},
                {
                    "media_key": "m2",
                    "type": "video",
                    "preview_image_url": "https://pbs/prev.jpg",
                    "variants": [
                        {"content_type": "video/mp4", "bit_rate": 100, "url": "https://v/low.mp4"},
                        {"content_type": "video/mp4", "bit_rate": 800, "url": "https://v/high.mp4"},
                        {"content_type": "application/x-mpegURL", "url": "https://v/hls.m3u8"},
                    ],
                },
                {"media_key": "m3"},
            ],
            links=["https://ex.com/a", "https://ex.com/b"],
        )
        _, body = format_email(r)
        self.assertIn("Ktoś oznaczył bota pod tym postem:", body)
        self.assertIn("post text", body)
        self.assertIn("Autor: @author (Author N) [ID a1]", body)
        self.assertIn("Data posta: 2024-01-01T00:00:00Z", body)
        self.assertIn("Link: https://x.com/author/status/100", body)
        self.assertIn("Media:", body)
        self.assertIn("- https://pbs/photo.jpg", body)
        self.assertIn("- https://v/high.mp4", body)  # highest bit_rate mp4
        self.assertNotIn("low.mp4", body)
        self.assertIn("- media_key m3 (brak URL, X_EXPAND_MEDIA=false)", body)
        self.assertIn("Linki w poście:", body)
        self.assertIn("- https://ex.com/a", body)
        self.assertIn("Oznaczył(a): @tagger [ID u1], 2024-01-02T00:00:00Z", body)
        self.assertIn("Wzmianka: https://x.com/i/status/10", body)

    def test_body_without_usernames(self):
        _, body = format_email(row(author_username=None, tagged_by_username=None))
        self.assertIn("Autor: ID a1", body)
        self.assertIn("Oznaczył(a): ID u1, 2024-01-02T00:00:00Z", body)

    def test_body_omits_empty_sections(self):
        _, body = format_email(row())
        self.assertNotIn("Media:", body)
        self.assertNotIn("Linki w poście:", body)

    def test_video_without_mp4_uses_preview(self):
        _, body = format_email(
            row(
                media=[
                    {
                        "media_key": "m1",
                        "type": "video",
                        "preview_image_url": "https://pbs/prev.jpg",
                        "variants": [{"content_type": "application/x-mpegURL", "url": "https://v/hls.m3u8"}],
                    }
                ]
            )
        )
        self.assertIn("- https://pbs/prev.jpg", body)


class FakeSMTP:
    def __init__(self):
        self.logged_in = None
        self.messages = []
        self.quit_called = False

    def login(self, user, password):
        self.logged_in = (user, password)

    def send_message(self, msg):
        self.messages.append(msg)

    def quit(self):
        self.quit_called = True


class EmailNotifierTest(unittest.TestCase):
    def test_connect_login_send_quit(self):
        smtp = FakeSMTP()
        factory_calls = []

        def factory(host, port, timeout):
            factory_calls.append((host, port, timeout))
            return smtp

        notifier = EmailNotifier(
            "smtp.gmail.com",
            465,
            "user@gmail.com",
            "apppass",
            "bot@gmail.com",
            ["a@x.com", "b@x.com"],
            smtp_factory=factory,
        )
        with notifier as n:
            n.send("Subject", "Body text")

        self.assertEqual(factory_calls, [("smtp.gmail.com", 465, 30)])
        self.assertEqual(smtp.logged_in, ("user@gmail.com", "apppass"))
        msg = smtp.messages[0]
        self.assertEqual(msg["From"], "bot@gmail.com")
        self.assertEqual(msg["To"], "a@x.com, b@x.com")
        self.assertEqual(msg["Subject"], "Subject")
        self.assertIn("Body text", msg.get_content())
        self.assertTrue(smtp.quit_called)

    @patch("xbot.notifier.smtplib.SMTP_SSL")
    def test_default_connect_ssl(self, mock_ssl):
        _default_connect("h", 465, 10)
        self.assertTrue(mock_ssl.called)
        args, kwargs = mock_ssl.call_args
        self.assertEqual(args[:2], ("h", 465))

    @patch("xbot.notifier.smtplib.SMTP")
    def test_default_connect_starttls(self, mock_smtp):
        _default_connect("h", 587, 10)
        mock_smtp.assert_called_once()
        mock_smtp.return_value.starttls.assert_called_once()


if __name__ == "__main__":
    unittest.main()
