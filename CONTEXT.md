# Follow the Fake

Links suspicious ads, landing pages and reported posts into fraud campaigns from the traces they share, and explains every link. Polish terms are given in brackets because the UI, reports and jury use them.

## Material and features

**Material** (materiał):
One reported or collected unit to analyse: a saved landing page, an ad from the Meta Ad Library, a post reported through the X bot, or an uploaded file set. Identified by a stable item id (`61/strona_1`, `fb_<ad id>`, `x_<post id>`).
_Avoid_: item (in prose), sample, document, incident

**Feature record** (rekord cech):
The typed traces extracted from one material: feature type → values, plus text, DOM tags, image hashes and timestamps. The only input the linking engine reads.
_Avoid_: features JSON, record (alone)

**Feature type** (typ cechy):
A named kind of trace such as `page_domain`, `fb_pixel` or `asset_sha256`. Every scored feature type belongs to exactly one relation family.

**Source** (źródło):
Where a material came from: `organizer`, `meta_ad`, `x_post`, `upload`, `dataset`.

## Evidence and linking

**Relation family** (rodzina dowodów):
A group of feature types that prove the same thing about two materials, e.g. `shared_domain` (same landing domain) or `campaign_id` (same tracker campaign, ad or advertiser page). Defined in `config/relations.toml`.
_Avoid_: rule, signal group

**Link level** (poziom powiązania):
What a link claims: `page` (the same page re-hosted), `campaign` (the same campaign), `operator` (the same operator account), `tooling` (the same kit or platform only). A family has a tier: the lowest level at which it may create a link.

**Primary evidence** (dowód główny):
Evidence from a family whose tier is at or below the link level; only primary evidence can create a link.

**Corroborating evidence** (dowód potwierdzający):
Evidence that may only strengthen an existing link, capped at a share of the primary evidence: corroboration-only families and families of a higher tier.
_Avoid_: weak signal, supporting feature

**Rarity** (rzadkość):
How much a shared value is worth: the fewer materials share it, the more it counts. Values shared by too many materials are **common** (powszechne) and ignored, never scored.

**Conflict** (dowód przeciw):
Two materials carrying different values of a one-to-one identifier (e.g. different tracker campaign ids). Subtracts weight; a **veto** blocks the link outright.

**Edge** (krawędź):
The weighed evidence between two materials at one link level; linked when its weight reaches the level threshold.
_Avoid_: similarity score

**Decisive evidence** (dowód rozstrzygający):
A family without which an edge would not be linked (counterfactual). Many edges have none: their evidence is redundant.

## Groups

**Campaign** (kampania):
A connected group of materials linked at the `campaign` level. Its id (`C-001`) stays stable across runs while enough of its members remain.
_Avoid_: cluster (in UI and reports), family

**Group** (grupa):
The same structure at any link level (`P-`, `C-`, `O-`, `T-` ids).

**Chaining guard** (zabezpieczenie przed łańcuchowaniem):
Cuts a single weak edge that alone holds two multi-material groups together.

**Assignment** (przypisanie):
The decision for a new material against published groups: `attach`, `ambiguous` or `new`.

## Pipeline

**Run** (przebieg):
One execution of the pipeline over a set of materials, stored under `runs/<run id>/` and in the database.

**Stage** (etap):
One step of a run with its own artifact and counts: `ingest`, `extract`, `enrich`, `link`, `group`, `report`.

**Registry** (rejestr kampanii):
The stored campaign ids of the previous run, used to keep ids stable.

**Report** (zgłoszenie):
A post someone tagged the X bot under; becomes a material with source `x_post`.
_Avoid_: mention (that is the tagging post itself)
