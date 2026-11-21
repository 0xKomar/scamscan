"""Gold entries: one labelled pair of materials, the rubric, and the rules that decide the final label.

A gold entry is a pair (A, B), never a clustering. Each entry keeps both labellers' answers, the human
decision (if any), the review status, the stratum it was drawn from (a sampling device, never a label),
the round, the sources of both materials, and the rendered pair text exactly as the labellers saw it.
"""
from __future__ import annotations

import hashlib
import json
import os
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GOLD_DIR = os.path.join(ROOT, "data", "gold")
POOL_PATH = os.path.join(GOLD_DIR, "pool.jsonl")
ENTRIES_PATH = os.path.join(GOLD_DIR, "entries.jsonl")
BATCH_DIR = os.path.join(GOLD_DIR, "label_batches")
RUBRIC_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "RUBRIC.md")


class Label(StrEnum):
    same_campaign = "same_campaign"
    same_operator_or_tooling = "same_operator_or_tooling"
    different = "different"
    unclear = "unclear"            # excluded from every metric


class Confidence(StrEnum):
    high = "high"
    medium = "medium"
    low = "low"


class ReviewStatus(StrEnum):
    not_needed = "not_needed"      # both labellers agree, confidently, outside the audit sample
    pending = "pending"            # needs a human, waiting for labels or a decision
    resolved = "resolved"          # a human recorded human_label


class Round(StrEnum):
    dev = "dev"                    # tune and read errors
    validation = "validation"      # choose among finalists, no tuning
    test = "test"                  # plain random from the pool, held out, scored once at the end


class Answer(BaseModel):
    """One labeller's answer for one pair."""
    model_config = ConfigDict(extra="forbid")

    label: Label
    confidence: Confidence
    note: str = Field(default="", max_length=400)
    by: str = ""                   # who answered: agent batch id or API model name


class GoldEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pair_id: str
    a: str                         # item id of material A (sorted: a < b)
    b: str
    sources: tuple[str, str]       # source of A and of B: meta_ad, external, organizer
    stratum: str                   # the stratum this pair was drawn for (one of strata.Stratum)
    strata: list[str] = Field(default_factory=list)   # every stratum the pair matched at draw time
    round: Round
    draw_rank: int                 # order within the round's draw (the pilot is the first k of dev)
    rendered: str                  # pair text shown to labeller A, frozen at draw time
    rendered_b: str                # the same materials with sides swapped, shown to labeller B, frozen
    labeller_a: Answer | None = None
    labeller_b: Answer | None = None
    # Both labellers are Claude subagents (same model family): A reads RUBRIC.md, B is a fresh agent with the
    # rubric as a checklist, another pair order and swapped sides. Their agreement overstates reliability.
    labeller_b_family: str = "claude (same family as A)"
    human_label: Label | None = None
    human_note: str = ""
    reviewed_by: str = ""          # "human" or "claude-adjudicator"; a model ruling is not a human label
    review_status: ReviewStatus = ReviewStatus.pending

    @property
    def has_organizer(self) -> bool:
        return "organizer" in self.sources


class PoolPair(BaseModel):
    """A candidate pair in the pool, with the facts used for stratification (not shown to labellers)."""
    model_config = ConfigDict(extra="forbid")

    pair_id: str
    a: str
    b: str
    sources: tuple[str, str]
    reasons: list[str]             # why it is a candidate: shared, near_threshold, baseline_only, engine_linked, random
    strata: list[str]
    families: list[str] = Field(default_factory=list)   # positive-contribution families, full config
    campaign_raw: float = 0.0      # engine campaign weight before the threshold (default config)


def pair_id(a: str, b: str) -> str:
    a, b = sorted((a, b))
    return f"{a}||{b}"


def unit_hash(key: str, salt: str = "") -> float:
    """Deterministic number in [0, 1) from a string."""
    return int(hashlib.sha256((salt + key).encode()).hexdigest()[:12], 16) / float(16 ** 12)


AUDIT_SHARE = 0.05


def in_audit_sample(pid: str) -> bool:
    """Fixed 5% of pairs go to a human whatever the labellers say (chosen by hash, not by content)."""
    return unit_hash(pid, "audit:") < AUDIT_SHARE


def review_reasons(e: GoldEntry) -> list[str]:
    """Why a human must look at this pair; empty = no review needed."""
    out = []
    if e.has_organizer:
        out.append("organizer material (mandatory human review)")
    if in_audit_sample(e.pair_id):
        out.append("5% audit sample")
    for name, ans in (("A", e.labeller_a), ("B", e.labeller_b)):
        if ans is None:
            out.append(f"labeller {name} missing")
            continue
        if ans.confidence == Confidence.low:
            out.append(f"labeller {name} low confidence")
        if ans.label == Label.unclear:
            out.append(f"labeller {name} says unclear")
    if e.labeller_a and e.labeller_b and e.labeller_a.label != e.labeller_b.label:
        out.append("A and B disagree")
    return out


def update_status(e: GoldEntry) -> None:
    if e.human_label is not None:
        e.review_status = ReviewStatus.resolved
    elif review_reasons(e):
        e.review_status = ReviewStatus.pending
    else:
        e.review_status = ReviewStatus.not_needed


def final_label(e: GoldEntry) -> Label | None:
    """The label used for scoring. Human first; otherwise only a confident A/B agreement that needs no
    review. Anything unresolved stays None: never default to one labeller."""
    if e.human_label is not None:
        return e.human_label
    if e.review_status == ReviewStatus.not_needed and e.labeller_a and e.labeller_b \
            and e.labeller_a.label == e.labeller_b.label:
        return e.labeller_a.label
    return None


# ---------------------------------------------------------------- storage

def read_jsonl(path: str, model):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [model.model_validate_json(line) for line in fh if line.strip()]


def write_jsonl(path: str, rows) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(r.model_dump_json() + "\n")
    os.replace(tmp, path)


def load_entries() -> list[GoldEntry]:
    return read_jsonl(ENTRIES_PATH, GoldEntry)


def save_entries(entries: list[GoldEntry]) -> None:
    for e in entries:
        update_status(e)
    entries.sort(key=lambda e: (list(Round).index(e.round), e.draw_rank))
    write_jsonl(ENTRIES_PATH, entries)


def write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- rubric

RUBRIC = """# Gold-set labelling rubric: same campaign or not

*Generated from `eval/gold/gold.py` (`RUBRIC`). Edit the constant, then run
`.venv/bin/python -I eval/gold/labelling.py rubric`.*

You see two materials, **A** and **B**: Meta Ad Library ads and/or saved landing pages, mostly Polish
scam lures (fake investment platforms, "recovery" services, miracle health products, fake giveaways,
fake shops, loans). For each material you get its title, text excerpt, domains, advertiser page name,
tracker or ad-account identifiers found in the page, image/file names and OCR text of the creative.
You do not see any score from an automated system, and you should not guess what one would say.

Answer one question: **are A and B part of the same scam campaign?**

## Labels

- **`same_campaign`**: the same operator running the same scam action. Both push the *same offer or lure*
  (same fake product, same fake platform, same fake giveaway, same story) **and** share some specific
  backing: the same landing domain or redirect, the same advertiser page, the same tracker campaign, the same
  distinctive text or creative, the same phone number / form endpoint / unusual host. Variants of creative,
  wording, language or domain do **not** make it different: campaigns rotate domains and A/B-test copy.
- **`same_operator_or_tooling`**: clearly the same actor or the same kit, but *not* the same scam action:
  the same page template, kit or backend reused for a different offer; the same page or kit under a
  **different tracker campaign id** or a **different tracker owner/account**; the same pixel or ad account
  promoting different products.
- **`different`**: nothing specific links them. Same theme or generic content is not a link.
- **`unclear`**: the materials do not carry enough information to decide (for example: two ads whose only
  overlap would be in images you cannot see, or an empty/blocked page). Use it honestly; it is excluded
  from scoring, not counted as wrong.

## Rules that decide most pairs

1. **The same celebrity, brand or scam category alone is NOT enough.** Two unrelated crypto scams both
   misusing a famous TV presenter, two "keto" pills, two fake bank notices: `different` unless something
   specific (domain, page, text, tracker, unusual host, distinctive phrasing) ties them.
2. **Generic content is not a link.** Stock phrases ("Kliknij poniżej", "Ograniczona oferta", "Zarejestruj
   się"), the same CTA button, the same price format or the same common hosting/CDN mean nothing on their own.
3. **Identical long, unusual text is strong.** A full identical paragraph or a distinctive long headline is
   good evidence of one campaign even on different domains, provided the offer is the same.
4. **Different tracker campaign id = not the same campaign.** If both pages carry tracker campaign
   identifiers (AIO/AdsPower-style `aio_campaign_*`, Binom `camp`/`trk` ids, Facebook campaign/adset ids)
   and they differ, the same page or kit is being reused: `same_operator_or_tooling`, not `same_campaign`,
   unless the rest is overwhelming and the difference looks like a rotation within one campaign
   (then lower your confidence).
5. **Same advertiser page** (the same page id) running the same offer is `same_campaign`. The same page
   promoting unrelated offers is `same_operator_or_tooling`. The same page *name* with a **different** page id
   is only weak evidence: scammers reuse names like "Wiadomości" or a celebrity name on many fresh pages.
6. **Legitimate advertisers** (a real shop, a real bank, a real news outlet) that happen to appear: two ads
   of the same real advertiser for the same promotion are `same_campaign` in the plain sense; different
   promotions of the same real advertiser are `same_operator_or_tooling`.
7. An **ad and a landing page** are `same_campaign` when the ad's link/display domain or its text points to
   that landing page's offer and domain (or a domain in the same redirect chain).

## Polish-specific notes

- **Fake news-site clones**: many lures are clones of Polish news portals (Onet, WP, Interia, Fakt, Business
  Insider PL) with an invented interview of a celebrity. The *portal brand* is impersonated by many unrelated
  operators: it is not a link. The *invented story* (same quotes, same fake names, same numbers), the same
  clone domain or the same comment section text is.
- **AIO / Binom / Keitaro trackers**: the tracker id fields tell you the campaign. A different
  `aio_campaign_uuid` or Binom campaign id on an otherwise identical page = the kit or landing reused in
  another campaign (`same_operator_or_tooling`). The same tracker owner/account across different campaign
  ids is also `same_operator_or_tooling`.
- **Cloaker white pages**: a scam domain may show a harmless "white page" (a recipe blog, a fake shop, a
  generic company page) to reviewers. Two captures of the **same domain**, one white page and one scam page,
  are the same campaign (`same_campaign`, usually medium confidence). A white page alone that shares
  nothing with the other material is `different` or `unclear`.
- **Fake "recovery" (odzyskiwanie środków) services** target victims of earlier scams; they are their own
  campaigns, not the same campaign as the investment scam they mention.
- **Giveaways and fake shops** often reuse a well-known shop name (Biedronka, Lidl, Rossmann, InPost) and
  a "survey -> prize -> pay shipping" story: the shop name alone is not a link; the same domain, same text
  or same prize story wording is.

## Confidence

- `high`: you would bet on it; specific shared evidence (or clear absence of any) is visible.
- `medium`: the label is likely, but one piece is missing or ambiguous.
- `low`: a guess. Low-confidence pairs go to a human anyway, so say so when you are unsure.

## Note

One line (max ~25 words) naming the evidence you used, e.g. "same domain zdrowie-xyz.pl and identical
headline" or "both crypto + same presenter, nothing specific shared".

## Answer format

For each pair: `label` (one of the four), `confidence` (`high`/`medium`/`low`), `note` (one line).
"""


# The same rubric as a checklist of questions, for labeller B (a separate, fresh Claude agent). It is
# embedded in B's batch files; B never reads RUBRIC.md, A's batches or A's answers.
RUBRIC_CHECKLIST = """# Checklist: are these two materials one scam campaign?

Two materials (ads from the Meta Ad Library and/or saved landing pages, mostly Polish scam lures) are shown
as **Material 1** and **Material 2**. Go through the questions in order for every pair. You see raw
content only, no automated scores.

1. **Is there enough content to judge at all?** If one side is empty, blocked, or the only possible overlap
   would be in images you cannot see -> `unclear`.
2. **Do both push the same offer or lure?** (same fake product, platform, giveaway, story, "recovery"
   service). Write down the offer of each side.
3. **Is there specific shared backing?** Any of: the same landing or redirect domain; the same advertiser
   page id; the same tracker campaign id; an identical long or unusual paragraph or headline; the same phone
   number, form endpoint or unusual host; the same invented story (same quotes, names, numbers).
   - Not backing: the same celebrity, brand, news-portal look, scam category, CTA button, stock phrase
     ("Kliknij poniżej", "Ograniczona oferta"), price format or common hosting/CDN.
   - The same advertiser page *name* with a different page id is weak (names like "Wiadomości" are reused).
4. **Yes to 2 and 3?** -> `same_campaign`. Different creative, wording, language or domain do not change
   this; campaigns rotate domains and test copy variants. An ad whose link/display domain or text points to
   the landing page's domain and offer counts.
5. **Do tracker campaign ids conflict?** If both carry tracker campaign identifiers (AIO `aio_campaign_*`,
   Binom camp/trk ids, Facebook campaign/adset ids) and they differ, the page or kit is reused in another
   campaign -> `same_operator_or_tooling` (unless it clearly looks like rotation inside one campaign; then
   lower confidence).
6. **Same actor or kit but a different offer or action?** (same template/kit/backend for another product,
   same page id promoting unrelated offers, same pixel or ad account, same tracker owner across different
   campaign ids) -> `same_operator_or_tooling`.
7. **Cloaker white page?** Two captures of the *same domain*, one harmless-looking and one scam ->
   `same_campaign` (usually medium). A white page that shares nothing -> `different` or `unclear`.
8. **Real advertiser?** Same real advertiser, same promotion -> `same_campaign`; different promotions ->
   `same_operator_or_tooling`.
9. **Nothing specific shared?** -> `different` (same theme alone is never enough; "recovery" services are
   separate campaigns from the scams they mention).

Confidence: `high` = you would bet on it; `medium` = likely, one piece missing; `low` = a guess.
Note: one line (max ~25 words) naming the evidence used.
"""
