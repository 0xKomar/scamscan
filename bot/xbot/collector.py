from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from xbot.notifier import format_email

logger = logging.getLogger(__name__)

STATE_KEY = "mentions_since_id"


@dataclass
class RunStats:
    mentions: int = 0
    candidates: int = 0
    already_saved: int = 0
    fetched: int = 0
    inserted: int = 0
    skipped: int = 0


def parent_ref(mention: dict) -> Optional[str]:
    refs = mention.get("referenced_tweets") or mention.get("referenced_posts") or []
    for wanted in ("replied_to", "quoted"):
        for ref in refs:
            if ref.get("type") == wanted and ref.get("id"):
                return ref["id"]
    return None


def build_row(post: dict, mention: dict, users: dict, media: dict) -> dict:
    note = post.get("note_tweet") or post.get("note_post") or {}
    text = note.get("text") or post.get("text")

    author_id = post.get("author_id")
    author = users.get(author_id) or {}
    username = author.get("username")
    post_id = post["id"]
    url = (
        f"https://x.com/{username}/status/{post_id}"
        if username
        else f"https://x.com/i/status/{post_id}"
    )

    media_keys = (post.get("attachments") or {}).get("media_keys") or []
    post_media = [media.get(k, {"media_key": k}) for k in media_keys]

    links = []
    for ent in (post.get("entities") or {}).get("urls") or []:
        if ent.get("media_key"):  # link to the post's own photo/video
            continue
        link = ent.get("unwound_url") or ent.get("expanded_url") or ent.get("url")
        if link and link not in links:
            links.append(link)

    tagger = users.get(mention.get("author_id")) or {}
    return {
        "post_id": post_id,
        "text": text,
        "author_id": author_id,
        "author_username": username,
        "author_name": author.get("name"),
        "created_at": post.get("created_at"),
        "lang": post.get("lang"),
        "url": url,
        "media": post_media,
        "links": links,
        "mention_id": mention["id"],
        "tagged_by_id": mention.get("author_id"),
        "tagged_by_username": tagger.get("username"),
        "tagged_at": mention.get("created_at"),
        "raw": post,
    }


def collect_once(client, storage, bot_user_id: str, max_pages: int = 5) -> RunStats:
    stats = RunStats()

    since_id = storage.get_state(STATE_KEY)
    res = client.get_mentions(bot_user_id, since_id, max_pages)
    stats.mentions = len(res.data)
    if res.truncated:
        logger.warning(
            "Mentions truncated at %d pages; older mentions beyond the cap are skipped",
            max_pages,
        )
    if not res.data:
        logger.info("No new mentions")
        return stats

    mention_ids = {m["id"] for m in res.data}
    by_parent: dict[str, dict] = {}
    for mention in sorted(res.data, key=lambda m: int(m["id"])):
        if mention.get("author_id") == bot_user_id:
            stats.skipped += 1
            continue
        pid = parent_ref(mention)
        if pid is None or pid in mention_ids:
            stats.skipped += 1
            continue
        by_parent.setdefault(pid, mention)  # oldest tag wins
    stats.candidates = len(by_parent)

    # Dedupe against the DB before the paid lookup.
    existing = storage.existing_post_ids(list(by_parent))
    stats.already_saved = len(existing)
    to_fetch = [pid for pid in by_parent if pid not in existing]

    rows = []
    if to_fetch:
        look = client.lookup_posts(sorted(to_fetch, key=int))
        stats.fetched = len(look.data)
        for err in look.errors:
            logger.warning("Post lookup error: %s", err)
        posts = {p["id"]: p for p in look.data}
        users = {**res.users, **look.users}
        for pid in to_fetch:
            post = posts.get(pid)
            if post is None:
                stats.skipped += 1
                continue
            mentioned = {
                m.get("id")
                for m in (post.get("entities") or {}).get("mentions") or []
            }
            if bot_user_id in mentioned:
                stats.skipped += 1
                continue
            rows.append(build_row(post, by_parent[pid], users, look.media))

    stats.inserted = storage.insert_posts(rows) if rows else 0

    newest = max(int(m["id"]) for m in res.data)
    storage.set_state(STATE_KEY, str(newest))

    logger.info(
        "Done: mentions=%d candidates=%d already_saved=%d fetched=%d "
        "inserted=%d skipped=%d",
        stats.mentions, stats.candidates, stats.already_saved,
        stats.fetched, stats.inserted, stats.skipped,
    )
    return stats


def notify_pending(storage, notifier, limit: int = 20) -> int:
    pending = storage.pending_notifications(limit)
    if not pending:
        return 0
    sent = 0
    with notifier:
        for row in pending:
            subject, body = format_email(row)
            notifier.send(subject, body)
            storage.mark_notified(row["post_id"])
            sent += 1
    logger.info("Sent %d notification email(s)", sent)
    return sent
