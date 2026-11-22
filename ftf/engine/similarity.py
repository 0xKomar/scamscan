"""Corpus-level similarities: TF-IDF text with soft-twin containment, DOM structure, HTML TLSH, registration time."""

from __future__ import annotations

import collections
import copy
import itertools
import math
import re

from ftf.engine.items import Item

_WORD = re.compile(r"\w{3,}", re.UNICODE)


def tag_shingles(tags: list[str], k: int = 8) -> set[int]:
    return {hash(tuple(tags[n : n + k])) for n in range(max(0, len(tags) - k + 1))}


class Similarities:
    """Corpus-level text (TF-IDF cosine) and DOM-structure (tag shingles) similarity."""

    def __init__(self, items: list[Item], containment_min_words: int = 0, stemming: bool = False):
        self.items = {it.id: it for it in items}
        self.containment_min_words, self.stemming = containment_min_words, stemming
        docs = self._docs(items)
        self.df: collections.Counter = collections.Counter()
        grams = {iid: self._grams(words) for iid, words in docs.items()}
        for g in grams.values():
            self.df.update(g.keys())
        self.n_docs = max(len(docs), 1)
        self.vec = {iid: self._vector(g) for iid, g in grams.items()}
        self.shingles = {it.id: tag_shingles(it.tags) for it in items if it.tags}
        # word 5-shingles of long texts: a copy with a paragraph added or cut keeps a high
        # containment even when its TF-IDF cosine drops (the "soft twin" case)
        self.word_shingles = {iid: s for iid, w in docs.items() if (s := self._word_shingles(w))}

    def _docs(self, items: list[Item]) -> dict[str, list[str]]:
        docs = {it.id: _WORD.findall(it.text.lower()) for it in items if len(it.text) > 50}
        if self.stemming:
            from ftf.narrative import fold, stem

            docs = {iid: [stem(fold(w)) for w in words] for iid, words in docs.items()}
        return docs

    @staticmethod
    def _grams(words: list[str]) -> collections.Counter:
        return collections.Counter(words + [a + " " + b for a, b in itertools.pairwise(words)])

    def _vector(self, g: collections.Counter) -> dict[str, float]:
        n = self.n_docs
        v = {w: (1 + math.log(c)) * (math.log((1 + n) / (1 + self.df[w])) + 1) for w, c in g.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {w: x / norm for w, x in v.items()}

    def _word_shingles(self, w: list[str]) -> set[str]:
        if not self.containment_min_words or len(w) < self.containment_min_words:
            return set()
        return {" ".join(w[i : i + 5]) for i in range(len(w) - 4)}

    def extend(self, new_items: list[Item]) -> Similarities:
        """The same similarities with new items added, weighted by the corpus' term frequencies.

        Corpus vectors are kept as they are (one more document barely moves the IDF of thousands); the new
        items' vectors use the corpus IDF, so a new item is compared the way it would be after a rebuild.
        """
        out = copy.copy(self)
        out.items = {**self.items, **{it.id: it for it in new_items}}
        docs = self._docs(new_items)
        out.vec = {**self.vec, **{iid: self._vector(self._grams(words)) for iid, words in docs.items()}}
        out.shingles = {**self.shingles, **{it.id: tag_shingles(it.tags) for it in new_items if it.tags}}
        out.word_shingles = {
            **self.word_shingles,
            **{iid: s for iid, w in docs.items() if (s := self._word_shingles(w))},
        }
        return out

    def text(self, a: str, b: str) -> float | None:
        va, vb = self.vec.get(a), self.vec.get(b)
        if va is None or vb is None:
            return None
        if len(va) > len(vb):
            va, vb = vb, va
        cosine = sum(x * vb.get(w, 0.0) for w, x in va.items())
        return max(cosine, self.containment(a, b) or 0.0)

    def containment(self, a: str, b: str) -> float | None:
        """Share of the shorter text's word 5-shingles found in the longer one (long texts only)."""
        sa, sb = self.word_shingles.get(a), self.word_shingles.get(b)
        if not sa or not sb:
            return None
        return len(sa & sb) / min(len(sa), len(sb))

    def tlsh(self, a: str, b: str) -> float | None:
        from ftf.generic import tlsh_similarity

        return tlsh_similarity(self.items[a].html_tlsh, self.items[b].html_tlsh)

    def registration(self, a: str, b: str) -> float | None:
        """1.0 when two domains were registered within an hour, 0.5 within a day."""
        ra, rb = self.items[a].registered, self.items[b].registered
        if ra is None or rb is None or self.items[a].domain == self.items[b].domain:
            return None
        gap = abs((ra - rb).total_seconds())
        return 1.0 if gap <= 3600 else 0.5 if gap <= 86400 else 0.0

    def get(self, source: str, a: str, b: str) -> float | None:
        return {"text": self.text, "structure": self.structure, "tlsh": self.tlsh, "registration": self.registration}[
            source
        ](a, b)

    def structure(self, a: str, b: str) -> float | None:
        sa, sb = self.shingles.get(a), self.shingles.get(b)
        if not sa or not sb:
            return None
        return len(sa & sb) / len(sa | sb)
