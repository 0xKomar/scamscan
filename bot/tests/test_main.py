from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import xbot.__main__ as main_mod


def fake_settings():
    s = MagicMock()
    s.max_mention_pages = 5
    s.bot_user_id = "999"
    return s


class MainTest(unittest.TestCase):
    def _run(self, collect_side_effect=None):
        with (
            patch.object(main_mod, "Settings") as settings_cls,
            patch.object(main_mod, "XClient"),
            patch.object(main_mod, "make_storage") as mk_storage,
            patch.object(main_mod, "EmailNotifier"),
            patch.object(main_mod, "collect_once") as collect,
            patch.object(main_mod, "notify_pending") as notify,
        ):
            settings_cls.from_env.return_value = fake_settings()
            collect.side_effect = collect_side_effect
            code = main_mod.main()
        return code, collect, notify

    def test_collect_failure_still_notifies(self):
        code, collect, notify = self._run(RuntimeError("x down"))
        self.assertEqual(code, 1)
        self.assertTrue(collect.called)
        notify.assert_called_once()

    def test_all_ok_returns_zero(self):
        code, collect, notify = self._run()
        self.assertEqual(code, 0)
        collect.assert_called_once()
        notify.assert_called_once()

    def test_notify_failure_returns_one(self):
        with (
            patch.object(main_mod, "Settings") as settings_cls,
            patch.object(main_mod, "XClient"),
            patch.object(main_mod, "make_storage"),
            patch.object(main_mod, "EmailNotifier"),
            patch.object(main_mod, "collect_once"),
            patch.object(main_mod, "notify_pending") as notify,
        ):
            settings_cls.from_env.return_value = fake_settings()
            notify.side_effect = RuntimeError("smtp down")
            self.assertEqual(main_mod.main(), 1)


if __name__ == "__main__":
    unittest.main()
