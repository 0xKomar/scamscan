from __future__ import annotations

import logging
import os
import sys

from dotenv import load_dotenv

from xbot.collector import collect_once, notify_pending
from xbot.config import ConfigError, Settings
from xbot.notifier import EmailNotifier
from xbot.storage import make_storage
from xbot.x_client import XClient

logger = logging.getLogger("xbot")


def main() -> int:
    load_dotenv()
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        logger.error("%s", exc)
        return 2
    try:
        client = XClient(
            settings.x_api_key,
            settings.x_api_secret,
            settings.x_access_token,
            settings.x_access_token_secret,
            expand_users=settings.expand_users,
            expand_media=settings.expand_media,
        )
        storage = make_storage(settings)
        notifier = EmailNotifier(
            settings.smtp_host,
            settings.smtp_port,
            settings.smtp_user,
            settings.smtp_password,
            settings.email_from,
            settings.email_to,
        )
    except Exception:
        logger.exception("Initialization failed")
        return 1
    failed = False
    try:
        collect_once(client, storage, settings.bot_user_id, settings.max_mention_pages)
    except Exception:
        logger.exception("Collection run failed")
        failed = True
    try:
        notify_pending(storage, notifier)
    except Exception:
        logger.exception("Notification run failed")
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
