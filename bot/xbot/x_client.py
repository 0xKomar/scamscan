from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

import requests
from requests_oauthlib import OAuth1

API_BASE = "https://api.x.com/2"

MENTION_FIELDS = (
    "id,text,author_id,created_at,conversation_id,in_reply_to_user_id,referenced_tweets"
)
POST_FIELDS = (
    "id,text,author_id,created_at,conversation_id,lang,entities,attachments,"
    "note_tweet,public_metrics,possibly_sensitive"
)
MEDIA_FIELDS = (
    "media_key,type,url,preview_image_url,variants,width,height,alt_text,duration_ms"
)
USER_FIELDS = "id,username,name"

_CHUNK = 100  # GET /2/tweets accepts up to 100 ids per request


class XApiError(RuntimeError):
    def __init__(self, status: int, text: str, rate_limit_reset: Optional[str] = None):
        self.status = status
        message = f"X API error {status}: {text[:500]}"
        if status == 429 and rate_limit_reset:
            message += f" (x-rate-limit-reset: {rate_limit_reset})"
        super().__init__(message)


@dataclass
class XResult:
    data: list[dict] = field(default_factory=list)
    users: dict[str, dict] = field(default_factory=dict)
    media: dict[str, dict] = field(default_factory=dict)
    errors: list[dict] = field(default_factory=list)
    truncated: bool = False


class XClient:
    # OAuth 1.0a user context of the bot account -> mentions billed as owned reads.
    def __init__(
        self,
        api_key: str,
        api_secret: str,
        access_token: str,
        access_token_secret: str,
        *,
        expand_users: bool = False,
        expand_media: bool = True,
        session=None,
        timeout: int = 30,
    ):
        self._auth = OAuth1(
            api_key,
            client_secret=api_secret,
            resource_owner_key=access_token,
            resource_owner_secret=access_token_secret,
        )
        self._session = session or requests.Session()
        self._timeout = timeout
        self.expand_users = expand_users
        self.expand_media = expand_media

    def _get(self, path: str, params: dict) -> dict:
        resp = self._session.get(
            API_BASE + path, params=params, auth=self._auth, timeout=self._timeout
        )
        if resp.status_code >= 400:
            raise XApiError(
                resp.status_code,
                resp.text,
                resp.headers.get("x-rate-limit-reset"),
            )
        return resp.json()

    @staticmethod
    def _merge(result: XResult, payload: dict) -> None:
        includes = payload.get("includes") or {}
        for user in includes.get("users") or []:
            result.users[user["id"]] = user
        for item in includes.get("media") or []:
            result.media[item["media_key"]] = item
        result.errors.extend(payload.get("errors") or [])

    def get_mentions(
        self, user_id: str, since_id: Optional[str] = None, max_pages: int = 5
    ) -> XResult:
        result = XResult()
        params: dict = {"max_results": 100, "tweet.fields": MENTION_FIELDS}
        if since_id:
            params["since_id"] = since_id
        if self.expand_users:
            params["expansions"] = "author_id"
            params["user.fields"] = USER_FIELDS
        for _ in range(max_pages):
            payload = self._get(f"/users/{user_id}/mentions", params)
            result.data.extend(payload.get("data") or [])
            self._merge(result, payload)
            next_token = (payload.get("meta") or {}).get("next_token")
            if not next_token:
                return result
            params = dict(params)
            params["pagination_token"] = next_token
        result.truncated = True
        return result

    def lookup_posts(self, ids: Sequence[str]) -> XResult:
        result = XResult()
        if not ids:
            return result
        expansions = []
        if self.expand_media:
            expansions.append("attachments.media_keys")
        if self.expand_users:
            expansions.append("author_id")
        for start in range(0, len(ids), _CHUNK):
            chunk = ids[start : start + _CHUNK]
            params: dict = {"ids": ",".join(chunk), "tweet.fields": POST_FIELDS}
            if expansions:
                params["expansions"] = ",".join(expansions)
            if self.expand_media:
                params["media.fields"] = MEDIA_FIELDS
            if self.expand_users:
                params["user.fields"] = USER_FIELDS
            payload = self._get("/tweets", params)
            result.data.extend(payload.get("data") or [])
            self._merge(result, payload)
        return result
