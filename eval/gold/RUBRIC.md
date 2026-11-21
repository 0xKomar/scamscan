# Gold-set labelling rubric: same campaign or not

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
