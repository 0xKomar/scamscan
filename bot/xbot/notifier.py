from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from typing import Optional, Sequence, Tuple

_VIDEO_TYPES = {"video", "animated_gif"}


def _media_url(item: dict) -> str:
    media_type = item.get("type")
    url: Optional[str] = None
    if media_type == "photo":
        url = item.get("url")
    elif media_type in _VIDEO_TYPES:
        variants = [
            v for v in item.get("variants") or []
            if v.get("content_type") == "video/mp4"
        ]
        if variants:
            best = max(variants, key=lambda v: v.get("bit_rate") or 0)
            url = best.get("url")
        else:
            url = item.get("preview_image_url")
    if not url:
        url = item.get("url") or item.get("preview_image_url")
    if url:
        return url
    return f"media_key {item.get('media_key')} (brak URL, X_EXPAND_MEDIA=false)"


def format_email(row: dict) -> Tuple[str, str]:
    text = row.get("text") or ""
    flat = " ".join(text.split())
    if flat:
        subject = "[X bot] " + (flat if len(flat) <= 80 else flat[:80] + "…")
    else:
        subject = f"[X bot] Post {row.get('post_id')}"

    if row.get("author_username"):
        author = (
            f"Autor: @{row['author_username']} ({row.get('author_name')}) "
            f"[ID {row.get('author_id')}]"
        )
    else:
        author = f"Autor: ID {row.get('author_id')}"

    parts = [
        "Ktoś oznaczył bota pod tym postem:",
        "",
        text,
        "",
        author,
    ]
    if row.get("created_at"):
        parts.append(f"Data posta: {row['created_at']}")
    parts.append(f"Link: {row.get('url')}")

    media = row.get("media") or []
    if media:
        parts += ["", "Media:"] + [f"- {_media_url(m)}" for m in media]
    links = row.get("links") or []
    if links:
        parts += ["", "Linki w poście:"] + [f"- {link}" for link in links]

    # Result of the campaign analysis (python -m ftf.intake.xposts), when it already ran.
    if row.get("analyzed_at"):
        verdict = {
            "attach": "pasuje do znanej kampanii",
            "new_with_reports": "nowa kampania razem z innymi zgłoszeniami",
            "new": "nowy wzorzec, brak powiązań",
        }.get(row.get("campaign_decision"), row.get("campaign_decision"))
        campaign = f" ({row['campaign_id']})" if row.get("campaign_id") else ""
        parts += ["", "Analiza kampanii:", f"- Wynik: {verdict}{campaign}"]
        if row.get("campaign_summary"):
            parts.append(f"- {row['campaign_summary']}")

    if row.get("tagged_by_username"):
        tagger = (
            f"@{row['tagged_by_username']} [ID {row.get('tagged_by_id')}], "
            f"{row.get('tagged_at')}"
        )
    else:
        tagger = f"ID {row.get('tagged_by_id')}, {row.get('tagged_at')}"
    parts += [
        "",
        f"Oznaczył(a): {tagger}",
        f"Wzmianka: https://x.com/i/status/{row.get('mention_id')}",
    ]
    return subject, "\n".join(parts)


def _default_connect(host: str, port: int, timeout: int):
    context = ssl.create_default_context()
    if port == 465:
        return smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
    smtp = smtplib.SMTP(host, port, timeout=timeout)
    smtp.starttls(context=context)
    return smtp


class EmailNotifier:
    def __init__(
        self,
        host: str,
        port: int,
        user: str,
        password: str,
        sender: str,
        recipients: Sequence[str],
        *,
        timeout: int = 30,
        smtp_factory=None,
    ):
        self._host = host
        self._port = port
        self._user = user
        self._password = password
        self._sender = sender
        self._recipients = list(recipients)
        self._timeout = timeout
        self._factory = smtp_factory or _default_connect
        self._smtp = None

    def __enter__(self) -> "EmailNotifier":
        self._smtp = self._factory(self._host, self._port, self._timeout)
        self._smtp.login(self._user, self._password)
        return self

    def __exit__(self, *exc) -> bool:
        try:
            if self._smtp is not None:
                self._smtp.quit()
        except Exception:
            pass
        return False

    def send(self, subject: str, body: str) -> None:
        msg = EmailMessage()
        msg["From"] = self._sender
        msg["To"] = ", ".join(self._recipients)
        msg["Subject"] = subject
        msg.set_content(body)
        self._smtp.send_message(msg)
