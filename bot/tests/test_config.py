from __future__ import annotations

import unittest

from xbot.config import ConfigError, Settings

BASE = {
    "X_API_KEY": "k",
    "X_API_SECRET": "s",
    "X_ACCESS_TOKEN": "12345-abcdef",
    "X_ACCESS_TOKEN_SECRET": "ts",
    "SMTP_USER": "bot@gmail.com",
    "SMTP_PASSWORD": "app-password",
    "EMAIL_TO": "me@x.com",
}


class ConfigTest(unittest.TestCase):
    def test_missing_listed_together(self):
        with self.assertRaises(ConfigError) as ctx:
            Settings.from_env({})
        msg = str(ctx.exception)
        for name in (
            "X_API_KEY",
            "X_API_SECRET",
            "X_ACCESS_TOKEN",
            "X_ACCESS_TOKEN_SECRET",
            "X_BOT_USER_ID",
            "SMTP_USER",
            "SMTP_PASSWORD",
            "EMAIL_TO",
        ):
            self.assertIn(name, msg)

    def test_empty_strings_are_missing(self):
        env = dict.fromkeys(BASE, "   ")
        with self.assertRaises(ConfigError) as ctx:
            Settings.from_env(env)
        self.assertIn("X_API_KEY", str(ctx.exception))
        self.assertIn("SMTP_USER", str(ctx.exception))

    def test_bot_user_id_derived_from_token(self):
        settings = Settings.from_env(BASE)
        self.assertEqual(settings.bot_user_id, "12345")
        self.assertEqual(settings.storage_backend, "sqlite")
        self.assertFalse(settings.expand_users)
        self.assertTrue(settings.expand_media)

    def test_explicit_bot_user_id_wins(self):
        settings = Settings.from_env({**BASE, "X_BOT_USER_ID": "777"})
        self.assertEqual(settings.bot_user_id, "777")

    def test_supabase_requires_url_and_key(self):
        env = {**BASE, "STORAGE_BACKEND": "supabase"}
        with self.assertRaises(ConfigError) as ctx:
            Settings.from_env(env)
        self.assertIn("SUPABASE_URL", str(ctx.exception))
        self.assertIn("SUPABASE_SECRET_KEY", str(ctx.exception))

    def test_bad_backend(self):
        with self.assertRaises(ConfigError):
            Settings.from_env({**BASE, "STORAGE_BACKEND": "redis"})

    def test_bool_parsing(self):
        env = {**BASE, "X_EXPAND_USERS": "YES", "X_EXPAND_MEDIA": "0"}
        settings = Settings.from_env(env)
        self.assertTrue(settings.expand_users)
        self.assertFalse(settings.expand_media)

    def test_email_defaults(self):
        settings = Settings.from_env(BASE)
        self.assertEqual(settings.smtp_host, "smtp.gmail.com")
        self.assertEqual(settings.smtp_port, 465)
        self.assertEqual(settings.email_from, "bot@gmail.com")
        self.assertEqual(settings.email_to, ("me@x.com",))

    def test_email_to_comma_list(self):
        env = {**BASE, "EMAIL_TO": " a@x.com ,b@x.com,, "}
        settings = Settings.from_env(env)
        self.assertEqual(settings.email_to, ("a@x.com", "b@x.com"))

    def test_email_to_only_commas_is_missing(self):
        env = {**BASE, "EMAIL_TO": " , ,"}
        with self.assertRaises(ConfigError) as ctx:
            Settings.from_env(env)
        self.assertIn("EMAIL_TO", str(ctx.exception))

    def test_email_from_override(self):
        env = {**BASE, "EMAIL_FROM": "other@gmail.com"}
        self.assertEqual(Settings.from_env(env).email_from, "other@gmail.com")

    def test_bad_smtp_port(self):
        with self.assertRaises(ConfigError):
            Settings.from_env({**BASE, "SMTP_PORT": "abc"})


if __name__ == "__main__":
    unittest.main()
